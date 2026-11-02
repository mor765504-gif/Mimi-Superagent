"""D02-RECOVERY-IFACE/1: real files/flock; synthetic provider only.

MM1 owns this file through its final verification. MM2 takes ownership after
C1 accepts that handoff. All temporary stores stay inside this checkout.
"""
from contextlib import contextmanager
from dataclasses import replace
import errno
import hashlib
import importlib
import json
import multiprocessing
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from adapters.capability_contracts import CapabilityResult, MaterialRef, ProviderJob
from adapters.multimodal import production as p
from adapters.multimodal.jobs import JobRunner
from adapters.multimodal.providers.bailian import BailianBinding
from .bailian_fakes import binding_values


def material():
    raw = b'SYNTHETIC ORIGINAL'
    return MaterialRef({'source_id':'test'}, 'v1', hashlib.sha256(raw).hexdigest(),
        'text/plain', 'test.txt', 'blob:original', '2026-10-10T00:00:00Z', (), 'original'), raw


class Provider:
    def __init__(self, budget, entered=None, leave=None):
        self.binding = BailianBinding(**binding_values(budget_ref=p.BUDGET_REF,
            data_policy=('image',), allowed_model_ids=('qwen3-vl-flash',)))
        self.usage_sink = budget
        self.calls = 0
        self.polls = 0
        self.entered, self.leave = entered, leave

    def request(self, task, binding):
        self.calls += 1
        self.usage_sink.reserve(task_ref=task['task_ref'],attempt_id=task['attempt_id'],
            model_id=task['model_id'], budget_ref=p.BUDGET_REF)
        self.usage_sink.claim_dispatch(task['attempt_id'])
        if self.entered:
            self.entered.set()
            if not self.leave.wait(8): raise RuntimeError('test_barrier_timeout')
        return {'choices':[{'message':{'content':'SYNTHETIC RESULT'}}], 'usage':{'total_tokens':1}}

    def submit(self, task, binding):
        self.request(task,binding)
        return {'output':{'task_id':'remote-1'}}

    def poll(self, job_id, binding, **kw):
        self.polls += 1
        return {'output':{'task_id':job_id,'task_status':'RUNNING'}}


def process_writer(root, control, ready, leave, kind):
    store = p.MMJobStore(root,control_root=control)
    guard=store.recovery_guard()
    with guard.writer():
        ready.set()
        if not leave.wait(8): raise RuntimeError('test_barrier_timeout')
        if kind=='material':
            ref,raw=material()
            p.MaterialRegistry(root,'test',recovery_guard=guard).register(ref,raw,category='image')
        else:
            p.MonthlyBudget(root,recovery_guard=guard).reserve(task_ref='writer',attempt_id='writer',
                budget_ref=p.BUDGET_REF,model_id='qwen3-vl-flash')


def process_claim_crash(root, control, ref_dict):
    store=p.MMJobStore(root,control_root=control)
    with store.operation(attempt_id='crash',kind='start'):
        store.claim_dispatch('crash')
        import os
        os._exit(0)


def process_restore_crash(root, control, manifest, stage):
    import os
    guard=p.MMJobStore(root,control_root=control).guard
    if stage=='FROZEN':
        with guard.snapshot_fence(recovery_id=stage,expected_epoch=guard.status()['store_epoch'],
                mode='reject',deadline=time.monotonic()+2):os._exit(0)
    restore=guard.begin_restore(recovery_id=stage,snapshot_manifest=manifest)
    if stage=='RECONCILING':
        guard._files=lambda:os._exit(0)
        guard.reconcile(restore)
    elif stage=='READY_TO_ACTIVATE':guard.reconcile(restore)
    os._exit(0)


def process_restore_writer(root, control, manifest, package, entered, leave, replay, connection):
    """Remain alive after copying, then retry the same ticket after takeover."""
    guard=p.MMJobStore(root,control_root=control).guard
    ticket=guard.begin_restore(recovery_id='process-a',snapshot_manifest=manifest)
    original=shutil.copyfileobj
    def pause_copy(source,target,*args,**kwargs):
        target.write(source.read(1));target.flush();entered.set()
        if not leave.wait(8):raise RuntimeError('test_barrier_timeout')
        return original(source,target,*args,**kwargs)
    with patch.object(shutil,'copyfileobj',pause_copy):
        guard.restore_copy(ticket,'jobs.json',Path(package)/'jobs.json')
    connection.send('copied')
    if not replay.wait(8):raise RuntimeError('test_barrier_timeout')
    original_open=p.os.open;opened=[]
    def observe_open(path,*args,**kwargs):
        opened.append(str(path))
        return original_open(path,*args,**kwargs)
    with patch.object(p.os,'open',observe_open):
        try:guard.restore_copy(ticket,'jobs.json',Path(package)/'jobs.json')
        except p.MMRecoveryError as error:connection.send((error.gap,opened))
        else:connection.send(('unexpected_success',opened))
    connection.close()


def process_restore_replace_crash(root, control, manifest, package):
    """Crash after the real target replacement, before its directory fsync."""
    guard=p.MMJobStore(root,control_root=control).guard
    ticket=guard.begin_restore(recovery_id='replace-crash',snapshot_manifest=manifest)
    original=p.os.replace
    def replace_then_crash(source,target):
        original(source,target)
        if Path(target)==Path(root)/'jobs.json':p.os._exit(0)
    with patch.object(p.os,'replace',replace_then_crash):
        guard.restore_copy(ticket,'jobs.json',Path(package)/'jobs.json')
    raise AssertionError('expected crash point was not reached')


class MMRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).parent,prefix='mm-recovery-')
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve()
        self.root=self.base/'data'; self.control=self.base/'host-control'
        for path in (self.root,self.control): path.mkdir(mode=0o700)
        cls=getattr(p,'MMJobStore',None)
        self.assertIsNotNone(cls,'explicit MM lifecycle store is missing')
        self.store=cls(self.root,control_root=self.control)
        self.guard=self.store.recovery_guard()
        self.guard.initialize_live()
        self.ref,raw=material()
        self.registry=p.MaterialRegistry(self.root,'test',recovery_guard=self.guard)
        self.registry.register(self.ref,raw,category='image')
        self.budget=p.MonthlyBudget(self.root,recovery_guard=self.guard)
        self.provider=Provider(self.budget)
        self.releases=[]

    def release(self,candidate,**kw):
        self.releases.append(kw)
        return candidate

    def runner(self,callback=None):
        return JobRunner(self.provider,self.store.for_invocation(material_ref=self.ref,
            release_result=callback or self.release),self.store.artifact_sink)

    def task(self,attempt='a'):
        return dict(attempt_id=attempt,task_ref='task:'+attempt,model_id='qwen3-vl-flash',
                    data_category='image',options={},payload={})

    def start(self,attempt='a',runner=None,asynchronous=False):
        self.guard.authorize_attempt(attempt)
        return (runner or self.runner()).start(self.task(attempt),self.provider.binding,
            material_ref=self.ref,track_ids=[],asynchronous=asynchronous)

    def fence(self,mode='reject',deadline=None):
        return self.guard.snapshot_fence(recovery_id='backup',expected_epoch=self.guard.status()['store_epoch'],
            mode=mode,deadline=time.monotonic()+2 if deadline is None else deadline)

    def test_unbound_production_store_does_not_dispatch_or_release(self):
        result=JobRunner(self.provider,self.store,self.store.artifact_sink).start(self.task(),
            self.provider.binding,material_ref=self.ref,track_ids=[])
        self.assertEqual(result.status,'unavailable')
        self.assertIsNone(result.data)
        self.assertEqual(self.provider.calls,0)
        self.assertEqual(self.releases,[])

    def test_host_attempt_required_and_positive_new_attempt(self):
        denied=self.runner().start(self.task(),self.provider.binding,material_ref=self.ref,track_ids=[])
        self.assertEqual(denied.status,'needs_authorization')
        self.assertEqual(self.provider.calls,0)
        result=self.start()
        self.assertEqual(result.status,'ok')
        self.assertIn('SYNTHETIC RESULT',json.dumps(result.to_dict()['data']))
        self.assertEqual(len(self.releases),1)
        self.assertEqual(self.releases[0]['material_ref'],self.ref)
        self.assertEqual(self.releases[0]['attempt_id'],'a')
        self.assertEqual(self.releases[0]['store_epoch'],self.guard.status()['store_epoch'])
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(len(self.releases),2)

    def test_callback_denial_strips_all_candidate_data_and_refs(self):
        def deny(candidate,**kw): raise PermissionError('private sentinel')
        result=self.start(runner=self.runner(deny))
        self.assertEqual(result.status,'needs_authorization')
        self.assertIsNone(result.data)
        self.assertEqual(result.evidence_refs,())
        self.assertEqual(result.usage_refs,())
        self.assertEqual(result.job_ref,'a')
        job,meta=self.store.load('a')
        self.assertEqual(job.state,'succeeded')
        self.assertTrue(job.usage_refs)
        self.assertIn('SYNTHETIC RESULT',json.dumps(meta))

    def test_snapshot_rejects_active_provider_drain_saves_but_denies_release(self):
        entered,leave=threading.Event(),threading.Event()
        self.provider.entered,self.provider.leave=entered,leave
        output=[]
        thread=threading.Thread(target=lambda: output.append(self.start()))
        thread.start(); self.addCleanup(lambda: (leave.set(),thread.join(8)))
        self.assertTrue(entered.wait(5))
        self.assertEqual(self.guard.status()['active_provider_calls'],1)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
            with self.fence(): pass
        drain_entered=threading.Event(); manifests=[]
        def drain():
            with self.fence('drain') as ticket:
                manifests.append(self.guard.snapshot_manifest(ticket));drain_entered.set()
        quiescing=threading.Event();original_control=self.guard._control
        @contextmanager
        def observe_control(*a,**kw):
            with original_control(*a,**kw) as head:yield head
            if head['state']=='QUIESCING':quiescing.set()
        observer=patch.object(self.guard,'_control',observe_control)
        observer.start();self.addCleanup(observer.stop)
        drain_thread=threading.Thread(target=drain);drain_thread.start()
        self.addCleanup(lambda: (leave.set(),drain_thread.join(8)))
        self.assertTrue(quiescing.wait(3))
        self.assertEqual(self.guard.status()['state'],'QUIESCING')
        blocked=self.runner().start(self.task('new'),self.provider.binding,material_ref=self.ref,track_ids=[])
        self.assertEqual(blocked.status,'unavailable')
        self.assertFalse(drain_entered.is_set())
        leave.set();thread.join(5);drain_thread.join(5)
        self.assertFalse(thread.is_alive());self.assertFalse(drain_thread.is_alive())
        self.assertEqual(output[0].status,'unavailable')
        self.assertIsNone(output[0].data)
        self.assertEqual(self.releases,[])
        self.assertIn('jobs.json',manifests[0]['files'])
        self.assertEqual(self.store.load('a')[0].state,'succeeded')

    def test_cross_process_writer_is_in_same_snapshot_fence(self):
        ctx=multiprocessing.get_context('spawn')
        for kind in ('material','budget'):
            with self.subTest(kind=kind):
                ready,leave=ctx.Event(),ctx.Event()
                proc=ctx.Process(target=process_writer,args=(str(self.root),str(self.control),ready,leave,kind))
                proc.start()
                try:
                    self.assertTrue(ready.wait(5))
                    with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
                        with self.fence():pass
                finally:leave.set();proc.join(8)
                self.assertEqual(proc.exitcode,0)

    def test_snapshot_files_are_closed_and_guard_ticket_cannot_be_forged(self):
        self.start()
        with self.fence() as ticket:
            manifest=self.guard.snapshot_manifest(ticket)
            package=self.base/'snapshot';package.mkdir()
            for name,row in manifest['files'].items():
                shutil.copyfile(self.root/name,package/name)
                self.assertEqual(hashlib.sha256((package/name).read_bytes()).hexdigest(),row['sha256'])
            self.assertEqual(self.guard.snapshot_manifest(ticket),manifest)
            for forbidden in ('mm-control.json','host.json','mm-domain.json'):
                self.assertNotIn(forbidden,manifest['files'])
            with self.assertRaises(p.MMRecoveryError): self.registry.register(self.ref,b'SYNTHETIC ORIGINAL',category='image')
        with self.assertRaises(p.MMRecoveryError):self.guard.snapshot_manifest(ticket)
        with self.assertRaises(p.MMRecoveryError):self.guard.snapshot_manifest(dict(store_epoch=manifest['store_epoch']))
        (self.root/'original-missing').write_text('irrelevant')
        filename=self.registry.row(self.ref)['filename'];(self.root/filename).unlink()
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_reference_missing'):
            with self.fence() as ticket:self.guard.snapshot_manifest(ticket)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')

    def test_claim_crash_and_restarted_missing_attempt_never_dispatch(self):
        self.guard.authorize_attempt('crash')
        ctx=multiprocessing.get_context('spawn')
        proc=ctx.Process(target=process_claim_crash,args=(str(self.root),str(self.control),self.ref.to_dict()))
        proc.start();proc.join(8);self.assertEqual(proc.exitcode,0)
        result=self.runner().start(self.task('crash'),self.provider.binding,material_ref=self.ref,track_ids=[])
        self.assertEqual(result.status,'unknown')
        self.assertEqual(self.provider.calls,0)
        self.assertEqual(self.guard.status()['active_provider_calls'],0)

    def test_provider_success_save_failure_is_not_permission_to_resubmit(self):
        with patch.object(self.store,'save',side_effect=OSError('disk full')):
            first=self.start()
        self.assertEqual(first.status,'unknown')
        self.assertEqual(self.runner().start(self.task(),self.provider.binding,material_ref=self.ref,track_ids=[]).status,'unknown')
        self.assertEqual(self.provider.calls,1)

    def test_artifact_ack_and_usage_ack_save_failures_are_idempotent(self):
        self.guard.authorize_attempt('a')
        original=self.store.save
        def fail_after_ack(job,meta):
            if job.usage_refs or job.artifact_refs:raise OSError('save after ack')
            original(job,meta)
        with patch.object(self.store,'save',side_effect=fail_after_ack):self.start()
        self.assertEqual(len(self.budget.snapshot()['usage']),1)
        result=self.runner().resume('a')
        self.assertEqual(result.status,'ok')
        self.assertEqual(self.provider.calls,1)
        job,meta=self.store.load('a')
        original_bytes=(self.root/job.artifact_refs[0].removeprefix('blob:')).read_bytes()
        with patch.object(self.store,'save',side_effect=fail_after_ack):
            with self.store.operation(attempt_id='a',kind='resume'):
                self.store.artifact_sink(attempt_id='a',material_ref=self.ref,content=original_bytes,mime='application/json')
        self.assertEqual(len(list(self.root.glob('result-*'))),1)

    def test_same_attempt_concurrent_start_resume_never_double_dispatch(self):
        entered,leave=threading.Event(),threading.Event()
        self.provider.entered,self.provider.leave=entered,leave
        self.guard.authorize_attempt('a')
        results=[]
        first=threading.Thread(target=lambda:results.append(self.start()))
        first.start();self.assertTrue(entered.wait(5))
        second=threading.Thread(target=lambda:results.append(self.runner().resume('a')))
        second.start();leave.set();first.join(5);second.join(5)
        self.assertEqual([r.status for r in results],['ok','ok'])
        self.assertEqual(self.provider.calls,1)
        self.assertTrue(self.store.load('a')[0].artifact_refs)

    def test_remote_job_snapshot_reports_remote_pending_and_resume_only_polls(self):
        first=self.start(asynchronous=True)
        self.assertEqual(first.status,'running')
        with self.fence() as ticket:
            report=self.guard.snapshot_manifest(ticket)
            self.assertEqual(report['remote_pending_attempts'],['a'])
            self.assertEqual(self.guard.status()['active_provider_calls'],0)
        resumed=self.runner().resume('a')
        self.assertEqual(resumed.status,'running')
        self.assertEqual(self.provider.calls,1);self.assertEqual(self.provider.polls,1)

    def test_restore_old_missing_attempt_cannot_activate_or_redispatch(self):
        old,package=self.copy_snapshot()
        self.start()
        restore=self.guard.begin_restore(recovery_id='restore',snapshot_manifest=old)
        for name in old['files']:self.guard.restore_copy(restore,name,package/name)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_reconciliation_required'):self.guard.reconcile(restore)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        result=self.runner().start(self.task(),self.provider.binding,material_ref=self.ref,track_ids=[])
        self.assertEqual(result.status,'unavailable');self.assertEqual(self.provider.calls,1)
        self.guard.abort(restore)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')

    def test_current_snapshot_restore_activates_then_new_legal_attempt_succeeds(self):
        first=self.start()
        job,meta=self.store.load('a');budget=self.budget.snapshot()
        manifest,package=self.copy_snapshot()
        old_epoch=self.guard.status()['store_epoch']
        # Missing files model damage before recovery begins, not a restore writer.
        for name in manifest['files']:(self.root/name).unlink()
        restore=self.guard.begin_restore(recovery_id='restore',snapshot_manifest=manifest)
        self.assertNotEqual(self.guard.status()['store_epoch'],old_epoch)
        for name,row in manifest['files'].items():
            self.guard.restore_copy(restore,name,package/name)
            raw=(self.root/name).read_bytes()
            self.assertEqual(len(raw),row['size'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])
        ready=self.guard.reconcile(restore)
        self.assertEqual(self.guard.status()['state'],'READY_TO_ACTIVATE')
        with self.assertRaises(p.MMRecoveryError):self.guard.activate(dict(ready=True))
        self.guard.activate(ready)
        resumed=self.runner().resume('a')
        self.assertEqual(resumed.status,'ok')
        self.assertEqual(resumed.evidence_refs,first.evidence_refs)
        self.assertEqual(resumed.usage_refs,first.usage_refs)
        self.assertEqual(self.store.load('a'),(job,meta))
        self.assertEqual(self.budget.snapshot(),budget)
        self.assertEqual(self.registry.row(self.ref)['material'],self.ref.to_dict())
        self.assertEqual(self.start('new').status,'ok')
        self.assertEqual(self.provider.calls,2)
        after=self.budget.snapshot()
        self.assertEqual(after['attempts']['a'],budget['attempts']['a'])
        self.assertEqual(after['usage']['a'],budget['usage']['a'])
        self.assertEqual(set(after['attempts']),{'a','new'})
        self.assertEqual(set(after['usage']),{'a','new'})
        self.assertEqual(sum(row['requests'] for row in after['months'].values()),2)

    def copy_snapshot(self):
        package=self.base/'snapshot'
        package.mkdir()
        with self.fence() as ticket:
            manifest=self.guard.snapshot_manifest(ticket)
            for name,row in manifest['files'].items():
                shutil.copyfile(self.root/name,package/name)
                raw=(package/name).read_bytes()
                self.assertEqual(len(raw),row['size'])
                self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])
            self.assertEqual(self.guard.snapshot_manifest(ticket),manifest)
        return manifest,package

    def run_thread(self, action):
        done=threading.Event();results=[];errors=[]
        def run():
            try:results.append(action())
            except Exception as error:errors.append(error)
            finally:done.set()
        thread=threading.Thread(target=run);thread.start()
        self.addCleanup(lambda:thread.join(5))
        return thread,done,results,errors

    def test_restore_copy_excludes_takeover_and_stale_ticket_cannot_open_files(self):
        manifest,package=self.copy_snapshot()
        restore=self.guard.begin_restore(recovery_id='host-a',snapshot_manifest=manifest)
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        entered,leave=threading.Event(),threading.Event()
        original=shutil.copyfileobj
        def pause_copy(source,target,*args,**kwargs):
            # Pause after actual restore bytes were written, with more to copy.
            target.write(source.read(1));target.flush();entered.set()
            if not leave.wait(5):raise RuntimeError('test_barrier_timeout')
            return original(source,target,*args,**kwargs)
        with patch.object(shutil,'copyfileobj',pause_copy):
            worker,done,results,errors=self.run_thread(
                lambda:self.guard.restore_copy(restore,'jobs.json',package/'jobs.json'))
            self.addCleanup(leave.set)
            self.assertTrue(entered.wait(3))
            try:
                with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
                    restarted.begin_restore(recovery_id='host-b',snapshot_manifest=manifest)
                self.assertEqual(restarted.status()['store_epoch'],restore.store_epoch)
            finally:leave.set()
            self.assertTrue(done.wait(4))
        self.assertEqual(errors,[])
        replacement=restarted.begin_restore(recovery_id='host-b',snapshot_manifest=manifest)
        self.assertNotEqual(replacement.store_epoch,restore.store_epoch)
        for name in manifest['files']:restarted.restore_copy(replacement,name,package/name)
        for stage in ('QUARANTINED','READY'):
            with self.subTest(stage=stage):
                if stage=='READY':restarted.activate(restarted.reconcile(replacement))
                before=(self.root/'jobs.json').read_bytes();opens=[];original_open=p.os.open
                def observe_open(path,*args,**kwargs):
                    opens.append(Path(path))
                    return original_open(path,*args,**kwargs)
                with patch.object(p.os,'open',observe_open):
                    with self.assertRaisesRegex(p.MMRecoveryError,'mm_invalid_restore_ticket'):
                        self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
                self.assertNotIn(self.root/'jobs.json',opens)
                self.assertNotIn(package/'jobs.json',opens)
                self.assertEqual((self.root/'jobs.json').read_bytes(),before)
                self.assertEqual(list(self.root.glob('.mm-restore-*')),[])
                self.assertEqual(restarted.status()['state'],stage)

    def test_restore_copy_rejects_invalid_paths_source_and_ticket_without_changing_bytes(self):
        manifest,package=self.copy_snapshot()
        restore=self.guard.begin_restore(recovery_id='copy',snapshot_manifest=manifest)
        before=(self.root/'jobs.json').read_bytes()
        for name in ('../jobs.json',str(self.root/'jobs.json'),'mm-domain.json','mm-control.json','unlisted'):
            with self.subTest(name=name),self.assertRaises(p.MMRecoveryError):
                self.guard.restore_copy(restore,name,package/'jobs.json')
        bad=package/'bad';bad.write_bytes(b'WRONG SNAPSHOT BYTES')
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_reference_missing'):
            self.guard.restore_copy(restore,'jobs.json',bad)
        self.assertEqual((self.root/'jobs.json').read_bytes(),before)
        link=package/'link';link.symlink_to(package/'jobs.json')
        with self.assertRaises(p.MMRecoveryError):self.guard.restore_copy(restore,'jobs.json',link)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_invalid_restore_ticket'):
            self.guard.restore_copy(dict(restore=True),'jobs.json',package/'jobs.json')
        self.assertEqual(list(self.root.glob('.mm-restore-*')),[])
        self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
        self.guard.activate(self.guard.reconcile(restore))
        self.assertEqual(self.guard.status()['state'],'READY')

    def test_restore_copy_failure_releases_fence_and_keeps_recovery_closed(self):
        manifest,package=self.copy_snapshot()
        restore=self.guard.begin_restore(recovery_id='copy',snapshot_manifest=manifest)
        before=(self.root/'jobs.json').read_bytes()
        with patch.object(shutil,'copyfileobj',side_effect=OSError('copy failed')):
            with self.assertRaises(p.MMRecoveryError):
                self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
        self.assertEqual((self.root/'jobs.json').read_bytes(),before)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        self.assertEqual(list(self.root.glob('.mm-restore-*')),[])
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        replacement=restarted.begin_restore(recovery_id='retry',snapshot_manifest=manifest)
        for name in manifest['files']:restarted.restore_copy(replacement,name,package/name)
        restarted.activate(restarted.reconcile(replacement))
        self.assertEqual(restarted.status()['state'],'READY')

    def check_incomplete_restore_commit(self, stage, *, takeover=True):
        self.assertEqual(self.start().status,'ok')
        manifest,package=self.copy_snapshot()
        target=self.root/'jobs.json'
        target.write_bytes(b'PRE-RESTORE DAMAGE')
        restore=self.guard.begin_restore(recovery_id=stage,snapshot_manifest=manifest)
        original_fsync=p.os.fsync
        root_info=self.root.stat();failed=[]
        def fail_root_fsync(fd):
            info=p.os.fstat(fd)
            if (info.st_dev,info.st_ino)==(root_info.st_dev,root_info.st_ino):
                failed.append(stage)
                raise OSError(errno.EIO,'synthetic data-directory fsync failure')
            return original_fsync(fd)
        original_bytes=self.guard._bytes
        def fail_readback(name):
            if name=='jobs.json' and not failed:
                failed.append(stage)
                if stage=='readback-error':raise OSError(errno.EIO,'synthetic readback failure')
                return b'SYNTHETIC WRONG READBACK'
            return original_bytes(name)
        fault=(patch.object(p.os,'fsync',fail_root_fsync) if stage=='directory-fsync'
               else patch.object(self.guard,'_bytes',fail_readback))
        with fault:
            with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_reference_missing'):
                self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
            self.assertEqual(failed,[stage])
            # The failure occurred AFTER replace, and all actual bytes match
            # current authority. Reading those bytes cannot replace a barrier.
            self.assertEqual(target.read_bytes(),(package/'jobs.json').read_bytes())
            with self.assertRaisesRegex(p.MMRecoveryError,'mm_restore_commit_incomplete'):
                self.guard.activate(self.guard.reconcile(restore))
            status=self.guard.status()
            self.assertEqual(status['state'],'QUARANTINED')
            self.assertIn('mm_restore_commit_incomplete',status['blockers'])
            pending=p.read_json(self.guard.control.path)['restore_pending']
            self.assertEqual(pending['jobs.json'],manifest['files']['jobs.json'])
            guard=self.guard;ticket=restore
            if takeover:
                # abort and a fresh host/epoch must preserve the durable debt.
                self.guard.abort(restore)
                guard=p.MMJobStore(self.root,control_root=self.control).guard
                self.assertIn('mm_restore_commit_incomplete',guard.status()['blockers'])
                ticket=guard.begin_restore(recovery_id='takeover',snapshot_manifest=manifest)
                self.assertNotEqual(ticket.store_epoch,restore.store_epoch)
                self.assertEqual(p.read_json(guard.control.path)['restore_pending'],pending)
                with self.assertRaisesRegex(p.MMRecoveryError,'mm_restore_commit_incomplete'):
                    guard.activate(guard.reconcile(ticket))
                self.assertEqual(guard.status()['state'],'QUARANTINED')
        # Explicit retry uses restore_copy with the same source commitment;
        # it must complete all barriers before removing the persistent debt.
        guard.restore_copy(ticket,'jobs.json',package/'jobs.json')
        self.assertEqual(p.read_json(guard.control.path)['restore_pending'],{})
        guard.activate(guard.reconcile(ticket))
        self.assertEqual(guard.status()['state'],'READY')
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(self.start('after-retry').status,'ok')
        self.assertEqual(self.provider.calls,2)

    def test_restore_data_directory_fsync_failure_blocks_activation_and_takeover_until_retry(self):
        self.check_incomplete_restore_commit('directory-fsync')

    def test_restore_post_replace_readback_error_blocks_activation_and_takeover_until_retry(self):
        self.check_incomplete_restore_commit('readback-error')

    def test_restore_post_replace_readback_mismatch_blocks_activation_and_takeover_until_retry(self):
        self.check_incomplete_restore_commit('readback-mismatch')

    def test_restore_failed_commit_can_retry_with_same_host_ticket(self):
        self.check_incomplete_restore_commit('directory-fsync',takeover=False)

    def test_restore_replace_crash_persists_debt_for_new_process_takeover(self):
        self.assertEqual(self.start().status,'ok')
        manifest,package=self.copy_snapshot()
        (self.root/'jobs.json').write_bytes(b'PRE-RESTORE DAMAGE')
        ctx=multiprocessing.get_context('spawn')
        process=ctx.Process(target=process_restore_replace_crash,
            args=(str(self.root),str(self.control),manifest,str(package)))
        process.start()
        try:
            process.join(5)
            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode,0)
        finally:
            if process.is_alive():process.terminate();process.join(5)
        self.assertEqual((self.root/'jobs.json').read_bytes(),(package/'jobs.json').read_bytes())
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        self.assertIn('mm_restore_commit_incomplete',restarted.status()['blockers'])
        ticket=restarted.begin_restore(recovery_id='after-crash',snapshot_manifest=manifest)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_restore_commit_incomplete'):
            restarted.activate(restarted.reconcile(ticket))
        restarted.restore_copy(ticket,'jobs.json',package/'jobs.json')
        restarted.activate(restarted.reconcile(ticket))
        self.assertEqual(restarted.status()['state'],'READY')
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(self.provider.calls,1)

    def test_activate_independently_rejects_outstanding_commit_before_and_after_read(self):
        manifest,package=self.copy_snapshot()
        for stage in ('before-read','after-read'):
            with self.subTest(stage=stage):
                ticket=self.guard.begin_restore(recovery_id=stage,snapshot_manifest=manifest)
                receipt=self.guard.reconcile(ticket)
                def record_pending():
                    # Host-control fault fixture with an authentic receipt;
                    # exercise activate's own checks, separately from reconcile.
                    with self.guard._control() as head:
                        head['restore_pending']={'jobs.json':manifest['files']['jobs.json']}
                original=self.guard._files
                def read_then_record():
                    files=original();record_pending();return files
                if stage=='before-read':record_pending()
                with patch.object(self.guard,'_files',read_then_record if stage=='after-read' else original):
                    with self.assertRaisesRegex(p.MMRecoveryError,'mm_restore_commit_incomplete'):
                        self.guard.activate(receipt)
                self.assertEqual(self.guard.status()['state'],'QUARANTINED')
                self.guard.restore_copy(ticket,'jobs.json',package/'jobs.json')
                self.guard.activate(self.guard.reconcile(ticket))
                self.assertEqual(self.guard.status()['state'],'READY')

    def test_live_process_restore_writer_blocks_takeover_and_later_stale_write(self):
        manifest,package=self.copy_snapshot()
        ctx=multiprocessing.get_context('spawn')
        entered,leave,replay=ctx.Event(),ctx.Event(),ctx.Event()
        parent,child=ctx.Pipe()
        process=ctx.Process(target=process_restore_writer,args=(str(self.root),str(self.control),
            manifest,str(package),entered,leave,replay,child))
        process.start();child.close()
        try:
            self.assertTrue(entered.wait(5))
            self.assertTrue(process.is_alive())
            with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
                self.guard.begin_restore(recovery_id='process-b',snapshot_manifest=manifest)
            leave.set()
            self.assertTrue(parent.poll(5));self.assertEqual(parent.recv(),'copied')
            self.assertTrue(process.is_alive(),'old host must survive takeover')
            replacement=self.guard.begin_restore(recovery_id='process-b',snapshot_manifest=manifest)
            for name in manifest['files']:self.guard.restore_copy(replacement,name,package/name)
            self.guard.activate(self.guard.reconcile(replacement))
            before={name:(self.root/name).read_bytes() for name in manifest['files']}
            replay.set()
            self.assertTrue(parent.poll(5));gap,opened=parent.recv()
            self.assertEqual(gap,'mm_invalid_restore_ticket')
            self.assertNotIn(str(self.root/'jobs.json'),opened)
            self.assertNotIn(str(package/'jobs.json'),opened)
            self.assertEqual({name:(self.root/name).read_bytes() for name in manifest['files']},before)
            self.assertEqual(self.guard.status()['state'],'READY')
            process.join(5);self.assertEqual(process.exitcode,0)
        finally:
            leave.set();replay.set();process.join(5)
            if process.is_alive():process.terminate();process.join(5)
            parent.close()

    def test_restore_copy_holds_fence_through_fsync_and_target_readback(self):
        manifest,package=self.copy_snapshot()
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        for stage in ('fsync','readback'):
            with self.subTest(stage=stage):
                restore=self.guard.begin_restore(recovery_id=stage,snapshot_manifest=manifest)
                entered,leave=threading.Event(),threading.Event()
                restore_fds=set();original_temp=p.tempfile.mkstemp
                def capture_temp(*args,**kwargs):
                    fd,path=original_temp(*args,**kwargs)
                    if kwargs.get('prefix')=='.mm-restore-':restore_fds.add(fd)
                    return fd,path
                original=p.os.fsync if stage=='fsync' else self.guard._bytes
                def pause(value):
                    # fsync is patched process-wide; pause only restore files,
                    # never the control JSON used by the competing host.
                    target=(stage=='readback' or value in restore_fds)
                    if target:
                        entered.set()
                        if not leave.wait(5):raise RuntimeError('test_barrier_timeout')
                    return original(value)
                owner,name=(p.os,'fsync') if stage=='fsync' else (self.guard,'_bytes')
                with patch.object(p.tempfile,'mkstemp',capture_temp),patch.object(owner,name,pause):
                    worker,done,results,errors=self.run_thread(
                        lambda:self.guard.restore_copy(restore,'jobs.json',package/'jobs.json'))
                    self.addCleanup(leave.set)
                    self.assertTrue(entered.wait(3))
                    try:
                        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
                            restarted.begin_restore(recovery_id='competing',snapshot_manifest=manifest)
                    finally:leave.set()
                    self.assertTrue(done.wait(4))
                self.assertEqual(errors,[])
                self.guard.abort(restore)

    def test_restore_copy_manifest_binding_and_no_writes_after_reconcile(self):
        manifest,package=self.copy_snapshot()
        restore=self.guard.begin_restore(recovery_id='bound',snapshot_manifest=manifest)
        before=(self.root/'jobs.json').read_bytes()
        bad=package/'bad';bad.write_bytes(b'NEW UNAUTHORIZED COMMITMENT')
        manifest['files']['jobs.json']=dict(sha256=hashlib.sha256(bad.read_bytes()).hexdigest(),size=bad.stat().st_size)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_reference_missing'):
            self.guard.restore_copy(restore,'jobs.json',bad)
        self.assertEqual((self.root/'jobs.json').read_bytes(),before)
        self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
        ready=self.guard.reconcile(restore)
        for token in (restore,ready):
            with self.subTest(token=type(token).__name__),self.assertRaisesRegex(p.MMRecoveryError,'mm_invalid_restore_ticket'):
                self.guard.restore_copy(token,'jobs.json',package/'jobs.json')
        self.guard.activate(ready)
        self.assertEqual((self.root/'jobs.json').read_bytes(),before)

    def test_restore_copy_refuses_target_symlink_and_preserves_unrelated_bytes(self):
        manifest,package=self.copy_snapshot()
        # Inject pre-recovery damage; the copy port must not follow the link.
        outside=self.base/'unrelated';outside.write_bytes(b'PRESERVE')
        target=self.root/'jobs.json';target.unlink();target.symlink_to(outside)
        restore=self.guard.begin_restore(recovery_id='link',snapshot_manifest=manifest)
        with self.assertRaises(p.MMRecoveryError):self.guard.restore_copy(restore,'jobs.json',package/'jobs.json')
        self.assertEqual(outside.read_bytes(),b'PRESERVE')
        self.assertTrue(target.is_symlink())
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        self.assertEqual(list(self.root.glob('.mm-restore-*')),[])
        self.guard.abort(restore)

    def test_quiescing_between_claim_and_request_or_submit_refuses_new_rpc(self):
        for asynchronous in (False,True):
            with self.subTest(asynchronous=asynchronous):
                attempt='before-submit' if asynchronous else 'before-request'
                entered,leave,quiescing=threading.Event(),threading.Event(),threading.Event()
                bound=self.store.for_invocation(material_ref=self.ref,release_result=self.release)
                original_provider=bound.provider_call;original_control=self.guard._control
                @contextmanager
                def pause_provider():
                    entered.set()
                    if not leave.wait(5):raise RuntimeError('barrier timeout')
                    with original_provider():yield
                @contextmanager
                def observe_control(*args,**kw):
                    with original_control(*args,**kw) as head:yield head
                    if head['state']=='QUIESCING':quiescing.set()
                self.guard.authorize_attempt(attempt)
                epoch=self.guard.status()['store_epoch']
                def drain():
                    with self.guard.snapshot_fence(recovery_id='drain',expected_epoch=epoch,
                            mode='drain',deadline=time.monotonic()+3) as ticket:
                        return self.guard.snapshot_manifest(ticket)
                with patch.object(bound,'provider_call',pause_provider),patch.object(self.guard,'_control',observe_control):
                    worker,done,results,errors=self.run_thread(lambda:JobRunner(self.provider,bound,self.store.artifact_sink).start(
                        self.task(attempt),self.provider.binding,material_ref=self.ref,track_ids=[],asynchronous=asynchronous))
                    self.addCleanup(leave.set)
                    self.assertTrue(entered.wait(3))
                    drainer,drained,manifests,drain_errors=self.run_thread(drain)
                    try:self.assertTrue(quiescing.wait(3))
                    finally:leave.set()
                    self.assertTrue(done.wait(4));self.assertTrue(drained.wait(4))
                self.assertEqual(errors,[]);self.assertEqual(drain_errors,[])
                self.assertEqual(results[0].status,'unavailable')
                self.assertEqual(self.provider.calls,0)
                self.assertIn(attempt,manifests[0]['dispatch_claimed_attempts'])
                self.assertTrue(p.read_json(self.control/'mm-control.json')['attempts'][attempt]['claimed'])
                self.assertEqual(self.runner().resume(attempt).status,'unknown')
                self.assertEqual(self.provider.calls,0)

    def test_quiescing_between_poll_and_fetch_saves_ack_but_refuses_fetch(self):
        self.start(asynchronous=True)
        entered,leave,quiescing=threading.Event(),threading.Event(),threading.Event()
        bound=self.store.for_invocation(material_ref=self.ref,release_result=self.release)
        original_provider=bound.provider_call;original_control=self.guard._control
        count=0;fetches=[]
        @contextmanager
        def pause_fetch():
            nonlocal count
            count+=1
            if count==2:
                entered.set()
                if not leave.wait(5):raise RuntimeError('barrier timeout')
            with original_provider():yield
        @contextmanager
        def observe_control(*args,**kw):
            with original_control(*args,**kw) as head:yield head
            if head['state']=='QUIESCING':quiescing.set()
        self.provider.poll=lambda *a,**kw:{'output':{'task_id':'remote-1','task_status':'SUCCEEDED',
            'result':{'transcription_url':'https://synthetic.invalid/result'}},'usage':{'total_tokens':1}}
        self.provider.fetch_result=lambda *a,**kw:fetches.append(1) or b'{"synthetic":true}'
        epoch=self.guard.status()['store_epoch']
        def drain():
            with self.guard.snapshot_fence(recovery_id='drain',expected_epoch=epoch,
                    mode='drain',deadline=time.monotonic()+3) as ticket:return self.guard.snapshot_manifest(ticket)
        with patch.object(bound,'provider_call',pause_fetch),patch.object(self.guard,'_control',observe_control):
            worker,done,results,errors=self.run_thread(lambda:JobRunner(self.provider,bound,self.store.artifact_sink).resume('a'))
            self.addCleanup(leave.set)
            self.assertTrue(entered.wait(3))
            drainer,drained,manifests,drain_errors=self.run_thread(drain)
            try:self.assertTrue(quiescing.wait(3))
            finally:leave.set()
            self.assertTrue(done.wait(4));self.assertTrue(drained.wait(4))
        self.assertEqual(errors,[]);self.assertEqual(drain_errors,[])
        self.assertEqual(fetches,[]);self.assertEqual(results[0].status,'unavailable')
        job,meta=self.store.load('a')
        self.assertEqual(job.state,'succeeded');self.assertEqual(job.usage_refs,('usage:a',))
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(fetches,[1]);self.assertEqual(self.provider.calls,1)

    def test_abort_cannot_cross_activate_or_reconcile_lifecycle_fence(self):
        with self.fence() as ticket:manifest=self.guard.snapshot_manifest(ticket)
        for stage in ('reconcile','activate'):
            with self.subTest(stage=stage):
                restore=self.guard.begin_restore(recovery_id=stage,snapshot_manifest=manifest)
                token=restore if stage=='reconcile' else self.guard.reconcile(restore)
                entered,leave=threading.Event(),threading.Event()
                original=self.guard._files
                def pause_files():
                    entered.set()
                    if not leave.wait(5):raise RuntimeError('barrier timeout')
                    return original()
                with patch.object(self.guard,'_files',pause_files):
                    worker,done,results,errors=self.run_thread(lambda:getattr(self.guard,stage)(token))
                    self.addCleanup(leave.set)
                    self.assertTrue(entered.wait(3))
                    try:
                        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):self.guard.abort(token)
                    finally:leave.set()
                    self.assertTrue(done.wait(4))
                self.assertEqual(errors,[])
                if stage=='reconcile':
                    self.guard.abort(results[0])
                    self.assertEqual(self.guard.status()['state'],'QUARANTINED')
                    with self.assertRaises(p.MMRecoveryError):self.guard.activate(results[0])
                else:
                    self.assertEqual(self.guard.status()['state'],'READY')

    def test_abort_and_restart_can_retake_restore_without_old_ticket(self):
        manifest,package=self.copy_snapshot()
        restore=self.guard.begin_restore(recovery_id='cancel',snapshot_manifest=manifest)
        ready=self.guard.reconcile(restore)
        self.guard.abort(ready)
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        replacement=restarted.begin_restore(recovery_id='retake',snapshot_manifest=manifest)
        self.assertNotEqual(replacement.store_epoch,restore.store_epoch)
        self.assertEqual(restarted.status()['state'],'QUARANTINED')
        with self.assertRaises(p.MMRecoveryError):self.guard.activate(ready)
        with self.assertRaises(p.MMRecoveryError):restarted.reconcile(restore)
        for name in manifest['files']:restarted.restore_copy(replacement,name,package/name)
        restarted.activate(restarted.reconcile(replacement))
        self.assertEqual(restarted.status()['state'],'READY')

    def test_restart_can_retake_each_unfinished_restore_state(self):
        manifest,package=self.copy_snapshot()
        ctx=multiprocessing.get_context('spawn')
        for stage in ('QUARANTINED','RECONCILING','READY_TO_ACTIVATE','FROZEN'):
            with self.subTest(stage=stage):
                process=ctx.Process(target=process_restore_crash,
                    args=(str(self.root),str(self.control),manifest,stage))
                process.start();process.join(8)
                self.addCleanup(lambda:process.is_alive() and process.terminate())
                self.assertEqual(process.exitcode,0)
                self.assertEqual(self.guard.status()['state'],stage)
                restarted=p.MMJobStore(self.root,control_root=self.control).guard
                replacement=restarted.begin_restore(recovery_id='retake-'+stage,snapshot_manifest=manifest)
                for name in manifest['files']:restarted.restore_copy(replacement,name,package/name)
                restarted.activate(restarted.reconcile(replacement))
                self.assertEqual(restarted.status()['state'],'READY')

    def test_integrity_quarantine_can_retake_and_restore_verified_package(self):
        self.start()
        manifest,package=self.copy_snapshot()
        filename=self.registry.row(self.ref)['filename'];(self.root/filename).unlink()
        self.assertEqual(self.runner().resume('a').status,'unavailable')
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        restore=restarted.begin_restore(recovery_id='repair',snapshot_manifest=manifest)
        for name in manifest['files']:restarted.restore_copy(restore,name,package/name)
        restarted.activate(restarted.reconcile(restore))
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(self.provider.calls,1)

    def test_drain_deadline_covers_initial_control_lock_wait(self):
        epoch=self.guard.status()['store_epoch'];attempted=threading.Event()
        original=self.guard._control
        @contextmanager
        def observe(*a,**kw):
            attempted.set()
            with original(*a,**kw) as head:yield head
        def drain():
            with self.guard.snapshot_fence(recovery_id='contended',expected_epoch=epoch,
                    mode='drain',deadline=time.monotonic()+.05):self.fail('contended fence entered')
        with p._file_lock(self.control/'mm-control.json.lock'),patch.object(self.guard,'_control',observe):
            worker,done,results,errors=self.run_thread(drain)
            self.assertTrue(attempted.wait(2))
            bounded=done.wait(.5)
        self.assertTrue(done.wait(3))
        self.assertTrue(bounded,'drain waited beyond deadline on the MM control lock')
        self.assertEqual(len(errors),1);self.assertEqual(str(errors[0]),'mm_snapshot_busy')
        self.assertEqual(self.guard.status()['state'],'READY')

    def test_drain_deadline_covers_exit_control_lock_and_releases_fence(self):
        epoch=self.guard.status()['store_epoch'];entered=threading.Event();leave=threading.Event()
        def drain():
            with self.guard.snapshot_fence(recovery_id='exit',expected_epoch=epoch,
                    mode='drain',deadline=time.monotonic()+.1):
                entered.set()
                if not leave.wait(3):raise RuntimeError('barrier timeout')
        worker,done,results,errors=self.run_thread(drain);self.addCleanup(leave.set)
        self.assertTrue(entered.wait(2))
        with p._file_lock(self.control/'mm-control.json.lock'):
            leave.set();bounded=done.wait(.5)
        self.assertTrue(done.wait(3))
        self.assertTrue(bounded,'fence exit waited beyond deadline on the MM control lock')
        self.assertEqual(len(errors),1);self.assertEqual(str(errors[0]),'mm_snapshot_busy')
        with p._file_lock(self.control/'lifecycle.lock',wait=False):pass
        self.assertEqual(self.guard.status()['state'],'FROZEN')
        with self.assertRaises(p.MMRecoveryError):
            with self.fence():self.fail('timed out cleanup silently reopened admission')

    def test_drain_deadline_covers_freeze_commit_control_lock_wait(self):
        epoch=self.guard.status()['store_epoch'];entered=threading.Event();leave=threading.Event()
        original=self.guard._control;count=0
        @contextmanager
        def pause_commit(*a,**kw):
            nonlocal count
            count+=1
            if count==2:
                entered.set()
                if not leave.wait(3):raise RuntimeError('barrier timeout')
            with original(*a,**kw) as head:yield head
        def drain():
            with self.guard.snapshot_fence(recovery_id='commit',expected_epoch=epoch,
                    mode='drain',deadline=time.monotonic()+.1):self.fail('contended commit entered')
        with patch.object(self.guard,'_control',pause_commit):
            worker,done,results,errors=self.run_thread(drain);self.addCleanup(leave.set)
            self.assertTrue(entered.wait(2))
            with p._file_lock(self.control/'mm-control.json.lock'):
                leave.set();bounded=done.wait(.5)
            self.assertTrue(done.wait(3))
        self.assertTrue(bounded)
        self.assertEqual(len(errors),1);self.assertEqual(str(errors[0]),'mm_snapshot_busy')
        with p._file_lock(self.control/'lifecycle.lock',wait=False):pass
        self.assertEqual(self.guard.status()['state'],'QUIESCING')
        with self.assertRaises(p.MMRecoveryError):
            with self.fence():self.fail('incomplete cleanup reopened admission')

    def test_takeover_keeps_current_claims_and_requires_authority_and_exclusive_fence(self):
        self.start()
        manifest,package=self.copy_snapshot()
        before=p.read_json(self.control/'mm-control.json')
        restore=self.guard.begin_restore(recovery_id='old',snapshot_manifest=manifest)
        self.guard.abort(restore)
        restarted=p.MMJobStore(self.root,control_root=self.control).guard
        wrong=dict(manifest,store_id='wrong-store')
        with self.assertRaises(p.MMRecoveryError):restarted.begin_restore(recovery_id='new',snapshot_manifest=wrong)
        with p._file_lock(self.control/'lifecycle.lock'):
            with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
                restarted.begin_restore(recovery_id='new',snapshot_manifest=manifest)
        self.assertEqual(restarted.status()['state'],'QUARANTINED')
        replacement=restarted.begin_restore(recovery_id='new',snapshot_manifest=manifest)
        after=p.read_json(self.control/'mm-control.json')
        for key in ('store_id','attempts','current_files','authority_revision'):
            self.assertEqual(after[key],before[key])
        # Old host tickets cannot cancel the new recovery.
        with self.assertRaises(p.MMRecoveryError):self.guard.abort(restore)
        restarted.activate(restarted.reconcile(replacement))
        self.assertEqual(self.runner().resume('a').status,'ok')
        self.assertEqual(self.provider.calls,1)
        (self.control/'mm-control.json').unlink()
        with self.assertRaises(p.MMRecoveryError):restarted.begin_restore(recovery_id='missing',snapshot_manifest=manifest)

    def test_admission_file_verification_does_not_hold_control_lock(self):
        original=self.guard._files;verified=[]
        def inspect():
            with p._file_lock(self.control/'mm-control.json.lock',wait=False):verified.append(1)
            return original()
        with patch.object(self.guard,'_files',inspect):
            with self.store.operation(attempt_id='check',kind='resume'):pass
        self.assertEqual(verified,[1])

    def test_resume_cannot_release_another_materials_cached_result(self):
        self.start()
        other=replace(self.ref,blob_ref='blob:other')
        self.registry.register(other,b'SYNTHETIC ORIGINAL',category='image')
        releases=[]
        bound=self.store.for_invocation(material_ref=other,release_result=lambda c,**kw:releases.append(kw) or c)
        result=JobRunner(self.provider,bound,self.store.artifact_sink).resume('a')
        self.assertEqual(result.status,'needs_authorization')
        self.assertIsNone(result.data);self.assertEqual(result.evidence_refs,())
        self.assertEqual(releases,[]);self.assertEqual(self.provider.calls,1)

    def test_start_material_must_match_invocation_before_provider_dispatch(self):
        other=replace(self.ref,blob_ref='blob:other')
        self.registry.register(other,b'SYNTHETIC ORIGINAL',category='image')
        self.guard.authorize_attempt('other')
        result=self.runner().start(self.task('other'),self.provider.binding,material_ref=other,track_ids=[])
        self.assertEqual(result.status,'needs_authorization')
        self.assertEqual(self.provider.calls,0)
        self.assertIsNone(self.store.load('other'))

    def test_derived_resume_callback_gets_derived_ref_and_retains_source_binding(self):
        child=replace(self.ref,blob_ref='blob:child')
        self.registry.register(child,b'SYNTHETIC ORIGINAL',category='image')
        self.guard.authorize_attempt('child')
        task=self.task('child');task.update(source_material_ref=self.ref.to_dict(),source_options={})
        runner=self.runner()
        result=runner.start(task,self.provider.binding,material_ref=child,track_ids=[])
        self.assertEqual(result.status,'ok')
        self.assertEqual(self.releases[-1]['material_ref'],child)
        self.assertEqual(runner.resume('child').status,'ok')
        self.assertEqual(self.releases[-1]['material_ref'],child)
        self.assertEqual(self.store.load('child')[1]['source_material_ref'],self.ref.to_dict())

    def test_restore_busy_can_be_retried_after_admitted_call_exits(self):
        with self.fence() as ticket:manifest=self.guard.snapshot_manifest(ticket)
        entered,leave=threading.Event(),threading.Event()
        self.provider.entered,self.provider.leave=entered,leave
        output=[]
        worker=threading.Thread(target=lambda:output.append(self.start()))
        worker.start();self.addCleanup(lambda:(leave.set(),worker.join(5)))
        self.assertTrue(entered.wait(3))
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
            self.guard.begin_restore(recovery_id='busy',snapshot_manifest=manifest)
        self.assertEqual(self.guard.status()['state'],'QUIESCING')
        leave.set();worker.join(5)
        self.assertEqual(output[0].status,'unavailable')
        restore=self.guard.begin_restore(recovery_id='busy',snapshot_manifest=manifest)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        # Current files, not the caller's earlier manifest, determine readiness.
        ready=self.guard.reconcile(restore);self.guard.activate(ready)
        with self.assertRaises(p.MMRecoveryError):self.guard.abort(restore)
        self.assertEqual(self.guard.status()['state'],'READY')

    def test_expired_drain_deadline_never_publishes_successful_snapshot(self):
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
            with self.fence('drain',deadline=time.monotonic()-.01):
                self.fail('expired drain entered successful fence')
        self.assertEqual(self.guard.status()['state'],'READY')

    def test_abort_backup_ticket_invalidates_manifest_but_keeps_fence_until_exit(self):
        with self.fence() as ticket:
            self.assertEqual(self.guard.abort(ticket)['state'],'FROZEN')
            with self.assertRaises(p.MMRecoveryError):self.guard.snapshot_manifest(ticket)
            self.assertEqual(self.runner().resume('a').status,'unavailable')
        self.assertEqual(self.guard.status()['state'],'READY')

    def test_live_root_divergence_is_not_adopted_as_current_authority(self):
        self.start()
        before=p.read_json(self.control/'mm-control.json')['current_files']
        p.atomic_json(self.root/'jobs.json',{})
        result=self.runner().resume('a')
        self.assertEqual(result.status,'unavailable')
        self.assertIsNone(result.data)
        self.assertEqual(self.guard.status()['state'],'QUARANTINED')
        self.assertEqual(p.read_json(self.control/'mm-control.json')['current_files'],before)
        self.assertEqual(self.provider.calls,1)

    def test_rpc_and_permission_callback_never_hold_json_transaction_locks(self):
        import fcntl,os
        calls=[]
        def assert_free():
            for root,name in [(self.root,'jobs.json.lock'),(self.root,'budget.json.lock'),
                              (self.root,'materials.json.lock'),(self.control,'mm-control.json.lock')]:
                fd=os.open(root/name,os.O_CREAT|os.O_RDWR,0o600)
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                finally:os.close(fd)
            calls.append(1)
        request=self.provider.request
        def rpc(task,binding):
            assert_free();return request(task,binding)
        self.provider.request=rpc
        def callback(candidate,**kw):assert_free();return candidate
        self.assertEqual(self.start(runner=self.runner(callback)).status,'ok')
        self.assertEqual(len(calls),2)

    def test_preconstructed_unguarded_writers_cannot_bypass_managed_root(self):
        # Previously constructed ports must not retain a bypass after bootstrap.
        data=self.base/'other';control=self.base/'other-control'
        data.mkdir(mode=0o700);control.mkdir(mode=0o700)
        old_budget=p.MonthlyBudget(data)
        old_registry=p.MaterialRegistry(data,'test')
        p.MMJobStore(data,control_root=control).recovery_guard().initialize_live()
        with self.assertRaises(Exception):
            old_budget.reserve(task_ref='x',attempt_id='x',budget_ref=p.BUDGET_REF,model_id='qwen3-vl-flash')
        with self.assertRaises(p.MMRecoveryError):
            old_registry.register(self.ref,b'SYNTHETIC ORIGINAL',category='image')
        self.assertEqual(p.read_json(data/'budget.json')['attempts'],{})
        self.assertEqual(p.read_json(data/'materials.json'),{})

    def test_artifact_ack_before_job_save_failure_survives_restart(self):
        original=self.store.save
        def fail_reference(job,meta):
            if job.artifact_refs:raise OSError('artifact ACK then disk failure')
            original(job,meta)
        with patch.object(self.store,'save',side_effect=fail_reference):result=self.start()
        self.assertEqual(result.status,'unknown')
        self.assertEqual(self.store.load('a')[0].artifact_refs,())
        files=list(self.root.glob('result-*'));self.assertEqual(len(files),1)
        first=files[0].read_bytes()
        restarted=p.MMJobStore(self.root,control_root=self.control)
        runner=JobRunner(self.provider,restarted.for_invocation(material_ref=self.ref,release_result=self.release),restarted.artifact_sink)
        self.assertEqual(runner.resume('a').status,'ok')
        self.assertEqual(files[0].read_bytes(),first)
        self.assertEqual(self.provider.calls,1)
        self.assertEqual(len(self.budget.snapshot()['usage']),1)

    def test_snapshot_freeze_rotates_epoch_and_invalidates_old_callback(self):
        before=self.guard.status()['store_epoch']
        with self.fence() as ticket:
            self.assertNotEqual(ticket.store_epoch,before)
        self.assertNotEqual(self.guard.status()['store_epoch'],before)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_recovery_fence_changed'):
            self.guard.assert_epoch(before)

    def test_drain_deadline_is_bounded_and_publication_already_entered_may_finish(self):
        entered,leave=threading.Event(),threading.Event();output=[]
        def callback(candidate,**kw):
            entered.set()
            if not leave.wait(5):raise RuntimeError('test timeout')
            return candidate
        worker=threading.Thread(target=lambda:output.append(self.start(runner=self.runner(callback))))
        worker.start();self.addCleanup(lambda:(leave.set(),worker.join(5)))
        self.assertTrue(entered.wait(3))
        self.assertEqual(self.guard.status()['active_publications'],1)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_snapshot_busy'):
            with self.fence('drain',deadline=time.monotonic()+.03):pass
        self.assertEqual(self.guard.status()['state'],'READY')
        leave.set();worker.join(5)
        self.assertEqual(output[0].status,'ok')

    def test_callback_failure_and_explicit_denial_are_redacted(self):
        for attempt,callback in [('x',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('PRIVATE'))),
            ('y',lambda candidate,**kw:CapabilityResult('needs_authorization',{'private':'SENTINEL'},('blob:bad',),('denied',),('usage:bad',),candidate.job_ref))]:
            with self.subTest(attempt=attempt):
                result=self.start(attempt,runner=self.runner(callback))
                self.assertIn(result.status,('unavailable','needs_authorization'))
                self.assertIsNone(result.data);self.assertEqual(result.evidence_refs,());self.assertEqual(result.usage_refs,())
                self.assertNotIn('PRIVATE',str(result))

    def test_stale_epoch_callback_and_missing_authority_fail_closed(self):
        with self.store.operation(attempt_id='a',kind='resume') as op:epoch=op.store_epoch
        with self.fence() as ticket:manifest=self.guard.snapshot_manifest(ticket)
        self.guard.begin_restore(recovery_id='r',snapshot_manifest=manifest)
        with self.assertRaisesRegex(p.MMRecoveryError,'mm_recovery_fence_changed'):
            self.guard.assert_epoch(epoch)
        self.control.joinpath('mm-control.json').unlink()
        result=self.runner().resume('a')
        self.assertEqual(result.status,'unavailable');self.assertIsNone(result.data)
        self.assertEqual(self.guard.status()['authority_state'],'unavailable')


