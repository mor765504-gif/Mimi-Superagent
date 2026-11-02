"""Real Store/ControlClient/Integration.verify, Git preparation/tree identity fixture.

No Git command is executed. Existing fixed checks are real subprocesses in a
private directory; this is isolated adapter evidence, not full candidate/live QA.
"""
from dataclasses import replace
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, RepoBinding, PrincipalBinding, Grant, AcceptanceGate
from engineering.parallel_control.contracts import (TaskSpec, RegisterTask, Transition, ClaimTask,
    ControlRequest, CheckSpec, ImpactSpec, CandidateRun, HostClockSample)
from engineering.parallel_control.integration import Integration
from engineering.parallel_control.service import ControlService, ControlClient
from engineering.parallel_control.store import Store
from engineering.parallel_control.ui26_workshop_accept import WorkshopAcceptance, CandidatePlan, AcceptanceError


class PreparedFixture(Integration):
    def __init__(self, root, impact, combined='combined'):
        super().__init__(root, repo_id='r', controller_epoch=1)
        self.calls = 0
        self.verifies = 0
        tree = root / 'candidate'; tree.mkdir()
        self.run = CandidateRun(run_id='run-fixture', base_sha='base', candidate_sha='input',
            target_sha='target', combined_sha=combined, worktree=tree, impact=impact, status='ok')
    def prepare_candidate(self, base_sha, candidate_sha, impact):
        self.calls += 1
        self._runs[self.run.run_id] = self.run
        self._active = self.run.run_id
        return self.run
    def _tree_matches(self, run):
        return True  # explicit frozen read-only runner fixture; no Git allowed
    def verify_candidate(self, run):
        self.verifies += 1
        return super().verify_candidate(run)
    def close(self):
        self._temp.cleanup()  # fixture tree was never a Git worktree


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u19-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / 'repo'; self.repo.mkdir()
        self.valid_until = time.time()+600
        self.impact = ImpactSpec(write_set=(), checks=(
            CheckSpec(command_ref='unit', argv=(sys.executable,'-c',"print('unit passed')"), assertion_digest='unit-v1', valid_until=self.valid_until),
            CheckSpec(command_ref='smoke', argv=(sys.executable,'-c',"print('smoke passed')"), assertion_digest='smoke-v1', kind='smoke', valid_until=self.valid_until)),
            environment_ref='isolated', dependency_digest='dep', fixture_digest='frozen')
        gates = tuple(AcceptanceGate(acceptance_ref=c.command_ref,candidate_sha='combined', target_sha='target',
            environment_ref='isolated',dependency_digest='dep',fixture_digest='frozen',assertion_digest=c.assertion_digest,
            command_ref=c.command_ref,trusted_producers=('p6.verify',)) for c in self.impact.checks)
        clock = lambda: HostClockSample(wall_time=time.time(),monotonic_time=time.monotonic(),boot_id='u19-fixture-boot')
        self.authority = Authority((RepoBinding(repo_id='r',root=self.repo),), (
            PrincipalBinding(principal_ref='c0',role='C0',repo_id='r'),
            PrincipalBinding(principal_ref='worker',role='WORKER',repo_id='r'),
            PrincipalBinding(principal_ref='p6.verify',role='LUNA',repo_id='r',grant_ref='evidence')),
            (Grant(grant_ref='evidence',principal_ref='p6.verify',repo_id='r',actions=('record_evidence',)),),gates,clock=clock)
        self.c0 = self.authority.bootstrap('c0')
        self.store = Store(self.root/'state', self.authority)
        self.addCleanup(self.store.close)
        self.service = ControlService(self.store, self.store.root/'control.sock', self.authority).start()
        self.addCleanup(self.service.close)
        self.client = ControlClient(self.service.socket_path,self.authority.bind_channel('c0'))
        self.evidence_client = ControlClient(self.service.socket_path,self.authority.bind_channel('p6.verify'))
        self.native('register_task',RegisterTask(task=TaskSpec(task_id='t',repo_id='r',goal='accept',
                    base_sha='combined',acceptance_refs=('unit','smoke'))))
        self.native('transition',Transition(entity_kind='task',entity_id='t',state='READY'))
        self.aid = self.native('claim',ClaimTask(task_id='t',runner_ref='worker')).data['attempt_id']
        self.native('transition',Transition(entity_kind='attempt',entity_id=self.aid,state='STARTING'))
        self.authority.confirm_exit(self.aid,'verified-exit')
        self.native('transition',Transition(entity_kind='attempt',entity_id=self.aid,state='EXITED',result_refs=('verified-exit',)))
        self.native('transition',Transition(entity_kind='task',entity_id='t',state='REVIEW_READY'))
        self.integration = PreparedFixture(self.repo,self.impact)
        self.addCleanup(self.integration.close)
        self.target = 'target'
        self.identity = {'authenticated':True,'principal':'user'}
        self.service_under_test = self.make_companion()
        context = self.service_under_test.context('t',self.identity)
        self.payload = {k:context[k] for k in ('repo_id','task_id','attempt_id','expected_revision','base_sha','candidate_sha','acceptance_refs')}
        self.payload['request_key'] = 'once'
    def native(self,action,payload):
        result=self.client.dispatch(ControlRequest(request_id='setup-'+str(time.time_ns()),expected_revision=self.client.snapshot('r').revision,action=action,payload=payload))
        self.assertEqual(result.status,'ok',result.reason)
        return result
    def make_companion(self):
        return WorkshopAcceptance(client=self.client,evidence_client=self.evidence_client,integration=self.integration,
            repo_id='r',journal_root=self.root/'acceptance',
            plan_for=lambda task,aid:CandidatePlan('base','input',self.integration.run.impact),
            authorize=lambda identity,operation,task:identity['principal']=='user' and task=='t',target_reader=lambda:self.target)
    def dispatch(self):
        return self.service_under_test.dispatch_acceptance(self.payload,self.identity)
    def test_success_repeated_and_restart_read_same_run(self):
        result=self.dispatch()
        self.assertTrue(result['accepted'],result)
        self.assertEqual(result['candidate_sha'],'input')
        self.assertEqual(result['combined_sha'],'combined')
        self.assertEqual(result['task_state'],'ACCEPTED')
        self.assertEqual(len(self.client.snapshot('r').evidence),2)
        self.assertEqual(self.dispatch()['run_id'],result['run_id'])
        self.assertTrue(self.make_companion().context('t',self.identity)['accepted'])
        self.assertEqual((self.integration.calls,self.integration.verifies),(1,1))
        output=Path(result['evidence'][0]['output_refs'][0]).read_text()
        self.assertIn('unit passed',output)
    def test_check_failure_records_output_never_accepts(self):
        bad=replace(self.impact.checks[0],argv=(sys.executable,'-c',"print('actual failure'); raise SystemExit(7)"))
        self.integration.run=replace(self.integration.run,impact=replace(self.impact,checks=(bad,self.impact.checks[1])))
        result=self.dispatch()
        self.assertFalse(result['accepted']); self.assertEqual(result['status'],'failed')
        self.assertEqual(self.client.snapshot('r').tasks[0].state,'REVIEW_READY')
        self.assertIn('actual failure',Path(result['evidence'][0]['output_refs'][0]).read_text())
    def test_store_rejects_expired_and_untrusted_producer(self):
        for mode in ('expired','producer','candidate'):
            with self.subTest(mode=mode):
                original=self.integration.verify_candidate
                def altered(run):
                    records=Integration.verify_candidate(self.integration,run)
                    if mode=='expired': return [replace(e,valid_until=time.time()-1) for e in records]
                    if mode=='producer': return [replace(e,producer='worker') for e in records]
                    return [replace(e,candidate_sha='wrong-combination') for e in records]
                # Each failure scenario gets a separate host journal request slot.
                companion=self.make_companion(); companion.root=self.root/mode; companion.root.mkdir()
                with patch.object(self.integration,'verify_candidate',side_effect=altered):
                    result=companion.dispatch_acceptance(dict(self.payload,expected_revision=self.client.snapshot('r').revision),self.identity)
                self.assertFalse(result['accepted']); self.assertNotEqual(self.client.snapshot('r').tasks[0].state,'ACCEPTED')
    def test_wrong_input_and_revision_rejected_before_checks(self):
        for extra in ({'candidate_sha':'other'},{'attempt_id':'old'},{'expected_revision':0}):
            with self.assertRaises(AcceptanceError):
                self.service_under_test.dispatch_acceptance(dict(self.payload,**extra),self.identity)
        self.assertEqual(self.integration.calls,0)
    def test_combined_baseline_mismatch_and_target_change_fail_closed(self):
        self.integration.run=replace(self.integration.run,combined_sha='unexpected')
        self.assertFalse(self.dispatch()['accepted'])
        self.assertNotEqual(self.client.snapshot('r').tasks[0].state,'ACCEPTED')
    def test_expiry_target_and_plan_change_invalidate_projection(self):
        self.assertTrue(self.dispatch()['accepted'])
        self.target='advanced'
        self.assertFalse(self.service_under_test.context('t',self.identity)['accepted'])
        self.target='target'
        original=self.service_under_test.plan_for
        self.service_under_test.plan_for=lambda task,aid:CandidatePlan('base','new-input',self.impact)
        self.assertFalse(self.service_under_test.context('t',self.identity)['accepted'])
        self.service_under_test.plan_for=original
        with patch('engineering.parallel_control.ui26_workshop_accept.time.time',return_value=self.valid_until+1):
            self.assertFalse(self.service_under_test.context('t',self.identity)['accepted'])
    def test_conflict_and_identity(self):
        self.dispatch()
        with self.assertRaises(AcceptanceError):
            self.service_under_test.dispatch_acceptance(dict(self.payload,request_key='duplicate'),self.identity)
        with self.assertRaises(AcceptanceError):
            self.service_under_test.context('t',{'authenticated':True,'principal':'intruder'})
    def test_lost_native_ack_replays_exact_request_without_rechecking(self):
        real=self.evidence_client.dispatch
        failed=[False]
        def lost(request):
            result=real(request)
            if not failed[0]:
                failed[0]=True
                raise OSError('reply lost after committed evidence')
            return result
        with patch.object(self.evidence_client,'dispatch',side_effect=lost):
            first=self.dispatch()
        self.assertFalse(first['accepted'])
        result=self.dispatch()
        self.assertTrue(result['accepted'],result)
        self.assertEqual((self.integration.calls,self.integration.verifies),(1,1))
        self.assertEqual(len(self.client.snapshot('r').evidence),2)
    def test_interrupted_host_and_changed_attempt_keep_history_unaccepted(self):
        result=self.dispatch()
        path=self.service_under_test._path('t',self.aid)
        saved=json.loads(path.read_text())
        saved.update(stage='verifying',status='running')
        saved['steps'].pop('accepted')
        self.service_under_test._save(path,saved)
        observed=self.make_companion().context('t',self.identity)
        self.assertEqual(observed['state'],'UNKNOWN')
        self.assertFalse(observed['accepted'])
        # A changed current attempt in a native read invalidates this request;
        # the fixture isolates this projection race, it does not mutate Store.
        view=self.client.snapshot('r')
        moved=replace(view,tasks=(replace(view.tasks[0],current_attempt_id='new-attempt'),))
        self.assertFalse(self.service_under_test._view(saved,moved)['accepted'])

    def test_lost_check_result_never_reexecutes(self):
        with patch.object(self.integration,'verify_candidate',side_effect=OSError('host disconnected')):
            result=self.dispatch()
        self.assertEqual(result['status'],'unknown')
        self.assertFalse(self.dispatch()['accepted'])
        self.assertEqual(self.integration.verifies,0)


if __name__=='__main__': unittest.main()
