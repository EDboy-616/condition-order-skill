#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A股条件单参数计算器（确定性计算，禁止手工拍脑袋改数）

用法:
    python calc_params.py input.json
    python calc_params.py input.json --pretty

输入 JSON 字段:
    code        股票代码，如 sh600519（必填）
    name        名称（可选）
    mode        breakout | pullback | protect | swing_t（必填）
    equity      账户总权益，元（必填）
    risk_pct    基准风险预算 %，默认 1.5；单笔风险硬上限 1.5%，传入更高也按 1.5% 封顶
    max_pos_pct 单票最大仓位占总权益百分比，默认 30（硬上限 30%）
    risk_mode   风险预算模式：fixed（默认，固定用 risk_pct，封顶 1.5%）|
                dynamic（可选，按赔率动态：2×risk_pct×(1−1/rr)，限制 0.5%–1.5%）
    daily       日线数组，时间升序，至少 22 根，字段 date/open/high/low/close
    m60         60分钟线数组，时间升序，至少 40 根（breakout/pullback 建议提供）
    daily_long  长历史日线（建议 ≥120 根），用于 MA60/60 日高低点与结构；
                若没传 daily_hist，则同时作为动态参数的历史来源
    daily_hist  动态参数历史日线（建议传全量约 1250 根 / 5 年，至少 250 根才能正常选窗）；
                止损宽度 / 止盈目标 / 有效期共用，脚本自动选窗（250→1250）
    quote       {last, prev_close}（可选，缺省取 daily 最后一根 close）
    entry       protect / swing_t 模式必填：持仓成本价
    shares      protect / swing_t 模式必填：持仓股数
    hold_days   条件单有效期（交易日）：建仓（pullback/breakout）不填则由第 3 层动态计算，
                显式传入才用手动天数；protect / swing_t 默认 10
    stop_q      止损宽度分位（MAE20/ATR14，%），默认 60
    tp_q        止盈目标分位（MFE60，%），默认 55
    hold_q      有效期天数分位（到达止盈目标所需天数，%），默认 30
    hold_wait   有效期等待触发缓冲（交易日），默认 2（总有效期 clamp [10, 60]）

    swing_t 专用可选字段:
    t_ratio         做T股数占底仓比例，默认 0.4
    fee_buy         买入综合费率，默认 0.00026
    fee_sell        卖出综合费率（含印花税），默认 0.00076
    min_spread_atr  期望价差门槛（×60分钟ATR），默认 1.5

