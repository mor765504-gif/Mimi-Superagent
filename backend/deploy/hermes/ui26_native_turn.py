"""Private native Session API binding. No browser authors or ambient C0 grant."""
import asyncio
import base64
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from types import SimpleNamespace
from deploy.mimi_cli.ui26_profile_transport import HEADER, decode_envelope
from assisthub_core.ui26_profiles import ProfileError

_CURRENT = ContextVar('ui26_native_operation', default=None)


@dataclass(frozen=True)
class NativeBinding:
    client: object
    scope: tuple
    operation_id: str
    owner: str
    runner: object
    stream_head: str | None = None
    user_text_digest: str | None = None

    @property
    def reference(self):
        return dict(scope=list(self.scope), operation_id=self.operation_id)

    def is_current(self):
        return _CURRENT.get() is self

    def validate(self):
        return self.client.call(self.scope, 'validate', operation_id=self.operation_id)


def configure(adapter, *, client, owner):
    if not isinstance(owner, str) or not owner.strip() or adapter.gateway_runner is None:
        raise ValueError('native_runner_and_configured_owner_required')
    adapter._ui26_native_client, adapter._ui26_native_owner = client, owner
    adapter.gateway_runner._ui26_native_client = client


async def admit(adapter, request, profile):
    value = request.headers.get(HEADER)
    if value is None:
        return None
    if request.headers.get('X-Hermes-Session-Key') is not None:
        raise PermissionError('SIGNED_CUSTOM_SESSION_KEY_DENIED')
    client = getattr(adapter, '_ui26_native_client', None)
    if client is None:
        raise ProfileError(503, 'NATIVE_ADMISSION_UNAVAILABLE')
    envelope = decode_envelope(value)
    profile = actual_profile(adapter.gateway_runner, profile)
    sid = request.match_info['session_id']
    # Prefix is native authenticated routing state; never infer it from claims.
    expected = '/api/sessions/' + sid + '/chat'
    if request.path.endswith('/stream'):
        expected += '/stream'
    actual = request.path
    if profile is not None and actual.startswith('/p/' + profile + '/'):
        actual = actual[len('/p/' + profile):]
    if actual != expected or profile is None:
        raise PermissionError('NATIVE_PATH_PROFILE_MISMATCH')
    db = await adapter._ensure_session_db_async()
    if db is None:
        raise ProfileError(503, 'NATIVE_SESSION_DB_UNAVAILABLE')
    from pathlib import Path
    from tools.bot_live_delivery import find_canonical_live_owner
    def conflict():
        owner = find_canonical_live_owner(Path(db.db_path).parent)
        return owner is not None and db.get_compression_tip(sid) == owner['session_id']
    if await asyncio.to_thread(conflict):
        raise PermissionError('NATIVE_LIVE_OWNER_CONFLICT')
    # aiohttp caches read(); use actual wire, never a reconstructed body dictionary.
    body = await request.read()
    parsed = json.loads(body)
    if isinstance(parsed, dict) and {'author', 'turn_author'} & parsed.keys():
        raise PermissionError('SIGNED_CUSTOM_AUTHOR_DENIED')
    claims = envelope['claims']
    scope = (claims['principal'], claims['core_profile'])
    descriptor = await asyncio.to_thread(client.call, scope, 'admit', envelope=envelope,
        native_sid=sid, hermes_profile=profile, method=request.method, path=actual,
        body=base64.b64encode(body).decode('ascii'))
    from ui26_message_identity import user_text_digest
    return NativeBinding(client, scope, descriptor['operation_id'], adapter._ui26_native_owner,
                         adapter.gateway_runner, user_text_digest=user_text_digest(parsed))


def validate_ref(runner, ref):
    if ref is None:
        return None  # explicitly preserve unsigned/original task compatibility
    if not isinstance(ref, dict) or set(ref) != {'scope','operation_id'}:
        raise PermissionError('INVALID_NATIVE_REFERENCE')
    client = getattr(runner, '_ui26_native_client', None)
    if client is None:
        raise PermissionError('NATIVE_AUTHORITY_OFFLINE')
    return client.call(ref['scope'], 'validate', operation_id=ref['operation_id'])


def guard_current():
    binding = _CURRENT.get()
    if binding is not None:
        binding.validate()


