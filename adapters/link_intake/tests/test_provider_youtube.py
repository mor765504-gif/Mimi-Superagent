"""Offline parsing/security probes. Synthetic payloads are not live acceptance."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from adapters.link_intake.contracts import LinkResolution, instant
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from adapters.link_intake.providers.youtube import YouTubeProvider, YouTubeError

FIXTURES = Path(__file__).parent / 'fixtures' / 'youtube'
SCRATCH = '/tmp/assisthub-qle-20261007/L-youtube'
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
        with self.assertRaises(YouTubeError) as caught:
            self.provider.resolve(URL, {})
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
        for status,reason in [(429,'rate_limited'), (403,'access_denied'), (404,'unavailable')]:
            response = Response(b'raw cookie=SYNTHETIC_SECRET', status=status)
            self.transport.responses = [response]
            self.assert_error(reason)
            self.assertTrue(response.closed)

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


if __name__ == '__main__':
    unittest.main()
