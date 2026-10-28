# AssistHub repository instructions

## Authority

For current work, read:
1. `docs/program/NEXT.md` (current state, version/evidence labels and workstream pointers)
2. `README.md`
3. `docs/architecture/REPOSITORY.md` (repository control model) and `docs/architecture/PRO_FIRST_ENGINEERING.md` (current routing and run-continuity policy)
4. `docs/architecture/LEAN_CORE.md` and `docs/plans/README.md`
5. the relevant component README/code and the final evidence linked by NEXT
6. `docs/SERVER_STATE.md` only when dated deployment evidence matters

**D0.3 dispatch/resumption:** after NEXT, read [C0-RUNBOOK](docs/plans/2026-10-28-d03-enterprise/C0-RUNBOOK.md) and [DISPATCH](docs/plans/2026-10-28-d03-enterprise/DISPATCH.md) before planning or launching workers. These publish the user's event-driven 36-lane / up-to-40-total-agent instructions, desktop-only C0, same-controller-worktree succession preparation around 300k current context, and headless CLI for all other agents. The runbook pins the original CONTROL/PARALLEL/RUNTIME source; do not assume PR #416 is merged, restart an existing run, apply obsolete clock-based phase gates, or infer that documentation proves live capacity. Existing run authority, original deadline, budget, scope and accepted evidence remain intact.

`docs/history/v4-architecture/`, `docs/history/baseline/`, old work packages, old PRs and `vps/` snapshots are historical or compatibility material unless the current Lean docs explicitly reuse them. The exception is `docs/architecture/CAPABILITY_COVERAGE.md`, which preserves the original AH-001…AH-112 product wording.

Do not revive an old architecture merely because its document is detailed.

## Current-state reading contract (2026-10-28)

- NEXT is the single current-state entry; existing per-run ledgers remain authoritative for their own live run state. Do not create a parallel progress or acceptance ledger.
- Identify the exact repository, ref/commit, artifact and evidence date before a status claim. Integrated main, accepted candidate, deployed release and proposed design are separate objects.
- Read the final outcome, not only an earlier pending paragraph. A merged PR is not still unintegrated because its description retains a historical pending sentence.
- Preserve accepted assertions at their recorded scope. Reopen only the evidence invalidated by a specific code/configuration/interface/environment change or new counterexample; do not reset acceptance simply because a new conversation starts.
- Missing evidence in the current read is UNVERIFIED, not proof of a missing feature or product failure. Component README limitations may describe an earlier package; check later integration/acceptance before treating them as current blockers.
- Main is not deployment truth. When repo/live drift is recorded, name both versions and use dated deployment evidence for claims about the running system. Reading a report is not a new live probe or test run.
- User concerns and suggested optimizations are not confirmed defects. Keep persona runtime, persona content, context assembly and memory retrieval distinct; do not replace an accepted system merely to address an unmeasured hypothesis.
- When relevant state changes, update the affected NEXT row with its source and scope in the same delivery. Documentation-only edits do not invalidate unchanged product evidence and do not authorize runtime changes.

## Repository control model

- This repository is the single source of truth. `assisthub-attendance` and `runcaihub-infra` were deleted on 2026-09-24 after verifying their content is here; change `attendance/` and `infra/` here.
- GitHub `main` is the integration truth. Use isolated branches/worktrees per independently buildable package (`area/<area>` for a single package, or a unique package branch/worktree). An area is a responsibility boundary, not a global lock: disjoint packages in the same area may run concurrently. Each shared file/interface has one owner at a time.
- Workers write only explicitly assigned paths; they do not merge, push another worker's branch, or expand their scope. The controller owns integration, necessary diff review and final push/PR merge. Full rules: [REPOSITORY.md](docs/architecture/REPOSITORY.md).
- Unlanded plans go to `docs/plans/`. Stage snapshots, drafts and freeze records stay in the area worktree, not on `main`. Superseded material goes to `docs/history/`.
- Agents never fill in secrets. When a step needs a credential, stop and name the variable and its location for the user. Request the narrowest permission/scope that works.

## Personal-project engineering discipline

- Ordinary small changes default to one main implementer, one focused branch and one focused review. Large projects with independent packages may build in parallel; dependency DAGs and independent write sets determine concurrency, not a fixed worker count.
- Fix goals, non-goals, interfaces, Build/Acceptance DAGs, path ownership, acceptance and rollback before construction; workers implement the agreed design. Use ports/fakes/fixtures to unblock independent packages.
- Use deterministic progress checks and process/timer waits; models intervene only on changes, anomalies or semantic decisions. Two failure rounds without new evidence become `BLOCKED`; independent work continues. Close background CLI stdin (`< /dev/null`).
- Define acceptance packages during design; after RC, run independent nodes in parallel and dependencies in waves. Acceptance workers are read-only by default and never edit product code. All engineering roles follow the dynamic routing policy in PRO_FIRST_ENGINEERING.md; actual task needs and available capabilities determine the selection.
- Use the standard `PASS`/`FAIL` receipt and failure classes in [REPOSITORY.md](docs/architecture/REPOSITORY.md). Cluster root causes before assigning a Repair Wave; revalidate only affected acceptance nodes and downstream dependencies.
- Choose the lowest sufficient verification layer (unit → API → protocol → browser → Computer Use → human). Use Computer Use for UI issues and last-mile canaries; keep a risk-proportionate final E2E/canary for product releases and stronger readback/idempotency/rollback for high-risk effects.
- Make one logical, revertable commit per meaningful change group; do not split work just to create process artifacts.
- Do not create duplicate specs, evidence JSON, handoff documents and ledgers for ordinary changes. A delivery note needs: what changed, what was actually verified, what remains uncovered, and how to roll back.
- Re-run only tests affected by code/interface/dependency changes. Unchanged areas do not need repeated full-suite validation.
- Pure documentation/history edits need diff/link/scope review, not product tests.
- Contract/interface changes need both sides checked and one cross-boundary smoke test.
- Persistence, permissions, external sends and migrations retain stronger negative/idempotency/recovery checks.
- Do not treat test count, document size, agent count or repeated hashes as progress.

