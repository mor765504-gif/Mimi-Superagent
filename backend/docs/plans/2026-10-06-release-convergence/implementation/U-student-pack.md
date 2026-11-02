# Student Pack Generalization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the Monash-proven school stack into a generic Student Pack for course identity, Moodle/ICS/manual ingestion, attendance, and visa/admin Case workflows.

**Architecture:** Keep existing Moodle Gateway and secretary_school implementations as reference paths, then introduce explicit school identity and provider boundaries around them. Reuse Core Case/Task/Waiting/Event rather than creating a Student database or Visa engine.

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

- Same course code across terms/accounts stays distinct.
- Cohort-specific deadline does not leak to another group.
- ICS cancellation/update does not duplicate commitments.
- Attendance code remains observation, not official compliance.
- Visa acknowledgement does not close the Case.

---

### Task 1: Add school identity contract

**Files:**
- Create: `adapters/secretary_school/identity.py`
- Create: `adapters/secretary_school/tests/test_school_identity.py`
- Modify: `adapters/mapping/moodle.py`
- Modify: `adapters/secretary_school/school_moodle.py`

**Interfaces:**
- `SchoolObjectRef(site_ref, account_ref, term_ref, course_ref, kind, object_id, cohort_ref=None)`.
- Native producer decides object namespace; do not infer assign/cmid from integer shape.

- [ ] Same course code different term/account != same identity.
- [ ] Existing Monash assignment mapper preserves its documented cmid identity.
- [ ] Unknown term allowed as explicit null/unknown, never silently copied from another course.

### Task 2: Define SchoolProvider facade

**Files:**
- Create: `adapters/secretary_school/provider.py`
- Modify: `adapters/secretary_school/service.py`
- Add tests.

**Interfaces:**
- read courses;
- read assignments/deadlines;
- read timetable;
- read attendance observations;
- return capability results/material refs, never Core direct writes.

- [ ] Wrap current Moodle path first with no behavior change.
- [ ] Preserve current broker/auth boundaries.

### Task 3: Add ICS provider

**Files:**
- Create: `adapters/secretary_school/ics_provider.py`
- Create: `adapters/secretary_school/tests/test_ics_provider.py`

**Interfaces:**
- Parse UID, RECURRENCE-ID, STATUS, DTSTART/DTEND into school observations.
- Cancellations/version updates retain source identity.
- This is school calendar ingestion, not Google Calendar inbound sync.

- [ ] Offline ICS recurrence/cancellation tests.
- [ ] Duplicate import idempotency.

### Task 4: Add manual/document provider

**Files:**
- Create: `adapters/secretary_school/manual_provider.py`
- Create tests.
- Reuse Multimodal MaterialRef/EvidenceItem outputs.

**Interfaces:**
- user-uploaded PDF/image/text becomes observation/evidence candidate;
- no inferred official status without source/evidence.

### Task 5: Cohort-aware deadline convergence

**Files:**
- Modify: school semantic mapping and State interpretation adapter.
- Add `adapters/secretary_school/tests/test_deadline_scope.py`.

- [ ] Global LMS due + group-B email extension: only B changes.
- [ ] Ambiguous group: unresolved candidate, no canonical overwrite.

### Task 6: Visa/admin Case workflow

**Files:**
- Create: `adapters/secretary_school/admin_cases.py`
- Create: `adapters/secretary_school/tests/test_admin_cases.py`

**Interfaces:**
- map domain observations to Case effects:
  `preparing|submitted|acknowledged|needs_more|processing|decided|closed`.
- Core Case lifecycle remains open/closed; domain phase lives as evidence-backed Case metadata or context relation approved by S contract, not `case_steps`.

- [ ] Ack does not close.
- [ ] Needs-more creates/updates Task/Waiting.
- [ ] Explicit granted/rejected decision sets outcome; close is separate/versioned.

### Task 7: Pack cutover acceptance

Run:
```bash
python .github/scripts/run_required_tests.py adapters/secretary_school/tests core/tests
```

Then a synthetic non-Monash fixture proves Moodle/ICS/manual paths work without Monash-specific sender/campus assumptions.
