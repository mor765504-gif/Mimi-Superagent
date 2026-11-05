"""Host-owned local workspace inbox over the existing Core Store.

mount(app, store, current_identity, selector, readers, subscriptions=None)
returns (publishers, cleanup). The current resolver is the SAME authority used
by the app. readers maps message/task/approval/routine to trusted callables
(reader(identity, reference) -> current source facts or None). Facts have exact
principal, profile, seat_id, session_id, event_id, title, content; message
facts also have message_id. Readers must resolve from the real source, not from
browser input or an event payload. Each source is re-read on every operation.
The required fence() context manager must be shared with identity/session/seat
and source revocation or changes, including source readers. A publisher accepts
only a stable event ID; subscriptions maps any of the three
event kinds to register(callback) -> unsubscribe. Register at runtime startup;
cleanup only at runtime shutdown, not when a view is unmounted.

Mount after create_application and before serving. If a remote notification
service was configured, it remains available for its own channel IDs and
receipts. This module never produces remote delivery or OS display evidence.
"""
from datetime import datetime, timezone
import json
import hashlib
import uuid

from adapters.notify.ui26_notifications import NotificationError, reference, text

CHANNEL = 'mimi-workspace'
KINDS = ('message', 'task', 'approval', 'routine')


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class LocalInbox:
    def __init__(self, store, current_identity, selector, readers, *, fence=None):
        if not callable(current_identity) or not isinstance(selector, str) or not selector or not isinstance(readers, dict) or set(readers) != set(KINDS) or not all(callable(v) for v in readers.values()):
            raise ValueError('current_authority_and_exact_source_readers_required')
        if not callable(fence):
            raise ValueError('shared_authority_fence_required')
        self.store, self.current, self.selector, self.readers = store, current_identity, selector, dict(readers)
        self.fence = fence
        with store._lock:
            store.conn.execute('CREATE TABLE IF NOT EXISTS mimi_local_inbox (notification_id TEXT PRIMARY KEY, principal TEXT NOT NULL, profile TEXT NOT NULL, kind TEXT NOT NULL, event_key TEXT NOT NULL, reference_json TEXT NOT NULL, seat_id TEXT NOT NULL, session_id TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT, UNIQUE(principal,profile,kind,event_key))')
            store.conn.execute('CREATE TABLE IF NOT EXISTS mimi_local_inbox_requests (principal TEXT NOT NULL, profile TEXT NOT NULL, request_key TEXT NOT NULL, reference_json TEXT NOT NULL, PRIMARY KEY(principal,profile,request_key))')
            store.conn.commit()

    def _current(self, supplied=None):
        facts = self.current(self.selector)
        if not isinstance(facts, dict) or facts.get('authenticated') is not True or any(not isinstance(facts.get(k), str) or not facts[k] for k in ('principal','profile')):
            raise NotificationError('auth_required', 401)
        if supplied is not None and (supplied.get('authenticated') is not True or (supplied.get('principal'), supplied.get('profile')) != (facts['principal'], facts['profile'])):
            raise NotificationError('scope_changed', 403)
        return facts

    def _resolve(self, identity, kind, ref, *, expected=None):
        try:
            facts = self.readers[kind](identity, dict(ref))
        except Exception as error:
            raise NotificationError('source_unavailable', 403) from error
        if not isinstance(facts, dict) or (facts.get('principal'), facts.get('profile')) != (identity['principal'], identity['profile']):
            raise NotificationError('source_scope_denied', 403)
        sid, seat = facts.get('session_id'), facts.get('seat_id')
        if not isinstance(sid, str) or not sid or sid not in (identity.get('allowed_sessions') or []) or not isinstance(seat, str) or not seat or seat not in (identity.get('allowed_seats') or []):
            raise NotificationError('source_scope_denied', 403)
        if expected is not None and (seat, sid) != expected:
            raise NotificationError('source_scope_changed', 403)
        if kind == 'message':
            if 'session_id' in ref and (ref['session_id'] != sid or str(facts.get('message_id')) != ref['message_id']):
                raise NotificationError('source_identity_mismatch', 403)
            if 'content_id' in ref and facts.get('event_id') != ref['content_id']:
                raise NotificationError('source_identity_mismatch', 403)
        elif facts.get('event_id') != ref.get('event_id'):
            raise NotificationError('source_identity_mismatch', 403)
        title, content = facts.get('title'), facts.get('content')
        if not isinstance(title,str) or not title.strip() or not isinstance(content,str) or not content.strip():
            raise NotificationError('source_content_invalid', 503)
        title, content = title[:120], content[:400]
        return title, content, seat, sid

    def _row(self, identity, nid):
        cursor = self.store.conn.execute('SELECT notification_id,principal,profile,kind,event_key,reference_json,seat_id,session_id,created_at,read_at FROM mimi_local_inbox WHERE notification_id=? AND principal=? AND profile=?', (nid,identity['principal'],identity['profile']))
        row = cursor.fetchone()
        if row is None: raise NotificationError('notification_not_found', 404)
        return dict(zip([d[0] for d in cursor.description],row))

    def _project(self, identity, row):
        ref = json.loads(row['reference_json'])
        title, content, _, _ = self._resolve(identity,row['kind'],ref,expected=(row['seat_id'],row['session_id']))
        visible_ref = ref if row['kind'] == 'message' else {'content_id':'local-event:' + row['kind'] + ':' + row['event_key']}
        return dict(notification_id=row['notification_id'],outbox_id=None,dedupe_key=row['event_key'],reference=visible_ref,
                    channel_id=CHANNEL,title=title,content=content,created_at=row['created_at'],read_at=row['read_at'],
                    status='local_available',delivered=False,remote_receipt_id=None,local_receipt='workspace_available',os_displayed=None)

    def _insert(self, identity, kind, key, ref, *, request_key=None):
        key = text(key,'event_key',200)
        _, _, seat, sid = self._resolve(identity,kind,ref)
        encoded = _encoded(ref)
        with self.store._lock:
            conn=self.store.conn
            conn.execute('BEGIN IMMEDIATE')
            try:
                if request_key is not None:
                    prior=conn.execute('SELECT reference_json FROM mimi_local_inbox_requests WHERE principal=? AND profile=? AND request_key=?',(identity['principal'],identity['profile'],request_key)).fetchone()
                    if prior and prior[0] != encoded: raise NotificationError('dedupe_conflict',409)
                    if not prior: conn.execute('INSERT INTO mimi_local_inbox_requests VALUES (?,?,?,?)',(identity['principal'],identity['profile'],request_key,encoded))
                row=conn.execute('SELECT notification_id,reference_json,seat_id,session_id FROM mimi_local_inbox WHERE principal=? AND profile=? AND kind=? AND event_key=?',(identity['principal'],identity['profile'],kind,key)).fetchone()
                replayed=row is not None
                if row:
                    if (row[1],row[2],row[3]) != (encoded,seat,sid): raise NotificationError('dedupe_conflict',409)
                    nid=row[0]
                else:
                    nid='local-'+uuid.uuid4().hex
                    conn.execute('INSERT INTO mimi_local_inbox VALUES(?,?,?,?,?,?,?,?,?,NULL)',(nid,identity['principal'],identity['profile'],kind,key,encoded,seat,sid,datetime.now(timezone.utc).isoformat()))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            saved=self._row(identity,nid)
        return {'item':self._project(identity,saved),'replayed':replayed}

    def channels(self, identity):
        with self.fence():
            self._current(identity)
            return {'channels':[{'channel_id':CHANNEL,'label':'Mimi 本机工作区'}]}

    def submit(self, identity, payload, **kwargs):
        with self.fence():
            current=self._current(identity)
            if not isinstance(payload,dict) or set(payload) != {'reference','channel_id','dedupe_key','action'} or payload['action'] not in ('share','notify') or payload['channel_id'] != CHANNEL:
                raise NotificationError('explicit_action_required')
            ref=reference(payload['reference'],current)
            request_key=text(payload['dedupe_key'],'dedupe_key',200)
            key=hashlib.sha256(_encoded(ref).encode()).hexdigest()
            return self._insert(current,'message',key,ref,request_key=request_key)

    def publish(self, kind, event_id):
        if kind not in KINDS[1:]: raise ValueError('unknown_publisher')
        event_id=text(event_id,'event_id',200)
        with self.fence():
            return self._insert(self._current(),kind,event_id,{'event_id':event_id})

    def list(self, identity):
        with self.fence():
            current=self._current(identity)
            with self.store._lock:
                ids=[row[0] for row in self.store.conn.execute('SELECT notification_id FROM mimi_local_inbox WHERE principal=? AND profile=? ORDER BY created_at DESC,notification_id',(current['principal'],current['profile']))]
                rows=[self._row(current,nid) for nid in ids]
            items=[]
            unavailable=0
            for row in rows:
                try: items.append(self._project(current,row))
                except NotificationError: unavailable+=1
            return {'items':items,'unavailable_count':unavailable}

    def mark_read(self, identity, notification_id):
        with self.fence():
            current=self._current(identity)
            with self.store._lock:
                row=self._row(current,notification_id)
            self._project(current,row)
            with self.store._lock:
                self.store.conn.execute('UPDATE mimi_local_inbox SET read_at=COALESCE(read_at,?) WHERE notification_id=?',(datetime.now(timezone.utc).isoformat(),notification_id))
                self.store.conn.commit()
                saved=self._row(current,notification_id)
            return {'item':self._project(current,saved)}