These are the current long-term rules. The historical [2026-09-29 COORDINATION](docs/history/2026-09-29-mimi-upgrade/COORDINATION.md) grants no construction authority; its periodic model supervision is superseded. The one-writer constraint in [2026-10-01 convergence CONTROL](docs/plans/2026-10-01-convergence/CONTROL.md) is local to that convergence project, not a repository-wide concurrency cap. Lean Core's single database writer is a runtime invariant and remains unchanged.

## Execution policy (2026-10-27 dynamic routing correction)

[PRO_FIRST_ENGINEERING.md](docs/architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration) is authoritative for model routing and run/session continuity. The user's current decision supersedes all earlier fixed role/model, reasoning-effort and service-tier assignments, including controller succession. Other REPOSITORY ownership, evidence and product-acceptance rules remain in force.

- The controller selects the model, reasoning effort and service tier for each task across control, implementation, review, acceptance, routine work and succession. No role has a preset model, effort or tier. Record the explicit selection in the existing task/attempt record; launchers must preserve it and reject missing or mismatched settings rather than silently applying a role default or fallback. Availability and support come from the actual host/model, not a hardcoded model list.
- C0 and T1-Core / T1-MM / T1-Ingest remain responsibility boundaries. Existing host construction uses parallel headless `codex exec` with `features.multi_agent=false`, without native `spawn_agent` orchestration; one worker per ready package, constrained by DAG dependencies, write-set ownership and actual capacity. Review and acceptance remain independent and read-only for product source. Sandbox and write grants are selected separately from model identity.
- Execute already-decided commands through deterministic host programs. Extra metered calls need a bounded purpose and budget within existing authorization. At a quota, availability or context boundary, select the successor's model, effort and tier explicitly or use that run's explicitly recorded successor selection. There is no fixed replacement model or automatic return to a particular model. Preserve one task state, original owners, deadline, cumulative budget and a single integration authority; hand off at approximately 300k current context or earlier if the selected model requires it.
- Requested settings and trusted observed settings are separate evidence. Unknown runtime values stay UNKNOWN; configuration and a model's self-report do not prove actual identity or tier. Receivers inherit fixed artifacts, valid evidence and the next unproved action rather than repeating completed investigations.
- The 24-hour profile is available for an explicitly authorized run, not activated by this publication. The original D0.2 R1–R7/I0 queue retired on 2026-10-12. vNext18 repairs unfinished capabilities against the original 34-item matrix while preserving merged results; it does not restart the old initial queue. See the [current entry and disposition](docs/program/NEXT.md#d02-disposition-2026-10-18) and [stable vNext18 plan](docs/plans/2026-10-18-vnext18/CONTROL.md). Repository publication and runner tests do not certify Mac control-plane dispatch or live succession.

## Hash/checksum policy

Use hashes where they are part of the actual protocol: Git object identity, content-addressed evidence, source-event idempotency, the shared Node/Python spool format, migration integrity, backup/package integrity and approval payload binding.

Do not refresh whole-repository or historical-package checksum lists after ordinary documentation edits. `docs/history/v4-architecture/SHA256SUMS` and `docs/history/baseline/source-sha256.json` describe historical source versions, not the current working tree.

## Source copies

`adapters/spool-node/spool.mjs` is the hand-maintained source. `attendance/moodle/lean_spool.mjs` is a Docker-build copy because the Moodle build context is local. When the source changes, synchronize the copy and affected fixture in the same change and run the related interoperability test. Do not otherwise touch the copy merely for cleanup.

## Safety and release boundaries

- No force push, reset of shared history, or silent deletion of unique branch assets.
- GitHub publication does not authorize VPS restarts, service deployment, database cleanup, network changes, credential changes or real external sends.
- Never commit secrets, sessions, private subscription URLs, passwords, auth state or unrelated personal content.
- Production claims require fresh observation or an explicit dated source.
- Keep old PostgreSQL/API/ops compatibility paths until their remaining consumers and rollback needs are gone.
- For `infra/`, also follow `infra/AGENTS.md`; its network-specific restrictions remain stricter.

## Persona (秘秘) work

人物卡、世界书和秘秘交互调优任务，先读 `.claude/skills/persona-coach/SKILL.md`。
唯一人物编辑源为 `deploy/hermes/persona/card.json`；修改人物不等于授权部署，不改变 Core/SRE 的工具权限。
评估线上人物前还须读 NEXT 的 Persona 版本行及对应部署报告；唯一编辑源不代表 main 的 card 与线上 bundle 自动一致。存在 repo/live 差异时，不自动用 main 重建并覆盖线上。
