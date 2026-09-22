# AssistHub (RunCaiHub) — AI secretary system

> **Current direction (approved 2026-09-22):** daily entry moves to **Feishu → Hermes**. AssistHub becomes a thin business backend with a **single-writer SQLite Lean Core**, named tools, deterministic scheduling/permissions, necessary file-backed evidence, and external projections such as Google Calendar. ChatGPT is not a runtime dependency.
>
> Target design: [docs/architecture/LEAN_CORE.md](docs/architecture/LEAN_CORE.md)  
> Current execution entry: [docs/program/NEXT.md](docs/program/NEXT.md)
>
> **Live since 2026-09-22:** Feishu (Lark) → Hermes → AssistHub named tools → SQLite Lean Core is running on the VPS for read-only tools (`get_attendance`, `get_source_health`, `get_system_overview`, `get_ai_cost`); Moodle and attendance collectors feed the Core through the spool. Google writeback and the full secretary loop are not deployed yet. Current production state: [docs/SERVER_STATE.md](docs/SERVER_STATE.md). PostgreSQL remains the primary store for the legacy services.

## Repository layout (monorepo since 2026-09-22)

| Path | Contents |
|---|---|
| `core/` | Lean Core: frozen contracts, SQLite single writer, socket server, named tools, usage ledger, MCP server for Hermes |
| `adapters/` | Durable spool, collector mappings, drain daemon, ops-probe → Core health bridge |
| `deploy/systemd/` | Units for Core, drain and ops bridge, as deployed |
| `attendance/` | Sign-in code pipeline (Moodle collector, extractor, API); imported from `assisthub-attendance` with history |
| `infra/` | Hong Kong exit node / VPN architecture and runbooks; imported from `runcaihub-infra` with history (live subscription links stay on the server, never in Git) |
| `ops/` | Deterministic ops probe (legacy PostgreSQL) |
| `bridge/`, `db/`, `vps/`, `docs/` | DeepSeek bridge, legacy PostgreSQL schema/migrations, 2026-09-14 VPS snapshot, design docs |

Tests: `cd core && python3 -m unittest discover -s tests -t .` · `PYTHONPATH=core:. python3 -m unittest discover -s adapters -t .` · `cd attendance/extractor && python3 -m unittest discover -s tests` · `node --test attendance/moodle/*.test.mjs`

## Repository status

- `main` preserves the known production/history baseline.
- Draft PR #5 preserves unfinished v4 contracts, identity/evidence and PostgreSQL persistence work; the PostgreSQL persistence direction is frozen pending Lean Core implementation.
- Existing WhatsApp, Moodle, Attendance, DeepSeek and Ops logic should be reused where still valid.
- Historical docs and evidence are references, not the next work queue.
- The original **AH-001…AH-112 capability set is the complete product-delivery baseline**, not a backlog that may be silently trimmed. Source of the original wording: `docs/v4-architecture/CAPABILITY_COVERAGE.md`.
- User-approved revisions are recorded explicitly rather than rewriting history: AH-037 RA opportunity monitoring is retired; the daily runtime entry originally centered on ChatGPT is revised to Feishu → Hermes, with ChatGPT no longer a runtime dependency.
- Every other confirmed capability remains in scope. A capability may be delivered in increments, but “not in the current slice” does not mean “optional” or “dropped”.

## Historical snapshot — exported 2026-09-14


A full snapshot of the private AI secretary running on the VPS (now `23.27.96.243`; `23.27.96.23` at export time), exported on 2026-09-14.
It contains application code, systemd units, the database schema, and design documents. **It contains no keys, sessions, or data.**

## System architecture

```
                 ┌────────────── Sources ──────────────┐
WhatsApp (Baileys) ─ docker assisthub-whatsapp ─┐
Moodle (Playwright, 15 min) ─ docker assisthub-moodle ─┤──► Neon PostgreSQL (fact source)
  └─ attendance capture (sign-in code evidence) ──────┘         │
                                                               │
systemd timers / workers (Python, /opt/assisthub/intelligence-production/releases/<hash>)
  ├─ assisthub-shadow-discovery.timer     every minute: discover new sources (no model calls)
  ├─ assisthub-shadow-worker@1/2          background understanding (model: gpt-5.6-luna/terra/sol)
  ├─ assisthub-strategy-discovery.timer   daily strategy input
  ├─ assisthub-attendance-extract.timer   every 1 min: sign-in code image recognition (DeepSeek, two-read consensus)
  └─ assisthub-ops-probe.timer            every 1 min: health + incidents → Neon ops_*, Telegram alerts (no model calls)
                                                               │
assisthub-api.service (127.0.0.1:8787, fronted by Caddy)       ▼
  /v1/secretary/brief · /v1/attendance · /v1/calendar/* · /v1/feedback · /openapi.json
                                                               │
                                                     GPT Action / Secretary
```

## Directory layout

