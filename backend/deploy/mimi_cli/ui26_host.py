"""UI26 root composition on an ALREADY owning CoreServiceHost/Store.

No database opener, environment discovery, background consumers, or credentials.
Every optional native port is explicitly supplied by the trusted root. Missing
ports remain unavailable; construction never substitutes sample business data.
"""
from datetime import datetime, timezone
from pathlib import Path
import json

from assisthub_core.service_host import ServiceRejected
from assisthub_core.tools.registry import ToolContext
from assisthub_core.store import open_reader


class SelectorDomain:
    """Host-only named domain dispatcher; identity is re-resolved per call."""
    def __init__(self, service, identity_for, operations):
        self.service, self.identity_for = service, identity_for
        self.operations = frozenset(operations)

    def __call__(self, request):
        if (not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}
                or not isinstance(request['selector'], str) or not isinstance(request['args'], dict)
                or not isinstance(request['operation'], str) or request['operation'] not in self.operations):
            raise ServiceRejected('invalid_ui26_host_request')
        identity = self.identity_for(request['selector'])
        if not identity or identity.get('authenticated') is not True:
            raise ServiceRejected('ui26_identity_unavailable')
        return self.service.call(request['operation'], request['args'], identity)


class NativeTransport:
    """Adapt the existing authenticated native client, retaining method/body."""
    def __init__(self, client):
        self.client = client

    def request(self, service, path, method='GET', body=None, headers=None):
        if service != 'hermes' or headers:
            raise ValueError('only_host_bound_hermes_transport')
        return self.client.open(method, path, body)


class ScopedFeed:
    """Inject current U07 permissions before U06's real reader/cache executes.

    U06 caches by principal. Keep one original FeedService per trusted full scope
    so switching profiles cannot reuse another profile's source cache. A denied
    source is removed BEFORE snapshot, which clears U06's original stale cache.
    """
    def __init__(self, connections, providers):
        self.connections, self.providers = connections, providers
        self.services = {}
        import threading
        self.lock = threading.RLock()

    def snapshot(self, identity, query=''):
        from adapters.ai_daily.ui26_feed import FeedService
        from adapters.ui26_connections import ConnectionError
        if not identity or identity.get('authenticated') is not True:
            raise PermissionError('trusted_identity_required')
        scope = (identity.get('principal'), identity.get('profile'))
        with self.lock:
            selected = dict(self.providers.get(scope, {}))
            if 'bilibili' in selected:
                try:
                    self.connections.read_binding(identity, 'bilibili', permission='read')
                except ConnectionError:
                    selected.pop('bilibili')
            service = self.services.setdefault(scope, FeedService({}))
            service.providers = selected
            return service.snapshot(identity, query=query)

    def detail(self, identity, content_id):
        # Use U06's own projection/detail rules, with the same current gate.
        self.snapshot(identity)
        scope = (identity.get('principal'), identity.get('profile'))
        with self.lock:
            return self.services[scope].detail(identity, content_id)


class FeedSummary:
    def __init__(self, feed, states):
        self.feed, self.states = feed, states

    def read(self, identity):
        snapshot = self.feed.snapshot(identity)
        ids = [item['content_id'] for item in snapshot['items']]
        result = self.states.call('get_feed_states', {'content_ids': ids}, identity)
        known = bool(ids) or any(source.get('status') == 'ok' for source in snapshot['sources'])
        return dict(result, status=('ok' if ids else 'empty') if known else 'unavailable',
                    known=known, unread_count=result['unread_count'] if known else None,
                    as_of=snapshot['as_of'], sources=snapshot['sources'], scope='explicit_content_ids')


class MemoryPort:
    def __init__(self, host):
        self.host = host

    def memory(self, operation, args, *, selector):
        return self.host.call('memory', dict(selector=selector, operation=operation, args=args), privileged=True)


class NativeSessionOwnership:
    """Use the host's EXISTING profile-bound Hermes SessionDB, never a lab DB.

    Only U01's successful native create callback calls grant_session. Native
    user_id/profile_name persist the trusted binding; reads recheck native rows.
    U02 group/side mappings stay separate and revocable in their Core authority.
    """
    def __init__(self, stores):
        self.stores = dict(stores)

    def _store(self, identity):
        scope = (identity.get('principal'), identity.get('profile'))
        if identity.get('authenticated') is not True or scope not in self.stores:
            raise PermissionError('native_session_scope_unavailable')
        return self.stores[scope], scope

    def sessions(self, identity):
        db, (principal, profile) = self._store(identity)
        # Native read helper uses its existing connection/serialization policy.
        return [row['id'] for row in db._read_all(
            "SELECT id FROM sessions WHERE source='api_server' AND user_id=? AND profile_name=?",
            (principal, profile))]

    def grant_session(self, identity, session_id):
        db, (principal, profile) = self._store(identity)
        def bind(conn):
            row = conn.execute('SELECT source,user_id,profile_name FROM sessions WHERE id=?', (session_id,)).fetchone()
            if (row is None or row['source'] != 'api_server'
                    or row['user_id'] not in (None, principal)
                    or row['profile_name'] not in (None, profile)):
                raise PermissionError('native_session_ownership_conflict')
            conn.execute('UPDATE sessions SET user_id=?,profile_name=? WHERE id=?', (principal, profile, session_id))
        db._execute_write(bind)


