#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共用撮合与同源路径定价内核（dyn-6）。

设计原则：
1. 入场触发撮合与出场止盈/止损/到期撮合为唯一函数，`calc_params`（历史路径重演）
   与 `backtest.py`（旧 CLI simulate 与严格引擎 run_strict）共同调用，杜绝两套口径。
2. 基准价：止盈止损价格一经按固定基准（委托价 order_price）算定即为绝对价，
   不随跳空实际成交价漂移（与 product-pack.md 及实盘 App 一致）。
3. 时间轴（与 run_strict 完全一致）：
   - 有效期从信号日起算 h 个交易日，到期日下标 exp_pos = sig_pos + h（按交易日历）；
   - 入场窗口：sig_pos < pos < exp_pos（到期日当天不再开新仓）；
   - 出场窗口：fill_pos < pos <= exp_pos（T+1：成交当日不可卖，到期日先判止盈止损再收盘平）。
4. 未来函数硬护栏：历史路径重演所有读盘位置一律不得超过 max_read_pos（信号日在交易日历上的下标），
   任何一字跌停顺延若触及或越过该边界仍未平仓，整条路径判截尾（censored）丢弃，绝不读后续行情。
5. 平衡止盈快速算法与逐日暴力模拟在数学上严格等价（在封闭测试中由暴力参考实现全量对拍验证）。
"""

from bisect import bisect_left, bisect_right
import math
import statistics

PRICE_TICK = 0.01


def r2(x):
    return round(float(x) + 1e-9, 2)


def price_of(x):
    return r2(round(float(x) / PRICE_TICK) * PRICE_TICK)


def to_cents(x):
    return int(round(float(x) * 100.0 + 1e-6))


def from_cents(c):
    return r2(c / 100.0)


def is_yz_up(b, prev_close, limit_pct):
    """一字涨停（无法买入）：与 backtest._is_yz_up 完全一致（high==low 且涨幅 >= limit_pct）。"""
    if prev_close <= 0 or not b:
        return False
    return (float(b["high"]) == float(b["low"])
            and (float(b["close"]) / float(prev_close) - 1.0) >= limit_pct)


def is_yz_down(b, prev_close, limit_pct):
    """一字跌停（无法卖出）：与 backtest._is_yz_down 完全一致（high==low 且跌幅 <= -limit_pct）。"""
    if prev_close <= 0 or not b:
        return False
    return (float(b["high"]) == float(b["low"])
            and (float(b["close"]) / float(prev_close) - 1.0) <= -limit_pct)


def match_entry(b, prev_close, mode, trig, op, limit_pct=None):
    """单根 K 线入场触发与未含滑点成交价。

    返回 raw_px（未含滑点，调用方按需乘 1+slippage）；未触发或一字涨停不可买返回 None。
    与 backtest.run_strict 原入场循环逐行一致：
      突破：high >= trig → (open if open >= trig else op)
      回踩：low  <= trig → (open if open <= op else op)（等价 min(op, open)）
    """
    if b is None:
        return None
    if limit_pct is not None and is_yz_up(b, prev_close, limit_pct):
        return None
    trig = float(trig)
    op = float(op)
    if mode == "breakout":
        if float(b["high"]) >= trig:
            return float(b["open"]) if float(b["open"]) >= trig else op
        return None
    if float(b["low"]) <= trig:
        return float(b["open"]) if float(b["open"]) <= op else op
    return None


def match_exit(b, prev_close, stop, tp, is_expiry, limit_pct=None):
    """单根 K 线出场判定（出场窗口内调用，调用方保证在 fill_pos 之后）。

    返回 (raw_exit_px, outcome)；当日无法出场（一字跌停或未触发且非到期日）返回 (None, None)。
    严格顺序（与 run_strict 原出场循环逐行一致）：
      一字跌停不可卖 → open<=stop 止损 → open>=tp 止盈 → low<=stop 止损 → high>=tp 止盈 → 到期日收盘平
    """
    if b is None:
        return None, None
    if limit_pct is not None and is_yz_down(b, prev_close, limit_pct):
        return None, None
    stop = float(stop)
    tp = float(tp)
    o = float(b["open"])
    if o <= stop:
        return o, "止损"
    if tp is not None and o >= tp:
        return o, "止盈"
    if float(b["low"]) <= stop:
        return stop, "止损"
    if tp is not None and float(b["high"]) >= tp:
        return tp, "止盈"
    if is_expiry:
        return float(b["close"]), "到期平仓"
    return None, None


# ---------------------------------------------------------------- 历史路径重演（给定 L 和 W）

def build_cal_bars(bars, tdays):
    """把该股日 K 对齐到交易日历 tdays 上：返回 (cal_bars, cal_prev_close, pos_by_date)。

    cal_bars[k] 为交易日历第 k 天的 K 线 dict（停牌缺失为 None）；
    cal_prev_close[k] 为该根 K 前一根存在的日 K 收盘价（用于一字板判断）。
    """
    bmap = {}
    for b in bars:
        bmap[b["date"]] = b
    n = len(tdays)
    cal_bars = [None] * n
    cal_prev = [0.0] * n
    last_close = 0.0
    for k, d in enumerate(tdays):
        b = bmap.get(d)
        cal_bars[k] = b
        cal_prev[k] = last_close
        if b is not None:
            last_close = float(b["close"])
    pos_by_date = {d: k for k, d in enumerate(tdays)}
    return cal_bars, cal_prev, pos_by_date


def entry_trig_op_at(u, mode, cal_bars, cal_closes, high22_arr, ma20_arr, ma60_arr, params):
    """历史起点 u（交易日历下标，对应信号日收盘）的触发价 trigger 与委托价 order_price。

    公式与 calc_params 现行建仓分支纯日线口径完全一致（不调用未来数据，只用 <= u 的均线/高低点）。
    无法构造结构（如回踩下方无支撑）返回 None。
    """
    b = cal_bars[u]
    if b is None:
        return None
    last = float(b["close"])
    high22 = high22_arr[u]
    if high22 is None:
        return None
    if mode == "breakout":
        base = max(high22, last)
        trig = price_of(base * float(params["breakout_trig_mult"]))
        if trig - base < PRICE_TICK:
            trig = price_of(base + PRICE_TICK)
        op = price_of(trig * 1.003)
        if op > price_of(trig * 1.02):
            op = price_of(trig * 1.02)
        return trig, op

    cands = []
    m20 = ma20_arr[u]
    m60 = ma60_arr[u]
    if m20 and m20 < last * 0.999:
        cands.append(("MA20", price_of(m20)))
    if m60 and m60 < last * 0.999:
        cands.append(("MA60", price_of(m60)))
    if high22 < last * 0.999 and high22 > last * 0.9:
        cands.append(("前高转支撑", price_of(high22)))
    if not cands:
        return None
    cands.sort(key=lambda x: x[1], reverse=True)
    support = cands[0][1]
    trig = price_of(support * float(params["pullback_trig_mult"]))
    if trig >= last:
        trig = price_of(last * 0.998)
    op = price_of(trig)
    return trig, op


def simulate_hist_entry_only(u, h, mode, cal_bars, cal_prev, trig, op, limit_pct, t_sig):
    """只做入场模拟（与止损 L 和止盈 W 无关）：返回成交在日历上的下标 fill_pos，未成交返回 None。

    入场窗口严格为 u < pos < exp_pos（exp_pos = u + h），所有读盘下标均 < exp_pos <= t_sig。
    """
    exp_pos = u + h
    if exp_pos > t_sig:
        return None  # 结构性截断：整个路径窗口不允许越过信号日，直接不可用
    for pos in range(u + 1, exp_pos):
        b = cal_bars[pos]
        if b is None:
            continue
        px = match_entry(b, cal_prev[pos], mode, trig, op, limit_pct=limit_pct)
        if px is not None:
            return pos
    return None


def path_min_low_in_window(u, h, cal_bars):
    """信号日后 [u+1, u+h] 共 h 个日历位置内的最低价（跳过缺失 K；无 K 返回 None）。"""
    lo = None
    for pos in range(u + 1, u + h + 1):
        b = cal_bars[pos]
        if b is None:
            continue
        v = float(b["low"])
        if lo is None or v < lo:
            lo = v
    return lo


def compress_path_exit_threshold(fill_pos, exp_pos, op_price, stop_price, cal_bars, cal_prev,
                                 limit_pct, t_sig):
    """对固定止损价 stop_price，求该条已成交路径的「临界止盈价 B 分」与「超 B 后是否止损」标记。

    严格等价于逐日调用 match_exit（出场窗口 fill_pos < pos <= exp_pos）的以下事实：
      - 止盈结局的 tp 集合恒为区间 (0, B_cents]（单位：分）；
      - 当 tp > B_cents 时，若 stop_beyond=True 结局为「止损」，否则为「到期平仓」（含到期后顺延按收盘平）。

    一字跌停顺延只允许扫描到 t_sig（信号日）；若到 t_sig 仍无法平仓，返回 ("CENSORED", ...)。
    """
    sl_c = to_cents(stop_price)
    b_best = -10**9
    sl_beyond = False
    broke = False

    # 1) 正常出场窗口：fill_pos + 1 ... exp_pos（含到期日，到期日先看止盈止损再收盘平）
    for pos in range(fill_pos + 1, exp_pos + 1):
        if pos > t_sig:
            return "CENSORED", 0, True
        b = cal_bars[pos]
        if b is None:
            continue
        prev_c = cal_prev[pos]
        if limit_pct is not None and is_yz_down(b, prev_c, limit_pct):
            # 一字跌停当日无法卖出（与 run_strict continue 一致）
            continue
        o_c = to_cents(b["open"])
        l_c = to_cents(b["low"])
        hi_c = to_cents(b["high"])
        if o_c <= sl_c:
            # 开盘破止损：任何高于止损的合法止盈价都不可能在此日止盈 → 硬止损截断
            sl_beyond = True
            broke = True
            break
        if l_c <= sl_c:
            # 盘中破止损：仅当止盈价 <= 开盘价（开盘即止盈，早于盘中下跌）才能止盈
            b_best = max(b_best, o_c)
            sl_beyond = True
            broke = True
            break
        # 当日不破止损：止盈当且仅当止盈价 <= 最高价（涵盖开盘价止盈与盘中止盈）
        b_best = max(b_best, hi_c)

    # 2) 若未因止损截断，处理到期未平（exp_pos 一字跌停/缺 K）的顺延平仓：结局统一为「到期平仓」
    #    注意：若上面循环已在 exp_pos 当天按到期平仓处理过，此处无需再检查；
    #    为精确对齐 run_strict（out_days 循环到 d_exp 包含 d==d_exp 时 close 平，只有一字跌停或缺 K 才进入顺延），
    #    仅当「走到 exp_pos 那天因一字跌停或缺 K 未能卖出」时才需顺延确认能平掉。
    if not broke:
        b_exp = cal_bars[exp_pos] if exp_pos <= t_sig else None
        exp_unsellable = True
        if b_exp is not None:
            if limit_pct is None or not is_yz_down(b_exp, cal_prev[exp_pos], limit_pct):
                exp_unsellable = False
        if exp_unsellable:
            # 顺延找第一个可卖日按收盘平；绝不允许读到 t_sig 之后
            sold = False
            q = exp_pos + 1
            while q <= t_sig:
                bq = cal_bars[q]
                if bq is not None:
                    if limit_pct is None or not is_yz_down(bq, cal_prev[q], limit_pct):
                        sold = True
                        break
                q += 1
            if not sold:
                return "CENSORED", 0, True
            # 顺延期间出场记录为到期平仓（与 run_strict 顺延分支 outcome="到期平仓" 一致），
            # 对止盈计数无贡献：b_best 与 sl_beyond 保持不变即可（tp>B 时落入到期分支）。

    return b_best, sl_beyond, False


def simulate_one_path_brute(fill_pos, exp_pos, op_price, stop_price, tp_price, cal_bars, cal_prev,
                            limit_pct, t_sig):
    """暴力逐日参考实现（仅用于封闭测试对拍，绝不用于生产路径）。

    返回 (outcome, exit_pos, exit_px_raw) 或 ("截尾", -1, 0.0)。
    未成交由外层处理，本函数假定 fill_pos 已成交。
    """
    for pos in range(fill_pos + 1, exp_pos + 1):
        if pos > t_sig:
            return "截尾", -1, 0.0
        px, oc = match_exit(cal_bars[pos], cal_prev[pos], stop_price, tp_price,
                            is_expiry=(pos == exp_pos), limit_pct=limit_pct)
        if oc is not None:
            return oc, pos, px
    # exp_pos 因一字跌停/缺 K 未平 → 顺延按收盘平
    q = exp_pos + 1
    while q <= t_sig:
        bq = cal_bars[q]
        if bq is not None and (limit_pct is None or not is_yz_down(bq, cal_prev[q], limit_pct)):
            return "到期平仓", q, float(bq["close"])
        q += 1
    return "截尾", -1, 0.0


class ExpectCurve:
    """固定 h 与固定 L(h) 下，以委托价 op_i 为统一基准的单笔期望毛收益率查询器（O(log N) 精确查询）。

    对每条已成交历史路径 j，预先记录两个与止盈距离 w 无关的量：
      - delta_cents_j：止盈临界距离（分）。当止盈距离 w（对齐 0.01 元报价）满足 w_cents <= delta_cents_j 时，
        该路径结局为止盈，出场价按固定止盈价 tp_j = op_j + w（保守口径，不额外高估跳空止盈收益）；
      - nonwin_ret_j：当 w > delta_j（不止盈）时，按 match_exit / 到期或顺延收盘平规则得到的毛出场收益率
        (exit_px - op_j) / op_j（不扣往返成本，往返成本由调用方在均值后统一扣除，口径完全统一）。
    所有样本按 delta_cents 升序排列后，对任意 w 令 idx = bisect_left(deltas, w_cents)：
      - 止盈子集 [idx, n) 的收益率总和 = w * suffix_inv_op[idx]；
      - 非止盈子集 [0, idx) 的收益率总和 = prefix_nonwin_ret[idx]；
      故平均毛收益率 = (w * suffix_inv_op[idx] + prefix_nonwin_ret[idx]) / n。
    """

    def __init__(self, items):
        # items: list of (delta_cents, inv_op, nonwin_gross_ret)
        self.n = len(items)
        pairs = sorted(items, key=lambda x: x[0])
        self.deltas = [p[0] for p in pairs]
        self.suffix_inv_op = [0.0] * (self.n + 1)
        self.prefix_nonwin_ret = [0.0] * (self.n + 1)
        for k in range(self.n):
            self.prefix_nonwin_ret[k + 1] = self.prefix_nonwin_ret[k] + pairs[k][2]
        for k in range(self.n - 1, -1, -1):
            self.suffix_inv_op[k] = self.suffix_inv_op[k + 1] + pairs[k][1]

    def avg_gross_ret(self, w_dist):
        """返回 (平均毛收益率(小数), 止盈占比)。w_dist 单位元，按 0.01 元报价档取整。"""
        if self.n == 0:
            return 0.0, 0.0
        w_leg = round(round(float(w_dist) / 0.01) * 0.01, 2)
        w_cents = int(round(w_leg * 100.0))
        idx = bisect_left(self.deltas, w_cents)
        tp_cnt = self.n - idx
        sum_r = w_leg * self.suffix_inv_op[idx] + self.prefix_nonwin_ret[idx]
        return sum_r / self.n, tp_cnt / float(self.n)


def compress_path_for_expect(fill_pos, exp_pos, op_price, stop_price, cal_bars, cal_prev,
                             limit_pct, t_sig):
    """为期望曲线压缩单条已成交路径：返回 (delta_cents, nonwin_gross_ret, censored)。

    所有读盘位置严格 <= t_sig；到期因一字跌停顺延若越过 t_sig 仍无法平仓则返回 censored=True 丢弃。
    """
    sl_c = to_cents(stop_price)
    op_c = to_cents(op_price)
    b_best = -10**9
    broke = False
    nonwin_px = None

    for pos in range(fill_pos + 1, exp_pos + 1):
        if pos > t_sig:
            return 0, 0.0, True
        b = cal_bars[pos]
        if b is None:
            continue
        prev_c = cal_prev[pos]
        if limit_pct is not None and is_yz_down(b, prev_c, limit_pct):
            continue
        o_c = to_cents(b["open"])
        l_c = to_cents(b["low"])
        hi_c = to_cents(b["high"])
        if o_c <= sl_c:
            # 开盘破止损：任何合法 tp（> op > sl >= open）在此日均不可能止盈 → 止损截断
            nonwin_px = float(b["open"])
            broke = True
            break
        if l_c <= sl_c:
            # 盘中破止损：仅 tp <= open 能止盈（开盘先成交），tp > open 时盘中止损
            b_best = max(b_best, o_c)
            nonwin_px = float(stop_price)
            broke = True
            break
        # 当日未破止损：tp <= high 即止盈（含 open >= tp）
        b_best = max(b_best, hi_c)
        if pos == exp_pos:
            nonwin_px = float(b["close"])

    if not broke:
        b_exp = cal_bars[exp_pos] if exp_pos <= t_sig else None
        exp_sellable = (b_exp is not None and
                        (limit_pct is None or not is_yz_down(b_exp, cal_prev[exp_pos], limit_pct)))
        if exp_sellable:
            nonwin_px = float(b_exp["close"])
        else:
            # 到期日一字跌停/缺 K：顺延找第一个可卖日按收盘平（止盈止损已到期失效，结局记到期平仓）
            sold_px = None
            q = exp_pos + 1
            while q <= t_sig:
                bq = cal_bars[q]
                if bq is not None and (limit_pct is None or not is_yz_down(bq, cal_prev[q], limit_pct)):
                    sold_px = float(bq["close"])
                    break
                q += 1
            if sold_px is None:
                return 0, 0.0, True
            nonwin_px = sold_px

    ret_nonwin = (float(nonwin_px) - float(op_price)) / float(op_price)
    return int(b_best) - op_c, ret_nonwin, False


class BalanceCurveATR:
    """按 ATR 倍数（无量纲）比较的临界止盈曲线（修正历史 ATR 与当前 ATR 尺度混用 bug）。

    每条已成交历史路径 j 的临界止盈高度先除以【该历史起点当时的 ATR_u】得到 delta_atr_j，
    对候选止盈 ATR 倍数 w_atr：该路径止盈 ⟺ w_atr <= delta_atr_j。
    这样不同年份、不同股价水平的历史起点都在各自的波动率尺度上比较，与当前出卡乘 ATR_now 完全同构。
    """

    def __init__(self, items):
        # items: list of (delta_atr, sl_beyond)
        self.n = len(items)
        pairs = sorted((float(a), 1 if b else 0) for a, b in items)
        self.deltas = [p[0] for p in pairs]
        self.prefix_sl = [0] * (self.n + 1)
        for k in range(self.n):
            self.prefix_sl[k + 1] = self.prefix_sl[k] + pairs[k][1]

    def counts_atr(self, w_atr):
        if self.n == 0:
            return 0, 0, 0
        idx = bisect_left(self.deltas, float(w_atr))
        n_tp = self.n - idx
        n_sl = self.prefix_sl[idx]
        n_exp = idx - n_sl
        return n_tp, n_sl, n_exp


def solve_w_atr_for_target_tp(curve_atr, target_tp, w_min_atr, w_max_atr):
    """在 ATR 倍数空间求满足 n_tp >= ceil(target_tp*n) 的最大止盈 ATR 倍数 w_atr。"""
    n = curve_atr.n
    if n == 0:
        return None, {"root_exists": False}
    need_tp = int(math.ceil(float(target_tp) * n - 1e-9))
    tp0, _, _ = curve_atr.counts_atr(w_min_atr)
    if tp0 < need_tp:
        return None, {"root_exists": False, "n": n, "tp_at_wmin": tp0, "need_tp": need_tp}
    # 二分浮点（精度 1e-6 ATR 足够，最后按报价分取整）
    lo_w, hi_w = float(w_min_atr), float(w_max_atr)
    for _ in range(28):
        mid_w = (lo_w + hi_w) / 2.0
        tp_m, _, _ = curve_atr.counts_atr(mid_w)
        if tp_m >= need_tp:
            lo_w = mid_w
        else:
            hi_w = mid_w
    # 向下微收 1e-6 确保单调临界不被浮点尾差推翻
    w_star = max(float(w_min_atr), lo_w - 1e-6)
    ntp, nsl, nexp = curve_atr.counts_atr(w_star)
    info = {"root_exists": True, "n": n, "n_tp": ntp, "n_sl": nsl, "n_exp": nexp,
            "p_tp": ntp / n, "p_sl": nsl / n, "p_exp": nexp / n}
    return w_star, info


class BalanceCurve:
    """对固定 h 与固定 L(h) 构建的已成交样本临界止盈查询器（O(log N) 精确查询，与暴力逐日模拟严格等价）。

    数学关系：
      每条已成交路径 i 预先压缩出临界止盈绝对价 B_cents_i 与 sl_beyond_i。
      对止盈距离 w（单位分，w_cents = to_cents(W)），止盈价 tp_cents = op_cents_i + w_cents：
        - 止盈结局 ⟺ tp_cents <= B_cents_i  ⟺  w_cents <= (B_cents_i - op_cents_i) = delta_cents_i。
      因此当 w 增大（止盈挂远）时，满足 w_cents <= delta_cents_i 的样本只会变少（后缀），
      满足 w 的样本集合是「delta_cents >= w_cents」的后缀区间 [idx, n)（idx = bisect_left(deltas, w_cents)）：
        n_tp  = n - idx          （后缀全部止盈）
        n_sl  = prefix_sl[idx]   （前缀 [0, idx) 中不止盈且会止损的条数）
        n_exp = idx - n_sl       （前缀其余为到期平仓）
    """

    def __init__(self, records):
        # records: list of (op_cents, delta_cents, sl_beyond)
        self.n = len(records)
        pairs = sorted((int(rec[1]), 1 if rec[2] else 0) for rec in records)
        self.deltas = [p[0] for p in pairs]
        self.prefix_sl = [0] * (self.n + 1)
        for k in range(self.n):
            self.prefix_sl[k + 1] = self.prefix_sl[k] + pairs[k][1]

    def counts(self, w_dist):
        """给定止盈距离 w_dist（元，A 股最小报价 0.01 的整数倍），返回 (n_tp, n_sl, n_exp)。

        先对齐到合法 0.01 报价档位（与 price_of 的 tick 取整一致），保证按分整数比较零浮点误差。
        """
        if self.n == 0:
            return 0, 0, 0
        w_cents = int(round(round(float(w_dist) / 0.01) * 0.01 * 100.0))
        idx = bisect_left(self.deltas, w_cents)
        n_tp = self.n - idx
        n_sl = self.prefix_sl[idx]
        n_exp = idx - n_sl
        return n_tp, n_sl, n_exp

    def probs(self, w_dist):
        tp, sl, exp = self.counts(w_dist)
        n = self.n or 1
        return tp / n, sl / n, exp / n


def solve_w_for_target_tp(curve, target_tp, w_min, w_max_abs):
    """目标止盈兑现率约束下的最大止盈距离反解（O(log N)，精确整数分档位）。

    curve: BalanceCurve（counts(w) 给出精确 n_tp, n_sl, n_exp，n_tp 随 w 单调不增）。
    求满足 n_tp >= ceil(target_tp * n) 的最大止盈距离 w（元，0.01 整数倍）；
    若连最小止盈距离 w_min 都达不到目标止盈笔数，返回 (None, info)。
    """
    n = curve.n
    if n == 0:
        return None, {"root_exists": False}
    need_tp = int(math.ceil(float(target_tp) * n - 1e-9))
    w_min_c = max(1, int(round(float(w_min) * 100.0)))
    tp0, _, _ = curve.counts(w_min_c / 100.0)
    if tp0 < need_tp:
        return None, {"root_exists": False, "n": n, "tp_at_wmin": tp0, "need_tp": need_tp}

    lo_c = w_min_c
    hi_c = max(lo_c, int(round(float(w_max_abs) * 100.0)))
    while lo_c < hi_c:
        mid_c = (lo_c + hi_c + 1) // 2
        tp_m, _, _ = curve.counts(mid_c / 100.0)
        if tp_m >= need_tp:
            lo_c = mid_c
        else:
            hi_c = mid_c - 1
    w_star = round(lo_c / 100.0, 2)
    ntp, nsl, nexp = curve.counts(w_star)
    info = {"root_exists": True, "n": n, "n_tp": ntp, "n_sl": nsl, "n_exp": nexp,
            "p_tp": ntp / n, "p_sl": nsl / n, "p_exp": nexp / n}
    return w_star, info


def solve_balance_w(curve, w_min, w_max=None):
    """在给定 BalanceCurve 上精确求使 p_tp >= p_sl 且最接近平衡的止盈距离 W*。

    由于 w 为 0.01 元最小报价单位的整数倍，直接在唯一 delta_cents 档位上二分搜索，
    候选档位有限（≤ n），找到「刚好使 n_tp >= n_sl 的最小整数分档位」（或最接近 n_tp==n_sl 的档位）。
    若 D(w_min) = p_tp(w_min) - p_sl(w_min) <= 0：判定无正平衡点（返回 None）。
    """
    if curve.n == 0:
        return None, None
    w_min_c = max(1, int(round(float(w_min) * 100.0 + 1e-9)))
    tp0, sl0, _ = curve.counts(w_min_c / 100.0)
    if tp0 <= sl0:
        # 无根边界（方案 v2 3.4）：哪怕止盈压到最小护栏，止盈次数也不比止损多 → 不达标
        return None, {"n_tp": tp0, "n_sl": sl0, "root_exists": False}

    # 候选档：只需考虑所有不重复 delta_cents >= w_min_c，以及 w_min_c 本身（因为 counts(w) 在相邻 delta 之间是常数）
    lo_c, hi_c = w_min_c, max(max(curve.deltas), w_min_c + 1000)
    # 先在 [lo_c, hi_c] 上二分找最小的 w_c 使得 n_tp(w_c) >= n_sl(w_c) 的「右端点」反方向：
    # 当 w 增大时 n_tp 非增、n_sl 非减 → diff = n_tp - n_sl 单调不增。
    # 我们要找「满足 diff >= 0 的最大 w_c」（此时最接近平衡且 p_tp >= p_sl）。
    while lo_c < hi_c:
        mid_c = (lo_c + hi_c + 1) // 2
        tp, sl, _ = curve.counts(mid_c / 100.0)
        if tp >= sl:
            lo_c = mid_c
        else:
            hi_c = mid_c - 1
    w_star_c = lo_c
    ntp, nsl, nexp = curve.counts(w_star_c / 100.0)
    if ntp < nsl:
        # 理论上 lo_c >= w_min_c 且 D(w_min_c) > 0 不会发生，兜底防万一
        w_star_c = w_min_c
        ntp, nsl, nexp = curve.counts(w_star_c / 100.0)
    info = {"n_tp": ntp, "n_sl": nsl, "n_exp": nexp, "root_exists": True,
            "p_tp": round(ntp / curve.n, 6), "p_sl": round(nsl / curve.n, 6),
            "p_exp": round(nexp / curve.n, 6)}
    return w_star_c / 100.0, info
