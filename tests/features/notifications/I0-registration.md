# U12 integration request (owned code implemented; shared wiring belongs to I0)

No shared/root files were edited. Browser entry is `web/features/notifications/feature.js`
(default id `notifications`); Python entry is `server/features/notifications/feature.py:register(app)`.
Both use the actual mount-v1 contracts and were exercised with I0's real shell/App.

Implemented browser routes, all requiring current trusted principal/profile:

- GET `/api/features/notifications/items` -> `{items}`.
- GET `/api/features/notifications/channels` -> `{channels:[{channel_id,label}]}`.
- POST `/api/features/notifications/send`, exact JSON `{reference,channel_id,dedupe_key,action}`;
  action is `notify` or `share`, reference is exactly `{session_id,message_id}` or `{content_id}`.
  Result `{item,replayed}`. No arbitrary body, destination, principal or profile accepted.
- POST `/api/features/notifications/items/<notification_id>/read`, empty JSON -> `{item}`.

Notification item: notification_id, outbox_id, dedupe_key, reference, channel_id,
title, created_at, read_at, status, delivered, remote_receipt_id, duplicate_of,
receipt_at, receipt_error. Native status remains queued/sent/deduplicated/failed/
rejected/delivery_unknown. `delivered` requires a validated remote ACK and alias chain;
`read_at` is independent. Queue absence/ambiguous publication is delivery_unknown.
No receipt refresh, list, open, mark-read or view change enqueues a message.

Browser actions are `notifications-open`, `notifications-refresh`, `notification-compose`,
`notification-send`, `notification-read`, `notification-cancel`. U06 still owns `share`
(send to conversation), U24 still owns Feed `mark-read`. U12 decorates actual
`feed-source:<content_id>` detail and native message nodes with a separate explicit
notification action. U06 emits `feed:opened`; message references require native
session_id/message_id in DOM or authoritative THREADS. Never infer session IDs from view labels.
No automatic external send is attached to `feed:shared` or chat events.

## Core host composition (new exported symbols are actual implementation)

From `adapters.notify.ui26_notifications`:
`NotificationService`, `ReservedOutbox` (extends actual WecomOutboxNotifier),
`NotificationSources`, `TrustedChannels`, `NotificationHost`, `NotificationError`.
Read-only receipt projector: `deploy.hermes.plugins.wecom_outbox.ui26_read_model.ReceiptProjection`.

Construct with the existing Core Store (same connection/writer lock):

```python
sources = NotificationSources(hermes_get, feed_service)
channels = TrustedChannels(connection_service, explicit_send_grants)
notifier = ReservedOutbox(host_fixed_spool, source='ui26_notifications')
service = NotificationService(existing_core_store, notifier, sources, channels)
notification_host = NotificationHost(service, identity_for_trusted_selector)
```

`hermes_get(relative_path)` is the host's already authenticated Hermes JSON reader.
It calls the actual `/api/sessions/{session_id}/messages?order=oldest&limit=500&offset=N`.
`feed_service` is U06's actual FeedService with `detail(identity, content_id)`.
No new Hermes endpoint or chat/session transport is created.

`explicit_send_grants[(principal, profile)][channel_id]` must have
`{label,to,binding_target}`; to is native `chat:<id>` or `owner` and is never browser input.
For owner routing I0 must bind that spool consumer's owner to the authorized target.
U07 `ConnectionService.read_binding(identity,'wecom',permission='receive')` checks
current actual bot readiness; its `binding_target` must equal the explicit grant.
U07 receive capability does not by itself grant send permission. No ambient default grants.

I0 alone must:

1. Assign/register `core/assisthub_core/ui26_schema_notifications.sql` via existing
   `store.py:MIGRATIONS` and `contracts.py:SCHEMA_VERSION`. No version is reserved.
2. Register new owner-only IPC op `ui26_notifications`: add it to `core_protocol.OPS`
   and service routing; require privileged/owner socket before dispatch. In the existing
   `CoreServiceHost.call`, dispatch to `notification_host.call(request)`, without wrapping
   it in Store.command or an outer Store._lock/transaction (service owns that lock).
   Instantiate notification_host from trusted host composition; absent binding raises
   ServiceUnavailable. Do not add it to a model/tool registry or service-group access.
3. Pass exact `{selector,operation,payload}` to NotificationHost.call. Allowed operations:
   list/channels with payload None, submit with send JSON, mark_read with notification_id.
   `identity_for_trusted_selector` returns current host auth including allowed_sessions;
   never cache browser-supplied session rights in the selector. Errors return
   `{notification_error:{code,status,details}}`.
4. Lab binding:
   `app.services['notifications'] = CoreNotifications(existing_owner_only_CoreClient,
   {(principal,profile): trusted_selector})` from this line's core_client.py.
   Or inject the same actual NotificationService for in-process trusted hosting.
5. Build the existing registry after collecting the feature entry. Keep U06/U24 action
   ownership unchanged. Wire U01 actual native message identities and U06 Feed content IDs.
6. Consumer host must include PR369's real ACK/uncertain-result fixes for strict delivery
   acceptance. Old main consumer emits sent without remote_receipt_id; U12 displays sent
   unconfirmed, never delivered. A compiled helper from the supplied patch was separately
   tested as a fixture; no shared upstream file or consumer was patched here.

Normal rollback: revert U12 product code and its shared registrations through C0;
retain domain rows/read timestamps and spool/receipt data. Never delete queues or Core data.
