"""Actual parsed U01 -> current U13/Core, pinned native persistence, U14 next turn.

Model output and the unavailable peer-DM retry dependency are explicit test ports;
no provider/auth startup or external send is represented by these checks.
"""
import asyncio
import ast
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(os.environ.get('U01_EVIDENCE_DIR',str(ROOT/'tests/features/target_role/evidence/repair-attempt4')))
sys.path[:0]=[str(ROOT),str(ROOT.parent/'I0'),str(ROOT/'.local/backend'),str(ROOT.parent/'U26/.local/backend'),str(ROOT.parent/'U25/.local/backend/core')]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
native=load('u01_a4_native',ROOT/'.local/backend/tests/ui26/target_role/test_message_identity.py')
blocks_mod=load('u01_a4_blocks',ROOT.parent/'U13/.local/backend/deploy/hermes/ui26_blocks.py')
actions=load('u01_a4_actions',ROOT.parent/'U14/.local/backend/deploy/hermes/ui26_actions.py')
u26=load('u01_a4_u26',ROOT.parent/'U26/server/features/gu_injection/feature.py')
from assisthub_core.store import Store
from assisthub_core.chat_feedback import HermesMessageAuthorizer
from server.app import App,Request
from server.features.target_role.feature import ChatService,SessionProxy,TrustedObservation
from server.features.target_role.hermes import HermesClient
from aiohttp import web
from aiohttp.test_utils import TestClient,TestServer

CONTENT='before\n```mimi-ui\n<Card><Slider name="h" value="2"/><Actions><Button turn="Read {h} hours">Continue</Button></Actions></Card>\n```\nafter'

class NativeAdapter(native.NativeAdapter):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.posts=[];self.result_flags={}
        # Same native handler AST. Only a missing peer retry module is supplied
        # as a fixture; this suite does not exercise its retry policy.
        tree=ast.parse(native.PATCHED['gateway/platforms/api_server.py'])
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.AsyncFunctionDef) and n.name=='_handle_session_chat')
        node.decorator_list=[]
        node.body=[n for n in node.body if not (isinstance(n,ast.ImportFrom) and n.module=='tools.bot_failure_reasons')]
        ns={**self.functions,'RETRY_NONE':'none','result_retry_action':lambda result:'none'}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'<native-sync-missing-retry-policy-fixture>','exec'),ns)
        self.functions['_handle_session_chat']=ns['_handle_session_chat']
        native.selected(native.API,{'_drain_session_stream_task_on_disconnect'},self.functions)
    async def _drain_session_stream_task_on_disconnect(self,*args,**kwargs):return await self.functions['_drain_session_stream_task_on_disconnect'](self,*args,**kwargs)
    async def _answer_through_live_bot_chat(self,ctx):return None
    async def _prepare_session_chat(self,request):
        ctx,err=await super()._prepare_session_chat(request)
        self.posts.append({'path':request.path,'body':ctx['body']})
        return ctx,err
    async def sync(self,request):return await self.functions['_handle_session_chat'](self,request)
    def _create_agent(self,**kwargs):
        agent=super()._create_agent(**kwargs);original=agent.run_conversation
        def run(**kw):return {**original(**kw),**self.result_flags}
        agent.run_conversation=run;return agent

class ObservationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='u01-a4-',dir='/tmp');self.path=Path(self.tmp.name)
        self.db=native.SessionDB(self.path/'native.sqlite');self.db.create_session('original',source='api_server',model='fixed-model-port')
        self.adapter=NativeAdapter(self.db,app_content=CONTENT)
        app=web.Application();app.router.add_post('/api/sessions/{session_id}/chat/stream',self.adapter.stream)
        app.router.add_post('/api/sessions/{session_id}/chat',self.adapter.sync)
        app.router.add_get('/api/sessions/{session_id}/messages',self.adapter.history)
        self.client=TestClient(TestServer(app));await self.client.start_server()
        self.hermes=HermesClient(str(self.client.make_url('')).rstrip('/'))
        self.auth=dict(authenticated=True,principal='alice',profile='default',allowed_sessions=['original'])
        self.store=Store(self.path/'core.sqlite',self.path/'blobs')
        for owner,schema in [('U13','gu_renderer'),('U14','gu_actions')]:
            self.store.conn.executescript((ROOT.parent/owner/'.local/backend/core/assisthub_core'/('ui26_schema_'+schema+'.sql')).read_text())
        hermes=self.hermes
        class History:
            def request(self,service,path):return hermes.open('GET',path)
        self.blocks=blocks_mod.CoreBlockRepository(self.store,blocks_mod.NativeRenderer(ROOT.parent/'U13/web/shared/genui/validate.mjs'),HermesMessageAuthorizer(History()))
        self.host=App(root=ROOT.parent/'I0',services={})
        u26.register(self.host)
        # Actual U26 provider path, with fixed declared capability and allowlist.
        self.host.services['gu_injection'].capability_provider=lambda identity,sid:{'supports_ui':True,'catalog_version':self.host.services['gu_injection'].bundle['catalog_version']}
        self.service=ChatService({'hermes':self.hermes},self.host)
        self.observations=[]
        def observe(event,*,identity):
            self.observations.append(event)
            return self.blocks.observe(event,identity=identity)
        self.observe=observe
    async def asyncTearDown(self):
        await self.client.close();self.store.close();self.db.close();self.tmp.cleanup()
    async def send(self,observe=True,check_boundary=False):
        self.service.config['observe_session_event']=self.observe if observe else None
        request=Request('POST','',{}, {},{'message':'fixed native output'},auth=self.auth)
        def send():
            chunks=[];frame=b''
            for line in self.service.chat(request,'original').body:
                if check_boundary and not line.strip() and frame.startswith(b'event: assistant.completed'):
                    rows=self.blocks.history('original',self.auth)
                    self.assertTrue(rows,'Core row exists BEFORE completed separator reaches browser')
                    self.assertEqual(rows[-1]['native_identity'],'verified')
                chunks.append(line)
                frame=b'' if not line.strip() else frame+line
            return b''.join(chunks).decode()
        return await asyncio.to_thread(send)
    async def history(self):return await asyncio.to_thread(self.blocks.history,'original',self.auth)
    def evidence(self,name,value):
        OUT.mkdir(parents=True,exist_ok=True);(OUT/name).write_text(json.dumps(value,indent=2))
    async def test_original_empty_repository_then_native_completion_control_and_u14_next_turn(self):
        wire=await self.send(False)
        with self.assertRaises(AssertionError) as original:
            self.assertTrue(await self.history(),'completed native stream must have durable U13 records')
        self.evidence('original-observation-repro.json',{'assertion':str(original.exception),'status':'FAIL','records':await self.history(),'wire':wire})
        wire=await self.send(check_boundary=True)
        rows=await self.history();self.assertEqual(len(rows),1)
        row=rows[0];self.assertEqual(row['terminal'],'completed');self.assertTrue(row['blocks'][0]['actions_enabled'])
        self.assertFalse(row['message_id'].startswith('msg_'))
        self.assertEqual(row['message_id'],str(self.adapter.agent._ui26_final_message['_row_id']))
        # Repository is updated before the native frame separator reaches consumers.
        completed=next(e for e in self.observations if e['name']=='assistant.completed')
        self.assertEqual(completed['payload']['native_message_id'],row['message_id'])
        updated=await asyncio.to_thread(self.blocks.control,dict(session_id='original',message_id=row['message_id'],block_id='ui_0',name='h',value=4,expected_version=0),self.auth)
        block=updated['blocks'][0];key=next(k for k,a in block['actions'].items() if 'turn' in a)
        service=actions.CoreActionService(self.store,self.blocks,actions.NativeSessionSender(self.service.authenticated_request))
        payload=dict(kind='turn',session_id='original',message_id=row['message_id'],block_id='ui_0',state_revision=1,action_key=key,request_key='original-next-turn')
        receipt=await asyncio.to_thread(service.submit,payload,self.auth)
        self.assertEqual(receipt['status'],'accepted',receipt)
        self.assertEqual((await asyncio.to_thread(service.submit,payload,self.auth))['status'],'accepted')
        rows=await self.history();self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['message_id'],rows[1]['message_id']);self.assertEqual(rows[1]['terminal'],'completed')
        self.assertTrue(rows[1]['blocks'][0]['actions_enabled']);self.assertEqual(len(self.adapter.posts),3)
        outbound=self.adapter.posts[-1];self.assertEqual(outbound['path'],'/api/sessions/original/chat')
        self.assertIn('Read 4 hours',outbound['body']['message']);self.assertIn('"h":4',outbound['body']['message'])
        self.assertIn('[mimi-ui capabilities]',outbound['body']['instructions'])
        # Real Core close/reopen, with the unchanged native-history authorizer.
        self.store.close();self.store=Store(self.path/'core.sqlite',self.path/'blobs')
        reopened=blocks_mod.CoreBlockRepository(self.store,self.blocks.renderer,self.blocks.message_authorizer)
        saved=await asyncio.to_thread(reopened.history,'original',self.auth)
        self.assertEqual(saved[0]['blocks'][0]['state']['h'],4);self.assertEqual(len(saved),2)
        self.evidence('native-observation-u14.json',{'evidence_level':'actual pinned native SessionDB/handlers, real U13 renderer/Core SQL and U14 action; fixed model and missing retry-policy dependency ports','records':saved,'receipt':receipt,'posts':self.adapter.posts,'observations':self.observations})
    async def test_failed_and_interrupted_native_results_are_durable_inert(self):
        for flags,status in [({'failed':True,'error':'fixed model failure'},'failed'),({'interrupted':True},'cancelled')]:
            self.adapter.result_flags=flags
            await self.send();rows=await self.history();row=rows[-1]
            self.assertEqual(row['terminal'],status);self.assertFalse(row['blocks'][0]['actions_enabled'])
        result=await asyncio.to_thread(self.service.authenticated_request,'POST','/api/sessions/original/chat',{'message':'failed next turn'},identity=self.auth)
        self.assertEqual(result['native_message_identity']['run_status'],'cancelled')
        self.assertEqual((await self.history())[-1]['terminal'],'cancelled')
        self.assertFalse((await self.history())[-1]['blocks'][0]['actions_enabled'])
        self.evidence('native-failure-observation.json',{'records':await self.history(),'observations':self.observations})
    async def test_stream_close_without_terminal_marks_existing_verified_record_interrupted(self):
        await self.send()
        events=[e for e in self.observations if e['name'] not in ('run.completed','done')]
        # Actual native events from real saved rows, with only transport cut short.
        separate=blocks_mod.CoreBlockRepository(self.store,self.blocks.renderer,self.blocks.message_authorizer)
        self.store.conn.execute('DELETE FROM ui26_gu_blocks');self.store.conn.execute('DELETE FROM ui26_gu_messages');self.store.conn.commit()
        stream=b''.join(('event: '+e['name']+'\ndata: '+json.dumps(e['payload'])+'\n\n').encode() for e in events)
        released=[];observer=TrustedObservation(separate.observe,self.auth,'original')
        proxy=SessionProxy(io.BytesIO(stream),self.hermes,'original',None,None,lambda:released.append(True),observer)
        await asyncio.to_thread(lambda:b''.join(proxy));self.assertEqual(released,[True])
        rows=await asyncio.to_thread(separate.history,'original',self.auth)
        self.assertEqual(rows[0]['terminal'],'interrupted');self.assertFalse(rows[0]['blocks'][0]['actions_enabled'])
        self.evidence('truncated-observation.json',{'records':rows})
    async def test_native_rotation_and_second_turn_keep_effective_authoritative_identity(self):
        self.auth['allowed_sessions'].append('rotated');self.adapter.rotate=True
        await self.send()
        records=await asyncio.to_thread(self.blocks.history,'rotated',self.auth)
        self.assertEqual(len(records),1);self.assertEqual(records[0]['terminal'],'completed')
        self.assertEqual(records[0]['origin_session_id'],'original')
        self.assertTrue(records[0]['blocks'][0]['actions_enabled'])
        self.assertEqual(await self.history(),[])
        self.adapter.rotate=False
        result=await asyncio.to_thread(self.service.authenticated_request,'POST','/api/sessions/rotated/chat',{'message':'next through effective alias'},identity=self.auth)
        self.assertEqual(result['native_message_identity']['origin_session_id'],'rotated')
        records=await asyncio.to_thread(self.blocks.history,'rotated',self.auth)
        self.assertEqual(len(records),2);self.assertNotEqual(records[0]['message_id'],records[1]['message_id'])
        self.assertEqual(records[1]['terminal'],'completed')
        self.evidence('native-rotation-observation.json',{'records':records,'observations':self.observations})

    async def test_observer_error_closes_upstream_releases_lock_and_never_guesses_identity(self):
        def bad(event,*,identity):raise RuntimeError('fixed observer failure')
        self.service.config['observe_session_event']=bad
        request=Request('POST','',{}, {},{'message':'fixed'},auth=self.auth)
        with self.assertRaisesRegex(RuntimeError,'fixed observer failure'):
            await asyncio.to_thread(lambda:b''.join(self.service.chat(request,'original').body))
        self.assertEqual(self.service.locks,set());self.assertEqual(await self.history(),[])
        # Missing native proof cannot turn a wire ID into a durable Core record.
        event={'session_id':'original','run_id':'unproven','message_id':'msg_wire','content':CONTENT}
        observer=TrustedObservation(self.blocks.observe,self.auth,'original')
        await asyncio.to_thread(observer.publish,'assistant.completed',event)
        await asyncio.to_thread(observer.publish,'run.completed',event)
        self.assertEqual(await self.history(),[])

if __name__=='__main__':unittest.main()
