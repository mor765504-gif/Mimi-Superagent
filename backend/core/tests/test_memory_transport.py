from core.tests.authority_fixture import client_for
"""Finite host-only memory IPC over genuine temporary AF_UNIX sockets."""
from datetime import datetime, timezone
from pathlib import Path
import os
import stat
import tempfile
import unittest
import threading
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import CoreServer
from assisthub_core.store import Store
from assisthub_core.memory_service import MemoryService
from assisthub_core.service_host import ServiceUnavailable, ServiceRejected


def _socket_tempdir():
    return tempfile.TemporaryDirectory(prefix='m1-', dir='/tmp')


class MemoryRecoveryTests(unittest.TestCase):
    """Real Core databases/readers; host controls are outside every Core package."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.live = Store(self.root/'live.db', self.root/'live-blobs')
        self.addCleanup(lambda: self.live.close() if not hasattr(self, 'authority') or self.authority.store is self.live else None)
        self.now = lambda: datetime.now(timezone.utc)

    def guarded(self, store=None):
        from assisthub_core.memory_service import MemoryAuthorityPort, MemoryRecoveryGuard
        if not hasattr(self, 'authority'):
            self.authority = MemoryAuthorityPort(self.live, control_path=self.root/'authority.json')
            self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-1')
        store = store or self.live
        guard = MemoryRecoveryGuard(store, authority=self.authority,
                                    control_path=self.root/(Path(store.db_path).stem+'-control.json'))
        if store is self.live:
            guard.initialize_live()
        return MemoryService(store, GRANTS, self.now, recovery_guard=guard)

    def call(self, service, op, **args):
        return service.call(op, args, 'opaque-a')

    def put(self, service, summary='sentinel original', **args):
        return self.call(service, 'upsert_context', subject_key='style', summary=summary, **args)

    def assert_reason(self, reason, fn, error=ServiceUnavailable):
        with self.assertRaises(error) as caught:
            fn()
        self.assertEqual(str(caught.exception), reason)
        self.assertNotIn('sentinel', str(caught.exception))

    def old_target(self, service):
        from assisthub_core import backup
        backup.snapshot(self.live.db_path, self.live.blob_dir, self.root/'old-package')
        self.assertTrue(backup.restore(self.root/'old-package', self.root/'target.db', self.root/'target-blobs'))
        target = Store(self.root/'target.db', self.root/'target-blobs')
        self.addCleanup(lambda: target.close())
        return self.guarded(target)

    def test_complete_request_replay_precedes_scope_cas_without_effects(self):
        from assisthub_core.context import request_digest
        service = self.guarded()
        args = dict(subject_key='style', summary='original', domain='study', importance='high',
                    lifecycle='stable', source='hermes:mimi_memory', source_ref='ref', valid_until='2099-01-01',
                    request_key='original', expected_version=0, expected_scope_revision='0')
        self.assertTrue(self.call(service, 'upsert_context', **args)['applied'])
        self.assertTrue(self.put(service, 'later', expected_version=1, expected_scope_revision='1')['applied'])

        def state():
            return (self.call(service, 'get_memory_snapshot'),
                    [tuple(r) for r in self.live.conn.execute('SELECT * FROM context_items')],
                    [tuple(r) for r in self.live.conn.execute('SELECT * FROM context_events')])

        before = state()
        for changed, reason in (({}, 'already_recorded'), ({'source_ref':'changed'}, 'idempotency_conflict'),
                                ({'expected_version':2}, 'idempotency_conflict'),
                                ({'expected_scope_revision':'2'}, 'idempotency_conflict'),
                                ({'request_key':'new'}, 'version_conflict')):
            receipt = self.call(service, 'upsert_context', **dict(args, **changed))
            self.assertEqual((receipt['applied'], receipt['reason']), (False, reason))
            self.assertEqual(state(), before)
        digest = request_digest('upsert_context', args, owner_ref='owner-a', scope='shared:preferences')
        lookup = dict(idempotency_key='original', payload_digest=digest)
        with patch.object(self.live, 'command', side_effect=AssertionError('read-only lookup wrote')):
            self.assertEqual(self.call(service, 'replay_status', **lookup), {'state':'recorded'})
            self.assertEqual(service.call('replay_status', lookup, 'opaque-read'), {'state':'recorded'})
            self.assertEqual(service.call('replay_status', lookup, 'opaque-b'), {'state':'unknown'})
            self.assertEqual(self.call(service, 'replay_status', **dict(lookup, payload_digest='0'*64)), {'state':'conflict'})
            self.assert_reason('memory_grant_denied', lambda: service.call('replay_status', lookup, 'opaque-write'), ServiceRejected)
        self.assertEqual(state(), before)
        forget = dict(subject_key='style', expected_version=2, expected_scope_revision='2', request_key='forget')
        self.assertTrue(self.call(service, 'withdraw_context', **forget)['applied'])
        before = state()
        receipt = self.call(service, 'upsert_context', **args)
        self.assertEqual((receipt['applied'], receipt['reason'], receipt['context']), (False, 'withdrawn', None))
        self.assertEqual(self.call(service, 'withdraw_context', **forget)['reason'], 'already_recorded')
        self.assertEqual(self.call(service, 'withdraw_context', **dict(forget, expected_scope_revision='3'))['reason'],
                         'idempotency_conflict')
        self.assertEqual(self.call(service, 'replay_status', **lookup), {'state':'conflict'})
        self.assertEqual(state(), before)
        for invalid in ({'payload_digest':'bad'}, {'idempotency_key':''}, {'payload_digest':None}, {'extra':True}):
            with self.subTest(invalid=invalid), self.assertRaises(contracts.ContractError):
                self.call(service, 'replay_status', **dict(lookup, **invalid))
        service.recovery_guard.control_path.unlink()
        self.assert_reason('memory_recovery_quarantined', lambda: self.call(service, 'replay_status', **lookup))

    def test_default_guard_is_fail_closed(self):
        service = MemoryService(self.live, GRANTS, self.now)
        for op, args in [('get_context', {}), ('get_memory_snapshot', {}),
                         ('upsert_context', dict(subject_key='s', summary='sentinel'))]:
            self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, op, **args))

    def _assert_invalid_decision_preserves_paused_writer(self, ticket_kind):
        from dataclasses import replace
        service = self.guarded()
        self.put(service, 'healthy memory')
        guard = service.recovery_guard
        lifetime = guard._target_lifetime
        a_probe, b_progress, a_finished = (threading.Event() for _ in range(3))
        armed = threading.Event()
        decisions, errors, rejected = [], [], []
        seek = os.lseek

        def paused_seek(fd, offset, whence):
            result = seek(fd, offset, whence)
            if fd == lifetime._owned_fd and whence == os.SEEK_SET:
                if threading.current_thread() is thread_a and armed.is_set():
                    armed.clear()
                    self.assertGreater(guard._target_mutex.local.depth, 0)
                    a_probe.set()
                    if not b_progress.wait(5):
                        raise AssertionError('B did not reject or reach the competing probe')
                elif threading.current_thread() is thread_b and not a_finished.is_set():
                    # On the broken implementation, B changes the REAL shared
                    # offset before A checks it. Hold B until A has observed it.
                    b_progress.set()
                    if not a_finished.wait(5):
                        raise AssertionError('A did not finish its probe')
            return result

        def legitimate_reader():
            try:
                with guard.scope_fence(store=self.live, owner_ref='owner-a',
                                       scope='shared:preferences') as decision:
                    decisions.append(decision)
                    armed.set()
                    guard.assert_current(decision)
            except Exception as exc:
                errors.append(exc)
            finally:
                a_finished.set()

        def invalid_reader():
            try:
                ticket = (object() if ticket_kind == 'unregistered' else
                          replace(decisions[0]) if ticket_kind == 'copied' else decisions[0])
                guard.assert_current(ticket)
            except ServiceUnavailable as exc:
                rejected.append(str(exc))
            except Exception as exc:
                errors.append(exc)
            finally:
                b_progress.set()

        thread_a = threading.Thread(target=legitimate_reader, daemon=True)
        thread_b = threading.Thread(target=invalid_reader, daemon=True)
        with patch('assisthub_core.memory_service.os.lseek', side_effect=paused_seek):
            thread_a.start()
            try:
                self.assertTrue(a_probe.wait(5), 'A did not pause inside its held writer probe')
                thread_b.start()
                thread_a.join(5)
                thread_b.join(5)
                self.assertFalse(thread_a.is_alive())
                self.assertFalse(thread_b.is_alive())
            finally:
                b_progress.set()
                a_finished.set()
                thread_a.join(5)
                if thread_b.ident is not None:
                    thread_b.join(5)

        self.assertEqual(self.live.conn.execute('SELECT 1').fetchone()[0], 1)
        self.assertFalse(lifetime.closed, 'invalid decision permanently revoked a healthy Store')
        self.assertEqual(errors, [])
        self.assertEqual(rejected, ['memory_recovery_fence_changed'])
        self.assertEqual(self.call(service, 'get_context')[0]['summary'], 'healthy memory')
        self.assertEqual(guard.status()['state'], 'READY')
        self.assertEqual(guard.status()['blockers'], [])

    def test_unregistered_decision_does_not_revoke_paused_writer(self):
        self._assert_invalid_decision_preserves_paused_writer('unregistered')

    def test_copied_decision_does_not_revoke_paused_writer(self):
        self._assert_invalid_decision_preserves_paused_writer('copied')

    def test_cross_thread_decision_does_not_revoke_paused_writer(self):
        self._assert_invalid_decision_preserves_paused_writer('cross-thread')

    def test_closed_target_reopen_rejects_old_guard_reads_and_status(self):
        service = self.guarded()
        self.put(service)
        restored = self.old_target(service)
        guard = restored.recovery_guard
        receipt = guard.reconcile(guard.begin_restore(recovery_id='target', snapshot_manifest={}))
        self.assertEqual(guard.activate(receipt)['state'], 'READY')
        self.assertEqual(len(self.call(restored, 'get_context')), 1)
        restored.store.close()
        replacement = Store(restored.store.db_path, restored.store.blob_dir)
        self.addCleanup(replacement.close)
        # Before the fix the target had no close wrapper. Avoid a second raw
        # close of its recycled descriptor during test cleanup.
        self.addCleanup(lambda: setattr(restored.store, 'close', lambda: None))
        for op in ('get_context', 'get_memory_snapshot'):
            with self.subTest(op=op):
                self.assert_reason('memory_current_authority_unavailable', lambda: self.call(restored, op))
        status = guard.status()
        self.assertEqual(status['state'], 'QUARANTINED')
        self.assertEqual(status['authority_state'], 'unavailable')
        self.assertIn('memory_current_authority_unavailable', status['blockers'])
        self.assertEqual(self.authority.identity()['authority_epoch'], 'continuity-1')

    def test_connection_only_close_still_releases_writer_resources(self):
        from assisthub_core.memory_service import MemoryAuthorityPort, MemoryRecoveryGuard
        from assisthub_core.store import WriterLockError
        for check_identity in (True, False):
            with self.subTest(check_identity=check_identity):
                store = Store(self.root/('closed-%s.db' % check_identity), self.root/'closed-blobs')
                authority = MemoryAuthorityPort(store, control_path=self.root/'closed-authority.json')
                authority.establish_current(authority_id='closed-test', authority_epoch='1')
                guard = MemoryRecoveryGuard(store, authority=authority, control_path=self.root/'closed-control.json')
                if guard.control_path.exists():
                    guard.control_path.unlink()
                guard.initialize_live()
                service = MemoryService(store, GRANTS, self.now, recovery_guard=guard)
                self.addCleanup(store.close)
                store.conn.close()
                if check_identity:
                    self.assert_reason('memory_current_authority_unavailable', authority.identity)
                store.close()
                try:
                    replacement = Store(store.db_path, store.blob_dir)
                except WriterLockError:
                    # Release the RED implementation's leaked resources.
                    Store.close(store)
                    raise
                self.addCleanup(replacement.close)
                self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, 'get_context'))
                store.close()
                self.assertTrue(replacement.command('upsert_context', {'subject_key':'new', 'summary':'new legal'})['applied'])
                with self.assertRaises(WriterLockError):
                    Store(replacement.db_path, replacement.blob_dir)

    def test_snapshot_rejects_activated_target_before_quiescing(self):
        import time
        restored = self.old_target(self.guarded())
        guard = restored.recovery_guard
        receipt = guard.reconcile(guard.begin_restore(recovery_id='target', snapshot_manifest={}))
        guard.activate(receipt)
        before = guard._control()
        def snapshot():
            with guard.snapshot_fence(recovery_id='backup', expected_epoch=before['store_epoch'],
                                      mode='reject', deadline=time.monotonic()+2):
                self.fail('non-live backup must not issue a ticket')
        self.assert_reason('memory_current_authority_unavailable', snapshot)
        self.assertEqual(guard._control(), before)
        self.assertIsNone(guard._quiescing)
        self.assertEqual(guard.status()['state'], 'READY')
        self.call(restored, 'get_context')

    def test_quiescing_directory_sync_failure_retains_safe_retry(self):
        import os
        import time
        guard = self.guarded().recovery_guard
        epoch = guard._control()['store_epoch']
        fsync = os.fsync
        published = []
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                published.append(guard._control())
                raise OSError('injected directory fsync failure')
            return fsync(fd)
        with patch('assisthub_core.memory_service.os.fsync', side_effect=fail_directory), \
             patch.object(guard, '_full_proof', side_effect=ServiceUnavailable('memory_current_authority_unavailable')):
            with self.assertRaisesRegex(OSError, 'injected directory fsync failure'):
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('failed persistence must not issue a ticket')
        self.assertEqual(published[0]['state'], 'QUIESCING')
        self.assertIsNone(guard._snapshot)
        self.assertEqual(guard._control()['state'], 'QUIESCING')
        self.assertIsNotNone(guard._quiescing)
        guard.initialize_live()
        self.assertEqual(guard._control()['state'], 'READY')
        self.assertIsNone(guard._quiescing)

    def test_quiescing_directory_open_failure_reproves_before_resume(self):
        import os
        import time
        guard = self.guarded().recovery_guard
        before = guard._control()
        open_fd = os.open
        original = guard._full_proof
        proofs = []
        def fail_directory(path, flags, *args, **kwargs):
            if Path(path) == guard.control_path.parent and flags == os.O_RDONLY and not proofs:
                self.assertEqual(guard._control()['state'], 'QUIESCING')
                raise OSError('injected directory open failure')
            return open_fd(path, flags, *args, **kwargs)
        def prove():
            proofs.append(True)
            return original()
        with patch('assisthub_core.memory_service.os.open', side_effect=fail_directory), \
             patch.object(guard, '_full_proof', side_effect=prove):
            with self.assertRaisesRegex(OSError, 'injected directory open failure'):
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=before['store_epoch'],
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('failed persistence must not issue a ticket')
        self.assertTrue(proofs)
        self.assertIsNone(guard._quiescing)
        guard.initialize_live()
        self.assertEqual(guard._control(), before)

    def test_target_connection_or_object_replacement_rejects_old_guard(self):
        from assisthub_core.store import open_reader
        restored = self.old_target(self.guarded())
        guard = restored.recovery_guard
        guard.activate(guard.reconcile(guard.begin_restore(recovery_id='target', snapshot_manifest={})))
        connection = restored.store.conn
        replacement_connection = open_reader(restored.store.db_path)
        self.addCleanup(replacement_connection.close)
        with patch.object(restored.store, 'conn', replacement_connection):
            self.assert_reason('memory_current_authority_unavailable', lambda: self.call(restored, 'get_context'))
            self.assertEqual(guard.status()['state'], 'QUARANTINED')
        self.assertIs(restored.store.conn, connection)
        restored.store.close()
        replacement = Store(restored.store.db_path, restored.store.blob_dir)
        self.addCleanup(replacement.close)
        with patch.object(guard, 'store', replacement):
            self.assert_reason('memory_current_authority_unavailable', lambda: self.call(restored, 'get_context'))
            self.assertEqual(guard.status()['state'], 'QUARANTINED')

    def test_quiescing_sync_failure_retry_rejects_changed_binding_or_epoch(self):
        import time
        from assisthub_core.memory_service import MemoryAuthorityPort, MemoryRecoveryGuard
        self.guarded()
        fsync = os.fsync
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError('injected directory fsync failure')
            return fsync(fd)
        for change in ('new-guard', 'authority-epoch', 'authority-object', 'new-restore'):
            with self.subTest(change=change):
                guard = MemoryRecoveryGuard(self.live, authority=self.authority,
                                            control_path=self.root/(change+'-control.json'))
                guard.initialize_live()
                epoch = guard._control()['store_epoch']
                with patch('assisthub_core.memory_service.os.fsync', side_effect=fail_directory), \
                     patch.object(guard, '_full_proof', side_effect=ServiceUnavailable('memory_current_authority_unavailable')):
                    with self.assertRaisesRegex(OSError, 'injected directory fsync failure'):
                        with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                                  mode='reject', deadline=time.monotonic()+2):
                            self.fail('failed persistence must not issue a ticket')
                before = guard._control()
                if change == 'new-guard':
                    guard = MemoryRecoveryGuard(self.live, authority=self.authority, control_path=guard.control_path)
                    reason = 'memory_recovery_quarantined'
                elif change == 'authority-epoch':
                    self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-2')
                    reason = 'memory_recovery_fence_changed'
                elif change == 'authority-object':
                    guard.authority = MemoryAuthorityPort(self.live, control_path=self.authority.control_path)
                    reason = 'memory_recovery_fence_changed'
                else:
                    ticket = guard.begin_restore(recovery_id='new-restore', snapshot_manifest={})
                    before = guard._control()
                    self.assertNotEqual(ticket.store_epoch, epoch)
                    reason = 'memory_recovery_quarantined'
                self.assert_reason(reason, guard.initialize_live)
                self.assertEqual(guard._control(), before)

    def test_closed_writer_fd_reuse_does_not_revive_authority(self):
        service = self.guarded()
        old_fd = self.live._lock_fd
        self.live.close()
        replacement = Store(self.live.db_path, self.live.blob_dir)
        # Prevent the pre-repair Store.close cleanup from closing the reused fd.
        self.addCleanup(lambda: setattr(self.live, 'close', lambda: None))
        self.addCleanup(replacement.close)
        self.assertEqual(replacement._lock_fd, old_fd)
        self.assert_reason('memory_current_authority_unavailable', self.authority.identity)
        self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, 'get_context'))
        self.live.close()  # Must not close/unlock the new writer's reused fd.
        self.assertTrue(replacement.command('upsert_context', {'subject_key':'new', 'summary':'new legal'})['applied'])
        from assisthub_core.store import WriterLockError
        with self.assertRaises(WriterLockError):
            Store(replacement.db_path, replacement.blob_dir)

    def test_captured_close_and_replaced_store_revoke_authority(self):
        captured_close = self.live.close
        service = self.guarded()
        captured_close()  # A host reference obtained before wrapper installation.
        replacement = Store(self.live.db_path, self.live.blob_dir)
        self.addCleanup(replacement.close)
        self.addCleanup(lambda: setattr(self.live, 'close', lambda: None))
        self.live.close()  # Captured close must also revoke the wrapped close.
        self.assert_reason('memory_current_authority_unavailable', self.authority.identity)
        self.assertTrue(replacement.command('upsert_context', {'subject_key':'new', 'summary':'new legal'})['applied'])
        self.authority.store = replacement
        self.assert_reason('memory_current_authority_unavailable', self.authority.identity)
        self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, 'get_context'))

    def test_reconcile_reentrant_restore_preserves_new_epoch(self):
        for fail_proof in (False, True):
            with self.subTest(fail_proof=fail_proof):
                service = self.guarded()
                restored = self.old_target(service) if not hasattr(self, 'race_target') else self.race_target
                self.race_target = restored
                guard = restored.recovery_guard
                ticket = guard.begin_restore(recovery_id='first', snapshot_manifest={})
                original = guard._full_proof
                newer = []
                def reenter():
                    proof = original()
                    newer.append(guard.begin_restore(recovery_id='second', snapshot_manifest={}))
                    if fail_proof:
                        raise ServiceUnavailable('memory_current_authority_unavailable')
                    return proof
                with patch.object(guard, '_full_proof', side_effect=reenter):
                    self.assert_reason('memory_recovery_fence_changed', lambda: guard.reconcile(ticket))
                record = guard._control()
                self.assertEqual((record['store_epoch'], record['recovery_id'], record['state']),
                                 (newer[0].store_epoch, 'second', 'QUARANTINED'))
                self.assertIsNone(guard._receipt)
                guard.reconcile(newer[0])

    def test_activate_reentrant_restore_preserves_new_epoch(self):
        service = self.guarded()
        guard = self.old_target(service).recovery_guard
        for fail_proof in (False, True):
            with self.subTest(fail_proof=fail_proof):
                ticket = guard.begin_restore(recovery_id='first', snapshot_manifest={})
                receipt = guard.reconcile(ticket)
                original = guard._full_proof
                newer = []
                def reenter():
                    proof = original()
                    newer.append(guard.begin_restore(recovery_id='second', snapshot_manifest={}))
                    if fail_proof:
                        raise ServiceUnavailable('memory_current_authority_unavailable')
                    return proof
                with patch.object(guard, '_full_proof', side_effect=reenter):
                    self.assert_reason('memory_recovery_fence_changed', lambda: guard.activate(receipt))
                record = guard._control()
                self.assertEqual((record['store_epoch'], record['recovery_id'], record['state']),
                                 (newer[0].store_epoch, 'second', 'QUARANTINED'))
                self.assertIsNone(guard._receipt)
                guard.reconcile(newer[0])

    def test_snapshot_pre_ticket_transient_proof_failure_recovers_live(self):
        import time
        service = self.guarded()
        guard = service.recovery_guard
        epoch = guard._control()['store_epoch']
        original = guard._full_proof
        attempts = []
        def transient():
            attempts.append(True)
            if len(attempts) == 1:
                raise ServiceUnavailable('memory_current_authority_unavailable')
            return original()
        with patch.object(guard, '_full_proof', side_effect=transient):
            def snapshot():
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('failed proof must not issue a ticket')
            self.assert_reason('memory_current_authority_unavailable', snapshot)
        self.assertEqual(guard._control()['state'], 'READY')
        self.call(service, 'get_context')
        with guard.snapshot_fence(recovery_id='retry', expected_epoch=epoch,
                                  mode='reject', deadline=time.monotonic()+2) as ticket:
            self.assertEqual(guard.snapshot_manifest(ticket)['recovery_id'], 'retry')

    def test_snapshot_pre_ticket_persistent_failure_has_safe_retry(self):
        import time
        service = self.guarded()
        guard = service.recovery_guard
        epoch = guard._control()['store_epoch']
        with patch.object(guard, '_full_proof', side_effect=ServiceUnavailable('memory_current_authority_unavailable')):
            def snapshot():
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('failed proof must not issue a ticket')
            self.assert_reason('memory_current_authority_unavailable', snapshot)
        self.assertEqual(guard._control()['state'], 'QUIESCING')
        self.assert_reason('memory_recovery_quarantined', lambda: self.call(service, 'get_context'))
        # Host provisioning can retry only this guard's unissued live fence.
        guard.initialize_live()
        self.assertEqual(guard._control()['state'], 'READY')
        self.call(service, 'get_context')

    def test_status_checks_real_scope_completeness(self):
        service = self.guarded()
        self.put(service)
        with self.live._lock:
            self.live.conn.execute('DELETE FROM context_events')
        status = service.recovery_guard.status()
        self.assertNotEqual(status['state'], 'READY')
        self.assertEqual(status['authority_state'], 'incomplete')
        self.assertIn('memory_authority_incomplete', status['blockers'])

    def _assert_snapshot_authority_change_refused(self, *, authority_id, authority_epoch):
        import time
        from assisthub_core import backup
        service = self.guarded()
        self.put(service)
        guard = service.recovery_guard
        original_control = guard.control_path.read_bytes()
        epoch = guard._control()['store_epoch']
        mutex, lock_fd = self.live._lock, self.live._lock_fd
        lifetime = guard._target_lifetime
        changes = self.live.conn.total_changes
        self.authority.establish_current(authority_id=authority_id, authority_epoch=authority_epoch)
        authority_control = self.authority.control_path.read_bytes()
        status = guard.status()
        self.assertEqual(status['state'], 'QUARANTINED')
        self.assertEqual(status['store_epoch'], epoch)
        published = []
        for mode in ('reject', 'drain'):
            def snapshot():
                with guard.snapshot_fence(recovery_id='stale-'+mode, expected_epoch=epoch,
                        mode=mode, deadline=time.monotonic()+2) as ticket:
                    published.append(guard.snapshot_manifest(ticket))
            self.assert_reason('memory_recovery_fence_changed', snapshot)
        self.assertEqual(published, [])
        self.assertIsNone(guard._snapshot)
        self.assertIsNone(guard._quiescing)
        self.assertEqual(guard.control_path.read_bytes(), original_control)
        self.assertEqual(self.authority.control_path.read_bytes(), authority_control)
        destination = self.root/'stale-package'
        self.assert_reason('memory_recovery_fence_changed', lambda: backup.snapshot(
            self.live.db_path, self.live.blob_dir, destination, recovery_guard=guard))
        self.assertFalse(destination.exists())
        self.assertEqual(guard.control_path.read_bytes(), original_control)
        # Read refusal may persist quarantine; it must never rebind stale control.
        self.assert_reason('memory_recovery_fence_changed', lambda: self.call(service, 'get_context'))
        saved = guard._control()
        self.assertEqual(saved['state'], 'QUARANTINED')
        self.assertEqual((saved['authority_id'], saved['authority_epoch']), ('host-writer', 'continuity-1'))
        self.assertEqual(self.live.conn.total_changes, changes)
        self.assertFalse(self.live.conn.in_transaction)
        self.assertIs(self.live._lock, mutex)
        self.assertEqual(self.live._lock_fd, lock_fd)
        self.assertFalse(lifetime.closed)
        self.assertFalse(lifetime.resources_released)
        progress = []
        def original_writer():
            acquired = mutex.acquire(timeout=1)
            try:
                if acquired:
                    progress.append(self.live.conn.execute('SELECT 1').fetchone()[0])
            finally:
                if acquired: mutex.release()
        worker = threading.Thread(target=original_writer)
        worker.start(); worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(progress, [1])
        self.assertEqual(guard.status()['state'], 'QUARANTINED')

    def test_snapshot_refuses_changed_authority_epoch_without_quiescing(self):
        self._assert_snapshot_authority_change_refused(
            authority_id='host-writer', authority_epoch='continuity-2')

    def test_snapshot_refuses_changed_authority_id_without_quiescing(self):
        self._assert_snapshot_authority_change_refused(
            authority_id='replacement-writer', authority_epoch='continuity-1')

    def test_snapshot_manifest_rechecks_persistent_authority_binding(self):
        import time
        from assisthub_core.memory_service import MemoryAuthorityPort, MemoryRecoveryGuard, _write_control
        for field in ('authority_id', 'authority_epoch'):
            with self.subTest(field=field):
                live = Store(self.root/(field+'.db'), self.root/(field+'-blobs'))
                authority = MemoryAuthorityPort(live, control_path=self.root/(field+'-authority.json'))
                guard = MemoryRecoveryGuard(live, authority=authority,
                                            control_path=self.root/(field+'-control.json'))
                self.addCleanup(lambda live=live:live.close())
                authority.establish_current(authority_id='current-id', authority_epoch='current-epoch')
                guard.initialize_live()
                changes, mutex, lock_fd = live.conn.total_changes, live._lock, live._lock_fd
                published = []
                with self.assertRaisesRegex(ServiceUnavailable, 'memory_recovery_fence_changed'):
                    with guard.snapshot_fence(recovery_id='publication', expected_epoch=guard.status()['store_epoch'],
                            mode='reject', deadline=time.monotonic()+2) as ticket:
                        record = guard._control()
                        _write_control(guard.control_path, dict(record, **{field:'stale-binding'}))
                        self.assert_reason('memory_recovery_fence_changed',
                            lambda: published.append(guard.snapshot_manifest(ticket)))
                self.assertEqual(published, [])
                self.assertIsNone(guard._snapshot)
                self.assertEqual(guard._control()[field], 'stale-binding')
                self.assertEqual(guard.status()['state'], 'QUARANTINED')
                self.assertEqual(live.conn.total_changes, changes)
                self.assertIs(live._lock, mutex)
                self.assertEqual(live._lock_fd, lock_fd)
                self.assertFalse(guard._target_lifetime.closed)

    def test_status_checks_control_authority_epoch(self):
        guard = self.guarded().recovery_guard
        self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-2')
        status = guard.status()
        self.assertNotEqual(status['state'], 'READY')
        self.assertNotEqual(status['authority_state'], 'current')
        self.assertIn('memory_recovery_fence_changed', status['blockers'])

    def test_snapshot_failed_proof_cannot_resume_new_restore(self):
        import time
        guard = self.guarded().recovery_guard
        epoch = guard._control()['store_epoch']
        newer = []
        def reenter():
            newer.append(guard.begin_restore(recovery_id='new-restore', snapshot_manifest={}))
            raise ServiceUnavailable('memory_current_authority_unavailable')
        with patch.object(guard, '_full_proof', side_effect=reenter):
            def snapshot():
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('must not issue a ticket')
            self.assert_reason('memory_current_authority_unavailable', snapshot)
        self.assertEqual(guard._control()['store_epoch'], newer[0].store_epoch)
        self.assertEqual(guard._control()['state'], 'QUARANTINED')
        self.assert_reason('memory_recovery_quarantined', guard.initialize_live)
        self.assertIs(guard._restore, newer[0])

    def test_snapshot_retry_requires_original_authority_and_host_token(self):
        import time
        from assisthub_core.memory_service import MemoryRecoveryGuard
        guard = self.guarded().recovery_guard
        epoch = guard._control()['store_epoch']
        with patch.object(guard, '_full_proof', side_effect=ServiceUnavailable('memory_current_authority_unavailable')):
            def snapshot():
                with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch,
                                          mode='reject', deadline=time.monotonic()+2):
                    self.fail('must not issue a ticket')
            self.assert_reason('memory_current_authority_unavailable', snapshot)
        reopened = MemoryRecoveryGuard(self.live, authority=self.authority, control_path=guard.control_path)
        self.assert_reason('memory_recovery_quarantined', reopened.initialize_live)
        self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-2')
        self.assert_reason('memory_recovery_fence_changed', guard.initialize_live)
        self.assertEqual(guard._control()['state'], 'QUIESCING')

    def test_status_detects_reentrant_control_change_in_boundary(self):
        guard = self.guarded().recovery_guard
        original = guard._head
        newer = []
        def reenter(*args):
            head = original(*args)
            newer.append(guard.begin_restore(recovery_id='status-restore', snapshot_manifest={}))
            return head
        with patch.object(guard, '_head', side_effect=reenter):
            status = guard.status()
        self.assertEqual(status['state'], 'QUARANTINED')
        self.assertIn('memory_recovery_fence_changed', status['blockers'])
        self.assertEqual(guard._control()['store_epoch'], newer[-1].store_epoch)

    def test_status_reads_control_only_inside_original_writer_fence(self):
        import assisthub_core.memory_service as memory
        guard = self.guarded().recovery_guard
        original = memory._read_control
        def checked(path):
            self.assertGreater(getattr(self.live._lock.local, 'depth', 0), 0)
            return original(path)
        with patch.object(memory, '_read_control', side_effect=checked):
            status = guard.status()
        self.assertEqual(status['state'], 'READY')
        self.assertEqual(status['blockers'], [])

    def test_old_core_package_correction_withdrawal_and_positive_reader(self):
        from assisthub_core import backup
        service = self.guarded()
        self.put(service, expected_version=0)
        self.call(service, 'upsert_context', subject_key='kept', summary='sentinel outdated', expected_version=0)
        restored = self.old_target(service)
        self.put(service, 'sentinel corrected', expected_version=1)
        self.call(service, 'withdraw_context', subject_key='style', expected_version=2)
        self.call(service, 'upsert_context', subject_key='kept', summary='current legal', expected_version=1)
        guard = restored.recovery_guard
        ticket = guard.begin_restore(recovery_id='restore-1', snapshot_manifest={})
        for op, args in [('get_context', {}), ('get_context', {'include_historical': True}), ('get_memory_snapshot', {})]:
            self.assert_reason('memory_recovery_quarantined', lambda: self.call(restored, op, **args))
        self.assert_reason('memory_reconciliation_required', lambda: guard.reconcile(ticket))
        # B-ER uses the existing complete Core snapshot/restore, never number repair.
        backup.snapshot(self.live.db_path, self.live.blob_dir, self.root/'current-package')
        import sqlite3
        source = sqlite3.connect(self.root/'current-package'/'core.db')
        with restored.store._lock:
            source.backup(restored.store.conn)
        source.close()
        receipt = guard.reconcile(ticket)
        self.assertEqual(guard.status()['state'], 'READY_TO_ACTIVATE')
        # Exclusive host handoff precedes activation; old writer is retired.
        self.authority.handoff(restored.store, store_epoch=guard.status()['store_epoch'])
        guard.activate(receipt)
        snapshot = self.call(restored, 'get_memory_snapshot')
        self.assertEqual([r['summary'] for r in snapshot['facts']], ['current legal'])
        self.assertNotIn('sentinel', str(snapshot))
        self.assertNotIn('sentinel', str(self.call(restored, 'get_context', include_historical=True)))
        self.assertEqual(snapshot['recovery_guard']['scope_revision'], snapshot['scope_revision'])
        self.assertTrue(self.call(restored, 'upsert_context', subject_key='new', summary='new legal',
                                  expected_version=0, expected_scope_revision=snapshot['scope_revision'])['applied'])

    def test_missing_incomplete_binding_and_old_activation_proof(self):
        service = self.guarded()
        self.put(service)
        guard = service.recovery_guard
        original = self.authority.head
        with patch.object(self.authority, 'head', side_effect=OSError('sentinel secret')):
            self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, 'get_context'))
        with patch.object(self.authority, 'head', side_effect=lambda **kw: dict(original(**kw), complete=False)):
            self.assert_reason('memory_authority_incomplete', lambda: self.call(service, 'get_memory_snapshot'))
        with patch.object(self.authority, 'head', side_effect=lambda **kw: dict(original(**kw), owner_ref='wrong')):
            self.assert_reason('memory_authority_binding_mismatch', lambda: self.call(service, 'get_context'), ServiceRejected)
        restored = self.old_target(service)
        guard = restored.recovery_guard
        ticket = guard.begin_restore(recovery_id='r', snapshot_manifest={})
        receipt = guard.reconcile(ticket)
        self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-2')
        self.assert_reason('memory_recovery_fence_changed', lambda: guard.activate(receipt))
        self.assertNotEqual(guard.status()['state'], 'READY')
        self.assert_reason('memory_recovery_fence_changed', lambda: guard.activate(dict(store_epoch=receipt.store_epoch)))

    def test_same_revision_and_versions_do_not_prove_record_binding(self):
        service = self.guarded()
        self.put(service)
        restored = self.old_target(service)
        with restored.store._lock:
            restored.store.conn.execute("UPDATE context_items SET summary='forged same version'")
        ticket = restored.recovery_guard.begin_restore(recovery_id='r', snapshot_manifest={})
        self.assert_reason('memory_reconciliation_required', lambda: restored.recovery_guard.reconcile(ticket))

    def test_history_expiry_subjects_and_missing_control(self):
        service = self.guarded()
        self.put(service)
        self.call(service, 'close_context', subject_key='style', expected_version=1)
        self.call(service, 'upsert_context', subject_key='expired', summary='expired', valid_until='2000-01-01T00:00:00Z')
        head = self.authority.head(owner_ref='owner-a', scope='shared:preferences')
        self.assertEqual(set(head['subjects']), {'style', 'expired'})
        self.assertEqual(self.call(service, 'get_memory_snapshot')['facts'], [])
        service.recovery_guard.control_path.unlink()
        self.assert_reason('memory_recovery_quarantined', lambda: self.call(service, 'get_context', include_historical=True))

    def test_scope_cas_barrier_other_subject_and_direct_core_writer(self):
        service = self.guarded()
        self.put(service, expected_version=0)
        revision = self.call(service, 'get_memory_snapshot')['scope_revision']
        entered, done = threading.Event(), threading.Event()
        failures = []
        def writer():
            try:
                entered.set()
                self.live.command('upsert_context', {'subject_key': 'other', 'summary': 'other legal'},
                                  owner_ref='owner-a', scope='shared:preferences')
            except BaseException as exc:
                failures.append(exc)
            finally:
                done.set()
        worker = threading.Thread(target=writer)
        with service.recovery_guard.scope_fence(store=self.live, owner_ref='owner-a', scope='shared:preferences'):
            worker.start()
            self.assertTrue(entered.wait(2))
            self.assertFalse(done.wait(.05))
        self.assertTrue(done.wait(2))
        worker.join(2)
        self.assertEqual(failures, [])
        for op, args in [('upsert_context', {'summary': 'should not apply'}), ('close_context', {}), ('withdraw_context', {})]:
            result = self.call(service, op, subject_key='style', expected_version=1,
                               expected_scope_revision=revision, **args)
            self.assertEqual(result, dict(applied=False, reason='version_conflict', context=None))
        self.assertEqual(self.call(service, 'get_memory_snapshot')['facts'][1]['summary'], 'sentinel original')

    def test_scope_fence_blocks_writer_during_actual_reader(self):
        from assisthub_core import context
        service = self.guarded()
        self.put(service)
        entered, done = threading.Event(), threading.Event()
        original = context.get_memory_snapshot
        def concurrent_reader(*args, **kwargs):
            def writer():
                entered.set()
                self.live.command('withdraw_context', {'subject_key':'style', 'expected_version':1},
                                  owner_ref='owner-a', scope='shared:preferences')
                done.set()
            worker = threading.Thread(target=writer)
            self.worker = worker
            worker.start()
            self.assertTrue(entered.wait(2))
            self.assertFalse(done.wait(.05))
            return original(*args, **kwargs)
        with patch.object(context, 'get_memory_snapshot', side_effect=concurrent_reader):
            self.assertEqual(len(self.call(service, 'get_memory_snapshot')['facts']), 1)
        self.assertTrue(done.wait(2))
        self.worker.join(2)
        self.assertEqual(self.call(service, 'get_memory_snapshot')['facts'], [])

    def test_epoch_changes_during_read_discard_candidate(self):
        from assisthub_core import context
        service = self.guarded()
        self.put(service)
        original = context.get_context
        def changed(*args, **kwargs):
            rows = original(*args, **kwargs)
            service.recovery_guard.begin_restore(recovery_id='during-read', snapshot_manifest={})
            return rows
        with patch.object(context, 'get_context', side_effect=changed):
            self.assert_reason('memory_recovery_fence_changed', lambda: self.call(service, 'get_context'))

    def test_replay_withdrawn_and_subject_conflict_never_export_context(self):
        service = self.guarded()
        self.put(service, request_key='r', expected_version=0)
        conflict = self.put(service, 'different', expected_version=7)
        self.assertEqual(conflict['context'], None)
        self.call(service, 'withdraw_context', subject_key='style', expected_version=1)
        replay = self.put(service, request_key='r', expected_version=0)
        self.assertFalse(replay['applied'])
        self.assertIsNone(replay['context'])
        self.assertNotIn('sentinel', str(replay))

    def test_applied_write_then_verification_fails_keeps_fact_without_content(self):
        service = self.guarded()
        original = service.recovery_guard.assert_current
        command = self.live.command
        committed = False
        def write(*args, **kwargs):
            nonlocal committed
            receipt = command(*args, **kwargs)
            committed = True
            return receipt
        def fail_after_write(decision):
            original(decision)
            if committed:
                raise ServiceUnavailable('memory_recovery_fence_changed')
        with patch.object(service.recovery_guard, 'assert_current', side_effect=fail_after_write), \
             patch.object(self.live, 'command', side_effect=write):
            receipt = self.put(service, expected_version=0)
        self.assertTrue(receipt['applied'])
        self.assertIsNone(receipt['context'])
        self.assertIsNone(receipt['revision'])
        self.assertNotIn('sentinel', str(receipt))
        self.assertEqual(len(self.call(service, 'get_context')), 1)

    def test_snapshot_fence_ticket_and_abort_restore_stays_quarantined(self):
        service = self.guarded()
        guard = service.recovery_guard
        epoch = guard.status()['store_epoch']
        import time
        with guard.snapshot_fence(recovery_id='backup', expected_epoch=epoch, mode='reject', deadline=time.monotonic()+2) as ticket:
            manifest = guard.snapshot_manifest(ticket)
            self.assertEqual(manifest['domain'], 'memory')
            self.assert_reason('memory_recovery_quarantined', lambda: self.call(service, 'get_context'))
        self.assertEqual(guard.status()['state'], 'READY')
        self.assert_reason('memory_recovery_fence_changed', lambda: guard.snapshot_manifest(ticket))
        restore = guard.begin_restore(recovery_id='restore', snapshot_manifest=manifest)
        guard.abort(restore)
        self.assertEqual(guard.status()['state'], 'QUARANTINED')

    def test_expected_scope_revision_validation_and_envelope_unchanged(self):
        service = self.guarded()
        from assisthub_core.contracts import ContractError
        for revision in ('', '-1', '١', 1, True, '1.0', ' 1'):
            with self.assertRaises(ContractError):
                self.put(service, expected_scope_revision=revision)
        self.assertEqual(contracts.CAPABILITY_OUTCOMES, ('ok','partial','empty','unavailable','needs_authorization','running','failed','unknown'))
        envelope = contracts.make_tool_response('get_context', 'ok', self.now().isoformat(), data={}, capability_outcome='ok')
        self.assertEqual(envelope['contract_version'], '1.1')

    def test_restore_target_cannot_certify_itself_or_manifest_success(self):
        service = self.guarded()
        self.put(service)
        guard = service.recovery_guard
        ticket = guard.begin_restore(recovery_id='self-restore', snapshot_manifest={'allowed': True, 'complete': True})
        self.assert_reason('memory_current_authority_unavailable', lambda: guard.reconcile(ticket))
        self.assertEqual(guard.status()['state'], 'QUARANTINED')
        self.assertIsNone(guard.status()['active_provider_calls'])
        self.assertIsNone(guard.status()['active_publications'])

    def test_authority_control_missing_incomplete_events_and_binding(self):
        service = self.guarded()
        self.put(service)
        with self.live._lock:
            self.live.conn.execute('DELETE FROM context_events')
        self.assert_reason('memory_authority_incomplete', lambda: self.call(service, 'get_context', include_historical=True))
        self.authority.control_path.unlink()
        self.assert_reason('memory_current_authority_unavailable', lambda: self.call(service, 'get_memory_snapshot'))

    def test_both_readers_reject_authority_epoch_change_during_read(self):
        from assisthub_core import context
        for method in ('get_context', 'get_memory_snapshot'):
            with self.subTest(method=method):
                service = self.guarded()
                original = getattr(context, method)
                def changed(*args, **kwargs):
                    result = original(*args, **kwargs)
                    self.authority.establish_current(authority_id='host-writer', authority_epoch='changed-'+method)
                    return result
                with patch.object(context, method, side_effect=changed):
                    self.assert_reason('memory_recovery_fence_changed', lambda: self.call(service, method))
                # Restore host identity explicitly between independent cases.
                self.authority.establish_current(authority_id='host-writer', authority_epoch='continuity-1')

    def test_authorization_arguments_and_original_subject_cas_without_scope_cas(self):
        from assisthub_core.contracts import ContractError
        service = self.guarded()
        with patch.object(self.live, 'command', side_effect=AssertionError('write I/O')):
            for op in ('upsert_context','close_context','withdraw_context'):
                with self.assertRaises(ServiceRejected):
                    service.call(op, {}, 'opaque-read')
            for args in ({'subject_key':'s','summary':'s','expected_version':True},
                         {'subject_key':'s','summary':'s','owner_ref':'owner-b'}):
                with self.assertRaises(ContractError):
                    service.call('upsert_context', args, 'opaque-a')
        self.assertTrue(self.put(service, expected_version=0)['applied'])
        self.assertEqual(self.put(service, 'changed', expected_version=7)['reason'], 'version_conflict')
        self.assertTrue(self.put(service, 'changed', expected_version=1)['applied'])
        self.assertEqual(self.call(service, 'close_context', subject_key='style', expected_version=1)['reason'], 'version_conflict')
        self.assertTrue(self.call(service, 'close_context', subject_key='style', expected_version=2)['applied'])
        self.assertEqual(len(self.call(service, 'get_context', include_historical=True)), 1)

    def test_snapshot_reject_and_drain_deadline_cover_active_scope_boundary(self):
        import time
        service = self.guarded()
        guard = service.recovery_guard
        entered, leave = threading.Event(), threading.Event()
        def reader():
            with guard.scope_fence(store=self.live, owner_ref='owner-a', scope='shared:preferences'):
                entered.set()
                leave.wait(2)
        worker = threading.Thread(target=reader)
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            for mode in ('reject', 'drain'):
                def snapshot():
                    with guard.snapshot_fence(recovery_id='backup', expected_epoch='unused', mode=mode,
                                              deadline=time.monotonic()+.05):
                        self.fail('must not publish a snapshot while writer boundary is active')
                self.assert_reason('memory_recovery_quarantined', snapshot)
        finally:
            leave.set()
            worker.join(2)

    def test_read_rows_and_tombstones_never_cross_binding(self):
        from assisthub_core import context
        service = self.guarded()
        self.put(service)
        row = self.call(service, 'get_context')[0]
        with patch.object(context, 'get_context', return_value=[dict(row, owner_ref='other')]):
            self.assert_reason('memory_authority_binding_mismatch', lambda: self.call(service, 'get_context'), ServiceRejected)
        self.call(service, 'withdraw_context', subject_key='style', expected_version=1)
        snapshot = self.call(service, 'get_memory_snapshot')
        forged = dict(snapshot, tombstones=[dict(snapshot['tombstones'][0], version=1)])
        with patch.object(context, 'get_memory_snapshot', return_value=forged):
            self.assert_reason('memory_reconciliation_required', lambda: self.call(service, 'get_memory_snapshot'))

    def test_abort_revokes_snapshot_and_restore_tickets(self):
        import time
        service = self.guarded()
        guard = service.recovery_guard
        with guard.snapshot_fence(recovery_id='backup', expected_epoch=guard.status()['store_epoch'],
                                  mode='reject', deadline=time.monotonic()+2) as ticket:
            guard.abort(ticket)
            self.assert_reason('memory_recovery_fence_changed', lambda: guard.snapshot_manifest(ticket))
        self.assertEqual(guard.status()['state'], 'READY')
        restored = self.old_target(service)
        guard = restored.recovery_guard
        ticket = guard.begin_restore(recovery_id='restore', snapshot_manifest={})
        receipt = guard.reconcile(ticket)
        guard.abort(ticket)
        self.assert_reason('memory_recovery_fence_changed', lambda: guard.reconcile(ticket))
        self.assert_reason('memory_recovery_fence_changed', lambda: guard.activate(receipt))
        self.assertEqual(guard.status()['state'], 'QUARANTINED')

    def test_deadline_covers_proof_and_manifest_publication(self):
        service = self.guarded()
        guard = service.recovery_guard
        epoch = guard.status()['store_epoch']
        instant = [10.0]
        proof = guard._full_proof
        def slow_proof():
            result = proof()
            instant[0] = 11.0
            return result
        with patch('assisthub_core.memory_service.time.monotonic', side_effect=lambda: instant[0]), \
             patch.object(guard, '_full_proof', side_effect=slow_proof):
            def snapshot():
                with guard.snapshot_fence(recovery_id='slow', expected_epoch=epoch, mode='drain', deadline=10.5):
                    self.fail('expired proof must not issue ticket')
            self.assert_reason('memory_recovery_quarantined', snapshot)
        self.assertEqual(guard.status()['state'], 'READY')
        instant[0] = 10.0
        with patch('assisthub_core.memory_service.time.monotonic', side_effect=lambda: instant[0]):
            with self.assertRaisesRegex(ServiceUnavailable, 'memory_recovery_fence_changed'):
                with guard.snapshot_fence(recovery_id='expiry', expected_epoch=epoch, mode='reject', deadline=10.5) as ticket:
                    instant[0] = 11.0
                    self.assert_reason('memory_recovery_fence_changed', lambda: guard.snapshot_manifest(ticket))
        self.assertEqual(guard.status()['state'], 'READY')

    def test_epoch_changed_before_command_has_no_write(self):
        service = self.guarded()
        def clock():
            service.recovery_guard.begin_restore(recovery_id='before-write', snapshot_manifest={})
            return self.now()
        service.clock = clock
        with patch.object(self.live, 'command', side_effect=AssertionError('must not write')):
            self.assert_reason('memory_recovery_fence_changed', lambda: self.put(service))


GRANTS = {
    'opaque-a': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': True, 'write': True},
    'opaque-work': {'owner_ref': 'owner-a', 'scope': 'work:default', 'read': True, 'write': True},
    'opaque-b': {'owner_ref': 'owner-b', 'scope': 'shared:preferences', 'read': True, 'write': True},
    'opaque-read': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': True, 'write': False},
    'opaque-write': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': False, 'write': True},
}


class MemoryTransportTests(unittest.TestCase):
    def setUp(self):
        # macOS AF_UNIX paths must fit 104 bytes; cwd stays in the worktree.
        temp = _socket_tempdir()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                                 host_socket_path=self.root / 'host.sock', service_scopes={},
                                 memory_bindings=GRANTS)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.host = CoreClient(self.root / 'host.sock')
        self.public = client_for(self.server)

    def call(self, operation, args=None, selector='opaque-a', client=None):
        return (client or self.host).memory(operation, args, selector=selector)

    def put(self, summary='private fact', **args):
        return self.call('upsert_context', dict(subject_key='style', summary=summary, **args))

    def denied(self, operation, args=None, selector='opaque-a', code='BAD_REQUEST', client=None):
        with self.assertRaises(CoreError) as caught:
            self.call(operation, args, selector, client)
        self.assertEqual(caught.exception.code, code)

    def test_real_socket_named_tools_and_control_refusal_use_same_host_guard(self):
        self.server.tool_owner_ref = 'owner-a'
        self.server.tool_scope = 'shared:preferences'
        self.public=client_for(self.server)
        first = self.public.tool('upsert_context', dict(subject_key='named',summary='legal named'))
        self.assertTrue(first['data']['applied'])
        self.assertEqual(self.call('get_context')[0]['summary'], 'legal named')
        self.server.memory_guard.control_path.unlink()
        self.denied('get_context', code='SERVICE_UNAVAILABLE')
        self.denied('upsert_context', dict(subject_key='denied',summary='denied'), code='SERVICE_UNAVAILABLE')
        for name in ('get_context','upsert_context','close_context','withdraw_context'):
            args = dict(subject_key='named',expected_version=1)
            if name=='get_context':args={}
            if name=='upsert_context':args['summary']='denied'
            self.assertEqual(self.public.tool(name,args)['status'],'unavailable')
        self.assertEqual(self.server.store.conn.execute('SELECT COUNT(*) FROM context_items').fetchone()[0],1)

    def test_real_socket_snapshot_clock_and_single_writer(self):
        self.assertEqual(stat.S_IMODE((self.root / 'host.sock').stat().st_mode), 0o600)
        before = datetime.now(timezone.utc)
        original = self.server.store.command
        with patch.object(self.server.store, 'command', wraps=original) as command:
            receipt = self.put(expected_version=0)
        command.assert_called_once()
        row = receipt['context']
        self.assertLessEqual(before, datetime.fromisoformat(row['updated_at']))
        self.assertLessEqual(datetime.fromisoformat(row['updated_at']), datetime.now(timezone.utc))
        snapshot = self.call('get_memory_snapshot')
        self.assertEqual((snapshot['owner_ref'], snapshot['scope']), ('owner-a', 'shared:preferences'))
        self.assertEqual(snapshot['facts'], [row])
        self.assertNotEqual(snapshot['scope_revision'], '0')
        self.assertFalse(self.server.store.conn.in_transaction)

    def test_real_socket_restored_target_quarantine_reconcile_and_new_write(self):
        """Mandatory sandbox-external replay: real Core reader AND socket chain."""
        from assisthub_core import backup
        from assisthub_core.memory_service import MemoryAuthorityPort, MemoryRecoveryGuard
        import sqlite3
        self.put('sentinel withdrawn', expected_version=0)
        backup.snapshot(self.server.store.db_path, self.server.store.blob_dir, self.root/'old')
        self.assertTrue(backup.restore(self.root/'old', self.root/'current.db', self.root/'current-blobs'))
        live = Store(self.root/'current.db', self.root/'current-blobs')
        authority = MemoryAuthorityPort(live, control_path=self.root/'current-authority.json')
        self.addCleanup(lambda: live.close() if authority.store is live else None)
        authority.establish_current(authority_id='current-host', authority_epoch='current-1')
        current_guard = MemoryRecoveryGuard(live, authority=authority, control_path=self.root/'current-control.json')
        current_guard.initialize_live()
        current = MemoryService(live, GRANTS, lambda: datetime.now(timezone.utc), recovery_guard=current_guard)
        current.call('withdraw_context', {'subject_key':'style','expected_version':1}, 'opaque-a')
        current.call('upsert_context', {'subject_key':'kept','summary':'current legal'}, 'opaque-a')
        target_guard = MemoryRecoveryGuard(self.server.store, authority=authority, control_path=self.root/'target-control.json')
        self.server.services.memory.recovery_guard = target_guard
        ticket = target_guard.begin_restore(recovery_id='socket-restore', snapshot_manifest={})
        for op, args in [('get_context',{}), ('get_context',{'include_historical':True}), ('get_memory_snapshot',{})]:
            self.denied(op, args, code='SERVICE_UNAVAILABLE')
        with self.assertRaisesRegex(ServiceUnavailable, 'memory_reconciliation_required'):
            target_guard.reconcile(ticket)
        backup.snapshot(live.db_path, live.blob_dir, self.root/'current-package', recovery_guard=current_guard)
        source = sqlite3.connect(self.root/'current-package'/'core.db')
        try:
            with self.server.store._lock:
                source.backup(self.server.store.conn)
        finally:
            source.close()
        receipt = target_guard.reconcile(ticket)
        authority.handoff(self.server.store, store_epoch=target_guard.status()['store_epoch'])
        target_guard.activate(receipt)
        snapshot = self.call('get_memory_snapshot')
        self.assertEqual(snapshot['facts'][0]['summary'], 'current legal')
        self.assertNotIn('sentinel', str(snapshot))
        self.assertNotIn('sentinel', str(self.call('get_context', {'include_historical':True})))
        self.assertTrue(self.call('upsert_context', {'subject_key':'new','summary':'new legal','expected_version':0,
                                                    'expected_scope_revision':snapshot['scope_revision']})['applied'])

    def test_unknown_fields_operations_selectors_fail_before_data_io(self):
        bad = [('arbitrary_sql', {}, 'opaque-a'), ('get_memory_snapshot', {}, 'missing'),
               ('get_memory_snapshot', {'owner_ref': 'owner-b'}, 'opaque-a'),
               ('get_memory_snapshot', {'scope': 'work:default'}, 'opaque-a'),
               ('get_memory_snapshot', {'now': '2030-01-01'}, 'opaque-a'),
               ('get_context', {'include_historical': 'yes'}, 'opaque-a'),
               ('upsert_context', {'subject_key': 's', 'summary': 's', 'typo': 1}, 'opaque-a'),
               ('withdraw_context', {'subject_key': 's', 'expected_version': True}, 'opaque-a'),
               ('upsert_context', {'subject_key': 's', 'summary': 's', 'expected_version': '1'}, 'opaque-a')]
        with patch.object(self.server.store, 'command', side_effect=AssertionError('write I/O')), \
             patch('assisthub_core.memory_service.open_reader', side_effect=AssertionError('read I/O')):
            for op, args, selector in bad:
                with self.subTest(op=op, args=args, selector=selector):
                    self.denied(op, args, selector, 'SERVICE_UNAVAILABLE' if selector == 'missing' else 'BAD_REQUEST')
            for extra in ({'owner_ref': 'owner-b'}, {'scope': 'work:default'}, {'extra': 1}):
                with self.assertRaises(CoreError) as caught:
                    self.host.call('memory', dict(selector='opaque-a', operation='get_memory_snapshot', args={}, **extra))
                self.assertEqual(caught.exception.code, 'BAD_REQUEST')

    def test_public_socket_rejects_every_memory_operation(self):
        for op in ('get_context', 'get_memory_snapshot', 'upsert_context', 'close_context', 'withdraw_context', 'replay_status', 'unknown'):
            with self.subTest(op=op):
                self.denied(op, {}, code='SERVICE_REJECTED', client=self.public)
        self.assertNotIn('memory', contracts.NAMED_TOOLS)
        self.assertNotIn('get_memory_snapshot', contracts.NAMED_TOOLS)

    def test_explicit_read_and_write_grants(self):
        self.put()
        self.assertEqual(len(self.call('get_context', selector='opaque-read')), 1)
        for op in ('upsert_context', 'close_context', 'withdraw_context'):
            self.denied(op, {}, 'opaque-read', 'SERVICE_REJECTED')
        for op in ('get_context', 'get_memory_snapshot', 'replay_status'):
            self.denied(op, {}, 'opaque-write', 'SERVICE_REJECTED')

    def test_cross_owner_same_subject_scope_isolation_and_public_privacy(self):
        for selector, summary in (('opaque-a', 'owner-a private'), ('opaque-work', 'work private'), ('opaque-b', 'owner-b private')):
            receipt = self.call('upsert_context', dict(subject_key='style', summary=summary, request_key='same', expected_version=0), selector)
            self.assertTrue(receipt['applied'])
            self.assertEqual(self.call('get_memory_snapshot', selector=selector)['facts'][0]['summary'], summary)
        self.assertEqual(self.public.tool('get_context')['data']['items'], [])
        refused = self.public.tool('get_context', {'owner_ref': 'owner-a', 'scope': 'shared:preferences'})
        self.assertEqual(refused['status'], 'unavailable')
        self.assertEqual(refused['error'], 'host_bound_context')
        self.assertNotIn('owner-a private', str(refused))

    def test_stale_withdraw_cas_and_metadata_only_tombstone(self):
        self.put('secret original', expected_version=0)
        self.put('secret corrected', expected_version=1)
        receipt = self.call('withdraw_context', dict(subject_key='style', expected_version=1))
        self.assertEqual(receipt['reason'], 'version_conflict')
        self.assertEqual(self.call('get_memory_snapshot')['facts'][0]['summary'], 'secret corrected')
        receipt = self.call('withdraw_context', dict(subject_key='style', expected_version=2, request_key='forget'))
        self.assertTrue(receipt['applied'])
        snapshot = self.call('get_memory_snapshot')
        self.assertEqual(snapshot['facts'], [])
        self.assertEqual(set(snapshot['tombstones'][0]), {'subject_key', 'version', 'updated_at'})
        self.assertEqual(self.call('get_context', {'include_historical': True}), [])
        self.assertNotIn('secret', str(snapshot))
        self.assertEqual(self.put('resurrection', expected_version=3)['reason'], 'withdrawn')
        self.assertEqual(self.call('withdraw_context', dict(subject_key='style', expected_version=2, request_key='forget'))['reason'], 'already_recorded')

    def test_close_expiry_and_nondefault_source_replay(self):
        self.put(expected_version=0, request_key='r', source='hermes:mimi_memory')
        self.assertEqual(self.put(expected_version=0, request_key='r', source='hermes:mimi_memory')['reason'], 'already_recorded')
        self.assertEqual(self.call('close_context', dict(subject_key='style', expected_version=2))['reason'], 'version_conflict')
        self.assertTrue(self.call('close_context', dict(subject_key='style', expected_version=1))['applied'])
        self.assertEqual(self.call('get_memory_snapshot')['facts'], [])
        self.assertEqual(len(self.call('get_context', {'include_historical': True})), 1)
        self.call('upsert_context', dict(subject_key='expired', summary='expired private', valid_until='2000-01-01T00:00:00Z'))
        self.assertEqual(self.call('get_memory_snapshot')['facts'], [])

    def test_replay_status_is_read_only_scoped_validated_and_guarded(self):
        from assisthub_core.context import request_digest
        args = dict(subject_key='style', summary='private fact', source='hermes:mimi_memory',
                    expected_version=0, expected_scope_revision='0', request_key='r')
        digest = request_digest('upsert_context', args, owner_ref='owner-a', scope='shared:preferences')
        lookup = dict(idempotency_key='r', payload_digest=digest)
        self.assertEqual(self.call('replay_status', lookup), {'state':'unknown'})
        self.assertTrue(self.call('upsert_context', args)['applied'])
        with patch.object(self.server.store, 'command', side_effect=AssertionError('read-only lookup wrote')):
            self.assertEqual(self.call('replay_status', lookup, selector='opaque-read'), {'state':'recorded'})
            for selector in ('opaque-b', 'opaque-work'):
                self.assertEqual(self.call('replay_status', lookup, selector=selector), {'state':'unknown'})
            self.assertEqual(self.call('replay_status', dict(lookup, payload_digest='0'*64)), {'state':'conflict'})
            for changed in (dict(lookup, payload_digest='bad'), dict(lookup, payload_digest='A'*64),
                            dict(lookup, idempotency_key=''), dict(lookup, owner_ref='owner-a'),
                            {'idempotency_key':'r'}, dict(lookup, payload_digest={})):
                with self.subTest(changed=changed):
                    self.denied('replay_status', changed)
        self.denied('replay_status', lookup, selector='opaque-write', code='SERVICE_REJECTED')
        self.denied('replay_status', lookup, client=self.public, code='SERVICE_REJECTED')
        self.server.memory_guard.control_path.unlink()
        self.denied('replay_status', lookup, code='SERVICE_UNAVAILABLE')

    def test_nonzero_creation_cas_cannot_create_missing_subject(self):
        receipt = self.put(expected_version=7)
        self.assertEqual(receipt['reason'], 'version_conflict')
        self.assertEqual(self.call('get_memory_snapshot')['scope_revision'], '0')


class MemoryConfigurationTests(unittest.TestCase):
    def test_malformed_server_grants_fail_before_store_is_opened(self):
        bad = [[], {'s': {}}, {'s': dict(GRANTS['opaque-a'], read='yes')},
               {'s': dict(GRANTS['opaque-a'], write=1)}, {'s': dict(GRANTS['opaque-a'], owner_ref='')},
               {'s': dict(GRANTS['opaque-a'], scope=' ')}, {'s': dict(GRANTS['opaque-a'], extra=True)},
               {' ': GRANTS['opaque-a']}, {'s': dict(GRANTS['opaque-a'], read=False, write=False)}]
        with patch('assisthub_core.server.store.Store', side_effect=AssertionError('data I/O')) as store:
            for grants in bad:
                with self.subTest(grants=grants), self.assertRaises(ValueError):
                    CoreServer('/unused/db', '/unused/blobs', '/unused/socket', memory_bindings=grants)
        store.assert_not_called()

    def test_unconfigured_memory_is_rejected_over_actual_transport(self):
        with _socket_tempdir() as temp:
            root = Path(temp)
            with CoreServer(root/'db', root/'blobs', root/'public', host_socket_path=root/'host', service_scopes={}):
                with self.assertRaises(CoreError) as caught:
                    CoreClient(root/'host').call('memory', {'selector': 'missing', 'operation': 'get_memory_snapshot', 'args': {}})
                self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')

    def test_configured_production_constructor_binds_guard_before_socket(self):
        with _socket_tempdir() as temp:
            root = Path(temp)
            with CoreServer(root/'db', root/'blobs', root/'public', host_socket_path=root/'host',
                            service_scopes={}, memory_bindings=GRANTS) as host:
                snapshot = CoreClient(root/'host').memory('get_memory_snapshot', {}, selector='opaque-a')
                self.assertEqual(snapshot['facts'], [])
                self.assertEqual(snapshot['recovery_guard']['state'], 'ready')
                self.assertIs(host.services.student_admin.memory_guard, host.services.memory.recovery_guard)


from core.tests.test_memory_startup import StartupCase as _StartupCase


class MemoryReplayProcessTests(_StartupCase):
    """Persisted requests over real sockets across distinct Core CLI processes."""
    def test_replay_after_process_restart_later_correction_and_withdrawal(self):
        import sqlite3
        from assisthub_core.context import request_digest
        self.write_config()
        process = self.spawn(config=self.config)
        self.ready(process)
        host = CoreClient(self.host_path)

        def call(operation, args=None):
            return host.memory(operation, args, selector='opaque-rw')

        def state():
            with sqlite3.connect(self.db) as conn:
                rows = conn.execute('SELECT * FROM context_items ORDER BY context_id').fetchall()
                events = conn.execute('SELECT * FROM context_events ORDER BY id').fetchall()
            return rows, events, call('get_memory_snapshot')

        def restart():
            nonlocal process
            self.close_process(process)
            process = self.spawn(config=self.config)
            self.ready(process)

        original = dict(subject_key='style', summary='sentinel original', domain='study', lifecycle='stable',
                        importance='high', source='hermes:mimi_memory', source_ref='original-ref',
                        valid_until='2099-01-01T08:00:00+08:00', expected_version=0,
                        expected_scope_revision='0', request_key='remember')
        self.assertTrue(call('upsert_context', original)['applied'])
        original_digest = request_digest('upsert_context', original, owner_ref='synthetic-owner', scope='work:synthetic')
        restart()
        before = state()
        self.assertEqual(call('upsert_context', original)['reason'], 'already_recorded')
        self.assertEqual(call('replay_status', dict(idempotency_key='remember', payload_digest=original_digest)),
                         {'state':'recorded'})
        self.assertEqual(call('upsert_context', dict(original, source_ref='changed'))['reason'], 'idempotency_conflict')
        self.assertEqual(call('upsert_context', dict(original, expected_scope_revision='1'))['reason'], 'idempotency_conflict')
        self.assertEqual(call('upsert_context', dict(original, request_key='new'))['reason'], 'version_conflict')
        self.assertEqual(state(), before)

        correction = dict(original, summary='sentinel corrected', expected_version=1,
                          expected_scope_revision=before[2]['scope_revision'], request_key='correct')
        self.assertTrue(call('upsert_context', correction)['applied'])
        # Change every nondefault field so the latest row cannot prove the original.
        later = dict(original, summary='legal later', domain='work', lifecycle='active', importance='low',
                     source='later', source_ref='later-ref', valid_until='2098-01-01', expected_version=2,
                     expected_scope_revision=call('get_memory_snapshot')['scope_revision'], request_key='later')
        self.assertTrue(call('upsert_context', later)['applied'])
        restart()
        before = state()
        for args in (original, correction):
            self.assertEqual(call('upsert_context', args)['reason'], 'already_recorded')
            self.assertEqual(call('upsert_context', dict(args, summary='legal later'))['reason'], 'idempotency_conflict')
            self.assertEqual(state(), before)
        forget = dict(subject_key='style', expected_version=3, expected_scope_revision=before[2]['scope_revision'],
                      request_key='forget')
        self.assertTrue(call('withdraw_context', forget)['applied'])
        forget_digest = request_digest('withdraw_context', forget, owner_ref='synthetic-owner', scope='work:synthetic')
        restart()
        before = state()
        self.assertEqual(before[0][0][9], 4)  # row version
        self.assertEqual(len(before[1]), 4)
        self.assertEqual(before[2]['scope_revision'], '4')
        for args in (original, correction):
            receipt = call('upsert_context', args)
            self.assertEqual((receipt['applied'], receipt['reason'], receipt['context']), (False, 'withdrawn', None))
        self.assertEqual(call('withdraw_context', forget)['reason'], 'already_recorded')
        self.assertEqual(call('withdraw_context', dict(forget, expected_version=4))['reason'], 'idempotency_conflict')
        self.assertEqual(call('replay_status', dict(idempotency_key='remember', payload_digest=original_digest)),
                         {'state':'conflict'})
        self.assertEqual(call('replay_status', dict(idempotency_key='forget', payload_digest=forget_digest)),
                         {'state':'recorded'})
        self.assertEqual(state(), before)
        self.assertNotIn('sentinel', str(before))
