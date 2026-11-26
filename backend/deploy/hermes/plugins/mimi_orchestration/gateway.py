"""Gateway-owned assembly. No credentials, transport, database or model defaults."""
import asyncio
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar, copy_context
import json
from pathlib import Path
import uuid
import os
import time
import copy
from types import SimpleNamespace


def _fields(**types):
    fields = {key: {'type': value} for key, value in types.items()}
    for key, schema in fields.items():
        if schema['type'] == 'array':
            schema['items'] = {'type': 'object'} if key in ('nodes', 'edges') else {'type': 'string'}
    return fields


METHODS = {
    'submit_plan': _fields(request_id='string', decision_revision='integer', nodes='array', edges='array'),
    'amend_task': _fields(request_id='string', task_id='string', expected_revision='integer', message_id='string', amendment='object'),
    'append_context': _fields(request_id='string', task_id='string', message_id='string', content_ref='string'),
    'stop_task': _fields(request_id='string', task_id='string', expected_generation='integer', reason='string'),
    'resume_task': _fields(request_id='string', task_id='string', expected_revision='integer'),
    'status': _fields(task_ids='array'),
}
# Public v1 schemas describe data, never trusted identity or execution secrets.
RESULT_RULE = {
    'type': 'object',
    'description': 'Declared result condition. Only a registered host verifier can mark it verified; an unregistered name remains unverified.',
    'properties': {
        'kind': {'type': 'string', 'enum': ['artifact_contract', 'native_check', 'core_readback', 'c0_judgement']},
        'name': {'type': 'string', 'minLength': 1, 'description': 'Registered verifier name. native_summary_equals is the built-in exact native text check.'},
        'expected': {'type': 'string', 'description': 'Required for native_summary_equals: exact expected summary from one completed native child.'},
        'refs': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Nonsecret artifact, check or Core readback references needed by the named condition.'},
    }, 'required': ['kind', 'name'], 'additionalProperties': False,
}
NODE = {
    'type': 'object', 'properties': {
        'node_key': {'type': 'string', 'minLength': 1, 'description': 'Unique local key within this plan; accepted response maps it to durable task_id.'},
        'goal': {'type': 'string', 'minLength': 1, 'description': 'The concrete task objective and constraints.'},
        'context_refs': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Existing context/artifact references; use [] when none.'},
        'result_rule': RESULT_RULE,
        'execution_profile_ref': {'type': 'string', 'minLength': 1, 'description': 'Existing authorized execution profile reference; not a model name, provider key or command.'},
        'environment_ref': {'type': 'string', 'minLength': 1, 'description': 'Existing host-authorized environment reference, not an arbitrary path.'},
        'resource_claims': {'type': 'object', 'minProperties': 1, 'additionalProperties': {'type': 'integer', 'minimum': 1},
                            'description': 'Map configured resource keys to positive units, e.g. {"workspace-slots":1}. The host owns actual capacities.'},
        'retry_policy_ref': {'type': 'string', 'description': 'Existing native retry policy reference; omit to inherit the current native policy. No extra retry loop.'},
        'priority': {'type': 'integer', 'description': 'Optional scheduling priority; does not expand resource or tool authority.'},
        'deadline': {'type': 'number', 'description': 'Optional epoch timestamp deadline; preserved across restart/recovery and never extended.'},
        'parent_task_id': {'type': 'string', 'minLength': 1, 'description': 'Optional parent task_id or node_key in the same plan for task tree lineage.'},
        'environment_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit Seam-4 environment_id bound to this task.'},
        'node_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit execution node_id bound to this task.'},
        'window_id': {'type': 'string', 'minLength': 1, 'description': 'Optional explicit GUI/browser window_id bound to this task.'},
    }, 'required': ['node_key', 'goal', 'context_refs', 'result_rule', 'execution_profile_ref', 'environment_ref', 'resource_claims'],
    'additionalProperties': False,
}
EDGE = {
    'type': 'object', 'properties': {
        'upstream': {'type': 'string', 'minLength': 1, 'description': 'A node_key in this plan or existing same-scope task_id.'},
        'downstream': {'type': 'string', 'minLength': 1, 'description': 'A new node_key in this plan that depends on upstream.'},
        'required_revision': {'type': 'integer', 'minimum': 1, 'description': 'Exact current upstream requirement revision. New tasks start at 1; use status before referencing an existing task.'},
        'result_gate': {'type': 'string', 'enum': ['result_verified', 'result_available'],
                        'description': 'result_verified is the default. Choose result_available only for an explicitly allowed draft dependency.'},
    }, 'required': ['upstream', 'downstream', 'required_revision'], 'additionalProperties': False,
}
METHODS['submit_plan']['nodes'].update(items=NODE, minItems=1, description='New tasks, accepted atomically with their dependency edges.')
METHODS['submit_plan']['edges'].update(items=EDGE, description='Acyclic dependencies; [] for independent tasks.')
METHODS['submit_plan']['decision_revision'].update(minimum=1, description='Revision of this C0 planning decision; not the writer epoch or attempt generation.')
METHODS['amend_task']['amendment'].update(
    properties={
        'goal': NODE['properties']['goal'], 'context_refs': NODE['properties']['context_refs'], 'result_rule': RESULT_RULE,
        'text': {'type':'string', 'description':'The new instruction to preserve through native request preparation.'},
        'source_ref': {'type':'string', 'description':'Reference to the original instruction source.'},
        'content_ref': {'type':'string', 'description':'Reference to the amendment content.'},
    }, minProperties=1, additionalProperties=False,
    description='Changes task requirements, not profile/environment/resources or permissions. Revision increments atomically; old result basis becomes stale.')
