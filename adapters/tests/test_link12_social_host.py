"""Source text and video composition uses explicit decoder/backend doubles."""
import hashlib,json,io,zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from adapters.tests.test_link12_chatgpt import _IntakeHarness
from adapters.link_intake.tests.test_provider_chatgpt import Transport,Response
from adapters.link_intake.tests.test_x_content import tweet,encoded,ID
from adapters.link_intake.media_backend import MediaBackend,MediaError,clean_metadata
from adapters.share_intake import mcp_server
from adapters.share_intake.service import ShareIntake
from adapters.tests.test_link12_chatgpt import LocalSink


class _SocialIntakeHarness(_IntakeHarness):
    """Reuse the real Core/daemon/download helper for both fixed MCP profiles."""
    def exercise_channel(self, body, *, channel='link', model_arguments=None, **kwargs):
        if channel not in ('link', 'secretary'):
            raise ValueError('test_channel_invalid')
        self.local_sends = []
        sends = self.local_sends
        class RecordingSink(LocalSink):
            def send_card(self, chat, card, key):
                sends.append((chat, key))
                return super().send_card(chat, card, key)
        initialize = ShareIntake.__init__
        handle = mcp_server.handle_message
        def configured(share, *args, **options):
            options['channels'] = {name: (RecordingSink(), 'local-' + name)
                                   for name in ('secretary', 'link')}
            # The parent harness already assembled one real authority, journal
            # and HTTP context. Configure its fixed destinations for these two
            # local recording sinks without substituting any of those ports.
            authority = options['authority']
            authority.channels = {name: target for name, (_, target) in options['channels'].items()}
            initialize(share, *args, **options)
            self.assertIs(share.authority, share.link_host.release_authority)
            self.assertIs(share.store, authority.store)
        def routed(message, client, **options):
            if model_arguments:
                message['params']['arguments'].update(model_arguments)
            return handle(message, client, channel=channel)
        with patch.object(ShareIntake, '__init__', configured), patch.object(mcp_server, 'handle_message', routed):
            return super().exercise(body, **kwargs)

VIDEO=Path(__file__).parents[1]/'link_intake/tests/fixtures/instagram/original.mp4'
RAW=encoded(tweet(text='SOURCE_LEAD\n\nSOURCE_TAIL',mediaDetails=[{'type':'video','video_info':{'variants':[{'content_type':'video/mp4','url':'https://video.twimg.com/a.mp4','bitrate':10}]}}]))
class Backend(MediaBackend):
    calls=0
    def run(self,url,source,task,**kwargs):
        type(self).calls+=1
        data=VIDEO.read_bytes();(task/'media.mp4').write_bytes(data)
        (task/'metadata.json').write_text(json.dumps(clean_metadata({'extractor_key':'Twitter','id':'643211948184596480','display_id':ID,'webpage_url':url},url)))
        artifact=decoder(task/'media.mp4');artifact.update(axis='media',role='original',filename='media.mp4')
        return dict(phases=[],status='ok',captured_manifest=dict(artifacts=[artifact],expected={'media':1}))
class SourceTransport(Transport):
    def __init__(self,fail_video=False):super().__init__();self.fail_video=fail_video
    def open(self,url,addresses):
        self.calls.append((url,addresses))
        if urlsplit(url).hostname=='cdn.syndication.twimg.com':return Response(RAW,headers={'content-type':'application/json'})
        return Response(VIDEO.read_bytes(),status=403 if self.fail_video else 200,headers={'content-type':'video/mp4'})
def decoder(path,**kwargs):
    raw=Path(path).read_bytes()
    return dict(kind='video',mime='video/mp4',bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),decode_status='ok',audio_observed=True,audio_expected=None,streams=[])
class SocialHostTests(_IntakeHarness):
    def test_mixed_source_json_text_and_adopted_video_survive_media_backend_precedence(self):
        Backend.calls=0
        with patch('adapters.link_intake.media_validate.validate_media',side_effect=decoder):
            out,payloads,_,_=self.exercise(b'unused',url='https://x.com/fixture/status/'+ID,transport=SourceTransport(),media_backend_factory=Backend,social_context={'x_content_source':'syndication'})
        self.assertEqual(Backend.calls,1)
        self.assertIn('SOURCE_TAIL',payloads['text/markdown'].decode())
        self.assertTrue(any(f['mime']=='video/mp4' for f in out['files']))
        self.assertEqual(out['completeness']['text']['status'],'complete')
        self.assertIn('text',out['completeness']['required'])
        source=next(v for k,v in self.payload_by_filename.items() if k.endswith('original_syndication.json'));self.assertEqual(source,RAW)
        bundle=next(v for k,v in self.payload_by_filename.items() if k.endswith('.zip'))
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertIn('SOURCE_TAIL',archive.read('index.html').decode())
            self.assertTrue(any(n.endswith('.mp4') for n in archive.namelist()))
    def test_source_text_is_retained_when_video_cannot_be_acquired(self):
        with patch('adapters.link_intake.media_validate.validate_media',side_effect=decoder),patch.object(Backend,'run',side_effect=MediaError('unavailable')):
            out,payloads,_,_=self.exercise(b'unused',url='https://x.com/fixture/status/'+ID,transport=SourceTransport(True),media_backend_factory=Backend,social_context={'x_content_source':'syndication'})
        self.assertEqual(out['status'],'partial')
        self.assertIn('SOURCE_TAIL',payloads['text/markdown'].decode())
        self.assertFalse(any(f['mime']=='video/mp4' for f in out['files']))
        self.assertNotEqual(out['completeness']['media']['status'],'complete')
    def test_media_only_backend_success_cannot_report_the_post_text_complete(self):
        class Missing(SourceTransport):
            def open(self,url,addresses):self.calls.append((url,addresses));return Response(b'denied',status=403)
        class MediaOnly(Backend):
            def run(self,url,source,task,**kwargs):
                result=super().run(url,source,task,**kwargs)
                (task/'metadata.json').write_text(json.dumps(clean_metadata({'extractor_key':'Twitter','id':'643211948184596480','display_id':ID,'webpage_url':url},url)))
                result['representation']='video';return result
        out,payloads,transport,_=self.exercise(b'unused',url='https://x.com/fixture/status/'+ID,
            transport=Missing(),media_backend_factory=MediaOnly,social_context={'x_content_source':'syndication'})
        self.assertTrue(any(f['mime']=='video/mp4' for f in out['files']))
        self.assertEqual(out['status'],'partial')
        self.assertIn('text',out['completeness']['required'])
        self.assertEqual(out['completeness']['text']['status'],'unknown')
        self.assertNotIn('text/markdown',payloads)
        self.assertEqual(len(transport.calls),1,'failed source lookup must not be repeated after media fallback')
