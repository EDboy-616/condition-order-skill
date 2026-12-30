# 参数包数据接口与计算链路（v2.2.0 实装 · v2.1.6 定稿口径）

本文件回答三件事：**数据从哪来（接口）→ 每个数字怎么算（原理）→ 参数包长什么样（样式要点）**。目标是换一台机器、换一个人，照此跑一遍，得到与 `samples/2026-12-21_金山办公_688111_参数包.html` 同样的参数包。该文件 2026-12-21 起即**参数包母版卡**（v2.2.0 实装转正），上一代 600030 母版卡（v2.1 大字版、920 宽）退为历史存档。

> 一句话：**接口固定、口径固定、样式固定**。三样都按本文件，输出就能对齐。

## 一、链路总览

```
取数（日线 / 60 分钟 / 实时报价 / 交易日历）→ raw JSON
  → precheck 准入体检（ST / 北交所 / 停牌 / 流动性；reject 直接不做，见 references/precheck.md）
  → 组装 calc_params 输入 ×2（pullback / breakout；2026-12-30 起稳健/激进合并）→ 选唯一可执行方案
  → 同卡回测 scripts/backtest.py --rules <rule> → 回测报告/…_同卡_明细.csv
  → 生成参数包 HTML（复制母版卡 → 替换数字 / SVG / JS 数组）
  → 自检（禁词、旧数字残留、三数组等长、JS 语法）→ 交付
```

## 二、数据接口（2026-12-29 实测分级：主力 → 备用 → 不用）

**先用脚本取数（主力源，纯标准库 urllib，零依赖）**：

```bash
python scripts/fetch_data.py --code sh600887 --as-of 2026-12-29 --out-dir 数据/600887
# → daily_full.json / m60.json / quote.json / trade_days.json / fetch_meta.json
```

### 1. 主力（默认走这组：免费、免注册、零依赖）

| 数据 | 接口 | 实测（2026-12-29） | 备注 |
|---|---|---|---|
| 前复权日线 | `GET https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600887,day,2022-01-01,2026-12-29,640,qfq` | ✅ 1209 根（2022-01 ~ 2026-12） | 返回 `data.<code>.qfqday[]`，每行 `[date, open, close, high, low, volume]`（注意是 开、收、高、低）；**单次最多 640 根**，5 年按半年/年分块拉；`code` 带 sh/sz 前缀；**volume 单位：科创板（sh688/689）是「股」，其他板块是「手」**（2026-12-29 实测）；web 子域 501 时脚本自动回退 `ifzq.gtimg.cn` |
| 60 分钟线 | `GET https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=sh600887,m60,,320` | ✅ 320 根（≈80 交易日） | 每行 `[yyyymmddHHMM, open, close, high, low, volume]`；**单次最多 320 根**；**无复权参数**（近 15 交易日遇除权除息，改用 baostock / eltdx 的 qfq 60 分钟） |
| 实时报价 | `GET https://hq.sinajs.cn/list=sh600887` | ✅ 现价 34.10 / 昨收 34.03 | **GBK**，必须带 `Referer: https://finance.sina.com.cn` + 浏览器 UA；逗号分隔下标：0 名称、1 今开、2 昨收、3 现价、4 高、5 低、8 成交量(股)、9 成交额、30 日期、31 时间 |
| 交易日历 | 腾讯指数 `GET …/fqkline/get?param=sh000001,day,2024-01-01,2026-12-29,640,qfq` + `assets/data/cn_holidays.json` | ✅ 指数日线 + 休市表 | 指数必须带 `qfq` 参数才回 `day[]`；未来 = 工作日 − 休市表（表里含 2026 / 2027 年休市日，**每年 12 月补下一年**） |

**主力的两个回退**（`fetch_data.py` 已内置）：

- 报价：新浪失败 → 腾讯 `https://qt.gtimg.cn/q=sh600887`（GBK，`~` 分隔：1 名称、3 现价、4 昨收、5 今开、6 成交量(手)、30 时间、33 高、34 低）→ 东财快照 `https://push2.eastmoney.com/api/qt/stock/get?secid=1.600887&fields=f43,f44,f45,f46,f47,f48,f57,f58,f60,f86`（f43 现价、f60 昨收，价格是 ×100 整数，要 ÷100）。
- 日线 / 60 分钟：腾讯失败时若本机装了 baostock，自动改用 baostock（见下）。

### 2. 备用（可选，装了才用 / 手动切换）

