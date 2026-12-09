"""School-only trusted host ports. No I/O on import; no fallback or paid defaults.

The MCP child is dedicated to the authenticated default school profile. Its
root-installed host.json contains only runtime.json's owner/chat projection.
Task/attempt refs are local host-generated invocation IDs, not Core task IDs.
"""
import base64
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
import uuid
import wave
from zoneinfo import ZoneInfo

import httpx
from adapters.capability_contracts import CapabilityResult, MaterialRef, ProviderJob
from .providers.bailian import BailianError

# Append-only: MonthlyBudget.validate_state rejects a ledger row whose model_id
# is absent here, so a retired id must stay listed even after it stops being
# selected. qwen3-vl-flash was retired upstream (HTTP 404 "Model not exist") and
# is superseded by qwen3-vl-plus, which PROVIDERS_AUTH.md already named as the
# account-provided alternative. qwen3-asr-flash / -filetrans are still served.
MODELS = ('qwen3-vl-flash', 'qwen3-vl-plus', 'qwen3-asr-flash', 'qwen3-asr-flash-filetrans')
CATEGORIES = ('image', 'video', 'audio')
BUDGET_REF = 'school:bailian:free-only:200-requests:10800-audio-seconds:v1'
CREDENTIAL_REF = 'school:bailian:cn-beijing:default'
TOOLS = ('inspect_media', 'parse_document', 'transcribe_audio', 'inspect_visual', 'analyze_video')


class MaterialAuthorityUnavailable(Exception):
    pass


class MaterialLookupUnavailable(MaterialAuthorityUnavailable):
    pass


class PreparedExtractionInvocation:
    """Checked reference to a live preparation; not an extractor capability."""
    def __init__(self, path, invocation, context):
        from copy import deepcopy
        from adapters.secretary_school.broker import BrokerClient
        if (type(invocation) is not dict or set(invocation) != {'handle', 'preparation'} or
                type(invocation['handle']) is not str or len(invocation['handle']) != 64 or
                type(invocation['preparation']) is not dict):
            raise PermissionError('extraction_preparation_required')
        prep = invocation['preparation']
        if set(prep) not in ({'source_binding', 'material', 'processing_ticket', 'processing_binding'},
                             {'source_binding', 'material', 'processing_ticket', 'processing_binding', 'action'}):
            raise PermissionError('extraction_preparation_required')
        binding = prep['processing_binding']
        ProcessingBrokerAuthority._binding(binding)
        expected = context.to_dict()
        principal = binding['principal']
        if (binding['operation'] != 'transcribe_audio' or binding['material_ref'] != prep['material'] or
                binding['attempt_id'] != expected['attempt_id'] or
                any(principal[k] != expected[v] for k, v in (
                    ('owner','owner_ref'), ('chat','chat_id'), ('profile','profile_ref'),
                    ('host','host_ref'), ('task','task_ref')))):
            raise PermissionError('extraction_preparation_mismatch')
        self.client = BrokerClient(path, timeout=2)
        self.invocation = deepcopy(invocation)
        self.pid = os.getpid()
        self.check()

    def check(self):
        if os.getpid() != self.pid:
            raise PermissionError('extraction_process_changed')
        try:
            response = self.client.call_sync('native_extraction_check', self.invocation, {})
        except Exception:
            raise MaterialAuthorityUnavailable('extraction_preparation_unavailable') from None
        if response != {'status':'ok', 'data':{'allowed':True}}:
            raise PermissionError('current_extraction_preparation_required')


def same_native_original_audio(old, current):
    """Provenance match only; caller still checks fresh signed permissions."""
    try:
        a=MaterialRef.from_dict(old) if isinstance(old,dict) else old
        b=MaterialRef.from_dict(current) if isinstance(current,dict) else current
        a.validate();b.validate()
        return (a.kind==b.kind=='original' and a.mime==b.mime=='audio/wav' and a.sha256==b.sha256
                and a.source_ref.get('surface')=='school-lark' and b.source_ref.get('surface')=='school-lark')
    except (ValueError,TypeError,AttributeError,KeyError):
        return False


class MaterialReadGuard:
    """Real current Core decisions via the existing narrow broker, never a grant cache."""
    def __init__(self,path,envelope,*,tool,arguments,owner,chat):
        from adapters.secretary_school.broker import BrokerClient
        if (not isinstance(envelope,dict) or set(envelope)!={'payload','credential'} or
                not isinstance(envelope['payload'],dict)):
            raise PermissionError('native_material_envelope_required')
        payload=envelope['payload']
        if (payload.get('tool')!=tool or payload.get('arguments')!=arguments or
                not isinstance(payload.get('binding'),dict) or
                payload['binding'].get('owner')!=owner or payload['binding'].get('chat')!=chat):
            raise PermissionError('native_material_invocation_mismatch')
        self.client=BrokerClient(path,timeout=2)
        result=self._call('begin',envelope)
        self.binding=result['binding']
        self.query=dict(ticket=result['ticket'],binding=self.binding,
            material=payload['material'],action=payload['action'])

    def _call(self,operation,args):
        try:
            response=self.client.call_sync('material_'+operation,args,{})
        except Exception:
            raise MaterialAuthorityUnavailable('current_material_authority_unavailable') from None
        if response['status']=='unavailable':raise MaterialAuthorityUnavailable('current_material_authority_unavailable')
        if response['status']!='ok':raise PermissionError('current_material_authority_required')
        return response['data']

    def check(self,material):
        if material.to_dict()!=self.query['material'] or self._call('check',self.query).get('allowed') is not True:
            raise PermissionError('current_material_authority_required')

    def release(self):
        if self._call('release',self.query).get('allowed') is not True:
            raise PermissionError('current_material_authority_required')


@dataclass(frozen=True)
class ProcessingHostContext:
    """Trusted native caller identity, NOT a grant or an envelope parser.

    B07's host factory constructs this only from an authenticated/verified native
    invocation. No API here derives it from model arguments or unsigned payloads.
    """
    owner_ref: str
    chat_id: str
    profile_ref: str
    host_ref: str
    task_ref: str
    attempt_id: str

    def __post_init__(self):
        if not all(isinstance(value, str) and value.strip() for value in self.to_dict().values()):
            raise ValueError('trusted_processing_context_required')

    def to_dict(self):
        return {name: getattr(self, name) for name in (
            'owner_ref', 'chat_id', 'profile_ref', 'host_ref', 'task_ref', 'attempt_id')}


