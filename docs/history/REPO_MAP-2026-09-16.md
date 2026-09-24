# REPO_MAP — 真实仓库、部署与组件定位（WP B01）

| 字段 | 值 |
|---|---|
| 工作包 | B01 |
| 观测时间 | 2026-09-16T10:13:11Z / 10:13:40Z（UTC，两次采集） |
| 观测方式 | SSH 至生产 VPS 实测 + 本地 git/gh 查询 |
| 状态 | delivered |
| 验收用例 | AT-B01 |

**证据范围与限制**：本文件所有运行时字段为本轮实测，未沿用任何历史数值。数据库内部状态（schema、行数、队列水位）**无法取得**，原因见 [DATA_BASELINE.json](DATA_BASELINE.json)，相关字段一律标 `unknown`。未输出任何凭据、会话内容或密钥值。

---

## 1. 关键状态摘要

**生产系统当前处于部分停机状态。** 2026-09-16T07:52Z 起全部数据库读写失败，根因为 Neon 账号级计算配额耗尽（非本 VPS 故障）。

| 组件 | 状态（10:13Z 实测） |
|---|---|
| `assisthub-api` | active/running，但 `/health` 返回 503（DB 检查不通过） |
| `assisthub-attendance-extract` | failed |
| `assisthub-ops-probe` | failed |
| `assisthub-shadow-discovery` | failed |
| `assisthub-api-healthcheck` | failed |
| `assisthub-shadow-worker@1` / `@2` | activating/auto-restart（重启计数 38+） |
| `assisthub-strategy-discovery` | inactive/dead（日调度，尚未到点） |
| `assisthub-moodle`（容器） | Up 13 hours (healthy)，抓取正常但写库全失败 |
| `assisthub-whatsapp`（容器） | Exited (143)，**2026-09-16 约 08:04Z 由本次运维手动停止**，以避免消息被 ack 后丢弃 |

---

## 2. 代码仓库

| 仓库 | 分支 | HEAD | 说明 |
|---|---|---|---|
| `mor765504-gif/assisthub` | `main` | `62d20c4` | 伞仓库；含 submodule `attendance` |
| | `feat/ops-probe` | `07681a9` | **PR #1 OPEN，未合并**；`ops/` 仅存在于此分支；生产运行的即为此分支代码 |
| | `feat/local-postgres` | `8a8430c` | 本地 Postgres 迁移设计（基于 `feat/ops-probe`） |
| | `feat/v4-baseline` | `62d20c4` | 本工作包所在分支 |
| `mor765504-gif/assisthub-attendance` | `main` | `baafa8e` | |
| | `feat/attendance-realtime` | `af34bcd` | **PR #1 OPEN，未合并**；生产运行的即为此分支代码 |

**两个仓库的生产代码均运行在未合并分支上。** 这是既有事实，非本轮引入。

### 未决 PR

