# State Convergence and Semantic Mail Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make source observations converge into thin Cases, Tasks, Waiting and Events through one typed atomic interpretation command.

**Architecture:** Create lane-owned `cases.py` and `interpretation.py` over I0 schema v19. Mail becomes an InterpretationProposal producer; Core validates versions and applies typed effects atomically. Legacy reconcile becomes review-only compatibility.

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

- Acknowledgement does not equal final decision.
- One mail can update one Case step without closing sibling work.
- Stale proposal after user edit is wholly rejected.
- Replay of identical proposal causes zero new effects.
- Partial/quoted/ambiguous mail cannot silently write canonical state.

---

### Task 1: Implement thin Case commands

**Files:**
- Create: `core/assisthub_core/cases.py`
- Create: `core/tests/test_cases.py`
- Modify: `core/assisthub_core/store.py` command dispatch
- Modify: `core/assisthub_core/tools/registry.py`

**Interfaces:**
- `record_case(conn, args, now, *, owner_ref, scope) -> receipt`
- `update_case(conn, args, now, *, owner_ref, scope) -> receipt`
- `get_cases(conn, include_closed=False, *, owner_ref, scope) -> list[dict]`
- Version conflict semantics match context/task patterns.
- Relations are added through typed helper `link_case_object(...)`, not copied fields.

- [ ] Write RED create/update/close/replay/version tests.
- [ ] Implement minimal commands.
- [ ] Run `PYTHONPATH=.:core python -m unittest core.tests.test_cases -v`.
- [ ] Commit `feat(core): add thin case lifecycle`.

### Task 2: Implement atomic interpretation application

**Files:**
- Create: `core/assisthub_core/interpretation.py`
- Create: `core/tests/test_interpretation.py`
- Modify: `core/assisthub_core/store.py`
- Modify: `core/assisthub_core/tools/registry.py`

**Interfaces:**
- `apply_interpretation(conn, args, now, *, owner_ref, scope) -> receipt`.
- Args:
  - `request_key`
  - `proposal_hash`
  - `observation_refs[]`
  - `expected_versions[]`
  - `effects[]` from a finite allowlist.
- Effect allowlist first release: `record_task|complete_task|record_waiting|update_waiting|record_event|update_case|link_case`.
- All preconditions are checked before the first mutation.
- Same request+hash returns replay; same request+different hash returns conflict.

- [ ] Write RED test where effect 2 would fail and assert effect 1 leaves no write.
- [ ] Write stale expected-version test.
- [ ] Implement using the **existing outer Store.command transaction**; do not nest transactions.
- [ ] Run interpretation + affected task/waiting/event tests.
- [ ] Commit `feat(core): atomically apply semantic interpretations`.

### Task 3: Create mail InterpretationProposal producer

**Files:**
- Create: `adapters/google_sources/semantic_mail.py`
- Create: `adapters/google_sources/tests/test_semantic_mail.py`
- Modify: `adapters/google_sources/watch.py`
- Reuse: `adapters/google_sources/llm.py`, `get_email_thread` read boundary.

**Interfaces:**
- `build_proposal(observation, thread_context, subject_candidates, model) -> dict`.
- Event kinds: `request|delivery|acknowledgement|needs_more|status_update|decision|change|cancellation|no_material_change`.
- Proposal always includes evidence/coverage/unresolved.
- Model never supplies owner/scope/request_key authority.

- [ ] Fixtures for denial vs quoted old approval, acknowledgement vs approval, attachment missing, partial thread.
- [ ] Validate model output through deterministic schema before Core call.
- [ ] No Core write when coverage is insufficient.
- [ ] Run google_sources tests.

### Task 4: Cut legacy reconcile to review-only

**Files:**
- Modify: `core/assisthub_core/reconcile.py`
- Modify: `core/tests/test_reconcile*.py`
- Modify: mail watcher consumer wiring.

- [ ] Add test that `reconcile_mail` cannot canonical-write after semantic path is enabled.
- [ ] Preserve dry-run/maybe diagnostics for compatibility.
- [ ] Route production write path through `apply_interpretation`.
- [ ] Run:
```bash
python .github/scripts/run_required_tests.py core/tests adapters/google_sources/tests
```

### Task 5: Cross-boundary acceptance

Create `core/tests/test_state_convergence.py` with:
- submitted → acknowledged → needs_more → resubmitted → approved;
- user edits state between proposal and apply;
- same source revision replay;
- same contact, two simultaneous cases.

Commit `feat(mail): converge semantic mail into core state`.
