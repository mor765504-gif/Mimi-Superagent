"""Synthetic local HTTP evidence; no authenticated/live Claude calls."""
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
from adapters.link_intake.fetch import FetchError, SecureFetcher, _Response
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.providers.claude import ClaudeProvider
from adapters.link_intake.retention import AuthorizationError, HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer

FIXTURES = Path(__file__).parent / 'fixtures' / 'claude'
SCRATCH = Path('/tmp/assisthub-qle-20261007/resume-20261008/L-claude/tmp')
URL = 'https://claude.ai/share/11111111-2222-4333-8444-555555555555'
PUBLIC = (FIXTURES/'public.html').read_bytes()
PUBLIC_IP = '93.184.216.34'


class CurrentAuthority:
    """Synthetic trusted host authority, checked anew at every boundary."""
    allowed = True

    def __init__(self):
        self.calls = []

    def authorize(self, selector, **kwargs):
        self.calls.append((selector, kwargs))
        return self.allowed


class KnownAbsentRecords:
    """Fixture knows no domain record exists; not a production lookup."""
    def find(self, material, binding):
        return None

    def resolve(self, opaque_ref, binding):
        return None


class LocalTransport:
    """Trusted local connection injection AFTER real SecureFetcher policy.

    Production PinnedHTTPTransport is unchanged. Requests really cross HTTP;
    loopback DNS answers/URLs still fail before this transport can be called.
    """
    def __init__(self, port):
        self.port = port
        self.calls = []

    def open(self, url, addresses):
        assert tuple(addresses) == (PUBLIC_IP,)
        self.calls.append((url, tuple(addresses)))
        parsed = urlsplit(url)
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        connection.request('GET', parsed.path, headers={'Host': parsed.hostname})
        return _Response(connection.getresponse(), connection)


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root/'stage'
        self.stage.mkdir(mode=0o700)
        self.now = datetime(2026, 10, 8, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.responses = [(200, {}, PUBLIC)]
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append((self.path, self.headers['Host']))
                status, headers, body = owner.responses.pop(0)
                self.send_response(status)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                for key, value in headers.items():
                    self.send_header(key, value)
                if 'Content-Length' not in headers:
                    self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.http.daemon_threads = True
        self.http.timeout = 0.1
        self.thread = threading.Thread(target=lambda: self.http.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        self.addCleanup(self.close_http)
        self.transport = LocalTransport(self.http.server_port)
        self.fetcher = SecureFetcher(self.stage, resolver=lambda h, p: (PUBLIC_IP,),
                                     transport=self.transport, clock=self.clock, max_bytes=32768)
        self.binding = HostBinding('synthetic-owner', 'claude-fixture', 'current-authority')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.provider = ClaudeProvider(self.fetcher, self.locators, clock=self.clock)
        self.authority = CurrentAuthority()
        self.retention = Retention(self.root/'retained', self.authority, existing_records=KnownAbsentRecords())
        self.service = LinkIntakeService(ProviderRegistry({'claude': self.provider}), self.fetcher,
            None, self.retention, self.binding, self.locators, clock=self.clock)

    def close_http(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)

    def resolve(self):
        return self.service.resolve(URL)

    def assert_clean(self):
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(self.service._staged, {})
        self.assertEqual(list((self.root/'retained').iterdir()), [])

    def test_strict_public_share_urls(self):
        self.assertTrue(self.provider.can_handle(URL))
        self.assertTrue(self.provider.can_handle(URL.replace('claude.ai', 'CLAUDE.AI')+'/'))
        invalid = [URL.replace('/share/', '/chat/'), URL.replace('claude.ai', 'claude.ai.evil'),
            URL.replace('https', 'http'), URL+'?token=secret', URL+'?tracking=x', URL+'#frag',
            URL.replace('claude.ai', 'user@claude.ai'), URL+'/extra', 'https://claude.ai/share/nope',
            URL.replace('claude.ai', 'claude.ai:80'), None]
        for value in invalid:
            with self.subTest(value=value):
                self.assertFalse(self.provider.can_handle(value))
        with self.assertRaises(ProviderResolutionError) as error:
            self.provider.resolve('https://claude.ai/chat/123', {})
        self.assertIs(type(error.exception), ProviderResolutionError)
        self.assertEqual(error.exception.reason, 'unsupported')
        self.assertFalse(self.requests)

    def test_real_html_leaf_registry_service_and_opaque_original(self):
        receipt = self.resolve()
        self.assertEqual((receipt.status, receipt.reason), ('ok', None))
        resolution = receipt.result
        self.assertEqual((resolution.source, resolution.source_id, resolution.canonical_url),
            ('claude', URL.rsplit('/', 1)[1], URL))
        self.assertEqual((resolution.kind, resolution.access, resolution.title),
            ('conversation', 'public', 'Synthetic bounded conversation'))
        self.assertIsNone(resolution.author)
        self.assertIsNone(resolution.published_at)
        candidate, = resolution.candidates
        self.assertEqual((candidate.kind, candidate.mime), ('conversation', 'text/html'))
        self.assertTrue(candidate.locator.startswith('locator:'))
        self.assertEqual(self.locators.resolve(candidate.locator, binding=self.binding), URL)
        self.assertEqual(instant(resolution.expires_at)-self.now, timedelta(hours=24))
        self.assertEqual(instant(candidate.expires_at)-self.now, timedelta(minutes=60))
        data = receipt.to_dict()
        self.assertIsNone(data['original'])
        self.assertNotIn('sha256', json.dumps(data))
        self.assertNotIn('blob_ref', json.dumps(data))
        self.assertEqual(len(self.requests), 1)
        self.assert_clean()

    def test_actual_core_html_adoption_and_authorized_original_readback(self):
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start()
        self.addCleanup(env.stop)
        # Short socket path avoids Darwin's AF_UNIX path limit. Still in scratch.
        sock = SCRATCH/'c.sock'
        server = CoreServer(self.root/'db', self.root/'blobs', SCRATCH/'p.sock',
                            host_socket_path=sock, service_scopes={})
        server.start()
        self.addCleanup(server.stop)
        self.service.core = CoreClient(sock)
        resolution = self.resolve().result
        self.responses.append((200, {}, PUBLIC))
        fetched, = self.service.fetch(resolution, ['original-html'])
        self.assertEqual(fetched.status, 'ok')
        self.assertIsNone(fetched.original)
        with patch.object(self.service.core, 'service', wraps=self.service.core.service) as calls:
            adopted = self.service.adopt(fetched.result)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(calls.call_args.args[:2], ('materials', 'adopt_original'))
        self.assertEqual(set(calls.call_args.args[2]), {'staged_name', 'declared_mime', 'original_name', 'source_ref'})
        self.assertEqual(adopted.original.mime, 'text/html')
        self.assertEqual(adopted.original.sha256, hashlib.sha256(PUBLIC).hexdigest())
        self.assertEqual(adopted.original.source_ref['access'], 'public')
        reader = lambda ref: (self.root/'blobs'/ref.blob_ref).read_bytes()
        self.assertEqual(self.service.read(adopted.result, reader), PUBLIC)
        self.authority.allowed = False
        with self.assertRaises(AuthorizationError):
            self.service.read(adopted.result, reader)
        self.assertEqual(self.service.adopt(fetched.result).status, 'needs_authorization')
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_shell_and_unknown_200_are_unavailable_not_fabricated_categories(self):
        bodies = [(FIXTURES/'shell.html').read_bytes(), (FIXTURES/'unknown_states.html').read_bytes(),
            b'{"error":{"type":"private"}}', b'{"error":"deleted"}', b'{"error":"rate_limited"}']
        for body in bodies:
            with self.subTest(body=body):
                self.responses = [(200, {}, body)]
                receipt = self.resolve()
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
                self.assertIsNone(receipt.result)
                self.assert_clean()

    def test_observed_http_status_survives_leaf_and_maps_in_service(self):
        mapping = {401:('needs_authorization', 'http_access_denied'),
            403:('needs_authorization', 'http_access_denied'), 404:('unavailable', 'not_found'),
            410:('unavailable', 'not_found'), 429:('unavailable', 'rate_limited'),
            503:('unavailable', 'http_unavailable')}
        for code, expected in mapping.items():
            with self.subTest(code=code):
                self.responses = [(code, {}, b'unknown provider body')]
                with self.assertRaises(FetchError) as raised:
                    self.provider.resolve(URL, {})
                self.assertEqual(raised.exception.http_status, code)
                self.responses = [(code, {}, b'unknown provider body')]
                receipt = self.resolve()
                self.assertEqual((receipt.status, receipt.reason), expected)
                self.assert_clean()

    def test_script_template_hidden_and_generic_markdown_do_not_fake_content(self):
        for content in [
            '<script><div data-testid="user-message">u</div><div class="font-claude-response">a</div></script>',
            '<template><div data-testid="user-message">u</div><div class="font-claude-response">a</div></template>',
            '<div hidden><div data-testid="user-message">u</div><div class="font-claude-response">a</div></div>',
            '<div aria-hidden="true"><div data-testid="user-message">u</div><div class="font-claude-response">a</div></div>',
            '<div style="display: none"><div data-testid="user-message">u</div><div class="font-claude-response">a</div></div>',
            '<div data-testid="user-message">u</div><div class="standard-markdown">a</div>',
            '<div data-testid="user-message">u</div><div class="font-claude-response"></div>',
        ]:
            with self.subTest(content=content):
                self.responses = [(200, {}, ('<!doctype html><html><body>'+content+'</body></html>').encode())]
                self.assertEqual(self.resolve().status, 'unavailable')
                self.assert_clean()

    def test_one_role_or_malformed_html_is_not_conversation_success(self):
        for body in [b'<html><body><div data-testid="user-message">u</div></body></html>',
            PUBLIC.replace(b'</body>', b''), PUBLIC.replace(b'</div></div></main>', b'</main>'),
            b'<html><body><div class="font-claude-response">a</div></body></html>',
            PUBLIC.replace(b'Inspect the original page.', b'\xff')]:
            self.responses = [(200, {}, body)]
            self.assertEqual(self.resolve().status, 'unavailable')
            self.assert_clean()

    def test_canonical_mismatch_rejects_and_title_uses_only_header(self):
        self.responses = [(200, {}, PUBLIC.replace(b'555555555555', b'666666666666'))]
        self.assertEqual(self.resolve().status, 'unavailable')
        self.assert_clean()
        self.responses = [(200, {}, PUBLIC.replace(b'data-testid="page-header"', b'data-testid="unrelated"'))]
        self.assertIsNone(self.resolve().result.title)
        self.assert_clean()

    def test_network_and_page_size_bounds_clean_inspection_staging(self):
        for body, headers in [(PUBLIC*80, {}), (PUBLIC, {'Content-Length':str(len(PUBLIC)+10)})]:
            self.responses = [(200, headers, body)]
            receipt = self.resolve()
            self.assertNotEqual(receipt.status, 'ok')
            self.assert_clean()
        bounded = ClaudeProvider(self.fetcher, self.locators, clock=self.clock, max_page_bytes=100)
        self.responses = [(200, {}, PUBLIC)]
        with self.assertRaises(ProviderResolutionError) as error:
            bounded.resolve(URL, {})
        self.assertEqual(error.exception.reason, 'unavailable')
        self.assert_clean()

    def test_private_dns_redirect_and_https_downgrade_rejected_before_connection(self):
        self.fetcher.resolver = lambda h, p: ('127.0.0.1',)
        self.assertEqual(self.resolve().status, 'failed')
        self.assertFalse(self.requests)
        self.fetcher.resolver = lambda h, p: (PUBLIC_IP,)
        for destination in ['https://127.0.0.1/private', 'http://claude.ai/share/test']:
            self.responses = [(302, {'Location':destination}, b'')]
            before = len(self.requests)
            self.assertEqual(self.resolve().status, 'failed')
            self.assertEqual(len(self.requests), before+1)
            self.assert_clean()

    def test_public_redirect_checks_dns_each_hop_and_can_return_original(self):
        dns = []
        self.fetcher.resolver = lambda host, port: dns.append((host, port)) or (PUBLIC_IP,)
        self.responses = [(302, {'Location':URL+'/'}, b''), (200, {}, PUBLIC)]
        self.assertEqual(self.resolve().status, 'ok')
        self.assertEqual(dns, [('claude.ai', 443), ('claude.ai', 443)])
        self.assertEqual(len(self.requests), 2)
        self.assert_clean()

    def test_authority_is_current_before_and_after_inspection(self):
        self.authority.allowed = False
        self.assertEqual(self.resolve().status, 'needs_authorization')
        self.assertFalse(self.requests)
        self.authority.allowed = True
        original = self.transport.open
        def revoke(url, addresses):
            response = original(url, addresses)
            self.authority.allowed = False
            return response
        self.transport.open = revoke
        receipt = self.resolve()
        self.assertEqual(receipt.status, 'needs_authorization')
        self.assertIsNone(receipt.result)
        self.assert_clean()

    def test_model_options_cannot_supply_host_context_or_credentials(self):
        receipt = self.service.resolve(URL, {'owner':'forged', 'credentials':'secret'})
        self.assertEqual(receipt.status, 'failed')
        self.assertFalse(self.requests)
        self.assert_clean()

    def test_matching_fallback_success_wins_after_real_leaf_200_failure(self):
        result = self.resolve().result
        class Fallback:
            def can_handle(inner, url):
                return True
            def resolve(inner, url, context):
                return replace(result, source='fallback')
        self.service.providers = ProviderRegistry({'claude': self.provider, 'fallback': Fallback()})
        self.responses = [(200, {}, (FIXTURES/'shell.html').read_bytes())]
        self.assertEqual(self.resolve().status, 'ok')
        self.assert_clean()

    def test_unknown_payload_and_typed_private_conflict_stays_unavailable(self):
        class PrivateFallback:
            def can_handle(inner, url):
                return True
            def resolve(inner, url, context):
                raise ProviderResolutionError('private')
        self.service.providers = ProviderRegistry({'claude':self.provider, 'fallback':PrivateFallback()})
        self.responses = [(200, {}, (FIXTURES/'unknown_states.html').read_bytes())]
        receipt = self.resolve()
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
        self.assert_clean()

    def test_candidate_failure_and_revocation_do_not_stage_or_adopt(self):
        result = self.resolve().result
        self.responses = [(403, {}, b'denied')]
        fetched, = self.service.fetch(result, ['original-html'])
        self.assertEqual(fetched.status, 'failed')
        self.assertIsNone(fetched.original)
        self.assert_clean()
        self.authority.allowed = False
        fetched, = self.service.fetch(result, ['original-html'])
        self.assertEqual(fetched.status, 'needs_authorization')
        self.assert_clean()

    def test_shorter_provider_expiry_and_inspection_expiry(self):
        provider = ClaudeProvider(self.fetcher, self.locators, clock=self.clock, link_ttl_seconds=30)
        result = provider.resolve(URL, {})
        self.assertEqual(instant(result.candidates[0].expires_at)-self.now, timedelta(seconds=30))
        self.now += timedelta(seconds=30)
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(result.candidates[0].locator, binding=self.binding)
        self.responses = [(200, {}, PUBLIC)]
        original = self.transport.open
        def delay(url, addresses):
            response = original(url, addresses)
            self.now += timedelta(seconds=31)
            return response
        self.transport.open = delay
        with self.assertRaises(FetchError):
            provider.resolve(URL, {})
        self.assert_clean()


if __name__ == '__main__':
    unittest.main()
