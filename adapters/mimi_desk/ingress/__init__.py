"""Host-only hook: replace model origin, sign school queries with existing API."""
import threading
import time

from adapters.mimi_desk.mcp_server import TOOL_NAMES, clean_arguments, school_arguments, validate_session

_events = {}
_lock = threading.Lock()


def binding():
    from agent.secret_scope import get_secret
    return {'owner': get_secret('ASSISTHUB_WECOM_OWNER_USERID'),
            'school_owner': get_secret('SCHOOL_OWNER_ID'), 'school_chat': get_secret('SCHOOL_CHAT_ID'),
            'school_key_file': get_secret('SCHOOL_TURN_KEY_FILE')}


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
    return validate_session(result)


def school_signer(config):
    from adapters.secretary_school.turn_auth import TurnSigner, load_key
    return TurnSigner(load_key(config['school_key_file']),
                      owner=config['school_owner'], chat=config['school_chat'])


def pre_gateway_dispatch(event=None, **kwargs):
    try:
        from gateway.session_identity import identity_of
        source = event.source
        identity = identity_of(source)
        config = binding()
        if (identity is None or identity.runtime_profile != 'default' or
                getattr(source.platform, 'value', None) != 'wecom' or source.chat_type != 'dm' or
                not config['owner'] or source.user_id != config['owner'] or
                not event.message_id or source.message_id != event.message_id or getattr(event, 'internal', False)):
            return None
        record = {'sender': source.user_id, 'chat': source.chat_id, 'event_id': event.message_id,
                  'profile': 'secretary-school', 'text': event.text or ''}
        # secretary-school is the existing signed broker event schema, not a
        # Hermes runtime-profile switch. Only learned-material queries are signed.
        key = (source.user_id, source.chat_id, event.message_id)
        with _lock:
            now = time.monotonic()
            for old, (expires, _) in list(_events.items()):
                if expires <= now:
                    del _events[old]
            if len(_events) >= 128 and key not in _events:
                return None
            old = _events.get(key)
            if old is not None and old[1] != record:
                return None
            _events[key] = (now + 300, record)
    except (AttributeError, KeyError, ValueError, ImportError):
        pass
    return None


def current_event(source):
    with _lock:
        expires, event = _events.get((source['user_id'], source['chat_id'], source['message_id']), (0, None))
        if expires <= time.monotonic() or event is None:
            raise ValueError('current_native_event_required')
        return dict(event)


def pre_tool_call(tool_name='', args=None, **kwargs):
    # Hermes converts '-' in server names to '_' in registered tool names.
    names = {name: name for name in TOOL_NAMES}
    names.update({'mcp__mimi_desk__' + name: name for name in TOOL_NAMES})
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
        if name == 'ask_school':
            if source['user_id'] != config['school_owner'] or source['chat_id'] != config['school_chat']:
                raise ValueError('existing_school_binding_required')
            query = school_arguments(clean)
            clean['_school_turn'] = school_signer(config).issue(current_event(source), 'query_learned_material', query)
        return {'action': 'modify', 'args': dict(clean, _desk_session=source)}
    except Exception:
        # A policy hook must return a block directive, not throw and risk host
        # hook error handling letting the call through.
        return {'action': 'block', 'message': '专员工具仅限已认证的私人秘秘私聊；当前来源或学习授权不可用。'}


def register(ctx):
    ctx.register_hook('pre_gateway_dispatch', pre_gateway_dispatch)
    ctx.register_hook('pre_tool_call', pre_tool_call)
