"""Execution gateway contract tests. No provider calls or user credentials."""
import asyncio
import importlib.util
import json
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'deploy/hermes/plugins')]


class AvailabilityTests(unittest.TestCase):
    def test_execution_port_is_implemented(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.execution_port'))

    def test_executor_router_is_implemented(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.executor_router'))

    def test_process_bridge_is_implemented(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.process_bridge'))

    def test_inference_port_is_implemented(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.inference_port'))


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.process_bridge'))
        from mimi_orchestration.execution_port import ProcessProfile
        from mimi_orchestration.process_bridge import ProcessBridge
        from mimi_orchestration.native_executor import NativeExecutor
        from mimi_orchestration.schema import migrate
        self.Profile, self.Bridge, self.Executor = ProcessProfile, ProcessBridge, NativeExecutor
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = sqlite3.connect(self.root / 'state.db')
        migrate(self.db); self.db.commit()
        self.events, self.bridges = [], []
        self.permitted = True

    async def asyncTearDown(self):
        for bridge in getattr(self, 'bridges', []):
            await bridge.close()
        if hasattr(self, 'db'): self.db.close()
        if hasattr(self, 'temp'): self.temp.cleanup()

    def make(self, script, *, kind='tool_exec', codec='text', timeout=2, output_limit=4096, env=None):
        profile = self.Profile('test', kind, (sys.executable, '-I', '-c', script),
                               str(self.root), env if env is not None else ({'HOME':str(self.root)} if kind=='agent_task' else {}), timeout, output_limit, codec)
        bridge = self.Bridge(asyncio.get_running_loop(), {'test': profile},
                             lambda binding, name: self.permitted, interval=.02)
        self.bridges.append(bridge)
        adapter = self.Executor(self.db, bridge, self.events.append, input_adapter=bridge)
        binding = dict(principal_ref='owner', scope_ref='chat', task_id='task', goal='hello',
                       context_refs=[], execution_profile_ref='exec:test', environment_ref='work',
                       **profile.descriptor())
        return profile, bridge, adapter, binding

    async def execute(self, script, **kwargs):
        p,b,a,binding = self.make(script, **kwargs)
        reply = await a.ensure_started('attempt', {'task_revision':1}, binding)
        await b.wait('attempt')
        await a.observe('attempt')
        return p,b,a,binding,reply

    def receipt(self):
        return next(e['receipt'] for e in self.events if e['kind'] == 'execution_finished')

    async def test_fixed_process_stdin_clean_environment_and_durable_receipt(self):
        p,b,a,binding,reply = await self.execute('import sys,os; print(sys.stdin.read()+"|"+str("ASSISTHUB_CORE_SOCKET" in os.environ))')
        self.assertEqual(reply['native_ref']['backend_kind'], 'process')
        self.assertNotIn('delegation_id', reply['native_ref'])
        self.assertEqual(self.receipt()['results'][0]['summary'], 'hello|False')
        self.assertEqual(self.receipt()['results'][0]['status'], 'completed')
        self.assertTrue(any(e['kind']=='execution_quiet' for e in self.events))
        self.assertEqual(len(a.read_events('attempt')), len(self.events))

    async def test_duplicate_attempt_is_not_reexecuted_and_changed_input_conflicts(self):
        p,b,a,binding = self.make('from pathlib import Path; p=Path("count"); p.write_text(p.read_text()+"x" if p.exists() else "x"); print("done")')
        first = await a.ensure_started('same', {'task_revision':1}, binding)
        second = await a.ensure_started('same', {'task_revision':1}, binding)
        self.assertEqual(first['native_ref'], second['native_ref'])
        await b.wait('same')
        self.assertEqual((self.root/'count').read_text(), 'x')
        conflict = await a.ensure_started('same', {'task_revision':1}, dict(binding, goal='changed'))
        self.assertEqual(conflict['status'], 'CONFLICT')

    async def test_authorization_rejected_before_any_launch(self):
        p,b,a,binding = self.make('print("should not launch")')
        self.permitted=False
        self.assertEqual((await a.ensure_started('denied', {}, binding))['status'], 'WAIT_CAPABILITY')
        self.assertIsNone(a._row('denied'))
        self.assertEqual(b.snapshot('denied')['known'], False)

    async def test_revocation_stops_running_process_without_success(self):
        p,b,a,binding = self.make('import time; time.sleep(20); print("BAD")')
        await a.ensure_started('attempt', {'task_revision':1}, binding)
        await b.wait_started('attempt')
        self.permitted=False
        await b.wait('attempt')
        result=self.receipt()['results'][0]
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['error_class'], 'AUTHORITY_REVOKED')
        self.assertTrue(b.snapshot('attempt')['quiet'])

    async def test_timeout_output_limit_and_nonzero_exit_are_not_success(self):
        for index,(script,kw,expected) in enumerate([
            ('import time; time.sleep(20)',{'timeout':.08},'TIMEOUT'),
            ('print("x"*20000)',{'output_limit':128},'OUTPUT_LIMIT'),
            ('import sys; print("bad"); sys.exit(7)',{},'PROCESS_EXIT'),
        ]):
            p,b,a,binding=self.make(script, **kw)
            await a.ensure_started(str(index), {'task_revision':1}, binding)
            await b.wait(str(index))
            receipt=a.read_events(str(index))
            row=next(e for e in receipt if e['kind']=='execution_finished')['receipt']['results'][0]
            self.assertEqual(row['status'],'error')
            self.assertEqual(row['error_class'],expected)

    async def test_cancel_requires_quiet_and_does_not_mark_completed(self):
        p,b,a,binding=self.make('import time; time.sleep(20)')
        first=await a.ensure_started('attempt', {'task_revision':1}, binding)
        await b.wait_started('attempt')
        stop=await a.request_stop('attempt', first['native_ref'], 'stop-1')
        self.assertEqual(stop['status'],'STOP_REQUESTED')
        await b.wait('attempt')
        self.assertTrue(b.snapshot('attempt')['quiet'])
        self.assertEqual(self.receipt()['results'][0]['error_class'],'CANCELLED')

    async def test_unsupported_live_input_returns_conflict_not_consumed(self):
        p,b,a,binding=self.make('import time; time.sleep(.1); print("ok")')
        first=await a.ensure_started('attempt', {}, binding)
        reply=await a.deliver('d', first['native_ref'], {'message_id':'m'}, {})
        self.assertEqual(reply['status'],'CONFLICT')
        self.assertEqual(reply['error'],'CAPABILITY_UNAVAILABLE:live_input')
        self.assertFalse(any(e['kind']=='request_included' for e in self.events))
        await b.wait('attempt')

    async def test_restart_unknown_attempt_never_starts_again(self):
        p,b,a,binding=self.make('print("once")')
        first=await a.ensure_started('attempt', {}, binding)
        await b.wait('attempt')
        # Simulate a durable launch whose terminal receipt was lost before a crash.
        with self.db:
            self.db.execute("UPDATE mimi_native_bindings SET phase='BOUND',result_ref=NULL WHERE attempt_id='attempt'")
            self.db.execute("DELETE FROM mimi_native_events WHERE attempt_id='attempt'")
        other=self.Bridge(asyncio.get_running_loop(), {'test':p}, lambda *args: True)
        self.bridges.append(other)
        recovered=self.Executor(self.db,other,self.events.append,input_adapter=other)
        reply=await recovered.ensure_started('attempt',{},binding)
        self.assertEqual(reply['status'],'RECONCILING')
        self.assertEqual((await recovered.observe('attempt'))['status'],'UNKNOWN')
        self.assertFalse(other.snapshot('attempt')['known'])

    async def test_config_fingerprint_change_is_not_silently_accepted(self):
        p,b,a,binding=self.make('print("ok")')
        changed=dict(binding,executor_revision='not-the-registered-revision')
        self.assertEqual((await a.ensure_started('attempt',{},changed))['status'],'WAIT_CAPABILITY')
        self.assertIsNone(a._row('attempt'))

    async def test_codex_jsonl_requires_terminal_and_uses_assistant_result(self):
        data='\n'.join(json.dumps(e) for e in [
            {'type':'item.completed','item':{'type':'agent_message','text':'Done'}},
            {'type':'turn.completed','usage':{'input_tokens':3,'output_tokens':2}}])
        await self.execute('print('+repr(data)+')',kind='agent_task',codec='codex_jsonl')
        self.assertEqual(self.receipt()['results'][0]['summary'],'Done')
        self.assertEqual(self.receipt()['results'][0]['status'],'completed')

    async def test_agent_execution_requires_explicit_private_home(self):
        with self.assertRaises(ValueError):
            self.make('print("ok")',kind='agent_task',codec='json',env={})
        with self.assertRaises(ValueError):
            self.make('print("ok")',kind='agent_task',codec='json',env={'HOME':str(Path.home())})

    async def test_zero_exit_without_structured_terminal_is_an_error(self):
        data=json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Done'}})
        await self.execute('print('+repr(data)+')',kind='agent_task',codec='codex_jsonl')
        self.assertEqual(self.receipt()['results'][0]['error_class'],'INVALID_RESULT')

    async def test_no_model_supplied_command_environment_or_authority(self):
        p,b,a,binding=self.make('print("ok")')
        for key,value in [('argv',['/bin/sh']),('env',{'X':'Y'}),('cwd','/'),('credential','bad')]:
            altered=dict(binding,**{key:value})
            self.assertEqual((await a.ensure_started(key,{},altered))['status'],'WAIT_CAPABILITY')


class RouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_native_and_missing_external_are_not_confused(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.executor_router'))
        from mimi_orchestration.executor_router import ExecutorRouter
        from mimi_orchestration.store import Store
        from mimi_orchestration.schema import migrate
        db=sqlite3.connect(':memory:'); migrate(db); db.commit()
        store=Store(db); epoch=store.acquire_writer('test')
        class Native:
            def __init__(self):self.calls=[]
            async def ensure_started(self,*args):self.calls.append(args);return {'status':'BOUND'}
            async def observe(self,*args):return {'status':'UNKNOWN'}
        native=Native(); router=ExecutorRouter(store,native)
        with store.atomic(epoch):
            store.put('attempts','old',{'execution_binding':{}})
            store.put('attempts','external',{'execution_binding':{'backend_kind':'process'}})
        self.assertEqual((await router.ensure_started('old',{},{}))['status'],'BOUND')
        self.assertEqual((await router.observe('external'))['status'],'UNKNOWN')
        self.assertEqual((await router.ensure_started('external',{},{}))['status'],'CONFLICT')
        self.assertEqual(len(native.calls),1)
        db.close()


class InferenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile, os
        self.assertIsNotNone(importlib.util.find_spec('mimi_orchestration.inference_port'))
        from mimi_orchestration.inference_port import AgyInferencePort
        self.Port=AgyInferencePort
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'agy.sock'
        self.requests=[]; self.allowed=True
        async def handle(reader,writer):
            raw=await reader.readline()
            if not raw:
                writer.close();await writer.wait_closed();return
            request=json.loads(raw)
            self.requests.append(request)
            writer.write((json.dumps({'ok':True,'text':'answer','structured':{'answer':'ok'},'model':'explicit-model','usage':{}})+'\n').encode())
            await writer.drain(); writer.close(); await writer.wait_closed()
        self.server=await asyncio.start_unix_server(handle,path=self.path)
        self.port=self.Port('agy',str(self.path),'explicit-model',os.getuid(),lambda ctx,name:self.allowed,timeout=1)
        self.ctx={'principal_ref':'owner','scope_ref':'chat'}

    async def asyncTearDown(self):
        if hasattr(self,'server'):self.server.close();await self.server.wait_closed()
        if hasattr(self,'temp'):self.temp.cleanup()

    async def test_inference_only_new_connection_exact_protocol(self):
        for i in range(2):
            reply=await self.port.infer(self.ctx,'hello',{'type':'object'})
            self.assertTrue(reply['ok'])
        self.assertEqual(len(self.requests),2)
        self.assertTrue(all(r['op']=='infer_once' and r['model']=='explicit-model' for r in self.requests))
        self.assertTrue(all(set(r)=={'op','model','schema','prompt','timeout'} for r in self.requests))

    async def test_inference_denied_before_connect(self):
        self.allowed=False
        with self.assertRaises(PermissionError):await self.port.infer(self.ctx,'x',{'type':'object'})
        self.assertEqual(self.requests,[])

    async def test_socket_identity_is_checked(self):
        import os
        port=self.Port('agy',str(self.path),'explicit-model',os.getuid()+1,lambda *a:True,timeout=1)
        with self.assertRaises(PermissionError):await port.infer(self.ctx,'x',{'type':'object'})
        self.assertEqual(self.requests,[])

    async def test_peer_identity_rechecked_before_prompt_is_sent(self):
        from unittest.mock import patch
        import os
        with patch('deploy.hermes.ui26_connections_bridge.peer_uid',return_value=os.getuid()+1):
            with self.assertRaises(PermissionError):
                await self.port.infer(self.ctx,'sensitive input',{'type':'object'})
        self.assertEqual(self.requests,[])


class CompositionTests(unittest.TestCase):
    def test_host_config_is_private_and_opt_in(self):
        import tempfile, os
        self.assertIsNotNone(importlib.util.find_spec('deploy.mimi_cli.mimi_execution'))
        from deploy.mimi_cli.mimi_execution import load
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); path=root/'execution-gateway.json'
            empty=load(path, root)
            self.assertEqual(empty.capabilities, frozenset())
            value={'version':1,'processes':{'status':{'kind':'tool_exec',
                'argv':[sys.executable,'-I','-c','print("ok")'], 'env':{},
                'timeout':10,'output_limit':1024,'codec':'text','resource_key':'process-slots','capacity':1}},'inference':{}}
            path.write_text(json.dumps(value)); path.chmod(0o600)
            catalog=load(path,root)
            self.assertEqual(catalog.capabilities,frozenset({('execution','status')}))
            projection={'mimi_orchestration':{'execution_profiles':{'inherit':{'source_profile':'default'}},'resource_capacities':{'cpu':1}}}
            catalog.project(projection)
            self.assertEqual(projection['mimi_orchestration']['execution_profiles']['exec:status']['executor_ref'],'status')
            self.assertNotIn('argv',json.dumps(projection))
            path.chmod(0o644)
            with self.assertRaises(ValueError):load(path,root)

    def test_core_authority_revoke_reaches_gateway(self):
        self.assertIsNotNone(importlib.util.find_spec('deploy.mimi_cli.mimi_execution'))
        from deploy.mimi_cli.mimi_execution import authority_gate
        sys.path.insert(0,str(ROOT/'core'))
        from assisthub_core.tools.authority import HostAuthority,HostIdentity
        authority=HostAuthority(); identity=HostIdentity('owner','default','local','shared',1)
        ref=authority.register(current=lambda:identity,permits=lambda *a:True,catalog={('execution','status')})
        check=authority_gate(authority,ref)
        self.assertTrue(check({'native_profile_ref':'default'},'status'))
        self.assertFalse(check({'native_profile_ref':'other'},'status'))
        authority.revoke(ref)
        self.assertFalse(check({'native_profile_ref':'default'},'status'))


class HostBindingTests(unittest.TestCase):
    def test_registered_external_profile_requires_scope_resource_and_current_authority(self):
        import tempfile, contextvars
        from types import SimpleNamespace
        from unittest.mock import patch
        from mimi_orchestration.gateway import HostPolicy
        from mimi_orchestration.execution_port import ProcessProfile
        from deploy.mimi_cli.mimi_execution import ExecutionCatalog
        with tempfile.TemporaryDirectory() as directory:
            profile=ProcessProfile('status','tool_exec',(sys.executable,'-I','-c','print("ok")'),directory,{},1,1024)
            runner=SimpleNamespace(_mimi_execution_catalog=ExecutionCatalog({'status':profile},{},{'process-slots':1}),
                _mimi_execution_authorize=lambda binding,name:True,
                _resume_owner_authorized=lambda key,source:True)
            settings={'enabled':True,'execution_profiles':{'exec:status':{'source_profile':'default','executor_ref':'status'},
                'inherit':{'source_profile':'default'}},'environments':{'work':{'cwd':directory}},
                'resource_capacities':{'process-slots':1,'cpu':1}}
            turn=SimpleNamespace(source=SimpleNamespace(),session_key='s',user_config={'delegation':{'max_concurrent_children':1}})
            parent=SimpleNamespace(model='existing-model',session_cwd=directory)
            policy=HostPolicy(runner,settings)
            policy.parents[('u','s')]=(turn,parent,settings,contextvars.copy_context())
            task=dict(principal_ref='u',scope_ref='s',execution_profile_ref='exec:status',environment_ref='work',resource_claims={'process-slots':1})
            with patch('mimi_orchestration.gateway._profile_name',return_value='default'):
                binding=policy.resolve_binding(task)
                self.assertEqual(binding.get('backend_kind'),'process')
                self.assertEqual(binding['executor_revision'],profile.descriptor()['executor_revision'])
                self.assertNotIn('argv',binding)
                combined=dict(task,**binding)
                self.assertTrue(policy.authorize_external(combined,'status'))
                self.assertEqual(policy.resolve_binding(dict(task,scope_ref='foreign'))['status'],'WAIT_CAPABILITY')
                self.assertEqual(policy.resolve_binding(dict(task,resource_claims={'cpu':1}))['status'],'WAIT_RESOURCE')
                self.assertFalse(policy.authorize_external(dict(combined,executor_revision='forged'),'status'))
                runner._mimi_execution_authorize=lambda *a:False
                self.assertFalse(policy.authorize_external(combined,'status'))
                self.assertEqual(policy.resolve_binding(task)['status'],'WAIT_CAPABILITY')
                # Missing registered backend must never take the native model route.
                runner._mimi_execution_catalog=ExecutionCatalog()
                self.assertEqual(policy.resolve_binding(task)['status'],'WAIT_CAPABILITY')
                native=policy.resolve_binding(dict(task,execution_profile_ref='inherit'))
                self.assertNotIn('backend_kind',native)
                self.assertEqual(native['native_profile_ref'],'default')

    def test_kernel_accepts_trusted_catalog_and_requires_authorizer(self):
        from deploy.mimi_cli.mimi_kernel import MimiKernel
        from deploy.mimi_cli.mimi_execution import ExecutionCatalog
        catalog=ExecutionCatalog()
        kernel=MimiKernel(host='127.0.0.1',port=12345,api_key='x'*32,owner='owner',core_socket='/tmp/core',
            lineage_socket='/tmp/lineage',execution_catalog=catalog,execution_authorize=lambda *a:False)
        self.assertIs(kernel.execution_catalog,catalog)
        with self.assertRaises(ValueError):
            MimiKernel(host='127.0.0.1',port=12345,api_key='x'*32,owner='owner',core_socket='/tmp/core',
                lineage_socket='/tmp/lineage',execution_catalog=catalog)


class RuntimeIntegrationTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = ProcessTests.asyncSetUp
    asyncTearDown = ProcessTests.asyncTearDown
    make = ProcessTests.make
    async def test_process_dependency_refuses_unconsumed_input_without_starving_independent_work(self):
        from mimi_orchestration.runtime import Runtime
        from mimi_orchestration.store import Store
        from mimi_orchestration.executor_router import ExecutorRouter
        from mimi_orchestration.gateway import HostPolicy
        p,b,a,binding=self.make('import sys; print(sys.stdin.read())')
        store=Store(self.db); epoch=store.acquire_writer('integration')
        def resolve(task):
            return dict(p.descriptor(),resource_capacities={'process-slots':1})
        runtime=Runtime(store,None,writer_epoch=epoch,resolve_binding=resolve,
                        verifiers={'native_summary_equals':HostPolicy._summary_equals},interval=.01)
        a.record_native_event=runtime.record_native_event
        class Native:
            async def ensure_started(self,*args):raise AssertionError('external fell through to Hermes')
        runtime.adapter=ExecutorRouter(store,Native(),a)
        ctx=dict(principal_ref='owner',scope_ref='chat',origin_event_id='m',writer_epoch=epoch)
        nodes=[dict(node_key=x,goal=x,context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':x},
                    execution_profile_ref='exec:test',environment_ref='work',resource_claims={'process-slots':1}) for x in ('A','B','C')]
        reply=runtime.submit_plan(ctx,'request',1,nodes,[dict(upstream='A',downstream='B',required_revision=1)])
        self.assertEqual(reply['outcome'],'ACCEPTED')
        for _ in range(200):
            await runtime.pump()
            if all(store.get('tasks',reply['refs'][key])['disposition']=='SATISFIED' for key in ('A','C')):break
            await asyncio.sleep(.01)
        self.assertTrue(all(store.get('tasks',reply['refs'][key])['disposition']=='SATISFIED' for key in ('A','C')))
        downstream=store.get('tasks',reply['refs']['B'])
        self.assertEqual(downstream['waiting_reason'],'WAIT_CAPABILITY')
        self.assertIsNone(downstream['current_attempt'])
        self.assertEqual(downstream['repair_needed']['kind'],'executor_required_input_unsupported')
        self.assertEqual(len(b.tickets),2)
        for tid in (reply['refs']['A'],reply['refs']['C']):
            attempt=store.get('attempts',store.get('tasks',tid)['current_attempt'])
            self.assertTrue(attempt['quiet'])
            self.assertEqual(attempt['native_ref']['backend_kind'],'process')
        tables={row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('mimi_native_bindings',tables)
        self.assertFalse(any('execution_gateway' in name for name in tables))
        await runtime.close()

    async def test_goal_only_executor_rejects_context_and_amendments_it_cannot_consume(self):
        p,b,a,binding=self.make('print("ok")')
        for change in ({'context_refs':['private-context']},{'recovery_context':{'inputs':[{'message_id':'change'}]}}):
            reply=await a.ensure_started(str(change),{},dict(binding,**change))
            self.assertEqual(reply['status'],'WAIT_CAPABILITY')
        self.assertEqual(b.tickets,{})

    async def test_actual_process_result_is_carried_to_native_downstream(self):
        from mimi_orchestration.runtime import Runtime
        from mimi_orchestration.store import Store
        from mimi_orchestration.executor_router import ExecutorRouter
        from mimi_orchestration.gateway import HostPolicy
        p,b,a,binding=self.make('import sys; print(sys.stdin.read())')
        store=Store(self.db);epoch=store.acquire_writer('process-to-native')
        def resolve(task):
            return (dict(p.descriptor(),resource_capacities={'process-slots':1})
                    if task['execution_profile_ref']=='exec:test' else {'resource_capacities':{'cpu':1}})
        runtime=Runtime(store,None,writer_epoch=epoch,resolve_binding=resolve,
            verifiers={'native_summary_equals':HostPolicy._summary_equals},interval=.01)
        a.record_native_event=runtime.record_native_event
        class Native:
            async def ensure_started(self,attempt_id,basis,binding):
                return {'status':'BOUND','native_ref':{'session_id':attempt_id}}
            async def observe(self,*args):return {'status':'RUNNING'}
            async def recovery_snapshot(self,*args):return {'events':[]}
            async def deliver(self,*args):return {'status':'QUEUED'}
        runtime.adapter=ExecutorRouter(store,Native(),a)
        ctx=dict(principal_ref='owner',scope_ref='chat',origin_event_id='m',writer_epoch=epoch)
        nodes=[dict(node_key=key,goal=key,context_refs=[],result_rule={'kind':'native_check',
            'name':'native_summary_equals','expected':key},execution_profile_ref=profile,
            environment_ref='work',resource_claims={resource:1})
            for key,profile,resource in [('process-source','exec:test','process-slots'),('native-reader','inherit','cpu')]]
        reply=runtime.submit_plan(ctx,'handoff',1,nodes,[dict(upstream='process-source',downstream='native-reader')])
        for _ in range(200):
            await runtime.pump()
            downstream=store.get('tasks',reply['refs']['native-reader'])
            if downstream['current_attempt']:break
            await asyncio.sleep(.01)
        self.assertIsNotNone(downstream['current_attempt'])
        source=store.get('tasks',reply['refs']['process-source'])
        self.assertEqual(source['disposition'],'SATISFIED')
        item=runtime.pending_inputs(downstream['current_attempt'])[0]
        self.assertEqual(item['kind'],'dependency_result')
        self.assertEqual(item['content_ref']['summary'],'process-source')
        self.assertEqual(item['content_ref']['result_id'],source['result_id'])
        self.assertEqual(len(b.tickets),1)
        await runtime.close()


if __name__ == '__main__':
    unittest.main()
