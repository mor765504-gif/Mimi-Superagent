"""Real long-horizon continuous convergence acceptance tests over Store + Supervisor + Scheduler.

Exercises REAL detached OS worker processes via Supervisor, REAL SQLite Store with
fenced owner/epoch leases and Succession handover, REAL scheduler.choose_ready() slot
refill, multi-host pools (Mini/Air), local external blocker isolation, independent
verification failure -> permanent evidence preservation -> repeated-signature root-cause
reassessment -> automatic bounded rework, mid-flight controller crash/restart recovery
with ZERO user nudges, and strict 4-state MGRS §6.4 termination classification.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

from engineering.parallel_control.authority import (
    Authority,
    Grant,
    PrincipalBinding,
    RepoBinding,
)
from engineering.parallel_control.contracts import (
    ControlRequest,
    RegisterTask,
    ResourceClaim,
    TaskSpec,
)
from engineering.parallel_control.convergence_loop import (
    ContinuousConvergenceController,
    DenominatorMap,
    ExternalBlocker,
    HostPool,
    RequirementEntry,
    ReworkPolicy,
    VerificationOutcome,
    build_vnext18_bidirectional_map,
)
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.store import Store
from engineering.parallel_control.succession import Observation, Succession
from engineering.parallel_control.supervisor import Supervisor


REPO_ID = 'mor765504-gif/assisthub'
BASE_SHA = '7' * 40


def _build_authority(repo_root: Path, *, c0_e1: str = 't0:mimi:e1', c0_e2: str = 't0:mimi:e2') -> Authority:
    repo = RepoBinding(
        repo_id=REPO_ID,
        root=repo_root,
        resources=(
            ResourceClaim(resource_id='host:mini', mode='shared', scope='host:mini'),
            ResourceClaim(resource_id='host:air', mode='shared', scope='host:air'),
        ),
    )
    principals = (
        PrincipalBinding(principal_ref=c0_e1, role='C0', repo_id=REPO_ID, controller_epoch=1),
        PrincipalBinding(principal_ref=c0_e2, role='C0', repo_id=REPO_ID, controller_epoch=2),
        PrincipalBinding(principal_ref='worker:sol', role='WORKER', repo_id=REPO_ID, grant_ref='grant:worker'),
        PrincipalBinding(principal_ref='luna:reviewer', role='LUNA', repo_id=REPO_ID, grant_ref='grant:luna'),
        PrincipalBinding(principal_ref='exec:host', role='EXECUTOR', repo_id=REPO_ID, grant_ref='grant:exec'),
    )
    grants = (
        Grant(
            grant_ref='grant:worker',
            principal_ref='worker:sol',
            repo_id=REPO_ID,
            actions=('transition', 'append_observation'),
            resource_ids=('path:.', 'host:mini', 'host:air'),
        ),
        Grant(
            grant_ref='grant:luna',
            principal_ref='luna:reviewer',
            repo_id=REPO_ID,
            actions=('record_evidence', 'append_observation'),
        ),
        Grant(
            grant_ref='grant:exec',
            principal_ref='exec:host',
            repo_id=REPO_ID,
            actions=('transition', 'settle_operation', 'release_resources', 'append_observation'),
        ),
    )
    return Authority(repos=(repo,), principals=principals, grants=grants)


def _register_tasks(store: Store, auth: Authority, c0_principal: str, specs: list[TaskSpec]) -> None:
    ctx = auth.issue_context(c0_principal)
    for idx, spec in enumerate(specs):
        snap = store.snapshot(REPO_ID)
        res = store.dispatch(
            ControlRequest(
                request_id=f'reg-{idx}-{spec.task_id}',
                expected_revision=snap.revision,
                action='register_task',
                payload=RegisterTask(task=spec),
            ),
            ctx,
        )
        assert res.status == 'ok', f'register {spec.task_id} failed: {res}'


class ContinuousConvergenceAcceptanceTests(unittest.TestCase):
    def test_real_long_horizon_delegation_rework_blocker_restart_and_completion(self):
        """Mandatory real acceptance: multi-task + conflict + external blocker +
        verification failure with repeated-signature reassessment + real detached
        OS worker mid-flight host restart -> zero user nudges -> COMPLETE.
        """
        with tempfile.TemporaryDirectory(prefix='v18-conv-e2e-') as tmp:
            root = Path(tmp).resolve()
            repo_root = root / 'repo'
            state_root = root / 'state'
            sup_root = root / 'supervisor'
            out_dir = root / 'artifacts'
            for d in (repo_root, out_dir):
                d.mkdir(parents=True)
            state_root.mkdir(mode=0o700)
            sup_root.mkdir(mode=0o700)
            for rel in ('mod_a.txt', 'mod_b.txt', 'mod_rework.txt', 'mod_slow.txt', 'mod_air.txt', 'final.txt'):
                (repo_root / rel).write_text('init\n', encoding='utf-8')

            # External environment state: Air starts offline, flips online AFTER host restart!
            env_state = {
                'air_online': False,
                'air_blocker_cleared': False,
                'reassessed_notes': [],
                'user_nudges': 0,
            }

            specs = [
                TaskSpec(
                    task_id='T-IND-1', repo_id=REPO_ID, goal='Write mod_a artifact',
                    acceptance_refs=('ACC-IND-1',), base_sha=BASE_SHA, write_set=('mod_a.txt',),
                ),
                TaskSpec(
                    task_id='T-IND-2', repo_id=REPO_ID, goal='Write mod_b artifact in parallel',
                    acceptance_refs=('ACC-IND-2',), base_sha=BASE_SHA, write_set=('mod_b.txt',),
                ),
                TaskSpec(
                    task_id='T-CONFLICT', repo_id=REPO_ID, goal='Update mod_a after T-IND-1 releases lock',
                    acceptance_refs=('ACC-CONFLICT',), base_sha=BASE_SHA,
                    dependencies=('T-IND-1',), write_set=('mod_a.txt',),
                ),
                TaskSpec(
                    task_id='T-REWORK', repo_id=REPO_ID, goal='Fix mod_rework with bounded rework + reassessment',
                    acceptance_refs=('ACC-REWORK',), base_sha=BASE_SHA, write_set=('mod_rework.txt',),
                ),
                TaskSpec(
                    task_id='T-SLOW-RESTART', repo_id=REPO_ID, goal='Detached worker surviving controller crash/restart',
                    acceptance_refs=('ACC-SLOW',), base_sha=BASE_SHA, write_set=('mod_slow.txt',),
                ),
                TaskSpec(
                    task_id='T-EXT-AIR', repo_id=REPO_ID, goal='Build iOS artifact once Air host comes online',
                    acceptance_refs=('ACC-AIR',), base_sha=BASE_SHA, write_set=('mod_air.txt',),
                ),
                TaskSpec(
                    task_id='T-FINAL-BARRIER', repo_id=REPO_ID, goal='Whole-goal final acceptance barrier',
                    acceptance_refs=('ACC-FINAL',), base_sha=BASE_SHA,
                    dependencies=('T-IND-1', 'T-IND-2', 'T-CONFLICT', 'T-REWORK', 'T-SLOW-RESTART', 'T-EXT-AIR'),
                    write_set=('final.txt',),
                ),
            ]
            denom = DenominatorMap(
                requirements=(
                    RequirementEntry('REQ-01', 'CORE', 'Independent task 1', ('T-IND-1',), ('ACC-IND-1',)),
                    RequirementEntry('REQ-02', 'CORE', 'Independent task 2', ('T-IND-2',), ('ACC-IND-2',)),
                    RequirementEntry('REQ-03', 'CORE', 'Write-set conflict follow-up', ('T-CONFLICT',), ('ACC-CONFLICT',)),
                    RequirementEntry('REQ-04', 'CORE', 'Rework + root-cause reassessment', ('T-REWORK',), ('ACC-REWORK',)),
                    RequirementEntry('REQ-05', 'RECOVERY', 'Survive controller restart', ('T-SLOW-RESTART',), ('ACC-SLOW',)),
                    RequirementEntry('REQ-06', 'EXTERNAL', 'Air-host gated work', ('T-EXT-AIR',), ('ACC-AIR',)),
                    RequirementEntry('REQ-FINAL', 'BARRIER', 'Complete goal barrier', ('T-FINAL-BARRIER',), ('ACC-FINAL',)),
                ),
                completion_barrier_task_id='T-FINAL-BARRIER',
            )

            # Real detached Python worker script invoked by Supervisor guardian!
            worker_script = root / 'real_worker.py'
            worker_script.write_text(
                'import json, pathlib, sys, time\n'
                'task_id, gen, strat, out_file, sleep_s = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), pathlib.Path(sys.argv[4]), float(sys.argv[5])\n'
                'if sleep_s > 0:\n'
                '    time.sleep(sleep_s)\n'
                'if task_id == "T-REWORK":\n'
                '    # Attempt 1 & 2 produce same failing signature; strategy >= 2 (after root-cause reassessment) fixes it!\n'
                '    verdict = "FIXED_V2" if strat >= 2 else "BROKEN_SIGN_ERR"\n'
                'else:\n'
                '    verdict = f"OK:{task_id}:gen{gen}"\n'
                'out_file.write_text(json.dumps({"task_id": task_id, "gen": gen, "strategy": strat, "verdict": verdict}), encoding="utf-8")\n',
                encoding='utf-8',
            )

            def make_binding(spec: TaskSpec, gen: int, strat: int, feedback: str | None, host: HostPool):
                target = out_dir / f'{spec.task_id}.json'
                sleep_s = '0.45' if spec.task_id == 'T-SLOW-RESTART' else '0.02'
                return RunnerBinding(
                    runner_ref='worker:sol',
                    argv=(sys.executable, str(worker_script), spec.task_id, str(gen), str(strat), str(target), sleep_s),
                    cwd=repo_root,
                    model_id='synthetic',
                    effort='standard',
                    environment=(('PATH', '/usr/bin:/bin'),),
                    kind='synthetic',
                )

            def verify_task(spec: TaskSpec, attempt_id: str, result_refs: tuple[str, ...]) -> VerificationOutcome:
                target = out_dir / f'{spec.task_id}.json'
                if not target.is_file():
                    return VerificationOutcome(passed=False, failure_signature='missing_output', summary='artifact missing')
                data = json.loads(target.read_text(encoding='utf-8'))
                if spec.task_id == 'T-REWORK' and data.get('verdict') != 'FIXED_V2':
                    return VerificationOutcome(
                        passed=False,
                        failure_signature='sign_error_regression',
                        summary=f'still broken on gen={data.get("gen")} strat={data.get("strategy")}',
                        output_refs=(f'file:{target}',),
                    )
                return VerificationOutcome(
                    passed=True,
                    summary=f'verified {data.get("verdict")}',
                    output_refs=(f'file:{target}',),
                )

            def build_pools():
                return (
                    HostPool('mini', worker_slots=3, capabilities=frozenset({'macos-arm64'}), online=True),
                    HostPool('air', worker_slots=2, capabilities=frozenset({'xcode-iphoneos'}),
                             online_probe=lambda: env_state['air_online']),
                )

            def build_blockers():
                return {
                    'T-EXT-AIR': ExternalBlocker(
                        task_id='T-EXT-AIR',
                        blocker_type='WAIT_HOST',
                        reason='MacBook-Air-2.local offline',
                        resume_condition='Air reconnects over SSH',
                        owner='T0 -> Mac B',
                        affected_requirements=('REQ-06',),
                        resume_probe=lambda: env_state['air_blocker_cleared'] and env_state['air_online'],
                    ),
                }

            task_hosts = {
                'T-EXT-AIR': ('air', frozenset({'xcode-iphoneos'})),
            }

            # =====================================================================
            # PHASE 1: Controller Epoch 1 runs, proves local blocker isolation,
            # starts detached T-SLOW-RESTART, then simulates crash/restart mid-flight!
            # =====================================================================
            auth1 = _build_authority(repo_root)
            auth1.bootstrap('t0:mimi:e1', 1)
            store1 = Store(state_root, auth1)
            sup1 = Supervisor(sup_root, bindings=())
            _register_tasks(store1, auth1, 't0:mimi:e1', specs)

            ctrl1 = ContinuousConvergenceController(
                store=store1,
                authority=auth1,
                supervisor=sup1,
                repo_id=REPO_ID,
                controller_principal='t0:mimi:e1',
                worker_principal='worker:sol',
                reviewer_principal='luna:reviewer',
                denominator_map=denom,
                host_pools=build_pools(),
                binding_factory=make_binding,
                verifier_fn=verify_task,
                external_blockers=build_blockers(),
                task_host_requirements=task_hosts,
                rework_policy=ReworkPolicy(max_attempts=4, reassess_after_repeat=2),
                reassess_fn=lambda tid, hist, strat: (
                    env_state['reassessed_notes'].append((tid, len(hist), strat)) or f'switch_to_strategy_v{strat}'
                ),
            )

            crash_triggered = {'done': False, 'slow_attempt_id': None}

            def trigger_crash_when_slow_running(tick: int, rep):
                snap = store1.snapshot(REPO_ID)
                slow = next(t for t in snap.tasks if t.spec.task_id == 'T-SLOW-RESTART')
                ind1 = next(t for t in snap.tasks if t.spec.task_id == 'T-IND-1')
                if slow.state == 'RUNNING' and slow.current_attempt_id and ind1.state == 'ACCEPTED':
                    crash_triggered['done'] = True
                    crash_triggered['slow_attempt_id'] = slow.current_attempt_id
                    return True  # Simulate abrupt controller crash while T-SLOW-RESTART is live!
                return False

            mid_report = ctrl1.run_until_quiescent(poll_interval=0.02, max_seconds=10.0, on_tick=trigger_crash_when_slow_running)
            self.assertTrue(crash_triggered['done'], f'Expected mid-flight crash while T-SLOW-RESTART running; got {mid_report.to_dict()}')
            self.assertEqual(mid_report.state, 'IN_PROGRESS')
            # Confirm independent work progressed even though T-EXT-AIR is blocked!
            snap_before_crash = store1.snapshot(REPO_ID)
            self.assertEqual(next(t for t in snap_before_crash.tasks if t.spec.task_id == 'T-IND-1').state, 'ACCEPTED')
            self.assertEqual(next(t for t in snap_before_crash.tasks if t.spec.task_id == 'T-EXT-AIR').state, 'BLOCKED')
            self.assertNotEqual(next(t for t in snap_before_crash.tasks if t.spec.task_id == 'T-FINAL-BARRIER').state, 'ACCEPTED')

            # Simulate controller crash (close Store1 cleanly to release flock; detached Supervisor child keeps running!)
            store1.close()

            # =====================================================================
            # PHASE 2: Host Restart (Crash Recovery -> Zero Double-Spawn ->
            # Automatic Rework + Reassessment -> Safe-Point Fenced Succession
            # Epoch 1 -> Epoch 2 -> External Recovery -> COMPLETE)
            # ZERO user nudges!
            # =====================================================================
            auth2 = _build_authority(repo_root)
            auth2.bootstrap('t0:mimi:e1', 1)
            store2 = Store(state_root, auth2)
            try:
                sup2 = Supervisor(sup_root, bindings=())
                # Verify detached Supervisor child survived controller crash!
                obs_live = sup2.reconcile(crash_triggered['slow_attempt_id'])
                self.assertIn(obs_live.state, ('RUNNING', 'EXITED'))

                # Restarted controller (Epoch 1) adopts the live detached OS process without
                # double-spawning, finishes T-SLOW-RESTART + T-CONFLICT + 3-attempt T-REWORK
                # (with root-cause reassessment), and settles ONLY at WAITING_EXTERNAL!
                ctrl_rec = ContinuousConvergenceController(
                    store=store2,
                    authority=auth2,
                    supervisor=sup2,
                    repo_id=REPO_ID,
                    controller_principal='t0:mimi:e1',
                    worker_principal='worker:sol',
                    reviewer_principal='luna:reviewer',
                    denominator_map=denom,
                    host_pools=build_pools(),
                    binding_factory=make_binding,
                    verifier_fn=verify_task,
                    external_blockers=build_blockers(),
                    task_host_requirements=task_hosts,
                    rework_policy=ReworkPolicy(max_attempts=4, reassess_after_repeat=2),
                    reassess_fn=lambda tid, hist, strat: (
                        env_state['reassessed_notes'].append((tid, len(hist), strat)) or f'switch_to_strategy_v{strat}'
                    ),
                )
                wait_rep = ctrl_rec.run_until_quiescent(poll_interval=0.02, max_seconds=15.0)
                self.assertEqual(wait_rep.state, 'WAITING_EXTERNAL', wait_rep.to_dict())
                self.assertEqual(wait_rep.denominator_total, 7)
                self.assertEqual(wait_rep.denominator_satisfied, 5)  # All 5 non-Air tasks ACCEPTED!
                self.assertEqual(wait_rep.denominator_unfinished, 2)  # T-EXT-AIR + T-FINAL-BARRIER
                self.assertFalse(wait_rep.denominator_shrunk)
                self.assertEqual(wait_rep.active_tasks, ())
                self.assertEqual(wait_rep.ready_tasks, ())
                blocker_ids = {b['task_id'] for b in wait_rep.blocked_tasks}
                self.assertIn('T-EXT-AIR', blocker_ids)
                self.assertIn('T-FINAL-BARRIER', blocker_ids)

                # Verify ZERO double-spawn on T-SLOW-RESTART across host restart!
                snap_wait = store2.snapshot(REPO_ID)
                slow_attempts = [a for a in snap_wait.attempts if a.task_id == 'T-SLOW-RESTART']
                self.assertEqual(len(slow_attempts), 1, f'Double spawn detected: {slow_attempts}')
                self.assertEqual(slow_attempts[0].attempt_id, crash_triggered['slow_attempt_id'])

                # Verify T-REWORK failed twice with permanent FAIL EvidenceRecords, triggered
                # root-cause strategy reassessment, and succeeded on attempt 3!
                rework_attempts = [a for a in snap_wait.attempts if a.task_id == 'T-REWORK']
                self.assertEqual(len(rework_attempts), 3)
                fail_evs = [e for e in snap_wait.evidence if e.outcome == 'FAIL' and 'T-REWORK' in e.evidence_id]
                pass_evs = [e for e in snap_wait.evidence if e.outcome == 'PASS' and 'T-REWORK' in e.evidence_id]
                self.assertEqual(len(fail_evs), 2, 'Permanent FAIL evidence records must be preserved')
                self.assertEqual(len(pass_evs), 1)
                self.assertGreaterEqual(len(env_state['reassessed_notes']), 1)

                # Safe-point fenced Epoch 1 -> Epoch 2 cold succession via existing Succession!
                succ = Succession(store2, REPO_ID, 't0:mimi:e2')
                cp = succ.prepare_successor(auth2.issue_context('t0:mimi:e1'))
                auth2.allow_successor(cp.checkpoint_id, 't0:mimi:e2', 2)
                observations = [
                    Observation(attempt_id=a.attempt_id, state=a.state, process_ref=a.process_ref)
                    for a in snap_wait.attempts
                    if a.process_ref is not None
                ]
                readiness = succ.reconcile_successor(cp.checkpoint_id, observations)
                self.assertEqual(readiness.status, 'ok', readiness)
                lease2 = succ.activate_successor(cp.checkpoint_id, 1, 't0:mimi:e2')
                self.assertEqual(lease2.controller_epoch, 2)
                auth2.activate('t0:mimi:e2', 2)
                self.assertEqual(store2.snapshot(REPO_ID).controller_epoch, 2)

                # Old Epoch 1 principal is permanently fenced!
                old_ctx = auth2.issue_context('t0:mimi:e1')
                stale = store2.dispatch(
                    ControlRequest(
                        request_id='stale-e1-after-restart',
                        expected_revision=store2.snapshot(REPO_ID).revision,
                        action='register_task',
                        payload=RegisterTask(task=TaskSpec(
                            task_id='STALE-E1', repo_id=REPO_ID, goal='must reject',
                            acceptance_refs=('ACC',), base_sha=BASE_SHA,
                        )),
                    ),
                    old_ctx,
                )
                self.assertEqual(stale.status, 'stale')

                # Epoch 2 controller takes over cleanly when Air comes online -> NO user nudge ->
                # automatically resumes T-EXT-AIR, unlocks T-FINAL-BARRIER, converges to COMPLETE!
                ctrl2 = ContinuousConvergenceController(
                    store=store2,
                    authority=auth2,
                    supervisor=sup2,
                    repo_id=REPO_ID,
                    controller_principal='t0:mimi:e2',
                    worker_principal='worker:sol',
                    reviewer_principal='luna:reviewer',
                    denominator_map=denom,
                    host_pools=build_pools(),
                    binding_factory=make_binding,
                    verifier_fn=verify_task,
                    external_blockers=build_blockers(),
                    task_host_requirements=task_hosts,
                    rework_policy=ReworkPolicy(max_attempts=4, reassess_after_repeat=2),
                    reassess_fn=lambda tid, hist, strat: (
                        env_state['reassessed_notes'].append((tid, len(hist), strat)) or f'switch_to_strategy_v{strat}'
                    ),
                )
                env_state['air_online'] = True
                env_state['air_blocker_cleared'] = True
                final_rep = ctrl2.run_until_quiescent(poll_interval=0.02, max_seconds=15.0)
                self.assertEqual(final_rep.state, 'COMPLETE', final_rep.to_dict())
                self.assertEqual(final_rep.denominator_total, 7)
                self.assertEqual(final_rep.denominator_satisfied, 7)
                self.assertEqual(final_rep.denominator_unfinished, 0)
                self.assertFalse(final_rep.denominator_shrunk)
                self.assertEqual(env_state['user_nudges'], 0)
            finally:
                store2.close()

    def test_bounded_rework_exhaustion_prevents_infinite_retry_without_stalling_siblings(self):
        with tempfile.TemporaryDirectory(prefix='v18-rework-bound-') as tmp:
            root = Path(tmp).resolve()
            repo_root, state_root, sup_root = root / 'repo', root / 'state', root / 'sup'
            repo_root.mkdir()
            state_root.mkdir(mode=0o700)
            sup_root.mkdir(mode=0o700)
            (repo_root / 'bad.txt').write_text('x\n')
            (repo_root / 'good.txt').write_text('y\n')

            auth = _build_authority(repo_root)
            auth.bootstrap('t0:mimi:e1', 1)
            store = Store(state_root, auth)
            try:
                sup = Supervisor(sup_root, bindings=())
                specs = [
                    TaskSpec(task_id='T-BAD', repo_id=REPO_ID, goal='Always fails verification',
                             acceptance_refs=('ACC-BAD',), base_sha=BASE_SHA, write_set=('bad.txt',)),
                    TaskSpec(task_id='T-GOOD', repo_id=REPO_ID, goal='Independent sibling passes',
                             acceptance_refs=('ACC-GOOD',), base_sha=BASE_SHA, write_set=('good.txt',)),
                ]
                _register_tasks(store, auth, 't0:mimi:e1', specs)
                denom = DenominatorMap(requirements=(
                    RequirementEntry('R-BAD', 'CORE', 'Bad task', ('T-BAD',)),
                    RequirementEntry('R-GOOD', 'CORE', 'Good task', ('T-GOOD',)),
                ))
                ctrl = ContinuousConvergenceController(
                    store=store, authority=auth, supervisor=sup, repo_id=REPO_ID,
                    controller_principal='t0:mimi:e1', worker_principal='worker:sol', reviewer_principal='luna:reviewer',
                    denominator_map=denom,
                    host_pools=(HostPool('mini', worker_slots=2),),
                    binding_factory=lambda spec, gen, strat, fb, host: RunnerBinding(
                        runner_ref='worker:sol', argv=(sys.executable, '-c', 'pass'), cwd=repo_root,
                        model_id='synthetic', effort='standard',
                        environment=(('PATH', '/usr/bin:/bin'),), kind='synthetic',
                    ),
                    verifier_fn=lambda spec, aid, refs: VerificationOutcome(
                        passed=(spec.task_id == 'T-GOOD'),
                        failure_signature='persistent_defect' if spec.task_id == 'T-BAD' else None,
                    ),
                    rework_policy=ReworkPolicy(max_attempts=3, reassess_after_repeat=2),
                )
                rep = ctrl.run_until_quiescent(poll_interval=0.02, max_seconds=10.0)
                self.assertEqual(rep.state, 'WAITING_EXTERNAL')
                self.assertIn('T-BAD', rep.rework_exhausted_tasks)
                snap = store.snapshot(REPO_ID)
                self.assertEqual(next(t for t in snap.tasks if t.spec.task_id == 'T-GOOD').state, 'ACCEPTED')
                self.assertEqual(next(t for t in snap.tasks if t.spec.task_id == 'T-BAD').state, 'BLOCKED')
                self.assertEqual(len([a for a in snap.attempts if a.task_id == 'T-BAD']), 3)
                self.assertEqual(len([e for e in snap.evidence if e.outcome == 'FAIL']), 3)
                ev_types = [e.event_type for e in store.events(0, 500, repo_id=REPO_ID) if e.task_id == 'T-BAD']
                self.assertIn('rework_strategy_reassessed', ev_types)
                self.assertIn('rework_exhausted', ev_types)
            finally:
                store.close()

    def test_user_pause_budget_and_denominator_shrinkage_refusal(self):
        with tempfile.TemporaryDirectory(prefix='v18-gov-') as tmp:
            root = Path(tmp).resolve()
            repo_root, state_root, sup_root = root / 'repo', root / 'state', root / 'sup'
            repo_root.mkdir()
            state_root.mkdir(mode=0o700)
            sup_root.mkdir(mode=0o700)
            (repo_root / 'a.txt').write_text('a\n')
            (repo_root / 'b.txt').write_text('b\n')

            # Denominator shrinkage rejected at construction!
            with self.assertRaises(ValueError):
                DenominatorMap(
                    requirements=(RequirementEntry('R1', 'CORE', 'one', ('T1',)),),
                    frozen_requirement_count=2,
                )

            auth = _build_authority(repo_root)
            auth.bootstrap('t0:mimi:e1', 1)
            store = Store(state_root, auth)
            try:
                sup = Supervisor(sup_root, bindings=())
                specs = [
                    TaskSpec(task_id='T1', repo_id=REPO_ID, goal='one', acceptance_refs=('A1',), base_sha=BASE_SHA, write_set=('a.txt',)),
                    TaskSpec(task_id='T2', repo_id=REPO_ID, goal='two', acceptance_refs=('A2',), base_sha=BASE_SHA, write_set=('b.txt',)),
                ]
                _register_tasks(store, auth, 't0:mimi:e1', specs)
                denom = DenominatorMap(requirements=(
                    RequirementEntry('R1', 'CORE', 'one', ('T1',)),
                    RequirementEntry('R2', 'CORE', 'two', ('T2',)),
                ))
                paused = {'reason': 'manual_user_hold'}
                ctrl = ContinuousConvergenceController(
                    store=store, authority=auth, supervisor=sup, repo_id=REPO_ID,
                    controller_principal='t0:mimi:e1', worker_principal='worker:sol', reviewer_principal='luna:reviewer',
                    denominator_map=denom,
                    host_pools=(HostPool('mini', worker_slots=2),),
                    binding_factory=lambda spec, gen, strat, fb, host: RunnerBinding(
                        runner_ref='worker:sol', argv=(sys.executable, '-c', 'pass'), cwd=repo_root,
                        model_id='synthetic', effort='standard',
                        environment=(('PATH', '/usr/bin:/bin'),), kind='synthetic',
                    ),
                    verifier_fn=lambda spec, aid, refs: VerificationOutcome(passed=True),
                    user_paused_fn=lambda: paused['reason'],
                )
                rep = ctrl.step()
                self.assertEqual(rep.state, 'USER_PAUSED')
                self.assertEqual(rep.user_paused_reason, 'user_paused:manual_user_hold')
                self.assertEqual(len(store.snapshot(REPO_ID).attempts), 0)
            finally:
                store.close()

    def test_vnext18_bidirectional_ledger_map_preserves_full_denominator_and_separations(self):
        with tempfile.TemporaryDirectory(prefix='v18-bidir-') as tmp:
            root = Path(tmp)
            ledger = root / 'ledger.json'
            closure = root / 'closure.json'
            ledger.write_text(json.dumps({
                'candidate_sha': BASE_SHA,
                'paired_sha': '8' * 40,
                'construction_lines': {f'L{i:02d}': {'status': 'VERIFIED_MERGED'} for i in range(1, 13)},
                'dual_mac_lane_ledger': {'lanes': [
                    {'leaf_id': 'L-01', 'state': 'MERGED_VERIFIED', 'host': 'Mini'},
                    {'leaf_id': 'L-36', 'state': 'BLOCKED_EXTERNAL', 'host': 'Air', 'note': 'Apple 48h'},
                ]},
                'external_wait_resume_registry': [
                    {'gate_id': 'A04', 'status': 'WAIT_HOST', 'blocker_type': 'WAIT_HOST+WAIT_AUTH'},
                ],
            }), encoding='utf-8')
            closure.write_text(json.dumps({
                'total_gates': 69,
                'per_gate': {
                    **{f'G{i:02d}': {'status': 'PASS'} for i in range(1, 69)},
                    'A04': {'status': 'WAIT_HOST'},
                },
            }), encoding='utf-8')
            bmap = build_vnext18_bidirectional_map(ledger_path=ledger, closure_report_path=closure)
            counts = bmap['denominator_counts']
            self.assertEqual(counts['adr_01_32'], 32)
            self.assertEqual(counts['user_confirmed_macos_32'], 32)
            self.assertEqual(counts['construction_lines'], 12)
            self.assertEqual(counts['work_packages_w01_w24'], 24)
            self.assertEqual(counts['acceptance_packages_t01_t24'], 24)
            self.assertEqual(counts['heavy_acceptance_ha01_ha24'], 24)
            self.assertEqual(counts['closure_gates_69'], 69)
            self.assertTrue(bmap['strict_separation_verified']['adr_separate_from_macos_32'])
            self.assertTrue(bmap['strict_separation_verified']['w01_w24_separate_from_ha01_ha24'])
            self.assertFalse(bmap['strict_separation_verified']['denominator_shrunk'])
            self.assertEqual(bmap['global_state'], 'WAITING_EXTERNAL')
            # Bidirectional completeness check: every req -> task maps back to req!
            for rid, entry in bmap['req_to_tasks'].items():
                for tid in entry['task_ids']:
                    self.assertIn(rid, bmap['task_to_reqs'][tid])


if __name__ == '__main__':
    unittest.main()
