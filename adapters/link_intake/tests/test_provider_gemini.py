"""Authored deidentified protocol examples, never live acceptance evidence."""
from datetime import datetime, timezone
import hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from adapters.link_intake.providers import gemini
from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.errors import ProviderResolutionError
SID = 'deidentified01'
URL = 'https://gemini.google.com/share/' + SID
NOW = datetime(2026, 10, 13, tzinfo=timezone.utc)

def wire():

    def turn(n, prompt, answer):
        return [['test', 'r' + str(n)], None, [[prompt]], [[['c' + str(n), [answer], [None, [['https://example.org/reference', 'Example']]]]], [['example search']]], [1700000000, 0]]
    payload = [[None, [turn(1, '请解释表格。', '| A | B |\n|---|---|\n| 1 | 2 |'), turn(2, 'Show code', '```python\nprint(1)\n```')], [None, 'Example'], 'deidentified01', [1700000000, 0], {'unmapped_example': True}]]
    return (chr(41) + chr(93) + chr(125) + chr(39) + '\n' + json.dumps([['wrb.fr', 'ujx1Bf', json.dumps(payload, ensure_ascii=False)]], ensure_ascii=False)).encode()
RAW = wire()

class Response:
    status = 200
    headers = {}
    response_media_type = 'application/json'

    def __init__(self, raw):
        self.raw = raw

    def read(self, n):
        r, self.raw = (self.raw[:n], self.raw[n:])
        return r

    def close(self):
        pass

class Transport:

    def __init__(self):
        self.calls = []

    def open(self, url, addresses):
        self.calls.append(url)
        return Response(RAW)

class CaptureFetcher(SecureFetcher):

    def post(self, candidate, url, body):
        self.post_body = body
        return super().fetch(candidate, url)

    def bind_capture(self, candidate, url, stage):
        self.verify(stage)
        self.capture = (candidate, url, stage)

