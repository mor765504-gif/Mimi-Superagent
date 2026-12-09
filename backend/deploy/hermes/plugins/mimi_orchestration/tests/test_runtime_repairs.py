"""R1/R2 regression assertions, also runnable against an isolated installed plugin."""
import asyncio
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(sys.argv[1]) if __name__ == '__main__' else Path(__file__).resolve().parents[2]))
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.gateway import GatewayService
from mimi_orchestration.execution_port import ProcessProfile
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.native_executor import NativeExecutor
from mimi_orchestration.executor_router import ExecutorRouter


def node(key, **extra):
    return dict(node_key=key, goal='echo', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='echo', environment_ref='test',
                resource_claims={'cpu': 1}, **extra)


def setup(path=':memory:', input_mode='goal'):
    db = sqlite3.connect(path)
    migrate(db)
    db.commit()
    store = Store(db)
    epoch = store.acquire_writer('repair-test')
    profile = ProcessProfile('echo', 'tool_exec',
        (sys.executable, '-I', '-c', 'import sys;print(sys.stdin.read())'),
        str(Path.cwd()), {}, 2, 4096, input_mode=input_mode)
    runtime = Runtime(store, None, writer_epoch=epoch,
        resolve_binding=lambda t: dict(profile.descriptor(), resource_capacities={'cpu': 1}),
        verifiers={'check': lambda t, e: True}, interval=.001)
    bridge = ProcessBridge(asyncio.get_running_loop(), {'echo': profile}, lambda *_: True, interval=.001)
    port = NativeExecutor(db, bridge, runtime.record_native_event, input_adapter=bridge)
    runtime.adapter = ExecutorRouter(store, None, port)
    ctx = dict(principal_ref='test', scope_ref='test', origin_event_id='test', writer_epoch=epoch)
    return db, store, runtime, bridge, ctx


async def pump(runtime, count=40):
    for _ in range(count):
        await runtime.pump()
        await asyncio.sleep(.005)


async def priority_case(path):
    db, store, runtime, bridge, ctx = setup(path)
    class Host:
        def authorize_context(self, *args):
            return ctx
    gateway = GatewayService(runtime, Host(), asyncio.get_running_loop())
    for index, value in enumerate(['urgent', True, False, 1.0, None, [], {}]):
        reply = await gateway.command('submit_plan', dict(request_id=f'bad-{index}',
            decision_revision=1, nodes=[node('bad', priority=value)], edges=[]), None, None)
        assert reply['outcome'] == 'REJECTED', reply
        assert reply['waiting_reason'] == 'PRIORITY_INVALID'
    assert not store.all('tasks') and not store.all('decisions')
    ids = runtime.submit_plan(ctx, 'old', 1, [node('old')], [])['refs']
    with store.atomic(ctx['writer_epoch']):
        task = store.get('tasks', ids['old'])
        task['priority'] = 'urgent'
        store.put('tasks', task['task_id'], task)
    await bridge.close()
    db.close()
    # Actual close/reopen of durable poisoned state, with a fresh writer.
    db, store, runtime, bridge, ctx = setup(path)
    good = runtime.submit_plan(ctx, 'good', 1, [node('good', priority=-3)], [])['refs']['good']
    await runtime.start()
    await asyncio.sleep(.3)
    assert not runtime._runner.done()
    assert store.get('tasks', ids['old'])['repair_needed']['kind'] == 'invalid_priority'
    assert store.get('tasks', ids['old'])['priority'] == 'urgent'
    assert store.get('tasks', ids['old'])['current_attempt'] is None
    assert store.get('tasks', good)['disposition'] == 'SATISFIED'
    assert len(bridge.tickets) == 1
    await runtime.close()
    await bridge.close()
    db.close()


async def inputs_case(input_mode):
    db, store, runtime, bridge, ctx = setup(input_mode=input_mode)
    bad = node('bad')
    bad['context_refs'] = ['artifact:ref'] if input_mode == 'goal' else []
    ids = runtime.submit_plan(ctx, 'plan', 1, [bad, node('context'), node('good')], [])['refs']
    assert runtime.append_context(ctx, 'context', ids['context'], 'm', 'artifact:context')['outcome'] == 'ACCEPTED'
    if input_mode == 'json':
        assert runtime.append_context(ctx, 'bad', ids['bad'], 'm', 'artifact:context')['outcome'] == 'ACCEPTED'
    await pump(runtime)
    for key in ('bad', 'context'):
        task = store.get('tasks', ids[key])
        assert task['current_attempt'] is None and task['waiting_reason'] == 'WAIT_CAPABILITY'
    assert store.get('tasks', ids['good'])['disposition'] == 'SATISFIED'
    assert len(bridge.tickets) == 1
    assert db.execute('select count(*) from mimi_native_bindings').fetchone()[0] == 1
    if input_mode == 'json':
        json_node = node('json-context')
        json_node['context_refs'] = ['artifact:supported']
        json_id = runtime.submit_plan(ctx, 'json-context', 1, [json_node], [])['refs']['json-context']
        await pump(runtime)
        assert store.get('tasks', json_id)['disposition'] == 'SATISFIED'
    # Required amendments retain the original rejection contract.
    amended = runtime.submit_plan(ctx, 'amended', 1, [node('amended')], [])['refs']['amended']
    runtime.amend_task(ctx, 'amend', amended, 1, 'amendment', {'goal': 'new'})
    await pump(runtime, 3)
    assert store.get('tasks', amended)['repair_needed']['kind'] == 'executor_required_input_unsupported'
    assert store.get('tasks', amended)['current_attempt'] is None
    downstream = runtime.submit_plan(ctx, 'dependency', 1, [node('downstream')],
        [dict(upstream=ids['good'], downstream='downstream', required_revision=1)])['refs']['downstream']
    await pump(runtime, 3)
    task = store.get('tasks', downstream)
    assert task['current_attempt'] is None
    assert task['repair_needed']['kind'] == 'executor_required_input_unsupported'
    await bridge.close()
    db.close()


