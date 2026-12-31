# -*- coding: utf-8 -*-
"""dyn-5 前瞻纸面跟踪器（2027 起前瞻跟踪专用；参数哈希只读锁定，改参即报错停机）。

使用原则：
- 参数哈希必须与 references/dyn5_frozen_manifest.json 中登记的 frozen_params_sha256 完全一致；
- 跟踪区间从 track_start（2027 年首个交易日附近，由冻结清单指定）起算，每次输入最新完整日线重放到最新交易日
  （由于引擎无未来函数，重放到任意日的结果等价于逐日推进，绝不使用未来数据）；
- 每次运行把跟踪摘要追加写入本地日志文件（只追加、不覆盖历史），供事后核对前瞻净值与交易频率。
"""
import sys
import os
import json
import hashlib
import argparse
from datetime import datetime
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import calc_params as CP  # noqa: E402
import backtest as BT  # noqa: E402


def canon_params_sha(params_dict):
    s = json.dumps(params_dict, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(s).hexdigest()


def load_frozen_manifest(repo_root):
    mp = Path(repo_root) / "references" / "dyn5_frozen_manifest.json"
    if not mp.exists():
        raise FileNotFoundError("缺少冻结清单 references/dyn5_frozen_manifest.json，前瞻跟踪未启用或版本非冻结 dyn-5")
    return json.loads(mp.read_text(encoding="utf-8"))


def verify_frozen_params(manifest):
    cur_sha = canon_params_sha(dict(CP.PARAMS))
    exp_sha = manifest["frozen_params_sha256"]
    if cur_sha != exp_sha:
        raise RuntimeError("跟踪期内参数哈希发生变化（期望 %s 实得 %s），按前瞻纪律立即停机，禁止改参继续跟踪！" % (exp_sha, cur_sha))
    if CP.PARAMS_VERSION != manifest.get("params_version", "dyn-5"):
        raise RuntimeError("PARAMS_VERSION 与冻结清单不一致，拒绝跟踪！")
    return True


def run_forward(input_json, repo_root=None, state_out=None, append_log=None):
    repo_root = repo_root or Path(HERE).parent
    manifest = load_frozen_manifest(repo_root)
    verify_frozen_params(manifest)

    with open(input_json, "r", encoding="utf-8") as f:
        d = json.load(f)
    track_start = manifest.get("track_start", "2027-01-01")
    tdays = d.get("trade_days") or []
    stocks = d.get("stocks") or []
    if not tdays or not stocks:
        raise ValueError("输入需包含 trade_days 与 stocks（每个含 code/name/bars）")

    # 找所有 K 线日期 <= 最大交易日的最新日期作为本次跟踪截止日
    all_dates = sorted({b["date"] for s in stocks for b in s["bars"] if track_start <= b["date"]})
    end_date = all_dates[-1] if all_dates else track_start

    results = BT.eval_stocks_parallel(stocks, tdays, track_start, end_date,
                                      param_overrides=manifest["frozen_params"],
                                      workers=int(d.get("workers", 4)))
    rets = [r["total_return_pct"] for r in results]
    mdds = [r["mdd_pct"] for r in results]
    fills = sum(r["n_fills"] for r in results)
    summary = {
        "run_at": datetime.now().isoformat(),
        "track_start": track_start, "end_date": end_date,
        "frozen_params_sha256": manifest["frozen_params_sha256"],
        "n_stocks": len(results),
        "mean_ret_pct": round(sum(rets) / len(rets), 4) if rets else 0.0,
        "mean_mdd_pct": round(sum(mdds) / len(mdds), 4) if mdds else 0.0,
        "total_fills": fills,
        "stocks_detail": [
            {"code": r["code"], "name": r["name"], "ret_pct": r["total_return_pct"], "mdd_pct": r["mdd_pct"],
             "fills": r["n_fills"], "last_trade": r["trades"][-1] if r["trades"] else None}
            for r in results
        ],
    }
    if append_log:
        with open(append_log, "a", encoding="utf-8") as f:
            f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    if state_out:
        with open(state_out, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="输入 JSON：含 trade_days 与 stocks（bars 升序，含 track_start 之前预热历史）")
    ap.add_argument("--state-out", default=None)
    ap.add_argument("--append-log", default=None)
    a = ap.parse_args()
    out = run_forward(a.input, state_out=a.state_out, append_log=a.append_log)
    print(json.dumps({k: out[k] for k in ("run_at", "track_start", "end_date", "n_stocks", "mean_ret_pct", "mean_mdd_pct", "total_fills")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
