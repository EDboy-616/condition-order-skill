#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对外参数包（单文件 HTML）构建器 —— spec 驱动，换标的只换 spec JSON。

用法:
    python scripts/build_pack.py samples/xxx_pack_spec.json [-o 输出.html]

spec 字段（全部由当日 calc_params / backtest 输出填入，禁止手拍）:
    issue            期号 YYYYMMDD-0N
    code / code_display / name   标的（sh601919 / 601919 / 中远海控）
    action_label     回踩买入 / 突破买入
    support_note     支撑位说明一句
    as_of / last     数据截止日 / 现价
    trigger / order_price / stop / take_profit   四价位
    low20 / atr14    作废线 / ATR14
    review_date / expire_date / expire_note      两日期 + 到期备注
    next_open        下一交易日（开始监控日）
    pos_pct          成仓%（min(20, 1.5×委托价÷每股风险)）
    anchors          区间收益锚点 [[标签, 日期, 锚点收盘], ...] 六档
    tiers_equity     成仓换算权益档位数组
    fee_wan / fee_base_amount    佣金档（万N）与费用计算基准买入额
    price            股价线 [[日期, 收盘], ...]（qfq，建议 120 根）
    replay           净值重放 {csv, rule, pos_fraction, base_equity}
                     csv 为 backtest.py --rules <rule> 产出的同卡明细

