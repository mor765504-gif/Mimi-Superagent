"""Real Core socket/Store operation intersections; no external generator/service."""
import hashlib
import unittest
from unittest.mock import patch
from datetime import timedelta
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
from deploy.mimi_cli.enterprise_binding import TrustedProjection
from assisthub_core.service_host import ServiceRejected
from core.tests import test_enterprise_host as base
from core.tests import test_d03_asr_delegated336 as asr

class MeetingOperationTests(unittest.TestCase):
 def setUp(self):
  self.f=base.EnterpriseSocketTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
  self.generations=[]
  self.service=self.f.bind(minutes_generator=lambda items:self.generations.append(items) or dict(decisions=[],disagreements=[],unresolved=[],actions=[dict(text='Follow up',segment_indices=[0])]))
  self.segment=dict(text='hello',start_ms=0,end_ms=20)
 def replace(self,grants):
  f=self.f;f.value=TrustedProjection(f.binding,'owner',AuthoritySnapshot('alice',True,tuple(grants)))
 def remove(self,*ops):
  self.replace(g for g in self.f.value.authority.grants if not(g.object_kind=='enterprise_meetings' and g.object_id in ops))
 def save(self):return self.f.call('meetings','save_transcript',dict(transcript_id='meeting',expected_revision=0,segments=[self.segment]))
 def prepared(self):
  self.save();view=self.f.call('meetings','get_minutes',dict(transcript_id='meeting',revision=1))['payload']
  from assisthub_core.enterprise_meetings.action_repository import encode
  proposal=hashlib.sha256(encode(['meeting',1,view['sections']['actions'][0]]).encode()).hexdigest()
  self.replace(self.f.value.authority.grants+tuple(Grant('customer-a','alice','owner','meeting_action',proposal,action,self.f.now+timedelta(days=1),False) for action in ('read','write')))
  return dict(idempotency_key='confirmed',minute=dict(text='Follow up',sources=[dict(transcript_id='meeting',revision=1,**self.segment)]),assignee='alice',deadline='2026-11-30')
 def test_object_grants_without_operation_never_reach_reader_or_effect(self):
  self.remove('save_transcript','load_transcript','get_minutes','confirm_action','receipt','receipt_by_key')
  operations=self.f.client.enterprise_access('trusted')
  self.assertEqual(operations['operations']['save_transcript'],'available')
  self.assertTrue(all(value is False for value in operations['permissions']['meetings'].values()))
  before=list(self.f.server.store.conn.iterdump())
  for op,args in (('save_transcript',dict(transcript_id='meeting',expected_revision=0,segments=[])),('load_transcript',{'transcript_id':'meeting'}),('get_minutes',{'transcript_id':'meeting','revision':1}),('confirm_action',{}),('receipt',{'receipt_id':'fake'}),('receipt_by_key',{'idempotency_key':'fake'})):
   with self.subTest(op=op),patch.object(self.service,'_meeting',side_effect=AssertionError('protected provider')),patch.object(self.service,'_confirmation',side_effect=AssertionError('protected receipt')):
    self.f.error('SERVICE_REJECTED',lambda:self.f.call('meetings',op,args))
    with self.assertRaises(ServiceRejected):self.service._call('meetings',dict(selector='trusted',operation=op,args=args))
  self.assertEqual(list(self.f.server.store.conn.iterdump()),before);self.assertEqual(self.generations,[])
  self.f.error('SERVICE_REJECTED',lambda:self.f.call('meetings','save_transcript',dict(transcript_id='meeting',role='owner',permissions={'meetings':{'save_transcript':True}})))
 def test_confirmation_commit_truthful_and_receipt_only_recovery(self):
  args=self.prepared()
  from assisthub_core.enterprise_meetings.actions import ConfirmationService
  original=ConfirmationService._transaction
  def after_commit(service,fn):
   result=original(service,fn)
   if result and result.get('status')=='created':
    self.assertFalse(self.f.server.store.conn.in_transaction)
    self.remove('confirm_action','get_minutes','load_transcript','save_transcript')
   return result
  with patch.object(ConfirmationService,'_transaction',after_commit):receipt=self.f.call('meetings','confirm_action',args)['payload']
  self.assertEqual(receipt['status'],'created')
  self.f.error('SERVICE_REJECTED',lambda:self.f.call('meetings','confirm_action',args))
  self.f.error('SERVICE_REJECTED',lambda:self.f.call('meetings','get_minutes',dict(transcript_id='meeting',revision=1)))
  self.replace(g for g in self.f.value.authority.grants if g.object_kind!='transcript')
  for op,data in [('receipt',{'receipt_id':receipt['receipt_id']}),('receipt_by_key',{'idempotency_key':args['idempotency_key']})]:
   self.assertEqual(self.f.call('meetings',op,data)['payload'],receipt)
  self.assertEqual(self.f.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
  self.assertEqual(self.f.server.store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0],1)
 def test_revoke_confirmation_in_transaction_rolls_back_all_rows(self):
  args=self.prepared();f=self.f
  original=self.service._minutes_service
  # Revoke while resolver is executing inside the existing confirmation fence.
  def revoke(*values):
   self.assertTrue(f.server.store.conn.in_transaction)
   self.remove('confirm_action')
   return original(*values)
  with patch.object(self.service,'_minutes_service',side_effect=revoke):
   f.error('SERVICE_REJECTED',lambda:f.call('meetings','confirm_action',args))
  self.assertEqual(f.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],0)
  self.assertEqual(f.server.store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0],0)
 def test_revoke_minutes_during_generator_discards_new_durable_result(self):
  self.save()
  def generate(_):
   self.remove('get_minutes');return dict(decisions=[],disagreements=[],unresolved=[],actions=[])
  self.service.minutes_generator=generate
  self.f.error('SERVICE_REJECTED',lambda:self.f.call('meetings','get_minutes',dict(transcript_id='meeting',revision=1)))
  self.assertEqual(self.f.server.store.conn.execute('SELECT count(*) FROM enterprise_minutes').fetchone()[0],0)

