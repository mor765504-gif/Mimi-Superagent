# B01 — 实际仓库与服务映射

本表由 2026-09-06 的文件读取、SSH/systemd、Docker 和 SHA-256 检查产生。应用的 canonical Git 仓库仍未确立。

## 本地来源

| 简称 | 真实路径 | 定位 |
|---|---|---|
| OLD | `/Users/run176504/Documents/Codex/2026-09-02/https-chatgpt-com-share-6a97e618-1438` | 网络地基 Git 仓库，应用文件未跟踪；保留 dirty state |
| MIRROR | `/Users/run176504/Documents/Codex/2026-09-05/files-mentioned-by-the-user-assisthub/work/server-source` | 123 文件的较新应用镜像，含测试和 002–011 迁移；不是 Git checkout |
| V1 | `/Users/run176504/Documents/Codex/2026-09-05/ji-xv/outputs/assisthub-intelligence-v1` | 较旧的隔离 Intelligence v1 包，不能替换当前生产 |

## 运行组件

| 组件 | 实际运行来源 | 本地映射/证据 |
|---|---|---|
| API | `assisthub-api.service` → `/opt/assisthub/intelligence-production/releases/c768b34d3310f674/api_with_shadow.py` | 对应 MIRROR/intelligence-eval/api_with_shadow.py；其 app/ 两文件对应 MIRROR/app/ |
| 课程发现 | shadow-discovery timer/service → release `b32b23d53bd4af3c` / shadow_daemon.py | 与 MIRROR 有六个已记录差异；不得直接替代 |
| 影子 worker 1/2 | `assisthub-shadow-worker@1/2.service` → release `59b4a96bda207155` | 当前均 active/running |
| 策略发现 | strategy-discovery timer/service → release `59b4a96bda207155` / strategy_discover.py | timer active/waiting |
| WhatsApp | Docker `assisthub-whatsapp`，Node v22.23.2，`/app/collector.mjs` | 精确匹配 OLD/collector/collector.mjs；不含本地 health_state.mjs |
| Moodle | Docker `assisthub-moodle`，Node v22.18.0，`/app/collector.mjs` 与 assignment_titles.mjs | 精确匹配 MIRROR/moodle/ 同名文件 |
| PostgreSQL | 运行 API 的现有查询连接；PostgreSQL 18.6 | database-catalog.json；未导出连接串 |
| Hermes | `/Users/run176504/.hermes/hermes-agent` | git `089bb32886c8c18f7fa20182c7bf8826d6935ac5`；venv launcher help 成功 |

## 源码链路

WhatsApp：`messages.upsert` → `storeMessage` → JID allowlist 检查 → source/chat upsert → `wa_messages`（external ID 冲突忽略）→ COMMIT → 旧版 health 写入。当前 collector 仅保存文本/媒体元数据，不构成 normalized immutable source_event/source_asset。

Moodle：`scrape` → 持久 Playwright context → assignmentLinks / assignmentPageTitle → `saveSnapshot` → sources / sync_runs / courses / assignments → COMMIT。当前路径抓取课程/作业/日期/提交状态；不能凭此认定 inline image 和 DOCX table 已保存/提取。

影子阶段：`source_batches.read_course_batches` 与发现程序 → `ShadowQueue` → leased job → `shadow_daemon.run_one` → ledger/count/transport → validation → `ShadowStore` → `ai_shadow_results`。实际服务分别固定在上述发布版本；此图是逻辑路径，不表示各版本文件一致。

读取：已有 HTTP brief → `api_with_shadow.brief` → 原始命名 brief + shadow_brief + ra_brief / calendar → 紧凑响应。新 R0 APIs、get_attendance 与完整 current projections 尚无验收证据。

样本 ID 和源时间见 shadow-metrics.json；未保存消息正文或模型结果文本。逐样本 queue/result lineage 尚需补证，因此 B04/B05 不是已完成的端到端追踪验收。

测试：MIRROR/intelligence-eval/tests/（本轮 333 项发现、58 DB gated skip）；MIRROR/collector/health_state.test.mjs（7 项，只对未部署 helper）；MIRROR/moodle/assignment_titles.test.mjs（4 项，与生产 helper 哈希相符）。

生产 rollback manifest 的文件名已见于 runtime-metadata.json，尚未核对内容或演练。不能把本地 Git HEAD 或源码 hash 清单叫作生产恢复点。
