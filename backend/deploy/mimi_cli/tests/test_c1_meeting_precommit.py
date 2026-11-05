"""C1 ASR source issuance over the actual broker and held Core socket."""
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

if os.environ.get('MIMI_ASR_REAL_MODEL'):
    import test_native_authority as f
    from assisthub_core.server import CoreServer
    from assisthub_core.ui26_profiles import NativeReadback
    from server.shared.profiles_host import ProfilesHost
    from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
    from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority, NativeASRScopeVerifier
    from deploy.mimi_cli.mimi_asr_features import C1ASRActionJournal, C1LocalASRMount, LocalWhisperEngine, mount_meeting_asr
    from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
    from deploy.mimi_cli.mimi_media_features import MimiMediaVerifier
    from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
    from adapters.secretary_school.broker import BrokerServer, MaterialSourceClient, BrokerClient

@unittest.skipUnless(os.environ.get('MIMI_ASR_REAL_MODEL'), 'requires C1 fixture paths')
class C1MeetingPrecommitTest(unittest.TestCase):
    def test_real_app_meeting_action(self):
        with tempfile.TemporaryDirectory(prefix='c1-held-',dir='/tmp') as d:
            root=Path(d).resolve(); scope=('person','daily'); owner=json.dumps(scope,separators=(',',':'))
            identity=dict(authenticated=True,principal=scope[0],profile=scope[1]); clock=lambda:1800000000
            ownership=None
            def current(_='live'):
                return dict(identity,allowed_sessions=ownership.sessions(identity))
            key=os.urandom(32); signer=None; verifier=None
            def resolve(o,c,p):
                return verifier if (o,c,p)==(owner,sid,scope[1]) and sid in ownership.sessions(identity) else None
            eroot=root/'enterprise'; eroot.mkdir(mode=0o700)
            enterprise=MimiEnterprise(eroot,*scope,'b3176a19-1dab-4ae2-ae3d-5ce8e4870d6f')
            enterprise.material_turn_verifier.clock=clock
            def is_asr(binding):
                with core.services.material_authority.lock:
                    source=core.services.material_authority.grants.get(binding['selector'])
                    if source is None: raise ValueError('source_missing')
                    return 'ui26_asr' in source
            router=MimiMediaVerifier(enterprise.material_turn_verifier,identity_for=current,verifier_for=resolve,clock=clock,is_asr_material=is_asr)
            core=CoreServer(root/'core.db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',material_turn_verifier=router)
            store=core.store; db=f.SessionDB(root/'native.db'); port=object()
            profiles=ProfilesHost(SimpleNamespace(store=store),selectors={scope:'live'},identity_for=lambda _:identity,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                    clients={'default':object()},issuer_id='test',issuer_key=os.urandom(32))})
            svc=profiles.services[scope]; reservation=svc.reserve('mimi','r'); attempt=svc.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
            route=svc.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid=route['native_sid']; db.create_session(sid,source='api_server',profile_name='default')
            ownership=C1NativeSessionOwnership(profiles,db,*scope); journal=C1ASRActionJournal(ownership);journal.install(identity)
            signer=TurnSigner(key,owner=owner,chat=sid,profile=scope[1],clock=clock)
            verifier=TurnVerifier(key,owner=owner,chat=sid,profile=scope[1],clock=clock)
            stage=root/'stage';stage.mkdir(mode=0o700);core.services.material_staging_dir=str(stage)
            media=root/'materials'/hashlib.sha256(owner.encode()).hexdigest()/'media';media.mkdir(mode=0o700,parents=True)
            media.parent.chmod(0o700);media.parent.parent.chmod(0o700)
            control=root/'control';control.mkdir(mode=0o700);mm=f.p.MMJobStore(media,control_root=control);mm.guard.initialize_live()
            materials=f.materials.AttachmentMaterials(core.services,registry_root=root/'materials',allowed_mimes=['audio/wav','audio/webm'])
            materials._registry_type=f.recovery_registry_factory(lambda _:mm)
            def context(ident,row):
                return dict(f.p.ProcessingHostContext(owner,sid,scope[1],'c1-host',row['task_ref'],row['attempt_id']).to_dict(),
                    blob_root=mm.guard.root,job_store=mm,artifact_sink=mm.artifact_sink)
            authority=NativeASRAuthority(core.services,materials,selector_for=lambda _:'live',identity_for=current,native_context=context,
                signer_for_scope=lambda o,c,p:signer if resolve(o,c,p) else None,material_broker=root/'broker.sock',action_journal=journal,c1_asr_host_socket=root/'host.sock')
            enterprise.bind_core(core,media_verifier=router)
            bindings=enterprise.bindings
            core.configure_asr_completion(broker_socket=root/'broker.sock',mm_root=media,mm_control_root=control)
            from deploy.mimi_cli.enterprise_service import bind_enterprise
            bind_enterprise(core.services,bindings.session_context)
            core.start()
            try:
                app=f.App(root=f.I0,services={'attachments':materials,'mimi_profiles':profiles});app.set_auth_provider(lambda _:current());f.attachment_feature.register(app);f.asr_feature.register(app)
                enterprise.app=app;enterprise.ownership=ownership
                eid=SimpleNamespace(principal=scope[0],profile=scope[1],account=enterprise.account)
                enterprise._current_identity=lambda:eid;enterprise._expected_identity=eid
                engine=LocalWhisperEngine(os.environ['MIMI_ASR_REAL_MODEL'])
                mount=C1LocalASRMount(app,store,materials,authority,journal,engine)
                meeting=mount_meeting_asr(app,enterprise,mount)
                ext='webm' if os.environ.get('C1_ASR_TEST_WEBM') else 'wav'
                mime='audio/webm' if ext=='webm' else 'audio/wav'
                raw=Path('/tmp/mimi-asr-en.'+ext).read_bytes()
                status,upload=app.handle(f.Request('POST','/api/features/attachments/upload',{}, {},dict(session_id=sid,request_key='audio',original_name='audio.'+ext,declared_mime=mime,content_base64=base64.b64encode(raw).decode())))
                self.assertLess(status,300)
                forged=dict(session_id=sid,request_key='forged',upload_request_key='audio',draft_id='d',draft_revision=1,options={'_transcript_target':dict(mode='new',transcript_id='forged',expected_revision=0)},meeting=dict(mode='new'))
                from server.shared.transport import ApiError
                with self.assertRaises(ApiError):
                    app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},forged))
                prepare=dict(session_id=sid,request_key='job',upload_request_key='audio',draft_id='d',draft_revision=1,options={},meeting=dict(mode='new'))
                status,prepared=app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},prepare))
                self.assertLess(status,300,prepared)
                target=prepared['options']['_transcript_target']
                fault=os.environ['C1_MEETING_FAULT']
                import threading
                from dataclasses import replace
                from datetime import datetime, timedelta, timezone
                from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
                armed={'fired':False,'old':None,'path':None,'thread':None,'thread_error':None}
                original=core.services.asr_completion._archive
                def at_commit(*args,**kwargs):
                    if store.conn.in_transaction and not armed['fired']:
                        armed['fired']=True
                        if fault in ('original','archive'):
                            if fault=='original':
                                from adapters.capability_contracts import MaterialRef
                                ref=MaterialRef.from_dict(upload['material_ref'])
                                path=materials._registry(scope[0],scope[1],ref.mime).resolve(ref)
                            else:
                                row=store.conn.execute('SELECT attempt_id FROM ui26_asr_jobs WHERE request_key=?',('job',)).fetchone()
                                path=media/('result-'+hashlib.sha256(row[0].encode()).hexdigest()+'.json')
                            armed['path']=path;armed['old']=path.read_bytes()
                            data=armed['old'];path.write_bytes(data[:-1]+bytes([data[-1]^1]))
                        elif fault in ('grant','expiry'):
                            provider=enterprise._meeting_asr_current[sid][2]
                            snapshot=provider.current()
                            grants=tuple(replace(g, revoked=True) if fault=='grant' and g.object_kind=='transcript' and g.action=='write'
                                else replace(g, expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)) if fault=='expiry' and g.object_kind=='transcript' and g.action=='write'
                                else g for g in snapshot.grants)
                            provider.replace(AuthoritySnapshot(snapshot.principal,True,grants))
                        elif fault=='c1':
                            started=threading.Event()
                            def revoke():
                                started.set()
                                try: svc.revoke(port,route['route_id'],route['revision'])
                                except BaseException as exc: armed['thread_error']=exc
                            armed['thread']=threading.Thread(target=revoke);armed['thread'].start()
                            if not started.wait(2): raise RuntimeError('revoke_not_started')
                            armed['thread'].join(.1)
                            if not armed['thread'].is_alive(): raise RuntimeError('revoke_did_not_wait_for_commit')
                    return original(*args,**kwargs)
                core.services.asr_completion._archive=at_commit
                if fault == 'c1_before':
                    original_commit=authority.commit_meeting_completion
                    def revoke_before_commit(handle,target):
                        parent=core.services.material_authority
                        binding=authority._scope.get()['source']['binding']
                        with parent.lock:
                            reads=[(ticket,dict(row)) for ticket,row in parent.tickets.items() if row['binding']==binding]
                            processing=[(ticket,dict(row)) for ticket,row in parent.processing.tickets.items() if row['source_binding']==binding]
                        self.assertTrue(reads);self.assertTrue(processing)
                        ticket,read=reads[0]
                        self.assertEqual(parent.call('check',dict(ticket=ticket,binding=binding,material=json.loads(read['material']),action='read'),None),{'allowed':True})
                        ticket,proc=processing[0]
                        self.assertEqual(parent.call('processing_check',dict(ticket=ticket,binding=json.loads(proc['binding']),action='release'),None),{'allowed':True})
                        armed['fired']=True
                        svc.revoke(port,route['route_id'],route['revision'])
                        return original_commit(handle,target)
                    authority.commit_meeting_completion=revoke_before_commit
                try:
                    status,result=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='job')))
                finally:
                    if armed['path'] is not None: armed['path'].write_bytes(armed['old'])
                self.assertTrue(armed['fired'],'fault must occur during real Core transaction')
                if fault=='c1':
                    armed['thread'].join(5)
                    self.assertFalse(armed['thread'].is_alive())
                    self.assertIsNone(armed['thread_error'])
                    if status < 400:
                        self.assertIn(result['state'],('completed','needs_authorization'),result)
                    else:
                        self.assertIn('error',result)
                    status,denied=app.handle(f.Request('POST','/api/features/asr/resume',{}, {},dict(session_id=sid,request_key='job')))
                    self.assertGreaterEqual(status,400,denied)
                    self.assertEqual(store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],1)
                else:
                    if status < 400:
                        self.assertNotEqual(result['state'],'completed',result)
                    else:
                        self.assertIn('error',result)
                    self.assertEqual(store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],0)
                meeting.close();mount.close()
            finally:
                if 'meeting' in locals(): meeting.close()
                if 'mount' in locals(): mount.close()
                core.stop();db.close()
