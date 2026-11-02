# I-B derived material installed-consumer closure

Tested baseline5a72428a5f0a75735422ed28333723d0b850c422 on original D03 integration branch. It includes fixed producer809a94788, PDF003b171 plus geometry97f1e8, and four closure fixes. This later report commit does not change that tested baseline.

PASS: coordinator quiescent-source check ran existing D03 runtime Python -B -m pytest -p no:cacheprovider -q core/tests/test_d03_derived_authority.py deploy/mimi_cli/tests/test_public_extract.py deploy/mimi_cli/tests/test_installed.py with PYTHONDONTWRITEBYTECODE=1, PYTHONPATH=core:.; 24 passed,13 subtests passed, zero skips, exit0. Binary diff unchanged across the run; git diff --check exit0. Local command output retained privately as epoch2-IB-closure-C0.txt.

Packaging now explicitly includes material_derivations.py. The exact derived_materials.pending.sql source sibling is recognized but stays outside the public payload; arbitrary unknown sources remain rejected. The derived test fixture compares the full canonical table declaration before reusing the already-created table, rather than blindly executing duplicate DDL.

Independent I-D pairing additionally passed20 tests on its documented source/dependency pairing, including fresh and35-upgrade Core sockets and action/lineage. That evidence retains its own fixed baseline and scope.

FAIL: actual controlled host factory has extraction_capabilities=None and returns audio_extraction_authority_unavailable for authorized video extraction. The current runtime assembly does not bind the capability to both SchoolBroker and Core. This is a concrete next integration repair, not a new authorization gate. Existing fake extractor/HTTP chain and passing installed-public boundary tests do not prove the cross-process installed host works.

Worker target results retained at precommit5b49d23a9 plus four-file diff: derived9+9subtests; processing/host/recovery/link157+121subtests; public/installed15+4subtests; PDF resource2, all exit0. Coordinator independently reran only the affected24 above. Full PDF parser tests in this interpreter were NOT_RUN due missing reportlab; prior bundled3.12 PDF evidence retains its original97f1e8 scope. Existing r4/video baseline failures are unchanged.

Next: explicitly granted core_runtime/production host assembly and cross-process recovery verification in the original I-B worktree. Real provider/customer and production remain NOT_RUN. Original run/deadline2026-10-29T16:44:45Z, owner/attempt/failure histories preserved.
