# R6 Share Intake Delivery Truth Repair Implementation Plan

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


**Goal:** Report card delivery from actual send receipts, not from channel configuration.

**Architecture:** Preserve content-conversion success independently from notification success. Do not redesign Lark delivery globally in this repair; only make Share Intake's result truthful and leave future unified delivery semantics to I0/E.

## Review Focus

- Download-card send fails.
- Proposal-card send fails after download-card succeeds.
- Analysis fails but Markdown snapshot succeeds.
- Reused snapshot sends fresh cards and reports actual outcome.
- No configured channel remains a valid no-delivery state.

---

### Task 1: Pin delivery truth

**Files:**
- Modify: `adapters/tests/test_share_intake_apply.py`
- Modify: `adapters/share_intake/service.py`

**Interfaces:**
- Keep existing external result key `cards_delivered` for compatibility.
- Define it as true only when all cards required for that response were actually accepted and returned message IDs.
- Do not add a new public diagnostic field in this repair. Keep the external shape stable and make `cards_delivered` truthful; richer delivery status belongs to the later shared delivery contract.

- [ ] **Step 1: Add failing FakeLark cases**

Test:
1. first send raises -> `cards_delivered is False`;
2. first succeeds, second raises -> false / partial;
3. both succeed -> true;
4. no channel -> false but snapshot/analysis status unchanged.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest adapters.tests.test_share_intake_apply -v
```

- [ ] **Step 3: Implement receipt-derived status**

Track the return values from `_send`; do not convert a send failure into `create.status="failed"` when conversion succeeded.

- [ ] **Step 4: Run GREEN + adapter suite**

```bash
PYTHONPATH=.:core python -m unittest adapters.tests.test_share_intake_apply -v
python .github/scripts/run_required_tests.py adapters/tests
```

Expected: `failed 0`.

- [ ] **Step 5: Commit**

```bash
git add adapters/share_intake/service.py adapters/tests/test_share_intake_apply.py
git commit -m "fix(intake): report card delivery from receipts"
```
