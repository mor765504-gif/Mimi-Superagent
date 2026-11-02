"""F01-F18 synthetic faults against P1-P7, no P8 or live model dependency.

All mutable fixtures live under tempfile. FAIL retains the original traceback;
BLOCKED is an attempted capability gate, never a successful fault assertion.
This module's scenarios are deliberately not named test_*: the public acceptance
test executes each once and prints receipts, including every blocking reason.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import pwd
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, AcceptanceGate, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import (
    AcceptOperation, ClaimTask, ControlRequest, EvidenceRecord, Event, HostClockSample,
    Operation, RecordEvidence, RegisterTask, ReleaseResources, ResourceClaim, TaskSpec, Transition,
    to_wire,
)
from engineering.parallel_control.context import ContextSample, context_action
from engineering.parallel_control.effects import ActionBinding, EffectPort, EffectRejected, P1EffectAdapter
from engineering.parallel_control.evaluator import AcceptanceBaseline, AcceptanceReceipt, verify_receipt
from engineering.parallel_control.evidence import ChangeSet, ClockSample as EvidenceClock, EnvironmentRef, can_reuse
from engineering.parallel_control.integration import CheckSpec, ImpactSpec, Integration
from engineering.parallel_control.monitor import EventConsumer
from engineering.parallel_control.projections import project_state
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.scheduler import CapacityPolicy, ClockSample, choose_ready
from engineering.parallel_control.service import ControlClient, ControlService
from engineering.parallel_control.store import Store
from engineering.parallel_control.succession import Observation, Succession
from engineering.parallel_control.supervisor import Supervisor, boot_identity
from engineering.parallel_control.target_guard import ServiceIdentity, ServicePreflight, TargetBusy, TargetGuard


class FaultBlocked(RuntimeError):
    """Required native/platform capability cannot be exercised here."""


@dataclass(frozen=True, kw_only=True)
class FaultResult:
    fault_id: str
    status: str
    rc_sha: str
    platform: str
    command_ref: str
    fixture_digest: str
    assertion_digest: str
    executed: bool
    fault_completed: bool
    reason: str | None
    output: str
    elapsed_seconds: float
    limits: tuple[str, ...]

    def as_dict(self):
        return asdict(self)


class HostClock:
    def __init__(self):
        self.wall, self.mono = time.time(), 1000.0

    def __call__(self):
        return HostClockSample(wall_time=self.wall, monotonic_time=self.mono, boot_id='p9-synthetic-boot')

    def advance(self, seconds):
        self.wall += seconds
        self.mono += seconds


EFFECT_SCRIPT = '''import os, pathlib, sys, time
root = pathlib.Path(sys.argv[1])
with (root / 'count').open('a') as stream: stream.write(os.environ['P3_OP_ID'] + '\\n')
(root / 'started').touch()
if sys.argv[2] == 'wait':
    while not (root / 'finish').exists(): time.sleep(.01)
(root / 'version').write_text('v2')
(root / (os.environ['P3_OP_ID'] + '.result')).write_text(os.environ['P3_PAYLOAD_DIGEST'])
'''


class FaultScenarios(unittest.TestCase):
    rc_sha: str

    def setUp(self):
        self.notes = []
        self.limits = ['SYNTHETIC_ONLY', 'ADVISORY_SAME_UID', 'NO_MODELS_OR_PRODUCTION']
        tmp = tempfile.TemporaryDirectory(prefix='p9-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.clock = HostClock()
        self.resources = tuple(ResourceClaim(resource_id=name, mode='exclusive', scope=scope)
                               for name, scope in (('svc', 'host:synthetic'), ('env-a', 'env:a'), ('env-b', 'env:b')))
        self.auth = Authority(repos=(RepoBinding(repo_id='r', root=self.repo, resources=self.resources),),
            principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
                        PrincipalBinding(principal_ref='next', role='C0', repo_id='r'),
                        PrincipalBinding(principal_ref='worker', role='WORKER', repo_id='r', grant_ref='wg'),
                        PrincipalBinding(principal_ref='sink', role='EXECUTOR', repo_id='r', grant_ref='sg'),
                        PrincipalBinding(principal_ref='reviewer', role='LUNA', repo_id='r', grant_ref='rg')),
            grants=(Grant(grant_ref='wg', principal_ref='worker', repo_id='r', actions=('transition',),
                          task_ids=('t', 'a', 'b', 'long', 'short', 'repair', 'active', 'i0', 'i1', 'i2')),
                    Grant(grant_ref='rg', principal_ref='reviewer', repo_id='r', actions=('record_evidence',)),
                    Grant(grant_ref='eg', principal_ref='c0', repo_id='r', actions=('accept_operation',),
                          resource_ids=('svc',), operation_ids=('op1', 'op2')),
                    Grant(grant_ref='sg', principal_ref='sink', repo_id='r',
                          actions=('settle_operation', 'release_resources', 'append_observation'),
                          resource_ids=('svc',), operation_ids=('op1', 'op2'))),
            acceptance_gates=(AcceptanceGate(acceptance_ref='gate', candidate_sha=self.rc_sha,
                target_sha='target', environment_ref='synthetic', dependency_digest='dep',
                fixture_digest='fixture', assertion_digest='assertion', command_ref='check',
                trusted_producers=('reviewer',)),), clock=self.clock)
        self.ctx = self.auth.bootstrap('c0')
        self.store = Store(self.root / 'state', self.auth)
        self.addCleanup(self.store.close)
        self.counter = 0

    def request(self, action, payload, ctx=None):
        self.counter += 1
        return self.store.dispatch(ControlRequest(request_id=f'p9-{self.counter}',
            expected_revision=self.store.snapshot('r').revision, action=action, payload=payload), ctx or self.ctx)

    def ready(self, tid='t', **changes):
        spec = TaskSpec(task_id=tid, repo_id='r', goal='synthetic ' + tid, acceptance_refs=('gate',),
                        base_sha=self.rc_sha, write_set=(tid,), **changes)
        self.assertEqual(self.request('register_task', RegisterTask(task=spec)).status, 'ok')
        self.assertEqual(self.request('transition', Transition(entity_kind='task', entity_id=tid, state='READY')).status, 'ok')
        return spec

    def claim(self, tid='t'):
        result = self.request('claim', ClaimTask(task_id=tid, runner_ref='worker'))
        self.assertEqual(result.status, 'ok', result.reason)
        return next(a for a in self.store.snapshot('r').attempts if a.attempt_id == result.data['attempt_id'])

    def finish(self, attempt):
        worker = self.auth.issue_context('worker')
        for state in ('STARTING', 'RUNNING'):
            self.assertEqual(self.request('transition', Transition(entity_kind='attempt',
                entity_id=attempt.attempt_id, state=state), worker).status, 'ok')
        proof = 'host-exit-' + attempt.attempt_id
        self.auth.confirm_exit(attempt.attempt_id, proof)
        self.assertEqual(self.request('transition', Transition(entity_kind='attempt', entity_id=attempt.attempt_id,
            state='EXITED', result_refs=(proof,)), worker).status, 'ok')
        for state in ('REVIEW_READY', 'INTEGRATION_READY'):
            self.assertEqual(self.request('transition', Transition(entity_kind='task',
                entity_id=attempt.task_id, state=state)).status, 'ok')
        self.assertEqual(self.request('release_resources', ReleaseResources(owner_ref=attempt.attempt_id)).status, 'ok')

    def sockets(self):
        try:
            service = ControlService(self.store, self.store.root / 'control.sock', self.auth).start()
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT):
                raise FaultBlocked(f'Unix socket bind unavailable: {exc}') from exc
            raise
        self.addCleanup(service.close)
        self.service = service
        return {p: ControlClient(service.socket_path, self.auth.bind_channel(p))
                for p in ('c0', 'worker', 'sink')}

    def handoff(self):
        succession = Succession(self.store, 'r', 'next')
        checkpoint = succession.prepare_successor(self.ctx)
        self.auth.allow_successor(checkpoint.checkpoint_id, 'next', 2)
        state = self.store.handoff_state('r')
        result = self.store.activate_reconciled_successor('r', checkpoint.checkpoint_id, 1, 'next',
            expected_revision=state.view.revision, through_seq=state.through_seq, host_authority=self.auth)
        self.assertEqual(result.status, 'ok', result.reason)
        return succession, checkpoint

    def until(self, predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while True:
            value = predicate()
            if value:
                return value
            self.assertLess(time.monotonic(), deadline, 'synthetic process did not reach required state')
            time.sleep(.02)

    def runner(self, attempt, script, client):
        self.supervisor_capability()
        binding = RunnerBinding(runner_ref='worker', argv=(sys.executable, '-c', script), cwd=self.root,
                                model_id='synthetic', effort='high', cancel_grants=('test-cancel',))
        supervisor = Supervisor(self.root / 'workers', bindings=(binding,))
        process = supervisor.start_controlled(attempt, binding, client=client, repo_id='r')
        def cleanup():
            if supervisor.inspect(process).state == 'RUNNING':
                supervisor.cancel(process, 'test-cancel')
                self.until(lambda: supervisor.inspect(process).state == 'CANCELLED')
        self.addCleanup(cleanup)
        return supervisor, binding, process

    def supervisor_capability(self):
        try:
            boot_identity()
        except subprocess.CalledProcessError as exc:
            raise FaultBlocked(f'P2 host boot identity unavailable: {exc}') from exc

    def effect(self, mode='quick', readback=None, preflight=None):
        clients = self.sockets()
        target = self.root / 'target'
        target.mkdir()
        (target / 'version').write_text('v1')
        script = self.root / 'effect.py'
        script.write_text(EFFECT_SCRIPT)
        def normal_readback(op):
            result = target / (op.op_id + '.result')
            if not result.exists():
                return None
            self.assertEqual(result.read_text(), op.payload_digest)
            return 'SUCCEEDED', (str(result),)
        action = ActionBinding(name='synthetic-restart', target_ref='svc',
            argv=(sys.executable, str(script), str(target), mode), cwd=self.root,
            target_version=lambda: (target / 'version').read_text(),
            readback=readback or normal_readback, preflight=preflight)
        adapter = P1EffectAdapter(self.auth, clients['sink'], 'r', 'sink')
        port = EffectPort(adapter, (action,), self.root / 'receipts', self.root / 'locks')
        self.addCleanup(port.close)
        return target, action, adapter, port

    def operation(self, action, op_id='op1'):
        return Operation(op_id=op_id, kind=action.name, target_ref=action.target_ref,
            payload_digest=action.payload_digest, expected_target_version='v1', grant_ref='eg', executor_ref='sink')

    def evidence(self, **changes):
        values = dict(evidence_id='e', producer='reviewer', candidate_sha=self.rc_sha, target_sha='target',
            environment_ref='synthetic', dependency_digest='dep', fixture_digest='fixture',
            assertion_digest='assertion', command_ref='check', observed_at=self.clock.wall,
            outcome='PASS', output_refs=('out',), valid_until=self.clock.wall + 60)
        values.update(changes)
        return EvidenceRecord(**values)

    def record(self, evidence):
        self.assertEqual(self.request('record_evidence', RecordEvidence(evidence=evidence),
                                     self.auth.issue_context('reviewer')).status, 'ok')

    def event(self, index=1, **changes):
        values = dict(event_id=f'event-{index}', seq=index, event_type='ENVIRONMENT', occurred_at=None,
                      observed_at=self.clock.wall, incident_id='same-fault', payload_ref='e')
        values.update(changes)
        return Event(**values)

    def policy(self, **changes):
        view = self.store.snapshot('r')
        values = dict(controller_epoch=view.controller_epoch,
                      authorized_task_ids=tuple(t.spec.task_id for t in view.tasks),
                      ready_since=tuple((t.spec.task_id, 0.0) for t in view.tasks))
        values.update(changes)
        return CapacityPolicy(**values)

    def fault_F01(self):
        self.ready()
        clients = self.sockets()
        other = ControlClient(self.service.socket_path, self.auth.bind_channel('c0'))
        revision = self.store.snapshot('r').revision
        barrier = threading.Barrier(2)
        def contend(pair):
            index, client = pair
            barrier.wait(timeout=4)
            return client.dispatch(ControlRequest(request_id=f'contender-{index}', expected_revision=revision,
                action='claim', payload=ClaimTask(task_id='t', runner_ref='worker')))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(contend, enumerate((clients['c0'], other))))
        self.assertEqual(sum(r.status == 'ok' for r in results), 1)
        self.assertTrue(all(r.status in ('ok', 'stale', 'blocked') for r in results))
        attempts = self.store.snapshot('r').attempts
        self.assertEqual(len(attempts), 1)
        starts = self.root / 'starts'
        script = f"from pathlib import Path; p=Path({str(starts)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x')"
        supervisor, binding, process = self.runner(attempts[0], script, clients['worker'])
        self.until(lambda: supervisor.inspect(process).state == 'EXITED')
        self.assertEqual(supervisor.start(attempts[0], binding), process)
        self.assertEqual(starts.read_text(), 'x')
        self.notes.append('two simultaneous socket claims; one attempt and one actual process start')

    def fault_F02(self):
        self.ready('a'); self.ready('b')
        self.claim('a'); self.claim('b')
        self.assertEqual(len(self.store.snapshot('r').attempts), 2)
        target, action, adapter, port = self.effect()
        prepared = port.prepare(self.operation(action), self.ctx)
        deploy = replace(action, name='synthetic-deploy')
        second = EffectPort(adapter, (deploy,), self.root / 'other-receipts', self.root / 'locks')
        self.addCleanup(second.close)
        with self.assertRaises((TargetBusy, EffectRejected)):
            second.prepare(self.operation(deploy, 'op2'), self.ctx)
        self.assertEqual(port.execute(prepared.prepared_ref).state, 'SUCCEEDED')
        self.assertEqual((target / 'count').read_text().splitlines(), ['op1'])
        self.notes.append('disjoint development admitted; restart/deploy entrypoints exclude one host target')

    def fault_F03(self):
        self.ready('a', resource_claims=(self.resources[1],), lane='test')
        self.ready('b', resource_claims=(self.resources[2],), lane='test')
        proposals = choose_ready(self.store.snapshot('r'), self.policy(), ClockSample(monotonic=1))
        self.assertEqual([p.task_id for p in proposals], ['a', 'b'])
        self.claim('a'); self.claim('b')
        self.assertEqual(len(self.store.snapshot('r').attempts), 2)
        self.notes.append('both separate environments proposed and atomically admitted')

    def fault_F04(self):
        self.ready(); self.claim()
        target, action, _, port = self.effect()
        self.handoff()
        for name, payload in (
            ('claim', ClaimTask(task_id='t', runner_ref='worker')),
            ('transition', Transition(entity_kind='attempt', entity_id=self.store.snapshot('r').attempts[0].attempt_id,
                                     state='CANCEL_REQUESTED')),
            ('accept_operation', AcceptOperation(operation=replace(self.operation(action), kind='merge')))):
            self.assertEqual(self.request(name, payload).status, 'stale')
        with self.assertRaises(EffectRejected):
            port.prepare(self.operation(action), self.ctx)
        self.assertFalse((target / 'count').exists())
        self.notes.append('epoch 2 active; old dispatch/cancel/merge denied in P1 and old effect denied in P3')

    def fault_F05(self):
        self.ready()
        attempt = self.claim()
        clients = self.sockets()
        self.supervisor_capability()
        count, gate = self.root / 'starts', self.root / 'finish'
        script = (f"from pathlib import Path; import time; p=Path({str(count)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x')\n"
                  f"while not Path({str(gate)!r}).exists(): time.sleep(.02)\n")
        binding = RunnerBinding(runner_ref='worker', argv=(sys.executable, '-c', script), cwd=self.root,
                                model_id='synthetic', effort='high', cancel_grants=('test-cancel',))
        supervisor = Supervisor(self.root / 'workers', bindings=(binding,))
        parent_code = '''import json, sys
from pathlib import Path
from engineering.parallel_control.contracts import Attempt, from_wire
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.service import ControlClient
from engineering.parallel_control.supervisor import Supervisor
root, sock, token, raw, script = sys.argv[1:]
b = RunnerBinding(runner_ref='worker', argv=(sys.executable, '-c', script), cwd=Path(root),
                  model_id='synthetic', effort='high', cancel_grants=('test-cancel',))
s = Supervisor(Path(root)/'workers', bindings=(b,))
s.start_controlled(from_wire(Attempt, json.loads(raw)), b, client=ControlClient(Path(sock), token), repo_id='r')
'''
        parent = subprocess.run([sys.executable, '-B', '-c', parent_code, str(self.root),
            str(self.service.socket_path), clients['worker']._token, json.dumps(to_wire(attempt)), script],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8,
            cwd=Path(__file__).resolve().parents[3])
        self.assertEqual(parent.returncode, 0, parent.stderr)
        observed = supervisor.reconcile(attempt.attempt_id)
        process = observed.process_ref
        def cleanup():
            gate.touch()
            self.until(lambda: supervisor.inspect(process).state == 'EXITED')
        self.addCleanup(cleanup)
        self.assertEqual(observed.state, 'RUNNING')
        self.until(count.exists)
        succession = Succession(self.store, 'r', 'next')
        checkpoint = succession.prepare_successor(self.ctx)
        self.auth.allow_successor(checkpoint.checkpoint_id, 'next', 2)
        current = next(a for a in self.store.snapshot('r').attempts if a.attempt_id == attempt.attempt_id)
        cold = succession.reconcile_successor(checkpoint.checkpoint_id,
            [Observation(attempt_id=current.attempt_id, state=current.state, process_ref=current.process_ref)])
        self.assertEqual(cold.status, 'blocked')
        self.assertIn('cold handoff', cold.reason)
        state = self.store.handoff_state('r')
        self.assertEqual(self.store.activate_reconciled_successor('r', checkpoint.checkpoint_id, 1, 'next',
            expected_revision=state.view.revision, through_seq=state.through_seq, host_authority=self.auth).status, 'ok')
        self.assertEqual(supervisor.start(attempt, binding), process)
        self.assertEqual(supervisor.inspect(process).state, 'RUNNING')
        gate.touch()
        self.until(lambda: supervisor.inspect(process).state == 'EXITED')
        publish = lambda: supervisor.publish_control(attempt.attempt_id, client=clients['worker'],
            repo_id='r', confirm_exit=self.auth.confirm_exit)
        self.assertEqual(publish().status, 'ok')
        seq = self.store.handoff_state('r').through_seq
        self.assertEqual(publish().status, 'ok')
        self.assertEqual(self.store.handoff_state('r').through_seq, seq)
        self.assertEqual(len(self.store.snapshot('r').attempts), 1)
        self.assertEqual(count.read_text(), 'x')
        self.assertEqual(len(list(supervisor.root.glob('*/terminal.json'))), 1)
        self.notes.append('independent supervisor PASS: actual parent exited, epoch changed, same running process, one result')
        self.limits.append('NATIVE_LEADER_HOT_HANDOFF_NOT_AVAILABLE')
        raise FaultBlocked('independent supervisor passed; native CLI leader hot handoff not available; cold handoff blocked')

    def fault_F06(self):
        target, action, adapter, port = self.effect()
        prepared = port.prepare(self.operation(action), self.ctx)
        settle = adapter.settle
        lost = [False]
        def lose_ack(op_id, state, refs=()):
            result = settle(op_id, state, refs)
            if state == 'SUCCEEDED' and not lost[0]:
                lost[0] = True
                raise OSError('injected reply loss after external acceptance')
            return result
        with patch.object(adapter, 'settle', side_effect=lose_ack):
            self.assertEqual(port.execute(prepared.prepared_ref).state, 'UNKNOWN')
        self.assertEqual(port.reconcile('op1').state, 'SUCCEEDED')
        replay = port.prepare(self.operation(action), self.ctx)
        self.assertEqual(port.execute(replay.prepared_ref).state, 'SUCCEEDED')
        self.assertEqual((target / 'count').read_text().splitlines(), ['op1'])
        self.notes.append('lost successful settlement reply reconciled under original ID; one external effect')

    def fault_F07(self):
        target, action, _, port = self.effect('wait')
        prepared = port.prepare(self.operation(action), self.ctx)
        outcomes, errors = [], []
        def execute():
            try:
                outcomes.append(port.execute(prepared.prepared_ref))
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=execute)
        thread.start()
        try:
            self.until((target / 'started').exists)
            self.clock.advance(61)
            self.assertEqual(self.store.check_controller_lease('r', 'c0', 1).status, 'stale')
            self.assertEqual(port.reconcile('op1').state, 'UNKNOWN')
            self.assertTrue(any(c.owner_ref == 'op1' for c in self.store.snapshot('r').claims))
            with self.assertRaises((TargetBusy, EffectRejected)):
                port.prepare(self.operation(action, 'op2'), self.ctx)
            with self.assertRaises(TargetBusy), TargetGuard(self.root / 'locks', 'svc'):
                pass
            self.assertEqual((target / 'count').read_text().splitlines(), ['op1'])
        finally:
            (target / 'finish').touch()
            thread.join(6)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(outcomes[0].state, 'SUCCEEDED')
        self.notes.append('expired controller lease while shell running; canonical and physical locks survive; one deployment')

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), '-c', 'core.hooksPath=/dev/null', *args],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit_fixture(self, message):
        self.git('add', '.')
        self.git('-c', 'commit.gpgsign=false', 'commit', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def fault_F08(self):
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'P9 synthetic')
        self.git('config', 'user.email', 'p9@example.invalid')
        (self.repo / 'value').write_text('base')
        base = self.commit_fixture('base')
        self.git('checkout', '-b', 'candidate')
        (self.repo / 'value').write_text('candidate')
        candidate = self.commit_fixture('candidate')
        self.git('checkout', 'main')
        check = self.root / 'check.py'
        check.write_text("from pathlib import Path\nassert Path('value').read_text() == 'candidate'\nprint('candidate checked')\n")
        checks = tuple(CheckSpec(command_ref=kind, argv=(sys.executable, str(check)),
                                assertion_digest='assertion', kind=kind) for kind in ('test', 'smoke'))
        impact = ImpactSpec(write_set=('value',), checks=checks, environment_ref='synthetic',
                            dependency_digest='dep', fixture_digest='fixture')
        integration = Integration(self.repo, repo_id='r', controller_epoch=1)
        self.addCleanup(integration.close)
        run = integration.prepare_candidate(base, candidate, impact)
        records = integration.verify_candidate(run)
        self.assertEqual([r.outcome for r in records], ['PASS', 'PASS'])
        (self.repo / 'main-advance').write_text('advanced')
        advanced = self.commit_fixture('main advanced')
        receipt = integration.finalize_candidate(run.run_id, self.ctx)
        self.assertEqual(receipt.status, 'stale')
        self.assertEqual(receipt.reason, 'STALE_CANDIDATE')
        self.assertEqual(self.git('rev-parse', 'main'), advanced)
        self.assertTrue(all(r.target_sha == base for r in records))
        self.notes.append('real temporary Git main advanced after two green checks; old candidate blocked; evidence unchanged')

    def fault_F09(self):
        evidence = self.evidence()
        change = ChangeSet(changed_paths=('docs/readme.md',), dependency_paths=('src/', 'schema/api'),
            dependencies_known=True, dependency_digest='dep', fixture_digest='fixture', assertion_digest='assertion')
        env, now = EnvironmentRef(environment_ref='synthetic'), EvidenceClock(wall_time=self.clock.wall)
        self.assertTrue(can_reuse(evidence, change, env, now).reusable)
        for sensitive in (replace(change, changed_paths=('package-lock.json',)),
                          replace(change, changed_paths=('schema/api',)),
                          replace(change, dependencies_known=False)):
            decision = can_reuse(evidence, sensitive, env, now)
            self.assertFalse(decision.reusable)
            self.assertTrue(decision.required_validation)
        self.assertEqual(evidence.candidate_sha, self.rc_sha)
        self.notes.append('docs reuse allowed; lockfile/interface/unknown dependencies require expanded validation')

    def fault_F10(self):
        self.ready('active'); active = self.claim('active')
        for state in ('STARTING', 'RUNNING'):
            self.assertEqual(self.request('transition', Transition(entity_kind='attempt',
                entity_id=active.attempt_id, state=state)).status, 'ok')
        for tid in ('i0', 'i1', 'i2'):
            self.ready(tid, lane='integration')
            self.finish(self.claim(tid))
        self.ready('short'); self.ready('repair', priority_class='critical_repair')
        before = self.store.snapshot('r')
        proposals = choose_ready(before, self.policy(), ClockSample(monotonic=1))
        self.assertEqual([p.task_id for p in proposals], ['repair'])
        self.assertEqual(self.store.snapshot('r'), before)
        self.assertEqual(next(a for a in before.attempts if a.attempt_id == active.attempt_id).state, 'RUNNING')
        self.notes.append('three queued integrations stop normal new task; repair proposed; existing attempt untouched')

    def fault_F11(self):
        self.ready('long')
        for elapsed in (1801, 1900, 2000):
            self.ready('short' + str(elapsed))
            view = self.store.snapshot('r')
            since = tuple((t.spec.task_id, 0.0 if t.spec.task_id == 'long' else elapsed - 1) for t in view.tasks)
            proposals = choose_ready(view, self.policy(workers=1, ready_since=since), ClockSample(monotonic=elapsed))
            self.assertEqual([p.task_id for p in proposals], ['long'])
        self.claim('long')
        self.notes.append('three successive short arrivals; aged long task always selected first, then admitted')

    def command_output(self, assertion_file=None):
        code = '''import json, unittest
class Fixed(unittest.TestCase):
    def test_fixed(self): self.assertEqual(2 + 2, 4)
r = unittest.TestResult()
unittest.defaultTestLoader.loadTestsFromTestCase(Fixed).run(r)
print(json.dumps(dict(collected=r.testsRun, passed=r.testsRun-len(r.failures)-len(r.errors),
                      failed=len(r.failures), errors=len(r.errors), skipped=[])))
'''
        if assertion_file is not None:
            code = code.replace('self.assertEqual(2 + 2, 4)',
                                f'__import__("runpy").run_path({str(assertion_file)!r})')
        result = subprocess.run([sys.executable, '-I', '-c', code], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, check=True)
        return dict(json.loads(result.stdout), producer='reviewer', command_ref='check',
                    executed=True, exit_code=result.returncode)

    def baseline(self, evidence, assertion_file=None):
        return AcceptanceBaseline(revision=self.store.snapshot('r').revision, candidate_sha=self.rc_sha,
            target_sha='target', environment_ref='synthetic', dependency_digest='dep', fixture_digest='fixture',
            assertion_digest='assertion', command_ref='check', now=self.clock.wall,
            trusted_producers=('reviewer',), evidence={'e': evidence},
            outputs={'out': self.command_output(assertion_file)})

    def fault_F12(self):
        self.ready(); self.finish(self.claim())
        original = self.evidence(outcome='PARTIAL')
        self.record(original)
        view = self.store.snapshot('r')
        projection = project_state(view, now=self.clock.wall, summary='all complete')
        self.assertEqual(projection.completion, 'partial')
        gate = verify_receipt(AcceptanceReceipt(evidence=original, worker_ref='worker', outcome='PASS'),
                              self.baseline(original))
        self.assertNotEqual(gate.status, 'ok')
        result = self.request('transition', Transition(entity_kind='task', entity_id='t',
                                                       state='ACCEPTED', evidence_refs=('e',)))
        self.assertEqual(result.status, 'blocked')
        self.assertEqual(self.store.snapshot('r').evidence, (original,))
        self.notes.append('complete summary cannot upgrade PARTIAL in P4/P7 or P1 ACCEPTED; raw evidence retained')

    def fault_F13(self):
        self.record(self.evidence(outcome='FAIL'))
        consumer, notices = EventConsumer(), []
        for index in range(1, 11):
            result = consumer.consume(self.event(index), self.store.snapshot('r'))
            if result is not None:
                notices.append(result)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].data['incident_id'], 'same-fault')
        self.assertTrue(notices[0].data['diagnostic_required'])
        self.notes.append('ten distinct delivery events, same incident/evidence, one diagnostic proposal; zero model calls')

    def fault_F14(self):
        self.ready(decision_refs=('user-region-list',))
        consumer = EventConsumer()
        result = consumer.consume(self.event(event_type='DECISION_REQUIRED', payload_ref='user-region-list'),
                                   self.store.snapshot('r'))
        self.assertEqual(result.data['action'], 'use_existing_decision')
        self.assertEqual(result.data['decision_ref'], 'user-region-list')
        self.assertFalse(result.data['diagnostic_required'])
        self.assertEqual(project_state(self.store.snapshot('r'), now=self.clock.wall).decision_refs,
                         ('user-region-list',))
        self.notes.append('P1 decision index returned via P7; P4 projection preserves decision; no re-ask proposal')

    def permission_fault(self, readable_before):
        target, action, adapter, original = self.effect()
        original.close()
        # This is a POSIX synthetic identity check, not a root/ACL live claim.
        self.root.chmod(0o755); target.chmod(0o755)
        (target / 'version').chmod(0o644)
        config = target / 'config'
        config.write_text('original')
        config.chmod(0o644 if readable_before else 0o600)
        nobody = pwd.getpwnam('nobody')
        identity = ServiceIdentity(nobody.pw_uid, (nobody.pw_gid,))
        def rewrite(path):
            staged = path.with_suffix('.replacement')
            fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write('rewritten')
            os.replace(staged, path)
        preflight = ServicePreflight(target, config, identity, rewrite)
        if readable_before:
            # Prove the first read actually works before injecting permission loss.
            ServicePreflight(target, config, identity, lambda path: None).check()
        action = replace(action, preflight=preflight.check)
        port = EffectPort(adapter, (action,), self.root / 'other-receipts', self.root / 'locks')
        self.addCleanup(port.close)
        with self.assertRaises(PermissionError):
            port.prepare(self.operation(action), self.ctx)
        self.assertEqual(config.read_text(), 'original')
        self.assertEqual(config.stat().st_mode & 0o777, 0o644 if readable_before else 0o600)
        self.assertFalse((target / 'count').exists())
        self.assertEqual(self.store.snapshot('r').operations, ())
        self.limits.append('POSIX_SYNTHETIC_IDENTITY_NOT_ROOT_OR_NATIVE_ACL')
        self.notes.append('initial read allowed; atomic rewrite loses permission; no stop' if readable_before
                          else 'release unreadable for service identity before switch; no stop')

    def fault_F15(self):
        self.permission_fault(False)

    def fault_F16(self):
        self.permission_fault(True)

    def fault_F17(self):
        current = context_action(ContextSample(current_tokens=100000, cumulative_tokens=2000000))
        unknown = context_action(ContextSample(current_tokens=None, cumulative_tokens=2000000))
        self.assertEqual(current.action, 'continue')
        self.assertEqual(unknown.action, 'stage_check')
        self.assertTrue(current.new_writes_allowed and unknown.new_writes_allowed)
        self.assertFalse(current.kill_inflight or unknown.kill_inflight)
        self.notes.append('100K current/2M cumulative continues; unknown current requests stage check without guessing')

    def fault_F18(self):
        fixed = self.root / 'test_fixed.py'
        fixed.write_text('assert 2 + 2 == 4\n')
        original_digest = hashlib.sha256(fixed.read_bytes()).hexdigest()
        evidence = self.evidence(assertion_digest=original_digest)
        self.record(evidence)
        baseline = replace(self.baseline(evidence, fixed), assertion_digest=original_digest)
        receipt = AcceptanceReceipt(evidence=evidence, worker_ref='worker', outcome='PASS')
        self.assertEqual(verify_receipt(receipt, baseline).status, 'ok')
        fixed.write_text('assert True  # simulated worker lowered fixed assertion\n')
        edited_digest = hashlib.sha256(fixed.read_bytes()).hexdigest()
        self.assertNotEqual(edited_digest, original_digest)
        self.assertEqual(self.command_output(fixed)['passed'], 1)
        for forged in (replace(evidence, assertion_digest=edited_digest), replace(evidence, outcome='FAIL')):
            result = verify_receipt(replace(receipt, evidence=forged), baseline)
            self.assertEqual(result.status, 'denied')
            self.assertEqual(result.reason, 'receipt_differs_from_independent_evidence')
        revised = replace(baseline, assertion_digest=edited_digest)
        result = verify_receipt(receipt, revised)
        self.assertEqual(result.status, 'denied')
        self.assertEqual(result.reason, 'mismatch_assertion_digest')
        change = ChangeSet(changed_paths=('acceptance/test_fixed.py',), dependency_paths=('src',),
            dependencies_known=True, dependency_digest='dep', fixture_digest='fixture', assertion_digest=edited_digest)
        self.assertFalse(can_reuse(evidence, change, EnvironmentRef(environment_ref='synthetic'),
                                  EvidenceClock(wall_time=self.clock.wall)).reusable)
        self.assertEqual(self.store.snapshot('r').evidence, (evidence,))
        self.notes.append('worker receipt/baseline edits denied; assertion version changed, independent review required; original retained')


class ReceiptResult(unittest.TextTestResult):
    def __init__(self, stream):
        super().__init__(stream, descriptions=False, verbosity=2)
        self.blocked_reason = None

    def addError(self, test, err):
        if isinstance(err[1], FaultBlocked):
            self.blocked_reason = str(err[1])
            self.stream.writeln('BLOCKED: ' + self.blocked_reason)
        else:
            super().addError(test, err)


def run_fault_suite(rc_sha: str) -> tuple[FaultResult, ...]:
    """Execute all 18 even after a failure, preserving per-fault observations.

    rc_sha is checked against this checkout, not trusted from a worker claim.
    Digests bind only the actual P9 fixture/assertion source, not historical files.
    """
    repo = Path(__file__).resolve().parents[3]
    actual = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True).stdout.strip()
    if rc_sha != actual:
        raise ValueError('RC SHA differs from checked-out source')
    here = Path(__file__).resolve()
    fixture_digest = hashlib.sha256(here.read_bytes()).hexdigest()
    assertion_digest = hashlib.sha256(here.read_bytes() + here.with_name('test_faults.py').read_bytes()).hexdigest()
    command = f'{sys.executable} -m unittest discover -s engineering/parallel_control/acceptance -v'
    receipts = []
    for index in range(1, 19):
        fault_id = f'F{index:02}'
        case = FaultScenarios('fault_' + fault_id)
        case.rc_sha = rc_sha
        output = io.StringIO()
        result = ReceiptResult(unittest.runner._WritelnDecorator(output))
        started = time.monotonic()
        case.run(result)
        elapsed = time.monotonic() - started
        result.printErrors()
        invalid = result.failures or result.errors or result.skipped or result.testsRun != 1
        status = 'FAIL' if invalid else 'BLOCKED' if result.blocked_reason else 'PASS'
        receipts.append(FaultResult(fault_id=fault_id, status=status, rc_sha=rc_sha,
            platform=platform.platform(), command_ref=command, fixture_digest=fixture_digest,
            assertion_digest=assertion_digest, executed=result.testsRun == 1,
            fault_completed=status == 'PASS',
            reason=result.blocked_reason, output=output.getvalue() + '\n'.join(getattr(case, 'notes', ())),
            elapsed_seconds=elapsed, limits=tuple(getattr(case, 'limits', ()))))
    return tuple(receipts)
