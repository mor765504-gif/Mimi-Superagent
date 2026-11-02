"""Synthetic host/budget fixtures; no provider/network or credentials."""
import importlib
import json
import tempfile
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import unittest
from unittest.mock import patch
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient, BailianError
from adapters.multimodal.tests.bailian_fakes import FakeHTTP, FakeUsage, binding_values, secret_reader, task, reply


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(); self.root.chmod(0o700)
        self.module = importlib.import_module('adapters.multimodal.production')
        self.now = datetime(2026, 10, 1, tzinfo=ZoneInfo('Asia/Shanghai'))
        self.sink = self.module.MonthlyBudget(self.root, clock=lambda: self.now)

    def reserve(self, attempt='a', model='qwen3-vl-flash', seconds=0):
        return self.sink.reserve(task_ref='task-a', attempt_id=attempt,
            budget_ref=self.module.BUDGET_REF, model_id=model, audio_seconds=seconds)

    def test_request_cap_restart_and_idempotence(self):
        first = self.reserve()
        self.assertEqual(first, self.reserve())
        self.sink = self.module.MonthlyBudget(self.root, clock=lambda: self.now)
        for i in range(199): self.reserve(str(i))
        with self.assertRaisesRegex(BailianError, 'budget_exhausted'): self.reserve('overflow')
        self.assertEqual(json.loads((self.root / 'budget.json').read_text())['months']['2026-10']['requests'], 200)

    def test_audio_cap_exact_seconds_and_month_rollover(self):
        self.reserve('audio', 'qwen3-asr-flash', 10800)
        with self.assertRaisesRegex(BailianError, 'budget_exhausted'):
            self.reserve('extra', 'qwen3-asr-flash', .01)
        self.now = datetime(2026, 11, 1, tzinfo=ZoneInfo('Asia/Shanghai'))
        self.reserve('next', 'qwen3-asr-flash', 1)
        self.now = datetime(2026, 10, 31, tzinfo=ZoneInfo('Asia/Shanghai'))
        with self.assertRaisesRegex(BailianError, 'budget_exhausted'):
            self.reserve('rollback-clock', 'qwen3-asr-flash', 1)

    def test_invalid_audio_scope_and_corrupt_ledger_fail_closed(self):
        for seconds in (None, -1, float('nan'), float('inf'), 0):
            with self.assertRaises(BailianError): self.reserve('bad', 'qwen3-asr-flash', seconds)
        self.reserve()
        (self.root / 'budget.json').write_text('not-json')
        with self.assertRaises(BailianError): self.reserve('another')

    def test_bound_attempt_and_durable_usage(self):
        self.reserve()
        with self.assertRaises(BailianError):
            self.sink.reserve(task_ref='other', attempt_id='a', budget_ref=self.module.BUDGET_REF,
                              model_id='qwen3-vl-flash')
        ref = self.sink.record_once('a', {'usage_status': 'unknown'})
        self.assertEqual(ref, self.sink.record_once('a', {'usage_status': 'known'}))
        self.assertEqual(self.sink.snapshot()['usage']['a']['usage_status'], 'unknown')

    def test_symlink_ledger_rejected(self):
        target = self.root / 'target'; target.write_text('{}')
        (self.root / 'budget.json').symlink_to(target)
        with self.assertRaises(BailianError): self.reserve()
        self.assertEqual(target.read_text(), '{}')


