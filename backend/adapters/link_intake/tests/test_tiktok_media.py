"""Single-post first-party TikTok media integration with explicitly synthetic network bytes."""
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


class TikTokReviewTests(unittest.TestCase):
    """First-party TikTok rehydration parser + PNG path; audio probe/decode are explicit protocol fakes.

    These tests do not claim real MP3 decoding or a live TikTok music download.
    """
    def post(self):
        return {'id':'123','author':{'uniqueId':'test','nickname':'Test'},'createTime':1700000000,
                'desc':'review fixture','imagePost':{'images':[
                    {'imageURL':{'urlList':['https://cdn.test/one.png']},'imageWidth':18,'imageHeight':12}]}}

    def acquire_post(self,post,*,observed_duration=1):
        from adapters.link_intake import tiktok_media as media
        from adapters.link_intake import media_validate
        image=io.BytesIO();Image.new('RGB',(18,12),'red').save(image,format='PNG')
        html=('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'+
              json.dumps({'__DEFAULT_SCOPE__':{'webapp.video-detail':{'statusCode':0,'itemInfo':{'itemStruct':post}}}})+'</script>').encode()
        bodies={'https://www.tiktok.com/@test/video/123':html,
                'https://cdn.test/one.png':image.getvalue(),
                'https://cdn.test/music.mp3':b'ID3 synthetic audio protocol fixture'}
        class Response:
            status_code=200;reason='OK';headers={}
            def __init__(self,url):self.url=url
            def iter_content(self):yield bodies[self.url]
            def close(self):pass
        class Session:
            def __init__(self,**kwargs):pass
            def request(self,method,url,**kwargs):return Response(url)
            def close(self):pass
        probes=[];validator_calls=[]
        real_validate=media.validate_media
        def validate(path,**kwargs):
            validator_calls.append(dict(kwargs))
            return real_validate(path,**kwargs)
        def audio_protocol(command,deadline):
            probes.append(command)
            if '-show_entries' in command:
                return json.dumps({'streams':[{'codec_type':'audio','codec_name':'mp3'}],
                    'format':{'duration':str(observed_duration),'format_name':'mp3'}}).encode()
            return b''  # mocked decoder completion, not actual audio evidence
        with tempfile.TemporaryDirectory() as raw:
            task=Path(raw);task.chmod(0o700)
            policy=SecureFetcher(task,resolver=lambda h,p:('93.184.216.34',),deadline=time.monotonic()+30)
            with patch('curl_cffi.requests.Session',Session),patch.object(media,'validate_media',side_effect=validate), \
                 patch.object(media_validate,'_run',side_effect=audio_protocol), \
                 patch('requests.sessions.Session.request',side_effect=AssertionError('network bypass')):
                result=media.acquire('https://www.tiktok.com/@test/photo/123',task,policy,
                                     ffmpeg='/protocol-fixture-ffmpeg',ffprobe='/protocol-fixture-ffprobe')
        return result,validator_calls,probes

    def test_source_sixty_second_music_rejects_one_second_protocol_audio(self):
        post=self.post();post['music']={'id':'music','playUrl':'https://cdn.test/music.mp3','duration':60}
        result,calls,probes=self.acquire_post(post,observed_duration=1)
        self.assertEqual(result['status'],'partial')
        self.assertIn('audio_0_duration_mismatch',result['captured_manifest']['missing_reasons']['media'])
        self.assertEqual(result['captured_manifest']['media_counts']['music'],{'expected':1,'observed':0})
        self.assertEqual(next(c for c in calls if c['kind']=='audio').get('expected_duration'),60)
        self.assertEqual(len(probes),1)  # duration rejection happens before decoder

    def test_source_music_matching_duration_keeps_music_artifact(self):
        post=self.post();post['music']={'id':'music','playUrl':'https://cdn.test/music.mp3','duration':60}
        result,calls,probes=self.acquire_post(post,observed_duration=60)
        audio=next(a for a in result['captured_manifest']['artifacts'] if a['kind']=='audio')
        self.assertEqual(audio['expected_duration'],60)
        self.assertEqual(audio['duration'],60)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(len(probes),2)

    def test_source_music_unknown_duration_stays_null(self):
        post=self.post();post['music']={'id':'music','playUrl':'https://cdn.test/music.mp3'}
        result,calls,probes=self.acquire_post(post,observed_duration=1)
        audio=next(a for a in result['captured_manifest']['artifacts'] if a['kind']=='audio')
        self.assertIsNone(audio['expected_duration'])
        self.assertIsNone(next(c for c in calls if c['kind']=='audio').get('expected_duration'))
        self.assertEqual(audio['duration'],1)
        self.assertEqual(result['status'],'ok')

    def test_explicit_null_music_is_a_complete_one_image_album(self):
        post=self.post();post['music']=None
        result,calls,probes=self.acquire_post(post)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['completeness']['media'],{'status':'complete','expected':1,'observed':1})
        self.assertEqual(result['captured_manifest']['media_counts']['music'],{'expected':0,'observed':0})
        self.assertEqual(result['captured_manifest']['missing_reasons']['media'],[])
        self.assertEqual(probes,[])

    def test_absent_music_field_preserves_unknown_expectation(self):
        result,calls,probes=self.acquire_post(self.post())
        self.assertEqual(result['status'],'partial')
        self.assertIsNone(result['captured_manifest']['expected_music'])
        self.assertIsNone(result['completeness']['media']['expected'])
        self.assertIn('source_music_unknown',result['captured_manifest']['missing_reasons']['media'])

    def test_other_music_field_error_is_not_swallowed_as_no_music(self):
        post=self.post();post['music']={'id':'music','duration':60}  # missing playUrl
        result,calls,probes=self.acquire_post(post)
        self.assertEqual(result['status'],'partial')
        self.assertIn('source_fields_incomplete',result['captured_manifest']['missing_reasons']['media'])
        self.assertIn('music_unavailable',result['captured_manifest']['missing_reasons']['media'])
        self.assertEqual(result['captured_manifest']['media_counts']['images']['observed'],1)
        self.assertEqual(result['captured_manifest']['media_counts']['music'],{'expected':1,'observed':0})

    def test_clean_room_rehydration_parser_handles_images_music_and_challenge(self):
        from adapters.link_intake import tiktok_media as media
        post_ok = {
            'id': '123',
            'author': {'uniqueId': 'test'},
            'createTime': 1700000000,
            'desc': 'desc',
            'imagePost': {'images': [{'imageURL': {'urlList': ['https://cdn.test/one.png']}}]},
            'music': {'id': 'm1', 'playUrl': 'https://cdn.test/m.mp3', 'duration': 42},
        }
        html_ok = (
            '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps({'__DEFAULT_SCOPE__': {'webapp.video-detail': {'statusCode': 0, 'itemInfo': {'itemStruct': post_ok}}}})
            + '</script>'
        )
        post, resources, err = media._extract_tiktok_rehydration(html_ok)
        self.assertIsNone(err)
        self.assertEqual(post['user'], 'test')
        self.assertEqual(len(resources), 2)
        self.assertEqual(resources[1][1]['duration'], 42)

        post_bad_music = dict(post_ok, music={'id': 'm1', 'duration': 42})
        html_bad = (
            '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps({'__DEFAULT_SCOPE__': {'webapp.video-detail': {'statusCode': 0, 'itemInfo': {'itemStruct': post_bad_music}}}})
            + '</script>'
        )
        _, _, err_bad = media._extract_tiktok_rehydration(html_bad)
        self.assertEqual(err_bad, 'source_fields_incomplete')

        with self.assertRaisesRegex(media.MediaError, 'challenge_required'):
            media._extract_tiktok_rehydration('<html><div id="cs">challenge</div></html>')


if __name__=='__main__':unittest.main()