for method, fields in METHODS.items():
    for key, field in fields.items():
        if key == 'request_id':
            field.update(minLength=1, description='Stable idempotency ID for this command. Reuse only for an identical retry; changed content requires a new ID.')
        elif key == 'message_id':
            field.update(minLength=1, description='Stable ID of the logical input, preserved across redelivery and attempts.')
        elif key == 'task_id':
            field.update(minLength=1, description='Durable task_id returned by submit_plan, within the current trusted scope.')
        elif key == 'expected_revision':
            field.update(minimum=1, description='Task requirement revision observed by status; mismatch is a conflict.')
        elif key == 'expected_generation':
            field.update(minimum=0, description='Attempt generation observed by status; queued tasks use 0. Stop remains pending until native quiet is known.')
METHODS['status']['task_ids']['description'] = 'Task IDs in the current trusted scope. [] returns no tasks; retain IDs from submit_plan.'
METHODS['append_context']['content_ref']['description'] = 'Existing context reference; adds information without changing the requirement revision or authority.'

METHOD_DESCRIPTIONS = {
    'submit_plan': 'Durably accept a new task DAG. Independent ready nodes run natively when authorized resources are available; full capacity queues rather than running inline. ACCEPTED means saved, not started or complete. Preserve returned task IDs.',
    'amend_task': 'Change an existing task at the expected requirement revision and persist a logical instruction. Native delivery/actual request consumption are separate states. Previously prepared actions and results become stale where their basis changed.',
    'append_context': 'Add a durable logical context input to an existing task without expanding permissions or silently changing its goal. Delivery acknowledgement does not prove consumption.',
    'stop_task': 'Persist stop intent for the observed attempt generation and request native interruption. Do not claim stopped or free resources until status has native quiet evidence.',
    'resume_task': 'Record an explicit continuation decision at the current requirement revision after reconciliation permits it. Does not resurrect an old attempt or automatically repeat unknown external actions.',
    'status': 'Read named tasks in the trusted current scope: requirements, attempts, input delivery/consumption, results, resources and notification states. Unknown is not idle or successful.',
}

_TURN = ContextVar('mimi_orchestration_turn', default=None)


def rejected(args, reason):
    return {'request_id': args.get('request_id'), 'outcome': 'REJECTED', 'refs': {},
            'revision': None, 'waiting_reason': reason}


@contextmanager
def gateway_turn(runner, turn, agent):
    """Called only by the native gateway, after its existing ingress ACL checks."""
    service = getattr(runner, '_mimi_orchestration', None)
    token = _TURN.set((service, turn, agent) if service else None)
    try:
        yield
    finally:
        _TURN.reset(token)


def dispatch_tool(method, args):
    binding = _TURN.get()
    if binding is None:
        return json.dumps(rejected(args, 'CAPABILITY_UNAVAILABLE:trusted_gateway_context'))
    service, turn, agent = binding
    # Synchronous registry handlers run on native agent threads. Never block the host loop.
    try:
        if asyncio.get_running_loop() is service.loop:
            return json.dumps(rejected(args, 'CAPABILITY_UNAVAILABLE:agent_thread_required'))
    except RuntimeError:
        pass
    future = asyncio.run_coroutine_threadsafe(service.command(method, args, turn, agent), service.loop)
    return json.dumps(future.result())


def _identity(parts):
    return json.dumps(parts, separators=(',', ':'), ensure_ascii=False)


def _profile_name(source):
    from gateway.session_identity import identity_of
    identity = identity_of(source)
    return identity.runtime_profile if identity is not None else (source.profile or 'default')


def _ui26_native_turn():
    try:
        import ui26_native_turn
        return ui26_native_turn
    except ModuleNotFoundError as exc:
        if exc.name != 'ui26_native_turn':
            raise
        from deploy.hermes import ui26_native_turn
        return ui26_native_turn


