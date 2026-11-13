"""Production boundary counterexamples with fake providers and isolated state."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from adapters.multimodal import wire
from adapters.multimodal.asr_coverage import SingleWavCoverageRunner
from adapters.multimodal.job_store import ProcessingJobStore, ProcessingClient
from adapters.multimodal.jobs import JobRunner
from . import test_processing_authority as fixtures
from .test_d03_asr_contract import AudioSegment, SegmentResult, FakeProvider, transcribe_segments
from adapters.multimodal.timeline import merge_asr_chunks


class WireContracts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        runtime = self.root/'runtime.json'
        runtime.write_text(json.dumps(dict(owner='owner', chat='chat')))
        self.args = SimpleNamespace(runtime=str(runtime), env=str(self.root/'bailian.env'), state=str(self.root/'data'))
        self.path = self.root/'multimodal-host.json'
        self.config = dict(owner='owner', chat='chat', blob_root=self.args.state,
            free_quota_only_confirmed=True, mm_control_root=str(self.root/'control'),
            material_authority_required=True, material_authority_broker=str(self.root/'material.sock'),
            profile_ref='school', host_ref='host', task_ref='task',
            processing_authority_broker=str(self.root/'processing.sock'), processing_grant_ttl_s=120,
            asr_completion_socket=str(self.root/'completion.sock'))

    def write(self, cfg):
        self.path.write_text(json.dumps(cfg)); self.path.chmod(0o640)
        return self.path.read_bytes()

    def test_extended_bindings_survive_idempotent_rewire(self):
        self.write(self.config)
        for _ in range(2):
            wire.host_config(self.args)
            self.assertEqual(json.loads(self.path.read_text()), self.config)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)

    def test_incompatible_config_rejected_without_mutation(self):
        for delta in ({'owner':'other'}, {'material_authority_required':'true'},
                      {'material_authority_broker':'relative'}, {'mm_control_root':None},
                      {'free_quota_only_confirmed':1}, {'processing_grant_ttl_s':0},
                      {'profile_ref':''}, {'processing_authority_broker':None}):
            with self.subTest(delta=delta):
                before = self.write(dict(self.config, **delta))
                with self.assertRaises(ValueError): wire.host_config(self.args)
                self.assertEqual(self.path.read_bytes(), before)

    def test_new_config_has_no_invented_attestation(self):
        wire.host_config(self.args)
        self.assertIs(json.loads(self.path.read_text())['free_quota_only_confirmed'], False)


class CandidateContracts(unittest.TestCase):
    def test_zero_duration_is_unknown_without_retry_and_timeline_safe(self):
        for start, end in ((0,0),(1,1),(2,2)):
            fake = FakeProvider([SegmentResult('ok', ({'start_s':start,'end_s':end,'text':'speech'},))])
            result = transcribe_segments(fake, [AudioSegment(0,2)], max_segments=1, max_segment_duration_s=2)
            self.assertEqual(result['outcomes'], ['unknown'])
            self.assertEqual(len(fake.calls), 1)
            self.assertEqual(merge_asr_chunks(result['chunks']), [])

    def test_untimed_and_positive_duration_retained(self):
        for start, end in ((None,None),(0,2)):
            fake = FakeProvider([SegmentResult('ok', ({'start_s':start,'end_s':end,'text':'speech'},))])
            result = transcribe_segments(fake, [AudioSegment(0,2)], max_segments=1, max_segment_duration_s=2)
            self.assertEqual(result['outcomes'], ['ok'])
            self.assertEqual(len(merge_asr_chunks(result['chunks'])), 1)


class WavRecoveryContracts(unittest.TestCase):
    setUp = fixtures.ProcessingTests.setUp

    def operation(self, resume=False):
        ctx = dict(self.ctx, job_store=self.store,
                   material_read_guard=SimpleNamespace(check=lambda ref: self.registry.content(ref)))
        options = {'job_ref':ctx['attempt_id']} if resume else {}
        return ProcessingJobStore(ctx,self.ref,'transcribe_audio',
            dict(material_ref=self.ref.to_dict(),options=options),{'synthetic':True})

    def seed_pending(self, boundary='_archive'):
        store = self.operation()
        with store.invocation():
            client = ProcessingClient(self.provider,store)
            runner = SingleWavCoverageRunner(client,store,self.store.artifact_sink,self.registry)
            task = dict(task_ref=self.ctx['task_ref'], attempt_id=self.ctx['attempt_id'],
                model_id='qwen3-asr-flash', data_category=self.ctx['data_category'], options={}, audio_seconds=1,
                payload={'messages':[{'content':[{'type':'input_audio','input_audio':{'data':self.audio.source(self.ref,0,asynchronous=False)}}]}]})
            # Process death immediately before first archive, after durable success.
            if boundary is None:
                self.assertEqual(runner.start(task,client.binding,material_ref=self.ref,track_ids=[0]).status,'ok')
            else:
                with patch.object(runner,boundary,side_effect=SystemExit('crash-after-durable-success')):
                    with self.assertRaises(SystemExit):
                        runner.start(task,client.binding,material_ref=self.ref,track_ids=[0])
        return self.store.load(self.ctx['attempt_id'])

    def resume(self):
        store = self.operation(resume=True)
        with store.invocation():
            return JobRunner(ProcessingClient(self.provider,store),store,self.store.artifact_sink).resume(self.ctx['attempt_id'])

    def test_pending_recovered_by_actual_generic_consumer_without_second_provider_call(self):
        job, meta = self.seed_pending()
        self.assertEqual(meta['phase'], 'result_pending')
        self.assertIn('input_coverage', meta)
        coverage = copy.deepcopy(meta['input_coverage'])
        result = self.resume()
        self.assertEqual(result.status,'ok',result)
        recovered = self.store.load(job.attempt_id)
        self.assertEqual(recovered[1]['phase'],'archived')
        self.assertEqual(recovered[1]['input_coverage'],coverage)
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(self.resume().status,'ok')
        self.assertEqual(self.provider.calls,1)
        # Exercise the actual export admission under its existing held locks.
        from adapters.multimodal.guard_port import export_locked, _validate
        import os
        with self.store.operation(attempt_id=job.attempt_id,kind='resume') as op:
            with self.store.guard.publication(op.store_epoch):
                with self.store.guard.writer():
                    fds, reg = export_locked(self.store.guard,self.store,self.registry,self.ref,
                        task_ref=job.task_ref,target='meeting',school_uid=os.geteuid())
                    try:
                        self.assertEqual(reg.attempt,job.attempt_id)
                        self.assertEqual(_validate(reg,fds)['input_coverage'],coverage)
                    finally:
                        for fd in fds: os.close(fd)

    def test_tampered_coverage_rejected_before_archive(self):
        job, saved = self.seed_pending()
        self.assertIn('input_coverage',saved)
        mutations = [lambda c: c['input'].__setitem__('total_frames',81),
                     lambda c: c.__setitem__('attempt','other'),
                     lambda c: c.__setitem__('store_id','other'),
                     lambda c: c.__setitem__('completion_sha256','0'*64),
                     lambda c: c.__setitem__('provider_binding_sha256','0'*64),
                     lambda c: c['original'].__setitem__('revision','other'),
                     lambda c: c['input'].__setitem__('channels',True),
                     lambda c: c.__setitem__('version','unsupported')]
        for mutate in mutations:
            meta=copy.deepcopy(saved); mutate(meta['input_coverage'])
            self.store.save(job,meta)
            result = self.resume()
            self.assertEqual(result.status,'needs_authorization')
            self.assertFalse(self.store.load(job.attempt_id)[0].artifact_refs)
            self.assertEqual(self.provider.calls,1)

    def test_legacy_missing_coverage_never_fabricated(self):
        job, meta = self.seed_pending(); meta.pop('input_coverage',None)
        self.store.save(job,meta)
        result = self.resume()
        self.assertEqual(result.status,'ok')
        self.assertNotIn('input_coverage',self.store.load(job.attempt_id)[1])
        self.assertEqual(self.provider.calls,1)
        from adapters.multimodal.guard_port import export_locked, GuardDenied
        import os
        with self.store.operation(attempt_id=job.attempt_id,kind='resume') as op:
            with self.store.guard.publication(op.store_epoch):
                with self.store.guard.writer():
                    with self.assertRaisesRegex(GuardDenied,'archive_required'):
                        export_locked(self.store.guard,self.store,self.registry,self.ref,
                            task_ref=job.task_ref,target='meeting',school_uid=os.geteuid())

    def test_crash_before_usage_recovery_retains_coverage(self):
        job, meta = self.seed_pending('_usage')
        self.assertFalse(job.usage_refs)
        self.assertIn('input_coverage',meta)
        result = self.resume()
        self.assertEqual(result.status,'ok')
        self.assertTrue(self.store.load(job.attempt_id)[0].usage_refs)
        self.assertEqual(self.provider.calls,1)

    def test_recovery_rechecks_current_authority(self):
        job, meta = self.seed_pending()
        self.authority.revoked=True
        with self.assertRaises(PermissionError): self.resume()
        self.assertFalse(self.store.load(job.attempt_id)[0].artifact_refs)
        self.assertEqual(self.provider.calls,1)

    def test_uncertain_submission_retains_unknown_and_never_retries(self):
        self.provider.ambiguous=True
        store=self.operation()
        with store.invocation():
            client=ProcessingClient(self.provider,store)
            runner=SingleWavCoverageRunner(client,store,self.store.artifact_sink,self.registry)
            task=dict(task_ref=self.ctx['task_ref'],attempt_id=self.ctx['attempt_id'],
                model_id='qwen3-asr-flash',data_category=self.ctx['data_category'],options={},audio_seconds=1,
                payload={'messages':[{'content':[{'type':'input_audio','input_audio':{
                    'data':self.audio.source(self.ref,0,asynchronous=False)}}]}]})
            self.assertEqual(runner.start(task,client.binding,material_ref=self.ref,track_ids=[0]).status,'unknown')
        self.assertEqual(self.resume().status,'unknown')
        self.assertEqual(self.provider.calls,1)
        self.assertNotIn('input_coverage',self.store.load(self.ctx['attempt_id'])[1])

    def test_existing_legacy_attempt_cannot_gain_coverage_through_live_runner(self):
        job,meta=self.seed_pending();meta.pop('input_coverage')
        self.store.save(job,meta)
        store=self.operation(resume=True)
        with store.invocation():
            client=ProcessingClient(self.provider,store)
            runner=SingleWavCoverageRunner(client,store,self.store.artifact_sink,self.registry)
            task=dict(task_ref=self.ctx['task_ref'],attempt_id=job.attempt_id,
                model_id='qwen3-asr-flash',data_category=self.ctx['data_category'],options={},audio_seconds=1,
                payload={'messages':[{'content':[{'type':'input_audio','input_audio':{
                    'data':self.audio.source(self.ref,0,asynchronous=False)}}]}]})
            self.assertEqual(runner.start(task,client.binding,material_ref=self.ref,track_ids=[0]).status,'ok')
        self.assertNotIn('input_coverage',self.store.load(job.attempt_id)[1])
        self.assertEqual(self.provider.calls,1)

    def test_uninterrupted_success_retains_existing_coverage_format(self):
        job,meta=self.seed_pending(None)
        self.assertEqual(meta['phase'],'archived')
        self.assertEqual(meta['input_coverage']['version'],'host-wav-coverage/1')
        self.assertEqual(self.resume().status,'ok')
        self.assertEqual(self.provider.calls,1)
