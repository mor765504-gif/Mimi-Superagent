# WeCom outbox notifier

`Notifier` is a runtime-checkable Python protocol. `WecomOutboxNotifier` implements
it using only the local filesystem and Python standard library. It never loads
bot credentials, constructs an adapter, or opens a network connection.

```python
from adapters.notify import Notifier, WecomOutboxNotifier

notify: Notifier = WecomOutboxNotifier(source="flight_compare")
message_id = notify.send_markdown("Price changed", dedupe_key="flight:example:change-1")
notify.send_card({"card_type": "text_notice"}, after=message_id)
notify.send_file("/absolute/path/report.pdf", filename="report.pdf")
notify.send_image("/absolute/path/chart.png")
```

All four methods return a UUID string after local enqueue. This is **not** a
remote delivery acknowledgement. `send_card` accepts the template-card object,
not a wrapper; the resulting wire kind is `template_card`. Every method accepts
keyword-only `to` (default `owner`), `dedupe_key`, `after` (default `None`) and
`sensitive` (default `False`). The file and
image methods accept an optional filename as their second argument. The service
name is set once with the constructor's `source` keyword (default `assisthub`).

`after` is the UUID of an earlier envelope. The gateway waits for that message's
`sent` acknowledgement before sending this one; producers never poll receipts.
Waiting entries spend no attempts/rate allowance and do not block other entries.
A failed, rejected or uncertain predecessor fails this entry with reason
`predecessor_failed`. Cycles and self references in pending `after` chains also
fail this way, with one short body-free reminder per cycle. Pending predecessors
continue waiting regardless of age, so a prolonged gateway outage does not
discard queued work. A predecessor that is still absent expires 24 hours after
this envelope's `created_at`. A deduplicated predecessor only unlocks a successor
if its original delivery is known `sent`.

Set `sensitive=True` for messages containing approval codes or other secrets.
After delivery/failure, the consumer replaces the body in `sent/` or `failed/`
envelopes with `{"redacted": true, "length": N}`. The length counts characters
in the body's text values; no hash or other body-derived value is retained.
Receipts never contain the body. SRE approval codes must always be enqueued with
`sensitive=True`.

The CONTRACT's 24-hour logical dedupe is scoped by `(to, dedupe_key)`: reuse a
key for separate destinations without suppressing one another. `owner` uses its
literal envelope target for this purpose, even though the gateway resolves it
later. The same destination/key suppresses duplicate ids without extending the
first successful send's window; a null key disables logical dedupe.

The constructor accepts `spool_dir`, otherwise resolves
`ASSISTHUB_WECOM_OUTBOX`, otherwise `/var/spool/assisthub/wecom-outbox`.
It creates missing `tmp/`, `new/`, `sent/`, and `failed/` directories, requesting
0770 mode subject to umask. Production provisioning must create them with group
`assisthub-notify` and actual mode 0770; it must grant gateway and producer users
access. Published JSON files use the spool root's group and mode 0660. Producers
must be permitted to assign that group. Existing directory permissions are not
changed by this library.

The v1 envelope follows the frozen lane CONTRACT: `v`, `id`, timezone-aware
`created_at`, `kind`, `to`, `dedupe_key`, `body`, `source`, and optional `after`
and `sensitive`. Writers validate
before publication, write and fsync `tmp/<id>.json`, then atomically rename it to
`new/<id>.json` and fsync the destination directory. A failed write never exposes
partial JSON in `new/`; an exclusive-create collision preserves the existing tmp
file. A rename that succeeded before a later directory-fsync error may already
have published: callers should retry with the same logical `dedupe_key`.

Validation rejects unknown kinds, malformed destinations, markdown over 4000
Unicode characters, a non-object/empty template card, file sizes over 20 MiB and
image sizes over 10 MiB. Media paths must be absolute, point to non-empty regular
files, have group-read permission, and be readable by the caller. Filenames must
be basenames. Envelopes have an additional defensive 1 MiB JSON limit. Errors
raise `ValueError` or `OSError` without publishing a message.

The library checks group-read bits and actual caller access; the deployment must
also ensure the files and their ancestor directories are accessible to the real
`assisthub-notify` group. Local checks do not prove another UID's filesystem
access. Media bytes are not copied into the spool: producers must preserve a
stable file until a terminal receipt is available. The consumer revalidates
media immediately before sending.

Read `sent/<id>.receipt.json` or `failed/<id>.receipt.json` for terminal status;
see the [consumer README](../../deploy/hermes/plugins/wecom_outbox/README.md).
The consumer retains terminal envelopes/receipts for 30 days and then may
remove them; preserve anything needed longer. It keeps an indexed id tombstone
after cleanup and never automatically replays an uncertain send. A
`delivery_unknown` receipt in `failed/` requires review of possible remote
side effects. The producer library neither cleans up nor replays terminal items.

Offline tests, from repository root:

```sh
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/notify/tests -v
```
