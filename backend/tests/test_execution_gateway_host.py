"""Actual gateway/store/process composition, without upstream Hermes or a model.

Only profile/config resolution is a controlled collaborator. The owned gateway,
Core authorization, journal, scheduler, subprocess and receipt parsing are real.
"""
import asyncio
import contextvars
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'core'), str(ROOT/'deploy/hermes/plugins')]


class OwnedGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_gateway_process_and_same_host_writer_takeover(self):
        from mimi_orchestration.gateway import start_gateway, stop_gateway
        from mimi_orchestration.schema import migrate
        from deploy.mimi_cli.mimi_execution import load, authority_gate
        from assisthub_core.tools.authority import HostAuthority, HostIdentity
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            path=root/'execution-gateway.json'
            config={'version':1,'processes':{'echo':{'kind':'tool_exec','argv':[sys.executable,'-I','-c',
                'import sys,time; time.sleep(.15); print(sys.stdin.read())'], 'env':{}, 'timeout':3,
                'output_limit':1024,'codec':'text','resource_key':'process-slots','capacity':1}}}
            path.write_text(json.dumps(config));path.chmod(0o600)
            catalog=load(path,root)
            projection={'mimi_orchestration':{'enabled':True,'environments':{'work':{'cwd':str(root)}}}}
            catalog.project(projection)
            db=sqlite3.connect(root/'session.db');migrate(db);db.commit()
            authority=HostAuthority(); identity=HostIdentity('owner','default','local','shared',1)
            ref=authority.register(current=lambda:identity,permits=lambda *args:True,catalog=catalog.capabilities)
            runner=SimpleNamespace(_session_db=SimpleNamespace(_conn=db,_lock=threading.RLock()),
                _mimi_execution_catalog=catalog,_mimi_execution_authorize=authority_gate(authority,ref),
                _resume_owner_authorized=lambda *args:True)
            # Native bridge is constructed normally, but no native/model task is submitted.
            config_module=ModuleType('hermes_cli.config')
            config_module.load_config_readonly=lambda:projection
            parent_module=ModuleType('hermes_cli');parent_module.config=config_module
            with patch.dict(sys.modules,{'hermes_cli':parent_module,'hermes_cli.config':config_module}), \
                    patch('mimi_orchestration.gateway._profile_name',return_value='default'):
                try:
                    await start_gateway(runner)
                    service=runner._mimi_orchestration
                    turn=SimpleNamespace(source=SimpleNamespace(),session_key='session',user_config=projection)
                    service.policy.parents[('u','s')]=(turn,SimpleNamespace(session_cwd=str(root)),
                        projection['mimi_orchestration'],contextvars.copy_context())
                    ctx=dict(principal_ref='u',scope_ref='s',origin_event_id='request',writer_epoch=service.runtime.writer_epoch)
                    node=dict(node_key='echo',goal='received',context_refs=[],result_rule={'kind':'native_check',
                        'name':'native_summary_equals','expected':'received'},execution_profile_ref='exec:echo',
                        environment_ref='work',resource_claims={'process-slots':1})
                    reply=service.runtime.submit_plan(ctx,'request',1,[node],[])
                    tid=reply['refs']['echo']
                    for _ in range(100):
                        task=service.runtime.store.get('tasks',tid)
                        if task['current_attempt'] and runner._mimi_process_bridge.tickets:break
                        await asyncio.sleep(.01)
                    bridge=runner._mimi_process_bridge
                    self.assertEqual(len(bridge.tickets),1)
                    old_epoch=service.runtime.writer_epoch
                    await stop_gateway(runner)
                    await start_gateway(runner)
                    self.assertIs(runner._mimi_process_bridge,bridge)
                    runtime=runner._mimi_orchestration.runtime
                    self.assertGreater(runtime.writer_epoch,old_epoch)
                    for _ in range(150):
                        task=runtime.store.get('tasks',tid)
                        if task['disposition']=='SATISFIED':break
                        await asyncio.sleep(.01)
                    self.assertEqual(task['disposition'],'SATISFIED')
                    self.assertEqual(len(bridge.tickets),1)
                    attempt=runtime.store.get('attempts',task['current_attempt'])
                    self.assertTrue(attempt['quiet'])
                    self.assertEqual(attempt['native_ref']['backend_kind'],'process')
                    self.assertEqual(runner._mimi_inference_ports,{})
                    authority.revoke(ref)
                    self.assertFalse(service.policy.authorize_external(attempt['execution_binding'],'echo'))
                finally:
                    if getattr(runner,'_mimi_process_bridge',None):await runner._mimi_process_bridge.close()
                    await stop_gateway(runner)
                    db.close()

    async def test_legacy_configuration_creates_no_process_executor(self):
        from mimi_orchestration.gateway import start_gateway,stop_gateway
        from mimi_orchestration.schema import migrate
        db=sqlite3.connect(':memory:');migrate(db);db.commit()
        runner=SimpleNamespace(_session_db=SimpleNamespace(_conn=db,_lock=threading.RLock()))
        config_module=ModuleType('hermes_cli.config');config_module.load_config_readonly=lambda:{'mimi_orchestration':{'enabled':True}}
        parent_module=ModuleType('hermes_cli');parent_module.config=config_module
        with patch.dict(sys.modules,{'hermes_cli':parent_module,'hermes_cli.config':config_module}):
            try:
                await start_gateway(runner)
                self.assertIsNone(runner._mimi_orchestration.runtime.adapter.process)
                self.assertFalse(hasattr(runner,'_mimi_process_bridge'))
            finally:
                await stop_gateway(runner);db.close()