class HostPolicy:
    """Concrete policy from trusted profile config and native ingress context.

    Tool arguments cannot supply principals, capacities, credentials, paths or
    parent agents. Existing ingress ACL and tool allowlists run before this seam.
    A missing live authorized parent after whole-host restart remains explicit.
    """
    def __init__(self, runner, config, host_db=None):
        self.runner, self.config, self.host_db = runner, config, host_db
        self.writer_owner = 'gateway:' + uuid.uuid4().hex
        self.parents = {}
        self.runtime = None
        self.restore_tasks, self.restore_reasons, self.retry_after, self.restore_errors = {}, {}, {}, {}
        self.verifiers = {'native_summary_equals': self._summary_equals}

    @staticmethod
    def _summary_equals(task, event):
        rule = task.get('result_rule', {})
        rows = (event.get('receipt') or {}).get('results', [])
        expected = rule.get('expected')
        return (rule.get('kind') == 'native_check' and isinstance(expected, str)
                and len(rows) == 1 and rows[0].get('status') == 'completed'
                and rows[0].get('summary') == expected)

    def authorize_context(self, turn, agent):
        ref = getattr(turn, 'ui26_turn_ref', None)
        if ref is not None:
            _ui26_native_turn().validate_ref(self.runner, ref)
        src = getattr(turn, 'source', None)
        message = getattr(turn, 'inbound_message_id', None)
        if src is None or not message or not getattr(src, 'user_id', None):
            return None
        if getattr(src, 'profile_route_rejected', False):
            return None
        platform = getattr(src.platform, 'value', src.platform)
        profile = _profile_name(src)
        from gateway.session_identity import transport_profile_of
        namespace = [str(platform), transport_profile_of(src), profile, getattr(src, 'scope_id', None)]
        principal = _identity(namespace + ['user', str(src.user_id)])
        scope = _identity(namespace + ['chat', str(src.chat_id), src.thread_id])
        # The source profile must be explicitly enabled; no cross-profile grant.
        settings = (getattr(turn, 'user_config', {}) or {}).get('mimi_orchestration', {})
        if settings.get('enabled') is not True:
            return None
        profiles = settings.get('execution_profiles', {})
        if not isinstance(profiles, dict):
            return None
        self.parents[(principal, scope)] = (turn, agent, settings, copy_context())
        if self.host_db is not None:
            # Only native SessionSource fields; trust flags and credentials are excluded.
            from gateway.session_identity import transport_profile_of
            source = {name: getattr(src, name, None) for name in (
                'chat_id', 'chat_type', 'user_id', 'user_id_alt', 'thread_id', 'scope_id', 'parent_chat_id', 'profile')}
            source['platform'] = str(platform)
            metadata = dict(source=source, transport_profile=transport_profile_of(src), runtime_profile=profile,
                            session_key=turn.session_key, session_id=turn.session_id,
                            inbound_message_id=str(message), principal_ref=principal, scope_ref=scope,
                            cwd=getattr(agent, 'session_cwd', None) or (None if ref is not None else os.getcwd()), ui26_turn_ref=ref)
            with self.host_db._lock:
                if self.host_db._conn.in_transaction:
                    raise RuntimeError('PERSISTENCE_FAILED: host transaction active')
                with self.host_db._conn:
                    self.host_db._conn.execute(
                        'INSERT INTO mimi_gateway_scopes VALUES (?,?) ON CONFLICT(scope_key) DO UPDATE SET metadata=excluded.metadata',
                        (_identity([principal, scope]), json.dumps(metadata)))
        return dict(principal_ref=principal, scope_ref=scope, ui26_turn_ref=ref,
                    origin_event_id=_identity(namespace + ['event', str(src.chat_id), str(message)]))

    def schedule_restore(self, key, ui26_turn_ref=None):
        if self.host_db is None or key in self.restore_tasks or time.monotonic() < self.retry_after.get(key, 0):
            return
        job = asyncio.get_running_loop().create_task(self._restore_scope(key, ui26_turn_ref))
        self.restore_tasks[key] = job
        def done(future):
            self.restore_tasks.pop(key, None)
            try:
                future.result()
            except Exception:
                self.restore_reasons[key] = 'WAIT_CAPABILITY'
            if self.runtime is not None:
                self.runtime.wake()
        job.add_done_callback(done)

    async def restore_accepted(self, store):
        for task in store.all('tasks'):
            key = (task['principal_ref'], task['scope_ref'])
            if task['disposition'] == 'OPEN' and key not in self.parents:
                self.schedule_restore(key, task.get('ui26_turn_ref'))
        if self.restore_tasks:
            await asyncio.gather(*list(self.restore_tasks.values()))

    async def _restore_scope(self, key, ui26_turn_ref=None):
        with self.host_db._lock:
            row = self.host_db._conn.execute('SELECT metadata FROM mimi_gateway_scopes WHERE scope_key=?',
                                            (_identity(list(key)),)).fetchone()
        if row is None:
            self.restore_reasons[key] = 'WAIT_CAPABILITY'
            self.retry_after[key] = time.monotonic() + 30
            return
        metadata = json.loads(row[0])
        # Accepted task authority is immutable; latest scope metadata is only a locator.
        metadata['ui26_turn_ref'] = ui26_turn_ref
        try:
            # Use the gateway executor and its context propagation. No model turn.
            rebuilt = await self.runner._run_in_executor_with_context(self._rebuild_parent, metadata, key)
            if rebuilt is not None:
                self.parents[key] = rebuilt
                self.restore_reasons.pop(key, None)
            else:
                self.restore_reasons[key] = 'WAIT_CAPABILITY'
        except Exception as exc:
            self.restore_errors[key] = type(exc).__name__
            # Credentials/config may recover independently. Retry deterministically,
            # never retry native execution or replace an uncertain old attempt.
            self.restore_reasons[key] = 'WAIT_PROVIDER'
        self.retry_after[key] = time.monotonic() + 30

    def _rebuild_parent(self, metadata, key):
        original_session_id = metadata['session_id']
        descriptor = None
        if metadata.get('ui26_turn_ref') is not None:
            descriptor = _ui26_native_turn().validate_ref(self.runner, metadata['ui26_turn_ref'])
            metadata = dict(metadata)
            metadata['session_id'] = descriptor['effective_native_sid']
            metadata['inbound_message_id'] = descriptor['event_id']
            if metadata['source'].get('chat_id') != descriptor['route_id']:
                return None
            if not metadata.get('cwd'):
                return None
        from gateway.session import SessionSource, SessionContext, build_session_context_prompt
        from gateway.run_turn_runner import TurnRunner
        from gateway.run import _load_gateway_config, _current_max_iterations, _platform_config_key
        from hermes_cli.config import load_config_readonly
        from gateway.session_identity import transport_profile_of, identity_of, resolve_identity
        from gateway.session_context import scoped_current_session_id
        from tools.approval_context import set_current_session_key, reset_current_session_key
        from agent.runtime_cwd import set_session_cwd, reset_session_cwd
        from run_agent import AIAgent
        source = self.runner._restored_source(SimpleNamespace(
            origin=SessionSource.from_dict(metadata['source']), transport_profile=metadata.get('transport_profile')))
        if source is not None and identity_of(source) is None and not self.runner.config.multiplex_profiles:
            resolve_identity(source, runner=self.runner, **(dict(transport_profile=metadata.get('transport_profile')) if descriptor is not None else {}))
        if source is None or _profile_name(source) != metadata.get('runtime_profile') or not self.runner._resume_owner_authorized(metadata['session_key'], source):
            return None
        namespace = [source.platform.value, transport_profile_of(source), _profile_name(source), source.scope_id]
        reconstructed = (_identity(namespace + ['user', str(source.user_id)]),
                         _identity(namespace + ['chat', str(source.chat_id), source.thread_id]))
        if (metadata['principal_ref'], metadata['scope_ref']) != key or reconstructed != key:
            return None
        # Verify original parent exists; never reinterpret another user's latest
        # SessionEntry.origin as authority for this accepted task.
        parent_db = self.runner.session_store._db_for_key(metadata['session_key'])
        if parent_db is None or parent_db.get_session(original_session_id) is None or parent_db.get_session(metadata['session_id']) is None:
            return None
        if descriptor is not None:
            descriptor = _ui26_native_turn().reconcile_current_head(self.runner, metadata['ui26_turn_ref'], parent_db)
            metadata['session_id'] = descriptor['effective_native_sid']
            if parent_db.get_session(metadata['session_id']) is None:
                return None
        source.message_id = metadata['inbound_message_id']
        session_context = SessionContext(source, list(self.runner.adapters), {},
            session_key=metadata['session_key'], session_id=metadata['session_id'])
        with ExitStack() as stack:
            stack.enter_context(self.runner._profile_scope_for_source(source))
            stack.enter_context(self.runner._session_env_scope(session_context))
            stack.enter_context(scoped_current_session_id(metadata['session_id']))
            if metadata.get('ui26_turn_ref') is not None:
                current_cwd = _ui26_native_turn().configured_cwd(load_config_readonly())
                if not current_cwd or Path(current_cwd).resolve() != Path(metadata['cwd']).resolve():
                    return None
            cwd_token = set_session_cwd(metadata['cwd'])
            stack.callback(reset_session_cwd, cwd_token)
            approval_token = set_current_session_key(metadata['session_key'])
            stack.callback(reset_current_session_key, approval_token)
            user_config = load_config_readonly()
            settings = user_config.get('mimi_orchestration', {})
            if settings.get('enabled') is not True:
                return None
            local_runner = copy.copy(self.runner)
            platform = _platform_config_key(source.platform)
            enabled, disabled = local_runner._resolve_turn_toolsets(user_config, source, platform)
            model, runtime = local_runner._resolve_session_agent_runtime(
                source=source, session_key=metadata['session_key'], user_config=user_config)
            ctx = SimpleNamespace(source=source, session_key=metadata['session_key'],
                session_id=metadata['session_id'], inbound_message_id=metadata['inbound_message_id'],
                user_config=user_config, AIAgent=AIAgent, enabled_toolsets=enabled, disabled_toolsets=disabled,
                context_prompt=build_session_context_prompt(session_context), channel_prompt='',
                ui26_turn_ref=metadata.get('ui26_turn_ref'))
            factory = TurnRunner(local_runner, ctx)
            reasoning = local_runner._resolve_session_reasoning_config(
                source=source, session_key=ctx.session_key, model=model)
            local_runner._service_tier = local_runner._resolve_session_service_tier(source=source, session_key=ctx.session_key)
            route = local_runner._resolve_turn_agent_config('', model, runtime)
            parent = factory._build_fresh_agent(route, platform, factory._combined_ephemeral_prompt(),
                _current_max_iterations(), reasoning, local_runner._provider_routing, factory._skip_context_files(platform))
            parent.session_cwd = metadata['cwd']
            return ctx, parent, settings, copy_context()

    def _resolve_common(self, task):
        bound = self.parents.get((task.get('principal_ref'), task.get('scope_ref')))
        if bound is None:
            key = (task.get('principal_ref'), task.get('scope_ref'))
            self.schedule_restore(key, task.get('ui26_turn_ref'))
            return None, self.restore_reasons.get(key, 'WAIT_CAPABILITY')
        turn, parent, settings, context = bound
        rule = settings.get('execution_profiles', {}).get(task.get('execution_profile_ref'))
        if not isinstance(rule, dict) or rule.get('source_profile') != _profile_name(turn.source):
            return None, 'WAIT_CAPABILITY'
        env = settings.get('environments', {}).get(task.get('environment_ref'))
        cwd = getattr(parent, 'session_cwd', None) or (None if task.get('ui26_turn_ref') is not None else os.getcwd())
        if not isinstance(env, dict) or not cwd or not env.get('cwd'):
            return None, 'WAIT_ENVIRONMENT'
        if Path(cwd).resolve() != Path(env['cwd']).resolve():
            return None, 'WAIT_ENVIRONMENT'
        capacities = settings.get('resource_capacities', {})
        if not capacities or any(not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in capacities.values()):
            return None, 'WAIT_RESOURCE'
        env_meta = {k: env[k] for k in ('environment_id', 'node_id', 'window_id') if isinstance(env.get(k), str) and env[k].strip()}
        return (turn, parent, settings, context, rule, capacities, str(Path(cwd).resolve()), env_meta), None

    def _resolve(self, task):
        resolved, reason = self._resolve_common(task)
        if reason:
            return None, reason
        turn, parent, settings, context, rule, capacities, cwd, env_meta = resolved
        # An external profile is never a fallback to native model execution.
        if rule.get('executor_ref') is not None:
            return None, 'WAIT_CAPABILITY'
        # Preserve configured native delegation routing, with inherited model only
        # when the existing delegation config deliberately inherits the parent.
        cfg = dict((getattr(turn, 'user_config', {}) or {}).get('delegation') or {})
        if not cfg.get('model'):
            cfg['model'] = getattr(parent, 'model', None)
        if not cfg.get('model') or cfg.get('command'):
            return None, 'WAIT_CAPABILITY'
        capacity = cfg.get('max_concurrent_children')
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            return None, 'WAIT_RESOURCE'
        return (turn, parent, cfg, capacity, capacities, context, env_meta), None

    def _current_external_scope(self, binding, executor_ref):
        bound = self.parents.get((binding.get('principal_ref'), binding.get('scope_ref')))
        check = getattr(self.runner, '_mimi_execution_authorize', None)
        if bound is None or not callable(check):
            return False
        turn = bound[0]
        if (binding.get('native_profile_ref') != _profile_name(turn.source)
                or binding.get('native_session_key') != turn.session_key):
            return False
        try:
            ref = binding.get('ui26_turn_ref')
            if ref is not None:
                _ui26_native_turn().validate_ref(self.runner, ref)
            elif not self.runner._resume_owner_authorized(turn.session_key, turn.source):
                return False
            return check(binding, executor_ref) is True
        except Exception:
            return False

    def _external_profile(self, name):
        catalog = getattr(self.runner, '_mimi_execution_catalog', None)
        if catalog is None or not isinstance(name, str) or not name:
            return None
        profile = getattr(catalog, 'processes', {}).get(name)
        if profile is not None:
            return profile
        return getattr(catalog, 'oar', {}).get(name)

    def _external_binding(self, task, resolved):
        turn, parent, settings, context, rule, capacities, cwd, env_meta = resolved
        from .contracts import ContractError, sanitize_seat_id, validate_mcp_tool_scopes, validate_session_id
        from .execution_port import ScopedMcpBridge
        name = rule.get('executor_ref')
        profile = self._external_profile(name)
        if profile is None:
            return {'status': 'WAIT_CAPABILITY'}
        if profile.cwd != cwd:
            return {'status': 'WAIT_ENVIRONMENT'}
        claims = task.get('resource_claims', {})
        if type(claims.get(profile.resource_key)) is not int or claims[profile.resource_key] < 1:
            return {'status': 'WAIT_RESOURCE'}
        value = dict(profile.descriptor(), ui26_turn_ref=task.get('ui26_turn_ref'),
                     resource_claims=dict(claims), resource_capacities=dict(capacities),
                     native_session_key=turn.session_key, native_profile_ref=_profile_name(turn.source),
                     **env_meta)
        if task.get('seat_id') is not None:
            try:
                value['seat_id'] = sanitize_seat_id(task['seat_id'])
            except ContractError:
                return {'status': 'WAIT_CAPABILITY'}
        raw_sid = (
            task.get('resume_session_id')
            if task.get('resume_session_id') is not None
            else task.get('external_session_id')
        )
        if raw_sid is not None or task.get('resume_required') is True:
            caps = profile.capabilities()
            if not caps.get('resume'):
                return {'status': 'WAIT_CAPABILITY'}
            if raw_sid is None:
                return {'status': 'WAIT_CAPABILITY'}
            try:
                value['external_session_id'] = validate_session_id(raw_sid)
            except ContractError:
                return {'status': 'WAIT_CAPABILITY'}
            if task.get('resume_required') is True:
                value['resume_required'] = True
        profile_scopes = getattr(profile, 'mcp_tool_scopes', ())
        if profile_scopes:
            req_scopes = task.get('mcp_tool_scopes')
            if req_scopes is not None:
                try:
                    scopes = validate_mcp_tool_scopes(req_scopes)
                except ContractError:
                    return {'status': 'WAIT_CAPABILITY'}
                if not set(scopes) <= set(profile_scopes):
                    return {'status': 'WAIT_CAPABILITY'}
            else:
                scopes = profile_scopes
            value['mcp_tool_scopes'] = list(scopes)
            mcp_bridge = getattr(self.runner, '_mimi_plugin_chat_tool_bridge', None)
            host_identity = getattr(self.runner, '_mimi_plugin_host_identity', None)
            if mcp_bridge is not None and host_identity is not None:
                listed = ScopedMcpBridge(
                    mcp_bridge,
                    host_identity,
                    scopes,
                    session_id=turn.session_key,
                    run_id=task.get('task_id'),
                ).list_scoped_tools()
                if listed.get('ok'):
                    value['mcp_tools'] = listed['tools']
        elif task.get('mcp_tool_scopes'):
            return {'status': 'WAIT_CAPABILITY'}
        if not self._current_external_scope(dict(task, **value), name):
            return {'status': 'WAIT_CAPABILITY'}
        return value

    def authorize_external(self, binding, executor_ref):
        # Recheck current authority; config/identity rotation cannot widen a pinned attempt.
        resolved, reason = self._resolve_common(binding)
        if reason or resolved[4].get('executor_ref') != executor_ref:
            return False
        value = self._external_binding(binding, resolved)
        if 'status' in value:
            return False
        pinned_keys = (
            'backend_kind', 'executor_ref', 'executor_revision', 'execution_kind',
            'native_session_key', 'native_profile_ref',
        )
        if not all(binding.get(k) == value[k] for k in pinned_keys):
            return False
        if value.get('backend_kind') == 'oar' and binding.get('oar_runtime') != value.get('oar_runtime'):
            return False
        allowed_scopes = set(value.get('mcp_tool_scopes', ()))
        requested_scopes = set(binding.get('mcp_tool_scopes', ()))
        if not requested_scopes <= allowed_scopes:
            return False
        return True

    def authorize_oar(self, binding, action, details):
        executor_ref = (binding or {}).get('executor_ref')
        if not isinstance(executor_ref, str) or not executor_ref:
            return False
        return self.authorize_external(binding, executor_ref)

    def authorize_inference(self, binding, executor_ref):
        catalog = getattr(self.runner, '_mimi_execution_catalog', None)
        return bool(catalog is not None and executor_ref in catalog.inference
                    and self._current_external_scope(binding, executor_ref))

    def resolve_binding(self, task):
        common, reason = self._resolve_common(task)
        if reason:
            return {'status': reason}
        if common[4].get('executor_ref') is not None:
            return self._external_binding(task, common)
        resolved, reason = self._resolve(task)
        if reason:
            return {'status': reason}
        return {'ui26_turn_ref': task.get('ui26_turn_ref'), 'resource_capacities': dict(resolved[4]), 'native_session_key': resolved[0].session_key, 'native_profile_ref': _profile_name(resolved[0].source), **resolved[6]}

    def read_native_receipt(self, binding, delegation_id):
        # Source locator was injected by this host, never supplied by tool JSON.
        key = (binding.get('principal_ref'), binding.get('scope_ref'))
        with self.host_db._lock:
            row = self.host_db._conn.execute('SELECT metadata FROM mimi_gateway_scopes WHERE scope_key=?',
                                            (_identity(list(key)),)).fetchone()
        if row is None:
            return None
        metadata = json.loads(row[0])
        session_key = binding.get('native_session_key', metadata['session_key'])
        if session_key != metadata['session_key'] or binding.get('native_profile_ref', metadata['runtime_profile']) != metadata['runtime_profile']:
            return None
        db = self.runner.session_store._db_for_key(session_key)
        if db is None:
            return None
        with db._lock:
            exists = db._conn.execute("SELECT 1 FROM sqlite_master WHERE name='async_delegations'").fetchone()
            if not exists:
                return None
            return db._conn.execute('SELECT state,result_json FROM async_delegations WHERE delegation_id=?',
                                    (delegation_id,)).fetchone()

    def resolve_native(self, binding):
        resolved, reason = self._resolve(binding)
        if reason:
            raise ValueError(reason)
        turn, parent, cfg, capacity, _, context, _env_meta = resolved
        ref = binding.get('ui26_turn_ref')
        recovery = binding.get('recovery_context')
        refs = binding.get('context_refs', [])
        child_context = context.copy()
        child_context.run(_TURN.set, None)  # native children are not the C0 ingress owner
        return dict(parent_agent=parent, goal=binding['goal'],
                    context=json.dumps({'context_refs': refs, 'recovery_context': recovery}, ensure_ascii=False),
                    credentials_cfg=cfg, max_async_children=capacity,
                    session_key=turn.session_key, origin_ui_session_id=turn.session_id,
                    origin_session_id=turn.session_id, scope_context=child_context,
                    ui26_turn_ref=ref, ui26_runner=self.runner)