class QuotaTests(unittest.TestCase):
    def test_quota_responses_are_terminal_and_redacted(self):
        for status, body in ((400, {'code':'Arrearage'}), (403, {'code':'QuotaExceeded'}),
            (429, {'error': {'code':'insufficient_quota', 'message':'SYNTHETIC_PRIVATE'}}),
            (402, {}), (200, {'code':'FreeQuotaExhausted'}),
            (429, {'code':'Throttling.AllocationQuota'})):
            with self.subTest(status=status, body=body):
                http = FakeHTTP(reply(body, status))
                client = BailianClient(BailianBinding(**binding_values()), http.transport, secret_reader, FakeUsage())
                with self.assertRaises(BailianError) as caught: client.request(task(), client.binding)
                self.assertEqual((caught.exception.gap, caught.exception.status), ('budget_exhausted','needs_authorization'))
                self.assertFalse(caught.exception.ambiguous)
                self.assertNotIn('SYNTHETIC_PRIVATE', str(caught.exception))
                self.assertEqual(len(http.requests), 1)

    def test_budget_error_retains_exhausted_semantics_before_key(self):
        class Sink:
            def reserve(self, **kw): raise BailianError('budget_exhausted', 'needs_authorization')
        http = FakeHTTP()
        reader = unittest.mock.Mock()
        client = BailianClient(BailianBinding(**binding_values()), http.transport, reader, Sink())
        with self.assertRaisesRegex(BailianError, 'budget_exhausted'): client.request(task(), client.binding)
        reader.assert_not_called(); self.assertEqual(http.requests, [])


class HostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(); self.root.chmod(0o700)
        self.m = importlib.import_module('adapters.multimodal.production')

    def test_factory_has_host_generated_task_and_deferred_secret(self):
        cfg = self.root / 'host.json'
        cfg.write_text(json.dumps(dict(owner='synthetic-owner', chat='synthetic-chat', blob_root=str(self.root),
            free_quota_only_confirmed=False)))
        cfg.chmod(0o640)
        with patch.dict('os.environ', {'ASSISTHUB_MULTIMODAL_HOST':str(cfg)}):
            a, b = self.m.load_host_context(), self.m.load_host_context()
        self.assertEqual(a['owner_ref'], 'synthetic-owner'); self.assertEqual(a['chat_id'], 'synthetic-chat')
        self.assertNotEqual(a['task_ref'], b['task_ref']); self.assertNotEqual(a['attempt_id'], b['attempt_id'])
        self.assertNotIn('secret_reader', a)

    def test_free_only_unproven_never_dispatches(self):
        transport = self.m.FreeOnlyTransport(confirmed=False)
        import httpx
        with self.assertRaisesRegex(BailianError, 'free_quota_guard_unverified'):
            transport.handle_request(httpx.Request('POST','https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'))

    def test_resolver_requires_exact_registered_material(self):
        from adapters.capability_contracts import MaterialRef
        import hashlib
        raw = b'synthetic original'
        ref = MaterialRef({'source_id':'synthetic'},'r1',hashlib.sha256(raw).hexdigest(),
                          'text/plain','synthetic.txt','blob:test','2026-10-04T00:00:00Z',(),'original')
        host = self.m.MaterialRegistry(self.root, 'synthetic-owner')
        with self.assertRaises(PermissionError): host.resolve(ref)
        host.register(ref, raw, category='image')
        self.assertEqual(host.resolve(ref).read_bytes(), raw)
        other = self.m.MaterialRegistry(self.root, 'other-owner')
        with self.assertRaises(PermissionError): other.resolve(ref)


