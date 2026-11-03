# Frontend source inventory / 前端源码清点

Reviewed 2026-11-04 in `work/repo`. This file is a review input for the coordinator, not product acceptance. No application, model, provider, device or production test was run; no repository file was edited. Source existence is recorded separately from host binding and live evidence.

## Counts and scope

- `frontend/docs/worklines/index.json`: 36 original user functions = U01–U25 (25) + `direct_reuse` (11). U26 `gu_injection` is an additional support line.
- The same index also names the later I0 extensions `enterprise_finance`, `enterprise_meetings`, `browser_runtime`, and server-only `enterprise_access`. Include these in the release ledger without silently changing the definition of the original 36.
- `frontend/web/shell/feature-registry.generated.js` has 28 browser entries: 25 U01–U25 + 3 I0 extensions. U26 and enterprise_access do not need browser mounts. A logical feature, workline, registered server adapter and browser mount are different counts.
- Task-card `implementation_status_at_preparation` and `existing_gap` are historical preparation fields. They still say NOT_IMPLEMENTED for capabilities whose adapters now exist; do not copy them as current implementation state.

## Recommended inventory shape

One canonical row per logical `feature_id`, with `owner_line`, `reuse_of`, `extension_of`, `story_ids`, `entry_action`, `view_and_slot`, `browser_module`, `server_routes`, `host_binding`, `authority`, `identity_selector`, `read_model`, `command_receipt`, `states`, `retry_cancel_semantics`, `motion_profile`, `locale_keys`, `keyboard_focus`, `narrow_dark_reduced_motion`, `existing_test_paths`, `tested_candidate`, `evidence_mode`, `live_observed_status`, `known_gap`, `release_scope`.

Use `code_present`, `host_configured`, `controlled_verified`, `provider_verified`, `device_verified`, `production_verified` as separate facts. For this read-only review, every `live_observed_status` is NOT_OBSERVED_THIS_REVIEW, even where source implements the boundary.

`A/<feature>` below means `/api/features/<feature>`. Routes list the key integration surface, not every parameter or method. Entry names come from the original action map / task cards and actual feature modules; shared navigation may remain I0-owned while effect handlers belong to the listed owner. Normal-mode effects must not fall through to fixture-only prototype helpers.

## Original 36 user functions

