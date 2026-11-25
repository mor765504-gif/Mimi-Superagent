Observed 2026-09-30T14:40+08:00 from state/vps `a810b96`; refreshed for proxy/network plane 2026-11-23T16:22+08:00 (see next section).

# Production server state

## 2026-11-23 refresh (three-node proxy mesh & security hardening)

Source: [three-node proxy hardening & acceptance record](evidence/2026-11-23-three-node-proxy-hardening-acceptance.md), observed live 2026-11-23 12:30 / 16:22 +08. Applies to the proxy/network plane; non-proxy Core/Moodle/Hermes rows below were not re-audited in this refresh. Where this section conflicts with proxy rows below, this section wins.

| Item | 2026-11-23 fact |
|---|---|
| Three-node topology | `115.42.60.253` (HK CMI entry, Ubuntu 24.04, `sing-box 1.14.0`) → `103.69.128.18` (HK primary exit via `hk-relay-in` `www.icloud.com` + `h2mux`/`padding`) & `38.147.163.24` (KR stealth BGP relay, Debian 12, `nftables` whitelist `{103, 115} -> 443/tcp`) → dual KR pool (`KR_TEST` `102.134.41.154` for Claude/low-conn, `KR_MAIN` `102.134.41.81` for ChatGPT/OpenAI bulk) |
| Live latency (u1 Mac, 16:22 +08) | `HK-HY2` **24.7 ms**, `HK-REALITY` (`www.logitech.com`) **27.3 ms**, `KR-REALITY` **208.7 ms**, `KR-HY2` **215.7 ms**, `LEGACY` (`103` direct) **73.0 ms**; E2E Google 204 TTFB `75.4 ms`, Gemini TLS `49.0 ms` / TTFB `239.9 ms`, Claude `200` TTFB `740.0 ms`, ChatGPT `200` TTFB `1800.5 ms` |
| Security & camouflage hardening | `115:443` fronted by `tcp-443-in` SNI mux (`www.logitech.com` only; empty/`example.com`/`apple.com`/`sslip.io` SNIs rejected with zero cert leak); `103` public `8445/tcp` removed from UFW and `reality-in` bound to `127.0.0.1:8445`; `38.147.163.24` removed from templates, all 42 published subscriptions, and u1 Mac override; `115` & `38` `sing-box` DNS on DoH (`0` UDP 53 sockets), `115` system DNS `8.8.8.8 / 1.1.1.1`; `115` & `38` SSH pubkey-only; `/etc/sing-box/config.json` `600 root:root` on all 3 hosts |
| Failover & concurrency | Server-side fault injection verified: `103` isolation → `115` `HK_PREF=direct` in `62.4s` (switchback `34.0s`); `38` stop → `115`/`103` direct KR in `44.9s` with zero country drift (switchback `39.2s`, 50s anti-oscillation = `0` flaps); `115` `cmi-failover.timer` tightened with `AccuracySec=5s`; client/subscription `fallback` interval shortened `300/600s -> 60s` and u1 Mac `AI-CLAUDE` merged into `KR-AUTO` |
| Known bottleneck & unverified scope | `115.42.60.253` host/link exhibits ~10–25% background packet loss (`14.6%` kernel TCP retransmit) and ~20.7 Mbps 6-stream ceiling (`HK-HY2` achieves `17.3 Mbps`); iPhone/Mac Shadowrocket E2E, `u2–u9` devices, post-fix 60s `AI-CLAUDE` re-test, and `103` origin-IP hiding (Option A/B) remain pending |

## 2026-10-02 refresh (ops cleanup)

Source: [ops cleanup record](evidence/2026-10-02-ops-cleanup.md), observed live 2026-10-02 10:25 +08. Where this section conflicts with sections below, this section wins.

