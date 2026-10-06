# R5 Memory Consistency Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Tech Stack:** Python 3.11+, stdlib, SQLite, unittest; preserve repository-native patterns.

**Spec:** `../D0.2-CONSTRUCTION-DESIGN.md`

## Global Constraints

- Product baseline for the design is `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`; execution rebases onto the then-current integration base without silently changing this plan's semantics.
- No production deployment, VPS mutation, real sends, or secret reads are authorized by this plan.
- Do not modify shared `contracts.py`, schema migrations, or tool registry unless this plan explicitly says so.
- Use TDD: new regression must fail before the product change and pass after it.
- Run the focused suite first; run `python .github/scripts/run_required_tests.py <suite>` only for affected required suites before handoff.
- One logical, revertable commit per task.
- If implementation requires a shared contract not named here, stop and raise an I0 interface request instead of expanding scope.


**Goal:** Make Core context and `mimi_memory` agree on scope revision, withdrawal CAS, tombstone metadata, and next-turn prompt invalidation.

**Architecture:** Keep ordinary `get_context` privacy behavior: withdrawn content stays hidden. Add a host-bound memory snapshot read that exposes only active facts plus tombstone/version metadata. Compute scope revision from the append-only `context_events.id` sequence; do not add a new schema for revision.

## Review Focus

- Updating a low-version subject advances scope revision even if another subject has a higher row version.
- Stale forget cannot withdraw a newer correction.
- Tombstone metadata reveals no withdrawn summary.
- Same-session next turn no longer injects old summary after correction/forget.
- Different owner/scope revisions remain isolated.

---

### Task 1: Add Core memory snapshot primitive

**Files:**
- Modify: `core/assisthub_core/context.py`
- Modify: `core/tests/test_context_scope.py`

**Interfaces:**
- Create: `get_memory_snapshot(conn, *, owner_ref, scope, now=None) -> dict`.
- Return:
  - `scope_revision: str` from `MAX(context_events.id)` for that owner/scope, default "0";
  - `facts: list[dict]` containing non-historical/non-withdrawn rows;
  - `tombstones: list[dict]` containing only `subject_key`, `version`, `updated_at` (no summary/domain/source_ref).

- [ ] **Step 1: Write RED tests** for low-version update advancing revision and withdrawn content absence.
- [ ] **Step 2: Run** `PYTHONPATH=.:core python -m unittest core.tests.test_context_scope -v`.
- [ ] **Step 3: Implement snapshot as read-only query**; no schema migration.
- [ ] **Step 4: Run GREEN**.

### Task 2: Enforce withdrawal CAS

**Files:**
- Modify: `core/assisthub_core/context.py`
- Modify: `core/tests/test_context_scope.py`

**Interfaces:**
- Change: `withdraw_context` requires `expected_version` for non-replay withdrawal.
- Replay of an already-recorded identical request remains idempotent.

- [ ] **Step 1: Add stale-forget failing test**: correct subject to v2, attempt withdrawal with expected v1, assert `version_conflict` and active v2 remains.
- [ ] **Step 2: Run RED**.
- [ ] **Step 3: Implement CAS before UPDATE**.
- [ ] **Step 4: Run GREEN**.

### Task 3: Extend CoreContextPort for snapshots

**Files:**
- Modify: `deploy/hermes/plugins/mimi_memory/core_port.py`
- Modify: `deploy/hermes/plugins/mimi_memory/tests/fake_core_port.py`
- Modify: `deploy/hermes/plugins/mimi_memory/tests/test_provider.py`

**Interfaces:**
- Add: `CoreContextPort.get_memory_snapshot() -> dict`.
- Change: `withdraw_context(..., expected_version: int, ...)`.

- [ ] **Step 1: Update fake contract tests first** and confirm provider tests fail before implementation.
- [ ] **Step 2: Update fake port and protocol type only**; no product transport invention in this task.
- [ ] **Step 3: Run**
```bash
PYTHONPATH=.:core python -m unittest deploy.hermes.plugins.mimi_memory.tests.test_provider -v
```

### Task 4: Replace max(row.version) and refresh next-turn block

**Files:**
- Modify: `deploy/hermes/plugins/mimi_memory/provider.py`
- Modify: `deploy/hermes/plugins/mimi_memory/tests/test_provider.py`
- Modify: `deploy/hermes/plugins/mimi_memory/tests/test_isolation.py`

**Interfaces:**
- Provider consumes `scope_revision` returned by port; it no longer computes `max(row.version)`.
- After successful remember/forget/correct, the provider rebuilds the memory prompt block before the next turn from a fresh snapshot.
- Snapshot truncation occurs on complete serialized fact records, never mid-JSON-line.

- [ ] **Step 1: Add RED tests** for low-row revision change and same-session forget.
- [ ] **Step 2: Implement prompt rebuild helper** `_refresh_scope(scope: str) -> None` and call it after a successful remember/correct/forget before the next turn.
- [ ] **Step 3: Run memory suites**
```bash
PYTHONPATH=.:core python -m unittest discover -s deploy/hermes/plugins/mimi_memory/tests -t . -v
PYTHONPATH=.:core python -m unittest core.tests.test_context_scope -v
```
- [ ] **Step 4: Run required affected suite**
```bash
python .github/scripts/run_required_tests.py core/tests
```

### Task 5: Commit by boundary

Commit Core CAS/snapshot separately from provider refresh:
```bash
git commit -m "fix(memory): expose scoped context revision and withdrawal cas"
git commit -m "fix(memory): refresh prompt after context mutations"
```
