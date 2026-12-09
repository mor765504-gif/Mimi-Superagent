"""Actual shared mounted ASR paths; only provider I/O is a synthetic leaf."""
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0] = [str(ROOT), str(BACKEND), str(BACKEND/'core'), os.environ['UI26_NATIVE_ROOT']]
from asr_candidate import ASRCandidate, SCOPE, SELECTOR
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from adapters.capability_contracts import MaterialRef
from server.shared.ui26_host import create_application
from server.app import Request


class SharedNativeScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u26-asr-', dir='/tmp')
        self.state = Path(self.tmp.name).resolve()
        self.c = ASRCandidate(self.state)
        self.store = Store(self.state/'core.db', self.state/'blobs')
        self.mount()
        raw = io.BytesIO()
        with wave.open(raw, 'wb') as wav:
            wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed')); wav.writeframes(b'\x00\x01'*480)
        self.raw = raw.getvalue()
        self.prepared = {}

    def mount(self):
        self.host = CoreServiceHost(self.store, scopes={}, material_turn_verifier=self.c.verifier)
        self.app = create_application(self.host, root=ROOT, identity_for=self.c.identity,
            verify_session=lambda request: SELECTOR, native_for=lambda identity: None,
            selectors={SCOPE: SELECTOR}, native_session_stores={SCOPE: self.c.db}, **self.c.ports(self.host))
        self.c.start(self.app)

    def tearDown(self):
        self.c.close(); self.host.material_authority.close(); self.store.close(); self.tmp.cleanup()

    def call(self, operation, payload=None, *, sid='session-a'):
        status, result = self.app.handle(Request('GET' if operation=='jobs' else 'POST',
            '/api/features/asr/'+operation, {'session_id': [sid]} if operation=='jobs' else {}, {},
            payload if payload is not None else dict(session_id=sid, request_key='asr')))
        return status, result

    def prepare(self, sid='session-a'):
        status, upload = self.app.handle(Request('POST', '/api/features/attachments/upload', {}, {},
            dict(session_id=sid, request_key='audio', original_name='recording.wav', declared_mime='audio/wav',
                 content_base64=base64.b64encode(self.raw).decode())))
        self.assertEqual(status, 200, upload)
        registry = self.app.services['attachments']._registry(*SCOPE, mime='audio/wav')
        self.assertIs(registry.state.guard, self.c.mm.guard)
        self.assertEqual(registry.content(MaterialRef.from_dict(upload['material_ref'])), self.raw)
        status, result = self.call('prepare', dict(session_id=sid, request_key='asr', upload_request_key='audio',
            draft_id='draft-'+sid, draft_revision=1, material_ref=upload['material_ref'], options={}))
        self.assertEqual(status, 200, result); self.assertEqual(result['state'], 'prepared')
        self.assertEqual(self.c.provider.calls, 0)
        self.prepared[sid] = result
        return result

    def assert_denied(self, response):
        status, result = response
        self.assertTrue(status==403 or result.get('state')=='needs_authorization', result)
        self.assertNotIn('transcript_raw', json.dumps(result))

    def test_two_originals_explicit_submit_refresh_recovery_core_reopen_without_resubmit(self):
        for sid in ('session-a', 'session-b'): self.prepare(sid)
        for sid in self.prepared:
            before = self.prepared[sid]
            self.assert_denied(self.call('resume', sid=sid))
            status, done = self.call('submit', sid=sid)
            self.assertEqual(status, 200, done); self.assertEqual(done['state'], 'completed', done)
            self.assertEqual(done['material_ref'], before['material_ref'])
            self.assertEqual(done['attempt_id'], before['attempt_id'])
            row = self.app.services['asr']._row((*SCOPE, sid), 'asr')
            job, meta = self.c.mm.load(before['attempt_id'])
            self.assertEqual(job.task_ref, row['task_ref'])
            self.assertEqual(meta['processing_binding']['principal'], dict(owner=self.c.owner, chat=sid,
                profile=SCOPE[1], host='isolated-native-host', task=row['task_ref']))
            for op in ('resume', 'submit'):
                self.assertEqual(self.call(op, sid=sid)[1]['state'], 'completed')
            listed = self.call('jobs', sid=sid)[1]['jobs']
            self.assertEqual([r['attempt_id'] for r in listed], [before['attempt_id']])
            self.assertNotIn('capability_result', listed[0])
        self.assertEqual(self.c.provider.calls, 2)
        self.assertNotEqual(self.prepared['session-a']['attempt_id'], self.prepared['session-b']['attempt_id'])
        epoch = self.c.mm.guard.status()['store_epoch']
        with self.c.mm.guard.snapshot_fence(recovery_id='shared-a8', expected_epoch=epoch,
                mode='reject', deadline=time.monotonic()+5): pass
        for sid in self.prepared:
            self.assert_denied(self.call('resume', sid=sid))
            self.assertEqual(self.call('submit', sid=sid)[1]['attempt_id'], self.prepared[sid]['attempt_id'])
        self.c.ipc.stop(); self.c.app.services['ui26.asr_authority'].close(); self.host.material_authority.close()
        self.store.close(); self.store = Store(self.state/'core.db', self.state/'blobs')
        from hermes_state import SessionDB
        from deploy.mimi_cli.ui26_host import NativeSessionOwnership
        self.c.db.close(); self.c.db = SessionDB(self.state/'native-sessions.db')
        self.c.ownership = NativeSessionOwnership({SCOPE: self.c.db})
        self.mount()
        for sid in self.prepared:
            self.assert_denied(self.call('resume', sid=sid))
            self.assertEqual(self.call('submit', sid=sid)[1]['state'], 'completed')
        self.assertEqual(self.c.provider.calls, 2)

    def test_current_native_foreign_profile_and_unregistered_signer_deny(self):
        self.prepare()
        key = (self.c.owner, 'session-a', SCOPE[1]); pair = self.c.configured.pop(key)
        self.assert_denied(self.call('submit')); self.assertEqual(self.c.provider.calls, 0)
        self.c.configured[key] = pair
        self.c.db._execute_write(lambda conn: conn.execute("UPDATE sessions SET user_id='foreign' WHERE id='session-a'"))
        self.assert_denied(self.call('submit'))
        self.c.db._execute_write(lambda conn: conn.execute("UPDATE sessions SET user_id=?,profile_name='wrong' WHERE id='session-a'", (SCOPE[0],)))
        self.assert_denied(self.call('submit')); self.assertEqual(self.c.provider.calls, 0)

    def test_revoked_source_and_provider_return_mapping_cannot_publish(self):
        self.prepare()
        self.c.provider.after_request = lambda: self.c.configured.pop((self.c.owner, 'session-a', SCOPE[1]))
        self.assert_denied(self.call('submit')); self.assert_denied(self.call('resume'))
        self.assertEqual(self.c.provider.calls, 1)

    def test_signed_material_revocation_stays_terminal(self):
        before = self.prepare()
        self.assertEqual(self.call('submit')[1]['state'], 'completed')
        authority = self.app.services['ui26.asr_authority']
        source = authority._sources[before['attempt_id']]
        event = dict(source['consent'], event_id='explicit-stop', text='/stop')
        payload = dict(binding=source['binding'])
        signer = self.c.resolve(self.c.owner, 'session-a', SCOPE[1], index=0)
        receipt = self.host.material_authority.call('revoke', dict(payload=payload,
            credential=signer.issue(event, 'material_revoke', payload)), source['connection'])
        self.assertTrue(receipt['revoked'])
        for op in ('submit', 'resume'): self.assert_denied(self.call(op))
        self.assertEqual(self.c.provider.calls, 1)


if __name__ == '__main__': unittest.main()
