"""Pinned native persistence + Session SSE producer, real temporary SQLite.

The native functions are compiled directly from pinned source copies. The agent
harness supplies external model output; no row IDs or histories are invented.
"""
from __future__ import annotations
import ast
import asyncio
from contextlib import suppress, nullcontext
from contextvars import ContextVar
import itertools
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace, ModuleType
from typing import Any, Dict, Optional, Tuple
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT/'.local/hermes-identity'
RUNTIME = SOURCE/'runtime'
# All upstream environment/config access is scoped to an empty temporary home.
HOME = tempfile.TemporaryDirectory(prefix='u01-native-home-', dir='/tmp')
os.environ['HERMES_HOME'] = HOME.name
sys.path[:0] = [str(RUNTIME),str(ROOT/'.local/backend/deploy/hermes')]
# Only the literal recovery constants are needed by native display classification.
# Load their original AST assignments without importing the provider conversation loop.
_loop = ModuleType('agent.conversation_loop')
_constant_names = {'_CODEX_ACK_CONTINUATION_NUDGE','_CODEX_INCOMPLETE_NUDGE','_DEGENERATE_FINAL_NUDGE',
    '_DROPPED_TOOLCALL_NUDGE_CONTENT','_EMPTY_TOOL_RESPONSE_NUDGE','_LENGTH_CONTINUATION_DROPPED_TOOLS_PREFIX',
    '_LENGTH_CONTINUATION_NETWORK_STUB','_LENGTH_CONTINUATION_OUTPUT_LIMIT'}
for _node in ast.parse((RUNTIME/'agent/conversation_loop.py').read_text()).body:
    if isinstance(_node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in _constant_names for t in _node.targets):
        exec(compile(ast.Module(body=[_node],type_ignores=[]),'<pinned-native-constants>','exec'),_loop.__dict__)
sys.modules[_loop.__name__]=_loop
import ui26_message_identity as identity
from hermes_state import SessionDB
from agent.session_persistence import SessionPersistenceMixin
from agent.context_compressor import _DB_PERSISTED_MARKER
from agent.message_metadata import append_message, stamp_message_timestamp
from agent.message_content import flatten_message_text
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient


def selected(source, names, namespace):
    """Select original AST nodes, stripping only API decorators for direct calls."""
    found = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and node.name in names:
            node.decorator_list=[]
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                node.returns=None
                for arg in [*node.args.posonlyargs,*node.args.args,*node.args.kwonlyargs]:arg.annotation=None
            found[node.name]=node
    if set(found)!=set(names):raise AssertionError((names,found.keys()))
    module=ast.fix_missing_locations(ast.Module(body=list(found.values()),type_ignores=[]))
    exec(compile(module,'<selected-pinned-native>','exec'),namespace)
    return namespace


API = (ROOT.parent/'sources/hermes-api_server.py').read_text()
FINAL = (SOURCE/'turn_finalizer.py').read_text()
PATCHED = identity.patched_sources({'gateway/platforms/api_server.py':API,'agent/turn_finalizer.py':FINAL,'agent/turn_context.py':(RUNTIME/'agent/turn_context.py').read_text()})
RUNS = selected((ROOT.parent/'sources/hermes-api_server_runs.py').read_text(),
    {'terminal_run_status','_set_run_status','_submit_api_worker'},dict(time=time,threading=threading,_API_WORKER_LOCK=threading.Lock(),_API_WORKER_LIVE=0,TERMINAL_STATUSES={'completed','failed','cancelled'},logger=logging.getLogger(__name__)))


