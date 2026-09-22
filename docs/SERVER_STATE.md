# Production server state

Observed 2026-09-22T09:50Z (read-only snapshot); Lean release and Lark delivery rows updated 2026-09-22T15:20Z after the daily-brief deployment. Re-observe before acting on it; this file does not update itself.

## Host

| | |
|---|---|
| Provider / region | Evoxt, Hong Kong (`rundong-cai-xuez-01.evoxt.com`) |
| Public IPv4 | `23.27.96.243` (was `23.27.96.23` before; old references are history) |
| SSH | port `2222`, key auth |
| OS | Ubuntu 24.04, 2 vCPU, 4 GB RAM (≈2.2 GB available), 30 GB disk (49% used) |
| Python / SQLite (system) | 3.12.3 / 3.45.1 — affected by the SQLite WAL-reset bug, so Core runs `journal_mode=DELETE` |

## Services

| Service | State | Release / notes |
|---|---|---|
| `assisthub-core` | active | `/opt/assisthub-lean/releases/0d66b9daa09a` (main after PR #14; previous `51690bfcaf25`, `f65ffbb6460b` kept for rollback); user `assisthub-core`; DB `/var/lib/assisthub-core/core.db`; socket `/run/assisthub-core/core.sock` (0660, group `assisthub-core`) |
| `assisthub-drain` | active | same release; drains `/var/spool/assisthub/{moodle,attendance}` (setgid 2770, group `assisthub-core`) |
| `assisthub-ops-bridge.timer` | active | every minute, legacy ops probe health (PostgreSQL) → Core `component_health` |
| `assisthub-lark-brief.timer` | active | daily brief (`get_brief`) to the Lark private chat at 08:00 Asia/Shanghai, `Persistent=true`; first scheduled run 2026-09-23 08:00 +08. A 【测试】 brief was sent 2026-09-22 23:15 +08 and read back through the Lark API (interactive card, same chat, not deleted) |
| `assisthub-lark-status.timer` | active | status card every 5 min: current card sent 23:15 +08 and updated in place by the next run; pushes only on degradation/recovery. Both units run as `assisthub` with `/etc/assisthub-core/lark.env` (root:assisthub 0640, Lark app credentials copied server-side from Hermes) and state in `/var/lib/assisthub-lark/state.json` |
| `hermes-gateway-7944f2ae` | active | Hermes v0.21.4, user `hermes`, Lark (`FEISHU_DOMAIN=lark`, websocket), DM pairing (1 approved user), model `deepseek-flash`. Feishu toolsets: `todo, memory, clarify, session_search, search, mcp-assisthub-core` (no terminal/file/code/browser). Persona: `SOUL.md` from `deploy/hermes/`; Feishu reasoning block off. Maintained from the Mac Hermes Desktop app via an SSH connection as `hermes@…:2222` (Mac key in `/home/hermes/.ssh/authorized_keys`; dashboard pre-built, started on demand on 127.0.0.1 only) |
| `assisthub-moodle` (docker) | healthy | spool on (`/spool` → `/var/spool/assisthub`, `group_add 984`); 1 GiB limit, OOM-killed once on 2026-09-22 |
| `assisthub-attendance-extract.timer` | active | `/opt/assisthub/attendance/releases/c3e2c6b249112274`; spool on; writes local PostgreSQL (`db-app.env`) |
| `assisthub-api` | active | legacy API on 127.0.0.1:8787 (attendance API wrapper); Core reads `get_attendance` (and the brief's attendance section) through it |
| `assisthub-shadow-worker@1/2` | active | DeepSeek release `0a95405a1126209c` |
| `assisthub-ops-probe.timer` | active | `/opt/assisthub/ops/releases/da6c76734783d8eb` |
| `assisthub-pg-backup.timer` | active | |
| `assisthub-whatsapp` (docker) | **stopped** | stopped on purpose 2026-09-22 (restart policy `no`; ops `desired_state=disabled`, so no alerts). Container, image and auth data kept. |
| `runcaihub-healthcheck` | **failed** | network health check (VPN side), not investigated yet |

## Known gaps seen during the brief deployment

- Core `usage_ledger` has no rows: legacy DeepSeek callers record only in PostgreSQL, so the brief reports AI spend as unknown.
- Hermes gateway restarted 2026-09-22 23:16 +08 to load `get_brief` over MCP; tools listed: `get_ai_cost, get_attendance, get_brief, get_source_health, get_system_overview`.

## Core contents at snapshot

- `source_events`: attendance 352 (backfilled S2 2026 codes), moodle 24 assignments.
- `component_health`: 12 healthy, 2 not_applicable (WhatsApp disabled).

## Why WhatsApp is off

The Baileys collector hits a media-ack `stream:error` / `Timed Out` roughly every 50 minutes and relies on Docker `unless-stopped` to recover, which accumulated 1,564 container restarts since 2026-09-16. Baileys also acknowledges messages before the application persists them, so messages can be lost between restarts. Re-enable only after the collector reconnects in-process and persists (or spools) before acknowledging.

## Secrets (locations only)

- Legacy services: `/etc/runcaihub/secrets/*.env`.
- Core: `/etc/assisthub-core/core.env` (root:assisthub-core 0640; legacy query token copied from `assisthub-api.env`).
- Hermes: `/home/hermes/.hermes/.env` and `auth.json` (Lark app credentials, DeepSeek key).
- VPN subscription links: on the server only.
