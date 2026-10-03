"""Narrow host-only ingress port, NOT an installed Hermes hook/plugin yet.

The integration host constructs GatewayEvent from verified gateway metadata and
the current upload registry, then wraps THIS request's tool execution in turn().
Neither this module nor its trusted methods are MCP tools. A cross-process host
must implement authenticated event propagation; do not serialize this context
into model arguments or fall back to a previous event on missing metadata.
"""
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class GatewayEvent:
    sender: str
    chat: str
    profile: str
    event_id: str
    text: str
    artifact_ref: str
    selection: object = None


class TrustedSchoolIngress:
    def __init__(self, core_host, *, owner, chat):
        if not owner or not chat: raise ValueError('school_identity_unconfigured')
        self.core_host,self.owner,self.chat=core_host,owner,chat
        self._turn=ContextVar('school_trusted_turn',default=None)

    @contextmanager
    def turn(self,event):
        if (not isinstance(event,GatewayEvent) or event.sender!=self.owner or event.chat!=self.chat
                or event.profile!='secretary-school' or not event.event_id):
            raise ValueError('untrusted_school_event')
        # A turn owns its capability; a child async task cannot keep using a copied
        # context after the enclosing turn closes because the cell is invalidated.
        cell={'active':True,'key':None}
        token=self._turn.set(cell)
        try:
            cell['key']=self.core_host.trusted_enrollment(sender=event.sender,profile=event.profile,
                event_id=event.event_id,text=event.text,artifact_ref=event.artifact_ref,selection=event.selection)
            yield
        finally:
            cell['active']=False
            self._turn.reset(token)

    def enrollment_key(self):
        cell=self._turn.get()
        return cell['key'] if cell and cell['active'] else None


class PrivilegedSchoolCore:
    """Construct only inside the authenticated, Core-user gateway host.

    Explicit host path only: no environment discovery and no worker fallback.
    Never pass this object or socket access to the MCP process.
    """
    def __init__(self, host_socket_path=None):
        from assisthub_core.core_protocol import CoreClient, CoreError
        if not host_socket_path:
            raise CoreError('SERVICE_UNAVAILABLE', 'school_host_socket_unconfigured')
        self._client = CoreClient(host_socket_path)

    def register_artifact(self, **args):
        return self._client.learning_host('register_artifact', args)

    def trusted_enrollment(self, **args):
        return self._client.learning_host('trusted_enrollment', args)

    def skills_release(self, operation, args):
        # Confirmation and release dependencies belong to this privileged host.
        # This method is deliberately absent from the public MCP dispatch table.
        return self._client.skills_release(operation, args)

# Native hooks consume ingress identity; authorization still runs in Hermes.
import base64
import json
import os
from pathlib import Path
import threading
import time

_events={}
_results={}
_events_lock=threading.Lock()


def binding():
    from agent.secret_scope import get_secret, is_multiplex_active
    if is_multiplex_active() or os.environ.get('HERMES_GATEWAY_PROFILES') or os.environ.get('HERMES_PROFILES'):
        raise ValueError('multiplex_school_forbidden')
    return {key:get_secret(key) for key in ('SCHOOL_OWNER_ID','SCHOOL_CHAT_ID','SCHOOL_TURN_KEY_FILE','SCHOOL_BROKER_SOCKET')}


def session_identity():
    # get_session_env has ambient fallback: require an engaged session first.
    from gateway import session_context
    if not session_context.session_context_engaged():
        raise ValueError('actual_session_required')
    # Read only ContextVars: get_session_env itself falls back to os.environ.
    def get(name):
        value=session_context._VAR_MAP[name].get()
        if value is session_context._UNSET: raise ValueError('task_session_required')
        return value
    if get('HERMES_SESSION_PLATFORM') not in ('feishu','lark') or get('HERMES_SESSION_PROFILE')!='school':
        raise ValueError('school_gateway_required')
    return dict(sender=get('HERMES_SESSION_USER_ID'),chat=get('HERMES_SESSION_CHAT_ID'),
                profile='secretary-school',event_id=get('HERMES_SESSION_MESSAGE_ID'))


def signer():
    from adapters.secretary_school.turn_auth import TurnSigner, load_key
    config=binding()
    return TurnSigner(load_key(config['SCHOOL_TURN_KEY_FILE']), owner=config['SCHOOL_OWNER_ID'],chat=config['SCHOOL_CHAT_ID'])


def _event_key(identity):
    return tuple(identity[k] for k in ('sender','chat','profile','event_id'))


