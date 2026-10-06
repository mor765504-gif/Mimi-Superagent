# Stable Planner and Brief Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make replanning stable, change-driven and minimally disruptive while keeping Google Calendar a projection.

**Architecture:** Refactor scheduling around a pure planner snapshot/fingerprint and minimal day-plan diff. Keep computation local and deterministic; Core remains single writer. Brief becomes a read-only projection of canonical state and pending gaps.

**Tech Stack:** Python 3.11+, stdlib-first, SQLite, unittest; existing adapter/runtime dependencies only where explicitly named.

**Spec:** `../D0.2-CONSTRUCTION-DESIGN.md`

## Global Constraints

- No production deployment, VPS mutation, credential changes, or real external sends are authorized by this plan.
- Shared schema/contracts/registry have exactly one owner: I0.
- Do not add `case_steps`; Task/Waiting/Event remain step owners.
- Do not change MaterialRef v1 for Universal Intake.
- Google Calendar remains projection-only for v0.1.
- Research OS remains scholarly workflow authority until a consumer census proves a narrower change safe.
- New paths start shadow/read-only where possible; cut over one consumer path at a time.
- TDD for every product behavior; exact fixture-only target simulations are not product acceptance.
- One logical, revertable commit per task.


## Review Focus

- No relevant change means no day-plan rewrite and no new external calendar operation.
- Time boundary changes can invalidate a prior snapshot even when rows are unchanged.
- User-moved/locked work survives replanning.
- Stale plan basis is rejected.
- Brief never closes tasks or reinterprets mail.

---

### Task 1: Add pure PlannerSnapshot

**Files:**
- Create: `core/assisthub_core/planner_state.py`
- Create: `core/tests/test_planner_state.py`
- Modify: `core/assisthub_core/events.py`

**Interfaces:**
- `build_snapshot(conn, now, policy, horizon_days) -> dict`
- `snapshot_fingerprint(snapshot) -> str`
- Snapshot contains only relevant task/event/day-plan versions, policy revision/value, timezone, `evaluated_at`, `next_time_trigger`.

- [ ] Pin deterministic canonical fingerprint.
- [ ] Usage ledger or unrelated context writes must not change fingerprint.
- [ ] Midnight/earliest/deadline boundary changes next-time validity.
- [ ] Commit `feat(planner): add deterministic planning snapshot`.

### Task 2: Compute and apply minimal PlanPatch

**Files:**
- Create: `core/assisthub_core/plan_patch.py`
- Create: `core/tests/test_plan_patch.py`
- Modify: `core/assisthub_core/events.py`
- Modify: `core/assisthub_core/day_plans.py`

**Interfaces:**
- `diff_plan(existing, candidate, basis_hash) -> dict`
- Patch fields: `basis_hash,inserts,updates,retirements,unplaced,change_reasons`.
- `apply_plan_patch(conn, patch, now)` verifies current basis before writes.

- [ ] RED stale-basis and no-op tests.
- [ ] Preserve stable day assignment identities where business identity is unchanged.
- [ ] Do not delete/recreate all future `planned` rows.
- [ ] Run day plan/scheduling suites.

### Task 3: Add change-cost ordering

**Files:**
- Modify: `core/assisthub_core/scheduling.py`
- Modify: `core/tests/test_scheduling.py`

**Interfaces:**
- Hard constraints first, then deadline risk, manual locks, changed-task count, cross-day movement, balance.
- Avoid opaque learned weights; deterministic tie-breakers.

- [ ] Tests compare old feasible plan vs equally feasible reshuffle and assert old plan retained.
- [ ] Test meaningful deadline improvement allows a move.
- [ ] Commit `feat(planner): minimize schedule disruption`.

### Task 4: Brief is projection-only

**Files:**
- Modify: `core/assisthub_core/tools/brief.py`
- Modify: `core/tests/test_tool_brief.py`
- Add if needed: `core/assisthub_core/brief_revision.py`

**Interfaces:**
- Brief consumes Core state, source freshness, pending interpretations, last material notification revision.
- No mail semantic rule duplicated in prompt/rendering code.

- [ ] Same revision twice yields no new material-change notification.
- [ ] Stale source is shown as gap.
- [ ] Brief read produces zero business-table writes.
- [ ] Commit `feat(brief): render converged state revisions`.

### Task 5: Real implementation cross-boundary test

Extend `adapters/tests/test_gcal_projection.py`:
- unchanged semantic plan across two planner runs -> 0 GCal ops;
- user manual move + new deadline -> only necessary day keys change;
- concurrent phone edit -> drift, no overwrite.

Run:
```bash
python .github/scripts/run_required_tests.py core/tests adapters/tests
```
