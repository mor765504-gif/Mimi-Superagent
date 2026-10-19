"""Actual local HTTP -> SecureFetcher -> Instagram -> registry/service boundaries."""
from dataclasses import replace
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

from adapters.link_intake.contracts import instant
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.instagram import InstagramProvider
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry

FIXTURES = Path(__file__).parent / 'fixtures' / 'instagram'
URL = 'https://www.instagram.com/p/Leaf_1/'
CDN = 'https://scontent.cdninstagram.com/'
NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)


class LocalResponse:
    def __init__(self, response, connection):
        self.response, self.connection = response, connection
        self.status = response.status
        self.headers = {k.lower(): v for k, v in response.getheaders()}
    def read(self, size):
        return self.response.read(size)
    def close(self):
        self.response.close()
        self.connection.close()


class CheckedFixtureTransport:
    """Trusted TEST port: only allowlisted checked public URLs reach loopback."""
    def __init__(self, server, routes):
        self.server, self.routes, self.calls = server, routes, []
        self.after_open = None
    def open(self, url, addresses):
        if tuple(addresses) != ('93.184.216.34',) or url not in self.routes:
            raise AssertionError('unmapped or unchecked fixture URL')
        self.calls.append((url, tuple(addresses)))
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('GET', self.routes[url], headers={'Accept-Encoding': 'identity'})
        response = LocalResponse(connection.getresponse(), connection)
        if self.after_open is not None:
            self.after_open(url)
        return response


class Authority:
    def __init__(self):
        self.allowed, self.calls = True, []
    def authorize(self, selector, **kwargs):
        self.calls.append(kwargs['action'])
        return self.allowed


class NoRecords:
    def find(self, material, binding): return None
    def resolve(self, opaque_ref, binding): return None


class InstagramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                status, body, headers = self.server.payloads[self.path]
                self.send_response(status)
                for key, value in headers.items(): self.send_header(key, value)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError): pass
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.server.payloads = {}
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='instagram-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'
        self.stage.mkdir(mode=0o700)
        self.now = NOW
        self.clock = lambda: self.now
        self.binding = HostBinding('synthetic-owner', 'synthetic-task', 'fixture-selector')
        self.authority = Authority()
        self.retention = Retention(self.root / 'retained', self.authority, existing_records=NoRecords())
        routes = {URL: '/page'}
        for name in ('original.png', 'poster.jpg', 'original.mp4', 'original.webp'):
            routes[CDN + name] = '/' + name
            self.server.payloads['/' + name] = (200, (FIXTURES / name).read_bytes(), {})
        for query in ('oe=00000001', 'oe=' + format(int((NOW + timedelta(minutes=10)).timestamp()), 'x')):
            routes[CDN + 'original.png?' + query] = '/original.png'
        self.transport = CheckedFixtureTransport(self.server, routes)
        self.dns_calls = []
        def dns(host, port):
            self.dns_calls.append((host, port))
            return ('93.184.216.34',)
        self.fetcher = SecureFetcher(self.stage, resolver=dns, transport=self.transport, clock=self.clock)
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = InstagramProvider(self.fetcher, self.locators, clock=self.clock)
        self.page('public.html')
    def page(self, name, status=200):
        self.server.payloads['/page'] = (status, (FIXTURES / name).read_bytes(), {'Content-Type': 'text/html'})
    def service(self, providers=None, core=None):
        return LinkIntakeService(ProviderRegistry(providers or {'instagram': self.provider}),
                                 self.fetcher, core, self.retention, self.binding, self.locators, clock=self.clock)
    def assert_failure(self, service, expected):
        receipt = service.resolve(URL, {})
        self.assertEqual((receipt.status, receipt.reason), expected)
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertFalse(service._resolved)
        self.assertFalse(service._staged)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertNotIn('synthetic-secret', json.dumps(receipt.to_dict()))
        return receipt
    def test_literal_bool_and_offline_canonical_inputs(self):
        cases = json.loads((FIXTURES / 'canonical.json').read_text())
        for url in cases['supported']:
            with self.subTest(url=url):
                self.assertIs(self.provider.can_handle(url), True)
                canonical, source_id = self.provider.canonicalize(url)
                self.assertEqual(source_id, 'Leaf_1')
                expected = 'reel' if '/reel' in url else 'tv' if '/tv/' in url else 'p'
                self.assertEqual(canonical, 'https://www.instagram.com/' + expected + '/Leaf_1/')
        for url in cases['unsupported'] + [None, 5, {}, 'https://instagram.com/p/Leaf_1/#fragment']:
            self.assertIs(self.provider.can_handle(url), False)
        self.assertFalse(self.transport.calls)
    def test_native_construction_and_public_legacy_real_http(self):
        self.assertIsInstance(InstagramProvider(self.fetcher, self.locators), InstagramProvider)
        service = self.service()
        receipt = service.resolve(URL, {})
        self.assertEqual(receipt.status, 'ok')
        resolution = receipt.result
        self.assertEqual((resolution.source, resolution.source_id, resolution.access), ('instagram', 'Leaf_1', 'public'))
        self.assertEqual(resolution.canonical_url, URL)
        self.assertEqual(resolution.title, 'Synthetic image')
        self.assertEqual(resolution.author, 'fixture_author')
        self.assertEqual((instant(resolution.expires_at) - NOW).total_seconds(), 86400)
        self.assertEqual((instant(resolution.candidates[0].expires_at) - NOW).total_seconds(), 3600)
        self.assertIsNone(receipt.original)
        self.assertFalse(list(self.stage.iterdir()))
        encoded = json.dumps(resolution.to_dict())
        for value in ('cdninstagram', 'sha256', 'owner', 'MaterialRef', 'signature'):
            self.assertNotIn(value, encoded)
        self.assertTrue(resolution.candidates[0].locator.startswith('locator:'))
        self.assertEqual(self.dns_calls, [('www.instagram.com', 443)])
    def test_actual_http200_payload_classification_and_cleanup(self):
        expectations = {'private.html': ('needs_authorization', 'private'),
                        'deleted.html': ('unavailable', 'unavailable'),
                        'rate_limit.html': ('unavailable', 'unavailable'),
                        'unknown_access.html': ('unavailable', 'unavailable'),
                        'gated.html': ('unavailable', 'unavailable'),
                        'login.html': ('unavailable', 'unavailable'),
                        'mismatch.html': ('unavailable', 'unavailable'),
                        'malformed.html': ('unavailable', 'unavailable'),
                        'unsupported.html': ('unavailable', 'unsupported'),
                        'expired.html': ('unavailable', 'unavailable')}
        for fixture, expected in expectations.items():
            with self.subTest(fixture=fixture):
                self.page(fixture)
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertIs(type(caught.exception), ProviderResolutionError)
                self.assertEqual(caught.exception.reason, expected[1])
                self.assertEqual(str(caught.exception), 'provider_resolution_failed')
                self.assertFalse(hasattr(caught.exception, 'http_status'))
                self.assert_failure(self.service(), expected)
                self.assertFalse(self.locators._entries)
    def test_actual_http_status_and_exact_fetch_error_passthrough(self):
        expected = {401: ('needs_authorization', 'http_access_denied'), 403: ('needs_authorization', 'http_access_denied'),
                    404: ('unavailable', 'not_found'), 410: ('unavailable', 'not_found'),
                    429: ('unavailable', 'rate_limited'), 500: ('unavailable', 'http_unavailable'),
                    503: ('unavailable', 'http_unavailable')}
        for status, receipt in expected.items():
            with self.subTest(status=status):
                self.page('private.html', status)
                with self.assertRaises(FetchError) as caught:
                    self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.http_status, status)
                self.assert_failure(self.service(), receipt)
        # Capture the actual SecureFetcher error, then assert the leaf retained its identity.
        original_fetch = self.provider.page_fetcher.fetch
        observed = []
        def capture(*args):
            try: return original_fetch(*args)
            except FetchError as exc:
                observed.append(exc)
                raise
        with patch.object(self.provider.page_fetcher, 'fetch', side_effect=capture):
            with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
        self.assertIs(caught.exception, observed[0])
    def fetch_all(self, fixture):
        self.page(fixture)
        service = self.service()
        resolved = service.resolve(URL, {})
        self.assertEqual(resolved.status, 'ok')
        candidates = resolved.result.candidates
        receipts = service.fetch(resolved.result, [c.candidate_id for c in candidates])
        self.assertEqual([r.status for r in receipts], ['ok'] * len(candidates))
        for candidate, receipt in zip(candidates, receipts):
            self.assertIsNone(receipt.original)
            stage = service._staged[receipt.result]['stage']
            raw_url = self.locators.resolve(candidate.locator, binding=self.binding)
            expected = (FIXTURES / Path(urlsplit(raw_url).path).name).read_bytes()
            self.assertEqual((self.stage / stage.name).read_bytes(), expected)
            self.assertEqual(stage.sha256, hashlib.sha256(expected).hexdigest())
            self.fetcher.discard(stage)
        self.assertFalse(list(self.stage.iterdir()))
        return candidates
    def test_png_jpeg_mp4_carousel_and_modern_real_byte_streams(self):
        for fixture, mimes in [('public.html', ['image/png']), ('video.html', ['video/mp4', 'image/jpeg']),
                               ('carousel.html', ['image/png', 'video/mp4', 'image/webp', 'image/jpeg']),
                               ('webp.html', ['image/webp']),
                               ('modern.html', ['image/png', 'video/mp4', 'image/jpeg'])]:
            with self.subTest(fixture=fixture):
                candidates = self.fetch_all(fixture)
                self.assertEqual([c.mime for c in candidates], mimes)
                self.assertEqual(len({c.candidate_id for c in candidates}), len(candidates))
                # Supported images are originals; DASH/unknown nodes are not relabelled JSON/text.
                self.assertTrue(all(c.kind in ('image', 'video') for c in candidates))
    def test_optional_poster_fetch_failure_preserves_video_original(self):
        self.page('video.html')
        self.server.payloads['/poster.jpg'] = (403, b'optional refusal', {})
        service = self.service()
        resolution = service.resolve(URL, {}).result
        receipts = service.fetch(resolution, [c.candidate_id for c in resolution.candidates])
        self.assertEqual([r.status for r in receipts], ['ok', 'needs_authorization'])
        self.assertIsNone(receipts[1].original)
        stage = service._staged[receipts[0].result]['stage']
        self.assertEqual((self.stage / stage.name).read_bytes(), (FIXTURES / 'original.mp4').read_bytes())
        self.assertEqual(len(list(self.stage.iterdir())), 1)
        self.fetcher.discard(stage)
    def test_candidate_fetch_failure_leaves_no_stage_or_material(self):
        service = self.service()
        resolution = service.resolve(URL, {}).result
        self.server.payloads['/original.png'] = (429, b'refused synthetic-secret', {})
        receipt = service.fetch(resolution, [resolution.candidates[0].candidate_id])[0]
        self.assertEqual((receipt.status,receipt.reason), ('unavailable','rate_limited'))
        self.assertIsNone(receipt.original)
        self.assertFalse(service._staged)
        self.assertFalse(list(self.stage.iterdir()))
    def test_short_signed_expiry_and_host_binding(self):
        self.page('short_expiry.html')
        resolution = self.provider.resolve(URL, {})
        candidate = resolution.candidates[0]
        self.assertEqual((instant(candidate.expires_at) - NOW).total_seconds(), 600)
        self.assertNotIn('oe=', json.dumps(resolution.to_dict()))
        with self.assertRaises(PermissionError):
            self.locators.resolve(candidate.locator, binding=HostBinding('other', 'task', 'selector'))
        self.now += timedelta(minutes=10)
        with self.assertRaises(PermissionError): self.locators.resolve(candidate.locator, binding=self.binding)
    def test_authority_before_after_resolve_and_model_options(self):
        service = self.service()
        self.authority.allowed = False
        self.assert_failure(service, ('needs_authorization', 'current_authority_required'))
        self.assertFalse(self.transport.calls)
        self.authority.allowed = True
        self.transport.after_open = lambda url: setattr(self.authority, 'allowed', False)
        self.assert_failure(service, ('needs_authorization', 'current_authority_required'))
        self.assertEqual(self.authority.calls.count('resolve'), 3)
        self.transport.after_open = None
        self.authority.allowed = True
        calls = len(self.transport.calls)
        self.assertEqual(service.resolve(URL, {'owner': 'model'}).status, 'failed')
        self.assertEqual(service.resolve(URL, {'cookie': 'synthetic-secret'}).status, 'failed')
        self.assertEqual(len(self.transport.calls), calls)
    def test_authority_revocation_after_candidate_fetch_discards_bytes(self):
        service = self.service()
        resolution = service.resolve(URL, {}).result
        self.transport.after_open = lambda url: setattr(self.authority, 'allowed', False)
        receipt = service.fetch(resolution, [resolution.candidates[0].candidate_id])[0]
        self.assertEqual(receipt.status, 'needs_authorization')
        self.assertIsNone(receipt.original)
        self.assertFalse(list(self.stage.iterdir()))
    def alternate(self, fixture, source='alternate'):
        route = '/alternate'
        self.server.payloads[route] = (200, (FIXTURES / fixture).read_bytes(), {})
        transport = CheckedFixtureTransport(self.server, {URL: route})
        fetcher = SecureFetcher(self.stage, resolver=self.fetcher.resolver,
                                transport=transport, clock=self.clock)
        provider = InstagramProvider(fetcher, self.locators, clock=self.clock)
        class Alternate:
            def can_handle(self, url): return provider.can_handle(url)
            def resolve(self, url, ctx):
                return replace(provider.resolve(url, ctx), source=source)
        return Alternate()
    def test_successful_actual_leaf_fallback_wins_in_both_orders(self):
        self.page('private.html')
        alternate = self.alternate('public.html')
        for pairs in [[('instagram', self.provider), ('alternate', alternate)],
                      [('alternate', alternate), ('instagram', self.provider)]]:
            receipt = self.service(dict(pairs)).resolve(URL, {})
            self.assertEqual(receipt.status, 'ok')
            self.assertEqual(receipt.result.source, 'alternate')
            self.assertFalse(list(self.stage.iterdir()))
    def test_actual_payload_consensus_conflict_unknown_and_isolation(self):
        self.page('private.html')
        for fixture, expected in [('private.html', ('needs_authorization', 'private')),
                                  ('deleted.html', ('unavailable', 'unavailable')),
                                  ('unsupported.html', ('unavailable', 'unavailable'))]:
            alternate = self.alternate(fixture)
            for pairs in [[('instagram', self.provider), ('alternate', alternate)],
                          [('alternate', alternate), ('instagram', self.provider)]]:
                self.assert_failure(self.service(dict(pairs)), expected)
        class Unknown:
            def can_handle(self, url): return True
            def resolve(self, url, ctx): raise ValueError('private deleted synthetic-secret')
        for pairs in [[('instagram', self.provider), ('unknown', Unknown())],
                      [('unknown', Unknown()), ('instagram', self.provider)]]:
            self.assert_failure(self.service(dict(pairs)), ('unavailable', 'unavailable'))
        class Broken:
            def can_handle(self, url): raise RuntimeError('synthetic-secret')
        self.page('public.html')
        self.assertEqual(self.service({'broken': Broken(), 'instagram': self.provider}).resolve(URL, {}).status, 'ok')
    def test_actual_http_and_payload_agreement_and_disagreement(self):
        self.page('private.html')
        alternate = self.alternate('public.html')
        for status, expected in [(403, ('needs_authorization', 'http_access_denied')),
                                 (404, ('unavailable', 'unavailable')),
                                 (429, ('unavailable', 'unavailable'))]:
            self.server.payloads['/alternate'] = (status, b'failure', {})
            for pairs in [[('instagram', self.provider), ('alternate', alternate)],
                          [('alternate', alternate), ('instagram', self.provider)]]:
                self.assert_failure(self.service(dict(pairs)), expected)
    def test_every_hop_dns_ssrf_and_pinning_remain_production_policy(self):
        self.server.payloads['/page'] = (302, b'redirect', {'Location': 'https://scontent.cdninstagram.com/original.png'})
        self.provider.page_fetcher.resolver = lambda host, port: ('93.184.216.34',) if host == 'www.instagram.com' else ('127.0.0.1',)
        with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
        self.assertEqual(caught.exception.http_status, None)
        self.assertEqual(str(caught.exception), 'unsafe_address')
        self.assertEqual([url for url, ips in self.transport.calls], [URL])
        self.assertFalse(list(self.stage.iterdir()))
    def test_redirect_downgrade_and_page_parse_limit_cleanup(self):
        self.server.payloads['/page'] = (302, b'redirect', {'Location': 'http://www.instagram.com/p/Leaf_1/'})
        with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
        self.assertEqual(str(caught.exception), 'redirect_downgrade')
        self.server.payloads['/page'] = (200, b'x' * (2 * 1024 * 1024 + 1), {})
        with self.assertRaises(FetchError) as caught: self.provider.resolve(URL, {})
        self.assertEqual(str(caught.exception), 'size_limit')
        self.assertFalse(list(self.stage.iterdir()))
    def test_no_public_claim_from_og_or_truthy_privacy(self):
        for body in [b'<html><meta property="og:image" content="https://scontent.cdninstagram.com/original.png"></html>',
                     (FIXTURES / 'public.html').read_bytes().replace(b'"is_private": false', b'"is_private": "false"')]:
            self.server.payloads['/page'] = (200, body, {})
            self.assert_failure(self.service(), ('unavailable', 'unavailable'))
            self.assertFalse(self.locators._entries)

    def test_duplicate_keys_conflicting_media_and_child_access_fail_closed(self):
        public = (FIXTURES / 'public.html').read_bytes()
        for body in [public.replace(b'"is_private": false', b'"is_private": true, "is_private": false'),
                     public + (FIXTURES / 'private.html').read_bytes(),
                     (FIXTURES / 'carousel.html').read_bytes().replace(b'"is_private": false', b'"is_private": true', 1)]:
            self.server.payloads['/page'] = (200, body, {})
            expected = ('needs_authorization', 'private') if body.startswith(b'<html>') and b'GraphSidecar' in body else ('unavailable', 'unavailable')
            self.assert_failure(self.service(), expected)
            self.assertFalse(self.locators._entries)
        # Explicitly conflicting child private access cannot inherit the public parent.
        payload = json.loads((FIXTURES / 'carousel.html').read_text().split(' = ', 1)[1].split(';</script>', 1)[0])
        node = payload['entry_data']['PostPage'][0]['graphql']['shortcode_media']
        node['edge_sidecar_to_children']['edges'][0]['node']['owner']['is_private'] = True
        self.server.payloads['/page'] = (200, ('<script>window._sharedData = ' + json.dumps(payload) + ';</script>').encode(), {})
        self.assert_failure(self.service(), ('unavailable', 'unavailable'))

    def test_candidate_ssrf_refusal_and_parse_expiry_cleanup(self):
        service = self.service()
        resolution = service.resolve(URL, {}).result
        self.fetcher.resolver = lambda host, port: ('10.0.0.1',)
        calls = len(self.transport.calls)
        receipt = service.fetch(resolution, [resolution.candidates[0].candidate_id])[0]
        self.assertEqual((receipt.status, receipt.reason), ('failed', 'unsafe_address'))
        self.assertEqual(len(self.transport.calls), calls)
        self.assertIsNone(receipt.original)
        self.assertFalse(list(self.stage.iterdir()))
        # Advancing the host clock during HTTP page reception must not issue URLs.
        self.transport.after_open = lambda url: setattr(self, 'now', NOW + timedelta(hours=2))
        with self.assertRaises(FetchError): self.provider.resolve(URL, {})
        self.assertFalse(list(self.stage.iterdir()))

    def test_actual_png_core_adoption_and_hash_readback(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)}):
            server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'p.sock',
                                host_socket_path=self.root / 'h.sock', service_scopes={})
            server.start()
            try:
                service = self.service(core=CoreClient(self.root / 'h.sock'))
                resolution = service.resolve(URL, {}).result
                fetched = service.fetch(resolution, [resolution.candidates[0].candidate_id])[0]
                self.assertIsNone(fetched.original)
                receipt = service.adopt(fetched.result)
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual(receipt.original.source_ref['access'], 'public')
                self.assertEqual(receipt.original.mime, 'image/png')
                original = (FIXTURES / 'original.png').read_bytes()
                self.assertEqual(receipt.original.sha256, hashlib.sha256(original).hexdigest())
                self.assertEqual(service.read(receipt.result, lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()), original)
                self.authority.allowed = False
                with self.assertRaises(PermissionError): service.read(receipt.result, lambda material: original)
            finally:
                server.stop()


if __name__ == '__main__':
    unittest.main()
