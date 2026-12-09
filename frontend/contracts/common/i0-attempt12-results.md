# I0 attempt12 — isolated external role-host controller lease lifecycle

Construction and bounded local verification only. C0 must collect this work and
rerun the same genuine external browser with fresh host state. External a12
VPS/provider/browser execution and independent acceptance are **NOT_RUN** here;
RC is not self-accepted. No Git mutation, delegation, SSH, provider request,
production action or product namespace edit occurred.

Fixed start: UI `921ea7659805085c7392a4e95f52bec095c97bdb`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. Native is the existing isolated
`c07501ec411b5364e5b12b7258c25a6a4c758545` copy with its retained patches.
[The verification receipt](i0-attempt12-verification.json) records actual working
file hashes, OS, commands, exits and evidence paths, separately from Git HEAD.

## Change and authority boundary

`tests/integration/ui26/role_candidate.py` now pins the original bootstrap
controller context before opening P1 state. At startup and every native lease
renewal interval, it checks existing controller lifecycle state and calls the
existing host-only `Store.renew_controller_lease` with that exact principal,
repository, epoch and Authority object. A single Event/Thread belongs to this
isolated host; it does no model work, dispatching, recovery or successor
activation. It exits on lifecycle loss or renewal failure, reports that failure
and uses the existing native stop-writes primitive for its original binding.
It never discovers/adopts a replacement owner or epoch.

The executor-scoped `ControlClient`, grants and `ControlDispatch` target path
remain unchanged. NativeRole resolution, P1 admission/fencing, native model
lock and refusal accounting remain on the actual existing path. There is no
expiry bypass or stale-error suppression. P1 remains ADVISORY.

Close signals the Event and joins the maintenance thread before stopping native
controller writes and closing the P1 socket/Store. Join failure is an error;
resources are not closed beneath a live maintenance thread. Close is
idempotent. `model_host.py` retires this controller lifecycle before native
runtime teardown, and cleans up native/memory ownership if role construction
fails. This wiring applies only to the explicit `--isolated-test-roles` host.

The native Lease contract requires exactly 60 seconds TTL / 20 seconds renewal;
it has no legitimate short-TTL parameter. Tests therefore use those actual
values and real wall/monotonic clocks. No clock freeze, accelerated clock,
patched deadline or modified native contract is used.

## Verification

The final candidate commands and results are in the linked JSON receipt.
The local model leaf is loopback HTTP; seats, identity, role availability and
text are labelled synthetic. Imported native AIAgent/API/SessionDB, actual
Core, actual P1 Store/Authority/AF_UNIX service and mounted browser features
are used. macOS results do not certify Linux/VPS execution.

- Lease tests exercise close/join/idempotence and persisted stop-writes;
  actual native stop-writes; host revocation of the original controller;
  halted maintenance followed by real expiry and refused renewal/admission.
  Each refused target dispatch leaves P1 operation count unchanged. The
  revocation fixture removes authority and creates no successor/new grant.
- FD API/browser verification runs the unchanged 24-check role/group API
  journey with four native turns and the unchanged 14-check browser journey
  with two native turns. The browser host sits idle for 65 real seconds before
  browser launch; lease readbacks prove native renewal of the same owner/epoch
  across the initial 60-second TTL. Actual targeted role/group sends then pass.
  Existing refusal checks preserve native-agent/P1/model-leaf counts.
- Tools remain empty, token/iteration caps stay 4096/4, and the secret/token
  scans and open token-pipe handoff remain enforced. Existing App deletion/
  scope and GenUI behavior checks remain in the journey; their assertions and
  domain implementations were not edited.
- Four changed Python files parse; scoped diff whitespace/scope review passes.
  Backend and product namespace files are unchanged from the fixed baseline.

Private evidence lives under `.local/i0-attempt12/`; state/databases and browser
profiles stay private. The initial missing-maintenance-thread regression FAIL
is retained in `logs/lease-red.log`. One direct startup check encountered a
native macOS `sysctl kern.bootsessionuuid` permission failure; a direct native
read and subsequent unmodified tests succeeded. That observation is retained
as an OS failure, not converted into a product PASS or bypassed with a fake ID.

## Preserved a11 evidence and C0 collection

Read-only originals remain at
`~/.control-plane/lanes/ui26/results/private/I0-a11-real-browser/`:
`report.json`, `remote-host.log`, `remote-receipt.json`. The browser report's
three `journey.checks` prerequisites are PASS; its overall status stays **FAIL**
with first target send HTTP 409, `P1 stale: controller lease expired`. No target
model admission occurred in that run, as supplied by C0. C0's prior actual API
24-check/four-turn PASS remains its original scoped evidence.

Collect only these four executable files and the two a12 report files:

- `tests/integration/ui26/role_candidate.py`
- `tests/integration/ui26/model_host.py`
- `tests/integration/ui26/role_group_handle_check.py`
- `tests/integration/ui26/test_role_lease.py`
- `contracts/common/i0-attempt12-results.md`
- `contracts/common/i0-attempt12-verification.json`

C0 uses the unchanged [a11 external commands](i0-attempt11-c0.md), the same
selected runtime/model/credential FD/forwarding, a fresh empty `/tmp` host state
and fresh browser evidence/profile. Set `--remote-ui-input` to C0's collected
a12 UI commit; backend stays at the fixed SHA. `--isolated-test-roles` now owns
the native lease lifecycle automatically; no new external flag is required.
C0 stops the host through its existing clean SIGINT path after browser
collection, which executes the stop/join cleanup. This worker performs no
external rerun or acceptance.

Local reproduction (no provider/SSH):

```bash
/private/tmp/ui26-i0-a5-runtime/bin/python -s tests/integration/ui26/test_role_lease.py
UI26_NATIVE_ROOT="$PWD/.local/i0-attempt8/native-final" \
UI26_ROLE_EVIDENCE_DIR="$PWD/.local/i0-attempt12/new-fd-idle-browser" \
UI26_ROLE_IDLE_SECONDS=65 \
/private/tmp/ui26-i0-a5-runtime/bin/python -s tests/integration/ui26/role_group_handle_check.py
```

Rollback is removal of these scoped I0 test-host changes; omit
`--isolated-test-roles` for the existing ordinary model-only host. No domain
owner repair is requested. C0 owns collection/publication and sole STATE
updates. STOP_REQUESTED checks and final coordination-gate result are recorded
in the verification receipt; no acceptance milestone was changed.
