"""Host-only manual observation commit/recovery port; no command registration.

selection_current(selection) is B10's bound check_manual callable.
consent_current(selection, *, binding, event) must return exactly True only for
the current import_student_manual purpose and ALL host binding fields (including
School ref), epoch, revision, selected evidence and connection/revocation state.
Neither callback issues/renews a grant. A generic material-read grant is invalid.

Use one stable private checkpoint_dir per Core DB/producer, retained with its DB
and signing key across restarts/reconfiguration. The lock serializes this
producer, not arbitrary external writers. Sealed checkpoints preserve intent,
not authority. PREPARED can proceed once; SUBMITTING can only reconcile existing
canonical receipts, never retry an uncertain IPC. A crash before the IPC after
SUBMITTING was fsynced therefore needs operator reconciliation.

Fresh callback checks bracket submission/release but cannot make external
revocation atomic with Core.ingest. Real consent/transaction integration and
socket/command/plugin registration remain separate acceptance gates.
"""
from collections.abc import Mapping
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path

from adapters.google_sources.mail_processing import Checkpoints, digest, stage_key
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from assisthub_core import contracts as c
from assisthub_core.store import open_reader
from .manual_consumer import (_binding_snapshot, _canonical, _json, _observation,
                              _selection_snapshot)
from .provider import SchoolObservation


_OPERATION = 'import_student_manual'
_EVENT_FIELDS = frozenset(('sender', 'chat', 'profile', 'event_id', 'text'))


class _SelectionAuthority:
    def __init__(self, current):
        self.check_manual = current