class NativeMMHost:
    """Join U09/U10 to already provisioned native MM roots and host ports.

    bindings[principal,profile] has store, context_factory and grants. The host
    factory supplies current provider/processing/read authority and admits the
    stored attempt; this composition never initializes/reopens a recovery owner.
    """
    def __init__(self, registry_root, bindings):
        import hashlib
        from adapters.multimodal.production import MMJobStore
        from adapters.multimodal.ui26_asr import NativeASRExecutor, recovery_registry_factory
        self.bindings, roots = dict(bindings), {}
        self.executors = {}
        for scope, binding in self.bindings.items():
            owner = json.dumps(list(scope), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            expected = Path(registry_root).absolute()/hashlib.sha256(owner.encode()).hexdigest()/'media'
            store = binding['store']
            if not isinstance(store, MMJobStore) or store.guard.root != expected or expected in roots:
                raise ValueError('mm_host_requires_exact_single_recovery_root')
            if store.guard.status().get('state') != 'READY':
                raise ValueError('mm_host_requires_existing_ready_recovery')
            roots[expected] = store
            factory = binding['context_factory']
            if not callable(factory) or not callable(binding['grants']):
                raise ValueError('mm_native_context_and_grants_required')
            def context(identity, row, *, scope=scope, binding=binding, owner=owner):
                from adapters.multimodal.production import MaterialRegistry
                actual = (identity.get('principal'), identity.get('profile'))
                if actual != scope:
                    raise PermissionError('mm_host_scope_mismatch')
                mm = binding['store']
                registry = MaterialRegistry(mm.guard.root, owner, recovery_guard=mm.guard)
                ctx = binding['context_factory'](identity, row)
                if ctx.get('job_store') is not mm or ctx.get('blob_root') != mm.guard.root:
                    raise ValueError('mm_context_recovery_owner_mismatch')
                supplied = ctx.get('material_registry')
                if supplied is not None and (supplied.root != registry.root or supplied.owner != owner
                        or supplied.state.guard is not mm.guard):
                    raise ValueError('mm_context_registry_mismatch')
                result = dict(ctx, material_registry=registry, resolve_blob=registry.resolve)
                for name in ('audio_profile', 'audio_source', 'audio_upload'):
                    result.setdefault(name, getattr(registry, name))
                return result
            self.executors[scope] = NativeASRExecutor(binding['grants'], context)
        self.registry_factory = recovery_registry_factory(lambda root: roots[root])

    def executor(self, row, identity, *, resume):
        scope = (identity.get('principal'), identity.get('profile'))
        if scope not in self.executors:
            raise PermissionError('mm_host_scope_unavailable')
        return self.executors[scope](row, identity, resume=resume)


def prepare_native_sources(root):
    """Compose exact U01/U05/U11 patches on an explicitly marked source copy.

    Validate every source before any write. No installed checkout is discovered.
    The caller supplies a disposable copy and the marker, never a production root.
    """
    from deploy.hermes import ui26_message_identity as identity
    from deploy.hermes import patch_hermes_ui26_native_turn as native_turn
    from deploy.hermes import patch_hermes_memory_prompt as memory
    from deploy.hermes import patch_hermes_approval as approval
    from deploy.hermes import ui26_connections_bridge as connections
    from .mimi_kernel import unpatch_web_turn_browser_api, unpatch_window_turn_source, patch_window_turn_sources
    root = Path(root).resolve()
    if not (root/'.ui26-isolated-native').is_file():
        raise ValueError('explicit_isolated_native_source_marker_required')
    def read_native(path):
        return unpatch_window_turn_source((root/path).read_text(), path)
    paths = ('gateway/platforms/api_server.py', 'agent/turn_finalizer.py', 'agent/turn_context.py')
    planned = identity.patched_sources({path: native_turn.unpatch(unpatch_web_turn_browser_api(read_native(path))) if path.endswith('api_server.py') else read_native(path) for path in paths})
    planned['gateway/platforms/api_server.py'] = approval.patch_native_session_source(planned['gateway/platforms/api_server.py'])
    planned['agent/turn_context.py'] = memory.patched_source(planned['agent/turn_context.py'])
    from deploy.hermes.patch_hermes_orchestration_input import EDITS as INPUT_EDITS
    original, guarded = INPUT_EDITS['agent/tool_executor.py'][0]
    approved_line = '        return _run_with_activity_heartbeat(agent, ref.name, lambda: execute(ref.args) if ref.name == "terminal" else _ui26_outer_effect(lambda: execute(ref.args)))'
    combined = '\n'.join('    '+line if line else line for line in guarded.split('\n'))
    combined = combined.replace('return execute(ref.args)', 'return execute(ref.args) if ref.name == "terminal" else _ui26_outer_effect(lambda: execute(ref.args))')
    def approval_executor(source):
        if combined in source:
            if source.count(combined) != 1: raise ValueError('duplicate_composed_input_guard')
            source = source.replace(combined, approved_line, 1)
        return approval.patch_native_executor_source(source)
    for path, patch in (
        ('gateway/platforms/api_server_runs.py', approval.patch_native_runs_source),
        ('agent/tool_executor.py', approval_executor),
        ('tools/approval_gateway_wait.py', approval.patch_native_waiter_source),
        ('tools/terminal_tool.py', approval.patch_native_terminal_source),
    ):
        planned[path] = patch(read_native(path))
    planned['ui26_message_identity.py'] = Path(identity.__file__).read_text()
    for path, kind in (('gateway/run_startup.py', 'startup'), ('gateway/run_shutdown.py', 'shutdown')):
        planned[path] = connections.patched_source(read_native(path), kind)
    planned['gateway/ui26_connections_bridge.py'] = Path(connections.__file__).read_text()
    for path, source in planned.items():
        compile(source, path, 'exec')
    from deploy.hermes.ui26_routines_hook import patch_native
    import tempfile
    # Owner's exact hash validator runs on staged bytes before ANY target write;
    # remove only our own exact call-site to permit byte-identical reapplication.
    with tempfile.TemporaryDirectory(prefix='ui26-native-plan-',dir='/tmp') as directory:
        staged=Path(directory)
        for path in ('cron/executions.py','cron/scheduler.py','cron/scheduler_tick.py'):
            target=staged/path;target.parent.mkdir(parents=True,exist_ok=True)
            source=read_native(path)
            target.write_text(_without_proactive(source) if path=='cron/scheduler.py' else source)
        patch_native(staged,apply=True)
        for path in ('cron/executions.py','cron/scheduler.py','cron/scheduler_tick.py'):
            planned[path]=(staged/path).read_text()
        planned['cron/scheduler.py']=_with_proactive(planned['cron/scheduler.py'])
    for path, source in planned.items():
        compile(source,path,'exec')
    from deploy.hermes.patch_hermes_orchestration_native import patch as orchestration_patch, CHANGES
    with tempfile.TemporaryDirectory(prefix='ui26-orchestration-plan-', dir='/tmp') as directory:
        staged = Path(directory)
        for path in CHANGES:
            target = staged/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(read_native(path))
        orchestration_patch(staged)
        for path in CHANGES:
            planned[path] = (staged/path).read_text()
    # The input patch must see already-planned approval bytes for shared files.
    # Stage all seams before writing anything to the owned source tree.
    from deploy.hermes.patch_hermes_orchestration_input import apply_patch as input_patch, EDITS
    with tempfile.TemporaryDirectory(prefix='ui26-input-plan-', dir='/tmp') as directory:
        staged = Path(directory)
        for path in EDITS:
            target = staged/path
            target.parent.mkdir(parents=True, exist_ok=True)
            # Use an isolated syntactic sentinel for the shared approval seam;
            # combine the two exact patches below without weakening either guard.
            target.write_text('def sentinel(agent, ref, execute):\n' + original + '\n' if path == 'agent/tool_executor.py' else (planned[path] if path in planned else read_native(path)))
        input_patch(staged)
        for path in EDITS:
            if path == 'agent/tool_executor.py':
                source = planned[path]
                if source.count(approved_line) != 1: raise ValueError('unsupported_combined_executor_seam')
                planned[path] = source.replace(approved_line, combined, 1)
            else:
                planned[path] = (staged/path).read_text()
    planned['gateway/platforms/api_server.py'] = native_turn.patched_source(planned['gateway/platforms/api_server.py'])
    planned['gateway/platforms/api_server_runs.py'] = native_turn.patched_runs_source(planned['gateway/platforms/api_server_runs.py'])
    planned['agent/memory_manager.py'] = native_turn.patch_memory_manager((root/'agent/memory_manager.py').read_text())
    planned['ui26_native_turn.py'] = Path(native_turn.__file__).with_name('ui26_native_turn.py').read_text()
    from .mimi_kernel import patch_web_turn_browser_sources
    planned['gateway/platforms/api_server.py'], planned['model_tools.py'] = patch_web_turn_browser_sources(
        planned['gateway/platforms/api_server.py'], (root/'model_tools.py').read_text())
    from deploy.hermes import patch_hermes_v17r_reliability as v17r_reliability
    for rel_path in v17r_reliability.PATCHERS:
        base_source = planned[rel_path] if rel_path in planned else read_native(rel_path)
        planned[rel_path] = v17r_reliability.patch(base_source, rel_path)
    for path, source in planned.items():
        compile(source, path, 'exec')
    planned = patch_window_turn_sources({**{path: read_native(path) for path in
        ('agent/tool_executor.py', 'agent/agent_runtime_helpers.py', 'model_tools.py')}, **planned})
    for path, source in planned.items():
        compile(source, path, 'exec')
    for path, source in planned.items():
        (root/path).write_text(source)
    return tuple(planned)


def compose(core_host, *, lab_root, identity_for, native_for, u01_request,
            legacy_scopes=(), tool_env=None, tool_bindings=None, source_objects=None, source_grants=None,
            feed_providers=None, preference_profiles=None, routine_providers=None,
            routine_bindings=(), memory_grants=(), registry=None, observations=None,
            materials=None, material_registry_factory=None, asr_executor=None, mm_bindings=None, native_asr=None, notification=None, approval=None,
            clock=None, source_bindings=None, routine_producer_selectors=None, enterprise=None, native_ui26_source=None, finance_import=None, schedule=None):
    """Return concrete services for App, reusing exactly core_host.store.

    legacy_scopes explicitly authorizes access to the WHOLE legacy Core store:
    its old task/event rows have no owner column. Never infer these grants from
    the mere existence of an authenticated user. identity_for must re-resolve
    selectors against the host's current session/profile authority.
    """
    from assisthub_core.groups import GroupsService
    from assisthub_core.goals import GoalsService, FIELDS as GOAL_FIELDS
    from assisthub_core.feed_state import FeedStateService
    from assisthub_core.chat_feedback import ChatFeedbackService, ChatFeedbackHost, HermesMessageAuthorizer
    from assisthub_core.preferences import CorePreferencesHost
    from assisthub_core.ui26_routines import RoutineService, dispatch_host
    from deploy.mimi_cli.ui26_connections import compose as connections, ConnectionHost
    from deploy.hermes.ui26_blocks import CoreBlockRepository, NativeRenderer, CoreBlocksHost, BlockError
    from deploy.hermes.ui26_actions import CoreActionService, NativeSessionSender
    store = core_host.store
    root = Path(lab_root).resolve()
    clock = clock or (lambda: datetime.now(timezone.utc))
    service = {}
    if mm_bindings is not None and not materials:
        raise ValueError('mm_host_requires_actual_attachments')
    if native_asr is not None and (not materials or not mm_bindings):
        raise ValueError('native_asr_requires_existing_mm_bindings')
    if source_bindings is not None:
        if source_objects is not None:
            raise ValueError('duplicate_source_bindings')
        source_objects = bind_connection_sources(source_bindings)
    service['connections'] = connections(store, sources=source_objects or {}, grants=source_grants or {}, clock=clock)
    service['groups'] = {'core': GroupsService(store)}
    service['mimi_goals'] = GoalsService(store)
    service['mimi_feed_source'] = ScopedFeed(service['connections'], feed_providers or {})
    service['mimi_feed_state'] = FeedStateService(store, service['mimi_feed_source'], clock)
    service['ui26.feed_summary'] = FeedSummary(service['mimi_feed_source'], service['mimi_feed_state'])
    service['routines_guard'] = RoutineService(store, routine_providers or {}, routine_bindings, clock)
    service['gu_renderer'] = CoreBlockRepository(store, NativeRenderer(root/'web/shared/genui/validate.mjs'))
    service['gu_actions'] = CoreActionService(store, service['gu_renderer'], NativeSessionSender(u01_request))
    # The authorizer chooses a native transport from the CURRENT trusted identity.
    def message_authorizer(identity, session_id, message_ids):
        return HermesMessageAuthorizer(NativeTransport(native_for(identity)))(identity, session_id, message_ids)
    service['gu_renderer'].message_authorizer = message_authorizer
    service['chat_feedback'] = ChatFeedbackService(store, message_authorizer, clock)
    service['core_host'] = core_host
    # Core's native tools and recovery guard, never a copy of domain algorithms.
    tool_bindings = tool_bindings or {}
    if set(legacy_scopes) - set(tool_bindings):
        raise ValueError('current_tool_bindings_required_for_legacy_scopes')
    from assisthub_core.tools.authority import GuardedWriter
    service['ui26.tool_contexts'] = {}
    for scope in legacy_scopes:
        authority, reference = tool_bindings[scope]
        current = authority.identity(reference)
        service['ui26.tool_contexts'][scope] = ToolContext(
            lambda: open_reader(store.db_path), dict(tool_env or {}), now=clock,
            command=GuardedWriter(store, authority, reference), authority=authority, binding_ref=reference,
            owner_ref=current.principal, scope=current.task_scope,
            memory=core_host.memory.bound_port(owner_ref=current.principal, scope=current.task_scope))
    from assisthub_core.ui26_task_restore import TrackingCore
    service['ui26.task_core'] = TrackingCore({scope: store for scope in legacy_scopes}, clock)
    if registry:
        service['org_formal'] = dict(registry)
    if observations:
        if not registry:
            raise ValueError('actual_organization_requires_formal_registry')
        from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations
        service['org_actual'] = OrgActual.from_store(store, registry['registry_path'],
            FileObservations(observations['path'], source_id=observations['source_id'],
                             coverage_path=observations.get('coverage_path')),
            source_id=registry['source_id'], readers=observations['readers'], writers=observations['writers'])
    if materials:
        from adapters.multimodal.ui26_materials import AttachmentMaterials, HermesMessageReader
        service['attachments'] = AttachmentMaterials(core_host, **materials)
        if native_ui26_source is not None:
            from deploy.mimi_cli.ui26_native_material import UI26NativeSource
            source = UI26NativeSource(core_host, service['attachments'], identity_for=identity_for, **native_ui26_source)
            core_host.material_authority.register_ui26_native_source(source)
            service['ui26.native_material_source'] = source
        if native_asr is not None:
            from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority, NativeASRScopeVerifier
            # The verifier is installed at Core construction, never swapped on
            # an already live MaterialAuthority. Its resolver rechecks native
            # ownership; shared/browser/group session grants cannot sign ASR.
            if not isinstance(core_host.material_authority.verifier, NativeASRScopeVerifier):
                raise ValueError('native_asr_requires_constructed_scope_verifier')
            if any(set(binding) != {'store'} for binding in mm_bindings.values()):
                raise ValueError('duplicate_native_asr_authority_ports')
            authority = NativeASRAuthority(core_host, service['attachments'], **native_asr)
            mm_bindings = {scope: dict(binding, context_factory=authority.context,
                grants=authority.grants) for scope, binding in mm_bindings.items()}
            service['ui26.asr_authority'] = authority
        if mm_bindings is not None:
            if material_registry_factory is not None or asr_executor is not None:
                raise ValueError('duplicate_mm_host_binding')
            mm = NativeMMHost(materials['registry_root'], mm_bindings)
            material_registry_factory = mm.registry_factory
            asr_executor = mm.executor
            service['ui26.mm_host'] = mm
        if material_registry_factory is not None:
            # Existing U09/U10 documented seam, preserving the native recovery guard.
            service['attachments']._registry_type = material_registry_factory
    if asr_executor:
        if 'attachments' not in service:
            raise ValueError('asr_requires_actual_materials')
        from adapters.multimodal.ui26_asr import ASRService
        authority = service.get('ui26.asr_authority')
        service['asr'] = ASRService(store, service['attachments'], asr_executor,
            request_authority=authority.request if authority is not None else None)
    if notification:
        from adapters.notify.ui26_notifications import (NotificationService, NotificationSources,
            TrustedChannels, ReservedOutbox, NotificationHost, NotificationError)
        # Existing native outbox only. No consumer/thread is started by composition.
        service['notifications'] = NotificationService(store,
            ReservedOutbox(notification['spool_dir'], source='ui26'),
            NotificationSources(notification['hermes_get'], service['mimi_feed_source']),
            TrustedChannels(service['connections'], notification['channels']))
        host = NotificationHost(service['notifications'], identity_for,
                                native_bindings=core_host.native_enterprise_bindings)
        core_host.bind_ui26('ui26_notifications', host.call)
        def notification_lookup(request):
            if (not isinstance(request,dict) or set(request)!={'outbox_id'} or
                    not isinstance(request['outbox_id'],str) or not request['outbox_id']):
                raise ServiceRejected('invalid_notification_lookup')
            return {'protected':service['notifications'].lookup_outbox(request['outbox_id']) is not None}
        if 'ui26_notification_lookup' not in core_host.ui26_hosts:
            core_host.bind_ui26('ui26_notification_lookup',notification_lookup)
    if schedule is not None:
        required={'server','notification_identity_for','can_read','channel_for','quiet_for'}
        if (not notification or not isinstance(schedule,dict) or
                not required <= set(schedule) or set(schedule) - required - {'tick_seconds'}):
            raise ValueError('trusted_schedule_configuration_required')
        server=schedule['server']
        if getattr(server,'services',None) is not core_host or getattr(core_host,'native_enterprise_bindings',None) is None:
            raise ValueError('trusted_schedule_core_mismatch')
        _,admission,_=server.configure_native_schedule_runtime(service['notifications'],identity_for=identity_for,
            notification_identity_for=schedule['notification_identity_for'],can_read=schedule['can_read'],
            channel_for=schedule['channel_for'],quiet_for=schedule['quiet_for'],clock=clock)
        def schedule_request(request):
            if (not isinstance(request,dict) or set(request)!={'selector','operation','args'} or
                    request['operation']!='queue' or not isinstance(request['selector'],str) or
                    not isinstance(request['args'],dict) or
                    set(request['args'])!={'event_id','version','advance_seconds','channel'}):
                raise ServiceRejected('invalid_schedule_request')
            try:
                result=admission.queue(request['selector'],now=clock(),**request['args'])
            except (PermissionError,NotificationError) as exc:
                raise ServiceRejected('schedule_admission_denied') from exc
            server._schedule_wakeup.set()
            return result
        server.enable_schedule_tick(schedule.get('tick_seconds',1.0))
        core_host.bind_ui26('ui26_schedule_reminders',schedule_request)
    if approval:
        from deploy.hermes.patch_hermes_approval import create_core_approval_service, install_native_approval_bridge
        service['approval'] = create_core_approval_service(store, approval['transport'], approval['action_bindings'])
        if approval.get('native_adapter') is not None:
            resolver = approval.get('identity_for_run')
            if not callable(resolver):
                raise ValueError('trusted_native_run_identity_required')
            service['ui26.approval_bridge'] = install_native_approval_bridge(
                approval['native_adapter'], service['approval'], identity_for_run=resolver,
                compensation_for_call=approval.get('compensation_for_call'))
    # These handlers retain CoreServiceHost's existing owner-only socket guard.
    # No handler becomes a generic MCP/model tool.
    def identities_get(selector):
        return identity_for(selector)
    connection_host = ConnectionHost(service['connections'], _IdentityMap(identity_for))
    core_host.bind_ui26('ui26_connections', lambda r: connection_host.call(r, privileged=True))
    preference_host = CorePreferencesHost(store, preference_profiles or {}, clock)
    def preferences(request):
        identity = identity_for(request.get('selector')) if isinstance(request, dict) else None
        binding = (preference_profiles or {}).get(request.get('selector')) if isinstance(request, dict) else None
        if not identity or identity.get('authenticated') is not True or not binding or binding['principal'] != identity.get('principal'):
            raise ServiceRejected('preferences_identity_unavailable')
        return preference_host.call(request, privileged=True)
    core_host.bind_ui26('ui26_preferences', preferences)
    producers = dict(routine_producer_selectors or {})
    if any(not isinstance(k, str) or not k or identity_for(k) is not None
           or not isinstance(v, str) or identity_for(v) is None for k, v in producers.items()):
        raise ValueError('distinct_bound_routine_producer_selector_required')
    def routine_identity(selector):
        if selector in producers:
            current = identity_for(producers[selector])
            return dict(current, routine_producer=True) if current and current.get('authenticated') is True else None
        current = identity_for(selector)
        if current and current.get('routine_producer'):
            raise ServiceRejected('browser_selector_cannot_be_routine_producer')
        return current
    core_host.bind_ui26('ui26_routines', lambda r: dispatch_host(service['routines_guard'], _IdentityMap(routine_identity), r, privileged=True))
    service['ui26.routine_identity'] = routine_identity
    feedback_host = ChatFeedbackHost(service['chat_feedback'], identities_get)
    core_host.bind_ui26('ui26_chat_feedback', feedback_host.call)
    block_host = CoreBlocksHost(service['gu_renderer'], identities_get)
    def blocks(request):
        try:
            return block_host.call(request)
        except BlockError as error:
            raise ServiceRejected('UI26_BLOCK_ERROR:' + json.dumps(dict(code=error.code, message=str(error), status=error.status))) from error
    core_host.bind_ui26('gu_renderer', blocks)
    def actions(request):
        if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}:
            raise ServiceRejected('invalid_ui26_action_request')
        identity = identity_for(request['selector'])
        if not identity or identity.get('authenticated') is not True:
            raise ServiceRejected('ui26_identity_unavailable')
        operation, args = request['operation'], request['args']
        if operation in ('submit','status') and isinstance(args, dict) and set(args) == {'payload'}:
            return getattr(service['gu_actions'], operation)(args['payload'], identity)
        if operation == 'plain' and isinstance(args, dict) and set(args) == {'session_id','message_id'}:
            return service['gu_actions'].plain(**args, identity=identity)
        raise ServiceRejected('invalid_ui26_action_operation')
    core_host.bind_ui26('gu_actions', actions)
    for domain, key, operations in (
        ('ui26_groups', 'groups', GroupsService.OPERATIONS),
        ('ui26_goals', 'mimi_goals', GOAL_FIELDS),
        ('ui26_feed_state', 'mimi_feed_state', ('get_feed_states','mark_feed_read','set_feed_rating')),
        ('ui26_approval','approval',('list','read','decision','undo','stop')),
        ('ui26_org_actual','org_actual',('snapshot','decide')),
        ('ui26_attachments','attachments',('policy','upload','lookup','cancel','original','bind','history')),
        ('ui26_asr','asr',('prepare','submit','resume','jobs')),
    ):
        actual = service.get(key)
        if actual is not None:
            if key == 'groups':
                actual = actual['core']
                operations = GroupsService.OPERATIONS
            core_host.bind_ui26(domain, SelectorDomain(actual, identity_for, operations))
    if finance_import is not None:
        if enterprise is not None:
            raise ValueError('duplicate_enterprise_binding')
        if 'attachments' not in service or 'ui26.native_material_source' not in service:
            raise ValueError('finance_import_requires_native_attachments')
        if not isinstance(finance_import, dict):
            raise ValueError('invalid_finance_import_options')
        options = dict(finance_import)
        provider_factory = options.pop('native_provider_factory', None)
        if provider_factory is not None:
            if not callable(provider_factory) or 'native_provider' in options:
                raise ValueError('invalid_native_finance_provider_factory')
            options['native_provider'] = provider_factory(service['ui26.native_material_source'])
            if options['native_provider'] is None:
                raise ValueError('native_finance_provider_factory_unconfigured')
        from deploy.mimi_cli.finance_import_factory import bind_finance_import
        service['enterprise'], service['enterprise.finance_import_port'] = bind_finance_import(
            core_host, bindings=core_host.native_enterprise_bindings,
            materials=service['attachments'], **options)
    elif enterprise is not None:
        from deploy.mimi_cli.enterprise_service import bind_enterprise
        service['enterprise'] = bind_enterprise(core_host, **enterprise)
    return service