class GatewayService:
    def __init__(self, runtime, policy, loop, *, accepting=True):
        self.runtime, self.policy, self.loop = runtime, policy, loop
        self.accepting = accepting
        self.closed = False

    async def command(self, method, args, turn, agent):
        if method not in METHODS or not isinstance(args, dict) or set(args) != set(METHODS[method]):
            return rejected(args if isinstance(args, dict) else {}, 'INVALID_ARGUMENTS')
        if self.closed or (not self.accepting and method in ('submit_plan', 'resume_task')):
            return rejected(args, 'CAPABILITY_UNAVAILABLE:intake_disabled')
        # The trusted host resolves scope/authorization from the actual native turn, not tool JSON.
        try:
            ctx = await asyncio.to_thread(self.policy.authorize_context, turn, agent)
        except Exception:
            return rejected(args, 'WAIT_CAPABILITY:current_authority')
        if not isinstance(ctx, dict) or not all(ctx.get(k) for k in ('principal_ref', 'scope_ref', 'origin_event_id')):
            return rejected(args, 'SCOPE_MISMATCH')
        ctx = {k: ctx[k] for k in ('principal_ref', 'scope_ref', 'origin_event_id', 'ui26_turn_ref') if k in ctx}
        ctx['writer_epoch'] = self.runtime.writer_epoch
        return getattr(self.runtime, method)(ctx, **args)

    async def close(self):
        self.accepting = False
        await self.runtime.close()  # preserves native workers, effects and host-owned connection
        self.closed = True


