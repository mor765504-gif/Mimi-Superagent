"""P1 behavioral state/persistence checks. All state lives in private temporary roots."""
import dataclasses
import math
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from engineering.parallel_control.contracts import *
from engineering.parallel_control.authority import *
from engineering.parallel_control.store import Store

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='p1-state-',dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.repo=self.root/'repo'; self.repo.mkdir()
        self.authority=Authority(repos=(RepoBinding(repo_id='r',root=self.repo,resources=(ResourceClaim(resource_id='svc',mode='exclusive',scope='host/test'),)),), principals=(PrincipalBinding(principal_ref='c0',role='C0',repo_id='r'),PrincipalBinding(principal_ref='next',role='C0',repo_id='r'),PrincipalBinding(principal_ref='worker',role='WORKER',repo_id='r',grant_ref='wg'),PrincipalBinding(principal_ref='reviewer',role='LUNA',repo_id='r',grant_ref='rg')),
            grants=(Grant(grant_ref='wg',principal_ref='worker',repo_id='r',actions=('transition',),task_ids=('t',)),Grant(grant_ref='rg',principal_ref='reviewer',repo_id='r',actions=('record_evidence',)),Grant(grant_ref='og',principal_ref='c0',repo_id='r',actions=('accept_operation','settle_operation'),resource_ids=('svc',),operation_ids=('op',))),
            acceptance_gates=(AcceptanceGate(acceptance_ref='gate',candidate_sha='candidate',target_sha='target',environment_ref='env',dependency_digest='dep',fixture_digest='fixture',assertion_digest='assert',command_ref='cmd',trusted_producers=('reviewer',)),),**getattr(self,'authority_options',{'clock':FakeHostClock()}))
        self.ctx=self.authority.bootstrap('c0')
        self.store=Store(self.root/'state',self.authority)
        self.addCleanup(lambda:self.store.close())
        self.n=0
    def request(self,action,payload,ctx=None,request_id=None,revision=None):
        self.n+=1
        return self.store.dispatch(ControlRequest(request_id=request_id or f'req{self.n}',expected_revision=self.store.snapshot('r').revision if revision is None else revision,action=action,payload=payload),ctx or self.ctx)
    def task(self,tid='t',write=('src',),**kw):
        return TaskSpec(task_id=tid,repo_id='r',goal='g',acceptance_refs=('gate',),base_sha='candidate',write_set=write,**kw)
    def register(self,task=None):
        task=task or self.task()
        self.assertEqual(self.request('register_task',RegisterTask(task=task)).status,'ok')
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id=task.task_id,state='READY')).status,'ok')
    def claim(self,tid='t'):
        result=self.request('claim',ClaimTask(task_id=tid,runner_ref='worker'))
        self.assertEqual(result.status,'ok',result.reason)
        return result.data['attempt_id']
    def op(self):
        return Operation(op_id='op',kind='deploy',target_ref='svc',payload_digest='digest',expected_target_version='v1',grant_ref='og',executor_ref='worker')
    def test_atomic_claim(self):
        self.register(); self.claim()
        result=self.request('claim',ClaimTask(task_id='t',runner_ref='worker'))
        self.assertEqual(result.status,'blocked')
        view=self.store.snapshot('r')
        self.assertEqual(len(view.attempts),1); self.assertEqual(len(view.claims),1)
    def test_replay_binding_and_stale(self):
        spec=self.task()
        req=ControlRequest(request_id='once',expected_revision=0,action='register_task',payload=RegisterTask(task=spec))
        first=self.store.dispatch(req,self.ctx)
        self.assertEqual(first.revision,1)
        self.assertEqual(self.store.dispatch(req,self.ctx),first)
        different=dataclasses.replace(req,payload=RegisterTask(task=self.task('other')))
        self.assertEqual(self.store.dispatch(different,self.ctx).status,'denied')
        self.assertEqual(self.store.dispatch(req,self.authority.issue_context('reviewer')).status,'denied')
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=3),revision=0).status,'stale')
        self.assertEqual(len(self.store.events(0,100)),1)
    def test_event_transaction(self):
        # The event row is part of the mutation's transaction, including replay and revision.
        with patch.object(self.store,'_append_event',side_effect=sqlite3.IntegrityError('injected event failure')):
            result=self.request('register_task',RegisterTask(task=self.task()),request_id='retry')
        self.assertEqual(result.status,'failed')
        self.assertEqual(self.store.snapshot('r').revision,0)
        self.assertEqual(self.store.snapshot('r').tasks,())
        self.assertEqual(self.request('register_task',RegisterTask(task=self.task()),request_id='retry').status,'ok')
    def test_restart_and_single_writer(self):
        self.register(); aid=self.claim()
        accepted=self.request('accept_operation',AcceptOperation(operation=self.op()))
        self.assertEqual(accepted.status,'ok')
        before=self.store.snapshot('r'); events=self.store.events(0,100)
        with self.assertRaises(RuntimeError): Store(self.root/'state',self.authority)
        self.store.close(); self.store=Store(self.root/'state',self.authority)
        self.assertEqual(self.store.snapshot('r'),before); self.assertEqual(self.store.events(0,100),events)
        self.assertEqual(before.operations[0].state,'ACCEPTED')
        self.assertEqual({c.owner_ref for c in before.claims},{aid,'op'})
        self.assertEqual((self.root/'state').stat().st_mode & 0o777,0o700)
        self.assertEqual((self.root/'state'/'state.sqlite3').stat().st_mode & 0o777,0o600)
    def test_corruption_not_cleared(self):
        self.store.close(); path=self.root/'state'/'state.sqlite3'
        path.write_bytes(b'corrupt-state')
        with self.assertRaises((sqlite3.DatabaseError,RuntimeError)): Store(self.root/'state',self.authority)
        self.assertEqual(path.read_bytes(),b'corrupt-state')
    def test_cancel_unknown_retains_claims(self):
        self.register(); aid=self.claim()
        for state in ('STARTING','RUNNING','CANCEL_REQUESTED','UNKNOWN'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
            self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=aid)).status,'blocked')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='CANCELLED')).status,'denied')
        self.assertEqual(len(self.store.snapshot('r').claims),1)
    def test_unknown_operation_no_reuse(self):
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=self.op())).status,'ok')
        self.assertEqual(self.request('settle_operation',SettleOperation(op_id='op',state='UNKNOWN')).status,'ok')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref='op')).status,'blocked')
        self.assertEqual(self.request('accept_operation',AcceptOperation(operation=dataclasses.replace(self.op(),payload_digest='new'))).status,'denied')
        self.assertEqual(self.request('settle_operation',SettleOperation(op_id='op',state='SUCCEEDED')).status,'denied')
        worker=self.authority.issue_context('worker')
        self.assertEqual(self.request('settle_operation',SettleOperation(op_id='op',state='SUCCEEDED',result_refs=('exit-readback',)),ctx=worker).status,'denied')
    def evidence(self,**kw):
        defaults=dict(evidence_id='e',producer='reviewer',candidate_sha='candidate',target_sha='target',environment_ref='env',dependency_digest='dep',fixture_digest='fixture',assertion_digest='assert',command_ref='cmd',observed_at=time.time(),outcome='PASS',output_refs=('output',),valid_until=time.time()+60)
        defaults.update(kw); return EvidenceRecord(**defaults)
    def test_acceptance_requires_host_gate(self):
        self.register(); aid=self.claim()
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='t',state='REVIEW_READY')).status,'denied')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=self.authority.issue_context('worker')).status,'ok')
        self.authority.confirm_exit(aid,'host-exit')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-exit',)),ctx=self.authority.issue_context('worker')).status,'ok')
        for state in ('REVIEW_READY','INTEGRATION_READY'):
            self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='t',state=state)).status,'ok')
        accepted=Transition(entity_kind='task',entity_id='t',state='ACCEPTED',evidence_refs=('e',))
        self.assertEqual(self.request('transition',accepted).status,'blocked')
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence()),ctx=self.authority.issue_context('reviewer')).status,'ok')
        self.assertEqual(self.request('transition',accepted).status,'ok')
    def test_partial_expired_wrong_evidence(self):
        for kw in ({'outcome':'PARTIAL'},{'valid_until':time.time()-1},{'assertion_digest':'tampered'}):
            with self.subTest(kw=kw):
                spec=self.task('t'+str(self.n),write=())
                self.register(spec); aid=self.claim(spec.task_id)
                for state in ('STARTING','RUNNING'):
                    self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
                self.authority.confirm_exit(aid,'host-exit-'+aid)
                self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-exit-'+aid,))).status,'ok')
                for state in ('REVIEW_READY','INTEGRATION_READY'):
                    self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id=spec.task_id,state=state)).status,'ok')
                eid='e'+str(self.n)
                self.request('record_evidence',RecordEvidence(evidence=self.evidence(evidence_id=eid,**kw)),ctx=self.authority.issue_context('reviewer'))
                self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id=spec.task_id,state='ACCEPTED',evidence_refs=(eid,))).status,'blocked')
    def test_terminal_requires_matching_host_proof(self):
        self.register(); aid=self.claim()
        worker=self.authority.issue_context('worker')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=worker).status,'ok')
        before=self.store.snapshot('r'); events=self.store.events(0,100)
        for state in ('EXITED','FAILED'):
            for refs in ((),('model-claimed-exit',)):
                with self.subTest(state=state,refs=refs):
                    reply=self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state,result_refs=refs),ctx=worker)
                    self.assertEqual(reply.status,'denied')
                    self.assertEqual(self.store.snapshot('r'),before)
                    self.assertEqual(self.store.events(0,100),events)
        self.authority.confirm_exit(aid,'host-receipt')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('wrong-receipt',)),ctx=worker).status,'denied')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-receipt',)),ctx=worker).status,'ok')
        # Durable host proof remains usable after the ephemeral registrar is gone.
        self.store.close(); self.authority._exits.clear()
        self.store=Store(self.root/'state',self.authority)
        self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id='t',state='REVIEW_READY')).status,'ok')
        self.assertEqual(self.request('release_resources',ReleaseResources(owner_ref=aid)).status,'ok')

    def test_legacy_unproven_exit_cannot_advance_acceptance(self):
        self.register(); aid=self.claim()
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence()),ctx=self.authority.issue_context('reviewer')).status,'ok')
        # Seed the exact persisted state the previous RC allowed, then reopen it.
        attempt=self.store.snapshot('r').attempts[0]
        self.store._put('attempts','attempt_id',aid,'r',dataclasses.replace(attempt,state='EXITED',result_refs=('model-claimed-exit',)))
        self.store.close(); self.store=Store(self.root/'state',self.authority)
        for current,next_state in (('RUNNING','REVIEW_READY'),('REVIEW_READY','INTEGRATION_READY'),('INTEGRATION_READY','ACCEPTED')):
            with self.subTest(next_state=next_state):
                task=self.store.snapshot('r').tasks[0]
                self.store._put('tasks','task_id','t','r',dataclasses.replace(task,state=current))
                reply=self.request('transition',Transition(entity_kind='task',entity_id='t',state=next_state,evidence_refs=('e',)))
                self.assertEqual(reply.status,'blocked')
                self.assertEqual(self.store.snapshot('r').tasks[0].state,current)

    def test_nonfirst_corrupt_event_prevents_restart_without_repair(self):
        self.register()
        self.store.close(); path=self.root/'state'/'state.sqlite3'
        with sqlite3.connect(path) as db:
            original=json.loads(db.execute('SELECT body FROM events WHERE seq=2').fetchone()[0])
        for corrupt in ('{invalid-json',json.dumps({'seq':2}),json.dumps(dict(original,seq=999))):
            with self.subTest(corrupt=corrupt):
                with sqlite3.connect(path) as db:
                    db.execute('UPDATE events SET body=? WHERE seq=2',(corrupt,))
                before=path.read_bytes()
                reopened=None
                try:
                    with self.assertRaises(RuntimeError):
                        reopened=Store(self.root/'state',self.authority)
                finally:
                    if reopened is not None: reopened.close()
                self.assertEqual(path.read_bytes(),before,'startup must preserve corrupt evidence and state')

    def test_equivalent_gate_aliases_reuse_exact_evidence(self):
        gate=self.authority.gates['gate']
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence()),ctx=self.authority.issue_context('reviewer')).status,'ok')
        for index,changes in enumerate(({}, {'assertion_digest':'different-assertion'}, {'trusted_producers':('another-reviewer',)})):
            with self.subTest(changes=changes):
                self.authority.gates['alias']=dataclasses.replace(gate,acceptance_ref='alias',**changes)
                spec=dataclasses.replace(self.task('alias-task-'+str(index),write=()),acceptance_refs=('gate','alias'))
                self.register(spec); aid=self.claim(spec.task_id)
                for state in ('STARTING','RUNNING'):
                    self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
                self.authority.confirm_exit(aid,'host-exit-'+aid)
                self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-exit-'+aid,))).status,'ok')
                for state in ('REVIEW_READY','INTEGRATION_READY'):
                    self.assertEqual(self.request('transition',Transition(entity_kind='task',entity_id=spec.task_id,state=state)).status,'ok')
                result=self.request('transition',Transition(entity_kind='task',entity_id=spec.task_id,state='ACCEPTED',evidence_refs=('e',)))
                self.assertEqual(result.status,'blocked' if changes else 'ok')

    def test_dependency_and_capacity(self):
        self.register(self.task('dependent',write=(),dependencies=('missing',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='dependent',runner_ref='worker')).status,'blocked')
        self.request('set_capacity',SetCapacity(workers=1))
        self.register(); self.claim()
        self.register(self.task('other',write=('other',)))
        self.assertEqual(self.request('claim',ClaimTask(task_id='other',runner_ref='worker')).status,'blocked')
    def test_ordinary_capacity_preserves_integration_slot(self):
        for index in range(3):
            tid=f'ordinary-{index}'
            self.register(self.task(tid,write=(tid,),lane='ordinary'))
            aid=self.claim(tid)
            for state in ('STARTING','RUNNING'):
                self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
        self.register(self.task('i0',write=('integration',),lane='integration'))
        result=self.request('claim',ClaimTask(task_id='i0',runner_ref='worker'))
        self.assertEqual(result.status,'ok','three ordinary workers must leave the I0 slot available')
        self.assertEqual(len(self.store.snapshot('r').attempts),4)
        self.register(self.task('ordinary-overflow',write=('overflow',),lane='ordinary'))
        self.assertEqual(self.request('claim',ClaimTask(task_id='ordinary-overflow',runner_ref='worker')).status,'blocked')

    def test_integration_lane_has_independent_single_slot(self):
        self.register(self.task('i0-a',write=('integration-a',),lane='integration'))
        aid=self.claim('i0-a')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
        self.register(self.task('i0-b',write=('integration-b',),lane='integration'))
        result=self.request('claim',ClaimTask(task_id='i0-b',runner_ref='worker'))
        self.assertEqual(result.status,'blocked','free ordinary slots must not allow a second integration attempt')
        self.assertEqual(len(self.store.snapshot('r').attempts),1)
        self.assertEqual(len(self.store.snapshot('r').claims),1)

    def test_handoff_preserves_attempt_and_channel_epoch(self):
        self.register(); aid=self.claim()
        token=self.authority.bind_channel('c0'); old=self.authority.resolve_channel(token)
        worker=self.authority.issue_context('worker')
        self.assertEqual(self.request('prepare_handoff',PrepareHandoff(checkpoint_id='cp',new_principal='next')).status,'ok')
        payload=ActivateSuccessor(checkpoint_id='cp',expected_epoch=1,new_principal='next')
        self.assertEqual(self.request('activate_successor',payload).status,'denied')
        state=self.store.handoff_state('r')
        args=dict(expected_revision=state.view.revision,through_seq=state.through_seq,host_authority=self.authority)
        self.assertEqual(self.store.activate_reconciled_successor('r','cp',1,'next',**args).status,'blocked')
        self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.store.activate_reconciled_successor('r','cp',1,'next',**args).status,'ok')
        self.assertEqual(self.authority.resolve_channel(token).controller_epoch,1)
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2),ctx=old).status,'stale')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='STARTING'),ctx=worker).status,'ok')
        new=self.authority.issue_context('next')
        self.assertEqual(new.controller_epoch,2)
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2),ctx=new).status,'ok')
    def test_contract_immutability_and_alias(self):
        from engineering.parallel_control.probe import RuntimeCapabilities as Original
        self.assertIs(RuntimeCapabilities,Original)
        result=ControlResult(status='ok',revision=0,data={'nested':[{'x':1}]})
        with self.assertRaises(TypeError): result.data['nested'][0]['x']=2
        with self.assertRaises(ValueError): from_wire(HostContext,dict(principal_ref='c0',role='C0',controller_epoch=1,grant_ref=None,repo_id='r'))
        for path in ('../escape','/absolute','foo/../bar'):
            with self.assertRaises(ValueError): self.task(write=(path,))

