from dataclasses import replace
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from engineering.parallel_control.contracts import Attempt, ProcessRef, to_wire, from_wire
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.supervisor import Supervisor, StartUnknown

def start_and_reconcile(start, supervisor, attempt, *, client=None, timeout=8):
    """Fixture returns only a freshly verified active handle, never respawns."""
    expected = None
    try:
        expected = start()
        token = expected.start_token
        uncertain = False
    except StartUnknown as exc:
        token = exc.start_token
        uncertain = True
    deadline = time.monotonic() + timeout
    published = False
    while True:
        observed = supervisor.reconcile(attempt.attempt_id)
        process = observed.process_ref
        if process is not None and process.start_token != token:
            raise AssertionError('reconciled start token mismatch')
        if expected is not None and process is not None and process != expected:
            raise AssertionError('reconciled process identity mismatch')
        if observed.state in ('EXITED', 'CANCELLED'):
            raise AssertionError('fixture requires active process; terminal receipt is not an active handle')
        if process is not None and observed.state == 'RUNNING':
            if expected is None:
                expected = process
            if client is None:
                return process
            snapshot = client.snapshot('r')
            current = next((item for item in snapshot.attempts if item.attempt_id == attempt.attempt_id), None)
            if current is None:
                raise AssertionError('control attempt missing')
            if current.process_ref is not None and current.process_ref != expected:
                raise AssertionError('control process identity mismatch')
            if uncertain and not published and current.state in ('STARTING', 'RUNNING'):
                result = supervisor.publish_control(attempt.attempt_id, client=client, repo_id='r')
                published = True
                if result.status != 'ok':
                    raise AssertionError('running publication failed: ' + result.status)
                snapshot = client.snapshot('r')
                current = next((item for item in snapshot.attempts if item.attempt_id == attempt.attempt_id), None)
                if current is None:
                    raise AssertionError('control attempt missing')
            if current.process_ref is not None and current.process_ref != expected:
                raise AssertionError('control process identity mismatch')
            if current.state in ('EXITED', 'CANCELLED'):
                raise AssertionError('control attempt terminal; not an active handle')
            # Status ok does not imply RUNNING: recheck both control and supervisor.
            fresh = supervisor.reconcile(attempt.attempt_id)
            if fresh.process_ref is not None and fresh.process_ref != expected:
                raise AssertionError('fresh process identity mismatch')
            if fresh.state in ('EXITED', 'CANCELLED'):
                raise AssertionError('fixture requires active process; terminal receipt is not an active handle')
            if current.state == 'RUNNING' and current.process_ref == expected and fresh.state == 'RUNNING' and fresh.process_ref == expected:
                return expected
        if time.monotonic() >= deadline:
            raise StartUnknown(token)
        time.sleep(.02)

