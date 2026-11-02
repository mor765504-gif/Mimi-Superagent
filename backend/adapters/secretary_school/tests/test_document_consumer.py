"""B12 local behavior; host-only AF_UNIX tests are a separate explicit class.

Fixture ports prove consumer behavior, never real B05/B10 release or B07 native
registration. Host tests use real existing MM/School/Core code with fixture
NEW evidence/publication gates; they do not contact a provider.
"""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from adapters.secretary_school import document_consumer as dc
from adapters.secretary_school.identity import SchoolObjectRef
from assisthub_core import contracts as c


NOW = '2026-10-18T00:00:00Z'
RAW = b'Keep this document as material, not an official decision.'
MATERIAL = MaterialRef({'surface': 'school-lark', 'event_id': 'document-1'},
    'document-1', hashlib.sha256(RAW).hexdigest(), 'text/plain', 'note.txt',
    'blob:school-media/' + 'a' * 64, NOW, (), 'original')
SCHOOL = SchoolObjectRef('site', 'account', 'term', 1, 'document', 2, 'B')


def item(material=MATERIAL, **changes):
    base = EvidenceItem('e:1', material, {'kind': 'paragraph', 'paragraph': 1},
        RAW.decode(), 'derived', 'en', 'course:1', None, None, NOW,
        (material.blob_ref,))
    return replace(base, **changes)


def capability(material=MATERIAL, items=None, *, status='ok', gaps=(), **data):
    items = (item(material),) if items is None else items
    payload = dict(sha256_before=material.sha256, sha256_after=material.sha256,
        parser='fixture_native', items=[e.to_dict() for e in items])
    payload.update(data)
    return CapabilityResult(status, payload, tuple(e.evidence_id for e in items),
        gaps, ('usage:1',), None)


class FixturePorts:
    """Inert DTO producers and an explicit simulated publication boundary."""
    def __init__(self, cap=None, bound=None):
        self.invocation, self.release, self.evidence = object(), object(), object()
        self.cap = cap or capability()
        self.bound = bound or dc.BoundDocumentEvidence((item(),),
            {'status': 'complete', 'scope': 'course:1'}, (), self.evidence)
        self.mm, self.ev, self.school = Mock(), Mock(), Mock()
        self.mm.read_document.side_effect = lambda **kw: dc.ReleasedDocument(self.cap, self.release)
        self.ev.bind_document.side_effect = lambda **kw: self.bound
        self.school.publish_current.side_effect = self.publish
        self.consumer = dc.DocumentConsumer(self.mm, self.ev, self.school)

    def publish(self, **kw):
        env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
        return dc.PublicationResult('released', dict(receipt_id='fixture-receipt',
            idempotency_key=env['idempotency_key'], status='accepted',
            content_hash=env['content_hash'], recorded_at=NOW, detail=None))

    def consume(self, **kw):
        args = dict(invocation_ref=self.invocation, school_ref=SCHOOL,
            material_ref=MATERIAL, options={})
        args.update(kw)
        return self.consumer.consume(**args)


