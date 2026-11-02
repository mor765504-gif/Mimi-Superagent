# Release Engineering and Public Extraction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Mimi installable, diagnosable, updatable, recoverable and extractable from a clean environment without exposing the private overlay.

**Architecture:** Build a stdlib-first product CLI under `deploy/mimi_cli` that compiles only owned config projections and orchestrates existing services. Separate desired config, compiled artifacts, runtime-observed state and secrets. Restore adds product quarantine on top of verified Core snapshots.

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

- Empty HOME install does not read developer/production paths.
- Missing OAuth/provider gives truthful doctor failure, not green.
- Config update does not overwrite runtime-owned fields.
- Failed update does not roll back user data with code.
- Restored unknown external effects are reconciled before sends resume.

---

### Task 1: Add product manifest/config model

**Files:**
- Create: `deploy/mimi_cli/__init__.py`
- Create: `deploy/mimi_cli/config.py`
- Create: `deploy/mimi_cli/tests/test_config.py`
- Create: `deploy/mimi.example.yaml` only if YAML dependency already exists in deployment runtime; otherwise use JSON/TOML-like existing supported format.

**Interfaces:**
- desired fields: profile/timezone/model provider, Lark enabled/ref, Google accounts refs, memory, search backend, packs.
- secrets are file/key references only.
- compiler emits per-owner projection files, never whole-file rewrite of runtime-owned state.

- [ ] Preserve unknown unrelated Hermes fields.
- [ ] Concurrent file revision mismatch refuses update.
- [ ] Atomic temp+replace write.

### Task 2: Implement `mimi install`

**Files:**
- Create: `deploy/mimi_cli/__main__.py`
- Create: `deploy/mimi_cli/install.py`
- Create tests with temp root/fake systemd executor.

**Interfaces:**
- `python -m deploy.mimi_cli install --root <dir> --config <path>`
- Idempotent rerun.
- Produces directories/config/unit plan; privileged effects are explicit executor calls.

- [ ] Clean root install.
- [ ] Rerun no duplicate units/data.
- [ ] Partial failure leaves rollback manifest.

### Task 3: Implement doctor/status

**Files:**
- Create: `deploy/mimi_cli/doctor.py`
- Create: `deploy/mimi_cli/status.py`
- Create tests.

**Interfaces:**
- doctor checks actual DB/schema/socket, binding files, OAuth scope metadata, provider configuration, service reachability.
- status reads observed health; missing/stale remains unknown/degraded.

### Task 4: Implement update

**Files:**
- Create: `deploy/mimi_cli/update.py`
- Create tests.

**Interfaces:**
- prepare → backup → compatibility check → switch code/config projection → health check.
- Code rollback must not restore older business DB over newer writes.
- Schema forward migration failure stops with explicit recovery state.

### Task 5: Implement product backup/restore quarantine

**Files:**
- Create: `deploy/mimi_cli/recovery.py`
- Create tests.
- Reuse verified `core/assisthub_core/backup.py`.

**Interfaces:**
- manifest includes Core snapshot, blobs, runtime mapping/receipt/spool state declared necessary by capability manifests.
- restore writes to isolated target, verifies, then starts in `quarantine=true`.
- quarantine disables external sends/projections requiring effects.
- reconcile receipts/revocations/jobs before unquarantine.

- [ ] Old backup + later withdrawn context remains quarantined until reconciled.
- [ ] Unknown send receipt is not resent on startup.
- [ ] Missing blob fails before activation.

### Task 6: Implement uninstall

**Files:**
- Create: `deploy/mimi_cli/uninstall.py`
- Create tests.

**Interfaces:**
- default stops/removes managed runtime projections but preserves user data.
- `--wipe-data` requires explicit extra confirmation flag; tests never prompt interactively.

### Task 7: Capability manifest + pack integration

**Files:**
- Create: `deploy/mimi_cli/capabilities.py`
- Add manifests for Core/Lark/Google/Memory/Search/Student/Intake.
- Tests verify dependency graph and no undeclared environment reads.

### Task 8: Clean-room public extraction gate

**Files:**
- Create: `.github/scripts/check_public_extract.py`
- Create: `docs/release/PUBLIC_ALLOWLIST.md`
- Modify CI only after the script is green locally.

**Interfaces:**
- allowlist determines extracted paths.
- scan output for private overlay paths, secrets, VPS state, personal persona, production evidence.
- run install/doctor/backup/restore/uninstall in empty HOME/temp root.

- [ ] Add CI gate on RC branch.
- [ ] Do not create public repo until gate passes.

### Task 9: Final commands

The user-facing target commands are:
```text
mimi install
mimi doctor
mimi status
mimi update
mimi backup
mimi restore
mimi uninstall
```

Packaging may expose a console script only after the module-level CLI tests pass.

Run final:
```bash
python .github/scripts/run_required_tests.py
```
plus clean-room release script on a fresh hosted runner.
