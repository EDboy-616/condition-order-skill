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
    """建仓方案的「可执行」粗筛。

    条件：赔率 rr > 1、委托价距现价 ≤ 8%，且 warnings 不含「建议放弃 / 不建议执行 / 不成立」。
    返回 (ok, score, note)；score = 0.5×rr − 0.5 只是赔率的单调映射，仅用于两套都过门时排序
    （等价于选赔率更高的一套），不代表真实期望收益或胜率，也不假设止盈胜率为 50%。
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
    if rr is None:
        return False, None, "无赔率"
    op = plan.get("order_price")
    dist = (op / last - 1) * 100 if (op and last) else 0.0
    # 委托价离现价太远（>8%，主要是突破单离得远）→ 有效期内多半摸不到，机会成本大，不算可执行
    ok = rr > 1.0 and dist <= 8.0 and not hard_bad
    ev = 0.5 * rr - 0.5
    return ok, ev, "tp_q%g" % float(CP.PARAMS["tp_q"])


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
    OBSERVE_STEP = 5   # 观察（无方案）→ 5 个交易日后复核，与复核日同节奏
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


if __name__ == "__main__":
    main()