class _IdentityMap:
    """Mapping facade that never snapshots a revocable selector identity."""
    def __init__(self, resolve):
        self.resolve = resolve

    def get(self, selector, default=None):
        result = self.resolve(selector)
        return result if result is not None else default


def bind_connection_sources(bindings):
    """Actual U07 constructors, host-only exact config; never probe on install.

    Bridge UID/GID facts are existing host grants. This factory does not alter
    memberships, service identities, sockets or production configuration.
    Bili's declared write capabilities are the installed same-account methods;
    source_grants remain a separate current Core permission map.
    """
    from adapters.ui26_connections import RemoteWecomSource, BilibiliSource
    from deploy.hermes.ui26_connections_bridge import BridgeClient
    sources = {}
    for scope, config in bindings.items():
        entries = {}
        if set(config) - {'wecom', 'bilibili'}:
            raise ValueError('unknown_host_source_binding')
        if 'wecom' in config:
            args = dict(config['wecom'])
            if set(args) != {'path','selector','profile','bot_id','trusted_server_uids','socket_group_gid'} or args['profile'] != scope[1]:
                raise ValueError('exact_cross_uid_bridge_binding_required')
            entries['wecom'] = RemoteWecomSource(BridgeClient(**args))
        if 'bilibili' in config:
            args = dict(config['bilibili'])
            required = {'cookie_reader','account_id','api','api_account_id','lifecycle'}
            if required - args.keys() or args.keys() - required - {'http'}:
                raise ValueError('exact_bilibili_account_binding_required')
            api, account = args.pop('api'), str(args.pop('api_account_id'))
            if account != str(args['account_id']):
                raise ValueError('bilibili_installed_account_mismatch')
            operations = {name:getattr(api,name) for name in ('collect','follow')}
            entries['bilibili'] = BilibiliSource(**args, installed_operations=operations)
        sources[scope] = entries
    return sources


