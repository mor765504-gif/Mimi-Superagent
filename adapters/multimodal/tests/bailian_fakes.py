"""Synthetic, in-checkout fixtures. No sockets, keys or external files."""
import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import wave
import httpx
from adapters.capability_contracts import MaterialRef, ProviderJob

SYNTHETIC_KEY = 'synthetic-key-not-a-credential'


def binding_values(**overrides):
    values = dict(provider='bailian', region='ap-southeast-1', workspace_id='synthetic-workspace',
                  openai_base_url='https://dashscope-intl.aliyuncs.com/compatible-mode/v1',
                  dashscope_base_url='https://dashscope-intl.aliyuncs.com',
                  allowed_model_ids=('qwen3-asr-flash', 'qwen3-asr-flash-filetrans',
                                     'qwen3-vl-flash', 'qwen3-vl-plus'),
                  credential_ref='synthetic-credential', data_policy=('synthetic_audio',),
                  budget_ref='synthetic-budget')
    values.update(overrides)
    return values


def secret_reader(ref):
    assert ref == 'synthetic-credential'
    return dict(key=SYNTHETIC_KEY, provider='bailian', region='ap-southeast-1',
                workspace_id='synthetic-workspace')


class FakeUsage:
    def __init__(self):
        self.reservations, self.records = {}, {}
        self.allowed = True
        self.calls = 0

    def reserve(self, *, task_ref, attempt_id, budget_ref, model_id):
        if not self.allowed:
            return None
        self.reservations.setdefault(attempt_id, budget_ref)
        return 'reservation:' + attempt_id

    def record_once(self, attempt_id, record):
        self.calls += 1
        self.records.setdefault(attempt_id, copy.deepcopy(record))
        return 'usage:' + attempt_id


class FakeStore:
    def __init__(self):
        self.rows, self.events = {}, []
        self.fail_save = False

    def create(self, job, metadata):
        if job.attempt_id in self.rows:
            return False
        self.save(job, metadata)
        return True

    def load(self, attempt_id):
        row = self.rows.get(attempt_id)
        if row is None:
            return None
        return ProviderJob.from_dict(copy.deepcopy(row[0])), copy.deepcopy(row[1])

    def save(self, job, metadata):
        if self.fail_save:
            raise OSError('synthetic store outage')
        self.rows[job.attempt_id] = (job.to_dict(), copy.deepcopy(metadata))
        self.events.append(job.state)


class FakeArtifacts:
    def __init__(self):
        self.rows = {}
        self.fail = False

    def __call__(self, *, attempt_id, material_ref, content, mime):
        if self.fail:
            raise OSError('synthetic blob outage')
        self.rows.setdefault(attempt_id, (bytes(content), mime, material_ref))
        return 'blob:result-' + attempt_id


class FakeHTTP:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []
        self.before_send = None
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request):
        if self.before_send:
            self.before_send(request)
        self.requests.append(request)
        if not self.steps:
            raise AssertionError('unexpected provider request')
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(request)
        status, body, headers = step
        if isinstance(body, bytes):
            return httpx.Response(status, content=body, headers=headers)
        return httpx.Response(status, json=body, headers=headers)


def reply(body, status=200):
    return status, body, {'content-type': 'application/json'}


def accepted():
    return reply({'output': {'task_id': 'synthetic-job', 'task_status': 'PENDING'}})


def completed(usage=None):
    value = {'output': {'task_id': 'synthetic-job', 'task_status': 'SUCCEEDED',
                       'results': [{'transcription_url': 'https://results.example.org/result.json',
                                    'subtask_status': 'SUCCEEDED'}]}}
    if usage is not None:
        value['usage'] = usage
    return reply(value)


def transcript(text='  Do not pay 42.\n', sentences=None):
    item = {'text': text}
    if sentences is not None:
        item['sentences'] = sentences
    return {'transcripts': [item]}


def task(model_id='qwen3-asr-flash', **overrides):
    value = dict(task_ref='task:synthetic', attempt_id='attempt:synthetic',
                 model_id=model_id, data_category='synthetic_audio',
                 payload={'messages': [{'role': 'user', 'content': 'synthetic'}]})
    value.update(overrides)
    return value


class AudioFixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='audio-fixture-')
        self.root = Path(self.temp.name).resolve()
        stream = io.BytesIO()
        with wave.open(stream, 'wb') as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            output.writeframes(b'\0\0' * 80)
        self.content = stream.getvalue()
        (self.root / 'audio').write_bytes(self.content)
        self.material = MaterialRef({'source_id': 'synthetic-audio'}, 'v1',
                                    hashlib.sha256(self.content).hexdigest(), 'audio/wav',
                                    'synthetic.wav', 'audio', '2026-10-03T00:00:00Z', (), 'original')
        self.duration = 1
        self.tracks = [0]
        self.source_calls = []

    def source(self, material_ref, track_id, *, asynchronous):
        self.source_calls.append((track_id, asynchronous))
        if asynchronous:
            return 'https://audio.example.org/single-authorized-object.wav'
        return 'data:audio/wav;base64,' + base64.b64encode(self.content).decode('ascii')

    def host(self, binding, store, artifacts):
        return dict(blob_root=self.root, resolve_blob=lambda ref: self.root / ref.blob_ref,
                    audio_profile=lambda ref: {'duration_s': self.duration, 'track_ids': self.tracks},
                    audio_source=self.source, asr_sync_max_duration_s=60, asr_sync_max_bytes=100000, asr_wait_seconds=0,
                    binding=binding, job_store=store, artifact_sink=artifacts,
                    task_ref='task:synthetic', attempt_id='attempt:synthetic', data_category='synthetic_audio')
