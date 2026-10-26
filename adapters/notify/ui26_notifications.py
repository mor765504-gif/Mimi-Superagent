"""Core-owned notification service over the existing WeCom queue.

Construct on the trusted host with its existing Core Store, source readers and
channel grants. Uses Store.conn/Store._lock; never opens or migrates a database.
All queue UUIDs are durably reserved before publication. A crash never triggers
an implicit second publication, even if no terminal receipt can be recovered.
"""
from datetime import datetime, timezone
import hashlib
import json
import uuid
from urllib.parse import quote
from .outbox import WecomOutboxNotifier, atomic_json, validate_message
from deploy.hermes.plugins.wecom_outbox.ui26_read_model import ReceiptProjection


class NotificationError(ValueError):
    def __init__(self, code, status=400, details=None):
        super().__init__(code)
        self.code, self.status, self.details = code, status, details


def text(value, field, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise NotificationError('invalid_' + field)
    return value


def scope(identity):
    if not isinstance(identity, dict) or identity.get('authenticated') is not True:
        raise NotificationError('auth_required', 401)
    return text(identity.get('principal'), 'principal'), text(identity.get('profile'), 'profile')


def reference(value, identity):
    if not isinstance(value, dict):
        raise NotificationError('invalid_reference')
    if set(value) == {'session_id', 'message_id'}:
        for key in value:
            text(value[key], key)
        if value['session_id'] not in (identity.get('allowed_sessions') or []):
            raise NotificationError('session_permission_denied', 403)
    elif set(value) == {'content_id'}:
        text(value['content_id'], 'content_id', 2000)
    else:
        raise NotificationError('invalid_reference')
    return dict(value)


class NotificationSources:
    """Concrete Hermes messages + U06 FeedService readers; browser sends no body.

    hermes_get is the host's existing authenticated JSON transport for a relative
    Hermes path. feed is U06's actual adapters.ai_daily.ui26_feed.FeedService.
    """
    def __init__(self, hermes_get, feed):
        self.hermes_get, self.feed = hermes_get, feed

    def resolve(self, identity, ref):
        if 'content_id' in ref:
            item = self.feed.detail(identity, ref['content_id'])
            if item is None or item.get('content_id') != ref['content_id']:
                raise NotificationError('content_not_found', 404)
            return dict(title=item['title'], content='\n\n'.join(
                str(v) for v in (item['title'], item.get('summary'), item.get('url')) if v))
        # Native API has pages of at most 500 messages, no invented message route.
        offset = 0
        while True:
            page = self.hermes_get('/api/sessions/' + quote(ref['session_id'], safe='') +
                                   '/messages?order=oldest&limit=500&offset=' + str(offset))
            if page.get('session_id') != ref['session_id'] or not isinstance(page.get('data'), list):
                raise NotificationError('message_identity_mismatch', 502)
            for message in page['data']:
                if str(message.get('id')) == ref['message_id']:
                    if message.get('session_id') != ref['session_id']:
                        raise NotificationError('message_identity_mismatch', 502)
                    content = message.get('content')
                    text(content, 'message_content', 4000)
                    return dict(title=content[:120], content=content)
            if len(page['data']) < 500:
                raise NotificationError('message_not_found', 404)
            offset += len(page['data'])


class TrustedChannels:
    """Host-only explicit send grants plus U07's current profile/bot readback.

    grants[(principal,profile)][channel_id] = {label,to,binding_target}.
    A U07 `receive` binding proves bot readiness only; explicit host grants are
    the separate authorization to send to each exact target. No browser target
    or account value is accepted. Existing queue/consumer uses `to` unchanged.
    """
    def __init__(self, connections, grants):
        self.connections, self.grants = connections, grants

    def list(self, identity):
        owner = scope(identity)
        try:
            _, status = self.connections.read_binding(identity, 'wecom', permission='receive')
        except Exception as error:
            if hasattr(error, 'code') and hasattr(error, 'status'):
                raise NotificationError(error.code, error.status, getattr(error, 'details', None)) from error
            raise
        return [dict(channel_id=key, label=value['label'], to=value['to'])
                for key, value in self.grants.get(owner, {}).items()
                if value['binding_target'] == status.get('binding_target')]

    def resolve(self, identity, channel_id):
        channel = next((c for c in self.list(identity) if c['channel_id'] == channel_id), None)
        if channel is None:
            raise NotificationError('channel_permission_denied', 403)
        return channel


class ReservedOutbox(WecomOutboxNotifier):
    """Use the native v1 envelope and writer with the Core-reserved UUID."""
    def publish(self, mid, content, *, to, dedupe_key, created_at):
        message = dict(v=1, id=mid, created_at=created_at, kind='markdown', to=to,
                       dedupe_key=dedupe_key, body={'content': content}, source=self.source,
                       sensitive=True)
        validate_message(message)
        atomic_json(self.spool_dir, self.spool_dir/'new'/(mid + '.json'), message)
        return mid


class NotificationService:
    def __init__(self, store, notifier, sources, channels):
        if not isinstance(notifier, ReservedOutbox):
            raise TypeError('ReservedOutbox required; no synchronous sender fallback')
        self.store, self.notifier = store, notifier
        self.sources, self.bindings = sources, channels
        self.receipts = ReceiptProjection(notifier.spool_dir)

    def channels(self, identity):
        scope(identity)
        return {'channels': [dict(channel_id=c['channel_id'], label=c['label'])
                             for c in self.bindings.list(identity)]}

    def _row(self, principal, profile, *, nid=None, key=None):
        column, value = ('notification_id', nid) if nid is not None else ('dedupe_key', key)
        cursor = self.store.conn.execute('SELECT * FROM ui26_notifications WHERE principal=? AND profile=? AND ' + column + '=?',
                                         (principal, profile, value))
        row = cursor.fetchone()
        return dict(zip([d[0] for d in cursor.description], row)) if row else None

    def _project(self, row, identity):
        ref = reference(json.loads(row['reference']), identity)
        read = self.store.conn.execute('SELECT read_at FROM ui26_notification_reads WHERE principal=? AND profile=? AND notification_id=?',
                                       (row['principal'], row['profile'], row['notification_id'])).fetchone()
        return dict(notification_id=row['notification_id'], outbox_id=row['outbox_id'],
                    dedupe_key=row['dedupe_key'], reference=ref, channel_id=row['channel_id'],
                    title=row['title'], created_at=row['created_at'], read_at=read[0] if read else None,
                    **self.receipts.project(row))

    def list(self, identity):
        principal, profile = scope(identity)
        with self.store._lock:
            cursor = self.store.conn.execute('SELECT notification_id FROM ui26_notifications WHERE principal=? AND profile=? ORDER BY created_at DESC, notification_id', (principal, profile))
            rows = [self._row(principal, profile, nid=r[0]) for r in cursor.fetchall()]
            # Revoked sessions are omitted rather than leaking their titles.
            rows = [r for r in rows if 'session_id' not in json.loads(r['reference']) or
                    json.loads(r['reference'])['session_id'] in (identity.get('allowed_sessions') or [])]
            return {'items': [self._project(r, identity) for r in rows]}

    def mark_read(self, identity, notification_id):
        principal, profile = scope(identity)
        text(notification_id, 'notification_id')
        with self.store._lock:
            row = self._row(principal, profile, nid=notification_id)
            if row is None:
                raise NotificationError('notification_not_found', 404)
            reference(json.loads(row['reference']), identity)
            self.store.conn.execute('INSERT OR IGNORE INTO ui26_notification_reads VALUES (?,?,?,?)',
                (principal, profile, notification_id, datetime.now(timezone.utc).isoformat()))
            self.store.conn.commit()
            return {'item': self._project(row, identity)}

    def submit(self, identity, payload):
        principal, profile = scope(identity)
        if not isinstance(payload, dict) or set(payload) != {'reference', 'channel_id', 'dedupe_key', 'action'} or payload.get('action') not in ('share', 'notify'):
            raise NotificationError('explicit_action_required')
        ref = reference(payload['reference'], identity)
        key = text(payload['dedupe_key'], 'dedupe_key', 200)
        channel_id = text(payload['channel_id'], 'channel_id')
        # Recheck current source/target authorization even for replay.
        channel = self.bindings.resolve(identity, channel_id)
        source = self.sources.resolve(identity, ref)
        content = text(source.get('content'), 'notification_content', 4000)
        title = text(source.get('title'), 'title', 4000)
        intent = json.dumps(dict(reference=ref, channel_id=channel_id, action=payload['action'],
                                 target=channel['to']), sort_keys=True, ensure_ascii=False)
        with self.store._lock:
            old = self._row(principal, profile, key=key)
            if old is not None:
                if old['intent'] != intent:
                    raise NotificationError('dedupe_conflict', 409)
                return {'item': self._project(old, identity), 'replayed': True}
            nid, mid = str(uuid.uuid4()), str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            outbox_key = 'ui26:' + hashlib.sha256(json.dumps([principal, profile, key]).encode()).hexdigest()
            values = (nid, principal, profile, key, intent, json.dumps(ref), channel_id, channel['to'], mid,
                      outbox_key, self.notifier.source, title, now, 'reserved')
            self.store.conn.execute('INSERT INTO ui26_notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', values)
            self.store.conn.commit()  # BEFORE any queue publication; crash is never resend.
            try:
                self.notifier.publish(mid, content, to=channel['to'], dedupe_key=outbox_key, created_at=now)
            except Exception as error:
                self.store.conn.execute("UPDATE ui26_notifications SET phase='unknown' WHERE notification_id=?", (nid,))
                self.store.conn.commit()
                item = self._project(self._row(principal, profile, nid=nid), identity)
                raise NotificationError('enqueue_result_unknown', 503, {'item': item}) from error
            self.store.conn.execute("UPDATE ui26_notifications SET phase='published' WHERE notification_id=?", (nid,))
            self.store.conn.commit()
            return {'item': self._project(self._row(principal, profile, nid=nid), identity), 'replayed': False}


class NotificationHost:
    """Exact owner-only Core IPC handler; selectors/identity originate in host.

    I0 supplies identity_for(selector) from its current verified session registry,
    not a snapshot of browser fields. Route only on the existing owner-only
    Core socket; never register this as a model/public tool.
    """
    def __init__(self, service, identity_for):
        self.service, self.identity_for = service, identity_for

    def call(self, args):
        try:
            if not isinstance(args, dict) or set(args) != {'selector', 'operation', 'payload'}:
                raise NotificationError('invalid_host_request')
            identity = self.identity_for(args['selector'])
            scope(identity)
            operation, payload = args['operation'], args['payload']
            if operation in ('list', 'channels') and payload is None:
                return getattr(self.service, operation)(identity)
            if operation == 'submit':
                return self.service.submit(identity, payload)
            if operation == 'mark_read':
                return self.service.mark_read(identity, payload)
            raise NotificationError('invalid_host_operation')
        except NotificationError as error:
            return {'notification_error': dict(code=error.code, status=error.status, details=error.details)}
