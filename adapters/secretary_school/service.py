"""Bounded worker orchestration. No SQLite, network or provider implementation.

Integration supplies a canonical Core transport and the P2 runner (Luna via
OpenRouter). P4/local upload supplies artifacts through the Core host-only port.
Statuses deliberately follow the user's P5 contract: ok/partial/unknown/failed;
the P2 integration shim must map its native statuses without promoting unknown.
"""
from dataclasses import dataclass
from typing import Any, Protocol

from assisthub_core.core_protocol import CoreError
from assisthub_core.learning.contracts import LearningError, require
from .notes import book_note_schema, check_note, note_failure_codes

_STUDENT_ICS_MAX_OBSERVATIONS = 1000
_STUDENT_ICS_MAX_ENVELOPE_BYTES = 4 * 1024 * 1024


class CorePort(Protocol):
    def call(self, operation: str, args: dict) -> dict: ...


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: str
    policy_role: str
    input_payload: dict
    source_refs: list
    output_schema: dict
    budget: dict


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: str
    payload: Any
    sources: list
    unknowns: list
    errors: list
    usage_refs: list


class ExecutionPort(Protocol):
    async def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class ResourcePort(Protocol):
    """P4 integration: only host-bound uploads, never arbitrary model file paths."""
    def resolve_uploaded_book(self, trusted_event: object) -> object: ...


class StudentPackService:
    """Host-assembled Student reader and optional trusted interpretation port.

    Kept separate from the existing SchoolService learning workflow. No new
    model tools or broker/auth bypass: Moodle uses its current bound read port;
    deadline application requires an independently configured S2 host port.
    """
    def __init__(self, provider, *, interpretation_port=None, host_owner_ref='legacy',
                 host_scope='shared', request_key_factory=None):
        from assisthub_core.contracts import validate_host_binding
        validate_host_binding(host_owner_ref,host_scope)
        self.provider, self.interpretation_port = provider, interpretation_port
        self.owner_ref,self.scope=host_owner_ref,host_scope
        self.request_key_factory=request_key_factory

    def read(self, category, course_ref=None):
        methods={'courses':'read_courses','assignments':'read_assignments',
                 'deadlines':'read_deadlines','timetable':'read_timetable','attendance':'read_attendance'}
        if category not in methods: raise ValueError('unsupported_student_read')
        if category=='courses':
            if course_ref is not None: raise ValueError('course_catalog_filter_not_supported')
            return self.provider.read_courses()
        return getattr(self.provider,methods[category])(course_ref)

    def prepare_deadline(self,target,evidence):
        """Host supplies actual readbacks/mapping; key and binding are host-only."""
        from .deadline_mapping import build_deadline_candidate
        if self.request_key_factory is not None:
            return build_deadline_candidate(target,evidence,request_key=self.request_key_factory(),
                                             owner_ref=self.owner_ref,scope=self.scope)
        from .core_port import student_deadline_request_key
        candidate = build_deadline_candidate(target,evidence,request_key='student-deadline:selection',
                                             owner_ref=self.owner_ref,scope=self.scope)
        if candidate.proposal is None: return candidate
        key = student_deadline_request_key(self.owner_ref,self.scope,list(candidate.evidence_refs),target.task_id)
        return build_deadline_candidate(target,evidence,request_key=key,owner_ref=self.owner_ref,scope=self.scope)

    def submit_deadline(self, candidate):
        from .deadline_mapping import DeadlineCandidate
        if not isinstance(candidate,DeadlineCandidate): raise ValueError('deadline_candidate_required')
        if candidate.unresolved or candidate.proposal is None:
            return {'applied':False,'reason':'unresolved' if candidate.unresolved else 'unchanged'}
        if self.interpretation_port is None:
            return {'applied':False,'reason':'student_interpretation_unconfigured'}
        # This callable is a host-only consumer. It is absent from School MCP
        # and CoreMCP. S owns source authority/CAS/replay and atomic apply.
        from assisthub_core.contracts import validate_interpretation_proposal
        return self.interpretation_port.submit(validate_interpretation_proposal(candidate.proposal))


