# AssistHub 数据库迁至 VPS 本地 Postgres — 设计

> **状态：已被 v4.0 基准包收编，部分内容已过时（2026-09-16 当日）。**
>
> 本 spec 写于用户提供 `AssistHub_RuncaiHub_Architecture_v4.0` 基准包**之前**。方向（自建 PostgreSQL）与基准包 D07 一致并已实施完成，但以下内容以新文件为准：
>
> | 本文档的内容 | 现行依据 |
> |---|---|
> | §5.3 由代码反推核心表 DDL | `docs/program/ADR-001-core-table-reconstruction.md`（裁定其与 MIGRATION_RUNBOOK §1 禁令的边界，并绑定六条强制约束） |
> | §1 事故分析、§4 部署形态 | `docs/architecture/DATA_BASELINE.json`、`REPO_MAP.md`（实测数据，本文档的数字未复核） |
> | §5「六张核心表」 | 实际为**九张**：`task_evidence` 由迁移 008 失败暴露，`sync_runs` 由运行时失败暴露 |
> | §10 实施顺序 | 已按 v4 `MIGRATION_RUNBOOK` 执行完毕 |
>
> 实施成果见 [assisthub#2](https://github.com/mor765504-gif/assisthub/pull/2)。本文档保留作为设计讨论记录，ADR-001 引用其 commit `8a8430c`。

日期：2026-09-16
状态：已批准，待实施计划
分支：`feat/local-postgres`（基于未合并的 `feat/ops-probe`）

## 1. 触发事件

2026-09-16 07:52 UTC，全系统写库失败。真实报错：

```
ERROR:  Your account or project has exceeded the compute time quota.
Upgrade your plan to increase limits.
```

排查结论（已逐条验证，非推测）：

- 主机正常：负载 0.53，内存可用 2281 MB / 3915 MB，磁盘 41%
- 网络正常：DNS 解析成功，到 Neon 5432 端口 TCP 可建立
- 不是凭据问题：`runcaihub_app` 与 `neondb_owner` 两个角色返回同一错误
- **账号级封顶，非单项目**：三个 Neon 项目（`ep-lively-river-b3hgemwe`、`ep-autumn-snow-b3a13b9g`、`ep-shy-union-b34upo4m`）全部返回相同错误
- 最后一次成功巡检 07:45 UTC，首次失败 07:52 UTC

### 为什么会烧完

Neon 免费版配额为每项目每月 100 CU-hours；按 0.25 CU 计约等于 400 小时唤醒时长。计算实例需连续空闲 5 分钟才休眠。

当前有三个每分钟触发的 timer（`assisthub-ops-probe`、`assisthub-attendance-extract`、`assisthub-shadow-discovery`）加上 90 秒一轮的签到监视器，数据库从不空闲满 5 分钟，等价于 24×7 唤醒。一个月 730 小时对 400 小时额度 —— 约在账期第 16–17 天耗尽，与事故发生日期吻合。

**结论：这不是意外故障，是计费模型与工作负载的结构性错配。** 留在 Neon 免费版则每个账期同一时间复发。

### 事故暴露的第二个问题

`sources`、`courses`、`tasks`、`assignments`、`wa_chats`、`wa_messages` 六张核心表在整个代码库中**不存在任何 `CREATE TABLE` 语句**，磁盘上也无 schema dump。它们当初直接在 Neon 上手工创建。

因此本次事故不仅是"连不上"，而是"重建不出来"。这是比配额更严重的问题。

## 2. 目标与非目标

### 目标

1. 彻底脱离 Neon，全部读写迁至 VPS 本地 Postgres，恢复全部服务
2. 使 schema 成为版本控制中的单一真相源，可从空库一条命令重建
3. 建立本地备份
4. 将数据库纳入 ops 巡检（它从外部托管变为自有服务）

### 非目标（明确排除，各自独立立项）

- 重新设计六张核心表的数据模型
- 异地备份（本地备份先行）
- RA 来源验证与启用
- Hermes 总控页签
- 历史数据迁移 —— **用户已决定放弃 Neon 中全部既有数据**

## 3. 已确认的决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 数据库位置 | VPS 本地 | 无配额、无跨网、零边际成本；现有 VPS 余量充足 |
| 安装方式 | apt `postgresql-16`，非 Docker | 数据库不应依赖 Docker 守护进程；systemd 直管；走系统安全更新；标准数据目录便于备份 |
| 历史数据 | 全部放弃 | 用户判断既有数据价值低且架构混乱 |
| 六张核心表 | 从代码忠实重建，重设计后置 | 优先恢复服务；写成迁移文件本身已消除最大隐患 |
| 迁移文件 | 合并至 `assisthub` 仓库 `db/migrations/` | 当前散落 5 个仓库共用一库，是重建失败的直接原因 |
| 本地备份 | 本次范围内 | 无备份正是本次教训 |
| 异地备份 | 后置 | 不阻塞服务恢复 |

## 4. 数据库部署形态

### 4.1 安装

Ubuntu 24.04.4 LTS，apt 候选版本 `postgresql-16 16+257build1.1`。`psql` 与 `pg_dump` 客户端已存在于主机。

数据库名 `assisthub`（不沿用 `neondb`）。

### 4.2 监听与访问控制

三层防护，任一层失效仍不致公网暴露：

1. **ufw**：不放行 5432 至公网。默认策略已是 `INPUT DROP`，当前无 5432 规则。需**显式新增**一条仅允许 docker 子网访问 5432 的规则 —— ufw 的默认 DROP 会挡掉容器到宿主机的连接。
2. **`listen_addresses`**：`127.0.0.1` 加 docker 网桥网关。**禁止 `0.0.0.0`**。
3. **`pg_hba.conf`**：仅 `127.0.0.1/32` 与 `172.16.0.0/12`，一律 `scram-sha-256`。无 `trust`，无 `md5`。

宿主机网桥现状：`docker0` 172.17.0.1/16、`br-5959d1d100a6` 172.18.0.1/16、`br-ff50da524023` 172.19.0.1/16。`assisthub-moodle` 位于 `moodle_default`（网关 172.19.0.1）；`assisthub-whatsapp` 位于 `collector_default`（当前已停机，网关需在实施时确认）。

**已知脆弱点**：compose 网络重建时网桥 IP 可能变化。实施时需将两个 compose 网络固定为显式 `ipam` 子网，或为容器配置 `extra_hosts: host.docker.internal:host-gateway` 并令 Postgres 监听对应网关。实施计划须二选一并落实，不得留作运行时偶然。

### 4.3 角色

按最小权限原样重建，密码全部新生成：

| 本地角色 | 原 Neon 角色 | 用途 |
|---|---|---|
| `assisthub_owner` | `neondb_owner` | 建表与迁移 |
| `runcaihub_app` | 同名 | 采集器与流水线写入 |
| `assisthub_query` | 同名 | 秘书 API 只读 |
| `assisthub_calendar` | 同名 | 日历订阅 |
| `assisthub_feedback` | 同名 | 反馈事件 |
| `assisthub_intelligence` | 同名 | intelligence 队列 |
| `assisthub_shadow_query` | 同名 | shadow 只读 |

密码仅写入 `/etc/runcaihub/secrets/*`，root 600，不得进入仓库、日志或任何输出。

### 4.4 资源参数

`shared_buffers=256MB`，`max_connections=60`。当前可用内存 2281 MB；各服务连接池上限之和远低于 60（ops 探针与签到流水线均为 3）。

## 5. Schema 单一真相源

### 5.1 现状

迁移文件散落于 5 个仓库，共用同一数据库：

| 文件 | 当前位置 |
|---|---|
| `001_ops_health.sql` | `ops/` |
| `002_intelligence.sql` | `intelligence-v2/migrations/` |
| `003_compute_policy.sql` | `intelligence-v2/` **（在 release 根目录，不在 migrations 内）** |
| `004_model_roles.sql` – `007_shadow_terminal.sql` | `intelligence-v2/migrations/` |
| `008_production_runtime_roles.sql` | `intelligence-production/migrations/` |
| `009_ra_registry.sql`、`010_ra_documents.sql` | 同时存在于 `intelligence-production/migrations/` 与 `ra-registry-import/migrations/` |

收拢时须对同名文件逐对比对内容；若有分歧，以当前 release 中实际被执行的版本为准，并在提交信息中记录差异。
| `011_personal_feedback.sql` | `intelligence-production/migrations/` |
| `012_attendance_codes.sql`、`013_my_attendance_codes.sql` | `attendance/migrations/` |

`002_intelligence.sql` 创建 `intelligence_schema_migrations` 跟踪表，是主线起点；`001_ops_health.sql` 属于独立的 ops 编号线。

### 5.2 目标结构

`assisthub` 仓库新增 `db/`：

```
db/
  migrations/
    000_core.sql          # 新建：六张核心表的重建 DDL
    001_ops_health.sql    # 自各仓库收拢
    002_intelligence.sql
    003_compute_policy.sql   # 归位至 migrations/
    ...
    013_my_attendance_codes.sql
  migrate.py              # 执行器：空库 → 当前状态，一条命令
  README.md
```

各子系统部署脚本不再各自执行迁移。

### 5.3 `000_core.sql` 的重建方法

**这是本项目风险最集中之处，须显式处理。**

六张表的消费方（已完整勘定）：

| 表 | 消费方 |
|---|---|
| `sources` | `app/assisthub_api.py`、`moodle/collector.mjs`、`collector/collector.mjs`、`intelligence-production/admin.py`、`calendar_feed.py` |
| `courses` | `app/assisthub_api.py`、`attendance/api/attendance_api.py`、`extractor/attendance/pipeline.py`、`query.py`、`moodle/attendance_capture.mjs` |
| `tasks` | `app/assisthub_api.py`、`admin.py`、`api_intelligence.py`、`canonical_summary.py`、`contracts.py` |
| `assignments` | `app/assisthub_api.py`、`moodle/assignment_titles.mjs`、`moodle/collector.mjs`、`calendar_feed.py` |
| `wa_chats` | `app/assisthub_api.py`、`collector/collector.mjs`、`admin.py`、`personal_feedback.py` |
| `wa_messages` | 同 `wa_chats` |

方法：

1. 穷举上述文件中触及这六张表的全部 SQL（`INSERT`、`SELECT`、`UPDATE`、`JOIN`、`ON CONFLICT`）
2. 由列的用法推导类型；由 `ON CONFLICT (...)` 推导唯一约束；由 `JOIN` 推导外键
3. 产出 `000_core.sql`，**文件头明确标注为重建产物**，并逐表注明依据来源

**正确性判据**：因无历史数据需迁移，DDL 无需与原库逐字节一致，只需满足全部消费方 SQL。验证方式为真实跑通（见 §9），不接受目视比对。

### 5.4 种子与可重建数据（已核实）

- `teaching_weeks`、`student_class_map` 由 `012_attendance_codes.sql` 内置 `INSERT` 种子创建 —— 用户选课信息不会丢失
- RA 116 条来源来自磁盘 `/opt/assisthub/ra-registry-import/baseline-<hash>.json`，经 `ra_import.py` 重新导入
- Moodle 课程与 WhatsApp 群由采集器自动发现并写入，自愈
- API token 存于 env 文件，与数据库无关

## 6. 服务切换

全部服务经环境变量读取连接串，**因此只改 env 文件内容，不改应用代码**。

含 DB URL 的 env 文件共 10 个。其中 8 个需改写：`neon-app.env`、`neon-prod.env`、`assisthub-query.env`、`intelligence-production.env`、`intelligence-shadow-query.env`、`assisthub-operations.env`（含 `CALENDAR_DATABASE_URL` 与 `FEEDBACK_DATABASE_URL`）、`intelligence-eval.env`、`intelligence-eval-query.env`。另外 2 个删除（见下）。

消费方：

| 类型 | 名称 |
|---|---|
| systemd 服务 | `assisthub-api`、`assisthub-attendance-extract`、`assisthub-ops-probe`、`assisthub-shadow-worker@1/2`、`assisthub-shadow-discovery`、`assisthub-strategy-discovery` |
| docker compose | `moodle/compose.yaml`、`collector/compose.yaml` |

env 文件将更名以反映新现实（不再是 "neon"）；原文件备份保留。

**清理**：`intelligence-eval-admin.env` 与 `neon.env` 无任何消费方（已核实），删除。

**连接串形态**：`postgresql://<role>:<pw>@127.0.0.1:5432/assisthub?sslmode=disable`（容器内改用网关地址）。本地回环不需要 TLS；`sslmode=disable` 是有意选择，非疏漏。

**可安全保留的遗留代码**：`ops/tests/test_database.py` 的 `direct_url()` 会剥离 `-pooler.`，本地 URL 上为空操作；`__main__.py` 迁移时的 `SET LOCAL search_path` 在无连接池环境下无害。两者均不需要改动。

## 7. 备份

每晚 `pg_dump` 至 `/var/backups/assisthub`，保留 14 天，systemd timer 驱动，root 600。

备份文件包含 schema 与数据。ops 巡检检查备份新鲜度（见 §8）。

异地推送为独立后续项目。**在其完成前，VPS 单点故障将导致数据全损 —— 这是本阶段已知且被接受的风险。**

## 8. 监控变更

### 8.1 新增 `postgres` 组件

数据库由外部托管变为自有服务，必须纳入巡检。检查项：

- `postgresql.service` 处于 active
- 可建立连接并执行查询
- 数据目录所在分区余量（沿用 `check_host` 的 85% / 95% 阈值）
- 最近一次备份的新鲜度（超过 26 小时判 degraded）

需在 `ops/migrations/001_ops_health.sql` 注册该组件。其余依赖数据库的组件应将 `postgres` 声明为 `depends_on`，使数据库故障时不产生重复告警（复用既有的依赖抑制机制）。

### 8.2 修复本次发现的检查缺陷

`ops/assisthub_ops/checks.py:108`：`check_attendance_watcher` 在 `status == 'ok'` 时直接判定 healthy，**未检视 `block['errors']`**。

本次事故中签到监视器 5 个抓取目标全部写库失败、`errors` 数组填满，该检查仍报 healthy。即使数据库检查未失败，此项也不会告警。

修复：`status == 'ok'` 但 `errors` 非空时，按错误比例判 degraded 或 failed。需补充回归测试，输入采用本次事故的真实 health.json 片段。

## 9. 测试与验收

### 9.1 单元与集成

各子系统现有测试套件针对本地库执行。`ops/tests/test_database.py` 现有 4 个数据库测试（当前因缺 `OPS_TEST_DATABASE_URL` 跳过）应对本地库运行。

基线：本工作树当前 64 个 ops 测试通过（4 个跳过）。

### 9.2 端到端验收判据

`000_core.sql` 的正确性由真实链路验证，不接受目视比对：

1. WhatsApp 采集器接收一条真实群消息并成功落库
2. Moodle 监视器抓取一条签到帖，经识别流水线写出 `attendance_codes` 记录
3. 秘书 API `/v1/attendance` 返回用户本人班级的码（MGW3681 T3、BTW3201 T5、MGM3782 T3、MKW1120 T10），且不含其他组
4. ops 巡检报告全部组件健康（含新增的 `postgres`）
5. shadow 队列 worker 正常取任务且无 `uncertain` 堆积
6. 日历订阅与反馈端点返回 200

### 9.3 明确不做的验证

不在生产环境人为制造数据库故障以演练告警。告警路径由 §8 的回归测试覆盖。

## 10. 实施顺序与回滚

```
装库 → 建角色 → 合并迁移并编写 000_core.sql → 空库跑通迁移
  → 逐子系统验证连接与读写 → 切换 env → 重启服务
  → 启动 WhatsApp 容器 → 端到端验收 → 启用备份与新巡检项
```

优先打通签到链路（用户最高频使用），再补 WhatsApp 与 intelligence。

**回滚**：全程不修改 Neon 侧任何配置，原 env 文件备份保留。

**必须如实记录的前提**：回滚至 Neon 是无效动作 —— Neon 本就处于停机状态。真正的安全网是本地库建设失败时系统维持现状（即继续停机），不会劣化。此处不存在传统意义的回滚路径。

## 11. 风险

| 风险 | 影响 | 处置 |
|---|---|---|
| `000_core.sql` 推导有误 | 某消费方运行时报错 | §9.2 逐条端到端验证；错误在验收阶段暴露而非上线后 |
| docker 网桥 IP 变动 | 容器连不上数据库 | §4.2 要求固定子网或 `host-gateway`，实施时必须落实 |
| VPS 单点故障 | 数据全损 | 已知并接受；异地备份为下一项目 |
| 叠加在未合并的 `feat/ops-probe` 上 | PR 依赖链复杂 | 见 §12 |
| 本地 Postgres 无人值守运维 | 磁盘满、连接耗尽等 | §8.1 新增巡检组件覆盖 |

## 12. 分支状态说明

本分支 `feat/local-postgres` 基于 `feat/ops-probe`（PR mor765504-gif/assisthub#1，**尚未合并**），因本项目需修改仅存在于该分支的 `ops/` 代码。生产环境当前运行的即为该分支代码，且已验证。

建议在本项目合并前先合并 PR #1，以避免依赖链堆叠。此决定权在用户。

## 13. 本次遗留的待办

- Healthchecks.io ping 地址仍未配置（用户待提供）
- Telegram bot token 曾出现在对话记录中，建议经 @BotFather `/revoke` 轮换
- 旧 DeepSeek key 的备份文件仍在 `/etc/runcaihub/secrets/attendance-deepseek.env.bak-20260914065026`
- `assisthub-whatsapp` 容器处于手动停止状态，须在数据库就绪后启动
