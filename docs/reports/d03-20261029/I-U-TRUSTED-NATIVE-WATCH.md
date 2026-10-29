# I-U trusted native watch checkpoint

Source `a4ac3c69f94963e6735c3d313c3b155e4f0d5fc4`, based on existing UI main `e55cd2704579ea0fc8ccf09e17b01066ed33d6f8` (already an ancestor after fetch). Same original D03 run/deadline; not production or fullD03 acceptance. Paired backend source is [fd59519ba](https://github.com/mor765504-gif/assisthub/commit/fd59519ba91ded8fbae42d5102cabe2c4e973f4c), report/head [5e8a3cf8c](https://github.com/mor765504-gif/assisthub/blob/5e8a3cf8c34c63287d16a6c08a44df3b9299d821/docs/reports/d03-20261029/I-B-NATIVE-AND-NOTIFICATION-SOURCE.md). That backend still has two known legacy schema18 failures and pending new-head CI.

Native identity generation changes now reach the normal enterprise producer through a host-injected watch factory and authenticated open/poll/close routes. The bridge atomically receives Core snapshot0, checks epoch/sequence, forwards only identity-free terminal1 after selector rotation for the same authenticated principal/profile, and rejects other principals. EOF, bad frame/order, expiry and errors retire old consumers. Pending long-poll responses are heartbeats, not new authority. The backend still checks current source/Policy/fence independently.

The UI clears old finance/meeting state on the actual event, rejects late results and does not start stale downloads. Existing request pre/post checks are additional. Watch handles are bounded128, lifetime300s, idle lease30s; owned ports/readers close on disposal. Host construction must supply the actual trusted factory and call HostAccess.close; default installed bootstrap is not proved here. No selector or authority is taken from browser input.

## Actual scoped verification

C0 independently ran2 native/HTTP protocol tests,3 actual Store finance tests,15 portable server tests and34 Node tests, all exit0. The native case measured30.08s idle cleanup and zero remaining Core watches. Three moved real finance test method ASTs are identical to their original methods; ordinary discovery no longer requires an external backend at import. Explicit integration requires the paired backend and never skips/falls back.

Worker93 and C0 independently ran actual local Core/private AF_UNIX watch → authenticated normal App/HTTP → isolated Chrome. Core/UI were same-process threads; identities, signer, authority, finance facts and semantic selection are synthetic. Four generation snapshots and three binding-change terminal frames drove same-page reset. Delayed old answer/export network bodies and Response.json completed after the actual invalidation, with no old content or stale download. Current270-byte Chrome export equalled the scoped CoreStore payload/digest. Actual local meeting tasks were0 before review/confirm and1 afterwards, with a real receipt. These are controlled effects, not real customer, OS-native identity, provider, original PDF or installed-host proofs.

After backend95's recovery-only field fix, worker97 and C0 reran the browser scenario against current backend server SHA256 `f5bb063b11feead0d00208648a21039a25a75b7b04131e02e58db14e2994994e` and protocol SHA256 `dcb7906f3b55ffa35d5d7deefcc09a91b22df4b30d4229ea548b75d37184f7ea`, exit0. The synthetic export digest remains `9a8c449395366aaee3a08be93e36783c898701dc8f84523540ec43cbab1d3c93`. C0 retained a closed-client BrokenPipe traceback during owned teardown; the scenario assertions and byte comparison passed, without claiming silent network teardown. Earlier failed selector/terminal races and CDP date-input attempts remain private and unchanged.

The fixture now creates a NEW private0700 output directory by default, or accepts a NEW absolute D03_NATIVE_WATCH_OUT. C0 verified the explicit positive run and refusal of the already-used output before Core launch, with existing bytes unchanged. Worker97 also checked file/symlink/nonempty refusal and unique default directories. No prior evidence/Profile/user asset is overwritten.

## Reproduce

From this UI checkout with the existing Python3.11 environment and paired backend source:

```sh
D03_BACKEND_ROOT=/Users/run176504/Documents/Codex/assisthub-wt/d03-backend-integration-20261029 D03_UI_ROOT="$PWD" /Users/run176504/.control-plane/briefs/d03-20261029/runtime/bin/python -B tests/integration/fixtures/d03_native_watch_fixture.py
D03_BACKEND_ROOT=/Users/run176504/Documents/Codex/assisthub-wt/d03-backend-integration-20261029 /Users/run176504/.control-plane/briefs/d03-20261029/runtime/bin/python -B tests/integration/d03_native_context_contract.py -v
D03_BACKEND_ROOT=/Users/run176504/Documents/Codex/assisthub-wt/d03-backend-integration-20261029 /Users/run176504/.control-plane/briefs/d03-20261029/runtime/bin/python -B tests/integration/d03_finance_backend_contract.py -v
env -u D03_BACKEND_ROOT /Users/run176504/.control-plane/briefs/d03-20261029/runtime/bin/python -B -m unittest discover -s tests/features/enterprise_finance/server -p 'test_*.py' -v
node --test tests/enterprise_mount.test.mjs tests/features/enterprise_mount.test.mjs
```

Raw receipts/logs/screenshots/downloads/Stores stay under private work/d03/I-U/epoch7, outside Git. C0 visual inspection saw enterprise cleanup and task receipt evidence, but the fixture's main chat remains unconnected and showed an unmounted-route toast; this is not whole-UI or user visual approval. Actual approved PDF bytes/locator/viewer and viewer invalidation, independent-process/default installed host, real customer/provider, current remote CI/merge/deployment and fullD03 remain NOT_RUN. Original28 FAIL/PARTIAL and other prior evidence remain fixed.