class GeminiTests(unittest.TestCase):

    def host(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        root.chmod(448)
        transport = Transport()
        fetcher = CaptureFetcher(root, clock=lambda: NOW, resolver=lambda *_: ('93.184.216.34',), transport=transport)
        loc = EphemeralLocators(HostBinding('test', 'ai', 'public'), clock=lambda: NOW)
        return (gemini.GeminiProvider(fetcher, loc, clock=lambda: NOW), fetcher, transport)

    def test_text_unicode_code_citation_and_raw_hash(self):
        p = gemini.parse_batchexecute(RAW, SID)
        self.assertEqual([m['role'] for m in p['messages']], ['user', 'model'] * 2)
        md = gemini.to_markdown(p)
        self.assertIn('请解释表格。', md)
        self.assertIn('```python\nprint(1)\n```', md)
        self.assertIn('https://example.org/reference', md)
        c = gemini.original_completeness(RAW, SID)
        self.assertEqual(c['source_snapshot_sha256'], hashlib.sha256(RAW).hexdigest())
        self.assertEqual(c['text']['observed'], 4)
        self.assertEqual(c['text']['status'], 'complete')
        self.assertIsNone(c['media']['expected'])
        self.assertEqual(c['media']['status'], 'unknown')

    def test_identity_null_shell_truncation_refuse(self):
        for raw, sid in [(RAW[:-5], SID), (RAW, 'different'), (json.dumps([['wrb.fr', 'ujx1Bf', None]]).encode(), SID), (b'<html>shell</html>', SID)]:
            with self.assertRaises(ProviderResolutionError):
                gemini.parse_batchexecute(raw, sid)

    def test_capture_exact_wire_single_request(self):
        provider, f, t = self.host()
        r = provider.resolve(URL, {'capture_original': True})
        c = r.candidates[0]
        self.assertEqual(c.mime, 'text/plain')
        self.assertEqual(c.candidate_id, 'original_wire')
        self.assertEqual(len(t.calls), 1)
        self.assertEqual((f.root / f.capture[2].name).read_bytes(), RAW)
        provider.validate_original(r, c, f.capture[2])
        self.assertEqual(provider.describe_original(r, c, f.capture[2])['text']['observed'], 4)

    def test_capture_failure_cleans_stage(self):
        provider, f, t = self.host()
        with patch.object(f, 'bind_capture', side_effect=FetchError('capture_refused')):
            with self.assertRaises(FetchError):
                provider.resolve(URL, {'capture_original': True})
        self.assertEqual(list(f.root.iterdir()), [])

    def test_shortener_recognized_without_unguarded_redirect(self):
        provider, f, t = self.host()
        self.assertTrue(provider.can_handle('https://share.gemini.google/test-token'))
        with self.assertRaises(ProviderResolutionError):
            provider.resolve('https://share.gemini.google/test-token', {'capture_original': True})
        self.assertEqual(t.calls, ['https://share.gemini.google/test-token'])
        self.assertEqual(list(f.root.iterdir()), [])

    def test_shortener_uses_private_effective_url_then_captures_rpc_wire(self):
        import io
        class R:
            def __init__(self,raw=b'',status=200,headers=None):
                self.status=status;self.headers=headers or {};self.raw=io.BytesIO(raw)
            def read(self,n):return self.raw.read(n)
            def close(self):pass
        class T:
            def __init__(self,location):self.location=location;self.calls=[]
            def open(self,url,addresses):
                self.calls.append(url)
                if url.startswith('https://share.gemini.google/'):
                    return R(status=302,headers={'location':self.location})
                return R(b'<html>routing only</html>')
            def open_post(self,url,addresses,**kw):self.calls.append(url);return R(RAW)
        provider,f,_=self.host()
        # Use the real shared capture/post port, not CaptureFetcher's fixture port.
        f=SecureFetcher(f.root,clock=lambda:NOW,resolver=lambda *_:('93.184.216.34',),transport=T(URL))
        provider=gemini.GeminiProvider(f,provider.locators,clock=lambda:NOW)
        r=provider.resolve('https://share.gemini.google/test-token',{'capture_original':True})
        self.assertEqual(r.canonical_url,URL)
        c=r.candidates[0]
        stage=f.fetch(c,provider.locators.resolve(c.locator,binding=provider.locators.binding))
        self.assertEqual((f.root/stage.name).read_bytes(),RAW)
        self.assertEqual(len(f.transport.calls),3)
        f.discard(stage)
        self.assertEqual(list(f.root.iterdir()),[])

    def test_shortener_rejects_nonshare_path_and_foreign_redirect_before_rpc(self):
        import io
        class R:
            status=302
            def __init__(self,url):self.headers={'location':url}
            def read(self,n):return b''
            def close(self):pass
        class T:
            def __init__(self,target):self.target=target;self.calls=[]
            def open(self,url,addresses):
                self.calls.append(url)
                if len(self.calls)==1:return R(self.target)
                return Response(b'public page')
            def open_post(self,*a,**kw):raise AssertionError('non-share reached RPC')
        for target in ('https://gemini.google.com/app/private','https://evil.example/share/'+SID):
            provider,f,_=self.host()
            t=T(target);f=SecureFetcher(f.root,clock=lambda:NOW,resolver=lambda *_:('93.184.216.34',),transport=t)
            provider=gemini.GeminiProvider(f,provider.locators,clock=lambda:NOW)
            with self.assertRaises((ProviderResolutionError,FetchError)):
                provider.resolve('https://share.gemini.google/test-token',{'capture_original':True})
            self.assertLessEqual(len(t.calls),2)
            self.assertEqual(list(f.root.iterdir()),[])

    def test_canonical_turns_preserve_message_indices(self):
        p = gemini.parse_batchexecute(RAW, SID)
        self.assertEqual(p['turns'], [{'index': 0, 'message_indices': [0, 1]}, {'index': 1, 'message_indices': [2, 3]}])
