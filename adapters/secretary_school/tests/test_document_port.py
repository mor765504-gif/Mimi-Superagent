"""Real native parser/B10/B05 guard/consumer/port/signature/Store/readback.

CurrentManualAuthority/ConsentBoundary and OCR issuer replies are fixtures.
No real Core selection/processing/import issuer, atomic revocation or native
broker/plugin registration is claimed. PDF OCR output is synthetic, never a
provider dispatch. InProcessClient delegates to actual Store.ingest.
"""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from adapters.multimodal.documents import parse_document
from adapters.secretary_school import document_consumer as dc
from adapters.secretary_school.document_port import DocumentObservationPort, _canonical
from adapters.secretary_school.tests.test_document_consumer import MATERIAL, SCHOOL, RAW, NOW
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from adapters.tests.test_share_manual_selection import CurrentManualAuthority
from assisthub_core import contracts as c
from assisthub_core.store import Store, open_reader


class InProcessClient:
    def __init__(self, store):
        self.store = store

    def ingest(self, envelope):
        return self.store.ingest(envelope)


def inputs(root):
    original = root / 'original.txt'
    original.write_bytes(RAW)
    cap = parse_document(MATERIAL, {}, host_ctx={'blob_root': root,
        'resolve_blob': lambda ref: original})
    items = tuple(dc.EvidenceItem.from_dict(e) for e in cap.data['items'])
    selection = ManualSelection('owner', 'task', 'selected', 'epoch', 'revision',
        'select_manual', MATERIAL, items, cap.status)
    binding = dict(owner='owner', chat='chat', profile='secretary-school', task='task',
        selector='selected', epoch='epoch', selection_revision='revision',
        operation='import_student_document', school_selector='school',
        school_ref=SCHOOL, material_ref=MATERIAL)
    event = dict(sender='owner', chat='chat', profile='secretary-school',
        event_id='document-1', text='student input document school selected')
    return selection, binding, event, cap


def response(result):
    # Exact ING-D006 registration mapping; extraction coverage remains in the
    # stored observation/consumer read. An unknown never releases a receipt.
    if result.status in ('ok', 'partial') and result.read.observations and result.receipt is not None:
        return dict(status='ok', data=dict(receipts=[result.receipt],
            unchanged=result.unchanged), gaps=[])
    return dict(status=result.status, data=None, gaps=list(result.gaps))


class SimulatedCrash(BaseException):
    pass


class ConsentBoundary:
    """Import-purpose authority fake; checks every field and selected evidence."""
    def __init__(self, selection, binding, event):
        self.selection, self.binding = _canonical(vars(selection)), _canonical(binding)
        self.event = deepcopy(event)
        self.active, self.connected = True, True
        self.calls = 0
        self.answer = True

    def __call__(self, selection, *, binding, event):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        if (not self.active or not self.connected
                or binding['operation'] != 'import_student_document'
                or _canonical(vars(selection)) != self.selection
                or _canonical(binding) != self.binding
                or _canonical(event) != _canonical(self.event)):
            return False
        return self.answer


