# I0 targeted repair attempt 2

Implementation verification complete for the failed-mount subscription defect and
the two requested integration gaps. Independent acceptance remains C0/Luna's task.
No Git operations, delegation, U07 edits, production changes or external sends.

## Baselines and scope

- Supplied I0 candidate: `4c7491c74df4598eaaa2b5811c4dc60e4b61baf0`, branch
  `codex/ui26-i0`, existing PR27. This repair is an uncommitted working-tree delta;
  no new candidate SHA or upload is claimed.
- Real U07 lab input: `6a543b05fcfe43e002c21b03859dfe3a12259d26` from
  `/Users/run176504/Documents/Codex/ui26/U07`.
- Real U07 backend input: `994d14cdfd7036cd0a1a878b164210cb78528442` from that
  worktree's existing `.local/backend`, never the dirty shared AssistHub checkout.
- Commit refs above are assignment inputs, not Git-verified claims. Exact input
  SHA256 values are in `.local/i0-attempt2/u07-source-baseline.json`. Six consumed
  U07 feature/backend file hashes matched its existing `source-evidence.json`;
  copied and HTTP-served `feature.js` matched the source byte hash.

Original independent FAIL remains unchanged at
`/Users/run176504/.control-plane/lanes/ui26/results/I0-luna-a1.md`, scoped to the
original I0 SHA. Original browser/visual evidence remains in `.local/i0-browser/`
and `.local/c0-acceptance/` at that SHA. It was not rerun or relabeled as evidence
for this delta. This delta changes event ownership/lifetime, not the imported
HTML, CSS, mascot, prototype renderers or layout. New browser evidence below
specifically covers the affected real feature mount/action/context path.

## Changed paths

- `web/shell/runtime.js`: stable context per feature, shared by its mount and
  action handlers. Track each context's subscriptions; unsubscribe on rejected
  mount and disposal. Unique listener wrappers preserve sibling registrations
  even when they use the same callback. Returned resource cleanup still runs;
  one throwing cleanup does not prevent other features from releasing listeners.
  Async mount completion after disposal runs its returned cleanup immediately.
- `contracts/common/mount-v1.md`: document scoped context and automatic event
  cleanup; non-event resources still use returned cleanup.
- `tests/integration/i0/runtime.test.mjs`: reproduce async failed-mount leak,
  preserve shell/sibling listeners, prove mount/action context identity and
  disposal despite throwing resource cleanup.
- `tests/integration/i0/test_host.py`: extend existing executable-entry test with
  an actual SSE response importing `server.app.Response`. Read the first complete
  frame while the generator is blocked before producing its terminal frame;
  delay terminal release, then verify the second frame and EOF.
- `tests/integration/i0/serve-u07-fixture.py`: disposable assembly using unchanged
  U07 feature/backend, its existing external-fixture setup, real temporary Core
  Store and real I0 host. Use the real workline index and registry generator;
  discover the real Python feature through `App.register_features()`.
- `tests/integration/i0/browser-u07-check.mjs`: isolated Chrome against that
  assembly, exercising actual `main.js`, generated registry, loader, real U07
  renderer and original DOM button. Logs, screenshot and source baseline stay
  under `.local/i0-attempt2/`.
- `contracts/common/i0-attempt2-results.md`: this bounded repair receipt.

## Actual commands and results

Run from `/Users/run176504/Documents/Codex/ui26/I0`.

| Command | Exit | Observed result | Raw evidence |
| --- | --- | --- | --- |
| `node --test tests/integration/i0/runtime.test.mjs` before repair | 1 | 5 passed, 2 failed; leaked callback and teardown leak reproduced | `.local/i0-attempt2/runtime-red.log` |
| `node --test tests/integration/i0/runtime.test.mjs` after repair | 0 | 7 passed; failed listener absent, siblings and shell listener intact, action rollback and teardown verified | `.local/i0-attempt2/runtime-final.log` |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests/integration/i0 -p test_host.py -k executable` | 0 | Executable raw-response and delayed SSE check passed | `.local/i0-attempt2/sse-final.log` |
| `node tests/integration/i0/browser-u07-check.mjs` | 0 | All 6 browser checks passed, `mounted=['connections']`, no failed mounts or uncaught exceptions | `.local/i0-attempt2/u07-browser-final.log`, `u07-browser.json` |

SSE final run: first complete frame observed at 0.007161 s, terminal/EOF at
0.335661 s. The gate file was absent and the terminal production marker did not
exist when the first frame was read; this proves incremental delivery rather
than an aggregate-body assertion. These are test timestamps, not application
opening measurements.

Browser: original settings click rendered five U07 fact rows. Clicking original
Zotero `data-act=connect data-id=c2` produced a real Core `PASS` receipt/version 1
and fresh readback, then changed the button to 停用 and `full_ready` to true.
Gmail remained disabled. Emitting `connections:reload` proved the successful
mount's subscription still functions with the scoped context. Network evidence
records actual loader/registry/feature requests and action/readback HTTP 200s.
Screenshot: `.local/i0-attempt2/u07-mounted.png` (visually inspected).

The fixture host and isolated Chrome were stopped by their own recorded PIDs;
see `.local/i0-attempt2/process-cleanup.json`. SSE subprocess cleanup is in the
test's `finally`. Ports 18266, 18267 and 18269 were observed closed after tests.
Disposable app/Core data stayed under `.local/`; U07 and shared services were
read-only. STOP_REQUESTED was checked before significant steps and remained clear.

## Remaining connection / acceptance tasks

- C0 commits/uploads this scoped delta and assigns the independent Luna High
  review to the resulting candidate. This implementation report is not self-acceptance.
- Live host-session verification, Core IPC registration/migrations, Hermes bridge,
  provider credentials and actual consumer integration remain the existing owner/
  C0 integration work. The fixture runs do not establish any of those outcomes.
- No full U07, all-producer, live backend, RC or production acceptance is claimed.
  No unrelated full test/visual suite was rerun. Rollback is a normal scoped revert
  of this delta and does not delete user data.
