# Delivery audit checkpoint

## Fixed object and completion state

Audit source is private `mor765504-gif/assisthub` commit `c3e056288c7093af8f883533dcc2184ef86a90c0`. Evidence collected on 2026-11-11 on macOS arm64, Python 3.13.18. Source was read-only. Worktree scoped bytes matched this commit at inventory time. All implementation conclusions below refer to this commit. The shared checkout HEAD advanced during this audit to `a7e65f0bf45375d70fd54b07cfd8400baf85e7af`. That later commit is not this audited candidate and requires affected-blob reconciliation by root.

**The assigned whole-scope content audit is INCOMPLETE. Overall release acceptance remains UNVERIFIED.** This checkpoint contains material reproducible findings, exact per-file coverage and a resumable inventory. It must not be reported as completion of the 664-file assignment.

- 664 assigned tracked blobs, selected from a read-only full `git ls-tree -rz` inventory.
- 121 files newly read in full, 13,306 lines emitted in bounded nontruncated chunks.
- 101 exact unchanged blobs inherit complete content review from runtime-audit.json at `21b86af389432142ea6db527f8e5f29f53f35322`. This is inherited scope, without a fresh reread or execution.
- 342 additional files received only AST, shell syntax or JSON scans. 94 text files remain unchecked. 88,145 remaining text lines require content review. Six PNG icons are inventoried/hashed with visual, metadata and license checks NOT_RUN.
- The remaining set includes most MimiCLI feature modules and tests, remaining Hermes patches/tests/skills/persona/configuration, GHA scripts/tests, major CI workflows and remaining tool guides/receipts. `coverage.json` lists every path, exact Git blob/SHA256, read range, remaining range and scan method. Tests executed from a file do not upgrade its content-review status.
- No project-owned test/script/guidance was excluded as generated or imported. External imported snapshots are outside these assigned path prefixes by inventory selection. There is no blanket third-party/generated content approval.
- GenUI sibling checkpoint `02963441` and its uncommitted closure were not frozen or reviewed here. No paired final GenUI acceptance is asserted.

Inventory bytes are retained in `logs/inventory.nul`. Runtime inherited evidence blob is `1449c09e395a8584b28e7db7785cc3df51019899`, SHA256 `f210975de87c1df9bda311d954ece32c09adb2df041d2c65f918fd3702d09838`. The saved chunk inventory is `logs/chunks.json`. Newly read ranges are recorded independently from inherited ranges.

## Material findings

### F1 — P1 — Installed synthetic update cannot take its prerequisite snapshot

`deploy/mimi_cli/update.py` lines 58–100 invokes `backup.snapshot` through `_run_installed`, a fresh process without the current memory guard. Current `core/assisthub_core/backup.py` lines 44–70 refuses an offline snapshot when persistent authority controls exist. A newly provisioned installed host produces those controls. Closing the host does not remove the requirement.

Actual new installed host, close and fresh snapshot reproduced `ServiceUnavailable: memory_current_authority_unavailable`. `_snapshot_core` masks this as `declared_runtime_api_failed`. The installed update suite consequently fails before reaching health, rollback or receipt assertions. An independent repro reproduced the root exception with all test state routed locally.

- Status FAIL, stage installed backup compatibility.
- Expected a snapshot under the appropriate current-authority recovery boundary, or an explicit supported recovery operation before update proceeds.
- Actual the advertised synthetic update path cannot back up an ordinarily provisioned host.
- Evidence `repros/update_snapshot.py`, `logs/update-snapshot.json`, exit 0 for the diagnostic script, observed product subprocess exit 1. Fixed update blob `e83416583f7c02ddfaed7f1026dd6e45a0e014b1`, Core backup blob `f0fa4c390abb2a2c7db47f7beea0f7a826d7b9a6`.
- Suspected class PRODUCT_DEFECT, reproduced locally. Downstream update health/rollback assertions remain unproved. Preserve Core authority requirements when repairing the caller.

### F2 — P1 — Failed activation retry destroys the previous-release pointer

`deploy/ci/release_guard.py` lines 585–616 updates `current` before restart and leaves it pointing to the new release when restart fails. `process_release_guard` lines 745–759 deletes the nonce reservation on failure. A retry executes activation again, overwriting `previous` with the already-current failed version. Rollback then selects that same failed version.

