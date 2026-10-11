"""Actual local HTTP -> SecureFetcher -> Douyin -> frozen registry/service.

Only the trusted test transport maps checked public URLs to loopback fixtures.
No live platform, credentials, provider classifier patches or fake responses.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import quote

from adapters.link_intake.contracts import instant
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import SecureFetcher, FetchError, _Response
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.douyin import DouyinProvider
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry

FIXTURES = Path(__file__).parent / 'fixtures' / 'douyin'
ITEM = '6961737553342991651'
URL = 'https://www.douyin.com/video/' + ITEM
DETAIL = 'https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=' + ITEM
NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
PUBLIC_IP = '93.184.216.34'


class FixtureHTTP:
    def __init__(self):
        self.routes = {}
        self.requests = []
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                status, headers, body = outer.routes.get(self.path, (500, {}, b'unmapped'))
                self.send_response(status)
                for key, value in headers.items(): self.send_header(key, value)
                if 'content-length' not in headers:
                    self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
    def put(self, path, body, status=200, headers=None):
        self.routes[path] = (status, headers or {}, body)


class TrustedFixtureTransport:
    def __init__(self, server):
        self.server = server
        self.mapping = {}
        self.calls = []
        self.after_open = None
    def map(self, url, path): self.mapping[url] = path
    def open(self, url, addresses):
        # This is a host-injected test dependency; production default stays pinned.
        if addresses != (PUBLIC_IP,): raise AssertionError('unchecked address')
        self.calls.append((url, addresses))
        if url not in self.mapping: raise AssertionError('unmapped public URL')
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server.server_port, timeout=3)
        connection.request('GET', self.mapping[url])
        response = _Response(connection.getresponse(), connection)
        if self.after_open is not None: self.after_open(url)
        return response


class Authority:
    def __init__(self): self.allowed = True; self.calls = []
    def authorize(self, selector, **kw):
        self.calls.append(kw)
        return self.allowed


class NoRecords:
    def find(self, material, binding): return None
    def resolve(self, opaque, binding): return None


class NoCore:
    def service(self, *args): raise AssertionError('no adoption during resolve/fetch')


class DouyinTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'; self.stage.mkdir(mode=0o700)
        self.http = FixtureHTTP(); self.addCleanup(self.http.close)
        self.transport = TrustedFixtureTransport(self.http)
        self.dns = []
        def resolver(host, port):
            self.dns.append((host, port)); return (PUBLIC_IP,)
        self.clock = lambda: NOW
        self.fetcher = SecureFetcher(self.stage, resolver=resolver, transport=self.transport, clock=self.clock)
        self.binding = HostBinding('synthetic-owner', 'synthetic-task', 'synthetic-selector')
        self.vault = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = DouyinProvider(self.fetcher, self.vault, clock=self.clock)
        self.authority = Authority()
        self.retention = Retention(self.root / 'retained', self.authority, existing_records=NoRecords())
        self.service = LinkIntakeService(ProviderRegistry({'douyin': self.provider}), self.fetcher,
            NoCore(), self.retention, self.binding, self.vault, clock=self.clock)
        for url, path, file in [(URL, '/page', 'public.html'), (DETAIL, '/detail', 'public.json'),
                ('https://media.example.org/download.mp4', '/download', 'video.mp4'),
                ('https://media.example.org/cover.png', '/cover', 'cover.png')]:
            self.transport.map(url, path); self.http.put(path, (FIXTURES / file).read_bytes())
        # Keep provider expiry relative to the deterministic clock.
        public = self.payload('public.json')
        self.play_url = public['aweme_detail']['video']['play_addr']['url_list'][0]
        self.transport.map(self.play_url, '/play'); self.http.put('/play', (FIXTURES / 'video.mp4').read_bytes())
    def payload(self, name): return json.loads((FIXTURES / name).read_text())
    def page(self, name): self.http.put('/page', (FIXTURES / name).read_bytes())
    def put_payload(self, payload):
        self.http.put('/page', json.dumps(payload).encode())
    def failed(self, reason, status='unavailable'):
        receipt = self.service.resolve(URL)
        self.assertEqual((receipt.status, receipt.reason), (status, reason))
        self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(self.vault._entries, {})
        self.assertEqual(self.service._resolved, set())
        self.assertEqual(self.service._staged, {})
        return receipt
    def test_constructable_native_default_and_literal_url_gate(self):
        from adapters.link_intake.fetch import PinnedHTTPTransport, system_resolver
        native = SecureFetcher(self.stage, clock=self.clock)
        leaf = DouyinProvider(native, self.vault, clock=self.clock)
        self.assertIsInstance(native.transport, PinnedHTTPTransport)
        self.assertIs(native.resolver, system_resolver)
        for url in [URL, URL + '?utm_source=copy', 'https://v.douyin.com/AbC123/',
                    'https://www.iesdouyin.com/share/video/' + ITEM + '/']:
            self.assertIs(leaf.can_handle(url), True)
        for url in [None, {}, True, 'https://douyin.com.evil.org/video/' + ITEM,
                    'https://www.douyin.com/user/self', 'https://www.douyin.com/live/1',
                    'https://www.douyin.com/video/1?token=secret', 'https://u:p@www.douyin.com/video/1',
                    'http://www.douyin.com/video/1', 'https://www.douyin.com:80/video/1',
                    'https://www.douyin.com/video/1#fragment', 'https://v.douyin.com/ab/extra']:
            with self.subTest(url=url): self.assertIs(leaf.can_handle(url), False)
    def test_offline_canonical_and_short_redirect_checked_per_hop(self):
        for row in self.payload('canonical.json'):
            url = row['url']
            self.transport.map(url, '/input')
            self.http.put('/input', b'redirect', 302, {'location': URL})
            result = self.service.resolve(url)
            self.assertEqual(result.status, 'ok')
            self.assertEqual(result.result.canonical_url, row['canonical'])
            self.assertEqual(result.result.source_id, ITEM)
        self.assertTrue(all(a == (PUBLIC_IP,) for _, a in self.transport.calls))
        self.assertGreaterEqual(len(self.dns), 6)
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_public_router_real_bytes_and_retention_limits(self):
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        result = receipt.result
        self.assertEqual(result.access, 'public')
        self.assertEqual(result.kind, 'video')
        self.assertEqual(instant(result.expires_at) - NOW, timedelta(hours=24))
        self.assertEqual([c.candidate_id for c in result.candidates], ['play', 'download', 'cover'])
        self.assertEqual({c.mime for c in result.candidates}, {'video/mp4', 'image/png'})
        self.assertLess(instant(result.candidates[0].expires_at) - NOW, timedelta(hours=1))
        serialized = json.dumps(result.to_dict())
        for forbidden in ['media.example', 'x-expires', 'sha256', 'blob_ref', 'owner', 'credentials']:
            self.assertNotIn(forbidden, serialized)
        fetched = self.service.fetch(result, [c.candidate_id for c in result.candidates])
        for c, r in zip(result.candidates, fetched):
            self.assertEqual(r.status, 'ok'); self.assertIsNone(r.original)
            stage = self.service._staged[r.result]['stage']
            expected = (FIXTURES / ('cover.png' if c.kind == 'image' else 'video.mp4')).read_bytes()
            self.assertEqual((self.stage / stage.name).read_bytes(), expected)
            self.assertEqual(stage.sha256, hashlib.sha256(expected).hexdigest())
            self.fetcher.discard(stage)
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_empty_page_native_detail_api_fallback_and_json_not_candidate(self):
        self.page('challenge.html')
        result = self.service.resolve(URL)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(self.http.requests, ['/page', '/detail'])
        self.assertTrue(all(c.mime != 'application/json' for c in result.result.candidates))
        self.assertTrue(all(c.mime != 'text/plain' for c in result.result.candidates))
    def render_shell(self, *paths):
        return ('<html>' + ''.join('<script id="RENDER_DATA" type="application/json">' +
            quote(json.dumps({'app': {'pathname': path, 'user': {'isLogin': False,
                'statusCode': 8}}}), safe='') + '</script>' for path in paths) + '</html>').encode()
    def test_short_render_path_uses_existing_detail_fallback(self):
        short = 'https://v.douyin.com/AbC123/'
        self.transport.map(short, '/short')
        self.http.put('/short', b'redirect', 302, {'location': URL})
        self.http.put('/page', self.render_shell('/video/' + ITEM))
        receipt = self.service.resolve(short)
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.result.source_id, ITEM)
        self.assertEqual(self.http.requests, ['/short', '/page', '/detail'])
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_render_path_conflicts_or_non_video_identity_refused_before_detail(self):
        short = 'https://v.douyin.com/AbC123/'
        self.transport.map(short, '/page')
        for paths in [('/video/' + ITEM, '/video/123'),
                      ('https://evil.example/video/' + ITEM,),
                      ('/user/' + ITEM,), ('/video/' + ITEM + '?id=123',)]:
            with self.subTest(paths=paths):
                self.http.requests.clear()
                self.http.put('/page', self.render_shell(*paths))
                receipt = self.service.resolve(short)
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
                self.assertEqual(self.http.requests, ['/page'])
                self.assertEqual(list(self.stage.iterdir()), [])
        self.http.put('/page', self.render_shell('/video/123'))
        self.http.requests.clear()
        self.failed('unavailable')
        self.assertEqual(self.http.requests, ['/page'])
    def test_render_identity_must_match_native_detail_after_short_fallback(self):
        short = 'https://v.douyin.com/AbC123/'
        self.transport.map(short, '/page')
        self.http.put('/page', self.render_shell('/video/' + ITEM))
        payload = self.payload('public.json'); payload['aweme_detail']['aweme_id'] = '123'
        self.http.put('/detail', json.dumps(payload).encode())
        receipt = self.service.resolve(short)
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assertEqual(self.http.requests, ['/page', '/detail'])
        self.assertEqual(self.vault._entries, {})
    def test_render_identity_must_match_existing_router_payload(self):
        short = 'https://v.douyin.com/AbC123/'
        self.transport.map(short, '/page')
        self.http.put('/page', (FIXTURES / 'public.html').read_bytes() +
            self.render_shell('/video/123'))
        receipt = self.service.resolve(short)
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assertEqual(self.http.requests, ['/page'])
        self.assertEqual(self.vault._entries, {})
    def test_render_duplicate_keys_or_bad_encoding_refuse_and_same_identity_repeats_work(self):
        short = 'https://v.douyin.com/AbC123/'
        self.transport.map(short, '/page')
        for raw in ['{"app":{"pathname":"/video/' + ITEM +
                    '","pathname":"/video/123"}}', '%FF', '{']:
            with self.subTest(raw=raw):
                self.http.requests.clear()
                self.http.put('/page', ('<script id="RENDER_DATA">' + raw + '</script>').encode())
                receipt = self.service.resolve(short)
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
                self.assertEqual(self.http.requests, ['/page'])
                self.assertEqual(list(self.stage.iterdir()), [])
        self.http.put('/page', self.render_shell('/video/' + ITEM, '/video/' + ITEM))
        self.http.requests.clear()
        self.assertEqual(self.service.resolve(short).status, 'ok')
        self.assertEqual(self.http.requests, ['/page', '/detail'])
    def test_http200_actual_leaf_payload_categories_and_sanitized_errors(self):
        for file, reason, status in [('private.json', 'private', 'needs_authorization'),
                ('deleted.json', 'deleted', 'unavailable'), ('unknown.json', 'unavailable', 'unavailable'),
                ('unknown_access.json', 'unavailable', 'unavailable'), ('conflict.json', 'unavailable', 'unavailable'),
                ('rate_limit_unknown.json', 'unavailable', 'unavailable'), ('unsupported.json', 'unsupported', 'unavailable')]:
            with self.subTest(file=file):
                self.page(file); self.failed(reason, status)
                with self.assertRaises(ProviderResolutionError) as caught: self.provider.resolve(URL, {})
                self.assertIs(type(caught.exception), ProviderResolutionError)
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(str(caught.exception), 'provider_resolution_failed')
                self.assertFalse(hasattr(caught.exception, 'http_status'))
    def test_explicit_readable_private_preserved_and_authority_rechecked(self):
        self.page('private_readable.json')
        receipt = self.service.resolve(URL)
        self.assertEqual((receipt.status, receipt.result.access), ('ok', 'private'))
        self.assertEqual(len(self.authority.calls), 2)
        self.authority.allowed = False
        before = len(self.transport.calls)
        denied = self.service.resolve(URL)
        self.assertEqual(denied.reason, 'current_authority_required')
        self.assertEqual(len(self.transport.calls), before)
        self.authority.allowed = True
        self.transport.after_open = lambda url: setattr(self.authority, 'allowed', False)
        denied = self.service.resolve(URL)
        self.assertEqual(denied.reason, 'current_authority_required')
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_actual_http_errors_pass_unchanged_through_leaf_and_map_in_service(self):
        for code, status, reason in [(401, 'needs_authorization', 'http_access_denied'),
                (403, 'needs_authorization', 'http_access_denied'), (404, 'unavailable', 'not_found'),
                (410, 'unavailable', 'not_found'), (429, 'unavailable', 'rate_limited'),
                (500, 'unavailable', 'http_unavailable'), (503, 'unavailable', 'http_unavailable')]:
            with self.subTest(code=code):
                self.http.put('/page', b'raw-secret-error', code)
                self.failed(reason, status)
                with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.http_status, code)
                self.assertEqual(str(caught.exception), 'http_failed')
        # Assert object identity, rather than manufacturing an HTTP failure.
        original = self.fetcher.fetch
        observed = []
        def record(*args):
            try: return original(*args)
            except FetchError as exc: observed.append(exc); raise
        self.fetcher.fetch = record
        with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
        self.assertIs(caught.exception, observed[0])
    def test_detail_api_actual_http_errors_and_unknown_do_not_become_private(self):
        self.page('challenge.html')
        for code, reason in [(403, 'http_access_denied'), (429, 'rate_limited'), (502, 'http_unavailable')]:
            self.http.put('/detail', b'api failure', code)
            self.failed(reason, 'needs_authorization' if code == 403 else 'unavailable')
        self.http.put('/detail', b'{}')
        self.failed('unavailable')
    def test_payload_fallback_success_isolation_and_conservative_conflicts(self):
        self.page('private.json')
        outer = self
        class Success:
            def can_handle(self, url): return True
            def resolve(self, url, ctx):
                outer.page('public.json')
                result = outer.provider.resolve(url, ctx)
                outer.page('private.json')
                return replace(result, source='fallback')
        class Unknown:
            def can_handle(self, url): return True
            def resolve(self, url, ctx): raise ValueError('untrusted private text')
        class Broken:
            def can_handle(self, url): raise RuntimeError('probe broken')
        class Deleted:
            def can_handle(self, url): return True
            def resolve(self, url, ctx): raise ProviderResolutionError('deleted')
        for other in [Unknown(), Broken(), Deleted()]:
            for reverse in [False, True]:
                entries = [('douyin', self.provider), ('other', other)]
                self.service.providers = ProviderRegistry(dict(reversed(entries) if reverse else entries))
                self.failed('unavailable')
        for reverse in [False, True]:
            entries = [('douyin', self.provider), ('fallback', Success())]
            self.service.providers = ProviderRegistry(dict(reversed(entries) if reverse else entries))
            self.assertEqual(self.service.resolve(URL).status, 'ok')
        self.service.providers = ProviderRegistry({'broken': Broken(), 'douyin': self.provider, 'fallback': Success()})
        self.assertEqual(self.service.resolve(URL).status, 'ok')
    def test_optional_failed_representation_preserves_original_fetch(self):
        public = self.payload('public.json')
        public['aweme_detail']['video']['cover']['url_list'] = ['https://media.example.org/cover.avif']
        self.put_payload(public)
        result = self.service.resolve(URL)
        self.assertEqual(result.status, 'ok')
        self.assertEqual([c.candidate_id for c in result.result.candidates], ['play', 'download'])
        self.page('public.json')
        self.http.put('/cover', b'optional failed', 503)
        result = self.service.resolve(URL)
        receipts = self.service.fetch(result.result, ['play', 'cover', 'download'])
        self.assertEqual([r.status for r in receipts], ['ok', 'unavailable', 'ok'])
        self.assertEqual(receipts[1].reason, 'http_unavailable')
        self.assertTrue(all(r.original is None for r in receipts))
        self.assertEqual(len(list(self.stage.iterdir())), 2)
        for r in [receipts[0], receipts[2]]: self.fetcher.discard(self.service._staged[r.result]['stage'])
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_candidate_and_page_redirect_ssrf_downgrade_block_before_transport(self):
        for target in ['http://127.0.0.1/secret', 'https://169.254.169.254/latest', 'https://10.0.0.1/file', 'http://media.example.org/insecure']:
            self.http.put('/page', b'redirect', 302, {'location': target})
            before = len(self.transport.calls)
            self.assertEqual(self.service.resolve(URL).status, 'failed')
            self.assertEqual(len(self.transport.calls), before + 1)
            self.assertEqual(list(self.stage.iterdir()), [])
        self.page('public.json')
        result = self.service.resolve(URL)
        self.http.put('/play', b'redirect', 302, {'location': 'https://127.0.0.1/internal'})
        before = len(self.transport.calls)
        failed = self.service.fetch(result.result, ['play'])[0]
        self.assertEqual(failed.status, 'failed')
        self.assertEqual(len(self.transport.calls), before + 1)
        self.assertEqual(list(self.stage.iterdir()), [])
    def test_malformed_mismatch_ambiguous_state_and_no_url_or_status_inference(self):
        for body in [b'{broken', b'[]', b'<script>window._ROUTER_DATA={bad}</script>',
                b'<script>window._ROUTER_DATA={"loaderData":{}}</script>']:
            self.http.put('/page', body)
            self.http.put('/detail', b'{}')
            self.failed('unavailable')
        for edits in [{'aweme_id': '999'}, {'status': {'is_private': 'false', 'is_delete': False}},
                {'status': {'is_private': False, 'is_delete': False, 'private_status': 2}},
                {'status': {'is_private': False, 'is_delete': False, 'private_status': True}}]:
            row = self.payload('public.json'); row['aweme_detail'].update(edits)
            self.put_payload(row); self.failed('unavailable')
    def test_expired_signed_url_no_locator_and_optional_capacity_preserves_original(self):
        row = self.payload('public.json')
        row['aweme_detail']['video'] = {'play_addr': {'url_list': ['https://media.example.org/x.mp4?x-expires=1']}}
        self.put_payload(row); self.failed('unavailable')
        tiny = EphemeralLocators(self.binding, clock=self.clock, max_entries=1)
        leaf = DouyinProvider(self.fetcher, tiny, clock=self.clock)
        self.page('public.json')
        result = leaf.resolve(URL, {})
        self.assertEqual([c.candidate_id for c in result.candidates], ['play'])
        self.assertEqual(len(tiny._entries), 1)
    def test_incomplete_stream_and_page_bounds_cleanup(self):
        self.http.put('/page', b'incomplete', headers={'content-length': '999'})
        self.assertEqual(self.service.resolve(URL).status, 'failed')
        self.assertEqual(list(self.stage.iterdir()), [])
        self.http.put('/page', b'x' * (2 * 1024 * 1024 + 1))
        self.failed('unavailable')
    def test_supported_cover_formats_real_http_core_adoption_and_readback(self):
        from unittest.mock import patch
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.capability_contracts import MaterialRef
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)}):
            server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                host_socket_path=self.root / 'host.sock', service_scopes={})
            server.start()
            try:
                self.service.core = CoreClient(self.root / 'host.sock')
                for suffix, mime in [('png', 'image/png'), ('jpg', 'image/jpeg'), ('webp', 'image/webp')]:
                    with self.subTest(suffix=suffix):
                        row = self.payload('private_readable.json')
                        cover_url = 'https://media.example.org/cover.' + suffix
                        row['aweme_detail']['video']['cover']['url_list'] = [cover_url]
                        self.transport.map(cover_url, '/cover-' + suffix)
                        original = (FIXTURES / ('cover.' + suffix)).read_bytes()
                        self.http.put('/cover-' + suffix, original)
                        self.put_payload(row)
                        resolved = self.service.resolve(URL)
                        self.assertEqual(resolved.status, 'ok')
                        candidate = resolved.result.candidates[-1]
                        self.assertEqual(candidate.mime, mime)
                        fetched = self.service.fetch(resolved.result, ['cover'])[0]
                        self.assertEqual(fetched.status, 'ok'); self.assertIsNone(fetched.original)
                        adopted = self.service.adopt(fetched.result)
                        self.assertEqual(adopted.status, 'ok')
                        self.assertIsInstance(adopted.original, MaterialRef)
                        self.assertEqual(adopted.original.mime, mime)
                        self.assertEqual(adopted.original.source_ref['access'], 'private')
                        self.assertEqual(adopted.original.sha256, hashlib.sha256(original).hexdigest())
                        self.assertEqual(self.service.read(adopted.result,
                            lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), original)
                        self.assertEqual(list(self.stage.iterdir()), [])
                fetched = self.service.fetch(resolved.result, ['play'])[0]
                self.assertIsNone(fetched.original)
                adopted = self.service.adopt(fetched.result)
                self.assertEqual(adopted.status, 'ok')
                self.assertEqual(adopted.original.mime, 'video/mp4')
                original = (FIXTURES / 'video.mp4').read_bytes()
                self.assertEqual(self.service.read(adopted.result,
                    lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), original)
                self.assertEqual(list(self.stage.iterdir()), [])
            finally: server.stop()

    def test_explicit_non_mp4_and_manifests_not_relabelled(self):
        for suffix in ['jpg', 'png', 'webp', 'avif', 'm3u8', 'mpd', 'webm', 'json', 'mp3', 'm4a']:
            with self.subTest(suffix=suffix):
                row = self.payload('public.json')
                row['aweme_detail']['video'] = {'play_addr': {'url_list': ['https://media.example.org/other.' + suffix]}}
                self.put_payload(row)
                self.failed('unavailable')

    def test_host_dependencies_not_model_options(self):
        receipt = self.service.resolve(URL, {'fetcher': self.fetcher, 'access': 'public'})
        self.assertEqual(receipt.status, 'failed')
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.vault._entries, {})

if __name__ == '__main__': unittest.main()
