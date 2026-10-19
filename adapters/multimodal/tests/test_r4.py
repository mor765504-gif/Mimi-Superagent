"""R4 synthetic provider/codec fixtures, no network or private source data."""
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from adapters.capability_contracts import MaterialRef
from adapters.multimodal import documents, media
from adapters.multimodal.production import MaterialRegistry, MonthlyBudget, BUDGET_REF
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient
from .bailian_fakes import FakeHTTP, binding_values, reply, accepted, transcript
from .test_documents import pdf_fixture
from .test_intake import MaterialCase
from . import test_filetrans as ft
from .test_filetrans import policy, success
from .visual_fakes import png, response


class PDFTests(MaterialCase):
    def setup_pdf(self, texts):
        self.ref = self.material(pdf_fixture(), 'scan.pdf', 'application/pdf')
        self.renders = []
        self.host.update(pdf_ocr_enabled=True, pdf_reader=lambda stream: SimpleNamespace(
            is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda t=t: t) for t in texts]),
            pdf_rasterizer=lambda raw, page, **limits: self.render(page, limits),
            task_ref='synthetic-pdf', attempt_id='synthetic-attempt', data_category='image')
        self.binding = BailianBinding(**binding_values(region='cn-beijing', workspace_id=None,
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
            dashscope_base_url='https://dashscope.aliyuncs.com', budget_ref=BUDGET_REF, data_policy=('image',)))
        from adapters.multimodal.production import MMJobStore
        from .test_processing_authority import Authority
        data, control = self.root/'mm-data', self.root/'mm-control'
        data.mkdir(mode=0o700); control.mkdir(mode=0o700)
        self.store = MMJobStore(data, control_root=control)
        self.store.guard.initialize_live()
        self.authority = Authority()
        registry = MaterialRegistry(data, 'synthetic', recovery_guard=self.store.guard)
        registry.register(self.ref, (self.root/self.ref.blob_ref).read_bytes(), category='image')
        self.host.update(resolve_blob=registry.resolve, blob_root=data, material_registry=registry)
        def issue(**kwargs):
            attempt = kwargs['attempt_id'] or 'synthetic-issued-'+str(kwargs['batch_index'])
            self.store.guard.authorize_attempt(attempt)
            return dict(attempt_id=attempt, envelope={'synthetic-child':True})
        self.host.update(owner_ref='synthetic', chat_id='chat', profile_ref='profile', host_ref='host',
            job_store=self.store, artifact_sink=self.store.artifact_sink,
            processing_authority=self.authority, processing_pdf_batch_issuer=issue)
        self.sink = MonthlyBudget(data, recovery_guard=self.store.guard)
        self.http = FakeHTTP()
        self.client = BailianClient(self.binding, self.http.transport,
            lambda ref: dict(key='synthetic', provider='bailian', region='cn-beijing', workspace_id=None), self.sink)
        self.host.update(client=self.client, binding=self.binding)

    def render(self, page, limits):
        self.renders.append((page, limits))
        return png()

    def parse(self):
        from adapters.multimodal.pdf_ocr import PDFProcessing
        scope = PDFProcessing(self.host, self.ref, dict(material_ref=self.ref.to_dict(), options={}),
            {'synthetic-parent':True})
        result = documents.parse_document(self.ref, {}, host_ctx=dict(self.host, pdf_processing=scope))
        if scope.started: result = scope.release_final(result)
        result.validate()
        return result

    def test_text_layer_is_local(self):
        self.setup_pdf(['Native text ' * 20])
        result = self.parse()
        self.assertEqual(result.status, 'ok')
        self.assertEqual(self.http.requests, [])
        self.assertEqual(self.renders, [])

    def test_scans_batched_with_page_locators_and_one_reservation_each(self):
        self.setup_pdf(['', '', '', '', ''])
        self.http.steps = [reply(response({'pages': [{'page': p, 'text': 'page '+str(p)} for p in pages]}, model='qwen3-vl-plus')) for pages in ([1,2,3],[4,5])]
        result = self.parse()
        self.assertEqual([i['locator']['page'] for i in result.data['items']], [1,2,3,4,5])
        self.assertTrue(all(i['evidence_kind']=='ocr' for i in result.data['items']))
        self.assertEqual(result.status, 'ok')
        self.assertEqual(len(self.http.requests), 2)
        self.assertEqual(len(self.sink.snapshot()['attempts']), 2)
        self.assertEqual(result.data['ocr_pages_per_request'], 3)
        self.assertEqual(len(result.usage_refs), 2)

    def test_page_cap_and_missing_page_are_explicit(self):
        self.setup_pdf([''] * 32)
        self.http.steps = [reply(response({'pages':[{'page':p,'text':'ok'} for p in range(start,start+3) if p!=2]}, model='qwen3-vl-plus')) for start in range(1,31,3)]
        result = self.parse()
        self.assertIn('ocr_page_failed:2', result.gaps)
        self.assertIn('pdf_page_cap:31-32', result.gaps)
        self.assertEqual(result.status,'partial')
        self.assertEqual(len(self.renders),30)
        self.assertEqual(len(result.data['items']),29)

    def test_failed_batch_retains_reservation_and_page_gaps(self):
        self.setup_pdf(['', '', ''])
        self.http.steps=[reply({'code':'BadRequest'},400)]
        result=self.parse()
        self.assertTrue(all('ocr_page_failed:'+str(p) in result.gaps for p in (1,2,3)))
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)

    def test_mixed_pdf_never_uploads_native_pages(self):
        self.setup_pdf(['Local native text ' * 10,'','Native page three ' * 10])
        self.http.steps=[reply(response({'pages':[{'page':2,'text':'scanned second page'}]},model='qwen3-vl-plus'))]
        result=self.parse()
        self.assertEqual(result.status,'ok')
        self.assertEqual([p for p,_ in self.renders],[2])
        self.assertEqual([i['evidence_kind'] for i in result.data['items']],['derived','ocr','derived'])
        request=self.http.requests[0].content.decode()
        self.assertNotIn('Local native text',request)
        self.assertNotIn('Native page three',request)

    def test_mcp_scan_dispatch_with_registered_material(self):
        from adapters.multimodal.mcp_server import call_tool
        self.setup_pdf([''])
        self.http.steps=[reply(response({'pages':[{'page':1,'text':'scanned page'}]},model='qwen3-vl-plus'))]
        result=call_tool('parse_document',{'material_ref':self.ref.to_dict()},host_ctx=self.host)
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['capability_outcome'],'unavailable')
        self.assertIn('needs_ocr',result['coverage_gaps'])
        self.assertEqual(self.http.requests,[])
        self.assertEqual(self.renders,[])

    def test_raster_failure_has_page_gap_and_other_pages_survive(self):
        self.setup_pdf(['','',''])
        def raster(raw,page,**limits):
            if page==2: raise ValueError('synthetic raster failure')
            return png()
        self.host['pdf_rasterizer']=raster
        self.http.steps=[reply(response({'pages':[{'page':p,'text':'read'} for p in (1,3)]},model='qwen3-vl-plus'))]
        result=self.parse()
        self.assertIn('ocr_page_failed:2',result.gaps)
        self.assertEqual([i['locator']['page'] for i in result.data['items']],[1,3])

    def test_budget_exhausted_never_reads_secret_or_sends(self):
        self.setup_pdf(['','',''])
        self.sink.block_quota()
        with patch.object(self.client,'secret_reader',side_effect=AssertionError('must not read')):
            result=self.parse()
        self.assertIn('budget_exhausted',result.gaps)
        self.assertTrue(all('ocr_page_failed:'+str(p) in result.gaps for p in (1,2,3)))
        self.assertEqual(self.http.requests,[])

    def test_missing_host_attempt_never_fabricates_an_attempt(self):
        self.setup_pdf([''])
        del self.host['attempt_id']
        result=self.parse()
        self.assertIn('needs_ocr',result.gaps)
        self.assertEqual(self.http.requests,[])

    def test_pdfium_port_native_and_raster_limits_before_allocation(self):
        from adapters.multimodal.pdf_ocr import rasterize_page, native_pages
        raw=pdf_fixture('Local words are preserved')
        from contextlib import nullcontext
        import math
        closes=[]
        image=SimpleNamespace(width=100,height=100,save=lambda out,**k:out.write(png(100,100)),close=lambda:closes.append('image'))
        def render(scale):
            self.assertLessEqual(math.ceil(200*scale)**2,10000)
            return SimpleNamespace(to_pil=lambda:image,close=lambda:closes.append('bitmap'))
        # Mirrors pypdfium2 5.x: no context-manager protocol on page/textpage.
        page=SimpleNamespace(get_size=lambda:(200,200),render=render,close=lambda:closes.append('page'),
            get_textpage=lambda:SimpleNamespace(get_text_range=lambda:'Local words',close=lambda:closes.append('textpage')))
        class Doc:
            def __enter__(self): return self
            def __exit__(self,*args): closes.append('doc')
            def __len__(self): return 1
            def __getitem__(self,n): return page
        with patch.dict('sys.modules',{'pypdfium2':SimpleNamespace(PdfDocument=lambda data:Doc())}):
            self.assertIn('Local words',native_pages(raw,None)[0])
            self.assertEqual(rasterize_page(raw,1,dpi=150,max_pixels=10000),png(100,100))
        self.assertIn('bitmap',closes)
        self.assertIn('image',closes)
        self.assertIn('page',closes)
        self.assertIn('textpage',closes)