class StudentInputConsumer:
    """Signed host-selected ICS observations through the existing Core socket.

    Single configured producer, existing checkpoint lock, no cross-producer CAS
    or batch transaction. Core owns every durable source version and receipt.
    """
    def __init__(self, store, *, bindings_loader, verifier, client):
        self.store,self.bindings_loader,self.verifier,self.client=store,bindings_loader,verifier,client

    @staticmethod
    def _result(status, items=(), *, gaps=()):
        if status in ('failed','unavailable'):
            return {'status':status,'data':None,'gaps':list(gaps)}
        return {'status':status,'data':{
            'receipts':[x['receipt'] for x in items if x['receipt'] is not None],
            'unchanged':sum(x['disposition']=='unchanged' for x in items),
            'stale':sum(x['disposition']=='stale' for x in items)},'gaps':list(gaps)}

    def _binding(self, args, event, expected=None):
        from .core_runtime import _read_student_input_file
        bindings=self.bindings_loader()
        binding=bindings.get(args['input_selector'])
        if binding is None or binding['principal']!={k:event[k] for k in ('sender','chat','profile')}:
            raise ValueError('student_input_denied')
        if expected is not None and binding!=expected:raise ValueError('student_input_denied')
        _read_student_input_file(binding['file'],read=False)
        return binding

    @staticmethod
    def _checkpoints(binding):
        import os
        from .core_runtime import _student_input_open
        from adapters.google_sources.mail_processing import Checkpoints
        root,fd=_student_input_open(binding['checkpoint_dir'],directory=True,create=True)
        os.close(fd)
        for path in root.iterdir():
            _,fd=_student_input_open(str(path));os.close(fd)
        return Checkpoints(root)

    def _event_checkpoints(self):
        # Event identity must survive selector/checkpoint reconfiguration and
        # cold starts. This namespace follows the canonical Core DB, never the
        # operator's mutable source binding. Back it up/move it with that DB.
        return self._checkpoints({'checkpoint_dir':self.store.db_path+'.student-inputs'})

    def _seal(self, record):
        import hmac
        import hashlib
        from assisthub_core.contracts import canonical_json
        return hmac.new(self.verifier.key,canonical_json({k:v for k,v in record.items() if k!='seal'}).encode(),hashlib.sha256).hexdigest()

    @staticmethod
    def _intent(record):
        from assisthub_core.contracts import content_hash
        # Old progress cannot establish who attempted a write. UNKNOWN remains
        # UNKNOWN even after successful retry/re-signing or shared readback.
        return content_hash(dict(event=record['event'],args=record['args'],binding=record['binding'],
            envelopes=[item['envelope'] for item in record['items']],
            write_intent=record.get('write_intent',['UNKNOWN']*len(record['items']))))

    @staticmethod
    def _basis_valid(basis):
        return (isinstance(basis,dict) and set(basis)=={'kind','reference','cutoff'} and
            basis['kind'] in ('trusted_install_empty','complete_identity_ledger','proven_backup') and
            all(isinstance(basis[k],str) and basis[k].strip() for k in ('reference','cutoff')))

    def _migration_manifest(self, durable):
        import json
        import hmac
        import re
        from pathlib import Path
        path=durable.root/'.migration-manifest'
        if not path.exists():raise ValueError('student_input_migration_incomplete')
        manifest=json.loads(path.read_text())
        if (not isinstance(manifest,dict) or not isinstance(manifest.get('seal'),str) or
                not hmac.compare_digest(manifest['seal'],self._seal(manifest))):
            raise ValueError('student_input_invalid')
        # A correctly signed old directory census still has no provenance for I.
        if manifest.get('version')==1:raise ValueError('student_input_migration_incomplete')
        if (set(manifest)!={'version','namespace','db_binding','assurance','basis','phase',
                'required','sources','snapshots','seal'} or manifest['version']!=2 or
                manifest['namespace']!=str(durable.root) or
                manifest['db_binding']!=str(Path(self.store.db_path).resolve()) or
                manifest['assurance']!='PROVEN' or not self._basis_valid(manifest['basis']) or
                manifest['phase'] not in ('PREPARED','ACTIVE') or
                not isinstance(manifest['required'],dict) or not isinstance(manifest['snapshots'],dict) or
                not isinstance(manifest['sources'],list) or
                not all(isinstance(root,str) and Path(root).is_absolute() for root in manifest['sources']) or
                manifest['sources']!=sorted(set(manifest['sources']))):
            raise ValueError('student_input_invalid')
        for key,intent in manifest['required'].items():
            durable._path(key)
            if not isinstance(intent,str) or not re.fullmatch(r'sha256:[0-9a-f]{64}',intent):
                raise ValueError('student_input_invalid')
        for key,record in manifest['snapshots'].items():
            self._validate_record(key,record)
            if key not in manifest['required'] or self._intent(record)!=manifest['required'][key]:
                raise ValueError('student_input_invalid')
        return manifest

    def _save_migration_manifest(self, durable, manifest):
        import os
        import json
        import tempfile
        manifest['seal']=self._seal(manifest)
        # The complete required set and new recoverable intent precede copying
        # checkpoints, Core effects, and even a successful empty response.
        with tempfile.NamedTemporaryFile(mode='w',dir=durable.root,prefix='.migration-',delete=False) as handle:
            path=handle.name
            try:
                json.dump(manifest,handle,sort_keys=True)
                handle.flush();os.fsync(handle.fileno())
                os.replace(path,durable.root/'.migration-manifest')
                fd=os.open(durable.root,os.O_RDONLY)
                try:os.fsync(fd)
                finally:os.close(fd)
            finally:
                if os.path.exists(path):os.unlink(path)

    def bootstrap_migration(self, description):
        """Host-only stopped-intake bootstrap; never exposed through call/MCP.

        The host supplies an independently complete ledger (or an explicitly
        established empty installation). A scan/signature/DB version census is
        not that ledger. C1D02-U1-R4 does not authorize ATTESTED or 7c upgrades.
        """
        import copy
        import os
        import re
        from pathlib import Path
        if (not isinstance(description,dict) or set(description)!={'assurance','basis','required','sources'} or
                description['assurance']!='PROVEN'):
            raise ValueError('student_input_migration_incomplete')
        if (not self._basis_valid(description['basis']) or not isinstance(description['required'],dict) or
                not isinstance(description['sources'],list) or
                not all(isinstance(root,str) and Path(root).is_absolute() for root in description['sources'])):
            raise ValueError('student_input_invalid')
        durable=self._event_checkpoints()
        with durable.exclusive() as locked:
            if not locked:raise ValueError('student_input_denied')
            # Refuse the unlanded 7c fixed namespace regardless of assurance.
            # An existing manifest can only resume, never be replaced/shrunk.
            if (durable.root/'.migration-manifest').exists() or any(durable.root.glob('*.json')):
                raise ValueError('student_input_migration_incomplete')
            for key,intent in description['required'].items():
                durable._path(key)
                if not isinstance(intent,str) or not re.fullmatch(r'sha256:[0-9a-f]{64}',intent):
                    raise ValueError('student_input_invalid')
            if description['basis']['kind']=='trusted_install_empty':
                if description['required']:raise ValueError('student_input_invalid')
                # These checks defend an explicit installer declaration. They
                # do not infer trust or automatically authorize an empty DB.
                from assisthub_core.store import open_reader
                reader=open_reader(self.store.db_path)
                try:
                    if reader.execute("SELECT 1 FROM source_events WHERE source='calendar' AND kind='school_observation' LIMIT 1").fetchone():
                        raise ValueError('student_input_migration_incomplete')
                finally:reader.close()
            manifest=dict(version=2,namespace=str(durable.root),db_binding=str(Path(self.store.db_path).resolve()),
                assurance='PROVEN',basis=copy.deepcopy(description['basis']),phase='PREPARED',
                required=copy.deepcopy(description['required']),sources=sorted(set(description['sources'])),snapshots={})
            # No discovery can modify required after this durable PREPARED point.
            self._save_migration_manifest(durable,manifest)
            return copy.deepcopy(manifest)

    def _validate_record(self, key, record):
        import hmac
        from adapters.google_sources.mail_processing import digest,stage_key
        if (not isinstance(record,dict) or not isinstance(record.get('seal'),str) or
                not hmac.compare_digest(record['seal'],self._seal(record)) or
                not isinstance(record.get('items'),list)):
            raise ValueError('student_input_invalid')
        event=record['event']
        identity=stage_key(digest({'principal':[event[k] for k in ('sender','chat','profile')],
            'event_id':event['event_id'],'operation':'import_student_ics'}),'verified',rule_version='student-ics-1')
        if key!=identity:raise ValueError('student_input_invalid')
        if 'write_intent' in record and (not isinstance(record['write_intent'],list) or
                len(record['write_intent'])!=len(record['items']) or
                any(value not in ('INTENDED','NOT_INTENDED','UNKNOWN') for value in record['write_intent'])):
            raise ValueError('student_input_invalid')
        self._intent(record)

    def _checkpoint_records(self, cp):
        records={}
        for path in sorted(cp.root.glob('*.json')):
            key=path.stem;row=cp.load_stage(key)
            if row is None:raise ValueError('student_input_invalid')
            original=row['payload'];self._validate_record(key,original)
            records[key]=original
        return records

    def _anchor_legacy_checkpoints(self, cp, durable, *, manifest=None):
        import os
        from contextlib import ExitStack
        from .core_runtime import _student_input_open
        if manifest is None:manifest=self._migration_manifest(durable)
        records=self._checkpoint_records(cp)
        fixed=records if os.path.samefile(cp.root,durable.root) else self._checkpoint_records(durable)
        required=manifest['required']

        def validate(indexed):
            for key,record in indexed.items():
                if key not in required:raise ValueError('student_input_migration_incomplete')
                if self._intent(record)!=required[key]:raise ValueError('student_input_invalid')
        validate(records);validate(fixed)
        # Locks for every authenticated recovery source stay held through the
        # entire validation/copy/activation pass. Actual-directory identity is
        # deduplicated only AFTER NOFOLLOW validation of each supplied path.
        with ExitStack() as locks:
            indices=[fixed,records]
            identities={(cp.root.stat().st_dev,cp.root.stat().st_ino),
                (durable.root.stat().st_dev,durable.root.stat().st_ino)}
            if manifest['phase']=='PREPARED' or required.keys()-fixed.keys():
                for root in manifest['sources']:
                    # Only ENOENT after the descriptor/NOFOLLOW walk denotes
                    # a missing source. exists() follows dangling links and
                    # can hide an unsafe leaf or ancestor before validation.
                    try:path,fd=_student_input_open(root,directory=True)
                    except FileNotFoundError:continue
                    try:
                        info=os.fstat(fd);identity=(info.st_dev,info.st_ino)
                    finally:os.close(fd)
                    if identity in identities:continue
                    source=self._checkpoints({'checkpoint_dir':str(path)})
                    if not locks.enter_context(source.exclusive()):raise ValueError('student_input_denied')
                    indexed=self._checkpoint_records(source);validate(indexed)
                    indices.append(indexed);identities.add(identity)
            # Compare immutable intent only; older valid progress never wins
            # over fixed records. A snapshot proves registration, not acceptance.
            recovered=dict(fixed)
            for indexed in (*indices[1:],manifest['snapshots']):
                for key,record in indexed.items():recovered.setdefault(key,record)
            if required.keys()-recovered.keys():raise ValueError('student_input_migration_incomplete')
            for key in required:
                if key not in fixed:
                    durable.save_stage(key,'verified',recovered[key]);fixed[key]=recovered[key]
            if manifest['phase']=='PREPARED':
                manifest['phase']='ACTIVE';self._save_migration_manifest(durable,manifest)
        return fixed,records,manifest

    def _save(self, cp, key, record, *, durable=None, manifest=None):
        import copy
        import os
        record['seal']=self._seal(record)
        if durable is None:
            self._checkpoints(record['binding']);durable=self._event_checkpoints()
        if manifest is None:manifest=self._migration_manifest(durable)
        if manifest['phase']!='ACTIVE':raise ValueError('student_input_migration_incomplete')
        intent=self._intent(record)
        if key not in manifest['required']:
            # Retain the whole initial snapshot for recovery from registration
            # through checkpoint replacement. Normal progress never changes I.
            manifest['required'][key]=intent
            manifest['snapshots'][key]=copy.deepcopy(record)
            self._save_migration_manifest(durable,manifest)
        elif manifest['required'][key]!=intent:raise ValueError('student_input_invalid')
        self._save_progress(durable,key,record)
        if not os.path.samefile(cp.root,durable.root):self._save_progress(cp,key,record)

    @staticmethod
    def _save_progress(cp, key, record):
        """Same checkpoint format/durability, one C-encoder pass and one write.

        json.dump streams millions of tiny writes for a full expanded batch.
        Registration precedes effects; batch progress/result use atomic replace.
        """
        import json
        import os
        import tempfile
        from datetime import datetime,timezone
        path=cp._path(key)
        encoded=json.dumps(dict(stage='verified',saved_at=datetime.now(timezone.utc).isoformat(),
            payload=record),ensure_ascii=False,sort_keys=True)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=cp.root,prefix='.progress-',delete=False) as handle:
            temporary=handle.name
            try:
                handle.write(encoded);handle.flush();os.fsync(handle.fileno())
                os.replace(temporary,path)
                fd=os.open(cp.root,os.O_RDONLY)
                try:os.fsync(fd)
                finally:os.close(fd)
            finally:
                if os.path.exists(temporary):os.unlink(temporary)

    def _load(self, key, event, args, binding, *, fixed, records):
        found=[]
        for indexed in (fixed,records):
            record=indexed.get(key)
            if record is None:continue
            if (record.get('event')!=event or record.get('args')!=args or record.get('binding')!=binding):
                raise ValueError('student_input_invalid')
            found.append(record)
        # A valid older compatibility copy after a crash cannot overwrite the
        # authoritative progress. Legacy records are adopted before resuming.
        return found[0] if found else None

    @staticmethod
    def _order(observation):
        data=observation['data']
        sequence=data['sequence'];modified=data['modified_at']
        if type(sequence) is not int or sequence<0 or (modified is not None and not isinstance(modified,str)):
            raise ValueError('student_input_source_mismatch')
        provenance=data.get('ics_master_revision')
        revisions={'instance':((sequence,modified or ''),observation['revision'])}
        if provenance is not None:
            if (not isinstance(provenance,dict) or set(provenance)!={'sequence','modified_at','revision','instance_revision'} or
                    type(provenance['sequence']) is not int or provenance['sequence']<0 or
                    not isinstance(provenance['modified_at'],str) or
                    not all(isinstance(provenance[k],str) for k in ('revision','instance_revision'))):
                raise ValueError('student_input_source_mismatch')
            revisions['instance']=((sequence,modified or ''),provenance['instance_revision'])
            revisions['master']=((provenance['sequence'],provenance['modified_at']),provenance['revision'])
            if provenance['instance_revision']==provenance['revision']:
                # Expanded master occurrences have no independent exception.
                revisions.pop('instance')
        return revisions

    @staticmethod
    def _master_revisions(text, zone):
        """Use the parser's exact master selection/normalization, without changing it.

        Exception payloads depend on two independently versioned VEVENTs. Keep
        both revisions, even while confirmed, so a later master cancellation or
        EXDATE has a comparable basis. Never replace this vector with max(seq).
        """
        from .ics_provider import _parse,_one,_time,_stamp
        from assisthub_core.contracts import canonical_json,content_hash
        masters={}
        for event in _parse(text,strict_structure=True):
            if _one(event,'RECURRENCE-ID') is not None:continue
            uid=_one(event,'UID')[1]
            modified=_one(event,'LAST-MODIFIED') or _one(event,'DTSTAMP')
            version=(int(_one(event,'SEQUENCE',({},'0'))[1]),_stamp(_time(modified,zone)) if modified else '')
            revision=content_hash({key:sorted(vals,key=canonical_json) for key,vals in event.items()})
            if uid not in masters or version>masters[uid][0]:masters[uid]=(version,revision)
        return masters

    def _current(self, envelope, reader=None):
        import json
        from assisthub_core import contracts as c
        from assisthub_core.store import open_reader
        owned=reader is None
        if owned:reader=open_reader(self.store.db_path)
        try:
            if owned:reader.execute('BEGIN')
            row=reader.execute('SELECT * FROM source_event_latest WHERE idempotency_key=?',(envelope['idempotency_key'],)).fetchone()
            if row is None:return None,None
            row=dict(row);payload=json.loads(row['payload_json'])
            wanted=envelope['payload']['school_observation']
            current=payload.get('school_observation',{})
            if (row['source']!='calendar' or row['kind']!='school_observation' or
                    row['source_event_id']!=envelope['source_event_id'] or
                    c.content_hash(payload)!=row['content_hash'] or current.get('ref')!=wanted['ref'] or
                    current.get('category')!='timetable' or current.get('source_ref')!=wanted['source_ref']):
                raise ValueError('student_input_source_mismatch')
            receipt=reader.execute('SELECT * FROM receipts WHERE event_id=? ORDER BY recorded_at DESC LIMIT 1',(row['id'],)).fetchone()
            if receipt is None:raise ValueError('student_input_source_mismatch')
            receipt={k:receipt[k] for k in ('receipt_id','idempotency_key','status','content_hash','recorded_at')}
            receipt['detail']=None;c.validate_receipt(receipt)
            return payload,receipt
        finally:
            if owned:reader.close()

    def _verify_receipt(self, envelope, receipt, *, current=True, reader=None):
        import json
        from assisthub_core import contracts as c
        from assisthub_core.store import open_reader
        c.validate_receipt(receipt)
        if (receipt['status'] not in ('accepted','duplicate','conflict') or receipt['receipt_id'] is None or
                receipt['idempotency_key']!=envelope['idempotency_key'] or receipt['content_hash']!=envelope['content_hash'] or
                receipt['detail'] is not None):raise ValueError('student_input_source_mismatch')
        owned=reader is None
        if owned:reader=open_reader(self.store.db_path)
        try:
            if owned:reader.execute('BEGIN')
            row=reader.execute('SELECT e.*,r.status AS receipt_status,r.recorded_at AS receipt_at FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
                (receipt['receipt_id'],)).fetchone()
            if (row is None or row['idempotency_key']!=receipt['idempotency_key'] or
                    row['content_hash']!=receipt['content_hash'] or json.loads(row['payload_json'])!=envelope['payload'] or
                    row['receipt_status']!=receipt['status'] or row['receipt_at']!=receipt['recorded_at']):
                raise ValueError('student_input_source_mismatch')
            if current:
                latest=reader.execute('SELECT id FROM source_event_latest WHERE idempotency_key=?',(receipt['idempotency_key'],)).fetchone()
                if latest is None or latest['id']!=row['id']:raise ValueError('student_input_source_mismatch')
        finally:
            if owned:reader.close()

    def _receipt_rowid_hw(self, reader=None):
        from assisthub_core.store import open_reader
        owned=reader is None
        if owned:reader=open_reader(self.store.db_path)
        try:return reader.execute('SELECT coalesce(max(rowid),0) FROM receipts').fetchone()[0]
        finally:
            if owned:reader.close()

    def _read_submits(self, cp, key, items):
        """Validate the whole journal before effects; ignore only a torn tail.

        The fixed event namespace is authoritative, like its checkpoint. Keep
        completed journals as evidence; compatibility copies need no journal.
        Return the lowest high-water mark per index and complete byte boundary.
        """
        import json
        import os
        from datetime import datetime,timedelta
        from .core_runtime import _student_input_open
        path=cp._path(key).with_suffix('.submits.jsonl')
        try:_,fd=_student_input_open(str(path))
        except FileNotFoundError:return {},0
        attempts={};complete=0;highest_hw=0
        try:
            with os.fdopen(fd,'rb',closefd=False) as stream:
                for raw in stream:
                    if not raw.endswith(b'\n'):break
                    row=json.loads(raw)
                    if (not isinstance(row,dict) or set(row)!={'index','idempotency_key','content_hash','submit_started_at','receipt_rowid_hw'} or
                            type(row['index']) is not int or not 0<=row['index']<len(items)):
                        raise ValueError('student_input_invalid')
                    index=row['index'];envelope=items[index]['envelope']
                    if (row['idempotency_key']!=envelope['idempotency_key'] or
                            row['content_hash']!=envelope['content_hash'] or not isinstance(row['submit_started_at'],str) or
                            type(row['receipt_rowid_hw']) is not int or row['receipt_rowid_hw']<0):
                        raise ValueError('student_input_invalid')
                    stamp=datetime.fromisoformat(row['submit_started_at'])
                    if stamp.tzinfo is None or stamp.utcoffset()!=timedelta(0):
                        raise ValueError('student_input_invalid')
                    # Time is diagnostic only. Core never deletes receipts or
                    # VACUUMs this rowid table; its rowid is the recovery fence.
                    hw=row['receipt_rowid_hw'];highest_hw=max(highest_hw,hw)
                    if index not in attempts or hw<attempts[index]:attempts[index]=hw
                    complete+=len(raw)
        finally:os.close(fd)
        # Check EVERY complete line, including later retries of the same item,
        # before the consumer can expose progress or call Core for any item.
        if self._receipt_rowid_hw()<highest_hw:
            raise ValueError('student_input_recovery_evidence_invalid')
        return attempts,complete

    def _append_submit(self, cp, key, index, envelope, complete):
        """Append one small fsynced intent before Core; no batch rewrite.

        Complete lines are immutable. Discard only an uncommitted torn suffix
        before appending, so a second crash cannot turn it into corrupt middle
        data. Caller holds the existing exclusive checkpoint lock throughout.
        """
        import json
        import os
        import stat
        from assisthub_core.store import _now_iso
        from .core_runtime import _student_input_open
        _,directory=_student_input_open(str(cp.root),directory=True)
        fd=None
        try:
            name=cp._path(key).with_suffix('.submits.jsonl').name
            flags=os.O_RDWR|os.O_APPEND|os.O_NOFOLLOW|os.O_NONBLOCK
            try:fd=os.open(name,flags,dir_fd=directory)
            except FileNotFoundError:fd=os.open(name,flags|os.O_CREAT|os.O_EXCL,0o600,dir_fd=directory)
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o600:
                raise ValueError('student_input_invalid')
            if info.st_size<complete:raise ValueError('student_input_invalid')
            if info.st_size!=complete:os.ftruncate(fd,complete)
            row=dict(index=index,idempotency_key=envelope['idempotency_key'],content_hash=envelope['content_hash'],
                receipt_rowid_hw=self._receipt_rowid_hw(),submit_started_at=_now_iso())
            raw=(json.dumps(row,separators=(',',':'))+'\n').encode('utf-8')
            pending=memoryview(raw)
            while pending:
                written=os.write(fd,pending)
                if written<=0:raise OSError('student_input_submit_write_failed')
                pending=pending[written:]
            os.fsync(fd)
            # Also sync on retries: creation may have crashed before its dir
            # sync. This is constant work per entry and covers first creation.
            os.fsync(directory)
            return complete+len(raw)
        finally:
            if fd is not None:os.close(fd)
            os.close(directory)

    def _recover_receipt(self, envelope, receipt_rowid_hw):
        """Recover only after this batch item's durable submit intent.

        Select the lowest receipt rowid beyond the durable high-water mark and
        verify its canonical payload even after updates. Another batch's later
        same-content receipt also proves the intended content effect committed;
        this does not establish that the receipt belongs to this batch.
        """
        from assisthub_core.store import open_reader
        reader=open_reader(self.store.db_path)
        try:
            reader.execute('BEGIN')
            if self._receipt_rowid_hw(reader)<receipt_rowid_hw:
                raise ValueError('student_input_recovery_evidence_invalid')
            row=reader.execute('SELECT r.* FROM source_events e JOIN receipts r ON r.event_id=e.id '
                'WHERE r.idempotency_key=? AND r.content_hash=? AND r.rowid>? '
                "AND r.status IN ('accepted','duplicate','conflict') "
                'ORDER BY r.rowid ASC LIMIT 1',
                (envelope['idempotency_key'],envelope['content_hash'],receipt_rowid_hw)).fetchone()
            if row is None:return None
            receipt={k:row[k] for k in ('receipt_id','idempotency_key','status','content_hash','recorded_at')}
            receipt['detail']=None
            self._verify_receipt(envelope,receipt,current=False,reader=reader)
            return receipt
        finally:reader.close()

    def _disposition(self, envelope, reader=None):
        from assisthub_core.contracts import canonical_json
        payload,receipt=self._current(envelope,reader)
        if payload is None:return 'pending',None
        incoming=envelope['payload']['school_observation'];previous=payload['school_observation']
        left,right=self._order(incoming),self._order(previous)
        common=left.keys() & right.keys()
        if not common:raise ValueError('student_input_revision_conflict')
        if any(left[k][0]<right[k][0] for k in common):return 'stale',None
        if any(left[k][0]==right[k][0] and left[k][1]!=right[k][1] for k in common):
            raise ValueError('student_input_revision_conflict')
        # A first explicit exception adds its own revision dimension even when
        # the shared master is unchanged. Validate shared dimensions first.
        if left.keys()-right.keys():return 'pending',None
        if all(left[k][0]==right[k][0] for k in common):
            if canonical_json(payload)!=canonical_json(envelope['payload']):raise ValueError('student_input_revision_conflict')
            self._verify_receipt(envelope,receipt,reader=reader)
            return 'unchanged',receipt
        return 'pending',None

    def _observations(self, binding):
        import json
        from .core_runtime import _read_student_input_file
        from .ics_provider import ICSProvider,validate_ics_structure
        from .identity import school_source_event_id
        from assisthub_core.contracts import canonical_json,content_hash,make_envelope
        from assisthub_core.store import open_reader
        from datetime import datetime,timezone
        text=_read_student_input_file(binding['file'])
        validate_ics_structure(text)
        masters=self._master_revisions(text,binding['timezone_ref'])
        observed=datetime.now(timezone.utc).isoformat()
        count=0;output_bytes=0;budget_gap=None
        def bind_master(obs):
            master=masters.get(obs['data']['uid'])
            if master is not None and obs['data']['recurrence_id'] is not None:
                version,revision=master
                obs['data']['ics_master_revision']=dict(sequence=version[0],modified_at=version[1],
                    revision=revision,instance_revision=obs['revision'])
                obs['revision']=content_hash(obs['data']['ics_master_revision'])
        def within_budget(ref,source,revision,data):
            nonlocal count,output_bytes,budget_gap
            if count>=_STUDENT_ICS_MAX_OBSERVATIONS:
                budget_gap='student_input_observation_limit';return False
            # Estimate the exact enriched envelope before SchoolObservation's
            # copies and before any checkpoint, HMAC, readback or ingest.
            obs=dict(ref=ref.to_dict(),category='timetable',source_ref=source,
                revision=revision,data=dict(data),material_refs=[],evidence_items=[])
            bind_master(obs)
            envelope=make_envelope('calendar',school_source_event_id(ref),'school_observation',
                dict(school_observation=obs,coverage_gaps=[]),observed)
            size=len(canonical_json(envelope).encode('utf-8'))
            if output_bytes+size>_STUDENT_ICS_MAX_ENVELOPE_BYTES:
                budget_gap='student_input_envelope_bytes_limit';return False
            count+=1;output_bytes+=size
            return True
        read=ICSProvider(text,**binding['school'],
            window_start=binding['window_start'],window_end=binding['window_end'],timezone_ref=binding['timezone_ref'],
            strict_structure=True,observation_guard=within_budget).read_timetable(binding['school']['course_ref'])
        # All series share the expansion budget; any gap refuses the whole batch.
        if read.status not in ('ok','empty') or read.gaps:
            if 'ics_recurrence_bound' in read.gaps:budget_gap='student_input_observation_limit'
            if 'ics_recurrence_scan_budget' in read.gaps:budget_gap='student_input_recurrence_scan_limit'
            raise ValueError(budget_gap or 'student_input_invalid')
        # A UID-only series cancellation is not permission to infer missing
        # recurrence instances. Existing explicit recurrence tombstones suffice.
        uid_cancels={o.data['uid'] for o in read.observations if o.data['status']=='cancelled' and o.data['recurrence_id'] is None}
        reader=open_reader(self.store.db_path)
        try:
            reader.execute('BEGIN')
            if uid_cancels:
                for row in reader.execute("SELECT payload_json FROM source_event_latest WHERE source='calendar' AND kind='school_observation'"):
                    obs=json.loads(row['payload_json']).get('school_observation',{})
                    ref=obs.get('ref',{});data=obs.get('data',{})
                    if (all(ref.get(k)==v for k,v in binding['school'].items()) and data.get('uid') in uid_cancels and data.get('recurrence_id') is not None):
                        raise ValueError('student_input_invalid')
            items=[]
            for envelope in read.envelopes('calendar',observed):
                obs=envelope['payload']['school_observation']
                bind_master(obs)
                envelope['content_hash']=content_hash(envelope['payload'])
                disposition,receipt=self._disposition(envelope,reader)
                items.append({'envelope':envelope,'receipt':receipt,'disposition':disposition})
            return items
        finally:reader.close()

    def call(self, name, args, credential, event):
        import os
        from .school_commands import STUDENT_INPUT_COMMANDS,parse_command
        from assisthub_core.core_protocol import CoreUnavailable
        from adapters.google_sources.mail_processing import digest,stage_key
        from contextlib import ExitStack
        record=None
        verified=[]
        try:
            if (name not in STUDENT_INPUT_COMMANDS or not isinstance(args,dict) or set(args)!={'input_selector'} or
                    self.verifier.verify(credential,name,args,consume=False)!=event or parse_command(event['text'])!=(name,args)):
                raise ValueError('student_input_denied')
            binding=self._binding(args,event)
            cp=self._checkpoints(binding)
            key=stage_key(digest({'principal':[event[k] for k in ('sender','chat','profile')],
                'event_id':event['event_id'],'operation':name}),'verified',rule_version='student-ics-1')
            with ExitStack() as locks:
                durable=self._event_checkpoints()
                if not locks.enter_context(durable.exclusive()):raise ValueError('student_input_denied')
                if not os.path.samefile(durable.root,cp.root):
                    if not locks.enter_context(cp.exclusive()):raise ValueError('student_input_denied')
                manifest=self._migration_manifest(durable)
                # A rejected new batch must not even activate/mutate the
                # migration manifest or register a checkpoint. Replays keep
                # using their registered envelopes, regardless of today's file.
                items=self._observations(binding) if key not in manifest['required'] else None
                fixed,records,manifest=self._anchor_legacy_checkpoints(cp,durable,manifest=manifest)
                record=self._load(key,event,args,binding,fixed=fixed,records=records)
                resuming=record is not None
                if record is None:
                    record={'event':event,'args':args,'binding':binding,
                        'items':self._observations(binding) if items is None else items}
                    record['write_intent']=['INTENDED' if item['disposition']=='pending' else 'NOT_INTENDED' for item in record['items']]
                    self._binding(args,event,binding)
                    self._save(cp,key,record,durable=durable,manifest=manifest)
                submissions,submit_bytes=self._read_submits(durable,key,record['items'])
                if 'result' in record:
                    self._binding(args,event,binding)
                    for item in record['items']:
                        if item['receipt'] is not None:self._verify_receipt(item['envelope'],item['receipt'],current=False)
                        verified.append(item.copy())
                    return self._result('ok' if record['items'] else 'empty',verified)
                for index,item in enumerate(record['items']):
                    if item['disposition']!='pending':
                        if item['receipt'] is not None:self._verify_receipt(item['envelope'],item['receipt'],current=False)
                        verified.append(item.copy())
                        continue
                    self._binding(args,event,binding)
                    receipt=(self._recover_receipt(item['envelope'],submissions[index])
                        if resuming and index in submissions else None)
                    if receipt is not None:
                        item.update(disposition='ingested',receipt=receipt)
                        verified.append(item.copy())
                        continue
                    disposition,receipt=self._disposition(item['envelope'])
                    if disposition=='pending':
                        self._binding(args,event,binding)
                        submit_bytes=self._append_submit(durable,key,index,item['envelope'],submit_bytes)
                        receipt=self.client.ingest(item['envelope'])
                        # Only a receipt verified against actual canonical
                        # rows may be exposed or saved as durable progress.
                        self._verify_receipt(item['envelope'],receipt,current=False)
                        item.update(disposition='ingested',receipt=receipt)
                        self._verify_receipt(item['envelope'],receipt)
                        disposition='ingested'
                    item.update(disposition=disposition,receipt=receipt)
                    verified.append(item.copy())
                # Save the entire record only at batch boundaries, never once
                # per item. The registered immutable envelopes survive a crash
                # anywhere in the loop. Per-item submit intent plus canonical
                # readback recovers original receipts, so committed items
                # missing from this checkpoint are recovered without ingest.
                self._save(cp,key,record,durable=durable,manifest=manifest)
                self._binding(args,event,binding)
                result=self._result('ok' if record['items'] else 'empty',verified)
                record['result']=result;self._save(cp,key,record,durable=durable,manifest=manifest)
                return result
        except CoreUnavailable:
            gap='student_input_core_unavailable';status='unavailable'
        except CoreError:
            gap='student_input_core_unavailable';status='unavailable'
        except (ValueError,KeyError,TypeError,OSError,RecursionError) as exc:
            gap=str(exc) if str(exc) in ('student_input_denied','student_input_revision_conflict','student_input_source_mismatch',
                'student_input_migration_incomplete','student_input_observation_limit',
                'student_input_envelope_bytes_limit','student_input_recurrence_scan_limit',
                'student_input_recovery_evidence_invalid') else 'student_input_invalid'
            status='failed'
        durable=[x for x in verified if x['receipt'] is not None]
        return self._result('partial' if durable else status,verified,gaps=(gap,))


