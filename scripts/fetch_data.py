#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""取数（主力源 · 纯 Python 标准库）：腾讯前复权日线 / 60 分钟 + 新浪实时报价 + 交易日历。

实测记录与源分级（2026-12-29，详见 references/pack-data-pipeline.md）：
  主力（默认走这里，零依赖）：
    - 日线（前复权）  腾讯 fqkline  https://web.ifzq.gtimg.cn/appstock/app/fqkline/get （按年分块，单次 ≤640 根）
    - 60 分钟线       腾讯 mkline   https://ifzq.gtimg.cn/appstock/app/kline/mkline  （单次 ≤320 根；无复权参数）
    - 实时报价        新浪 hq.sinajs.cn（GBK，带 Referer）→ 失败回退腾讯 qt.gtimg.cn → 东财 push2 快照
    - 交易日历        腾讯指数 sh000001 日线（需带 qfq 参数）+ assets/data/cn_holidays.json 未来休市表
  备用（可选，需 pip 装包，装了才用）：
    - baostock：日线 / 60 分钟 / 交易日历（含未来）——腾讯失败时自动兜底
    - 东财 push2his K 线、akshare 的东财函数：频繁限流，不作主源（见文档）
    - eltdx：通达信协议，实测可取前复权日线 / 60 分钟 / 快照（未接入本脚本）

用法:
    python scripts/fetch_data.py --code sh600887 --as-of 2026-12-29 --out-dir 数据/600887

输出（--out-dir 下）:
    daily_full.json   东财… 不，腾讯前复权日线（自 as-of 往前 years 年，默认 5 年）
    m60.json          60 分钟线（最近 320 根 ≈ 80 个交易日；组装输入时取末 60 根）
    quote.json        实时报价（name / open / prev_close / last / high / low / volume / amount / date / time）
    trade_days.json   交易日历（历史取上证指数日线，未来按休市表补齐，覆盖 as-of 后 ≥60 自然日）
    fetch_meta.json   本次取数的源与条数（供追溯）

