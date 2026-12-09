# Subscriptions (P8 local foundation)

Core owns schema v9 assets, immutable asset versions, observations, request receipts,
reminder policies and notification receipts. There is no second database, cron,
payment/renewal purchase tool, provider implementation, model call or credential reader.

## Interfaces

Run the four-tool facade with `PYTHONPATH=core:. python3 -m adapters.subscriptions.mcp_server`.
It uses the existing `ASSISTHUB_CORE_SOCKET` transport (owner/service group, mode 0660).
The same four tools are included in Core's MCP registry. No caller-supplied owner
field grants authority. A read-only ToolContext cannot run commands.

- `get_subscriptions`: service/status/text filter; latest observations per kind,
  original currency/value, upcoming renewals and unknown/stale fields (7-day limit).
  Ties at the same observed time use database insertion order. An unavailable latest
  balance hides the old balance; usage/quota never become balance.
- `record_subscription`: requires source_ref and request_key. Creation also needs
  service_name; update needs asset_id + expected_version. Null means unknown.
  Cancellation preserves invoice history and separates cancelled_at from access_until.
- `record_subscription_observation`: requires asset_id, kind, observed_at,
  source_ref, raw_locator and request_key. Monetary original_value is a decimal
  string. Public sources are manual/document candidates only; verification may be
  unverified/unknown/unavailable. Claims of official API/usage-ledger provenance or
  verified/user-confirmed state are rejected before replay, including old receipts.
  Source + invoice external_id takes precedence for dedupe; fallback uses
  service/account/period/amount/currency/content hash. Reusing a request key for a
  different payload or changing invoice facts yields a conflict, not another cost.
  Observations never silently replace asset facts; actual renewal changes use the
  versioned asset command and reproject its explicit renewal date.
- `manage_subscription_reminder`: create/update/pause/resume/cancel/list. Changes
  need request_key; existing reminders also require expected_version. A renewal
  policy requires explicit lead_days and a known asset renewal_at. A balance policy
  requires a fresh verified official API reading and same-currency threshold_value.
  Above-threshold policies remain blocked and re-evaluate on new balance evidence.
  Stale/unavailable balance is never zero. Paused/cancelled policies stay disabled.
  List includes last_delivery separately from last_notification.

## Main Hermes profile reachability

The four subscription tools are part of Core MCP. Main-profile registry/config
reachability evidence and the conditional server-local tool filter patch are maintained
in [the default profile deployment notes](../../deploy/hermes/default/README.md).

## Local reminder worker seam

`run_once(client.subscriptions, authorized_notifier)` leases the **existing Core jobs**
queue. Core rechecks reminder version, asset version, lease, due time and current
balance evidence before persisting a sending intent. Pass the notification event_key
to the notifier as its idempotency key. The notifier must return
`{status: sent|failed|unknown, message_id?: string}`; sent without a message id,
transport exceptions and malformed results are unknown. No default notifier is wired.

## Secretary tick projection

`project_due_reminders(core_port)` invokes at most one `run_once` iteration through
`core_port.subscriptions`. Its notifier uses `core_port.tool('record_task', ...)` to
persist a Core task, with `request_key=event_key`, `origin='subscription_reminder'`,
and `due=reminder.due_at` (the reminder time, not the future renewal date). It then
confirms `update_task(kind='FIXED', expected_version=...)` on its own open task before
finishing the receipt. FIXED reminders stay visible in `get_tasks` and `get_brief`
without becoming assumed 60-minute planner work or producing overloads. Replayed
request keys use the existing task; a different origin is never modified or accepted.
These are trusted internal Core socket calls; the public MCP `record_task` schema
need not expose `origin` for this entry to work.

Core's existing `subscription_notifications` stores `status='sent'` and
`message_id='core-task:<task_id>'` for a confirmed internal projection. This follows
its nonempty durable-ID contract; **it is not an external send or phone-delivery
receipt**. The tick entry returns `status='projected'` to make that distinction.
The task's renewal/balance facts are rendered into notes; subscription facts stay
unchanged. The existing brief/tasks read path consumes the task. No Lark client,
private-chat binding, credentials, model, new cron or database is required, and this
entry does not itself push notifications to Lark or Google Calendar.

Secretary tick wiring after BD's separately owned change is merged (inside `run_tick`,
before planning, and included in the returned summary without short-circuiting):

```python
from adapters.subscriptions.reminder import project_due_reminders
subscription_result = project_due_reminders(core)
# Add to the existing returned summary: "subscriptions": subscription_result
```

