# 板块：采集管道（spool · drain · tick · bridges）

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/ingest`，本地 worktree `.worktrees/ingest`。
负责路径：`adapters/{spool,spool-node,drain,mapping,secretary_tick,usage_bridge,ops_bridge}/`，`deploy/systemd/` 中 drain、secretary-tick、usage-pg、usage-hermes、ops-bridge 的 unit。测试在 `adapters/tests/` 下：spool、drain、mapping、secretary_tick、usage_bridge、ops_bridge、e2e 各自的测试文件。

## 已实现功能

| 组件 | 说明 |
|---|---|
| `spool/`（Python）与 `spool-node/spool.mjs`（Node） | 两者共用磁盘信封和内容哈希规则。写入顺序是临时文件 → fsync → 原子 rename。`attendance/moodle/lean_spool.mjs` 是 Docker 构建用的副本，源文件一改就要同步副本和 fixture |
| `drain/` | 每个 spool 根目录一个 flock 守护进程，按最旧优先提交给 Core socket，失败有上限退避。Core 返回 accepted 或 duplicate 才释放文件；被拒的进 dead-letter；网络或 Core 出错时文件留在队列 |
| `mapping/` | 把 attendance、moodle、whatsapp 各自的写入形状映射成统一的 ingest 信封（WhatsApp 源目前停用） |
| `secretary_tick/` | 每 30 分钟依次调用 `sync_source_tasks` → `sync_source_events` → `sync_timetable` → `sync_email_items` → `plan_schedule`，每一步都幂等，由 Core 决定结果 |
| `usage_bridge/` | 每 10 分钟把旧 PostgreSQL 的 `ai_model_usage` 和 Hermes 的 `session_model_usage` 增量搬进 Core `usage_ledger`。attempt_id 是确定的，重跑不产生重复记录。DeepSeek 单价仍标为 estimated |
| `ops_bridge/` | 每分钟把旧 ops probe 写在 PostgreSQL 里的健康数据转进 Core `component_health` |

## 运行状态（来源：`docs/SERVER_STATE.md`，2026-09-22/23 记录，本次未重新观测）

- `assisthub-drain` active，排空 `/var/spool/assisthub/{moodle,attendance}`。
- `secretary-tick`、`usage-pg`、`usage-hermes`、`ops-bridge` 四个 timer 均 active。
- 快照时 Core 已有签到 352 条、Moodle 作业 24 条。

## 工作记录

lean/source-spool、lean/integration、lean/usage-ledger、lean/contracts（这四条都经 #8/#10 并入）· #16 usage bridge · #17 · #27 upkeep tick（#29 · #35）。

## 未完成 / 下一轮入口

- WhatsApp 收消息路径：collector 先 ack 后落盘，会丢消息。要改成先落盘或先进 spool 再 ack，并在进程内重连，之后才能重新启用。
- 等各生产方能直接向 Core 上报用量和健康后，退役 `usage_bridge` 和 `ops_bridge`。
- spool 满或失败时一律算降级，不能静默当成功。

## 验证

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters -t .`，只跑受影响的模块。Node spool 源文件变动时，加跑 spool-node 与 Moodle 副本的互通测试。本次整理只改文档，未跑测试。
