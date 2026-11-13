# Web route ownership and native turn admission

2026-11-04. Tested source: `c61912088848fed7b2c9ae020dafad2a5f7540e1`. This report describes controlled source/service/package acceptance, not a deployed web entry point. The earlier Core18→41 rehearsal at `ae10143de89502627c81f28b8daa16b22a0248f1` remains a separate fixed baseline.

Core now persists owner-scoped web routes, creation requests, validated native aliases and turn-admission receipts in schema42 using its existing Store and writer fence. The only configured seat mappings are `mimi→default` and `a3→maint`. Creating a route reserves an unpredictable native SID before transport; bootstrap uses a stable initial slot. Same-key retries retain the reservation, changed intent conflicts, and unknown native outcomes remain inactive.

The original creation SID is retained for acknowledgement recovery; a separately validated current SID is returned to the UI. Verified continuation advances routing revision without changing the authorization generation of an already admitted operation. Pending requests still require the exact issued revision, body, method, path and profile. Replayed old edges cannot roll the current head back; competing, foreign or unverified lineage does not become an alias. Revocation and current configuration changes deny subsequent admission/operation validation.

The server-only turn envelope binds purpose, audience, owner/scope, route, native profile/SID, request bytes, operation, expiry and nonce. Core consumes admission once in the durable ledger. Ongoing effects, result release and recovery must call current validation at their actual boundary; this module does not cancel running tasks or make external effects atomic with revocation. Its opaque in-process port is a composition capability, **not** socket/UID authentication. Keys are explicitly injected; no key discovery or browser signing API was added.

Both `ui26_profiles.py` and `schema_v42.sql` are in the actual finite install payload. Historical migrations are unchanged. Current-target test expectations advance to42; old-schema fixtures, failure assertions and the single-writer check remain.

## Verification

Coordinator reran these checks on the tested source using the existing publication virtual environment and temporary synthetic data:

| Check | Observed result |
|---|---|
| `unittest discover -s core/tests -p test_ui26_profiles.py` | 13 PASS: reserve/retry, request binding/replay, expiry, owner/config/revocation, rotation/restart/current-head and competing-verifier cases |
| `unittest discover -s core/tests -p 'test_*migration*.py'` | 35 PASS: includes populated18→42, original rows/blobs, late42 whole-chain rollback, retry, snapshot restore and historical assertions |
| `unittest deploy.mimi_cli.tests.test_profiles_installed_closure` | 1 PASS: actual payload, isolated installed imports, fresh42, populated18→42, repackage, unknown Python/SQL refusal |
| `InstalledConsumerTests.test_payload_exact_unpatched_allowlist_and_installed_cli_rerun` | 1 PASS: exact finite installed bytes, unchanged second install and expected missing-provider doctor result |

The final installation check explicitly selected the known local Hermes source at `c07501ec411b5364e5b12b7258c25a6a4c758545` and the existing test interpreter through `MIMI_TEST_HERMES_SOURCE` / `MIMI_TEST_HERMES_PYTHON`. Its first attempt had stopped because the legacy default fixture path was absent; that environment issue is resolved for this scenario. No production profile, provider credential or model was used. This does not represent the full native consumer suite. Migration tests emitted existing unclosed-SQLite ResourceWarnings while passing; warnings are not recast as clean resource-lifecycle evidence.

Independent read-only review identified and then rechecked the lineage/installation corrections. No remaining actionable finding was reported for this package.

## Remaining integration and rollback

No HTTP feature, Core protocol operation, peer-authenticated transport, native API executor binding, UI consumer or production listener is added here. The next composition must authenticate the current owner, route all native consumers without a default fallback, sign final rewritten bytes, bind the trusted descriptor inside the actual native executor, preserve U13 observation and validate current authority on recovery/release. Ordinary API calls must not acquire orchestration authority implicitly.

Production was observed at schema18 in the separately dated S0 report; this source commit does not change that state. Production backup/restore, migration, key access, native patch installation and service restart remain a separate concrete deployment package. Before deployment, reverting this source change removes the candidate. Once a schema42 authority ledger is in use, rollback requires the separately designed compatible restore path; do not delete the ledger or infer session ownership from titles/IDs.

## Current-schema consumer closure

The additional test-only commit `919bbc39f8958cdfb539c40e5f4cac5d3b1f0b47` updates six existing consumer tests to the actual current schema42 and the two explicit distributed files. Historical18/41 fixtures, exact payload byte/membership checks, private-path rejection and effect/unknown/revocation assertions are unchanged. It changes no product behavior or earlier tested baseline.

Actual affected results: finance/native-notification modules41 PASS; schedule/installed-serve/legacy-notification modules9 PASS; pinned exact install/rerun1 PASS. The public-extraction module initially exposed missing PDF dependencies in the existing test environment. The coordinator created a separate task-local test venv with repository-pinned pypdf6.14.2, pdfplumber0.11.10 and httpx0.28.1 (plus PyYAML6.0.3), retaining the prior environment. Final `PYTHONPATH=core:. <task-venv>/bin/python -m unittest deploy.mimi_cli.tests.test_public_extract -q` ran all11 checks successfully, including actual installed material consumption and extracted CLI backup/verify/restore at42. Earlier dependency and runner-import errors remain in local diagnostic logs; no test was skipped or relaxed.

The branch was explicitly reconciled with main `749f979656cd54071653eb569e957036c938f328` (PR455); that merge adds inspection/CI/documentation changes only. PR455's fixed head `d654f6791cbab1425d403fa2941d7cdf57019c34` passed convergence-tests41795369594, installed-student41795369521 and Linux/macOS public-extract41795369743. These CI results certify PR455's scope, not this later schema42 candidate or native web intake.