class RecoveryTests(unittest.TestCase):
    def test_quota_latch_survives_new_client_and_month(self):
        from adapters.multimodal.production import MonthlyBudget, BUDGET_REF
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            sink=MonthlyBudget(root)
            binding=BailianBinding(**binding_values(budget_ref=BUDGET_REF,
                                  data_policy=('image',),allowed_model_ids=('qwen3-vl-flash',)))
            http=FakeHTTP(reply({'code':'Arrearage'},400))
            client=BailianClient(binding,http.transport,secret_reader,sink)
            with self.assertRaises(BailianError):
                client.request(task(model_id='qwen3-vl-flash',data_category='image'),binding)
            sink=MonthlyBudget(root,clock=lambda:datetime(2026,12,1,tzinfo=ZoneInfo('Asia/Shanghai')))
            with self.assertRaisesRegex(BailianError,'budget_exhausted'):
                sink.reserve(task_ref='new',attempt_id='new',budget_ref=BUDGET_REF,model_id='qwen3-vl-flash')

    def test_repeated_dispatch_of_one_reserved_attempt_is_denied(self):
        from adapters.multimodal.production import MonthlyBudget, BUDGET_REF
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            binding=BailianBinding(**binding_values(budget_ref=BUDGET_REF,
                                  data_policy=('image',),allowed_model_ids=('qwen3-vl-flash',)))
            http=FakeHTTP(reply({'usage':{'total_tokens':1}}),reply({'usage':{'total_tokens':1}}))
            client=BailianClient(binding,http.transport,secret_reader,MonthlyBudget(root))
            t=task(model_id='qwen3-vl-flash',data_category='image')
            client.request(t,binding)
            with self.assertRaisesRegex(BailianError,'submission_unknown'): client.request(t,binding)
            self.assertEqual(len(http.requests),1)

    def test_video_ports_probe_and_derivatives_use_only_registered_bytes(self):
        import hashlib
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.production import MaterialRegistry
        media=importlib.import_module('adapters.multimodal.media')
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            registry=MaterialRegistry(root,'synthetic')
            raw=b'\x00\x00\x00\x18ftypmp42'+b'\x00'*12
            ref=MaterialRef({'source_id':'synthetic'},'v1',hashlib.sha256(raw).hexdigest(),
                'video/mp4','synthetic.mp4','blob:video','2026-10-04T00:00:00Z',(),'original')
            registry.register(ref,raw,category='video')
            calls=[]
            def run(argv, **kw):
                calls.append(argv)
                if 'ffprobe' in argv[0]:
                    data=json.dumps({'format':{'duration':'2'},'streams':[
                        {'index':0,'codec_type':'audio'},{'index':1,'codec_type':'video'}]}).encode()
                else: data=b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\rIHDR'+b'\x00\x00\x00\x01'*2+b'\x08\x02\x00\x00\x00'+b'\x00'*4
                return type('Result',(),{'stdout':data})()
            tools=media.MediaTools(registry,runner=run)
            self.assertEqual(tools.probe(ref)['duration_s'],2)
            frames=tools.extract_frames(ref,[0,1])
            self.assertEqual([x['t_s'] for x in frames],[0,1])
            for row in frames: self.assertTrue(registry.resolve(row['material_ref']).is_file())
            for cmd in calls: self.assertIn('file,pipe',cmd)

    def test_unconfirmed_transport_rejects_before_secret_and_budget(self):
        from adapters.multimodal.production import FreeOnlyTransport
        reader=unittest.mock.Mock(); sink=FakeUsage()
        client=BailianClient(BailianBinding(**binding_values()),FreeOnlyTransport(),reader,sink)
        with self.assertRaisesRegex(BailianError,'free_quota_guard_unverified'): client.request(task(),client.binding)
        reader.assert_not_called(); self.assertEqual(sink.reservations,{})

