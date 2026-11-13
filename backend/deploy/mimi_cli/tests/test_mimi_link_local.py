"""C1 route and real Core adoption; public acquisition is opt-in."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from assisthub_core.service_host import CoreServiceHost
from adapters.multimodal.ui26_materials import AttachmentMaterials
from adapters.link_intake.service import ProviderRegistry
from adapters.link_intake.retention import Retention, HostBinding
from deploy.mimi_cli.mimi_link_features import LocalLinkFeatures, build_link_intake
from deploy.mimi_cli.tests import test_mimi_enterprise_ownership as c1_fixture

class Authority:
    def authorize(self, *args, **kwargs): return True
class Records:
    def find(self,*args): return None
    def resolve(self,*args): return None

@unittest.skipUnless(os.getenv('MIMI_PUBLIC_LINK_TEST') == '1', 'public read-only test is opt-in')
class LocalLinkTests(unittest.TestCase):
    def setUp(self):
        self.fixture=c1_fixture.C1JournalTests(); self.fixture.setUp(); self.addCleanup(self.fixture.tearDown)
        f=self.fixture; root=Path(f.tmp.name)
        self.stage=root/'stage'; self.stage.mkdir(mode=0o700)
        self.fetch_stage=root/'fetch'; self.fetch_stage.mkdir(mode=0o700)
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.stage)}): self.core=CoreServiceHost(f.store,scopes={})
        self.materials=AttachmentMaterials(self.core,registry_root=root/'materials',allowed_mimes=['text/html'])
        self.auth=dict(f.identity,allowed_sessions=[f.sid]);self.calls=0
        def intake(identity,sid,key):
            self.calls+=1
            binding=HostBinding('test-owner',key,'test-selector')
            return build_link_intake(stage_root=self.fetch_stage,core=object(),
                retention=Retention(root/'retained',Authority(),existing_records=Records()),binding=binding,
                provider_factory=lambda fetcher,vault:ProviderRegistry({}),fake_ip_range='198.18.0.0/16')
        self.service=LocalLinkFeatures(ownership=f.owner,materials=self.materials,intake_for=intake)
    def test_mount_installs_full_registry_and_closes_without_closing_store(self):
        from deploy.mimi_cli.mimi_link_features import mount_local_links
        from server.app import App
        from server.features.attachments.feature import register
        app = App(services={'attachments': self.materials})
        register(app)
        mount = mount_local_links(app, ownership=self.fixture.owner, materials=self.materials,
            stage_root=self.fetch_stage, retention_root=Path(self.fixture.tmp.name)/'mount-retention',
            fake_ip_range='198.18.0.0/16')
        intake = mount.service.intake_for(self.auth, self.fixture.sid, 'mount-check')
        self.assertEqual(set(intake.providers.providers), {'bilibili','douyin','youtube','x','reddit',
            'xiaohongshu','instagram','tiktok','wechat','chatgpt','claude','gemini','claude_artifact','generic_html'})
        self.assertIs(app.services['attachment_links'], mount.service)
        mount.close(); mount.close()
        self.assertNotIn('attachment_links', app.services)
        self.assertEqual(1, self.fixture.store.conn.execute('SELECT 1').fetchone()[0])
        with self.assertRaises(Exception):
            mount.service.call('lookup',dict(session_id=self.fixture.sid,request_key='mount-check'),self.auth)

    def test_real_url_current_c1_core_adoption_and_retry(self):
        f=self.fixture; req=dict(session_id=f.sid,request_key='request-one',text='https://www.iana.org/domains/reserved',requested_outputs=[])
        from server.app import App, create_server
        from server.features.attachments.feature import register
        import threading, http.client, json
        app=App(services={'attachment_links':self.service,'attachments':self.materials})
        app.set_auth_provider(lambda request:self.auth)
        register(app)
        server=create_server(app,port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda: (server.shutdown(),thread.join(),server.server_close()))
        def post(op,payload):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=20)
            conn.request('POST','/api/features/attachments/links/'+op,json.dumps(payload),{'Content-Type':'application/json'})
            response=conn.getresponse();status=response.status;data=json.loads(response.read());conn.close()
            self.assertEqual(status,200,data);return data
        result=post('create',req)
        self.assertEqual(result['status'],'preview',result)
        self.assertEqual(result['delivery'],'local');self.assertEqual(result['material_ref']['source_ref']['session_id'],f.sid)
        self.assertIn('IANA',result['preview'])
        self.assertEqual(post('create',req),result);self.assertEqual(self.calls,1)
        applied=post('apply',dict(session_id=f.sid,request_key='request-one'))
        self.assertEqual(applied['status'],'applied');self.assertEqual(self.service.call('apply',dict(session_id=f.sid,request_key='request-one'),self.auth),applied)
        f.host.services[('owner','default')].revoke(f.port,f.route['route_id'],f.route['revision'])
        with self.assertRaises(Exception): self.service.call('lookup',dict(session_id=f.sid,request_key='request-one'),self.auth)

    def test_revoke_before_upload_leaves_no_material_registration(self):
        import threading
        f = self.fixture
        entered, resume = threading.Event(), threading.Event()
        errors = []
        original = self.materials.call
        before = f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0]
        def gate(operation, payload, identity):
            if operation == 'upload':
                entered.set()
                if not resume.wait(20):
                    raise TimeoutError('upload_gate_timeout')
            return original(operation, payload, identity)
        def create():
            try:
                self.service.call('create', dict(session_id=f.sid, request_key='race-revoke-first',
                    text='https://www.iana.org/domains/reserved', requested_outputs=[]), self.auth)
            except Exception as exc:
                errors.append(exc)
        with patch.object(self.materials, 'call', side_effect=gate):
            worker = threading.Thread(target=create)
            worker.start()
            try:
                self.assertTrue(entered.wait(25), 'upload was not reached')
                f.host.services[('owner','default')].revoke(f.port, f.route['route_id'], f.route['revision'])
            finally:
                resume.set()
                worker.join(20)
            self.assertFalse(worker.is_alive(), 'upload thread did not finish')
        self.assertTrue(errors, 'revoked request should be denied')
        rows = f.store.conn.execute("SELECT status FROM ui26_attachment_uploads WHERE request_key LIKE 'link-%'").fetchall()
        registry = self.materials._registry('owner', 'default', 'text/html')
        from adapters.multimodal.production import read_json
        catalogue = read_json(registry.state.path) if registry.state.path.exists() else {}
        with self.subTest(resource='attachment'):
            self.assertEqual([], rows, 'revoke-first must not create an attachment row')
        with self.subTest(resource='blob'):
            self.assertEqual(before, f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
        with self.subTest(resource='registry'):
            self.assertEqual(0, len(catalogue), 'revoke-first must not register material')

    def test_adopt_first_blocks_revoke_and_denies_later_lookup(self):
        import threading
        f = self.fixture
        entered, resume, revoked = threading.Event(), threading.Event(), threading.Event()
        original = f.store._publish_prepared_locked
        outcomes = []
        def publish(prepared):
            entered.set()
            if not resume.wait(20): raise TimeoutError('commit_gate_timeout')
            return original(prepared)
        def create():
            try:
                outcomes.append(self.service.call('create', dict(session_id=f.sid, request_key='adopt-first',
                    text='https://www.iana.org/domains/reserved', requested_outputs=[]), self.auth))
            except Exception as exc: outcomes.append(exc)
        def revoke():
            f.host.services[('owner','default')].revoke(f.port, f.route['route_id'], f.route['revision'])
            revoked.set()
        with patch.object(f.store, '_publish_prepared_locked', side_effect=publish):
            worker = threading.Thread(target=create); worker.start()
            self.assertTrue(entered.wait(25))
            revoker = threading.Thread(target=revoke); revoker.start()
            try: self.assertFalse(revoked.wait(.2))
            finally: resume.set(); worker.join(20); revoker.join(20)
        self.assertFalse(worker.is_alive()); self.assertFalse(revoker.is_alive())
        self.assertTrue(revoked.is_set())
        self.assertEqual(1, f.store.conn.execute("SELECT count(*) FROM ui26_attachment_uploads WHERE status='registered'").fetchone()[0])
        with self.assertRaises(Exception):
            self.service.call('lookup', dict(session_id=f.sid, request_key='adopt-first'), self.auth)

    def test_registration_failure_rolls_back_fixed_commit(self):
        from adapters.multimodal.ui26_materials import DocumentRegistry
        f = self.fixture
        with patch.object(DocumentRegistry, 'register', side_effect=OSError('injected')):
            with self.assertRaises(OSError):
                self.service.call('create', dict(session_id=f.sid, request_key='commit-failure',
                    text='https://www.iana.org/domains/reserved', requested_outputs=[]), self.auth)
        self.assertEqual(0, f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
        self.assertEqual(0, f.store.conn.execute('SELECT count(*) FROM ui26_attachment_uploads').fetchone()[0])
        registry = self.materials._registry('owner','default','text/html')
        self.assertEqual([], list(registry.root.glob('.attachment-commit-*.json')))

    def test_journal_recovers_after_commit_before_cleanup(self):
        import adapters.multimodal.ui26_materials as materials_module
        f = self.fixture
        req = dict(session_id=f.sid, request_key='commit-interrupted',
            text='https://www.iana.org/domains/reserved', requested_outputs=[])
        original = materials_module._remove_journal
        def lost(path): raise OSError('injected interruption after SQL commit')
        with patch.object(materials_module, '_remove_journal', side_effect=lost):
            with self.assertRaises(OSError): self.service.call('create', req, self.auth)
        self.assertEqual(1, f.store.conn.execute("SELECT count(*) FROM ui26_attachment_uploads WHERE status='registered'").fetchone()[0])
        result = self.service.call('create', req, self.auth)
        self.assertEqual('preview', result['status']); self.assertEqual(1, self.calls)
        registry = self.materials._registry('owner','default','text/html')
        self.assertEqual([], list(registry.root.glob('.attachment-commit-*.json')))

    def test_standard_http_revoke_after_auth_denies_upload_and_original(self):
        import base64
        from server.app import App, Request
        from server.features.attachments.feature import register
        from adapters.multimodal.ui26_materials import mount_c1_materials
        f = self.fixture
        app = App(services={'attachments': self.materials}); app.set_auth_provider(lambda _:self.auth)
        register(app); mount=mount_c1_materials(app,ownership=f.owner,materials=self.materials)
        self.addCleanup(mount.close)
        payload=dict(session_id=f.sid,request_key='http-existing',original_name='x.html',
                     declared_mime='text/html',content_base64=base64.b64encode(b'<html>test</html>').decode())
        status,_=app.handle(Request('POST','/api/features/attachments/upload',{}, {},payload))
        self.assertEqual(200,status)
        svc=f.host.services[('owner','default')]
        capture=f.host.capture_authority
        def revoke_before_capture(identity,sid):
            svc.revoke(f.port,f.route['route_id'],f.route['revision'])
            return capture(identity,sid)
        count=f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0]
        payload['request_key']='http-revoked'
        with patch.object(f.host,'capture_authority',side_effect=revoke_before_capture):
            status,_=app.handle(Request('POST','/api/features/attachments/upload',{}, {},payload))
        self.assertGreaterEqual(status,400)
        self.assertEqual(count,f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
        self.assertEqual(0,f.store.conn.execute("SELECT count(*) FROM ui26_attachment_uploads WHERE request_key='http-revoked'").fetchone()[0])
        status,body=app.handle(Request('GET','/api/features/attachments/original',
            {'session_id':[f.sid],'request_key':['http-existing']}, {},None))
        self.assertGreaterEqual(status,400)
        self.assertNotIn('content_base64',body)

    def test_standard_http_original_revoke_after_fence_capture(self):
        import base64, threading
        from server.app import App, Request
        from server.features.attachments.feature import register
        from adapters.multimodal.ui26_materials import mount_c1_materials
        f=self.fixture; app=App(services={'attachments':self.materials});app.set_auth_provider(lambda _:self.auth);register(app)
        mount=mount_c1_materials(app,ownership=f.owner,materials=self.materials);self.addCleanup(mount.close)
        payload=dict(session_id=f.sid,request_key='read-race',original_name='x.html',declared_mime='text/html',
                     content_base64=base64.b64encode(b'<html>fixture</html>').decode())
        self.assertEqual(200,app.handle(Request('POST','/api/features/attachments/upload',{}, {},payload))[0])
        entered,resume=threading.Event(),threading.Event(); results=[]; original=self.materials.call
        def gated(operation,body,identity):
            if operation=='original':
                entered.set()
                if not resume.wait(10): raise TimeoutError('original_gate_timeout')
            return original(operation,body,identity)
        def read():
            results.append(app.handle(Request('GET','/api/features/attachments/original',
                {'session_id':[f.sid],'request_key':['read-race']},{},None)))
        with patch.object(self.materials,'call',side_effect=gated):
            worker=threading.Thread(target=read);worker.start()
            try:
                self.assertTrue(entered.wait(10))
                f.host.services[('owner','default')].revoke(f.port,f.route['route_id'],f.route['revision'])
            finally: resume.set();worker.join(10)
        self.assertFalse(worker.is_alive());self.assertGreaterEqual(results[0][0],400)
        self.assertNotIn('content_base64',results[0][1])
        for op,query in [('policy',{'session_id':[f.sid]}),('history',{'session_id':[f.sid],'message_id':['1']})]:
            self.assertGreaterEqual(app.handle(Request('GET','/api/features/attachments/'+op,query,{},None))[0],400)

    def test_standard_http_read_bind_history_and_cancel(self):
        import base64
        from server.app import App, Request
        from server.features.attachments.feature import register
        from adapters.multimodal.ui26_materials import mount_c1_materials, material_envelope
        f=self.fixture; self.materials.message_reader=lambda sid,mid:f.owner.message(f.identity,sid,mid)
        app=App(services={'attachments':self.materials});app.set_auth_provider(lambda _:self.auth);register(app)
        mount=mount_c1_materials(app,ownership=f.owner,materials=self.materials);self.addCleanup(mount.close)
        def post(op,body): return app.handle(Request('POST','/api/features/attachments/'+op,{}, {},body))
        def get(op,query): return app.handle(Request('GET','/api/features/attachments/'+op,{k:[v] for k,v in query.items()},{},None))
        raw=b'<html>test</html>'
        def payload(key): return dict(session_id=f.sid,request_key=key,original_name='x.html',declared_mime='text/html',content_base64=base64.b64encode(raw).decode())
        status,up=post('upload',payload('bind-me')); self.assertEqual(200,status)
        f.db._execute_write(lambda c:c.execute('UPDATE messages SET content=? WHERE id=1',(material_envelope([up['material_ref']]),)))
        status,result=post('bind',dict(session_id=f.sid,request_keys=['bind-me'],message_id='1'));self.assertEqual(200,status,result)
        status,history=get('history',dict(session_id=f.sid,message_id='1'));self.assertEqual(200,status);self.assertEqual('bound',history['attachments'][0]['status'])
        status,original=get('original',dict(session_id=f.sid,request_key='bind-me'));self.assertEqual(200,status);self.assertEqual(raw,base64.b64decode(original['content_base64']))
        status,_=post('cancel',dict(session_id=f.sid,request_key='bind-me'));self.assertGreaterEqual(status,400)
        status,_=post('upload',payload('cancel-me'));self.assertEqual(200,status)
        status,cancelled=post('cancel',dict(session_id=f.sid,request_key='cancel-me'));self.assertEqual(200,status);self.assertEqual('cancelled',cancelled['status'])
        self.assertGreaterEqual(get('original',dict(session_id=f.sid,request_key='cancel-me'))[0],400)

    def test_standard_http_adopt_wins_revoke_waits(self):
        import base64, threading
        from server.app import App, Request
        from server.features.attachments.feature import register
        from adapters.multimodal.ui26_materials import mount_c1_materials
        f=self.fixture; app=App(services={'attachments':self.materials}); app.set_auth_provider(lambda _:self.auth); register(app)
        mount=mount_c1_materials(app,ownership=f.owner,materials=self.materials); self.addCleanup(mount.close)
        entered,resume,revoked=threading.Event(),threading.Event(),threading.Event()
        original=f.store._publish_prepared_locked; outcomes=[]
        def publish(prepared):
            entered.set()
            if not resume.wait(20): raise TimeoutError('commit_gate_timeout')
            return original(prepared)
        def upload():
            payload=dict(session_id=f.sid,request_key='http-adopt-first',original_name='x.html',
                         declared_mime='text/html',content_base64=base64.b64encode(b'<html>fixture</html>').decode())
            outcomes.append(app.handle(Request('POST','/api/features/attachments/upload',{}, {},payload))[0])
        def revoke():
            f.host.services[('owner','default')].revoke(f.port,f.route['route_id'],f.route['revision']); revoked.set()
        with patch.object(f.store,'_publish_prepared_locked',side_effect=publish):
            t=threading.Thread(target=upload); t.start(); self.assertTrue(entered.wait(10))
            r=threading.Thread(target=revoke); r.start()
            try: self.assertFalse(revoked.wait(.2))
            finally: resume.set(); t.join(10); r.join(10)
        self.assertFalse(t.is_alive()); self.assertFalse(r.is_alive()); self.assertEqual([200],outcomes); self.assertTrue(revoked.is_set())
        for op,body in [('lookup',dict(session_id=f.sid,request_key='http-adopt-first')),
                        ('cancel',dict(session_id=f.sid,request_key='http-adopt-first')),
                        ('bind',dict(session_id=f.sid,request_keys=['http-adopt-first'],message_id='1'))]:
            method='GET' if op=='lookup' else 'POST'
            query={k:[v] for k,v in body.items()} if method=='GET' else {}
            status,_=app.handle(Request(method,'/api/features/attachments/'+op,query,{},None if query else body))
            self.assertGreaterEqual(status,400)
        mount.close(); self.assertIs(app.services['attachments'],self.materials)
        self.assertEqual(1,f.store.conn.execute('SELECT 1').fetchone()[0])

    def test_guarded_media_factory_canonical_direct_and_typed_upload(self):
        import base64, io, wave
        from adapters.multimodal.production import MMJobStore, MaterialRegistry
        f = self.fixture
        owner = '["owner","default"]'
        import hashlib
        root = self.materials.registry_root / hashlib.sha256(owner.encode()).hexdigest() / 'media'
        root.mkdir(mode=0o700, parents=True)
        root.parent.chmod(0o700)
        control = Path(f.tmp.name)/'guard-control'; control.mkdir(mode=0o700)
        mm = MMJobStore(root, control_root=control); mm.guard.initialize_live()
        self.materials._registry_type = lambda root, owner: MaterialRegistry(root, owner,
            canonical_reads=True, recovery_guard=mm.guard)
        self.materials.allowed_mimes = frozenset({'audio/wav'})
        buf = io.BytesIO()
        with wave.open(buf,'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000); wav.writeframes(b'\0\0'*160)
        def payload(key):
            return dict(session_id=f.sid,request_key=key,original_name='audio.wav',declared_mime='audio/wav',
                        content_base64=base64.b64encode(buf.getvalue()).decode('ascii'))
        direct = self.materials.call('upload',payload('guard-direct'),self.auth)
        self.assertEqual('registered',direct['status'], direct['error'])
        typed = self.materials.upload_c1(payload('guard-typed'),self.auth,f.host.capture_authority(self.auth,f.sid))
        self.assertEqual('registered',typed['status'])
        from adapters.capability_contracts import MaterialRef
        registry = self.materials._registry('owner','default','audio/wav')
        self.assertIs(type(registry),MaterialRegistry)
        self.assertIs(registry.state.guard,mm.guard)
        self.assertTrue(registry.canonical_reads)
        for receipt in (direct,typed):
            ref = MaterialRef.from_dict(receipt['material_ref'])
            self.assertEqual(registry.lookup(ref.blob_ref),ref)
            self.assertEqual(registry.resolve(ref).read_bytes(),buf.getvalue())
            self.assertEqual(registry.resolve_canonical(ref).read_bytes(),buf.getvalue())
        # Existing ASR completion takes the guard first and then Store. A
        # concurrent registry reader must wait outside Store, not invert order.
        import threading
        entered, done = threading.Event(), threading.Event()
        def reader():
            entered.set(); self.materials._registry('owner','default','audio/wav'); done.set()
        with mm.guard.writer():
            thread = threading.Thread(target=reader); thread.start(); self.assertTrue(entered.wait(2))
            self.assertFalse(done.wait(.1))
            self.assertTrue(f.store._lock.acquire(timeout=2))
            f.store._lock.release()
        thread.join(5); self.assertTrue(done.is_set())

    def test_fixed_submit_replay_wrong_session_and_shared_blob_rollback(self):
        import base64
        from adapters.multimodal.ui26_materials import DocumentRegistry
        f = self.fixture
        raw = b'<html><body>shared fixture</body></html>'
        existing = f.store.put_blob(raw, 'text/html')
        def payload(key):
            return dict(session_id=f.sid, request_key=key, original_name='x.html', declared_mime='text/html',
                        content_base64=base64.b64encode(raw).decode('ascii'))
        def fence(): return f.host.capture_authority(self.auth, f.sid)
        with patch.object(DocumentRegistry, 'register', side_effect=OSError('injected')):
            with self.assertRaises(OSError): self.materials.upload_c1(payload('shared-fail'), self.auth, fence())
        self.assertTrue((Path(f.store.blob_dir)/existing['sha256']).exists())
        self.assertEqual(1, f.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
        first = self.materials.upload_c1(payload('same-key'), self.auth, fence())
        replay = self.materials.upload_c1(payload('same-key'), self.auth, fence())
        self.assertEqual(first, replay)
        wrong = dict(payload('wrong-session'), session_id='another-session')
        with self.assertRaises(Exception): self.materials.upload_c1(wrong, self.auth, fence())

    def test_interrupted_rollback_journal_recovers_before_registry_read(self):
        import base64
        import adapters.multimodal.ui26_materials as mm
        f = self.fixture
        raw = b'<html><body>interrupted</body></html>'
        payload = dict(session_id=f.sid, request_key='interrupted-rollback', original_name='x.html',
                       declared_mime='text/html', content_base64=base64.b64encode(raw).decode('ascii'))
        original_register = mm.DocumentRegistry.register
        original_recover = mm.recover_attachment_registry_locked
        def registered_then_fail(registry, ref, content, *, category):
            original_register(registry, ref, content, category=category)
            raise OSError('interrupted before SQL commit')
        def interrupted_recovery(store, registry):
            if list(registry.root.glob('.attachment-commit-*.json')):
                raise OSError('interrupted cleanup')
            return original_recover(store, registry)
        with patch.object(mm.DocumentRegistry, 'register', registered_then_fail), \
             patch.object(mm, 'recover_attachment_registry_locked', side_effect=interrupted_recovery):
            with self.assertRaises(OSError):
                self.materials.upload_c1(payload, self.auth, f.host.capture_authority(self.auth, f.sid))
        self.assertEqual(0, f.store.conn.execute('SELECT count(*) FROM ui26_attachment_uploads').fetchone()[0])
        registry = self.materials._registry('owner','default','text/html')
        self.assertEqual([], list(registry.root.glob('.attachment-commit-*.json')))
        from adapters.multimodal.production import read_json
        self.assertEqual(0, len(read_json(registry.state.path)))
        self.assertEqual(0, len(list(Path(f.store.blob_dir).iterdir())))

    def test_lost_receipt_after_adoption_recovers_without_refetch(self):
        f=self.fixture
        req=dict(session_id=f.sid,request_key='lost-response',text='https://www.iana.org/domains/reserved',requested_outputs=[])
        save=self.service._save
        def interrupted(identity,sid,key,generation,state,receipt):
            if state=='preview': raise OSError('simulated lost response after adoption')
            return save(identity,sid,key,generation,state,receipt)
        with patch.object(self.service,'_save',side_effect=interrupted):
            with self.assertRaises(OSError): self.service.call('create',req,self.auth)
        self.assertEqual(self.calls,1)
        recovered=self.service.call('create',req,self.auth)
        self.assertEqual(recovered['status'],'preview');self.assertTrue(recovered['material_ref'])
        self.assertEqual(self.calls,1)
