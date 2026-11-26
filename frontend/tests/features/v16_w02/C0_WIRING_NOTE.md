# VNext16 W02 · Live Runtime Wiring Audit & C0 Seam Patch Notes

Date: 2026-11-25  
Seat: W02 (Live Runtime Wiring)  
Baseline Commit: `3e845b563` (`integration/vnext16-product-experience`, inheriting VNext15-UI `7aa99383`)

---

## 1. Audited `producer -> feature -> action -> readback` Map

| Domain | Backend Producer / Route | Frontend Feature(s) | Actions / Events | Readback / Truth Source | W02 Status |
|---|---|---|---|---|---|
| **Chat send / resume** | `GET/POST /api/features/target_role/sessions`, `GET .../messages`, `GET .../runs/<id>`, `POST .../chat/stream` (`server/features/target_role/feature.py`), `GET /api/features/target_role/targets` | `target_role/feature.js`, `target_role/conversations.js`, `shared/chat/{session,send,mimi-ui-events,activity-projector}.js` | `chat:send`, `chat:recover`, `chat:open`, `chat:new`, `chat:sessions`, `chat:open-seat`, `chat:restore-selection`, `mention`, `chat:draft-{capture,insert}` | Native Hermes `messages` + `/v1/runs/<id>` readback (`ChatSender.recover`); never reposts on unknown | Fixed 5 consumer gaps (activity `onAction` 2-arg signature, `auth_wait` receipt settlement, `ResultCapsule` readback, `org:seat-open` vs `shell:view` race, empty `prepare-send` false `MATERIAL_BINDING_UNKNOWN`) |
| **Tools / MCP selection & call** | `GET /api/features/connections/sources`, `POST /api/features/connections/action` (`server/features/connections/feature.py`); Hermes `tool.status` SSE frames + `mimi_product_runtime.py` `assisthub-core` MCP | `connections/feature.js`, `shell/capability-center.js`, `shared/capabilities/catalog.js` | `connect`, `connections-refresh`, `capability:open`, `capability:auth-required` | Core `connections/sources` 4-state (`configured`, `healthy`, `enabled`, `full_ready`) + `receipt` readback; unverified providers never show `READY` | Fixed `connections/feature.js` (canonical source IDs, ownerDocument safety, stale metadata DOM cleanup, `auth:stale`/`auth:retired` invalidation, non-eager usage/quota entry). **C0 gap**: `/api/features/capabilities/*` server routes not yet mounted (see C0-2). |
| **Auth / browser handoff** | `POST /api/features/browser_runtime/{context,open,status,frame,takeover,release,renew,input,disconnect}`, `POST /api/features/browser_runtime/handoff/{resume,cancel}` (`server/features/browser_runtime/feature.py` -> `adapters/browser_runtime/host.py` via `OwnedBrowser`) | `browser_runtime/feature.js`, `shared/browser_runtime/{handoff,producer,port,preview}.js`, `shell/main.js` | `browser:handoff`, `browser:handoff-resumed`, `browser:handoff-cancelled`, `enterprise:configure` | Server `handoff_resume` / `handoff_cancel` receipts + `browser-ui/1` generation-fenced lease states; zero secrets stored or rendered | Wired `browser_runtime/feature.js` to surface sanitized read-only EgoLite handoff state inside the enterprise browser view and clear on `auth:stale`/`auth:retired`. **C0 gap**: cold reload pending-handoff readback (see C0-5). |
| **Continuous dispatch progress & ResultCapsule** | `GET /api/features/mimi_progress/sessions/<id>` (`deploy/mimi_cli/mimi_progress.py`), Hermes `tool.status` / `mimi-ui/1` `external_agent`/`oar` frames with `result_capsule` | `target_role/feature.js`, `target_role/activity-panel.js`, `shared/chat/activity-projector.js`, `mimi_profiles/progress.js` | `chat:recover`, `chat:refresh`, `activity:renderer`, `onAction` | `mimi_progress` Core/native readback + `activity-projector` + `[data-result-capsule]` redacted structured readback in `toolActivity` | Fixed `target_role/feature.js` `extractResultCapsule` & `[data-result-capsule]` DOM readback + `onAction(activity, action)` recovery/auth/handoff dispatch. **C0 gap**: top-level `result_capsule` pass-through in `mimi-ui-events.js` (see C0-4). |
| **Org actual / formal orbit** | `GET /api/features/org_formal/registry` (`server/features/org_formal/feature.py`), `GET /api/features/org_actual/snapshot`, `POST /api/features/org_actual/decisions` (`server/features/org_actual/feature.py`) | `org_formal/feature.js`, `org_actual/feature.js` | `org-refresh`, `orgmode`, `orgview`, `oseat`, `oseat-go`, `org-bg`, `og-collab`, `og-zoom`, `org-actual-refresh`, `org-prop`, `prop`, `prop-undo` | `seats.v1` + `org_actual.v1` Core-backed snapshots with explicit coverage (`complete` / `ratio` / `unknown`); fixture rejected in live mode | Fixed `org_formal`/`org_actual` initial sample clearing, null-safe `seatMark`/`nodeMark`, `org:registry` version sync refresh, `auth:stale`/`auth:retired` clearing, and `oseat-go` -> `target_role` binding race. |
| **Real usage / balance readback** | `GET /api/features/routines_guard/usage` (Core `usage_ledger`), `GET /api/features/routines_guard/quota` (monitor `/api/status`); `deploy/mimi_cli/hosted_metering.py` (CLI-only, not yet HTTP-routed) | `routines_guard/feature.js`, `shared/workshop/quota.js`, `connections/feature.js` (Settings entry) | `pools`, `routines_guard:refresh` | `quotaHTML` renders observed percentage / `stale` / `unknown` and Core `usage_ledger` rows; missing cost stays `unknown`, never `0` | Added non-eager Settings entry `[data-connections-usage-entry]` (`data-act="pools"`) in `connections/feature.js`. **C0 gap**: expose `HostedMeteringService` balance/tariff readback (see C0-3). |
| **Memory & preferences** | `GET /api/features/mimi_memory/{scopes,snapshot}`, `POST /api/features/mimi_memory/{remember,forget}`; `GET/PATCH /api/features/preferences` | `mimi_memory/feature.js`, `preferences/feature.js` | `memory`, `add-mem`, `del-mem`, `memory:refresh`, `memory:remember`; `pref`, `font`, `theme`, `roster-toggle` | Core `scope_revision` + `readback: 'current'|'unavailable'` receipts; Core preferences version + consumer lag readback | Fixed `mimi_memory` honest Settings count (`未知`/`Unknown` when unloaded instead of `0`), `mutate` `MEMORY` sync, `scopes` array guard, `auth:stale`/`auth:retired` clearing; fixed `preferences` pre-load `PREFS` reset and `auth:stale`/`auth:retired` invalidation. |
| **Attachments & links** | `GET /api/features/attachments/{policy,lookup,original,history}`, `POST /api/features/attachments/{upload,cancel,bind}`, `POST /api/features/attachments/links/{create,apply,dismiss,lookup}` | `attachments/feature.js`, `shared/materials/{client,links}.js` | `pick-file`, `pick-img`, `attachments:{file,image,prepare-send,commit-send,release-send,history-render,set-session}`, `unattach`, `attachment-{retry,cancel,preview,original,link,link-apply,link-dismiss}`, `quote`, `quote-one`, `m-quote` | Core `MaterialRef` SHA-256 verification + per-session `history` receipt readback | Fixed `m-quote` reading `source.content` for ordinary live chat messages (where `target_role` sets `text: ''`) and added `auth:stale`/`auth:retired` invalidation. |
| **ASR voice** | `POST /api/features/asr/{prepare,submit,resume}`, `GET /api/features/asr/jobs` + U09 `/api/features/attachments/{policy,upload,lookup,cancel}` | `asr/{feature,capture,client,recovery}.js` | `mic`, `stop-rec`, `asr:{cancel,submit,recover,resume,insert}` | Core ASR attempt receipts + tab-local `sessionStorage` hints + atomic U01 `chat:draft-insert` | Fixed multi-session lazy-mount active-session restore (`allowed_sessions.length > 1`), `disposed` guard during async `restore`, and `auth:stale`/`auth:retired` timer/recording cleanup. |

