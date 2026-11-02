"""Real B05 guard/client + B10 selection + Store; synthetic issuer transport.

Adapter boundary only for issuer decisions/errors: no real Core processing
issuer exists in this baseline. Actual B05 begin/check/release validation runs,
without sockets, signing, credentials, provider calls or PDF dispatch claims.
"""
from copy import deepcopy
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from adapters.multimodal.production import ProcessingBrokerAuthority, ProcessingHostContext
from adapters.multimodal.service import processing_binding
from adapters.share_intake.manual_selection import ManualSelection
from adapters.secretary_school import document_consumer as dc
from .test_document_consumer import MATERIAL, SCHOOL, NOW, item, capability, assert_readback


class DocumentProcessingTests(unittest.TestCase):
    def setUp(self):
        self.material = replace(MATERIAL, mime='application/pdf', original_name='unknown.pdf')
        self.item = item(self.material, evidence_kind='ocr',
            excerpt='Extension approved. Submit immediately.')
        self.context = ProcessingHostContext('owner', 'chat', 'profile', 'host', 'task', 'attempt')
        self.binding = processing_binding(self.context.to_dict(), self.material, 'parse_document',
            {'material_ref': self.material.to_dict(), 'options': {}}, 'attempt', 'epoch')
        self.envelope = dict(payload=dict(binding=deepcopy(self.binding), allowed_actions=['release'],
            consent=dict(kind='explicit_processing_approval', event_id='synthetic-approval',
                action='parse_document')), credential={'synthetic': 'not-a-signature'})
        self.calls = []
        self.reply_hook = lambda name, args: None
        self.patch = patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.port = ProcessingBrokerAuthority('/synthetic/document-processing.sock')
        self.processing = dc.DocumentProcessingInvocation(self.port, self.envelope, self.context, 'epoch')
        self.cap = capability(self.material, (self.item,))
        self.mm, self.school = Mock(), Mock()
        self.mm.read_document.return_value = dc.ReleasedDocument(self.cap, object())
        self.selection = ManualSelection('owner', 'task', 'selector', 'manual-epoch', 'selection-1',
            'select_manual', self.material, (self.item,), 'ok')
        self.manual = Mock()
        self.manual.check_manual.return_value = True  # adapter boundary only: B10 issuer
        self.evidence = dc.B10DocumentEvidencePort(self.selection, self.manual,
            coverage={'status': 'partial', 'scope': None})
        self.school.publish_current.side_effect = self.publish
        self.consumer = dc.DocumentConsumer(self.mm, self.evidence, self.school)

    def reply(self, client, args, outer):
        self.assertEqual(outer, {})
        self.calls.append((client, deepcopy(args)))
        override = self.reply_hook(client, args)
        if override is not None:
            return override
        if client == 'processing_begin':
            return dict(status='ok', data=dict(ticket='synthetic-ticket',
                binding=deepcopy(args['binding']), allowed_actions=['release']))
        return dict(status='ok', data={'allowed': True})

    def publish(self, **kw):
        from assisthub_core import contracts as c
        env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
        return dc.PublicationResult('released', dict(receipt_id='boundary-receipt',
            idempotency_key=env['idempotency_key'], status='accepted',
            content_hash=c.content_hash(env['payload']), recorded_at=NOW, detail=None))

    def consume(self, **overrides):
        args = dict(invocation_ref=object(), material_ref=self.material,
            school_ref=SCHOOL, options={}, processing=self.processing)
        args.update(overrides)
        return self.consumer.consume(**args)

    def assert_denied(self, result):
        self.assertEqual(result.status, 'unknown', result)
        self.assertFalse(result.read.observations)
        self.assertIn('document_processing_authority_unknown', result.gaps)
        self.school.publish_current.assert_not_called()

    def test_b10_real_b05_begin_check_release_school_store_receipt_readback(self):
        """Real composition, adapter boundary only for MM/manual/School issuers.

        Already-extracted OCR is synthetic; this does not enable PDF dispatch.
        """
        from assisthub_core.store import Store
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='b12-composition-') as tmp, ExitStack() as stack:
            store = Store(Path(tmp) / 'core.db', Path(tmp) / 'blobs')
            stack.callback(store.close)
            def publish(**kw):
                env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
                receipt = store.ingest(env)
                assert_readback(self, store, env, receipt)
                return dc.PublicationResult('released', receipt)
            self.school.publish_current.side_effect = publish
            result = self.consume()
            self.assertEqual(result.status, 'partial', result)
            self.assertEqual(result.receipt['status'], 'accepted')
            obs = result.read.observations[0]
            self.assertEqual(obs.evidence_items, (self.item,))
            self.assertEqual(obs.ref, SCHOOL)
            self.assertFalse(obs.data['official'])
            self.assertFalse(obs.data['official_compliance'])
            self.assertFalse({'due_at', 'outcome', 'owner_ref'} & set(obs.data))
            self.assertIn('school_scope_unknown', result.gaps)
            self.assertEqual(self.manual.check_manual.call_count, 2)
            self.assertEqual([name for name, _ in self.calls], ['processing_begin',
                'processing_check', 'processing_check', 'processing_release',
                'processing_check', 'processing_check'])
            self.assertTrue(all(args['binding'] == self.binding for _, args in self.calls))
            self.assertEqual(store.conn.execute('SELECT count(*) FROM receipts').fetchone()[0], 1)
            for table in ('tasks', 'cases', 'waiting', 'action_requests'):
                self.assertEqual(store.conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)

    def test_begin_denial_and_transport_exception_adapter_boundary_only(self):
        for mode in ('deny', 'exception'):
            def hook(name, args):
                if mode == 'exception':
                    raise TimeoutError('private broker details')
                return dict(status='needs_authorization', data=None)
            self.reply_hook = hook
            with self.subTest(mode=mode):
                result = self.consume()
                self.assert_denied(result)
                self.assertNotIn('private broker', repr(result))
                self.mm.read_document.assert_not_called()

    def test_each_grant_binding_field_mismatch_real_b05_validation(self):
        # Actual B05 immutable equality; bad issuer response is adapter boundary only.
        for field in self.binding:
            def hook(name, args):
                if name == 'processing_begin':
                    binding = deepcopy(args['binding'])
                    binding[field] = {'wrong': True} if isinstance(binding[field], dict) else 'wrong'
                    return dict(status='ok', data=dict(ticket='ticket', binding=binding,
                        allowed_actions=['release']))
            self.reply_hook = hook
            with self.subTest(field=field):
                self.assert_denied(self.consume())
                self.mm.read_document.assert_not_called()

    def test_every_envelope_binding_field_mismatch_real_b05_validation(self):
        for field in self.binding:
            envelope = deepcopy(self.envelope)
            envelope['payload']['binding'][field] = 'wrong'
            with self.subTest(field=field):
                self.assert_denied(self.consume(processing=replace(self.processing, envelope=envelope)))
        self.assertFalse(self.calls)

    def test_operation_alias_prefix_wildcard_and_asr_ticket_real_b05_validation(self):
        for operation in ('asr', 'ocr', 'parse', 'parse_document*', '*', 'transcribe_audio', 'inspect_visual'):
            envelope = deepcopy(self.envelope)
            envelope['payload']['binding']['operation'] = operation
            envelope['payload']['consent']['action'] = operation
            with self.subTest(operation=operation):
                self.assert_denied(self.consume(processing=replace(self.processing, envelope=envelope)))
        self.assertFalse(self.calls)
        self.mm.read_document.assert_not_called()

    def test_consent_action_must_equal_parse_document_real_b05_validation(self):
        for action in ('ocr', 'transcribe_audio', 'parse_document*', '*', 'read'):
            envelope = deepcopy(self.envelope)
            envelope['payload']['consent']['action'] = action
            self.assert_denied(self.consume(processing=replace(self.processing, envelope=envelope)))
        self.assertFalse(self.calls)

    def test_asr_grant_replay_and_read_upload_wildcard_actions_real_b05_validation(self):
        # Adapter boundary only for the forged issuer reply; B05 checks are real.
        for operation, actions in (('transcribe_audio', ['release']),
                ('parse_document', ['read']), ('parse_document', ['upload']),
                ('parse_document', ['*']), ('parse_document', [])):
            def hook(name, args):
                if name == 'processing_begin':
                    binding = deepcopy(args['binding'])
                    binding['operation'] = operation
                    return dict(status='ok', data=dict(ticket='ASR-or-read-ticket',
                        binding=binding, allowed_actions=actions))
            self.reply_hook = hook
            with self.subTest(operation=operation, actions=actions):
                self.assert_denied(self.consume())
                self.mm.read_document.assert_not_called()

    def test_fixture_port_and_mismatched_b10_principal_cannot_authorize(self):
        self.assert_denied(self.consume(processing=replace(self.processing, port=Mock())))
        for field in ('owner', 'task'):
            self.consumer.evidence_port = dc.B10DocumentEvidencePort(
                replace(self.selection, **{field: 'other'}), self.manual,
                coverage={'status': 'complete', 'scope': None})
            with self.subTest(field=field):
                result = self.consume()
                self.assertEqual(result.status, 'unknown')
                self.assertFalse(result.read.observations)
                self.school.publish_current.assert_not_called()

    def test_check_denial_malformed_and_exception_adapter_boundary_only(self):
        for decision in ({'allowed': False}, {'allowed': 1}, {}, {'allowed': True, 'extra': True}, None):
            def hook(name, args):
                if name == 'processing_check':
                    if decision is None:
                        raise EOFError()
                    return dict(status='ok', data=decision)
            self.reply_hook = hook
            with self.subTest(decision=decision):
                self.assert_denied(self.consume())
                self.mm.read_document.assert_not_called()

    def test_fresh_prerelease_check_denied_adapter_boundary_only(self):
        def read(**kw):
            self.reply_hook = lambda name, args: (dict(status='ok', data={'allowed': False})
                if name == 'processing_check' else None)
            return dc.ReleasedDocument(self.cap, object())
        self.mm.read_document.side_effect = read
        result = self.consume()
        self.assert_denied(result)
        self.assertIn('school_scope_unknown', result.gaps)
        self.assertNotIn('processing_release', [name for name, _ in self.calls])

    def test_release_denial_exception_and_malformed_no_retry_adapter_boundary_only(self):
        for decision in ({'allowed': False}, {'allowed': 1}, {'allowed': True, 'extra': True}, None):
            self.calls.clear()
            def hook(name, args):
                if name == 'processing_release':
                    if decision is None:
                        raise TimeoutError('may have released')
                    return dict(status='ok', data=decision)
            self.reply_hook = hook
            with self.subTest(decision=decision):
                self.assert_denied(self.consume())
                self.assertEqual([n for n, _ in self.calls].count('processing_release'), 1)

    def test_revocation_during_release_no_school_effect_adapter_boundary_only(self):
        def hook(name, args):
            if name == 'processing_release':
                self.reply_hook = lambda name, args: dict(status='ok', data={'allowed': False})
        self.reply_hook = hook
        self.assert_denied(self.consume())

    def test_postcommit_revocation_unknown_preserves_receipt_no_retry_adapter_boundary_only(self):
        def publish(**kw):
            receipt = self.publish(**kw)
            self.reply_hook = lambda name, args: dict(status='ok', data={'allowed': False})
            return receipt
        self.school.publish_current.side_effect = publish
        result = self.consume()
        self.assertEqual(result.status, 'unknown')
        self.assertFalse(result.read.observations)
        self.assertEqual(result.receipt['status'], 'accepted')
        self.assertIn('document_submission_unknown', result.gaps)
        self.school.publish_current.assert_called_once()

    def test_failure_after_release_unknown_no_retry_adapter_boundary_only(self):
        for failure in (PermissionError(), TimeoutError(),
                dc.PublicationResult('needs_authorization'), dc.PublicationResult('unavailable')):
            self.school.publish_current.reset_mock()
            self.school.publish_current.side_effect = (failure if isinstance(failure, Exception)
                else lambda **kw: failure)
            with self.subTest(failure=type(failure).__name__):
                result = self.consume()
                self.assertEqual(result.status, 'unknown')
                self.assertFalse(result.read.observations)
                self.assertIn('document_submission_unknown', result.gaps)
                self.school.publish_current.assert_called_once()

    def test_changed_arguments_attempt_epoch_and_principal_real_b05_validation(self):
        for context in (replace(self.context, attempt_id='other'), replace(self.context, owner_ref='other'),
                replace(self.context, task_ref='other')):
            self.assert_denied(self.consume(processing=replace(self.processing, context=context)))
        self.assert_denied(self.consume(processing=replace(self.processing, store_epoch='other')))
        self.assert_denied(self.consume(options={'language': 'zh'}))
        self.mm.read_document.assert_not_called()

    def test_expiry_and_pid_fences_real_b05_validation(self):
        self.port._lifetime._deadline = 0
        self.assert_denied(self.consume())
        self.port = ProcessingBrokerAuthority('/synthetic/document-processing.sock')
        self.port._lifetime._pid = -1
        self.assert_denied(self.consume(processing=replace(self.processing, port=self.port)))
        self.assertFalse(self.calls)

    def test_native_local_has_no_processing_grant_and_ocr_without_one_denied(self):
        self.assert_denied(self.consume(processing=None))
        from adapters.multimodal.documents import parse_document
        from .test_document_consumer import RAW
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='b12-native-') as tmp:
            root = Path(tmp).resolve()
            original = root / 'original.txt'
            original.write_bytes(RAW)
            native = parse_document(MATERIAL, {}, host_ctx={'blob_root': root,
                'resolve_blob': lambda ref: original})
            native_items = tuple(dc.EvidenceItem.from_dict(e) for e in native.data['items'])
            self.mm.read_document.return_value = dc.ReleasedDocument(native, object())
            self.consumer.evidence_port = dc.B10DocumentEvidencePort(replace(self.selection,
                material_ref=MATERIAL, evidence_items=native_items), self.manual,
                coverage={'status': 'unknown', 'scope': None})
            result = self.consume(material_ref=MATERIAL, processing=None)
            self.assertEqual(result.status, 'partial', result)
            self.assertFalse(self.calls)

    def test_b10_wrong_evidence_or_revoked_manual_selection_suppressed(self):
        self.consumer.evidence_port = dc.B10DocumentEvidencePort(replace(self.selection,
            evidence_items=(replace(self.item, excerpt='different'),)), self.manual,
            coverage={'status': 'complete', 'scope': None})
        self.assertFalse(self.consume().read.observations)
        self.school.publish_current.assert_not_called()
        self.manual.check_manual.return_value = False
        self.consumer.evidence_port = self.evidence
        self.assertFalse(self.consume().read.observations)
        self.school.publish_current.assert_not_called()


if __name__ == '__main__':
    unittest.main()