class WaitTests(unittest.TestCase):
    setUp = ft.FiletransTests.setUp
    start = ft.FiletransTests.start
    def clock(self, wait=6):
        self.now=0
        self.ctx.update(asr_wait_seconds=wait, asr_poll_interval_s=2,
            asr_monotonic=lambda:self.now, asr_sleep=lambda seconds:setattr(self,'now',self.now+seconds))

    def test_waits_then_returns_full_text_once(self):
        self.clock()
        self.http.steps=[policy(),(200,b'',{}),accepted(),accepted(),success(),reply(transcript())]
        result=self.start()
        self.assertEqual(result.status,'ok')
        self.assertIn('Do not pay 42.',result.data['transcript_raw'])
        self.assertEqual(self.now,4)
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)

    def test_mcp_initial_long_call_returns_transcript(self):
        from adapters.multimodal.mcp_server import call_tool
        self.clock()
        self.flow=ft.FiletransTests.flow.__get__(self)
        self.flow()
        self.ctx.update(owner_ref='synthetic',client=self.client)
        result=call_tool('transcribe_audio',{'material_ref':self.audio.material.to_dict()},host_ctx=self.ctx)
        self.assertEqual(result['status'],'ok')
        self.assertIn('Do not pay 42.',result['data']['capability_result']['data']['transcript_raw'])

    def test_deadline_returns_job_ref_and_resume_still_works(self):
        self.clock(3)
        self.http.steps=[policy(),(200,b'',{}),accepted(),accepted()]
        result=self.start()
        self.assertEqual(result.status,'running',result.gaps)
        self.assertIn('asr_wait_timeout',result.gaps)
        self.assertEqual(result.job_ref,'attempt:synthetic')
        self.assertEqual(self.now,3)
        self.http.steps=[success(),reply(transcript())]
        self.assertEqual(self.start({'job_ref':result.job_ref}).status,'ok')
        self.assertEqual(len(self.sink.snapshot()['attempts']),1)

    def test_poll_io_counts_toward_deadline_and_uses_remaining_timeout(self):
        self.clock(6)
        self.http.steps=[policy(),(200,b'',{}),accepted(),accepted()]
        def before_send(request):
            if '/api/v1/tasks/' in str(request.url):
                self.assertLessEqual(request.extensions['timeout']['read'],1)
                self.now=6
        self.http.before_send=before_send
        result=self.start()
        self.assertEqual(result.status,'running')
        self.assertIn('asr_wait_timeout',result.gaps)
        self.assertEqual(self.now,6)
        self.assertEqual(result.job_ref,'attempt:synthetic')

    def test_hard_deadline_interrupts_a_blocking_poll(self):
        import time
        self.ctx.update(asr_wait_seconds=.04,asr_poll_interval_s=.001)
        self.http.steps=[policy(),(200,b'',{}),accepted(),accepted()]
        def block(request):
            if '/api/v1/tasks/' in str(request.url): time.sleep(.2)
        self.http.before_send=block
        started=time.monotonic()
        result=self.start()
        self.assertLess(time.monotonic()-started,.15)
        self.assertEqual(result.status,'running')
        self.assertIn('asr_wait_timeout',result.gaps)
        self.assertEqual(result.job_ref,'attempt:synthetic')

    def test_existing_host_timer_is_not_stolen(self):
        import signal
        self.ctx.update(asr_wait_seconds=1,asr_poll_interval_s=.001)
        self.http.steps=[policy(),(200,b'',{}),accepted()]
        previous=signal.getsignal(signal.SIGALRM)
        with patch('adapters.multimodal.asr.signal.getitimer',return_value=(1,0)):
            result=self.start()
        self.assertEqual(result.status,'running')
        self.assertIn('asr_wait_deadline_unavailable',result.gaps)
        self.assertEqual(signal.getsignal(signal.SIGALRM),previous)
        self.assertEqual(len(self.http.requests),3)

    def test_non_main_embedding_returns_job_ref_without_background_poll(self):
        self.ctx.update(asr_wait_seconds=1,asr_poll_interval_s=.001)
        self.http.steps=[policy(),(200,b'',{}),accepted()]
        with patch('adapters.multimodal.asr.threading.current_thread',return_value=object()):
            result=self.start()
        self.assertEqual(result.status,'running')
        self.assertIn('asr_wait_deadline_unavailable',result.gaps)
        self.assertEqual(len(self.http.requests),3)


