"""Fallback source boundaries through the actual local MCP/Core/HTTP path."""
import hashlib,json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
from adapters.link_intake.media_backend import MediaBackend,MediaError,MediaStageFetcher
from adapters.link_intake.fetch import FetchError
from adapters.link_intake.media_validate import validate_media
from adapters.link_intake.providers.reddit import RedditProvider

BASE=Path(__file__).parents[1]/'link_intake/tests/fixtures'
class FailedBackend(MediaBackend):
    def run(self,*args,**kwargs):raise MediaError('unavailable')
class Routes(Transport):
    def __init__(self,source):super().__init__();self.source=source;self.source_page=None
    def open(self,url,addresses):
        self.calls.append((url,addresses));p=urlsplit(url)
        if p.hostname.endswith('reddit.com'):
            data=json.loads((BASE/'reddit/gallery.json').read_text())
            data[0]['data']['children'][0]['data']['gallery_data']['items']=[{'media_id':'one'}]
            return Response(json.dumps(data).encode(),headers={'content-type':'application/json'})
        if p.hostname=='i.redd.it':return Response((BASE/'instagram/poster.jpg').read_bytes(),headers={'content-type':'image/jpeg'})
        if p.hostname=='www.instagram.com':
            text=(BASE/'instagram/carousel.html').read_text()
            # Both formats are supported; the transport explicitly refuses WEBP below.
            start=text.index('window._sharedData = ')+len('window._sharedData = ')
            value=json.loads(text[start:text.rindex(';')])
            edges=value['entry_data']['PostPage'][0]['graphql']['shortcode_media']['edge_sidecar_to_children']['edges']
            edges[:]=[edges[0],edges[2]]
            self.source_page=('<html><script>window._sharedData = '+json.dumps(value)+';</script></html>').encode()
            return Response(self.source_page)
        if self.source=='instagram' and p.hostname=='scontent.cdninstagram.com' and p.path.endswith('.webp'):
            return Response(status=404)
        return Response((BASE/'instagram/original.png').read_bytes(),headers={'content-type':'image/png'})

class FallbackReviewTests(_IntakeHarness):
    def test_reddit_binary_reaches_decoder_without_text_identity_parser(self):
        original=RedditProvider.validate_original
        textual=[]
        def guard(provider,resolution,candidate,stage):
            textual.append(candidate.mime);return original(provider,resolution,candidate,stage)
        with patch.object(RedditProvider,'validate_original',guard),patch('adapters.link_intake.media_validate.validate_media',wraps=validate_media) as decoder:
            out,_,_,_=self.exercise(b'unused',url='https://www.reddit.com/r/synthetic/comments/abc123/a_title/',
                transport=Routes('reddit'),media_backend_factory=FailedBackend)
        self.assertEqual(decoder.call_count,2) # fetch plus pre-adopt
        self.assertFalse(any(m.startswith('image/') for m in textual))
        self.assertTrue(any(f['mime']=='image/jpeg' for f in out['files']))
        self.assertEqual(out['status'],'partial')
    def test_one_decoded_ig_candidate_does_not_prove_missing_webp_source_complete(self):
        url='https://www.instagram.com/p/Leaf_1/'
        original_fetch=MediaStageFetcher.fetch;blocked=[]
        def missing_source(fetcher,candidate,source_url,*,allowed_hosts=None):
            # Resolution may inspect the page, but this invocation cannot adopt it.
            if candidate.candidate_id=='original_page' and source_url==url:
                blocked.append(candidate.candidate_id)
                raise FetchError('http_failed',http_status=404)
            return original_fetch(fetcher,candidate,source_url,allowed_hosts=allowed_hosts)
        transport=Routes('instagram')
        with patch.object(MediaStageFetcher,'fetch',missing_source):
            out,_,_,_=self.exercise(b'unused',url=url,
                transport=transport,media_backend_factory=FailedBackend)
        self.assertEqual(len([f for f in out['files'] if f['mime']=='image/png']),1)
        self.assertEqual(out['status'],'partial')
        self.assertEqual(out['completeness']['media'],dict(status='unknown',expected=None,observed=1))
        self.assertIn('fallback_source_coverage_unverified',out['completeness']['missing_reasons'])
        self.assertIsNone(out['completeness']['source_snapshot_sha256'])
        self.assertEqual(blocked,['original_page'])
        self.assertFalse(any(f['filename']=='Leaf_1-original_page.html' for f in out['files']))
        self.assertTrue(any(urlsplit(call[0]).path.endswith('.webp') for call in transport.calls))
        self.assertTrue(any(p.get('phase')=='fetch' and p.get('reason')=='not_found' for p in out['phases']))

        # An adopted native catalog proves two source positions, even when one
        # media request fails. Preserve that knowledge and its exact source hash.
        transport=Routes('instagram')
        out,_,_,_=self.exercise(b'unused',url=url,
            transport=transport,media_backend_factory=FailedBackend)
        self.assertEqual(len([f for f in out['files'] if f['mime']=='image/png']),1)
        self.assertEqual(out['status'],'partial')
        self.assertEqual(out['completeness']['media'],dict(status='partial',expected=2,observed=1))
        source=self.payload_by_filename['Leaf_1-original_page.html']
        self.assertEqual(source,transport.source_page)
        self.assertEqual(out['completeness']['source_snapshot_sha256'],hashlib.sha256(source).hexdigest())
        self.assertNotIn('fallback_source_coverage_unverified',out['completeness']['missing_reasons'])
        self.assertTrue(any(urlsplit(call[0]).path.endswith('.webp') for call in transport.calls))
        self.assertTrue(any(p.get('phase')=='fetch' and p.get('reason')=='not_found' for p in out['phases']))

