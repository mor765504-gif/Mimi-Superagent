"""Bounded local snapshot GET and capture tests; no live availability claim."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers.claude import ClaudeProvider, snapshot_url
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.tests.test_provider_claude_snapshot import SID, snapshot
NOW = datetime(2026, 10, 13, tzinfo=timezone.utc)
URL = 'https://claude.ai/share/' + SID

class Response:
    response_media_type = 'application/json'

    def __init__(self, raw, status=200, headers=None):
        self.raw = raw
        self.status = status
        self.headers = headers or {}

    def read(self, n):
        raw, self.raw = (self.raw[:n], self.raw[n:])
        return raw

    def close(self):
        pass

class Transport:

    def __init__(self):
        self.raw = snapshot()
        self.status = 200
        self.calls = []
        self.headers = {}

    def open(self, url, addresses):
        self.calls.append(url)
        return Response(self.raw, self.status, self.headers)

class CaptureFetcher(SecureFetcher):

    def bind_capture(self, candidate, url, stage):
        self.verify(stage)
        self.capture = (candidate, url, stage)

class ClaudeTests(unittest.TestCase):

    def host(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        root.chmod(448)
        t = Transport()
        f = CaptureFetcher(root, clock=lambda: NOW, transport=t, resolver=lambda *_: ('93.184.216.34',))
        loc = EphemeralLocators(HostBinding('test', 'ai', 'public'), clock=lambda: NOW)
        return (ClaudeProvider(f, loc, clock=lambda: NOW), f, t)

    def test_snapshot_get_capture_same_bytes_single_request(self):
        p, f, t = self.host()
        r = p.resolve(URL, {'capture_original': True})
        c, url, stage = f.capture
        self.assertEqual(t.calls, [snapshot_url(SID)])
        self.assertEqual((f.root / stage.name).read_bytes(), snapshot())
        p.validate_original(r, c, stage)
        self.assertEqual(p.describe_original(r, c, stage)['source_snapshot_sha256'], hashlib.sha256(snapshot()).hexdigest())

    def test_observed_http_refusals_preserved_without_retry(self):
        for status in (401, 403, 429):
            p, f, t = self.host()
            t.status = status
            with self.assertRaises(FetchError) as got:
                p.resolve(URL, {'capture_original': True})
            self.assertEqual(got.exception.http_status, status)
            self.assertEqual(len(t.calls), 1)
            self.assertEqual(list(f.root.iterdir()), [])

    def test_unknown_shell_null_json_error_and_wrong_identity_clean_up(self):
        for raw in (b'<html>shell</html>', b'null', b'{"type":"error","error":{"type":"permission_error"}}', snapshot()[:-1]):
            p, f, t = self.host()
            t.raw = raw
            with self.assertRaises(ProviderResolutionError):
                p.resolve(URL, {'capture_original': True})
            self.assertEqual(list(f.root.iterdir()), [])

    def test_capture_binding_failure_cleans_up(self):
        p, f, t = self.host()
        with patch.object(f, 'bind_capture', side_effect=FetchError('capture_refused')):
            with self.assertRaises(FetchError):
                p.resolve(URL, {'capture_original': True})
        self.assertEqual(list(f.root.iterdir()), [])

    def test_dns_private_redirect_and_tamper_refused(self):
        p, f, t = self.host()
        f.resolver = lambda *_: ('127.0.0.1',)
        with self.assertRaises(FetchError):
            p.resolve(URL, {'capture_original': True})
        self.assertEqual(t.calls, [])
        p, f, t = self.host()
        t.status = 302
        t.headers = {'location': 'http://127.0.0.1/'}
        with self.assertRaises(FetchError):
            p.resolve(URL, {'capture_original': True})
        self.assertEqual(len(t.calls), 1)
        p, f, t = self.host()
        r = p.resolve(URL, {'capture_original': True})
        c, url, s = f.capture
        (f.root / s.name).write_bytes(b'changed')
        with self.assertRaises(FetchError):
            p.validate_original(r, c, s)

    def test_bad_urls_and_identity_candidate_refused(self):
        p, f, t = self.host()
        for url in ('https://claude.ai/chat/' + SID, URL + '?token=x', 'http://claude.ai/share/' + SID):
            self.assertFalse(p.can_handle(url))
        r = p.resolve(URL, {'capture_original': True})
        c, url, s = f.capture
        with self.assertRaises(ProviderResolutionError):
            p.validate_original(r, replace(c, mime='text/html'), s)

    def test_redirected_foreign_cross_snapshot_and_non_api_bytes_never_claim_requested_id(self):
        other='22222222-2222-2222-2222-222222222222'
        value=json.loads(snapshot());value.pop('snapshot_uuid',None)
        raw=json.dumps(value).encode()
        class Redirect(Transport):
            def __init__(self,target):super().__init__();self.target=target
            def open(self,url,addresses):
                self.calls.append(url)
                return Response(b'',302,{'location':self.target}) if len(self.calls)==1 else Response(raw)
        for target in ('https://example.org/unrelated.json',snapshot_url(other),URL):
            for capture in (True,False):
                p,f,_=self.host();f.transport=Redirect(target)
                with self.subTest(target=target,capture=capture),self.assertRaises((ProviderResolutionError,FetchError)):
                    p.resolve(URL,{'capture_original':capture})
                self.assertEqual(list(f.root.iterdir()),[])

    def test_noncapture_refetch_final_identity_is_revalidated(self):
        p,f,t=self.host();r=p.resolve(URL,{})
        c=r.candidates[0]
        stage=f.fetch(c,p.locators.resolve(c.locator,binding=p.locators.binding))
        bad=replace(stage,effective_url='https://example.org/unrelated.json')
        with self.assertRaises(ProviderResolutionError):p.validate_original(r,c,bad)

    def test_expected_api_url_without_snapshot_uuid_and_reordered_query_is_valid(self):
        p,f,t=self.host();value=json.loads(snapshot());value.pop('snapshot_uuid',None)
        t.raw=json.dumps(value).encode()
        r=p.resolve(URL,{'capture_original':True});c,url,stage=f.capture
        expected='https://claude.ai/api/chat_snapshots/'+SID+'?render_all_tools=true&rendering_mode=messages'
        p.validate_original(r,c,replace(stage,effective_url=expected))