@contextmanager
def operation_scope(binding):
    if binding is None:
        yield
        return
    binding.validate()
    token = _CURRENT.set(binding)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def executor_context(binding, profile, db=None):
    """Called inside native profile scope before native context/agent creation."""
    if binding is None:
        return None
    if type(binding) is not NativeBinding:
        raise PermissionError('PRIVATE_NATIVE_BINDING_REQUIRED')
    d = binding.validate()
    if binding.stream_head is not None:
        verify_stream_head(binding.stream_head, d, db)
    profile = actual_profile(binding.runner, profile)
    if d['hermes_profile'] != profile:
        raise PermissionError('NATIVE_PROFILE_CHANGED')
    from gateway.session import SessionSource, build_session_key
    from gateway.config import Platform
    from gateway.session_identity import canonical_identity
    from hermes_cli.config import load_config_readonly
    source = SessionSource(platform=Platform.API_SERVER, chat_id=d['route_id'], user_id=binding.owner,
        profile=profile, message_id=d['event_id'])
    identity = canonical_identity(source, runner=binding.runner, transport_profile=profile)
    if identity is None or identity.runtime_profile != profile:
        raise PermissionError('NATIVE_IDENTITY_UNRESOLVED')
    key = build_session_key(source, profile=identity.session_key_profile)
    return SimpleNamespace(source=source, session_key=key, session_id=d['effective_native_sid'],
        inbound_message_id=d['event_id'], user_config=load_config_readonly(),
        ui26_turn_ref=binding.reference, cwd=configured_cwd(load_config_readonly()))


@contextmanager
def chat_app_capture(binding, turn, agent):
    """Feed the existing signed native conversation into the host-only MCP receipt callback."""
    from adapters.plugin_gateway.chat_tools import mask_chat_app_capture
    with mask_chat_app_capture(), _verified_chat_app_capture(binding, turn, agent):
        yield


@contextmanager
def _verified_chat_app_capture(binding, turn, agent):
    agent._ui26_chat_app_finalize = None
    if type(binding) is not NativeBinding or not binding.is_current():
        yield
        return
    bridge = getattr(binding.runner, '_mimi_plugin_chat_tool_bridge', None)
    identity_for = getattr(binding.runner, '_mimi_plugin_chat_identity_for', None)
    context = getattr(agent, '_ui26_identity_context', None)
    method = getattr(bridge, 'capture_chat_apps', None)
    if not callable(method) or not callable(identity_for) or not isinstance(context, dict):
        yield
        return
    session = getattr(turn, 'session_id', None)
    profile = getattr(getattr(turn, 'source', None), 'profile', None)
    run = context.get('run_id')
    if not all(isinstance(value, str) and value for value in (session, profile, run)):
        yield
        return

    def resolve_identity():
        fresh = binding.validate()
        if (not isinstance(fresh, dict)
                or (fresh.get('effective_native_sid'), fresh.get('hermes_profile')) != (session, profile)
                or getattr(agent, 'session_id', None) != session):
            return None
        ident = identity_for(binding.scope)
        if (isinstance(ident, dict) and ident.get('authenticated') is True
                and (ident.get('principal'), ident.get('profile')) == binding.scope):
            return ident
        return None

    try:
        identity = resolve_identity()
    except (ProfileError, PermissionError):
        identity = None
    if identity is None:
        yield
        return

    def current():
        try:
            return resolve_identity() == identity
        except (ProfileError, PermissionError):
            return False

    with method(identity=identity, session_id=session, run_id=run, current=current) as finalize:
        agent._ui26_chat_app_finalize = finalize
        yield


@contextmanager
def conversation(binding, turn, agent):
    from ui26_message_identity import memory_evidence_scope
    from contextlib import nullcontext
    _media_cm = nullcontext()
    try:
        from mimi_media_evidence import MediaEvidenceProjector, bind_turn_scope
        from adapters.search_evidence.ref_binding import RefScope
        _runner = getattr(binding, 'runner', None) if binding is not None else getattr(agent, '_runner', None)
        _proj = getattr(_runner, '_mimi_media_projector', None) if _runner is not None else None
        if _proj is None:
            _proj = getattr(agent, '_mimi_media_projector', None)
        if _proj is None:
            _proj = MediaEvidenceProjector()
            if _runner is not None:
                _runner._mimi_media_projector = _proj
            elif agent is not None:
                agent._mimi_media_projector = _proj
        _sid = getattr(agent, 'session_id', None) or (getattr(getattr(turn, 'source', None), 'chat_id', None)) or 'default'
        _owner = getattr(binding, 'owner', None) or getattr(getattr(turn, 'source', None), 'user_id', None) or 'owner'
        _prof = getattr(getattr(turn, 'source', None), 'profile', None) or 'default'
        _run_id = getattr(binding, 'operation_id', None) or 'native-turn'
        _scope = RefScope(owner_ref=str(_owner), profile_id=str(_prof), session_id=str(_sid), run_id=str(_run_id))
        _media_cm = bind_turn_scope(_scope, projector=_proj)
    except Exception:
        _media_cm = nullcontext()
    # Host-only selection service is attached by ProductRuntime, never turn JSON.
    # Mask unsigned/unselected turns so an outer GUI context cannot leak inward.
    from deploy.mimi_cli.native_gui_runtime import bind_turn_gui_context
    desktop = getattr(getattr(binding, 'runner', None), '_mimi_desktop_targets', None)
    if binding is None or desktop is None:
        agent._mimi_window_tool_guard = None
    desktop_cm = desktop.turn(binding, turn, agent) if binding is not None and desktop is not None else bind_turn_gui_context(None)
    with operation_scope(binding), memory_evidence_scope(agent, binding), _media_cm, desktop_cm, chat_app_capture(binding, turn, agent):
        if binding is None:
            yield
            return
        from mimi_orchestration.gateway import gateway_turn
        with gateway_turn(binding.runner, turn, agent):
            yield


