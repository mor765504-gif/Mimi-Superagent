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


def compose(core_host, *, lab_root, identity_for, native_for, u01_request,
            legacy_scopes=(), tool_env=None, source_objects=None, source_grants=None,
            feed_providers=None, preference_profiles=None, routine_providers=None,
            routine_bindings=(), memory_grants=(), registry=None, observations=None,
            materials=None, material_registry_factory=None, asr_executor=None, notification=None, approval=None,
            clock=None):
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
    service['chat_feedback'] = ChatFeedbackService(store, message_authorizer, clock)
    service['core_host'] = core_host
    # Core's native tools and recovery guard, never a copy of domain algorithms.
    service['ui26.tool_contexts'] = {scope: ToolContext(
        lambda: open_reader(store.db_path), dict(tool_env or {}), now=clock,
        command=store.command) for scope in legacy_scopes}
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
        if material_registry_factory is not None:
            # Existing U09/U10 documented seam, preserving the native recovery guard.
            service['attachments']._registry_type = material_registry_factory
    if asr_executor:
        if 'attachments' not in service:
            raise ValueError('asr_requires_actual_materials')
        from adapters.multimodal.ui26_asr import ASRService
        service['asr'] = ASRService(store, service['attachments'], asr_executor)
    if notification:
        from adapters.notify.ui26_notifications import (NotificationService, NotificationSources,
            TrustedChannels, ReservedOutbox, NotificationHost)
        # Existing native outbox only. No consumer/thread is started by composition.
        service['notifications'] = NotificationService(store,
            ReservedOutbox(notification['spool_dir'], source='ui26'),
            NotificationSources(notification['hermes_get'], service['mimi_feed_source']),
            TrustedChannels(service['connections'], notification['channels']))
        host = NotificationHost(service['notifications'], identity_for)
        core_host.bind_ui26('ui26_notifications', host.call)
    if approval:
        from deploy.hermes.patch_hermes_approval import create_core_approval_service
        service['approval'] = create_core_approval_service(store, approval['transport'], approval['action_bindings'])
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
    core_host.bind_ui26('ui26_routines', lambda r: dispatch_host(service['routines_guard'], _IdentityMap(identity_for), r, privileged=True))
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
    return service


class _IdentityMap:
    """Mapping facade that never snapshots a revocable selector identity."""
    def __init__(self, resolve):
        self.resolve = resolve

    def get(self, selector, default=None):
        result = self.resolve(selector)
        return result if result is not None else default
