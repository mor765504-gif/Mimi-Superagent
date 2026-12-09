"""Real local original parsing and current-authority boundary checks."""
from dataclasses import replace
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from adapters.capability_contracts import CapabilityResult
from adapters.capability_contracts import MaterialRef
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService
from adapters.multimodal import host


class NativeDocumentDeriverTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='native-document-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.binding = HostBinding('current-owner', 'current-task', 'current-selector')
        self.content = b'First paragraph.\n\nSecond paragraph.'
        digest = hashlib.sha256(self.content).hexdigest()
        self.material = MaterialRef({'access': 'public', 'platform': 'fixture'}, None,
            digest, 'text/plain', 'original.txt', digest, '2026-10-11T00:00:00+00:00', (), 'original')
        (self.root / digest).write_bytes(self.content)

    def deriver(self):
        name = 'adapters.share_intake.document_deriver'
        self.assertIsNotNone(importlib.util.find_spec(name), 'NativeDocumentDeriver implementation is missing')
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        return NativeDocumentDeriver(self.root, self.binding, 'current-chat')

    def derive(self, *, material=None, binding=None, authorize=lambda: True, outputs=('document',)):
        return self.deriver().derive(material or self.material, outputs,
            opaque_ref='share-original:test-snapshot', binding=binding or self.binding, authorize=authorize)

    def test_real_text_preserves_original_evidence(self):
        result = self.derive()
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['text'], self.content.decode())
        self.assertTrue(result.data['items'])
        item = result.to_dict()['data']['items'][0]
        self.assertEqual(item['material_ref'], self.material.to_dict())
        self.assertEqual(item['evidence_kind'], 'derived')
        self.assertIn(self.material.blob_ref, item['derivation_refs'])

    def test_exact_capability_result_is_returned_without_rewriting(self):
        result = CapabilityResult('partial', {'text': 'partial'}, (), ('observed_gap',), (), None)
        with patch.object(host, 'parse_document', return_value=result):
            self.assertIs(self.derive(), result)

    def test_current_context_has_no_provider_and_only_exact_blob(self):
        observed = {}
        original = host.parse_document
        def parse(material, options, *, host_ctx):
            observed.update(host_ctx)
            self.assertEqual(host_ctx['resolve_blob'](material), self.root / material.blob_ref)
            with self.assertRaises(PermissionError):
                host_ctx['resolve_blob'](replace(material, original_name='different.txt'))
            return original(material, options, host_ctx=host_ctx)
        with patch.object(host, 'parse_document', side_effect=parse):
            result = self.derive()
        self.assertEqual(result.status, 'ok')
        self.assertEqual((observed['owner_ref'], observed['task_ref'], observed['chat_id']),
                         ('current-owner', 'current-task', 'current-chat'))
        self.assertIsNone(observed['client'])
        self.assertIs(observed['pdf_ocr_enabled'], False)
        self.assertNotIn('secret_reader', observed)
        self.assertNotIn('bailian_binding', observed)

    def test_wrong_current_binding_cannot_read(self):
        result = self.derive(binding=replace(self.binding, owner='another-owner'))
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)

    def test_initial_authorization_refusal_cannot_release_text(self):
        result = self.derive(authorize=lambda: False)
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)
        self.assertEqual(result.evidence_refs, ())

    def test_revocation_at_controlled_read_refuses_text(self):
        decisions = iter((True, False, False))
        result = self.derive(authorize=lambda: next(decisions, False))
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)

    def test_revocation_at_release_discards_successful_parser_output(self):
        decisions = iter((True, True, False))
        result = self.derive(authorize=lambda: next(decisions, False))
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)
        self.assertEqual(result.evidence_refs, ())

    def test_nonliteral_or_exception_authority_fails_closed(self):
        def unavailable():
            raise TimeoutError('authority offline')
        for authorize in (lambda: 'yes', unavailable):
            with self.subTest(authorize=authorize):
                self.assertEqual(self.derive(authorize=authorize).status, 'needs_authorization')

    def test_path_or_unadopted_blob_identity_is_refused(self):
        for blob in ('../secret', 'blob:unadopted', 'a'*64):
            with self.subTest(blob=blob):
                result = self.derive(material=replace(self.material, blob_ref=blob))
                self.assertEqual(result.status, 'unavailable')
                self.assertIsNone(result.data)

    def test_original_hash_mismatch_remains_parser_failure(self):
        (self.root / self.material.blob_ref).write_bytes(b'different original')
        result = self.derive()
        self.assertEqual(result.status, 'failed')
        self.assertIn('sha256_mismatch', result.gaps)

    def test_other_outputs_never_parse_or_dispatch(self):
        for output in ('transcript', 'ocr', 'translation', 'summary', 'evidence', 'frames'):
            with self.subTest(output=output), patch.object(host, 'parse_document') as parse:
                result = self.derive(outputs=(output,))
                self.assertEqual(result.status, 'unavailable')
                self.assertEqual(result.data['requested_outputs'], (output,))
                self.assertEqual(result.data['operations_started'], ())
                self.assertEqual(result.data['blockers'][0]['output'], output)
                self.assertTrue(result.gaps)
                parse.assert_not_called()

    def test_mixed_document_request_is_not_silently_partially_executed(self):
        with patch.object(host, 'parse_document') as parse:
            result = self.derive(outputs=('document', 'translation'))
        self.assertEqual(result.status, 'unavailable')
        self.assertEqual(result.data['operations_started'], ())
        self.assertEqual(result.data['blockers'][0]['reason'], 'request_contains_unsupported_outputs')
        parse.assert_not_called()

    def test_blockers_distinguish_missing_integration_from_missing_translation(self):
        with patch.object(host, 'parse_document') as parse:
            result = self.derive(outputs=('transcript', 'ocr', 'translation'))
        blockers = result.data['blockers']
        self.assertEqual([item['reason'] for item in blockers],
                         ['share_multimodal_host_unwired', 'share_multimodal_host_unwired', 'not_implemented'])
        self.assertIn('bound_job_store_and_release', blockers[0]['requirements'])
        self.assertIn('target_language_input', blockers[2]['requirements'])
        self.assertEqual(result.data['operations_started'], ())
        parse.assert_not_called()

    def test_public_receipt_preserves_finite_blockers_without_releasing_content(self):
        from adapters.share_intake.link_host import derivation_receipt_data
        result = self.derive(outputs=('translation',))
        data = dict(result.to_dict()['data'], text='private parser content', credentials='must not release', items=['private'])
        public = derivation_receipt_data(data)
        self.assertEqual(public['blockers'], result.to_dict()['data']['blockers'])
        self.assertEqual(public['operations_started'], [])
        self.assertEqual(public['text_characters'], len(data['text']))
        self.assertTrue({'text', 'credentials', 'items'}.isdisjoint(public))
        data['blockers'] = [{'output':'translation', 'reason':'secret', 'requirements':['private path']}]
        self.assertNotIn('blockers', derivation_receipt_data(data))

    def test_blocker_projection_from_real_frozen_service_receipt(self):
        from adapters.share_intake.link_host import derivation_receipt_data
        class Authority:
            def authorize(self, *args, **kwargs):
                return True
        class ExistingRecords:
            def find(self, *args):
                return None
            def resolve(self, *args):
                return None
        retention = Retention(self.root / 'refused-retention', Authority(), existing_records=ExistingRecords())
        opaque = retention.retain(self.material, self.binding)
        service = LinkIntakeService(None, None, None, retention, self.binding, None, deriver=self.deriver())
        with patch.object(host, 'parse_document') as parse:
            receipt = service.derive(opaque, ['translation', 'ocr']).to_dict()
        data = derivation_receipt_data(receipt['result']['data'])
        self.assertEqual(receipt['status'], 'unavailable')
        self.assertEqual(receipt['original'], self.material.to_dict())
        self.assertEqual(data['requested_outputs'], ['ocr', 'translation'])
        self.assertEqual([item['reason'] for item in data['blockers']],
                         ['share_multimodal_host_unwired', 'not_implemented'])
        self.assertEqual(data['operations_started'], [])
        parse.assert_not_called()

    def test_existing_link_derive_contract_keeps_adopted_original_and_evidence(self):
        class Authority:
            def authorize(self, *args, **kwargs):
                return True
        class EmptyExistingRecords:
            def find(self, *args):
                return None
            def resolve(self, *args):
                return None
        retention = Retention(self.root / 'retention', Authority(), existing_records=EmptyExistingRecords())
        opaque = retention.retain(self.material, self.binding)
        service = LinkIntakeService(None, None, None, retention, self.binding, None,
                                   deriver=self.deriver())
        receipt = service.derive(opaque, ['document'])
        self.assertEqual(receipt.phase, 'derive')
        self.assertEqual(receipt.status, 'ok')
        self.assertEqual(receipt.original, self.material)
        self.assertEqual(receipt.result['data']['text'], self.content.decode())
        self.assertTrue(receipt.result['evidence_refs'])

    def test_host_stage_mapping_parses_without_reading_core_hash_path(self):
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        stage = self.root / 'worker-original-stage'
        stage.write_bytes(self.content)
        stage.chmod(0o600)
        # There is deliberately no readable Core hash file in this process root.
        (self.root / self.material.blob_ref).unlink()
        observed = []
        def lookup(exact):
            observed.append(exact)
            return stage
        deriver = NativeDocumentDeriver(self.root, self.binding, 'current-chat', resolve_original=lookup)
        result = deriver.derive(self.material, ('document',), opaque_ref='share-original:stage',
                                binding=self.binding, authorize=lambda: True)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['text'], self.content.decode())
        self.assertEqual(observed, [self.material])

    def test_host_callback_cannot_select_an_original_outside_root(self):
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        inside = self.root / 'bounded-stage-root'
        inside.mkdir(mode=0o700)
        deriver = NativeDocumentDeriver(inside, self.binding, 'current-chat',
                                       resolve_original=lambda exact: self.root / self.material.blob_ref)
        result = deriver.derive(self.material, ('document',), opaque_ref='share-original:stage',
                                binding=self.binding, authorize=lambda: True)
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)

    def test_host_callback_stage_hash_mismatch_is_not_a_document_success(self):
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        stage = self.root / 'worker-original-stage'
        stage.write_bytes(b'wrong stage content')
        deriver = NativeDocumentDeriver(self.root, self.binding, 'current-chat', resolve_original=lambda exact: stage)
        result = deriver.derive(self.material, ('document',), opaque_ref='share-original:stage',
                                binding=self.binding, authorize=lambda: True)
        self.assertEqual(result.status, 'failed')
        self.assertIn('sha256_mismatch', result.gaps)

    def test_host_callback_symlink_stage_is_refused_by_native_reader(self):
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        stage = self.root / 'symlink-stage'
        stage.symlink_to(self.root / self.material.blob_ref)
        deriver = NativeDocumentDeriver(self.root, self.binding, 'current-chat', resolve_original=lambda exact: stage)
        result = deriver.derive(self.material, ('document',), opaque_ref='share-original:stage',
                                binding=self.binding, authorize=lambda: True)
        self.assertEqual(result.status, 'failed')
        self.assertIn('unsafe_blob_path', result.gaps)
        self.assertIsNone(result.data)

    def test_host_callback_cannot_replace_the_bound_stage_root(self):
        from adapters.share_intake.document_deriver import NativeDocumentDeriver
        stage_root = self.root / 'stage-root'
        stage_root.mkdir(mode=0o700)
        def lookup(exact):
            stage_root.rename(self.root / 'old-stage-root')
            stage_root.mkdir(mode=0o700)
            stage = stage_root / 'replacement'
            stage.write_bytes(self.content)
            return stage
        deriver = NativeDocumentDeriver(stage_root, self.binding, 'current-chat', resolve_original=lookup)
        result = deriver.derive(self.material, ('document',), opaque_ref='share-original:stage',
                                binding=self.binding, authorize=lambda: True)
        self.assertEqual(result.status, 'needs_authorization')
        self.assertIsNone(result.data)


if __name__ == '__main__':
    unittest.main()
