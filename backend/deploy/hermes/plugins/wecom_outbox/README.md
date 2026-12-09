# wecom_outbox gateway plugin

Drains the v1 `new/` spool using the **existing default-profile WeCom adapter**.
It polls once per second on the gateway's own event loop. It never reads bot
credentials, creates a WeCom adapter, invokes the standalone sender, or opens a
second bot connection. Other profiles do not start the service.

## Getting the live adapter (frozen source references)

All references below are relative to the read-only production snapshot
`~/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017/`:

- `hermes_cli/plugins.py:399` exposes `PluginContext.profile_name`;
  `:409` provides unload callbacks; `:418` provides supervised `spawn_task`.
- `hermes_cli/plugins_loader.py:100` runs plugin import/register on a deadline
  worker thread. Therefore `register()` cannot assume a running asyncio loop.
- `gateway/run.py:3093` declares `_gateway_runner_ref`, assigned to the live
  runner at `:3511`. The plugin consults **only an already-loaded**
  `sys.modules['gateway.run']`, avoiding startup imports from standalone CLI use.
- `gateway/run_startup.py:805` captures the gateway loop as `runner._gateway_loop`.
  A short-lived bootstrap thread waits for it, then calls
  `loop.call_soon_threadsafe`; the callback uses `ctx.spawn_task` for the drain.
  Unload stops bootstrap and cancels the task on that same loop.
- `gateway/authz_mixin.py:202` exposes
  `runner._authorization_adapter(Platform.WECOM, 'default')`;
  `:210` defines profile-map selection. The plugin explicitly pins `default` and
  rejects a runner whose primary profile is not `default`. It does not use an
  ambient active profile or fall back to another profile's adapter.
- The bundled sender uses this same runner/resolver shape at
  `tools/send_message_senders.py:311`; the WeCom sender at
  `plugins/platforms/wecom/adapter.py:715` explains why reusing the active
  adapter matters. The plugin deliberately excludes its ephemeral fallback.

These underscored host APIs are snapshot-bound dependencies, not a fabricated
plugin hook. A Hermes upgrade must recheck them. There is no plugin startup hook
with a raw adapter handle in this snapshot; `gateway_platform_event` explicitly
excludes adapter handles (`hermes_cli/plugins.py:178`).

## Delivery and durable state

- Optional `after` gates delivery on a predecessor's `sent` acknowledgement.
  A deduplicated predecessor resolves through `duplicate_of` to an actual sent
  delivery; an uncertain original cannot unlock a successor. Pending entries
  return immediately without attempts or rate usage, allowing other queue items
  to progress. Pending after chains are walked to detect self references and
  cycles; cycle members fail with `status: failed`, `reason: predecessor_failed`,
  and one body-free reminder is queued for the whole cycle. A known queued
  predecessor keeps waiting regardless of age, including across long gateway
  outages. Failed/rejected/uncertain predecessors fail successors with the same
  reason. An absent predecessor expires after 24 hours from the successor's
  `created_at`. Lookups use the id journal or direct receipt paths, never a
  historical archive scan.
- Before publishing that failure receipt, the consumer atomically queues a
  short body-free markdown reminder to the successor's target. A deterministic
  UUID per failure-chain head or cycle and the existing permanent delivery
  journal prevent repeated reminders across descendants, restarts, dedupe expiry
  and retention. Failed children retain the chain-head identity for descendants.
  The reminder drains on a later tick through the ordinary rate limit, durable
  intent, retry, acknowledgement and crash-recovery paths. Failed or uncertain
  reminders retain those same delivery limitations; they are not blindly resent.
- Producers can mark an envelope with `sensitive: true`. The consumer sends the
  original body, then archives only `{"redacted": true, "length": N}` in
  `sent/` or `failed/`; no hash or other body-derived value is retained. Receipts
  and the durable send journal contain no body.
  This also applies when recovery moves a `sending` envelope to
  `delivery_unknown`. SRE approval codes must always be sent with
  `sensitive=True` through `adapters.notify`.
- `owner` resolves at drain time to `ASSISTHUB_WECOM_OWNER_USERID`;
  `chat:<chatid>` strips the `chat:` prefix. Missing owner configuration queues
  without spending attempts. The consumer logs one warning per instance naming
  `ASSISTHUB_WECOM_OWNER_USERID` (no body) and exposes
  `status()['blocked_reason'] == 'owner_unconfigured'` while blocked. The reason
  clears on the next drain after configuration is restored.
- No adapter, `is_connected == False`, missing socket, or closed socket queues
  without consuming attempts. `is_connected` alone is insufficient because the
  snapshot's base implementation only reflects `_running`
  (`gateway/platforms/base.py:2255`). No reconnect is initiated by this plugin.
- Markdown uses `_send_proactive_markdown` (`adapter.py:588`), bypassing cached
  passive req_ids. Cards call `_send_request('aibot_send_msg', ...)` with
  `msgtype: template_card`.
- Files/images reuse `_upload_media_bytes` and `_send_media_message` in
  `plugins/platforms/wecom/media.py:261` and `:282`. Both use the existing socket
  and the adapter's checked upload protocol. The declared kind is preserved:
  the generic `send_document` path auto-detects MIME and may convert a file into
  an image (`media.py:252`, `:293`), so it is intentionally not used here.
- Under the v1 CONTRACT, `dedupe_key` identifies a logical notification **for
  one envelope destination**: dedupe uses `(to, dedupe_key)` for 24 hours. The
  literal `to` (`owner` or `chat:<chatid>`) scopes the key, not the resolved userid.
  The same key for owner and different group destinations sends independently.
  Suppressed requests move to `sent/` with status `deduplicated` and
  `duplicate_of`; suppression does not extend the original window. Null keys
  disable logical dedupe; id protection still applies.
