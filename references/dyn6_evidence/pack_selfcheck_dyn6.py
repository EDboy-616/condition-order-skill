#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dyn-6 实验分支正式参数包链路自检（仅在 v1.3.0-dyn6-exp 代码下运行）。

产出明确标注为「dyn-6 实验版」的参数包 HTML 与成对内部底稿 md，供验证随机测票链路可用性。
"""
import csv
import json
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(r"C:\AIdocument\GitHubcloud\condition-order-skill")
WORK = REPO / ".workbuddy" / "dyn6"
OUT_DIR = Path(r"C:\Users\WORK\DoubaoWork\chats\2026-12-31\new-chat")
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / ".workbuddy" / "dyn5"))
import pack_builder as PB  # noqa: E402
import calc_params as CP  # noqa: E402

AS_OF = "2026-12-31"
assert CP.PARAMS_VERSION == "dyn-6", "必须在 dyn-6 实验分支代码下运行，当前版本: %s" % CP.PARAMS_VERSION


def run_cmd(cmd, timeout_sec=35):
    p = subprocess.Popen([str(x) for x in cmd], cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        out, err = p.communicate(timeout=timeout_sec)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        out, err = p.communicate()
        return -9, out or "", (err or "") + " [TIMEOUT_KILLED]"


def check_js_and_points(html_text, tag=""):
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html_text, flags=re.S)
    assert len(scripts) >= 2
    m_arr = re.search(r"var DATES=(\[.*?\]),\s*NET=(\[.*?\]),\s*PRICE=(\[.*?\]);", html_text, flags=re.S)
    assert m_arr
    dates, net, price = json.loads(m_arr.group(1)), json.loads(m_arr.group(2)), json.loads(m_arr.group(3))
    yn_m = re.search(r"function yNet\(v\)\{([^}]+)\}", html_text)
    yp_m = re.search(r"function yPrice\(v\)\{([^}]+)\}", html_text)
    assert yn_m and yp_m
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for i, sc in enumerate(scripts):
            f = td / f"s{i}.js"
            f.write_text(sc, encoding="utf-8")
            p = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            assert p.returncode == 0, f"{tag} script{i} 语法错误: {p.stderr}"
        f_eval = td / "e.js"
        f_eval.write_text(f"const yN=function(v){{{yn_m.group(1)}}}; console.log(JSON.stringify({{yn:yN({net[-1]})}}));", encoding="utf-8")
        pe = subprocess.run(["node", str(f_eval)], capture_output=True, text=True)
        assert pe.returncode == 0
        res = json.loads(pe.stdout.strip())
    c = re.search(r'class="bt-end bt-dotN" cx="[\d.]+" cy="([\d.]+)"', html_text)
    assert c and abs(float(c.group(1)) - round(res["yn"], 1)) < 0.06
    return {"n_points": len(dates), "end_y": round(res["yn"], 1)}


def fetch_all_codes():
    items_all = []
    for page in range(1, 60):
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
               "?page=%d&num=100&sort=symbol&asc=1&node=hs_a&_=%d" % (page, int(time.time())))
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                arr = json.loads(r.read().decode("gbk", errors="ignore"))
        except Exception:
            break
        if not arr:
            break
        items_all.extend(arr)
        time.sleep(0.2)
    return items_all


def main():
    work_dir = REPO / ".workbuddy" / "dyn6_exp_pack"
    work_dir.mkdir(parents=True, exist_ok=True)
    pool_cache = work_dir / "real_pool_cache.json"
    if pool_cache.exists():
        pool_all = json.loads(pool_cache.read_text(encoding="utf-8"))
    else:
        pool_all = []
        for attempt in range(3):
            raw = fetch_all_codes()
            tmp_pool = []
            seen = set()
            for it in raw:
                sym, nm = it.get("symbol", ""), it.get("name", "")
                if not re.match(r"^(sh60|sz00|sz30)\d{4}$", sym) or sym in seen:
                    continue
                if "ST" in nm.upper() or "退" in nm or nm[:1] in ("N", "C"):
                    continue
                seen.add(sym)
                tmp_pool.append({"code": sym, "name": nm})
            print(f"全A名单第{attempt+1}次拉取数量={len(tmp_pool)}", flush=True)
            if len(tmp_pool) >= 4400:
                tmp_pool.sort(key=lambda x: x["code"])
                pool_all = tmp_pool
                pool_cache.write_text(json.dumps(pool_all, ensure_ascii=False), encoding="utf-8")
                break
            time.sleep(1.0)
        if len(pool_all) < 4400:
            raise RuntimeError("全A名单未拉齐，放弃本轮自检以保护接口")

    bl = set(json.loads((WORK / "m2_blacklist_design.json").read_text(encoding="utf-8")))
    for extra in ["sz002674","sh600774","sh600316","sh603330","sh600276",
                  "sz300133","sz301355","sh603861","sz300832","sh600426",
                  "sh601566","sh603012","sz000718","sh603516","sz001316","sz002249","sz000766","sh603435","sz002248","sh600897"]:
        bl.add(extra)
    pool = [x for x in pool_all if x["code"] not in bl]
    random.Random(2026123102).shuffle(pool)
    seq_fp = work_dir / "real_candidates_locked_20261231.json"
    if not seq_fp.exists():
        seq_fp.write_text(json.dumps({"seed": 2026123102, "as_of": AS_OF, "candidates": pool[:60]}, ensure_ascii=False, indent=2), encoding="utf-8")
    cands = json.loads(seq_fp.read_text(encoding="utf-8"))["candidates"]
    print("真实全A确定性顺延候选前12只已锁：", [(x["code"], x["name"]) for x in cands[:12]], flush=True)
    chosen = None
    tried_known = json.loads((work_dir / "known_skipped.json").read_text(encoding='utf-8')) if (work_dir / 'known_skipped.json').exists() else []
    for cand in cands:
        if cand["code"] in tried_known:
            continue
        code, name = cand["code"], cand["name"]
        ddir = work_dir / code
        ddir.mkdir(parents=True, exist_ok=True)
        print(f"\n--- 尝试 {code} {name} ---", flush=True)
        rc, out, err = run_cmd([sys.executable, REPO / "scripts/fetch_data.py", "--code", code, "--as-of", AS_OF, "--out-dir", ddir])
        if rc != 0:
            print("fetch_data 失败，顺延：", err[-300:], flush=True)
            continue
        rc, out, err = run_cmd([sys.executable, REPO / "scripts/precheck.py", "--data-dir", ddir, "--code", code, "--as-of", AS_OF])
        pc_fp = ddir / "precheck.json"
        if rc != 0 or not pc_fp.exists():
            print("precheck 失败，顺延：", err[-300:], flush=True)
            continue
        pc = json.loads(pc_fp.read_text(encoding="utf-8"))
        if str(pc.get("status", "")).lower() == "reject":
            print("precheck reject 顺延：", pc.get("reason"), flush=True)
            continue

        daily = json.loads((ddir / "daily_full.json").read_text(encoding="utf-8"))
        m60 = json.loads((ddir / "m60.json").read_text(encoding="utf-8"))
        quote = json.loads((ddir / "quote.json").read_text(encoding="utf-8"))
        tdays = json.loads((ddir / "trade_days.json").read_text(encoding="utf-8"))
        nm_real = name or quote.get("name") or code
        base_in = {
            "code": code, "name": nm_real, "equity": 500000, "risk_pct": 1.5, "max_pos_pct": 30, "risk_mode": "fixed",
            "quote": {"last": float(quote.get("last") or daily[-1]["close"]), "prev_close": float(quote.get("prev_close") or daily[-2]["close"])},
            "daily": {"nodes": list(reversed(daily[-22:]))},
            "daily_long": {"nodes": list(reversed(daily[-120:]))},
            "daily_hist": {"nodes": list(reversed(daily[-1250:]))},
            "m60": {"nodes": list(reversed(m60[-120:]))} if m60 else {"nodes": []},
            "trade_days": tdays,
        }
        outs = {}
        for mode in ("pullback", "breakout"):
            fp_in = ddir / f"calc_in_{mode}.json"
            fp_in.write_text(json.dumps(dict(base_in, mode=mode), ensure_ascii=False), encoding="utf-8")
            rc, out, err = run_cmd([sys.executable, REPO / "scripts/calc_params.py", fp_in], timeout_sec=180)
            obj = json.loads(out) if out.strip() else {"error": err}
            (ddir / f"calc_out_{mode}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
            outs[mode] = obj
            print(f"  [{mode}] executable={obj.get('executable')} H={(obj.get('plan') or {}).get('hold_days')} ver={obj.get('params_version')} err={obj.get('error','')[:40]} why={str(obj.get('exec_reasons',''))[:70]}", flush=True)

        exec_list = [m for m in ("pullback", "breakout") if outs[m].get("executable")]
        if not exec_list:
            print("  两套均观望，顺延下一候选", flush=True)
            continue
        best_m = max(exec_list, key=lambda m: CP.evaluate_plan(outs[m], float(quote.get("last") or daily[-1]["close"]))["score"])
        chosen = (code, nm_real, best_m, outs[best_m], pc, ddir, daily)
        break

    if not chosen:
        raise SystemExit("候选内均未能产出可执行参数包（仅说明抽样候选偏观察，非代码崩溃）")

    code, name, rule, out, pc, ddir, daily = chosen
    code6 = code[2:]
    plan = out["plan"]
    met = out["metrics"]
    trig, op, sl, tp = plan["trigger"], plan["order_price"], plan["stop"], plan["take_profit"]

    # 同卡回测 CLI（近5年同规则重放）
    bt_in = {
        "code": code, "name": name, "equity": 500000, "risk_pct": 1.5, "max_pos_pct": 30, "risk_mode": "fixed",
        "daily": {"nodes": daily}, "m60_proxy": True,
    }
    bt_in_fp = ddir / "bt_same_card_in.json"
    bt_in_fp.write_text(json.dumps(bt_in, ensure_ascii=False), encoding="utf-8")
    tag = f"{AS_OF}_{name}_{code6}_dyn6实验_同卡"
    bt_out = ddir / "bt_out"
    rc, stdout, stderr = run_cmd([sys.executable, REPO / "scripts/backtest.py", bt_in_fp,
                                  "--out-dir", bt_out, "--tag", tag, "--rules", rule], timeout_sec=240)
    print("backtest CLI rc=", rc, stdout[-600:], stderr[-300:], flush=True)
    assert rc == 0, "同卡回测 CLI 失败"

    csv_fp = bt_out / f"{tag}_明细.csv"
    res_json = json.loads((bt_out / f"{tag}_结果.json").read_text(encoding="utf-8"))
    with open(csv_fp, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    pos_pct = round(float(met["position_pct"]), 2)
    pos_cheng = round(pos_pct / 10.0)
    if abs(pos_cheng - pos_pct / 10.0) > 0.15:
        pos_cheng = round(pos_pct / 10.0, 1)

    filled = [r for r in rows if r["outcome"] != "未触发"]
    exit_eq = {}
    eq = 100.0
    peak = 100.0
    mdd = 0.0
    n_tp = 0
    for r in filled:
        notional = float(r["order_price"]) * int(r["shares"])
        frac = float(r["pos_pct"]) / 100.0
        eq = eq * (1.0 + frac * float(r["pnl"]) / notional) if notional > 0 else eq
        exit_eq[r["exit_date"]] = round(eq, 2)
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak * 100.0)
        if r["outcome"] == "止盈":
            n_tp += 1
    n_fills = len(filled)
    win_pct = round(n_tp / n_fills * 100.0, 1) if n_fills else 0.0

    dates = [b["date"] for b in daily]
    price = [b["close"] for b in daily]
    net = []
    cur_eq = 100.0
    for d in dates:
        if d in exit_eq:
            cur_eq = exit_eq[d]
        net.append(cur_eq)
    assert abs(net[-1] - res_json["equity"]["final"]) < 0.05
    fee_obj, fee_years = PB.compute_fee(filled)
    pers = PB.period_rets(dates, net, AS_OF)
    pers_txt = {k: f"{v:+.2f}%" if v is not None else "--" for k, v in pers.items()}

    rule_cn = "回踩买入" if rule == "pullback" else "突破买入"
    master_fp = REPO / "samples/2026-12-21_金山办公_688111_参数包.html"
    spec = {
        "code6": code6, "name": name, "kicker_no": "20261231-EXP6",
        "sub_text": f"{rule_cn} ｜ dyn-6 实验版代码样例 ｜ 数据截至 {AS_OF} 收盘（{out.get('params_version')}）",
        "trig": trig, "op": op, "tp": tp, "sl": sl, "last": daily[-1]["close"], "last_md": AS_OF[5:],
        "pos_pct": pos_pct, "pos_cheng": pos_cheng, "hold_days": plan["hold_days"],
        "expire_mmdd": plan["expire_date"][5:], "review_mmdd": plan["review_date"][5:],
        "start_mmdd": (sorted(d for d in json.loads((ddir / "trade_days.json").read_text(encoding="utf-8")) if d > AS_OF)[0] + " 9:30") if any(d > AS_OF for d in json.loads((ddir / "trade_days.json").read_text(encoding="utf-8"))) else "次日 9:30",
        "low22": out["structure"]["low22"], "atr14": met["atr14"],
        "dates": dates, "net": net, "price": price,
        "win_pct": win_pct, "n_tp": n_tp, "n_fills": n_fills, "mdd_pct": round(mdd, 2),
        "pers": pers, "fee_obj": fee_obj, "fee_years": fee_years,
        "lad_seed": int(code6),
    }
    html_out, _, _ = PB.build_from_master(master_fp.read_text(encoding="utf-8"), spec)
    info = check_js_and_points(html_out, tag="dyn6实验参数包")

    body = re.sub(r"<script.*?</script>", "", html_out, flags=re.S)
    body = re.sub(r"<style.*?</style>", "", body, flags=re.S)
    for w in ("客户", "投顾", "讲解课", "模拟", "期望", "收益承诺"):
        assert w not in body, f"禁词命中 {w}"
    assert body.count("胜率") == 1 and '<div class="k">胜率</div>' in body
    assert 'src="http' not in html_out and 'href="http' not in html_out

    html_name = f"{AS_OF}_{name}_{code6}_dyn6实验版_参数包.html"
    html_fp = OUT_DIR / html_name
    html_fp.write_text(html_out, encoding="utf-8")

    # 安装包实测：安装到临时目录后 sim_core.py 随包复制且 calc_params 可在脱离仓库目录下正常 import 运行
    with tempfile.TemporaryDirectory() as tinst:
        rc, o1, e1 = run_cmd([sys.executable, REPO / "scripts/install.py", "--target", tinst, "--force"])
        assert rc == 0, f"install.py 失败: {e1}"
        assert (Path(tinst) / "scripts" / "sim_core.py").exists(), "安装包缺少 scripts/sim_core.py"
        assert (Path(tinst) / "scripts" / "calc_params.py").exists()
        # 用安装目录里的脚本算同一份输入
        inp_test = Path(tinst) / "test_in.json"
        inp_test.write_text((ddir / f"calc_in_{rule}.json").read_text(encoding="utf-8"), encoding="utf-8")
        p_inst = subprocess.run([sys.executable, str(Path(tinst) / "scripts" / "calc_params.py"), str(inp_test)],
                                capture_output=True, text=True, encoding="utf-8", cwd=tinst)
        assert p_inst.returncode == 0, f"安装后 calc_params 运行失败: {p_inst.stderr} {p_inst.stdout[:200]}"
        o_inst = json.loads(p_inst.stdout)
        assert o_inst["plan"]["stop"] == plan["stop"] and o_inst["plan"]["take_profit"] == plan["take_profit"], "安装目录与仓库出卡不一致"

    md_name = f"{AS_OF}_{name}_{code6}_dyn6实验版_顾问底稿.md"
    md_text = f"""# {name}（{code6}）条件单方案 · dyn-6 实验分支内部底稿（不外发）

