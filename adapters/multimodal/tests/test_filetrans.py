"""Synthetic cn-beijing filetrans flow; no network or real credentials."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from adapters.capability_contracts import CapabilityResult, EvidenceItem
from adapters.multimodal.asr import transcribe_audio
from adapters.multimodal.jobs import JobRunner
from adapters.multimodal.production import MonthlyBudget, JobStore, BUDGET_REF, MODELS, FreeOnlyTransport
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient, BailianError
from .bailian_fakes import AudioFixture, FakeArtifacts, FakeHTTP, binding_values, reply, accepted, transcript

MODEL = 'qwen3-asr-flash-filetrans'
UPLOAD = 'https://dashscope-file.oss-cn-beijing.aliyuncs.com'
CANARY_FIXTURE = json.loads((Path(__file__).parent / 'fixtures' / 'filetrans_beijing_result.json').read_text())
RESULT_URL = CANARY_FIXTURE['poll']['output']['result']['transcription_url']

def policy(**changes):
    data = dict(upload_host=UPLOAD, upload_dir='temporary/synthetic', policy='synthetic-policy',
                signature='synthetic-signature', oss_access_key_id='synthetic-oss-id',
                x_oss_object_acl='private', x_oss_forbid_overwrite='true')
    data.update(changes)
    return reply({'data': data})

def success():
    return reply({'output': {'task_id': 'synthetic-job', 'task_status': 'SUCCEEDED',
                            'transcription_url': UPLOAD+'/synthetic-result.json'},
                  'usage': {'duration': 120.1}})

class FiletransTests(unittest.TestCase):
    def setUp(self):
        self.audio = AudioFixture(); self.addCleanup(self.audio.temp.cleanup)
        self.audio.duration = 120.1
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(); self.root.chmod(0o700)
        self.sink = MonthlyBudget(self.root); self.store = JobStore(self.root); self.artifacts = FakeArtifacts()
        self.binding = BailianBinding(**binding_values(region='cn-beijing', workspace_id=None,
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
            dashscope_base_url='https://dashscope.aliyuncs.com', budget_ref=BUDGET_REF))
        self.http = FakeHTTP()
        self.reader_calls = []
        def reader(ref):
            self.reader_calls.append(ref)
            return dict(key='synthetic-key', provider='bailian', region='cn-beijing', workspace_id=None)
        self.client = BailianClient(self.binding, self.http.transport, reader, self.sink)
        self.ctx = self.audio.host(self.binding, self.store, self.artifacts)
        self.ctx['audio_upload'] = lambda ref, track: {'content': self.audio.content, 'filename': 'synthetic.wav', 'mime': 'audio/wav'}
        self.ctx['audio_source'] = lambda *a, **k: (_ for _ in ()).throw(AssertionError('no hosting'))

    def start(self, options=None):
        return transcribe_audio(self.audio.material, options or {}, host_ctx=self.ctx, client=self.client)

    def runner(self): return JobRunner(self.client, self.store, self.artifacts)

    def flow(self): self.http.steps = [policy(), (200,b'',{}), accepted(), success(), reply(transcript(sentences=[
        {'text': 'Do not pay 42.', 'begin_time': 1000, 'end_time': 3000}]))]

    def test_exact_beijing_http_result_is_upgraded_without_logging_signed_query(self):
        self.http.steps = [reply(CANARY_FIXTURE['result'])]
        with self.assertNoLogs('httpx', level='INFO'):
            content = self.client.fetch_result(RESULT_URL, self.binding)
        self.assertEqual(json.loads(content), CANARY_FIXTURE['result'])
        self.assertEqual(str(self.http.requests[0].url), RESULT_URL.replace('http:', 'https:', 1))
        self.assertNotIn('authorization', self.http.requests[0].headers)
        self.assertEqual(self.reader_calls, [])
        self.assertFalse((self.root / 'budget.json').exists())

    def test_other_http_result_targets_are_rejected_before_fetch(self):
        host = 'dashscope-result-bj.oss-cn-beijing.aliyuncs.com'
        for authority in ('dashscope-result-bjx.oss-cn-beijing.aliyuncs.com',
                          'dashscope-result-bj.oss-cn-beijing.aliyuncs.com.evil.example',
                          'evil-dashscope-result-bj.oss-cn-beijing.aliyuncs.com',
                          'dashscope-result-sh.oss-cn-shanghai.aliyuncs.com',
                          'dashscope-file.oss-cn-beijing.aliyuncs.com',
                          'results.example.org', host + '.', host + ':80', host + ':8080',
                          'synthetic@' + host, '127.0.0.1'):
            with self.subTest(authority=authority):
                url = RESULT_URL.replace(host, authority)
                with self.assertRaises(BailianError) as caught:
                    self.client.fetch_result(url, self.binding)
                self.assertEqual(caught.exception.gap, 'unsafe_result_target')
                self.assertNotIn('synthetic-signed-query', str(caught.exception))
        self.assertEqual(self.http.requests, [])
        self.assertEqual(self.reader_calls, [])

    def test_beijing_http_upgrade_requires_beijing_binding(self):
        binding = BailianBinding(**binding_values())
        client = BailianClient(binding, self.http.transport, self.client.secret_reader, self.sink)
        with self.assertRaises(BailianError) as caught:
            client.fetch_result(RESULT_URL, binding)
        self.assertEqual(caught.exception.gap, 'unsafe_result_target')
        self.assertEqual(self.http.requests, [])

    def test_https_result_url_is_unchanged(self):
        url = RESULT_URL.replace('http:', 'https:', 1)
        self.http.steps = [reply(CANARY_FIXTURE['result'])]
        self.assertEqual(json.loads(self.client.fetch_result(url, self.binding)), CANARY_FIXTURE['result'])
        self.assertEqual(str(self.http.requests[0].url), url)
        self.assertNotIn('authorization', self.http.requests[0].headers)

    def test_canary_result_object_fetches_archives_and_parses_sentence_evidence(self):
        self.audio.duration = 218
        self.http.steps = [policy(), (200, b'', {}), accepted(),
                           reply(CANARY_FIXTURE['poll']), reply(CANARY_FIXTURE['result'])]
        first = self.start({'language': 'zh'})
        self.assertEqual(first.status, 'running')
        self.store = JobStore(self.root)
        self.ctx['job_store'] = self.store
        result = self.start({'language': 'zh', 'job_ref': first.job_ref})
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['transcript_raw'], CANARY_FIXTURE['result']['transcripts'][0]['text'])
        self.assertEqual(result.data['transcript_clean'], '合成测试：不要支付四十二元。')
        sentence = EvidenceItem.from_dict(result.data['items'][2])
        self.assertEqual(sentence.excerpt, '合成测试：不要支付四十二元。')
        self.assertEqual(sentence.locator, {'kind': 'time_range', 'start_s': 1, 'end_s': 3})
        self.assertEqual(str(self.http.requests[-1].url), RESULT_URL.replace('http:', 'https:', 1))
        self.assertEqual(json.loads(self.artifacts.rows[first.job_ref][0]), CANARY_FIXTURE['result'])
        self.assertEqual(self.sink.snapshot()['usage'][first.job_ref]['usage'], {'seconds': 218})
        self.assertNotIn('synthetic-signed-query', json.dumps(self.store.load(first.job_ref)[1]))
        self.assertNotIn('synthetic-signed-query', json.dumps(result.to_dict()))
        self.assertEqual(len(self.http.requests), 5)
        self.assertEqual(self.start({'language': 'zh', 'job_ref': first.job_ref}).status, 'ok')
        self.assertEqual(len(self.http.requests), 5)

    def test_upload_submit_restart_poll_fetch_contract_and_single_budget(self):
        self.flow()
        def before_send(req):
            self.assertIsNotNone(self.store.load('attempt:synthetic'))
            snapshot=self.sink.snapshot()
            self.assertEqual(sum(r['requests'] for r in snapshot['months'].values()),1)
            self.assertEqual(sum(r['audio_ms'] for r in snapshot['months'].values()),121000)
        self.http.before_send=before_send
        first=self.start({'language':'en'}); self.assertEqual(first.status,'running')
        self.store=JobStore(self.root); self.ctx['job_store']=self.store
        self.ctx.pop('audio_upload'); self.ctx.pop('audio_source')
        result=self.start({'language':'en'})
        self.assertIsInstance(result,CapabilityResult); self.assertEqual(result.status,'ok')
        self.assertEqual(result.data['transcript_raw'],'  Do not pay 42.\n')
        self.assertEqual(EvidenceItem.from_dict(result.data['items'][2]).locator['end_s'],3)
        requests=self.http.requests
        self.assertEqual(requests[0].url.path,'/api/v1/uploads')
        self.assertEqual(dict(requests[0].url.params),{'action':'getPolicy','model':MODEL})
        self.assertEqual(requests[0].headers['authorization'],'Bearer synthetic-key')
        self.assertNotIn('authorization',requests[1].headers)
        body=requests[1].read()
        for name in ('OSSAccessKeyId','Signature','policy','key','x-oss-object-acl','x-oss-forbid-overwrite','success_action_status','file'):
            self.assertIn(('name="'+name+'"').encode(),body)
        self.assertIn(self.audio.content,body)
        sent=json.loads(requests[2].read())
        self.assertTrue(sent['input']['file_url'].startswith('oss://temporary/synthetic/'))
        self.assertEqual(sent['parameters'],{'enable_itn':False,'language':'en'})
        self.assertEqual(requests[2].headers['X-DashScope-OssResourceResolve'],'enable')
        self.assertEqual(requests[2].headers['X-DashScope-Async'],'enable')
        self.assertNotIn('authorization',requests[-1].headers)
        self.assertNotIn('oss://',json.dumps(self.store.load(first.job_ref)[1]))
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)
        self.assertEqual(len(self.sink.snapshot()['usage']),1)
        self.assertEqual(len(requests),5)
        self.assertEqual(self.start({'language':'en'}).status,'ok'); self.assertEqual(len(requests),5)

    def test_mcp_resume_job_ref_with_new_host_invocation_and_missing_original(self):
        self.flow()
        first=self.start({'language':'en'})
        self.ctx['task_ref']='new-host-task'; self.ctx['attempt_id']='new-host-attempt'
        self.ctx.pop('audio_source'); self.ctx.pop('audio_upload')
        (self.audio.root/'audio').unlink()
        result=self.start({'language':'en','job_ref':first.job_ref})
        self.assertEqual(result.status,'ok')
        self.assertEqual(result.job_ref,first.job_ref)
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)
        self.assertEqual(len(self.http.requests),5)

    def test_actual_mcp_boundary_restarts_and_returns_timestamped_evidence(self):
        from adapters.multimodal.production import MaterialRegistry
        from adapters.multimodal.mcp_server import call_tool
        from dataclasses import replace
        self.binding=replace(self.binding,data_policy=('audio',))
        self.client.binding=self.binding; self.ctx['binding']=self.binding
        registry=MaterialRegistry(self.audio.root,'synthetic-owner')
        registry.register(self.audio.material,self.audio.content,category='audio')
        self.ctx.update(material_registry=registry,owner_ref='synthetic-owner',chat_id='synthetic-chat',
                        resolve_blob=registry.resolve,client=self.client)
        self.flow()
        args={'material_ref':self.audio.material.to_dict(),'options':{'language':'en'}}
        first=call_tool('transcribe_audio',args,host_ctx=self.ctx)['data']['capability_result']
        self.assertEqual(first['status'],'running')
        self.ctx['task_ref']='new-task'; self.ctx['attempt_id']='new-attempt'
        self.ctx['job_store']=JobStore(self.root)
        registry.resolve(self.audio.material).unlink()
        args['options']['job_ref']=first['job_ref']
        result=call_tool('transcribe_audio',args,host_ctx=self.ctx)['data']['capability_result']
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['data']['items'][2]['locator']['start_s'],1)
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)
        self.assertEqual(len(self.http.requests),5)

    def test_resume_job_ref_wrong_material_or_options_is_denied(self):
        from dataclasses import replace
        self.flow(); first=self.start({'language':'en'})
        result=self.start({'language':'zh','job_ref':first.job_ref})
        self.assertEqual(result.status,'needs_authorization')
        original=self.audio.material
        self.audio.material=replace(original,revision='other')
        result=self.start({'language':'en','job_ref':first.job_ref})
        self.assertEqual(result.status,'needs_authorization')
        self.assertEqual(len(self.http.requests),3)

    def test_usage_records_measured_reserved_seconds_and_upload_billing_unknown(self):
        self.flow(); first=self.start(); self.runner().resume(first.job_ref)
        usage=self.sink.snapshot()['usage']['attempt:synthetic']
        self.assertEqual(usage['reserved_audio_seconds'],121)
        self.assertEqual(usage['upload_billing_status'],'unknown')

    def test_size_alone_selects_filetrans(self):
        self.audio.duration=1
        self.ctx['asr_sync_max_bytes']=1
        self.http.steps=[policy(),(200,b'',{}),accepted()]
        self.assertEqual(self.start().status,'running')
        self.assertEqual(self.store.load('attempt:synthetic')[0].model,MODEL)

    def test_allowlist_denies_before_upload_budget_and_credentials(self):
        from dataclasses import replace
        self.binding=replace(self.binding,allowed_model_ids=('qwen3-asr-flash',))
        self.ctx['binding']=self.client.binding=self.binding
        result=self.start(); self.assertIn('model_not_allowed',result.gaps)
        self.assertEqual(self.http.requests,[]); self.assertEqual(self.reader_calls,[])
        self.assertFalse((self.root/'budget.json').exists())

    def test_remaining_seconds_and_whole_second_rounding(self):
        self.sink.reserve(task_ref='prior',attempt_id='prior',budget_ref=BUDGET_REF,model_id='qwen3-asr-flash',audio_seconds=10680)
        result=self.start(); self.assertIn('budget_exhausted',result.gaps)
        self.assertEqual(self.http.requests,[]); self.assertEqual(self.reader_calls,[])
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)

    def test_provider_quota_latches_upload_submit_and_poll(self):
        for steps in ([reply({'code':'FreeQuotaExhausted'},429)],
                      [policy(),reply({'code':'FreeQuotaExhausted'},429)],
                      [policy(),(200,b'',{}),reply({'code':'FreeQuotaExhausted'},429)],
                      [policy(),(200,b'',{}),accepted(),reply({'code':'FreeQuotaExhausted'},429)],
                      [policy(),(200,b'',{}),accepted(),reply({'output':{
                          'task_id':'synthetic-job','task_status':'FAILED','code':'FreeQuotaExhausted'}})]):
            with self.subTest(steps=len(steps)):
                for path in self.root.glob('*.json'): path.unlink()
                self.http.requests.clear(); self.http.steps=list(steps)
                result=self.start()
                if result.status=='running': result=self.runner().resume(result.job_ref)
                self.assertIn('budget_exhausted',result.gaps)
                self.assertTrue(MonthlyBudget(self.root).snapshot()['quota_blocked'])
                self.assertEqual(len(self.sink.snapshot()['attempts']),1)

    def test_upload_submit_and_poll_timeout_never_resubmits(self):
        for steps in ([policy(),httpx.ReadTimeout('synthetic')],
                      [policy(),(200,b'',{}),httpx.ReadTimeout('synthetic')],
                      [policy(),(200,b'',{}),accepted(),httpx.ReadTimeout('synthetic')]):
            with self.subTest(steps=len(steps)):
                for path in self.root.glob('*.json'): path.unlink()
                self.http.requests.clear(); self.http.steps=list(steps)
                first=self.start()
                if first.status=='running':
                    result=self.runner().resume(first.job_ref)
                    self.http.steps=[reply({'output':{'task_id':'synthetic-job','task_status':'RUNNING'}})]
                else: result=first
                self.assertEqual(result.status,'unknown')
                before=sum(r.method=='POST' for r in self.http.requests)
                self.store=JobStore(self.root)
                self.runner().resume('attempt:synthetic')
                self.assertEqual(sum(r.method=='POST' for r in self.http.requests),before)

    def test_upload_failure_is_structured_terminal(self):
        self.http.steps=[policy(),(403,b'synthetic denial',{})]
        result=self.start(); self.assertEqual(result.status,'failed')
        self.assertIn('temporary_upload_failed',result.gaps)
        self.assertEqual(self.runner().resume(result.job_ref).status,'failed')
        self.assertEqual(len(self.http.requests),2)

    def test_monthly_request_limit_denies_long_file_before_upload(self):
        for i in range(200):
            self.sink.reserve(task_ref='prior',attempt_id='prior:'+str(i),budget_ref=BUDGET_REF,model_id='qwen3-vl-flash')
        result=self.start(); self.assertIn('budget_exhausted',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_invalid_duration_never_uploads(self):
        for duration in (0,-1,float('nan'),float('inf')):
            self.audio.duration=duration
            self.assertIn('audio_profile_unavailable',self.start().gaps)
        self.assertEqual(self.http.requests,[])

    def test_provider_failed_is_terminal(self):
        self.http.steps=[policy(),(200,b'',{}),accepted(),reply({'output':{
            'task_id':'synthetic-job','task_status':'FAILED','code':'InvalidFile'}})]
        first=self.start(); result=self.runner().resume(first.job_ref)
        self.assertEqual(result.status,'failed')
        self.runner().resume(first.job_ref); self.assertEqual(len(self.http.requests),4)

    def test_untrusted_upload_host_and_policy_are_rejected(self):
        for changes in ({'upload_host':'https://third-party.example.org'}, {'upload_host':'https://127.0.0.1'},
                        {'upload_dir':'../escape'}, {'x_oss_object_acl':'public-read'}):
            with self.subTest(changes=changes):
                for path in self.root.glob('*.json'): path.unlink()
                self.http.requests.clear(); self.http.steps=[policy(**changes)]
                result=self.start(); self.assertIn('temporary_upload_policy_invalid',result.gaps)
                self.assertEqual(len(self.http.requests),1)

    def test_production_allowlist_and_transport_oss_boundary(self):
        self.assertIn(MODEL,MODELS)
        transport=FreeOnlyTransport(confirmed=True); fake=FakeHTTP((200,b'',{})); transport.inner=fake.transport
        transport.handle_request(httpx.Request('POST',UPLOAD+'/'))
        for url in ('https://example.org/result','https://evil-oss-cn-beijing.aliyuncs.com/result',
                    'https://x.oss-cn-shanghai.aliyuncs.com/result','http://dashscope.aliyuncs.com'):
            with self.assertRaises(Exception): transport.handle_request(httpx.Request('GET',url))
        with self.assertRaises(Exception):
            transport.handle_request(httpx.Request('GET',UPLOAD+'/',headers={'Authorization':'Bearer synthetic'}))
        self.assertEqual(len(fake.requests),1)

    def test_registry_upload_keeps_compressed_original_and_track_binding(self):
        from adapters.multimodal.production import MaterialRegistry
        registry=MaterialRegistry(self.root,'synthetic')
        registry.register(self.audio.material,self.audio.content,category='audio')
        value=registry.audio_upload(self.audio.material,0)
        self.assertEqual(value['content'],self.audio.content)
        with self.assertRaises(PermissionError): registry.audio_upload(self.audio.material,1)

if __name__=='__main__': unittest.main()