class StudentHostAssembly:
    """Optional signed school host assembly; canonical writes use CoreClient.

    Local readers bind actual source receipts/task versions. Only S/I0 can
    validate/apply at transaction time; missing shared routes refuse. Private
    checkpoints retain original intent, never become canonical business state.
    """
    def __init__(self, store, config, *, host_socket, verifier, moodle_port,
                 client=None, provider_factory=None):
        from .core_runtime import validate_student_pack
        from .core_port import StudentDeadlineCorePort, StudentAdminCorePort
        from .provider import MoodleProvider
        from assisthub_core.core_protocol import CoreClient
        # Recheck config even for direct construction. Runtime additionally
        # compares it to the operator's actual moodle_gateway configuration.
        grants = config.get('school_grants', {}) if isinstance(config,dict) else {}
        identity = next(iter(grants.values()), None)
        self.config = validate_student_pack(config, moodle_gateway=identity)
        if self.config is None: raise ValueError('student_pack_unconfigured')
        if moodle_port is not None and hasattr(moodle_port, 'core'):
            from .core_port import MoodleCorePort
            if isinstance(moodle_port, MoodleCorePort):
                host = moodle_port.core.moodle_gateway.host
                validate_student_pack(config, moodle_gateway=host)
        self.store, self.verifier, self.moodle = store, verifier, moodle_port
        self.client = client if client is not None else CoreClient(host_socket)
        self.provider_factory = provider_factory or MoodleProvider
        self.deadlines = {selector: StudentDeadlineCorePort(host_socket,selector,grant,client=self.client)
                          for selector,grant in self.config['school_grants'].items()}
        self.admin = {selector: StudentAdminCorePort(host_socket,selector,grant,client=self.client)
                      for selector,grant in self.config['admin_grants'].items()}

    @staticmethod
    def _refuse(reason):
        return {'applied':False, 'reason':reason}

    def _checkpoints(self):
        import os
        from pathlib import Path
        from adapters.google_sources.mail_processing import Checkpoints
        root = Path(self.config['checkpoint_dir'])
        for node in (root,*root.parents):
            if node.is_symlink(): raise ValueError('student_checkpoint_symlink_refused')
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.stat()
        if not root.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('student_checkpoint_directory_not_private')
        # Existing checkpoint helper follows these paths; refuse foreign links
        # before calling it instead of accepting a fabricated original proposal.
        for path in root.iterdir():
            if path.is_symlink() or not path.is_file(): raise ValueError('student_checkpoint_path_invalid')
            info = path.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('student_checkpoint_file_not_private')
        return Checkpoints(root)

    @staticmethod
    def _checkpoint_key(event, binding, operation):
        from adapters.google_sources.mail_processing import digest, stage_key
        slot = digest({'principal':[event['sender'],event['chat'],event['profile']],
                       'event_id':event['event_id'],'binding':binding,'operation':operation})
        return stage_key(slot,'verified',rule_version='student-host-1')

    @staticmethod
    def _original(cp, key):
        row = cp.load_stage(key)
        if row is None and (cp.root/(key+'.json')).exists():
            raise ValueError('student_original_checkpoint_invalid')
        return row['payload'] if row is not None else None

    def _reader(self):
        from assisthub_core.store import open_reader
        reader = open_reader(self.store.db_path)
        reader.execute('BEGIN')
        return reader

    @staticmethod
    def _source(reader, receipt_id):
        import json
        from assisthub_core import contracts as c
        c._nonblank(receipt_id,'receipt_id')
        row = reader.execute('SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
                             (receipt_id,)).fetchone()
        if row is None: raise ValueError('student_source_not_found')
        row = dict(row)
        current = reader.execute('SELECT id FROM source_event_latest WHERE source=? AND idempotency_key=?',
                                (row['source'],row['idempotency_key'])).fetchone()
        if current is None or current['id'] != row['id']: raise ValueError('student_source_stale')
        payload = json.loads(row['payload_json'])
        if (c.content_hash(payload) != row['content_hash'] or
                c.idempotency_key(row['source'],row['source_event_id']) != row['idempotency_key']):
            raise ValueError('student_source_hash_mismatch')
        return row,payload

    def call(self, name, args, credential, event):
        from .school_commands import STUDENT_COMMANDS, parse_command
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        try:
            verified = self.verifier.verify(credential,name,args,consume=False)
            if verified != event or name not in STUDENT_COMMANDS or parse_command(event['text']) != (name,args):
                return self._refuse('student_intent_mismatch')
            if name == 'submit_student_deadline': return self._deadline(args,event)
            selector = args['admin_selector']
            port = self.admin.get(selector)
            if port is None: return self._refuse('student_admin_unconfigured')
            if name not in port.grant['operations']: return self._refuse('student_grant_denied')
            if name == 'read_admin_case': return port.read_admin_case(args['case_id'])
            if name == 'create_admin_case': return self._create(port,args,credential,event)
            return self._admin_source(port,name,{k:v for k,v in args.items() if k!='admin_selector'})
        except (CoreError, CoreUnavailable):
            return self._refuse('student_dependency_unconfigured')
        except (ValueError, KeyError, TypeError, OSError):
            # Source/config diagnostics contain private identifiers; expose a
            # fixed failure, never arbitrary exception text to the school user.
            return self._refuse('student_input_unresolved')

    def _deadline(self, args, event):
        from .identity import SchoolObjectRef
        from .deadline_mapping import DeadlineTarget, DeadlineEvidence
        from assisthub_core import tasks
        selector = args['school_selector']; port = self.deadlines.get(selector)
        if port is None: return self._refuse('student_interpretation_unconfigured')
        grant = port.grant
        if 'submit_student_deadline' not in grant['operations']: return self._refuse('student_grant_denied')
        if (grant['owner_ref'],grant['scope']) != ('legacy','shared'):
            return self._refuse('task_authority_unavailable')
        matches = [b for b in self.config['deadline_bindings'] if b['school_selector']==selector and b['task_id']==args['task_id']]
        if len(matches)!=1: return self._refuse('student_deadline_mapping_unresolved')
        mapping = matches[0]; ref = SchoolObjectRef.from_dict(mapping['school_ref'])
        if ref.term_ref is None or ref.cohort_ref is None or mapping['deadline_authority']=='unknown':
            return self._refuse('student_deadline_mapping_unresolved')
        cp = self._checkpoints()
        key = self._checkpoint_key(event,[grant['owner_ref'],grant['scope']],'submit_student_deadline')
        with cp.exclusive() as acquired:
            if not acquired: return self._refuse('student_host_busy')
            original = self._original(cp,key)
            if original is not None:
                if original.get('mapping') != mapping or original.get('grant') != grant:
                    return self._refuse('student_original_intent_conflict')
                # Send EXACT original CAS/source/hash. S owns saved success
                # replay before mutable checks and refusal of unapplied stales.
                return port.submit(original['proposal'])
            if self.moodle is None: return self._refuse('student_source_unconfigured')
            reader = self._reader()
            try: task = tasks._row(reader,mapping['task_id'])
            finally: reader.close()
            if task is None or task['version'] != mapping['authority_task_version']:
                return self._refuse('student_deadline_authority_stale')
            provider = self.provider_factory(self.moodle,site_ref=ref.site_ref,account_ref=ref.account_ref,
                term_ref=ref.term_ref,cohort_ref=ref.cohort_ref,freshness='current')
            read = provider.read_deadlines(ref.course_ref, object_ref=ref)
            if read.status!='ok' or read.gaps: return self._refuse('source_coverage_incomplete')
            observations = [obs for obs in read.observations if obs.ref==ref]
            if len(observations)!=1: return self._refuse('student_deadline_mapping_unresolved')
            obs = observations[0]
            if obs.data.get('deadline_role')!='lms' or obs.source_ref!=ref.to_moodle_ref():
                return self._refuse('student_source_unconfigured')
            from datetime import datetime, timezone
            receipt = self.client.ingest(obs.to_envelope('moodle',datetime.now(timezone.utc).isoformat()))
            if receipt.get('status') not in ('accepted','duplicate','updated') or not receipt.get('receipt_id'):
                return self._refuse('student_source_unconfirmed')
            reader = self._reader()
            try:
                row,_ = self._source(reader,receipt['receipt_id'])
                actual = tasks._row(reader,mapping['task_id'])
                if actual is None or actual['version']!=mapping['authority_task_version']:
                    return self._refuse('student_deadline_authority_stale')
                target = DeadlineTarget.from_task(ref,actual,deadline_authority=mapping['deadline_authority'])
                evidence = DeadlineEvidence.from_source_event(obs,row)
            finally: reader.close()
            pack = StudentPackService(provider,interpretation_port=port,host_owner_ref=grant['owner_ref'],host_scope=grant['scope'])
            candidate = pack.prepare_deadline(target,[evidence])
            if candidate.proposal is None: return pack.submit_deadline(candidate)
            cp.save_stage(key,'verified',{'mapping':mapping,'grant':grant,'proposal':candidate.proposal})
            return pack.submit_deadline(candidate)

    def _create(self, port, args, credential, event):
        from .core_port import student_create_request_key
        from .admin_cases import AdminCaseConsumer
        grant=port.grant; intent={'kind':args['kind'],'subject':args['subject']}
        request_key=student_create_request_key(grant['owner_ref'],grant['scope'],event,**intent)
        cp=self._checkpoints(); key=self._checkpoint_key(event,[grant['owner_ref'],grant['scope']],'create_admin_case')
        with cp.exclusive() as acquired:
            if not acquired: return self._refuse('student_host_busy')
            original=self._original(cp,key)
            record={'intent':intent,'request_key':request_key,'grant':grant}
            if original is not None and original!=record: return self._refuse('student_original_intent_conflict')
            if original is None: cp.save_stage(key,'verified',record)
            # Credentials expire and MUST NOT be checkpointed. The Core host
            # verifies the fresh signed event and independently derives this key.
            return AdminCaseConsumer(port).create_from_turn(args['kind'],args['subject'],credential)

    def _admin_source(self, port, operation, args):
        import hashlib
        import re
        from .admin_cases import AdminCaseConsumer
        from assisthub_core import contracts as c
        c._json_structure(args,reject_authority=True)
        if (port.grant['owner_ref'],port.grant['scope'])!=('legacy','shared'):
            return self._refuse('authority_unavailable')
        reader=self._reader()
        try: row,payload=self._source(reader,args['receipt_id'])
        finally: reader.close()
        prefix='account:'+hashlib.sha256(port.grant['mail_account_ref'].strip().lower().encode()).hexdigest()+':semantic:'
        if row['source']!='gmail' or row['kind']!='email_semantic' or not row['source_event_id'].startswith(prefix):
            return self._refuse('admin_source_authority_unavailable')
        coverage=payload.get('coverage')
        if (not isinstance(coverage,dict) or set(coverage)!={'complete','thread_complete','attachments_complete','scope_resolved'}
                or not all(value is True for value in coverage.values()) or payload.get('coverage_gaps') or payload.get('unresolved')
                or not all(isinstance(payload.get(k),str) and re.fullmatch(r'sha256:[0-9a-f]{64}',payload[k]) for k in ('body_hash','thread_hash'))):
            return self._refuse('admin_evidence_unresolved')
        fact=payload.get('admin_observation')
        phase={'request_admin_supplement':'needs_more','decide_admin_case':'decided','close_admin_case':'closed'}.get(operation,args.get('phase'))
        if not isinstance(fact,dict) or fact.get('case_id')!=args['case_id'] or fact.get('phase')!=phase or fact.get('unresolved'):
            return self._refuse('admin_evidence_mismatch')
        if operation=='decide_admin_case' and (args['outcome'] not in ('granted','rejected') or fact.get('outcome')!=args['outcome']):
            return self._refuse('admin_evidence_mismatch')
        if operation=='request_admin_supplement' and not all(isinstance(fact.get(k),str) and fact[k].strip() for k in ('supplement_title','counterparty')):
            return self._refuse('admin_evidence_unresolved')
        view=port.read_admin_case(args['case_id'])
        case=view.get('case')
        if not isinstance(case,dict): return self._refuse('student_admin_unconfigured')
        if (case.get('case_id')!=args['case_id'] or
                (case.get('owner_ref'),case.get('scope'))!=(port.grant['owner_ref'],port.grant['scope'])):
            return self._refuse('authority_unavailable')
        if case.get('lifecycle')!='open': return self._refuse('case_closed')
        current=view.get('phase_context'); version=current['version'] if current is not None else 0
        if case.get('version')!=args['expected_case_version'] or version!=args['expected_phase_version']:
            return self._refuse('version_conflict')
        # Raw bodies/semantic classification are S-owned. This only validates
        # an ACTUAL authorized source readback, not proof of a running producer.
        return AdminCaseConsumer(port).call(operation,args)


