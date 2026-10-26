"""Full imported Hermes Session host, with a trusted model-only agent factory.

The original APIServerAdapter handlers, _run_agent, AIAgent conversation loop,
SessionDB, memory provider and UI/Core renderer all run. Only model HTTP may be
an explicit test leaf. No AST extraction, handler replacement, production home,
profile plugin tree, scheduler, MCP, fallback provider or browser model choice.
"""
import asyncio
from datetime import datetime,timezone
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import sys
import threading

SCOPE=('integration-owner','integration-profile')
SELECTOR='isolated-owner-selector'
MEMORY_SCOPE='shared:preferences'


class NativeRuntime:
    def __init__(self, core_host, root, state, *, model, provider, base_url, credential, context_length, session_db=None):
        from gateway.config import PlatformConfig
        from gateway.platforms.api_server import APIServerAdapter
        from run_agent import AIAgent
        from hermes_state import SessionDB
        from hermes_cli.tools_config import _get_platform_tools
        from agent.memory_manager import MemoryManager
        from deploy.hermes.plugins.mimi_memory.provider import MimiMemoryProvider
        from deploy.hermes.plugins.mimi_memory.core_port import SocketCoreContextPort
        from server.features.target_role.hermes import HermesClient
        self.home=Path(os.environ['HERMES_HOME']).resolve();self.home.mkdir(parents=True,exist_ok=True,mode=0o700)
        if not self.home.is_relative_to(state):raise ValueError('native home must be isolated state')
        if not all(isinstance(v,str) and v for v in (model,provider,base_url,credential)):
            raise ValueError('explicit host model/provider/base URL/credential required')
        from urllib.parse import urlsplit
        parsed=urlsplit(base_url)
        if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('model endpoint must have no embedded credentials')
        config={'model':{'default':model,'provider':provider,'base_url':base_url,'context_length':context_length},
            'platform_toolsets':{'api_server':[]},'toolsets':[],'mcp_servers':{},'plugins':{'enabled':[],'disabled':[]},
            'fallback_model':None,'memory':{'provider':'none','memory_enabled':False,'user_profile_enabled':False},
            'skills':{'auto_load':[]},'agent':{'max_turns':4},'compression':{'enabled':False},
            'auxiliary':{'title_generation':{'enabled':False,'model_upgrade_enabled':False}},
            'display':{'interim_assistant_messages':False}}
        import yaml
        (self.home/'config.yaml').write_text(yaml.safe_dump(config))
        if _get_platform_tools(config,'api_server')!=set():raise AssertionError('effective platform tools not empty')
        (self.home/'mimi_memory.json').write_text(json.dumps(dict(owner_ref='synthetic-owner',owner_user_id=SCOPE[0],profile=SCOPE[1],home=str(self.home),read_scopes=[MEMORY_SCOPE],write_scopes=[MEMORY_SCOPE])))
        native=self
        class MemoryPort(SocketCoreContextPort):
            def __init__(self):pass
            def _call(self,operation,args,*,write=False):
                return core_host.call('memory',dict(selector='integration-memory',operation=operation,args=args),privileged=True)
        class ModelOnlyAgent(AIAgent):
            def _build_system_prompt(self, system_message=None):
                prompt=super()._build_system_prompt(system_message)
                manager=getattr(self,'_memory_manager',None)
                if manager and manager.get_provider('mimi_memory') is not None:
                    # Native gates external memory prompts with memory TOOLS.
                    # This explicit empty-tool host admits passive U05 context
                    # through its real provider, without exposing write tools.
                    block=manager.build_system_prompt()
                    if not block:raise RuntimeError('current native memory snapshot unavailable')
                    prompt += '\n\n'+block
                return prompt
        class ModelOnlyAdapter(APIServerAdapter):
            # Override only host agent construction: native request/body runtime
            # choices never reach the trusted provider/model or credential.
            def _create_agent(self, **kwargs):
                route=kwargs.get('route') or {}
                requested_model=route.get('model') or kwargs.get('requested_model') or kwargs.get('session_model')
                requested_provider=route.get('provider') or kwargs.get('requested_provider')
                if requested_model not in (None,'',model) or requested_provider not in (None,'',provider):
                    raise ValueError('isolated host supports only its explicitly configured model/provider')
                callbacks={k:kwargs.get(k) for k in ('stream_delta_callback','tool_progress_callback','tool_start_callback','tool_complete_callback','interim_assistant_callback','reasoning_callback','status_callback')}
                agent=ModelOnlyAgent(model=model,provider=provider,base_url=base_url,api_key=credential,api_mode='chat_completions',
                    enabled_toolsets=[],max_iterations=4,max_tokens=4096,quiet_mode=True,verbose_logging=False,
                    ephemeral_system_prompt=kwargs.get('ephemeral_system_prompt'),session_id=kwargs.get('session_id'),
                    gateway_session_key=kwargs.get('gateway_session_key'),platform='api_server',session_db=self._ensure_session_db(),
                    skip_context_files=True,skip_memory=True,skip_background_review=True,fallback_model=None,
                    **callbacks)
                if agent.enabled_toolsets or agent.tools or agent._fallback_chain:
                    agent.close();raise AssertionError('effective native tool schemas not empty')
                memory=MimiMemoryProvider(lambda binding,scope:MemoryPort())
                manager=MemoryManager();manager.add_provider(memory)
                manager.initialize_all(session_id=agent.session_id,hermes_home=str(native.home),user_id=SCOPE[0],agent_identity=SCOPE[1],agent_context='primary')
                if memory.unavailable_reason():raise RuntimeError('native memory provider unavailable')
                agent._memory_manager=manager
                agent._hermes_api_runtime=dict(provider=provider,model=model,route_source='trusted-isolated-host')
                native.agent_checks.append(dict(type=type(agent).__module__+'.'+type(agent).__name__,native_AIAgent=isinstance(agent,AIAgent),toolsets=list(agent.enabled_toolsets),tools=len(agent.tools),memory=memory.name,model=model,provider=provider,requested_model=requested_model))
                return agent
        self.agent_checks=[]
        self.owns_db=session_db is None
        self.db=session_db if session_db is not None else SessionDB(db_path=state/'native-sessions.db')
        self.key=secrets.token_hex(32)
        self.adapter=ModelOnlyAdapter(PlatformConfig(enabled=True,extra={'host':'127.0.0.1','port':0,'key':self.key}))
        self.adapter._session_db=self.db
        self.loop=asyncio.new_event_loop();self.thread=threading.Thread(target=self.loop.run_forever,daemon=True);self.thread.start()
        async def start():
            if not await self.adapter.connect():raise RuntimeError('native adapter did not start')
            return self.adapter._site._server.sockets[0].getsockname()[1]
        self.port=asyncio.run_coroutine_threadsafe(start(),self.loop).result(30)
        self.url='http://127.0.0.1:'+str(self.port)
        self.client=HermesClient(self.url,headers={'Authorization':'Bearer '+self.key})

    def close(self):
        try:asyncio.run_coroutine_threadsafe(self.adapter.disconnect(),self.loop).result(20)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop);self.thread.join(5)
            if self.owns_db: self.db.close()


