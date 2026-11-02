# AssistHub Ops Probe — Phase 0 Design

**Date:** 2026-09-14 · **Status:** approved in chat (Telegram alerts, RA verify-before-enable, Healthchecks.io off-host heartbeat)
**Context:** `AssistHub_Control_Center` package (CONTROL_CENTER_DESIGN.md). This is its first slice: deterministic probes, health state and incidents in Neon, push alerts. Hermes dashboard tab and Hermes ops agent are Phase 2.

## Verified starting point (2026-09-14 07:45 MYT)

- Components: `assisthub-whatsapp` (container, heartbeat file every 5 min while the socket is open), `assisthub-moodle` (container, `health.json` + `attendance_watch` block), `assisthub-api` (127.0.0.1:8787 `/health`), `assisthub-shadow-worker@1/2`, timers `attendance-extract` (1 min), `shadow-discovery` (1 min), `strategy-discovery` (daily 08:00 MYT), `api-healthcheck` (5 min, curl only, alerts nobody).
- RA: 116 `ra_sources` imported `enabled=false, access_status=unverified_seed` by design; no scheduler exists for `ra_fetch.py`. Not an outage.
- Hermes v0.21.0 runs on the user's Mac (dashboard plugins supported), not on the VPS.
- No Uptime Kuma / Prometheus / off-host monitor; no outbound alert channel.

## Goals

1. Every minute, without any model call, judge each component: `healthy / degraded / failed / unknown / not_applicable`, with `reason_code`, `observed_at`, `valid_until`, evidence detail.
2. Persist current health, transitions and incidents in Neon. Expired observations read as `unknown`.
3. One open incident per component; open after a sustained failure, resolve after sustained recovery; notify on open, escalation and resolve only.
4. Push to Telegram. Keep working (and alert) when Neon, DeepSeek or Telegram is down.
5. Off-host: ping Healthchecks.io every run so a dead VPS or dead probe alerts from outside.

## Non-goals (Phase 0)

No automatic remediation, no Hermes, no dashboard, no 112-capability binding, no Prometheus/Kuma, no RA scheduling (RA source verification is a separate task).

## Components and rules

| component_id | input | healthy | degraded | failed |
|---|---|---|---|---|
| `whatsapp-collector` | WA `health.json` | `ready`, age ≤ 12 min | `reconnecting`/`starting`/`degraded` | `ready` but age > 12 min (`heartbeat_stale`); `awaiting_qr`/`auth_failure` (`login_required`, user action) |
| `moodle-full-sync` | Moodle `health.json` | `ready`, age ≤ 35 min | `error`, `starting` | `login_required` (user action); age > 35 min (`sync_stale`) |
| `attendance-watcher` | `attendance_watch` block | `ok`, last_success ≤ 8 min | `waiting_for_courses`, `error` | `login_required`; last_success > 8 min |
| `attendance-extractor` | timer + last run + oldest pending asset | run ≤ 5 min, success, backlog ≤ 20 min | backlog > 20 min, `model_quota_exhausted` | timer inactive, last run failed, no run > 5 min |
| `secretary-api` | GET `/health` | `status=ok`, database ok | — | non-200 / not ok |
| `shadow-workers` | units + `ai_shadow_queue` | both active, no stuck rows | stale lease > 10 min, pending not draining > 60 min | a unit inactive; any `uncertain` row (blocks claims) |
| `shadow-discovery` / `api-healthcheck` / `strategy-discovery` | timer props | last trigger within window, success | — | timer inactive, last run failed, overdue |
| `host` | disk / memory | disk < 85 %, mem avail ≥ 5 % | disk 85–95 %, low mem | disk ≥ 95 % |
| `ra-monitor` | `ra_sources`, `ra_fetch_runs` | — | — | desired `active` with 0 enabled or overdue fetch (`config_drift`) → `not_applicable` while desired `maintenance` |

Desired state lives in `ops_components.desired_state` (`active / maintenance / disabled`). `maintenance`/`disabled` never alert. RA starts as `maintenance` with reason `awaiting_source_verification`.

## Incident policy

- Streaks: `ops_health_current` keeps `health_since`. Open when `failed` has lasted ≥ `fail_after_s` (default 120 s; login 180 s) or `degraded` ≥ `degrade_after_s` (default 900 s; WA reconnecting 600 s) or `unknown` ≥ 300 s.
- Severity: `critical` for failed, `warning` for degraded/unknown. `user_action` flag for `login_required`.
- Dependency inhibition: `attendance-watcher` depends on `moodle-full-sync`; when the parent has an open incident with the same root reason the child incident is recorded but not notified.
- Resolve when `healthy` (or `not_applicable`) has lasted ≥ 120 s. Notify resolve only if the open was notified.
- Delivery: `notified_at` / `resolve_notified_at`; unsent notifications retried every run; failures never block probing.

## Failure of the probe's own dependencies

- Neon unreachable: state file in `/var/lib/assisthub-ops/state.json`; after 3 consecutive failed runs, Telegram "Neon unreachable" once, then "recovered". Healthchecks gets `/fail`.
- Telegram unreachable: incidents stay unnotified and retry.
- Probe crash / VPS down: Healthchecks stops receiving pings and alerts off-host.

## Security

- systemd oneshot every minute as `assisthub` with `AmbientCapabilities=CAP_DAC_READ_SEARCH` (the two health files are owned by container uids), `ProtectSystem=strict`, `InaccessiblePaths=/etc/runcaihub /root /home /var/lib/assisthub/moodle/profile /var/lib/assisthub/whatsapp/auth`, `NoNewPrivileges`, `StateDirectory=assisthub-ops`.
- DB role `runcaihub_app` (neon-app.env) with grants limited to `ops_*` tables and `SELECT` on inputs. Migration with the owner role.
- Secrets: `/etc/runcaihub/secrets/ops-alerts.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HEALTHCHECKS_PING_URL`), root 600. Outbound hosts locked to `api.telegram.org` and `hc-ping.com`.
- Alert text carries component, reason and times only — never message bodies, codes, tokens or URLs with credentials.

## Acceptance

1. WA quiet group but fresh heartbeat → healthy; heartbeat stale → incident within ~3 min.
2. Moodle logged out → one critical, user-action Telegram alert; watcher incident suppressed; resolve after login.
3. `uncertain` shadow rows → incident (the 2026-09-11 stall would have alerted).
4. Every probe run makes zero model calls.
5. Expired observation reads `unknown`, never stays green.
6. Neon down → Telegram alert from local state; VPS down → Healthchecks alert.
7. Offline unit tests for every rule and the incident state machine; DB tests in a throwaway schema via the direct endpoint.
