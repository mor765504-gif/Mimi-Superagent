# Adapters, attendance and bridge audit

## Fixed identity and outcome

Source is private `mor765504-gif/assisthub` at `c3e056288c7093af8f883533dcc2184ef86a90c0`. Observation date is 2026-11-11. The initial worktree matched every inventoried blob. GenUI sibling checkpoint `02963441` and its uncommitted closure were untouched and untested.

Overall manual source audit remains **INCOMPLETE / UNVERIFIED**. The complete inventory contains 1,070 tracked blobs and 191,643 physical lines. Coverage currently records 64 reviewed files, 955 scanned files and 51 excluded files. Reviewed includes provenance notices and explicitly identified identical-copy reuse. It does not mean 64 independently hand-maintained implementation files. 1,006 files have no full manual semantic review. `coverage.json` enumerates every path, fixed Git blob, SHA256, byte/line count, scan/review ranges, ownership, provenance and reason. The `unchecked_project_semantics` list contains 744 project-owned/provisionally project-owned paths requiring semantic work. Fixture data and generated locks have separate reasons.

This artifact finishes inventory, automated structural scanning and the reproduced findings below. It does **not** fulfill the requested complete manual review of all project-maintained content. Most link-intake, multimodal, Google, browser-runtime, flight, Moodle-gateway and other adapter implementations/tests/readmes remain machine-scanned. They are not certified clean. Installed/runtime/deployment acceptance remains UNVERIFIED. Root must retain that remaining scope when integrating this report.

## Method and isolation

- Inventory used `git ls-tree -rz c3e056288c7093af8f883533dcc2184ef86a90c0 -- adapters/ attendance/ bridge/`, decoded NUL records and read blobs through `git cat-file blob`. Unicode filenames were preserved.
- Fixed blobs were materialized only beneath `repros/source`. Fixed Core sources were additionally materialized there to resolve active imports for tests. No canonical source or Git state was changed.
- Every Python file was parsed with AST and imports recorded in `logs/imports.json`. JSON files were parsed. There were no syntax/JSON parse errors. 69 JavaScript/Shell checks ran through `node --check` or `bash -n`, all exited zero. These are syntax checks, not behavior acceptance.
- Test subprocesses used a curated environment with isolated HOME and TMPDIR under this audit directory. No provider credential, live database or real external send was configured. Material fixtures use synthetic values and mocked outbound openers. Python 3.13.18 and Node v26.13.0 were observed. Full environment and static import-resolution results are in `logs/structural.json`.
- 49 top-level imports were unresolved in the audit interpreter/static paths. This combines optional, test-only and dynamically supplied imports with missing dependencies. It is not 49 proved installed defects. In particular, `httpx`, document converters and Node `fs-ext` were absent in this fixture. No dependency installation or production mutation was performed.
- Tests may alter copied fixtures beneath `repros/source`. The candidate identity remains the original Git blobs recorded in coverage. No generated fixture is represented as immutable historical evidence.

## Reproduced product findings

All findings refer to the fixed candidate, have repeatable synthetic/local fixtures and remain unfixed. Priorities describe the affected source path. Whether these exact modules are loaded by an installed deployment is UNVERIFIED.

