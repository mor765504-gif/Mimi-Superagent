"""Native, session-frozen capability declaration. No turn keyword router."""
from collections.abc import Mapping
import sys

from .policy import (
    annotate_delegate_result,
    capability_statement,
    delegation_fallback_is_silent,
    project_plugin_bridge_summary,
)

_PLUGIN_BRIDGE_BINDING = None


def bind_plugin_bridge(bridge, identity=None):
    """Host-owned hook to bind a PluginChatToolBridge and identity provider for capability projection."""
    global _PLUGIN_BRIDGE_BINDING
    _PLUGIN_BRIDGE_BINDING = None if bridge is None else (bridge, identity)


def _resolve_plugin_bridge(session=None):
    bridge = None
    identity = None
    if isinstance(session, Mapping):
        bridge = session.get('plugin_chat_tool_bridge') or session.get('_mimi_plugin_chat_tool_bridge')
        identity = session.get('plugin_host_identity') or session.get('_mimi_plugin_host_identity')
        runner = session.get('runner')
        if bridge is None and runner is not None:
            bridge = getattr(runner, '_mimi_plugin_chat_tool_bridge', None)
        if identity is None and runner is not None:
            identity = getattr(runner, '_mimi_plugin_host_identity', None)
    if bridge is None and _PLUGIN_BRIDGE_BINDING is not None:
        bridge, bound_identity = _PLUGIN_BRIDGE_BINDING
        if identity is None:
            identity = bound_identity
    if bridge is None:
        gw_mod = sys.modules.get('mimi_orchestration.gateway')
        turn_var = getattr(gw_mod, '_TURN', None) if gw_mod is not None else None
        binding = turn_var.get() if turn_var is not None else None
        if binding is not None:
            service = binding[0]
            runner = getattr(getattr(service, 'policy', None), 'runner', None)
            if runner is not None:
                bridge = getattr(runner, '_mimi_plugin_chat_tool_bridge', None)
                if identity is None:
                    identity = getattr(runner, '_mimi_plugin_host_identity', None)
    if callable(identity):
        try:
            identity = identity()
        except Exception:
            identity = None
    return bridge, identity


def _delegation_config():
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly()
        delegation = config.get('delegation', {})
        return delegation if isinstance(delegation, Mapping) else {}
    except Exception:
        return {}


def _availability(session=None):
    availability = dict(delegate_task=False, delegate_model=None, delegate_fallback_silent=False,
                        research_export=False, web_search=False, scholar_raw=False)
    delegation = _delegation_config()
    model = delegation.get('model')
    availability['delegate_model'] = model if isinstance(model, str) and model.strip() else None
    availability['delegate_fallback_silent'] = delegation_fallback_is_silent(delegation)
    bridge, identity = _resolve_plugin_bridge(session)
    if bridge is not None:
        session_id = session.get('session_id') if isinstance(session, Mapping) else None
        run_id = session.get('run_id') if isinstance(session, Mapping) else None
        availability['plugins_summary'] = project_plugin_bridge_summary(
            bridge,
            identity,
            session_id=session_id if isinstance(session_id, str) else None,
            run_id=run_id if isinstance(run_id, str) else None,
        )
    try:
        from tools.registry import registry
    except Exception:
        return availability

    def available(name):
        try:
            entry = registry.get_entry(name)
            return entry is not None and (entry.check_fn is None or bool(entry.check_fn()))
        except Exception:
            return False

    availability['delegate_task'] = available('delegate_task')
    availability['web_search'] = available('web_search')
    availability['research_export'] = available('mcp__research_export__research_export')
    try:
        names = registry.get_all_tool_names()
        availability['scholar_raw'] = any(available(name) for name in names
                                          if name.startswith('mcp__scholar_raw__'))
    except Exception:
        pass
    return availability


def _system_section(session: Mapping) -> str:
    return capability_statement(_availability(session), session)


def transform_tool_result(tool_name='', args=None, result=None, **kwargs):
    if tool_name != 'delegate_task':
        return None
    return annotate_delegate_result(result, _delegation_config().get('model'))


def register(ctx):
    ctx.register_system_prompt_section('mimi.capabilities', _system_section)
    ctx.register_hook('transform_tool_result', transform_tool_result)