---

## 2. Minimal C0 Seam Patches Needed (Outside W02 Write-Set)

### C0-1 · `frontend/web/shell/action-map.js` & `frontend/web/shell/prototype.js` — Honest Settings Memory Count Before `mimi_memory` Mounts
- **Gap**: `navigationOwners('settings')` only mounts `['connections', 'preferences']`. Until the user opens Memory once, `prototype.js` `settingsPanel()` renders `<button data-act="memory">秘秘记得的事 · ${MEMORY.length}</button>` as `· 0` even though memory has never been loaded (`UNKNOWN`, not zero).
- **Minimal Patch**:
  - In `frontend/web/shell/action-map.js` line 104: add `'mimi_memory'` to `direct.settings` (or leave lazy and change `prototype.js` lines 123 & 1115 to omit `· 0` when `!ctx.fixture && MEMORY.length === 0`, letting `mimi_memory/feature.js` paint `· 未知` / `· <count>`).
  ```diff
  --- a/frontend/web/shell/action-map.js
  +++ b/frontend/web/shell/action-map.js
  @@ -101,7 +101,7 @@ export const actionMap = {
   // Navigation includes I0 controls that do not themselves have Uxx actions.
   export function navigationOwners(action,payload={}) {
  - const direct={pkg:['workshop_hold_stop','workshop_flags'],tdetail:['workshop_hold_stop','workshop_redo','workshop_accept','workshop_deliver'],pools:['workshop_hold_stop','routines_guard'],find:['groups','org_formal','workshop_hold_stop'],nk:['groups'],settings:['connections','preferences'],memory:['mimi_memory'],feed:['mimi_feed_source'],goal:['mimi_goals'],workers:['workshop_hold_stop','workshop_flags'],worker:['workshop_hold_stop','workshop_flags'],panel:['mimi_today_brief','mimi_tasks','mimi_goals','mimi_feed_source'], 'nav-today':['mimi_today_brief','mimi_tasks'], 'new-group':['groups']};
  + const direct={pkg:['workshop_hold_stop','workshop_flags'],tdetail:['workshop_hold_stop','workshop_redo','workshop_accept','workshop_deliver'],pools:['workshop_hold_stop','routines_guard'],find:['groups','org_formal','workshop_hold_stop'],nk:['groups'],settings:['connections','preferences','mimi_memory'],memory:['mimi_memory'],feed:['mimi_feed_source'],goal:['mimi_goals'],workers:['workshop_hold_stop','workshop_flags'],worker:['workshop_hold_stop','workshop_flags'],panel:['mimi_today_brief','mimi_tasks','mimi_goals','mimi_feed_source'], 'nav-today':['mimi_today_brief','mimi_tasks'], 'new-group':['groups']};
  ```

