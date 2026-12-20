# 对外展示 HTML（宣讲 / 汇报长页 · 标准模板）

> 触发词：用户说 **「对外展示的条件单 HTML」** / 「对外展示条件单」「对外展示页」→ 复制 `assets/showcase/showcase-template.html`，按本文件的槽位表填写，别用参数包 HTML。
> 它是另一件交付物：**参数包 HTML（`references/product-pack.md`）≠ 对外展示 HTML（本文件）**。

## 与参数包 HTML 的区别（别拿错）

| | 参数包 HTML（5.5） | 对外展示 HTML（本文件） |
|---|---|---|
| 给谁 / 干什么 | 客户每期照填的参数卡（一期一卡） | 宣讲 / 汇报 / 讲原理的 16 屏长页 |
| 形态 | 单屏到底（价位阶梯 / 手续费 / 回测图 / 四步 / 三结局） | 16 屏（封面 → 原理 → 设计取舍 → 回测 → 手机操作 → 总结） |
| 数据 | 当期唯一可执行方案（七件套） | 原理演示 + 两只票 4 年半回测 + App 实拍 |
| 落盘 | `参数包/YYYY-MM-DD_名称_代码_参数包.html` | `展示页/YYYY-MM-DD_对外展示.html` |
| 规范 | `references/product-pack.md` | 本文件 + `assets/showcase/showcase-template.html` |

> 注意：对外展示页的演示文案可以说「客户」（听众是领导/观众时的第三人称叙述），参数包才禁第三方称谓。两者不要互相套模板。

## 固定 16 屏（顺序不可改）

| # | id | 编号 | 屏标题 | 内容要点 | 组件 |
|---|---|---|---|---|---|
| 1 | p0 | — | 封面 | CONDITION ORDER / 让纪律替客户盯盘 / 副题 / `{{DATE}}` 声明 | 居中 hero |
| 2 | p1 | PART 1 | 条件单的原理 | 分隔屏 + 一句引子 | `.part` |
| 3 | p1a | 1.1 | skill 是怎么工作的 | 五步时间轴（取数/找结构/四套/筛选/输出）+ 5 张内联 SVG 图 | `.tl .tli .dot .rv` |
| 4 | p1b | 1.2 | 参数是怎么算出来的 | 六步流水线 + 公式 chips | `.pipe .pstep .parrow .formula` |
| 5 | p1c | 1.3 | 策略长在 K 线上 | K 线实图 + 三线说明 + 盘面怎么读 | `.cols .card` + `{{IMG_KLINE}}` |
| 6 | p2 | PART 2 | 设计取舍：每个参数背后都是一个坑 | 分隔屏 | `.part` |
| 7 | p2a | 2.1 | 设计取舍 · 六问六答 | Q1–Q6 | `.qalist .qa .qmark` |
| 8 | p2b | 2.2 | 到期之后 · 自动滚动 | 5 节点循环链 + 对顾问/对客户两段 | `.cycle .cy .cy-arrow` |
| 9 | p3 | PART 3 | 真实回测 | 分隔屏 | `.part` |
| 10 | p3a | 3.1 | 标的B · 周期航运蓝筹（已脱敏） | 双轴交互回测图 + 4 KPI + 6 档区间收益 | `.zoombox .kpi-row .periods .mask-tag` |
| 11 | p3b | 3.2 | 标的A · 券商龙头（已脱敏） | 同上 | 同上 |
| 12 | p4 | PART 4 | 落到手机上 | 分隔屏 | `.part` |
| 13 | p4a | 4.1 | 第 1 步 · 找到入口（一次性） | 手机截图 + callout 引线 + 首次开通 3 条 | `.phone .callout .stepdot .stepline` |
| 14 | p4b | 4.2 | 第 2 步 · 每期挂「定价买入」 | 截图 + 4 个框填法表 | 同上 |
| 15 | p4c | 4.3 | 第 3 步 · 成交当天挂「止盈止损」 | 截图 + 五框填法表 + 风控提示 | 同上 |
| 16 | p5 | END | 总结 | 三个动作 + punch 收尾 | `.punch` |

## 设计系统（暖纸编辑式）

CSS 变量（写在模板 `<style>` 里，改色只改这里）：

```
--paper:#f5f1e8;  --ink:#171a21;  --ink2:#4d5361;  --ink3:#8b8f99;
--line:#e2dccd;   --red:#c0392b;  --green:#1e7d54; --gold:#a8834a; --card:#fffdf8;
```

- 字体：标题 `Songti SC/STSong` 衬线；正文 `PingFang SC/Microsoft YaHei`；数字 `DIN Alternate/Bahnschrift` 等宽（`tabular-nums`）；公式/代码 `Consolas`。
- 版式：`.deck` max-width 1080、`.slide` 最小高 86vh 居中、`.slide-head`（金 no + 宋体 h2 32px + 右 sub）、`.part` 分隔屏、`.card` 白卡、`.cols` 两栏。
- 动效：顶部 `#prog` 进度条、右侧 `#toc` 目录点、`IntersectionObserver` 给 `.slide` 加 `.show`、`.rv → .in` 逐段揭示、`.pstep` 流水线逐格、`.bar` 费用条、`.cy` 循环高亮、回测 `.zoombox` 缩放/平移/双击复位。JS 兜底 2.5s 全显。
- 响应式：`@media(max-width:860px)` 改单列、隐藏 toc；`@media print` 全显分页。
- 所有 CSS/JS/图都内联在单个 HTML 里，**无外链、无 CDN、离线可开**。

