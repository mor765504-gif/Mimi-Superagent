# Parallel workflow vNext — delivery record

## P0 checkpoint — 2026-10-04 (Asia/Kuala_Lumpur)

User supplied the approved execution instruction. Scope is repository implementation,
isolated Git/DB/process faults and PR/CI integration. Production SSH, deployment,
restart, service identities/credentials, real sends, private material transfer and
the 24 model-performance trials remain outside this authorization.

Guidance PR #168 is merged at `936a123fb05765252acb725455b5d51e2f98ee7f`.
Fetch at startup found no subsequent main changes. Relative to guidance's inventory
base `fe8b90d9`, only the guidance and its two index entries changed. Existing local
main and all active worktrees were preserved. Jeon PR #167 and Lark work are untouched.

### Tested candidate and scope

P0 code candidate: `941897b58f41139cd536018ed9ad9f164e76877d`.
Later report/CI commits do not relabel this tested code baseline.
Only `engineering/parallel_control/probe.py` and `tests/test_probe.py` implement P0.
`probe_runtime(HostBindings)` returns capabilities with provenance per execution
surface. `probe_parent_exit(private_root)` is an opt-in synthetic experiment.
Neither invokes a model, discovers credentials or modifies a product launcher.

Existing `adapters/p34_host/launcher.py` is a product MCP launcher;
`adapters/intelligence/codex_client.py` is a product subscription transport.
Neither is an engineering supervisor. Reuse the installed Codex CLI through a
host-bound adapter; do not copy product runtime or private launch material.
`vps-run.yml` already serializes its own workflow, but does not cover manual/local
entrypoints. No deployment entrypoint was executed or modified for P0.

### Observed verification

| Check | Result and evidence boundary |
|---|---|
| Behavioral RED | 11 tests reached assertions; 14 failures against callable stubs, not missing imports. Additional same-UID boundary assertion failed before implementation. |
| Implementer GREEN | 13 passed, zero skips, Python 3.11.16 on macOS 15.3.1. |
| Process smoke | Detached synthetic Python child survived parent exit, recovered stdout/stderr, and same-UID child modified a 0600 sentinel in a 0700 temporary directory. |
| Independent Luna attempt 1 | FAIL / ENVIRONMENT: all-readonly sandbox disallowed temporary fixtures; 13 setup errors, no behavioral assertions reached. Preserved, not reclassified as PASS. |
| Independent Luna attempt 2 | Fresh session, writable isolated temporary workspace with repository outside writable sandbox. Unchanged candidate and assertions: 13 passed, zero skips; repository clean before/after. Darwin 24.3.0 arm64, Python 3.11.16. |
| Linux | Not yet observed at this checkpoint; CI registration assigned to I0. |

