"""Actual Core mapping + native ASR/MM disk, synthetic authority/provider only."""
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import wave
from copy import deepcopy
from assisthub_core.store import Store

from adapters.capability_contracts import MaterialRef
from adapters.multimodal.ui26_asr import ASRService, ASRError, NativeASRExecutor
from adapters.multimodal import production as p
from adapters.multimodal.service import processing_binding
from adapters.multimodal.tests.test_processing_authority import Authority, Provider


class RegisteredMaterials:
    # U09 port fixture, no fake ASR/job implementation.
    def __init__(self, ref): self.ref = ref
    def call(self, operation, payload, identity):
        if operation != 'lookup': raise AssertionError(operation)
        return dict(status='registered', material_ref=self.ref.to_dict())


class ASRTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db = self.root/'core.sqlite'
        self.store = Store(self.db,self.root/'blobs')
        self.addCleanup(self.store.close)
        schema = Path(__file__).resolve().parents[3]/'core/assisthub_core/ui26_schema_asr.sql'
        self.store.conn.executescript(schema.read_text())
        wav = io.BytesIO()
        with wave.open(wav,'wb') as writer:
            writer.setparams((1,2,48000,0,'NONE','not compressed'));writer.writeframes(b'\0\0'*480)
        self.raw = wav.getvalue()
        self.ref = MaterialRef({'upload':'fixture'},'1',hashlib.sha256(self.raw).hexdigest(),'audio/wav','recording.wav',
            'blob:fixture','2026-10-26T00:00:00Z',(),'original')
        self.identity = dict(authenticated=True,principal='p',profile='profile',allowed_sessions=['s1'],host_ref='host')
        self.materials = RegisteredMaterials(self.ref)
        data,control = self.root/'mm',self.root/'control'
        for root in (data,control): root.mkdir(mode=0o700)
        self.mm = p.MMJobStore(data,control_root=control);self.mm.guard.initialize_live()
        self.owner = json.dumps(['p','profile'],separators=(',',':'))
        self.registry = p.MaterialRegistry(data,self.owner,recovery_guard=self.mm.guard)
        self.registry.register(self.ref,self.raw,category='audio')
        self.budget = p.MonthlyBudget(data,recovery_guard=self.mm.guard)
        self.provider = Provider(self.budget);self.authority = Authority();self.invocations=[]
        self.duration = 1
        self.executor = NativeASRExecutor(self.grants,self.context)
        self.service = ASRService(self.store,self.materials,self.executor)
        self.body = dict(session_id='s1',request_key='key1',upload_request_key='key1',draft_id='draft1',draft_revision=3,
            material_ref=self.ref.to_dict(),options={})

    def context(self, identity, row):
        self.invocations.append((deepcopy(row),deepcopy(identity)))
        self.mm.guard.authorize_attempt(row['attempt_id']) # synthetic host authority
        return dict(owner_ref=self.owner,chat_id='s1',profile_ref='profile',host_ref='host',
            task_ref=row['task_ref'],attempt_id=row['attempt_id'],blob_root=self.registry.root,
            resolve_blob=self.registry.resolve,material_registry=self.registry,client=self.provider,
            binding=self.provider.binding,job_store=self.mm,artifact_sink=self.mm.artifact_sink,
            processing_authority=self.authority,data_category='audio',asr_wait_seconds=0,
            audio_profile=lambda ref:dict(duration_s=self.duration,track_ids=[0]),
            audio_source=lambda ref,track_id,asynchronous=False:'https://synthetic.example/audio' if asynchronous else
                'data:audio/wav;base64,'+__import__('base64').b64encode(self.raw).decode(),
            asr_sync_max_duration_s=60,asr_sync_max_bytes=10**7)

    def grants(self, ctx, args):
        # Native authority fixture validates the complete original binding.
        binding=processing_binding(ctx,self.ref,'transcribe_audio',args,ctx['attempt_id'],self.mm.guard.status()['store_epoch'])
        return {'_processing_turn':dict(payload=dict(binding=binding,allowed_actions=['dispatch','resume','release'],
            consent=dict(kind='explicit_processing_approval',event_id='fixture-event',action='transcribe_audio')),
            credential={'fixture':'synthetic'})}

    def call(self, op, body=None, identity=None):
        if body is None: body = self.body if op=='prepare' else dict(session_id='s1',request_key='key1')
        return self.service.call(op,body,identity or self.identity)

    def test_prepare_durable_before_submit_idempotent_and_conflict(self):
        first=self.call('prepare');second=self.call('prepare')
        self.assertEqual(first['attempt_id'],second['attempt_id']);self.assertEqual(self.provider.calls,0)
        self.assertEqual(self.call('resume')['state'],'prepared');self.assertEqual(self.provider.calls,0)
        with self.assertRaises(ASRError) as raised:self.call('prepare',dict(self.body,draft_revision=4))
        self.assertEqual(raised.exception.status,409)
        with sqlite3.connect(self.db) as reader:
            self.assertEqual(reader.execute('SELECT attempt_id FROM ui26_asr_jobs').fetchone()[0],first['attempt_id'])

    def test_native_success_and_recreated_service_resume_without_recharge(self):
        first=self.call('prepare');result=self.call('submit')
        self.assertEqual(result['state'],'completed',result)
        self.assertEqual(result['capability_result']['data']['transcript_raw'],'SYNTHETIC PRIVATE TRANSCRIPT')
        self.assertEqual(result['job_ref'],first['attempt_id']);self.assertEqual(self.provider.calls,1)
        self.service=ASRService(self.store,self.materials,self.executor)
        listed=self.call('jobs',{'session_id':'s1'})['jobs'][0]
        self.assertNotIn('capability_result',listed)
        self.assertEqual(self.call('resume')['job_ref'],first['job_ref']);self.assertEqual(self.provider.calls,1)
        self.assertEqual(self.call('submit')['job_ref'],first['job_ref']);self.assertEqual(self.provider.calls,1)

    def test_unknown_keeps_original_attempt_and_never_resubmits(self):
        self.provider.ambiguous=True
        first=self.call('prepare');result=self.call('submit')
        self.assertEqual(result['state'],'unknown',result)
        for op in ('resume','submit','resume'):self.assertEqual(self.call(op)['job_ref'],first['job_ref'])
        self.assertEqual(self.provider.calls,1);self.assertEqual(self.provider.polls,0)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM ui26_asr_jobs').fetchone()[0],1)

    def test_long_native_job_returns_processing_then_polls_same_job(self):
        self.duration=120;first=self.call('prepare');result=self.call('submit')
        self.assertEqual(result['state'],'processing',result);self.assertEqual(self.provider.calls,1)
        result=self.call('resume');self.assertIn(result['state'],('completed','partial'));self.assertEqual(result['job_ref'],first['job_ref'])
        self.assertEqual(self.provider.calls,1);self.assertEqual(self.provider.polls,1)

    def test_crash_before_native_dispatch_retains_unknown_without_replay(self):
        first=self.call('prepare')
        self.service.executor=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('crash'))
        self.assertEqual(self.call('submit')['state'],'unknown')
        self.service.executor=self.executor
        self.assertEqual(self.call('resume')['state'],'unknown')
        self.assertEqual(self.call('submit')['state'],'unknown');self.assertEqual(self.provider.calls,0)
        self.assertEqual(self.call('jobs',{'session_id':'s1'})['jobs'][0]['job_ref'],first['job_ref'])

    def test_identity_material_and_authority_fail_closed(self):
        for identity in (dict(self.identity,authenticated=False),dict(self.identity,allowed_sessions=[])):
            with self.assertRaises(ASRError):self.call('prepare',identity=identity)
        self.call('prepare')
        with self.assertRaises(ASRError):self.call('resume',identity=dict(self.identity,principal='other'))
        with self.assertRaises(ASRError):self.call('prepare',dict(self.body,material_ref=dict(self.ref.to_dict(),sha256='a'*64)))
        self.authority.revoked=True
        result=self.call('submit');self.assertEqual(result['state'],'needs_authorization',result)
        self.assertIsNone(result['capability_result']['data']);self.assertEqual(self.provider.calls,0)

    def test_required_material_read_grant_cannot_be_omitted(self):
        self.call('prepare')
        base=self.context
        def required(identity,row):
            ctx=base(identity,row)
            return dict(ctx,material_authority_required=True,material_authority_broker='/fixture/not-used.sock')
        self.executor.context_factory=required
        result=self.call('submit')
        self.assertEqual(result['state'],'needs_authorization',result)
        self.assertEqual(self.provider.calls,0)
        self.assertIsNone(result['capability_result']['data'])

    def test_material_release_denial_discards_cached_transcript(self):
        from unittest.mock import patch
        self.call('prepare');self.assertEqual(self.call('submit')['state'],'completed')
        base=self.context
        def required(identity,row):
            return dict(base(identity,row),material_authority_required=True,material_authority_broker='/fixture/not-used.sock')
        self.executor.context_factory=required
        class Guard:
            def __init__(guard,*a,**kw): guard.binding={'task':self.service._row(('p','profile','s1'),'key1')['task_ref']}
            def check(guard,ref): pass
            def release(guard): raise PermissionError('revoked')
        with patch('adapters.multimodal.production.MaterialReadGuard',Guard):
            result=self.call('resume')
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(result['state'],'needs_authorization',result)
        self.assertIsNone(result['capability_result']['data'])
        self.assertEqual(result['capability_result']['evidence_refs'],[])

    def test_browser_processing_envelope_and_attempt_injection_rejected(self):
        for extra in ({'attempt_id':'forged'},{'principal':'other'},{'_processing_turn':{}}):
            with self.assertRaises(ASRError):self.call('prepare',dict(self.body,**extra))
        self.assertEqual(self.provider.calls,0)

if __name__=='__main__':unittest.main()
