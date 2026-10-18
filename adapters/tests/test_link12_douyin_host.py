"""Native wire facade, explicit synthetic transport, no external call."""
import hashlib,json
from pathlib import Path
from types import SimpleNamespace
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_provider_chatgpt import Response,Transport
from adapters.link_intake.douyin_backend import DouyinBackend
from adapters.link_intake.tests.test_douyin_backend import FIXTURES
PNG=(Path(__file__).parents[1]/'link_intake/tests/fixtures/instagram/original.png').read_bytes()
SID='6961737553342991651'

def factory(mode):
    payload=json.loads((FIXTURES/'public.json').read_text());d=payload['aweme_detail']
    d.update(images=[{'url_list':['https://media.example.org/a.png']}],music=None,desc='LEAD\n\n尾部TAIL')
    d['author']={'nickname':'Creator'}
    raw=json.dumps(payload,ensure_ascii=False).encode()
    class Native:
        def __init__(self,guest):self.guest=guest;self.calls=0
        def open_with_deadline(self,url,addresses,*,deadline):
            self.calls+=1
            if self.calls==1:
                body=(FIXTURES/'public-shell-20261013.html').read_bytes().replace(b'7624879255386331109',SID.encode())
                headers=[] if mode=='missing_guest' else [('Set-Cookie','UIFID_TEMP=synthetic; Domain=.douyin.com; Path=/; Secure')]
                r=Response(body);r.response=SimpleNamespace(getheaders=lambda:headers)
            else:r=Response(raw,headers={'content-type':'application/json'})
            self.guest.observe(url,r);return r
        def open(self,url,addresses):return self.open_with_deadline(url,addresses,deadline=None)
    def create(fetcher,*,retain_capture):return DouyinBackend(fetcher,transport_factory=Native,retain_capture=retain_capture)
    return create,raw

class AssetTransport(Transport):
    def open(self,url,addresses):self.calls.append((url,addresses));return Response(PNG,headers={'content-type':'image/png'})

class NativeDouyinHostTests(_IntakeHarness):
    def test_same_api_wire_adopted_once_and_offline_media_text_is_complete(self):
        create,raw=factory('detail')
        out,payloads,_,_=self.exercise(b'unused',url='https://www.douyin.com/note/'+SID,
            transport=AssetTransport(),douyin_backend_factory=create)
        self.assertEqual(out['status'],'ok', {
            'completeness': out.get('completeness'),
            'phases': [(p.get('phase'), p.get('status'), p.get('reason'))
                       for p in out.get('phases', [])],
        })
        wire=self.payload_by_filename['douyin-'+SID+'-source.json'];self.assertEqual(wire,raw)
        self.assertEqual(out['completeness']['source_snapshot_sha256'],hashlib.sha256(raw).hexdigest())
        self.assertEqual(out['completeness']['media'],dict(status='complete',expected=1,observed=1))
        self.assertIn('尾部TAIL',payloads['text/markdown'].decode())
        self.assertNotIn('synthetic',json.dumps(out));self.assertNotIn('a_bogus',json.dumps(out))
        self.assertTrue(any(f['mime']=='application/zip' for f in out['files']))
    def test_missing_guest_shell_returns_no_content_or_media_success(self):
        create,_=factory('missing_guest')
        out,payloads,transport,_=self.exercise(b'unused',url='https://www.douyin.com/video/'+SID,
            transport=AssetTransport(),douyin_backend_factory=create)
        self.assertNotEqual(out['status'],'ok');self.assertEqual(out['files'],[])
        self.assertFalse(transport.calls);self.assertFalse(payloads)
        self.assertTrue(any(p.get('reason')=='guest_context_missing' for p in out['phases']))

    def test_caption_markup_is_text_and_unknown_music_stays_nullable(self):
        from adapters.share_intake import douyin_host
        payload=json.loads((FIXTURES/'public.json').read_text())
        payload['aweme_detail']['desc']='<script>alert(1)</script> ![x](https://evil.invalid/a)\nTAIL'
        raw=json.dumps(payload).encode();parsed=douyin_host.parse_original(raw,SID)
        md=douyin_host.to_markdown(parsed)
        self.assertNotIn('<script>',md);self.assertNotIn('![x](',md)
        self.assertTrue(md.rstrip().endswith('(video-original)'))
        self.assertIsNone(douyin_host.original_completeness(raw,SID)['media']['expected'])
        rendered=douyin_host.render_offline(parsed,{})
        self.assertNotIn('<script>',rendered['html']);self.assertNotIn('src="https:',rendered['html'])
