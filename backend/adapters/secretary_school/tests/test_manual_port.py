"""Real B10/consumer/port/signatures/Store/readback and durable cold recovery.

CurrentManualAuthority and ConsentBoundary are authorization fixtures only:
no real Core consent/epoch transport, atomic revocation, broker, plugin or
socket IPC is claimed. InProcessClient delegates to actual Store.ingest.
"""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from adapters.capability_contracts import EvidenceItem
from adapters.link_intake.retention import HostBinding
from adapters.secretary_school.manual_consumer import ManualSchoolConsumer, _canonical
from adapters.secretary_school.manual_port import ManualObservationPort
from adapters.secretary_school.manual_provider import ManualProvider
from adapters.secretary_school.tests.test_manual_consumer import inputs, NOW
from adapters.secretary_school.tests.test_student_ics_input import InProcessClient
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.share_intake.document_deriver import NativeDocumentDeriver
from adapters.share_intake.manual_selection import select_manual_evidence
from adapters.tests.test_share_manual_selection import CurrentManualAuthority
from assisthub_core import contracts as c
from assisthub_core.store import Store, open_reader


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
                or binding['operation'] != 'import_student_manual'
                or _canonical(vars(selection)) != self.selection
                or _canonical(binding) != self.binding
                or _canonical(event) != _canonical(self.event)):
            return False
        return self.answer


