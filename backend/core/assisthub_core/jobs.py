"""Work queue with short leases and attempt fencing, built on the Store's
single writer connection.

stdlib only, Python >= 3.9.
"""
import json
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from . import contracts as c


class JobError(Exception):
    pass


class StaleAttemptError(JobError):
    """Raised when complete()/fail() is called with an attempt_id that no
    longer owns the job's current lease (expired and re-leased, or already
    resolved)."""


class NotFoundError(JobError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


def enqueue(store, kind, payload, dedupe_key=None, run_after=None, max_attempts=5):
    run_after_iso = _iso(run_after) if run_after is not None else _iso(_now())
    now = _iso(_now())
    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            if dedupe_key is not None:
                existing = store.conn.execute(
                    "SELECT id FROM jobs WHERE dedupe_key=?", (dedupe_key,)
                ).fetchone()
                if existing is not None:
                    store.conn.execute("COMMIT")
                    return existing["id"]
            cur = store.conn.execute(
                "INSERT INTO jobs (kind, dedupe_key, input_version, payload_json, "
                "state, attempt_id, attempts, max_attempts, lease_until, run_after, "
                "last_error, result_json, updated_at) VALUES "
                "(?,?,?,?, 'queued', NULL, 0, ?, NULL, ?, NULL, NULL, ?)",
                (kind, dedupe_key, c.CONTRACT_VERSION, json.dumps(payload),
                 max_attempts, run_after_iso, now),
            )
            job_id = cur.lastrowid
            store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
    return job_id


def _row_to_job(row):
    return {
        "id": row["id"],
        "kind": row["kind"],
        "dedupe_key": row["dedupe_key"],
        "payload": json.loads(row["payload_json"]),
        "state": row["state"],
        "attempt_id": row["attempt_id"],
        "attempts": row["attempts"],
        "max_attempts": row["max_attempts"],
        "lease_until": row["lease_until"],
        "run_after": row["run_after"],
        "last_error": row["last_error"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
    }


def _lease_unfenced(store, kind, lease_seconds, now=None):
    now_dt = _now() if now is None else now
    now_iso = _iso(now_dt)
    lease_until = _iso(now_dt + timedelta(seconds=lease_seconds))
    attempt_id = str(uuid.uuid4())

    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            row = store.conn.execute(
                "SELECT * FROM jobs WHERE kind=? AND run_after<=? AND "
                "(state='queued' OR (state='leased' AND lease_until<?)) "
                "ORDER BY id LIMIT 1",
                (kind, now_iso, now_iso),
            ).fetchone()
            if row is None:
                store.conn.execute("COMMIT")
                return None

            store.conn.execute(
                "UPDATE jobs SET state='leased', attempt_id=?, attempts=attempts+1, "
                "lease_until=?, updated_at=? WHERE id=?",
                (attempt_id, lease_until, now_iso, row["id"]),
            )
            updated = store.conn.execute(
                "SELECT * FROM jobs WHERE id=?", (row["id"],)
            ).fetchone()
            store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
    return _row_to_job(updated)


def lease(store, kind, lease_seconds, now=None):
    now_dt = _now() if now is None else now
    if kind != 'schedule_reminder':
        return _lease_unfenced(store, kind, lease_seconds, now=now_dt)
    if getattr(store.notification_fence._local, 'fd', None) is None:
        raise PermissionError('schedule_lease_requires_effect_fence')
    with store.notification_fence.hold():
        now_iso = _iso(now_dt)
        with store._lock:
            store.conn.execute("UPDATE jobs SET state='uncertain',lease_until=NULL,last_error='schedule_dispatch_outcome_unknown',updated_at=? WHERE kind='schedule_reminder' AND (state='queued' OR (state='leased' AND lease_until<=?)) AND id IN (SELECT job_id FROM schedule_native_admissions WHERE state IN ('dispatch_started','reserved'))", (now_iso, now_iso))
        return _lease_unfenced(store, kind, lease_seconds, now=now_dt)


def _complete_unfenced(store, job_id, attempt_id, result):
    now = _iso(_now())
    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = store.conn.execute(
                "UPDATE jobs SET state='done', result_json=?, lease_until=NULL, "
                "updated_at=? WHERE id=? AND attempt_id=? AND state='leased'",
                (json.dumps(result), now, job_id, attempt_id),
            )
            changed = cur.rowcount
            store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
    if changed == 0:
        _raise_complete_error(store, job_id)


def _fail_unfenced(store, job_id, attempt_id, error, run_after=None):
    now_dt = _now()
    now = _iso(now_dt)
    next_run_after = _iso(run_after) if run_after is not None else now
    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            row = store.conn.execute(
                "SELECT * FROM jobs WHERE id=? AND attempt_id=? AND state='leased'",
                (job_id, attempt_id),
            ).fetchone()
            if row is None:
                store.conn.execute("COMMIT")
                row = None
            else:
                attempts = row["attempts"]
                if attempts >= row["max_attempts"]:
                    store.conn.execute(
                        "UPDATE jobs SET state='failed', last_error=?, "
                        "lease_until=NULL, updated_at=? WHERE id=?",
                        (error, now, job_id),
                    )
                else:
                    store.conn.execute(
                        "UPDATE jobs SET state='queued', attempt_id=NULL, "
                        "lease_until=NULL, run_after=?, last_error=?, updated_at=? "
                        "WHERE id=?",
                        (next_run_after, error, now, job_id),
                    )
                store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
    if row is None:
        _raise_fail_error(store, job_id)


def _raise_complete_error(store, job_id):
    row = store.conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise NotFoundError("job %r not found" % job_id)
    raise StaleAttemptError(
        "job %r attempt no longer holds the lease (state=%s)" % (job_id, row["state"])
    )


def _raise_fail_error(store, job_id):
    row = store.conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise NotFoundError("job %r not found" % job_id)
    raise StaleAttemptError(
        "job %r attempt no longer holds the lease (state=%s)" % (job_id, row["state"])
    )


def _job_effect_fence(store, job_id):
    with store._lock:
        row = store.conn.execute('SELECT kind FROM jobs WHERE id=?', (job_id,)).fetchone()
    return store.notification_fence.hold() if row and row['kind'] == 'schedule_reminder' else nullcontext()


def complete(store, job_id, attempt_id, result):
    with _job_effect_fence(store, job_id):
        return _complete_unfenced(store, job_id, attempt_id, result)


def fail(store, job_id, attempt_id, error, run_after=None):
    with _job_effect_fence(store, job_id):
        return _fail_unfenced(store, job_id, attempt_id, error, run_after)
