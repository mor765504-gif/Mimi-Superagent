import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assisthub_ops import checks  # noqa: E402
from assisthub_ops.checks import UnitState  # noqa: E402

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)


def iso(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).isoformat().replace('+00:00', 'Z')


def unit(active='active', result='success', minutes_ago=1, exit_status=0):
    return UnitState(active_state=active, result=result, exit_status=exit_status,
                     last_trigger=None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago))


class WhatsAppTests(unittest.TestCase):
    def test_fresh_heartbeat_is_healthy_even_without_messages(self):
        h = checks.check_whatsapp({'status': 'ready', 'at': iso(4), 'allowlistedChats': 6}, NOW)
        self.assertEqual((h.health, h.reason_code), ('healthy', 'connected'))

    def test_stale_ready_heartbeat_fails(self):
        h = checks.check_whatsapp({'status': 'ready', 'at': iso(13)}, NOW)
        self.assertEqual((h.health, h.reason_code), ('failed', 'heartbeat_stale'))

    def test_reconnecting_is_degraded(self):
        h = checks.check_whatsapp({'status': 'reconnecting', 'at': iso(1), 'reason': '428'}, NOW)
        self.assertEqual((h.health, h.reason_code), ('degraded', 'reconnecting'))

    def test_qr_or_logged_out_needs_user(self):
        for status in ('awaiting_qr', 'auth_failure'):
            h = checks.check_whatsapp({'status': status, 'at': iso(1)}, NOW)
            self.assertEqual((h.health, h.reason_code, h.user_action), ('failed', 'login_required', True), status)

    def test_missing_file_is_unknown(self):
        self.assertEqual(checks.check_whatsapp(None, NOW).health, 'unknown')


class MoodleTests(unittest.TestCase):
    def test_ready_within_window(self):
        self.assertEqual(checks.check_moodle_full_sync({'status': 'ready', 'at': iso(20)}, NOW).health, 'healthy')

    def test_stale_sync_fails(self):
        h = checks.check_moodle_full_sync({'status': 'ready', 'at': iso(40)}, NOW)
        self.assertEqual((h.health, h.reason_code), ('failed', 'sync_stale'))

    def test_login_required_needs_user(self):
        h = checks.check_moodle_full_sync({'status': 'login_required', 'at': iso(0)}, NOW)
        self.assertEqual((h.health, h.reason_code, h.user_action), ('failed', 'login_required', True))

    def test_error_is_degraded_with_bounded_detail(self):
        h = checks.check_moodle_full_sync({'status': 'error', 'at': iso(1), 'error': 'x' * 900}, NOW)
        self.assertEqual(h.health, 'degraded')
        self.assertLessEqual(len(h.detail['error']), 200)

    def test_watcher_ok_and_stale(self):
        ok = {'status': 'ready', 'at': iso(5), 'attendance_watch': {'status': 'ok', 'last_success': iso(2)}}
        self.assertEqual(checks.check_attendance_watcher(ok, NOW).health, 'healthy')
        stale = {'status': 'ready', 'at': iso(5), 'attendance_watch': {'status': 'ok', 'last_success': iso(9)}}
        self.assertEqual(checks.check_attendance_watcher(stale, NOW).reason_code, 'watcher_stale')

    def test_watcher_login_and_missing_block(self):
        h = checks.check_attendance_watcher({'status': 'login_required', 'at': iso(0),
                                             'attendance_watch': {'status': 'login_required', 'last_success': iso(30)}}, NOW)
        self.assertEqual((h.health, h.reason_code), ('failed', 'login_required'))
        self.assertEqual(checks.check_attendance_watcher({'status': 'ready', 'at': iso(1)}, NOW).health, 'unknown')


