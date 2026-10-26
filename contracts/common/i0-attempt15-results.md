# I0 attempt15 — collected native materials replay PASS

The exact U01/U09/U13 leaves merged normally without conflicts. One replay on
the actual collected candidate passed **10/10**: the original eight shared
native checks, exact human text after cold reload, and unchanged native API
materials envelope. Driver / browser / host exit **0 / 0 / 0**. No manual U09
host dependency injection or test renderer invocation.

[Design and rollback](i0-attempt15-blueprint.md).
[Machine-readable verification](i0-attempt15-verification.json) contains full
working hashes, all 52 owner heads/ancestry, commands, config and private paths.
Designated C0 collection output: `.local/i0-attempt15/result.json` (same bytes).
No deliverable commit or push; C0 collects and publishes as instructed.

## Exact assembly and fixed tested baseline

UI started at `18351e92c0be9fa5a3f0070718f1f1e9f405eb02` on
`codex/ui26-i0`. Each command `git merge --no-ff --no-edit <exact-head>` exited 0:

| Owner / exact head | Normal local merge commit |
|---|---|
| U01 `e1aa77386ef42cd6102ce8d5646721c4d3ea5a9c` | `9a76261e64387a75679cd5c09a4a006e1c8cb80a` |
| U09 `5da9f8193beb5ef4adc8dd4457633509912e9f52` | `90c41d4fac3c6752e59f9e37dc6d0d9b7f7424a4` |
| U13 `265142d331e336b7247957b7cc90a9d9debdfd36` | `86f0453ea8150ec6950678c55ccd83e80d66e3ee` |

Backend `codex/ui26-i0-backend` remains clean at
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`; all three requested backend
heads were already ancestors. All current 26 lab and 26 backend owner heads are
ancestors of their integration candidates. UI product diff from start is only
four exact owner leaves, byte-identical to the accepted heads:

| Product path | SHA256 |
|---|---|
| `web/features/target_role/feature.js` | `e2fe3fc46ec5031dfc0a24e9339160ae352a502c7803e67a922a882bd8de667a` |
| `web/features/target_role/material-presentation.js` | `2418999f8312fb68f5215b005eef74db3868995112347c62f4aa7e7f4de43d16` |
| `web/features/attachments/feature.js` | `77c1e952ade2bc4b9aa7eb4a61d8fa7ba1afde595dfc9408bb5a6f018370bc95` |
| `web/features/gu_renderer/feature.js` | `18ffa43baae365341350fd6894aecf3fdec4d06320747ff0968f45a9830f23e2` |

The tested baseline is merge candidate
**`86f0453ea8150ec6950678c55ccd83e80d66e3ee` plus these working harness bytes**:

- `tests/integration/ui26/materials-browser.mjs`:
  `94105805198dcb789059f2514d33da750577503e072649a9a2cbee92c67a961a`
- `tests/integration/ui26/check_materials_a14.py`:
  `74cb9d860082af5f87ee3efa06ac346de95126728b3dd74245b386560adb88da`

Hashes were recorded immediately after replay, with no intervening source edit.
Later report/publication commits do not change this fixed tested baseline.
Local `origin/main` refs match C0's fetched UI
`9ae1cf96d2100e85f8e58ef78d535088d339df36` / backend
`6c09ec925395ead87fd97c95198a6c34b3db872d`. Worker performed no fetch, main
write, branch switch, reset, force or remote mutation.

## Shared native replay and evidence

Exact runner, executed once from I0:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -s tests/integration/ui26/check_materials_a14.py \
  --candidate . --backend .local/backend \
  --native-original .local/i0-attempt6/native-original \
  --output .local/i0-attempt15/materials-native
```

Exit **0**; `.local/i0-attempt15/replay.log`. The driver launches actual
`tools/run-ui26-model.py --fake-model --generic-materials`, the existing Core
Store and native `HermesMessageReader`, then Chrome 18391 against UI 18265.
Exact host/browser argv and both child exits:
`.local/i0-attempt15/materials-native/command.json`.

All ten assertions PASS in `materials-native/browser-report.json`:

1. Complete normal feature registry, fixture false, no failed mounts.
2. Actual text/image file inputs produce two complete MaterialRefs in A.
3. One native user message carries those exact refs and A identity/run.
4. U01 completion binds both uploads to original native message 1 in A.
5. Cold reload retains native and attachment history, IDs/session/refs.
6. Authenticated original readbacks match the selected byte hashes.
7. Anonymous original read returns 401.
8. Exactly two original controls render through normal projection.
9. Fresh document, ready true; displayed user text is exactly
   `U09 a6 synthetic attachment history check. Do not call tools.`
10. Native API content remains identical, with the complete original materials
    envelope and exactly the uploaded refs.

