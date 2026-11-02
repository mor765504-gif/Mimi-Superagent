from test_store import StoreTests
from engineering.parallel_control.contracts import *
from engineering.parallel_control.authority import *

class AuthorityTests(StoreTests):
    # Run only this subclass's authority methods, not its inherited store suite.
    def test_principal_not_payload(self):
        fake=HostContext(principal_ref='c0',role='C0',controller_epoch=1,grant_ref=None,repo_id='r')
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2),ctx=fake).status,'denied')
        luna=self.authority.issue_context('reviewer')
        self.assertEqual(self.request('claim',ClaimTask(task_id='t',runner_ref='worker'),ctx=luna).status,'denied')
        worker=self.authority.issue_context('worker')
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence(producer='reviewer')),ctx=worker).status,'denied')
    def test_c1_scope_and_grant_revocation(self):
        self.authority.principals['c1']=PrincipalBinding(principal_ref='c1',role='C1',repo_id='r',grant_ref='cg')
        self.authority.bind_grant(Grant(grant_ref='cg',principal_ref='c1',repo_id='r',actions=('register_task',),task_ids=('allowed',),resource_ids=('path:src',)))
        ctx=self.authority.issue_context('c1')
        self.assertEqual(self.request('register_task',RegisterTask(task=self.task('forbidden')),ctx=ctx).status,'denied')
        self.assertEqual(self.request('register_task',RegisterTask(task=self.task('allowed')),ctx=ctx,request_id='grant-once').status,'ok')
        self.authority.bind_grant(Grant(grant_ref='cg',principal_ref='c1',repo_id='r',actions=(),task_ids=('allowed',)))
        req=ControlRequest(request_id='grant-once',expected_revision=0,action='register_task',payload=RegisterTask(task=self.task('allowed')))
        self.assertEqual(self.store.dispatch(req,ctx).status,'denied')
    def test_observe_only(self):
        self.authority.enforcement_mode='OBSERVE_ONLY'
        self.assertEqual(self.request('register_task',RegisterTask(task=self.task())).status,'denied')
    def test_no_self_certified_producer(self):
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence()),ctx=self.ctx).status,'denied')
    def test_grant_expiry(self):
        self.authority.bind_grant(Grant(grant_ref='og',principal_ref='c0',repo_id='r',actions=('accept_operation',),resource_ids=('svc',),operation_ids=('op',),expires_at=0))
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=self.op())).status,'denied')

# Reuse fixtures only: remove inherited test methods from discovery.
for _name in dir(StoreTests):
    if _name.startswith('test_'): setattr(AuthorityTests,_name,None)
del StoreTests