| Feature ID | Owner | Entry / view | Existing route / contract / authority | State or acceptance invariant to retain |
|---|---|---|---|---|
| `target_role` | U01 | `mention-menu`, `mention`, `oseat-go`; composer / seat detail | `A/target_role/targets`; session chat payload with seat/version; Hermes + trusted dispatcher | unavailable/denied target remains unsent; display name never authorizes a seat |
| `groups` | U02 | new-group, create/drop/member management; roster / detail | `A/groups/items` GET/POST/PATCH/DELETE; Core group → native session/member mapping | membership persists; removed member cannot receive later directed turn; history load failure remains retryable |
| `mimi_today_brief` | U03 | today/panel; aggregate right rail | `A/mimi_today_brief/today`; `BriefAdapter` Core/feed/goals/job sources | unknown source ≠ zero; actual dates/timezone/job timing, source-specific unavailable states |
| `mimi_tasks` | U04 | track / more-track; today tasks detail | `A/mimi_tasks/items`, `/commands/<operation>`; `TasksAdapter` + `ui26.task_core` | type-specific task/waiting/event/reminder command; applied/declined receipt + authoritative reread |
| `mimi_memory` | U05 | memory, add/delete; settings / detail | `A/mimi_memory/scopes`, `/snapshot`, `/remember`, `/forget`; trusted Core memory service | scope/revision-bound changes; denied vs unknown effect distinct; preserve input when receipt missing |
| `mimi_feed_source` | U06 | feed item/detail/share; feed panel | `A/mimi_feed_source/items[/<content_id>]`; bound content source | stable content ID; stale cache labeled; auth loss clears sensitive projection; sharing gets its own receipt |
| `connections` | U07 | settings/connect; settings source list | `A/connections/sources`, `/action`; connections_auth + Core service | configured, authenticated, healthy, fresh and full-ready facts remain separate |
| `preferences` | U08 | pref/font/theme/roster; settings | GET/PATCH `A/preferences`; Core saves only three habit fields; theme/font display state local | pending/conflict/failed save not shown as applied; habit consumer behavior requires separate evidence |
| `attachments` | U09 | pick-file/pick-img/unattach/quote; composer and message | `A/attachments/policy`, `/upload`, `/lookup`, `/cancel`, `/bind`, `/original`, `/history`; adopted Core MaterialRef | selected/uploading/registered/unknown/cancel-failed/bound distinct; lookup before retry after ambiguous effect |
| `asr` | U10 | mic/stop-rec; composer status | `A/asr/prepare`, `/submit`, `/resume`, GET `/jobs`; Core ASR service | microphone denial, registering, prepared, running, result, unknown recovery; result insertion bound to originating session |
| `approval` | U11 | decide/undo/stop; message approval UI | `A/approval/items[/<id>]`, `/decision`, `/undo`, `/stop`; injected Core approval | authorized/executing ≠ succeeded; compensation/correction does not erase original effect |
| `notifications` | U12 | share/send/read; message/feed + notification region | `A/notifications/items`, `/channels`, `/send`, `/items/<id>/read`; notification host/outbox | delivered only with adapter-validated remote receipt; sent/deduplicated alone not enough |
| `gu_renderer` | U13 | streamed message blocks, gu-tab/pick/tick | `A/gu_renderer/blocks`, PUT `/state`; U01 event feed + canonical catalog + Core block state | incremental/history identity; local controls survive unrelated render; malformed/incomplete block kept explicit |
| `gu_actions` | U14 | gu-btn, copy, source; GenUI/message | `A/gu_actions/turns`, `/status`, `/plain`; trusted action service | unknown turn is reconciled, not blindly resent; copy only copies; App sandbox and state revision preserved |
| `org_formal` | U15 | orgmode/orgview/oseat/oseat-go; graph/list/detail | `A/org_formal/registry`; trusted formal registry | active/paused/archived separate from runtime availability; version-bound seat opening |
| `org_actual` | U16 | actual graph / proposal / decision undo | `A/org_actual/snapshot`, `/decisions`; Core observation/decision binding | show actual observation coverage; inferred graph never grants access; conflict refresh preserves receipt |
| `workshop_hold_stop` | U17 | hold/wstop; worker/task detail | `A/workshop_hold_stop/snapshot`, `/events`, `/hold`, `/resume`, `/stop`, `/inspect`, `/release`; workshop_control | stop requested ≠ process exited; resource release separate from exit confirmation; old observations labeled |
| `workshop_redo` | U18 | wredo / task redo; task detail | `A/workshop_redo/redo`; trusted repo + control service | original attempt/exit/resource identity; new attempt receipt; unknown start continues same request |
| `workshop_accept` | U19 | task accept; acceptance detail | `A/workshop_accept/current`, `/dispatch`; trusted candidate/acceptance runner | candidate input SHA vs combined SHA distinct; failure/unknown cannot become accepted |
| `workshop_deliver` | U20 | task deliver; delivery detail | `A/workshop_deliver/binding`, `/preview`, `/execute`, `/reconcile`; trusted target/finalizer | preview, pending, denied/stale/unknown and actual delivered receipt distinct; reconciliation retains op_id |
| `workshop_flags` | U21 | flag evidence/redo/ok/undo; supervisor panel | `A/workshop_flags/incidents`, `/decisions`, `/corrections`, `/redo`; control host | decision/supersedes recorded; correction cannot undo an already executed effect; unresolved redo retained |
| `routines_guard` | U22 | routine/guard/undo; routines panel | `A/routines_guard/items`, `/get`, `/set_enabled`, `/set_guard`, `/undo_guard`, `/result`, `/mark_result_viewed`; Core + schedule provider | toggle waits for provider readback; terminal run counting and spend suppression distinct from run success |
| `mimi_goals` | U23 | new/save goal, step, push, delete/restore; goal detail | `A/mimi_goals/items`, `/goal`, `/summary`, `/command`; Core Goal/Step aggregate | version/request key, tombstones, real chat advance; advancing goal never infers completed step |
| `mimi_feed_state` | U24 | mark-read/rate; feed controls | `A/mimi_feed_state/get`, `/read`, `/rating`; Core per-user content state | mark-all uses captured content set; unknown read state stays unknown; conflict reread |
| `chat_feedback` | U25 | message m-rate up/down/cancel | `A/chat_feedback/ratings`, `/rating`, `/request`; Core native session/message identity | only verified completed assistant message; pending save/failed lookup shown; no claim of model training |
| `mimi_chat` | U01 reuse | main conversation, history/recover/new-session | `A/target_role/sessions`, `/sessions/<sid>/messages`, `/sessions/<sid>/runs/<rid>`, `/sessions/<sid>/chat/stream`; `web/shared/chat/{session,stream,send}.js` | idle/submitting/running/completed/failed/cancelled/unknown/rejected; Session SSE ≠ Runs protocol; unknown never automatically reposts |
| `mimi_side` | U02 reuse | new side / fork / rename / delete; side roster | `A/groups/sides`, `/items/<resource_id>`; `web/shared/chat/sides.js` | durable resource/session mapping; fork basis explicit; delete only owned side |
| `mimi_waiting` | U04 reuse | waiting groups / detail | `A/mimi_tasks/items`, `/commands/record_waiting`, `/commands/update_waiting`; `web/shared/tracking/waiting.js` | query group overdue/quiet/waiting/needs_more/received differs from domain waiting/needs_more/received/done/cancelled |
| `mimi_schedule` | U03 reuse | schedule / move / calendar; today panel | `A/mimi_today_brief/schedule`, `/schedule/<command>`, `/calendar[/reconcile]`; Core events/day plans | timed event ≠ date/minute plan; calendar conflict/readback preserved; host calendar target |
| `links_preview` | U09 reuse | paste/link reference preview, apply/dismiss | `A/attachments/links/create`, `/apply`, `/dismiss`; MaterialRef/link authority | preview and original identity; apply receipt vs dismissed/unknown; link UI does not bypass grants |
| `workshop_overview` | U17 reuse | workshop overview / current repo | `A/workshop_hold_stop/snapshot`, `/events`; monitor projection | unconfigured repo distinct from empty work; snapshot revision/freshness displayed |
| `workshop_tasks` | U18 reuse | task/package list, dependencies, timeline | `A/workshop_redo/tasks`; `web/shared/workshop/tasks.js` | native task/attempt IDs; actual phase/dependency states, no fixture stage success |
| `workshop_workers` | U17 reuse | workers/filter/worker detail | `A/workshop_hold_stop/snapshot`; `web/shared/workshop/workers.js` | observed worker/process identity, unavailable/old snapshot explicit |
| `workshop_collect` | U18 reuse | wcollect / task collect | `A/workshop_redo/collect`; `web/shared/workshop/collect.js` | collected result ≠ accepted artifact or delivered effect; stable request and attempt |
| `workshop_quota` | U22 reuse | capacity/usage panel | `A/routines_guard/usage`, `/quota`; bound monitor `/api/status` | configured source only; freshness/unknown capacity not zero or universal-provider proof |
| `workshop_artifacts` | U20 reuse | artifact/run/GitHub detail | `A/workshop_deliver/artifact`, `/artifacts`, `/runs`, `/github`, `/github/refresh`; `web/shared/workshop/artifacts.js` | output_ref resolves through authority; expected/observed GitHub state; artifact existence ≠ delivery |

