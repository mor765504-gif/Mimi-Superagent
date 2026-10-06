# I0 Shared Contracts and Schema Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create the minimum shared primitives needed by State, Planner, Search, Intake, Student, and Release lanes without turning Core into a generic workflow engine.

**Architecture:** I0 owns schema v19 and shared public contract changes. It creates thin Case persistence, typed relation storage, interpretation receipts, and shared enums/validation only; business behavior remains in lane-owned modules.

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

- Existing schema 18 upgrades atomically to 19 and preserves all rows.
- Older readers refuse schema 19 rather than partially writing it.
- Case relations cannot point to unsupported object kinds.
- Interpretation replay detects same request with different proposal hash.
- No model-supplied owner/scope enters trusted bindings.

---

### Task 1: Add schema v19

**Files:**
- Create: `core/assisthub_core/schema_v19.sql`
- Modify: `core/assisthub_core/contracts.py`
- Modify: `core/assisthub_core/store.py`
- Modify: `core/tests/test_integration_migrations.py`
- Modify: `core/tests/test_store.py`

**Interfaces:**
- Schema version becomes 19.
- New tables:
  - `cases(case_id, kind, subject, lifecycle, outcome, version, created_at, updated_at, owner_ref, scope)`
  - `case_relations(relation_id, case_id, object_kind, object_id, relation_type, source_ref, created_at)`
  - `interpretation_receipts(request_key, proposal_hash, source_refs_json, effects_json, applied_at, owner_ref, scope)`
- No `case_steps`.

- [ ] **Step 1:** Write migration tests from v18 with existing tasks/waiting/events/context rows; assert preservation and FK integrity.
- [ ] **Step 2:** Run RED because schema 19 does not exist.
- [ ] **Step 3:** Implement SQL with CHECK constraints for lifecycle `open|closed`, outcome nullable, object_kind allowlist `task|waiting|event|context|material|evidence`, and scoped uniqueness where needed.
- [ ] **Step 4:** Add migration registration and `SCHEMA_VERSION = 19`.
- [ ] **Step 5:** Run:
```bash
PYTHONPATH=.:core python -m unittest core.tests.test_integration_migrations core.tests.test_store -v
```

### Task 2: Freeze shared Case/Interpretation validators

**Files:**
- Modify: `core/assisthub_core/contracts.py`
- Modify: `core/tests/test_contracts.py`

**Interfaces:**
- Add pure validators for:
  - `case_kind`, `case_lifecycle`, `case_outcome`;
  - interpretation proposal hash as lowercase SHA-256 string;
  - relation object/relation kinds.
- Do not create a generic command-list contract.

- [ ] **Step 1:** Add RED tests for invalid kind, blank subject, malformed proposal hash, model-supplied binding fields.
- [ ] **Step 2:** Implement pure validators only.
- [ ] **Step 3:** Run contract tests.

### Task 3: Reserve typed tool names, no business implementation

**Files:**
- Modify: `core/assisthub_core/contracts.py`
- Modify: `core/assisthub_core/tools/registry.py`
- Modify: `core/tests/test_tool_allowlist.py`
- Modify: `core/tests/test_registry.py`

**Interfaces:**
- Add named tools only when the S/P lane implementation is in the same integration wave:
  - `record_case`
  - `update_case`
  - `apply_interpretation`
- If a tool is registered before implementation, it must return `unavailable/not_implemented`, never fake success.

- [ ] **Step 1:** Pin allowlist behavior.
- [ ] **Step 2:** Add registry entries in the same integration commit as their implementation or leave them unregistered until then.
- [ ] **Step 3:** Run:
```bash
python .github/scripts/run_required_tests.py core/tests
```


### Task 4: Normalize release-facing capability outcome semantics (T03)

**Files:**
- Modify: `adapters/capability_contracts/mapping.py`
- Modify: `adapters/capability_contracts/tests` or the existing mapping test module
- Read-only census: consumers of `to_core_semantics`

**Interfaces:**
- Keep `CapabilityResult` / capability/v1 unchanged.
- Do not claim raw status was lost: the nested `capability_result` remains authoritative.
- Release-facing projections must distinguish at least `running`, `partial`, `needs_authorization`, and hard `unavailable` to consumers that currently only inspect the Core top-level status.

- [ ] **Step 1:** Enumerate every consumer of `to_core_semantics` and record whether it reads the top-level status, nested capability_result, or both.
- [ ] **Step 2:** Add RED mapping tests that demonstrate the exact consumer-visible ambiguity, not merely that two statuses map to `unknown`.
- [ ] **Step 3:** Make the narrowest compatibility-preserving projection change; do not bump capability/v1 unless a consumer cannot be fixed otherwise.
- [ ] **Step 4:** Run affected capability/adapters tests and commit separately as `fix(contracts): preserve actionable capability outcomes`.

### Task 5: Commit

```bash
git add core/assisthub_core/schema_v19.sql core/assisthub_core/contracts.py core/assisthub_core/store.py core/assisthub_core/tools/registry.py core/tests
git commit -m "feat(core): add release convergence shared contracts"
```