class ExtractorTests(unittest.TestCase):
    def test_recent_success_empty_queue(self):
        h = checks.check_attendance_extractor(unit(), unit(minutes_ago=1), None, NOW)
        self.assertEqual(h.health, 'healthy')

    def test_timer_inactive_or_last_run_failed_or_overdue(self):
        self.assertEqual(checks.check_attendance_extractor(unit(active='inactive'), unit(), None, NOW).reason_code, 'timer_inactive')
        self.assertEqual(checks.check_attendance_extractor(unit(), unit(result='exit-code', exit_status=1), None, NOW).reason_code, 'last_run_failed')
        self.assertEqual(checks.check_attendance_extractor(unit(minutes_ago=7), unit(minutes_ago=7), None, NOW).reason_code, 'run_overdue')

    def test_backlog_and_quota(self):
        old = {'age_s': 25 * 60, 'count': 3, 'quota_blocked': False}
        self.assertEqual(checks.check_attendance_extractor(unit(), unit(), old, NOW).reason_code, 'backlog_not_draining')
        quota = {'age_s': 5 * 60, 'count': 1, 'quota_blocked': True}
        self.assertEqual(checks.check_attendance_extractor(unit(), unit(), quota, NOW).reason_code, 'model_quota_exhausted')

    def test_unreadable_document_is_not_green(self):
        blocked = {'age_s': None, 'count': 0, 'quota_blocked': False, 'unreadable_documents': 1}
        h = checks.check_attendance_extractor(unit(), unit(), blocked, NOW)
        self.assertEqual((h.health, h.reason_code, h.user_action), ('degraded', 'document_unreadable', True))
        fine = dict(blocked, unreadable_documents=0)
        self.assertEqual(checks.check_attendance_extractor(unit(), unit(), fine, NOW).health, 'healthy')


class ApiHostTimerTests(unittest.TestCase):
    def test_api(self):
        self.assertEqual(checks.check_api({'status': 'ok', 'database': 'ok'}, None).health, 'healthy')
        self.assertEqual(checks.check_api({'status': 'ok', 'database': 'error'}, None).reason_code, 'database_not_ok')
        self.assertEqual(checks.check_api(None, 'timeout').reason_code, 'unreachable')

    def test_timer_windows(self):
        self.assertEqual(checks.check_timer('shadow-discovery', unit(), unit(), 300, NOW).health, 'healthy')
        self.assertEqual(checks.check_timer('strategy-discovery', unit(minutes_ago=27 * 60), unit(), 26 * 3600, NOW).reason_code, 'run_overdue')
        self.assertEqual(checks.check_timer('x', unit(minutes_ago=None), unit(), 300, NOW).reason_code, 'never_ran')

    def test_host(self):
        self.assertEqual(checks.check_host(41, 60).health, 'healthy')
        self.assertEqual(checks.check_host(90, 60).health, 'degraded')
        self.assertEqual(checks.check_host(96, 60).health, 'failed')
        self.assertEqual(checks.check_host(40, 3).reason_code, 'memory_low')


class ShadowWorkerTests(unittest.TestCase):
    def units(self, a='active', b='active'):
        return {'assisthub-shadow-worker@1': unit(active=a), 'assisthub-shadow-worker@2': unit(active=b)}

    def test_healthy(self):
        q = {'uncertain': 0, 'stale_leases': 0, 'running': 1, 'pending': 3, 'oldest_pending_age_s': 120}
        self.assertEqual(checks.check_shadow_workers(self.units(), q).health, 'healthy')

    def test_uncertain_rows_block_claims(self):
        q = {'uncertain': 2, 'stale_leases': 0, 'running': 0, 'pending': 12, 'oldest_pending_age_s': 3 * 86400}
        h = checks.check_shadow_workers(self.units(), q)
        self.assertEqual((h.health, h.reason_code), ('failed', 'queue_uncertain_rows'))

    def test_unit_down_and_not_draining(self):
        self.assertEqual(checks.check_shadow_workers(self.units(b='failed'), {'uncertain': 0}).reason_code, 'worker_unit_inactive')
        q = {'uncertain': 0, 'stale_leases': 0, 'running': 0, 'pending': 4, 'oldest_pending_age_s': 2 * 3600}
        self.assertEqual(checks.check_shadow_workers(self.units(), q).reason_code, 'backlog_not_draining')
        q = {'uncertain': 0, 'stale_leases': 1, 'running': 1, 'pending': 0, 'oldest_pending_age_s': None}
        self.assertEqual(checks.check_shadow_workers(self.units(), q).reason_code, 'stale_lease')


class RaAndDesiredStateTests(unittest.TestCase):
    STATS = {'total': 116, 'enabled': 0, 'last_fetch_at': datetime(2026, 9, 5, 10, 42, tzinfo=timezone.utc)}

    def test_maintenance_is_not_applicable_with_evidence(self):
        h = checks.check_ra('maintenance', self.STATS, NOW)
        self.assertEqual((h.health, h.reason_code), ('not_applicable', 'desired_maintenance'))
        self.assertEqual(h.detail['enabled'], 0)

    def test_active_but_nothing_enabled_is_config_drift(self):
        h = checks.check_ra('active', self.STATS, NOW)
        self.assertEqual((h.health, h.reason_code), ('failed', 'config_drift'))

    def test_desired_state_is_not_applied_twice(self):
        h = checks.apply_desired_state(checks.check_ra('maintenance', self.STATS, NOW), 'maintenance')
        self.assertTrue(h.summary.startswith('RA monitoring maintenance'))

    def test_desired_state_overrides_other_checks(self):
        h = checks.apply_desired_state(checks.check_api(None, 'timeout'), 'disabled')
        self.assertEqual((h.health, h.reason_code), ('not_applicable', 'desired_disabled'))
        self.assertEqual(h.detail['observed_reason'], 'unreachable')