class DocumentConsumerTests(unittest.TestCase):
    def test_exact_material_evidence_and_no_official_projection(self):
        f = FixturePorts()
        result = f.consume()
        self.assertEqual(result.status, 'ok', result)
        obs = result.read.observations[0]
        self.assertEqual(obs.material_refs, (MATERIAL,))
        self.assertEqual(obs.evidence_items, f.bound.items)
        self.assertEqual(obs.source_ref, MATERIAL.to_dict()['source_ref'])
        self.assertEqual(obs.revision, MATERIAL.revision)
        self.assertFalse(obs.data['official'])
        self.assertFalse(obs.data['official_compliance'])
        self.assertNotIn('due_at', obs.data)
        self.assertEqual(result.usage_refs, ('usage:1',))
        f.mm.read_document.assert_called_once_with(invocation_ref=f.invocation,
            material_ref=MATERIAL, options={})
        self.assertIs(f.school.publish_current.call_args.kwargs['release_ref'], f.release)
        self.assertIs(f.school.publish_current.call_args.kwargs['evidence_ref'], f.evidence)

    def test_model_auth_dicts_and_missing_inputs_never_dispatch(self):
        for change in ({'invocation_ref': {'allowed': True}}, {'material_ref': None},
                {'school_ref': SCHOOL.to_dict()}, {'options': {'provider': 'other'}},
                {'options': {'language': ''}}, {'options': None},
                {'material_ref': replace(MATERIAL, kind='web_snapshot')}):
            f = FixturePorts()
            with self.subTest(change=change):
                result = f.consume(**change)
                self.assertEqual(result.status, 'unknown')
                self.assertFalse(result.read.observations)
                f.mm.read_document.assert_not_called()
        f = FixturePorts()
        with self.assertRaises(TypeError):
            f.consumer.consume(invocation_ref=f.invocation, school_ref=SCHOOL, material_ref=MATERIAL)
        f.mm.read_document.assert_not_called()

    def test_pdf_docx_and_image_keep_the_single_mm_port_without_fallback(self):
        for mime, kind in (('application/pdf', 'derived'), ('image/png', 'ocr'),
                ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'derived')):
            mat = replace(MATERIAL, mime=mime)
            ev = item(mat, evidence_kind=kind)
            f = FixturePorts(capability(mat, (ev,)), dc.BoundDocumentEvidence((ev,),
                {'status': 'complete', 'scope': 'course:1'}, (), object()))
            with self.subTest(mime=mime):
                result = f.consume(material_ref=mat)
                if kind == 'ocr':
                    self.assertEqual(result.status, 'unknown', result)
                    self.assertIn('document_processing_authority_unknown', result.gaps)
                    f.school.publish_current.assert_not_called()
                    continue
                self.assertEqual(result.status, 'ok', result)
                self.assertEqual(result.read.observations[0].material_refs, (mat,))
                self.assertEqual(result.read.observations[0].evidence_items, (ev,))
                f.mm.read_document.assert_called_once()

    def test_untyped_or_dict_release_and_evidence_are_not_authority(self):
        for stage, value in [('mm', {'allowed': True}),
                ('mm', dc.ReleasedDocument(capability(), {'allowed': True})),
                ('ev', {'allowed': True}),
                ('ev', dc.BoundDocumentEvidence((item(),),
                    {'status': 'complete', 'scope': 'course:1'}, (), {'allowed': True}))]:
            f = FixturePorts()
            getattr(f, stage).reset_mock(side_effect=True)
            method = f.mm.read_document if stage == 'mm' else f.ev.bind_document
            method.side_effect = None
            method.return_value = value
            with self.subTest(stage=stage, value=type(value)):
                self.assertEqual(f.consume().status, 'unknown')
                f.school.publish_current.assert_not_called()

    def test_full_original_and_typed_evidence_binding_fail_closed(self):
        variants = [replace(MATERIAL, revision='other'),
            replace(MATERIAL, source_ref={'surface': 'other', 'event_id': 'document-1'}),
            replace(MATERIAL, sha256='b' * 64), replace(MATERIAL, original_name='other.txt')]
        bad = [capability(items=(item(m),)) for m in variants]
        bad += [capability(items=(item(derivation_refs=()),)),
            capability(items=(item(evidence_kind='original', derivation_refs=()),)),
            capability(items=(item(), item())),
            capability(sha256_after='c' * 64),
            replace(capability(), evidence_refs=('missing',))]
        for cap in bad:
            f = FixturePorts(cap)
            with self.subTest(cap=cap):
                self.assertEqual(f.consume().status, 'unknown')
                f.school.publish_current.assert_not_called()
        for bound in (dc.BoundDocumentEvidence((item(excerpt='fabricated'),),
                {'status': 'complete', 'scope': 'course:1'}, (), object()),
                dc.BoundDocumentEvidence((item().to_dict(),),
                    {'status': 'complete', 'scope': 'course:1'}, (), object())):
            f = FixturePorts(bound=bound)
            self.assertEqual(f.consume().status, 'unknown')
            f.school.publish_current.assert_not_called()

    def test_missing_locator_revision_scope_and_content_stay_partial(self):
        for change in ('locator', 'revision', 'scope', 'content'):
            mat = replace(MATERIAL, revision=None) if change == 'revision' else MATERIAL
            ev = item(mat, **({'locator': None} if change == 'locator' else
                {'scope': None} if change == 'scope' else
                {'excerpt': None} if change == 'content' else {}))
            f = FixturePorts(capability(mat, (ev,)), dc.BoundDocumentEvidence((ev,),
                {'status': 'complete', 'scope': 'course:1'}, (), object()))
            result = f.consume(material_ref=mat)
            with self.subTest(change=change):
                self.assertEqual(result.status, 'partial', result)
                self.assertTrue(result.gaps)
                self.assertEqual(result.read.observations[0].evidence_items, (ev,))
        f = FixturePorts()
        result = f.consume(school_ref=replace(SCHOOL, term_ref=None, cohort_ref=None))
        self.assertIn('school_scope_unknown', result.gaps)

    def test_missing_items_image_needs_ocr_and_nonterminal_statuses(self):
        for status in ('empty', 'unknown', 'unavailable', 'needs_authorization', 'failed', 'running'):
            cap = CapabilityResult(status, None, (), (), (), 'job:1' if status == 'running' else None)
            f = FixturePorts(cap)
            result = f.consume()
            with self.subTest(status=status):
                self.assertEqual(result.status, 'unknown' if status == 'empty' else status)
                self.assertFalse(result.read.observations)
                f.ev.bind_document.assert_not_called()
                f.school.publish_current.assert_not_called()
        for mime, gaps in [('text/plain', ()), ('image/png', ('needs_ocr',))]:
            mat = replace(MATERIAL, mime=mime)
            f = FixturePorts(capability(mat, (), status='partial', gaps=gaps))
            result = f.consume(material_ref=mat)
            self.assertEqual(result.status, 'unknown')
            self.assertIn('document_evidence_missing', result.gaps)
            self.assertTrue(set(gaps) <= set(result.gaps))
            f.school.publish_current.assert_not_called()
            f.mm.read_document.assert_called_once()

    def test_pdf_page_gaps_and_evidence_coverage_are_preserved(self):
        mat = replace(MATERIAL, mime='application/pdf')
        ev = item(mat, locator={'kind': 'page', 'page': 1}, evidence_kind='derived')
        f = FixturePorts(capability(mat, (ev,), status='partial', gaps=('ocr_page_failed:2',)),
            dc.BoundDocumentEvidence((ev,), {'status': 'partial', 'scope': None},
                ('provider_output_truncated',), object()))
        result = f.consume(material_ref=mat)
        self.assertEqual(result.status, 'partial')
        self.assertTrue({'ocr_page_failed:2', 'provider_output_truncated',
            'school_scope_unknown'} <= set(result.gaps))
        self.assertEqual(result.read.observations[0].evidence_items, (ev,))
        self.assertNotEqual(result.read.observations[0].data['coverage']['status'], 'complete')

    def test_prepublication_permission_failure_eof_and_exception_suppress_data(self):
        for stage in ('mm', 'ev'):
            for error in (PermissionError('private'), EOFError('private'), RuntimeError('private')):
                f = FixturePorts()
                method = f.mm.read_document if stage == 'mm' else f.ev.bind_document
                method.side_effect = error
                result = f.consume()
                self.assertFalse(result.read.observations)
                self.assertNotIn('private', repr(result))
                self.assertEqual(result.status, 'needs_authorization' if isinstance(error, PermissionError) else 'unavailable')
                f.school.publish_current.assert_not_called()

    def test_final_gate_revoke_restart_and_unknown_commit_never_blind_retry(self):
        for error in (PermissionError('revoke'), EOFError('disconnect'), TimeoutError('commit uncertain')):
            f = FixturePorts()
            f.school.publish_current.side_effect = error
            result = f.consume()
            self.assertFalse(result.read.observations)
            self.assertIn('document_submission_unknown', result.gaps)
            self.assertIsNone(result.receipt)
            f.school.publish_current.assert_called_once()
        f = FixturePorts()
        f.school.publish_current.side_effect = None
        f.school.publish_current.return_value = dc.PublicationResult('needs_authorization')
        self.assertEqual(f.consume().status, 'needs_authorization')

    def test_exact_receipt_and_conflict_are_not_success(self):
        f = FixturePorts()
        published = f.consume().receipt
        for changes in ({'idempotency_key': 'other'}, {'content_hash': 'sha256:' + '0' * 64},
                {'receipt_id': ''}, {'recorded_at': 'yesterday'}, {'status': 'updated'},
                {'extra': True}, {'detail': 'stale_attempt'}):
            f = FixturePorts()
            f.school.publish_current.side_effect = None
            f.school.publish_current.return_value = dc.PublicationResult('released', dict(published, **changes))
            with self.subTest(changes=changes):
                self.assertEqual(f.consume().status, 'unknown')
                self.assertFalse(f.consume().read.observations)
        for state in ('conflict', 'rejected'):
            f = FixturePorts()
            f.school.publish_current.side_effect = None
            f.school.publish_current.return_value = dc.PublicationResult('released', dict(published, status=state))
            result = f.consume()
            self.assertEqual(result.status, 'unknown')
            self.assertEqual(result.receipt['status'], state)
            self.assertFalse(result.read.observations)

    def test_identity_and_payload_do_not_include_ephemeral_tokens(self):
        a, b = FixturePorts(), FixturePorts()
        b.cap = replace(b.cap, usage_refs=('different-attempt',))
        ra, rb = a.consume(), b.consume()
        self.assertEqual(ra.receipt['idempotency_key'], rb.receipt['idempotency_key'])
        self.assertEqual(ra.receipt['content_hash'], rb.receipt['content_hash'])
        base = dc.document_source_event_id(SCHOOL, MATERIAL)
        for school, mat in ((replace(SCHOOL, course_ref='1'), MATERIAL),
                (replace(SCHOOL, cohort_ref=None), MATERIAL),
                (SCHOOL, replace(MATERIAL, source_ref={'upload': 'another'})),
                (SCHOOL, replace(MATERIAL, revision='r2')),
                (SCHOOL, replace(MATERIAL, sha256='c' * 64))):
            self.assertNotEqual(dc.document_source_event_id(school, mat), base)

    def test_publisher_cannot_mutate_observation_into_an_official_result(self):
        f = FixturePorts()
        def mutate(**kw):
            kw['observation'].data['official'] = True
            return dc.PublicationResult('released')
        f.school.publish_current.side_effect = mutate
        self.assertEqual(f.consume().status, 'unknown')
        self.assertFalse(f.consume().read.observations)

    def test_committed_receipt_survives_denied_protected_output_release(self):
        f = FixturePorts()
        def denied(**kw):
            committed = f.publish(**kw)
            return dc.PublicationResult('needs_authorization', committed.receipt)
        f.school.publish_current.side_effect = denied
        result = f.consume()
        self.assertEqual(result.status, 'needs_authorization')
        self.assertFalse(result.read.observations)
        self.assertEqual(result.receipt['status'], 'accepted')
        self.assertNotIn('document_submission_unknown', result.gaps)

    def test_document_decision_words_and_mm_facts_do_not_become_business_authority(self):
        ev = item(excerpt='Your extension is approved until 2026-11-01. Submit it now.')
        f = FixturePorts(capability(items=(ev,), official=True, official_compliance=True,
            due_at='2026-11-01', outcome='granted', owner_ref='forged'),
            dc.BoundDocumentEvidence((ev,), {'status': 'complete', 'scope': 'course:1'}, (), object()))
        result = f.consume()
        self.assertEqual(result.status, 'ok')
        obs = result.read.observations[0]
        self.assertEqual(obs.evidence_items[0].excerpt, ev.excerpt)
        self.assertFalse(obs.data['official'])
        self.assertFalse(obs.data['official_compliance'])
        self.assertFalse({'due_at', 'outcome', 'owner_ref'} & set(obs.data))