- Status FAIL, stage release activation/retry/rollback.
- Expected the original previous release remains recoverable across failure and authorized retry.
- Actual old `111…111` becomes current `aaa…aaa` after injected restart failure, retry sets previous to `aaa…aaa`, and rollback stays on `aaa…aaa`.
- Evidence `repros/release_recovery.py`, first row of `logs/release-recovery.jsonl`. Uses the real action implementation and a fake systemctl return, without a real service or signature test. Fixed blob `a485d488e8a64347b9decfdb43a9e65517fdb715`.
- Suspected class PRODUCT_DEFECT, deterministic unit reproduction. External deployment occurrence remains UNKNOWN. Preserve attempt history and previous pointer through partial actions.

### F3 — P1 — Nonce age permits overlapping execution without owner fencing

`NonceStore.lookup/reserve`, release_guard.py lines 427–470, treats an IN_PROGRESS reservation older than 300 seconds as reclaimable. It has no process identity, lease heartbeat, ownership epoch or evidence that prior effects stopped. A second request can reserve while the first operation is still alive. Actions have no corresponding 300-second runtime bound.

- Status FAIL, stage duplicate/recovery admission.
- Expected no overlapping effect ownership without reconciled prior execution.
- Actual a reservation at fixture time 1000 is replaced at 1301 with no owner-stop operation.
- Evidence second row of `logs/release-recovery.jsonl`, real NonceStore with a unit clock fixture. This establishes admission behavior, not a real production overlap.
- Suspected class PRODUCT_DEFECT, deterministic. Service effects and finalization need one fenced owner.

### F4 — P2 — ACL repair reports success with the Core read grant masked off

`deploy/systemd/hermes-config-acl.sh` lines 31–54 marks the raw `user:assisthub-core:r--` entry as sufficient, then exits before checking whether the ACL mask includes read. With `mask::---`, Core retains no effective read permission.

- Status FAIL, stage config-readability repair.
- Expected read becomes effective while unrelated effective permissions are preserved, or the repair returns failure.
- Actual exit 0, zero setfacl calls, raw grant `r--`, mask `---` unchanged.
- Evidence `repros/acl_mask.py`, `logs/acl-mask.json`. Existing account/ACL test fakes only. Actual Linux filesystem ACL behavior was not exercised here. Fixed blob `414a4c139aeda0a42218731904a7fc746e9861c9`.
- Suspected class PRODUCT_DEFECT. A masked grant can leave config discovery broken while reporting success.

### F5 — P2 — First dependency-install failure blocks setup retry

`mac/setup_runtime.sh` lines 14–24 creates runtime before the first pip command. A pip failure exits with the runtime directory still present. Rerunning the same documented setup command aborts on the existing-data guard, although config/state were never created.

- Status FAIL, stage installation recovery.
- Expected a supported resume or cleanup of this attempt's uncommitted runtime with existing user data preserved.
- Actual injected pip failure exit 23, retry exit 1 with `Existing Mimi data detected; preserve it and use status/update.`, runtime present, config/state absent.
- Evidence `repros/setup_retry.py`, `logs/setup-retry.json`. Fake interpreter creates the venv shell and injects failure. No pip, download or real dependency failure occurs in this repro. Fixed blob `8e253d9cdc6b17c44ebb44872d4cb68f941a3b11`.
- Suspected class PRODUCT_DEFECT, deterministic recovery failure. Reconcile attempt-owned partial setup before allowing retry.

### F6 — P2 — Release unpacker removes executable permissions

`release_guard.verify_and_unpack_artifact` lines 346 and 384 unconditionally chmods extracted regular files to 0644, including archive members marked 0755. The local packaging/build helpers include directly invoked shell scripts.

- Status FAIL, stage artifact installability prerequisite.
- Expected approved executable members retain a bounded executable mode with setuid/setgid removed.
- Actual a synthetic 0755 shell entry is extracted as 0644 and is not directly executable.
- Evidence third row of `logs/release-recovery.jsonl`, real tar/hash/unpack helpers. No actual Mimi production artifact was installed with this guard, so the exact production consumer impact remains UNVERIFIED.
- Suspected class PRODUCT_DEFECT. Fixed release_guard blob as above.

## Layout, defaults and supported boundaries reviewed

Canonical root backend selection is explicit in `sources.lock.json` and `tools/superagent.py`. The canonical exporter projects verified input paths into a temporary paired layout with `backend/`, `frontend/`, `mac/`, root convergence requirements and selected runtime tools. It records source mappings privately. Mac release preparation intentionally consumes that paired exported layout, while its low-level build/runtime helpers accept a canonical source layout too. Historical source lock pins are not a final release candidate identity.