def native_routine_hook(services, *, producer_selector, home, job_ids, source_timer=None):
    """Bind the actual existing service/producer identity; never create a ticker.

    Job IDs and results are native, with coverage initially lower-bound. No
    guessed Core attempt/usage price or session/seat mapping is introduced.
    """
    from deploy.hermes.ui26_routines import RoutineConsumer
    from deploy.hermes.ui26_routines_hook import NativeServicePort,NativeRoutineHook
    identity = services['ui26.routine_identity'](producer_selector)
    if not identity or identity.get('routine_producer') is not True:
        raise ValueError('native_routine_producer_selector_required')
    service = services['routines_guard']
    if any(('hermes',job_id) not in service.bindings for job_id in job_ids):
        raise ValueError('native_job_binding_required')
    # Resolve current identity on every callback, including revocation/rotation.
    class CurrentPort:
        def _port(self):
            current=services['ui26.routine_identity'](producer_selector)
            if not current or current.get('routine_producer') is not True:
                raise PermissionError('native_routine_producer_revoked')
            return NativeServicePort(service,current)
        def observe(self,*args):return self._port().observe(*args)
        def record_terminal(self,*args,**kwargs):return self._port().record_terminal(*args,**kwargs)
        def poll(self,identity):return self._port().poll(self._port().identity)
    current=CurrentPort()
    return NativeRoutineHook(RoutineConsumer(current,[identity]),current,home,job_ids,source_timer)


