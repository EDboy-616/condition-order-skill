# calc_params.py 输入规范

## 最简流程
先用 `scripts/fetch_data.py` 取数（输出 `daily_full.json` / `m60.json` / `quote.json` / `trade_days.json`，字段同下），或把 westock MCP 的返回值**原样**塞进 `daily` / `m60` 字段——脚本自动处理倒序与 `last` 字段。

```json
{
  "code": "sz000001",
  "name": "平安银行",
  "mode": "breakout",
  "equity": 500000,
  "risk_pct": 1.5,
  "max_pos_pct": 30,
  "hold_days": 10,
  "daily": { "nodes": [ ... data_kline(period=day, limit=22) 的原始返回 ... ] },
  "m60":   { "nodes": [ ... data_kline(period=m60, limit=90) 的原始返回 ... ] },
  "quote": { "last": 11.50 }
}
```

`data_kline` 返回形如：
```json
{"ok":true,"data":{"nodes":[
  {"date":"2026-12-11","open":1538.68,"last":1542,"high":1550,"low":1510.6,
   "volume":49685,"amount":7631110000,"exchange":"0.4"}
]}}
```
- 数组**倒序**（最新在前）→ 脚本自动翻转。
- 收盘字段名是 `last` → 脚本自动映射为 `close`。
- `volume` 单位是**手**（1 手 = 100 股），`amount` 单位是元。仅用于量比，不参与价格计算。

## 字段说明

| 字段 | 必填 | 说明 |
|---|---|---|
| code | 是 | 带市场前缀，如 sh600519 / sz000001 |
| name | 否 | 仅用于输出 |
| mode | 是 | breakout / pullback / protect / swing_t |
| equity | 是 | 账户总权益（元），用于风险反算 |
| risk_pct | 否 | 单笔风险预算 %，默认 1.5；第 4 层固定模式按 1.5% 封顶（传入更高也不突破单笔风险 1.5% 硬上限） |
| max_pos_pct | 否 | 单票仓位上限，默认 30（%）；第 4 层硬上限 30%，传入更高也按 30% 封顶并在 warnings 提示 |
| risk_mode | 否 | `fixed`（默认，固定用 `risk_pct` 并受 1.5% 硬上限封顶）；`balance_scale`（dyn-6 可选：在上限内按平衡赔率随 `delta` 间距浮动于 0.5%～1.5%）；`dynamic`（旧凯利可选式，同受 1.5% 封顶） |
| daily | 是 | 日线，≥22 根（22 个交易日窗口） |
| m60 | 否 | 60 分钟线，约 90 根；≥10 根才纳入摆动点识别，swing_t 需 ≥15 根算 ATR |
| quote.last | 否 | 缺省取日线最后一根收盘价 |
| entry | protect / swing_t 必填 | 持仓成本价 |
| shares | protect / swing_t 必填 | 持仓股数 |
| hold_days | 否 | 不填则按第 3 层 `dynamic_hold()` 自动算（见 SKILL 第2节）；填了则强制使用 |
| daily_long | 否 | 长历史日线（120 根），用于 MA60 等结构；有效期回退旧公式时才用 |
| daily_hist | 否 | 长历史日线（近 5 年，最多 1250 根；建议传 daily_full 全量），用于**止损宽度 / 止盈目标 / 有效期**；脚本 `dynamic_hist_window()` 自动选窗（250/500/750/1000/1250 逐档，加长一档变化 ≤15% 即停），结果写 `metrics.hist_window_bars / hist_stable / hist_stability_pct`；不传时退回 daily_long |
| stop_q / tp_q / hold_q | 否 | **仅 `pricing_model="quantile"`（旧分位基线对照）使用**；现行 dyn-6 默认 `pricing_model="balance_path"`，止损/止盈/有效期由路径重演内生计算，传这三个分位不改变 dyn-6 出卡 |
| hold_days | 否 | 建仓手动覆盖有效期（仍受 5～15 产品护栏收敛）；不传则由 dyn-6 自动算 |
| tp_target_prob / rr_req | 否 | 一般不改（改 `PARAMS` 总表）：目标止盈兑现率（默认 0.35）与最低赔率门槛（默认 1.2） |
| hold_wait | 否 | 有效期的「等待触发」缓冲天数，默认 **1**（总有效期 clamp [5, 15]） |
| trade_days | 否 | 交易日历日期数组（升序，≥45 个自然日），用于算 expire_date / review_date |
| t_ratio | 否 | swing_t 做 T 股数占底仓比例，默认 0.4 |
| commission_rate | 否 | swing_t 佣金率，默认 0.0001（万 1） |
| min_commission | 否 | swing_t 单笔最低佣金（元），默认 5 |
| stamp_rate | 否 | swing_t 印花税（仅卖出），默认 0.0005 |
| transfer_rate | 否 | swing_t 过户费（双向），默认 0.00001 |
| min_spread_atr | 否 | swing_t 价差门槛（×60 分钟 ATR），默认 1.5 |
| fee_buy / fee_sell | 否 | 兼容旧口径：直接指定综合费率，填了则不再拆算佣金/最低佣金 |

