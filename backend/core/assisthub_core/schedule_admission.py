"""Host-only durable admission for the existing scheduler and Core writer."""
import json
import threading
from datetime import datetime, timezone
from . import jobs, schedule_reminders as sch
from adapters.notify.ui26_notifications import scope


class ScheduleAdmission:
    def __init__(self, store, host, *, clock=None):
        if host.producer.store is not store or host.bindings.fence is not store.notification_fence:
            raise ValueError('trusted_schedule_host_required')
        self.store, self.host = store, host
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._effect_local = threading.local()

    def _capture(self, selector, payload):
        with self.host.bindings.session_context(selector) as current:
            if current is None: raise PermissionError('native_unavailable')
            source, binding = current
            projection = source.current()
            identity = self.host.identity_for(selector)
            principal, profile = scope(identity)
            if (projection is None or projection.binding != binding or binding.principal != principal
                or source.native_profile() != profile or getattr(projection.authority, 'active', None) is not True
                or getattr(projection.authority, 'principal', None) != principal):
                raise PermissionError('native_authority_unavailable')
            if not self.host.producer.service.sources.can_read(identity, payload['event_id']):
                raise PermissionError('event_read_denied')
            channel_id = self.host.channel_for(binding, payload)
            channel = self.host.producer.service.bindings.resolve(identity, channel_id)
            if channel['to'] != payload['channel']: raise PermissionError('channel_mismatch')
            entry=self.host.bindings._entries.get(selector)
            task=entry[0].get('task') if entry else None
            if not isinstance(task,str) or not task.strip(): raise PermissionError('native_task_unavailable')
            return (selector,binding.customer,binding.principal,binding.session,binding.generation,payload['channel'],channel_id,task)

    def queue(self, selector, event_id, version, advance_seconds, channel, now):
        key = sch.reminder_key(event_id,version,advance_seconds,channel)
        payload = dict(event_id=event_id,version=version,advance_seconds=advance_seconds,channel=channel,key=key)
        with self.store.notification_fence.hold():
            native = self._capture(selector,payload)
            with self.store._lock:
                c=self.store.conn; c.execute('BEGIN IMMEDIATE')
                try:
                    result=sch.queue_reminder(c,event_id,version,advance_seconds,channel,now)
                    if result['status']=='queued':
                        job=c.execute('SELECT id FROM jobs WHERE dedupe_key=?',(key,)).fetchone()
                        c.execute("INSERT INTO schedule_native_admissions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'new',NULL)",
                                  (job['id'],key,event_id,version,*native))
                        result['job_id']=job['id']
                    elif result['status']=='existing':
                        row=c.execute('SELECT * FROM schedule_native_admissions WHERE reminder_key=?',(key,)).fetchone()
                        if row and tuple(row[k] for k in ('selector','customer','principal','session','generation','channel','channel_id','native_task')) != native:
                            raise PermissionError('schedule_existing_binding_mismatch')
                        result['status']='existing' if row else 'unknown_legacy'
                    c.commit(); return result
                except BaseException:
                    c.rollback(); raise

    def _read(self, job_id, attempt_id):
        with self.store._lock:
            row=self.store.conn.execute('SELECT j.state AS job_state,j.attempt_id AS lease_attempt,j.lease_until,j.payload_json,b.* FROM jobs j LEFT JOIN schedule_native_admissions b ON b.job_id=j.id WHERE j.id=? AND j.kind=?',(job_id,sch.JOB_KIND)).fetchone()
        if row is None or row['job_state']!='leased' or row['lease_attempt']!=attempt_id or not row['lease_until'] or datetime.fromisoformat(row['lease_until'])<=self.clock():
            raise jobs.StaleAttemptError('schedule_attempt_stale')
        if row['job_id'] is None or row['state']!='new': raise PermissionError('trusted_binding_or_legacy_status_unavailable')
        payload=json.loads(row['payload_json'])
        if (payload['key']!=row['reminder_key'] or payload['event_id']!=row['event_id'] or payload['version']!=row['event_version'] or payload['channel']!=row['channel'] or sch.reminder_key(payload['event_id'],payload['version'],payload['advance_seconds'],payload['channel'])!=payload['key']):
            raise PermissionError('schedule_payload_changed')
        native=self._capture(row['selector'],payload)
        if native != tuple(row[k] for k in ('selector','customer','principal','session','generation','channel','channel_id','native_task')):
            raise PermissionError('schedule_native_changed')
        with self.store._lock:
            event=self.store.conn.execute('SELECT version,status FROM events WHERE event_id=?',(row['event_id'],)).fetchone()
        if not event or event['version']!=row['event_version'] or event['status']!='confirmed':
            raise PermissionError('schedule_event_changed')
        return row

    def _require_fence(self):
        if getattr(self.store.notification_fence._local, 'fd', None) is None:
            raise PermissionError('schedule_effect_fence_required')

    def admit(self, job_id, attempt_id):
        self._require_fence()
        with self.store.notification_fence.hold():
            row=self._read(job_id,attempt_id)
            return dict(job_id=job_id,attempt_id=attempt_id,disposition='verified_new',selector=row['selector'])

    def begin_effect(self, job_id, attempt_id):
        self._require_fence()
        with self.store.notification_fence.hold():
            admitted=self._read(job_id,attempt_id)
            expected_scope=scope(self.host.identity_for(admitted['selector']))
            with self.store._lock:
                c=self.store.conn; c.execute('BEGIN IMMEDIATE')
                try:
                    row=c.execute("SELECT state,attempt_id,lease_until FROM jobs WHERE id=?",(job_id,)).fetchone()
                    if not row or row['state']!='leased' or row['attempt_id']!=attempt_id or datetime.fromisoformat(row['lease_until'])<=self.clock(): raise jobs.StaleAttemptError('schedule_attempt_stale')
                    cur=c.execute("UPDATE schedule_native_admissions SET state='dispatch_started',attempt_id=? WHERE job_id=? AND state='new'",(attempt_id,job_id))
                    if cur.rowcount!=1: raise PermissionError('schedule_already_claimed')
                    c.commit()
                    self._effect_local.claim=(self.store.notification_fence._local.token,job_id,attempt_id)
                    self._effect_local.scope=expected_scope
                except BaseException: c.rollback(); raise

    def verify_current(self, job_id, attempt_id, payload, native_binding, identity):
        self._require_fence()
        claim=getattr(self._effect_local,'claim',None)
        token=getattr(self.store.notification_fence._local,'token',None)
        if claim is None or token is None or claim != (token,job_id,attempt_id):
            raise PermissionError('schedule_claim_not_continuous')
        # Resolve the current native session, principal, visibility and channel
        # while the same fence remains held. The transaction below rechecks DB.
        native=self._capture(native_binding[0],payload)
        if tuple(native[:5]) != tuple(native_binding) or scope(identity) != scope(self.host.identity_for(native[0])):
            raise PermissionError('schedule_native_changed')

    def verify_reservation_locked(self, job_id, attempt_id, payload, native_binding, identity, channel_id, reference, target):
        from .schedule_notification import ref_for
        self._require_fence()
        claim=getattr(self._effect_local,'claim',None)
        if claim is None or claim != (getattr(self.store.notification_fence._local,'token',None),job_id,attempt_id):
            raise PermissionError('schedule_claim_not_continuous')
        row=self.store.conn.execute('SELECT j.kind,j.state AS job_state,j.attempt_id AS lease_attempt,j.lease_until,j.payload_json,b.* FROM jobs j LEFT JOIN schedule_native_admissions b ON b.job_id=j.id WHERE j.id=?',(job_id,)).fetchone()
        if (row is None or row['kind']!=sch.JOB_KIND or row['job_state']!='leased' or
                row['lease_attempt']!=attempt_id or not row['lease_until'] or
                datetime.fromisoformat(row['lease_until'])<=self.clock() or row['job_id'] is None or
                row['state']!='dispatch_started' or row['attempt_id']!=attempt_id):
            raise PermissionError('schedule_admission_not_current')
        stored=json.loads(row['payload_json'])
        if (stored!=payload or stored.get('key')!=row['reminder_key'] or
                sch.reminder_key(stored['event_id'],stored['version'],stored['advance_seconds'],stored['channel'])!=row['reminder_key'] or
                stored['event_id']!=row['event_id'] or stored['version']!=row['event_version'] or
                stored['channel']!=row['channel'] or channel_id!=row['channel_id'] or target!=row['channel'] or
                reference!=ref_for(row['event_id'],row['event_version'],row['reminder_key']) or
                tuple(native_binding)!=(row['selector'],row['customer'],row['principal'],row['session'],row['generation']) or
                scope(identity)!=getattr(self._effect_local,'scope',None) or scope(identity)[0]!=row['principal']):
            raise PermissionError('schedule_admission_mismatch')
        event=self.store.conn.execute('SELECT version,status FROM events WHERE event_id=?',(row['event_id'],)).fetchone()
        if not event or event['version']!=row['event_version'] or event['status']!='confirmed':
            raise PermissionError('schedule_event_changed')

    def finish(self, job_id, attempt_id, status):
        self._require_fence()
        if status not in ('not_due','quiet','stale','inactive','expired','enqueued','existing'):
            raise ValueError('schedule_result_unknown')
        state='reserved' if status in ('enqueued','existing') else 'new'
        with self.store.notification_fence.hold():
            with self.store._lock:
                c=self.store.conn
                cur=c.execute("UPDATE schedule_native_admissions SET state=?,attempt_id=? WHERE job_id=? AND state='dispatch_started' AND attempt_id=?",(state,attempt_id if state=='reserved' else None,job_id,attempt_id))
                if cur.rowcount!=1: raise PermissionError('schedule_claim_changed')
                self._effect_local.claim=None
                self._effect_local.scope=None