| 源 | 安装 | 实测 | 能补什么 · 注意 |
|---|---|---|---|
| **baostock** | `pip install baostock`（会带 pandas/numpy） | ✅ 0.5s：前复权日线、60 分钟、交易日历（含未来到 2027 年底） | `bs.login()` 匿名登录；`query_history_k_data_plus(..., adjustflag="2")` 前复权；`query_trade_dates()` 含未来；**腾讯失败时 `fetch_data.py` 自动兜底** |
| **eltdx**（通达信协议，GitHub 877★，2026-12-25 还在更新） | `pip install eltdx` | ✅ 日线 qfq / 60 分钟 qfq / 快照：`c = eltdx.Client(); c.bars.get("600887", period="day", count=..., adjust="qfq")` | 通达信协议（本机可以连，和 mootdx 不一样）；60 分钟支持 qfq，可补腾讯分钟线不复权的短板；**未接入 fetch_data.py** |
| **akshare**（24k★） | `pip install akshare` | ✅ 只能走它的腾讯/新浪函数：`stock_zh_a_hist_tx`、`stock_zh_a_hist_sina(adjust="qfq")`、`stock_zh_a_hist_min_sina(period="60", adjust="qfq")`、`calendar_trade_date_hist_sina()`（到 2027-12-31） | ❌ `stock_zh_a_hist_em` 等东财函数 → `Push2RateLimitError`；1.20.46 起大批函数改名（`stock_zh_a_hist`→`stock_zh_a_hist_em`、`stock_zh_a_daily`→`stock_zh_a_hist_sina` 等），旧教程的例子会直接报错 |
| **easyquotation**（5.5k★） | `pip install easyquotation` | ✅ 新浪实时报价 0.11s（`use("sina").stocks("sh600887")`） | 只做实时报价，和主力的新浪报价是同一条路，没必要为此多加依赖 |

### 3. 实测不通 / 不采用（2026-12-29 本机）

| 源 | 表现 | 结论 |
|---|---|---|
| 东财 K 线 `push2his.eastmoney.com`（含 `82.` 镜像、http） | 连接被重置（curl 000/56）；akshare `stock_zh_a_hist_em` → `Push2RateLimitError`（提示 IP 被临时限流） | **不作主源**；只有 `push2.eastmoney.com` 快照还能用（当报价备用） |
| 网易财经 `quotes.money.163.com/service/chddata.html` | 502 | 不用 |
| 雪球 `stock.xueqiu.com/v5/stock/chart/kline.json` | 400（要 cookie） | 不用 |
| 同花顺 `d.10jqka.com.cn` / 百度股市通 `finance.pae.baidu.com` | 403 | 不用 |
| mootdx（2.5k★，通达信） | 装好后连 6 个常见 TDX 服务器（7709）全是空回包；公开信息称其 K 线 2026-09 起返回空 | 不用 |
| efinance（4.2k★） | `get_quote_history` → 连 `push2his.eastmoney.com` 失败 | 不用（东财系） |
| tushare | 要 token + 积分 | 不算“拿来就能用”，不用 |
| stock-sdk（JS）/ CNEquity（本地数据湖） | 不适用本 skill 的 Python 脚本 / 太重 | 不用 |

**口径纪律**：同一次计算里 `daily / daily_long / m60 / 回测 / 股价线` 必须同一数据源、同一前复权口径。不同源的前复权结果会有小差（新浪 qfq 与腾讯 qfq 老日期差约 0.8%），别混用。

## 三、组装 calc_params 输入（688111 实例）

- 盘中（15:00 前，如 12-21 10:42）：`daily` 取近 **23** 根（含当日未收盘 K）+ `drop_incomplete: true`；`m60` 去掉最后一根未收盘（`m60[:-1]`）；`daily_long` 近 121 根（结构位 / 回退用）；**`daily_hist` 取 `daily_full` 末 1250 根（约 5 年；`dynamic_hist_window()` 自动选窗 250/500/750/1000/1250，加长一档变化 ≤15% 即停，止损宽度 / 止盈目标 / 有效期共用）**；`quote.last`＝10:42 现价 216.45、`prev_close`；`trade_days` 取 ±45 天窗口；`equity: 500000`、`risk_pct: 1.5`、`max_pos_pct: 30`、`risk_mode: fixed`（2026-12-30 第 4 层复核定稿，单笔风险硬上限 1.5%）。下例数字为 2026-12-21 旧止损口径的示例（现行动态参数见 references/dynamic-params.md）。
- 2 套：`mode ∈ {pullback, breakout}`（2026-12-30 第 2 层起合并稳健/激进）→ 选唯一可执行方案。下面 4 套 / `pullback_std` 的数字为 2026-12-21 旧口径存档（旧止损、旧 3R 止盈），现行口径见 `references/dynamic-params.md`。
  触发 208.83 / 委托 208.83 / 止损 201.45（3.53%）/ 止盈 230.97（10.60%）/ 2 成仓 / 有效期 7 个交易日（至 12-29）/ 复核 12-25 / 20 日低点 206.60 / ATR14 6.76。
