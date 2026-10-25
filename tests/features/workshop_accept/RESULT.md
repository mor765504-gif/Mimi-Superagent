# U19 attempt 1 — implementation handoff

status: WORKER_IMPLEMENTED_LOCAL_CHECKS_PASS
stage: isolated_application_with_explicit_candidate_fixture
expected: 派验收 executes existing candidate checks, records independent trusted evidence, and shows success only after current matching Store ACCEPTED readback.
actual: U19 source implemented and local checks pass. NOT independently accepted; NOT integrated/live/production accepted.
evidence: evidence/backend.txt, routes.txt, browser-unit.txt, journey.json, journey.txt, accepted-desktop.png; original browser reproduction preserved in journey-red.json/txt.
suspected_class: none for passing checks; remaining integration conditions are NOT_RUN, not product FAIL.
reproducibility: commands below; private temporary Store/Unix socket/candidate directories and loopback 18490/18499 only.
downstream_impact: U17 host extension, U18 task readback refresh, U20 current acceptance/candidate/evidence projection, I0 registration/baseline/gate binding.

## Implemented observable behavior

- Own mount-v1 task:accept action overrides prototype simulation. Native task panel, layout and mascot remain; U19 appends running/result/source details without editing shared renderers or incrementing prototype stages.
- Exact trusted plan binds task_id, current attempt_id, revision, base/input SHA and acceptance_refs. Candidate input SHA and combined evidence SHA remain distinct.
- Concrete backend calls existing Integration.prepare_candidate/verify_candidate (or uses an existing issued prepared run), independent ControlClient RecordEvidence, native task transitions, and current Store snapshot. No arbitrary browser commands/producer/evidence/identity accepted.
- Real check failure, expired/mismatched evidence, untrusted producer, input/combined baseline/target/attempt/plan changes do not project acceptance success. Source, command, outcome, output refs and native evidence metadata remain visible.
- Duplicate clicks share an in-flight request; backend host journal binds one task/attempt to one request/run. Same exact native request IDs/revisions replay after lost acknowledgements. Unknown check/preparation does not automatically rerun. Reload queries the existing request; known stale request refusal allows a refreshed browser intent when no host request was created.
- U20 can consume exported current acceptance with native task/attempt/run IDs, input/combined/target SHAs and evidence refs. Later expiry/target/plan change invalidates the acceptance projection while preserving original evidence and historical task_state.

## Changed files

Lab production: web/features/workshop_accept/{feature.js,actions.js,adapter.js}; server/features/workshop_accept/{feature.py,CONTRACT.md}.
Lab tests/handoff: tests/features/workshop_accept/{actions.test.mjs,test_routes.py,browser_host.py,journey.mjs,u17-companion-registration.patch,u18-consumer-registration.patch,RESULT.md,evidence/*}.
Isolated backend production: .local/backend/engineering/parallel_control/ui26_workshop_accept.py.
Isolated backend tests: .local/backend/tests/ui26/workshop_accept/test_acceptance.py.
No root package/lock/CI, shared producer files, MIGRATIONS or SCHEMA_VERSION changed. No schema is required: domain task/evidence persistence stays in native P1 Store; private journal is request/effect-recovery metadata, matching existing control host journal practice.

## Actual commands and results

Run from /Users/run176504/Documents/Codex/ui26/U19:

1. `PYTHONPATH=.local/backend python3.11 -m unittest discover -s .local/backend/tests/ui26/workshop_accept -v` — exit 0; 10 tests PASS; evidence/backend.txt.
2. `PYTHONPATH=.local/backend python3.11 -m unittest discover -s tests/features/workshop_accept -p 'test_*.py' -v` — exit 0; 4 tests PASS; evidence/routes.txt. Actual I0 App and actual U17 producer source with requested extension applied only to an in-memory module; companion is explicit fixture for route contract checks.
3. `/Users/run176504/.local/node/bin/node --test tests/features/workshop_accept/actions.test.mjs` — exit 0; 6 tests PASS; evidence/browser-unit.txt. Actual U19 actions/rendering with HTTP fixtures.
4. `/Users/run176504/.local/node/bin/node tests/features/workshop_accept/journey.mjs` — exit 0; 5 browser assertions PASS; evidence/journey.json/txt and accepted-desktop.png. Actual Chrome + I0 native shell + U19 routes + U17 proposed extension + real ControlService/ControlClient/Store + actual Integration.verify subprocess checks. Git preparation and worktree identity are explicit fixture; no live claims.

First actual browser run FAIL: fixture-mode prototype does not emit shell panel-render events, so U19 panel was absent. Fixed only in U19 with scoped MutationObserver; successful subsequent actual browser run above. Original failed evidence retained.
System python3 is 3.9 and fails fixed backend's UnionType import (evidence/red.txt); existing python3.11 used. Both installed Node 26.10.0 and Node 24.16.0 reject --experimental-default-type=module as a bad option. Tests use installed Node 24 with native ES-module syntax detection; .mjs runner loads the unchanged .js ES modules. No package/lock/dependency changes or network install.
Assigned source baseline: lab feature_head b010b4d64d6df59f200209cdb1d876cb23c3a8d0, main_base 9ae1cf96d2100e85f8e58ef78d535088d339df36; isolated backend base 6c09ec925395ead87fd97c95198a6c34b3db872d. These are assigned identities, not a new Git verification. Checks test the uncommitted working files delivered here.

## Exact remaining integration / acceptance conditions (NOT_RUN)

1. U17 owner composes u17-companion-registration.patch into HostBinding/call and binds WorkshopAcceptance. Lab requires workshop_control and trusted workshop_accept_repo_id. No shared producer edited here.
2. I0/C0 installs real controller and p6.verify independent evidence channels, fixed host ImpactSpec/plan, current target reader, private host journal and actual Integration. Existing Store demands TaskSpec.base_sha == AcceptanceGate.candidate_sha == prepared run.combined_sha. Preserve that actual combination identity; never relabel evidence or modify immutable task baseline to bypass the gate. Host may supply an Integration-issued prepared_run after establishing consistent task/gates. The unmatched path visibly remains stale.
3. U18 owner applies u18-consumer-registration.patch to refresh its task/timeline projection after changed accepted status. U19 event changes are deduplicated to prevent refresh loops. Current standalone fixture retains its original synthetic stage timeline, which is not authoritative acceptance evidence.
4. Real isolated candidate repository preparation, real tree checks, current target, actual read-only acceptance runner and U18 new-attempt → U19 combined identity journey remain NOT_RUN under the no-Git worker contract. C0 executes these checks with the exact real producer bindings; no external operation is a source implementation blocker. Preserve failed runs/evidence; host Integration owns candidate queue cleanup/finalization lifecycle.
5. Independent acceptance by gpt-6-luna high remains NOT_RUN, assigned to C0. This worker did not recursively delegate, self-final-accept, change Git state, upload/commit/push/merge, deploy, change credentials or perform real external sends.

Rollback: normal scoped revert of U19 implementation and owner-applied registration fragments. Preserve P1 task/evidence data and private host request journals. No database migration or data deletion needed.

Designated C0 output: /Users/run176504/.control-plane/lanes/ui26/results/U19-a1.md. If sandbox refuses writing there, this report is the complete reviewable fallback in the authorized worktree.