class InstalledClosureTests(unittest.TestCase):
    def test_new_modules_are_in_the_finite_installed_payload(self):
        from deploy.mimi_cli.payload import payload
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            # Resolve this owned fixture's OS temp alias (Darwin /var -> /private/var).
            # Product safe_path must continue rejecting user-controlled symlinks.
            root=Path(directory).resolve()/'installed'
            compiled=payload(root,'synthetic')
            names=['deploy/mimi_cli/mimi_execution.py'] + [
                'deploy/hermes/plugins/mimi_orchestration/'+name+'.py'
                for name in ('execution_port','executor_router','process_bridge','inference_port')]
            for name in names:
                path=root/'app'/name
                self.assertEqual(compiled[path],(ROOT/name).read_bytes())
            # Extract the actual finite payload, then import outside the source checkout.
            for path,data in compiled.items():
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'PYTHONPATH':os.pathsep.join([
                str(root/'app'),str(root/'app/core'),str(root/'app/deploy/hermes/plugins')]),
                'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1'}
            result=subprocess.run([sys.executable,'-c',
                'from deploy.mimi_cli.mimi_execution import ExecutionCatalog; '
                'from mimi_orchestration.process_bridge import ProcessBridge; '
                'from mimi_orchestration.inference_port import AgyInferencePort; '
                'from deploy.hermes.ui26_connections_bridge import peer_uid; '
                'assert not ExecutionCatalog().capabilities'],cwd=directory,env=env,
                stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)


class ProcessProgressTests(unittest.TestCase):
    def test_process_receipt_uses_existing_authorized_progress_projection(self):
        from deploy.mimi_cli.tests.test_mimi_progress import ProgressTests
        fixture=ProgressTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        tid=fixture.submit(fixture.route1,'process-result')
        task=fixture.native_store.get('tasks',tid);basis=fixture.runtime._basis(task)
        reference={'version':1,'backend_kind':'process','execution_id':'exec-'+'a'*32,'instance_id':'host'}
        result_ref=reference['execution_id']+':result'
        with fixture.native_store.atomic(fixture.epoch):
            task['current_attempt']='external1'
            fixture.native_store.put('tasks',tid,task)
            fixture.native_store.put('attempts','external1',dict(attempt_id='external1',task_id=tid,
                native_ref=reference,basis=basis,phase='RUNNING',quiet=False))
        fixture.runtime.record_native_event(dict(event_id='process-finish',attempt_id='external1',
            native_ref=reference,native_seq=1,kind='execution_finished',evidence_ref='process-finish',
            receipt_id=result_ref,result_ref=result_ref,basis=basis,
            receipt={'results':[{'status':'completed','summary':'bounded process result'}]}))
        row=fixture.read(fixture.route1['native_sid'])['tasks'][0]['results'][0]
        self.assertEqual(row['result_ref'],result_ref)
        self.assertEqual(row['summaries'],['bounded process result'])
        self.assertEqual(row['verification'],'unverified')
        fixture.identity=dict(authenticated=True,principal='other',profile='default')
        from server.shared.transport import ApiError
        with self.assertRaises(ApiError):fixture.read(fixture.route1['native_sid'])


class TerminationEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_signal_denial_during_exit_does_not_escape(self):
        from mimi_orchestration.process_bridge import ProcessBridge
        class Exiting:
            pid = 123
            returncode = None
            async def wait(self):
                return self.returncode
        proc = Exiting()
        def denied(_pid, sig):
            if sig == 0 and proc.returncode is not None:
                raise ProcessLookupError('process group already exited')
            proc.returncode = 0
            raise PermissionError('signal denied during exit')
        bridge = ProcessBridge(asyncio.get_running_loop(), {}, lambda *args: True)
        with patch('mimi_orchestration.process_bridge.os.killpg', side_effect=denied):
            self.assertTrue(await bridge._terminate(proc))

    async def test_denied_stop_is_bounded_and_never_certifies_quiet(self):
        from mimi_orchestration.process_bridge import ProcessBridge
        class Running:
            pid = 123
            returncode = None
            async def wait(self):
                await asyncio.Event().wait()
        bridge = ProcessBridge(asyncio.get_running_loop(), {}, lambda *args: True)
        proc = Running()
        with patch('mimi_orchestration.process_bridge.os.killpg', side_effect=PermissionError('denied')):
            self.assertFalse(await asyncio.wait_for(bridge._terminate(proc), 2))
            self.assertFalse(bridge._quiet(proc))

    async def test_unconfirmed_stop_retains_unknown_until_owned_process_is_reaped(self):
        from mimi_orchestration.execution_port import ProcessProfile
        from mimi_orchestration.process_bridge import ProcessBridge
        from mimi_orchestration.native_executor import NativeExecutor
        from mimi_orchestration.schema import migrate
        with tempfile.TemporaryDirectory() as directory:
            db = sqlite3.connect(':memory:'); migrate(db); db.commit()
            p = ProcessProfile('test', 'tool_exec', (sys.executable, '-I', '-c',
                'import time; time.sleep(20)'), directory, {}, .05, 4096, 'text')
            bridge = ProcessBridge(asyncio.get_running_loop(), {'test': p}, lambda *args: True, interval=.01)
            events = []
            adapter = NativeExecutor(db, bridge, events.append, input_adapter=bridge)
            binding = dict(principal_ref='u', scope_ref='s', task_id='t', goal='bounded', context_refs=[],
                execution_profile_ref='exec:test', environment_ref='work', **p.descriptor())
            try:
                with patch('mimi_orchestration.process_bridge.os.killpg', side_effect=PermissionError('denied')):
                    await adapter.ensure_started('stop-denied', {}, binding)
                    await asyncio.wait_for(bridge.wait('stop-denied'), 4)
                    self.assertEqual((await adapter.observe('stop-denied'))['status'], 'UNKNOWN')
                    self.assertFalse(bridge.snapshot('stop-denied')['quiet'])
                    self.assertFalse(any(e['kind'] == 'execution_finished' for e in events))
                    self.assertFalse(any(e['kind'] == 'execution_quiet' for e in events))
                await bridge.close()
                self.assertTrue(bridge.snapshot('stop-denied')['quiet'])
                final = next(e for e in events if e['kind'] == 'execution_finished')
                self.assertEqual(final['receipt']['results'][0]['status'], 'error')
                self.assertEqual(final['receipt']['results'][0]['error_class'], 'TIMEOUT')
            finally:
                await bridge.close()
                db.close()

if __name__=='__main__':unittest.main()
