# Literature Acquisition Pipeline — working rules

> `AGENTS.md` is a symlink to this file, so Codex and Claude Code read the same bytes.
> Edit this file only; never let the two copies drift.

## Current v2 engineering scope and efficiency rule — 2026-09-13

This is the consolidated engineering repository. Read `STATUS.md`
and the current `work/t09-t13/WORK_STATE.json` plus task section. Preserve T08.
Do not repeat T00, T08 retrieval, full-history reading or whole-repository discovery
without a concrete change invalidating relevant evidence. Read only task code and
direct dependencies; reuse existing interpreters, artifacts and durable Readings.

One bounded executor owns implementation, wiring and affected tests. The coordinator
handles scope, integration and concise reports. At most two independent workers or
reviewers; no recursive delegation. One current writer per shared file.

Use a failing reproduction, then targeted and directly affected checks. Review each
delivery package once; after a fix, review the diff and affected path. Add blocking
checks only for an explicit contract or an identifiable failure and consequence.
Avoid speculative defensive requirements, repeated hashes, unchanged full-suite
reruns and new orchestration/budget infrastructure. Keep required protections
against duplicate writes, wrong scope and deletion of user assets.

The user removed dedicated quota thresholds and routine quota checks. Keep short
checkpoints and available actual usage evidence, not raw transcripts in prompts.
After final verified delivery, push code and reports to the configured GitHub repo;
keep private research data, PDFs, credentials and raw runtime evidence out of Git.

Ordinary research starts in its registered `outputs/<paper>` via v2 MCP/Skill.
Engineering delegation does not introduce a second research controller. The v1 CLI
is historical and must not take over a v2 Run.

## What this is
macOS-native academic literature supply chain: discover candidates → check access → acquire PDF →
verify PDF + identity → import to Zotero → verify attachment + fulltext → DONE. Durable SQLite state,
resumable, one retry owner.

## STOP — library login comes first
**Before starting any retrieval run, ask the user to log into their institutional library by hand in the
dedicated Chrome profile, and wait for them to confirm.** Do not run discovery, access checks, or
downloads against a cold session — every candidate will die at AUTH_REQUIRED and the run is wasted.
Re-check when resuming after a gap; institutional sessions expire.

- Until end of 2026: **Monash** (library / OpenAthens; campus network may need GlobalProtect).
- From early 2027: **CUHK** — re-confirm the login route with the user at the switch, do not assume
  the Monash path carries over.

Claude never handles credentials or MFA. The user logs in; Claude drives the already-authenticated
profile. This is the pipeline's `HUMAN_REQUIRED` state working as designed.

**Starting a session is one command — `scripts/start_session.sh`.** It launches the dedicated research
Chrome if it is not up, gives it a window (the CDP profile can be alive with zero tabs, which looks to
the user like nothing happened), opens the library, and runs `doctor --live`. Do not walk the user
through the flags by hand; a normally-launched Chrome has no debugging port and one cannot be added to
a running instance, which is why a plain "open Chrome" can never work. Override the library with
`LITPIPE_LIBRARY_URL` at the CUHK switch.

## Historical v1 runtime notes
- Python 3.12 comes from `work/test-runtime/bin/python` (venv over the bundled Codex runtime). There is
  no system python3.12 — macOS `python3` is 3.9 and cannot import this package.
- Tests: `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 work/test-runtime/bin/python -m pytest tests -q`
- CLI: `work/test-runtime/bin/python -m litpipe {doctor,discover,status,resume}`; `--live` probes loopback services.

## Verification discipline
Verify a hash **once**, write it into `docs/evidence/`, then cite the record. Do not re-run checksum
loops on artifacts that have not been rebuilt — run the real acceptance test instead.

## Delegation
One implementation writer per working tree; the controller stages and commits scoped paths. Subagents
never touch git. Fan out read-only investigation freely. See `~/.claude/skills/agent-routing/SKILL.md`.

## Accepted vs not
Passing fixture tests prove wiring, not live acceptance. Anything requiring Zotero, Chrome, a publisher,
or GlobalProtect stays UNACCEPTED until it has been exercised against the real service.

## Known interface traps (verified live, do not re-derive)
- `get_item_details` on an **attachment** key returns a hollow record — itemType `""`, every field
  empty, no path of any spelling. Use `get_content` to recover `filePath`. Fixture fakes that supply
  a `path` will pass while production can never reach ATTACHMENT_VERIFIED.
- A plugin XPI needs `applications.zotero.update_url` to be a schema-valid URL; a `data:` URL fails
  manifest normalization and Zotero rejects the install with no useful message.

## Ledger
Current status and open items: `STATUS.md`. Private continuation state: `work/t09-t13/WORK_STATE.json` and its plan-specific `.superpowers/sdd/` ledger. The older `.superpowers/sdd/2026-09-06-literature-pipeline/progress.md` is historical; do not restart from it.

## Delivery upload — standing coordinator rule
Every delivery, including checkpoints and acceptance reports, must be committed with scoped paths and pushed to this project's GitHub repository (`origin`). The coordinator verifies the remote commit and provides its link before reporting delivery. No repeated upload permission is required. Publish shareable reports; keep private raw evidence and canonical literature out of Git. Preserve the exact tested baseline in reports, and state any upload blocker truthfully.

## Git workflow
- GitHub `main` is the canonical integration branch.
- The local `main` checkout is a clean mirror of `origin/main`; do not develop directly on it.
- ChatGPT may make small documentation, architecture and repository-guidance edits directly on `main`.
- Claude Code, DSH, Codex and other coding agents must use a dedicated feature branch + git worktree for implementation work.
- One active task should have one primary agent/worktree owner.
- Background sync may fast-forward a clean local `main`, but must never modify active worktrees.
- If local `main` is dirty or diverged, automatic sync must stop rather than merge, rebase, reset or overwrite.
- Before finishing a feature branch, fetch the latest `origin/main`, reconcile explicitly, run affected tests, inspect the diff, then push and merge through the normal PR path.
- Do not use `reset --hard`, forced sync, or force-push as routine synchronization mechanisms.
- Production deployment state remains separate from GitHub `main`; do not infer that a merged commit is deployed.

Mental model: ChatGPT = control plane; GitHub main = integration truth; local main = mirror; worktree = construction site; coding harnesses = implementers.

## Codex Model Routing & Orchestration Protocol (2026-10-09)
Detailed diagnosis and orchestration reference: [`docs/guides/codex-runtime-orchestration.md`](docs/guides/codex-runtime-orchestration.md).

- **Unlimited vs Pro Quota Rule**:
  - **Unlimited Tiers (`gpt-6-astra` / `Extra High`)**: Default execution tier. All GitHub construction planning, design blueprints, architecture proposals, issue breakdowns, routine code changes, test suites, and terminal execution run here without quota limits.
  - **Limited Pro Tier (`ChatGPT Web — Pro`)**: Reserved strictly for high-difficulty bottlenecks, logical deadlocks, deep architectural puzzles, and complex mathematical/protocol implementations. Do not spend Pro quota on routine tasks.
- **Two-Phase Construction Discipline**:
  1. *Blueprint First*: When laying out new GitHub issues, multi-module features, or structural refactors, the agent must output a complete specification (affected files, interfaces, checklist, risk mitigations) before executing code modifications.
  2. *Live Local Execution*: All implementation actions occur directly on the local macOS worktree filesystem and terminal. Always verify changes using live commands before reporting completion.