def bili_job_factory(services, *, preferences, identity_provider, account_mid, round_path,
                     scoring_setup=None):
    """U08 restored main kwargs, with its current U07 same-account grant.

    Merely constructs the published factory; never runs a round or reads cookies.
    No numeric score/threshold is supplied while user policy/source are pending.
    """
    import importlib.util
    path=Path(__file__).resolve().parents[1]/'mimi-bili/ui26_preferences.py'
    # Legacy producer modules use their published sibling import names.
    import sys
    directory=str(path.parent)
    if directory not in sys.path:sys.path.insert(0,directory)
    spec=importlib.util.spec_from_file_location('ui26_bili_preferences',path)
    module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
    round_path=Path(round_path)
    if not round_path.is_absolute() or not round_path.is_file() or round_path.name!='bili_round.py':
        raise ValueError('explicit_installed_bili_round_required')
    if scoring_setup is not None:
        # Explicit host-only opt-in; existing timer main receives paired capture
        # runner/reader and the concrete U08 scorer, before its final report.
        from deploy.mimi_cli.ui26_bili_scoring_host import build_scoring_job
        hermes=str(path.parents[1]/'hermes')
        if hermes not in sys.path:sys.path.insert(0,hermes)
        return build_scoring_job(services,preferences=preferences,
            identity_provider=identity_provider,account_mid=account_mid,
            round_path=round_path,**scoring_setup)
    grant=module.U07BiliGrant(services['connections'],identity_provider,account_mid=account_mid)
    return dict(preferences=preferences,identity_provider=identity_provider,authorized=grant,round_path=round_path)