Reproduction from repository root (use Python 3.11+):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3.11 -m unittest discover -s engineering/parallel_control/tests -p test_probe.py -v
```

Independent acceptance uses the same command with `TMPDIR` under an isolated
writable acceptance directory. The candidate tree remains readonly to its runner.
Raw runtime transcripts, environment records and private smoke artifacts stay
outside Git. This record summarizes observed command/session events; it is not a
second writable scheduler ledger.

### Actual model and platform boundaries

Runtime `turn_context`/`session_meta`, not configured labels, recorded C0 as
`gpt-6-astra / high`, workers as `gpt-6.1-sol / high`, and fresh CLI acceptance
sessions as `gpt-6-luna / high`; CLI version `0.160.0`, provider label `openai`.
Native spawn's advertised allowlist lacks Luna, so Luna acceptance used the
existing CLI. Existing route/account configuration was retained. Local auth shape
is ChatGPT subscription with no API-key field populated; this is not independent
attestation of the route's upstream model identity or monetary billing.

Same-UID bypass is demonstrated, so control remains **ADVISORY**. Native model
worker survival across C0 exit remains unknown. Synthetic Python survival does
not establish native hot succession. Keep **COLD** succession and automatic
takeover disabled. Effective current context occupancy is unknown; the observed
window capacity is 258400, below the design's 350K first threshold. Last-request
input usage and cumulative billing usage are not substituted for occupancy.

Three completed CLI calls (capability probe, failed acceptance, successful
acceptance) report respectively input/output tokens 22232/7, 219944/3210 and
128548/2321, including failed work. These are per-call terminal usage records,
not the whole engineering cost. Cached inputs are subsets, not additional tokens.
Total engineering consumption and money remain unknown at this checkpoint;
subscription tokens are not priced using API rates. No 24-run experiment occurred.

### First ready batch and gates

P1 owns contracts/schema/store/authority/socket service and its tests. Its approved
immutable v1 contracts are available to dependent worktrees; `RuntimeCapabilities`
is re-exported from P0. P2 owns supervisor/runner and real synthetic-process tests.
P7 starts offline calibration/metrics with the approved fixtures and must later
prove real P1 event connection. I0 exclusively owns shared registration/config/CI;
its early isolated CI hook enables platform testing, not full P8 acceptance.
P3 is next when a normal slot and stable state interface are available. P4 waits
for P1/P2/P3; P5/P6 follow P4; P8/P9 retain the approved DAG and fault gates.

| Layer | Status at this checkpoint |
|---|---|
| CODE | P0 verified on the fixed candidate; P1–P9 not accepted. |
| LOCAL_RUNTIME | P0 synthetic process and existing CLI model invocation observed; full supervisor/native lifecycle not verified. |
| ENFORCEMENT | ADVISORY; no ENFORCEMENT_VERIFIED claim. |
| PILOT | NOT_RUN; 24 trials require budget proposal and separate approval. |
| PRODUCTION | NOT_ENABLED; no production operations. |
| F01–F18 | Formal fault suite NOT_RUN. P0 smoke is partial prerequisite evidence, not closure of F05/F17 or any other F gate. |

Rollback P0 by reverting its code commit when no dependent code is using it.
No product state/schema or live entrypoint changed. For later control rollout,
stop new claims, preserve attempts/operations/epoch/evidence, reconcile accepted
unknown effects, and return to the existing scheduler; never clear state or
restart unknown operations to obtain a clean status.


## P1 acceptance and next candidates — 2026-10-04

P0 and I0 early CI registration merged in [PR #169](https://github.com/mor765504-gif/assisthub/pull/169),
main `9db86b9c`. Linux/macOS engineering 20/20 passed in Actions run 37138176122.

P1 merged in [PR #170](https://github.com/mor765504-gif/assisthub/pull/170),
main `8233c6650c3132897d23bacd059c93b081c9b893`.
Initial code `0ffafa22`, repaired code `80ae703f80c57646fd5459110d4bc4c93d10f814`.
The state/socket/authority package separates ordinary capacity from the I0 slot,
requires host termination proof, binds replay to authenticated provenance, retains
unknown operation claims, and rejects corrupted persisted events before startup.

Two independent Luna High nodes found two confirmed roots in the initial candidate:
forged terminal advancement and incomplete event-history startup validation. Sol
reproduced and repaired them; the same affected independent nodes then passed
focused regressions on `80ae703f`. A proposed uniqueness constraint on equivalent
evidence gates was a false positive and was retracted; mismatched assertion or
trusted producer still rejects proof. Required engineering tests passed 53/53,
zero skips on both Linux and macOS in [run 37140083165](https://github.com/mor765504-gif/assisthub/actions/runs/37140083165).
Existing required suites passed with their unchanged 24 optional skips. The local
host count also passed 53/53, but its raw log lacks embedded SHA provenance; the
CI receipt binds its own result to the exact candidate and PR merge combination.

Luna sandbox Unix-socket bind failures remain ENVIRONMENT for those local review
runs. Focused in-process revalidation and CI socket execution are separate evidence;
no assertion was weakened to erase a failure. Reviewers changed no candidate code.
Actual session metadata retains `gpt-6-luna/high`; Sol remains `gpt-6.1-sol/high`.
The approved subscription route is unchanged. Complete token/money totals are still
unknown; failure and review calls are included when available, never priced as API use.

P2/P3/P7 are pending independent acceptance and CI in draft PRs #171/#172/#173.
Their local combinations with current main passed respectively 74/74, 77/77 and
91/91, zero skips. These are different package combinations, not additive totals
or final acceptance. P4's required lease/checkpoint ports are frozen in CONTRACTS
and not yet implemented or accepted. With three integration candidates, new
noncritical feature admission is paused; the lease prerequisite may proceed.

CODE: P0/P1 and early CI accepted; P2–P9 not accepted. LOCAL_RUNTIME: synthetic
P0/P1 process/socket evidence only, full native lifecycle unknown. ENFORCEMENT:
ADVISORY. PILOT: NOT_RUN. PRODUCTION: NOT_ENABLED. F01–F18 formal fault suite:
NOT_RUN; prerequisite tests do not close the final gates. Rollback remains scoped
reverts before dependent activation; preserve DB/events/attempts/unknown effects
and use host reconciliation, never reset the state or mint replacement effect IDs.

## Final code delivery P2–P9 — 2026-10-04 (C0 handed to Claude Code)

After the user froze the previous C0 at 01:37 MYT ("routing problem"), Claude
Code took over as C0 at about 01:40 MYT and finished at about 02:55 MYT.

### Routing finding behind the freeze

Every Codex request on this Mac goes through the local `codex-chatgpt-web`
bridge (`openai_base_url = http://127.0.0.1:17841/v1`). Native model slugs
(`gpt-6.1-sol`, `gpt-6-luna`, `gpt-6-astra`) are forwarded unchanged to
`chatgpt.com/backend-api/codex`, and the request body rewrite does not change
the model. `chatgpt-web/*` slugs are served by browser automation of ChatGPT Web
(backend `gpt-5.6-sol/luna`). The bridge also enables "routed Web subagents" for
native `spawn_agent`. That is why session labels from the earlier native
subagents cannot prove their backend. From the takeover on, every worker and
reviewer ran as a separate `codex exec -m <native slug>` process, and each
`turn_context` was checked once.

