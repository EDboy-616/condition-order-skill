#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件单方案历史回放（回测）引擎 —— 纯离线、确定性、仅用标准库。

用法:
    python scripts/backtest.py input.json [--out-dir 回测报告] [--tag 名称_代码]

input.json 字段（只需日线，按 input-schema.md 的 K 线格式）:
    code / name / equity / risk_pct / max_pos_pct
    daily: {"nodes": [...]}  或直接数组；≥ 60 根，倒序或升序均可（自动归一化）
    m60_proxy: bool，默认 true —— 历史回放没有 60 分钟数据时，用近 20 日
               日线切片构造代理摆动点（详见 references/backtest-method.md）

回放规则（对齐一创智富通「智能交易」真实约束，资料见 references/backtest-method.md）：
  - 历史每个交易日收市后，用当天及以前的数据按 calc_params 规则重算四套方案，
    再按技能的选择规则选出当天唯一方案；不使用任何未来数据。
  - 次日开始挂「定价买入」：有效期为方案的 hold_days 个交易日；
    盘中最低价 <= 触发价视为触发并按委托价成交（跌空按更低价）。
  - 成交次日起（T+1）监控出场，窗口到信号日 + hold_days 个交易日为止：
    开盘跳空越过止损/止盈按开盘价成交；同日两个价都摸到按「先止损」算。
  - 窗口结束仍未出场 → 按到期日收盘价平仓；若最后一天才成交 → 记「到期未平」。
  - 全程扣佣金（万 1，最低 5 元）、过户费 0.001%（双向）、印花税 0.05%（卖出）。
  - 每个交易日只计一套方案；同时输出「不重叠口径」（一笔成交后到出场前不再开新单）。

