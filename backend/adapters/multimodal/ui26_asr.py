"""U10 browser ASR binding on Core's writer; native MM remains processing authority.

Apply ui26_schema_asr.sql through I0 migration registration, not from this module.
No provider call on construction/import. No browser-granted identity or consent.
"""
from copy import deepcopy
from contextlib import nullcontext
from datetime import datetime, timezone
import json
import uuid

from adapters.capability_contracts import MaterialRef, CapabilityResult
from .asr import _options


class ASRError(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ASRError(name + '_required')
    return value


def _identity(identity, session):
    if (not isinstance(identity, dict) or identity.get('authenticated') is not True
            or not isinstance(identity.get('principal'), str) or not identity['principal'].strip()
            or not isinstance(identity.get('profile'), str) or not identity['profile'].strip()):
        raise ASRError('authenticated_host_identity_required', 401)
    if not isinstance(session, str) or session not in identity.get('allowed_sessions', []):
        raise ASRError('session_forbidden', 403)
    return identity['principal'], identity['profile'], session


def recovery_registry_factory(store_for_root):
    """U09 registration factory bound to the actual native MM recovery writer.

    I0 supplies store_for_root(root), returning an already provisioned MMJobStore.
    Bind this to U09's registry factory so intake and ASR share one registry and
    recovery domain. This function never bootstraps, copies or authorizes data.
    """
    from .production import MaterialRegistry
    def create(root, owner):
        store = store_for_root(root)
        if store.guard.root != root:
            raise ASRError('material_recovery_root_mismatch', 503)
        return MaterialRegistry(root, owner, recovery_guard=store.guard)
    return create


class NativeASRExecutor:
    """Concrete native ASR adapter with current host-issued processing/read grants.

    context_factory(identity, row) is optional; default composes the existing
    ProcessingHostContext/production loader. grants(ctx, arguments) is a trusted
    host callback returning _material_turn/_processing_turn only. It must obtain
    current grants; none are accepted from browser JSON or persisted here.
    """
    def __init__(self, grants, context_factory=None, *, host_ref=None):
        self.grants, self.context_factory, self.host_ref = grants, context_factory, host_ref

    def __call__(self, row, identity, *, resume):
        from .production import ProcessingHostContext, load_host_context
        if self.context_factory is None:
            native = ProcessingHostContext(owner_ref=_json([row['principal'], row['profile']]),
                chat_id=row['session_id'], profile_ref=row['profile'], host_ref=_text(self.host_ref, 'host_ref'),
                task_ref=row['task_ref'], attempt_id=row['attempt_id'])
            ctx = load_host_context(processing_context=native)
        else:
            ctx = self.context_factory(deepcopy(identity), deepcopy(row))
        if (not isinstance(ctx, dict) or ctx.get('chat_id') != row['session_id']
                or ctx.get('owner_ref') != _json([row['principal'], row['profile']])
                or ctx.get('profile_ref') != row['profile'] or ctx.get('task_ref') != row['task_ref']
                or ctx.get('attempt_id') != row['attempt_id']):
            raise ASRError('processing_identity_mismatch', 403)
        options = json.loads(row['options'])
        if resume:
            options['job_ref'] = row['attempt_id']
        arguments = dict(material_ref=json.loads(row['material_ref']), options=options)
        if not callable(self.grants):
            raise ASRError('current_processing_authority_unavailable', 503)
        grants = self.grants(ctx, deepcopy(arguments))
        if not isinstance(grants, dict) or set(grants) - {'_processing_turn', '_material_turn'}:
            raise ASRError('invalid_host_processing_grants', 503)
        # Native store must be initialized/attempt admitted by the real authority;
        # this adapter never authorizes, initializes or mutates recovery control.
        ctx = dict(ctx, asr_wait_seconds=0)
        return _transcribe_bound(ctx, arguments, grants).to_dict()


def _transcribe_bound(ctx, arguments, grants):
    """Trusted browser ingress, not the model-facing MCP argument parser.

    U09's canonical source_ref contains session_id, which the generic model
    parser rejects as a host binding. Keep the exact MaterialRef and reuse the
    native ASR + processing/read guards directly, without changing that parser.
    """
    from .asr import transcribe_audio
    from .job_store import ProcessingJobStore, ProcessingClient
    from .production import MaterialReadGuard, MaterialAuthorityUnavailable, MMRecoveryError
    from .service import ProcessingAuthorityUnavailable
    ref = MaterialRef.from_dict(arguments['material_ref'])
    ctx = dict(ctx)
    guard = None
    result = CapabilityResult('unavailable', None, (), ('asr_host_capability_unavailable',), (), None)
    try:
        if ctx.get('material_authority_required') is True:
            guard = MaterialReadGuard(ctx['material_authority_broker'], grants.get('_material_turn'),
                tool='transcribe_audio', arguments=arguments, owner=ctx['owner_ref'], chat=ctx['chat_id'])
            if guard.binding.get('task') != ctx.get('task_ref'):
                raise PermissionError('processing_read_task_mismatch')
            ctx['material_read_guard'] = guard
        registry = ctx.get('material_registry')
        if registry is None or ctx.get('client') is None:
            raise ASRError('asr_host_capability_unavailable', 503)
        ctx['data_category'] = registry.row(ref)['category']
        store = ProcessingJobStore(ctx, ref, 'transcribe_audio', arguments, grants.get('_processing_turn'))
        with store.invocation():
            native_ctx = dict(ctx, job_store=store, processing_job_store=store)
            result = transcribe_audio(ref, arguments['options'], host_ctx=native_ctx,
                client=ProcessingClient(ctx['client'], store))
            result = store.release_final(result)
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
    except ProcessingAuthorityUnavailable:
        result = CapabilityResult('unavailable', None, (), ('current_processing_authority_unavailable',), (), None)
    except MaterialAuthorityUnavailable:
        result = CapabilityResult('unavailable', None, (), ('current_material_authority_unavailable',), (), None)
    except MMRecoveryError as error:
        result = CapabilityResult(error.status, None, (), (error.gap,), (), None)
    finally:
        if guard is not None:
            try:
                guard.release()
            except PermissionError:
                result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
            except MaterialAuthorityUnavailable:
                result = CapabilityResult('unavailable', None, (), ('current_material_authority_unavailable',), (), None)
    return result


class ASRService:
    """Core-owned durable association; external work uses existing native JobRunner.

    core_store is the already-open Store instance (and its single writer lock).
    materials is U09 AttachmentMaterials; executor is NativeASRExecutor. No second
    database, copied job runner or private lab state store is introduced.
    """
    def __init__(self, core_store, materials, executor, *, request_authority=None):
        self.store, self.materials, self.executor = core_store, materials, executor
        self.request_authority = request_authority

    def _row(self, binding, key):
        with self.store._lock:
            row = self.store.conn.execute('SELECT * FROM ui26_asr_jobs WHERE '
                'principal=? AND profile=? AND session_id=? AND request_key=?', (*binding, key)).fetchone()
        if row is None:
            raise ASRError('asr_job_not_found', 404)
        return dict(row)

    @staticmethod
    def _receipt(row, capability=None):
        value = {k: row[k] for k in ('session_id', 'request_key', 'upload_request_key', 'draft_id', 'draft_revision', 'attempt_id', 'state')}
        value.update(job_ref=row['attempt_id'], material_ref=json.loads(row['material_ref']), options=json.loads(row['options']))
        if capability is not None:
            value['capability_result'] = capability
        return value

    def call(self, operation, payload, identity):
        shapes = {'prepare': {'session_id', 'request_key', 'upload_request_key', 'draft_id', 'draft_revision', 'material_ref', 'options'},
            'submit': {'session_id', 'request_key'}, 'resume': {'session_id', 'request_key'}, 'jobs': {'session_id'}}
        if not isinstance(payload, dict) or operation not in shapes or set(payload) != shapes[operation]:
            raise ASRError('invalid_asr_arguments')
        binding = _identity(identity, payload['session_id'])
        if operation == 'jobs':
            with self.store._lock:
                rows = self.store.conn.execute('SELECT * FROM ui26_asr_jobs WHERE principal=? AND profile=? '
                    'AND session_id=? ORDER BY created_at,request_key', binding).fetchall()
            # Listing returns references/status only. Reading text requires fresh
            # native current-material and processing authorization via resume.
            return {'jobs': [self._receipt(dict(row)) for row in rows]}
        key = _text(payload['request_key'], 'request_key')
        if operation == 'prepare':
            return self._prepare(binding, key, payload, identity)
        row = self._row(binding, key)
        try:
            gate = (self.request_authority(operation, deepcopy(row), deepcopy(identity))
                    if self.request_authority is not None else nullcontext())
            with gate:
                return self._execute(operation, binding, key, row, identity)
        except PermissionError:
            capability = dict(status='needs_authorization', data=None, gaps=['current_processing_authority_required'],
                evidence_refs=[], usage_refs=[], job_ref=row['attempt_id'])
            return self._receipt(dict(row, state='needs_authorization'), capability)

    def _execute(self, operation, binding, key, row, identity):
        resume = True
        if operation == 'submit':
            # Commit this claim BEFORE any external work. A lost acknowledgement
            # or crash permanently selects read/poll, never a second dispatch.
            with self.store._lock, self.store.conn:
                claimed = self.store.conn.execute('UPDATE ui26_asr_jobs SET dispatched=1,state=? WHERE '
                    'principal=? AND profile=? AND session_id=? AND request_key=? AND dispatched=0',
                    ('unknown', *binding, key)).rowcount
            resume = not bool(claimed)
        elif row['dispatched'] == 0:
            return self._receipt(row)  # resume is never permission to start
        row = self._row(binding, key)
        try:
            capability = self.executor(row, identity, resume=resume)
        except ASRError:
            raise
        except PermissionError:
            capability = dict(status='needs_authorization', data=None, gaps=['current_processing_authority_required'],
                evidence_refs=[], usage_refs=[], job_ref=row['attempt_id'])
        except Exception as error:
            # Only expose fixed local transcript diagnostics; arbitrary exception
            # messages may contain private paths or provider data. A claimed
            # execution remains unknown and is never dispatched again.
            safe = {'local_transcript_empty', 'local_transcript_timestamps_invalid'}
            gap = str(error) if type(error) is ValueError and str(error) in safe else 'asr_execution_unknown'
            capability = dict(status='unknown', data=None, gaps=[gap],
                evidence_refs=[], usage_refs=[], job_ref=row['attempt_id'])
        states = {'ok': 'completed', 'partial': 'partial', 'running': 'processing', 'unknown': 'unknown',
            'failed': 'failed', 'unavailable': 'unavailable', 'needs_authorization': 'needs_authorization', 'empty': 'failed'}
        if not isinstance(capability, dict) or capability.get('status') not in states:
            raise ASRError('invalid_native_asr_response', 502)
        if capability.get('job_ref') not in (None, row['attempt_id']):
            raise ASRError('asr_attempt_binding_mismatch', 502)
        if capability.get('status') in ('ok', 'partial') and capability.get('job_ref') != row['attempt_id']:
            raise ASRError('asr_attempt_binding_mismatch', 502)
        state = states[capability['status']]
        with self.store._lock, self.store.conn:
            self.store.conn.execute('UPDATE ui26_asr_jobs SET state=? WHERE principal=? AND profile=? AND session_id=? AND request_key=?',
                (state, *binding, key))
        row['state'] = state
        return self._receipt(row, capability)

    def _prepare(self, binding, key, payload, identity):
        _text(payload['draft_id'], 'draft_id');_text(payload['upload_request_key'], 'upload_request_key')
        if type(payload['draft_revision']) is not int or payload['draft_revision'] < 0:
            raise ASRError('draft_revision_required')
        if not _options(payload['options']) or 'job_ref' in payload['options']:
            raise ASRError('invalid_asr_options')
        try:
            material = MaterialRef.from_dict(payload['material_ref'])
        except (ValueError, TypeError):
            raise ASRError('invalid_material_ref') from None
        if material.kind != 'original' or material.mime not in ('audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/flac', 'audio/ogg', 'audio/webm'):
            raise ASRError('original_supported_audio_required', 415)
        registered = self.materials.call('lookup', dict(session_id=binding[2], request_key=payload['upload_request_key']), identity)
        if registered.get('status') != 'registered' or registered.get('material_ref') != material.to_dict():
            raise ASRError('registered_audio_required', 409)
        fields = (payload['upload_request_key'], payload['draft_id'], payload['draft_revision'], _json(material.to_dict()), _json(payload['options']))
        with self.store._lock, self.store.conn:
            self.store.conn.execute('INSERT OR IGNORE INTO ui26_asr_jobs '
                '(principal,profile,session_id,request_key,upload_request_key,draft_id,draft_revision,material_ref,options,attempt_id,task_ref,created_at) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (*binding, key, *fields, 'ui26-asr-'+uuid.uuid4().hex,
                    'ui26-asr-task-'+uuid.uuid4().hex, datetime.now(timezone.utc).isoformat()))
        row = self._row(binding, key)
        if tuple(row[k] for k in ('upload_request_key', 'draft_id', 'draft_revision', 'material_ref', 'options')) != fields:
            raise ASRError('request_key_conflict', 409)
        return self._receipt(row)
