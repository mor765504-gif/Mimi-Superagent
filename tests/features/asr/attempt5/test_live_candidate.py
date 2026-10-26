"""Focused local proof: synthetic account/audio/key + fake transport ONLY.

The client, account locking, U09/U10, Core/native authority and MM snapshot are
actual implementations. Never import runtime host config or call real transport.
"""
from copy import deepcopy
from datetime import datetime
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

from bootstrap import setup, stop_check
from live_candidate import LiveASRCandidate, make_client, short_wav

# All imports below select a new isolated native home BEFORE native imports.
_home = tempfile.TemporaryDirectory(prefix='u10-a5-import-', dir='/tmp')
setup(Path(_home.name)/'native-home')
from adapters.multimodal import production as p
from adapters.multimodal.providers.bailian import BailianBinding, BailianError
from adapters.multimodal.tests.bailian_fakes import binding_values
from account_usage import AccountUsageMirror, ExistingAccount, totals
from run_canary import api_journey
import httpx


def audio(seconds=0.01):
    raw = io.BytesIO()
    with wave.open(raw, 'wb') as wav:
        wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\x00\x01'*int(48000*seconds))
    return raw.getvalue()


class LiveCandidateTests(unittest.TestCase):
    def setUp(self):
        stop_check()
        self.tmp = tempfile.TemporaryDirectory(prefix='u10-a5-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        root = self.root/'canonical-account'; root.mkdir(mode=0o700)
        budget = p.MonthlyBudget(root)
        budget.reserve(task_ref='old-private-task', attempt_id='old-private-attempt', budget_ref=p.BUDGET_REF,
                       model_id='qwen3-vl-flash')
        budget.claim_dispatch('old-private-attempt')
        budget.record_once('old-private-attempt', {'old': 'private-usage'})
        self.account = ExistingAccount(root)
        self.before = deepcopy(self.account.snapshot())
        self.raw = audio()
        self.keys = self.sends = 0
        self.unknown = False
        self.transport = httpx.MockTransport(self.exchange)
        self.binding = BailianBinding(**binding_values(budget_ref=p.BUDGET_REF, data_policy=('audio',)))
        self.c = LiveASRCandidate(self.root/'new-test-host', self.build)
        self.addCleanup(self.c.close)

    def key(self, ref):
        self.keys += 1
        # Test request-time order: global claim AND identical local claim exist
        # before the fake key is read. Never print this fake key/header.
        attempt = self.c.provider.attempt
        account = self.account.snapshot()
        local = self.c.provider.usage_sink.journal.snapshot()
        self.assertTrue(account['attempts'][attempt]['dispatch_claimed'])
        self.assertEqual(local['attempts'][attempt], account['attempts'][attempt])
        return dict(key='FAKE-TEST-KEY', provider=self.binding.provider, region=self.binding.region,
                    workspace_id=self.binding.workspace_id)

    def exchange(self, request):
        self.sends += 1
        if self.unknown: raise TimeoutError('fake-transport-timeout')
        task = json.loads(request.content)
        self.assertEqual(task['model'], 'qwen3-asr-flash')
        self.assertEqual(request.url.path, '/compatible-mode/v1/chat/completions')
        return httpx.Response(200, json=dict(choices=[dict(message=dict(content='local transport result — unchanged'))],
                                           usage=dict(audio_seconds=0.01)), request=request)

    def build(self, mm):
        return make_client(self.binding, self.transport, self.key, AccountUsageMirror(self.account, mm))

    def task(self, attempt='direct-one', raw=None):
        import base64
        raw = raw or self.raw
        return dict(task_ref='direct-task', attempt_id=attempt, model_id='qwen3-asr-flash',
            data_category='audio', audio_seconds=short_wav(raw), payload=dict(messages=[dict(role='user',
            content=[dict(type='input_audio', input_audio=dict(data='data:audio/wav;base64,'+
                                                              base64.b64encode(raw).decode()))])]))

    def preserve_old(self):
        after = self.account.snapshot()
        self.assertEqual(after['attempts']['old-private-attempt'], self.before['attempts']['old-private-attempt'])
        self.assertEqual(after['usage']['old-private-attempt'], self.before['usage']['old-private-attempt'])
        self.assertNotIn('old-private-attempt', self.c.provider.usage_sink.journal.snapshot()['attempts'])

    def test_api_real_client_snapshot_reopen_readback_no_resend(self):
        inserted = []
        observed = {}
        result = api_journey(self.c, self.raw, explicit_submit=True,
            draft_insert=lambda **kw: inserted.append(kw) or dict(inserted=True),
            progress=lambda name, value: observed.update({name: value}))
        self.assertEqual(result['provider_outcome']['state'], 'completed', result)
        self.assertEqual(observed['provider_outcome'], result['provider_outcome'])
        self.assertEqual(result['persisted_readback']['capability_result'], result['provider_outcome']['capability_result'])
        self.assertEqual(result['persisted_readback']['capability_result']['data']['transcript_raw'],
                         'local transport result — unchanged')
        self.assertEqual((self.keys, self.sends), (1, 1))
        self.assertEqual(len(inserted), 1)
        self.assertEqual(inserted[0]['text'], 'local transport result — unchanged')
        self.assertEqual(self.c.db._read_all('SELECT id FROM messages'), [])
        attempt = result['prepared']['attempt_id']
        state = self.account.snapshot(); local = self.c.provider.usage_sink.journal.snapshot()
        self.assertEqual(local['attempts'][attempt], state['attempts'][attempt])
        self.assertEqual(local['usage'][attempt], state['usage'][attempt])
        self.assertEqual(self.c.mm.load(attempt)[0].usage_refs, ('usage:'+attempt,))
        self.assertIn('budget.json', result['snapshot']['files'])
        self.preserve_old()
        if os.environ.get('UI26_U10_A5_EVIDENCE'):
            import hashlib
            output = Path(os.environ['UI26_U10_A5_EVIDENCE'])
            (output/'local-positive.json').write_text(json.dumps(dict(
                evidence_level='isolated actual native/Core/U09/U10/client; fake transport and key; synthetic account/audio',
                bytes=len(self.raw), audio_sha256=hashlib.sha256(self.raw).hexdigest(),
                attempt_id=attempt, key_calls=self.keys, transport_calls=self.sends,
                account_totals=totals(self.account), journal_attempts=len(local['attempts']),
                same_reservation_usage=True, old_entries_preserved=True, native_messages=0,
                snapshot=result['snapshot'], provider_state=result['provider_outcome']['state']), indent=2)+'\n')

    def test_global_deny_before_key_even_when_local_empty(self):
        self.account.block_quota()
        prepared = self.c.prepare(self.raw)
        result = self.c.operation('submit')
        self.assertNotEqual(result['state'], 'completed')
        self.assertEqual((self.keys, self.sends), (0, 0))
        local = self.c.provider.usage_sink.journal.snapshot()
        self.assertEqual(local['attempts'], {})
        self.assertNotIn(prepared['attempt_id'], self.account.snapshot()['attempts'])
        self.preserve_old()

    def test_duplicate_global_claim_blocks_key_with_empty_local_journal(self):
        prepared = self.c.prepare(self.raw)
        row = self.c.service._row(('u10-canary', 'default', 'u10-canary-session'), 'asr')
        self.account.reserve(task_ref=row['task_ref'], attempt_id=row['attempt_id'], budget_ref=p.BUDGET_REF,
            model_id='qwen3-asr-flash', audio_seconds=0.01)
        self.account.claim_dispatch(row['attempt_id'])
        result = self.c.operation('submit')
        self.assertEqual(result['state'], 'unknown', result)
        for _ in range(2):
            self.assertEqual(self.c.operation('resume')['state'], 'unknown')
            self.assertEqual(self.c.operation('submit')['attempt_id'], prepared['attempt_id'])
        self.assertEqual((self.keys, self.sends), (0, 0))
        self.preserve_old()

    def test_actual_200_request_cap_before_key(self):
        # Fixed account policy boundary, not a broad quota matrix.
        for i in range(199):
            self.account.reserve(task_ref='prior-task-'+str(i), attempt_id='prior-'+str(i),
                budget_ref=p.BUDGET_REF, model_id='qwen3-vl-plus')
        self.c.prepare(self.raw)
        self.assertNotEqual(self.c.operation('submit')['state'], 'completed')
        self.assertEqual((self.keys, self.sends), (0, 0))
        self.assertEqual(len(self.account.snapshot()['attempts']), 200)

    def test_unknown_no_refund_replay_and_native_snapshot_valid(self):
        self.unknown = True
        result = api_journey(self.c, self.raw, explicit_submit=True)
        self.assertEqual(result['provider_outcome']['state'], 'unknown', result)
        self.assertEqual(result['persisted_readback']['state'], 'unknown')
        self.assertEqual((self.keys, self.sends), (1, 1))
        self.assertEqual(len(self.account.snapshot()['attempts']), 2)
        self.preserve_old()

    def test_mirror_failure_after_global_claim_never_sends_or_refunds(self):
        self.c.prepare(self.raw)
        mirror = self.c.provider.usage_sink
        original = mirror._mirror
        def fail_after_claim(attempt):
            if self.account.snapshot()['attempts'][attempt].get('dispatch_claimed'):
                raise OSError('synthetic mirror failure')
            return original(attempt)
        with patch.object(mirror, '_mirror', side_effect=fail_after_claim):
            first = self.c.operation('submit')
        for op in ('resume', 'submit'):
            self.assertEqual(self.c.operation(op)['attempt_id'], first['attempt_id'])
        self.assertEqual((self.keys, self.sends), (0, 0))
        self.assertTrue(self.account.snapshot()['attempts'][first['attempt_id']]['dispatch_claimed'])
        self.preserve_old()

    def test_managed_account_and_missing_ledger_refused_no_bootstrap(self):
        root = self.account.root
        prior = (root/'budget.json').read_bytes()
        (root/'mm-domain.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'owner_port_required'):
            ExistingAccount(root)
        self.c.prepare(self.raw)
        self.assertNotEqual(self.c.operation('submit')['state'], 'completed')
        self.assertEqual((root/'budget.json').read_bytes(), prior)
        self.assertEqual((self.keys, self.sends), (0, 0))
        empty = self.root/'empty-account'; empty.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, 'existing_account_ledger_required'):
            ExistingAccount(empty)
        self.assertEqual(list(empty.iterdir()), [])

    def test_short_audio_new_state_and_no_implicit_submit(self):
        with self.assertRaises(ValueError): short_wav(audio(10.01))
        with self.assertRaises(ValueError): short_wav(b'x'*1024*1024+b'x')
        with self.assertRaises(FileExistsError): LiveASRCandidate(self.c.state, self.build)
        def factory(mm): return self.build(mm)
        factory.account_root = self.account.root
        with self.assertRaisesRegex(ValueError, 'must_be_disjoint'):
            LiveASRCandidate(self.account.root/'forbidden-child', factory)
        self.assertFalse((self.account.root/'forbidden-child').exists())
        with self.assertRaisesRegex(ValueError, 'explicit_submit_required'):
            api_journey(self.c, self.raw, explicit_submit=False)
        task = self.task(); task['model_id'] = 'qwen3-asr-flash-filetrans'
        with self.assertRaises(BailianError): self.c.provider.request(task, self.binding)
        self.assertEqual((self.keys, self.sends), (0, 0))

    def test_real_factory_policy_and_uid_deny_before_host_metadata_or_key(self):
        from real_provider import provider_factory
        from types import SimpleNamespace
        current_home = str(Path.home())
        args = dict(host_projection='/nonexistent-projection', binding_file='/nonexistent-binding')
        with patch('real_provider.projection', side_effect=AssertionError('must not read host')):
            with self.assertRaisesRegex(ValueError, 'policy_review_required'):
                provider_factory(**args, verified_account_policy=False)
            with patch('real_provider.os.geteuid', return_value=501), \
                 patch('real_provider.pwd.getpwuid', return_value=SimpleNamespace(pw_name='test-user', pw_dir=current_home)):
                with self.assertRaisesRegex(ValueError, 'existing_hermes_uid_required'):
                    provider_factory(**args, verified_account_policy=True)
        self.assertEqual((self.keys, self.sends), (0, 0))

    def test_ledger_removed_between_precheck_and_lock_is_never_recreated(self):
        original = self.account._check
        def remove_after_check():
            original()
            self.account.state.path.unlink()  # isolated synthetic ledger only
        with patch.object(self.account, '_check', side_effect=remove_after_check):
            with self.assertRaises(BailianError):
                self.account.reserve(task_ref='new-task', attempt_id='new-attempt', budget_ref=p.BUDGET_REF,
                    model_id='qwen3-asr-flash', audio_seconds=0.01)
        self.assertFalse(self.account.state.path.exists())
        self.assertEqual((self.keys, self.sends), (0, 0))


if __name__ == '__main__': unittest.main(verbosity=2)
