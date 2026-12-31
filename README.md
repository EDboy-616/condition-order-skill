<h1 align="center">
  <img src="docs/assets/condition-order-cover.svg" width="100%" alt="条件单 · A 股个股与 ETF 参数计算与券商 App 字段映射" />
</h1>

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a>　·　<a href="#三种场景"><strong>三种场景</strong></a>　·　<a href="#一次交付长什么样"><strong>交付样例</strong></a>　·　<a href="#默认条件与成本口径"><strong>成本口径</strong></a>　·　<a href="#参数包与历史回测"><strong>参数包与回测</strong></a>　·　<a href="#对外展示"><strong>对外展示</strong></a>　·　<a href="#跨-agent-安装"><strong>跨 Agent</strong></a>　·　<a href="#技术文档"><strong>技术文档</strong></a>
</p>

**条件单**把一只 A 股的价格结构算出可直接填进券商 App 的条件单参数，并生成两样东西：顾问用的**一页纸底稿**，和对客交付的**参数包**（单文件 HTML，含成仓口径、手续费对比、交互式回测图）。用户说「对外展示的条件单 HTML」时另出 **对外展示长页**（29 屏：原理→设计取舍→回测→佣金费率→手机操作）；还可以出 **16:9 演示版**（42 页一页一屏 HTML，点击 / 键盘 / 滚轮翻页），并把它 **1:1 导出成 PPT**（在线 Slides + 本地 .pptx，带动画）。价位、仓位、有效期、手续费都由 `calc_params.py` 确定性计算，有效期由脚本按个股波动自动测算。**只算参数，不下单；不连接券商，不发送任何委托。**

<p align="center">
  <code>Agent Skills 标准格式</code>　<code>Python 3.8+ 标准库</code>　<code>佣金万 1 · 最低 5 元</code>　<code>前复权 qfq</code>　<code>参数包 HTML</code>　<code>对外展示 29 屏</code>　<code>16:9 演示版 42 页</code>　<code>可导出 PPT</code>
</p>

## 版本与存档点（Git 标签）

- **`dyn-6`（当前版，2026-12-31，workdev 本地）**：`PARAMS_VERSION="dyn-6"`（同源路径自洽定价：止损取 H 天历史平均不利回撤 ATR 倍数、止盈取目标止盈兑现率 35% 下精确路径重演最大止盈空间，均以委托价为基准、历史各自当时 ATR 换算；有效期 5～15 天首个赔率≥1.2 的最短 H；回踩纯日线支撑且站上 MA20；委托距离上限随 ATR 在 3%～6% 动态；风险硬上限 1.5%/30% 固定 1.5% 预算；观察复核 1 日）。
- **`dyn-5`（上一代存档）**：`PARAMS_VERSION="dyn-5"`（第 1 层止损 `q60(MAE20/ATR14)` 与止盈分位 `tp_q=55`、第 4 层固定单笔风险 1.5% + 单票上限 30% 均不动；第 2 层止盈视野 `tp_horizon` 60→**55**；第 3 层有效期改为 **3B 波段到达天数口径**（20 日视野摸到 `2.0×ATR` 的天数，未摸到记 20 天）取 `40` 分位 + `1` 日等待，clamp **[5, 15]**；回踩用纯日线支撑并保留站上 MA20 资格，观察复核间隔 `observe_step` 5→**2**；先验表用设计票 2018–2020 早段重估消除全局前视，选窗与四层分位解耦）。
- **`dyn-4`（上一开发版存档）**：`PARAMS_VERSION="dyn-4"`（止盈 `q55(MFE60)`、有效期到达目标 30 分位天数 + 2 日等待 clamp 10–60，回踩须站上 MA20）。历史保留段数字见 `CHANGELOG.md` 历史条目。
- **`v1.0.0-dyn3`（上一存档点，2026-12-30）**：四层动态参数定稿版，`PARAMS_VERSION="dyn-3"`（止损 `q60(MAE20/ATR14)`、止盈 `q50(MFE60)`、有效期到达中位+3 日、固定单笔风险 1.5% + 单票上限 30%），含全新随机验收、展示/参数包文案同步与代码审计修复。需要回到这个存档点用 `git checkout v1.0.0-dyn3`（或 `git switch -c 新分支 v1.0.0-dyn3`）。
- **`v0.1.0-demo`（最初 Demo 基线，2026-12-22）**：指向 `c94cdab`（Merge PR #2，对外展示 v1.24 那一版），只作为最初演示版回退点，不再往上面加开发提交。
- **分支说明**：`workdev` 是当前开发分支（本地提交，领先 `origin/workdev`）；`main` / `origin/main` 当前 `09d5971`（2026-12-30 Merge PR #3，已混入早期动态开发，不是最纯的旧 Demo；要回最初 Demo 请用 `v0.1.0-demo` 标签）。
- 标签均先建在本地；未经明确同意不推送远程、也不主动询问式推送。