async def release(ctx, terminal=None):
    binding = ctx['run_kwargs'].get('ui26_native_binding')
    if binding is not None:
        if terminal is not None:
            await asyncio.to_thread(binding.client.call, binding.scope, 'outcome', operation_id=binding.operation_id,
                state='completed' if terminal == 'completed' else 'unknown', result_ref=None)
        await asyncio.to_thread(binding.validate)


def observe_lineage(binding, agent):
    if binding is None:
        return
    d = binding.validate()
    new_sid = getattr(agent, 'session_id', None)
    if not new_sid or new_sid == d['effective_native_sid']:
        return
    db = getattr(agent, '_session_db', None)
    if db is None or db.get_compression_tip(d['effective_native_sid']) != new_sid or db.get_compression_tip(d['native_sid']) != new_sid:
        raise PermissionError('NATIVE_LINEAGE_UNVERIFIED')
    binding.client.call(binding.scope, 'lineage', operation_id=binding.operation_id,
        parent_sid=d['effective_native_sid'], new_sid=new_sid, revision=d['routing_revision'])


def lineage_verifier(session_db_for_profile):
    """Host-owned SessionDB resolver/verifier port. No JSON verification flags."""
    def verify(snapshot, parent, child):
        db = session_db_for_profile(snapshot['hermes_profile'])
        return (db is not None and db.get_session(parent) is not None and db.get_session(child) is not None
                and db.get_compression_tip(parent) == child
                and db.get_compression_tip(snapshot['reserved_native_sid']) == child)
    return verify


@dataclass(frozen=True)
class ReferenceBinding:
    runner: object
    reference: dict

    def validate(self):
        return validate_ref(self.runner, self.reference)


def actual_profile(runner, request_profile):
    if request_profile:
        return request_profile
    # Native single-profile prefix middleware deliberately caches None for its
    # own profile. Resolve that host identity, never the envelope or request body.
    primary = getattr(runner, '_primary_profile_name', None)
    active = getattr(runner, '_active_profile_name', None)
    return primary or (active() if callable(active) else None) or 'default'


async def release_run(adapter, request):
    status = adapter._durable_run_status(request, request.match_info['run_id']) or {}
    ref = status.get('ui26_turn_ref')
    if ref is not None:
        await asyncio.to_thread(validate_ref, adapter.gateway_runner, ref)


class NativeLineageServer:
    """Peer-owned, read-only SessionDB verifier. No caller-provided truth flags."""
    def __init__(self, *, session_dbs, path, core_uid, group_gid=None, socket_recovery=None):
        from assisthub_core.ui26_native_turn_transport import NativeTurnServer
        if socket_recovery is not None:
            from assisthub_core.ui26_owned_socket_recovery import OwnedSocketRecovery
            if type(socket_recovery) is not OwnedSocketRecovery:
                raise ValueError('owned_socket_recovery_required')
        dbs = dict(session_dbs)
        if not dbs or any(not isinstance(k, str) or not callable(getattr(db, 'get_compression_chain', None)) for k, db in dbs.items()):
            raise ValueError('actual_profile_session_dbs_required')
        class ReadOnlyServer(NativeTurnServer):
            def __init__(self):
                self._configure_endpoint(path=path, gateway_uid=core_uid, group_gid=group_gid)
                self.socket_recovery = socket_recovery

            def dispatch(self, req):
                if (not isinstance(req, dict) or set(req) != {'scope','operation','args'} or
                        req['scope'] != ['native','lineage'] or req['operation'] != 'read_lineage' or
                        not isinstance(req['args'], dict) or set(req['args']) != {'profile','reserved_sid','parent_sid','new_sid'}):
                    raise ProfileError(400, 'INVALID_LINEAGE_READ')
                a = req['args']
                if any(not isinstance(v, str) or not v or len(v) > 256 for v in a.values()) or a['profile'] not in dbs:
                    raise ProfileError(403, 'LINEAGE_PROFILE_DENIED')
                db = dbs[a['profile']]
                if any(db.get_session(a[k]) is None for k in ('reserved_sid','parent_sid','new_sid')):
                    raise ProfileError(403, 'LINEAGE_SESSION_MISSING')
                chain = db.get_compression_chain(a['reserved_sid'])
                return dict(profile=a['profile'], chain=chain)
        # Reuse only controlled socket lifecycle/framing and kernel checks.
        self.server = ReadOnlyServer()

    async def start(self):
        await self.server.start()
        return self

    async def close(self):
        await self.server.close()


