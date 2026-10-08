"""Synthetic native DOM over real local HTTP; no live Gemini/account calls."""
from collections import deque
from datetime import datetime, timedelta, timezone
from dataclasses import replace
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

from adapters.link_intake.providers.gemini import GeminiProvider, parse_share_page
from adapters.link_intake.contracts import LINK_TTL_SECONDS, SHARE_TTL_SECONDS, instant
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import AuthorizationError, HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry

SCRATCH = Path('/private/tmp/ah-qle-gesem9')
FIXTURES = Path(__file__).parent / 'fixtures' / 'gemini'
URL = 'https://gemini.google.com/share/abcxyz'
SHORT = 'https://g.co/gemini/share/abcxyz'
PUBLIC = (FIXTURES / 'public.html').read_bytes()
SHELL = (FIXTURES / 'shell.html').read_bytes()
UNKNOWN = (FIXTURES / 'unknown.html').read_bytes()


class LocalResponse:
    def __init__(self, response, connection):
        self.status = response.status
        self.headers = {k.lower(): v for k, v in response.getheaders()}
        self.response = response
        self.connection = connection

    def read(self, size):
        return self.response.read(size)

    def close(self):
        self.response.close()
        self.connection.close()


class LocalHTTPTransport:
    """Trusted fixture connection mapping; called only after SecureFetcher policy."""
    def __init__(self, port):
        self.port = port
        self.calls = []

    def open(self, url, addresses):
        if addresses != ('93.184.216.34',):
            raise AssertionError('policy must run before local transport')
        self.calls.append((url, addresses))
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        parsed = urlsplit(url)
        conn.request('GET', parsed.path + ('?' + parsed.query if parsed.query else ''))
        return LocalResponse(conn.getresponse(), conn)


class SyntheticAuthority:
    def __init__(self):
        self.allowed = True
        self.calls = []

    def authorize(self, selector, *, owner, task, resource, action):
        self.calls.append((selector, owner, task, resource, action))
        return self.allowed


