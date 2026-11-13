# Independent frontend audit

## Outcome

INCOMPLETE_AUDIT. One reproduced product defect and one executed baseline-test failure are recorded. The authority chain received a bounded semantic review. Full frontend semantic coverage remains incomplete, with exact file and missing-line inventories in coverage.json. Root must retain this distinction when integrating.

Only this audit directory was written. Product source, Git, deployments, browser surfaces and external messaging were outside execution. Tests used isolated synthetic state. Existing source assertions were preserved.

## Fixed objects and environment

- User-supplied integration baseline `c3e056288c7093af8f883533dcc2184ef86a90c0` has exactly 2,124 tracked frontend paths.
- This sibling worktree HEAD was `02963441d6fc5b8516a7d11adc9df60796bc7a60`, with 2,135 tracked frontend paths and uncommitted closure. The frozen frontend inventory has 2,145 files, including untracked inputs present at capture.
- Frozen frontend identity `c60c7212d28493af4574fc69c5ff7c772ba7bb834be260748e807344b5b4b957`.
- Full snapshot identity including declared backend test support and B/C interface notes `fa1d6e10dd5c5dc30d55b0e95da780ca62ecc9e570d4438850d8a2c7c1af23bf`.
- Identity algorithm is SHA-256 over sorted `path + NUL + file_sha256 + LF`. coverage.json records snapshot UTC time, source Git blob SHA-1, SHA-256, lengths, ownership method, read ranges, missing ranges and machine scan status for each file.
- Bytes reside under `logs/snapshot`. This is a per-file byte freeze of a moving uncommitted worktree, not a new Git candidate. Backend Python/SQL test support was copied in a second step, with its own per-file hashes. It does not establish a production or installed artifact identity.
- Local environment was Darwin arm64, Node v26.13.0 and Python 3.12.16. No real provider/model identity, usage or cost was measured. These remain UNKNOWN.

Critical frozen source hashes follow.

| Source | SHA-256 |
|---|---|
| frontend/web/features/gu_actions/actions.js | 798b831c6a1c9b4f44ed46249bd592d5d8542184f6b4959f31fc3170b2867d75 |
| frontend/web/features/gu_actions/feature.js | 76b4b683b7c48857cd8917a766f7288287dc50d8e4bdad9f538b63127b7817b0 |
| frontend/web/shared/genui-state.js | 21483597256bb2d975210147234114a90b47ff81e02a2e0f807c51099c20466e |
| frontend/web/shared/genui/renderer.js | 4f8405e0f6fbd7dbe428898133850c00030a52f2c3c3200653f5f27a7077b113 |
| frontend/server/shared/ui26_host.py | bea492f8e4f382abadbb65a43ec3cda5741a3d644dcde9ad24449c513b9af98d |
| deploy/hermes/ui26_blocks.py | 3d327337f49f8ad65bab2e49d794e98dcc5d813b603185779ad265e8cc275755 |

## Reproduced findings

### F1 — P2 — Disposing an active control queue leaves queued input and flush promises pending

`frontend/web/features/gu_actions/actions.js` lines 89–106 and 124.

When a write is in flight, dispose sets disposed and bypasses stop. When that write resolves successfully, its handler clears active and calls pump. pump returns immediately because disposed is true. It never rejects the pending targets or the idle flush waiters. The queued input and flush promises remain pending permanently.

The actual U14 consumer invokes queue.dispose on auth stale, auth retirement and teardown at `feature.js` line 54. A caller awaiting a pending edit can therefore remain unresolved after retirement. The reproduction observes one completed active write, zero additional writes and both pending promises still unresolved after completion. No unauthorized send was observed.

Run `node .local/audit-frontend-final/repros/queue-dispose.mjs` from the repository root. The script imports the frozen actual module. `logs/queue-dispose.log` records `active=fulfilled`, `queued=pending`, `flush=pending`, and writes `[1]`. Its successful exit means the defect was reproduced, not that the desired cancellation behavior passed.

Root/C should repair cancellation settlement while retaining the unknown/committed status of the already-issued write. This audit supplies a reproducer and makes no product edit.

