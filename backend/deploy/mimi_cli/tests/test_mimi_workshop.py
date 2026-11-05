"""Controlled executor; actual Core/C1, native Store/Runtime and UI routes."""
import asyncio
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from server.app import App, Request
from server.shared.profiles_host import ProfilesHost
from server.features.workshop_redo.feature import register as redo_routes
from server.features.workshop_hold_stop.feature import register as hold_routes
from server.features.org_formal.feature import register as formal_routes
from server.features.org_actual.feature import register as actual_routes
from deploy.mimi_cli.mimi_workshop import build
from server.shared.workshop_control import WorkshopError


class Executor:
    async def ensure_started(self, attempt_id, basis, execution_binding):
        return {'status':'BOUND', 'native_ref':{'delegation_id':attempt_id}}


class ProcessExecutor:
    """Controlled local runner; quiet is published only after actual process wait."""
    def __init__(self, root):
        self.root, self.processes, self.runtime, self.stop_gates, self.outputs = root, {}, None, {}, {}

    async def ensure_started(self, attempt_id, basis, execution_binding):
        program = 'from pathlib import Path; import time; print(Path("data.txt").read_text(), flush=True); time.sleep(30)'
        proc = await asyncio.create_subprocess_exec(sys.executable, '-c', program, cwd=self.root,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.processes[attempt_id] = proc
        ref = {'delegation_id':attempt_id}
        async def watch():
            await asyncio.sleep(.05)  # allow runtime to persist the returned binding
            base = dict(attempt_id=attempt_id,native_ref=ref,native_seq=1,evidence_ref='process-wait:'+attempt_id)
            self.runtime.record_native_event(dict(base,event_id='start:'+attempt_id,kind='execution_started'))
            self.outputs[attempt_id] = await proc.communicate()
            self.runtime.record_native_event(dict(base,event_id='quiet:'+attempt_id,kind='execution_quiet'))
        asyncio.create_task(watch())
        return {'status':'BOUND','native_ref':ref}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        proc = self.processes[attempt_id]
        if attempt_id not in self.stop_gates:
            gate = self.stop_gates[attempt_id] = asyncio.Event()
            async def delayed_stop():
                await gate.wait()
                if proc.returncode is None: proc.terminate()
            asyncio.create_task(delayed_stop())
        return {'status':'STOP_REQUESTED','native_ref':native_ref}

    async def observe(self, attempt_id):
        return {'status':'TERMINAL' if self.processes[attempt_id].returncode is not None else 'RUNNING'}

    async def recovery_snapshot(self, attempt_id): return {'events':[]}
    async def deliver(self, delivery_id, native_ref, input, basis): return {'status':'QUEUED'}


class BridgeTest(unittest.TestCase):
    def test_owned_process_stop_quiet_redo_and_c1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); repo=root/'repo'; repo.mkdir(); (repo/'data.txt').write_text('read-only')
            subprocess.run(['git','init','-q',str(repo)],check=True)
            core=CoreStore(root/'core.db',root/'blobs'); conn=sqlite3.connect(root/'native.db',check_same_thread=False)
            migrate(conn); conn.commit(); store=Store(conn); epoch=store.acquire_writer('process-test')
            port=object(); scope=('owner','default'); auth={'authenticated':True,'principal':'owner','profile':'default'}
            profiles=ProfilesHost(SimpleNamespace(store=core),selectors={scope:'x'},identity_for=lambda _:auth,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                    clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
            c1=profiles.services[scope]; r=c1.reserve('mimi','create'); a=c1.mark_native_attempt(port,r['route_id'],r['revision'])
            route=c1.complete_native(port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
            sid=route['native_sid']; path='/api/sessions/'+sid+'/chat'; envelope=c1.issue_turn(port,'turn',sid,'POST',path,b'{}')
            admitted=c1.admit_turn(port,envelope,native_sid=sid,hermes_profile='default',method='POST',path=path,body=b'{}')
            executor=ProcessExecutor(repo)
            class C1Client:
                def call(self, requested_scope, operation, **values):
                    if requested_scope != list(scope) or operation != 'validate': raise PermissionError('scope')
                    return c1.validate_operation(port,values['operation_id'])
            class Resolver:
                runner=SimpleNamespace(_ui26_native_client=C1Client())
                def resolve(self, task): return {'resource_capacities':{'cpu':1}}
            runtime=Runtime(store,executor,writer_epoch=epoch,resolve_binding=Resolver().resolve,interval=.1)
            executor.runtime=runtime
            ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='test',writer_epoch=epoch)
            node=dict(node_key='one',goal='read local file',context_refs=[],result_rule={'kind':'native_check','name':'check'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
            tid=runtime.submit_plan(ctx,'task',1,[node],[])['refs']['one']
            loop=asyncio.new_event_loop(); thread=threading.Thread(target=loop.run_forever,daemon=True); thread.start()
            def async_run(coro): return asyncio.run_coroutine_threadsafe(coro,loop).result(10)
            async def start(): await runtime.start()
            async_run(start())
            def until(fn):
                for _ in range(300):
                    value=fn()
                    if value: return value
                    time.sleep(.01)
                self.fail('native condition timed out')
            try:
                current=until(lambda: store.get('tasks',tid).get('current_attempt'))
                until(lambda: store.get('attempts',current).get('phase') == 'RUNNING')
                with store.atomic(epoch):
                    task=store.get('tasks',tid); task['ui26_turn_ref']={'scope':list(scope),'operation_id':admitted['operation_id']}; store.put('tasks',tid,task)
                options,_=build(core_host=SimpleNamespace(store=core),profile_host=profiles,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}})
                control=options['services']['workshop_control']
                app=App(services=options['services']); app.set_auth_provider(lambda _:auth); hold_routes(app); redo_routes(app)
                snapshot=control.call('snapshot',{'repo_id':'local'},auth)
                body=dict(repo_id='local',task_id=tid,attempt_id=current,expected_revision=snapshot['revision'],request_key='stop')
                with self.assertRaises(WorkshopError) as held:
                    control.call('hold',dict(repo_id='local',task_id=tid,expected_revision=snapshot['revision'],request_key='hold',reason='test'),auth)
                self.assertEqual(held.exception.code,'HOLD_ADMISSION_HOOK_UNAVAILABLE')
                with self.assertRaises(Exception): control.call('stop',body,dict(auth,profile='other'))
                with self.assertRaises(WorkshopError): control.call('stop',dict(body,pid=123),auth)
                actual_send=control._on_native_loop
                def lost_ack(fn):
                    actual_send(fn)
                    raise WorkshopError(503,'NATIVE_OUTCOME_UNKNOWN','controlled lost acknowledgement')
                with patch.object(control,'_on_native_loop',side_effect=lost_ack):
                    with self.assertRaises(Exception):
                        app.handle(Request('POST','/api/features/workshop_hold_stop/stop',{}, {},json=body))
                stopped=app.handle(Request('POST','/api/features/workshop_hold_stop/stop',{}, {},json=body))[1]
                self.assertEqual(stopped['state'],'STOP_REQUESTED'); self.assertFalse(stopped['confirmed'])
                self.assertEqual(stopped,control.call('stop',body,auth))
                inspect=control.call('inspect',dict(body,request_key='inspect'),auth)
                self.assertIn(inspect['attempts'][0]['state'],('RUNNING','STOPPING','TERMINAL'))
                until(lambda: current in executor.stop_gates)
                self.assertIsNone(executor.processes[current].returncode)
                snap=control.call('snapshot',{'repo_id':'local'},auth)
                with self.assertRaises(WorkshopError): control.call('release',dict(body,expected_revision=snap['revision']),auth)
                def prepare_redo():
                    snap=control.call('snapshot',{'repo_id':'local'},auth)
                    request=dict(repo_id='local',task_id=tid,attempt_id=current,expected_version=snap['revision'],request_key='redo')
                    try: return request,control.call('workshop_redo.redo',request,auth)
                    except WorkshopError as exc:
                        if exc.code == 'STALE_STATE': return None
                        raise
                redo, first=until(prepare_redo)
                self.assertEqual(first['reason'],'native_quiet_unconfirmed')
                self.assertEqual(store.get('tasks',tid)['current_attempt'],current)
                loop.call_soon_threadsafe(executor.stop_gates[current].set)
                until(lambda: store.get('attempts',current)['quiet'])
                self.assertIsNotNone(executor.processes[current].returncode)
                self.assertEqual(executor.outputs[current][0].strip(),b'read-only')
                def release():
                    snap=control.call('snapshot',{'repo_id':'local'},auth)
                    try: return control.call('release',dict(body,expected_revision=snap['revision']),auth)
                    except WorkshopError as exc:
                        if exc.code == 'STALE_STATE': return None
                        raise
                released=until(release)
                self.assertTrue(released['claims_released'])
                with patch.object(control,'_on_native_loop',side_effect=lost_ack):
                    with self.assertRaises(WorkshopError): control.call('workshop_redo.redo',redo,auth)
                first=control.call('workshop_redo.redo',redo,auth)
                self.assertIn(first['status'],('pending','started'))
                def restarted():
                    answer=control.call('workshop_redo.redo',redo,auth)
                    return answer if answer['status']=='started' else None
                second=until(restarted)
                self.assertNotEqual(second['attempt_id'],current)
                self.assertEqual(second['attempt_id'],control.call('workshop_redo.redo',redo,auth)['attempt_id'])
                newer=second['attempt_id']
                until(lambda: store.get('attempts',newer)['phase']=='RUNNING')
                snap=control.call('snapshot',{'repo_id':'local'},auth)
                stop2=dict(repo_id='local',task_id=tid,attempt_id=newer,expected_revision=snap['revision'],request_key='stop2')
                control.call('stop',stop2,auth)
                until(lambda: newer in executor.stop_gates)
                snap=control.call('snapshot',{'repo_id':'local'},auth)
                resume=dict(repo_id='local',task_id=tid,expected_revision=snap['revision'],request_key='resume')
                self.assertEqual(control.call('resume',resume,auth)['state'],'RESUME_REQUESTED')
                self.assertEqual(control.call('resume',resume,auth)['state'],'RESUME_REQUESTED')
                self.assertEqual(store.get('tasks',tid)['current_attempt'],newer)
                loop.call_soon_threadsafe(executor.stop_gates[newer].set)
                until(lambda: store.get('attempts',newer)['quiet'])
                until(lambda: store.get('tasks',tid)['current_attempt'] != newer)
                self.assertEqual((repo/'data.txt').read_text(),'read-only')
                with self.assertRaises(Exception): control.call('workshop_redo.redo',dict(redo,task_spec={'goal':'forged'}),auth)
                c1.revoke(port,route['route_id'],route['revision'])
                with self.assertRaises(WorkshopError): control.call('workshop_redo.redo',redo,auth)
            finally:
                async def shutdown():
                    for gate in executor.stop_gates.values(): gate.set()
                    for proc in executor.processes.values():
                        if proc.returncode is None: proc.terminate()
                    await asyncio.gather(*(p.wait() for p in executor.processes.values()))
                    await asyncio.sleep(.1)
                    await runtime.close()
                async_run(shutdown()); loop.call_soon_threadsafe(loop.stop); thread.join(5); loop.close(); conn.close(); core.close()

    def test_core_c1_native_routes_and_revocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); repo = root/'repo'; repo.mkdir()
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            core = CoreStore(root/'core.db', root/'blobs')
            conn = sqlite3.connect(root/'native.db'); migrate(conn); conn.commit()
            store = Store(conn); epoch = store.acquire_writer('controlled')
            port = object(); scope = ('owner','default')
            auth = {'authenticated':True,'principal':'owner','profile':'default'}
            active = [True]
            host = ProfilesHost(SimpleNamespace(store=core), selectors={scope:'selector'},
                identity_for=lambda _: auth if active[0] else None,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                    clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
            c1 = host.services[scope]
            reserved = c1.reserve('mimi','create')
            attempt = c1.mark_native_attempt(port,reserved['route_id'],reserved['revision'])
            route = c1.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid = route['native_sid']; body=b'{}'; path='/api/sessions/'+sid+'/chat'
            issued = c1.issue_turn(port,'turn',sid,'POST',path,body)
            admitted = c1.admit_turn(port,issued,native_sid=sid,hermes_profile='default',method='POST',path=path,body=body)
            runtime = Runtime(store, Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}},verifiers={'check':lambda t,e:True})
            ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='test',writer_epoch=epoch)
            node=dict(node_key='one',goal='read-only controlled task',context_refs=[],result_rule={'kind':'native_check','name':'check'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
            submitted=runtime.submit_plan(ctx,'request',1,[node],[])
            self.assertEqual(submitted['outcome'],'ACCEPTED'); tid=submitted['refs']['one']
            async def pump():
                for _ in range(4): await runtime.pump()
            asyncio.run(pump())
            task=store.get('tasks',tid); a=store.get('attempts',task['current_attempt'])
            self.assertIsNotNone(a['native_ref'])
            # Controlled ingress fixture associates the accepted work with the actual C1 admission.
            with store.atomic(epoch):
                task['ui26_turn_ref']={'scope':list(scope),'operation_id':admitted['operation_id']}
                store.put('tasks',tid,task)
            base=dict(attempt_id=a['attempt_id'],native_ref=a['native_ref'],native_seq=1,evidence_ref='controlled-evidence')
            runtime.record_native_event(dict(base,event_id='start',kind='execution_started'))
            options,cleanup=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}})
            absent = root/'not-a-repo'; absent.mkdir()
            with self.assertRaisesRegex(ValueError,'configure_workspace_git_root'):
                build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=absent,repo_id='local',state_dir=root,execution_profiles={'inherit':{}})
            self.assertFalse((absent/'.git').exists())
            app=App(services={**options['services'],'org_formal':options['registry']})
            app.set_auth_provider(lambda request: auth if active[0] else None)
            for register in (redo_routes,hold_routes,formal_routes,actual_routes): register(app)
            def request(method,path,data=None,query=None): return app.handle(Request(method,path,query or {},{},json=data))[1]
            snap=request('GET','/api/features/workshop_redo/tasks')
            self.assertEqual(snap['tasks'][0]['spec']['task_id'],tid)
            self.assertEqual(snap['claims'][0]['owner_ref'],a['attempt_id'])
            body=dict(task_id=tid,attempt_id=a['attempt_id'],expected_version=snap['revision'],request_key='collect')
            pending=request('POST','/api/features/workshop_redo/collect',body)
            self.assertEqual(pending['status'],'pending')
            with self.assertRaises(Exception):
                request('POST','/api/features/workshop_redo/collect',dict(body,expected_version=body['expected_version']+1))
            self.assertEqual(request('GET','/api/features/org_actual/snapshot')['history']['current']['runs'][0]['run_id'],a['attempt_id'])
            runtime.record_native_event(dict(base,event_id='finish',kind='execution_finished',receipt_id='receipt',result_ref='mimi-00000000000000000000000000000000:result',basis=a['basis'],receipt={'results':[{'status':'completed','summary':'controlled result'}]}))
            result=request('POST','/api/features/workshop_redo/collect',body)
            self.assertEqual(result['operation_id'],pending['operation_id'])
            self.assertEqual(result['result']['verification'],'verified')
            self.assertEqual(result,request('POST','/api/features/workshop_redo/collect',body))
            self.assertEqual(len(request('GET','/api/features/workshop_hold_stop/events',query={'repo_id':['local']})['events']),2)
            control=options['services']['workshop_control']
            with self.assertRaises(WorkshopError):
                control.call('snapshot',{'repo_id':'local','pid':1},auth)
            with self.assertRaises(Exception):
                control.call('snapshot',{'repo_id':'local'},dict(auth,profile='other'))
            with self.assertRaises(WorkshopError):
                control.call('stop',{'repo_id':'local'},auth)
            self.assertEqual(len(request('GET','/api/features/org_formal/registry')['seats']),1)
            actual=request('GET','/api/features/org_actual/snapshot')
            self.assertEqual(actual['history']['counts'],[])
            self.assertEqual(actual['history']['current']['runs'],[])
            # Other native work advances the version without changing the receipt.
            with store.atomic(epoch):
                store.put('actions','unrelated',{'action_id':'unrelated'})
            self.assertEqual(result,request('POST','/api/features/workshop_redo/collect',body))
            conn.close(); conn=sqlite3.connect(root/'native.db'); runtime.store=Store(conn)
            restored,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}})
            app.services.update(restored['services'])
            self.assertEqual(result,request('POST','/api/features/workshop_redo/collect',body))
            snap=request('GET','/api/features/workshop_redo/tasks')
            native_result=runtime.store.get('results',result['result']['result_id'])
            native_result['verified']=False
            with runtime.store.atomic(epoch): runtime.store.put('results',native_result['result_id'],native_result)
            new_version=request('GET','/api/features/workshop_redo/tasks')['revision']
            unverified=request('POST','/api/features/workshop_redo/collect',dict(body,request_key='unverified',expected_version=new_version))
            self.assertEqual(unverified['result']['verification'],'unverified')
            with self.assertRaises(Exception): request('POST','/api/features/workshop_redo/collect',body)
            c1.revoke(port,route['route_id'],route['revision'])
            self.assertEqual(request('GET','/api/features/workshop_redo/tasks')['tasks'],[])
            active[0]=False
            with self.assertRaises(Exception): request('GET','/api/features/workshop_redo/tasks')
            cleanup(); conn.close(); core.close()