| Path | Contents |
|---|---|
| `vps/opt-assisthub/app/` | Original secretary API (`assisthub_api.py`: brief, OpenAPI, bearer auth) |
| `vps/opt-assisthub/collector/` | WhatsApp collector (Node, Baileys, read-only) |
| `vps/opt-assisthub/moodle/` | Moodle collector (Playwright persistent login + attendance capture) |
| `vps/opt-assisthub/intelligence-eval/` | Intelligence development/evaluation tree (provider, compute_policy, migrations, tests) |
| `vps/opt-assisthub/intelligence-production/releases/<hash>/` | Immutable production releases; each systemd unit pins its own release |
| `vps/opt-assisthub/intelligence-v2/` | v2 release |
| `vps/opt-assisthub/ra-registry-import/` | RA (research assistant opportunities) import code (raw data not exported) |
| `vps/systemd/` | All `assisthub-*` units and API drop-ins |
| `vps/database/schema.sql` | Production database structure (37 tables, 2 views; generated from the catalog, no data) |
| `docs/baseline/` | Baseline, repository mapping, master construction blueprint v3.1, reconciliation ledger |
| `docs/superpowers/` | Design specs / plans |
| `attendance/` | Sign-in code pipeline: Moodle collector, extractor, attendance API (imported from `assisthub-attendance` with history) |
| `ops/` | Deterministic ops probe: health, incidents, Telegram alerts, Healthchecks heartbeat (no model calls) |

Units pinned to releases (as of the export):

- API `c768b34d3310f674`, wrapped by `attendance/api/attendance_api.py`
- discovery `b32b23d53bd4af3c`
- worker / strategy `59b4a96bda207155`

## Intentionally excluded (still only on the VPS)

- `/etc/runcaihub/secrets/*.env`: database connection strings, OpenAI/DeepSeek keys, API tokens
- Chromium profile (Moodle login state), WhatsApp auth, the tg-wecom Telegram session
- Network/VPN layer: sing-box, WireGuard, Caddy, subscriptions, client configs (these hold credentials, so they are not exported)
- tg-wecom forwarding service (a separate system)
- Runtime data: `intelligence-eval/private/`, RA registry raw JSON, venv, node_modules, backups

When restoring, you must recreate those env files yourself, referring to the `EnvironmentFile=` lines in each unit under `vps/systemd/`.

## Model usage: all switched to DeepSeek (2026-09-14)

Every model call now runs on **DeepSeek `deepseek-flash`**. The mechanism is a translation layer in `bridge/`:

- `bridge/ai_transport.py` replaces the file of the same name in each release. With `ASSISTHUB_AI_BACKEND=deepseek`, the OpenAI Responses requests that `ModelOpener` receives are handed to `deepseek_bridge.py`. Every caller stays exactly as it was:
  - `provider.py`
  - `response_transport.py`
  - `budget_gateway.count_request`
  - `app/assisthub_api.py`
- `gpt-5.6-terra/sol/luna`, `gpt-6-astra` in the code have become **role names** that are all executed by `deepseek-flash`.
  - The `model` column of `ai_budget_reservations` / `ai_shadow_results` still shows those role names, and the ledger does not store response_id.
  - **Tell backends apart by time**: the switch happened at 2026-09-13 22:21 UTC. Every call after that went to DeepSeek; before that it was OpenAI.
  - `response_id` with the `deepseek:` prefix only appears in the meta returned by the transport layer.
- Strict json_schema → `json_object` + the schema placed in the system prompt; callers still validate with jsonschema.
- DeepSeek has no token-counting endpoint. The UTF-8 byte count of the request is used instead; that is never lower than the true token count, so budget reservations only over-reserve.
- The budget still uses OpenAI's price table, so DeepSeek's real spend is overestimated (conservative).
- When `max_output_tokens` < 4000, thinking is turned off; otherwise `reasoning_effort=low`.

| Service | Original release | DeepSeek release | drop-in |
|---|---|---|---|
| `assisthub-shadow-worker@1/2` | `59b4a96bda207155` | `0a95405a1126209c` | `assisthub-shadow-worker@.service.d/zz-deepseek.conf` |
| `assisthub-api` | `c768b34d3310f674` | `4f2c311262bf6151` | `assisthub-api.service.d/zz-deepseek.conf` |
| attendance-extract | — | (attendance repo) | Uses DeepSeek directly, with two-read consensus |

Services that make no model calls stay unchanged: shadow-discovery, strategy-discovery.

**Queue reconciliation (2026-09-14)**:
- Two shadow jobs had been stuck in `uncertain` since 9/11 because of OpenAI quota exhaustion, occupying all max_inflight=2 slots.
- Evidence: ledger `failed`, and the result was `failed/generation_failed` (`generation_terminal=false`).
- Handling: queue status was manually set to `failed`, `last_error=reconciled_2026-09-14_openai_quota_exhausted_generation_failed`. The ledger was not changed.

**Rollback**: delete `zz-deepseek.conf` → `systemctl daemon-reload` → restart the corresponding services.

**Tests**:

```bash
RELEASE_DIR=<release> venv/bin/python -m unittest test_bridge
```

These are 9 tests that run against the real caller code in production releases.

## Restoring / deploying

- Moodle / WhatsApp: `docker compose build && docker compose up -d` in the corresponding directory under `/opt/assisthub/`
- Python services: put a release under `/opt/assisthub/intelligence-production/releases/<hash>`, install the units, then `systemctl daemon-reload`
- Migrations: `intelligence-eval/migrations/*.sql` + `attendance/migrations/012_attendance_codes.sql`
  - Run them with the owner role
  - The pooler host is rejected