class KnownAbsentDomain:
    """Synthetic local contract evidence, not actual domain ownership acceptance."""
    def find(self, material, binding):
        return None

    def resolve(self, opaque_ref, binding):
        return None


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH / 'tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'
        self.stage.mkdir(mode=0o700)
        self.routes = {}
        routes = self.routes

        class Handler(BaseHTTPRequestHandler):
            def do_GET(inner):
                queue = routes.get(inner.path, deque())
                status, body, headers = queue.popleft() if queue else (500, b'fixture missing', {})
                inner.send_response(status)
                inner.send_header('Content-Length', str(len(body)))
                for key, value in headers.items():
                    inner.send_header(key, value)
                inner.end_headers()
                try:
                    inner.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_http)
        self.now = datetime(2026, 10, 8, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.transport = LocalHTTPTransport(self.http.server_port)
        self.dns_calls = []

        def dns(host, port):
            self.dns_calls.append((host, port))
            return ('93.184.216.34',)

        self.fetcher = SecureFetcher(self.stage, resolver=dns, transport=self.transport,
                                     clock=self.clock, max_bytes=1024 * 1024)
        self.binding = HostBinding('synthetic-gemini-owner', 'synthetic-task', 'current-source')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.authority = SyntheticAuthority()
        self.retention = Retention(self.root / 'retained', self.authority,
                                   existing_records=KnownAbsentDomain())
        self.provider = GeminiProvider(self.fetcher, self.locators, clock=self.clock)
        self.service = LinkIntakeService(ProviderRegistry({'gemini': self.provider}), self.fetcher,
                                         None, self.retention, self.binding, self.locators,
                                         clock=self.clock)

    def close_http(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)

    def serve(self, *responses, path='/share/abcxyz'):
        self.routes[path] = deque(responses)

    def page(self, body=PUBLIC, status=200, headers=None):
        return status, body, headers or {'Content-Type': 'text/html; charset=utf-8'}

    def resolved(self):
        self.serve(self.page())
        result = self.service.resolve(URL)
        self.assertEqual((result.status, result.reason), ('ok', None))
        return result.result

    def test_public_native_constructor_page_leaf_registry_service(self):
        result = self.resolved()
        self.assertEqual((result.source, result.source_id, result.access, result.kind),
                         ('gemini', 'abcxyz', 'public', 'conversation'))
        self.assertEqual(result.title, 'Synthetic plant conversation')
        self.assertIsNone(result.author)
        self.assertIsNone(result.published_at)
        self.assertEqual(result.canonical_url, URL)
        self.assertEqual(len(result.candidates), 1)
        candidate = result.candidates[0]
        self.assertEqual((candidate.candidate_id, candidate.mime), ('original_html', 'text/html'))
        self.assertEqual(self.locators.resolve(candidate.locator, binding=self.binding), URL)
        serialized = result.to_dict()
        self.assertNotIn('sha256', json.dumps(serialized))
        self.assertNotIn('blob_ref', json.dumps(serialized))
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(self.transport.calls, [(URL, ('93.184.216.34',))])

    def test_expiry_24h_snapshot_60m_link_and_host_shorter_limit(self):
        result = self.resolved()
        self.assertEqual((instant(result.expires_at) - self.now).total_seconds(), SHARE_TTL_SECONDS)
        self.assertEqual((instant(result.candidates[0].expires_at) - self.now).total_seconds(), LINK_TTL_SECONDS)
        provider = GeminiProvider(self.fetcher, self.locators, clock=self.clock, link_ttl_seconds=90)
        self.serve(self.page())
        result = provider.resolve(URL, {})
        self.assertEqual((instant(result.candidates[0].expires_at) - self.now).total_seconds(), 90)
        self.now += timedelta(seconds=91)
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(result.candidates[0].locator, binding=self.binding)

    def test_short_url_real_redirect_policy_and_canonical(self):
        self.serve((302, b'', {'Location': URL}), path='/gemini/share/abcxyz')
        self.serve(self.page())
        result = self.service.resolve(SHORT)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.result.canonical_url, URL)
        self.assertEqual([x[0] for x in self.transport.calls], [SHORT, URL])
        self.assertEqual(self.dns_calls, [('g.co', 443), ('gemini.google.com', 443)])

    def test_url_scope_rejects_accounts_apps_credentials_and_impostors(self):
        for url in ('https://gemini.google.com/app/abcxyz', 'https://accounts.google.com/share/abcxyz',
                    'https://gemini.google.com.evil.test/share/abcxyz', 'http://gemini.google.com/share/abcxyz',
                    URL + '?token=secret', URL + '#fragment', URL + '/extra',
                    'https://user:pass@gemini.google.com/share/abcxyz',
                    'https://g.co/other/abcxyz', URL + '?unknown=value'):
            with self.subTest(url=url):
                self.assertFalse(self.provider.can_handle(url))
                with self.assertRaises(ProviderResolutionError) as raised:
                    self.provider.resolve(url, {})
                self.assertEqual(raised.exception.reason, 'unsupported')
        self.assertFalse(self.transport.calls)

    def test_tracking_query_normalizes_without_credentials(self):
        self.serve(self.page())
        result = self.service.resolve(URL + '?utm_source=synthetic&hl=en')
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.result.canonical_url, URL)
        self.assertEqual(self.transport.calls[0][0], URL)

    def test_host_context_does_not_select_owner_credentials_or_fake_bytes(self):
        self.serve(self.page())
        result = self.provider.resolve(URL, {'owner': 'model', 'credentials': 'not-used', 'payload': SHELL})
        self.assertEqual(result.access, 'public')
        self.assertEqual(self.transport.calls[0][0], URL)
        self.assertEqual(self.service.resolve(URL, {'owner': 'model'}).status, 'failed')

    def test_shell_unknown_json_and_malformed_are_unavailable_no_locator_or_stage(self):
        malformed = PUBLIC.replace(b'</share-turn-viewer>', b'', 1)
        script_spoof = b'<!doctype html><html><script>' + PUBLIC + b'</script></html>'
        for body in (SHELL, UNKNOWN, b'{"status":"PRIVATE","code":429}', b'not html',
                     malformed, script_spoof, b'<!doctype html><html><template>' + PUBLIC + b'</template></html>',
                     PUBLIC.replace(b'abcxyz', b'otherid')):
            with self.subTest(body=body[:60]):
                self.serve(self.page(body))
                with patch.object(self.locators, 'issue', wraps=self.locators.issue) as issue:
                    receipt = self.service.resolve(URL)
                self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))
                issue.assert_not_called()
                self.assertIsNone(receipt.original)
                self.assertEqual(list(self.stage.iterdir()), [])

    def test_parser_requires_turn_content_not_only_generic_metadata(self):
        for body in (PUBLIC.replace(b'user-query', b'generic-query'),
                     PUBLIC.replace(b'model-response-text', b'generic-response').replace(b'message-content', b'generic-content'),
                     PUBLIC.replace(b'chat-history', b'generic-history')):
            with self.subTest(body=body[:30]):
                with self.assertRaises(ProviderResolutionError) as raised:
                    parse_share_page(body, 'abcxyz')
                self.assertEqual(raised.exception.reason, 'unavailable')
        parsed = parse_share_page(PUBLIC, 'abcxyz')
        self.assertEqual(parsed, 'Synthetic plant conversation')

    def test_user_nested_response_and_hidden_turns_cannot_supply_model_content(self):
        bodies = (
            b'<!doctype html><html><body><div class="chat-history"><share-turn-viewer>'
            b'<user-query><div class="message-content">user text only</div></user-query>'
            b'</share-turn-viewer></div></body></html>',
            PUBLIC.replace(b'class="chat-history"', b'class="chat-history" hidden'),
            PUBLIC.replace(b'class="model-response-text"', b'class="model-response-text" hidden')
                  .replace(b'class="message-content"', b'class="message-content" hidden'),
        )
        for body in bodies:
            with self.subTest(body=body[:60]), self.assertRaises(ProviderResolutionError):
                parse_share_page(body, 'abcxyz')

    def test_invalid_optional_title_preserves_available_original(self):
        self.serve(self.page(PUBLIC.replace(b'Synthetic plant conversation', b'x' * 5000)))
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        self.assertIsNone(receipt.result.title)
        self.assertEqual(receipt.result.candidates[0].mime, 'text/html')

    def test_user_text_private_deleted_rate_words_do_not_classify_source(self):
        body = PUBLIC.replace(b'What plant is this?', b'PRIVATE DELETED RATE_LIMITED Sign in')
        self.serve(self.page(body))
        self.assertEqual(self.service.resolve(URL).status, 'ok')

    def test_known_actual_http_statuses_propagate_and_service_maps_no_failed_staging(self):
        for code, expected in ((401, ('needs_authorization', 'http_access_denied')),
                               (403, ('needs_authorization', 'http_access_denied')),
                               (404, ('unavailable', 'not_found')), (410, ('unavailable', 'not_found')),
                               (429, ('unavailable', 'rate_limited')), (503, ('unavailable', 'http_unavailable'))):
            with self.subTest(code=code):
                self.serve(self.page(UNKNOWN, code), self.page(UNKNOWN, code))
                with self.assertRaises(FetchError) as raised:
                    self.provider.resolve(URL, {})
                self.assertEqual(raised.exception.http_status, code)
                receipt = self.service.resolve(URL)
                self.assertEqual((receipt.status, receipt.reason), expected)
                self.assertIsNone(receipt.original)
                self.assertEqual(list(self.stage.iterdir()), [])

    def test_matching_success_wins_over_payload_failure_and_conflicts_conservative(self):
        class Failure:
            def __init__(self, reason): self.reason = reason
            def can_handle(self, url): return True
            def resolve(self, url, context): raise ProviderResolutionError(self.reason)
        self.service.providers = ProviderRegistry({'failure': Failure('private'), 'gemini': self.provider})
        self.serve(self.page())
        self.assertEqual(self.service.resolve(URL).status, 'ok')
        self.service.providers = ProviderRegistry({'private': Failure('private'), 'gemini': self.provider})
        self.serve(self.page(SHELL))
        receipt = self.service.resolve(URL)
        self.assertEqual((receipt.status, receipt.reason), ('unavailable', 'unavailable'))

    def test_real_http_denial_does_not_preempt_matching_successful_fallback(self):
        alternate = GeminiProvider(self.fetcher, self.locators, clock=self.clock)
        self.service.providers = ProviderRegistry({'first': self.provider, 'gemini': alternate})
        self.serve(self.page(UNKNOWN, 403), self.page())
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.result.source, 'gemini')
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_current_authority_before_and_after_resolve_and_candidate_fetch(self):
        self.authority.allowed = False
        self.assertEqual(self.service.resolve(URL).status, 'needs_authorization')
        self.assertFalse(self.transport.calls)
        self.authority.allowed = True
        self.serve(self.page())
        original = self.provider.resolve
        def revoke(url, context):
            result = original(url, context)
            self.authority.allowed = False
            return result
        with patch.object(self.provider, 'resolve', side_effect=revoke):
            self.assertEqual(self.service.resolve(URL).status, 'needs_authorization')
        self.assertEqual(list(self.stage.iterdir()), [])
        self.authority.allowed = True
        resolution = self.resolved()
        self.authority.allowed = False
        calls = len(self.transport.calls)
        self.assertEqual(self.service.fetch(resolution, ['original_html'])[0].status, 'needs_authorization')
        self.assertEqual(len(self.transport.calls), calls)

    def test_private_redirect_dns_and_downgrade_rejected_before_local_connection(self):
        for target in ('https://127.0.0.1/private', 'https://169.254.169.254/metadata',
                       'http://gemini.google.com/share/abcxyz'):
            with self.subTest(target=target):
                self.serve((302, b'', {'Location': target}))
                before = len(self.transport.calls)
                with self.assertRaises(FetchError):
                    self.provider.resolve(URL, {})
                self.assertEqual(len(self.transport.calls), before + 1)
                self.assertEqual(list(self.stage.iterdir()), [])
        self.fetcher.resolver = lambda h, p: ('93.184.216.34', '10.0.0.1')
        calls = len(self.transport.calls)
        with self.assertRaises(FetchError): self.provider.resolve(URL, {})
        self.assertEqual(len(self.transport.calls), calls)

    def test_byte_limits_and_parser_bound_clean_up(self):
        self.fetcher.max_bytes = 64
        self.serve(self.page())
        with self.assertRaises(FetchError): self.provider.resolve(URL, {})
        self.assertEqual(list(self.stage.iterdir()), [])
        self.fetcher.max_bytes = 1024 * 1024
        provider = GeminiProvider(self.fetcher, self.locators, clock=self.clock, max_page_bytes=64)
        self.serve(self.page())
        with self.assertRaises(ProviderResolutionError): provider.resolve(URL, {})
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_optional_media_not_fetched_or_claimed_complete(self):
        body = PUBLIC.replace(b'</message-content>', b'<video src="https://127.0.0.1/private.mp4"></video></message-content>', 1)
        self.serve(self.page(body))
        receipt = self.service.resolve(URL)
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual([c.mime for c in receipt.result.candidates], ['text/html'])
        self.assertEqual(len(self.transport.calls), 1)
        self.assertNotIn('complete', json.dumps(receipt.to_dict()))

    def test_candidate_bytes_fetch_uses_secure_policy_and_no_material_before_core(self):
        resolution = self.resolved()
        self.serve(self.page())
        receipt = self.service.fetch(resolution, ['original_html'])[0]
        self.assertEqual(receipt.status, 'ok')
        self.assertIsNone(receipt.original)
        self.assertTrue(receipt.result.startswith('stage:'))
        self.assertEqual(next(self.stage.iterdir()).read_bytes(), PUBLIC)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(len(self.dns_calls), 2)

    def test_candidate_fetch_failure_has_no_partial_stage_or_material(self):
        resolution = self.resolved()
        self.serve(self.page(UNKNOWN, 403))
        receipt = self.service.fetch(resolution, ['original_html'])[0]
        self.assertEqual(receipt.status, 'failed')
        self.assertIsNone(receipt.original)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_actual_core_html_adoption_readback_and_revocation(self):
        self.start_core()
        resolution = self.resolved()
        final_body = PUBLIC.replace(b'Check the soil first.', b'Fresh synthetic final-page response.')
        self.serve(self.page(final_body))
        original_validate = GeminiProvider.validate_original
        with patch.object(GeminiProvider, 'validate_original', autospec=True,
                          side_effect=original_validate) as validators:
            fetched = self.service.fetch(resolution, ['original_html'])[0]
            self.assertEqual(fetched.status, 'ok')
            with patch.object(self.service.core, 'service', wraps=self.service.core.service) as calls:
                adopted = self.service.adopt(fetched.result)
            self.assertEqual(validators.call_count, 2)
        self.assertEqual(adopted.status, 'ok')
        self.assertEqual(adopted.original.mime, 'text/html')
        self.assertEqual(adopted.original.sha256, hashlib.sha256(final_body).hexdigest())
        self.assertEqual(adopted.original.source_ref['access'], 'public')
        self.assertEqual(set(calls.call_args.args[2]), {'staged_name', 'declared_mime', 'original_name', 'source_ref'})
        self.assertEqual(len(self.transport.calls), 2)
        reader = lambda material: (self.root / 'blobs' / material.blob_ref).read_bytes()
        self.assertEqual(self.service.read(adopted.result, reader), final_body)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.now += timedelta(days=2)
        self.assertEqual(self.service.gc(), 0)
        self.assertEqual(self.service.read(adopted.result, reader), final_body)
        self.authority.allowed = False
        with self.assertRaises(AuthorizationError): self.service.read(adopted.result, reader)

    def start_core(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start()
        self.addCleanup(env.stop)
        server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                            host_socket_path=self.root / 'host.sock', service_scopes={})
        server.start()
        self.addCleanup(server.stop)
        self.service.core = CoreClient(self.root / 'host.sock')

    def semantic_negative_pages(self):
        return (
            (FIXTURES / 'login.html').read_bytes(),
            (FIXTURES / 'private.html').read_bytes(),
            (FIXTURES / 'deleted.html').read_bytes(),
            PUBLIC.replace(b'abcxyz', b'otherid'),
            PUBLIC.replace(b'user-query', b'empty-role'),
            PUBLIC.replace(b'model-response-text', b'empty-response').replace(b'message-content', b'empty-content'),
            b'<!doctype html><html><body><article></article></body></html>',
            SHELL, UNKNOWN,
            PUBLIC.replace(b'</share-turn-viewer>', b'', 1),
            PUBLIC[:-20],
            PUBLIC + b'<unfinished',
        )

    def test_semantic_http200_refetch_refusals_no_rpc_material_or_retention(self):
        self.start_core()
        resolution = self.resolved()
        for body in self.semantic_negative_pages():
            with self.subTest(body=body[:60]):
                self.serve(self.page(body))
                with patch.object(self.service.core, 'service', wraps=self.service.core.service) as rpc, \
                     patch.object(self.retention, 'retain', wraps=self.retention.retain) as retain:
                    refused = self.service.fetch(resolution, ['original_html'])[0]
                self.assertEqual((refused.status, refused.reason), ('unavailable', 'unavailable'))
                self.assertIsNone(refused.original)
                self.assertIsNone(refused.result)
                rpc.assert_not_called()
                retain.assert_not_called()
                self.assertEqual(list(self.stage.iterdir()), [])
                self.assertFalse(self.service._staged)
                self.assertEqual(list((self.root / 'blobs').iterdir()), [])
                self.assertEqual(list((self.root / 'retained').iterdir()), [])

    def test_semantic_registry_reads_actual_stage_no_network_or_mutation(self):
        resolution = self.resolved()
        self.serve(self.page())
        candidate = resolution.candidates[0]
        stage = self.fetcher.fetch(candidate, URL)
        before = (stage, (self.stage / stage.name).stat(), (self.stage / stage.name).read_bytes())
        with patch.object(self.fetcher, 'fetch', side_effect=AssertionError('validator cannot fetch')), \
             patch.object(self.fetcher, 'discard', side_effect=AssertionError('validator cannot delete')):
            self.assertIsNone(self.service.providers.validate_original(resolution, candidate, stage))
        self.assertEqual(stage, before[0])
        self.assertEqual((self.stage / stage.name).stat(), before[1])
        self.assertEqual((self.stage / stage.name).read_bytes(), before[2])

    def test_semantic_pre_adopt_actual_replacement_stage_refused_without_effect(self):
        self.start_core()
        resolution = self.resolved()
        candidate = resolution.candidates[0]
        for body in self.semantic_negative_pages():
            with self.subTest(body=body[:60]):
                self.serve(self.page())
                token = self.service.fetch(resolution, ['original_html'])[0]
                self.assertEqual(token.status, 'ok')
                # Trusted fixture host installs independently acquired valid staging.
                # This is test preparation, never a refetch/write inside the validator.
                old_stage = self.service._staged[token.result]['stage']
                self.serve(self.page(body))
                final_stage = self.fetcher.fetch(candidate, URL)
                self.fetcher.discard(old_stage)
                self.service._staged[token.result]['stage'] = final_stage
                with patch.object(self.service.core, 'service', wraps=self.service.core.service) as rpc, \
                     patch.object(self.retention, 'retain', wraps=self.retention.retain) as retain:
                    refused = self.service.adopt(token.result)
                self.assertEqual((refused.status, refused.reason), ('unavailable', 'unavailable'))
                self.assertIsNone(refused.original)
                rpc.assert_not_called()
                retain.assert_not_called()
                self.assertEqual(list(self.stage.iterdir()), [])
                self.assertFalse(self.service._staged)
                self.assertEqual(list((self.root / 'blobs').iterdir()), [])
                self.assertEqual(list((self.root / 'retained').iterdir()), [])

    def test_semantic_trusted_source_and_canonical_identity_required(self):
        resolution = self.resolved()
        candidate = resolution.candidates[0]
        self.serve(self.page())
        stage = self.fetcher.fetch(candidate, URL)
        for changed in (replace(resolution, source='claude'),
                        replace(resolution, source_id='otherid'),
                        replace(resolution, canonical_url='https://gemini.google.com/share/otherid'),
                        replace(resolution, canonical_url='https://example.org/share/abcxyz')):
            with self.subTest(source=changed.source, canonical=changed.canonical_url), \
                 self.assertRaises(ProviderResolutionError) as raised:
                self.provider.validate_original(changed, candidate, stage)
            self.assertEqual(raised.exception.reason, 'unavailable')

    def test_semantic_malformed_trailing_payload_not_ignored(self):
        for body in (PUBLIC + b'<unfinished', PUBLIC + b'<!-- unfinished',
                     PUBLIC + b'outside document', PUBLIC + PUBLIC, PUBLIC[:-20]):
            with self.subTest(tail=body[-30:]), self.assertRaises(ProviderResolutionError):
                parse_share_page(body, 'abcxyz')

    def test_semantic_current_authority_after_parser_at_both_boundaries(self):
        self.start_core()
        resolution = self.resolved()
        original_parser = parse_share_page
        def revoke(body, share_id):
            result = original_parser(body, share_id)
            self.authority.allowed = False
            return result
        self.serve(self.page())
        with patch('adapters.link_intake.providers.gemini.parse_share_page', side_effect=revoke), \
             patch.object(self.service.core, 'service', wraps=self.service.core.service) as rpc:
            refused = self.service.fetch(resolution, ['original_html'])[0]
        self.assertEqual(refused.status, 'needs_authorization')
        self.assertIsNone(refused.result)
        rpc.assert_not_called()
        self.assertEqual(list(self.stage.iterdir()), [])
        self.authority.allowed = True
        self.serve(self.page())
        fetched = self.service.fetch(resolution, ['original_html'])[0]
        self.assertEqual(fetched.status, 'ok')
        with patch('adapters.link_intake.providers.gemini.parse_share_page', side_effect=revoke), \
             patch.object(self.service.core, 'service', wraps=self.service.core.service) as rpc, \
             patch.object(self.retention, 'retain', wraps=self.retention.retain) as retain:
            refused = self.service.adopt(fetched.result)
        self.assertEqual(refused.status, 'needs_authorization')
        self.assertIsNone(refused.original)
        rpc.assert_not_called()
        retain.assert_not_called()
        self.assertEqual(len(list(self.stage.iterdir())), 1)
        self.assertEqual(list((self.root / 'blobs').iterdir()), [])

    def test_semantic_refetch_json_truthful_headers_earlier_refusal(self):
        self.start_core()
        resolution = self.resolved()
        self.serve(self.page(b'{"status":"PRIVATE"}', headers={'Content-Type': 'application/json'}))
        with patch.object(self.service.core, 'service', wraps=self.service.core.service) as rpc, \
             patch.object(self.retention, 'retain', wraps=self.retention.retain) as retain:
            refused = self.service.fetch(resolution, ['original_html'])[0]
        self.assertEqual((refused.status, refused.reason), ('failed', 'representation_mismatch'))
        self.assertIsNone(refused.original)
        self.assertIsNone(refused.result)
        rpc.assert_not_called()
        retain.assert_not_called()
        self.assertEqual(list(self.stage.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