class ManualPortTests(unittest.TestCase):
    def setUp(self):
        self.selection, self.binding, self.event = inputs()
        self.tmp = tempfile.TemporaryDirectory(prefix='b11-port-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.root.chmod(0o700)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        self.signer = TurnSigner(b'b' * 32, owner='owner', chat='chat')
        self.verifier = TurnVerifier(b'b' * 32, owner='owner', chat='chat')
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.client = InProcessClient(self.store)
        self.new_port()

    def new_port(self):
        self.port = ManualObservationPort(self.store, verifier=self.verifier,
            client=self.client, checkpoint_dir=self.root/'manual-checkpoints',
            selection_current=self.authority.check_manual, consent_current=self.consent)
        self.consumer = ManualSchoolConsumer(self.port, selection_authority=self.authority)

    def credential(self, *, event=None, args=None, operation='import_student_manual'):
        return self.signer.issue(event or self.event, operation, args or dict(
            school_selector=self.binding['school_selector'], selector=self.binding['selector']))

    def consume(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event,
            credential=self.credential(), observed_at=NOW)
        arguments.update(kwargs)
        return self.consumer.consume(self.selection, **arguments)

    def check(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event, credential=self.credential())
        arguments.update(kwargs)
        return self.port.check_manual_import(self.selection, **arguments)

    def observation(self):
        return ManualProvider(self.binding['school_ref'], self.selection.material_ref,
            self.selection.evidence_items).read_material().observations[0]

    def submit(self, **kwargs):
        arguments = dict(binding=self.binding, event=self.event,
            credential=self.credential(), observed_at=NOW)
        observation = kwargs.pop('observation', self.observation())
        arguments.update(kwargs)
        return self.port.submit_manual(observation, **arguments)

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

    def test_b10_consumer_port_real_store_and_canonical_receipt(self):
        self.assertEqual(select_manual_evidence(self.selection, authority=self.authority).status, 'ok')
        self.assertIs(self.check(), True)
        result = self.consume()
        self.assertEqual(result['status'], 'ok', result)
        self.assertIs(result['data']['unchanged'], False)
        receipt = result['data']['receipts'][0]
        self.assertEqual(receipt['status'], 'accepted')
        envelope = self.observation().to_envelope('manual', NOW)
        self.assertEqual(self.port._read_receipt(envelope, receipt), receipt)
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))
        with closing(open_reader(self.store.db_path)) as reader:
            payload = json.loads(reader.execute('SELECT payload_json FROM source_events').fetchone()[0])
        self.assertEqual(payload['school_observation']['data'],
            dict(official=False, official_compliance=False))
        self.assertEqual(payload['school_observation']['evidence_items'][0]['excerpt'],
            self.selection.evidence_items[0].excerpt)
        cp = next((self.root/'manual-checkpoints').glob('*.json'))
        self.assertEqual(cp.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('credential', cp.read_text())

    def test_real_native_document_derivation_b10_consumer_port_store(self):
        import hashlib
        raw = b'Actual selected paragraph.\n\nSecond paragraph.'
        sha = hashlib.sha256(raw).hexdigest()
        material = replace(self.selection.material_ref, mime='text/plain',
            sha256=sha, blob_ref=sha, original_name='selected.txt', locators=(),
            source_ref={'upload_id': 1, 'access': 'public'})
        originals = self.root/'originals'
        originals.mkdir(mode=0o700)
        (originals/sha).write_bytes(raw)
        host = HostBinding('owner', 'task', 'selected')
        derived = NativeDocumentDeriver(originals, host, 'chat').derive(material,
            ('document',), opaque_ref='fixture-original', binding=host, authorize=lambda: True)
        self.assertEqual(derived.status, 'ok')
        self.selection = replace(self.selection, material_ref=material,
            evidence_items=tuple(EvidenceItem.from_dict(x) for x in derived.to_dict()['data']['items']))
        self.binding['material_ref'] = material
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.new_port()
        self.assertEqual(self.consume()['status'], 'ok')
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_wrong_signature_operation_and_signed_arguments(self):
        wrong_key = TurnSigner(b'x'*32, owner='owner', chat='chat')
        args = dict(school_selector='school', selector='selected')
        credentials = [wrong_key.issue(self.event, 'import_student_manual', args),
            self.credential(operation='select_manual'),
            self.credential(args=dict(args, selector='other')),
            self.credential(args=dict(args, school_selector='other')), None]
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
            with self.subTest(selection=selection.epoch):
                self.assertIs(self.port.check_manual_import(selection, binding=self.binding,
                    event=self.event, credential=self.credential()), False)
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
        receipt = self.store.ingest(self.observation().to_envelope('manual', NOW))
        for field, value in (('content_hash', 'sha256:'+'b'*64),
                ('idempotency_key', 'manual:other'), ('receipt_id', 'invented'),
                ('status', 'duplicate'), ('recorded_at', '2020-01-01T00:00:00Z')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.port._read_receipt(self.observation().to_envelope('manual', NOW),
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
from adapters.secretary_school.tests.test_manual_port import (
    inputs, NOW, CurrentManualAuthority, ConsentBoundary, InProcessClient,
    TurnSigner, TurnVerifier, ManualObservationPort, ManualSchoolConsumer, Store)
root = Path(sys.argv[1])
selection, binding, event = inputs()
store = Store(root/'core.db', root/'blobs')
client = InProcessClient(store)
def crash(envelope):
    store.ingest(envelope)
    os._exit(71)
client.ingest = crash
authority = CurrentManualAuthority(selection)
port = ManualObservationPort(store, verifier=TurnVerifier(b'b'*32, owner='owner', chat='chat'),
    client=client, checkpoint_dir=root/'manual-checkpoints',
    selection_current=authority.check_manual,
    consent_current=ConsentBoundary(selection, binding, event))
credential = TurnSigner(b'b'*32, owner='owner', chat='chat').issue(event,
    'import_student_manual', dict(school_selector='school', selector='selected'))
ManualSchoolConsumer(port, selection_authority=authority).consume(selection,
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
        self.event['text'] = 'student input manual school new-selection'
        self.authority = CurrentManualAuthority(self.selection)
        self.consent = ConsentBoundary(self.selection, self.binding, self.event)
        self.new_port()
        self.assertIs(self.check(), True)  # NEW signature + current consent
        self.unknown(self.consume(), committed=True)  # original event is sealed

    def test_checkpoint_corruption_and_tampering_deny_cold_replay(self):
        self.assertEqual(self.consume()['status'], 'ok')
        path = next((self.root/'manual-checkpoints').glob('*.json'))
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
        receipt = self.store.ingest(self.observation().to_envelope('manual', NOW))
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


if __name__ == '__main__':
    unittest.main()
