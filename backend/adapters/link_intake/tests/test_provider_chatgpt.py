"""Offline synthetic payloads, actual SecureFetcher and frozen host boundaries."""
import io
import json
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import perf_counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from adapters.link_intake.providers.chatgpt import ChatGPTProvider, ChatGPTProviderError
from adapters.link_intake.contracts import Candidate, LinkResolution
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, AuthorizationError, Retention
from adapters.link_intake.service import ProviderRegistry, LinkIntakeService
from adapters.share_intake.extractor import parse_share_html, to_markdown
from adapters.tests.share_intake_fixtures import SECRET_MARKERS, conversation, message, share_html

FIXTURES = Path(__file__).parent / 'fixtures' / 'chatgpt'
SCRATCH = tempfile.gettempdir()
URL = 'https://chatgpt.com/share/abcdefgh-1234'


def fixture(name):
    return (FIXTURES / name).read_bytes()


def identified(body, url=URL):
    """Synthetic HTML identity evidence, not a claim about live page markup."""
    link = ('<link rel="canonical" href="' + url + '">').encode()
    if b'<head>' in body:
        return body.replace(b'<head>', b'<head>' + link, 1)
    return body.replace(b'<html>', b'<html><head>' + link + b'</head>', 1)


class Response:
    def __init__(self, body=b'', status=200, headers=None):
        self.status = status
        self.headers = ({'content-type': 'text/html; charset=utf-8',
                         'content-length': str(len(body))} if headers is None else headers)
        self.body = io.BytesIO(body)
        self.closed = False
        self.read_sizes = []

    def read(self, size):
        self.read_sizes.append(size)
        return self.body.read(size)

    def close(self):
        self.closed = True