class ProcessingBrokerAuthority:
    """Frozen D-MM1 processing routes; no issuer/signing or ambient read grant."""

    class _Lifetime:
        """Host/invocation-local validity; never serialized or sent to the broker."""
        def __init__(self, ttl_s=600):
            if (type(ttl_s) not in (int, float) or not math.isfinite(ttl_s)
                    or not 0 < ttl_s <= 3600):
                raise ValueError('processing_grant_ttl_s_invalid')
            self._pid = os.getpid()
            self._deadline = time.monotonic() + ttl_s

        def check(self):
            if os.getpid() != self._pid:
                raise PermissionError('processing_process_changed')
            if time.monotonic() >= self._deadline:
                raise PermissionError('processing_grant_expired')

    def __init__(self, path, *, grant_ttl_s=600):
        from adapters.secretary_school.broker import BrokerClient
        if (not isinstance(path, str) or not path or not Path(path).is_absolute()
                or '..' in Path(path).parts or '\x00' in path):
            raise ValueError('processing_authority_broker_required')
        self._lifetime = self._Lifetime(grant_ttl_s)
        self.client = BrokerClient(path, timeout=2)

    @staticmethod
    def _binding(binding):
        if (not isinstance(binding, dict) or set(binding) != {
                'contract', 'principal', 'material_ref', 'operation',
                'arguments_sha256', 'attempt_id', 'store_epoch'}
                or binding['contract'] != 'MM-PROCESS/1'
                or binding['operation'] not in ('transcribe_audio', 'inspect_visual', 'parse_document')
                or not isinstance(binding['principal'], dict)
                or set(binding['principal']) != {'owner', 'chat', 'profile', 'host', 'task'}
                or not all(isinstance(v, str) and v.strip() for v in (
                    *binding['principal'].values(), binding['attempt_id'], binding['store_epoch']))
                or not isinstance(binding['arguments_sha256'], str)
                or len(binding['arguments_sha256']) != 64
                or any(c not in '0123456789abcdef' for c in binding['arguments_sha256'])):
            raise PermissionError('processing_binding_required')
        try:
            MaterialRef.from_dict(binding['material_ref']).validate()
        except (TypeError, ValueError, KeyError):
            raise PermissionError('processing_binding_required') from None

    def _call(self, operation, args):
        self._lifetime.check()
        try:
            # Frozen by T1: separate routes and an empty OUTER credential.
            # The native signed processing_issue credential is in envelope.
            response = self.client.call_sync('processing_' + operation, args, {})
        except Exception:
            raise MaterialAuthorityUnavailable('current_processing_authority_unavailable') from None
        self._lifetime.check()
        if not isinstance(response, dict) or 'data' not in response:
            raise MaterialAuthorityUnavailable('invalid_processing_authority_response')
        if response.get('status') == 'needs_authorization':
            raise PermissionError('current_processing_authority_required')
        if response.get('status') != 'ok' or not isinstance(response['data'], dict):
            raise MaterialAuthorityUnavailable('current_processing_authority_unavailable')
        return response['data']

    def begin(self, envelope, *, binding):
        from copy import deepcopy
        from .service import canonical
        self._binding(binding)
        if (not isinstance(envelope, dict) or set(envelope) != {'payload', 'credential'}
                or not isinstance(envelope['credential'], dict) or not envelope['credential']
                or not isinstance(envelope['payload'], dict)
                or set(envelope['payload']) != {'binding', 'allowed_actions', 'consent'}):
            raise PermissionError('signed_processing_envelope_required')
        payload = envelope['payload']
        actions = payload['allowed_actions']
        consent = payload['consent']
        if (canonical(payload['binding']) != canonical(binding)
                or not isinstance(actions, list)
                or any(action not in ('dispatch', 'resume', 'release') for action in actions)
                or len(actions) != len(set(actions))
                or not isinstance(consent, dict) or set(consent) != {'kind', 'event_id', 'action'}
                or consent['kind'] != 'explicit_processing_approval'
                or consent['action'] != binding['operation']
                or not isinstance(consent['event_id'], str) or not consent['event_id'].strip()):
            raise PermissionError('processing_envelope_binding_mismatch')
        # Shape/equality checks do not verify the credential or actual event.
        # Only the independent Core issuer may verify purpose=processing_issue.
        grant = self._call('begin', deepcopy(dict(envelope=envelope, binding=binding)))
        granted = grant.get('allowed_actions')
        if (not isinstance(granted, (list, tuple))
                or any(action not in actions for action in granted)):
            raise PermissionError('processing_consent_actions_widened')
        return grant

    def _decision(self, operation, *, ticket, binding, action):
        from copy import deepcopy
        self._binding(binding)
        if (not isinstance(ticket, str) or not ticket.strip()
                or action not in ('dispatch', 'resume', 'release')
                or operation == 'release' and action != 'release'):
            raise PermissionError('processing_action_denied')
        return self._call(operation, deepcopy(dict(ticket=ticket, binding=binding, action=action)))

    def check(self, *, ticket, binding, action):
        return self._decision('check', ticket=ticket, binding=binding, action=action)

    def release(self, *, ticket, binding, action='release'):
        return self._decision('release', ticket=ticket, binding=binding, action=action)


def _processing_host_ports(config, context):
    if context is None:
        return dict(processing_authority=None,
                    processing_gate='trusted_native_processing_context_unconfigured')
    if type(context) is not ProcessingHostContext:
        raise ValueError('trusted_processing_context_required')
    values = context.to_dict()
    expected = dict(owner_ref=config['owner'], chat_id=config['chat'],
                    profile_ref=config.get('profile_ref'), host_ref=config.get('host_ref'))
    if (not all(isinstance(value, str) and value.strip() for value in expected.values())
            or any(values[key] != value for key, value in expected.items())):
        raise PermissionError('processing_host_identity_mismatch')
    if config.get('task_ref') is not None and config['task_ref'] != context.task_ref:
        raise PermissionError('processing_host_task_mismatch')
    ttl = config.get('processing_grant_ttl_s', 600)
    return dict(values, processing_grant_ttl_s=ttl,
                processing_authority=ProcessingBrokerAuthority(
                    config.get('processing_authority_broker'), grant_ttl_s=ttl),
                processing_gate='broker_client_wired_native_issuer_unverified')


def private_root(root):
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError('invalid_private_root')
    info = root.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('invalid_private_root_permissions')
    return root


def read_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 32*1024*1024:
            raise ValueError('invalid_state_file')
        return json.load(stream)


