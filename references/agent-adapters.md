# 跨 Agent 适配

本 skill 采用标准 Agent Skills 格式（`SKILL.md` + YAML frontmatter + `references/` + `scripts/`）。核心计算脚本只用 Python 标准库，可在任意 Python 3.8+ 环境运行。宿主差异只在三处：**安装路径、取数工具名、文件预览工具**。

## 一、安装路径

| Agent | 个人级路径 | 项目级路径 | 格式支持 |
|---|---|---|---|
| WorkBuddy | `~/.workbuddy/skills/condition-order-skill/` | `<项目>/.workbuddy/skills/condition-order-skill/` | 原生 |
| Claude Code | `~/.claude/skills/condition-order-skill/` | `<项目>/.claude/skills/condition-order-skill/` | 原生 |
| Cursor | `~/.cursor/skills/condition-order-skill/` | `<项目>/.cursor/skills/condition-order-skill/` | 原生（版本相关） |
| 其他兼容 agent | 用 `--target` 指定任意目录 | — | 以宿主文档为准 |

安装命令：

```bash
python scripts/install.py --agent workbuddy
python scripts/install.py --agent claude-code
python scripts/install.py --agent cursor
python scripts/install.py --target "D:/myagent/skills/condition-order-skill"
python scripts/install.py --agent claude-code --dry-run
```

脚本只复制 `SKILL.md`、`references/`、`scripts/`，跳过 `__pycache__` 与 `.git`。加 `--force` 覆盖已有安装。

## 二、工具名映射

SKILL.md 中的 `data_quote` / `data_kline` / `data_trade_calendar` 是**逻辑名**，不是某家宿主的工具标识。

| 逻辑名 | WorkBuddy | 其他宿主 | 无 MCP 时 |
|---|---|---|---|
| `data_quote` | westock MCP | 同名 MCP（前缀按宿主规则） | `scripts/fetch_data.py`（新浪报价 → 腾讯 qt → 东财快照回退） |
| `data_kline` | westock MCP | 同名 MCP | `scripts/fetch_data.py`（腾讯前复权日线 / 60 分钟；baostock 兜底） |
| `data_trade_calendar` | westock MCP | 同名 MCP | `scripts/fetch_data.py`（腾讯指数日线 + `assets/data/cn_holidays.json` 休市表） |
| 文件预览 | `present_files` | 宿主自带预览工具 | 只输出文件路径 |

**禁止**把 `stock_alert_set`（价格提醒）当条件单用——任何宿主都不行。

## 三、无 MCP 时的取数降级

任何能跑 Python 3.8+ 的环境都能用计算器。**推荐先跑免费取数脚本（纯标准库，零依赖）**：

```bash
python scripts/fetch_data.py --code sh600887 --as-of 2026-12-29 --out-dir 数据/600887
# 主力：腾讯前复权日线 + 60 分钟 + 新浪实时报价 + 交易日历
# → daily_full.json / m60.json / quote.json / trade_days.json / fetch_meta.json
```

数据源分级（主力 / 备用 / 不用）与实测记录见 `references/pack-data-pipeline.md` 第二节。也可以自己导出数据：

1. 从任意数据源导出 OHLC 数据，必须**前复权（qfq）**，禁止 hfq 或不复权。
2. 按 `references/input-schema.md` 组装 JSON：
   - `daily`：≥22 根，字段 `date/open/high/low/close`，时间升序或倒序均可（脚本自动归一化）。
   - `daily_long`：120 根，用于有效期实证。
   - `m60`：60 分钟线，≥15 根才能算分钟级 ATR。
   - `quote.last`：现价；`trade_days`：交易日日期数组。
3. 执行：

```bash
python scripts/calc_params.py /path/to/input.json
```

数据源不影响结果，只要 OHLC 真实、复权口径一致。**不编造价格**；算不出就输出"不具备计算条件"。

## 四、宿主能力差异

| 能力 | 处理方式 |
|---|---|
| 自动预览 md | 有预览工具则调用；无则只给路径，不阻塞交付 |
| 触发词 | `@skill:"condition-order-skill" 标的` 是 WorkBuddy 语法；其他宿主按其 skill 调用方式触发 |
| MCP 连接器授权 | 由宿主决定；未授权时走第三节降级 |
| 绝对路径 | 统一用绝对路径；Windows 路径用正斜杠或双反斜杠 |

## 五、换 agent 后的验证清单

1. 宿主能识别 `SKILL.md` frontmatter（`name` / `description`）。
2. `python scripts/calc_params.py <input.json>` 能跑通，退出码 0。
3. 输出 md 落在 `条件单方案/YYYY-MM-DD_名称_代码.md`，≤30 行。
4. 触发词能调起 skill（按宿主语法）。
5. 若宿主无 MCP：用降级 JSON 跑一次，结果应与有 MCP 时一致（同一份数据）。

## 六、边界

- 已在 WorkBuddy 实机验证；Claude Code / Cursor / TRAE 仅保证格式与脚本通用，**未逐个实机验证**，安装路径以宿主当前版本文档为准。
- Python 3.8+ 是硬依赖；无 Python 环境无法运行计算器。
- 券商 App 字段映射基于一创智富通 v7.4.x（2026-12），其他券商查 `broker-matrix.md`，App 改版后需截图核对。
