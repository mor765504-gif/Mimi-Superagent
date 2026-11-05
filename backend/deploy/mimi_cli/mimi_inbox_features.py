"""Host-owned local workspace inbox over the existing Core Store.

For C1 use mount_c1(app, ownership=ownership, selector=selector); it
constructs the native message and task sources, per-session fence, and
subscribes to the existing approval and routine services when configured.
The older mount() is for its existing non-C1 integration contract only: never
pass a C1 Store-holding fence to it.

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


class C1LocalInbox(LocalInbox):
    """C1 inbox. All *_locked methods require the C1 Store lock."""
    def __init__(self, ownership, current_identity, selector):
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        if not isinstance(ownership, C1NativeSessionOwnership) or ownership.store is None:
            raise ValueError('current_c1_ownership_required')
        self.ownership = ownership
        # Reuse the existing schema and current identity validation, not its
        # legacy zero-argument fence or caller-supplied readers.
        super().__init__(ownership.store, current_identity, selector,
                         {k: lambda *_: None for k in KINDS}, fence=lambda: None)
        with self.store._lock:
            self.store.conn.execute('CREATE TABLE IF NOT EXISTS mimi_local_inbox_c1 (notification_id TEXT PRIMARY KEY, generation INTEGER NOT NULL)')
            self.store.conn.commit()

    def _authority(self, identity, sid, expected_seat=None, generation=None):
        from contextlib import contextmanager, ExitStack
        @contextmanager
        def held():
            stack = ExitStack()
            try:
                if sid not in (identity.get('allowed_sessions') or ()):
                    raise PermissionError('session_denied')
                route = self.ownership._route(identity, sid)
                seat = route['bot_id']
                if seat not in (identity.get('allowed_seats') or ()) or (expected_seat is not None and seat != expected_seat):
                    raise PermissionError('seat_denied')
                gen = route['authorization_generation']
                if generation is not None and gen != generation:
                    raise PermissionError('generation_changed')
                stack.enter_context(self.ownership.hold(identity, sid, gen))
            except Exception as error:
                stack.close()
                raise NotificationError('source_scope_denied', 403) from error
            with stack:
                yield seat, gen
        return held()

    def _project_locked(self, identity, row, generation):
        if row['kind'] == 'routine':
            ref=json.loads(row['reference_json'])
            facts=self._routine_locked(identity,ref.get('event_id'),row['session_id'],row['seat_id'],generation)
            return dict(notification_id=row['notification_id'],outbox_id=None,dedupe_key=row['event_key'],reference={'content_id':'local-event:routine:'+row['event_key']},channel_id=CHANNEL,title=facts['title'][:120],content=facts['content'][:400],created_at=row['created_at'],read_at=row['read_at'],status='local_available',delivered=False,remote_receipt_id=None,local_receipt='workspace_available',os_displayed=None)
        if row['kind'] == 'approval':
            ref=json.loads(row['reference_json'])
            facts=self._approval_locked(identity,ref.get('event_id'),row['session_id'],row['seat_id'],generation)
            return dict(notification_id=row['notification_id'],outbox_id=None,dedupe_key=row['event_key'],
                        reference={'content_id':'local-event:approval:'+row['event_key']},channel_id=CHANNEL,
                        title=facts['title'][:120],content=facts['content'][:400],created_at=row['created_at'],
                        read_at=row['read_at'],status='local_available',delivered=False,
                        remote_receipt_id=None,local_receipt='workspace_available',os_displayed=None)
        if row['kind'] == 'task':
            ref = json.loads(row['reference_json'])
            facts = self._task_locked(identity, ref.get('event_id'), row['session_id'], row['seat_id'], generation)
            return dict(notification_id=row['notification_id'],outbox_id=None,dedupe_key=row['event_key'],
                        reference={'content_id':'local-event:task:'+row['event_key']},channel_id=CHANNEL,
                        title=facts['title'][:120],content=facts['content'][:400],created_at=row['created_at'],
                        read_at=row['read_at'],status='local_available',delivered=False,
                        remote_receipt_id=None,local_receipt='workspace_available',os_displayed=None)
        if row['kind'] != 'message':
            raise NotificationError('source_unavailable', 403)
        ref = json.loads(row['reference_json'])
        if set(ref) != {'session_id', 'message_id'} or ref['session_id'] != row['session_id']:
            raise NotificationError('source_unavailable', 403)
        try:
            facts = self.ownership.inbox_message_locked(identity, row['session_id'], row['seat_id'], generation, ref['message_id'])
        except Exception as error:
            raise NotificationError('source_unavailable', 403) from error
        return dict(notification_id=row['notification_id'], outbox_id=None,
                    dedupe_key=row['event_key'], reference=ref, channel_id=CHANNEL,
                    title=facts['title'][:120], content=facts['content'][:400],
                    created_at=row['created_at'], read_at=row['read_at'], status='local_available',
                    delivered=False, remote_receipt_id=None, local_receipt='workspace_available', os_displayed=None)

    def _generation_locked(self, nid):
        row = self.store.conn.execute('SELECT generation FROM mimi_local_inbox_c1 WHERE notification_id=?', (nid,)).fetchone()
        if row is None:
            raise NotificationError('source_unavailable', 403)
        return row[0]

    def channels(self, identity):
        self._current(identity)
        return {'channels':[{'channel_id':CHANNEL,'label':'Mimi 本机工作区'}]}

    def submit(self, identity, payload, **kwargs):
        current = self._current(identity)
        if not isinstance(payload,dict) or set(payload) != {'reference','channel_id','dedupe_key','action'} or payload['action'] not in ('share','notify') or payload['channel_id'] != CHANNEL:
            raise NotificationError('explicit_action_required')
        ref = reference(payload['reference'], current)
        if set(ref) != {'session_id', 'message_id'}:
            raise NotificationError('source_unavailable', 403)
        request_key = text(payload['dedupe_key'],'dedupe_key',200)
        encoded = _encoded(ref)
        key = hashlib.sha256(encoded.encode()).hexdigest()
        with self._authority(current, ref['session_id']) as (seat, gen):
            conn = self.store.conn
            # Verify source before writing anything, within the authority fence.
            self.ownership.inbox_message_locked(current, ref['session_id'], seat, gen, ref['message_id'])
            conn.execute('BEGIN IMMEDIATE')
            try:
                prior = conn.execute('SELECT reference_json FROM mimi_local_inbox_requests WHERE principal=? AND profile=? AND request_key=?', (current['principal'], current['profile'], request_key)).fetchone()
                if prior and prior[0] != encoded: raise NotificationError('dedupe_conflict',409)
                row = conn.execute('SELECT notification_id,reference_json,seat_id,session_id FROM mimi_local_inbox WHERE principal=? AND profile=? AND kind=? AND event_key=?', (current['principal'],current['profile'],'message',key)).fetchone()
                replayed = row is not None
                if row:
                    nid = row[0]
                    if (row[1],row[2],row[3]) != (encoded,seat,ref['session_id']): raise NotificationError('dedupe_conflict',409)
                    if self._generation_locked(nid) != gen: raise NotificationError('source_scope_denied',403)
                else:
                    nid = 'local-' + uuid.uuid4().hex
                    conn.execute('INSERT INTO mimi_local_inbox VALUES(?,?,?,?,?,?,?,?,?,NULL)', (nid,current['principal'],current['profile'],'message',key,encoded,seat,ref['session_id'],datetime.now(timezone.utc).isoformat()))
                    conn.execute('INSERT INTO mimi_local_inbox_c1 VALUES (?,?)',(nid,gen))
                if not prior: conn.execute('INSERT INTO mimi_local_inbox_requests VALUES (?,?,?,?)',(current['principal'],current['profile'],request_key,encoded))
                saved = self._row(current,nid)
                item = self._project_locked(current,saved,gen)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return {'item':item,'replayed':replayed}

    def _task_locked(self, identity, event_id, sid, seat, generation):
        if not isinstance(event_id,str) or not event_id.isdecimal():
            raise NotificationError('source_unavailable',403)
        row=self.store.conn.execute('SELECT o.principal,o.profile,o.session_id,o.seat_id,o.generation,t.title,t.notes,t.status FROM task_events e JOIN mimi_inbox_task_owner o ON o.task_id=e.task_id JOIN tasks t ON t.task_id=e.task_id WHERE e.id=?',(int(event_id),)).fetchone()
        if row is None or tuple(row[:5]) != (identity['principal'],identity['profile'],sid,seat,generation):
            raise NotificationError('source_scope_denied',403)
        return {'title':row[5], 'content':row[5] + ('\n'+row[6] if row[6] else '') + '\n' + row[7]}

    def _approval_locked(self, identity, event_id, sid, seat, generation):
        if not isinstance(event_id,str) or not event_id.isdecimal(): raise NotificationError('source_unavailable',403)
        row=self.store.conn.execute('SELECT p.principal,p.profile,p.session_id,p.seat_id,p.generation,a.principal,a.profile,a.session_id,a.document,a.status FROM mimi_inbox_approval_pending p JOIN ui26_approvals a ON a.approval_id=p.approval_id WHERE p.event_id=?',(event_id,)).fetchone()
        if row is None or tuple(row[:5]) != (identity['principal'],identity['profile'],sid,seat,generation) or tuple(row[5:8]) != (identity['principal'],identity['profile'],sid):
            raise NotificationError('source_scope_denied',403)
        document=json.loads(row[8]); summary=document.get('summary')
        if not isinstance(summary,str) or not summary.strip(): raise NotificationError('source_unavailable',403)
        return {'title':summary,'content':summary+'\n'+row[9]}

    def _routine_locked(self, identity, event_id, sid, seat, generation):
        from deploy.hermes.ui26_routines_hook import NativeResults
        if not isinstance(event_id,str) or not event_id.isdecimal(): raise NotificationError('source_unavailable',403)
        row=self.store.conn.execute('SELECT p.principal,p.profile,p.session_id,p.seat_id,p.generation,p.provider,p.job_id,p.run_id,r.status,r.result_ref FROM mimi_inbox_routine_pending p JOIN ui26_routine_runs r ON r.provider=p.provider AND r.job_id=p.job_id AND r.run_id=p.run_id WHERE p.event_id=?',(event_id,)).fetchone()
        if row is None or tuple(row[:5]) != (identity['principal'],identity['profile'],sid,seat,generation): raise NotificationError('source_scope_denied',403)
        service=self.routine_service
        binding=service.bindings.get((row[5],row[6]))
        if not binding or binding.get('profile')!=identity['profile'] or identity['principal'] not in binding.get('principals',()) or binding.get('session_id')!=sid or binding.get('seat_id')!=seat: raise NotificationError('source_scope_denied',403)
        title=binding.get('name') or row[6]
        content=title+'\n'+row[8]
        if row[9]:
            provider=service.providers.get(row[5]);reader=getattr(provider,'result_reader',None)
            if not isinstance(reader,NativeResults): raise NotificationError('source_unavailable',403)
            try: result=reader(row[6],row[9])
            except Exception as error: raise NotificationError('source_unavailable',403) from error
            if not isinstance(result,dict) or not isinstance(result.get('text'),str): raise NotificationError('source_unavailable',403)
            content+='\n'+result['text']
        return {'title':title,'content':content}

    def publish(self, kind, event_id):
        if kind == 'routine': return self._publish_source('routine',str(event_id))
        if kind == 'approval': return self._publish_source('approval',str(event_id))
        if kind != 'task': raise NotificationError('source_unavailable',503)
        event_id=text(str(event_id),'event_id',200)
        current=self._current()
        with self.store._lock:
            row=self.store.conn.execute('SELECT o.principal,o.profile,o.session_id,o.seat_id,o.generation FROM task_events e JOIN mimi_inbox_task_owner o ON o.task_id=e.task_id JOIN mimi_inbox_task_pending p ON p.event_id=e.id WHERE e.id=?',(event_id,)).fetchone()
        if row is None or tuple(row[:2]) != (current['principal'],current['profile']):
            raise NotificationError('source_scope_denied',403)
        sid,seat,generation=row[2:]
        with self._authority(current,sid,seat,generation):
            self._task_locked(current,event_id,sid,seat,generation)
            conn=self.store.conn;conn.execute('BEGIN IMMEDIATE')
            try:
                saved=conn.execute('SELECT notification_id FROM mimi_local_inbox WHERE principal=? AND profile=? AND kind=? AND event_key=?',(current['principal'],current['profile'],'task',event_id)).fetchone()
                replayed=saved is not None
                if saved:
                    nid=saved[0]
                    if self._generation_locked(nid) != generation: raise NotificationError('source_scope_denied',403)
                else:
                    nid='local-'+uuid.uuid4().hex
                    conn.execute('INSERT INTO mimi_local_inbox VALUES(?,?,?,?,?,?,?,?,?,NULL)',(nid,current['principal'],current['profile'],'task',event_id,_encoded({'event_id':event_id}),seat,sid,datetime.now(timezone.utc).isoformat()))
                    conn.execute('INSERT INTO mimi_local_inbox_c1 VALUES (?,?)',(nid,generation))
                item=self._project_locked(current,self._row(current,nid),generation)
                conn.execute('UPDATE mimi_inbox_task_pending SET delivered=1 WHERE event_id=?',(event_id,))
                conn.commit()
            except BaseException:
                conn.rollback();raise
        return {'item':item,'replayed':replayed}

    def _publish_source(self, kind, event_id):
        current=self._current()
        with self.store._lock:
            table={'approval':'mimi_inbox_approval_pending','routine':'mimi_inbox_routine_pending'}[kind]
            row=self.store.conn.execute('SELECT principal,profile,session_id,seat_id,generation FROM '+table+' WHERE event_id=?',(event_id,)).fetchone()
        if row is None or tuple(row[:2]) != (current['principal'],current['profile']): raise NotificationError('source_scope_denied',403)
        sid,seat,generation=row[2:]
        with self._authority(current,sid,seat,generation):
            (self._approval_locked if kind=='approval' else self._routine_locked)(current,event_id,sid,seat,generation)
            conn=self.store.conn;conn.execute('BEGIN IMMEDIATE')
            try:
                saved=conn.execute('SELECT notification_id FROM mimi_local_inbox WHERE principal=? AND profile=? AND kind=? AND event_key=?',(current['principal'],current['profile'],kind,event_id)).fetchone()
                if saved:
                    nid=saved[0]
                    if self._generation_locked(nid)!=generation: raise NotificationError('source_scope_denied',403)
                else:
                    nid='local-'+uuid.uuid4().hex
                    conn.execute('INSERT INTO mimi_local_inbox VALUES(?,?,?,?,?,?,?,?,?,NULL)',(nid,current['principal'],current['profile'],kind,event_id,_encoded({'event_id':event_id}),seat,sid,datetime.now(timezone.utc).isoformat()))
                    conn.execute('INSERT INTO mimi_local_inbox_c1 VALUES (?,?)',(nid,generation))
                item=self._project_locked(current,self._row(current,nid),generation)
                conn.execute('UPDATE '+table+' SET delivered=1 WHERE event_id=?',(event_id,));conn.commit()
            except BaseException:
                conn.rollback();raise
        return {'item':item,'replayed':bool(saved)}

    def _read_item(self, identity, nid, mark=False):
        # Snapshot is only a routing hint. Re-read the exact row and its stored
        # generation inside the C1 fence before projecting or changing it.
        with self.store._lock:
            row = self._row(identity,nid)
            generation = self._generation_locked(nid)
        with self._authority(identity,row['session_id'],row['seat_id'],generation):
            fresh = self._row(identity,nid)
            if (fresh['session_id'],fresh['seat_id'],self._generation_locked(nid)) != (row['session_id'],row['seat_id'],generation):
                raise NotificationError('source_scope_denied',403)
            item = self._project_locked(identity,fresh,generation)
            if mark:
                self.store.conn.execute('UPDATE mimi_local_inbox SET read_at=COALESCE(read_at,?) WHERE notification_id=?',(datetime.now(timezone.utc).isoformat(),nid))
                self.store.conn.commit()
                item = self._project_locked(identity,self._row(identity,nid),generation)
            return item

    def list(self, identity):
        current = self._current(identity)
        with self.store._lock:
            ids = [r[0] for r in self.store.conn.execute('SELECT notification_id FROM mimi_local_inbox WHERE principal=? AND profile=? ORDER BY created_at DESC,notification_id',(current['principal'],current['profile']))]
        items, unavailable = [], 0
        for nid in ids:
            try: items.append(self._read_item(current,nid))
            except NotificationError: unavailable += 1
        return {'items':items,'unavailable_count':unavailable}

    def mark_read(self, identity, notification_id):
        return {'item':self._read_item(self._current(identity),notification_id,mark=True)}


def _mount_c1_tasks(app, local):
    """Wrap the actual task adapter's bound Core port, never a browser reader."""
    from deploy.mimi_cli.mimi_inbox_tasks import TASK_COMMANDS, install_locked, command_locked
    adapter=app.services.get('mimi_tasks')
    core=adapter.core if adapter is not None else app.services.get('ui26.task_core')
    scope=local.ownership.scope
    if core is None: raise ValueError('c1_task_core_required')
    stores=getattr(core,'stores',None)
    clients=getattr(core,'clients',None)
    if stores is not None and stores.get(scope) is not local.store: raise ValueError('c1_task_store_binding_required')
    if stores is None: raise ValueError('c1_task_same_store_provenance_required')
    if getattr(core,'_c1_inbox_enabled',False): raise ValueError('c1_task_already_mounted')
    with local.store._lock:
        install_locked(local.store.conn);local.store.conn.commit()
    import threading
    gate=threading.RLock()
    active=[True]
    original=core.call
    def execute(operation,payload,identity):
        if operation not in TASK_COMMANDS: return original(operation,payload,identity)
        current=local._current(identity)
        requested=identity.get('_c1_task_session')
        if operation != 'record_task':
            with local.store._lock:
                bound=local.store.conn.execute('SELECT session_id FROM mimi_inbox_task_owner WHERE task_id=? AND principal=? AND profile=?',(payload.get('task_id'),*scope)).fetchone()
            if bound is None: raise PermissionError('task_source_scope_denied')
            sid=bound[0]
            if requested is not None and requested != sid: raise PermissionError('task_session_mismatch')
        elif requested is not None: sid=requested
        else:
            routes=local.ownership.profiles.bindings(current)['routes']
            candidates=[r['native_sid'] for r in routes if r['state']=='active' and r['available'] and r['hermes_profile']=='default' and r['bot_id']=='mimi' and r['bot_id'] in (current.get('allowed_seats') or ()) and r['native_sid'] in (current.get('allowed_sessions') or ())]
            if len(candidates)!=1: raise ValueError('explicit_session_required')
            sid=candidates[0]
        with local._authority(current,sid) as (seat,generation):
            receipt,event=command_locked(local.store,operation,payload,current,sid,seat,generation,now=core.clock() if callable(getattr(core,'clock',None)) else None)
        if event is not None:
            try: local.publish('task',str(event))
            except NotificationError: pass  # Durable pending row is retried at mount.
        return receipt
    def wrapped(operation,payload,identity):
        with gate:
            if not active[0]:
                return original(operation,payload,identity)
            try:
                return execute(operation,payload,identity)
            except NotificationError as error:
                raise PermissionError('task_source_scope_denied') from error
    def deliver(event_id):
        try: local.publish('task',event_id)
        except NotificationError: pass  # committed pending row survives failure
    remove_listener=local.store.subscribe_inbox_task(deliver)
    core.call=wrapped;core._c1_inbox_enabled=True
    def cleanup():
        remove_listener()
        with gate:
            active[0]=False
            if core.call is wrapped:
                core.call=original
                del core._c1_inbox_enabled
    try:
        with local.store._lock:
            pending=[str(row[0]) for row in local.store.conn.execute('SELECT event_id FROM mimi_inbox_task_pending WHERE delivered=0 ORDER BY event_id')]
        for event in pending:
            try: local.publish('task',event)
            except NotificationError: pass
    except BaseException:
        cleanup();raise
    return cleanup


