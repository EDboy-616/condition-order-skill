#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件单方案历史回放（回测）引擎 —— 纯离线、确定性、仅用标准库。

用法:
    python scripts/backtest.py input.json [--out-dir 回测报告] [--tag 名称_代码]

input.json 字段（只需日线，按 input-schema.md 的 K 线格式）:
    code / name / equity / risk_pct / max_pos_pct / risk_mode（默认 fixed：固定风险预算，硬上限 1.5%）
    daily: {"nodes": [...]}  或直接数组；≥ 60 根，倒序或升序均可（自动归一化）
    m60_proxy: bool，默认 true —— 历史回放没有 60 分钟数据时，用近 20 日
               日线切片构造代理摆动点（详见 references/backtest-method.md）

回放规则（一期一卡 · 单账户串行，对齐一创智富通「智能交易」真实约束，见 references/backtest-method.md）：
  - 第 i 个交易日收市后，用当天及以前的数据按 calc_params 规则重算候选方案，
    再按技能的选择规则选出本期唯一方案；不使用任何未来数据。
  - 本期有效期 = hold_days 个交易日：触发窗口 i+1 … i+hold_days−1（到期日当天不再
    接新买：A 股 T+1，最后一天买进当天卖不掉，就做不到「下一期开始前一定空仓」）；
    盘中最低价 <= 触发价视为触发并按委托价成交（跳空按更低价）。
  - 成交次日起（T+1）监控出场，最晚看到到期日（i+hold_days）：
    开盘跳空越过止损/止盈按开盘价成交；同日两个价都摸到按「先止损」算。
  - 到期日仍持仓 → 当日 14:50 主动平仓（回测只有日线，14:50 价用到期日收盘价近似；
    日线分不出上下午，到期日盘中止盈止损仍按全天最高/最低判断，属已知近似）。
    记「到期平仓」。下一期只能从到期日收盘再出，
    期间无论止盈、止损还是未触发，都不再开新期（期与期不重叠）。
  - 没有可执行方案（观察）→ 空仓，5 个交易日后复核（与复核日同节奏）。
  - 全程扣佣金（万 1，最低 5 元）、过户费 0.001%（双向）、印花税 0.05%（卖出）。
  - 净值按成仓% 复利：eq *= 1 + 当期仓位% × pnl/(order_price×shares)。