def build(core_host, root, state_root, *, model, provider, base_url, credential, context_length, asr_candidate=None, isolated_roles=False, materials=None):
    """Compose trusted materials policy with the actual native reader.

    materials accepts registry_root/allowed_mimes (root defaults to private
    state/materials). With ASR, retain its root and audio policy and let the
    existing composition bind the SAME MM registry/guard and request authority.
    """
    from assisthub_core.memory_service import bind_host_memory,MemoryService,host_memory_paths
    from deploy.mimi_cli.ui26_host import NativeSessionOwnership,NativeTransport
    from server.shared.ui26_host import create_application
    state=Path(state_root).resolve();state.mkdir(parents=True,exist_ok=True,mode=0o700)
    if not state.is_relative_to(Path('/tmp').resolve()):raise ValueError('fresh /tmp state required')
    authority,control=host_memory_paths(core_host.store.db_path)
    guard=core_host.memory.recovery_guard or bind_host_memory(core_host.store,provision=not authority.exists() and not control.exists())
    grant=dict(principal=SCOPE[0],profile=SCOPE[1],owner_ref='synthetic-owner',scope=MEMORY_SCOPE,selector='integration-memory',read=True,write=True)
    core_host.memory=MemoryService(core_host.store,{'integration-memory':{k:grant[k] for k in ('owner_ref','scope','read','write')}},lambda:datetime.now(timezone.utc),recovery_guard=guard)
    native=NativeRuntime(core_host,root,state,model=model,provider=provider,base_url=base_url,credential=credential,context_length=context_length,
        session_db=asr_candidate.db if asr_candidate is not None else None)
    ownership=NativeSessionOwnership({SCOPE:native.db})
    roles=None
    if isolated_roles:
        from role_candidate import RoleCandidate, SEAT_A, SEAT_B, UNSUPPORTED
        try:
            roles=RoleCandidate(state,model,SCOPE[0])
        except BaseException:
            native.close()
            guard.retire()
            raise
    identity=dict(authenticated=True,principal=SCOPE[0],profile=SCOPE[1],allowed_sessions=[],
        allowed_seats=[SEAT_A,SEAT_B,UNSUPPORTED] if roles else [])
    def resolve(selector):return dict(identity) if selector==SELECTOR else None
    token=secrets.token_urlsafe(24)
    def verify(request):
        cookie=SimpleCookie();cookie.load(request.headers.get('Cookie',''));actual=cookie.get('ui26_test_session')
        return SELECTOR if actual and secrets.compare_digest(actual.value,token) else None
    try:
        ports=asr_candidate.ports(core_host) if asr_candidate is not None else {}
        if materials is not None:
            from adapters.multimodal.ui26_materials import HermesMessageReader
            if set(materials)-{'registry_root','allowed_mimes'} or not materials.get('allowed_mimes'):
                raise ValueError('explicit_materials_policy_required')
            existing=ports.get('materials',{})
            registry_root=Path(materials.get('registry_root',existing.get('registry_root',state/'materials'))).resolve()
            if not registry_root.is_relative_to(state) or registry_root==state:
                raise ValueError('materials_root_must_be_private_state')
            if existing and registry_root!=Path(existing['registry_root']).resolve():
                raise ValueError('materials_must_retain_asr_registry')
            stage=state/'staging';stage.mkdir(mode=0o700,exist_ok=True)
            if core_host.material_staging_dir is not None and Path(core_host.material_staging_dir).resolve()!=stage:
                raise ValueError('materials_must_retain_private_staging')
            core_host.material_staging_dir=str(stage)
            ports['materials']=dict(registry_root=registry_root,
                allowed_mimes=sorted(set(materials['allowed_mimes'])|set(existing.get('allowed_mimes',()))),
                message_reader=HermesMessageReader(native.client.open))
        app=create_application(core_host,root=root,identity_for=resolve,verify_session=verify,native_for=lambda auth:native.client,
            selectors={SCOPE:SELECTOR},native_session_stores={SCOPE:native.db},legacy_scopes=[SCOPE],memory_grants=[grant],
            genui_capability_provider=lambda auth,sid:dict(channel='ui26',supports_ui=True,supports_app=True),
            preference_profiles={SELECTOR:dict(principal=SCOPE[0],profile=dict(timezone='Asia/Shanghai'))},
            **(dict(target_role=roles.target_config(),registry=roles.registry) if roles else {}),
            **ports,
            approval=dict(transport=NativeTransport(native.client),
                action_bindings={},native_adapter=native.adapter,identity_for_run=lambda run:app.services['ui26.identity_for'](SELECTOR)))
        for sid in ('session-a','session-b'):
            if native.db.get_session(sid) is None:
                native.db.create_session(sid,source='api_server',profile_name=SCOPE[1])
            ownership.grant_session(identity,sid)
        if asr_candidate is not None: asr_candidate.start(app)
        app.test_boundary=dict(native=native,token=token,identity=identity,memory_grant=grant,roles=roles)
    except BaseException:
        if roles: roles.close()
        native.close()
        guard.retire();raise
    def close():
        if roles: roles.close()
        native.close()
        if asr_candidate is not None: asr_candidate.close()
        guard.retire()
    return app,close