**v2.2 更新**　两套定稿设计实装为标准：**参数包**母版卡换为 2026-12-21 金山办公 688111 定稿卡（v2.1.6：1600 宽 · 顶部四小块 · 阶梯 v4 · 08 按年 · 09 净值拆色 · 整页动效；旧 600030 母版卡退为历史存档）；**对外展示**模板升到 v1.24（长页 29 屏：三只标的回测 + 总结屏拟物三图标 + PART 4 外引标注：4.1 示例票 / 4.2 找入口 / 4.3 首次开通 / 4.4–4.6 定价买入（拆三页）/ 4.7 止盈止损入口 / 4.8–4.10 止盈止损（拆三页）/ 4.11 我的智能交易 / 4.12 触发之后 / 4.13–4.14 特殊情况（h2 并入分类；极简简图卡：8 张小图 + 一句情况 + 一句怎么办，2×2）；v1.22 全局文字精简：删 `.sub` / `.dek` / `.note` / `.cnote` / `.annofoot` 等小字，策略步骤每步只留一句，红签引到手机外，一页 ≤3 步；v1.23 总结屏日历顶部改具体日期 12-25，并新增 **16:9 演示版 HTML** 与 **演示版 1:1 导出 PPT**；v1.24 在 3.3 回测后新增 **3.4 佣金费率**屏（参考本金 50 万、跟着策略滚动 117 次往返，万1/万2/万3/万5 全期费用与均次费用），长页 29 屏、演示版 42 页、PPT 42 页 18 页 25 个自动动画）。

**v2.0 更新**　新增对外展示 HTML 标准（`references/showcase-deck.md` + `assets/showcase/showcase-template.html` 模板：暖纸宣讲长页，与参数包 HTML 区分）；1.1 原理屏定稿五步时间轴 + 5 张内联 SVG 矢量图。

**v1.9 更新**　券商映射按智富通资料纠正（止盈止损=基准价+幅度%）；新增对外参数包规范（单文件 HTML：七件套、成仓、手续费条形、交互式回测图）。产物目录移出版本库。

**v1.8 更新**　新增条件单历史回放模块（`scripts/backtest.py` + `references/backtest-method.md`）与对外参数包模板（`references/product-pack.md`，仓位按成仓/百分比口径）；`参数包/` 目录放对外样例。

**v1.7 更新**　默认账户权益由 10 万调整为 50 万，建仓手数随之上调，交付样例按 50 万重算。

**v1.6 更新**　新增周期选择参考（60/30/15/5 分钟适用场景与费用代价）与交付物三件套（顾问底稿 / 对外 PPT / 口播通稿）。

**v1.3 更新**　每份方案强制披露默认条件与交易成本（手数 / 买卖金额与费用 / 往返合计 / 净赚与总亏）。

> [!IMPORTANT]
> 默认佣金按**万 1、最低 5 元/笔**测算。单笔低于 5 万元时名义万 1 会被最低佣金反噬（实际费率上升），方案里会写明。不承诺"免五"（证监发〔2002〕21 号）。

---

## 快速开始