- 有效期 `hold_days` 来自 `dynamic_hold()`（第 3 层，2026-12-30，dyn-3）：该股最多 5 年动态回看窗里「走到 m50 目标」所需交易日的中位数 + 3 日等待缓冲，clamp [10, 60]；样本 <30 退回旧 `auto_hold_days()`。

## 四、同卡回测 → 参数包里的每个数字

> ⚠️ 2026-12-29：`backtest.py` 已改「一期一卡」单账户串行（详见 `references/backtest-method.md`）。本节的 09 / 08 示例数字（117 笔、净值 126.5、回撤 12.2% 等）来自旧的逐日重叠口径，**只作字段与页面版式对照，口径已作废**；新卡须按新口径重新回测后再填。

**回测输入**：`code/name` + `equity: 500000` + `risk_pct: 1.5` + `max_pos_pct: 30` + `risk_mode: fixed` + `daily`（全量前复权日线，**截至最近已收盘日 2026-12-18，不含当日盘中未收盘 K**）+ `m60_proxy: true`。
**执行**：`python scripts/backtest.py bt_input_xxx.json --rules pullback`（旧口径规则名 `pullback_std` 已停用） → `回测报告/YYYY-MM-DD_名称_代码_同卡_明细.csv`，列：
`rule, signal_date, fill_date, fill_px, exit_date, exit_px, order_price, shares, hold_days, pos_pct, outcome, fees, pnl, R`

| 面板 | 数字（688111） | 口径 |
|---|---|---|
| 09 净值 | 126.5（+26.5%） | 「一期一卡」串行明细（每期最多一笔，按明细顺序）：从 100 起，每期 `eq *= 1 + pos_pct/100 × pnl ÷ (order_price × shares)`（成仓% 复利，pnl 已扣费）；按 `exit_date` 对齐到交易日序列（1202 点，2022-01-04~2026-12-18），空位前值填充；`+26.5% = net_final − 100`（⚠️ 此数为旧口径示例） |
| 09 胜率 | 19.7%（23 / 117） | `outcome == 止盈` 笔数 ÷ 成交笔数 |
| 09 最大回撤 | 12.2% | 净值序列 `max((peak − v) ÷ peak)` |
| 09 成交笔数 | 117 | 同卡「一期一卡」成交期数（⚠️ 为旧口径示例） |
| 09 区间收益（净值） | −0.02 / −0.09 / +0.63 / −5.99 / −5.36 / −2.84 % | 锚点 = `as_of`（2026-12-18）− {30, 91, 182, 365, 730, 1095} 自然日 → 取 ≤ 锚点的最后一个交易日净值 `nv` → `(net_final ÷ nv − 1) × 100`；标签 近1月 / 近3月 / 近6月 / 近1年 / 近2年 / 近3年 |
| 08 手续费对比 | 万1–万5 全期 7,371.52 / 9,409.35 / 11,449.04 / 15,528.41 元 | 对成交期按 `fill_px / shares / exit_px` 重算往返：`max(买入额×r/1e4, 5) + max(卖出额×r/1e4, 5) + 卖出额×0.0005 + (买入额+卖出额)×0.00001`，r ∈ {1,2,3,5}；按建仓日分年（全部 / 2022…2026）同口径重算；买入额合计 1,014.5 万元；注脚差 = 万5 − 万1 = 8,156.89 元 |
| 回测图坐标 | 左轴净值 95–140（刻度 100–140），右轴股价 140–540（刻度 200–500） | `yNet(v)=282−(v−95)/45×256`；`yPrice(v)=282−(v−140)/400×256`（SVG 高 342，绘图区 y 26–282）；x 54→770 按 DATES 索引线性映射 |
| 价位阶梯 | 止盈 230.97 / 触发·限价 208.83 / 止损 201.45 / 收盘 208.60 | viewBox 380×342；X0 80、X1 378、Y0 22、Y1 330；显示区间 LO 194.5–HI 236.5；`y(v)=22+(236.5−v)/42×308`；左栏两行标签（名称 14.5 + 数值 20.5 右对齐）；28 根随机示意 K 线（趋势段 + 震荡 + 偶发跳空 + 影线，随机种子生成后仿射校准到 201.60–230.80，不越止损 201.45 / 止盈 230.97）；出卡收盘价＝股价线末点（12-18 收盘 208.60）灰色虚线 `#9aa1ab` 1.2px `4 4` opacity .8 + 右下小字「12-18 收盘 208.60」 |
| 顶部 4 小块 | 监控价（触发）208.83 金 / 委托价（定价买入）208.83 墨 / 仓位 2 成仓 绿 / 有效期 7 个交易日 · 至 12-29 作废 红 | 有效期数值 = `hold_days`，作废日 = `expire_date` |