_PROACTIVE = None


def configure_proactive_jobs(preferences, *, identities, target_sessions):
    """Trusted bootstrap of U08's real wrapper; no scheduler or sender added."""
    from deploy.hermes.ui26_proactive_hook import ProactiveJobHook
    global _PROACTIVE
    if _PROACTIVE is not None:
        raise ValueError('proactive_native_host_already_bound')
    if set(identities) != set(target_sessions) or any(not callable(fn) for fn in identities.values()):
        raise ValueError('exact_proactive_identity_session_bindings_required')
    _PROACTIVE = (ProactiveJobHook(preferences,dict(identities)),dict(target_sessions))
    return _PROACTIVE[0]


def run_proactive_native_job(job, *, scheduler, **options):
    """Called in place of the ONE native run_job call; preserve its tuple/options."""
    if _PROACTIVE is None or job['id'] not in _PROACTIVE[1]:
        return dict(native_result=scheduler.run_job(job,**options),decision=None)
    hook, sessions = _PROACTIVE
    return hook.run_native_job(job,scheduler=scheduler,target_session_id=sessions[job['id']],**options)


_PROACTIVE_OLD = '            success, output, final_response, error = run_job(job, **_run_kwargs)\n'
_PROACTIVE_NEW = '''            # ui26-native-proactive-v1: U08 gates the single original call.
            from deploy.mimi_cli.ui26_host import run_proactive_native_job
            job["execution_id"] = execution_id
            _ui26_proposal = run_proactive_native_job(job, scheduler=__import__(__name__, fromlist=["run_job"]), **_run_kwargs)
            if _ui26_proposal["native_result"] is None:
                # Native schema has no skip terminal. Persist a non-success with
                # explicit policy status, without output or any delivery call.
                _teardown_deferred()
                if _fire_claim_ownership_lost():
                    _record_fire_ownership_lost(job["id"], fire_owner, execution_id)
                    return True
                _ui26_reason = "ui26_policy_skip:" + str((_ui26_proposal["decision"] or {}).get("reason", "reserved_or_denied"))
                _ui26_mark = {"expected_fire_owner": fire_owner} if fire_owner is not None else {}
                _ui26_marked = mark_job_run(job["id"], False, _ui26_reason, status="policy_skipped", **_ui26_mark)
                if fire_owner is not None and not _ui26_marked:
                    _record_fire_ownership_lost(job["id"], fire_owner, execution_id)
                    return True
                finish_execution(execution_id, success=False, error=_ui26_reason, delivery_outcome="suppressed_policy")
                return True
            success, output, final_response, error = _ui26_proposal["native_result"]
'''


