# AssistHub repository instructions

## Authority

For current work, read:
1. `README.md`
2. `docs/architecture/REPOSITORY.md` (repository control model) and `docs/architecture/PRO_FIRST_ENGINEERING.md` (current routing and run-continuity policy)
3. `docs/architecture/LEAN_CORE.md`
4. `docs/program/NEXT.md` and `docs/plans/README.md`
5. the relevant component README/code
6. `docs/SERVER_STATE.md` only when dated deployment evidence matters

`docs/history/v4-architecture/`, `docs/history/baseline/`, old work packages, old PRs and `vps/` snapshots are historical or compatibility material unless the current Lean docs explicitly reuse them. The exception is `docs/architecture/CAPABILITY_COVERAGE.md`, which preserves the original AH-001…AH-112 product wording.

Do not revive an old architecture merely because its document is detailed.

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
- Define acceptance packages during design; after RC, run independent nodes in parallel and dependencies in waves. Acceptance workers are read-only by default and never edit product code. Implementation and read-only review follow the dated routing correction in PRO_FIRST_ENGINEERING.md; Chat Pro is available for judgment, design and review when accessible.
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

## Execution policy (2026-10-10; corrected 2026-10-19)

[PRO_FIRST_ENGINEERING.md](docs/architecture/PRO_FIRST_ENGINEERING.md) is authoritative for model routing, useful native concurrency and run/session continuity. It supersedes the fixed Extra High/Pro 90/10 allocation and any inherited rule limiting ordinary Chat to advisory research. Other REPOSITORY ownership, evidence, safety and product-acceptance rules remain in force.

- The 2026-10-10 Pro-first decision removed fixed 90/10 quotas and the advisory-only restriction on Chat. Dated correction (user decisions 2026-10-02 / 2026-10-19): Claude Opus is C0 with three domain controllers, T1-Core / T1-MM / T1-Ingest. Sol 6.1 High implements through parallel headless `codex exec` with `features.multi_agent=false`, without native `spawn_agent` orchestration; one worker per ready package, constrained by DAG dependencies and write-set ownership. Haiku or Sol performs read-only review; Gemini 3.8 (agy) or Haiku handles cheap routine work. Chat Pro supports judgment, design and review when available.
- Execute already-decided local commands through deterministic host programs. Call an additionally metered model only for a bounded capability, latency, continuity or explicit model-specific need that Chat and programs cannot reasonably cover; record the reason and budget. Opus owns C0 coordination under the dated correction above; deterministic programs still execute routine commands and collect state. At Claude's five-hour quota wall, Sol automatically succeeds as controller and hands back after recovery; this mechanism belongs to the control plane, not this repository. Controllers hand off at approximately 300k current context, preserving a single integration authority.
- Preserve one task state, original owners and one integration authority. Handoffs carry fixed artifacts, evidence and the next unproved action; receivers check relevant assumptions instead of repeating completed investigations.
- The 24-hour profile in the policy is available for an explicitly authorized run, not activated by this publication. The original D0.2 R1–R7/I0 queue retired on 2026-10-12. Per the user's 2026-10-19 decision, vNext18 substantively restarts and repairs the unfinished D0.2 capabilities from 2026-10-18 against the fixed original 34-item matrix, preserving merged results. It is a new run, not a restart from the old initial index; see the [current entry and disposition](docs/program/NEXT.md#d02-disposition-2026-10-18) and [stable vNext18 plan](docs/plans/2026-10-18-vnext18/CONTROL.md). Current-context thresholds prepare cold succession; they neither spawn a new session nor certify live host integration.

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
