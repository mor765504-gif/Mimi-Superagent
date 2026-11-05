"""Controlled executor; actual Core/C1, native Store/Runtime and UI routes."""
import asyncio
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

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


class BridgeTest(unittest.TestCase):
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
