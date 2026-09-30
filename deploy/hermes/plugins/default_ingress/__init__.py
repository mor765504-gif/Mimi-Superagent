"""Default-profile authenticated per-call P34 bridge. No last/current cache."""
# Exact names follow Hermes mcp_prefixed_tool_name. Config may change these two
# server names only with a corresponding reviewed plugin change.
RESEARCH=('research_public','inspect_github','get_research_result')
EBOOKS=('find_ebooks','get_ebook_request','acquire_ebook','deliver_ebook')
def tool_names():
    from tools.mcp_tool_schema import mcp_prefixed_tool_name
    return {**{mcp_prefixed_tool_name('public-research',n):n for n in RESEARCH},
            **{mcp_prefixed_tool_name('ebook-acquire',n):n for n in EBOOKS}}


def session_value(name):
    from gateway.session_context import get_session_env
    return get_session_env(name)


def identity():
    # Deliberately no os.environ fallback; MCP children cannot use this API.
    return {'profile':session_value('HERMES_SESSION_PROFILE'),'platform':session_value('HERMES_SESSION_PLATFORM'),
            'sender_id':session_value('HERMES_SESSION_USER_ID'),'chat_id':session_value('HERMES_SESSION_CHAT_ID'),
            'message_id':session_value('HERMES_SESSION_MESSAGE_ID')}


def bridge():
    from adapters.p34_host.assisthub_p34_host import configured_bridge
    return configured_bridge()


def pre_llm_call(user_message=None,**kwargs):
    if session_value('HERMES_SESSION_PROFILE')!='default':return None
    try:bridge().register_turn(identity(),user_message if isinstance(user_message,str) else '')
    except Exception:return {'context':'P3/P4可信入口不可用，不能开始调查、下载或文件发送。'}
    return None


def pre_tool_call(tool_name='',args=None,**kwargs):
    if session_value('HERMES_SESSION_PROFILE')!='default':return None
    try:
        names=tool_names()
        if tool_name not in names:return None
        if not isinstance(args,dict):raise ValueError()
        arguments=dict(args); arguments.pop('_host_ingress',None); arguments.pop('request_key',None)
        capsule=bridge().issue(identity(),names[tool_name],arguments)
        return {'action':'modify','args':dict(arguments,_host_ingress=capsule)}
    except Exception:return {'action':'block','message':'可信default入口验证失败，P3/P4操作未执行。'}


def register(ctx):
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
