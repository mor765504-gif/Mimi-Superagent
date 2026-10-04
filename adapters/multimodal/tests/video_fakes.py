"""Synthetic media and injected transports only; never decode or use sockets."""
import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import wave
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient
from .bailian_fakes import (FakeHTTP, FakeUsage, FakeStore, FakeArtifacts,
                           binding_values, secret_reader, reply, accepted, completed)
from .visual_fakes import png


def asr_response():
    return {'transcripts': [{'text': 'First. Second. Last.', 'sentences': [
        {'begin_time': 0, 'end_time': 10000, 'text': 'First.'},
        {'begin_time': 10000, 'end_time': 20000, 'text': 'Second.'},
        {'begin_time': 20000, 'end_time': 30000, 'text': 'Last.'}]}]}


def visual_response():
    return reply({'model': 'qwen3-vl-flash', 'usage': {'prompt_tokens': 5, 'completion_tokens': 3},
        'choices': [{'message': {'content': json.dumps({'fields': [
            {'name': 'label', 'type': 'text', 'text': 'synthetic frame',
             'value': 'synthetic frame', 'legible': True, 'confidence': 1}], 'tables': []})},
            'finish_reason': 'stop'}]})


class FakeMediaTools:
    def __init__(self, fixture):
        self.fixture = fixture
        self.duration = 60
        self.audio_tracks = [{'track_id': 'main', 'language': 'en'}]
        self.subtitle_tracks = [{'track_id': 'captions', 'language': 'en', 'origin': 'embedded'}]
        self.subtitles = [{'start_s': 0, 'end_s': 10, 'text': 'Different caption.'}]
        self.calls = []
        self.returned_times = None

    def probe(self, material_ref):
        self.calls.append(('probe',))
        return dict(duration_s=self.duration, audio_tracks=copy.deepcopy(self.audio_tracks),
                    subtitle_tracks=copy.deepcopy(self.subtitle_tracks))

    def extract_audio(self, material_ref, track_id):
        self.calls.append(('audio', track_id))
        return self.fixture.audio

    def extract_frames(self, material_ref, timestamps_s):
        self.calls.append(('frames', list(timestamps_s)))
        times = timestamps_s if self.returned_times is None else self.returned_times
        return [{'t_s': t, 'material_ref': self.fixture.frame} for t in times]

    def read_subtitles(self, material_ref, track_id):
        self.calls.append(('subtitles', track_id))
        return copy.deepcopy(self.subtitles)


class VideoFixture:
    def __init__(self, *, asynchronous=False, policy=('video', 'audio'), frame_budget=1,
                 missing_usage=False):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='video-fixture-')
        self.root = Path(self.temp.name).resolve()
        self.video = self.material('video', b'\x00\x00\x00\x18ftypisom' + b'\0' * 20, 'video/mp4', 'synthetic.mp4')
        stream = io.BytesIO()
        with wave.open(stream, 'wb') as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(8000)
            out.writeframes(b'\0\0' * 80)
        self.audio_bytes = stream.getvalue()
        self.audio = self.material('audio', self.audio_bytes, 'audio/wav', 'synthetic.wav')
        self.frame = self.material('frame', png(), 'image/png', 'synthetic.png')
        self.media = FakeMediaTools(self)
        self.usage, self.store, self.artifacts = FakeUsage(), FakeStore(), FakeArtifacts()
        self.binding = BailianBinding(**binding_values(data_policy=policy))
        # M2 accepts sentence timing on the archived filetrans-shaped response, also for sync fixtures.
        sync = asr_response()
        if not missing_usage:
            sync['usage'] = {'input_tokens': 7}
        steps = ([accepted(), completed({'audio_seconds': 60}), reply(asr_response())]
                 if asynchronous else [reply(sync)])
        steps.extend(visual_response() for _ in range(frame_budget))
        self.http = FakeHTTP(*steps)
        self.client = BailianClient(self.binding, self.http.transport, secret_reader, self.usage)
        self.host = dict(blob_root=self.root, resolve_blob=lambda ref: self.root / ref.blob_ref,
            binding=self.binding, bailian_binding=self.binding, job_store=self.store,
            artifact_sink=self.artifacts, task_ref='task:video', attempt_id='attempt:video',
            media_tools=self.media, frame_budget=frame_budget, max_coverage_gap_s=10,
            audio_profile=lambda ref: {'duration_s': 120 if asynchronous else 30, 'track_ids': [0]},
            audio_source=lambda ref, track_id, asynchronous: ('https://audio.example.org/synthetic.wav'
                if asynchronous else 'data:audio/wav;base64,' + base64.b64encode(self.audio_bytes).decode()),
            asr_sync_max_duration_s=60, asr_sync_max_bytes=100000, asr_wait_seconds=0,
            visual_model_id='qwen3-vl-flash', provider_capabilities={'qwen3-vl-flash': {
                'input_modalities': ['image'], 'protocol': 'openai_chat', 'max_image_bytes': 100000,
                'max_pixels': 100000, 'max_output_tokens': 1024}})

    def material(self, name, content, mime, original_name):
        (self.root / name).write_bytes(content)
        return MaterialRef({'source_id': 'synthetic-' + name}, 'v1', hashlib.sha256(content).hexdigest(),
                           mime, original_name, name, '2026-10-03T00:00:00Z', (), 'original')

    def close(self):
        self.client.close()
        self.temp.cleanup()