class LineageVerifierPort:
    """Core-owned callback: fresh mutually-authenticated native chain readback."""
    def __init__(self, *, path, native_uid, group_gid=None):
        from assisthub_core.ui26_native_turn_transport import NativeTurnClient
        self.client = NativeTurnClient(path=path, core_uid=native_uid, group_gid=group_gid)

    def __call__(self, snapshot, parent, child):
        observation = self.client.call(('native','lineage'), 'read_lineage',
            profile=snapshot['hermes_profile'], reserved_sid=snapshot['reserved_native_sid'],
            parent_sid=parent, new_sid=child)
        if not isinstance(observation, dict) or set(observation) != {'profile','chain'}:
            return False
        chain = observation['chain']
        return (observation['profile'] == snapshot['hermes_profile'] and isinstance(chain, list)
                and 1 < len(chain) <= 101 and all(isinstance(s, str) for s in chain)
                and len(chain) == len(set(chain)) and chain[0] == snapshot['reserved_native_sid']
                and chain[-1] == child and parent in chain[:-1])


def configured_cwd(config):
    from agent.runtime_cwd import scope_terminal_cwd, resolve_context_cwd, set_session_cwd, reset_session_cwd
    from pathlib import Path
    raw = scope_terminal_cwd() or (config.get('terminal') or {}).get('cwd')
    if not isinstance(raw, str) or not Path(raw).expanduser().is_absolute():
        return None
    token = set_session_cwd(raw)
    try:
        path = resolve_context_cwd()
        return str(path.resolve()) if path is not None else None
    finally:
        reset_session_cwd(token)


def factory_kwargs(turn):
    if turn is None:
        return {}
    return dict(cwd=turn.cwd, user_id=turn.source.user_id, chat_id=turn.source.chat_id)


async def current_history(adapter, ctx):
    binding = ctx['run_kwargs'].get('ui26_native_binding')
    sid = ctx['session_id']
    if binding is not None:
        db = await adapter._ensure_session_db_async()
        descriptor = await asyncio.to_thread(reconcile_current_head, binding.runner, binding.reference, db)
        sid = descriptor['effective_native_sid']
        ctx['run_kwargs']['session_id'] = sid
    return await adapter._conversation_history_for_session(sid)


def reconcile_current_head(runner, ref, db):
    """Recovery uses actual profile DB evidence and the same Core verifier fence."""
    descriptor = validate_ref(runner, ref)
    if db is None:
        raise ProfileError(503, 'NATIVE_SESSION_DB_UNAVAILABLE')
    tip = db.get_compression_tip(descriptor['native_sid'])
    if tip == descriptor['effective_native_sid']:
        return descriptor
    if (not tip or db.get_session(tip) is None or
            db.get_compression_tip(descriptor['effective_native_sid']) != tip):
        raise PermissionError('NATIVE_LINEAGE_UNVERIFIED')
    return runner._ui26_native_client.call(ref['scope'], 'lineage', operation_id=ref['operation_id'],
        parent_sid=descriptor['effective_native_sid'], new_sid=tip, revision=descriptor['routing_revision'])


def verify_stream_head(head, descriptor, db):
    if (db is None or descriptor['effective_native_sid'] != head or
            db.get_session(head) is None or db.get_compression_tip(head) != head or
            db.get_compression_tip(descriptor['native_sid']) != head):
        raise PermissionError('STREAM_HEAD_CHANGED')


async def prepare_stream(adapter, ctx):
    binding = ctx['run_kwargs'].get('ui26_native_binding')
    if binding is None:
        return  # original unsigned native run provenance remains unchanged
    history = await current_history(adapter, ctx)
    head = ctx['run_kwargs']['session_id']
    # Freeze the execution origin before creating a native run or U11 queue.
    # The signed operation's original SID/path/body remain in C1 unchanged.
    ctx['run_kwargs']['ui26_native_binding'] = replace(binding, stream_head=head)
    ctx['session_id'] = head
    ctx['_ui26_stream_history'] = history


async def stream_history(adapter, ctx):
    binding = ctx['run_kwargs'].get('ui26_native_binding')
    if binding is None:
        return await current_history(adapter, ctx)
    if binding.stream_head is None or ctx['session_id'] != binding.stream_head:
        raise PermissionError('STREAM_HEAD_CHANGED')
    db = await adapter._ensure_session_db_async()
    def validate():
        descriptor = binding.validate()
        verify_stream_head(binding.stream_head, descriptor, db)
    await asyncio.to_thread(validate)
    return ctx['_ui26_stream_history']
