# Lark status cards

Renders Core's `get_system_overview` as Lark (飞书) Card JSON 2.0 and delivers it to the private chat with the secretary bot. It implements NEXT stream 2 and the "System map and Lark status cards" section of [LEAN_CORE](../../docs/architecture/LEAN_CORE.md).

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