### F2 — Existing I0 CSS baseline assertion fails on the GenUI checkpoint

`frontend/tests/integration/i0/import.test.mjs` line 9 compares the first 86,998 JavaScript string characters against an imported CSS digest. Expected `e0a8a14081d0c458b7dd7d7234191007ffeceaff18a68472c5a8bb107bfc7c2b`, observed `db473bb7bfcb91ce2897a6a345072d5932a3ecc5d5e75807028ac68fd4c9b6f2`.

The root baseline matches the expected digest. Checkpoint02963441 matches the observed digest. The scoped CSS diff changes GenUI meter/bar timing, button press behavior, pending motion and reduced-motion rules inside the asserted original prefix. This establishes the failing gate's causal change, not a visual product regression. The later HTML assertions in that same test are unexecuted after the first failure.

Root/D must reconcile the intended CSS changes with the baseline assertion and preserve an explicit reviewed scope. The failure remains FAIL here. Its suspected class is TEST_HARNESS for the stale immutable-prefix assumption. Visual correctness remains UNVERIFIED.

## Reviewed normal entry and authority contracts

### Entry, dependencies and HTTP

`frontend/index.html` loads `/web/shell/main.js`, which fetches `/api/context`, requires authenticated host facts outside fixture mode, constructs the runtime and mounts the prototype. It bootstraps target_role/groups through the generated dependency registry. Enterprise producers are imported on explicit demand. The full prototype implementation and enterprise modules remain residual semantic review.

The package has no npm dependency packages. Its lockfile contains the root package only. Python pins httpx 0.28.1 and PyYAML 6.0.3. Dependency declarations and selected adapter implementations were read. No package installation, remote vulnerability query, exhaustive transitive-dependency audit or build mutation was performed.

`tools/run-ui26.py` requires explicit backend, state-root and host factory inputs, selects Python 3.11+, sanitizes inherited environment, enforces synthetic-factory labeling and owns isolated Core state. `server/live_factory.py` validates host configuration, reads private credential references, uses host cookie verification and binds the existing profile/native bridge. This audit read source without opening credential files or starting that factory.

`server/app.py` binds loopback, restricts Host/Origin, constrains static paths, parses bounded API bodies and re-resolves auth per request. Feature routes reject unauthenticated callers outside fixture mode. HTTP tests below exercise those boundaries with synthetic auth. They do not exercise live login or session expiry.

### A — Native facts and Core materialization

U01 ChatService authenticates principal/profile and session, binds only a host HermesClient, verifies group membership/material receipts and uses its ordinary sender for U14 turns. SessionProxy forwards bytes and publishes parsed native events at frame boundaries. TrustedObservation validates explicit native links rather than inferring saved identity from text/order.

CoreBlockRepository.observe reduces final/terminal/identity facts and performs no Node rendering. Canonical membership verification remains on the trusted path. Core GET captures pending/native history facts, fingerprints paired JS, merges concurrent materialization, compiles outside Store's lock, verifies membership again and uses authority/lifecycle/pending-version/current-record checks before a short atomic transaction. Failure remains sticky even for late failure events. Cache scope, TTL, capacity, release and close paths were read.

NativeMessageSource requires saved assistant links, exact session/message/run correspondence and matching terminal run status. Browser metadata cannot create that evidence. Legacy records without adequate projection evidence remain inert.

The bounded 39-case A run covers the concrete Node-free SSE, materialization, CAS/concurrency, failure, lifecycle and recovery assertions in that selected suite. The original 42-case run and its three environment errors plus import-identity failure remain separately recorded.

### B — Preview, stale state and identity

ChatSession and ChatSender separate wire message IDs, canonical IDs and stable presentation keys, reject old-run/replayed sequence events, retain unknown outcomes and recover through history/run reads without automatic POST replay. Completion content replaces accumulated text. Successful stream status alone cannot invent canonical identity.