### C0-2 · `frontend/web/shell/capability-center.js` & Server Route Registration — Live Capability Catalog / Toggle / Auth Event Sync
- **Gap**:
  1. `capability-center.js` calls `/api/features/capabilities/{catalog,auth/start,auth/resume,auth/revoke,toggle}`, none of which are registered in `frontend/server/app.py` or `deploy/mimi_cli/mimi_product_runtime.py`. Requests currently fall back (via 503) to `/api/features/connections/sources` (5 Core sources only), and `toggle` silently fails to persist across reload.
  2. `capability-center.js` does not subscribe to `connections:status` / `connections:receipt` and does not emit `capability:auth-resolved` when `startProviderAuth` / `resumeProvider` observes `AUTHORIZED` + `official_mcp_verified === true`.
- **Minimal Patch**:
  - Register a thin host-backed `/api/features/capabilities/*` route module in `frontend/server/` backed by Core `connections` + host-verified MCP inventory (never self-verifying static entries).
  - In `frontend/web/shell/capability-center.js`:
  ```diff
  @@ -347,6 +347,13 @@ export function mountCapabilityCenter(ctx) {
         if (res?.connection) authStatuses[providerId] = { ...authStatuses[providerId], ...res.connection };
         if (typeof res?.official_mcp_verified === 'boolean') runtimeVerifications[providerId] = res.official_mcp_verified;
         if (authStatuses[providerId]?.state === 'AUTHORIZED') authRequiredIds.delete(providerId);
  +      if (authStatuses[providerId]?.state === 'AUTHORIZED' && runtimeVerifications[providerId] === true) {
  +        ctx.emit?.('capability:auth-resolved', {
  +          provider_id: providerId,
  +          state: 'AUTHORIZED',
  +          official_mcp_verified: true,
  +          receipt_ref: authStatuses[providerId]?.receipt_ref || null,
  +        });
  +      }
  @@ -557,6 +564,8 @@ export function mountCapabilityCenter(ctx) {
     const offs = [
       ctx.on?.('capability:open', p => open(p?.preset)),
       ctx.on?.('capability:auth-required', enqueueAuthRequired),
  +    ctx.on?.('connections:receipt', () => { if (dialog.open) void refreshFromHost(); }),
  +    ctx.on?.('connections:status', () => { if (dialog.open) void refreshFromHost(); }),
       ctx.on?.('auth:retired', () => close()),
     ].filter(Boolean);
  ```

