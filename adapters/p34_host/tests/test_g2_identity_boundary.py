"""G2: channel bindings share one real Core default identity, offline only."""
import asyncio
import builtins
import importlib
import json
import os
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core.service_host import CoreServiceHost
from assisthub_core.store import Store
from adapters.p34_host.ingress import IngressBridge, digest
from adapters.p34_host import assisthub_p34_host as host_module


class G2IdentityBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        from assisthub_core import contracts, store as store_module
        # Build the actual v18 schema, excluding migration 19; no Core files change.
        with patch.object(contracts,'SCHEMA_VERSION',18), patch.object(store_module,'MIGRATIONS',
                [(v,p) for v,p in store_module.MIGRATIONS if v<=18]):
            self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'18')
        from assisthub_core.notification_delivery import NotificationFence
        self.store.notification_fence = NotificationFence(self.store.db_path+'.notification-fence')
        with self.store.notification_fence.hold():
            pass
        self.addCleanup(self.store.close)
        self.identity = dict(owner='fixture-core-owner', chat='fixture-core-chat',
                             profile='default', scope='default')
        self.lark = dict(platform='lark', sender_id=self.identity['owner'], chat_id=self.identity['chat'])
        self.wecom = dict(platform='wecom', sender_id='fixture-wecom-owner', chat_id='fixture-wecom-dm')
        owner_env = patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID':self.wecom['sender_id']})
        owner_env.start()
        self.addCleanup(owner_env.stop)
        self.host = CoreServiceHost(self.store, scopes={'default': {
            k: self.identity[k] for k in ('owner', 'profile', 'chat')}}, p34_key=b'x' * 32)
        service = self.host
        store = self.store
        self.calls = []
        calls = self.calls

        class LocalCore:
            def call(self, operation, args):
                if operation != 'p34':
                    raise AssertionError('unexpected operation')
                calls.append(args)
                return service.p34.call(args)

            def ingest(self, envelope):
                return store.ingest(envelope)

        self.core = LocalCore()
        for guard in (patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')),
                      patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden'))):
            guard.start()
            self.addCleanup(guard.stop)

    def bridge(self, bindings=None):
        return IngressBridge(self.core, identity=self.identity, key=b'x' * 32,
                             state_dir=self.root / 'ingress',
                             bindings=[self.lark, self.wecom] if bindings is None else bindings)

    def who(self, binding, **changes):
        return dict(dict(binding, profile='default', chat_type='dm', message_id='fixture-message'), **changes)

    def turn(self, bridge, who, tool='deliver_ebook', args=None):
        args = args or {}
        bridge.register_turn(who, 'fixture')
        return bridge.verify(bridge.issue(who, tool, args), tool, args)

    def consume(self, envelope):
        # Real consumer resolves owner at consumer.py:407-408, builds all receipt
        # fields at :140-146 / :432, and publishes .receipt.json at :185-186.
        # Only the network adapter is fake; consumer persistence/dispatch is real.
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        uploads, sends = [], []
        class Adapter:
            is_connected = True
            _ws = SimpleNamespace(closed=False)
            async def _upload_media_bytes(self, data, kind, filename):
                uploads.append((data,kind,filename))
                return {'media_id':'fixture-media'}
            async def _send_media_message(self, chat, kind, media_id):
                sends.append((chat,kind,media_id))
                return {'errcode':0, 'headers':{'req_id':'FIXTURE-ONLY-G2-ACK'}}
        with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':self.wecom['sender_id']},clear=True):
            consumer = OutboxConsumer(self.root/'spool',lambda:Adapter(), notification_db_path=self.store.db_path)
            asyncio.run(consumer.process_once())
        self.assertEqual(uploads,[(Path(envelope['body']['path']).read_bytes(),'file',envelope['body']['filename'])])
        self.assertEqual(sends,[(self.wecom['sender_id'],'file','fixture-media')])
        path = self.root/'spool/sent'/f"{envelope['id']}.receipt.json"
        receipt = json.loads(path.read_text())
        self.assertEqual(set(receipt),{'v','id','status','at','attempts','chat_id','to','dedupe_key','source','remote_receipt_id'})
        self.assertEqual(receipt['remote_receipt_id'], 'FIXTURE-ONLY-G2-ACK')
        self.assertEqual((receipt['to'],receipt['chat_id'],receipt['attempts']),('owner','fixture-wecom-owner',1))
        self.assertNotEqual(receipt['chat_id'],self.wecom['chat_id'])
        return path,receipt

    def test_lark_and_feishu_alias_preserve_event_and_capsule(self):
        bridge = self.bridge()
        who = self.who(self.lark)
        alias = self.who(self.lark, platform='feishu')
        self.assertEqual(bridge.event(who), digest([self.identity, who['message_id']]))
        self.assertEqual(bridge.event(alias), bridge.event(who))
        self.assertEqual(self.turn(bridge, alias).platform, 'lark')
        self.assertEqual(self.turn(bridge, who).platform, 'lark')

    def test_wecom_registration_and_live_mapping_use_only_canonical_identity(self):
        bridge = self.bridge()
        bridge.verify_mapping()
        turn = self.turn(bridge, self.who(self.wecom))
        self.assertEqual((turn.owner, turn.chat, turn.profile, turn.scope), tuple(self.identity[k] for k in ('owner','chat','profile','scope')))
        self.assertEqual((turn.platform, turn.source_sender, turn.source_chat), ('wecom', self.wecom['sender_id'], self.wecom['chat_id']))
        registered = [c['args'] for c in self.calls if c['operation'] == 'register_turn']
        self.assertEqual(registered[0]['identity'], self.identity)
        self.assertNotIn(self.wecom['sender_id'], json.dumps(registered))

    def test_unknown_sender_group_other_chat_profile_and_missing_type_rejected(self):
        bridge = self.bridge()
        for binding in (self.lark, self.wecom):
            for changes in ({'sender_id':'stranger'}, {'chat_id':'other'}, {'profile':'school'},
                            {'profile':None}, {'chat_type':'group'}, {'chat_type':''},
                            {'chat_type':None}, {'platform':'other'}):
                with self.subTest(binding=binding, changes=changes), self.assertRaisesRegex(ValueError, 'trusted_gateway_identity_required'):
                    bridge.register_turn(self.who(binding, **changes), 'fixture')
        self.assertTrue(all(c['operation']=='identity' for c in self.calls))  # read-only mapping checks, no turn write

    def test_single_platform_bindings_reject_other_platform(self):
        for allowed, denied in ((self.lark,self.wecom),(self.wecom,self.lark)):
            bridge = self.bridge([allowed])
            self.assertTrue(bridge.event(self.who(allowed)))
            with self.assertRaises(ValueError):bridge.event(self.who(denied))
        with self.assertRaises(ValueError):self.bridge([]).event(self.who(self.lark))

    def test_two_platforms_same_message_id_do_not_deduplicate_or_cancel_each_other(self):
        bridge = self.bridge()
        lark = self.turn(bridge, self.who(self.lark))
        wecom = self.turn(bridge, self.who(self.wecom))
        self.assertNotEqual(lark.event_key, wecom.event_key)
        self.assertNotEqual(lark.request_key, wecom.request_key)
        bridge.cancel(self.who(self.wecom))
        self.assertTrue(bridge.cancelled(wecom.event_key))
        self.assertFalse(bridge.cancelled(lark.event_key))

    def test_reserved_lark_prefix_rejected_including_feishu_alias(self):
        for platform in ('lark','feishu'):
            with self.assertRaises(ValueError):
                self.bridge().event(self.who(self.lark, platform=platform, message_id='p34-platform:wecom:any'))

    def test_binding_removal_revokes_saved_capsule_and_platform_tamper_fails(self):
        bridge = self.bridge()
        who = self.who(self.wecom)
        bridge.register_turn(who, 'fixture')
        capsule = bridge.issue(who, 'find_ebooks', {})
        with self.assertRaises(ValueError):self.bridge([self.lark]).verify(capsule,'find_ebooks',{})
        with self.assertRaises(ValueError):bridge.verify(dict(capsule,platform='lark'),'find_ebooks',{})

    def test_wecom_turn_enqueues_owner_and_receipt_translates_only_after_matching_channel(self):
        from adapters.notify.outbox import WecomOutboxNotifier
        bridge = self.bridge()
        turn = self.turn(bridge, self.who(self.wecom))
        env = {'ASSISTHUB_NOTIFY_BACKEND':'lark','ASSISTHUB_WECOM_OUTBOX':str(self.root/'spool')}
        docs = host_module.turn_documents(turn, state_dir=self.root/'delivery', credential_file='/must-not-read', environ=env)
        self.assertIsInstance(docs.notifier, WecomOutboxNotifier)
        key = docs.upload_document(b'fixture-file', 'application/pdf', 'delivery')
        self.assertEqual(docs.send_document(key, turn.chat, 'delivery')['status'], 'unknown')
        envelope = json.loads(next((self.root/'spool/new').glob('*.json')).read_text())
        self.assertEqual((envelope['to'],envelope['kind'],envelope['dedupe_key']), ('owner','file','delivery'))
        self.assertEqual(Path(envelope['body']['path']).read_bytes(), b'fixture-file')
        receipt_path,receipt = self.consume(envelope)
        receipt['chat_id'] = self.wecom['chat_id']
        receipt_path.write_text(json.dumps(receipt))
        self.assertEqual(docs.readback('delivery',turn.chat)['status'],'unknown')
        receipt['chat_id'] = self.wecom['sender_id']
        receipt_path.write_text(json.dumps(receipt))
        sent = docs.readback('delivery',turn.chat)
        self.assertEqual(sent['status'],'sent')
        self.assertEqual(sent['evidence']['chat_id'],self.identity['chat'])
        docs.send_document(key, turn.chat, 'delivery')
        self.assertEqual(len(list((self.root/'spool/new').glob('*.json'))),0)
        self.assertEqual(len(list((self.root/'spool/sent').glob('*.receipt.json'))),1)
        restarted = host_module.turn_documents(turn,state_dir=self.root/'delivery',environ=env)
        self.assertEqual(restarted.send_document(key,turn.chat,'delivery')['status'],'sent')
        for field,value in (('to','chat:'+turn.chat),('source','other'),('dedupe_key','other')):
            with self.subTest(field=field):
                receipt_path.write_text(json.dumps(dict(receipt,**{field:value})))
                with self.assertRaisesRegex(ValueError,'receipt_binding_mismatch'):docs.readback('delivery',turn.chat)

    def test_lark_turn_preserves_existing_file_route_with_process_backend_wecom(self):
        from adapters.p34_host.documents import LarkDocuments
        turn = self.turn(self.bridge(), self.who(self.lark))
        credentials = self.root/'lark.env'
        credentials.write_text('P34_LARK_APP_ID=fixture\nP34_LARK_APP_SECRET=fixture\n')
        credentials.chmod(0o600)
        docs = host_module.turn_documents(turn, state_dir=self.root/'delivery', credential_file=credentials,
            environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom','ASSISTHUB_WECOM_OUTBOX':str(self.root/'spool')})
        self.assertIsInstance(docs,LarkDocuments)
        with patch.object(docs, '_send_document_lark', return_value={'status':'unknown'}) as send:
            docs.send_document('file-key',turn.chat,'delivery')
        send.assert_called_once_with('file-key',turn.chat,'delivery')
        self.assertFalse((self.root/'spool').exists())

    def test_signed_ebook_handler_uses_verified_turn_route(self):
        # Only PDF startup gate and business artifact fixture are replaced. Real
        # capsule verification, documents and notifier write a temporary outbox.
        bridge=self.bridge()
        who=self.who(self.wecom)
        bridge.register_turn(who,'fixture')
        args={'artifact_id':'fixture'}
        capsule=bridge.issue(who,'deliver_ebook',args)
        async def deliver(service, message, *, request_key=None):
            key=service.service.documents.upload_document(b'fixture','application/pdf','handler-delivery')
            result=service.service.documents.send_document(key,self.identity['chat'],'handler-delivery')
            return {'result':result}
        with patch('adapters.ebook_acquire.mcp_server.require_pdf_dependency'), \
             patch('adapters.ebook_acquire.mcp_server.EbookMCPServer.handle',deliver), \
             patch.dict(os.environ,{'ASSISTHUB_NOTIFY_BACKEND':'lark','ASSISTHUB_WECOM_OUTBOX':str(self.root/'spool')},clear=True):
            handler=host_module.SignedEbooks('/unused',bridge,state_dir=self.root/'handler',sources=[])
            result=asyncio.run(handler.handle({'id':1,'method':'tools/call','params':{'name':'deliver_ebook','arguments':dict(args,_host_ingress=capsule)}}))
        self.assertNotIn('error',result)
        self.assertEqual(json.loads(next((self.root/'spool/new').glob('*.json')).read_text())['to'],'owner')

    def test_schema18_real_ebook_pipeline_outbox_reconcile_and_no_resend(self):
        from adapters.p34_host.sources import LegalArchive
        from adapters.resources.tests.test_resources import FakeTransport, FakeResponse, epub_fixture, PUBLIC_IP
        from adapters.ebook_acquire.delivery import Delivery
        gate=patch('adapters.ebook_acquire.mcp_server.require_pdf_dependency')
        gate.start();self.addCleanup(gate.stop)
        content=epub_fixture()
        bridge=self.bridge()
        who=self.who(self.wecom)
        class Metadata:
            def get(self,url,params):
                if 'advancedsearch' in url:return {'response':{'numFound':1,'docs':[{'identifier':'book'}]}}
                return {'metadata':{'title':'合成测试书','creator':['测试作者'],
                    'licenseurl':'https://creativecommons.org/publicdomain/zero/1.0/'},'files':[{'name':'book.epub'}]}
        downloads=FakeTransport(FakeResponse(content,headers={'Content-Type':'application/epub+zip','Content-Length':str(len(content))}))
        with patch('adapters.ebook_acquire.mcp_server.require_pdf_dependency'):
            handler=host_module.SignedEbooks('/unused',bridge,state_dir=self.root/'pipeline',
                sources=[LegalArchive(Metadata())],download_transport=downloads,resolver=lambda *a,**kw:[PUBLIC_IP])
        async def call(name,args,actor=None):
            actor=actor or who
            bridge.register_turn(actor,'fixture')
            capsule=bridge.issue(actor,name,args)
            result=await handler.handle({'id':1,'method':'tools/call','params':{'name':name,'arguments':dict(args,_host_ingress=capsule)}})
            self.assertNotIn('error',result)
            return json.loads(result['result']['content'][0]['text'])
        with patch.dict(os.environ,{'ASSISTHUB_NOTIFY_BACKEND':'lark','ASSISTHUB_WECOM_OUTBOX':str(self.root/'spool')},clear=True):
            found=asyncio.run(call('find_ebooks',{'query':{'title':'合成测试书'}}))
            artifact=asyncio.run(call('acquire_ebook',{'request_id':found['request_id'],
                'candidate_id':found['candidates'][0]['candidate_id'],'expected_candidate_version':found['version']}))
            self.assertEqual(artifact['verification']['format_integrity'],'valid')
            args={'artifact_id':artifact['artifact_id']}
            result=asyncio.run(call('deliver_ebook',args))
            self.assertEqual(result['status'],'unknown')
            envelope=json.loads(next((self.root/'spool/new').glob('*.json')).read_text())
            self.assertEqual(envelope['to'],'owner')
            self.assertEqual(Path(envelope['body']['path']).read_bytes(),content)
            self.consume(envelope)
            turn=self.turn(bridge,who,'deliver_ebook',args)
            port=host_module.BoundResourcePort('/unused',bridge,turn)
            docs=host_module.turn_documents(turn,state_dir=handler.root/'deliveries')
            reconciled=Delivery(port,docs).reconcile(result['delivery_id'])
            self.assertEqual(reconciled['status'],'sent')
            row=self.store.conn.execute('SELECT status,target_chat,evidence_json FROM resource_deliveries').fetchone()
            self.assertEqual((row['status'],row['target_chat']),('sent',self.identity['chat']))
            self.assertEqual(json.loads(row['evidence_json'])['chat_id'],self.identity['chat'])
            replay=asyncio.run(call('deliver_ebook',args,self.who(self.wecom,message_id='retry')))
            self.assertEqual(replay['status'],'sent')
            self.assertEqual(len(list((self.root/'spool/new').glob('*.json'))),0)
            self.assertEqual(len(list((self.root/'spool/sent').glob('*.receipt.json'))),1)
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'18')

    def test_missing_host_web_has_precise_error_after_valid_ingress(self):
        bridge=self.bridge()
        args={'question':'fixture'}
        who=self.who(self.lark)
        bridge.register_turn(who,'fixture')
        capsule=bridge.issue(who,'research_public',args)
        original=builtins.__import__
        def missing(name,*a,**kw):
            if name=='adapters.search_evidence.host_web':raise ModuleNotFoundError(name, name=name)
            return original(name,*a,**kw)
        handler=host_module.SignedResearch('/unused',bridge,state_dir=self.root/'research',env={})
        with patch('builtins.__import__',side_effect=missing):
            result=asyncio.run(handler.handle({'id':1,'method':'tools/call','params':{'name':'research_public','arguments':dict(args,_host_ingress=capsule)}}))
            self.assertEqual(result['error']['data']['code'],'search_evidence_unavailable')
            self.assertEqual(result['error']['message'],'search_evidence_unavailable')
            executor=host_module.EventExecution(bridge=bridge,turn=self.turn(bridge,who,'research_public',args),persistence=None,
                env={},usage_sink=None,github=None,public_text=None,model_transport=None)
            with self.assertRaisesRegex(host_module.SearchEvidenceUnavailable,'search_evidence_unavailable'):
                asyncio.run(executor.execute(SimpleNamespace(execution_id='fixture')))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_requests').fetchone()[0],0)

    def test_configured_bindings_env_and_wecom_only_cutover(self):
        key=self.root/'key';key.write_bytes(b'x'*32);key.chmod(0o600)
        cfg=self.root/'host.json'
        config=dict(identity=self.identity,key_file=str(key),state_dir=str(self.root/'state'),document_env=str(self.root/'absent'))
        def write():
            cfg.write_text(json.dumps(config));cfg.chmod(0o600)
        write()
        with patch.object(host_module,'CONFIG_PATH',cfg),patch.dict(os.environ,{},clear=True):
            bridge=host_module.configured_bridge(socket_path='/unused')
            self.assertTrue(bridge.event(self.who(self.lark)))
            with self.assertRaises(ValueError):bridge.event(self.who(self.wecom))
            with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':self.wecom['sender_id'],
                                       'ASSISTHUB_WECOM_CHAT_ID':self.wecom['chat_id']}):
                self.assertTrue(host_module.configured_bridge(socket_path='/unused').event(self.who(self.wecom)))
                config['bindings']=[];write()
                bridge=host_module.configured_bridge(socket_path='/unused')
                self.assertTrue(bridge.event(self.who(self.wecom)))
                with self.assertRaises(ValueError):bridge.event(self.who(self.lark))
                config['wecom_chat_id']='configured-dm';write()
                self.assertTrue(host_module.configured_bridge(socket_path='/unused').event(self.who(self.wecom,chat_id='configured-dm')))
                config['bindings']=[dict(self.wecom,chat_id='explicit-dm')];write()
                bridge=host_module.configured_bridge(socket_path='/unused')
                self.assertTrue(bridge.event(self.who(self.wecom,chat_id='explicit-dm')))
                with self.assertRaises(ValueError):bridge.event(self.who(self.wecom))
                with self.assertRaises(ValueError):bridge.event(self.who(self.wecom,chat_id='configured-dm'))
                config['bindings']=[dict(self.wecom,sender_id='stranger')];write()
                with self.assertRaisesRegex(ValueError,'wecom_owner_binding_required'):
                    host_module.configured_bridge(socket_path='/unused')

    def test_owner_requires_explicit_wecom_chat_before_bridge_startup(self):
        key=self.root/'key';key.write_bytes(b'x'*32);key.chmod(0o600)
        cfg=dict(identity=self.identity,key_file=str(key),state_dir=str(self.root/'state'),document_env='/unused')
        with patch.object(host_module,'config',return_value=cfg), patch.dict(os.environ,
                {'ASSISTHUB_WECOM_OWNER_USERID':self.wecom['sender_id']},clear=True):
            for configured,ambient in ((None,None),('', ''),('   ','  ')):
                cfg['wecom_chat_id']=configured
                with self.subTest(configured=configured,ambient=ambient), patch.dict(os.environ,
                        {'ASSISTHUB_WECOM_CHAT_ID':ambient or ''}):
                    with self.assertRaisesRegex(ValueError,'wecom_chat_id_required'):
                        host_module.configured_bridge(socket_path='/unused')
            cfg['wecom_chat_id']=self.wecom['chat_id']
            self.assertTrue(host_module.configured_bridge(socket_path='/unused').event(self.who(self.wecom)))
            # A reviewed explicit binding is itself an explicit chat configuration.
            cfg.pop('wecom_chat_id')
            cfg['bindings']=[self.wecom]
            self.assertTrue(host_module.configured_bridge(socket_path='/unused').event(self.who(self.wecom)))

    def test_direct_bridge_constructor_rejects_missing_or_different_wecom_owner(self):
        for owner in ('','stranger'):
            with self.subTest(owner=owner), patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':owner}):
                with self.assertRaisesRegex(ValueError,'wecom_owner_binding_required'):
                    self.bridge()
                with self.assertRaisesRegex(ValueError,'wecom_owner_binding_required'):
                    IngressBridge(self.core,identity=dict(self.identity,platform='wecom'),key=b'x'*32,
                                  state_dir=self.root/'implicit')
                # Lark-only construction does not acquire a WeCom requirement.
                self.assertTrue(self.bridge([self.lark]).event(self.who(self.lark)))

    def test_native_search_only_maps_missing_host_module_or_parents(self):
        original=builtins.__import__
        for module in ('adapters','adapters.search_evidence','adapters.search_evidence.host_web'):
            error=ModuleNotFoundError('fixture missing module',name=module)
            def missing(name,*args,**kwargs):
                if name=='adapters.search_evidence.host_web':raise error
                return original(name,*args,**kwargs)
            with self.subTest(module=module), patch('builtins.__import__',side_effect=missing):
                with self.assertRaisesRegex(host_module.SearchEvidenceUnavailable,'search_evidence_unavailable'):
                    host_module.native_search_port()

    def test_native_search_preserves_transitive_and_other_import_errors(self):
        original=builtins.__import__
        for error in (ImportError('fixture broken export'),
                      ModuleNotFoundError('fixture missing dependency',name='adapters.capability_contracts'),
                      ModuleNotFoundError('fixture missing child',name='adapters.search_evidence.host_web.child'),
                      ModuleNotFoundError('fixture missing unnamed dependency')):
            def broken(name,*args,**kwargs):
                if name=='adapters.search_evidence.host_web':raise error
                return original(name,*args,**kwargs)
            with self.subTest(error=error), patch('builtins.__import__',side_effect=broken):
                with self.assertRaises(type(error)) as raised:host_module.native_search_port()
                self.assertIs(raised.exception,error)

    def test_plugin_secret_owner_and_host_environment_mismatch_fail_closed(self):
        plugin=importlib.import_module('deploy.hermes.plugins.default_ingress')
        key=self.root/'key';key.write_bytes(b'x'*32);key.chmod(0o600)
        cfg=dict(identity=self.identity,key_file=str(key),state_dir=str(self.root/'state'),
                 document_env='/unused',wecom_chat_id=self.wecom['chat_id'])
        names={'HERMES_SESSION_'+name:value for name,value in dict(PROFILE='default',PLATFORM='wecom',
            USER_ID=self.wecom['sender_id'],CHAT_ID=self.wecom['chat_id'],MESSAGE_ID='fixture',CHAT_TYPE='dm').items()}
        secret=SimpleNamespace(get_secret=lambda name:self.wecom['sender_id'])
        with patch.dict('sys.modules',{'agent.secret_scope':secret}), \
             patch.object(plugin,'session_value',side_effect=names.__getitem__), \
             patch.object(plugin,'tool_names',return_value={'fixture_tool':'find_ebooks'}), \
             patch.object(host_module,'config',return_value=cfg), \
             patch.object(host_module,'CoreClient',return_value=self.core), \
             patch.dict(os.environ,{'ASSISTHUB_CORE_SOCKET':'/unused'},clear=True):
            for ambient,scoped in (('stranger',self.wecom['sender_id']),('',self.wecom['sender_id']),
                                   (self.wecom['sender_id'],'stranger'),(self.wecom['sender_id'],'')):
                secret.get_secret=lambda name:scoped
                with self.subTest(ambient=ambient,scoped=scoped), patch.dict(os.environ,
                        {'ASSISTHUB_WECOM_OWNER_USERID':ambient}):
                    self.assertIn('可信入口不可用',plugin.pre_llm_call('fixture')['context'])
                    self.assertEqual(plugin.pre_tool_call('fixture_tool',{})['action'],'block')
            self.assertTrue(all(c['operation']=='identity' for c in self.calls))
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM p34_turns').fetchone()[0],0)
            secret.get_secret=lambda name:self.wecom['sender_id']
            with patch.dict(os.environ,{'ASSISTHUB_WECOM_OWNER_USERID':self.wecom['sender_id']}):
                plugin.pre_llm_call('fixture')
                result=plugin.pre_tool_call('fixture_tool',{})
                self.assertEqual(result['action'],'modify')
                capsule=result['args']['_host_ingress']
                turn=host_module.configured_bridge().verify(capsule,'find_ebooks',{})
                self.assertEqual(turn.source_chat,self.wecom['chat_id'])

    def test_launcher_preserves_only_reviewed_routing_environment(self):
        from adapters.p34_host.launcher import main
        env_file=self.root/'luna.env'
        env_file.write_text('LUNA_PROVIDER=openrouter\nLUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic\n')
        env_file.chmod(0o600)
        env=dict(ASSISTHUB_NOTIFY_BACKEND='wecom',ASSISTHUB_WECOM_OUTBOX=str(self.root/'spool'),
            ASSISTHUB_WECOM_OWNER_USERID=self.wecom['sender_id'],ASSISTHUB_WECOM_CHAT_ID=self.wecom['chat_id'])
        with patch.dict(os.environ,dict(env,HERMES_SESSION_PLATFORM='wecom',P34_LARK_APP_SECRET='never'),clear=True),patch('os.execve') as execute:
            self.assertEqual(main(['--env-file',str(env_file),'--server','ebook-acquire','--bootstrap','fixture:ebooks',
                '--socket','/unused','--scope','default']),0)
        child=execute.call_args.args[2]
        self.assertTrue(all(child[k]==v for k,v in env.items()))
        self.assertNotIn('HERMES_SESSION_PLATFORM',child)
        self.assertNotIn('P34_LARK_APP_SECRET',child)

    def test_plugin_passes_chat_type_from_context_and_native_source(self):
        plugin=importlib.import_module('deploy.hermes.plugins.default_ingress')
        values={'HERMES_SESSION_PROFILE':'default','HERMES_SESSION_PLATFORM':'lark','HERMES_SESSION_USER_ID':self.lark['sender_id'],
                'HERMES_SESSION_CHAT_ID':self.lark['chat_id'],'HERMES_SESSION_MESSAGE_ID':'fixture','HERMES_SESSION_CHAT_TYPE':'group'}
        with patch.object(plugin,'session_value',side_effect=values.__getitem__):
            who=plugin.identity()
        self.assertEqual(who['chat_type'],'group')
        with self.assertRaises(ValueError):self.bridge().event(who)
        module=SimpleNamespace(identity_of=lambda source:SimpleNamespace(runtime_profile='default'))
        event=SimpleNamespace(source=SimpleNamespace(platform=SimpleNamespace(value='lark'),user_id=self.lark['sender_id'],chat_id=self.lark['chat_id'],chat_type='dm'),message_id='fixture')
        with patch.dict('sys.modules',{'gateway.session_identity':module}):
            self.assertTrue(self.bridge().event(plugin._native_identity(event)))


if __name__ == '__main__':
    unittest.main()
