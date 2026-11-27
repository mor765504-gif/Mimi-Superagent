"""Normal Hermes API/Gateway turn adapters installed by private native startup.

No role/author/body/profile label can create a binding. Original decorated API
handlers and Gateway profile/ACL/approval/retry/agent implementation are called.
"""
import asyncio
import contextvars
from contextlib import contextmanager, suppress
from functools import wraps
from deploy.mimi_cli import native_mcp_authority as native
from deploy.mimi_cli.mimi_run_control import (
    STOP_SCOPES,
    stop_hermes_task_tree_scope,
    stop_hermes_worker_scope,
)

HEADER='X-AssistHub-Invocation'
AUDIENCE='X-AssistHub-Audience'
RUN_CONTROL_HEADER='X-Mimi-Run-Control'
_api_turn=contextvars.ContextVar('bound_native_api_turn',default=None)
_api_worker=contextvars.ContextVar('bound_native_api_worker',default=False)
_detach_stream_requested=contextvars.ContextVar('mimi_detach_stream_requested',default=False)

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

def _extract_response_json(response):
    """Best-effort JSON dict extraction from aiohttp or test FakeResponse."""
    body = getattr(response, 'body', None)
    if isinstance(body, dict):
        return body
    raw = getattr(response, 'text', None)
    if isinstance(raw, str) and raw.strip():
        import json
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    if isinstance(body, (bytes, bytearray)) and body.strip():
        import json
        try:
            parsed = json.loads(body.decode('utf-8', errors='replace'))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None

async def _optional_json_body(request):
    """Best-effort JSON body read for control routes that may receive an empty body."""
    if not hasattr(request, 'read'):
        body = getattr(request, 'body', None)
        return body if isinstance(body, dict) else {}
    try:
        raw = await request.read()
    except Exception:
        return {}
    if not raw or not raw.strip():
        return {}
    import json
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}

