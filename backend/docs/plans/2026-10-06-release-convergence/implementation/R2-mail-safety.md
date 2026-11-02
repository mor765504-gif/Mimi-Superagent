# R2 Mail Reconciliation Safety Repair Implementation Plan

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


**Goal:** Make the legacy mail reconciler fail closed so address/keyword heuristics cannot automatically complete a task or satisfy an unrelated waiting item.

**Architecture:** This is a safety repair, not the new semantic-mail architecture. Legacy heuristics may still generate `maybe` candidates, but canonical writes require stronger existing identity evidence. Full InterpretationProposal/Case work belongs to Wave S.

## Review Focus

- A sent subject containing task keywords but body/metadata not proving delivery cannot auto-complete.
- One counterparty handling two matters cannot satisfy both waitings.
- Existing Moodle exclusion remains.
- Dry-run returns candidates without writes.
- Existing strongly bound thread identity remains usable where available.

---

### Task 1: Remove heuristic task auto-completion

**Files:**
- Modify: `core/tests/test_reconcile.py`
- Modify: `core/assisthub_core/reconcile.py`

**Interfaces:**
- Consumes: `reconcile(now, tasks, waiting, sent_threads, inbox)`.
- Produces: legacy task matches as `maybe`, not `complete_tasks`, unless the input contains an explicit durable task/source binding already supported by the row shape.

- [ ] **Step 1: Add regression tests**

Add `test_keyword_sent_mail_is_candidate_not_completion` using a task and sent thread with matching address/keywords but no explicit task binding. Assert `complete_tasks == []` and one `maybe`.

Keep a positive control for an explicitly bound fixture if such a binding already exists; if no binding exists in the baseline shape, assert the legacy reconciler performs **zero automatic task completion** and leaves semantic completion to Wave S.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_reconcile -v
```

Expected: at least the new regression fails on current auto-completion behavior.

- [ ] **Step 3: Implement minimal fail-closed behavior**

Do not parse message bodies in Core. Demote address/keyword matches from `complete_tasks` to `maybe`; preserve evidence text and duplicate-group diagnostics for user review.

- [ ] **Step 4: Run GREEN**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_reconcile -v
```

Expected: PASS.

### Task 2: Stop same-counterparty waiting cross-talk

**Files:**
- Modify: `core/tests/test_reconcile.py`
- Modify: `core/tests/test_reconcile_command.py`
- Modify: `core/assisthub_core/reconcile.py`

**Interfaces:**
- Consumes: waiting subject/counterparty/last_event_at and mail thread/message metadata.
- Produces: `waiting_received` only when a durable thread/source relation uniquely identifies that waiting; otherwise a `maybe` item.

- [ ] **Step 1: Add failing two-matter test**

Create two waiting rows for the same address with different subjects. Feed one reply relevant to only one matter. Assert neither unrelated waiting is automatically marked received; ambiguous evidence is surfaced as `maybe`.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_reconcile core.tests.test_reconcile_command -v
```

- [ ] **Step 3: Implement unique-binding gate**

Remove address-only automatic receipt. If current stored inputs cannot provide unique thread identity, emit review candidate instead of canonical change. Do not add fuzzy subject thresholds as a replacement safety gate.

- [ ] **Step 4: Run GREEN and command-level write test**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_reconcile core.tests.test_reconcile_command core.tests.test_reconcile_replay -v
python .github/scripts/run_required_tests.py core/tests
```

Expected: `failed 0`.

- [ ] **Step 5: Commit**

```bash
git add core/assisthub_core/reconcile.py core/tests/test_reconcile*.py
git commit -m "fix(mail): fail closed on heuristic reconciliation"
```