def functions(patched):
    ns=dict(asyncio=asyncio,json=json,uuid=uuid,time=time,suppress=suppress,web=web,
        Any=Any,Dict=Dict,Optional=Optional,Tuple=Tuple,CHAT_COMPLETIONS_SSE_KEEPALIVE_SECONDS=30,
        _api_runs=SimpleNamespace(**RUNS),logger=logging.getLogger(__name__),nullcontext=nullcontext,
        _api_request_profile=ContextVar('test_api_profile',default=None),_api_request_browser_control_principal=ContextVar('test_browser_principal',default=''),
        _api_request_browser_control_transport_family=ContextVar('test_browser_transport',default=''),_api_agent_request_reservation=ContextVar('test_admission',default=None),
        _TURN_PROCESS_EPOCHS={},_TURN_PROCESS_EPOCH_LOCK=threading.Lock(),_TURN_PROCESS_EPOCH_COUNTER=itertools.count(1))
    # The compaction display projection is loaded from its actual native module.
    names={'_SessionEventQueue','_sse_frame','_project_client_message','_message_response',
           '_handle_session_chat_stream','_finish_turn_result','_handle_session_messages','_resolve_media_to_data_urls','_redact_api_error_text',
           '_run_agent','_bind_api_server_session','_profile_scope','_activate_admitted_request','_publish_turn_process_ownership',
           '_clear_turn_process_ownership','_ProviderAuthResolutionError','_conversation_history_for_session'}
    from agent.redact import redact_sensitive_text
    ns['redact_sensitive_text']=redact_sensitive_text
    return selected(PATCHED['gateway/platforms/api_server.py'] if patched else API,names,ns)


FIN = selected(PATCHED['agent/turn_finalizer.py'],{'_close_transcript_tail','_assistant_row_missing_visible_text'},
    dict(append_message=append_message,stamp_message_timestamp=stamp_message_timestamp,
         flatten_message_text=flatten_message_text,_DB_PERSISTED_MARKER=_DB_PERSISTED_MARKER))


STAGE=selected(PATCHED['agent/turn_context.py'],{'_stage_turn_user_message'},dict(stamp_message_timestamp=stamp_message_timestamp))


class ModelAgent(SessionPersistenceMixin):
    """Only model output is supplied; SQLite and flush/row identity are native."""
    def __init__(self, db, sid):
        self._session_db=db;self.session_id=sid;self._session_db_created=True
        self._last_flushed_db_idx=0;self._session_persist_lock=threading.RLock()
        self._persist_user_message_idx=0;self._delta=None;self._model_content='same';self._prepend_tool=True

    def finish_model_output(self, content, *, prepend_tool=False, user_message='same', conversation_history=None):
        messages=list(conversation_history or [])
        user,_=STAGE['_stage_turn_user_message'](self,user_message,None,None,None,None,None)
        append_message(messages,user)
        self._persist_user_message_idx=len(messages)-1
        if prepend_tool:
            messages.extend([{'role':'assistant','content':'same','tool_calls':[{'id':'t','type':'function','function':{'name':'fixture','arguments':'{}'}}]},
                             {'role':'tool','tool_call_id':'t','content':'same'}])
        final={'role':'assistant','content':content}
        messages.append(final)
        # Native finalizer declares its closing row; persistence returns its real ID.
        FIN['_close_transcript_tail'](self,messages,content,False,False)
        self._flush_messages_to_session_db(messages,conversation_history)
        return {'session_id':self.session_id,'final_response':content,'messages':messages,'completed':True}

    def run_conversation(self, *, user_message, conversation_history, task_id, **kwargs):
        if self._delta:self._delta('same')
        return self.finish_model_output(self._model_content,prepend_tool=self._prepend_tool,user_message=user_message,conversation_history=conversation_history)


