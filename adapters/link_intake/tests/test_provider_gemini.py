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
        self.assertEqual(t.calls, [])

    def test_canonical_turns_preserve_message_indices(self):
        p = gemini.parse_batchexecute(RAW, SID)
        self.assertEqual(p['turns'], [{'index': 0, 'message_indices': [0, 1]}, {'index': 1, 'message_indices': [2, 3]}])