## 输出字段
- `plan`：trigger / order_price / shares / stop / take_profit / hold_days
- `plan` 止损宽度相关：`stop_basis`（如「MAE20/ATR 60分位 2.10×ATR（样本 715）」）
- `plan` 止盈相关：dyn-6 下 `tp_basis` 说明目标止盈兑现率下路径重演反解的止盈倍数与历史占比，`tp = 委托价 + W`（固定基准价）
- `plan` 仓位相关（第 4 层，2026-12-30 复核）：`risk_basis`（如「固定风险预算 1.50%（risk_mode=fixed；单笔风险硬上限 1.50%）」）
- `plan` 有效期相关（第 3 层，2026-12-30）：`hold_days`（交易日数 = 到达 m50 的中位天数 + hold_wait，clamp [10, 60]）/ `hold_basis`（如「到达 m50 中位 29 日 + 等待 3 日（样本 346/690）」）/ `hold_source`（auto 或 manual）/ `expire_date`（到期日）/ `expire_is_estimate`（日历不足时为 true）/ `review_date`（第 5 个交易日）
- `metrics`：atr14、atr_pct、vol5_ratio、risk_amount、risk_budget_pct（第 4 层风险预算 %）、risk_pct_actual（实际单笔风险 %）、risk_reward、position_pct、stop_atr_mult、stop_samples、tp_mfe_pct（MFE60 分位 %）、tp_samples、hold_target_days（到达 m50 的中位天数）、hold_samples、locked_profit（保护模式）
- `structure`：high22 / low22 / high60 / low60 / ma20 / ma60（high22/low22 = 22 日高低点，2026-12-30 起从 20 日改 22 日） / box_width / box_atr / verdict（box_tight / box_normal / box_wide）/ support_from / stage
- `warnings`：必须全部转述给用户
- `action`：`place_order` / `immediate_exit`（跌破止损）/ `stop_t`（跌破箱体下沿）

swing_t 输出结构不同：
- `plan`：sell_trigger / buy_trigger / spread / t_shares / t_stop_line / sell_from / buy_from / hold_days / expire_date / review_date / hold_basis / hold_source
- `metrics`：atr60、atr_src、spread_atr、fee_per_share、fee_total、fee_mode、eff_comm_buy_wan、eff_comm_sell_wan、net_per_share、net_total、thin_per_share、new_cost、rounds_to_breakeven、position_shares、entry
- `action`：`place_order` 或 `stop_t`

## 直接调用
```bash
python scripts/calc_params.py input.json
```
退出码非 0 时 stdout 是 `{"error": "..."}`，把该错误原样告知用户，不要自行补数。