Current onboarding defaults are `deepseek` and `deepseek-flash`, with the official endpoint `https://api.deepseek.com/v1`. Product projection covers selected default/ai-daily profiles, explicitly migrates colliding custom aliases and verifies managed native credential-pool fingerprints. Legacy config without managed policy retains the BYOK/default-only fallback. Other old deployment profile samples and systemd environment examples still include third-party routing. They require their own declared migration scope. No real provider identity, usage or cost was observed in this audit.

The finite installer preserves exact ownership receipts, config-leaf CAS and business data boundaries. Non-synthetic product update still explicitly blocks at `declared_update_health_unavailable`, and forward schema movement requires the declared recovery gate. These are existing unimplemented acceptance boundaries. The CLI README contains stale foundation counts and old claims about missing successful ownership receipts despite current install code publishing them. This documentation drift is observed, without interpreting historical scope as a new acceptance result.

## Actual verification

Exact commands, candidate and logs are in `logs/tests.json`, `logs/rechecks.json` and `logs/onboarding-pytest.json`. All tests used an isolated Git-archive snapshot. Dependencies were installed only into `repros/venv` with a local uv cache. Existing suites were not edited or weakened.

| Check | Observed result | Scope |
|---|---|---|
| Python AST / shell syntax / JSON parse | 465 files scanned | Syntax only, per-file results in coverage |
| Mac existing tests | 8 passed | Local tools and installer fixtures, no application opening |
| CI routing / checkout existing tests | 45 passed | Isolated checkout fixtures, no actual Actions run |
| Release guard existing tests | 35 passed | Includes synthetic signatures and archive tests, excludes new counterexamples |
| Systemd ACL existing tests | 17 passed | Faked account/ACL commands |
| Runtime repair tests | 4 passed | Real local subprocesses and copied installed-plugin closure |
| GHA staged preflight tests | 6 passed | Controlled callback / isolated importer |
| Onboarding pytest | 34 passed, 43 skipped | Native kernel-dependent checks not supplied |
| GHA broad unittest attempt | 233 tests, 29 failures, 34 errors | Includes AF_UNIX path-too-long, missing dependencies, pytest import mismatch and unreadable service fixture failures. Mixed causes, not product-wide verdict |
| CLI lifecycle first attempt | 83 tests, 77 failures, 2 errors, 2 skips | Initial diagnostic snapshot omitted engineering/attendance dependencies. TEST_HARNESS, not product missing-source proof |
| CLI lifecycle complete-source recheck | 83 tests, 11 failures, 2 skips | 70 successful assertions/tests. Snapshot authority regression prevents 11 downstream update assertions. Original result retained |
| Hermes patch broad attempt | 110 tests, 76 errors, 26 skips | Required host Hermes source path unavailable. Not evidence patches work or fail on the pinned kernel |
| Onboarding unittest discovery | 0 tests, exit 5 | NOT_RUN, corrected to pytest above |
| New counterexamples | Six failed assertions observed | Diagnostic scripts emit structured FAIL, process exits and fixture boundaries above |

Raw temporary-state deviation occurred in existing CLI lifecycle tests. Several tests hardcode `/tmp` despite TMPDIR and retain trace logs. 61 trace directories whose content positively identified this audit were relocated into `logs/relocated-test-traces/`. Unattributed sibling directories were left untouched to preserve other workers' writes. `logs/temp-containment.json` records exact authenticated relocations. Temporary fixture child roots are cleaned by their tests, but full absence of unattributed traces attributable to the first generic-interpreter attempt is UNVERIFIED. Future lifecycle runs must override module ARTIFACTS before execution. The independent final snapshot repro does that.

## Remaining work and continuation

Complete content review of the 436 remaining text files and six binary assets. Preserve inherited exact-blob scope, existing failed results and the fixed inventory. Major CI workflows, Hermes patches/persona/skills, MimiCLI feature/test closure and many deployment scripts remain to read. Each unchecked item stays explicitly in `coverage.json`; no finding-free conclusion is drawn from a scan or test run.

Continue with `python3 -B .local/audit-delivery-final/repros/read_remaining.py`, which emits the next bounded unread ranges and advances only those ranges. Re-run `repros/finalize.py` and refresh this checkpoint's summary after a continuation. Every chunk is bound to the fixed blob, so another worker's later source change does not silently replace the reviewed candidate.

No product changes were made. Root owns integration and any fixes. This audit requires no code rollback. No commits, merge, deployment, production DB read, external messages or recursive worker were performed. Existing CI fixture tests create temporary test Git repositories under the local temporary root, without changing the source Git repository.
