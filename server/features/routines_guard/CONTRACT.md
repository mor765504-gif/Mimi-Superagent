# U22 mount-v1 exports

`feature.py:register(app)` registers new U22 routes, not existing upstream APIs:

- GET `/api/features/routines_guard/items`, `/quota`, `/usage`.
- POST `/api/features/routines_guard/get`, `/set_enabled`, `/set_guard`,
  `/undo_guard`, `/result`, `/mark_result_viewed`.

Inject `app.services['routines_guard']`: either Core's actual `RoutineService`
inside the existing privileged process or `CoreRoutines(existing CoreClient,
selectors)` over the existing owner-only socket. No Store is opened in lab.

Core `RoutineService(store,providers,bindings,clock=None)` uses the existing Core
Store connection/lock. SQL fragment is pending, never auto-installed by product
code. Bindings fix provider/job_id, permitted principals, timezone, UI owner seat,
optional profile/session_id/seat_id, history_complete, guard_after (default 20),
inactivity_seconds (default 3 days), and permitted usage_attempt_ids. Complete
history is an explicit source assertion; absent history stays lower_bound/unknown.
Bindings must be refreshed/revoked with U07's current source identity. Host-supplied
permissions remain authoritative, not body principal/profile/owner labels.

`deploy.hermes.ui26_routines` exports:

- `HermesJobs(request,result_reader=None)`: native GET `/api/jobs?include_disabled=true`,
  GET `/api/jobs/{id}`, POST `/api/jobs/{id}/pause|resume`. Mutation is followed by
  Core's readback. The fixed Hermes API has no result-body endpoint; bind the real
  artifact reader, never a fabricated job-results API.
- `SystemdTimers(units,run=None,result_reader=None,user=False)`: explicit job_id to
  timer unit map; `systemctl show` and `enable|disable --now`. Loaded, consistent
  enabled/active or disabled/inactive timer states are supported. Mixed,
  transitional, masked, static and runtime-only states fail explicitly; no active
  service or real timer was changed in verification.
- `RoutineConsumer(service,identities).terminal(event)` / `.tick()`: real Core
  policy consumer, intended for a verified provider terminal callback and existing
  periodic host tick. Event has provider,job_id,run_id,status,terminal_at,result_ref.
  Status succeeded/failed/cancelled is terminal; running is rejected. Provider
  run_id deduplicates across jobs and conflicting replay is rejected. It is not a
  Hermes session Run object or a UI click counter.

`RoutineView`: id=`provider:job_id`, provider/job_id, enabled, timezone, owner,
session_id, configuration_revision, schedule, run_count (nullable),
observed_run_count, counter_scope, coverage, runs, last_run_at,last_result_ref,
last_viewed_at, guard,version,should_prompt,prompt,observed_at. Runs retain native
run_id/result_ref/status/terminal_at. Browser formats timestamps in provider zone.

Set commands require request_key and expected_version; browser also sends the
observed configuration_revision. Guard is pause/snooze/keep; undo additionally
requires current decision_ref. Version conflicts and provider configuration
changes reject. Pause undo resumes only when this decision changed enablement and
its provider configuration still matches. Native provider APIs do not supply a
universal CAS/revision protocol; read/mutate races and invisible ABA changes are
not claimed solved by Core's own version. Never send invented upstream idempotency.
The durable command journal covers lost-reply/restart recovery when the provider
configuration can be matched; uncertain changed native revisions reject safely.
Duplicate commands return fixed receipt plus `current` authoritative readback.

Snooze ends exactly decision_at+30*24h UTC. Keep ends at count_at_decision+20,
including unsuccessful terminals and excluding replay. Eligible reminders are
read from Core; their persisted deadline is opened_at+24h. Host tick pauses at
that deadline even without a browser. A successful result load returns view_token;
browser renders escaped text in the original artifact panel, then acknowledges
mark_result_viewed. Failed loads, forged tokens and duplicate acknowledgements do
not invent a newer viewed time.

Quota route calls existing monitor GET `/api/status`, after Core scope validation.
`quota.js` reads `sources.quotas.items` with remaining_pct, observed_at, reset_at,
status/stale, source/provider,label/name,id,counter_scope,billing_mode,currency,note;
enclosing observed_at/source/status/stale are retained. Missing/invalid percentage
is unknown; missing/future/older-than-5min timestamp or stale flag cannot become
available capacity. Raw fields remain on projection. `sources.execution.counts`
and lower_bound are separate from quota. The exact deployed monitor's field
mapping still needs I0 comparison against its fixed producer snapshot; a missing
field deliberately stays unknown. Core usage reads existing usage_ledger by
host-bound attempt IDs, keeps billing modes and USD costs separate, and never
infers subscription price from token counts. All quota/usage controls are read-only.

Browser default export id `routines_guard`: owns routine,guard,guard-undo and new
routine-result actions. Existing CSS, mascot and shell layout stay intact. Uses
prototype ports for native runs/artifact rendering, preserves unrelated runs,
adds native-class routine/guard controls, consumes normal shell:render-panel,
polls at 60s and accepts routines_guard:refresh. Cleanup removes timer/listeners.
`routines_guard:projection` is a projection event, never a live acceptance receipt.