输出: JSON（参数卡 + 计算明细 + 警告清单）
"""

import json
import math
import sys
from collections import deque
from datetime import date, timedelta

PRICE_TICK = 0.01


class CalcError(ValueError):
    """计算器输入/结构不满足条件（命令行由 main 转为 {"error": msg} + exit 1；内存直调直接抛出）。"""


# ── 参数总表（可调常数只在这里改；改完记 CHANGELOG）────────────────────
# 每次改动 PARAMS 的数值/含义：PARAMS_VERSION +1，并在 CHANGELOG 写一行原因与验收结果。
PARAMS_VERSION = "dyn-4"
PARAMS = {
    # 结构
    "struct_win": 22,            # 结构窗口（交易日）
    "pullback_above_ma20": True, # 回踩候选只在现价站上 MA20 时允许执行（2026-12-30 dyn-4）
    # 历史回看（根数：250≈1年，750≈3年，1250≈5年）
    "hist_max_bars": 1250,       # 上限：5 年（动态窗口不会超过它）
    "hist_min_bars": 250,        # 下限：1 年（不足则不选窗，走次新股先验收缩）
    "hist_stability_tol": 0.15,  # 加长一档后参考 d / m 相对变化的容忍线（超过就换更长的窗）
    "hist_ref_q": 50.0,          # 选窗稳定性专用参考分位（与四层实际 stop_q/tp_q 解耦，防止改止盈带动止损跳窗）
    # 入场/观察/触发结构常数（全部收进总表，筛选只此一处）
    "min_rr": 1.0,               # 赔率下限（rr 必须 > min_rr）
    "max_order_dist_pct": 8.0,   # 委托价距现价最大百分比（≤ 该值）
    "observe_step": 5,           # 观察空仓后多少个交易日复核
    "pullback_trig_mult": 1.003, # 回踩触发价相对支撑的倍数
    "breakout_trig_mult": 1.002, # 突破触发价相对 22 日高/现价的倍数
    "pullback_use_m60_support": True,  # 回踩候选是否纳入 60 分钟摆动低点（dyn-5 将切为 False 保证回测实盘同源）
    "min_q_samples": 50,         # 止损/止盈分位最小样本数
    "min_hold_samples": 30,      # 有效期天数分位最小样本数
    "min_stop_hist_bars": 120,   # 计算自身止损宽度所需最少历史根数
    # 次新股先验（2026-12-30）：全 A 5,062 只 × 4 年本地日线，按 ATR14% 中位五等分档 → 各档中位
    "prior_atr_cuts": [3.18, 3.72, 4.18, 4.71],   # 档位边界（ATR14% 中位，%）
    "prior_d": [2.38, 2.38, 2.36, 2.31, 2.21],     # d 先验（MAE20/ATR 的 q60）
    "prior_tp": [9.8, 13.3, 15.2, 18.1, 22.7],     # 止盈涨幅先验（%，数值沿用原 MFE60 q50 先验表，未改数值）
    "prior_hold": [20, 20, 20, 20, 21],            # 到达目标天数先验（数值沿用原中位天数先验）
    "prior_k": 120,              # 收缩强度（伪样本数）：w = n / (n + k)
    # 第 1 层 · 止损宽度  d = quantile(MAE / ATR)
    "stop_q": 60.0,
    "stop_mae_win": 20,
    "stop_d_lo": 1.2,
    "stop_d_hi": 3.0,
    # 第 2 层 · 止盈目标  m = quantile(MFE)
    # 2026-12-30 dyn-4：tp_q 50→55（保留段盲测：收益和回撤均优于 dyn-3，放弃少部分弱回踩）
    "tp_q": 55.0,
    "tp_horizon": 60,
    # 第 3 层 · 有效期
    # 2026-12-30 dyn-4：hold_q 50→30、hold_wait 3→2，缩短有效期、提高周转
    "hold_q": 30.0,
    "hold_wait": 2,
    "hold_lo": 10,
    "hold_hi": 60,
    # 有效期结构模式：target_mfe（现行到达止盈目标天数分位）| atr_band（3B：固定 ATR 目标波段到达天数，含未到达记 H 天）
    "hold_mode": "target_mfe",
    "hold_look_horizon": 30,       # atr_band 模式的观察视野（交易日）
    "hold_target_atr_mult": 2.0,   # atr_band 模式的参考波段涨幅倍数（× 当日 ATR14）
    # 第 4 层 · 仓位（2026-12-30 复核：默认固定 1.5%，风险预算硬上限 2.5→1.5）
    "risk_pct": 1.5,
    "risk_budget_lo": 0.5,
    "risk_budget_hi": 1.5,
    "risk_mode": "fixed",
    "max_pos_pct": 30.0,
}

STRUCT_WIN = PARAMS["struct_win"]  # 结构窗口：22 个交易日 ≈ 1 个月（2026-12-30 从 20 改为 22）


def r2(x):
    return round(float(x) + 1e-9, 2)


def fail(msg):
    raise CalcError(msg)


def need(d, k, ctx):
    if k not in d or d[k] in (None, "", []):
        fail("缺少必填字段: %s（%s）" % (k, ctx))
    return d[k]


def atr_wilder(bars, n=14):
    """Wilder ATR。bars 需按时间升序，含 high/low/close。"""
    if len(bars) < n + 1:
        fail("K线不足：ATR(%d) 至少需要 %d 根，当前 %d 根" % (n, n + 1, len(bars)))
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:n]) / n
    for tr in trs[n:]:
        atr = (atr * (n - 1) + tr) / n
    return atr


def stop_width_atr(hist_bars, q=None, max_bars=None):
    """动态止损宽度（第 1 层）：该股自己的「20 日噪音边界」= 所选历史窗内 MAE20/ATR14 的 q 分位。

    MAE20_i = (close_i − min(low[i+1..i+20])) / close_i，再除以当日 ATR14_i；
    只取 i+20 ≤ 最后一根 的样本（回放时不含未来）。
    hist_bars 升序；max_bars 来自 PARAMS["hist_max_bars"]（默认 1250 ≈ 5 年；实际喂进来的长度由 dynamic_hist_window 决定）。
    结果按 PARAMS["stop_d_lo"/"stop_d_hi"] 做上下限保护。
    返回 (d_atr, n_samples)：d_atr 是 ATR 倍数；样本 <50 返回 (None, n)。
    """
    q = float(PARAMS["stop_q"]) if q is None else q
    max_bars = int(PARAMS["hist_max_bars"]) if max_bars is None else max_bars
    win = int(PARAMS["stop_mae_win"])
    bars = hist_bars[-max_bars:] if hist_bars else []
    n = len(bars)
    if n < win + 16:
        return None, 0
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    tr = [0.0] * n
    atr = [None] * n
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i],
                    abs(highs[i] - closes[i - 1]),
                    abs(lows[i] - closes[i - 1]))
        if i == 14:
            atr[i] = sum(tr[1:15]) / 14.0
        elif i > 14:
            atr[i] = (atr[i - 1] * 13 + tr[i]) / 14.0
    vals = []
    for i in range(15, n - win):
        a = atr[i]
        if not a or a <= 0:
            continue
        mn = min(lows[i + 1:i + 1 + win])
        vals.append(max(0.0, (closes[i] - mn) / a))
    if len(vals) < int(PARAMS["min_q_samples"]):
        return None, len(vals)
    vals.sort()
    idx = int(round(q / 100.0 * (len(vals) - 1)))
    idx = max(0, min(len(vals) - 1, idx))
    d = min(max(vals[idx], float(PARAMS["stop_d_lo"])), float(PARAMS["stop_d_hi"]))
    return d, len(vals)


def dynamic_stop(trigger, atr, hist_bars, q, warnings, prior=None):
    """止损 = 触发价 − d_atr × ATR14；历史不足 120 根退回 1.5×ATR。
    传 prior（次新股先验收缩结果）时直接用收缩后的 d。
    返回 (stop_price, d_atr, n_samples, basis_text)。"""
    if prior is not None:
        d_atr = prior["d"]
        own = ("%.2f" % prior["own_d"]) if prior["own_d"] is not None else "无"
        basis = "次新股先验收缩 %.2f×ATR（自身 %s，同档先验 %.2f，权重 %.0f%%）" % (
            d_atr, own, prior["prior_d"], prior["w"] * 100)
        return price_of(trigger - d_atr * atr), d_atr, prior["n_d"], basis
    min_hist = int(PARAMS["min_stop_hist_bars"])
    if len(hist_bars) < min_hist:
        d_atr, n_q = None, 0
    else:
        d_atr, n_q = stop_width_atr(hist_bars, q=q)
    if d_atr is None:
        d_atr = 1.5
        warnings.append("长历史不足（%d 根 < %d），止损宽度退回 1.5×ATR" % (len(hist_bars), min_hist))
        basis = "长历史不足，退回 1.5×ATR"
    else:
        basis = "MAE20/ATR %.0f分位 %.2f×ATR（样本 %d）" % (q, d_atr, n_q)
    return price_of(trigger - d_atr * atr), d_atr, n_q, basis


def mfe_quantile(hist_bars, q=None, horizon=None, max_bars=None):
    """止盈目标（第 2 层）：该股自己的「60 日上行空间」= MFE60 的 q 分位。

    MFE60_i = max(high[i+1..i+horizon]) / close_i − 1；
    用滑动窗口最大值 O(n)；只取完整窗口（i+horizon ≤ 最后一根，无未来）。
    返回 (m, n_samples)：m 为涨幅小数（0.15 = +15%）；样本 <50 返回 (None, n)。
    """
    q = float(PARAMS["tp_q"]) if q is None else q
    horizon = int(PARAMS["tp_horizon"]) if horizon is None else horizon
    max_bars = int(PARAMS["hist_max_bars"]) if max_bars is None else max_bars
    bars = hist_bars[-max_bars:] if hist_bars else []
    n = len(bars)
    min_n = int(PARAMS["min_q_samples"])
    if n < horizon + min_n:
        return None, max(0, n - horizon)
    highs = [b["high"] for b in bars]
    closes = [b["close"] for b in bars]
    nxt = [None] * n
    dq = deque()
    for i in range(n - 1, -1, -1):
        j = i + 1
        if j < n:
            while dq and highs[dq[-1]] <= highs[j]:
                dq.pop()
            dq.append(j)
        while dq and dq[0] > i + horizon:
            dq.popleft()
        if dq:
            nxt[i] = highs[dq[0]]
    vals = []
    for i in range(n - horizon):
        if closes[i] > 0 and nxt[i] is not None:
            vals.append(nxt[i] / closes[i] - 1.0)
    if len(vals) < int(PARAMS["min_q_samples"]):
        return None, len(vals)
    vals.sort()
    idx = int(round(q / 100.0 * (len(vals) - 1)))
    idx = max(0, min(len(vals) - 1, idx))
    return vals[idx], len(vals)


def dynamic_take_profit(trigger, r_unit, hist_bars, q, warnings, prior=None):
    """止盈 = 触发价 × (1 + MFE60 的 q 分位)；长历史不足退回 2R。
    传 prior（次新股先验收缩结果）时直接用收缩后的止盈涨幅。
    返回 (tp_price, m, n_samples, basis_text)。"""
    if prior is not None:
        m = prior["tp"]
        own = ("%.1f%%" % (prior["own_tp"] * 100)) if prior["own_tp"] is not None else "无"
        basis = "次新股先验收缩 %.1f%%（自身 %s，同档先验 %.1f%%，权重 %.0f%%）" % (
            m * 100, own, prior["prior_tp"] * 100, prior["w"] * 100)
        return price_of(trigger * (1.0 + m)), m, prior["n_m"], basis
    m, n_tp = mfe_quantile(hist_bars, q=q)
    if m is None:
        warnings.append("长历史不足（止盈窗口样本 <50），止盈目标退回 2R")
        return price_of(trigger + 2.0 * r_unit), None, n_tp, "长历史不足，退回 2R"
    basis = "MFE60 %.0f分位 %.1f%%（样本 %d）" % (q, m * 100, n_tp)
    return price_of(trigger * (1.0 + m)), m, n_tp, basis


def days_to_hit_quantile(hist_bars, target_pct, q=None, horizon=None, max_bars=None):
    """第 3 层·有效期：该股所选历史窗内「从收盘价出发，首次摸到 +target_pct」所需天数。

    只统计 horizon 内摸到 target_pct 的起点（未摸到的起点不计入天数分位）。
    返回 (days, n_hits, n_starts)；样本 <30 返回 (None, n_hits, n_starts)。
    """
    q = float(PARAMS["hold_q"]) if q is None else q
    horizon = int(PARAMS["tp_horizon"]) if horizon is None else horizon
    max_bars = int(PARAMS["hist_max_bars"]) if max_bars is None else max_bars
    bars = hist_bars[-max_bars:] if hist_bars else []
    n = len(bars)
    if n < horizon + int(PARAMS["min_q_samples"]) or target_pct is None or target_pct <= 0:
        return None, 0, max(0, n - horizon)
    highs = [b["high"] for b in bars]
    closes = [b["close"] for b in bars]
    days = []
    starts = 0
    for i in range(n - horizon):
        c0 = closes[i]
        if c0 <= 0:
            continue
        starts += 1
        tgt = c0 * (1.0 + target_pct)
        for k in range(i + 1, i + horizon + 1):
            if highs[k] >= tgt:
                days.append(k - i)
                break
    if len(days) < int(PARAMS["min_hold_samples"]):
        return None, len(days), starts
    days.sort()
    idx = int(round(q / 100.0 * (len(days) - 1)))
    idx = max(0, min(len(days) - 1, idx))
    return days[idx], len(days), starts


def days_to_hit_band_quantile(hist_bars, q=None, horizon=None, target_atr_mult=None,
                              max_bars=None):
    """第 3 层备选结构（3B·atr_band）：参考 ATR 波段到达天数分位（无幸存者偏差）。

    对每个完整视野起点 i（i+horizon <= 最后一根）：
      目标价 = close_i + target_atr_mult × ATR14_i；
      在 i+1..i+horizon 内首次摸到目标价记实际天数 k-i；未摸到统一记为 horizon（观察期末）。
    全部起点参与排序取 q 分位（未摸到的排在尾端，低分位不被少数慢票拉动，也不剔除未到达样本）。
    返回 (days, n_hits, n_starts)；样本不足返回 (None, n_hits, n_starts)。
    """
    q = float(PARAMS["hold_q"]) if q is None else q
    max_bars = int(PARAMS["hist_max_bars"]) if max_bars is None else max_bars
    horizon = int(PARAMS["hold_look_horizon"] if horizon is None else horizon)
    mult = float(PARAMS["hold_target_atr_mult"] if target_atr_mult is None else target_atr_mult)
    bars = hist_bars[-max_bars:] if hist_bars else []
    n = len(bars)
    if n < horizon + int(PARAMS["min_q_samples"]):
        return None, 0, max(0, n - horizon)
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    tr = [0.0] * n
    atr = [0.0] * n
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        if i == 14:
            atr[i] = sum(tr[1:15]) / 14.0
        elif i > 14:
            atr[i] = (atr[i - 1] * 13.0 + tr[i]) / 14.0
    days = []
    n_hits = 0
    for i in range(15, n - horizon):
        if atr[i] <= 0:
            continue
        tgt = closes[i] + mult * atr[i]
        hit_d = horizon
        for k in range(i + 1, i + horizon + 1):
            if highs[k] >= tgt:
                hit_d = k - i
                n_hits += 1
                break
        days.append(hit_d)
    if len(days) < int(PARAMS["min_hold_samples"]):
        return None, n_hits, len(days)
    days.sort()
    idx = int(round(q / 100.0 * (len(days) - 1)))
    idx = max(0, min(len(days) - 1, idx))
    return days[idx], n_hits, len(days)


def dynamic_hold(hist_bars, target_pct, q=None, wait=None, lo=None, hi=None, prior=None):
    """第 3 层·有效期 = 到达 target_pct（第 2 层止盈涨幅）的 q 分位天数 + 等待缓冲 wait（默认取 PARAMS 的 hold_q / hold_wait）。

    返回 (hold_days, basis, target_days, n_hits, n_starts)；数据不足时 hold_days=None。
    传 prior（次新股先验收缩结果）时直接用收缩后的目标天数。
    """
    q = float(PARAMS["hold_q"]) if q is None else q
    wait = int(PARAMS["hold_wait"]) if wait is None else wait
    lo = int(PARAMS["hold_lo"]) if lo is None else lo
    hi = int(PARAMS["hold_hi"]) if hi is None else hi
    if prior is not None:
        days = prior["hold"]
        h = int(round(days)) + int(wait)
        h = max(int(lo), min(int(hi), h))
        basis = "次新股先验：到达止盈目标约 %.0f 日 + 等待 %d 日（同档先验 %d 日，权重 %.0f%%）" % (
            days, int(wait), prior["prior_hold"], prior["w"] * 100)
        return h, basis, round(days, 1), prior.get("n_hits", 0), prior.get("n_hold", 0)
    if PARAMS.get("hold_mode", "target_mfe") == "atr_band":
        days, n_hits, n_starts = days_to_hit_band_quantile(hist_bars, q=q)
        if days is None:
            basis = "波段到达天数样本不足（%d），有效期改用旧公式" % n_starts
            return None, basis, None, n_hits, n_starts
        h = max(int(lo), min(int(hi), int(round(days)) + int(wait)))
        basis = "波段到达天数（%g×ATR口径，含未达记%d日）%s %d 日 + 等待 %d 日（样本 %d）" % (
            float(PARAMS["hold_target_atr_mult"]), int(PARAMS["hold_look_horizon"]),
            ("中位" if abs(q - 50) < 1e-9 else "%g分位" % q), days, int(wait), n_starts)
        return h, basis, days, n_hits, n_starts
    days, n_hits, n_starts = days_to_hit_quantile(hist_bars, target_pct, q=q)
    if days is None:
        basis = "到达止盈目标样本不足（%d/%d），有效期改用旧公式" % (n_hits, n_starts)
        return None, basis, None, n_hits, n_starts
    h = int(round(days)) + int(wait)
    h = max(int(lo), min(int(hi), h))
    qlab = "中位" if abs(q - 50) < 1e-9 else "%g分位" % q
    basis = "到达止盈目标 %s %d 日 + 等待 %d 日（样本 %d/%d）" % (qlab, days, int(wait), n_hits, n_starts)
    return h, basis, days, n_hits, n_starts


def dynamic_hist_window(hist_bars, stop_q=None, tp_q=None):
    """动态回看窗口：三层共用历史长度由数据定，但选窗判据与四层实际分位解耦。

    规则：候选窗从短到长（步长 250，封顶 hist_max_bars）；每档用固定参考分位 hist_ref_q（默认 50）
    算参考 d 与 m，「再加长一档」后相对变化都 ≤ hist_stability_tol（15%）即选该档。
    选窗过程不使用传入的 stop_q / tp_q，保证封闭调参只改单层分位时不会连带改变窗口和另一层数值。
    """
    hist_bars = hist_bars or []
    n_av = len(hist_bars)
    lo = int(PARAMS["hist_min_bars"])
    cap = int(PARAMS["hist_max_bars"])
    tol = float(PARAMS["hist_stability_tol"])
    info = {"available_bars": n_av, "window_bars": n_av, "stable": False,
            "max_diff_pct": None, "tried": []}
    if n_av == 0:
        return hist_bars, info
    if n_av < lo:
        info["note"] = "可用历史 %d 根 < %d 根，不做窗口选择，按原回退口径" % (n_av, lo)
        return hist_bars, info

    capn = min(n_av, cap)
    cands = list(range(lo, capn, 250))
    if not cands or cands[-1] != capn:
        cands.append(capn)

    ref_q = float(PARAMS["hist_ref_q"])
    est = []
    for w in cands:
        seg = hist_bars[-w:]
        d, _n_d = stop_width_atr(seg, q=ref_q)
        m, _n_m = mfe_quantile(seg, q=ref_q)
        est.append((d, m) if (d is not None and m is not None) else None)

    for i in range(len(cands) - 1):
        a, b = est[i], est[i + 1]
        if a is None or b is None:
            info["tried"].append((cands[i], None))
            continue
        dd = abs(b[0] - a[0]) / max(b[0], 1e-9)
        md = abs(b[1] - a[1]) / max(b[1], 1e-9)
        diff = max(dd, md)
        info["tried"].append((cands[i], round(diff * 100, 1)))
        if diff <= tol:
            w = cands[i]
            info.update(window_bars=w, stable=True, max_diff_pct=round(diff * 100, 1))
            return hist_bars[-w:], info

    seg = hist_bars[-capn:]
    if len(cands) >= 2 and est[-1] is not None and est[-2] is not None:
        a, b = est[-2], est[-1]
        diff = max(abs(b[0] - a[0]) / max(b[0], 1e-9),
                   abs(b[1] - a[1]) / max(b[1], 1e-9))
        info["max_diff_pct"] = round(diff * 100, 1)
    info.update(window_bars=len(seg), stable=False)
    return seg, info


def atr_pct_median(bars):
    """历史区间 ATR14% 的中位数（定波动档用）。"""
    n = len(bars)
    if n < 30:
        return None
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    tr = [0.0] * n
    atr = None
    vals = []
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                    abs(lows[i] - closes[i - 1]))
        if i == 14:
            atr = sum(tr[1:15]) / 14.0
        elif i > 14:
            atr = (atr * 13 + tr[i]) / 14.0
        if atr and closes[i] > 0:
            vals.append(atr / closes[i] * 100.0)
    if not vals:
        return None
    vals.sort()
    m = len(vals)
    return vals[m // 2] if m % 2 else (vals[m // 2 - 1] + vals[m // 2]) / 2.0


def prior_shrink(hist_bars, stop_q=None, tp_q=None, hold_q=None):
    """次新股先验收缩（2026-12-30，dyn-1）：可用历史 < hist_min_bars 时不硬回退，
    向全 A 同波动档（ATR14% 中位五等分档）的中位先验收缩：

        w = n / (n + prior_k)；估计 = w × 自身估计 + (1 − w) × 同档先验

    自身算不出来时直接用先验。返回 dict（bucket / atr_pct / w / d / tp / hold ...）。
    """
    stop_q = PARAMS["stop_q"] if stop_q is None else stop_q
    tp_q = PARAMS["tp_q"] if tp_q is None else tp_q
    hold_q = PARAMS["hold_q"] if hold_q is None else hold_q
    ap = atr_pct_median(hist_bars)
    if ap is None:
        return None
    bucket = 0
    for c in PARAMS["prior_atr_cuts"]:
        if ap >= float(c):
            bucket += 1
        else:
            break
    pd = float(PARAMS["prior_d"][bucket])
    pm = float(PARAMS["prior_tp"][bucket]) / 100.0
    ph = float(PARAMS["prior_hold"][bucket])
    n = len(hist_bars)
    w = n / (n + float(PARAMS["prior_k"]))
    own_d, nd = stop_width_atr(hist_bars, q=stop_q) if n >= int(PARAMS["min_stop_hist_bars"]) else (None, 0)
    own_m, nm = mfe_quantile(hist_bars, q=tp_q)
    d = pd if own_d is None else w * own_d + (1.0 - w) * pd
    m = pm if own_m is None else w * own_m + (1.0 - w) * pm
    if PARAMS.get("hold_mode", "target_mfe") == "atr_band":
        days, nh, ns = days_to_hit_band_quantile(hist_bars, q=hold_q)
    else:
        days, nh, ns = days_to_hit_quantile(hist_bars, m, q=hold_q)
    h = ph if days is None else w * days + (1.0 - w) * ph
    return {"bucket": bucket, "atr_pct": ap, "w": w, "d": d, "tp": m, "hold": h,
            "own_d": own_d, "own_tp": own_m, "own_hold": days,
            "prior_d": pd, "prior_tp": pm, "prior_hold": ph,
            "n_d": nd, "n_m": nm, "n_hits": nh, "n_hold": ns}


def ma(bars, n, key="close"):
    if len(bars) < n:
        return None
    return sum(b[key] for b in bars[-n:]) / n


def swing_points(bars, k=3):
    """识别已确认摆动高低点（右侧需 k 根确认，尾部 k 根不参与）。"""
    highs, lows = [], []
    if len(bars) < 2 * k + 1:
        return highs, lows
    for i in range(k, len(bars) - k):
        seg = bars[i - k:i + k + 1]
        if bars[i]["high"] >= max(b["high"] for b in seg):
            highs.append(bars[i]["high"])
        if bars[i]["low"] <= min(b["low"] for b in seg):
            lows.append(bars[i]["low"])
    return highs, lows


def floor_lot(n, lot=100):
    return int(math.floor(n / lot) * lot)


def feasible_target(bars, lo_pct, hi_pct, step=0.5, min_rate=0.5, max_h=60):
    """反推：历史达成率 ≥ min_rate 的最大目标幅度。用于当前止盈不可达时给替代位。"""
    best = None
    d = lo_pct
    while d <= hi_pct + 1e-9:
        med, cnt, rate = empirical_horizon(bars, d, "up", max_h=max_h, min_samples=5)
        if rate is not None and rate >= min_rate:
            best = (round(d, 2), med, rate)
        d += step
    return best


def compute_expire(as_of, trade_days, n):
    """按真实交易日历算截止日：as_of 之后的第 n 个交易日。"""
    if not trade_days:
        return None
    nxt = sorted(x for x in trade_days if str(x) > str(as_of))
    return nxt[n - 1] if len(nxt) >= n else None


def estimate_expire(as_of, n):
    """日历不足时的兜底：按 1 个交易日 ≈ 1.4 个自然日估算。"""
    try:
        d = date.fromisoformat(str(as_of)[:10])
        return (d + timedelta(days=int(round(n * 1.4)))).isoformat()
    except Exception:
        return None


def empirical_horizon(bars, target_pct, direction="up", max_h=60, min_samples=12):
    """历史实证：从任意起点出发，首次走完 target_pct 所需交易日的中位数。

    返回 (中位数, 成功样本数, 达成率)。达成率 = 成功起点 ÷ 全部起点。
    达成率过低说明该目标在观察窗口内多数时候走不到，中位数只反映幸存者，不可采信。
    """
    hits = []
    starts = 0
    n = len(bars)
    if n < 20:
        return None, 0, 0.0
    for i in range(n - 1):
        base = bars[i]["close"]
        if base <= 0:
            continue
        starts += 1
        tgt = base * (1 + target_pct / 100.0) if direction == "up" \
            else base * (1 - target_pct / 100.0)
        for j in range(i + 1, min(i + 1 + max_h, n)):
            if direction == "up" and bars[j]["high"] >= tgt:
                hits.append(j - i)
                break
            if direction == "down" and bars[j]["low"] <= tgt:
                hits.append(j - i)
                break
    if not starts:
        return None, 0, 0.0
    rate = len(hits) / starts
    if len(hits) < min_samples:
        return None, len(hits), rate
    hits.sort()
    return hits[len(hits) // 2], len(hits), rate


def auto_hold_days(target_pct, atr_pct, long_bars, direction, lo, hi, k=1.5):
    """有效期 = 走完目标幅度所需时间。优先历史实证，缺失或达成率过低时用随机游走估算。

    随机游走首次通过时间的期望 ≈ (目标幅度 / 日波动率)^2。
    """
    basis = None
    h = None
    rate = None
    if long_bars and len(long_bars) >= 40:
        med, cnt, rate = empirical_horizon(long_bars, target_pct, direction)
        if med and rate is not None and rate >= 0.5:
            h = med
            basis = "实证中位数 %d 日（达成率 %.0f%%，样本 %d）" % (med, rate * 100, cnt)
        elif med and rate is not None and rate < 0.5:
            basis = "实证达成率仅 %.0f%%，中位数 %d 日只反映幸存者，改用理论" % (
                rate * 100, med)
    if h is None:
        if not atr_pct or atr_pct <= 0:
            return None, None, rate
        raw = (target_pct / atr_pct) ** 2
        h = raw * k
        if basis:
            basis = basis + "；理论随机游走 %.1f 日 × %.1f" % (raw, k)
        else:
            basis = "理论随机游走 %.1f 日 × %.1f" % (raw, k)
    h = int(max(lo, min(hi, round(h))))
    return h, basis, rate


def price_of(x):
    return r2(round(x / PRICE_TICK) * PRICE_TICK)


def build_common(daily, m60, atr, last, long_bars=None):
    highs_n = [b["high"] for b in daily[-STRUCT_WIN:]]
    lows_n = [b["low"] for b in daily[-STRUCT_WIN:]]
    # 60 日结构优先用长历史 daily_long；只有 22 根日线窗口时算不出，保持 None
    win60 = long_bars[-60:] if long_bars and len(long_bars) >= 60 else \
        (daily[-60:] if len(daily) >= 60 else None)
    highs60 = [b["high"] for b in win60] if win60 else None
    lows60 = [b["low"] for b in win60] if win60 else None
    sh, sl = swing_points(m60, k=3) if m60 and len(m60) >= 10 else ([], [])
    box_width = max(highs_n) - min(lows_n)
    box_atr = box_width / atr if atr else None
    if box_atr is None:
        verdict = None
    elif box_atr < 3.1:
        verdict = "box_tight"
    elif box_atr < 6.3:
        verdict = "box_normal"
    else:
        verdict = "box_wide"
    ma60_val = ma(win60, 60) if win60 else None
    return {
        "atr14": atr,
        "atr_pct": atr / last * 100 if last else None,
        "high22": max(highs_n),
        "low22": min(lows_n),
        "high60": max(highs60) if highs60 else None,
        "low60": min(lows60) if lows60 else None,
        "ma10": ma(daily, 10),
        "ma20": ma(daily, 20),
        "ma60": ma60_val,
        "m60_swing_highs": sh[-3:],
        "m60_swing_lows": sl[-3:],
        "vol5_ratio": vol_ratio(daily, 5),
        "box_width": round(box_width, 2),
        "box_atr": round(box_atr, 2) if box_atr else None,
        "verdict": verdict,
        "bars": len(daily),
        "long_ok": bool(win60),
    }


def dynamic_risk_budget(risk_pct, rr, lo=None, hi=None):
    """第 4 层·仓位（可选 dynamic 模式，2026-12-30 复核）：风险预算随赔率浮动，但不得超过硬上限。

    rr = (止盈 − 触发) ÷ (触发 − 止损)；默认 risk_pct=1.5、hi=1.5 时：
      rr=1.5 → 1.0%，rr=2 → 1.5%，rr≥2 → 1.5%（封顶），下限 0.5%。
    公式：按盈亏比 rr 折算的凯利比例缩放 0.5×(1−1/rr)（历史公式保留，作为可选模式）；
    默认已改为固定 1.5%（见 fixed 分支），dynamic 仅作可选模式且受 1.5% 硬上限约束。
    返回 (风险预算%, 说明文字)。
    """
    lo = float(PARAMS["risk_budget_lo"]) if lo is None else lo
    hi = float(PARAMS["risk_budget_hi"]) if hi is None else hi
    if rr is None or rr <= 0:
        return lo, "赔率不可用，风险预算取下限 %.1f%%" % lo
    raw = 2.0 * risk_pct * (1.0 - 1.0 / rr)
    budget = max(lo, min(hi, raw))
    basis = "赔率 %.2f → 风险预算 %.2f%%（2×%.2f%%×(1−1/赔率)，限 %.1f%%–%.1f%%）" % (
        rr, budget, risk_pct, lo, hi)
    return budget, basis


def size_position(equity, risk_pct, max_pos_pct, order_price, stop, lot=100):
    # 单笔风险硬上限：无论上游传多少，预算不得超过 PARAMS["risk_budget_hi"]（默认 1.5%）
    risk_pct = max(0.0, min(float(risk_pct), float(PARAMS["risk_budget_hi"])))
    # 单票上限硬顶：无论上游传多少，不得超过 PARAMS["max_pos_pct"]（默认 30%）
    max_pos_pct = max(0.0, min(float(max_pos_pct), float(PARAMS["max_pos_pct"])))
    risk_amount = equity * risk_pct / 100.0
    per_share = order_price - stop
    if per_share <= 0:
        return 0, risk_amount, ["委托价不高于止损价，无法计算仓位"]
    raw = risk_amount / per_share
    shares = floor_lot(raw, lot)
    max_shares = floor_lot(equity * max_pos_pct / 100.0 / order_price, lot)
    warn = []
    if shares > max_shares:
        warn.append("受单票 %.0f%% 仓位上限约束，数量由 %d 股下调至 %d 股"
                    % (max_pos_pct, shares, max_shares))
        shares = max_shares
    if shares < lot:
        warn.append("风险预算不足以覆盖 1 手（%d 股），需提高风险比例或放弃该笔" % lot)
        shares = 0
    return shares, risk_amount, warn


def normalize_bars(bars):
    """兼容 westock MCP 原始返回：data.nodes 倒序、收盘字段为 last。"""
    if isinstance(bars, dict):
        bars = bars.get("nodes") or bars.get("data") or []
    if not isinstance(bars, list):
        fail("K线数据格式无法识别，需为数组或 {nodes:[...]}")
    out = []
    for b in bars:
        close = b.get("close", b.get("last", b.get("c")))
        if close is None:
            continue
        out.append({
            "date": str(b.get("date") or b.get("time") or b.get("d") or ""),
            "open": float(b.get("open", b.get("o", close))),
            "high": float(b.get("high", b.get("h", close))),
            "low": float(b.get("low", b.get("l", close))),
            "close": float(close),
            "volume": float(b.get("volume", b.get("vol", 0)) or 0),
            "amount": float(b.get("amount", 0) or 0),
        })
    dates = [x["date"] for x in out if x["date"]]
    if len(dates) >= 2 and dates[0] > dates[-1]:
        out.reverse()
    return out


def vol_ratio(bars, n=5):
    if len(bars) < n + 1:
        return None
    prev = bars[-n - 1:-1]
    avg = sum(b.get("volume", 0) for b in prev) / n
    if avg <= 0:
        return None
    return bars[-1].get("volume", 0) / avg


def calc_dict(d):
    code = need(d, "code", "股票代码")
    mode = need(d, "mode", "breakout / pullback / protect")
    equity = float(need(d, "equity", "账户权益"))
    risk_pct = float(d.get("risk_pct") if d.get("risk_pct") is not None else PARAMS["risk_pct"])
    max_pos_raw = float(d.get("max_pos_pct") if d.get("max_pos_pct") is not None else PARAMS["max_pos_pct"])
    max_pos_pct = max(0.0, min(max_pos_raw, float(PARAMS["max_pos_pct"])))
    risk_mode = str(d.get("risk_mode") or PARAMS["risk_mode"]).lower()
    if risk_mode not in ("fixed", "dynamic"):
        fail("risk_mode 仅支持 fixed / dynamic，收到: %s" % risk_mode)
    hold_days_in = d.get("hold_days")
    hold_days = int(hold_days_in) if hold_days_in is not None else 10
    trade_days = d.get("trade_days") or []
    daily = normalize_bars(need(d, "daily", "日线数组"))
    m60 = normalize_bars(d["m60"]) if d.get("m60") else []
    daily_long = normalize_bars(d["daily_long"]) if d.get("daily_long") else []
    # daily_hist：止损/止盈/有效期共用的长历史（建议传近 5 年全量，自动选窗 250–1250 根）；不传时退回 daily_long
    daily_hist = normalize_bars(d["daily_hist"]) if d.get("daily_hist") else []
    stop_q = float(d.get("stop_q", PARAMS["stop_q"]))
    tp_q = float(d.get("tp_q", PARAMS["tp_q"]))
    hold_q = float(d.get("hold_q", PARAMS["hold_q"]))
    hold_wait = int(d.get("hold_wait", PARAMS["hold_wait"]))

    # 盘中触发时，最后一根日 K 尚未收盘，振幅未闭合会压低 ATR、扭曲箱体。
    # 传 drop_incomplete=true 即剔除，结构改用完整收盘数据计算。
    dropped_date = None
    if d.get("drop_incomplete") and len(daily) > 1:
        dropped_date = daily[-1].get("date")
        daily = daily[:-1]
    if daily_long and d.get("drop_incomplete") and len(daily_long) > 40:
        if daily_long[-1].get("date") == dropped_date:
            daily_long = daily_long[:-1]
    if daily_hist and d.get("drop_incomplete") and len(daily_hist) > 40:
        if daily_hist[-1].get("date") == dropped_date:
            daily_hist = daily_hist[:-1]
    if not daily_hist:
        daily_hist = daily_long
    # 动态回看窗口（2026-12-30）：建仓两套才用三层动态参数，每次由数据自己选窗
    hist_info = None
    if mode in ("breakout", "pullback") and daily_hist:
        daily_hist, hist_info = dynamic_hist_window(daily_hist, stop_q, tp_q)
    # 次新股（可用历史 < hist_min_bars）：向全 A 同波动档先验收缩（dyn-1）
    prior_info = None
    if hist_info and hist_info.get("note") and mode in ("breakout", "pullback") and daily_hist:
        prior_info = prior_shrink(daily_hist, stop_q, tp_q, hold_q)
    if len(daily) < 22:
        fail("日线不足 22 根（当前 %d）。%s" % (
            len(daily),
            "盘中触发需多取一根：limit 设 23，剔除未收盘那根后仍留 22 根"
            if d.get("drop_incomplete") else "ATR14 与 22 日结构位均无法成立"))

    last = float((d.get("quote") or {}).get("last") or daily[-1]["close"])
    atr = atr_wilder(daily, 14)
    s = build_common(daily, m60, atr, last, long_bars=daily_long or None)

    warnings = []
    if max_pos_raw > float(PARAMS["max_pos_pct"]) + 1e-9:
        warnings.append("单票仓位上限传入 %.1f%% 超过硬上限，已按 %.0f%% 封顶"
                        % (max_pos_raw, PARAMS["max_pos_pct"]))
    if hist_info:
        if hist_info.get("note"):
            if prior_info is not None:
                warnings.append(
                    "长历史 %d 根（不足 1 年）：止损/止盈/有效期已向全 A 同波动档先验收缩（自身权重 %.0f%%）"
                    % (hist_info["available_bars"], prior_info["w"] * 100))
            else:
                warnings.append("长历史 %d 根（不足 1 年）：动态参数走回退口径，参考性弱"
                                % hist_info["available_bars"])
        elif hist_info.get("stable") is False and hist_info.get("max_diff_pct") is not None:
            warnings.append(
                "历史窗口 %d 根：加长一档后止损/止盈分位仍变化 %.1f%%（>%.0f%%），窗口还在漂，参数稳定性差，建议轻仓或观察"
                % (hist_info["window_bars"], hist_info["max_diff_pct"],
                   float(PARAMS["hist_stability_tol"]) * 100))
    if not s["long_ok"]:
        warnings.append("日线仅 %d 根（<60），未纳入 MA60 与 60 日高低点，上方压力位判断缺失" % s["bars"])
    if s["atr_pct"] and s["atr_pct"] > 6:
        warnings.append("日波动 ATR 达 %.1f%%，波动过大，条件单易被插针触发，建议降低仓位" % s["atr_pct"])
    if m60 and len(m60) < 10:
        warnings.append("60分钟数据不足 10 根，未纳入分钟级结构位")
    if s["verdict"] == "box_tight" and mode in ("breakout", "pullback"):
        warnings.append("22 日箱体仅 %.1f×ATR（宽 %.2f 元），上下空间不足，"
                        "条件单容易两头打脸，建议观望或缩小仓位" % (s["box_atr"], s["box_width"]))

    if dropped_date:
        warnings.append("盘中触发：已剔除未收盘的 %s 日 K 线，结构与 ATR 按完整收盘数据计算，"
                        "现价取实时报价" % dropped_date)

    lot = 100
    plan = {}
    shares = 0
    risk_amount = 0.0
    force_exit = False
    stop_mult = None
    stop_samples = 0
    tp_mfe = None
    tp_samples = 0
    hold_target_days = None
    hold_samples = 0
    risk_budget = None
    risk_basis = None

    if mode == "breakout":
        platform_top = s["high22"]
        if last > platform_top * 1.02:
            warnings.append("现价已高于 22 日高点 2%% 以上，此处追突破性价比低，建议改回踩模式")
        base = max(platform_top, last)
        trigger = price_of(base * float(PARAMS["breakout_trig_mult"]))
        if trigger - base < PRICE_TICK:
            trigger = price_of(base + PRICE_TICK)
        order_price = price_of(trigger * 1.003)
        if order_price > price_of(trigger * 1.02):
            order_price = price_of(trigger * 1.02)

        # 第 1 层动态止损：触发价 − 该股自己的 20 日噪音边界（MAE20/ATR 的 q 分位）
        stop, stop_mult, stop_samples, stop_basis = dynamic_stop(
            trigger, atr, daily_hist, stop_q, warnings, prior=prior_info)

        r_unit = trigger - stop
        # 第 2 层动态止盈：触发价 × (1 + 该股 MFE60 的 q 分位)；不再用 3R / 压力位封顶
        tp, tp_mfe, tp_samples, tp_basis = dynamic_take_profit(
            trigger, r_unit, daily_hist, tp_q, warnings, prior=prior_info)

        # 第 4 层仓位（2026-12-30 复核）：默认固定 1.5% 风险预算；可选 risk_mode=dynamic 按赔率浮动且封顶 1.5%
        if risk_mode == "fixed":
            risk_budget = min(risk_pct, PARAMS["risk_budget_hi"])
            risk_basis = "固定风险预算 %.2f%%（risk_mode=fixed；单笔风险硬上限 %.2f%%）" % (
                risk_budget, PARAMS["risk_budget_hi"])
        else:
            rr_pre = (tp - trigger) / r_unit if r_unit > 0 else 0
            risk_budget, risk_basis = dynamic_risk_budget(risk_pct, rr_pre)
        shares, risk_amount, w = size_position(equity, risk_budget, max_pos_pct, order_price, stop, lot)
        warnings += w
        plan = {"trigger": trigger, "order_price": order_price, "stop": stop, "take_profit": tp,
                "stop_basis": stop_basis, "tp_basis": tp_basis, "risk_basis": risk_basis}

    elif mode == "pullback":
        cands = []
        for label, val in (("MA20", s["ma20"]), ("MA60", s["ma60"])):
            if val and val < last * 0.999:
                cands.append((label, price_of(val)))
        if s["high22"] < last * 0.999 and s["high22"] > last * 0.9:
            cands.append(("前高转支撑", price_of(s["high22"])))
        if PARAMS.get("pullback_use_m60_support", True):
            for v in s["m60_swing_lows"]:
                if v < last * 0.999:
                    cands.append(("60分钟前低", price_of(v)))
        if not cands:
            fail("现价下方未找到有效支撑位，不具备回踩接货条件（建议观望）")

        cands.sort(key=lambda x: x[1], reverse=True)
        sup_label, support = cands[0]
        trigger = price_of(support * float(PARAMS["pullback_trig_mult"]))
        if trigger >= last:
            trigger = price_of(last * 0.998)
        order_price = price_of(trigger)
        if (PARAMS.get("pullback_above_ma20") and s.get("ma20") is not None
                and r2(last) <= r2(s["ma20"])):
            warnings.append("现价 %.2f 不高于 MA20 %.2f：回踩候选只在站上 MA20 时执行，本单不建议执行"
                            % (r2(last), r2(s["ma20"])))

        # 第 1 层动态止损：支撑位只做触发价的锚，不再当止损价
        stop, stop_mult, stop_samples, stop_basis = dynamic_stop(
            trigger, atr, daily_hist, stop_q, warnings, prior=prior_info)

        r_unit = trigger - stop
        # 第 2 层动态止盈：触发价 × (1 + 该股 MFE60 的 q 分位)；不再用 3R / 压力位封顶
        tp, tp_mfe, tp_samples, tp_basis = dynamic_take_profit(
            trigger, r_unit, daily_hist, tp_q, warnings, prior=prior_info)

        # 第 4 层仓位（2026-12-30 复核）：默认固定 1.5% 风险预算；可选 risk_mode=dynamic 按赔率浮动且封顶 1.5%
        if risk_mode == "fixed":
            risk_budget = min(risk_pct, PARAMS["risk_budget_hi"])
            risk_basis = "固定风险预算 %.2f%%（risk_mode=fixed；单笔风险硬上限 %.2f%%）" % (
                risk_budget, PARAMS["risk_budget_hi"])
        else:
            rr_pre = (tp - trigger) / r_unit if r_unit > 0 else 0
            risk_budget, risk_basis = dynamic_risk_budget(risk_pct, rr_pre)
        shares, risk_amount, w = size_position(equity, risk_budget, max_pos_pct, order_price, stop, lot)
        warnings += w
        plan = {"trigger": trigger, "order_price": order_price, "stop": stop,
                "take_profit": tp, "support_from": sup_label, "stop_basis": stop_basis,
                "tp_basis": tp_basis, "risk_basis": risk_basis}

    elif mode == "protect":
        entry = float(need(d, "entry", "protect 模式需提供持仓成本价"))
        shares_in = int(need(d, "shares", "protect 模式需提供持仓股数"))
        atr_stop = price_of(entry - 1.5 * atr)
        struct_stop = price_of(s["low22"] * 0.998) if s["low22"] < entry else atr_stop
        stop = max(atr_stop, struct_stop)
        if stop >= last:
            warnings.append("现价 %.2f 已跌破止损位 %.2f，条件单失去意义，应立即处理持仓" % (last, stop))
            force_exit = True

        stage = "初始止损"
        if last >= entry + 2 * atr:
            stop = max(stop, price_of(last - 1.5 * atr))
            stage = "移动止损（2ATR 后跟随）"
        elif last >= entry + 1 * atr:
            stop = max(stop, price_of(entry))
            stage = "保本止损（1ATR 后上移）"
        if not force_exit and stop >= last * 0.995:
            warnings.append("止损价距现价不足 0.5%，注意改用即时委托而非预埋条件单")

        tp = price_of(entry + 3 * atr)
        if last >= entry + 2 * atr:
            tp = None
            stage = "移动止损跟随（不设固定止盈）"
        plan = {"entry": entry, "trigger": stop, "order_price": price_of(stop * 0.997),
                "stop": stop, "take_profit": tp, "shares": shares_in, "stage": stage}
        shares = shares_in
        risk_amount = max(0.0, (entry - stop) * shares_in) if stop < entry else 0.0

    elif mode == "swing_t":
        entry = float(need(d, "entry", "swing_t 模式需提供底仓成本价"))
        pos_shares = int(need(d, "shares", "swing_t 模式需提供底仓股数"))
        t_ratio = float(d.get("t_ratio", 0.4))
        min_atr_mult = float(d.get("min_spread_atr", 1.5))

        if m60 and len(m60) >= 15:
            atr60 = atr_wilder(m60, 14)
            atr_src = "60分钟ATR14"
        else:
            atr60 = atr / 3.5
            atr_src = "日线ATR/3.5（60分钟数据不足，退化估算）"
            warnings.append("60分钟数据不足 15 根，无法计算分钟级 ATR，改用日线 ATR/3.5 估算，"
                            "分时价差精度下降")

        # 边界候选：现价上方最近压力 / 下方最近支撑
        # 单边最小距离 0.5×atr60，滤掉贴着现价的伪结构位，保证价差至少 1×ATR
        edge_min = 0.5 * atr60
        ups, downs = {}, {}
        for v in s["m60_swing_highs"]:
            if v >= last + edge_min:
                ups.setdefault(round(v, 2), "60分钟前高")
        for v in s["m60_swing_lows"]:
            if v <= last - edge_min:
                downs.setdefault(round(v, 2), "60分钟前低")
        for b in daily[-5:]:
            if b["high"] >= last + edge_min:
                ups.setdefault(round(b["high"], 2), "近5日日内高")
            if b["low"] <= last - edge_min:
                downs.setdefault(round(b["low"], 2), "近5日日内低")
        if s["high22"] >= last + edge_min:
            ups.setdefault(round(s["high22"], 2), "22日高点")
        if s["low22"] <= last - edge_min:
            downs.setdefault(round(s["low22"], 2), "22日低点")

        if not ups:
            ups = {round(last + 0.75 * atr60, 2): "波动率外推"}
            warnings.append("现价上方无有效结构位，卖出边界为波动率外推值，非真实压力")
        if not downs:
            downs = {round(last - 0.75 * atr60, 2): "波动率外推"}
            warnings.append("现价下方无有效结构位，买入边界为波动率外推值，非真实支撑")

        # 在所有压力×支撑组合里，取「价差达标且最贴近现价」的一组
        target = min_atr_mult * atr60
        pairs = []
        for sp in sorted(ups):
            for bp in sorted(downs, reverse=True):
                spr = round(sp - bp, 2)
                if spr > 0:
                    pairs.append((spr, sp, ups[sp], bp, downs[bp]))
        if not pairs:
            fail("现价上下边界无法构成正向价差，不具备做 T 空间")
        valid = [p for p in pairs if p[0] >= target]
        spread, sell_raw, sell_label, buy_raw, buy_label = (
            min(valid, key=lambda x: x[0]) if valid else max(pairs, key=lambda x: x[0])
        )

        sell_px = price_of(sell_raw)
        buy_px = price_of(buy_raw)
        if sell_px <= buy_px:
            fail("买卖边界重叠（卖 %.2f / 买 %.2f），当前结构不具备做 T 空间" % (sell_px, buy_px))

        spread = round(sell_px - buy_px, 2)

        # 做 T 有效期：走完一个价差所需时间，上限 15 天
        hold_source = "manual" if d.get("hold_days") is not None else "auto"
        hit_rate = None
        if hold_source == "manual":
            t_hold = int(d["hold_days"])
            t_basis = "手动指定"
        else:
            t_hold, t_basis, hit_rate = auto_hold_days(spread / last * 100, s["atr_pct"],
                                                       daily_long, "up", 3, 15)
            if t_hold is None:
                t_hold, t_basis = 3, "缺省 3 日（历史数据不足）"
            elif hit_rate is not None and hit_rate < 0.5:
                warnings.append("价差 %.2f 元在历史样本中达成率仅 %.0f%%，做 T 触发概率偏低"
                                % (spread, hit_rate * 100))

        t_shares = floor_lot(pos_shares * t_ratio, lot)
        if t_shares < lot:
            t_shares = floor_lot(pos_shares, lot)
        if t_shares < lot:
            fail("底仓 %d 股不足 1 手，无法做 T" % pos_shares)

        # 费用：优先用 A 股真实费用结构（佣金+最低佣金+印花税+过户费）
        buy_amt = t_shares * buy_px
        sell_amt = t_shares * sell_px
        if d.get("fee_buy") is not None or d.get("fee_sell") is not None:
            # 兼容旧调用：直接指定综合费率
            fee_buy = float(d.get("fee_buy", 0.00026))
            fee_sell = float(d.get("fee_sell", 0.00076))
            fee_total = round(sell_amt * fee_sell + buy_amt * fee_buy, 2)
            fee_mode = "固定费率（买 %.3f%% / 卖 %.3f%%）" % (fee_buy * 100, fee_sell * 100)
            eff_comm_buy = eff_comm_sell = None
        else:
            comm = float(d.get("commission_rate", 0.0001))
            min_comm = float(d.get("min_commission", 5.0))
            stamp = float(d.get("stamp_rate", 0.0005))
            transfer = float(d.get("transfer_rate", 0.00001))
            c_buy = max(buy_amt * comm, min_comm)
            c_sell = max(sell_amt * comm, min_comm)
            fee_total = round(c_buy + c_sell
                              + (buy_amt + sell_amt) * transfer
                              + sell_amt * stamp, 2)
            if transfer > 0:
                fee_mode = "净佣万%.2f + 规费另收 %.5f%% + 最低 %.0f 元/笔 + 印花税 0.05%%（卖出）" % (
                    comm * 10000, transfer * 100, min_comm)
            else:
                fee_mode = "全佣万%.2f（含经手费/证管费/过户费）+ 最低 %.0f 元/笔 + 印花税 0.05%%（卖出）" % (
                    comm * 10000, min_comm)
            eff_comm_buy = c_buy / buy_amt * 10000 if buy_amt else None
            eff_comm_sell = c_sell / sell_amt * 10000 if sell_amt else None
            # 最低佣金临界单笔金额
            comm_threshold = min_comm / comm if comm else None
            if comm_threshold and buy_amt < comm_threshold:
                need_shares = int(math.ceil(comm_threshold / buy_px / lot) * lot)
                warnings.append(
                    "单笔买入额 %.0f 元低于 %.0f 元临界值，最低佣金 %.0f 元把实际佣金抬到万 %.2f"
                    "（名义万 %.2f）；做到 %d 股以上才真正按万 %.2f 计价"
                    % (buy_amt, comm_threshold, min_comm, eff_comm_buy, comm * 10000,
                       need_shares, comm * 10000))

        fee_ps = round(fee_total / t_shares, 4)
        net_ps = round(spread - fee_ps, 4)

        net_total = round(net_ps * t_shares, 2)
        thin = round(net_total / pos_shares, 4) if pos_shares else 0.0
        new_cost = r2(entry - thin)
        gap_to_breakeven = entry - last
        rounds = None
        if thin > 0 and gap_to_breakeven > 0:
            rounds = int(math.ceil(gap_to_breakeven / thin))

        t_stop_line = price_of(s["low22"] * 0.998)
        if last < t_stop_line:
            warnings.append("现价 %.2f 已跌破箱体下沿 %.2f，停止做 T，优先降仓位"
                            % (last, t_stop_line))
            action_s = "stop_t"
        else:
            action_s = "place_order"

        if net_ps <= 0:
            warnings.append("价差扣除双边费用后为负（%.2f 元/股），硬做必亏，放弃该笔" % net_ps)
        elif spread < min_atr_mult * atr60:
            warnings.append("价差 %.2f 元仅 %.2f×60分钟ATR，低于 %.1f×ATR 门槛，"
                            "单次利润薄、容错空间小"
                            % (spread, spread / atr60, min_atr_mult))
        if spread < last * 0.006:
            warnings.append("价差不足现价的 0.6%，扣费后利润过薄，不建议执行")
        if t_ratio > 0.5:
            warnings.append("做 T 比例 %.0f%% 超过底仓一半，一旦单边反向会显著改变成本结构"
                            % (t_ratio * 100))
        if rounds and rounds > 20:
            warnings.append("按当前价差需连续 %d 次全对才能把成本摊至现价，"
                            "实际成功率远低于此，不能作为解套方案向客户承诺" % rounds)
        if t_shares * buy_px > equity:
            warnings.append("正 T 买入段需可用资金约 %.0f 元，超过账户权益，需核实现金余额"
                            % (t_shares * buy_px))

        out = {
            "code": code,
            "name": d.get("name", ""),
            "mode": mode,
            "as_of": daily[-1].get("date", ""),
            "action": action_s,
            "last": r2(last),
            "plan": {
                "sell_trigger": sell_px,
                "buy_trigger": buy_px,
                "spread": spread,
                "t_shares": t_shares,
                "t_stop_line": t_stop_line,
                "sell_from": sell_label,
                "buy_from": buy_label,
                "hold_days": t_hold,
                "expire_date": compute_expire(daily[-1].get("date", ""), trade_days, t_hold),
                "review_date": compute_expire(daily[-1].get("date", ""), trade_days,
                                              min(5, t_hold)),
                "hold_basis": t_basis,
                "hold_source": hold_source,
            },
            "metrics": {
                "atr14": r2(atr),
                "atr60": r2(atr60),
                "atr_src": atr_src,
                "atr_pct": round(s["atr_pct"], 2) if s["atr_pct"] else None,
                "vol5_ratio": round(s["vol5_ratio"], 2) if s["vol5_ratio"] else None,
                "sell_pct": round((sell_px / last - 1) * 100, 2),
                "buy_pct": round((buy_px / last - 1) * 100, 2),
                "spread_pct": round(spread / last * 100, 2),
                "spread_atr": round(spread / atr60, 2),
                "fee_per_share": fee_ps,
                "fee_total": fee_total,
                "fee_mode": fee_mode,
                "eff_comm_buy_wan": round(eff_comm_buy, 2) if eff_comm_buy else None,
                "eff_comm_sell_wan": round(eff_comm_sell, 2) if eff_comm_sell else None,
                "net_per_share": net_ps,
                "net_total": net_total,
                "thin_per_share": thin,
                "new_cost": new_cost,
                "cost_gap": round(gap_to_breakeven, 2),
                "rounds_to_breakeven": rounds,
                "position_shares": pos_shares,
                "position_value": round(last * pos_shares, 2),
                "entry": r2(entry),
            },
            "structure": {
                "high22": r2(s["high22"]), "low22": r2(s["low22"]),
                "ma20": r2(s["ma20"]) if s["ma20"] else None,
                "bars_used": s["bars"],
                "box_width": s["box_width"],
                "box_atr": s["box_atr"],
                "verdict": s["verdict"],
            },
            "warnings": warnings,
            "checks": [
                "反 T：先卖底仓老股（当日可卖），再低位买回同等股数，总股数不变",
                "正 T：先买新股（当日不可卖），再卖底仓老股；卖出部分必须是底仓，不是当日买入",
                "两张条件单互不联动：单边成交后必须手动执行另一边，否则变成单边加仓或裸卖",
                "费用口径：%s；一次做 T 两笔委托合计 %.2f 元" % (fee_mode, fee_total),
                "每笔委托独立计最低佣金：做 T 固定 2 笔（买 1 卖 1）；拆单执行会让佣金按笔数倍增",
                "除权除息：持仓期间如发生分红送转，成本价与边界需按除权价重设",
            ],
        }
        return out

    else:
        fail("mode 仅支持 breakout / pullback / protect / swing_t，收到: %s" % mode)

    trigger = plan["trigger"]
    stop = plan["stop"]
    tp = plan["take_profit"]
    order_price = plan["order_price"]

    r_unit = trigger - stop
    rr = (tp - trigger) / r_unit if r_unit > 0 else 0

    # 第 3 层·有效期：到达第 2 层止盈目标（tp_mfe）的 hold_q 分位天数 + hold_wait 等触发缓冲。
    # 显式给了 hold_days 才用手动值；长历史样本不足时退回旧 auto_hold_days。
    hold_basis = None
    hold_source = "manual" if d.get("hold_days") is not None else "auto"
    if hold_source == "auto" and mode in ("pullback", "breakout"):
        hd, hold_basis, hold_target_days, hold_samples, _ns = dynamic_hold(
            daily_hist, tp_mfe, hold_q, hold_wait, prior=prior_info)
        if hd is None:
            warnings.append(hold_basis)
            tgt_pct = abs(tp - last) / last * 100 if tp else (s["atr_pct"] or 3) * 2
            hd2, basis2, _hit = auto_hold_days(tgt_pct, s["atr_pct"], daily_long, "up", 10, 60)
            lo_h = int(PARAMS["hold_lo"])
            hi_h = int(PARAMS["hold_hi"])
            if hd2:
                hold_days = max(lo_h, min(hi_h, hd2))
                hold_basis = basis2
            else:
                hold_days = max(lo_h, min(hi_h, 20))
                hold_basis = "长历史不足，默认 20 日"
        else:
            hold_days = hd
        plan["hold_days"] = hold_days

    if mode != "protect":
        # 建仓粗筛：赔率 rr = (止盈 − 触发) / (触发 − 止损) 必须 > min_rr
        min_rr = float(PARAMS["min_rr"])
        if rr <= min_rr:
            warnings.append("赔率 %.2f ≤ %.2f（赔率不大于下限，粗筛不过），建议放弃该笔" % (rr, min_rr))
        dist = round((order_price / last - 1) * 100, 4)
        max_dist = float(PARAMS["max_order_dist_pct"])
        if dist > max_dist:
            warnings.append("委托价距现价 %.1f%% 超过 %.1f%% 上限，触发概率低，不建议执行" % (dist, max_dist))

    if mode == "protect":
        ref = plan["entry"]
        fixed_tp = plan["take_profit"]
        risk_per_share = max(0.0, ref - stop)
        risk_amount = risk_per_share * shares
        rr = (fixed_tp - ref) / (ref - stop) if (fixed_tp and ref > stop) else None
        metrics = {
            "atr14": r2(atr),
            "atr_pct": round(s["atr_pct"], 2) if s["atr_pct"] else None,
            "vol5_ratio": round(s["vol5_ratio"], 2) if s["vol5_ratio"] else None,
            "risk_per_share": r2(risk_per_share),
            "risk_amount": round(risk_amount, 2),
            "risk_pct_actual": round(risk_amount / equity * 100, 2) if equity else None,
            "position_value": round(last * shares, 2),
            "position_pct": round(last * shares / equity * 100, 2) if equity else None,
            "risk_reward": round(rr, 2) if rr is not None else None,
            "stop_pct": round((stop / last - 1) * 100, 2),
            "target_pct": round((fixed_tp / last - 1) * 100, 2) if fixed_tp else None,
            "unrealized_pnl": round((last - ref) * shares, 2),
            "unrealized_pct": round((last / ref - 1) * 100, 2),
            "locked_profit": round(max(0.0, stop - ref) * shares, 2),
        }
    else:
        risk_per_share = order_price - stop
        risk_amount = risk_per_share * shares
        metrics = {
            "atr14": r2(atr),
            "atr_pct": round(s["atr_pct"], 2) if s["atr_pct"] else None,
            "vol5_ratio": round(s["vol5_ratio"], 2) if s["vol5_ratio"] else None,
            "risk_per_share": r2(risk_per_share),
            "risk_amount": round(risk_amount, 2),
            "risk_budget_pct": round(risk_budget, 2) if risk_budget is not None else None,
            "risk_pct_actual": round(risk_amount / equity * 100, 2) if equity else None,
            "position_value": round(order_price * shares, 2),
            "position_pct": round(order_price * shares / equity * 100, 2) if equity else None,
            "risk_reward": round(rr, 2),
            "stop_pct": round((stop / trigger - 1) * 100, 2),
            "stop_atr_mult": round(stop_mult, 2) if stop_mult is not None else None,
            "stop_samples": stop_samples,
            "target_pct": round((tp / trigger - 1) * 100, 2),
            "tp_mfe_pct": round(tp_mfe * 100, 1) if tp_mfe is not None else None,
            "tp_samples": tp_samples,
            "hold_target_days": hold_target_days,
            "hold_samples": hold_samples,
            "hist_window_bars": hist_info.get("window_bars") if hist_info else None,
            "hist_available_bars": hist_info.get("available_bars") if hist_info else None,
            "hist_stable": hist_info.get("stable") if hist_info else None,
            "hist_stability_pct": hist_info.get("max_diff_pct") if hist_info else None,
            "hist_prior_bucket": prior_info["bucket"] if prior_info else None,
            "hist_prior_weight_pct": round(prior_info["w"] * 100, 1) if prior_info else None,
        }

    out = {
        "code": code,
        "name": d.get("name", ""),
        "mode": mode,
        "as_of": daily[-1].get("date", ""),
        "action": "immediate_exit" if force_exit else "place_order",
        "last": r2(last),
        "plan": {
            "trigger": r2(trigger),
            "order_price": r2(order_price),
            "shares": shares,
            "stop": r2(stop),
            "take_profit": r2(tp) if tp is not None else None,
            "hold_days": hold_days,
            "expire_date": compute_expire(daily[-1].get("date", ""), trade_days, hold_days)
            or estimate_expire(daily[-1].get("date", ""), hold_days),
            "expire_is_estimate": compute_expire(daily[-1].get("date", ""), trade_days, hold_days) is None,
            "review_date": compute_expire(daily[-1].get("date", ""), trade_days,
                                          min(5, hold_days))
            or estimate_expire(daily[-1].get("date", ""), min(5, hold_days)),
            "hold_basis": hold_basis,
            "hold_source": hold_source,
            # 工作字典里动态附加的字段（suggested_tp* / tp_rate_basis 等）原样透传，
            # 不再因输出组装只挑固定键而丢失；重复键以动态值为准
            **{k: v for k, v in plan.items()
               if k not in ("trigger", "order_price", "stop", "take_profit")},
        },
        "metrics": metrics,
        "structure": {
            "high22": r2(s["high22"]), "low22": r2(s["low22"]),
            "high60": r2(s["high60"]) if s["high60"] else None,
            "low60": r2(s["low60"]) if s["low60"] else None,
            "ma20": r2(s["ma20"]) if s["ma20"] else None,
            "ma60": r2(s["ma60"]) if s["ma60"] else None,
            "bars_used": s["bars"],
            "box_width": s["box_width"],
            "box_atr": s["box_atr"],
            "verdict": s["verdict"],
            "support_from": plan.get("support_from"),
            "stage": plan.get("stage"),
        },
        "warnings": warnings,
        "checks": [
            "T+1：当日买入的仓位今日无法卖出，止损只能次日生效",
            "价格笼子：限价委托不得偏离基准价超 2%，券商端已按此约束",
            "数量单位：%d 股整数倍（科创板最低 200 股，需自行调整）" % lot,
            "除权除息：持仓期间如发生分红送转，需按除权价重设条件单",
        ],
    }
    _ev = evaluate_plan(out, last)
    out["executable"] = _ev["ok"]
    out["exec_reasons"] = _ev["reasons"]
    return out



def evaluate_plan(out, last=None):
    """建仓方案统一可执行判断（实盘、参数包、回测共用同一入口，不重复写门槛）。"""
    plan = out.get("plan") or {}
    m = out.get("metrics") or {}
    warns = out.get("warnings") or []
    reasons = []
    trig = plan.get("trigger")
    stop = plan.get("stop")
    tp = plan.get("take_profit")
    shares = plan.get("shares") or 0
    if not trig or stop is None or not tp or shares <= 0:
        return {"ok": False, "score": -9.0, "rr": None, "dist_pct": None, "reasons": ["无有效价位或股数为0"]}
    rr = m.get("risk_reward")
    if rr is None:
        return {"ok": False, "score": -9.0, "rr": None, "dist_pct": None, "reasons": ["无赔率"]}
    ref_last = last if last is not None else out.get("last")
    op = plan.get("order_price")
    dist = round((op / ref_last - 1) * 100, 4) if (op and ref_last) else 0.0
    min_rr = float(PARAMS["min_rr"])
    max_dist = float(PARAMS["max_order_dist_pct"])
    if rr <= min_rr:
        reasons.append("赔率 %.2f ≤ %.2f" % (rr, min_rr))
    if dist > max_dist:
        reasons.append("委托价距现价 %.1f%% 超 %.1f%%" % (dist, max_dist))
    for w in warns:
        if ("建议放弃" in w) or ("不建议执行" in w) or ("不成立" in w):
            reasons.append(w)
    ok = not reasons
    score = 0.5 * rr - 0.5
    return {"ok": ok, "score": score, "rr": rr, "dist_pct": round(dist, 2), "reasons": reasons}


def main():
    if len(sys.argv) < 2:
        fail("用法: python calc_params.py input.json")
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        d = json.load(f)
    try:
        out = calc_dict(d)
    except CalcError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
