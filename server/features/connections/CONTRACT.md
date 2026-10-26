# U07 connections / mount-v1

Browser: default `web/features/connections/feature.js`; owns `connect` and
`connections-refresh`, wraps only `ctx.prototype.settingsPanel`, uses the existing
CONNECT rows c1..c5 and original HTML/CSS. `settings` navigation remains I0.
`connections:status` and `connections:receipt` carry actual returned objects;
`connections:reload` requests a refresh. No fixture fallback lives in product code.

Server: `register(app)`. Inject `app.services['connections']` with
`CoreConnections(existing_CoreClient_owner_only_socket, selectors)` and optional
`app.services['connections_auth']` with I0's verified host-session provider. Default
identity remains anonymous. Provider headers/body/display names do not authorize.

New U07 routes implemented here (not pre-existing backend endpoints):

- GET `/api/features/connections/sources`: `{sources,identity}`.
- POST `/api/features/connections/action`: exact body
  `{source,operation:connect|disconnect,request_key,expected_version}`.
  Domain failures use I0 ApiError's `{error:{code,message,details:receipt}}`.

Source IDs: wecom, zotero, bilibili, gmail, calendar. Rows carry independently
configured/authorized/healthy/enabled/full_ready/executable, bound, version,
binding_target, observed_target, permissions, lifecycle_enabled, activation_scope,
last_verified, checked_at, freshness_s, fresh, reason, last_action_error,
next_action and allowed actions. Missing grants disclose no account/config facts.
`full_ready` means executable through this bound, guarded host source and the
returned permissions. It is not blanket permission for other consumers/channels.
Session consumers use `read_binding(identity,source,permission=...,session_id=...)`;
this checks the current host grants, observed account and allowed_sessions.

Backend exports: `adapters.ui26_connections` provides ConnectionService,
ZoteroSource, GmailSource, CalendarSource, BilibiliSource, WecomSource,
SystemdUnit, ConnectionError, SOURCE_IDS. `deploy.mimi_cli.ui26_connections`
provides compose and ConnectionHost. Existing Core Store owns all persistence;
no second database is opened and SQL is not auto-installed by the adapter.

Actual source operations:

| Source | Binding/authentication and readback | Disable scope |
| --- | --- | --- |
| WeCom | Existing Hermes native bot `_bot_id`, `is_connected`, async `connect/disconnect`, running on its existing runtime loop; host selects runner `_authorization_adapter(Platform.WECOM,profile)` | That exact profile bot only; compose rejects sharing its adapter across scopes |
| Zotero | Host-selected existing SQLite library, mode=ro, real libraries/items queries, no library mutation | Guarded Core library binding; no third-party authorization revoked |
| Bilibili | Host existing cookie reader/CookieStore bridge; actual nav authenticated mid readback; dedicated job SystemdUnit start/stop/show | The dedicated account job and guarded binding; missing job controller fails connect |
| Gmail | Existing GoogleApi, actual authenticated profile identity plus mailbox read permission | Guarded mailbox binding; optional host-dedicated unit only; not the shared Google/Drive timer |
| Calendar | Existing CalendarClient, actual primary account, selected calendarList role, selected calendar/events readback | Guarded selected-calendar binding; no Gmail coupling or event deletion |

Gmail/Zotero/Calendar activation without a dedicated lifecycle controller means
`core_binding`, not a claim that old autonomous readers were stopped. Existing
consumer owners must call read_binding for their next operation. Calendar read-only
roles do not receive calendar.write. Bilibili read authorization does not grant
follow/favorite writes. No credential provisioning, OAuth-scope expansion, real
message send, job/service operation or deployment was performed in this work.

Bilibili CookieStore/old bili host is absent in the fixed main snapshot; this
package implements authenticated nav and concrete job control without cloning or
pretending that absent source is present. Host supplies its existing secret reader.
WeCom uses the actual bot adapter, not the unrelated corporate-app token API.

Duplicate request_key+body returns a durable receipt and fresh current readback.
Changed body conflicts. Version is checked before new effects. Permissions are
rechecked even on replay. A durable pending reservation after a crash returns
unknown; it is not silently executed again. External effects are not inside a
rollbackable SQL transaction. Errors keep the binding and actual post-failure
readback, never claim the unit/socket stopped when it did not.

I0 registration deltas and unresolved runtime placement are explicit in
`tests/features/connections/I0-registration.md`. Normal rollback is a scoped revert
of this feature and host wiring; retain bindings/receipts/domain data and do not
revoke credentials, reset Core or delete Zotero/Google data.
