"""RP1-06/07/08 regression coverage. All effects stay in memory or SQLite."""
import importlib.util
import re
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'ops'), str(ROOT / 'core'), str(ROOT)]
from assisthub_ops import checks
from assisthub_ops.checks import Health, UnitState
from assisthub_ops.incidents import Policy, next_since, plan_incident
from assisthub_ops.probe import MemoryStore, run_cycle
from adapters.ops_bridge.mapping import map_rows
from assisthub_core.tools.source_health import build_source_health

NOW = datetime(2026, 11, 11, tzinfo=timezone.utc)
COMPONENTS = [dict(component_id='parent', depends_on=[], expectations={}),
              dict(component_id='child', depends_on=['parent'], expectations={})]


class FakeTelegram:
    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    def send(self, text):
        self.sent.append(text)
        return (True, None) if self.ok else (False, 'fake_failure')


class SqlSeam:
    """Execute PgStore SQL on disposable SQLite, adapting only driver syntax/types."""
    def __init__(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = self.row
        self.calls = []
        self.conn.executescript('''
            CREATE TABLE ops_components(component_id TEXT PRIMARY KEY, display_name TEXT,
                desired_state TEXT, depends_on TEXT, expectations TEXT, kind TEXT, desired_reason TEXT);
            CREATE TABLE ops_health_current(component_id TEXT PRIMARY KEY, health TEXT, reason_code TEXT,
                summary TEXT, detail TEXT, user_action BOOLEAN, since TEXT, observed_at TEXT,
                valid_until TEXT, probe_version TEXT);
            CREATE TABLE ops_health_transitions(component_id TEXT, from_health TEXT, to_health TEXT,
                reason_code TEXT, summary TEXT, at TEXT);
            CREATE TABLE ops_incidents(id INTEGER PRIMARY KEY, component_id TEXT, status TEXT,
                severity TEXT, reason_code TEXT, summary TEXT, user_action BOOLEAN, inhibited BOOLEAN,
                opened_at TEXT, last_seen_at TEXT, notify_pending BOOLEAN, evidence TEXT,
                notified_at TEXT, resolve_notify_pending BOOLEAN DEFAULT 0, resolve_notified_at TEXT,
                notify_attempts INTEGER DEFAULT 0, last_notify_error TEXT, resolved_at TEXT);
            CREATE UNIQUE INDEX one_open ON ops_incidents(component_id) WHERE status='open';
        ''')
        self.now = NOW
        self.conn.create_function('now', 0, lambda: self.now.isoformat())
        migration = (ROOT / 'ops/migrations/001_ops_health.sql').read_text()
        view = migration.split('CREATE OR REPLACE VIEW ops_health AS', 1)[1].split(';', 1)[0]
        self.conn.execute('CREATE VIEW ops_health AS' + view)
        import json
        for c in COMPONENTS:
            self.conn.execute('INSERT INTO ops_components(component_id, display_name, desired_state, depends_on, expectations) VALUES (?,?,?,?,?)',
                              (c['component_id'], c['component_id'], 'active',
                               json.dumps(c['depends_on']), '{}'))

    @staticmethod
    def row(cursor, values):
        import json
        out = dict(zip([c[0] for c in cursor.description], values))
        for key, value in out.items():
            if value is not None and key in ('since', 'observed_at', 'valid_until', 'opened_at',
                                              'last_seen_at', 'resolved_at', 'notified_at', 'resolve_notified_at'):
                out[key] = datetime.fromisoformat(value)
            if value is not None and key in ('depends_on', 'expectations'):
                out[key] = json.loads(value)
        return out

    def execute(self, sql, params=()):
        self.calls.append(sql)
        sql = re.sub(r'%\((\w+)\)s', r':\1', sql).replace('%s', '?')
        def adapt(value):
            return value.isoformat() if isinstance(value, datetime) else value
        if isinstance(params, dict):
            params = {k: adapt(v) for k, v in params.items()}
        else:
            params = tuple(adapt(v) for v in params)
        return self.conn.execute(sql, params)


def pg_store(seam):
    # No installed psycopg is required and no connect function is exposed.
    import json
    json_module = types.ModuleType('psycopg.types.json')
    json_module.Jsonb = json.dumps
    spec = importlib.util.spec_from_file_location('ops_continuity_pg', ROOT / 'ops/assisthub_ops/store.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'psycopg.types.json': json_module}):
        spec.loader.exec_module(module)
    return module.PgStore(seam)


class ContinuityTests(unittest.TestCase):
    def stores(self):
        yield MemoryStore(COMPONENTS)
        seam = SqlSeam()
        try:
            yield pg_store(seam)
        finally:
            seam.conn.close()

    def test_inhibition_release_unchanged_reason_and_recovery_rules(self):
        incident = dict(severity='critical', reason_code='r', inhibited=True, notified=False)
        for health, age, parent, expected in (
                ('failed', 120, False, 'update'), ('failed', 120, True, 'touch'),
                ('failed', 0, False, 'touch'), ('unknown', 299, False, 'touch'),
                ('unknown', 300, False, 'update'), ('healthy', 119, False, 'touch'),
                ('healthy', 120, False, 'resolve'), ('not_applicable', 120, False, 'resolve')):
            with self.subTest(health=health, age=age, parent=parent):
                state = dict(health=health, reason_code='r', since=NOW-timedelta(seconds=age))
                action, args = plan_incident(state, incident, parent, Policy(), NOW)[0]
                self.assertEqual(action, expected)
                if action == 'update':
                    self.assertTrue(args['notify'])
                    self.assertEqual(args['severity'], 'critical')
                if action == 'resolve':
                    self.assertFalse(args['notify'])

    def test_parent_recovery_releases_child_once_and_retries(self):
        for store in self.stores():
            with self.subTest(store=type(store).__name__):
                tg = FakeTelegram()
                for offset, parent in [(0, 'failed'), (121, 'failed'), (122, 'healthy')]:
                    run_cycle(store, [Health('parent', parent, 'p', ''), Health('child', 'failed', 'c', '')], tg, NOW+timedelta(seconds=offset))
                self.assertTrue(store.open_incident('child')['inhibited'])
                tg.ok = False
                run_cycle(store, [Health('parent', 'healthy', 'p', ''), Health('child', 'failed', 'new_reason', '')], tg, NOW+timedelta(seconds=243))
                child = store.open_incident('child')
                self.assertFalse(child['inhibited'])
                self.assertTrue(child['notify_pending'])
                self.assertEqual(child['notify_attempts'], 1)
                tg.ok = True
                for offset in (244, 245):
                    run_cycle(store, [Health('child', 'failed', 'new_reason', '')], tg, NOW+timedelta(seconds=offset))
                self.assertIsNotNone(store.open_incident('child')['notified_at'])
                self.assertEqual(sum('new_reason' in text for text in tg.sent), 2)

    def test_same_health_streak_resets_only_beyond_valid_until(self):
        for store in self.stores():
            for health in ('failed', 'healthy', 'degraded', 'unknown', 'not_applicable'):
                for delta in (179, 180, 180.000001):
                    with self.subTest(store=type(store).__name__, health=health, delta=delta):
                        store.upsert_current(dict(component_id='child', health=health, reason_code='r', summary='',
                            detail={}, user_action=False, since=NOW-timedelta(seconds=60), observed_at=NOW,
                            valid_until=NOW+timedelta(seconds=180), probe_version='test'))
                        at = NOW+timedelta(seconds=delta)
                        run_cycle(store, [Health('child', health, 'changed_reason', '')], FakeTelegram(), at)
                        expected = at if delta > 180 else NOW-timedelta(seconds=60)
                        self.assertEqual(store.current_health('child')['since'], expected)

    def test_gap_does_not_open_or_resolve_after_one_matching_sample(self):
        for store in self.stores():
            for health in ('failed', 'healthy'):
                with self.subTest(store=type(store).__name__, health=health):
                    tg = FakeTelegram()
                    # Clear incidents using isolated component identities for each case.
                    cid = 'parent' if health == 'failed' else 'child'
                    if health == 'healthy':
                        for second in (-500, -370):
                            run_cycle(store, [Health(cid, 'failed', 'r', '')], tg, NOW+timedelta(seconds=second))
                    run_cycle(store, [Health(cid, health, 'r', '')], tg, NOW)
                    at = NOW+timedelta(hours=3)
                    result = run_cycle(store, [Health(cid, health, 'r', '')], tg, at)
                    self.assertEqual(result['opened'], [])
                    self.assertEqual(result['resolved'], [])
                    self.assertEqual(store.current_health(cid)['since'], at)
                    result = run_cycle(store, [Health(cid, health, 'r', '')], tg, at+timedelta(seconds=120))
                    self.assertIn(cid, result['opened' if health == 'failed' else 'resolved'])

    def test_actual_health_view_expiry_boundary_and_unobserved_cycle(self):
        seam = SqlSeam()
        self.addCleanup(seam.conn.close)
        store = pg_store(seam)
        run_cycle(store, [Health('child', 'healthy', 'ok', '')], FakeTelegram(), NOW)
        expiry = NOW+timedelta(seconds=180)
        for at, expected in ((expiry, 'healthy'), (expiry+timedelta(microseconds=1), 'unknown')):
            seam.now = at
            run_cycle(store, [], FakeTelegram(), at)
            row = next(r for r in store.health_view() if r['component_id'] == 'child')
            self.assertEqual(row['health'], expected)
            self.assertEqual(store.current_health('child')['valid_until'], expiry)
            self.assertEqual(row['reason_code'], 'ok' if expected == 'healthy' else 'observation_expired')
        missing = next(r for r in store.health_view() if r['component_id'] == 'parent')
        self.assertEqual((missing['health'], missing['reason_code']), ('unknown', 'never_observed'))

    def test_missing_validity_and_future_observation_reset_conservatively(self):
        for extra in ({}, {'observed_at': NOW, 'valid_until': NOW+timedelta(seconds=180)},
                      {'observed_at': NOW+timedelta(seconds=1), 'valid_until': NOW+timedelta(seconds=180)}):
            prev = dict(health='failed', since=NOW-timedelta(seconds=120), **extra)
            since, transition = next_since(prev, 'failed', NOW)
            self.assertEqual(since, NOW-timedelta(seconds=120) if extra.get('observed_at') == NOW else NOW)
            self.assertFalse(transition)  # expiry resets debounce, not a health change


class TimestampTests(unittest.TestCase):
    def producers(self, stamp):
        timer = UnitState('active', 'success', 0, checks.parse_time(stamp))
        service = UnitState('inactive', 'success', 0, None)
        return [checks.check_whatsapp(dict(status='ready', at=stamp), NOW),
                checks.check_moodle_full_sync(dict(status='ready', at=stamp), NOW),
                checks.check_attendance_watcher(dict(attendance_watch=dict(status='ok', last_success=stamp)), NOW),
                checks.check_timer('timer', timer, service, 300, NOW),
                checks.check_attendance_extractor(timer, service, None, NOW),
                checks.check_ra('active', dict(enabled=1, total=1, last_fetch_at=stamp), NOW)]

    def test_future_is_unknown_in_all_timestamp_contracts(self):
        for delta in (0.000001, 1, 365*86400):
            for health in self.producers((NOW+timedelta(seconds=delta)).isoformat()):
                with self.subTest(component=health.component_id, delta=delta):
                    self.assertEqual((health.health, health.reason_code), ('unknown', 'timestamp_in_future'))

    def test_naive_string_and_datetime_follow_existing_utc_convention(self):
        for stamp in (NOW.replace(tzinfo=None), NOW.replace(tzinfo=None).isoformat(), NOW.isoformat(),
                      NOW.astimezone(timezone(timedelta(hours=8))).isoformat()):
            for health in self.producers(stamp):
                self.assertEqual(health.health, 'healthy', health)

    def test_future_does_not_hide_explicit_failures_or_desired_state(self):
        stamp = (NOW+timedelta(days=1)).isoformat()
        self.assertEqual(checks.check_whatsapp(dict(status='auth_failure', at=stamp), NOW).reason_code, 'login_required')
        self.assertEqual(checks.check_moodle_full_sync(dict(status='login_required', at=stamp), NOW).reason_code, 'login_required')
        self.assertEqual(checks.check_attendance_watcher(dict(attendance_watch=dict(status='login_required', last_success=stamp)), NOW).reason_code, 'login_required')
        self.assertEqual(checks.check_ra('maintenance', dict(enabled=1, last_fetch_at=stamp), NOW).health, 'not_applicable')
        self.assertEqual(checks.check_ra('active', dict(enabled=0, last_fetch_at=stamp), NOW).reason_code, 'config_drift')

    def test_missing_malformed_stale_and_unknown_status_keep_contract(self):
        for stamp in (None, 'bad', (NOW-timedelta(days=4)).isoformat()):
            self.assertEqual(checks.check_whatsapp(dict(status='ready', at=stamp), NOW).reason_code, 'heartbeat_stale')
            self.assertEqual(checks.check_moodle_full_sync(dict(status='ready', at=stamp), NOW).reason_code, 'sync_stale')
            self.assertEqual(checks.check_attendance_watcher(dict(attendance_watch=dict(status='ok', last_success=stamp)), NOW).reason_code, 'watcher_stale')
            self.assertEqual(checks.check_ra('active', dict(enabled=1, last_fetch_at=stamp), NOW).reason_code, 'run_overdue')
        self.assertEqual(checks.check_whatsapp(dict(status='other', at=NOW.isoformat()), NOW).reason_code, 'unrecognized_status')

    def test_sqlite_core_report_and_registry_consumer(self):
        from adapters.ops_bridge.cli import run_once
        from assisthub_core.store import Store, open_reader
        from assisthub_core.tools import registry
        h = self.producers((NOW+timedelta(days=1)).isoformat())[1]
        row = dict(component_id=h.component_id, health=h.health, reason_code=h.reason_code,
                   summary=h.summary, observed_at=NOW)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'core.db'
            store = Store(db, Path(tmp) / 'blobs')
            try:
                self.assertEqual(run_once(lambda: [row], store)['updated'], 1)
                ctx = registry.ToolContext(reader=lambda: open_reader(db), env={}, now=lambda: NOW)
                result = registry._dispatch_get_source_health({}, ctx)
                self.assertEqual(result['data']['sources']['moodle']['color'], 'yellow')
                self.assertEqual(result['data']['sources']['moodle']['reason_code'], 'timestamp_in_future')
            finally:
                store.close()

    def test_current_bridge_and_source_health_consumers(self):
        for h in self.producers((NOW+timedelta(days=1)).isoformat())[:3]:
            row = dict(component_id=h.component_id, health=h.health, reason_code=h.reason_code,
                       summary=h.summary, observed_at=NOW)
            mapped, skipped = map_rows([row])
            self.assertEqual(skipped, 0)
            rendered = build_source_health(lambda: mapped, now=NOW)
            self.assertEqual(rendered['data']['sources'][mapped[0]['source']]['color'], 'yellow')


if __name__ == '__main__':
    unittest.main()
