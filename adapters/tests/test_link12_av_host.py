"""Local AV content composition; source captures and images are explicit fixtures."""
import io,json,zipfile
from pathlib import Path
from urllib.parse import urlsplit
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
from adapters.link_intake.tests.test_bilibili_opus import payload
from adapters.link_intake.tests.test_instagram_content import modern,native
BASE=Path(__file__).parents[1]/'link_intake/tests/fixtures/instagram'
class Wire(Transport):
    def __init__(self,source):super().__init__();self.source=source
    def open(self,url,addresses):
        self.calls.append((url,addresses));host=urlsplit(url).hostname
        if host=='www.bilibili.com':return Response(json.dumps(payload(),ensure_ascii=False).encode(),headers={'content-type':'application/json'})
        if host=='www.instagram.com':
            media=native();media['media_type']=1;media.pop('carousel_media',None);media['image_versions2']={'candidates':[{'url':'https://scontent.cdninstagram.com/original.png','width':1,'height':1}]}
            return Response(modern(media))
        return Response((BASE/('poster.jpg' if urlsplit(url).path.endswith('.jpg') else 'original.png')).read_bytes(),headers={'content-type':'image/jpeg' if urlsplit(url).path.endswith('.jpg') else 'image/png'})
class AVHostTests(_IntakeHarness):
    def test_opus_avoids_video_backend_and_exports_ordered_offline_images(self):
        out,payloads,_,_=self.exercise(b'unused',url='https://www.bilibili.com/opus/123',transport=Wire('opus'))
        self.assertIn('完整 中文',payloads['text/markdown'].decode())
        self.assertTrue(any(f['mime']=='application/zip' for f in out['files']))
        self.assertEqual(out['completeness']['media']['observed'],2)
        self.assertEqual(out['completeness']['text']['status'],'complete')
    def test_instagram_keeps_native_caption_and_source_snapshot(self):
        out,payloads,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/Leaf_1/',transport=Wire('ig'))
        self.assertIn('text/markdown',payloads)
        self.assertEqual(out['completeness']['required'],['text','media'])
        self.assertEqual(out['completeness']['text']['status'],'complete')
        self.assertEqual(out['completeness']['media']['observed'],1)
