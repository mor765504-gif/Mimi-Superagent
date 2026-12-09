import importlib
import importlib.util
import json
from contextlib import contextmanager
from types import SimpleNamespace
import threading
import unittest
import httpx
from adapters.capability_contracts import CapabilityResult, EvidenceItem, ProviderJob, may_resubmit
from .bailian_fakes import (FakeHTTP, FakeUsage, FakeStore, FakeArtifacts, AudioFixture,
                            binding_values, secret_reader, task, reply, accepted, completed, transcript)


class BoundFixtureStore(FakeStore):
    """Explicit test host ports for old wire fixtures, not production authority.

    Real cross-process/current-authority behavior lives in test_recovery.
    """
    def __init__(self):
        super().__init__()
        self.lock=threading.Lock()
        self.claimed=set()
        self.material_ref=None

    @contextmanager
    def operation(self, **kw):
        with self.lock: yield SimpleNamespace(store_epoch='synthetic-epoch')

    @contextmanager
    def provider_call(self):
        yield

    def claim_dispatch(self,attempt_id):
        if attempt_id in self.claimed:
            from adapters.multimodal.production import MMRecoveryError
            raise MMRecoveryError('submission_unknown','unknown')
        self.claimed.add(attempt_id)

    def release_result(self,candidate,**kw):
        return candidate


