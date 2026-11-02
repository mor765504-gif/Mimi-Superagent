# U22 attempt3 exact I0 integration contract

Fixed inputs supplied by C0: lab `be2c5d1c7e0c628d138639efdc45340331979e9a`,
backend `88936bd7168cabc2f154bfa63f002d2b483c3c94`; native Hermes
`c07501ec411b5364e5b12b7258c25a6a4c758545`. No Git verification or shared edits.
Candidate bytes: candidate-files.json; native preimages: native/sources.json.

## Install the actual caller patches

Product addition is `deploy/hermes/ui26_routines_hook.py`. On I0's isolated
candidate only, with the backend and Core packages installed in the **same Python
interpreter environment used by both gateway and detached cron worker**, run:

```python
from deploy.hermes.ui26_routines_hook import patch_native
print(patch_native(actual_pinned_hermes_checkout, apply=False))
print(patch_native(actual_pinned_hermes_checkout, apply=True))
```

`actual_pinned_hermes_checkout` is an I0 trusted deployment path, not browser
input. This validates all three full-file SHA256 preimages before any write,
rejects other versions, and accepts only the exact generated postimage on rerun.
It patches existing `cron/executions.py`, `cron/scheduler.py`, and
`cron/scheduler_tick.py` in that isolated installed checkout. It never changes
this lane's shared `../sources` or creates another scheduler. I0 controls those
upstream install paths and any eventual host startup; this worker applied patches
only to disposable copies of the exact downloaded source.

Call sites:

* Native execution emitter -> `native_terminal(record)` outside the native
  monitoring exception suppression -> `RoutineConsumer.terminal(event)`.
  Native `id` -> run_id, `job_id` -> job_id, `finished_at` -> terminal_at;
  completed -> succeeded; failed -> failed. Claimed/running/unknown do not become
  successes or completed counts. Both normal completion and native recovery emit.
* Existing worker body has an execution ContextVar decorator; existing output
  saver is wrapped after the native cron.jobs import. It records the exact saved
  artifact path/digest under that execution ID before terminal publication.
* Existing `_write_usage_audit` is wrapped under that execution context. Its
  actual fire_id/tokens/ts/model/error are stored without inventing Core attempts,
  provider prices, billing mode, currency or zero for missing token values.
* Existing `cron.scheduler_tick.tick` is decorated. It replays/reconciles and
  invokes `RoutineConsumer.tick` before native dispatch admission and afterward,
  including the idle/draining tick. No new thread, loop, timer or scheduler.

## Core owner port and identity scope

Retain the original I0 Core registration contract in
`../I0-registration.md`: `ui26_routines` must be in OPS/SERVICE_OPS/HOST_ONLY_OPS;
the shared host calls the actual `dispatch_host` only after its owner-socket
privilege check, using the existing RoutineService and existing Store. The
original additive SQL fragment still needs its I0-assigned migration version.
This repair adds **no SQL/table/schema registration**: native evidence and coverage
are additive keys of existing `ui26_routines.state_json`.

The new host-only operations in the same domain are:

```text
native_evidence: {provider,job_id,run_id[,result_ref][,usage]}
native_terminal: {provider,job_id,run_id,status,terminal_at}
native_history:  {provider,job_id,completed,eligible,terminal_ids}
```

Same envelope: `{selector,operation,args}`. A **separate producer selector** maps
in trusted host configuration to mount-v1 identity plus `routine_producer: true`:
`authenticated`, exact `principal`, exact `profile`, current `allowed_sessions`,
current `allowed_seats`. The corresponding bindings retain exact principal,
profile, session_id, seat_id, timezone and provider/job_id. Ordinary browser
selectors omit routine_producer and receive PRODUCER_REQUIRED for these ops.
No new public browser route or model tool is added. Refresh/revoke both maps
with U07 scope changes; never derive seat/session/profile from a display name.

Set real Hermes and source-timer bindings `history_complete=False` initially.
Only the native snapshot/counter observation can promote Hermes coverage:
all retained attempts terminal completed/failed, infinite interval/cron repeat,
known native repeat.completed equal to the distinct Core observed count, and
every retained terminal ID present. It reads the full retained ledger snapshot,
not the native 500-row/timestamp-only pagination. Unknown, running, missing,
finite/preclaimed one-shot, reset/truncated/mismatched coverage stays lower-bound.
Do not predeclare a historically complete Bili timer. Core observation data
survives restarts; failed/successful first terminals count once, replays do not.

Usage read keeps exact explicitly bound `usage_attempt_ids` in the Core ledger
projection and returns native audit evidence separately in `native_items`.
Native execution_id <-> fire_id is observed within the native worker context;
Core attempt association is null, native coverage lower_bound, costs unknown.
Populate usage_attempt_ids only from a real existing Core attempt mapping, not
from session names, timestamps, job IDs or a fabricated equality to fire_id.

## Host factory, source adapters, result readers

Trusted environment, inherited by gateway and its native detached workers:

