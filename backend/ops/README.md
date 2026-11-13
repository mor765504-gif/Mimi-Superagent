# AssistHub ops probe (phase 0)

Deterministic health probe for the AssistHub VPS. Every minute, **zero model calls**:

```
health files / systemctl / API /health / Neon queues
        ↓ checks.py (pure rules)
ops_health_current (+ transitions)  →  incidents.py (open / escalate / resolve, dependency inhibition)
        ↓                                         ↓
ops_health view (expired → unknown)        Telegram @assisthub_monitor_bot   +   Healthchecks.io ping
```

Design: `docs/history/superpowers-specs/2026-09-14-ops-probe-phase0-design.md`.

## Components

| component | healthy when | alerts |
|---|---|---|
| whatsapp-collector | heartbeat ≤ 12 min (written every 5 min only while the socket is open) | stale heartbeat, QR/logged out (user action) |
| moodle-full-sync | `ready` ≤ 35 min | login expired (user action, noVNC steps), stale |
| attendance-watcher | pass ≤ 8 min | stale; login alerts suppressed behind moodle-full-sync |
| attendance-extractor | timer ran ≤ 5 min, success, backlog ≤ 20 min | timer down, failed run, backlog, model quota |
| secretary-api | `/health` ok incl. database | unreachable / database not ok |
| shadow-workers | units active, no `uncertain` rows | unit down, uncertain rows (the 2026-09-11 stall), stale lease, backlog not draining |
| shadow-discovery / strategy-discovery / api-healthcheck | timer on schedule | inactive, failed, overdue |
| host | disk < 85 %, memory ≥ 5 % | disk high/full, memory low |
| ra-monitor | `maintenance` (awaiting source verification) → never alerts | when set `active`: nothing enabled / fetch overdue |

Incidents: failed ≥ 2 min (login 3 min) → critical; degraded ≥ 15 min (WA 10, shadow 30) → warning; unknown ≥ 5 min → warning; healthy ≥ 2 min → resolved. One open incident per component; notifications on open, escalation and resolve only; undelivered ones retry (every minute for an hour, then every 15 min). Neon unreachable 3 runs in a row → direct Telegram alert from local state.

## Operate

```bash
ops/deploy.sh release     # git archive ops/ → /opt/assisthub/ops/releases/<sha>, current symlink
ops/deploy.sh db-test     # all tests incl. PgStore in a throwaway schema (direct endpoint)
ops/deploy.sh migrate     # owner role, one transaction
ops/deploy.sh install     # systemd timer
ops/deploy.sh run-once
ops/deploy.sh status      # ops_health view
```

Change desired state (e.g. pause alerts during maintenance), owner role:
`UPDATE ops_components SET desired_state='maintenance', desired_reason='...' WHERE component_id='...'`.

Secrets: `/etc/runcaihub/secrets/ops-alerts.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HEALTHCHECKS_PING_URL`), root 600.
Sandbox: runs as `assisthub` with only `CAP_DAC_READ_SEARCH`, read-only filesystem; secrets, the Moodle browser profile and WhatsApp auth are not visible.

Rollback: `systemctl disable --now assisthub-ops-probe.timer` (tables are additive; nothing else depends on them).

## Legacy consumers and retirement

Keep PostgreSQL/API consumers, backup and rollback paths until their actual callers have migrated and replacement health is observable. Core attendance reads and legacy ops/usage bridges require explicit compatibility checks. WhatsApp may resume only after durable storage before acknowledgment and in-process reconnect are established. Preserve its image, session and original evidence. Runtime snapshots in `vps/` supply provenance. Unique branch/tag/local-only assets require recovery and consumer checks before retirement. The [legacy area archive](../docs/history/guidance-20261111/nested/original/docs/areas/legacy.md) retains original inventories and outstanding historical observations.
