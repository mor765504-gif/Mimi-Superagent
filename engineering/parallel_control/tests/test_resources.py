from test_store import StoreTests
from engineering.parallel_control.contracts import *

class ResourceTests(StoreTests):
    def test_prefix_conflict(self):
        self.register(); self.claim()
        self.register(self.task('nested',write=('src/sub/file.py',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='nested',runner_ref='worker')).status,'blocked')
        self.register(self.task('independent',write=('src2/file.py',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='independent',runner_ref='worker')).status,'ok')
    def test_shared_read_and_writer(self):
        for tid in ('a','b'):
            self.register(self.task(tid,write=(),read_set=('src/file',)))
            self.claim(tid)
        self.register(self.task('c',write=('src',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='c',runner_ref='worker')).status,'blocked')
    def test_symlink_escape_and_alias(self):
        outside=self.root/'outside'; outside.mkdir()
        (self.repo/'link').symlink_to(outside,target_is_directory=True)
        self.assertEqual(self.request('register_task',RegisterTask(task=self.task(write=('link/file',)))).status,'denied')
        (self.repo/'src').mkdir(); (self.repo/'alias').symlink_to(self.repo/'src',target_is_directory=True)
        self.register(); self.claim()
        self.register(self.task('alias-task',write=('alias/file',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='alias-task',runner_ref='worker')).status,'blocked')
    def test_symlink_retarget_at_admission(self):
        (self.repo/'real').mkdir(); (self.repo/'link').symlink_to(self.repo/'real',target_is_directory=True)
        self.register(self.task(write=('link/file',)))
        (self.repo/'link').unlink(); (self.repo/'link').symlink_to(self.root,target_is_directory=True)
        self.assertEqual(self.request('claim',ClaimTask(task_id='t',runner_ref='worker')).status,'denied')
    def test_target_exclusive_and_undeclared(self):
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=self.op())).status,'ok')
        self.authority.bind_grant(__import__('engineering.parallel_control.authority',fromlist=['Grant']).Grant(grant_ref='og2',principal_ref='c0',repo_id='r',actions=('accept_operation',),resource_ids=('svc',),operation_ids=('op2',)))
        op=Operation(op_id='op2',kind='deploy',target_ref='svc',payload_digest='d2',expected_target_version='v1',grant_ref='og2')
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=op)).status,'blocked')
        self.assertEqual(len(self.store.snapshot('r').operations),1)
    def test_release_needs_executor_exit(self):
        self.register(); aid=self.claim()
        self.authority.bind_grant(__import__('engineering.parallel_control.authority',fromlist=['Grant']).Grant(grant_ref='wg',principal_ref='worker',repo_id='r',actions=('transition','release_resources'),task_ids=('t',)))
        ctx=self.authority.issue_context('worker')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=ctx).status,'ok')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('model-claimed-exit',)),ctx=ctx).status,'denied')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=aid)).status,'blocked')
        self.authority.confirm_exit(aid,'exit-receipt')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('exit-receipt',)),ctx=ctx).status,'ok')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=aid)).status,'ok')

for _name in dir(StoreTests):
    if _name.startswith('test_'): setattr(ResourceTests,_name,None)
del StoreTests
