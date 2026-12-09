import unittest
from unittest.mock import patch
from assisthub_core.asr_completion import ASRCompletion
class Constructor(unittest.TestCase):
 def test_delegated_constructor_never_opens_mm(self):
  class Store:notification_fence=object()
  class Authority:effect_fence=Store.notification_fence
  class Bindings:fence=Store.notification_fence;material_authority=Authority()
  with patch('assisthub_core.asr_completion.MMJobStore',side_effect=AssertionError('opened MM')):
   instance=ASRCompletion(Store(),Bindings(),delegated_only=True)
  self.assertIsNone(instance.jobs)

import copy,hashlib,tempfile
from pathlib import Path
from datetime import datetime,timedelta,timezone
from adapters.capability_contracts import MaterialRef,ProviderJob
from adapters.multimodal.service import processing_binding
from adapters.secretary_school.turn_auth import TurnVerifier
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreSession,CoreClient
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_meetings.asr_bridge import digest
from assisthub_core.service_host import ServiceRejected
from core.tests.test_processing_authority import ProcessingInputs
from core.tests.test_material_authority import event,material,KEY

class DelegatedRealCore(ProcessingInputs,unittest.TestCase):
 def setUp(self):
  self.inputs();self.tmp=tempfile.TemporaryDirectory(prefix='r336-');self.addCleanup(self.tmp.cleanup);root=Path(self.tmp.name).resolve()
  self.core=CoreServer(root/'db',root/'blobs',root/'w',host_socket_path=root/'h',material_turn_verifier=TurnVerifier(KEY,owner='owner',chat='chat',clock=lambda:self.now[0]))
  self.bindings=self.core.install_native_enterprise_bindings();self.core.start();self.addCleanup(self.core.stop)
  self.source=CoreSession(root/'h').connect();self.addCleanup(self.source.close);self.host=CoreClient(root/'h')
  self.ref=dict(material(),mime='audio/wav',original_name='fixture.wav');challenge=self.source.material_authority('challenge',{})
  self.native=self.source.material_authority('issue',self.signed(dict(challenge=challenge,materials=[self.ref],actions=['read']),'material_issue',event()))
  grants=(Grant('customer','owner','owner','transcript','meeting','write',datetime.now(timezone.utc)+timedelta(hours=1),False),)
  grants+=(Grant('customer','owner','owner','enterprise_meetings','asr_archive_commit','execute',datetime.now(timezone.utc)+timedelta(hours=1),False),)
  self.authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),self.core.notification_fence)
  self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)
  target=dict(mode='new',transcript_id='meeting',expected_revision=0);args=dict(material_ref=self.ref,options={'_transcript_target':target});ref=MaterialRef.from_dict(self.ref)
  self.bound=processing_binding(dict(owner_ref='owner',chat_id='chat',profile_ref='secretary-school',host_ref='synthetic-native-host',task_ref=self.native['task']),ref,'transcribe_audio',args,'attempt','epoch')
  grant=self.host.material_authority('processing_begin',self.begin_args());self.ticket=grant['ticket']
  read=dict(binding=self.native,material=self.ref,action='read',tool='transcribe_audio',arguments=args)
  self.read_ticket=self.host.material_authority('begin',self.signed(read,'material_read',event()))['ticket']
  self.lookup=dict(preparation=dict(source_binding=self.native,material=self.ref,processing_ticket=self.ticket,processing_binding=self.bound),arguments=args)
  result={'transcripts':[{'text':'hello','sentences':[{'text':'hello','begin_time':0,'end_time':500}]}]}
  artifact='blob:result-'+hashlib.sha256(b'attempt').hexdigest()+'.json'
  job=ProviderJob(self.native['task'],'attempt','provider-job','bailian','qwen3-asr-flash-filetrans','succeeded',(artifact,),()).to_dict()
  coverage=dict(version='filetrans-input/1',store_id='store',attempt='attempt',task_ref=self.native['task'],original=self.ref,provider_binding_sha256='f'*64,provider_job_id='provider-job',input=dict(source_sha256=self.ref['sha256'],frame_count=8000,sample_rate=8000,channels=1,sample_width=2),parts=[dict(start_frame=0,end_frame=8000,input_sha256=self.ref['sha256'])],completion_sha256=digest(result))
  meta=dict(processing_binding=copy.deepcopy(self.bound),phase='archived',material_ref=self.ref,result=result,gaps=[],track_ids=[0],binding_fingerprint='f'*64,filetrans_input={k:v for k,v in coverage.items() if k!='completion_sha256'},input_coverage=coverage)
  self.view=dict(store_id='store',store_epoch='epoch',attempt_id='attempt',task_ref=self.native['task'],target='meeting',original=self.ref,archived_result=result,frame_count=8000,sample_rate=8000,provider_job_id='provider-job',job=job,metadata=meta,input_coverage=coverage)
  self.request=dict(handle='a'*64,transcript_id='meeting',expected_revision=0)
  self.adapter=ASRCompletion(self.core.store,self.bindings,delegated_only=True)
 def invoke(self,view=None,check=None,lookup=None,request=None):
  v=copy.deepcopy(self.view if view is None else view)
  return self.adapter.call_delegated(request or self.request,view=v,check=check or (lambda:copy.deepcopy(v)),completion_lookup=lookup or (lambda h:copy.deepcopy(self.lookup)))
 def count(self):
  with self.core.store._lock:return self.core.store.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0]
 def test_commit_and_replay(self):
  self.assertEqual(self.invoke(),dict(outcome='saved',transcript_id='meeting',revision=1));self.assertEqual(self.invoke(),dict(outcome='replayed',transcript_id='meeting',revision=1));self.assertEqual(self.count(),1)
 def test_view_changes_during_transaction_rolls_back(self):
  n=[0]
  def changed():
   n[0]+=1;v=copy.deepcopy(self.view)
   if n[0]>=5:
    self.assertTrue(self.core.store.conn.in_transaction);self.assertEqual(self.count(),1);v['frame_count']=1
   return v
  with self.assertRaises(ServiceRejected):self.invoke(check=changed)
  self.assertEqual(self.count(),0)
 def test_revoked_authority_rolls_back(self):
  n=[0]
  def revoked():
   n[0]+=1
   if n[0]==5:
    self.assertTrue(self.core.store.conn.in_transaction);self.assertEqual(self.count(),1);self.authority.replace(AuthoritySnapshot('owner',True,()))
   return copy.deepcopy(self.view)
  with self.assertRaises(ServiceRejected):self.invoke(check=revoked)
  self.assertEqual(self.count(),0)
 def test_unapproved_target_and_origin_deny(self):
  v=copy.deepcopy(self.view);v['metadata']['processing_binding']['arguments_sha256']='0'*64
  with self.assertRaises(ServiceRejected):self.invoke(view=v)
  req=dict(self.request,transcript_id='other')
  with self.assertRaises(ServiceRejected):self.invoke(request=req)
  self.assertEqual(self.count(),0)

 def test_cas_conflict_is_atomic(self):
  from assisthub_core.enterprise_meetings.transcript import Segment,save_revision_result
  from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
  with self.core.store._lock:
   self.core.store.conn.execute('BEGIN IMMEDIATE')
   result=save_revision_result(SQLiteTranscriptRepository(self.core.store.conn,'customer'),'meeting',0,(Segment('old',0,1),),version='c-m/1.0')
   self.core.store.conn.commit()
  self.assertEqual(result['outcome'],'success')
  self.assertEqual(self.invoke(),{'outcome':'revision_conflict'});self.assertEqual(self.count(),0)
 def test_processing_expiry_before_commit_rolls_back(self):
  n=[0]
  def expired():
   n[0]+=1
   if n[0]==5:
    self.assertTrue(self.core.store.conn.in_transaction);self.assertEqual(self.count(),1);self.now[0]+=1000
   return copy.deepcopy(self.view)
  with self.assertRaises(ServiceRejected):self.invoke(check=expired)
  self.assertEqual(self.count(),0)
 def test_wrong_frame_or_epoch_denied(self):
  for k in ('frame_count','store_epoch'):
   v=copy.deepcopy(self.view);v[k]=1 if k=='frame_count' else 'wrong'
   with self.assertRaises(ServiceRejected):self.invoke(view=v)
  self.assertEqual(self.count(),0)
 def test_processing_stop_denies(self):
  payload=dict(ticket=self.ticket,binding=self.bound)
  self.host.material_authority('processing_revoke',self.signed(payload,'processing_revoke',event('stop-processing','/stop')))
  with self.assertRaises(ServiceRejected):self.invoke()
  self.assertEqual(self.count(),0)
 def test_source_eof_denies(self):
  self.source.close()
  with self.assertRaises(ServiceRejected):self.invoke()
  self.assertEqual(self.count(),0)
 def test_reapproval_resumes_same_attempt(self):
  args=copy.deepcopy(self.lookup['arguments']);args['options']['job_ref']='attempt'
  next_binding=processing_binding(dict(owner_ref='owner',chat_id='chat',profile_ref='secretary-school',host_ref='synthetic-native-host',task_ref=self.native['task']),MaterialRef.from_dict(self.ref),'transcribe_audio',args,'attempt','epoch')
  grant=self.host.material_authority('processing_begin',self.begin_args(binding=next_binding,who=event('approval-resume','Approve resume')))
  self.lookup['arguments']=args;self.lookup['preparation'].update(processing_binding=next_binding,processing_ticket=grant['ticket'],action='resume')
  self.assertEqual(self.invoke()['outcome'],'saved');self.assertEqual(self.invoke()['outcome'],'replayed');self.assertEqual(self.count(),1)

 def test_read_release_denies(self):
  self.host.material_authority('release',dict(ticket=self.read_ticket,binding=self.native,material=self.ref,action='read'))
  with self.assertRaises(ServiceRejected):self.invoke()
  self.assertEqual(self.count(),0)
 def test_out_of_bounds_result_denies_without_receipt(self):
  v=copy.deepcopy(self.view);result=copy.deepcopy(v['archived_result']);result['transcripts'][0]['sentences'][0]['end_time']=1500
  v['archived_result']=result;v['metadata']['result']=copy.deepcopy(result);v['input_coverage']['completion_sha256']=digest(result);v['metadata']['input_coverage']=copy.deepcopy(v['input_coverage'])
  self.assertEqual(self.invoke(view=v),{'outcome':'invalid_audio_bounds'});self.assertEqual(self.count(),0)

if __name__=='__main__':unittest.main(verbosity=2)