自检内置：禁词、占位符残留、价格根数；任一命中即非零退出。
模板与规范：references/product-pack.md；仓位/费用口径见 SKILL.md 5.5。
"""
import argparse
import csv
import json
import os
import sys

FORBIDDEN = ("客户", "投顾", "讲解课", "模拟", "胜率", "期望")

TPL = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>参数包 · 第 %%ISSUE%% 期 · %%NAME%% %%CODE_DISPLAY%%</title>
<style>
:root{--ink:#171a1f;--sub:#5b6470;--line:#e3e6ea;--bg:#fff;--card:#fafbfc;
--red:#d6322f;--green:#0a8a4a;--amber:#b97a12;--chip:#f1f3f6}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif;
color:var(--ink);background:var(--bg);font-size:16px;line-height:1.55;
max-width:760px;margin:0 auto;padding:20px 16px 40px}
.valid-bar{background:var(--ink);color:#fff;border-radius:10px;
padding:10px 16px;font-size:15px;display:flex;justify-content:space-between;
flex-wrap:wrap;gap:6px;margin-bottom:14px}
.valid-bar b{font-size:17px}
.issue{color:var(--sub);font-size:14px;margin-bottom:14px}
.issue b{color:var(--ink)}
h2{font-size:17px;margin:26px 0 10px;padding-left:10px;border-left:4px solid var(--ink)}
.card{border:1px solid var(--line);border-radius:12px;padding:14px 16px;background:var(--card)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px 18px}
.kv{font-size:15px}
.kv .v{font-weight:700;font-size:19px;font-variant-numeric:tabular-nums}
.up{color:var(--red)}.dn{color:var(--green)}
.ladder{width:100%;height:auto;display:block;margin:6px 0}
table{width:100%;border-collapse:collapse;font-size:14.5px}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left;
font-variant-numeric:tabular-nums}
th{background:#eef1f4;font-weight:600}
.note{color:var(--sub);font-size:13.5px;margin-top:8px}
.steps{counter-reset:s;list-style:none}
.steps li{counter-increment:s;padding:7px 0 7px 34px;position:relative;
border-bottom:1px dashed var(--line)}
.steps li:last-child{border-bottom:0}
.steps li::before{content:counter(s);position:absolute;left:0;top:7px;
width:22px;height:22px;border-radius:50%;background:var(--ink);color:#fff;
font-size:13px;display:flex;align-items:center;justify-content:center}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{background:var(--chip);border-radius:999px;padding:5px 13px;font-size:13.5px}
.chip.warn{background:#fdf1e3;color:var(--amber)}
.bars .row{display:grid;grid-template-columns:70px 1fr 62px;align-items:center;
gap:8px;margin:7px 0;font-size:14px;font-variant-numeric:tabular-nums}
.bars .track{background:#eef1f4;border-radius:6px;height:20px;overflow:hidden}
.bars .fill{height:100%;border-radius:6px}
.bars .fill.hl{background:var(--red)}
.bars .fill.n{background:#9aa6b2}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0}
.kpi{background:var(--chip);border-radius:10px;padding:8px 10px;text-align:center}
.kpi .n{font-weight:800;font-size:18px;font-variant-numeric:tabular-nums}
.kpi .t{color:var(--sub);font-size:12px;margin-top:2px}
.range{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px}
.rg{border:1px solid var(--line);border-radius:10px;padding:7px 10px;
display:flex;justify-content:space-between;align-items:baseline;
font-variant-numeric:tabular-nums}
.rg .lb{color:var(--sub);font-size:13px}
.rg .pc{font-weight:700;font-size:15.5px}
#tip{position:absolute;pointer-events:none;background:#1d232b;
color:#fff;border-radius:8px;padding:6px 10px;font-size:12.5px;display:none;
white-space:nowrap;z-index:5;font-variant-numeric:tabular-nums}
.chartbox{position:relative}
.foot{color:var(--sub);font-size:12.5px;margin-top:26px;border-top:1px solid var(--line);
padding-top:12px}
@media print{.valid-bar{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
</style>
</head>
<body>

<div class="valid-bar">
  <span>有效期至 <b>%%EXPIRE%%</b>（按个股波动测算，非固定天数）</span>
  <span>复核日 <b>%%REVIEW%%</b></span>
</div>

<div class="issue">第 <b>%%ISSUE%%</b> 期 ｜ <b>%%NAME%% %%CODE_DISPLAY%%</b> ｜ %%ACTION%%
｜ 数据截至 %%AS_OF%% 收盘 ｜ 示例参数按真实行情计算，未实际下单</div>

<h2>这一期挂什么</h2>
<div class="card">
  <svg class="ladder" viewBox="0 0 700 168" role="img" aria-label="价位阶梯">
    <line x1="70" y1="18" x2="640" y2="18" stroke="#d6322f" stroke-width="2"/>
    <text x="8" y="23" font-size="14" fill="#d6322f" font-weight="700">止盈</text>
    <text x="648" y="23" font-size="15" fill="#d6322f" font-weight="800">%%TP%%</text>
    <line x1="70" y1="76" x2="640" y2="76" stroke="#5b6470" stroke-width="1.5" stroke-dasharray="4 3"/>
    <text x="8" y="81" font-size="14" fill="#5b6470">现价</text>
    <text x="648" y="81" font-size="14" fill="#5b6470">%%LAST%%</text>
    <rect x="70" y="98" width="570" height="22" rx="5" fill="#eef4fb" stroke="#3b6ea5" stroke-width="1.5"/>
    <text x="8" y="113" font-size="14" fill="#3b6ea5" font-weight="700">买入</text>
    <text x="86" y="114" font-size="13.5" fill="#3b6ea5">定价买入：监控 %%TRIGGER%% ＝ 委托 %%ORDER%%</text>
    <line x1="70" y1="134" x2="640" y2="134" stroke="#0a8a4a" stroke-width="2"/>
    <text x="8" y="139" font-size="14" fill="#0a8a4a" font-weight="700">止损</text>
    <text x="648" y="139" font-size="15" fill="#0a8a4a" font-weight="800">%%STOP%%</text>
    <line x1="70" y1="156" x2="640" y2="156" stroke="#b97a12" stroke-width="1.2" stroke-dasharray="2 4"/>
    <text x="8" y="161" font-size="12.5" fill="#b97a12">作废线</text>
    <text x="648" y="161" font-size="12.5" fill="#b97a12">%%LOW20%%</text>
  </svg>
  <div class="grid2">
    <div class="kv">动作<span class="note">%%SUPPORT_NOTE%%</span></div>
    <div class="kv">成仓 <span class="v">%%POS_CHENG%% 成（%%POS%%%）</span><span class="note">股数按权益换算，见下表</span></div>
    <div class="kv">止损幅度 <span class="v dn">%%STOP_PCT%%%</span><span class="note">基准价 %%ORDER%% − %%STOP%%</span></div>
    <div class="kv">止盈幅度 <span class="v up">%%TP_PCT%%%</span><span class="note">基准价 %%ORDER%% → %%TP%%</span></div>
  </div>
</div>

<h2>成交后怎么挂</h2>
<div class="card">
<table>
<tr><th>时点</th><th>App 策略</th><th>填写</th></tr>
<tr><td>现在</td><td>定价买入</td><td>监控价 %%TRIGGER%% ｜ 委托价 %%ORDER%% ｜ 数量按下表 ｜ 截止 %%EXPIRE%%</td></tr>
<tr><td>成交当天</td><td>止盈止损</td><td>基准价 %%ORDER%% ｜ 止损条件 ≤%%STOP_PCT%%% ｜ 止盈条件 ≥%%TP_PCT%%% ｜ 委托价选「即时买一价」</td></tr>
<tr><td>备选</td><td>定价卖出 ×2</td><td>一张 %%STOP%%、一张 %%TP%%（想写绝对价时用）</td></tr>
</table>
<p class="note">触发≠成交：触发只是自动报单，当日未成交收盘作废；只在 9:30–11:30 / 13:00–14:57 监控；触发一次即失效；除权除息自动失效；改交易密码后需重新验证。</p>
</div>

<h2>下多少（按成仓换算）</h2>
<div class="card">
<table>
<tr><th>账户权益</th><th>%%POS_CHENG%% 成仓对应股数</th><th>约多少手</th></tr>
%%TIER_ROWS%%
</table>
<p class="note">股数 = 账户权益 × %%POS%%% ÷ %%ORDER%%，向下取整至 100 股；权益低于约 %%MIN_EQ%% 元不足 1 手，本包不适用。同一标的同一时期只持 1 期。</p>
</div>

<h2>时间表与作废</h2>
<div class="card">
<div class="grid2">
<div class="kv">开始监控 <span class="v">%%NEXT%% 9:30</span></div>
<div class="kv">复核日 <span class="v">%%REVIEW%%</span></div>
<div class="kv">到期日 <span class="v">%%EXPIRE%%</span><span class="note">%%EXPIRE_NOTE%%</span></div>
<div class="kv">成交后最晚离场 <span class="v">%%EXPIRE%% 收盘</span></div>
</div>
<p class="note">整包作废（立即全撤）：收盘跌破 20 日低点 %%LOW20%%；ATR14（%%ATR%%）变动超 30%；除权除息；改交易密码；看到更新期号以新期为准。未成交到期作废。</p>
</div>

<h2>触发之后只有三种结局</h2>
<div class="card">
<table>
<tr><th>结局</th><th>你要做的事</th></tr>
<tr><td>止盈触发（≥%%TP%%）</td><td>无需动作，自动了结</td></tr>
<tr><td>止损触发（≤%%STOP%%）</td><td>无需动作，自动了结</td></tr>
<tr><td>到期未触发</td><td>手动撤单，等下一期</td></tr>
</table>
</div>

<h2>使用路径</h2>
<div class="card">
<ol class="steps">
<li>一次性开通：智能交易功能需风险承受能力 C3 及以上，签风险揭示书与协议（App 内办理）</li>
<li>每期挂买入：15:30 后看新一期，按参数挂定价买入（15:00 后挂单次日生效）</li>
<li>成交当天挂卖出：按「止盈止损」填基准价与两个幅度</li>
<li>到期撤单或换新期：没成交的买入单、没触发的卖出单全部撤</li>
</ol>
</div>

<h2>纪律</h2>
<div class="chips">
<span class="chip warn">没成交不改价追</span><span class="chip warn">成交不漏挂止损</span>
<span class="chip warn">到期不续</span><span class="chip warn">下跌不补仓</span>
<span class="chip warn">不拆单</span><span class="chip">T+1 当天买不能卖</span>
</div>

<h2>手续费差多少（按约 %%FEE_BASE_WAN%% 元买入额、止盈往返）</h2>
<div class="card bars">
%%FEE_ROWS%%
<p class="note">含卖出印花税 0.05% 与过户费 0.001%；佣金不足 5 元按 5 元收。红色为万 1 档。</p>
</div>

<h2>历史数据回看（%%SPAN%%）</h2>
<div class="card">
<div class="kpis">
<div class="kpi"><div class="n">%%NETF%%</div><div class="t">期末净值（起点 100）</div></div>
<div class="kpi"><div class="n">%%MDD%%</div><div class="t">区间最大回落</div></div>
<div class="kpi"><div class="n">%%NT%% 笔</div><div class="t">成交笔数</div></div>
<div class="kpi"><div class="n">%%POS_CHENG%% 成</div><div class="t">每笔仓位（复利）</div></div>
</div>
<div class="chartbox">
<svg id="bt" viewBox="0 0 700 270" width="100%" role="img" aria-label="净值与股价"></svg>
<div id="tip"></div>
</div>
<div class="range">
%%RANGE_ROWS%%
</div>
<p class="note">口径：与本期同规则逐日滚动重放，每笔 %%POS_CHENG%% 成仓复利、扣佣金印花税过户费，第 i 天只用当天及以前的数据；股价为前复权收盘。历史数据不预示未来。</p>
</div>

<p class="foot">示例参数按真实行情计算，未实际下单。不构成投资建议，不承诺收益。数据源：westock 前复权行情（%%AS_OF%% 收盘）。本页可打印、离线打开。</p>

<script>
const P=%%PRICE%%, N=%%NET%%;
const W=700,H=270,L=46,R=54,T=14,B=30;
const days=P.map(p=>p[0]);
const x=i=>L+(W-L-R)*i/(P.length-1);
const pmin=Math.min(...P.map(p=>p[1]))*0.995, pmax=Math.max(...P.map(p=>p[1]))*1.005;
const yP=v=>T+(H-T-B)*(1-(v-pmin)/(pmax-pmin));
const vmin=Math.min(100,...N.map(n=>n.v)), vmax=Math.max(100,...N.map(n=>n.v));
const yN=v=>T+(H-T-B)*(1-(v-vmin)/(vmax-vmin||1));
const dIdx=d=>{for(let i=P.length-1;i>=0;i--){if(P[i][0]<=d)return i;}return 0;};
let s="";
for(const g of [0.25,0.5,0.75]){const y=T+(H-T-B)*g;
 s+='<line x1="'+L+'" y1="'+y+'" x2="'+(W-R)+'" y2="'+y+'" stroke="#e8ebee"/>';}
s+='<polyline fill="none" stroke="#9aa6b2" stroke-width="1.4" points="'
 +P.map((p,i)=>x(i).toFixed(1)+","+yP(p[1]).toFixed(1)).join(" ")+'"/>';
s+='<polyline fill="none" stroke="#d6322f" stroke-width="2" points="'
 +N.map(n=>x(dIdx(n.d)).toFixed(1)+","+yN(n.v).toFixed(1)).join(" ")+'"/>';
const base=yN(100);
s+='<line x1="'+L+'" y1="'+base.toFixed(1)+'" x2="'+(W-R)+'" y2="'+base.toFixed(1)
 +'" stroke="#d6322f" stroke-width="0.8" stroke-dasharray="3 4" opacity="0.6"/>';
s+='<text x="'+(W-R+4)+'" y="'+(yP(pmax)+4)+'" font-size="11" fill="#5b6470">'
 +pmax.toFixed(1)+'</text><text x="'+(W-R+4)+'" y="'+(H-B+4)+'" font-size="11" fill="#5b6470">'
 +pmin.toFixed(1)+'</text><text x="'+(W-R+4)+'" y="'+(base+4)+'" font-size="11" fill="#d6322f">100</text>';
for(const di of [0,Math.floor(P.length/3),Math.floor(2*P.length/3),P.length-1]){
 s+='<text x="'+x(di)+'" y="'+(H-10)+'" font-size="11" fill="#5b6470" text-anchor="middle">'
 +P[di][0].slice(2)+"</text>";}
const cross='<line id="cx" x1="0" y1="'+T+'" x2="0" y2="'+(H-B)
 +'" stroke="#171a1f" stroke-width="0.8" opacity="0" />';
s+=cross;
document.getElementById("bt").innerHTML=s;
const svg=document.getElementById("bt"), tip=document.getElementById("tip"),
 cx=document.getElementById("cx");
function pt(evt){const r=svg.getBoundingClientRect();
 const cxp=(evt.touches?evt.touches[0].clientX:evt.clientX);
 return (cxp-r.left)*(W/r.width);}
function move(evt){const mx=pt(evt);
 const i=Math.max(0,Math.min(P.length-1,Math.round((mx-L)/(W-L-R)*(P.length-1))));
 cx.setAttribute("x1",x(i));cx.setAttribute("x2",x(i));cx.setAttribute("opacity","0.5");
 let nv="";
 for(const n of N){if(n.d===P[i][0])nv=n.v.toFixed(2);}
 tip.style.display="block";
 tip.innerHTML=P[i][0]+" 股价 "+P[i][1].toFixed(2)+(nv?" ｜ 净值 "+nv:"");
 const box=svg.parentNode.getBoundingClientRect();
 tip.style.left=Math.min(x(i)/W*box.width+8,box.width-150)+"px";
 tip.style.top="6px";}
svg.addEventListener("mousemove",move);
svg.addEventListener("touchmove",function(e){move(e);e.preventDefault();},{passive:false});
svg.addEventListener("mouseleave",function(){tip.style.display="none";
 cx.setAttribute("opacity","0");});
</script>
</body>
</html>
"""


