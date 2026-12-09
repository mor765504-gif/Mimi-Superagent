"""Narrow public share input and offline adoption settlement; no live request."""
import unittest

class PublicSourceInputTests(unittest.TestCase):
    def test_only_exact_https_xhs_source_share_keys_get_the_exception(self):
        from adapters.share_intake.public_input import validate_link_input
        from adapters.link_intake.contracts import safe_url
        base='https://www.xiaohongshu.com/explore/'+'a'*24
        for tail in ('?xsec_token=public-share_1&xsec_source=pc_share','?xsec_token=A%2BB%2FC%3D'):
            with self.assertRaises(ValueError):safe_url(base+tail)
            self.assertEqual(validate_link_input(base+tail).hostname,'www.xiaohongshu.com')
        for url in ('https://example.org/?xsec_token=public','https://xiaohongshu.com.evil.test/explore/'+'a'*24+'?xsec_token=public',
                    base.replace('https:','http:')+'?xsec_token=public',base+'?xsec_token=',
                    base+'?xsec_token=one&xsec_token=two',base+'?xsec_token=ok&cookie=secret',
                    base+'?xsec_token=ok&signature=bad',base.replace('/explore/','/account/')+'?xsec_token=ok',
                    base+'?%78sec_token=encoded-name',base+'?xsec_token='+'x'*2049):
            with self.subTest(url_kind=url.split('?')[0]),self.assertRaises(ValueError):validate_link_input(url)
        self.assertEqual(validate_link_input('https://xhslink.cn/o/abc').hostname,'xhslink.cn')
        self.assertEqual(validate_link_input('https://chatgpt.com/share/example').hostname,'chatgpt.com')

from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
from adapters.link_intake.tests.test_wechat_content import page as article_page,URL as ARTICLE_URL
from adapters.link_intake.tests.test_xhs_backend import page as note_page,ID as NOTE_ID,image
from pathlib import Path
from urllib.parse import urlsplit
import io,json,zipfile
PNG=(Path(__file__).parents[1]/'link_intake/tests/fixtures/instagram/original.png').read_bytes()

class ContentTransport(Transport):
    def __init__(self,raw,bad_second=False):super().__init__();self.raw=raw;self.bad_second=bad_second
    def open(self,url,addresses):
        self.calls.append((url,addresses))
        if urlsplit(url).hostname in ('mp.weixin.qq.com','www.xiaohongshu.com'):
            return Response(self.raw)
        return Response(b'broken' if self.bad_second and '/b/' in url else PNG,
            headers={'content-type':'image/png'})

class ContentIntakeTests(_IntakeHarness):
    def article(self):
        return article_page('<p>LEAD</p><img src="https://mmbiz.qpic.cn/mmbiz_png/a/0?wx_fmt=png">'
            '<p>MIDDLE</p><img src="https://mmbiz.qpic.cn/mmbiz_png/b/0?wx_fmt=png"><p>TAIL</p>')
    def test_wechat_adopted_images_settle_and_offline_zip_readback(self):
        transport=ContentTransport(self.article())
        out,_,_,_=self.exercise(b'unused',url=ARTICLE_URL,transport=transport)
        self.assertEqual(out['status'],'ok')
        self.assertEqual(out['completeness']['media'],dict(status='complete',expected=2,observed=2))
        self.assertNotIn('media_adoption_pending',out['completeness']['missing_reasons'])
        self.assertFalse(any(f.get('representation')=='derived_offline' for f in out['files']))
        bundle=next(v for k,v in self.payload_by_filename.items() if k.endswith('.zip'))
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            html=archive.read('index.html').decode()
            self.assertIn('LEAD',html);self.assertIn('TAIL',html)
            self.assertNotIn('src="https:',html)
            self.assertEqual(len([n for n in archive.namelist() if n.startswith('assets/')]),2)
            self.assertTrue(all(archive.read(n)==PNG for n in archive.namelist() if n.startswith('assets/')))
            import tempfile,re
            with tempfile.TemporaryDirectory() as tmp:
                archive.extractall(tmp)  # Names above are the host's fixed safe entries.
                index=Path(tmp)/'index.html'
                for relative in re.findall(r'src="([^"]+)"',index.read_text()):
                    self.assertTrue((index.parent/relative).is_file())
                    self.assertEqual((index.parent/relative).read_bytes(),PNG)
    def test_xhs_functional_share_token_stays_private_and_unknown_query_is_exact(self):
        raw=note_page({'desc':'LEAD\nTAIL','type':'normal','imageList':[image('asset-one')]})
        url='https://www.xiaohongshu.com/explore/'+NOTE_ID+'?xsec_token=synthetic-public&xsec_source=pc_share'
        transport=ContentTransport(raw)
        out,_,_,_=self.exercise(b'unused',url=url,transport=transport)
        self.assertEqual(out['status'],'ok')
        self.assertIn('xsec_token=synthetic-public',transport.calls[0][0])
        self.assertNotIn('synthetic-public',json.dumps(out))
        canonical=next(v for k,v in self.payload_by_filename.items() if k.endswith('-canonical.json'))
        self.assertNotIn('xhscdn',canonical.decode());self.assertNotIn('synthetic-public',canonical.decode())
        out,_,t,_=self.exercise(b'unused',url=url+'&unsupported=query',transport=ContentTransport(raw))
        self.assertEqual(out['reason'],'unsupported_query');self.assertFalse(t.calls)
    def test_broken_image_keeps_position_and_partial_without_false_complete(self):
        out,_,_,_=self.exercise(b'unused',url=ARTICLE_URL,transport=ContentTransport(self.article(),bad_second=True))
        self.assertEqual(out['status'],'partial')
        self.assertEqual(out['completeness']['media'],dict(status='partial',expected=2,observed=1))
        bundle=next(v for k,v in self.payload_by_filename.items() if k.endswith('.zip'))
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            html=archive.read('index.html').decode()
            self.assertIn('[missing image_002]',html);self.assertIn('TAIL',html)
            self.assertEqual(len(archive.namelist()),2)

    def test_pure_text_html_is_self_contained_and_can_be_delivered_alone(self):
        raw=article_page('<p>LEAD</p><p>TAIL</p>')
        out,_,_,_=self.exercise(b'unused',url=ARTICLE_URL,transport=ContentTransport(raw))
        self.assertEqual(out['status'],'ok')
        html=next(f for f in out['files'] if f.get('representation')=='derived_offline')
        self.assertNotIn('src=',self.payload_by_filename[html['filename']].decode())
        self.assertEqual(out['completeness']['offline_resource_count'],0)

