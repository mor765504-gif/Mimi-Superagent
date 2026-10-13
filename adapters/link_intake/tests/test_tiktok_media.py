"""Single-post gallery-dl integration with explicitly synthetic network bytes."""
import importlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from PIL import Image
from adapters.link_intake.fetch import SecureFetcher


class TikTokMediaTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.link_intake.tiktok_media'),
                             'bounded TikTok media adapter missing')
        return importlib.import_module('adapters.link_intake.tiktok_media')

    def test_only_single_public_post_shapes(self):
        media=self.module()
        for url in ['https://www.tiktok.com/@test/video/123','https://www.tiktok.com/@test/photo/123',
                    'https://vm.tiktok.com/Ab12/','https://vt.tiktok.com/Ab12/',
                    'https://www.tiktok.com/t/Ab12/']:
            self.assertTrue(media.can_handle(url))
        for url in ['https://www.tiktok.com/@test','https://www.tiktok.com/@test/live',
                    'https://www.tiktok.com.evil.com/@test/video/123','https://127.0.0.1/photo/123']:
            self.assertFalse(media.can_handle(url))

    def test_gallery_original_image_order_actual_bytes_and_default_network_denied(self):
        media=self.module()
        image=io.BytesIO();Image.new('RGB',(18,12),'red').save(image,format='PNG')
        post={'id':'123','author':{'uniqueId':'test','nickname':'Test'},'createTime':1700000000,
              'desc':'full source description','imagePost':{'images':[
                  {'imageURL':{'urlList':['https://cdn.test/one']},'imageWidth':18,'imageHeight':12},
                  {'imageURL':{'urlList':['https://cdn.test/two']},'imageWidth':18,'imageHeight':12}]}}
        html=('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'+
              json.dumps({'__DEFAULT_SCOPE__':{'webapp.video-detail':{'statusCode':0,'itemInfo':{'itemStruct':post}}}})+'</script>').encode()
        responses={'https://www.tiktok.com/@test/video/123':html,
                   'https://cdn.test/one':image.getvalue(),'https://cdn.test/two':image.getvalue()}
        calls=[]
        class Response:
            status_code=200;reason='OK';headers={}
            def __init__(self,url):self.url=url;self.body=responses[url]
            def iter_content(self):yield self.body
            def close(self):pass
        class Session:
            def __init__(self,**kwargs):calls.append(kwargs)
            def request(self,method,url,**kwargs):return Response(url)
            def close(self):pass
        with tempfile.TemporaryDirectory() as raw:
            task=Path(raw);task.chmod(0o700)
            policy=SecureFetcher(task,resolver=lambda h,p:('93.184.216.34',),deadline=time.monotonic()+10)
            with patch('curl_cffi.requests.Session',Session),patch('requests.sessions.Session.request',side_effect=AssertionError('default library network bypass')):
                result=media.acquire('https://www.tiktok.com/@test/photo/123',task,policy,
                                     ffmpeg='/missing',ffprobe='/missing')
            self.assertEqual(result['status'],'partial')
            self.assertIsNone(result['captured_manifest']['expected']['media'])
            self.assertEqual(result['captured_manifest']['media_counts']['images']['expected'],2)
            self.assertIsNone(result['captured_manifest']['media_counts']['music']['expected'])
            self.assertEqual([a['filename'] for a in result['captured_manifest']['artifacts'] if a['axis']=='media'],
                             ['image-001.png','image-002.png'])
            self.assertTrue(all(c['trust_env'] is False for c in calls))
            self.assertEqual(result['captured_manifest']['source_snapshot_sha256'].__len__(),64)
            self.assertNotIn('cdn.test',json.dumps(result))
            # Missing/corrupt second original must preserve the source's count.
            responses['https://cdn.test/two']=b'<html>access unavailable</html>'
            for file in task.iterdir():file.unlink()
            with patch('curl_cffi.requests.Session',Session):
                partial=media.acquire('https://www.tiktok.com/@test/photo/123',task,policy,
                                      ffmpeg='/missing',ffprobe='/missing')
            self.assertEqual(partial['status'],'partial')
            self.assertIsNone(partial['completeness']['media']['expected'])
            self.assertEqual(partial['completeness']['media']['observed'],1)
            self.assertEqual(partial['completeness']['media']['status'],'unknown')

    def test_page_challenge_is_reported_without_solving(self):
        media=self.module()
        class Response:
            status_code=200;reason='OK';headers={};url='https://www.tiktok.com/@test/video/123'
            def iter_content(self):yield b'<html>Please wait... id="cs" challenge</html>'
            def close(self):pass
        class Session:
            def __init__(self,**kwargs):pass
            def request(self,*args,**kwargs):return Response()
            def close(self):pass
        with tempfile.TemporaryDirectory() as raw:
            task=Path(raw);task.chmod(0o700)
            policy=SecureFetcher(task,resolver=lambda h,p:('93.184.216.34',),deadline=time.monotonic()+10)
            with patch('curl_cffi.requests.Session',Session):
                with self.assertRaisesRegex(media.MediaError,'challenge_required'):
                    media.acquire(Response.url,task,policy,ffmpeg='/missing',ffprobe='/missing')

if __name__=='__main__':unittest.main()