class Transport:
    def __init__(self):
        self.responses = []
        self.calls = []

    def open(self, url, addresses):
        self.calls.append((url, addresses))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class ChatGPTTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.binding = HostBinding('fixture-owner', 'fixture-task', 'fixture-source')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.transport = Transport()
        self.fetcher = SecureFetcher(self.root, resolver=lambda h, p: ('93.184.216.34',),
                                     transport=self.transport, clock=self.clock)
        self.provider = ChatGPTProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)

    def resolve(self, body=None, status=200, headers=None, url=URL, context=None):
        self.transport.responses.append(Response(fixture('modern.html') if body is None else body,
                                                 status, headers))
        return self.provider.resolve(url, context or {})

    def test_canonical_alias_query_fragment_and_case(self):
        for case in json.loads(fixture('cases.json'))['canonical']:
            r = self.resolve(url=case['input'])
            self.assertEqual(r.canonical_url, case['output'])
            self.assertEqual(r.source_id, 'abcdefgh-1234')
            self.assertEqual(self.transport.calls[-1][0], case['output'])
        self.assertTrue(self.provider.can_handle('https://CHATGPT.COM/share/abcdefgh-1234'))

    def test_invalid_links_have_no_network_or_private_error_text(self):
        for url in (None, 7, '', 'http://chatgpt.com/share/abcdefgh-1234',
                    'https://chatgpt.com.evil.test/share/abcdefgh-1234',
                    'https://chatgpt.com/c/abcdefgh-1234', 'https://chatgpt.com/share/abc',
                    'https://user:secret@chatgpt.com/share/abcdefgh-1234',
                    'https://chatgpt.com:444/share/abcdefgh-1234',
                    'https://chatgpt.com:bad/share/abcdefgh-1234',
                    'https://chatgpt.com/share/abcdefgh-1234%2fsecret',
                    'https://chatgpt.com/share/abcdefgh-1234\\secret',
                    'https://chatgpt.com/share/abcdefgh-1234?token=bad%0aheader'):
            with self.subTest(url=url):
                self.assertFalse(self.provider.can_handle(url))
                with self.assertRaises(ChatGPTProviderError) as cm:
                    self.provider.resolve(url, {})
                self.assertEqual(str(cm.exception), 'invalid_url')
        self.assertFalse(self.transport.calls)

    def test_real_payloads_yield_original_page_without_fake_exports(self):
        for name in ('modern.html', 'legacy.html'):
            body = fixture(name)
            r = self.resolve(body)
            self.assertIsInstance(r, LinkResolution)
            self.assertEqual((r.source, r.kind, r.access), ('chatgpt', 'conversation', 'public'))
            self.assertEqual(r.title, '测试对话 Test chat')
            self.assertIsNone(r.author)
            self.assertIsNone(r.published_at)
            self.assertEqual(len(r.candidates), 1)
            c = r.candidates[0]
            self.assertEqual((c.candidate_id, c.kind, c.mime, c.original_name),
                             ('original_page', 'conversation', 'text/html', 'abcdefgh-1234.html'))
            self.assertEqual(self.locators.resolve(c.locator, binding=self.binding), URL)
            self.assertEqual(set(c.to_dict()), set(Candidate.__dataclass_fields__))
            self.assertNotIn('sha256', json.dumps(r.to_dict()))
            self.assertEqual(list(self.root.iterdir()), [])
            # The candidate fetch obtains the original HTML, not generated Markdown.
            self.transport.responses.append(Response(body))
            stage = self.fetcher.fetch(c, self.locators.resolve(c.locator, binding=self.binding))
            self.assertEqual((self.root / stage.name).read_bytes(), body)
            md = to_markdown(parse_share_html(body.decode()))
            self.assertIn('| 材料 | 截止 |', md)
            self.assertIn("print('hello')", md)
            self.assertFalse(any(marker in md for marker in SECRET_MARKERS))
            self.fetcher.discard(stage)

    def test_payload_content_is_parsed_not_fixture_title(self):
        body = share_html(conversation([message('u', 'user', 'other input'),
                                        message('a', 'assistant', 'other output')], 'A different title')).encode()
        self.assertEqual(self.resolve(body).title, 'A different title')

    def test_snapshot_24h_locator_60min_and_bound_expiry(self):
        r = self.resolve()
        self.assertEqual(datetime.fromisoformat(r.expires_at) - self.now, timedelta(hours=24))
        c = r.candidates[0]
        self.assertEqual(datetime.fromisoformat(c.expires_at) - self.now, timedelta(minutes=60))
        self.assertEqual(self.locators.resolve(c.locator, binding=self.binding), URL)
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(c.locator, binding=HostBinding('other', 'fixture-task', 'fixture-source'))
        self.now += timedelta(minutes=60)
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(c.locator, binding=self.binding)
        self.assertGreater(datetime.fromisoformat(r.expires_at), self.now)

    def test_host_known_shorter_provider_expiry_is_honored(self):
        end = (self.now + timedelta(minutes=5)).isoformat()
        r = self.resolve(context={'provider_expires_at': end})
        self.assertEqual(r.candidates[0].expires_at, end)
        self.assertEqual(r.expires_at, end)
        for end in (self.now.isoformat(), 'invalid'):
            before = len(self.transport.calls)
            with self.assertRaises(ChatGPTProviderError):
                self.provider.resolve(URL, {'provider_expires_at': end})
            self.assertEqual(len(self.transport.calls), before)

    def test_dependencies_are_host_injected_and_required(self):
        self.transport.responses.append(Response(fixture('modern.html')))
        provider = ChatGPTProvider()
        r = provider.resolve(URL, {'fetcher': self.fetcher, 'locators': self.locators, 'clock': self.clock})
        self.assertEqual(r.access, 'public')
        with self.assertRaisesRegex(ChatGPTProviderError, 'host_dependencies_required'):
            provider.resolve(URL, {'owner':'ignored', 'credentials':'ignored'})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_http_failure_fixtures_and_cleanup(self):
        for case in json.loads(fixture('cases.json'))['http_errors']:
            response = Response(status=case['status'])
            self.transport.responses.append(response)
            with self.assertRaises(FetchError) as cm:
                self.provider.resolve(URL, {})
            self.assertEqual(cm.exception.http_status, case['status'])
            self.assertEqual(cm.exception.args, ('http_failed',))
            self.assertTrue(response.closed)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_payload_deleted_private_and_unsupported_cleanup(self):
        for name, reason in (('deleted.html', 'deleted'), ('private.html', 'private'),
                             ('empty.html', 'unsupported'), ('malformed.html', 'unsupported')):
            with self.assertRaises(ProviderResolutionError) as cm:
                self.resolve(fixture(name))
            self.assertIs(type(cm.exception), ProviderResolutionError)
            self.assertEqual(cm.exception.reason, reason)
            self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(self.locators._entries)

    def test_page_fetch_is_real_secure_pinned_policy_and_capped(self):
        response = Response(fixture('modern.html'))
        self.transport.responses.append(response)
        r = self.provider.resolve(URL, {})
        self.assertEqual(self.transport.calls, [(URL, ('93.184.216.34',))])
        self.assertTrue(response.closed)
        self.assertTrue(all(0 < size <= 65536 for size in response.read_sizes))
        self.fetcher.max_bytes = 10
        with self.assertRaisesRegex(ChatGPTProviderError, 'unsupported_page'):
            self.resolve()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(r.access, 'public')

    def test_initial_dns_private_mixed_mapped_loopback_fail_closed(self):
        for addresses in (('127.0.0.1',), ('10.0.0.1',), ('93.184.216.34', '10.0.0.1'),
                          ('::ffff:127.0.0.1',), (), ('::1',)):
            self.fetcher.resolver = lambda h, p: addresses
            with self.assertRaisesRegex(ChatGPTProviderError, 'unsafe_resolution'):
                self.provider.resolve(URL, {})
        self.assertFalse(self.transport.calls)

    def test_redirect_is_rechecked_and_canonical_final_share_preserved(self):
        target = 'https://chat.openai.com/share/ijklmnop-1234?signature=RAW-SECRET'
        self.transport.responses.extend([Response(status=302, headers={'location': target}),
                                         Response(fixture('modern.html'))])
        r = self.provider.resolve(URL, {})
        self.assertEqual(r.canonical_url, 'https://chatgpt.com/share/ijklmnop-1234')
        self.assertEqual(r.source_id, 'ijklmnop-1234')
        self.assertNotIn('RAW-SECRET', json.dumps(r.to_dict()))
        # Redirect URL is retained ONLY in the host vault for final acquisition.
        self.assertEqual(self.locators.resolve(r.candidates[0].locator, binding=self.binding), target)
        self.assertEqual(self.transport.calls[-1], (target, ('93.184.216.34',)))

    def test_redirect_login_off_provider_private_ip_and_downgrade_blocked(self):
        for target, reason in (('/auth/login?token=RAW-SECRET', 'private'),
                               ('https://evil.test/share/abcdefgh-1234?signature=RAW-SECRET', 'unsafe_resolution'),
                               ('https://127.0.0.1/share/abcdefgh-1234', 'unsafe_resolution'),
                               ('http://chatgpt.com/share/abcdefgh-1234', 'unsafe_resolution')):
            self.transport.responses = [Response(status=302, headers={'location': target})]
            self.transport.calls.clear()
            with self.assertRaises(ChatGPTProviderError) as cm:
                self.provider.resolve(URL, {})
            self.assertEqual(str(cm.exception), reason)
            self.assertEqual(len(self.transport.calls), 1)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_final_candidate_redirect_uses_foundation_ssrf_policy(self):
        r = self.resolve()
        self.transport.responses = [Response(status=302, headers={'location':'https://169.254.169.254/latest'})]
        with self.assertRaises(FetchError):
            self.fetcher.fetch(r.candidates[0], self.locators.resolve(r.candidates[0].locator, binding=self.binding))
        self.assertEqual(len(self.transport.calls), 2)  # one resolve + one final initial hop
        self.assertEqual(list(self.root.iterdir()), [])

    def test_network_exception_and_title_never_leak_signed_url_or_cookie(self):
        raw = 'https://chatgpt.com/share/abcdefgh-1234?signature=RAW-SECRET'
        self.transport.responses.append(OSError(raw + ' cookie=COOKIE-SECRET'))
        with self.assertRaises(ChatGPTProviderError) as cm:
            self.provider.resolve(URL, {})
        self.assertEqual(str(cm.exception), 'network_error')
        self.assertIsNone(cm.exception.__cause__)
        body = share_html(conversation([message('u', 'user', 'hello')], raw)).encode()
        r = self.resolve(body, headers={'set-cookie':'COOKIE-SECRET'})
        self.assertIsNone(r.title)
        self.assertNotIn('RAW-SECRET', json.dumps(r.to_dict()))
        self.assertNotIn('COOKIE-SECRET', json.dumps(r.to_dict()))

    def test_expiry_during_read_cleans_without_issuing_locator(self):
        response = Response(fixture('modern.html'))
        original = response.read
        def read(size):
            data = original(size)
            self.now += timedelta(minutes=61)
            return data
        response.read = read
        self.transport.responses.append(response)
        with self.assertRaisesRegex(ChatGPTProviderError, 'provider_expired'):
            self.provider.resolve(URL, {})
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(self.locators._entries)

    def test_bad_encoding_mime_length_and_invalid_utf8_clean_staging(self):
        for body, headers in ((fixture('modern.html'), {'content-encoding': 'gzip'}),
                              (fixture('modern.html'), {'content-type': 'application/json'}),
                              (fixture('modern.html'), {'content-length': '1'}),
                              (b'\xff<html></html>', {})):
            response = Response(body, headers=headers)
            self.transport.responses = [response]
            with self.assertRaisesRegex(ChatGPTProviderError, 'unsupported_page'):
                self.provider.resolve(URL, {})
            self.assertTrue(response.closed)
            self.assertEqual(list(self.root.iterdir()), [])
            self.assertFalse(self.locators._entries)

    def test_same_host_redirect_dns_rebinding_refused_before_second_request(self):
        dns_calls = []
        def dns(host, port):
            dns_calls.append((host, port))
            return ('93.184.216.34',) if len(dns_calls) == 1 else ('127.0.0.1',)
        self.fetcher.resolver = dns
        self.transport.responses = [Response(status=302, headers={'location': URL})]
        with self.assertRaisesRegex(ChatGPTProviderError, 'unsafe_resolution'):
            self.provider.resolve(URL, {})
        self.assertEqual(len(dns_calls), 2)
        self.assertEqual(len(self.transport.calls), 1)

    def test_tighter_host_redirect_limit_is_preserved(self):
        self.fetcher.max_redirects = 0
        response = Response(status=302, headers={'location': URL})
        self.transport.responses = [response]
        with self.assertRaisesRegex(ChatGPTProviderError, 'unsafe_resolution'):
            self.provider.resolve(URL, {})
        self.assertEqual(len(self.transport.calls), 1)
        self.assertTrue(response.closed)

    def test_context_defaults_to_fetcher_clock_and_never_mutates_host_transport(self):
        provider = ChatGPTProvider(fetcher=self.fetcher, locators=self.locators)
        self.transport.responses = [Response(fixture('modern.html'))]
        r = provider.resolve(URL, {})
        self.assertEqual(r.resolved_at, self.now.isoformat())
        self.assertIs(self.fetcher.transport, self.transport)
        self.assertEqual(self.fetcher.max_bytes, 100 * 1024 * 1024)
        self.assertEqual(self.fetcher.max_redirects, 5)

    def test_replaced_host_staging_root_is_refused(self):
        held = self.root / 'original'
        held.mkdir(mode=0o700)
        self.fetcher.root = held
        with self.assertRaisesRegex(ChatGPTProviderError, 'unsafe_resolution'):
            self.provider.resolve(URL, {})
        self.assertFalse(self.transport.calls)
        self.assertEqual(list(held.iterdir()), [])

    def test_metadata_long_whitespace_controls_and_missing_title_are_normalized(self):
        for title, expected in ((None, None), ('a\x00b', None), ('a' * 4095 + ' b' * 10, 'a' * 4095),
                                ('  Line one\nLine two  ', 'Line one Line two')):
            body = share_html(conversation([message('u', 'user', 'hello')], title)).encode()
            self.assertEqual(self.resolve(body).title, expected)

    def test_locator_capacity_failure_leaves_no_inspection_bytes(self):
        self.locators.max_entries = 1
        self.resolve()
        with self.assertRaises(ChatGPTProviderError):
            self.resolve()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(len(self.locators._entries), 1)

    def test_service_real_local_core_adopts_original_html_and_exact_source(self):
        # Synthetic host socket only: adoption belongs to the service, not leaf.
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.link_intake.retention import Retention
        class Authority:
            def authorize(self, *args, **kwargs):
                return True
        class NoRecords:
            def find(self, material, binding):
                return None
            def resolve(self, opaque_ref, binding):
                return None
        staging = self.root / 'staging'
        staging.mkdir(mode=0o700)
        self.fetcher = SecureFetcher(staging, resolver=lambda h, p: ('93.184.216.34',),
                                     transport=self.transport, clock=self.clock)
        self.provider = ChatGPTProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(staging)}):
            server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                                host_socket_path=self.root / 'host.sock', service_scopes={})
            server.start()
            try:
                client = CoreClient(self.root / 'host.sock')
                retention = Retention(self.root / 'retained', Authority(), existing_records=NoRecords())
                service = LinkIntakeService(ProviderRegistry({'chatgpt': self.provider}), self.fetcher,
                                           client, retention, self.binding, self.locators, clock=self.clock)
                body = identified(fixture('modern.html'))
                self.transport.responses = [Response(body), Response(body)]
                r = service.resolve(URL, {})
                self.assertEqual(r.status, 'ok')
                staged = service.fetch(r.result, ['original_page'])[0]
                self.assertEqual(staged.status, 'ok')
                adopted = service.adopt(staged.result)
                self.assertEqual(adopted.status, 'ok', adopted.reason)
                self.assertEqual(adopted.original.mime, 'text/html')
                self.assertEqual(adopted.original.sha256, hashlib.sha256(body).hexdigest())
                self.assertEqual(dict(adopted.original.source_ref), {
                    'source': 'chatgpt', 'source_id': 'abcdefgh-1234', 'url': URL, 'access': 'public'})
                self.assertEqual(service.read(adopted.result,
                                 lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), body)
                self.assertEqual(list(staging.iterdir()), [])
                self.now += timedelta(hours=25)
                self.assertEqual(service.gc(), 0)
                self.assertEqual(service.read(adopted.result,
                                 lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), body)
            finally:
                server.stop()

    def test_registry_and_service_resolve_fetch_without_core_writes(self):
        class Authority:
            def authorize(self, *args, **kwargs):
                return None
        class NoCore:
            def service(self, *args, **kwargs):
                raise AssertionError('no Core writes before adopt')
        service = LinkIntakeService(ProviderRegistry({'chatgpt': self.provider}), self.fetcher,
                                   NoCore(), Authority(), self.binding, self.locators, clock=self.clock)
        body = identified(fixture('modern.html'))
        self.transport.responses = [Response(body), Response(body)]
        receipt = service.resolve(URL, {})
        self.assertEqual(receipt.status, 'ok')
        self.assertIsNone(receipt.original)
        self.assertEqual(receipt.result.access, 'public')
        fetched = service.fetch(receipt.result, ['original_page'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.assertTrue(fetched.result.startswith('stage:'))
        self.assertIsNone(fetched.original)
        stage = service._staged[fetched.result]['stage']
        self.assertEqual((self.root / stage.name).read_bytes(), body)
        self.fetcher.discard(stage)


class HTTPStatusChatGPTTests(unittest.TestCase):
    """Affected resolution path only: no fetch/adopt/Core/live provider calls."""
    setUp = ChatGPTTests.setUp

    def service(self, providers=None, granted=True):
        outer = self
        class Authority:
            def authorize(self, *args, **kwargs):
                outer.auth_calls.append((args, kwargs))
                if isinstance(outer.granted, Exception):
                    raise outer.granted
                return outer.granted
        class NoCore:
            def service(self, *args, **kwargs):
                raise AssertionError('resolution must not write Core')
        temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(temp.cleanup)
        self.granted = granted
        self.auth_calls = []
        retention = Retention(temp.name, Authority())
        return LinkIntakeService(ProviderRegistry(providers or {'chatgpt': self.provider}),
                                self.fetcher, NoCore(), retention, self.binding,
                                self.locators, clock=self.clock)

    def assert_failure(self, service, receipt, status, reason):
        self.assertEqual((receipt.phase, receipt.status, receipt.reason), ('resolve', status, reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertFalse(service._resolved)
        self.assertFalse(service._staged)
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(self.locators._entries)
        self.assertNotIn('RAW-SECRET', json.dumps(receipt.to_dict()))
        self.assertNotIn('COOKIE-SECRET', json.dumps(receipt.to_dict()))

    def test_actual_registry_service_http_mapping_without_body_stage_or_secret(self):
        for case in json.loads(fixture('cases.json'))['http_errors']:
            with self.subTest(code=case['status']):
                service = self.service()
                response = Response(b'RAW-SECRET private payload', status=case['status'],
                                    headers={'set-cookie': 'COOKIE-SECRET', 'x-private-url': '?token=RAW-SECRET'})
                self.transport.responses = [response]
                self.assert_failure(service, service.resolve(URL, {}),
                                    case['receipt_status'], case['receipt_reason'])
                self.assertTrue(response.closed)
                self.assertFalse(response.read_sizes)
                self.assertEqual(len(self.auth_calls), 1)

    def test_http_failure_preserves_actual_html_fallback_for_every_code(self):
        for code in (401, 403, 404, 410, 429, 503):
            with self.subTest(code=code):
                service = self.service({'primary': self.provider, 'chatgpt': self.provider})
                denial = Response(status=code)
                page = Response(fixture('modern.html'))
                self.transport.responses = [denial, page]
                receipt = service.resolve(URL, {})
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual((receipt.result.source, receipt.result.access), ('chatgpt', 'public'))
                self.assertEqual(receipt.result.candidates[0].mime, 'text/html')
                self.assertTrue(denial.closed and page.closed)
                self.assertEqual(len(self.auth_calls), 2)
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(service._staged)
                self.locators._entries.clear()  # discard this synthetic run's vault before next case

    def test_typed_transport_errors_are_sanitized_and_strictly_revalidated(self):
        class IntLike(int):
            pass
        for code in (100, 200, 401, 403, 404, 410, 429, 503, 599):
            with self.subTest(code=code):
                self.transport.responses = [FetchError('?token=RAW-SECRET cookie=COOKIE-SECRET', http_status=code)]
                with self.assertRaises(FetchError) as caught:
                    self.provider.resolve(URL, {})
                error = caught.exception
                self.assertEqual(error.http_status, code)
                self.assertEqual(error.args, ('http_failed',))
                self.assertEqual(vars(error), {'http_status': code})
                self.assertIsNone(error.__cause__)
                self.assertTrue(error.__suppress_context__)
                self.assertNotIn('SECRET', repr(error))
        for code in (None, '403', 403.0, True, 99, 600, IntLike(403), {'status': 403}):
            with self.subTest(malformed=code):
                error = FetchError('legacy-network-error RAW-SECRET')
                error.http_status = code  # test post-construction malformed host metadata
                self.transport.responses = [error]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')

    def test_broken_typed_metadata_keeps_legacy_failure_and_fallback_isolation(self):
        class Broken(FetchError):
            def __getattribute__(self, name):
                if name == 'http_status':
                    raise ValueError('RAW-SECRET')
                return super().__getattribute__(name)
        self.transport.responses = [Broken('legacy_failure RAW-SECRET')]
        with self.assertRaisesRegex(ChatGPTProviderError, '^network_error$'):
            self.provider.resolve(URL, {})
        service = self.service({'primary': self.provider, 'chatgpt': self.provider})
        self.transport.responses = [Broken('RAW-SECRET'), Response(fixture('legacy.html'))]
        receipt = service.resolve(URL, {})
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.result.kind, 'conversation')
        self.assertFalse(list(self.root.iterdir()))

    def test_cleanup_wrapper_preserves_only_explicit_typed_http_metadata(self):
        # Inject a typed host error at the outermost cleanup wrapper. Existing
        # discard performs local file I/O only; this is not a platform HTTP claim.
        original = SecureFetcher.discard
        for code in (503, None, '403', True):
            with self.subTest(code=code):
                def discard(fetcher, stage):
                    original(fetcher, stage)
                    error = FetchError('RAW-SECRET cookie=COOKIE-SECRET')
                    error.http_status = code
                    raise error
                self.transport.responses = [Response(fixture('private.html'))]
                with patch.object(SecureFetcher, 'discard', discard):
                    if code == 503:
                        with self.assertRaises(FetchError) as caught:
                            self.provider.resolve(URL, {})
                        self.assertEqual(caught.exception.args, ('http_failed',))
                        self.assertEqual(caught.exception.http_status, 503)
                    else:
                        with self.assertRaisesRegex(ChatGPTProviderError, '^unsafe_resolution$'):
                            self.provider.resolve(URL, {})
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(self.locators._entries)

    def test_matching_leaf_http_failures_use_frozen_aggregate_priority(self):
        for codes, status, reason in (((404, 429), 'unavailable', 'rate_limited'),
                                     ((429, 404), 'unavailable', 'rate_limited'),
                                     ((410, 503), 'unavailable', 'http_unavailable'),
                                     ((401, 403), 'needs_authorization', 'http_access_denied')):
            with self.subTest(codes=codes):
                service = self.service({'primary': self.provider, 'chatgpt': self.provider})
                self.transport.responses = [Response(status=code) for code in codes]
                self.assert_failure(service, service.resolve(URL, {}), status, reason)

    def test_malformed_raw_http_status_is_not_coerced_or_guessed(self):
        class IntLike(int):
            pass
        for code in ('403', 403.0, True, None, 99, 600, IntLike(403)):
            with self.subTest(code=code):
                response = Response(b'RAW-SECRET', status=code)
                self.transport.responses = [response]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')
                self.assertTrue(response.closed)
                self.assertFalse(response.read_sizes)

    def test_untyped_strings_attributes_and_http_causes_are_not_inferred(self):
        untyped = ValueError('HTTP 403 token=RAW-SECRET')
        untyped.http_status = 403
        wrapped = FetchError('legacy_failure HTTP 429 RAW-SECRET')
        wrapped.__cause__ = FetchError('RAW-SECRET', http_status=403)
        for error in (untyped, wrapped, FetchError('http_failed 404 RAW-SECRET')):
            with self.subTest(error_type=type(error).__name__):
                self.transport.responses = [error]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')

    def test_200_private_deleted_payloads_never_fabricate_http_status(self):
        for name, reason in (('private.html', 'private'), ('deleted.html', 'deleted')):
            with self.subTest(name=name):
                self.transport.responses = [Response(fixture(name))]
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                self.assertIs(type(caught.exception), ProviderResolutionError)
                self.assertEqual(caught.exception.reason, reason)
                self.assertIsNone(getattr(caught.exception, 'http_status', None))
                self.transport.responses = [Response(fixture(name))]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}),
                                    'needs_authorization' if reason == 'private' else 'unavailable', reason)

    def test_redirect_policy_failure_never_becomes_prior_http_status(self):
        response = Response(status=302, headers={'location': 'https://127.0.0.1/share/abcdefgh-1234?token=RAW-SECRET'})
        self.transport.responses = [response]
        service = self.service()
        self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')
        self.assertTrue(response.closed)
        self.assertEqual(len(self.transport.calls), 1)

    def test_nonmatching_and_probe_exceptions_do_not_supply_http_evidence(self):
        class Nonmatching:
            def can_handle(self, url):
                return False
            def resolve(self, url, context):
                raise AssertionError('nonmatching provider must not run')
        class BrokenProbe:
            def can_handle(self, url):
                raise FetchError('RAW-SECRET', http_status=403)
            def resolve(self, url, context):
                raise AssertionError('failed probe must not resolve')
        service = self.service({'unmatched': Nonmatching(), 'probe': BrokenProbe()})
        self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')
        service = self.service({'unmatched': Nonmatching(), 'probe': BrokenProbe(), 'chatgpt': self.provider})
        self.transport.responses = [Response(status=429)]
        self.assert_failure(service, service.resolve(URL, {}), 'unavailable', 'rate_limited')

    def test_current_authority_gates_provider_fallback_and_result_release(self):
        for granted in (False, None, OSError('RAW-SECRET')):
            with self.subTest(granted_type=type(granted).__name__):
                service = self.service({'primary': self.provider, 'chatgpt': self.provider}, granted=granted)
                self.assert_failure(service, service.resolve(URL, {}),
                                    'needs_authorization', 'current_authority_required')
                self.assertFalse(self.transport.calls)
        service = self.service({'primary': self.provider, 'chatgpt': self.provider})
        self.transport.responses = [Response(status=403)]
        page = Response(fixture('modern.html'))
        original = page.read
        def revoke(size):
            self.granted = False
            return original(size)
        page.read = revoke
        self.transport.responses.append(page)
        receipt = service.resolve(URL, {})
        self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
        self.assertIsNone(receipt.result)
        self.assertFalse(service._resolved)
        self.assertFalse(service._staged)
        self.assertFalse(list(self.root.iterdir()))
        self.assertTrue(page.closed)
        self.assertEqual(len(self.auth_calls), 2)
        # An unexported host-only locator is not a grant; vault binding remains required.


