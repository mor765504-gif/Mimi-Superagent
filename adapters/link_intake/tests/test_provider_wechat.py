"""Synthetic local HTTP → real SecureFetcher → WeChat → registry/service.

Only this module's trusted transport dials a local fixture server, AFTER the
unchanged SecureFetcher validates every requested hop and public DNS address.
No shared fakes or live traffic. One actual host-socket Core adoption/readback.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zlib
import struct
from dataclasses import replace

from adapters.link_intake.contracts import instant
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.wechat import WeChatProvider, parse_article
from adapters.link_intake.retention import HostBinding, Retention, AuthorizationError
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer

SCRATCH = Path('/private/tmp/ah-qle-weid9')
FIXTURES = Path(__file__).parent / 'fixtures' / 'wechat'
ARTICLE_URL = 'https://mp.weixin.qq.com/s/synthetic_article'
IMAGE_URL = 'https://mmbiz.qpic.cn/mmbiz_png/synthetic/0?wx_fmt=png&from=appmsg'
PUBLIC_IP = '93.184.216.34'
NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)


def fixture(name):
    return (FIXTURES / name).read_bytes()


def png():
    """An actual self-authored 1x1 PNG, not a fake playable media stub."""
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0\xff\0\0')) + chunk(b'IEND', b''))


class Authority:
    """Synthetic current permission, not a production permission source."""
    def __init__(self):
        self.allowed = True
        self.calls = []

    def authorize(self, selector, **kwargs):
        self.calls.append((selector, kwargs))
        return self.allowed


class KnownAbsentRecords:
    """Synthetic explicit domain absence, no real domain acceptance claim."""
    def find(self, material, binding): return None
    def resolve(self, opaque_ref, binding): return None


class LocalResponse:
    def __init__(self, response, connection):
        self.response = response
        self.connection = connection
        self.status = response.status
        self.headers = {key.lower(): value for key, value in response.getheaders()}

    def read(self, size): return self.response.read(size)
    def close(self):
        self.response.close()
        self.connection.close()


class LocalTransport:
    """Privileged test-only local socket injection; never used by the leaf."""
    def __init__(self, server):
        self.server = server
        self.calls = []

    def open(self, url, addresses):
        # Receiving this public address proves real SecureFetcher policy ran.
        if tuple(addresses) != (PUBLIC_IP,):
            raise AssertionError('unexpected_policy_addresses')
        self.calls.append((url, tuple(addresses)))
        self.server.selected_url = url
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=2)
        parsed = urlsplit(url)
        target = parsed.path + ('?' + parsed.query if parsed.query else '')
        connection.request('GET', target, headers={'Host': parsed.hostname, 'Connection': 'close'})
        return LocalResponse(connection.getresponse(), connection)


class ParserTests(unittest.TestCase):
    def test_actual_article_shape_metadata_body_scoping_and_images(self):
        page = parse_article(fixture('article.html'))
        self.assertEqual(page.title, '合成公众号 文章 & 图片')
        self.assertEqual(page.author, '合成作者')
        self.assertEqual(page.published_at, '2026-10-08T00:00:00+00:00')
        self.assertIn('内嵌段落', page.text)
        self.assertEqual(page.images, ((IMAGE_URL, 'image/png'),
                         ('https://mmbiz.qpic.cn/mmbiz_jpg/synthetic/0?wx_fmt=jpeg', 'image/jpeg')))

    def test_metadata_fallback_and_unknown_publication_are_null(self):
        page = parse_article(b'<!doctype html><html><head><meta property="og:title" content="Title">'
                             b'</head><body><a id="js_name">Name</a><div id="js_content"><p>Text</p>'
                             b'</div></body></html>')
        self.assertEqual((page.title, page.author, page.published_at), ('Title', 'Name', None))
        page = parse_article(b'<!doctype html><html><body><div id="js_content">Text</div></body></html>')
        self.assertEqual((page.title, page.author, page.published_at), (None, None, None))

    def test_grounded_deleted_and_verification_unknown_do_not_invent_status(self):
        for name, reason in [('deleted.html', 'deleted'), ('verification.html', 'unavailable'),
                             ('unknown.html', 'unavailable'), ('unknown_private_wording.html', 'unavailable'),
                             ('unknown_rate_wording.html', 'unavailable')]:
            with self.subTest(name=name), self.assertRaises(ProviderResolutionError) as caught:
                parse_article(fixture(name))
            self.assertIs(type(caught.exception), ProviderResolutionError)
            self.assertEqual(caught.exception.reason, reason)
            self.assertFalse(hasattr(caught.exception, 'http_status'))

    def test_negative_words_in_article_and_script_are_not_platform_errors(self):
        body = fixture('article.html').replace('这是合成的正文。'.encode(), '该内容已被发布者删除。'.encode())
        self.assertTrue(parse_article(body).text)
        with self.assertRaises(ProviderResolutionError) as caught:
            parse_article(b'<!doctype html><html><body><p>Other</p><script>"' +
                          '该内容已被发布者删除'.encode() + b'"</script></body></html>')
        self.assertEqual(caught.exception.reason, 'unavailable')

    def test_challenge_conflict_is_unavailable_even_with_article_body(self):
        body = fixture('article.html').replace(b'</body>', fixture('verification.html') + b'</body>')
        with self.assertRaises(ProviderResolutionError) as caught: parse_article(body)
        self.assertEqual(caught.exception.reason, 'unavailable')

    def test_wrong_shapes_json_truncation_duplicate_body_and_bad_utf8(self):
        for body in [b'{"js_content":"Text"}', b'<!doctype html><html><div id="js_content">Text',
                     b'<html><body><div id="js_content">One</div><div id="js_content">Two</div></body></html>',
                     b'<html><body><div id="js_content"></div></body></html>',
                     b'<html><body>\xff</body></html>',
                     b'<html><body><div id="js_content"><script>text</script></div></body></html>']:
            with self.subTest(body=body), self.assertRaises(ProviderResolutionError) as caught:
                parse_article(body)
            self.assertEqual(caught.exception.reason, 'unavailable')

    def test_unknown_image_mime_host_and_original_media_are_omitted(self):
        html = b'''<!doctype html><html><body><div id="js_content">Text
        <img data-src="https://mmbiz.qpic.cn/a/0?wx_fmt=svg">
        <img data-src="http://mmbiz.qpic.cn/a/0?wx_fmt=png">
        <img data-src="https://other.example/a.png">
        <img data-src="https://mmbiz.qpic.cn/a/0?wx_fmt=png&wx_fmt=jpeg">
        <img data-src="data:image/png;base64,ABC">
        <iframe src="https://v.qq.com/player"></iframe><video src="https://example.org/x.mp4"></video>
        </div></body></html>'''
        page = parse_article(html)
        self.assertTrue(page.text)
        self.assertEqual(page.images, ())

    def test_conflicting_time_and_metadata_are_conservative(self):
        html = fixture('article.html').replace(b'</head>', b'<meta name="author" content="Other"></head>')
        html = html.replace(b'</script>', b'var ct = "1791331200";</script>')
        page = parse_article(html)
        self.assertIsNone(page.author)
        self.assertIsNone(page.published_at)


class WeChatHTTPTests(unittest.TestCase):
    def setUp(self):
        SCRATCH.mkdir(mode=0o700, parents=True, exist_ok=True)
        (SCRATCH / 'tmp').mkdir(mode=0o700, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH / 'tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'
        self.stage.mkdir(mode=0o700)
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                url = self.server.selected_url
                self.server.observed.append((url, self.path, self.headers.get('Host')))
                status, body, headers = owner.routes.get(url, (404, b'not found', {}))
                self.send_response(status)
                for key, value in headers.items(): self.send_header(key, value)
                if 'Content-Length' not in headers: self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError): pass
                self.close_connection = True
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.observed = []
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_http)
        self.routes = {ARTICLE_URL: (200, fixture('identity-article.html'), {'Content-Type': 'text/html'}),
                       IMAGE_URL: (200, png(), {'Content-Type': 'image/png'})}
        self.clock = lambda: NOW
        self.transport = LocalTransport(self.server)
        self.dns_calls = []
        def dns(host, port):
            self.dns_calls.append((host, port))
            return (PUBLIC_IP,)
        self.fetcher = SecureFetcher(self.stage, resolver=dns, transport=self.transport,
                                     clock=self.clock, max_bytes=4 * 1024 * 1024)
        self.binding = HostBinding('synthetic-owner', 'synthetic-wechat-task', 'current-selector')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = WeChatProvider(self.fetcher, self.locators, clock=self.clock)
        self.authority = Authority()
        self.retention = Retention(self.root / 'retained', self.authority, existing_records=KnownAbsentRecords())
        self.core = None
        self.service = LinkIntakeService(ProviderRegistry({'wechat': self.provider}), self.fetcher, self.core,
                                        self.retention, self.binding, self.locators, clock=self.clock)

    def stop_http(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def assert_no_stage(self):
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(self.service._staged, {})

    def test_native_constructor_article_resolution_and_bounded_real_byte_fetch(self):
        resolution = self.provider.resolve(ARTICLE_URL, {'owner': 'ignored-model-identity'})
        resolution.validate()
        self.assertEqual(resolution.source, 'wechat')
        self.assertEqual(resolution.source_id, 'synthetic_article')
        self.assertEqual(resolution.access, 'public')
        self.assertEqual(resolution.kind, 'web')
        self.assertEqual(resolution.canonical_url, ARTICLE_URL)
        self.assertEqual([c.mime for c in resolution.candidates], ['text/html', 'image/png', 'image/jpeg'])
        self.assertEqual((instant(resolution.expires_at) - NOW).total_seconds(), 86400)
        for candidate in resolution.candidates:
            self.assertEqual((instant(candidate.expires_at) - NOW).total_seconds(), 600)
        wire = json.dumps(resolution.to_dict())
        for key in ('sha256', 'blob_ref', 'MaterialRef', 'mmbiz.qpic.cn'):
            self.assertNotIn(key, wire)
        self.assert_no_stage()
        resolved = self.service.resolve(ARTICLE_URL)
        self.assertEqual(resolved.status, 'ok')
        receipts = self.service.fetch(resolved.result, ['article', 'image_001'])
        self.assertEqual([r.status for r in receipts], ['ok', 'ok'])
        self.assertTrue(all(r.original is None for r in receipts))
        self.assertEqual(len(list(self.stage.iterdir())), 2)
        data = [(self.stage / row['stage'].name).read_bytes() for row in self.service._staged.values()]
        self.assertEqual(data, [fixture('identity-article.html'), png()])
        self.assertEqual(self.dns_calls[-2:], [('mp.weixin.qq.com', 443), ('mmbiz.qpic.cn', 443)])

    def test_canonical_query_identity_tracking_and_credential_refusal(self):
        url = 'https://mp.weixin.qq.com/s?__biz=synthetic%3D%3D&mid=123&idx=1&sn=abcd&scene=1#wechat_redirect'
        self.assertTrue(self.provider.can_handle(url))
        canonical = 'https://mp.weixin.qq.com/s?__biz=synthetic%3D%3D&mid=123&idx=1&sn=abcd'
        self.routes[canonical] = (200, fixture('identity-article.html').replace(ARTICLE_URL.encode(),
            canonical.replace('&', '&amp;').encode()), {'Content-Type': 'text/html'})
        resolution = self.provider.resolve(url, {})
        self.assertEqual(resolution.canonical_url, canonical)
        self.assertEqual(resolution.source_id, 'synthetic==:123:1:abcd')
        self.assertEqual(self.transport.calls[-1][0], canonical)
        for url in ['https://mp.weixin.qq.com/s/a?token=synthetic', 'https://mp.weixin.qq.com/s/a?signature=synthetic',
                    'https://u:p@mp.weixin.qq.com/s/a', 'https://mp.weixin.qq.com.evil/s/a',
                    'http://mp.weixin.qq.com/s/a', 'https://mp.weixin.qq.com/mp/profile',
                    'https://mp.weixin.qq.com/s', 'https://mp.weixin.qq.com/s?__biz=x&mid=1&idx=1&sn=x&mid=2',
                    'https://mp.weixin.qq.com:444/s/a', 'https://mp.weixin.qq.com/s/a%2Fb']:
            with self.subTest(url=url): self.assertFalse(self.provider.can_handle(url))

    def test_invalid_url_unsupported_before_any_network(self):
        with self.assertRaises(ProviderResolutionError) as caught:
            self.provider.resolve('https://example.org/article', {})
        self.assertEqual(caught.exception.reason, 'unsupported')
        self.assertEqual(self.transport.calls, [])

    def test_native_constructor_requires_real_secure_fetcher_and_bound_vault(self):
        for args in [(None, self.locators), (self.fetcher, None), (object(), self.locators)]:
            with self.subTest(args=args), self.assertRaises(ValueError): WeChatProvider(*args)

    def test_deleted_verification_and_ungrounded_private_rate_through_registry_service(self):
        for name, reason in [('deleted.html', 'deleted'), ('verification.html', 'unavailable'),
                             ('unknown.html', 'unavailable'), ('unknown_private_wording.html', 'unavailable'),
                             ('unknown_rate_wording.html', 'unavailable')]:
            self.routes[ARTICLE_URL] = (200, fixture(name), {})
            with self.subTest(name=name), self.assertRaises(ProviderResolutionError) as caught:
                self.service.providers.resolve(ARTICLE_URL, {})
            self.assertEqual(caught.exception.reason, reason)
            receipt = self.service.resolve(ARTICLE_URL)
            self.assertEqual((receipt.status, receipt.reason, receipt.original), ('unavailable', reason, None))
            self.assert_no_stage()

    def test_actual_http_status_propagates_without_payload_substitution(self):
        for code, status, reason in [(401, 'needs_authorization', 'http_access_denied'),
                                    (403, 'needs_authorization', 'http_access_denied'),
                                    (404, 'unavailable', 'not_found'), (410, 'unavailable', 'not_found'),
                                    (429, 'unavailable', 'rate_limited'), (503, 'unavailable', 'http_unavailable')]:
            self.routes[ARTICLE_URL] = (code, b'synthetic body with no platform semantics', {})
            with self.subTest(code=code), self.assertRaises(FetchError) as caught:
                self.provider.resolve(ARTICLE_URL, {})
            self.assertEqual(caught.exception.http_status, code)
            with self.assertRaises(FetchError) as caught: self.service.providers.resolve(ARTICLE_URL, {})
            self.assertEqual(caught.exception.http_status, code)
            receipt = self.service.resolve(ARTICLE_URL)
            self.assertEqual((receipt.status, receipt.reason, receipt.original), (status, reason, None))
            self.assert_no_stage()

    def test_matching_actual_leaf_fallback_success_wins(self):
        class Failure:
            def can_handle(inner, url): return True
            def resolve(inner, url, ctx): raise ProviderResolutionError('private')
        self.service.providers = ProviderRegistry({'denied': Failure(), 'wechat': self.provider})
        self.assertEqual(self.service.resolve(ARTICLE_URL).status, 'ok')
        self.assert_no_stage()

    def test_conservative_conflicts_keep_unavailable(self):
        class Private:
            def can_handle(inner, url): return True
            def resolve(inner, url, ctx): raise ProviderResolutionError('private')
        self.routes[ARTICLE_URL] = (200, fixture('deleted.html'), {})
        self.service.providers = ProviderRegistry({'private': Private(), 'wechat': self.provider})
        self.assertEqual(self.service.resolve(ARTICLE_URL).reason, 'unavailable')
        self.assert_no_stage()

    def test_resolve_current_authority_denial_never_fetches(self):
        for grant in (False, None):
            self.authority.allowed = grant
            receipt = self.service.resolve(ARTICLE_URL)
            self.assertEqual(receipt.status, 'needs_authorization')
            self.assertEqual(self.transport.calls, [])
            self.assert_no_stage()
        self.authority.allowed = True
        self.assertEqual(self.service.resolve(ARTICLE_URL, {'owner': 'model'}).status, 'failed')
        self.assertEqual(self.service.resolve(ARTICLE_URL, {'credentials': 'model'}).status, 'failed')
        self.assertEqual(self.transport.calls, [])

    def test_ssrf_dns_and_redirect_policy_applies_to_pages_and_candidates(self):
        self.fetcher.resolver = lambda host, port: ('127.0.0.1',)
        with self.assertRaisesRegex(FetchError, 'unsafe_address'): self.provider.resolve(ARTICLE_URL, {})
        self.assertEqual(self.transport.calls, [])
        self.fetcher.resolver = lambda host, port: (PUBLIC_IP,)
        self.routes[ARTICLE_URL] = (302, b'', {'Location': 'https://127.0.0.1/private'})
        with self.assertRaisesRegex(FetchError, 'unsafe_address'): self.provider.resolve(ARTICLE_URL, {})
        self.assertEqual(len(self.transport.calls), 1)
        self.routes[ARTICLE_URL] = (200, fixture('article.html'), {})
        resolved = self.service.resolve(ARTICLE_URL)
        self.routes[IMAGE_URL] = (302, b'', {'Location': 'http://127.0.0.1/private'})
        failed = self.service.fetch(resolved.result, ['image_001'])[0]
        self.assertEqual((failed.status, failed.original), ('failed', None))
        self.assert_no_stage()

    def test_redirect_rechecks_every_hop_and_downgrade_refuses(self):
        landing = 'https://mp.weixin.qq.com/s/landing'
        self.routes[ARTICLE_URL] = (302, b'', {'Location': landing})
        self.routes[landing] = (200, fixture('article.html'), {})
        self.assertEqual(self.service.resolve(ARTICLE_URL).status, 'ok')
        self.assertEqual(self.dns_calls, [('mp.weixin.qq.com', 443), ('mp.weixin.qq.com', 443)])
        self.routes[ARTICLE_URL] = (302, b'', {'Location': 'http://mp.weixin.qq.com/s/landing'})
        with self.assertRaisesRegex(FetchError, 'redirect_downgrade'): self.provider.resolve(ARTICLE_URL, {})
        self.assert_no_stage()

    def test_bounded_page_limit_and_interruption_cleanup(self):
        from adapters.link_intake.providers.wechat import PAGE_LIMIT
        self.routes[ARTICLE_URL] = (200, b'x' * (PAGE_LIMIT + 1), {})
        with self.assertRaisesRegex(FetchError, 'size_limit'): self.provider.resolve(ARTICLE_URL, {})
        self.assert_no_stage()

    def test_native_article_above_two_mib_is_supported_with_bounded_limit(self):
        body = fixture('article.html').replace(b'</body>', b'<!--' + b'x'*(3*1024*1024) + b'--></body>')
        self.routes[ARTICLE_URL] = (200, body, {})
        self.assertEqual(self.service.resolve(ARTICLE_URL).status, 'ok')
        self.assert_no_stage()
        self.routes[ARTICLE_URL] = (200, fixture('article.html'), {'Content-Length': '9999'})
        with self.assertRaises(FetchError): self.provider.resolve(ARTICLE_URL, {})
        self.assert_no_stage()

    def test_optional_image_failure_preserves_available_html_original(self):
        resolved = self.service.resolve(ARTICLE_URL)
        self.routes[IMAGE_URL] = (403, b'denied', {})
        fetched = self.service.fetch(resolved.result, ['article', 'image_001'])
        self.assertEqual([r.status for r in fetched], ['ok', 'failed'])
        self.assertTrue(all(r.original is None for r in fetched))
        self.assertEqual(len(self.service._staged), 1)
        row = self.service._staged[fetched[0].result]
        self.assertEqual((self.stage / row['stage'].name).read_bytes(), fixture('identity-article.html'))

    def test_optional_locator_capacity_keeps_article_candidate(self):
        self.locators.max_entries = 1
        resolved = self.service.resolve(ARTICLE_URL)
        self.assertEqual(resolved.status, 'ok')
        self.assertEqual([c.candidate_id for c in resolved.result.candidates], ['article'])
        self.assertEqual(self.locators.resolve(resolved.result.candidates[0].locator,
                                             binding=self.binding), ARTICLE_URL)
        self.assert_no_stage()

    def test_page_download_retains_host_staging_root_identity(self):
        self.stage.rename(self.root / 'original-stage')
        self.stage.mkdir(mode=0o700)
        with self.assertRaisesRegex(FetchError, 'staging_changed'):
            self.provider.resolve(ARTICLE_URL, {})
        self.assertEqual(self.transport.calls, [])
        self.assert_no_stage()

    def test_revocation_during_resolve_prevents_resolution_release(self):
        original_open = self.transport.open
        def revoke(url, addresses):
            response = original_open(url, addresses)
            self.authority.allowed = False
            return response
        with patch.object(self.transport, 'open', side_effect=revoke):
            receipt = self.service.resolve(ARTICLE_URL)
        self.assertEqual(receipt.status, 'needs_authorization')
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assert_no_stage()

    def test_real_core_html_and_image_adoption_readback_no_material_before_verified_bytes(self):
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)}):
            core = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                              host_socket_path=self.root / 'host.sock', service_scopes={})
            core.start()
            try:
                self.service.core = CoreClient(self.root / 'host.sock')
                resolved = self.service.resolve(ARTICLE_URL)
                self.assertEqual(resolved.status, 'ok')
                self.assertIsNone(resolved.original)
                fetched = self.service.fetch(resolved.result, ['article', 'image_001'])
                for receipt, body, mime in zip(fetched, [fixture('identity-article.html'), png()], ['text/html', 'image/png']):
                    self.assertIsNone(receipt.original)
                    adopted = self.service.adopt(receipt.result)
                    self.assertEqual(adopted.status, 'ok')
                    self.assertEqual(adopted.original.sha256, hashlib.sha256(body).hexdigest())
                    self.assertEqual(adopted.original.mime, mime)
                    self.assertEqual(adopted.original.source_ref['access'], 'public')
                    self.assertEqual(adopted.original.source_ref['source'], 'wechat')
                    self.assertEqual(self.service.read(adopted.result,
                        lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()), body)
                self.assertEqual(list(self.stage.iterdir()), [])
                self.authority.allowed = False
                with self.assertRaises(AuthorizationError):
                    self.service.read(adopted.result, lambda material: b'not-released')
            finally:
                core.stop()

    def test_candidate_expiry_and_revocation_leave_no_failed_staging(self):
        resolved = self.service.resolve(ARTICLE_URL)
        calls = len(self.transport.calls)
        self.fetcher.clock = lambda: NOW + timedelta(minutes=11)
        self.locators.clock = self.fetcher.clock
        failed = self.service.fetch(resolved.result, ['article'])[0]
        self.assertEqual(failed.status, 'needs_authorization')
        self.assertEqual(len(self.transport.calls), calls)
        self.assert_no_stage()
        self.authority.allowed = False
        failed = self.service.fetch(resolved.result, ['article'])[0]
        self.assertEqual(failed.status, 'needs_authorization')
        self.assert_no_stage()


class WeChatSemanticTests(unittest.TestCase):
    # Reuse this leaf's native local HTTP harness, without inheriting/repeating
    # the earlier independent capability suite.
    stop_http = WeChatHTTPTests.stop_http
    assert_no_stage = WeChatHTTPTests.assert_no_stage

    def setUp(self):
        WeChatHTTPTests.setUp(self)

    def start_core(self):
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start()
        self.addCleanup(env.stop)
        core = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                          host_socket_path=self.root / 'host.sock', service_scopes={})
        core.start()
        self.addCleanup(core.stop)
        self.service.core = CoreClient(self.root / 'host.sock')
        rpc = patch.object(self.service.core, 'service', wraps=self.service.core.service)
        self.rpc = rpc.start()
        self.addCleanup(rpc.stop)
        retain = patch.object(self.retention, 'retain', wraps=self.retention.retain)
        self.retain = retain.start()
        self.addCleanup(retain.stop)

    def assert_no_effects(self):
        self.rpc.assert_not_called()
        self.retain.assert_not_called()
        self.assertEqual(list((self.root / 'blobs').iterdir()), [])
        self.assertEqual(list((self.root / 'retained').iterdir()), [])

    def negative_pages(self):
        return [('unknown_private_wording.html', 'unavailable'),
                ('unknown_rate_wording.html', 'unavailable'),
                ('verification.html', 'unavailable'), ('deleted.html', 'unavailable'),
                ('identity-deleted.html', 'deleted'),
                ('semantic-login.html', 'unavailable'), ('semantic-empty.html', 'unavailable'),
                ('semantic-shell.html', 'unavailable'), ('semantic-other-identity.html', 'unavailable'),
                ('semantic-malformed.html', 'unavailable'), ('semantic-truncated.html', 'unavailable'),
                ('semantic-truncated-deleted.html', 'unavailable')]

    def issued(self):
        self.routes[ARTICLE_URL] = (200, fixture('identity-article.html'), {'Content-Type': 'text/html; charset=utf-8'})
        receipt = self.service.resolve(ARTICLE_URL)
        self.assertEqual(receipt.status, 'ok')
        return receipt.result

    def test_class_declared_validator_reads_actual_stage_without_io_effects(self):
        resolution = self.issued()
        candidate = resolution.candidates[0]
        stage = self.fetcher.fetch(candidate, ARTICLE_URL)
        before = (self.stage / stage.name).read_bytes()
        descriptor = replace(stage)
        self.assertIn('validate_original', WeChatProvider.__dict__)
        with patch.object(self.fetcher, 'fetch', side_effect=AssertionError('no_refetch')), \
             patch.object(self.transport, 'open', side_effect=AssertionError('no_network')), \
             patch.object(self.fetcher, 'discard', side_effect=AssertionError('host_cleanup_only')):
            self.assertIsNone(self.provider.validate_original(resolution, candidate, stage))
        self.assertEqual(stage, descriptor)
        self.assertEqual((self.stage / stage.name).read_bytes(), before)
        self.fetcher.verify(stage)

    def test_supported_changed_article_real_core_both_boundaries_and_readback(self):
        self.start_core()
        resolution = self.issued()
        changed = fixture('identity-article.html').replace('这是合成的正文。'.encode(), '正文已经更新。'.encode())
        self.routes[ARTICLE_URL] = (200, changed, {'Content-Type': 'text/html; charset=utf-8'})
        method = WeChatProvider.validate_original
        with patch.object(WeChatProvider, 'validate_original', autospec=True, side_effect=method) as validator:
            fetched = self.service.fetch(resolution, ['article'])[0]
            self.assertEqual(fetched.status, 'ok')
            self.assertIsNone(fetched.original)
            adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status, 'ok')
            self.assertEqual(validator.call_count, 2)
            self.assertEqual(validator.call_args_list[0].args[1:3], (resolution, resolution.candidates[0]))
        self.rpc.assert_called_once()
        self.retain.assert_called_once()
        self.assertEqual(adopted.original.mime, 'text/html')
        self.assertEqual(adopted.original.source_ref['access'], 'public')
        self.assertEqual(adopted.original.source_ref['url'], ARTICLE_URL)
        self.assertEqual(self.service.read(adopted.result,
            lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()), changed)
        self.assertEqual(len(self.transport.calls), 2)  # resolve + candidate; no parser refetch.
        self.assertEqual(list(self.stage.iterdir()), [])
        self.authority.allowed = False
        with self.assertRaises(AuthorizationError):
            self.service.read(adopted.result, lambda material: b'not_released')

    def test_http200_refetched_negatives_refuse_before_token_rpc_retention(self):
        self.start_core()
        for name, reason in self.negative_pages():
            with self.subTest(name=name):
                resolution = self.issued()
                self.routes[ARTICLE_URL] = (200, fixture(name), {'Content-Type': 'text/html; charset=utf-8'})
                receipt = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', reason))
                self.assertIsNone(receipt.result)
                self.assertIsNone(receipt.original)
                self.assert_no_stage()
                self.assert_no_effects()

    def test_actual_pre_adopt_final_stage_negatives_refuse_before_rpc(self):
        self.start_core()
        for name, reason in self.negative_pages():
            with self.subTest(name=name):
                resolution = self.issued()
                fetched = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual(fetched.status, 'ok')
                entry = self.service._staged[fetched.result]
                # Trusted fixture host supplies another genuinely fetched, verified
                # final descriptor. This is not inspected-byte equality, forged
                # hashes, or a product parser mutating/deleting its stage.
                self.routes[ARTICLE_URL] = (200, fixture(name), {'Content-Type': 'text/html; charset=utf-8'})
                final = self.fetcher.fetch(entry['candidate'], ARTICLE_URL)
                self.fetcher.discard(entry['stage'])
                entry['stage'] = final
                before = len(self.transport.calls)
                receipt = self.service.adopt(fetched.result)
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', reason))
                self.assertIsNone(receipt.result)
                self.assertIsNone(receipt.original)
                self.assertEqual(len(self.transport.calls), before)
                self.assert_no_stage()
                self.assert_no_effects()

    def test_parser_rejects_malformed_and_truncated_whole_message(self):
        for name in ('semantic-malformed.html', 'semantic-truncated.html', 'semantic-truncated-deleted.html'):
            with self.subTest(name=name), self.assertRaises(ProviderResolutionError) as caught:
                parse_article(fixture(name))
            self.assertIs(type(caught.exception), ProviderResolutionError)
            self.assertEqual(caught.exception.reason, 'unavailable')

    def test_canonical_identity_conflicts_never_become_private_or_deleted(self):
        resolution = self.issued()
        candidate = resolution.candidates[0]
        stage = self.fetcher.fetch(candidate, ARTICLE_URL)
        for corrupted in (replace(resolution, source='other'), replace(resolution, source_id='other'),
                          replace(resolution, canonical_url='https://mp.weixin.qq.com/s/other')):
            with self.subTest(identity=corrupted.source_id), self.assertRaises(ProviderResolutionError) as caught:
                self.provider.validate_original(corrupted, candidate, stage)
            self.assertEqual(caught.exception.reason, 'unavailable')
        self.routes[ARTICLE_URL] = (200, fixture('semantic-other-identity.html'), {'Content-Type': 'text/html'})
        final = self.fetcher.fetch(candidate, ARTICLE_URL)
        with self.assertRaises(ProviderResolutionError) as caught:
            self.provider.validate_original(resolution, candidate, final)
        self.assertEqual(caught.exception.reason, 'unavailable')

    def test_header_and_json_refetch_evidence_allows_earlier_fetch_refusal(self):
        self.start_core()
        cases = [(b'{"error":"synthetic"}', 'application/json'),
                 (b'{"error":"synthetic"}', 'text/html'),
                 (fixture('article.html'), 'application/json'), (b'not html', 'text/plain')]
        for body, media_type in cases:
            with self.subTest(media_type=media_type, body=body[:20]):
                resolution = self.issued()
                self.routes[ARTICLE_URL] = (200, body, {'Content-Type': media_type})
                fetched = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual(fetched.status, 'failed')
                self.assertEqual(fetched.reason, 'representation_mismatch')
                self.assertIsNone(fetched.original)
                self.assert_no_stage()
                self.assert_no_effects()

    def test_current_authority_after_real_parser_at_both_boundaries(self):
        self.start_core()
        resolution = self.issued()
        method = WeChatProvider.validate_original
        def revoke(provider, *args):
            result = method(provider, *args)
            self.authority.allowed = False
            return result
        with patch.object(WeChatProvider, 'validate_original', revoke):
            refused = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual(refused.status, 'needs_authorization')
        self.assert_no_stage()
        self.assert_no_effects()
        self.authority.allowed = True
        fetched = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual(fetched.status, 'ok')
        with patch.object(WeChatProvider, 'validate_original', revoke):
            refused = self.service.adopt(fetched.result)
        self.assertEqual(refused.status, 'needs_authorization')
        self.assertIsNone(refused.original)
        self.assert_no_effects()
        self.assertIn(fetched.result, self.service._staged)  # Valid stage preserved for authorized retry.
        self.fetcher.verify(self.service._staged[fetched.result]['stage'])

    def test_optional_image_survives_semantic_html_refusal(self):
        self.start_core()
        resolution = self.issued()
        self.routes[ARTICLE_URL] = (200, fixture('semantic-shell.html'), {'Content-Type': 'text/html'})
        html, image = self.service.fetch(resolution, ['article', 'image_001'])
        self.assertEqual((html.status, html.reason), ('unavailable', 'unavailable'))
        self.assertEqual(image.status, 'ok')
        self.assert_no_effects()
        adopted = self.service.adopt(image.result)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(adopted.original.mime, 'image/png')
        self.assertEqual(self.service.read(adopted.result,
            lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()), png())
        self.assertEqual(self.service._staged[image.result]['state'], 'adopted')

    def test_matching_and_conflicting_canonical_declarations(self):
        resolution = self.issued()
        candidate = resolution.candidates[0]
        for marker in (b'<meta property="og:url" content="' + ARTICLE_URL.encode() + b'">',
                       b'<link rel="canonical" href="' + ARTICLE_URL.encode() + b'">'):
            body = fixture('article.html').replace(b'</head>', marker + b'</head>')
            self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
            stage = self.fetcher.fetch(candidate, ARTICLE_URL)
            self.assertIsNone(self.provider.validate_original(resolution, candidate, stage))
        marker = (b'<link rel="canonical" href="' + ARTICLE_URL.encode() + b'">'
                  b'<meta property="og:url" content="https://mp.weixin.qq.com/s/other">')
        self.routes[ARTICLE_URL] = (200, fixture('article.html').replace(b'</head>', marker + b'</head>'),
                                   {'Content-Type': 'text/html'})
        stage = self.fetcher.fetch(candidate, ARTICLE_URL)
        with self.assertRaises(ProviderResolutionError) as caught:
            self.provider.validate_original(resolution, candidate, stage)
        self.assertEqual(caught.exception.reason, 'unavailable')

    def test_trusted_identity_conflict_precedes_deleted_payload_category(self):
        resolution = self.issued()
        candidate = resolution.candidates[0]
        self.routes[ARTICLE_URL] = (200, fixture('deleted.html'), {'Content-Type': 'text/html'})
        stage = self.fetcher.fetch(candidate, ARTICLE_URL)
        with self.assertRaises(ProviderResolutionError) as caught:
            self.provider.validate_original(replace(resolution, source_id='other'), candidate, stage)
        self.assertEqual(caught.exception.reason, 'unavailable')
        self.fetcher.verify(stage)

    def test_actual_refetched_page_limit_refusal_is_readonly_and_host_cleans(self):
        self.start_core()
        resolution = self.issued()
        from adapters.link_intake.providers.wechat import PAGE_LIMIT
        self.fetcher.max_bytes = PAGE_LIMIT + 1024
        body = b'<!doctype html><html><body><div id="js_content">' + b'x' * PAGE_LIMIT + b'</div></body></html>'
        self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
        receipt = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assertIsNone(receipt.original)
        self.assert_no_stage()
        self.assert_no_effects()

    def test_other_canonical_message_cannot_claim_requested_article_deleted(self):
        self.start_core()
        for claim, reason in [('https://mp.weixin.qq.com/s/other', 'unavailable'), (ARTICLE_URL, 'deleted')]:
            with self.subTest(claim=claim):
                resolution = self.issued()
                body = fixture('deleted.html').replace(b'<head>',
                    b'<head><meta property="og:url" content="' + claim.encode() + b'">')
                self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
                receipt = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', reason))
                self.assert_no_stage()
                self.assert_no_effects()
                # The same proved/conflicting message category at pre-RPC,
                # supplied as actual verified bytes by the trusted fixture host.
                resolution = self.issued()
                fetched = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual(fetched.status, 'ok')
                self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
                entry = self.service._staged[fetched.result]
                final = self.fetcher.fetch(entry['candidate'], ARTICLE_URL)
                self.fetcher.discard(entry['stage'])
                entry['stage'] = final
                receipt = self.service.adopt(fetched.result)
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', reason))
                self.assertIsNone(receipt.original)
                self.assert_no_stage()
                self.assert_no_effects()


class WeChatIdentityTests(unittest.TestCase):
    """P0 delta only: explicit final HEAD identity, never initial URL proof."""
    setUp = WeChatSemanticTests.setUp
    stop_http = WeChatHTTPTests.stop_http
    assert_no_stage = WeChatHTTPTests.assert_no_stage
    start_core = WeChatSemanticTests.start_core
    assert_no_effects = WeChatSemanticTests.assert_no_effects
    issued = WeChatSemanticTests.issued

    def final_stage(self, token):
        entry = self.service._staged[token]
        final = self.fetcher.fetch(entry['candidate'], ARTICLE_URL)
        self.fetcher.discard(entry['stage'])  # Trusted synthetic host cleanup only.
        entry['stage'] = final

    def assert_identity_refusal(self, receipt):
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assert_no_stage()
        self.assert_no_effects()

    def test_original_missing_claim_refuses_fetch_even_if_resolve_inspects(self):
        self.start_core()
        self.routes[ARTICLE_URL] = (200, fixture('article.html'), {'Content-Type': 'text/html'})
        resolved = self.service.resolve(ARTICLE_URL)
        self.assertEqual(resolved.status, 'ok')  # Inspection is not adoption proof.
        receipt = self.service.fetch(resolved.result, ['article'])[0]
        self.assert_identity_refusal(receipt)

    def test_original_missing_claim_refuses_actual_pre_rpc_stage(self):
        self.start_core()
        resolution = self.issued()
        fetched = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.routes[ARTICLE_URL] = (200, fixture('article.html'), {'Content-Type': 'text/html'})
        self.final_stage(fetched.result)
        before = len(self.transport.calls)
        receipt = self.service.adopt(fetched.result)
        self.assert_identity_refusal(receipt)
        self.assertEqual(len(self.transport.calls), before)

    def redirect_to_unclaimed_other(self):
        other = 'https://mp.weixin.qq.com/s/other_article'
        body = fixture('article.html').replace('这是合成的正文。'.encode(), '另一个文章的正文。'.encode())
        self.routes[ARTICLE_URL] = (302, b'', {'Location': other})
        self.routes[other] = (200, body, {'Content-Type': 'text/html; charset=utf-8'})
        return other

    def test_real_redirect_other_unclaimed_article_refuses_fetch(self):
        self.start_core()
        resolution = self.issued()
        other = self.redirect_to_unclaimed_other()
        before = len(self.transport.calls)
        receipt = self.service.fetch(resolution, ['article'])[0]
        self.assert_identity_refusal(receipt)
        self.assertEqual([row[0] for row in self.transport.calls[before:]], [ARTICLE_URL, other])

    def test_real_redirect_other_unclaimed_article_refuses_pre_rpc(self):
        self.start_core()
        resolution = self.issued()
        fetched = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual(fetched.status, 'ok')
        other = self.redirect_to_unclaimed_other()
        before = len(self.transport.calls)
        self.final_stage(fetched.result)
        self.assertEqual([row[0] for row in self.transport.calls[before:]], [ARTICLE_URL, other])
        before = len(self.transport.calls)
        receipt = self.service.adopt(fetched.result)
        self.assert_identity_refusal(receipt)
        self.assertEqual(len(self.transport.calls), before)

    def claim_cases(self):
        good = b'<meta property="og:url" content="' + ARTICLE_URL.encode() + b'">'
        wrong = b'<link rel="canonical" href="https://mp.weixin.qq.com/s/other">'
        alias = b'<meta property="og:url" content="https://mp.weixin.qq.com/s?__biz=synthetic%3D%3D&amp;mid=123&amp;idx=1&amp;sn=abcd">'
        for name, marker in [('empty', b'<meta property="og:url" content="">'),
                             ('missing-value', b'<link rel="canonical">'),
                             ('malformed', b'<meta property="og:url" content="not-a-url">'),
                             ('credential-claim', b'<meta property="og:url" content="https://mp.weixin.qq.com/s/synthetic_article?token=synthetic">'),
                             ('conflicting', good + wrong), ('other-article', wrong),
                             ('one-good-one-empty', good + b'<meta property="og:url" content="">'),
                             ('unprovable-short-full-alias', alias)]:
            yield name, fixture('article.html').replace(b'</head>', marker + b'</head>')
        # These are content/echo, not recognized actual HEAD identity claims.
        yield 'body-echo', fixture('article.html').replace(b'</body>', good + b'</body>')

    def test_empty_malformed_conflicting_alias_and_body_echo_refuse_fetch(self):
        self.start_core()
        for name, body in self.claim_cases():
            with self.subTest(name=name):
                resolution = self.issued()
                self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
                receipt = self.service.fetch(resolution, ['article'])[0]
                self.assert_identity_refusal(receipt)

    def test_empty_malformed_conflicting_alias_and_body_echo_refuse_pre_rpc(self):
        self.start_core()
        for name, body in self.claim_cases():
            with self.subTest(name=name):
                resolution = self.issued()
                fetched = self.service.fetch(resolution, ['article'])[0]
                self.assertEqual(fetched.status, 'ok')
                self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html'})
                self.final_stage(fetched.result)
                before = len(self.transport.calls)
                receipt = self.service.adopt(fetched.result)
                self.assert_identity_refusal(receipt)
                self.assertEqual(len(self.transport.calls), before)

    def test_missing_identity_blocks_deleted_category_at_both_boundaries(self):
        self.start_core()
        resolution = self.issued()
        self.routes[ARTICLE_URL] = (200, fixture('deleted.html'), {'Content-Type': 'text/html'})
        receipt = self.service.fetch(resolution, ['article'])[0]
        self.assert_identity_refusal(receipt)
        resolution = self.issued()
        fetched = self.service.fetch(resolution, ['article'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.routes[ARTICLE_URL] = (200, fixture('deleted.html'), {'Content-Type': 'text/html'})
        self.final_stage(fetched.result)
        self.assert_identity_refusal(self.service.adopt(fetched.result))

    def test_all_matching_claims_normalize_changed_body_core_adopt_readback(self):
        self.start_core()
        resolution = self.issued()
        marker = b'<link rel="canonical" href="' + ARTICLE_URL.encode() + b'?scene=7#wechat_redirect">'
        body = fixture('identity-article.html').replace(b'</head>', marker + b'</head>')
        body = body.replace('这是合成的正文。'.encode(), '仍是同一声明身份，正文已更新。'.encode())
        self.routes[ARTICLE_URL] = (200, body, {'Content-Type': 'text/html; charset=utf-8'})
        method = WeChatProvider.validate_original
        with patch.object(WeChatProvider, 'validate_original', autospec=True, side_effect=method) as validator:
            fetched = self.service.fetch(resolution, ['article'])[0]
            self.assertEqual(fetched.status, 'ok')
            self.assertIsNone(fetched.original)
            adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status, 'ok')
            self.assertEqual(validator.call_count, 2)
        self.rpc.assert_called_once()
        self.retain.assert_called_once()
        self.assertEqual(adopted.original.source_ref['url'], ARTICLE_URL)
        self.assertEqual(adopted.original.mime, 'text/html')
        self.assertEqual(self.service.read(adopted.result,
            lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()), body)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(list(self.stage.iterdir()), [])


if __name__ == '__main__': unittest.main()
