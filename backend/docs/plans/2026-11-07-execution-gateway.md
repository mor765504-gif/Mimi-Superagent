# Unified execution gateway implementation

Spec: Mimi-Superagent issue #13, approved for implementation on 2026-11-07.
Base: a8c5bd8a860888e3fa082d3178f9c6f9c534716f (PR #12 candidate). PR #15 targets that candidate, not main. No deployment or provider credentials.

## Goal and architecture
Use the existing mimi_orchestration Runtime, SessionDB, NativeExecutor durable bindings and Core authorization. Introduce a typed execution port/router and a separately supervised process bridge; preserve native Hermes as the default. Trusted host configuration selects CLI adapters; tool JSON never supplies executable paths, environment, credentials or permissions. AGY remains a restricted inference service, not a universal shell.

## Constraints
- No second scheduler/database, production changes, model defaults, hidden auto-approval, or arbitrary command parsing from task goals.
- Each attempt pins its backend and public configuration fingerprint. Missing/changed executors fail closed; unknown effects never automatically restart.
- System commands and autonomous CLI tasks are separate kinds. Local process groups are lifecycle controls, not a sandbox claim.
- Explicit host opt-in is required. Existing installed configurations continue on the native path.
- Keep current Persona/Memory/MCP/business contracts unchanged.

## Build/acceptance sequence
1. Execution port/router. Add tests for native pass-through, pinned routing, backend removal, forged references and same-attempt conflicts; observe RED then implement. Verify existing persistence/inputs/native tests.
2. Trusted process profiles and bridge. Test real temporary subprocesses for stdin input, clean environment, fixed argv, structured output, output limits, timeouts, cancellation, reauthorization, duplicate launches and cold unknown recovery. Reuse NativeExecutor's durable journal.
3. Host wiring and packaging. Resolve executor_ref from trusted execution profiles, keep native policy strict, assemble/retain bridges inside existing GatewayRunner; package new modules. Test actual host composition against the shared SQLite/Runtime with isolated collaborators.
4. AGY inference port. Reuse existing socket protocol with fresh per-call session and bounded timeout; no tools, no warm-session sharing across scopes, no gateway-side model defaults. Test real local Unix-socket server.
5. Regression/CI and delivery. Record exact tests and known baseline failures; no provider or production success claims. Replace development source artifact workflow with normal test-only CI. Publish source changes to PR #15 and update #13.

## Review focus
- A repeated or changed request must not switch a bound attempt or launch twice.
- Revocation, config changes and profile mismatches must not widen authority.
- Process exit alone must not prove business success or no residual child processes.
- Unsupported live input must be reported, not silently replayed or marked consumed.
- Crash windows preserve UNKNOWN and resource reservations; no blind PID attachment.

## Scope of this code delivery
Implement the shared foundation, real process/inference adapters and runtime attachment. Live provider/version qualification, full OS sandbox policies, replacing every existing terminal/MCP path, new UI management pages and 24-hour physical-host acceptance remain separately measurable rollout work. Do not label these as complete from unit tests.

## Baseline
On local Python 3.13, the existing focused suite has 50 PASS, 1 SKIP and a pre-existing failure in test_takeover_between_inflight_commit_and_coroutine_dispatch_fences_start. Full native tests additionally require the pinned Hermes checkout. Preserve and report these observations; they do not authorize weakening existing assertions.


## Implemented and locally verified
- Typed process profiles, stable backend fingerprints, compatible executor router,
  real POSIX process supervision and restricted AGY infer_once adapter.
- ProductRuntime/MimiKernel private opt-in wiring, current Core authority checks,
  same-host bridge retention, installed finite payload and existing progress refs.
- Preserve native v1 tool schema and single SessionDB writer. No process config
  or credential is added to source or enabled on a live installation.
- Fixed the reproduced dispatch-turn fencing defect: Python 3.11+ wait_for may
  run a coroutine inline; an explicit Task restores the intended writer takeover
  boundary. The original failing regression now passes without changing its gate.
- Review tightened inference authentication to the connected kernel peer UID,
  required separate private HOME for agent_task, rejected unsupported context/
  amendment consumption, and retained UNKNOWN for cold lost executions.

Validation on local Python 3.13.5: **99 passed, 5 skipped, 4 subtests passed**.
Run the exact commands in `.github/workflows/execution-gateway.yml`. The skipped
native input / full ProductRuntime tests require the pinned Hermes fixture,
which was not available in this container. The new tests do run actual subprocesses,
Unix sockets, Core authorization, original Runtime/Store, dependency advancement,
same-host writer takeover and extracted-module imports. Provider event streams
are controlled fixtures, not real Codex/Claude/Gemini or AGY model responses.
The broader installed native-consumer test's explicit file allowlist was extended
by exactly the five new runtime modules; its physical pinned-kernel gate remains
unchanged and is not claimed run here. No full repository or production acceptance.

Repository delivery uses a branch-scoped, checksum-checked patch transport when
local authenticated Git is unavailable. Any temporary apply workflow and transport
are removed from the delivered tree; final CI remains read-only. No force push,
automatic merge or production deployment is part of this change.
