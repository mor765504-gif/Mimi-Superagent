"""PgStore + migration against real PostgreSQL in a throwaway schema.

Skipped unless OPS_TEST_DATABASE_URL is set. Uses the direct (non-pooler)
endpoint so session settings never leak into pooled connections.
"""
import os
import secrets
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops import collect  # noqa: E402
from assisthub_ops.checks import Health  # noqa: E402
from assisthub_ops.probe import run_cycle  # noqa: E402

URL = os.environ.get('OPS_TEST_DATABASE_URL')
MIGRATIONS = sorted((Path(__file__).resolve().parents[1] / 'migrations').glob('*.sql'))


def direct_url(url):
    return url.replace('-pooler.', '.', 1) if url else url


class FakeTelegram:
    configured = True

    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True, None


@unittest.skipUnless(URL, 'OPS_TEST_DATABASE_URL not set')
class PgStoreTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from assisthub_ops.store import PgStore
        self.schema = 'ops_it_' + secrets.token_hex(4)
        self.conn = psycopg.connect(direct_url(URL), row_factory=dict_row, autocommit=True)
        self.conn.execute(f'CREATE SCHEMA {self.schema}')
        self.conn.execute(f'SET search_path TO {self.schema}, public')
        for migration in MIGRATIONS:
            self.conn.execute(migration.read_text())
        self.store = PgStore(self.conn)

    def tearDown(self):
        self.conn.execute('RESET search_path')
        self.conn.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.conn.close()

    def test_seeded_registry(self):
        components = {c['component_id']: c for c in self.store.components()}
        self.assertEqual(len(components), 11)
        self.assertEqual(components['ra-monitor']['desired_state'], 'maintenance')
        self.assertEqual(components['attendance-watcher']['depends_on'], ['moodle-full-sync'])
        self.assertIn('vnc.html', components['moodle-full-sync']['expectations']['action_hint'])

    def test_login_outage_cycle_end_to_end(self):
        t0 = datetime.now(timezone.utc).replace(microsecond=0)
        tg = FakeTelegram()
        bad = [Health('moodle-full-sync', 'failed', 'login_required', 'Moodle login expired', user_action=True),
               Health('attendance-watcher', 'failed', 'login_required', 'paused', user_action=True)]
        for minute in range(0, 6):
            run_cycle(self.store, bad, tg, t0 + timedelta(minutes=minute))
        self.assertEqual(len(tg.sent), 1)
        self.assertIn('vnc.html', tg.sent[0])
        rows = self.conn.execute("SELECT component_id, inhibited, notified_at FROM ops_incidents WHERE status='open' ORDER BY component_id").fetchall()
        self.assertEqual([(r['component_id'], r['inhibited'], r['notified_at'] is not None) for r in rows],
                         [('attendance-watcher', True, False), ('moodle-full-sync', False, True)])
        good = [Health('moodle-full-sync', 'healthy', 'synced', 'ok'), Health('attendance-watcher', 'healthy', 'scanning', 'ok')]
        for minute in range(6, 10):
            run_cycle(self.store, good, tg, t0 + timedelta(minutes=minute))
        self.assertEqual(len(tg.sent), 2)
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM ops_incidents WHERE status='open'").fetchone()['n'], 0)
        transitions = self.conn.execute("SELECT to_health FROM ops_health_transitions WHERE component_id='moodle-full-sync' ORDER BY id").fetchall()
        self.assertEqual([t['to_health'] for t in transitions], ['failed', 'healthy'])

    def test_single_open_incident_and_expiry_view(self):
        now = datetime.now(timezone.utc)
        row = {'component_id': 'host', 'status': 'open', 'severity': 'warning', 'reason_code': 'disk_high', 'summary': 's',
               'user_action': False, 'inhibited': False, 'opened_at': now, 'last_seen_at': now, 'notify_pending': True, 'evidence': {'x': now}}
        self.store.insert_incident(row)
        self.store.insert_incident(row)
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM ops_incidents WHERE component_id='host'").fetchone()['n'], 1)
        self.store.upsert_current({'component_id': 'host', 'health': 'healthy', 'reason_code': 'ok', 'summary': 'ok', 'detail': {},
                                   'user_action': False, 'since': now, 'observed_at': now - timedelta(minutes=10),
                                   'valid_until': now - timedelta(minutes=7), 'probe_version': 't'})
        view = {r['component_id']: r for r in self.store.health_view()}
        self.assertEqual((view['host']['health'], view['host']['reason_code']), ('unknown', 'observation_expired'))
        self.assertEqual((view['whatsapp-collector']['health'], view['whatsapp-collector']['reason_code']), ('unknown', 'never_observed'))
        with self.assertRaises(ValueError):
            self.store.update_incident(1, {'component_id': 'evil'})

    def test_database_queries_run_against_production_tables(self):
        backlog = collect.attendance_backlog(self.conn)
        self.assertIn('count', backlog)
        self.assertIn('unreadable_documents', backlog)
        queue = collect.shadow_queue(self.conn)
        self.assertIn('uncertain', queue)
        ra = collect.ra_stats(self.conn)
        self.assertGreaterEqual(ra['total'], ra['enabled'])


if __name__ == '__main__':
    unittest.main()