def _mount_c1_approvals(app, local):
    from deploy.mimi_cli.mimi_inbox_sources import install_approval_locked
    service=app.services.get('approval')
    if service is None: return lambda: None
    if service.conn is not local.store.conn or service.lock is not local.store._lock or not callable(getattr(service,'subscribe_inbox',None)):
        raise ValueError('c1_approval_same_store_required')
    with local.store._lock:
        install_approval_locked(local.store.conn);local.store.conn.commit()
    def deliver(event):
        try: local.publish('approval',event)
        except NotificationError: pass
    unsubscribe=service.subscribe_inbox(deliver)
    try:
        with local.store._lock:
            pending=[str(r[0]) for r in local.store.conn.execute('SELECT event_id FROM mimi_inbox_approval_pending WHERE delivered=0 ORDER BY event_id')]
        for event in pending: deliver(event)
    except BaseException:
        unsubscribe();raise
    return unsubscribe


def _mount_c1_routines(app, local):
    from deploy.mimi_cli.mimi_inbox_sources import install_routine_locked
    service=app.services.get('routines_guard')
    if service is None: return lambda: None
    if service.store is not local.store or not callable(getattr(service,'subscribe_terminal',None)): raise ValueError('c1_routine_same_store_required')
    local.routine_service=service
    with local.store._lock:
        install_routine_locked(local.store.conn);local.store.conn.commit()
    def deliver_id(event):
        try: local.publish('routine',event)
        except NotificationError: pass
    def deliver(provider,job,run):
        with local.store._lock:
            ids=[str(r[0]) for r in local.store.conn.execute('SELECT event_id FROM mimi_inbox_routine_pending WHERE provider=? AND job_id=? AND run_id=?',(provider,job,run))]
        for event in ids: deliver_id(event)
    unsubscribe=service.subscribe_terminal(deliver)
    try:
        with local.store._lock:
            pending=[str(r[0]) for r in local.store.conn.execute('SELECT event_id FROM mimi_inbox_routine_pending WHERE delivered=0 ORDER BY event_id')]
        for event in pending: deliver_id(event)
    except BaseException:
        unsubscribe();raise
    return unsubscribe


