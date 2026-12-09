# C0 bounded role/group entry

Use C0's existing selected VPS/model-only runtime, pinned native copy and
credential handle. The worker has made no provider request or SSH connection.
Collect the scoped files first; use the resulting UI commit as
`C0_COLLECTED_UI_SHA`. Backend stays
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`; native stays
`c07501ec411b5364e5b12b7258c25a6a4c758545` with the existing approved patches.
Do not stage private state, raw logs, browser profiles or databases.

The variables below name C0's existing non-secret paths/model configuration.
FD **3** is an already inherited credential input. FD **4** is a distinct
already inherited writable UI-token channel. Neither secret has an argv,
environment-variable or file input fallback. Each state directory must be new,
empty and under `/tmp`. C0 retains the existing external SSH/forwarding setup.

```bash
"$C0_EXISTING_PYTHON" -s tools/run-ui26-model.py \
  --python "$C0_EXISTING_PYTHON" \
  --backend "$C0_EXISTING_BACKEND" --native "$C0_EXISTING_NATIVE" \
  --state-root "$C0_FRESH_API_STATE" \
  --model "$C0_EXISTING_MODEL" --provider "$C0_EXISTING_PROVIDER" \
  --base-url "$C0_EXISTING_MODEL_BASE_URL" \
  --context-length "$C0_EXISTING_CONTEXT_LENGTH" \
  --credential-fd 3 --session-token-output-fd 4 \
  --isolated-test-roles --self-check --role-group-check
```

This is four model turns: ordinary owned session, targeted role on that native
session, valid group target, ordinary forked side chat. The other checks are
native/Core/P1 reads, mutations or denials. The launcher writes
`model-report.json` under the fresh state directory and exits nonzero on a
failed assertion. It checks actual native saved IDs, model-lock confirmation,
P1 terminal receipt/history mapping, current permission, pre-admission rejects,
membership removal, native fork, rename/delete, exact-message App access
revocation and quiescent Core/SessionDB reopening. Unsupported model/target
does not fall back. All effective tools remain empty; output tokens/iterations
remain 4096/4. Real-model output is left intact; no particular prose or UI block
is required for this mapping check.

For the external browser, start another fresh isolated host with the **same**
existing configuration and handles:

```bash
"$C0_EXISTING_PYTHON" -s tools/run-ui26-model.py \
  --python "$C0_EXISTING_PYTHON" \
  --backend "$C0_EXISTING_BACKEND" --native "$C0_EXISTING_NATIVE" \
  --state-root "$C0_FRESH_BROWSER_STATE" \
  --model "$C0_EXISTING_MODEL" --provider "$C0_EXISTING_PROVIDER" \
  --base-url "$C0_EXISTING_MODEL_BASE_URL" \
  --context-length "$C0_EXISTING_CONTEXT_LENGTH" \
  --credential-fd 3 --session-token-output-fd 4 \
  --isolated-test-roles
```

Use the existing C0 supervisor to pass that host's output FD 4 to the browser's
inherited input FD 3. The driver consumes one newline-terminated token, even
when the pipe remains open. It launches Chrome only, starts no backend/model,
sets an HTTP-only session cookie for the exact origin and blocks requests to
other origins. The isolated role registry never alters real accounts/groups.

```bash
UI26_EVIDENCE_DIR="$C0_PRIVATE_ROLE_BROWSER_EVIDENCE" \
node tests/integration/ui26/role-group-browser.mjs \
  --external-base-url "$C0_EXISTING_FORWARDED_ORIGIN" \
  --token-input-fd 3 \
  --remote-ui-input "$C0_COLLECTED_UI_SHA" \
  --remote-backend-input 9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146 \
  --readiness-timeout-ms 120000
```

This adds two model turns using the actual U01 browser sender: a selected
role and a selected group member. It drives the existing U02 create/member/
rename/fork/delete actions, verifies authoritative native history IDs, and
reloads the browser to check surviving/revoked scope. It never edits auth
facts, substitutes response bodies or sends directly to Hermes. Remote source
IDs are C0 inputs, explicitly not independently verified by this local driver.
`CHROME_BIN` may identify the existing installed Chrome; no runner/model switch.

Worker-only reproduction, with a loopback model leaf and no external provider:

```bash
UI26_NATIVE_ROOT="$PWD/.local/i0-attempt8/native-final" \
UI26_ROLE_EVIDENCE_DIR="$PWD/.local/i0-attempt11/new-fd-run" \
/private/tmp/ui26-i0-a5-runtime/bin/python -s \
  tests/integration/ui26/role_group_handle_check.py
```

That wrapper requires a new evidence directory and checks the credential-FD
branch for both entries: four API and two browser model calls, empty tools,
4096/4 limits, open token-pipe handoff, and absence of credentials/UI token in
state, logs, evidence and the closed incognito profile. These are local leaf
observations; genuine VPS/provider evidence and Luna acceptance remain separate.

Rollback: omit `--isolated-test-roles` to retain the existing model-only host;
normally revert the scoped I0 changes if required. Keep all failed-run evidence.
No production configuration, real registry or account state was changed.
