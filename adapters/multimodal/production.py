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
import stat
import tempfile
import uuid
import wave
from zoneinfo import ZoneInfo

import httpx
from adapters.capability_contracts import MaterialRef, ProviderJob
from .providers.bailian import BailianError

MODELS = ('qwen3-vl-flash', 'qwen3-asr-flash', 'qwen3-asr-flash-filetrans')
CATEGORIES = ('image', 'video', 'audio')
BUDGET_REF = 'school:bailian:free-only:200-requests:10800-audio-seconds:v1'
CREDENTIAL_REF = 'school:bailian:cn-beijing:default'
TOOLS = ('inspect_media', 'parse_document', 'transcribe_audio', 'inspect_visual', 'analyze_video')


class MaterialAuthorityUnavailable(Exception):
    pass


class MaterialLookupUnavailable(MaterialAuthorityUnavailable):
    pass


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
    def __init__(self, root, *, clock=None):
        self.state = State(root, 'budget.json')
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
    def __init__(self, root, owner, *, canonical_reads=False):
        self.root, self.owner = private_root(root), owner
        self.canonical_reads=canonical_reads
        self.state = State(self.root, 'materials.json')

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
    return MaterialRegistry(config['blob_root'],owner)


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


def load_host_context():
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
    root = private_root(config['blob_root'])
    required=config.get('material_authority_required',False)
    if type(required) is not bool:raise ValueError('material_authority_boolean_required')
    broker=config.get('material_authority_broker')
    if required and (not isinstance(broker,str) or not Path(broker).is_absolute()):
        raise ValueError('material_authority_broker_required')
    registry, sink = MaterialRegistry(root,owner,canonical_reads=required), MonthlyBudget(root)
    from .media import MediaTools
    task, attempt = 'school-media:'+uuid.uuid4().hex, 'school-attempt:'+uuid.uuid4().hex
    def artifact_sink(*, attempt_id, material_ref, content, mime):
        filename = 'result-'+hashlib.sha256(attempt_id.encode()).hexdigest()+'.json'
        path = root/filename
        if path.exists():
            if read_json(path) != json.loads(content): raise ValueError('artifact_changed')
        else:
            # The client already bounded/parsed these response bytes.
            atomic_json(path,json.loads(content))
        return 'blob:'+filename
    return dict(owner_ref=owner,chat_id=chat,task_ref=task,attempt_id=attempt,
        material_authority_required=required,material_authority_broker=broker,
        blob_root=root,resolve_blob=registry.resolve,material_registry=registry,
        transport=FreeOnlyTransport(confirmed=config.get('free_quota_only_confirmed',False)),
        usage_sink=sink,job_store=JobStore(root),artifact_sink=artifact_sink,
        audio_profile=registry.audio_profile,audio_source=registry.audio_source,audio_upload=registry.audio_upload,
        asr_sync_max_duration_s=60,asr_sync_max_bytes=1024*1024,
        asr_wait_seconds=float(os.environ.get('ASSISTHUB_MM_WAIT_SECONDS','600')),
        asr_poll_interval_s=5,pdf_ocr_enabled=True,
        visual_model_id='qwen3-vl-flash',ocr_model_id='qwen3-vl-flash',
        provider_capabilities={'qwen3-vl-flash':dict(input_modalities=['image'],protocol='openai_chat',
            max_image_bytes=1024*1024,max_pixels=1024*1024,max_output_tokens=1024)},
        media_tools=MediaTools(registry),frame_budget=4,
        data_category='image',audio_data_category='audio',video_data_category='video')