| Item | 2026-10-02 fact |
|---|---|
| Lean Core release | `current` → `159d4592afb1-mail-openrouter` (#135), schema 16 |
| Mail model | mail-watch / share-intake read `/etc/runcaihub/secrets/mail-llm.env` (OpenRouter `deepseek/deepseek-v4-flash`); Hermes default `delegation` on the same; attendance-extract and assisthub-api still use `attendance-deepseek.env` |
| Shadow chain | `shadow-discovery`, `shadow-workers`, `strategy-discovery` desired `disabled`; both discovery timers and `assisthub-shadow-worker@{1,2}` disabled and stopped; units, code and queue kept |
| Docker | only `assisthub-moodle` running (compose-managed, `group_add 984`, `mem_limit 1536m`, closeout image); old `moodle-collector` container and its `pre-closeout` image removed 2026-10-02 11:20. `runcaihub-warp` and `woc-wechat-poc` removed with their images and data |
| sing-box | outbounds `direct`, `KR_TEST` only; `KR_TEST` dials the Korea upstream directly (no WARP, no `KR_DIAL`) |
| Disk | 45% used of 31G (17G free) after removing `/var/backups/assisthub-migration` 2026-10-02 11:20; journald capped at 200M |
| Failed units | none |

## 2026-10-01 refresh (C0 reconciliation)

Sources: state/vps mirror commit `aa066b1` (config and metrics 2026-10-01 18:45 +08), the [closeout record](evidence/2026-09-30-closeout-live-status.md) (frozen 2026-10-01 11:05 +08) and the [Luna activation record](evidence/2026-10-01-luna-codex-execution.md) (2026-10-01 17:18 +08). No server was contacted for this edit. Where this section conflicts with the 2026-09-30 tables below, this section wins.

| Item | 2026-10-01 fact | Source |
|---|---|---|
| Lean Core release | `/opt/assisthub-lean/current` → `8600c41e4bec-closeout`, Core schema 16 | mirror `releases.txt`; closeout record |
| `assisthub-school` | enabled, active/running (separate school Lark channel) | mirror `units.txt`; closeout record |
| `public-research` / `ebook-acquire` MCP | Default profile launches both via `/opt/assisthub-lean/p34-venv` with code from `/opt/assisthub-lean/p34-code` and env file `/etc/assisthub-mcp/luna.env`. Feishu toolsets add `assisthub-skills-read` | mirror default `config.yaml` |
| public-research intelligence route | `p34-code` → release `8600c41e4bec-luna-8997614`; `luna.env` = `codex / gpt-6-luna / high` with DeepSeek fallback `deepseek/deepseek-v4-flash` (low) via OpenRouter, dedicated OAuth file | Luna record. **Not covered by the mirror**: it lists neither `/etc/assisthub-mcp/` nor the `p34-code` pointer |
| ebook / school / flight intelligence | Not switched to Luna. ebook builds no intelligence port; school reads `/etc/assisthub-core/luna-closeout.env` (OpenRouter variables, by name only) | Luna record; mirror env-name listing |
| Five Hermes main profiles | Still OpenRouter `deepseek/deepseek-v4-flash` | Luna record; mirror default `config.yaml` (`provider: openrouter`) |
| Default-profile delegation child | `delegation.provider: deepseek`, `model: deepseek-flash`, child toolset `mcp-google-workspace-ro` — a private-mail path on a **different provider route** from the main profiles; endpoint and data policy unverified (C2) | mirror default `config.yaml` |
| `assisthub-mail-watch.service` | **enabled, active/running** since the 2026-09-30 brief2 deploy (`--backfill-since 2026-09-23`), reading `/etc/runcaihub/secrets/attendance-deepseek.env` (`DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`; value unknown). The 2026-09-30 "disabled" row below is stale | mirror `units.txt`/`unit-files.txt`; [brief2 deploy](evidence/2026-09-30-brief2-deploy.md) |
| Host disk | 86% used, 4.6 GiB free; Core `host` component **degraded / disk_high (85%)** | mirror `host.txt`, `core-health.txt` |
| Other health | 12 healthy; `ra-monitor` desired_maintenance; WhatsApp desired_disabled | mirror `core-health.txt` |
| Drift | 0 DIFFERENT, 64 same, 4 `not in main` (Frugal worker service/timer, Frugal `SOUL.md`, migration firewall) | mirror `drift.md` |

Not yet accepted: a real user Lark → DS → research → reply end-to-end on the Luna route; real subscription quota exhaustion (only injected); mail-watch provider endpoint and data policy.

Read-only Git mirror snapshot: configuration updated 14:40 +08; live metrics updated 14:38 +08, per `STATUS.md`. This file is a dated observation, not a live status endpoint. The 2026-09-30 coordinator observations supplement the mirror for the Core migration, morning-brief job and teaching-week correction; no server was contacted for this rewrite.

## Host

| | |
|---|---|
| Provider / region | HostHatch, Hong Kong; hostname `hk-vps-01` |
| Public network | IPv4 `103.69.128.18`; IPv6 `2406:ef80:1:f3ee::1/64` on `eth0` |
| SSH | Port `22`, public-key authentication; password authentication off; root login allowed only with a key; `ssh.socket` enabled |
| OS / clock | Ubuntu 24.04 LTS, kernel `6.8.0-31-generic`; timezone `Asia/Kuala_Lumpur` (+08), clock synchronized |
| Capacity / utilization | 2 vCPU (HostHatch provisioned capacity, [cutover record](plans/2026-09-26-hosthatch-migration.md)); 7,942 MiB RAM, 4,777 MiB available; swap 896/2,047 MiB used; root filesystem 31 GiB, 26 GiB used, 4.9 GiB available (**84% used**) |
| Runtime versions | Python 3.12.3; system SQLite library package `3.45.1-1ubuntu2.8`; PostgreSQL 16.15; Docker 29.7.2; Caddy 2.6.2; sing-box 1.14.0 |
| Firewall / exposure | UFW active: deny incoming/routed, allow outgoing; public TCP 22/80/443/8445 and UDP 443. nftables migration guard remains installed; HY2 UDP 20000–40000 redirects to 443. PostgreSQL is bound to loopback and the Moodle Docker bridge only; API 8787, share downloads 8791 and Docker-published 3000/40001/6080 are loopback-only |
| Accounts / host cron | Interactive-account inventory: `root`, `postgres`, `hermes`; service identities are specified by units. Host cron inventory lists `e2scrub_all` and `sysstat`; the morning brief is a Hermes cron job |

Client-side context: campus Wi-Fi blocks SSH port 22, so the Mac reaches this host through its local Clash HK tunnel.

## Services

Timer states below are from `live/units.txt`, enablement from `state/services/unit-files.txt`, and schedules/paths from the unit files. Timer-driven oneshot services are normally `inactive/dead` between runs; that is not a failure. Profile rows describe the configuration served by the active multiplexed gateway, not independent processes or fresh user-device acceptance.

| Service | State | Release / notes |
|---|---|---|
| `assisthub-core` | active/running; enabled | `/opt/assisthub-lean/current` → release `513d8b4f4861-mimi`, schema v14 since 2026-09-30 13:28 +08 (coordinator / [deploy note](history/2026-09-29-mimi-upgrade/P9-DELIVERY.md)); **superseded 2026-10-01 by `8600c41e4bec-closeout`, schema 16 (see refresh above)**. Single SQLite writer as `assisthub-core`; DB `/var/lib/assisthub-core/core.db`, blobs alongside it, socket `/run/assisthub-core/core.sock` |
| `assisthub-drain` | active/running; enabled | Same Lean release; Moodle and attendance spools → Core. Mirror health: 2 sources, queued=0, dead_letter=0 |
| `assisthub-ops-bridge.timer` | active/waiting; enabled | Every minute, legacy PostgreSQL ops health → Core; same Lean release |
| `assisthub-secretary-tick.timer` | active/waiting; enabled | Every 30 min, source/task/timetable upkeep and schedule planning; same Lean release |
| `assisthub-gcal-projection.timer` | active/waiting; enabled | Every 15 min, Core schedule → dedicated Google Calendar (`--apply`); same Lean release |
| `assisthub-google-sources.timer` | active/waiting; enabled | Every 15 min, read-only Gmail/Drive → Core; same Lean release |
| Gmail / Google Workspace MCP | configured in default profile | `/opt/assisthub-google-mcp/current` → **`61286ef`**, including `GWS_READ_ONLY`. Interactive Lark toolset has `google-workspace` and `google-workspace-monash`; **cron alone uses `google-workspace-ro` and `google-workspace-monash-ro`, both with `GWS_READ_ONLY=1`**. All four servers have `trust: untrusted` |
| Hermes morning-brief cron | scheduled at 07:45 +08 (coordinator verified) | Default profile, job **`5d277fdeeba3`**; canonical prompt [deploy/hermes/cron/morning-brief.md](../deploy/hermes/cron/morning-brief.md). Reads Core brief context and reconciles tasks/waiting against both mailboxes before composing the brief; **`cron.wrap_response: false`** |
| `assisthub-lark-brief.timer` | disabled since 2026-09-30 | Superseded 08:00 code-rendered brief; unit files retained. Disabled state is mirrored; no live unit entry is present |
| `assisthub-mail-watch.service` | disabled at 14:40 (stale; **enabled and running per 2026-10-01 refresh**) | Bulk model-based mail watcher was recorded off at this snapshot. The read-only source timer and on-demand MCP remain separate paths |
| `assisthub-usage-pg.timer`, `assisthub-usage-hermes.timer` | active/waiting; enabled | Every 10 min, legacy PostgreSQL / Hermes usage → Core ledger; same Lean release. OpenRouter DeepSeek pricing is included per the deploy note; invoice reconciliation remains unverified |
| `assisthub-lark-status.timer` | active/waiting; enabled | Every 5 min, current Lark status card refresh; same Lean release; state `/var/lib/assisthub-lark/` |
| `assisthub-share-intake` | active/running; enabled | Same Lean release; socket `/run/assisthub-share-intake/intake.sock`, downloads on `127.0.0.1:8791`; mirror health `healthy/ok` |
| `hermes-gateway-7944f2ae` | active/running; enabled | Runs as `hermes`; default + `ai-daily`, `frugal`, `link-intake`, `maint`. All five configs use OpenRouter **`deepseek/deepseek-v4-flash`**, ordered upstreams gmicloud → deepinfra → streamlake, `data_collection: deny` |
| Hermes profile `default` (秘秘) | configured in active gateway | Core, share-intake, read-only GitHub, interactive Google Workspace and Binance MCP, plus todo/memory/clarify/session_search/web. Web search/extract backend `parallel`; context engine `mimi_tavern`; no terminal/file/code/browser toolset in Lark |
| Hermes profile `link-intake` (转链接) | configured in active gateway | `mcp-share-intake`, Core limited to `get_context`, `clarify`; `SHARE_INTAKE_CHANNEL=link`; context engine `mimi_tavern` |
| Hermes profile `frugal` (勤俭持家的秘秘) | configured in active gateway | `frugal_ingress` enabled; `mcp-flight-compare`, `clarify`; 5 named flight tools, providers google_flights/tongcheng/agoda, separate flight venv/browser. MCP now resolves the Lean current release; [P9 note](history/2026-09-29-mimi-upgrade/P9-DELIVERY.md) still marks real Lark query + card verification pending |
| `assisthub-frugal-worker.timer` | active/waiting; enabled | Every 5 min, persisted watches/jobs (`--due --max-jobs 1`), as `hermes`; same Lean release |
| Hermes profile `maint` (维修利亚的秘秘) | configured in active gateway | SRE agent, Core, read-only GitHub, web/memory/clarify/session_search; context engine `mimi_tavern`. Cron config repeats `mcp-sre-agent` three times |
| GitHub MCP | configured in default / maint | Local stdio `github-mcp-server`, `--read-only`, `GITHUB_READ_ONLY=1`, `repos` toolset only; listed for Lark and cron |
| `assisthub-ai-daily.timer` / Hermes profile `ai-daily` | timer active/waiting, enabled; profile configured | `/opt/assisthub-ai-daily/current` → **`9e360652ce18`**. Timer at :20/:50 during hours 09–13, `Asia/Shanghai`, once-per-day delivery logic. Profile tools only `mcp-ai-daily`, `clarify` |
| `assisthub-api` / `assisthub-api-healthcheck.timer` | API active/running; timer active/waiting; enabled | Legacy attendance wrapper at `127.0.0.1:8787`, from attendance current; healthcheck every 5 min. API and healthcheck both healthy in Core observations |
| `assisthub-attendance-extract.timer` | active/waiting; enabled | Every minute; `/opt/assisthub/attendance/current` → **`db89dac66751b0a1`**; writes legacy PostgreSQL and spools to Core. Extractor/watcher health healthy |
| `moodle-collector` (Docker) | Up 12 hours | Core mirror: full sync 1 min ago, 9 courses; attendance watcher scanning 5 forums; both source spools empty with no dead letters |
| `assisthub-shadow-worker@1/2` | active/running | Effective `zz-deepseek.conf` pins **`0a95405a1126209c`**, despite intelligence-production current → `59b4a96bda207155`; health processing, 1 pending / 0 running |
| `assisthub-shadow-discovery.timer`, `assisthub-strategy-discovery.timer` | active/waiting; enabled | Discovery every minute, explicitly pinned `b32b23d53bd4af3c`; strategy daily 08:00 `Asia/Kuala_Lumpur`, pinned `59b4a96bda207155`. Both health rows healthy/on_schedule |
| PostgreSQL / `assisthub-pg-backup.timer` | PostgreSQL enabled and listening; backup timer active/waiting, enabled | PostgreSQL 16 remains a legacy consumer dependency; nightly dump at 03:20 +08. Backup completion and restore are not shown in this mirror |
| `assisthub-ops-probe.timer` | active/waiting; enabled | Every minute; `/opt/assisthub/ops/current` → **`ff4ac2ce17551d1e`**; deterministic health/incidents, no model calls |
| WhatsApp collector | intentionally disabled | No WhatsApp container listed; Core `not_applicable/desired_disabled`, retaining raw `failed/heartbeat_stale` observation; not an active outage |
| `binance-agent.service` / Binance MCP | daemon enabled; runtime unobserved; MCP configured | Unit `/usr/local/lib/binance-agent/daemon.py`, as `binance-agent`, group `hermes`; default-profile MCP uses `/run/binance-agent/agent.sock`, `BINANCE_WINDOW=main`, `trust: untrusted`. `live/units.txt` does not include this daemon; no current health or trading outcome is established |
| `caddy`, `sing-box`, `runcaihub-hy2-hop` | Caddy active/running, enabled; sing-box active/running, disabled at boot; hop active/exited, enabled | HTTP(S) 80/443, REALITY TCP 8445, HY2 UDP 443 with nft port hopping. Four VPS loopback node tests pass (HK direct / KR AI exit); this does not verify a client network path |
| `runcaihub-healthcheck.timer`, `runcaihub-netlog.timer`, `runcaihub-cert-sync.timer` | active/waiting; enabled | Healthcheck/netlog every 5 min; certificate sync daily (+ 3 min after boot). Certificate expiry listed below |
| `runcaihub-traffic.service` | disabled; runtime unobserved | Per-user traffic accounting unit retained; no live unit entry |
| `sre-state.timer` / `sre-agent` | timer active/running, enabled; agent active/running, enabled | State publish every minute (oneshot sampled `activating/start`); live metrics every 5 min or on health change. SRE agent runs as root at `/run/sre-agent/agent.sock`, group `hermes`; whitelisted operations and approval-controlled writes |
| `docker` / auxiliary workloads | Docker active/running, enabled | `runcaihub-warp` Up 3 days; `woc-wechat-poc` Up 17 hours, with loopback-only published ports. `tg-wecom.service` active/running and enabled |

## Health, drift and observation limits

- `STATUS.md` reports no problems; mirrored unit states contain no failed units. Core has 13 healthy components and 2 `not_applicable`: RA monitoring in maintenance (0/0 sources enabled), and WhatsApp intentionally disabled with a stale raw heartbeat. This is the mirror's observation, not a new runtime check.
- **Disk headroom is limited:** 84% used, 4.9 GiB free. The publisher only flags host disk usage at 90%, so the green status does not remove this concern. Available RAM is about 60%; swap occupancy alone does not establish active memory pressure.
- **Drift:** 0 `DIFFERENT` entries, but **4 `not in main`** entries: Frugal worker service/timer, Frugal `SOUL.md`, and the migration firewall service. The comparison covers selected scripts/units/Caddy/persona files; it does not certify all application releases or runtime configs match main.
- **Certificate:** `103-69-128-18.sslip.io.crt` expires **2026-12-25 14:33:12 UTC** (22:33:12 +08), about 86 days after this snapshot; no imminent expiry. Renewal success is not established by an expiry listing.
- **Runtime coverage / configuration concerns:** Binance is enabled but omitted by the live unit prefix filter; its daemon health is unknown. sing-box is running while its unit is disabled at boot, so restart persistence needs checking. maint's cron list has duplicate SRE entries. Legacy discovery/worker units pin releases independently of the intelligence-production current symlink; do not infer their version from that symlink alone.
- **Core deployment boundary:** the [2026-09-30 deploy note](history/2026-09-29-mimi-upgrade/P9-DELIVERY.md) records schema 14, integrity ok, unchanged counts in 27 existing tables, 33 new tables, and drain/gateway active after restart. It records deployment steps 2–6 as unexecuted; the mirror does not establish completion of those integrations or user flows. Server Python lacks `pypdf` per that note; ebook deployment still needs it. At this snapshot gpt-6-luna was unavailable under the recorded OpenRouter restriction / Azure quota; since 2026-10-01 17:18 +08 the public-research consumer uses gpt-6-luna through the dedicated subscription route (see refresh above), while other intelligence consumers stay on DeepSeek.
- **Teaching weeks:** coordinator verified manual application of legacy PostgreSQL migration [014](../db/migrations/014_s2_2026_sem_break.sql): S2 2026 weeks 9–12 now follow the 21–27 Sep break; week 9 starts 28 Sep, week 12 starts 19 Oct. This migration number is separate from Lean Core schema v14.
- **SQLite:** the [2026-09-29 baseline](history/2026-09-29-mimi-upgrade/P0-BASELINE.md) observed Core `journal_mode=delete`; current Core code retains DELETE for the mirrored system SQLite version. The mirror does not read back the DB PRAGMA. Hermes profiles separately configure their own session database as `wal`.

## Secrets (locations only)

- Legacy / network / Binance services: `/etc/runcaihub/secrets/*.env`; private subscription links stay on the server.
- Core / adapters: `/etc/assisthub-core/` (`core.env`, `frugal.env`, `gcal.env`, `lark.env`, `share-intake.env`, `ai-daily.env`); Frugal worker `/etc/assisthub-frugal/worker.env`.
- Hermes: default `/home/hermes/.hermes/`, named profiles below `profiles/`; separate Monash Google home `/home/hermes/.hermes-monash-gws/`. Credentials and auth/session contents are not reproduced here.

## Changes since 2026-09-23

- Production moved from Evoxt to HostHatch HK on 2026-09-26; SSH moved from 2222 to 22, with migrated services guarded against duplicate writers.
- Network hardening added HY2 port hopping; 8444 is closed, public REALITY is on 8445, and the certificate covers the HostHatch address.
- Hermes added the Frugal profile and adopted `mimi_tavern` for default/link-intake/maint/frugal; five profile models now use OpenRouter DeepSeek.
- Frugal ingress, paging and card routing were repaired/deployed; fresh real Lark query + card acceptance remains pending in the deploy note.
- Core advanced from schema 7 through 8 to **14**; current Lean release is `513d8b4f4861-mimi` (2026-09-30 13:28 +08).
- Gmail MCP `61286ef` added cron-only read-only personal/Monash servers; the 07:45 job uses the repository morning-brief prompt and `cron.wrap_response: false`.
- The duplicate 08:00 Lark brief timer was disabled on 2026-09-30; mail-watch remains disabled.
- Legacy migration 014 corrected S2 weeks 9–12 for the September break; OpenRouter usage pricing and the current AI-daily/ops releases supersede the old row histories.
