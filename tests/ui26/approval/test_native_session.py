"""Actual pinned Session SSE -> native approval/effect -> temporary Core.

The external conversation/model is replaced at AIAgent.run_conversation only.
Native route/worker/queue/waiter/terminal/control methods execute their source.
Host/profile/bootstrap and ancillary leaves retain the a3 harness doubles, explicitly
listed in the report; this is bounded method-source execution, not full host import.
"""
import ast,asyncio,contextlib,contextvars,dataclasses,hashlib,importlib.util,json,logging,os,sys,threading,time,uuid
from pathlib import Path
from types import SimpleNamespace
import unittest
import test_native_call_path as native
from test_native_call_path import selected, SUPPLIED, LAB, u11
sys.path.insert(0,str(LAB/'.local/a4-deps'))
from aiohttp import web, ClientSession


def methods(path,module,names):
    tree=ast.parse(path.read_text())
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='APIServerAdapter')
    nodes=[n for n in cls.body if getattr(n,'name',None) in names]
    for n in nodes:n.decorator_list=[]  # Auth/admission supplied by the isolated trusted host.
    future=ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future]+nodes,type_ignores=[])),str(path),'exec'),module.__dict__)


class SessionHarness(unittest.IsolatedAsyncioTestCase):
    module=native.NativeCallPathTest.module
    command_for=native.NativeCallPathTest.command_for
    hold_effect=native.NativeCallPathTest.hold_effect

    async def asyncSetUp(self):
        await native.NativeCallPathTest.asyncSetUp(self)
        self.config['approvals']['timeout']=15
        self.native_events=[];self.background=[];self.sessions=[]
        self.module('patch_hermes_approval',**{k:getattr(u11,k) for k in ('_prepare_session_approval','_start_session_approval')})
        self.module('agent.notification_presentation',notification_turn=lambda *a,**k:contextlib.nullcontext())
        self.module('gateway.warning_notifications',diagnostic_turn_muted=lambda *a:False)
        runs=self.runs
        runs.dataclass=dataclasses.dataclass;runs._API_WORKER_LOCK=threading.Lock();runs._API_WORKER_LIVE=0
        selected(SUPPLIED/'hermes-api_server_runs.py',runs,{'_RunLaunch','_submit_api_worker','terminal_run_status','_handle_stop_run'})
        # HTTP I/O is real aiohttp here, replacing a3's JSON response-only double.
        runs.web=web
        runs._json_error=lambda fmt,message,code=None,status=400:web.json_response({'error':message,'code':code},status=status)
        api=self.api
        api.__dict__.update(asyncio=asyncio,sys=sys,uuid=uuid,time=time,suppress=contextlib.suppress,
            web=web,logger=logging.getLogger('native-session'),_api_runs=runs,
            _api_request_profile=contextvars.ContextVar('session-profile',default='native-profile'),
            _api_request_browser_control_principal=contextvars.ContextVar('browser-principal',default=None),
            _api_request_browser_control_transport_family=contextvars.ContextVar('browser-transport',default=None),
            _ProviderAuthResolutionError=type('FakeProviderAuthError',(Exception,),{}),
            _resolve_media_to_data_urls=lambda x:x,_redact_api_error_text=lambda x:str(x),
            CHAT_COMPLETIONS_SSE_KEEPALIVE_SECONDS=1,
            _sse_frame=lambda p,event,ensure_ascii=False:('event: '+event+'\ndata: '+json.dumps(p)+'\n\n').encode())
        api.request_hard_interrupt=lambda agent,reason:setattr(self,'interrupted',True)
        api._reap_disconnected_agent_processes=lambda *a,**k:None  # No background process in this case.
        selected(SUPPLIED/'hermes-api_server.py',api,{'_SessionEventQueue'})
        path=SUPPLIED/'hermes-api_server.py' if os.environ.get('U11_A4_UNPATCHED') else self.patch_root/'gateway/platforms/api_server.py'
        methods(path,api,{'_handle_session_chat_stream','_run_agent','_finish_turn_result'})
        a=self.adapter
        a._run_owners={};a._stopping_run_ids=set();a._shutdown_interruptible_agents={};a._inflight_agent_runs=0
        a._request_owns_run=lambda request,run:run in a._run_owners
        a._run_idempotency_scope=lambda request:'isolated-native-profile-owner'
        a._concurrency_limited_response=lambda:None;a._model_name='fake-external-model'
        a._sanitize_runtime_metadata=lambda **kw:{}
        a._session_headers=lambda *args:{};a._track_background_task=self.background.append
        a._release_run_owner_if_forgotten=lambda run:None
        a._activate_admitted_request=lambda:None
        a._finish_turn_result=lambda *args,**kw:api._finish_turn_result(a,*args,**kw)
        a._run_agent=lambda **kw:api._run_agent(a,**kw)
        a._create_agent=lambda **kw:self.agent
        a._turn_transcript_messages=lambda *args:[]
        a._effective_turn_runtime=lambda *args:{}
        async def prepare(request):
            return dict(gateway_session_key='native-session',session_id='native-session',user_message='isolated file',runtime_request={},lock_active=False,body={},run_kwargs={'user_message':'isolated file','session_id':'native-session'}),None
        async def no_handoff(*args):return None
        async def history(*args):return []
        a._prepare_session_chat=prepare;a._stream_through_live_bot_chat=no_handoff;a._conversation_history_for_session=history
        self.call_id='session-tool-call'
        def conversation(**kw):
            ref=self.te._ToolCallRef('terminal',{'command':self.command},'native-session',self.call_id,[])
            dispatch=self.te._resolve_sequential_dispatch(self.agent,ref,[])
            state=self.te._run_agent_tool_execution_middleware(self.agent,**ref.middleware_kwargs(),execute=dispatch.execute)
            self.results.append(state)
            return {'final_response':'isolated terminal result','messages':[],'interrupted':self.interrupted}
        self.agent.run_conversation=conversation
        app=web.Application()
        app.router.add_post('/api/sessions/{session_id}/chat/stream',lambda request:api._handle_session_chat_stream(a,request))
        app.router.add_post('/v1/runs/{run_id}/approval',lambda request:runs._handle_run_approval(a,request,_api_server=api))
        app.router.add_post('/v1/runs/{run_id}/stop',lambda request:runs._handle_stop_run(a,request,_api_server=api))
        self.app=app
        if hasattr(self,'configure_app'):
            await self.configure_app(app)
        self.runner=web.AppRunner(app);await self.runner.setup()
        self.site=web.TCPSite(self.runner,'127.0.0.1',0);await self.site.start()
        self.url='http://127.0.0.1:'+str(self.site._server.sockets[0].getsockname()[1])
        def native_post(run,path,body):
            from urllib.request import Request,urlopen
            req=Request(self.url+'/v1/runs/'+run+'/'+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
            with urlopen(req,timeout=5) as response:return json.load(response)
        self.authority.approve=lambda run,choice,request_id:native_post(run,'approval',{'choice':choice,'request_id':request_id})
        self.authority.stop=lambda run:native_post(run,'stop',{})

    async def asyncTearDown(self):
        await native.NativeCallPathTest.asyncTearDown(self)
        await self.runner.cleanup()

    def start(self):
        async def consume():
            async with ClientSession() as client:
                async with client.post(self.url+'/api/sessions/native-session/chat/stream',json={'message':'isolated file'}) as response:
                    self.assertEqual(response.status,200)
                    name=None
                    async for line in response.content:
                        text=line.decode().strip()
                        if text.startswith('event:'):name=text[6:].strip()
                        if text.startswith('data:'):
                            event=json.loads(text[5:]);self.native_events.append((name,event))
                            if name=='approval.request':await self.queue.put(event)
            return self.native_events
        task=asyncio.create_task(consume());self.tasks.append(task);return task

    async def pending(self):
        event=await asyncio.wait_for(self.queue.get(),3)
        a=self.authority.read(event['approval_id'],self.identity)
        self.assertTrue(event['run_id'].startswith('run_'))
        self.assertEqual(event['request_id'],a['request_id'])
        self.assertEqual(a['run_id'],event['run_id']);self.assertEqual(a['session_id'],'native-session')
        self.assertEqual(self.adapter._run_approval_sessions[a['run_id']],a['run_id'])
        self.assertEqual(self.effects,[]);return a,event

    async def test_session_approval_duplicate_effect_and_terminal(self):
        entered,release=self.hold_effect();task=self.start();a,event=await self.pending()
        a,payload=await self.command_for(a,'decision','session-approve',choice='once')
        self.assertEqual(a['status'],'authorized');self.assertIsNone(a['receipt'])
        await asyncio.to_thread(self.authority.call,'decision',payload,self.identity)
        self.assertTrue(await asyncio.to_thread(entered.wait,3));self.assertEqual(self.file.read_text(),'original\n')
        release.set();await task
        actual=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(actual['status'],'succeeded');self.assertEqual(len(self.effects),1)
        self.assertEqual(self.file.read_text(),'original\neffect\n')
        self.assertEqual(self.adapter._run_statuses[a['run_id']]['status'],'completed')
        self.assertNotIn(a['run_id'],self.adapter._run_approval_sessions)
        self.assertEqual(self.bridge.session_events,{})
        seq=[e['seq'] for _,e in self.native_events];self.assertEqual(seq,sorted(set(seq)))
        self.assertFalse(any(e.get('message_id','').startswith('ui_card_') for n,e in self.native_events if n.startswith('assistant.')))
        print(json.dumps({'case':'session_native_effect','approval':actual,'events':self.native_events,'effect_readback':self.file.read_text()},default=str))

    async def test_session_pending_cancel_and_original_run_stop(self):
        task=self.start();a,event=await self.pending()
        stopped,_=await self.command_for(a,'stop','stop-original')
        self.assertEqual(stopped['run_status'],'stopping')
        self.assertIn(a['run_id'],self.adapter._stopping_run_ids)
        self.assertNotIn('native-run',self.adapter._stopping_run_ids)
        await task
        self.assertEqual(self.effects,[]);self.assertEqual(self.file.read_text(),'original\n')
        self.assertEqual(self.adapter._run_statuses[a['run_id']]['status'],'cancelled')
        terminal=self.authority.call('read',{'approval_id':a['approval_id'],'session_id':a['session_id'],'run_id':a['run_id']},self.identity)
        self.assertEqual(terminal['run_status'],'cancelled')

    async def test_session_pending_cancel_replay(self):
        task=self.start();a,event=await self.pending()
        result,payload=await self.command_for(a,'undo','cancel-original')
        await asyncio.to_thread(self.authority.call,'undo',payload,self.identity)
        await task
        actual=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(actual['status'],'cancelled');self.assertEqual(self.effects,[])
        self.assertEqual(self.file.read_text(),'original\n')

    async def test_composition_both_orders_and_atomic_session_drift(self):
        def load(name,path):
            spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
        identity=load('u01_identity',LAB.parent/'U01/.local/backend/deploy/hermes/ui26_message_identity.py')
        memory=load('u05_memory',LAB.parent/'U05/.local/backend/deploy/hermes/patch_hermes_memory_prompt.py')
        root=LAB.parent/'U01/.local/hermes-identity/runtime'
        base={'gateway/platforms/api_server.py':(SUPPLIED/'hermes-api_server.py').read_text(),
              'agent/turn_context.py':(root/'agent/turn_context.py').read_text(),
              'agent/turn_finalizer.py':(LAB.parent/'U01/.local/hermes-identity/turn_finalizer.py').read_text()}
        # Runtime turn_context is already U01 patched; U01's transform is idempotent.
        def compose(order):
            sources=dict(base)
            for key in order:
                if key=='u11':sources['gateway/platforms/api_server.py']=u11.patch_native_session_source(sources['gateway/platforms/api_server.py'])
                elif key=='u01':sources=identity.patched_sources(sources)
                else:sources['agent/turn_context.py']=memory.patched_source(sources['agent/turn_context.py'])
            return sources
        import itertools
        combinations=[compose(order) for order in itertools.permutations(('u11','u01','u05'))]
        self.assertTrue(all(x==combinations[0] for x in combinations))
        self.assertEqual(u11.patch_native_session_source(combinations[0]['gateway/platforms/api_server.py']),combinations[0]['gateway/platforms/api_server.py'])
        target=self.patch_root/'gateway/platforms/api_server.py'
        target.write_text(target.read_text().replace('events.queue, events.payload','events.queue, different_payload'))
        before={str(p):p.read_bytes() for p in self.patch_root.rglob('*.py')}
        with self.assertRaises(ValueError):u11.apply_native_approval_patch(self.patch_root)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.patch_root.rglob('*.py')})
        original=combinations[0]['gateway/platforms/api_server.py']
        with self.assertRaises(ValueError):
            u11.patch_native_session_source(original.replace('_start_session_approval(ui26_approval_scope, agent, self)', '_start_session_approval(None, agent, self)'))

if __name__=='__main__':unittest.main()
