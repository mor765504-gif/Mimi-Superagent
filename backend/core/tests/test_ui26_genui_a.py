"""A component regression checks. Native history/provider are declared fixtures."""
import concurrent.futures
import io
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

from core.tests.test_ui26_gu_renderer import BlocksTest, mod, ROOT
sys.path.insert(0, str(ROOT / 'frontend'))
from server.shared.ui26_host import NativeMessageSource
from server.features.target_role.feature import SessionProxy, TrustedObservation
from deploy.mimi_cli.mimi_product_runtime import genui_flags


class GenUIAuthorityTests(BlocksTest):
    def complete(self):
        self.event('assistant.completed', {'content': self.content}, 11)
        self.event('run.completed', {}, 40)
        self.bind()

    def test_proxy_separator_never_runs_node(self):
        import json
        events = [('assistant.delta', {'delta':'hello'}),
                  ('assistant.completed', {'content': self.content}), ('run.completed', {})]
        frames = []
        for seq, (name, data) in enumerate(events):
            data.update(session_id='s1', run_id='r1', message_id='m1', seq=seq*3)
            frames.append(('event: '+name+'\ndata: '+json.dumps(data)+'\n\n').encode())
        released = []
        proxy = SessionProxy(io.BytesIO(b''.join(frames)), None, 's1', None, None,
                             lambda: released.append(True), TrustedObservation(
                                 lambda event, identity: self.service.observe(event, identity), self.identity, 's1'))
        with patch.object(self.service.renderer, 'call', side_effect=AssertionError('Node in SSE')) as node:
            self.assertEqual(b''.join(proxy), b''.join(frames))
            self.assertEqual(node.call_count, 0)
        self.assertEqual(released, [True])

    def test_get_deduplicates_and_preserves_control(self):
        self.complete()
        with patch.object(self.service.renderer, 'call', wraps=self.service.renderer.call) as node:
            first = self.service.get('s1', 'native-42', self.identity)
            for _ in range(3):
                self.assertEqual(first, self.service.get('s1', 'native-42', self.identity))
            self.assertEqual(node.call_count, 1)
        self.assertEqual(first['projection']['status'], 'ready')
        payload = dict(session_id='s1', message_id='native-42', block_id='ui_0', name='h', value=4, expected_version=0)
        saved = self.service.control(payload, self.identity)
        self.assertEqual(saved, self.service.get('s1', 'native-42', self.identity))

    def test_terminal_before_final_and_late_failure(self):
        self.event('run.completed', {}, 1)
        self.bind()
        self.assertIsNone(self.service.get('s1', 'native-42', self.identity))
        self.event('assistant.completed', {'content':self.content}, 20)
        self.assertTrue(self.service.get('s1','native-42',self.identity)['blocks'][0]['actions_enabled'])
        self.event('run.failed', {}, 0)
        self.event('run.completed', {}, 30)
        record = self.service.get('s1','native-42',self.identity)
        self.assertEqual(record['failure'],'failed')
        self.assertFalse(record['blocks'][0]['actions_enabled'])
        with patch.object(self.service.renderer,'call',side_effect=AssertionError('duplicate failed projection')):
            self.assertEqual(record,self.service.get('s1','native-42',self.identity))

    def test_compile_outside_lock_concurrent_gets(self):
        self.complete()
        entered, release = threading.Event(), threading.Event()
        original = self.service.renderer.call
        calls = []
        def slow(payload):
            calls.append(payload)
            entered.set()
            self.assertTrue(release.wait(4))
            return original(payload)
        self.service.renderer.call = slow
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            first = pool.submit(self.service.get,'s1','native-42',self.identity)
            self.assertTrue(entered.wait(3))
            second = pool.submit(self.service.get,'s1','native-42',self.identity)
            self.event('assistant.delta', {'delta':'independent', 'run_id':'r2','message_id':'m2'}, 50)
            release.set()
            self.assertEqual(first.result(),second.result())
        self.assertEqual(len(calls),1)

    def test_content_change_fences_slow_projection(self):
        self.complete()
        original = self.service.renderer.call
        def change(payload):
            self.event('assistant.completed',{'content':self.content+' changed'},70)
            return original(payload)
        self.service.renderer.call = change
        with self.assertRaises(mod.BlockError) as caught:
            self.service.get('s1','native-42',self.identity)
        self.assertEqual(caught.exception.code,'VERSION_CONFLICT')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0],0)

    def test_timeout_is_projection_unavailable_and_retryable(self):
        self.complete()
        original = self.service.renderer.call
        self.service.renderer.call = lambda _: (_ for _ in ()).throw(mod.BlockError('RENDERER_UNAVAILABLE','timeout',503))
        record = self.service.get('s1','native-42',self.identity)
        self.assertEqual(record['terminal'],'completed')
        self.assertEqual(record['projection']['status'],'unavailable')
        self.assertEqual(record['blocks'],[])
        self.service.renderer.call = original
        self.assertEqual(self.service.get('s1','native-42',self.identity)['projection']['status'],'ready')

    def test_reopen_trusted_source_and_no_evidence(self):
        self.complete()
        facts = dict(self.service._pending[next(iter(self.service._pending))])
        restored = mod.CoreBlockRepository(self.store,self.service.renderer,self.authorizer,
                                          message_source=lambda identity,sid,mid: facts if mid else [facts])
        self.assertEqual(restored.get('s1','native-42',self.identity)['projection']['status'],'ready')
        self.assertEqual(len(restored.history('s1',self.identity)),1)
        self.service.release(self.identity,'s1')
        self.assertEqual(len(self.service._pending),0)

    def test_capacity_ttl_release_and_scope(self):
        self.service.pending_limit=2
        for index in range(5):
            self.event('assistant.delta', {'delta':'discarded', 'run_id':str(index),'message_id':str(index)},index)
        self.assertLessEqual(len(self.service._pending),2)
        self.assertTrue(all(value['content']=='' for value in self.service._pending.values()))
        self.service.pending_ttl=-1
        self.service.get('s1','none',self.identity)
        self.assertEqual(self.service._pending,{})

    def test_host_saved_identity_source(self):
        from types import SimpleNamespace
        link=dict(origin_session_id='s1',session_id='s1',message_id='native-42',stream_message_id='m1',
                  run_id='r1',run_status='completed',native_identity='verified',role='assistant')
        row=dict(id='native-42',role='assistant',content=self.content,native_message_identity=link)
        service=SimpleNamespace(history=lambda req,sid:dict(session_id=sid,data=[row]),
                                run=lambda req,sid,rid:dict(id=rid,session_id=sid,status='completed'))
        source=NativeMessageSource(service)
        self.assertEqual(source(self.identity,'s1','native-42')['content'],self.content)
        link['message_id']='wrong'
        self.assertIsNone(source(self.identity,'s1','native-42'))

    def test_flags_strict_defaults(self):
        self.assertEqual(genui_flags({}),dict(incremental_rendering=False,local_streaming_interaction=False,motion=False))
        self.assertTrue(all(genui_flags({'genui_flags':dict(incremental_rendering=True,local_streaming_interaction=True,motion=True)}).values()))
        self.assertFalse(genui_flags({'genui_flags':{'motion':'true'}})['motion'])

    def test_revoke_during_compile_rejected(self):
        self.complete()
        original = self.service.renderer.call
        def revoke(payload):
            result = original(payload)
            self.native.rows=[]
            return result
        self.service.renderer.call=revoke
        with self.assertRaises(mod.BlockError) as caught:
            self.service.get('s1','native-42',self.identity)
        self.assertEqual(caught.exception.code,'NATIVE_MESSAGE_FORBIDDEN')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0],0)

    def test_save_failure_rolls_back_and_preserves_native_success(self):
        self.complete()
        original=self.service._write
        def broken(scope, record):
            original(scope,record)
            raise OSError('save failed fixture')
        self.service._write=broken
        with self.assertRaises(mod.BlockError) as caught:
            self.service.get('s1','native-42',self.identity)
        self.assertEqual(caught.exception.code,'PROJECTION_UNAVAILABLE')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0],0)
        self.assertEqual(next(iter(self.service._pending.values()))['terminal'],'completed')
        self.service._write=original
        self.assertEqual(self.service.get('s1','native-42',self.identity)['projection']['status'],'ready')

    def test_context_flags(self):
        from server.app import App,Request
        flags=genui_flags({'genui_flags':dict(incremental_rendering=True,local_streaming_interaction=True,motion=True)})
        app=App(root=ROOT/'frontend',services={'genui_flags':flags})
        status, result=app.handle(Request('GET','/api/context',{}, {},auth=self.identity))
        self.assertEqual(status,200)
        self.assertEqual(result['genui_flags'],flags)

    def test_absolute_checklist_actual_validator(self):
        self.content='```mimi-ui\n<Checklist name="tasks"><Item>A</Item><Item>B</Item></Checklist>\n```'
        self.complete()
        self.assertTrue(self.service.renderer.call({'operation':'catalog'})['capabilities']['absoluteChecklist'])
        self.service.get('s1','native-42',self.identity)
        payload=dict(session_id='s1',message_id='native-42',block_id='ui_0',name='tasks',value={'index':0,'checked':True},expected_version=0)
        record=self.service.control(payload,self.identity)
        self.assertTrue(record['blocks'][0]['state']['__cl']['tasks'][0])
        record=self.service.control({**payload,'expected_version':1},self.identity)
        self.assertTrue(record['blocks'][0]['state']['__cl']['tasks'][0])
        record=self.service.control({**payload,'expected_version':2,'value':0},self.identity)
        self.assertFalse(record['blocks'][0]['state']['__cl']['tasks'][0])
        self.assertEqual(record['blocks'][0]['state_revision'],3)

    def test_new_state_fences_recompile(self):
        self.complete()
        self.service.get('s1','native-42',self.identity)
        other=mod.CoreBlockRepository(self.store,mod.NativeRenderer(self.service.renderer.script),self.authorizer)
        project=self.service._projection
        self.service._projection=lambda facts:{**project(facts),'validator_version':'changed-validator-fixture'}
        original=self.service.renderer.call
        def edit_during_compile(payload):
            other.control(dict(session_id='s1',message_id='native-42',block_id='ui_0',name='h',value=5,expected_version=0),self.identity)
            return original(payload)
        self.service.renderer.call=edit_during_compile
        with self.assertRaises(mod.BlockError) as caught:self.service.get('s1','native-42',self.identity)
        self.assertEqual(caught.exception.code,'VERSION_CONFLICT')
        saved=other.get('s1','native-42',self.identity)
        self.assertEqual(saved['blocks'][0]['state_revision'],1)
        self.assertEqual(saved['blocks'][0]['state']['h'],5)

    def test_late_failure_direct_action_admission_is_inert(self):
        from deploy.hermes.ui26_actions import CoreActionService,ActionError
        self.complete()
        record=self.service.get('s1','native-42',self.identity)
        action=next(key for key,value in record['blocks'][0]['actions'].items() if value.get('turn') is not None)
        sender=type('Sender',(),{'send':lambda *args: (_ for _ in ()).throw(AssertionError('external send'))})()
        actions=CoreActionService(self.store,self.service,sender)
        self.event('run.failed',{},0)
        with self.assertRaises(ActionError):
            actions.submit(dict(kind='turn',session_id='s1',message_id='native-42',block_id='ui_0',
                                state_revision=0,action_key=action,request_key='late-failure'),self.identity)

    def test_http_capabilities_default_and_paired_support(self):
        from server.app import App,Request
        from server.features.gu_renderer.feature import register
        app=App(root=ROOT/'frontend',services={'gu_renderer':self.service})
        register(app)
        app.set_auth_provider(lambda request:self.identity)
        req=Request('GET','/api/features/gu_renderer/blocks',{'session_id':['s1'],'message_id':['native-42']},{},auth=self.identity)
        self.assertFalse(app.handle(req)[1]['capabilities']['absoluteChecklist'])
        app.services['genui_control_capabilities']=self.service.renderer.call({'operation':'catalog'})['capabilities']
        self.assertTrue(app.handle(req)[1]['capabilities']['absoluteChecklist'])

    def test_proxy_identity_error_closes_and_releases(self):
        import json
        from server.shared.transport import ApiError
        payload=dict(session_id='s1',run_id='r1',message_id='wire',native_message_identity={
            'native_identity':'verified','role':'assistant','origin_session_id':'other',
            'session_id':'s1','run_id':'r1','stream_message_id':'wire','message_id':'native-42'})
        upstream=io.BytesIO(('event: assistant.completed\ndata: '+json.dumps(payload)+'\n\n').encode())
        released=[]
        proxy=SessionProxy(upstream,None,'s1',None,None,lambda:released.append(True),
                           TrustedObservation(lambda event,identity:self.service.observe(event,identity),self.identity,'s1'))
        chunks=[]
        with self.assertRaises(ApiError):
            for chunk in proxy:chunks.append(chunk)
        self.assertTrue(upstream.closed)
        self.assertEqual(released,[True])
        self.assertFalse(b''.join(chunks).endswith(b'\n\n'))

    def test_shutdown_wakes_waiter_and_rejects_late_publish(self):
        self.complete()
        entered, release=threading.Event(),threading.Event()
        original=self.service.renderer.call
        def slow(payload):
            entered.set();self.assertTrue(release.wait(4));return original(payload)
        self.service.renderer.call=slow
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            owner=pool.submit(self.service.get,'s1','native-42',self.identity)
            self.assertTrue(entered.wait(2))
            waiting=threading.Event()
            joined=next(iter(self.service._computing.values()))
            original_wait=joined.wait
            def joined_wait(timeout):
                waiting.set();return original_wait(timeout)
            joined.wait=joined_wait
            waiter=pool.submit(self.service.get,'s1','native-42',self.identity)
            self.assertTrue(waiting.wait(2))
            self.service.close()
            with self.assertRaises(mod.BlockError):waiter.result(timeout=1)
            self.assertEqual(self.service._pending,{})
            self.assertEqual(self.service._computing,{})
            release.set()
            with self.assertRaises(mod.BlockError):owner.result(timeout=2)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0],0)
        self.store.conn.execute('SELECT 1')
        self.service.close()

    def test_retirement_during_native_source_cannot_repopulate(self):
        self.complete()
        facts=dict(next(iter(self.service._pending.values())))
        self.service.release(self.identity,'s1')
        def source(identity,sid,mid):
            self.service.retain_identity('owner','private',None)
            self.service.retain_identity('owner','private',self.identity)
            return facts
        self.service.message_source=source
        with self.assertRaises(mod.BlockError):self.service.get('s1','native-42',self.identity)
        self.assertEqual(self.service._pending,{})

    def test_retirement_preserves_other_identity_and_native_rows(self):
        self.complete()
        self.service.retain_identity('owner','private',self.identity)
        other={**self.identity,'principal':'other'}
        self.service.observe({'name':'assistant.delta','payload':dict(session_id='s1',run_id='r2',message_id='w2',delta='x')},other)
        self.service.retain_identity('owner','private',None)
        self.assertEqual(len(self.service._pending),1)
        self.assertEqual(next(iter(self.service._pending.values()))['run_id'],'r2')
        with self.assertRaises(mod.BlockError):self.service.get('s1','native-42',self.identity)
        self.assertEqual(self.native.rows[0]['id'],'native-42')
        self.service.retain_identity('owner','private',self.identity)
        self.assertIsNone(self.service.get('s1','native-42',self.identity))

    def test_product_close_releases_before_ingress_drain(self):
        from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
        runtime=ProductRuntime(Path(self.tmp.name),ROOT/'frontend',Path(self.tmp.name)/'config')
        self.complete()
        runtime.genui_repository=self.service
        def drain():
            self.assertEqual(self.service._pending,{})
            self.assertEqual(self.service._computing,{})
        runtime.ingress_drain=drain
        runtime.close()
        self.assertIsNone(runtime.genui_repository)
        self.assertEqual(self.native.rows[0]['id'],'native-42')

    def test_actual_host_identity_resolver_retires_projection_scope(self):
        import os,socket,tempfile
        from assisthub_core.server import CoreServer
        from server.live_factory import build
        with tempfile.TemporaryDirectory(prefix='ga-',dir='/tmp') as directory:
            state=Path(directory).resolve();state.chmod(0o700)
            for name in ('password','key','bearer'):
                path=state/name;path.write_text('x'*40);path.chmod(0o600)
            lineage=socket.socket(socket.AF_UNIX)
            lineage.bind(str(state/'lineage'));os.chmod(state/'lineage',0o600);lineage.listen()
            try:
                cfg=dict(principal='owner',core_profile='default',browser_token_file=str(state/'password'),
                    issuer_id='local',issuer_key_file=str(state/'key'),config_revision='1',bindings={'mimi':'default'},
                    profiles={name:dict(origin='http://127.0.0.1:1',bearer_file=str(state/'bearer')) for name in ('default','ai-daily')},
                    core_turn_socket=str(state/'turn'),native_lineage_socket=str(state/'lineage'),native_uid=os.getuid())
                current=[dict(authenticated=True,principal='owner',profile='default')]
                with CoreServer(state/'db',state/'blobs',state/'core',host_socket_path=state/'host') as core:
                    app,cleanup=build(core.services,ROOT/'frontend',state,config=cfg,current_identity=lambda selector:current[0],
                        application_options={'preference_profiles':{'live-owner':{'principal':'owner','profile':{'timezone':'Asia/Shanghai'}}}})
                    try:
                        repository=app.services['gu_renderer']
                        app.services['ui26.identity_for']('live-owner')
                        # Isolated pending fixture tests the real host retirement hook.
                        key=('"owner"','"default"','retired-session','run')
                        repository._pending[key]={'content':'private pending fixture'}
                        repository._pending_versions[key]=1
                        repository._touched[key]=time.monotonic()
                        joined=threading.Event()
                        repository._computing[(*key,'mid','digest','catalog','validator',1)]=joined
                        current[0]=None
                        self.assertIsNone(app.services['ui26.identity_for']('live-owner'))
                        self.assertEqual(repository._pending,{})
                        self.assertEqual(repository._computing,{})
                        self.assertTrue(joined.is_set())
                        core.store.conn.execute('SELECT 1')
                    finally:cleanup()
            finally:lineage.close()

    def test_runtime_import_identity_matches_candidate(self):
        import inspect
        from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
        from deploy.hermes.ui26_actions import CoreActionService
        self.assertEqual(Path(inspect.getfile(ProductRuntime)).resolve(),(ROOT/'deploy/mimi_cli/mimi_product_runtime.py').resolve())
        self.assertEqual(Path(inspect.getfile(CoreActionService)).resolve(),(ROOT/'deploy/hermes/ui26_actions.py').resolve())

    def test_saved_final_binds_existing_unbound_run(self):
        self.event('assistant.delta',{'delta':'preview'},1)
        self.event('assistant.completed',{'content':self.content},2)
        self.event('run.completed',{},3)
        facts=dict(origin_session_id='s1',session_id='s1',message_id='native-42',stream_message_id='m1',
                   run_id='r1',content=self.content,final_received=True,terminal='completed',failure=None,native_identity='verified')
        self.service.message_source=lambda identity,sid,mid:facts if mid=='native-42' else None
        record=self.service.get('s1','native-42',self.identity)
        self.assertEqual(record['message_id'],'native-42')
        self.assertTrue(record['blocks'][0]['actions_enabled'])
        self.assertEqual(record,self.service.get('s1','native-42',self.identity))

    def test_saved_final_cannot_rebind_conflicting_run(self):
        self.event('assistant.completed',{'content':self.content},1)
        self.service.message_source=lambda identity,sid,mid:dict(origin_session_id='s1',session_id='s1',
            message_id='native-42',stream_message_id='other-wire',run_id='r1',content=self.content,
            final_received=True,terminal='completed',failure=None,native_identity='verified')
        with self.assertRaises(mod.BlockError):self.service.get('s1','native-42',self.identity)
        self.assertEqual(next(iter(self.service._pending.values()))['stream_message_id'],'m1')

    def test_native_nested_message_started_wire_matches_completion(self):
        self.service.observe({'name':'message.started','payload':dict(session_id='s1',run_id='r1',
            message={'id':'m1','role':'assistant'})},self.identity)
        self.event('assistant.completed',{'content':self.content,'native_message_id':'native-42','native_identity':'verified'},2)
        self.event('run.completed',{},4)
        record=self.service.get('s1','native-42',self.identity)
        self.assertEqual(record['stream_message_id'],'m1')
        self.assertEqual(record['message_id'],'native-42')
        self.assertTrue(record['blocks'][0]['actions_enabled'])

    def test_saved_final_merge_preserves_observed_failure(self):
        self.event('message.started',{},1)
        self.event('run.failed',{},2)
        self.service.message_source=lambda identity,sid,mid:dict(origin_session_id='s1',session_id='s1',
            message_id='native-42',stream_message_id='m1',run_id='r1',content=self.content,
            final_received=True,terminal='completed',failure=None,native_identity='verified')
        record=self.service.get('s1','native-42',self.identity)
        self.assertEqual(record['failure'],'failed')
        self.assertFalse(record['blocks'][0]['actions_enabled'])

    def test_saved_native_terminal_after_process_run_eviction(self):
        from types import SimpleNamespace
        from server.shared.transport import ApiError
        link=dict(origin_session_id='s1',session_id='s1',message_id='native-42',stream_message_id='m1',
                  run_id='r1',run_status='completed',native_identity='verified',role='assistant')
        row=dict(id='native-42',role='assistant',content=self.content,native_message_identity=link)
        def missing(*args):raise ApiError(404,'run_not_found','Run not found')
        service=SimpleNamespace(history=lambda req,sid:dict(session_id=sid,data=[row]),run=missing)
        source=NativeMessageSource(service)
        self.assertEqual(source(self.identity,'s1','native-42')['terminal'],'completed')
        link['run_status']=None
        self.assertIsNone(source(self.identity,'s1','native-42'))
        link['run_status']='completed'
        def denied(*args):raise ApiError(403,'RUN_FORBIDDEN','Forbidden')
        service.run=denied
        with self.assertRaises(ApiError):source(self.identity,'s1','native-42')