- 费用明细合计 7,371.45（CSV `fees` 求和）与按万1 重算 7,371.52 差 7 分，属脚本逐笔取整；页面显示以重算值为准。权益曲线另存 `…_同卡_权益曲线.csv`。
- 所有数字由脚本 / 回测 CSV 直接产出，**不手敲、不重算**；生成器只做「读 CSV / JSON → 填模板」。

## 五、参数包样式要点（v2.1.6 定稿，母版卡 `samples/2026-12-21_金山办公_688111_参数包.html`）

> 分享给别人时把母版卡连同本文件一起给：**新卡 = 复制母版卡 → 换当日数据 → 按下表逐项对号**。禁止另起炉灶改版式。

1. **版面**：`.sheet{max-width:1600px;margin:0 auto}`；`body{padding:34px 28px 56px;font-size:15.5px}`；`.grid{grid-template-columns:minmax(380px,32%) 1fr;gap:22px;align-items:start}`；面板编号 01–09（01 价位阶梯 / 02 成交后这样挂 / 03 下多少（按成仓）/ 04 时间表与作废条件 / 05 使用路径 / 06 触发之后：三种结局 / 07 纪律 / 08 手续费对比 / 09 策略历史回测（近 5 年））。
2. **头部**：kicker 期号 → h1 名称 + 代码 → 副标「回踩买入 ｜ 数据截至 … 盘中（结构按 MM-DD 收盘）」→ 右侧墨色胶囊「今日 15:00 前设置 · 当日生效」；其下一行 `.facts` 4 个小块（配色：金 `#7a5c2e / #fbf4ea / #ecd9b8`、墨 `#171a21 / #f1eee6 / #dcd5c6`、绿 `#1e7d54 / #e9f4ee / #c9e2d4`、红 `#c0392b / #fbeae6 / #f0cdc6`，`--fk/--fv/--fb/--fl`）；4 列等宽 `repeat(4,minmax(0,1fr))` + `grid-auto-rows:1fr` 等高，卡片内标签（.k，13px，占满一行）在上、数值（.v，DIN 28px）在下，有效期脚注（.x，13px）跟在数值后，放不下时随 flex-wrap 折到下一行（绝不溢出）；≤1180px 字号降一档（13 / 23），≤900px 两列，≤350px 一列。
3. **01 价位阶梯 v4**（见第四节）；**03 下多少** 只留 h2 + 成仓表（删公式与脚注）；**05 使用路径** 4 步各一行（开通 / 挂定价买入 / 挂止盈止损 / 撤单换新期），下面不再加小字（2026-12-29 删去「不用盯盘，每天 15:30 后看一眼有没有新一期。」）。
4. **08 手续费对比**：标题纯「手续费对比」+ 右上分段按钮 `.feepick`（全部 / 2022…2026，按建仓日）；`.feerow` 4 行（万1–万5，红条突出万1；条形同尺度，满格 = 全期万5）+ 注脚「万 5 比 万 1 多花 8,156.89 元」；切换时条形 0→目标（760ms，逐行错开 80ms）+ 数字 rAF 滚动；进入视口阈值 .3 重播。
5. **09 历史回测**：标题「策略历史回测（近 5 年）」（标题下不放副标，2026-12-29 删去「同卡规则 · 已扣费用 · 历史回测不代表未来」）、KPI 四格（净值 / 胜率 / 最大回撤 / 成交笔数）、双轴图（灰线股价 + 净值线 + 面积）、图例「策略净值 / 金山办公收盘价」（策略净值色块红/绿分色 + 小字「跌破 100 显示绿色」）、悬停只留竖向虚线参考线（`stroke-dasharray 3 3`，`#c9bda0`，无实线十字）、「区间收益（净值）」六格。
   - **净值线拆色（v2.1.5）**：按 100 把步进净值线拆段——**≥100 红 `#c0392b`（`.bt-net-up`）/ <100 绿 `#1e7d54`（`.bt-net-dn`）**；垂直穿越 100 的位置按 `xm = xa + (xb−xa)·(100−va)/(vb−va)` 精确切在 `yNet(100)`（=253.556）；每段内水平/垂直小段按中点值判色（恰 =100 归红）。**线下面积（2026-12-29 批注）同样按 100 拆段：每段从曲线铺到图底（y=282），红段铺红渐变 `#pg`（`#c0392b` .14→0）、绿段铺绿渐变 `#pgg`（`#1e7d54` .16→0）——线是什么颜色，线下就是什么颜色的阴影；不再用「整块红面积 + 水下 `.bt-area.bt-sub` 浅绿块」的旧画法。** 拆段后每段行内写 `--dly = 0.45 + s0/L×2.9`、`--dur = max(0.05, 段长/L×2.9)`（`L` = 各段长度和，按 0.1px 取整后的 d 坐标算），描线仍像一整条线从左到右连续画出；绿段呼吸换绿光 `netBreathDn`（2.4↔2.7 + `rgba(30,125,84,.28)`）；`rv_js` 改用 `querySelectorAll('.bt-net')` 逐段量 `--len`；悬停时净值 <100 圆点 `fill #1e7d54`、气泡里「净值 x.x」加 `.g` 变绿（`#9fd8bb`）。688111 样本里只有 2022-06 ~ 2022-09 一小段水下（最低 97.74），绿段长 76.2px / 全长 1767.7px。
   - **注**：KPI 第二格「胜率」是用户 2026-12-21 点名加的，属对外口径例外；默认发卡仍按 `product-pack.md` 合规红线审核。
