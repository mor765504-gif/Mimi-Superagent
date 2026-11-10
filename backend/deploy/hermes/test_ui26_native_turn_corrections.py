"""Independent owned fixtures for internal evidence and loop/authority separation."""
import asyncio, os, sqlite3, sys, tempfile, threading, time
from pathlib import Path
from types import SimpleNamespace
import pytest
ROOT=os.environ.get('C3_NATIVE_ROOT')
pytestmark=pytest.mark.skipif(not ROOT,reason='explicit isolated native source required')
if ROOT:sys.path[:0]=[ROOT,str(Path(__file__).parent/'plugins'),str(Path(__file__).parent)]

@pytest.mark.asyncio
async def test_revoked_internal_ticket_quiet_capacity_and_nonblocking_release():
    from assisthub_core.store import Store as CoreStore
    from assisthub_core.ui26_profiles import ProfilesService,NativeReadback
    from assisthub_core.ui26_native_turn_transport import NativeTurnServer,NativeTurnClient
    from mimi_orchestration.schema import migrate
    from mimi_orchestration.store import Store
    from mimi_orchestration.runtime import Runtime
    from mimi_orchestration.native_executor import NativeExecutor,migration_sql
    from mimi_orchestration.native_bridge import HermesNativeBridge,_Ticket
    with tempfile.TemporaryDirectory(prefix='c3-quiet-',dir='/tmp') as directory:
        base=Path(directory).resolve();base.chmod(0o700)
        core=CoreStore(base/'core',base/'blobs');port=object()
        svc=ProfilesService(core,principal='fixture',core_profile='default',bindings={'mimi':'default'},config_revision='v1',native_port=port,issuer_id='fixture',issuer_key=b'x'*32)
        route=svc.reserve('mimi','create');a=svc.mark_native_attempt(port,route['route_id'],route['revision'])
        route=svc.complete_native(port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
        sid=route['native_sid'];path='/api/sessions/'+sid+'/chat';body=b'{}'
        envelope=svc.issue_turn(port,'turn',sid,'POST',path,body)
        d=svc.admit_turn(port,envelope,sid,'default','POST',path,body)
        ref={'scope':['fixture','default'],'operation_id':d['operation_id']}
        server=await NativeTurnServer(core,{('fixture','default'):(svc,port)},path=base/'s',gateway_uid=os.getuid()).start()
        client=NativeTurnClient(path=base/'s',core_uid=os.getuid())
        runner=SimpleNamespace(_ui26_native_client=client)
        conn=sqlite3.connect(base/'native');migrate(conn)
        for sql in migration_sql():conn.execute(sql)
        conn.commit();store=Store(conn);epoch=store.acquire_writer('fixture')
        class Policy:
            def __init__(self):self.runner=runner
            def resolve(self,task):return {'resource_capacities':{'cpu':1},'ui26_turn_ref':task.get('ui26_turn_ref')}
        policy=Policy();outward=[]
        bridge=HermesNativeBridge(asyncio.get_running_loop(),lambda binding:{'parent_agent':object(),'goal':'fixture','credentials_cfg':{'model':'fixture'},'max_async_children':1,'session_key':'fixture','origin_ui_session_id':sid,'origin_session_id':sid})
        async def notify(data):outward.append(data)
        runtime=Runtime(store,None,writer_epoch=epoch,resolve_binding=policy.resolve,notify=notify)
        executor=NativeExecutor(conn,bridge,runtime.record_native_event);runtime.adapter=executor
        def started(attempt,basis,binding,native_ref):
            bridge.tickets[attempt]=_Ticket(bridge,attempt,basis,native_ref,{'ui26_runner':runner,'ui26_turn_ref':binding.get('ui26_turn_ref')})
        bridge.start=started  # only external launch is fake; Ticket/run/receipts/Runtime are real
        ctx={'principal_ref':'fixture','scope_ref':'scope','origin_event_id':'event','writer_epoch':epoch,'ui26_turn_ref':ref}
        def node(key):return dict(node_key=key,goal=key,context_refs=[],result_rule={'kind':'native_check','name':'fixture'},execution_profile_ref='fixture',environment_ref='fixture',resource_claims={'cpu':1})
        try:
            first=runtime.submit_plan(ctx,'first',1,[node('first')],[])['refs']['first']
            second_ctx=dict(ctx,ui26_turn_ref=None,origin_event_id='unsigned-legacy')
            second=runtime.submit_plan(second_ctx,'second',1,[node('second')],[])['refs']['second']
            await runtime.pump()
            attempt=store.get('attempts',store.get('tasks',first)['current_attempt']);ticket=bridge.tickets[attempt['attempt_id']]
            child=SimpleNamespace(session_id='child',_subagent_id='fixture',_mimi_native_cleaned=False,_mimi_native_closed=False)
            ticket.track_child(child)
            result={'results':[{'status':'completed','summary':'ORIGINAL_INTERNAL'}]}
            def native(unit,**kwargs):
                svc.revoke(port,route['route_id'],route['revision'])
                return result
            assert await asyncio.to_thread(ticket.run,object(),native)==result
            row=executor._row(attempt['attempt_id'])
            for _ in range(2):await bridge.reconcile(attempt['attempt_id'],row)
            assert not ticket.quiet and ticket.result==result
            assert store.get('tasks',second)['current_attempt'] is None
            child._mimi_native_cleaned=child._mimi_native_closed=True
            await bridge.reconcile(attempt['attempt_id'],row)
            assert store.get('attempts',attempt['attempt_id'])['quiet'] is True
            events=executor.read_events(attempt['attempt_id'])
            assert any(e['kind']=='execution_finished' and e['receipt']==result for e in events)
            await runtime.pump()
            assert store.get('tasks',second)['current_attempt'] is not None
            assert outward==[]
            # Deterministic barrier: control tick progresses while only the required
            # authority RPC is blocked in a worker; native SQLite stays on this loop.
            entered,release=threading.Event(),threading.Event();original=client.call
            def delayed(*args,**kwargs):entered.set();release.wait(2);return original(*args,**kwargs)
            client.call=delayed
            action={'kind':'notify','payload':{'task_id':first},'action_id':'blocked-notification'}
            pending=asyncio.create_task(runtime._execute(action))
            assert await asyncio.to_thread(entered.wait,1)
            tick=[];asyncio.get_running_loop().call_soon(tick.append,'control')
            await asyncio.sleep(0);assert tick==['control'] and not pending.done()
            release.set()
            with pytest.raises(Exception):await pending
            await server.close()
            with pytest.raises(Exception):await runtime._execute(action)
            assert outward==[]
        finally:
            await server.close();conn.close();core.close()


def test_missing_or_invalid_profile_cwd_never_uses_process_cwd():
    from tools.terminal_scope import set_terminal_scope,reset_terminal_scope
    from ui26_native_turn import configured_cwd,factory_kwargs
    from mimi_orchestration.gateway import HostPolicy
    scope=set_terminal_scope({'TERMINAL_CWD':''})
    try:
        assert configured_cwd({}) is None
        assert configured_cwd({'terminal':{'cwd':'/absent-c3-profile-cwd'}}) is None
        assert configured_cwd({'terminal':{'cwd':'.'}}) is None
        turn=SimpleNamespace(source=SimpleNamespace(profile='default'),user_config={})
        parent=SimpleNamespace(session_cwd=None)
        settings={'execution_profiles':{'fixture':{'source_profile':'default'}},'environments':{'fixture':{'cwd':os.getcwd()}}}
        policy=HostPolicy(object(),{})
        policy.parents[('fixture','scope')]=(turn,parent,settings,None)
        task={'principal_ref':'fixture','scope_ref':'scope','execution_profile_ref':'fixture','environment_ref':'fixture',
            'ui26_turn_ref':{'scope':['fixture','default'],'operation_id':'host-only-fixture'}}
        assert policy._resolve(task)==(None,'WAIT_ENVIRONMENT')
        trusted=SimpleNamespace(cwd=None,source=SimpleNamespace(user_id='owner',chat_id='route'))
        assert factory_kwargs(trusted)['cwd'] is None
    finally:reset_terminal_scope(scope)


@pytest.mark.asyncio
async def test_writer_takeover_during_authority_wait_prevents_adapter_start():
    import importlib.util
    path=Path(__file__).parent/'plugins/mimi_orchestration/tests/test_runtime.py'
    spec=importlib.util.spec_from_file_location('c3_runtime_fixture',path);fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
    runtime,native,store,ctx=fixture.setup()
    fixture.submit(runtime,ctx,[fixture.node('barrier')])
    entered,release=asyncio.Event(),asyncio.Event()
    async def delayed_authority(task):entered.set();await release.wait()
    runtime._validate_ui26=delayed_authority
    pending=asyncio.create_task(runtime.pump())
    await asyncio.wait_for(entered.wait(),1)
    store.acquire_writer('deterministic-successor')
    release.set()
    from mimi_orchestration.contracts import ContractError
    with pytest.raises(ContractError,match='STALE_WRITER'):await pending
    assert native.started==[]