class MMQuarantineTests(unittest.TestCase):
    setUp = MMRecoveryTests.setUp
    fence = MMRecoveryTests.fence

    def ready_receipt(self, recovery_id='quarantine-test'):
        with self.fence() as ticket:
            manifest=self.guard.snapshot_manifest(ticket)
        restore=self.guard.begin_restore(recovery_id=recovery_id,snapshot_manifest=manifest)
        receipt=self.guard.reconcile(restore)
        return receipt,manifest

    def activated_receipt(self):
        receipt,manifest=self.ready_receipt()
        self.guard.activate(receipt)
        return receipt,manifest

    def test_quarantine_rotates_epoch_clears_leases_and_denies_operations(self):
        receipt,_=self.activated_receipt()
        with self.store.operation(attempt_id='before',kind='resume') as op:
            self.assertEqual(op.store_epoch,receipt.store_epoch)
        # Like begin_restore, the exclusive lifecycle fence permits clearing
        # dead process leases, without trusting persisted operation counters.
        with self.guard._control() as head:
            head['leases']['dead']={'epoch':op.store_epoch,'kind':'resume',
                                   'provider':False,'publication':False}
        status=self.guard.quarantine(receipt)
        self.assertEqual(status,self.guard.status())
        self.assertEqual(status['state'],'QUARANTINED')
        self.assertNotEqual(status['store_epoch'],receipt.store_epoch)
        self.assertEqual(self.guard._head()['leases'],{})
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_recovery_fence_changed$'):
            self.guard.assert_epoch(op.store_epoch)
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_recovery_quarantined$'):
            with self.store.operation(attempt_id='after',kind='resume'):
                self.fail('quarantine admitted an operation')

    def test_quarantine_is_idempotent_without_another_epoch_rotation(self):
        receipt,_=self.activated_receipt()
        first=self.guard.quarantine(receipt)
        with patch.object(p.uuid,'uuid4',side_effect=AssertionError('second epoch rotation')):
            self.assertEqual(self.guard.quarantine(receipt),first)
        self.assertEqual(self.guard.status(),first)

    def test_quarantine_rejects_foreign_value(self):
        self.activated_receipt()
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            self.guard.quarantine({'ready':True})
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_forged_equal_receipt(self):
        receipt,_=self.activated_receipt()
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            self.guard.quarantine(replace(receipt))
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_unactivated_receipt(self):
        receipt,_=self.ready_receipt()
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            self.guard.quarantine(receipt)
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_another_guards_receipt(self):
        with self.fence() as ticket:
            manifest=self.guard.snapshot_manifest(ticket)
        other=p.MMRecoveryGuard(self.root,control_root=self.control)
        restore=other.begin_restore(recovery_id='other',snapshot_manifest=manifest)
        receipt=other.reconcile(restore)
        other.activate(receipt)
        before=self.guard.status()
        for candidate in (receipt,replace(receipt,_guard=self.guard)):
            with self.subTest(candidate=candidate):
                with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
                    self.guard.quarantine(candidate)
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_epoch_changed_by_snapshot_fence(self):
        receipt,_=self.activated_receipt()
        with self.fence():pass
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_quarantine_epoch_changed$'):
            self.guard.quarantine(receipt)
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_epoch_changed_by_new_restore(self):
        receipt,manifest=self.activated_receipt()
        self.guard.begin_restore(recovery_id='replacement',snapshot_manifest=manifest)
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_quarantine_epoch_changed$'):
            self.guard.quarantine(receipt)
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_rejects_receipt_superseded_by_activation(self):
        old,manifest=self.activated_receipt()
        restore=self.guard.begin_restore(recovery_id='replacement',snapshot_manifest=manifest)
        current=self.guard.reconcile(restore)
        self.guard.activate(current)
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            self.guard.quarantine(old)
        self.assertEqual(self.guard.status(),before)
        self.assertEqual(self.guard.quarantine(current)['state'],'QUARANTINED')

    def test_quarantine_allows_another_complete_restore(self):
        receipt,manifest=self.activated_receipt()
        quarantined=self.guard.quarantine(receipt)
        restore=self.guard.begin_restore(recovery_id='retry',snapshot_manifest=manifest)
        ready=self.guard.reconcile(restore)
        status=self.guard.activate(ready)
        self.assertEqual(status['state'],'READY')
        self.assertNotEqual(status['store_epoch'],quarantined['store_epoch'])
        self.guard.assert_epoch(status['store_epoch'],ready=True)
        with self.store.operation(attempt_id='restored',kind='resume'):pass
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            self.guard.quarantine(receipt)

    def test_quarantine_rejects_old_receipt_after_guard_restart(self):
        receipt,_=self.activated_receipt()
        restarted=p.MMRecoveryGuard(self.root,control_root=self.control)
        before=restarted.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_invalid_quarantine_receipt$'):
            restarted.quarantine(receipt)
        self.assertEqual(restarted.status(),before)

    def test_quarantine_retry_cannot_override_a_later_restore(self):
        receipt,manifest=self.activated_receipt()
        self.guard.quarantine(receipt)
        self.guard.begin_restore(recovery_id='retry',snapshot_manifest=manifest)
        before=self.guard.status()
        with self.assertRaisesRegex(p.MMRecoveryError,'^mm_quarantine_epoch_changed$'):
            self.guard.quarantine(receipt)
        self.assertEqual(self.guard.status(),before)

    def test_quarantine_refuses_active_operations_without_changing_state(self):
        receipt,_=self.activated_receipt()
        with self.store.operation(attempt_id='active',kind='resume'):
            before=self.guard.status()
            with self.assertRaisesRegex(p.MMRecoveryError,'^mm_snapshot_busy$'):
                self.guard.quarantine(receipt)
            self.assertEqual(self.guard.status(),before)
        self.assertEqual(self.guard.quarantine(receipt)['state'],'QUARANTINED')


