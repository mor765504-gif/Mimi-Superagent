"""P1 E2E verification for real multi-agent orchestration through mimi_orchestration."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[3]
PLUGINS_DIR = ROOT / 'deploy' / 'hermes' / 'plugins'
CORE_DIR = ROOT / 'core'
FRONTEND_DIR = ROOT / 'frontend'
for _p in (str(ROOT), str(PLUGINS_DIR), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from deploy.hermes.plugins.mimi_orchestration.t0_bridge import UnifiedT0SessionBridge
from deploy.mimi_cli.mimi_workshop import build as build_workshop
from engineering.parallel_control.store import Store as ControlStore
from engineering.parallel_control.t0_unified_controller import (
    T0UnifiedController,
    UNIFIED_CONTROLLER_MODEL,
    build_unified_authority,
)
import mimi_orchestration
from mimi_orchestration.console_projection import project_native_console
from mimi_orchestration.gateway import GatewayService, HostPolicy, gateway_turn
from mimi_orchestration.input_adapter import InputAdapter
from mimi_orchestration.native_executor import NativeExecutor, migration_sql as native_migration_sql
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate as migrate_orch
from mimi_orchestration.store import Store as OrchStore
from server.shared.profiles_host import ProfilesHost


class _RecordingBridge:
    """In-process native executor bridge recording every launch and stop boundary."""

    instance_id = 'e2e-host-1'

    def __init__(self):
        self.executor = None
        self.starts: list[tuple[str, dict, dict]] = []
        self.stops: list[str] = []
        self.start_events: dict[str, threading.Event] = {}
        self.lock = threading.Lock()

    def attach(self, executor):
        self.executor = executor

    def preflight(self, binding):
        return None

    def start(self, attempt_id, basis, native_ref, binding):
        with self.lock:
            self.starts.append((attempt_id, deepcopy(basis), deepcopy(binding)))
            ev = self.start_events.setdefault(attempt_id, threading.Event())
            ev.set()

    def stop(self, attempt_id):
        with self.lock:
            self.stops.append(attempt_id)
        return True

    async def reconcile(self, attempt_id, row):
        return None

    def snapshot(self, attempt_id):
        return {'attempt_id': attempt_id, 'bridge': 'recording'}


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


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Mimi E2E'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'e2e@example.invalid'], check=True)
    (repo / 'README.md').write_text('# E2E Repo\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', 'README.md'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'init'], check=True)


def _make_turn_and_parent(cwd: Path, config: dict, *, user_id='owner-e2e', chat_id='chat-e2e', ui26_turn_ref=None):
    source = SimpleNamespace(
        platform=SimpleNamespace(value='api_server'),
        profile='default',
        scope_id='tenant-e2e',
        chat_id=chat_id,
        user_id=user_id,
        thread_id=None,
        profile_route_rejected=False,
    )
    turn = SimpleNamespace(
        source=source,
        inbound_message_id='msg-e2e-1',
        session_id='sess-e2e-1',
        session_key=f'agent:default:api_server:{chat_id}',
        user_config=config,
        ui26_turn_ref=ui26_turn_ref,
    )
    parent = SimpleNamespace(model='gpt-6.2-sol', session_cwd=str(cwd))
    return turn, parent


def _wait_until(predicate, label: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError(f'Timed out waiting for: {label}')


def _register_tools() -> dict[str, dict]:
    tools: dict[str, dict] = {}
    mimi_orchestration.register(
        SimpleNamespace(register_tool=lambda **kw: tools.__setitem__(kw['name'], kw))
    )
    return tools


def test_e2e_multi_agent_dag_steer_stop_resume_collect_and_t0_projection(tmp_path, monkeypatch):
    _ensure_session_identity_stub(monkeypatch)

    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    orch_db_path = tmp_path / 'orchestration.sqlite3'
    core_db_path = tmp_path / 'core.db'
    blobs_dir = tmp_path / 'blobs'
    t0_state_dir = tmp_path / 't0_state'
    t0_state_dir.mkdir(mode=0o700)

    # Set up CoreStore + C1 profile route so NativeWorkshop and ui26_turn_ref work end-to-end.
    core_store = CoreStore(core_db_path, blobs_dir)
    scope = ('owner-e2e', 'default')
    identity = {'authenticated': True, 'principal': scope[0], 'profile': scope[1]}
    c1_port = object()
    profiles = ProfilesHost(
        SimpleNamespace(store=core_store),
        selectors={scope: 'e2e-selector'},
        identity_for=lambda _: identity,
        scopes={
            scope: {
                'bindings': {'mimi': 'default'},
                'config_revision': '1',
                'native_port': c1_port,
                'clients': {'default': object()},
                'issuer_id': 'e2e-core',
                'issuer_key': b'k' * 32,
            }
        },
    )
    c1 = profiles.services[scope]
    reserved = c1.reserve('mimi', 'create')
    marked = c1.mark_native_attempt(c1_port, reserved['route_id'], reserved['revision'])
    route = c1.complete_native(
        c1_port,
        NativeReadback(marked['route_id'], marked['attempt_id'], marked['native_sid'], 'default', 'created'),
        marked['revision'],
    )
    native_sid = route['native_sid']
    chat_path = f'/api/sessions/{native_sid}/chat'
    envelope = c1.issue_turn(c1_port, 'turn-e2e', native_sid, 'POST', chat_path, b'{}')
    admitted = c1.admit_turn(
        c1_port,
        envelope,
        native_sid=native_sid,
        hermes_profile='default',
        method='POST',
        path=chat_path,
        body=b'{}',
    )
    ui26_turn_ref = {'scope': list(scope), 'operation_id': admitted['operation_id']}

    # Configure mimi_orchestration HostPolicy + Runtime + NativeExecutor + InputAdapter + GatewayService.
    config = {
        'mimi_orchestration': {
            'enabled': True,
            'accepting': True,
            'execution_profiles': {
                'worker_a': {'source_profile': 'default'},
                'worker_b': {'source_profile': 'default'},
                'worker_c': {'source_profile': 'default'},
                'verifier': {'source_profile': 'default'},
            },
            'environments': {
                'work': {
                    'cwd': str(repo),
                    'environment_id': 'env:local:e2e',
                    'node_id': 'node:e2e-1',
                }
            },
            'resource_capacities': {'worker-slots': 4},
        },
        'delegation': {'max_concurrent_children': 4, 'max_iterations': 6, 'toolsets': ['terminal']},
    }

    conn = sqlite3.connect(str(orch_db_path), check_same_thread=False)
    migrate_orch(conn)
    for sql in native_migration_sql():
        conn.execute(sql)
    conn.commit()

    db_lock = threading.RLock()
    store = OrchStore(conn, lock=db_lock)
    writer_epoch = store.acquire_writer('e2e-gateway')

    runner = SimpleNamespace(
        _ui26_native_client=SimpleNamespace(
            call=lambda req_scope, op, **kw: c1.validate_operation(c1_port, kw['operation_id'])
        )
    )
    policy = HostPolicy(runner, config['mimi_orchestration'])

    loop = asyncio.new_event_loop()
    loop_ready = threading.Event()

    def _run_loop():
        asyncio.set_event_loop(loop)
        loop_ready.set()
        loop.run_forever()

    loop_thread = threading.Thread(target=_run_loop, daemon=True)
    loop_thread.start()
    assert loop_ready.wait(timeout=5)

    def _on_loop(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=10)

    bridge = _RecordingBridge()
    runtime = Runtime(
        store,
        None,
        writer_epoch=writer_epoch,
        resolve_binding=policy.resolve_binding,
        verifiers=policy.verifiers,
        notify=policy.notify,
        interval=0.02,
    )
    policy.runtime = runtime
    executor = NativeExecutor(conn, bridge, runtime.record_native_event, lock=db_lock)
    input_adapter = InputAdapter(loop, runtime, executor.event, executor.read_events)
    executor.input_adapter = input_adapter
    runtime.adapter = executor
    runtime._loop = loop

    service = GatewayService(runtime, policy, loop, accepting=True)
    runner._mimi_orchestration = service
    _on_loop(runtime.start())

    tools = _register_tools()
    for required_tool in (
        'mimi_submit_plan',
        'mimi_append_context',
        'mimi_stop_task',
        'mimi_resume_task',
        'mimi_status',
        'mimi_list_tasks',
    ):
        assert required_tool in tools

    turn, parent_agent = _make_turn_and_parent(repo, config, ui26_turn_ref=ui26_turn_ref)

    def call_tool(name: str, args: dict) -> dict:
        with gateway_turn(runner, turn, parent_agent):
            return json.loads(tools[name]['handler'](args))

    # Build UnifiedT0SessionBridge + T0UnifiedController + NativeWorkshop on shared ControlStore.
    unified_principal = 't0:mimi:gpt-unified-e1'
    t0_auth = build_unified_authority(
        repo_id='e2e-repo',
        repo_root=repo,
        unified_principal=unified_principal,
        unified_epoch=1,
    )
    t0_auth.bootstrap(unified_principal, 1)
    t0_store = ControlStore(t0_state_dir, t0_auth)

    def _fake_t0_runner(binding):
        return {
            'thread_id': 'th-t0-e2e',
            'usage': {'input_tokens': 120, 'output_tokens': 48},
            'last_message': json.dumps({
                'summary': 'Korea market entry research & verification plan registered',
                'tasks': [{
                    'task_id': 'E2E-T1',
                    'goal': 'Coordinate Korea research & verification summary',
                    'write_set': ['README.md'],
                    'acceptance_refs': ['T0-E2E'],
                    'verification_commands': ['python3 --version'],
                }],
            }),
        }

    with patch('engineering.parallel_control.t0_unified_controller.resolve_codex_cli', return_value=Path(sys.executable)):
        t0_ctrl = T0UnifiedController(
            state_root=t0_state_dir,
            repo_id='e2e-repo',
            repo_root=repo,
            authority=t0_auth,
            store=t0_store,
            controller_principal=unified_principal,
            cli_path=Path(sys.executable),
            runner_fn=_fake_t0_runner,
        )
        t0_bridge = UnifiedT0SessionBridge(t0_ctrl)
        workshop_opts, workshop_cleanup = build_workshop(
            core_host=SimpleNamespace(store=core_store),
            profile_host=profiles,
            native=runtime,
            scope=scope,
            workspace=repo,
            repo_id='e2e-repo',
            state_dir=tmp_path,
            execution_profiles=config['mimi_orchestration']['execution_profiles'],
            unified_controller=t0_ctrl,
            shared_store=t0_store,
        )
        workshop = workshop_opts['services']['workshop_control']

    try:
        # 1. Submit DAG: 3 parallel workers + 1 dependent verifier task
        nodes = [
            {
                'node_key': 'research_market',
                'goal': 'Research Korea market demand',
                'context_refs': [],
                'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'MARKET_OK'},
                'execution_profile_ref': 'worker_a',
                'environment_ref': 'work',
                'resource_claims': {'worker-slots': 1},
            },
            {
                'node_key': 'analyze_competitors',
                'goal': 'Analyze local competitors',
                'context_refs': [],
                'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'COMP_OK'},
                'execution_profile_ref': 'worker_b',
                'environment_ref': 'work',
                'resource_claims': {'worker-slots': 1},
            },
            {
                'node_key': 'research_policy',
                'goal': 'Audit Korea trade & tax policy',
                'context_refs': [],
                'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'POLICY_OK'},
                'execution_profile_ref': 'worker_c',
                'environment_ref': 'work',
                'resource_claims': {'worker-slots': 1},
            },
            {
                'node_key': 'verify_bundle',
                'goal': 'Cross-verify all three Korea research deliverables',
                'context_refs': [],
                'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'VERIFIED_ALL_OK'},
                'execution_profile_ref': 'verifier',
                'environment_ref': 'work',
                'resource_claims': {'worker-slots': 1},
            },
        ]
        edges = [
            {'upstream': 'research_market', 'downstream': 'verify_bundle', 'required_revision': 1, 'result_gate': 'result_verified'},
            {'upstream': 'analyze_competitors', 'downstream': 'verify_bundle', 'required_revision': 1, 'result_gate': 'result_verified'},
            {'upstream': 'research_policy', 'downstream': 'verify_bundle', 'required_revision': 1, 'result_gate': 'result_verified'},
        ]
        plan_res = call_tool('mimi_submit_plan', {
            'request_id': 'e2e-plan-1',
            'decision_revision': 1,
            'nodes': nodes,
            'edges': edges,
        })
        assert plan_res['outcome'] == 'ACCEPTED', plan_res
        assert plan_res['wake_owner_state'] == 'ACTIVE'
        refs = plan_res['refs']
        assert set(refs) == {'research_market', 'analyze_competitors', 'research_policy', 'verify_bundle'}

        # Idempotent replay of submit_plan creates zero duplicate tasks
        replay_plan = call_tool('mimi_submit_plan', {
            'request_id': 'e2e-plan-1',
            'decision_revision': 1,
            'nodes': nodes,
            'edges': edges,
        })
        assert replay_plan['outcome'] == 'REPLAYED'
        assert replay_plan['refs'] == refs
        assert len(store.all('tasks')) == 4

        # 2. Wait for 3 parallel workers to be dispatched while verifier stays in WAIT_DEPENDENCY
        _wait_until(lambda: len(bridge.starts) == 3, '3 parallel workers dispatched')
        tid_mkt = refs['research_market']
        tid_comp = refs['analyze_competitors']
        tid_pol = refs['research_policy']
        tid_ver = refs['verify_bundle']

        att_mkt = store.get('tasks', tid_mkt)['current_attempt']
        att_comp_1 = store.get('tasks', tid_comp)['current_attempt']
        att_pol = store.get('tasks', tid_pol)['current_attempt']
        assert all((att_mkt, att_comp_1, att_pol))
        assert store.get('tasks', tid_ver)['current_attempt'] is None
        assert store.get('tasks', tid_ver)['waiting_reason'] == 'WAIT_DEPENDENCY'

        for aid in (att_mkt, att_comp_1, att_pol):
            att = store.get('attempts', aid)
            executor.event(aid, 'execution_started', {'basis': att['basis'], 'summary': f'running:{aid[:8]}'})

        # Verify project_native_console mid-flight state
        snap_mid = runtime.console_snapshot()
        assert snap_mid['seat_occupancy']['occupied'] == 3
        assert snap_mid['seat_occupancy']['capacity'] == 4
        assert len(snap_mid['active_workers']) == 3
        assert len(snap_mid['locks']) == 3
        assert len(snap_mid['queues']) == 1
        assert snap_mid['queues'][0]['task_id'] == tid_ver
        assert snap_mid['queues'][0]['waiting_reason'] == 'WAIT_DEPENDENCY'

        # 3. mimi_append_context mid-run steer on research_policy + InputAdapter 4-stage proof
        steer_res = call_tool('mimi_append_context', {
            'request_id': 'e2e-steer-1',
            'task_id': tid_pol,
            'message_id': 'steer-policy-2026',
            'content_ref': 'context:include-2026-tariff-amendment',
        })
        assert steer_res['outcome'] == 'ACCEPTED', steer_res
        assert steer_res['revision'] == 1

        att_pol_row = store.get('attempts', att_pol)
        child_pol = SimpleNamespace(session_id='child-pol-sess')
        input_adapter.bind_child(child_pol, att_pol, att_pol_row['native_ref'], deepcopy(att_pol_row['basis']))

        _wait_until(
            lambda: any(e.get('kind') == 'input_queued' and e.get('attempt_id') == att_pol for e in store.all('events')),
            'mid-run steer input queued on research_policy',
        )
        assert input_adapter.consumption_stage(att_pol, 'steer-policy-2026')['stage'] == 'Routed'

        pol_msgs = []
        input_adapter.prepare_request(child_pol, pol_msgs)
        assert any('include-2026-tariff-amendment' in m.get('content', '') for m in pol_msgs)
        pol_trace = input_adapter.final_request(child_pol, {'messages': pol_msgs})
        assert not input_adapter.tool_allowed(child_pol)  # request_included alone is not Consumed
        input_adapter.observe_response(child_pol, pol_trace, {'ok': True})
        assert input_adapter.tool_allowed(child_pol)
        assert input_adapter.consumption_stage(att_pol, 'steer-policy-2026')['stage'] == 'Consumed'

        # 4. mimi_stop_task + mimi_resume_task on analyze_competitors
        stop_res = call_tool('mimi_stop_task', {
            'request_id': 'e2e-stop-comp-1',
            'task_id': tid_comp,
            'expected_generation': 1,
            'reason': 'pause_for_tariff_sync',
        })
        assert stop_res['outcome'] == 'ACCEPTED', stop_res
        _wait_until(lambda: att_comp_1 in bridge.stops, 'stop sent to analyze_competitors gen 1')
        assert set(bridge.stops) == {att_comp_1}  # other workers untouched

        _, _, console_stopping = project_native_console(
            tasks=store.all('tasks'),
            attempts=store.all('attempts'),
            events=store.all('events'),
            results=store.all('results'),
        )
        assert len(console_stopping['cancellations']) == 1
        assert console_stopping['cancellations'][0]['task_id'] == tid_comp
        assert console_stopping['cancellations'][0]['stop_requested'] is True
        assert console_stopping['cancellations'][0]['confirmed'] is False

        # Gen 1 attempt emits quiet -> task transitions to CANCELLED and lock releases
        executor.event(att_comp_1, 'execution_quiet', {})
        _wait_until(
            lambda: store.get('tasks', tid_comp)['disposition'] == 'CANCELLED'
            and store.get('attempts', att_comp_1)['quiet'] is True,
            'analyze_competitors gen 1 quiet and cancelled',
        )

        # Resume analyze_competitors -> creates generation 2 attempt (never resurrects attempt 1)
        resume_res = call_tool('mimi_resume_task', {
            'request_id': 'e2e-resume-comp-1',
            'task_id': tid_comp,
            'expected_revision': 1,
        })
        assert resume_res['outcome'] == 'ACCEPTED', resume_res
        _wait_until(lambda: len(bridge.starts) == 4, 'analyze_competitors gen 2 dispatched')
        comp_task = store.get('tasks', tid_comp)
        att_comp_2 = comp_task['current_attempt']
        assert comp_task['generation'] == 2
        assert att_comp_2 != att_comp_1
        executor.event(att_comp_2, 'execution_started', {'basis': store.get('attempts', att_comp_2)['basis']})

        # 5. Complete all 3 workers -> automatic dispatch of dependent verifier -> complete verifier
        for tid_w, aid_w, summary in (
            (tid_mkt, att_mkt, 'MARKET_OK'),
            (tid_comp, att_comp_2, 'COMP_OK'),
            (tid_pol, att_pol, 'POLICY_OK'),
        ):
            _on_loop(asyncio.sleep(0))  # ensure loop tick
            cur_basis = store.get('attempts', aid_w)['basis']
            if tid_w == tid_pol:
                pol_deliveries = [
                    d for d in store.all('deliveries')
                    if d.get('attempt_id') == aid_w and d.get('message_id') == 'steer-policy-2026'
                ]
                assert len(pol_deliveries) == 1
                assert pol_deliveries[0]['phase'] == 'STEP_OBSERVED'
            executor.event(aid_w, 'execution_finished', {
                'receipt_id': f'rcpt:{aid_w}',
                'result_ref': f'artifact:{tid_w}:v1',
                'basis': cur_basis,
                'receipt': {'results': [{'status': 'completed', 'summary': summary}]},
            })
            executor.event(aid_w, 'execution_quiet', {})

        _wait_until(lambda: len(bridge.starts) == 5, 'dependent verify_bundle automatically dispatched')
        ver_task = store.get('tasks', tid_ver)
        att_ver = ver_task['current_attempt']
        assert ver_task['generation'] == 1
        assert ver_task['waiting_reason'] is None
        ver_att = store.get('attempts', att_ver)
        assert set(ver_att['basis']['dependency_results']) == {tid_mkt, tid_comp, tid_pol}
        assert len(ver_att['basis']['required_input_ids']) == 3

        # Dependent verifier must consume its 3 upstream dependency inputs via InputAdapter
        # before execution_finished can be accepted against its basis.
        child_ver = SimpleNamespace(session_id='child-ver-sess')
        input_adapter.bind_child(child_ver, att_ver, ver_att['native_ref'], deepcopy(ver_att['basis']))
        ver_msgs = []
        input_adapter.prepare_request(child_ver, ver_msgs)
        assert len(ver_msgs) == 3
        ver_trace = input_adapter.final_request(child_ver, {'messages': ver_msgs})
        input_adapter.observe_response(child_ver, ver_trace, {'ok': True})
        assert input_adapter.tool_allowed(child_ver)

        executor.event(att_ver, 'execution_started', {'basis': ver_att['basis'], 'summary': 'verifying_3_workers'})
        executor.event(att_ver, 'execution_finished', {
            'receipt_id': f'rcpt:{att_ver}',
            'result_ref': f'artifact:{tid_ver}:v1',
            'basis': ver_att['basis'],
            'receipt': {'results': [{'status': 'completed', 'summary': 'VERIFIED_ALL_OK'}]},
        })
        executor.event(att_ver, 'execution_quiet', {})

        _wait_until(
            lambda: all(t['disposition'] == 'SATISFIED' for t in store.all('tasks'))
            and len(policy.delivered_notifications) >= 4,
            'all 4 tasks SATISFIED and HostPolicy notifications delivered',
        )

        # 6. Replay native finish event -> ZERO duplicate execution & ZERO duplicate results
        ver_finish_ev = next(
            e for e in store.all('events')
            if e.get('attempt_id') == att_ver and e.get('kind') == 'execution_finished'
        )
        runtime.record_native_event(deepcopy(ver_finish_ev))
        assert len(bridge.starts) == 5
        assert len(store.all('attempts')) == 5  # 3 workers + 1 resumed worker + 1 verifier
        assert len(store.all('results')) == 4

        # 7. NativeWorkshop result collection + project_tasks ('tasks') + project_native_console
        _wait_until(
            lambda: not any(
                a['state'] == 'INFLIGHT' or (a['state'] == 'PENDING' and a['due'] <= time.time())
                for a in store.all('actions')
            ),
            'pending runtime actions drained before snapshot/collect',
        )
        ws_snap = workshop.call('snapshot', {'repo_id': 'e2e-repo'}, identity)
        assert len(ws_snap['tasks']) == 4
        assert all(t['native_disposition'] == 'SATISFIED' for t in ws_snap['tasks'])
        assert ws_snap['runtime_console']['seat_occupancy']['occupied'] == 0
        assert ws_snap['runtime_console']['locks'] == []

        from server.shared.workshop_control import WorkshopError
        collected = None
        for _ in range(5):
            try:
                collected = workshop.call(
                    'workshop_redo.collect',
                    {
                        'repo_id': 'e2e-repo',
                        'task_id': tid_ver,
                        'attempt_id': att_ver,
                        'expected_version': ws_snap['revision'],
                        'request_key': 'e2e-collect-ver-1',
                    },
                    identity,
                )
                break
            except WorkshopError as exc:
                if exc.code != 'STALE_STATE':
                    raise
                ws_snap = workshop.call('snapshot', {'repo_id': 'e2e-repo'}, identity)
        assert collected is not None and collected['status'] == 'collected'
        assert collected['result']['summaries'] == ['VERIFIED_ALL_OK']
        assert collected['result']['verification'] == 'verified'
        assert collected['result']['receipt_id'] == f'rcpt:{att_ver}'
        # Idempotent collect replay returns identical receipt
        collected_replay = workshop.call(
            'workshop_redo.collect',
            {
                'repo_id': 'e2e-repo',
                'task_id': tid_ver,
                'attempt_id': att_ver,
                'expected_version': ws_snap['revision'],
                'request_key': 'e2e-collect-ver-1',
            },
            identity,
        )
        assert collected_replay == collected

        per_task, per_attempt, console_final = project_native_console(
            tasks=store.all('tasks'),
            attempts=store.all('attempts'),
            events=store.all('events'),
            results=store.all('results'),
            repo_id='e2e-repo',
            revision=ws_snap['revision'],
        )
        assert len(per_task) == 4
        assert len(per_attempt) == 5
        assert console_final['seat_occupancy']['occupied'] == 0
        assert console_final['active_workers'] == []
        assert console_final['locks'] == []
        assert all(node['goal_satisfied'] is True for node in console_final['task_tree'])

        # 8. T0 completion summary & UnifiedT0SessionBridge readback
        t0_goal = t0_bridge.submit_goal(request_id='t0-e2e-goal', goal='Summarize Korea research workflow')
        assert t0_goal['status'] == 'ACCEPTED'
        t0_status = t0_bridge.status()
        assert t0_status['ok'] is True
        assert t0_status['role'] == 'T0=C0=Mimi'
        assert t0_status['model'] == UNIFIED_CONTROLLER_MODEL
        t0_tasks = t0_bridge.list_tasks()
        assert t0_tasks['status'] == 'OK'
        assert t0_tasks['count'] == 1

        # Verify persisted receipt state & mimi_status / mimi_list_tasks readback
        listed = call_tool('mimi_list_tasks', {})
        assert listed['count'] == 4
        statuses = call_tool('mimi_status', {'task_ids': [tid_mkt, tid_comp, tid_pol, tid_ver]})
        assert len(statuses) == 4
        t0_completion_summary = {
            'controller': t0_status['role'],
            'total_tasks': len(statuses),
            'satisfied_tasks': sum(1 for t in statuses if t['disposition'] == 'SATISFIED'),
            'verified_receipts': {
                t['task_id']: t['results'][0]['receipt_id']
                for t in statuses
                if t['results'] and t['results'][0]['verified'] is True
            },
            'occupied_slots': console_final['seat_occupancy']['occupied'],
        }
        assert t0_completion_summary['total_tasks'] == 4
        assert t0_completion_summary['satisfied_tasks'] == 4
        assert len(t0_completion_summary['verified_receipts']) == 4
        assert t0_completion_summary['occupied_slots'] == 0

        # 9. Cold reopen of SQLite Store preserves persisted receipt state with zero relaunch
        _on_loop(service.close())
        conn.close()

        conn2 = sqlite3.connect(str(orch_db_path), check_same_thread=False)
        try:
            store2 = OrchStore(conn2, lock=threading.RLock())
            epoch2 = store2.acquire_writer('e2e-cold-reopen')
            policy2 = HostPolicy(runner, config['mimi_orchestration'])
            rt2 = Runtime(store2, None, writer_epoch=epoch2, resolve_binding=policy2.resolve_binding, verifiers=policy2.verifiers)
            svc2 = GatewayService(rt2, policy2, loop, accepting=True)
            runner._mimi_orchestration = svc2
            _on_loop(rt2.pump())
            assert len(bridge.starts) == 5  # zero duplicate execution on cold reopen!
            cold_statuses = call_tool('mimi_status', {'task_ids': [tid_mkt, tid_comp, tid_pol, tid_ver]})
            assert all(t['disposition'] == 'SATISFIED' and t['results'][0]['verified'] is True for t in cold_statuses)
        finally:
            conn2.close()
    finally:
        try:
            if not service.closed:
                _on_loop(service.close())
        except Exception:
            pass
        with patch('engineering.parallel_control.t0_unified_controller.resolve_codex_cli', return_value=Path(sys.executable)):
            workshop_cleanup()
        t0_store.close()
        core_store.close()
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=3)
        loop.close()


def test_e2e_multi_agent_duplicate_stop_and_stale_resume_fail_closed(tmp_path, monkeypatch):
    _ensure_session_identity_stub(monkeypatch)
    repo = tmp_path / 'repo'
    repo.mkdir()
    config = {
        'mimi_orchestration': {
            'enabled': True,
            'accepting': True,
            'execution_profiles': {'inherit': {'source_profile': 'default'}},
            'environments': {'work': {'cwd': str(repo)}},
            'resource_capacities': {'worker-slots': 2},
        },
        'delegation': {'max_concurrent_children': 2, 'max_iterations': 4, 'toolsets': ['terminal']},
    }
    conn = sqlite3.connect(':memory:', check_same_thread=False)
    migrate_orch(conn)
    for sql in native_migration_sql():
        conn.execute(sql)
    conn.commit()
    lock = threading.RLock()
    store = OrchStore(conn, lock=lock)
    epoch = store.acquire_writer('e2e-fail-closed')
    policy = HostPolicy(SimpleNamespace(), config['mimi_orchestration'])

    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run():
        asyncio.set_event_loop(loop)
        ready.set()
        loop.run_forever()

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    assert ready.wait(timeout=5)
    on_loop = lambda coro: asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=10)

    bridge = _RecordingBridge()
    rt = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding, verifiers=policy.verifiers, interval=0.02)
    ex = NativeExecutor(conn, bridge, rt.record_native_event, lock=lock)
    rt.adapter = ex
    svc = GatewayService(rt, policy, loop, accepting=True)
    runner = SimpleNamespace(_mimi_orchestration=svc)
    on_loop(rt.start())
    tools = _register_tools()
    turn_a, parent_a = _make_turn_and_parent(repo, config, user_id='user-a', chat_id='chat-a')
    turn_b, parent_b = _make_turn_and_parent(repo, config, user_id='user-b', chat_id='chat-b')

    def call_as(t, p, name, args):
        with gateway_turn(runner, t, p):
            return json.loads(tools[name]['handler'](args))

    try:
        plan = call_as(turn_a, parent_a, 'mimi_submit_plan', {
            'request_id': 'fc-plan',
            'decision_revision': 1,
            'nodes': [{
                'node_key': 'solo',
                'goal': 'Run solo check',
                'context_refs': [],
                'result_rule': {'kind': 'native_check', 'name': 'native_summary_equals', 'expected': 'OK'},
                'execution_profile_ref': 'inherit',
                'environment_ref': 'work',
                'resource_claims': {'worker-slots': 1},
            }],
            'edges': [],
        })
        tid = plan['refs']['solo']
        _wait_until(
            lambda: (
                (t := store.get('tasks', tid)) is not None
                and t.get('current_attempt') is not None
                and (a := store.get('attempts', t['current_attempt'])) is not None
                and a.get('native_ref') is not None
                and a.get('phase') in ('BOUND', 'RUNNING')
            ),
            'solo worker bound with native_ref',
        )

        # Wrong generation stop -> CONFLICT
        bad_stop = call_as(turn_a, parent_a, 'mimi_stop_task', {
            'request_id': 'bad-stop',
            'task_id': tid,
            'expected_generation': 9,
            'reason': 'stale_gen',
        })
        assert bad_stop['outcome'] == 'CONFLICT'
        assert bridge.stops == []

        # Foreign scope steer -> REJECTED / SCOPE_MISMATCH
        foreign = call_as(turn_b, parent_b, 'mimi_append_context', {
            'request_id': 'foreign-steer',
            'task_id': tid,
            'message_id': 'm-foreign',
            'content_ref': 'context:forbidden',
        })
        assert foreign['outcome'] == 'REJECTED'
        assert foreign['waiting_reason'] == 'SCOPE_MISMATCH'

        # Stop generation 1, then resume BEFORE execution_quiet -> must wait for quiet, not duplicate launch
        ok_stop = call_as(turn_a, parent_a, 'mimi_stop_task', {
            'request_id': 'ok-stop',
            'task_id': tid,
            'expected_generation': 1,
            'reason': 'pause',
        })
        assert ok_stop['outcome'] == 'ACCEPTED'
        solo_att_id = store.get('tasks', tid)['current_attempt']
        _wait_until(
            lambda: solo_att_id in bridge.stops,
            f'stop requested (errors={rt._loop_errors}, actions={store.all("actions")})',
            timeout=3.0,
        )
        assert set(bridge.stops) == {solo_att_id}
        early_resume = call_as(turn_a, parent_a, 'mimi_resume_task', {
            'request_id': 'early-resume',
            'task_id': tid,
            'expected_revision': 1,
        })
        assert early_resume['outcome'] == 'ACCEPTED'
        time.sleep(0.08)
        assert len(bridge.starts) == 1  # cannot launch gen 2 before gen 1 quiet!
    finally:
        on_loop(svc.close())
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        th.join(timeout=3)
        loop.close()
        conn.close()