### 已装过

在工作区对话里直接说标的：

```text
@skill:"condition-order-skill" 赣锋锂业
```

有持仓则补一句成本价和股数，出持仓保护卡或做 T 卡。

### 第一次安装

```bash
git clone https://github.com/EDboy-616/condition-order-skill.git
cd condition-order-skill
python scripts/install.py --agent workbuddy
```

<details>
<summary><strong>其他宿主怎么装</strong>　WorkBuddy / Claude Code / Cursor / 任意 skills 目录</summary>

```bash
python scripts/install.py --agent claude-code
python scripts/install.py --agent cursor
python scripts/install.py --target "<skills 目录>/condition-order-skill"
python scripts/install.py --agent workbuddy --dry-run
```

`--dry-run` 先看目标路径，`--force` 覆盖已有安装。脚本只复制 `SKILL.md`、`references/`、`scripts/`、`assets/`、`samples/`，跳过 `__pycache__` 与 `.git`。已安装时 `git pull` 后重跑安装脚本即可。

</details>

## 三种场景

| 客户状态 | 模式 | 需要什么 | 给什么 |
| :--- | :--- | :--- | :--- |
| 空仓，要建仓 | `breakout` / `pullback` | 标的代码 | 回踩 / 突破两套全算（2026-12-30 起稳健 / 激进合并），只呈现唯一可执行方案 |
| 有底仓，要守 | `protect` | 成本价、股数 | 止损上移 / 移动止损 / 固定止盈 |
| 底仓滚动做 T | `swing_t` | 成本价、股数、比例（默认 40%） | 高抛低吸边界、费用与摊薄、停机线 |

不适用期货、可转债、期权。深套客户优先正 T（先买后卖）；反 T 只给能接受丢筹码的客户。

## 一次交付长什么样

以中信证券 sh600030（2026-12-11 收 25.30，历史样例）为例，唯一可执行方案：

> **回踩 25.25 买 39 手（3,900 股） → 止损 24.92 → 止盈 25.88**
> 赔率 1.25，粗估期望 +0.11 元/股（胜率 45.4%），有效期至 2026-12-18。

| 买入 | 卖出 | 往返费用 | 止盈净赚 | 止损总亏 |
| :--- | :--- | :--- | :--- | :--- |
| 98,475 元 / 佣金 10.83 元 | 100,932 元 / 佣金 10.09 + 印花 50.47 + 过户 1.01 | **72.40 元（买入额 0.07%）** | 2,384.60 元 | 1,357.11 元 |

<details>
<summary><strong>完整输出文件</strong>　内部底稿四节、一屏看完；对客另出参数包 HTML</summary>

内部底稿落在 `条件单方案/YYYY-MM-DD_名称_代码.md`（不入库）；对客参数包落在 `参数包/YYYY-MM-DD_名称_代码_参数包.html`：

1. **默认条件** —— 权益 / 单笔风险 / 单票上限 / 佣金 / 印花税 / 过户费
2. **唯一可执行方案** —— 触发价、手数、止损、止盈，剔除方案压成一行原因
3. **App 填写** —— 定价买入 / 止盈止损（基准价 + 幅度%）或定价卖出，含方向与数量
4. **成本与话术** —— 往返费用、止盈净赚、止损总亏；客户三句话；到期与坑

</details>

## 参数包与历史回测

对客只交付参数，不交付 skill。每期一张单文件 HTML 卡（`参数包/` 目录，落盘后不入库）：

| 内容 | 说明 |
| :--- | :--- |
| 固定七件套 | 期号、标的、动作、触发价/委托价、止损止盈（基准价 + 幅度%）、成仓、复核日/到期日 + 作废条件 |
| 仓位口径 | 成仓/百分比：仓位% = min(30%, 风险预算÷止损幅度%)；风险预算 = 1.5%（固定，单笔风险硬上限）；股数由权益换算，卡上给分档表 |
| 手续费对比 | 万 1 / 万 2 / 万 3 / 万 5 四档横向条形（按 10 万元买入额的止盈往返） |
| 历史回测图 | 双轴标准坐标系：左轴策略净值（起点 100）、右轴股价；十字游标悬停读数；区间收益六档（近 1/3/6 月、1/2/3 年） |
| 使用路径 | 对照智富通 App 四步：一次性开通 → 每期挂定价买入 → 成交当天挂止盈止损 → 到期撤单/换新期；触发止盈/止损无需任何动作 |

