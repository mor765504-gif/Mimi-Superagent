# U01 targeted repair attempt 2

Targeted local checks: PASS across the affected checks below. Independent Luna
review, Git publication, RC/live and production acceptance: NOT_RUN, C0-owned.
No Git command, delegation/native agent, Superpowers, production operation,
credential access, real send, browser check or full suite was performed.

## Fixed inputs and source preservation

C0 supplied U01 lab `72a44ae04682454ff448b76d38bd98d2f2e60a9d` (PR 1), backend
`f81e664b01316fe0de7e574e77d4900167c0afe6`. Producer inputs:

- U02 lab `07e7f68d39ba5429d8c972b1c503debf51a666ba`, backend
  `71a508929e94eaf649b7feb64e579cd94d2a1c2b`.
- U26 lab `ede34ac717abc332020a27edbec2194d16c2dbfe`, backend
  `607e393841a0c95b84774e0b30cfa3dc587c899d`.

These version identifiers are C0 inputs, not a new Git/remote verification.
Actual consumed producer files and U01 delivery sources have SHA-256 hashes in
`evidence/repair-attempt2/source-manifest.json`. The directly consumed U02/U26
source/artifact hashes were equal before and after this repair. No U02, U26,
U14, U13, I0 or backend source was edited. STOP_REQUESTED was checked before
work and during execution; final observation is recorded below with the receipt.

## Observed failure and corrected behavior

The unchanged U02 `check_u01_binding.py`, without its requested-patch option,
failed on actual original U01: omitted `group_id` reached ordinary dispatch and
returned `DISPATCH_UNBOUND` instead of `GROUP_BINDING_REQUIRED`. The original
FAIL/exit 1 is retained in
`evidence/repair-attempt2/u02-check-output/binding-original-u01.{log,json}`.

U01 now checks trusted U02/Core session binding for every turn when the host
declares groups. Omitted, null, empty or substituted group IDs on a mapped group
reject with 403 `GROUP_BINDING_REQUIRED` before native history or POST. A proper
binding to a removed member rejects with `MEMBER_REMOVED`. Core still serializes
membership/version checks through actual physical admission; recursive U01
authorization uses U02's existing scoped admission context and does not reacquire
the Core lock. The real P1/ControlClient test observes Core's non-reentrant lock
held at native POST, a concurrent removal waiting, the admitted operation
completing, and the next removed-member turn rejecting without any native call.

Legitimate authorized main and side sessions remain ordinary sends after Core
returns no group binding. Unknown sessions retain `SESSION_FORBIDDEN`. A declared
groups feature/config without a usable Core or U02 adapter rejects with 503
`GROUPS_CORE_UNAVAILABLE`. Standalone hosts with no group domain retain their
existing explicit native-session grants; missing authority in a declared groups
host never becomes sample success.

## U26 and U14 actual producer connection

The existing streaming U26 hook was present. It now maps actual producer
permission/capability errors to 403/503 before native requests, and refuses a
declared-but-missing U26 service. Browser instructions/system_message, capability
and identity fields remain rejected by U01 payload validation.

The promised U14 normal request port was missing. U01 now exports
`app.services['u01_authenticated_request']`, using its existing HermesClient,
session authorization, busy lock, native history and shared preparation path.
It accepts session history or ordinary message-only normal/stream chat, with no
new public endpoint, model/runtime or arbitrary proxy. Both send modes call the
real registered U26 `prepare_session_chat` after authorization and before native
dispatch. The hook is resolved per turn, so U26 can register after U01. Host
instructions are appended once; existing host model/persona/tool handling stays
in the existing native path. No second catalog or internal Hermes hook was added.

Captured outbound requests prove real U26 invocation on streaming chat, normal
chat, and actual U14 `NativeSessionSender`. A further test uses actual U13/Core
persisted controls, updates `h` to 4, submits through actual U14 CoreActionService
and U01, captures `Read 4 hours` plus the trusted capability instructions in the
native normal POST, and verifies repeat submission produces no second POST.
The U14 native completion and history IDs remain intact. U01 already consumes
U14's `chat:refresh` via ordinary history recovery; that web path was not edited.

Captures are synthetic fixture content only:

