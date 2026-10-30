import unittest

# Load the isolated candidate without importing the production provider package.
import importlib.util
import pathlib
import sys
spec = importlib.util.spec_from_file_location('d03_asr_contract', pathlib.Path(__file__).parents[1] / 'providers' / 'd03_asr_contract.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
AudioSegment, SegmentResult, transcribe_segments = module.AudioSegment, module.SegmentResult, module.transcribe_segments
from adapters.multimodal.timeline import merge_asr_chunks


class FakeProvider:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def transcribe(self, segment):
        self.calls.append(segment)
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


class ContractTests(unittest.TestCase):
    def test_long_audio_offsets_and_overlap_use_existing_timeline(self):
        plan = [AudioSegment(0, 60), AudioSegment(55, 60, 5), AudioSegment(110, 20, 5)]
        fake = FakeProvider([SegmentResult('ok', ({'start_s': 56, 'end_s': 59, 'text': 'hello'},)),
                             SegmentResult('ok', ({'start_s': 1, 'end_s': 4, 'text': 'hello'},)),
                             SegmentResult('ok', ({'start_s': 2, 'end_s': 3, 'text': 'end'},))])
        result = transcribe_segments(fake, plan, max_segments=3, max_segment_duration_s=60)
        merged = merge_asr_chunks(result['chunks'])
        self.assertEqual([(x.start_s, x.text) for x in merged], [(56, 'hello'), (112, 'end')])
        self.assertEqual(result['outcomes'], ['ok'] * 3)
        self.assertEqual(len(fake.calls), 3)

    def test_failure_and_ambiguous_exception_are_distinct_without_retry(self):
        fake = FakeProvider([SegmentResult('failed'), TimeoutError(), SegmentResult('unknown')])
        result = transcribe_segments(fake, [AudioSegment(0, 1), AudioSegment(1, 1), AudioSegment(2, 1)],
                                     max_segments=3, max_segment_duration_s=1)
        self.assertEqual(result['outcomes'], ['failed', 'unknown', 'unknown'])
        self.assertEqual(len(fake.calls), 3)
        self.assertTrue(all(not c['segments'] for c in result['chunks']))

    def test_invalid_plan_rejected_before_any_call(self):
        fake = FakeProvider([])
        with self.assertRaises(ValueError):
            transcribe_segments(fake, [AudioSegment(0, 1), AudioSegment(3, 1)],
                                max_segments=2, max_segment_duration_s=1)
        self.assertEqual(fake.calls, [])

    def test_invalid_provider_response_is_unknown(self):
        fake = FakeProvider([SegmentResult('ok', ({'start_s': 0, 'end_s': 2, 'text': 'x'},))])
        result = transcribe_segments(fake, [AudioSegment(0, 1)], max_segments=1, max_segment_duration_s=1)
        self.assertEqual(result['outcomes'], ['unknown'])


if __name__ == '__main__':
    unittest.main()
