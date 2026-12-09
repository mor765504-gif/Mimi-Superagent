import unittest
from deploy.mimi_cli.mimi_asr_features import _normalize_local_segments

class LocalTranscriptTimestamps(unittest.TestCase):
    def test_whisper_tail_clamped_to_last_complete_source_millisecond(self):
        self.assertEqual(_normalize_local_segments([(0., 3.44, 'hello'), (5.54, 6.74, 'world')], 294912, 44100),
                         [(0, 3440, 'hello'), (5540, 6687, 'world')])
    def test_bad_or_unbounded_result_is_not_published(self):
        for segments in ([], [(0, 6.79, 'x')], [(6.69, 6.7, 'x')],
                         [(0, float('nan'), 'x')], [(0, 1, '')], [(0, 0, 'x')]):
            with self.subTest(segments=segments), self.assertRaises(ValueError):
                _normalize_local_segments(segments, 294912, 44100)