- [mor765504-gif/assisthub#1](https://github.com/mor765504-gif/assisthub/pull/1) — Ops probe phase 0
- [mor765504-gif/assisthub-attendance#1](https://github.com/mor765504-gif/assisthub-attendance/pull/1) — Realtime attendance Phase A

---

## 3. 主机与运行时（实测）

| 项 | 值 |
|---|---|
| 主机 | `23.27.96.243`，SSH 端口 2222 |
| 系统 | Ubuntu 24.04.4 LTS，kernel 6.8.0-138-generic |
| CPU / 内存 | 2 核 / 3915 MB（已用 1612 MB，可用 **2303 MB**） |
| 根分区 | 30128 MB，已用 11605 MB，可用 **16971 MB**（41%） |
| 负载 | 0.50 / 0.35 / 0.35 |
| 运行时长 | 1 周 6 天 |
| 默认路由 | `23.27.96.1` via `eth0` |
| 磁盘占用 | `/var/lib/assisthub` 1.2G，`/var/lib/docker` 2.8G，`/opt/assisthub` 76M |

### PostgreSQL 现状

| 项 | 值 |
|---|---|
| 已安装 | **仅客户端**：`postgresql-client-16` 16.15-0ubuntu0.24.04.1 |
| 服务端 | **未安装**（`postgresql` systemd unit 数量为 0） |
| apt 候选版本 | `postgresql-16` 16.15-0ubuntu0.24.04.1 |

`pg_dump` / `psql` 客户端版本 16.15，与目标服务端主版本一致。

### 反向代理

Caddy 监听 80/443。公网路径 `https://23-27-96-23.sslip.io/assisthub/*` → `reverse_proxy 127.0.0.1:8787`。**秘书 GPT 经由此路径访问，不直连数据库。**

### 防火墙

ufw active，默认 `INPUT DROP`。已放行：22、80、443、8443(tcp/udp)、51820/udp、8444。**5432 未放行。**

---

## 4. 组件与连接引用

### systemd 服务 → 环境文件

| 单元 | 环境文件 |
|---|---|
| `assisthub-api.service` | `neon-app.env`、`assisthub-query.env`、`assisthub-api.env` |
| ↳ drop-in `shadow.conf` | `intelligence-shadow-query.env`、`assisthub-operations.env` |
| ↳ drop-in `ai-egress.conf` | `assisthub-ai-proxy.env` |
| ↳ drop-in `zz-attendance.conf` | 覆盖 ExecStart 至 `attendance/current/api/attendance_api.py` |
| `assisthub-attendance-extract.service` | `attendance-deepseek.env`、`neon-app.env` |
| `assisthub-ops-probe.service` | `neon-app.env`、`ops-alerts.env` |
| `assisthub-shadow-discovery.service` | `intelligence-production.env` |
| `assisthub-shadow-worker@.service` | `intelligence-production.env`、`intelligence-model.env`、`assisthub-ai-proxy.env`、`intelligence-runtime.env` |
| `assisthub-strategy-discovery.service` | `intelligence-production.env` |

### 容器 → 环境文件

| compose | 环境文件 |
|---|---|
| `/opt/assisthub/moodle/compose.yaml` | `neon-app.env` |
| `/opt/assisthub/collector/compose.yaml` | `neon-app.env`、`whatsapp-collector.env` |

### systemd timer（全部指向数据库消费者）

| Timer | 周期 |
|---|---|
| `assisthub-ops-probe.timer` | 1 min |
| `assisthub-attendance-extract.timer` | 1 min |
| `assisthub-shadow-discovery.timer` | 1 min |
| `assisthub-api-healthcheck.timer` | 5 min |
| `assisthub-strategy-discovery.timer` | 每日 08:00 MYT |

cron：`/etc/cron.d/` 仅有系统自带 `e2scrub_all`、`sysstat`；root crontab 为空。**所有调度经 systemd timer。**

### 当前 release symlink

| 路径 | 指向 |
|---|---|
| `/opt/assisthub/attendance/current` | `af34bcd5f8112916` |
| `/opt/assisthub/intelligence-production/current` | `59b4a96bda207155` |
| `/opt/assisthub/intelligence-v2/current` | `72ee25fc03747995` |
| `/opt/assisthub/ops/current` | `3ddbd5011400e1d1` |

---

## 5. 凭据与会话目录权限（实测）

| 路径 | 权限 | 属主 | 评估 |
|---|---|---|---|
| `/etc/runcaihub/secrets` | `drwx------` | root:root | 合规；目录内非 600 文件数 = **0** |
| `/var/lib/assisthub/moodle/profile` | `drwx------` | — | 合规（19 项） |
| `/var/lib/assisthub/moodle` | `drwxr-xr-x` | — | 上级目录可读，但 profile 本身已封闭 |
| `/var/lib/assisthub/whatsapp` | `drwx------` | runcaiadmin | 合规 |
| `/var/lib/assisthub/whatsapp/auth` | **`drwxr-xr-x`** | runcaiadmin | **不合规 — 见下** |

### 🔴 B01-F01 安全发现：WhatsApp 会话凭据目录权限过宽

`/var/lib/assisthub/whatsapp/auth`（323 个文件）为 `drwxr-xr-x`，**本机任意用户可读**。该目录存放 Baileys 多设备会话密钥，读取即可冒用该 WhatsApp 账号。

上级目录 `/var/lib/assisthub/whatsapp` 为 `drwx------`，构成一层遮挡，但这是巧合而非设计——任何使上级放宽的改动都会立即暴露凭据。

**缓解措施**：改为 `drwx------`（`chmod 700`）。属于修复性变更，需在维护窗口执行并验证容器仍可读写会话。**本工作包为只读，未执行。**

已登记为独立发现，待分配工作包。

---

## 6. 数据库客户端角色（来自配置，非来自源库）

以下角色名取自环境文件中的连接串（仅解析用户名字段，**未读取亦未输出口令**）。角色在源库中的实际存在性、权限与 RLS 配置 **unknown**（源库不可读）。

| 角色 | 出现于 |
|---|---|
| `neondb_owner` | `neon-prod.env`、`intelligence-eval-admin.env`、`neon.env` |
| `runcaihub_app` | `neon-app.env` |
| `assisthub_query` | `assisthub-query.env`、`intelligence-eval-query.env` |
| `assisthub_intelligence` | `intelligence-production.env` |
| `assisthub_shadow_query` | `intelligence-shadow-query.env` |
| `assisthub_calendar` | `assisthub-operations.env` |
| `assisthub_feedback` | `assisthub-operations.env` |

### 无消费方的遗留配置

`neon.env`（endpoint `ep-shy-union-b34upo4m`）与 `intelligence-eval-admin.env`（endpoint `ep-autumn-snow-b3a13b9g`）**未被任何 unit 或容器引用**（已全量 grep 确认）。属清理候选。

---

## 7. 备份能力（实测）

| 项 | 值 |
|---|---|
| `/var/backups/assisthub` | **不存在** |
| restic | **未安装** |
| 备份 cron / timer | **无** |
| 本机数据库导出文件 | **全盘搜索结果为 0** |

**当前不存在任何形式的数据库备份。** 这是本次事故从"服务中断"升级为"数据不可恢复"的直接原因。

---

## 8. 标记为 unknown 的字段

以下字段因源库不可读而无证据，**不得由历史对话或旧文档填充**：

- 源 PostgreSQL 版本、扩展列表、RLS 策略、函数、sequence 当前值、large object
- 实际 schema 定义与表清单（部分可由迁移文件推知，但无法证实与生产一致）
- 全部表行数
- 队列水位（`ai_shadow_queue` pending/running/uncertain、`attendance_assets` backlog）
- 数据库物理大小与增长率
- 最近一次成功写入时间（仅知最后一次成功巡检为 07:45Z）

---

## 9. 交付证据

| 项 | 内容 |
|---|---|
| 执行命令 | SSH 实测脚本（`/tmp/b01b.sh`）；本地 `git` / `gh` 查询 |
| 执行结果 | 本文件全部非 unknown 字段 |
| 范围限制 | 见文首及第 8 节 |
| 独立审查 | **未执行** — 本轮无独立 reviewer，不声称已通过独立审查 |

## 10. 本工作包产生的后续项

| 编号 | 内容 | 建议归属 |
|---|---|---|
| B01-F01 | WhatsApp 会话目录权限收紧至 700 | 待分配 |
| B01-F02 | 两个无消费方的遗留 env 文件清理 | 并入数据库切换工作包 |
| B01-F03 | 两个仓库的生产代码均运行于未合并分支 | 待用户决定合并时机 |
| B01-F04 | 无任何数据库备份 | 已在 v4 MIGRATION_RUNBOOK §7 覆盖 |