def atomic_json(path, value, mode=0o600):
    path = Path(path)
    if path.is_symlink(): raise ValueError('symlink_state')
    fd, name = tempfile.mkstemp(prefix='.'+path.name+'-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), mode)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(name): os.unlink(name)


class State:
    """One serialized writer across child processes; durable replace + fsync."""
    def __init__(self, root, name):
        self.root = private_root(root)
        self.path = self.root / name
        self.lock = self.root / (name+'.lock')

    @contextmanager
    def transaction(self, default):
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise ValueError('invalid_state_lock')
            fcntl.flock(fd, fcntl.LOCK_EX)
            value = read_json(self.path) if self.path.exists() or self.path.is_symlink() else default()
            yield value
            atomic_json(self.path, value)
        finally:
            os.close(fd)


class MonthlyBudget:
    """Conservative reservations never refunded; filetrans rounds UP to seconds.

    Historical sync reservations still round to milliseconds; ledger units stay ms.

    Calendar is cn-beijing (Asia/Shanghai). Retain past buckets so clock rollback
    cannot reset limits. Failed/ambiguous requests consume their reservations.
    """
    def __init__(self, root, *, clock=None, recovery_guard=None):
        self.state = _domain_state(root, 'budget.json', recovery_guard)
        self.clock = clock or (lambda: datetime.now(ZoneInfo('Asia/Shanghai')))

    @staticmethod
    def empty(): return {'months':{}, 'attempts':{}, 'usage':{}, 'quota_blocked':False}

    @staticmethod
    def validate_state(value):
        if (not isinstance(value,dict) or set(value) != {'months','attempts','usage','quota_blocked'}
                or type(value['quota_blocked']) is not bool
                or any(not isinstance(value[k],dict) for k in ('months','attempts','usage'))):
            raise ValueError('invalid_budget_state')
        totals={}
        for attempt,row in value['attempts'].items():
            if not isinstance(attempt,str) or not isinstance(row,dict): raise ValueError('invalid_attempt')
            identity=row['identity']
            if (not isinstance(identity,list) or len(identity)!=3 or not isinstance(identity[0],str)
                    or identity[1] not in MODELS or type(identity[2]) is not int or identity[2]<0
                    or identity[1] in ('qwen3-asr-flash','qwen3-asr-flash-filetrans') and identity[2]<=0
                    or row['ref']!='reservation:'+attempt): raise ValueError('invalid_reservation')
            month=row['month']
            total=totals.setdefault(month,{'requests':0,'audio_ms':0})
            total['requests']+=1; total['audio_ms']+=identity[2]
        if totals != value['months'] or set(value['usage'])-set(value['attempts']):
            raise ValueError('budget_total_mismatch')
        for row in totals.values():
            if row['requests']>200 or row['audio_ms']>10800000: raise ValueError('invalid_budget_total')

    def reserve(self, *, task_ref, attempt_id, budget_ref, model_id, audio_seconds=0):
        if budget_ref != BUDGET_REF or model_id not in MODELS:
            raise BailianError('budget_scope_denied', 'needs_authorization')
        if not all(isinstance(v,str) and v.strip() for v in (task_ref, attempt_id)):
            raise BailianError('trusted_task_binding_required', 'needs_authorization')
        audio = model_id in ('qwen3-asr-flash','qwen3-asr-flash-filetrans')
        if (type(audio_seconds) not in (int,float) or not math.isfinite(audio_seconds)
                or audio_seconds < 0 or audio and audio_seconds <= 0):
            raise BailianError('audio_budget_duration_required', 'needs_authorization')
        milliseconds = (math.ceil(audio_seconds)*1000 if model_id == 'qwen3-asr-flash-filetrans'
                        else math.ceil(audio_seconds*1000)) if audio else 0
        identity = [task_ref,model_id,milliseconds]
        try:
            with self.state.transaction(self.empty) as value:
                self.validate_state(value)
                if value['quota_blocked']:
                    raise BailianError('budget_exhausted','needs_authorization')
                prior = value['attempts'].get(attempt_id)
                if prior:
                    if prior['identity'] != identity:
                        raise BailianError('attempt_binding_mismatch','needs_authorization')
                    return prior['ref']
                month = self.clock().astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m')
                bucket = value['months'].setdefault(month, {'requests':0, 'audio_ms':0})
                if bucket['requests'] >= 200 or bucket['audio_ms'] + milliseconds > 10800000:
                    raise BailianError('budget_exhausted', 'needs_authorization')
                bucket['requests'] += 1; bucket['audio_ms'] += milliseconds
                ref = 'reservation:'+attempt_id
                value['attempts'][attempt_id] = dict(identity=identity,ref=ref,month=month)
                return ref
        except BailianError: raise
        except Exception:
            raise BailianError('budget_unavailable','needs_authorization') from None

    def block_quota(self):
        with self.state.transaction(self.empty) as value:
            self.validate_state(value)
            value['quota_blocked'] = True

    def reserve_audio(self, **kwargs):
        return self.reserve(**kwargs)

    def claim_dispatch(self, attempt_id):
        if isinstance(self.state, _MMState):
            self.state.guard.require_dispatch(attempt_id)
        try:
            with self.state.transaction(self.empty) as value:
                self.validate_state(value)
                row=value['attempts'][attempt_id]
                if row.get('dispatch_claimed'):
                    raise BailianError('submission_unknown','unknown',ambiguous=True)
                row['dispatch_claimed']=True
        except BailianError: raise
        except Exception:
            raise BailianError('budget_unavailable','needs_authorization') from None

    def record_once(self, attempt_id, record):
        with self.state.transaction(self.empty) as value:
            self.validate_state(value)
            if attempt_id not in value['attempts']: raise ValueError('unreserved_attempt')
            value['usage'].setdefault(attempt_id, record)
        return 'usage:'+attempt_id

    def snapshot(self): return read_json(self.state.path)


class MaterialRegistry:
    """Trusted ingress port only, never exposed as an MCP tool.

    Full capability/v1 ref + owner must match the staged record. The model does
    not choose paths/categories; upstream ingress must register authorized bytes.
    """
    def __init__(self, root, owner, *, canonical_reads=False, recovery_guard=None):
        self.root, self.owner = private_root(root), owner
        self.canonical_reads=canonical_reads
        self.state = _domain_state(self.root, 'materials.json', recovery_guard)

    def register(self, ref: MaterialRef, content: bytes, *, category: str):
        ref.validate()
        if category not in CATEGORIES or hashlib.sha256(content).hexdigest() != ref.sha256:
            raise ValueError('material_registration_mismatch')
        filename = 'original-'+hashlib.sha256((self.owner+ref.blob_ref).encode()).hexdigest()
        path = self.root / filename
        # Content hash is part of the registered reference; changed bytes are rejected.
        with self.state.transaction(dict) as rows:
            row = dict(owner=self.owner, material=ref.to_dict(), filename=filename, category=category)
            old = rows.get(ref.blob_ref)
            if old is not None and old != row: raise PermissionError('material_binding_changed')
            if path.exists() or path.is_symlink():
                if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != ref.sha256:
                    raise PermissionError('original_changed')
            else:
                fd = os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd,'wb') as stream:
                    stream.write(content); stream.flush(); os.fsync(stream.fileno())
            rows[ref.blob_ref] = row
        return ref

    def row(self, ref):
        if self.canonical_reads:
            row=self._lookup_row(ref.blob_ref)
            if row is None or row['material']!=ref.to_dict():raise PermissionError('material_not_registered')
            return row
        try:
            rows = read_json(self.state.path)
            row = rows[ref.blob_ref]
            if row['owner'] != self.owner or row['material'] != ref.to_dict(): raise ValueError()
            filename = row['filename']
            if not isinstance(filename,str) or not filename.startswith('original-') or '/' in filename:
                raise ValueError()
            return row
        except Exception: raise PermissionError('material_not_registered') from None

    def resolve(self, ref): return self.root / self.row(ref)['filename']

    def _lookup_row(self, blob_ref):
        """Known absence requires a readable, valid catalogue owned by this host.

        This restores identity only. It never restores permission or chooses a
        revision from a content hash, filename or the model's request.
        """
        try:
            private_root(self.root)
            rows=read_json(self.state.path)
            if not isinstance(rows,dict):raise ValueError('invalid_material_catalogue')
            selected=None
            for key,row in rows.items():
                if (not isinstance(row,dict) or set(row)!={'owner','material','filename','category'}
                        or row['owner']!=self.owner or row['category'] not in CATEGORIES):
                    raise ValueError('invalid_material_catalogue')
                ref=MaterialRef.from_dict(row['material']);ref.validate()
                expected='original-'+hashlib.sha256((self.owner+ref.blob_ref).encode()).hexdigest()
                if key!=ref.blob_ref or row['filename']!=expected:
                    raise ValueError('invalid_material_catalogue')
                if key==blob_ref:selected=row
            return selected
        except Exception:
            raise MaterialLookupUnavailable('material_catalogue_unavailable') from None

    def lookup(self,blob_ref):
        row=self._lookup_row(blob_ref)
        return None if row is None else MaterialRef.from_dict(row['material'])

    def resolve_canonical(self,ref):
        exact=self.lookup(ref.blob_ref)
        if exact is None or exact!=ref:raise PermissionError('material_not_registered')
        return self.root / ('original-'+hashlib.sha256((self.owner+ref.blob_ref).encode()).hexdigest())

    def content(self, ref):
        from .intake import _load_material
        raw, _, gaps = _load_material(ref,host_ctx={'blob_root':self.root,'resolve_blob':self.resolve})
        if gaps: raise PermissionError('material_type_mismatch')
        return raw

    def audio_profile(self, ref):
        # Standard-library WAV support; compressed audio needs an explicit media port.
        if ref.mime.split(';')[0] != 'audio/wav':
            from .media import MediaTools
            profile=MediaTools(self).probe(ref)
            return {'duration_s':profile['duration_s'], 'track_ids':[r['track_id'] for r in profile['audio_tracks']]}
        with wave.open(io.BytesIO(self.content(ref))) as stream:
            return {'duration_s':stream.getnframes()/stream.getframerate(), 'track_ids':[0]}

    def audio_upload(self, ref, track_id):
        """One registered original, one explicitly selected track; no hosting.

        Avoid decoding 30-120 minutes into an unbounded PCM buffer. For compressed
        multitrack sources, extraction needs a separately bounded host port.
        """
        profile = self.audio_profile(ref)
        if profile['track_ids'] != [track_id]:
            raise PermissionError('filetrans_single_track_required')
        raw = self.content(ref)
        suffix = {'audio/wav': '.wav', 'audio/mpeg': '.mp3',
                  'audio/flac': '.flac', 'application/ogg': '.ogg', 'audio/ogg': '.ogg'}.get(ref.mime.split(';')[0])
        if suffix is None: raise PermissionError('audio_material_required')
        return {'content': raw, 'filename': 'audio'+suffix, 'mime': ref.mime}

    def audio_source(self, ref, track_id, *, asynchronous):
        if asynchronous: raise PermissionError('audio_hosting_unavailable')
        if ref.mime.split(';')[0] != 'audio/wav':
            from .media import MediaTools
            raw=MediaTools(self).decode_audio(ref,track_id)
        else:
            if track_id != 0: raise PermissionError('audio_track_denied')
            raw=self.content(ref)
        return 'data:audio/wav;base64,'+base64.b64encode(raw).decode('ascii')


class JobStore:
    def __init__(self, root): self.state = State(root,'jobs.json')
    def create(self, job: ProviderJob, metadata: dict) -> bool:
        with self.state.transaction(dict) as rows:
            if job.attempt_id in rows: return False
            rows[job.attempt_id] = [job.to_dict(), metadata]
            return True
    def load(self, attempt_id):
        with self.state.transaction(dict) as rows:
            row = rows.get(attempt_id)
            return (ProviderJob.from_dict(row[0]),row[1]) if row else None
    def save(self, job: ProviderJob, metadata: dict) -> None:
        with self.state.transaction(dict) as rows:
            if job.attempt_id not in rows: raise ValueError('attempt_missing')
            rows[job.attempt_id] = [job.to_dict(),metadata]


class MMRecoveryError(Exception):
    """Host-only fixed gaps; never carries provider content or exception text."""
    def __init__(self, gap, status='unavailable'):
        self.gap, self.status = gap, status
        super().__init__(gap)


@dataclass(frozen=True)
class MMOperation:
    store_id: str
    store_epoch: str
    operation_id: str
    attempt_id: str


@dataclass(eq=False, frozen=True)
class FenceTicket:
    store_id: str
    store_epoch: str
    recovery_id: str
    _guard: object
    _active: bool = True


@dataclass(eq=False, frozen=True)
class RestoreTicket:
    store_id: str
    store_epoch: str
    recovery_id: str
    _guard: object
    _files: tuple


@dataclass(eq=False, frozen=True)
class ReadyReceipt:
    store_id: str
    store_epoch: str
    recovery_id: str
    authority_revision: str
    _guard: object


_local = threading.local()


