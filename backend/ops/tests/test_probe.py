"""End-to-end probe orchestration against an in-memory store (no DB, no network)."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops.checks import Health  # noqa: E402
from assisthub_ops.probe import MemoryStore, run_cycle  # noqa: E402

T0 = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)
COMPONENTS = [
    {'component_id': 'moodle-full-sync', 'display_name': 'Moodle 完整同步', 'desired_state': 'active', 'depends_on': [],
     'expectations': {'fail_after_s': 180, 'action_hint': '去 noVNC 登录'}},
    {'component_id': 'attendance-watcher', 'display_name': '签到码监视', 'desired_state': 'active', 'depends_on': ['moodle-full-sync'],
     'expectations': {'fail_after_s': 180}},
    {'component_id': 'ra-monitor', 'display_name': 'RA 岗位监测', 'desired_state': 'maintenance', 'depends_on': [], 'expectations': {}},
]


class FakeTelegram:
    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    configured = True

    def send(self, text):
        self.sent.append(text)
        return (True, None) if self.ok else (False, 'http_502')


def observations(moodle, watcher, ra='failed'):
    return [Health('moodle-full-sync', moodle[0], moodle[1], 's', user_action=moodle[1] == 'login_required'),
            Health('attendance-watcher', watcher[0], watcher[1], 's', user_action=watcher[1] == 'login_required'),
            Health('ra-monitor', ra, 'config_drift', 's')]


class ProbeCycleTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(COMPONENTS)
        self.tg = FakeTelegram()

    def cycle(self, minutes, obs):
        return run_cycle(self.store, obs, self.tg, T0 + timedelta(minutes=minutes))

    def test_login_outage_alerts_once_with_hint_suppresses_child_and_resolves(self):
        bad = observations(('failed', 'login_required'), ('failed', 'login_required'))
        for minute in range(0, 6):
            self.cycle(minute, bad)
        open_rows = {i['component_id']: i for i in self.store.incidents if i['status'] == 'open'}
        self.assertEqual(set(open_rows), {'moodle-full-sync', 'attendance-watcher'})
        self.assertTrue(open_rows['attendance-watcher']['inhibited'])
        self.assertEqual(len(self.tg.sent), 1, self.tg.sent)
        self.assertIn('需要你处理', self.tg.sent[0])
        self.assertIn('去 noVNC 登录', self.tg.sent[0])

        good = observations(('healthy', 'synced'), ('healthy', 'scanning'))
        for minute in range(6, 10):
            self.cycle(minute, good)
        self.assertFalse([i for i in self.store.incidents if i['status'] == 'open'])
        self.assertEqual(len(self.tg.sent), 2)
        self.assertIn('✅', self.tg.sent[1])
        self.assertIn('Moodle', self.tg.sent[1])

    def test_desired_maintenance_never_alerts(self):
        for minute in range(0, 30):
            self.cycle(minute, observations(('healthy', 'synced'), ('healthy', 'scanning'), ra='failed'))
        self.assertEqual(self.store.current['ra-monitor']['health'], 'not_applicable')
        self.assertEqual(self.tg.sent, [])

    def test_transitions_recorded_only_on_health_change(self):
        self.cycle(0, observations(('healthy', 'synced'), ('healthy', 'scanning')))
        self.cycle(1, observations(('healthy', 'synced'), ('healthy', 'scanning')))
        self.cycle(2, observations(('degraded', 'sync_error'), ('healthy', 'scanning')))
        moodle = [t for t in self.store.transitions if t['component_id'] == 'moodle-full-sync']
        self.assertEqual([t['to_health'] for t in moodle], ['healthy', 'degraded'])

    def test_failed_telegram_is_retried_next_cycle_and_not_duplicated(self):
        self.tg.ok = False
        bad = observations(('failed', 'sync_stale'), ('healthy', 'scanning'))
        for minute in range(0, 5):          # opens at 3; delivery fails at 3 and 4
            self.cycle(minute, bad)
        self.assertEqual(len(self.tg.sent), 2)
        self.tg.ok = True
        self.tg.sent.clear()
        self.cycle(5, bad)
        self.cycle(6, bad)
        self.assertEqual(len(self.tg.sent), 1)
        incident = next(i for i in self.store.incidents if i['status'] == 'open')
        self.assertIsNotNone(incident['notified_at'])
        self.assertEqual(incident['last_notify_error'], None)

    def test_incident_that_recovers_before_being_delivered_sends_nothing(self):
        self.tg.ok = False
        bad = observations(('failed', 'sync_stale'), ('healthy', 'scanning'))
        good = observations(('healthy', 'synced'), ('healthy', 'scanning'))
        for minute in range(0, 4):          # opens at minute 3, delivery keeps failing
            self.cycle(minute, bad)
        for minute in range(4, 7):          # healthy since 4, resolved at 6, still undelivered
            self.cycle(minute, good)
        self.tg.ok = True
        self.tg.sent.clear()
        for minute in range(7, 10):
            self.cycle(minute, good)
        self.assertEqual(self.tg.sent, [])
        incident = self.store.incidents[0]
        self.assertEqual((incident['status'], incident['notify_pending'], incident['resolve_notify_pending']), ('resolved', False, False))

    def test_unknown_component_observation_is_ignored_safely(self):
        summary = self.cycle(0, [Health('not-registered', 'failed', 'x', 's')])
        self.assertIn('not-registered', summary['unregistered'])


if __name__ == '__main__':
    unittest.main()