### Merged

| Package | PR | Notes |
|---|---|---|
| P7 monitor/metrics/evaluator | [#173](https://github.com/mor765504-gif/assisthub/pull/173) | main+P7 112/112 before merge |
| P3 effects/target guard | [#172](https://github.com/mor765504-gif/assisthub/pull/172) | CI failure was a hard-coded local interpreter in tests (TEST_HARNESS); fixed to `sys.executable` |
| P4 leases/succession/context | [#182](https://github.com/mor765504-gif/assisthub/pull/182) | see repairs below |
| P5 scheduler/capacity | [#180](https://github.com/mor765504-gif/assisthub/pull/180) | |
| P6 integration/evidence | [#181](https://github.com/mor765504-gif/assisthub/pull/181) | see repairs below |
| P8 CLI/entrypoints/contract lift | [#183](https://github.com/mor765504-gif/assisthub/pull/183) | not wired into `vps-run.yml` |
| P9 F01–F18 acceptance drivers | [#184](https://github.com/mor765504-gif/assisthub/pull/184) | dry-run experiments only |

Final main `dd7a6131`: engineering suite 207/207, 0 skipped (macOS host); every PR
passed `engineering` on ubuntu-latest and macos-latest plus the existing `required` job.

### Repairs found by acceptance (product defects, each fixed by RED→GREEN)

- P6: a finalizer that only checked the target before an unconditional write could
  overwrite an advanced main. Non-CAS finalizers now stop before the sink with
  "manual final confirmation required" (found by independent Luna).
- P4: wire-level `activate_successor` became host-API only. Three P2/P3 tests moved
  to the host API with their original assertions kept. F07 now also asserts that
  the live lock holds under a valid lease and after expiry (found by host run).
- P4: `Lease` compared `expires-issued == ttl` exactly. On freshly booted CI runners
  `monotonic()` is only hundreds of seconds, where `(t+60.0)-t != 60.0` for 13–40% of t.
  The comparison now uses a 1e-6 tolerance (found by CI; local machine hit ~0.3%).
- P8: under `python -m`, `ControlHost` was defined twice (`__main__` vs package),
  so the wrapper always denied. It now has a single definition, and causes go to stderr.

### F01–F18 (synthetic, macOS 15.3.1 arm64, RC = main a41cc186 + P8 + P9)

PASS 17, FAIL 0, BLOCKED 1. F05 is BLOCKED because the independent-supervisor half
passed but the native CLI leader hot handoff does not exist, so it is not reported as passing.
Limits of the evidence that independent review recorded: F15/F16 simulate the
service identity with POSIX mode bits (no real service UID/ACL), and F10/F11
check scheduler proposals over snapshots, not many live workers. All scenarios
are SYNTHETIC_ONLY, ADVISORY_SAME_UID, with no models and no production. Linux was
covered by the CI engineering suite. The acceptance directory has not yet been
run on Linux.

### Models and usage (this delivery)

Sol `gpt-6.1-sol/high`: 9 runs (P4, P5, P6, P8, P9 and four targeted repairs).
Luna `gpt-6-luna/high`: 3 read-only acceptance runs (P5+P6, P4, P8+P9).
Totals ≈10.8M input tokens (≈92% cached) and ≈152K output tokens. The Codex weekly
window moved from 76% to 79%. Subscription use was not priced as API spend. No
paid-channel switch was made.

### Layered status

- CODE: P0–P9 merged, accepted for repository scope.
- LOCAL_RUNTIME: synthetic process/socket/lock evidence only; the real launcher and
  native multi-session lifecycle are not verified. Handoff is cold, at safe points only.
- ENFORCEMENT: ADVISORY (same-UID, not every entrypoint unified).
- PILOT: NOT_RUN. The 24-run comparison needs budget approval first.
- PRODUCTION: NOT_ENABLED.

### Remaining gates (need user approval)

1. Wire `deploy/gha/controlled-run.sh` into `.github/workflows/vps-run.yml`. This
   changes a production entrypoint.
2. A real host binding/service identity, and LOCAL_RUNTIME verification with the real launcher.
3. 24-run model comparison (6 tasks × 2 strategies × 2 runs) after a budget report.
4. Optional: run the acceptance directory in Linux CI.

### Rollback

Each package is a separate merge commit and can be reverted in reverse DAG order
(P9→P8→P6/P5→P4→…). Nothing is enabled in production, so reverting changes code
only. Do not reset control-state DBs or mint new effect IDs. Preserve
inflight/unknown records and reconcile them through the host.