口径纪律：同一次计算里 daily / daily_long / m60 / 回测 / 股价线必须同一数据源、同一前复权口径。
"""
import argparse
import json
import socket
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOLIDAYS_FILE = ROOT / "assets" / "data" / "cn_holidays.json"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://finance.sina.com.cn"}


def _get(url, timeout=25, headers=None):
    """带重试的 HTTP GET；默认 IPv4 重试（部分网络 IPv6 走东财会断）。

    腾讯 web.ifzq.gtimg.cn 偶发 HTTP 501 时，自动回退同路径的 ifzq.gtimg.cn（2026-12-29 实测可用）。
    """
    hdr = headers or UA
    urls = [url]
    if "web.ifzq.gtimg.cn" in url:
        urls.append(url.replace("web.ifzq.gtimg.cn", "ifzq.gtimg.cn"))
    last = None
    for i in range(4):
        for u in urls:
            try:
                req = urllib.request.Request(u, headers=hdr)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.read()
            except Exception as e:      # noqa
                last = e
        time.sleep(1.2 + i * 1.5)
    raise last


def normalize_code(s):
    """sh600887 / sz000001 / 600887 → 带市场前缀。"""
    s = s.strip().lower()
    if s.startswith(("sh", "sz", "bj")):
        return s
    if s.startswith(("5", "6", "9")):          # 沪市股票/ETF、科创板
        return "sh" + s
    if s.startswith(("0", "1", "2", "3")):     # 深市股票/创业板/ETF
        return "sz" + s
    return "bj" + s


def _year_chunks(beg, end):
    cur = beg
    while cur <= end:
        if cur.month <= 6:
            e = min(end, date(cur.year, 6, 30))
            nxt = date(cur.year, 7, 1)
        else:
            e = min(end, date(cur.year, 12, 31))
            nxt = date(cur.year + 1, 1, 1)
        yield cur, e
        cur = nxt


# ---------------------------------------------------------------- 腾讯（主力）
def tencent_daily(code, beg, end):
    """腾讯前复权日线：每行 [date, open, close, high, low, volume(手)]；单次 ≤640 根，按半年分块。"""
    out = []
    for b, e in _year_chunks(beg, end):
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,640,qfq"
               % (code, b.isoformat(), e.isoformat()))
        j = json.loads(_get(url).decode("utf-8"))
        node = (j.get("data") or {}).get(code) or {}
        rows = node.get("qfqday") or node.get("day") or []
        for r in rows:
            out.append({"date": r[0], "open": float(r[1]), "close": float(r[2]),
                        "high": float(r[3]), "low": float(r[4]),
                        "volume": float(r[5]) if len(r) > 5 else 0.0})
        time.sleep(0.4)
    # 去重 + 升序
    d = {x["date"]: x for x in out}
    return [d[k] for k in sorted(d)]


def tencent_m60(code, as_of=None):
    url = "https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=%s,m60,,320" % code
    j = json.loads(_get(url).decode("utf-8"))
    node = (j.get("data") or {}).get(code) or {}
    rows = node.get("m60") or []
    out = []
    for r in rows:
        t = str(r[0])  # 202612291500
        out.append({"date": "%s-%s-%s %s:%s" % (t[0:4], t[4:6], t[6:8], t[8:10], t[10:12]),
                    "open": float(r[1]), "close": float(r[2]), "high": float(r[3]),
                    "low": float(r[4]), "volume": float(r[5]) if len(r) > 5 else 0.0})
    if as_of is not None:
        cutoff = as_of.isoformat()
        out = [x for x in out if x["date"][:10] <= cutoff]
    return out


def tencent_index_days(beg, end):
    """交易日历历史：上证指数 sh000001 日线（要带 qfq 参数才返回数据）。"""
    out = []
    for b, e in _year_chunks(beg, end):
        url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000001,day,%s,%s,640,qfq"
               % (b.isoformat(), e.isoformat()))
        try:
            j = json.loads(_get(url).decode("utf-8"))
            node = (j.get("data") or {}).get("sh000001") or {}
            rows = node.get("day") or node.get("qfqday") or []
            out += [r[0] for r in rows]
        except Exception as ex:      # noqa
            print("  [warn] 指数日历拉取失败 %s~%s: %s" % (b, e, ex), file=sys.stderr)
        time.sleep(0.3)
    return sorted(set(out))


# ---------------------------------------------------------------- 报价（新浪主力 → 腾讯 → 东财）
def quote_sina(code):
    raw = _get("https://hq.sinajs.cn/list=" + code).decode("gbk", errors="replace")
    body = raw.split('="', 1)[1].rsplit('"', 1)[0].split(",")
    return {"name": body[0], "open": float(body[1]), "prev_close": float(body[2]),
            "last": float(body[3]), "high": float(body[4]), "low": float(body[5]),
            "volume": float(body[8]), "amount": float(body[9]),
            "date": body[30], "time": body[31], "source": "sina"}


def quote_tencent(code):
    raw = _get("https://qt.gtimg.cn/q=" + code).decode("gbk", errors="replace")
    b = raw.split('="', 1)[1].rsplit('"', 1)[0].split("~")
    ts = b[30]
    amt = float(b[35].split("/")[2]) if len(b) > 35 and "/" in b[35] else 0.0
    return {"name": b[1], "open": float(b[5]), "prev_close": float(b[4]), "last": float(b[3]),
            "high": float(b[33]), "low": float(b[34]),
            "volume": float(b[6]) * 100, "amount": amt,
            "date": "%s-%s-%s" % (ts[0:4], ts[4:6], ts[6:8]),
            "time": "%s:%s:%s" % (ts[8:10], ts[10:12], ts[12:14]), "source": "tencent"}


def quote_eastmoney(code):
    secid = ("1." if code.startswith("sh") else "0.") + code[2:]
    url = ("https://push2.eastmoney.com/api/qt/stock/get?secid=%s"
           "&fields=f43,f44,f45,f46,f47,f48,f57,f58,f60,f86" % secid)
    d = (json.loads(_get(url).decode("utf-8")) or {}).get("data") or {}
    if not d.get("f43"):
        raise RuntimeError("东财快照无数据")
    ts = d.get("f86")
    dt = datetime.fromtimestamp(ts) if ts else datetime.now()
    return {"name": d.get("f58", ""), "open": d["f46"] / 100, "prev_close": d["f60"] / 100,
            "last": d["f43"] / 100, "high": d["f44"] / 100, "low": d["f45"] / 100,
            "volume": float(d.get("f47") or 0) * 100, "amount": float(d.get("f48") or 0),
            "date": dt.strftime("%Y-%m-%d"), "time": dt.strftime("%H:%M:%S"), "source": "eastmoney"}


def fetch_quote(code):
    errs = []
    for fn in (quote_sina, quote_tencent, quote_eastmoney):
        try:
            q = fn(code)
            if q.get("last"):
                return q
        except Exception as e:      # noqa
            errs.append("%s: %s" % (fn.__name__, e))
    raise RuntimeError("所有报价源都失败: " + " | ".join(errs))


# ---------------------------------------------------------------- baostock（备用，可选）
def _try_baostock():
    try:
        import socket
        socket.setdefaulttimeout(15)  # 防 socket 无超时死等
        import baostock as bs
        return bs
    except Exception:      # noqa
        return None


def baostock_daily(code, beg, end):
    bs = _try_baostock()
    if bs is None:
        return None
    bcode = ("sh." if code.startswith("sh") else "sz." if code.startswith("sz") else "bj.") + code[2:]
    try:
        lg = bs.login()
    except Exception:
        return None
    if lg.error_code != "0":
        return None
    try:
        rs = bs.query_history_k_data_plus(
            bcode, "date,open,high,low,close,volume", start_date=beg.isoformat(),
            end_date=end.isoformat(), frequency="d", adjustflag="2")
        out = []
        is_kc = code.startswith(("sh688", "sh689"))
        while rs.error_code == "0" and rs.next():
            r = rs.get_row_data()
            if not r[4] or not r[1]:
                continue
            v = float(r[5]) if r[5] else 0.0  # baostock volume 原始单位为股
            # 与腾讯 volume 口径对齐（供 precheck.volume_to_shares 使用）：科创板存股，其他板块存手
            out.append({"date": r[0], "open": float(r[1]), "high": float(r[2]),
                        "low": float(r[3]), "close": float(r[4]),
                        "volume": v if is_kc else v / 100.0})
        return out or None
    except Exception:
        return None
    finally:
        try:
            bs.logout()
        except Exception:
            pass


def baostock_m60(code, as_of=None):
    bs = _try_baostock()
    if bs is None:
        return None
    bcode = ("sh." if code.startswith("sh") else "sz." if code.startswith("sz") else "bj.") + code[2:]
    end = as_of or date.today()
    start = end - timedelta(days=45)
    lg = bs.login()
    if lg.error_code != "0":
        return None
    try:
        rs = bs.query_history_k_data_plus(
            bcode, "date,time,open,high,low,close,volume", start_date=start.isoformat(),
            end_date=end.isoformat(), frequency="60", adjustflag="2")
        out = []
        while rs.error_code == "0" and rs.next():
            r = rs.get_row_data()
            t = r[1]  # 20261229103000000
            out.append({"date": "%s-%s-%s %s:%s" % (t[0:4], t[4:6], t[6:8], t[8:10], t[10:12]),
                        "open": float(r[2]), "high": float(r[3]), "low": float(r[4]),
                        "close": float(r[5]), "volume": float(r[6])})
        if as_of is not None:
            cutoff = as_of.isoformat()
            out = [x for x in out if x["date"][:10] <= cutoff]
        return out[-320:] or None
    finally:
        bs.logout()


# ---------------------------------------------------------------- 交易日历
def build_trade_days(as_of, hist_days, future_days=70):
    """历史（指数日线）+ 未来（工作日 - 休市表）。返回 (list, warn_msg)。"""
    holidays = set()
    warn = None
    if HOLIDAYS_FILE.exists():
        hj = json.loads(HOLIDAYS_FILE.read_text(encoding="utf-8"))
        holidays = set(hj.get("holidays") or [])
        years_covered = {h[:4] for h in holidays}
    else:
        years_covered = set()
        warn = "缺 assets/data/cn_holidays.json，未来只按工作日推（节假日会偏）"
    days = list(hist_days)
    cur = as_of + timedelta(days=1)
    end = as_of + timedelta(days=future_days)
    while cur <= end:
        ds = cur.isoformat()
        if cur.weekday() < 5 and ds not in holidays:
            days.append(ds)
        cur += timedelta(days=1)
    missing = {str(y) for y in range(as_of.year, end.year + 1)} - years_covered
    if missing and warn is None:
        warn = "休市表缺 %s 年，该年的节假日未扣（请补 assets/data/cn_holidays.json）" % ",".join(sorted(missing))
    return sorted(set(days)), warn


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="免费接口取数：腾讯前复权日线/60分钟 + 新浪报价 + 交易日历")
    ap.add_argument("--code", required=True, help="标的代码：sh600887 / sz000001 / 600887（自动补前缀）")
    ap.add_argument("--as-of", default=date.today().isoformat(), help="截止日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--out-dir", default=None, help="输出目录（默认 数据/<代码>）")
    ap.add_argument("--years", type=int, default=5, help="日线回溯年数（默认 5）")
    args = ap.parse_args()

    code = normalize_code(args.code)
    as_of = date.fromisoformat(args.as_of)
    out = Path(args.out_dir) if args.out_dir else Path("数据") / code
    out.mkdir(parents=True, exist_ok=True)
    try:
        beg = as_of.replace(year=as_of.year - args.years)
    except ValueError:  # 2 月 29 日往前推遇到非闰年
        beg = as_of.replace(year=as_of.year - args.years, month=2, day=28)

    meta = {"code": code, "as_of": as_of.isoformat(), "fetched_at": datetime.now().isoformat(timespec="seconds")}

    # 1) 日线
    try:
        daily = tencent_daily(code, beg, as_of)
        meta["daily"] = {"source": "tencent fqkline(qfq)", "rows": len(daily)}
    except Exception as e:      # noqa
        print("  [warn] 腾讯日线失败: %s → 试 baostock 备用" % e, file=sys.stderr)
        daily = baostock_daily(code, beg, as_of) or []
        meta["daily"] = {"source": "baostock", "rows": len(daily)}
    daily = [x for x in daily if x["date"] <= as_of.isoformat()]
    if len(daily) < 22:
        print(json.dumps({"error": "日线不足 22 根（%d），不具备计算条件" % len(daily)}, ensure_ascii=False))
        sys.exit(1)

    # 2) 60 分钟
    try:
        m60 = tencent_m60(code, as_of)
        meta["m60"] = {"source": "tencent mkline", "rows": len(m60)}
    except Exception as e:      # noqa
        print("  [warn] 腾讯 60 分钟失败: %s → 试 baostock 备用" % e, file=sys.stderr)
        m60 = baostock_m60(code, as_of) or []
        meta["m60"] = {"source": "baostock", "rows": len(m60)}

    # 3) 报价
    try:
        quote = fetch_quote(code)
        qd = str(quote.get("date") or "")
        if qd and qd > as_of.isoformat():
            raise RuntimeError("报价日期 %s 晚于 as_of %s（历史回填不使用未来行情）" % (qd, as_of.isoformat()))
        meta["quote"] = {"source": quote.get("source")}
    except Exception as e:      # noqa
        print("  [warn] 实时报价全失败: %s → 用日线最后收盘兜底" % e, file=sys.stderr)
        quote = {"name": "", "open": daily[-1]["open"], "prev_close": daily[-2]["close"],
                 "last": daily[-1]["close"], "high": daily[-1]["high"], "low": daily[-1]["low"],
                 "volume": daily[-1].get("volume", 0), "amount": 0,
                 "date": daily[-1]["date"], "time": "15:00:00", "source": "daily_close"}
        meta["quote"] = {"source": "daily_close"}

    # 4) 交易日历（腾讯指数不可用时用标的日线历史真实交易日兜底，避免历史交易日为空导致到期日错算）
    hist = tencent_index_days(date(as_of.year - 2, 1, 1), as_of)
    if len(hist) < 30:
        hist = sorted({x["date"] for x in daily if x["date"] <= as_of.isoformat()})
        td_src = "标的日线真实交易日兜底 + cn_holidays.json"
    else:
        td_src = "tencent index + cn_holidays.json"
    trade_days, warn = build_trade_days(as_of, hist)
    meta["trade_days"] = {"source": td_src, "rows": len(trade_days), "warn": warn}

    # 写盘
    (out / "daily_full.json").write_text(json.dumps(daily, ensure_ascii=False), encoding="utf-8")
    (out / "m60.json").write_text(json.dumps(m60, ensure_ascii=False), encoding="utf-8")
    (out / "quote.json").write_text(json.dumps(quote, ensure_ascii=False), encoding="utf-8")
    (out / "trade_days.json").write_text(json.dumps(trade_days, ensure_ascii=False), encoding="utf-8")
    (out / "fetch_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    print("[fetch] %s %s · 截至 %s" % (quote.get("name", ""), code, as_of.isoformat()))
    print("  daily_full.json  %4d 根  %s → %s  (%s)" % (
        len(daily), daily[0]["date"], daily[-1]["date"], meta["daily"]["source"]))
    print("  m60.json         %4d 根  %s → %s  (%s)" % (
        len(m60), m60[0]["date"] if m60 else "-", m60[-1]["date"] if m60 else "-", meta["m60"]["source"]))
    print("  quote.json       last %s  prev_close %s  %s %s  (%s)" % (
        quote["last"], quote.get("prev_close"), quote.get("date"), quote.get("time"), meta["quote"]["source"]))
    print("  trade_days.json  %4d 天  %s → %s" % (len(trade_days), trade_days[0], trade_days[-1]))
    if warn:
        print("  [warn] " + warn)
    if daily[-1]["date"] != as_of.isoformat():
        print("  [注意] 日线最后一天是 %s，不是 as_of %s（非交易日或数据未更新）" % (daily[-1]["date"], as_of))
    print("  组装 calc 输入：daily 取末 22 根（盘中 23 根 + drop_incomplete）、daily_long 取末 121 根、daily_hist 取近 5 年全部（最多 1250 根，动态选窗用）、m60 取末 60 根")
    print("输出目录：", str(out.resolve()))


if __name__ == "__main__":
    main()