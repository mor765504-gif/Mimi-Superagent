from core.tests.authority_fixture import client_for
"""B04 host/boundary checks without pretending a socket double proves AF_UNIX.

The real transport suite remains test_memory_transport; sandbox bind refusal is
reported separately. Here only socket construction/draining is doubled; Store,
controls, admin transactions, named dispatch and backup are actual code/I/O.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from types import SimpleNamespace

from assisthub_core import backup, contracts, store
from assisthub_core.server import CoreServer, _RequestHandler
from assisthub_core.service_host import ServiceUnavailable, ServiceRejected
from assisthub_core.memory_service import (MemoryService, MemoryRecoveryGuard,
    MemoryAuthorityPort, host_memory_paths, bind_host_memory)
from assisthub_core.tools.registry import ToolContext, call_tool
from assisthub_core.admin_cases import StudentAdminService, OPERATIONS

NOW = datetime(2026, 10, 18, tzinfo=timezone.utc)
GRANTS = {'rw':dict(owner_ref='alice', scope='work', read=True, write=True)}


class SocketBoundary:
    def __init__(self, path, st, **kwargs):
        # This assertion runs at the actual server's first socket construction.
        assert st._memory_recovery_guard.status()['state'] == 'READY'
        self.server_address = str(path)
    def serve_forever(self): pass
    def shutdown(self): pass
    def server_close(self): pass


class QuarantinedSocketBoundary(SocketBoundary):
    def __init__(self, path, st, **kwargs):
        assert st._memory_recovery_guard.status()['blockers'] == ['memory_recovery_quarantined']
        self.server_address = str(path)


class MemoryHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp', prefix='b04-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def host(self, root=None, **kwargs):
        root = root or self.root
        with patch('assisthub_core.server._UnixStreamServer', SocketBoundary):
            host = CoreServer(root/'db', root/'blobs', root/'public', host_socket_path=root/'host',
                service_scopes={}, memory_bindings=GRANTS, **kwargs)
        self.addCleanup(host.store.close)
        return host

    def port(self, host):
        return host.services.memory.bound_port(owner_ref='alice', scope='work')

    def test_host_constructs_before_socket_restart_preserves_continuity_and_stop_retires(self):
        host = self.host()
        self.assertIs(host.memory_guard, host.services.memory.recovery_guard)
        self.assertIs(host.memory_guard, host.services.student_admin.memory_guard)
        port = self.port(host)
        self.assertTrue(port('upsert_context', dict(subject_key='s', summary='legal'))['applied'])
        paths = host_memory_paths(host.store.db_path)
        before = [p.read_bytes() for p in paths]
        old_epoch = host.memory_guard.status()['store_epoch']
        host.start(); host.stop()
        with self.assertRaises(ServiceUnavailable): port('get_context', {})
        successor = self.host()
        self.assertEqual([p.read_bytes() for p in paths], before)
        self.assertEqual(successor.memory_guard.status()['store_epoch'], old_epoch)
        self.assertEqual(self.port(successor)('get_context', {})[0]['summary'], 'legal')
        with self.assertRaises(ServiceUnavailable): port('get_context', {})
        self.assertTrue(self.port(successor)('upsert_context', dict(subject_key='new', summary='new'))['applied'])

    def test_existing_original_requires_executable_adoption_and_retains_legal_calls(self):
        with store.Store(self.root/'db', self.root/'blobs') as original:
            original.command('upsert_context', dict(subject_key='s',summary='original'), NOW,
                             owner_ref='alice', scope='work')
        before = (self.root/'db').read_bytes()
        with self.assertRaisesRegex(ValueError, 'memory_trusted_adoption_required'):
            self.host()
        self.assertEqual((self.root/'db').read_bytes(), before)
        with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'):
            host = self.host()
        self.assertEqual(self.port(host)('get_context', {})[0]['summary'], 'original')

    def test_original_store_close_after_host_retirement_is_idempotent(self):
        original = store.Store(self.root/'db', self.root/'blobs')
        original.close()
        with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'):
            host = self.host()
        # The old descriptor number may already belong to the live host.
        original.close()
        with self.assertRaises(store.WriterLockError):
            store.Store(self.root/'db', self.root/'blobs')
        host.start(); host.stop()
        original.close()
        successor = self.host()
        self.assertTrue(self.port(successor)('upsert_context', dict(subject_key='s',summary='legal'))['applied'])
        with self.assertRaises(ServiceUnavailable): self.port(host)('get_context', {})

    def test_invalid_verified_event_precedes_guard_and_data_io(self):
        host = self.admin_host()
        service = host.services.student_admin
        event = dict(sender='owner',chat='chat',profile='secretary-school',event_id='event')
        invalid = [None, dict(event,profile='other')]
        invalid.extend({k:v for k,v in event.items() if k != field} for field in event)
        args = dict(kind='admin',subject='test application',credential={})
        handler = object.__new__(_RequestHandler)
        handler.server = SimpleNamespace(owner_server=host,store=host.store,privileged=True)
        replies = []
        handler._respond = replies.append
        request = json.dumps(dict(v='1',id='invalid-event',op='student_admin',
            args=dict(operation='create_admin_case',args=args,scope='admin'))).encode()
        for guard in (None, host.memory_guard):
            service.memory_guard = guard
            for broken in invalid:
                with self.subTest(guard=guard is not None,event=broken), \
                     patch.object(service.verifier,'verify_create_intent',return_value=broken), \
                     patch.object(host.memory_guard,'scope_fence',side_effect=AssertionError('guard accessed')), \
                     patch.object(host.store,'student_admin',side_effect=AssertionError('data IO')):
                    with self.assertRaises(contracts.ContractError):
                        service.call('create_admin_case',args,'admin')
                    handler._dispatch(request)
                    self.assertEqual(replies[-1]['error']['code'], 'BAD_REQUEST')
        grant = service.student_pack['admin_grants']['admin']
        grant.update(owner_ref='other',scope='private')
        self.assertEqual(service.call('create_admin_case',args,'admin')['reason'], 'authority_unavailable')
        grant.update(owner_ref='legacy',scope='shared')
        service.memory_guard = None
        with self.assertRaises(ServiceUnavailable): service.call('create_admin_case',args,'admin')
        service.memory_guard = host.memory_guard
        host.memory_guard.retire()
        with self.assertRaises(ServiceUnavailable): service.call('create_admin_case',args,'admin')

    def test_parallel_writer_refused_without_touching_other_socket(self):
        host = self.host()
        sentinel = self.root/'second'
        sentinel.write_text('untouched')
        with self.assertRaises(store.WriterLockError):
            with patch('assisthub_core.server._UnixStreamServer', side_effect=AssertionError('socket')):
                CoreServer(self.root/'db', self.root/'blobs', sentinel)
        self.assertEqual(sentinel.read_text(), 'untouched')
        self.assertEqual(self.port(host)('get_context', {}), [])

    def test_startup_missing_corrupt_revoked_and_old_epoch_controls_preserve_bytes(self):
        for mutation in ('missing-authority','missing-control','corrupt-authority','corrupt-control',
                         'revoked-authority','revoked-control','old-epoch'):
            with self.subTest(mutation=mutation):
                root = self.root/mutation
                host = self.host(root)
                host.store.close()
                authority, control = host_memory_paths(root/'db')
                target = authority if 'authority' in mutation else control
                if mutation.startswith('missing'):
                    target.unlink()
                elif mutation.startswith('corrupt'):
                    target.write_text('{')
                else:
                    record = json.loads(target.read_text())
                    record['authority_epoch' if mutation=='old-epoch' else 'state'] = 'REVOKED'
                    target.write_text(json.dumps(record))
                before = {p:p.read_bytes() for p in (root/'db', authority, control) if p.exists()}
                with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'), \
                     patch('assisthub_core.server.store.Store', side_effect=AssertionError('opened')):
                    with self.assertRaises(ValueError): self.host(root)
                self.assertEqual({p:p.read_bytes() for p in before}, before)

    def test_recovery_host_all_states_closed_before_socket_and_preserve_bytes(self):
        for state in ('QUARANTINED', 'RECONCILING', 'READY_TO_ACTIVATE'):
            with self.subTest(state=state):
                root = self.root/state
                original = self.host(root)
                self.port(original)('upsert_context', dict(subject_key='s',summary='retained'))
                identity = original.memory_guard.authority.identity()
                original.memory_guard.begin_restore(recovery_id='host-fixture',snapshot_manifest={})
                original.store.close()
                authority, control = host_memory_paths(root/'db')
                record = json.loads(control.read_text())
                record['state'] = state
                if state == 'READY_TO_ACTIVATE':
                    record.update({k:identity[k] for k in ('authority_id','authority_epoch')})
                control.write_text(json.dumps(record))
                before = {p:p.read_bytes() for p in (root/'db',authority,control)}
                with patch('assisthub_core.server._UnixStreamServer', QuarantinedSocketBoundary):
                    host = CoreServer(root/'db',root/'blobs',root/'public',host_socket_path=root/'host',
                                      memory_bindings=GRANTS)
                self.addCleanup(host.store.close)
                handler = object.__new__(_RequestHandler)
                handler.server = SimpleNamespace(owner_server=host, store=host.store, privileged=True)
                for operation, args in (
                        ('get_context', {}), ('get_memory_snapshot', {}),
                        ('upsert_context',dict(subject_key='bad',summary='bad')),
                        ('close_context',dict(subject_key='s',expected_version=1)),
                        ('withdraw_context',dict(subject_key='s',expected_version=1))):
                    with self.assertRaisesRegex(ServiceUnavailable,'memory_recovery_quarantined'):
                        host.services.call('memory',dict(selector='rw',operation=operation,args=args),privileged=True)
                    if operation != 'get_memory_snapshot':
                        result = handler._call_tool(host.store,dict(name=operation,args=args,binding_ref=client_for(host).binding_ref))
                        self.assertEqual(result['status'],'unavailable')
                        self.assertEqual(result['error'],'memory_recovery_quarantined')
                self.assertEqual(handler._call_op('ping',{})['memory']['blockers'],
                                 ['memory_recovery_quarantined'])
                self.assertNotEqual(handler._call_tool(host.store,dict(name='get_tasks',binding_ref=client_for(host).binding_ref))['status'],'unavailable')
                for name in ('get_system_overview','get_source_health'):
                    result = handler._call_tool(host.store,dict(name=name,binding_ref=client_for(host).binding_ref))
                    self.assertIn('memory_recovery_quarantined',result['coverage_gaps'])
                with self.assertRaisesRegex(ServiceUnavailable,'memory_recovery_quarantined'):
                    backup.snapshot(host.store.db_path,host.store.blob_dir,root/'denied-backup')
                self.assertFalse((root/'denied-backup').exists())
                self.assertEqual({p:p.read_bytes() for p in before},before)
                host.start();host.stop()
                self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_recovery_host_does_not_activate_when_control_changes_to_ready(self):
        original = self.host()
        original.memory_guard.begin_restore(recovery_id='latched',snapshot_manifest={})
        original.store.close()
        authority, control = host_memory_paths(self.root/'db')
        with patch('assisthub_core.server._UnixStreamServer', QuarantinedSocketBoundary):
            host = CoreServer(self.root/'db',self.root/'blobs',self.root/'public')
        self.addCleanup(host.store.close)
        record = json.loads(control.read_text())
        identity = json.loads(authority.read_text())
        record.update(state='READY',recovery_id=None,
                      **{k:identity[k] for k in ('authority_id','authority_epoch')})
        control.write_text(json.dumps(record))
        before = {p:p.read_bytes() for p in (self.root/'db',authority,control)}
        with self.assertRaisesRegex(ServiceUnavailable,'memory_recovery_quarantined'):
            self.port(host)('get_context',{})
        self.assertEqual(host.memory_guard.status()['state'],'QUARANTINED')
        host.store.close()
        self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_controls_refuse_alias_unsafe_mode_hardlink_and_blob_containment(self):
        for kind in ('symlink','mode','hardlink'):
            with self.subTest(kind=kind):
                root = self.root/kind
                host = self.host(root); host.store.close()
                authority, control = host_memory_paths(root/'db')
                if kind=='symlink':
                    control.rename(root/'retained');control.symlink_to(root/'retained')
                elif kind=='mode': control.chmod(0o622)
                else: os.link(control, root/'alias')
                before = control.read_bytes()
                with self.assertRaises(ValueError): self.host(root)
                self.assertEqual(control.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, 'inside_snapshot'):
            with patch('assisthub_core.server.store.Store', side_effect=AssertionError('opened')):
                CoreServer(self.root/'nested'/'db', self.root/'nested', self.root/'s')

    def test_named_context_uses_host_port_and_no_reader_or_command_fallback(self):
        host = self.host(tool_owner_ref='alice', tool_scope='work')
        handler = object.__new__(_RequestHandler)
        handler.server = SimpleNamespace(owner_server=host)
        def tool(name, args=None):
            return handler._call_tool(host.store, dict(name=name,args=args or {},binding_ref=client_for(host).binding_ref))
        first = tool('upsert_context', dict(subject_key='s',summary='secret'))['data']
        self.assertTrue(first['applied'])
        self.assertEqual(tool('get_context')['data']['items'][0]['owner_ref'], 'alice')
        self.assertEqual(host.services.memory.call_bound('get_context', {}, owner_ref='bob', scope='work'), [])
        for name in ('get_context','upsert_context','close_context','withdraw_context'):
            self.assertEqual(tool(name, dict(owner_ref='bob'))['error'], 'host_bound_context')
        closed = tool('close_context', dict(subject_key='s', expected_version=1))['data']
        self.assertTrue(closed['applied'])
        self.assertEqual(tool('get_context')['data']['items'], [])
        self.assertEqual(len(tool('get_context', dict(include_historical=True))['data']['items']), 1)
        withdrawn = tool('withdraw_context', dict(subject_key='s', expected_version=2))['data']
        self.assertTrue(withdrawn['applied']); self.assertIsNone(withdrawn['context'])
        self.assertEqual(tool('get_context', dict(include_historical=True))['data']['items'], [])
        self.assertNotIn('secret', str(withdrawn))
        def forbidden(*a, **k): self.fail('unguarded fallback')
        from core.tests.authority_fixture import trusted_tools
        ctx = ToolContext(forbidden, {}, command=forbidden, **trusted_tools())
        for name in ('get_context','upsert_context','close_context','withdraw_context'):
            self.assertEqual(call_tool(name, {}, ctx)['error'], 'memory_current_authority_unavailable')
        control = host_memory_paths(host.store.db_path)[1]
        control.unlink()
        for name in ('get_context','upsert_context','close_context','withdraw_context'):
            args = dict(subject_key='s',summary='bad') if name=='upsert_context' else (
                dict(subject_key='s',expected_version=3) if name!='get_context' else {})
            self.assertEqual(tool(name, args)['status'], 'unavailable')
        self.assertEqual(host.store.conn.execute('SELECT version FROM context_items').fetchone()[0], 3)

    def admin_host(self):
        pack = dict(checkpoint_dir=str(self.root/'checkpoints'), school_grants={}, deadline_bindings=[],
            admin_grants={'admin':dict(owner_ref='legacy',scope='shared',operations=sorted(OPERATIONS),
                                       mail_account_ref='fixture@example.invalid')})
        verifier = SimpleNamespace(verify_create_intent=lambda *a, **k:dict(sender='owner',chat='chat',
                                  profile='secretary-school',event_id='test-event'))
        return self.host(student_pack=pack, student_turn_verifier=verifier)

    def create_case(self, host):
        return host.services.student_admin.call('create_admin_case',
            dict(kind='admin',subject='test application',credential={}), 'admin')['case']

    def phase_args(self, host, case):
        account = hashlib.sha256(b'fixture@example.invalid').hexdigest()
        payload = dict(admin_observation=dict(case_id=case['case_id'],phase='preparing'),
            coverage=dict.fromkeys(('complete','thread_complete','attachments_complete','scope_resolved'),True),
            body_hash='sha256:'+'a'*64,thread_hash='sha256:'+'b'*64)
        env = contracts.make_envelope('gmail','account:'+account+':semantic:test','email_semantic',payload,NOW.isoformat())
        receipt = host.store.ingest(env)
        return dict(case_id=case['case_id'],expected_case_version=case['version'],expected_phase_version=0,
                    phase='preparing', receipt_id=receipt['receipt_id'])

    def test_admin_context_normal_atomicity_and_guardless_quarantine_negatives(self):
        host = self.admin_host(); case = self.create_case(host)
        service = host.services.student_admin
        args = self.phase_args(host,case)
        before = host.store.conn.execute('SELECT COUNT(*) FROM context_items').fetchone()[0]
        # Later link refusal must roll back the Context in the same transaction.
        with patch('assisthub_core.admin_cases._link', side_effect=contracts.CommandAbort(
                contracts.CommandRefusal('injected_link_refusal'))):
            self.assertFalse(service.call('set_admin_phase',args,'admin')['applied'])
        self.assertEqual(host.store.conn.execute('SELECT COUNT(*) FROM context_items').fetchone()[0], before)
        result = service.call('set_admin_phase',args,'admin')
        self.assertTrue(result['applied']);self.assertEqual(result['phase_context']['summary'],'preparing')
        read = dict(case_id=case['case_id'])
        self.assertEqual(service.call('read_admin_case',read,'admin')['phase'],'preparing')
        bare = StudentAdminService(host.store, service.student_pack, service.verifier)
        with self.assertRaises(ServiceUnavailable): bare.call('read_admin_case',read,'admin')
        host.memory_guard.begin_restore(recovery_id='quarantine',snapshot_manifest={})
        for operation, values in (('read_admin_case',read), ('set_admin_phase',args)):
            with self.assertRaises(ServiceUnavailable): service.call(operation,values,'admin')

    def test_admin_committed_write_then_publication_failure_keeps_applied(self):
        host = self.admin_host();case = self.create_case(host)
        args = self.phase_args(host,case)
        with patch.object(host.memory_guard, 'verify_records', side_effect=RuntimeError('proof_failed')):
            result = host.services.student_admin.call('set_admin_phase', args, 'admin')
        self.assertTrue(result['applied']);self.assertIsNone(result['phase_context'])
        self.assertEqual(host.store.conn.execute('SELECT summary FROM context_items').fetchone()[0], 'preparing')

    def test_memory_committed_receipt_survives_unexpected_publication_failure(self):
        host = self.host()
        with patch.object(host.memory_guard, 'verify_records', side_effect=RuntimeError('proof_failed')):
            result = self.port(host)('upsert_context',dict(subject_key='s',summary='committed'))
        self.assertTrue(result['applied']);self.assertIsNone(result['context'])
        self.assertEqual(self.port(host)('get_context',{})[0]['summary'],'committed')

    def test_snapshot_uses_guard_and_fences_parallel_original_writer(self):
        from assisthub_core.memory_service import _LIVE_GUARDS
        class Retired: pass
        retired = Retired()
        retired.store = SimpleNamespace(db_path=self.root/'removed-db')
        key = str(self.root/'removed-db')
        _LIVE_GUARDS[key] = retired
        self.addCleanup(lambda:_LIVE_GUARDS.pop(key,None))
        host = self.host();port=self.port(host)
        port('upsert_context',dict(subject_key='s',summary='legal'))
        entered, done = threading.Event(), threading.Event()
        errors=[];threads=[]
        def writer():
            entered.set()
            try:host.store.command('upsert_context',dict(subject_key='other',summary='later'),NOW)
            except BaseException as exc:errors.append(exc)
            finally:done.set()
        original = backup._snapshot
        def snapshot(*args):
            worker=threading.Thread(target=writer);threads.append(worker);worker.start()
            self.assertTrue(entered.wait(2));self.assertFalse(done.wait(.05))
            self.assertEqual(host.memory_guard._control()['state'],'QUIESCING')
            return original(*args)
        with patch.object(backup, '_snapshot', side_effect=snapshot):
            manifest=backup.snapshot(host.store.db_path,host.store.blob_dir,self.root/'package')
        self.assertTrue(done.wait(2));threads[0].join(2);self.assertEqual(errors,[])
        self.assertEqual(set(manifest),{'contract_version','schema_version','created_at','blobs','row_counts'})
        self.assertEqual({p.name for p in (self.root/'package').iterdir()},{'core.db','manifest.json','blobs'})
        self.assertEqual(host.memory_guard.status()['state'],'READY')
        alias = self.root/'alias.db'
        os.link(host.store.db_path, alias)
        with self.assertRaisesRegex(ValueError, 'memory_snapshot_binding_mismatch'):
            backup.snapshot(alias,host.store.blob_dir,self.root/'alias-package')
        self.assertFalse((self.root/'alias-package').exists())
        host.memory_guard.control_path.unlink()
        with self.assertRaises(ServiceUnavailable):
            backup.snapshot(host.store.db_path,host.store.blob_dir,self.root/'denied-package')
        self.assertFalse((self.root/'denied-package').exists())

    def test_host_snapshot_passes_actual_b14_manifest_and_package_inspector(self):
        from deploy.mimi_cli.recovery import _inspect
        host = self.host()
        self.port(host)('upsert_context', dict(subject_key='s',summary='legal'))
        package = self.root/'package'
        backup.snapshot(host.store.db_path,host.store.blob_dir,package)
        package.chmod(0o700);(package/'blobs').chmod(0o700)
        report = _inspect(package)
        self.assertEqual(report['state'],'verified_core_snapshot')
        self.assertFalse(report['full_ready'])
        self.assertFalse(report['runtime_activated'])

    def test_offline_seed_inside_package_without_controls_keeps_package_contract(self):
        package = self.root/'package'
        seed = package/'input/core.sqlite3'
        source = self.root/'source.db'
        with store.Store(source, self.root/'blobs'):
            pass
        seed.parent.mkdir(parents=True)
        os.link(source, seed)
        manifest = backup.snapshot(seed, self.root/'blobs', package)
        self.assertEqual(set(manifest), {'contract_version', 'schema_version', 'created_at',
                                        'blobs', 'row_counts'})
        # The caller owns the temporary input; snapshot adds only the frozen set.
        import shutil
        shutil.rmtree(package/'input')
        self.assertEqual({p.name for p in package.iterdir()}, {'core.db', 'manifest.json', 'blobs'})

    def test_offline_seed_inside_package_refuses_existing_or_symlink_controls(self):
        for index, kind in enumerate(('authority', 'control', 'dangling-link', 'outside-link')):
            with self.subTest(kind=kind):
                package = self.root/str(index)
                seed = package/'input/core.sqlite3'
                with store.Store(seed, self.root/(str(index)+'-blobs')):
                    pass
                authority, control = host_memory_paths(seed)
                if kind == 'authority':
                    authority.write_text('{}')
                elif kind == 'control':
                    control.write_text('{}')
                else:
                    control.symlink_to(self.root/'outside-control')
                    if kind == 'outside-link':
                        (self.root/'outside-control').write_text('{}')
                with self.assertRaisesRegex(ValueError, 'memory_control_inside_snapshot_target'):
                    backup.snapshot(seed, self.root/(str(index)+'-blobs'), package)
                self.assertFalse((package/'manifest.json').exists())

    def test_offline_control_beside_source_still_requires_current_authority(self):
        source = self.root/'source.db'
        with store.Store(source, self.root/'blobs'):
            pass
        authority, control = host_memory_paths(source)
        for path in (authority, control):
            with self.subTest(path=path.name):
                path.write_text('{}')
                with self.assertRaisesRegex(ServiceUnavailable, 'memory_current_authority_unavailable'):
                    backup.snapshot(source, self.root/'blobs', self.root/'package')
                path.unlink()
        self.assertFalse((self.root/'package').exists())

    def test_snapshot_refuses_existing_guard_controls_inside_destination(self):
        package = self.root/'package'
        host = self.host(memory_authority_path=package/'external-authority.json')
        with self.assertRaisesRegex(ValueError, 'memory_control_inside_snapshot_target'):
            backup.snapshot(host.store.db_path, host.store.blob_dir, package)
        with self.assertRaisesRegex(ValueError, 'memory_control_inside_snapshot_target'):
            backup.snapshot(host.store.db_path, host.store.blob_dir, self.root)
        self.assertFalse((package/'manifest.json').exists())

    def test_restore_quarantine_adoption_refusal_and_exclusive_reconciled_successor(self):
        host=self.host();port=self.port(host)
        port('upsert_context',dict(subject_key='secret',summary='withdraw me'))
        backup.snapshot(host.store.db_path,host.store.blob_dir,self.root/'old')
        port('withdraw_context',dict(subject_key='secret',expected_version=1))
        port('upsert_context',dict(subject_key='kept',summary='current legal'))
        target=self.root/'target';target_db=target/'db';target_blobs=target/'blobs'
        self.assertTrue(backup.restore(self.root/'old',target_db,target_blobs))
        marker=host_memory_paths(target_db)[1]
        quarantined=json.loads(marker.read_text())
        self.assertEqual(set(quarantined),{'store_id','store_epoch','state','recovery_id'})
        self.assertEqual(quarantined['state'],'QUARANTINED')
        before=target_db.read_bytes(),marker.read_bytes()
        with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'):
            with patch('assisthub_core.server._UnixStreamServer', QuarantinedSocketBoundary):
                quarantined_host=CoreServer(target_db,target_blobs,target/'public')
            with self.assertRaisesRegex(ServiceUnavailable, 'memory_recovery_quarantined'):
                self.port(quarantined_host)('get_context', {})
            quarantined_host.store.close()
        self.assertEqual((target_db.read_bytes(),marker.read_bytes()),before)
        restored=store.Store(target_db,target_blobs);self.addCleanup(lambda:restored.close())
        authority=host.memory_guard.authority
        guard=MemoryRecoveryGuard(restored,authority=authority,control_path=marker)
        service=MemoryService(restored,GRANTS,lambda:NOW,recovery_guard=guard)
        with self.assertRaises(ServiceUnavailable):service.call('get_context',{},'rw')
        with self.assertRaisesRegex(ServiceRejected, "memory_authority_binding_mismatch"):guard.initialize_live()
        ticket=guard.begin_restore(recovery_id='trusted-restore',snapshot_manifest={})
        with self.assertRaisesRegex(ServiceUnavailable,'memory_reconciliation_required'):guard.reconcile(ticket)
        backup.snapshot(host.store.db_path,host.store.blob_dir,self.root/'current')
        source=sqlite3.connect(self.root/'current'/'core.db')
        try:
            with restored._lock:source.backup(restored.conn)
        finally:source.close()
        receipt=guard.reconcile(ticket)
        authority.handoff(restored,store_epoch=guard.status()['store_epoch'])
        guard.activate(receipt)
        snapshot=service.call('get_memory_snapshot',{},'rw')
        self.assertEqual([i['summary'] for i in snapshot['facts']],['current legal'])
        self.assertEqual(snapshot['tombstones'][0]['subject_key'],'secret')
        self.assertNotIn('withdraw me',str(snapshot))
        self.assertTrue(service.call('upsert_context',dict(subject_key='new',summary='new legal'),'rw')['applied'])
        with self.assertRaises(ServiceUnavailable):port('get_context',{})
        # A trusted successor retains the ORIGINAL external continuity authority.
        # It does not manufacture a target authority from the restored package.
        restored.close()
        successor = self.host(target, memory_authority_path=authority.control_path)
        self.assertEqual({i['subject_key']:i['summary'] for i in self.port(successor)('get_context', {})}['new'], 'new legal')
        self.assertTrue(self.port(successor)('upsert_context',
            dict(subject_key='restart',summary='restart legal'))['applied'])


if __name__ == '__main__': unittest.main()