class ASRJobTests(unittest.TestCase):
    def setUp(self):
        for name in ('providers.bailian', 'asr', 'jobs'):
            self.assertIsNotNone(importlib.util.find_spec('adapters.multimodal.' + name),
                                 'M2 ASR/job implementation missing: ' + name)
        self.api = importlib.import_module('adapters.multimodal.providers.bailian')
        self.asr = importlib.import_module('adapters.multimodal.asr')
        self.jobs = importlib.import_module('adapters.multimodal.jobs')
        self.binding = self.api.BailianBinding(**binding_values())
        self.http = FakeHTTP()
        self.usage, self.store, self.artifacts = FakeUsage(), BoundFixtureStore(), FakeArtifacts()
        self.audio = AudioFixture()
        self.addCleanup(self.audio.temp.cleanup)
        self.store.material_ref=self.audio.material
        self.host = self.audio.host(self.binding, self.store, self.artifacts)
        self.client = self.api.BailianClient(self.binding, self.http.transport, secret_reader, self.usage)
        self.addCleanup(self.client.close)

    def transcribe(self, options=None):
        return self.asr.transcribe_audio(self.audio.material, options or {}, host_ctx=self.host, client=self.client)

    def runner(self):
        return self.jobs.JobRunner(self.client, self.store, self.artifacts)

    def test_short_audio_sync_raw_clean_and_no_invented_timestamps(self):
        self.http.steps = [reply({'choices': [{'message': {'content': '  Do not pay 42.\n'}}],
                                 'usage': {'input_tokens': 8, 'output_tokens': 6, 'audio_seconds': 1}})]
        result = self.transcribe()
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['transcript_raw'], '  Do not pay 42.\n')
        self.assertEqual(result.data['transcript_clean'], 'Do not pay 42.')
        self.assertIsNone(result.data['word_timestamps'])
        items = [EvidenceItem.from_dict(item) for item in result.to_dict()['data']['items']]
        self.assertEqual([item.evidence_kind for item in items], ['transcript_raw', 'transcript_clean'])
        self.assertTrue(all(item.locator is None for item in items))
        self.assertEqual(self.http.requests[0].url.path, '/compatible-mode/v1/chat/completions')
        self.assertEqual(self.audio.material.sha256, items[0].material_ref.sha256)
        self.assertEqual(len(self.usage.records), 1)

    def test_long_audio_accepted_is_not_complete_and_has_task_id(self):
        self.audio.duration = 120
        self.http.steps = [accepted()]
        result = self.transcribe()
        self.assertEqual(result.status, 'running')
        self.assertEqual(result.job_ref, 'attempt:synthetic')
        job, meta = self.store.load(result.job_ref)
        self.assertIsInstance(job, ProviderJob)
        self.assertEqual(job.state, 'accepted')
        self.assertEqual(job.provider_job_id, 'synthetic-job')
        self.assertFalse(may_resubmit(job))
        self.assertEqual(self.artifacts.rows, {})
        self.assertEqual(len(self.http.requests), 1)
        self.assertEqual(self.http.requests[0].url.path, '/api/v1/services/audio/asr/transcription')

    def test_attempt_is_durable_before_any_send(self):
        self.audio.duration = 120
        self.http.steps = [accepted()]
        def before_send(request):
            row = self.store.load('attempt:synthetic')
            self.assertIsNotNone(row)
            self.assertEqual(row[0].state, 'unknown')
            self.assertEqual(row[1]['phase'], 'submitting')
        self.http.before_send = before_send
        self.transcribe()

    def test_submit_timeout_unknown_never_resubmits_even_after_restart(self):
        self.audio.duration = 120
        self.http.steps = [httpx.ReadTimeout('synthetic response lost')]
        result = self.transcribe()
        self.assertEqual(result.status, 'unknown')
        for _ in range(2):
            result = self.runner().resume('attempt:synthetic')
            self.assertEqual(result.status, 'unknown')
        self.assertEqual(len(self.http.requests), 1)
        job, _ = self.store.load('attempt:synthetic')
        self.assertFalse(may_resubmit(job))
        self.assertEqual(self.usage.records[job.attempt_id]['usage_status'], 'unknown')
        self.assertIsNone(self.usage.records[job.attempt_id]['usage'])
        self.assertEqual(self.usage.calls, 1)

    def test_restart_polls_same_job_downloads_and_archives_bytes(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript())]
        initial = self.transcribe()
        result = self.runner().resume(initial.job_ref)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(self.http.requests[1].method, 'GET')
        self.assertEqual(self.http.requests[1].url.path, '/api/v1/tasks/synthetic-job')
        self.assertEqual(sum(request.method == 'POST' for request in self.http.requests), 1)
        self.assertEqual(json.loads(self.artifacts.rows[initial.job_ref][0]), transcript())
        job, _ = self.store.load(initial.job_ref)
        self.assertEqual(job.state, 'succeeded')
        self.assertEqual(job.artifact_refs, ('blob:result-attempt:synthetic',))
        self.runner().resume(initial.job_ref)
        self.assertEqual(len(self.http.requests), 3)
        self.assertEqual(self.usage.calls, 1)

    def test_transcribe_reentry_recovers_transcript_and_real_sentence_times(self):
        self.audio.duration = 120
        sentences = [{'text': 'Do not pay 42.', 'begin_time': 1000, 'end_time': 3000}]
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript(sentences=sentences))]
        self.transcribe()
        result = self.transcribe()
        self.assertEqual(result.data['transcript_raw'], '  Do not pay 42.\n')
        self.assertEqual(result.data['items'][2]['locator'], {'kind': 'time_range', 'start_s': 1.0, 'end_s': 3.0})
        self.assertIsNone(result.data['word_timestamps'])

    def test_lost_submit_response_without_task_id_is_unknown(self):
        self.audio.duration = 120
        self.http.steps = [reply({'output': {'task_status': 'PENDING'}})]
        self.assertEqual(self.transcribe().status, 'unknown')
        self.assertEqual(self.runner().resume('attempt:synthetic').status, 'unknown')
        self.assertEqual(len(self.http.requests), 1)

    def test_poll_timeout_preserves_job_id_and_does_not_submit(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), httpx.ReadTimeout('synthetic'), reply({'output': {'task_id': 'synthetic-job', 'task_status': 'RUNNING'}})]
        self.transcribe()
        self.assertEqual(self.runner().resume('attempt:synthetic').status, 'unknown')
        result = self.runner().resume('attempt:synthetic')
        self.assertEqual(result.status, 'running')
        self.assertEqual(self.store.load(result.job_ref)[0].provider_job_id, 'synthetic-job')
        self.assertEqual(sum(request.method == 'POST' for request in self.http.requests), 1)

    def test_expired_result_url_is_not_archive_and_refetch_uses_same_job(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed(), (410, b'expired', {}), completed(), reply(transcript())]
        self.transcribe()
        result = self.runner().resume('attempt:synthetic')
        self.assertEqual(result.status, 'partial')
        self.assertIn('result_url_expired', result.gaps)
        self.assertEqual(self.artifacts.rows, {})
        self.assertEqual(self.store.load(result.job_ref)[0].state, 'succeeded')
        self.assertNotIn('https://', str(result.to_dict()))
        recovered = self.runner().resume(result.job_ref)
        self.assertEqual(recovered.status, 'partial')  # missing billing remains unknown
        self.assertEqual(len(self.artifacts.rows), 1)
        self.assertEqual(sum(request.method == 'POST' for request in self.http.requests), 1)
        self.assertEqual(self.usage.calls, 1)

    def test_bad_result_mime_and_oversize_never_archived(self):
        for content, headers, limit, gap in [(b'<html>login</html>', {'content-type': 'text/html'}, 1000, 'result_mime_mismatch'),
                                             (b'123456789', {'content-type': 'application/json'}, 8, 'result_too_large')]:
            with self.subTest(gap=gap):
                self.store.rows.clear()
                self.store.claimed.clear()
                self.audio.duration = 120
                self.host['max_result_bytes'] = limit
                self.http.steps = [accepted(), completed(), (200, content, headers)]
                self.transcribe()
                result = self.runner().resume('attempt:synthetic')
                self.assertIn(gap, result.gaps)
                self.assertEqual(self.artifacts.rows, {})

    def test_missing_usage_is_unknown_not_zero(self):
        self.http.steps = [reply({'choices': [{'message': {'content': 'synthetic'}}]})]
        result = self.transcribe()
        self.assertEqual(result.status, 'partial')
        self.assertIn('usage_unknown', result.gaps)
        record = self.usage.records['attempt:synthetic']
        self.assertIsNone(record['usage'])
        self.assertEqual(record['usage_status'], 'unknown')
        self.assertEqual(self.store.load('attempt:synthetic')[0].state, 'succeeded')

    def test_multi_track_requires_choice_and_records_only_selected_track(self):
        self.audio.tracks = [0, 1]
        self.assertEqual(self.transcribe().status, 'unavailable')
        self.assertEqual(len(self.http.requests), 0)
        self.assertEqual(self.audio.source_calls, [])
        self.http.steps = [reply({'choices': [{'message': {'content': 'track one'}}], 'usage': {'audio_seconds': 1}})]
        result = self.transcribe({'track_id': 1})
        self.assertEqual(result.status, 'ok')
        self.assertEqual(self.audio.source_calls, [(1, False)])
        record = self.usage.records['attempt:synthetic']
        self.assertEqual(record['track_ids'], [1])
        self.assertEqual(record['usage']['audio_seconds'], 1)

    def test_missing_profile_limit_or_unsafe_source_does_not_send(self):
        for field in ('audio_profile', 'asr_sync_max_duration_s', 'audio_source'):
            host = dict(self.host)
            host.pop(field)
            result = self.asr.transcribe_audio(self.audio.material, {}, host_ctx=host, client=self.client)
            self.assertIn(result.status, ('unavailable', 'needs_authorization'))
        self.audio.duration = 120
        self.host['audio_source'] = lambda *args, **kwargs: 'http://127.0.0.1/private'
        self.assertEqual(self.transcribe().status, 'needs_authorization')
        self.assertEqual(len(self.http.requests), 0)

    def test_invalid_options_tracks_and_hash_do_not_send(self):
        for options in ({'region': 'other'}, {'track_id': 5}, {'track_id': True}, {'language': 1}):
            self.assertEqual(self.transcribe(options).status, 'unavailable')
        (self.audio.root / 'audio').write_bytes(b'changed')
        self.assertEqual(self.transcribe().status, 'failed')
        self.assertEqual(len(self.http.requests), 0)

    def test_save_failure_prevents_submission(self):
        self.store.fail_save = True
        self.audio.duration = 120
        result = self.transcribe()
        self.assertIn('job_store_unavailable', result.gaps)
        self.assertEqual(len(self.http.requests), 0)

    def test_crash_after_send_before_acceptance_save_keeps_unknown(self):
        self.audio.duration = 120
        def accepted_then_store_down(request):
            self.store.fail_save = True
            return httpx.Response(200, json={'output': {'task_id': 'synthetic-job', 'task_status': 'PENDING'}})
        self.http.steps = [accepted_then_store_down]
        result = self.transcribe()
        self.assertEqual(result.status, 'unknown')
        self.store.fail_save = False
        result = self.runner().resume('attempt:synthetic')
        self.assertEqual(result.status, 'unknown')
        self.assertEqual(len(self.http.requests), 1)

    def test_missing_attempt_is_not_permission_to_resubmit(self):
        result = self.runner().resume('not-in-store')
        self.assertEqual(result.status, 'unknown')
        self.assertEqual(len(self.http.requests), 0)

    def test_provider_failed_and_cancelled_remain_terminal_without_resubmit(self):
        for terminal in ('FAILED', 'CANCELED'):
            with self.subTest(terminal=terminal):
                self.store.rows.clear()
                self.store.claimed.clear()
                self.audio.duration = 120
                self.http.steps = [accepted(), reply({'output': {'task_id': 'synthetic-job', 'task_status': terminal}})]
                self.transcribe()
                result = self.runner().resume('attempt:synthetic')
                self.assertEqual(result.status, 'failed')
                before = len(self.http.requests)
                self.runner().resume('attempt:synthetic')
                self.assertEqual(len(self.http.requests), before)

    def test_artifact_store_failure_recovery_does_not_recharge(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript()), completed({'audio_seconds': 120}), reply(transcript())]
        self.transcribe()
        self.artifacts.fail = True
        self.assertIn('artifact_store_unavailable', self.runner().resume('attempt:synthetic').gaps)
        self.artifacts.fail = False
        self.assertEqual(self.runner().resume('attempt:synthetic').status, 'ok')
        self.assertEqual(self.usage.calls, 1)
        self.assertEqual(sum(request.method == 'POST' for request in self.http.requests), 1)

    def test_usage_sink_save_crash_replay_is_idempotent(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript())]
        self.transcribe()
        original = self.usage.record_once
        def record_then_crash(attempt_id, record):
            value = original(attempt_id, record)
            self.store.fail_save = True
            return value
        self.usage.record_once = record_then_crash
        result = self.runner().resume('attempt:synthetic')
        self.assertIn('job_store_unavailable', result.gaps)
        self.store.fail_save = False
        self.usage.record_once = original
        self.http.steps = [completed({'audio_seconds': 120}), reply(transcript())]
        self.runner().resume('attempt:synthetic')
        self.assertEqual(len(self.usage.records), 1)
        self.assertEqual(sum(request.method == 'POST' for request in self.http.requests), 1)

    def test_same_attempt_changed_language_or_terms_is_rejected(self):
        self.audio.duration = 120
        self.http.steps = [accepted()]
        self.transcribe({'language': 'en'})
        result = self.transcribe({'language': 'zh'})
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIn('attempt_binding_mismatch', result.gaps)
        self.assertEqual(len(self.http.requests), 1)

    def test_usage_sink_outage_recovers_without_network_or_duplicate_usage(self):
        original = self.usage.record_once
        self.usage.record_once = lambda *args: None
        self.http.steps = [reply({'choices': [{'message': {'content': 'synthetic'}}], 'usage': {'audio_seconds': 1}})]
        result = self.transcribe()
        self.assertIn('usage_record_pending', result.gaps)
        self.usage.record_once = original
        result = self.runner().resume('attempt:synthetic')
        self.assertEqual(result.status, 'ok')
        self.assertEqual(len(self.http.requests), 1)
        self.assertEqual(len(self.usage.records), 1)
        self.assertEqual(self.usage.calls, 1)

    def test_unknown_usage_sink_outage_recovers_once(self):
        self.audio.duration = 120
        original = self.usage.record_once
        self.usage.record_once = lambda *args: None
        self.http.steps = [httpx.ReadTimeout('synthetic')]
        self.transcribe()
        self.usage.record_once = original
        self.assertEqual(self.runner().resume('attempt:synthetic').status, 'unknown')
        self.runner().resume('attempt:synthetic')
        self.assertEqual(len(self.http.requests), 1)
        self.assertEqual(len(self.usage.records), 1)
        self.assertEqual(self.usage.calls, 1)

    def test_atomic_create_conflict_without_visible_row_is_unknown_not_recursion(self):
        self.store.create = lambda job, meta: False
        self.audio.duration = 120
        result = self.transcribe()
        self.assertEqual(result.status, 'unknown')
        self.assertIn('attempt_not_found', result.gaps)
        self.assertEqual(len(self.http.requests), 0)

    def test_expired_url_persists_need_to_refetch_phase(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed(), (410, b'expired', {})]
        self.transcribe()
        self.runner().resume('attempt:synthetic')
        job, meta = self.store.load('attempt:synthetic')
        self.assertEqual(meta['phase'], 'result_needs_refetch')
        self.assertEqual(meta['result_gap'], 'result_url_expired')
        self.assertEqual(job.artifact_refs, ())

    def test_provider_region_and_model_gap_blocks_before_audio_source(self):
        self.host['binding'] = self.api.BailianBinding(**binding_values(
            openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1'))
        result = self.transcribe()
        self.assertEqual(result.status, 'needs_authorization')
        self.assertEqual(self.audio.source_calls, [])
        self.assertEqual(len(self.http.requests), 0)

    def test_changed_material_track_or_host_task_cannot_adopt_attempt(self):
        self.audio.duration = 120
        self.http.steps = [accepted()]
        self.transcribe()
        self.host['task_ref'] = 'task:other'
        self.assertEqual(self.transcribe().status, 'needs_authorization')
        self.assertEqual(len(self.http.requests), 1)

    def test_existing_attempt_missing_original_or_source_can_still_poll(self):
        self.audio.duration = 120
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript())]
        self.transcribe()
        (self.audio.root / 'audio').unlink()
        self.host.pop('audio_source')
        # A host-authenticated resume needs no original bytes or fresh upload URL.
        result = self.runner().resume('attempt:synthetic')
        self.assertEqual(result.status, 'ok')
        self.assertEqual(len(self.http.requests), 3)

    def test_real_word_timestamps_preserved_and_not_created_for_missing_words(self):
        self.audio.duration = 120
        words = [{'text': 'not', 'begin_time': 1000, 'end_time': 1300}]
        sentences = [{'text': 'not', 'begin_time': 1000, 'end_time': 1300, 'words': words}]
        self.http.steps = [accepted(), completed({'audio_seconds': 120}), reply(transcript('not', sentences))]
        self.transcribe()
        result = self.transcribe()
        self.assertEqual(result.to_dict()['data']['word_timestamps'], words)

    def test_provider_permission_denial_still_records_sent_attempt_usage_unknown(self):
        self.http.steps = [reply({'message': 'synthetic denial'}, 403)]
        result = self.transcribe()
        self.assertEqual(result.status, 'unavailable')
        self.assertEqual(len(self.http.requests), 1)
        self.assertEqual(len(self.usage.records), 1)
        self.assertEqual(self.usage.records['attempt:synthetic']['usage_status'], 'unknown')

    def test_long_transcription_does_not_silently_ignore_terms(self):
        self.audio.duration = 120
        result = self.transcribe({'terms': ['synthetic-term']})
        self.assertEqual(result.status, 'unavailable')
        self.assertIn('filetrans_terms_not_supported', result.gaps)
        self.assertEqual(len(self.http.requests), 0)
