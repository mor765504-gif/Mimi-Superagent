# I0 wave9 construction handoff

U13a4 and U14a2 are normally merged as exact committed objects. The original a7
native browser gate and delayed real Core queue closure pass. The existing model
launcher/browser harness now supports a separate inherited UI-token output FD
and external-server browser mode. This is source/affected-verification readiness,
not independent acceptance or production acceptance. C0 owns the shared-file
commit/publication, selected VPS real-model execution and final four groups.

## Fixed candidate and bounded changes

Start UI `d9e98ba32ecb3b387da0bfd204c06b72aeaab048`; backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`.

| Exact owner object | Normal local merge |
| --- | --- |
| U13a4 `55b80bea1be8f98fc4fc7ceb780d0ebf2babf159` | `13ff2eb609861cf635574903a4896580f75a0f40` |
| U14a2 `039b9fb253666b71f00caf2357bb273de12fc33b` | `c0292baf378f05780d2ce9385f9c70b0a1cf50ed` |

Collected UI HEAD is `c0292baf378f05780d2ce9385f9c70b0a1cf50ed`; backend HEAD stays
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. All 52 exact owner UI/backend heads in
`.local/integration-inputs-a9.json` are ancestors. Manifest SHA256:
`952e5d1859b2903bf298a635716f05b54aeecb35f9c77e89c3d0f9ac81abf7aa`.
Full inputs, parents, individual hashes and evidence are in
[i0-attempt9-candidate.json](i0-attempt9-candidate.json).

Only owner product paths changed through those commits:
`web/features/gu_renderer/feature.js` SHA256
`8b8942f67c602e55720b4b545c79477888d6576262e9f2c8042ae812f19fa97e` and
`web/features/gu_actions/feature.js` SHA256
`f0622e7c3d621f03b87c3d8c39c32919a807f1b3956705c2cb45f2069ac62ead`.
No owner module was edited by I0. Existing shared registration, source/ASR
composition, U01 sender/draft insertion, UI layout and 36+U26 scope are retained.
No Core migration or backend change is needed.

Four new shared working files remain uncommitted for C0:

| Path | SHA256 |
| --- | --- |
| `tools/run-ui26-model.py` | `f527ad5411dd43dd49ad74df9b12356f4a539d734748bf3a98c1e12df912c85a` |
| `tests/integration/ui26/native-browser-check.mjs` | `26450f467948f661adcb7c0d153bbcd0b562c026bd35c5c329561d8dd0f85f4a` |
| `tests/integration/ui26/credential_handle_check.py` | `99fad44bae9b1d65b861a91a49b88fc0b5f26b35626e336b23b8bd2d9d258211` |
| `tests/integration/ui26/model_journey.py` | `c6f4596f5e05c5cd3f13e40a86c54edafe6b0614d35dfec000473bbb631e5bd3` |

Scoped working-map SHA256 is `e22f5211fb61f5886186f0af8573438a4745024f6fca95dccec5ebce816b8b64`, computed from compact sorted JSON
`{relative_path: sha256}`. Reporting artifacts are excluded to avoid self-reference.
A later C0 commit must retain these tested bytes and preserve this baseline.

The dependency chain is unchanged: authenticated Core GET -> U13 runtime restore
-> U14 per-block queue -> actual U01 next turn. U13 treats events as locators,
never authority. U14 awaits runtime dispatch, retaining PUT/GET rejection,
identity/run/unmount guards, duplicate turn claims and no automatic retry.
Rollback uses scoped normal reverts, preserving Core/native state, action claims,
errors and historical evidence. No shared history rewrite or database cleanup.

## Actual affected checks

Commands, exits, sourceBefore/sourceAfter maps and report hashes are in
[i0-attempt9-verification.json](i0-attempt9-verification.json). Private raw logs
remain under `.local/i0-attempt9`; no database/session export is part of delivery.
All executions here used Mac, imported pinned native Session/AIAgent/SessionDB,
actual Core/application/Chrome and a local synthetic model HTTP leaf.

| Actual command | Exit / result |
| --- | --- |
| `node --test --test-skip-pattern='C0 producer probe' tests/features/gu_renderer/restore-consumer.test.mjs tests/features/gu_actions/await-control.test.mjs tests/features/gu_actions/actions.test.mjs` | 0; 20 PASS; includes failure propagation/no retry |
| `node .local/i0-attempt9/original-native-browser.mjs` | 0; original a7 harness SHA `34ae1af266269037cbc34bc699a89ceea7adcfb6bba37ccf48e234a645c0b2a0`; ten original assertions unchanged, all PASS |
| `node .local/i0-attempt9/queue-native-browser.mjs` | 0; 14 PASS, including every original expression and four delayed-read checks |
| `$PYTHON -s tests/features/gu_actions/check-native-persistence.py .local/i0-attempt9/queue-native-browser/report.json` | 0; read-only native/Core aggregate checks PASS |
| `node tests/integration/ui26/native-browser-check.mjs` | 0; default fake mode, ten original assertions PASS |
| `$PYTHON -s tests/integration/ui26/credential_handle_check.py` | 0; final FD/external adapter, three API journey calls + two browser calls, tools 0; 11 browser checks PASS |
| `node --check tests/integration/ui26/native-browser-check.mjs`, Python compile, `git diff --check`, invocation `bash -n` | 0 after correcting the invocation template's Bash compatibility; no real SSH/model invocation |

For browser commands, `UI26_NATIVE_ROOT` was the retained
`.local/i0-attempt8/native-final`; evidence used fresh per-test output directories.
The queue harness changes only operations to delay delivery of actual GET
responses, never response content/status, while retaining all original assertions.
Observed PUT expected versions `[0,1]`, readback revisions `[1,2]`, final `hours=5`
at revision 2. Button waits through both readbacks, including duplicate clicks.
Native persistence contains two user/two assistant rows, exactly one next-command
row and one revision-2 accepted action claim; one canonical Core record remains.
Canonical message `2`, App node and its browsing context are retained. Reload
restores the persisted control. All four browser runs have zero uncaught
exceptions and zero captured console errors.

Each receipt retains its actual working-file map. The final change affected only
external-mode inventory and its test. Its final FD run from a four-file archive
(no `.git`, backend, native tree or Python environment on the browser side) hashes
exactly to the delivered map above. Earlier original/default/queue receipts keep
their measured harness hashes; their owner product/backend bytes are identical.

## Existing model harness extension

`run-ui26-model.py --session-token-output-fd N` writes the newly generated isolated
UI token to a separate inherited writable FD >=3, then closes it. It rejects using
the provider credential input FD for that output. Without the option, fake mode's
existing token file/default behavior is retained; real mode never creates that
file. No bootstrap route, new product auth or second runtime is introduced.

The browser accepts `--external-base-url`, `--token-input-fd`, `--remote-ui-input`
and `--remote-backend-input`. External mode starts Chrome only. It consumes a
bounded newline-terminated token; it does not wait for EOF on a live SSH pipe.
It sets a URL-bound, HTTP-only, SameSite Strict session cookie (Secure for HTTPS)
in an incognito profile and intercepts other HTTP(S) origins before sending them.
No global auth headers, token URL/argv/env/log/file, local backend/model startup or
credential fallback is used. The local test keeps its token writer open for the
entire browser run, scans outputs/state/profile for secret bytes, and confirms
zero UI-cookie rows in the profile cookie database after Chrome exits.

Remote fixed input IDs are recorded as C0-supplied metadata with
`remoteInputsVerifiedByDriver=false`, separate from local harness hashes. The
browser cannot certify a remote server commit from an ID supplied on argv.
The local test IDs are explicitly prefixed `LOCAL_ADAPTER_TEST:` and do not claim
VPS evidence.

Real API/browser requests now explicitly ask for `hours`, range 1..8 containing 5,
initial 2, and the `Use {hours} hours` turn action. Visible Button labels remain
free and are never compared. A visible App counter and its startup-key/tick
observation protocol are explicitly requested for continuity measurement. No
response markup is generated/replaced by I0, no GenUI validation is relaxed, and
deterministic fake leaf expectations remain separate.

The native factory retains **max_tokens 4096 / max_iterations 4**, empty tools,
no MCP and no fallback model. The final local FD adapter observed five calls
(three API journey, two browser), all with the 4096 output cap. C0 reports selected
official endpoint metadata HTTP 200, model `deepseek-flash`, context 1048576; I0
has not called or independently verified that endpoint. Its URL was not supplied
to I0. `provider=custom` is an allowed transport label for that exact same official
OpenAI-compatible endpoint, using native `api_mode=chat_completions`; it does not
mean switching the actual model or endpoint. Real provider conversation: NOT_RUN.

## C0 Linux staging and SSH browser invocation

Use C0's published collected commit IDs, whose source bytes match the map above.
The existing native pin remains `c07501ec411b5364e5b12b7258c25a6a4c758545`.
This stages source only, using an existing runtime; no install/service change.

```bash
UI26_STAGE_ONLY=1 bash tests/integration/vps/stage-native.sh \
 "$LAB_SOURCE" "$C0_FIXED_UI_SHA" "$BACKEND_SOURCE" "$C0_FIXED_BACKEND_SHA" \
 "$NATIVE_SOURCE" c07501ec411b5364e5b12b7258c25a6a4c758545 \
 /tmp/ui26-a9-collected "$PYTHON"