```text
HERMES_HOME=<one canonical actual source profile directory>
UI26_ROUTINES_HOOK_FACTORY=ui26_host_routines:build
```

I0 owns `ui26_host_routines` and imports/configures it through its existing host
bootstrap. The module must be importable in the gateway and detached worker's
interpreter even after Hermes' environment/PYTHONPATH sanitization. No secret
values belong in this module or in this contract. Minimal factory shape:

```python
from assisthub_core.core_protocol import CoreClient
from deploy.hermes.ui26_routines import RoutineConsumer
from deploy.hermes.ui26_routines_hook import (
    CoreNativePort, NativeRoutineHook, SourceTimerHook)

def build():
    port = CoreNativePort(CoreClient(actual_owner_socket), actual_producer_selector)
    consumer = RoutineConsumer(port, [{}])  # port resolves its fixed host selector
    timer = SourceTimerHook(consumer, actual_source_artifact_root,
                            actual_source_job_ids)  # omit when not configured
    return NativeRoutineHook(consumer, port, actual_profile_home,
                             actual_native_job_ids, source_timer=timer)
```

All `actual_*` are I0-provided constants/trusted current bindings. This port does
not open SQLite or another Core writer. No TCP port is allocated; use the existing
owner-only Unix socket, existing authenticated Hermes jobs transport and existing
monitor transport. `NativeServicePort(existing_service, producer_identity)` is
also available for a trusted same-process host; do not open another Store.

Core's `HermesJobs` uses its existing authenticated request(path,method,body)
transport to the actual `/api/jobs` list/get/pause/resume endpoints. Its
`result_reader` must be `NativeResults(canonical_home / 'cron/output')` on the
actual artifact host/root. Reader refs contain native relative filename and
observed SHA256. Root/job/file symlinks, traversal and cross-job references are
refused; descriptor-relative O_NOFOLLOW reads close the job/file symlink race.
A pruned/missing or same-second-overwritten native file fails explicitly rather
than returning the newer run's result. No result-body endpoint is invented.
If Core is elsewhere, I0 must place the reader at the real native artifact host
through its actual trusted transport; no cross-machine path availability is
assumed or implemented by an SSH shortcut.

One NativeRoutineHook is configured per canonical Hermes profile in each process.
Unbound jobs and other profile homes are ignored. I0 must allocate unambiguous
provider/job_id bindings; the current Core key has no extra profile namespace.
Do not combine colliding native job IDs from different profiles in that key.

## Dedicated source timer and U08 boundary

`SystemdTimers({source_job_id: exact_source_unit}, user=actual_scope,
result_reader=TimerResults(canonical_source_artifact_root))` remains a distinct
provider **systemd**, never a Hermes job. The source unit owns scheduling.
`capture_source_timer(root, job_id, trusted_command_argv)` is its ExecStart
capture wrapper: real INVOCATION_ID, actual child exit, actual stdout/stderr,
aware terminal time, immutable native invocation artifact and digest. A durable
started/unknown reservation prevents re-executing the same uncertain invocation.
The existing host tick's optional SourceTimerHook consumes these artifacts and
calls RoutineConsumer.terminal/tick; it does not start a second scheduler.

C0's runnable bounded Linux proof (not executed on Mac):

```sh
python3.11 .local/backend/tests/ui26/routines_guard/linux_disposable_timer.py
```

It requires Linux and an existing --user systemd manager, creates UUID-named
service/timer files only, verifies real enable/read -> native invocation/result
-> disable/read -> Core restart/replay -> enable/read, then disables/stops and
removes only its own units. It preserves its temporary Core/artifacts/command
log path. No production unit name is accepted. No SSH is embedded.

Read U08's published `tests/features/preferences/I0-registration.md` and a2
report. The latest owner instruction assigns the legacy Bili producer and
proactive-preference hook to U08. This repair neither edits those files nor
replaces that producer with its own scheduler/consumer. U08/I0 still supplies
actual native bvid/aid/mid, numeric score/threshold, stable rating/proposal ID,
current U07 authorization and its real next automatic/proactive source call.
An optional dedicated timer here is not evidence of Bili producer deployment.

## Remaining acceptance and rollback

C0 installs/collects the same hashed candidate, then requests focused independent
**gpt-6-luna high** and final real candidate composition. U22 does not spawn a
recursive/native reviewer or self-accept. Real Linux unit/managed detached
launcher, model-mode cron, live Bili/proactive/provider/monitor, U07/U11 and final
real candidate checks remain C0-owned; no local fixture or no_agent test changes
those gates. No STATE edit, Git, publish, production, credential access, SSH or
real external send occurred here.

Rollback: scoped revert of U22 source and generated three native call-site
patches, plus removal of I0's hook factory/registration binding. Preserve existing
Core state/run/request/evidence JSON and source output/invocation artifacts.
Do not drop tables/data, reset counters, reissue uncertain effects or resume an
unrelated/prepaused source. Test unit cleanup is only for the unique created names.
