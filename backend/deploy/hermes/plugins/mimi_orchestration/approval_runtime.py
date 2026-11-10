"""Shared managed-child approval state, shipped with the orchestration plugin.

Import this module by its canonical ``mimi_orchestration.approval_runtime`` name.
Hermes approval hooks and child scopes must operate on these same ContextVars.
Native Hermes ports are imported only when an interactive scope is entered.
"""
import contextlib
from contextvars import ContextVar

_native_call = ContextVar('ui26_native_approval_call', default=None)
_effect_active = ContextVar('ui26_native_effect_active', default=None)


@contextlib.contextmanager
def managed_child_approval_scope():
    """A delegated child never inherits the parent's claimed effect closure."""
    token = _native_call.set(None)
    effect_token = _effect_active.set(None)
    try:
        yield
    finally:
        _effect_active.reset(effect_token)
        _native_call.reset(token)


@contextlib.contextmanager
def managed_child_interactive_scope(bridge, agent, *, attempt_id, session_id, binding, stop, stopped):
    """Bind a live managed attempt to its parent session's existing Core authority."""
    from types import SimpleNamespace
    from tools.approval import register_gateway_notify, unregister_gateway_notify
    from tools.approval_context import set_current_session_key, reset_current_session_key
    from gateway.platforms.api_server import _approval_event_choices
    from gateway.run import _redact_approval_command
    run_id = 'managed_' + attempt_id
    run = SimpleNamespace(run_id=run_id, approval_session_key=run_id,
                          session_id=session_id, agent_kwargs={'room_dispatch':None})
    proof = binding.validate()
    facts = bridge.identity_for_run(run)
    owner = bridge.authority._identity(facts, session_id)
    if (not isinstance(proof, dict) or (proof.get('principal'), proof.get('core_profile')) != owner or
            session_id not in (proof.get('native_sid'), proof.get('effective_native_sid'))):
        raise PermissionError('managed_approval_lineage_mismatch')
    row = dict(run=run, binding=binding, owner=owner, stop=stop, stopped=stopped)
    with bridge.managed_lock:
        if run_id in bridge.managed_runs: raise ValueError('managed_approval_run_already_bound')
        bridge.managed_runs[run_id] = row
    old = restore = token = None
    def notify(data):
        binding.validate()
        event = dict(data)
        if 'command' in event: event['command'] = _redact_approval_command(event['command'])
        event['choices'] = _approval_event_choices(smart_denied=bool(event.get('smart_denied')),
            allow_session=event.get('allow_session') is not False,
            allow_permanent=event.get('allow_permanent') is not False)
        bridge.pending(run, event)
    try:
        old, restore = bridge.bind_agent(agent, run)
        token = set_current_session_key(run_id)
        register_gateway_notify(run_id, notify)
        yield
    finally:
        unregister_gateway_notify(run_id)
        if token is not None: reset_current_session_key(token)
        if restore is not None: restore(old)
        with bridge.managed_lock: bridge.managed_runs.pop(run_id, None)


