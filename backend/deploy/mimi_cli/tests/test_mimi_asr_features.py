import io
import tempfile
import unittest
import wave
from types import SimpleNamespace
from pathlib import Path
from deploy.mimi_cli.mimi_asr_features import LocalWhisperJobs


def wav():
    out = io.BytesIO()
    with wave.open(out, 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000); f.writeframes(b'\0\0' * 1600)
    return out.getvalue()


class LocalWhisperJobsTest(unittest.TestCase):
    def test_failure_is_unknown_and_not_retried(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []
            def broken():
                calls.append(1)
                raise RuntimeError('private detail')
            jobs = LocalWhisperJobs(root, cache_dir=str(Path(root) / 'cache'), engine_factory=broken)
            result = jobs.execute('a', wav())
            self.assertEqual(result['state'], 'unknown')
            self.assertEqual(result['result'], {'error_type': 'RuntimeError'})
            self.assertEqual(jobs.execute('a', wav())['state'], 'unknown')
            self.assertEqual(len(calls), 1)
            jobs.close()

    def test_persistence_and_no_repeat(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []
            class Engine:
                def transcribe(self, source, **kwargs):
                    calls.append(source.read())
                    return iter([SimpleNamespace(start=0, end=.1, text=' hello ')]), SimpleNamespace(language='en')
            def factory(): return Engine()
            jobs = LocalWhisperJobs(root, cache_dir=str(Path(root) / 'cache'), engine_factory=factory)
            self.assertEqual(jobs.prepare('a', wav(), 'en')['state'], 'prepared')
            self.assertEqual(jobs.execute('a', wav(), 'en')['result']['text'], 'hello')
            jobs.close()
            jobs = LocalWhisperJobs(root, cache_dir=str(Path(root) / 'cache'), engine_factory=factory)
            self.assertEqual(jobs.execute('a', wav(), 'en')['state'], 'completed')
            self.assertEqual(len(calls), 1)
            with self.assertRaises(ValueError): jobs.prepare('a', wav(), 'zh')
            jobs.prepare('b', wav())
            with jobs.db: jobs.db.execute("UPDATE jobs SET state='running' WHERE attempt='b'")
            self.assertEqual(jobs.execute('b', wav())['state'], 'running')
            self.assertEqual(len(calls), 1)
            self.assertEqual(jobs.read('missing')['state'], 'unknown')
            jobs.close()

if __name__ == '__main__': unittest.main()
