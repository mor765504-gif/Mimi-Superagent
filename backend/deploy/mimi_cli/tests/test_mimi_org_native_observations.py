"""Controlled native events through real Runtime, Executor, C1, Core and App; no provider."""
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.native_executor import NativeExecutor, migration_sql
from mimi_orchestration.executor_router import ExecutorRouter
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.native_bridge import HermesNativeBridge
from server.app import App, Request
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError
from server.features.org_actual.feature import register
from deploy.mimi_cli.mimi_org_native_observations import install


class NativeObservationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Runtime validates signed turns through the host's short-name module.
        # Supply the actual packaged host source, as the native launcher does.
        hermes = Path(__file__).resolve().parents[2] / 'hermes'
        sys.path.insert(0, str(hermes))
        self.addCleanup(lambda: sys.path.remove(str(hermes)))
        import ui26_native_turn
        self.assertEqual(Path(ui26_native_turn.__file__).resolve(), hermes / 'ui26_native_turn.py')

    async def test_real_event_to_u16_and_revocation(self):
        await self._event_to_u16_and_revocation(routed=False)

    async def test_router_native_events_readback_and_cleanup(self):
        await self._event_to_u16_and_revocation(routed=True)

    async def _event_to_u16_and_revocation(self, *, routed):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); core=CoreStore(root/'core.db',root/'blobs'); self.addCleanup(core.close)
            host=SimpleNamespace(store=core); scope=('owner','default'); auth={'authenticated':True,'principal':'owner','profile':'default'}
            peer=object(); profiles=ProfilesHost(host,selectors={scope:'sel'},identity_for=lambda _:auth,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=peer,
                    clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
            c1=profiles.services[scope]; reserve=c1.reserve('mimi','create'); created=c1.mark_native_attempt(peer,reserve['route_id'],reserve['revision'])
            route=c1.complete_native(peer,NativeReadback(created['route_id'],created['attempt_id'],created['native_sid'],'default','created'),created['revision'])
            sid=route['native_sid']; path='/api/sessions/'+sid+'/chat'
            turn=c1.issue_turn(peer,'turn',sid,'POST',path,b'{}'); admission=c1.admit_turn(peer,turn,sid,'default','POST',path,b'{}')
            conn=sqlite3.connect(root/'native.db',check_same_thread=False); self.addCleanup(conn.close)
            migrate(conn)
            for sql in migration_sql(): conn.execute(sql)
            conn.commit(); store=Store(conn); epoch=store.acquire_writer('test')
            class Client:
                def call(self, requested, operation, **args):
                    assert requested == list(scope) and operation == 'validate'
                    return c1.validate_operation(peer,args['operation_id'])
            class Policy:
                runner=SimpleNamespace(_ui26_native_client=Client())
                def resolve(self, task):
                    return {'resource_capacities':{'cpu':10},
                            'backend_kind':'process' if task['execution_profile_ref']=='process-profile' else 'hermes'}
            policy=Policy(); bridge=HermesNativeBridge(asyncio.get_running_loop(),lambda _: {})
            bridge.preflight=lambda _:None
            bridge.start=lambda *args:None  # Controlled launch; event/Runtime/Executor are real.
            runtime=Runtime(store,None,writer_epoch=epoch,resolve_binding=policy.resolve)
            self.addAsyncCleanup(runtime.close)
            executor=NativeExecutor(conn,bridge,runtime.record_native_event)
            process_bridge=ProcessBridge(asyncio.get_running_loop(),{},lambda *_:True)
            process_bridge.preflight=lambda _:None
            process_bridge.start=lambda *args:None  # Controlled process launch, real journal/router.
            process=NativeExecutor(conn,process_bridge,runtime.record_native_event)
            process_event=process.event
            runtime.adapter=ExecutorRouter(store,executor,process) if routed else executor
            seats={'seats':[{'id':'mimi','name':'Mimi','parent':None,'layer':'apex','status':'active'},
                            {'id':'worker','name':'Worker','parent':None,'layer':'core','status':'active'}]}
            registry=root/'registry.json'; registry.write_text(json.dumps(seats)); obs=root/'placeholder'; obs.write_text('')
            config=dict(registry_path=registry,registry_source_id='test-registry',observations_path=obs,
                observation_source_id='controlled-native',write_enabled=True,source_kind='fixture',profile_seats={'worker-profile':'worker'})
            app=App(services={'org_formal':{'sentinel':True}},fixture=True); app.set_auth_provider(lambda _:auth); register(app)
            cleanup=install(app=app,native=runtime,profile_host=profiles,core_host=host,scope=scope,config=config)
            self.addCleanup(cleanup)
            with self.assertRaisesRegex(ValueError,'attached_unhooked_native_executor_required'):
                install(app=app,native=runtime,profile_host=profiles,core_host=host,scope=scope,config=config)
            def request(method,body=None):
                suffix='snapshot' if method=='GET' else 'decisions'
                return app.handle(Request(method,'/api/features/org_actual/'+suffix,{}, {},json=body))[1]
            ctx=dict(principal_ref='owner',scope_ref='s',origin_event_id='controlled',writer_epoch=epoch,
                     ui26_turn_ref={'scope':list(scope),'operation_id':admission['operation_id']})
            nodes=[dict(node_key='n'+str(i),goal='controlled',context_refs=[],result_rule={'kind':'native_check','name':'check'},
                        execution_profile_ref='worker-profile',environment_ref='work',resource_claims={'cpu':1}) for i in range(6)]
            if routed:
                nodes.append(dict(nodes[0],node_key='process',execution_profile_ref='process-profile'))
            refs=runtime.submit_plan(ctx,'plan',1,nodes,[])['refs']
            for _ in range(3): await runtime.pump()
            attempts=[store.get('attempts',store.get('tasks',tid)['current_attempt']) for tid in refs.values()]
            self.assertTrue(all(a and a['native_ref'] for a in attempts), store.all('actions'))
            if routed:
                process_attempt=attempts.pop()
                process_fact=process.event(process_attempt['attempt_id'],'execution_started',{})
                self.assertNotIn('org_capture',process_fact)
                self.assertEqual(process.event,process_event)
                self.assertEqual(process_fact['native_ref']['backend_kind'],'process')
            # Existing uninstrumented fact stays uninstrumented on replay.
            original=executor.event; cleanup(); legacy=executor.event(attempts[0]['attempt_id'],'execution_started',{})
            cleanup=install(app=app,native=runtime,profile_host=profiles,core_host=host,scope=scope,config=config); self.addCleanup(cleanup)
            self.assertEqual(executor.event(attempts[0]['attempt_id'],'execution_started',{}),legacy)
            for attempt in attempts[1:]:
                event=executor.event(attempt['attempt_id'],'execution_started',{})
                self.assertEqual(event['org_capture'],'native-event-hook-v1')
                self.assertEqual(executor.event(attempt['attempt_id'],'execution_started',{}),event)
            snap=request('GET'); self.assertEqual(snap['history']['counts'][0]['count'],5)
            self.assertEqual(snap['history']['counts'][0]['seat_id'],'worker')
            if routed:
                self.assertNotIn(process_attempt['attempt_id'],
                    [row['run_id'] for row in app.services['org_actual'].source.rows])
            self.assertEqual(snap['history']['coverage']['status'],'unknown')
            self.assertTrue(any(d['reason']=='missing_identity_or_time' for d in snap['history']['diagnostics']))
            proof=snap['history']['counts'][0]['evidence'][0]['evidence_ref']
            self.assertIn(':execution_started',proof)
            self.assertEqual(snap['history']['counts'][0]['evidence'][0]['native_proof']['operation_id'], admission['operation_id'])
            self.assertEqual(len(snap['proposals']),1)
            proposal=snap['proposals'][0]
            body=dict(proposal_id=proposal['proposal_id'],choice='accept',expected_version=proposal['revision'],
                      expected_registry_version=snap['registry_version'],request_key='accept')
            accepted=request('POST',body)
            self.assertEqual(json.loads(registry.read_text())['seats'][1]['called_via'],['mimi'])
            self.assertEqual(request('GET')['decisions'][0]['state'],'committed')
            # No native event changed between snapshots; temporary projection
            # file creation is not evidence of a native source update.
            ids_before = [event['event_id'] for event in store.all('events')]
            first = request('GET')
            second = request('GET')
            self.assertEqual(ids_before, [event['event_id'] for event in store.all('events')])
            for value in (first, second):
                self.assertIsNone(value['history']['source']['file_updated_at'])
                self.assertIsNone(value['history']['current']['file_updated_at'])
                self.assertEqual(value['history']['coverage']['status'], 'unknown')
            self.assertEqual(first['history']['counts'], second['history']['counts'])
            self.assertEqual(first['history']['calls'], second['history']['calls'])
            self.assertEqual(first['decisions'], second['decisions'])
            self.assertEqual(first['decisions'], accepted['decisions'])
            self.assertEqual(first['registry_version'], accepted['registry_version'])
            with self.assertRaises(ApiError) as cm: request('POST',dict(body,request_key='stale'))
            self.assertEqual(cm.exception.code,'VERSION_CONFLICT')
            cleanup()
            executor=NativeExecutor(conn,bridge,runtime.record_native_event)
            original_event=executor.event
            runtime.adapter=ExecutorRouter(store,executor,process) if routed else executor
            cleanup=install(app=app,native=runtime,profile_host=profiles,core_host=host,scope=scope,config=config); self.addCleanup(cleanup)
            await executor.replay_events()
            self.assertEqual(request('GET')['history']['counts'][0]['count'],5)
            self.assertEqual(app.services['org_formal'],{'sentinel':True})
            if routed:
                runtime.adapter.native=None
                with self.assertRaises(ApiError) as cm: request('GET')
                self.assertEqual(cm.exception.code,'ORG_NATIVE_SOURCE_CHANGED')
                runtime.adapter.native=executor
            saved_hook=executor.event
            executor.event=original_event
            with self.assertRaises(ApiError) as cm: request('GET')
            self.assertEqual(cm.exception.code,'ORG_NATIVE_SOURCE_CHANGED')
            executor.event=saved_hook
            saved_adapter=runtime.adapter; runtime.adapter=None
            with self.assertRaises(ApiError) as cm: request('GET')
            self.assertEqual(cm.exception.code,'ORG_NATIVE_SOURCE_CHANGED')
            runtime.adapter=saved_adapter
            c1.revoke(peer,route['route_id'],route['revision'])
            with self.assertRaises(ApiError) as cm: request('GET')
            self.assertEqual(cm.exception.code,'ORG_SOURCE_AUTH_CHANGED')
            cleanup(); cleanup(); self.assertNotIn('org_actual',app.services)
            self.assertEqual(executor.event,original_event)
            self.assertEqual(process.event,process_event)
            self.assertFalse(hasattr(executor,'_org_native_hook_owner'))

if __name__=='__main__': unittest.main()