class PayloadChatGPTTests(unittest.TestCase):
    """Actual HTTP200 staged payloads through this leaf and frozen host boundary."""
    setUp = ChatGPTTests.setUp
    service = HTTPStatusChatGPTTests.service
    assert_failure = HTTPStatusChatGPTTests.assert_failure

    def response(self, body):
        return Response(body, headers={'content-type': 'text/html; charset=utf-8',
                                       'set-cookie': 'COOKIE-SECRET'})

    def test_existing_200_payloads_use_exact_finite_api_and_actual_boundary(self):
        for name, reason in (('private.html', 'private'), ('deleted.html', 'deleted'),
                             ('empty.html', 'unsupported'), ('malformed.html', 'unsupported'),
                             ('unknown_error.html', 'unavailable')):
            with self.subTest(name=name):
                response = self.response(fixture(name))
                self.transport.responses = [response]
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                error = caught.exception
                self.assertIs(type(error), ProviderResolutionError)
                self.assertIs(type(error.reason), str)
                self.assertEqual(error.reason, reason)
                self.assertEqual(error.args, ('provider_resolution_failed',))
                self.assertEqual(str(error), 'provider_resolution_failed')
                self.assertFalse(hasattr(error, 'http_status'))
                self.assertEqual(vars(error), {})
                self.assertIsNone(error.__cause__)
                self.assertTrue(error.__suppress_context__)
                with self.assertRaises(AttributeError):
                    error.reason = 'private'
                with self.assertRaises(AttributeError):
                    error.http_status = 403
                self.assertTrue(response.closed)
                self.assertTrue(all(0 < size <= 65536 for size in response.read_sizes))
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(self.locators._entries)
                registry = ProviderRegistry({'chatgpt': self.provider})
                self.transport.responses = [self.response(fixture(name))]
                with self.assertRaises(ProviderResolutionError) as aggregate:
                    registry.resolve(URL, {})
                self.assertIs(type(aggregate.exception), ProviderResolutionError)
                self.assertEqual(aggregate.exception.reason, reason)
                self.assertIsNone(aggregate.exception.__context__)
                self.transport.responses = [self.response(fixture(name))]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}),
                                    'needs_authorization' if reason == 'private' else 'unavailable', reason)

    def test_modern_legacy_positive_service_retains_original_kind_access_and_ttls(self):
        for name in ('modern.html', 'legacy.html'):
            with self.subTest(name=name):
                service = self.service()
                response = self.response(fixture(name))
                self.transport.responses = [response]
                receipt = service.resolve(URL, {})
                self.assertEqual(receipt.status, 'ok')
                r = receipt.result
                self.assertEqual((r.source, r.kind, r.access), ('chatgpt', 'conversation', 'public'))
                self.assertEqual((r.canonical_url, r.title), (URL, '测试对话 Test chat'))
                self.assertEqual(len(r.candidates), 1)
                c = r.candidates[0]
                self.assertEqual((c.candidate_id, c.kind, c.mime, c.original_name),
                                 ('original_page', 'conversation', 'text/html', 'abcdefgh-1234.html'))
                self.assertEqual(self.locators.resolve(c.locator, binding=self.binding), URL)
                self.assertEqual(datetime.fromisoformat(c.expires_at) - self.now, timedelta(minutes=60))
                self.assertEqual(datetime.fromisoformat(r.expires_at) - self.now, timedelta(hours=24))
                self.assertIsNone(receipt.original)
                self.assertNotIn('sha256', json.dumps(r.to_dict()))
                self.assertEqual(len(self.auth_calls), 2)
                self.assertFalse(list(self.root.iterdir()))
                self.assertFalse(service._staged)
                self.locators._entries.clear()

    def test_unproven_error_text_objects_and_rate_marker_remain_generic(self):
        # These are adversarial synthetic negatives, not new platform error facts.
        for text in ('Conversation not found', 'Conversation has not been deleted.',
                     'private', 'Too many requests', 'Unexpected failure RAW-SECRET',
                     {'message': 'You do not have access', 'http_status': 403}, None):
            with self.subTest(marker_type=type(text).__name__):
                body = share_html(None, {'type': 'error', 'error': text}).encode()
                self.transport.responses = [self.response(body)]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}), 'unavailable', 'unavailable')

    def test_payload_failure_never_erases_actual_leaf_successful_fallback(self):
        for name in ('private.html', 'deleted.html', 'malformed.html', 'unknown_error.html'):
            with self.subTest(name=name):
                self.transport.calls.clear()
                self.transport.responses = [self.response(fixture(name)), self.response(fixture('modern.html'))]
                service = self.service({'primary': self.provider, 'chatgpt': self.provider})
                receipt = service.resolve(URL, {})
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual(receipt.result.candidates[0].mime, 'text/html')
                self.assertEqual(len(self.transport.calls), 2)
                self.assertFalse(list(self.root.iterdir()))
                self.locators._entries.clear()
                # Reverse provider ordering: success returns without reading the failure.
                self.transport.calls.clear()
                self.transport.responses = [self.response(fixture('legacy.html')), self.response(fixture(name))]
                service = self.service({'chatgpt': self.provider, 'secondary': self.provider})
                self.assertEqual(service.resolve(URL, {}).status, 'ok')
                self.assertEqual(len(self.transport.calls), 1)
                self.assertEqual(len(self.transport.responses), 1)
                self.locators._entries.clear()

    def test_actual_leaf_consensus_conflicts_and_http_agreement_are_order_safe(self):
        def observation(value):
            if type(value) is int:
                return Response(b'RAW-SECRET', status=value)
            if value == 'network':
                return OSError('RAW-SECRET')
            return self.response(fixture(value))
        for pair, status, reason in (
                (('private.html', 'private.html'), 'needs_authorization', 'private'),
                (('deleted.html', 'deleted.html'), 'unavailable', 'deleted'),
                (('private.html', 'deleted.html'), 'unavailable', 'unavailable'),
                (('private.html', 'unknown_error.html'), 'unavailable', 'unavailable'),
                (('private.html', 'network'), 'unavailable', 'unavailable'),
                (('private.html', 'malformed.html'), 'unavailable', 'unavailable'),
                (('private.html', 404), 'unavailable', 'unavailable'),
                (('deleted.html', 403), 'unavailable', 'unavailable'),
                (('private.html', 403), 'needs_authorization', 'http_access_denied'),
                (('deleted.html', 410), 'unavailable', 'not_found')):
            for ordered in (pair, pair[::-1]):
                with self.subTest(pair=ordered):
                    self.transport.responses = [observation(value) for value in ordered]
                    service = self.service({'primary': self.provider, 'chatgpt': self.provider})
                    self.assert_failure(service, service.resolve(URL, {}), status, reason)

    def test_payload_current_authority_prechecks_and_post_release_still_gate(self):
        for grant in (False, None, OSError('RAW-SECRET')):
            with self.subTest(grant_type=type(grant).__name__):
                service = self.service(granted=grant)
                self.assert_failure(service, service.resolve(URL, {}),
                                    'needs_authorization', 'current_authority_required')
                self.assertFalse(self.transport.calls)
        service = self.service({'primary': self.provider, 'chatgpt': self.provider})
        response = self.response(fixture('modern.html'))
        read = response.read
        def revoked_read(size):
            self.granted = False
            return read(size)
        response.read = revoked_read
        self.transport.responses = [self.response(fixture('private.html')), response]
        receipt = service.resolve(URL, {})
        self.assertEqual((receipt.status, receipt.reason), ('needs_authorization', 'current_authority_required'))
        self.assertIsNone(receipt.result)
        self.assertFalse(service._resolved)
        self.assertFalse(service._staged)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(len(self.auth_calls), 2)

    def test_unparsed_login_redirect_and_network_are_not_payload_classifications(self):
        for response in (Response(status=302, headers={'location': '/auth/login?token=RAW-SECRET'}),
                         OSError('private deleted rate_limited RAW-SECRET')):
            with self.subTest(response_type=type(response).__name__):
                self.transport.responses = [response]
                service = self.service()
                self.assert_failure(service, service.resolve(URL, {}), 'failed', 'resolution_failed')


