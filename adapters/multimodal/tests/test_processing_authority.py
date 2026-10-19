"""Real MCP/ASR/disk lifecycle; synthetic authority/provider, no network or secrets."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from adapters.multimodal import mcp_server as m, production as p
from adapters.multimodal.providers.bailian import BailianBinding, BailianError
from .bailian_fakes import AudioFixture, binding_values


class Authority:
    def __init__(self):
        self.actions = ['dispatch', 'resume', 'release']
        self.revoked = False
        self.mutate = lambda binding: binding
        self.events = []
        self.on_check = lambda action: None
        self.on_release = lambda: None

    def begin(self, envelope, *, binding):
        self.events.append(('begin', deepcopy(binding)))
        return dict(ticket='synthetic-ticket', binding=self.mutate(deepcopy(binding)),
                    allowed_actions=list(self.actions))

    def check(self, *, ticket, binding, action):
        self.events.append((action, deepcopy(binding)))
        self.on_check(action)
        return {'allowed': not self.revoked}

    def release(self, *, ticket, binding, action):
        self.events.append(('release-port', deepcopy(binding)))
        self.on_release()
        return {'allowed': not self.revoked}


class Provider:
    def __init__(self, budget):
        self.binding = BailianBinding(**binding_values(budget_ref=p.BUDGET_REF, data_policy=('audio',)))
        self.usage_sink = budget
        self.calls, self.polls, self.fetches = 0, 0, 0
        self.ambiguous = False
        self.after_request = lambda: None

    def validate(self, *args, **kwargs):
        pass

    def request(self, task, binding):
        self.calls += 1
        self.usage_sink.reserve(task_ref=task['task_ref'], attempt_id=task['attempt_id'],
            budget_ref=p.BUDGET_REF, model_id=task['model_id'], audio_seconds=task['audio_seconds'])
        self.usage_sink.claim_dispatch(task['attempt_id'])
        self.after_request()
        if self.ambiguous:
            raise BailianError('provider_timeout', ambiguous=True, sent=True)
        return {'choices': [{'message': {'content': 'SYNTHETIC PRIVATE TRANSCRIPT'}}],
                'usage': {'audio_seconds': 1}}

    def submit(self, task, binding):
        self.request(task, binding)
        return {'output': {'task_id': 'synthetic-job'}}

    def poll(self, job_id, binding, **kwargs):
        self.polls += 1
        return {'output': {'task_id': job_id, 'task_status': 'SUCCEEDED',
                'result': {'transcription_url': 'https://synthetic.example/result'}},
                'usage': {'audio_seconds': 120}}

    def fetch_result(self, *args, **kwargs):
        self.fetches += 1
        return json.dumps({'transcripts': [{'text': 'SYNTHETIC PRIVATE TRANSCRIPT'}]}).encode()


class VisualProvider(Provider):
    def request(self, task, binding):
        from .visual_fakes import response
        self.calls += 1
        self.usage_sink.reserve(task_ref=task['task_ref'], attempt_id=task['attempt_id'],
            budget_ref=p.BUDGET_REF, model_id=task['model_id'])
        self.usage_sink.claim_dispatch(task['attempt_id'])
        self.after_request()
        if self.ambiguous:
            raise BailianError('provider_timeout', ambiguous=True, sent=True)
        return response(model=task['model_id'])


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='processing-')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.root, self.control = base/'data', base/'control'
        for directory in (self.root, self.control): directory.mkdir(mode=0o700)
        self.store = p.MMJobStore(self.root, control_root=self.control)
        self.store.guard.initialize_live()
        self.audio = AudioFixture()
        self.addCleanup(self.audio.temp.cleanup)
        self.ref = self.audio.material
        self.registry = p.MaterialRegistry(self.root, 'owner', recovery_guard=self.store.guard)
        self.registry.register(self.ref, self.audio.content, category='audio')
        self.budget = p.MonthlyBudget(self.root, recovery_guard=self.store.guard)
        self.provider = Provider(self.budget)
        self.authority = Authority()
        # Exercise the pre-existing bound-store injection as well as raw-store wiring.
        self.ctx = self.audio.host(self.provider.binding,
            self.store.for_invocation(material_ref=self.ref, release_result=lambda candidate, **kw: candidate),
            self.store.artifact_sink)
        self.ctx.update(owner_ref='owner', chat_id='chat', profile_ref='profile', host_ref='host',
            blob_root=self.root, resolve_blob=self.registry.resolve, material_registry=self.registry,
            client=self.provider, processing_authority=self.authority)
        self.store.guard.authorize_attempt(self.ctx['attempt_id'])

    def call(self, options=None, **ctx):
        return m.call_tool('transcribe_audio', {'material_ref': self.ref.to_dict(),
            'options': options or {}, '_processing_turn': {'synthetic': True}},
            host_ctx=dict(self.ctx, **ctx))

    def cap(self, result):
        return (result.get('data') or {}).get('capability_result', {})

    def assert_denied(self, result):
        self.assertIn(result['status'], ('unavailable', 'needs_authorization'))
        self.assertNotIn('SYNTHETIC PRIVATE', json.dumps(result))
        cap = self.cap(result)
        self.assertIsNone(cap.get('data'))
        self.assertFalse(cap.get('evidence_refs'))
        self.assertFalse(cap.get('usage_refs'))

    def test_legacy_bound_store_without_processing_envelope_cannot_dispatch(self):
        result = m.call_tool('transcribe_audio', {'material_ref': self.ref.to_dict()},
            host_ctx=dict(self.ctx, processing_authority=None))
        self.assert_denied(result)
        self.assertEqual(self.provider.calls, 0)

    def test_legacy_cached_result_requires_processing_authority(self):
        # Seed through the actual ASR runner with the explicitly synthetic old
        # release callback, then prove MCP must not publish that cached result.
        from adapters.multimodal import asr
        seeded = asr.transcribe_audio(self.ref, {}, host_ctx=self.ctx, client=self.provider)
        self.assertEqual(seeded.status, 'ok')
        result = m.call_tool('transcribe_audio', {'material_ref': self.ref.to_dict(),
            'options': {'job_ref': seeded.job_ref}}, host_ctx=dict(self.ctx, processing_authority=None))
        self.assert_denied(result)
        self.assertEqual(self.provider.calls, 1)

    def test_missing_processing_port_cannot_dispatch(self):
        self.assert_denied(self.call(processing_authority=None))
        self.assertEqual(self.provider.calls, 0)

    def test_read_only_actions_cannot_dispatch(self):
        self.authority.actions = ['read']
        self.assert_denied(self.call())
        self.assertEqual(self.provider.calls, 0)

    def test_wrong_grant_binding_cannot_dispatch(self):
        for field in ('principal', 'material_ref', 'attempt_id', 'store_epoch', 'arguments_sha256', 'operation'):
            with self.subTest(field=field):
                def mutate(binding):
                    if field == 'principal': binding[field]['owner'] = 'other'
                    elif field == 'material_ref': binding[field]['revision'] = 'other'
                    else: binding[field] = 'other'
                    return binding
                self.authority.mutate = mutate
                self.assert_denied(self.call())
                self.assertEqual(self.provider.calls, 0)

    def test_missing_trusted_principal_or_attempt_cannot_dispatch(self):
        for key in ('owner_ref', 'chat_id', 'profile_ref', 'host_ref', 'task_ref', 'attempt_id'):
            with self.subTest(key=key):
                self.assert_denied(self.call(**{key: None}))
                self.assertEqual(self.provider.calls, 0)

    def test_sync_raw_store_and_cached_resume(self):
        first = self.call(job_store=self.store)
        self.assertEqual(first['status'], 'ok', first)
        self.assertEqual(self.cap(first)['data']['transcript_clean'], 'SYNTHETIC PRIVATE TRANSCRIPT')
        job_ref = self.cap(first)['job_ref']
        again = self.call({'job_ref': job_ref}, job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(again['status'], 'ok', again)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self.provider.polls, 0)
        self.assertEqual(len(self.budget.snapshot()['usage']), 1)
        self.assertEqual(len(list(self.root.glob('result-*'))), 1)
        binding = self.authority.events[0][1]
        self.assertEqual(binding['contract'], 'MM-PROCESS/1')
        self.assertEqual(binding['principal'], dict(owner='owner', chat='chat', profile='profile',
            host='host', task=self.ctx['task_ref']))
        self.assertEqual(binding['store_epoch'], self.store.guard.status()['store_epoch'])

    def test_async_same_job_restart_no_second_dispatch(self):
        self.audio.duration = 120
        first = self.call()
        self.assertEqual(self.cap(first)['status'], 'running', first)
        job_ref = self.cap(first)['job_ref']
        self.ctx['job_store'] = p.MMJobStore(self.root, control_root=self.control)
        result = self.call({'job_ref': job_ref}, attempt_id='new-host-invocation')
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (1, 1, 1))
        self.assertEqual(self.cap(result)['job_ref'], job_ref)

    def test_revoked_cached_result_is_not_released(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        self.authority.revoked = True
        self.assert_denied(self.call({'job_ref': self.cap(first)['job_ref']}))
        self.assertEqual(self.provider.calls, 1)

    def test_resume_requires_exact_disk_principal_material_options_and_epoch(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        job_ref = self.cap(first)['job_ref']
        for key in ('owner_ref', 'chat_id', 'profile_ref', 'host_ref', 'task_ref'):
            with self.subTest(key=key):
                self.assert_denied(self.call({'job_ref': job_ref}, **{key: 'other'}))
        self.assert_denied(self.call({'job_ref': job_ref, 'language': 'fr'}))
        old_ref = self.ref
        self.ref = replace(self.ref, revision='other')
        self.assert_denied(self.call({'job_ref': job_ref}))
        self.ref = old_ref
        with self.store.guard.snapshot_fence(recovery_id='rotate',
                expected_epoch=self.store.guard.status()['store_epoch'], mode='reject',
                deadline=time.monotonic()+2):
            pass
        from adapters.multimodal.service import arguments_sha256
        old_grant = deepcopy(self.authority.events[0][1])
        old_grant['arguments_sha256'] = arguments_sha256(dict(
            material_ref=self.ref.to_dict(), options={'job_ref': job_ref}))
        self.authority.mutate = lambda binding: old_grant
        self.assert_denied(self.call({'job_ref': job_ref}))
        self.assertEqual(self.provider.calls, 1)

    def _rotate_with_snapshot(self, *, restore=False):
        import shutil
        guard = self.store.guard
        old_epoch = guard.status()['store_epoch']
        package = self.root.parent/'snapshot'
        package.mkdir()
        with guard.snapshot_fence(recovery_id='positive-resume', expected_epoch=old_epoch,
                mode='reject', deadline=time.monotonic()+2) as ticket:
            manifest = guard.snapshot_manifest(ticket)
            for name in manifest['files']: shutil.copyfile(self.root/name, package/name)
        if restore:
            ticket = guard.begin_restore(recovery_id='positive-restore', snapshot_manifest=manifest)
            for name in manifest['files']: guard.restore_copy(ticket, name, package/name)
            guard.activate(guard.reconcile(ticket))
        self.assertEqual(guard.status()['state'], 'READY')
        self.assertNotEqual(guard.status()['store_epoch'], old_epoch)
        return old_epoch, guard.status()['store_epoch']

    def _fresh_resume_after_rotation(self, *, restore=False):
        self.audio.duration = 120
        first = self.call()
        self.assertEqual(self.cap(first)['status'], 'running', first)
        job_ref = self.cap(first)['job_ref']
        historical = deepcopy(self.store.load(job_ref)[1]['processing_binding'])
        old_epoch, new_epoch = self._rotate_with_snapshot(restore=restore)
        fresh = Authority()
        result = self.call({'job_ref': job_ref}, processing_authority=fresh,
            job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (1, 1, 1))
        self.assertEqual(fresh.events[0][0], 'begin')
        self.assertEqual(fresh.events[0][1]['store_epoch'], new_epoch)
        self.assertEqual(historical['store_epoch'], old_epoch)
        self.assertEqual(self.store.load(job_ref)[1]['processing_binding'], historical)
        self.assertEqual(len(self.budget.snapshot()['usage']), 1)

    def test_fresh_grant_resumes_known_job_after_snapshot_epoch_rotation(self):
        self._fresh_resume_after_rotation()

    def test_fresh_grant_resumes_known_job_after_snapshot_restore_reconcile(self):
        self._fresh_resume_after_rotation(restore=True)

    def test_old_callback_and_old_epoch_grant_rejected_after_rotation(self):
        from adapters.multimodal.job_store import ProcessingJobStore
        from adapters.multimodal.service import arguments_sha256
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        job_ref = self.cap(first)['job_ref']
        args = dict(material_ref=self.ref.to_dict(), options={'job_ref': job_ref})
        stale_store = ProcessingJobStore(self.ctx, self.ref, 'transcribe_audio', args, {'synthetic': True})
        with stale_store.invocation():
            stale_grant = stale_store._authority.binding
        old_epoch, new_epoch = self._rotate_with_snapshot()
        authority = Authority()
        authority.mutate = lambda binding: stale_grant
        self.assert_denied(self.call({'job_ref': job_ref}, processing_authority=authority))
        self.assertEqual(self.provider.calls, 1)
        with self.store.operation(attempt_id=job_ref, kind='resume'):
            with self.assertRaises(p.MMRecoveryError):
                stale_store._bound.release_result(first, material_ref=self.ref,
                    attempt_id=job_ref, store_epoch=old_epoch)
            with self.assertRaises(p.MMRecoveryError):
                stale_store._release(first, material_ref=self.ref,
                    attempt_id=job_ref, store_epoch=new_epoch)

    def test_fresh_epoch_does_not_allow_rewriting_historical_origin(self):
        from adapters.multimodal.job_store import ProcessingJobStore
        self.audio.duration = 120
        first = self.call()
        job_ref = self.cap(first)['job_ref']
        historical = deepcopy(self.store.load(job_ref)[1]['processing_binding'])
        self._rotate_with_snapshot()
        ctx = dict(self.ctx, processing_authority=Authority())
        store = ProcessingJobStore(ctx, self.ref, 'transcribe_audio',
            dict(material_ref=self.ref.to_dict(), options={'job_ref': job_ref}), {'synthetic': True})
        with store.invocation():
            job, meta = store.load(job_ref)
            meta['processing_binding']['store_epoch'] = self.store.guard.status()['store_epoch']
            with self.assertRaises(PermissionError): store.save(job, meta)
        self.assertEqual(self.store.load(job_ref)[1]['processing_binding'], historical)
        self.assertEqual((self.provider.calls, self.provider.polls), (1, 0))

    def test_fresh_epoch_unknown_and_missing_still_never_resubmit(self):
        self.provider.ambiguous = True
        first = self.call()
        self.assertEqual(first['status'], 'unknown', first)
        self._rotate_with_snapshot()
        for job_ref in (self.ctx['attempt_id'], 'missing'):
            result = self.call({'job_ref': job_ref}, processing_authority=Authority())
            self.assertEqual(result['capability_outcome'], 'unknown', result)
        self.assertEqual((self.provider.calls, self.provider.polls), (1, 0))

    def test_missing_unknown_and_lost_row_never_redispatch(self):
        missing = self.call({'job_ref': 'missing'})
        self.assertEqual(missing['status'], 'unknown', missing)
        self.assertEqual(self.provider.calls, 0)
        self.provider.ambiguous = True
        first = self.call()
        self.assertEqual(first['status'], 'unknown', first)
        for _ in range(2): self.assertEqual(self.call()['status'], 'unknown')
        self.assertEqual(self.provider.calls, 1)
        with self.store.guard.writer():
            with self.store.state.transaction(dict) as rows: rows.clear()
        self.call()
        self.assertEqual(self.provider.calls, 1)

    def test_release_action_required_and_rechecked_after_asr_conversion(self):
        self.authority.actions = ['dispatch', 'resume']
        self.assert_denied(self.call())
        # Even a well-formed grant without release must not start work.
        self.assertEqual(self.provider.calls, 0)
        self.authority.actions.append('release')
        from adapters.multimodal import asr
        original = asr._evidence_result
        def revoke_after_conversion(*args):
            result = original(*args)
            self.authority.revoked = True
            return result
        with patch.object(asr, '_evidence_result', revoke_after_conversion):
            self.assert_denied(self.call())
        self.assertEqual(self.provider.calls, 1)

    def test_stdio_mcp_start_and_resume_use_the_same_disk_job(self):
        import contextlib
        import io
        from adapters.grounding.mcp_server import serve
        args = dict(material_ref=self.ref.to_dict(), options={}, _processing_turn={'synthetic': True})
        resume = dict(args, options={'job_ref': self.ctx['attempt_id']})
        requests = [dict(id=index, method='tools/call', params=dict(
            name='transcribe_audio', arguments=value)) for index, value in enumerate((args, resume), 1)]
        output = io.StringIO()
        with patch('sys.stdin', io.StringIO(''.join(json.dumps(r)+'\n' for r in requests))):
            with contextlib.redirect_stdout(output):
                serve('multimodal-synthetic', m.tools_list,
                    lambda name, arguments: m.call_tool(name, arguments, host_ctx=self.ctx))
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), 2)
        for response in replies:
            result = json.loads(response['result']['content'][0]['text'])
            self.assertEqual(result['status'], 'ok', result)
            self.assertEqual(self.cap(result)['job_ref'], self.ctx['attempt_id'])
        self.assertEqual(self.provider.calls, 1)

    def test_actual_bailian_client_synthetic_upload_poll_archive(self):
        from adapters.multimodal.providers.bailian import BailianClient
        from .bailian_fakes import FakeHTTP, reply, accepted, transcript
        from .test_filetrans import policy, success
        binding = replace(self.provider.binding, region='cn-beijing', workspace_id=None,
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
            dashscope_base_url='https://dashscope.aliyuncs.com')
        http = FakeHTTP(policy(), (200, b'', {}), accepted(), success(), reply(transcript(sentences=[
            {'text': 'Do not pay 42.', 'begin_time': 1000, 'end_time': 3000}])))
        client = BailianClient(binding, http.transport,
            lambda ref: dict(key='FAKE_KEY_ONLY_ABC123', provider='bailian', region='cn-beijing', workspace_id=None),
            self.budget)
        self.addCleanup(client.close)
        self.audio.duration = 120.1
        ctx = dict(client=client, binding=binding, job_store=self.store,
            audio_upload=lambda ref, track: dict(content=self.audio.content,
                filename='synthetic.wav', mime='audio/wav'))
        first = self.call({'language': 'en'}, **ctx)
        self.assertEqual(self.cap(first)['status'], 'running', first)
        self.assertEqual(len(http.requests), 3)
        result = self.call({'language': 'en', 'job_ref': self.cap(first)['job_ref']}, **ctx)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(len(http.requests), 5)
        self.assertEqual(self.cap(result)['data']['items'][2]['locator']['start_s'], 1)
        again = self.call({'language': 'en', 'job_ref': self.cap(first)['job_ref']}, **ctx)
        self.assertEqual(again['status'], 'ok', again)
        self.assertEqual(len(http.requests), 5)
        self.assertEqual(len(self.budget.snapshot()['usage']), 1)
        self.assertEqual(len(self.budget.snapshot()['attempts']), 1)
        self.assertNotIn('synthetic-ticket', (self.root/'jobs.json').read_text())
        self.assertNotIn('_processing_turn', (self.root/'jobs.json').read_text())

    def test_malformed_ports_grants_and_nonboolean_allow_fail_closed(self):
        from types import SimpleNamespace
        for port in (SimpleNamespace(), SimpleNamespace(begin=self.authority.begin),
                     SimpleNamespace(begin=self.authority.begin, check=self.authority.check)):
            self.assert_denied(self.call(processing_authority=port))
        for response in (None, {}, {'ticket': 't', 'binding': {}, 'allowed_actions': []}):
            with patch.object(self.authority, 'begin', return_value=response):
                self.assert_denied(self.call())
        for key in ('ticket', 'binding', 'allowed_actions'):
            original = self.authority.begin
            def missing(*args, **kwargs):
                result = original(*args, **kwargs)
                result.pop(key)
                return result
            with patch.object(self.authority, 'begin', missing):
                self.assert_denied(self.call())
        for response in (None, {}, {'allowed': 1}, {'allowed': 'true'}):
            with patch.object(self.authority, 'check', return_value=response):
                self.assert_denied(self.call())
        with patch.object(self.authority, 'check', side_effect=RuntimeError('PRIVATE RPC ERROR')):
            result = self.call()
            self.assert_denied(result)
            self.assertNotIn('PRIVATE RPC ERROR', json.dumps(result))
        self.assertEqual(self.provider.calls, 0)

    def test_check_decisions_with_extra_fields_cannot_dispatch(self):
        for response in ({'allowed': True, 'action': 'read'},
                         {'allowed': True, 'unexpected': 1}):
            with self.subTest(response=response):
                with patch.object(self.authority, 'check', return_value=response):
                    self.assert_denied(self.call())
                self.assertEqual(self.provider.calls, 0)

    def test_release_decisions_with_extra_fields_cannot_release_cached_result(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        self.assertEqual(self.provider.calls, 1)
        job_ref = self.cap(first)['job_ref']
        for response in ({'allowed': True, 'action': 'read'},
                         {'allowed': True, 'unexpected': 1}):
            with self.subTest(response=response):
                with patch.object(self.authority, 'release', return_value=response):
                    self.assert_denied(self.call({'job_ref': job_ref}))
                self.assertEqual(self.provider.calls, 1)

    def test_resume_only_grant_can_resume_but_cannot_start(self):
        self.authority.actions = ['resume', 'release']
        self.assert_denied(self.call())
        self.assertEqual(self.provider.calls, 0)
        self.authority.actions = ['dispatch', 'release']
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        self.assert_denied(self.call({'job_ref': self.cap(first)['job_ref']}))
        self.authority.actions = ['resume', 'release']
        self.assertEqual(self.call({'job_ref': self.cap(first)['job_ref']})['status'], 'ok')
        self.assertEqual(self.provider.calls, 1)

    def test_read_guard_does_not_supply_processing_authority(self):
        # Real canonical read assembly, synthetic read decisions only.
        case = self
        class SyntheticReadGuard:
            def __init__(self, *args, **kwargs):
                self.binding = dict(owner='owner', chat='chat', task=case.ctx['task_ref'], selector='s')
                self.query = dict(material=case.ref.to_dict(), action='read')
            def check(self, material):
                if material != case.ref: raise PermissionError()
            def release(self):
                pass
        with patch.object(p, 'MaterialReadGuard', SyntheticReadGuard):
            self.assert_denied(self.call(material_authority_required=True,
                material_authority_broker='synthetic', processing_authority=None))
            self.assertEqual(self.provider.calls, 0)
            self.assertEqual(self.call(material_authority_required=True,
                material_authority_broker='synthetic')['status'], 'ok')
            self.assertEqual(self.provider.calls, 1)

    def test_each_provider_rpc_and_release_run_without_json_transaction_locks(self):
        import fcntl
        import os
        def assert_unlocked(action=None):
            for path in (self.root/'jobs.json.lock', self.control/'mm-control.json.lock'):
                fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(fd)
        self.authority.on_check = assert_unlocked
        self.authority.on_release = assert_unlocked
        self.audio.duration = 120
        first = self.call()
        self.assertEqual(self.cap(first)['status'], 'running', first)
        self.assertEqual(self.call({'job_ref': self.cap(first)['job_ref']})['status'], 'ok')
        resumes = [event for event, _ in self.authority.events if event == 'resume']
        self.assertGreaterEqual(len(resumes), 4)  # admission, runner, poll and fetch
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (1, 1, 1))

    def test_revocation_between_poll_and_fetch_blocks_download(self):
        self.audio.duration = 120
        first = self.call()
        self.assertEqual(self.cap(first)['status'], 'running', first)
        original = self.provider.poll
        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            self.authority.revoked = True
            return result
        with patch.object(self.provider, 'poll', revoke):
            self.assert_denied(self.call({'job_ref': self.cap(first)['job_ref']}))
        self.assertEqual(self.provider.fetches, 0)

    def test_release_port_denial_and_epoch_change_suppress_all_refs(self):
        self.authority.on_release = lambda: setattr(self.authority, 'revoked', True)
        self.assert_denied(self.call())
        self.assertEqual(self.provider.calls, 1)
        self.authority.revoked = False
        def change_epoch():
            with self.store.guard._control() as head:
                head['store_epoch'] = 'synthetic-rotated-epoch'
        self.authority.on_release = change_epoch
        self.assert_denied(self.call({'job_ref': self.ctx['attempt_id']}))
        self.assertEqual(self.provider.calls, 1)

    def test_proxy_rejects_direct_and_child_attempts(self):
        from adapters.multimodal.job_store import ProcessingJobStore, ProcessingClient
        args = {'material_ref': self.ref.to_dict(), 'options': {}}
        store = ProcessingJobStore(self.ctx, self.ref, 'transcribe_audio', args, {'synthetic': True})
        with store.invocation():
            client = ProcessingClient(self.provider, store)
            task = dict(task_ref=self.ctx['task_ref'], attempt_id=self.ctx['attempt_id'],
                model_id='qwen3-asr-flash', data_category='audio', options={})
            with self.assertRaises(PermissionError): client.request(task, client.binding)
            with store.operation(attempt_id=store.attempt_id, kind='start'):
                for attempt in (None, store.attempt_id + ':child', 'other'):
                    with self.assertRaises(PermissionError):
                        client.request(dict(task, attempt_id=attempt), client.binding)
                with self.assertRaises(PermissionError):
                    store.validate_binding(replace(self.ref, revision='derived'),
                        source_material_ref=self.ref.to_dict())
        self.assertEqual(self.provider.calls, 0)

    def test_wrong_grant_cannot_release_an_archived_result(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        for field in ('principal', 'material_ref', 'attempt_id', 'store_epoch', 'arguments_sha256', 'operation'):
            with self.subTest(field=field):
                def mutate(binding):
                    if field == 'principal': binding[field]['profile'] = 'other'
                    elif field == 'material_ref': binding[field]['sha256'] = 'f'*64
                    else: binding[field] = 'other'
                    return binding
                self.authority.mutate = mutate
                self.assert_denied(self.call({'job_ref': self.cap(first)['job_ref']}))
        self.assertEqual(self.provider.calls, 1)

    def test_nonoriginal_material_requires_a_separate_exact_contract(self):
        self.ref = replace(self.ref, kind='web_snapshot', blob_ref='snapshot-audio')
        self.registry.register(self.ref, self.audio.content, category='audio')
        self.assert_denied(self.call(job_store=self.store))
        self.assertEqual(self.provider.calls, 0)

    def test_scanned_pdf_never_reaches_direct_ocr_client(self):
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import Mock
        from .test_documents import pdf_fixture
        raw = pdf_fixture('')
        ref = replace(self.ref, mime='application/pdf', original_name='scan.pdf', blob_ref='scan',
            sha256=hashlib.sha256(raw).hexdigest())
        self.registry.register(ref, raw, category='image')
        reader = lambda stream: SimpleNamespace(is_encrypted=False,
            pages=[SimpleNamespace(extract_text=lambda: '')])
        raster = Mock()
        result = m.call_tool('parse_document', {'material_ref': ref.to_dict()},
            host_ctx=dict(self.ctx, pdf_reader=reader, pdf_ocr_enabled=True, pdf_rasterizer=raster))
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['capability_outcome'], 'unavailable')
        self.assertIn('needs_ocr', result['coverage_gaps'])
        raster.assert_not_called()
        self.assertEqual(self.provider.calls, 0)

    def test_revocation_during_source_preparation_prevents_dispatch(self):
        def source(*args, **kwargs):
            value = self.audio.source(*args, **kwargs)
            self.authority.revoked = True
            return value
        self.assert_denied(self.call(audio_source=source))
        self.assertEqual(self.provider.calls, 0)
        self.assertIsNone(self.store.load(self.ctx['attempt_id']))

    def test_extracted_audio_is_rejected_before_media_tools(self):
        from adapters.multimodal import asr
        from unittest.mock import Mock
        tools = Mock()
        original_load = asr._load_material
        def load(*args, **kwargs):
            content, media, gaps = original_load(*args, **kwargs)
            return content, dict(media, media_type='mp4'), gaps
        with patch.object(asr, '_load_material', load):
            self.assert_denied(self.call(media_tools=tools))
        tools.probe.assert_not_called()
        tools.extract_audio.assert_not_called()
        self.assertEqual(self.provider.calls, 0)

    def test_direct_visual_video_and_pdf_client_paths_fail_closed(self):
        for name, extra in (('inspect_visual', {'question': 'q'}), ('analyze_video', {'question': 'q'})):
            result = m.call_tool(name, dict(material_ref=self.ref.to_dict(), **extra), host_ctx=self.ctx)
            self.assert_denied(result)
        result = m.call_tool('parse_document', {'material_ref': self.ref.to_dict()},
            host_ctx=dict(self.ctx, pdf_ocr_enabled=True))
        self.assertEqual(self.provider.calls, 0)
        self.assertNotIn('SYNTHETIC PRIVATE', json.dumps(result))

    def test_egress_one_durable_dispatch_then_read_only_reconciliation_and_bound_release(self):
        self.provider.ambiguous = True
        with patch.object(self.store, 'claim_dispatch', wraps=self.store.claim_dispatch) as claim:
            first = self.call()
            self.assertEqual(self.cap(first)['status'], 'unknown', first)
            self.assertFalse(self.cap(first).get('evidence_refs'))
            self.assertIsNone(self.cap(first)['data']['provider_result'])
            self.assertNotIn('transcript_clean', self.cap(first)['data'])
            row = self.store.load(self.ctx['attempt_id'])
            self.assertEqual(row[0].state, 'unknown')
            self.assertIsNone(row[0].provider_job_id)
            self.provider.ambiguous = False
            again = self.call({'job_ref': self.ctx['attempt_id']},
                job_store=p.MMJobStore(self.root, control_root=self.control))
            self.assertEqual(self.cap(again)['status'], 'unknown', again)
            self.assertFalse(self.cap(again).get('evidence_refs'))
            self.assertIsNone(self.cap(again)['data'].get('provider_result'))
            self.assertNotIn('transcript_clean', self.cap(again)['data'])
            self.assertFalse(self.cap(again)['data']['job']['artifact_refs'])
            self.assertFalse(self.store.load(self.ctx['attempt_id'])[0].artifact_refs)
            self.assertEqual((self.provider.calls, self.provider.polls, claim.call_count), (1, 0, 1))
        # A different, explicitly issued attempt may complete; UNKNOWN is never
        # upgraded to a finished artifact by a current release decision alone.
        self.store.guard.authorize_attempt('fresh-completion')
        complete = self.call(attempt_id='fresh-completion')
        self.assertEqual(complete['status'], 'ok', complete)
        self.assertTrue(self.cap(complete)['evidence_refs'])
        self.authority.revoked = True
        self.assert_denied(self.call({'job_ref': 'fresh-completion'}))
        self.assertEqual(self.provider.calls, 2)

    def test_egress_read_ticket_does_not_grant_egress_and_no_reservation_occurs(self):
        with patch.object(self.store, 'claim_dispatch', wraps=self.store.claim_dispatch) as claim:
            for envelope in (None, {}):
                result = m.call_tool('transcribe_audio', dict(material_ref=self.ref.to_dict(),
                    _processing_turn=envelope), host_ctx=self.ctx)
                self.assert_denied(result)
            self.authority.actions = ['read']
            self.assert_denied(self.call())
            self.assert_denied(self.call(processing_authority=None))
            self.assertEqual((claim.call_count, self.provider.calls), (0, 0))

    def test_egress_exact_identity_operation_and_store_epoch_are_bound(self):
        from adapters.multimodal.service import ProcessingAuthority, processing_binding
        args = dict(material_ref=self.ref.to_dict(), options={})
        binding = processing_binding(self.ctx, self.ref, 'transcribe_audio', args,
            self.ctx['attempt_id'], self.store.guard.status()['store_epoch'])
        variants = []
        for key in ('owner', 'chat', 'profile', 'host', 'task'):
            value = deepcopy(binding); value['principal'][key] = 'other'; variants.append(value)
        for key, other in (('source_ref', {'source_id': 'other'}), ('sha256', 'b'*64)):
            value = deepcopy(binding); value['material_ref'][key] = other; variants.append(value)
        for key in ('operation', 'attempt_id', 'store_epoch', 'arguments_sha256'):
            value = deepcopy(binding); value[key] = 'other'; variants.append(value)
        with patch.object(self.store, 'claim_dispatch', wraps=self.store.claim_dispatch) as claim:
            for value in variants:
                self.authority.mutate = lambda b, v=value: v
                self.assert_denied(self.call())
            self.assertEqual((claim.call_count, self.provider.calls), (0, 0))
        # PDF child identity remains in the canonical arguments digest; no
        # derived MaterialRef or additional top-level binding field is invented.
        pdf = replace(self.ref, mime='application/pdf', original_name='original.pdf')
        params = dict(mcp_arguments=dict(material_ref=pdf.to_dict(), options={}),
            processing_input=dict(parent_attempt_id='parent', batch_index=0,
                pages=[dict(page=1, sha256='a'*64)], raster=dict(dpi=100, max_pixels=1000000)))
        original = processing_binding(self.ctx, pdf, 'parse_document', params, 'child', 'epoch')
        self.authority.mutate = lambda b: original
        for field, other in (('parent_attempt_id', 'other'), ('batch_index', 1),
                ('pages', [dict(page=2, sha256='a'*64)]),
                ('pages', [dict(page=1, sha256='b'*64)]),
                ('raster', dict(dpi=101, max_pixels=1000000))):
            changed = deepcopy(params); changed['processing_input'][field] = other
            requested = processing_binding(self.ctx, pdf, 'parse_document', changed, 'child', 'epoch')
            self.assertNotEqual(original['arguments_sha256'], requested['arguments_sha256'])
            with self.assertRaises(PermissionError):
                ProcessingAuthority(self.authority, {'synthetic': True}, requested)
        self.assertEqual(self.provider.calls, 0)

    def test_egress_current_revocation_denies_resume_and_result_release(self):
        from adapters.multimodal.service import ProcessingAuthority, processing_binding
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        binding = processing_binding(self.ctx, self.ref, 'transcribe_audio',
            dict(material_ref=self.ref.to_dict(), options={}), self.ctx['attempt_id'],
            self.store.guard.status()['store_epoch'])
        guard = ProcessingAuthority(self.authority, {'synthetic': True}, binding)
        self.authority.revoked = True
        for action in ('dispatch', 'resume', 'release'):
            with self.subTest(action=action), self.assertRaises(PermissionError): guard.check(action)
        with self.assertRaises(PermissionError): guard.release()
        self.assert_denied(self.call({'job_ref': self.ctx['attempt_id']}))
        self.assertEqual(self.provider.calls, 1)


class VisionProcessingTests(unittest.TestCase):
    cap = ProcessingTests.cap
    assert_denied = ProcessingTests.assert_denied

    def setUp(self):
        from .visual_fakes import png
        import hashlib
        ProcessingTests.setUp(self)
        image = png()
        self.ref = replace(self.ref, sha256=hashlib.sha256(image).hexdigest(),
            mime='image/png', original_name='image.png', blob_ref='visual-image')
        self.registry.register(self.ref, image, category='image')
        self.provider = VisualProvider(self.budget)
        self.provider.binding = replace(self.provider.binding,
            allowed_model_ids=('qwen3-vl-plus', 'qwen3-vl-flash'), data_policy=('image',))
        self.ctx.update(client=self.provider, binding=self.provider.binding,
            bailian_binding=self.provider.binding, job_store=self.store,
            visual_model_id='qwen3-vl-plus', provider_capabilities={
                model: dict(input_modalities=['image'], protocol='openai_chat',
                    max_image_bytes=100000, max_pixels=10000, max_output_tokens=1000)
                for model in self.provider.binding.allowed_model_ids})

    def call(self, options=None, *, question='Explain the second row.', **ctx):
        return m.call_tool('inspect_visual', dict(material_ref=self.ref.to_dict(),
            question=question, options=options or {}, _processing_turn={'synthetic': True}),
            host_ctx=dict(self.ctx, **ctx))

    def test_vision_mcp_disk_once_and_fresh_store_cached_resume(self):
        self.authority.actions = ['dispatch', 'release']
        with patch.object(self.store, 'claim_dispatch', wraps=self.store.claim_dispatch) as claim:
            first = self.call()
        self.assertEqual(claim.call_count, 1)
        self.assertEqual(first['status'], 'ok', first)
        cap = self.cap(first)
        self.assertTrue(cap['evidence_refs'])
        self.assertEqual(cap['data']['fields'][0]['text'], 'USD 12.50')
        self.assertEqual(cap['job_ref'], self.ctx['attempt_id'])
        job, meta = self.store.load(cap['job_ref'])
        self.assertEqual(job.state, 'succeeded')
        self.assertEqual(meta['processing_binding']['operation'], 'inspect_visual')
        self.assertEqual(meta['material_ref'], self.ref.to_dict())
        self.assertEqual(meta['processing_binding'], self.authority.events[0][1])
        self.authority.actions = ['resume', 'release']
        again = self.call({'job_ref': cap['job_ref']}, attempt_id='fresh-invocation',
            job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(again['status'], 'ok', again)
        self.assertEqual(self.cap(again)['evidence_refs'], cap['evidence_refs'])
        # Reusing the host attempt without an explicit selector is recovery too.
        self.assertEqual(self.call()['status'], 'ok')
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (1, 0, 0))
        self.assertEqual(len(self.budget.snapshot()['usage']), 1)
        self.assertEqual(len(list(self.root.glob('result-*'))), 1)

    def test_vision_unknown_missing_and_lost_row_never_resend(self):
        self.provider.ambiguous = True
        first = self.call()
        self.assertEqual(first['status'], 'unknown', first)
        attempt = self.ctx['attempt_id']
        job, meta = self.store.load(attempt)
        self.assertEqual(job.state, 'unknown')
        self.assertIsNone(job.provider_job_id)
        self.assertEqual(self.call()['capability_outcome'], 'unknown')
        for selector in (attempt, 'missing'):
            result = self.call({'job_ref': selector},
                job_store=p.MMJobStore(self.root, control_root=self.control))
            self.assertEqual(result['capability_outcome'], 'unknown', result)
            self.assertFalse(self.cap(result).get('evidence_refs'))
        # Simulate a lost job file: durable control claim still forbids replay.
        with self.store.guard.writer():
            with self.store.state.transaction(dict) as rows: rows.clear()
        result = self.call(job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertIn(result['status'], ('unavailable', 'unknown', 'needs_authorization'))
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (1, 0, 0))

    def test_vision_changed_question_model_material_options_or_attempt_denied(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        options = {'job_ref': self.ctx['attempt_id']}
        self.assert_denied(self.call(options, question='A different question'))
        self.assert_denied(self.call(options, visual_model_id='qwen3-vl-flash'))
        self.assert_denied(self.call(dict(options, table_mode=True)))
        ref = self.ref
        self.ref = replace(ref, revision='different')
        self.assert_denied(self.call(options))
        self.ref = ref
        self.authority.mutate = lambda b: dict(b, attempt_id='different')
        self.assert_denied(self.call(options))
        self.assertEqual(self.provider.calls, 1)

    def test_vision_stale_epoch_grant_and_cached_revocation_denied(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        options = {'job_ref': self.ctx['attempt_id']}
        self.authority.mutate = lambda b: dict(b, store_epoch='stale-epoch')
        self.assert_denied(self.call(options))
        self.authority.mutate = lambda b: b
        self.authority.revoked = True
        self.assert_denied(self.call(options))
        self.assertEqual(self.provider.calls, 1)

    def test_vision_actual_epoch_rotation_requires_fresh_grant_without_rewrite(self):
        first = self.call()
        self.assertEqual(first['status'], 'ok', first)
        attempt = self.ctx['attempt_id']
        origin = deepcopy(self.store.load(attempt)[1]['processing_binding'])
        old_epoch = origin['store_epoch']
        with self.store.guard.snapshot_fence(recovery_id='vision-rotate', expected_epoch=old_epoch,
                mode='reject', deadline=time.monotonic()+2): pass
        options = {'job_ref': attempt}
        self.authority.mutate = lambda b: dict(b, store_epoch=old_epoch)
        self.assert_denied(self.call(options))
        fresh = Authority()
        fresh.actions = ['resume', 'release']
        result = self.call(options, processing_authority=fresh,
            job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(result['status'], 'ok', result)
        self.assertNotEqual(fresh.events[0][1]['store_epoch'], old_epoch)
        self.assertEqual(self.store.load(attempt)[1]['processing_binding'], origin)
        self.assertEqual(self.provider.calls, 1)

    def test_vision_missing_port_envelope_read_only_and_asr_grant_zero_io(self):
        self.assert_denied(self.call(processing_authority=None))
        self.assert_denied(self.call(job_store=None))
        self.assert_denied(m.call_tool('inspect_visual', dict(material_ref=self.ref.to_dict(),
            question='q', _material_turn={'read': True}), host_ctx=self.ctx))
        self.authority.actions = ['read']
        self.assert_denied(self.call())
        self.authority.actions = ['dispatch', 'release']
        self.authority.mutate = lambda b: dict(b, operation='transcribe_audio')
        self.assert_denied(self.call())
        self.assertEqual(self.provider.calls, 0)
        self.assertIsNone(self.store.load(self.ctx['attempt_id']))

    def test_vision_revocation_after_conversion_suppresses_all_output(self):
        from adapters.multimodal import vision
        parse = vision._parse_result
        converted = []
        def revoke(*args, **kwargs):
            result = parse(*args, **kwargs)
            converted.append(result)
            self.authority.revoked = True
            return result
        with patch.object(vision, '_parse_result', side_effect=revoke):
            result = self.call()
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(len(converted), 1)
        self.assertTrue(converted[0].evidence_refs)
        self.assert_denied(result)
        self.assertNotIn('USD 12.50', json.dumps(result))

    def test_vision_mcp_always_injects_processing_client(self):
        from adapters.multimodal import vision
        from adapters.multimodal.job_store import ProcessingClient, ProcessingJobStore
        real = vision.inspect_visual
        observed = []
        def inspect(*args, **kwargs):
            self.assertIsInstance(kwargs['client'], ProcessingClient)
            self.assertIsInstance(kwargs['host_ctx']['job_store'], ProcessingJobStore)
            observed.append(True)
            return real(*args, **kwargs)
        with patch.object(vision, 'inspect_visual', side_effect=inspect):
            result = self.call()
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(observed, [True])
        observed.clear()
        with patch.object(vision, 'inspect_visual', side_effect=inspect):
            result = m.call_tool('inspect_visual', dict(material_ref=self.ref.to_dict(),
                question='q'), host_ctx=self.ctx)
        self.assert_denied(result)
        self.assertEqual(observed, [])
        self.assertEqual(self.provider.calls, 1)

    def test_vision_exact_task_validator_rejects_mutations_before_io(self):
        from adapters.multimodal.job_store import ProcessingClient
        request = ProcessingClient.request
        for field in ('task_ref', 'attempt_id', 'model_id', 'data_category', 'question',
                      'options', 'image', 'max_tokens', 'instructions', 'extra'):
            with self.subTest(field=field):
                observed = []
                def mutate(client, task, binding):
                    observed.append(True)
                    task = deepcopy(task)
                    if field in ('task_ref', 'attempt_id', 'model_id', 'data_category'):
                        task[field] = 'other'
                    elif field == 'question':
                        task['payload']['messages'][1]['content'][0]['text'] = 'other'
                    elif field == 'options': task['options'] = {'table_mode': True}
                    elif field == 'image':
                        task['payload']['messages'][1]['content'][1]['image_url']['url'] = 'data:image/png;base64,YQ=='
                    elif field == 'max_tokens': task['payload']['max_tokens'] += 1
                    elif field == 'instructions': task['payload']['messages'][0]['content'] = 'other'
                    else: task['source_material_ref'] = self.ref.to_dict()
                    return request(client, task, binding)
                # Each denied send consumed its durable claim. Use fresh host attempts.
                attempt = 'mutated-' + field
                self.store.guard.authorize_attempt(attempt)
                with patch.object(ProcessingClient, 'request', new=mutate):
                    self.assert_denied(self.call(attempt_id=attempt))
                self.assertEqual(observed, [True])
                self.assertEqual(self.provider.calls, 0)

    def test_vision_nonoriginal_material_and_video_remain_denied(self):
        from .visual_fakes import png
        ref = self.ref
        self.ref = replace(ref, kind='web_snapshot', blob_ref='snapshot-image')
        self.registry.register(self.ref, png(), category='image')
        self.assert_denied(self.call())
        self.ref = ref
        # Video is never handed a provider-capable processing context.
        result = m.call_tool('analyze_video', dict(material_ref=self.ref.to_dict(),
            question='q', _processing_turn={'synthetic': True}), host_ctx=self.ctx)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(self.provider.calls, 0)

    def test_vision_read_guard_cannot_supply_processing_task_or_permission(self):
        case = self
        class ReadGuard:
            task = self.ctx['task_ref']
            def __init__(self, *args, **kwargs):
                self.binding = dict(owner='owner', chat='chat', task=self.task, selector='s')
                self.query = dict(material=case.ref.to_dict(), action='read')
            def check(self, material):
                if material != case.ref: raise PermissionError()
            def release(self): pass
        with patch.object(p, 'MaterialReadGuard', ReadGuard):
            self.assert_denied(self.call(material_authority_required=True,
                material_authority_broker='synthetic', processing_authority=None))
            self.assertEqual(self.provider.calls, 0)
            ReadGuard.task = 'different-read-task'
            self.assert_denied(self.call(material_authority_required=True,
                material_authority_broker='synthetic'))
            self.assertEqual(self.provider.calls, 0)
            ReadGuard.task = self.ctx['task_ref']
            self.assertEqual(self.call(material_authority_required=True,
                material_authority_broker='synthetic')['status'], 'ok')
            self.assertEqual(self.provider.calls, 1)

    def test_vision_claim_then_revocation_blocks_send_without_reclaim(self):
        claim = self.store.claim_dispatch
        def revoke(attempt):
            claim(attempt)
            self.authority.revoked = True
        with patch.object(self.store, 'claim_dispatch', side_effect=revoke) as called:
            self.assert_denied(self.call())
        self.assertEqual(called.call_count, 1)
        self.assertEqual(self.provider.calls, 0)
        self.authority.revoked = False
        result = self.call(job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(result['capability_outcome'], 'unknown', result)
        self.assertEqual(self.provider.calls, 0)

    def test_vision_proxy_rejects_child_async_poll_fetch_and_raw_client(self):
        from adapters.multimodal import vision
        from adapters.multimodal.job_store import ProcessingJobStore, ProcessingClient
        args = dict(material_ref=self.ref.to_dict(), question='q', options={})
        store = ProcessingJobStore(self.ctx, self.ref, 'inspect_visual', args, {'synthetic': True})
        with store.invocation():
            client = ProcessingClient(self.provider, store)
            result = vision.inspect_visual(self.ref, 'q', {},
                host_ctx=dict(self.ctx, processing_job_store=store), client=self.provider)
            self.assertEqual(result.status, 'unavailable')
            with self.assertRaises(PermissionError):
                client.request(dict(attempt_id=store.attempt_id + ':frame'), client.binding)
            with self.assertRaises(PermissionError): client.submit({}, client.binding)
            with self.assertRaises(PermissionError): client.poll('remote', client.binding)
            with self.assertRaises(PermissionError): client.fetch_result('url', client.binding)
            with self.assertRaises(p.MMRecoveryError):
                with store.operation(attempt_id=store.attempt_id, kind='start'):
                    with store.operation(attempt_id=store.attempt_id, kind='start'): pass
        self.assertEqual((self.provider.calls, self.provider.polls, self.provider.fetches), (0, 0, 0))


if __name__ == '__main__':
    unittest.main()


class PDFProcessingTests(unittest.TestCase):
    """MCP -> PDF batches -> unchanged runner -> real disk; synthetic ports only."""
    setUp = ProcessingTests.setUp
    cap = ProcessingTests.cap
    assert_denied = ProcessingTests.assert_denied

    def pdf(self, texts=None):
        import hashlib
        from types import SimpleNamespace
        from .test_documents import pdf_fixture
        from .visual_fakes import png
        raw = pdf_fixture('')
        self.ref = replace(self.ref, mime='application/pdf', original_name='scan.pdf', blob_ref='scan',
            sha256=hashlib.sha256(raw).hexdigest())
        self.registry.register(self.ref, raw, category='image')
        texts = [''] * 7 if texts is None else texts
        self.renders, self.sent, self.issued = [], [], []
        self.crash_after = None
        def raster(raw, page, **limits):
            self.renders.append(page)
            return png() + bytes([page])
        def request(task, binding):
            self.provider.calls += 1
            self.sent.append(deepcopy(task))
            self.budget.reserve(task_ref=task['task_ref'], attempt_id=task['attempt_id'],
                budget_ref=p.BUDGET_REF, model_id=task['model_id'])
            self.budget.claim_dispatch(task['attempt_id'])
            self.provider.after_request()
            if self.crash_after == self.provider.calls:
                raise SystemExit('synthetic process death')
            if self.provider.ambiguous:
                raise BailianError('provider_timeout', ambiguous=True, sent=True)
            pages = [int(item['text'].split()[-1]) for item in task['payload']['messages'][1]['content']
                     if item['type'] == 'text']
            return {'choices': [{'message': {'content': json.dumps({'pages':[
                {'page': page, 'text': 'SYNTHETIC PRIVATE page '+str(page)} for page in pages]})}}],
                'usage': {'output_tokens': 10}}
        self.provider = VisualProvider(self.budget)
        self.provider.request = request
        self.provider.binding = replace(self.provider.binding, data_policy=('image',))
        def issue(**kwargs):
            self.issued.append(deepcopy(kwargs))
            attempt = kwargs['attempt_id'] or 'host-issued-opaque-'+str(kwargs['batch_index'])
            self.store.guard.authorize_attempt(attempt)
            return {'attempt_id': attempt, 'envelope': {'synthetic-child': True}}
        self.ctx.update(client=self.provider, binding=self.provider.binding, bailian_binding=self.provider.binding,
            job_store=self.store, artifact_sink=self.store.artifact_sink,
            pdf_reader=lambda stream: SimpleNamespace(is_encrypted=False,
                pages=[SimpleNamespace(extract_text=lambda t=t: t) for t in texts]),
            pdf_rasterizer=raster, processing_pdf_batch_issuer=issue)

    def call_pdf(self, options=None, envelope=True, **ctx):
        args = dict(material_ref=self.ref.to_dict(), options=options or {})
        if envelope: args['_processing_turn'] = {'synthetic-parent': True}
        return m.call_tool('parse_document', args, host_ctx=dict(self.ctx, **ctx))

    def test_pdf_multibatch_once_binding_and_restart(self):
        from adapters.multimodal.service import arguments_sha256
        self.pdf()
        first = self.call_pdf()
        self.assertEqual(first['status'], 'ok', first)
        self.assertEqual(self.provider.calls, 3)
        self.assertEqual([i['locator']['page'] for i in self.cap(first)['data']['items']], list(range(1,8)))
        parent = self.ctx['attempt_id']
        row = self.store.load(parent)
        manifest = row[1]['pdf_batches']
        self.assertEqual(len(manifest), 3)
        for index, entry in enumerate(manifest):
            job, meta = self.store.load(entry['attempt_id'])
            self.assertEqual(meta['processing_input'], entry['processing_input'])
            self.assertEqual(meta['processing_input']['parent_attempt_id'], parent)
            self.assertEqual(meta['processing_input']['batch_index'], index)
            self.assertEqual(meta['material_ref'], self.ref.to_dict())
            params = dict(mcp_arguments=dict(material_ref=self.ref.to_dict(), options={}),
                processing_input=entry['processing_input'])
            self.assertEqual(meta['processing_binding']['arguments_sha256'], arguments_sha256(params))
            self.assertEqual(job.state, 'succeeded')
        again = self.call_pdf({'job_ref':parent}, attempt_id='fresh-host',
            job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(again['status'], 'ok', again)
        self.assertEqual(self.provider.calls, 3)
        self.assertEqual(self.cap(again)['job_ref'], parent)
        self.assertEqual(len(self.budget.snapshot()['usage']), 3)

    def test_pdf_crash_after_second_batch_recovers_original_without_resend(self):
        self.pdf()
        self.crash_after = 2
        with self.assertRaises(SystemExit): self.call_pdf()
        parent = self.ctx['attempt_id']
        manifest = self.store.load(parent)[1]['pdf_batches']
        self.assertEqual(self.store.load(manifest[0]['attempt_id'])[0].state, 'succeeded')
        self.assertEqual(self.store.load(manifest[1]['attempt_id'])[0].state, 'unknown')
        self.crash_after = None
        result = self.call_pdf({'job_ref':parent}, job_store=p.MMJobStore(self.root, control_root=self.control))
        self.assertEqual(self.cap(result)['status'], 'partial', result)
        self.assertEqual(self.provider.calls, 2)
        self.assertFalse(self.cap(result)['data']['complete'])
        self.assertEqual([i['locator']['page'] for i in self.cap(result)['data']['items']], [1,2,3])

    def test_pdf_crash_between_completed_batches_resumes_only_remaining_batch(self):
        from adapters.multimodal.job_store import ProcessingJobStore
        self.pdf()
        original = ProcessingJobStore.release_final
        def release(store, result):
            value = original(store, result)
            if store._arguments.get('processing_input', {}).get('batch_index') == 1:
                raise SystemExit('after durable batch two')
            return value
        with patch.object(ProcessingJobStore, 'release_final', release):
            with self.assertRaises(SystemExit): self.call_pdf()
        result = self.call_pdf({'job_ref':self.ctx['attempt_id']})
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self.provider.calls, 3)
        self.assertEqual([t['attempt_id'] for t in self.sent], ['host-issued-opaque-'+str(i) for i in range(3)])

    def test_pdf_missing_read_or_other_operation_grant_zero_raster_and_send(self):
        self.pdf()
        for overrides in ({'processing_authority':None}, {'processing_pdf_batch_issuer':None}):
            result = self.call_pdf(**overrides)
            self.assertEqual(result['status'], 'unavailable', result)
            self.assertIn('needs_ocr', result['coverage_gaps'])
        self.assertEqual(self.call_pdf(envelope=False)['status'], 'unavailable')
        for operation in ('transcribe_audio', 'inspect_visual'):
            self.authority.mutate = lambda b, op=operation: dict(b, operation=op)
            result = self.call_pdf()
            self.assertEqual(result['status'], 'unavailable', result)
        self.authority.mutate = lambda b:b
        self.authority.actions = ['read']
        self.assertEqual(self.call_pdf()['status'], 'unavailable')
        self.assertEqual((self.renders, self.provider.calls), ([],0))

    def test_pdf_native_pages_need_no_processing_and_never_send(self):
        self.pdf(['native '*20, '', 'local '*20])
        result = self.call_pdf()
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self.renders, [2])
        self.assertEqual(self.provider.calls, 1)
        self.assertNotIn('native ', json.dumps(self.sent))
        self.pdf(['native '*20])
        result = self.call_pdf(envelope=False, processing_authority=None)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual((self.renders,self.provider.calls), ([],0))

    def test_pdf_parent_release_revoked_after_batches_zero_public_artifacts(self):
        self.pdf(['']*4)
        def revoke():
            if self.provider.calls == 2: self.authority.revoked = True
        # Revoke only on the fresh parent begin, after both child publications.
        original = self.authority.begin
        def begin(envelope, *, binding):
            if binding['attempt_id'] == self.ctx['attempt_id']: revoke()
            return original(envelope, binding=binding)
        self.authority.begin = begin
        result = self.call_pdf()
        self.assert_denied(result)
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_child_grant_substitution_rejected(self):
        self.pdf(['']*4)
        original = self.authority.mutate
        for field in ('operation', 'attempt_id', 'arguments_sha256'):
            def mutate(binding, field=field):
                if binding['attempt_id'] != self.ctx['attempt_id']: binding[field] = 'other'
                return binding
            self.authority.mutate = mutate
            self.assert_denied(self.call_pdf())
            self.assertEqual(self.provider.calls, 0)
        self.authority.mutate = original

    def test_pdf_exact_sent_pages_hash_prompt_model_options_reject_substitution(self):
        from adapters.multimodal.job_store import ProcessingClient
        from adapters.multimodal.service import canonical
        self.pdf(['']*4)
        validate = ProcessingClient._task
        mutations = [lambda t:t['payload']['messages'][1]['content'][0].update(text='PDF page 99'),
            lambda t:t['payload']['messages'][1]['content'][1]['image_url'].update(url='data:image/png;base64,eA=='),
            lambda t:t.update(model_id='qwen3-asr-flash'), lambda t:t.update(options={'language':'fr'}),
            lambda t:t['payload']['messages'][0].update(content='new prompt'),
            lambda t:t.update(attempt_id='wrong-child')]
        for mutate in mutations:
            observed = []
            def check(client, task, binding):
                if client._store._tool == 'parse_document':
                    changed = deepcopy(task); mutate(changed)
                    self.assertNotEqual(canonical(task), canonical(changed))
                    with self.assertRaises(PermissionError): validate(client, changed, binding)
                    observed.append(True)
                return validate(client, task, binding)
            with patch.object(ProcessingClient, '_task', check):
                result = self.call_pdf()
            self.assertEqual(result['status'], 'ok', result)
            self.assertTrue(observed)
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_manifest_and_png_changes_rejected_without_redispatch(self):
        self.pdf(['']*4)
        self.assertEqual(self.call_pdf()['status'], 'ok')
        parent = self.ctx['attempt_id']
        _, meta = self.store.load(parent)
        manifest = deepcopy(meta['pdf_batches'])
        for key, value in (('parent_attempt_id','other'), ('batch_index',9),
                ('pages',[{'page':99,'sha256':'a'*64}])):
            job, changed = self.store.load(parent)
            changed['pdf_batches'][0]['processing_input'][key] = value
            self.store.save(job, changed)
            self.assert_denied(self.call_pdf({'job_ref':parent}))
            changed['pdf_batches'] = deepcopy(manifest); self.store.save(job, changed)
        raster = self.ctx['pdf_rasterizer']
        self.ctx['pdf_rasterizer'] = lambda *a, **kw: raster(*a, **kw)+b'changed'
        self.assert_denied(self.call_pdf({'job_ref':parent}))
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_parent_release_only_and_children_exact_action_scopes(self):
        self.pdf(['']*4)
        original = self.authority.begin
        def begin(envelope, *, binding):
            grant = original(envelope, binding=binding)
            if binding['attempt_id'] == self.ctx['attempt_id']:
                grant['allowed_actions'] = ['release']
            elif self.store.load(binding['attempt_id']) is None:
                grant['allowed_actions'] = ['dispatch','release']
            else:
                grant['allowed_actions'] = ['resume','release']
            return grant
        self.authority.begin = begin
        self.assertEqual(self.call_pdf()['status'], 'ok')
        self.assertEqual(self.call_pdf({'job_ref':self.ctx['attempt_id']})['status'], 'ok')
        self.assertEqual(self.provider.calls, 2)
        for action, binding in self.authority.events:
            if binding['attempt_id'] == self.ctx['attempt_id']:
                self.assertNotIn(action, ('dispatch', 'resume'))

    def test_pdf_changed_child_identity_and_metadata_or_missing_row_never_resend(self):
        self.pdf(['']*4)
        self.assertEqual(self.call_pdf()['status'], 'ok')
        parent = self.ctx['attempt_id']
        manifest = self.store.load(parent)[1]['pdf_batches']
        child = manifest[0]['attempt_id']
        original_issue = self.ctx['processing_pdf_batch_issuer']
        def wrong_child(**kwargs):
            result = original_issue(**kwargs)
            result['attempt_id'] = 'substituted-attempt'
            return result
        self.assert_denied(self.call_pdf({'job_ref':parent}, processing_pdf_batch_issuer=wrong_child))
        job, original_meta = self.store.load(child)
        for field, value in (('parent_attempt_id','other'), ('batch_index',1),
                ('pages',[{'page':1,'sha256':'f'*64}])):
            meta = deepcopy(original_meta); meta['processing_input'][field] = value
            self.store.save(job, meta)
            self.assert_denied(self.call_pdf({'job_ref':parent}))
            self.store.save(job, original_meta)
        # Lose the local receipt after a real durable claim: never infer permission
        # to resend from a missing row, even if the synthetic issuer allows dispatch.
        with self.store.state.transaction(dict) as rows: del rows[child]
        result = self.call_pdf({'job_ref':parent})
        self.assertNotEqual(result['status'], 'ok')
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_no_child_grant_or_recovery_issuance_means_zero_send(self):
        self.pdf(['']*4)
        def issue_without_recovery(**kwargs):
            return dict(attempt_id='unissued-'+str(kwargs['batch_index']), envelope={'synthetic':True})
        self.assert_denied(self.call_pdf(processing_pdf_batch_issuer=issue_without_recovery))
        self.assertEqual(self.provider.calls, 0)

    def test_pdf_short_native_text_and_read_only_native_task_stay_local(self):
        self.pdf(['tiny'])
        case = self
        class ReadGuard:
            binding = dict(owner='owner', chat='chat', task='separate-read-task', selector='s')
            def __init__(self, *a, **kw):
                self.query = dict(material=case.ref.to_dict(), action='read')
            def check(self, ref): pass
            def release(self): pass
        with patch.object(p, 'MaterialReadGuard', ReadGuard):
            result = self.call_pdf(envelope=False, processing_authority=None,
                material_authority_required=True, material_authority_broker=object(), task_ref='native-read-call')
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self.cap(result)['data']['text'], 'tiny')
        self.assertEqual((self.renders, self.provider.calls), ([],0))
        self.pdf([''])
        with patch.object(p, 'MaterialReadGuard', ReadGuard):
            result = self.call_pdf(material_authority_required=True, material_authority_broker=object())
        self.assertEqual(result['status'], 'unavailable', result)
        self.assertIn('needs_ocr', result['coverage_gaps'])
        self.assertEqual((self.renders, self.provider.calls), ([],0))

    def test_pdf_partial_pages_are_not_complete_or_resent(self):
        self.pdf(['']*4)
        original = self.provider.request
        def partial(task, binding):
            result = original(task, binding)
            value = json.loads(result['choices'][0]['message']['content'])
            value['pages'] = value['pages'][:-1]
            result['choices'][0]['message']['content'] = json.dumps(value)
            return result
        self.provider.request = partial
        first = self.call_pdf()
        self.assertEqual(self.cap(first)['status'], 'partial', first)
        self.assertFalse(self.cap(first)['data']['complete'])
        self.assertIn('ocr_page_failed:3', first['coverage_gaps'])
        self.assertIn('ocr_page_failed:4', first['coverage_gaps'])
        again = self.call_pdf({'job_ref':self.ctx['attempt_id']})
        self.assertEqual(self.cap(again)['status'], 'partial', again)
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_authority_issuer_and_provider_run_outside_json_locks(self):
        import fcntl
        import os
        self.pdf(['']*4)
        def unlocked(*args, **kwargs):
            for path in (self.root/'jobs.json.lock', self.control/'mm-control.json.lock'):
                fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
                try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally: os.close(fd)
        self.authority.on_check = unlocked
        self.authority.on_release = unlocked
        self.provider.after_request = unlocked
        issue = self.ctx['processing_pdf_batch_issuer']
        def checked_issue(**kwargs):
            unlocked()
            return issue(**kwargs)
        self.assertEqual(self.call_pdf(processing_pdf_batch_issuer=checked_issue)['status'], 'ok')
        self.assertEqual(self.provider.calls, 2)

    def test_pdf_revocation_after_claim_prevents_send_and_reclaim(self):
        self.pdf(['']*4)
        claim = self.store.claim_dispatch
        def revoke(attempt):
            claim(attempt)
            self.authority.revoked = True
        with patch.object(self.store, 'claim_dispatch', revoke):
            self.assert_denied(self.call_pdf())
        self.assertEqual(self.provider.calls, 0)
        self.authority.revoked = False
        again = self.call_pdf({'job_ref':self.ctx['attempt_id']})
        self.assertEqual(self.cap(again)['status'], 'partial', again)
        self.assertEqual(self.provider.calls, 0)

    def test_pdf_parent_manifest_missing_at_summary_denies_all_output(self):
        from adapters.multimodal.pdf_ocr import PDFProcessing
        self.pdf(['']*4)
        release = PDFProcessing.release_final
        def lose_parent(scope, result):
            with self.store.state.transaction(dict) as rows: del rows[scope.parent]
            return release(scope, result)
        with patch.object(PDFProcessing, 'release_final', lose_parent):
            self.assert_denied(self.call_pdf())
        self.assertEqual(self.provider.calls, 2)
