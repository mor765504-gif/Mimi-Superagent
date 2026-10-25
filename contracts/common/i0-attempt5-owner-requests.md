# I0 attempt5: bounded original-owner requests

This is a static handoff for the fixed attempt5 inputs, not a second progress
ledger. C0's control/work/ui26/STATE.json remains authoritative. Repairs retain
their original workline/attempt identities. I0 has not edited feature modules,
U-owned shared modules, or owner tests. Another merge wave needs C0's explicit
updated fixed manifest; floating producer branches are not inputs.

## 1. Native event/history and draft producers — U01, with U13/U14/U26/U10

Observed FAIL: actual POST target_role/sessions/session-a/chat/stream completes,
but GET gu_renderer/blocks?session_id=session-a returns records=[]. Evidence:
`.local/i0-attempt5/owner-gates-final.log`; the failed Core/control state and native
protocol call capture are preserved under `.local/i0-attempt5/failed-states/`.

`server/features/target_role/feature.py:SessionProxy.__iter__` already parses
native event name/payload but has no host observation callback. U01 must publish
those already parsed trusted events to the supplied U13 CoreBlockRepository
(or the registered owner-only gu_renderer observe operation), including terminal,
interruption and failure, before the browser relies on durable controls. Native
history rehydration must retain authoritative message/run identities; do not infer
history IDs by text or browser indexes. Cover normal completion and U14's ordinary
next turn as well. I0 will not add another SSE parser, sender or catalog.

Already wired: U26 trusted preparation is called by U01; U14 NativeSessionSender
uses U01's actual authenticated_request export. The shared before-render hook
preserves U01's mounted thread. Browser rendering succeeds, but it does not close
Core persistence, control PUT, Button.turn or refresh restoration acceptance.

U10 also needs the actual U01 chat:draft-capture / chat:draft-insert actions with
durable draft identity/revision/dedup, as specified in its INTEGRATION.md. They
are absent from the fixed U01 action export. Normal native session creation also
needs its promised host grant_session authority binding; I0 does not invent a
lab session database. U02 group/side grants are now derived from its real active
Core mappings on every trusted identity resolution and revoke after deletion.

Keep the separately pending U13 invalid-action pre-render repair with U13; this
integration does not reimplement its validator or claim that defect closed.

## 2. Sole workshop boundary routing — U17, with U18/U19/U20/U21

Observed FAIL: GET /api/features/workshop_redo/tasks returns HTTP400
UNKNOWN_CONTROL_OPERATION. The real register(app) route is mounted; the original
`server/shared/workshop_control.py:WorkshopControl.call` rejects the operation.
This is a different result from the first diagnostic's wrong /snapshot URL,
which is preserved in owner-gates.log but superseded as the reproduction path.

U17 must compose the already supplied companion ports in its sole HostBinding /
WorkshopControl boundary: U18 workshop_redo.tasks/.redo/.collect, U19
workshop_accept.current/.dispatch, U20's named delivery operations, and U21's
read_ui_incidents/read_ui_decisions/record_ui_decision/correct_ui_decision/
resume_ui_redo. Use the exact requested routing patches and companion signatures
in those worklines. Do not copy their state machines or add a second controller.
The root must then bind the actual WorkshopRedo, WorkshopAcceptance,
DeliveryService and WorkshopFlagsClient instances using the same P5 authority,
repository, Supervisor and evidence context. Concrete runner/evidence/action
configuration must come from the trusted host, never browser payloads.

Already wired/tested: engineering/parallel_control/ui26_host.py composes U21's
threaded handler with U17's hold handler on one WorkshopStore and Authority.
Native hold and flag IPC work on that composition. Actual harmless-process
stop/exit/release/resume and real isolated Git atomic CAS/readback tests passed
as scoped lower-level evidence. They do not prove the currently missing browser
routes. U17/U21 tables remain solely in the P5 store, not the Core migration list.

Keep U18 changed-approach UI, U20 CAS recovery and U21 unresolved-redo correction
repairs with their original owners. Their existing acceptance states are not
changed by these successful lower-level checks.

## 3. Source permission and scheduler callers — U03/U06/U08/U22, with U07

Already wired/tested: the shared ScopedFeed injects U07 read_binding for Bilibili
before U06's actual reader/cache runs; connect allows reading, disconnect stops
reading and removes cached content. Feed state and Today consume the same exact
content IDs. Unknown/unavailable empty sources are not reported as a known zero
by the shared Feed summary. This uses a declared external artifact boundary and
does not establish the pending real Bili producer artifact compatibility.

