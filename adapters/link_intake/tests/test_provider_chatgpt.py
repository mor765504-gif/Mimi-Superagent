"""Offline synthetic payloads, actual SecureFetcher and frozen host boundaries."""
import io
import json
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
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
SCRATCH = '/tmp/assisthub-qle-20261007/resume-20261008/L-chatgpt/payload-adapt/tmp'
URL = 'https://chatgpt.com/share/abcdefgh-1234'


def fixture(name):
    return (FIXTURES / name).read_bytes()


class Response:
    def __init__(self, body=b'', status=200, headers=None):
        self.status = status
        self.headers = headers or {}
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
                body = fixture('modern.html')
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
        body = fixture('modern.html')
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


if __name__ == '__main__':
    unittest.main()