| ID | Priority | Evidence and actual result | Consequence |
|---|---|---|---|
| A01 | P1 | `adapters/spool-node/spool.mjs` lines 232–251 uses UTF-16 key sorting. `validateEnvelope` lines 348–360 accepts the resulting hash. Payload keys U+E000 and U+10000 yield Node hash `9d4cdc71…` and Python hash `8706b579…`. Python rejects the envelope and the actual drainer retains it without submission. Docker copy has the identical body shifted seven lines. | A valid Node append shape can poison FIFO draining for that source. Existing eight hash fixtures deliberately use ASCII keys and miss it. |
| A02 | P1 | `bridge/ai_transport.py` lines 32–56 configures the required proxy but delegates to `DeepSeekBridge`. `bridge/deepseek_bridge.py` line 173 builds its own empty ProxyHandler. Fixture sets proxy required and configured, then observes the effective bridge opener has no ExplicitConnectProxy. | Required process-scoped egress policy is bypassed on the DeepSeek path. This is a local opener-selection proof, with no external request. |
| A03 | P2 | `bridge/deepseek_bridge.py` lines 129–133 and 150–153 converts absent usage into numeric zero. Fixture response omits usage and the returned input/output/total counts are all zero. | Unknown provider usage becomes a false measured zero. |
| A04 | P2 | `bridge/deepseek_bridge.py` lines 140–143 and 205 reports `self.model` as provider alias/family and discards upstream `chat.model`. Fixture upstream reports `observed-different-model` but bridge reports configured `deepseek-flash`. | Configured alias is presented as provider identity without observed verification. Logical caller model compatibility should be kept separate from actual provider identity. |
| A05 | P2 | `bridge/deepseek_bridge.py` line 199 calls the opener with `max(timeout,120)`. A 0.01-second caller timeout becomes 120 seconds in the fixture. | Caller deadline is not preserved, increasing stale/late-result and shutdown exposure. Full downstream stale-effect behavior was not reproduced. |
| A06 | P2 | `adapters/spool/spool.py` lines 457–464 waits on a future inside the executor context. A 0.01-second timeout with a 0.25-second synthetic submit returns after approximately 0.25–0.26 seconds and retains the file. | Executor shutdown waits for the timed-out work. A permanently stuck submit can hold the drain call/lease indefinitely. The indefinitely stuck variant is inferred from executor semantics, not run. |
| A07 | P2 | `adapters/spool/spool.py` lines 369–375 checks capacity under a shared writer lease. Two threads are synchronized immediately after their real capacity reads. Both append successfully to a max_files=1 spool, leaving two queued files. | The advertised capacity bound is racy under supported concurrent writers. Byte capacity has the same check/write gap, inferred from adjacent code. |
| A08 | P2 | `adapters/drain/backoff.py` line 21 computes floating base times `2 ** attempt` before capping. `compute_backoff(1024)` raises OverflowError. Daemon lines 327–329 continually increments attempt. | A sufficiently prolonged Core outage crashes the drainer instead of maintaining capped backoff. |

`repros/material.py` and `logs/material.json` reproduce A02–A08. `repros/unicode.mjs`, `repros/unicode_check.py`, `logs/unicode.json` and `logs/unicode-envelope.json` reproduce A01. The Unicode fixture directly materializes Node-produced bytes to exercise the real Python drain because the isolated runtime lacks native fs-ext. Node validation/hash computation and Python rejection are executed. Actual Node fsync/flock append interoperability is not claimed.

## Additional inferred gap

`attendance/extractor/attendance/pipeline.py` lines 43–80 keeps pending spool work only in a ContextVar, commits PostgreSQL first, then logs/swallows append failures. Lines 260–264 mark extracted assets complete. Lines 383–385 select only pending assets. A crash between commit and append, or a swallowed append error, has no durable spool-publication retry record in this inspected pipeline. PostgreSQL data remains present. This is **INFERRED** cross-store publication incompleteness, not a reproduced production data loss claim. The module explicitly describes its spool copy as optional/best-effort. Root must reconcile that declared legacy compatibility scope with required Core delivery, and check any external replay/backfill consumer before classifying it as an unconditional product defect. Existing offline tests explicitly accept containment of append errors.

## Runtime boundary review

The reviewed School path is `mcp_runtime` → AuthenticatedBridge → BrokerClient/broker → SchoolBroker, with Core replacement composed by `core_runtime.build_runtime`. The reviewed code preserves separate host/worker sockets and distinct school UID, file-bound provider configuration, signed tool/argument/event identity, nonce/expiry checks, current host selection and separate material/processing authority. NativeAuthorityAssembly takes a live held CoreSession and current typed source/context, rechecks selection/config and withholds receipt on uncertain release. Existing manual/document consumers, broker implementation and multimodal leaf implementations remain scanned rather than manually reviewed, so this is not end-to-end authority acceptance.

`stdio_env.launch` builds a fresh environment and PYTHONPATH from the selected source root plus Core. Its trusted host bootstrap path remains operator input. Bare `from deepseek_bridge import ...` in bridge transport requires the flat bridge module directory to be installed on sys.path, as its test setup does. The systemd files reference fixed external release directories. This audit did not inspect those installed trees. Their imports, exact module versions and whether bridge is active remain UNVERIFIED.

## Duplication and non-project source