**回测口径（无未来函数）**：一期一卡、单账户串行——第 i 天收盘出卡只用 ≤i 的数据，次日到第 hold_days 个交易日（到期日）收盘为一期；触发窗口到到期日前一交易日（到期日当天不再接新买），到期日只做出场/结算并在 14:50 主动平仓（日线回测用到期日收盘价近似），下一期只能在到期日收盘再出；观察日空仓、5 个交易日后复核；净值按成仓% 复利，全程扣佣金/印花税/过户费。日线近似，未计涨跌停、停牌与滑点；**历史回测不代表未来，不作收益承诺，内部数据不外发。**

滚动机制：同一标的同时只挂 1 期；到期未成交自动作废，收到新一期参数按新参数重挂即可，客户不做任何手工记录。

## 对外展示

**默认输出只有参数包（配顾问底稿 md）；长页 / 演示版 / PPT 三种是隐藏输出，默认不出，用户明确说对应触发词才出。** 用户说「对外展示的条件单 HTML」时输出 29 屏宣讲长页（封面 → 原理 → 设计取舍 → 回测 → 手机操作 → 总结），暖纸编辑式、内联 SVG 矢量图、回测图十字线悬停读数。模板 `assets/showcase/showcase-template.html`、规范 `references/showcase-deck.md`。对外成品共四种选择：

| 选择 | 默认 / 隐藏 | 形态 | 用途 |
| :--- | :--- | :--- | :--- |
| 参数包 | 默认输出 | 单文件 HTML，一只票一期一卡（母版卡 v2.2.0） | 直接发客户照填 |
| 对外展示 · 长页 | 隐藏输出 | 29 屏长滚动 HTML（母版） | 手机下滑 / 发出去宣讲 |
| 对外展示 · 演示版 | 隐藏输出 | 42 页 16:9 HTML，1600×900 舞台，点击 / 键盘 / 滚轮翻页，动画进页自动播 | 电脑投屏演示 |
| PPT（特殊要求，可选） | 隐藏输出 | 从演示版 1:1 导出：在线 Slides + 本地 .pptx，42 页，整页高清图层 + 25 个自动动画（18 页） | 只从演示版导出，不做第二套设计 |

- **演示版**：由长页拆成 42 页（1.1 五步 ×5、1.2 六步 ×6、2.2 五步 ×5，其余 26 屏各 1 页，含 3.4 佣金费率页），点击 / `→` / 滚轮翻页，`F` 全屏；进页重播动画，3.x 回测十字线可悬停读数。
- **导出 PPT**：整页 3200×1800 高清底图 + 18 页动画差异层；18 页 25 个动画全部进页自动播（不用点），页切换淡入 450ms；文字为高清位图、非可编辑文本框。
- **离线样例（2026-12-21 v1.24 旧口径存档，仅作版式参考，非现行参数示例）**：`samples/2026-12-21_对外展示_条件单.html`（长页 29 屏）· `samples/2026-12-21_对外展示_演示版.html`（演示版 42 页），单文件、无外链，浏览器直接打开。当前模板 `assets/showcase/showcase-template.html` 的文案与公式已同步到 2026-12-30 `dyn-3`（22 日结构、q60(MAE20/ATR14) 动态止损、MFE60 的 50 分位止盈、到期中位天数+3 日、单笔风险 1.5% + 单票上限 30%）；展示具体个股参数请用当前脚本重算后生成。

它和参数包不是同一个东西：参数包是客户每期照填的一期一卡，对外展示是讲原理与过程的长页；演示版与长页同源（由长页拆成 42 页），PPT 是演示版的派生件。

