import unittest

from adapters.multimodal.providers.d03_asr_contract import AudioSegment, transcribe_segments
from adapters.multimodal.providers.qwen_local import QwenLocalAdapter
from adapters.multimodal.providers.moss_local import MossLocalAdapter
from adapters.multimodal.providers.firered_local import FireRedLocalAdapter


class Driver:
    def __init__(self): self.calls = []
    def capabilities(self): return {'available': True}
    def submit(self, segment):
        self.calls.append(('submit', segment))
        return {'status': 'accepted', 'provider_job_id': 'job-1'}
    def query(self, job_id):
        self.calls.append(('query', job_id))
        return {'status': 'ok', 'provider_job_id': job_id}
    def result(self, job_id):
        self.calls.append(('result', job_id))
        return {'status': 'ok', 'provider_job_id': job_id, 'segments': ({'start_s': 0, 'end_s': 1, 'text': 'hello'},)}


class AdapterTests(unittest.TestCase):
    def test_direct_results_validate_segments_without_resubmitting(self):
        invalid = [({'bad': 'value'},), ('bad',),
                   ({'start_s': 1, 'end_s': 1, 'text': 'x'},),
                   ({'start_s': 0, 'end_s': 1, 'text': ' '},),
                   ({'start_s': False, 'end_s': 1, 'text': 'x'},),
                   ({'start_s': 0, 'end_s': float('nan'), 'text': 'x'},),
                   ({'start_s': 2, 'end_s': 1, 'text': 'x'},),
                   ({'start_s': None, 'end_s': 1, 'text': 'x'},), []]
        for cls in (QwenLocalAdapter, MossLocalAdapter, FireRedLocalAdapter):
            for segments in invalid:
                with self.subTest(cls=cls, segments=segments):
                    driver = Driver()
                    driver.result = lambda job: {'status': 'ok', 'provider_job_id': job, 'segments': segments}
                    adapter = cls(driver)
                    self.assertEqual(adapter.result('job-1')['status'], 'unknown')
                    self.assertEqual(adapter.transcribe(AudioSegment(0, 2)).status, 'unknown')
                    self.assertEqual([c[0] for c in driver.calls], ['submit', 'query'])

    def test_transcribe_checks_duration_and_preserves_terminal_states(self):
        for cls in (QwenLocalAdapter, MossLocalAdapter, FireRedLocalAdapter):
            with self.subTest(cls=cls):
                driver = Driver(); adapter = cls(driver)
                self.assertEqual(adapter.result('job-1')['status'], 'ok')
                self.assertEqual(adapter.transcribe(AudioSegment(0, .5)).status, 'unknown')
                self.assertEqual([c[0] for c in driver.calls], ['result', 'submit', 'query', 'result'])
                for status in ('failed', 'unknown'):
                    driver = Driver()
                    driver.result = lambda job: {'status': status, 'provider_job_id': job}
                    adapter = cls(driver)
                    self.assertEqual(adapter.result('job-1')['status'], status)
                    self.assertEqual(adapter.transcribe(AudioSegment(0, 2)).status, status)
                    self.assertEqual([c[0] for c in driver.calls], ['submit', 'query'])

    def test_valid_untimed_and_empty_results(self):
        for cls in (QwenLocalAdapter, MossLocalAdapter, FireRedLocalAdapter):
            for segments in ((), ({'start_s': None, 'end_s': None, 'text': 'speech'},)):
                with self.subTest(cls=cls, segments=segments):
                    driver = Driver()
                    driver.result = lambda job: {'status': 'ok', 'provider_job_id': job, 'segments': segments}
                    adapter = cls(driver)
                    self.assertEqual(adapter.result('job-1')['segments'], segments)
                    self.assertEqual(adapter.transcribe(AudioSegment(0, 2)).segments, segments)
                    self.assertEqual([c[0] for c in driver.calls], ['submit', 'query'])

    def test_local_drivers_and_contract(self):
        for cls in (QwenLocalAdapter, MossLocalAdapter, FireRedLocalAdapter):
            with self.subTest(cls=cls):
                driver = Driver(); adapter = cls(driver)
                self.assertTrue(adapter.capabilities()['available'])
                output = transcribe_segments(adapter, [AudioSegment(0, 2)], max_segments=1, max_segment_duration_s=2)
                self.assertEqual(output['outcomes'], ['ok'])
                self.assertEqual([x[0] for x in driver.calls], ['submit', 'query', 'result'])
                self.assertEqual(driver.calls[1:], [('query', 'job-1'), ('result', 'job-1')])

    def test_unconfigured_and_ambiguous_no_retry(self):
        for cls in (QwenLocalAdapter, MossLocalAdapter, FireRedLocalAdapter):
            self.assertFalse(cls().capabilities()['available'])
            self.assertEqual(cls().submit(AudioSegment(0, 1))['status'], 'unavailable')
            driver = Driver()
            def lost(segment):
                driver.calls.append(('submit', segment))
                raise TimeoutError()
            driver.submit = lost
            self.assertEqual(cls(driver).transcribe(AudioSegment(0, 1)).status, 'unknown')
            self.assertEqual(len(driver.calls), 1)

    def test_identity_mismatch_and_unknown_preserve_id(self):
        driver = Driver()
        driver.query = lambda job: {'status': 'ok', 'provider_job_id': 'other'}
        adapter = QwenLocalAdapter(driver)
        self.assertEqual(adapter.query('job-1'), {'status': 'unknown', 'provider_job_id': 'job-1'})
        driver.submit = lambda segment: {'status': 'unknown', 'provider_job_id': 'job-2'}
        self.assertEqual(adapter.submit(AudioSegment(0, 1)), {'status': 'unknown', 'provider_job_id': 'job-2'})

if __name__ == '__main__': unittest.main()