def _native_profile(source):
    from gateway.session_identity import identity_of
    native=identity_of(source)
    if native is None:raise ValueError('canonical_identity_required')
    return native.runtime_profile


def pre_gateway_dispatch(event=None, **kwargs):
    source=getattr(event,'source',None)
    # Dedicated gateway, not a multiplexed window: reject everything else.
    try:
        config=binding()
        if _native_profile(source)!='school': raise ValueError('dedicated_school_profile_required')
        who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',event_id=event.message_id)
        if (getattr(source.platform,'value',None) not in ('feishu','lark') or
                who['sender']!=config['SCHOOL_OWNER_ID'] or who['chat']!=config['SCHOOL_CHAT_ID'] or
                who['profile']!='secretary-school' or not who['event_id'] or getattr(event,'internal',False)):
            raise ValueError('untrusted_gateway')
        record=dict(who,text=event.text or '')
        paths=getattr(event,'media_urls',[]) or []
        if len(paths)==1:
            # Only this native event's downloaded file, never a model-chosen path.
            from adapters.secretary_school.turn_auth import MAX_UPLOAD
            path=Path(paths[0])
            if path.suffix.lower() in ('.pdf','.epub') and path.is_file() and not path.is_symlink():
                if path.stat().st_size>MAX_UPLOAD: raise ValueError('upload_too_large')
                raw=path.read_bytes()
                if len(raw)>MAX_UPLOAD: raise ValueError('upload_too_large')
                record['upload']={'suffix':path.suffix.lower(),'content_b64':base64.b64encode(raw).decode()}
        with _events_lock:
            now=time.time()
            for key, (expiry, _) in list(_events.items()):
                if expiry<=now:
                    _events.pop(key,None);_results.pop(key,None)
            if len(_events)>=128: raise ValueError('turn_registry_full')
            key=_event_key(who)
            old=_events.get(key)
            if old is not None and old[1]!=record:
                raise ValueError('native_event_conflict')
            _events[key]=(now+300,record)
        # Identity is bound; authorization has not run. Defer broker commands.
        return None
    except Exception:
        return {'action':'skip','reason':'school_binding_or_upload_invalid'}


def _current_event():
    who=session_identity(); config=binding()
    if who['sender']!=config['SCHOOL_OWNER_ID'] or who['chat']!=config['SCHOOL_CHAT_ID']:
        raise ValueError('school_session_binding_mismatch')
    with _events_lock:
        expiry,event=_events.get(_event_key(who),(0,None))
        if expiry<=time.time() or event is None: raise ValueError('current_native_event_required')
        return dict(event)


def _learning_context(**kwargs):
    try:
        event=_current_event()
        from adapters.secretary_school.school_commands import parse_command
        command=parse_command(event['text'])
        key=_event_key(event)
        with _events_lock:
            result=_results.get(key)
            claimed=command is not None and key not in _results
            if claimed:
                # Claim before releasing the lock: duplicate hooks cannot send.
                result={'status':'unknown','data':None,'error':'school_command_outcome_unconfirmed'}
                _results[key]=result
        if claimed:
            try:
                from adapters.secretary_school.broker import BrokerClient
                name,args=command
                credential=signer().issue(event,name,args)
                result=BrokerClient(binding()['SCHOOL_BROKER_SOCKET']).call_sync(name,args,credential)
            except Exception:
                # A lost response may follow a successful write. Preserve unknown,
                # never retry automatically or expose the transport diagnostic.
                pass
            with _events_lock:_results[key]=result
        if result is not None:return {'context':'学习窗口可信宿主结果：'+json.dumps(result,ensure_ascii=False)}
        return None
    except Exception:
        return {'context':'学习窗口入口未绑定当前认证消息；不得执行学习工具。'}


# Cost routing: the window model is cheap DeepSeek (high prompt-cache hit) for chat,
# book study and quick lookups; only deep research turns are handed to the Opus
# delegate configured under ``delegation``. Matching is deliberate and keyword based.
_RESEARCH_INTENT=re.compile(
    r'深度研究|文献综述|综述|研究设计|研究问题|研究方案|研究计划|研究空白|理论框架|方法论|选题|开题|'
    r'读博|博士|套磁|导师|论证|学术写作|opus|claude|'
    r'literature review|research (design|question|proposal|gap)|methodolog|phd|theoretical framework',
    re.I)
_RESEARCH_ROUTE=('本轮路由：深度研究。先调用一次 delegate_task，把用户的完整问题作为 goal、已知背景作为 context 交给研究助手'
                 '（Opus，可用 web_search 与 scholar-raw 学术库）；拿到结果后用你自己的口吻转述，保留来源链接与 DOI，'
                 '不要自己先写长篇答案。若用户只是在上传书、学习、问进度，忽略本条。')