## 默认条件与成本口径

| 参数 | 默认值 |
| :--- | :--- |
| 账户权益 | 500,000 元（建仓按此；做 T 不需要） |
| 风险预算 | 固定 1.5%（单笔风险硬上限 1.5%，传入更高也按 1.5% 封顶；默认 `risk_mode=fixed`；可选 `risk_mode=dynamic` 时上限仍为 1.5%） |
| 单票上限 | 30% |
| 赔率下限 | 1.0（q50 动态止盈下 赔率>1 即可执行；≤1 观察） |
| 佣金 | 万 1，最低 5 元/笔（监管硬性） |
| 印花税 / 过户费 | 0.05%（仅卖出） / 0.001%（双向） |
| 有效期 | 该股到达止盈目标（m55）的 30 分位天数 + 2 个交易日等待缓冲，clamp 到 10–60 个交易日；到期作废、重发新期 |

> [!NOTE]
> 数据源：`python scripts/fetch_data.py --code sh600887 --as-of YYYY-MM-DD` 一键取数——**主力**为腾讯前复权日线 + 60 分钟 + 新浪实时报价（免费、免注册、纯标准库）；**备用**为 baostock（自动兜底）、eltdx、akshare 腾讯/新浪函数、东财 push2 快照；**东财 push2his K 线已被限流，不作主源**。分级与实测记录见 `references/pack-data-pipeline.md` 第二节。前复权（`qfq`）日线 22 根 + 长历史 120 根 + 60 分钟线，**禁止 hfq**，盘中取 23 根并剔除未收盘那根。
>
> 有效期（2026-12-31 第 3 层，dyn-5）：采用 3B 波段到达天数口径（`hold_mode="atr_band"`），在动态选出的历史窗（`dynamic_hist_window()`：250→1250 根逐档，加长一档固定参考分位 `hist_ref_q=50` 的 d 与 m 变化 ≤15% 即停，选窗与 `tp_q/stop_q` 解耦；`daily_hist` 传近 5 年全量）里统计「20 个交易日视野内首次摸到 `收盘价+2.0×ATR14` 的天数（未摸到记 20 天）」的 40 分位（`hold_q=40`），再加 1 个交易日等待缓冲（`hold_wait=1`），clamp [5, 15]，最后按真实交易日历换算到期日；样本不足退回旧公式并夹入 [5, 15]。回踩候选要求信号日现价（收盘）站上 MA20（`pullback_above_ma20`）且支撑只取日线（`pullback_use_m60_support=False`），突破候选不变；止盈目标用 `tp_horizon=55` 日 MFE 的 55 分位（`tp_q=55`）。
>
> 仓位（2026-12-30 第 4 层复核）：默认固定单笔风险预算 1.5%（硬上限 1.5%，不随赔率放大），单票上限维持 30%；初筛 G4 的流动性门槛仍按 30% 计算（50 万账户 2000 万→3000 万）。所有价格只取计算器输出，不手工改数。

## 跨 Agent 安装

标准 Agent Skills 格式（`SKILL.md` + frontmatter + `references/` + `scripts/`），计算器仅依赖 Python 3.8+ 标准库。

| Agent | 安装路径 |
| :--- | :--- |
| WorkBuddy | `~/.workbuddy/skills/condition-order-skill/` |
| Claude Code | `~/.claude/skills/condition-order-skill/` |
| Cursor | `~/.cursor/skills/condition-order-skill/` |
| 其他 | `--target "<skills 目录>/condition-order-skill"` 指定任意目录 |

无 MCP 连接器也能跑：先用 `scripts/fetch_data.py` 取数（免费接口，见上），再跑 `scripts/precheck.py` 准入体检（不过直接不做），最后跑 `scripts/calc_params.py`；细节查 `references/agent-adapters.md`。已实机验证 WorkBuddy；其他宿主仅保证格式与脚本通用，路径以宿主当前文档为准。

## 技术文档

