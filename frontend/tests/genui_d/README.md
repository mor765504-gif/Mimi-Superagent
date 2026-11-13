# D browser fixture execution

Read the installed ego-browser skill before browser actions. The reusable Ego script requires an explicit caller configuration containing numeric `spaceId`, existing `page` label and absolute fixture `url`. Prepend a declaration of `genuiDConfig` to ego-module-qa.mjs and pass the combined source to `ego-browser nodejs`. Missing configuration fails before any browser action. It resumes the given existing Space and never creates or finishes a Space.

The isolated integrated server requires explicit `--root` frozen repository file snapshot and `--port`. It uses actual A repository, Core SQLite, B Node validator and C HTTP routes. Native history and identity are fixtures. The integrated page mounts actual B runtime/U13 and C U14, forwarding actual DOM input through test-only U01/shell ports. No actual provider call is made. `/d/reset` discards only its own temporary fixture store.

The six workload measurements keep 200 historical message DOM subtrees, exact UTF-16 sizes 10k/50k/100k and scheduled rates50/200 per second. Actual arrivals, every merged event wait and final full correction are retained. Two setup frames allow the historical view to load before measured events start. All delays after event receipt remain counted. Both earlier setup measurements and later measurements must retain their own manifests and results.

These fixtures do not close normal ProductRuntime entry, production, physical IME/touch or M2 device acceptance. App continuity is independently measured with opaque-origin allow-scripts iframe document nonce, local state and loads. Required full scenario remains open if any assertion fails or required observation is absent.

## Final actual-shell fixed workload (root execution pending)

Use `/d/final` on `integrated_server.py`. It derives the original `frontend/index.html`
by replacing **only** its module entry with `shell-entry.mjs?final`; `/web/` serves the
actual source tree. `shell-entry` shares its bootstrap with `final-workload.mjs`.
The original prototype, real U01 ChatSender → parseSSE → ChatSession → projection,
U13 and shell-owned `threadScroll` run unmodified. Synthetic native SSE, history,
identities and model output are explicit fixtures. The loopback server runs the
existing actual A repository / Core SQLite / Node validator / C routes. This does
not run ProductRuntime, a real provider or native browser acceptance.

Each scenario has 200 historical rows **including one persistent App** (199 user
rows + App1), then one live assistant message. Required cases are exactly
10k/50k/100k UTF-16 × 50/200 scheduled deltas/s. Each has 100 deltas + final full
correction + terminal = 102 individually correlated waits, including merged waits.
Arrival is captured before serialization, fixture Core observation and U01 work;
raw renderer receipt timestamps are retained separately. Native wire sequence,
renderer event ID, presentation key, exact patch cursor and prefix length must
agree. Scheduled times, actual arrivals and lateness remain in the receipt; late
arrivals are not rewritten to their nominal schedule. No missing event can pass.

Acceptance retains event→DOM p95 ≤50ms, active-job p95 ≤8ms, all three flags true,
and ≤1 patch/message/**native rAF timestamp**. Full native rAF callback elapsed
covers shell scroll/layout overhead. Inclusive job accounting adds actual U01
Session.apply + complete sender emitter/projection synchronous work, compile
slices and full native callback time. Shared callbacks are conservatively charged
in full to each involved job; callbacks without renderer observations (including
shell scroll follow) are charged to the latest job. Idle waits are excluded.
Both original work-slice and inclusive active budgets must pass. Raw observations,
callback samples, U01 samples, history mutations, App nonce/state/node/window and
foreground observations remain inspectable. Any historical subtree write or
full shell thread render during measurement fails; the harness does not suppress
actual U01 behavior to obtain a pass. No focus, click, navigation, window activation
or scroll port replacement is performed by this harness/runner.

After the selection repair owner finishes, root must **refresh** the final source
snapshot. Earlier snapshots are only declared fixture-check candidates:

```sh
python3 frontend/tests/genui_d/freeze.py --output .local/genui-final-workload/FINAL_SOURCE
python3 frontend/tests/genui_d/integrated_server.py --root .local/genui-final-workload/FINAL_SOURCE --port PORT
```

`freeze.py --root SOURCE --output NEW_DIRECTORY` also supports a caller-selected
source. Existing output directories are rejected. Index, prototype, scroll owner,
U01, U13, A, Core, validator, C and test entry hashes are included, checked against
source before publication, and exposed by `/d/source`. Manifests contain relative
paths and content hashes, never the private absolute source root. The generated
legacy `shell.html` is included in the frozen manifest as a derived fixture.

Root loads `http://127.0.0.1:PORT/d/final` using its existing WK/native page when it
is ready to run. Root owns foreground scheduling; this worker never changes it.
Then run the caller-config entry:

```sh
node frontend/tests/genui_d/run-final.mjs CALLER_CONFIG.json
```

Caller config (keep actual paths in `.local`, outside tracked delivery):

```json
{
  "url": "http://127.0.0.1:PORT/d/final",
  "sourceRoot": "PATH_TO_FINAL_SOURCE",
  "manifest": "PATH_TO_FINAL_SOURCE/manifest.json",
  "outputDir": "PATH_TO_RESULTS",
  "adapterModule": "./native-adapter.mjs",
  "environment": "ROOT_OBSERVED_ENGINE_AND_DEVICE"
}
```

The caller's adapter exports `async evaluate(fn, argument)` against its already
loaded page (normal browser evaluation semantics, awaiting returned promises).
It must not navigate/activate windows. Root can also directly import
`runFinalWorkload(config, {evaluate})`. The runner verifies local and served hashes
before/after each of all six cases; source drift aborts rather than accepting a
mixed candidate. Failure diagnostics are saved before the next case resets state.
Caller environment is a declaration, not trusted native identity evidence. Root
must pair results with its native engine/device evidence and final source hashes.

Local deterministic checks (no browser or provider):

```sh
node --test frontend/tests/genui_d/*.test.mjs
python3 frontend/tests/genui_d/final_fixture_test.py
```

These checks verify workload/collector rejection cases, index derivation, frozen
source origin, served source bytes and actual A/Core/validator/C readback. Native
performance and real-provider closure remain **NOT_RUN** until their owners execute.
The old `integrated.mjs` foreground PASS retains only its historical test-port scope.
