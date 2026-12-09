from assisthub_core import contracts
import copy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from assisthub_core import actions, contracts
from assisthub_core.store import Store
from assisthub_core.skills_release import SkillReleaseService
from adapters.secretary_school.publisher import LocalPublisher
from adapters.secretary_school.tests.test_skill_candidates import document, records, Scenarios

NOW = datetime(2026, 9, 30, tzinfo=timezone.utc)


class Confirmations:
    def __init__(self): self.grants = {}
    def verify(self, token, binding_hash):
        return isinstance(token, str) and self.grants.get(token) == binding_hash


class Discovery:
    def __init__(self, root, store):
        self.root, self.store, self.shadow, self.fail = root, store, False, False
    def shadowed(self, profile, skill):
        assert not self.store.conn.in_transaction
        return self.shadow
    def reload_view(self, profile, skill):
        assert not self.store.conn.in_transaction
        if self.fail: raise TimeoutError()
        pointer = self.root / profile / skill / 'current'
        if not pointer.is_symlink(): return None
        manifest = json.loads((pointer / 'manifest.json').read_text())
        return {k: manifest[k] for k in ('version', 'content_hash')}


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        # Resolve macOS /var -> /private/var, never permit symlinked release ancestry.
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.release = self.root / 'released-skills'; self.release.mkdir(mode=0o755)
        self.confirm = Confirmations()
        self.discovery = Discovery(self.release, self.store)
        self.publisher = LocalPublisher(self.release, ['mimi-secretary', 'second'], self.discovery, school_uid=os.geteuid() + 10000)
        self.records = records()
        self.service = SkillReleaseService(self.store, self.records, ['read_calendar'], Scenarios(), self.confirm, self.publisher,
                                           ['mimi-secretary', 'second'])
    def tearDown(self):
        self.store.close()
        # Immutable artifact directory modes need write permission for fixture cleanup.
        for base, dirs, files in os.walk(self.root):
            os.chmod(base, 0o755)
        self.temp.cleanup()
    def stage(self, version=1, profiles=None, operation='publish'):
        return self.service.stage('meeting-brief', version, profiles or ['mimi-secretary'], NOW, operation=operation)
    def approve(self, action):
        self.confirm.grants['user-event'] = action['body_hash']
        return self.service.approve(action['id'], 'user-event', NOW)
    def publish(self, text=None, profiles=None):
        doc = document()
        if text: doc['procedure'] = text
        draft = self.service.save(doc)
        act = self.stage(draft['version'], profiles)
        self.approve(act)
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'ok')
        return act
    def current(self, profile='mimi-secretary'):
        return self.discovery.reload_view(profile, 'meeting-brief')

    def test_other_profile_withdrawal_preserves_approved_restore(self):
        self.publish(profiles=['mimi-secretary', 'second'])
        self.publish('v2 only for A')
        revoke_a = self.stage(2, operation='revoke'); self.approve(revoke_a)
        revoke_b = self.stage(1, profiles=['second'], operation='revoke'); self.approve(revoke_b)
        self.assertEqual(self.service.execute(revoke_b['id'], NOW)['status'], 'ok')
        self.assertEqual(self.service.execute(revoke_a['id'], NOW)['status'], 'ok')
        self.assertEqual(self.current(), {'version': 1, 'content_hash': revoke_b['payload']['content_hash']})
        self.assertIsNone(self.current('second'))

    def test_unknown_prior_state_cannot_be_restored(self):
        self.publish(); self.publish('v2')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.store.conn.execute("UPDATE secretary_skill_candidates SET state='unknown' WHERE version=1")
        with patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'restore target changed'):
                self.service.execute(revoke['id'], NOW)
            apply.assert_not_called()

    def test_restore_target_change_requires_new_approval(self):
        self.publish()
        self.records.records['record-2'] = {'source_id': 'source-2', 'revision': 'r1', 'active': True, 'verified': True}
        doc = document(); doc['provenance'] = ['record-2']
        self.service.save(doc); v2 = self.stage(2); self.approve(v2)
        self.assertEqual(self.service.execute(v2['id'], NOW)['status'], 'ok')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.service.revoke_source('source-1', NOW)
        with patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'restore target changed'):
                self.service.execute(revoke['id'], NOW)
            apply.assert_not_called()
        self.assertEqual(self.current()['version'], 2)

    def test_legacy_unbound_restore_approval_is_rejected(self):
        self.publish(); self.publish('v2')
        revoke = self.stage(2, operation='revoke')
        payload = dict(revoke['payload']); payload.pop('restore_targets')
        binding = contracts.content_hash(payload)
        self.store.conn.execute('UPDATE action_requests SET payload_json=?,body_hash=? WHERE id=?',
                                (json.dumps(payload), binding, revoke['id']))
        self.store.conn.execute('UPDATE secretary_skill_proposals SET binding_hash=? WHERE action_id=?',
                                (binding, revoke['id']))
        revoke = actions._row(self.store.conn, revoke['id']); self.approve(revoke)
        with patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'restore target changed'):
                self.service.execute(revoke['id'], NOW)
            apply.assert_not_called()

    def test_restore_artifact_change_requires_new_approval(self):
        self.publish(); self.publish('v2')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        row = self.store.conn.execute('SELECT candidate_json FROM secretary_skill_candidates WHERE version=1').fetchone()
        draft = json.loads(row[0]); draft['validation']['scenarios']['positive']['evidence'] = ['changed']
        self.store.conn.execute('UPDATE secretary_skill_candidates SET candidate_json=? WHERE version=1', (json.dumps(draft),))
        with patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'restore target changed'):
                self.service.execute(revoke['id'], NOW)
            apply.assert_not_called()

    def test_generic_cancel_cannot_change_active_publish_or_receipts(self):
        import threading
        from types import SimpleNamespace
        from assisthub_core.server import _RequestHandler
        self.service.save(document())
        action = self.stage()
        self.approve(action)
        entered, resume = threading.Event(), threading.Event()
        outcomes, errors = [], []
        apply = self.publisher.apply
        def held(plan):
            self.assertFalse(self.store.conn.in_transaction)
            entered.set()
            if not resume.wait(5):
                raise RuntimeError('fixture publisher timed out')
            return apply(plan)
        def execute():
            try: outcomes.append(self.service.execute(action['id'],NOW))
            except BaseException as exc: errors.append(exc)
        def snapshot():
            tables = ('action_requests','secretary_skill_releases','secretary_skill_receipts',
                      'secretary_skill_locks','secretary_skill_approvals')
            with self.store._lock:
                return {t:[tuple(r) for r in self.store.conn.execute('SELECT * FROM '+t)] for t in tables}
        with patch.object(self.publisher,'apply',side_effect=held):
            worker = threading.Thread(target=execute)
            worker.start()
            try:
                self.assertTrue(entered.wait(5),'publisher was not reached')
                before = snapshot()
                handler = object.__new__(_RequestHandler)
                from core.tests.authority_fixture import trusted_tools
                auth=trusted_tools()
                handler.server = SimpleNamespace(store=self.store,owner_server=SimpleNamespace(tool_authority=auth['authority'],moodle_gateway=None))
                result = handler._call_tool(self.store,{'name':'cancel_action','args':{'id':action['id']},'binding_ref':auth['binding_ref']})
                self.assertEqual(result['status'],'ok')
                self.assertFalse(result['data']['applied'])
                self.assertEqual(result['data']['reason'],'execution_in_progress')
                self.assertEqual(result['data']['action']['state'],'executing')
                self.assertEqual(snapshot(),before)
            finally:
                resume.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(outcomes[0]['status'],'ok')
        self.assertEqual(actions._row(self.store.conn,action['id'])['state'],'done')

    def test_generic_cancel_preserves_unknown_effect_and_allows_preclaim_cancel(self):
        self.service.save(document())
        action = self.stage()
        self.approve(action)
        with patch.object(self.publisher,'apply',return_value={'status':'unknown','reason':'fixture_timeout'}):
            self.assertEqual(self.service.execute(action['id'],NOW)['status'],'unknown')
        before = actions._row(self.store.conn,action['id'])
        result = self.store.command('cancel_action',{'id':action['id']},NOW)
        self.assertFalse(result['applied'])
        self.assertEqual(result['reason'],'effect_unknown_use_recovery')
        self.assertEqual(actions._row(self.store.conn,action['id']),before)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM secretary_skill_locks').fetchone()[0],1)
        # A separately staged request may still be withdrawn before any claim.
        fresh = self.service.stage('meeting-brief',1,['second'],NOW)
        self.assertTrue(self.store.command('cancel_action',{'id':fresh['id']},NOW)['applied'])
        with self.assertRaises(PermissionError): self.service.execute(fresh['id'],NOW)

    def test_migrated_store_and_full_boundary_receipt(self):
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
        act = self.publish()
        self.assertEqual(self.current()['version'], 1)
        self.assertEqual(actions._row(self.store.conn, act['id'])['state'], 'done')
        with patch.object(self.publisher, 'apply', side_effect=AssertionError('must not repeat')):
            self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'ok')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_releases').fetchone()[0], 1)
        # Persistent, not just an in-memory result.
        self.store.close(); self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.assertEqual(actions._row(self.store.conn, act['id'])['receipt']['status'], 'ok')

    def test_independently_approved_profiles_publish_same_version(self):
        self.service.save(document())
        a = self.stage(); b = self.stage(profiles=['second'])
        self.approve(a); self.approve(b)
        self.assertEqual(self.service.execute(a['id'], NOW)['status'], 'ok')
        self.assertEqual(self.service.execute(b['id'], NOW)['status'], 'ok')
        self.assertEqual(self.current(), self.current('second'))
        self.assertEqual(self.service.execute(a['id'], NOW)['status'], 'ok')

    def test_generic_approval_cannot_block_trusted_skill_approval(self):
        self.service.save(document()); act = self.stage()
        before = actions._row(self.store.conn, act['id'])
        for extra in ({}, {'approval': {'kind': 'explicit'}, 'skill_release': True}):
            result = self.store.command('approve_action', dict(extra, id=act['id']), NOW)
            self.assertFalse(result['applied'])
            self.assertEqual(result['reason'], 'skill_approval_requires_host')
            self.assertEqual(actions._row(self.store.conn, act['id']), before)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_approvals').fetchone()[0], 0)
        self.assertTrue(self.approve(act)['applied'])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_approvals').fetchone()[0], 1)
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'ok')

    def test_no_approval_model_text_generic_approval_bypass(self):
        self.service.save(document()); act = self.stage()
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        with self.assertRaises(PermissionError): self.service.approve(act['id'], 'user says approved', NOW)
        self.store.command('approve_action', {'id': act['id']}, NOW)
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        self.assertIsNone(self.current())

    def test_revised_candidate_invalidates_old_approval(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        changed = document(); changed['procedure'] += '追加来源'
        self.service.save(changed)
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        new = self.stage(2)
        with self.assertRaises(PermissionError): self.service.execute(new['id'], NOW)
        self.approve(new)
        self.assertEqual(self.service.execute(new['id'], NOW)['status'], 'ok')

    def test_expiry_during_source_check_uses_elapsed_time(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        elapsed = [0.0]
        self.service._clock = lambda: elapsed[0]
        self.store.conn.execute('UPDATE action_requests SET expires_at=? WHERE id=?',
                                (actions._utc(NOW + timedelta(seconds=1)), act['id']))
        read = self.records.read
        def slow_read(refs):
            elapsed[0] = 2.0
            return read(refs)
        with patch.object(self.records, 'read', side_effect=slow_read), patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'expired'):
                self.service.execute(act['id'], NOW)
            apply.assert_not_called()
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_releases').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_locks').fetchone()[0], 0)

    def test_expiry_while_waiting_for_executor_lock(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        elapsed = [0.0]
        self.service._clock = lambda: elapsed[0]
        self.store.conn.execute('UPDATE action_requests SET expires_at=? WHERE id=?',
                                (actions._utc(NOW + timedelta(seconds=1)), act['id']))
        class DelayedLock:
            def __enter__(self): elapsed[0] = 2.0
            def __exit__(self, *args): pass
        with patch.object(self.service, '_executor_lock', DelayedLock()), patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'expired'):
                self.service.execute(act['id'], NOW)
            apply.assert_not_called()

    def test_expiry_before_persisting_execution_intent(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        elapsed = [0.0]
        self.service._clock = lambda: elapsed[0]
        self.store.conn.execute('UPDATE action_requests SET expires_at=? WHERE id=?',
                                (actions._utc(NOW + timedelta(seconds=1)), act['id']))
        plan = self.service._plan
        calls = []
        def delayed_plan(*args):
            result = plan(*args)
            calls.append(result)
            if len(calls) == 2: elapsed[0] = 2.0
            return result
        with patch.object(self.service, '_plan', side_effect=delayed_plan), patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'expired'):
                self.service.execute(act['id'], NOW)
            apply.assert_not_called()
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_releases').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_locks').fetchone()[0], 0)

    def test_default_clock_expires_with_existing_now_argument(self):
        import time
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.store.conn.execute('UPDATE action_requests SET expires_at=? WHERE id=?',
                                (actions._utc(NOW + timedelta(milliseconds=20)), act['id']))
        read = self.records.read
        def slow_read(refs):
            time.sleep(0.05)
            return read(refs)
        with patch.object(self.records, 'read', side_effect=slow_read), patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(PermissionError, 'expired'):
                self.service.execute(act['id'], NOW)
            apply.assert_not_called()

    def test_host_injected_now_still_accounts_for_source_check_delay(self):
        import time
        from assisthub_core.service_host import CoreServiceHost, ServiceRejected
        host = CoreServiceHost(self.store, {}, release_factory=lambda store: self.service, clock=lambda: NOW)
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.store.conn.execute('UPDATE action_requests SET expires_at=? WHERE id=?',
                                (actions._utc(NOW + timedelta(milliseconds=20)), act['id']))
        read = self.records.read
        def slow_read(refs):
            time.sleep(0.05)
            return read(refs)
        with patch.object(self.records, 'read', side_effect=slow_read), patch.object(self.publisher, 'apply') as apply:
            with self.assertRaisesRegex(ServiceRejected, 'expired'):
                host.call('skills_release', {'operation': 'execute', 'args': {'action_id': act['id']}}, privileged=True)
            apply.assert_not_called()
        self.assertEqual(actions._row(self.store.conn, act['id'])['state'], 'approved')

    def test_payload_target_tampering_expiry_and_cancel(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        changed = copy.deepcopy(act['payload']); changed['profiles'] = ['second']
        self.store.conn.execute('UPDATE action_requests SET payload_json=? WHERE id=?', (json.dumps(changed), act['id']))
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        self.store.conn.execute('UPDATE action_requests SET payload_json=? WHERE id=?', (json.dumps(act['payload']), act['id']))
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW + timedelta(days=8))
        self.store.command('cancel_action', {'id': act['id']}, NOW)
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)

    def test_rollback_to_prior_then_remove_preserves_history(self):
        a1 = self.publish(); a2 = self.publish('新版步骤')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.assertEqual(self.service.execute(revoke['id'], NOW)['status'], 'ok')
        self.assertEqual(self.current()['version'], 1)
        revoke1 = self.stage(1, operation='revoke'); self.approve(revoke1)
        self.assertEqual(self.service.execute(revoke1['id'], NOW)['status'], 'ok')
        self.assertIsNone(self.current())
        for v in (1, 2):
            self.assertTrue((self.release / 'mimi-secretary/meeting-brief/versions' / str(v) / 'SKILL.md').is_file())
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_releases').fetchone()[0], 4)
        self.assertEqual(actions._row(self.store.conn, a1['id'])['receipt']['status'], 'ok')

    def test_readback_unknown_recovery_and_no_transaction_io(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.discovery.fail = True
        result = self.service.execute(act['id'], NOW)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(actions._row(self.store.conn, act['id'])['state'], 'unknown_effect')
        self.assertNotEqual(self.store.conn.execute('SELECT state FROM secretary_skill_candidates').fetchone()[0], 'published')
        self.discovery.fail = False
        with patch.object(self.publisher, 'apply', side_effect=AssertionError('no retry write')):
            self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'ok')

    def test_partial_write_and_shadow_never_current(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        with patch.object(self.publisher, '_write', side_effect=OSError('disk full')):
            self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'failed')
        self.assertIsNone(self.current())
        self.service.save(document()); act = self.stage(2); self.approve(act)
        self.discovery.shadow = True
        self.assertEqual(self.service.execute(act['id'], NOW)['reason'], 'profile_local_shadow')
        self.assertIsNone(self.current())

    def test_no_other_profile_memory_persona_or_tools_changed(self):
        other = self.root / 'other-profile'; other.mkdir()
        for filename in ('MEMORY.md', 'SOUL.md', 'tools.yaml'):
            (other / filename).write_text('keep exactly')
        self.publish()
        self.assertFalse((self.release / 'second').exists())
        self.assertEqual([p.read_text() for p in other.iterdir()], ['keep exactly'] * 3)
        with self.assertRaises(ValueError): self.stage(profiles=['other-profile'])

    def test_source_revoke_blocks_candidates_and_marks_review(self):
        self.publish()
        result = self.service.revoke_source('source-1', NOW)
        self.assertEqual(result['affected'], [{'skill_id': 'meeting-brief', 'version': 1}])
        self.assertEqual(self.store.conn.execute('SELECT state FROM secretary_skill_candidates').fetchone()[0], 'needs_review')
        with self.assertRaises(ValueError): self.stage()
        act = self.stage(operation='revoke'); self.approve(act)
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'ok')
        self.assertIsNone(self.current())

    def test_permission_and_symlink_escape(self):
        with self.assertRaises(PermissionError):
            LocalPublisher(self.release, ['mimi-secretary'], self.discovery, school_uid=os.geteuid())
        self.release.chmod(0o777)
        with self.assertRaises(PermissionError):
            LocalPublisher(self.release, ['mimi-secretary'], self.discovery, school_uid=os.geteuid() + 10000)
        self.release.chmod(0o755)
        (self.release / 'mimi-secretary').symlink_to(self.root)
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'failed')
        self.assertFalse((self.root / 'meeting-brief').exists())

    def test_crash_after_pointer_switch_can_recover(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        original = self.publisher.apply
        def crash(plan):
            original(plan)
            raise KeyboardInterrupt()
        with patch.object(self.publisher, 'apply', side_effect=crash):
            with self.assertRaises(KeyboardInterrupt): self.service.execute(act['id'], NOW)
        self.assertEqual(actions._row(self.store.conn, act['id'])['state'], 'executing')
        self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'ok')

    def test_unknown_locks_block_conflicting_release(self):
        self.service.save(document()); a = self.stage(); self.approve(a)
        self.discovery.fail = True
        self.assertEqual(self.service.execute(a['id'], NOW)['status'], 'unknown')
        self.service.save(document()); b = self.stage(2); self.approve(b)
        with self.assertRaises(sqlite3.IntegrityError): self.service.execute(b['id'], NOW)
        self.assertEqual(actions._row(self.store.conn, b['id'])['state'], 'approved')

    def test_source_revision_and_grant_rechecked_before_file_io(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.records.records['record-1']['revision'] = 'r2'
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        self.assertIsNone(self.current())

    def test_readback_mismatch_and_missing_evidence_never_success(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        with patch.object(self.discovery, 'reload_view', return_value={'version': 99, 'content_hash': 'wrong'}):
            self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'unknown')
        with patch.object(self.publisher, 'readback', return_value={'status': 'ok'}):
            self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'unknown')
        self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'ok')
        rows = self.store.conn.execute('SELECT receipt_json FROM secretary_skill_receipts WHERE action_id=? ORDER BY receipt_id', (act['id'],)).fetchall()
        self.assertEqual([json.loads(r[0])['status'] for r in rows], ['unknown', 'unknown', 'unknown', 'ok'])

    def test_multi_profile_partial_switch_remains_unknown(self):
        self.service.save(document()); act = self.stage(profiles=['mimi-secretary', 'second']); self.approve(act)
        original = self.publisher._switch
        def fail_second(base, version):
            if base.parent.name == 'second': raise OSError('second target unavailable')
            original(base, version)
        with patch.object(self.publisher, '_switch', side_effect=fail_second):
            self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'unknown')
        self.assertEqual(self.current()['version'], 1)
        self.assertIsNone(self.current('second'))
        self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'unknown')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_heads').fetchone()[0], 0)

    def test_explicit_multi_profile_release_and_scoped_withdrawal(self):
        self.publish(profiles=['mimi-secretary', 'second'])
        self.publish('second version', profiles=['mimi-secretary', 'second'])
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.assertEqual(self.service.execute(revoke['id'], NOW)['status'], 'ok')
        self.assertEqual(self.current()['version'], 1)
        self.assertEqual(self.current('second')['version'], 2)
        self.assertEqual(self.store.conn.execute('SELECT state FROM secretary_skill_candidates WHERE version=2').fetchone()[0], 'published')

    def test_retry_closed_action_requires_new_generation_and_approval(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.store.command('cancel_action', {'id': act['id']}, NOW)
        new = self.service.stage('meeting-brief', 1, ['mimi-secretary'], NOW, request_generation=1)
        self.assertNotEqual(new['id'], act['id'])
        with self.assertRaises(PermissionError): self.service.execute(new['id'], NOW)
        self.approve(new)
        self.assertEqual(self.service.execute(new['id'], NOW)['status'], 'ok')

    def test_failed_immutable_write_cannot_replace_old_version(self):
        self.publish()
        base = self.release / 'mimi-secretary/meeting-brief'
        manifest = base / 'versions/1/manifest.json'
        manifest.chmod(0o644); manifest.write_text('{}'); manifest.chmod(0o444)
        self.publish('new version')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.assertEqual(self.service.execute(revoke['id'], NOW)['status'], 'failed')
        self.assertEqual(self.current()['version'], 2)

    def test_draft_never_discovered_and_generic_executor_does_not_write(self):
        doc = document(); doc['required_tools'] = ['nonexistent_tool']
        self.service.save(doc)
        with self.assertRaises(ValueError): self.stage()
        self.assertEqual(list(self.release.iterdir()), [])
        self.service.save(document()); act = self.stage(2); self.approve(act)
        result = self.store.command('execute_approved_action', {'id': act['id']}, NOW)
        self.assertEqual(result['reason'], 'execution_not_implemented')
        self.assertIsNone(self.current())

    def test_unknown_receipt_survives_legacy_cancellation(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        self.discovery.fail = True
        self.service.execute(act['id'], NOW)
        self.store.command('cancel_action', {'id': act['id']}, NOW)
        # Legacy action cancellation cannot erase P6's durable side-effect receipt.
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'unknown')
        self.discovery.fail = False
        self.assertEqual(self.service.recover(act['id'], NOW)['status'], 'ok')

    def test_source_review_marks_release_without_erasing_execution_receipt(self):
        act = self.publish()
        self.assertEqual(self.service.discovery_status('mimi-secretary', 'meeting-brief')['status'], 'ok')
        result = self.service.revoke_source('source-1', NOW)
        self.assertEqual(result['releases'], [act['id']])
        self.assertEqual(self.service.discovery_status('mimi-secretary', 'meeting-brief')['status'], 'needs_review')
        self.assertEqual(self.store.conn.execute('SELECT state FROM secretary_skill_reviews').fetchone()[0], 'needs_review')
        self.assertEqual(self.service.execute(act['id'], NOW)['status'], 'ok')  # historical receipt

    def test_stage_replay_does_not_downgrade_published_candidate(self):
        act = self.publish()
        # Same already-approved content for an additional explicit target is a new action.
        staged = self.stage(profiles=['second'])
        self.assertNotEqual(staged['id'], act['id'])
        self.approve(staged)
        self.assertEqual(self.service.execute(staged['id'], NOW)['status'], 'ok')
        self.assertEqual(self.current('second')['version'], 1)

    def test_generic_staging_cannot_bypass_scenario_validation(self):
        class BadScenarios:
            def run(self, draft, scenario):
                return {'status': 'ok', 'observed': 'looks good', 'evidence': ['model assertion']}
        self.service.scenarios = BadScenarios()
        draft = self.service.save(document())
        forged = self.store.command('stage_action', {
            'action_type': 'secretary_skill_publish', 'target': 'meeting-brief',
            'payload': {'skill_id': 'meeting-brief', 'version': 1, 'content_hash': draft['content_hash'],
                        'profiles': ['mimi-secretary'], 'operation': 'publish',
                        'expected_heads': {'mimi-secretary': None}, 'request_generation': 0}}, NOW)['action']
        self.confirm.grants['user-event'] = forged['body_hash']
        with self.assertRaises(PermissionError): self.service.approve(forged['id'], 'user-event', NOW)
        self.assertIsNone(self.current())

    def test_restore_rechecks_prior_source_grant(self):
        self.publish()
        self.records.records['record-2'] = {'source_id': 'source-2', 'revision': 'r1', 'active': True, 'verified': True}
        doc = document(); doc['provenance'] = ['record-2']; doc['procedure'] = 'v2 from another source'
        self.service.save(doc); v2 = self.stage(2); self.approve(v2)
        self.assertEqual(self.service.execute(v2['id'], NOW)['status'], 'ok')
        revoke = self.stage(2, operation='revoke'); self.approve(revoke)
        self.records.records['record-1']['active'] = False
        with self.assertRaises(PermissionError): self.service.execute(revoke['id'], NOW)
        self.assertEqual(self.current()['version'], 2)

    def test_validation_and_provenance_artifacts_are_approval_bound(self):
        self.service.save(document()); act = self.stage(); self.approve(act)
        row = self.store.conn.execute('SELECT candidate_json FROM secretary_skill_candidates').fetchone()
        draft = json.loads(row[0]); draft['validation']['scenarios']['positive']['evidence'] = ['replacement']
        self.store.conn.execute('UPDATE secretary_skill_candidates SET candidate_json=?', (json.dumps(draft),))
        with self.assertRaises(PermissionError): self.service.execute(act['id'], NOW)
        self.assertIsNone(self.current())

    def test_repeated_same_version_release_revoke_removes_every_same_version(self):
        self.publish()
        repeat = self.stage(); self.approve(repeat)
        self.assertEqual(self.service.execute(repeat['id'], NOW)['status'], 'ok')
        revoke = self.stage(operation='revoke'); self.approve(revoke)
        self.assertEqual(self.service.execute(revoke['id'], NOW)['status'], 'ok')
        self.assertIsNone(self.current())
        self.assertEqual(self.service.discovery_status('mimi-secretary', 'meeting-brief')['status'], 'absent')

    def test_recover_cannot_unlock_a_live_executor_or_allow_stale_write(self):
        import threading
        self.publish()
        repeat = self.stage(); self.approve(repeat)
        entered, resume = threading.Event(), threading.Event()
        original = self.publisher.apply
        outcomes = []
        def paused(plan):
            entered.set()
            if not resume.wait(5): raise RuntimeError('test barrier timeout')
            return original(plan)
        def execute():
            outcomes.append(self.service.execute(repeat['id'], NOW))
        with patch.object(self.publisher, 'apply', side_effect=paused):
            thread = threading.Thread(target=execute)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                # A second service object in the same Core shares execution ownership.
                second = SkillReleaseService(self.store, self.records, ['read_calendar'], Scenarios(), self.confirm,
                                             self.publisher, ['mimi-secretary', 'second'])
                result = second.recover(repeat['id'], NOW)
                self.assertEqual(result['reason'], 'executor_active')
                self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM secretary_skill_locks').fetchone()[0], 1)
            finally:
                resume.set(); thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(outcomes[0]['status'], 'ok')
        self.publish('newest version')
        self.assertEqual(self.current()['version'], 2)
        self.assertEqual(self.service.discovery_status('mimi-secretary', 'meeting-brief')['version'], 2)