def mount_c1(app, *, ownership, selector, current_identity=None):
    """Mount current C1 inbox and task source; clean up before Core closes."""
    if app.services.get('mimi_profiles') is not ownership.profiles:
        raise ValueError('application_c1_ownership_mismatch')
    current_identity = current_identity or app.services.get('ui26.identity_for')
    remote = app.services.get('notifications')
    if isinstance(remote,CombinedInbox): raise ValueError('inbox_already_mounted')
    local = C1LocalInbox(ownership,current_identity,selector)
    combined = CombinedInbox(local,remote)
    app.services['notifications'] = combined
    try:
        cleanup_tasks = _mount_c1_tasks(app,local)
        try:
            cleanup_approvals = _mount_c1_approvals(app,local)
            try: cleanup_routines = _mount_c1_routines(app,local)
            except BaseException:
                cleanup_approvals();raise
        except BaseException:
            cleanup_tasks();raise
    except BaseException:
        if remote is None: app.services.pop('notifications',None)
        else: app.services['notifications'] = remote
        raise
    def cleanup():
        cleanup_routines()
        cleanup_approvals()
        cleanup_tasks()
        if app.services.get('notifications') is combined:
            if remote is None: app.services.pop('notifications',None)
            else: app.services['notifications'] = remote
    return cleanup
