"""V18 W03 tests: KB read-only lookup, 7x24 triggers, idle zero-token guard, dedup, and 2-round circuit breaker."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / 'core'), str(ROOT / 'deploy' / 'hermes')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.mimi_cli.mimi_maintenance_daemon import (
    DEFAULT_CADENCE_SECONDS,
    MaintenanceDaemon,
    MaintenanceSignal,
    TRIGGER_KINDS,
    compute_defect_fingerprint,
    make_store_maintenance_callbacks,
    query_kb_readonly,
)
from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import ResourceClaim
from engineering.parallel_control.store import Store


@pytest.mark.parametrize('cut', ['triage', 'register', 'ready', 'before_block', 'after_block', 'new_evidence'])
def test_store_recovery_after_process_exit(tmp_path, cut):
    repo_id = 'maintenance-recovery'
    principal = 'controller'
    state_root = tmp_path / 'store'
    paid_calls = tmp_path / 'model-calls'
    signal = MaintenanceSignal(
        trigger_kind='health_probe', source_id='probe', component='gateway',
        ok=False, defect_code='FAILED', evidence_hash='first', observed_at=1000,
    )
    updated_signal = replace(signal, evidence_hash='second')
    fp = compute_defect_fingerprint(signal)

    def open_daemon(crash_at=None):
        grant = Grant(grant_ref='controller-grant', principal_ref=principal, repo_id=repo_id,
                      actions=('register_task', 'transition'))
        auth = Authority(
            repos=(RepoBinding(repo_id=repo_id, root=tmp_path, resources=()),),
            principals=(PrincipalBinding(principal_ref=principal, role='C0', repo_id=repo_id,
                                         grant_ref=grant.grant_ref, controller_epoch=1),),
            grants=(grant,),
        )
        auth.bootstrap(principal, 1)
        store = Store(state_root, auth)
        dispatch = store.dispatch

        def crashable_dispatch(request, ctx):
            target = getattr(request.payload, 'state', None)
            if crash_at == 'before_block' and target == 'BLOCKED':
                os._exit(86)
            result = dispatch(request, ctx)
            assert result.status == 'ok', result
            if (
                (crash_at == 'register' and request.action == 'register_task')
                or (crash_at == 'ready' and target == 'READY')
                or (crash_at == 'after_block' and target == 'BLOCKED')
            ):
                os._exit(86)
            return result

        def triage(_signal, _kb):
            with paid_calls.open('a') as calls:
                calls.write('called\n')
            if crash_at == 'triage':
                os._exit(86)
            return {'tokens_used': 39, 'acceptance_refs': ['triage-proof']}

        store.dispatch = crashable_dispatch
        dispatch_fn, block_fn = make_store_maintenance_callbacks(
            store, auth, controller_principal=principal, repo_id=repo_id, base_sha='a' * 40,
        )
        return store, MaintenanceDaemon(dispatch_fn=dispatch_fn, on_block_fn=block_fn, llm_triage_fn=triage)

    pid = os.fork()
    if pid == 0:
        try:
            _, daemon = open_daemon(cut)
            daemon.run_cycle([signal], cycle_id='original')
            if cut == 'new_evidence':
                result = daemon.run_cycle([updated_signal], cycle_id='round-two')['results'][0]
                assert result['action'] == 'DEDUPLICATED'
                os._exit(86)
            daemon.run_cycle([signal], cycle_id='round-two')
        finally:
            os._exit(87)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 86

    store, daemon = open_daemon()
    try:
        assert daemon.next_due_timestamp('health_probe') == 1600
        assert daemon.run_cycle()['tokens_used'] == 0
        healthy = MaintenanceSignal(
            trigger_kind='health_probe', source_id='probe', component='gateway', ok=True, observed_at=1000,
        )
        assert daemon.run_cycle([healthy])['tokens_used'] == 0
        if cut == 'triage':
            result = daemon.run_cycle([signal], cycle_id='original')['results'][0]
            assert result['action'] == 'TRIAGE_RECONCILIATION_REQUIRED'
            assert not store.snapshot(repo_id).tasks
        else:
            if cut in ('register', 'ready'):
                replay = daemon.run_cycle([signal], cycle_id='original')['results'][0]
                assert replay['action'] == 'DEDUPLICATED'
                assert replay['rounds'] == 1
                task, = store.snapshot(repo_id).tasks
                assert task.state == 'READY'
                assert 'triage-proof' in task.spec.acceptance_refs

            if cut == 'new_evidence':
                replay = daemon.run_cycle([updated_signal], cycle_id='round-two')['results'][0]
                assert replay['action'] == 'DEDUPLICATED'
                assert replay['rounds'] == 2
                result = daemon.run_cycle([updated_signal], cycle_id='round-three')['results'][0]
                expected_rounds = 3
            else:
                result = daemon.run_cycle([signal], cycle_id='round-two')['results'][0]
                expected_rounds = 2
            assert result['rounds'] == expected_rounds
            assert result['status'] == 'BLOCKED'
            assert daemon.run_cycle([signal])['results'][0]['action'] == 'SKIPPED_BLOCKED'
            task, = store.snapshot(repo_id).tasks
            assert task.spec.task_id == f'MAINT-{fp[:12]}'
            assert task.state == 'BLOCKED'
            events = store.events(0, 100, repo_id=repo_id)
            requests = [event.payload_ref for event in events]
            assert requests == [
                f'maint-reg-{fp[:16]}', f'maint-ready-{fp[:16]}', f'maint-block-{fp[:16]}-r{expected_rounds}',
            ]
        assert paid_calls.read_text() == 'called\n'
        assert daemon.llm_invocation_count == daemon.total_tokens_used == 0
        assert result['tokens_used'] == 0
    finally:
        store.close()


def _load_bootstrap_kb():
    path = ROOT / 'docs' / 'plans' / '2026-11-28-t0-maintenance' / 'bootstrap_kb.py'
    spec = importlib.util.spec_from_file_location('v18_bootstrap_kb', path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class V18W03MaintenanceDaemonTests(unittest.TestCase):
    def test_kb_bootstrap_and_readonly_query_without_creating_second_ledger(self):
        bootstrap_kb = _load_bootstrap_kb()
        with tempfile.TemporaryDirectory(prefix='v18-kb-') as tmp:
            kb_path = Path(tmp) / 'maintenance.sqlite3'
            summary = bootstrap_kb.build(kb_path)
            self.assertEqual(summary['mode'], 'LOCATOR_INDEX')
            self.assertEqual(summary['records'], 771)
            self.assertEqual(summary['sources'], 1106)
            self.assertEqual(summary['links'], 1402)
            self.assertEqual(summary['regression_seeds'], 24)
            self.assertEqual(summary['risk_hypotheses'], 22)

            looked = query_kb_readonly(kb_path, component='mcp')
            self.assertEqual(looked['metadata']['import_mode'], 'LOCATOR_INDEX')
            self.assertTrue(len(looked['matching_risks']) >= 1)

    def test_idle_zero_token_guard_and_trigger_cadences(self):
        self.assertEqual(TRIGGER_KINDS, frozenset(('health_probe', 'upstream_delta', 'regression_check')))
        self.assertEqual(DEFAULT_CADENCE_SECONDS['health_probe'], 600)
        self.assertEqual(DEFAULT_CADENCE_SECONDS['upstream_delta'], 3600)
        self.assertEqual(DEFAULT_CADENCE_SECONDS['regression_check'], 86400)

        llm_calls = []
        dispatches = []
        daemon = MaintenanceDaemon(
            llm_triage_fn=lambda sig, ctx: llm_calls.append(sig) or {'tokens_used': 99},
            dispatch_fn=lambda sig, fp, tri: dispatches.append((sig, fp)) or 'T1',
        )

        # Empty cycle -> idle, zero tokens
        empty_res = daemon.run_cycle([])
        self.assertEqual(empty_res['status'], 'IDLE')
        self.assertFalse(empty_res['invoked_llm'])
        self.assertEqual(empty_res['tokens_used'], 0)

        # Healthy signals across all 3 deterministic triggers -> idle, zero tokens
        now = 1000.0
        self.assertEqual(daemon.due_triggers(now=now), ['health_probe', 'upstream_delta', 'regression_check'])
        ok_cycle = daemon.run_cycle([
            MaintenanceSignal(trigger_kind='health_probe', source_id='hp-1', component='gateway', ok=True, observed_at=now),
            MaintenanceSignal(trigger_kind='upstream_delta', source_id='up-1', component='hermes', ok=True, observed_at=now),
            MaintenanceSignal(trigger_kind='regression_check', source_id='reg-1', component='mimi_cli', ok=True, observed_at=now),
        ])
        self.assertEqual(ok_cycle['status'], 'IDLE')
        self.assertFalse(ok_cycle['invoked_llm'])
        self.assertEqual(ok_cycle['tokens_used'], 0)
        self.assertEqual(daemon.llm_invocation_count, 0)
        self.assertEqual(daemon.total_tokens_used, 0)
        self.assertEqual(llm_calls, [])
        self.assertEqual(dispatches, [])
        self.assertEqual(daemon.due_triggers(now=now + 600.0), ['health_probe'])
        self.assertEqual(daemon.due_triggers(now=now + 3600.0), ['health_probe', 'upstream_delta'])

    def test_fingerprint_dedup_and_two_round_same_cause_circuit_breaker_on_single_store(self):
        with tempfile.TemporaryDirectory(prefix='v18-maint-store-') as tmp:
            root = Path(tmp).resolve()
            state_root = root / 'state'
            state_root.mkdir(mode=0o700)
            principal = 't0:mimi:gpt-unified-e4'
            repo_id = 'mor765504-gif/assisthub'
            auth = Authority(
                repos=(RepoBinding(
                    repo_id=repo_id,
                    root=root,
                    resources=(ResourceClaim(resource_id='workspace-slots', mode='exclusive', scope=repo_id),),
                ),),
                principals=(PrincipalBinding(
                    principal_ref=principal, role='C0', repo_id=repo_id,
                    grant_ref='grant:t0', controller_epoch=4,
                ),),
                grants=(Grant(
                    grant_ref='grant:t0', principal_ref=principal, repo_id=repo_id,
                    actions=('register_task', 'transition'),
                ),),
            )
            auth.bootstrap(principal, 4)
            store = Store(state_root, auth)
            try:
                llm_calls = []
                dispatch_fn, block_fn = make_store_maintenance_callbacks(
                    store, auth, controller_principal=principal, repo_id=repo_id, base_sha='e252817c' + '0' * 32,
                )
                daemon = MaintenanceDaemon(
                    dispatch_fn=dispatch_fn,
                    on_block_fn=block_fn,
                    llm_triage_fn=lambda sig, ctx: llm_calls.append(sig.component) or {'tokens_used': 42},
                )

                sig1 = MaintenanceSignal(
                    trigger_kind='health_probe',
                    source_id='probe-a',
                    component='mcp/manager.py',
                    ok=False,
                    defect_code='H01_TRANSPORT_LEAK',
                    summary='tools/list fail leaves transport open',
                    evidence_hash='ev-hash-same',
                    observed_at=2000.0,
                )
                sig1_dup = MaintenanceSignal(
                    trigger_kind='health_probe',
                    source_id='probe-b',
                    component='mcp/manager.py',
                    ok=False,
                    defect_code='H01_TRANSPORT_LEAK',
                    summary='tools/list fail leaves transport open',
                    evidence_hash='ev-hash-same',
                    observed_at=2001.0,
                )

                # Cycle 1: two triggers with identical defect fingerprint -> 1 dispatch, 1 dedup, 1 LLM call
                c1 = daemon.run_cycle([sig1, sig1_dup], cycle_id='c-1')
                self.assertEqual(c1['dispatched_count'], 1)
                self.assertEqual(c1['deduplicated_count'], 1)
                self.assertEqual(len(llm_calls), 1)
                self.assertEqual(c1['tokens_used'], 42)
                fp = compute_defect_fingerprint(sig1)
                task_id = f'MAINT-{fp[:12]}'
                snap1 = store.snapshot(repo_id)
                self.assertEqual([t.spec.task_id for t in snap1.tasks], [task_id])
                self.assertEqual(snap1.tasks[0].state, 'READY')

                # Only the single state.sqlite3 exists (no second SQLite ledger created)
                self.assertEqual([p.name for p in state_root.glob('*.sqlite*')], ['state.sqlite3'])

                # Cycle 2: same cause with no new evidence -> trips 2-round circuit breaker to BLOCKED (0 LLM tokens)
                c2 = daemon.run_cycle([sig1], cycle_id='c-2')
                self.assertEqual(c2['blocked_count'], 1)
                self.assertFalse(c2['invoked_llm'])
                self.assertEqual(c2['tokens_used'], 0)
                self.assertEqual(c2['results'][0]['action'], 'CIRCUIT_BREAKER_BLOCKED')
                snap2 = store.snapshot(repo_id)
                self.assertEqual(snap2.tasks[0].state, 'BLOCKED')

                # Cycle 3: stays BLOCKED with zero LLM calls
                c3 = daemon.run_cycle([sig1], cycle_id='c-3')
                self.assertEqual(c3['results'][0]['action'], 'SKIPPED_BLOCKED')
                self.assertFalse(c3['invoked_llm'])
                self.assertEqual(len(llm_calls), 1)

                # Hydrating a fresh daemon from the single Store preserves dedup without spawning a second task
                daemon2 = MaintenanceDaemon(dispatch_fn=dispatch_fn, on_block_fn=block_fn)
                self.assertEqual(daemon2.hydrate_from_store(store, repo_id), 1)
                self.assertEqual(daemon2.get_defect(fp).status, 'BLOCKED')
            finally:
                store.close()

    def test_new_evidence_in_round_two_deduplicates_instead_of_blocking(self):
        dispatches = []
        daemon = MaintenanceDaemon(dispatch_fn=lambda sig, fp, tri: dispatches.append(fp) or 'T-NEW')
        s1 = MaintenanceSignal(
            trigger_kind='upstream_delta', source_id='up', component='gateway.py',
            ok=False, defect_code='H07_CORRUPT_RECEIPT', evidence_hash='ev-1',
        )
        s2 = MaintenanceSignal(
            trigger_kind='upstream_delta', source_id='up', component='gateway.py',
            ok=False, defect_code='H07_CORRUPT_RECEIPT', evidence_hash='ev-2',
        )
        r1 = daemon.run_cycle([s1], cycle_id='r1')
        r2 = daemon.run_cycle([s2], cycle_id='r2')
        self.assertEqual(r1['results'][0]['action'], 'DISPATCHED')
        self.assertEqual(r2['results'][0]['action'], 'DEDUPLICATED')
        self.assertEqual(len(dispatches), 1)

    def test_routine_features_evidence_bridge(self):
        with tempfile.TemporaryDirectory(prefix='v18-routine-maint-') as tmp:
            rf = RoutineFeatures(
                home=tmp,
                request=lambda *a, **k: {},
                bindings=[{'provider': 'hermes', 'job_id': 'health-job', 'principals': ['owner'], 'profile': 'default'}],
                producer_selector='producer',
            )
            payload_ok = json.dumps({'ok': True, 'component': 'mimi_host', 'summary': 'all healthy'})
            payload_bad = json.dumps({'ok': False, 'component': 'mimi_host', 'defect_code': 'PROBE_FAIL', 'summary': 'down'})
            ev_ok_sha = hashlib.sha256(payload_ok.encode()).hexdigest()
            ev_bad_sha = hashlib.sha256(payload_bad.encode()).hexdigest()

            def fake_reader(payload, identity):
                run_id = payload['run_id']
                if run_id == 'run-ok':
                    return {'job_id': 'health-job', 'run_id': run_id, 'sha256': ev_ok_sha, 'result': {'text': payload_ok}}
                return {'job_id': 'health-job', 'run_id': run_id, 'sha256': ev_bad_sha, 'result': {'text': payload_bad}}

            services = {
                'ui26.routine_identity': lambda sel: {'authenticated': True, 'principal': 'owner', 'profile': 'default'},
                'routines_guard': SimpleNamespace(read_authorized_result=fake_reader),
            }
            llm_calls = []
            daemon = MaintenanceDaemon(llm_triage_fn=lambda sig, ctx: llm_calls.append(sig) or {'tokens_used': 10})

            res_ok = daemon.handle_routine_evidence(rf, 'routine://hermes/health-job/run-ok', services=services, cycle_id='c-ok')
            self.assertEqual(res_ok['status'], 'IDLE')
            self.assertFalse(res_ok['invoked_llm'])
            self.assertEqual(len(llm_calls), 0)

            res_bad_1 = daemon.handle_routine_evidence(rf, 'routine://hermes/health-job/run-bad', services=services, cycle_id='c-bad-1')
            self.assertEqual(res_bad_1['dispatched_count'], 1)
            self.assertTrue(res_bad_1['invoked_llm'])

            res_bad_2 = daemon.handle_routine_evidence(rf, 'routine://hermes/health-job/run-bad', services=services, cycle_id='c-bad-2')
            self.assertEqual(res_bad_2['blocked_count'], 1)
            self.assertFalse(res_bad_2['invoked_llm'])
            self.assertEqual(len(llm_calls), 1)
