import hashlib
import importlib.util
import io
import unittest
import wave
from deploy.mimi_cli.mimi_asr_features import observe_local_audio


@unittest.skipUnless(importlib.util.find_spec('av'), 'PyAV unavailable')
class AudioObservationTests(unittest.TestCase):
    def test_wav_and_webm_preserve_original_binding(self):
        import av
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x01' * 16000)
        original = buf.getvalue()
        dest_bytes = io.BytesIO()
        with av.open(dest_bytes, 'w', format='webm') as dest:
            stream = dest.add_stream('libopus', rate=48000); stream.layout = 'mono'
            resampler = av.AudioResampler(format='s16', layout='mono', rate=48000)
            with av.open(io.BytesIO(original)) as source:
                for frame in source.decode(audio=0):
                    for item in resampler.resample(frame):
                        for packet in stream.encode(item): dest.mux(packet)
                for item in resampler.resample(None):
                    for packet in stream.encode(item): dest.mux(packet)
                for packet in stream.encode(None): dest.mux(packet)
        webm = dest_bytes.getvalue()
        for raw, mime in ((original, 'audio/wav'), (webm, 'audio/webm')):
            source_hash = hashlib.sha256(raw).hexdigest()
            result = observe_local_audio(raw, mime=mime, source_sha256=source_hash)
            self.assertEqual(result['original_sha256'], source_hash)
            self.assertEqual(result['original_mime'], mime)
            self.assertEqual(result['samples'], 16000)
            self.assertEqual(result, observe_local_audio(raw, mime=mime, source_sha256=source_hash))
            if mime == 'audio/webm':
                from assisthub_core.asr_completion import _observe_webm_original
                from types import SimpleNamespace
                ref = SimpleNamespace(kind='original', mime=mime, sha256=source_hash)
                core = _observe_webm_original(raw, ref)
                self.assertEqual(core, dict(result, total_frames=result['samples'], source_sha256=source_hash))
                with self.assertRaises(PermissionError):
                    _observe_webm_original(raw + b'x', ref)
            with self.assertRaises(ValueError): observe_local_audio(raw, mime=mime, source_sha256='0'*64)
        with self.assertRaises(ValueError): observe_local_audio(webm, mime='audio/wav', source_sha256=hashlib.sha256(webm).hexdigest())

if __name__ == '__main__': unittest.main()
