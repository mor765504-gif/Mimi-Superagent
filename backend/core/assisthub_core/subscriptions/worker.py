"""Internal local-socket worker interface. No network/model calls in transactions.

A persisted sending intent is never automatically resent after lease loss: the
external outcome is unknown. Transport success requires its durable message id.
Changes before prepare fence queued work. Already in-flight external sends cannot
be revoked; their receipts are retained without modifying a newer reminder.
"""
import json
from datetime import datetime, timezone
from .. import jobs
from ..contracts import canonical_json
from . import contracts as c, repository as r
from .reminders import JOB_KIND, eligibility, save


class ReminderService:
    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def call(self, operation, args=None):
        args = args or {}
        if operation == 'lease':
            c.fields(args, ())
            return jobs.lease(self.store, JOB_KIND, 60)
        c.require(operation in ('prepare', 'finish'), 'unknown subscription worker operation')
        c.fields(args, ('job_id', 'attempt_id') + (('result',) if operation == 'finish' else ()))
        c.integer(args.get('job_id'), 'job_id', 1)
        c.text(args.get('attempt_id'), 'attempt_id')
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                result = self._command(operation, args, self.clock())
                self.store.conn.execute('COMMIT')
                return result
            except BaseException:
                self.store.conn.execute('ROLLBACK')
                raise

    def _resolve(self, job, status, result, now):
        self.store.conn.execute('UPDATE jobs SET state=?,result_json=?,lease_until=NULL,updated_at=? WHERE id=?',
                                (status, canonical_json(result), now.isoformat(), job['id']))

    def _command(self, operation, args, now):
        conn = self.store.conn
        job = conn.execute('SELECT * FROM jobs WHERE id=? AND kind=?', (args['job_id'], JOB_KIND)).fetchone()
        if (job is None or job['state'] != 'leased' or job['attempt_id'] != args['attempt_id']
                or datetime.fromisoformat(job['lease_until']) <= now):
            raise jobs.StaleAttemptError('subscription job lease no longer held')
        payload = json.loads(job['payload_json'])
        event_key = payload['event_key']
        rem = r.reminder(conn, payload['reminder_id'])
        asset = r.asset(conn, rem['asset_id']) if rem else None
        notification = conn.execute('SELECT * FROM subscription_notifications WHERE event_key=?', (event_key,)).fetchone()
        current = (rem is not None and asset is not None and rem['status'] == 'active'
                   and rem['version'] == payload['reminder_version'] and asset['version'] == payload['source_version']
                   and rem['source_version'] == payload['source_version'])
        if operation == 'prepare':
            if notification:
                # Includes repeated prepare in the same attempt: never send twice.
                status = 'unknown' if notification['status'] == 'sending' else notification['status']
                conn.execute('UPDATE subscription_notifications SET status=?,finished_at=? WHERE event_key=?',
                             (status, now.isoformat(), event_key))
                if current:
                    conn.execute('UPDATE subscription_reminders SET next_notification=NULL WHERE reminder_id=?', (rem['reminder_id'],))
                self._resolve(job, 'uncertain' if status == 'unknown' else 'done', {'status': status}, now)
                return {'send': False, 'reason': status}
            due, reason, balance = eligibility(conn, asset, rem, now) if current else (None, 'stale_version', None)
            if not current or reason or rem['next_notification'] is None or datetime.fromisoformat(rem['next_notification']) > now:
                if current and reason:
                    rem.update(status='blocked', next_notification=None, version=rem['version']+1, updated_at=now.isoformat())
                    save(conn, rem)
                self._resolve(job, 'done', {'status': 'skipped', 'reason': reason or 'not_due'}, now)
                return {'send': False, 'reason': reason or 'not_due'}
            conn.execute('INSERT INTO subscription_notifications '
                         '(event_key,reminder_id,reminder_version,source_version,job_id,attempt_id,status,prepared_at) '
                         "VALUES (?,?,?,?,?,?,'sending',?)", (event_key, rem['reminder_id'], rem['version'], asset['version'],
                                                            job['id'], job['attempt_id'], now.isoformat()))
            return {'send': True, 'notification': dict(event_key=event_key, reminder=rem, asset=asset, balance=balance)}
        c.require(notification is not None and notification['status'] == 'sending'
                  and notification['attempt_id'] == job['attempt_id'], 'no matching prepared notification')
        result = args.get('result')
        status = result.get('status') if isinstance(result, dict) else None
        message_id = result.get('message_id') if isinstance(result, dict) else None
        if status not in ('sent', 'failed', 'unknown'):
            status = 'unknown'
        if status == 'sent' and not (isinstance(message_id, str) and message_id.strip()):
            status = 'unknown'
        message_id = message_id.strip() if status == 'sent' else None
        conn.execute('UPDATE subscription_notifications SET status=?,message_id=?,finished_at=? WHERE event_key=?',
                     (status, message_id, now.isoformat(), event_key))
        if current:
            conn.execute('UPDATE subscription_reminders SET last_notification=CASE WHEN ?=\'sent\' THEN ? ELSE last_notification END, '
                         'next_notification=NULL WHERE reminder_id=?', (status, now.isoformat(), rem['reminder_id']))
        self._resolve(job, {'sent': 'done', 'failed': 'failed', 'unknown': 'uncertain'}[status], {'status': status, 'message_id': message_id}, now)
        return {'status': status, 'message_id': message_id}
