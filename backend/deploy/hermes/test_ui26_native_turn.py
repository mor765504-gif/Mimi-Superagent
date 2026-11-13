"""True native Session handler/executor with fake agent, actual C1 and kernel RPC.

C3_NATIVE_ROOT is a marked, composed c07501e source-only copy. HERMES_HOME MUST
be an isolated path; these tests never use an installed Hermes or provider.
"""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

ROOT = os.environ.get('C3_NATIVE_ROOT')
pytestmark = pytest.mark.skipif(not ROOT, reason='explicit C3 marked native source required')
if ROOT:
    sys.path[:0] = [ROOT, str(Path(__file__).parent/'plugins'), str(Path(__file__).parent)]


@pytest.mark.asyncio
async def test_true_handler_executor_submit_retry_and_revoke(monkeypatch):
    from assisthub_core.store import Store
    from assisthub_core.ui26_profiles import ProfilesService, NativeReadback
    from assisthub_core.ui26_native_turn_transport import NativeTurnServer, NativeTurnClient
    from gateway.platforms import api_server as api
    from gateway.config import PlatformConfig
    from hermes_state import SessionDB
    from mimi_orchestration.schema import migrate
    from mimi_orchestration.store import Store as TaskStore
    from mimi_orchestration.runtime import Runtime
    from mimi_orchestration.gateway import HostPolicy, GatewayService, dispatch_tool, _TURN
    from ui26_native_turn import configure, _CURRENT
    from deploy.mimi_cli.ui26_profile_transport import encode_envelope, HEADER
    from aiohttp.test_utils import make_mocked_request
    with tempfile.TemporaryDirectory(prefix='c3-',dir='/tmp') as directory:
        base = Path(directory).resolve();base.chmod(0o700)
        monkeypatch.setenv('TERMINAL_CWD',str(base))  # isolate native cached config from other fixtures
        store = Store(base/'core.db',base/'blobs'); port = object()
        svc = ProfilesService(store,principal='fixture',core_profile='default',bindings={'mimi':'default','a3':'maint'},
            config_revision='v1', native_port=port,issuer_id='core',issuer_key=b'x'*32)
        r = svc.reserve('mimi','create');a=svc.mark_native_attempt(port,r['route_id'],r['revision'])
        r=svc.complete_native(port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
        sid=r['native_sid'];path='/api/sessions/'+sid+'/chat';body=b'{"message":"plan fixture"}'
        db=SessionDB(base/'native.db');db.create_session(session_id=sid,source='api_server')
        adapter=api.APIServerAdapter(PlatformConfig(extra={'key':'synthetic'}));adapter._session_db=db
        adapter._profile_scope=lambda p:nullcontext()
        runner=SimpleNamespace(config=SimpleNamespace(multiplex_profiles=False),_transport_owner=lambda s:None)
        adapter.gateway_runner=runner
        migrate(db._conn);db._conn.commit()
        tasks=TaskStore(db._conn,lock=db._lock);epoch=tasks.acquire_writer('fixture')
        policy=HostPolicy(runner,{},None)
        runtime=Runtime(tasks,object(),writer_epoch=epoch,resolve_binding=policy.resolve_binding)
        runner._mimi_orchestration=GatewayService(runtime,policy,asyncio.get_running_loop())
        server=NativeTurnServer(store,{('fixture','default'):(svc,port)},path=base/'turn.sock',gateway_uid=os.getuid())
        await server.start()
        configure(adapter,client=NativeTurnClient(path=server.path,core_uid=os.getuid()),owner='configured-owner')
        config={'terminal':{'cwd':str(base)},'platform_toolsets':{'api_server':[]},'auxiliary':{'title_generation':{'enabled':False}},'mimi_orchestration':{'enabled':True,'execution_profiles':{}},'delegation':{}}
        monkeypatch.setattr('hermes_cli.config.load_config_readonly',lambda:config)
        monkeypatch.setattr('tools.bot_live_delivery.find_canonical_live_owner',lambda home:None)
        adapter._get_existing_session_or_404=AsyncMock(return_value=(db.get_session(sid),None))
        adapter._persist_session_runtime_lock=lambda *a:True
        adapter._conversation_history_for_session=AsyncMock(return_value=[])
        # Native run function and gateway dispatch remain actual. Only the provider/agent
        # constructor is substituted, so the fake can inspect final executor bindings.
        seen=[];created=[]
        stream_wait=None
        class Agent:
            session_id=sid;session_cwd=str(base)
            def run_conversation(self,**kwargs):
                if stream_wait is not None:
                    stream_ready.set()
                    stream_wait.wait(10)
                bound=_TURN.get();assert bound is not None
                turn=bound[1];assert turn.source.platform.value=='api_server'
                assert turn.source.user_id=='configured-owner'
                assert turn.source.profile=='default'
                assert turn.inbound_message_id.startswith('turn_')
                seen.append((turn.session_key,turn.ui26_turn_ref,kwargs))
                args=dict(request_id=turn.inbound_message_id,decision_revision=1,nodes=[dict(node_key='a',goal='fixture',context_refs=[],
                    result_rule={'kind':'native_check','name':'fixture'},execution_profile_ref='missing',environment_ref='missing',resource_claims={'cpu':1})],edges=[])
                answer=json.loads(dispatch_tool('submit_plan',args));assert answer['outcome'] in ('ACCEPTED','REPLAYED'),answer
                return {'final_response':'fixture','messages':[]}
        def create(**kwargs):
            created.append(kwargs);agent=Agent();agent.session_id=kwargs['session_id'];return agent
        adapter._create_agent=create
        monkeypatch.setattr(api,'_publish_turn_process_ownership',lambda *a:None)
        monkeypatch.setattr(api,'_clear_turn_process_ownership',lambda *a:None)
        class Request:
            method='POST';match_info={'session_id':sid}
            def __init__(self,envelope):self.path='/p/default'+path;self.headers={HEADER:encode_envelope(envelope),'Authorization':'Bearer synthetic'};self.path_qs=self.path
            async def read(self):return body
            async def json(self):return json.loads(body)
        envelope=svc.issue_turn(port,'once',sid,'POST',path,body)
        request=Request(envelope)
        token=api._api_request_profile.set('default')
        try:
            response=await adapter._handle_session_chat(request)
            assert response.status==200,response.text
            assert len(tasks.all('tasks'))==1
            assert tasks.all('tasks')[0]['ui26_turn_ref']==seen[0][1]
            accepted_reference = seen[0][1]
            accepted_operation = envelope['claims']['operation_id']
            assert accepted_reference['operation_id'] == accepted_operation
            core_row = store.conn.execute('SELECT state,route_id FROM ui26_profile_turns WHERE operation_id=?', (accepted_operation,)).fetchone()
            assert core_row is not None and core_row['state'] in ('admitted', 'completed', 'unknown')
            assert core_row['route_id'] == r['route_id']
            assert created[0]['gateway_session_key']==seen[0][0]
            assert _CURRENT.get() is None and _TURN.get() is None
            response=await adapter._handle_session_chat(request)
            assert response.status==403
            assert len(created)==1
            e2=svc.issue_turn(port,'custom-key',sid,'POST',path,body)
            req=Request(e2);req.headers['X-Hermes-Session-Key']='arbitrary'
            assert (await adapter._handle_session_chat(req)).status==403
            e3=svc.issue_turn(port,'live',sid,'POST',path,body)
            monkeypatch.setattr('tools.bot_live_delivery.find_canonical_live_owner',lambda home:{'session_id':sid})
            assert (await adapter._handle_session_chat(Request(e3))).status==403
            monkeypatch.setattr('tools.bot_live_delivery.find_canonical_live_owner',lambda home:None)
            # Native-boundary negatives never construct another agent.
            from copy import deepcopy
            bad=deepcopy(envelope);bad['signature']='0'*64
            assert (await adapter._handle_session_chat(Request(bad))).status==403
            mismatched=Request(svc.issue_turn(port,'bad-path',sid,'POST',path,body));mismatched.path+='/stream'
            assert (await adapter._handle_session_chat(mismatched)).status==403
            wrong_profile=api._api_request_profile.set('maint')
            try:assert (await adapter._handle_session_chat(Request(envelope))).status==401
            finally:api._api_request_profile.reset(wrong_profile)
            altered=Request(svc.issue_turn(port,'altered',sid,'POST',path,body))
            async def altered_read():return body+b' '
            altered.read=altered_read
            assert (await adapter._handle_session_chat(altered)).status==403
            authored=b'{"message":"fixture","author":{"user_id":"browser"}}'
            author_req=Request(svc.issue_turn(port,'custom-author',sid,'POST',path,authored))
            async def author_read():return authored
            author_req.read=author_read
            assert (await adapter._handle_session_chat(author_req)).status==403
            expired=svc.issue_turn(port,'expired',sid,'POST',path,body)
            original_clock=svc.clock;svc.clock=lambda:expired['claims']['expires_at']+1
            try:assert (await adapter._handle_session_chat(Request(expired))).status==403
            finally:svc.clock=original_clock
            offline=svc.issue_turn(port,'offline',sid,'POST',path,body)
            await server.close()
            assert (await adapter._handle_session_chat(Request(offline))).status==503
            assert len(created)==1
            await server.start()
            class UnsignedAgent:
                session_id=sid
                def run_conversation(self,**kwargs):
                    assert _TURN.get() is None and _CURRENT.get() is None
                    assert json.loads(dispatch_tool('submit_plan',{}))['outcome']=='REJECTED'
                    return {'final_response':'unsigned legacy','messages':[]}
            adapter._create_agent=lambda **kwargs:UnsignedAgent()
            unsigned=Request(envelope);unsigned.headers={'Authorization':'Bearer synthetic'}
            assert (await adapter._handle_session_chat(unsigned)).status==200
            adapter._create_agent=create
            # Actual AIAgent and native lifecycle hook injection, final request
            # observed by a fake provider (all HTTP client sends blocked).
            from run_agent import AIAgent
            from openai.types.responses import Response
            from hermes_cli import plugins
            import mimi_search_strategy as search
            import httpx
            observed=[]
            manager=plugins.PluginManager();manager._discovered=True
            manager._hooks['pre_llm_call']=[search.pre_llm_call]
            monkeypatch.setattr(plugins,'get_plugin_manager',lambda:manager)
            def fake_provider(agent,kwargs,**extra):
                observed.append(json.dumps(kwargs,ensure_ascii=False,default=str))
                return Response(id='fixture-response',created_at=1,model='fixture-model',object='response',
                    output=[{'id':'msg_fixture','type':'message','role':'assistant','status':'completed',
                        'content':[{'type':'output_text','text':'observed fixture','annotations':[]}]}],
                    status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
            monkeypatch.setattr(AIAgent,'_interruptible_api_call',fake_provider)
            monkeypatch.setattr(AIAgent,'_interruptible_streaming_api_call',fake_provider)
            monkeypatch.setattr(httpx.Client,'send',lambda *a,**k:(_ for _ in ()).throw(AssertionError('external HTTP forbidden')))
            # Keep the ORIGINAL API factory and actual AIAgent constructor.
            from gateway import run as native_run
            import yaml
            config['model']={'default':'fixture-model','provider':'openai-codex'}
            config['agent']={'max_turns':1}
            config['mimi_orchestration'].update(execution_profiles={'inherit':{'source_profile':'default'}},
                environments={'fixture':{'cwd':str(base)}},resource_capacities={'cpu':1})
            config['delegation']={'max_concurrent_children':1,'model':'fixture-model'}
            (Path(os.environ['HERMES_HOME'])/'config.yaml').write_text(yaml.safe_dump(config))
            monkeypatch.setattr(native_run,'_resolve_runtime_agent_kwargs',lambda:{
                'model':'fixture-model','provider':'openai-codex','api_mode':'codex_responses',
                'api_key':'isolated-provider-fixture','base_url':'https://fixture.invalid'})
            original_provider=fake_provider
            factory_agents=[];factory_profile=['default']
            def factory_provider(agent,kwargs,**extra):
                turn=_TURN.get()[1]
                assert agent.session_cwd==str(base) and agent._chat_id==turn.source.chat_id
                assert agent._user_id=='configured-owner'
                assert turn.source.profile==factory_profile[0]
                from gateway.session_context import get_session_env
                assert get_session_env('HERMES_SESSION_CHAT_ID')==turn.source.chat_id
                assert get_session_env('HERMES_SESSION_MESSAGE_ID')==turn.inbound_message_id
                factory_agents.append(agent)
                args=dict(request_id='actual-factory',decision_revision=1,nodes=[dict(node_key='factory',goal='fixture',context_refs=[],
                    result_rule={'kind':'native_check','name':'fixture'},execution_profile_ref='inherit',environment_ref='fixture',resource_claims={'cpu':1})],edges=[])
                decision=json.loads(dispatch_tool('submit_plan',args))
                assert decision['outcome'] in (('ACCEPTED','REPLAYED') if factory_profile[0]=='default' else ('REJECTED',))
                return original_provider(agent,kwargs,**extra)
            monkeypatch.setattr(AIAgent,'_interruptible_api_call',factory_provider)
            monkeypatch.setattr(AIAgent,'_interruptible_streaming_api_call',factory_provider)
            adapter._create_agent=api.APIServerAdapter._create_agent.__get__(adapter)
            real_envelope=svc.issue_turn(port,'real-agent',sid,'POST',path,body)
            single_profile=api._api_request_profile.set(None)
            try:real_response=await adapter._handle_session_chat(Request(real_envelope))
            finally:api._api_request_profile.reset(single_profile)
            assert real_response.status==200
            assert json.loads(real_response.text)['native_message_identity']['native_identity']=='verified'
            assert observed and 'plan fixture' in observed[-1] and json.dumps(search.build_context('plan fixture'),ensure_ascii=False)[1:-1] in observed[-1]
            scheduled=[]
            class SchedulerNative:
                async def ensure_started(self,attempt,basis,binding):
                    scheduled.append(binding);return {'status':'BOUND','native_ref':{'session_id':'scheduled-fixture'}}
                async def observe(self,*a):return {'status':'UNKNOWN'}
                async def recovery_snapshot(self,*a):return {'events':[]}
            runtime.adapter=SchedulerNative()
            await runtime.pump()
            assert scheduled and scheduled[0]['environment_ref']=='fixture'
            assert factory_agents[0].session_cwd==str(base)
            maint_route=svc.reserve('a3','maint-create');ma=svc.mark_native_attempt(port,maint_route['route_id'],maint_route['revision'])
            maint_route=svc.complete_native(port,NativeReadback(ma['route_id'],ma['attempt_id'],ma['native_sid'],'maint','created'),ma['revision'])
            msid=maint_route['native_sid'];mpath='/api/sessions/'+msid+'/chat'
            db.create_session(msid,'api_server')
            me=svc.issue_turn(port,'maint-turn',msid,'POST',mpath,body)
            mr=Request(me);mr.match_info={'session_id':msid};mr.path=mr.path_qs='/p/maint'+mpath
            mr.headers['Authorization']='Bearer synthetic-profile-key-32'
            monkeypatch.setenv('API_SERVER_KEY','synthetic-profile-key-32')
            runner._primary_profile_name='maint';factory_profile[0]='maint'
            config['mimi_orchestration']['enabled']=False
            (Path(os.environ['HERMES_HOME'])/'config.yaml').write_text(yaml.safe_dump(config))
            mt=api._api_request_profile.set('maint')
            try:
                maint_response=await adapter._handle_session_chat(mr)
                assert maint_response.status==200,maint_response.text
                assert factory_agents[-1].session_id==msid
            finally:
                api._api_request_profile.reset(mt);del runner._primary_profile_name
                factory_profile[0]='default';config['mimi_orchestration']['enabled']=True
                (Path(os.environ['HERMES_HOME'])/'config.yaml').write_text(yaml.safe_dump(config))
            adapter._create_agent=create
            # Same private binding can re-enter an in-request retry, each time checked online.
            e4=svc.issue_turn(port,'retry',sid,'POST',path,body)
            ctx,err=await adapter._prepare_session_chat(Request(e4));assert err is None
            await adapter._run_agent(conversation_history=[],**ctx['run_kwargs'])
            await adapter._run_agent(conversation_history=[],**ctx['run_kwargs'])
            assert seen[-1][1]==seen[-2][1]
            from mimi_orchestration.native_bridge import _Ticket
            from mimi_orchestration.gateway import gateway_turn
            ticket_events=[]
            bridge_stub=SimpleNamespace(on_loop=lambda *a:ticket_events.append(a),input_bridge=None)
            child_ticket=_Ticket(bridge_stub,'child-fixture',{}, {'delegation_id':'child-fixture'},
                {'ui26_turn_ref':ctx['run_kwargs']['ui26_native_binding'].reference,'ui26_runner':runner})
            child_ticket.quiet_evidence=lambda:None
            def child_run(unit,**options):
                assert _TURN.get() is None and _CURRENT.get() is not None
                from patch_hermes_approval import _native_guarded_effect
                assert _native_guarded_effect(lambda:'child-effect')=='child-effect'
                return {'internal':'native-child-result'}
            with gateway_turn(runner,SimpleNamespace(),object()):
                child_result=await asyncio.to_thread(child_ticket.run,object(),child_run)
            assert child_result==child_ticket.result=={'internal':'native-child-result'}
            assert _TURN.get() is None and _CURRENT.get() is None
            from ui26_native_turn import observe_lineage, lineage_verifier
            from ui26_native_turn import NativeLineageServer, LineageVerifierPort
            lineage_server=await NativeLineageServer(session_dbs={'default':db},path=base/'lineage.sock',core_uid=os.getuid()).start()
            server.lineage_verifier=LineageVerifierPort(path=base/'lineage.sock',native_uid=os.getuid()+123)
            db.end_session(sid,'compression')
            db.create_session(session_id='compressed-child',source='api_server',parent_session_id=sid)
            rotated=Agent();rotated.session_id='compressed-child';rotated._session_db=db
            with pytest.raises(Exception):
                await asyncio.to_thread(observe_lineage,ctx['run_kwargs']['ui26_native_binding'],rotated)
            assert svc.resolve(sid)['native_sid']==sid
            server.lineage_verifier=LineageVerifierPort(path=base/'lineage.sock',native_uid=os.getuid())
            await asyncio.to_thread(observe_lineage,ctx['run_kwargs']['ui26_native_binding'],rotated)
            descriptor=await asyncio.to_thread(ctx['run_kwargs']['ui26_native_binding'].validate)
            assert descriptor['native_sid']==sid and descriptor['effective_native_sid']=='compressed-child'
            assert descriptor['body_digest']==e4['claims']['body_digest']
            # Duplicate observation is an identical head read; no backwards move.
            await asyncio.to_thread(observe_lineage,ctx['run_kwargs']['ui26_native_binding'],rotated)
            # Rotation followed by an escaping exception must still reconcile the real DB.
            from ui26_native_turn import current_history
            old_history=adapter._conversation_history_for_session
            history_reads=[]
            async def read_tip(head):
                history_reads.append(head)
                return db.get_messages_as_conversation(head)
            adapter._conversation_history_for_session=read_tip
            class RotateThenFail(Agent):
                def run_conversation(self,**kwargs):
                    db.end_session(self.session_id,'compression')
                    db.create_session(session_id='compressed-leaf',source='api_server',parent_session_id=self.session_id)
                    db.append_message('compressed-leaf','user','exact leaf history')
                    self.session_id='compressed-leaf';self._session_db=db
                    raise RuntimeError('original rotation exception')
            def rotating_factory(**kwargs):
                agent=RotateThenFail();agent.session_id=kwargs['session_id'];return agent
            adapter._create_agent=rotating_factory
            history=await current_history(adapter,ctx)
            with pytest.raises(RuntimeError,match='original rotation exception'):
                await adapter._run_agent(conversation_history=history,**ctx['run_kwargs'])
            assert svc.resolve(sid)['native_sid']=='compressed-leaf'
            history=await current_history(adapter,ctx)
            assert history_reads==['compressed-child','compressed-leaf']
            assert any(m.get('content')=='exact leaf history' for m in history)
            adapter._create_agent=create
            await adapter._run_agent(conversation_history=history,**ctx['run_kwargs'])
            assert created[-1]['session_id']=='compressed-leaf'
            adapter._conversation_history_for_session=old_history
            rotated.session_id='compressed-leaf'
            # True handler in-request retry: first attempt rotates, second constructor
            # and history both use the new head; one HTTP envelope is consumed once.
            retry_seen=[]
            class RetryAgent(Agent):
                def run_conversation(self,**kwargs):
                    retry_seen.append((self.session_id,kwargs['conversation_history'],_CURRENT.get().operation_id))
                    if len(retry_seen)==1:
                        db.end_session(self.session_id,'compression')
                        db.create_session('retry-tip','api_server',parent_session_id=self.session_id)
                        db.append_message('retry-tip','assistant','retry exact context')
                        db.append_message('retry-tip','user','plan fixture')
                        self.session_id='retry-tip';self._session_db=db
                        return {'failed':True,'error':'429 rate limit','final_response':''}
                    return {'final_response':'native retry completed','messages':[]}
            def retry_factory(**kwargs):
                agent=RetryAgent();agent.session_id=kwargs['session_id'];return agent
            retry_path='/api/sessions/compressed-leaf/chat'
            re=svc.issue_turn(port,'actual-http-retry','compressed-leaf','POST',retry_path,body)
            rr=Request(re);rr.path=rr.path_qs='/p/default'+retry_path;rr.match_info={'session_id':'compressed-leaf'}
            adapter._create_agent=retry_factory
            adapter._conversation_history_for_session=read_tip
            response=await adapter._handle_session_chat(rr)
            assert response.status==200
            assert [r[0] for r in retry_seen]==['compressed-leaf','retry-tip']
            assert retry_seen[0][2]==retry_seen[1][2]==re['claims']['operation_id']
            assert any(m.get('content')=='retry exact context' for m in retry_seen[1][1])
            assert (await adapter._handle_session_chat(rr)).status==403
            adapter._create_agent=create;adapter._conversation_history_for_session=old_history
            rotated.session_id='retry-tip'
            # Simulate an interruption before observation: cold restore must prove
            # the forward DB edge through the native verifier, never adopt by SID alone.
            db.end_session('retry-tip','compression')
            db.create_session('recovery-tip','api_server',parent_session_id='retry-tip')
            assert svc.resolve(sid)['native_sid']=='retry-tip'
            # Positive cold parent goes through actual TurnRunner/AIAgent factory.
            from gateway.run import GatewayRunner
            from gateway.config import GatewayConfig
            from mimi_orchestration.gateway import _identity
            monkeypatch.setenv('TIRITH_ENABLED','false')
            cold_runner=GatewayRunner(GatewayConfig())
            cold_runner._ui26_native_client=runner._ui26_native_client
            cold_runner._session_db=db
            cold_runner.session_store=SimpleNamespace(_db_for_key=lambda key:db)
            monkeypatch.setenv('GATEWAY_ALLOW_ALL_USERS','true')
            monkeypatch.setenv('GATEWAY_ALLOWED_USERS','configured-owner')
            monkeypatch.setenv('TERMINAL_CWD',str(base))
            monkeypatch.setattr(cold_runner,'_resolve_session_agent_runtime',lambda **kw:('fixture-model',{
                'provider':'openai-codex','api_mode':'codex_responses','api_key':'isolated-provider-fixture','base_url':'https://fixture.invalid'}))
            old_turn=next(iter(policy.parents.values()))[0]
            source=old_turn.source
            from gateway.session_identity import transport_profile_of
            transport_profile=transport_profile_of(source)
            namespace=['api_server',transport_profile,'default',source.scope_id]
            principal=_identity(namespace+['user',source.user_id]);scope=_identity(namespace+['chat',source.chat_id,source.thread_id])
            metadata=dict(source=source.to_dict(),runtime_profile='default',transport_profile=transport_profile,
                principal_ref=principal,scope_ref=scope,session_key=old_turn.session_key,session_id=sid,
                inbound_message_id='old-event',cwd=str(base),ui26_turn_ref=ctx['run_kwargs']['ui26_native_binding'].reference)
            cold_policy=HostPolicy(cold_runner,{},None)
            assert cold_runner._resume_owner_authorized(old_turn.session_key,source)
            assert db.get_compression_tip(sid)=='recovery-tip'
            rebuilt=await asyncio.to_thread(cold_policy._rebuild_parent,metadata,(principal,scope))
            assert rebuilt is not None
            assert rebuilt[0].session_id==rebuilt[1].session_id=='recovery-tip'
            assert metadata['session_id']==sid  # persisted provenance was not rewritten
            current=await asyncio.to_thread(ctx['run_kwargs']['ui26_native_binding'].validate)
            with pytest.raises(Exception):
                await asyncio.to_thread(runner._ui26_native_client.call,('fixture','default'),'lineage',operation_id=current['operation_id'],
                    parent_sid='recovery-tip',new_sid='compressed-child',revision=current['routing_revision'])
            db.create_session('foreign-native-session','api_server')
            foreign_agent=Agent();foreign_agent.session_id='foreign-native-session';foreign_agent._session_db=db
            with pytest.raises(PermissionError,match='LINEAGE_UNVERIFIED'):
                await asyncio.to_thread(observe_lineage,ctx['run_kwargs']['ui26_native_binding'],foreign_agent)
            assert svc.resolve(sid)['native_sid']=='recovery-tip'
            assert rebuilt[1]._chat_id==source.chat_id and rebuilt[1]._user_id=='configured-owner'
            foreign=dict(metadata,source=dict(metadata['source'],chat_id='foreign'))
            assert await asyncio.to_thread(cold_policy._rebuild_parent,foreign,(principal,scope)) is None
            with pytest.raises(Exception):
                await asyncio.to_thread(server.lineage_verifier.client.call,('native','lineage'),'read_lineage',
                    profile='default',reserved_sid=sid,parent_sid='retry-tip',new_sid='absent')
            r=svc.resolve(sid)
            import threading
            from ui26_native_turn import operation_scope
            from patch_hermes_approval import _native_guarded_effect
            ready, settle = threading.Event(), threading.Event()
            effects=[]
            def waiting_effect():
                with operation_scope(ctx['run_kwargs']['ui26_native_binding']):
                    ready.set();settle.wait(10)
                    return _native_guarded_effect(lambda:effects.append('external'))
            waiting=asyncio.create_task(asyncio.to_thread(waiting_effect))
            await asyncio.to_thread(ready.wait,3)
            # Actual aiohttp Session SSE handler; hold the fake external agent
            # until the consumer has received run.started, then revoke its authority.
            from aiohttp import web, ClientSession
            from patch_hermes_approval import _prepare_session_approval
            monkeypatch.setattr('patch_hermes_approval._prepare_session_approval',lambda *a:None)
            adapter._ui26_approval_bridge=SimpleNamespace(session_events={})
            stream_wait=threading.Event();stream_ready=threading.Event()
            stream_path=path+'/stream'
            e5=svc.issue_turn(port,'stream-revoke','recovery-tip','POST',
                '/api/sessions/recovery-tip/chat/stream',body)
            @web.middleware
            async def profile_scope(request,handler):
                t=api._api_request_profile.set('default')
                try:return await handler(request)
                finally:api._api_request_profile.reset(t)
            app=web.Application(middlewares=[profile_scope])
            app.router.add_post('/p/default/api/sessions/{session_id}/chat/stream',adapter._handle_session_chat_stream)
            http=web.AppRunner(app);await http.setup()
            site=web.TCPSite(http,'127.0.0.1',0);await site.start()
            session=ClientSession()
            response=await session.post('http://127.0.0.1:'+str(site._server.sockets[0].getsockname()[1])+
                '/p/default/api/sessions/recovery-tip/chat/stream',data=body,
                headers={HEADER:encode_envelope(e5),'Authorization':'Bearer synthetic'})
            assert response.status==200
            first=await response.content.readline()
            assert b'run.started' in first
            assert await asyncio.to_thread(stream_ready.wait,3)
            svc.revoke(port,r['route_id'],r['revision'])
            stream_wait.set()
            remaining=await response.read()
            assert b'assistant.completed' not in remaining and b'"content": "fixture"' not in remaining
            response.close();await session.close();await http.cleanup()
            settle.set()
            with pytest.raises(Exception):await waiting
            assert effects==[]
            from ui26_native_turn import release, operation_scope
            with pytest.raises(Exception):await release(ctx)
            with pytest.raises(Exception):await adapter._run_agent(conversation_history=[],**ctx['run_kwargs'])
            assert len(created)==5
            from mimi_orchestration.native_bridge import _Ticket
            ticket=_Ticket(SimpleNamespace(), 'fixture-attempt', {}, {},
                {'ui26_runner':runner,'ui26_turn_ref':ctx['run_kwargs']['ui26_native_binding'].reference})
            with pytest.raises(Exception):await asyncio.to_thread(ticket.launch)
            with pytest.raises(Exception):
                await asyncio.to_thread(policy._rebuild_parent, dict(metadata), (principal,scope))
            await server.close();store.close()
            store=Store(base/'core.db',base/'blobs')
            svc=ProfilesService(store,principal='fixture',core_profile='default',bindings={'mimi':'default'},
                config_revision='v1',native_port=port,issuer_id='core',issuer_key=b'x'*32)
            server=NativeTurnServer(store,{('fixture','default'):(svc,port)},path=base/'turn.sock',gateway_uid=os.getuid())
            await server.start()
            row = store.conn.execute('SELECT state,route_id FROM ui26_profile_turns WHERE operation_id=?', (accepted_operation,)).fetchone()
            assert row is not None and row['route_id'] == r['route_id']
            with sqlite3.connect('file:' + str(base/'native.db') + '?mode=ro', uri=True) as reopened:
                retained = [json.loads(v[0]) for v in reopened.execute('SELECT data FROM mimi_orchestration_tasks')]
            assert sum(task.get('ui26_turn_ref') == accepted_reference for task in retained) == 1
            with pytest.raises(Exception):await asyncio.to_thread(ctx['run_kwargs']['ui26_native_binding'].validate)
        finally:
            api._api_request_profile.reset(token)
            await server.close()
            if 'lineage_server' in locals():await lineage_server.close()
            store.close();db.close()


def test_exact_composition_and_unknown_source_refusal(tmp_path):
    from deploy.mimi_cli.ui26_host import prepare_native_sources
    from deploy.hermes.patch_hermes_ui26_native_turn import patched_source
    paths=prepare_native_sources(ROOT)
    for name in paths:
        target=tmp_path/name;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((Path(ROOT)/name).read_bytes())
    (tmp_path/'.ui26-isolated-native').write_text('isolated fixture')
    before={p:p.read_bytes() for p in tmp_path.rglob('*.py')}
    assert prepare_native_sources(tmp_path)==paths
    assert before=={p:p.read_bytes() for p in tmp_path.rglob('*.py')}
    api=tmp_path/'gateway/platforms/api_server.py'
    api.write_text(api.read_text()+'\n# unknown source modification\n')
    before={p:p.read_bytes() for p in tmp_path.rglob('*.py')}
    with pytest.raises(ValueError,match='unknown_native_api_source'):
        prepare_native_sources(tmp_path)
    assert before=={p:p.read_bytes() for p in tmp_path.rglob('*.py')}


def test_installed_finite_native_composition(tmp_path):
    import subprocess
    from deploy.mimi_cli.payload import payload
    from deploy.mimi_cli.ui26_host import prepare_native_sources
    installed=tmp_path/'installed'
    for path,data in payload(installed,'synthetic').items():
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    source=tmp_path/'native-copy'
    for name in prepare_native_sources(ROOT):
        path=source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((Path(ROOT)/name).read_bytes())
    (source/'.ui26-isolated-native').write_text('isolated synthetic source')
    script=r'''
import sys
from pathlib import Path
app,source=map(Path,sys.argv[1:])
sys.path[:0]=[str(app),str(app/'core')]
import deploy.mimi_cli.ui26_host as host
assert Path(host.__file__).is_relative_to(app)
host.prepare_native_sources(source)
original={p:p.read_bytes() for p in source.rglob('*.py')}
host.prepare_native_sources(source)
assert original=={p:p.read_bytes() for p in source.rglob('*.py')}
path=source/'gateway/platforms/api_server.py'
path.write_text(path.read_text()+'\n# unknown source\n')
original={p:p.read_bytes() for p in source.rglob('*.py')}
try:host.prepare_native_sources(source)
except ValueError as exc:assert str(exc)=='unknown_native_api_source'
else:raise AssertionError('unknown source accepted')
assert original=={p:p.read_bytes() for p in source.rglob('*.py')}
'''
    result=subprocess.run([sys.executable,'-I','-c',script,str(installed/'app'),str(source)],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
