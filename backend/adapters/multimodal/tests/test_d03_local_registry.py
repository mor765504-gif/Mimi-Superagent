import unittest

from adapters.multimodal.providers.d03_asr_contract import AudioSegment
from adapters.multimodal.providers.d03_local_registry import (
    bind_local_asr_driver, get_local_asr, register_local_asr,
)


class RegistryTests(unittest.TestCase):
    def test_explicit_binding_for_each_adapter_and_unknown_query(self):
        for name, keyword in [('qwen_local', 'qwen_driver'), ('moss_local', 'moss_driver'),
                              ('firered_local', 'firered_driver')]:
            with self.subTest(name=name):
                calls = []
                def submit(segment):
                    calls.append(segment)
                    return {'status': 'accepted', 'provider_job_id': 'j1'}
                def query(job):
                    raise TimeoutError()
                driver = bind_local_asr_driver(submit=submit, query=query,
                    result=lambda job: {'status': 'unknown', 'provider_job_id': job},
                    capabilities=lambda: {'available': True})
                registry = register_local_asr({}, **{keyword: driver})
                adapter = get_local_asr(registry, name)
                self.assertTrue(adapter.capabilities()['available'])
                self.assertEqual(adapter.submit(AudioSegment(0, 1))['provider_job_id'], 'j1')
                self.assertEqual(adapter.query('j1'), {'status': 'unknown', 'provider_job_id': 'j1'})
                self.assertEqual(len(calls), 1)
                for other in registry.keys() - {name}:
                    self.assertFalse(registry[other].capabilities()['available'])
                    self.assertEqual(registry[other].submit(AudioSegment(0, 1))['status'], 'unavailable')

    def test_rejection_is_atomic_and_no_fallback(self):
        registry = {'qwen_local': object()}
        before = registry.copy()
        with self.assertRaises(ValueError): register_local_asr(registry)
        self.assertEqual(registry, before)
        registry = {}
        with self.assertRaises(TypeError): register_local_asr(registry, moss_driver=object())
        self.assertEqual(registry, {})
        with self.assertRaises(TypeError):
            bind_local_asr_driver(submit=None, query=lambda _: None,
                                  result=lambda _: None, capabilities=lambda: None)
        register_local_asr(registry)
        with self.assertRaises(KeyError): get_local_asr(registry, 'missing')
        with self.assertRaises(KeyError): get_local_asr({}, 'qwen_local')


if __name__ == '__main__': unittest.main()