class IntegrationTests(unittest.TestCase):
    def test_registered_wav_to_asr_durable_usage_counts_actual_seconds(self):
        import hashlib, io, wave
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal import asr, host
        from adapters.multimodal.production import MaterialRegistry, MODELS, BUDGET_REF, CREDENTIAL_REF
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            control=root.parent/(root.name+'-control');control.mkdir(mode=0o700)
            self.addCleanup(lambda: __import__('shutil').rmtree(control))
            from adapters.multimodal.production import MMJobStore
            MMJobStore(root,control_root=control).recovery_guard().initialize_live()
            cfg=root/'host.json'
            cfg.write_text(json.dumps(dict(owner='synthetic',chat='synthetic',blob_root=str(root),mm_control_root=str(control))))
            cfg.chmod(0o640)
            env=root/'synthetic.env'
            env.write_text('region=cn-beijing\nallowed_model_ids='+json.dumps(list(MODELS))+
                '\ndata_policy=["image","video","audio"]\nbudget_ref='+BUDGET_REF+
                '\ncredential_ref='+CREDENTIAL_REF+'\nDASHSCOPE_API_KEY=SYNTHETIC_KEY\n')
            stream=io.BytesIO()
            with wave.open(stream,'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(8000); wav.writeframes(b'\x00\x00'*8000)
            raw=stream.getvalue()
            material=MaterialRef({'source_id':'synthetic'},'r1',hashlib.sha256(raw).hexdigest(),'audio/wav',
                'synthetic.wav','blob:wav','2026-10-04T00:00:00Z',(),'original')
            with patch.dict('os.environ',{'ASSISTHUB_MULTIMODAL_HOST':str(cfg)}):
                ctx=importlib.import_module('adapters.multimodal.production').load_host_context()
            ctx['material_registry'].register(material,raw,category='audio')
            ctx['mm_recovery_guard'].authorize_attempt(ctx['attempt_id'])
            ctx['job_store']=ctx['job_store'].for_invocation(material_ref=material,release_result=lambda candidate,**kw:candidate)
            http=FakeHTTP(reply({'transcripts':[{'text':'Synthetic audio'}],'usage':{'total_tokens':10}}))
            ctx['transport']=http.transport; ctx['data_category']='audio'
            ctx=host.load_host_context(env={'ASSISTHUB_BAILIAN_ENV':str(env)},trusted=ctx)
            result=asr.transcribe_audio(material,{},host_ctx=ctx,client=ctx['client'])
            self.assertIn(result.status,('ok','partial'))
            snapshot=ctx['usage_sink'].snapshot()
            self.assertEqual(sum(v['audio_ms'] for v in snapshot['months'].values()),1000)
            self.assertEqual(sum(v['requests'] for v in snapshot['months'].values()),1)
            self.assertEqual(len(snapshot['usage']),1)
            row=ctx['job_store'].load(result.job_ref)
            self.assertEqual(row[0].state,'succeeded'); self.assertTrue(row[0].artifact_refs)
            self.assertEqual(len(http.requests),1)

    def test_unprivileged_true_attestation_is_rejected(self):
        from adapters.multimodal.production import load_host_context
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            cfg=root/'host.json'
            cfg.write_text(json.dumps(dict(owner='synthetic',chat='synthetic',blob_root=str(root),
                                           free_quota_only_confirmed=True)))
            cfg.chmod(0o640)
            with patch.dict('os.environ',{'ASSISTHUB_MULTIMODAL_HOST':str(cfg)}):
                with self.assertRaises(ValueError): load_host_context()


class CounterSafetyTests(unittest.TestCase):
    def test_concurrent_writers_never_exceed_cap(self):
        from concurrent.futures import ThreadPoolExecutor
        from adapters.multimodal.production import MonthlyBudget,BUDGET_REF
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            def reserve(i):
                try:
                    MonthlyBudget(root).reserve(task_ref='task',attempt_id=str(i),budget_ref=BUDGET_REF,
                                              model_id='qwen3-vl-flash')
                    return True
                except BailianError as error:
                    self.assertEqual(error.gap,'budget_exhausted'); return False
            with ThreadPoolExecutor(max_workers=8) as pool: accepted=list(pool.map(reserve,range(220)))
            self.assertEqual(sum(accepted),200)

    def test_invalid_persisted_counters_and_atomic_write_failure_fail_closed(self):
        from adapters.multimodal.production import MonthlyBudget,BUDGET_REF
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root=Path(directory).resolve(); root.chmod(0o700)
            sink=MonthlyBudget(root)
            kw=dict(task_ref='task',attempt_id='a',budget_ref=BUDGET_REF,model_id='qwen3-vl-flash')
            sink.reserve(**kw)
            old=(root/'budget.json').read_bytes()
            with patch('adapters.multimodal.production.os.replace',side_effect=OSError('synthetic disk failure')):
                with self.assertRaises(BailianError): sink.reserve(**{**kw,'attempt_id':'b'})
            self.assertEqual((root/'budget.json').read_bytes(),old)
            value=json.loads(old)
            for row in value['months'].values(): row['requests']=-1
            (root/'budget.json').write_text(json.dumps(value))
            with self.assertRaises(BailianError): sink.reserve(**{**kw,'attempt_id':'c'})

if __name__=='__main__': unittest.main()