class _FixtureWireTransport:
    """Trusted test transport to loopback; SecureFetcher still runs DNS policy.

    This does not test TLS/public-IP pinning or add a production transport path.
    Real HTTPResponse headers/length/read behavior come from the fixture server.
    """
    def __init__(self, server):
        self.server = server
        self.calls = []

    def open(self, url, addresses):
        self.calls.append((url, addresses))
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('GET', '/fixture')
        response = connection.getresponse()
        response.headers = {key.lower(): value for key, value in response.getheaders()}
        close = response.close
        def closed():
            close()
            connection.close()
        response.close = closed
        return response


class SemanticChatGPTTests(unittest.TestCase):
    """Real leaf, two frozen host boundaries, local wire HTTP and actual Core."""
    def setUp(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        ChatGPTTests.setUp(self)
        self.staging = self.root / 's'
        self.staging.mkdir(mode=0o700)
        self.wire_bodies = []
        self.wire_headers = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(inner):
                owner.wire_headers.append(dict(inner.headers))
                body, media, status = owner.wire_bodies.pop(0)
                inner.send_response(status)
                inner.send_header('Content-Type', media)
                inner.send_header('Content-Length', str(len(body)))
                inner.send_header('Set-Cookie', 'COOKIE-SECRET')
                inner.end_headers()
                inner.wfile.write(body)
            def log_message(inner, *args):
                pass
        self.wire = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=self.wire.serve_forever, daemon=True)
        thread.start()
        def stop_wire():
            self.wire.shutdown()
            self.wire.server_close()
            thread.join(5)
        self.addCleanup(stop_wire)
        self.transport = _FixtureWireTransport(self.wire)
        self.fetcher = SecureFetcher(self.staging, resolver=lambda h, p: ('93.184.216.34',),
                                     transport=self.transport, clock=self.clock)
        self.provider = ChatGPTProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        self.grant = True
        self.auth_calls = []
        class Authority:
            def authorize(inner, selector, **kwargs):
                owner.auth_calls.append(kwargs['action'])
                return owner.grant
        class NoRecords:
            def find(inner, *args): return None
            def resolve(inner, *args): return None
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.staging)})
        env.start()
        self.addCleanup(env.stop)
        self.core = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                               host_socket_path=self.root / 'host.sock', service_scopes={})
        self.core.start()
        self.addCleanup(self.core.stop)
        self.client = CoreClient(self.root / 'host.sock')
        self.authority = Authority()
        self.retention = Retention(self.root / 'retained', self.authority, existing_records=NoRecords())
        self.registry = ProviderRegistry({'chatgpt': self.provider})
        self.service = LinkIntakeService(self.registry, self.fetcher, self.client, self.retention,
                                        self.binding, self.locators, clock=self.clock)

    def queue(self, body, media='text/html; charset=utf-8', status=200):
        self.wire_bodies.append((body, media, status))

    def resolution(self, body=None):
        self.queue(fixture('semantic/modern.html') if body is None else body)
        result = self.service.resolve(URL, {})
        self.assertEqual(result.status, 'ok', result.reason)
        return result.result

    def inject(self, resolution, body, media='text/html; charset=utf-8'):
        # Fixture host state assembles a genuinely verified final fetch to probe
        # pre-adopt independently. It does not bypass either gate in production.
        candidate = resolution.candidates[0]
        self.queue(body, media)
        stage = self.fetcher.fetch(candidate, self.locators.resolve(candidate.locator, binding=self.binding))
        token = 'stage:fixture'
        self.service._staged[token] = dict(stage=stage, resolution=resolution, candidate=candidate,
                                          state='fetched', material=None, receipt=None)
        return token, stage

    def refused(self, receipt, status, reason):
        self.assertEqual((receipt.status, receipt.reason), (status, reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertNotIn('RAW-SECRET', json.dumps(receipt.to_dict()))
        self.assertNotIn('COOKIE-SECRET', json.dumps(receipt.to_dict()))
        self.assertFalse(list(self.staging.iterdir()))
        self.assertFalse(self.service._staged)

    def test_positive_modern_legacy_actual_core_readback_two_fetches(self):
        self.assertIn('validate_original', ChatGPTProvider.__dict__)
        for name in ('modern.html', 'legacy.html'):
            with self.subTest(format=name):
                before = len(self.transport.calls)
                r = self.resolution()
                # Different, independently parseable original, same identity;
                # no equality requirement with the inspection page.
                body = fixture('semantic/' + name) + b'\n<!-- changed since inspection -->'
                self.queue(body)
                fetched = self.service.fetch(r, ['original_page'])[0]
                self.assertEqual(fetched.status, 'ok', fetched.reason)
                stage = self.service._staged[fetched.result]['stage']
                self.assertEqual(stage.response_media_type, 'text/html')
                with patch.object(self.client, 'service', wraps=self.client.service) as calls:
                    adopted = self.service.adopt(fetched.result)
                    self.assertEqual(adopted.status, 'ok', adopted.reason)
                    self.assertEqual(self.service.adopt(fetched.result), adopted)
                    calls.assert_called_once()
                self.assertEqual(dict(adopted.original.source_ref), dict(source='chatgpt',
                                 source_id='abcdefgh-1234', url=URL, access='public'))
                self.assertEqual(adopted.original.mime, 'text/html')
                self.assertEqual(adopted.original.sha256, hashlib.sha256(body).hexdigest())
                self.assertEqual(self.service.read(adopted.result,
                    lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), body)
                self.assertFalse(list(self.staging.iterdir()))
                self.assertEqual(len(self.transport.calls) - before, 2)
                self.assertEqual(datetime.fromisoformat(r.expires_at) - self.now, timedelta(hours=24))
                self.assertEqual(datetime.fromisoformat(r.candidates[0].expires_at) - self.now, timedelta(minutes=60))
        self.assertTrue(all(addresses == ('93.184.216.34',) for _, addresses in self.transport.calls))
        self.assertTrue(all('Cookie' not in h and 'Authorization' not in h for h in self.wire_headers))

    def test_payload_and_identity_negatives_at_both_boundaries_no_core(self):
        cases = [('private.html', 'needs_authorization', 'private'),
                 ('deleted.html', 'unavailable', 'deleted'),
                 ('unknown_error.html', 'unavailable', 'unavailable'),
                 ('login.html', 'unavailable', 'unsupported'),
                 ('empty.html', 'unavailable', 'unsupported'),
                 ('shell.html', 'unavailable', 'unsupported'),
                 ('malformed.html', 'unavailable', 'unsupported'),
                 ('truncated.html', 'unavailable', 'unsupported'),
                 ('wrong_identity.html', 'unavailable', 'unavailable'),
                 ('missing_identity.html', 'unavailable', 'unavailable'),
                 ('unsafe_identity.html', 'unavailable', 'unavailable'),
                 ]
        for phase in ('fetch', 'adopt'):
            for name, status, reason in cases:
                with self.subTest(phase=phase, fixture=name):
                    before = len(self.transport.calls)
                    r = self.resolution()
                    body = fixture('semantic/' + name)
                    with patch.object(self.client, 'service', wraps=self.client.service) as calls:
                        if phase == 'fetch':
                            self.queue(body)
                            receipt = self.service.fetch(r, ['original_page'])[0]
                        else:
                            token, stage = self.inject(r, body)
                            receipt = self.service.adopt(token)
                            self.assertEqual(self.service.adopt(token).reason, 'unknown_staged_ref')
                        self.refused(receipt, status, reason)
                        calls.assert_not_called()
                    self.assertEqual(len(self.transport.calls) - before, 2)
                    self.assertFalse(list((self.root / 'blobs').iterdir()))

    def test_literal_none_read_only_and_exact_finite_errors(self):
        r = self.resolution()
        token, stage = self.inject(r, fixture('semantic/modern.html'))
        snapshot = (r.to_dict(), r.candidates[0].to_dict(), replace(stage),
                    (self.staging / stage.name).read_bytes())
        with patch.object(self.transport, 'open', side_effect=AssertionError('no refetch')), \
             patch.object(self.fetcher, 'discard', side_effect=AssertionError('no leaf cleanup')):
            self.assertIsNone(self.provider.validate_original(r, r.candidates[0], stage))
            self.assertIsNone(self.registry.validate_original(r, r.candidates[0], stage))
            for bad in (replace(r, source='other'), replace(r, source_id='other-id'),
                        replace(r, canonical_url='https://chatgpt.com/share/wrongone-1234')):
                with self.assertRaises(ProviderResolutionError) as cm:
                    self.provider.validate_original(bad, r.candidates[0], stage)
                self.assertIs(type(cm.exception), ProviderResolutionError)
                self.assertEqual(cm.exception.reason, 'unavailable')
                self.assertEqual(cm.exception.args, ('provider_resolution_failed',))
                self.assertEqual(vars(cm.exception), {})
                self.assertIsNone(cm.exception.__cause__)
            with self.assertRaises(ProviderResolutionError) as cm:
                ChatGPTProvider().validate_original(r, r.candidates[0], stage)
            self.assertEqual(cm.exception.reason, 'unavailable')
        self.assertEqual(snapshot, (r.to_dict(), r.candidates[0].to_dict(), stage,
                                   (self.staging / stage.name).read_bytes()))
        self.fetcher.discard(stage)
        del self.service._staged[token]

    def test_duplicate_matching_canonical_links_accept_actual_original(self):
        r = self.resolution()
        body = fixture('semantic/modern.html')
        link = ('<link rel="canonical" href="' + URL + '">').encode()
        body = body.replace(b'</head>', link + b'</head>', 1)
        self.queue(body)
        receipt = self.service.fetch(r, ['original_page'])[0]
        self.assertEqual(receipt.status, 'ok', receipt.to_dict())

    def test_conflicting_second_canonical_link_still_refuses(self):
        r = self.resolution()
        body = fixture('semantic/modern.html').replace(b'</head>',
            b'<link rel="canonical" href="https://chatgpt.com/share/different-1234"></head>', 1)
        self.queue(body)
        self.assertEqual(self.service.fetch(r, ['original_page'])[0].status, 'unavailable')

    def test_current_authority_gates_fetch_release_and_adopt_retry(self):
        r = self.resolution()
        self.queue(fixture('semantic/modern.html'))
        original = self.authority.authorize
        def revoke_fetch(selector, **kwargs):
            if kwargs['action'] == 'fetch' and self.auth_calls.count('fetch') == 1:
                self.grant = False
            return original(selector, **kwargs)
        with patch.object(self.authority, 'authorize', side_effect=revoke_fetch), \
             patch.object(self.client, 'service', wraps=self.client.service) as calls:
            self.refused(self.service.fetch(r, ['original_page'])[0],
                         'needs_authorization', 'current_authority_required')
            calls.assert_not_called()
        self.grant = True
        self.queue(fixture('semantic/modern.html'))
        fetched = self.service.fetch(r, ['original_page'])[0]
        self.assertEqual(fetched.status, 'ok', fetched.reason)
        self.grant = False
        with patch.object(self.client, 'service', wraps=self.client.service) as calls:
            denied = self.service.adopt(fetched.result)
            self.assertEqual((denied.status, denied.reason),
                             ('needs_authorization', 'current_authority_required'))
            self.assertEqual(len(list(self.staging.iterdir())), 1)
            calls.assert_not_called()
            self.grant = True
            self.assertEqual(self.service.adopt(fetched.result).status, 'ok')
            calls.assert_called_once()
        self.assertEqual(len(self.transport.calls), 3)  # inspection + two independent fetch attempts

    def test_post_parser_adopt_authority_refusal_preserves_stage_then_retry(self):
        r = self.resolution()
        self.queue(fixture('semantic/modern.html'))
        fetched = self.service.fetch(r, ['original_page'])[0]
        self.assertEqual(fetched.status, 'ok', fetched.reason)
        original = self.authority.authorize
        def revoke_after_parser(selector, **kwargs):
            if kwargs['action'] == 'adopt' and self.auth_calls.count('adopt') == 1:
                self.grant = False
            return original(selector, **kwargs)
        with patch.object(self.authority, 'authorize', side_effect=revoke_after_parser), \
             patch.object(self.client, 'service', wraps=self.client.service) as calls:
            receipt = self.service.adopt(fetched.result)
            self.assertEqual((receipt.status, receipt.reason),
                             ('needs_authorization', 'current_authority_required'))
            calls.assert_not_called()
        self.assertEqual(len(list(self.staging.iterdir())), 1)
        self.assertEqual(self.service._staged[fetched.result]['state'], 'fetched')
        self.grant = True
        self.assertEqual(self.service.adopt(fetched.result).status, 'ok')
        self.assertFalse(list(self.staging.iterdir()))
        self.assertEqual(len(self.transport.calls), 2)

    def test_explicit_trusted_private_source_is_not_promoted(self):
        # Synthetic host authority fixture supplies private metadata; the leaf's
        # public-only resolve path does not acquire/authenticate private shares.
        public = self.resolution()
        private = replace(public, access='private')
        self.service._resolved.add(private)
        self.queue(fixture('semantic/modern.html'))
        fetched = self.service.fetch(private, ['original_page'])[0]
        self.assertEqual(fetched.status, 'ok', fetched.reason)
        adopted = self.service.adopt(fetched.result)
        self.assertEqual(adopted.status, 'ok', adopted.reason)
        self.assertEqual(adopted.original.source_ref['access'], 'private')
        self.assertEqual(self.service.read(adopted.result,
            lambda m: (self.root / 'blobs' / m.blob_ref).read_bytes()), fixture('semantic/modern.html'))
        self.assertEqual(len(self.transport.calls), 2)
        self.assertFalse(list(self.staging.iterdir()))

    def test_changed_stage_conflicts_are_generic_preserved_and_never_adopted(self):
        r = self.resolution()
        self.queue(fixture('semantic/private.html'))
        verify = self.fetcher.verify_representation
        changed = []
        def external_conflict(stage, mime):
            verify(stage, mime)
            path = self.staging / stage.name
            path.write_bytes(path.read_bytes() + b'changed')
            changed.append(path)
        with patch.object(self.fetcher, 'verify_representation', side_effect=external_conflict), \
             patch.object(self.client, 'service', wraps=self.client.service) as calls:
            refused = self.service.fetch(r, ['original_page'])[0]
            self.assertEqual((refused.status, refused.reason), ('failed', 'staging_cleanup_failed'))
            self.assertIsNone(refused.result)
            self.assertFalse(self.service._staged)
            calls.assert_not_called()
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].exists())
        self.assertEqual(len(self.transport.calls), 2)
        # Test-owned cleanup of quarantined adversarial bytes, never leaf cleanup.
        changed[0].unlink()
        r = self.resolution()
        token, stage = self.inject(r, fixture('semantic/private.html'))
        path = self.staging / stage.name
        path.write_bytes(path.read_bytes() + b'changed')
        with patch.object(self.client, 'service', wraps=self.client.service) as calls:
            refused = self.service.adopt(token)
            self.assertEqual((refused.status, refused.reason), ('failed', 'staging_cleanup_failed'))
            self.assertEqual(self.service.adopt(token).reason, 'staging_cleanup_failed')
            calls.assert_not_called()
        self.assertTrue(path.exists())
        self.assertEqual(self.service._staged[token]['state'], 'rejected')
        self.assertFalse(list((self.root / 'blobs').iterdir()))
        self.assertEqual(len(self.transport.calls), 4)  # two independent two-request boundary probes

    def test_representation_refusal_can_precede_semantic_at_fetch(self):
        # Earlier host representation refusal is now valid; never assume a token
        # must exist just to test pre-adopt refusal. Pre-adopt is independently armed.
        for phase in ('fetch', 'adopt'):
            r = self.resolution()
            with patch.object(self.client, 'service', wraps=self.client.service) as calls:
                if phase == 'fetch':
                    self.queue(b'{"private":"RAW-SECRET"}', 'application/json')
                    receipt = self.service.fetch(r, ['original_page'])[0]
                    self.refused(receipt, 'failed', 'representation_mismatch')
                else:
                    token, stage = self.inject(r, b'{"private":"RAW-SECRET"}', 'application/json')
                    receipt = self.service.adopt(token)
                    self.refused(receipt, 'failed', 'representation_verification_failed')
                calls.assert_not_called()



