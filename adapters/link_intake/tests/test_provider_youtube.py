"""Offline parsing/security probes. Synthetic payloads are not live acceptance."""
import io
import hashlib
import os
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from adapters.link_intake.contracts import LinkResolution, instant
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from adapters.link_intake.providers.youtube import YouTubeProvider, YouTubeError
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreUnavailable
from dataclasses import replace

FIXTURES = Path(__file__).parent / 'fixtures' / 'youtube'
SCRATCH = '/tmp/assisthub-qle-20261007/resume-20261008/L-youtube/payload-adapt'
VIDEO_ID = 'BaW_jenozKc'
URL = 'https://www.youtube.com/watch?v=' + VIDEO_ID
NOW = datetime(2026, 10, 7, 0, 0, tzinfo=timezone.utc)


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
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def open(self, url, addresses):
        self.calls.append((url, addresses))
        return self.responses.pop(0)


def payload():
    text = (FIXTURES / 'public.html').read_text()
    return json.JSONDecoder().raw_decode(text.split(' = ', 1)[1])[0]


def page(value, assignment='var ytInitialPlayerResponse = '):
    return ('<html><script>' + assignment + json.dumps(value) + ';</script></html>').encode()


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = NOW
        self.clock = lambda: self.now
        self.binding = HostBinding('synthetic-owner', 'synthetic-task', 'synthetic-selector')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.transport = Transport([Response((FIXTURES / 'public.html').read_bytes())])
        self.dns_calls = []
        def dns(host, port):
            self.dns_calls.append((host, port))
            return ['93.184.216.34']
        self.fetcher = SecureFetcher(self.root, resolver=dns, transport=self.transport, clock=self.clock)
        self.provider = YouTubeProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)

    def resolve_payload(self, value, assignment='var ytInitialPlayerResponse = '):
        self.transport.responses = [Response(page(value, assignment))]
        return self.provider.resolve(URL, {})

    def assert_error(self, reason, *, value=None, fixture=None):
        if fixture:
            self.transport.responses = [Response((FIXTURES / (fixture + '.html')).read_bytes())]
        elif value is not None:
            self.transport.responses = [Response(page(value))]
        error_type = ProviderResolutionError if reason in ('private','deleted','rate_limited','unavailable') else YouTubeError
        with self.assertRaises(error_type) as caught:
            self.provider.resolve(URL, {})
        if error_type is ProviderResolutionError:
            self.assertIs(type(caught.exception), ProviderResolutionError)
            self.assertEqual(caught.exception.reason, reason)
            self.assertEqual(str(caught.exception), 'provider_resolution_failed')
        else:
            self.assertEqual(str(caught.exception), 'youtube_' + reason)
        self.assertEqual(list(self.root.iterdir()), [])
        return caught.exception

    def test_canonical_fixture_inputs_and_no_network_can_handle(self):
        for row in json.loads((FIXTURES / 'canonical.json').read_text()):
            with self.subTest(url=row['url']):
                self.assertTrue(self.provider.can_handle(row['url']))
                self.assertFalse(self.transport.calls)
        for row in json.loads((FIXTURES / 'canonical.json').read_text()):
            self.transport.responses = [Response((FIXTURES / 'public.html').read_bytes())]
            r = self.provider.resolve(row['url'], {})
            self.assertEqual(r.canonical_url, row['canonical_url'])
            self.assertEqual(self.transport.calls[-1][0], row['canonical_url'])

    def test_invalid_hosts_paths_ids_credentials_and_duplicate_ids(self):
        for url in (None, {}, 'https://youtube.com.evil.test/watch?v='+VIDEO_ID,
                    'https://evil.youtube.com/watch?v='+VIDEO_ID,
                    'https://www.youtube.com/watch?v=short',
                    URL+'&v=other_ID123', URL+'&token=secret',
                    URL+'#cookie', 'https://u:p@youtube.com/watch?v='+VIDEO_ID,
                    'https://youtu.be/'+VIDEO_ID+'/extra',
                    'https://www.youtube.com/playlist?list=synthetic',
                    'https://www.youtube.com/shorts/'+VIDEO_ID+'/extra',
                    'https://www.youtube.com:444/watch?v='+VIDEO_ID):
            with self.subTest(url=url):
                self.assertFalse(self.provider.can_handle(url))
                with self.assertRaises(YouTubeError):
                    self.provider.resolve(url, {})
        self.assertFalse(self.transport.calls)

    def test_real_payload_metadata_and_representations_opaque_only(self):
        r = self.provider.resolve(URL, {})
        self.assertEqual((r.source, r.source_id, r.kind, r.access), ('youtube', VIDEO_ID, 'video', 'public'))
        self.assertEqual(r.title, 'Synthetic snow 雪 }; title')
        self.assertEqual(r.author, 'Fixture channel')
        # A date-only platform value has no exact instant: preserve unknown.
        self.assertIsNone(r.published_at)
        self.assertEqual(instant(r.expires_at) - NOW, timedelta(hours=24))
        self.assertEqual([(c.candidate_id,c.kind,c.mime) for c in r.candidates],
                         [('watch-page','web','text/html'), ('format-18','video','video/mp4'),
                          ('format-137','video','video/mp4'), ('format-140','audio','audio/mp4'),
                          ('format-251','audio','audio/webm')])
        wire = json.dumps(r.to_dict())
        for secret in ('SYNTHETIC_ONLY', 'videoplayback', 'googlevideo', 'sig=', 'sha256', 'blob_ref', 'material_ref'):
            self.assertNotIn(secret, wire)
        self.assertEqual(LinkResolution.from_dict(r.to_dict()), r)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_exact_publication_instant_and_missing_optional_metadata(self):
        p = payload()
        p['microformat']['playerMicroformatRenderer']['publishDate'] = '2026-10-06T15:30:00+08:00'
        self.assertEqual(self.resolve_payload(p).published_at, '2026-10-06T15:30:00+08:00')
        del p['videoDetails']['title']; del p['videoDetails']['author']; del p['microformat']
        r = self.resolve_payload(p)
        self.assertIsNone(r.title); self.assertIsNone(r.author); self.assertIsNone(r.published_at)

    def test_provider_shorter_expiry_and_vault_binding(self):
        r = self.provider.resolve(URL, {})
        audio = next(c for c in r.candidates if c.candidate_id == 'format-140')
        self.assertEqual(instant(audio.expires_at), NOW + timedelta(minutes=15))
        self.assertEqual(instant(r.candidates[1].expires_at), NOW + timedelta(minutes=30))
        self.assertEqual(instant(r.candidates[0].expires_at), NOW + timedelta(hours=1))
        raw = self.locators.resolve(audio.locator, binding=self.binding)
        self.assertIn('SYNTHETIC_ONLY', raw)
        with self.assertRaises(Exception):
            self.locators.resolve(audio.locator, binding=HostBinding('other','task','selector'))
        self.now += timedelta(minutes=15)
        with self.assertRaises(Exception):
            self.locators.resolve(audio.locator, binding=self.binding)

    def test_streaming_relative_expiry_shortens_even_unsigned_urls(self):
        p = payload(); p['streamingData']['expiresInSeconds'] = '120'
        r = self.resolve_payload(p)
        self.assertTrue(all(instant(c.expires_at) == NOW+timedelta(seconds=120) for c in r.candidates[1:]))

    def test_private_playable_is_explicit_never_default_public(self):
        p = payload(); p['videoDetails']['isPrivate'] = True
        r = self.resolve_payload(p)
        self.assertEqual(r.access, 'private')
        p['videoDetails'].pop('isPrivate')
        self.assert_error('access_unknown', value=p)
        p['videoDetails']['isPrivate'] = 'false'
        self.assert_error('access_unknown', value=p)

    def test_unlisted_page_conservatively_private(self):
        p = payload(); p['microformat']['playerMicroformatRenderer']['isUnlisted'] = True
        self.assertEqual(self.resolve_payload(p).access, 'private')

    def test_private_deleted_unavailable_rate_limit_and_bot_fixtures(self):
        for fixture,reason in [('private','private'),('deleted','deleted'),('unavailable','unavailable'),
                               ('rate_limit','rate_limited'),('bot_challenge','authentication_required')]:
            with self.subTest(fixture=fixture):
                self.assert_error(reason, fixture=fixture)
        self.assertEqual(self.locators._entries, {})

    def test_http_429_403_404_are_honest_sanitized_and_close(self):
        for status in (429, 403, 404):
            response = Response(b'raw cookie=SYNTHETIC_SECRET', status=status)
            self.transport.responses = [response]
            with self.assertRaises(FetchError) as caught:
                self.provider.resolve(URL, {})
            self.assertEqual(caught.exception.http_status, status)
            self.assertEqual(str(caught.exception), 'http_failed')
            self.assertEqual(response.read_sizes, [])
            self.assertTrue(response.closed)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_unknown_status_wrong_id_and_malformed_payload_no_locators(self):
        p = payload(); p['videoDetails']['videoId'] = 'other_ID123'
        self.assert_error('video_id_mismatch', value=p)
        p = payload(); p['playabilityStatus']['status'] = 'NEW_UNKNOWN_STATUS'
        self.assert_error('unavailable', value=p)
        for body in (b'<html>consent form</html>', b'<script>var ytInitialPlayerResponse = {bad</script>', b'\xff'):
            self.transport.responses = [Response(body)]
            self.assert_error('payload_unsupported')
        self.assertEqual(self.locators._entries, {})

    def test_window_assignment_json_strings_and_braces_parse_without_eval(self):
        p = payload(); p['videoDetails']['title'] = 'quoted " }; { Unicode 雪'
        r = self.resolve_payload(p, 'window["ytInitialPlayerResponse"] = ')
        self.assertEqual(r.title, p['videoDetails']['title'])
        r = self.resolve_payload(p, 'window.ytInitialPlayerResponse = ')
        self.assertEqual(r.source_id, VIDEO_ID)

    def test_conflicting_multiple_responses_fail_closed(self):
        p = payload(); q = payload(); q['videoDetails']['isPrivate'] = True
        self.transport.responses = [Response(page(p)+page(q))]
        self.assert_error('payload_ambiguous')

    def test_page_every_hop_policy_and_https_downgrade(self):
        for location,addresses in [('http://www.youtube.com/blocked',['93.184.216.34']),
                                   ('https://169.254.169.254/latest',['93.184.216.34'])]:
            redirect = Response(status=302, headers={'location':location})
            self.transport.responses = [redirect]
            self.assert_error('page_fetch_failed')
            self.assertTrue(redirect.closed)
        self.fetcher.resolver = lambda host,port:['93.184.216.34','10.0.0.1']
        self.transport.calls.clear()
        self.assert_error('page_fetch_failed')
        self.assertFalse(self.transport.calls)

    def test_page_size_limit_interrupt_cleanup_and_bounded_reads(self):
        response = Response(b'x' * (4*1024*1024+1))
        self.transport.responses = [response]
        self.assert_error('page_fetch_failed')
        self.assertTrue(response.closed)
        self.assertTrue(all(0 < n <= 65536 for n in response.read_sizes))
        response = Response((FIXTURES/'public.html').read_bytes(), headers={'content-length':'99999999'})
        self.transport.responses = [response]
        self.assert_error('page_fetch_failed')
        self.assertEqual(response.read_sizes, [])
        response = Response()
        response.read = lambda size: (_ for _ in ()).throw(OSError('signed-url?cookie=SECRET'))
        self.transport.responses = [response]
        self.assert_error('page_fetch_failed')

    def test_host_only_injection_missing_ports_refuses_without_network(self):
        empty = YouTubeProvider()
        with self.assertRaisesRegex(YouTubeError, 'youtube_host_configuration_required'):
            empty.resolve(URL, {'owner':'model-owner','credentials':'model-secret'})
        r = empty.resolve(URL, {'fetcher':self.fetcher,'locators':self.locators,'clock':self.clock})
        self.assertEqual(r.source_id, VIDEO_ID)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_direct_formats_keeps_real_watch_snapshot_not_fabricated_media(self):
        p = payload(); p['streamingData'] = {'adaptiveFormats':p['streamingData']['adaptiveFormats'][-3:]}
        r = self.resolve_payload(p)
        self.assertEqual([(c.kind,c.mime) for c in r.candidates], [('web','text/html')])
        self.assertEqual(self.locators.resolve(r.candidates[0].locator,binding=self.binding), URL)

    def test_expired_malformed_unsupported_and_duplicate_formats_skipped(self):
        p = payload(); data = p['streamingData']
        data['formats'][0]['url'] = 'https://cdn.googlevideo.com/videoplayback?expire=1&sig=SECRET'
        data['adaptiveFormats'][0]['url'] = 'https://cdn.googlevideo.com/videoplayback?expire=bad'
        data['adaptiveFormats'][1]['url'] = 'https://cdn.googlevideo.com/videoplayback?expire=1&expire=9999999999'
        data['adaptiveFormats'].append(dict(data['adaptiveFormats'][2]))
        data['adaptiveFormats'].extend([
            {'itag':91,'mimeType':'video/mp4','drmFamilies':['WIDEVINE'],'url':'https://cdn.googlevideo.com/videoplayback'},
            {'itag':92,'mimeType':'video/mp4','targetDurationSec':5,'url':'https://cdn.googlevideo.com/videoplayback'},
            {'itag':93,'mimeType':'application/json','url':'https://cdn.googlevideo.com/videoplayback'},
            {'itag':94,'mimeType':'audio/webm','url':'https://evil.test/videoplayback?sig=SECRET'},
        ])
        r = self.resolve_payload(p)
        self.assertEqual([c.candidate_id for c in r.candidates], ['watch-page','format-251'])

    def test_maximum_candidates_and_metadata_redaction(self):
        p = payload()
        p['videoDetails']['title'] = 'Synthetic https://cdn.googlevideo.com/a?sig=SECRET title\n'
        p['streamingData']['formats'] = [{'itag':i,'mimeType':'video/mp4','url':'https://cdn.googlevideo.com/videoplayback'} for i in range(100,200)]
        p['streamingData']['adaptiveFormats'] = []
        r = self.resolve_payload(p)
        self.assertEqual(len(r.candidates), 64)
        self.assertNotIn('SECRET', json.dumps(r.to_dict()))
        self.assertNotIn('sig=', json.dumps(r.to_dict()))

    def test_staging_root_replacement_refuses_before_any_network(self):
        original = self.root.with_name(self.root.name + '-original')
        self.root.rename(original)
        self.addCleanup(lambda: original.rmdir())
        self.root.mkdir(mode=0o700)
        self.assert_error('page_fetch_failed')
        self.assertFalse(self.transport.calls)

    def test_duplicate_privacy_keys_are_not_silently_defaulted_public(self):
        body = page(payload()).replace(b'"isPrivate": false', b'"isPrivate": true, "isPrivate": false')
        self.transport.responses = [Response(body)]
        self.assert_error('payload_unsupported')
        self.assertEqual(self.locators._entries, {})

    def test_expiry_during_page_download_never_issues_live_tokens(self):
        response = self.transport.responses[0]
        original_read = response.read
        def read(size):
            self.now = NOW + timedelta(hours=1)
            return original_read(size)
        response.read = read
        self.assert_error('page_fetch_failed')
        self.assertEqual(self.locators._entries, {})

    def test_page_staging_tamper_is_preserved_instead_of_deleting_unknown_bytes(self):
        original_verify = SecureFetcher.verify
        tampered = []
        def verify(fetcher, stage):
            if not tampered:
                (fetcher.root / stage.name).write_bytes(b'unknown replacement')
                tampered.append(stage.name)
            return original_verify(fetcher, stage)
        with patch.object(SecureFetcher, 'verify', verify), self.assertRaisesRegex(YouTubeError, 'youtube_page_cleanup_failed'):
            self.provider.resolve(URL, {})
        self.assertEqual((self.root / tampered[0]).read_bytes(), b'unknown replacement')
        self.assertEqual(self.locators._entries, {})

    def test_invalid_relative_expiry_and_live_payload_are_snapshot_only(self):
        for value in (0, -1, 'broken', True):
            p = payload(); p['streamingData']['expiresInSeconds'] = value
            r = self.resolve_payload(p)
            self.assertEqual([c.candidate_id for c in r.candidates], ['watch-page'])
        p = payload(); p['videoDetails']['isLiveContent'] = True
        self.assertEqual([c.candidate_id for c in self.resolve_payload(p).candidates], ['watch-page'])

    def test_service_registry_resolve_to_secure_fetch_boundary_no_adoption(self):
        class Authority:
            def authorize(self, *args, **kwargs): return True
        class Retention:
            authorize = Authority().authorize
        class NoCore:
            def service(self,*args,**kwargs): raise AssertionError('leaf must not call Core')
        service = LinkIntakeService(ProviderRegistry({'youtube':self.provider}),self.fetcher,NoCore(),
                                    Retention(),self.binding,self.locators,clock=self.clock)
        resolved = service.resolve('https://youtu.be/'+VIDEO_ID, {})
        self.assertEqual(resolved.status, 'ok')
        self.assertIsNone(resolved.original)
        self.transport.responses = [Response(b'synthetic audio bytes')]
        fetched = service.fetch(resolved.result, ['format-140'])[0]
        self.assertEqual(fetched.status, 'ok')
        self.assertTrue(fetched.result.startswith('stage:'))
        self.assertIsNone(fetched.original)
        self.assertEqual(self.transport.calls[-1][1], ('93.184.216.34',))
        self.assertEqual(len(list(self.root.iterdir())), 1)
        self.now += timedelta(minutes=15)
        self.assertEqual(service.gc(), 1)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_final_candidate_dns_redirect_and_expiry_are_checked_by_foundation(self):
        r = self.provider.resolve(URL, {})
        c = next(c for c in r.candidates if c.candidate_id == 'format-140')
        raw = self.locators.resolve(c.locator, binding=self.binding)
        self.transport.responses = [Response(status=302,headers={'location':'https://127.0.0.1/private'})]
        with self.assertRaisesRegex(ValueError, 'unsafe_address'):
            self.fetcher.fetch(c, raw)
        self.assertEqual(list(self.root.iterdir()), [])
        self.now += timedelta(minutes=15)
        with self.assertRaisesRegex(ValueError, 'candidate_expired'):
            self.fetcher.fetch(c, raw)


