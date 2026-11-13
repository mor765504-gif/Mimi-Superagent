import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops import incidents  # noqa: E402
from assisthub_ops.incidents import Policy, format_open, format_resolve, next_since  # noqa: E402

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)


def plan_incident(current, incident, parent_open, policy):
    return incidents.plan_incident(current, incident, parent_open, policy, NOW)


def state(health, since_s, reason='r', user_action=False):
    return {'health': health, 'reason_code': reason, 'since': NOW - timedelta(seconds=since_s),
            'summary': 's', 'user_action': user_action}


class SinceTests(unittest.TestCase):
    def test_same_health_keeps_since_reason_change_does_not_reset(self):
        prev = {'health': 'failed', 'reason_code': 'a', 'since': NOW - timedelta(minutes=5),
                'observed_at': NOW - timedelta(seconds=60), 'valid_until': NOW + timedelta(seconds=120)}
        self.assertEqual(next_since(prev, 'failed', NOW), (NOW - timedelta(minutes=5), False))
        self.assertEqual(next_since(prev, 'healthy', NOW), (NOW, True))
        self.assertEqual(next_since(None, 'healthy', NOW), (NOW, True))


class PlanTests(unittest.TestCase):
    P = Policy()

    def test_short_failure_does_not_open(self):
        self.assertEqual(plan_incident(state('failed', 60), None, False, self.P), [])

    def test_sustained_failure_opens_critical_and_notifies(self):
        actions = plan_incident(state('failed', 130, 'heartbeat_stale'), None, False, self.P)
        self.assertEqual(actions, [('open', {'severity': 'critical', 'reason_code': 'heartbeat_stale', 'notify': True, 'user_action': False})])

    def test_degraded_waits_longer_and_is_warning(self):
        self.assertEqual(plan_incident(state('degraded', 600), None, False, self.P), [])
        self.assertEqual(plan_incident(state('degraded', 901), None, False, self.P)[0][1]['severity'], 'warning')

    def test_per_component_thresholds(self):
        p = Policy(fail_after_s=180, degrade_after_s=600)
        self.assertEqual(plan_incident(state('failed', 130), None, False, p), [])
        self.assertEqual(plan_incident(state('degraded', 601), None, False, p)[0][0], 'open')

    def test_unknown_opens_after_five_minutes(self):
        self.assertEqual(plan_incident(state('unknown', 200), None, False, self.P), [])
        self.assertEqual(plan_incident(state('unknown', 301), None, False, self.P)[0][1]['severity'], 'warning')

    def test_dependency_inhibition_records_but_does_not_notify(self):
        actions = plan_incident(state('failed', 400, 'login_required', True), None, True, self.P)
        self.assertEqual(actions[0][0], 'open')
        self.assertFalse(actions[0][1]['notify'])

    def test_open_incident_same_severity_is_quiet_update(self):
        incident = {'severity': 'critical', 'reason_code': 'heartbeat_stale', 'notified': True}
        self.assertEqual(plan_incident(state('failed', 999, 'heartbeat_stale'), incident, False, self.P), [('touch', {})])

    def test_escalation_warning_to_critical_notifies(self):
        incident = {'severity': 'warning', 'reason_code': 'reconnecting', 'notified': True}
        actions = plan_incident(state('failed', 130, 'heartbeat_stale'), incident, False, self.P)
        self.assertEqual(actions, [('update', {'severity': 'critical', 'reason_code': 'heartbeat_stale', 'notify': True, 'user_action': False})])

    def test_reason_change_same_severity_updates_quietly(self):
        incident = {'severity': 'critical', 'reason_code': 'heartbeat_stale', 'notified': True}
        actions = plan_incident(state('failed', 999, 'login_required', True), incident, False, self.P)
        self.assertEqual(actions, [('update', {'severity': 'critical', 'reason_code': 'login_required', 'notify': False, 'user_action': True})])

    def test_failed_briefly_after_degraded_incident_does_not_escalate_yet(self):
        incident = {'severity': 'warning', 'reason_code': 'reconnecting', 'notified': True}
        self.assertEqual(plan_incident(state('failed', 30), incident, False, self.P), [('touch', {})])

    def test_recovery_resolves_after_two_minutes_and_notifies_if_open_was_notified(self):
        incident = {'severity': 'critical', 'reason_code': 'x', 'notified': True}
        self.assertEqual(plan_incident(state('healthy', 60), incident, False, self.P), [('touch', {})])
        self.assertEqual(plan_incident(state('healthy', 121), incident, False, self.P), [('resolve', {'notify': True})])
        quiet = dict(incident, notified=False)
        self.assertEqual(plan_incident(state('not_applicable', 121), quiet, False, self.P), [('resolve', {'notify': False})])

    def test_degraded_during_open_critical_incident_keeps_it_open(self):
        incident = {'severity': 'critical', 'reason_code': 'x', 'notified': True}
        self.assertEqual(plan_incident(state('degraded', 1000), incident, False, self.P), [('touch', {})])

    def test_healthy_without_incident_is_noop(self):
        self.assertEqual(plan_incident(state('healthy', 5000), None, False, self.P), [])


class FormatTests(unittest.TestCase):
    def test_open_message_is_short_and_has_action_hint(self):
        text = format_open('Moodle 完整同步', {'severity': 'critical', 'reason_code': 'login_required', 'user_action': True,
                                           'summary': 'Moodle login expired; log in via noVNC', 'opened_at': NOW})
        self.assertIn('🔴', text)
        self.assertIn('需要你处理', text)
        self.assertIn('08:00 MYT', text)
        self.assertLess(len(text), 600)

    def test_resolve_message_has_duration(self):
        text = format_resolve('WhatsApp 采集', {'opened_at': NOW - timedelta(minutes=42), 'reason_code': 'heartbeat_stale'}, NOW)
        self.assertIn('✅', text)
        self.assertIn('42 分钟', text)


if __name__ == '__main__':
    unittest.main()