if __name__=='__main__': unittest.main()

class SocketTests(StoreTests):
    def setUp(self):
        super().setUp()
        from engineering.parallel_control.service import ControlService,ControlClient
        self.service=ControlService(self.store,self.root/'state'/'control.sock',self.authority).start()
        self.addCleanup(self.service.close)
        self.token=self.authority.bind_channel('c0')
        self.client=ControlClient(self.service.socket_path,self.token)
    def test_two_client_process_smoke(self):
        import subprocess,sys
        # Two separate processes synchronize on a private gate, then compete over a real socket.
        self.register()
        revision=self.client.snapshot('r').revision
        code=r'''
import sys,time,json,os
from pathlib import Path
from engineering.parallel_control.contracts import ControlRequest,ClaimTask,to_wire
from engineering.parallel_control.service import ControlClient
socket_path,token,revision,root,ident=sys.argv[1:]
root=Path(root); deadline=time.monotonic()+5
(root/('ready-'+ident)).write_text('ready')
while not (root/'go').exists():
    if time.monotonic()>deadline: raise RuntimeError('gate timeout')
    time.sleep(0.01)
client=ControlClient(Path(socket_path),token)
result=client.dispatch(ControlRequest(request_id='client-'+ident,expected_revision=int(revision),action='claim',payload=ClaimTask(task_id='t',runner_ref='worker')))
print(json.dumps(to_wire(result)),flush=True)
'''
        children=[]; streams=[]
        try:
            for ident in ('a','b'):
                path=self.root/(ident+'.log')
                descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                output=os.fdopen(descriptor,'w'); streams.append(output)
                token=self.authority.bind_channel('c0')
                children.append(subprocess.Popen([sys.executable,'-c',code,str(self.service.socket_path),token,str(revision),str(self.root),ident],stdin=subprocess.DEVNULL,stdout=output,stderr=output,env={'PATH':os.defpath,'PYTHONPATH':str(Path.cwd()),'PYTHONDONTWRITEBYTECODE':'1'},cwd=Path.cwd()))
            deadline=time.monotonic()+5
            while not all((self.root/('ready-'+i)).exists() for i in ('a','b')):
                self.assertLess(time.monotonic(),deadline,'client startup timeout'); time.sleep(0.01)
            (self.root/'go').write_text('go')
            for child in children: self.assertEqual(child.wait(timeout=5),0)
        finally:
            for child in children:
                if child.poll() is None: child.kill(); child.wait()
            for stream in streams: stream.close()
        replies=[json.loads((self.root/(i+'.log')).read_text()) for i in ('a','b')]
        self.assertEqual(sum(r['status']=='ok' for r in replies),1)
        self.assertEqual(sum(r['status'] in ('stale','blocked') for r in replies),1)
        view=self.client.snapshot('r')
        self.assertEqual(len(view.attempts),1); self.assertEqual(len(view.claims),1)
        claim_events=[e for e in self.client.events(0,100) if e.event_type=='claim']
        self.assertEqual(len(claim_events),1)
        self.assertEqual(self.client.event_payload(claim_events[0].payload_ref)['payload']['task_id'],'t')
        self.assertEqual(self.service.socket_path.stat().st_mode & 0o777,0o600)
        winner=next(r for r in replies if r['status']=='ok')
        ident=next(i for i,r in zip(('a','b'),replies) if r is winner)
        req=ControlRequest(request_id='client-'+ident,expected_revision=revision,action='claim',payload=ClaimTask(task_id='t',runner_ref='worker'))
        replay=self.client.dispatch(req)
        self.assertEqual(to_wire(replay),winner)
    def test_socket_payload_cannot_supply_host_context(self):
        import socket
        from engineering.parallel_control.service import ControlClient
        luna=ControlClient(self.service.socket_path,self.authority.bind_channel('reviewer'))
        req=ControlRequest(request_id='role-forgery',expected_revision=0,action='claim',payload=ClaimTask(task_id='t',runner_ref='worker'))
        self.assertEqual(luna.dispatch(req).status,'denied')
        frame={'protocol':PROTOCOL,'token':self.authority.bind_channel('reviewer'),'method':'dispatch','params':{'request':to_wire(req),'ctx':{'role':'C0','controller_epoch':1}}}
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.connect(str(self.service.socket_path));conn.sendall(json.dumps(frame).encode()+b'\n')
            body=json.loads(conn.makefile('rb').readline())
        self.assertEqual(body['error'],'denied')
        self.assertEqual(luna.snapshot('r').tasks,())
        with self.assertRaises(PermissionError): ControlClient(self.service.socket_path,'fake-token').snapshot('r')
    def test_socket_forged_terminal_rejected_host_publication_allowed(self):
        from engineering.parallel_control.service import ControlClient
        self.register(); aid=self.claim()
        worker=ControlClient(self.service.socket_path,self.authority.bind_channel('worker'))
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state)).status,'ok')
        self.assertEqual(self.request('record_evidence',RecordEvidence(evidence=self.evidence()),ctx=self.authority.issue_context('reviewer')).status,'ok')
        before=self.client.snapshot('r')
        for index,refs in enumerate(((),('model-claimed-exit',))):
            req=ControlRequest(request_id='forged-terminal-'+str(index),expected_revision=before.revision,action='transition',payload=Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=refs))
            self.assertEqual(worker.dispatch(req).status,'denied')
            self.assertEqual(self.client.snapshot('r'),before)
        for state in ('REVIEW_READY','INTEGRATION_READY','ACCEPTED'):
            req=ControlRequest(request_id='forged-task-'+state,expected_revision=before.revision,action='transition',payload=Transition(entity_kind='task',entity_id='t',state=state,evidence_refs=('e',)))
            self.assertNotEqual(self.client.dispatch(req).status,'ok')
        self.authority.confirm_exit(aid,'host-exit')
        req=ControlRequest(request_id='verified-terminal',expected_revision=before.revision,action='transition',payload=Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-exit',)))
        self.assertEqual(worker.dispatch(req).status,'ok')
        for state in ('REVIEW_READY','INTEGRATION_READY','ACCEPTED'):
            req=ControlRequest(request_id='verified-task-'+state,expected_revision=self.client.snapshot('r').revision,action='transition',payload=Transition(entity_kind='task',entity_id='t',state=state,evidence_refs=('e',)))
            self.assertEqual(self.client.dispatch(req).status,'ok')

    def test_socket_read_projection_and_unknown_methods(self):
        self.register(self.task(decision_refs=('existing-region-decision',)))
        view=self.client.snapshot('r')
        self.assertEqual(view.decisions,('existing-region-decision',))
        refs=self.client.events(0,100)
        self.assertIsNone(refs[0].occurred_at)
        with self.assertRaises(TypeError): self.client.event_payload(refs[0].payload_ref)['payload']['task']['goal']='forged'
        with self.assertRaises(PermissionError): self.client._call('execute_sql',{'sql':'DELETE FROM tasks'})
        with self.assertRaises(PermissionError): self.client.snapshot('other-repo')
        with self.assertRaises(PermissionError): self.client.event_payload('missing')
    def test_socket_handoff_named_reads_do_not_grant_host_capability(self):
        from engineering.parallel_control.service import ControlClient
        self.register()
        self.assertEqual(self.request('prepare_handoff',PrepareHandoff(checkpoint_id='cp',new_principal='next')).status,'ok')
        reader=ControlClient(self.service.socket_path,self.authority.bind_channel('reviewer'))
        self.assertEqual(reader.checkpoint('cp'),self.store.checkpoint('cp','r'))
        self.assertEqual(reader.handoff_state('r'),self.store.handoff_state('r'))
        self.assertEqual(reader.lease('r'),self.store.lease('r'))
        self.assertEqual(reader.check_controller_lease('r','c0',1).status,'ok')
        with self.assertRaises(PermissionError): reader.handoff_state('other')
        with self.assertRaises(PermissionError): reader.lease('other')
        with self.assertRaises(PermissionError): reader.check_controller_lease('other','c0',1)
        with self.assertRaises(PermissionError): reader._call('checkpoint',{'checkpoint_id':'cp','repo_id':'other'})
        for method in ('renew_controller_lease','stop_controller_writes','prepare_reconciled_handoff','activate_reconciled_successor'):
            with self.assertRaises(PermissionError): reader._call(method,{})
        self.assertEqual(self.authority.resolve_channel(reader._token).controller_epoch,None)

for _name in dir(StoreTests):
    if _name.startswith('test_'): setattr(SocketTests,_name,None)


class FakeHostClock:
    def __init__(self): self.wall=1000.; self.mono=100.; self.boot='boot-A'
    def __call__(self): return HostClockSample(wall_time=self.wall,monotonic_time=self.mono,boot_id=self.boot)
    def advance(self,seconds): self.wall+=seconds; self.mono+=seconds

class LeaseTests(StoreTests):
    def setUp(self):
        self.clock=FakeHostClock()
        self.authority_options={'clock':self.clock}
        super().setUp()
    def host_prepare(self,checkpoint_id='cp'):
        view=self.store.handoff_state('r')
        return self.store.prepare_reconciled_handoff('r',checkpoint_id,'next',expected_epoch=view.view.controller_epoch,expected_revision=view.view.revision,through_seq=view.through_seq,host_authority=self.authority)
    def host_activate(self,checkpoint_id='cp',**kw):
        view=self.store.handoff_state('r')
        args=dict(expected_revision=view.view.revision,through_seq=view.through_seq,host_authority=self.authority)
        args.update(kw)
        return self.store.activate_reconciled_successor('r',checkpoint_id,1,'next',**args)
    def test_direct_lease_accepts_clock_roundoff(self):
        issued=4.1
        self.assertNotEqual((issued+60.)-issued,60.)
        for wall,mono in ((1000.,issued),(issued,100.),(issued,issued)):
            with self.subTest(wall=wall,mono=mono):
                try:
                    lease=Lease(repo_id='r',principal_ref='c0',controller_epoch=1,
                        issued_at=wall,expires_at=wall+60.,issued_monotonic=mono,
                        expires_monotonic=mono+60.,boot_id='boot-A')
                except ValueError as exc:
                    self.fail(f'valid 60-second lease rejected for clock roundoff: {exc}')
                self.assertEqual((lease.ttl_seconds,lease.renew_after_seconds),(60.,20.))
                self.assertEqual(from_wire(Lease,to_wire(lease)),lease)
    def test_store_lease_roundoff_issuance_renewal_restart_and_expiry(self):
        self.clock.wall=self.clock.mono=4.1
        self.assertNotEqual((self.clock.mono+60.)-self.clock.mono,60.)
        self.store.close()
        try:
            self.store=Store(self.root/'fractional-state',self.authority)
        except ValueError as exc:
            self.fail(f'normal lease issuance rejected for clock roundoff: {exc}')
        initial=self.store.lease('r')
        self.assertEqual((initial.issued_at,initial.issued_monotonic),(4.1,4.1))
        self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'ok')
        self.clock.advance(20.)
        renewed=self.store.renew_controller_lease('r','c0',1,host_authority=self.authority)
        self.assertEqual(renewed.status,'ok',renewed.reason)
        lease=from_wire(Lease,to_wire(renewed.data['lease']))
        self.assertEqual((lease.ttl_seconds,lease.renew_after_seconds),(60.,20.))
        self.assertEqual(lease.expires_monotonic,self.clock.mono+60.)
        self.store.close(); self.store=Store(self.root/'fractional-state',self.authority)
        self.assertEqual(self.store.lease('r'),lease)
        self.clock.mono=math.nextafter(lease.expires_monotonic,-math.inf)
        self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'ok')
        self.clock.mono=lease.expires_monotonic
        self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'stale')
        self.assertEqual(self.store.renew_controller_lease('r','c0',1,host_authority=self.authority).status,'stale')
    def test_lease_roundoff_tolerance_keeps_fixed_timing_contract(self):
        lease=self.store.lease('r')
        for changes in ({'expires_at':lease.expires_at+1e-5},
                {'expires_monotonic':lease.expires_monotonic+1e-5},
                {'ttl_seconds':60.+1e-7},{'renew_after_seconds':20.+1e-7}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError): dataclasses.replace(lease,**changes)
    def test_initial_lease_and_renewal_preserve_deadline_on_restart(self):
        lease=self.store.lease('r')
        self.assertIsInstance(lease,Lease)
        self.assertEqual((lease.ttl_seconds,lease.renew_after_seconds),(60,20))
        self.clock.advance(20)
        result=self.store.renew_controller_lease('r','c0',1,host_authority=self.authority)
        self.assertEqual(result.status,'ok')
        renewed=from_wire(Lease,to_wire(result.data['lease']))
        self.assertEqual(renewed.expires_at,1080.)
        self.store.close(); self.clock.advance(5); self.store=Store(self.root/'state',self.authority)
        self.assertEqual(self.store.lease('r'),renewed)
        self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'ok')
    def test_expired_controller_denied_worker_and_claims_survive(self):
        self.register(); aid=self.claim()
        worker=self.authority.issue_context('worker')
        self.clock.advance(60)
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2)).status,'stale')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='CANCEL_REQUESTED')).status,'stale')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='STARTING'),ctx=worker).status,'ok')
        self.assertEqual(len(self.store.snapshot('r').claims),1)
        self.assertEqual(self.store.renew_controller_lease('r','c0',1,host_authority=self.authority).status,'stale')
    def test_stop_gate_does_not_invalidate_worker_results(self):
        self.register(); aid=self.claim()
        self.assertEqual(self.store.stop_controller_writes('r','c0',1,host_authority=self.authority).status,'ok')
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2)).status,'blocked')
        self.assertFalse(self.store.handoff_state('r').new_writes_allowed)
        worker=self.authority.issue_context('worker')
        for state in ('STARTING','RUNNING'):
            self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state=state),ctx=worker).status,'ok')
        self.authority.confirm_exit(aid,'host-exit')
        self.assertEqual(self.request('transition',Transition(entity_kind='attempt',entity_id=aid,state='EXITED',result_refs=('host-exit',)),ctx=worker).status,'ok')
    def test_host_identity_not_caller_role(self):
        for fake in (object(),self.ctx,{'role':'C0'}):
            with self.subTest(fake=type(fake).__name__):
                result=self.store.renew_controller_lease('r','c0',1,host_authority=fake)
                self.assertEqual(result.status,'denied')
                self.assertEqual(self.store.stop_controller_writes('r','c0',1,host_authority=fake).status,'denied')
                self.assertEqual(self.host_activate(host_authority=fake).status,'denied')
    def test_old_wire_activation_denied_even_after_host_sink_ack(self):
        self.assertEqual(self.request('prepare_handoff',PrepareHandoff(checkpoint_id='cp',new_principal='next')).status,'ok')
        self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.request('activate_successor',ActivateSuccessor(checkpoint_id='cp',expected_epoch=1,new_principal='next')).status,'denied')
    def test_clock_invalidity_is_durable_and_recorded_once(self):
        for name,value in (('wall',1060.),('mono',160.),('boot','boot-B')):
            with self.subTest(clock=name):
                self.clock.wall=1000.; self.clock.mono=100.; self.clock.boot='boot-A'
                # Each isolated state starts with an explicit bootstrap lease.
                other=Store(self.root/('state-'+name),self.authority)
                try:
                    setattr(self.clock,name,value)
                    self.assertEqual(other.check_controller_lease('r','c0',1).status,'stale')
                    self.assertIsNotNone(other.lease('r').invalid_reason)
                    events=other.events(0,100)
                    self.assertEqual([e.event_type for e in events],['controller_lease_invalidated'])
                    self.clock.wall=1000.; self.clock.mono=100.; self.clock.boot='boot-A'
                    self.assertEqual(other.renew_controller_lease('r','c0',1,host_authority=self.authority).status,'stale')
                    self.assertEqual(other.events(0,100),events)
                    other.close(); other=Store(self.root/('state-'+name),self.authority)
                    self.assertEqual(other.check_controller_lease('r','c0',1).status,'stale')
                finally: other.close()
    def test_backward_clock_and_expired_replay_are_rejected(self):
        self.register()
        req=ControlRequest(request_id='capacity-once',expected_revision=self.store.snapshot('r').revision,action='set_capacity',payload=SetCapacity(workers=2))
        self.assertEqual(self.store.dispatch(req,self.ctx).status,'ok')
        self.clock.advance(30)
        self.assertEqual(self.store.check_controller_lease('r','c0',1).status,'ok')
        self.clock.mono-=1
        self.assertEqual(self.store.dispatch(req,self.ctx).status,'stale')
        self.assertIn('backward',self.store.lease('r').invalid_reason)
        self.clock.advance(31)
        self.assertEqual(self.store.renew_controller_lease('r','c0',1,host_authority=self.authority).status,'stale')
    def test_stop_gate_is_checked_before_replay_and_survives_restart(self):
        req=ControlRequest(request_id='capacity-once',expected_revision=0,action='set_capacity',payload=SetCapacity(workers=2))
        self.assertEqual(self.store.dispatch(req,self.ctx).status,'ok')
        self.store.stop_controller_writes('r','c0',1,host_authority=self.authority)
        self.store.close(); self.store=Store(self.root/'state',self.authority)
        self.assertEqual(self.store.dispatch(req,self.ctx).status,'blocked')
        self.clock.advance(20)
        self.assertEqual(self.store.renew_controller_lease('r','c0',1,host_authority=self.authority).status,'ok')
        self.assertFalse(self.store.handoff_state('r').new_writes_allowed)
    def test_migration_preserves_state_and_requires_recovery(self):
        self.register(); aid=self.claim(); before=self.store.snapshot('r'); events=self.store.events(0,100)
        self.store.close()
        # Reconstruct the exact v1 table shapes while retaining all existing task/event rows.
        with sqlite3.connect(self.root/'state'/'state.sqlite3') as db:
            db.execute('DROP TABLE controller_leases')
            db.execute('ALTER TABLE metadata DROP COLUMN new_writes_stopped')
            db.execute('PRAGMA user_version=1')
        self.store=Store(self.root/'state',self.authority)
        self.assertEqual(self.store.snapshot('r'),before)
        self.assertEqual(self.store.events(0,100),events)
        self.assertIsNone(self.store.lease('r'))
        self.assertEqual(self.request('set_capacity',SetCapacity(workers=2)).status,'stale')
        self.assertEqual(self.host_prepare().status,'ok')
        self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.host_activate().status,'ok')
        self.assertEqual(self.store.lease('r').controller_epoch,2)
        self.assertEqual(self.store.snapshot('r').attempts[0].attempt_id,aid)
    def test_activation_rolls_back_epoch_checkpoint_and_lease_on_event_failure(self):
        self.host_prepare(); self.authority.allow_successor('cp','next',2)
        before=self.store.handoff_state('r')
        with patch.object(self.store,'_host_event',side_effect=sqlite3.IntegrityError('injected event failure')):
            self.assertEqual(self.host_activate().status,'failed')
        self.assertEqual(self.store.handoff_state('r'),before)
        self.assertEqual(self.authority._bootstrap,('c0',1))
        self.assertEqual(self.host_activate().status,'ok')
    def test_host_handoff_binding_and_stale_revision(self):
        state=self.store.handoff_state('r')
        self.assertEqual(self.host_prepare().status,'ok')
        self.authority.allow_successor('cp','next',2)
        self.assertEqual(self.host_activate(expected_revision=state.view.revision).status,'stale')
        self.assertEqual(self.store.prepare_reconciled_handoff('r','cp','c0',expected_epoch=1,
            expected_revision=self.store.snapshot('r').revision,through_seq=self.store.handoff_state('r').through_seq,host_authority=self.authority).status,'denied')
        with self.assertRaises(ValueError): self.store.checkpoint('cp','other')
        with self.assertRaises(ValueError): self.store.lease('other')
        self.assertEqual(self.store.stop_controller_writes('other','c0',1,host_authority=self.authority).status,'denied')

for _name in dir(StoreTests):
    if _name.startswith('test_'): setattr(LeaseTests,_name,None)
