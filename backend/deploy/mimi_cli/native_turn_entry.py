"""Normal Hermes API/Gateway turn adapters installed by private native startup.

No role/author/body/profile label can create a binding. Original decorated API
handlers and Gateway profile/ACL/approval/retry/agent implementation are called.
"""
import asyncio
import contextvars
from contextlib import contextmanager
from functools import wraps
from deploy.mimi_cli import native_mcp_authority as native

HEADER='X-AssistHub-Invocation'
AUDIENCE='X-AssistHub-Audience'
_api_turn=contextvars.ContextVar('bound_native_api_turn',default=None)
_api_worker=contextvars.ContextVar('bound_native_api_worker',default=False)

class AuthenticatedSources:
    """Host-owned ledger: register actual authenticated source objects after ACL.

    The platform's trusted source owner calls bind/unbind, never source JSON.
    Object identity prevents forged copies with identical user/platform fields.
    """
    def __init__(self):self.sources={}
    def bind(self,source,held_context):self.sources[id(source)]=(source,held_context)
    def unbind(self,source):self.sources.pop(id(source),None)
    def resolve(self,runner,source,session_id):
        row=self.sources.get(id(source))
        return row[1] if row is not None and row[0] is source else None

@contextmanager
def unbound():
    token=native._current.set(None)
    try:yield
    finally:native._current.reset(token)

class NormalTurns:
    def __init__(self,hosts,*,audience,profile,scope,gateway_resolver=None,profile_pairs=()):
        if not all(type(x) is str and x for x in (audience,profile,scope)):
            raise ValueError('explicit_native_audience_profile_scope_required')
        self.hosts,self.audience,self.profile,self.scope=hosts,audience,profile,scope
        self.profile_pairs=frozenset(tuple(pair) for pair in profile_pairs)
        if any(len(pair)!=2 or any(type(x) is not str or not x for x in pair) for pair in self.profile_pairs):raise ValueError("invalid_native_profile_pairs")
        self.gateway_resolver=gateway_resolver
        self.originals=[]
    async def api_context(self,request,adapter):
        reference=request.headers.get(HEADER)
        if reference is None:return None
        if request.headers.get(AUDIENCE)!=self.audience:
            raise PermissionError('native_invocation_denied')
        matching=[key for key,(_,ref) in self.hosts.bindings.items() if ref==reference]
        if len(matching)!=1:raise PermissionError('native_invocation_denied')
        key=matching[0]
        from gateway.platforms.api_server import _api_request_profile
        runtime_profile=_api_request_profile.get()
        if runtime_profile is None:
            runtime_profile=getattr(getattr(adapter,'gateway_runner',None),'_primary_profile_name',None)
        await self.validate_key(key,runtime_profile)
        return key
    async def validate_key(self,key,runtime_profile):
        proxy,reference=self.hosts.bindings[key]
        result=await asyncio.to_thread(proxy.client.call,'invocation_authority',{'binding_ref':reference})
        identity=result['identity']
        if (not runtime_profile or identity['profile']!=self.profile or identity['task_scope']!=self.scope or
                (runtime_profile!=identity['profile'] and (runtime_profile,identity['profile']) not in self.profile_pairs)):
            raise PermissionError('native_invocation_denied')
    def install(self):
        from gateway.platforms.api_server import APIServerAdapter
        from gateway.run_turn import GatewayTurnMixin
        from gateway.platforms import api_server_runs
        submit=api_server_runs._submit_api_worker
        def context_submit(loop,worker):
            context=contextvars.copy_context()
            def execute():
                token=_api_worker.set(True)
                try:return worker()
                finally:_api_worker.reset(token)
            return submit(loop,lambda:context.run(execute))
        self.originals.append((api_server_runs,'_submit_api_worker',submit))
        api_server_runs._submit_api_worker=context_submit
        original_run=APIServerAdapter._run_agent
        @wraps(original_run)
        async def api_run(adapter,*args,**kwargs):
            if _api_turn.get() is not None and not _api_worker.get():return await original_run(adapter,*args,**kwargs)
            with unbound():return await original_run(adapter,*args,**kwargs)
        self.originals.append((APIServerAdapter,'_run_agent',original_run))
        APIServerAdapter._run_agent=api_run
        for name in ('_handle_session_chat','_handle_session_chat_stream'):
            original=getattr(APIServerAdapter,name);owner=self
            @wraps(original)
            async def api(adapter,request,*args,__original=original,**kwargs):
                try:key=await owner.api_context(request,adapter)
                except Exception:
                    from aiohttp import web
                    return web.json_response({'error':{'code':'INVOCATION_DENIED','message':'Native invocation denied'}},status=403)
                with owner.hosts.activate(key) if key is not None else unbound():
                    token=_api_turn.set(object())
                    try:return await __original(adapter,request,*args,**kwargs)
                    finally:_api_turn.reset(token)
            self.originals.append((APIServerAdapter,name,original));setattr(APIServerAdapter,name,api)
        original=GatewayTurnMixin._run_agent;owner=self
        @wraps(original)
        async def gateway(runner,message,context_prompt,history,source,session_id,**kwargs):
            key=owner.gateway_resolver(runner,source,session_id) if owner.gateway_resolver else None
            if key is not None:
                from gateway.session_identity import identity_of
                identity=identity_of(source)
                await owner.validate_key(key,getattr(identity,'runtime_profile',None))
            with owner.hosts.activate(key) if key is not None else unbound():
                return await original(runner,message,context_prompt,history,source,session_id,**kwargs)
        self.originals.append((GatewayTurnMixin,'_run_agent',original));GatewayTurnMixin._run_agent=gateway
        return self
    def close(self):
        for cls,name,original in reversed(self.originals):setattr(cls,name,original)
        self.originals.clear()