```

A local Linux adapter reproduction uses only the synthetic leaf. Run this Python
check from C0's fixed collected Git worktree, with `.local/backend` pointing to
the matching backend Git worktree; its pre-existing input-ID lookup uses Git.
The external browser driver itself supports an archive with no Git/backend.

```bash
cd "$C0_COLLECTED_UI_WORKTREE"
UI26_NATIVE_ROOT=/tmp/ui26-a9-collected/native-patched \
 UI26_FD_EVIDENCE_DIR=/tmp/ui26-a9-fd-evidence-NEW CHROME_BIN="$CHROME" \
 "$PYTHON" -s tests/integration/ui26/credential_handle_check.py
```

For the selected real model, C0 first supplies its existing credential FD **on
VPS**. A separate fresh API-only journey may use the existing launcher with
`--self-check`; it shuts down after three agent calls. Do not reuse its populated
session state for the browser test. Example inside C0's existing FD owner:

```bash
# FD 3 is already an inherited readable pipe, supplied by C0 on VPS.
env -i PATH="$PATH" LANG=C.UTF-8 "$PYTHON" -s tools/run-ui26-model.py \
 --python "$PYTHON" --backend ../backend --native ../native-patched \
 --state-root /tmp/ui26-a9-real-api-NEW \
 --model deepseek-flash --provider custom --base-url "$C0_VERIFIED_BASE_URL" \
 --context-length 1048576 --credential-fd 3 --self-check