- Canonical Node spool and Moodle Docker body compare byte-identical after the seven-line provenance header. This is derived-copy review, not a second independent implementation review. Docker builds fs-ext in the same Playwright image and copies production node_modules into the runtime. No Docker build was run.
- Standalone `attendance/extractor/attendance/lean_spool.py` embeds the byte-identical shared Python lifecycle fence, then carries trimmed contract/writer/mapping logic. The copied fence review was reused explicitly. Contract/writer/copy synchronization has executed Python fixture evidence, while native Node interoperability remains incomplete.
- All ten native Hermes test snapshot source hashes match the local PROVENANCE manifest, pinned to upstream `c07501ec411b5364e5b12b7258c25a6a4c758545`, MIT. This proves local manifest consistency only. Upstream remote objects were not fetched. Those source files are excluded from manual project-source counts.
- LINK12 vendor notices were read. BBDownNext pins `581cc986e0385da190eb6bf2a322af2e7611b485` under MIT, DTK pins `31d56df1462e99f24621eb2c6f060af183bf24fd` under Apache-2.0, gallery-dl pins `ef30ea97c68d0d03ec49bd810ffe3fb4965559b7` under GPL-2.0-only, html2text pins `92c191e6abac90957cffabcec316915032d22d9f` under GPL-3.0, FxEmbed pins `bd816334e27d7c3f6c77a27db8a85d04f29fe8de` under MIT, and XHS pins `3261312721f0b37c705ba6515885bc7f34349f2f` under GPL-3.0. Upstream source/generated derivatives are excluded with local-notice provenance. Project wrappers/generators within vendor directories remain project source with semantic review not_checked. No license compatibility or dependency vulnerability approval is asserted.
- Fixture captures, synthetic data, images and generated lockfiles have individual inventory rows. Fixture provenance is accepted only as the repository's local statement, with external validation not_checked. Binary fixtures received byte/hash inventory, not visual/manual source review.

## Actual test outcomes

Full commands and exit codes are in `logs/tests.json`, `logs/more-tests.json` and `logs/python-spool-subset.json`. Original failed results are retained.

| Scope | Actual result | Classification and limitation |
|---|---|---|
| Original spool/drain/hash/interop command | 57 tests, exit 1, 126 failing subtest assertions | FAIL. Native fs-ext unavailable explains Node append/recovery errors, not a demonstrated source failure in fs-ext itself. Interop acceptance incomplete. |
| Explicit Python spool lifecycle/drain plus hash-only Node subset | 49 tests, exit 0 | PASS for exactly this subset, including crash/ACK replay, unbound receipt retention, lifecycle and copy consistency. Original failing interop command remains FAIL. |
| Entire intelligence discovery | 180-second timeout | UNVERIFIED. Independent bounded fixture reproduction found gateway task failed with `AF_UNIX path too long`, socket path length 120, while fixture waits forever on ready. TEST_HARNESS/ENVIRONMENT. |
| Intelligence leaves excluding agy smoke | 105 tests, exit 1, three errors | FAIL. Missing httpx causes two SSE test errors and test_transport import failure. Not accepted as installed transport coverage. |
| Selected School runtime/native/manual/document suites | 73 tests, exit 1, three failures, 24 errors, six skips | FAIL. Missing httpx/markitdown and omitted fixed deploy build helpers affect this isolated snapshot. Conversion-status failures need recheck with declared dependencies before product attribution. |
| Attendance extractor offline discovery | 76 tests, exit 0, 12 skips | PASS only for executed offline checks. PostgreSQL assertions and other skipped assertions remain NOT_RUN. |
| Bridge existing suite | 10 tests, exit 0, five skips | PASS only for translation leaves. Five RELEASE_DIR production-caller checks remain NOT_RUN. |
| JS/Shell structural checks | 69 checks, exit 0 | PASS syntax only. |

The long-path fixture problem is independently recorded in `logs/agy-timeout.json`. Its source is `adapters/agy_gateway/tests/support.py` lines 41–44, where readiness has no task-failure/deadline supervision. No full intelligence acceptance is inferred from the earlier completed test lines.

## Remaining scope and integration handoff

1. Address A01–A08 through root-owned implementation packages, preserve these original results, and rerun affected canonical and Docker-copy consumers. This worker changed audit artifacts only.
2. Finish manual semantic review of every scanned project-owned file using `coverage.json`, including all remaining implementation/tests/config/readmes. No entire module receives full-coverage certification from this report.
3. Prepare an isolated dependency-complete runtime and a short Unix-socket fixture location within the allowed write boundary. Reexecute original suites, required installed-import tests, native parser/authority paths and Node fs-ext interoperability. The current nested audit directory exceeds the host AF_UNIX path bound.
4. Inspect actual release packaging and installed roots for paired import closure. Check canonical exported artifact, installed Core/School/broker, browser/Moodle consumers and GenUI candidate together under root's existing acceptance ledger. No real-provider, native UI, customer or production request was tested here.
5. Reconcile the inferred PostgreSQL-to-spool publication gap against any existing durable replay mechanism and accepted scope.

Rollback is removal of this audit directory only. There are no product modifications, commits, merge, deployment or externally sent effects from this worker. Root alone owns integration.