class CodecTests(MaterialCase):
    def registered(self, name='clip.m4a', mime='audio/mp4'):
        ref=self.material(b'\0\0\0\x18ftypM4A '+b'\0'*12,name,mime)
        self.registry=MaterialRegistry(self.root,'synthetic')
        self.registry.register(ref,(self.root/ref.blob_ref).read_bytes(),category='audio')
        return ref

    def test_ffmpeg_missing_has_explicit_gap(self):
        from adapters.multimodal.asr import transcribe_audio
        ref=self.registered()
        with patch('adapters.multimodal.media.shutil.which',return_value=None):
            result=transcribe_audio(ref,{},host_ctx={**self.host,'media_tools':media.MediaTools(self.registry)},client=None)
        self.assertIn('ffmpeg_unavailable',result.gaps)

    def test_conversion_is_16k_mono_bounded_private(self):
        ref=self.registered('clip.mp4','video/mp4')
        calls=[]
        def run(argv,**limits):
            calls.append((argv,limits))
            if 'ffprobe' in argv[0]:
                return SimpleNamespace(stdout=json.dumps({'format':{'duration':'20'},'streams':[{'index':2,'codec_type':'audio'}]}).encode())
            return SimpleNamespace(stdout=b'\0\0'*160)
        with patch('adapters.multimodal.media.shutil.which',side_effect=lambda name:'/usr/bin/'+name):
            tools=media.MediaTools(self.registry,runner=run)
            child=tools.extract_audio(ref,2)
        import wave
        with wave.open(io.BytesIO(self.registry.content(child))) as wav:
            self.assertEqual(wav.getframerate(),16000)
            self.assertEqual(wav.getnchannels(),1)
        self.assertEqual(self.registry.resolve(child).stat().st_mode&0o777,0o600)
        self.assertIn('-t',calls[-1][0])
        self.assertLessEqual(calls[-1][1]['max_bytes'],100*1024*1024)

    def test_long_audio_extracts_mp3_at_16k_mono_with_bounded_size(self):
        ref=self.registered('clip.mp4','video/mp4')
        calls=[]
        def run(argv,**limits):
            calls.append((argv,limits))
            if 'ffprobe' in argv[0]:
                return SimpleNamespace(stdout=json.dumps({'format':{'duration':'7200'},'streams':[{'index':2,'codec_type':'audio'}]}).encode())
            return SimpleNamespace(stdout=b'ID3'+b'\0'*20)
        child=media.MediaTools(self.registry,runner=run).extract_audio(ref,2)
        self.assertEqual(child.mime,'audio/mpeg')
        cmd,limits=calls[-1]
        self.assertEqual(cmd[cmd.index('-ar')+1],'16000')
        self.assertEqual(cmd[cmd.index('-ac')+1],'1')
        self.assertIn('mp3',cmd)
        self.assertEqual(limits['max_bytes'],100*1024*1024)

    def test_duration_limit_refuses_instead_of_truncating(self):
        ref=self.registered()
        tools=media.MediaTools(self.registry,runner=lambda *a,**k: SimpleNamespace(stdout=json.dumps(
            {'format':{'duration':'20000'},'streams':[{'index':0,'codec_type':'audio'}]}).encode()))
        with patch('adapters.multimodal.media.shutil.which',side_effect=lambda name:'/usr/bin/'+name):
            with self.assertRaisesRegex(ValueError,'audio_duration_exceeds_limit'):
                tools.extract_audio(ref,0)

    def test_transcoded_video_job_is_bound_before_submit_and_resumes_original(self):
        from adapters.multimodal.asr import transcribe_audio
        from adapters.multimodal.production import JobStore
        from .bailian_fakes import FakeArtifacts
        ref=self.registered('clip.mp4','video/mp4')
        # A synthetic MP3 derivative forces the existing filetrans path.
        def run(argv,**limits):
            if 'ffprobe' in argv[0]:
                return SimpleNamespace(stdout=json.dumps({'format':{'duration':'70'},'streams':[{'index':2,'codec_type':'audio'}]}).encode())
            return SimpleNamespace(stdout=b'ID3'+b'\0'*20)
        store=JobStore(self.root); sink=MonthlyBudget(self.root)
        binding=BailianBinding(**binding_values(region='cn-beijing',workspace_id=None,
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
            dashscope_base_url='https://dashscope.aliyuncs.com',budget_ref=BUDGET_REF,data_policy=('audio',)))
        http=FakeHTTP(policy(),(200,b'',{}),accepted())
        client=BailianClient(binding,http.transport,lambda ref:dict(key='synthetic-key',provider='bailian',region='cn-beijing',workspace_id=None),sink)
        ctx=dict(self.host,resolve_blob=self.registry.resolve,media_tools=media.MediaTools(self.registry,runner=run),
            audio_profile=lambda child:{'duration_s':70,'track_ids':[0]},
            audio_upload=lambda child,track:{'content':self.registry.content(child),'filename':'audio.mp3','mime':child.mime},
            audio_source=self.registry.audio_source,binding=binding,job_store=store,artifact_sink=FakeArtifacts(),
            asr_sync_max_duration_s=60,asr_sync_max_bytes=1024*1024,asr_wait_seconds=0,
            task_ref='synthetic-codec',attempt_id='synthetic-codec-job',data_category='audio')
        def before_send(request):
            row=store.load('synthetic-codec-job')
            self.assertEqual(row[1]['source_material_ref'],ref.to_dict())
        http.before_send=before_send
        result=transcribe_audio(ref,{},host_ctx=ctx,client=client)
        self.assertEqual(result.status,'running',result.gaps)
        http.before_send=None
        self.registry.resolve(ref).unlink()
        http.steps=[success(),reply(transcript())]
        result=transcribe_audio(ref,{'job_ref':result.job_ref},host_ctx=ctx,client=client)
        self.assertEqual(result.status,'ok')
        self.assertEqual(len(sink.snapshot()['attempts']),1)

    def test_aac_adts_and_mp4_audio_mime_enter_extraction(self):
        from adapters.multimodal.asr import transcribe_audio
        from .bailian_fakes import FakeStore,FakeArtifacts
        for raw,name,mime in ((b'\xff\xf1'+b'\0'*16,'clip.aac','audio/aac'),
                              (b'\0\0\0\x18ftypisom'+b'\0'*12,'clip.m4a','audio/mp4')):
            ref=self.material(raw,name,mime)
            self.registry=MaterialRegistry(self.root,'synthetic')
            # Each fixture uses a different blob to avoid stale row identity.
            ref=MaterialRef(ref.source_ref,ref.revision,ref.sha256,ref.mime,ref.original_name,'blob:'+name,ref.fetched_at,(), 'original')
            self.registry.register(ref,raw,category='audio')
            ctx=dict(self.host,resolve_blob=self.registry.resolve,media_tools=media.MediaTools(self.registry))
            with patch('adapters.multimodal.media.shutil.which',return_value=None):
                result=transcribe_audio(ref,{},host_ctx=ctx,client=None)
            self.assertIn('ffmpeg_unavailable',result.gaps)
