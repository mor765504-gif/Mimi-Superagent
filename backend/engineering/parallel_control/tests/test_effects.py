"""Real P1 socket/SQLite + isolated subprocess/target fault checks; no fake ledger."""
from dataclasses import replace
import json
import multiprocessing
import pwd
import sys
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import (
    ActivateSuccessor, ControlRequest, PrepareHandoff, ResourceClaim, Operation,
    SettleOperation, ReleaseResources,
)
from engineering.parallel_control.service import ControlClient, ControlService
from engineering.parallel_control.store import Store
from engineering.parallel_control.effects import (
    ActionBinding, EffectPort, EffectRejected, P1EffectAdapter,
)
from engineering.parallel_control.target_guard import TargetBusy, TargetGuard, ServiceIdentity, ServicePreflight

PYTHON = sys.executable
SCRIPT = '''import json, os, pathlib, sys, time
root = pathlib.Path(sys.argv[1])
op_id = os.environ['P3_OP_ID']
with (root / 'count').open('a') as out:
    out.write(op_id + '\\n')
(root / 'started').write_text(op_id)
if sys.argv[2] == 'wait':
    while not (root / 'finish').exists(): time.sleep(.01)
(root / 'version').write_text('v2')
(root / (op_id + '.result')).write_text(json.dumps({'op_id':op_id, 'digest':os.environ['P3_PAYLOAD_DIGEST'], 'state':'SUCCEEDED'}))
'''


class EffectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='p3fx-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.target = self.root / 'target'
        self.target.mkdir()
        (self.target / 'version').write_text('v1')
        self.script = self.root / 'synthetic_p3_action.py'
        self.script.write_text(SCRIPT)
        resource = ResourceClaim(resource_id='target:synthetic', mode='exclusive', scope='host:p3')
        ops = ('op1','op2','op3')
        self.auth = Authority(
            repos=(RepoBinding(repo_id='r',root=self.root,resources=(resource,)),),
            principals=(PrincipalBinding(principal_ref='c0',role='C0',repo_id='r'),
                        PrincipalBinding(principal_ref='cnew',role='C0',repo_id='r'),
                        PrincipalBinding(principal_ref='sink',role='EXECUTOR',repo_id='r',grant_ref='sink-grant')),
            grants=(Grant(grant_ref='effect-grant',principal_ref='c0',repo_id='r',actions=('accept_operation',),operation_ids=ops,resource_ids=(resource.resource_id,)),
                    Grant(grant_ref='new-grant',principal_ref='cnew',repo_id='r',actions=('accept_operation',),operation_ids=ops,resource_ids=(resource.resource_id,)),
                    Grant(grant_ref='sink-grant',principal_ref='sink',repo_id='r',actions=('settle_operation','release_resources','append_observation'),operation_ids=ops,resource_ids=(resource.resource_id,))))
        self.ctx = self.auth.bootstrap('c0',controller_epoch=1)
        self.store = Store(self.root / 'state', self.auth)
        self.service = ControlService(self.store, self.store.root / 'control.sock', self.auth).start()
        self.addCleanup(self.store.close)
        self.addCleanup(self.service.close)
        self.client = ControlClient(self.service.socket_path,self.auth.bind_channel('sink'))
        self.c0 = ControlClient(self.service.socket_path,self.auth.bind_channel('c0'))
        self.adapter = P1EffectAdapter(self.auth,self.client,'r','sink')
        self.port = self.make_port()
        self.addCleanup(self.port.close)

    def make_action(self, mode='quick'):
        def readback(op):
            path = self.target / (op.op_id + '.result')
            if not path.exists(): return None
            raw = json.loads(path.read_text())
            if (raw['op_id'], raw['digest']) != (op.op_id, op.payload_digest): raise ValueError('receipt identity mismatch')
            return raw['state'], (str(path),)
        return ActionBinding(name='synthetic-restart',target_ref='target:synthetic',
                             argv=(PYTHON,str(self.script),str(self.target),mode),cwd=self.root,
                             target_version=lambda: (self.target/'version').read_text(),readback=readback)

    def make_port(self, action=None):
        return EffectPort(self.adapter,(action or self.make_action(),),self.root/'receipts',self.root/'locks')

    def op(self, identity='op1', action=None):
        action = action or self.make_action()
        return Operation(op_id=identity,kind=action.name,target_ref=action.target_ref,
                         payload_digest=action.payload_digest,expected_target_version='v1',
                         grant_ref='effect-grant',executor_ref='sink')

    def wait_started(self):
        deadline = time.monotonic()+4
        while not (self.target/'started').exists() and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertTrue((self.target/'started').exists(), 'synthetic action did not start')

    def assert_claim(self, op_id):
        self.assertTrue(any(c.owner_ref==op_id for c in self.client.snapshot('r').claims))

    def dispatch(self, client, action, payload):
        return client.dispatch(ControlRequest(request_id=os.urandom(12).hex(),
                              expected_revision=client.snapshot('r').revision,action=action,payload=payload))

    def expire_lease(self):
        from engineering.parallel_control.contracts import HostClockSample
        lease = self.store.lease('r')
        self.auth._clock = lambda: HostClockSample(
            wall_time=lease.expires_at + 1, monotonic_time=lease.expires_monotonic + 1,
            boot_id=lease.boot_id)

    def assert_no_launch(self):
        self.assertFalse((self.target/'count').exists())
        self.assertFalse(self.port._path('op1', 'launch-intent').exists())
        self.assertFalse(self.port._path('op1', 'readback').exists())
        self.assert_claim('op1')
        with self.assertRaises(TargetBusy):
            with TargetGuard(self.root/'locks', 'target:synthetic'):
                pass

    def test_first_launch_rejects_expired_lease_without_prior_observation(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        lease = self.store.lease('r')
        self.expire_lease()
        with self.assertRaisesRegex(EffectRejected, 'lease expired'):
            self.port.execute(prepared.prepared_ref)
        self.assertEqual(self.adapter.operation('op1').state, 'ACCEPTED')
        self.assertEqual(self.store.lease('r'), lease)
        self.assert_no_launch()

    def test_first_launch_rejects_durably_invalidated_lease(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        self.expire_lease()
        self.assertEqual(self.store.check_controller_lease('r', 'c0', 1).status, 'stale')
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)
        self.assert_no_launch()

    def test_first_launch_rejects_stopped_new_writes(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        lease = self.store.lease('r')
        self.assertEqual(self.store.stop_controller_writes(
            'r', 'c0', 1, host_authority=self.auth).status, 'ok')
        self.assertFalse(self.store.handoff_state('r').new_writes_allowed)
        with self.assertRaisesRegex(EffectRejected, 'stopped'):
            self.port.execute(prepared.prepared_ref)
        self.assertEqual(self.adapter.operation('op1').state, 'ACCEPTED')
        self.assertEqual(self.store.lease('r'), lease)
        self.assert_no_launch()

    def test_first_launch_checks_durable_epoch_not_only_memory(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        # A mismatched durable generation must fail closed, even if the host
        # object has not yet observed it. This is a disposable fault fixture.
        with self.store._lock, self.auth._lock:
            self.store._db.execute('UPDATE metadata SET controller_epoch=2 WHERE singleton=1')
        with self.assertRaisesRegex(EffectRejected, 'authority changed'):
            self.port.execute(prepared.prepared_ref)
        self.assert_no_launch()

    def test_final_launch_fence_rechecks_expiry_after_running_settlement(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        settle = self.adapter.settle
        def expire_after_running(op_id, state, refs=()):
            result = settle(op_id, state, refs)
            if state == 'RUNNING': self.expire_lease()
            return result
        with patch.object(self.adapter, 'settle', side_effect=expire_after_running):
            self.assertEqual(self.port.execute(prepared.prepared_ref).state, 'UNKNOWN')
        self.assertEqual(self.adapter.operation('op1').state, 'UNKNOWN')
        self.assert_no_launch()

    def test_expiry_at_last_sink_check_preserves_intent_without_receipt(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        write_once = self.port._write_once
        def expire_after_intent(path, data):
            write_once(path, data)
            if path == self.port._path('op1', 'launch-intent'):
                self.expire_lease()
        with patch.object(self.port, '_write_once', side_effect=expire_after_intent):
            self.assertEqual(self.port.execute(prepared.prepared_ref).state, 'UNKNOWN')
        self.assertFalse((self.target/'count').exists())
        self.assertFalse(self.port._path('op1', 'readback').exists())
        self.assertTrue(self.port._path('op1', 'launch-intent').exists())
        self.assert_claim('op1')
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)

    def test_stop_wins_between_running_and_physical_launch(self):
        prepared = self.port.prepare(self.op(), self.ctx)
        ready, resume = threading.Event(), threading.Event()
        settle = self.adapter.settle
        def pause_after_running(op_id, state, refs=()):
            result = settle(op_id, state, refs)
            if state == 'RUNNING':
                ready.set()
                if not resume.wait(4): raise RuntimeError('stop fixture timed out')
            return result
        outcomes = []
        with patch.object(self.adapter, 'settle', side_effect=pause_after_running):
            thread = threading.Thread(target=lambda: outcomes.append(self.port.execute(prepared.prepared_ref)))
            thread.start()
            try:
                self.assertTrue(ready.wait(4))
                self.assertEqual(self.store.stop_controller_writes(
                    'r', 'c0', 1, host_authority=self.auth).status, 'ok')
            finally:
                resume.set()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcomes[0].state, 'UNKNOWN')
        self.assert_no_launch()

    def test_launch_wins_and_stop_waits_for_physical_dispatch_only(self):
        action = self.make_action('wait')
        port = self.make_port(action)
        self.addCleanup(port.close)
        prepared = port.prepare(self.op(action=action), self.ctx)
        at_popen, allow_popen, stopping, stopped = (threading.Event() for _ in range(4))
        popen = __import__('subprocess').Popen
        def paused_popen(*args, **kwargs):
            if args[0] != action.argv:
                return popen(*args, **kwargs)
            at_popen.set()
            if not allow_popen.wait(4): raise RuntimeError('launch fixture timed out')
            return popen(*args, **kwargs)
        outcomes, stop_results = [], []
        def stop():
            stopping.set()
            stop_results.append(self.store.stop_controller_writes('r', 'c0', 1, host_authority=self.auth))
            stopped.set()
        with patch('engineering.parallel_control.effects.subprocess.Popen', side_effect=paused_popen):
            launch_thread = threading.Thread(target=lambda: outcomes.append(port.execute(prepared.prepared_ref)))
            stop_thread = threading.Thread(target=stop)
            launch_thread.start()
            try:
                self.assertTrue(at_popen.wait(4))
                stop_thread.start()
                self.assertTrue(stopping.wait(4))
                self.assertFalse(stopped.wait(.05))
                allow_popen.set()
                self.wait_started()
                self.assertTrue(stopped.wait(4))
                self.assertEqual(stop_results[0].status, 'ok')
                self.assertTrue(launch_thread.is_alive())
                self.assert_claim('op1')
                self.assertEqual(port.reconcile('op1').state, 'UNKNOWN')
                self.expire_lease()
            finally:
                allow_popen.set()
                (self.target/'finish').touch()
                launch_thread.join(5)
                if stop_thread.ident is not None: stop_thread.join(5)
        self.assertFalse(launch_thread.is_alive())
        self.assertEqual(outcomes[0].state, 'SUCCEEDED')
        self.assertEqual(port.reconcile('op1').state, 'SUCCEEDED')
        self.assertEqual((self.target/'count').read_text().splitlines(), ['op1'])
        self.assertFalse(self.client.snapshot('r').claims)

    def test_F02_different_entrypoints_same_target(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        second = self.make_port()
        self.addCleanup(second.close)
        with self.assertRaises((TargetBusy,EffectRejected)):
            second.prepare(self.op('op2'),self.ctx)
        self.assertEqual(self.port.execute(prepared.prepared_ref).state,'SUCCEEDED')
        self.assertEqual((self.target/'count').read_text().splitlines(),['op1'])

    def test_F06_same_operation_deduplicates_and_unknown_does_not_relaunch(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        original = self.adapter.settle
        lost = [True]
        def lose_reply(op_id, state, refs=()):
            result = original(op_id,state,refs)
            if state == 'SUCCEEDED' and lost.pop(): raise OSError('synthetic lost reply')
            return result
        with patch.object(self.adapter,'settle',side_effect=lose_reply):
            receipt = self.port.execute(prepared.prepared_ref)
        self.assertEqual(receipt.state,'UNKNOWN')
        recovered = self.port.reconcile('op1')
        self.assertEqual(recovered.state,'SUCCEEDED')
        again = self.port.prepare(self.op(),self.ctx)
        self.assertEqual(self.port.execute(again.prepared_ref).state,'SUCCEEDED')
        self.assertEqual((self.target/'count').read_text().splitlines(),['op1'])
        self.assertFalse(self.client.snapshot('r').claims)
        events = self.client.events(0,100)
        self.assertTrue(any(e.event_type=='settle_operation' for e in events))
        self.assertTrue(all(self.client.event_payload(e.payload_ref) for e in events))

    def test_F04_partial_old_epoch_rejected_at_acceptance(self):
        state = self.store.handoff_state('r')
        self.assertEqual(self.store.prepare_reconciled_handoff('r','cp','cnew',expected_epoch=1,
            expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.auth).status,'ok')
        self.auth.allow_successor('cp','cnew',2)
        state = self.store.handoff_state('r')
        self.assertEqual(self.store.activate_reconciled_successor('r','cp',1,'cnew',
            expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.auth).status,'ok')
        with self.assertRaises(EffectRejected):
            self.port.prepare(self.op(),self.ctx)
        self.assertFalse((self.target/'count').exists())

    def test_fence_payload_target_version_and_grant_before_acceptance(self):
        for field,value in [('payload_digest','modified'),('target_ref','target:other'),
                            ('expected_target_version','wrong'),('grant_ref','unbound')]:
            with self.subTest(field=field), self.assertRaises(EffectRejected):
                self.port.prepare(replace(self.op(),**{field:value}),self.ctx)
        self.assertFalse(self.client.snapshot('r').operations)

    def test_grant_revocation_between_acceptance_and_sink(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        self.auth.bind_grant(replace(self.auth.grants['effect-grant'],expires_at=0))
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)
        self.assertFalse((self.target/'count').exists())
        self.assert_claim('op1')

    def test_target_version_change_between_acceptance_and_sink(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        (self.target/'version').write_text('v-other')
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)
        self.assertFalse((self.target/'count').exists())

    def test_F07_live_process_lock_outlives_controller_ttl(self):
        action = self.make_action('wait')
        self.port.close()
        self.port = self.make_port(action)
        self.addCleanup(self.port.close)
        prepared = self.port.prepare(self.op(action=action),self.ctx)
        outcomes = []
        errors = []
        def run():
            try: outcomes.append(self.port.execute(prepared.prepared_ref))
            except BaseException as exc: errors.append(exc)
        thread = threading.Thread(target=run)
        thread.start()
        try:
            self.wait_started()
            from engineering.parallel_control.contracts import HostClockSample
            sample = self.auth.clock()
            # Advance both clocks in the existing boot domain, renewing before expiry.
            with patch.object(self.auth,'clock',return_value=sample) as clock:
                for elapsed in range(20,121,20):
                    clock.return_value = HostClockSample(wall_time=sample.wall_time+elapsed,
                        monotonic_time=sample.monotonic_time+elapsed,boot_id=sample.boot_id)
                    self.assertEqual(self.store.renew_controller_lease('r','c0',1,
                        host_authority=self.auth).status,'ok')
                self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'ok')
                self.assert_claim('op1')
                self.assertEqual(self.port.reconcile('op1').state,'UNKNOWN')
                with self.assertRaises((TargetBusy,EffectRejected)):
                    self.make_port(action).prepare(self.op('op2',action),self.ctx)
                denied = self.dispatch(self.c0,'release_resources',ReleaseResources(owner_ref='op1'))
                self.assertEqual(denied.status,'blocked')
                self.assert_claim('op1')
                with self.assertRaises(TargetBusy):
                    with TargetGuard(self.root/'locks',action.target_ref):
                        pass
                # An expired C0 gets stale, but neither the claim nor physical lock is released.
                clock.return_value = HostClockSample(wall_time=sample.wall_time+181,
                    monotonic_time=sample.monotonic_time+181,boot_id=sample.boot_id)
                denied = self.dispatch(self.c0,'release_resources',ReleaseResources(owner_ref='op1'))
                self.assertEqual(denied.status,'stale')
                self.assert_claim('op1')
                self.assertEqual(self.port.reconcile('op1').state,'UNKNOWN')
                with self.assertRaises(TargetBusy):
                    with TargetGuard(self.root/'locks',action.target_ref):
                        pass
        finally:
            (self.target/'finish').touch()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(outcomes[0].state,'SUCCEEDED')

    def test_accepted_claim_survives_executor_and_control_store_restart(self):
        self.port.prepare(self.op(),self.ctx)
        self.port.close()
        self.service.close()
        self.store.close()
        self.store = Store(self.root/'state',self.auth)
        self.service = ControlService(self.store,self.store.root/'control.sock',self.auth).start()
        self.addCleanup(self.store.close)
        self.addCleanup(self.service.close)
        restarted = self.make_port()
        self.addCleanup(restarted.close)
        self.assert_claim('op1')
        self.assertEqual(restarted.reconcile('op1').state,'UNKNOWN')
        with self.assertRaises(EffectRejected):
            restarted.prepare(self.op('op2'),self.ctx)
        with self.assertRaises(EffectRejected):
            restarted.execute(restarted.prepare(self.op(),self.ctx).prepared_ref)
        self.assertFalse((self.target/'count').exists())
        self.assert_claim('op1')

    def test_preflight_failure_occurs_before_stop_action(self):
        def fail(): raise PermissionError('synthetic service cannot read release')
        action = replace(self.make_action(),preflight=fail)
        self.port.close()
        self.port = self.make_port(action)
        self.addCleanup(self.port.close)
        with self.assertRaises(PermissionError):
            self.port.prepare(self.op(action=action),self.ctx)
        self.assertFalse((self.target/'count').exists())
        self.assertFalse(self.client.snapshot('r').operations)


    def test_F06_unknown_driver_outcome_retains_claim_and_rejects_new_id(self):
        action = replace(self.make_action(),readback=lambda _: None)
        self.port.close()
        self.port = self.make_port(action)
        self.addCleanup(self.port.close)
        prepared = self.port.prepare(self.op(action=action),self.ctx)
        self.assertEqual(self.port.execute(prepared.prepared_ref).state,'UNKNOWN')
        self.assert_claim('op1')
        (self.target/'version').write_text('v1')
        second = self.make_port(action)
        self.addCleanup(second.close)
        with self.assertRaises(EffectRejected):
            second.prepare(self.op('op2',action),self.ctx)
        self.assertEqual(self.port.reconcile('op1').state,'UNKNOWN')
        self.assertEqual((self.target/'count').read_text().splitlines(),['op1'])

    def test_F07_executor_SIGKILL_child_lock_and_same_op_recovery(self):
        # Fork is solely a synthetic crash fixture. Its copied Authority does NOT
        # certify a cross-process fence; normal adapter smoke uses the shared host.
        action = self.make_action('wait')
        self.port.close()
        self.port = self.make_port(action)
        self.addCleanup(self.port.close)
        prepared = self.port.prepare(self.op(action=action),self.ctx)
        owner = multiprocessing.get_context('fork').Process(
            target=self.port.execute,args=(prepared.prepared_ref,))
        owner.start()
        restarted = self.make_port(action)
        self.addCleanup(restarted.close)
        try:
            self.wait_started()
            self.port.close()  # Only parent's handle, not inherited child lock.
            owner.kill()
            owner.join(3)
            self.assertEqual(owner.exitcode,-9)
            probe = TargetGuard(self.root/'locks','target:synthetic')
            self.addCleanup(probe.close)
            with self.assertRaises(TargetBusy):
                probe.acquire()
            self.assertEqual(restarted.reconcile('op1').state,'UNKNOWN')
            self.assert_claim('op1')
            with self.assertRaises(TargetBusy):
                restarted.prepare(self.op('op2',action),self.ctx)
        finally:
            (self.target/'finish').touch()
            if owner.is_alive():
                owner.kill()
                owner.join(3)
        deadline = time.monotonic()+5
        receipt = restarted.reconcile('op1')
        while receipt.state=='UNKNOWN' and time.monotonic()<deadline:
            time.sleep(.02)
            receipt = restarted.reconcile('op1')
        self.assertEqual(receipt.state,'SUCCEEDED')
        self.assertFalse(self.client.snapshot('r').claims)
        self.assertEqual((self.target/'count').read_text().splitlines(),['op1'])

    def test_F04_partial_sink_rejects_retired_issuer(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        # Host sink sees retirement. P1 correctly blocks ordinary handoff with
        # accepted ops; this isolates P3's late-request fence, not P4 activation.
        self.auth.activate('cnew',2)
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)
        self.assertFalse((self.target/'count').exists())
        self.assert_claim('op1')

    def test_F15_F16_real_permission_preflight_before_synthetic_stop(self):
        self.root.chmod(0o755)
        self.target.chmod(0o755)
        (self.target/'version').chmod(0o644)
        config = self.target/'config'
        config.write_text('original')
        nobody = pwd.getpwnam('nobody')
        identity = ServiceIdentity(nobody.pw_uid,(nobody.pw_gid,))
        def rewrite(path):
            staged = path.with_suffix('.replacement')
            fd = os.open(staged,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(fd,'w') as stream:
                stream.write('rewritten')
            os.replace(staged,path)
        for initial_mode in (0o600,0o644):
            with self.subTest(initial_mode=initial_mode):
                config.chmod(initial_mode)
                preflight = ServicePreflight(self.target,config,identity,rewrite)
                action = replace(self.make_action(),preflight=preflight.check)
                port = self.make_port(action)
                self.addCleanup(port.close)
                with self.assertRaises(PermissionError):
                    port.prepare(self.op(action=action),self.ctx)
                self.assertEqual(config.read_text(),'original')
                self.assertFalse((self.target/'count').exists())
                self.assertFalse(self.client.snapshot('r').operations)


    def test_F06_control_socket_loss_after_effect_replays_receipt_only(self):
        normal = self.make_action()
        stop_once = [True]
        def readback(op):
            observed = normal.readback(op)
            if stop_once[0]:
                stop_once[0] = False
                self.service.close()
            return observed
        action = replace(normal,readback=readback)
        self.port.close()
        self.port = self.make_port(action)
        self.addCleanup(self.port.close)
        prepared = self.port.prepare(self.op(action=action),self.ctx)
        self.assertEqual(self.port.execute(prepared.prepared_ref).state,'UNKNOWN')
        self.service = ControlService(self.store,self.store.root/'control.sock',self.auth).start()
        self.addCleanup(self.service.close)
        self.assert_claim('op1')
        self.assertEqual(self.port.reconcile('op1').state,'SUCCEEDED')
        self.assertEqual((self.target/'count').read_text().splitlines(),['op1'])
        self.assertFalse(self.client.snapshot('r').claims)

    def test_named_restart_and_deploy_share_target_exclusion(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        deploy = replace(self.make_action(),name='synthetic-deploy')
        entrypoint = self.make_port(deploy)
        self.addCleanup(entrypoint.close)
        with self.assertRaises(TargetBusy):
            entrypoint.prepare(self.op('op2',deploy),self.ctx)
        self.assertEqual(self.port.execute(prepared.prepared_ref).state,'SUCCEEDED')

    def test_physical_lock_covers_preflight_and_readback(self):
        checked = []
        def locked():
            competing = TargetGuard(self.root/'locks','target:synthetic')
            try:
                with self.assertRaises(TargetBusy): competing.acquire()
            finally:
                competing.close()
            checked.append(True)
        normal = self.make_action()
        def readback(op):
            locked()
            return normal.readback(op)
        action = replace(normal,preflight=locked,readback=readback)
        port = self.make_port(action)
        self.addCleanup(port.close)
        prepared = port.prepare(self.op(action=action),self.ctx)
        self.assertEqual(port.execute(prepared.prepared_ref).state,'SUCCEEDED')
        self.assertEqual(len(checked),3)

    def test_changed_host_action_binding_rejected_at_sink(self):
        prepared = self.port.prepare(self.op(),self.ctx)
        self.port.actions['synthetic-restart'] = replace(self.make_action(),binding_revision='v2')
        with self.assertRaises(EffectRejected):
            self.port.execute(prepared.prepared_ref)
        self.assertFalse((self.target/'count').exists())
        self.assert_claim('op1')

    def test_host_only_argv_and_advisory_mode(self):
        with self.assertRaises(ValueError):
            replace(self.make_action(),argv='echo model shell')
        self.assertEqual(self.auth.enforcement_mode,'ADVISORY')


if __name__ == '__main__':
    unittest.main()