- Each destination has a sliding 60-second window of at most 25 outbox attempts.
  Failures and uncertain sends count conservatively. Native gateway replies are
  outside this plugin's counter; the 25 limit reserves 5 of the platform's 30
  slots for them, not a guarantee about total gateway traffic.
- An initial attempt plus **three retries** (4 attempts maximum) uses delays of
  5, 15, and 30 seconds. No sleep holds up other chats or items in a drain tick.
  Exhaustion moves the envelope to `failed/`. Invalid envelopes/media move there
  immediately with status `rejected`; WeCom errors/exceptions are retryable.
- `.consumer-state.json` stores per-chat attempt times and retry budgets.
  `.consumer-index.sqlite3` stores an indexed `(to, dedupe_key)` table with an
  expiry index and a permanent id journal. Expired keys are removed when loading
  active work; dedupe never scans `sent/` or scales with its file count. Old JSON
  dedupe entries are imported once (their absent target is scoped to `owner`).
  Corrupt state/index stops draining rather than resetting protection.
- Before adapter I/O, the rate/retry state is fsynced and an id-specific `sending`
  record commits with SQLite `synchronous=FULL`. Failure prevents sending. A
  nonblocking filesystem flock spans the entire tick, including suspended sends,
  and serializes independent instances/processes.
- After acknowledgement, an in-memory guard immediately records the receipt.
  The id journal and dedupe entry commit together before receipt publication and
  envelope movement. Receipt/index writes, `os.replace`, or state-save failures
  trigger three immediate local persistence attempts; exhaustion logs
  `receipt pending ... status=sent; send suppressed` and keeps the acknowledged
  id in memory. Later ticks repair it even when `new/` is empty.
  `status()['receipt_pending']` exposes this in-process repair count.
- After restart, direct journal/receipt lookup for each queued id repairs known
  completions without sending again. If only `sending` survived a process crash
  or cancellation (including an acknowledgement whose journal update failed),
  the outcome cannot be proved: archive as `failed/` with `delivery_unknown`,
  reserve that destination/key's dedupe window, and never auto-resend that id.
  Explicit adapter errors/exceptions retain the existing bounded retry policy;
  the journal is cleared only after that failure path, before a later retry.
- All consumer file reads (including media up to 20 MiB), JSON writes, SQLite
  operations, fsync, archive work, and lock operations run via `asyncio.to_thread`.
  Cancellation waits for current disk work before releasing the flock. Empty
  ticks skip state/index loading unless this instance has receipt repairs pending.
- Hourly maintenance removes receipts in `sent/` and `failed/` whose publication
  mtime is older than 30 days, together with the matching archived envelope.
  It runs off the event loop, including on idle spools, and does not read receipt
  bodies. Permanent indexed id tombstones remain so cleanup cannot enable replay.

Receipts include `v`, `id`, `status`, numeric Unix `at`, `attempts`, `chat_id`,
`to`, `dedupe_key`, `source`, and (for suppressed messages) `duplicate_of`.
Statuses are `sent`, `deduplicated`, `failed`, `rejected`, `delivery_unknown`.
They exclude raw errors, message bodies, and credentials. `sent` means adapter
acknowledgement, not observed client delivery. A permanent malformed input does
not block a valid message.

Remote acknowledgement and local persistence are not one transaction. The
pre-send marker trades possible delivery loss after a crash **before** adapter
I/O for protection against repeating an uncertain id. A network exception can
still be ambiguous under the adapter's retry contract; the remote protocol has
no idempotency key. These are local safeguards, not remote exactly-once delivery.
Do not delete the index/state or replay `delivery_unknown` items without reviewing
possible prior remote effects. Back up the spool and SQLite journal consistently;
rolling back code must preserve these records.

## Installation boundary

B7 must install this directory as a Hermes plugin, enable `wecom_outbox` only in
`default`, and make the repository's `adapters.notify` importable (for example,
by setting the gateway's `PYTHONPATH` to the deployed AssistHub root). Provision
the spool and `assisthub-notify` group as described in the
[producer README](../../../../adapters/notify/README.md), and preserve access to
media ancestor directories. Set `ASSISTHUB_WECOM_OUTBOX` if using a different
path and configure `ASSISTHUB_WECOM_OWNER_USERID`. No credentials belong in this
plugin. This package does not modify installation scripts or deploy services.

Ordinary delivery also requires the trusted host to supply the existing Core
database path as `ASSISTHUB_DB_PATH` (or the embedding host to pass
`notification_db_path`). The database and its existing `.notification-fence`
must be owned by the gateway's host user, with an owner-controlled parent; the
database must not be group/world writable and the fence must be owner-only.
The consumer pins both file identities and reads schema 38 in SQLite read-only
mode while holding that same fence through the ordinary send and its receipt.
It does not create or migrate the database or lock. This host setting must name
the actual Store associated with this spool. A missing, changed or unreadable
Store/fence leaves messages queued. A reserved ID additionally requires the
live Core host socket and current native delivery authority. Without either
trusted classification source, the consumer leaves the shared queue intact.
When a Core host socket is configured, each offline classification first checks
the Store and fence identities captured at Core startup through that socket; an
unavailable or mismatched Core blocks delivery rather than falling back offline.

## Offline verification

```sh
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/notify/tests -v
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/wecom_outbox/tests -v
```

Tests use a fake adapter, fake time, temporary local spool, real event loop and
worker registration. An optional test loads the unmodified read-only snapshot's
media mixin and exact proactive markdown methods with a fake transport: no SDK
connection or network is used. It skips when that snapshot is unavailable.
Production UID/group permissions, real WeCom responses, client rendering,
24-hour proactive eligibility and installation remain deployment acceptance.