class SchoolService:
    def __init__(self, core: CorePort, runner: ExecutionPort):
        self.core, self.runner = core, runner

    async def study(self, enrollment_id, batch_limit=3, unit_ref=None, resume=True):
        require(type(batch_limit) is int and 1<=batch_limit<=3, 'invalid_batch_limit')
        require(resume is True, 'restart_requires_new_authorization')
        if self.runner is None or getattr(self.runner, 'unavailable', None):
            raise CoreError('SERVICE_UNAVAILABLE', 'school_execution_unconfigured')
        count=0; status='ok'; unknowns=[]
        for _ in range(1 if unit_ref else batch_limit):
            args={'enrollment_id':enrollment_id}
            if unit_ref is not None: args['unit_ref']=unit_ref
            claim=self.core.call('claim_unit',args)
            if claim['status']!='claimed':
                status='ok' if claim['status'] in ('complete','already_committed') else 'partial'
                if status!='ok': unknowns.append(claim['status'])
                break
            binding={k:claim[k] for k in ('enrollment_id','unit_ref','attempt_id','operation_id')}
            unit=self.core.call('read_unit',binding)
            source=dict(text=unit['text'],source_ref=claim['source_ref'],locator=claim['locator'])
            schema=book_note_schema(unit['text'])
            input_payload=dict(source,excerpt_choices=schema['properties']['supporting_excerpt'].get('enum', []))
            request=ExecutionRequest(claim['attempt_id'],enrollment_id,'book_note','cheap_semantic',input_payload,
                [dict(source_ref=claim['source_ref'],revision=claim['revision'],locator=claim['locator'])],
                schema,dict(max_model_calls=3,max_web_calls=0,max_local_calls=6,max_output_tokens=8192,timeout_seconds=60))
            # The injected runner owns provider usage/attempt recording even if revoked
            # while in flight. Core refuses a late learning commit after revocation.
            try:
                result=await self.runner.execute(request)
            except Exception:
                result=ExecutionResult(request.execution_id,'unknown',None,[],['execution_outcome_unknown'],['runner_unavailable'],[])
            require(isinstance(result,ExecutionResult) and result.execution_id==request.execution_id, 'execution_binding_mismatch')
            require(result.status in ('ok','partial','unknown','failed'), 'invalid_execution_status')
            note=None; result_status=result.status; errors=list(result.errors)
            attempt_unknowns=list(result.unknowns)
            unknowns.extend(result.unknowns)
            if result_status=='ok':
                try: note=check_note(result.payload,source)
                except LearningError as exc:
                    result_status='unknown'
                    codes=note_failure_codes(exc,result.payload,source)
                    errors.extend(codes);unknowns.extend(codes);attempt_unknowns.extend(codes)
            commit=self.core.call('commit_unit',dict(binding,note=note,status=result_status,
                evidence=result.sources,usage_refs=result.usage_refs,errors=errors,unknowns=attempt_unknowns))
            if not commit['committed']:
                status=result_status;break
            count+=1
        return {'status':status,'committed_units':count,'unknowns':unknowns,
                'progress':self.core.call('read_enrollment',{'enrollment_id':enrollment_id})}
