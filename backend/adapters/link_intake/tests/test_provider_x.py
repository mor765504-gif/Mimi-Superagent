"""Synthetic source-shaped payloads over real local HTTP, never live X/auth."""
from collections import OrderedDict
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
from urllib.parse import urlencode

from adapters.link_intake.contracts import LinkResolution
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, PinnedHTTPTransport, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.x import XProvider
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer

FIXTURES = Path(__file__).parent / 'fixtures' / 'x'
ID = '1234567890123456789'
URL = 'https://x.com/fixture/status/' + ID
PAGE = 'https://cdn.syndication.twimg.com/tweet-result?id=' + ID + '&lang=en&token=0'
OEMBED = 'https://publish.x.com/oembed?' + urlencode({'url': 'https://x.com/i/status/' + ID,
                                                     'omit_script': 'true', 'dnt': 'true'})
PHOTO = 'https://pbs.twimg.com/media/fixture.jpg'
PNG = 'https://pbs.twimg.com/media/fixture.png'
VIDEO = 'https://video.twimg.com/ext_tw_video/fixture/pu/vid/320x240/fixture.mp4?tag=12'


class LocalResponse:
    def __init__(self, connection, response):
        self.connection = connection
        self.response = response
        self.status = response.status
        self.headers = {k.lower(): v for k, v in response.getheaders()}

    def read(self, size):
        return self.response.read(size)

    def close(self):
        self.response.close()
        self.connection.close()


class FixtureHTTP:
    """Trusted test transport maps an EXACT already-checked public URL locally."""
    def __init__(self):
        self.routes = {}
        self.calls = []
        self.after_open = None
        fixture_http = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body, headers = fixture_http.routes[self.path]
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                if 'content-length' not in headers:
                    self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.mapping = {}

    def put(self, public_url, body, *, status=200, headers=None):
        path = '/fixture-' + str(len(self.mapping))
        if public_url in self.mapping:
            path = self.mapping[public_url]
        self.mapping[public_url] = path
        self.routes[path] = (status, body, dict(headers or {}))

    def open(self, url, addresses):
        if addresses != ('93.184.216.34',) or url not in self.mapping:
            raise AssertionError('unmapped_or_unchecked_test_URL')
        self.calls.append((url, addresses))
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('GET', self.mapping[url])
        response = LocalResponse(connection, connection.getresponse())
        if self.after_open is not None:
            self.after_open(url)
        return response

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class RecordingFetcher(SecureFetcher):
    def fetch(self, *args):
        try:
            return super().fetch(*args)
        except FetchError as exc:
            self.last_error = exc
            raise


class Authority:
    def __init__(self):
        self.allowed = True
        self.calls = []

    def authorize(self, selector, **kwargs):
        self.calls.append((selector, kwargs))
        return self.allowed


class NoDomainRecords:
    def find(self, *args):
        return None

    def resolve(self, *args):
        return None


class XTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='x-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'
        self.stage.mkdir(mode=0o700)
        self.now = datetime(2026, 10, 8, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.http = FixtureHTTP()
        self.addCleanup(self.http.close)
        self.dns_calls = []

        def resolver(host, port):
            self.dns_calls.append((host, port))
            return ('93.184.216.34',)

        self.fetcher = RecordingFetcher(self.stage, resolver=resolver,
                                        transport=self.http, clock=self.clock)
        self.binding = HostBinding('synthetic-owner', 'synthetic-x-task', 'synthetic-selector')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = XProvider(self.fetcher, self.locators, clock=self.clock)
        self.authority = Authority()
        self.retention = Retention(self.root / 'retained', self.authority,
                                   existing_records=NoDomainRecords())
        self.service = LinkIntakeService(ProviderRegistry({'x': self.provider}), self.fetcher,
                                        None, self.retention, self.binding, self.locators,
                                        clock=self.clock)
        self.page('public.json')
        self.http.put(PHOTO, (FIXTURES / 'image.jpg').read_bytes())
        self.http.put(PNG, (FIXTURES / 'image.png').read_bytes())
        self.http.put(VIDEO, (FIXTURES / 'video.mp4').read_bytes())

    def page(self, name):
        self.http.put(PAGE, (FIXTURES / name).read_bytes(),
                      headers={'content-type': 'application/json'})

    def payload(self, data):
        self.http.put(PAGE, json.dumps(data).encode(),
                      headers={'content-type': 'application/json'})

    def data(self, name='public.json'):
        return json.loads((FIXTURES / name).read_text())

    def assert_clean_failure(self, receipt, status, reason):
        self.assertEqual((receipt.status, receipt.reason), (status, reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertFalse(self.service._resolved)
        self.assertFalse(self.service._staged)
        self.assertFalse(self.locators._entries)
        self.assertNotIn('synthetic-secret', str(receipt.to_dict()))

    def test_canonical_offline_and_literal_probe(self):
        cases = json.loads((FIXTURES / 'canonical.json').read_text())
        for url in cases['accepted']:
            with self.subTest(url=url):
                self.assertIs(self.provider.can_handle(url), True)
                self.assertEqual(self.provider.canonicalize(url), 'https://x.com/i/web/status/' + ID)
        for url in cases['rejected'] + [None, {}, 123, True]:
            with self.subTest(url=url):
                self.assertIs(self.provider.can_handle(url), False)
        self.assertFalse(self.http.calls)

    def test_native_host_construction_keeps_production_transport(self):
        fetcher = SecureFetcher(self.stage, clock=self.clock)
        provider = XProvider(fetcher, self.locators, clock=self.clock)
        self.assertIs(provider.fetcher, fetcher)
        self.assertIsInstance(fetcher.transport, PinnedHTTPTransport)
        self.assertIs(provider.can_handle(URL), True)
        with self.assertRaises(ValueError):
            XProvider(None, self.locators)
        with self.assertRaises(ValueError):
            XProvider(fetcher, None)
        self.assertFalse(self.http.calls)

    def oembed(self):
        return dict(url=URL, author_name='Synthetic fixture', author_url='https://x.com/fixture',
                    type='rich', version='1.0', provider_name='X', provider_url='https://x.com',
                    html='<blockquote class="twitter-tweet"><p>Public original post</p>'
                         '<a href="' + URL + '?ref_src=twsrc%5Etfw">October 7, 2026</a></blockquote>')

    def test_public_oembed_json_original_after_legacy_bad_request(self):
        self.http.put(PAGE, b'', status=400)
        self.http.put(OEMBED, json.dumps(self.oembed()).encode(), headers={'content-type': 'application/json'})
        result = self.provider.resolve(URL, {})
        self.assertEqual((result.kind, result.access, result.canonical_url), ('text', 'public', URL))
        self.assertEqual(result.title, 'Public original post')
        candidate = result.candidates[0]
        self.assertEqual((candidate.mime, candidate.original_name), ('application/json', ID + '-oembed.json'))
        stage = self.fetcher.fetch(candidate, self.locators.resolve(candidate.locator, binding=self.binding))
        self.assertIsNone(self.provider.validate_original(result, candidate, stage))
        self.assertEqual(json.loads((self.stage / stage.name).read_bytes()), self.oembed())
        self.fetcher.discard(stage)

    def test_oembed_identity_and_public_body_are_rechecked_before_adoption(self):
        self.http.put(PAGE, b'', status=400)
        self.http.put(OEMBED, json.dumps(self.oembed()).encode())
        result = self.provider.resolve(URL, {})
        for change in ({'url': URL[:-1] + '8'}, {'author_url': 'https://x.com/other'},
                       {'html': '<blockquote class="twitter-tweet"><p>Login required</p></blockquote>'},
                       {'html': self.oembed()['html'] + '<script>hidden</script>'}):
            with self.subTest(change=change):
                self.http.put(OEMBED, json.dumps(dict(self.oembed(), **change)).encode())
                candidate = result.candidates[0]
                stage = self.fetcher.fetch(candidate, self.locators.resolve(candidate.locator, binding=self.binding))
                with self.assertRaises(ProviderResolutionError):
                    self.provider.validate_original(result, candidate, stage)
                self.fetcher.discard(stage)

    def test_access_denial_and_rate_limit_never_fall_back_to_oembed(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.http.calls.clear(); self.http.put(PAGE, b'', status=status)
                with self.assertRaises(FetchError): self.provider.resolve(URL, {})
                self.assertEqual([url for url, _ in self.http.calls], [PAGE])

    def test_actual_public_page_registry_service_opaque_candidates(self):
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        result = receipt.result
        self.assertIsInstance(result, LinkResolution)
        self.assertEqual((result.source, result.source_id, result.access), ('x', ID, 'public'))
        self.assertEqual(result.canonical_url, 'https://x.com/fixture/status/' + ID)
        self.assertEqual(result.title, 'Synthetic post with image and video')
        self.assertEqual(result.author, 'fixture')
        self.assertEqual(result.published_at, '2026-10-07T01:02:03+00:00')
        self.assertEqual([c.mime for c in result.candidates], ['image/jpeg', 'video/mp4'])
        self.assertIn('json_snapshot', self.provider.unsupported_representations)
        for candidate in result.candidates:
            self.assertTrue(candidate.locator.startswith('locator:'))
            self.assertEqual(set(candidate.to_dict()),
                             {'candidate_id', 'kind', 'mime', 'original_name', 'locator', 'expires_at'})
        self.assertNotIn('https://pbs.', str(result.to_dict()))
        self.assertNotIn('token=0', str(result.to_dict()))
        self.assertEqual(self.http.calls, [(PAGE, ('93.184.216.34',))])
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertIsNone(receipt.original)
        self.assertEqual(len(self.authority.calls), 2)

    def test_supported_representations_served_bytes_fetch_and_core_adopt(self):
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start()
        self.addCleanup(env.stop)
        server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'p.sock',
                            host_socket_path=self.root / 'h.sock', service_scopes={})
        server.start()
        self.addCleanup(server.stop)
        self.service.core = CoreClient(self.root / 'h.sock')
        result = self.service.resolve(URL).result
        for candidate, fixture in zip(result.candidates, ('image.jpg', 'video.mp4')):
            fetched = self.service.fetch(result, [candidate.candidate_id])[0]
            self.assertEqual(fetched.status, 'ok')
            self.assertIsNone(fetched.original)
            adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status, 'ok')
            expected = (FIXTURES / fixture).read_bytes()
            self.assertEqual(adopted.original.sha256, hashlib.sha256(expected).hexdigest())
            self.assertEqual(adopted.original.mime, candidate.mime)
            self.assertEqual(adopted.original.source_ref['access'], 'public')
            self.assertEqual(self.service.read(adopted.result,
                             lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), expected)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual([u for u, _ in self.http.calls], [PAGE, PHOTO, VIDEO])

    def test_photos_and_legacy_video_shapes_real_bytes(self):
        for name, mime, url in (('photos.json', 'image/png', PNG),
                                ('video.json', 'video/mp4', VIDEO)):
            with self.subTest(name=name):
                self.page(name)
                result = self.provider.resolve(URL, {})
                self.assertEqual(result.candidates[0].mime, mime)
                candidate = result.candidates[0]
                raw_url = self.locators.resolve(candidate.locator, binding=self.binding)
                self.assertEqual(raw_url, url)
                stage = self.fetcher.fetch(candidate, raw_url)
                self.assertEqual((self.stage / stage.name).read_bytes(),
                                 (FIXTURES / ('image.png' if mime == 'image/png' else 'video.mp4')).read_bytes())
                self.fetcher.discard(stage)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_actual_200_private_deleted_rate_and_unknown_are_conservative(self):
        # The source does not prove the cause. Scenario labels are NOT API fields.
        for name in ('private.json', 'deleted.json', 'rate_limit.json', 'unknown.json'):
            with self.subTest(name=name):
                self.page(name)
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertIs(type(caught.exception), ProviderResolutionError)
                self.assertEqual(caught.exception.reason, 'unavailable')
                self.assertFalse(hasattr(caught.exception, 'http_status'))
                self.assertEqual(str(caught.exception), 'provider_resolution_failed')
                self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unavailable')

    def test_unsupported_text_hls_and_malformed_never_json_as_text(self):
        for name in ('text_only.json', 'hls_only.json'):
            with self.subTest(name=name):
                self.page(name)
                self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unsupported')
        for body in (b'<html>login required synthetic-secret</html>', b'{broken', b'[]',
                     b'{"__typename":"Tweet","__typename":"TweetTombstone"}'):
            self.http.put(PAGE, body)
            self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unavailable')

    def test_actual_http_failures_passthrough_and_frozen_service_mapping(self):
        for code in (401, 403, 404, 410, 429, 500, 503, 418):
            with self.subTest(code=code):
                self.http.put(PAGE, b'synthetic-secret', status=code)
                with self.assertRaises(FetchError) as caught:
                    self.provider.resolve(URL, {})
                self.assertIs(caught.exception, self.fetcher.last_error)
                self.assertEqual(caught.exception.http_status, code)
                status = 'needs_authorization' if code in (401, 403) else 'unavailable'
                reason = ('http_access_denied' if code in (401, 403) else
                          'not_found' if code in (404, 410) else
                          'rate_limited' if code == 429 else 'http_unavailable')
                self.assert_clean_failure(self.service.resolve(URL), status, reason)

    def test_identity_access_conflicts_never_public_by_omission(self):
        for delta in ({'id_str': '111'}, {'__typename': None}, {'user': {}},
                      {'user': {'screen_name': 'fixture', 'protected': True}},
                      {'user': {'screen_name': 'fixture', 'protected': 'false'}},
                      {'error': 'synthetic-secret'}, {'errors': [{'code': 179}]},
                      {'possibly_sensitive': True}):
            data = self.data()
            data.update(delta)
            with self.subTest(delta=delta):
                self.payload(data)
                self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unavailable')

    def test_retention_60min_24h_and_shorter_host_expiry(self):
        result = self.provider.resolve(URL, {})
        self.assertEqual(datetime.fromisoformat(result.expires_at), self.now + timedelta(hours=24))
        self.assertTrue(all(datetime.fromisoformat(c.expires_at) == self.now + timedelta(hours=1)
                            for c in result.candidates))
        short = (self.now + timedelta(minutes=3)).isoformat()
        result = self.provider.resolve(URL, {'x_expires_at': short})
        self.assertEqual(result.expires_at, short)
        self.assertTrue(all(c.expires_at == short for c in result.candidates))
        self.now += timedelta(minutes=3)
        with self.assertRaises(PermissionError):
            self.locators.resolve(result.candidates[0].locator, binding=self.binding)

    def test_expired_host_context_and_expiry_during_page_clean(self):
        with self.assertRaises(ProviderResolutionError):
            self.provider.resolve(URL, {'x_expires_at': self.now.isoformat()})
        self.assertFalse(self.http.calls)
        self.assertFalse(self.locators._entries)
        self.http.after_open = lambda url: setattr(self, 'now', self.now + timedelta(hours=1))
        self.assert_clean_failure(self.service.resolve(URL), 'failed', 'resolution_failed')

    def test_private_dns_and_redirect_hop_refused_on_page_and_bytes(self):
        self.fetcher.resolver = lambda h, p: ('93.184.216.34', '127.0.0.1')
        self.assert_clean_failure(self.service.resolve(URL), 'failed', 'resolution_failed')
        self.assertFalse(self.http.calls)
        self.fetcher.resolver = lambda h, p: ('93.184.216.34',)
        self.http.put(PAGE, b'redirect', status=302,
                      headers={'location': 'https://127.0.0.1/private'})
        self.assert_clean_failure(self.service.resolve(URL), 'failed', 'resolution_failed')
        self.assertEqual(len(self.http.calls), 1)
        self.page('public.json')
        result = self.service.resolve(URL).result
        self.http.put(PHOTO, b'redirect', status=302,
                      headers={'location': 'https://169.254.169.254/latest'})
        failure = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        self.assertEqual(failure.status, 'failed')
        self.assertIsNone(failure.original)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_public_redirect_dns_rechecked_and_downgrade_refused(self):
        target = 'https://cdn.syndication.twimg.com/fixture-page'
        self.http.put(target, (FIXTURES / 'public.json').read_bytes())
        self.http.put(PAGE, b'redirect', status=302, headers={'location': target})
        self.assertEqual(self.service.resolve(URL).status, 'ok')
        self.assertEqual(self.dns_calls, [('cdn.syndication.twimg.com', 443)] * 2)
        self.http.put(PAGE, b'redirect', status=302,
                      headers={'location': 'http://cdn.syndication.twimg.com/page'})
        self.service._resolved.clear()
        self.locators._entries.clear()
        self.assert_clean_failure(self.service.resolve(URL), 'failed', 'resolution_failed')

    def test_optional_unsupported_media_preserves_available_original(self):
        self.page('mixed.json')
        result = self.service.resolve(URL).result
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].mime, 'image/jpeg')
        self.assertIn('hls', self.provider.unsupported_representations)
        self.assertIn('unsupported_media', self.provider.unsupported_representations)
        receipt = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        self.assertEqual(receipt.status, 'ok')
        self.fetcher.discard(self.service._staged[receipt.result]['stage'])

    def test_one_failed_representation_does_not_erase_fetched_original(self):
        result = self.service.resolve(URL).result
        self.http.put(VIDEO, b'synthetic-secret', status=403)
        receipts = self.service.fetch(result, [c.candidate_id for c in result.candidates])
        self.assertEqual([r.status for r in receipts], ['ok', 'needs_authorization'])
        self.assertEqual(receipts[1].reason, 'http_access_denied')
        self.assertTrue(all(r.original is None for r in receipts))
        self.assertEqual(len(list(self.stage.iterdir())), 1)
        stage = self.service._staged[receipts[0].result]['stage']
        self.assertEqual((self.stage / stage.name).read_bytes(), (FIXTURES / 'image.jpg').read_bytes())
        self.fetcher.discard(stage)

    def test_untrusted_media_urls_never_requested_or_leaked(self):
        for url in ('https://127.0.0.1/image.jpg', 'https://pbs.twimg.com.evil.test/image.jpg',
                    'http://pbs.twimg.com/media/image.jpg', 'https://u:p@pbs.twimg.com/image.jpg',
                    'https://pbs.twimg.com:8443/media/image.jpg'):
            data = self.data()
            data['mediaDetails'] = [{'type': 'photo', 'media_url_https': url}]
            self.payload(data)
            self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unsupported')
            self.assertTrue(all(u == PAGE for u, _ in self.http.calls))

    def test_authority_rechecked_and_model_context_not_allowed(self):
        self.authority.allowed = False
        self.assert_clean_failure(self.service.resolve(URL), 'needs_authorization', 'current_authority_required')
        self.assertFalse(self.http.calls)
        self.authority.allowed = True
        self.http.after_open = lambda url: setattr(self.authority, 'allowed', False)
        receipt = self.service.resolve(URL)
        self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
        self.assertIsNone(receipt.result)
        self.assertFalse(self.service._resolved)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(self.service.resolve(URL, {'x_expires_at': 'synthetic-secret'}).status, 'failed')

    def test_fetch_revocation_cleans_bytes_and_never_materialref(self):
        result = self.service.resolve(URL).result
        self.http.after_open = lambda url: setattr(self.authority, 'allowed', False)
        receipt = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        self.assertEqual(receipt.status, 'needs_authorization')
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_fallback_success_wins_actual_leaf_failure_both_orders(self):
        self.page('deleted.json')
        self.http.put('https://cdn.syndication.twimg.com/fixture-page',
                      (FIXTURES / 'public.json').read_bytes())
        # Second REAL leaf request uses the same public endpoint after the first
        # completed parser refusal; no fabricated successful resolution output.
        outer = self

        class RetryProvider:
            def can_handle(self, url):
                return True

            def resolve(self, url, ctx):
                outer.page('public.json')
                result = outer.provider.resolve(url, ctx)
                outer.page('deleted.json')
                return replace(result, source='fallback')

        for names in (('x', 'fallback'), ('fallback', 'x')):
            mapping = {'x': self.provider, 'fallback': RetryProvider()}
            self.service.providers = ProviderRegistry(OrderedDict((n, mapping[n]) for n in names))
            self.assertEqual(self.service.resolve(URL).status, 'ok')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_registry_conflict_unknown_and_isolation_remain_conservative(self):
        self.page('private.json')

        class Other:
            def __init__(self, reason):
                self.reason = reason

            def can_handle(self, url):
                return True

            def resolve(self, url, ctx):
                if self.reason == 'unknown':
                    raise ValueError('synthetic-secret')
                raise ProviderResolutionError(self.reason)

        for reason in ('private', 'deleted', 'rate_limited', 'unavailable', 'unknown'):
            for names in (('x', 'other'), ('other', 'x')):
                mapping = {'x': self.provider, 'other': Other(reason)}
                self.service.providers = ProviderRegistry(OrderedDict((n, mapping[n]) for n in names))
                self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unavailable')
        self.page('public.json')
        self.service.providers = ProviderRegistry({'other': Other('unknown'), 'x': self.provider})
        self.assertEqual(self.service.resolve(URL).status, 'ok')

    def test_bounded_payload_and_mismatched_length_clean_staging(self):
        self.http.put(PAGE, b' ' * (2 * 1024 * 1024 + 1))
        self.assert_clean_failure(self.service.resolve(URL), 'unavailable', 'unavailable')
        self.http.put(PAGE, b'{}', headers={'content-length': '100'})
        self.assert_clean_failure(self.service.resolve(URL), 'failed', 'resolution_failed')

    def test_media_url_expiry_shortens_link_and_expired_variant_is_optional(self):
        short = int((self.now + timedelta(minutes=2)).timestamp())
        data = self.data()
        raw_url = PHOTO + '?Expires=' + str(short)
        data['mediaDetails'][0]['media_url_https'] = raw_url
        self.http.put(raw_url, (FIXTURES / 'image.jpg').read_bytes())
        self.payload(data)
        result = self.service.resolve(URL).result
        self.assertEqual(datetime.fromisoformat(result.candidates[0].expires_at),
                         self.now + timedelta(minutes=2))
        self.assertEqual(datetime.fromisoformat(result.candidates[1].expires_at),
                         self.now + timedelta(hours=1))
        self.now += timedelta(minutes=2)
        self.assertEqual(self.service.fetch(result, [result.candidates[0].candidate_id])[0].status,
                         'needs_authorization')
        result = self.service.resolve(URL).result
        self.assertEqual([c.mime for c in result.candidates], ['video/mp4'])
        self.assertIn('expired_media', self.provider.unsupported_representations)

    def test_interrupted_representation_stream_cleans_partial_bytes(self):
        result = self.service.resolve(URL).result
        self.http.put(PHOTO, (FIXTURES / 'image.jpg').read_bytes(),
                      headers={'content-length': '10000'})
        failure = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        self.assertEqual(failure.status, 'failed')
        self.assertIsNone(failure.original)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertFalse(self.service._staged)

    def test_wrong_mime_no_material_and_expired_stage_gc(self):
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start()
        self.addCleanup(env.stop)
        server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'p.sock',
                            host_socket_path=self.root / 'h.sock', service_scopes={})
        server.start()
        self.addCleanup(server.stop)
        self.service.core = CoreClient(self.root / 'h.sock')
        result = self.service.resolve(URL).result
        self.http.put(PHOTO, (FIXTURES / 'image.png').read_bytes())
        fetched = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        failed = self.service.adopt(fetched.result)
        self.assertEqual(failed.status, 'failed')
        self.assertIsNone(failed.original)
        self.assertEqual(list((self.root / 'blobs').iterdir()), [])
        # Existing foundation preserves a verified fetched original on refusal;
        # it is then removable by existing expiry GC, not a new leaf cleanup API.
        self.now += timedelta(hours=1)
        self.assertEqual(self.service.gc(), 1)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_multiple_variants_dedup_and_optional_native_shape_failure(self):
        data = self.data()
        data['mediaDetails'][1]['video_info']['variants'] *= 2
        data['photos'] = [{'url': PHOTO}, {'url': PNG}]
        data['video'] = {'variants': [{'type': 'video/mp4', 'src': VIDEO}]}
        self.payload(data)
        result = self.provider.resolve(URL, {})
        self.assertEqual([c.mime for c in result.candidates], ['image/jpeg', 'video/mp4', 'image/png'])
        self.assertEqual(len({c.candidate_id for c in result.candidates}), 3)
        data['mediaDetails'] = 'malformed optional representation'
        self.payload(data)
        result = self.provider.resolve(URL, {})
        self.assertEqual([c.mime for c in result.candidates], ['image/jpeg', 'image/png', 'video/mp4'])
        self.assertIn('malformed_media', self.provider.unsupported_representations)

    def test_gif_webp_and_animated_gif_native_candidates_fetch_actual_bytes(self):
        for extension, mime in (('gif', 'image/gif'), ('webp', 'image/webp')):
            with self.subTest(extension=extension):
                raw_url = 'https://pbs.twimg.com/media/fixture.' + extension
                expected = (FIXTURES / ('image.' + extension)).read_bytes()
                self.http.put(raw_url, expected)
                data = self.data()
                data['mediaDetails'] = [{'type': 'photo', 'media_url_https': raw_url}]
                self.payload(data)
                result = self.service.resolve(URL).result
                self.assertEqual(result.candidates[0].mime, mime)
                fetched = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
                self.assertEqual(fetched.status, 'ok')
                self.assertIsNone(fetched.original)
                stage = self.service._staged[fetched.result]['stage']
                self.assertEqual((self.stage / stage.name).read_bytes(), expected)
                self.fetcher.discard(stage)
        data = self.data()
        data['mediaDetails'] = [data['mediaDetails'][1]]
        data['mediaDetails'][0]['type'] = 'animated_gif'
        self.payload(data)
        result = self.service.resolve(URL).result
        self.assertEqual(result.candidates[0].mime, 'video/mp4')
        fetched = self.service.fetch(result, [result.candidates[0].candidate_id])[0]
        self.assertEqual(fetched.status, 'ok')
        stage = self.service._staged[fetched.result]['stage']
        self.assertEqual((self.stage / stage.name).read_bytes(), (FIXTURES / 'video.mp4').read_bytes())
        self.fetcher.discard(stage)
        self.assertEqual(list(self.stage.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