Core's clock owns due checks; no caller-supplied clock is sent over IPC. A missing task
port returns `unavailable` without leasing jobs. Worker/Core exceptions return bounded
`error` results with only the exception class. Lost/unavailable/malformed task or
update receipts finish as `unknown`, never as confirmed projection. The caller should
continue its other steps on these results. The generic `run_once(call, notify)` seam
remains available for separately authorized external notifiers; no default external
notifier is wired.

Limits and recovery:

- One due job per tick includes fenced/skipped jobs. With the existing 30-minute timer,
  simultaneous jobs queue up: the Nth job can wait roughly another `(N-1)*30` minutes,
  in addition to initial timer alignment (and skipped jobs/service downtime).
- `record_task`, `update_task` and receipt finish are separate Core transactions. A
  crash, response loss or update failure between them can leave a MOVABLE task despite
  an `unknown` receipt. A concurrent planner can also observe the brief intermediate
  MOVABLE state. Successful projection confirms FIXED before subsequent tick planning;
  on an unknown result, continuing the tick may still plan a leftover MOVABLE task.
  Before resuming a policy, inspect the event-key task/receipt, and use existing
  `update_task` with its current version to set an owned open reminder to FIXED;
  resolve uncertain outcomes before scheduling another attempt. Do not silently retry
  unknowns, delete tasks or rewrite historical receipts. Atomic creation with kind
  would require a separate Core interface change outside this package.
- Pause/cancel/version changes before prepare fence queued jobs. Once prepared, a task
  projection already in progress may complete; later policy changes do not retract
  an existing task. Close an obsolete reminder through the existing task commands.
- This package does not edit secretary tick or prove scheduled production execution
  or phone delivery. Deploy and connect the caller separately.

Tests (from repository root, local temporary SQLite fixtures only):

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/subscriptions/tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest adapters.tests.test_secretary_tick -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest core.tests.test_subscriptions core.tests.test_subscription_reminders core.tests.test_subscription_interfaces core.tests.test_subscription_trust core.tests.test_subscription_host core.tests.test_jobs core.tests.test_tasks core.tests.test_scheduling core.tests.test_registry core.tests.test_tool_brief core.tests.test_mcp_server core.tests.test_core_protocol -v
```

Persistence is outside the external send: no network call holds a SQLite transaction.
Old queued/leased versions cannot prepare after pause/cancel/reschedule. A send already
prepared and in flight cannot be revoked; its result is retained and cannot update a
newer reminder. A sending intent left by a crash becomes unknown on recovery and is
not automatically resent. Failed/unknown attempts are retained for review; explicit
policy update/resume can schedule another attempt after checking the prior outcome.
For an external notifier, sent is transport confirmation, not user-device receipt or
actual renewal completion; the internal task projection uses the distinct meaning above.

## P8.3 extraction seam

`extract(material, extractor, now, parser=None)` tries the deterministic parser first.
Material and field-output contracts are documented in
`core/assisthub_core/subscriptions/extraction.py`. Fields must be supported and cite a
locator present in the supplied source; unsupported/unsourced fields remain null.
Extractors cannot change the source kind, timestamps or mutate the original material.
Results are **unverified candidates**, with per-field evidence and a stale flag;
they cannot certify provider balances or overwrite assets. Inject the future P2
implementation; there is intentionally no `adapters/intelligence` import. The
`provider_balance` helper only validates a response already obtained by its caller.

## Rollback

Disable the subscription tool facade/registry exposure and stop its caller/worker;
preserve v9 tables, observations, history and delivery receipts. Do not decrement
schema_meta, drop tables, or restore an old database over new facts. A v8 Core rejects
a v9 database, so code rollback must retain v9 support (or use a forward compatibility
patch). No production deployment or live acceptance is included in this package.

## Host provider evidence (FIX-Q; transport registration pending)

`assisthub_core.subscriptions.host.ObservationService(store).record_provider_balance(args,
privileged=True)` is a separate host-only seam, **not** a Store command, MCP tool or
ReminderService operation. It defaults to refusal. A future host socket handler must
pass its own authenticated privileged flag, never a flag supplied in model arguments.
Arguments: asset_id, source_ref, raw_locator, observed_at (ISO timestamp), request_key,
response (`status: ok|unknown|unavailable|failed`; successful responses also require
`kind: balance`, `value` as decimal string, and `currency`). The host must bind the
asset/source/locator/time to its actual authorized provider response outside the model.
No provider fetcher or socket registration is included here.

Core derives verification/value from the response, binds its digest in content_hash,
and namespaces host identities and receipts separately from public candidates. A
candidate cannot poison the host dedupe key. Unknown/unavailable/failed reads retain
null values and cannot arm a reminder. Legacy rows without host provenance cannot
arm balance reminders; re-read the provider through the host seam before enabling one.
No schema change, data deletion or historical receipt rewriting is required.