6. **滚动 / 入场动效**（全部挂 `.rvjs` 类下才生效；`prefers-reduced-motion: reduce` 或无 IntersectionObserver 时自动退回静态；`@media print` 强制展开）：
   - 通用 reveal：`.hero,.facts,.panel,.foot` 加 `.rv`（淡入 + translateY 16px）；`.facts/.path/.after/.rule/.chips/.kill/table.sizes tbody` 加 `.stag`（子项逐个错开 60ms）；进入视口 ≥ `min(0.35, 半屏/高度)` 触发，滑出复位、再滚回重播。
   - 阶梯（v2.1.6 顺序）：`.zn` 底色 scaleX（delay .04s）；**三条价位横线 `.lv`（止盈 / 触发·限价 / 止损）+ 圆点 `.lvm` + 标签 `.lvt` 同一时刻左扫/淡入**（`--ld = 0.10s`，.62s 扫完）；**然后 K 线从前往后一根一根长出**（`--d = 0.74 + k×0.060 s`，k = 0…27，每根 = 影线 line 淡入 .3s + 实体 rect scaleY .42s；最后一根 2.36s 起、2.78s 收）；**收盘灰虚线 `.lvcl` 最后**（`--ld = 2.82s`）、右下小字 `.lvclt` 2.88s（整套约 3.3s）。
   - 回测：灰线先描（1.2s，delay .05s）、净值线慢半拍（整条 2.9s，delay .45s；拆色后 3 段按弧长分摊 delay/时长，总时长仍 3.35s 描完）；净值线**浅呼吸** `stroke-width 2.4↔2.7 + drop-shadow 0 0 2px rgba(192,57,43,.26)`，2.8s 一周期（绿段用 `netBreathDn`，柔光换 `rgba(30,125,84,.28)`）；面积（按段红/绿各一块，同色渐变铺到图底）delay 3.25s、终点/标签 delay 3.75s；终点红圆 `scale 1↔1.15`（delay 3.25s，与线同相）。
7. **自检清单**（任一命中不得交付）：禁词（客户 / 投顾 / 讲解课 / 模拟 / 期望；「胜率」按第 5 条例外）零命中；旧卡数字零残留；`<script>` 全部 `new Function` 语法通过、位于 `</body>` 前；`DATES / NET / PRICE` 三数组等长且 `yNet(NET 末值)`、`yPrice(PRICE 末值)` 与静态 SVG 末点 y 一致；CSS `font-size ≤12.5px` 只剩 2 处（`.tbl thead th` 12px、装饰箭头 11px），SVG 无 `<13px` 字号。
8. **页脚合规**（2026-12-29）：`.foot` 只留一句「示例参数按真实行情计算，未实际下单。入市投资有风险，入市需谨慎；本内容不构成投资建议，不承诺收益，历史回测不代表未来。」——合规要求必须带「入市投资有风险，入市需谨慎」。