class FallbackSourceProofTests(unittest.TestCase):
    def test_source_descriptor_counts_only_adopted_content_and_preserves_binding(self):
        import tempfile,time
        from datetime import datetime,timezone,timedelta
        from dataclasses import replace
        from adapters.link_intake.contracts import Candidate,LinkResolution
        from adapters.link_intake.fetch import SecureFetcher
        from adapters.link_intake.locators import EphemeralLocators
        from adapters.link_intake.retention import HostBinding
        from adapters.link_intake.media_backend import MediaProvider,MediaStageFetcher
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);root.chmod(0o700);now=datetime.now(timezone.utc);end=(now+timedelta(minutes=5)).isoformat()
            fetch=MediaStageFetcher(SecureFetcher(root,deadline=time.monotonic()+30))
            locators=EphemeralLocators(HostBinding('owner','task','scope'))
            candidates=tuple(Candidate(cid,'web' if cid=='source' else 'image','application/json' if cid=='source' else 'image/png',cid+'.json' if cid=='source' else cid+'.png',locators.issue('https://example.org/'+cid,end),end)
                for cid in ('source','first','second','preview'))
            resolution=LinkResolution('instagram','Leaf_1','https://www.instagram.com/p/Leaf_1/','image',None,None,None,'public',now.isoformat(),end,candidates)
            class Leaf:
                def can_handle(self,url):return True
                def resolve(self,*args):return resolution
                def validate_original(self,r,c,s):
                    if c.candidate_id!='source':raise ValueError('text guard cannot validate image')
                def describe_candidates(self,r):return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id=='source' else 'cover' if c.candidate_id=='preview' else 'content',priority=100) for c in candidates}
                def describe_original(self,r,c,s):return dict(requested_scope='public_snapshot',required=['text','media'],source_snapshot_sha256=s.sha256,
                    text=dict(status='complete',expected=1,observed=1),media=dict(status='partial',expected=2,observed=None),
                    attachments=dict(status='unknown',expected=None,observed=None),missing_reasons=['media_adoption_pending'])
            provider=MediaProvider('instagram',Leaf(),FailedBackend(root),fetch,locators,[])
            self.assertEqual(provider.resolve(resolution.canonical_url,{}),resolution)
            original=root/'source.json';original.write_bytes(b'{"source":"verified"}')
            source=fetch.register(candidates[0],original)
            provider.validate_original(resolution,candidates[0],source);provider.describe_original(resolution,candidates[0],source)
            for c in candidates[1:]:
                stage=fetch.register(c,BASE/'instagram/original.png');provider.validate_original(resolution,c,stage)
            partial=provider.describe_fallback(resolution,{'source','first','preview'})
            self.assertEqual(partial['media'],dict(status='partial',expected=2,observed=1))
            complete=provider.describe_fallback(resolution,{'source','first','second','preview'})
            self.assertEqual(complete['media'],dict(status='complete',expected=2,observed=2))
            self.assertEqual(complete['source_snapshot_sha256'],source.sha256)
            unknown=provider.describe_fallback(resolution,{'first','second'})
            self.assertIsNone(unknown['media']['expected']);self.assertEqual(unknown['media']['status'],'unknown')
            with patch('adapters.link_intake.media_validate.validate_media') as decoder:
                with self.assertRaises(ValueError):provider.validate_original(replace(resolution,source='reddit'),candidates[1],stage)
            decoder.assert_not_called()
            (root/stage.name).write_bytes(b'tampered')
            with patch('adapters.link_intake.media_validate.validate_media') as decoder:
                with self.assertRaises(ValueError):provider.validate_original(resolution,candidates[-1],stage)
            decoder.assert_not_called()
    def test_nonempty_binary_configuration_without_registry_fails_explicitly(self):
        from adapters.link_intake.service import LinkIntakeService
        from adapters.link_intake.retention import HostBinding
        with self.assertRaisesRegex(ValueError,'binary_validation_sources_invalid'):
            LinkIntakeService(None,None,None,None,HostBinding('owner','task','source'),None,binary_validation_sources={'instagram'})