class YouTubeHTTPTests(unittest.TestCase):
    """Actual frozen registry/service boundary; no live requests or Core calls."""
    setUp = YouTubeTests.setUp

    def service(self, providers=None, authority=None):
        class Authority:
            def authorize(self, *args, **kwargs): return True
        class NoRecords:
            def find(self, *args): raise AssertionError('resolve must not retain')
            def resolve(self, *args): raise AssertionError('resolve must not read originals')
        class NoCore:
            def service(self, *args, **kwargs): raise AssertionError('resolve must not call Core')
        retention = Retention(self.root/'retention', authority or Authority(), existing_records=NoRecords())
        return LinkIntakeService(ProviderRegistry(providers or {'youtube':self.provider}),
                                 self.fetcher, NoCore(), retention, self.binding,
                                 self.locators, clock=self.clock)

    def assert_no_stage(self, service=None):
        self.assertFalse(any(path.name.startswith('stage-') for path in self.root.iterdir()))
        if service is not None:
            self.assertEqual(service._staged, {})

    def assert_failed_receipt(self, receipt, status, reason, service):
        self.assertEqual((receipt.phase, receipt.status, receipt.reason), ('resolve', status, reason))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertEqual(service._resolved, set())
        self.assertEqual(self.locators._entries, {})
        self.assert_no_stage(service)
        wire = json.dumps(receipt.to_dict())
        for private in ('SYNTHETIC_SECRET', 'cookie=', 'sig=', 'googlevideo', 'locator:', 'sha256', 'blob_ref'):
            self.assertNotIn(private, wire)

    def test_direct_http_propagates_only_literal_status_without_read_stage_or_secret(self):
        for status in (100, 401, 403, 404, 410, 429, 500, 503, 599):
            with self.subTest(status=status):
                response = Response(b'cookie=SYNTHETIC_SECRET&sig=SYNTHETIC_SECRET', status=status)
                self.transport.responses = [response]
                with self.assertRaises(FetchError) as caught:
                    self.provider.resolve(URL, {})
                error = caught.exception
                self.assertIs(type(error), FetchError)
                self.assertIs(type(error.http_status), int)
                self.assertEqual(error.http_status, status)
                self.assertEqual(error.args, ('http_failed',))
                self.assertNotIn('SYNTHETIC_SECRET', repr(error))
                self.assertTrue(response.closed)
                self.assertEqual(response.read_sizes, [])
                self.assertEqual(self.locators._entries, {})
                self.assert_no_stage()

    def test_actual_registry_service_http_receipts_match_frozen_mapping(self):
        for code,status,reason in [(401,'needs_authorization','http_access_denied'),
                                  (403,'needs_authorization','http_access_denied'),
                                  (404,'unavailable','not_found'), (410,'unavailable','not_found'),
                                  (429,'unavailable','rate_limited'), (500,'unavailable','http_unavailable'),
                                  (503,'unavailable','http_unavailable'), (599,'unavailable','http_unavailable')]:
            with self.subTest(code=code):
                response = Response(b'cookie=SYNTHETIC_SECRET', status=code)
                self.transport.responses = [response]
                service = self.service()
                receipt = service.resolve(URL, {})
                self.assert_failed_receipt(receipt, status, reason, service)
                self.assertTrue(response.closed)
                self.assertEqual(response.read_sizes, [])

    def test_invalid_typed_metadata_untyped_errors_and_causes_are_not_http(self):
        class IntLike(int): pass
        bad_values = (None, True, False, '403', 403.0, 99, 600, {}, [], float('nan'), IntLike(403))
        errors = []
        for value in bad_values:
            error = FetchError('403 cookie=SYNTHETIC_SECRET')
            # Bypass constructor sanitization deliberately: leaf must revalidate.
            error.http_status = value
            errors.append(error)
        class BrokenStatus(FetchError):
            def __getattribute__(self, name):
                if name == 'http_status': raise ValueError('cookie=SYNTHETIC_SECRET')
                return super().__getattribute__(name)
        errors.append(BrokenStatus('raw sig=SYNTHETIC_SECRET'))
        untyped = ValueError('http_failed 403 cookie=SYNTHETIC_SECRET')
        untyped.http_status = 403
        errors.append(untyped)
        wrapped = RuntimeError('wrapper cookie=SYNTHETIC_SECRET')
        wrapped.__cause__ = FetchError('http_failed', http_status=429)
        errors.extend([wrapped, FetchError('legacy_non_http_policy_failure')])
        for error in errors:
            with self.subTest(error_type=type(error).__name__):
                with patch.object(SecureFetcher, 'fetch', side_effect=error):
                    with self.assertRaisesRegex(YouTubeError, '^youtube_page_fetch_failed$'):
                        self.provider.resolve(URL, {})
                    service = self.service()
                    self.assert_failed_receipt(service.resolve(URL, {}), 'failed', 'resolution_failed', service)
        self.assertFalse(self.transport.calls)

    def test_actual_malformed_response_codes_are_not_coerced_or_guessed(self):
        class IntLike(int): pass
        for status in ('403', 403.0, True, 99, 600, None, IntLike(403)):
            with self.subTest(value=repr(status)):
                response = Response(b'cookie=SYNTHETIC_SECRET', status=status)
                self.transport.responses = [response]
                with self.assertRaisesRegex(YouTubeError, '^youtube_page_fetch_failed$'):
                    self.provider.resolve(URL, {})
                self.assertTrue(response.closed)
                self.assertEqual(response.read_sizes, [])
                self.transport.responses = [Response(status=status)]
                service = self.service()
                self.assert_failed_receipt(service.resolve(URL, {}), 'failed', 'resolution_failed', service)

    def test_every_host_wrapper_sanitizes_valid_typed_errors(self):
        for code in (401, 403, 404, 410, 429, 503):
            with self.subTest(code=code, wrapper='page'):
                error = FetchError('https://cdn.googlevideo.com/?sig=SYNTHETIC_SECRET cookie=SYNTHETIC_SECRET', http_status=code)
                with patch.object(SecureFetcher, 'fetch', side_effect=error):
                    with self.assertRaises(FetchError) as caught:
                        self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.args, ('http_failed',))
                self.assertEqual(caught.exception.http_status, code)
                self.assert_no_stage()
            with self.subTest(code=code, wrapper='cleanup'):
                self.transport.responses = [Response((FIXTURES/'public.html').read_bytes())]
                original_discard = SecureFetcher.discard
                def discard(fetcher, stage):
                    original_discard(fetcher, stage)
                    raise error
                with patch.object(SecureFetcher, 'discard', discard):
                    with self.assertRaises(FetchError) as caught:
                        self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.args, ('http_failed',))
                self.assertEqual(caught.exception.http_status, code)
                self.assert_no_stage()
            with self.subTest(code=code, wrapper='locator'):
                self.transport.responses = [Response((FIXTURES/'public.html').read_bytes())]
                with patch.object(self.locators, 'issue', side_effect=error):
                    with self.assertRaises(FetchError) as caught:
                        self.provider.resolve(URL, {})
                self.assertEqual(caught.exception.args, ('http_failed',))
                self.assertEqual(caught.exception.http_status, code)
                self.assertEqual(self.locators._entries, {})
                self.assert_no_stage()

    def test_successful_fallback_wins_and_broken_nonmatching_providers_are_isolated(self):
        class Nonmatching:
            def can_handle(self, url): return False
            def resolve(self, *args): raise AssertionError('must not resolve')
        class BrokenProbe:
            def can_handle(self, url): raise FetchError('raw cookie=SYNTHETIC_SECRET', http_status=403)
            def resolve(self, *args): raise AssertionError('must not resolve')
        class BrokenResolve:
            def can_handle(self, url): return True
            def resolve(self, *args): raise RuntimeError('sig=SYNTHETIC_SECRET')
        for code in (401,403,404,410,429,503):
            with self.subTest(code=code):
                self.transport.responses = [Response(status=code), Response((FIXTURES/'public.html').read_bytes())]
                fallback = YouTubeProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
                service = self.service({'skip':Nonmatching(), 'probe':BrokenProbe(), 'broken':BrokenResolve(),
                                        'primary':self.provider, 'youtube':fallback})
                receipt = service.resolve(URL, {})
                self.assertEqual(receipt.status, 'ok')
                self.assertEqual(receipt.result.source, 'youtube')
                self.assertEqual(receipt.result.access, 'public')
                self.assertIsNone(receipt.original)
                self.assert_no_stage(service)
                self.assertNotIn('SYNTHETIC_SECRET', json.dumps(receipt.to_dict()))

    def test_mixed_matching_failures_preserve_selected_actual_http_evidence(self):
        class UnrelatedFailure:
            def can_handle(self, url): return True
            def resolve(self, *args): raise RuntimeError('cookie=SYNTHETIC_SECRET')
        for codes,status,reason in [((404,429),'unavailable','rate_limited'),
                                   ((410,503),'unavailable','http_unavailable'),
                                   ((401,403),'needs_authorization','http_access_denied')]:
            for order in (codes, tuple(reversed(codes))):
                with self.subTest(order=order):
                    self.transport.responses = [Response(status=code) for code in order]
                    service = self.service({'broken':UnrelatedFailure(), 'first':self.provider,
                                            'second':YouTubeProvider(fetcher=self.fetcher,locators=self.locators,clock=self.clock)})
                    self.assert_failed_receipt(service.resolve(URL, {}), status, reason, service)

    def test_current_authority_refusal_blocks_http_and_fallback_and_rechecks_success(self):
        class Authority:
            def __init__(self, outcomes): self.outcomes = iter(outcomes); self.calls = 0
            def authorize(self, *args, **kwargs):
                self.calls += 1
                result = next(self.outcomes)
                if isinstance(result, Exception): raise result
                return result
        for outcome in (False, None, OSError('cookie=SYNTHETIC_SECRET')):
            authority = Authority([outcome])
            self.transport.calls.clear()
            service = self.service({'first':self.provider, 'youtube':self.provider}, authority)
            self.assert_failed_receipt(service.resolve(URL, {}), 'needs_authorization', 'current_authority_required', service)
            self.assertFalse(self.transport.calls)
            self.assertEqual(authority.calls, 1)
        self.transport.responses = [Response(status=403), Response((FIXTURES/'public.html').read_bytes())]
        authority = Authority([True, False])
        service = self.service({'first':self.provider, 'youtube':self.provider}, authority)
        receipt = service.resolve(URL, {})
        self.assertEqual((receipt.status,receipt.reason), ('needs_authorization','current_authority_required'))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertEqual(service._resolved, set())
        self.assertEqual(authority.calls, 2)
        self.assert_no_stage(service)
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(receipt.to_dict()))

    def test_private_deleted_rate_payloads_do_not_fabricate_http(self):
        for fixture,reason in [('private','private'), ('deleted','deleted'), ('unavailable','unavailable'),
                               ('rate_limit','rate_limited'), ('bot_challenge','authentication_required')]:
            with self.subTest(fixture=fixture):
                self.transport.responses = [Response((FIXTURES/(fixture+'.html')).read_bytes())]
                typed = reason != 'authentication_required'
                with self.assertRaises(ProviderResolutionError if typed else YouTubeError) as caught:
                    self.provider.resolve(URL, {})
                if typed:
                    self.assertIs(type(caught.exception), ProviderResolutionError)
                    self.assertEqual(caught.exception.reason, reason)
                    self.assertEqual(str(caught.exception), 'provider_resolution_failed')
                else:
                    self.assertEqual(str(caught.exception), 'youtube_'+reason)
                self.assertNotIsInstance(caught.exception, FetchError)
                self.assertFalse(hasattr(caught.exception, 'http_status'))
                self.transport.responses = [Response((FIXTURES/(fixture+'.html')).read_bytes())]
                service = self.service()
                status = 'needs_authorization' if reason == 'private' else 'unavailable' if typed else 'failed'
                self.assert_failed_receipt(service.resolve(URL, {}), status, reason if typed else 'resolution_failed', service)

    def test_non_http_policy_after_redirect_keeps_legacy_error_and_no_denied_target(self):
        redirect = Response(status=302, headers={'location':'https://169.254.169.254/private?sig=SYNTHETIC_SECRET'})
        self.transport.responses = [redirect]
        service = self.service()
        self.assert_failed_receipt(service.resolve(URL, {}), 'failed', 'resolution_failed', service)
        self.assertTrue(redirect.closed)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.transport.calls[0][1], ('93.184.216.34',))