> **重要状态说明**：本参数包由本地实验标签 **`v1.3.0-dyn6-exp`** 的代码链路生成，用于证明该实验版「随机测一只股票出参数包」的工程链路可用。
> dyn-6 在 5 只全新样本外股票的一次性预注册验证中 **未全部通过**（3 项通过、3 项未通过），因此**未设为默认正式版本**；默认分支 `workdev` 已回退至稳定版 `v1.2.0-dyn5`。本底稿与参数包内展示的历史回测结果**不代表未来收益**。

## 一、基本信息
- 代码 / 名称：{code} {name} ｜ 数据截至：{AS_OF} 收盘（前复权收盘 {daily[-1]['close']:.2f}）
- 参数版本：`params_version = {out.get('params_version')}` ｜ 实验标签：`v1.3.0-dyn6-exp`
- 准入体检 `precheck.status`：`{pc.get('status')}`
- 本卡选中规则：**{rule_cn}**（两套均先试，按 `evaluate_plan().score` 取高者）

## 二、七件套（`calc_params.py` 原样输出）
| 项目 | 数值 |
|---|---|
| 监控 / 触发价 | {trig:.2f} |
| 买入委托价（基准价） | {op:.2f} |
| 止损价 | {sl:.2f}（基准价下 {(op-sl)/op*100:.2f}%） |
| 止盈价 | {tp:.2f}（基准价上 {(tp-op)/op*100:.2f}%） |
| 仓位 / 股数 | {pos_pct:.2f}%（约 {pos_cheng:g} 成），{plan['shares']} 股（50 万本金） |
| 有效期 | {plan['hold_days']} 个交易日（到期日 {plan['expire_date']}，到期 14:50 未平主动平仓） |
| 中途复核 / 观察复核 | 持仓复查 {plan['review_date']} / 空仓观察后 {CP.PARAMS['observe_step']} 个交易日复核 |

