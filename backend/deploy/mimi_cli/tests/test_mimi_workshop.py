"""Controlled executor; actual Core/C1, native Store/Runtime and UI routes."""
import asyncio
from contextlib import closing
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
from server.features.workshop_accept.feature import register as acceptance_routes
from server.features.workshop_deliver.feature import register as delivery_routes
from server.features.workshop_flags.feature import register as flags_routes
from deploy.mimi_cli.mimi_workshop import build
from server.shared.workshop_control import WorkshopError


def commit_fixture(repo):
    subprocess.run(['git','-C',str(repo),'add','--all'],check=True)
    subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                    'commit','-qm','fixture'],check=True)


class Executor:
    def __init__(self): self.starts=[]
    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.starts.append(attempt_id)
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
    def test_recheck_does_not_override_exact_summary(self):
        from mimi_orchestration.gateway import HostPolicy
        conn=sqlite3.connect(':memory:'); migrate(conn); conn.commit(); store=Store(conn); epoch=store.acquire_writer('test')
        runtime=Runtime(store,Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}},verifiers={'native_summary_equals':HostPolicy._summary_equals})
        ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='o',writer_epoch=epoch)
        node=dict(node_key='n',goal='read',context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':'marker'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
        tid=runtime.submit_plan(ctx,'submit',1,[node],[])['refs']['n']
        async def pump():
            for _ in range(4): await runtime.pump()
        asyncio.run(pump()); task=store.get('tasks',tid); a=store.get('attempts',task['current_attempt'])
        runtime.record_native_event(dict(event_id='e',attempt_id=a['attempt_id'],native_ref=a['native_ref'],native_seq=1,kind='execution_finished',evidence_ref='controlled',receipt_id='r',result_ref='ref',basis=a['basis'],receipt={'results':[{'status':'completed','summary':'different'}]}))
        runtime.record_native_event(dict(event_id='quiet',attempt_id=a['attempt_id'],native_ref=a['native_ref'],native_seq=2,kind='execution_quiet',evidence_ref='controlled'))
        result_id=store.get('tasks',tid)['result_id']
        outcome=runtime.recheck_current_result(ctx,'recheck',tid,1,result_id)
        self.assertFalse(outcome['refs']['verified']); self.assertFalse(store.get('results',result_id)['verified'])
        self.assertEqual(store.get('tasks',tid)['waiting_reason'],'WAIT_INPUT'); conn.close()

    def test_hold_fences_reserved_start_and_releases_same_attempt(self):
        conn=sqlite3.connect(':memory:'); migrate(conn); conn.commit(); store=Store(conn); epoch=store.acquire_writer('test')
        executor=Executor(); runtime=Runtime(store,executor,writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}},interval=.001)
        ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='o',writer_epoch=epoch)
        node=dict(node_key='n',goal='read',context_refs=[],result_rule={'kind':'native_check','name':'check'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
        tid=runtime.submit_plan(ctx,'submit',1,[node],[])['refs']['n']
        with store.atomic(epoch): runtime._advance()
        aid=store.get('tasks',tid)['current_attempt']
        runtime.set_hold(ctx,'hold',tid,1,0,True,'pause')
        asyncio.run(runtime.pump()); self.assertEqual(executor.starts,[])
        self.assertEqual(store.get('tasks',tid)['waiting_reason'],'WAIT_HOLD')
        self.assertEqual(runtime.set_hold(ctx,'stale',tid,1,0,False,'')['outcome'],'CONFLICT')
        runtime.set_hold(ctx,'release',tid,1,1,False,''); time.sleep(.01)
        asyncio.run(runtime.pump()); self.assertEqual(executor.starts,[aid])
        self.assertEqual(store.get('tasks',tid)['current_attempt'],aid)
        conn.close()

    def test_host_checks_reverify_only_declared_current_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); repo=root/'repo'; repo.mkdir(); (repo/'input.txt').write_text('ok')
            subprocess.run(['git','init','-q',str(repo)],check=True)
            commit_fixture(repo)
            core=CoreStore(root/'core.db',root/'blobs'); conn=sqlite3.connect(root/'native.db',check_same_thread=False)
            migrate(conn); conn.commit(); store=Store(conn); epoch=store.acquire_writer('test')
            scope=('owner','default'); port=object(); identity={'authenticated':True,'principal':'owner','profile':'default'}
            host=ProfilesHost(SimpleNamespace(store=core),selectors={scope:'x'},identity_for=lambda _:identity,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
            c1=host.services[scope]; r=c1.reserve('mimi','create'); a=c1.mark_native_attempt(port,r['route_id'],r['revision'])
            route=c1.complete_native(port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
            sid=route['native_sid']; path='/api/sessions/'+sid+'/chat'; env=c1.issue_turn(port,'turn',sid,'POST',path,b'{}')
            admitted=c1.admit_turn(port,env,native_sid=sid,hermes_profile='default',method='POST',path=path,body=b'{}')
            runtime=Runtime(store,Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}})
            ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='o',writer_epoch=epoch)
            node=dict(node_key='n',goal='check',context_refs=[],result_rule={'kind':'native_check','name':'workshop_host_checks'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
            tid=runtime.submit_plan(ctx,'submit',1,[node],[])['refs']['n']
            async def pump():
                for _ in range(4): await runtime.pump()
            asyncio.run(pump()); task=store.get('tasks',tid); attempt=store.get('attempts',task['current_attempt'])
            with store.atomic(epoch):
                task['ui26_turn_ref']={'scope':list(scope),'operation_id':admitted['operation_id']}; store.put('tasks',tid,task)
            runtime.record_native_event(dict(event_id='finish',attempt_id=attempt['attempt_id'],native_ref=attempt['native_ref'],native_seq=1,kind='execution_finished',evidence_ref='controlled',receipt_id='r',result_ref='result',basis=attempt['basis'],receipt={'results':[{'status':'completed','summary':'controlled'}]}))
            runtime.record_native_event(dict(event_id='quiet',attempt_id=attempt['attempt_id'],native_ref=attempt['native_ref'],native_seq=2,kind='execution_quiet',evidence_ref='controlled'))
            self.assertFalse(store.get('results',store.get('tasks',tid)['result_id'])['verified'])
            options,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance={'base_ref':'HEAD','inputs':['input.txt'],'checks':{'real-check':[sys.executable,'-c',"from pathlib import Path; assert Path('input.txt').read_text() == 'ok'"]}})
            control=options['services']['workshop_control']; loop=asyncio.new_event_loop(); thread=threading.Thread(target=loop.run_forever,daemon=True); thread.start(); runtime._loop=loop
            try:
                view=control.call('workshop_accept.current',{'repo_id':'local','task_id':tid},identity)
                payload=dict(repo_id='local',task_id=tid,attempt_id=attempt['attempt_id'],request_key='accept',expected_revision=view['expected_revision'],base_sha=view['base_sha'],candidate_sha=view['candidate_sha'],acceptance_refs=view['acceptance_refs'])
                result=control.call('workshop_accept.dispatch',payload,identity)
                self.assertTrue(result['accepted']); self.assertTrue(store.get('results',store.get('tasks',tid)['result_id'])['verified'])
                self.assertNotIn('workshop_host_checks',runtime.verifiers)
                self.assertTrue(control.call('workshop_accept.dispatch',payload,identity)['accepted'])
            finally:
                loop.call_soon_threadsafe(loop.stop); thread.join(5); loop.close(); conn.close(); core.close()

    def test_native_hold_survives_restart_before_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'native.db'; conn=sqlite3.connect(path); migrate(conn); conn.commit()
            store=Store(conn); epoch=store.acquire_writer('one')
            runtime=Runtime(store,Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}})
            ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='o',writer_epoch=epoch)
            node=dict(node_key='n',goal='read',context_refs=[],result_rule={'kind':'native_check','name':'check'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
            tid=runtime.submit_plan(ctx,'submit',1,[node],[])['refs']['n']
            self.assertEqual(runtime.set_hold(ctx,'hold',tid,1,0,True,'manual')['outcome'],'ACCEPTED')
            self.assertEqual(runtime.set_hold(ctx,'hold',tid,1,0,True,'manual')['outcome'],'REPLAYED')
            asyncio.run(runtime.pump()); self.assertIsNone(store.get('tasks',tid)['current_attempt'])
            self.assertEqual(store.get('tasks',tid)['waiting_reason'],'WAIT_HOLD')
            conn.close(); conn=sqlite3.connect(path); store=Store(conn); epoch=store.acquire_writer('two')
            runtime=Runtime(store,Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}})
            ctx['writer_epoch']=epoch; asyncio.run(runtime.pump())
            self.assertIsNone(store.get('tasks',tid)['current_attempt'])
            self.assertEqual(runtime.set_hold(ctx,'release',tid,1,1,False,'')['outcome'],'ACCEPTED')
            asyncio.run(runtime.pump()); self.assertIsNotNone(store.get('tasks',tid)['current_attempt'])
            conn.close()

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
                app=App(services={**options['services'],'mimi_profiles':profiles,'workshop_setup':{'configured':True,'repo_id':'local'}}); app.set_auth_provider(lambda _:auth); hold_routes(app); redo_routes(app)
                snapshot=control.call('snapshot',{'repo_id':'local'},auth)
                body=dict(repo_id='local',task_id=tid,attempt_id=current,expected_revision=snapshot['revision'],request_key='stop')
                hold=dict(repo_id='local',task_id=tid,expected_revision=snapshot['revision'],request_key='hold',reason='test')
                self.assertTrue(control.call('hold',hold,auth)['admission_held'])
                self.assertTrue(control.call('hold',hold,auth)['admission_held'])
                def hold_resume():
                    snapshot=control.call('snapshot',{'repo_id':'local'},auth)
                    self.assertTrue(snapshot['tasks'][0]['admission_held'])
                    body=dict(repo_id='local',task_id=tid,expected_revision=snapshot['revision'],request_key='release-hold')
                    try: return body,control.call('resume',body,auth)
                    except WorkshopError as exc:
                        if exc.code=='STALE_STATE': return None
                        raise
                resume_hold,hold_response=until(hold_resume)
                self.assertEqual(hold_response['state'],'WAIT_QUIET')
                body['expected_revision']=control.call('snapshot',{'repo_id':'local'},auth)['revision']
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
                status=app.handle(Request('GET','/api/features/workshop_hold_stop/request-status',{'operation':['stop'],'task_id':[tid],'request_key':['stop']},{}))[1]
                self.assertEqual(status['status'],'acknowledged')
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
                self.assertEqual(control.call('resume',resume_hold,auth)['state'],'ADMISSION_RELEASED')
                self.assertEqual(control.call('resume',resume_hold,auth)['state'],'ADMISSION_RELEASED')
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
                third=until(lambda: (x if (x:=store.get('tasks',tid)['current_attempt'])!=newer else None))
                until(lambda: store.get('attempts',third)['phase']=='RUNNING')
                third_row=store.get('attempts',third)
                runtime.record_native_event(dict(event_id='controlled-error',attempt_id=third,native_ref=third_row['native_ref'],native_seq=5,
                    kind='execution_error',evidence_ref='controlled-error-ref',retry_state='failed'))
                incidents=control.call('read_ui_incidents',{'repo_id':'local'},auth)['incidents']
                flag=next(i for i in incidents if i['incident_id']=='native-event:controlled-error')
                decision=control.call('record_ui_decision',dict(repo_id='local',incident_id=flag['incident_id'],expected_version=0,request_key='flag-redo',action='redo'),auth)
                ref=decision['decision']['decision_ref']
                self.assertIn(decision['effects'][ref]['status'],('pending','unknown'))
                corrected=control.call('correct_ui_decision',dict(repo_id='local',incident_id=flag['incident_id'],expected_version=1,
                    request_key='flag-correct',supersedes=ref,reason='correction'),auth)
                self.assertIn(ref,corrected['effects'])
                def stop_third():
                    snap=control.call('snapshot',{'repo_id':'local'},auth)
                    try: return control.call('stop',dict(repo_id='local',task_id=tid,attempt_id=third,expected_revision=snap['revision'],request_key='stop-third'),auth)
                    except WorkshopError as exc:
                        if exc.code=='STALE_STATE': return None
                        raise
                until(stop_third); until(lambda: third in executor.stop_gates)
                loop.call_soon_threadsafe(executor.stop_gates[third].set)
                until(lambda: store.get('attempts',third)['quiet'])
                with patch.object(control,'_on_native_loop',side_effect=lost_ack):
                    ambiguous=control.call('resume_ui_redo',dict(repo_id='local',decision_ref=ref),auth)
                self.assertEqual(ambiguous['status'],'unknown')
                def flag_finished():
                    r=control.call('resume_ui_redo',dict(repo_id='local',decision_ref=ref),auth)
                    return r if r['status']=='accepted' else None
                effect=until(flag_finished)
                self.assertTrue(effect['related_op_ref'])
                history=control.call('read_ui_decisions',dict(repo_id='local',incident_id=flag['incident_id']),auth)
                self.assertEqual(history['current']['action'],'correct')
                self.assertEqual(history['effects'][ref]['status'],'accepted')
                self.assertTrue(any(i['incident_id']==flag['incident_id'] for i in control.call('read_ui_incidents',{'repo_id':'local'},auth)['incidents']))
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
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
            (repo/'baseline.txt').write_text('base')
            commit_fixture(repo)
            base_commit=subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'],check=True,stdout=subprocess.PIPE,text=True).stdout.strip()
            bare=root/'target.git'; subprocess.run(['git','clone','-q','--bare',str(repo),str(bare)],check=True)
            (repo/'check.txt').write_text('expected'); commit_fixture(repo)
            subprocess.run(['git','-C',str(repo),'push','-q',str(bare),'HEAD:refs/heads/staging'],check=True)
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
            runtime = Runtime(store, Executor(),writer_epoch=epoch,resolve_binding=lambda _: {'resource_capacities':{'cpu':1}},verifiers={'native_summary_equals':lambda t,e:True})
            ctx=dict(principal_ref='p',scope_ref='s',origin_event_id='test',writer_epoch=epoch)
            node=dict(node_key='one',goal='read-only controlled task',context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':'marker'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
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
            check_config=dict(base_ref=base_commit,inputs=['check.txt'],checks={'read-check':[sys.executable,'-c',"from pathlib import Path; assert Path('check.txt').read_text() == 'expected'"]})
            options,cleanup=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}},acceptance=check_config)
            absent = root/'not-a-repo'; absent.mkdir()
            with self.assertRaisesRegex(ValueError,'configure_workspace_git_root'):
                build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=absent,repo_id='local',state_dir=root,execution_profiles={'inherit':{}})
            self.assertFalse((absent/'.git').exists())
            app=App(services={**options['services'],'org_formal':options['registry']})
            app.services['mimi_profiles']=host;app.services['workshop_setup']={'configured':True,'repo_id':'local'}
            app.set_auth_provider(lambda request: auth if active[0] else None)
            for register in (redo_routes,hold_routes,formal_routes,actual_routes,acceptance_routes,delivery_routes,flags_routes): register(app)
            def request(method,path,data=None,query=None): return app.handle(Request(method,path,query or {},{},json=data))[1]
            self.assertEqual(request('GET','/api/features/workshop_hold_stop/binding')['repo_id'],'local')
            app.services['workshop_setup']={'configured':False,'reason':'WORKSHOP_WORKSPACE_UNCONFIGURED'}
            unavailable=request('GET','/api/features/workshop_hold_stop/binding')
            self.assertFalse(unavailable['configured']);self.assertIsNone(unavailable['repo_id'])
            app.services['workshop_setup']={'configured':True,'repo_id':'local'}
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
            status=request('GET','/api/features/workshop_redo/request-status',query={'operation':['collect'],'task_id':[tid],'request_key':['collect']})
            self.assertEqual(status['status'],'collected');self.assertEqual(status['operation_id'],result['operation_id'])
            self.assertEqual(result,request('POST','/api/features/workshop_redo/collect',body))
            runtime.record_native_event(dict(base,event_id='quiet',kind='execution_quiet'))
            from mimi_orchestration.contracts import stable_id
            legacy_key='old-file-only'; legacy_request={'repo_id':'local','task_id':tid,'request_key':legacy_key}
            legacy_record={'state':'ACCEPTED','combined_sha':'sha256:controlled-old','checks':[{'status':'PASS'}],'evidence_refs':['old-ref']}
            import json
            with closing(sqlite3.connect(options['services']['workshop_control'].journal_path)) as db, db:
                db.execute('INSERT INTO acceptance VALUES (?,?,?,?)',(stable_id('native-accept',list(scope),'local',legacy_key),tid,json.dumps(legacy_request),json.dumps(legacy_record)))
            view=request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})
            self.assertFalse(view['accepted']); self.assertEqual(view['legacy_receipts'][0]['state'],'STALE')
            self.assertEqual(view['legacy_receipts'][0]['evidence_refs'],['old-ref'])
            accept=dict(task_id=tid,attempt_id=a['attempt_id'],request_key='accept',expected_revision=view['expected_revision'],
                        base_sha=view['base_sha'],candidate_sha=view['candidate_sha'],acceptance_refs=view['acceptance_refs'])
            accepted=request('POST','/api/features/workshop_accept/dispatch',accept)
            self.assertTrue(accepted['accepted']); self.assertEqual(accepted['checks'][0]['status'],'PASS')
            commit=subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'],check=True,stdout=subprocess.PIPE,text=True).stdout.strip()
            self.assertEqual(accepted['combined_sha'],commit)
            self.assertEqual(accepted['base_sha'],base_commit)
            self.assertTrue(accepted['file_manifest_sha'].startswith('sha256:'))
            preview=request('POST','/api/features/workshop_deliver/preview',{'task_id':tid})
            self.assertFalse(preview['configured']); self.assertEqual(preview['reason'],'TARGET_UNCONFIGURED')
            self.assertEqual(request('POST','/api/features/workshop_deliver/execute',{'task_id':tid})['error']['code'],'TARGET_UNCONFIGURED')
            deliver_options,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=check_config,delivery={'git_dir':str(bare),'target_ref':'refs/heads/main'})
            app.services.update(deliver_options['services'])
            described=request('GET','/api/features/workshop_deliver/binding',query={'task_id':[tid]})
            operation={k:described[k] for k in ('task_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version')}
            subprocess.run(['git','--git-dir',str(bare),'update-ref','refs/heads/main',commit],check=True)
            stale=request('POST','/api/features/workshop_deliver/execute',operation)
            self.assertEqual(stale['error']['code'],'TARGET_CHANGED')
            subprocess.run(['git','--git-dir',str(bare),'update-ref','refs/heads/main',described['expected_target_version']],check=True)
            delivery_port=deliver_options['services']['workshop_control'].delivery; real_git=delivery_port._git
            def lost_git_ack(*args,**kwargs):
                result=real_git(*args,**kwargs)
                if args[:2]==('update-ref','--stdin'): raise subprocess.TimeoutExpired('controlled-lost-ack',1)
                return result
            with patch.object(delivery_port,'_git',side_effect=lost_git_ack):
                delivered=request('POST','/api/features/workshop_deliver/execute',operation)
            self.assertTrue(delivered['delivered']); self.assertEqual(delivered['observed_version'],commit)
            reopened_delivery,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=check_config,delivery={'git_dir':str(bare),'target_ref':'refs/heads/main'})
            app.services.update(reopened_delivery['services'])
            self.assertTrue(request('POST','/api/features/workshop_deliver/reconcile',operation)['delivered'])
            self.assertEqual(request('GET','/api/features/workshop_deliver/artifacts',query={'task_id':[tid]})['items'][0]['output_ref'],result['result']['result_ref'])
            self.assertEqual(request('GET','/api/features/workshop_deliver/runs',query={'task_id':[tid]})['run_id'],described['run_id'])
            from engineering.parallel_control.ui26_workshop_deliver import DeliveryMaterials, GithubMonitor
            material_ref={'original_name':'controlled.txt','id':'controlled'}
            class MaterialsFixture:
                def call(self, operation, query, identity):
                    return {'status':'registered','material_ref':material_ref} if operation=='lookup' else {'material_ref':material_ref,'content':'controlled'}
            materials=DeliveryMaterials(MaterialsFixture(),lambda run,identity:[{'request_key':'controlled','output_ref':result['result']['result_ref']}])
            github=GithubMonitor(lambda path,method='GET':{'observed':path,'method':method})
            material_options,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=check_config,delivery={'git_dir':str(bare),'target_ref':'refs/heads/main'},delivery_materials=materials,delivery_github=github)
            app.services.update(material_options['services'])
            self.assertEqual(request('GET','/api/features/workshop_deliver/artifacts',query={'task_id':[tid]})['items'][0]['material_ref'],material_ref)
            self.assertEqual(request('POST','/api/features/workshop_deliver/preview',{'task_id':tid,'material_ref':material_ref})['content'],'controlled')
            self.assertEqual(request('GET','/api/features/workshop_deliver/artifact',query={'output_ref':[result['result']['result_ref']]})['item']['material_ref'],material_ref)
            self.assertEqual(request('GET','/api/features/workshop_deliver/github',query={'task_id':[tid]})['method'],'GET')
            app.services.update(options['services'])
            self.assertTrue(request('POST','/api/features/workshop_accept/dispatch',accept)['accepted'])
            reopened,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=check_config)
            app.services.update(reopened['services'])
            self.assertTrue(request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})['accepted'])
            (repo/'check.txt').write_text('changed')
            self.assertEqual(request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})['state'],'STALE')
            app.services.update(reopened_delivery['services'])
            self.assertTrue(request('POST','/api/features/workshop_deliver/reconcile',operation)['delivered'])
            app.services.update(options['services'])
            dirty_view=request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})
            with self.assertRaises(Exception):
                request('POST','/api/features/workshop_accept/dispatch',dict(accept,request_key='dirty',expected_revision=dirty_view['expected_revision'],base_sha=dirty_view['base_sha'],candidate_sha=dirty_view['candidate_sha'],acceptance_refs=dirty_view['acceptance_refs']))
            (repo/'check.txt').write_text('expected')
            (repo/'later.txt').write_text('later'); commit_fixture(repo)
            self.assertEqual(request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})['state'],'STALE')
            subprocess.run(['git','-C',str(repo),'checkout','-q','--detach',commit],check=True)
            fail_config=dict(base_ref=base_commit,inputs=['check.txt'],checks={'fails':[sys.executable,'-c','raise SystemExit(3)'],
                                                       'passes':[sys.executable,'-c','pass'], 'unrun':['/no-such-check-executable']})
            failed_options,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}},acceptance=fail_config)
            app.services.update(failed_options['services'])
            self.assertEqual(request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})['state'],'STALE')
            view=request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})
            failed=request('POST','/api/features/workshop_accept/dispatch',dict(accept,request_key='failure',expected_revision=view['expected_revision'],base_sha=view['base_sha'],candidate_sha=view['candidate_sha'],acceptance_refs=view['acceptance_refs']))
            self.assertFalse(failed['accepted']); self.assertEqual([c['status'] for c in failed['checks']],['FAIL','PASS','UNKNOWN'])
            change_config=dict(base_ref=base_commit,inputs=['check.txt'],checks={'source-change':[sys.executable,'-c',"from pathlib import Path; import sys; Path(sys.argv[1]).write_text('changed during check')",str(repo/'check.txt')]})
            changing,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=change_config)
            app.services.update(changing['services']); view=request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})
            changed=request('POST','/api/features/workshop_accept/dispatch',dict(accept,request_key='source-change',expected_revision=view['expected_revision'],base_sha=view['base_sha'],candidate_sha=view['candidate_sha'],acceptance_refs=view['acceptance_refs']))
            self.assertFalse(changed['accepted']); self.assertEqual(changed['state'],'FAILED')
            (repo/'check.txt').write_text('expected')
            app.services.update(options['services'])
            self.assertEqual(len(request('GET','/api/features/workshop_hold_stop/events',query={'repo_id':['local']})['events']),3)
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
            incident=request('GET','/api/features/workshop_flags/incidents')['incidents'][0]
            decision_body=dict(request_key='flag-one',incident_id=incident['incident_id'],expected_version=0,action='ok')
            decision=request('POST','/api/features/workshop_flags/decisions',decision_body)
            self.assertEqual(request('POST','/api/features/workshop_flags/decisions',decision_body)['decision'],decision['decision'])
            correction=request('POST','/api/features/workshop_flags/corrections',dict(request_key='flag-correct',incident_id=incident['incident_id'],expected_version=1,supersedes=decision['decision']['decision_ref'],reason='revise'))
            self.assertEqual(correction['history'][1]['supersedes'],decision['decision']['decision_ref'])
            flags_reopened,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}})
            app.services.update(flags_reopened['services'])
            self.assertEqual(len(request('GET','/api/features/workshop_flags/decisions',query={'incident_id':[incident['incident_id']]})['history']),2)
            restored_checks,_=build(core_host=SimpleNamespace(store=core),profile_host=host,native=runtime,scope=scope,workspace=repo,repo_id='local',state_dir=root,execution_profiles={'inherit':{}},acceptance=check_config)
            app.services.update(restored_checks['services'])
            view=request('GET','/api/features/workshop_accept/current',query={'task_id':[tid]})
            with self.assertRaises(Exception):
                request('POST','/api/features/workshop_accept/dispatch',dict(accept,request_key='unverified-rule',expected_revision=view['expected_revision'],base_sha=view['base_sha'],candidate_sha=view['candidate_sha'],acceptance_refs=view['acceptance_refs']))
            self.assertFalse(runtime.store.get('results',native_result['result_id'])['verified'])
            with self.assertRaises(Exception): request('POST','/api/features/workshop_redo/collect',body)
            runtime.record_native_event(dict(
                event_id='sup-defensive-1',
                attempt_id=a['attempt_id'],
                native_ref=a['native_ref'],
                native_seq=9,
                kind='suspected_defensive_construction',
                claim='Swallowed exceptions in diff',
                evidence_ref='diff:fix-r7',
            ))
            runtime.record_native_event(dict(
                event_id='sup-fake-1',
                attempt_id=a['attempt_id'],
                native_ref=a['native_ref'],
                native_seq=10,
                kind='supervisor_flag',
                flag_kind='suspected_fake_acceptance',
                claim='Stale junit log cited',
                evidence_ref='report.md',
            ))
            flags_payload = request('GET','/api/features/workshop_flags/incidents')
            flag_kinds = {i['incident_id']: i['kind'] for i in flags_payload['incidents']}
            self.assertEqual(flag_kinds.get('native-event:sup-defensive-1'), 'suspected_defensive_construction')
            self.assertEqual(flag_kinds.get('native-event:sup-fake-1'), 'suspected_fake_acceptance')
            self.assertGreaterEqual(len(flags_payload.get('decision_log', [])), 2)
            self.assertIn('decision_log', app.services['workshop_control'].call('snapshot', {'repo_id': 'local'}, auth))
            c1.revoke(port,route['route_id'],route['revision'])
            self.assertEqual(request('GET','/api/features/workshop_redo/tasks')['tasks'],[])
            with self.assertRaises(WorkshopError):
                reopened_delivery['services']['workshop_control'].call('delivery.reconcile',dict(operation,repo_id='local'),auth)
            active[0]=False
            with self.assertRaises(Exception): request('GET','/api/features/workshop_redo/tasks')
            with self.assertRaises(Exception): request('GET','/api/features/workshop_hold_stop/binding')
            cleanup(); conn.close(); core.close()