不构成投资建议，历史统计不代表未来。
"""

import argparse
import csv
import io
import json
import os
import sys
import tempfile
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import calc_params as CP  # noqa: E402

COMM = 0.0001
MIN_COMM = 5.0
STAMP = 0.0005
TRANSFER = 0.00001

RULES = [
    ("pullback_std", "pullback", False),
    ("pullback_agg", "pullback", True),
    ("breakout_std", "breakout", False),
    ("breakout_agg", "breakout", True),
]
RULE_CN = {
    "pullback_std": "回踩·稳健",
    "pullback_agg": "回踩·激进",
    "breakout_std": "突破·稳健",
    "breakout_agg": "突破·激进",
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
    """进程内调用 calc_params.main()，捕获 JSON 或 SystemExit 错误。"""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
        path = f.name
    old_argv, old_stdout = sys.argv, sys.stdout
    buf = io.StringIO()
    try:
        sys.argv = ["calc_params.py", path]
        sys.stdout = buf
        try:
            CP.main()
        except SystemExit:
            pass
        finally:
            sys.argv, sys.stdout = old_argv, old_stdout
        txt = buf.getvalue().strip()
        if not txt:
            raise ValueError("calc_params 无输出")
        obj = json.loads(txt)
        if "error" in obj:
            raise ValueError(obj["error"])
        return obj
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# ---------------------------------------------------------------- 方案有效性

def target_rate(daily_long_bars, target_pct):
    med, cnt, rate = CP.empirical_horizon(daily_long_bars, target_pct,
                                          "up", max_h=60, min_samples=12)
    return rate if rate is not None else 0.0


def evaluate(out, daily_long, last):
    """按技能第 6 节的三级筛选，判定这套方案当天是否「可执行」。

    稳健：赔率 >=2 且 止盈达成率 >=50%
    激进：expectancy >0（且脚本未给出「不建议执行/建议放弃」）
    返回 (ok, expectancy_元每股, note)
    """
    plan, m = out["plan"], out["metrics"]
    warns = out.get("warnings") or []
    hard_bad = any(("建议放弃" in w) or ("不建议执行" in w) or ("不成立" in w)
                   for w in warns)
    trig, stop, tp = plan.get("trigger"), plan.get("stop"), plan.get("take_profit")
    shares = plan.get("shares") or 0
    if not trig or stop is None or not tp or shares <= 0:
        return False, None, "无有效价位或股数为0"
    rr = m.get("risk_reward")
    rule = out.get("plan")
    aggressive = bool(m.get("aggressive"))
    if aggressive:
        ev = m.get("expectancy")
        wr = m.get("win_rate")
        ok = (ev is not None and ev > 0 and wr is not None and wr >= 42
              and not hard_bad)
        return ok, ev, "aggressive"
    tgt_pct = abs(tp - last) / last * 100.0
    rate = target_rate(daily_long, tgt_pct)
    ev = rate * (tp - trig) - (1 - rate) * (trig - stop)
    ok = (rr is not None and rr >= 2.0 and rate >= 0.5 and not hard_bad)
    return ok, ev, "steady"


# ---------------------------------------------------------------- 单笔回放

def leg_fee(px, shares, is_sell):
    amt = px * shares
    c = max(amt * COMM, MIN_COMM)
    t = amt * TRANSFER
    s = amt * STAMP if is_sell else 0.0
    return r2(c) + r2(t) + r2(s)


def simulate(bars, i, out):
    """以第 i 根（信号日收盘）为起点回放一笔。返回 dict 或 None(尾部数据不足)。"""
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
        "fill_date": "", "fill_px": "", "exit_date": "", "exit_px": "",
        "outcome": "", "fees": 0.0, "pnl": 0.0, "R": "", "exit_idx": None,
        "fill_idx": None,
    }
    fill_idx = None
    fill_px = None
    for d in range(i + 1, end + 1):
        b = bars[d]
        if b["low"] <= trig:
            fill_idx, fill_px = d, min(op, b["open"])
            break
    if fill_idx is None:
        rec["outcome"] = "未触发"
        return rec
    rec["fill_date"], rec["fill_px"], rec["fill_idx"] = (
        bars[fill_idx]["date"], r2(fill_px), fill_idx)
    if fill_idx == end:
        exit_idx, exit_px, outcome = end, bars[end]["close"], "到期未平"
    else:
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
            outcome, exit_px, exit_idx = "到期平仓", bars[end]["close"], end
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
    cnt = {"总信号": len(rows), "未触发": 0, "止盈": 0, "止损": 0,
           "到期平仓": 0, "到期未平": 0}
    for r in rows:
        cnt[r["outcome"]] = cnt.get(r["outcome"], 0) + 1
    wins = cnt.get("止盈", 0)
    done = len(filled)
    pnls = [r["pnl"] for r in filled]
    rs = [r["R"] for r in filled if isinstance(r["R"], (int, float))]
    total = r2(sum(pnls)) if pnls else 0.0
    return {
        "counts": cnt,
        "成交笔数": done,
        "胜率%": round(wins / done * 100, 1) if done else None,
        "平均盈亏元": r2(total / done) if done else None,
        "盈亏中位数元": r2(sorted(pnls)[done // 2]) if done else None,
        "累计盈亏元": total,
        "累计收益率%": round(total / equity * 100, 2) if equity else None,
        "平均R": round(sum(rs) / len(rs), 2) if rs else None,
        "最大单笔盈利": max(pnls) if pnls else None,
        "最大单笔亏损": min(pnls) if pnls else None,
    }


def equity_curve(rows, equity):
    filled = [r for r in rows if r["outcome"] not in ("未触发",) and r["exit_idx"] is not None]
    filled.sort(key=lambda r: (r["exit_idx"], r["signal_date"]))
    curve, eq, peak, mdd = [], float(equity), float(equity), 0.0
    for r in filled:
        eq = round(eq + r["pnl"], 2)
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
        curve.append({"date": r["exit_date"], "equity": eq})
    return curve, r2(mdd), r2(eq)


def non_overlap(rows):
    chosen, block_until = [], -1
    for r in rows:
        if r["fill_idx"] is None:
            continue  # 未触发不占坑
        if r["fill_idx"] <= block_until:
            continue
        chosen.append(r)
        if r["exit_idx"] is not None:
            block_until = r["exit_idx"]
    return chosen


def hold_bin(hd):
    if hd <= 5:
        return "≤5日"
    if hd <= 10:
        return "6-10日"
    if hd <= 20:
        return "11-20日"
    return "21-30日"


# ---------------------------------------------------------------- 报告

def write_report(res, out_dir, tag):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, tag)
    s = res["summary"]
    c = s["counts"]
    eq = res["equity"]["equity"]

    def m2(x):
        return "{:,.2f}".format(x) if isinstance(x, (int, float)) else "—"

    def pc(x):
        return ("%s%%" % x) if x is not None else "—"
    L = []
    A = L.append
    A("# %s %s 条件单历史回放" % (res["name"], res["code"].replace("sh", "").replace("sz", "")))
    A("%s | 样本 %s ~ %s | 权益 %s 元 | 信号日 %d 个 | 有效方案 %d 个"
      % (res["as_of"], res["sample"]["start"], res["sample"]["end"],
         "{:,.0f}".format(eq), res["sample"]["signal_days"], s["有效方案日"]))
    A("")
    A("## 一句话结论")
    A("样本期 %s 个信号日里选出有效方案 %d 天，实际成交 %d 笔：止盈 %d、止损 %d、到期平仓 %d、到期未平 %d，"
      "胜率 %s，平均每笔 %s 元，累计 %s 元（占初始权益 %s%%）。"
      % (res["sample"]["signal_days"], s["有效方案日"], s["成交笔数"],
         c.get("止盈", 0), c.get("止损", 0), c.get("到期平仓", 0), c.get("到期未平", 0),
         pc(s["胜率%"]), m2(s["平均盈亏元"]), m2(s["累计盈亏元"]), s["累计收益率%"]))
    A("")
    A("## 总览（重叠口径：每天一套方案，信号可重叠）")
    A("| 指标 | 数值 |")
    A("|---|---|")
    A("| 有效方案日 / 未触发 / 成交 | %d / %d / %d |" % (s["有效方案日"], c.get("未触发", 0), s["成交笔数"]))
    A("| 止盈 / 止损 / 到期平仓 / 到期未平 | %d / %d / %d / %d |"
      % (c.get("止盈", 0), c.get("止损", 0), c.get("到期平仓", 0), c.get("到期未平", 0)))
    A("| 胜率（止盈÷成交） | %s |" % pc(s["胜率%"]))
    A("| 平均每笔盈亏 / 中位数 / 平均R | %s 元 / %s 元 / %s |"
      % (m2(s["平均盈亏元"]), m2(s["盈亏中位数元"]), s["平均R"]))
    A("| 最大单笔盈利 / 最大单笔亏损 | %s / %s 元 |" % (m2(s["最大单笔盈利"]), m2(s["最大单笔亏损"])))
    A("| 累计盈亏 / 收益率（对权益） | %s 元 / %s%% |" % (m2(s["累计盈亏元"]), s["累计收益率%"]))
    A("| 期末权益 / 最大回撤 | {:,.0f} 元 / {:,.0f} 元 |".format(
        res["equity"]["final"], res["equity"]["max_drawdown"]))
    A("")
    A("## 分规则表现（各规则只在通过筛选的日子里计一笔）")
    A("| 规则 | 有效方案 | 成交 | 止盈 | 止损 | 到期 | 胜率 | 平均盈亏 | 累计盈亏 |")
    A("|---|---|---|---|---|---|---|---|---|")
    for k, v in res["per_rule"].items():
        cc = v["counts"]
        A("| %s | %d | %d | %d | %d | %d | %s | %s | %s |"
          % (RULE_CN.get(k, k), v["有效方案日"], v["成交笔数"], cc.get("止盈", 0),
             cc.get("止损", 0), cc.get("到期平仓", 0) + cc.get("到期未平", 0),
             pc(v["胜率%"]), m2(v["平均盈亏元"]), m2(v["累计盈亏元"])))
    A("")
    A("## 按有效期分组（hold_days）")
    A("| 有效期 | 方案数 | 成交 | 胜率 | 平均盈亏 | 累计盈亏 |")
    A("|---|---|---|---|---|---|")
    for k in ("≤5日", "6-10日", "11-20日", "21-30日"):
        v = res["by_hold"].get(k)
        if not v:
            continue
        A("| %s | %d | %d | %s | %s | %s |"
          % (k, v["方案数"], v["成交笔数"], pc(v["胜率%"]),
             m2(v["平均盈亏元"]), m2(v["累计盈亏元"])))
    A("")
    A("## 不重叠口径（一笔成交后，到它出场前不再开新单）")
    n0 = res["non_overlap"]
    A("成交 %d 笔，止盈 %d、止损 %d、到期 %d；胜率 %s，平均每笔 %s 元，累计 %s 元。"
      % (n0["成交笔数"], n0["counts"].get("止盈", 0), n0["counts"].get("止损", 0),
         n0["counts"].get("到期平仓", 0) + n0["counts"].get("到期未平", 0),
         pc(n0["胜率%"]), m2(n0["平均盈亏元"]), m2(n0["累计盈亏元"])))
    A("")
    A("## 收益曲线（重叠口径，按出场日结算）")
    A("起点 {:,.0f} 元 → 期末 {:,.0f} 元；曲线 {} 个结算点，完整数据见 `{}_权益曲线.csv`。".format(
        res["equity"]["equity"], res["equity"]["final"],
        len(res["equity"]["points"]), os.path.basename(base)))
    A("")
    A("## 方法与假设（会改变结论的都在这里）")
    A("- 逐日滚动：每个历史交易日收市后用当日及以前数据重算，不使用未来数据；前 22 个交易日只作预热。")
    A("- 成交假设：定价买入为限价单，盘中触及触发价即按委托价成交（跳空按开盘价）；"
      "止损/止盈跳空按开盘价；同日都摸到按先止损。未模拟涨跌停、停牌、一字板买不进卖不出。")
    A("- 触发只认连续竞价 09:30–11:30、13:00–14:57；日线回放无法分辨盘中时点，属近似。")
    A("- 触发后委托当日未成交作废（一创规则）；本引擎按「触发即成交」处理，仅在跳空处给价差。")
    A("- 60 分钟 K 线历史只能取到最近约 20 个交易日，回测的「60分钟前低」用近 20 日"
      "日线切片代理，与实盘 m60 支撑位存在差异。")
    A("- 样本期只有 %s 个交易日；重叠口径里同一波行情会被多天重复计数，"
      "看结论以「不重叠口径」为底、重叠口径为参考。" % res["sample"]["bars"])
    A("- 重叠口径把每笔的盈亏直接相加，没有限制同时持仓不超过 100%；真实账户会被仓位堵住，"
      "所以重叠口径只当信号统计看。")
    A("")
    A("*数据源：westock 前复权日线；本表为历史统计，不构成投资建议，不代表未来收益，不作收益承诺。*")
    md = "\n".join(L) + "\n"
    with open(base + "_回测.md", "w", encoding="utf-8") as f:
        f.write(md)
    # 明细 CSV
    cols = ["signal_date", "rule", "trigger", "order_price", "stop", "take_profit",
            "shares", "hold_days", "fill_date", "fill_px", "exit_date", "exit_px",
            "outcome", "fees", "pnl", "R"]
    with open(base + "_明细.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in res["trades"]:
            w.writerow({k: r.get(k, "") for k in cols})
    with open(base + "_权益曲线.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "equity"])
        w.writerow(["起点", res["equity"]["equity"]])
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
                    help="逗号分隔规则名（pullback_std,pullback_agg,breakout_std,"
                         "breakout_agg），缺省全部四套；参数包「同卡规则」重放用")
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
    max_pos_pct = float(d.get("max_pos_pct", 20))
    bars = load_bars(d["daily"])
    use_proxy = d.get("m60_proxy", True)
    dates = [b["date"] for b in bars]
    n = len(bars)
    if n < 60:
        print(json.dumps({"error": "日线不足 60 根（当前 %d），无法回放" % n}, ensure_ascii=False))
        sys.exit(1)

    warm = 21  # 22 根窗口含当天
    trades = []          # 每天选中的那套（无论是否可执行仅记有效方案日）
    per_rule_rows = {k: [] for k, _, _ in RULES}
    per_rule_plans = {k: 0 for k, _, _ in RULES}
    observe = 0
    tail_skips = 0

    for i in range(warm, n):
        daily_win = bars[i - 21:i + 1]
        daily_long = bars[:i + 1]
        last = bars[i]["close"]
        base_payload = {
            "code": code, "name": name, "equity": equity,
            "risk_pct": risk_pct, "max_pos_pct": max_pos_pct,
            "quote": {"last": last},
            "daily": {"nodes": list(reversed(daily_win))},
            "daily_long": {"nodes": list(reversed(daily_long))},
            "trade_days": dates,
            "m60": {"nodes": list(reversed(synth_m60(daily_long))) if use_proxy else []},
        }
        evaluable = []
        for rk, mode, agg in rules:
            p = dict(base_payload)
            p["mode"] = mode
            if agg:
                p["aggressive"] = True
            try:
                out = call_calc(p)
            except ValueError:
                continue
            out["_rule"] = rk
            ok, ev, _ = evaluate(out, daily_long, last)
            if ok:
                per_rule_plans[rk] += 1
                rec = simulate(bars, i, out)
                if rec is not None:
                    per_rule_rows[rk].append(rec)
                evaluable.append((ev if ev is not None else -9, rk, out, rec))
        if not evaluable:
            observe += 1
            continue
        evaluable.sort(key=lambda x: x[0], reverse=True)
        ev, rk, out, rec = evaluable[0]
        if rec is None:
            tail_skips += 1
            continue
        trades.append(rec)

    if not trades:
        print(json.dumps({"error": "样本内没有产生任何可执行方案，无法出回测"}, ensure_ascii=False))
        sys.exit(1)

    filled_rows = [r for r in trades]
    summary = stats(filled_rows, equity)
    summary["有效方案日"] = len(trades)
    summary["观察日"] = observe
    summary["尾部数据不足跳过"] = tail_skips
    # 未触发计在 counts 里，成交笔数不含未触发
    curve, mdd, final = equity_curve(trades, equity)
    per_rule = {}
    for rk, _, _ in rules:
        pr = per_rule_rows[rk]
        st = stats(pr, equity) if pr else {
            "counts": {}, "成交笔数": 0, "胜率%": None, "平均盈亏元": None,
            "盈亏中位数元": None, "累计盈亏元": 0.0, "累计收益率%": None,
            "平均R": None, "最大单笔盈利": None, "最大单笔亏损": None}
        st["有效方案日"] = per_rule_plans[rk]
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
    nrows = non_overlap(trades)
    nst = stats(nrows, equity)

    res = {
        "code": code, "name": name, "as_of": dates[-1],
        "sample": {"start": dates[0], "end": dates[-1], "bars": n,
                   "signal_days": max(0, n - warm)},
        "settings": {"equity": equity, "risk_pct": risk_pct,
                     "max_pos_pct": max_pos_pct, "m60_proxy": use_proxy},
        "summary": summary,
        "per_rule": per_rule,
        "by_hold": by_hold_out,
        "equity": {"equity": equity, "final": final, "max_drawdown": mdd,
                   "points": curve},
        "non_overlap": nst,
        "trades": trades,
    }

    if a.no_write:
        brief = {k: res[k] for k in ("code", "name", "as_of", "sample",
                                     "summary", "by_hold", "equity")}
        brief["per_rule"] = {k: {kk: vv for kk, vv in v.items()} for k, v in per_rule.items()}
        brief["non_overlap"] = nst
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
        "non_overlap": {k: nst[k] for k in ("成交笔数", "胜率%", "平均盈亏元", "累计盈亏元")},
        "equity_final": final, "max_drawdown": mdd,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
