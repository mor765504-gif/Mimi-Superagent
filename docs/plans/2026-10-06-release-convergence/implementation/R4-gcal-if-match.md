# R4 Google Calendar Conditional Write Repair Implementation Plan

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


**Goal:** Prevent AssistHub from overwriting a Google Calendar event that changed after the pre-write GET.

**Architecture:** Keep Google Calendar a projection. Extend the client update/delete calls to accept an expected etag and send `If-Match`; translate HTTP 412 into an explicit conflict/drift outcome. Do not add inbound calendar sync.

## Review Focus

- GET then concurrent user edit then PUT is protected.
- DELETE is equally protected.
- A normal unchanged etag update succeeds.
- 409 create retry behavior is unchanged.
- Network unknown remains distinct from rejected/conflict.

---

### Task 1: Add conditional HTTP methods

**Files:**
- Modify: `adapters/gcal_projection/google.py`
- Modify: `adapters/tests/test_gcal_projection.py`

**Interfaces:**
- Change: `CalendarClient.update(event_id, event, etag=None)`.
- Change: `CalendarClient.delete(event_id, etag=None)`.
- Produce: new `GooglePreconditionFailed` (or the repository's chosen explicit 412 class) without collapsing it into `GoogleRejected`.

- [ ] **Step 1: Write client RED tests**

Capture request headers and assert:
```python
client.update("ah1", body, etag='"7"')
# HTTP request includes If-Match: "7"
```
and HTTP 412 raises the explicit precondition class.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest adapters.tests.test_gcal_projection.ClientTest -v
```

- [ ] **Step 3: Implement header and 412 mapping**

Extend `_call` with optional extra headers or a narrow expected-etag argument. Never log the etag as secret material; it is resource version metadata.

- [ ] **Step 4: Run GREEN client tests**

```bash
PYTHONPATH=.:core python -m unittest adapters.tests.test_gcal_projection.ClientTest -v
```

### Task 2: Wire projection drift handling

**Files:**
- Modify: `adapters/gcal_projection/projection.py`
- Modify: `adapters/tests/test_gcal_projection.py`

**Interfaces:**
- Consumes: etag from the immediate pre-write `get`.
- Produces: drift entry such as `etag_changed_during_write`; no retry with a freshly read etag.

- [ ] **Step 1: Add controlled TOCTOU fake**

FakeGoogle returns etag A on GET, changes to B before update, and raises precondition failure when expected A is supplied. Assert Core projection does not overwrite the user's event.

- [ ] **Step 2: Run RED, implement, run GREEN**

```bash
PYTHONPATH=.:core python -m unittest adapters.tests.test_gcal_projection -v
python .github/scripts/run_required_tests.py adapters/tests
```

Expected: `failed 0`.

- [ ] **Step 3: Commit**

```bash
git add adapters/gcal_projection/google.py adapters/gcal_projection/projection.py adapters/tests/test_gcal_projection.py
git commit -m "fix(calendar): guard writes with etag preconditions"
```
