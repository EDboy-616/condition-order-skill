# skill开发 · 条件单 Skill

WorkBuddy 用户级 Skill：给 A 股个股与 ETF 出可直接落地的条件单方案，含价位计算、费用测算、券商 App 字段映射与顾问讲解底稿。**只算参数，不下单。**

## 能做什么

| 场景 | 模式 | 输入 |
|---|---|---|
| 空仓建仓 | `breakout` / `pullback` | 代码（权益默认 10 万） |
| 持仓保护 | `protect` | 成本价、股数 |
| 底仓做 T | `swing_t` | 成本价、股数、比例（默认 40%） |

不适用：期货、可转债、期权。

## 安装

```bash
git clone https://github.com/EDboy-616/condition-order-skill.git
cd condition-order-skill
python scripts/install.py --agent workbuddy
```

已安装则 `git pull` 后重跑安装脚本。Windows 路径：`C:\Users\<用户>\.workbuddy\skills\条件单`。

## 跨 Agent 兼容性

标准 Agent Skills 格式（SKILL.md + frontmatter + references/ + scripts/），计算器仅依赖 Python 3.8+ 标准库。

| Agent | 安装方式 |
|---|---|
| WorkBuddy | `python scripts/install.py --agent workbuddy` |
| Claude Code | `python scripts/install.py --agent claude-code` |
| Cursor | `python scripts/install.py --agent cursor` |
| 其他 agent | `python scripts/install.py --target "<skills 目录>/条件单"` |

- `--dry-run` 先看目标路径；`--force` 覆盖已有安装。
- 无 MCP 连接器时，用本地 JSON 输入直接跑 `scripts/calc_params.py`，详见 `references/agent-adapters.md`。
- 触发词和文件预览工具按宿主语法；WorkBuddy 为 `@skill:"条件单" 标的` + `present_files`。
- 已实机验证 WorkBuddy；其他 agent 仅保证格式与脚本通用，路径以宿主当前文档为准。

## 使用

对话中输入：`@skill:"条件单" 赣锋锂业`

- 只给代码 → 默认出建仓卡（四套全算，只呈现唯一可执行方案）。
- 有持仓 → 给成本价和股数，出持仓保护 / 做 T 卡。
- 输出文件：`条件单方案/YYYY-MM-DD_名称_代码.md`（相对当前工作目录）。

输出为极简四节（≤30 行）：唯一可执行方案 → App 填写 → 客户三句话 → 到期与坑。剔除方案压成一行原因。

## 目录结构

```
SKILL.md                  主流程与输出模板
references/
  broker-matrix.md        券商条件单能力矩阵、一创智富通字段映射
  pitfalls.md             坑点库 17 条 + 交付前必问 5 句
  advisor-scripts.md      顾问讲解稿模板
  param-tuning.md         调参手册
  input-schema.md         输入 JSON 字段
  a-share-rules.md        T+1 / 价格笼子 / 涨跌停 / 除权 / ETF 差异
  agent-adapters.md      跨 agent 安装、工具名映射、无 MCP 降级
scripts/
  calc_params.py         确定性参数计算器
  install.py             一键安装到各 agent skills 目录
```

## 默认参数

| 参数 | 默认值 |
|---|---|
| 账户权益 | 100,000 元（建仓按此；做 T 不需要） |
| 单笔风险 | 1.5% |
| 单票上限 | 20% |
| 赔率下限 | 2.0（不达标转激进版：期望 >0 可执行） |
| 佣金 | 万 1，最低 5 元/笔（监管硬性） |
| 印花税 | 0.05%（仅卖出） |
| 过户费 | 0.001%（双向） |
| 有效期 | 按波动自动算，clamp 到 5–30 个交易日 |

**每份方案必列默认条件与交易成本**：手数、买入额与佣金、卖出额与佣金/印花税/过户费、往返合计及占买入额比例、止盈净赚与止损总亏。万 1 名义佣金在小额单上会被 5 元最低反噬（临界金额 5 ÷ 0.0001 = 5 万元），必须如实计算并说明，禁止口头承诺"免五"。

## 数据与计算

- 数据源：westock MCP，前复权（`qfq`）日线 22 根 + 长历史 120 根 + 60 分钟线；**禁止 hfq**。
- 盘中（15:00 前）取 23 根并剔除未收盘那根；盘后取 22 根。
- 结构：Wilder ATR(14)、20 日箱体、MA20 / MA60。
- 有效期：先用 120 根日线实证"走完止盈幅度所需中位天数"；达成率 <50% 退化到随机游走公式 `(目标幅度 ÷ ATR14%)² × 1.5`；最后按真实交易日历换算到期日。
- 所有价格只取计算器输出，不手工改数、不四舍五入重算。

**取数坑**：60 分钟线必须传 `start`/`end` 才能拿到多日数据，否则只返回当日 4 根，回踩方案会误判为"无支撑位"。

## 券商字段（一创智富通）

路径：`交易 → 智能交易`

| 参数 | 策略 | 字段 |
|---|---|---|
| 触发买入 | 挂单买入 | 监控价 = 触发价 |
| 止损 / 止盈 | 止盈止损 | 监控价 = 止损 / 止盈价 |
| 移动止盈 | 回落卖出 | 生效价格 + 回落幅度 |

触发≠成交；一律限价；监控时段选连续竞价；App 版本会变，交付前截图核对。

## 开发约定

1. 改规则先改 `scripts/calc_params.py`，再同步 `SKILL.md`。禁止手工改数。
2. 输出模板见 `SKILL.md` 第 5 节：≤30 行、四节、只呈现唯一可执行方案。
3. `warnings` 核心数字必须全部保留，可压缩进最后一节一行。
4. 版本记录见 `CHANGELOG.md`。

## 免责声明

仅供客户沟通与投教使用，不构成投资建议。不调用任何下单、委托、交易接口。
