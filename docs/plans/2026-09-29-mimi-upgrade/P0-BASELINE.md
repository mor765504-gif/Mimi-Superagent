# P0 基线对账（2026-09-29）

状态：代码 LOCAL_VERIFIED（仅观察，无产品代码）；运行 NOT_DEPLOYED（本包无部署）。
观察时间：2026-09-29 21:45–21:55 +08。生产只读观察（SSH 只读命令、SQLite `mode=ro`），未重启、未写库、未改配置。

## P0.1 仓库分叉

| 项 | SHA |
|---|---|
| origin/main | `b981889c07647c5909fd725e947624cfd333d144`（含本计划） |
| area/frugal = origin/area/frugal | `5849b1b011a1b51657e76d0ef62c87e31c41e6b5` |
| merge base | `fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b`（area/infra anti block #95） |
| 本地 main | `3d37ef8`，落后 origin/main 16 个提交、无分叉（镜像未同步，非本包职责） |

area/frugal 独有 11 个提交（`96c71b6`…`5849b1b`），72 个文件；需保留：
- Core：`schema_v8.sql`、`travel/`（contracts/pricing/ranking/repository/service/机场时区数据及许可）、`contracts.py`/`core_protocol.py`/`server.py`/`store.py` 小改、7 个 `core/tests/test_travel_*.py`。
- `adapters/flight_compare/`（MCP、worker、orchestrator、promotions、card/delivery、providers：google_flights/tongcheng/agoda、sources.yaml、测试与 fixture）。
- `deploy/hermes/frugal/`、`deploy/hermes/plugins/frugal_ingress/`、`deploy/hermes/skills/flight-compare/`、`deploy/hermes/persona/{card.json,profiles.json,build.py}` 改动。
- `docs/evidence/2026-09-27-frugal-*.md`、`docs/plans/2026-09-27-frugal-mimi-flight-compare.md`、`spec_examples/*`。
- **未提交资产**（`.worktrees/frugal`，2026-09-28 00:05–00:07）：`adapters/flight_compare/presentation.py`、`tests/test_paging.py`（新）、`mcp_server.py` 分页参数与 compact 视图、evidence 文档新增 09-28 验收段落。这是修“整份结果过大被 Hermes 溢出到文件”的半成品，未部署。已另存私有补丁；P1 必须带入。

main 在分叉后独有 12 个提交（27 个文件）：ops 告警/部署主机改为 HostHatch、attendance 文档、Google readOnlyHint 与 trust 说明、SRE 全读权限、本计划。

两侧文件重叠只有 `docs/program/NEXT.md`（文档，需手工合并）。Core/Hermes 代码无文本冲突。

开放 PR：#99 `google/approval-cards`（google_workspace_mcp、patch_hermes_approval.py、docs/areas/google.md）、#91 文档审计。均不触及 Frugal/Core 路径；本轮不合并、不覆盖。

## P0.2 Core schema 与生产版本

- 主机 HostHatch `hk-vps-01`（`103.69.128.18`）。
- `assisthub-core` 运行 release `/opt/assisthub-lean/releases/7326c7269b6b-frugal-9829c09efe90`，进程自 2026-09-27 23:44 +08 起，唯一 DB 写者。
- 部署代码 `contracts.SCHEMA_VERSION = 8`，迁移文件 v1…v8；DB `schema_meta.schema_version = 8`，`integrity_check = ok`，`journal_mode = delete`。
- 生产 `core/assisthub_core/**` 与 `adapters/flight_compare/**` 逐文件内容等于 `9829c09`；`a30be9d`/`5849b1b` 在这两处只改 README 与一个测试，行为代码相同。
- DB `/var/lib/assisthub-core/core.db`，blobs `/var/lib/assisthub-core/blobs`。
- 备份方法：`core/assisthub_core/backup.py`（sqlite3 backup API + blob manifest）。v8 前快照 `/var/backups/assisthub-core/pre-frugal-20260927T154438Z/`（core.db + blobs + manifest），只读打开：schema 7、integrity ok。`/var/lib/assisthub-core/backups/` 下最新为 pre-v7，不能当作 v8 前备份。
- 根分区已用 83%（剩 5.4 GB），后续浏览器/电子书缓存需注意。

结论：生产已是 schema 8。**main 的 schema 7 Core 绝不能直接部署**；集成分支必须先带入 v8，下一个迁移号为 **v9**，且仅在 P1.1 合入 v8 后才可使用。

## P0.3 Hermes profile / 插件事实

- Hermes 0.21.4；网关 `hermes-gateway-7944f2ae` 自 2026-09-29 15:59 +08 运行（Lark WS 断线后自动重建，非部署动作）。
- frugal profile：`plugins.enabled: [frugal_ingress]`、`onboarding.profile_build: off`、MCP `flight-compare` 五个工具、toolsets 仅 `mcp-flight-compare, clarify`、`FEISHU_DOMAIN=lark`、owner/chat 已绑定。即 `5849b1b` 的配置改动**已在生产**。
- `frugal_ingress` 插件文件内容 = `a30be9d`/`5849b1b` 版本（软链到 `/opt/assisthub-frugal/releases/9829c09efe90/frugal_ingress`）。
- MCP 注册日志：每次网关启动均 `registered 5 tool(s)`。
- 真实链路证据（Core 只读计数，非 tools/list）：2026-09-28 00:00 +08 一次真实入口 → `travel_ingress` 2、`travel_comparisons` 1（complete）、`travel_offers` 92、`travel_deliveries` 1、`travel_watches` 0。
- 同会话随后两处真实失败，至今未修复、未再测：
  1. 00:00:57 追问时 `compare_flights` 返回“可信 frugal 入口验证失败”（后续轮次/追问的入口凭证问题）；
  2. 00:01:01 卡片回调 `/card` 被网关判为未知斜杠命令。
  另有分页未部署（见 P0.1 未提交资产）。

结论：P1 不是“启用插件”，而是：带入未提交分页修复 + 修追问入口凭证 + 修卡片回调路由 + 真实入口复验。

## P0.4 工程 worker

本机 Codex CLI `0.158.0-alpha.2.1`，ChatGPT 登录，`codex exec` 支持 `-m/-s/-C/--json/-o`。型号按用户本机工程配置选定（记录在私有笔记，不写入产品文档）；每包按需指定 reasoning，不默认 high。

## 选定施工基线

- 集成分支 `area/mimi-upgrade`，工作树 `.worktrees/mimi-upgrade`，起点 `b981889`（origin/main）。
- P1 在此分支合入 area/frugal 独有提交 + 未提交分页补丁；P2、P8 在 P1.1（v8 合入）之后从同一分支继续，避免各自再分叉 schema。
- `area/frugal` 分支与工作树保持原样，不删除、不改写。

## 回滚

本包仅新增本文件。回滚 = revert 本提交。