class ShareCompatibilityTests(unittest.TestCase):
    def test_generic_mapping_preserves_two_stages_and_manual_receipts(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root=Path(tmp).resolve();root.chmod(0o700)
            store=p.JobStore(root)
            plan={'id':'derive:1','revision':'1'}
            claimed=['document','evidence']
            for stage in claimed:
                attempt='derive:1:'+stage
                job=ProviderJob('derive:1',attempt,None,'local','document','unknown',(),())
                metadata={'plan':plan,'phase':'prepared','slots':[{'dispatch_claimed':True,'content':None}],
                    'delivery':{'receipt':'original'},'custom':{'keep':True},
                    'manual_publications':{key:{'state':key,'bundle':{'x':1},'receipt':None if key=='prepared' else {'id':key}}
                        for key in ('prepared','unknown','confirmed')}}
                self.assertTrue(store.create(job,metadata));self.assertFalse(store.create(job,{'overwrite':True}))
                self.assertEqual(store.load(attempt)[1],metadata)
                store.save(replace(job,state='succeeded'),metadata)
            with store.state.transaction(dict) as rows:
                self.assertEqual(set(rows),{plan['id']+':'+stage for stage in claimed})
                rows['derive:1:evidence'][1]['phase']='submission_unknown'
            self.assertEqual(store.load('derive:1:evidence')[1]['phase'],'submission_unknown')
            with self.assertRaisesRegex(ValueError,'attempt_missing'):
                store.save(ProviderJob('missing','missing',None,'local','x','unknown',(),()),{})
            self.assertIsNone(store.load('absent'))
            self.assertFalse((root/'mm-domain.json').exists())


def process_processing_claim_crash(root, control, ref_dict, identity):
    """Exit after the real claim, before a job row/provider effect exists."""
    import os
    from .test_processing_authority import Authority
    from adapters.multimodal.job_store import ProcessingJobStore
    ref = MaterialRef.from_dict(ref_dict)
    ctx = dict(identity, job_store=p.MMJobStore(root, control_root=control),
               processing_authority=Authority())
    store = ProcessingJobStore(ctx, ref, 'transcribe_audio',
        dict(material_ref=ref_dict, options={}), {'synthetic': True})
    with store.invocation(), store.operation(attempt_id=store.attempt_id, kind='start'):
        store.claim_dispatch(store.attempt_id)
        os._exit(0)


class ProcessingClaimRecoveryTests(unittest.TestCase):
    from . import test_processing_authority as fixtures
    setUp = fixtures.ProcessingTests.setUp
    call = fixtures.ProcessingTests.call
    cap = fixtures.ProcessingTests.cap
    assert_denied = fixtures.ProcessingTests.assert_denied

    def processing_store(self):
        from adapters.multimodal.job_store import ProcessingJobStore
        return ProcessingJobStore(self.ctx, self.ref, 'transcribe_audio',
            dict(material_ref=self.ref.to_dict(), options={}), {'synthetic': True})

    def test_egress_unknown_reservation_failure_not_retried(self):
        # Both failure before commit and lost acknowledgement after a durable
        # commit must consume this invocation, never retry the lower claim.
        for committed in (False, True):
            attempt = self.ctx['attempt_id']
            if committed:
                attempt += '-committed'; self.ctx['attempt_id'] = attempt
                self.store.guard.authorize_attempt(attempt)
            store = self.processing_store()
            claim = self.store.claim_dispatch
            def fail(attempt_id):
                if committed: claim(attempt_id)
                raise OSError('indeterminate')
            with store.invocation(), store.operation(attempt_id=attempt, kind='start'):
                with patch.object(self.store, 'claim_dispatch', side_effect=fail) as lower:
                    with self.assertRaises(OSError): store.claim_dispatch(attempt)
                    with self.assertRaisesRegex(PermissionError, 'consumed'): store.claim_dispatch(attempt)
                    with self.assertRaisesRegex(PermissionError, 'claim_unknown'):
                        with store.provider_call(): self.provider.calls += 1
                    self.assertEqual(lower.call_count, 1)
            self.assertEqual(self.provider.calls, 0)
        # A new real disk-store instance cannot resend an attempt whose claim
        # committed but whose acknowledgement (and job row) were lost.
        self.assertIsNone(self.store.load(attempt))
        restarted = p.MMJobStore(self.root, control_root=self.control)
        result = self.call(job_store=restarted)
        self.assertIn(result['status'], ('unknown', 'unavailable', 'needs_authorization'))
        resumed = self.call({'job_ref': attempt}, job_store=restarted)
        self.assertEqual(self.cap(resumed)['status'], 'unknown', resumed)
        self.assertEqual((self.provider.calls, self.provider.polls), (0, 0))

    def test_egress_revocation_during_durable_reservation_denies_provider_dispatch(self):
        original = self.store.claim_dispatch
        def revoke(attempt):
            original(attempt)
            self.authority.revoked = True
        with patch.object(self.store, 'claim_dispatch', side_effect=revoke) as claim:
            self.assert_denied(self.call())
            self.assertEqual(claim.call_count, 1)
        self.assertEqual(self.provider.calls, 0)
        row = self.store.load(self.ctx['attempt_id'])
        self.assertEqual((row[0].state, row[1]['phase']), ('unknown', 'submitting'))
        self.authority.revoked = False
        restarted = p.MMJobStore(self.root, control_root=self.control)
        for options in ({}, {'job_ref': self.ctx['attempt_id']}):
            result = self.call(options, job_store=restarted)
            self.assertEqual(self.cap(result)['status'], 'unknown', result)
        self.assertEqual((self.provider.calls, self.provider.polls), (0, 0))

    def test_claim_checks_are_repeatable_and_only_one_successful_claim(self):
        store = self.processing_store()
        with store.invocation(), store.operation(attempt_id=store.attempt_id, kind='start'):
            with patch.object(self.store, 'claim_dispatch', wraps=self.store.claim_dispatch) as claim:
                store._check('dispatch'); store._check('dispatch')
                store.claim_dispatch(store.attempt_id)
                store._check('dispatch'); store._check('dispatch')
                with self.assertRaisesRegex(PermissionError, 'consumed'):
                    store.claim_dispatch(store.attempt_id)
                self.assertEqual(claim.call_count, 1)

    def test_claim_after_process_crash_restarts_with_zero_resends(self):
        identity = {key: self.ctx[key] for key in (
            'owner_ref', 'chat_id', 'profile_ref', 'host_ref', 'task_ref', 'attempt_id')}
        ctx = multiprocessing.get_context('spawn')
        process = ctx.Process(target=process_processing_claim_crash,
            args=(str(self.root), str(self.control), self.ref.to_dict(), identity))
        process.start(); process.join(8)
        if process.is_alive():
            process.terminate(); process.join(3)
            self.fail('claim crash child did not exit')
        self.assertEqual(process.exitcode, 0)
        self.assertIsNone(self.store.load(self.ctx['attempt_id']))
        restarted = p.MMJobStore(self.root, control_root=self.control)
        with patch.object(restarted, 'claim_dispatch', wraps=restarted.claim_dispatch) as claim:
            first = self.call(job_store=restarted)
            self.assertIn(first['status'], ('unknown', 'unavailable', 'needs_authorization'))
            # The existing control record, not a new ledger or memory flag,
            # rejects the restarted first-send claim.
            self.assertEqual(claim.call_count, 1)
            resumed = self.call({'job_ref': self.ctx['attempt_id']}, job_store=restarted)
            self.assertEqual(self.cap(resumed)['status'], 'unknown', resumed)
            self.assertEqual(claim.call_count, 1)
        self.assertEqual((self.provider.calls, self.provider.polls), (0, 0))