`materials-observation.json` confirms the same Core Store, actual native reader,
MIME policy `image/png` + `text/plain`, one native AIAgent, zero tools/toolsets,
one loopback fake ModelLeaf request, and user 1 / assistant 2 only in A.
Read-only immutable DB audits independently match API content/IDs/roles and two
Core `bound` rows, session A / message 1 / exact MIME and selected SHA256.
They are `.local/i0-attempt15/{native-db-content-audit,core-db-audit}.json`.

All 11 browser-served source hashes and 798 loaded Python source hashes match
the candidate/backend/prepared isolated native bytes. Runtime closure:
`materials-native/materials-runtime-sources.json`. Private preserved state:
`/private/tmp/i0-a14-materials-3hj55xb8/state`, including `native-sessions.db` and
`core.db`; copied native source is its sibling `native-source`. Native input
remains `.local/i0-attempt6/native-original`, operator pin
`c07501ec411b5364e5b12b7258c25a6a4c758545`; existing preparation and runtime
are unchanged. No new independent upstream provenance claim.

The reload screenshot `.local/i0-attempt15/materials-native/reload.png` was
visually inspected: exact human text, both file controls and assistant
Slider/Button/App are visible. The existing HTTP 503 toast remains outside
this attachment/presentation repair scope. Browser runtime exceptions: zero.

## Minimal harness support for C0

Only the two harness paths above and I0 reports were edited after merges.
`materials-browser.mjs` now records neutral native-materials boundary metadata
and accepts `--model-mode MODE`. Every supplied mode is labeled
`CALLER_SUPPLIED_NOT_INDEPENDENTLY_ATTESTED`; default is `UNSPECIFIED`. This
local runner explicitly supplies `EXPLICIT_FAKE_MODEL_HTTP`. A later actual
host must supply its actual mode and retain C0's independent host evidence.

Both boot and cold reload await actual `window.ui26.ready === true`, with
120000 ms default readiness bound; `--ready-timeout-ms` optionally sets a
positive bound up to 300000 ms. A pre-reload document marker must disappear,
so the old ready document cannot satisfy the cold-reload assertion. The local
driver's overall browser timeout is 420 seconds. WAN timing is not exercised
here; no 20-second instant-network assumption remains.

C0 can use its existing live-host harness, selected actual model, synthetic
files and Chrome 18391. After that harness supplies the token through inherited
FD 3 and **closes the writer**, the existing browser invocation is:

```sh
node tests/integration/ui26/materials-browser.mjs "$OUT" 3 "$TEXT" "$IMAGE" \
  --model-mode C0_SELECTED_ACTUAL_MODEL --ready-timeout-ms 120000
```

`OUT` is a fresh existing output directory; TEXT/IMAGE are staged synthetic
fixtures. Mode is descriptive caller input, not attestation. The browser still
reads only the inherited FD until EOF; no token appears in argv/env/files.
The local run also used a separate inherited token output FD and created no
`browser-session-token` file. No new FD/token framework was introduced.

## Reused proof, preserved failures and remaining gates

All 13 relevant product hashes match U13's accepted working composition.
Reuse [U13-a5](../../tests/features/gu_renderer/U13-a5.md) and its exact-leaf
15-check native-green evidence for actual original clicks, repeat projection,
B switching, disposal and positive native assistant GenUI. These are inherited
owner checks, not a second execution on this merge SHA. The concise joint
Luna verdict is `/Users/run176504/.control-plane/lanes/ui26/results/ATTACHMENTS-luna-a1.md`;
CLI model header/exit attestation is C0-provided, not independently obtained here.

U09 a6 0/2 FAIL, U01 final-v2 reload FAIL, and both I0 a14 7 PASS / 1 FAIL
runs remain intact at their original evidence/state paths. Failure artifact
hashes are in verification. No historic FAIL was relabeled.

Shared model host/launcher, ASR guard and material MIME service source hashes
are unchanged from a14. No backend/writer/migration change or ASR replay.
Scope/source review, syntax parsing and whitespace checks pass; no full suite
or owner matrix rerun. Two initial read-only ancestry query mistakes selected
zero refs and exited 1; corrected queries verified all 52 without changing
source or replaying the journey. `.local/i0-attempt15/audit.json` records audit.

C0's VPS selected-model replay remains **NOT_RUN here**. Raw model HTTP payload
capture is **NOT_RUN**, with no added gate. Bili policy/source consumer, existing
CI billing/required CI execution and personal account/library/org setup remain
separate. No global RC, production or deployment claim.

Ports 18265/18391 are closed; STOP_REQUESTED absent at final audit. No recursive
or native agents, Superpowers, STATE edits, paid ASR, real provider/credential
access, SSH or real outbound action. Rollback is scoped normal revert, using
first parent for these merge commits, while retaining every data/evidence tree.