### C0-3 · `deploy/mimi_cli/mimi_product_runtime.py` + `frontend/server/features/routines_guard/feature.py` + `frontend/web/shared/workshop/quota.js` — Live Hosted Balance Readback
- **Gap**: `deploy/mimi_cli/hosted_metering.py` (`HostedMeteringService`) tracks invite balances and BYOK/hosted billing mode, but only `chat_cli.py` wires it; `/api/features/routines_guard/usage` only returns Core `usage_ledger` rows + native job token lower bounds. There is no HTTP readback for hosted balance when `billing_mode === 'hosted'`.
- **Minimal Patch**:
  - In `frontend/server/features/routines_guard/feature.py` (`usage` handler): attach optional `hosted_balance` from `app.services.get('hosted_metering')` (when configured for current identity), returning `{"billing_mode": "byok"|"hosted"|"unknown", "balance_usd": float|None, "currency": "USD"|None, "status": "available"|"unknown"|"unconfigured"}` — NEVER substituting `0` when unconfigured or BYOK.
  - In `frontend/web/shared/workshop/quota.js` (`quotaHTML`): render `usage.hosted_balance` when present (preserving `UNKNOWN` / `unconfigured` honestly).

### C0-4 · `frontend/web/shared/chat/mimi-ui-events.js` — Preserve `result_capsule` on `turn.completed` / `tool.status`
- **Gap**: `pickSafeActivityMeta` in `mimi-ui-events.js` copies `external_agent` and `oar`, but drops a top-level `result_capsule` field if a `mimi-ui/1` `turn.completed` or `tool.status` envelope supplies `result_capsule` outside `result` / `external_agent`.
- **Minimal Patch**:
  ```diff
  --- a/frontend/web/shared/chat/mimi-ui-events.js
  +++ b/frontend/web/shared/chat/mimi-ui-events.js
  @@ -150,7 +150,7 @@ function pickSafeActivityMeta(safeInner, envelope = {}) {
       meta.skill = safeInner.skill;
     }
   
  -  for (const key of ['memory', 'recall', 'search', 'external_agent', 'oar', 'task_recovery']) {
  +  for (const key of ['memory', 'recall', 'search', 'external_agent', 'oar', 'task_recovery', 'result_capsule']) {
       if (safeInner[key] !== undefined && safeInner[key] !== null && safeInner[key] !== false) {
         meta[key] = safeInner[key];
       }
  ```

### C0-5 · `frontend/web/shell/main.js` — Cold-Reload Browser Handoff Readback
- **Gap**: `main.js` only loads `shared/browser_runtime/handoff.js` after a live SSE `browser:handoff` event fires. If the page reloads while a browser handoff is already `waiting_user` on the host, the card does not reappear until another event arrives.
- **Minimal Patch**: Expose read-only `POST /api/features/browser_runtime/handoff/status` (already supported by `adapters/browser_runtime/host.py` operation `'handoff_status'`) and query it on `chat:session` when `context.features.includes('browser_runtime')`.

### C0-6 · `frontend/web/shell/prototype.js` — Residual Sample `BOTS` Entries in Roster Search (`!ctx.fixture`)
- **Gap**: In `!ctx.fixture` mode (`prototype.js` lines 1161–1167), sample arrays (`TASKS`, `ROUTINES`, `POOLS`, `SEATS`, etc.) are spliced empty, but `BOTS` retains 14 hardcoded sample seat names (`Sol`, `验收`, `Luna`, `agy`, `督工`, `财务`, `法务`, `网安`, `调研`, etc.) with `act='尚未连接'`, which still match `#find-in` roster search (`prototype.js` line 379).
- **Minimal Patch**: In `!ctx.fixture` initialization (W01/C0 coordinated), retain only core shell anchors (`mimi`, `c0`) in `BOTS` until `org_formal` / `target_role` populates real authorized seats from `/api/features/org_formal/registry` and `/api/features/target_role/targets`.