The renderer uses the shared append/full parser, UTF-16 segment offsets and the single catalog. The block store distinguishes draft and committed state, content generation, edit sequence, revision and native authority. Preview local controls can edit only validated closed declarations. Buttons and App stay inert until complete/valid/successful canonical Core confirmation. Descriptor changes isolate incompatible drafts. ACK processing preserves newer edits and revisions.

The mounted renderer schedules cooperative parse/DOM work and rejects stale readback using authority epoch plus current content/run checks. Auth stale/retirement invalidates the store and clears renderer caches. The source implements explicit message patching rather than intercepting thread.innerHTML. Full shell topology, scrolling, keyboard/composition/pointer behavior and device timing remain browser-level residuals.

B/C local notes were read only for agreed locator semantics. Actual generated attributes and U14 consumer source agree on presentationKey as a local locator, empty canonical ID in preview, separate stream ID and contentGeneration guard. Prior worker claims in those notes were not adopted as independent test results.

### C — Persistence and action authorization

Each block queue merges pending targets per field and serializes writes. Absolute Checklist values require authenticated capability support. Unknown outcomes and 409s trigger explicit readback and pause without toggle replay. PUT/readback must agree on the known next revision and committed state before ACK clearing.

A turn click captures draft/edit/content/identity barriers, flushes known edits and rejects later edits or external version changes. It checks current auth and current block eligibility again. Core resolves turn text/state from its persisted exact revision, records sending before the native effect and retains unknown receipts without blind resend. Copy stays local and waits for clipboard success.

Core action service and repository source were reviewed. The wider Core store/schema, profile route fencing implementation, invocation capabilities and native kernel remain test-support or unchecked source in this audit. The 4-case confirmation run is actual repository/JS-validator/adapter execution with synthetic native history. It does not establish live provider or production action authorization.

### App iframe

Reviewed source emits `sandbox="allow-scripts"`, excludes same-origin privileges and supplies restrictive srcdoc CSP. Preview never emits an executing iframe. The height bridge matches event.source to a mounted iframe with the exact sandbox and clamps finite height to 48–640. It exposes no action/tool dispatch. Morph returns before mutating iframe attributes, and keyed reconciliation attempts to keep App ancestors attached while rearranging siblings.

DOM node, WindowProxy, document marker, startup count, local state and load continuity were not observed by this worker. D owns the browser surface. App acceptance therefore remains UNVERIFIED in this report.

## Executed verification

All commands ran against frozen frontend source unless the first A discovery is explicitly qualified below. No existing test assertions were edited.

| Check | Actual result | Evidence and limit |
|---|---|---|
| `node --test tests/integration/i0/*.test.mjs tests/features/gu_actions/*.test.mjs tests/features/gu_renderer/*.test.mjs` in frozen frontend | FAIL, 82 passed / 86, exit 1 | logs/node-tests.log. Three candidate-path/environment failures and F2. |
| From frozen snapshot root, candidate env selects frozen frontend, `node --test frontend/tests/features/gu_renderer/{bootstrap-role,incremental-v11,u01-identity}.test.mjs` | PASS, 10 / 10, exit 0 | logs/node-corrected-env.log. Corrected cwd/env for those three files only. F2 remains. |
| `GENUI_C_ROOT=SNAPSHOT python3.12 SNAPSHOT/frontend/tests/features/gu_actions/test_confirmation_v11.py` | PASS, 4 / 4, exit 0 | logs/python-confirmation.log. Actual SQLite/repository/Node/route modules with native-history fixture. |
| Initial A discovery of `core/tests/test_ui26_genui_a.py` | FAIL, 42 executed, 1 failure / 3 errors, exit 1 | logs/python-authority.log. Two AF_UNIX path-length errors, missing airport_timezones.json in deliberately narrow snapshot, and original-worktree ProductRuntime import selected by cwd. This run lacks a coherent whole-suite candidate identity. |
| `python3.12 .local/audit-frontend-final/repros/authority-bounded.py` | PASS, 39 / 39, exit 0 | logs/python-authority-bounded.log. Correct snapshot cwd/import identity. Explicitly excludes the two inherited IPC cases and real host resolver case. Original errors retained. Whole A suite remains incomplete. |
| `PYTHONDONTWRITEBYTECODE=1 python3.12 .local/audit-frontend-final/repros/http-smoke.py` | PASS, 7 HTTP assertions plus SSE sequence/release | logs/http-smoke.log. Actual loopback App/SessionProxy with synthetic auth/upstream. |
| `node .local/audit-frontend-final/repros/queue-dispose.mjs` | F1 reproduced, exit 0 | logs/queue-dispose.log. Successful reproduction is a failed desired lifecycle assertion. |
| Read-only syntax/JSON scan | PASS, 648 files | logs/syntax-scan.json. Node --check, Python ast.parse and json.loads. These are SCANNED_ONLY unless separately read. |

