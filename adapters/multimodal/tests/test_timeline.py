import importlib
import math
import unittest
from adapters.capability_contracts.models import locator


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.multimodal.timeline')

    def test_boundary_alignment_and_legal_frame_locators(self):
        segments = [self.m.Segment(s, s + 10, str(s)) for s in (0, 10, 20)]
        timeline = self.m.align(segments, [{'t_s': t, 'duration_s': 1} for t in (0, 9.99, 10, 29, 30)], [])
        self.assertEqual([f['asr_index'] for f in timeline.frames], [0, 0, 1, 2, 2])
        for f in timeline.frames:
            locator(f['locator'])

    def test_missing_timestamps_never_fabricated(self):
        timeline = self.m.align([self.m.Segment(None, None, 'Untimed.')], [{'t_s': 2, 'duration_s': 1}], [])
        self.assertIn('asr_timestamps_unavailable', timeline.gaps)
        self.assertIsNone(timeline.asr[0]['locator'])
        self.assertIsNone(timeline.frames[0]['asr_index'])

    def test_chunk_overlap_complete_sentence_and_final_tail(self):
        chunks = [{'offset_s': 0, 'overlap_s': 0, 'segments': [
            {'start_s': 0, 'end_s': 5, 'text': 'Opening.'},
            {'start_s': 6, 'end_s': 8, 'text': 'Same sentence.'},
            {'start_s': 8, 'end_s': 10, 'text': 'Boundary sentence'}]},
            {'offset_s': 5, 'overlap_s': 5, 'segments': [
                {'start_s': 1, 'end_s': 3, 'text': ' Same sentence. '},
                {'start_s': 3, 'end_s': 7, 'text': 'Boundary sentence is complete.'},
                {'start_s': 7, 'end_s': 10, 'text': 'Final tail.'}]}]
        out = self.m.merge_asr_chunks(chunks)
        self.assertEqual([s.text for s in out], ['Opening.', 'Same sentence.', 'Boundary sentence is complete.', 'Final tail.'])
        self.assertEqual(len(out), 4)
        self.assertEqual((out[-1].start_s, out[-1].end_s), (12, 15))

    def test_repeated_text_outside_overlap_preserved(self):
        out = self.m.merge_asr_chunks([{'offset_s': o, 'overlap_s': 5, 'segments': [
            {'start_s': 0, 'end_s': 2, 'text': 'Again.'}]} for o in (0, 20)])
        self.assertEqual(len(out), 2)

    def test_frame_budget_and_exact_nearest_frame_coverage(self):
        sparse = self.m.plan_frames(60, frame_budget=1, max_coverage_gap_s=10)
        self.assertEqual(len(sparse.timestamps_s), 1)
        self.assertTrue(sparse.uncovered_ranges)
        self.assertAlmostEqual(sparse.coverage_ratio, 1 / 3)
        full = self.m.plan_frames(60, frame_budget=4, max_coverage_gap_s=10)
        self.assertEqual(full.uncovered_ranges, ())
        focused = self.m.plan_frames(60, frame_budget=4, max_coverage_gap_s=10, focus_ranges=((0, 10),))
        self.assertTrue(focused.uncovered_ranges)
        self.assertTrue(all(0 <= t <= 10 for t in focused.timestamps_s))

    def test_unknown_duration_and_invalid_limits(self):
        p = self.m.plan_frames(None, frame_budget=2, max_coverage_gap_s=10)
        self.assertIsNone(p.coverage_ratio)
        self.assertIn('duration_unknown', p.gaps)
        for args in ((60, 0, 10), (60, True, 10), (math.inf, 2, 10), (60, 2, 0)):
            with self.assertRaises(ValueError):
                self.m.plan_frames(args[0], frame_budget=args[1], max_coverage_gap_s=args[2])

    def test_subtitles_and_asr_stay_separate_with_conflict(self):
        tl = self.m.align([self.m.Segment(0, 10, 'ASR words.')], [],
                          [{'start_s': 0, 'end_s': 10, 'text': 'Caption words.'}])
        self.assertEqual(tl.asr[0]['evidence_kind'], 'transcript_raw')
        self.assertEqual(tl.subtitles[0]['evidence_kind'], 'original')
        self.assertEqual(len(tl.conflicts), 1)
        self.assertEqual(set(tl.conflicts[0]), {'asr', 'subtitle'})
        self.assertEqual(tl.conflicts[0]['asr']['evidence_kind'], 'transcript_raw')
        self.assertNotIn('text', tl.to_dict())