class TurboStreamChatGPTTests(unittest.TestCase):
    """Captured responses; mutations below are explicitly adversarial test inputs."""
    setUp = ChatGPTTests.setUp
    SAMPLE = '680b42e5-09b0-8007-b1ba-9425db0caed8'
    CODE = '77155c53-1a0f-4c66-a5c5-522a09f95c75'
    LEAN = '66e6ce92-d844-8013-ba02-6907eb708caf'

    def captured(self, sid=None):
        return fixture('captured/' + (sid or self.SAMPLE) + '.html').decode()

    def leaf(self):
        from adapters.link_intake.providers import chatgpt
        return chatgpt

    def parse(self, html):
        leaf = self.leaf()
        self.assertTrue(callable(getattr(leaf, 'transcript_receipt', None)),
                        'leaf must expose an honest transcript receipt')
        return leaf.transcript_receipt(html).to_dict()

    def decoded(self):
        # Tests intentionally mutate a decoded REAL capture, never save it as a
        # fetched fixture. The encoder only makes explicit negative wire inputs.
        leaf = self.leaf()
        self.assertTrue(callable(getattr(leaf, 'decode_stream', None)),
                        'leaf must decode the complete turbo stream')
        return leaf.find_conversation(leaf.decode_stream(leaf.extract_stream(self.captured()))[0])

    def wire(self, data, *, legacy=False):
        if legacy:
            return '<script id="__NEXT_DATA__">' + json.dumps(
                {'props': {'pageProps': {'serverResponse': {'data': data}}}}) + '</script>'
        flat = []
        def add(value):
            index = len(flat)
            flat.append(None)
            if isinstance(value, dict):
                flat[index] = {'_' + str(add(k)): add(v) for k, v in value.items()}
            elif isinstance(value, list):
                flat[index] = [add(v) for v in value]
            else:
                flat[index] = value
            return index
        add({'loaderData': {'routes/share.$shareId': {'serverResponse': {'data': data}}}})
        return '<script>window.__reactRouterContext.streamController.enqueue(' + json.dumps(json.dumps(flat) + '\n') + ');</script>'

    def test_captured_stream_roles_order_code_and_explicit_image_receipt(self):
        for sid, count, roles in ((self.SAMPLE, 20, ['user', 'assistant'] * 10),
                                  (self.CODE, 7, ['user','assistant','tool','assistant','assistant','tool','assistant']),
                                  (self.LEAN, 3, ['user','tool','assistant'])):
            with self.subTest(sid=sid):
                receipt = self.parse(self.captured(sid)); result = receipt['result']
                self.assertEqual(len(result['turns']), count)
                self.assertEqual([t['role'] for t in result['turns']], roles)
                self.assertEqual(result['issues'], [])
                self.assertIn(result['turns'][-1]['text'], result['markdown'])
                if sid == self.SAMPLE:
                    self.assertEqual(receipt['status'], 'partial')
                    self.assertFalse(result['multimodal_original'])
                    self.assertEqual(result['multimodal'], ['image'])
                    self.assertIn('未包含图片原件', result['markdown'])
                    self.assertNotIn('file-service://', result['markdown'])
                else:
                    self.assertEqual(receipt['status'], 'ok')
                    self.assertIn('```', result['markdown'])
        lean = self.parse(self.captured(self.LEAN))['result']
        self.assertEqual(lean['turns'][0]['text'], 'Create a domain specific language for tic-tac-toe and use Lean 4 to prove termination and confluence.')
        self.assertIn('```lean', lean['turns'][-1]['text'])

    def test_split_enqueue_in_middle_of_escape_preserves_unicode_and_code(self):
        leaf = self.leaf(); receipt = self.parse(self.captured(self.CODE))
        stream = leaf.extract_stream(self.captured(self.CODE))
        point = stream.index('\\n') + 1
        chunks = (stream[:point], stream[point:point+3], stream[point+3:])
        html = ''.join('<script>window.__reactRouterContext.streamController.enqueue(' +
                       json.dumps(chunk) + ');</script>' for chunk in chunks)
        self.assertEqual(self.parse(html), receipt)

    def test_8000_stream_chunks_complete_within_time_budget(self):
        # About 8.6 MB of transport data, with distinct Unicode chunks to check
        # order and catch repeated copying of the remaining script suffix.
        chunks = [f'{index:04d}:' + 'x' * 1018 + '😀' for index in range(8000)]
        html = '<script>' + ''.join(
            'streamController.enqueue(' + json.dumps(chunk, ensure_ascii=False) + ' \t\n);'
            for chunk in chunks
        ) + '</script>'
        start = perf_counter()
        result = self.leaf().extract_stream(html)
        elapsed = perf_counter() - start
        self.assertEqual(result, ''.join(chunks))
        # Generous headroom for slower CI runners; quadratic suffix copies
        # take tens of seconds for this otherwise bounded input.
        self.assertLess(elapsed, 10.0, f'8000 chunks took {elapsed:.3f}s')

    def test_message_containing_enqueue_source_is_not_parsed_as_another_chunk(self):
        data = self.decoded()
        text = 'Example: streamController.enqueue("content, not a transport call")'
        node = data['linear_conversation'][2]
        node['message']['content']['parts'] = [text]
        data['mapping'][node['id']]['message']['content']['parts'] = [text]
        receipt = self.parse(self.wire(data))
        self.assertEqual(receipt['result']['turns'][0]['text'], text)
        self.assertEqual(receipt['result']['issues'], [])

    def test_deferred_conversation_and_malformed_deferred_lines(self):
        data = self.decoded()
        # The sub-payload is the captured conversation re-encoded for an
        # explicit deferred-resolution variant, not a new real-page fixture.
        subhtml = self.wire(data)
        leaf = self.leaf(); sub = leaf.extract_stream(subhtml).strip()
        initial = '[{"_1":2},"deferred",["P",3],null]\n'
        html = '<script>streamController.enqueue(' + json.dumps(initial + 'P3:' + sub + '\n') + ');</script>'
        self.assertEqual(len(self.parse(html)['result']['turns']), 20)
        corrupted = subhtml + '<script>streamController.enqueue("P3:not-json\\n");</script>'
        result = self.parse(corrupted)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('malformed_deferred_data', result['result']['issues'])

    def test_mapping_without_linear_preserves_order(self):
        data = self.decoded(); data.pop('linear_conversation')
        receipt = self.parse(self.wire(data))
        self.assertEqual([t['role'] for t in receipt['result']['turns']], ['user','assistant']*10)
        self.assertEqual(receipt['result']['issues'], [])

    def test_linear_cannot_silently_drop_visible_mapping_ancestor(self):
        data = self.decoded()
        del data['linear_conversation'][2]
        result = self.parse(self.wire(data))
        self.assertEqual(result['status'], 'partial')
        self.assertIn('linear_missing_node', result['result']['issues'])

    def test_parent_cycle_is_detected_even_without_children_links(self):
        data = self.decoded()
        nodes = data['linear_conversation']
        for node in data['mapping'].values():
            node.pop('children', None)
        data['mapping'][nodes[2]['id']]['parent'] = nodes[3]['id']
        data['mapping'][nodes[3]['id']]['parent'] = nodes[2]['id']
        result = self.parse(self.wire(data))
        self.assertEqual(result['status'], 'partial')
        self.assertIn('mapping_cycle', result['result']['issues'])

    def test_unresolved_deferred_data_never_claims_complete(self):
        leaf = self.leaf()
        stream = leaf.extract_stream(self.wire(self.decoded())).strip()
        flat = json.loads(stream)
        # Explicit mutation: add an unresolved deferred field to a real capture.
        key = len(flat)
        flat.extend(['deferred', ['P', key + 2], None])
        flat[0]['_' + str(key)] = key + 1
        html = '<script>streamController.enqueue(' + json.dumps(json.dumps(flat) + '\n') + ');</script>'
        result = self.parse(html)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('unresolved_deferred_data', result['result']['issues'])

    def test_code_content_preserves_indentation_and_embedded_fences(self):
        data = self.decoded()
        node = data['linear_conversation'][2]
        code = '    print("```nested```")\n\n'
        content = {'content_type': 'code', 'language': 'python', 'text': code}
        node['message']['content'] = content
        data['mapping'][node['id']]['message']['content'] = content
        result = self.parse(self.wire(data))['result']
        self.assertEqual(result['turns'][0]['text'], '````python\n' + code + '````')
        self.assertIn(result['turns'][0]['text'], result['markdown'])
        self.assertEqual(result['issues'], [])

    def test_invalid_references_report_partial_and_truncated_enqueue_refuses(self):
        leaf = self.leaf()
        flat = json.loads(leaf.extract_stream(self.wire(self.decoded())).strip())
        flat[0]['broken'] = len(flat) + 1
        html = '<script>streamController.enqueue(' + json.dumps(json.dumps(flat) + '\n') + ');</script>'
        result = self.parse(html)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('invalid_stream_reference', result['result']['issues'])
        for suffix in ('', ';'):
            truncated = '<script>streamController.enqueue(' + json.dumps(json.dumps(flat)) + suffix + '</script>'
            with self.assertRaises(self.leaf().ShareError):
                self.parse(truncated)

    def test_mapping_break_cycle_and_missing_linear_message_report_partial(self):
        for mutation, issue in (('child', 'mapping_broken_link'), ('cycle','mapping_cycle'),
                                ('missing', 'mapping_missing_node')):
            data = self.decoded(); nodes = data['linear_conversation']
            if mutation == 'child': data['mapping'][nodes[-1]['id']]['children'] = ['missing-child']
            elif mutation == 'cycle': data['mapping'][nodes[-1]['id']]['children'] = [nodes[0]['id']]
            else: del data['mapping'][nodes[2]['id']]
            result = self.parse(self.wire(data))
            self.assertEqual(result['status'], 'partial')
            self.assertIn(issue, result['result']['issues'])

    def test_empty_message_is_retained_as_placeholder_and_partial(self):
        for legacy in (False, True):
            data = self.decoded(); node = data['linear_conversation'][2]
            node['message']['content'] = {'content_type':'text', 'parts':[]}
            data['mapping'][node['id']]['message']['content'] = node['message']['content']
            result = self.parse(self.wire(data, legacy=legacy))
            self.assertEqual(result['status'], 'partial')
            self.assertIn('empty_message', result['result']['issues'])
            self.assertEqual(len(result['result']['turns']), 20)
            self.assertIn('消息内容为空', result['result']['turns'][0]['text'])

    def test_audio_placeholder_keeps_transcription_but_never_claims_original(self):
        data = self.decoded(); node = data['linear_conversation'][2]
        content = {'content_type':'multimodal_text', 'parts':[
            {'content_type':'audio_transcription','text':'音频转写'},
            {'content_type':'audio_asset_pointer','asset_pointer':'file-service://PRIVATE'}]}
        node['message']['content'] = content
        data['mapping'][node['id']]['message']['content'] = content
        receipt = self.parse(self.wire(data)); result = receipt['result']
        self.assertEqual(receipt['status'], 'partial')
        self.assertIn('audio', result['multimodal'])
        self.assertFalse(result['multimodal_original'])
        self.assertIn('音频转写', result['turns'][0]['text'])
        self.assertIn('未包含音频原件', result['turns'][0]['text'])
        self.assertNotIn('PRIVATE', result['markdown'])

    def test_legacy_and_old_router_formats_still_parse(self):
        for name in ('modern.html', 'legacy.html'):
            result = self.parse(fixture(name).decode())['result']
            self.assertEqual(result['title'], '测试对话 Test chat')
            self.assertIn("print('hello')", result['markdown'])
            self.assertEqual(result['issues'], [])
        data = self.decoded()
        direct = '<script>window.__reactRouterContext = ' + json.dumps({'state':{
            'loaderData':{'routes/share.$shareId':{'serverResponse':{'data':data}}}}}) + ';</script>'
        self.assertEqual(len(self.parse(direct)['result']['turns']), 20)

    def test_error_page_cannot_fall_back_to_unrelated_conversation(self):
        data = self.decoded()
        html = '<script id="__NEXT_DATA__">' + json.dumps({'props':{'pageProps':{
            'serverResponse':{'type':'error','error':'unknown'}, 'unrelated':data}}}) + '</script>'
        with self.assertRaises(ProviderResolutionError): self.parse(html)

    def test_original_two_fetches_reject_second_error_and_partial(self):
        data = self.decoded()
        data['mapping'][data['linear_conversation'][-1]['id']]['children'] = ['broken']
        partial = self.wire(data).encode()
        url = 'https://chatgpt.com/share/' + self.SAMPLE
        error = fixture('semantic/unknown_error.html').replace(URL.encode(), url.encode())
        for second in (error, identified(b'<!doctype html><html><head></head><body>' + partial + b'</body></html>', url)):
            html = self.captured().encode(); self.transport.responses.append(Response(html))
            r = self.provider.resolve(url, {})
            self.transport.responses.append(Response(second))
            c = r.candidates[0]; stage = self.fetcher.fetch(c, url)
            with self.assertRaises(ProviderResolutionError): self.provider.validate_original(r,c,stage)
            self.fetcher.discard(stage)

    def test_captured_original_both_boundaries_preserve_secure_fetcher(self):
        for sid in (self.SAMPLE,self.CODE,self.LEAN):
            html = self.captured(sid).encode(); url = 'https://chatgpt.com/share/' + sid
            self.transport.responses.append(Response(html)); r = self.provider.resolve(url,{})
            self.transport.responses.append(Response(html)); c = r.candidates[0]
            stage = self.fetcher.fetch(c,self.locators.resolve(c.locator,binding=self.binding))
            self.assertIsNone(self.provider.validate_original(r,c,stage))
            self.fetcher.discard(stage)
        self.assertFalse(list(self.root.iterdir()))

if __name__ == '__main__':
    unittest.main()
