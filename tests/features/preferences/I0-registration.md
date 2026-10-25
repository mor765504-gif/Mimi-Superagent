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

Attempt 3 restores the actual pinned legacy Bili job/API; the old a1/a2 report
statements about an unavailable legacy source describe those earlier attempts.
Current exact producer contracts are in
[U08-a3-producer-contract.md](U08-a3-producer-contract.md).

- Existing Bili `main` retains keyword rotation, three-video round, digest,
  job-run count, rotating top/reply comment cadence and report. It checks current
  trusted identity, persisted preference version and U07 browse grant before
  cursor mutation and the round. Host supplies the installed absolute sibling
  `bili_round.py` and Python composition factory. The historical `/tmp` path is
  removed. The native job is not run against a live account in this attempt.
- Legacy API `client`, `aid_of`, `top_comments`, `post` remain; feature search,
  favorite, follow and native identity-resolution APIs are additive. CookieStore
  dependencies are loaded only when legacy `client` is actually called.
- `rated_video` receives separate video/author numeric scores and thresholds.
  `None` reports explicit pending policy/source. There is no numeric scorer or
  accepted threshold in legacy digest/round data; U24 votes are not converted.
  Actual `view` metadata must match native bvid/aid/MID before any action. Source
  authorization and preference are rechecked before writes. Stable rating event
  IDs preserve Core deduplication; unknown effects are never automatically resent.
- U22 owns native producer installation. Additive `ProactiveJobHook.run_native_job`
  wraps the pinned `_run_one_job_body` `run_job` invocation and calls the actual
  `ProactiveConsumer`. It preserves the original native tuple/options and leaves
  output/delivery/teardown to native code. On denied/replay, U22 must terminalize
  an explicit policy skip; it must never execute or deliver again. This native
  installation is not applied to shared/native files by U08.
- Existing direct Session API consumer and its accepted malformed/rotated receipt,
  restart/unknown reservation and daily quota behavior remain unchanged.

I0 retains Core migrations/registration and current host binding configuration.
Cross-machine and real account execution, plus independent Luna high, are C0's
responsibility. No extra scheduler or generic proactive chat sender is added.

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