不构成投资建议，历史统计不代表未来。
"""

import argparse
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import multiprocessing
from bisect import bisect_left, bisect_right
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import calc_params as CP  # noqa: E402
import precheck as PC  # noqa: E402

COMM = 0.0001
MIN_COMM = 5.0
STAMP = 0.0005
TRANSFER = 0.00001
# 到期平仓时刻：到期日 14:50 主动平仓；回测只有日线，价格用到期日收盘价近似
EXPIRY_FLAT_TIME = "14:50"

RULES = [
    ("pullback", "pullback"),
    ("breakout", "breakout"),
]
RULE_CN = {
    "pullback": "回踩",
    "breakout": "突破",
}


# ---------------------------------------------------------------- 数据与调用

def r2(x):
    return round(float(x) + 1e-9, 2)


def load_bars(obj):
    if isinstance(obj, dict):
        obj = obj.get("nodes") or obj.get("data") or []
    out = []
    for b in obj:
        close = b.get("close", b.get("last"))
        if close is None:
            continue
        out.append({
            "date": str(b.get("date") or b.get("time") or "")[:10],
            "open": float(b.get("open", close)),
            "high": float(b.get("high", close)),
            "low": float(b.get("low", close)),
            "close": float(close),
            "volume": float(b.get("volume", 0) or 0),
        })
    if len(out) >= 2 and out[0]["date"] > out[-1]["date"]:
        out.reverse()
    return out


def synth_m60(bars, days=20, per_day=4):
    """用日线切片构造代理 60 分钟序列：每天复制成 4 根同 OHLC。

    仅用于让 calc_params 的「摆动低/高点」识别退化到日线级别，
    不是在还原真实 60 分钟 K 线。"""
    seg = bars[-days:]
    out = []
    for b in seg:
        for k in range(per_day):
            out.append({
                "date": "%s %02d:00:00" % (b["date"], 10 + k),
                "open": b["open"], "high": b["high"], "low": b["low"],
                "close": b["close"], "volume": b["volume"] / per_day,
            })
    return out


def call_calc(payload):
    """进程内直调 calc_params.calc_dict（与命令行同一实现，无子进程开销）。"""
    try:
        return CP.calc_dict(payload)
    except CP.CalcError as e:
        raise ValueError(str(e))


# ---------------------------------------------------------------- 方案有效性

def target_rate(daily_long_bars, target_pct):
    med, cnt, rate = CP.empirical_horizon(daily_long_bars, target_pct,
                                          "up", max_h=60, min_samples=12)
    return rate if rate is not None else 0.0


def evaluate(out, daily_long, last):
    """建仓方案可执行粗筛（直接委托 calc_params.evaluate_plan 单源判断）。"""
    ev = CP.evaluate_plan(out, last)
    return ev["ok"], ev["score"], "tp_q%g" % float(CP.PARAMS["tp_q"])


# ---------------------------------------------------------------- 单笔回放

def leg_fee(px, shares, is_sell):
    amt = px * shares
    c = max(amt * COMM, MIN_COMM)
    t = amt * TRANSFER
    s = amt * STAMP if is_sell else 0.0
    return r2(c) + r2(t) + r2(s)


def simulate(bars, i, out):
    """以第 i 根（信号日收盘）为起点回放「一期」。返回 dict 或 None（尾部不足一整期）。

    一期一卡：触发窗口 i+1 … end−1（到期日当天不再接新买）；出场窗口 = 成交次日 … end；
    到期日 14:50 仍未出场 → 主动平仓（日线用 end 收盘价近似）。end = i + hold_days 即到期日，
    下一期只能从 end 收盘再出。
    """
    plan = out["plan"]
    hd = int(plan["hold_days"])
    n = len(bars)
    end = i + hd
    if end > n - 1:
        return None
    trig, op = plan["trigger"], plan["order_price"]
    stop, tp = plan["stop"], plan["take_profit"]
    shares = int(plan["shares"])
    rec = {
        "signal_date": bars[i]["date"], "rule": out["_rule"],
        "trigger": r2(trig), "order_price": r2(op), "stop": r2(stop),
        "take_profit": r2(tp), "shares": shares, "hold_days": hd,
        "pos_pct": out.get("metrics", {}).get("position_pct"),
        "fill_date": "", "fill_px": "", "exit_date": "", "exit_px": "",
        "outcome": "", "fees": 0.0, "pnl": 0.0, "R": "", "exit_idx": None,
        "fill_idx": None, "exit_time": "",
    }
    fill_idx = None
    fill_px = None
    mode = out.get("mode")
    for d in range(i + 1, end):            # 到期日当天不再接新买
        b = bars[d]
        if mode == "breakout":
            # 突破买入（买入止损）：盘中最高价摸到触发价才触发；
            # 高开按开盘价（更差），否则按委托价成交
            if b["high"] >= trig:
                fill_idx, fill_px = d, (b["open"] if b["open"] >= trig else op)
                break
        else:
            # 回踩买入（买入限价）：盘中最低价跌到触发价才触发；
            # 跳空低开按开盘价（更优）
            if b["low"] <= trig:
                fill_idx, fill_px = d, min(op, b["open"])
                break
    if fill_idx is None:
        rec["outcome"] = "未触发"
        return rec
    rec["fill_date"], rec["fill_px"], rec["fill_idx"] = (
        bars[fill_idx]["date"], r2(fill_px), fill_idx)
    exit_idx = exit_px = outcome = None
    for d in range(fill_idx + 1, end + 1):
        b = bars[d]
        if b["open"] <= stop:
            outcome, exit_px, exit_idx = "止损", b["open"], d
            break
        if b["open"] >= tp:
            outcome, exit_px, exit_idx = "止盈", b["open"], d
            break
        hit_stop, hit_tp = b["low"] <= stop, b["high"] >= tp
        if hit_stop:                       # 同日两者都中 → 按先止损（保守）
            outcome, exit_px, exit_idx = "止损", stop, d
            break
        if hit_tp:
            outcome, exit_px, exit_idx = "止盈", tp, d
            break
    if outcome is None:
        # 到期日 14:50 主动平仓（日线无分钟价，用当日收盘价近似）
        outcome, exit_px, exit_idx = "到期平仓", bars[end]["close"], end
        rec["exit_time"] = EXPIRY_FLAT_TIME
    fee_b = leg_fee(fill_px, shares, False)
    fee_s = leg_fee(exit_px, shares, True)
    fees = r2(fee_b + fee_s)
    pnl = r2((exit_px - fill_px) * shares - fees)
    risk_unit = (trig - stop) * shares
    rec.update({
        "exit_date": bars[exit_idx]["date"], "exit_px": r2(exit_px),
        "exit_idx": exit_idx, "outcome": outcome, "fees": fees, "pnl": pnl,
        "R": round(pnl / risk_unit, 2) if risk_unit > 0 else "",
    })
    return rec


# ---------------------------------------------------------------- 统计

def stats(rows, equity):
    filled = [r for r in rows if r["outcome"] not in ("未触发",)]
    cnt = {"期数": len(rows), "未触发": 0, "止盈": 0, "止损": 0, "到期平仓": 0}
    for r in rows:
        cnt[r["outcome"]] = cnt.get(r["outcome"], 0) + 1
    wins = cnt.get("止盈", 0)
    done = len(filled)
    pnls = [r["pnl"] for r in filled]
    rs = [r["R"] for r in filled if isinstance(r["R"], (int, float))]
    total = r2(sum(pnls)) if pnls else 0.0
    med = None
    if pnls:
        sp = sorted(pnls)
        med = r2(sp[done // 2]) if done % 2 else r2((sp[done // 2 - 1] + sp[done // 2]) / 2.0)
    return {
        "counts": cnt,
        "成交笔数": done,
        "胜率%": round(wins / done * 100, 1) if done else None,
        "平均盈亏元": r2(total / done) if done else None,
        "盈亏中位数元": med,
        "累计盈亏元": total,
        "累计收益率%": round(total / equity * 100, 2) if equity else None,
        "平均R": round(sum(rs) / len(rs), 2) if rs else None,
        "最大单笔盈利": max(pnls) if pnls else None,
        "最大单笔亏损": min(pnls) if pnls else None,
    }


def equity_curve(rows, base=100.0):
    """成仓% 复利净值：每期结算 eq *= 1 + (pos_pct/100) × pnl/(order_price×shares)。"""
    filled = [r for r in rows if r["outcome"] not in ("未触发",) and r["exit_idx"] is not None]
    curve, eq, peak, mdd = [], float(base), float(base), 0.0
    for r in filled:
        notional = float(r["order_price"]) * int(r["shares"])
        frac = float(r.get("pos_pct") or 0.0) / 100.0
        if notional > 0 and frac > 0:
            eq = eq * (1.0 + frac * float(r["pnl"]) / notional)
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak * 100.0)
        curve.append({"date": r["exit_date"], "equity": round(eq, 2)})
    return curve, round(mdd, 2), round(eq, 2)


def hold_bin(hd):
    if hd <= 5:
        return "≤5日"
    if hd <= 10:
        return "6-10日"
    if hd <= 20:
        return "11-20日"
    if hd <= 30:
        return "21-30日"
    return "31-60日"


# ---------------------------------------------------------------- 报告

def write_report(res, out_dir, tag):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, tag)
    s = res["summary"]
    c = s["counts"]
    eq0 = res["equity"]["base"]
    net_final = res["equity"]["final"]
    mdd = res["equity"]["max_drawdown"]

    def m2(x):
        return "{:,.2f}".format(x) if isinstance(x, (int, float)) else "—"

    def pc(x):
        return ("%s%%" % x) if x is not None else "—"
    L = []
    A = L.append
    A("# %s %s 条件单历史回放（一期一卡）" % (res["name"], res["code"].replace("sh", "").replace("sz", "")))
    A("%s | 样本 %s ~ %s | 初始权益 %s 元 | 交易日 %d 个 | 有方案 %d 期 | 观察 %d 次"
      % (res["as_of"], res["sample"]["start"], res["sample"]["end"],
         "{:,.0f}".format(res["settings"]["equity"]), res["sample"]["bars"],
         s["期数"], s["观察次数"]))
    A("")
    A("## 一句话结论")
    A("%d 期里有 %d 期成交（止盈 %d、止损 %d、到期平仓 %d），未触发 %d 期；"
      "胜率 %s，期末净值 %s（%+.2f%%），最大回撤 %s%%。"
      % (s["期数"], s["成交笔数"], c.get("止盈", 0), c.get("止损", 0), c.get("到期平仓", 0),
         c.get("未触发", 0), pc(s["胜率%"]), net_final, net_final - eq0, mdd))
    A("")
    A("## 总览（一期一卡：单账户串行，期与期不重叠）")
    A("| 指标 | 数值 |")
    A("|---|---|")
    A("| 有方案期数 / 观察次数 | %d / %d |" % (s["期数"], s["观察次数"]))
    A("| 成交 / 未触发 | %d / %d |" % (s["成交笔数"], c.get("未触发", 0)))
    A("| 止盈 / 止损 / 到期平仓 | %d / %d / %d |"
      % (c.get("止盈", 0), c.get("止损", 0), c.get("到期平仓", 0)))
    A("| 胜率（止盈 ÷ 成交） | %s |" % pc(s["胜率%"]))
    A("| 平均每期盈亏 / 中位数 / 平均R（50 万权益口径） | %s 元 / %s 元 / %s |"
      % (m2(s["平均盈亏元"]), m2(s["盈亏中位数元"]), s["平均R"]))
    A("| 最大单期盈利 / 最大单期亏损（50 万权益口径） | %s / %s 元 |"
      % (m2(s["最大单笔盈利"]), m2(s["最大单笔亏损"])))
    A("| 期末净值 / 最大回撤（成仓%% 复利，起点 100） | %s / %s%% |" % (net_final, mdd))
    A("| 累计盈亏 / 收益率（50 万固定权益参考，不复利） | %s 元 / %s%% |"
      % (m2(s["累计盈亏元"]), s["累计收益率%"]))
    A("")
    A("## 分规则表现（只统计被选中的期）")
    A("| 规则 | 选中期数 | 成交 | 止盈 | 止损 | 到期 | 胜率 | 平均盈亏 | 累计盈亏 |")
    A("|---|---|---|---|---|---|---|---|---|")
    for k, v in res["per_rule"].items():
        cc = v.get("counts") or {}
        A("| %s | %d | %d | %d | %d | %d | %s | %s | %s |"
          % (RULE_CN.get(k, k), v["选中期数"], v["成交笔数"], cc.get("止盈", 0),
             cc.get("止损", 0), cc.get("到期平仓", 0),
             pc(v["胜率%"]), m2(v["平均盈亏元"]), m2(v["累计盈亏元"])))
    A("")
    A("## 按有效期分组（按选中期的 hold_days 分档）")
    A("| 有效期 | 期数 | 成交 | 胜率 | 平均盈亏 | 累计盈亏 |")
    A("|---|---|---|---|---|---|")
    for k in ("≤5日", "6-10日", "11-20日", "21-30日", "31-60日"):
        v = res["by_hold"].get(k)
        if not v:
            continue
        A("| %s | %d | %d | %s | %s | %s |"
          % (k, v["方案数"], v["成交笔数"], pc(v["胜率%"]),
             m2(v["平均盈亏元"]), m2(v["累计盈亏元"])))
    A("")
    A("## 净值曲线（成仓% 复利，按出场日结算）")
    A("起点 100 → 期末 %s；%d 个结算点，完整数据见 `%s_权益曲线.csv`。"
      % (net_final, len(res["equity"]["points"]), os.path.basename(base)))
    A("")
    A("## 方法与假设（会改变结论的都在这里）")
    A("- 一期一卡、单账户串行：第 i 天收盘出卡（只用 ≤i 的数据），次日（i+1）起进入有效期监控，"
      "到第 hold_days 个交易日（到期日）收盘本期结束；下一次出卡只能在到期日收盘。")
    A("- 触发窗口 = i+1 … 到期日前一交易日（到期日当天不再接新买：A 股 T+1，最后一天买进当天卖不掉，"
      "就做不到「下一期开始前一定空仓」）；出场窗口 = 成交次日起 … 到期日。")
    A("- 期满未出场 → 到期日 14:50 主动平仓（到期平仓）；回测只有日线，14:50 价用到期日收盘价近似；"
      "到期日盘中止盈/止损仍按日线最高/最低判断（分不清 14:50 前后），属已知近似。"
      "每期最多一笔，期与期天然不重叠。")
    A("- 观察（两套都没过）→ 空仓，5 个交易日后复核（与复核日同节奏）。")
    A("- 成交假设：定价买入为限价单，盘中触及触发价即按委托价成交（跳空按开盘价）；"
      "止损/止盈跳空按开盘价；同日都摸到按先止损。未模拟涨跌停、停牌、一字板买不进卖不出。")
    A("- 触发只认连续竞价 09:30–11:30、13:00–14:57；日线回放无法分辨盘中时点，属近似。")
    A("- 触发后委托当日未成交作废（一创规则）；本引擎按「触发即成交」处理，仅在跳空处给价差。")
    A("- 60 分钟 K 线历史只能取到最近约 20 个交易日，回测的「60分钟前低」用近 20 日"
      "日线切片代理，与实盘 m60 支撑位存在差异。")
    A("- 净值 = 成仓% 复利：eq *= 1 + 当期仓位% × pnl ÷ (order_price × shares)；"
      "「累计盈亏」按 50 万固定权益、每期独立算股数，只作金额参考，不是净值口径。")
    A("- 样本期 %s 个交易日、共 %d 期；期数 <30 只能当方向参考。" % (res["sample"]["bars"], s["期数"]))
    A("")
    A("*本表为历史统计，不构成投资建议，不代表未来收益，不作收益承诺。*")
    md = "\n".join(L) + "\n"
    with open(base + "_回测.md", "w", encoding="utf-8") as f:
        f.write(md)
    # 明细 CSV
    cols = ["signal_date", "rule", "trigger", "order_price", "stop", "take_profit",
            "shares", "hold_days", "pos_pct", "fill_date", "fill_px", "exit_date",
            "exit_time", "exit_px", "outcome", "fees", "pnl", "R"]
    with open(base + "_明细.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in res["trades"]:
            w.writerow({k: r.get(k, "") for k in cols})
    with open(base + "_权益曲线.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "equity"])
        w.writerow(["起点", res["equity"]["base"]])
        for p in res["equity"]["points"]:
            w.writerow([p["date"], p["equity"]])
    with open(base + "_结果.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return base


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--out-dir", default="回测报告")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--rules", default=None,
                    help="逗号分隔规则名（pullback,breakout），缺省两套全跑；参数包「同卡规则」重放用")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    rules = RULES
    if a.rules:
        want = set(x.strip() for x in a.rules.split(",") if x.strip())
        rules = [r for r in RULES if r[0] in want]
        if not rules:
            print(json.dumps({"error": "--rules 未匹配到任何规则: %s" % a.rules},
                             ensure_ascii=False))
            sys.exit(1)

    with open(a.input, "r", encoding="utf-8") as f:
        d = json.load(f)

    code = d["code"]
    name = d.get("name", code)
    equity = float(d.get("equity", 500000))
    risk_pct = float(d.get("risk_pct", 1.5))
    max_pos_pct = max(0.0, min(float(d.get("max_pos_pct", 30)), float(CP.PARAMS["max_pos_pct"])))
    risk_mode = str(d.get("risk_mode") or "fixed").lower()
    if risk_mode not in ("fixed", "dynamic"):
        print(json.dumps({"error": "risk_mode 仅支持 fixed / dynamic，收到: %s" % risk_mode},
                         ensure_ascii=False))
        sys.exit(1)
    bars = load_bars(d["daily"])
    use_proxy = d.get("m60_proxy", True)
    dates = [b["date"] for b in bars]
    n = len(bars)
    if n < 60:
        print(json.dumps({"error": "日线不足 60 根（当前 %d），无法回放" % n}, ensure_ascii=False))
        sys.exit(1)

    warm = 21  # 22 根窗口含当天
    OBSERVE_STEP = int(CP.PARAMS.get("observe_step", 5))   # 观察（无方案）后复核间隔，统一读 PARAMS["observe_step"]
    trades = []        # 一期一条（未触发的期也记）
    per_rule_rows = {k: [] for k, _ in RULES}
    per_rule_plans = {k: 0 for k, _ in RULES}
    observe = 0
    tail_skips = 0

    # 一期一卡 · 单账户串行：下一期的信号日只能是上一期的到期日（i += hold_days）。
    i = warm
    while i < n:
        daily_win = bars[i - 21:i + 1]
        daily_long = bars[:i + 1]
        last = bars[i]["close"]
        base_payload = {
            "code": code, "name": name, "equity": equity,
            "risk_pct": risk_pct, "max_pos_pct": max_pos_pct, "risk_mode": risk_mode,
            "quote": {"last": last},
            "daily": {"nodes": list(reversed(daily_win))},
            "daily_long": {"nodes": list(reversed(daily_long))},
            "daily_hist": {"nodes": list(reversed(daily_long))},
            "trade_days": dates,
            "m60": {"nodes": list(reversed(synth_m60(daily_long))) if use_proxy else []},
        }
        evaluable = []
        for rk, mode in rules:
            p = dict(base_payload)
            p["mode"] = mode
            try:
                out = call_calc(p)
            except ValueError:
                continue
            out["_rule"] = rk
            ok, ev, _ = evaluate(out, daily_long, last)
            if ok:
                evaluable.append((ev if ev is not None else -9, rk, out))
        if not evaluable:
            observe += 1
            i += OBSERVE_STEP
            continue
        evaluable.sort(key=lambda x: x[0], reverse=True)
        ev, rk, out = evaluable[0]
        rec = simulate(bars, i, out)
        if rec is None:          # 尾部不足一整期：回放到此为止
            tail_skips += 1
            break
        per_rule_plans[rk] += 1
        per_rule_rows[rk].append(rec)
        trades.append(rec)
        i += int(out["plan"]["hold_days"])

    if not trades:
        print(json.dumps({"error": "样本内没有产生任何可执行方案，无法出回测"}, ensure_ascii=False))
        sys.exit(1)

    summary = stats(trades, equity)
    summary["期数"] = len(trades)
    summary["观察次数"] = observe
    summary["尾部不足一期"] = tail_skips
    # 未触发计在 counts 里，成交笔数不含未触发
    curve, mdd, final = equity_curve(trades)
    per_rule = {}
    for rk, _ in rules:
        pr = per_rule_rows[rk]
        st = stats(pr, equity) if pr else {
            "counts": {}, "成交笔数": 0, "胜率%": None, "平均盈亏元": None,
            "盈亏中位数元": None, "累计盈亏元": 0.0, "累计收益率%": None,
            "平均R": None, "最大单笔盈利": None, "最大单笔亏损": None}
        st["选中期数"] = per_rule_plans[rk]
        per_rule[rk] = st
    by_hold = {}
    for r in trades:
        b = hold_bin(int(r["hold_days"]))
        by_hold.setdefault(b, []).append(r)
    by_hold_out = {}
    for k, rows in by_hold.items():
        st = stats(rows, equity)
        by_hold_out[k] = {
            "方案数": len(rows), "成交笔数": st["成交笔数"],
            "胜率%": st["胜率%"], "平均盈亏元": st["平均盈亏元"],
            "累计盈亏元": st["累计盈亏元"],
        }

    res = {
        "code": code, "name": name, "as_of": dates[-1],
        "sample": {"start": dates[0], "end": dates[-1], "bars": n,
                   "first_signal": dates[warm]},
        "settings": {"equity": equity, "risk_pct": risk_pct,
                     "max_pos_pct": max_pos_pct, "risk_mode": risk_mode,
                     "m60_proxy": use_proxy,
                     "expiry_flat_time": EXPIRY_FLAT_TIME,
                     "expiry_price_proxy": "close",
                     "one_card_per_period": True, "observe_step": OBSERVE_STEP},
        "summary": summary,
        "per_rule": per_rule,
        "by_hold": by_hold_out,
        "equity": {"base": 100.0, "final": final, "max_drawdown": mdd,
                   "points": curve},
        "trades": trades,
    }

    if a.no_write:
        brief = {k: res[k] for k in ("code", "name", "as_of", "sample",
                                     "summary", "by_hold", "equity")}
        brief["per_rule"] = {k: {kk: vv for kk, vv in v.items()} for k, v in per_rule.items()}
        brief["equity_points"] = len(curve)
        print(json.dumps(brief, ensure_ascii=False, indent=1))
        return
    tag = a.tag or ("%s_%s_%s" % (date.today().isoformat(), name, code.replace("sh", "").replace("sz", "")))
    base = write_report(res, a.out_dir, tag)
    print(json.dumps({
        "ok": True, "report": base + "_回测.md",
        "detail_csv": base + "_明细.csv", "equity_csv": base + "_权益曲线.csv",
        "json": base + "_结果.json",
        "summary": summary,
        "equity_final": final, "max_drawdown_pct": mdd,
    }, ensure_ascii=False, indent=2))




# ================================================================ 严格回测引擎（dyn-5 定稿口径）

@contextlib.contextmanager
def temp_params(overrides=None):
    """临时覆盖 CP.PARAMS（单进程内串行使用；多进程隔离时各子进程独立），退出恢复原表。"""
    old = dict(CP.PARAMS)
    old_sw = CP.STRUCT_WIN
    try:
        if overrides:
            for k, v in overrides.items():
                if k not in CP.PARAMS:
                    raise KeyError("未知参数: %s" % k)
                CP.PARAMS[k] = v
            CP.STRUCT_WIN = int(CP.PARAMS["struct_win"])
        yield
    finally:
        CP.PARAMS.clear()
        CP.PARAMS.update(old)
        CP.STRUCT_WIN = old_sw


def leg_fee_exact(px, shares, is_sell):
    amt = px * shares
    return max(amt * COMM, MIN_COMM) + amt * TRANSFER + (amt * STAMP if is_sell else 0.0)


def _is_yz_up(b, prev_close, code):
    return (b["high"] == b["low"] and prev_close > 0
            and (b["close"] / prev_close - 1.0) >= PC.limit_pct(code))


def _is_yz_down(b, prev_close, code):
    return (b["high"] == b["low"] and prev_close > 0
            and (b["close"] / prev_close - 1.0) <= -PC.limit_pct(code))


def run_strict(bars, trade_days, code="", name="", start_date=None, end_date=None,
               param_overrides=None, init_equity=500000.0, slippage=0.001,
               liq_check=True, limit_board_check=True):
    """严格单账户单票串行回测（dyn-5 定稿口径）：

    - 信号日只用 <= 信号日 K 线（断言 bars[:i+1]）；真实现金账户复利（初始 50 万，精确费用）；
    - 一期一卡：信号日 cur_date 收盘出卡，到期日 d_exp 按真实交易日历 shift(cur_date, hold_days)；
      触发窗口 cur_date < d < d_exp，出场窗口 fill_date < d <= d_exp（T+1）；d_exp 未平仓按收盘平；
      下一张卡只在到期日收盘（或观察后 observe_step 个交易日收盘）出，且绝不早于实际平仓日；
    - 段末封口：d_exp > end_date 整期丢弃；停牌/一字跌停顺延平仓若实际平仓日 > end_date 也整期丢弃；
    - 买卖各收 0.1% 滑点（可调）；一字涨停不可买、一字跌停不可卖（按 precheck.limit_pct）；
    - 逐日可交易性：当日有 K 线、close >= 1.0、20 日日均成交额达 G4 门槛（未过视同观察）；
    - 最大回撤按每个交易日收盘账户总权益（现金 + 持仓市值）逐日盯市计算（正数幅度 %）；
      年均成交笔数 = 成交笔数 / (段内交易日数 / 244.0)。
    """
    with temp_params(param_overrides):
        if not bars:
            return None
        lim_d = end_date if end_date else bars[-1]["date"]
        bars_f = sorted([b for b in bars if b["date"] <= lim_d], key=lambda x: x["date"])
        if len(bars_f) < 25:
            return None
        bdates = [b["date"] for b in bars_f]
        bidx = {d: k for k, d in enumerate(bdates)}
        tdays = sorted(set(trade_days))
        end_date = lim_d
        start_date = start_date or tdays[0]
        seg_days = [d for d in tdays if start_date <= d <= end_date]
        T_seg = len(seg_days)
        if T_seg < 20:
            return None
        years = T_seg / 244.0

        def shift_td(d, n):
            p = bisect_right(tdays, d) + n - 1
            return tdays[p] if 0 <= p < len(tdays) else None

        max_pos_lim = float(CP.PARAMS["max_pos_pct"])
        hold_hi = int(CP.PARAMS["hold_hi"])
        observe_step = int(CP.PARAMS["observe_step"])
        risk_lim = float(CP.PARAMS["risk_pct"])
        g4_floor = float(PC.LIQ_FLOOR_STOCK)
        g4_ratio = float(PC.LIQ_RATIO)
        price_floor = float(PC.PRICE_FLOOR)

        cash = float(init_equity)
        cur_hold_shares = 0
        daily_eq_map = {}
        trades = []
        period_count = 0
        fill_count = 0
        observe_count = 0
        tail_skips = 0
        outcomes = {"止盈": 0, "止损": 0, "到期平仓": 0, "未触发": 0}
        plan_holds_all = []
        plan_holds_filled = []
        actual_hold_tdays = []
        all_plan_risk_pcts = []
        all_plan_pos_pcts = []
        filled_pos_pcts = []
        hold_eq_hi = 0
        hold_eq_15 = 0
        t_obs = 0
        t_unfilled_wait = 0
        t_trig_wait = 0
        t_holding = 0
        t_idle_after_exit = 0
        lookahead_checked = 0
        lookahead_violations = 0
        new_period_holding_violations = 0

        def count_seg_td(d_excl, d_incl):
            s0 = bisect_right(seg_days, d_excl)
            s1 = bisect_right(seg_days, d_incl)
            return max(0, s1 - s0)

        def next_bar_date_on_or_after(d):
            p = bisect_left(bdates, d)
            if p < len(bdates) and bdates[p] <= end_date:
                return bdates[p]
            return None

        # 找首个信号日
        cur_date = None
        for k, d in enumerate(bdates):
            if d >= start_date and k >= 21:
                cur_date = d
                break
        if cur_date is None or cur_date > end_date:
            cur_date = None

        while cur_date is not None and cur_date <= end_date:
            if cur_hold_shares != 0:
                new_period_holding_violations += 1
            i = bidx[cur_date]
            daily_hist = bars_f[:i + 1]
            daily_win = bars_f[max(0, i - 21):i + 1]
            last = bars_f[i]["close"]

            # 无未来函数自检
            lookahead_checked += 1
            if (daily_hist[-1]["date"] != cur_date
                    or any(b["date"] > cur_date for b in daily_hist)
                    or any(b["date"] > cur_date for b in daily_win)):
                lookahead_violations += 1

            # 逐日可交易性门槛（未过视同观察）
            tradable = (len(daily_hist) >= 22 and last >= price_floor)
            if tradable and liq_check:
                last20 = bars_f[max(0, i - 19):i + 1]
                amts = []
                for b in last20:
                    if b.get("amount") is not None:
                        amts.append(float(b["amount"]))
                    else:
                        amts.append(float(b["volume"]) * 100.0 * b["close"])
                adv20 = sum(amts) / len(amts)
                g4_thr = max(g4_floor, cash * (max_pos_lim / 100.0) / g4_ratio)
                if adv20 < g4_thr:
                    tradable = False

            if not tradable:
                observe_count += 1
                d_next_cal = shift_td(cur_date, observe_step)
                right_end = d_next_cal if (d_next_cal is not None and d_next_cal < end_date) else end_date
                t_obs += count_seg_td(cur_date, right_end)
                s0, s1 = bisect_right(seg_days, cur_date), bisect_right(seg_days, right_end)
                for k in range(s0, s1):
                    daily_eq_map[seg_days[k]] = cash
                cur_date = next_bar_date_on_or_after(d_next_cal) if d_next_cal else None
                continue

            equity_now = float(cash)
            base_payload = {
                "code": code, "name": name, "equity": round(equity_now, 2),
                "risk_pct": risk_lim,
                "max_pos_pct": max_pos_lim,
                "risk_mode": CP.PARAMS["risk_mode"],
                "quote": {"last": last},
                "daily": {"nodes": list(reversed(daily_win))},
                "daily_long": {"nodes": list(reversed(daily_hist))},
                "daily_hist": {"nodes": list(reversed(daily_hist))},
                "trade_days": tdays,
                "m60": {"nodes": list(reversed(synth_m60(daily_hist)))},
            }
            cands_exec = []
            for rk, mode in RULES:
                p = dict(base_payload)
                p["mode"] = mode
                try:
                    out = call_calc(p)
                except ValueError:
                    continue
                out["_rule"] = rk
                ev = CP.evaluate_plan(out, last)
                if ev["ok"]:
                    cands_exec.append((ev["score"], rk, out))

            if not cands_exec:
                observe_count += 1
                d_next_cal = shift_td(cur_date, observe_step)
                right_end = d_next_cal if (d_next_cal is not None and d_next_cal < end_date) else end_date
                t_obs += count_seg_td(cur_date, right_end)
                s0, s1 = bisect_right(seg_days, cur_date), bisect_right(seg_days, right_end)
                for k in range(s0, s1):
                    daily_eq_map[seg_days[k]] = cash
                cur_date = next_bar_date_on_or_after(d_next_cal) if d_next_cal else None
                continue

            cands_exec.sort(key=lambda x: x[0], reverse=True)
            _, rk, out = cands_exec[0]
            plan = out["plan"]
            hd = int(plan["hold_days"])
            trig = float(plan["trigger"])
            op = float(plan["order_price"])
            stop = float(plan["stop"])
            tp = float(plan["take_profit"])
            plan_sh = int(plan.get("shares") or 0)

            d_exp = shift_td(cur_date, hd)
            if d_exp is None or d_exp > end_date:
                tail_skips += 1
                s0, s1 = bisect_right(seg_days, cur_date), bisect_right(seg_days, end_date)
                for k in range(s0, s1):
                    daily_eq_map[seg_days[k]] = cash
                cur_date = None
                break

            next_cur_raw = next_bar_date_on_or_after(d_exp)
            s0 = bisect_right(seg_days, cur_date)
            s1 = bisect_left(seg_days, d_exp)
            win_days = seg_days[s0:s1]

            filled = False
            fill_date = None
            fill_px = None
            buy_cost = None
            fill_shares = 0
            cash_after_buy = cash

            for d in win_days:
                if d not in bidx:
                    continue
                ii = bidx[d]
                b = bars_f[ii]
                prev_c = bars_f[ii - 1]["close"] if ii > 0 else b["open"]
                if limit_board_check and _is_yz_up(b, prev_c, code):
                    continue
                raw_px = None
                if rk == "breakout":
                    if b["high"] >= trig:
                        raw_px = b["open"] if b["open"] >= trig else op
                else:
                    if b["low"] <= trig:
                        raw_px = b["open"] if b["open"] <= op else op
                if raw_px is None:
                    continue
                fpx = raw_px * (1.0 + slippage)
                sh = min(plan_sh, int((cash / (fpx * 1.0012)) // 100) * 100)
                while sh >= 100:
                    cost = fpx * sh + leg_fee_exact(fpx, sh, False)
                    if cost <= cash + 1e-6:
                        break
                    sh -= 100
                if sh < 100:
                    continue
                filled = True
                fill_date = d
                fill_px = fpx
                buy_cost = cost
                fill_shares = sh
                cash_after_buy = cash - cost
                break

            if filled:
                cur_hold_shares = fill_shares
            period_count += 1
            plan_holds_all.append(hd)
            if hd >= hold_hi:
                hold_eq_hi += 1
            if hd == 15:
                hold_eq_15 += 1
            if equity_now > 0 and plan_sh > 0:
                all_plan_risk_pcts.append((op - stop) * plan_sh / equity_now * 100.0)
                all_plan_pos_pcts.append(op * plan_sh / equity_now * 100.0)

            if not filled:
                outcomes["未触发"] += 1
                right_end = next_cur_raw if next_cur_raw is not None else end_date
                t_unfilled_wait += count_seg_td(cur_date, right_end)
                s_r0, s_r1 = bisect_right(seg_days, cur_date), bisect_right(seg_days, right_end)
                for k in range(s_r0, s_r1):
                    daily_eq_map[seg_days[k]] = cash
                cur_date = next_cur_raw
                continue

            # 出场窗口：fill_date < d <= d_exp
            o0 = bisect_right(seg_days, fill_date)
            o1 = bisect_right(seg_days, d_exp)
            out_days = seg_days[o0:o1]
            exit_date = None
            exit_px = None
            outcome = None

            for d in out_days:
                if d not in bidx:
                    continue
                ii2 = bidx[d]
                bb = bars_f[ii2]
                pc2 = bars_f[ii2 - 1]["close"] if ii2 > 0 else bb["open"]
                if limit_board_check and _is_yz_down(bb, pc2, code):
                    continue
                raw_ex = None
                oc = None
                if bb["open"] <= stop:
                    raw_ex, oc = bb["open"], "止损"
                elif bb["open"] >= tp:
                    raw_ex, oc = bb["open"], "止盈"
                elif bb["low"] <= stop:
                    raw_ex, oc = stop, "止损"
                elif bb["high"] >= tp:
                    raw_ex, oc = tp, "止盈"
                elif d == d_exp:
                    raw_ex, oc = bb["close"], "到期平仓"
                if raw_ex is not None:
                    exit_px = raw_ex * (1.0 - slippage)
                    exit_date = d
                    outcome = oc
                    break

            if exit_date is None:
                q = bisect_right(bdates, d_exp)
                while q < len(bdates):
                    dd = bdates[q]
                    bb = bars_f[q]
                    pc2 = bars_f[q - 1]["close"] if q > 0 else bb["open"]
                    if not (limit_board_check and _is_yz_down(bb, pc2, code)):
                        exit_px = bb["close"] * (1.0 - slippage)
                        exit_date = dd
                        outcome = "到期平仓"
                        break
                    q += 1

            if exit_date is None or exit_date > end_date:
                period_count -= 1
                plan_holds_all.pop()
                if hd >= hold_hi:
                    hold_eq_hi -= 1
                if hd == 15:
                    hold_eq_15 -= 1
                cur_hold_shares = 0
                # 回滚本笔刚累计的计划风险记录（与 period_count 对齐）
                if all_plan_risk_pcts:
                    all_plan_risk_pcts.pop()
                    all_plan_pos_pcts.pop()
                tail_skips += 1
                s_r0, s_r1 = bisect_right(seg_days, cur_date), bisect_right(seg_days, end_date)
                for k in range(s_r0, s_r1):
                    daily_eq_map[seg_days[k]] = equity_now
                cur_date = None
                break

            fee_sell = leg_fee_exact(exit_px, fill_shares, True)
            proceeds = exit_px * fill_shares - fee_sell
            pnl = proceeds - buy_cost
            cash_new = cash_after_buy + proceeds
            outcomes[outcome] += 1
            fill_count += 1
            plan_holds_filled.append(hd)
            held_td = bisect_right(tdays, exit_date) - bisect_right(tdays, fill_date)
            actual_hold_tdays.append(held_td)

            filled_pos_pct = buy_cost / equity_now * 100.0 if equity_now > 0 else 0.0
            filled_pos_pcts.append(filled_pos_pct)
            plan_risk_fill_pct = (op - stop) * fill_shares / equity_now * 100.0 if equity_now > 0 else 0.0

            # 下一出卡日绝不早于实际平仓日（保证新周期开始 100% 空仓）
            next_cur = next_cur_raw
            if next_cur is None or next_cur < exit_date:
                next_cur = exit_date if exit_date <= end_date else None
            right_end = next_cur if next_cur is not None else end_date
            r_end = bisect_right(seg_days, right_end)

            f_idx = bisect_left(seg_days, fill_date)
            e_idx = bisect_left(seg_days, exit_date)
            # 1) cur_date < d < fill_date：等触发
            end1 = min(f_idx, r_end)
            for k in range(s0, end1):
                daily_eq_map[seg_days[k]] = equity_now
            t_trig_wait += max(0, end1 - s0)
            # 2) fill_date <= d < exit_date：持仓收盘盯市
            start2 = max(s0, f_idx)
            end2 = min(e_idx, r_end)
            for k in range(start2, end2):
                d = seg_days[k]
                px_c = bars_f[bidx[d]]["close"] if d in bidx else bars_f[bisect_right(bdates, d) - 1]["close"]
                daily_eq_map[d] = cash_after_buy + fill_shares * px_c
            t_holding += max(0, end2 - start2)
            # 3) exit_date <= d <= right_end：已平仓，空仓现金
            start3 = max(s0, e_idx)
            for k in range(start3, r_end):
                daily_eq_map[seg_days[k]] = cash_new
            t_idle_after_exit += max(0, r_end - start3)

            cash = cash_new
            cur_hold_shares = 0
            trades.append({
                "signal_date": cur_date, "fill_date": fill_date, "exit_date": exit_date,
                "rule": rk, "pnl": round(pnl, 2), "ret_pct": pnl / buy_cost * 100.0 if buy_cost else 0.0,
                "outcome": outcome, "hold_days": hd, "held_td": held_td,
                "shares": fill_shares, "fill_px": round(fill_px, 4), "exit_px": round(exit_px, 4),
                "plan_risk_pct": round(plan_risk_fill_pct, 4), "pos_cost_pct": round(filled_pos_pct, 4),
            })
            cur_date = next_cur

        # 补齐 seg_days 上未覆盖的日期（如段末封口后的尾巴）
        last_eq = init_equity
        for d in seg_days:
            if d in daily_eq_map:
                last_eq = daily_eq_map[d]
            else:
                daily_eq_map[d] = last_eq
        eq_seq = [daily_eq_map[d] for d in seg_days]
        peak = eq_seq[0]
        mdd_pct = 0.0
        for v in eq_seq:
            if v > peak:
                peak = v
            dd = (peak - v) / peak * 100.0 if peak > 0 else 0.0
            if dd > mdd_pct:
                mdd_pct = dd

        total_ret = (eq_seq[-1] / init_equity - 1.0) * 100.0
        ann_trades = fill_count / years
        avg_plan_hold = sum(plan_holds_all) / len(plan_holds_all) if plan_holds_all else 0.0
        avg_plan_hold_f = sum(plan_holds_filled) / len(plan_holds_filled) if plan_holds_filled else 0.0
        avg_hold_act = sum(actual_hold_tdays) / len(actual_hold_tdays) if actual_hold_tdays else 0.0
        calmar_like = (total_ret / mdd_pct) if mdd_pct > 1e-9 else (999.0 if total_ret > 0 else 0.0)

        t_sum_used = t_obs + t_unfilled_wait + t_trig_wait + t_holding + t_idle_after_exit
        over_15 = sum(1 for x in all_plan_risk_pcts if x > risk_lim + 1e-6)
        over_30 = sum(1 for x in all_plan_pos_pcts if x > max_pos_lim + 1e-6)

        return {
            "code": code, "name": name, "start_date": start_date, "end_date": end_date,
            "T_seg": T_seg, "years": round(years, 4),
            "init_equity": init_equity, "final_equity": round(eq_seq[-1], 2),
            "total_return_pct": round(total_ret, 4), "mdd_pct": round(mdd_pct, 4),
            "ret_dd_ratio": round(calmar_like, 4),
            "n_periods": period_count, "n_fills": fill_count,
            "hold_eq_hi_n": hold_eq_hi, "hold_eq_15_n": hold_eq_15,
            "avg_trade_ret_pct": round(sum(t["ret_pct"] for t in trades) / len(trades), 4) if trades else None,
            "annual_trades": round(ann_trades, 4),
            "avg_hold_plan_days": round(avg_plan_hold, 3),
            "avg_hold_plan_days_filled": round(avg_plan_hold_f, 3),
            "avg_hold_actual_days": round(avg_hold_act, 3),
            "win_rate_pct": round(outcomes["止盈"] / fill_count * 100.0, 2) if fill_count else None,
            "outcomes": outcomes,
            "hold_eq_hi_ratio": round(hold_eq_hi / period_count * 100.0, 2) if period_count else 0.0,
            "hold_eq_15_ratio": round(hold_eq_15 / period_count * 100.0, 2) if period_count else 0.0,
            "observe_count": observe_count, "tail_skips": tail_skips,
            "time_share_pct": {
                "obs": round(t_obs / max(1, T_seg - 1) * 100.0, 2),
                "unfilled_wait": round(t_unfilled_wait / max(1, T_seg - 1) * 100.0, 2),
                "trig_wait": round(t_trig_wait / max(1, T_seg - 1) * 100.0, 2),
                "holding": round(t_holding / max(1, T_seg - 1) * 100.0, 2),
                "idle_after_exit": round(t_idle_after_exit / max(1, T_seg - 1) * 100.0, 2),
                "accounted": round(t_sum_used / max(1, T_seg - 1) * 100.0, 2),
            },
            "max_plan_risk_pct": round(max(all_plan_risk_pcts) if all_plan_risk_pcts else 0.0, 4),
            "over_risk_ratio_pct": round(over_15 / len(all_plan_risk_pcts) * 100.0, 4) if all_plan_risk_pcts else 0.0,
            "max_plan_pos_pct": round(max(all_plan_pos_pcts + filled_pos_pcts) if (all_plan_pos_pcts or filled_pos_pcts) else 0.0, 4),
            "over_pos_ratio_pct": round(over_30 / len(all_plan_pos_pcts) * 100.0, 4) if all_plan_pos_pcts else 0.0,
            "lookahead_checked": lookahead_checked, "lookahead_violations": lookahead_violations,
            "new_period_holding_violations": new_period_holding_violations,
            "trades": trades,
            "daily_eq": [[d, round(daily_eq_map[d], 2)] for d in seg_days],
        }


def _strict_worker(args):
    (code, name, bars, trade_days, start_date, end_date, param_overrides, kw) = args
    return run_strict(bars, trade_days, code=code, name=name, start_date=start_date,
                      end_date=end_date, param_overrides=param_overrides, **kw)


def eval_stocks_parallel(items, trade_days, start_date, end_date, param_overrides=None,
                         workers=8, **kw):
    """多进程并行跑一组股票（ProcessPool 隔离 PARAMS，安全无全局串扰）。保持输入顺序返回。"""
    tasks = []
    for it in items:
        tasks.append((it["code"], it.get("name", it["code"]), it["bars"], trade_days,
                      start_date, end_date, param_overrides, kw))
    if not items:
        return []
    if workers <= 1:
        return [_strict_worker(t) for t in tasks]
    with multiprocessing.Pool(processes=workers) as pool:
        out = pool.map(_strict_worker, tasks, chunksize=2)
    return [r for r in out if r is not None]


if __name__ == "__main__":
    main()
