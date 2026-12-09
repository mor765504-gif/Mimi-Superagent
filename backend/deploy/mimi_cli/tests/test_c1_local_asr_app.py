"""Isolated actual App, C1, native authority, MM and offline Whisper; no completion."""
import base64, hashlib, json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
if os.environ.get('MIMI_ASR_REAL_MODEL'):
    import test_native_authority as f
    from server.shared.profiles_host import ProfilesHost
    from assisthub_core.ui26_profiles import NativeReadback
    from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
    from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
    from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority, NativeASRScopeVerifier
    from deploy.mimi_cli.mimi_asr_features import (C1ASRActionJournal, C1ASRService, NativeASRBrokerAdapter, LocalWhisperEngine, LocalASRExecutor, C1LocalASRMount)

@unittest.skipUnless(os.environ.get('MIMI_ASR_REAL_MODEL'), 'offline model and fixture required')
class CurrentC1AppTest(unittest.TestCase):
    def test_current_actions_and_real_whisper(self):
        with tempfile.TemporaryDirectory(prefix='asr-c1-',dir='/tmp') as directory:
            root=Path(directory).resolve(); scope=('person','daily'); owner=json.dumps(list(scope),separators=(',',':'))
            store=f.Store(root/'core.db',root/'blobs'); db=f.SessionDB(root/'native.db'); port=object()
            identity=dict(authenticated=True,principal=scope[0],profile=scope[1])
            issuer_key=os.urandom(32)
            profiles=ProfilesHost(SimpleNamespace(store=store),selectors={scope:'live'},identity_for=lambda _:identity,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                    clients={'default':object()},issuer_id='test',issuer_key=issuer_key)})
            svc=profiles.services[scope]; reservation=svc.reserve('mimi','r'); attempt=svc.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
            route=svc.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid=route['native_sid']; db.create_session(sid,source='api_server',profile_name='default')
            ownership=C1NativeSessionOwnership(profiles,db,*scope); journal=C1ASRActionJournal(ownership);journal.install(identity)
            def current(_='live'): return dict(identity,allowed_sessions=ownership.sessions(identity))
            clock=lambda:1800000000; key=os.urandom(32)
            signer=TurnSigner(key,owner=owner,chat=sid,profile=scope[1],clock=clock)
            verifier=TurnVerifier(key,owner=owner,chat=sid,profile=scope[1],clock=clock)
            def resolve(o,c,p): return verifier if (o,c,p)==(owner,sid,scope[1]) and sid in ownership.sessions(identity) else None
            router=NativeASRScopeVerifier(identity_for=current,verifier_for=resolve,clock=clock)
            core=f.CoreServiceHost(store,scopes={},material_turn_verifier=router)
            stage=root/'stage';stage.mkdir(mode=0o700);core.material_staging_dir=str(stage)
            media=root/'materials'/hashlib.sha256(owner.encode()).hexdigest()/'media';media.mkdir(mode=0o700,parents=True)
            media.parent.chmod(0o700);media.parent.parent.chmod(0o700)
            control=root/'control';control.mkdir(mode=0o700)
            mm=f.p.MMJobStore(media,control_root=control);mm.guard.initialize_live()
            materials=f.materials.AttachmentMaterials(core,registry_root=root/'materials',allowed_mimes=['audio/wav','audio/webm'])
            materials._registry_type=f.recovery_registry_factory(lambda _:mm)
            def context(ident,row):
                return dict(f.p.ProcessingHostContext(owner,sid,scope[1],'c1-host',row['task_ref'],row['attempt_id']).to_dict(),
                    blob_root=mm.guard.root,job_store=mm,artifact_sink=mm.artifact_sink)
            authority=NativeASRAuthority(core,materials,selector_for=lambda _: 'live',identity_for=current,native_context=context,
                signer_for_scope=lambda o,c,p: signer if resolve(o,c,p) else None, material_broker=root/'broker.sock',action_journal=journal)
            engine=LocalWhisperEngine(os.environ['MIMI_ASR_REAL_MODEL'])
            app=f.App(root=f.I0,services={'attachments':materials});app.set_auth_provider(lambda _:current())
            mount=C1LocalASRMount(app,store,materials,authority,journal,engine)
            try:
                counts=[]; old=engine.transcribe
                def transcribe(*args,**kwargs):counts.append(1);return old(*args,**kwargs)
                engine.transcribe=transcribe
                f.attachment_feature.register(app); f.asr_feature.register(app)
                def call(path,body):return app.handle(f.Request('POST','/api/features/'+path,{}, {},body))
                original_refs={}
                for lang,ext,mime,expected in [('en','wav','audio/wav','hello world'),('en','webm','audio/webm','hello world'),('zh','wav','audio/wav','你好世界')]:
                    ident=lang+ext;raw=Path('/tmp/mimi-asr-'+lang+'.'+ext).read_bytes()
                    status,up=call('attachments/upload',dict(session_id=sid,request_key='u'+ident,original_name=ident+'.'+ext,declared_mime=mime,content_base64=base64.b64encode(raw).decode()));self.assertLess(status,300,up)
                    if ident == 'enwav':
                        forged = dict(session_id=sid,request_key='forged',upload_request_key='u'+ident,draft_id='d',draft_revision=1,material_ref=up['material_ref'],options={'language':lang,'_transcript_target':dict(mode='new',transcript_id='meeting',expected_revision=0)})
                        status, denied = call('asr/prepare', forged)
                        self.assertEqual(status,403,denied)
                        self.assertEqual(denied['error']['code'],'native_transcript_target_untrusted')
                        self.assertEqual(store.conn.execute("SELECT count(*) FROM ui26_asr_jobs WHERE request_key='forged'").fetchone()[0],0)
                    original_refs[ident]=up['material_ref']
                    status,p=call('asr/prepare',dict(session_id=sid,request_key=ident,upload_request_key='u'+ident,draft_id='d',draft_revision=1,material_ref=up['material_ref'],options={'language':lang}));self.assertLess(status,300,p)
                    for op in ('submit','resume','submit'):
                        status,res=call('asr/'+op,dict(session_id=sid,request_key=ident));self.assertLess(status,300,res);self.assertEqual(res['state'],'completed',res)
                        self.assertIn(expected,res['capability_result']['data']['transcript_raw'].lower());self.assertTrue(res['capability_result']['evidence_refs'])
                self.assertEqual(len(counts),3)
                self.assertEqual(len(db._read_all('SELECT * FROM ui26_asr_actions')),9)
                # Reopen both persistent owners, reconstruct the C1 and ASR host,
                # and require a new authenticated submit before reading results.
                mount.close(); mount.close(); self.assertFalse((root/'broker.sock').exists()); self.assertNotIn('asr',app.services)
                core.material_authority.close(); db.close(); store.close()
                store=f.Store(root/'core.db',root/'blobs'); db=f.SessionDB(root/'native.db')
                profiles=ProfilesHost(SimpleNamespace(store=store),selectors={scope:'live'},identity_for=lambda _:identity,
                    scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                        clients={'default':object()},issuer_id='test',issuer_key=issuer_key)})
                svc=profiles.services[scope]
                ownership=C1NativeSessionOwnership(profiles,db,*scope); journal=C1ASRActionJournal(ownership)
                router=NativeASRScopeVerifier(identity_for=current,verifier_for=resolve,clock=clock)
                core=f.CoreServiceHost(store,scopes={},material_turn_verifier=router)
                core.material_staging_dir=str(stage)
                materials=f.materials.AttachmentMaterials(core,registry_root=root/'materials',allowed_mimes=['audio/wav','audio/webm'])
                materials._registry_type=f.recovery_registry_factory(lambda _:mm)
                authority=NativeASRAuthority(core,materials,selector_for=lambda _: 'live',identity_for=current,native_context=context,
                    signer_for_scope=lambda o,c,p: signer if resolve(o,c,p) else None,material_broker=root/'broker.sock',action_journal=journal)
                app=f.App(root=f.I0,services={'attachments':materials});app.set_auth_provider(lambda _:current())
                mount=C1LocalASRMount(app,store,materials,authority,journal,engine)
                f.attachment_feature.register(app); f.asr_feature.register(app)
                for ident in ('enwav','enwebm','zhwav'):
                    status,res=call('asr/resume',dict(session_id=sid,request_key=ident))
                    self.assertEqual(res['state'],'needs_authorization',res)
                    status,res=call('asr/submit',dict(session_id=sid,request_key=ident))
                    self.assertEqual(res['state'],'completed',res)
                    self.assertTrue(res['capability_result']['evidence_refs'])
                self.assertEqual(len(counts),3)
                from adapters.capability_contracts import MaterialRef
                ref=MaterialRef.from_dict(original_refs['enwav'])
                original=materials._registry(scope[0],scope[1],ref.mime).resolve(ref)
                intact=original.read_bytes()
                try:
                    original.write_bytes(intact[:-1] + bytes([intact[-1] ^ 1]))
                    status,denied=call('asr/resume',dict(session_id=sid,request_key='enwav'))
                    self.assertNotEqual(denied.get('state'),'completed',denied)
                finally:
                    original.write_bytes(intact)
                self.assertEqual(len(counts),3)
                status,_=call('asr/submit',dict(session_id='wrong',request_key='enwav'));self.assertGreaterEqual(status,400)
                svc.revoke(port,route['route_id'],route['revision'])
                status,_=call('asr/submit',dict(session_id=sid,request_key='enwav'));self.assertGreaterEqual(status,400)
            finally:
                mount.close(); core.material_authority.close();db.close();store.close()
