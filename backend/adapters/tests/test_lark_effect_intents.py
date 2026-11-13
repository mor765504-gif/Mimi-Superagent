"""Process restart regressions over real StateStore and a local fake transport."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta

from adapters.lark_status import cli
from adapters.lark_status.lark import LarkRejected, LarkUnknown
from adapters.lark_status.state import StateStore
from adapters.tests.test_lark_status import FakeCore, FakeLark, NOW, at, fixture


def process_attempt(directory, phase, fault, transition):
    root = Path(directory)
    store = StateStore(root / 'state.json')
    calls = root / 'calls.jsonl'

    class Transport(FakeLark):
        def send_card(self, chat_id, card, uuid):
            with calls.open('a') as stream:
                stream.write(json.dumps([chat_id, card, uuid]) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            if fault == 'crash':
                os._exit(73)  # remote accepted, no response/save in the caller
            return 'om_' + uuid

    if phase == 'seed':
        cli.run_once(FakeCore(at(fixture('all_ok'), NOW)), Transport(), store, 'oc_chat', NOW)
        calls.unlink()
        return
    if fault == 'save':
        original = store.save
        def fail_after_effect(state):
            if calls.exists():
                raise OSError('injected save after acceptance')
            original(state)
        store.save = fail_after_effect
    now = NOW + timedelta(minutes=1 if phase == 'first' else 5)
    transport = Transport()
    if transition == 'replace' and phase == 'first':
        transport.update_errors = [LarkRejected(230031, 'old current expired')]
    cli.run_once(FakeCore(at(fixture('degraded' if transition is True else 'all_ok'), now)),
                 transport, store, 'oc_chat', now)


class EffectIntentRestartTests(unittest.TestCase):
    def attempt(self, directory, phase, fault='', transition=False):
        script = ('from adapters.tests.test_lark_effect_intents import process_attempt; '
                  'process_attempt(*__import__("json").loads(__import__("sys").argv[1]))')
        return subprocess.run([sys.executable, '-c', script,
            json.dumps([str(directory), phase, fault, transition])], capture_output=True, text=True)

    def check_restart(self, fault, transition):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if transition:
                seeded = self.attempt(root, 'seed')
                self.assertEqual(seeded.returncode, 0, seeded.stderr)
            first = self.attempt(root, 'first', fault, transition)
            self.assertEqual(first.returncode, 73 if fault == 'crash' else 1, first.stderr)
            second = self.attempt(root, 'restart', transition=transition)
            self.assertEqual(second.returncode, 0, second.stderr)
            calls = [json.loads(line) for line in (root/'calls.jsonl').read_text().splitlines()]
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0], calls[1], 'restart must use original target, exact body and UUID')
            state = StateStore(root/'state.json').load()
            self.assertIsNone(state.get('pending_current'))
            self.assertIsNone(state['pending_notification'])
            self.assertEqual(state['notified']['moodle'], 'red' if transition is True else 'green')

    def test_current_accepted_then_process_exit(self):
        self.check_restart('crash', False)

    def test_current_accepted_then_save_failure(self):
        self.check_restart('save', False)

    def test_transition_accepted_then_process_exit(self):
        self.check_restart('crash', True)

    def test_transition_accepted_then_save_failure(self):
        self.check_restart('save', True)

    def test_replacement_accepted_then_process_exit(self):
        self.check_restart('crash', 'replace')

    def test_replacement_accepted_then_save_failure(self):
        self.check_restart('save', 'replace')


class EffectIntentBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = StateStore(Path(self.temp.name)/'state.json')
        self.lark = FakeLark()

    def run_at(self, minutes=0, response='all_ok', target='oc_chat'):
        now = NOW + timedelta(minutes=minutes)
        return cli.run_once(FakeCore(at(fixture(response), now)), self.lark,
                            self.store, target, now)

    def make_unknown(self, notification=False):
        if notification:
            self.run_at()
        self.lark.send_errors = [LarkUnknown('original timeout')]
        result = self.run_at(1, 'degraded' if notification else 'all_ok')
        self.assertEqual(result['notification' if notification else 'current'], 'unknown')
        key = 'pending_notification' if notification else 'pending_current'
        return key, self.store.load()[key]

    def test_save_failure_before_first_effect(self):
        with unittest.mock.patch.object(self.store, 'save', side_effect=OSError('pre-effect save')):
            with self.assertRaisesRegex(OSError, 'pre-effect save'):
                self.run_at()
        self.assertEqual(self.lark.calls, [])

    def test_notification_save_failure_prevents_send(self):
        self.run_at()
        with unittest.mock.patch.object(self.store, 'save', side_effect=OSError('pre-effect save')):
            with self.assertRaisesRegex(OSError, 'pre-effect save'):
                self.run_at(1, 'degraded')
        self.assertEqual([call[0] for call in self.lark.calls], ['send', 'update'])

    def test_unknown_expiry_and_clock_rollback_preserve_binding(self):
        for notification in (False, True):
            with self.subTest(notification=notification):
                self.store.path.unlink(missing_ok=True)
                self.lark = FakeLark()
                key, original = self.make_unknown(notification)
                for minutes in (61, 0, 120):
                    self.lark.calls.clear()
                    self.run_at(minutes, 'degraded' if notification else 'all_ok')
                    self.assertFalse(any(call[0] == 'send' for call in self.lark.calls))
                    self.assertEqual(self.store.load()[key], original)

    def test_unknown_then_rejection_retains_first_unknown_and_original_interval(self):
        for notification in (False, True):
            with self.subTest(notification=notification):
                self.store.path.unlink(missing_ok=True)
                self.lark = FakeLark()
                key, original = self.make_unknown(notification)
                self.lark.send_errors = [LarkRejected(230001, 'retry rejected')]
                result = self.run_at(2, 'degraded' if notification else 'all_ok')
                self.assertEqual(result['notification' if notification else 'current'], 'unknown')
                retained = self.store.load()[key]
                for field in ('card', 'chat_id', 'uuid', 'as_of', 'first_attempt_at',
                              'retry_deadline', 'first_unknown'):
                    self.assertEqual(retained[field], original[field])
                self.assertEqual(retained['last_attempt_outcome'], 'rejected')
                self.lark.calls.clear()
                self.run_at(62, 'degraded' if notification else 'all_ok')
                self.assertFalse(any(call[0] == 'send' for call in self.lark.calls))
                self.assertEqual(self.store.load()[key], retained)

    def test_resolved_unknown_allows_later_required_replacement(self):
        self.make_unknown()
        self.assertEqual(self.run_at(2)['current'], 'ok')
        self.lark.update_errors = [LarkRejected(230031, 'expired')]
        self.assertEqual(self.run_at(3)['current'], 'ok')
        self.assertIsNone(self.store.load()['pending_current'])

    def test_target_change_cannot_rebind_unknown(self):
        key, original = self.make_unknown()
        self.lark.calls.clear()
        self.run_at(2, target='other_chat')
        self.assertEqual(self.lark.calls, [])
        self.assertEqual(self.store.load()[key], original)

    def test_legacy_notification_cannot_acquire_fresh_clock_or_target(self):
        self.run_at()
        state = self.store.load()
        original = dict(uuid='old-uuid', card={'original': True}, as_of='old', colours={'moodle':'red'})
        state['pending_notification'] = original
        self.store.save(state)
        self.lark.calls.clear()
        self.run_at(2, 'degraded')
        self.assertFalse(any(call[0] == 'send' for call in self.lark.calls))
        self.assertEqual(self.store.load()['pending_notification'], original)

    def test_legacy_current_unknown_cannot_become_fresh_after_log_pruning(self):
        from adapters.lark_status.state import empty_state
        state = empty_state()
        original = dict(kind='current_send', outcome='unknown', at=NOW.isoformat(),
                        snapshot_as_of='old', detail='original lost response')
        state['deliveries'] = [original]
        with self.store.locked():
            self.store.save(state)
        self.run_at(2)
        self.assertEqual(self.lark.calls, [])
        pending = self.store.load()['pending_current']
        self.assertEqual(pending['legacy_deliveries'], [original])
        state = self.store.load()
        state['deliveries'] = [dict(kind='other', outcome='ok') for _ in range(60)]
        self.store.save(state)
        self.run_at(3)
        self.assertEqual(self.store.load()['pending_current'], pending)
        self.assertEqual(self.lark.calls, [])

    def test_repeated_snapshot_still_reconciles_pending_notification(self):
        self.make_unknown(notification=True)
        result = cli.run_once(FakeCore(at(fixture('degraded'), NOW + timedelta(minutes=1))),
                              self.lark, self.store, 'oc_chat', NOW + timedelta(minutes=2))
        self.assertEqual(result['notification'], 'ok')
        self.assertEqual(result['current'], 'stale_skipped')
        self.assertIsNone(self.store.load()['pending_notification'])

    def test_original_window_counts_time_spent_saving(self):
        self.make_unknown()
        self.lark.calls.clear()
        with unittest.mock.patch.object(cli.time, 'monotonic', side_effect=[0, 0, 3601]):
            self.run_at(2)
        self.assertEqual(self.lark.calls, [])
        self.assertEqual(self.store.load()['pending_current']['first_attempt_at'],
                         (NOW + timedelta(minutes=1)).isoformat())

    def test_normal_patch_does_not_create_or_save_intent(self):
        self.run_at()
        with unittest.mock.patch.object(self.store, 'save', wraps=self.store.save) as saved:
            self.run_at(1)
        self.assertEqual(saved.call_count, 1)
        self.assertEqual([call[0] for call in self.lark.calls], ['send', 'update'])

    def test_pending_current_is_frozen_without_changing_old_receipt_fields(self):
        from adapters.lark_status.state import empty_state, protected_state
        state = empty_state()
        old = protected_state(state)
        self.assertEqual(set(old['fields']), {'current', 'pending_notification', 'notified', 'last_as_of'})
        state['pending_current'] = {'uuid':'original', 'outcome':'unknown'}
        protected = protected_state(state)
        self.assertEqual({k:v for k,v in protected['fields'].items() if k != 'pending_current'}, old['fields'])
        state['pending_current']['uuid'] = 'changed'
        self.assertNotEqual(protected_state(state), protected)

    def test_new_pending_current_survives_real_backup_restore_and_quarantine(self):
        from adapters.tests.test_lark_status import RecoveredLarkConsumerTests
        from deploy.mimi_cli.install import install_fence
        from deploy.mimi_cli.recovery import backup_core_lark, restore_core_lark_isolated
        case = RecoveredLarkConsumerTests('test_unknown_zero_effects_before_and_after_authorization_immutable_old_day')
        case.setUp()
        self.addCleanup(case.doCleanups)
        state = case.old_store.load()
        original = cli._status_intent('current_send', 'oc_chat', {'original': True},
                                      'original-current-uuid', 'old', NOW)
        original['outcome'] = 'unknown'
        state['pending_current'] = original
        case.old_store.save(state)
        snapshot, target = case.base/'snapshot-new', case.base/'target-new'
        with install_fence(case.root) as fence:
            backed = backup_core_lark(case.root, snapshot, fence=fence,
                lark_state=case.old_store.path, lark_chat_id='oc_chat')
        self.assertEqual(backed['state'], 'backed_up_core_lark', backed)
        restored = restore_core_lark_isolated(snapshot, target)
        self.assertEqual(restored['state'], 'restored_offline_core_lark', restored)
        store = StateStore(target/'lark/state.json')
        self.assertEqual(store.load()['pending_current'], original)
        before = store.path.read_bytes()
        result = cli.run_once(FakeCore(AssertionError('no RPC during restored quarantine')),
                              self.lark, store, 'oc_chat', NOW + timedelta(minutes=2))
        self.assertTrue(result['blocked'])
        self.assertEqual(store.path.read_bytes(), before)
        self.assertEqual(self.lark.calls, [])
        state = store.load()
        state['pending_current']['uuid'] = 'tampered'
        store.save(state)
        self.assertEqual(store.recovery_check(store.load(), 'oc_chat', NOW, kind='current'),
                         'recovery_guard_or_current_authority_unavailable')


if __name__ == '__main__':
    unittest.main()
