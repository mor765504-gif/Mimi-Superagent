# U12 attempt4 — frozen acceptance blueprint (before implementation)

Goal: prepare one explicit, externally acknowledged synthetic notification through
the actual Core NotificationService → isolated ReservedOutbox → actual
OutboxConsumer → existing WeCom adapter, then receipt projection, same-key replay,
and persisted read marker after closing/reopening the isolated Core Store.
No real send is authorized or executed in this worker attempt.

Inputs: U12 lab `438fedc0f84931cd812143aadb43311b500d2479`, backend
`30feeb7a471fc83171d628ca0198facc8cd2ff38`; direct producer I0 UI
`4ad8b04c944545f835eb7ce53178258bdbbc9eb2`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146` (includes PR369).
Historical task-card PR369-open language is superseded by this actual producer.

Ownership: only new tests/features/notifications/attempt4/** and U12-a4.md.
No product, shared/I0, backend-domain, STATE or prior evidence writes. C0 owns
authorization, staging, runtime/remote execution, any commit/upload and acceptance.
Worker owns this test entry, local fixture verification and handoff. No delegation.

Frozen port: HostPorts(identity_for, selector, sources, connections, send_grant,
adapter_provider, gateway_loop). sources is actual NotificationSources over a
host-seeded isolated native message or fixture-owned feed detail; its resolved
content must equal `UI26 隔离验收测试，请忽略。`. Browser submits only its stable
reference. connections is actual U07 ConnectionService.read_binding with current
receive grant, bound target and readiness. send_grant is a SEPARATE explicit host
input {label,to,binding_target}, matching exact authorized profile/recipient.
No receive-to-send inference. No credential flags, environment or files.

Build DAG: freeze ports → test-owned entry + offline adapter/source fixtures →
bounded local test → C0 handoff. Acceptance DAG: user authorizes exact
platform/profile/recipient/text + C0 binds actual U07 and authoritative source +
already connected adapter on its gateway loop → one drain → actual ACK/readback
→ identical-key replay with no second adapter call → read/reopen readback.

CLI: plan (default; no host import/state), inspect (read-only explicit isolated
root, no host import/send), send (requires --send, --authorized-platform,
--authorized-profile, --recipient, --host-factory and fresh --root). Root must be
new; durable attempt marker prevents restarting or rerunning an uncertain send.
No daemon, poll/retry loop, production spool, recipient discovery or default.
Pass through raw adapter ACK to existing checked()/successful_receipt(), never
create an ACK or receipt in the live path. Local fake ACKs are labelled fixture.

Runtime dependency: consumer must execute on the loop that owns the EXISTING
adapter socket/ACK dispatcher. Existing live_gateway() is process-local and
default-profile only; do not import gateway.run to start a standalone gateway.
If C0 has no existing in-process invocation port into that runtime, hand off this
exact missing port; no restart/reinstall/new bot connection to compensate.

Failure policy: one process_once only before ACK; UNKNOWN stays UNKNOWN with no
retry. On confirmed success only, repeat same submit/key and one empty drain to
observe no second send. Read/reopen operates only the new synthetic Core. Preserve
all spool/journal/receipts even on exceptions. Inspection never repairs or drains.
Rollback: C0 scoped revert of these new test/report files; retain isolated state,
spools, receipts and earlier evidence. No final RC/production claim.
