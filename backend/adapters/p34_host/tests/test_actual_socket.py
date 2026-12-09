"""Same host acceptance cases using real Core AF_UNIX, never external sockets."""
import importlib.util
import os
from pathlib import Path
import socket
import tempfile
import asyncio
import threading
import unittest
from unittest.mock import patch
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from adapters.p34_host.ingress import IngressBridge
from adapters.p34_host.tests import test_host as fixture_module  # absolute: discover -s runs this dir as top level


class ActualHostSocketTests(fixture_module.HostTests):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.server=CoreServer(self.root/'core.db',self.root/'blobs',self.root/'core.sock',
            service_scopes={'default':{'owner':'owner','profile':'default','chat':'chat'}},p34_key=b'x'*32)
        self.server.start();self.addCleanup(self.server.stop)
        self.store,self.services=self.server.store,self.server.services
        original=socket.socket.connect
        def connect(peer,address):
            if peer.family!=socket.AF_UNIX:raise AssertionError('external network forbidden')
            return original(peer,address)
        for p in (patch.object(socket.socket,'connect',connect),patch.object(socket,'getaddrinfo',side_effect=AssertionError('DNS forbidden'))):
            p.start();self.addCleanup(p.stop)
        # Inherited tests use /unused; replace only that client's path, not IPC.
        original_init=CoreClient.__init__
        def initialize(client,path,*args,**kwargs):
            original_init(client,self.root/'core.sock' if str(path)=='/unused' else path,*args,**kwargs)
        patcher=patch.object(CoreClient,'__init__',initialize);patcher.start();self.addCleanup(patcher.stop)
        self.bridge=IngressBridge(CoreClient(self.root/'core.sock'),identity={'owner':'owner','chat':'chat','profile':'default','scope':'default'},
            key=b'x'*32,state_dir=self.root/'ingress')
        self.who={'sender_id':'owner','chat_id':'chat','message_id':'event-1','profile':'default','platform':'lark','chat_type':'dm'}

    async def test_cancel_after_p34_check_before_business_transaction_rejects_commit(self):
        from adapters.p34_host.assisthub_p34_host import BoundResearchPort
        from assisthub_core.core_protocol import CoreError
        args={'repo':'org/project'}
        seal=self.envelope('inspect_github',args)
        turn=self.bridge.verify(seal,'inspect_github',args)
        port=BoundResearchPort(self.root/'core.sock',self.bridge,turn)
        created=port.create_research_request('inspect_github',turn.request_key,args)
        eid=created['execution_id']; attempt=port.begin_attempt(eid)
        arrived=threading.Event(); release=threading.Event()
        service=self.services.research['default']; original=service.record_research_result
        def paused(**values):
            # The real P34 _business check has completed; no writer lock held.
            arrived.set()
            if not release.wait(5):raise AssertionError('race test release missing')
            return original(**values)
        result={'execution_id':eid,'status':'ok','claims':[],'sources':[]}
        with patch.object(service,'record_research_result',paused):
            pending=asyncio.create_task(asyncio.to_thread(port.record_research_result,
                eid,attempt['attempt_id'],attempt['generation'],result))
            try:
                self.assertTrue(await asyncio.to_thread(arrived.wait,5))
                await asyncio.to_thread(self.bridge.cancel,self.who)
                self.assertTrue(self.bridge.cancelled(turn.event_key))
            finally:release.set()
            with self.assertRaises(CoreError) as rejected:await pending
        self.assertIn('turn_cancelled',str(rejected.exception))
        with self.store._lock:
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_results WHERE execution_id=?',(eid,)).fetchone()[0],0)
            self.assertNotEqual(self.store.conn.execute('SELECT state FROM research_requests WHERE execution_id=?',(eid,)).fetchone()[0],'complete')
        # Recovery usage survives cancellation; cancellation can't suppress costs.
        port.record_usage_refs(eid,attempt['attempt_id'],attempt['generation'],['usage-after-cancel'])
        self.assertEqual(port.read_research_result(eid)['status'],'unknown')

    @unittest.skipUnless(os.environ.get('HERMES_SOURCE_ROOT'), 'HERMES_SOURCE_ROOT not provided; needs the real Hermes gateway source')
    async def test_configured_factory_and_actual_hermes_session_to_core(self):
        import importlib,sys,json
        source=Path(os.environ['HERMES_SOURCE_ROOT'])
        sys.path.insert(0,str(source));self.addCleanup(lambda:sys.path.remove(str(source)))
        from gateway import session_context
        from tools.mcp_tool_schema import mcp_prefixed_tool_name
        from adapters.p34_host import assisthub_p34_host as factory
        from adapters.public_research.github import GitHubAdapter
        from adapters.public_research.tests.test_research import FakeHTTP,repo
        config=self.root/'host.json';key=self.root/'host.key'
        key.write_bytes(b'x'*32);key.chmod(0o600)
        config.write_text(json.dumps({'identity':self.bridge.identity,'key_file':str(key),
            'state_dir':str(self.root),'document_env':str(self.root/'unopened.env')}));config.chmod(0o600)
        plugin=importlib.import_module('deploy.hermes.plugins.default_ingress')
        with patch.object(factory,'CONFIG_PATH',config),patch.dict(os.environ,ASSISTHUB_CORE_SOCKET=str(self.root/'core.sock')):
            handler=factory.default_research(socket_path=self.root/'core.sock',scope='default',env={}).handler
            handler.github=GitHubAdapter(FakeHTTP(repo()),environ={})
            session_context.reset_session_vars()
            with patch.dict(os.environ,HERMES_SESSION_PROFILE='default',HERMES_SESSION_USER_ID='owner'):
                self.assertEqual(plugin.pre_tool_call(tool_name='unbound',args={})['action'],'block')
            tokens=session_context.set_session_vars(platform='lark',profile='default',user_id='owner',
                chat_id='chat',message_id='native-message',chat_type='dm')
            try:
                self.assertIsNone(plugin.pre_llm_call(user_message='authenticated native text'))
                gate=plugin.pre_tool_call(tool_name=mcp_prefixed_tool_name('public-research','inspect_github'),args={'repo':'org/project'})
                self.assertEqual(gate['action'],'modify')
                reply=await handler.handle({'id':1,'method':'tools/call','params':{'name':'inspect_github','arguments':gate['args']}})
                self.assertNotIn('error',reply)
                self.assertEqual(json.loads(reply['result']['content'][0]['text'])['status'],'ok')
            finally:session_context.clear_session_vars(tokens)