class CombinedInbox:
    def __init__(self, local, remote): self.local,self.remote=local,remote
    def channels(self, identity):
        local=self.local.channels(identity)
        if self.remote is None: return local
        try: remote=self.remote.channels(identity)
        except Exception as error: return {**local, 'remote_error':getattr(error,'code','remote_unavailable')}
        if any(c.get('channel_id') == CHANNEL for c in remote['channels']): raise NotificationError('channel_conflict',409)
        return {'channels':local['channels']+remote['channels']}
    def list(self, identity):
        local=self.local.list(identity)
        if self.remote is None: return local
        try: remote=self.remote.list(identity)
        except Exception as error: return {**local, 'remote_error':getattr(error,'code','remote_unavailable')}
        return {**local,'items':local['items']+remote['items']}
    def submit(self, identity, payload, **kwargs):
        if isinstance(payload,dict) and payload.get('channel_id') == CHANNEL: return self.local.submit(identity,payload,**kwargs)
        if self.remote is None: raise NotificationError('channel_permission_denied',403)
        self.local._current(identity)
        return self.remote.submit(identity,payload,**kwargs)
    def mark_read(self, identity, notification_id):
        if isinstance(notification_id,str) and notification_id.startswith('local-'): return self.local.mark_read(identity,notification_id)
        if self.remote is None: raise NotificationError('notification_not_found',404)
        self.local._current(identity)
        return self.remote.mark_read(identity,notification_id)


def mount(app, *, store, current_identity, selector, readers, subscriptions=None, fence=None):
    local=LocalInbox(store,current_identity,selector,readers,fence=fence)
    remote=app.services.get('notifications')
    if isinstance(remote,CombinedInbox): raise ValueError('inbox_already_mounted')
    publishers={kind:(lambda event_id, k=kind: local.publish(k,event_id)) for kind in KINDS[1:]}
    subscriptions = {} if subscriptions is None else subscriptions
    if not isinstance(subscriptions,dict) or set(subscriptions)-set(publishers): raise ValueError('invalid_subscriptions')
    removers=[]
    try:
        for kind, register in subscriptions.items():
            remove=register(publishers[kind])
            if not callable(remove): raise ValueError('subscription_cleanup_required')
            removers.append(remove)
    except BaseException:
        for remove in reversed(removers): remove()
        raise
    combined=CombinedInbox(local,remote)
    app.services['notifications']=combined
    def cleanup():
        while removers: removers.pop()()
        if app.services.get('notifications') is combined:
            if remote is None: app.services.pop('notifications',None)
            else: app.services['notifications']=remote
    return publishers,cleanup