def capabilities(runner):
    service = getattr(runner, '_mimi_orchestration', None)
    return {'enabled': service is not None and not service.closed,
            'accepting': bool(service and service.accepting and not service.closed),
            'waiting_reason': getattr(runner, '_mimi_orchestration_reason', None),
            'provider_verified': False, 'live_gateway_verified': False}


async def start_gateway(runner):
    """Host startup hook; policy is installed by the authorized embedding host."""
    previous = getattr(runner, '_mimi_orchestration', None)
    if previous is not None and not previous.closed:
        return capabilities(runner)
    # Use the same profile-local configuration source as the native gateway.
    from hermes_cli.config import load_config_readonly
    config = load_config_readonly().get('mimi_orchestration', {})
    if config.get('enabled') is not True:
        runner._mimi_orchestration_reason = 'DISABLED'
        return capabilities(runner)
    from .store import Store
    from .runtime import Runtime
    from .native_executor import NativeExecutor
    from .native_bridge import HermesNativeBridge
    host_db = getattr(runner._session_db, '_db', runner._session_db)
    if host_db is None or getattr(host_db, '_conn', None) is None:
        runner._mimi_orchestration_reason = 'CAPABILITY_UNAVAILABLE:host_database'
        return capabilities(runner)
    policy = previous.policy if previous is not None else HostPolicy(runner, config, host_db)
    runner._mimi_orchestration_policy = policy
    loop = asyncio.get_running_loop()
    store = Store(host_db._conn, lock=host_db._lock)
    epoch = store.acquire_writer(policy.writer_owner)
    bridge = getattr(runner, '_mimi_native_bridge', None)
    if bridge is None:
        bridge = HermesNativeBridge(loop, policy.resolve_native, receipt_reader=policy.read_native_receipt)
        runner._mimi_native_bridge = bridge
    runtime = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding,
                      verifiers=getattr(policy, 'verifiers', None), notify=getattr(policy, 'notify', None),
                      quiet_hours=config.get('quiet_hours'),
                      recovery_cooldown=config.get('recovery_cooldown', 0.5),
                      max_zero_progress_retries=config.get('max_zero_progress_retries', 3))
    adapter = NativeExecutor(host_db._conn, bridge, runtime.record_native_event, lock=host_db._lock)
    from .input_adapter import InputAdapter
    input_bridge = bridge.input_bridge
    if input_bridge is None:
        input_bridge = InputAdapter(loop, runtime, adapter.event, adapter.read_events)
    else:
        # Live native children retain this object across writer takeover.
        input_bridge.runtime = runtime
        input_bridge.emit_event = adapter.event
        input_bridge.read_events = adapter.read_events
    adapter.input_adapter = input_bridge
    bridge.input_bridge = input_bridge
    from .execution_port import WorkdirLeaseRegistry
    from .executor_router import ExecutorRouter
    from .oar_adapter import OarExecutorAdapter
    from .process_bridge import ProcessBridge
    catalog = getattr(runner, '_mimi_execution_catalog', None)
    workdir_leases = getattr(runner, '_mimi_workdir_leases', None)
    if workdir_leases is None:
        workdir_leases = WorkdirLeaseRegistry()
        runner._mimi_workdir_leases = workdir_leases
    mcp_bridge = getattr(runner, '_mimi_plugin_chat_tool_bridge', None)
    process_bridge = getattr(runner, '_mimi_process_bridge', None)
    process_adapter = None
    if process_bridge is not None or (catalog is not None and catalog.processes):
        if process_bridge is None:
            process_bridge = ProcessBridge(
                loop, catalog.processes, policy.authorize_external,
                workdir_leases=workdir_leases, mcp_bridge=mcp_bridge,
            )
            runner._mimi_process_bridge = process_bridge
        else:
            # Keep live handles across writer takeover; never silently rebind argv.
            process_bridge.authorize = policy.authorize_external
            process_bridge.workdir_leases = workdir_leases
            process_bridge.mcp_bridge = mcp_bridge
        process_adapter = NativeExecutor(host_db._conn, process_bridge, runtime.record_native_event,
                                         input_adapter=process_bridge, lock=host_db._lock)
    oar_profiles = getattr(catalog, 'oar', None) if catalog is not None else None
    oar_adapter = getattr(runner, '_mimi_oar_adapter', None)
    if oar_adapter is not None or oar_profiles:
        if oar_adapter is None:
            oar_adapter = OarExecutorAdapter(
                connection=host_db._conn,
                store=store,
                lock=host_db._lock,
                profiles=oar_profiles,
                authorize=policy.authorize_oar,
                record_native_event=runtime.record_native_event,
                workdir_leases=workdir_leases,
                mcp_bridge=mcp_bridge,
            )
            runner._mimi_oar_adapter = oar_adapter
        else:
            # Retain live OAR session records and leases across same-host writer takeover.
            oar_adapter.connection = host_db._conn
            oar_adapter.store = store
            oar_adapter.lock = host_db._lock
            oar_adapter.authorize = policy.authorize_oar
            oar_adapter.record_native_event = runtime.record_native_event
            oar_adapter.workdir_leases = workdir_leases
            oar_adapter.mcp_bridge = mcp_bridge
    runner._mimi_inference_ports = catalog.inference_ports(policy.authorize_inference) if catalog else {}
    runtime.adapter = ExecutorRouter(store, adapter, process_adapter, oar_adapter)
    policy.runtime = runtime
    await policy.restore_accepted(store)
    await adapter.replay_events()
    await runtime.start()
    runner._mimi_orchestration = GatewayService(runtime, policy, loop, accepting=config.get('accepting', True) is True)
    runner._mimi_orchestration_reason = None
    return capabilities(runner)


async def stop_gateway(runner):
    service = getattr(runner, '_mimi_orchestration', None)
    if service is not None:
        await service.close()
