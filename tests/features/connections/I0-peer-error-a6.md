# U07 attempt6 — C0 Linux rerun and I0 integration contract

Inputs supplied by C0: lab `94a5bc0820f7755f24b69a5869df8371726086c0`, backend
`9696186e806775b7ca03746ff00e36e13dcccbb6`, lab PR6. No Git verification.
Candidate file hashes are in `U07-a6-result.json`.

## Source delta / integration

The only existing product file changed is the owned backend
`deploy/hermes/ui26_connections_bridge.py` (local source copy under
`.local/backend/`). `product-a6.patch` reconstructs the exact candidate from
`a6-baseline/bridge.py`; that roundtrip was checked with `patch`, exit 0.
I0 applies this delta to the backend candidate, never to an installed service in
this task. No change to BridgeClient, RemoteWecomSource, composition, public
middleware, registrations, migration numbering, credentials or service identity.

The server still decides authorization using kernel credentials **before**
receiving request bytes. It then consumes one opaque request frame using the
existing reader limit and 5-second read timeout, before serializing peer denial
and closing. A denied peer never reaches JSON decoding, binding lookup, dispatch
or native operations. Timeout/overflow on the denied receive preserves the
authorization error. Authorized receive/parse/dispatch errors retain their codes.
The protocol remains one newline-terminated frame of at most 4096 bytes per
connection. Native dispatch timeout remains 33 seconds; client timeout remains
35 seconds. There is no retry or reset-to-denial translation in the client.

Expected bounded-frame refusal remains exactly
`{"error":{"code":"wecom_bridge_peer_denied","status":403}}`.
The original named error assertion is retained. Closed peers, transport failures
and traffic exceeding the single-frame bounds do not establish error delivery.
Do not reinterpret a future `wecom_bridge_unavailable` on the current legitimate
denied request as a permitted PASS: the C0 rerun must satisfy the original code.

I0's unchanged access/wiring contract:

- Hermes config in a physical Hermes-owned `0700` directory, regular `0600` file.
- Separate Hermes-owned shared IPC directory exactly `02710`, existing shared GID
  `assisthub-notify`; socket exactly `0660` with Hermes owner and that GID.
- Server `allowed_peer_uids=[CORE_UID]`; Core client
  `trusted_server_uids=[HERMES_UID]`, both with the existing shared numeric GID.
  No change to allowed UID scope or service/group/account assignments.
- I0 constructs fixed host socket/selector/profile/bot binding in BridgeClient and
  wraps it in RemoteWecomSource for the same trusted owner/profile entry in
  `compose(store, sources=..., grants=...)`. Existing shared authentication,
  session checks, current grants, migration/operation registration and native
  lifecycle startup/shutdown mounting remain I0-owned. U01 owns sends/SSE.
- Native helper installation into a stopped, explicitly isolated candidate uses
  the existing a3/a4 patch anchors. A differing pre-existing helper requires I0
  provenance checking and scoped replacement there; no production install or
  service restart is authorized here.

## Bounded Linux command (C0 only)

Use a fresh isolated copy containing the exact hashed product source and a6
scripts. First run the local focused closure tests with its existing Python 3.11+:

```sh
cd /ABS/U07
PYTHONDONTWRITEBYTECODE=1 /ABS/PYTHON_3_11_OR_NEWER -m unittest discover \
  -s tests/features/connections -p test_peer_error_a6.py -v
```

Then run the existing-runtime-identity proof; fill placeholders from C0's already
verified non-secret metadata. Both units are explicit canonical service IDs:

```sh
sudo env HERMES_USER=EXISTING_HERMES_SERVICE_USER \
  CORE_USER=EXISTING_CORE_SERVICE_USER \
  HERMES_UNIT=EXISTING_HERMES_UNIT.service \
  CORE_UNIT=EXISTING_CORE_UNIT.service \
  HERMES_GROUP=EXPECTED_HERMES_PRIMARY_GROUP \
  CORE_GROUP=EXPECTED_CORE_PRIMARY_GROUP \
  STOP_FILE=/ABS/C0_HOME/.control-plane/failover/STOP_REQUESTED \
  PYTHON=/ABS/PYTHON_3_11_OR_NEWER \
  bash /ABS/U07/tests/features/connections/stage_cross_uid_linux_a6.sh
```

The a5 scripts remain byte-for-byte intact. The a6 variant retains the same
runtime group derivation, read-only exact unit/PID/proc/starttime checks,
checkpoint rechecks, pre-exec credential drop and original error assertions.
Only new `/tmp/u07-a6.XXXXXX` paths are staged. The bridge runs as existing Hermes
UID; allowed client as existing Core UID; root coordinates only. No SSH needed.

Require exit 0 and fresh `evidence/receipt.json`, `server.log`, `allowed.log`,
`denied.log`. The receipt retains commands/exits, input hashes, genuine
SO_PEERCRED, observed child identities and identity checkpoints. Allowed Core
observes, connects and disconnects; same-group Hermes client receives the named
403 for 16 calls, and the original forged UID payload remains denied. Server
effect snapshots must begin empty and end with exactly `['connect','disconnect']`,
counts 1/1. Extra denied/forged effects or missing legitimate effects reject PASS.
Shutdown must unlink only this new endpoint. This protocol proof's native adapter
is a fixture; its counters do not establish real provider/native lifecycle.

Keep runtime identity/log data private. Preserve the original a5 Linux failure
details/full-run logs and prior harness evidence; do not rewrite their status.

## Remaining gates / rollback

Focused independent gpt-6-luna high review and actual Linux cross-UID execution
are NOT_RUN here; C0 schedules/runs them. I0 then verifies the final composed real
candidate with current grants and native readback. Do not rerun the historical
42-test suite solely to inflate this bounded repair's evidence. No STATE edits or
self-final acceptance.

Rollback only the owned bridge delta using `a6-baseline/bridge.py` or the inverse
of `product-a6.patch`; optionally remove only a6 additions. Preserve all original
reports/logs and all data. Stop only this run's isolated children before scoped
stage cleanup. No account, service, credential, ACL or database change is needed.
