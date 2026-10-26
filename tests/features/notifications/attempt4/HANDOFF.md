# C0/I0 handoff — one authorized notification, no live execution yet

Entry: `ack_entry.py`. Frozen types: `Authorization(platform, profile, recipient)`
and `HostPorts(identity_for, selector, sources, reference, connections,
send_grant, adapter_provider, gateway_loop)`; invocation:
`run_once(new_root, authorization, ports)`. This is test-owned code, not a new
product route, gateway plugin, transport or daemon.

## Remaining authorization

C0 is awaiting the user's exact platform, profile and native recipient for
`UI26 隔离验收测试，请忽略。`. No reply grants no send. This entry supports the
existing WeCom consumer only. A different platform choice needs its original
owner's concrete port, not substitution of WeCom or an invented ACK.

Use exactly ONE designated fresh root for this authorized attempt. Repeating
with a new root/key after timeout, rejection or UNKNOWN is not authorized by
this handoff. Existing root means inspect only. Root must be outside every
production spool/Core/session directory; the parent must already exist.

## Exact existing-runtime port needed

`deploy/hermes/plugins/wecom_outbox/__init__.py:live_gateway()` only consults
`sys.modules['gateway.run']` and resolves the default-profile adapter. A separate
CLI has no such runner reference. Importing gateway.run, spawning an ephemeral
sender, reconnecting a bot, restarting the gateway or reinstalling a plugin is
outside this task. No remote invocation endpoint has been established by this
worker. This is a remaining runtime dependency, not a verified working command.

C0 needs an EXISTING trusted in-process host-thread invocation which can return:

1. Current `identity_for(selector)` and a trusted selector. Profile must match the
   user's authorization. Session rights must cover only the actual isolated
   native test reference as appropriate; CLI arguments do not create rights.
2. Actual `NotificationSources(host_hermes_get, host_feed)` plus stable
   `{session_id,message_id}` or `{content_id}`. Seed only the exact text in an
   isolated native session or a test-owned feedstore. Normal native Hermes
   reader path is `/api/sessions/<id>/messages?order=oldest&limit=500&offset=N`.
   The entry re-resolves this reference and refuses different/extra content.
   Browser notifications retain their existing reference-only API; no body,
   target or arbitrary session is passed through a browser bypass. Local tests
   explicitly use a JSON fixture-owned feedstore, not a live Hermes claim.
3. Actual U07 `ConnectionService` with its existing bound source and host grant.
   `read_binding(identity,'wecom',permission='receive')` rechecks bound target,
   enabled state, actual observation/readiness and permission. It performs no
   connect/disconnect/action or binding write. Missing readiness/permission
   remains unavailable; do not initialize or change real records for this test.
4. A SEPARATE host-approved `send_grant={label,to,binding_target}`. `to` must
   equal `chat:` plus the exact authorized native recipient, never ambient
   `owner`. Its binding target must match U07 and the adapter's existing bot ID
   under the authorized profile. Do not derive a grant from receive capability.
5. The already connected adapter returned by the runner's existing
   `_authorization_adapter(Platform.WECOM, authorized_profile)` and
   `runner._gateway_loop`. Resolve precisely the authorized profile; never
   default to another bot. Verify its snapshot/current runtime implementation
   agrees with the producer contracts before use. Its socket's normal receive
   dispatcher must remain active. Run entry from host/Core thread, not that loop.

Source evidence: I0 backend `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`,
`consumer.py:checked/_send/_process`, `ui26_read_model.py:ReceiptProjection`,
`adapters/ui26_connections.py:ConnectionService.read_binding/WecomSource`,
and `deploy/mimi_cli/ui26_host.py:compose` notification block. Composition already
uses `ReservedOutbox(..., source='ui26')` and starts no consumer. The entry uses
the identical notifier source and installed Core migration registration.

