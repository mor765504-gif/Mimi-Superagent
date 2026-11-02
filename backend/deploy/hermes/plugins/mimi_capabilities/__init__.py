"""Native, session-frozen capability declaration. No turn keyword router."""
from collections.abc import Mapping

from .policy import capability_statement, delegation_fallback_is_silent, annotate_delegate_result


def _delegation_config():
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly()
        delegation = config.get('delegation', {})
        return delegation if isinstance(delegation, Mapping) else {}
    except Exception:
        return {}


def _availability():
    availability = dict(delegate_task=False, delegate_model=None, delegate_fallback_silent=False,
                        research_export=False, web_search=False, scholar_raw=False)
    delegation = _delegation_config()
    model = delegation.get('model')
    availability['delegate_model'] = model if isinstance(model, str) and model.strip() else None
    availability['delegate_fallback_silent'] = delegation_fallback_is_silent(delegation)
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
    return capability_statement(_availability(), session)


def transform_tool_result(tool_name='', args=None, result=None, **kwargs):
    if tool_name != 'delegate_task':
        return None
    return annotate_delegate_result(result, _delegation_config().get('model'))


def register(ctx):
    ctx.register_system_prompt_section('mimi.capabilities', _system_section)
    ctx.register_hook('transform_tool_result', transform_tool_result)
