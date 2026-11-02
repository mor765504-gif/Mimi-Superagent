"""Synthetic images/provider responses; no sockets or real credentials."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.providers.bailian import BailianBinding, BailianClient
from .bailian_fakes import FakeHTTP, FakeUsage, binding_values, reply, secret_reader


def png(width=8, height=6):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\0' + b'\0' * width * 3) * height)) + chunk(b'IEND', b''))


def jpeg(width=8, height=6):
    # Synthetic marker stream for SOF dimension parsing, not codec verification.
    sof = struct.pack('>BHHB', 8, height, width, 1) + b'\x01\x11\x00'
    return b'\xff\xd8\xff\xc0' + struct.pack('>H', len(sof) + 2) + sof + b'\xff\xd9'


def field(name='amount', kind='amount', text='USD 12.50', value='12.50', **overrides):
    return dict(name=name, type=kind, text=text, value=value, legible=True, confidence=0.99, **overrides)


def output():
    return {'text': 'USD 12.50', 'fields': [field()], 'tables': []}


def cell(row, column, text, row_span=1, col_span=1):
    return dict(row=row, column=column, text=text, row_span=row_span, col_span=col_span,
                legible=True, confidence=0.99)


def table_output():
    return {'text': 'Synthetic rubric', 'fields': [], 'tables': [
        {'table': 1, 'rows': 2, 'columns': 3, 'cells': [
            cell(1, 1, 'Criteria', row_span=2), cell(1, 2, 'Score', col_span=2),
            cell(2, 2, '40'), cell(2, 3, '60')]}]}


def response(body=None, *, model='visual-actual', finish='stop', usage=True):
    value = {'choices': [{'message': {'content': json.dumps(output() if body is None else body)},
                          'finish_reason': finish}]}
    if model is not None:
        value['model'] = model
    if usage:
        value['usage'] = {'input_tokens': 20, 'output_tokens': 30}
    return value


class FakeVisualClient:
    def __init__(self, result):
        self.result = result
        self.tasks = []
        self.usage_sink = FakeUsage()

    def request(self, task, binding):
        self.tasks.append(copy.deepcopy(task))
        return copy.deepcopy(self.result)


class VisualCase(unittest.TestCase):
    module = 'vision'
    function = 'inspect_visual'

    def setUp(self):
        self.api = importlib.import_module('adapters.multimodal.' + self.module)
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='visual-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.binding = BailianBinding(**binding_values(
            allowed_model_ids=('visual-selected', 'ocr-selected', 'omni-selected', 'other-image'),
            data_policy=('image',)))
        capability = dict(input_modalities=['image'], protocol='openai_chat',
                          max_image_bytes=100000, max_pixels=10000, max_output_tokens=1000)
        self.host = dict(blob_root=self.root, resolve_blob=lambda ref: self.root / 'image',
                         bailian_binding=self.binding, visual_model_id='visual-selected',
                         ocr_model_id='ocr-selected', omni_model_id='omni-selected',
                         provider_capabilities={model: dict(capability) for model in self.binding.allowed_model_ids},
                         task_ref='task:synthetic-visual', attempt_id='attempt:synthetic-visual',
                         owner='NEVER_OWNER', chat='NEVER_CHAT', persona='NEVER_PERSONA')
        self.ref = self.material(png())
        self.use_response(response())

    def material(self, data, name='image.png', mime='image/png'):
        (self.root / 'image').write_bytes(data)
        return MaterialRef({'source_id': 'synthetic-visual'}, 'v1', hashlib.sha256(data).hexdigest(),
                           mime, name, 'image', '2026-10-03T00:00:00Z', (), 'original')

    def use_response(self, value):
        self.http = FakeHTTP(reply(value))
        self.usage = FakeUsage()
        self.client = BailianClient(self.binding, self.http.transport, secret_reader, self.usage)
        self.addCleanup(self.client.close)

    def run_adapter(self, options=None, question='Explain the second row.', client=None):
        kwargs = dict(host_ctx=self.host, client=client or self.client)
        fn = getattr(self.api, self.function)
        if self.module == 'ocr':
            result = fn(self.ref, {} if options is None else options, **kwargs)
        else:
            result = fn(self.ref, question, {} if options is None else options, **kwargs)
        result.validate()
        return result