class YouTubePayloadTests(unittest.TestCase):
    """Parsed HTTP 200 bytes through the actual leaf/fetcher/registry/service."""
    setUp = YouTubeTests.setUp
    service = YouTubeHTTPTests.service
    assert_no_stage = YouTubeHTTPTests.assert_no_stage
    assert_failed_receipt = YouTubeHTTPTests.assert_failed_receipt

    def test_parsed_http200_payloads_use_exact_typed_error_and_actual_receipts(self):
        for fixture,reason,status in [('private','private','needs_authorization'),
                                     ('deleted','deleted','unavailable'), ('rate_limit','rate_limited','unavailable'),
                                     ('unavailable','unavailable','unavailable')]:
            with self.subTest(fixture=fixture):
                response = Response((FIXTURES/(fixture+'.html')).read_bytes(), status=200)
                self.transport.responses = [response]
                with self.assertRaises(ProviderResolutionError) as caught:
                    self.provider.resolve(URL, {})
                error = caught.exception
                self.assertIs(type(error), ProviderResolutionError)
                self.assertIs(type(error.reason), str)
                self.assertEqual(error.reason, reason)
                self.assertEqual(str(error), 'provider_resolution_failed')
                self.assertEqual(repr(error), "ProviderResolutionError('provider_resolution_failed')")
                self.assertNotIsInstance(error, FetchError)
                self.assertFalse(hasattr(error, 'http_status'))
                self.assertTrue(response.closed)
                self.assertTrue(response.read_sizes)
                self.assert_no_stage()
                self.transport.responses = [Response((FIXTURES/(fixture+'.html')).read_bytes(), status=200)]
                service = self.service()
                self.assert_failed_receipt(service.resolve(URL, {}), status, reason, service)
                self.assertEqual(self.transport.calls[-1], (URL, ('93.184.216.34',)))

    def test_unknown_payload_is_conservative_and_raw_unsupported_stays_generic(self):
        for status,reason in [('FUTURE_STATUS','new provider state'), ('ERROR','Video unavailable'),
                             ('UNPLAYABLE','The uploader has limited availability')]:
            response = Response(page({'playabilityStatus':{'status':status,'reason':reason}}))
            self.transport.responses = [response]
            service = self.service()
            self.assert_failed_receipt(service.resolve(URL, {}), 'unavailable', 'unavailable', service)
        # No class mapping of malformed/raw page or bot/age/login to private/deleted.
        for body in (b'<html>cookie=SYNTHETIC_SECRET private deleted 429</html>',
                     b'<script>var ytInitialPlayerResponse={bad;</script>',
                     (FIXTURES/'bot_challenge.html').read_bytes(),
                     page({'playabilityStatus':{'status':'LOGIN_REQUIRED','reason':'Sign in to verify your age'}})):
            self.transport.responses = [Response(body)]
            service = self.service()
            self.assert_failed_receipt(service.resolve(URL, {}), 'failed', 'resolution_failed', service)

    def test_real_matching_leaf_fallback_success_wins_for_each_payload_failure(self):
        for fixture in ('private','deleted','rate_limit','unavailable','bot_challenge'):
            self.transport.responses = [Response((FIXTURES/(fixture+'.html')).read_bytes()),
                                        Response((FIXTURES/'public.html').read_bytes())]
            fallback = YouTubeProvider(fetcher=self.fetcher,locators=self.locators,clock=self.clock)
            service = self.service({'first':self.provider,'youtube':fallback})
            receipt = service.resolve(URL, {})
            self.assertEqual(receipt.status, 'ok')
            self.assertEqual(receipt.result.source, 'youtube')
            self.assertEqual(receipt.result.access, 'public')
            self.assertIsNone(receipt.original)
            self.assert_no_stage(service)
            self.assertNotIn('SYNTHETIC_SECRET', json.dumps(receipt.to_dict()))

    def test_actual_conflicting_or_unknown_leaf_failures_reduce_to_unavailable(self):
        cases = [('private','deleted'), ('private','rate_limit'), ('private','bot_challenge')]
        for fixtures in cases:
            for order in (fixtures, tuple(reversed(fixtures))):
                self.transport.responses = [Response((FIXTURES/(name+'.html')).read_bytes()) for name in order]
                service = self.service({'first':self.provider,
                                        'second':YouTubeProvider(fetcher=self.fetcher,locators=self.locators,clock=self.clock)})
                self.assert_failed_receipt(service.resolve(URL, {}), 'unavailable', 'unavailable', service)

    def test_current_authority_blocks_payload_and_rechecks_real_positive(self):
        class Authority:
            def __init__(self, outcomes): self.outcomes=iter(outcomes); self.calls=0
            def authorize(self,*args,**kwargs):
                self.calls += 1
                result=next(self.outcomes)
                if isinstance(result,Exception): raise result
                return result
        for refusal in (False,None,OSError('cookie=SYNTHETIC_SECRET')):
            self.transport.calls.clear()
            service = self.service(authority=Authority([refusal]))
            self.assert_failed_receipt(service.resolve(URL, {}), 'needs_authorization','current_authority_required',service)
            self.assertFalse(self.transport.calls)
        authority = Authority([True,False])
        self.transport.responses = [Response((FIXTURES/'public.html').read_bytes())]
        service = self.service(authority=authority)
        receipt = service.resolve(URL, {})
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','current_authority_required'))
        self.assertIsNone(receipt.result)
        self.assertIsNone(receipt.original)
        self.assertEqual(service._resolved,set())
        self.assertEqual(authority.calls,2)
        self.assert_no_stage(service)

    def test_native_injection_positive_preserves_real_optional_representations_and_ttl(self):
        p = payload()
        p['streamingData']['adaptiveFormats'].extend([
            {'itag':700,'mimeType':'application/json','url':'https://cdn.googlevideo.com/videoplayback'},
            {'itag':701,'mimeType':'audio/mp4','url':'https://cdn.googlevideo.com/videoplayback?expire=1'},
        ])
        self.transport.responses = [Response(page(p))]
        service = self.service({'youtube':YouTubeProvider()})
        # Native host configuration; no mocked provider stands in for this leaf.
        service = LinkIntakeService(service.providers,self.fetcher,service.core,service.retention,
                                    self.binding,self.locators,clock=self.clock,
                                    provider_context={'fetcher':self.fetcher,'locators':self.locators,'clock':self.clock})
        receipt = service.resolve('https://youtu.be/'+VIDEO_ID, {})
        self.assertEqual(receipt.status, 'ok')
        r = receipt.result
        self.assertIsNone(receipt.original)
        self.assertEqual(r.canonical_url,URL)
        self.assertEqual([(c.candidate_id,c.mime) for c in r.candidates],
                         [('watch-page','text/html'),('format-18','video/mp4'),('format-137','video/mp4'),
                          ('format-140','audio/mp4'),('format-251','audio/webm')])
        self.assertEqual(instant(r.expires_at)-NOW,timedelta(hours=24))
        self.assertEqual(instant(r.candidates[0].expires_at)-NOW,timedelta(hours=1))
        self.assertEqual(instant(r.candidates[3].expires_at)-NOW,timedelta(minutes=15))
        wire=json.dumps(receipt.to_dict())
        for secret in ('SYNTHETIC_ONLY','googlevideo','sig=', 'material_ref','blob_ref','sha256'):
            self.assertNotIn(secret,wire)
        self.assert_no_stage(service)


