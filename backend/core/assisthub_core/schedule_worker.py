"""Trusted SCH lease runner; durable admission is supplied by the host."""
from datetime import datetime, timedelta, timezone
import json
from . import jobs, schedule_reminders as sch

class ScheduleWorker:
    def __init__(self, store, host, admission, quiet_for, *, clock=None):
        if (host.producer.store is not store or getattr(admission, 'store', None) is not store or
                getattr(admission, 'host', None) is not host or not callable(quiet_for) or
                not all(callable(getattr(admission, name, None)) for name in
                        ('admit', 'begin_effect', 'finish'))):
            raise ValueError('trusted_schedule_admission_required')
        self.store, self.host, self.admission, self.quiet_for = store, host, admission, quiet_for
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _finish(self, job, state, reason, result=None, retry_at=None):
        now = self.clock()
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                row = self.store.conn.execute('SELECT state,attempt_id,lease_until FROM jobs WHERE id=?',(job['id'],)).fetchone()
                # The caller holds the shared fence continuously from admission:
                # expiry during this critical section cannot admit a takeover.
                if row is None or row['state'] != 'leased' or row['attempt_id'] != job['attempt_id']:
                    raise jobs.StaleAttemptError('schedule_attempt_stale')
                if state == 'queued':
                    self.store.conn.execute("UPDATE jobs SET state='queued',attempt_id=NULL,lease_until=NULL,attempts=MAX(attempts-1,0),run_after=?,last_error=?,updated_at=? WHERE id=?",(retry_at.isoformat(),reason,now.isoformat(),job['id']))
                else:
                    self.store.conn.execute('UPDATE jobs SET state=?,lease_until=NULL,last_error=?,result_json=?,updated_at=? WHERE id=?',(state,reason,json.dumps(result) if result is not None else None,now.isoformat(),job['id']))
                self.store.conn.commit()
            except BaseException:
                self.store.conn.rollback(); raise
        return {'status':state,'reason':reason,'job_id':job['id']}

    def step(self):
        with self.store.notification_fence.hold():
            job = jobs.lease(self.store, sch.JOB_KIND, 60, now=self.clock())
            if job is None: return {'status':'idle'}
            try:
                decision=self.admission.admit(job['id'],job['attempt_id'])
                if (not isinstance(decision,dict) or set(decision) != {'job_id','attempt_id','disposition','selector'} or
                    decision['job_id'] != job['id'] or decision['attempt_id'] != job['attempt_id'] or
                    decision['disposition'] != 'verified_new' or
                    not isinstance(decision['selector'],str) or not decision['selector'].strip()):
                    return self._finish(job,'uncertain','trusted_binding_or_legacy_status_unavailable')
                with self.store._lock:
                    row=self.store.conn.execute('SELECT state,attempt_id,lease_until FROM jobs WHERE id=?',(job['id'],)).fetchone()
                    if row is None or row['state'] != 'leased' or row['attempt_id'] != job['attempt_id'] or datetime.fromisoformat(row['lease_until']) <= self.clock():
                        raise jobs.StaleAttemptError('schedule_attempt_stale')
                quiet = self.quiet_for(decision['selector'])
                self.admission.begin_effect(job['id'],job['attempt_id'])
                result=self.host.dispatch(decision['selector'],job['payload'],self.clock(),quiet,
                                          schedule_claim=(job['id'],job['attempt_id']))
                status=result.get('status')
                if status in ('not_due','quiet','stale','inactive','expired','enqueued','existing'):
                    self.admission.finish(job['id'],job['attempt_id'],status)
                if status in ('not_due','quiet'):
                    return self._finish(job,'queued',status,retry_at=self.clock()+timedelta(minutes=5))
                if status in ('stale','inactive','expired','enqueued','existing'):
                    return self._finish(job,'done',status,result=result)
                return self._finish(job,'uncertain','unrecognized_dispatch_result')
            except jobs.StaleAttemptError:
                raise
            except PermissionError:
                return self._finish(job,'uncertain','trusted_binding_or_legacy_status_unavailable')
            except Exception:
                # An exception may follow durable enqueue or effect; no retry.
                return self._finish(job,'uncertain','dispatch_or_binding_unknown')
