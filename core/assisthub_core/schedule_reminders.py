"""SCH03 reminder port, independent of host wiring and the notification producer.

queue_reminder uses the existing jobs table in the caller's transaction. A host
leases due jobs and calls dispatch_reminder. The journal must durably and
atomically reserve a key *before* returning NEW; any existing reservation is
never sent again, including after a crash. query_reminder only reads journal.
D-D01 must enforce current authorization and event validity at the final send
boundary; the checks here alone cannot fence a concurrent cancel/reschedule.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone, time
from typing import Protocol
from zoneinfo import ZoneInfo

from .contracts import CONTRACT_VERSION, canonical_json

JOB_KIND = 'schedule_reminder'
OUTBOX_CONTENT_LIMIT = 4000
OUTBOX_ENVELOPE_LIMIT = 1024 * 1024


def _validate_destination(channel: str) -> None:
    if not (channel == 'owner' or (channel.startswith('chat:') and channel[5:].strip() and channel[5:] == channel[5:].strip())):
        raise ValueError('invalid notification destination')


def _outgoing_body(title: str, starts: datetime, key: str, channel: str) -> str:
    """Build a bounded body and validate the payload fields known to this port.

    The reference is the stable reminder key, which identifies the original job.
    Producer-specific source and release bindings still require host validation.
    """
    if not isinstance(title, str):
        raise ValueError('event title must be a string')
    prefix, suffix = '日程提醒：', '（' + starts.isoformat() + '）'
    body = prefix + title + suffix
    if len(body) > OUTBOX_CONTENT_LIMIT:
        marker = '…（标题已截断；日程提醒引用：' + key + '）'
        body = prefix + title[:OUTBOX_CONTENT_LIMIT - len(prefix) - len(suffix) - len(marker)] + marker + suffix
    # Test the minimum standard outbox envelope, including JSON escaping and UTF-8.
    # A configured producer may add fields or a longer source; only it knows those.
    sample = {'v': 1, 'id': '00000000-0000-0000-0000-000000000000',
              'created_at': '2000-01-01T00:00:00.000000+00:00', 'kind': 'markdown',
              'to': channel, 'dedupe_key': key, 'body': {'content': body},
              'source': 'assisthub', 'sensitive': True}
    if len(json.dumps(sample, ensure_ascii=False, allow_nan=False).encode('utf-8')) > OUTBOX_ENVELOPE_LIMIT:
        raise ValueError('notification payload exceeds outbox envelope limit')
    return body


class Journal(Protocol):
    def reserve(self, key: str) -> bool:
        """Atomically persist an UNKNOWN reservation; true only on first insert."""
        ...

    def record_enqueued(self, key: str, outbox_id: str) -> None:
        """Persist producer receipt; it is not a delivery ACK."""
        ...

    def query(self, key: str) -> dict | None:
        """Return durable state, including UNKNOWN, or None if never reserved."""
        ...


class Notifier(Protocol):
    def send_markdown(self, content: str, *, to: str = 'owner',
                      dedupe_key: str | None = None, after: str | None = None,
                      sensitive: bool = False) -> str: ...


def _instant(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError('timestamp must include offset')
    return dt.astimezone(timezone.utc)


def reminder_key(event_id: str, version: int, advance_seconds: int, channel: str) -> str:
    if not isinstance(event_id, str) or not event_id or not isinstance(channel, str) or not channel:
        raise ValueError('event_id and channel must be nonempty strings')
    if type(version) is not int or version < 1 or type(advance_seconds) is not int or advance_seconds < 0:
        raise ValueError('version and advance_seconds must be valid integers')
    raw = json.dumps([event_id, version, advance_seconds, channel], ensure_ascii=False, separators=(',', ':'))
    return 'schedule:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()


def queue_reminder(conn, event_id: str, version: int, advance_seconds: int, channel: str, now: datetime) -> dict:
    """Insert idempotent job for a confirmed SCH02 event; caller commits transaction.

    channel is the Notifier `to` destination (owner or chat:<id>). Return values
    are queued, existing, stale, not_found, or inactive. No network I/O.
    """
    key = reminder_key(event_id, version, advance_seconds, channel)
    _validate_destination(channel)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must include offset')
    row = conn.execute('SELECT version,status,starts_at FROM events WHERE event_id=?', (event_id,)).fetchone()
    if row is None:
        return {'status': 'not_found', 'key': key}
    if row[0] != version:
        return {'status': 'stale', 'key': key}
    if row[1] != 'confirmed':
        return {'status': 'inactive', 'key': key}
    due = _instant(row[2]) - timedelta(seconds=advance_seconds)
    payload = {'event_id': event_id, 'version': version, 'advance_seconds': advance_seconds,
               'channel': channel, 'key': key}
    cur = conn.execute("INSERT OR IGNORE INTO jobs (kind,dedupe_key,input_version,payload_json,state,max_attempts,run_after,updated_at) VALUES (?,?,?,?,'queued',5,?,?)",
                       (JOB_KIND, key, CONTRACT_VERSION, canonical_json(payload), due.isoformat(), now.astimezone(timezone.utc).isoformat()))
    return {'status': 'queued' if cur.rowcount else 'existing', 'key': key, 'due_at': due.isoformat()}


def _quiet(now: datetime, quiet_hours: tuple[str, str, str] | None) -> bool:
    """Local wall-clock interval [start,end), including overnight and DST folds.

    Equal endpoints mean no quiet interval. Host retries deferred jobs; no send
    happens after the event ends if quiet hours cover the remaining time.
    """
    if quiet_hours is None:
        return False
    start, end, zone = quiet_hours
    a, b = time.fromisoformat(start), time.fromisoformat(end)
    if a.tzinfo is not None or b.tzinfo is not None:
        raise ValueError('quiet hours must be local wall times')
    local = now.astimezone(ZoneInfo(zone)).time()
    return (a <= local < b) if a < b else ((local >= a or local < b) if a > b else False)


def query_reminder(journal: Journal, key: str) -> dict | None:
    """Read only; UNKNOWN is never converted into a retry."""
    return journal.query(key)


def dispatch_reminder(conn, payload: dict, now: datetime, journal: Journal, notifier: Notifier,
                      quiet_hours: tuple[str, str, str] | None = None) -> dict:
    """Process a due job. NEW reservation must be committed before notifier call.

    Returns not_due, stale, inactive, expired, quiet, unknown/existing or
    enqueued. An exception from the producer leaves the reservation UNKNOWN.
    The caller must not automatically resend an existing reservation.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must include offset')
    key = reminder_key(payload['event_id'], payload['version'], payload['advance_seconds'], payload['channel'])
    if payload.get('key') != key:
        raise ValueError('reminder key mismatch')
    _validate_destination(payload['channel'])
    previous = journal.query(key)
    if previous is not None:
        return {'status': 'existing', 'key': key, 'delivery': previous}
    row = conn.execute('SELECT version,status,starts_at,title,ends_at FROM events WHERE event_id=?', (payload['event_id'],)).fetchone()
    if row is None or row[0] != payload['version']:
        return {'status': 'stale', 'key': key}
    if row[1] != 'confirmed':
        return {'status': 'inactive', 'key': key}
    starts = _instant(row[2])
    now_utc = now.astimezone(timezone.utc)
    if now_utc < starts - timedelta(seconds=payload['advance_seconds']):
        return {'status': 'not_due', 'key': key}
    if now_utc >= _instant(row[4]):
        return {'status': 'expired', 'key': key}
    if _quiet(now, quiet_hours):
        return {'status': 'quiet', 'key': key}
    content = _outgoing_body(row[3], starts, key, payload['channel'])
    if not journal.reserve(key):
        return {'status': 'existing', 'key': key, 'delivery': journal.query(key)}
    outbox_id = notifier.send_markdown(content,
                                       to=payload['channel'], dedupe_key=key, sensitive=True)
    journal.record_enqueued(key, outbox_id)
    return {'status': 'enqueued', 'key': key, 'outbox_id': outbox_id}
