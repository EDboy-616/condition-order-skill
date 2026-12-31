# dyn-6 换电脑交接速查（2026-12-31）

> 本文件随 `workdev` 推送（**只新增交接文档与证据归档，未改 `workdev` 的任何策略代码**）。
> `workdev` 的策略代码仍等于稳定版 **`v1.2.0-dyn5`**（原基线 commit `7143bbf`）。
> dyn-6 实验代码完整封存在**远程标签 `v1.3.0-dyn6-exp`**（commit `9b43d23`），**样本外一次性验证未全过（3 过 3 未过，`ALL_CRITERIA_PASS=False`）**，未设为默认版本。

## 一、换电脑后 3 步拉下来接着干

在新电脑仓库目录下执行（PowerShell）：

```powershell
git fetch origin --tags
# 查看本交接文档（已经在最新 workdev 上）
git switch workdev
git pull --ff-only origin workdev

# 如果要跑/改 dyn-6 实验代码，新建一个本地开发分支指向实验标签（推荐，方便直接在本地 commit）：
git switch dyn6-exp
```

- 只想日常出稳定参数包：留在 `workdev`（策略代码就是 dyn-5 稳定版）。
- 想测/改 dyn-6：直接执行 `git switch dyn6-exp`（会自动跟踪刚推送的远程分支 `origin/dyn6-exp`，内容与实验标签 `v1.3.0-dyn6-exp` 完全一致）。
- 注意在本地分支 `dyn6-exp` 上改代码和 commit；实验标签 `v1.3.0-dyn6-exp` 保持封存不动。

## 二、当前两套代码的位置对照

| 位置 | 内容 | commit / 标签 |
|---|---|---|
| `origin/workdev`（默认远程分支） | dyn-5 稳定策略代码 + 本交接文档与证据归档（**策略代码未改**） | 原 `7143bbf`（`v1.2.0-dyn5`）+ 本次纯文档归档提交 |
| 远程分支 `origin/dyn6-exp` 与远程标签 `v1.3.0-dyn6-exp`（二者同指向） | dyn-6 完整实验代码、冻结参数 `PARAMS_VERSION="dyn-6"`、同步文档、失败记录、实验清册 `references/dyn6_experiment_manifest.json` | `9b43d23ff49bfd1b428430832e370686d2d346f3` |
| 参数冻结 commit（在实验标签历史内） | 冻结参数（`PARAMS` SHA256 = `8e2c015ed1fc2da5c22a0c1099ab6d07a2930421676e6871dfa2631b57493a09`） | `8b1d15e5894ccf9565b5e07dfcafeed9d3acaae8` |

## 三、必须遵守的红线（换电脑后同样有效）

1. **样本外验证已一次性跑完并锁死，严禁重跑覆盖或根据它调参**：
   - 预注册文件归档：`references/dyn6_evidence/valid_prereg.json`（SHA256 = `6ce6c2fa134d6a2b0e6948c6aa8680786f06fbc422d1331f8a7d7119e19c4c47`）；
   - 结果快照归档：`references/dyn6_evidence/valid_once_result.json`（只供阅读和审计，不是可复写文件）；
   - 样本外区间：`2025-07-01 ～ 2026-12-30`；抽样种子：`2026123196`；50 万本金、双边滑点 0.1%。
2. **以下 10 只票已被本次设计/验证“污染”，以后任何新版本样本外验收都不准再用它们**（本地 `.workbuddy/dyn6/m2_blacklist_design.json` 不入 git，但 2504 只黑名单已归档到 `references/dyn6_evidence/m2_blacklist_design.json`）：
   - 5 只设计票：`sz002674` 兴业科技、`sh600774` 汉商集团、`sh600316` 洪都航空、`sh603330` 天洋新材、`sh600276` 恒瑞医药；
   - 5 只样本外验证票：`sz300133` 华策影视、`sz301355` 南王科技、`sh603861` 白云电器、`sz300832` 新产业、`sh600426` 华鲁恒升。
3. **策略定位不变**：区间波段固定止盈止损，不改趋势跟踪；有效期保持动态 5～15 个交易日；风险上限固定（单笔风险 ≤1.5%、仓位 ≤30%）；无未来函数（出卡只能读信号日及以前数据）。
4. **新电脑本地工作目录**：原电脑 `.workbuddy/dyn6/`（含 M1 合成测试脚本 `test_m1_synthetic.py`、五步脚本 `m2_formal_tune.py`、自检脚本 `pack_selfcheck_dyn6.py`）是 gitignored 本地目录，**不会随 git push 到远程**。最核心的 M1/M2/预注册/样本外 JSON 数据已全部归档进 git 的 `references/dyn6_evidence/`（另外 `test_m1_synthetic.py` 和 `m2_formal_tune.py` 也已一并复制进 `references/dyn6_evidence/` 方便新电脑直接复用脚本逻辑）。
5. **提交与推送纪律**：本地 commit 随时可做；`git push` 必须等用户明确指令（本次推送是用户在 2026-12-31 换电脑前明确要求的）。

## 四、当前开发停在哪一步（下次接着做的第一件事）

- **已完成**：M1 纯本地合成测试 20/20 通过；M2 五步封闭调参零回退冻结；10 份文档同步；样本外一次性验证与如实记录；按规则回退 `workdev` 策略代码至 dyn-5；M1/M2/验证证据归档；实验标签推送。
- **已补齐（2026-12-31，见 `references/dyn6_random_sample_log.md`）**：实验版参数包 HTML + 顾问底稿样例已产出 3 份（`sh603713` 密尔克卫 突破 / `sz301550` 斯菱智驱 回踩 / `sz301358` 湖南裕能 回踩，随机抽），另用户点名 `sz002460` 赣锋锂业两套观望、不出包；走的是 `fetch_data → precheck → calc_params → backtest（同卡一期一卡）→ 参数包` 全链路，本地脚本与数据在 `.workbuddy/dyn6_exp_pack/`（gitignored）。原“未产出样例 / 未跑完安装自检”的记录是当天早些时候的状态，保留在 `references/dyn6_development_report.md` 第六节。
- **下一步**：用户 2026-12-31 看完 3 只随机样例（密尔克卫 5 年 5 期 3 笔、斯菱智驱 31 期 22 笔 +9.08%、湖南裕能 13 期 10 笔 −0.20%）后，决定另开会话继续对策略做优化；开工前先读本文件、`references/dyn6_random_sample_log.md` 与 `references/dyn6_development_report.md`。红线不变：样本外验证已锁死不能重跑，10 只被污染票（设计 5 + 验证 5）不得再用于任何新版本样本外验收；新版本须另开编号、重新抽全新设计票/验证票。
- **下一步建议顺序**（待用户拍板顶层方向后再动）：
  1. 用户先定方向（是保留 dyn-5 只动态化部分非风险参数，还是重做止盈宽度思路另开 `dyn-7` 新编号重新抽样）；
  2. 若只想验证 dyn-6 实验版出卡包长相：在实验分支上用最近收盘日 `as_of` 挑 5～10 只候选跑 `calc_params.py` → `backtest.py` → `pack_builder.py`（脚本在 `references/dyn6_evidence/` 提示下重建或本机原 `.workbuddy/dyn6/` 里），记得明确标“实验版未过样本外”。
