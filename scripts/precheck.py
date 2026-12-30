#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第一步 · 准入体检（precheck）：取数之后、算参数之前，判「这只票能不能做条件单」。

用法:
    python scripts/precheck.py --data-dir 数据/600887 --equity 500000 --max-pos-pct 30
    python scripts/precheck.py --data-dir 数据/600887 --print-json

读 data-dir 下 fetch_data.py 的产物（quote.json / daily_full.json / trade_days.json / m60.json），
写 precheck.json，并在 stdout 打摘要。
退出码：0 = pass / warn（可继续算）；2 = reject（不做，不进 calc_params）。

硬拦 G1–G5：ST/*ST/退、北交所、停牌/无行情/日线不足 22 根、流动性不足、收盘价 < 1 元（面值退市红线）。
软提醒 W1–W9：ATR>6%、箱体<3.1×ATR、一字板、异常缩量、长历史<120 根、缺 60 分钟线、日线未更新、
近 20 日涨跌停、收盘价 < 2 元（低价股）。
口径详见 references/precheck.md。
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

DEFAULT_EQUITY = 500000
DEFAULT_MAX_POS_PCT = 30.0

# 流动性：单笔上限 ≤ 20 日日均成交额 × LIQ_RATIO；且不低于 LIQ_FLOOR
LIQ_RATIO = 0.005
LIQ_FLOOR_STOCK = 2000e4        # 2000 万
LIQ_FLOOR_ETF = 5000e4          # ETF：a-share-rules 的 5000 万口径

MIN_BARS = 22
LONG_BARS = 120
ATR_WARN_PCT = 6.0
BOX_TIGHT_ATR = 3.1  # 22 日箱体等分位校准（原 20 日窗口 3.0）
SHRINK_RATIO = 0.30
ATR_WINDOW = 22                 # 与 calc_params 的 daily 窗口一致
PRICE_FLOOR = 1.0               # 面值退市红线：收盘价 < 1 元不做（连续 20 个交易日 < 1 元终止上市）
LOW_PRICE_WARN = 2.0            # 低价股提醒：收盘价 < 2 元
LIMIT_LOOKBACK = 20             # 近期涨跌停提醒回看交易日数


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def normalize_code(s):
    """sh600887 / sz000001 / 600887 → 带市场前缀；bj920000 / 920000 → bj920000。"""
    s = str(s or "").strip().lower()
    if s.startswith(("sh", "sz", "bj")):
        return s
    if s.startswith(("5", "6", "9")):
        return "sh" + s
    if s.startswith(("0", "1", "2", "3")):
        return "sz" + s
    return "bj" + s


def board_of(code):
    if code.startswith("bj"):
        return "北交所"
    if code.startswith(("sh688", "sh689")):
        return "科创板"
    if code.startswith("sz30"):
        return "创业板"
    return "主板"


def is_etf_code(code):
    """按代码前缀识别 ETF：沪市 51/52/56/58，深市 159。
    实时报价失败、名称为空时也要能走 ETF 口径（否则会被误判成个股）。"""
    return code.startswith(("sh51", "sh52", "sh56", "sh58", "sz159"))


def fmt_money(v):
    if v >= 1e8:
        return "%.2f 亿" % (v / 1e8)
    if v >= 1e4:
        return "%.0f 万" % (v / 1e4)
    return "%.0f 元" % v


def limit_pct(code):
    """涨跌停近似判定线：创业板/科创板 20%，主板 10%。"""
    return 0.195 if board_of(code) in ("创业板", "科创板") else 0.095


def volume_to_shares(code, volume):
    """腾讯 fqkline 的 volume 单位：科创板(sh688/689) 是「股」，其他板块是「手」。
    实测 2026-12-29：sh688111 3,374,080 = 新浪成交量 3,374,080 股；sh600887 404,070 手 ×100 = 新浪 40,407,000 股。"""
    v = float(volume or 0)
    return v if board_of(code) == "科创板" else v * 100.0


def calc_atr(bars, n=14):
    """与 calc_params 相同的 Wilder ATR（bars 升序，需 ≥ n+1 根）。"""
    if len(bars) < n + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:n]) / n
    for tr in trs[n:]:
        atr = (atr * (n - 1) + tr) / n
    return atr


def main():
    ap = argparse.ArgumentParser(description="第一步准入体检（precheck）：能不能做条件单")
    ap.add_argument("--data-dir", required=True, help="数据目录（fetch_data.py 的 --out-dir）")
    ap.add_argument("--code", default=None, help="标的代码（默认读 fetch_meta.json 或目录名）")
    ap.add_argument("--as-of", default=None, help="截止日 YYYY-MM-DD（默认 fetch_meta.json 的 as_of 或今天）")
    ap.add_argument("--equity", type=float, default=DEFAULT_EQUITY, help="账户权益（默认 500000）")
    ap.add_argument("--max-pos-pct", type=float, default=DEFAULT_MAX_POS_PCT, help="单票仓位上限 %%（默认 30）")
    ap.add_argument("--print-json", action="store_true", help="stdout 直接打完整 JSON（不写摘要）")
    args = ap.parse_args()

    ddir = Path(args.data_dir)
    quote = load_json(ddir / "quote.json", {}) or {}
    daily = load_json(ddir / "daily_full.json", []) or []
    trade_days = load_json(ddir / "trade_days.json", []) or []
    m60 = load_json(ddir / "m60.json", []) or []
    meta = load_json(ddir / "fetch_meta.json", {}) or {}

    code = normalize_code(args.code or meta.get("code") or ddir.name)
    as_of = args.as_of or meta.get("as_of") or date.today().isoformat()
    name = str(quote.get("name") or meta.get("name") or "")
    max_pos_pct = max(0.0, min(float(args.max_pos_pct), DEFAULT_MAX_POS_PCT))
    is_etf = ("ETF" in name.upper()) or is_etf_code(code)

    # 盘中（15:00 前）daily_full 最后一根是当日未收盘 K：与 calc_params 的 drop_incomplete 同理，
    # 先剔掉再用（否则 adv20 会把半天成交量当一天、ATR/箱体也被未收盘振幅带偏）。
    qdate = str(quote.get("date") or "")
    qtime = str(quote.get("time") or "")
    intraday = bool(qdate and qtime and qtime < "15:00:00" and qdate == as_of
                    and daily and daily[-1].get("date") == qdate)
    bars = daily[:-1] if intraday else daily
    last_close = float(bars[-1]["close"]) if bars else float(quote.get("last") or 0)

    checks = []
    # ---- G1 风险警示股（ETF 不适用）----
    if is_etf:
        checks.append({"id": "G1", "ok": True, "msg": "ETF，不适用 ST 检查"})
    elif not name:
        checks.append({"id": "G1", "ok": True, "msg": "未取得股票名称，ST 检查跳过"})
    elif "ST" in name.upper() or "退" in name:
        checks.append({"id": "G1", "ok": False, "msg": "风险警示股：%s" % name})
    else:
        checks.append({"id": "G1", "ok": True, "msg": "非风险警示股"})

    # ---- G2 北交所：单独写暂不支持 ----
    if code.startswith("bj"):
        checks.append({"id": "G2", "ok": False,
                       "msg": "北交所暂不支持（30% 涨跌幅 / 价格笼子 ±5%，规则不同）"})
    else:
        checks.append({"id": "G2", "ok": True, "msg": board_of(code)})

    # ---- G3 停牌 / 无行情 / 日线不足 22 根 ----
    latest_td = max([d for d in trade_days if d <= as_of], default=as_of) if trade_days else as_of
    g3_ok, g3_msg = True, "正常交易"
    if len(bars) < MIN_BARS:
        g3_ok, g3_msg = False, "日线不足 22 根（%d 根），无法计算结构" % len(bars)
    elif qdate and qdate < latest_td:
        g3_ok, g3_msg = False, "停牌或无行情：报价日期 %s 早于最近交易日 %s" % (qdate, latest_td)
    elif float(quote.get("last") or 0) <= 0:
        g3_ok, g3_msg = False, "无有效报价（现价 ≤ 0）"
    elif bars and float(bars[-1].get("volume") or 0) <= 0:
        g3_ok, g3_msg = False, "最近交易日成交量为 0（停牌）"
    checks.append({"id": "G3", "ok": g3_ok, "msg": g3_msg})

    # ---- G4 流动性：20 日日均成交额 ----
    last20 = bars[-20:] if len(bars) >= 20 else bars
    adv20 = 0.0
    if last20:
        adv20 = sum(volume_to_shares(code, b.get("volume")) * float(b.get("close") or 0)
                    for b in last20) / len(last20)
    order_cap = args.equity * max_pos_pct / 100.0
    floor = LIQ_FLOOR_ETF if is_etf else LIQ_FLOOR_STOCK
    threshold = max(floor, order_cap / LIQ_RATIO)
    g4_ok = adv20 >= threshold and adv20 > 0
    g4_msg = "20 日日均成交额 %s %s 门槛 %s" % (
        fmt_money(adv20), "≥" if g4_ok else "<", fmt_money(threshold))
    checks.append({"id": "G4", "ok": g4_ok, "msg": g4_msg})

    # ---- G5 面值退市红线：收盘价 < 1 元（ETF 不适用）----
    if is_etf:
        checks.append({"id": "G5", "ok": True, "msg": "ETF，不适用 1 元面值退市线"})
    elif last_close <= 0:
        checks.append({"id": "G5", "ok": True, "msg": "无有效收盘价，1 元线检查跳过"})
    elif last_close < PRICE_FLOOR:
        checks.append({"id": "G5", "ok": False,
                       "msg": "收盘价 %.2f 元 < 1 元（连续 20 个交易日收盘 < 1 元将被终止上市）" % last_close})
    else:
        checks.append({"id": "G5", "ok": True, "msg": "收盘价 %.2f 元 ≥ 1 元" % last_close})

    fails = [c for c in checks if not c["ok"]]
    warnings = []

    if fails:
        status = "reject"
        reason = fails[0]["msg"]
    else:
        # ---- 软提醒（不拦）：W1 波动 / W2 箱体 / W3 一字板 / W4 缩量 / W5 长历史 / W6 60 分钟 /
        #      W7 数据未更新 / W8 近 20 日涨跌停 / W9 低价股 ----
        bars22 = bars[-ATR_WINDOW:]
        atr = calc_atr(bars22) if len(bars22) >= 15 else None
        atr_pct = (atr / last_close * 100) if (atr and last_close) else None
        if atr_pct is not None and atr_pct > ATR_WARN_PCT:
            warnings.append({"id": "W1",
                             "msg": "ATR14%% %.2f%% > %.0f%%，波动过大，条件单易被插针触发" % (
                                 atr_pct, ATR_WARN_PCT)})
        if atr and len(bars) >= ATR_WINDOW:
            hi20 = max(float(b["high"]) for b in bars22)
            lo20 = min(float(b["low"]) for b in bars22)
            box_atr = (hi20 - lo20) / atr if atr else None
            if box_atr is not None and box_atr < BOX_TIGHT_ATR:
                warnings.append({"id": "W2",
                                 "msg": "22 日箱体仅 %.1f×ATR（%.2f 元），上下空间不足" % (
                                     box_atr, hi20 - lo20)})
        if len(bars) >= 2:
            b = bars[-1]
            pc = float(bars[-2]["close"])
            flat = abs(float(b["high"]) - float(b["low"])) < 1e-6 and \
                abs(float(b["close"]) - float(b["open"])) < 1e-6
            lim = limit_pct(code)
            if flat and pc > 0 and abs(float(b["close"]) / pc - 1) >= lim:
                limit_dir = "涨停" if float(b["close"]) > pc else "跌停"
                warnings.append({"id": "W3",
                                 "msg": "最新日一字%s，当天条件单可能挂不进/卖不出，等开板" % limit_dir})
        if len(bars) >= 20 and adv20 > 0:
            last_amt = volume_to_shares(code, bars[-1].get("volume")) * float(bars[-1].get("close") or 0)
            if last_amt < adv20 * SHRINK_RATIO:
                warnings.append({"id": "W4",
                                 "msg": "最新日成交额 %s，不足 20 日均额的 %.0f%%（异常缩量）" % (
                                     fmt_money(last_amt), SHRINK_RATIO * 100)})
        if len(bars) < LONG_BARS:
            warnings.append({"id": "W5",
                             "msg": "长历史仅 %d 根（< %d）：止损/止盈/有效期已向全 A 同波动档先验收缩，样本少、置信度偏低" % (
                                 len(bars), LONG_BARS)})
        if len(m60) < 10:
            warnings.append({"id": "W6", "msg": "60 分钟线不足 10 根，未纳入分钟级结构位"})
        if (not intraday) and bars and bars[-1]["date"] < latest_td:
            warnings.append({"id": "W7",
                             "msg": "日线最后一天 %s 早于最近交易日 %s（数据未更新）" % (
                                 bars[-1]["date"], latest_td)})
        # W8：近 20 个交易日出现涨跌停（含非一字板）→ 封板日可能挂不进/卖不出
        if len(bars) >= 2:
            lim = limit_pct(code)
            hits = []
            for i in range(max(1, len(bars) - LIMIT_LOOKBACK), len(bars)):
                pc = float(bars[i - 1]["close"])
                c = float(bars[i]["close"])
                if pc > 0 and c > 0:
                    r = c / pc - 1.0
                    if r >= lim:
                        hits.append((bars[i]["date"], "涨停"))
                    elif r <= -lim:
                        hits.append((bars[i]["date"], "跌停"))
            if hits:
                hdate, hkind = hits[-1]
                warnings.append({"id": "W8",
                                 "msg": "近 %d 个交易日出现 %d 次涨跌停（最近 %s %s），封板日条件单可能挂不进/卖不出" % (
                                     LIMIT_LOOKBACK, len(hits), hdate, hkind)})
        # W9：低价股（收盘价 < 2 元）
        if (not is_etf) and 0 < last_close < LOW_PRICE_WARN:
            warnings.append({"id": "W9",
                             "msg": "收盘价 %.2f 元 < 2 元（低价股）：每跳 1 分钱约 %.1f%%，且离 1 元退市线近" % (
                                 last_close, 0.01 / last_close * 100)})
        status = "warn" if warnings else "pass"
        reason = ""

    out = {
        "code": code,
        "name": name,
        "as_of": as_of,
        "intraday": intraday,
        "status": status,
        "adv20": round(adv20, 2),
        "threshold": round(threshold, 2),
        "equity": args.equity,
        "max_pos_pct": max_pos_pct,
        "checks": checks,
        "warnings": warnings,
        "reason": reason,
    }
    (ddir / "precheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.print_json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print("[precheck] %s %s · %s · %s" % (name or "(未命名)", code, status,
                                               reason or "20 日日均成交额 %s（门槛 %s）" % (
                                                   fmt_money(adv20), fmt_money(threshold))))
        for w in warnings:
            print("  [warn] %s" % w["msg"])
    sys.exit(2 if status == "reject" else 0)


if __name__ == "__main__":
    main()