# Every turn: the window model must know the Opus delegate exists, or it denies having it.
_CAPABILITY=('能力说明：你有一个研究助手（Claude Opus 5.5），通过 delegate_task 调用，它能用 web_search 和 scholar-raw 学术库。'
             '深度研究、或用户点名要用 Opus 时调用它；日常聊天和读书学习不要调用。'
             '要导出或发送已有的研究结果（委派结果、竞品图谱等）时，调用 research_export 打包成 zip 发给用户，'
             '不要为了导出重新派研究。')


def _research_route(user_message):
    text=user_message if isinstance(user_message,str) else ''
    if not text or text.lstrip().startswith('/'):
        return None
    return _RESEARCH_ROUTE if _RESEARCH_INTENT.search(text) else None


def pre_llm_call(user_message=None, **kwargs):
    learning=_learning_context(user_message=user_message, **kwargs)
    route=_research_route(user_message)
    parts=[c for c in ((learning or {}).get('context'), _CAPABILITY, route) if c]
    return {'context':'\n'.join(parts)} if parts else None


async def pre_command(surface='', command='', native_stop_event=None, native_stop_admitted=False, **kwargs):
    # Only the narrow post-admission native patch supplies this event. The normal
    # idle observer supplies no event and must not cancel again or use ambient identity.
    if surface!='gateway' or command!='stop' or native_stop_admitted is not True:
        return None
    try:
        school_event=native_stop_event
        source=school_event.source; config=binding()
        if (_native_profile(source)!='school' or getattr(source.platform,'value',None) not in ('feishu','lark') or
                source.user_id!=config['SCHOOL_OWNER_ID'] or source.chat_id!=config['SCHOOL_CHAT_ID'] or
                not school_event.message_id or getattr(school_event,'internal',False) or
                not school_event.allow_gateway_control or (school_event.text or '').strip()!='/stop'):
            raise ValueError('untrusted_school_stop')
        who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',event_id=school_event.message_id)
        key=_event_key(who)
        with _events_lock:
            expiry,event=_events.get(key,(0,None))
            if expiry<=time.time() or event is None or event['text']!=(school_event.text or ''):
                raise ValueError('current_native_stop_required')
            if key in _results:return None
            event=dict(event)
            result={'status':'unknown','data':None,'error':'school_command_outcome_unconfirmed'}
            _results[key]=result
        # Claim before awaiting; timeout/lost response never automatically retries.
        from adapters.secretary_school.broker import BrokerClient
        credential=signer().issue(event,'cancel_school_turn',{})
        client=BrokerClient(config['SCHOOL_BROKER_SOCKET'],timeout=2)
        result=await client.call('cancel_school_turn',{},credential)
        with _events_lock:_results[key]=result
    except Exception:
        pass  # Native /stop must still run; no private diagnostics enter its reply.
    return None


# Research tools need no learning-turn credential: they read public sources and write nothing.
_RESEARCH_EXACT={'web_search','web_extract','tool_describe','tool_search','delegate_task'}
_RESEARCH_PREFIX=('mcp__scholar_raw__','mcp__research_export__')


def _research_tool(tool_name):
    return tool_name in _RESEARCH_EXACT or tool_name.startswith(_RESEARCH_PREFIX)


def pre_tool_call(tool_name='', args=None, **kwargs):
    from adapters.secretary_school.mcp_server import TOOLS
    name=tool_name if tool_name in TOOLS else None
    if name is None:
        try:
            from tools.mcp_tool_schema import mcp_prefixed_tool_name
            name=next((n for n in TOOLS if tool_name==mcp_prefixed_tool_name('secretary-school',n)),None)
        except ImportError:
            name=None
    if name is None:
        if _research_tool(tool_name):
            return None
        return {'action':'block','message':'学习窗口仅允许学习与研究工具。'}
    try:
        from adapters.secretary_school.mcp_server import _validate
        clean=dict(args or {}); clean.pop('_school_turn',None)
        _validate(TOOLS[name],clean)
        credential=signer().issue(_current_event(),name,clean)
        return {'action':'modify','args':dict(clean,_school_turn=credential)}
    except Exception:
        return {'action':'block','message':'当前学习消息认证失败；未执行。'}


def register(ctx):
    ctx.register_hook('pre_gateway_dispatch',pre_gateway_dispatch)
    ctx.register_hook('pre_command',pre_command)
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