class ManualObservationPort:
    def __init__(self, store, *, verifier, client, checkpoint_dir,
                 selection_current, consent_current):
        if not callable(selection_current) or not callable(consent_current):
            raise ValueError('manual_current_authority_required')
        if not Path(checkpoint_dir).is_absolute():
            raise ValueError('manual_checkpoint_directory_required')
        self.store, self.verifier, self.client = store, verifier, client
        self.checkpoint_dir = str(checkpoint_dir)
        self.selection_current, self.consent_current = selection_current, consent_current

    def _validate(self, selection, binding, event, credential):
        snapshot = _binding_snapshot(binding, event)
        selected_snapshot = _selection_snapshot(selection)
        if (not isinstance(event, Mapping) or set(event) != _EVENT_FIELDS or any(
                type(event[k]) is not str or not event[k].strip() for k in _EVENT_FIELDS)):
            raise ValueError('manual_event_required')
        args = dict(school_selector=binding['school_selector'], selector=binding['selector'])
        verified = self.verifier.verify(credential, _OPERATION, args, consume=False)
        if _canonical(verified) != _canonical(event):
            raise ValueError('manual_signed_intent_mismatch')
        selected = select_manual_evidence(selection,
            authority=_SelectionAuthority(self.selection_current))
        if selected.status != 'ok':
            raise ValueError('manual_selection_not_current')
        observation = _observation(selected, selection, binding)
        if self.consent_current(selection, binding=binding, event=event) is not True:
            raise ValueError('manual_import_not_current')
        if (_binding_snapshot(binding, event) != snapshot
                or _selection_snapshot(selection) != selected_snapshot):
            raise ValueError('manual_authority_binding_changed')
        return observation

    def check_manual_import(self, selection, *, binding, event, credential):
        try:
            self._validate(selection, binding, event, credential)
            return True
        except Exception:
            return False

    @staticmethod
    def _selection(observation, binding):
        if (type(observation) is not SchoolObservation
                or type(observation.material_refs) is not tuple
                or len(observation.material_refs) != 1):
            raise ValueError('manual_observation_required')
        return ManualSelection(**{key: binding[key] for key in
            ('owner', 'task', 'selector', 'epoch', 'selection_revision')},
            operation='select_manual', material_ref=observation.material_refs[0],
            evidence_items=observation.evidence_items, evidence_status='ok')

    def _checkpoints(self):
        # Reuse B07's descriptor/NOFOLLOW/private-mode checks and atomic
        # write+file fsync+replace+directory fsync helper, without changing it.
        from .core_runtime import _student_input_open
        root, fd = _student_input_open(self.checkpoint_dir, directory=True, create=True)
        os.close(fd)
        fd = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        for path in root.iterdir():
            _, fd = _student_input_open(str(path))
            os.close(fd)
        return Checkpoints(root)

    @staticmethod
    def _key(event):
        # Selector/text/School changes must hit the SAME original-event slot.
        return stage_key(digest({key: event[key] for key in
            ('sender', 'chat', 'profile', 'event_id')}), 'verified',
            operation=_OPERATION, version=1)

    def _seal(self, record):
        return hmac.new(self.verifier.key,
            c.canonical_json({k: v for k, v in record.items() if k != 'seal'}).encode(),
            hashlib.sha256).hexdigest()

    def _save(self, cp, key, record):
        record['seal'] = self._seal(record)
        cp.save_stage(key, 'verified', record)

    def _load(self, cp, key, intent):
        row = cp.load_stage(key)
        if row is None:
            if cp._path(key).exists():
                raise ValueError('manual_checkpoint_invalid')
            return None
        record = row['payload']
        if (set(record) != set(intent) | {'phase', 'receipt', 'unchanged', 'seal'}
                or not isinstance(record['seal'], str)
                or not hmac.compare_digest(record['seal'], self._seal(record))
                or record['phase'] not in ('PREPARED', 'SUBMITTING', 'DONE')
                or type(record['unchanged']) is not bool):
            raise ValueError('manual_checkpoint_invalid')
        for field in intent:
            left, right = record[field], intent[field]
            if field == 'envelope':
                # Keep the first attempt's timestamp on a re-signed cold replay.
                left = {k: v for k, v in left.items() if k != 'observed_at'}
                right = {k: v for k, v in right.items() if k != 'observed_at'}
            if _canonical(left) != _canonical(right):
                raise ValueError('manual_original_intent_conflict')
        c.validate_envelope(record['envelope'])
        if record['phase'] == 'DONE' and record['receipt'] is None:
            raise ValueError('manual_checkpoint_invalid')
        return record

    def _read_receipt(self, envelope, receipt=None):
        """Read actual receipt/source rows; never trust an IPC/checkpoint alone."""
        if receipt is not None:
            c.validate_receipt(receipt)
            if (receipt['receipt_id'] is None or receipt['status'] not in c.SPOOL_RELEASABLE
                    or receipt['idempotency_key'] != envelope['idempotency_key']
                    or receipt['content_hash'] != envelope['content_hash']
                    or receipt['detail'] is not None):
                raise ValueError('manual_receipt_mismatch')
        with closing(open_reader(self.store.db_path)) as reader:
            reader.execute('BEGIN')
            query = ('SELECT e.*, r.receipt_id, r.idempotency_key AS receipt_key, '
                'r.content_hash AS receipt_hash, r.status AS receipt_status, '
                'r.recorded_at AS receipt_at FROM receipts r JOIN source_events e '
                'ON e.id=r.event_id WHERE ')
            if receipt is None:
                row = reader.execute(query + 'e.idempotency_key=? AND e.content_hash=? '
                    'ORDER BY r.recorded_at, r.receipt_id LIMIT 1',
                    (envelope['idempotency_key'], envelope['content_hash'])).fetchone()
                if row is None:
                    return None
            else:
                row = reader.execute(query + 'r.receipt_id=?', (receipt['receipt_id'],)).fetchone()
            if row is None:
                raise ValueError('manual_receipt_missing')
            canonical = dict(receipt_id=row['receipt_id'], idempotency_key=row['receipt_key'],
                content_hash=row['receipt_hash'], status=row['receipt_status'],
                recorded_at=row['receipt_at'], detail=None)
            c.validate_receipt(canonical)
            if (canonical['status'] not in c.SPOOL_RELEASABLE
                    or canonical['idempotency_key'] != envelope['idempotency_key']
                    or canonical['content_hash'] != envelope['content_hash']
                    or (receipt is not None and _canonical(canonical) != _canonical(receipt))
                    or any(row[k] != envelope[k] for k in
                        ('source', 'source_event_id', 'kind', 'idempotency_key', 'content_hash'))
                    or c.canonical_json(json.loads(row['payload_json'])) != c.canonical_json(envelope['payload'])
                    or c.content_hash(json.loads(row['payload_json'])) != row['content_hash']
                    or c.canonical_json(json.loads(row['blob_refs_json'])) != c.canonical_json(envelope['blob_refs'])):
                raise ValueError('manual_canonical_readback_mismatch')
            return canonical

    def submit_manual(self, observation, *, binding, event, credential, observed_at):
        selection = self._selection(observation, binding)
        expected = self._validate(selection, binding, event, credential)
        if _canonical(expected.to_dict()) != _canonical(observation.to_dict()):
            raise ValueError('manual_observation_binding_mismatch')
        envelope = observation.to_envelope('manual', observed_at)
        intent = _json(dict(version=1, db=str(Path(self.store.db_path).resolve()),
            event=event, binding=binding, selection=vars(selection), envelope=envelope))
        # Canonical JSON creates a private immutable-intent snapshot. Credentials
        # are deliberately absent; every replay needs a fresh valid signature.
        intent = json.loads(c.canonical_json(intent))
        cp, key = self._checkpoints(), self._key(event)
        with cp.exclusive() as acquired:
            if not acquired:
                raise ValueError('manual_host_busy')
            record = self._load(cp, key, intent)
            if record is None:
                receipt = self._read_receipt(envelope)
                record = dict(intent, phase='PREPARED', receipt=receipt,
                    unchanged=receipt is not None)
                self._save(cp, key, record)  # durable original intent BEFORE IPC
            envelope = record['envelope']

            def fresh():
                current = self._validate(selection, binding, event, credential)
                if (_canonical(current.to_dict()) != _canonical(envelope['payload']['school_observation'])
                        or _canonical(_json(binding)) != _canonical(record['binding'])
                        or _canonical(event) != _canonical(record['event'])):
                    raise ValueError('manual_original_intent_conflict')

            if record['receipt'] is not None:
                receipt = self._read_receipt(envelope, record['receipt'])
            elif record['phase'] == 'SUBMITTING':
                # An uncertain prior send is never sent again, even if no row
                # is visible yet. Reconcile a committed canonical receipt only.
                receipt = self._read_receipt(envelope)
                if receipt is None:
                    raise ValueError('manual_commit_unconfirmed')
            else:
                # A different event may already have ingested the exact source.
                receipt = self._read_receipt(envelope)
                if receipt is not None:
                    record['unchanged'] = True
                else:
                    record['phase'] = 'SUBMITTING'
                    self._save(cp, key, record)
                    fresh()  # effective submission boundary, AFTER fsync/waits
                    receipt = self.client.ingest(envelope)  # exactly one attempt
                    if not isinstance(receipt, dict):
                        raise ValueError('manual_receipt_required')
                    receipt = self._read_receipt(envelope, receipt)
                    record['unchanged'] = receipt['status'] == 'duplicate'
            fresh()  # no cached authority may release a recovered receipt
            record.update(phase='DONE', receipt=receipt)
            self._save(cp, key, record)
            fresh()  # checkpoint fsync may have waited while consent changed
            return dict(status='ok', data=dict(receipts=[receipt],
                unchanged=record['unchanged']), gaps=[])
