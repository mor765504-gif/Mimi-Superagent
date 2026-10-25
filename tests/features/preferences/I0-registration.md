# U08 exact registration and consumer handoff

All code below is pending I0/C0 integration. No shared registry or migration was
edited. The lab must not open a Core Store; that is used only in isolated tests.

## Core owner-only socket

1. Assign the next actual migration number to
   `core/assisthub_core/ui26_schema_preferences.sql`; register it in `store.py`
   `MIGRATIONS` and `contracts.py:SCHEMA_VERSION` using the current integration
   baseline. No number is claimed here. SQL adds only `ui26_preferences`,
   `ui26_preference_requests`, `ui26_preference_consumers`,
   `ui26_preference_effects`.
2. Add `'ui26_preferences'` to `core_protocol.OPS`,
   `service_host.SERVICE_OPS` and `service_host.HOST_ONLY_OPS`.
3. In `CoreServiceHost.__init__`, accept `preferences_bindings=None`, and create
   `self.preferences = CorePreferencesHost(store, preferences_bindings or {}, self.clock)`
   after importing `CorePreferencesHost` from `.preferences`. Pass bindings from
   the trusted owner host configuration, through `server.py`'s host construction.
   Each opaque selector maps to exactly
   `{'principal': '<trusted principal>', 'profile': {'timezone': '<IANA zone>'}}`.
   Do not infer identity/timezone from a browser field or model argument.
4. In `CoreServiceHost.call`, after the existing host-only guard, add:

   ```python
   if domain == 'ui26_preferences':
       return self.preferences.call(request, privileged=privileged)
   ```

The complete IPC implementation and whitelist are in `preferences.py`, exported
as `CorePreferencesHost.call(request, privileged=False)`. Exact wire request:
`{'selector': selector, 'operation': operation, 'args': args}`. Operations:
`get`, `save`, `browse_decision`, `begin_effect`, `finish_effect`. The first two
are the only operations exposed by the browser adapter. Domain errors return
`preference_error` with code/status/details; no external errors become success.

## Lab mount

With the Core package on the host's Python path:

```python
from assisthub_core.core_protocol import CoreClient
from server.features.preferences.core_client import CorePreferences

app.services['preferences'] = CorePreferences(
    CoreClient(owner_only_socket_path),
    selector_by_principal,  # trusted host dict: verified principal -> Core selector
)
```

Existing feature discovery finds `server/features/preferences/feature.py` and
the default browser export `web/features/preferences/feature.js`. Browser-owned
actions: `pref`, `font`, `theme`, `roster-toggle`. The existing shell continues
to own `settings`, `drawer`, `scrim`, `panel`, `panel-close`, native layout and
calm transitions. No shared renderer replacement is needed.

Added routes (implemented here, not pre-existing endpoints):
`GET /api/features/preferences`, `PATCH /api/features/preferences`.
PATCH accepts only `{changes, expected_version, request_key}`. Identity always
comes from `request.auth`; timezone is resolved by the Core selector binding.

## Source consumers and scheduler

`deploy/mimi-bili/` was absent from fixed backend main. These are new concrete
HTTP consumers, not a claimed transplant of the unavailable independent bili
candidate. `BiliAPI` implements search, favorite and follow; external protocol
and account/live verification remain required. Never replace favorite/follow
with comments or U24 votes. No network request happens on import/construction.

U22 calls the actual functions in `deploy/mimi-bili/bili_job.py`:

```python
run_automatic(preferences_client, bili_api,
    principal=trusted_principal, profile=trusted_profile, keyword=source_keyword,
    threshold=source_rule_threshold, folder_id=authorized_favorite_folder,
    authorized=source_authorization_check)

rated_video(preferences_client, bili_api,
    principal=trusted_principal, profile=trusted_profile,
    video={'content_id': 'bilibili:' + actual_bvid, 'bvid': actual_bvid,
           'aid': actual_aid, 'mid': actual_uploader_mid},
    score=actual_source_numeric_score, rating_id=stable_source_rating_event,
    threshold=source_rule_threshold, folder_id=authorized_favorite_folder,
    authorized=source_authorization_check)
```

`preferences_client` is the implemented `assisthub_core.preferences.PreferencesClient`
over existing `CoreClient(owner_only_socket)`. Alternatively consumers hosted
inside Core can use `PreferencesService(existing_store)` without another writer.
`source_authorization_check(principal, operation)` must consult the actual U07
binding for `browse`, `collect`, `follow` and return an explicit boolean; the source supplies keyword, favorite
folder and numeric rule threshold. Neither a source scorer nor numeric threshold
exists in the supplied main snapshot. U24 up/down is deliberately not mapped.
U06 must supply native bvid/aid/uploader mid and align the stable provider+native
identity with this exact adapter contract (or request its owner-scoped mapping).

The three windows are local `[00:00,09:00)`, `[12:00,14:00)`, `[18:00,24:00)`;
defaults are browsing=true, collect/follow=true, proactive=false.

For proactive suggestions, U22 calls:

```python
ProactiveConsumer(preferences_client, HermesSessionClient(configured_hermes_base,
    headers=host_headers)).propose(trusted_identity,
        proposal_id=stable_scheduler_proposal_id,
        session_id=actual_allowed_session_id, prompt=actual_suggestion_prompt)
```

Import from `deploy/hermes/ui26_proactive.py`. `trusted_identity` uses mount-v1
`authenticated`, `principal`, `profile`, `allowed_sessions`; session identity
remains Hermes-owned. The client calls the fixed native
`POST /api/sessions/{session_id}/chat` with `{message: prompt}` and retains its
native completion receipt. No Runs API or invented session POST idempotency.
Stable proposal IDs must come from U22; reattempts use the same ID. Daily quota
includes pending/unknown calls, preserving the cap after a crash/timeout;
automatic retries of uncertain external effects are intentionally suppressed.
Known Bili refusals have separate failed action receipts. There is no invented
external cancellation/compensation or accounting reset.

## Required joint acceptance (not run)

After I0 wires the owner-only Core op and U07/U06/U22 producers, independently
run Luna high against the same collected candidate. Observe the actual next
browse, rating-triggered collect/follow, and proactive proposal after each saved
version; restart and toggle off/on to verify daily counts survive. External
account tests and cross-machine calls are C0's responsibility. Credentials and
real external sends were not used in this worker run.

## Rollback

Use a scoped normal revert. Remove feature/consumer registration first, retain
the additive Core tables and their counters/receipts. Never erase domain data or
reissue uncertain effects to imitate compensation.
