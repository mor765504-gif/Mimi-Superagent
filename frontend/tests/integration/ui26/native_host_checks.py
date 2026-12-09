"""Actual shared app/native stores. No provider, model or authority substitute.

UI26_NATIVE_ROOT selects only the explicitly staged, pinned Hermes source copy.
The MM positive processing gate remains pending the native browser-source issuer.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
import wave

ROOT=Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0]=[str(ROOT),str(BACKEND),str(BACKEND/'core'),
             os.environ['UI26_NATIVE_ROOT']]
from hermes_state import SessionDB
from test_candidate import CandidateCase
from isolated_host import build, SCOPE
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from adapters.multimodal import production as p
from adapters.multimodal.service import processing_binding
from adapters.capability_contracts import MaterialRef
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from deploy.mimi_cli.ui26_host import NativeMMHost
from server.shared.ui26_host import create_application
from server.app import Request


class NormalNativeSession(CandidateCase):
    def build(self, host, root, state):
        self.native_db=SessionDB(state/'native.db')
        app,cleanup=build(host,root,state,host_ports={'native_session_stores':{SCOPE:self.native_db}})
        def close():
            cleanup();self.native_db.close()
        return app,close

    def test_create_grants_native_owner_and_rechecks_after_reopen_and_revoke(self):
        result=self.ok('/api/features/target_role/sessions',{'title':'Native owned'})
        sid=result['session']['id']
        native=self.native_db.get_session(sid)
        self.assertEqual((native['user_id'],native['profile_name']),SCOPE)
        self.assertIn(sid,[row['id'] for row in self.ok('/api/features/target_role/sessions')['data']])
        self.native_db.close()
        self.native_db.__init__(self.state/'native.db')
        self.ok('/api/features/target_role/sessions/'+sid+'/messages')
        for endpoint,extra in (('items',{'members':['mimi']}),('sides',{})):
            item=self.ok('/api/features/groups/'+endpoint,dict(name='Core '+endpoint,request_key=endpoint,**extra))['item']
            group_sid=item['session_id']
            self.assertIn(group_sid,self.ok('/api/context')['auth']['allowed_sessions'])
            self.assertIsNone(self.native_db.get_session(group_sid)['user_id'])
            self.ok('/api/features/groups/items/'+item['resource_id'],
                dict(expected_version=item['version'],request_key='delete-'+endpoint),method='DELETE')
            self.assertNotIn(group_sid,self.ok('/api/context')['auth']['allowed_sessions'])
            self.assertIn(sid,self.ok('/api/context')['auth']['allowed_sessions'])
        self.native_db._execute_write(lambda conn:conn.execute('UPDATE sessions SET user_id=? WHERE id=?',('foreign',sid)))
        status,_=self.request('/api/features/target_role/sessions/'+sid+'/messages')
        self.assertEqual(status,403)
        status,_=self.request('/api/features/target_role/sessions',{'title':'forged','id':sid})
        self.assertEqual(status,400)


class MMNativeRoots(unittest.TestCase):
    def test_shared_registry_prepare_reopen_and_native_authority_gap(self):
        with tempfile.TemporaryDirectory(prefix='u26-mm-',dir='/tmp') as directory:
            state=Path(directory).resolve();owner=json.dumps(['p','secretary-school'],separators=(',',':'))
            scope=('p','secretary-school');identity=dict(authenticated=True,principal=scope[0],profile=scope[1],allowed_sessions=['s'])
            root=state/'materials'/hashlib.sha256(owner.encode()).hexdigest()/'media'
            control=state/'mm-control'
            (state/'materials').mkdir(mode=0o700)
            root.parent.mkdir(mode=0o700)
            root.mkdir(mode=0o700);control.mkdir(mode=0o700)
            mm=p.MMJobStore(root,control_root=control)
            mm.guard.initialize_live()  # only this newly empty synthetic root
            store=Store(state/'core.db',state/'blobs')
            host=CoreServiceHost(store,scopes={},material_turn_verifier=TurnVerifier(b't'*32,owner=owner,chat='s'))
            stage=state/'stage';stage.mkdir(mode=0o700);host.material_staging_dir=str(stage)
            signer=TurnSigner(b't'*32,owner=owner,chat='s')
            connection,peer=socket.socketpair()
            provider_calls=[]
            class ExternalProvider:
                def request(self,*args):
                    provider_calls.append(args);raise AssertionError('Authorization must precede provider')
            provider=ExternalProvider()
            authority=host.material_authority
            class NativeProcessingPort:
                def begin(self,envelope,*,binding):
                    return authority.call('processing_begin',dict(envelope=envelope,binding=binding),connection)
                def check(self,**args):return authority.call('processing_check',args,connection)
                def release(self,**args):return authority.call('processing_release',args,connection)
            def context(auth,row):
                mm.guard.authorize_attempt(row['attempt_id']) # explicit isolated host admission
                native=p.ProcessingHostContext(owner,'s',scope[1],'isolated-host',row['task_ref'],row['attempt_id'])
                return dict(native.to_dict(),blob_root=root,job_store=mm,client=provider,
                    processing_authority=NativeProcessingPort(),asr_sync_max_duration_s=60,asr_sync_max_bytes=10**7)
            def grants(ctx,args):
                ref=MaterialRef.from_dict(args['material_ref'])
                binding=processing_binding(ctx,ref,'transcribe_audio',args,ctx['attempt_id'],mm.guard.status()['store_epoch'])
                event=dict(sender=owner,chat='s',profile=scope[1],event_id='synthetic-explicit-processing',text='Process isolated original')
                payload=dict(binding=binding,allowed_actions=['dispatch','resume','release'],
                    consent=dict(kind='explicit_processing_approval',event_id=event['event_id'],action='transcribe_audio'))
                return {'_processing_turn':dict(payload=payload,credential=signer.issue(event,'processing_issue',payload))}
            bindings={scope:dict(store=mm,context_factory=context,grants=grants)}
            try:
                app=create_application(host,root=ROOT,identity_for=lambda selector:identity,
                    verify_session=lambda request:'selected',native_for=lambda auth:None,selectors={scope:'selected'},
                    materials=dict(registry_root=state/'materials',allowed_mimes=['audio/wav']),mm_bindings=bindings)
                raw=io.BytesIO()
                with wave.open(raw,'wb') as wav:
                    wav.setparams((1,2,48000,0,'NONE','not compressed'));wav.writeframes(b'\0\0'*480)
                def request(path,body):
                    status,response=app.handle(Request('POST',path,query={},headers={},json=body))
                    self.assertLess(status,300,response)
                    return response
                upload=request('/api/features/attachments/upload',dict(session_id='s',request_key='audio',
                    original_name='recording.wav',declared_mime='audio/wav',content_base64=base64.b64encode(raw.getvalue()).decode()))
                self.assertEqual(upload['status'],'registered')
                registry=app.services['attachments']._registry(*scope,mime='audio/wav')
                self.assertIs(registry.state.guard,mm.guard)
                self.assertEqual(registry.content(MaterialRef.from_dict(upload['material_ref'])),raw.getvalue())
                receipt=request('/api/features/asr/prepare',dict(session_id='s',request_key='asr',upload_request_key='audio',
                    draft_id='original-draft',draft_revision=1,material_ref=upload['material_ref'],options={}))
                self.assertEqual(receipt['state'],'prepared');self.assertFalse(provider_calls)
                # Existing Core native issuer accepts only its own held school-lark
                # sources. The actual U09 browser MaterialRef must not be rewritten.
                challenge=authority.call('challenge',{},connection)
                event=dict(sender=owner,chat='s',profile=scope[1],event_id='synthetic-upload',text='Read exact original')
                payload=dict(challenge=challenge,materials=[upload['material_ref']],actions=['read'])
                with self.assertRaisesRegex(PermissionError,'exact_current_original_required'):
                    authority.call('issue',dict(payload=payload,credential=signer.issue(event,'material_issue',payload)),connection)
                result=request('/api/features/asr/submit',dict(session_id='s',request_key='asr'))
                self.assertEqual(result['state'],'needs_authorization',result)
                self.assertFalse(provider_calls)
                from adapters.multimodal.ui26_asr import ASRService
                reopened=ASRService(store,app.services['attachments'],app.services['ui26.mm_host'].executor)
                self.assertEqual(reopened.call('jobs',{'session_id':'s'},identity)['jobs'][0]['attempt_id'],receipt['attempt_id'])
                again=NativeMMHost(state/'materials',bindings)
                self.assertIs(again.bindings[scope]['store'],mm)
                with self.assertRaises(Exception):mm.guard.initialize_live()
                self.assertEqual(registry.content(MaterialRef.from_dict(upload['material_ref'])),raw.getvalue())
            finally:
                authority.close();connection.close();peer.close();store.close()


if __name__=='__main__':unittest.main()