```

For browser execution, use C0's **existing** SSH forward and actual staged server.
The following is a syntax-checked invocation template, not an executed SSH action.
Replace `/ABS/...` with existing C0 paths and the endpoint with the exact URL C0
already verified. The reader placeholder denotes C0's existing credential-handle
supplier, not a new reader/service to deploy. If C0 already holds FD 3, retain that
FD instead of opening another one. The credential stays on VPS; only the fresh
UI token travels through SSH stdout into local browser FD 3.

```bash
#!/usr/bin/env bash
# C0-only invocation template. Replace non-secret /ABS paths and endpoint below.
# C0's EXISTING reader supplies the credential on VPS through a pipe, never argv.
# Requires the already-established SSH forward localhost:18265 -> VPS:18265.
set -euo pipefail
set +x
: "${VPS:?C0 SSH alias}" "${CHROME:?existing Chrome executable}" \
  "${C0_FIXED_UI_SHA:?published collected UI SHA}" \
  "${C0_FIXED_BACKEND_SHA:?published collected backend SHA}" \
  "${UI26_EVIDENCE_DIR:?new local evidence directory}"
remote_command='set -euo pipefail
set +x
cd /ABS/STAGE/lab
exec 3< <(/ABS/EXISTING_C0_CREDENTIAL_READER)
exec /ABS/PYTHON -s tools/run-ui26-model.py \
 --python /ABS/PYTHON --backend ../backend --native ../native-patched \
 --state-root /tmp/ui26-a9-real-browser-NEW \
 --model deepseek-flash --provider custom \
 --base-url https://REPLACE_WITH_C0_VERIFIED_OFFICIAL_ENDPOINT/v1 \
 --context-length 1048576 --credential-fd 3 --session-token-output-fd 4 \
 --port 18265 4>&1 1>&2'
# SSH stdout carries ONLY the fresh UI token line; ordinary server output is stderr.
# No token tee/file/env/URL/argv. Read one line even while SSH/server remain live.
CHROME_BIN="$CHROME" node tests/integration/ui26/native-browser-check.mjs \
 --external-base-url http://127.0.0.1:18265 --token-input-fd 3 \
 --remote-ui-input "$C0_FIXED_UI_SHA" \
 --remote-backend-input "$C0_FIXED_BACKEND_SHA" 3< <(ssh -T "$VPS" bash -lc "'$remote_command'")
# C0 then stops this isolated launcher via its existing process handle using SIGINT
# and closes the SSH token session. This template does not restart any service.

```

Run the browser command from the collected local checkout or a four-file harness
export. C0 records the actual model/endpoint/protocol and remote fixed IDs with
its VPS results, and stops only the isolated test process via its existing handle
after the browser completes. The browser performs no remote lifecycle control.

## Retained evidence and genuine remaining gates

The original a8 reports and 14 pinned native patch hashes are unchanged. The
single a8 read recorded a8b absent; a8b was subsequently published and is present
now. That historical a8 observation is not relabelled. a9 consumes its own explicit
manifest. Existing a8 ASR authority/U01 draft-insertion/source/workshop evidence
keeps its original fingerprints. No unrelated ASR/workshop matrix was repeated.

The imported Linux model-leaf API journey at a7, U07 Linux cross-UID, U22 unique
timer/Core/artifact and U11 three timing cases/brief correction remain C0-supplied
PASS at their original fixed heads; they are not reruns on a9 or real provider,
ASR, account or WeCom delivery evidence.

Pending: C0 shared-file commit/publication; independent focused review and four
final ACCEPTANCE groups on a fixed collected candidate; selected VPS real-model
conversation/browser; required hosted CI (still never started due billing, runner
switch approval pending); Bili numeric policy/source decision; required actual
account/channel/ASR provider effects. No production acceptance is claimed.
C0 STATE was read-only and its three milestones remain false.

Final parallel gate exit 1 is a coordination result: I0 RUNNING/OK, no READY_IDLE;
U14's C0 receipt remains RESULT_UNCOLLECTED and some GitHub observations are
unverified. This does not overwrite the explicit a9 input or any test result.
No new writer, native agent, recursive delegation, main/remote push, production,
service, runner or credential change occurred. STOP_REQUESTED was absent at each
execution boundary and at final verification. C0 owns the final receipt update.