## 图形纪律（红线）

1. **原理 / 图解一律内联 SVG 矢量重绘**，禁止把截图或位图贴成原理图。
2. **只有 App 操作屏** 用官方材料实拍截图（base64 内嵌）——截图不可矢量，必须标「官方设置页实拍」。
3. 回测图是双轴 SVG 折线（左轴净值起点 100 / 右轴股价），挂 `已脱敏 · DEMO` 水印；数据序列放在 `<script type="application/json" id="bt-data">`，由 `scripts/backtest.py` 产出填回。
4. 本职工作：**无未来函数**（第 i 天方案只用 ≤ i 的数据）；示例一律标「示例参数按真实行情计算 · 未实际下单」，**不写「模拟」**。
5. **脱敏**：不出现真实标的名称 / 代码；屏标题用「标的A · 券商龙头（已脱敏）」「标的B · 周期航运蓝筹（已脱敏）」。
6. 数字只能来自脚本输出（`calc_params.py` / `backtest.py`），不手敲、不四舍五入重算。

## 槽位表（模板里的 `{{...}}`）

数据位来自 `scripts/calc_params.py` 的 `plan`：

| 槽位 | 含义 | 示例值 |
|---|---|---|
| `{{DATE}}` | 发布日 | 2026-12-20 |
| `{{TRIGGER}}` | 触发价 | 25.07 |
| `{{STOP}}` | 止损价 | 24.75 |
| `{{TP}}` | 止盈价 | 25.57 |
| `{{ATR}}` | ATR14 | 0.40 |
| `{{RISK_PS}}` | 每股风险 = 委托价−止损 | 0.32 |
| `{{REWARD_PS}}` | 每股收益 = 止盈−委托价 | 0.50 |
| `{{TP_PCT}}` | 止盈幅度%（含 %） | 1.99% |
| `{{STOP_PCT}}` | 止损幅度%（含 %） | 1.28% |
| `{{SHARES_50W}}` | 50 万权益换算股数 | 3,900 |
| `{{POSITION}}` | 成仓（含「成」字） | 2 成 |
| `{{HOLD_DAYS}}` | 有效期（含「日」字） | 5 日 |
| `{{REVIEW_MMDD}}` | 复核日 | 12-25 |
| `{{KLINE_N}}` | 1.3 K 线图天数 | 46 |

回测位（`scripts/backtest.py` 输出，A=标的A / B=标的B）：

| 槽位 | 含义 |
|---|---|
| `{{BT_RANGE}}` | 回测区间，如 `2022-06 ~ 2026-12` |
| `{{BT_A_NET}} / {{BT_B_NET}}` | 期末净值（起点 100） |
| `{{BT_A_DD}} / {{BT_B_DD}}` | 最大回撤 % |
| `{{BT_A_N}} / {{BT_B_N}}` | 成交笔数 |
| `{{BT_A_WIN}} / {{BT_B_WIN}}` | 止盈胜率 % |
| `{{BT_A_P1..P6}} / {{BT_B_P1..P6}}` | 6 档区间收益（近 1/3/6 月、1/2/3 年，含符号） |

图/数据槽位：

| 槽位 | 内容 |
|---|---|
| `{{IMG_KLINE}}` | 1.3 的 K 线图（base64 或 filename） |
| `{{IMG_STEP1}} ~ {{IMG_STEP3}}` | 4.1~4.3 三张手机截图（base64） |
| `{{SVG_BT_A}} / {{SVG_BT_B}}` | 3.1/3.2 双轴回测 SVG，放进 `.chart-slot` 位置 |
| `<script id="bt-data" type="application/json">` | `{"A":{"dates":[],"net":[],"px":[]},"B":{...}}` 净值/股价序列（zoombox 读数用） |

> 填完后应 0 个 `{{...}}` 残留：`grep -o '{{[A-Z0-9_]*}}' 文件 | wc -l` 为 0。

## 生成流程（照着走）

1. **算参数**：`python scripts/calc_params.py input.json` → 取唯一可执行方案（`plan`）→ 填所有数字槽位。
2. **跑回测**：`python scripts/backtest.py ...` → 得两只票的净值/回撤/笔数/胜率/6 档区间收益；回测 SVG 与 `bt-data` JSON 一并填。
3. **填模板**：`cp assets/showcase/showcase-template.html 展示页/YYYY-MM-DD_对外展示.html` → 替换槽位 + 截图 base64 + 回测图。
4. **检查**（缺一不可）：
   - 浏览器打开无报错；16 个 `<section class="slide">`，id 为 `p0,p1,p1a,p1b,p1c,p2,p2a,p2b,p3,p3a,p3b,p4,p4a,p4b,p4c,p5`
   - 0 个 `{{...}}` 残留、0 个外链（http/CDN）、手机号/真实代码/真实名称已清除
   - 5 张原理 SVG 文本无溢出；1280/768 视口无横向滚动
   - 封面声明「示例参数按真实行情计算 · 未实际下单 · 标的信息已脱敏」；回测图有 `已脱敏 · DEMO`
   - 回测口径：无未来函数（第 i 天只用 ≤ i 的数据）

## 合规红线

- 不承诺收益、不出现「稳赚 / 年化 X% / 保证」。
- 头部的示例声明与「已脱敏 · DEMO」水印不可删。
- App 填法以 `references/broker-matrix.md` 为准（「止盈止损」填基准价+幅度%，不是监控价）。
- 客服问答 / 投教话术见 `references/advisor-scripts.md`，不在展示页里写「投顾」「讲解课」等课堂口吻。
