# AssistHub repository instructions

## Authority

For current work, read:
1. `README.md`
2. `docs/architecture/REPOSITORY.md` (repository control model)
3. `docs/architecture/LEAN_CORE.md`
4. `docs/program/NEXT.md` and `docs/plans/README.md`
5. the relevant component README/code
6. `docs/SERVER_STATE.md` only when dated deployment evidence matters

`docs/history/v4-architecture/`, `docs/history/baseline/`, old work packages, old PRs and `vps/` snapshots are historical or compatibility material unless the current Lean docs explicitly reuse them. The exception is `docs/architecture/CAPABILITY_COVERAGE.md`, which preserves the original AH-001…AH-112 product wording.

Do not revive an old architecture merely because its document is detailed.

## Repository control model

- This repository is the single source of truth. `assisthub-attendance` and `runcaihub-infra` were deleted on 2026-09-24 after verifying their content is here; change `attendance/` and `infra/` here.
- GitHub `main` is the control center. Construction happens on `area/<area>` branches in `.worktrees/<area>`; one primary writer per area. Merge a finished change group to `main` through a PR.
- Unlanded plans go to `docs/plans/`. Stage snapshots, drafts and freeze records stay in the area worktree, not on `main`. Superseded material goes to `docs/history/`.
- Agents never fill in secrets. When a step needs a credential, stop and name the variable and its location for the user. Request the narrowest permission/scope that works.

## Personal-project engineering discipline

- Default to one main implementer, one focused branch and one final review.
- Make one logical, revertable commit per meaningful change group; do not split work just to create process artifacts.
- Do not create duplicate specs, evidence JSON, handoff documents and ledgers for ordinary changes. A delivery note needs: what changed, what was actually verified, what remains uncovered, and how to roll back.
- Re-run only tests affected by code/interface/dependency changes. Unchanged areas do not need repeated full-suite validation.
- Pure documentation/history edits need diff/link/scope review, not product tests.
- Contract/interface changes need both sides checked and one cross-boundary smoke test.
- Persistence, permissions, external sends and migrations retain stronger negative/idempotency/recovery checks.
- Do not treat test count, document size, agent count or repeated hashes as progress.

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
