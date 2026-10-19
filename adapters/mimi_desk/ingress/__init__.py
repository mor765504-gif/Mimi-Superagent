"""Host-only hook: replace model origin and install the API trust bridge."""
import hashlib
import logging

from adapters.mimi_desk.mcp_server import TOOL_NAMES, clean_arguments, validate_session

logger = logging.getLogger(__name__)
_REASONS = frozenset(('actual_session_required', 'trusted_session_required',
                     'group_forbidden', 'owner_required', 'invalid_arguments'))


def binding():
    from agent.secret_scope import get_secret
    return {'owner': get_secret('ASSISTHUB_WECOM_OWNER_USERID')}


def session_identity():
    from gateway import session_context
    if not session_context.session_context_engaged():
        raise ValueError('actual_session_required')
    fields = {'chat_type': 'CHAT_TYPE', 'chat_id': 'CHAT_ID', 'session_id': 'ID',
              'user_id': 'USER_ID', 'message_id': 'MESSAGE_ID', 'profile': 'PROFILE', 'platform': 'PLATFORM'}
    result = {}
    for key, suffix in fields.items():
        value = session_context._VAR_MAP['HERMES_SESSION_' + suffix].get()
        if value is session_context._UNSET:
            raise ValueError('actual_session_required')
        result[key] = value
    if result['session_id'] == '':
        # _set_session_env binds KEY but leaves ID empty. Fresh agent init may
        # publish ID later; cached-agent turns need not. This is a namespaced
        # routing identifier, not a claim to a durable SessionDB id. Both inputs
        # come from this task's ContextVars; never consult env or message text.
        key = session_context._VAR_MAP['HERMES_SESSION_KEY'].get()
        if not isinstance(key, str) or not key:
            raise ValueError('actual_session_required')
        result['session_id'] = 'gateway-key:' + hashlib.sha256(key.encode()).hexdigest()
    return validate_session(result)


def pre_tool_call(tool_name='', args=None, **kwargs):
    # Hermes converts '-' in server names to '_' in registered tool names.
    names = {name: name for name in TOOL_NAMES}
    names.update({'mcp__mimi_desk__' + name: name for name in TOOL_NAMES})
    if tool_name in ('ask_school', 'mcp__mimi_desk__ask_school'):
        return {'action': 'block', 'message': '读博秘秘请使用独立企业微信机器人。'}
    name = names.get(tool_name)
    if name is None:
        return None
    try:
        source = validate_session(session_identity())
        config = binding()
        if not config['owner'] or source['user_id'] != config['owner']:
            raise ValueError('owner_required')
        if not isinstance(args, dict):
            raise ValueError('invalid_arguments')
        clean = {k: v for k, v in args.items() if k not in ('_desk_session', '_school_turn')}
        clean = clean_arguments(clean)
        return {'action': 'modify', 'args': dict(clean, _desk_session=source)}
    except Exception as exc:
        reason = exc.args[0] if exc.args and isinstance(exc.args[0], str) and exc.args[0] in _REASONS else 'ingress_failure'
        logger.warning('mimi_desk pre_tool_call rejected exception=%s reason=%s', type(exc).__name__, reason)
        # A policy hook must return a block directive, not throw and risk host
        # hook error handling letting the call through.
        return {'action': 'block', 'message': '专员工具仅限已认证的私人秘秘私聊；当前来源或学习授权不可用。'}


def register(ctx):
    from adapters.mimi_desk.api_ingress import install
    ctx.register_platform_handler('api_server', install)
    ctx.register_hook('pre_tool_call', pre_tool_call)
