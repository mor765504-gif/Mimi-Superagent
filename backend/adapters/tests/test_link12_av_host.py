"""Local AV content composition; source captures and images are explicit fixtures."""
import hashlib,io,json,zipfile
from unittest.mock import patch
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
        from adapters.tests.test_link12_media_integration import FixtureBackend
        class NeverVideo(FixtureBackend):
            def run(self,*args,**kwargs):raise AssertionError('Opus must use the exact content provider')
        out,payloads,_,_=self.exercise(b'unused',url='https://www.bilibili.com/opus/123',transport=Wire('opus'),media_backend_factory=NeverVideo)
        self.assertIn('完整 中文',payloads['text/markdown'].decode())
        self.assertTrue(any(f['mime']=='application/zip' for f in out['files']))
        self.assertEqual(out['completeness']['media']['observed'],2)
        self.assertEqual(out['completeness']['text']['status'],'complete')
        archive=zipfile.ZipFile(io.BytesIO(payloads['application/zip']))
        self.assertEqual(len(archive.namelist()),3)
        index=archive.read('index.html').decode()
        for name in archive.namelist()[1:]:self.assertIn(name,index)
    def test_instagram_keeps_native_caption_and_source_snapshot(self):
        out,payloads,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/Leaf_1/',transport=Wire('ig'))
        self.assertIn('text/markdown',payloads)
        self.assertEqual(out['completeness']['required'],['text','media'])
        self.assertEqual(out['completeness']['text']['status'],'complete')
        self.assertEqual(out['completeness']['media']['observed'],1)

    def test_instagram_wrong_declared_dimensions_retain_caption_but_refuse_image(self):
        class WrongDimensions(Wire):
            def open(self,url,addresses):
                response=super().open(url,addresses)
                if urlsplit(url).hostname=='www.instagram.com':
                    media=native();media['media_type']=1;media.pop('carousel_media',None)
                    media['image_versions2']={'candidates':[{'url':'https://scontent.cdninstagram.com/original.png','width':1000,'height':800}]}
                    return Response(modern(media))
                return response
        out,payloads,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/Leaf_1/',transport=WrongDimensions('ig'))
        self.assertEqual(out['status'],'partial');self.assertIn('text/markdown',payloads)
        self.assertNotIn('image/png',payloads);self.assertEqual(out['completeness']['media']['observed'],0)

    def test_instagram_video_expectations_are_checked_for_wrapped_and_plain_hosts(self):
        from adapters.tests.test_link12_media_integration import FixtureBackend
        class Video(Wire):
            def open(self,url,addresses):
                if urlsplit(url).hostname=='www.instagram.com':
                    media=native();media['carousel_media']=[media['carousel_media'][1]]
                    media['carousel_media'][0].update(has_audio=True,video_duration=18)
                    return Response(modern(media))
                return super().open(url,addresses)
        for backend in (None,FixtureBackend):
            seen=[]
            from adapters.link_intake.media_validate import validate_media as actual_validate
            def refuse(path,**kwargs):
                if kwargs['kind']=='video':seen.append(kwargs);raise ValueError('audio_missing')
                return actual_validate(path,**kwargs)
            with patch('adapters.share_intake.content_export.validate_media',side_effect=refuse),patch('adapters.link_intake.media_validate.validate_media',side_effect=refuse):
                out,payloads,_,_=self.exercise(b'unused',url='https://www.instagram.com/p/Leaf_1/',transport=Video('ig'),media_backend_factory=backend)
            self.assertTrue(seen);self.assertTrue(seen[0].get('audio_expected'))
            self.assertEqual(seen[0].get('expected_duration'),18)
            self.assertNotIn('video/mp4',payloads);self.assertEqual(out['status'],'partial')

    def test_native_subtitle_adoption_exports_bound_srt_vtt_and_private_metadata(self):
        # Acquisition is a synthetic backend; Core, staging and signed HTTP are real.
        from adapters.tests.test_link12_media_integration import FixtureBackend
        raw=json.dumps({'events':[{'tStartMs':1250,'dDurationMs':1500,'segs':[{'utf8':'字幕 <tag>\n\nEND🙂'}]}]},ensure_ascii=False).encode()
        class Subtitles(FixtureBackend):
            subtitle_source_id='jNQXAC9IVRw'
            def run(self,url,source,task,*,deadline=None):
                result=super().run(url,source,task,deadline=deadline)
                (task/'subtitle-zh-Hans.json').write_bytes(raw)
                result['captured_manifest']['artifacts'].append(dict(axis='text',role='original',kind='text',mime='application/json',
                    filename='subtitle-zh-Hans.json',bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),decode_status='ok',
                    content_kind='native_subtitle',source='youtube',source_id=self.subtitle_source_id,language='zh-Hans',origin='native',cue_count=1))
                result['captured_manifest']['expected']['text']=None
                result['captured_manifest']['missing_reasons']={'text':['subtitle_catalog_unconfirmed']}
                result['auxiliary']=dict(source='youtube',source_id='jNQXAC9IVRw',scope={'video_id':'jNQXAC9IVRw','expand_playlist':False},
                    selected_audio={'format_id':'140','language':'en','role':None,'channels':2},expected_subtitles=None,
                    subtitle_query_status='unknown',missing_reasons=['subtitle_catalog_unconfirmed'])
                metadata=json.loads((task/'metadata.json').read_bytes());metadata['id']='jNQXAC9IVRw'
                wire=json.dumps(metadata).encode();(task/'metadata.json').write_bytes(wire)
                artifact=result['captured_manifest']['artifacts'][2];artifact.update(bytes=len(wire),sha256=hashlib.sha256(wire).hexdigest())
                return result
        out,payloads,_,_=self.exercise(b'unused',url='https://www.youtube.com/watch?v=jNQXAC9IVRw',media_backend_factory=Subtitles)
        self.assertEqual(self.payload_by_filename['subtitle-zh-Hans.json'],raw)
        self.assertIn('application/x-subrip',payloads);self.assertIn('text/vtt',payloads)
        self.assertIn(b'00:00:01,250 --> 00:00:02,750',payloads['application/x-subrip'])
        self.assertIn('字幕 &lt;tag&gt;\n\u2060\nEND🙂',payloads['text/vtt'].decode())
        originals=[f for f in out['files'] if f['filename']=='subtitle-zh-Hans.json']
        self.assertNotIn('derived',originals[0]);self.assertIn('material_ref',originals[0])
        derived=[f for f in out['files'] if f.get('representation')=='derived_subtitle']
        self.assertEqual(len(derived),2)
        self.assertTrue(all(f['derived_from']['sha256']==hashlib.sha256(raw).hexdigest() for f in derived))
        manifest=json.loads(self.payload_by_filename['manifest.json'])
        self.assertEqual(manifest['auxiliary']['selected_audio']['format_id'],'140')
        self.assertEqual(out['completeness']['text'],dict(status='unknown',expected=None,observed=1))
        self.assertIn('text',out['completeness']['required']);self.assertEqual(out['status'],'partial')
        class WrongSubtitle(Subtitles):subtitle_source_id='other_video'
        refused,_,_,_=self.exercise(b'unused',url='https://www.youtube.com/watch?v=jNQXAC9IVRw',media_backend_factory=WrongSubtitle)
        self.assertFalse(any(f['filename'].startswith('subtitle-') for f in refused['files']))
        self.assertEqual(refused['completeness']['text']['observed'],0)
        self.assertEqual(refused['completeness']['media']['observed'],2)
