import tempfile
import unittest
from pathlib import Path
from assisthub_core.store import _original_media_type, MaterialAdoptError


class OriginalWebMTests(unittest.TestCase):
    def test_audio_webm_detection_uses_doctype_stream_and_decode(self):
        try:
            import av
        except ImportError as exc:
            self.fail(f'Required WebM fixture needs PyAV (CI pins av==14.2.0): {exc}')
        with tempfile.TemporaryDirectory() as root:
            original = Path(root) / 'original.webm'
            # One fixed 20 ms silent frame, with muxer randomness disabled.
            with av.open(str(original), 'w', format='webm', options={'fflags': '+bitexact'}) as container:
                stream = container.add_stream('libopus', rate=48000)
                stream.layout = 'mono'
                frame = av.AudioFrame(format='s16', layout='mono', samples=960)
                frame.sample_rate = 48000
                frame.pts = 0
                for plane in frame.planes:
                    plane.update(bytes(plane.buffer_size))
                for packet in stream.encode(frame):
                    container.mux(packet)
                for packet in stream.encode(None):
                    container.mux(packet)
            data = original.read_bytes()
            path = Path(root)/'audio.webm'
            for raw, accepted in ((data, True), (b'\x1aE\xdf\xa3garbage', False),
                                  (data.replace(b'webm', b'fake', 1), False), (data[:32], False)):
                path.write_bytes(raw)
                if accepted: self.assertEqual(_original_media_type(path, raw[:512], 'audio/webm'), 'audio/webm')
                else:
                    with self.assertRaises(MaterialAdoptError): _original_media_type(path, raw[:512], 'audio/webm')
            video = Path(root)/'video.webm'
            with av.open(str(video), 'w', format='webm') as container:
                stream = container.add_stream('libvpx', rate=1)
                stream.width = stream.height = 16; stream.pix_fmt = 'yuv420p'
                frame = av.VideoFrame(16, 16, 'yuv420p')
                for plane in frame.planes: plane.update(bytes(plane.buffer_size))
                for packet in stream.encode(frame): container.mux(packet)
                for packet in stream.encode(None): container.mux(packet)
            with self.assertRaises(MaterialAdoptError):
                _original_media_type(video, video.read_bytes()[:512], 'audio/webm')
            self.assertEqual(_original_media_type(path, b'%PDF-1.7', 'application/pdf'), 'application/pdf')
            self.assertEqual(_original_media_type(path, b'RIFF\x00\x00\x00\x00WAVE', 'audio/wav'), 'audio/wav')

if __name__ == '__main__': unittest.main()