class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='p2-supervisor-')
        self.root=Path(self.tmp.name)
        self.supervisors=[]
        self.processes=[]
    def tearDown(self):
        for supervisor, process in self.processes:
            try:
                supervisor.cancel(process,'cancel-test')
                self.until(lambda: supervisor.inspect(process).state in ('EXITED','CANCELLED'),timeout=4)
            except Exception:
                self.tmp.cleanup()
                raise
        self.tmp.cleanup()
    def until(self, fn,timeout=5):
        deadline=time.monotonic()+timeout
        while True:
            result=fn()
            if result: return result
            self.assertLess(time.monotonic(),deadline,'synthetic process did not finish')
            time.sleep(.02)
    def setup_runner(self,script=None):
        script=script or "import time; print('ready',flush=True); time.sleep(20)"
        binding=RunnerBinding(runner_ref='synthetic',argv=(sys.executable,'-c',script),cwd=self.root,
            model_id='synthetic',effort='high',cancel_grants=('cancel-test',))
        supervisor=Supervisor(self.root/'receipts',bindings=(binding,))
        attempt=Attempt(attempt_id='a',task_id='t',generation=1,state='RESERVED')
        return supervisor,binding,attempt
    def start(self,*args):
        supervisor,binding,attempt=args or self.setup_runner()
        process=start_and_reconcile(lambda: supervisor.start(attempt,binding),supervisor,attempt)
        self.processes.append((supervisor,process))
        return supervisor,binding,attempt,process
    def test_late_guardian_ack_resolves_same_token_without_respawn(self):
        from unittest.mock import patch
        count=self.root/'starts'
        script=(f"from pathlib import Path; import time; p=Path({str(count)!r}); "
                "p.write_text(p.read_text()+'x' if p.exists() else 'x'); time.sleep(1)")
        supervisor,binding,attempt=self.setup_runner(script)
        original=subprocess.Popen
        guard_spawns=[]
        unknown_tokens=[]
        actual_start=supervisor.start
        def capture_unknown(*args, **kwargs):
            try: return actual_start(*args, **kwargs)
            except StartUnknown as exc:
                unknown_tokens.append(exc.start_token)
                raise
        def delayed(argv,*args,**kwargs):
            if '--guard' in argv:
                guard_spawns.append(1)
                code=("import runpy,sys,time; time.sleep(3.5); "
                      "sys.argv=[sys.argv[1],sys.argv[2],sys.argv[3]]; "
                      "runpy.run_path(sys.argv[0],run_name='__main__')")
                argv=[argv[0],'-B','-c',code,argv[2],argv[3],argv[4]]
            return original(argv,*args,**kwargs)
        try:
            with patch.object(supervisor,'start',side_effect=capture_unknown), patch('engineering.parallel_control.supervisor.subprocess.Popen',side_effect=delayed):
                _,_,_,process=self.start(supervisor,binding,attempt)
            self.assertEqual(unknown_tokens,[process.start_token])
            self.assertEqual(len(guard_spawns),1)
            self.assertEqual(supervisor.reconcile('a').process_ref,process)
            self.assertEqual(json.loads((supervisor.root/'a'/'starting.json').read_text())['start_token'],process.start_token)
            self.until(lambda: supervisor.inspect(process).confirmed_terminal,timeout=8)
            self.assertEqual(count.read_text(),'x')
            self.assertEqual(len(list(supervisor.root.glob('*/terminal.json'))),1)
        finally:
            # Allow the bounded fake worker to finish even on RED; do not kill unknown PIDs.
            time.sleep(3)

    def test_uncertain_start_never_respawns_or_accepts_wrong_token(self):
        from unittest.mock import Mock
        supervisor,binding,attempt=self.setup_runner()
        start=Mock(side_effect=StartUnknown('original-token'))
        supervisor.reconcile=Mock(return_value=type('Observation',(),{'process_ref':None,'state':'UNKNOWN'})())
        with self.assertRaises(StartUnknown) as raised:
            start_and_reconcile(start,supervisor,attempt,timeout=.05)
        self.assertEqual(raised.exception.start_token,'original-token')
        start.assert_called_once_with()
        self.assertTrue(all(call.args == ('a',) for call in supervisor.reconcile.call_args_list))
        supervisor.reconcile=Mock(return_value=type('Observation',(),{
            'process_ref':type('Ref',(),{'start_token':'other-token'})(),'state':'RUNNING'})())
        with self.assertRaisesRegex(AssertionError,'token mismatch'):
            start_and_reconcile(lambda: (_ for _ in ()).throw(StartUnknown('original-token')),supervisor,attempt,timeout=.05)

    def test_fixture_rejects_terminal_starting_and_changed_identity(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        supervisor,binding,attempt=self.setup_runner()
        ref=ProcessRef(start_token='same',pid=123,start_identity='i',boot_identity='b',runner_ref='synthetic')
        wrong=replace(ref,start_identity='different')
        def obs(state, process=ref): return NS(state=state,process_ref=process)
        def client_for(state, process=ref):
            return NS(snapshot=Mock(return_value=NS(attempts=[NS(attempt_id='a',state=state,process_ref=process)])))
        supervisor.reconcile=Mock(return_value=obs('EXITED'))
        with self.assertRaisesRegex(AssertionError,'terminal'):
            start_and_reconcile(lambda: ref,supervisor,attempt,timeout=.05)
        supervisor.reconcile=Mock(return_value=obs('RUNNING'))
        with self.assertRaisesRegex(AssertionError,'control process identity mismatch'):
            start_and_reconcile(lambda: ref,supervisor,attempt,client=client_for('RUNNING',wrong),timeout=.05)
        supervisor.reconcile=Mock(side_effect=[obs('RUNNING'),obs('RUNNING',wrong)])
        with self.assertRaisesRegex(AssertionError,'fresh process identity mismatch'):
            start_and_reconcile(lambda: ref,supervisor,attempt,client=client_for('RUNNING'),timeout=.05)
        supervisor.reconcile=Mock(return_value=obs('RUNNING'))
        supervisor.publish_control=Mock(return_value=NS(status='ok'))
        def unknown(): raise StartUnknown('same')
        with self.assertRaises(StartUnknown):
            start_and_reconcile(unknown,supervisor,attempt,client=client_for('STARTING',None),timeout=.05)
        supervisor.publish_control.assert_called_once()

    def test_actual_contract_identity_and_idempotent_restart(self):
        supervisor,binding,attempt,process=self.start()
        self.assertIsInstance(process,ProcessRef)
        self.assertEqual(from_wire(ProcessRef,to_wire(process)),process)
        restarted=Supervisor(supervisor.root,bindings=(binding,))
        self.assertEqual(restarted.start(attempt,binding),process)
        self.assertEqual(restarted.inspect(process).state,'RUNNING')
    def test_legacy_synthetic_receipt_keeps_restart_and_cancel_binding(self):
        supervisor,binding,attempt,process=self.start()
        receipt=supervisor.root/attempt.attempt_id/'starting.json'
        output=supervisor.root/attempt.attempt_id/'stdout.log'
        self.until(lambda: output.exists() and output.read_text().strip()=='ready')
        original=receipt.read_text()
        legacy=json.loads(original)
        legacy['binding'].pop('service_tier',None)
        legacy['binding'].pop('sandbox',None)
        receipt.write_text(json.dumps(legacy))
        try:
            restarted=Supervisor(supervisor.root,bindings=(binding,))
            # The legacy receipt must still authorize this exact runner's grant.
            self.assertEqual(restarted.cancel(process,'cancel-test').state,'CANCEL_REQUESTED')
            self.until(lambda: restarted.inspect(process).state=='CANCELLED')
            self.assertEqual(restarted.reserve(attempt,binding),process.start_token)
            self.assertEqual(restarted.start(attempt,binding),process)
            for changed in (replace(binding,service_tier='fast'),
                            replace(binding,sandbox='read-only')):
                owner=Supervisor(supervisor.root,bindings=(changed,))
                with self.assertRaises(ValueError): owner.reserve(attempt,changed)
                self.assertEqual(owner.cancel(process,'cancel-test').reason,'cancel_grant_denied')
        finally:
            receipt.write_text(original)
    def test_starting_without_identity_never_respawns(self):
        from unittest.mock import patch
        supervisor,binding,attempt=self.setup_runner()
        token=supervisor.reserve(attempt,binding)
        restarted=Supervisor(supervisor.root,bindings=(binding,))
        with patch('engineering.parallel_control.supervisor.subprocess.Popen') as spawn:
            for owner in (supervisor,restarted):
                with self.assertRaises(StartUnknown) as raised: owner.start(attempt,binding)
                self.assertEqual(raised.exception.start_token,token)
            spawn.assert_not_called()
        self.assertEqual(supervisor.reconcile(attempt.attempt_id).state,'UNKNOWN')
        self.assertFalse((supervisor.root/attempt.attempt_id/'guardian.log').exists())
    def test_pid_start_boot_and_runner_mismatch_never_kill(self):
        supervisor,binding,attempt,process=self.start()
        for forged in (replace(process,pid=os.getpid()),replace(process,start_identity='wrong'),
                       replace(process,boot_identity='wrong'),replace(process,runner_ref='wrong')):
            self.assertEqual(supervisor.inspect(forged).state,'UNKNOWN')
            self.assertFalse(supervisor.cancel(forged,'cancel-test').confirmed)
        self.assertEqual(supervisor.inspect(process).state,'RUNNING')
    def test_cancel_tree_confirm_before_release_and_unrelated_survives(self):
        child=self.root/'child.json'
        script=("import subprocess,sys,time,json,pathlib; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); "
                f"pathlib.Path({str(child)!r}).write_text(json.dumps(p.pid)); time.sleep(20)")
        supervisor,binding,attempt,process=self.start(*self.setup_runner(script))
        self.until(child.exists)
        with subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'],stdin=subprocess.DEVNULL) as other:
            try:
                denied=supervisor.cancel(process,'wrong-grant')
                self.assertFalse(denied.confirmed)
                receipt=supervisor.cancel(process,'cancel-test')
                self.assertEqual(receipt.state,'CANCEL_REQUESTED')
                self.assertFalse(receipt.confirmed)
                self.until(lambda: supervisor.inspect(process).state=='CANCELLED')
                self.assertTrue(supervisor.cancel(process,'cancel-test').confirmed)
                self.assertIsNone(other.poll())
                self.assertFalse(supervisor.process_alive(json.loads(child.read_text())))
            finally: other.kill(); other.wait()
    def test_parent_exit_and_lost_ack_recover_one_terminal_receipt(self):
        gate=self.root/'gate'
        count=self.root/'starts'
        script=(f"from pathlib import Path; import time; p=Path({str(count)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x'); "
                f"print('ready',flush=True)\nwhile not Path({str(gate)!r}).exists(): time.sleep(.02)\nprint('complete',flush=True)")
        supervisor,binding,attempt=self.setup_runner(script)
        parent_code=("from pathlib import Path; import os,json; from engineering.parallel_control.supervisor import Supervisor; "
                     "from engineering.parallel_control.runners import RunnerBinding; from engineering.parallel_control.contracts import Attempt; "
                     f"s=Supervisor(Path({str(supervisor.root)!r}),bindings=(RunnerBinding(runner_ref='synthetic',argv={binding.argv!r},cwd=Path({str(self.root)!r}),model_id='synthetic',effort='high',cancel_grants=('cancel-test',)),)); "
                     "s.start(Attempt(attempt_id='a',task_id='t',generation=1,state='RESERVED'),s.bindings['synthetic']); os._exit(0)")
        parent=subprocess.run([sys.executable,'-B','-c',parent_code],stdin=subprocess.DEVNULL,timeout=6)
        self.assertEqual(parent.returncode,0)
        observed=supervisor.reconcile('a')
        self.assertEqual(observed.state,'RUNNING')
        process=observed.process_ref
        self.processes.append((supervisor,process))
        self.assertEqual(supervisor.start(attempt,binding),process)
        gate.touch()
        self.until(lambda: supervisor.inspect(process).state=='EXITED')
        self.assertEqual(count.read_text(),'x')
        receipts=list(supervisor.root.glob('*/terminal.json'))
        self.assertEqual(len(receipts),1)
        before=receipts[0].read_bytes()
        self.assertEqual(supervisor.inspect(process).exit_code,0)
        self.assertEqual(supervisor.inspect(process).result_refs,supervisor.reconcile('a').result_refs)
        self.assertEqual(receipts[0].read_bytes(),before)
    def test_root_exit_does_not_release_live_detached_descendant(self):
        from engineering.parallel_control.supervisor import _identity, _signal_checked
        import signal
        child=self.root/'detached.json'
        gate=self.root/'allow-root-exit'
        script=("import subprocess,sys,time,json,pathlib; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'],start_new_session=True); "
                f"pathlib.Path({str(child)!r}).write_text(json.dumps(p.pid)); "
                f"gate=pathlib.Path({str(gate)!r}); deadline=time.monotonic()+15; "
                "exec('while not gate.exists() and time.monotonic()<deadline: time.sleep(.02)'); "
                "sys.exit(0 if gate.exists() else 91)")
        supervisor,binding,attempt,process=self.start(*self.setup_runner(script))
        self.until(child.exists)
        def published_child():
            try:
                value=json.loads(child.read_text())
                return value if type(value) is int and value > 0 else None
            except (FileNotFoundError, json.JSONDecodeError):
                return None
        child_pid=self.until(published_child)
        child_identity=_identity(child_pid)
        self.assertIsNotNone(child_identity)
        tree=supervisor.root/'a'/'tree.json'
        try:
            self.until(lambda: tree.exists() and json.loads(tree.read_text()).get(str(child_pid))==child_identity,timeout=8)
            self.assertTrue(supervisor.process_alive(process.pid))
            self.assertFalse((supervisor.root/'a'/'terminal.json').exists())
            gate.touch()
            self.until(lambda: not supervisor.process_alive(process.pid))
            self.assertEqual(supervisor.inspect(process).state,'RUNNING')
            self.assertFalse((supervisor.root/'a'/'terminal.json').exists())
            self.assertFalse(supervisor.cancel(process,'cancel-test').confirmed)
            self.until(lambda: supervisor.inspect(process).state=='CANCELLED')
            self.assertFalse(supervisor.process_alive(json.loads(child.read_text())))
        finally:
            # If observation itself times out, release only this fixture child.
            _signal_checked(child_pid,child_identity,signal.SIGKILL)

    def test_guardian_crash_remains_unknown_never_respawns(self):
        from engineering.parallel_control.supervisor import _signal_checked, _identity
        import signal
        starts=self.root/'start-count'
        script=f"from pathlib import Path; import time; Path({str(starts)!r}).write_text('one'); time.sleep(.8)"
        supervisor,binding,attempt,process=self.start(*self.setup_runner(script))
        self.until(starts.exists)
        guardian=json.loads((supervisor.root/'a'/'running.json').read_text())['guardian']
        _signal_checked(guardian['pid'],guardian['start_identity'],signal.SIGKILL)
        self.until(lambda: _identity(guardian['pid']) is None)
        restarted=Supervisor(supervisor.root,bindings=(binding,))
        self.assertEqual(restarted.inspect(process).state,'UNKNOWN')
        with self.assertRaises(StartUnknown): restarted.start(attempt,binding)
        self.assertEqual(starts.read_text(),'one')
        self.until(lambda: not supervisor.process_alive(process.pid))
        self.assertFalse((supervisor.root/'a'/'terminal.json').exists())
        self.assertFalse(restarted.cancel(process,'cancel-test').confirmed)
        self.processes.remove((supervisor,process))

    def test_two_callers_start_only_one_process(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        import fcntl
        import threading
        supervisor,binding,attempt=self.setup_runner()
        second=Supervisor(supervisor.root,bindings=(binding,))
        reserved=threading.Event()
        release=threading.Event()
        checkpoint=threading.Event()
        follower=threading.local()
        reserve=supervisor._reserve
        flock=fcntl.flock
        monotonic=time.monotonic
        def pause_creator(*args):
            result=reserve(*args)
            reserved.set()
            self.assertTrue(release.wait(5),'creator was not released')
            return result
        def observe_contention(fd,operation):
            if getattr(follower,'active',False) and operation==fcntl.LOCK_EX:
                try:
                    return flock(fd,operation|fcntl.LOCK_NB)
                except BlockingIOError:
                    checkpoint.set()  # A real OS lock is held by the creator.
            return flock(fd,operation)
        def follower_clock():
            if getattr(follower,'active',False):
                follower.ticks+=1
                return follower.ticks
            return monotonic()
        def start_follower():
            follower.active=True
            follower.ticks=0
            return second.start(attempt,binding)
        with patch.object(supervisor,'_reserve',side_effect=pause_creator), \
                patch('engineering.parallel_control.supervisor.fcntl.flock',side_effect=observe_contention), \
                patch('engineering.parallel_control.supervisor.time.monotonic',side_effect=follower_clock), \
                patch('engineering.parallel_control.supervisor.subprocess.Popen',wraps=subprocess.Popen) as spawn:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(supervisor.start,attempt,binding)
                try:
                    self.assertTrue(reserved.wait(5),'creator did not reserve STARTING')
                    following=pool.submit(start_follower)
                    following.add_done_callback(lambda _: checkpoint.set())
                    # Without serialization, the follower's unchanged observation
                    # deadline expires while the creator is paused before spawn.
                    self.assertTrue(checkpoint.wait(5),'follower made no causal progress')
                finally:
                    release.set()
                process=first.result(timeout=5)
                self.processes.append((supervisor,process))
                results=[process,following.result(timeout=5)]
            self.assertEqual(sum('--guard' in call.args[0] for call in spawn.call_args_list),1)
        self.assertEqual(results[0],results[1])
        self.assertEqual(len(list(supervisor.root.glob('*/running.json'))),1)

    def test_interrupted_creator_keeps_starting_unknown_never_respawns(self):
        from unittest.mock import patch
        supervisor,binding,attempt=self.setup_runner()
        with patch.object(supervisor,'_launch',side_effect=RuntimeError('interrupted before spawn')):
            with self.assertRaisesRegex(RuntimeError,'interrupted before spawn'):
                supervisor.start(attempt,binding)
        token=supervisor.reserve(attempt,binding)
        restarted=Supervisor(supervisor.root,bindings=(binding,))
        with patch('engineering.parallel_control.supervisor.subprocess.Popen') as spawn:
            with self.assertRaises(StartUnknown) as raised: restarted.start(attempt,binding)
            self.assertEqual(raised.exception.start_token,token)
            spawn.assert_not_called()
        self.assertEqual(restarted.reconcile(attempt.attempt_id).state,'UNKNOWN')
        self.assertFalse((supervisor.root/attempt.attempt_id/'running.json').exists())

    def test_incomplete_start_journal_never_respawns(self):
        supervisor,binding,attempt=self.setup_runner()
        (supervisor.root/attempt.attempt_id).mkdir(mode=0o700)
        with self.assertRaises(StartUnknown): supervisor.start(attempt,binding)
        self.assertEqual(supervisor.reconcile(attempt.attempt_id).state,'UNKNOWN')
        self.assertFalse((supervisor.root/attempt.attempt_id/'running.json').exists())

    def test_cancel_escalates_only_verified_stubborn_process(self):
        ready=self.root/'stubborn-ready'
        script=("import signal,time,pathlib; signal.signal(signal.SIGTERM,signal.SIG_IGN); "
                f"pathlib.Path({str(ready)!r}).touch(); time.sleep(20)")
        supervisor,binding,attempt,process=self.start(*self.setup_runner(script))
        self.until(ready.exists)
        self.assertFalse(supervisor.cancel(process,'cancel-test').confirmed)
        self.until(lambda: supervisor.inspect(process).state=='CANCELLED')
        self.assertEqual(supervisor.inspect(process).exit_code,-9)

    def test_host_binding_rejected_when_changed(self):
        supervisor,binding,attempt=self.setup_runner()
        with self.assertRaises(ValueError): supervisor.start(attempt,replace(binding,effort='low'))

class P1ConnectionTests(unittest.TestCase):
    """Real P1 socket/SQLite + real P2 subprocesses, no fake control state."""
    def setUp(self):
        from engineering.parallel_control.authority import Authority, RepoBinding, PrincipalBinding, Grant
        from engineering.parallel_control.store import Store
        from engineering.parallel_control.service import ControlService, ControlClient
        self.tmp=tempfile.TemporaryDirectory(prefix='p2-p1-',dir='/tmp')
        self.root=Path(self.tmp.name).resolve()
        self.repo=self.root/'repo'; self.repo.mkdir()
        self.auth=Authority(repos=(RepoBinding(repo_id='r',root=self.repo),),principals=(
            PrincipalBinding(principal_ref='c0',role='C0',repo_id='r'),
            PrincipalBinding(principal_ref='next',role='C0',repo_id='r'),
            PrincipalBinding(principal_ref='synthetic',role='EXECUTOR',repo_id='r',grant_ref='executor-grant')),
            grants=(Grant(grant_ref='executor-grant',principal_ref='synthetic',repo_id='r',
                          actions=('transition','release_resources'),task_ids=('task',)),))
        self.auth.bootstrap('c0',controller_epoch=1)
        self.store=Store(self.root/'state',self.auth)
        self.service=ControlService(self.store,self.store.root/'control.sock',self.auth).start()
        self.client=ControlClient(self.service.socket_path,self.auth.bind_channel('c0'))
        self.executor=ControlClient(self.service.socket_path,self.auth.bind_channel('synthetic'))
        self.process=None
        self.supervisor=None
    def tearDown(self):
        try:
            if self.process is not None:
                self.supervisor.cancel(self.process,'cancel-test')
                self.until(lambda: self.supervisor.inspect(self.process).confirmed_terminal)
        finally:
            self.service.close(); self.store.close(); self.tmp.cleanup()
    def until(self,fn):
        deadline=time.monotonic()+5
        while not fn():
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.02)
    def request(self,action,payload,client=None):
        from engineering.parallel_control.contracts import ControlRequest
        client=client or self.client
        return client.dispatch(ControlRequest(request_id=os.urandom(8).hex(),
            expected_revision=client.snapshot('r').revision,action=action,payload=payload))
    def claim(self,script="import time; print('ready',flush=True); time.sleep(20)"):
        from engineering.parallel_control.contracts import TaskSpec, RegisterTask, Transition, ClaimTask
        spec=TaskSpec(task_id='task',repo_id='r',goal='synthetic process lifecycle',
                      acceptance_refs=('gate',),base_sha='941897b5',write_set=('src/work',))
        self.assertEqual(self.request('register_task',RegisterTask(task=spec)).status,'ok')
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='task',state='READY')).status,'ok')
        reply=self.request('claim',ClaimTask(task_id='task',runner_ref='synthetic'))
        self.assertEqual(reply.status,'ok',reply.reason)
        attempt=from_wire(Attempt,dict(reply.data['attempt']))
        binding=RunnerBinding(runner_ref='synthetic',argv=(sys.executable,'-c',script),cwd=self.repo,
            model_id='synthetic',effort='high',cancel_grants=('cancel-test',))
        self.supervisor=Supervisor(self.root/'processes',bindings=(binding,))
        return attempt,binding
    def launch(self,script="import time; print('ready',flush=True); time.sleep(20)"):
        attempt,binding=self.claim(script)
        self.process=start_and_reconcile(lambda: self.supervisor.start_controlled(attempt,binding,client=self.client,repo_id='r'),self.supervisor,attempt,client=self.client)
        return attempt,binding
    def test_publication_unknown_never_returns_stale_active_handle(self):
        from unittest.mock import patch
        from engineering.parallel_control.runners import ProcessObservation
        count=self.repo/'starts'
        script=(f"from pathlib import Path; import time; p=Path({str(count)!r}); "
                "p.write_text(p.read_text()+'x' if p.exists() else 'x'); time.sleep(20)")
        attempt,binding=self.claim(script)
        real_start=self.supervisor.start_controlled
        real_reconcile=self.supervisor.reconcile
        guard_spawns=[]
        original_popen=subprocess.Popen
        def counted(argv,*args,**kwargs):
            if '--guard' in argv: guard_spawns.append(1)
            return original_popen(argv,*args,**kwargs)
        patcher=None
        def start_then_lose_observation():
            nonlocal patcher
            self.process=real_start(attempt,binding,client=self.client,repo_id='r')
            self.until(count.exists)
            observations=[0]
            def observe(a):
                observations[0]+=1
                if observations[0] == 1: return real_reconcile(a)
                return ProcessObservation(process_ref=self.process,state='UNKNOWN',reason='process_identity_unverified')
            patcher=patch.object(self.supervisor,'reconcile',side_effect=observe)
            patcher.start()
            raise StartUnknown(self.process.start_token)
        try:
            with patch('engineering.parallel_control.supervisor.subprocess.Popen',side_effect=counted):
                with self.assertRaises(StartUnknown) as error:
                    start_and_reconcile(start_then_lose_observation,self.supervisor,attempt,client=self.client,timeout=.3)
            self.assertEqual(error.exception.start_token,self.process.start_token)
            current=self.client.snapshot('r').attempts[0]
            self.assertEqual(current.state,'UNKNOWN')
            self.assertEqual(current.process_ref,self.process)
            self.assertEqual(guard_spawns,[1])
            self.assertEqual(count.read_text(),'x')
        finally:
            if patcher is not None: patcher.stop()

    def test_late_controlled_ack_publishes_same_process_once(self):
        from unittest.mock import patch
        count=self.repo/'starts'
        gate=self.repo/'gate'
        script=(f"from pathlib import Path; import time; p=Path({str(count)!r}); "
                f"p.write_text(p.read_text()+'x' if p.exists() else 'x')\nwhile not Path({str(gate)!r}).exists(): time.sleep(.02)")
        original=subprocess.Popen
        spawns=[]
        def delayed(argv,*args,**kwargs):
            if '--guard' in argv:
                spawns.append(1)
                code=("import runpy,sys,time; time.sleep(3.5); "
                      "sys.argv=[sys.argv[1],sys.argv[2],sys.argv[3]]; "
                      "runpy.run_path(sys.argv[0],run_name='__main__')")
                argv=[argv[0],'-B','-c',code,argv[2],argv[3],argv[4]]
            return original(argv,*args,**kwargs)
        try:
            with patch('engineering.parallel_control.supervisor.subprocess.Popen',side_effect=delayed):
                attempt,binding=self.launch(script)
            self.assertEqual(len(spawns),1)
            current=self.client.snapshot('r').attempts[0]
            self.assertEqual(current.state,'RUNNING')
            self.assertEqual(current.process_ref,self.process)
            self.assertEqual(self.supervisor.reconcile(attempt.attempt_id).process_ref,self.process)
            self.until(count.exists)
            self.assertEqual(count.read_text(),'x')
            gate.touch()
            self.until(lambda: self.supervisor.inspect(self.process).confirmed_terminal)
            self.assertEqual(len(list(self.supervisor.root.glob('*/terminal.json'))),1)
        finally:
            gate.touch()

    def test_socket_claim_spawn_receipt_release_and_event_payload(self):
        from engineering.parallel_control.contracts import ReleaseResources
        attempt,binding=self.launch("import time; print('complete',flush=True); time.sleep(.2)")
        current=self.client.snapshot('r').attempts[0]
        self.assertEqual(current.state,'RUNNING')
        self.assertEqual(current.process_ref,self.process)
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=attempt.attempt_id)).status,'blocked')
        self.until(lambda: self.supervisor.inspect(self.process).state=='EXITED')
        with self.assertRaises(PermissionError):
            self.supervisor.publish_control(attempt.attempt_id,client=self.executor,repo_id='r')
        reply=self.supervisor.publish_control(attempt.attempt_id,client=self.executor,repo_id='r',confirm_exit=self.auth.confirm_exit)
        self.assertEqual(reply.status,'ok',reply.reason)
        events=self.client.events(0,100)
        payload=self.client.event_payload(events[-1].payload_ref)
        self.assertEqual(payload['payload']['process_ref']['start_token'],self.process.start_token)
        count=len(events)
        replay=self.supervisor.publish_control(attempt.attempt_id,client=self.executor,repo_id='r',confirm_exit=self.auth.confirm_exit)
        self.assertEqual(replay.status,'ok')
        self.assertEqual(len(self.client.events(0,100)),count)
        view=self.client.snapshot('r')
        self.assertEqual(view.attempts[0].state,'EXITED')
        self.assertIn(self.auth.exit_receipt(attempt.attempt_id),view.attempts[0].result_refs)
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=attempt.attempt_id)).status,'ok')
        self.assertEqual(self.client.snapshot('r').claims,())
    def test_handoff_preserves_worker_old_cancel_denied_new_executor_can_settle(self):
        from engineering.parallel_control.contracts import ReleaseResources
        attempt,binding=self.launch()
        before=self.process
        state=self.store.handoff_state('r')
        self.assertEqual(self.store.prepare_reconciled_handoff('r','checkpoint','next',expected_epoch=1,
            expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.auth).status,'ok')
        self.auth.allow_successor('checkpoint','next',2)
        state=self.store.handoff_state('r')
        self.assertEqual(self.store.activate_reconciled_successor('r','checkpoint',1,'next',
            expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.auth).status,'ok')
        denied=self.supervisor.cancel_controlled(self.process,'cancel-test',client=self.client,repo_id='r')
        self.assertFalse(denied.confirmed)
        self.assertEqual(denied.reason,'control_cancel_stale')
        self.assertEqual(self.supervisor.inspect(self.process).state,'RUNNING')
        current=self.executor.snapshot('r').attempts[0]
        self.assertEqual(current.process_ref,before)
        self.assertEqual(current.generation,attempt.generation)
        receipt=self.supervisor.cancel_controlled(self.process,'cancel-test',client=self.executor,repo_id='r')
        self.assertFalse(receipt.confirmed)
        self.assertEqual(receipt.state,'CANCEL_REQUESTED')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=attempt.attempt_id),self.executor).status,'blocked')
        self.until(lambda: self.supervisor.inspect(self.process).state=='CANCELLED')
        self.assertEqual(self.supervisor.publish_control(attempt.attempt_id,client=self.executor,repo_id='r',confirm_exit=self.auth.confirm_exit).status,'ok')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=attempt.attempt_id),self.executor).status,'ok')
        self.assertEqual(self.executor.snapshot('r').claims,())
    def test_running_socket_ack_lost_restarts_without_second_spawn(self):
        from unittest.mock import patch
        count=self.repo/'starts'
        gate=self.repo/'gate'
        script=(f"from pathlib import Path; import time; p=Path({str(count)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x')\n"
                f"while not Path({str(gate)!r}).exists(): time.sleep(.02)\nprint('complete',flush=True)")
        attempt,binding=self.claim(script)
        dispatch=self.client.dispatch
        def drop_running_ack(request):
            result=dispatch(request)
            if getattr(request.payload,'state',None)=='RUNNING':
                self.assertEqual(result.status,'ok')
                raise ConnectionError('synthetic lost running ack after actual socket commit')
            return result
        with patch.object(self.client,'dispatch',side_effect=drop_running_ack):
            with self.assertRaises(ConnectionError):
                self.supervisor.start_controlled(attempt,binding,client=self.client,repo_id='r')
        self.process=self.client.snapshot('r').attempts[0].process_ref
        self.assertIsInstance(self.process,ProcessRef)
        self.until(count.exists)
        restarted=Supervisor(self.supervisor.root,bindings=(binding,))
        event_count=len(self.client.events(0,100))
        self.assertEqual(restarted.start_controlled(attempt,binding,client=self.client,repo_id='r'),self.process)
        self.assertEqual(len(self.client.events(0,100)),event_count)
        gate.touch()
        self.until(lambda: restarted.inspect(self.process).state=='EXITED')
        self.assertEqual(count.read_text(),'x')
        self.assertEqual(restarted.publish_control(attempt.attempt_id,client=self.executor,repo_id='r',confirm_exit=self.auth.confirm_exit).status,'ok')

    def test_lost_control_ack_keeps_starting_unknown_does_not_spawn(self):
        from unittest.mock import patch
        from engineering.parallel_control.contracts import Transition
        attempt,binding=self.claim()
        dispatch=self.client.dispatch
        def drop_ack(request):
            result=dispatch(request)
            self.assertEqual(result.status,'ok')
            raise ConnectionError('synthetic lost ack after actual socket commit')
        with patch.object(self.client,'dispatch',side_effect=drop_ack):
            with self.assertRaises(ConnectionError):
                self.supervisor.start_controlled(attempt,binding,client=self.client,repo_id='r')
        self.assertEqual(self.client.snapshot('r').attempts[0].state,'STARTING')
        self.assertEqual(self.supervisor.reconcile(attempt.attempt_id).state,'UNKNOWN')
        restarted=Supervisor(self.supervisor.root,bindings=(binding,))
        with self.assertRaises(StartUnknown):
            restarted.start_controlled(attempt,binding,client=self.client,repo_id='r')
        self.assertEqual(list(self.supervisor.root.glob('*/running.json')),[])
        self.assertEqual(restarted.publish_control(attempt.attempt_id,client=self.executor,repo_id='r').status,'ok')
        self.assertEqual(self.client.snapshot('r').attempts[0].state,'UNKNOWN')
        self.assertTrue(self.client.snapshot('r').claims)


if __name__ == '__main__':
    unittest.main()
