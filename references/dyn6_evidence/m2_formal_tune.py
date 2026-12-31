#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dyn-6 正式 M2 封闭自我调参（严格一次只封闭测 1 个参数，白名单强校验）。

机制内核：目标止盈兑现率约束最大止盈空间 + 平均回撤止损（各自当时 ATR 尺度）+ 最短达标 H。
基线：纯日线骨架 dyn-4 原参数（主基线，唯一判定对照）；dyn-5 定稿参数并列附报参考。
"""
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

REPO = Path(r"C:\AIdocument\GitHubcloud\condition-order-skill")
sys.path.insert(0, str(REPO / "scripts"))

WORK = REPO / ".workbuddy" / "dyn6"
DATA_DIR = Path(r"C:\AIdocument\condition-order-data\dyn6_small\design")
START_DATE = "2022-01-04"
END_DATE = "2025-06-30"

BASE_MAIN = {
    "pricing_model": "quantile", "use_hist_prior": True,
    "struct_win": 22, "pullback_above_ma20": True, "pullback_use_m60_support": False,
    "stop_q": 60.0, "stop_mae_win": 20, "stop_d_lo": 1.2, "stop_d_hi": 3.0,
    "tp_q": 55.0, "tp_horizon": 60,
    "hold_mode": "target_mfe", "hold_q": 30.0, "hold_wait": 2, "hold_lo": 10, "hold_hi": 60,
    "observe_step": 5, "min_rr": 1.0, "max_order_dist_pct": 8.0,
    "risk_pct": 1.5, "risk_budget_lo": 0.5, "risk_budget_hi": 1.5, "risk_mode": "fixed", "max_pos_pct": 30.0,
    "hist_max_bars": 1250, "hist_min_bars": 250, "hist_stability_tol": 0.15, "hist_ref_q": 50.0,
}

REF_DYN5 = {
    "pricing_model": "quantile", "use_hist_prior": True,
    "stop_q": 60.0, "stop_mae_win": 20, "stop_d_lo": 1.2, "stop_d_hi": 3.0,
    "tp_q": 55.0, "tp_horizon": 55,
    "hold_mode": "atr_band", "hold_q": 40.0, "hold_wait": 1, "hold_lo": 5, "hold_hi": 15,
    "hold_look_horizon": 20, "hold_target_atr_mult": 2.0,
    "observe_step": 2, "pullback_above_ma20": True, "pullback_use_m60_support": False,
    "min_rr": 1.0, "max_order_dist_pct": 8.0,
    "risk_pct": 1.5, "risk_budget_lo": 0.5, "risk_budget_hi": 1.5, "risk_mode": "fixed", "max_pos_pct": 30.0,
}

BASE_DYN6_START = {
    "pricing_model": "balance_path", "use_hist_prior": False,
    "struct_win": 22, "pullback_above_ma20": True, "pullback_use_m60_support": False,
    "hold_lo": 5, "hold_hi": 15, "dist_lo_pct": 3.0, "dist_hi_pct": 6.0,
    "k_dist": 1.6, "observe_step": 2, "tp_target_prob": 0.35, "rr_req": 1.2, "min_tp_atr": 0.8,
    "delta": 0.5, "risk_mode": "fixed",
    "stop_d_lo": 1.2, "stop_d_hi": 3.0, "min_path_samples": 30, "path_hist_buffer": 30,
    "risk_pct": 1.5, "risk_budget_lo": 0.5, "risk_budget_hi": 1.5, "max_pos_pct": 30.0,
}


def _work_run(task):
    code, name, bars, tdays, overrides = task
    sys.path.insert(0, str(REPO / "scripts"))
    import backtest as BT
    r = BT.run_strict(bars, tdays, code=code, name=name, start_date=START_DATE, end_date=END_DATE,
                      param_overrides=overrides)
    if r is None:
        return None
    h1 = [(d, v) for d, v in r["daily_eq"] if START_DATE <= d <= "2023-12-29"]
    h2 = [(d, v) for d, v in r["daily_eq"] if "2024-01-01" <= d <= END_DATE]
    r["ret_first_half_pct"] = round((h1[-1][1] / h1[0][1] - 1.0) * 100.0, 3) if len(h1) > 1 else 0.0
    r["ret_second_half_pct"] = round((h2[-1][1] / h2[0][1] - 1.0) * 100.0, 3) if len(h2) > 1 else 0.0
    r.pop("daily_eq", None)
    return r


def summarize(results):
    n = len(results)
    avg = lambda k: round(sum(r[k] for r in results) / n, 4) if n else 0.0
    rdr_list = [r["total_return_pct"] / max(r["mdd_pct"], 0.05) for r in results]
    tot_tp = sum(r["outcomes"]["止盈"] for r in results)
    tot_fill = sum(r["n_fills"] for r in results)
    return {
        "n_stocks": n,
        "mean_ret_pct": avg("total_return_pct"),
        "mean_mdd_pct": avg("mdd_pct"),
        "mean_rdr": round(sum(rdr_list) / n, 4),
        "mean_annual_trades": avg("annual_trades"),
        "mean_hold_plan_days": avg("avg_hold_plan_days"),
        "mean_hold_eq15_ratio": avg("hold_eq_15_ratio"),
        "mean_win_rate_pct": avg("win_rate_pct") if all(r["win_rate_pct"] is not None for r in results) else 0.0,
        "pooled_win_rate_pct": round(tot_tp / tot_fill * 100.0, 2) if tot_fill else 0.0,
        "mean_first_half_ret_pct": round(sum(r.get("ret_first_half_pct") or 0.0 for r in results) / n, 3),
        "mean_second_half_ret_pct": round(sum(r.get("ret_second_half_pct") or 0.0 for r in results) / n, 3),
        "max_plan_risk_pct": max(r["max_plan_risk_pct"] for r in results),
        "max_plan_pos_pct": max(r["max_plan_pos_pct"] for r in results),
        "over_risk_max": max(r["over_risk_ratio_pct"] for r in results),
        "over_pos_max": max(r["over_pos_ratio_pct"] for r in results),
        "lookahead_violations_sum": sum(r["lookahead_violations"] for r in results),
        "holding_violations_sum": sum(r["new_period_holding_violations"] for r in results),
        "mean_fills": round(sum(r["n_fills"] for r in results) / n, 2),
        "mean_tp_n": round(tot_tp / n, 2),
    }


def hard_violations_dyn6(s, freq_min_line):
    v = []
    if s["over_risk_max"] > 0:
        v.append("风险超1.5%")
    if s["over_pos_max"] > 0:
        v.append("仓位超30%")
    if s["lookahead_violations_sum"] > 0 or s["holding_violations_sum"] > 0:
        v.append("未来函数或持仓重叠违规")
    if s["mean_hold_plan_days"] < 5.0 or s["mean_hold_plan_days"] > 14.5:
        v.append("平均计划期越界 %.2f" % s["mean_hold_plan_days"])
    if s["mean_hold_eq15_ratio"] > 50.0:
        v.append("顶格15占比超50%% (%.1f%%)" % s["mean_hold_eq15_ratio"])
    if s["mean_annual_trades"] + 1e-9 < freq_min_line:
        v.append("年均笔数低于频率线%.2f (%.2f)" % (freq_min_line, s["mean_annual_trades"]))
    return v


def pick_best(valid_cands):
    """事前写死的选优：先看收益>基线且回撤<=基线的子集，按平均卡玛比最高（5%内取止盈占比高者）。"""
    return None


def main():
    t0 = time.time()
    meta = json.loads((DATA_DIR / "pool_meta.json").read_text(encoding="utf-8"))
    tdays = json.loads((DATA_DIR / "trade_days.json").read_text(encoding="utf-8"))
    items = []
    for s in meta["stocks"]:
        p = json.loads((DATA_DIR / (s["code"] + ".json")).read_text(encoding="utf-8"))
        assert all(b["date"] <= END_DATE for b in p["bars"])
        items.append((p["code"], p["name"], p["bars"]))

    log = {"design_stocks": [(it[0], it[1]) for it in items], "range": [START_DATE, END_DATE],
           "base_main": BASE_MAIN, "base_dyn6_start": dict(BASE_DYN6_START), "steps": []}

    with mp.Pool(processes=8) as pool:
        base_tasks = []
        for ov in (BASE_MAIN, REF_DYN5, BASE_DYN6_START):
            for it in items:
                base_tasks.append((it[0], it[1], it[2], tdays, dict(ov)))
        base_res = pool.map(_work_run, base_tasks)
        base_summaries = {}
        for idx, tag in enumerate(["MAIN_BASE", "REF_DYN5", "DYN6_START"]):
            chunk = base_res[idx * 5:(idx + 1) * 5]
            s = summarize(chunk)
            base_summaries[tag] = {"summary": s, "per_stock": chunk}
            print("[%s] 收 %.2f%% 撤 %.2f%% 年均笔 %.2f 止盈占比 %.1f%% 均H %.2f" % (
                tag, s["mean_ret_pct"], s["mean_mdd_pct"], s["mean_annual_trades"],
                s["pooled_win_rate_pct"], s["mean_hold_plan_days"]), flush=True)
        log["baselines"] = base_summaries
        bm = base_summaries["MAIN_BASE"]["summary"]
        freq_min_line = round(bm["mean_annual_trades"] * 0.90, 4)

        def choose_from(step_rec, pool_cands, allowed_keys):
            # 选优函数（事前规则）
            nonlocal_base = pool_cands
            valid = [c for c in step_rec["candidates"] if not c["hard_violations"]]
            def better(c):
                return (c["summary"]["mean_rdr"], c["summary"]["pooled_win_rate_pct"])
            chosen = None
            fb = False
            if valid:
                pref = [c for c in valid
                        if c["summary"]["mean_ret_pct"] > bm["mean_ret_pct"]
                        and c["summary"]["mean_mdd_pct"] <= bm["mean_mdd_pct"] + 1e-9]
                pool_use = pref if pref else valid
                mx = max(c["summary"]["mean_rdr"] for c in pool_use)
                near = [c for c in pool_use if c["summary"]["mean_rdr"] >= mx - max(0.05, abs(mx) * 0.05)]
                best = max(near, key=lambda c: (c["summary"]["pooled_win_rate_pct"], c["summary"]["mean_annual_trades"]))
                chosen = best["value"]
            else:
                fb = True
                best = max(step_rec["candidates"], key=lambda c: c["summary"]["mean_annual_trades"])
                chosen = best["value"]
            step_rec["chosen"] = chosen
            step_rec["fallback_used"] = fb
            return chosen

        steps = [
            ("Step1_k_dist", "k_dist", [1.2, 1.6, 2.0]),
            ("Step2_observe_step", "observe_step", [1, 2, 3]),
            ("Step3_tp_target_prob", "tp_target_prob", [0.30, 0.35, 0.40]),
            ("Step4_rr_req", "rr_req", [1.1, 1.2, 1.3]),
        ]
        cur = dict(BASE_DYN6_START)
        for sname, pkey, cands in steps:
            print("\n=== %s 候选 %s ===" % (sname, cands), flush=True)
            tasks = []
            for cv in cands:
                ov = dict(cur)
                ov[pkey] = cv
                diff_keys = {k for k in ov if ov.get(k) != cur.get(k)}
                assert diff_keys <= {pkey}, "跨层违规！%s" % diff_keys
                for it in items:
                    tasks.append((it[0], it[1], it[2], tdays, ov))
            res = pool.map(_work_run, tasks)
            srec = {"step": sname, "param": pkey, "candidates": []}
            for idx, cv in enumerate(cands):
                chunk = res[idx * 5:(idx + 1) * 5]
                s = summarize(chunk)
                v = hard_violations_dyn6(s, freq_min_line)
                srec["candidates"].append({"value": cv, "summary": s, "hard_violations": v})
                print("  %s=%s -> 收 %.2f%% 撤 %.2f%% 卡玛 %.3f 年均笔 %.2f 止盈占比 %.1f%% 均H %.2f 顶15 %.1f%% 否决:%s" % (
                    pkey, cv, s["mean_ret_pct"], s["mean_mdd_pct"], s["mean_rdr"], s["mean_annual_trades"],
                    s["pooled_win_rate_pct"], s["mean_hold_plan_days"], s["mean_hold_eq15_ratio"], v if v else "无"), flush=True)
            choose_from(srec, None, {pkey})
            cur[pkey] = srec["chosen"]
            log["steps"].append(srec)
            print("  => 冻结 %s = %s (fallback=%s)" % (pkey, srec["chosen"], srec["fallback_used"]), flush=True)

        # Step 5 风险预算层（固定 vs 上限内动态 δ）
        print("\n=== Step5_risk_budget ===", flush=True)
        variants = [
            {"risk_mode": "fixed", "delta": cur["delta"]},
            {"risk_mode": "balance_scale", "delta": 0.3},
            {"risk_mode": "balance_scale", "delta": 0.5},
        ]
        r_tasks = []
        for rv in variants:
            ov = dict(cur)
            ov.update(rv)
            for it in items:
                r_tasks.append((it[0], it[1], it[2], tdays, ov))
        r_res = pool.map(_work_run, r_tasks)
        srec = {"step": "Step5_risk_budget", "candidates": []}
        for idx, rv in enumerate(variants):
            s = summarize(r_res[idx * 5:(idx + 1) * 5])
            v = hard_violations_dyn6(s, freq_min_line)
            srec["candidates"].append({"value": rv, "summary": s, "hard_violations": v})
            print("  %s -> 收 %.2f%% 撤 %.2f%% 卡玛 %.3f 年均笔 %.2f 止盈占比 %.1f%% 否决:%s" % (
                rv, s["mean_ret_pct"], s["mean_mdd_pct"], s["mean_rdr"], s["mean_annual_trades"],
                s["pooled_win_rate_pct"], v if v else "无"), flush=True)
        # 动态预算规则：需优于固定预算才留，否则固定
        fixed_c = srec["candidates"][0]
        dyn_better = [c for c in srec["candidates"][1:]
                      if not c["hard_violations"]
                      and c["summary"]["mean_rdr"] > fixed_c["summary"]["mean_rdr"] + 1e-6
                      and c["summary"]["mean_mdd_pct"] <= fixed_c["summary"]["mean_mdd_pct"] + 1e-6]
        best_r = max(dyn_better, key=lambda c: c["summary"]["mean_rdr"]) if dyn_better else fixed_c
        srec["chosen"] = best_r["value"]
        srec["fallback_used"] = False
        cur.update(best_r["value"])
        log["steps"].append(srec)

    log["final_frozen_params"] = dict(cur)
    log["elapsed_sec"] = round(time.time() - t0, 1)
    (WORK / "m2_formal_tune_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    (WORK / "m2_formal_frozen_params.json").write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 正式 M2 封闭调参完成（%.1f 秒）===" % log["elapsed_sec"], flush=True)
    print("最终冻结旋钮：%s" % json.dumps({k: cur[k] for k in
          ["k_dist", "observe_step", "tp_target_prob", "rr_req", "delta", "risk_mode"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
