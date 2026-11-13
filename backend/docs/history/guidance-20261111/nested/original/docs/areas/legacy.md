# 板块：旧兼容层与历史资产

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/legacy`，本地 worktree `.worktrees/legacy`。
负责路径：`ops/`、`bridge/`、`db/`、`vps/`，以及 WhatsApp 采集的恢复工作。这些是兼容层，按 NEXT 第 7 流的条件逐项退役，不做“清理式”删除。

## 仍在运行的旧组件（来源：`docs/SERVER_STATE.md`，2026-09-22/23 记录，本次未重新观测）

| 组件 | 状态 | 作用 |
|---|---|---|
| `assisthub-ops-probe.timer`（`ops/`） | active | 每分钟做一次确定性健康检查，写入 PostgreSQL `ops_health`，按事件开、升级、关闭发 Telegram 告警。Core 通过 ops_bridge 读取这些数据 |
| `assisthub-api`（127.0.0.1:8787） | active | 旧 API；Core 的 `get_attendance` 经它读取 |
| `assisthub-shadow-worker@1/2` | active | DeepSeek 影子 worker，release `0a95405a1126209c` |
| `assisthub-pg-backup.timer` | active | 备份本地 PostgreSQL 16。2026-09-16 Neon 配额耗尽后迁到本机 |
| `assisthub-whatsapp`（docker） | **stopped**（2026-09-22 起） | 旧 collector 先 ack 后落盘，约每 50 分钟断一次，已累计重启 1,564 次。容器、镜像和登录态都保留 |

代码资产：`bridge/` 是 DeepSeek 桥和 systemd drop-in（#11）；`db/` 是 PostgreSQL 迁移 000–013，其中 000 是按 ADR-001 从代码反推的重建，不是恢复；`vps/` 是运行时快照，只作溯源用，默认不读进 Agent 上下文。

## 历史架构资产（本次核对）

- v4：7 条 `codex/v4-*` 分支未合并，已在 2026-09-23 打成 `archive/codex/v4-*` 标签（#36）；PR #5 已关闭，作为冻结参考。
- `fix/deepseek-v41-route-metadata`：两个代码提交已有等价内容在 main 里，只剩一条旧 README 说明（DeepSeek V4.1 Flash 在稳定的 flash 别名后面），已被规范化后的 README 取代。
- 本地仓库 `~/Documents/Codex/runcaihub`（B0 基线 `5852fb7`，**没有远端**）：140 个文件中有 41 个不在 GitHub 上，包括旧 intelligence-eval 的 35 个测试、旧版 Moodle 和 WhatsApp collector，以及蓝图 v3.1 的早期版本。这是独有资产，没有删除；是否归档到 GitHub 需要批准。

## 历史账本里的待办（`docs/program/LEDGER.md`，2026-09-16 记录，本次未复核）

轮换 Telegram bot token；轮换 calendar/feedback token（OPS-F01）；配置 Healthchecks ping 地址；处理旧 DeepSeek key 备份文件；两个没有使用方的旧 env 文件。

## 工作记录

#1 ops probe 第 0 阶段 · #2 v4 基线、ADR-001、迁离 Neon · #3 本地 PostgreSQL 方案（已被取代）· #4 watcher 健康修正 · #5 v4 冻结参考（已关闭）· #11 DeepSeek 路由元数据 · #36 v4 归档。

## 退役条件（下一轮入口）

每条旧路径都要先确认：剩下的使用方已经迁走、不再需要用它回退、替代品的健康状态可观测，然后才按调用点逐项删除。WhatsApp 要等 collector 改成进程内重连并先落盘后 ack，再重新启用。
