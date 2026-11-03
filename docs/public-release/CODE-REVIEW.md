# Independent public release review

Scope: read-only review of the candidate coordinator, frontend export policy and strengthened backend exporter. No publication, visibility change, remote push, or source-history modification was performed. Only synthetic values were used in negative probes. Private policy values were not read or included here.

## Important findings

1. **High: encoded private values and credential signatures bypass the mandatory text scans.** `exporter-audit/backend/deploy/org_sync/export.py:250` scans only original source characters; `source/tools/public_release/export_candidate.py:267` uses that scan before and after transformations without a decoded shadow scan. Reproduced with a policy containing only the synthetic forbidden value `SyntheticPrivateCanary`: a JSON `note` containing its `\uNNNN` encoding, a URL containing its percent encoding, and JavaScript `const value` containing a `\xNN`-encoded synthetic `ghp_` credential all passed `inspect_text` unchanged. These literals decode to blocked content when parsed or rendered. Use bounded, syntax-aware decoded shadow checks and fail closed on matching private content; include raw/pre-transform checks so rewriting cannot erase evidence of a credential. Reported to root and exporter agent.

2. **Medium: checkout mode accepts replacement-object contents under the original declared source SHA.** `source/tools/public_release/export_candidate.py:106` clears inherited Git environment variables but does not disable source-local `refs/replace`. A temporary two-commit repository, `git replace ORIGINAL REPLACEMENT`, and `git reset --hard ORIGINAL` makes `checkout_inventory(source, ORIGINAL, env)` accept the original SHA while returning the replacement tree blob. This defeats the stated fixed-source-revision invariant. Disable replacement objects for source inspection or reject replacement refs. Reported to root and coordinator agent.

## Findings fixed during review

- Frontend blocker categories used hyphens while the coordinator required snake_case, preventing the successful path from sealing. Frontend agent changed the categories to snake_case.
- Frontend include rules excluded LICENSE/NOTICE/COPYING etc. in retained product directories. No such files were found in the current frontend, but the rules could drop notices from future inputs. Frontend agent added explicit legal-file retention.

## Verification and limits

- Enhanced backend exporter test suite: 44 tests passed (`python3 -m unittest discover -s backend/deploy/org_sync/tests -p test_export.py -q`, from exporter-audit).
- Verified the encoded-value bypass and replacement-object source mismatch with isolated synthetic probes.
- Existing backend third-party legal files were enumerated without reading their private policy exceptions; the coordinator explicitly refuses modified selected legal files.
- Frontend dependency/build/HTTP smoke and actual candidate scan are owned by the parallel implementation/smoke agents; this review does not claim product acceptance.
- Previously identified HOME rebinding, reflog suppression and subscription host checking were already being addressed by the coordinator; they were not duplicated as new findings.

## Focused retest update

- The original JSON unicode, JS hex and URL percent-encoding cases are now rejected by the coordinator's bounded decoded shadow scanner.
- The replacement-object probe is now rejected with `source_replace_objects`; source inspection also sets `GIT_NO_REPLACE_OBJECTS=1`. Finding 2 is resolved.
- Frontend legal-file inclusion and blocker-category validation were independently retested successfully.
- Two explicit encoding variants remain open under finding 1: HTML numeric entities for the synthetic forbidden canary, and a JavaScript `atob('BASE64_LITERAL')` containing the synthetic credential. Both still pass `inspect_text`. They were reported to the coordinator/root for bounded marker-specific decoding rather than arbitrary-string base64 guessing.
- A source-policy comparison of preserved backend Copyright/SPDX lines found zero rewritten attribution lines. No private policy values or line contents were emitted.

## Final focused retest

All six explicit encoded-content negative cases now fail closed in the coordinator: JSON unicode, JS hex, URL percent encoding, HTML numeric entities, JS `atob` base64 literals, and `data:text/plain;base64` payloads. These checks operate on bounded decoded views without evaluating source code. The original high-priority finding is resolved for the reviewed candidate path; the backend exporter alone does not establish the same decoded-content guarantee.

Fresh-Git probes for `.GIT`, `.git.`, `GIT~1` and `.git:` path variants under frontend/web were all rejected before a candidate could be sealed.

Final status: **No remaining important concrete issue found in the reviewed coordinator candidate path after fixes and focused retest.** This is a bounded code review, not publication approval, a complete semantic privacy proof, or full runtime/product acceptance. The actual candidate, final license audit, full exporter/coordinator regression suite, and smoke results remain separate release evidence.

Reviewed implementation fingerprints at final focused retest:

- `source/tools/public_release/export_candidate.py`: `a12770ee7acce8c6de48f32b8769cf68a288f841066adc9082dd7919bd24ccb5`
- `source/tools/public_release/frontend_rules.py`: `5a6a97a09ba3b6e675b77e658db6f0c0b9ae148094f488c3fd04379520b8630f`
- `exporter-audit/backend/deploy/org_sync/export.py`: `b6d4cffd55054b2b7485a68628d7060613e48a50331db14e7486ecfe8c4674cd`