## 三、dyn-6 计算依据（大白话）
- 止损：{plan.get('stop_basis')}
- 止盈：{plan.get('tp_basis')}
- 持有期：{plan.get('hold_basis')}
- 仓位说明：{plan.get('risk_basis')}
- 历史路径样本：{met.get('path_samples')} 条（其中历史挂单未成交占比 {met.get('unfilled_hist_ratio',0)*100:.1f}%），风险占比 {met.get('risk_pct_actual')}%、动态委托距离上限 {met.get('dist_limit_pct')}%。

## 四、同卡回测（`backtest.py` 同卡明细 CSV 口径，含费用，仅供内部参考）
- 区间：{dates[0]} ~ {dates[-1]}（{len(dates)} 根日 K）
- 期末净值：**{net[-1]:.2f}**（即区间 {net[-1]-100:+.2f}%），最大回撤 **{mdd:.2f}%**，成交 **{n_fills}** 笔，其中止盈 {n_tp} 笔。
- 区间分段净值收益：{pers_txt}
- 自检通过项：JS 语法 node --check 全过、无头 yNet 末点与 SVG 坐标一致（{info}）、手续费按明细重算、禁词与“胜率仅 KPI 一处”合规、无外部链接、安装包包含 sim_core.py 且安装后出卡结果逐分一致。
"""
    md_fp = OUT_DIR / md_name
    md_fp.write_text(md_text, encoding="utf-8")

    summary = {"html": str(html_fp), "md": str(md_fp), "stock": {"code": code, "name": name},
               "rule": rule, "plan": plan, "net_final": net[-1], "mdd": round(mdd, 2), "n_fills": n_fills,
               "js_check": info, "install_test_ok": True}
    (WORK / "dyn6_exp_pack_selfcheck_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== dyn-6 实验参数包链路自检全部通过 ===", flush=True)
    print(json.dumps({k: summary[k] for k in ("html", "md", "net_final", "mdd", "n_fills")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