class _DocumentPortCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='b12-port-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.root.chmod(0o700)
        self.selection, self.binding, self.event, self.cap = inputs(self.root)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        self.signer = TurnSigner(b'b' * 32, owner='owner', chat='chat')
        self.verifier = TurnVerifier(b'b' * 32, owner='owner', chat='chat')
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.client = InProcessClient(self.store)
        self.new_port()

    def new_port(self):
        self.evidence = dc.B10DocumentEvidencePort(self.selection, self.authority,
            coverage={'status': 'complete', 'scope': 'course:1'})
        self.mm = Mock()
        self.mm.read_document.side_effect = lambda **kw: dc.ReleasedDocument(self.cap, object())
        self.processing = None
        self.port = DocumentObservationPort(self.store, verifier=self.verifier,
            client=self.client, checkpoint_dir=self.root/'document-checkpoints',
            selection_current=self.authority.check_manual, consent_current=self.consent)
        self.consumer = dc.DocumentConsumer(self.mm, self.evidence, self.port)

    def credential(self, *, event=None, args=None, operation='import_student_document'):
        return self.signer.issue(event or self.event, operation, args if args is not None else dict(
            school_selector=self.binding['school_selector'], selector=self.binding['selector']))

    def consume(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event,
            credential=self.credential(), observed_at=NOW)
        arguments.update(kwargs)
        self.last = self.consumer.consume(invocation_ref=object(),
            school_ref=self.binding['school_ref'], material_ref=self.selection.material_ref,
            options={}, processing=self.processing, **arguments)
        return response(self.last)

    def check(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event, credential=self.credential())
        arguments.update(kwargs)
        try:
            return self.port.check_document_import(self.selection, **arguments)
        except Exception:
            return False

    def observation(self):
        released = dc.ReleasedDocument(self.cap, object())
        bound = self.evidence.bind_document(invocation_ref=object(), released=released)
        return dc._observation(self.binding['school_ref'], self.selection.material_ref,
            self.cap, self.selection.evidence_items, bound)[0]

    def scoped(self):
        released = dc.ReleasedDocument(self.cap, object())
        bound = self.evidence.bind_document(invocation_ref=object(), released=released)
        observation, gaps = dc._observation(self.binding['school_ref'], self.selection.material_ref,
            self.cap, self.selection.evidence_items, bound)
        return self.port.for_publication(observation=observation, gaps=gaps,
            release_ref=released.release_ref, evidence_ref=bound.evidence_ref)

    def envelope(self):
        scoped = self.scoped()
        return dc.make_document_envelope(self.observation(), scoped._publication[2], NOW)

    def submit(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event,
            credential=self.credential(), observed_at=NOW)
        observation = kwargs.pop('observation', self.observation())
        arguments.update(kwargs)
        return self.scoped().submit_document(observation, **arguments)

    def counts(self):
        with closing(open_reader(self.store.db_path)) as reader:
            return tuple(reader.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                for table in ('source_events', 'receipts', 'tasks', 'events', 'cases'))

    def unknown(self, result, *, committed=False):
        self.assertEqual(result['status'], 'unknown', result)
        self.assertIsNone(result['data'])
        self.assertTrue(result['gaps'])
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0) if committed else (0, 0, 0, 0, 0))

    def cold_restart(self, *, already_closed=False):
        if not already_closed:
            self.store.close()
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.client = InProcessClient(self.store)
        self.verifier = TurnVerifier(b'b' * 32, owner='owner', chat='chat')
        self.new_port()


