import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core import schedule_reminders as reminders
from adapters.notify.outbox import WecomOutboxNotifier, validate_message


def instant(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


class Journal:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.execute('CREATE TABLE IF NOT EXISTS delivery (key TEXT PRIMARY KEY, state TEXT, outbox_id TEXT)')
        self.conn.commit()

    def reserve(self, key):
        cur = self.conn.execute("INSERT OR IGNORE INTO delivery VALUES (?, 'UNKNOWN', NULL)", (key,))
        self.conn.commit()
        return cur.rowcount == 1

    def record_enqueued(self, key, outbox_id):
        self.conn.execute("UPDATE delivery SET state='ENQUEUED', outbox_id=? WHERE key=?", (outbox_id, key))
        self.conn.commit()

    def query(self, key):
        row = self.conn.execute('SELECT state,outbox_id FROM delivery WHERE key=?', (key,)).fetchone()
        return dict(state=row[0], outbox_id=row[1]) if row else None


class FakeNotifier:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def send_markdown(self, content, **kwargs):
        self.calls.append((content, kwargs))
        if self.fail:
            raise RuntimeError('ambiguous producer outcome')
        return 'outbox-id'


class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''CREATE TABLE events (event_id TEXT PRIMARY KEY, version INTEGER, status TEXT, starts_at TEXT, title TEXT, ends_at TEXT);
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT, dedupe_key TEXT UNIQUE, input_version TEXT,
          payload_json TEXT, state TEXT, max_attempts INTEGER, run_after TEXT, updated_at TEXT);''')
        self.db.execute("INSERT INTO events VALUES ('e',1,'confirmed','2026-10-30T02:00:00+00:00','meeting','2026-10-30T03:00:00+00:00')")
        self.now = instant('2026-10-30T01:30:00+00:00')
        self.journal_path = str(Path(self.tmp.name) / 'journal.sqlite')
        self.journal = Journal(self.journal_path)
        self.addCleanup(self.journal.conn.close)
        self.notifier = FakeNotifier()

    def queue(self, version=1, advance=3600, channel='owner'):
        return reminders.queue_reminder(self.db, 'e', version, advance, channel, self.now)

    def payload(self, key):
        return json.loads(self.db.execute('SELECT payload_json FROM jobs WHERE dedupe_key=?', (key,)).fetchone()[0])

    def dispatch(self, payload, now=None, quiet=None):
        return reminders.dispatch_reminder(self.db, payload, now or self.now, self.journal, self.notifier, quiet)

    def test_key_queue_and_outbox_contract(self):
        item = self.queue()
        self.assertEqual(item['status'], 'queued')
        self.assertEqual(item['due_at'], '2026-10-30T01:00:00+00:00')
        self.assertEqual(self.queue()['status'], 'existing')
        self.assertNotEqual(item['key'], self.queue(advance=1800)['key'])
        self.assertNotEqual(item['key'], self.queue(channel='chat:other')['key'])
        result = self.dispatch(self.payload(item['key']))
        self.assertEqual(result['status'], 'enqueued')
        self.assertEqual(self.notifier.calls[0][1], {'to': 'owner', 'dedupe_key': item['key'], 'sensitive': True})
        self.assertEqual(self.dispatch(self.payload(item['key']))['status'], 'existing')
        self.assertEqual(len(self.notifier.calls), 1)

    def test_cancel_and_reschedule_invalidate_old_jobs(self):
        old = self.queue()['key']
        self.db.execute("UPDATE events SET version=2, starts_at='2026-10-30T03:00:00+00:00', ends_at='2026-10-30T04:00:00+00:00' WHERE event_id='e'")
        self.assertEqual(self.dispatch(self.payload(old))['status'], 'stale')
        self.assertEqual(self.queue(version=1)['status'], 'stale')
        new = self.queue(version=2)['key']
        self.assertNotEqual(old, new)
        self.assertEqual(self.dispatch(self.payload(new))['status'], 'not_due')
        self.db.execute("UPDATE events SET version=3, status='cancelled' WHERE event_id='e'")
        self.assertEqual(self.dispatch(self.payload(new), instant('2026-10-30T02:30:00+00:00'))['status'], 'stale')
        self.assertEqual(self.queue(version=3)['status'], 'inactive')
        self.assertEqual(self.notifier.calls, [])

    def test_restart_and_ambiguous_outcome_never_resend(self):
        key = self.queue()['key']
        payload = self.payload(key)
        failing = FakeNotifier(fail=True)
        with self.assertRaises(RuntimeError):
            reminders.dispatch_reminder(self.db, payload, self.now, self.journal, failing)
        self.journal.conn.close()
        self.journal = Journal(self.journal_path)
        self.assertEqual(reminders.query_reminder(self.journal, key)['state'], 'UNKNOWN')
        self.assertEqual(self.dispatch(payload)['delivery']['state'], 'UNKNOWN')
        self.assertEqual(self.notifier.calls, [])

    def test_quiet_overnight_and_expiry(self):
        key = self.queue()['key']
        payload = self.payload(key)
        quiet = ('22:00', '10:00', 'Asia/Shanghai')
        self.assertEqual(self.dispatch(payload, quiet=quiet)['status'], 'quiet')
        self.assertIsNone(reminders.query_reminder(self.journal, key))
        self.assertEqual(self.dispatch(payload, instant('2026-10-30T03:00:00+00:00'), quiet)['status'], 'expired')
        self.assertEqual(self.notifier.calls, [])

    def test_zero_advance_can_fire_at_start(self):
        key = self.queue(advance=0)['key']
        self.assertEqual(self.dispatch(self.payload(key), instant('2026-10-30T02:00:00+00:00'))['status'], 'enqueued')

    def test_validation_and_tampering(self):
        with self.assertRaises(ValueError):
            self.queue(version=True)
        with self.assertRaises(ValueError):
            self.queue(channel='chat:')
        key = self.queue()['key']
        payload = self.payload(key)
        payload['channel'] = 'chat:other'
        with self.assertRaises(ValueError):
            self.dispatch(payload)
        self.assertEqual(self.notifier.calls, [])

    def test_long_title_fits_real_outbox_and_preserves_event(self):
        title = '长' * 4000
        self.db.execute("UPDATE events SET title=? WHERE event_id='e'", (title,))
        key = self.queue()['key']
        notifier = WecomOutboxNotifier(Path(self.tmp.name) / 'outbox')
        result = reminders.dispatch_reminder(self.db, self.payload(key), self.now, self.journal, notifier)
        message = json.loads((notifier.spool_dir / 'new' / (result['outbox_id'] + '.json')).read_text())
        validate_message(message)
        self.assertEqual(len(message['body']['content']), 4000)
        self.assertIn('截断', message['body']['content'])
        self.assertIn(key, message['body']['content'])
        self.assertEqual(message['body']['content'], reminders._outgoing_body(title, instant('2026-10-30T02:00:00+00:00'), key, 'owner'))
        self.assertEqual(self.db.execute("SELECT title FROM events WHERE event_id='e'").fetchone()[0], title)
        self.assertEqual(self.dispatch(self.payload(key))['status'], 'existing')
        self.assertEqual(self.notifier.calls, [])

    def test_invalid_payload_rejected_before_reservation(self):
        for channel in ('chat:', 'chat: trailing ', 'chat:' + 'x' * 1100000):
            with self.subTest(channel=channel[:20]):
                key = reminders.reminder_key('e', 1, 3600, channel)
                payload = dict(event_id='e', version=1, advance_seconds=3600, channel=channel, key=key)
                with self.assertRaises(ValueError):
                    self.dispatch(payload)
                self.assertIsNone(self.journal.query(key))
                self.assertEqual(self.notifier.calls, [])

    def test_invalid_title_rejected_before_reservation(self):
        key = self.queue()['key']
        self.db.execute("UPDATE events SET title=NULL WHERE event_id='e'")
        with self.assertRaises(ValueError):
            self.dispatch(self.payload(key))
        self.assertIsNone(self.journal.query(key))
        self.assertEqual(self.notifier.calls, [])


if __name__ == '__main__':
    unittest.main()
