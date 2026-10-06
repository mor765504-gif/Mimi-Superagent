# R3 Scheduler Deadline Capacity Repair Implementation Plan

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


**Goal:** Ensure a task never consumes capacity after its due instant when the planner decides whether work fits.

**Architecture:** Fix the pure scheduling calculation only. Do not introduce PlanPatch or planner basis here. Preserve 30-minute granularity and existing day-level persistence.

## Review Focus

- Same-day deadline before afternoon excludes afternoon capacity.
- Deadline inside a work window clips that window.
- Deadline exactly on a boundary does not create post-deadline capacity.
- Multi-day tasks may use earlier days normally.
- Undated tasks retain current behavior.

---

### Task 1: Clip eligible capacity at due instant

**Files:**
- Modify: `core/tests/test_scheduling.py`
- Modify: `core/assisthub_core/scheduling.py`

**Interfaces:**
- Consumes: existing task `due_at`, work windows, commitments, current time.
- Produces: placement/capacity calculation where every allocated minute is <= due instant.

- [ ] **Step 1: Add T16 regression**

Add a test with due 10:00 local, a 09:30–12:30 commitment, 120-minute task, and afternoon free capacity. Assert only deadline-before capacity is considered and the task is unplaced/deferred rather than treated as fully placeable today.

Add boundary tests for due at 12:00 and no due date.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_scheduling -v
```

Expected: T16 regression fails.

- [ ] **Step 3: Implement due-clipped window accounting**

In the pure placement path, intersect each candidate work interval with `(-∞, due_at]` before summing usable capacity. Keep timezone conversion in the existing local timezone helpers; do not compare naive datetimes.

- [ ] **Step 4: Run GREEN**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_scheduling core.tests.test_day_plans -v
python .github/scripts/run_required_tests.py core/tests
```

Expected: `failed 0`.

- [ ] **Step 5: Commit**

```bash
git add core/assisthub_core/scheduling.py core/tests/test_scheduling.py
git commit -m "fix(planner): respect deadline-bounded capacity"
```
