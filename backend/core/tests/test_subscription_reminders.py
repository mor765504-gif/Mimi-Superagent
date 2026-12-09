from core.tests.authority_fixture import trusted_tools
"""No provider calls: real SQLite/jobs, injected notification transport only."""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch
from .test_subscriptions import SubscriptionFixture, NOW


class Reminders(SubscriptionFixture, unittest.TestCase):
    def reminder(self, aid, **kwargs):
        args = dict(action='create', asset_id=aid, reminder_type='renewal', lead_days=3, request_key='rem1')
        args.update(kwargs)
        return self.command('manage_subscription_reminder', **args)

    def worker(self, sender):
        from assisthub_core.subscriptions.worker import ReminderService
        from adapters.subscriptions.reminder import run_once
        service = ReminderService(self.store, clock=lambda: NOW)
        assertion_errors = []
        def checked_sender(payload):
            try:
                return sender(payload)
            except AssertionError as exc:
                assertion_errors.append(exc)
                raise
        with patch('assisthub_core.jobs._now', return_value=NOW):
            result = run_once(service.call, checked_sender)
        if assertion_errors:
            raise assertion_errors[0]
        return result

    def test_no_fake_date_and_actual_renewal_reprojects(self):
        a = self.asset()
        result = self.reminder(a['asset_id'])
        self.assertFalse(result['applied'])
        self.assertEqual(result['reason'], 'renewal_unknown')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
        a = self.command('record_subscription', asset_id=a['asset_id'], expected_version=1, request_key='renew1',
                         source_ref='manual:renew', renewal_at='2026-10-03T08:00:00Z')['asset']
        reminder = self.reminder(a['asset_id'], request_key='known')['reminder']
        self.assertEqual(reminder['due_at'], NOW.isoformat())
        self.command('record_subscription', asset_id=a['asset_id'], expected_version=2, request_key='renew2',
                     source_ref='bill:new', renewal_at='2026-11-03T08:00:00Z')
        rows = self.command('manage_subscription_reminder', action='list')['reminders']
        self.assertEqual(rows[0]['due_at'], '2026-10-31T08:00:00+00:00')
        sent = []
        self.worker(lambda payload: sent.append(payload))
        self.assertEqual(sent, [])

    def test_pause_cancel_reschedule_fence_already_queued_jobs(self):
        for action in ('pause', 'cancel', 'update', 'cancel_asset'):
            with self.subTest(action=action):
                a = self.asset(request_key=action, renewal_at='2026-10-03T08:00:00Z')
                rem = self.reminder(a['asset_id'], request_key='rem-'+action)['reminder']
                if action == 'cancel_asset':
                    self.command('record_subscription', asset_id=a['asset_id'], expected_version=1, request_key='cancel-a',
                                 source_ref='manual:cancel', status='cancelled')
                else:
                    args = dict(action=action, reminder_id=rem['reminder_id'], expected_version=1, request_key='change-'+action)
                    if action == 'update':
                        args['lead_days'] = 0
                    self.command('manage_subscription_reminder', **args)
                sent = []
                self.worker(lambda payload: sent.append(payload))
                self.assertEqual(sent, [])

    def test_pause_then_resume_projects_once_and_send_receipt(self):
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        rem = self.reminder(a['asset_id'])['reminder']
        for version, action in ((1, 'pause'), (2, 'resume')):
            self.command('manage_subscription_reminder', action=action, reminder_id=rem['reminder_id'],
                         expected_version=version, request_key=action)
        sent = []
        def sender(payload):
            sent.append(payload)
            return {'status': 'sent', 'message_id': 'message-1'}
        for _ in range(4):
            self.worker(sender)
        self.assertEqual(len(sent), 1)
        row = self.command('manage_subscription_reminder', action='list')['reminders'][0]
        self.assertEqual(row['last_notification'], NOW.isoformat())
        self.assertIsNone(row['next_notification'])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM subscription_notifications WHERE status='sent'").fetchone()[0], 1)
        # Subscription status/renewal was not changed by a notification receipt.
        self.assertEqual(self.store.conn.execute('SELECT renewal_at FROM subscription_assets').fetchone()[0], '2026-10-03T08:00:00+00:00')

    def test_failed_unknown_and_malformed_send_never_record_success_or_retry_uncertain(self):
        for n, result in enumerate(({'status': 'failed'}, {'status': 'unknown'}, {}, {'status': 'sent'})):
            a = self.asset(request_key='a'+str(n), renewal_at='2026-10-03T08:00:00Z')
            self.reminder(a['asset_id'], request_key='r'+str(n))
            self.worker(lambda payload: result)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM subscription_notifications WHERE status='sent'").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_reminders WHERE last_notification IS NOT NULL').fetchone()[0], 0)
        self.worker(lambda payload: self.fail('unknown delivery retried'))

    def test_crash_after_prepare_is_unknown_and_stale_attempt_cannot_finish(self):
        from assisthub_core.subscriptions.worker import ReminderService
        from assisthub_core.jobs import StaleAttemptError
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        self.reminder(a['asset_id'])
        service = ReminderService(self.store, clock=lambda: NOW)
        with patch('assisthub_core.jobs._now', return_value=NOW):
            job = service.call('lease', {})
        token = {'job_id': job['id'], 'attempt_id': job['attempt_id']}
        self.assertTrue(service.call('prepare', token)['send'])
        self.store.conn.execute("UPDATE jobs SET lease_until=? WHERE id=?", ((NOW-timedelta(seconds=1)).isoformat(), job['id']))
        self.worker(lambda payload: self.fail('prepared delivery may already have sent'))
        with self.assertRaises(StaleAttemptError):
            service.call('finish', dict(token, result={'status': 'sent', 'message_id': 'late'}))
        self.assertEqual(self.store.conn.execute('SELECT status FROM subscription_notifications').fetchone()[0], 'unknown')

    def test_balance_only_verified_fresh_provider_read_and_currency_match(self):
        a = self.asset()
        args = dict(reminder_type='balance', threshold_value='10.00', currency='USD', lead_days=None)
        self.assertEqual(self.reminder(a['asset_id'], **args)['reason'], 'balance_unavailable')
        self.observation(a['asset_id'], kind='usage', source_type='document', external_id='u')
        self.assertEqual(self.reminder(a['asset_id'], **args)['reason'], 'balance_unavailable')
        self.provider_observation(a['asset_id'], kind='balance', original_value=None, original_currency=None,
                         verification='unavailable', source_type='official_api', request_key='b0', external_id='b0')
        self.assertEqual(self.reminder(a['asset_id'], **args)['reason'], 'balance_unavailable')
        self.provider_observation(a['asset_id'], kind='balance', original_value='5.00', source_type='official_api',
                         observed_at=(NOW-timedelta(days=8)).isoformat(), request_key='old', external_id='old')
        self.assertEqual(self.reminder(a['asset_id'], **args)['reason'], 'balance_unavailable')
        # Later live read is a balance; usage was never subtracted to manufacture it.
        self.provider_observation(a['asset_id'], kind='balance', original_value='5.00', source_type='official_api',
                         request_key='fresh', external_id='fresh')
        rem = self.reminder(a['asset_id'], **args)
        self.assertTrue(rem['applied'])
        self.provider_observation(a['asset_id'], kind='balance', original_value=None, original_currency=None,
                         source_type='official_api', verification='unavailable', request_key='outage', external_id='outage')
        self.worker(lambda payload: self.fail('provider now unavailable'))

    def test_balance_policy_waits_above_threshold_and_reacts_to_latest_observation(self):
        from assisthub_core.tools.registry import ToolContext, call_tool
        from assisthub_core.store import open_reader
        a = self.asset()
        self.provider_observation(a['asset_id'], kind='balance', original_value='20.00', source_type='official_api')
        rem = self.reminder(a['asset_id'], reminder_type='balance', threshold_value='10', currency='USD', lead_days=None)['reminder']
        self.assertEqual(rem['status'], 'blocked')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
        self.provider_observation(a['asset_id'], kind='balance', original_value='5.00', source_type='official_api', request_key='low', external_id='low')
        rem = self.command('manage_subscription_reminder', action='list')['reminders'][0]
        self.assertEqual(rem['status'], 'active')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
        self.provider_observation(a['asset_id'], kind='balance', original_value=None, original_currency=None,
                         verification='unavailable', source_type='official_api', request_key='down', external_id='down')
        self.worker(lambda p: self.fail('latest unavailable must hide previous low balance'))
        ctx = ToolContext(lambda: open_reader(self.root/'db'), {}, now=lambda: NOW, **trusted_tools())
        latest = call_tool('get_subscriptions', {}, ctx)['data']['assets'][0]['latest_observations']['balance']
        self.assertEqual(latest['verification'], 'unavailable')
        self.assertIsNone(latest['original_value'])
        rem = self.command('manage_subscription_reminder', action='list')['reminders'][0]
        self.assertEqual(rem['status'], 'blocked')
        # An older observation arriving late must not restore the stale balance.
        self.provider_observation(a['asset_id'], kind='balance', original_value='1.00', source_type='official_api',
                         observed_at=(NOW-timedelta(seconds=10)).isoformat(), request_key='late', external_id='late')
        self.assertEqual(self.command('manage_subscription_reminder', action='list')['reminders'][0]['status'], 'blocked')

    def test_stale_balance_blocks_at_delivery_then_fresh_balance_can_rearm(self):
        from assisthub_core.subscriptions.worker import ReminderService
        from adapters.subscriptions.reminder import run_once
        a = self.asset()
        self.provider_observation(a['asset_id'], kind='balance', original_value='5.00', source_type='official_api')
        self.reminder(a['asset_id'], reminder_type='balance', threshold_value='10', currency='USD', lead_days=None)
        later = NOW+timedelta(days=8)
        service = ReminderService(self.store, clock=lambda: later)
        with patch('assisthub_core.jobs._now', return_value=later):
            run_once(service.call, lambda p: self.fail('stale balance cannot send'))
        self.assertEqual(self.command('manage_subscription_reminder', action='list')['reminders'][0]['status'], 'blocked')
        from assisthub_core.subscriptions.host import ObservationService
        ObservationService(self.store, clock=lambda: later).record_provider_balance(dict(
            asset_id=a['asset_id'], source_ref='api:fresh', raw_locator='response:later',
            observed_at=later.isoformat(), request_key='fresh-later',
            response={'status': 'ok', 'kind': 'balance', 'value': '4.00', 'currency': 'USD'}), privileged=True)
        with patch('assisthub_core.jobs._now', return_value=later):
            self.assertEqual(run_once(service.call, lambda p: {'status': 'sent', 'message_id': 'new-read'})['status'], 'sent')

    def test_delivery_exception_is_unknown_and_receipt_visible(self):
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        self.reminder(a['asset_id'])
        def timeout(payload):
            raise TimeoutError('response lost')
        self.assertEqual(self.worker(timeout)['status'], 'unknown')
        rem = self.command('manage_subscription_reminder', action='list')['reminders'][0]
        self.assertEqual(rem['last_delivery']['status'], 'unknown')
        self.assertIsNone(rem['last_notification'])
        self.assertIsNone(rem['next_notification'])

    def test_pause_and_cancel_have_version_and_idempotency_checks(self):
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        rem = self.reminder(a['asset_id'])['reminder']
        args = dict(action='pause', reminder_id=rem['reminder_id'], expected_version=1, request_key='pause')
        self.assertTrue(self.command('manage_subscription_reminder', **args)['applied'])
        self.assertFalse(self.command('manage_subscription_reminder', **args)['applied'])
        self.assertEqual(self.command('manage_subscription_reminder', **dict(args, action='cancel'))['reason'], 'request_conflict')
        self.assertEqual(self.command('manage_subscription_reminder', **dict(args, action='cancel', request_key='cancel'))['reason'], 'version_conflict')
        self.assertEqual(self.command('manage_subscription_reminder', action='list')['reminders'][0]['status'], 'paused')

    def test_asset_change_same_date_does_not_repeat_confirmed_notification(self):
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        self.reminder(a['asset_id'])
        self.worker(lambda p: {'status': 'sent', 'message_id': 'sent'})
        self.command('record_subscription', asset_id=a['asset_id'], expected_version=1, product_plan='New plan',
                     source_ref='manual:plan', request_key='plan')
        self.worker(lambda p: self.fail('same due date already notified'))

    def test_unrelated_asset_updates_do_not_retry_unknown_delivery(self):
        a = self.asset(renewal_at='2026-10-03T08:00:00Z')
        self.reminder(a['asset_id'])
        self.worker(lambda p: {'status': 'unknown'})
        for version in (1, 2):
            self.command('record_subscription', asset_id=a['asset_id'], expected_version=version,
                         product_plan='Plan '+str(version), source_ref='manual:update', request_key='plan'+str(version))
        self.worker(lambda p: self.fail('unknown outcome cannot be automatically resent'))

    def test_sent_unknown_low_balance_episode_does_not_repeat(self):
        for status in ('sent', 'unknown'):
            a = self.asset(request_key='asset-'+status)
            self.provider_observation(a['asset_id'], kind='balance', original_value='5.00', source_type='official_api', request_key='obs-'+status)
            self.reminder(a['asset_id'], reminder_type='balance', threshold_value='10', currency='USD', lead_days=None, request_key='rem-'+status)
            self.worker(lambda p: {'status': status, 'message_id': 'transport-receipt' if status == 'sent' else None})
            self.provider_observation(a['asset_id'], kind='balance', original_value='4.00', source_type='official_api',
                             request_key='lower-'+status, external_id='lower-'+status)
            self.worker(lambda p: self.fail('same low-balance episode cannot repeat after '+status))