class NativeAdapter:
    def __init__(self,db,patched=True,rotate=False,app_content=None):
        self.db=db;self.patched=patched;self.rotate=rotate;self.app_content=app_content;self.functions=functions(patched)
        self._run_owners={};self._run_statuses={};self._active_run_agents={};self._run_idempotency_ids=set()
        self._model_name='external-model-fixture';self.agent=None;self._inflight_agent_runs=0;self._shutdown_interruptible_agents={}
    def _concurrency_limited_response(self):return None
    async def _prepare_session_chat(self,request):
        body=await request.json();sid=request.match_info['session_id']
        return dict(gateway_session_key=sid,session_id=sid,user_message=body['message'],body=body,
                    runtime_request={},lock_active=False,run_kwargs={'session_id':sid,'user_message':body['message']}),None
    async def _stream_through_live_bot_chat(self,*args):return None
    def _sanitize_runtime_metadata(self,**kwargs):return {}
    def _run_idempotency_scope(self,request):return 'isolated-test-profile'
    def _set_run_status(self,*args,**kwargs):return RUNS['_set_run_status'](self,*args,**kwargs)
    def _session_headers(self,*args):return {}
    def _track_background_task(self,task):pass
    def _release_run_owner_if_forgotten(self,*args):pass
    async def _conversation_history_for_session(self,sid):return await self.functions['_conversation_history_for_session'](self,sid)
    def _turn_transcript_messages(self,history,user,result):return result['messages']
    def _effective_turn_runtime(self,*args):return {}
    async def _ensure_session_db_async(self):return self.db
    async def _get_existing_session_or_404(self,sid):return self.db.get_session(sid),None
    def _message_response(self,message):return self.functions['_message_response'](message)
    def _create_agent(self, *, session_id, stream_delta_callback=None, **kwargs):
        # This is the model-I/O seam. Native _run_agent owns binding and finishing.
        if self.rotate:
            self.db.try_acquire_compression_lock(session_id, 'identity-test')
            self.db.publish_compression_child(parent_session_id=session_id,child_session_id='rotated',source='api_server',messages=[{'role':'user','content':'native compression handoff'}],model='external-model-fixture',compression_lock_holder='identity-test')
            session_id='rotated'
        self.agent=ModelAgent(self.db,session_id)
        self.agent._delta=stream_delta_callback;self.agent._model_content=self.app_content or 'same';self.agent._prepend_tool=self.app_content is None
        return self.agent
    def _profile_scope(self,profile):return self.functions['_profile_scope'](profile)
    def _bind_api_server_session(self,**kwargs):return self.functions['_bind_api_server_session'](**kwargs)
    def _activate_admitted_request(self):return self.functions['_activate_admitted_request'](self)
    def _finish_turn_result(self,*args,**kwargs):return self.functions['_finish_turn_result'](self,*args,**kwargs)
    async def _run_agent(self,**kwargs):return await self.functions['_run_agent'](self,**kwargs)
    async def stream(self,request):return await self.functions['_handle_session_chat_stream'](self,request)
    async def history(self,request):return await self.functions['_handle_session_messages'](self,request)


class IdentityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='u01-native-db-',dir='/tmp')
        self.db=SessionDB(Path(self.tmp.name)/'state.db')
        self.db.create_session('original',source='api_server',model='external-model-fixture')
    async def asyncTearDown(self):
        self.db.close();self.tmp.cleanup()
    async def run_native(self,patched=True,rotate=False,app_content=None,request_sid='original'):
        adapter=NativeAdapter(self.db,patched,rotate,app_content)
        app=web.Application();app.router.add_post('/api/sessions/{session_id}/chat/stream',adapter.stream)
        app.router.add_get('/api/sessions/{session_id}/messages',adapter.history)
        client=TestClient(TestServer(app));await client.start_server()
        sys.path[:0]=[str(ROOT),str(ROOT.parent/'I0'),str(ROOT/'.local/backend')]
        from server.app import Request
        from server.features.target_role.feature import ChatService
        from server.features.target_role.hermes import HermesClient
        auth=dict(authenticated=True,principal='alice',profile='default',allowed_sessions=['original','rotated'])
        native_client=HermesClient(str(client.make_url('')).rstrip('/'))
        service=ChatService({'hermes':native_client})
        try:
            def forwarded():
                request=Request('POST','/api/features/target_role/sessions/'+request_sid+'/chat/stream',{}, {},{'message':'same'},auth=auth)
                response=service.chat(request,request_sid)
                return b''.join(response.body).decode()
            adapter.before_history=await asyncio.to_thread(service.history,Request('GET','',{}, {},None,auth=auth),request_sid)
            wire=await asyncio.to_thread(forwarded)
            history=await asyncio.to_thread(service.history,Request('GET','',{}, {},None,auth=auth),request_sid)
        finally:await client.close()
        events=[]
        for frame in wire.split('\n\n'):
            if not frame:continue
            lines=frame.splitlines();events.append({'name':lines[0][7:],'payload':json.loads(lines[1][6:])})
        return adapter,wire,events,history

    async def test_original_failed_assertion_and_patched_native_identity(self):
        _,_,events,history=await self.run_native(False)
        completed=next(e['payload'] for e in events if e['name']=='assistant.completed')
        wire_id=completed['message_id'];actual_id=self.db._read_one('SELECT id FROM messages WHERE id=?',(self.last_id(),))['id']
        self.assertTrue(wire_id.startswith('msg_'));self.assertNotEqual(str(actual_id),wire_id)
        with self.assertRaises(AssertionError) as original_failure:
            self.assertIn(wire_id,{str(row['id']) for row in history['data']})
        self.assertIsNone(completed.get('native_message_identity'))
        self.write('original-repro.json',dict(wire_id=wire_id,history=history,assertion='displayed SSE ID must be native history member',actual_assertion=str(original_failure.exception),status='FAIL'))
        # Same real DB includes indistinguishable text and tool rows from the old run.
        adapter,wire,events,history=await self.run_native(True)
        completed=next(e['payload'] for e in events if e['name']=='assistant.completed')
        link=completed['native_message_identity']
        self.assertEqual(link['message_id'],adapter.agent._ui26_final_message['_row_id'])
        self.assertNotEqual(str(link['message_id']),completed['message_id'])
        self.assertEqual(link['native_identity'],'verified')
        self.assertEqual(adapter._run_statuses[link['run_id']]['native_message_identity'],link)
        row=next(row for row in history['data'] if row['id']==link['message_id'])
        self.assertEqual(row['native_message_identity'],link)
        self.assertEqual(completed['native_user_message_identity']['message_id'],adapter.agent._ui26_user_message['_row_id'])
        # Reopen native SQLite: identity is in the saved row, not in a side store.
        self.db.close();self.db=SessionDB(Path(self.tmp.name)/'state.db')
        native_row=next(r for r in self.db.get_messages('original') if r['id']==link['message_id'])
        self.assertEqual(identity.project_identity(native_row)['native_message_identity'],link)
        self.write('native-success.json',dict(wire=wire,events=events,history=history,run=adapter._run_statuses[link['run_id']],link=link))
        await self.consume_and_verify('native-success.json')

    async def consume_and_verify(self, name):
        path=Path(os.environ.get('U01_EVIDENCE_DIR',str(ROOT/'tests/features/target_role/evidence/repair-attempt3')))/name
        process=await asyncio.create_subprocess_exec('node',str(ROOT/'tests/features/target_role/native-consume.mjs'),str(path),
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
        stdout,_=await process.communicate()
        self.assertEqual(process.returncode,0,stdout.decode())
        projected=json.loads(Path(str(path)+'.projection.json').read_text())['displayed']
        sys.path.insert(0,str(ROOT.parent/'U25/.local/backend/core'))
        from assisthub_core.store import Store
        from assisthub_core.chat_feedback import HermesMessageAuthorizer,ChatFeedbackService,FeedbackError
        db=self.db
        native=functions(True)
        class NativeHistoryPort:
            def request(self,service,path):
                from urllib.parse import urlsplit,parse_qs
                u=urlsplit(path);sid=u.path.split('/')[3];query=parse_qs(u.query)
                # Exact native API history function, with actual SessionDB storage.
                adapter=NativeAdapter(db)
                request=SimpleNamespace(match_info={'session_id':sid},query={k:v[0] for k,v in query.items()})
                response=asyncio.run(native['_handle_session_messages'](adapter,request))
                return json.loads(response.body)
        store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs')
        schema=ROOT.parent/'U25/.local/backend/core/assisthub_core/ui26_schema_chat_feedback.sql'
        store.conn.executescript(schema.read_text())
        auth=dict(authenticated=True,principal='alice',profile='default',allowed_sessions=['original','rotated'])
        feedback=ChatFeedbackService(store,HermesMessageAuthorizer(NativeHistoryPort()))
        # Original U09 reader consumes the canonical native user row as well.
        spec=importlib.util.spec_from_file_location('adapters.multimodal.native_u09_materials',ROOT.parent/'U09/.local/backend/adapters/multimodal/ui26_materials.py')
        materials=importlib.util.module_from_spec(spec);spec.loader.exec_module(materials)
        native_user=json.loads(path.read_text())['run']['native_user_message_identity']
        reader=materials.HermesMessageReader(lambda method,path:NativeHistoryPort().request('hermes',path))
        user=await asyncio.to_thread(reader,native_user['session_id'],native_user['message_id'])
        self.assertEqual(user['role'],'user');self.assertEqual(user['id'],native_user['message_id'])
        self.assertEqual(user['content'],'same')
        self.write(name+'.u09.json',dict(message_id=user['id'],session_id=user['session_id'],role=user['role'],source='actual U09 HermesMessageReader -> pinned native API -> real SQLite'))
        try:
            sid=projected['session_id'];mid=str(projected['message_id'])
            with self.assertRaises(FeedbackError) as denied:
                await asyncio.to_thread(feedback.set_chat_feedback,auth,sid,projected['stream_message_id'],'up','original-wire-id',0)
            self.assertEqual(denied.exception.code,'assistant_message_not_found')
            saved=await asyncio.to_thread(feedback.set_chat_feedback,auth,sid,mid,'up','actual-projected-id',0)
            self.assertTrue(saved['applied']);self.assertEqual(saved['feedback']['message_id'],mid)
            store.close();store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs')
            feedback=ChatFeedbackService(store,HermesMessageAuthorizer(NativeHistoryPort()))
            read=await asyncio.to_thread(feedback.get_chat_feedback,auth,sid,[mid])
            self.assertEqual(read['feedback'][0]['rating'],'up')
            self.write(name+'.u25.json',dict(projected=projected,saved=saved,reopened=read,command_stdout=stdout.decode(),wire_rejected=denied.exception.code))
            if name=='native-app.json':
                spec=importlib.util.spec_from_file_location('native_u13_blocks',ROOT.parent/'U13/.local/backend/deploy/hermes/ui26_blocks.py')
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                store.conn.executescript((ROOT.parent/'U13/.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
                blocks=module.CoreBlockRepository(store,module.NativeRenderer(ROOT.parent/'U13/web/shared/genui/validate.mjs'),HermesMessageAuthorizer(NativeHistoryPort()))
                notifications=json.loads(Path(str(path)+'.projection.json').read_text())['notifications']
                for notification in notifications:
                    if notification['name']=='chat:event':event=notification['p']
                    elif notification['name']=='chat:identity':event={'name':'chat:identity','payload':notification['p']}
                    else:continue
                    await asyncio.to_thread(blocks.observe,event,auth)
                record=await asyncio.to_thread(blocks.control,dict(session_id=sid,message_id=mid,block_id='ui_0',name='h',value=4,expected_version=0),auth)
                self.assertEqual(record['blocks'][0]['state']['h'],4)
                self.assertEqual(record['blocks'][0]['state_revision'],1)
                self.write('native-app.u13.json',record)

        finally:store.close()

    def last_id(self):return self.db._read_one('SELECT max(id) AS id FROM messages')['id']
    def write(self,name,payload):
        out=Path(os.environ.get('U01_EVIDENCE_DIR',str(ROOT/'tests/features/target_role/evidence/repair-attempt3')));out.mkdir(parents=True,exist_ok=True)
        (out/name).write_text(json.dumps(payload,indent=2))

    async def test_rotation_and_wrong_row_identity_fail_closed(self):
        adapter,wire,events,history=await self.run_native(True,True)
        link=next(e['payload']['native_message_identity'] for e in events if e['name']=='assistant.completed')
        self.assertEqual(link['session_id'],'rotated');self.assertEqual(link['origin_session_id'],'original')
        self.assertEqual(history['session_id'],'rotated')
        self.assertIn(link['message_id'],[m['id'] for m in history['data']])
        second,wire2,events2,history2=await self.run_native(True,request_sid='rotated')
        link2=next(e['payload']['native_message_identity'] for e in events2 if e['name']=='assistant.completed')
        self.assertEqual(link2['origin_session_id'],'rotated')
        self.assertNotEqual(link2['message_id'],link['message_id'])
        self.write('native-rotation.json',dict(wire=wire,events=events,history=history,run=adapter._run_statuses[link['run_id']],link=link,
            next=dict(wire=wire2,events=events2,history=history2,run=second._run_statuses[link2['run_id']],link=link2)))
        await self.consume_and_verify('native-rotation.json')
        # A foreign-session row ID, even with a durable marker, proves nothing.
        adapter.agent.session_id='foreign'
        self.assertEqual(identity.saved_identity(adapter.agent),{})
        adapter.agent.session_id='rotated';adapter.agent._ui26_final_message.pop(_DB_PERSISTED_MARKER,None)
        self.assertNotIn('assistant',identity.saved_identity(adapter.agent))

    def test_real_sqlite_failure_never_publishes_identity(self):
        self.db._execute_write(lambda conn:conn.execute("CREATE TRIGGER identity_disk_failure BEFORE INSERT ON messages BEGIN SELECT RAISE(FAIL,'test disk failure'); END"))
        agent=ModelAgent(self.db,'original')
        identity.bind_turn(agent,origin_session_id='original',run_id='failed-run',stream_message_id='failed-wire')
        agent.finish_model_output('same')
        self.assertEqual(identity.saved_identity(agent),{})
        self.assertEqual(self.db.get_messages('original'),[])
        self.assertNotIn('_row_id',agent._ui26_final_message)

    async def test_native_app_identity_evidence(self):
        content='before\n```mimi-ui\n<Card><Slider name="h" value="2"/><Actions><Button turn="Read {h} hours">Continue</Button></Actions><App><p>saved native App</p><script>parent.postMessage({u01identity:"started"},"*")</script></App></Card>\n```\nafter'
        adapter,wire,events,history=await self.run_native(True,app_content=content)
        link=next(e['payload']['native_message_identity'] for e in events if e['name']=='assistant.completed')
        self.write('native-app.json',dict(wire=wire,events=events,history=history,before_history=adapter.before_history,run=adapter._run_statuses[link['run_id']],link=link))
        await self.consume_and_verify('native-app.json')

    def test_patches_are_idempotent_atomic_and_other_owner_sources_disjoint(self):
        self.assertEqual(identity.patched_sources(PATCHED),PATCHED)
        broken={'gateway/platforms/api_server.py':API.replace('output=final_response, usage=usage,','changed_anchor'), 'agent/turn_finalizer.py':FINAL,'agent/turn_context.py':(RUNTIME/'agent/turn_context.py').read_text()}
        with self.assertRaises(ValueError):identity.patched_sources(broken)
        self.assertNotIn(identity.MARK,broken['agent/turn_finalizer.py'])
        # U05 turn_context edits and this additive user-object callback commute; U11 Runs edits are disjoint.
        self.assertEqual(set(PATCHED),{'gateway/platforms/api_server.py','agent/turn_finalizer.py','agent/turn_context.py'})
        def load(name,path):
            spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
        u05=load('u01_test_u05_patch',ROOT.parent/'U05/.local/backend/deploy/hermes/patch_hermes_memory_prompt.py')
        u11=load('u01_test_u11_patch',ROOT.parent/'U11/.local/backend/deploy/hermes/patch_hermes_approval.py')
        memory=u05.patched_source((RUNTIME/'agent/turn_context.py').read_text())
        approval=u11.patch_native_runs_source((ROOT.parent/'sources/hermes-api_server_runs.py').read_text())
        self.assertEqual(u05.patched_source(memory),memory)
        self.assertEqual(u11.patch_native_runs_source(approval),approval)
        before=identity.patched_sources({'gateway/platforms/api_server.py':API,'agent/turn_finalizer.py':FINAL,'agent/turn_context.py':memory})
        after={**PATCHED,'agent/turn_context.py':u05.patched_source(PATCHED['agent/turn_context.py'])}
        self.assertEqual(before,after)
        self.assertEqual(identity.patched_sources({**before,'gateway/platforms/api_server_runs.py':approval}),before)



if __name__=='__main__':unittest.main()
