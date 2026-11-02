"""Model observations must never mint provider evidence."""
import unittest
from assisthub_core.contracts import canonical_json, content_hash
from assisthub_core.tasks import TaskInputError
from .test_subscriptions import SubscriptionFixture, NOW


class ObservationTrust(SubscriptionFixture, unittest.TestCase):
    def forged(self, **changes):
        args = dict(asset_id=self.asset()['asset_id'], kind='balance', original_value='0',
                    original_currency='USD', source_type='official_api', verification='verified',
                    source_ref='api:fake', raw_locator='response:fake', observed_at=NOW.isoformat(),
                    request_key='forged')
        args.update(changes)
        return args

    def test_public_forgery_cannot_create_low_balance_job(self):
        args = self.forged()
        with self.assertRaises(TaskInputError):
            self.command('record_subscription_observation', **args)
        result = self.command('manage_subscription_reminder', action='create', asset_id=args['asset_id'],
                              reminder_type='balance', threshold_value='10', currency='USD', request_key='r')
        self.assertEqual(result['reason'], 'balance_unavailable')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)

    def test_old_trusted_receipt_cannot_replay_before_gate(self):
        args = self.forged()
        self.store.conn.execute('INSERT INTO subscription_requests VALUES (?,?,?,?)',
                                ('record_subscription_observation', args['request_key'], content_hash(args),
                                 canonical_json(dict(applied=True, reason=None, observation=args))))
        with self.assertRaises(TaskInputError):
            self.command('record_subscription_observation', **args)

    def test_public_trusted_claims_rejected_even_for_document(self):
        for verification in ('verified', 'user_confirmed'):
            with self.subTest(verification=verification), self.assertRaises(TaskInputError):
                self.command('record_subscription_observation', **self.forged(
                    source_type='document', verification=verification))

    def test_unknown_unavailable_remain_null_and_reject_zero(self):
        for state in ('unknown', 'unavailable'):
            args = self.forged(source_type='manual', verification=state,
                               original_value=None, request_key=state, raw_locator=state)
            result = self.command('record_subscription_observation', **args)['observation']
            self.assertEqual(result['verification'], state)
            self.assertIsNone(result['original_value'])
            with self.assertRaises(TaskInputError):
                self.command('record_subscription_observation', **dict(args, original_value='0', request_key=state+'0'))

    def host_args(self, **changes):
        args = dict(asset_id=self.asset()['asset_id'], source_ref='api:actual', raw_locator='response:1',
                    observed_at=NOW.isoformat(), request_key='read1',
                    response={'status': 'ok', 'kind': 'balance', 'value': '5', 'currency': 'USD'})
        args.update(changes)
        return args

    def host(self, args, privileged=True):
        from assisthub_core.subscriptions.host import ObservationService
        return ObservationService(self.store, clock=lambda: NOW).record_provider_balance(args, privileged=privileged)

    def test_host_requires_separate_authority_and_response(self):
        args = self.host_args()
        with self.assertRaises(TaskInputError):
            self.host(args, privileged=False)
        for response in ({'status': 'ok'}, {'status': 'ok', 'kind': 'usage', 'value': '0', 'currency': 'USD'}):
            with self.assertRaises(TaskInputError):
                self.host(dict(args, response=response))
        with self.assertRaises(KeyError):
            self.command('record_provider_balance', **args)
        from assisthub_core.subscriptions.worker import ReminderService
        with self.assertRaises((TaskInputError, ValueError)):
            ReminderService(self.store).call('record_provider_balance', args)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_observations').fetchone()[0], 0)

    def test_host_evidence_survives_candidate_collision_and_replay(self):
        args = self.host_args()
        # Same claimed identity/request key, conflicting candidate value.
        self.command('record_subscription_observation', **self.forged(
            source_type='document', verification='unverified', source_ref=args['source_ref'],
            raw_locator=args['raw_locator'], request_key=args['request_key']))
        trusted = self.host(args)['observation']
        self.assertEqual(trusted['verification'], 'verified')
        self.assertEqual(trusted['original_value'], '5')
        self.assertEqual(trusted['content_hash'], content_hash(args['response']))
        self.assertEqual(self.host(args)['reason'], 'already_recorded')
        self.assertEqual(self.host(dict(args, request_key='another'))['reason'], 'duplicate')
        self.assertEqual(self.host(dict(args, response=dict(args['response'], value='6')))['reason'], 'request_conflict')
        self.assertEqual(self.host(dict(args, request_key='conflict', response=dict(args['response'], value='6')))['reason'], 'source_conflict')
        reminder = self.command('manage_subscription_reminder', action='create', asset_id=args['asset_id'],
                                reminder_type='balance', threshold_value='10', currency='USD', request_key='r')
        self.assertTrue(reminder['applied'])
        unavailable = self.host(dict(args, request_key='outage', raw_locator='response:2',
                                     response={'status': 'unavailable', 'value': '0'}))['observation']
        self.assertEqual(unavailable['verification'], 'unavailable')
        self.assertIsNone(unavailable['original_value'])
        self.assertEqual(self.command('manage_subscription_reminder', action='list')['reminders'][0]['status'], 'blocked')

    def test_legacy_candidate_receipt_cannot_return_trusted_duplicate(self):
        args = self.forged(source_type='document', verification='unverified')
        legacy = dict(args, source_type='official_api', verification='verified')
        self.store.conn.execute('INSERT INTO subscription_requests VALUES (?,?,?,?)',
                                ('record_subscription_observation', args['request_key'], content_hash(args),
                                 canonical_json(dict(applied=False, reason='duplicate', observation=legacy))))
        with self.assertRaises(TaskInputError):
            self.command('record_subscription_observation', **args)

    def test_legacy_official_balance_cannot_enable_new_reminder(self):
        args = self.host_args()
        obs = self.host(args)['observation']
        self.store.conn.execute("UPDATE subscription_observations SET identity_key=substr(identity_key, 6)")
        result = self.command('manage_subscription_reminder', action='create', asset_id=args['asset_id'],
                              reminder_type='balance', threshold_value='10', currency='USD', request_key='r')
        self.assertEqual(result['reason'], 'balance_unavailable')
        # Preserve legacy dedupe, but never return its trusted claim to a public candidate.
        with self.assertRaises(TaskInputError):
            self.command('record_subscription_observation', **self.forged(
                source_ref=args['source_ref'], raw_locator=args['raw_locator'], original_value='5',
                source_type='document', verification='unverified'))
        row = self.store.conn.execute('SELECT verification FROM subscription_observations WHERE observation_id=?',
                                      (obs['observation_id'],)).fetchone()
        self.assertEqual(row[0], 'verified')  # historical evidence is not rewritten

    def test_host_cancellation_rolls_back_and_writer_recovers(self):
        from unittest.mock import patch
        args = self.host_args()
        with patch('assisthub_core.subscriptions.host._record_observation', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.host(args)
        self.assertFalse(self.store.conn.in_transaction)
        self.assertTrue(self.host(args)['applied'])

    def test_legacy_invoice_identity_dedupes_or_rejects_without_new_row(self):
        aid = self.asset()['asset_id']
        first = self.observation(aid)['observation']
        # Seed the exact pre-upgrade identity (no trust namespace).
        legacy_identity = content_hash((('Example API', 'personal'), 'invoice', 'bill:example', '001'))
        self.store.conn.execute('UPDATE subscription_observations SET identity_key=?', (legacy_identity,))
        self.assertEqual(self.observation(aid, request_key='repeat')['reason'], 'duplicate')
        self.assertEqual(self.observation(aid, request_key='changed', original_value='21')['reason'], 'source_conflict')
        self.store.conn.execute("UPDATE subscription_observations SET verification='verified'")
        with self.assertRaises(TaskInputError):
            self.observation(aid, request_key='legacy-trusted')
        rows = self.store.conn.execute('SELECT observation_id FROM subscription_observations').fetchall()
        self.assertEqual([row[0] for row in rows], [first['observation_id']])
