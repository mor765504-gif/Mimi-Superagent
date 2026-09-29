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
  string. Source + invoice external_id takes precedence for dedupe; fallback uses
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

## Local reminder worker seam

`run_once(client.subscriptions, authorized_notifier)` leases the **existing Core jobs**
queue. Core rechecks reminder version, asset version, lease, due time and current
balance evidence before persisting a sending intent. Pass the notification event_key
to the notifier as its idempotency key. The notifier must return
`{status: sent|failed|unknown, message_id?: string}`; sent without a message id,
transport exceptions and malformed results are unknown. No default notifier is wired.

Persistence is outside the external send: no network call holds a SQLite transaction.
Old queued/leased versions cannot prepare after pause/cancel/reschedule. A send already
prepared and in flight cannot be revoked; its result is retained and cannot update a
newer reminder. A sending intent left by a crash becomes unknown on recovery and is
not automatically resent. Failed/unknown attempts are retained for review; explicit
policy update/resume can schedule another attempt after checking the prior outcome.
Sent is transport confirmation, not user-device receipt or actual renewal completion.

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