@contextmanager
def _file_lock(path, exclusive=True, *, wait=True, deadline=None):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise MMRecoveryError('mm_control_unavailable')
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if deadline is None:
            fcntl.flock(fd, flags if wait else flags | fcntl.LOCK_NB)
        else:
            # Always allow an immediate attempt, including fail-closed cleanup
            # after the deadline. Never block in flock beyond remaining time.
            while True:
                try:
                    fcntl.flock(fd, flags | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining=deadline-time.monotonic()
                    if not wait or remaining<=0:raise MMRecoveryError('mm_snapshot_busy') from None
                    time.sleep(min(.01,remaining))
        yield fd
    finally:
        os.close(fd)


class MMRecoveryGuard:
    """Explicit host binding outside the restored root.

    control_root must never be copied/restored with root. initialize_live is a
    host bootstrap for a pristine store only. There is deliberately no adoption
    of existing/legacy state as its own current authority. All supported writers
    share lifecycle.lock and writers.lock. Direct filesystem mutation or a
    generic JobStore pointed at an MM root is not a supported writer.
    """
    def __init__(self, root, *, control_root=None):
        self.root = private_root(root)
        self.control_root = private_root(control_root) if control_root is not None else None
        if self.control_root is not None:
            if self.control_root == self.root or self.root in self.control_root.parents:
                raise ValueError('mm_control_must_not_be_restored')
            self.control = State(self.control_root, 'mm-control.json')
        else:
            self.control = None
        self._tickets = set()

    def _identity(self):
        info = self.root.stat()
        return [str(self.root), info.st_dev, info.st_ino]

    def _head(self):
        if self.control is None:
            raise MMRecoveryError('mm_current_submission_authority_unavailable')
        try:
            head = read_json(self.control.path)
            if (not isinstance(head, dict) or head.get('binding') != self._identity()
                    or not isinstance(head.get('store_id'),str) or not head['store_id']
                    or not isinstance(head.get('store_epoch'),str) or not head['store_epoch']
                    or head.get('state') not in ('READY','QUIESCING','FROZEN','QUARANTINED',
                                               'RECONCILING','READY_TO_ACTIVATE')
                    or not isinstance(head.get('attempts'),dict) or not isinstance(head.get('leases'),dict)
                    or not isinstance(head.get('current_files'),dict)):
                raise ValueError()
            pending=head.get('restore_pending',{})
            if (not isinstance(pending,dict) or any(
                    not isinstance(name,str) or Path(name).name!=name
                    or not (name in ('jobs.json','materials.json','budget.json')
                            or name.startswith(('original-','result-')))
                    or not isinstance(row,dict) or set(row)!={'sha256','size'}
                    or not isinstance(row['sha256'],str) or len(row['sha256'])!=64
                    or any(c not in '0123456789abcdef' for c in row['sha256'])
                    or type(row['size']) is not int or row['size']<0
                    for name,row in pending.items()) or pending and head['state']=='READY'):
                raise ValueError()
            return head
        except Exception:
            raise MMRecoveryError('mm_current_submission_authority_unavailable') from None

    @contextmanager
    def _control(self, *, deadline=None):
        if self.control is None:self._head()
        # MM-specific bounded control admission; generic State is unchanged.
        with _file_lock(self.control.lock,deadline=deadline):
            value=self._head()
            yield value
            atomic_json(self.control.path,value)

    def _key(self):
        return str(self.control_root), str(self.root)

    def _current(self):
        return getattr(_local, 'leases', {}).get(self._key())

    def initialize_live(self):
        if self.control is None:
            raise MMRecoveryError('mm_current_submission_authority_unavailable')
        with _file_lock(self.control_root/'lifecycle.lock'):
            with self.control.transaction(dict) as head:
                if head or any((self.root/name).exists() or (self.root/name).is_symlink()
                               for name in ('jobs.json','budget.json','materials.json','mm-domain.json')):
                    raise MMRecoveryError('mm_live_bootstrap_requires_pristine_store')
                if any(self.root.glob('original-*')) or any(self.root.glob('result-*')):
                    raise MMRecoveryError('mm_live_bootstrap_requires_pristine_store')
                for name,value in (('jobs.json',{}),('materials.json',{}),('budget.json',MonthlyBudget.empty())):
                    atomic_json(self.root/name,value)
                atomic_json(self.root/'mm-domain.json', {'contract':'mm-lifecycle/1'})
                head.update(binding=self._identity(),store_id=uuid.uuid4().hex,store_epoch=uuid.uuid4().hex,
                    state='READY',recovery_id=None,attempts={},leases={},current_files=self._files(),
                    authority_revision=uuid.uuid4().hex,restore_pending={})
        return self.status()

    @contextmanager
    def _lease(self, kind, attempt_id=''):
        if self.control is None: self._head()
        try:
            with _file_lock(self.control_root/'lifecycle.lock',exclusive=False,wait=False) as lifecycle_fd:
                operation_id=uuid.uuid4().hex
                with _file_lock(self.control_root/('lease-'+operation_id+'.lock')) as lease_fd:
                    # Serialize admission validation with all domain writers,
                    # not with provider RPC. Target files cannot self-certify a
                    # silently replaced/rolled-back root as current authority.
                    with _file_lock(self.control_root/'writers.lock'):
                        problem=None
                        with self._control() as head:
                            if head['state']!='READY': raise MMRecoveryError('mm_recovery_quarantined')
                            epoch=head['store_epoch']
                        # lifecycle/writers protect the bytes. Slow material
                        # hashing must not block drain's control transaction.
                        try:files=self._files()
                        except MMRecoveryError:problem='mm_snapshot_reference_missing'
                        with self._control() as head:
                            if head['store_epoch']!=epoch:raise MMRecoveryError('mm_recovery_fence_changed')
                            if head['state']!='READY':raise MMRecoveryError('mm_recovery_quarantined')
                            if not problem and files!=head['current_files']:problem='mm_reconciliation_required'
                            if problem:
                                head['state']='QUARANTINED'
                            else:
                                op=MMOperation(head['store_id'],head['store_epoch'],operation_id,attempt_id)
                                head['leases'][operation_id]=dict(epoch=op.store_epoch,kind=kind,provider=False,publication=False)
                        if problem:raise MMRecoveryError(problem)
                    leases=getattr(_local,'leases',None)
                    if leases is None: leases=_local.leases={}
                    leases[self._key()]=op
                    capfds=getattr(_local,'capfds',None)
                    if capfds is None: _local.capfds=capfds={}
                    capfds[self._key()]=dict(lifecycle=lifecycle_fd,lease=lease_fd,delegated=False)
                    try:
                        yield op
                    finally:
                        delegated=capfds.pop(self._key(),{}).get('delegated',False)
                        leases.pop(self._key(),None)
                        if not delegated:
                            with self._control() as head:
                                head['leases'].pop(operation_id,None)
        except BlockingIOError:
            raise MMRecoveryError('mm_recovery_quarantined') from None

    def assert_epoch(self, epoch, *, ready=False):
        head=self._head()
        if head['store_epoch']!=epoch: raise MMRecoveryError('mm_recovery_fence_changed')
        if head['state'] not in (('READY',) if ready else ('READY','QUIESCING')):
            raise MMRecoveryError('mm_recovery_quarantined')

    @contextmanager
    def operation(self, *, attempt_id, kind):
        if kind not in ('start','resume') or not isinstance(attempt_id,str) or not attempt_id:
            raise ValueError('invalid_mm_operation')
        if self._current() is not None: raise MMRecoveryError('mm_nested_operation')
        with self._lease(kind,attempt_id) as op:
            name='attempt-'+hashlib.sha256(attempt_id.encode()).hexdigest()+'.lock'
            with _file_lock(self.control_root/name) as attempt_fd:
                self.assert_epoch(op.store_epoch)
                _local.capfds[self._key()]['attempt']=attempt_fd
                try: yield op
                finally: _local.capfds[self._key()].pop('attempt',None)

    def duplicate_publication_guards(self):
        """Host-only copies of the *held* open-file descriptions; caller closes.

        SCM_RIGHTS transfers descriptions, not integer identity. Closing any
        one copy never calls LOCK_UN; the final close releases kernel locks.
        Only valid inside current publication after all original checks.
        """
        op=self._current()
        if op is None: raise MMRecoveryError('mm_operation_required')
        with self._control() as head:
            row=head['leases'].get(op.operation_id,{})
            if head['store_epoch']!=op.store_epoch or head['state']!='READY' or row.get('publication') is not True:
                raise MMRecoveryError('mm_result_release_quiescing')
        fds=getattr(_local,'capfds',{}).get(self._key(),{})
        if not {'lifecycle','lease','attempt','delegated'} <= set(fds):raise MMRecoveryError('mm_operation_required')
        result=[]
        try:
            for name in ('lifecycle','lease','attempt'):
                result.append(os.dup(fds[name]))
            fds['delegated']=True
            return tuple(result)
        except BaseException:
            for fd in result: os.close(fd)
            raise

    def duplicate_guard_bundle(self):
        """Duplicate lifecycle, lease, attempt and currently held writer OFDs."""
        fds=getattr(_local,'capfds',{}).get(self._key(),{})
        if 'writer' not in fds:raise MMRecoveryError('mm_writer_required')
        result=list(self.duplicate_publication_guards())
        try:
            result.append(os.dup(fds['writer']))
            return tuple(result)
        except BaseException:
            for fd in result:os.close(fd)
            raise

    @contextmanager
    def writer(self):
        if self._current() is None:
            with self._lease('writer'):
                with self.writer(): yield
            return
        op=self._current()
        self.assert_epoch(op.store_epoch)
        depths=getattr(_local,'writers',None)
        if depths is None: depths=_local.writers=set()
        if self._key() in depths:
            yield
            return
        with _file_lock(self.control_root/'writers.lock') as writer_fd:
            depths.add(self._key())
            capfds=getattr(_local,'capfds',{}).get(self._key(),{})
            capfds['writer']=writer_fd
            try:
                self.assert_epoch(op.store_epoch)
                yield
                files=self._files()
                head=self._head()
                if head['store_epoch']!=op.store_epoch: raise MMRecoveryError('mm_recovery_fence_changed')
                if files!=head['current_files']:
                    with self._control() as head:
                        if head['store_epoch']!=op.store_epoch: raise MMRecoveryError('mm_recovery_fence_changed')
                        head['current_files']=files
                        head['authority_revision']=uuid.uuid4().hex
            finally:
                capfds.pop('writer',None)
                depths.discard(self._key())

    def authorize_attempt(self, attempt_id):
        """Host-only durable issuance, never an MCP/model argument."""
        if not isinstance(attempt_id,str) or not attempt_id:raise ValueError('invalid_attempt')
        with self.writer():
            with self._control() as head:
                if head['state']!='READY':raise MMRecoveryError('mm_recovery_quarantined')
                head['attempts'].setdefault(attempt_id, {'claimed':False})

    def claim_dispatch(self, attempt_id):
        op=self._current()
        if op is None or op.attempt_id!=attempt_id:
            raise MMRecoveryError('mm_operation_required')
        with self._control() as head:
            if head['store_epoch']!=op.store_epoch:raise MMRecoveryError('mm_recovery_fence_changed')
            row=head['attempts'].get(attempt_id)
            if row is None:raise MMRecoveryError('mm_host_attempt_required','needs_authorization')
            if row.get('claimed') is not False:raise MMRecoveryError('submission_unknown','unknown')
            row['claimed']=True

    def require_dispatch(self, attempt_id):
        op=self._current()
        if op is None or op.attempt_id!=attempt_id:
            raise BailianError('mm_operation_required')
        self.assert_epoch(op.store_epoch)
        if self._head()['attempts'].get(attempt_id,{}).get('claimed') is not True:
            raise BailianError('mm_host_attempt_required','needs_authorization')

    @contextmanager
    def provider_call(self):
        op=self._current()
        if op is None:raise MMRecoveryError('mm_operation_required')
        with self._control() as head:
            if head['store_epoch']!=op.store_epoch:raise MMRecoveryError('mm_recovery_fence_changed')
            if head['state']!='READY':raise MMRecoveryError('mm_recovery_quarantined')
            head['leases'][op.operation_id]['provider']=True
        try:yield
        finally:
            with self._control() as head:
                if head['store_epoch']!=op.store_epoch:raise MMRecoveryError('mm_recovery_fence_changed')
                head['leases'][op.operation_id]['provider']=False

    @contextmanager
    def publication(self, epoch):
        op=self._current()
        if op is None:raise MMRecoveryError('mm_operation_required')
        with self._control() as head:
            if head['store_epoch']!=epoch:raise MMRecoveryError('mm_recovery_fence_changed')
            if head['state']!='READY':raise MMRecoveryError('mm_result_release_quiescing')
            head['leases'][op.operation_id]['publication']=True
        try:yield
        finally:
            if not getattr(_local,'capfds',{}).get(self._key(),{}).get('delegated',False):
                with self._control() as head:
                    if head['store_epoch']!=epoch:raise MMRecoveryError('mm_recovery_fence_changed')
                    head['leases'][op.operation_id]['publication']=False

    def status(self):
        try:
            with self._control() as head:
                for key in list(head['leases']):
                    try:
                        with _file_lock(self.control_root/('lease-'+key+'.lock'),wait=False):
                            head['leases'].pop(key)
                    except BlockingIOError:pass
                return dict(domain='multimodal',store_id=head['store_id'],store_epoch=head['store_epoch'],
                    state=head['state'],recovery_id=head['recovery_id'],authority_state='current',
                    active_provider_calls=sum(r['provider'] for r in head['leases'].values()),
                    active_publications=sum(r['publication'] for r in head['leases'].values()),
                    active_operations=len(head['leases']),
                    blockers=([] if head['state']=='READY' else ['mm_recovery_quarantined'])+
                        (['mm_restore_commit_incomplete'] if head.get('restore_pending') else []))
        except MMRecoveryError:
            return dict(domain='multimodal',store_id=None,store_epoch=None,state='QUARANTINED',
                recovery_id=None,authority_state='unavailable',active_provider_calls=None,
                active_publications=None,active_operations=None,
                blockers=['mm_current_submission_authority_unavailable'])

    def _files(self):
        """Bound filenames + byte commitments. No auth/locks/leases in packages."""
        try:
            jobs=read_json(self.root/'jobs.json')
            materials=read_json(self.root/'materials.json')
            budget=read_json(self.root/'budget.json');MonthlyBudget.validate_state(budget)
            if not isinstance(jobs,dict) or not isinstance(materials,dict):raise ValueError()
            names={'jobs.json','materials.json','budget.json'}
            for row in materials.values():
                ref=MaterialRef.from_dict(row['material']);ref.validate()
                name=row['filename']
                expected='original-'+hashlib.sha256((row['owner']+ref.blob_ref).encode()).hexdigest()
                if name!=expected:raise ValueError()
                raw=self._bytes(name)
                if hashlib.sha256(raw).hexdigest()!=ref.sha256:raise ValueError()
                names.add(name)
            for key,row in jobs.items():
                job=ProviderJob.from_dict(row[0]);job.validate()
                if key!=job.attempt_id or not isinstance(row[1],dict):raise ValueError()
                for field in ('material_ref','source_material_ref'):
                    if row[1].get(field) is not None:
                        ref=MaterialRef.from_dict(row[1][field]);ref.validate()
                        if materials.get(ref.blob_ref,{}).get('material')!=ref.to_dict():raise ValueError()
                for ref in job.artifact_refs:
                    if not ref.startswith('blob:result-'):raise ValueError()
                    names.add(ref.removeprefix('blob:'))
                for ref in job.usage_refs:
                    if ref!='usage:'+key or key not in budget['usage']:raise ValueError()
            # ACKed artifacts can precede saving their reference. Keep these
            # private orphans too; their idempotency must survive recovery.
            names.update(path.name for path in self.root.glob('result-*'))
            return {name:dict(sha256=hashlib.sha256(raw).hexdigest(),size=len(raw))
                    for name in sorted(names) for raw in (self._bytes(name),)}
        except Exception:
            raise MMRecoveryError('mm_snapshot_reference_missing') from None

    def _bytes(self, name):
        if not isinstance(name,str) or Path(name).name!=name or name in ('.','..'):
            raise ValueError('invalid_snapshot_reference')
        fd=os.open(self.root/name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError()
            return stream.read()

    @contextmanager
    def snapshot_fence(self, *, recovery_id, expected_epoch, mode, deadline):
        if mode not in ('reject','drain') or not isinstance(recovery_id,str) or not recovery_id:
            raise ValueError('invalid_snapshot_request')
        if type(deadline) not in (int,float) or not math.isfinite(deadline):raise ValueError('invalid_deadline')
        if self._current() is not None:raise MMRecoveryError('mm_snapshot_busy')
        control_deadline=deadline if mode=='drain' else time.monotonic()
        with self._control(deadline=control_deadline) as head:
            if mode=='drain' and time.monotonic()>=deadline:raise MMRecoveryError('mm_snapshot_busy')
            if head['store_epoch']!=expected_epoch:raise MMRecoveryError('mm_recovery_fence_changed')
            if head['state']!='READY':raise MMRecoveryError('mm_recovery_quarantined')
            head.update(state='QUIESCING',recovery_id=recovery_id)
        ticket=None
        lock=None
        acquired=False
        fence_epoch=expected_epoch
        try:
            while True:
                if mode=='drain' and time.monotonic()>=deadline:
                    raise MMRecoveryError('mm_snapshot_busy')
                lock=_file_lock(self.control_root/'lifecycle.lock',wait=False)
                try:
                    lock.__enter__();acquired=True;break
                except BlockingIOError:
                    if mode=='reject' or time.monotonic()>=deadline:raise MMRecoveryError('mm_snapshot_busy') from None
                    time.sleep(min(.01,max(0,deadline-time.monotonic())))
            with self._control(deadline=control_deadline) as head:
                if mode=='drain' and time.monotonic()>=deadline:raise MMRecoveryError('mm_snapshot_busy')
                if (head['store_epoch']!=expected_epoch or head['state']!='QUIESCING'
                        or head['recovery_id']!=recovery_id):
                    raise MMRecoveryError('mm_recovery_fence_changed')
                # A process may have crashed without deleting its lease. The
                # exclusive flock, not persisted counters, proves drain.
                head['leases'].clear()
                fence_epoch=uuid.uuid4().hex
                head.update(state='FROZEN',store_epoch=fence_epoch)
            ticket=FenceTicket(head['store_id'],fence_epoch,recovery_id,self)
            self._tickets.add(ticket)
            yield ticket
        finally:
            if ticket is not None:
                object.__setattr__(ticket,'_active',False);self._tickets.discard(ticket)
            # Same live epoch only; never remove restore quarantine here.
            try:
                with self._control(deadline=control_deadline) as head:
                    if head['store_epoch']==fence_epoch and head['recovery_id']==recovery_id and head['state'] in ('QUIESCING','FROZEN'):
                        head.update(state='READY',recovery_id=None)
            finally:
                # Cleanup timeout leaves admission closed; a fresh host restore
                # can take over once the control/lifecycle locks are available.
                if acquired:lock.__exit__(None,None,None)

    def snapshot_manifest(self, ticket):
        if not isinstance(ticket,FenceTicket) or ticket not in self._tickets or not ticket._active:
            raise MMRecoveryError('mm_invalid_fence_ticket')
        head=self._head()
        if head['state']!='FROZEN' or head['store_epoch']!=ticket.store_epoch:
            raise MMRecoveryError('mm_recovery_fence_changed')
        try:
            files=self._files()
            if files!=head['current_files']:raise MMRecoveryError('mm_reconciliation_required')
        except MMRecoveryError:
            # A failed copy is reversible; unresolved target corruption is not.
            # Context exit must not reopen admission for this broken live root.
            with self._control() as current:
                if current['store_epoch']==ticket.store_epoch:current['state']='QUARANTINED'
            raise
        jobs=read_json(self.root/'jobs.json')
        return dict(contract='mm-snapshot/1',domain='multimodal',store_id=head['store_id'],
            store_epoch=head['store_epoch'],files=files,
            dispatch_claimed_attempts=sorted(k for k,row in head['attempts'].items() if row.get('claimed')),
            remote_pending_attempts=sorted(k for k,row in jobs.items()
                if row[0]['provider_job_id'] and row[0]['state'] in ('accepted','running','unknown')))

    def begin_restore(self, *, recovery_id, snapshot_manifest):
        if self._current() is not None:raise MMRecoveryError('mm_snapshot_busy')
        if not isinstance(recovery_id,str) or not recovery_id:raise ValueError('invalid_recovery_id')
        if not isinstance(snapshot_manifest,dict) or snapshot_manifest.get('contract')!='mm-snapshot/1':
            raise MMRecoveryError('mm_invalid_snapshot_manifest')
        try:
            # Copy immutable commitments into the host-only ticket. Later
            # mutations of the caller's manifest cannot authorize other bytes.
            files=tuple((name,row['sha256'],row['size']) for name,row in snapshot_manifest['files'].items())
            if any(not isinstance(name,str) or Path(name).name!=name or name in ('.','..')
                    or not isinstance(digest,str) or len(digest)!=64
                    or any(c not in '0123456789abcdef' for c in digest)
                    or type(size) is not int or size<0 for name,digest,size in files):raise ValueError()
        except (KeyError,TypeError,AttributeError,ValueError):
            raise MMRecoveryError('mm_invalid_snapshot_manifest') from None
        with self._control() as head:
            if head['state']=='QUIESCING' and head['recovery_id']!=recovery_id:
                raise MMRecoveryError('mm_recovery_quarantined')
            if snapshot_manifest.get('store_id')!=head['store_id']:raise MMRecoveryError('mm_authority_binding_mismatch')
            if head['state']=='READY':head.update(state='QUIESCING',recovery_id=recovery_id)
            expected=(head['store_id'],head['store_epoch'],head['state'],head['recovery_id'])
        try:
            with _file_lock(self.control_root/'lifecycle.lock',wait=False):
                with self._control() as head:
                    if expected!=(head['store_id'],head['store_epoch'],head['state'],head['recovery_id']):
                        raise MMRecoveryError('mm_recovery_fence_changed')
                    # Current external authority + exclusive fence, never a
                    # serialized ticket, permits reissuing after crash/abort.
                    # Do not clear restore_pending: a new epoch/host does not
                    # complete the old writer's replacement barriers.
                    head.update(state='QUARANTINED',store_epoch=uuid.uuid4().hex,leases={},recovery_id=recovery_id)
                    ticket=RestoreTicket(head['store_id'],head['store_epoch'],recovery_id,self,files)
                self._tickets={ticket}
                return ticket
        except BlockingIOError:
            # An active/unknown writer remains a blocker, never automatic READY.
            raise MMRecoveryError('mm_snapshot_busy') from None

    def _restore_ticket(self,ticket,states,head=None):
        if head is None:head=self._head()
        if (ticket not in self._tickets or ticket._guard is not self
                or ticket.store_id!=head['store_id'] or ticket.store_epoch!=head['store_epoch']
                or ticket.recovery_id!=head['recovery_id']
                or head['state'] not in states):raise MMRecoveryError('mm_invalid_restore_ticket')
        return head

    def restore_copy(self, ticket, rel_path, src):
        """Copy one snapshot file under the recovery lifecycle fence.

        Hosts must use this port for every restore write, never unlink/copy
        directly into root. Ticket admission precedes all source/target opens;
        the exclusive fence covers copying, fsync, replacement and readback.
        Before replace, failure preserves the original target. After replace,
        failure may have changed the target; no rollback is promised. A durable
        external restore_pending record precedes replace and survives takeover.
        Retry this port with a valid ticket and verified source to complete all
        barriers and clear that file's record; reconcile/activate cannot clear it.
        O_NOFOLLOW protects the source leaf only. Hosts must provide a trusted
        package path, including its ancestors, for the duration of the copy.
        No whole-store readiness is implied: reconcile/activate remain required.
        """
        if not isinstance(ticket,RestoreTicket):raise MMRecoveryError('mm_invalid_restore_ticket')
        if self._current() is not None:raise MMRecoveryError('mm_snapshot_busy')
        if self.control is None:self._head()
        try:
            with _file_lock(self.control_root/'lifecycle.lock',wait=False):
                self._restore_ticket(ticket,('QUARANTINED',))
                if (not isinstance(rel_path,str) or Path(rel_path).name!=rel_path
                        or not (rel_path in ('jobs.json','materials.json','budget.json')
                                or rel_path.startswith(('original-','result-')))):
                    raise MMRecoveryError('mm_invalid_snapshot_reference')
                expected=next(((digest,size) for name,digest,size in ticket._files if name==rel_path),None)
                if expected is None:raise MMRecoveryError('mm_invalid_snapshot_reference')
                temporary=None
                try:
                    source_fd=os.open(src,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    with os.fdopen(source_fd,'rb') as source:
                        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):raise ValueError()
                        fd,temporary=tempfile.mkstemp(prefix='.mm-restore-',dir=self.root)
                        with os.fdopen(fd,'w+b') as target:
                            shutil.copyfileobj(source,target)
                            size=target.tell();target.flush();os.fsync(target.fileno());target.seek(0)
                            digest=hashlib.file_digest(target,'sha256').hexdigest()
                            if (digest,size)!=expected:raise MMRecoveryError('mm_snapshot_reference_missing')
                        self._restore_ticket(ticket,('QUARANTINED',))
                        if (self.root/rel_path).is_symlink():raise ValueError()
                        # Write-ahead debt, durably outside the restored root.
                        # A crash immediately after replace must remain visible
                        # to a new host; recording only in except is too late.
                        with self._control() as head:
                            self._restore_ticket(ticket,('QUARANTINED',),head)
                            head.setdefault('restore_pending',{})[rel_path]=dict(sha256=expected[0],size=expected[1])
                        os.replace(temporary,self.root/rel_path)
                        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY)
                        try:os.fsync(fd)
                        finally:os.close(fd)
                        raw=self._bytes(rel_path)
                        if (hashlib.sha256(raw).hexdigest(),len(raw))!=expected:
                            raise MMRecoveryError('mm_snapshot_reference_missing')
                        # Clear only after temporary-file fsync, verification,
                        # replace, data-directory fsync and target readback.
                        with self._control() as head:
                            self._restore_ticket(ticket,('QUARANTINED',),head)
                            del head['restore_pending'][rel_path]
                except MMRecoveryError:raise
                except (OSError,ValueError,TypeError):
                    raise MMRecoveryError('mm_snapshot_reference_missing') from None
                finally:
                    if temporary is not None and os.path.exists(temporary):os.unlink(temporary)
        except BlockingIOError:
            raise MMRecoveryError('mm_snapshot_busy') from None

    def reconcile(self, ticket):
        if not isinstance(ticket,RestoreTicket):raise MMRecoveryError('mm_invalid_restore_ticket')
        with _file_lock(self.control_root/'lifecycle.lock',wait=False):
            with self._control() as head:
                self._restore_ticket(ticket,('QUARANTINED',),head)
                if head.get('restore_pending'):raise MMRecoveryError('mm_restore_commit_incomplete')
                head['state']='RECONCILING'
            try:
                files=self._files()
                with self._control() as head:
                    self._restore_ticket(ticket,('RECONCILING',),head)
                    if head.get('restore_pending'):raise MMRecoveryError('mm_restore_commit_incomplete')
                    if files!=head['current_files']:raise MMRecoveryError('mm_reconciliation_required')
                    head['state']='READY_TO_ACTIVATE'
                    receipt=ReadyReceipt(head['store_id'],head['store_epoch'],head['recovery_id'],head['authority_revision'],self)
                self._tickets.add(receipt)
                return receipt
            except Exception:
                with self._control() as head:
                    # A stale operation must never change a newer recovery.
                    if (head['store_epoch']==ticket.store_epoch and head['recovery_id']==ticket.recovery_id
                            and head['state']=='RECONCILING'):head['state']='QUARANTINED'
                raise

    def activate(self, receipt):
        if not isinstance(receipt,ReadyReceipt):raise MMRecoveryError('mm_invalid_ready_receipt')
        with _file_lock(self.control_root/'lifecycle.lock',wait=False):
            head=self._restore_ticket(receipt,('READY_TO_ACTIVATE',))
            if head.get('restore_pending'):
                with self._control() as head:
                    self._restore_ticket(receipt,('READY_TO_ACTIVATE',),head)
                    head['state']='QUARANTINED'
                raise MMRecoveryError('mm_restore_commit_incomplete')
            try:files=self._files()
            except MMRecoveryError:
                with self._control() as head:
                    self._restore_ticket(receipt,('READY_TO_ACTIVATE',),head)
                    head['state']='QUARANTINED'
                raise
            problem=None
            with self._control() as head:
                self._restore_ticket(receipt,('READY_TO_ACTIVATE',),head)
                if head.get('restore_pending'):problem='mm_restore_commit_incomplete'
                elif head['authority_revision']!=receipt.authority_revision or files!=head['current_files']:
                    problem='mm_reconciliation_required'
                if problem:head['state']='QUARANTINED'
                else:head.update(state='READY',recovery_id=None)
            if problem:raise MMRecoveryError(problem)
            self._tickets={t for t in self._tickets if t.store_epoch!=receipt.store_epoch}
            self._activated_receipt=(receipt,None)
        return self.status()

    def quarantine(self, receipt):
        """Revoke this guard's latest activation; retries keep its revoked epoch.

        Receipt identity and the resulting quarantine epoch live only in this
        guard. Restarting requires a fresh restore/reconcile/activate cycle.
        Keep this separate from _tickets so activation still revokes abort and
        restore authority exactly as before; no persistent head fields change.
        """
        if (not isinstance(receipt,ReadyReceipt) or receipt._guard is not self
                or getattr(self,'_activated_receipt',(None,None))[0] is not receipt):
            raise MMRecoveryError('mm_invalid_quarantine_receipt')
        if self._current() is not None:raise MMRecoveryError('mm_snapshot_busy')
        try:
            with _file_lock(self.control_root/'lifecycle.lock',wait=False):
                active,quarantined_epoch=getattr(self,'_activated_receipt',(None,None))
                if active is not receipt:raise MMRecoveryError('mm_invalid_quarantine_receipt')
                with self._control() as head:
                    if head['store_id']!=receipt.store_id:
                        raise MMRecoveryError('mm_invalid_quarantine_receipt')
                    if head['store_epoch']!=(quarantined_epoch or receipt.store_epoch):
                        raise MMRecoveryError('mm_quarantine_epoch_changed')
                    if head['state']!=('QUARANTINED' if quarantined_epoch else 'READY'):
                        raise MMRecoveryError('mm_invalid_quarantine_receipt')
                    if quarantined_epoch is None:
                        quarantined_epoch=uuid.uuid4().hex
                        head.update(state='QUARANTINED',store_epoch=quarantined_epoch,leases={})
                self._activated_receipt=(receipt,quarantined_epoch)
                return self.status()
        except BlockingIOError:
            raise MMRecoveryError('mm_snapshot_busy') from None

    def abort(self, ticket):
        if not isinstance(ticket,(RestoreTicket,ReadyReceipt,FenceTicket)) or ticket not in self._tickets:
            raise MMRecoveryError('mm_invalid_restore_ticket')
        if isinstance(ticket,FenceTicket):
            head=self._head()
            if head['store_epoch']!=ticket.store_epoch or head['state']!='FROZEN':
                raise MMRecoveryError('mm_recovery_fence_changed')
            object.__setattr__(ticket,'_active',False)
            self._tickets.discard(ticket)
            # The context retains the exclusive fence until its exit. No claim,
            # data or restore isolation is reset by aborting a backup ticket.
            return self.status()
        try:
            with _file_lock(self.control_root/'lifecycle.lock',wait=False):
                with self._control() as head:
                    self._restore_ticket(ticket,('QUARANTINED','RECONCILING','READY_TO_ACTIVATE'),head)
                    head['state']='QUARANTINED'
                self._tickets={t for t in self._tickets if t.store_epoch!=ticket.store_epoch}
        except BlockingIOError:
            raise MMRecoveryError('mm_snapshot_busy') from None
        return self.status()


class _MMState(State):
    def __init__(self,root,name,guard):
        super().__init__(root,name)
        self.guard=guard

    @contextmanager
    def transaction(self,default):
        with self.guard.writer():
            with super().transaction(default) as value:yield value


class _LegacyDomainState(State):
    @contextmanager
    def transaction(self,default):
        # Keep compatibility for explicitly unmanaged roots. Recheck at use,
        # since ingress ports may have been constructed before MM bootstrap.
        marker=self.root/'mm-domain.json'
        if marker.exists() or marker.is_symlink():
            raise MMRecoveryError('mm_recovery_guard_unavailable')
        with super().transaction(default) as value:yield value


class _UnboundMMState(State):
    @contextmanager
    def transaction(self,default):
        raise MMRecoveryError('mm_current_submission_authority_unavailable')
        yield


def _domain_state(root,name,guard):
    if guard is not None:
        if guard.root!=private_root(root):raise ValueError('mm_writer_root_mismatch')
        return _MMState(root,name,guard)
    # A marker only demands a guard; it is never sufficient authority.
    if (Path(root)/'mm-domain.json').exists() or (Path(root)/'mm-domain.json').is_symlink():
        return _UnboundMMState(root,name)
    return _LegacyDomainState(root,name)


class MMJobStore(JobStore):
    def __init__(self,root,*,control_root=None):
        self.guard=MMRecoveryGuard(root,control_root=control_root)
        self.state=_MMState(root,'jobs.json',self.guard)

    def recovery_guard(self):return self.guard
    def operation(self,*,attempt_id,kind):return self.guard.operation(attempt_id=attempt_id,kind=kind)
    def claim_dispatch(self,attempt_id):self.guard.claim_dispatch(attempt_id)
    def provider_call(self):return self.guard.provider_call()

    def for_invocation(self,*,material_ref,release_result):
        material_ref.validate()
        if not callable(release_result):raise ValueError('mm_release_callback_required')
        return BoundMMJobStore(self,material_ref,release_result)

    def artifact_sink(self,*,attempt_id,material_ref,content,mime):
        with self.guard.writer():
            material_ref.validate()
            filename='result-'+hashlib.sha256(attempt_id.encode()).hexdigest()+'.json'
            path=self.guard.root/filename
            value=json.loads(content)
            if path.exists() or path.is_symlink():
                if read_json(path)!=value:raise ValueError('artifact_changed')
            else:atomic_json(path,value)
            return 'blob:'+filename


class BoundMMJobStore:
    """Immutable invocation binding; no shared current-user/current-guard slot."""
    def __init__(self,store,material_ref,release_result):
        self._store,self.material_ref,self._release=store,material_ref,release_result
    def create(self,job,metadata):return self._store.create(job,metadata)
    def load(self,attempt_id):return self._store.load(attempt_id)
    def save(self,job,metadata):return self._store.save(job,metadata)
    @contextmanager
    def operation(self,*,attempt_id,kind):
        with self._store.operation(attempt_id=attempt_id,kind=kind) as op:
            row=self.load(attempt_id)
            if row is not None:
                meta=row[1]
                self.validate_binding(MaterialRef.from_dict(meta['material_ref']),
                    source_material_ref=meta.get('source_material_ref'))
            yield op

    def validate_binding(self,material_ref,*,source_material_ref=None):
        material_ref.validate()
        if material_ref!=self.material_ref and source_material_ref!=self.material_ref.to_dict():
            raise PermissionError('current_material_authority_required')

    def result_material_ref(self,attempt_id):
        row=self.load(attempt_id)
        return self.material_ref if row is None else MaterialRef.from_dict(row[1]['material_ref'])

    def provider_call(self):return self._store.provider_call()
    def claim_dispatch(self,attempt_id):return self._store.claim_dispatch(attempt_id)
    def release_result(self,candidate,*,material_ref,attempt_id,store_epoch):
        with self._store.guard.publication(store_epoch):
            row=self.load(attempt_id) if attempt_id is not None else None
            if row is not None and row[1]['material_ref']!=material_ref.to_dict():
                raise PermissionError('current_material_authority_required')
            self.validate_binding(material_ref,source_material_ref=row[1].get('source_material_ref') if row else None)
            return self._release(candidate,material_ref=material_ref,attempt_id=attempt_id,store_epoch=store_epoch)



class FreeOnlyTransport:
    """D018 forbids paid spillover. Local request caps cannot prove free billing.

    Stay closed until C0 verifies a provider-side no-paid-spillover guard and
    installs an explicit host attestation. No network/credential in self-check.
    """
    def __init__(self, *, confirmed=False):
        self.confirmed, self.inner = confirmed is True, None
    def authorize_request(self):
        if not self.confirmed:
            raise BailianError('free_quota_guard_unverified','needs_authorization')
    def handle_request(self, request):
        self.authorize_request()
        from .providers.bailian import is_bailian_oss_target
        api = request.url.host == 'dashscope.aliyuncs.com'
        oss = is_bailian_oss_target(str(request.url))
        if (request.url.scheme != 'https' or request.url.port not in (None,443)
                or not (api or oss) or oss and 'authorization' in request.headers):
            raise BailianError('provider_target_denied','needs_authorization')
        if self.inner is None: self.inner = httpx.HTTPTransport(retries=0, trust_env=False)
        return self.inner.handle_request(request)
    def close(self):
        if self.inner: self.inner.close()


def load_ingress_registry(host_file, *, owner, chat):
    """Host attachment hook only: read the nonsecret projection, never provider env."""
    path = Path(host_file)
    if not path.is_absolute() or path.resolve() != path: raise ValueError('host_config_symlink')
    info = path.stat()
    if info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o027:
        raise ValueError('host_config_permissions')
    config = read_json(path)
    if (config.get('owner'),config.get('chat')) != (owner,chat):
        raise PermissionError('ingress_identity_mismatch')
    jobs=MMJobStore(config['blob_root'],control_root=config.get('mm_control_root'))
    return MaterialRegistry(config['blob_root'],owner,recovery_guard=jobs.recovery_guard())


def is_ingress_outbound_active(host_file, *, owner, chat) -> bool:
    """Read-only native-media handoff guard; no provider env, budget writes or I/O
    beyond the nonsecret host projection and its local budget snapshot.

    Unknown/untrusted state keeps native media available. The actual provider
    dispatch still performs its own authorization and budget reservation.
    """
    try:
        path = Path(host_file)
        if not path.is_absolute() or path.resolve() != path: return False
        info = path.stat()
        if info.st_uid != 0 or info.st_mode & 0o027: return False
        config = read_json(path)
        if ((config.get('owner'),config.get('chat')) != (owner,chat)
                or config.get('free_quota_only_confirmed') is not True):
            return False
        # Match load_host_context's attestation trust boundary, without creating
        # a provider context, task/attempt, transport, lock or ledger.
        for directory in (path.parent, *path.parent.parents):
            parent_info = directory.stat()
            if parent_info.st_uid != 0 or parent_info.st_mode & 0o022: return False
        root = private_root(config['blob_root'])
        budget_path = root / 'budget.json'
        value = (read_json(budget_path) if budget_path.exists() or budget_path.is_symlink()
                 else MonthlyBudget.empty())
        MonthlyBudget.validate_state(value)
        return not value['quota_blocked']
    except Exception:
        return False


def load_native_mcp_context(proof, arguments):
    """Admit a native proof via the held Broker source before constructing context."""
    from adapters.secretary_school.broker import BrokerClient
    if (type(proof) is not dict or set(proof) !=
            {'handle','preparation','read_envelope','processing_envelope'}):
        raise PermissionError('native_extraction_proof_required')
    path = Path(os.environ['ASSISTHUB_MULTIMODAL_HOST'])
    if path.resolve() != path: raise ValueError('host_config_symlink')
    info = path.stat()
    if info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o027:
        raise ValueError('host_config_permissions')
    config = read_json(path)
    broker = config.get('material_authority_broker')
    if config.get('material_authority_required') is not True or not isinstance(broker,str) or not Path(broker).is_absolute():
        raise PermissionError('native_extraction_broker_required')
    request = dict(proof, arguments=arguments)
    try:
        result = BrokerClient(broker,timeout=2).call_sync('native_extraction_admit', request, {})
    except Exception:
        raise MaterialAuthorityUnavailable('native_extraction_admission_unavailable') from None
    if result != {'status':'ok','data':{'allowed':True}}:
        raise PermissionError('native_extraction_admission_required')
    binding = proof['preparation']['processing_binding']
    ProcessingBrokerAuthority._binding(binding)
    p = binding['principal']
    identity = ProcessingHostContext(p['owner'],p['chat'],p['profile'],p['host'],p['task'],binding['attempt_id'])
    return load_host_context(processing_context=identity,
        extraction_invocation=dict(handle=proof['handle'],preparation=proof['preparation']))


def load_host_context(*, processing_context=None, extraction_invocation=None):
    path = Path(os.environ['ASSISTHUB_MULTIMODAL_HOST'])
    if path.resolve() != path: raise ValueError('host_config_symlink')
    info = path.stat()
    if info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o027:
        raise ValueError('host_config_permissions')
    config = read_json(path)
    if config.get('free_quota_only_confirmed') is True:
        # A writable state directory cannot protect a root-owned attestation:
        # its owner could replace that file. Require root-managed ancestry too.
        for directory in (path.parent, *path.parent.parents):
            parent_info=directory.stat()
            if parent_info.st_uid != 0 or parent_info.st_mode & 0o022:
                raise ValueError('free_quota_attestation_untrusted')
        if info.st_uid != 0:
            raise ValueError('free_quota_attestation_untrusted')
    owner, chat = config['owner'], config['chat']
    if not all(isinstance(v,str) and v.strip() for v in (owner,chat)): raise ValueError('host_identity_required')
    processing_ports = _processing_host_ports(config, processing_context)
    root = private_root(config['blob_root'])
    required=config.get('material_authority_required',False)
    if type(required) is not bool:raise ValueError('material_authority_boolean_required')
    broker=config.get('material_authority_broker')
    if required and (not isinstance(broker,str) or not Path(broker).is_absolute()):
        raise ValueError('material_authority_broker_required')
    jobs=MMJobStore(root,control_root=config.get('mm_control_root'))
    lifecycle=jobs.recovery_guard()
    registry = MaterialRegistry(root,owner,canonical_reads=required,recovery_guard=lifecycle)
    sink = MonthlyBudget(root,recovery_guard=lifecycle)
    from .media import MediaTools
    task, attempt = 'school-media:'+uuid.uuid4().hex, 'school-attempt:'+uuid.uuid4().hex
    ctx = dict(owner_ref=owner,chat_id=chat,task_ref=task,attempt_id=attempt,
        material_authority_required=required,material_authority_broker=broker,
        blob_root=root,resolve_blob=registry.resolve,material_registry=registry,
        transport=FreeOnlyTransport(confirmed=config.get('free_quota_only_confirmed',False)),
        usage_sink=sink,job_store=jobs,artifact_sink=jobs.artifact_sink,mm_recovery_guard=lifecycle,
        audio_profile=registry.audio_profile,audio_source=registry.audio_source,audio_upload=registry.audio_upload,
        asr_sync_max_duration_s=60,asr_sync_max_bytes=1024*1024,
        asr_wait_seconds=float(os.environ.get('ASSISTHUB_MM_WAIT_SECONDS','600')),
        asr_poll_interval_s=5,pdf_ocr_enabled=True,
        visual_model_id='qwen3-vl-plus',ocr_model_id='qwen3-vl-plus',
        provider_capabilities={'qwen3-vl-plus':dict(input_modalities=['image'],protocol='openai_chat',
            max_image_bytes=1024*1024,max_pixels=1024*1024,max_output_tokens=1024)},
        media_tools=MediaTools(registry),frame_budget=4,
        data_category='image',audio_data_category='audio',video_data_category='video')
    ctx.update(processing_ports)
    if extraction_invocation is not None:
        if not required or type(processing_context) is not ProcessingHostContext:
            raise PermissionError('trusted_extraction_context_required')
        completion_socket=config.get('asr_completion_socket')
        if completion_socket is not None:
            if not isinstance(completion_socket,str) or not Path(completion_socket).is_absolute():
                raise ValueError('invalid_asr_completion_socket')
            ctx['asr_completion_socket']=completion_socket
        ctx['extraction_preparation'] = PreparedExtractionInvocation(broker, extraction_invocation, processing_context)
        from .media import RemoteExtractionCapabilities
        ctx['extraction_capabilities'] = RemoteExtractionCapabilities(ctx['media_tools'], ctx['extraction_preparation'])
    return ctx
