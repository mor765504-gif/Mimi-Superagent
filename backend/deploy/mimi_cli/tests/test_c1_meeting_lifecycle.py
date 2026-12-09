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
class C1MeetingLifecycleTest(unittest.TestCase):
    def test_real_app_meeting_action(self):
        with tempfile.TemporaryDirectory(prefix='c1-held-',dir='/tmp') as d:
            root=Path(d).resolve(); scope=('person','daily'); owner=json.dumps(scope,separators=(',',':'))
            identity=dict(authenticated=True,principal=scope[0],profile=scope[1]); now=[1800000000]; clock=lambda:now[0]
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
            issuer_key=os.urandom(32)
            profiles=ProfilesHost(SimpleNamespace(store=store),selectors={scope:'live'},identity_for=lambda _:identity,
                scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                    clients={'default':object()},issuer_id='test',issuer_key=issuer_key)})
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
                engine=LocalWhisperEngine(os.environ['MIMI_ASR_REAL_MODEL']); calls=[]; actual=engine.transcribe
                def counted(*args,**kwargs):
                    calls.append(1); return actual(*args,**kwargs)
                engine.transcribe=counted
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
                status,result=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='job')))
                self.assertLess(status,300,result)
                self.assertEqual(result['state'],'completed',result)
                self.assertEqual(result['capability_result']['data']['transcript_receipt']['outcome'],'saved')
                self.assertTrue(result['capability_result']['evidence_refs'])
                stored=store.conn.execute('SELECT revision,segments_json FROM enterprise_transcript_revisions WHERE domain_id=? AND transcript_id=?',(enterprise.account,target['transcript_id'])).fetchone()
                self.assertEqual(stored[0],1)
                self.assertIn('hello world',stored[1].lower())
                from assisthub_core.core_protocol import CoreClient
                readback=CoreClient(root/'host.sock').enterprise_meetings(meeting.bindings[0], 'load_transcript', {'transcript_id':target['transcript_id']})['payload']
                self.assertEqual(readback['revision'],1)
                self.assertIn('hello world',readback['segments'][0]['text'].lower())
                self.assertEqual(len(db._read_all('SELECT * FROM ui26_asr_meeting_approvals')),1)
                for op in ('submit','resume'):
                    status,replay=app.handle(f.Request('POST','/api/features/asr/'+op,{}, {},dict(session_id=sid,request_key='job')))
                    self.assertEqual(replay['state'],'completed',replay)
                    self.assertEqual(replay['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
                self.assertEqual(len(calls),1)
                from dataclasses import replace
                from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
                provider=enterprise._meeting_asr_current[sid][2]; snapshot=provider.current()
                revoked=tuple(replace(g,revoked=True) if g.object_kind=='transcript' and g.action=='write' else g for g in snapshot.grants)
                provider.replace(AuthoritySnapshot(snapshot.principal,True,revoked))
                status,denied=app.handle(f.Request('POST','/api/features/asr/resume',{}, {},dict(session_id=sid,request_key='job')))
                self.assertEqual(denied['state'],'needs_authorization',denied)
                self.assertTrue(any(g.revoked for g in provider.current().grants if g.object_kind=='transcript' and g.action=='write'))
                status,reapproved=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='job')))
                self.assertEqual(reapproved['state'],'completed',reapproved)
                self.assertEqual(reapproved['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
                self.assertEqual(len(calls),1)
                # Expiry ends resume authority; only a new submit reapproves.
                now[0] += 301
                status,expired=app.handle(f.Request('POST','/api/features/asr/resume',{}, {},dict(session_id=sid,request_key='job')))
                self.assertEqual(expired['state'],'needs_authorization',expired)
                status,reapproved=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='job')))
                self.assertEqual(reapproved['state'],'completed',reapproved)
                self.assertEqual(reapproved['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
                self.assertEqual(len(calls),1)
                existing=dict(prepare,request_key='existing',meeting=dict(mode='existing',transcript_id=target['transcript_id']))
                status,res=app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},existing))
                self.assertLess(status,300,res)
                self.assertEqual(res['options']['_transcript_target'],dict(mode='existing',transcript_id=target['transcript_id'],expected_revision=1))
                status,second=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='existing')))
                self.assertEqual(second['state'],'completed',second)
                self.assertEqual(second['capability_result']['data']['transcript_receipt']['revision'],2)
                status,reprepared=app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},existing))
                self.assertEqual(reprepared['options']['_transcript_target']['expected_revision'],1)
                status,again=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='existing')))
                self.assertEqual(again['state'],'completed',again)
                self.assertEqual(again['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
                self.assertEqual(again['capability_result']['data']['transcript_receipt']['revision'],2)
                self.assertEqual(len(calls),2)
                # Fully reconstruct all owning hosts on the same durable stores.
                prior_refs=result['capability_result']['evidence_refs']
                second_refs=second['capability_result']['evidence_refs']
                meeting.close(); mount.close(); enterprise.close(); core.stop(); db.close()
                enterprise=MimiEnterprise(eroot,*scope,'b3176a19-1dab-4ae2-ae3d-5ce8e4870d6f')
                enterprise.material_turn_verifier.clock=clock
                router=MimiMediaVerifier(enterprise.material_turn_verifier,identity_for=current,verifier_for=resolve,clock=clock,is_asr_material=is_asr)
                core=CoreServer(root/'core.db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',material_turn_verifier=router)
                store=core.store; db=f.SessionDB(root/'native.db')
                profiles=ProfilesHost(SimpleNamespace(store=store),selectors={scope:'live'},identity_for=lambda _:identity,
                    scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,
                        clients={'default':object()},issuer_id='test',issuer_key=issuer_key)})
                svc=profiles.services[scope]
                ownership=C1NativeSessionOwnership(profiles,db,*scope);journal=C1ASRActionJournal(ownership);journal.install(identity)
                core.services.material_staging_dir=str(stage)
                mm=f.p.MMJobStore(media,control_root=control)
                materials=f.materials.AttachmentMaterials(core.services,registry_root=root/'materials',allowed_mimes=['audio/wav','audio/webm'])
                materials._registry_type=f.recovery_registry_factory(lambda _:mm)
                authority=NativeASRAuthority(core.services,materials,selector_for=lambda _:'live',identity_for=current,native_context=context,
                    signer_for_scope=lambda o,c,p:signer if resolve(o,c,p) else None,material_broker=root/'broker.sock',action_journal=journal,c1_asr_host_socket=root/'host.sock')
                enterprise.bind_core(core,media_verifier=router);bindings=enterprise.bindings
                core.configure_asr_completion(broker_socket=root/'broker.sock',mm_root=media,mm_control_root=control)
                bind_enterprise(core.services,bindings.session_context);core.start()
                app=f.App(root=f.I0,services={'attachments':materials,'mimi_profiles':profiles});app.set_auth_provider(lambda _:current());f.attachment_feature.register(app);f.asr_feature.register(app)
                enterprise.app=app;enterprise.ownership=ownership
                eid=SimpleNamespace(principal=scope[0],profile=scope[1],account=enterprise.account)
                enterprise._current_identity=lambda:eid;enterprise._expected_identity=eid
                mount=C1LocalASRMount(app,store,materials,authority,journal,engine);meeting=mount_meeting_asr(app,enterprise,mount)
                status,unapproved=app.handle(f.Request('POST','/api/features/asr/resume',{}, {},dict(session_id=sid,request_key='job')))
                self.assertEqual(unapproved['state'],'needs_authorization',unapproved)
                status,reprepared=app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},existing))
                self.assertEqual(reprepared['options']['_transcript_target']['expected_revision'],1)
                for key_name,revision in (('job',1),('existing',2)):
                    status,reopened=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key=key_name)))
                    self.assertEqual(reopened['state'],'completed',reopened)
                    self.assertEqual(reopened['capability_result']['data']['transcript_receipt']['outcome'],'replayed')
                    self.assertEqual(reopened['capability_result']['data']['transcript_receipt']['revision'],revision)
                    self.assertEqual(reopened['capability_result']['evidence_refs'],prior_refs if key_name=='job' else second_refs)
                self.assertEqual(len(calls),2)
                new_request=dict(prepare,request_key='another')
                status,other=app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},new_request))
                self.assertNotEqual(other['options']['_transcript_target']['transcript_id'],target['transcript_id'])
                status,new_result=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='another')))
                self.assertEqual(new_result['state'],'completed',new_result)
                self.assertEqual(new_result['capability_result']['data']['transcript_receipt']['revision'],1)
                self.assertEqual(len(calls),3)
                absent=dict(prepare,request_key='absent',meeting=dict(mode='existing',transcript_id='absent'))
                with self.assertRaises(ApiError):
                    app.handle(f.Request('POST','/api/features/asr/meeting/prepare',{}, {},absent))
                svc.revoke(port,route['route_id'],route['revision'])
                status,denied=app.handle(f.Request('POST','/api/features/asr/submit',{}, {},dict(session_id=sid,request_key='existing')))
                self.assertGreaterEqual(status,400,denied)
                self.assertEqual(store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],3)
                meeting.close();mount.close()
                self.assertNotIn('meeting_asr',app.services)
                self.assertNotIn('asr',app.services)
                self.assertFalse((root/'broker.sock').exists())
                self.assertFalse(any(route[1] == meeting.path for route in app.routes))
            finally:
                if 'meeting' in locals(): meeting.close()
                if 'mount' in locals(): mount.close()
                core.stop();db.close()
