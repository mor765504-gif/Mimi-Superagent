# I0 attempt10 — external browser readiness repair

Fixed UI `145528448d2baf3c76807befcab3d89245323f7d`; backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`.
Only the existing browser harness and its narrow readiness test changed.
Product source, runtime mounting, model generation/turn budgets and launcher
are unchanged. C0 owns commit/publication and the genuine VPS/browser rerun.

## Behavior and command

`native-browser-check.mjs` now accepts `--readiness-timeout-ms N`, an integer
from **1 through 300000**. The default is **120000 in external mode** and
**20000 in local mode**. The budget applies separately to initial bootstrap and
history reload; local reload previously used a 15-second polling loop and now
shares the local 20-second default. This is a test precondition budget, not a
product latency SLA. Model/turn polling loops and 4096/4 limits stay unchanged.

Append the option to C0's existing FD-based invocation (host and token stay in
C0's private setup):

```bash
node tests/integration/ui26/native-browser-check.mjs \
  --external-base-url "$C0_EXISTING_FORWARDED_ORIGIN" \
  --token-input-fd 3 \
  --remote-ui-input 145528448d2baf3c76807befcab3d89245323f7d \
  --remote-backend-input 9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146 \
  --readiness-timeout-ms 120000
```

FD 3 must already be inherited from C0's existing isolated token pipe; there is
no argv/env/file token fallback. No remote command or new infrastructure is
introduced here.

Both page entry points require actual `window.ui26.ready === true`. On timeout
the harness throws `TEST_HARNESS bootstrap readiness timeout` before subsequent
`ctx`/view/chat actions. `report.json.bootstrap` records phase, timeout budget,
observed elapsed time and, when available, document state, published readiness,
mounted/failed arrays, shell error code and completed module paths. An absent
`window.ui26` leaves mounted/failed as null, without inventing failed modules.
Module diagnostics omit origins and query strings. An unavailable observation
is recorded as such and does not allow the journey to continue.

The exact original assertion
`window.ui26?.mounted.length===25 && window.ui26.failed.length===0`
and all other browser assertions are retained, together with host-bound
HTTP-only session cookie, inherited FD, same-origin interception, environment
allowlist and external-mode no-local-backend restrictions.

## Actual checks

All commands ran on the existing Mac isolated candidate. Complete commands,
exit codes, log hashes and report summary are in
[i0-attempt10-verification.json](i0-attempt10-verification.json).

| Command | Observed result |
| --- | --- |
| `node --test tests/integration/ui26/native-browser-readiness.test.mjs` | exit 0; 7 PASS; actual helper and page-entry call sites under a virtual clock |
| `node --check tests/integration/ui26/native-browser-check.mjs` | exit 0 |
| `/private/tmp/ui26-i0-a5-runtime/bin/python -s tests/integration/ui26/credential_handle_check.py` | exit 0; existing FD/external adapter, 11 original browser assertions PASS, 0 exceptions/console errors |
| `git diff --check` | exit 0; read-only Git operation |
| Exact operation/assertion comparison | PASS; reverse only documented readiness edits and the remaining driver is byte-identical to the original |

The virtual-clock cases include readiness delayed to 30.1 seconds (past the old
20-second budget), initial/reload timeout stopping before any subsequent ctx
call, positive bounded CLI values, exact-true readiness and available failure
state/observation errors. This is readiness logic evidence, not a real transport
latency measurement. The existing adapter used its local synthetic HTTP model
leaf: three API journey calls and two browser calls, empty tools, max tokens
4096 / iterations 4. No real provider or VPS request occurred. Its browser archive
had no Git/backend tree and started no local backend/model. Existing secret
scans passed, including a token pipe kept open without EOF.

Private local artifacts: `.local/i0-attempt10/{logs,fd-external,commands.json,operation-assertion-diff.json}`.
Raw DOM, logs, profile and state databases are not delivery files.

## Original evidence and handoff

The retained C0 a9 browser report has SHA256
`1b1e2cfae2eb0678226630269f7b8057d43d66cee149dba6b64ed29bf97a17ce`.
It records zero JS exceptions and zero console errors, then a TypeError from
accessing absent `ui26.ctx`. Read-only inspection of the private host log shows
the sequential load sequence still progressing through preferences. The product
publishes `ui26` only after its awaited feature-mount loop, consistent with a
setup-budget mismatch. No product defect or model failure was established by
that pre-chat run. Its original FAIL entry is retained without relabeling or
claiming a product assertion pass. C0's real-model API self-check PASS is supplied
context, not a test rerun by this worker.

C0 must collect the scoped changed files, commit/publish them, and rerun the
real external browser against the fixed remote inputs with the readiness option.
That genuine rerun is NOT_RUN here. No owner suites, native/recursive agents,
Git mutations, production actions, infrastructure changes or real provider
calls were performed. STOP_REQUESTED was absent at entry and final check.

## Changed executable SHA256

- `tests/integration/ui26/native-browser-check.mjs`: `2ddeed2b4c28404d7b83798b5795926ed25775470ea69c9dcd411350f6ec47c1`
- `tests/integration/ui26/native-browser-readiness.test.mjs`: `95102662d1e1f4eb2d70cb275f378d6aa739ac2d72236325a878ebdb93090cc4`
