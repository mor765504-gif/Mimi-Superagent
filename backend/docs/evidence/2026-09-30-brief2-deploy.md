# 早报二期 + 秘秘升级接线上线记录（2026-09-30）

状态：DEPLOYED（服务端验证）；用户端（明早 07:45 早报、Lark 手机显示）待验收。

## 上线内容

| 项 | 版本 / 位置 | 服务端验证 |
|---|---|---|
| Core v14→v15（`day_plans`） | release `ac63a6592ec3-brief2`，之后 overlay `72e1103-brief2-mailrule`（仅 `uni_mail.py`） | 迁移在生产副本演练一次、正式一次：schema 15、integrity ok、既有 60 表行数不变、新增 1 表；ping schema 15 |
| 按天排程（BD，容量公式按 PLAN.md 修正） | secretary tick | 手动 tick：5 条日计划、删除 6 个 planner 未确认 WORK_BLOCK、0 个锁定日重排 |
| 自动对账 `reconcile_mail`（RC + 总控接线） | secretary tick，排程前 | 生产副本 dry run 与正式 tick 一致：关闭 0、received 0、maybe 1 |
| 订阅提醒投影（P8-WIRE） | secretary tick | tick 返回 `idle`（无到期提醒） |
| 学校邮件恢复（BM） | `assisthub-mail-watch` 启用，`--backfill-since 2026-09-23` | 补读 22 封；验收用例 9/25 行前会、9/27 BTW3201 两项正确；二次复核有 usage 记录 |
| 邮件"可选活动不记"规则 | overlay `72e1103-brief2-mailrule` | 导入检查通过；仅重启 mail-watch |
| 日历投影 | `assisthub-gcal-projection` | 新增 5 条全天项、删除 6 个钟点块，readback 无差异 |
| 早报提示词（BP） | cron job `5d277fdeeba3`，07:45 | `hermes cron edit`；jobs.json 属主不变 |
| confirm 通知 | `get_brief` → mail.confirm | 只来自新流水线（pipeline 2），不截断；旧提取不进早报 |
| SRE 巡检补漏（SP） | `/usr/local/lib/sre/state/collect.py` | 手动一轮：无问题；PR #108 已合并 |

## 未上线（原因）

- 子代理查邮件（DG）：本版 Hermes 子代理继承父工具（含读写 Gmail、Binance），无法限为只读；补丁包 DGP 已交付待审。
- P3 公网调查 / P4 电子书：宿主集成模块（P34-HOST）施工中。
- P5/P6 学习窗口：运行时接线（P56-WIRE）施工中，且需新 Lark 应用。

## 回滚

- 代码：`/opt/assisthub-lean/current` 指回 `/root/v15stage/rollback-before-mailrule` 记录的 release（再往前是 `513d8b4f4861-mimi`）。
- 数据：v15 只加表。schema 14 Core 不能打开 v15 库；回退需恢复 `/var/lib/assisthub-core/backups/pre-v15-20260930T0737Z`（会丢失其后写入），优先前向修复。
- mail-watch：`systemctl disable --now assisthub-mail-watch`；旧 unit 备份 `assisthub-mail-watch.service.bak-*`。
- 早报提示词：`/home/hermes/.hermes/cron/jobs.json.bak-brief2-20260930T073944Z`。
- SRE：`collect.py.bak-20260930T070750Z`。
