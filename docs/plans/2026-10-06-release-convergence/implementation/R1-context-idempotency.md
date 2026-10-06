# R1 Context Idempotency Repair Implementation Plan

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


**Goal:** Stop a reused context `request_key` from silently acknowledging a contradictory context write while preserving safe exact replay.

**Architecture:** Keep context replay ownership inside `core/assisthub_core/context.py`. Do not add a generic idempotency service. This repair proves the reported T05 contradiction for the fields currently durably represented by `context_events`; this repair intentionally covers only payload fields durably represented by the current event log. Broader request-digest support belongs to a separate reviewed I0 change, not this branch.

## Review Focus

- Same key + same create replay remains `already_recorded`.
- Same key + contradictory summary is `idempotency_conflict`.
- Same key is still isolated by owner/scope.
- A later unrelated context version cannot turn a contradiction into success.
- Withdraw/close replay remains terminal and does not reveal withdrawn text.

---

### Task 1: Pin conflicting replay semantics

**Files:**
- Modify: `core/tests/test_context_scope.py`
- Modify: `core/assisthub_core/context.py`

**Interfaces:**
- Consumes: existing `_replayed(...)`, `upsert_context(...)`, `context_events`.
- Produces: stable receipt reason `idempotency_conflict` for a provably contradictory replay.

- [ ] **Step 1: Write the failing tests**

Add:
```python
def test_same_request_key_different_summary_is_conflict(self):
    first = self.write(request_key='rk', summary='submitted')
    self.assertTrue(first['applied'])
    replay = self.write(request_key='rk', summary='rejected')
    self.assertFalse(replay['applied'])
    self.assertEqual(replay['reason'], 'idempotency_conflict')

def test_same_request_key_same_payload_is_still_replay(self):
    self.write(request_key='rk', summary='submitted')
    replay = self.write(request_key='rk', summary='submitted')
    self.assertEqual(replay['reason'], 'already_recorded')
```

Also add an owner/scope variant proving the same literal request key can be used independently.

- [ ] **Step 2: Run RED**

Run:
```bash
PYTHONPATH=.:core python -m unittest core.tests.test_context_scope.ContextScopeTests.test_same_request_key_different_summary_is_conflict -v
```

Expected: FAIL because current code returns `already_recorded`.

- [ ] **Step 3: Implement replay comparison**

In `context.py`, make replay lookup return the original `context_events` command/summary/lifecycle/version together with the current context row. In `upsert_context`, compare the replayed event's durable business payload before returning `already_recorded`; return `idempotency_conflict` when the same key is reused for a different summary/lifecycle.

Do not infer equality for fields that are not durably represented in the old event row. If an unrepresented non-default field makes equality unknowable, fail closed with `idempotency_conflict`; document this compatibility behavior in the test.

- [ ] **Step 4: Run GREEN**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_context_scope -v
```

Expected: PASS, no skips.

- [ ] **Step 5: Run affected Core suite**

```bash
python .github/scripts/run_required_tests.py core/tests
```

Expected: `failed 0`.

- [ ] **Step 6: Commit**

```bash
git add core/assisthub_core/context.py core/tests/test_context_scope.py
git commit -m "fix(core): reject conflicting context replay keys"
```
