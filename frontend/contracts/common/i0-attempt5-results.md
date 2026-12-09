# I0 unified candidate attempt5

The exact 26 lab heads and 26 backend heads are locally merged with ancestry
preserved. Shared source wiring is prepared in the two designated candidate
worktrees. The candidate is runnable locally, but required joint paths fail;
CODE_INTEGRATED / RC_ACCEPTED / PRODUCTION_ACCEPTED are not claimed. C0 owns the
new scoped commits, push/publication and independent gpt-6-luna high acceptance.
No shared wiring edit was committed or pushed by this worker.

## Fixed sources and scope

- Lab branch `codex/ui26-i0`: merge head
  `06a23c151b83f2de7ccecc6e1e8ac60cfb3dec67`, plus the uncommitted I0 write set.
- Backend `.local/backend`, branch `codex/ui26-i0-backend`: merge head
  `4a7b2466e62e4002e2388534d342d5bfd07b4ecb`, plus its uncommitted shared write set.
- Every exact manifest producer head is an ancestor of its candidate. All local
  merges completed normally without conflicts; no feature-owner checkout changed.
  Lab `main` remains `9ae1cf96d2100e85f8e58ef78d535088d339df36`.
- PR369 `dbb2856a91266847e2d4f10c726ed036f702a28b` is merged in backend. Its actual
  patch has 12 files. The private patch and commit have the same stable patch-id
  `c99612870756901558f17aed17b90799450a6090`; byte formatting differs. Its original
  failure/CI history is not relabelled by local tests.
- U05 already includes the PR361/368 composition and schema20. Neither PR was
  cherry-picked again. Only U03's approved checker delta was mechanically applied
  for PR374 compatibility; its producer prompt was already in the U03 head. Full
  PR374 deployment/history documents were not imported.
- Final producer-head comparison against C0 STATE found no changes to these fixed
  heads. No floating branch or second merge wave was used. Exact inputs, merge
  commits, dirty source hashes and the authoritative STATE digest are recorded in
  [i0-attempt5-candidate.json](i0-attempt5-candidate.json).

## Shared source changes

`web/shell/feature-registry.generated.js` discovers all 25 actual browser entries;
U26 remains a server-only registration. The root imports all 26 Python features
and mounts 119 actual routes. Native HTML/CSS/JS, all original action switches and
component catalog remain in place. There is no framework migration.

`web/shell/runtime.js`, `prototype.js` and `main.js` compose real owner renderers.
Post-render decorators run after owner wrappers finish, with function identity
preserved for cleanup. U17/U18's shared workshop:refresh action invokes both
owners and reports either failure. The U01 before-render hook is installed.
Static connection/habit control definitions remain visible while source facts
and preference values come from the actual services. Sample domain records are
cleared in normal mode. Original CSS/static body checks pass.

`server/auth/host.py` and `server/shared/ui26_host.py` bind the host verifier to
current U07 principal/profile/session/seat facts. Active U02 group/side mappings
are projected from Core for U01/U13/U26; deletion revokes that access. Browser
identity fields/headers cannot grant it. The feature loader reuses an already
imported concrete module instead of breaking adapter class identity on reload.

Backend `deploy/mimi_cli/ui26_host.py` constructs actual Groups/Goals/Feed state,
connections, preferences, routines, generated blocks/actions and chat feedback on
the existing CoreServiceHost.store. It composes native materials, ASR, approval,
notifications and organization when the required real host ports are supplied.
There is no lab business database or second Core writer. The U14 sender calls
U01's actual authenticated request/preparation path; U26 is registered normally.
The shared Bilibili feed injection calls U07 read_binding before U06 reads/cache
and discards content after revocation. Today uses real goal/feed-state services.
Missing native ports fail visibly, without normal-mode sample fallback.

Core protocol/service allowlists now register the named UI26 host-only ops,
retaining the existing privileged socket check. U04's exact shared tracking tool
registration patch is applied. Existing service-group callers are rejected.

Core pending fragments are copied unchanged into final `schema_v21.sql` through
`schema_v35.sql`, registered in MIGRATIONS, with SCHEMA_VERSION=35:

| Version | Domain |
|---|---|
| 21 / 22 / 23 | connections / groups / task tracking |
| 24 / 25 / 26 | preferences / attachments / ASR |
| 27 / 28 | approvals / notifications |
| 29 / 30 | generated blocks / generated actions |
| 31 / 32 | actual organization / routines |
| 33 / 34 / 35 | goals / Feed state / chat feedback |

The U13 schema precedes U14's direct dependency. U17/U21 metadata remains in the
existing P5 Store; it is not a Core migration. New
`engineering/parallel_control/ui26_host.py` composes their native threaded/hold
handlers without replacing P5's state machine or starting an LLM worker.

The HTTP body allowance derives from Core's unchanged 100 MiB material policy,
including base64 expansion and JSON overhead. A 25 MiB original was actually
uploaded and read back over this path (>32 MiB encoded envelope). The separate
Core IPC frame limit remains unchanged; this is in-process material composition,
not a claim of a separate-process 100 MiB upload proxy.

`tools/run-ui26.py` exposes UI26_PYTHON / --python, requires Python3.11+ and the
pinned requirements, whitelists the child environment, creates isolated HOME /
HERMES_HOME and uses native memory continuity preflight. It refuses a populated
unmarked state directory or missing existing continuity. No global runtime,
production service, credential, runner or workflow setting changed.

## Observed verification

