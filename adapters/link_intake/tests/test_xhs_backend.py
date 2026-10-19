"""Public-note semantics over synthetic SSR state, no cookies or network."""
import json
import unittest
from datetime import datetime,timezone
from pathlib import Path
import tempfile
from adapters.link_intake.providers import xiaohongshu as xhs
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding

ID='0123456789abcdef01234567'
def page(note):
    state={'note':{'noteDetailMap':{ID:{'note':{'noteId':ID,**note}}}}}
    return ('<html><head></head><body><script>window.__INITIAL_STATE__='+json.dumps(state)+';</script></body></html>').encode()

def image(token):
    return {'urlDefault':'https://sns-webpic-qc.xhscdn.com/a/b/'+token+'!nd_dft_wlteh_webp_3'}

class XHSBackendTests(unittest.TestCase):
    def api(self,name):
        fn=getattr(xhs,name,None);self.assertTrue(callable(fn),'Missing content API: '+name);return fn

    def test_full_description_author_time_and_ordered_original_images(self):
        raw=page({'title':'Title','desc':'first\n\nEND_SENTINEL','type':'normal',
                  'user':{'nickname':'Author'},'time':1760000000000,'imageList':[image('first'),image('second')]})
        parsed=self.api('parse_original')(raw,ID)
        self.assertEqual(parsed['description'],'first\n\nEND_SENTINEL')
        self.assertEqual(parsed['author'],'Author')
        self.assertEqual([a['url'] for a in parsed['assets']],['https://sns-img-bd.xhscdn.com/first','https://sns-img-bd.xhscdn.com/second'])
        md=self.api('to_markdown')(parsed)
        self.assertIn('END_SENTINEL',md)
        self.assertLess(md.index('image-001'),md.index('image-002'))

    def test_missing_image_is_explicit_and_full_expected_survives_budget(self):
        raw=page({'desc':'END_SENTINEL','type':'normal','imageList':[image(str(i)) for i in range(70)]})
        parsed=self.api('parse_original')(raw,ID)
        self.assertEqual(len(parsed['assets']),70)
        c=self.api('original_completeness')(raw,ID)
        self.assertEqual(c['media'],{'status':'partial','expected':70,'observed':None})
        offline=self.api('render_offline')(parsed,{'image-001':'assets/first.webp'})
        self.assertEqual(len(offline['missing_asset_ids']),69)
        self.assertNotIn('src="https:',offline['html'])

    def test_livephoto_requires_its_video_and_caption_only_cannot_complete_video(self):
        live=image('photo');live['stream']={'h264':[{'masterUrl':'https://sns-video-bd.xhscdn.com/live.mp4','backupUrls':[]}]}
        raw=page({'desc':'caption','type':'normal','imageList':[live]})
        parsed=self.api('parse_original')(raw,ID)
        self.assertEqual([a['kind'] for a in parsed['assets']],['image','video'])
        c=self.api('original_completeness')(raw,ID)
        self.assertEqual(c['media']['expected'],2)
        c=self.api('original_completeness')(page({'desc':'caption','type':'video','imageList':[image('cover')]}),ID)
        self.assertEqual(c['media']['status'],'partial')
        self.assertIn('video_original_missing',c['missing_reasons'])

    def test_invalid_asset_cannot_erase_readable_caption_or_become_remote_offline(self):
        raw=page({'desc':'END_SENTINEL','type':'normal','imageList':[{'urlDefault':'https://127.0.0.1/a.png'}]})
        parsed=self.api('parse_original')(raw,ID)
        self.assertIn('END_SENTINEL',self.api('to_markdown')(parsed))
        self.assertEqual(self.api('original_completeness')(raw,ID)['media']['status'],'partial')
        with self.assertRaises(ValueError):self.api('render_offline')(parsed,{'image-001':'https://cdn.invalid/a.jpg'})

    def test_title_only_shell_and_other_note_identity_refused(self):
        with self.assertRaises(ValueError):self.api('parse_original')(page({'title':'Shell'}),ID)
        with self.assertRaises(ValueError):self.api('parse_original')(page({'desc':'body'}),'f'*24)

    def test_public_share_query_is_source_bound_ephemeral_and_cn_route_recognized(self):
        url='https://www.xiaohongshu.com/explore/'+ID
        share=url+'?xsec_token=synthetic-public&xsec_source=pc_share'
        canonical,identifier,fetch_url=xhs._input(share)
        self.assertEqual((canonical,identifier,fetch_url),(url,ID,share))
        self.assertEqual(xhs._input('https://xhslink.cn/o/synthetic')[0],'https://xhslink.cn/o/synthetic')
        for invalid in (share+'&cookie=x',share+'&token=x',share+'&xsec_token=duplicate',share.replace('xiaohongshu.com','evil.example'),share+'&xsec_source=a%0ab'):
            with self.subTest(url='redacted'),self.assertRaises(ValueError):xhs._input(invalid)

    def test_unknown_media_schema_and_post_type_cannot_become_text_only_complete(self):
        unknown=[({'type':'normal','imageList':{'0':{'urlDefault':'https://example.org/a.jpg'}}},'image_list_schema_unrecognized'),
                 ({'type':'normal','imageList':None},'image_list_schema_null'),
                 ({'type':'normal'},'image_list_schema_missing'),
                 ({'imageList':[]},'post_type_unrecognized'),
                 ({'type':None,'imageList':[]},'post_type_unrecognized'),
                 ({'type':'future-format','imageList':[]},'post_type_unrecognized')]
        for note,reason in unknown:
            with self.subTest(reason=reason):
                raw=page({'desc':'caption',**note})
                c=self.api('original_completeness')(raw,ID)
                self.assertIn('media',c['required'])
                self.assertNotEqual(c['media']['status'],'complete')
                self.assertIsNone(c['media']['expected'])
                self.assertIn(reason,c['missing_reasons'])
        known=page({'desc':'caption','type':'normal','imageList':[]})
        c=self.api('original_completeness')(known,ID)
        self.assertEqual(c['required'],['text'])
        self.assertEqual(c['missing_reasons'],[])

    def test_original_webp_is_sniffed_once_and_captured_without_transport_mutation(self):
        raw=page({'desc':'END_SENTINEL','type':'normal','imageList':[image('original')]})
        original=b'RIFF'+bytes([20,0,0,0])+b'WEBPVP8 '+b'x'*16
        url='https://www.xiaohongshu.com/explore/'+ID
        now=datetime(2026,10,13,tzinfo=timezone.utc)
        class Response:
            status=200
            def __init__(self,body,mime):self.body=body;self.headers={'content-type':mime}
            def read(self,n):out,self.body=self.body[:n],self.body[n:];return out
            def close(self):pass
        class Transport:
            def __init__(self):self.calls=[]
            def open(self,target,addresses):
                self.calls.append(target)
                return Response(raw,'text/html') if target==url else Response(original,'image/webp')
        class CaptureFetcher(SecureFetcher):
            def bind_capture(self,candidate,url,stage):self.verify(stage);self.captures.append((candidate,url,stage))
        with tempfile.TemporaryDirectory() as root:
            transport=Transport();fetcher=CaptureFetcher(Path(root),transport=transport,resolver=lambda h,p:('93.184.216.34',),clock=lambda:now);fetcher.captures=[]
            provider=xhs.XiaohongshuProvider(fetcher,EphemeralLocators(HostBinding('synthetic-owner','synthetic-task','current-selector'),clock=lambda:now),clock=lambda:now)
            result=provider.resolve(url,{'capture_original':True})
            self.assertEqual([c.mime for c in result.candidates],['text/html','image/webp'])
            self.assertIs(fetcher.transport,transport)
            self.assertEqual(transport.calls,[url,'https://sns-img-bd.xhscdn.com/original'])
            self.assertEqual(len(fetcher.captures),2)
            self.assertEqual(provider.describe_candidates(result)['image-001']['asset_id'],'image-001')
            for _,_,stage in fetcher.captures:fetcher.discard(stage)

if __name__=='__main__':unittest.main()