Read-only adapter snapshot:
`~/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017/`:
`plugins/platforms/wecom/adapter.py:322-379,588-589` shows the proactive call
awaiting `_send_request` → `_request` → pending-response future fulfilled by
the websocket receive dispatcher. `gateway/authz_mixin.py:202-232` is the exact
profile resolver. These are local source contracts, NOT verification of VPS
installed bytes or runtime availability. C0 must establish that runtime port.

The minimal missing port is **invoke this test-owned callable on an existing
host thread with the existing adapter/loop and existing U07/source readers**.
If the installed runtime offers no such invocation, report this exact gap to
C0/I0. Do not invent a callable HTTP/socket endpoint or fake ACK to bridge it.

## Command modes

From U12 worktree, no-send plan (executed locally, exit 0):

```sh
python3 -B tests/features/notifications/attempt4/ack_entry.py
```

Local bounded offline verification (executed, 4 tests, exit 0):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=../I0/.local/backend:../I0/.local/backend/core:tests/features/notifications/attempt4 python3 -B -m unittest discover -s tests/features/notifications/attempt4 -p 'test_ack_entry.py' -v
```

Inspection (executed against retained fixture state; no factory import/send or
Store migration; exact tested roots/argv are in final-verification.json):

```sh
python3 -B tests/features/notifications/attempt4/ack_entry.py --inspect --root "$DESIGNATED_ISOLATED_ROOT"
```

Future authorized invocation TEMPLATE ONLY, not executed. C0 stages the fixed
I0 backend and test entry; its runtime supplies the existing reader/factory.
This command requires that existing runtime invocation port. A plain new CLI
process cannot conjure another process's adapter or event loop:

```sh
python3 -B tests/features/notifications/attempt4/ack_entry.py --send \
  --authorized-platform wecom --authorized-profile "$USER_AUTHORIZED_PROFILE" \
  --recipient "$USER_AUTHORIZED_NATIVE_RECIPIENT" \
  --root "$DESIGNATED_FRESH_ISOLATED_ROOT" \
  --host-factory "$C0_EXISTING_RUNTIME_MODULE_AND_FUNCTION"
```

`--host-factory` syntax is `module:function`, called with Authorization and
returning HostPorts. It must return EXISTING objects only, with no account,
credential, session, binding, connect or deployment mutation on import/call.
Alternatively that existing runtime port calls `run_once` directly with the
same explicit Authorization. C0 obtains/seeds the test source separately in
the isolated source store; this entry never inserts an authentic user message.
Do not pass key values via flags, environment, copied config, stdout or logs.
Secrets remain inside the VPS's existing runtime reader/factory. There is no
secret input argument and no standalone credential loader here.

## Result and stop handling

One initial `process_once()` tick only. The adapter guard durably records its
one attempted call and forwards the real response unchanged. Existing consumer
`checked()` requires integer errcode 0 and nonblank headers.req_id. Real receipt
and projection establish delivery; no test-written receipt/ACK in the live path.
Only confirmed ACK permits same-key submit, an empty second drain, mark-read and
Core close/reopen. Replayed IDs must match, new/ must stay empty, adapter calls
must remain one, and the same read_at must survive reopen with delivered=true.

Result/spool/consumer journals remain under the designated new root. No receipt
means queued/UNKNOWN stays unconfirmed. On timeout, the pending coroutine is
not cancelled/retried; inspect the same root after it settles. No retry loop,
new key/root, later drain, repair, or production spool is authorized. The
consumer's ordinary negative-ACK retry budget is left intact but never driven
by this entry after the initial tick. Same-key UNKNOWN suppression is verified
locally through the actual reopened Core/consumer.

Every major entry and actual adapter call checks STOP_REQUESTED. If it appears,
retain evidence and stop; no attempt to undo a possibly completed external
effect. Rollback is a scoped revert of these new test/report files, preserving
all Core/spool/receipt evidence. C0 owns commit/upload and all final milestones.
