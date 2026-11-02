# Lark status cards and daily brief

Renders Core's `get_system_overview` as Lark (飞书) Card JSON 2.0 and delivers it to the private chat with the secretary bot. With `--brief`, it sends the 08:00 (UTC+8) daily summary from Core's `get_brief` through the same bot and state file. It implements NEXT stream 2 and the "System map and Lark status cards" section of [LEAN_CORE](../../docs/architecture/LEAN_CORE.md).

The adapter never decides health. Every colour comes from Core. The adapter groups Core's data into a functional view (schedule first) and an engineering view over the same snapshot, then handles delivery.

## Run

```bash
# preview a saved snapshot (no Core, no Lark): prints both cards as JSON
PYTHONPATH=core:. python3 -m adapters.lark_status --fixture adapters/lark_status/fixtures/degraded.json

# preview the live snapshot (reads Core, sends nothing, writes no state)
ASSISTHUB_CORE_SOCKET=/run/assisthub-core/core.sock PYTHONPATH=core:. python3 -m adapters.lark_status

# deliver (needs approval before it is enabled anywhere real)
... python3 -m adapters.lark_status --send
```

`--send` needs these settings:
- `ASSISTHUB_CORE_SOCKET`
- `ASSISTHUB_LARK_STATUS_CHAT_ID`
- `ASSISTHUB_LARK_STATUS_STATE`
- `FEISHU_APP_ID` and `FEISHU_APP_SECRET`: the existing Lark app. They are never printed.
- `FEISHU_DOMAIN`: defaults to `lark`, which means open.larksuite.com.

## Delivery rules

- **Current card.** The first run sends one card. Later runs update that card in place with `PATCH`, so no new notification appears. A replacement card is sent only when Lark reports the old message as recalled (230011), older than 14 days (230031) or deleted (230110). Any other rejection is recorded, and no card is sent.
- **Notifications.** A new card is pushed only when a live domain, an infra component or Core readability gets worse (to yellow or red) or recovers to green. The same state is never pushed twice. Grey (planned, disabled, no probe) never notifies. The first run only records a baseline.
- **Delivery outcomes.** Each delivery ends as `ok`, `rejected` or `unknown`:
  - `unknown`: network failure, timeout, 5xx or rate limit. A notification whose delivery is unknown is retried with the same Lark `uuid`, so it arrives at most once.
  - None of these three outcomes means the phone received the card. That still has to be checked on the phone.
- **Stale updates.** Runs are serialized by a file lock. A snapshot that is not newer than the last one applied is skipped, so an older state cannot overwrite a newer card.
- **State file.** It holds the current-card reference, the colours last notified, any pending notification and the last 50 delivery records. It contains no secrets and no business data.

## Data for card design

`views.py` documents the item fields: `key`, `label`, `color`, `state`, `lifecycle`, `reason`, `checked_at` and `data_updated_at`.

`fixtures/` holds three real `get_system_overview` responses (all ok, degraded, Core unavailable) to design against. `card.py` is the only place that knows the Card JSON layout. A layout designed in the Lark card builder replaces the markdown in `card.py`. The snapshot contract does not change.

## Daily brief (`--brief`)

`get_brief` in Core assembles the brief from these sources:
- this week's attendance codes, with today's classes first;
- Moodle assignments not yet submitted: overdue within the last 7 days, or due within the next 7;
- system problems;
- yesterday's AI cost. Calls with unknown cost are counted, never priced as zero.

The calendar section always says that it is not integrated yet. If one input fails, only its own section is marked as unreadable.

Delivery rules:
- One brief per local date. `state.json` records each date; a send whose result is unknown is retried with the same Lark `uuid`.
- The timer runs at 08:00 Asia/Shanghai with `Persistent=true`. A catch-up run after 12:00 does not send and is recorded as `missed_window`.
- If Core is down, the brief still goes out. It says it could not be built and that this does not mean a quiet day.
- `--brief --send --test` sends a brief marked 【测试】 at any time, and it does not count as that day's brief.

Deployment units:
- `deploy/systemd/assisthub-lark-{brief,status}.{service,timer}`
- `deploy/systemd/lark.env.example`

`ASSISTHUB_NOTIFY_BACKEND=wecom` selects the credential-free outbox through the
shared factory. Current-state polling then sends markdown only on an item's
colour change, using a stable item/event dedupe key. The first poll establishes
a silent baseline. WeCom colours/event counters are stored separately from the
Lark card reference and notification state, so selecting `lark` again retains
the existing send/PATCH path. `--brief` enqueues markdown with the existing daily
identity; `outbox_enqueued` in the local receipt means local publication only.
The WeCom backend requires `ASSISTHUB_LARK_STATUS_STATE` and the outbox directory,
without Lark chat/credentials. Restored-state quarantine remains enforced.