class YouTubeSemanticTests(unittest.TestCase):
    """Actual YouTube HTML semantics, local Core RPC/adoption, no live network."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/private/tmp/ah-qle-yosem9/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root/'stage'; self.stage.mkdir(mode=0o700)
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.stage)})
        env.start(); self.addCleanup(env.stop)
        self.server = CoreServer(self.root/'db', self.root/'blobs', self.root/'public.sock',
                                 host_socket_path=self.root/'host.sock', service_scopes={})
        self.server.start(); self.addCleanup(self.server.stop)
        self.client = CoreClient(self.root/'host.sock')
        class Authority:
            allowed = True
            def authorize(inner, *args, **kwargs): return inner.allowed
        class NoRecords:
            def find(inner, *args): return None
            def resolve(inner, *args): return None
        self.authority = Authority()
        self.binding = HostBinding('synthetic-owner','synthetic-task','synthetic-selector')
        self.clock = lambda: NOW
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.transport = Transport([])
        self.fetcher = SecureFetcher(self.stage, resolver=lambda h,p:['93.184.216.34'],
                                     transport=self.transport, clock=self.clock)
        self.provider = YouTubeProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        self.retention = Retention(self.root/'retained',self.authority,existing_records=NoRecords())
        self.service = LinkIntakeService(ProviderRegistry({'youtube':self.provider}),self.fetcher,self.client,
                                        self.retention,self.binding,self.locators,clock=self.clock)
        self.public = (FIXTURES/'public.html').read_bytes()

    def response(self, body, mime='text/html; charset=utf-8'):
        return Response(body, status=200, headers={'content-type':mime,'content-length':str(len(body))})

    def issued(self, body=None):
        self.transport.responses = [self.response(self.public if body is None else body)]
        receipt = self.service.resolve(URL,{})
        self.assertEqual(receipt.status,'ok')
        return receipt.result

    def fetch_html(self, resolution, body):
        self.transport.responses = [self.response(body)]
        return self.service.fetch(resolution,['watch-page'])[0]

    def negatives(self):
        wrong = payload(); wrong['videoDetails']['videoId'] = 'aaaaaaaaaaa'
        unknown = {'playabilityStatus':{'status':'UNKNOWN','reason':'unknown availability'}}
        return [
            ('wrong-identity',page(wrong), 'unavailable', 'unsupported'),
            ('login',b'<html><body>Please log in cookie=SYNTHETIC_SECRET</body></html>','unavailable','unsupported'),
            ('empty',b'',None,None),
            ('shell',b'<!doctype html><html><body><div id="player"></div></body></html>','unavailable','unsupported'),
            ('malformed',b'<html><script>var ytInitialPlayerResponse={bad};</script></html>','unavailable','unsupported'),
            ('truncated',page(payload()).split(b'"streamingData"',1)[0], 'unavailable','unsupported'),
            ('private',(FIXTURES/'private.html').read_bytes(),'needs_authorization','private'),
            ('deleted',(FIXTURES/'deleted.html').read_bytes(),'unavailable','deleted'),
            ('rate',(FIXTURES/'rate_limit.html').read_bytes(),'unavailable','rate_limited'),
            ('bot',(FIXTURES/'bot_challenge.html').read_bytes(),'unavailable','unavailable'),
            ('unknown',page(unknown),'unavailable','unavailable'),
        ]

    def assert_no_effect(self, receipt, rpc):
        self.assertIsNone(receipt.original)
        self.assertIsNone(receipt.result)
        rpc.assert_not_called()
        self.assertEqual(list(self.stage.iterdir()),[])
        self.assertEqual(list((self.root/'blobs').iterdir()),[])
        self.assertEqual(list(self.retention.root.iterdir()),[])
        wire = json.dumps(receipt.to_dict())
        for secret in ('SYNTHETIC_SECRET','SYNTHETIC_ONLY','cookie=','sig=','blob_ref','sha256'):
            self.assertNotIn(secret,wire)

    def test_supported_private_html_actual_core_adopt_readback_and_both_boundaries(self):
        p = payload(); p['videoDetails']['isPrivate'] = True
        original = page(p)
        r = self.issued(original)
        self.assertEqual(r.access,'private')
        with patch.object(self.client,'service',wraps=self.client.service) as rpc:
            fetched = self.fetch_html(r,original)
            self.assertEqual(fetched.status,'ok')
            self.assertIsNone(fetched.original)
            rpc.assert_not_called()
            entry = self.service._staged[fetched.result]
            before = (entry['stage'],r,r.candidates)
            calls = len(self.transport.calls)
            # Direct class method is not an instance callback and reads no network.
            method = YouTubeProvider.__dict__['validate_original']
            with patch.object(self.transport,'open',side_effect=AssertionError('no validator refetch')):
                self.assertIs(method(self.provider,r,entry['candidate'],entry['stage']),None)
                adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status,'ok')
            self.assertEqual(rpc.call_count,1)
            self.assertEqual(len(self.transport.calls),calls)
            self.assertEqual((entry['stage'],r,r.candidates),before)
            self.assertEqual(adopted.original.mime,'text/html')
            self.assertEqual(adopted.original.sha256,hashlib.sha256(original).hexdigest())
            self.assertEqual(adopted.original.source_ref['access'],'private')
            self.assertEqual(self.service.read(adopted.result,lambda m:(self.root/'blobs'/m.blob_ref).read_bytes()),original)
            self.assertEqual(list(self.stage.iterdir()),[])

    def test_http200_negative_fetch_refuses_token_rpc_original_and_clean_stage(self):
        r = self.issued()
        for name,body,status,reason in self.negatives():
            with self.subTest(name=name), patch.object(self.client,'service',wraps=self.client.service) as rpc:
                receipt = self.fetch_html(r,body)
                self.assertNotEqual(receipt.status,'ok')
                if status is not None:
                    self.assertEqual((receipt.status,receipt.reason),(status,reason))
                self.assert_no_effect(receipt,rpc)

    def test_pre_rpc_rechecks_actual_verified_stage_semantics_not_resolve_metadata(self):
        r = self.issued()
        for name,body,status,reason in self.negatives():
            if not body: continue  # host already refuses empty before any token
            with self.subTest(name=name), patch.object(self.client,'service',wraps=self.client.service) as rpc:
                fetched = self.fetch_html(r,self.public)
                self.assertEqual(fetched.status,'ok')
                entry = self.service._staged[fetched.result]
                # Supply a genuinely newly verified descriptor/bytes, so host
                # integrity alone succeeds and the second semantic pass is decisive.
                self.fetcher.discard(entry['stage'])
                self.transport.responses = [self.response(body)]
                entry['stage'] = self.fetcher.fetch(entry['candidate'],URL)
                receipt = self.service.adopt(fetched.result)
                self.assertEqual((receipt.status,receipt.reason),(status,reason))
                self.assert_no_effect(receipt,rpc)

    def test_constructor_context_injection_and_changed_inspection_bytes_are_supported(self):
        provider = YouTubeProvider()
        self.service = LinkIntakeService(ProviderRegistry({'youtube':provider}),self.fetcher,self.client,
                                        self.retention,self.binding,self.locators,clock=self.clock,
                                        provider_context={'fetcher':self.fetcher,'locators':self.locators,'clock':self.clock})
        r = self.issued()
        p = payload(); p['videoDetails']['title'] = 'Different valid stage title'
        body = page(p)
        fetched = self.fetch_html(r,body)
        self.assertEqual(fetched.status,'ok')
        adopted = self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok')
        self.assertEqual((self.root/'blobs'/adopted.original.blob_ref).read_bytes(),body)

    def test_validator_rejects_wrong_trusted_identity_and_private_scope_promotion(self):
        r = self.issued()
        self.transport.responses = [self.response(self.public)]
        c = r.candidates[0]
        stage = self.fetcher.fetch(c,URL)
        before = (stage,r,c,(self.stage/stage.name).read_bytes())
        for bad in (replace(r,source='other'),replace(r,source_id='aaaaaaaaaaa'),
                    replace(r,canonical_url='https://www.youtube.com/watch?v=aaaaaaaaaaa')):
            with self.assertRaises(ProviderResolutionError) as caught:
                self.provider.validate_original(bad,c,stage)
            self.assertIs(type(caught.exception),ProviderResolutionError)
            self.assertIn(caught.exception.reason,('unsupported','unavailable'))
        self.assertEqual((stage,r,c,(self.stage/stage.name).read_bytes()),before)
        self.fetcher.discard(stage)
        p = payload(); p['videoDetails']['isPrivate']=True
        receipt = self.fetch_html(r,page(p))
        self.assertEqual((receipt.status,receipt.reason),('needs_authorization','private'))
        self.assertEqual(list(self.stage.iterdir()),[])

    def test_current_authority_after_semantic_success_is_not_bypassed(self):
        r = self.issued()
        self.authority.allowed=False
        self.transport.responses=[self.response(self.public)]
        calls=len(self.transport.calls)
        receipt=self.service.fetch(r,['watch-page'])[0]
        self.assertEqual(receipt.status,'needs_authorization')
        self.assertEqual(len(self.transport.calls),calls)
        self.authority.allowed=True
        fetched=self.fetch_html(r,self.public)
        self.assertEqual(fetched.status,'ok')
        self.authority.allowed=False
        with patch.object(self.client,'service',wraps=self.client.service) as rpc:
            receipt=self.service.adopt(fetched.result)
            self.assertEqual(receipt.status,'needs_authorization')
            rpc.assert_not_called()
        self.assertEqual(len(list(self.stage.iterdir())),1)
        self.authority.allowed=True
        self.assertEqual(self.service.adopt(fetched.result).status,'ok')

    def test_optional_binary_survives_independent_html_refusal_without_relabel(self):
        r=self.issued()
        # Actual deterministic bytes satisfying existing MP4 signature checks;
        # no decoder/playback or live recording claim.
        binary=b'\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2'+b'\x00\x00\x00\x08mdat'
        self.transport.responses=[self.response(b'<html>login</html>'),self.response(binary,'video/mp4')]
        html,video=self.service.fetch(r,['watch-page','format-18'])
        self.assertNotEqual(html.status,'ok')
        self.assertEqual(video.status,'ok')
        adopted=self.service.adopt(video.result)
        self.assertEqual(adopted.status,'ok')
        self.assertEqual(adopted.original.mime,'video/mp4')
        self.assertEqual((self.root/'blobs'/adopted.original.blob_ref).read_bytes(),binary)

    def test_unknown_adoption_is_not_resubmitted_or_revalidated(self):
        r=self.issued()
        fetched=self.fetch_html(r,self.public)
        self.assertEqual(fetched.status,'ok')
        with patch.object(self.client,'service',side_effect=CoreUnavailable('synthetic uncertainty')) as rpc:
            first=self.service.adopt(fetched.result)
            second=self.service.adopt(fetched.result)
        self.assertEqual((first.status,second.status),('unknown','unknown'))
        self.assertEqual(rpc.call_count,1)
        self.assertEqual(len(list(self.stage.iterdir())),1)


    def test_unknown_status_text_does_not_supply_private_or_deleted_evidence(self):
        r = self.issued()
        for reason in ('This is a private video. Please sign in.', 'This video has been removed by the uploader.'):
            body = page({'playabilityStatus':{'status':'FUTURE_UNKNOWN_STATE','reason':reason}})
            with patch.object(self.client,'service',wraps=self.client.service) as rpc:
                receipt = self.fetch_html(r,body)
                self.assertEqual((receipt.status,receipt.reason),('unavailable','unavailable'))
                self.assert_no_effect(receipt,rpc)


if __name__ == '__main__':
    unittest.main()
