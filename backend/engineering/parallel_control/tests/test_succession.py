import unittest
from dataclasses import replace
import test_store as fixtures
from engineering.parallel_control.contracts import *
from engineering.parallel_control.succession import Succession, Observation

class SuccessionTests(unittest.TestCase):
    setUp=fixtures.StoreTests.setUp
    request=fixtures.StoreTests.request
    task=fixtures.StoreTests.task
    register=fixtures.StoreTests.register
    claim=fixtures.StoreTests.claim
    op=fixtures.StoreTests.op
    def prepare(self):
        state=self.store.handoff_state('r')
        result=self.store.prepare_reconciled_handoff('r','cp','next',expected_epoch=1,
            expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.authority)
        self.assertEqual(result.status,'ok')
        self.assertIn('checkpoint',result.data)
    def activate(self,**overrides):
        state=self.store.handoff_state('r')
        args=dict(expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.authority)
        args.update(overrides)
        return self.store.activate_reconciled_successor('r','cp',1,'next',**args)
    def test_stale_controller_resume(self):
        self.register(); aid=self.claim(); self.prepare()
        self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.activate().status,'ok')
        for action,payload in (('claim',ClaimTask(task_id='t',runner_ref='worker')),
                ('transition',Transition(entity_kind='attempt',entity_id=aid,state='CANCEL_REQUESTED')),
                ('accept_operation',AcceptOperation(operation=replace(self.op(),kind='merge'))),
                ('set_capacity',SetCapacity(workers=2))):
            self.assertEqual(self.request(action,payload).status,'stale')
        self.assertEqual(self.activate().status,'stale')
        self.assertEqual(self.store.snapshot('r').controller_epoch,2)
    def test_worker_authority_separate(self):
        self.register(); aid=self.claim(); worker=self.authority.issue_context('worker')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=worker).status,'ok')
        self.prepare(); self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.activate().status,'ok')
        self.authority.confirm_exit(aid,'exit')
        result=self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('exit',)),ctx=worker,request_id='receipt')
        self.assertEqual(result.status,'ok')
        count=len(self.store.events(0,100))
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('exit',)),ctx=worker,request_id='receipt',revision=result.revision-1),result)
        self.assertEqual(len(self.store.events(0,100)),count)
        new=self.authority.issue_context('next')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=aid),ctx=new).status,'ok')
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='t',state='BLOCKED'),ctx=new).status,'ok')
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='t',state='READY'),ctx=new).status,'ok')
        next_attempt=self.request('claim',ClaimTask(task_id='t',runner_ref='worker'),ctx=new).data['attempt_id']
        self.assertNotEqual(aid,next_attempt)
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('late',)),ctx=worker).status,'stale')
    def test_checkpoint_catchup(self):
        self.register(); aid=self.claim(); worker=self.authority.issue_context('worker')
        self.prepare()
        checkpoint=self.store.checkpoint('cp','r')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=worker).status,'ok')
        succession=Succession(self.store,'r','next')
        readiness=succession.reconcile_successor('cp',[])
        self.assertEqual(readiness.status,'blocked','cold handoff cannot kill a running native worker')
        self.authority.confirm_exit(aid,'exit')
        self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('exit',)),ctx=worker)
        readiness=succession.reconcile_successor('cp',[])
        self.assertEqual(readiness.status,'blocked','sink must acknowledge next epoch')
        self.authority.allow_successor('cp','next',2)
        readiness=succession.reconcile_successor('cp',[])
        self.assertEqual(readiness.status,'ok')
        self.assertEqual([e.seq for e in readiness.events],[e.seq for e in self.store.events(checkpoint.through_seq,100)])
        self.assertEqual(readiness.view.attempts[0].state,'EXITED')
        self.assertEqual(succession.activate_successor('cp',1,'next').controller_epoch,2)
        self.assertEqual(len(self.store.snapshot('r').attempts),1)
    def test_unreconciled_operation_and_watermark_block(self):
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=self.op())).status,'ok')
        self.prepare(); self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.activate().status,'blocked')
        state=self.store.handoff_state('r')
        self.assertEqual(self.activate(through_seq=state.through_seq-1).status,'stale')
        self.assertEqual(self.store.snapshot('r').controller_epoch,1)
        self.assertEqual(len(self.store.snapshot('r').claims),1)
    def test_prepare_successor_is_persistent(self):
        succession=Succession(self.store,'r','next')
        checkpoint=succession.prepare_successor(self.ctx)
        self.assertEqual(self.store.handoff_state('r').controller_state,'DRAINING')
        self.assertEqual(self.store.checkpoint(checkpoint.checkpoint_id,'r'),checkpoint)
        self.assertFalse(self.store.handoff_state('r').new_writes_allowed)
    def test_observation_changed_after_reconciliation_blocks_activation(self):
        self.prepare(); self.authority.allow_successor('cp','next',2)
        succession=Succession(self.store,'r','next')
        self.assertEqual(succession.reconcile_successor('cp',[]).status,'ok')
        reviewer=self.authority.issue_context('reviewer')
        # A late independent receipt changes the exact revision/watermark being accepted.
        self.request('record_evidence',RecordEvidence(evidence=fixtures.StoreTests.evidence(self)),ctx=reviewer)
        with self.assertRaises(PermissionError): succession.activate_successor('cp',1,'next')
        self.assertEqual(self.store.snapshot('r').controller_epoch,1)
        self.assertEqual(succession.reconcile_successor('cp',[]).status,'ok')
        self.assertEqual(succession.activate_successor('cp',1,'next').controller_epoch,2)
    def test_process_identity_mismatch_blocks_cold_handoff(self):
        self.register(); aid=self.claim()
        worker=self.authority.issue_context('worker')
        process=ProcessRef(start_token='start',pid=42,start_identity='started-at',boot_identity='boot',runner_ref='worker')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state,process_ref=process),ctx=worker).status,'ok')
        self.authority.confirm_exit(aid,'exit')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('exit',)),ctx=worker).status,'ok')
        self.prepare(); self.authority.allow_successor('cp','next',2)
        succession=Succession(self.store,'r','next')
        self.assertEqual(succession.reconcile_successor('cp',[Observation(attempt_id=aid,state='EXITED',process_ref=replace(process,start_identity='reused-pid'))]).status,'blocked')
        self.assertEqual(succession.reconcile_successor('cp',[Observation(attempt_id=aid,state='EXITED',process_ref=process)]).status,'ok')
