"""Tool veto for WeCom groups in both the office and private profiles.

The trusted task-local gateway context is authoritative; model-supplied tool
arguments and hook kwargs cannot select a platform, profile or chat type.
"""
from functools import partial

DEFAULT_PUBLIC_TOOLS = frozenset({"web_search", "web_extract"})
PRIVATE_CHAT_MESSAGE = "这个去私聊问我吧；群里只处理公开资料。"


def session_value(name):
    from gateway.session_context import get_session_env
    return get_session_env(name)


def _public_tools(value):
    # Invalid host configuration denies all group tools, rather than treating a
    # string as an iterable or making '*' a blanket grant.
    if not isinstance(value, (list, tuple, set, frozenset)):
        return frozenset()
    if any(not isinstance(name, str) or not name.strip() or "*" in name for name in value):
        return frozenset()
    return frozenset(name.strip() for name in value)


def pre_tool_call(tool_name="", args=None, *, public_tools=DEFAULT_PUBLIC_TOOLS,
                  require_wecom_context=False, **kwargs):
    try:
        platform = session_value("HERMES_SESSION_PLATFORM")
        if not platform:
            if require_wecom_context:
                raise ValueError("WeCom profile has no session platform context")
            return None
        if platform != "wecom":
            return None
        chat_type = session_value("HERMES_SESSION_CHAT_TYPE")
        if chat_type == "dm":
            return None  # Gateway owner admission and Core's DM gate still apply.
        if chat_type == "group" and tool_name in public_tools:
            return None
    except Exception:
        # Hermes ignores callback exceptions. Return a real veto on context
        # failure so unavailable identity cannot silently disable this guard.
        pass
    return {"action": "block", "message": PRIVATE_CHAT_MESSAGE}


def register(ctx):
    public_tools = _public_tools(ctx.get_config("public_tools", list(DEFAULT_PUBLIC_TOOLS)))
    require_wecom_context = ctx.get_config("require_wecom_context", False) is True
    ctx.register_hook("pre_tool_call", partial(
        pre_tool_call, public_tools=public_tools,
        require_wecom_context=require_wecom_context))
