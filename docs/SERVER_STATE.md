# Production server state

Observed 2026-09-22T09:50Z (read-only snapshot); Lean release, Lark delivery, usage-bridge, task, waiting, scheduling, approval and upkeep rows updated 2026-09-23T02:30Z; Google rows updated 2026-09-23T08:30Z. Re-observe before acting on it; this file does not update itself.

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
| `assisthub-core` | active | **Release `e7a01cac207c`, schema v7 (context registry) since 2026-09-23 15:50 +08**: pre-v7 snapshot `/var/lib/assisthub-core/backups/pre-v7-20260923T0750Z`, integrity ok, every existing table's row count unchanged, `get_context` answers. Previous release `02bde8b9ce28` kept. Earlier notes: `/opt/assisthub-lean/releases/b2369a9c2df1` (2026-09-23T03:35Z, PR #44: Gmail/Drive readers, `get_inbox`; Core and Hermes gateway restarted), main after PR #38 ( schema v6, `action_requests` carrying payload/receipt, migrated 2026-09-23 06:45 +08 with row counts unchanged and integrity ok; snapshots under `/var/lib/assisthub-core/backups/pre-v3|v4|v5|v6-*`; earlier releases kept); user `assisthub-core`; DB `/var/lib/assisthub-core/core.db`; socket `/run/assisthub-core/core.sock` (0660, group `assisthub-core`) |
| `assisthub-drain` | active | same release; drains `/var/spool/assisthub/{moodle,attendance}` (setgid 2770, group `assisthub-core`) |
| `assisthub-ops-bridge.timer` | active | every minute, legacy ops probe health (PostgreSQL) → Core `component_health` |
| `assisthub-secretary-tick.timer` | active | every 30 min: `sync_source_tasks` then `plan_schedule`. First run projected 6 unsubmitted Moodle assignments into tasks and planned 6 blocks; after the lead-time fix (PR #28) it superseded those and kept 2 (work due 4–5 weeks out no longer starts today). Since PR #30 it also runs `sync_source_events` (0 classes: every stored code is verified but its class date is in the past) and, since PR #32, `sync_timetable`. The first timetable run projected 72 classes from 44 patterns — the codes cover every group — so PR #33 restricted it to the user's own groups, the 72 were cancelled through `cancel_event`, and PR #34's `rebuild` restored the correct 8 (4 courses, 2 weeks). Spot-checked: BTW3201 T5 and MGW3681 T3 each appear on Wednesday 8 times in history, matching the projection |
| `assisthub-gcal-projection.timer` | **enabled** (every 15 min) | Google Calendar projection. Authorized 2026-09-23 through an Internal Monash OAuth client (GCP project `cultivated-age-509502-h9`) with one consent for Calendar, Gmail (modify) and Drive (PR #40). Credentials `/etc/assisthub-core/gcal-credentials.json` and `gcal.env` are root:assisthub 0640; dedicated calendar 「秘书（AssistHub）」. First `--apply` created 11 events with clean readback; the second pass was 11 unchanged. |
| `assisthub-google-sources.timer` | **enabled** (every 15 min) | Read-only Gmail and Drive readers (PR #44), same credentials. First pass 2026-09-23: gmail 13 accepted, drive 2 accepted. `get_inbox` answers over Core and is listed by Hermes's MCP server; the brief carries 📧 邮件 and 📁 Drive sections and is `ok` with no coverage gaps. |
| Hermes `google-workspace` skill | **authorized 2026-09-23, patched** | Hermes's own bundled skill reads Gmail, Calendar, Drive, Docs, Sheets and Contacts on demand. Token `/home/hermes/.hermes/google_token.json` (own consent, same Internal client; Docs, Sheets and People APIs enabled). Local patch `deploy/hermes/patch_google_workspace_skill.py` (nested MIME bodies, attachment list, `gmail attachment` via `pdftotext`; `poppler-utils` installed). Backup of the unpatched skill: `/root/google-workspace.skill.bak-20260923`. End-to-end check: Hermes answered the CUHK/Yonsei timeline question from full mail bodies and a PDF attachment. |
| `assisthub-mail-watch.service` | **stopped and disabled** | Batch reading of every mail by DeepSeek, withdrawn (reading is on demand through the skill). It had read 289 mails (about $0.06). Their `email_extract` rows stay in Core and `sync_email_items` applies them in the secretary tick. |
| `assisthub-usage-pg.timer`, `assisthub-usage-hermes.timer` | active | every 10 min, legacy `ai_model_usage` (as `assisthub`) and Hermes `session_model_usage` growth (as `hermes`, counters in `/var/lib/assisthub-usage-hermes/`) → Core `usage_ledger`. Backfill 2026-09-22: 51 legacy rows (16–17 Sep) + 14 Hermes records; month total $0.0578, all "estimated" (DeepSeek prices unconfirmed; Hermes's own estimate for its share is $0.0196 vs Core's $0.0276) |
| `assisthub-lark-brief.timer` | active | daily brief (`get_brief`) to the Lark private chat at 08:00 Asia/Shanghai, `Persistent=true`; first scheduled run 2026-09-23 08:00 +08. A 【测试】 brief was sent 2026-09-22 23:15 +08 and read back through the Lark API (interactive card, same chat, not deleted) |
| `assisthub-lark-status.timer` | active | status card every 5 min: current card sent 23:15 +08 and updated in place by the next run; pushes only on degradation/recovery. Both units run as `assisthub` with `/etc/assisthub-core/lark.env` (root:assisthub 0640, Lark app credentials copied server-side from Hermes) and state in `/var/lib/assisthub-lark/state.json` |
| `assisthub-share-intake` | active | Deployed 2026-09-23 15:51 +08 from release `e7a01cac207c` (PR #49). One daemon, User assisthub / Group assisthub-core: socket `/run/assisthub-share-intake/intake.sock` (0660, Hermes reaches it), download HTTP on 127.0.0.1:8791, hourly GC, state `/var/lib/assisthub-share-intake` (0700). Env `/etc/assisthub-core/share-intake.env` (root:assisthub 0640; signing secret generated on the server; `SHARE_INTAKE_MODEL=deepseek-flash`). chatgpt.com refuses this host (Cloudflare 403 from HK), so fetches go through the existing TW HTTP proxy from `tw-proxy.env`. The main sing-box was not touched. That proxy timed out on 1 of 5 probes and on the first live create. Caddy: `handle /share-intake/download/*` → 127.0.0.1:8791 (Caddyfile backup `Caddyfile.before-share-intake-*`). Live check: a public share → 10 KB snapshot, both cards delivered, public download 200 attachment with matching sha256, tampered signature 403, analysis `empty` (correct for that essay), ledger row `share_intake` estimated $0.00028, health `share-intake` healthy. Not yet exercised live: a real button click through Hermes's `card` skill, or a confirm that writes Core. |
| `assisthub-ai-daily.timer` | active | 橘鸦AI早报 push to the separate 「AI日报」 Lark bot (app `cli_aa39f54405b8de15`, visible to the user only), ticks :20/:50 09:50–13:50 Asia/Shanghai, one card per day. Code runs from its own path `/opt/assisthub-ai-daily/releases/<commit>` (not the Lean release). Env `/etc/assisthub-core/ai-daily.env` (root:assisthub 0640), state `/var/lib/assisthub-ai-daily/`. Enabled 2026-09-23 12:08 +08 after two 【测试】 cards were confirmed on the phone. |
| Hermes profile `ai-daily` | running | Served by the same multiplexed Hermes gateway; own Lark app (websocket), DM pairing (1 approved user), model `deepseek-flash`, toolsets `mcp-ai-daily, clarify` only (no Core). SOUL from `deploy/hermes/ai-daily/`. |
| `hermes-gateway-7944f2ae` | active | Restarted 2026-09-23 15:53 +08: MCP `share-intake` (3 tools) added and `mcp-share-intake` in the feishu toolsets (config backup `config.yaml.bak-share-intake-*`); skills `assisthub/share-intake` and `assisthub/card` installed; Core MCP now also lists get_context / upsert_context / close_context. The secretary app already had `card.action.trigger` subscribed over the long connection. Hermes v0.21.4, user `hermes`, Lark (`FEISHU_DOMAIN=lark`, websocket), DM pairing (1 approved user), model `deepseek-flash`. Feishu toolsets: `todo, memory, clarify, session_search, search, mcp-assisthub-core` (no terminal/file/code/browser). Persona: `SOUL.md` from `deploy/hermes/`; Feishu reasoning block off. Maintained from the Mac Hermes Desktop app via an SSH connection as `hermes@…:2222` (Mac key in `/home/hermes/.ssh/authorized_keys`; dashboard pre-built, started on demand on 127.0.0.1 only) |
| `assisthub-moodle` (docker) | healthy | spool on (`/spool` → `/var/spool/assisthub`, `group_add 984`); 1 GiB limit, OOM-killed once on 2026-09-22 |
| `assisthub-attendance-extract.timer` | active | `/opt/assisthub/attendance/releases/c3e2c6b249112274`; spool on; writes local PostgreSQL (`db-app.env`) |
| `assisthub-api` | active | legacy API on 127.0.0.1:8787 (attendance API wrapper); Core reads `get_attendance` (and the brief's attendance section) through it |
| `assisthub-shadow-worker@1/2` | active | DeepSeek release `0a95405a1126209c` |
| `assisthub-ops-probe.timer` | active | `/opt/assisthub/ops/releases/da6c76734783d8eb` |
| `assisthub-pg-backup.timer` | active | |
| `assisthub-whatsapp` (docker) | **stopped** | stopped on purpose 2026-09-22 (restart policy `no`; ops `desired_state=disabled`, so no alerts). Container, image and auth data kept. |
| `runcaihub-healthcheck` | **failed** | network health check (VPN side), not investigated yet |

## Known gaps seen during the brief deployment

- Resolved the same evening: Core `usage_ledger` was empty (legacy DeepSeek callers recorded only in PostgreSQL); the usage bridge now feeds it.
- Hermes gateway restarted 2026-09-22 23:35 +08 for the task tools; MCP lists `complete_task, get_ai_cost, get_attendance, get_brief, get_source_health, get_system_overview, get_tasks, record_task, reschedule_task, snooze`. A 【部署自检】 task was recorded through MCP and completed. After the v4 deploy the Hermes gateway was restarted again (2026-09-23 05:42 +08) for `get_waiting`, `record_waiting` and `update_waiting`; a self-check waiting item confirmed that `received` keeps an item open and only `done` closes it. After the v5 deploy a self-check task was planned into a 09:00–10:00 +08 block inside the declared window and cleaned up. After the v6 deploy (2026-09-23 06:47 +08) MCP lists 23 tools; a self-check approval chain confirmed that execution before approval is refused, that a move applies and leaves a receipt, and that a follow-up draft refuses to execute (no send path) and stays approved. All self-check proposals were withdrawn with `cancel_action`; Core currently holds no pending or approved actions.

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
