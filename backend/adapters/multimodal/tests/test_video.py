import ast
import importlib
from pathlib import Path
import unittest
from adapters.capability_contracts import EvidenceItem, EvidencePack
from .video_fakes import VideoFixture


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.multimodal.video')

    def fixture(self, **kw):
        f = VideoFixture(**kw)
        self.addCleanup(f.close)
        return f

    def run_video(self, f, options=None):
        return self.m.analyze_video(f.video, 'What happens?', options or {}, host_ctx=f.host, client=f.client)

    def test_e2e_subtitles_asr_frames_partial_and_usage(self):
        f = self.fixture()
        r = self.run_video(f)
        self.assertEqual(r.status, 'partial')
        self.assertIn('frames_not_covering_full_video', r.gaps)
        self.assertFalse(r.data['watched_full_video'])
        self.assertEqual(r.data['frames_seen'], 1)
        self.assertTrue(r.data['timeline']['subtitles'])
        self.assertTrue(r.data['timeline']['asr'])
        self.assertIn('asr_index', r.data['timeline']['frames'][0])
        self.assertEqual(len(r.data['timeline']['conflicts']), 1)
        items = [EvidenceItem.from_dict(x) for x in r.to_dict()['data']['items']]
        for item in items:
            if item.evidence_kind == 'original':
                self.assertEqual(item.material_ref, f.video)
        self.assertTrue(any(i.evidence_kind == 'derived' and i.locator
                            and i.locator['kind'] == 'time_range' for i in items))
        EvidencePack.from_dict(r.to_dict()['data']['evidence_pack'])
        self.assertEqual(len(f.usage.records), 2)
        self.assertEqual(len(r.usage_refs), 2)
        self.assertEqual(f.media.calls[1][0], 'subtitles')

    def test_multiple_audio_tracks_no_asr_send(self):
        f = self.fixture()
        f.media.audio_tracks.append({'track_id': 'other', 'language': 'zh'})
        r = self.run_video(f)
        self.assertEqual(r.status, 'unknown')
        self.assertIn('audio_track_selection_required', r.gaps)
        self.assertEqual(len(f.http.requests), 0)
        self.assertTrue(r.data['timeline']['subtitles'])

    def test_async_resume_polls_same_job_without_submission(self):
        f = self.fixture(asynchronous=True)
        r = self.run_video(f)
        self.assertEqual(r.status, 'running')
        self.assertEqual(len(f.http.requests), 1)
        f.host['resume_job_ref'] = r.job_ref
        r2 = self.run_video(f)
        self.assertEqual(r2.job_ref, r.job_ref)
        self.assertTrue(r2.data['timeline']['asr'])
        self.assertEqual(sum(x.method == 'POST' and '/audio/asr/' in str(x.url) for x in f.http.requests), 1)
        self.assertEqual(sum(x.method == 'GET' and '/tasks/' in str(x.url) for x in f.http.requests), 1)

    def test_missing_resume_never_submits(self):
        f = self.fixture()
        f.host['resume_job_ref'] = 'attempt:missing'
        r = self.run_video(f)
        self.assertEqual(r.status, 'unknown')
        self.assertEqual(len(f.http.requests), 0)

    def test_lost_existing_resume_receipt_never_resubmits(self):
        f = self.fixture(asynchronous=True)
        running = self.run_video(f)
        f.host['resume_job_ref'] = running.job_ref
        f.store.rows.clear()
        r = self.run_video(f)
        self.assertEqual(r.status, 'unknown')
        self.assertIn('attempt_not_found', r.gaps)
        self.assertEqual(len(f.http.requests), 1)

    def test_ambiguous_asr_submission_never_resubmits(self):
        import httpx
        f = self.fixture(asynchronous=True)
        f.http.steps[0] = httpx.ReadTimeout('synthetic interrupted submit')
        first = self.run_video(f)
        self.assertEqual(first.status, 'unknown')
        f.host['resume_job_ref'] = first.job_ref
        second = self.run_video(f)
        self.assertEqual(second.status, 'unknown')
        self.assertEqual(second.job_ref, first.job_ref)
        self.assertEqual(len(f.http.requests), 1)

    def test_unrequested_or_duplicate_frames_never_sent(self):
        for times in ([0], [30, 30]):
            with self.subTest(times=times):
                f = self.fixture()
                f.media.returned_times = times
                r = self.run_video(f)
                self.assertIn('frame_extraction_unavailable', r.gaps)
                self.assertEqual(r.data['frames_seen'], 0)
                self.assertEqual(len(f.http.requests), 1)  # ASR only

    def test_video_and_audio_policy_denials_before_any_send(self):
        for policy in (('audio',), ('video',)):
            with self.subTest(policy=policy):
                f = self.fixture(policy=policy)
                r = self.run_video(f)
                self.assertEqual(r.status, 'needs_authorization')
                self.assertEqual(len(f.http.requests), 0)
                self.assertEqual(len(f.usage.records), 0)

    def test_missing_port_and_forbidden_imports(self):
        f = self.fixture()
        del f.host['media_tools']
        r = self.run_video(f)
        self.assertEqual(r.status, 'unavailable')
        self.assertIn('media_tools_unavailable', r.gaps)
        for name in ('video.py', 'timeline.py'):
            tree = ast.parse((Path(__file__).parents[1] / name).read_text())
            for node in ast.walk(tree):
                imports = ([x.name for x in node.names] if isinstance(node, ast.Import)
                           else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
                self.assertFalse(any('subprocess' in x.split('.') or 'omni' in x.split('.') for x in imports))

    def test_omni_configuration_has_no_effect(self):
        f1, f2 = self.fixture(), self.fixture()
        f2.host['omni_model_id'] = 'synthetic-omni'
        self.assertEqual(self.run_video(f1).status, self.run_video(f2).status)

    def test_invalid_options_and_html_video_do_not_send(self):
        f = self.fixture()
        for opts in ({'bad': 1}, {'audio_track': 0}, {'focus_ranges': [[-1, 5]]}, {'language': ''}):
            r = self.run_video(f, opts)
            self.assertEqual(r.status, 'failed')
            self.assertIn('invalid_options', r.gaps)
        f.video = f.material('video', b'<html>not a video</html>', 'video/mp4', 'synthetic.mp4')
        self.assertEqual(self.run_video(f).status, 'failed')
        self.assertEqual(len(f.http.requests), 0)
        self.assertEqual(f.media.calls, [])

    def test_unknown_duration_never_claims_full_coverage(self):
        f = self.fixture()
        f.media.duration = None
        r = self.run_video(f)
        self.assertIn('duration_unknown', r.gaps)
        self.assertIsNone(r.data['coverage_ratio'])
        self.assertEqual(r.data['coverage_status'], 'unknown')
        self.assertFalse(r.data['watched_full_video'])

    def test_missing_usage_is_unknown_not_zero(self):
        f = self.fixture(missing_usage=True)
        r = self.run_video(f)
        self.assertIn('usage_unknown', r.gaps)
        records = list(f.usage.records.values())
        self.assertTrue(any(x['usage_status'] == 'unknown' and x['usage'] is None for x in records))

    def test_invalid_or_missing_extracted_frames_leave_coverage_gap(self):
        f = self.fixture()
        f.media.returned_times = []
        r = self.run_video(f)
        self.assertEqual(r.data['frames_seen'], 0)
        self.assertEqual(r.data['coverage_ratio'], 0)
        self.assertFalse(r.data['watched_full_video'])
        self.assertIn('frames_not_covering_full_video', r.gaps)

    def test_complete_sampling_coverage_with_matching_subtitles(self):
        f = self.fixture(frame_budget=4)
        f.media.subtitles[0]['text'] = 'First.'
        r = self.run_video(f)
        self.assertEqual(r.status, 'ok')
        self.assertEqual(r.data['coverage_ratio'], 1)
        self.assertEqual(r.data['uncovered_ranges'], ())
        self.assertTrue(r.data['watched_full_video'])
        self.assertLessEqual(r.data['frames_seen'], 4)
        self.assertEqual(len(f.usage.records), 1 + r.data['frames_seen'])
        for frame in r.data['timeline']['frames']:
            self.assertLessEqual(frame['duration_s'], 10)

    def test_asr_without_timestamps_keeps_null_locator(self):
        f = self.fixture()
        f.http.steps[0] = (200, {'choices': [{'message': {'content': 'Untimed words.'}}],
                                  'usage': {'input_tokens': 7}}, {'content-type': 'application/json'})
        r = self.run_video(f)
        self.assertIn('asr_timestamps_unavailable', r.gaps)
        self.assertIsNone(r.data['timeline']['asr'][0]['locator'])
        self.assertIsNone(r.data['timeline']['frames'][0]['asr_index'])

    def test_partially_timed_asr_preserves_untimed_sentence(self):
        f = self.fixture()
        response = f.http.steps[0][1]
        response['transcripts'][0]['sentences'][1].pop('begin_time')
        response['transcripts'][0]['sentences'][1].pop('end_time')
        r = self.run_video(f)
        self.assertIn('asr_timestamps_unavailable', r.gaps)
        self.assertEqual(len(r.data['timeline']['asr']), 3)
        self.assertEqual(r.data['timeline']['asr'][1]['text'], 'Second.')
        self.assertIsNone(r.data['timeline']['asr'][1]['locator'])

    def test_selected_audio_track_and_attribute_host(self):
        from types import SimpleNamespace
        f = self.fixture()
        f.media.audio_tracks.append({'track_id': 'other', 'language': 'zh'})
        f.host = SimpleNamespace(**f.host)
        r = self.run_video(f, {'audio_track': 'other'})
        self.assertEqual(r.status, 'partial')
        self.assertIn(('audio', 'other'), f.media.calls)

    def test_focus_ranges_limit_frames_and_report_rest(self):
        f = self.fixture(frame_budget=4)
        r = self.run_video(f, {'focus_ranges': [[0, 10]]})
        self.assertTrue(all(0 <= x['t_s'] <= 10 for x in r.data['timeline']['frames']))
        self.assertTrue(r.data['uncovered_ranges'])
        self.assertFalse(r.data['watched_full_video'])