class ArchiveOperationTests(unittest.TestCase):
 def setUp(self):
  self.f=asr.DelegatedRealCore();self.f.setUp();self.addCleanup(self.f.doCleanups)
 def revoke(self):
  f=self.f;s=f.authority.current()
  f.authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in s.grants if g.object_kind!='enterprise_meetings')))
 def test_delegated_denies_before_protected_view_and_retains_archive(self):
  f=self.f;self.revoke();before=f.view.copy()
  with self.assertRaises(ServiceRejected):f.invoke(check=lambda:self.fail('protected view read'))
  self.assertEqual(f.count(),0);self.assertEqual(f.view,before)
 def test_non_delegated_denies_before_job_read(self):
  f=self.f;self.revoke()
  from assisthub_core.asr_completion import ASRCompletion
  from types import SimpleNamespace as S
  adapter=object.__new__(ASRCompletion);adapter.store=f.core.store;adapter.bindings=f.bindings
  adapter.broker=S(call_sync=lambda *a,**k:{'data':f.lookup});adapter.jobs=S(operation=lambda **kw:self.fail('archive job read'))
  with self.assertRaises(ServiceRejected):adapter.call(f.request)
  f.core.services.asr_completion=adapter
  from assisthub_core.core_protocol import CoreError
  with self.assertRaises(CoreError) as denied:f.host.call('asr_archive_commit',f.request)
  self.assertEqual(denied.exception.code,'SERVICE_REJECTED')
  self.assertEqual(f.count(),0)
 def test_coarse_revoke_after_parse_before_commit_zero_effect(self):
  f=self.f
  def current():
   if f.core.store.conn.in_transaction and f.count():self.revoke()
   import copy;return copy.deepcopy(f.view)
  with self.assertRaises(ServiceRejected):f.invoke(check=current)
  self.assertEqual(f.count(),0)

 def test_non_delegated_positive_replay_retains_accepted_archive_on_revoke(self):
  from assisthub_core.asr_completion import ASRCompletion
  from adapters.capability_contracts import ProviderJob,CapabilityResult
  from types import SimpleNamespace as S
  from contextlib import contextmanager
  f=self.f
  @contextmanager
  def operation(**kwargs):yield S(store_id='store',store_epoch='epoch')
  @contextmanager
  def publication(*_):yield
  adapter=object.__new__(ASRCompletion);adapter.store=f.core.store;adapter.bindings=f.bindings
  adapter.broker=S(call_sync=lambda *a,**k:{'data':f.lookup});adapter.store_id='store'
  adapter.jobs=S(operation=operation,load=lambda _: (ProviderJob.from_dict(f.view['job']),f.view['metadata']),
      guard=S(root='synthetic-archive',publication=publication,assert_epoch=lambda *a,**k:None))
  raw=CapabilityResult('ok',dict(job=f.view['job'],provider_result=f.view['archived_result'],track_ids=f.view['metadata']['track_ids']),
      tuple(f.view['job']['artifact_refs']),(),(),f.view['attempt_id'])
  adapter._archive=lambda *args:(raw,f.view['input_coverage'])
  with patch('assisthub_core.asr_completion.MaterialRegistry',return_value=object()):
   self.assertEqual(adapter.call(f.request)['outcome'],'saved')
   self.assertEqual(adapter.call(f.request)['outcome'],'replayed')
   self.revoke()
   with self.assertRaises(ServiceRejected):adapter.call(f.request)
  self.assertEqual(f.count(),1)

 def test_non_delegated_coarse_revoke_at_commit_rolls_back_real_store(self):
  from assisthub_core.asr_completion import ASRCompletion
  from adapters.capability_contracts import ProviderJob,CapabilityResult
  from types import SimpleNamespace as S
  from contextlib import contextmanager
  import copy
  f=self.f
  @contextmanager
  def operation(**kwargs):yield S(store_id='store',store_epoch='epoch')
  @contextmanager
  def publication(*_):yield
  adapter=object.__new__(ASRCompletion);adapter.store=f.core.store;adapter.bindings=f.bindings
  adapter.broker=S(call_sync=lambda *a,**k:{'data':f.lookup});adapter.store_id='store'
  adapter.jobs=S(operation=operation,load=lambda _: (ProviderJob.from_dict(f.view['job']),f.view['metadata']),
      guard=S(root='synthetic-archive',publication=publication,assert_epoch=lambda *a,**k:None))
  raw=CapabilityResult('ok',dict(job=f.view['job'],provider_result=f.view['archived_result'],track_ids=f.view['metadata']['track_ids']),
      tuple(f.view['job']['artifact_refs']),(),(),f.view['attempt_id'])
  original=copy.deepcopy(f.view)
  def archive(*args):
   if f.core.store.conn.in_transaction and f.count():self.revoke()
   return raw,f.view['input_coverage']
  adapter._archive=archive
  with patch('assisthub_core.asr_completion.MaterialRegistry',return_value=object()):
   with self.assertRaises(ServiceRejected):adapter.call(f.request)
  self.assertEqual(f.count(),0);self.assertEqual(f.view,original)