class AttendanceWatcherErrorsTests(unittest.TestCase):
    """The watcher reports status 'ok' whenever a pass completes, even when every
    capture inside it failed to write. On 2026-09-16 all five targets failed
    against a suspended database for nearly three hours and this check reported
    healthy the entire time.

    attendance_capture.mjs increments stats.discussions only after a capture
    succeeds (line 274) and pushes to stats.errors when one fails (line 276), so
    discussions is an exact success count. errors is truncated to five entries,
    so error counts are not comparable to anything -- but they do not need to be.
    """

    def _block(self, **over):
        block = {'status': 'ok', 'last_success': '2026-09-16T07:52:23.650Z',
                 'targets': 5, 'current_week': 8, 'discussions': 0, 'new_assets': 0,
                 'errors': [], 'duration_ms': 23149}
        block.update(over)
        return {'attendance_watch': block}

    def _now(self):
        return datetime(2026, 9, 16, 7, 53, tzinfo=timezone.utc)

    def test_every_capture_failing_is_not_healthy(self):
        """Verbatim from the 2026-09-16 incident: five targets, five errors,
        zero discussions captured, status still 'ok'."""
        errors = [
            'MGM3782:d798419:Your account or project has exceeded the compute time quota.',
            'BTW3201:d797732:Your account or project has exceeded the compute time quota.',
            'MGW3681:d736700:Your account or project has exceeded the compute time quota.',
            'MGW3681:d733257:Your account or project has exceeded the compute time quota.',
            'MKW1120:d729238:Your account or project has exceeded the compute time quota.',
        ]
        h = checks.check_attendance_watcher(self._block(errors=errors), self._now())
        self.assertEqual(h.health, 'failed')
        self.assertEqual(h.reason_code, 'capture_failing')

    def test_partial_failure_is_degraded_not_failed(self):
        """Some captures landed, so the watcher is working but impaired."""
        h = checks.check_attendance_watcher(
            self._block(discussions=3, new_assets=2, errors=['MGW3681:d1:timeout']), self._now())
        self.assertEqual(h.health, 'degraded')
        self.assertEqual(h.reason_code, 'capture_errors')

    def test_quiet_pass_with_no_errors_stays_healthy(self):
        """Zero discussions with an empty error list is a quiet forum, not a
        fault. This must not become a false alarm."""
        h = checks.check_attendance_watcher(self._block(discussions=0, errors=[]), self._now())
        self.assertEqual(h.health, 'healthy')

    def test_successful_pass_stays_healthy(self):
        h = checks.check_attendance_watcher(
            self._block(discussions=4, new_assets=1, errors=[]), self._now())
        self.assertEqual(h.health, 'healthy')

    def test_errors_are_surfaced_in_detail(self):
        h = checks.check_attendance_watcher(self._block(errors=['MGW3681:d1:boom']), self._now())
        self.assertIn('boom', str(h.detail.get('error_sample')))

    def test_truncation_is_flagged_so_counts_are_not_misread(self):
        """The watcher truncates its error list to five, so a detail showing five
        errors must not be read as exactly five failures."""
        five = [f'C{i}:d{i}:err' for i in range(5)]
        h = checks.check_attendance_watcher(self._block(errors=five), self._now())
        self.assertTrue(h.detail['error_sample_truncated'])
        self.assertEqual(len(h.detail['error_sample']), 3)
        one = checks.check_attendance_watcher(self._block(errors=['C:d:err']), self._now())
        self.assertFalse(one.detail['error_sample_truncated'])

    def test_login_required_still_wins_over_capture_errors(self):
        """A logged-out watcher must report the actionable login reason, not a
        generic capture failure."""
        h = checks.check_attendance_watcher(
            self._block(status='login_required', errors=['x:y:z']), self._now())
        self.assertEqual(h.reason_code, 'login_required')
        self.assertTrue(h.user_action)

    def test_stale_still_wins_over_capture_errors(self):
        block = self._block(last_success='2026-09-16T07:00:00Z', errors=['x:y:z'])
        h = checks.check_attendance_watcher(block, self._now())
        self.assertEqual(h.reason_code, 'watcher_stale')


if __name__ == '__main__':
    unittest.main()