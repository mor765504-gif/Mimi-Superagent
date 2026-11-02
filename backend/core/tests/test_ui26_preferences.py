import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService, PreferenceError, DEFAULTS, CorePreferencesHost, PreferencesClient


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.now = datetime(2026, 10, 26, 4, tzinfo=timezone.utc)
        self.profile = {'timezone': 'Asia/Shanghai'}
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        # Isolated test applies the pending fragment; production registration is I0.
        self.store.conn.executescript((Path(__file__).parents[1] / 'assisthub_core/ui26_schema_preferences.sql').read_text())
        self.service = PreferencesService(self.store, clock=lambda: self.now)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def save(self, changes, key='save', version=None, principal='alice'):
        if version is None:
            version = self.service.get(principal, self.profile)['version']
        return self.service.save(principal, self.profile, changes, expected_version=version, request_key=key)

    def test_defaults_owner_isolation_and_reopen(self):
        self.assertEqual(self.service.get('alice', self.profile)['values'], DEFAULTS)
        receipt = self.save({'off_peak_browsing_enabled': False})
        self.assertEqual(receipt['saved_version'], 1)
        self.assertTrue(self.service.get('bob', self.profile)['values']['off_peak_browsing_enabled'])
        self.store.close()
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.service = PreferencesService(self.store, clock=lambda: self.now)
        self.assertFalse(self.service.get('alice', self.profile)['values']['off_peak_browsing_enabled'])

    def test_idempotency_conflict_and_current_readback(self):
        self.save({'off_peak_browsing_enabled': False}, 'one', 0)
        self.save({'off_peak_browsing_enabled': True}, 'two', 1)
        replay = self.save({'off_peak_browsing_enabled': False}, 'one', 0)
        self.assertEqual(replay['reason'], 'replayed')
        self.assertEqual(replay['saved_version'], 1)
        self.assertEqual(replay['preferences']['version'], 2)
        self.assertTrue(replay['preferences']['values']['off_peak_browsing_enabled'])
        for changes, key in [({'off_peak_browsing_enabled': True}, 'one'),
                             ({'proactive_suggestions_enabled': True}, 'stale')]:
            with self.assertRaises(PreferenceError) as error:
                self.save(changes, key, 0)
            self.assertEqual(error.exception.status, 409)
        noop = self.save({'off_peak_browsing_enabled': True}, 'noop', 2)
        self.assertEqual(noop['saved_version'], 2)

    def test_input_and_timezone_are_trusted(self):
        for changes in [{'timezone': 'UTC'}, {'principal': 'bob'}, {'off_peak_browsing_enabled': 1}, {}]:
            with self.assertRaises(PreferenceError):
                self.save(changes)
        for profile in [{}, {'timezone': 'bad/timezone'}]:
            with self.assertRaises(PreferenceError):
                self.service.get('alice', profile)
        self.now = self.now.replace(tzinfo=None)
        with self.assertRaises(PreferenceError):
            self.service.get('alice', self.profile)

    def test_four_boundaries_and_timezone(self):
        for hour, minute, allowed in [(0, 0, True), (8, 59, True), (9, 0, False),
                                      (11, 59, False), (12, 0, True), (13, 59, True),
                                      (14, 0, False), (17, 59, False), (18, 0, True), (23, 59, True)]:
            self.now = datetime(2026, 10, 26, hour, minute, tzinfo=timezone.utc)
            result = self.service.browse_decision('alice', {'timezone': 'UTC'})
            self.assertEqual(result['allowed'], allowed, (hour, minute))
        self.now = datetime(2026, 10, 26, 4, tzinfo=timezone.utc)
        self.assertTrue(self.service.browse_decision('alice', self.profile)['allowed'])
        self.save({'off_peak_browsing_enabled': False}, 'off')
        self.assertEqual(self.service.browse_decision('alice', self.profile),
                         {'allowed': False, 'reason': 'disabled', 'version': 1})
        self.save({'off_peak_browsing_enabled': True}, 'on')
        self.assertEqual(self.service.browse_decision('alice', self.profile)['version'], 2)

    def test_numeric_source_rating_and_two_distinct_actions(self):
        for consumer in ['bili_collect', 'bili_follow']:
            result = self.service.begin_effect('alice', self.profile, consumer, 'below', {'score': 79, 'threshold': 80})
            self.assertEqual(result['reason'], 'below_threshold')
            result = self.service.begin_effect('alice', self.profile, consumer, 'above', {'score': 80, 'threshold': 80})
            self.assertTrue(result['allowed'])
            self.service.finish_effect('alice', consumer, 'above', 'succeeded', {'source_action': consumer})
            duplicate = self.service.begin_effect('alice', self.profile, consumer, 'above', {'score': 80, 'threshold': 80})
            self.assertFalse(duplicate['allowed'])
            self.assertEqual(duplicate['receipt'], {'source_action': consumer})
        for score in ['up', True, float('nan')]:
            with self.assertRaises(PreferenceError):
                self.service.begin_effect('alice', self.profile, 'bili_follow', 'bad', {'score': score, 'threshold': 80})
        self.save({'auto_collect_follow_enabled': False})
        result = self.service.begin_effect('alice', self.profile, 'bili_collect', 'new', {'score': 90, 'threshold': 80})
        self.assertEqual(result['reason'], 'disabled')
        self.assertEqual(result['version'], 1)

    def test_proactive_quota_concurrent_restarts_toggles_and_next_day(self):
        self.assertEqual(self.service.begin_effect('alice', self.profile, 'proactive', 'off', {})['reason'], 'disabled')
        self.save({'proactive_suggestions_enabled': True}, 'on')
        def reserve(index):
            return self.service.begin_effect('alice', self.profile, 'proactive', str(index), {'proposal': index})
        with ThreadPoolExecutor(max_workers=3) as workers:
            results = list(workers.map(reserve, range(3)))
        self.assertEqual(sum(r['allowed'] for r in results), 2)
        self.store.close()
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.service = PreferencesService(self.store, clock=lambda: self.now)
        self.save({'proactive_suggestions_enabled': False}, 'again-off')
        self.save({'proactive_suggestions_enabled': True}, 'again-on')
        self.assertEqual(reserve(4)['reason'], 'daily_limit')
        self.assertEqual(reserve(0)['reason'], 'duplicate')
        self.now = datetime(2026, 10, 26, 16, tzinfo=timezone.utc)  # Shanghai next day
        self.assertTrue(reserve(5)['allowed'])

    def test_host_only_ipc_adapter_binds_identity_and_timezone(self):
        host = CorePreferencesHost(self.store, {'test-scope': {'principal': 'alice', 'profile': self.profile}}, clock=lambda: self.now)
        calls = []
        class Boundary:
            def call(self, op, args):
                calls.append((op, args))
                return host.call(args, privileged=True)
        client = PreferencesClient(Boundary(), {'alice': 'test-scope'})
        # A different profile argument is never forwarded or made authoritative.
        self.assertEqual(client.get('alice', {'timezone': 'forged'})['timezone'], 'Asia/Shanghai')
        client.save('alice', None, {'proactive_suggestions_enabled': True}, expected_version=0, request_key='ipc')
        self.assertEqual(client.begin_effect('alice', None, 'proactive', 'p', {})['version'], 1)
        client.finish_effect('alice', 'proactive', 'p', 'succeeded', {'native': 'receipt'})
        self.assertEqual(calls[-1][0], 'ui26_preferences')
        self.assertNotIn('principal', calls[-1][1]['args'])
        request = {'selector': 'test-scope', 'operation': 'get', 'args': {}}
        self.assertEqual(host.call(request)['preference_error']['status'], 403)
        forged = {**request, 'args': {'principal': 'bob'}}
        self.assertEqual(host.call(forged, privileged=True)['preference_error']['code'], 'INVALID_INPUT')
        with self.assertRaises(PreferenceError):
            client.get('bob', self.profile)


if __name__ == '__main__':
    unittest.main()