class NormalTurns:
    def __init__(self,hosts,*,audience,profile,scope,gateway_resolver=None,profile_pairs=()):
        if not all(type(x) is str and x for x in (audience,profile,scope)):
            raise ValueError('explicit_native_audience_profile_scope_required')
        self.hosts,self.audience,self.profile,self.scope=hosts,audience,profile,scope
        self.profile_pairs=frozenset(tuple(pair) for pair in profile_pairs)
        if any(len(pair)!=2 or any(type(x) is not str or not x for x in pair) for pair in self.profile_pairs):raise ValueError("invalid_native_profile_pairs")
        self.gateway_resolver=gateway_resolver
        self.originals=[]
        self._detached_runs=set()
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
            active_run_id=kwargs.get('active_run_id')
            if active_run_id and active_run_id in getattr(adapter,'_stopping_run_ids',()):
                return {'final_response':'','messages':[],'interrupted':True,'completed':False,'partial':False},{}
            if _api_turn.get() is not None and not _api_worker.get():return await original_run(adapter,*args,**kwargs)
            with unbound():return await original_run(adapter,*args,**kwargs)
        self.originals.append((APIServerAdapter,'_run_agent',original_run))
        APIServerAdapter._run_agent=api_run
        owner=self
        # Track detached runs created by /api/sessions/{id}/chat/stream when the
        # host adapter requests SSE-disconnect separation via X-Mimi-Run-Control: detach.
        if hasattr(APIServerAdapter,'_set_run_status'):
            orig_set_status=APIServerAdapter._set_run_status
            @wraps(orig_set_status)
            def set_status_wrapped(adapter,run_id,status,*args,**kwargs):
                if _detach_stream_requested.get() and status not in ('completed','failed','cancelled','interrupted'):
                    owner._detached_runs.add(run_id)
                elif status in ('completed','failed','cancelled','interrupted'):
                    owner._detached_runs.discard(run_id)
                return orig_set_status(adapter,run_id,status,*args,**kwargs)
            self.originals.append((APIServerAdapter,'_set_run_status',orig_set_status))
            APIServerAdapter._set_run_status=set_status_wrapped
        if hasattr(APIServerAdapter,'_drain_session_stream_task_on_disconnect'):
            orig_drain=APIServerAdapter._drain_session_stream_task_on_disconnect
            @wraps(orig_drain)
            async def drain_wrapped(adapter,run_id,task,*,interrupt_message,shield_wait):
                # Separate client SSE detachment from stopping backend work:
                # only gateway shutdown (shield_wait=True) drains/interrupts here.
                if run_id in owner._detached_runs and not shield_wait:
                    return
                return await orig_drain(adapter,run_id,task,interrupt_message=interrupt_message,shield_wait=shield_wait)
            self.originals.append((APIServerAdapter,'_drain_session_stream_task_on_disconnect',orig_drain))
            APIServerAdapter._drain_session_stream_task_on_disconnect=drain_wrapped
        # Session chat and /v1/runs admission handlers validate and bind invocation context.
        for name in ('_handle_session_chat','_handle_session_chat_stream','_handle_runs'):
            if not hasattr(APIServerAdapter,name):continue
            original=getattr(APIServerAdapter,name)
            @wraps(original)
            async def api(adapter,request,*args,__original=original,__name=name,**kwargs):
                try:key=await owner.api_context(request,adapter)
                except Exception:
                    from aiohttp import web
                    return web.json_response({'error':{'code':'INVOCATION_DENIED','message':'Native invocation denied'}},status=403)
                detach_token=None
                if __name=='_handle_session_chat_stream':
                    mode=(request.headers.get(RUN_CONTROL_HEADER) or '').strip().lower()
                    if mode=='detach':
                        detach_token=_detach_stream_requested.set(True)
                try:
                    with owner.hosts.activate(key) if key is not None else unbound():
                        token=_api_turn.set(object())
                        try:return await __original(adapter,request,*args,**kwargs)
                        finally:_api_turn.reset(token)
                finally:
                    if detach_token is not None:_detach_stream_requested.reset(detach_token)
            self.originals.append((APIServerAdapter,name,original));setattr(APIServerAdapter,name,api)
        # /v1/runs read/event control routes reject forged invocation headers
        # and run unbound (never granting tool invocation authority).
        for name in ('_handle_get_run','_handle_run_events'):
            if not hasattr(APIServerAdapter,name):continue
            original=getattr(APIServerAdapter,name)
            @wraps(original)
            async def run_control_handler(adapter,request,*args,__original=original,**kwargs):
                try:await owner.api_context(request,adapter)
                except Exception:
                    from aiohttp import web
                    return web.json_response({'error':{'code':'INVOCATION_DENIED','message':'Native invocation denied'}},status=403)
                with unbound():
                    return await __original(adapter,request,*args,**kwargs)
            self.originals.append((APIServerAdapter,name,original));setattr(APIServerAdapter,name,run_control_handler)
        # /v1/runs/{run_id}/steer: validate invocation headers, run unbound,
        # and ensure executor truthfulness (never fake consumed when unsupported/unacknowledged).
        if hasattr(APIServerAdapter,'_handle_steer_run'):
            orig_steer=APIServerAdapter._handle_steer_run
            @wraps(orig_steer)
            async def steer_run_wrapped(adapter,request,*args,**kwargs):
                from aiohttp import web
                try:await owner.api_context(request,adapter)
                except Exception:
                    return web.json_response({'error':{'code':'INVOCATION_DENIED','message':'Native invocation denied'}},status=403)
                run_id=request.match_info.get('run_id','') if hasattr(request,'match_info') else ''
                active_agent=getattr(adapter,'_active_run_agents',{}).get(run_id) if run_id else None
                if active_agent is not None and not callable(getattr(active_agent,'steer',None)):
                    return web.json_response(
                        {
                            'error':{'code':'steer_unsupported','message':'Active executor does not support mid-run steer'},
                            'run_id':run_id,
                            'accepted':False,
                            'consumed':False,
                            'supported':False,
                            'status':'unsupported',
                        },
                        status=501,
                    )
                with unbound():
                    response=await orig_steer(adapter,request,*args,**kwargs)
                if getattr(response,'status',500)<400:
                    payload=_extract_response_json(response)
                    if isinstance(payload,dict):
                        resp_status=str(payload.get('status') or '').strip().lower()
                        if payload.get('supported') is False or payload.get('queued') is True or resp_status in ('unsupported','queued'):
                            return web.json_response(
                                {
                                    'error':{'code':'steer_unsupported','message':'Executor does not support confirmed mid-run steer'},
                                    'run_id':run_id,
                                    'accepted':False,
                                    'consumed':False,
                                    'supported':False,
                                    'status':'unsupported',
                                },
                                status=501,
                            )
                        if (
                            payload.get('accepted') is not True
                            or payload.get('consumed') is False
                            or payload.get('acknowledged') is False
                            or payload.get('executor_acknowledged') is False
                            or resp_status in ('unacknowledged','pending','deferred','ignored','dropped','rejected')
                        ):
                            return web.json_response(
                                {
                                    'error':{'code':'steer_unacknowledged','message':'Executor did not acknowledge mid-run steer'},
                                    'run_id':run_id,
                                    'accepted':False,
                                    'consumed':False,
                                    'acknowledged':False,
                                    'status':'unacknowledged',
                                },
                                status=409,
                            )
                return response
            self.originals.append((APIServerAdapter,'_handle_steer_run',orig_steer))
            APIServerAdapter._handle_steer_run=steer_run_wrapped
        # /v1/runs/{run_id}/stop: validate invocation headers, support worker/task_tree
        # scopes using Hermes native registries, and close the session-stream startup race.
        if hasattr(APIServerAdapter,'_handle_stop_run'):
            orig_stop=APIServerAdapter._handle_stop_run
            @wraps(orig_stop)
            async def stop_run_wrapped(adapter,request,*args,**kwargs):
                from aiohttp import web
                try:await owner.api_context(request,adapter)
                except Exception:
                    return web.json_response({'error':{'code':'INVOCATION_DENIED','message':'Native invocation denied'}},status=403)
                body=await _optional_json_body(request)
                scope=str(body.get('scope') or 'current_turn').strip()
                target_id=body.get('target_id')
                if scope not in STOP_SCOPES:
                    return web.json_response({'error':{'code':'invalid_stop_scope','message':'Unsupported stop scope'}},status=400)
                run_id=request.match_info.get('run_id','') if hasattr(request,'match_info') else ''
                if scope=='worker':
                    auth_err=adapter._check_run_auth(request,permission='stop') if hasattr(adapter,'_check_run_auth') else adapter._check_auth(request)
                    if auth_err is not None:return auth_err
                    if hasattr(adapter,'_request_owns_run') and not adapter._request_owns_run(request,run_id):
                        return web.json_response({'error':{'code':'run_not_found','message':f'Run not found: {run_id}'}},status=404)
                    if not isinstance(target_id,str) or not target_id.strip():
                        return web.json_response({'error':{'code':'target_id_required','message':'target_id required for worker scope'}},status=400)
                    result=stop_hermes_worker_scope(adapter,run_id,target_id.strip())
                    if result.get('forbidden'):
                        return web.json_response({'error':{'code':'worker_forbidden','message':result.get('error','Worker forbidden')}},status=403)
                    if not result.get('found'):
                        status_code=501 if result.get('supported') is False else 404
                        code='WORKER_STOP_UNSUPPORTED' if status_code==501 else 'worker_not_found'
                        return web.json_response({'error':{'code':code,'message':result.get('error','Worker not found')}},status=status_code)
                    return web.json_response({'run_id':run_id,'scope':'worker','target_id':target_id.strip(),'status':result['status'],'terminal':bool(result.get('terminal'))})
                with unbound():
                    response=await orig_stop(adapter,request,*args,**kwargs)
                # Close the session-stream startup race where status is queued/running
                # before _active_run_agents[run_id] is populated.
                if getattr(response,'status',None)==409 and run_id:
                    st=getattr(adapter,'_run_statuses',{}).get(run_id)
                    if isinstance(st,dict) and st.get('status') in ('queued','running','stopping'):
                        if hasattr(adapter,'_stopping_run_ids'):
                            adapter._stopping_run_ids.add(run_id)
                        if hasattr(adapter,'_set_run_status'):
                            adapter._set_run_status(run_id,'stopping',last_event='run.stopping')
                        response=web.json_response({'run_id':run_id,'status':'stopping'})
                if scope=='task_tree' and run_id and getattr(response,'status',500)<400:
                    with suppress(Exception):
                        stop_hermes_task_tree_scope(adapter,run_id)
                return response
            self.originals.append((APIServerAdapter,'_handle_stop_run',orig_stop))
            APIServerAdapter._handle_stop_run=stop_run_wrapped
        original=GatewayTurnMixin._run_agent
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
        self._detached_runs.clear()
        for cls,name,original in reversed(self.originals):setattr(cls,name,original)
        self.originals.clear()