class OfflineSnapshotSafetyTests(unittest.TestCase):
    def test_only_pinned_adopted_bytes_are_read_and_symlinks_tamper_deadline_fail(self):
        from adapters.share_intake.content_export import read_adopted_snapshot
        from types import SimpleNamespace
        import tempfile,hashlib,time
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();sid='si_'+'a'*16;folder=root/sid;folder.mkdir()
            path=folder/'original';path.write_bytes(PNG)
            sha=hashlib.sha256(PNG).hexdigest()
            row=dict(snapshot_id=sid,size_bytes=len(PNG),sha256=sha,material_ref=dict(kind='original',sha256=sha))
            store=SimpleNamespace(root=root)
            self.assertEqual(read_adopted_snapshot(store,row),PNG)
            with self.assertRaisesRegex(ValueError,'request_deadline'):
                read_adopted_snapshot(store,row,deadline=time.monotonic()-1)
            outside=root/'outside';outside.write_bytes(PNG);path.unlink();path.symlink_to(outside)
            with self.assertRaises(OSError):read_adopted_snapshot(store,row)
            path.unlink();path.write_bytes(b'changed')
            with self.assertRaises(ValueError):read_adopted_snapshot(store,row)
            path.write_bytes(PNG);folder.rename(root/'other');folder.symlink_to(root/'other')
            with self.assertRaises(OSError):read_adopted_snapshot(store,row)
            for bad in ('../escape','/absolute','https://host/path'):
                with self.assertRaises(ValueError):read_adopted_snapshot(store,dict(row,snapshot_id=bad))


from adapters.tests.test_delivery_callers_real_authority import RealAuthorityFixture as _RealAuthorityFixture


