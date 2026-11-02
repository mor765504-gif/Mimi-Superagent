"""Default-profile authenticated per-call P34 bridge. No last/current cache."""
import asyncio
import logging
import threading
import time

logger=logging.getLogger(__name__)
_REASONS=frozenset(('actual_session_required','task_session_required','trusted_gateway_context_missing',
    'wecom_owner_dm_required','wecom_chat_id_required','wecom_owner_binding_required',
    'trusted_gateway_identity_required','current_turn_unregistered','core_scope_mapping_mismatch',
    'core_scope_mapping_unverifiable','core_turn_registration_rejected','core_operation_registration_rejected',
    'unsafe_host_path','unsafe_host_file','private_state_required','unsafe_state_path','host_file_limit',
    'host_bindings_required','host_binding_required','host_identity_required','host_key_or_ttl_invalid',
    'unknown_host_config','absolute_host_path_required','default_mapping_required','host_platform_required',
    'ingress_capacity','invalid_host_operation','message_operation_payload_conflict','turn_cancelled',
    'turn_payload_conflict','invalid_arguments'))


def _warn(hook,exc):
    # Exception messages/tracebacks may contain secrets, paths or input. Log only
    # known protocol reason codes; arbitrary third-party errors get a fixed code.
    reason=exc.args[0] if exc.args and isinstance(exc.args[0],str) and exc.args[0] in _REASONS else 'ingress_failure'
    logger.warning('default_ingress %s rejected exception=%s reason=%s',hook,type(exc).__name__,reason)

_stops={}
_stops_lock=threading.Lock()
# Exact names follow Hermes mcp_prefixed_tool_name. Config may change these two
# server names only with a corresponding reviewed plugin change.
RESEARCH=('research_public','inspect_github','get_research_result')
EBOOKS=('find_ebooks','get_ebook_request','acquire_ebook','deliver_ebook')
def tool_names():
    from tools.mcp_tool_schema import mcp_prefixed_tool_name
    return {**{mcp_prefixed_tool_name('public-research',n):n for n in RESEARCH},
            **{mcp_prefixed_tool_name('ebook-acquire',n):n for n in EBOOKS}}


def session_value(name):
    from gateway import session_context
    if not session_context.session_context_engaged():raise ValueError('actual_session_required')
    value=session_context._VAR_MAP[name].get()
    if value is session_context._UNSET:raise ValueError('task_session_required')
    return value


def identity():
    # Deliberately no os.environ fallback; MCP children cannot use this API.
    who={'profile':session_value('HERMES_SESSION_PROFILE'),'platform':session_value('HERMES_SESSION_PLATFORM'),
            'sender_id':session_value('HERMES_SESSION_USER_ID'),'chat_id':session_value('HERMES_SESSION_CHAT_ID'),
            'message_id':session_value('HERMES_SESSION_MESSAGE_ID'),'chat_type':session_value('HERMES_SESSION_CHAT_TYPE')}
    if who['platform']=='wecom':
        _wecom_owner_dm(who['sender_id'],session_value('HERMES_SESSION_CHAT_TYPE'))
        if not who['chat_id'] or not who['message_id']:raise ValueError('trusted_gateway_context_missing')
    return who


def _wecom_owner_dm(sender,chat_type):
    from agent.secret_scope import get_secret
    owner=get_secret('ASSISTHUB_WECOM_OWNER_USERID')
    if not owner or sender!=owner or chat_type!='dm':raise ValueError('wecom_owner_dm_required')


def bridge(*,timeout=10.0):
    from adapters.p34_host.assisthub_p34_host import configured_bridge
    return configured_bridge(timeout=timeout)


# mts-1-default-terminal-context

def _terminal_sandbox_context():
    try:
        from hermes_cli.config import load_config_readonly
        from hermes_constants import get_hermes_home
        home = get_hermes_home()
        if str(home) != '/home/hermes/.hermes': return ''
        if load_config_readonly().get('terminal', {}).get('backend') != 'mimi_sandbox': return ''
        return (home / 'terminal-sandbox-capability.md').read_text(encoding='utf-8')
    except Exception: return ''


