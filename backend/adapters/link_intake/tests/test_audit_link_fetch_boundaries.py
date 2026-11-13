"""Production boundary regressions using local bytes and owned child processes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from dataclasses import replace
import gc
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from adapters.link_intake import media_backend as media
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.contracts import Candidate, LinkResolution
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers.xiaohongshu import XiaohongshuProvider

NOW = datetime(2026, 11, 11, tzinfo=timezone.utc)
ID = '6411cf99000000001300b6d9'
URL = 'https://www.xiaohongshu.com/explore/' + ID

class Response:
    status = 200
    headers = {'content-type': 'text/html'}
    def __init__(self, body): self.stream = io.BytesIO(body)
    def read(self, size): return self.stream.read(size)
    def close(self): self.stream.close()

class Transport:
    def __init__(self): self.calls = []
    def open(self, url, addresses):
        self.calls.append(url)
        note = {'noteId': ID, 'title': 'Fixture', 'desc': 'Readable content', 'type': 'normal'}
        state = {'note': {'noteDetailMap': {ID: {'note': note}}}}
        return Response(('<html><head></head><body><script>window.__INITIAL_STATE__='
                         + json.dumps(state) + ';</script></body></html>').encode())

class BoundaryTests(unittest.TestCase):
    def context(self, root):
        Path(root).mkdir(mode=0o700, exist_ok=True)
        fetcher = SecureFetcher(root, resolver=lambda *_: ('93.184.216.34',),
                                transport=Transport(), clock=lambda: NOW)
        locators = EphemeralLocators(HostBinding('owner', str(root), 'selector'), clock=fetcher.clock)
        return dict(fetcher=fetcher, locators=locators, clock=fetcher.clock)

    def test_worker_entry_optional_range(self):
        entry = Path(media.__file__).read_text().split("if __name__=='__main__':", 1)[1]
        for extra in ([], ['198.18.0.0/16']):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as root:
                backend = media.MediaBackend(root, fake_ip_range=extra[0] if extra else None)
                command = media.worker_command('https://www.youtube.com/watch?v=fixture', 'youtube', root, backend)
                calls = []
                def worker(*args):
                    calls.append(args)
                    return {'status': 'ok'}
                namespace = dict(sys=sys, Path=Path, json=json, worker=worker, __name__=media.__name__)
                with patch.object(sys, 'argv', [media.__file__, *command[3:]]), patch('sys.stdout', io.StringIO()):
                    try: exec('if True:' + entry, namespace)
                    except SystemExit as exc: self.assertEqual(exc.code, 0)
                self.assertEqual(calls[0][-1], extra[0] if extra else None)

    def test_real_cli_entry_reaches_owned_worker_without_download(self):
        for configured in (None, '198.18.0.0/16', '10.0.0.0/8'):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory() as root:
                invalid = configured == '10.0.0.0/8'
                tool = sys.executable if invalid else str(Path(root)/'missing-tool')
                backend = media.MediaBackend(root, fake_ip_range=configured, ffmpeg=tool, ffprobe=tool)
                command = media.worker_command('https://www.youtube.com/watch?v=fixture', 'youtube', root, backend)
                result = subprocess.run(command, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 1, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['status'], 'failed')
                self.assertEqual(receipt['detail'], 'fake_ip_range_invalid' if invalid else 'media_tools_missing')
                malformed = subprocess.run([*command, '198.18.0.0/16', 'extra'], capture_output=True, timeout=5)
                self.assertEqual(malformed.returncode, 2)

    def test_media_clone_keeps_event_and_cancels_before_fetch(self):
        with tempfile.TemporaryDirectory() as root:
            parent = self.context(root)['fetcher']
            child = media.MediaStageFetcher(parent)
            self.assertIs(child.cancel_event, parent.cancel_event)
            parent.cancel()
            with self.assertRaisesRegex(FetchError, 'request_cancelled'): child._check_deadline()

    def test_xhs_contexts_concurrent_serialized_and_restart(self):
        with tempfile.TemporaryDirectory() as root:
            contexts = [self.context(Path(root)/str(i)) for i in range(2)]
            provider = XiaohongshuProvider()
            def resolve(ctx): return provider.resolve(URL, ctx)
            with ThreadPoolExecutor(2) as pool: resolutions = list(pool.map(resolve, contexts))
            for resolution, ctx in zip(resolutions, contexts):
                candidate = resolution.candidates[0]
                stage = ctx['fetcher'].fetch(candidate, URL)
                try:
                    restored = LinkResolution.from_dict(resolution.to_dict())
                    provider.validate_original(restored, candidate, stage)
                    self.assertEqual(provider.describe_original(restored, candidate, stage)['text']['status'], 'complete')
                    other = contexts[1] if ctx is contexts[0] else contexts[0]
                    wrong = other['fetcher'].fetch(candidate, URL)
                    try:
                        with self.assertRaises(Exception): provider.validate_original(restored, candidate, wrong)
                    finally: other['fetcher'].discard(wrong)
                    restarted = XiaohongshuProvider()
                    with self.assertRaises(Exception): restarted.validate_original(restored, candidate, stage)
                    injected = XiaohongshuProvider(fetcher=ctx['fetcher'], locators=ctx['locators'])
                    injected.validate_original(restored, candidate, stage)
                finally: ctx['fetcher'].discard(stage)
            self.assertIsNone(provider.fetcher)

    def test_owned_child_cancellation(self):
        with tempfile.TemporaryDirectory() as root:
            backend = media.MediaBackend(root, timeout=5)
            event = threading.Event()
            command = [sys.executable, '-c', 'import time; time.sleep(30)']
            children = []
            native = subprocess.Popen
            def start(*args, **kwargs):
                child = native(*args, **kwargs); children.append(child)
                event.set()
                return child
            begin = time.monotonic()
            with backend.task() as task, patch.object(media, 'worker_command', return_value=command), patch.object(media.subprocess, 'Popen', side_effect=start):
                with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                    backend.run('https://www.youtube.com/watch?v=fixture', 'youtube', task, cancel_event=event)
            self.assertLess(time.monotonic()-begin, 2)
            self.assertTrue(children)
            self.assertIsNotNone(children[0].poll())


    def test_media_provider_passes_event_without_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            ctx = self.context(root)
            backend = media.MediaBackend(root, timeout=.3)
            parent = ctx['fetcher']
            fallback_calls = []
            class Provider:
                def can_handle(self, url): return True
                def resolve(self, *args): fallback_calls.append(args)
            provider = media.MediaProvider('youtube', Provider(), backend, media.MediaStageFetcher(parent), ctx['locators'], [])
            native = subprocess.Popen
            children = []
            def start(*args, **kwargs):
                child = native(*args, **kwargs); children.append(child)
                parent.cancel()
                return child
            with patch.object(media, 'worker_command', return_value=[sys.executable, '-c', 'import time;time.sleep(30)']), patch.object(media.subprocess, 'Popen', side_effect=start):
                with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                    provider.resolve('https://www.youtube.com/watch?v=fixture', {})
            self.assertEqual(fallback_calls, [])
            self.assertIsNotNone(children[0].poll())
            self.assertEqual(list(Path(root).glob('ytdlp-*')), [])

    def test_parent_cancellation_during_clone_wire_read_discards_stage(self):
        with tempfile.TemporaryDirectory() as root:
            ctx = self.context(root)
            parent = ctx['fetcher']
            original_open = parent.transport.open
            def open_response(url, addresses):
                response = original_open(url, addresses)
                read = response.read
                def cancel_read(size):
                    block = read(size)
                    parent.cancel()
                    return block
                response.read = cancel_read
                return response
            parent.transport.open = open_response
            child = media.MediaStageFetcher(parent)
            candidate = Candidate('original', 'web', 'text/html', None, 'locator:fixture', (NOW+timedelta(minutes=10)).isoformat())
            with self.assertRaisesRegex(FetchError, 'request_cancelled'): child.fetch(candidate, URL)
            self.assertEqual(list(Path(root).glob('stage-*')), [])

    def test_all_policy_clones_share_parent_event(self):
        from adapters.link_intake.providers.bilibili import BilibiliProvider
        from adapters.link_intake.providers.reddit import RedditProvider
        from adapters.link_intake.providers.tiktok import TikTokProvider
        from adapters.link_intake.bilibili_opus import OpusLeaf
        from adapters.link_intake.douyin_backend import DouyinBackend
        with tempfile.TemporaryDirectory() as root:
            ctx = self.context(root)
            parent, locators = ctx['fetcher'], ctx['locators']
            parent.deadline = time.monotonic()+30
            readers = []
            def stop(reader, *args, **kwargs):
                readers.append(reader)
                raise FetchError('request_cancelled')
            entries = {
                'bilibili': lambda: BilibiliProvider(fetcher=parent, locators=locators)._read('https://www.bilibili.com/video/BV1234567890', parent, NOW),
                'opus': lambda: OpusLeaf(parent, locators, parent.clock).resolve('https://www.bilibili.com/opus/123', {}),
                'reddit-page': lambda: RedditProvider(fetcher=parent, locators=locators).resolve('https://www.reddit.com/r/test/comments/abc123/title/', {}),
                'reddit-content': lambda: RedditProvider(fetcher=parent, locators=locators)._resolve_content('https://www.reddit.com/r/test/comments/abc123/title/', {}),
                'tiktok': lambda: TikTokProvider(fetcher=parent, locators=locators)._page('https://www.tiktok.com/@fixture/video/1234567890', NOW),
                'xhs': lambda: XiaohongshuProvider().resolve(URL, ctx),
                'douyin': lambda: DouyinBackend(parent, transport_factory=lambda guest: parent.transport).resolve('https://www.douyin.com/video/1234567890'),
            }
            with patch.object(SecureFetcher, 'fetch', stop):
                for name, entry in entries.items():
                    with self.subTest(name=name):
                        readers.clear()
                        try: entry()
                        except Exception: pass
                        self.assertEqual(len(readers), 1)
                        self.assertIs(readers[0].cancel_event, parent.cancel_event)
                        parent.cancel()
                        with self.assertRaisesRegex(FetchError, 'request_cancelled'): readers[0]._check_deadline()
                        parent.cancel_event.clear()

    def test_xhs_compat_actual_service_fetch_and_description(self):
        from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
        from adapters.link_intake.retention import Retention
        class Authority:
            def authorize(self, *args, **kwargs): return True
        class Records:
            def find(self, *args): return None
        for capture in (False, True):
            with self.subTest(capture=capture), tempfile.TemporaryDirectory() as root:
                ctx = self.context(Path(root)/'staging')
                provider = XiaohongshuProvider()
                binding = ctx['locators'].binding
                retention = Retention(Path(root)/'retained', Authority(), existing_records=Records())
                service = LinkIntakeService(ProviderRegistry({'xiaohongshu': provider}), ctx['fetcher'], None,
                    retention, binding, ctx['locators'], clock=ctx['clock'], provider_context={**ctx, 'capture_original': capture})
                receipt = service.resolve(URL)
                self.assertEqual(receipt.status, 'ok')
                resolution = receipt.result
                receipts = service.fetch(resolution, ['original_page'])
                self.assertEqual(receipts[0].status, 'ok', receipts)
                stage = service._staged[receipts[0].result]['stage']
                self.assertEqual(provider.describe_original(resolution, resolution.candidates[0], stage)['text']['status'], 'complete')
                ctx['fetcher'].discard(stage)

    def test_xhs_concurrent_captures_keep_each_trusted_root(self):
        with tempfile.TemporaryDirectory() as root:
            contexts = [self.context(Path(root)/str(index)) for index in range(2)]
            provider = XiaohongshuProvider()
            def resolve(ctx): return provider.resolve(URL, {**ctx, 'capture_original': True})
            with ThreadPoolExecutor(2) as pool: resolutions = list(pool.map(resolve, contexts))
            for resolution, ctx in zip(resolutions, contexts):
                candidate = resolution.candidates[0]
                stage = ctx['fetcher'].fetch(candidate, URL)
                try:
                    provider.validate_original(resolution, candidate, stage)
                    description = provider.describe_original(resolution, candidate, stage)
                    self.assertEqual(description['source_snapshot_sha256'], stage.sha256)
                    self.assertIs(provider._original_context(resolution)[0], ctx['fetcher'])
                finally: ctx['fetcher'].discard(stage)

    def test_xhs_context_storage_releases_and_expires(self):
        with tempfile.TemporaryDirectory() as root:
            ctx = self.context(root)
            now = [NOW]
            ctx['clock'] = ctx['fetcher'].clock = lambda: now[0]
            provider = XiaohongshuProvider()
            for _ in range(12):
                resolution = provider.resolve(URL, ctx)
                del resolution
            gc.collect()
            self.assertEqual(len(provider._contexts), 0)
            resolution = provider.resolve(URL, ctx)
            candidate = resolution.candidates[0]
            stage = ctx['fetcher'].fetch(candidate, URL)
            now[0] += timedelta(days=8)
            try:
                with self.assertRaises(Exception): provider.validate_original(resolution, candidate, stage)
            finally: ctx['fetcher'].discard(stage)

    def test_cancelled_before_launch(self):
        with tempfile.TemporaryDirectory() as root:
            backend = media.MediaBackend(root)
            event = threading.Event(); event.set()
            with backend.task() as task, patch.object(media.subprocess, 'Popen') as start:
                with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                    backend.run('https://www.youtube.com/watch?v=fixture', 'youtube', task, cancel_event=event)
                start.assert_not_called()

    def test_cancel_after_leader_exit_cleans_owned_descendant_only(self):
        with tempfile.TemporaryDirectory() as root:
            backend = media.MediaBackend(root, timeout=5)
            event = threading.Event()
            pidfile = Path(root)/'descendant'
            script = ('import subprocess,sys,pathlib; '
                      'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]); '
                      'pathlib.Path(sys.argv[1]).write_text(str(p.pid))')
            native = subprocess.Popen
            unrelated = native([sys.executable, '-c', 'import time;time.sleep(30)'])
            leader = []
            def start(*args, **kwargs):
                process = native(*args, **kwargs); leader.append(process)
                return process
            def cancel():
                while not pidfile.exists(): time.sleep(.005)
                while not leader or leader[0].poll() is None: time.sleep(.005)
                event.set()
            thread = threading.Thread(target=cancel, daemon=True); thread.start()
            try:
                with backend.task() as task, patch.object(media, 'worker_command', return_value=[sys.executable, '-c', script, str(pidfile)]), patch.object(media.subprocess, 'Popen', side_effect=start):
                    with self.assertRaisesRegex(FetchError, 'request_cancelled'):
                        backend.run('https://www.youtube.com/watch?v=fixture', 'youtube', task, cancel_event=event)
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertIsNone(unrelated.poll())
                pid = int(pidfile.read_text())
                for _ in range(100):
                    result = subprocess.run(['ps', '-p', str(pid), '-o', 'stat='], capture_output=True, text=True)
                    if not result.stdout.strip() or result.stdout.strip().startswith('Z'): break
                    time.sleep(.01)
                else: self.fail('owned descendant survived cancellation')
            finally:
                unrelated.kill(); unrelated.wait(timeout=2)

if __name__ == '__main__': unittest.main()