class OptionalFailureHostTests(_RealAuthorityFixture):
    """Real host/Core store/HTTP handler, bounded provider and parser fault injection."""
    def exercise_optional(self, mode):
        from datetime import timedelta
        from unittest.mock import patch
        from assisthub_core.store import Store
        from adapters.link_intake.contracts import Candidate, LinkResolution
        from adapters.link_intake.fetch import SecureFetcher
        from adapters.link_intake.service import ProviderRegistry
        from adapters.link_intake.tests.test_fetch import Transport, Response, PDF
        from adapters.share_intake.link_host import LinkHost
        from adapters.share_intake.service import ShareIntake
        stage = self.root/'optional-stage'; stage.mkdir(mode=0o700)
        core_store = Store(self.root/'optional-db', self.root/'blobs')
        self.addCleanup(core_store.close)
        case = self
        class CorePort:
            def service(self, domain, operation, args):
                case.assertEqual((domain, operation), ('materials', 'adopt_original'))
                return core_store.adopt_original(stage, **args)
        class Provider:
            def can_handle(self, url): return True
            def resolve(self, url, context):
                end = (case.now+timedelta(minutes=10)).isoformat()
                candidates = [Candidate('original', 'document', 'application/pdf', 'original.pdf',
                    context['locators'].issue('https://example.org/original.pdf', end), end)]
                if mode in ('fetch', 'positive', 'both'):
                    candidates.append(Candidate('optional-document', 'document', 'application/pdf', 'optional.pdf',
                        context['locators'].issue('https://example.org/optional.pdf', end), end))
                return LinkResolution('fixture', 'item', url, 'document', 'Original', None, None,
                    'public', case.now.isoformat(), end, tuple(candidates))
            def describe_original(self, resolution, candidate, stage):
                return dict(requested_scope='original_document', required=['text'],
                    text=dict(status='complete', expected=1, observed=1),
                    media=dict(status='complete', expected=0, observed=0),
                    attachments=dict(status='complete', expected=0, observed=0),
                    source_snapshot_sha256=stage.sha256, missing_reasons=[])
        # The real provider context supplies the invocation-local locator vault.
        def registry(fetcher, locators, **kwargs):
            from types import SimpleNamespace
            provider = Provider()
            resolve = provider.resolve
            provider.resolve = lambda url, context: resolve(url, dict(context, locators=locators))
            return ProviderRegistry({'fixture':provider, **{name:SimpleNamespace(can_handle=lambda url:False)
                for name in ('wechat','xiaohongshu','x','reddit','instagram','bilibili')}})
        transport = Transport([Response(PDF), Response(PDF, status=503) if mode in ('fetch','both') else Response(PDF)])
        host = LinkHost(SecureFetcher(stage, resolver=lambda *a:['93.184.216.34'], transport=transport),
            CorePort(), self.root/'blobs', self.root/'refs', clock=lambda:self.now,
            release_authority=self.authority, receipt_journal=self.journal)
        from adapters.tests.test_delivery_callers_real_authority import SECRET
        share = ShareIntake(self.store, SECRET, 'https://fixture.invalid', None,
            channels={'link':(object(), 'fixed-chat')}, link_host=host, authority=self.authority)
        share._send = lambda *a: 'local-terminal'
        with patch('adapters.share_intake.link_host.provider_registry', side_effect=registry):
            if mode in ('derive', 'both'):
                with patch('adapters.share_intake.document_deriver.NativeDocumentDeriver.derive',
                           side_effect=RuntimeError('optional parser failed')):
                    out = host.create('https://example.org/item', 'link', share, requested_outputs=('document',))
            else:
                out = host.create('https://example.org/item', 'link', share)
        self.assertTrue(out['files'], out)
        original = next(f for f in out['files'] if f['filename']=='original.pdf')
        # Actual HTTP request parsing, signature, current authority and byte readback.
        parts = urlsplit(original['download_url'])
        response = self.http(parts.path+'?'+parts.query)
        self.assertEqual(int(response.split(b' ', 2)[1]), 200, response)
        payload = response.split(b'\r\n\r\n', 1)[1]
        import hashlib
        self.assertEqual(payload, PDF)
        self.assertEqual(len(payload), original['size_bytes'])
        self.assertEqual(hashlib.sha256(payload).hexdigest(), original['sha256'])
        return out

    def test_successful_original_optional_fetch_failure_is_partial_and_downloadable(self):
        out = self.exercise_optional('fetch')
        self.assertEqual(out['status'], 'partial', out)
        self.assertTrue(any(p['phase']=='fetch' and p['status']!='ok' for p in out['phases']), out)

    def test_successful_original_optional_derive_failure_is_partial_and_downloadable(self):
        out = self.exercise_optional('derive')
        self.assertEqual(out['status'], 'partial', out)
        failed = [p for p in out['phases'] if p['phase']=='derive' and p['status']!='ok']
        self.assertTrue(failed, out)
        self.assertEqual(failed[0]['reason'], 'derive_state_unknown_no_resend')

    def test_all_original_candidates_succeed_positive_host_is_ok(self):
        self.assertEqual(self.exercise_optional('positive')['status'], 'ok')

    def test_optional_fetch_and_derive_failures_both_remain_in_host_response(self):
        out = self.exercise_optional('both')
        self.assertEqual(out['status'], 'partial', out)
        self.assertEqual({p['phase'] for p in out['phases']
                          if p['status']!='ok' and p['phase'] in ('fetch','derive')}, {'fetch','derive'})