async def legacy_case(path, unknown=False, invalid_priority=False, waiting_binding=False):
    db, store, runtime, bridge, ctx = setup(path)
    ids = runtime.submit_plan(ctx, 'legacy', 1, [node('old'), node('good')], [])['refs']
    # Build the exact pre-fix durable reservation then add its unsupported context.
    with store.atomic(ctx['writer_epoch']):
        runtime._advance()
        task = store.get('tasks', ids['old'])
        attempt_id = task['current_attempt']
        if invalid_priority:
            task['priority'] = 'urgent'
            store.put('tasks', task['task_id'], task)
    runtime.append_context(ctx, 'context', ids['old'], 'm', 'artifact:context')
    with store.atomic(ctx['writer_epoch']):
        attempt = store.get('attempts', attempt_id)
        attempt['execution_binding']['recovery_context']['inputs'] = store.all('inputs')
        store.put('attempts', attempt_id, attempt)
        start = next(a for a in store.all('actions') if a['kind'] == 'start')
        start.update(state='DONE', last_status='WAIT_CAPABILITY')
        store.put('actions', start['action_id'], start)
    await bridge.close()
    db.close()
    db, store, runtime, bridge, ctx = setup(path)
    if unknown or waiting_binding:
        # Durable BOUND without this bridge's live handle must remain unknown.
        binding = store.get('attempts', attempt_id)['execution_binding']
        import json
        with db:
            db.execute('insert into mimi_native_bindings values (?,?,?,?,?,?,?)',
                (attempt_id, json.dumps(dict(basis=attempt['basis'], execution_binding=binding)),
                 json.dumps(dict(backend_kind='process', execution_id='old', instance_id='cold')),
                 'BOUND' if unknown else 'WAIT_CAPABILITY', None, None, None))
    await pump(runtime)
    old = store.get('attempts', attempt_id)
    assert store.get('tasks', ids['old'])['current_attempt'] == attempt_id
    assert store.get('tasks', ids['old'])['generation'] == 1
    assert old['quiet'] is (not unknown)
    assert len(store.all('attempts')) == (1 if unknown else 2)
    if unknown:
        assert not bridge.tickets
        assert store.get('tasks', ids['good'])['waiting_reason'] == 'WAIT_RESOURCE'
    else:
        assert old['no_start_evidence'] == ('native:binding:' if waiting_binding else 'native:no-binding:') + attempt_id
        assert store.get('tasks', ids['good'])['disposition'] == 'SATISFIED'
        assert len(bridge.tickets) == 1
        start = store.get('actions', start['action_id'])
        assert start['state'] == 'DONE' and start['last_status'] == 'NOT_STARTED'
    await bridge.close()
    db.close()


def test_priority_durable_fence_and_background_progress(tmp_path):
    asyncio.run(priority_case(tmp_path / 'priority.db'))


def test_process_input_preflight_and_real_echo():
    for mode in ('goal', 'json'):
        asyncio.run(inputs_case(mode))


def test_legacy_reservation_and_cold_unknown(tmp_path):
    asyncio.run(legacy_case(tmp_path / 'legacy.db'))
    asyncio.run(legacy_case(tmp_path / 'unknown.db', unknown=True))
    asyncio.run(legacy_case(tmp_path / 'priority-reserved.db', invalid_priority=True))
    asyncio.run(legacy_case(tmp_path / 'waiting.db', waiting_binding=True))


def test_installed_runtime_repairs(tmp_path):
    package = tmp_path / 'plugins/mimi_orchestration'
    shutil.copytree(Path(__file__).resolve().parents[1], package,
                    ignore=shutil.ignore_patterns('tests', '__pycache__', '*.pyc'))
    result = subprocess.run([sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve()), str(package.parent)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'installed R1/R2 PASS' in result.stdout


if __name__ == '__main__':
    import tempfile
    import mimi_orchestration.runtime as module
    assert Path(module.__file__).resolve().parent == Path(sys.argv[1]).resolve() / 'mimi_orchestration'
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        test_priority_durable_fence_and_background_progress(root)
        test_process_input_preflight_and_real_echo()
        test_legacy_reservation_and_cold_unknown(root)
    print('installed R1/R2 PASS')