def pre_llm_call(user_message=None,**kwargs):
    sandbox_context = ''
    try:
        if session_value('HERMES_SESSION_PROFILE')!='default':return None
        sandbox_context = _terminal_sandbox_context()
        who=identity()
        bridge().register_turn(who,user_message if isinstance(user_message,str) else '')
    except Exception as exc:
        _warn('pre_llm_call',exc)
        return {'context':'P3/P4可信入口不可用，不能开始调查、下载或文件发送。' + sandbox_context}
    return {'context': sandbox_context} if sandbox_context else None


def pre_tool_call(tool_name='',args=None,**kwargs):
    try:
        if session_value('HERMES_SESSION_PROFILE')!='default':return None
        names=tool_names()
        if tool_name not in names:return None
        if not isinstance(args,dict):raise ValueError('invalid_arguments')
        arguments=dict(args); arguments.pop('_host_ingress',None); arguments.pop('request_key',None)
        who=identity()
        capsule=bridge().issue(who,names[tool_name],arguments)
        return {'action':'modify','args':dict(arguments,_host_ingress=capsule)}
    except Exception as exc:
        _warn('pre_tool_call',exc)
        return {'action':'block','message':'可信default入口验证失败，P3/P4操作未执行。'}


def _native_identity(event):
    from gateway.session_identity import identity_of
    source=event.source
    if getattr(event,'internal',False):raise ValueError('internal_stop_forbidden')
    native=identity_of(source)
    if native is None:raise ValueError('canonical_identity_required')
    if source.platform.value=='wecom':
        _wecom_owner_dm(source.user_id,getattr(source,'chat_type',None))
    return dict(profile=native.runtime_profile,platform=source.platform.value,sender_id=source.user_id,
                chat_id=source.chat_id,message_id=event.message_id,chat_type=getattr(source,'chat_type',None))


async def pre_command(surface='',command='',native_stop_event=None,native_stop_admitted=False,
                      native_stop_active_event=None,**kwargs):
    # No ContextVars/ambient/last-message fallback: native admission supplied this
    # stop and a snapshot of this session's running turn before consuming /stop.
    if surface!='gateway' or command!='stop' or native_stop_admitted is not True:return None
    try:
        who=_native_identity(native_stop_event)
        if (who['profile']!='default' or who['platform'] not in ('feishu','lark','wecom') or
                not isinstance(who['message_id'],str) or not who['message_id'] or
                not native_stop_event.allow_gateway_control or (native_stop_event.text or '').strip()!='/stop'):
            raise ValueError('untrusted_default_stop')
        key=tuple(who[k] for k in ('platform','profile','sender_id','chat_id','message_id'))
        with _stops_lock:
            now=time.monotonic()
            for old,expires in list(_stops.items()):
                if expires<=now:_stops.pop(old,None)
            if key in _stops:return None
            if len(_stops)>=128:raise ValueError('stop_registry_full')
            # Claim even an idle stop: replay cannot select a subsequently started turn.
            _stops[key]=now+300
        if native_stop_active_event is None:return None
        active=_native_identity(native_stop_active_event)
        if (any(active[k]!=who[k] for k in ('platform','profile','sender_id','chat_id')) or
                not isinstance(active['message_id'],str) or not active['message_id'] or
                active['message_id']==who['message_id']):
            raise ValueError('stop_session_target_mismatch')
        # Capture identity before the first await. This callable cancels exactly
        # that registered event, even if native turn state changes during IPC.
        def cancel():
            port=bridge(timeout=2)
            port.event(who)  # validates the admitted stop against fixed Core/host binding
            port.cancel(active)  # verifies live mapping + already-registered target
        await asyncio.to_thread(cancel)
    except Exception:
        pass  # Never block native stop or infer success from an unknown IPC outcome.
    return None


def register(ctx):
    # Native readers only: approved school publications are consumed by default.
    # Do not enable the skills bundle, which also grants skill_manage mutations.
    from toolsets import create_custom_toolset
    create_custom_toolset('assisthub-skills-read', 'Read published skill documents',
                          tools=['skills_list', 'skill_view'])
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
    ctx.register_hook('pre_command',pre_command)
