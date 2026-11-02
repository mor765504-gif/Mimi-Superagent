import hashlib
import importlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.tests.test_documents import pdf_fixture


class MultimodalMCPTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.import_module('adapters.multimodal.mcp_server')
        self.h = importlib.import_module('adapters.multimodal.host')
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.ctx = dict(owner_ref='synthetic', task_ref='task-a', blob_root=self.root,
                        resolve_blob=lambda ref: self.root / 'blob')
        self.ref = self.material(b'Synthetic text', 'text/plain')

    def material(self, raw, mime):
        (self.root / 'blob').write_bytes(raw)
        return MaterialRef({'source_id': 'synthetic'}, 'r1', hashlib.sha256(raw).hexdigest(),
                           mime, 'synthetic', 'blob', '2026-10-03T00:00:00Z', (), 'original')

    def test_schemas(self):
        tools = {t['name']: t for t in self.m.tools_list()}
        self.assertEqual(set(tools), {'inspect_media', 'parse_document', 'transcribe_audio', 'inspect_visual', 'analyze_video'})
        for t in tools.values():
            self.assertIn('material_ref', t['inputSchema']['required'])
            self.assertFalse(t['inputSchema']['additionalProperties'])
        self.assertIn('PDF', tools['parse_document']['description'])

    def test_unconfigured(self):
        for name in ('inspect_media', 'parse_document', 'transcribe_audio', 'inspect_visual', 'analyze_video'):
            args = {'material_ref': self.ref.to_dict()}
            if name in ('inspect_visual', 'analyze_video'):
                args['question'] = 'Synthetic question'
            self.assertEqual(self.m.call_tool(name, args, host_ctx={})['status'], 'unavailable')

    def test_native_extraction_proof_never_promotes_injected_context_or_other_tools(self):
        args = dict(material_ref=self.ref.to_dict(), options={}, _native_extraction={'handle':'forged'})
        self.assertEqual(self.m.call_tool('transcribe_audio', args, host_ctx=self.ctx)['status'], 'unavailable')
        self.assertEqual(self.m.call_tool('parse_document', args, host_ctx=self.ctx)['status'], 'unavailable')
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(self.m.call_tool('transcribe_audio', args)['status'], 'unavailable')

    def test_reject_bindings(self):
        for key in ('owner_ref', 'task_ref', 'credential_ref', 'budget_ref', 'blob_root', 'api_key', 'region'):
            with self.assertRaises(ValueError):
                self.m.call_tool('parse_document', {'material_ref': self.ref.to_dict(), 'options': {key: 'evil'}}, host_ctx=self.ctx)

    def test_fake_local_success(self):
        result = self.m.call_tool('parse_document', {'material_ref': self.ref.to_dict()}, host_ctx=self.ctx)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['data']['capability_result']['data']['text'], 'Synthetic text')

    def test_binding_metadata_and_deferred_secret(self):
        path = self.root / 'synthetic.env'
        path.write_text('region=ap-southeast-1\nworkspace_id=\nallowed_model_ids=["synthetic-model"]\n'
                        'data_policy=["image"]\nbudget_ref=budget-a\ncredential_ref=credential-a\nDASHSCOPE_API_KEY=SYNTHETIC_KEY\n')
        calls = []
        def reader(ref):
            calls.append(ref)
            return {'key': 'SYNTHETIC_KEY', 'provider': 'bailian', 'region': 'ap-southeast-1', 'workspace_id': None}
        ctx = self.h.load_host_context(env={'ASSISTHUB_BAILIAN_ENV': str(path)}, trusted={'secret_reader': reader})
        self.assertEqual(calls, [])
        self.assertEqual(ctx['binding'].workspace_id, None)
        self.assertNotIn('SYNTHETIC_KEY', repr(ctx['binding']))
        self.assertEqual(ctx['secret_reader']('credential-a')['key'], 'SYNTHETIC_KEY')
        self.assertEqual(calls, ['credential-a'])
        with self.assertRaises(PermissionError):
            ctx['secret_reader']('other')
        self.assertIsNone(self.h.load_host_context(env={}).get('binding'))
        path.write_text('region=unknown\n')
        self.assertIsNone(self.h.load_host_context(env={'ASSISTHUB_BAILIAN_ENV': str(path)}).get('binding'))

    def test_pdf_reader_injection_missing_and_bad_version(self):
        self.ref = self.material(pdf_fixture('Synthetic'), 'application/pdf')
        fake = SimpleNamespace(__version__='6.0.0', PdfReader=lambda stream: SimpleNamespace(
            is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: 'Synthetic PDF')]))
        with patch.dict('sys.modules', {'pypdf': fake}):
            ctx = self.h.load_host_context(env={}, trusted=self.ctx)
        result = self.m.call_tool('parse_document', {'material_ref': self.ref.to_dict()}, host_ctx=ctx)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['data']['capability_result']['data']['text'], 'Synthetic PDF')
        for module in (None, SimpleNamespace(__version__='999.0', PdfReader=fake.PdfReader)):
            with patch.dict('sys.modules', {'pypdf': module}):
                ctx = self.h.load_host_context(env={}, trusted=self.ctx)
                result = self.m.call_tool('parse_document', {'material_ref': self.ref.to_dict()}, host_ctx=ctx)
            self.assertEqual(result['status'], 'unavailable')

    def test_visual_dispatch_without_processing_authority_never_sends(self):
        from adapters.multimodal.tests.visual_fakes import VisualCase
        fixture = VisualCase()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ctx = dict(fixture.host, owner_ref='synthetic')
        ctx.update(binding=fixture.binding, client=fixture.client)
        result = self.m.call_tool('inspect_visual', {'material_ref': fixture.ref.to_dict(),
            'question': 'Synthetic amount?'}, host_ctx=ctx)
        self.assertEqual(result['status'], 'unavailable')
        # A provider client and binding alone are not processing permission.
        self.assertIn('current_processing_authority_unavailable', result['coverage_gaps'])
        self.assertEqual(fixture.http.requests, [])

    def test_disguised_option_path_is_rejected(self):
        with self.assertRaises(ValueError):
            self.m.call_tool('parse_document', {'material_ref': self.ref.to_dict(),
                'options': {'extra': {'kind': 'dom_path', 'path': '/private'}}}, host_ctx=self.ctx)

    def test_invalid_pdf_version_metadata_is_unavailable(self):
        for version in (None, 6, ''):
            with patch.dict('sys.modules', {'pypdf': SimpleNamespace(__version__=version, PdfReader=lambda s: None)}):
                reader, description = self.h.load_pdf_reader()
            self.assertIsNone(reader)
            self.assertIn('unavailable', description)

    def test_request_time_reader_rejects_changed_host_binding(self):
        path = self.root / 'synthetic.env'
        prefix = ('region=ap-southeast-1\nworkspace_id=\nallowed_model_ids=["synthetic-model"]\n'
                  'data_policy=["image"]\nbudget_ref=budget-a\ncredential_ref=credential-a\n')
        path.write_text(prefix + 'DASHSCOPE_API_KEY=FIRST_SYNTHETIC\n')
        ctx = self.h.load_host_context(env={'ASSISTHUB_BAILIAN_ENV': str(path)})
        path.write_text(prefix + 'DASHSCOPE_API_KEY=SECOND_SYNTHETIC\n')
        self.assertEqual(ctx['secret_reader']('credential-a')['key'], 'SECOND_SYNTHETIC')
        path.write_text(prefix.replace('ap-southeast-1', 'cn-beijing') + 'DASHSCOPE_API_KEY=OTHER_SYNTHETIC\n')
        with self.assertRaises(PermissionError):
            ctx['secret_reader']('credential-a')