def fail(msg):
    print(json.dumps({"error": msg}, ensure_ascii=False))
    sys.exit(1)


def r2(x):
    return round(float(x) + 1e-9, 2)


def replay_net(spec):
    """与 backtest.non_overlap() 同构的净值重放：信号日序 + fill/exit 索引挡坑。"""
    rp = spec["replay"]
    path = rp["csv"]
    if not os.path.exists(path):
        fail("同卡明细不存在: %s（先跑 backtest.py --rules %s）" % (path, rp["rule"]))
    rows = []
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["rule"] == rp["rule"] and r["fill_date"]:
                rows.append(r)
    if not rows:
        fail("明细中无 %s 成交记录: %s" % (rp["rule"], path))
    rows.sort(key=lambda r: r["signal_date"])
    dates = [p[0] for p in spec["price"]]
    idx = {d: i for i, d in enumerate(dates)}
    missing = [r["fill_date"] for r in rows if r["fill_date"] not in idx] + \
              [r["exit_date"] for r in rows if r["exit_date"] not in idx]
    if missing:
        fail("价格线日期覆盖不了成交/出场日: %s…（补 price 数据）" % missing[0])
    eq = float(rp["base_equity"])
    frac = float(rp["pos_fraction"])
    pts, block_until = [], -1
    for r in rows:
        fi, ei = idx[r["fill_date"]], idx[r["exit_date"]]
        if fi <= block_until:
            continue
        block_until = ei
        notional = float(r["order_price"]) * int(r["shares"])
        eq *= 1 + frac * (float(r["pnl"]) / notional)
        pts.append({"d": r["exit_date"], "v": round(eq / (float(rp["base_equity"]) / 100), 2)})
    return pts, len(rows), rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    with open(a.spec, "r", encoding="utf-8") as f:
        s = json.load(f)

    order = float(s["order_price"])
    stop = float(s["stop"])
    tp = float(s["take_profit"])
    pos = float(s["pos_pct"])
    stop_pct = (order - stop) / order * 100
    tp_pct = (tp - order) / order * 100

    pts, n_trades, rows = replay_net(s)
    if not pts:
        fail("重放后无净值点，检查明细 rule 与日期覆盖")
    net_final = pts[-1]["v"]
    peak, mdd = -1, 0.0
    for p in pts:
        peak = max(peak, p["v"])
        mdd = max(mdd, (peak - p["v"]) / peak * 100)

    # 成仓分档
    tier_html = "\n".join(
        "<tr><td>{:,} 元</td><td>{:,} 股</td><td>{} 手</td></tr>".format(
            int(eq), int(eq * pos / 100 / order) // 100 * 100,
            int(eq * pos / 100 / order) // 100 * 100 // 100)
        for eq in s["tiers_equity"])
    min_eq = r2(order * 100 / (pos / 100) / 100) * 100

    # 费用四档：股数按基准买入额取整百
    fee_shares = int(s["fee_base_amount"] / order) // 100 * 100
    fee_base_wan = fee_shares * order  # 实际整百股买入额，展示为万元口径
    buy_amt, sell_amt = fee_shares * order, fee_shares * tp
    stamp = sell_amt * 0.0005
    transfer = (buy_amt + sell_amt) * 0.00001
    fee_rows = []
    for wan in s["fee_wan"]:
        c = round(buy_amt * wan / 10000, 2) + round(sell_amt * wan / 10000, 2)
        fee_rows.append({"wan": wan, "total": round(c + round(stamp, 2) + round(transfer, 2), 2)})
    fee_max = max(f["total"] for f in fee_rows)
    fee_html = "\n".join(
        '<div class="row"><span>万 %d</span><div class="track">'
        '<div class="fill %s" style="width:%.0f%%"></div></div>'
        '<span>%s 元</span></div>'
        % (f["wan"], "hl" if f["wan"] == 1 else "n", f["total"] / fee_max * 100,
           "{:.2f}".format(f["total"]))
        for f in fee_rows)

    # 区间六档
    last = float(s["last"])
    range_html = "\n".join(
        '<div class="rg"><span class="lb">%s（%s 起）</span>'
        '<span class="pc %s">%+.1f%%</span></div>'
        % (lb, dt[2:], "up" if (last / c - 1) * 100 >= 0 else "dn",
           (last / c - 1) * 100)
        for lb, dt, c in s["anchors"])

    html = (TPL
            .replace("%%ISSUE%%", s["issue"])
            .replace("%%NAME%%", s["name"])
            .replace("%%CODE_DISPLAY%%", s["code_display"])
            .replace("%%ACTION%%", s["action_label"])
            .replace("%%AS_OF%%", s["as_of"])
            .replace("%%SUPPORT_NOTE%%", s["support_note"])
            .replace("%%TRIGGER%%", "%.2f" % float(s["trigger"]))
            .replace("%%ORDER%%", "%.2f" % order)
            .replace("%%STOP%%", "%.2f" % stop)
            .replace("%%TP%%", "%.2f" % tp)
            .replace("%%LAST%%", "%.2f" % last)
            .replace("%%LOW20%%", "%.2f" % float(s["low20"]))
            .replace("%%ATR%%", "%.2f" % float(s["atr14"]))
            .replace("%%REVIEW%%", s["review_date"])
            .replace("%%EXPIRE%%", s["expire_date"])
            .replace("%%EXPIRE_NOTE%%", s.get("expire_note", ""))
            .replace("%%NEXT%%", s["next_open"])
            .replace("%%POS%%", ("%.1f" % pos).rstrip("0").rstrip("."))
            .replace("%%POS_CHENG%%", ("%.1f" % (pos / 10)).rstrip("0").rstrip("."))
            .replace("%%STOP_PCT%%", "%.2f" % stop_pct)
            .replace("%%TP_PCT%%", "%.2f" % tp_pct)
            .replace("%%MIN_EQ%%", "{:,.0f}".format(min_eq))
            .replace("%%FEE_BASE_WAN%%", "%.1f 万" % (fee_base_wan / 10000))
            .replace("%%TIER_ROWS%%", tier_html)
            .replace("%%FEE_ROWS%%", fee_html)
            .replace("%%RANGE_ROWS%%", range_html)
            .replace("%%SPAN%%", pts[0]["d"] + " ~ " + pts[-1]["d"])
            .replace("%%NETF%%", "{:.1f}".format(net_final))
            .replace("%%MDD%%", "{:.1f}%".format(mdd))
            .replace("%%NT%%", str(len(pts)))
            .replace("%%PRICE%%", json.dumps(s["price"]))
            .replace("%%NET%%", json.dumps(pts)))

    # 自检：禁词 / 占位符残留 / 价格根数
    bad = [w for w in FORBIDDEN if w in html]
    if bad:
        fail("禁词命中: %s" % bad)
    import re
    ph = re.findall(r"%%\w+%%", html)
    if ph:
        fail("占位符残留: %s" % ph)
    if len(s["price"]) < 60:
        fail("价格线不足 60 根（%d），图上不成形" % len(s["price"]))

    out = a.out or os.path.join("参数包", "%s_%s_%s_参数包.html" % (
        s["as_of"], s["name"], s["code_display"]))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("净值点 %d | 期末净值 %.2f | 最大回落 %.1f%%" % (n_trades, net_final, mdd))
    print("止损 %.2f%% | 止盈 %.2f%% | 最低 1 手权益约 %.0f 元" % (stop_pct, tp_pct, min_eq))
    print("written:", out)


if __name__ == "__main__":
    main()
