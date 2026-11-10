"""Opt-in real local model against existing isolated native Core/App fixture."""
import base64
import os
from pathlib import Path
import unittest
if os.environ.get("MIMI_ASR_REAL_MODEL"):
    import test_native_authority as fixture
else:
    fixture = None
from deploy.mimi_cli.mimi_asr_features import LocalASRExecutor, LocalWhisperEngine


@unittest.skipUnless(os.environ.get('MIMI_ASR_REAL_MODEL'), 'requires local Whisper model and fixture paths')
class RealLocalCoreTest(fixture.NativeAuthorityTests if fixture else unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path.name in ("ui26_schema_attachments.sql", "ui26_schema_asr.sql"):
                return ""  # current Store already applied both migrations
            return original(path, *args, **kwargs)
        from deploy.mimi_cli.mimi_asr_features import NativeASRBrokerAdapter
        original_broker = fixture.BrokerServer
        def broker(path, authority, **kwargs):
            return original_broker(path, NativeASRBrokerAdapter(authority), **kwargs)
        with patch.object(Path, "read_text", read), patch.object(fixture, "BrokerServer", broker):
            super().setUp()

    def runTest(self):
        engine = LocalWhisperEngine(os.environ['MIMI_ASR_REAL_MODEL'])
        self.service.executor = LocalASRExecutor(self.authorized, engine)
        calls = []
        actual = engine.transcribe
        def counted(*args, **kwargs):
            calls.append(1)
            return actual(*args, **kwargs)
        engine.transcribe = counted
        self.materials.allowed_mimes = frozenset({'audio/wav', 'audio/webm'})
        for lang, expected, suffix, mime in [('en', 'hello world', 'wav', 'audio/wav'), ('zh', '你好世界', 'wav', 'audio/wav'), ('en-webm', 'hello world', 'webm', 'audio/webm')]:
            data = Path('/tmp/mimi-asr-'+lang.replace('-webm', '')+'.'+suffix).read_bytes()
            upload = self.ok('attachments/upload', dict(session_id='s', request_key='audio-'+lang,
                original_name=lang+'.'+suffix, declared_mime=mime, content_base64=base64.b64encode(data).decode()))
            prepared = self.ok('asr/prepare', dict(session_id='s', request_key='asr-'+lang,
                upload_request_key='audio-'+lang, draft_id='draft-'+lang, draft_revision=1,
                material_ref=upload['material_ref'], options={'language':lang.replace('-webm', '')}))
            payload = dict(session_id='s', request_key='asr-'+lang)
            result = self.ok('asr/submit', payload)
            self.assertEqual(result['state'], 'completed', result)
            cap = result['capability_result']
            self.assertIn(expected, cap['data']['transcript_raw'].lower())
            self.assertTrue(cap['evidence_refs'])
            self.assertEqual(cap['data']['items'][0]['material_ref'], upload['material_ref'])
            self.assertEqual(self.mm.load(prepared['attempt_id'])[0].provider, 'local-whisper')
            self.assertEqual(self.ok('asr/resume', payload)['state'], 'completed')
            self.assertEqual(self.ok('asr/submit', payload)['state'], 'completed')
        self.assertEqual(len(calls), 3)
        # Simulate loss of the submit response and restart the Core/App host.
        self.ipc.stop(); self.authorized.close(); self.core.material_authority.close()
        self.store.close(); self.store = fixture.Store(self.root/'core.db', self.root/'blobs')
        from unittest.mock import patch
        from deploy.mimi_cli.mimi_asr_features import NativeASRBrokerAdapter
        original_broker = fixture.BrokerServer
        with patch.object(fixture, 'BrokerServer', lambda path, authority, **kw: original_broker(path, NativeASRBrokerAdapter(authority), **kw)):
            self.mount()
        self.service.executor = LocalASRExecutor(self.authorized, engine)
        payload = dict(session_id='s', request_key='asr-en')
        self.assertEqual(self.ok('asr/resume', payload)['state'], 'needs_authorization')
        self.assertEqual(self.ok('asr/submit', payload)['state'], 'completed')
        self.assertEqual(len(calls), 3)
        self.native_db._execute_write(lambda conn: conn.execute("UPDATE sessions SET user_id=NULL WHERE id='s'"))
        status, _ = self.request('asr/resume', payload)
        self.assertGreaterEqual(status, 400)
        status, _ = self.request('asr/jobs', method='GET', query={'session_id':['wrong']})
        self.assertGreaterEqual(status, 400)
