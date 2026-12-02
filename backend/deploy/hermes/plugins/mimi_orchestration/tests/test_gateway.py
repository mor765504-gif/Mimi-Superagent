"""Actual GatewayRunner/SessionDB/native children with an explicitly fake provider.

HERMES_PATCHED_ROOT selects a disposable copy with A/B/C/I native patches.
The provider fixture replaces only the network request method; no real model
or external platform is exercised. Product gateway/native code is imported.
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mimi_orchestration.gateway import HostPolicy, dispatch_tool, gateway_turn


def _ensure_session_identity_stub(monkeypatch):
    """Provide minimal gateway.session_identity only when Hermes runtime is absent."""
    try:
        import gateway.session_identity  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    gw_pkg = ModuleType('gateway')
    gw_pkg.__path__ = []
    si_mod = ModuleType('gateway.session_identity')
    si_mod.identity_of = lambda src: SimpleNamespace(
        runtime_profile=getattr(src, 'profile', None) or 'default',
        transport_profile=getattr(src, 'profile', None) or 'default',
    )
    si_mod.transport_profile_of = lambda src: getattr(src, 'profile', None) or 'default'
    monkeypatch.setitem(sys.modules, 'gateway', gw_pkg)
    monkeypatch.setitem(sys.modules, 'gateway.session_identity', si_mod)


def source():
    return SimpleNamespace(platform=SimpleNamespace(value='api_server'), profile=None,
        scope_id='tenant', chat_id='isolated-chat', user_id='authorized-user', thread_id=None,
        profile_route_rejected=False)


def settings(cwd):
    return {'enabled': True, 'execution_profiles': {'inherit': {'source_profile': 'default'}},
            'environments': {'test': {'cwd': str(cwd)}}, 'resource_capacities': {'test-slots': 2}}


def turn_and_parent(cwd):
    config = {'mimi_orchestration': settings(cwd),
              'delegation': {'max_concurrent_children': 2, 'max_iterations': 6, 'toolsets': ['terminal']}}
    turn = SimpleNamespace(source=source(), inbound_message_id='message-1', session_id='parent-test',
                           session_key='agent:main:api_server:isolated-chat', user_config=config)
    parent = SimpleNamespace(model='gpt-6-astra', session_cwd=str(cwd))
    return turn, parent


def test_trusted_policy_identity_environment_and_no_model_defaults(tmp_path, monkeypatch):
    _ensure_session_identity_stub(monkeypatch)
    turn, parent = turn_and_parent(tmp_path)
    policy = HostPolicy(object(), settings(tmp_path))
    ctx = policy.authorize_context(turn, parent)
    task = dict(ctx, execution_profile_ref='inherit', environment_ref='test', goal='test')
    assert policy.resolve_binding(task)['resource_capacities'] == {'test-slots': 2}
    turn.user_config['delegation']['model']=None  # native merged defaults use null for inheritance
    native = policy.resolve_native(task)
    assert native['parent_agent'] is parent and native['credentials_cfg']['model'] == 'gpt-6-astra'
    assert 'api_key' not in native['credentials_cfg']
    assert policy.resolve_binding(dict(task, scope_ref='forged'))['status'] == 'WAIT_CAPABILITY'
    assert policy.resolve_binding(dict(task, environment_ref='unlisted'))['status'] == 'WAIT_ENVIRONMENT'
    turn.inbound_message_id = None
    assert policy.authorize_context(turn, parent) is None
    assert json.loads(dispatch_tool('status', {'task_ids': []}))['outcome'] == 'REJECTED'


def test_generated_plugin_module_shares_native_gateway_context():
    import importlib.util
    from mimi_orchestration import gateway
    path=Path(__file__).resolve().parents[1]/'__init__.py'
    spec=importlib.util.spec_from_file_location('_hermes_dynamic_mimi_test',path,submodule_search_locations=[str(path.parent)])
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    try:
        spec.loader.exec_module(module)
        assert module.dispatch_tool is gateway.dispatch_tool
        registered=[]
        module.register(SimpleNamespace(register_tool=lambda **kw:registered.append(kw)))
        assert len(registered)==8
        assert {tool['name'] for tool in registered} == {'mimi_' + m for m in gateway.METHODS} | {'mimi_mcp_app_read'}
        assert all('items' in field for tool in registered for field in tool['schema']['parameters']['properties'].values() if field['type']=='array')
    finally:
        sys.modules.pop(spec.name,None)


def test_registered_tool_schema_exposes_frozen_plan_and_control_contract():
    from mimi_orchestration import register
    registered={}
    def capture(**tool):registered[tool['name']]=tool['schema']
    register(SimpleNamespace(register_tool=capture))
    plan=registered['mimi_submit_plan']['parameters']['properties']
    node=plan['nodes']['items']; edge=plan['edges']['items']
    assert set(node['required'])=={'node_key','goal','context_refs','result_rule','execution_profile_ref','environment_ref','resource_claims'}
    assert node['properties']['resource_claims']['additionalProperties']=={'type':'integer','minimum':1}
    rule=node['properties']['result_rule']
    assert rule['required']==['kind','name']
    assert set(rule['properties']['kind']['enum'])=={'artifact_contract','native_check','core_readback','c0_judgement'}
    assert rule['properties']['expected']['type']=='string'
    assert 'native_summary_equals' in rule['properties']['name']['description']
    assert set(edge['required'])=={'upstream','downstream','required_revision'}
    assert edge['properties']['required_revision']['minimum']==1
    assert edge['properties']['result_gate']['enum']==['result_verified','result_available','result_capsule']
    amendment=registered['mimi_amend_task']['parameters']['properties']
    assert amendment['expected_revision']['minimum']==1
    assert set(amendment['amendment']['properties'])=={'goal','context_refs','result_rule','text','source_ref','content_ref'}
    assert amendment['amendment']['additionalProperties'] is False
    assert registered['mimi_stop_task']['parameters']['properties']['expected_generation']['minimum']==0
    # Neither the plan nor amendments expose host identity, execution credentials,
    # arbitrary command lines, or resource capacity overrides.
    prohibited={'api_key','token','argv','command','writer_epoch','principal_ref','scope_ref','resource_capacities'}
    def walk(value):
        if isinstance(value,dict):
            assert not prohibited.intersection(value.get('properties',{}))
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    walk(registered)
    assert all(len(schema['description'])>100 for schema in registered.values())


def test_native_summary_condition_is_named_and_exact():
    task = {'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'OK'}}
    assert HostPolicy._summary_equals(task, {'receipt': {'results': [{'status': 'completed', 'summary': 'OK'}]}})
    assert not HostPolicy._summary_equals(task, {'receipt': {'results': [{'status': 'error', 'summary': 'OK'}]}})


def test_rebuild_routes_profile_db_and_keeps_service_tier_call_local(tmp_path, monkeypatch):
    """Profile/tier race regression; only construction dependencies are fixtures."""
    from contextlib import contextmanager, nullcontext
    from contextvars import ContextVar
    from concurrent.futures import ThreadPoolExecutor
    from gateway.session_identity import RoutingIdentity
    from gateway.run_turn_runner import TurnRunner
    import hermes_cli.config
    profile=ContextVar('fixture_profile')
    barrier=threading.Barrier(2)
    lookups=[]
    class Store:
        def _db_for_key(self,key):
            lookups.append(key)
            return SimpleNamespace(get_session=lambda sid: {'id':sid})
    class Runner:
        config=SimpleNamespace(multiplex_profiles=True)
        _service_tier='unchanged-main-turn'
        _provider_routing={}
        adapters={}
        session_store=Store()
        def _restored_source(self,entry):
            src=entry.origin
            src._identity=RoutingIdentity(src.profile,src.profile,tmp_path/src.profile,tmp_path/src.profile)
            return src
        def _resume_owner_authorized(self,*a):return True
        @contextmanager
        def _profile_scope_for_source(self,source):
            token=profile.set(source.profile)
            try:yield
            finally:profile.reset(token)
        def _session_env_scope(self,*a):return nullcontext()
        def _resolve_turn_toolsets(self,*a):return ['terminal'],None
        def _resolve_session_agent_runtime(self,**kw):return 'gpt-6-astra',{}
        def _resolve_session_reasoning_config(self,**kw):return {'effort':'low'}
        def _resolve_session_service_tier(self,**kw):return 'priority' if kw['source'].profile=='alpha' else 'default'
        def _resolve_turn_agent_config(self,*a):return {'tier':self._service_tier}
        def _get_system_prompt_for_channel(self,*a,**kw):return ''
    runner=Runner()
    policy=HostPolicy(runner,{},host_db=SimpleNamespace(get_session=lambda _:pytest.fail('wrong root DB')))
    monkeypatch.setattr(hermes_cli.config,'load_config_readonly',lambda:{'mimi_orchestration':{'enabled':True},'gateway':{}})
    def factory(self,route,*args):
        barrier.wait(timeout=5)
        assert self._runner._service_tier==route['tier']
        return SimpleNamespace(tier=route['tier'])
    monkeypatch.setattr(TurnRunner,'_build_fresh_agent',factory)
    def restore(name):
        namespace=['api_server',name,name,'tenant']
        principal=json.dumps(namespace+['user','authorized-user'],separators=(',',':'))
        scope=json.dumps(namespace+['chat','chat',None],separators=(',',':'))
        metadata={'source':{'platform':'api_server','chat_id':'chat','user_id':'authorized-user','profile':name,'scope_id':'tenant'},
            'runtime_profile':name,'transport_profile':name,'session_key':'agent:'+name+':api_server:chat','session_id':'session-'+name,
            'inbound_message_id':'msg','principal_ref':principal,'scope_ref':scope,'cwd':str(tmp_path)}
        return policy._rebuild_parent(metadata,(principal,scope))[1].tier
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(restore,['alpha','beta']))==['priority','default']
    assert set(lookups)=={'agent:alpha:api_server:chat','agent:beta:api_server:chat'}
    assert runner._service_tier=='unchanged-main-turn'


def test_native_receipt_reads_trusted_profile_db_without_provider(tmp_path):
    import sqlite3
    from mimi_orchestration.schema import migrate
    from mimi_orchestration.gateway import _identity
    root=sqlite3.connect(':memory:');migrate(root);root.commit()
    native=sqlite3.connect(':memory:')
    native.execute('CREATE TABLE async_delegations(delegation_id TEXT,state TEXT,result_json TEXT)')
    native.execute('INSERT INTO async_delegations VALUES(?,?,?)',('d','completed','{"results":[]}'))
    native.commit()
    root.execute('INSERT INTO mimi_gateway_scopes VALUES(?,?)',(_identity(['p','s']),json.dumps({'session_key':'agent:alpha:chat','runtime_profile':'alpha'})));root.commit()
    looked=[]
    def get_db(key):
        looked.append(key)
        return SimpleNamespace(_conn=native,_lock=threading.Lock())
    policy=HostPolicy(SimpleNamespace(session_store=SimpleNamespace(_db_for_key=get_db)),{},SimpleNamespace(_conn=root,_lock=threading.Lock()))
    binding={'principal_ref':'p','scope_ref':'s','native_session_key':'agent:alpha:chat','native_profile_ref':'alpha'}
    assert tuple(policy.read_native_receipt(binding,'d'))==('completed','{"results":[]}')
    assert looked==['agent:alpha:chat']
    assert policy.read_native_receipt(dict(binding,native_session_key='agent:other:chat'),'d') is None
    root.close();native.close()


@pytest.mark.skipif(not os.getenv('HERMES_PATCHED_ROOT'), reason='requires patched real Hermes subprocess')
def test_real_gateway_native_scenarios(tmp_path):
    import subprocess
    env = {k: v for k, v in os.environ.items() if k in ('PATH', 'LANG', 'SYSTEMROOT')}
    env.update(HOME=str(tmp_path/'home'), HERMES_HOME=str(tmp_path/'hermes'),
               HERMES_GATEWAY_LOCK_DIR=str(tmp_path/'locks'), CODEX_HOME=str(tmp_path/'no-credentials'),
               PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', GATEWAY_ALLOWED_USERS='authorized-user',
               PYTHONPATH=str(Path(__file__).resolve().parents[2])+os.pathsep+os.environ['HERMES_PATCHED_ROOT'])
    completed = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--native-scenario'],
                               cwd=tmp_path, env=env, text=True, capture_output=True, timeout=100)
    assert completed.returncode == 0, completed.stdout[-6000:] + completed.stderr[-6000:]
    assert 'NATIVE_SCENARIOS_PASS' in completed.stdout
    cold = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--cold-scenario'],
                          cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert cold.returncode == 0, cold.stdout[-4000:] + cold.stderr[-4000:]
    assert 'COLD_RECOVERY_PASS' in cold.stdout


async def native_scenarios():
    import socket
    # A real provider was probed separately and failed; this fixture blocks all network.
    def no_network(*a, **kw): raise AssertionError('network forbidden in provider fixture')
    socket.socket.connect = no_network
    socket.create_connection = no_network
    import yaml
    home=Path(os.environ['HERMES_HOME']); home.mkdir(parents=True)
    Path(os.environ['HOME']).mkdir(parents=True)
    os.environ['TERMINAL_CWD']=str(Path.cwd())
    config={'mimi_orchestration': settings(Path.cwd()),
            'delegation': {'max_concurrent_children':2,'max_iterations':6,'toolsets':['terminal']},
            'model': {'default':'gpt-6-astra','provider':'openai-codex'},
            'agent': {'max_turns':6}, 'terminal': {'backend':'local'},
            'display': {'streaming': False}}
    (home/'config.yaml').write_text(yaml.safe_dump(config))
    from gateway.run import GatewayRunner
    from gateway.config import GatewayConfig
    from run_agent import AIAgent
    from openai.types.responses import Response
    from mimi_orchestration.gateway import start_gateway, stop_gateway
    from tools.async_delegation import list_async_delegations
    runner=GatewayRunner(GatewayConfig())
    await start_gateway(runner)
    assert runner._mimi_orchestration is not None
    service=runner._mimi_orchestration
    host_db=getattr(runner._session_db,'_db',runner._session_db)
    host_db.create_session('parent-test', 'api_server', model='gpt-6-astra')
    parent=AIAgent(model='gpt-6-astra', provider='openai-codex', api_mode='codex_responses',
                   api_key='isolated-provider-fixture', base_url='https://chatgpt.com/backend-api/codex',
                   enabled_toolsets=['terminal'], quiet_mode=True, max_iterations=6,
                   skip_context_files=True, skip_memory=True, skip_background_review=True,
                   session_id='parent-test', session_db=getattr(runner._session_db,'_db',runner._session_db),
                   cwd=str(Path.cwd()))
    turn,_=turn_and_parent(Path.cwd()); turn.user_config=config
    counts={}; seen={}; entered={k:threading.Event() for k in ('A','B')}
    release={k:threading.Event() for k in ('A','B')}
    replies={'A':'A_NEW','B':'B_OK','C':'C_OK','D':'D_OK','E':'E_OK','F':'F_OK','G':'G_OK','H':'H_OK'}
    lock=threading.Lock()
    def provider(agent, kwargs, **extra):
        text=json.dumps(kwargs.get('messages',kwargs.get('input')))
        name=next(k for k in replies if 'TASK_'+k in text)
        with lock:
            counts[name]=counts.get(name,0)+1; n=counts[name]
            seen.setdefault(name,[]).append(text)
        if name=='H':
            entered.setdefault('H',threading.Event()).set()
            threading.Event().wait(60)
            raise AssertionError('isolated crash window was not terminated')
        if name=='E':
            import httpx
            from openai import BadRequestError
            raise BadRequestError('injected provider fixture rejection', response=httpx.Response(400,request=httpx.Request('POST','https://fixture.invalid/responses')),body={'error':{'code':'invalid_request_error'}})
        if name in entered and n==1:
            entered[name].set()
            assert release[name].wait(30), name+' provider fixture release timed out'
        if name=='A' and n==1:
            output=[{'id':'fc_old','type':'function_call','call_id':'old-basis-tool','name':'terminal','arguments':'{"command":"true"}','status':'completed'}]
        else:
            output=[{'id':'msg_'+name+str(n),'type':'message','role':'assistant','status':'completed',
                     'content':[{'type':'output_text','text':replies[name],'annotations':[]}]}]
        return Response(id='fixture-'+name+str(n),created_at=1,model='gpt-6-astra',object='response',output=output,
                        status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
    async def command(method,**args):
        # Same ContextVar binding used by patched native TurnRunner; handler runs on agent thread.
        def call():
            with gateway_turn(runner,turn,parent):
                return json.loads(dispatch_tool(method,args))
        return await asyncio.to_thread(call)
    def node(key):
        return dict(node_key=key,goal='TASK_'+key,context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':replies[key]},
                    execution_profile_ref='inherit',environment_ref='test',resource_claims={'test-slots':1},retry_policy_ref='native')
    async def wait_for(check, label):
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            value=check()
            if value:return value
            await asyncio.sleep(.05)
        raise AssertionError(label+' timed out; status='+json.dumps(service.runtime.store.all('tasks'),default=str)+' events='+json.dumps(service.runtime.store.all('events'),default=str))
    with patch.object(AIAgent,'_interruptible_api_call',provider), patch.object(AIAgent,'_interruptible_streaming_api_call',provider):
        accepted=await command('submit_plan',request_id='plan-abc',decision_revision=1,nodes=[node(k) for k in ('A','B')],edges=[])
        assert accepted['outcome']=='ACCEPTED',accepted
        ids=accepted['refs']
        await wait_for(lambda: entered['A'].is_set() and entered['B'].is_set(),'parallel A/B')
        d=await command('submit_plan',request_id='add-d',decision_revision=1,nodes=[node('D')],edges=[])
        assert d['outcome']=='ACCEPTED'
        await asyncio.sleep(.15)
        assert not counts.get('D')
        status=await command('status',task_ids=list(ids.values()))
        assert status, 'main channel remains responsive'
        amended=await command('amend_task',request_id='amend-a',task_id=ids['A'],expected_revision=1,message_id='amend-a-1',amendment={'text':'Return A_NEW after this amendment','result_rule':node('A')['result_rule']})
        assert amended['outcome']=='ACCEPTED',amended
        c=await command('submit_plan',request_id='add-c',decision_revision=2,nodes=[node('C')],edges=[{'upstream':ids['A'],'downstream':'C','required_revision':2,'result_gate':'result_verified'}])
        assert c['outcome']=='ACCEPTED',c
        ids.update(c['refs'])
        await wait_for(lambda: any(e['kind']=='input_queued' for e in service.runtime.store.all('events')),'input queued')
        release['A'].set()
        await wait_for(lambda: counts.get('C',0)>0,'C automatic continuation while B blocked')
        assert not release['B'].is_set()
        assert any('Return A_NEW after this amendment' in text for text in seen['A'][1:])
        # Same host writer replacement retains live B attempt and input bridge.
        previous=service.runtime.writer_epoch
        old_ref=runner._mimi_native_bridge
        await stop_gateway(runner);await start_gateway(runner);service=runner._mimi_orchestration
        assert service.runtime.writer_epoch>previous and runner._mimi_native_bridge is old_ref
        release['B'].set()
        await wait_for(lambda: all(t['disposition']=='SATISFIED' for t in service.runtime.store.all('tasks')),'all current tasks')
        assert counts['B']==1 and counts['C']==1 and counts['D']==1
        # Old receipt remains in native journal; replay cannot override revised A or duplicate child.
        a=service.runtime.store.get('tasks',ids['A']); original=a['result_id']
        for event in list(service.runtime.store.all('events')):service.runtime.record_native_event(event)
        assert service.runtime.store.get('tasks',ids['A'])['result_id']==original
        assert counts['C']==1
        current_attempt=service.runtime.store.get('attempts',a['current_attempt'])
        stale=await service.runtime.adapter.deliver('stale-d',{'delegation_id':'old','instance_id':'old'}, {'message_id':'stale'},current_attempt['basis'])
        assert stale['status']=='CONFLICT'
        ef=await command('submit_plan',request_id='failure-independent',decision_revision=3,nodes=[node('E'),node('F')],edges=[])
        assert ef['outcome']=='ACCEPTED',ef
        await wait_for(lambda: service.runtime.store.get('tasks',ef['refs']['F'])['disposition']=='SATISFIED','independent F after E provider failure')
        await wait_for(lambda: any(e['kind']=='execution_finished' and any(r.get('status')=='failed' for r in e.get('receipt',{}).get('results',[])) for e in service.runtime.store.all('events')),'bounded E native failure')
        assert service.runtime.store.get('tasks',ef['refs']['E'])['disposition']=='OPEN'
        assert counts['E']==1 and counts['F']==1
        h=await command('submit_plan',request_id='crash-h',decision_revision=4,nodes=[node('H')],edges=[])
        assert h['outcome']=='ACCEPTED'
        await wait_for(lambda: entered.get('H') and entered['H'].is_set(),'H crossed native start')
        await service.runtime.close()  # durably accept G while no dispatcher is running
        g=await command('submit_plan',request_id='pending-g',decision_revision=5,nodes=[node('G')],edges=[])
        assert g['outcome']=='ACCEPTED'
        assert not counts.get('G')
        print('NATIVE_SCENARIOS_PASS '+json.dumps({'provider':'fixture','calls':counts,'real_gateway_runner':True,'real_native_children':True}),flush=True)
        os._exit(0)  # intentional isolated whole-host crash; kills its native threads
    await stop_gateway(runner)
    parent.close()
    GatewayRunner.close_all_session_db_handles(runner)
    print('NATIVE_SCENARIOS_PASS '+json.dumps({'provider':'fixture','calls':counts,'real_gateway_runner':True,'real_native_children':True}))


async def cold_scenario():
    import socket
    def no_network(*a,**kw): raise AssertionError('network forbidden in fixture')
    socket.socket.connect=no_network;socket.create_connection=no_network
    os.environ['TERMINAL_CWD']=str(Path.cwd())
    from gateway.run import GatewayRunner
    from gateway.config import GatewayConfig
    from run_agent import AIAgent
    from openai.types.responses import Response
    from mimi_orchestration.gateway import start_gateway,stop_gateway
    runner=GatewayRunner(GatewayConfig())
    calls=[]
    def provider(agent,kwargs,**extra):
        text=json.dumps(kwargs.get('input',kwargs.get('messages')))
        assert 'TASK_G' in text and 'TASK_H' not in text, 'uncertain old attempt relaunched'
        calls.append('G')
        return Response(id='cold-g',created_at=1,model='gpt-6-astra',object='response',status='completed',
            output=[{'id':'msg-g','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'G_OK','annotations':[]}]}],
            parallel_tool_calls=True,tool_choice='auto',tools=[])
    # Only provider credential resolution and network are fixtures. Reconstruction
    # goes through the actual current ACL, profile/toolset and TurnRunner factory.
    fixture_runtime={'provider':'openai-codex','api_mode':'codex_responses','api_key':'isolated-provider-fixture',
                     'base_url':'https://chatgpt.com/backend-api/codex'}
    with patch.object(runner,'_resolve_session_agent_runtime',return_value=('gpt-6-astra',fixture_runtime)), \
         patch.object(AIAgent,'_interruptible_api_call',provider),patch.object(AIAgent,'_interruptible_streaming_api_call',provider):
        await start_gateway(runner)
        service=runner._mimi_orchestration
        if not service.policy.parents:
            with service.policy.host_db._lock:
                meta=json.loads(service.policy.host_db._conn.execute('SELECT metadata FROM mimi_gateway_scopes').fetchone()[0])
            # Surface factory bugs directly in this credential-free fixture.
            await runner._run_in_executor_with_context(service.policy._rebuild_parent,meta,(meta['principal_ref'],meta['scope_ref']))
        pending=next(t for t in service.runtime.store.all('tasks') if t['node_key']=='G')
        assert service.policy.resolve_binding(pending).get('resource_capacities'), service.policy._resolve(pending)[1]
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            tasks={t['node_key']:t for t in service.runtime.store.all('tasks')}
            if tasks['G']['disposition']=='SATISFIED':break
            await asyncio.sleep(.05)
        assert tasks['G']['disposition']=='SATISFIED',str(tasks['G'])+' '+str(service.policy.restore_reasons)
        assert calls==['G']
        h=service.runtime.store.get('attempts',tasks['H']['current_attempt'])
        assert tasks['H']['generation']==1 and not h['quiet']
        assert h['phase']=='RECONCILING',str(h)
        assert not service.runtime.store.get('tasks',tasks['H']['task_id'])['result_id']
        await stop_gateway(runner)
    for _,parent,_,_ in service.policy.parents.values():parent.close()
    GatewayRunner.close_all_session_db_handles(runner)
    print('COLD_RECOVERY_PASS provider=fixture G=1 H=UNKNOWN no_user_turn=true')


if __name__=='__main__' and '--native-scenario' in sys.argv:
    asyncio.run(native_scenarios())
if __name__=='__main__' and '--cold-scenario' in sys.argv:
    asyncio.run(cold_scenario())


def test_child_scope_clears_c0_capability_without_mutating_parent(tmp_path, monkeypatch):
    _ensure_session_identity_stub(monkeypatch)
    from mimi_orchestration.gateway import _TURN
    from contextvars import ContextVar
    scope=ContextVar('profile_fixture')
    token=scope.set('authorized-profile')
    turn,parent=turn_and_parent(tmp_path)
    owner=(object(),turn,parent)
    c0=_TURN.set(owner)
    try:
        policy=HostPolicy(object(),settings(tmp_path))
        ctx=policy.authorize_context(turn,parent)
        binding=dict(ctx,execution_profile_ref='inherit',environment_ref='test',goal='test')
        child=policy.resolve_native(binding)['scope_context']
        assert child.run(_TURN.get) is None
        assert child.run(scope.get)=='authorized-profile'
        assert _TURN.get() is owner
        assert policy.parents[(ctx['principal_ref'],ctx['scope_ref'])][3].run(_TURN.get) is owner
    finally:
        _TURN.reset(c0);scope.reset(token)


def test_list_tasks_scoped_readonly_discovery_and_structured_status_scope_mismatch(tmp_path, monkeypatch):
    _ensure_session_identity_stub(monkeypatch)
    import sqlite3
    from mimi_orchestration import register
    from mimi_orchestration.gateway import GatewayService
    from mimi_orchestration.runtime import Runtime
    from mimi_orchestration.schema import migrate
    from mimi_orchestration.store import Store

    registered = {}
    register(SimpleNamespace(register_tool=lambda **kw: registered.__setitem__(kw['name'], kw)))
    assert 'mimi_list_tasks' in registered
    list_schema = registered['mimi_list_tasks']['schema']
    assert list_schema['parameters'] == {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}
    assert 'get_tasks' in list_schema['description'] and 'todo_list' in list_schema['description']
    assert 'mimi_list_tasks' in registered['mimi_status']['schema']['description']

    conn = sqlite3.connect(':memory:', check_same_thread=False)
    migrate(conn)
    conn.commit()
    store = Store(conn)
    epoch = store.acquire_writer('test-w01')
    cfg = settings(tmp_path)
    policy = HostPolicy(SimpleNamespace(), cfg)
    runtime = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding)

    def make_turn(user_id, chat_id, session_id, msg_id):
        src = SimpleNamespace(platform=SimpleNamespace(value='api_server'), profile='default',
                              scope_id='tenant', chat_id=chat_id, user_id=user_id, thread_id=None,
                              profile_route_rejected=False)
        turn = SimpleNamespace(source=src, inbound_message_id=msg_id, session_id=session_id,
                               session_key=f'agent:main:api_server:{chat_id}',
                               user_config={'mimi_orchestration': cfg})
        return turn, SimpleNamespace(model='gpt-6-astra', session_cwd=str(tmp_path))

    turn_a1, agent_a1 = make_turn('user-a', 'chat-a', 'sess-a1', 'msg-1')
    turn_a2, agent_a2 = make_turn('user-a', 'chat-a', 'sess-a2', 'msg-2')
    turn_b1, agent_b1 = make_turn('user-b', 'chat-b', 'sess-b1', 'msg-b1')

    def node(key, goal):
        return {
            'node_key': key, 'goal': goal, 'context_refs': [],
            'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'OK'},
            'execution_profile_ref': 'inherit', 'environment_ref': 'test', 'resource_claims': {'test-slots': 1},
        }

    async def exercise():
        svc = GatewayService(runtime, policy, asyncio.get_running_loop(), accepting=True)
        plan_a = await svc.command('submit_plan', {
            'request_id': 'req-a', 'decision_revision': 1,
            'nodes': [node('alpha', 'Task A1'), node('beta', 'Task A2')], 'edges': [],
        }, turn_a1, agent_a1)
        plan_b = await svc.command('submit_plan', {
            'request_id': 'req-b', 'decision_revision': 1,
            'nodes': [node('secret', 'Scope B Secret')], 'edges': [],
        }, turn_b1, agent_b1)
        assert plan_a['outcome'] == 'ACCEPTED' and plan_b['outcome'] == 'ACCEPTED'
        tid_a1, tid_a2 = plan_a['refs']['alpha'], plan_a['refs']['beta']
        tid_b1 = plan_b['refs']['secret']

        ver_before = store.version
        # New session in Scope A discovers Scope A tasks only, read-only
        listed = await svc.command('list_tasks', {}, turn_a2, agent_a2)
        assert sorted(t['task_id'] for t in listed['task_tree']) == sorted([tid_a1, tid_a2])
        assert sorted(t['task_id'] for t in listed['tasks']) == sorted([tid_a1, tid_a2])
        assert listed['count'] == 2
        assert tid_b1 not in {t['task_id'] for t in listed['task_tree']}
        assert store.version == ver_before

        # mimi_status([]) preserves empty contract; extra args on list_tasks rejected
        assert await svc.command('status', {'task_ids': []}, turn_a2, agent_a2) == []
        extra_arg = await svc.command('list_tasks', {'scope_ref': 'forged'}, turn_a2, agent_a2)
        assert extra_arg['outcome'] == 'REJECTED' and extra_arg['waiting_reason'] == 'INVALID_ARGUMENTS'

        # Foreign-scope and unknown task_ids return identical structured REJECTED/SCOPE_MISMATCH
        foreign_res = await svc.command('status', {'task_ids': [tid_b1]}, turn_a2, agent_a2)
        unknown_res = await svc.command('status', {'task_ids': ['nonexistent-task-id']}, turn_a2, agent_a2)
        assert foreign_res['outcome'] == 'REJECTED' and foreign_res['waiting_reason'] == 'SCOPE_MISMATCH'
        assert foreign_res == unknown_res

    try:
        asyncio.run(exercise())
    finally:
        conn.close()