- `evidence/repair-attempt2/native-outbound-fixture.json`
- `evidence/repair-attempt2/u14-core-outbound-fixture.json`

## Actual commands and exits

All commands ran from this U01 worktree, using Python 3.11, with
`PYTHONDONTWRITEBYTECODE=1 NET=1`. The affected-check collector additionally sets
`PYTHONPATH` to this worktree's `.local/backend`. Exact executable paths, arguments,
environment, exits and log locations are in `evidence/repair-attempt2/verification.json`.

| Actual command | Exit/result | Evidence under `evidence/repair-attempt2/` |
| --- | --- | --- |
| `python3.11 tests/features/target_role/run_u02_checks.py binding` on original source | 1; expected regression FAIL | `u02-check-output/binding-original-u01.log` |
| Same binding command on repaired actual source | 0; 1 PASS | `u02-binding.log` |
| `python3.11 tests/features/target_role/run_u02_checks.py consumer` | 0; 3 PASS | `u02-consumer.log` |
| `python3.11 -m unittest discover -s tests/features/target_role -p test_adapter.py -v` | 0; 6 PASS | `u01-adapter.log` |
| `node --test tests/features/target_role/chat.test.mjs` | 0; 7 PASS | `u01-chat-session.log` |
| `python3.11 -m unittest discover -s .local/backend/tests/ui26/target_role -p 'test_*.py' -v` | 0; 3 PASS | `u01-dispatch-contract.log` |
| `python3.11 -m unittest discover -s tests/features/target_role -p test_repair.py -v` initial 5-test run | 0; 5 PASS | observed command output; next row preserves these five test names |
| Same repair command after adding full U14 Core path | 1; those 5 PASS, U14 renderer subprocess exceeded its existing 15s timeout | `u14-core-initial-failure.json` |
| Same repair discovery filtered by `-k test_actual_u14_core_next_turn` | 1; outer collector exceeded 180s, no PASS claimed | `u14-core-recheck-timeout.json` |
| Targeted U14 diagnostic command, unchanged producer/test assertions, faulthandler enabled | 0; 1 PASS in 1.701s | `u14-core-diagnostic.json`, `u14-core-diagnostic.log` |
| `python3.11 tests/features/target_role/verify_repair.py` | 0; bounded five-command collector | `verification.json` |

The U02 runner executes the original checker file through runpy, with no
`--with-requested-patch`, no source replacement and no assertion changes. Its
only interception redirects the checker's automatic evidence/patch-file writes
into U01's own evidence directory, preserving U02's write ownership. The checker
reports `source_mode=current-u01`. Consumer tests likewise execute the original
U02 test source against the actual U01 module. The renderer timeout history was
preserved; no U13 timeout, Node runtime or assertion was modified to obtain PASS.

## Changed paths and remaining live barriers

Production source: `server/features/target_role/feature.py`; integration notes:
`server/features/target_role/README.md`. Own tests/handoff/evidence only:
`tests/features/target_role/{test_repair.py,run_u02_checks.py,verify_repair.py,U01-repair-attempt2.md}`
and `tests/features/target_role/evidence/repair-attempt2/`.

C0/I0 still must compose these exact owners in the integrated host: bind trusted
U07 session grants and group Core authority, mount U26 and its existing generated
artifact/provider, and pass `app.services['u01_authenticated_request']` to U14's
NativeSessionSender/CoreActionService. U26 itself requires trusted allowed-session
grants; a Core-only grant absent from those facts is rejected, not fabricated.
U14's message-only ordinary envelope cannot bypass the required current group
and target binding for group turns.

These checks use actual U01/U02/Core/P1 and U26/U14/U13 code with temporary stores,
local Unix/loopback sockets and an explicit native HTTP/opener fixture. They do
not prove a real Hermes/model/seat turn, actual live channel output, final UI
behavior, CI, independent Luna acceptance, upload, merge or deployment. I0's
stable-seat chip rendering remains I0-owned and was not changed or browser-tested.

Rollback is a C0-owned scoped normal revert; preserve Core state, native history
and P1 receipts. No new migration or domain persistence was added. No further
browser/full-suite expansion is required for this permission repair.

Final STOP_REQUESTED check: ABSENT; affected verification complete, work stopped. Final receipt: `evidence/repair-attempt2/receipt.json`.
