"""Host-only document observation commit/recovery port; no command registration.

selection_current(selection) is B10's bound check_manual callable.
consent_current(selection, *, binding, event) must return exactly True only for
the current import_student_document purpose and ALL host binding fields (including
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
from copy import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys

from adapters.google_sources.mail_processing import Checkpoints, digest, stage_key
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from assisthub_core import contracts as c
from assisthub_core.store import open_reader
from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.multimodal.service import ProcessingAuthority
from .document_consumer import (B10DocumentEvidencePort,
                                _gaps, _opaque, make_document_envelope)
from .identity import SchoolObjectRef
from .provider import SchoolObservation


_OPERATION = 'import_student_document'
_EVENT_FIELDS = frozenset(('sender', 'chat', 'profile', 'event_id', 'text'))
_SELECTION_FIELDS = ('owner', 'task', 'selector', 'epoch', 'selection_revision')
_BINDING_FIELDS = frozenset((*_SELECTION_FIELDS, 'chat', 'profile', 'operation',
                            'school_selector', 'school_ref', 'material_ref'))


def _json(value):
    if type(value) in (MaterialRef, EvidenceItem, SchoolObjectRef):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {key: _json(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(child) for child in value]
    return value


def _canonical(value):
    return c.canonical_json(_json(value))


def _selection_snapshot(selection):
    if type(selection) is not ManualSelection or type(selection.evidence_items) is not tuple:
        raise ValueError('document_typed_selection_required')
    return _canonical(vars(selection))


def _binding_snapshot(binding, event):
    if not isinstance(binding, Mapping) or set(binding) != _BINDING_FIELDS:
        raise ValueError('document_binding_required')
    if binding['operation'] != _OPERATION:
        raise ValueError('document_import_purpose_required')
    for name in (*_SELECTION_FIELDS, 'chat', 'profile', 'school_selector'):
        value = binding[name]
        if type(value) is not str or not value.strip() or value != value.strip():
            raise ValueError('document_binding_required')
    for name in ('school_selector', 'selector'):
        if re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', binding[name]) is None:
            raise ValueError('document_selector_invalid')
    ref, material = binding['school_ref'], binding['material_ref']
    if (type(ref) is not SchoolObjectRef or ref.term_ref is None or ref.cohort_ref is None
            or type(material) is not MaterialRef or material.kind != 'original'):
        raise ValueError('document_complete_scope_required')
    SchoolObjectRef.from_dict(ref.to_dict())
    material.validate()
    if not isinstance(event, Mapping) or any(event.get(key) != binding[field]
            for key, field in (('sender', 'owner'), ('chat', 'chat'), ('profile', 'profile'))):
        raise ValueError('document_principal_required')
    text = 'student input document ' + binding['school_selector'] + ' ' + binding['selector']
    if event.get('text') not in (text, '/' + text):
        raise ValueError('document_original_intent_required')
    return _canonical({'binding': binding, 'event': event})


def _private_open(value, *, directory=False, create=False):
    # Baseline B12 has no B11 _student_input_open. Keep the same descriptor walk
    # here until the single shared-file writer integrates host configuration.
    value = str(value)
    if not value.startswith('/') or any(p in ('.', '..') for p in value.split('/')):
        raise ValueError('document_checkpoint_path_invalid')
    path = Path(value)
    if sys.platform == 'darwin' and path.parts[1:2] in (('tmp',), ('var',)):
        alias = Path('/') / path.parts[1]
        info = alias.lstat()
        if stat.S_ISLNK(info.st_mode):
            expected = '/private/' + path.parts[1]
            if info.st_uid != 0 or os.readlink(alias) not in (expected, expected.lstrip('/')):
                raise ValueError('document_checkpoint_path_invalid')
            path = Path(expected).joinpath(*path.parts[2:])
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid not in (0, os.geteuid()) or (info.st_mode & 0o022 and
                    not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)):
                raise ValueError('document_checkpoint_path_invalid')
        if len(path.parts) < 2:
            raise ValueError('document_checkpoint_path_invalid')
        if create:
            try:
                os.mkdir(path.name, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if directory:
            flags |= os.O_DIRECTORY
        leaf = os.open(path.name, flags, dir_fd=fd)
        try:
            info = os.fstat(leaf)
            regular = stat.S_ISDIR if directory else stat.S_ISREG
            if (not regular(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)):
                raise ValueError('document_checkpoint_path_invalid')
        except BaseException:
            os.close(leaf)
            raise
        return path, leaf
    finally:
        os.close(fd)


class _SelectionAuthority:
    def __init__(self, current):
        self.check_manual = current


class DocumentObservationPort:
    def __init__(self, store, *, verifier, client, checkpoint_dir,
                 selection_current, consent_current):
        if not callable(selection_current) or not callable(consent_current):
            raise ValueError('document_current_authority_required')
        if not Path(checkpoint_dir).is_absolute():
            raise ValueError('document_checkpoint_directory_required')
        self.store, self.verifier, self.client = store, verifier, client
        self.checkpoint_dir = str(checkpoint_dir)
        self.selection_current, self.consent_current = selection_current, consent_current
        self._publication = None

    def for_publication(self, *, observation, gaps, release_ref, evidence_ref):
        """One-call host scope; never persist/cache these authority handles.

        Consumer supplies its actual B10 handle and B05 ProcessingAuthority for
        PDF OCR. A separate scoped port avoids mutating an ambient/root port.
        Frozen ING-D006 check/submit signatures stay unchanged.
        """
        if type(evidence_ref) is not B10DocumentEvidencePort:
            raise ValueError('document_b10_handle_required')
        _opaque(release_ref)
        scoped = copy(self)
        scoped._publication = (observation, _canonical(observation.to_dict()),
                               _gaps(gaps), release_ref, evidence_ref)
        return scoped

    def _publication_current(self, selection, binding):
        if self._publication is None:
            if any(e.evidence_kind == 'ocr' for e in selection.evidence_items):
                raise ValueError('document_processing_authority_required')
            return
        observation, snapshot, gaps, release, evidence = self._publication
        if (type(observation) is not SchoolObservation
                or _canonical(observation.to_dict()) != snapshot
                or _selection_snapshot(evidence.selection) != _selection_snapshot(selection)
                or _canonical(observation.ref) != _canonical(binding['school_ref'])
                or _canonical(observation.material_refs) != _canonical((selection.material_ref,))
                or _canonical(observation.evidence_items) != _canonical(selection.evidence_items)
                or set(observation.data) != {'consumer_version', 'official',
                    'official_compliance', 'coverage', 'parser'}):
            raise ValueError('document_observation_binding_mismatch')
        # This also validates category, source, original revision and consumer
        # identity. Keep B12's content-bound event key, never generic School ID.
        make_document_envelope(observation, gaps, selection.material_ref.fetched_at)
        needs_processing = any(e.evidence_kind == 'ocr' for e in selection.evidence_items)
        if needs_processing or type(release) is ProcessingAuthority:
            if (selection.material_ref.mime.split(';')[0].strip().lower() != 'application/pdf'
                    or type(release) is not ProcessingAuthority):
                raise ValueError('document_pdf_processing_required')
            process = release.binding
            if (process['operation'] != 'parse_document'
                    or _canonical(process['material_ref']) != _canonical(selection.material_ref)
                    or any(process['principal'][k] != binding[k]
                           for k in ('owner', 'chat', 'profile', 'task'))):
                raise ValueError('document_processing_binding_mismatch')
            # Real B05 lifetime/ticket/epoch/current issuer check; no generic read
            # grant, release retry, new grant, or serialized authority fallback.
            release.check('release')

    def _validate(self, selection, binding, event, credential):
        snapshot = _binding_snapshot(binding, event)
        selected_snapshot = _selection_snapshot(selection)
        if (not isinstance(event, Mapping) or set(event) != _EVENT_FIELDS or any(
                type(event[k]) is not str or not event[k].strip() for k in _EVENT_FIELDS)):
            raise ValueError('document_event_required')
        args = dict(school_selector=binding['school_selector'], selector=binding['selector'])
        verified = self.verifier.verify(credential, _OPERATION, args, consume=False)
        if _canonical(verified) != _canonical(event):
            raise ValueError('document_signed_intent_mismatch')
        selected = select_manual_evidence(selection,
            authority=_SelectionAuthority(self.selection_current))
        if selected.status != 'ok':
            raise ValueError('document_selection_not_current')
        data = selected.data
        if (any(_canonical(data[k]) != _canonical(binding[k])
                for k in (*_SELECTION_FIELDS, 'material_ref'))
                or data['official'] is not False or data['official_compliance'] is not False):
            raise ValueError('document_selection_binding_mismatch')
        self._publication_current(selection, binding)
        if self.consent_current(selection, binding=binding, event=event) is not True:
            raise ValueError('document_import_not_current')
        if (_binding_snapshot(binding, event) != snapshot
                or _selection_snapshot(selection) != selected_snapshot):
            raise ValueError('document_authority_binding_changed')
        return selected

    def check_document_import(self, selection, *, binding, event, credential):
        self._validate(selection, binding, event, credential)
        return True

    @staticmethod
    def _selection(observation, binding):
        if (type(observation) is not SchoolObservation
                or type(observation.material_refs) is not tuple
                or len(observation.material_refs) != 1):
            raise ValueError('document_observation_required')
        return ManualSelection(**{key: binding[key] for key in
            ('owner', 'task', 'selector', 'epoch', 'selection_revision')},
            operation='select_manual', material_ref=observation.material_refs[0],
            evidence_items=observation.evidence_items, evidence_status='ok')

    def _checkpoints(self):
        # Match B11's descriptor/NOFOLLOW/private-mode checks. Reuse the atomic
        # write+file fsync+replace+directory fsync helper without changing it.
        root, fd = _private_open(self.checkpoint_dir, directory=True, create=True)
        os.close(fd)
        fd = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        for path in root.iterdir():
            _, fd = _private_open(str(path))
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
                raise ValueError('document_checkpoint_invalid')
            return None
        record = row['payload']
        if (set(record) != set(intent) | {'phase', 'receipt', 'unchanged', 'seal'}
                or not isinstance(record['seal'], str)
                or not hmac.compare_digest(record['seal'], self._seal(record))
                or record['phase'] not in ('PREPARED', 'SUBMITTING', 'DONE')
                or type(record['unchanged']) is not bool):
            raise ValueError('document_checkpoint_invalid')
        for field in intent:
            left, right = record[field], intent[field]
            if field == 'envelope':
                # Keep the first attempt's timestamp on a re-signed cold replay.
                left = {k: v for k, v in left.items() if k != 'observed_at'}
                right = {k: v for k, v in right.items() if k != 'observed_at'}
            if _canonical(left) != _canonical(right):
                raise ValueError('document_original_intent_conflict')
        c.validate_envelope(record['envelope'])
        if record['phase'] == 'DONE' and record['receipt'] is None:
            raise ValueError('document_checkpoint_invalid')
        return record

    def _read_receipt(self, envelope, receipt=None):
        """Read actual receipt/source rows; never trust an IPC/checkpoint alone."""
        c.validate_envelope(envelope)
        if receipt is not None:
            c.validate_receipt(receipt)
            if (receipt['receipt_id'] is None or receipt['status'] not in c.SPOOL_RELEASABLE
                    or receipt['idempotency_key'] != envelope['idempotency_key']
                    or receipt['content_hash'] != envelope['content_hash']
                    or receipt['detail'] is not None):
                raise ValueError('document_receipt_mismatch')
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
                raise ValueError('document_receipt_missing')
            canonical = dict(receipt_id=row['receipt_id'], idempotency_key=row['receipt_key'],
                content_hash=row['receipt_hash'], status=row['receipt_status'],
                recorded_at=row['receipt_at'], detail=None)
            c.validate_receipt(canonical)
            if (canonical['status'] not in c.SPOOL_RELEASABLE
                    or canonical['idempotency_key'] != envelope['idempotency_key']
                    or canonical['content_hash'] != envelope['content_hash']
                    or (receipt is not None and _canonical(canonical) != _canonical(receipt))
                    or any(row[k] != envelope[k] for k in
                        ('source', 'source_event_id', 'kind', 'idempotency_key',
                         'content_hash', 'occurred_at'))
                    or not c._is_aware_iso(row['observed_at'])
                    or not c._is_aware_iso(row['ingested_at'])
                    or c.canonical_json(json.loads(row['payload_json'])) != c.canonical_json(envelope['payload'])
                    or c.content_hash(json.loads(row['payload_json'])) != row['content_hash']
                    or c.canonical_json(json.loads(row['blob_refs_json'])) != c.canonical_json(envelope['blob_refs'])):
                raise ValueError('document_canonical_readback_mismatch')
            return canonical

    def submit_document(self, observation, *, binding, event, credential, observed_at):
        selection = self._selection(observation, binding)
        self._validate(selection, binding, event, credential)
        if self._publication is None or _canonical(observation.to_dict()) != self._publication[1]:
            raise ValueError('document_publication_scope_required')
        envelope = make_document_envelope(observation, self._publication[2], observed_at)
        release = self._publication[3]
        intent = _json(dict(version=1, db=str(Path(self.store.db_path).resolve()),
            event=event, binding=binding, selection=vars(selection), envelope=envelope,
            processing_binding=release.binding if type(release) is ProcessingAuthority else None))
        # Canonical JSON creates a private immutable-intent snapshot. Credentials
        # are deliberately absent; every replay needs a fresh valid signature.
        intent = json.loads(c.canonical_json(intent))
        cp, key = self._checkpoints(), self._key(event)
        with cp.exclusive() as acquired:
            if not acquired:
                raise ValueError('document_host_busy')
            record = self._load(cp, key, intent)
            if record is None:
                receipt = self._read_receipt(envelope)
                record = dict(intent, phase='PREPARED', receipt=receipt,
                    unchanged=receipt is not None)
                self._save(cp, key, record)  # durable original intent BEFORE IPC
            envelope = record['envelope']
            original_envelope = c.canonical_json(envelope)

            def fresh():
                self._validate(selection, binding, event, credential)
                if (c.canonical_json(envelope) != original_envelope
                        or _canonical(observation.to_dict()) != _canonical(envelope['payload']['school_observation'])
                        or _canonical(_json(binding)) != _canonical(record['binding'])
                        or _canonical(event) != _canonical(record['event'])
                        or _canonical(release.binding if type(release) is ProcessingAuthority else None)
                            != _canonical(record['processing_binding'])):
                    raise ValueError('document_original_intent_conflict')

            if record['receipt'] is not None:
                receipt = self._read_receipt(envelope, record['receipt'])
            elif record['phase'] == 'SUBMITTING':
                # An uncertain prior send is never sent again, even if no row
                # is visible yet. Reconcile a committed canonical receipt only.
                receipt = self._read_receipt(envelope)
                if receipt is None:
                    raise ValueError('document_commit_unconfirmed')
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
                        raise ValueError('document_receipt_required')
                    receipt = self._read_receipt(envelope, receipt)
                    record['unchanged'] = receipt['status'] == 'duplicate'
            fresh()  # no cached authority may release a recovered receipt
            record.update(phase='DONE', receipt=receipt)
            self._save(cp, key, record)
            fresh()  # checkpoint fsync may have waited while consent changed
            return dict(status='ok', data=dict(receipts=[receipt],
                unchanged=record['unchanged']), gaps=[])