The initial A socket tests use temporary absolute AF_UNIX paths longer than macOS allows under this mandated audit directory. The real host test also explicitly requests `/tmp`, outside this worker's permitted write set. That test was not repeated. No gate was declared optional or accepted by exclusion.

## Provenance and semantic coverage

Classification uses explicit directory role, adjacent generator markers, source manifest paths and byte comparison. Canonical location establishes maintenance responsibility, not original copyright ownership.

- 911 project-owned semantic candidates include source, tests, configuration and guidance outside marked artifact/vendor/assets paths. Of these 44 files were read fully, 1 partially, 611 only machine-scanned and 255 remain unchecked. The fully/partially read semantic range total is 4,867 lines out of 96,912 lines.
- Across all 2,145 frontend files, 47 were read fully and 1 partially. Read ranges total 4,958 lines. This is not full semantic audit coverage.
- 980 paths are historical test artifacts by explicit evidence/attempt/repair/CI/baseline directories. They may contain captured DOM, copied source, raw receipts and binaries. Path classification does not imply contents or secret review.
- 148 Hermes test-source files are mapped from the adjacent sources.json at the stable native suffix. Historical absolute prefixes were discarded for location matching. Every recorded SHA-256 matched the frozen local bytes. Adjacent UPSTREAM.md identifies NousResearch/hermes-agent `c07501ec411b5364e5b12b7258c25a6a4c758545` and its MIT license. These files were not manually reviewed. Three adjacent support/provenance files remain a separate bundle-support class.
- Four files are generator-marked outputs/lockfiles. Naming, generator ownership and the npm root-only lock were inspected. Complete output regeneration equivalence was not run because source mutation is outside this assignment.
- Twelve asset/provenance paths are classified using the Mimi asset receipt. Six inherited PNG artwork mappings are explicitly unknown in that receipt. This audit did not visually inspect or establish rights for the assets.
- 87 test-fixture/record files are classified conservatively by test location and extension. Their semantic provenance remains unverified except for any explicitly read ranges.

Exact residual paths, SHA identities and missing line ranges are in coverage.json. `logs/coverage-summary.json` groups them by component. The incomplete semantic workload includes prototype.js, enterprise finance/meetings/browser runtime, most U02–U26 non-GenUI features, most tests, most contracts/guidance and native dependency copies. The vendor byte match is provenance evidence only.

## Later delta and root handoff

Five frontend paths changed or appeared after the snapshot at the recorded delta check.

- frontend/web/features/gu_renderer/feature.js
- frontend/web/shared/genui/renderer.js
- frontend/tests/genui_d/integrated.mjs
- frontend/tests/genui_d/integrated_server.py
- frontend/tests/genui_d/normal_host.py

`logs/delta.json` records old/new SHA-256 for each. This audit's tests and read ranges apply only to frozen bytes. Those later changes require delta review and affected closure checks. No review status is inherited automatically onto them.

Root retains ownership of integration and NEXT. Required remaining work includes F1 repair/targeted regression, F2 scope-preserving baseline reconciliation, remaining semantic read coverage, shorter permitted isolated state for the unexecuted host/IPC nodes, review of later deltas, D's normal-entry/browser/App/performance evidence, and real-model ProductRuntime/Core normal-entry closure. Existing accepted historical results keep their original versions and scope.
