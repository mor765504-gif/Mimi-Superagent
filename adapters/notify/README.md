# WeCom outbox notifier

`Notifier` is a runtime-checkable Python protocol. `WecomOutboxNotifier` implements
it using only the local filesystem and Python standard library. It never loads
bot credentials, constructs an adapter, or opens a network connection.

```python
from adapters.notify import Notifier, WecomOutboxNotifier

notify: Notifier = WecomOutboxNotifier(source="flight_compare")
message_id = notify.send_markdown("Price changed", dedupe_key="flight:example:change-1")
notify.send_card({"card_type": "text_notice"}, to="chat:example-chat")
notify.send_file("/absolute/path/report.pdf", filename="report.pdf")
notify.send_image("/absolute/path/chart.png")
```

All four methods return a UUID string after local enqueue. This is **not** a
remote delivery acknowledgement. `send_card` accepts the template-card object,
not a wrapper; the resulting wire kind is `template_card`. Every method accepts
keyword-only `to` (default `owner`) and `dedupe_key` (default `None`). The file and
image methods accept an optional filename as their second argument. The service
name is set once with the constructor's `source` keyword (default `assisthub`).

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
`created_at`, `kind`, `to`, `dedupe_key`, `body`, and `source`. Writers validate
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