Current local environment: macOS arm64; Python3.11.16 in
`/private/tmp/ui26-i0-a5-runtime`; Node26.10.0. Package versions and exact commands,
exits and stdout paths are in
[i0-attempt5-verification.json](i0-attempt5-verification.json). The final common
suite and browser run use the delivered source. Browser evidence records both
merge heads plus dirty source hashes before and after execution.

| Check | Observed result | Evidence under `.local/i0-attempt5/` |
|---|---|---|
| Actual app/Core/P5 common checks | 10 PASS, 2 FAIL; exit1 | `delivery-common.log` |
| Original shell/import/runtime composition | 12 PASS; exit0 | `final-shell-node.log` |
| HTTP auth, raw response, executable unbuffered SSE | 10 PASS; exit0 | `final-shell-http.log` |
| Browser, desktop and iPad | 8 PASS, 1 FAIL; exit1; no uncaught exceptions | `browser-visual-gates/report.json`, PNGs |
| Real harmless-process stop/exit/release/resume | PASS; exit0 | `final-native-process.log` |
| Real isolated Git CAS and authoritative readback | PASS; exit0 | `final-native-git.log` |
| Scoped retired-source prompt/checker | PASS; exit0 | `final-brief-checker.log` |
| Strict terminal ACK/caller regression | PASS; exit0 | `strict-ack.log` |

The common suite includes synthetic prior schema20 -> registered migrations ->
reopen, with existing task rows and forgotten-memory tombstones preserved; a
second writer is refused. It also covers current auth, real owner-socket IPC,
normal chat/preparation/history/feedback, task complete/reopen, goals and Today,
Feed readback, guarded source revoke/cache invalidation, real materials and
routine pause/readback, formal/actual organization and native P5 hold/flags IPC.

The four ACCEPTANCE groups remain scoped:

1. Chat/history/injection and visible generated controls execute; group session
   grants/revocation execute. Core block history, control/action persistence and
   the complete generated next-turn path fail on the missing U01 observation
   hook. Target-role runtime grants/live model behavior remain separate.
2. Today/tasks/goals/Feed/memory use real Core services and readback. Actual Bili
   artifacts and domain-specific native source permission adoption remain with
   their owners; no live source completeness is claimed.
3. Materials, connection facts, notification reads and routine toggling execute.
   ASR native processing/recovery context, approval continuation and real account /
   delivery/timer behavior remain unverified or unavailable. The U12 notification
   decorator also fails generated-action composition in the actual browser.
4. Organization and P5 hold/flags native IPC execute. Actual harmless-process and
   Git effects are scoped lower-level checks. The browser U18-U21 companion
   routing through U17 is missing and is not accepted by those lower-level passes.

External Hermes/model HTTP, account observations and source artifacts are explicit
protocol fixtures. Application routes, domain services, migrations, persistence,
auth gates, native local P5/process and isolated Git effects are the actual
implementations. No fixture result is called live/RC/production acceptance.

## Required failures and owner handoff

Three concrete root causes remain red:

- U01 stream completion does not reach U13 CoreBlockRepository; blocks read back
  empty. The ordinary U14/U26 preparation binding does not close this persistence
  producer gap.
- U17's sole WorkshopControl rejects the mounted U18 task operation with
  UNKNOWN_CONTROL_OPERATION; companion routing/binding for U18-U21 is required.
- U12's broad message selector decorates GenUI descendants, nesting its
  notification-compose button inside U14's action button. DOM presence alone
  did not reveal this; screenshot review and the added actual browser assertion
  do. The desktop settings panel is within the viewport after its original
  animation completes.

Concrete paths, root causes, requested owner contracts and other fixed pending
repairs are consolidated in
[i0-attempt5-owner-requests.md](i0-attempt5-owner-requests.md). No U-owned source
or owner tests were edited. Initial failures and prior accepted evidence remain
preserved. Failed Core/control states and native protocol calls are kept only in
`.local/i0-attempt5/failed-states/`; do not add them to Git.

The final parallel_gate scheduling diagnostic timed out at45s, exit124. The
initial diagnostic reported no READY_IDLE work but stale I0-a4 receipt metadata
and some unverified GitHub reads. This is scheduling evidence, not a product
failure. I0 did not alter C0 STATE, receipts, README or dispatch another worker.

## C0 continuation and rollback

C0 must review/commit the exact lab and backend write sets, preserving the merge
heads above as input ancestry, then push through the authorized publication path.
An upload/docs commit does not retroactively change these tested dirty-source
baselines. Do not include `.local` databases, browser tokens, logs or raw sessions.

C0's same-candidate VPS preparation/SSH commands are in
[tests/integration/vps/README.md](../../tests/integration/vps/README.md), with
`stage-candidate.sh`. They archive exact committed inputs into a separate stage,
use synthetic Core/control state and an isolated whitelisted environment, and
preserve failure exits. I0 made no VPS connection. Real runtime/config/model-only
facts must come from C0; no production API compatibility is guessed.

Independent gpt-6-luna high acceptance is NOT_RUN for attempt5. Required GitHub
checks remain NOT_STARTED under the supplied billing/github-hosted constraint.
No runner/protection/billing changes, PR/main merge, production deployment/restart,
production DB migration, credential access/modification or real external send
was performed.

Rollback is a scoped normal source revert. Preserve existing domain data,
receipts, migration history, tombstones and evidence; do not drop additive tables,
clear unresolved intents or reset candidate/feature-owner history.
