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
    from deploy.mimi_cli.mimi_asr_features import C1ASRActionJournal, NativeASRBrokerAdapter, LocalASRExecutor, LocalWhisperEngine
    from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
    from adapters.secretary_school.broker import BrokerServer, MaterialSourceClient, BrokerClient

@unittest.skipUnless(os.environ.get('MIMI_ASR_REAL_MODEL'), 'requires C1 fixture paths')
class C1BrokerSourceTest(unittest.TestCase):
    def test_real_held_source_and_disconnect(self):
        with tempfile.TemporaryDirectory(prefix='c1-held-',dir='/tmp') as d:
            root=Path(d).resolve(); scope=('person','daily'); owner=json.dumps(scope,separators=(',',':'))
            identity=dict(authenticated=True,principal=scope[0],profile=scope[1]); clock=lambda:1800000000
            ownership=None
            def current(_='live'):
                return dict(identity,allowed_sessions=ownership.sessions(identity))
            key=os.urandom(32); signer=None; verifier=None
            def resolve(o,c,p):
                return verifier if (o,c,p)==(owner,sid,scope[1]) and sid in ownership.sessions(identity) else None
            router=NativeASRScopeVerifier(identity_for=current,verifier_for=resolve,clock=clock)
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
            bindings=core.install_native_enterprise_bindings()
            core.configure_asr_completion(broker_socket=root/'broker.sock',mm_root=media,mm_control_root=control)
            core.start(); broker=BrokerServer(root/'broker.sock',NativeASRBrokerAdapter(authority,c1_asr_host_socket=root/'host.sock'),school_uid=os.geteuid());broker.start()
            try:
                app=f.App(root=f.I0,services={'attachments':materials});app.set_auth_provider(lambda _:current());f.attachment_feature.register(app)
                ext='webm' if os.environ.get('C1_ASR_TEST_WEBM') else 'wav'
                mime='audio/webm' if ext=='webm' else 'audio/wav'
                raw=Path('/tmp/mimi-asr-en.'+ext).read_bytes()
                status,upload=app.handle(f.Request('POST','/api/features/attachments/upload',{}, {},dict(session_id=sid,request_key='audio',original_name='audio.'+ext,declared_mime=mime,content_base64=base64.b64encode(raw).decode())))
                self.assertLess(status,300)
                service=f.ASRService(store,materials,None)
                service.call('prepare',dict(session_id=sid,request_key='job',upload_request_key='audio',draft_id='d',draft_revision=1,material_ref=upload['material_ref'],options={'_transcript_target':dict(mode='new',transcript_id='meeting-test',expected_revision=0)}),current())
                row=service._row((scope[0],scope[1],sid),'job');action=journal.record(identity,row,'submit')
                with authority.authenticated_action(action):
                    with authority.request('submit',row,current()):
                        source=authority._scope.get()['source']; held=source['held']
                        from datetime import datetime, timedelta, timezone
                        from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot, FencedAuthorityPort
                        expiry=datetime.now(timezone.utc)+timedelta(minutes=5)
                        grants=(Grant('customer',scope[0],'owner','enterprise_meetings','asr_archive_commit','execute',expiry,False),
                                Grant('customer',scope[0],'owner','transcript','meeting-test','write',expiry,False))
                        policy=FencedAuthorityPort(AuthoritySnapshot(scope[0],True,grants),core.notification_fence)
                        bindings.register(held.binding,customer='customer',principal=scope[0],session=sid,
                            generation=action['generation'],role='owner',authority=policy)
                        engine=LocalWhisperEngine(os.environ['MIMI_ASR_REAL_MODEL'])
                        result=LocalASRExecutor(authority,engine)(row,current(),resume=False)
                        self.assertEqual(result['status'],'ok',result)
                        self.assertEqual(result['data']['transcript_receipt']['outcome'],'saved')
                        self.assertTrue(result['evidence_refs'])
                        stored=store.conn.execute("SELECT revision,segments_json FROM enterprise_transcript_revisions WHERE domain_id=? AND transcript_id=?",('customer','meeting-test')).fetchone()
                        self.assertEqual(stored[0],1)
                        self.assertIn('hello world',stored[1].lower())
                        with broker.server.extraction_preparations.lock:
                            self.assertEqual(len(broker.server.extraction_preparations.rows),1)
                            handle=next(iter(broker.server.extraction_preparations.rows))
                        lookup=BrokerClient(root/'broker.sock').call_sync('native_extraction_completion_lookup',dict(handle=handle),{})['data']
                        self.assertEqual(lookup['arguments']['options'],json.loads(row['options']))
                        from assisthub_core.core_protocol import CoreClient, CoreError
                        with self.assertRaises(CoreError):
                            CoreClient(root/'host.sock').call('asr_archive_commit',dict(handle=handle,transcript_id='other',expected_revision=0))
                        policy.replace(AuthoritySnapshot(scope[0],True,()))
                        with self.assertRaises(CoreError):
                            CoreClient(root/'host.sock').call('asr_archive_commit',dict(handle=handle,transcript_id='meeting-test',expected_revision=0))
                        self.assertEqual(store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0],1)
                authority.close()
                import time
                deadline=time.monotonic()+3
                while time.monotonic()<deadline:
                    with core.services.material_authority.lock:
                        try: core.services.material_authority._grant(held.binding)
                        except PermissionError: break
                    time.sleep(.01)
                else: self.fail('source survived broker disconnect')
            finally:
                broker.stop();core.stop();db.close()