### U26 and later extensions

| Feature ID | Owner | Entry / contract | Required scope distinction |
|---|---|---|---|
| `gu_injection` | U26 | server-only `A/gu_injection/sessions/<sid>/capabilities`; U13 catalog exporter and trusted chat prompt assembly | actual received capability/catalog version and one generate→interact→next-turn chain; prompt does not grant permission |
| `enterprise_finance` | I0 | `enterprise:configure`; finance materials/answers/review/export; `A/enterprise_finance/{materials,revision,revise,import/*,answer,export,download,viewer/*}` | document/revision/source-cell identity and recoverable effect; current export JSON is not promised Excel |
| `enterprise_meetings` | I0 | `enterprise:configure`; transcript/minutes/actions/audio; `A/enterprise_meetings/{load,save,minutes,confirm,receipt,receipt-by-key,audio/*}` | archived/file job completion not incremental live microphone transcript; confirm receipt creates one actual task |
| `browser_runtime` | I0 | browser takeover surface; `A/browser_runtime/{context,open,status,frame,takeover,release,renew,input,disconnect}` | ownership generation and same handle; one-shot PNG frame is not streaming preview; unknown/closed distinct |
| `enterprise_access` | I0 server-only | `A/enterprise_access/context`, `/watch/open`, `/watch/poll`, `/watch/close` | owner/grant/currentness authority and revocation for finance/meetings/browser; not a fourth visible business feature |

## Shared layout and motion inventory

Add reusable profiles instead of duplicating all animation rows 36 times:

| Profile | Actual source | Trigger and validation requirement |
|---|---|---|
| L1 Navigation | `frontend/index.html`; `web/styles/base.css:45–89,256–264,526` | three columns → right overlay → mobile roster drawer; menu focus/return, ESC/scrim, preserved current view |
| M1 Message arrival | `base.css:93,111,117` | rise on message insertion; do not replay full history animation on unrelated redraw |
| M2 Streaming | `base.css:114–116` | three-dot loop indicates actual current run only; unknown/disconnected cannot remain presented as progressing |
| M3 Recording | `base.css:138–148` | ripple/wave during recording; wave is a CSS animation, not measured speech amplitude; microphone denied/stopped state must stop it |
| M4 Panel/menu | `base.css:170–171,236` | panel slide and menu entry; preserve focus and scroll when data rerenders |
| M5 Progress | `base.css:190,334–336,381` | ring/segment/meter updates use domain-derived values, not time-based inferred completion |
| M6 Mascot/worker | `base.css:248–250,295–297` plus current shell additions | idle bob/orbit and any new expression must respect reduced motion, background visibility and actual event semantics |
| M7 Theme | `base.css:34,80`; U08 theme action | color transition without losing focus/draft; no dependency on remote font availability |

The source has a global `prefers-reduced-motion:reduce` CSS override. This review has not tested dynamic OS preference changes, all focus transitions or screen-reader behavior; mark those fields NOT_RUN until rendered checks exist.

## Remaining ledger dimensions / remaining actions

1. **Full inventory is not yet a filled release ledger.** Existing `docs/guide/INTEGRATION-PLAN.md` specifies columns but does not populate them. Use the rows above as source-level seeds and attach the exact browser/API test result and candidate to each row after execution.
2. **Baseline finding (addressed by the current implementation, browser verification tracked separately): First-run/unauthenticated overview:** `frontend/web/shell/main.js:19` awaits `/api/context` before mounting the application. An introductory surface must initialize independently and remain readable when that request fails. Keep business UI error/authorization truth intact.
3. **Function vs seat vs profile:** navigation labels such as library/research and role portraits do not define a trusted Hermes profile. Add distinct ledger fields for logical function, current selected role and server-bound profile; do not infer capabilities from `bot_id` or an icon.
4. **Locale:** numerous visible labels and date formatters remain hard-coded Chinese. U08 theme/font are local display preferences (`web/features/preferences/feature.js:19–20,96–100`), whereas `backend/core/assisthub_core/preferences.py:92` accepts only three habit fields. Shell-local locale is a deliberate separate display contract; adding it to existing Core PATCH without changing its producer is incompatible. Track per-feature translation coverage, including errors, aria labels, dates and dynamic status.
5. **Current states are richer than a generic lifecycle.** Preserve `approval` authorized/executing/succeeded-with-receipt, `notifications` delivered-with-remote-ACK, chat unknown/recover, waiting query groups vs domain status, delivery preview/reconcile, and ASR prepare/submit/resume. Mascot/overview summaries should consume these existing projections, not replace them.
6. **Department roles:** the current generated registry has finance/meetings/browser extensions, but no separate law/security feature adapters. Adding those portraits improves recognition; their service/entry capability still needs an explicit mapping and evidence.
7. **Single shared panel:** `contracts/common/integration-map.md:9–13` makes the shared Today aggregate an I0 composition concern. Each inventory row should identify owned slots and event hooks to catch features replacing another feature's `#p-body` or rerendering stateful content.
8. **Evidence statuses:** do not use existing workline task-card “NOT_IMPLEMENTED” as current fact, do not use test-file existence as PASS, and do not use mount count as feature coverage. Conversely, absent production evidence is not proof that the source feature is absent.

## Source anchors used

- `frontend/docs/worklines/index.json`; per-Uxx `task.json` for feature IDs, owner, direct reuse and original actions.
- `frontend/contracts/common/integration-map.md:7–13,17–45`; `action-map.json`; `frontend/docs/ownership.json` for I0/feature composition and write ownership.
- Actual `frontend/server/features/<id>/feature.py` registration and service lookups, rather than historical planned routes.
- `frontend/web/features/<id>/feature.js` for detailed state/status projection and hooks; `web/shared/chat/send.js:25–68` for unknown recovery without resend; `web/shared/tracking/waiting.js:2–4` for group/domain distinction.
- `frontend/web/shell/feature-registry.generated.js` for browser mount scope; `web/shell/main.js:19` for startup dependency.
- `frontend/web/styles/base.css` anchors listed in the motion table.
