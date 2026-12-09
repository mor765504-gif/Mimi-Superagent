"""Synthetic HTTP evidence for the native leaf; no live TikTok acceptance."""
from datetime import datetime, timedelta, timezone
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zlib

from adapters.link_intake.contracts import LinkResolution
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.tiktok import TikTokProvider
from adapters.link_intake.retention import AuthorizationError, HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer

SCRATCH = Path(tempfile.gettempdir())
FIXTURE = Path(__file__).parent / 'fixtures/tiktok/public.html'
URL = 'https://www.tiktok.com/@synthetic_creator/video/6718335390845095173'
SHORT = 'https://vm.tiktok.com/Synthetic/'
NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
PNG = (FIXTURE.parent / 'cover.png').read_bytes()
# Intentionally NOT playable video. Only byte transport and invalid-MIME evidence.
INVALID_VIDEO = b'synthetic transport bytes, not an MP4'


def page(*, status=0, change=None):
    html = FIXTURE.read_text()
    start = html.index('>{"__DEFAULT_SCOPE__') + 1
    end = html.index('</script>', start)
    state = json.loads(html[start:end])
    detail = state['__DEFAULT_SCOPE__']['webapp.video-detail']
    detail['statusCode'] = status
    if change:
        change(detail['itemInfo']['itemStruct'])
    return (html[:start] + json.dumps(state) + html[end:]).encode()


class LocalTransport:
    """Privileged test connection injection, called AFTER real fetch policy."""
    def __init__(self, port):
        self.port = port
        self.calls = []

    def open(self, url, addresses):
        assert addresses == ('93.184.216.34',)
        host = urlsplit(url).hostname
        assert host in ('www.tiktok.com', 'tiktok.com', 'vm.tiktok.com',
                        'vt.tiktok.com', 'media.example.org')
        self.calls.append((url, addresses))
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        parsed = urlsplit(url)
        target = parsed.path + ('?' + parsed.query if parsed.query else '')
        connection.request('GET', target, headers={'Host': host})
        response = connection.getresponse()

        class Response:
            status = response.status
            headers = {k.lower(): v for k, v in response.getheaders()}

            def read(self, size):
                return response.read(size)

            def close(self):
                response.close()
                connection.close()

        return Response()


class Authority:
    allowed = True

    def authorize(self, selector, **kwargs):
        return self.allowed


class KnownAbsence:
    def find(self, material, binding):
        return None

    def resolve(self, opaque, binding):
        return None


class NoCore:
    def service(self, *args):
        raise AssertionError('no Core call before explicit adoption')


class TikTokTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 's'
        self.stage.mkdir(mode=0o700)
        self.now = NOW
        self.clock = lambda: self.now
        self.routes = {
            ('www.tiktok.com', urlsplit(URL).path): (200, {}, page()),
            ('vm.tiktok.com', '/Synthetic/'): (302, {'Location': URL}, b''),
            ('media.example.org', '/cover.png'): (200, {}, PNG),
            ('media.example.org', '/video.mp4'): (200, {}, INVALID_VIDEO),
        }
        routes = self.routes

        class Handler(BaseHTTPRequestHandler):
            def do_GET(inner):
                status, headers, body = routes.get(
                    (inner.headers['Host'], urlsplit(inner.path).path), (404, {}, b'absent'))
                inner.send_response(status)
                for key, value in headers.items():
                    inner.send_header(key, value)
                if 'Content-Length' not in headers:
                    inner.send_header('Content-Length', str(len(body)))
                inner.end_headers()
                inner.wfile.write(body)

            def log_message(inner, *args):
                pass

        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        thread.start()

        def close_http():
            self.http.shutdown()
            self.http.server_close()
            thread.join()

        self.addCleanup(close_http)
        self.transport = LocalTransport(self.http.server_address[1])
        self.fetcher = SecureFetcher(self.stage, resolver=lambda h, p: ('93.184.216.34',),
                                     transport=self.transport, clock=self.clock, max_bytes=4096)
        self.binding = HostBinding('synthetic-owner', 'synthetic-task', 'synthetic-current')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = TikTokProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        self.authority = Authority()
        self.retention = Retention(self.root / 'r', self.authority, existing_records=KnownAbsence())
        self.service = LinkIntakeService(ProviderRegistry({'tiktok': self.provider}), self.fetcher,
                                       NoCore(), self.retention, self.binding, self.locators,
                                       clock=self.clock)

    def set_page(self, body):
        self.routes[('www.tiktok.com', urlsplit(URL).path)] = (200, {}, body)

    def resolve(self):
        receipt = self.service.resolve(URL)
        self.assertEqual((receipt.status, receipt.reason), ('ok', None))
        return LinkResolution.from_dict(receipt.to_dict()['result'])

    def test_native_requires_real_host_dependencies(self):
        with self.assertRaises(TypeError):
            TikTokProvider()
        with self.assertRaises((TypeError, ValueError)):
            TikTokProvider(fetcher=None, locators=self.locators)

    def test_cover_fixture_is_valid_png_not_only_a_magic_header(self):
        self.assertEqual(PNG[:8], b'\x89PNG\r\n\x1a\n')
        offset = 8
        chunks = []
        while offset < len(PNG):
            size = struct.unpack('!I', PNG[offset:offset + 4])[0]
            kind = PNG[offset + 4:offset + 8]
            data = PNG[offset + 8:offset + 8 + size]
            crc = struct.unpack('!I', PNG[offset + 8 + size:offset + 12 + size])[0]
            self.assertEqual(crc, zlib.crc32(kind + data))
            chunks.append((kind, data))
            offset += size + 12
        self.assertEqual(offset, len(PNG))
        self.assertEqual([kind for kind, data in chunks], [b'IHDR', b'IDAT', b'IEND'])
        self.assertEqual(struct.unpack('!IIBBBBB', chunks[0][1]), (1, 1, 8, 6, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[1][1]), b'\x00\xff\x00\x00\xff')

    def test_matches_only_standard_and_short_urls(self):
        for url in (URL, URL + '?lang=en', SHORT, SHORT.replace('vm.', 'vt.')):
            self.assertTrue(self.provider.can_handle(url), url)
        for url in ('https://www.douyin.com/video/123', 'https://evil.tiktok.com/@a/video/1',
                    'https://www.tiktok.com/@a', 'https://www.tiktok.com/@a/photo/123',
                    'https://www.tiktok.com/login', URL + '?token=secret',
                    URL.replace('www.tiktok.com', 'www.tiktok.com.evil.org'), URL + '#fragment',
                    URL.replace('https:', 'http:'), 'not a URL'):
            self.assertFalse(self.provider.can_handle(url), url)

    def test_page_leaf_registry_service_opaque_candidates_and_ttl(self):
        resolution = self.resolve()
        self.assertEqual((resolution.source, resolution.source_id, resolution.canonical_url),
                         ('tiktok', '6718335390845095173', URL))
        self.assertEqual((resolution.title, resolution.author, resolution.access),
                         ('Synthetic TikTok caption', 'Synthetic Creator', 'public'))
        self.assertEqual(resolution.expires_at, (NOW + timedelta(hours=24)).isoformat())
        candidates = {c.candidate_id: c for c in resolution.candidates}
        self.assertEqual(set(candidates), {'video', 'cover'})
        self.assertEqual(candidates['video'].mime, 'video/mp4')
        self.assertEqual(candidates['cover'].mime, 'image/png')
        self.assertEqual(candidates['video'].expires_at, (NOW + timedelta(minutes=15)).isoformat())
        self.assertEqual(candidates['cover'].expires_at, (NOW + timedelta(hours=1)).isoformat())
        serialized = json.dumps(resolution.to_dict())
        for forbidden in ('media.example.org', 'x-expires', 'sha256', 'blob_ref', 'MaterialRef'):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_short_redirect_and_canonical_identity_recheck(self):
        receipt = self.service.resolve(SHORT)
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.to_dict()['result']['canonical_url'], URL)
        self.assertEqual([url for url, _ in self.transport.calls], [SHORT, URL, URL])
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_short_mismatched_canonical_recheck_refuses(self):
        self.routes[('vm.tiktok.com', '/Synthetic/')] = (200, {}, page())
        self.set_page(page(change=lambda item: item.update(id='999')))
        self.assertEqual(self.service.resolve(SHORT).status, 'unavailable')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_grounded_private_payloads_exact_class_and_service(self):
        for status in (10216, 10222):
            self.set_page((FIXTURE.parent / 'private.html').read_bytes().replace(b'10216', str(status).encode()))
            with self.assertRaises(ProviderResolutionError) as raised:
                self.provider.resolve(URL, {})
            self.assertIs(type(raised.exception), ProviderResolutionError)
            self.assertEqual(raised.exception.reason, 'private')
            self.assertEqual(str(raised.exception), 'provider_resolution_failed')
            receipt = self.service.resolve(URL)
            self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'private'))
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_unknown_payload_semantics_never_guess_deleted_rate_or_private(self):
        for status in (10204, 10201, 429, 404, 999999, True, '0', None):
            self.set_page(page(status=status))
            receipt = self.service.resolve(URL)
            self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_observed_http_errors_propagate_and_map_without_payload_invention(self):
        for fixture in json.loads((FIXTURE.parent / 'http_failures.json').read_text()):
            status = fixture['http_status']
            expected = (fixture['expected_status'], fixture['expected_reason'])
            self.routes[('www.tiktok.com', urlsplit(URL).path)] = (status, {}, b'not JSON')
            with self.assertRaises(FetchError) as raised:
                self.provider.resolve(URL, {})
            self.assertEqual(raised.exception.http_status, status)
            receipt = self.service.resolve(URL)
            self.assertEqual((receipt.status, receipt.reason), expected)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_http200_unknown_fixture_and_unsupported_alone_are_not_success(self):
        self.set_page((FIXTURE.parent / 'unknown.html').read_bytes())
        self.assertEqual(self.service.resolve(URL).reason, 'unavailable')
        with self.assertRaises(ProviderResolutionError) as raised:
            self.provider.resolve('https://www.douyin.com/video/123', {})
        self.assertEqual(raised.exception.reason, 'unsupported')
        self.assertEqual(self.service.resolve('https://www.douyin.com/video/123').status, 'failed')

    def test_every_hop_dns_and_candidate_redirects_are_checked(self):
        resolved = []
        def resolver(host, port):
            resolved.append(host)
            return ('10.0.0.1',) if host == 'media.example.org' else ('93.184.216.34',)
        self.fetcher.resolver = resolver
        self.routes[('vm.tiktok.com', '/Synthetic/')] = (302, {'Location': 'https://media.example.org/redirect'}, b'')
        self.assertEqual(self.service.resolve(SHORT).status, 'failed')
        self.assertEqual(resolved, ['vm.tiktok.com', 'media.example.org'])
        self.assertEqual(len(self.transport.calls), 1)
        self.fetcher.resolver = lambda h, p: ('93.184.216.34',)
        resolution = self.resolve()
        self.routes[('media.example.org', '/cover.png')] = (302, {'Location': 'https://169.254.169.254/x'}, b'')
        before = len(self.transport.calls)
        self.assertEqual(self.service.fetch(resolution, ['cover'])[0].reason, 'unsafe_address')
        self.assertEqual(len(self.transport.calls), before + 1)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_candidate_byte_cap_and_bad_mime_have_no_material(self):
        resolution = self.resolve()
        self.routes[('media.example.org', '/cover.png')] = (200, {}, b'x' * 4097)
        receipt = self.service.fetch(resolution, ['cover'])[0]
        self.assertEqual((receipt.status, receipt.reason), ('failed', 'size_limit'))
        self.assertIsNone(receipt.original)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_unknown_malformed_missing_and_douyin_shapes_unavailable(self):
        for body in (b'<html>login or cookie challenge</html>', b'{"aweme_detail":{}}',
                     b'<script id="SIGI_STATE">{}</script>',
                     b'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{bad}</script>',
                     b'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{"__DEFAULT_SCOPE__":{}}</script>'):
            self.set_page(body)
            self.assertEqual(self.service.resolve(URL).reason, 'unavailable')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_duplicate_state_or_json_keys_refuse(self):
        html = page()
        for body in (html + html, html.replace(b'"statusCode": 0', b'"statusCode": 0, "statusCode": 10216')):
            self.set_page(body)
            self.assertEqual(self.service.resolve(URL).reason, 'unavailable')

    def test_identity_mismatch_and_no_candidates_refuse(self):
        for change in (lambda item: item.update(id='999'),
                       lambda item: item['author'].update(uniqueId='different'),
                       lambda item: item.update(video={}),
                       lambda item: item.update(video={'cover': 'https://media.example.org/unknown.image'})):
            self.set_page(page(change=change))
            self.assertEqual(self.service.resolve(URL).status, 'unavailable')

    def test_optional_bad_cover_preserves_video_and_cover_only_is_honest(self):
        self.set_page(page(change=lambda item: item['video'].update(cover='not a URL')))
        self.assertEqual([c.candidate_id for c in self.resolve().candidates], ['video'])
        self.set_page(page(change=lambda item: item['video'].pop('playAddr')))
        resolution = self.resolve()
        self.assertEqual([c.kind for c in resolution.candidates], ['image'])
        self.assertEqual(resolution.kind, 'video')  # source kind, not playable-byte evidence

    def test_src_list_play_addr_and_download_fallback(self):
        self.set_page(page(change=lambda item: item['video'].update(
            playAddr=[{'src': 'https://media.example.org/video.mp4'}])))
        self.assertEqual(self.resolve().candidates[0].mime, 'video/mp4')
        def fallback(item):
            item['video'].pop('playAddr')
            item['video']['downloadAddr'] = 'https://media.example.org/video.mp4'
        self.set_page(page(change=fallback))
        self.assertEqual(self.resolve().candidates[0].mime, 'video/mp4')

    def test_expired_candidates_and_unsupported_cover_not_relabelled(self):
        def expired(item):
            item['video']['playAddr'] = 'https://media.example.org/video.mp4?expires=1'
            item['video']['cover'] = 'https://media.example.org/cover.json'
        self.set_page(page(change=expired))
        self.assertEqual(self.service.resolve(URL).status, 'unavailable')
        self.assertEqual(len(self.transport.calls), 1)

    def test_ssrf_page_redirect_and_candidate_use_same_policy(self):
        self.routes[('vm.tiktok.com', '/Synthetic/')] = (302, {'Location': 'https://127.0.0.1/private'}, b'')
        self.assertEqual(self.service.resolve(SHORT).status, 'failed')
        self.assertEqual(len(self.transport.calls), 1)
        self.set_page(page(change=lambda item: item['video'].update(cover='https://127.0.0.1/x.png')))
        resolution = self.resolve()
        before = len(self.transport.calls)
        receipt = self.service.fetch(resolution, ['cover'])[0]
        self.assertEqual((receipt.status, receipt.reason), ('failed', 'unsafe_address'))
        self.assertEqual(len(self.transport.calls), before)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_dns_all_addresses_checked_before_page_transport(self):
        self.fetcher.resolver = lambda h, p: ('93.184.216.34', '10.0.0.1')
        self.assertEqual(self.service.resolve(URL).status, 'failed')
        self.assertEqual(self.transport.calls, [])

    def test_https_downgrade_refuses(self):
        self.routes[('vm.tiktok.com', '/Synthetic/')] = (302, {'Location': URL.replace('https:', 'http:')}, b'')
        self.assertEqual(self.service.resolve(SHORT).status, 'failed')
        self.assertEqual(len(self.transport.calls), 1)

    def test_page_byte_limit_and_partial_cleanup(self):
        self.set_page(b'x' * 4097)
        self.assertEqual(self.service.resolve(URL).status, 'failed')
        self.assertEqual(list(self.stage.iterdir()), [])
        self.routes[('www.tiktok.com', urlsplit(URL).path)] = (200, {'Content-Length': '999'}, b'short')
        self.assertEqual(self.service.resolve(URL).status, 'failed')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_current_authority_before_resolve_and_fetch(self):
        self.authority.allowed = False
        self.assertEqual(self.service.resolve(URL).status, 'needs_authorization')
        self.assertEqual(self.transport.calls, [])
        self.authority.allowed = True
        resolution = self.resolve()
        self.authority.allowed = False
        self.assertEqual(self.service.fetch(resolution, ['cover'])[0].status, 'needs_authorization')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_host_context_and_model_options_cannot_supply_credentials_or_owner(self):
        self.assertEqual(self.service.resolve(URL, {'owner': 'model', 'cookie': 'x'}).status, 'failed')
        resolution = self.provider.resolve(URL, {'owner': 'ignored', 'credentials': 'ignored'})
        self.assertEqual(resolution.access, 'public')
        self.assertNotIn('ignored', json.dumps(resolution.to_dict()))

    def test_candidate_fetch_bytes_and_optional_failure_preserves_cover(self):
        resolution = self.resolve()
        self.routes[('media.example.org', '/video.mp4')] = (403, {}, b'blocked')
        video, cover = self.service.fetch(resolution, ['video', 'cover'])
        self.assertEqual(video.status, 'needs_authorization')
        self.assertEqual(video.reason, 'http_access_denied')
        self.assertIsNone(video.original)
        self.assertEqual(cover.status, 'ok')
        self.assertIsNone(cover.original)
        self.assertEqual(len(list(self.stage.iterdir())), 1)

    def test_native_core_cover_adopt_read_revocation_and_invalid_video_rejection(self):
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)}):
            server = CoreServer(self.root / 'd', self.root / 'b', self.root / 'p',
                                host_socket_path=self.root / 'h', service_scopes={})
            server.start()
            self.addCleanup(server.stop)
            self.service.core = CoreClient(self.root / 'h')
            resolution = self.resolve()
            video, cover = self.service.fetch(resolution, ['video', 'cover'])
            self.assertEqual((video.status, cover.status), ('ok', 'ok'))
            rejected = self.service.adopt(video.result)
            self.assertEqual(rejected.status, 'failed')
            self.assertIsNone(rejected.original)
            self.assertEqual(list((self.root / 'b').iterdir()), [])
            adopted = self.service.adopt(cover.result)
            self.assertEqual(adopted.status, 'ok')
            self.assertEqual(adopted.original.mime, 'image/png')
            self.assertEqual(adopted.original.source_ref['access'], 'public')
            reader = lambda material: (self.root / 'b' / material.blob_ref).read_bytes()
            self.assertEqual(self.service.read(adopted.result, reader), PNG)
            self.assertEqual(self.service.adopt(cover.result).original, adopted.original)
            self.authority.allowed = False
            with self.assertRaises(AuthorizationError):
                self.service.read(adopted.result, reader)
            self.authority.allowed = True
            self.now += timedelta(days=2)
            self.assertEqual(self.service.read(adopted.result, reader), PNG)
            self.assertEqual(self.service.derive(adopted.result, ['summary']).original, adopted.original)

    def test_link_expiry_and_host_locator_binding(self):
        resolution = self.resolve()
        cover = next(c for c in resolution.candidates if c.candidate_id == 'cover')
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(cover.locator, binding=HostBinding('other', 'task', 'selector'))
        self.now += timedelta(hours=1)
        self.assertEqual(self.service.fetch(resolution, ['cover'])[0].status, 'needs_authorization')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_registry_matching_fallback_success_and_conservative_conflict(self):
        provider = self.provider
        class Failure:
            def can_handle(inner, url):
                return True
            def resolve(inner, url, ctx):
                raise ProviderResolutionError('private')
        registry = ProviderRegistry({'first': Failure(), 'tiktok': provider})
        self.assertEqual(registry.resolve(URL, {}).source, 'tiktok')
        self.set_page(page(status=999999))
        with self.assertRaises(ProviderResolutionError) as raised:
            registry.resolve(URL, {})
        self.assertEqual(raised.exception.reason, 'unavailable')


if __name__ == '__main__':
    unittest.main()
