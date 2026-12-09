"""Injected media run contracts; local fixtures, no provider or external sends."""
from pathlib import Path
import tempfile
import time
import unittest

from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.media_backend import MediaBackend, MediaProvider, MediaStageFetcher
from adapters.tests.test_link12_media_integration import FixtureBackend

URL='https://www.instagram.com/p/123/'


class MediaPortTests(unittest.TestCase):
    def provider(self, backend_type):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root=Path(temporary.name).resolve();root.chmod(0o700)
        fetcher=MediaStageFetcher(SecureFetcher(root,deadline=time.monotonic()+60))
        self.addCleanup(fetcher.cleanup_local)
        class Leaf:
            calls=0
            def can_handle(self,url):return True
            def resolve(self,*args):
                self.calls+=1
                raise LookupError('fixture fallback refused')
        return MediaProvider('instagram',Leaf(),backend_type(root),fetcher,
            EphemeralLocators(HostBinding('owner','task','selector'),clock=fetcher.clock),[])

    def test_old_subclass_and_declared_duck_port_keep_original_signature(self):
        class DeclaredPort:
            def __init__(self,root):
                self.fixture=FixtureBackend(root)
                self.task=self.fixture.task
            def run(self,url,source,task,*,deadline=None):
                return self.fixture.run(url,source,task,deadline=deadline)
        for backend in (FixtureBackend,DeclaredPort):
            with self.subTest(backend=backend.__name__):
                provider=self.provider(backend)
                self.assertEqual(len(provider.resolve(URL,{}).candidates),2)
                self.assertEqual(provider.provider.calls,0)

    def test_cancel_keyword_and_kwargs_receive_same_request_event(self):
        class Explicit(FixtureBackend):
            def run(self,url,source,task,*,deadline=None,cancel_event=None):
                self.event=cancel_event
                return super().run(url,source,task,deadline=deadline)
        class Keywords(FixtureBackend):
            def run(self,url,source,task,**options):
                self.event=options['cancel_event']
                return super().run(url,source,task,deadline=options['deadline'])
        for backend in (Explicit,Keywords):
            with self.subTest(backend=backend.__name__):
                provider=self.provider(backend)
                self.assertEqual(len(provider.resolve(URL,{}).candidates),2)
                self.assertIs(provider.backend.event,provider.fetcher.cancel_event)
                self.assertEqual(provider.provider.calls,0)

    def test_internal_typeerror_after_effect_is_never_retried(self):
        class Effect(FixtureBackend):
            calls=0
            def run(self,url,source,task,*,deadline=None,cancel_event=None):
                self.calls+=1
                (task/'effect').write_bytes(b'owned effect')
                raise TypeError('cancel_event internal failure after effect')
        provider=self.provider(Effect)
        with self.assertRaisesRegex(LookupError,'fixture fallback refused'):
            provider.resolve(URL,{})
        self.assertEqual(provider.backend.calls,1)
        self.assertEqual(provider.provider.calls,1)
        self.assertIn('internal failure after effect',provider.phases[1]['detail'])
        self.assertFalse(list(provider.backend.root.glob('ytdlp-*')))

    def test_source_video_supplement_invokes_legacy_override_once(self):
        class Legacy(MediaBackend):
            calls=0
            def run(self,url,source,task,*,deadline=None):
                self.calls+=1
                raise TypeError('fixture effect then error')
        provider=self.provider(Legacy)
        resolution=object()
        provider.provider._resolved_content=(resolution,{'assets':[
            {'kind':'video','url':None,'asset_id':'primary'}]})
        self.assertIs(provider._supplement_source_video(URL,resolution),resolution)
        self.assertEqual(provider.backend.calls,1)
        self.assertFalse(list(provider.backend.root.glob('ytdlp-*')))