U03 must adopt current U07 binding permissions/session in its domain-specific
Gmail/calendar/native projection consumers and finish unavailable/retired-source
projection. Its approved scoped checker patch was applied mechanically, and the
candidate prompt/checker tests pass. No PR374 deployment/history docs were merged.

U06 retains actual Bili artifact and unknown-read marker repair. U08/U22 must bind
the real producer call sites for run_automatic/rated_video/ProactiveConsumer,
using native bvid/aid/uploader identity, a real numeric score/threshold, stable
rating/proposal IDs and U07 current browse/collect/follow authorization. U24
up/down is not a numeric source score. Do not replace the task-pinned legacy
producer branch with U08's separate consumer entrypoints.

U22 must wire verified native terminal events to RoutineConsumer.terminal and
its existing host tick to RoutineConsumer.tick; supply the actual result reader,
dedicated source unit, usage attempt identities and complete history only when
observed. A real HermesJobs binding is exercised against a protocol boundary for
pause/readback; it is not evidence of a deployed timer. The pending exact+20
boundary repair stays U22's own attempt.

## 3a. Notification decoration inside generated controls — U12

Visual review of `.local/i0-attempt5/browser-sanitized/ipad-chat.png` shows the
notification-compose button nested inside U14's Continue button. The source is
`web/features/notifications/feature.js:paint`, whose thread-wide selector matches
every `[data-mid], [data-message-id]`, including U13/U14 internal controls. Its
renderRegion then appends notification controls to those elements. This changes
the generated action target and produces nested buttons. Restrict decoration to
the authoritative outer U01 message nodes and preserve U13/U14 descendants; do
not remove notifications or modify their renderer/catalog to compensate. The
actual browser check now asserts this required composition behavior and remains
red until the original owner repairs it. Prior DOM-presence passes are not visual
acceptance of these controls.

## 4. Native host context and approvals — U09/U10/U11/U07, C0 runtime facts

U09 real material adoption, lookup, original readback and request dedup work on
Core. The same path carries a 25 MiB original (>32 MiB JSON envelope) without
shrinking its 100 MiB policy. The in-process composition uses the one existing
Core writer. The separate owner IPC protocol retains its native 8 MiB frame cap;
no separate-process 100 MiB upload proxy is advertised by this candidate.

U09's native message reader is explicitly bound in the isolated host. Captured
link-session repair remains U09's own attempt. ShareIntakeMaterials needs the
real existing ShareIntake/LinkHost and exact principal/profile/session channel
bindings from C0; no replacement link service or external sender is supplied.

U10's service constructor and native executor exist. The root accepts its actual
NativeASRExecutor and the documented shared registry-factory injection seam, but
an authorized native processing context/provider/recovery store is not supplied
by these fixed inputs. The test host leaves ASR unavailable rather than inventing
a transcript or processing authority. Resolve the pre-attempt recovery repair in
U10 and supply the same U09/MM recovery guard; never bootstrap a populated root.

U11's Core approval authority is constructed, with no synthetic native pending
actions. Its promised enrollment/continuation caller requires
`gateway/platforms/api_server_runs.py`, absent from the fixed backend source.
Importing create_core_approval_service does not insert authority.execute into
that native continuation. Supply the actual native source and have U11 wire the
one executor/cancellation/compensation gate, then verify the real action/stop/undo
path. No fixture callback is counted as native closure.

U07's actual five-provider account/runtime objects, host-session verifier and
WeCom native adapter/runtime-loop bridge remain trusted host inputs. The existing
API snapshot has no cross-process WeCom runtime bridge. I0 composes the provided
concrete source adapters and denies missing permissions; it does not fabricate
that missing native endpoint or stop any shared gateway/timer.

## C0 gates

Original-owner repairs, precise VPS runtime/source/configuration facts, real
model generation/control/next-turn and real channel delivery/readback remain.
Independent gpt-6-luna high acceptance has not run for attempt5. Required GitHub
checks remain NOT_STARTED under the supplied billing/github-hosted constraint;
no workflow/runner/billing/protection setting was changed. No RC or production
acceptance, remote push, deployment, production restart or real external send is
claimed. C0 owns scoped commits, publication, the updated fixed input wave and
final acceptance.
