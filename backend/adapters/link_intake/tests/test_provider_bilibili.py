"""Offline parser/security checks using the real foundation fetcher and vault."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from adapters.link_intake.providers.bilibili import BilibiliProvider, BilibiliResolutionError
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, Retention, AuthorizationError
from adapters.link_intake.service import ProviderRegistry, LinkIntakeService

ROOT = Path(__file__).parent / 'fixtures' / 'bilibili'
URL = 'https://www.bilibili.com/video/BV1Q541167Qg'
SCRATCH = '/tmp/assisthub-qle-20261007/resume-20261008/L-bilibili/payload-adapt/semantic-correction/tmp'

class Response:
    def __init__(self, content=b'x', status=200, headers=None):
        self.status=status; self.headers=headers or {}; self.body=io.BytesIO(content); self.closed=False
    def read(self,size):
        assert 0 < size <= 65536
        return self.body.read(size)
    def close(self): self.closed=True

class Transport:
    def __init__(self, responses): self.responses=list(responses); self.calls=[]
    def open(self,url,addresses):
        self.calls.append((url,addresses)); return self.responses.pop(0)

class BilibiliTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=SCRATCH); self.addCleanup(self.temp.cleanup)
        self.stage=Path(self.temp.name)
        self.now=datetime(2026,10,7,0,0,tzinfo=timezone.utc)
        self.clock=lambda:self.now
        self.binding=HostBinding('synthetic-owner','synthetic-task','source')
        self.locators=EphemeralLocators(self.binding,clock=self.clock)
        self.transport=Transport([]); self.dns_calls=[]
        def dns(host,port): self.dns_calls.append((host,port)); return ['93.184.216.34']
        self.fetcher=SecureFetcher(self.stage,resolver=dns,transport=self.transport,clock=self.clock)
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
    def page(self,name='public',extra=()):
        self.transport.responses=[Response((ROOT/(name+'.html')).read_bytes()),*extra]
    def raw(self,candidate): return self.locators.resolve(candidate.locator,binding=self.binding)
    def resolve(self,name='public',url=URL):
        self.page(name); return self.provider.resolve(url,{})
    def test_url_normalization_and_rejection(self):
        for url in [URL,URL+'/?p=2&spm_id_from=333','http://bilibili.com/video/av123','https://b23.tv/Ab12cdE']:
            self.assertTrue(self.provider.can_handle(url),url)
        for url in ['https://evil.bilibili.com/video/BV1Q541167Qg',URL+'.evil',URL+'?p=0',URL+'?p=2&p=3',URL+'?token=DUMMY','https://u:p@www.bilibili.com/video/BV1Q541167Qg','https://bilibili.com:8443/video/BV1Q541167Qg','https://b23.tv/a/b','https://bilibili.com/bangumi/play/ep1']:
            self.assertFalse(self.provider.can_handle(url),url)
        r=self.resolve(url='http://bilibili.com/video/BV1Q541167Qg/?spm_id_from=333')
        self.assertEqual(r.canonical_url,URL); self.assertEqual(self.transport.calls[0][0],URL)
    def test_public_fields_and_opaque_representations(self):
        r=self.resolve(); r.validate()
        self.assertEqual((r.source,r.source_id,r.kind,r.access),('bilibili','BV1Q541167Qg','video','public'))
        self.assertEqual((r.title,r.author),('Synthetic video','Synthetic uploader'))
        self.assertEqual(r.published_at,'2020-09-13T12:26:40+00:00')
        self.assertEqual({c.kind for c in r.candidates},{'video','audio','image'})
        self.assertEqual((datetime.fromisoformat(r.expires_at)-self.now).total_seconds(),86400)
        for c in r.candidates:
            self.assertTrue(c.locator.startswith('locator:'))
            self.assertLessEqual((datetime.fromisoformat(c.expires_at)-self.now).total_seconds(),3600)
        for secret in ('DUMMY','sign=','media.bilivideo','sha256','blob_ref','MaterialRef'):
            self.assertNotIn(secret,json.dumps(r.to_dict()))
        self.assertEqual(list(self.stage.iterdir()),[])
    def test_private_preview_remains_private(self):
        self.assertEqual(self.resolve('restricted_preview').access,'private')
    def test_deleted_private_rate_risk_fixed_errors(self):
        for fixture,reason in [('deleted','unavailable'),('private','unavailable'),('ratelimited','unavailable'),('risk','unavailable')]:
            with self.subTest(fixture=fixture):
                self.page(fixture)
                with self.assertRaises(ProviderResolutionError) as err: self.provider.resolve(URL,{})
                self.assertIs(type(err.exception),ProviderResolutionError)
                self.assertEqual(err.exception.reason,reason)
                self.assertEqual(list(self.stage.iterdir()),[])
    def test_short_redirect_and_av_canonical(self):
        self.transport.responses=[Response(status=302,headers={'location':URL+'?spm_id_from=333'}),Response((ROOT/'public.html').read_bytes())]
        r=self.provider.resolve('https://b23.tv/Ab12cdE',{})
        self.assertEqual(r.canonical_url,URL); self.assertEqual(len(self.dns_calls),2)
        self.assertEqual(self.resolve(url='https://bilibili.com/video/av123').canonical_url,URL)
    def test_av_redirect_to_bv_still_checks_original_aid(self):
        self.transport.responses=[Response(status=302,headers={'location':URL}),Response((ROOT/'public.html').read_bytes())]
        self.assertEqual(self.provider.resolve('https://bilibili.com/video/av123',{}).canonical_url,URL)
        self.transport.responses=[Response(status=302,headers={'location':URL}),Response((ROOT/'public.html').read_bytes())]
        with self.assertRaisesRegex(BilibiliResolutionError,'identity_mismatch'):
            self.provider.resolve('https://bilibili.com/video/av124',{})
    def test_short_part_preserved_and_direct_mismatch_rejected(self):
        self.transport.responses=[Response(status=302,headers={'location':URL+'?p=2&spm_id_from=333'}),Response((ROOT/'part2.html').read_bytes())]
        r=self.provider.resolve('https://b23.tv/Ab12cdE',{})
        self.assertEqual(r.canonical_url,URL+'?p=2'); self.assertEqual(r.source_id,'BV1Q541167Qg_p2')
        self.page()
        with self.assertRaisesRegex(BilibiliResolutionError,'identity_mismatch'):
            self.provider.resolve('https://bilibili.com/video/BV1Q541167Qx',{})
    def test_wrong_part_payload_fails_closed(self):
        text=(ROOT/'public.html').read_text().replace('"cid": 456','"cid": 999')
        self.transport.responses=[Response(text.encode())]
        with self.assertRaisesRegex(BilibiliResolutionError,'part_mismatch'): self.provider.resolve(URL+'?p=2',{})
    def test_page_redirect_external_private_and_downgrade_blocked(self):
        for target in ['https://example.org/stolen?token=DUMMY','https://127.0.0.1/a','http://www.bilibili.com/video/BV1Q541167Qg']:
            self.transport.responses=[Response(status=302,headers={'location':target})]
            count=len(self.transport.calls)
            with self.assertRaises(BilibiliResolutionError) as err: self.provider.resolve('https://b23.tv/Ab12cdE',{})
            self.assertNotIn('DUMMY',str(err.exception)); self.assertEqual(len(self.transport.calls),count+1)
    def test_page_mixed_dns_never_opens(self):
        self.fetcher.resolver=lambda h,p:['93.184.216.34','10.0.0.1']
        with self.assertRaises(BilibiliResolutionError): self.provider.resolve(URL,{})
        self.assertFalse(self.transport.calls)
    def test_http_failures_honest_and_no_tokens(self):
        for status in (401,403,404,410,412,429,503):
            self.transport.responses=[Response(status=status)]
            with self.assertRaises(FetchError) as err: self.provider.resolve(URL,{})
            self.assertEqual(err.exception.http_status,status)
            self.assertEqual(str(err.exception),'http_failed')
        self.assertEqual(self.locators._entries,{})
    def test_payload_bound_and_interrupt_cleanup(self):
        for response in [Response(b'x'*(2*1024*1024+1)),Response(b'x',headers={'content-length':'99'})]:
            self.transport.responses=[response]
            with self.assertRaises(BilibiliResolutionError): self.provider.resolve(URL,{})
            self.assertEqual(list(self.stage.iterdir()),[]); self.assertTrue(response.closed)
        r=Response()
        r.read=lambda s:(_ for _ in ()).throw(OSError('https://evil/?cookie=DUMMY'))
        self.transport.responses=[r]
        with self.assertRaises(BilibiliResolutionError) as err: self.provider.resolve(URL,{})
        self.assertNotIn('DUMMY',str(err.exception)); self.assertIsNone(err.exception.__cause__)
    def test_no_shape_guess_or_javascript_execution(self):
        for content in [b'<html>login</html>',b'<script>window.__INITIAL_STATE__=eval("DUMMY")</script>',b'{"video":{"url":"https://evil/"}}']:
            self.transport.responses=[Response(content)]
            with self.assertRaises(BilibiliResolutionError): self.provider.resolve(URL,{})
    def test_expired_media_is_not_issued_cover_can_remain(self):
        r=self.resolve('expired'); self.assertEqual([c.kind for c in r.candidates],['image'])
    def test_provider_shorter_deadline_and_expired_vault(self):
        deadline=int((self.now+timedelta(seconds=90)).timestamp())
        text=(ROOT/'public.html').read_text().replace('1791332400',str(deadline))
        self.transport.responses=[Response(text.encode())]
        r=self.provider.resolve(URL,{})
        c=next(c for c in r.candidates if c.kind=='video')
        self.assertEqual(datetime.fromisoformat(c.expires_at),self.now+timedelta(seconds=90))
        self.now+=timedelta(seconds=91)
        with self.assertRaises(AuthorizationError): self.raw(c)
    def test_known_expiry_forms_are_conservative(self):
        epoch=int((self.now+timedelta(seconds=30)).timestamp())
        for key,value in [('expires',str(epoch)),('wsTime',format(epoch,'x')),('deadline','invalid')]:
            text=(ROOT/'public.html').read_text().replace('deadline=1791332400',key+'='+value)
            self.transport.responses=[Response(text.encode())]
            r=self.provider.resolve(URL,{})
            media=[c for c in r.candidates if c.kind in ('video','audio')]
            if value=='invalid': self.assertEqual(media,[])
            else:
                self.assertEqual(len(media),2)
                self.assertEqual(datetime.fromisoformat(media[0].expires_at),self.now+timedelta(seconds=30))
    def test_staging_directory_replacement_cannot_bypass_host_identity(self):
        moved=self.stage.with_name(self.stage.name+'-moved')
        self.stage.rename(moved)
        self.stage.mkdir(mode=0o700)
        try:
            self.page()
            with self.assertRaisesRegex(BilibiliResolutionError,'resolution_fetch_failed'): self.provider.resolve(URL,{})
            self.assertFalse(self.transport.calls)
        finally:
            self.stage.rmdir()
            moved.rename(self.stage)
    def test_durl_is_ordered_fragments_not_fabricated_combined_video(self):
        r=self.resolve('durl'); videos=[c for c in r.candidates if c.kind=='video']
        self.assertEqual(len(videos),2)
        self.assertEqual([self.raw(c).split('/')[-1] for c in videos],['part1.mp4','part2.mp4'])
    def test_real_subtitle_api_payload_yields_json_original(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        self.page(extra=[Response((ROOT/'subtitle.json').read_bytes())])
        r=self.provider.resolve(URL,{})
        c=next(c for c in r.candidates if c.kind=='text')
        self.assertEqual(c.mime,'application/json'); self.assertTrue(c.original_name.endswith('.json'))
        self.assertIn('DUMMY_SUBTITLE',self.raw(c)); self.assertNotIn('DUMMY',json.dumps(r.to_dict()))
        self.assertEqual(self.transport.calls[-1][0],'https://api.bilibili.com/x/player/wbi/v2?bvid=BV1Q541167Qg&cid=456')
        self.assertEqual(list(self.stage.iterdir()),[])
    def test_subtitle_login_or_failure_does_not_invent_text(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        for response in [Response((ROOT/'subtitle_login.json').read_bytes()),Response(status=403)]:
            self.page(extra=[response]); r=self.provider.resolve(URL,{})
            self.assertNotIn('text',[c.kind for c in r.candidates])
    def test_context_dependencies_are_host_objects_only(self):
        provider=BilibiliProvider()
        self.page(); r=provider.resolve(URL,{'fetcher':self.fetcher,'locators':self.locators,'clock':self.clock})
        self.assertEqual(r.access,'public')
        for ctx in [{},{'fetcher':'http://evil','locators':{}},{'owner':'forged'},{'credentials':'DUMMY'}]:
            with self.assertRaises(BilibiliResolutionError): provider.resolve(URL,ctx)
    def test_foundation_registry_service_fetch_boundary(self):
        class Authority:
            def authorize(inner,*args,**kw): return True
        class Records:
            def find(inner,*args): return None
            def resolve(inner,*args): return None
        retained=self.stage/'retained'
        retention=Retention(retained,Authority(),existing_records=Records())
        service=LinkIntakeService(ProviderRegistry({'bilibili':self.provider}),self.fetcher,object(),retention,self.binding,self.locators,clock=self.clock)
        self.page(); receipt=service.resolve(URL)
        self.assertEqual(receipt.status,'ok'); self.assertIsNone(receipt.original)
        c=next(c for c in receipt.result.candidates if c.kind=='video')
        self.transport.responses=[Response(b'\x00\x00\x00\x18ftypisomsynthetic')]
        fetched=service.fetch(receipt.result,[c.candidate_id])[0]
        self.assertEqual(fetched.status,'ok'); self.assertTrue(fetched.result.startswith('stage:'))
        self.assertIsNone(fetched.original)
    def test_alternate_dash_keys_unsupported_mime_and_secret_metadata(self):
        text=(ROOT/'public.html').read_text().replace('"baseUrl"','"url"').replace('"mimeType"','"mime_type"')
        text=text.replace('Synthetic video','https://media/?cookie=DUMMY')
        self.transport.responses=[Response(text.encode())]
        r=self.provider.resolve(URL,{})
        self.assertIsNone(r.title); self.assertIn('video',[c.kind for c in r.candidates])
        text=text.replace('video/mp4','application/unknown')
        self.transport.responses=[Response(text.encode())]
        self.assertNotIn('video',[c.kind for c in self.provider.resolve(URL,{}).candidates])
    def test_all_representations_absent_fails_without_vault_entries(self):
        text=(ROOT/'expired.html').read_text().replace('//i0.hdslb.com/bfs/archive/synthetic.jpg','not-a-url')
        self.transport.responses=[Response(text.encode())]
        with self.assertRaisesRegex(BilibiliResolutionError,'no_supported_representations'): self.provider.resolve(URL,{})
        self.assertEqual(self.locators._entries,{})
    def test_final_audio_initial_private_dns_is_guarded(self):
        text=(ROOT/'public.html').read_text().replace('https://media.bilivideo.com/audio.m4s','https://127.0.0.1/audio.m4s')
        self.transport.responses=[Response(text.encode())]
        r=self.provider.resolve(URL,{})
        c=next(c for c in r.candidates if c.kind=='audio')
        with self.assertRaises(FetchError): self.fetcher.fetch(c,self.raw(c))
        self.assertEqual(list(self.stage.iterdir()),[])
    def test_subtitle_redirect_external_denied_without_extra_connection(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        self.page(extra=[Response(status=302,headers={'location':'https://example.org/secret?cookie=DUMMY'})])
        r=self.provider.resolve(URL,{})
        self.assertNotIn('text',[c.kind for c in r.candidates]); self.assertEqual(len(self.transport.calls),2)
    def test_final_media_redirect_private_is_guarded(self):
        r=self.resolve(); c=next(c for c in r.candidates if c.kind=='video')
        self.transport.responses=[Response(status=302,headers={'location':'https://127.0.0.1/private'})]
        with self.assertRaises(FetchError): self.fetcher.fetch(c,self.raw(c))
        self.assertEqual(list(self.stage.iterdir()),[])

class BilibiliHTTPTests(unittest.TestCase):
    """Typed-status repair against the actual foundation registry/service."""
    setUp=BilibiliTests.setUp
    page=BilibiliTests.page
    def service(self,providers=None,authority=None):
        class Authority:
            def authorize(inner,*args,**kw): return True
        class Records:
            def find(inner,*args): raise AssertionError('resolution has no material')
            def resolve(inner,*args): raise AssertionError('resolution has no retained ref')
        retention=Retention(self.stage/'retained',authority or Authority(),existing_records=Records())
        return LinkIntakeService(ProviderRegistry(providers or {'bilibili':self.provider}),self.fetcher,
                                 object(),retention,self.binding,self.locators,clock=self.clock)
    def no_stage_or_tokens(self,service=None):
        self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
        self.assertEqual(self.locators._entries,{})
        if service is not None:
            self.assertEqual(service._staged,{})
            self.assertEqual(service._resolved,set())
    def http_response(self,status):
        response=Response(b'body DUMMY_COOKIE https://media/?sign=DUMMY_SIGN',status,
                          {'set-cookie':'DUMMY_COOKIE','x-secret':'DUMMY_HEADER'})
        response.read=lambda size: (_ for _ in ()).throw(AssertionError('HTTP error body must not be read'))
        self.transport.responses=[response]
        return response
    def test_direct_read_and_outer_resolve_preserve_typed_http(self):
        for status in (100,401,403,404,410,412,429,500,503,599):
            for operation in ('read','resolve'):
                with self.subTest(status=status,operation=operation):
                    response=self.http_response(status)
                    with self.assertRaises(FetchError) as error:
                        if operation=='read': self.provider._read(URL,self.fetcher,self.now)
                        else: self.provider.resolve(URL,{})
                    self.assertEqual(error.exception.http_status,status)
                    self.assertEqual(error.exception.args,('http_failed',))
                    self.assertIsNone(error.exception.__cause__)
                    self.assertTrue(error.exception.__suppress_context__)
                    self.assertTrue(response.closed)
                    self.no_stage_or_tokens()
    def test_actual_service_http_receipt_mapping(self):
        service=self.service()
        for status,receipt_status,reason in [(401,'needs_authorization','http_access_denied'),
                (403,'needs_authorization','http_access_denied'),(404,'unavailable','not_found'),
                (410,'unavailable','not_found'),(429,'unavailable','rate_limited'),
                (412,'unavailable','http_unavailable'),(503,'unavailable','http_unavailable')]:
            with self.subTest(status=status):
                response=self.http_response(status)
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),(receipt_status,reason))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                output=json.dumps(receipt.to_dict())
                for secret in ('DUMMY','cookie','sign=','media','headers','locator'): self.assertNotIn(secret,output)
                self.assertTrue(response.closed); self.no_stage_or_tokens(service)
    def test_optional_subtitle_http_omits_failed_text_preserves_originals(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        service=self.service()
        for status in (401,429,503):
            for operation in ('direct','service'):
                with self.subTest(status=status,operation=operation):
                    response=self.http_response(status)
                    self.page(extra=[response])  # actual primary status200 HTML
                    before=len(self.locators._entries)
                    if operation=='direct':
                        resolution=self.provider.resolve(URL,{})
                    else:
                        receipt=service.resolve(URL)
                        self.assertEqual((receipt.status,receipt.reason),('ok',None))
                        self.assertIsNone(receipt.original)
                        resolution=receipt.result
                        self.assertEqual(service._staged,{})
                    resolution.validate()
                    self.assertEqual(resolution.access,'public')
                    self.assertEqual({c.kind for c in resolution.candidates},{'video','audio','image'})
                    self.assertEqual({c.mime for c in resolution.candidates},{'video/mp4','audio/mp4','image/jpeg'})
                    self.assertEqual(len(resolution.candidates),3)
                    self.assertEqual(len(self.locators._entries),before+3)
                    self.assertTrue(response.closed)
                    self.assertEqual(list(self.transport.responses),[])
                    self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
                    payload=json.dumps(resolution.to_dict())
                    for secret in ('DUMMY','cookie','sign=','http_status'):
                        self.assertNotIn(secret,payload)
    def test_optional_http_outage_with_no_supported_originals_still_fails(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        service=self.service()
        content=(ROOT/'expired.html').read_text().replace('//i0.hdslb.com/bfs/archive/synthetic.jpg','not-a-url').encode()
        for status in (401,429,503):
            with self.subTest(status=status):
                response=self.http_response(status)
                self.transport.responses=[Response(content,status=200),response]
                with self.assertRaises(BilibiliResolutionError) as error: self.provider.resolve(URL,{})
                self.assertEqual(error.exception.code,'bilibili_no_supported_representations')
                self.assertFalse(hasattr(error.exception,'http_status'))
                self.assertTrue(response.closed)
                self.no_stage_or_tokens(service)
                response=self.http_response(status)
                self.transport.responses=[Response(content,status=200),response]
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.no_stage_or_tokens(service)
    def test_http_failure_allows_actual_leaf_successful_fallback(self):
        first=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
        class First:
            def can_handle(inner,url): return first.can_handle(url)
            def resolve(inner,url,ctx): return first.resolve(url,ctx)
        service=self.service({'first':First(),'bilibili':self.provider})
        for status in (401,403,404,410,429,503):
            with self.subTest(status=status):
                denied=self.http_response(status)
                self.transport.responses=[denied,Response((ROOT/'public.html').read_bytes())]
                receipt=service.resolve(URL)
                self.assertEqual(receipt.status,'ok'); self.assertIsNone(receipt.reason)
                self.assertEqual(receipt.result.source,'bilibili')
                self.assertIsNone(receipt.original); self.assertTrue(denied.closed)
                self.assertFalse(service._staged)
                self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
    def test_typed_failure_aggregation_and_failed_fallback_keep_http_evidence(self):
        service=self.service({'first':self.provider,'bilibili':self.provider})
        for statuses,expected in [((404,403),('needs_authorization','http_access_denied')),
                                  ((429,404),('unavailable','rate_limited')),
                                  ((410,503),('unavailable','http_unavailable'))]:
            with self.subTest(statuses=statuses):
                self.transport.responses=[Response(status=status) for status in statuses]
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),expected)
                self.no_stage_or_tokens(service)
        class Broken:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise ValueError('404 DUMMY_COOKIE')
        service=self.service({'bilibili':self.provider,'broken':Broken()})
        self.http_response(403); receipt=service.resolve(URL)
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','http_access_denied'))
        self.no_stage_or_tokens(service)
    def test_typed_errors_are_sanitized_at_read_and_outer_wrappers(self):
        for operation in ('read','resolve'):
            error=FetchError('https://media/?sign=DUMMY_SIGN cookie=DUMMY_COOKIE',http_status=403)
            target=patch.object(SecureFetcher,'fetch',side_effect=error) if operation=='read' else patch.object(self.provider,'_read',side_effect=error)
            with target:
                with self.assertRaises(FetchError) as forwarded:
                    if operation=='read': self.provider._read(URL,self.fetcher,self.now)
                    else: self.provider.resolve(URL,{})
            self.assertEqual(forwarded.exception.http_status,403)
            self.assertEqual(forwarded.exception.args,('http_failed',))
            self.assertNotIn('DUMMY',str(forwarded.exception))
            self.assertIsNone(forwarded.exception.__cause__)
            self.no_stage_or_tokens()
    def test_legacy_failure_isolation_keeps_real_leaf_success(self):
        class Broken:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise ValueError('403 cookie=DUMMY')
        class ProbeBroken:
            def can_handle(inner,url): raise FetchError('DUMMY',http_status=403)
        service=self.service({'broken':Broken(),'probe_broken':ProbeBroken(),'bilibili':self.provider})
        self.page(); receipt=service.resolve(URL)
        self.assertEqual(receipt.status,'ok'); self.assertEqual(receipt.result.source,'bilibili')
        self.assertNotIn('DUMMY',json.dumps(receipt.to_dict())); self.assertIsNone(receipt.original)
    def test_current_authority_denial_preempts_http_and_fallback(self):
        class Authority:
            def authorize(inner,*args,**kw): return False
        class Fallback:
            def can_handle(inner,url): raise AssertionError('must not reach fallback')
        service=self.service({'bilibili':self.provider,'fallback':Fallback()},Authority())
        self.http_response(429)
        receipt=service.resolve(URL)
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertFalse(self.transport.calls); self.no_stage_or_tokens(service)
    def test_authority_revocation_after_http_then_fallback_blocks_release(self):
        class Authority:
            allowed=True
            def authorize(inner,*args,**kw): return inner.allowed
        authority=Authority()
        provider=self.provider
        class Fallback:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx):
                result=provider.resolve(url,ctx)
                authority.allowed=False
                return result
        service=self.service({'first':provider,'bilibili':Fallback()},authority)
        denied=self.http_response(403)
        self.transport.responses=[denied,Response((ROOT/'public.html').read_bytes())]
        receipt=service.resolve(URL)
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
        self.assertEqual(service._resolved,set()); self.assertEqual(service._staged,{})
        self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
    def test_no_string_cause_or_untyped_status_inference(self):
        untyped=ValueError('HTTP 403 cookie=DUMMY'); untyped.http_status=403
        nonhttp=FetchError('HTTP 403 cookie=DUMMY')
        nonhttp.__cause__=FetchError('http_failed',http_status=403)
        for error in [untyped,nonhttp,ValueError('429 rate_limited')]:
            with self.subTest(error_type=type(error).__name__):
                with patch.object(self.provider,'_read',side_effect=error):
                    receipt=self.service().resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
                self.assertNotIn('DUMMY',json.dumps(receipt.to_dict())); self.no_stage_or_tokens()
    def test_malformed_mutated_metadata_and_http_reply_are_not_coerced(self):
        class IntLike(int): pass
        class BrokenStatus(FetchError):
            @property
            def http_status(inner): raise ValueError('DUMMY')
            @http_status.setter
            def http_status(inner,value): pass
        for status in (None,True,False,'403',403.0,99,600,IntLike(403),{'status':403}):
            with self.subTest(status_type=type(status).__name__):
                error=FetchError('DUMMY'); error.http_status=status
                with patch.object(self.provider,'_read',side_effect=error):
                    receipt=self.service().resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
                self.no_stage_or_tokens()
        with patch.object(self.provider,'_read',side_effect=BrokenStatus('DUMMY')):
            self.assertEqual(self.service().resolve(URL).status,'failed')
        for status in ('403',403.0,True,99,600):
            self.http_response(status)
            receipt=self.service().resolve(URL)
            self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
            self.no_stage_or_tokens()
    def test_negative_platform_payloads_do_not_fabricate_http(self):
        service=self.service()
        for fixture,reason in [('private','unavailable'),('deleted','unavailable'),('ratelimited','unavailable'),('risk','unavailable')]:
            with self.subTest(fixture=fixture):
                self.page(fixture)
                with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
                self.assertIs(type(error.exception),ProviderResolutionError)
                self.assertFalse(hasattr(error.exception,'http_status'))
                self.page(fixture); receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('needs_authorization' if reason=='private' else 'unavailable',reason))
                self.no_stage_or_tokens(service)
    def test_nonhttp_redirect_policy_keeps_legacy_failure(self):
        self.transport.responses=[Response(status=302,headers={'location':'https://127.0.0.1/?cookie=DUMMY'})]
        receipt=self.service().resolve('https://b23.tv/Ab12cdE')
        self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
        self.assertEqual(len(self.transport.calls),1)
        self.assertNotIn('DUMMY',json.dumps(receipt.to_dict())); self.no_stage_or_tokens()

class BilibiliPayloadTests(unittest.TestCase):
    """HTTP200 parsing through actual leaf/fetcher/registry/service, no provider mock."""
    setUp=BilibiliTests.setUp
    page=BilibiliTests.page
    service=BilibiliHTTPTests.service
    no_stage_or_tokens=BilibiliHTTPTests.no_stage_or_tokens
    def payload(self,code):
        state={'error':{'code':code,'trueCode':code,'message':'DUMMY_COOKIE https://media/?sign=DUMMY_SIGN'}}
        return ('<html><script>window.__INITIAL_STATE__='+json.dumps(state)+';</script></html>').encode()
    def test_existing_http200_payload_categories_exact_type_and_actual_service(self):
        service=self.service()
        for fixture,reason in [('private','unavailable'),('deleted','unavailable'),('ratelimited','unavailable'),('risk','unavailable')]:
            with self.subTest(fixture=fixture):
                response=Response((ROOT/(fixture+'.html')).read_bytes(),status=200)
                self.transport.responses=[response]
                with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
                self.assertIs(type(error.exception),ProviderResolutionError)
                self.assertIs(type(error.exception.reason),str)
                self.assertEqual(error.exception.reason,reason)
                self.assertEqual(error.exception.args,('provider_resolution_failed',))
                self.assertFalse(hasattr(error.exception,'http_status'))
                self.assertTrue(response.closed); self.no_stage_or_tokens()
                self.page(fixture); receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('needs_authorization' if reason=='private' else 'unavailable',reason))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.no_stage_or_tokens(service)
    def test_auth_risk_json_codes_do_not_prove_private_or_rate_limit(self):
        service=self.service()
        for code in (-403,-101,-412,-352,-401,429):
            for operation in ('direct','service'):
                with self.subTest(code=code,operation=operation):
                    response=Response(self.payload(code),status=200)
                    self.transport.responses=[response]
                    if operation=='direct':
                        with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
                        self.assertIs(type(error.exception),ProviderResolutionError)
                        self.assertEqual(error.exception.reason,'unavailable')
                        self.assertFalse(hasattr(error.exception,'http_status'))
                    else:
                        receipt=service.resolve(URL)
                        self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                        self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                        self.assertNotIn('DUMMY',json.dumps(receipt.to_dict()))
                    self.assertTrue(response.closed); self.no_stage_or_tokens(service)
    def test_risk_voucher_does_not_prove_rate_limiting(self):
        service=self.service()
        for voucher in ('DUMMY_VOUCHER','challenge-present'):
            for operation in ('direct','service'):
                with self.subTest(voucher=voucher,operation=operation):
                    content=('<html><script>window._riskdata_='+json.dumps({'v_voucher':voucher})+';</script></html>').encode()
                    response=Response(content,status=200); self.transport.responses=[response]
                    if operation=='direct':
                        with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
                        self.assertEqual(error.exception.reason,'unavailable')
                        self.assertFalse(hasattr(error.exception,'http_status'))
                    else:
                        receipt=service.resolve(URL)
                        self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                        self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                    self.assertTrue(response.closed); self.no_stage_or_tokens(service)
    def test_unknown_codes_and_ambiguous_deletion_are_generic(self):
        for code in (-404,123456):
            with self.subTest(code=code):
                self.transport.responses=[Response(self.payload(code),status=200)]
                with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
                self.assertEqual(error.exception.reason,'unavailable')
                self.transport.responses=[Response(self.payload(code),status=200)]
                receipt=self.service().resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                self.assertNotIn('DUMMY',json.dumps(receipt.to_dict())); self.no_stage_or_tokens()
    def test_unproven_marker_and_malformed_code_stay_unclassified(self):
        contents=[self.payload('-403'),self.payload(-403.0),self.payload(True),
                  b'<html>private deleted rate_limited unsupported DUMMY_COOKIE</html>',
                  b'<html><script>window._riskdata_={"v_voucher":{"reason":"private"}};</script></html>',
                  b'<html><script>window.__INITIAL_STATE__={"error":{"reason":"private"}};</script></html>']
        for content in contents:
            with self.subTest(content_kind=contents.index(content)):
                self.transport.responses=[Response(content,status=200)]
                receipt=self.service().resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('failed','resolution_failed'))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.assertNotIn('DUMMY',json.dumps(receipt.to_dict())); self.no_stage_or_tokens()
    def test_payload_failure_allows_actual_leaf_success_fallback(self):
        first=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
        second=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
        service=self.service({'first':first,'bilibili':second})
        for fixture in ('private','deleted','ratelimited','risk'):
            with self.subTest(fixture=fixture):
                responses=[Response((ROOT/(fixture+'.html')).read_bytes(),status=200),Response((ROOT/'public.html').read_bytes(),status=200)]
                self.transport.responses=responses.copy()
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('ok',None))
                self.assertEqual(receipt.result.source,'bilibili')
                self.assertEqual(receipt.result.access,'public')
                self.assertEqual({c.kind for c in receipt.result.candidates},{'video','audio','image'})
                self.assertIsNone(receipt.original); self.assertFalse(service._staged)
                self.assertTrue(all(r.closed for r in responses))
                self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
    def test_conflicting_actual_leaf_payloads_are_safe_generic(self):
        first=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
        second=BilibiliProvider(self.fetcher,self.locators,clock=self.clock)
        service=self.service({'first':first,'bilibili':second})
        for pair in [('private','ratelimited'),('ratelimited','private'),('private','deleted')]:
            with self.subTest(pair=pair):
                self.transport.responses=[Response((ROOT/(fixture+'.html')).read_bytes(),status=200) for fixture in pair]
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
                self.no_stage_or_tokens(service)
        for first_content in [self.payload('-403'),b'<html>unsupported DUMMY</html>']:
            self.transport.responses=[Response(first_content,status=200),Response((ROOT/'private.html').read_bytes(),status=200)]
            receipt=service.resolve(URL)
            self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
            self.no_stage_or_tokens(service)
    def test_current_authority_denies_payload_acquisition(self):
        class Authority:
            def authorize(inner,*args,**kwargs): return False
        service=self.service(authority=Authority())
        self.page('private'); receipt=service.resolve(URL)
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertFalse(self.transport.calls); self.no_stage_or_tokens(service)
    def test_optional_http200_payload_failure_preserves_originals(self):
        self.provider=BilibiliProvider(self.fetcher,self.locators,clock=self.clock,include_subtitles=True)
        service=self.service()
        for code in (-403,-404,-412,123456):
            with self.subTest(code=code):
                self.page(extra=[Response(json.dumps({'code':code,'message':'DUMMY_COOKIE'}).encode(),status=200)])
                receipt=service.resolve(URL)
                self.assertEqual((receipt.status,receipt.reason),('ok',None))
                self.assertEqual({c.kind for c in receipt.result.candidates},{'video','audio','image'})
                self.assertFalse(any(c.mime=='application/json' for c in receipt.result.candidates))
                self.assertIsNone(receipt.original); self.assertFalse(service._staged)
                self.assertFalse([x for x in self.stage.iterdir() if x.name.startswith('stage-')])
    def test_leaf_uses_finite_constructor_without_metadata(self):
        class StrSubclass(str): pass
        for reason in ('private','deleted','rate_limited','unavailable','unsupported'):
            error=ProviderResolutionError(reason)
            self.assertIs(type(error),ProviderResolutionError); self.assertEqual(error.reason,reason)
        for reason in (None,True,{},'DUMMY_COOKIE',StrSubclass('private')):
            with self.assertRaises(ValueError): ProviderResolutionError(reason)
        for keyword in ('metadata','url','http_status'):
            with self.assertRaises(TypeError): ProviderResolutionError('private',**{keyword:'DUMMY'})
        self.page('private')
        with self.assertRaises(ProviderResolutionError) as error: self.provider.resolve(URL,{})
        self.assertIs(type(error.exception),ProviderResolutionError)
        with self.assertRaises(AttributeError): error.exception.reason='deleted'

if __name__ == '__main__': unittest.main()