def _without_proactive(source):
    if '# ui26-native-proactive-v1' not in source:
        return source
    if source.count(_PROACTIVE_NEW) != 1:
        raise ValueError('changed_native_proactive_patch')
    return source.replace(_PROACTIVE_NEW,_PROACTIVE_OLD,1)


def _with_proactive(source):
    source=_without_proactive(source)
    if source.count(_PROACTIVE_OLD)!=1:
        raise ValueError('native_proactive_anchor_mismatch')
    source=source.replace(_PROACTIVE_OLD,_PROACTIVE_NEW,1)
    compile(source,'cron/scheduler.py','exec')
    return source


async def start_native_turn_bridge(core_host, *, services, ports, path, gateway_uid,
                                   group_gid=None, lineage_verifier=None):
    """I0 Core lifecycle: await start; retain returned bridge; await close on shutdown.

    A NATIVE_DRAIN_PENDING close error retains in-flight writes: keep Store open
    and retry close after those handlers finish.
    services/ports are the SAME scope maps retained by C2 ProfilesHost. Issuer
    configuration belongs to those Core service constructors, never this bridge.
    A separate native process calls configure_native_turn_adapter with explicit
    path/core UID/owner after its adapter/runner exist. No config is discovered.
    """
    from assisthub_core.ui26_native_turn_transport import NativeTurnServer
    if set(services) != set(ports):
        raise ValueError('exact_existing_scope_ports_required')
    bridge = NativeTurnServer(core_host.store,
        {scope: (service, ports[scope]) for scope, service in services.items()},
        path=path, gateway_uid=gateway_uid, group_gid=group_gid,
        lineage_verifier=lineage_verifier,
        socket_recovery=getattr(core_host, 'mimi_socket_recovery', None))
    return await bridge.start()


def configure_native_turn_adapter(adapter, *, path, core_uid, owner, group_gid=None):
    """I0 native lifecycle, after prepare_native_sources(copy); no key distribution."""
    from assisthub_core.ui26_native_turn_transport import NativeTurnClient
    from ui26_native_turn import configure
    client = NativeTurnClient(path=path, core_uid=core_uid, group_gid=group_gid)
    configure(adapter, client=client, owner=owner)
    return client


async def start_native_lineage_verifier(*, session_dbs, path, core_uid, group_gid=None):
    """I0 native-side lifecycle; pass actual per-profile SessionDB instances.

    Core supplies LineageVerifierPort(path=..., native_uid=...) to its existing
    bridge's lineage_verifier argument. Both paths and UIDs are explicit config.
    Retain this server and await close during native shutdown.
    """
    from ui26_native_turn import NativeLineageServer
    return await NativeLineageServer(session_dbs=session_dbs, path=path,
                                    core_uid=core_uid, group_gid=group_gid).start()