| 文档 | 内容 |
| :--- | :--- |
| [SKILL.md](SKILL.md) | 主流程与输出模板 |
| [calc_params.py](scripts/calc_params.py) | 确定性参数计算器 |
| [fetch_data.py](scripts/fetch_data.py) | 取数脚本：主力腾讯前复权日线 / 60 分钟 + 新浪报价 + 交易日历（纯标准库）；腾讯失败自动切 baostock 备用 |
| [precheck.py](scripts/precheck.py) · [precheck.md](references/precheck.md) | 第一步准入体检：ST / 北交所 / 停牌 / 流动性 / 1 元面值线 五条硬拦（G1–G5）+ 9 条软提醒（W1–W9），写 `precheck.json`，退出码 2 = 不做 |
| [dynamic-params.md](references/dynamic-params.md) | 动态参数（按层推进）+ 动态回看窗口 + 次新股先验收缩（`PARAMS` 参数总表 `dyn-5`）——第 1 层止损宽度：`d = q60(该股所选历史窗 MAE20÷ATR14)`，止损 = 触发价 − d×ATR14（clamp 1.2–3.0）；第 2 层止盈：MFE55 的 55 分位；第 3 层有效期：20 日视野摸到 2.0×ATR 天数（未达记 20 天）的 40 分位 + 1 日等待，clamp 5–15；回踩纯日线支撑且须站上 MA20；第 4 层仓位：固定单笔风险 1.5%（硬上限）、单票 ≤30% |
| [install.py](scripts/install.py) | 一键安装到各 agent skills 目录 |
| [broker-matrix.md](references/broker-matrix.md) | 券商条件单能力矩阵、一创智富通字段映射 |
| [agent-adapters.md](references/agent-adapters.md) | 跨 agent 安装、工具名映射、无 MCP 降级 |
| [input-schema.md](references/input-schema.md) | 输入 JSON 字段 |
| [pitfalls.md](references/pitfalls.md) | 坑点库 17 条 + 交付前必问 5 句 |
| [a-share-rules.md](references/a-share-rules.md) | T+1、价格笼子、涨跌停、除权、ETF 差异 |
| [backtest.py](scripts/backtest.py) · [backtest-method.md](references/backtest-method.md) | 历史回放引擎与口径（一期一卡单账户串行、费用、T+1、一创约束、已知局限） |
| [product-pack.md](references/product-pack.md) | 对外参数包模板：成仓口径、七件套、App 字段、发布/同步频率、教学与合规边界 |
| [showcase-deck.md](references/showcase-deck.md) · [showcase-template.html](assets/showcase/showcase-template.html) | 对外展示 HTML 标准：29 屏长页结构、设计 token、槽位表、自检清单 + 42 页演示版与 PPT 导出规范（与参数包 HTML 区分） |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |

另有 `advisor-scripts.md`（顾问讲解稿）、`param-tuning.md`（调参手册）在 `references/`。

<details>
<summary><strong>开发约定</strong>　改规则的顺序与红线</summary>

1. 改规则先改 `scripts/calc_params.py`，再同步 `SKILL.md`。禁止手工改数。
2. 输出模板见 `SKILL.md` 第 5 节：四节 + 默认条件 + 成本，只呈现唯一可执行方案。
3. `warnings` 核心数字必须全部保留，可压缩进最后一节一行。
4. 券商字段填法以 `broker-matrix.md` 为准（止盈止损=基准价+幅度%，绝对价用定价卖出），App 版本会变，交付前截图核对。
5. 对客参数包用单文件 HTML，禁词（客户/投顾/讲解课/模拟/胜率/收益承诺）交付前检查；回测报告与内部底稿不外发。

</details>

仅供客户沟通与投教使用，不构成投资建议。不调用任何下单、委托、交易接口。

---

<p align="center">
  <strong>condition-order-skill</strong>　 ·　 A 股个股与 ETF　<code>参数包 v2.2</code>　<code>对外展示 v1.24</code>　 ·　 <a href="#快速开始">返回顶部 ↑</a>
</p>