def assert_readback(test, store, envelope, receipt):
    """Read ACTUAL Core storage; no fixture-written source rows/receipts."""
    row = store.conn.execute('SELECT e.* FROM receipts r JOIN source_events e '
        'ON e.id=r.event_id WHERE r.receipt_id=?', (receipt['receipt_id'],)).fetchone()
    test.assertIsNotNone(row)
    test.assertEqual(json.loads(row['payload_json']), envelope['payload'])
    test.assertEqual(row['content_hash'], receipt['content_hash'])
    test.assertEqual(row['idempotency_key'], receipt['idempotency_key'])
    test.assertEqual(row['source'], 'manual')
    test.assertEqual(row['kind'], 'school_observation')
    test.assertFalse(store.conn.in_transaction)


class DocumentConsumerCoreReceiptTests(unittest.TestCase):
    """Real local native parser + School DTO + Core Store; ALL grants fixtures.

    No AF_UNIX and no claim of a real MM-PROCESS/1 or manual-selection release.
    """
    def setUp(self):
        from adapters.multimodal.documents import parse_document
        from assisthub_core.store import Store
        tmp = tempfile.TemporaryDirectory(prefix='b12-local-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        original = self.root / 'original.txt'
        original.write_bytes(RAW)
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.addCleanup(self.store.close)
        self.task = self.store.command('record_task', {'title': 'unchanged',
            'due': '2026-10-20', 'request_key': 'fixture-task'})['task']
        self.f = FixturePorts()
        def read_document(**kw):
            cap = parse_document(kw['material_ref'], kw['options'], host_ctx={
                'blob_root': self.root, 'resolve_blob': lambda ref: original})
            return dc.ReleasedDocument(cap, self.f.release)
        def bind_document(**kw):
            items = tuple(EvidenceItem.from_dict(e) for e in kw['released'].result.data['items'])
            return dc.BoundDocumentEvidence(items, {'status': 'complete', 'scope': 'course:1'},
                (), self.f.evidence)
        self.f.mm.read_document.side_effect = read_document
        self.f.ev.bind_document.side_effect = bind_document
        self.f.school.publish_current.side_effect = self.publish

    def publish(self, **kw):
        env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
        receipt = self.store.ingest(env)
        assert_readback(self, self.store, env, receipt)
        return dc.PublicationResult('released', receipt)

    def test_real_native_text_school_core_receipt_and_duplicate(self):
        first, replay = self.f.consume(), self.f.consume()
        self.assertEqual(first.status, 'partial', first)
        self.assertIn('document_evidence_scope_unknown', first.gaps)
        self.assertEqual(first.receipt['status'], 'accepted')
        self.assertEqual(replay.receipt['status'], 'duplicate')
        self.assertEqual(first.receipt['content_hash'], replay.receipt['content_hash'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM receipts').fetchone()[0], 2)
        task = dict(self.store.conn.execute('SELECT * FROM tasks WHERE task_id=?',
            (self.task['task_id'],)).fetchone())
        self.assertEqual(task['due_at'], self.task['due_at'])
        self.assertEqual(task['version'], self.task['version'])
        for table in ('cases', 'waiting', 'action_requests'):
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        self.assertEqual((self.root / 'original.txt').read_bytes(), RAW)
        self.assertNotIn(str(self.root), repr(first))

    def test_response_lost_after_real_commit_reconciles_receipt_after_leaf_restart(self):
        saved = {}
        def lose_response(**kw):
            saved['publication'] = self.publish(**kw)
            raise TimeoutError('after actual commit')
        self.f.school.publish_current.side_effect = lose_response
        first = self.f.consume()
        self.assertEqual(first.status, 'unknown')
        self.assertIn('document_submission_unknown', first.gaps)
        self.assertFalse(first.read.observations)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM receipts').fetchone()[0], 1)
        def reconcile(**kw):
            env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
            assert_readback(self, self.store, env, saved['publication'].receipt)
            return saved['publication']  # fixture B07 reconciliation; no second ingest
        self.f.school.publish_current.side_effect = reconcile
        self.f.consumer = dc.DocumentConsumer(self.f.mm, self.f.ev, self.f.school)
        second = self.f.consume()
        self.assertEqual(second.status, 'partial', second)
        self.assertEqual(second.receipt['receipt_id'], saved['publication'].receipt['receipt_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM receipts').fetchone()[0], 1)

    def test_real_image_needs_ocr_never_enters_selection_or_publication(self):
        raw = b'\x89PNG\r\n\x1a\n' + b'synthetic local original'
        (self.root / 'original.txt').write_bytes(raw)
        mat = replace(MATERIAL, mime='image/png', original_name='note.png',
            sha256=hashlib.sha256(raw).hexdigest())
        result = self.f.consume(material_ref=mat)
        self.assertEqual(result.status, 'unknown', result)
        self.assertIn('needs_ocr', result.gaps)
        self.assertIn('document_evidence_missing', result.gaps)
        self.assertFalse(result.read.observations)
        self.f.ev.bind_document.assert_not_called()
        self.f.school.publish_current.assert_not_called()
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM receipts').fetchone()[0], 0)
        self.assertEqual((self.root / 'original.txt').read_bytes(), raw)


class DocumentConsumerHostTests(unittest.TestCase):
    """HOST ONLY: actual signed material authority/MM/School/Core socket path.

    Run this class explicitly on T1 host. No skips, bind probes, EPERM handling,
    network providers or substitutes. New B05 DTO adapter, B10 selection and
    B07 School-purpose publication gates below are FIXTURES, not native wiring.
    Test-generated signing bytes are not user credentials.
    """
    def setUp(self):
        from adapters.multimodal.production import MaterialRegistry
        from adapters.secretary_school.turn_auth import TurnSigner
        tmp = tempfile.TemporaryDirectory(prefix='b12h-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.materials = self.root / 'materials'
        self.materials.mkdir(mode=0o700)
        self.registry = MaterialRegistry(self.materials, 'owner', canonical_reads=True)
        # The baseline registry has only image/audio/video storage categories.
        # This legacy category does not select a provider or change text MIME.
        self.registry.register(MATERIAL, RAW, category='image')
        self.key = b'b' * 32
        self.signer = TurnSigner(self.key, owner='owner', chat='chat')
        self.event = dict(sender='owner', chat='chat', profile='secretary-school',
            event_id='document-1', text='Read this attached document as school material')
        self.core = self.ipc = None
        self.sources = []
        self.addCleanup(self.stop)
        self.start()
        self.source = self.new_source()
        self.f = FixturePorts()
        self.f.mm.read_document.side_effect = self.read_document
        self.f.ev.bind_document.side_effect = self.bind_document
        self.f.school.publish_current.side_effect = self.publish

    def start(self):
        import os
        from assisthub_core.server import CoreServer
        from adapters.secretary_school.broker import BrokerServer
        from adapters.secretary_school.runtime import SchoolBroker
        from adapters.secretary_school.turn_auth import TurnVerifier
        verifier = TurnVerifier(self.key, owner='owner', chat='chat')
        self.core = CoreServer(self.root / 'core.db', self.root / 'blobs',
            self.root / 'w.sock', host_socket_path=self.root / 'h.sock',
            material_turn_verifier=verifier)
        self.core.start()
        broker = SchoolBroker(self.core.store, verifier, provider_env={},
            spool_dir=self.root / 'usage', material_host_socket=self.root / 'h.sock')
        self.ipc = BrokerServer(self.root / 'b.sock', broker, school_uid=os.geteuid())
        self.ipc.start()

    def stop(self):
        for source in self.sources:
            source.close()
        if self.ipc is not None:
            self.ipc.stop()
            self.ipc = None
        if self.core is not None:
            self.core.stop()
            self.core = None

    def new_source(self):
        from adapters.secretary_school.broker import MaterialSourceClient
        source = MaterialSourceClient(self.root / 'b.sock', self.signer,
            self.event, [MATERIAL.to_dict()])
        self.sources.append(source)
        return source

    def read_document(self, **kw):
        from adapters.multimodal.mcp_server import call_tool
        args = dict(material_ref=kw['material_ref'].to_dict(), options=kw['options'])
        payload = dict(binding=self.source.binding, material=args['material_ref'],
            action='read', tool='parse_document', arguments=dict(args))
        args['_material_turn'] = dict(payload=payload,
            credential=self.signer.issue(self.event, 'material_read', payload))
        # A fresh host context each invocation. No production config/secret read.
        ctx = dict(owner_ref='owner', chat_id='chat', task_ref='host-fixture-task',
            material_authority_required=True, material_authority_broker=str(self.root / 'b.sock'),
            blob_root=self.materials, resolve_blob=self.registry.resolve,
            material_registry=self.registry, client=None, pdf_ocr_enabled=False)
        reply = call_tool('parse_document', args, host_ctx=ctx)
        container = reply['data'] if reply['data'] is not None else reply['error']
        result = CapabilityResult.from_dict(container['capability_result'])
        # This opaque wrapper is a fixture, not a new B05 MM-PROCESS/1 receipt.
        return dc.ReleasedDocument(result, self.f.release)

    def bind_document(self, **kw):
        items = tuple(EvidenceItem.from_dict(e) for e in kw['released'].result.data['items'])
        return dc.BoundDocumentEvidence(items, {'status': 'complete', 'scope': 'course:1'},
            (), self.f.evidence)

    def publish(self, **kw):
        from assisthub_core.core_protocol import CoreClient
        env = dc.make_document_envelope(kw['observation'], kw['gaps'], NOW)
        receipt = CoreClient(self.root / 'w.sock').ingest(env)
        assert_readback(self, self.core.store, env, receipt)
        return dc.PublicationResult('released', receipt)

    def test_real_mm_school_core_receipt_with_fixture_ports(self):
        first, replay = self.f.consume(), self.f.consume()
        self.assertEqual(first.status, 'partial', first)
        self.assertEqual(first.receipt['status'], 'accepted')
        self.assertEqual(replay.receipt['status'], 'duplicate')
        obs = first.read.observations[0]
        self.assertEqual(obs.material_refs, (MATERIAL,))
        self.assertEqual(obs.evidence_items[0].excerpt, RAW.decode())
        self.assertFalse(obs.data['official'])
        self.assertFalse(obs.data['official_compliance'])
        self.assertEqual(self.core.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 1)
        for table in ('tasks', 'cases', 'waiting', 'action_requests'):
            self.assertEqual(self.core.store.conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)

    def test_source_eof_and_revoke_suppress_downstream_publication(self):
        self.assertEqual(self.f.consume().status, 'partial')
        self.f.school.publish_current.reset_mock()
        self.source.close()
        deadline = time.monotonic() + 2
        authority = self.core.services.material_authority
        while True:
            with authority.lock:
                gone = self.source.binding['selector'] not in authority.grants
            if gone:
                break
            self.assertLess(time.monotonic(), deadline, 'actual broker/Core EOF did not revoke')
            time.sleep(0.01)
        result = self.f.consume()
        self.assertIn(result.status, ('needs_authorization', 'unavailable'))
        self.assertFalse(result.read.observations)
        self.f.school.publish_current.assert_not_called()
        self.source = self.new_source()
        self.assertEqual(self.f.consume().status, 'partial')
        self.source.revoke(dict(self.event, event_id='stop-1', text='/stop'))
        self.f.school.publish_current.reset_mock()
        result = self.f.consume()
        self.assertEqual(result.status, 'needs_authorization')
        self.assertFalse(result.read.observations)
        self.f.school.publish_current.assert_not_called()

    def test_core_restart_requires_new_source_epoch_without_auto_reissue(self):
        self.assertEqual(self.f.consume().status, 'partial')
        old_binding = dict(self.source.binding)
        self.stop()
        self.start()
        self.f.school.publish_current.reset_mock()
        result = self.f.consume()  # old closed source still carries old binding
        self.assertIn(result.status, ('needs_authorization', 'unavailable'))
        self.assertFalse(result.read.observations)
        self.f.school.publish_current.assert_not_called()
        self.source = self.new_source()  # explicit TEST issuer, never consumer
        self.assertNotEqual(old_binding['epoch'], self.source.binding['epoch'])
        replay = self.f.consume()
        self.assertEqual(replay.status, 'partial', replay)
        self.assertEqual(replay.receipt['status'], 'duplicate')


if __name__ == '__main__':
    unittest.main()