class DocumentPortTests(_DocumentPortCase):
    def test_b10_consumer_port_real_store_and_canonical_receipt(self):
        self.assertEqual(select_manual_evidence(self.selection, authority=self.authority).status, 'ok')
        self.assertIs(self.check(), True)
        result = self.consume()
        self.assertEqual(result['status'], 'ok', result)
        self.assertIs(result['data']['unchanged'], False)
        receipt = result['data']['receipts'][0]
        self.assertEqual(receipt['status'], 'accepted')
        envelope = self.envelope()
        self.assertEqual(self.port._read_receipt(envelope, receipt), receipt)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))
        with closing(open_reader(self.store.db_path)) as reader:
            payload = json.loads(reader.execute('SELECT payload_json FROM source_events').fetchone()[0])
        self.assertFalse(payload['school_observation']['data']['official'])
        self.assertFalse(payload['school_observation']['data']['official_compliance'])
        self.assertEqual(payload['school_observation']['evidence_items'][0]['excerpt'],
            self.selection.evidence_items[0].excerpt)
        cp = next((self.root/'document-checkpoints').glob('*.json'))
        self.assertEqual(cp.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('credential', cp.read_text())

    def test_real_native_document_parser_b10_consumer_port_store(self):
        self.assertEqual(self.cap.data['parser'], 'native_text')
        self.assertEqual(self.consume()['status'], 'ok')
        self.assertEqual(self.last.status, 'partial')
        self.assertIn('document_evidence_scope_unknown', self.last.gaps)
        self.assertEqual(self.last.read.observations[0].evidence_items, self.selection.evidence_items)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_wrong_signature_operation_and_signed_arguments(self):
        wrong_key = TurnSigner(b'x'*32, owner='owner', chat='chat')
        args = dict(school_selector='school', selector='selected')
        credentials = [wrong_key.issue(self.event, 'import_student_document', args),
            self.credential(operation='select_manual'),
            self.credential(args=dict(args, selector='other')),
            self.credential(args=dict(args, school_selector='other')),
            self.credential(args=dict(args, extra=True)), self.credential(args={}), None]
        for credential in credentials:
            with self.subTest(credential=credential is None):
                self.assertIs(self.check(credential=credential), False)
                self.unknown(self.consume(credential=credential))

    def test_each_signed_event_field_tampered(self):
        credential = self.credential()
        for field in self.event:
            event = dict(self.event, **{field: self.event[field] + '-changed'})
            with self.subTest(field=field):
                self.assertIs(self.check(event=event, credential=credential), False)
                self.unknown(self.consume(event=event, credential=credential))
        self.assertIs(self.check(event=dict(self.event, upload={})), False)

    def test_all_binding_fields_and_typed_native_identity(self):
        for field, value in self.binding.items():
            changed = dict(self.binding)
            if field == 'school_ref':
                changed[field] = replace(value, course_ref='1')  # native int != str
            elif field == 'material_ref':
                changed[field] = replace(value, source_ref={'upload_id': True})
            else:
                changed[field] = value + '-changed'
            with self.subTest(field=field):
                self.assertIs(self.check(binding=changed), False)
        for field in self.binding:
            changed = dict(self.binding)
            del changed[field]
            self.assertIs(self.check(binding=changed), False)
        self.assertIs(self.check(binding=dict(self.binding, extra='unbound')), False)
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))

    def test_selection_revoked_at_check(self):
        self.authority.active = False
        self.assertIs(self.check(), False)
        self.unknown(self.consume())

    def test_import_revoked_at_check_and_read_grant_is_insufficient(self):
        self.consent.active = False
        self.assertEqual(select_manual_evidence(self.selection, authority=self.authority).status, 'ok')
        self.assertIs(self.check(), False)
        self.unknown(self.consume())

    def test_old_epoch_revision_and_changed_evidence(self):
        for selection in (replace(self.selection, epoch='old'),
                replace(self.selection, selection_revision='old'),
                replace(self.selection, evidence_items=(replace(self.selection.evidence_items[0],
                    excerpt='changed'),))):
            with self.subTest(selection=selection.epoch), self.assertRaises(ValueError):
                self.port.check_document_import(selection, binding=self.binding,
                    event=self.event, credential=self.credential())
        # Full binding and selection can agree but still be stale to the host.
        self.authority.expected = replace(self.selection, epoch='new')
        self.unknown(self.consume())

    def test_authority_requires_exact_true_and_connection(self):
        for answer in (1, 'true', None, {'allowed': True}, EOFError(), PermissionError()):
            self.consent.answer = answer
            self.assertIs(self.check(), False)
            self.unknown(self.consume())
        self.consent.answer = True
        self.consent.connected = False
        self.unknown(self.consume())

    def test_fresh_recheck_revokes_after_submitting_checkpoint_before_ipc(self):
        original = self.port._save
        for boundary in (self.authority, self.consent):
            # Fresh event/slot for the second boundary; no uncertain send retry.
            self.event['event_id'] += '-fresh'
            self.consent.event = deepcopy(self.event)
            def save(cp, key, record):
                original(cp, key, record)
                if record['phase'] == 'SUBMITTING':
                    boundary.active = False
            with patch.object(self.port, '_save', side_effect=save), patch.object(
                    self.client, 'ingest', wraps=self.client.ingest) as ingest:
                self.unknown(self.consume())
                ingest.assert_not_called()
            boundary.active = True

    def test_readback_wrong_hash_key_id_status_and_time_return_unknown(self):
        # Each mismatch occurs after actual Core commit, with no automatic retry.
        receipt = self.store.ingest(self.envelope())
        for field, value in (('content_hash', 'sha256:'+'b'*64),
                ('idempotency_key', 'manual:other'), ('receipt_id', 'invented'),
                ('status', 'duplicate'), ('recorded_at', '2020-01-01T00:00:00Z')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.port._read_receipt(self.envelope(),
                    dict(receipt, **{field: value}))
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_fabricated_ingest_response_is_not_released(self):
        original = self.client.ingest
        def corrupt(envelope):
            receipt = original(envelope)
            return dict(receipt, content_hash='sha256:'+'b'*64)
        with patch.object(self.client, 'ingest', side_effect=corrupt) as ingest:
            self.unknown(self.consume(), committed=True)
            self.assertEqual(ingest.call_count, 1)
        self.cold_restart()
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.assertEqual(self.consume()['status'], 'ok')
            ingest.assert_not_called()
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_canonical_payload_corruption_denied(self):
        self.assertEqual(self.consume()['status'], 'ok')
        with self.store.conn:
            self.store.conn.execute("UPDATE source_events SET payload_json='{}'")
        self.unknown(self.consume(), committed=True)

    def test_checkpoint_write_fsync_replace_failure_and_eperm(self):
        for target, failure in (('adapters.google_sources.mail_processing.json.dump', OSError('write')),
                ('adapters.google_sources.mail_processing.os.fsync', OSError('fsync')),
                ('adapters.google_sources.mail_processing.os.replace', OSError('replace')),
                ('adapters.google_sources.mail_processing.os.replace', PermissionError(errno.EPERM, 'fixture'))):
            with self.subTest(target=target, errno=getattr(failure, 'errno', None)):
                with patch(target, side_effect=failure), patch.object(
                        self.client, 'ingest', wraps=self.client.ingest) as ingest:
                    self.unknown(self.consume())
                    ingest.assert_not_called()

    def test_postcommit_checkpoint_failure_cold_replay_has_one_receipt(self):
        original = self.port._save
        def save(cp, key, record):
            if record['phase'] == 'DONE':
                raise PermissionError(errno.EPERM, 'injected progress write failure')
            return original(cp, key, record)
        with patch.object(self.port, '_save', side_effect=save):
            self.unknown(self.consume(), committed=True)
        self.cold_restart()
        result = self.consume()
        self.assertEqual(result['status'], 'ok', result)
        self.assertIs(result['data']['unchanged'], False)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_actual_checkpoint_file_and_postreplace_directory_fsync_fail_closed(self):
        fsync = os.fsync
        def fail_file(fd):
            if stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError('fixture checkpoint file fsync failure')
            return fsync(fd)
        for target, failure in (
                ('adapters.google_sources.mail_processing.os.fsync', fail_file),
                ('adapters.google_sources.mail_processing._fsync_dir', OSError('directory fsync'))):
            self.event['event_id'] += '-fsync'
            self.consent.event = deepcopy(self.event)
            with self.subTest(target=target), patch(target, side_effect=failure), \
                    patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
                self.unknown(self.consume())
                self.assertIsNone(self.last.receipt)
                ingest.assert_not_called()

    def test_crash_after_commit_before_response_cold_replay_never_reingests(self):
        def crash(envelope):
            self.store.ingest(envelope)
            raise SimulatedCrash()
        with patch.object(self.client, 'ingest', side_effect=crash):
            with self.assertRaises(SimulatedCrash):
                self.consume()
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))
        self.cold_restart()
        with patch.object(self.client, 'ingest', side_effect=AssertionError('must not retry')):
            result = self.consume(observed_at='2026-10-19T00:00:00Z')
            self.assertEqual(result['status'], 'ok', result)
            self.assertEqual(self.consume(), result)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_actual_process_exit_after_commit_recovers_without_another_receipt(self):
        # A separate interpreter dies before returning its real ingest receipt;
        # the parent has no child objects/caches and reopens the actual DB.
        self.store.close()
        script = '''
import os, sys
from pathlib import Path
from unittest.mock import Mock
from adapters.secretary_school.tests.test_document_port import (
    inputs, NOW, CurrentManualAuthority, ConsentBoundary, InProcessClient,
    TurnSigner, TurnVerifier, DocumentObservationPort, dc, Store)
root = Path(sys.argv[1])
selection, binding, event, cap = inputs(root)
store = Store(root/'core.db', root/'blobs')
client = InProcessClient(store)
def crash(envelope):
    store.ingest(envelope)
    os._exit(71)
client.ingest = crash
authority = CurrentManualAuthority(selection)
port = DocumentObservationPort(store, verifier=TurnVerifier(b'b'*32, owner='owner', chat='chat'),
    client=client, checkpoint_dir=root/'document-checkpoints',
    selection_current=authority.check_manual,
    consent_current=ConsentBoundary(selection, binding, event))
evidence = dc.B10DocumentEvidencePort(selection, authority,
    coverage={'status':'complete', 'scope':'course:1'})
mm = Mock()
mm.read_document.return_value = dc.ReleasedDocument(cap, object())
credential = TurnSigner(b'b'*32, owner='owner', chat='chat').issue(event,
    'import_student_document', dict(school_selector='school', selector='selected'))
dc.DocumentConsumer(mm, evidence, port).consume(invocation_ref=object(),
    school_ref=binding['school_ref'], material_ref=selection.material_ref, options={},
    binding=binding, event=event, credential=credential, observed_at=NOW)
raise AssertionError('crash boundary was not reached')
'''
        try:
            process = subprocess.run([sys.executable, '-c', script, str(self.root)],
                capture_output=True, text=True, timeout=30,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        finally:
            self.cold_restart(already_closed=True)
        self.assertEqual(process.returncode, 71, process.stderr)
        with patch.object(self.client, 'ingest', side_effect=AssertionError('must not resend')):
            self.assertEqual(self.consume()['status'], 'ok')
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_crash_after_prepared_intent_cold_replay_can_submit_once(self):
        original = self.port._save
        def crash(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'PREPARED':
                raise SimulatedCrash()
        with patch.object(self.port, '_save', side_effect=crash):
            with self.assertRaises(SimulatedCrash):
                self.consume()
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))
        self.cold_restart()
        self.assertEqual(self.consume()['status'], 'ok')
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_uncertain_send_without_canonical_receipt_never_retries(self):
        with patch.object(self.client, 'ingest', side_effect=TimeoutError('unknown send')) as ingest:
            self.unknown(self.consume())
            self.assertIsNone(self.last.receipt)
            self.assertEqual(ingest.call_count, 1)
        self.cold_restart()
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_done_cold_replay_rechecks_consent_no_duplicate_receipt(self):
        first = self.consume()
        self.cold_restart()
        self.assertEqual(self.consume(), first)
        self.consent.active = False
        self.unknown(self.consume(), committed=True)
        self.consent.active = True
        self.authority.active = False
        self.unknown(self.consume(), committed=True)

    def test_revoke_after_real_commit_withholds_receipt(self):
        original = self.client.ingest
        def revoke(envelope):
            receipt = original(envelope)
            self.consent.active = False
            return receipt
        with patch.object(self.client, 'ingest', side_effect=revoke):
            self.unknown(self.consume(), committed=True)

    def test_revoke_during_final_checkpoint_withholds_receipt(self):
        original = self.port._save
        def revoke(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'DONE':
                self.consent.active = False
        with patch.object(self.port, '_save', side_effect=revoke):
            self.unknown(self.consume(), committed=True)

    def test_same_event_rebound_school_rejected_after_new_consent(self):
        self.assertEqual(self.consume()['status'], 'ok')
        self.binding['school_ref'] = replace(self.binding['school_ref'], course_ref=2)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.new_port()
        self.unknown(self.consume(), committed=True)

    def test_same_event_reselected_with_new_signature_cannot_replace_original_intent(self):
        self.assertEqual(self.consume()['status'], 'ok')
        self.selection = replace(self.selection, selector='new-selection',
            epoch='new-epoch', selection_revision='new-revision')
        self.binding.update(selector=self.selection.selector, epoch=self.selection.epoch,
            selection_revision=self.selection.selection_revision)
        self.event['text'] = 'student input document school new-selection'
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.new_port()
        self.assertIs(self.check(), True)  # NEW signature + current consent
        self.unknown(self.consume(), committed=True)  # original event is sealed

    def test_checkpoint_corruption_and_tampering_deny_cold_replay(self):
        self.assertEqual(self.consume()['status'], 'ok')
        path = next((self.root/'document-checkpoints').glob('*.json'))
        raw = path.read_text()
        record = json.loads(raw)
        record['payload']['unchanged'] = True
        path.write_text(json.dumps(record))
        self.cold_restart()
        self.unknown(self.consume(), committed=True)
        path.write_text('{torn')
        self.unknown(self.consume(), committed=True)

    def test_direct_submit_cannot_bypass_signature_or_selected_observation(self):
        with self.assertRaises(ValueError):
            self.submit(credential=None)
        for observation in (replace(self.observation(), data={'official': True}),
                replace(self.observation(), category='assignment'),
                replace(self.observation(), source_ref={'upload_id': True})):
            with self.assertRaises(ValueError):
                self.submit(observation=observation)
        self.assertEqual(self.counts(), (0, 0, 0, 0, 0))

    def test_existing_exact_source_returns_canonical_receipt_without_extra_ingest(self):
        receipt = self.store.ingest(self.envelope())
        result = self.consume()
        self.assertEqual(result['status'], 'ok', result)
        self.assertIs(result['data']['unchanged'], True)
        self.assertEqual(result['data']['receipts'], [receipt])
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_private_checkpoint_lock_contention_denies_without_ingest(self):
        cp = self.port._checkpoints()
        with cp.exclusive() as acquired:
            self.assertTrue(acquired)
            self.unknown(self.consume())

    def test_source_columns_and_blob_refs_mismatch_denied(self):
        self.assertEqual(self.consume()['status'], 'ok')
        for field, value in (('source', 'moodle'), ('source_event_id', 'other'),
                ('kind', 'message'), ('occurred_at', NOW), ('observed_at', 'invalid'),
                ('blob_refs_json', '["unexpected"]')):
            original = self.store.conn.execute('SELECT ' + field + ' FROM source_events').fetchone()[0]
            with self.subTest(field=field):
                with self.store.conn:
                    self.store.conn.execute('UPDATE source_events SET ' + field + '=?', (value,))
                self.unknown(self.consume(), committed=True)
                with self.store.conn:
                    self.store.conn.execute('UPDATE source_events SET ' + field + '=?', (original,))

    def test_checkpoint_unsafe_mode_or_symlink_denies_before_ingest(self):
        root = self.root/'document-checkpoints'
        root.mkdir(mode=0o700)
        root.chmod(0o755)
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()
        root.chmod(0o700)
        root.rmdir()
        root.symlink_to(self.root, target_is_directory=True)
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_expired_signature_unknown_before_ingest(self):
        self.signer.clock = lambda: 0
        self.unknown(self.consume())

    def test_submitting_crash_before_ipc_cold_replay_does_not_retry(self):
        original = self.port._save
        def crash(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'SUBMITTING':
                raise SimulatedCrash()
        with patch.object(self.port, '_save', side_effect=crash), \
                patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            with self.assertRaises(SimulatedCrash):
                self.consume()
            ingest.assert_not_called()
        self.cold_restart()
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            self.assertIsNone(self.last.receipt)
            ingest.assert_not_called()

    def test_ingest_cannot_rewrite_sealed_envelope_identity(self):
        original = self.client.ingest
        def rewrite(envelope):
            # Still a well-formed Core envelope, but not the signed intent.
            changed = c.make_envelope('manual', 'wrong-event', envelope['kind'],
                envelope['payload'], envelope['observed_at'])
            envelope.update(changed)
            return original(envelope)
        with patch.object(self.client, 'ingest', side_effect=rewrite):
            self.unknown(self.consume(), committed=True)
            self.assertIsNone(self.last.receipt)

    def test_frozen_port_result_shape_and_exact_true_required(self):
        malformed = [None, {'status': 'ok', 'data': None, 'gaps': []},
            {'status': 'ok', 'data': {'receipts': [], 'unchanged': False}, 'gaps': []},
            {'status': 'ok', 'data': {'receipts': [{}], 'unchanged': 1}, 'gaps': []},
            {'status': 'ok', 'data': {'receipts': [{}], 'unchanged': False}, 'gaps': ['unknown']}]
        for value in malformed:
            with self.subTest(value=value), patch.object(DocumentObservationPort,
                    'submit_document', return_value=value) as submit:
                self.unknown(self.consume())
                self.assertIsNone(self.last.receipt)
                self.assertEqual(submit.call_count, 1)
        with patch.object(DocumentObservationPort, 'check_document_import', return_value=1), \
                patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_partial_frozen_arguments_fail_without_mm_dispatch(self):
        for field in ('binding', 'event', 'credential', 'observed_at'):
            with self.subTest(field=field):
                self.mm.read_document.reset_mock()
                self.unknown(self.consume(**{field: None}))
                self.mm.read_document.assert_not_called()


class DocumentPortProcessingTests(_DocumentPortCase):
    """Real B05 guards and B10 selection; synthetic OCR output/issuer replies."""
    def setUp(self):
        super().setUp()
        from adapters.multimodal.production import ProcessingBrokerAuthority, ProcessingHostContext
        from adapters.multimodal.service import processing_binding
        from .test_document_consumer import capability, item
        material = replace(MATERIAL, mime='application/pdf', original_name='selected.pdf')
        evidence = item(material, evidence_kind='ocr', locator={'kind': 'page', 'page': 1})
        self.cap = capability(material, (evidence,), parser='pdf_ocr')
        self.selection = replace(self.selection, material_ref=material, evidence_items=(evidence,))
        self.binding['material_ref'] = material
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.new_port()
        self.context = ProcessingHostContext('owner', 'chat', 'secretary-school',
            'host', 'task', 'attempt')
        self.process_binding = processing_binding(self.context.to_dict(), material,
            'parse_document', {'material_ref': material.to_dict(), 'options': {}},
            'attempt', 'processing-epoch')
        envelope = dict(payload=dict(binding=deepcopy(self.process_binding),
            allowed_actions=['release'], consent=dict(kind='explicit_processing_approval',
                event_id='fixture-approval', action='parse_document')),
            credential={'synthetic': 'not-a-signature'})
        self.calls, self.process_active = [], True
        self.issuer_epoch, self.reply_error = 'processing-epoch', None
        self.transport = patch('adapters.secretary_school.broker.BrokerClient.call_sync',
            side_effect=self.reply)
        self.transport.start()
        self.addCleanup(self.transport.stop)
        self.processing = dc.DocumentProcessingInvocation(
            ProcessingBrokerAuthority('/synthetic/document-processing.sock'),
            envelope, self.context, 'processing-epoch')

    def reply(self, name, args, outer):
        self.assertEqual(outer, {})
        self.calls.append((name, deepcopy(args)))
        if self.reply_error is not None:
            raise self.reply_error
        if name == 'processing_begin':
            return dict(status='ok', data=dict(ticket='fixture-ticket',
                binding=deepcopy(args['binding']), allowed_actions=['release']))
        return dict(status='ok', data=dict(allowed=self.process_active and
            args['binding']['store_epoch'] == self.issuer_epoch))

    def test_b10_b05_consumer_port_store_canonical_readback(self):
        self.assertEqual(select_manual_evidence(self.selection, authority=self.authority).status, 'ok')
        with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            result = self.consume()
            self.assertEqual(result['status'], 'ok', result)
            self.assertEqual(self.last.status, 'ok')
            self.assertEqual(ingest.call_count, 1)
            env = ingest.call_args.args[0]
        self.assertEqual(self.port._read_receipt(env, result['data']['receipts'][0]),
            self.last.receipt)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))
        names = [name for name, _ in self.calls]
        self.assertEqual(names.count('processing_begin'), 1)
        self.assertEqual(names.count('processing_release'), 1)
        self.assertGreater(names.count('processing_check'), 5)
        self.assertTrue(all(args['binding'] == self.process_binding for _, args in self.calls))
        record = json.loads(next((self.root/'document-checkpoints').glob('*.json')).read_text())
        self.assertEqual(record['payload']['processing_binding'], self.process_binding)
        self.assertNotIn('fixture-ticket', json.dumps(record))
        self.assertNotIn('credential', json.dumps(record))

    def test_processing_and_b10_revoked_after_fsync_before_ingest(self):
        original = self.port._save
        for boundary in ('processing', 'selection'):
            self.event['event_id'] += '-fresh'
            self.consent.event = deepcopy(self.event)
            def save(cp, key, record):
                original(cp, key, record)
                if record['phase'] == 'SUBMITTING':
                    if boundary == 'processing':
                        self.process_active = False
                    else:
                        self.authority.active = False
            with self.subTest(boundary=boundary), patch.object(self.port, '_save', side_effect=save), \
                    patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
                self.unknown(self.consume())
                ingest.assert_not_called()
            self.process_active = self.authority.active = True

    def test_processing_epoch_changes_after_checkpoint_no_ingest(self):
        original = self.port._save
        def save(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'SUBMITTING':
                self.issuer_epoch = 'new-epoch'
        with patch.object(self.port, '_save', side_effect=save), \
                patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_b05_eof_at_effective_commit_boundary_unknown_no_receipt(self):
        original = self.port._save
        def save(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'SUBMITTING':
                self.reply_error = EOFError()
        with patch.object(self.port, '_save', side_effect=save), \
                patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_expiry_after_fsync_blocks_ingest(self):
        original = self.port._save
        def save(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'SUBMITTING':
                self.processing.port._lifetime._deadline = 0
        with patch.object(self.port, '_save', side_effect=save), \
                patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
            self.unknown(self.consume())
            ingest.assert_not_called()

    def test_processing_revoked_during_done_fsync_withholds_receipt(self):
        original = self.port._save
        def save(cp, key, record):
            original(cp, key, record)
            if record['phase'] == 'DONE':
                self.process_active = False
        with patch.object(self.port, '_save', side_effect=save):
            self.unknown(self.consume(), committed=True)

    def test_processing_principal_chat_profile_mismatch_denied_by_port(self):
        # Consumer already checks B10 owner/task. The host port also binds
        # signed event chat/profile to B05's complete immutable principal.
        for field in ('chat_id', 'profile_ref'):
            context = replace(self.context, **{field: 'other'})
            from adapters.multimodal.service import processing_binding
            binding = processing_binding(context.to_dict(), self.selection.material_ref,
                'parse_document', {'material_ref': self.selection.material_ref.to_dict(),
                    'options': {}}, 'attempt', 'processing-epoch')
            envelope = deepcopy(self.processing.envelope)
            envelope['payload']['binding'] = binding
            with self.subTest(field=field):
                self.processing = replace(self.processing, context=context, envelope=envelope)
                with patch.object(self.client, 'ingest', wraps=self.client.ingest) as ingest:
                    self.unknown(self.consume())
                    ingest.assert_not_called()

    def test_ocr_without_b05_cannot_use_unscoped_check_or_submit(self):
        with self.assertRaises(ValueError):
            self.port.check_document_import(self.selection, binding=self.binding,
                event=self.event, credential=self.credential())
        self.processing = None
        self.unknown(self.consume())

    def test_commit_crash_cold_replay_fresh_processing_no_second_ingest(self):
        def crash(env):
            self.store.ingest(env)
            raise SimulatedCrash()
        with patch.object(self.client, 'ingest', side_effect=crash):
            with self.assertRaises(SimulatedCrash):
                self.consume()
        processing = self.processing
        self.cold_restart()
        # Explicit test issuer re-establishes the current same binding; there
        # is no persisted grant/ticket and no automatic host grant renewal.
        from adapters.multimodal.production import ProcessingBrokerAuthority
        self.processing = replace(processing,
            port=ProcessingBrokerAuthority('/synthetic/document-processing.sock'))
        with patch.object(self.client, 'ingest', side_effect=AssertionError('must not retry')):
            self.assertEqual(self.consume()['status'], 'ok')
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))
        self.process_active = False
        self.unknown(self.consume(), committed=True)


if __name__ == '__main__':
    unittest.main()