class WatchPermissionsTests(unittest.TestCase):
 def test_optional_independent_domains_and_unknown_metadata(self):
  import copy
  from core.tests import test_d03_enterprise_watch as watch_fixture
  from assisthub_core.core_protocol import EnterpriseWatchClient,CoreUnavailable
  f=watch_fixture.EnterpriseWatchTests();f.setUp();self.addCleanup(f.doCleanups)
  context=f.service.read_context(dict(selector=f.native['selector'],operation='read_context',args={}))
  variants=[({'finance':{'get_revision':True}},True),({'meetings':{'load_transcript':False}},True),
      ({'finance':{},'meetings':{'receipt':True,'asr_archive_commit':False}},True),({},True),
      ({'unknown':{}},False),({'meetings':{'get_minutes':1}},False),({'meetings':{'profile':True}},False),
      ({'finance':{'unknown_operation':False}},False),({'finance':[]},False),({'meetings':None},False)]
  for permissions,accepted in variants:
   with self.subTest(permissions=permissions):
    snapshot=copy.deepcopy(context);snapshot['permissions']=permissions
    with patch.object(f.service,'read_context',return_value=snapshot):
     client=EnterpriseWatchClient(f.root/'host.sock',f.native['selector'],timeout=2)
     try:
      if accepted:self.assertEqual(client.next_frame()['context']['permissions'],permissions)
      else:
       with self.assertRaisesRegex(CoreUnavailable,'permissions_invalid'):client.next_frame()
     finally:client.close()
