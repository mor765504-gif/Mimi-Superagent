"""Policy/unit tests use explicit test doubles, not fabricated live fixtures."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import tempfile
import unittest
import importlib.util

HAS_YTDLP = importlib.util.find_spec("yt_dlp") is not None and importlib.util.find_spec("curl_cffi") is not None
from unittest.mock import patch

from adapters.link_intake import media_backend as media
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.contracts import Candidate


class PolicyTests(unittest.TestCase):
    def test_metadata_allowlist_removes_signed_urls_nested_formats_and_secrets(self):
        info = dict(id='abc', extractor_key='Youtube', title='Title', description='body https://cdn.test/a?token=secret',
                    duration=19, url='https://signed.test/?signature=secret',
                    formats=[dict(url='secret')], http_headers={'Cookie':'secret'}, cookies='secret',
                    webpage_url='https://youtube.com/watch?v=abc')
        cleaned = media.clean_metadata(info, 'https://youtube.com/watch?v=abc')
        self.assertEqual(cleaned['title'], 'Title')
        self.assertEqual(cleaned['duration'], 19)
        self.assertNotIn('secret', json.dumps(cleaned))
        self.assertNotIn('formats', cleaned)
        self.assertNotIn('url', cleaned)

    def test_error_categories_preserve_observed_cause(self):
        for text, reason in [('HTTP Error 403: Forbidden', 'http_403'),
                             ('Sign in to confirm your age', 'login_required'),
                             ('not available in your country', 'geo_restricted'),
                             ('Video unavailable', 'unavailable'),
                             ('media_too_large', 'media_too_large')]:
            self.assertEqual(media.failure_reason(text), reason)

    def test_options_are_fixed_and_extractor_check_rejects_wrong_platform(self):
        opts = media.ydl_options(Path('/tmp/private'), 'youtube', 95*1024*1024, '/usr/bin/ffmpeg')
        self.assertTrue(opts['noplaylist'])
        self.assertTrue(opts['ignoreconfig'])
        self.assertIsNone(opts['cookiefile'])
        self.assertIsNone(opts['cookiesfrombrowser'])
        self.assertEqual(opts['js_runtimes'], {'node': {}})
        self.assertEqual(opts['fixup'], 'never')
        self.assertEqual(opts['postprocessors'], [])
        self.assertNotIn('generic', opts['allowed_extractors'])
        for info in [dict(extractor_key='Generic'), dict(extractor_key='Twitter'),
                     dict(extractor_key='Youtube', _type='playlist'),
                     dict(extractor_key='Youtube', is_live=True),
                     dict(extractor_key='Youtube', availability='private')]:
            with self.assertRaises(media.MediaError):
                media.validate_info(info, 'youtube')
        media.validate_info(dict(extractor_key='Youtube'), 'youtube')

    @unittest.skipUnless(HAS_YTDLP,"optional yt-dlp/curl_cffi not installed")
    def test_fixed_paths_skip_internal_move_and_deny_external_postprocessors(self):
        from yt_dlp.postprocessor.movefilesafterdownload import MoveFilesAfterDownloadPP
        from yt_dlp.postprocessor.exec import ExecPP
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            fetcher=SecureFetcher(root,deadline=__import__('time').monotonic()+30)
            with media.secure_ydl_class(fetcher)(media.ydl_options(root,'youtube',media.MAX_BYTES,'/usr/bin/ffmpeg')) as ydl:
                from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
                merger=FFmpegMergerPP(ydl)
                self.assertEqual(merger._configuration_args('ffmpeg',['_i1','_i']),
                                 ['-protocol_whitelist','file,pipe'])
                info={'filepath':str(root/'media.mp4'),'__files_to_move':{}}
                with patch.object(MoveFilesAfterDownloadPP,'run',side_effect=AssertionError('must skip')):
                    self.assertIs(ydl.run_pp(MoveFilesAfterDownloadPP(ydl),info),info)
                with self.assertRaisesRegex(media.MediaError,'postprocessor_not_allowed'):
                    ydl.run_pp(ExecPP(ydl,exec_cmd='false'),info)

    @unittest.skipUnless(HAS_YTDLP,'optional yt-dlp/curl_cffi not installed')
    def test_guarded_requests_pin_dns_reject_private_redirects_and_disable_proxy(self):
        from curl_cffi import CurlOpt
        from yt_dlp.networking.common import Request
        from yt_dlp.networking.exceptions import TransportError
        calls=[]
        class Response:
            status_code=302
            headers={'location':'https://127.0.0.1/private'}
            def close(self):pass
        class Session:
            def __init__(self,**kwargs):calls.append(kwargs)
            def request(self,method,url,**kwargs):
                calls.append(kwargs);return Response()
            def close(self):pass
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            fetcher=SecureFetcher(root,resolver=lambda h,p:('93.184.216.34',),deadline=__import__('time').monotonic()+30)
            with media.secure_ydl_class(fetcher)(media.ydl_options(root,'youtube',media.MAX_BYTES,'/usr/bin/ffmpeg')) as ydl:
                with patch('curl_cffi.requests.Session',Session):
                    with self.assertRaises(TransportError):ydl.urlopen(Request('https://example.org/start'))
            self.assertEqual(len(calls),2) # private redirect never opens a second connection
            self.assertFalse(calls[0]['trust_env'])
            self.assertEqual(calls[0]['curl_options'][CurlOpt.RESOLVE],['example.org:443:93.184.216.34'])
            self.assertEqual(calls[0]['curl_options'][CurlOpt.PROXY],'')
            self.assertFalse(calls[1]['allow_redirects'])
            self.assertTrue(calls[1]['verify'])

    @unittest.skipUnless(HAS_YTDLP,'optional yt-dlp/curl_cffi not installed')
    def test_explicit_redirect_extractor_cannot_enable_generic(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            f=SecureFetcher(root,deadline=__import__('time').monotonic()+10)
            with media.secure_ydl_class(f)(media.ydl_options(root,'youtube',media.MAX_BYTES,'/usr/bin/ffmpeg')) as ydl:
                with self.assertRaisesRegex(media.MediaError,'extractor_not_allowed'):
                    ydl.get_info_extractor('Generic')

    def test_live_worker_directory_watchdog_rejects_actual_oversize(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root,max_bytes=32,timeout=2)
            with backend.task() as task:
                command=[media.sys.executable,'-c',
                         'from pathlib import Path;import time;Path(' + repr(str(task/'media.part')) + ').write_bytes(b"x"*33);time.sleep(30)']
                with patch.object(media,'worker_command',return_value=command):
                    with self.assertRaisesRegex(media.MediaError,'media_too_large'):
                        backend.run('https://youtube.com/watch?v=abc','youtube',task)
            self.assertFalse(task.exists())

    def test_limits_cannot_exceed_receiver_or_enable_unknown_backend(self):
        with self.assertRaises(ValueError):
            media.MediaBackend('/tmp', max_bytes=96*1024*1024)
        with self.assertRaises(ValueError):
            media.MediaBackend.from_env({'SHARE_INTAKE_MEDIA_BACKEND':'unknown'}, '/tmp')
        self.assertIsNone(media.MediaBackend.from_env({}, '/tmp'))

    def test_local_stage_integrity_and_candidate_binding(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw); root.chmod(0o700)
            fetcher = media.MediaStageFetcher(SecureFetcher(root))
            path = root/'media.mp4'; path.write_bytes(b'not a fixture: test-only bytes')
            candidate = Candidate('video','video','video/mp4','media.mp4','locator:'+'a'*32,
                                  (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())
            stage = fetcher.register(candidate, path)
            self.assertEqual(fetcher.fetch(candidate,'https://example.org'),stage)
            fetcher.verify(stage)
            (root/stage.name).write_bytes(b'tampered')
            with self.assertRaises(FetchError):fetcher.fetch(candidate,'https://example.org')

    def test_task_directory_cleanup_on_failure_and_busy_lock(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root)
            with backend.task() as first:
                self.assertEqual(first.stat().st_mode & 0o777, 0o700)
                with self.assertRaisesRegex(media.MediaError,'media_busy'):
                    with backend.task():pass
                (first/'media.part').write_bytes(b'partial')
            self.assertFalse(first.exists())
            try:
                with backend.task() as second:raise RuntimeError('test')
            except RuntimeError:pass
            self.assertFalse(second.exists())

    def test_local_cleanup_preserves_service_owned_stage_and_removes_unclaimed_stage(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            fetcher=media.MediaStageFetcher(SecureFetcher(root))
            path=root/'metadata.json';path.write_bytes(b'{}')
            expiry=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            candidate=Candidate('metadata','text','application/json','metadata.json','locator:'+'a'*32,expiry)
            owned=fetcher.register(candidate,path)
            unclaimed=fetcher.register(Candidate('other','text','application/json','other.json','locator:'+'b'*32,expiry),path)
            fetcher.cleanup_local([owned])
            fetcher.verify(owned)
            self.assertEqual((root/owned.name).read_bytes(),b'{}')
            self.assertFalse((root/unclaimed.name).exists())

    def test_timeout_kills_group_and_reports_without_leaking_direct_urls(self):
        import os
        import time
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root,timeout=0.2)
            with backend.task() as task:
                with patch.object(media, 'worker_command', return_value=[media.sys.executable,'-c',
                    'import subprocess,time;subprocess.Popen(["sleep","30"]);time.sleep(30)']):
                    start=time.monotonic()
                    with self.assertRaisesRegex(media.MediaError,'timeout'):
                        backend.run('https://youtube.com/watch?v=abc','youtube',task)
                    self.assertLess(time.monotonic()-start,3)

    def test_symlink_and_oversize_outputs_reject(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root,max_bytes=32)
            with backend.task() as task:
                outside=root/'outside';outside.write_bytes(b'x')
                (task/'media.mp4').symlink_to(outside)
                with self.assertRaises(media.MediaError):backend.check_output(task/'media.mp4',task)
                (task/'media.mp4').unlink();(task/'media.mp4').write_bytes(b'x'*33)
                with self.assertRaisesRegex(media.MediaError,'media_too_large'):
                    backend.check_output(task/'media.mp4',task)

    def test_exited_parent_with_descendant_stdout_still_obeys_total_timeout(self):
        import os
        import time
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            # Allow Python startup under concurrent suite load; the descendant
            # outlives the full budget after its parent exits.
            backend=media.MediaBackend(root,timeout=1)
            with backend.task() as task:
                command=[media.sys.executable,'-c',
                         'import subprocess;from pathlib import Path;child=subprocess.Popen(["sleep","3"]);'
                         'Path('+repr(str(task/'child.pid'))+').write_text(str(child.pid));'
                         'print(\'{"status":"failed","reason":"parent_exited"}\',flush=True)']
                # Ready barrier is fixture setup for the exited-parent state.
                # The separate host-deadline tests cover launch authorization.
                command[-1]=command[-1].replace('["sleep","3"]','["sleep","30"]')
                process=media.subprocess.Popen(command,stdin=media.subprocess.DEVNULL,
                    stdout=media.subprocess.PIPE,stderr=media.subprocess.DEVNULL,start_new_session=True)
                ready_end=time.monotonic()+15
                while not (task/'child.pid').exists():
                    if time.monotonic()>=ready_end:
                        media.os.killpg(process.pid,media.signal.SIGKILL);process.wait()
                        self.fail('ENVIRONMENT: fixture did not reach ready barrier')
                    time.sleep(.01)
                process.wait(timeout=10)
                with patch.object(media.subprocess,'Popen',return_value=process):
                    start=time.monotonic()
                    with self.assertRaisesRegex(media.MediaError,'timeout'):
                        backend.run('https://youtube.com/watch?v=abc','youtube',task)
                    self.assertLess(time.monotonic()-start,2)
                    child=int((task/'child.pid').read_text())
                    # Reaping an orphan is asynchronous; give the OS a bounded
                    # grace period, never substitute elapsed time for kill proof.
                    end=time.monotonic()+0.5
                    while True:
                        try:os.kill(child,0)
                        except ProcessLookupError:break
                        if time.monotonic()>=end:self.fail('stdout-holding descendant survived timeout')
                        time.sleep(.01)
            self.assertFalse(task.exists())



class SharedDeadlineTests(unittest.TestCase):
    def test_expired_host_deadline_prevents_worker_launch(self):
        import time
        import inspect
        self.assertIn('deadline', inspect.signature(media.MediaBackend.run).parameters,
                      'media must consume the host absolute deadline')
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root,timeout=30)
            with backend.task() as task:
                with patch.object(media.subprocess,'Popen',side_effect=AssertionError('expired launch')):
                    with self.assertRaisesRegex(media.MediaError,'timeout'):
                        backend.run('https://youtube.com/watch?v=abc','youtube',task,deadline=time.monotonic()-1)

    def test_audio_unknown_is_not_inferred_silent(self):
        self.assertTrue(callable(getattr(media,'expected_audio',None)), 'audio expectation helper missing')
        self.assertIsNone(media.expected_audio({'formats':[{'acodec':None}]}))
        self.assertTrue(media.expected_audio({'formats':[{'acodec':'aac'}]}))
        self.assertFalse(media.expected_audio({'formats':[{'vcodec':'h264','acodec':'none'}]}))

class PartialDeadlineTests(unittest.TestCase):
    def test_timeout_preserves_validated_checkpoint_without_extending_host_budget(self):
        import time
        import hashlib
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            backend=media.MediaBackend(root,timeout=0.5)
            with backend.task() as task:
                data=b'checkpoint test bytes'
                artifact=dict(axis='media',role='original',kind='image',mime='image/png',filename='image-001.png',
                              bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),decode_status='ok')
                receipt=dict(status='partial',representation='images',reason='timeout',phases=[],
                             captured_manifest={'expected':{'media':2},'artifacts':[artifact]})
                # Validated checkpoint is fixture setup; native sleep avoids an
                # unrelated Python-import race in this timeout recovery test.
                (task/'image-001.png').write_bytes(data)
                (task/'receipt.json').write_text(json.dumps(receipt))
                with patch.object(media,'worker_command',return_value=['/bin/sleep','30']):
                    result=backend.run('https://www.tiktok.com/@test/photo/123','tiktok',task,deadline=time.monotonic()+30)
                self.assertEqual(result['status'],'partial')
                self.assertEqual(result['reason'],'timeout')
                self.assertEqual(result['captured_manifest']['expected']['media'],2)

class ManifestBindingTests(unittest.TestCase):
    def test_tiktok_short_resolution_uses_canonical_metadata_and_actual_candidate_manifest(self):
        from datetime import datetime,timezone
        from adapters.link_intake.locators import EphemeralLocators
        from adapters.link_intake.providers.tiktok import TikTokProvider
        from adapters.link_intake.retention import HostBinding
        now=datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700)
            fetcher=media.MediaStageFetcher(SecureFetcher(root,clock=lambda:now))
            locators=EphemeralLocators(HostBinding('owner','request','channel'),clock=lambda:now)
            canonical='https://www.tiktok.com/@test/photo/123'
            class Backend:
                from contextlib import contextmanager
                @contextmanager
                def task(self):yield root
                def run(self,*args,**kwargs):
                    value=media.clean_metadata({'id':'123','extractor_key':'TikTok','title':'title'},canonical)
                    (root/'metadata.json').write_text(json.dumps(value))
                    data=(root/'metadata.json').read_bytes()
                    image=(Path(__file__).parent/'fixtures/instagram/original.png').read_bytes()
                    (root/'image.png').write_bytes(image)
                    return {'representation':'images','phases':[], 'captured_manifest':{'expected':{'media':1},
                        'artifacts':[{'filename':'image.png','kind':'image','mime':'image/png',
                                      'axis':'media','role':'original','decode_status':'ok',
                                      'bytes':len(image),'sha256':media.hashlib.sha256(image).hexdigest()},
                                     {'filename':'metadata.json','kind':'text','mime':'application/json',
                                      'bytes':len(data),'sha256':media.hashlib.sha256(data).hexdigest()}]}}
            provider=media.MediaProvider('tiktok',TikTokProvider(fetcher=fetcher,locators=locators),Backend(),fetcher,locators,[])
            resolution=provider.resolve('https://vm.tiktok.com/abc/',{})
            self.assertEqual(resolution.canonical_url,canonical)
            self.assertEqual(resolution.kind,'image')
            self.assertTrue(callable(getattr(provider,'describe_candidates',None)), 'logical asset hook missing')
            mapping=provider.describe_candidates(resolution)
            self.assertEqual(mapping[resolution.candidates[0].candidate_id]['role'],'content')
            self.assertEqual(provider.generated_metadata['canonical_url'],canonical)
            self.assertFalse(any(c.original_name=='metadata.json' for c in resolution.candidates))
            candidate=resolution.candidates[0]
            stage=fetcher.fetch(candidate,canonical)
            self.assertIsNone(provider.validate_original(resolution,candidate,stage))
            description=provider.describe_original(resolution,candidate,stage)
            self.assertIsNone(description['source_snapshot_sha256'])
            self.assertEqual(description['media'],{'status':'complete','expected':1,'observed':1})

class StartupBudgetTests(unittest.TestCase):
    def test_launch_time_is_included_without_starting_a_fresh_deadline(self):
        import time
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);root.chmod(0o700);backend=media.MediaBackend(root,timeout=.1)
            original=media.subprocess.Popen
            def slow_launch(*args,**kwargs):
                time.sleep(.2)
                return original(['/bin/sleep','30'],**kwargs)
            with backend.task() as task,patch.object(media.subprocess,'Popen',side_effect=slow_launch):
                with self.assertRaisesRegex(media.MediaError,'timeout'):
                    backend.run('https://youtube.com/watch?v=abc','youtube',task)

if __name__=='__main__':unittest.main()
