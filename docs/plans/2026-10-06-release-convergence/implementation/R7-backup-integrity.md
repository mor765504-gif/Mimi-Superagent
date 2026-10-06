# R7 Backup Blob Integrity Repair Implementation Plan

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


**Goal:** Refuse a restore when any blob named by the snapshot manifest is missing or content-corrupt.

**Architecture:** Validate the snapshot before publishing restored state. Use streaming SHA-256 verification; keep SQLite backup API. Product-level restore quarantine and external-effect reconciliation are explicitly out of scope.

## Review Focus

- Missing snapshot blob.
- Blob present under correct filename but wrong bytes.
- Extra unreferenced file does not invalidate snapshot.
- Manifest row-count mismatch still fails.
- Failed restore does not leave a target that callers can mistake for a verified successful restore.

---

### Task 1: Add snapshot blob verifier

**Files:**
- Modify: `core/tests/test_backup.py`
- Modify: `core/assisthub_core/backup.py`

**Interfaces:**
- Create private helper `_verify_manifest_blobs(snapshot_dir, manifest) -> bool` or raise a narrow `BackupIntegrityError`.
- Verify every SHA in `manifest["blobs"]` exists as a regular file and hashes to its filename.

- [ ] **Step 1: Write RED tests**

Add:
```python
def test_restore_rejects_missing_manifest_blob(self): ...
def test_restore_rejects_corrupt_manifest_blob(self): ...
```
Assert `restore(...) is False` or the chosen documented integrity exception; pick one behavior and use it consistently.

- [ ] **Step 2: Run RED**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_backup -v
```

- [ ] **Step 3: Implement streaming verification**

Read each file in bounded chunks and SHA-256 it. Validate **before** copying into the final target location.

- [ ] **Step 4: Make failed target cleanup explicit**

If restore uses a temporary target, only atomically publish after DB + blob checks pass. If current API cannot atomically publish directories, delete only files created by this failed invocation; never delete a pre-existing target.

Add a regression for pre-existing target refusal/retention.

- [ ] **Step 5: Run GREEN**

```bash
PYTHONPATH=.:core python -m unittest core.tests.test_backup -v
python .github/scripts/run_required_tests.py core/tests
```

Expected: `failed 0`.

- [ ] **Step 6: Commit**

```bash
git add core/assisthub_core/backup.py core/tests/test_backup.py
git commit -m "fix(backup): verify manifest blobs before restore"
```
