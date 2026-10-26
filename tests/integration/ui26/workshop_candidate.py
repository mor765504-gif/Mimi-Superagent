"""Trusted isolated U17–21 factory. All Git/process effects stay in fresh /tmp.

No project Git, external runner, network target or fabricated CandidateRun.
Checks execute against the real Integration combined worktree. Host commands,
plans and grants below are fixed Python configuration, never browser inputs.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid


class WorkshopCandidate:
    def __init__(self, state, *, principal, repo_id='isolated', prepare=False):
        from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding, Grant, AcceptanceGate
        from engineering.parallel_control.contracts import ResourceClaim, ImpactSpec, CheckSpec
        from engineering.parallel_control.integration import Integration
        from engineering.parallel_control.runners import RunnerBinding
        from engineering.parallel_control.supervisor import Supervisor
        from engineering.parallel_control.ui26_workshop_hold import WorkshopStore, WorkshopControlClient
        from engineering.parallel_control.ui26_host import UI26ControlService
        from engineering.parallel_control.ui26_workshop_redo import WorkshopRedo
        from engineering.parallel_control.ui26_workshop_accept import WorkshopAcceptance, CandidatePlan
        from engineering.parallel_control.ui26_workshop_deliver import DeliveryService
        from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient, U18RedoPort
        from server.shared.workshop_control import HostBinding, WorkshopControl
        self.root=Path(state).resolve();self.principal=principal;self.repo_id=repo_id
        if not self.root.is_relative_to(Path('/tmp').resolve()):
            raise ValueError('disposable /tmp root required')
        self.repo=self.root/'candidate-repo';self.repo.mkdir(exist_ok=True)
        self.git=Path(shutil.which('git')).resolve()
        self.integration=None;self.port=None;self.run=None;self.attempt_id=None;self.preserve=False
        gates=();self.task_id='native-candidate';self.session_id='session-a'
        if prepare:
            def git(*args):
                return subprocess.check_output([str(self.git),'-C',str(self.repo),'-c','core.hooksPath=/dev/null',*args],stderr=subprocess.STDOUT,text=True).strip()
            git('init','-b','main');git('config','user.name','Isolated integration');git('config','user.email','integration@example.invalid')
            (self.repo/'src').mkdir();(self.repo/'src/value').write_text('old\n')
            git('add','src/value');git('commit','-m','isolated base');base=git('rev-parse','HEAD')
            git('checkout','-b','candidate');(self.repo/'src/value').write_text('new\n')
            git('add','src/value');git('commit','-m','isolated candidate');head=git('rev-parse','HEAD');git('checkout','main')
            unit="from pathlib import Path; assert Path('src/value').read_text()=='new\\n'; assert list(Path('src').iterdir())==[Path('src/value')]"
            smoke="import subprocess; from pathlib import Path; assert subprocess.check_output(['git','show','HEAD:src/value'],text=True)==Path('src/value').read_text()=='new\\n'"
            self.impact=ImpactSpec(write_set=('src',),checks=(
                CheckSpec(command_ref='unit',argv=(sys.executable,'-c',unit),assertion_digest=hashlib.sha256(unit.encode()).hexdigest(),valid_until=time.time()+600),
                CheckSpec(command_ref='smoke',argv=(sys.executable,'-c',smoke),assertion_digest=hashlib.sha256(smoke.encode()).hexdigest(),kind='smoke',valid_until=time.time()+600)),
                environment_ref='isolated-local-git',dependency_digest='python-stdlib-git',fixture_digest='explicit-synthetic-repo')
            self.integration=Integration(self.repo,repo_id=repo_id,controller_epoch=1)
            self.run=self.integration.prepare_candidate(base,head,self.impact)
            if self.run.status!='ok':raise RuntimeError(self.run)
            gates=tuple(AcceptanceGate(acceptance_ref=c.command_ref,candidate_sha=self.run.combined_sha,target_sha=self.run.target_sha,
                environment_ref=self.impact.environment_ref,dependency_digest=self.impact.dependency_digest,
                fixture_digest=self.impact.fixture_digest,assertion_digest=c.assertion_digest,command_ref=c.command_ref,
                trusted_producers=('p6.verify',)) for c in self.impact.checks)
        resource=ResourceClaim(resource_id='target:isolated',mode='exclusive',scope='host:p3')
        principals=[PrincipalBinding(principal_ref=principal,role='C0',repo_id=repo_id,grant_ref='deliver'),
            PrincipalBinding(principal_ref='worker',role='EXECUTOR',repo_id=repo_id),
            PrincipalBinding(principal_ref='p6.verify',role='LUNA',repo_id=repo_id,grant_ref='evidence'),
            PrincipalBinding(principal_ref='sink',role='EXECUTOR',repo_id=repo_id,grant_ref='executor')]
        if principal!='c0':principals.append(PrincipalBinding(principal_ref='c0',role='READ_ONLY',repo_id=repo_id))
        operations=(self.run.run_id,) if self.run else ()
        self.authority=Authority((RepoBinding(repo_id=repo_id,root=self.repo,resources=(resource,)),),principals,(
            Grant(grant_ref='evidence',principal_ref='p6.verify',repo_id=repo_id,actions=('record_evidence',)),
            Grant(grant_ref='deliver',principal_ref=principal,repo_id=repo_id,actions=('accept_operation',),operation_ids=operations,resource_ids=(resource.resource_id,)),
            Grant(grant_ref='executor',principal_ref='sink',repo_id=repo_id,actions=('settle_operation','release_resources','append_observation'),operation_ids=operations,resource_ids=(resource.resource_id,))),gates)
        self.ctx=self.authority.bootstrap(principal,controller_epoch=1)
        self.store=WorkshopStore(self.root/'control',self.authority)
        self.service=UI26ControlService(self.store,self.store.root/'c.sock',self.authority).start()
        self.client=WorkshopControlClient(self.service.socket_path,self.authority.bind_channel(principal))
        evidence=WorkshopControlClient(self.service.socket_path,self.authority.bind_channel('p6.verify'))
        self.runner=RunnerBinding(runner_ref='worker',argv=(sys.executable,'-c',"from pathlib import Path; print(Path('src/value').read_text() if Path('src/value').exists() else 'empty isolated repository')"),cwd=self.repo,model_id='isolated-local-process',effort='high',cancel_grants=('cancel-isolated',))
        self.supervisor=Supervisor(self.root/'processes',bindings=(self.runner,))
        authorize=lambda identity,op,task:identity.get('authenticated') is True and identity.get('principal')==principal
        self.redo=WorkshopRedo(client=self.client,supervisor=self.supervisor,repo_id=repo_id,journal_root=self.root/'redo',cancel_grant='cancel-isolated',confirm_exit=self.authority.confirm_exit,authorize=authorize)
        self.service.flags.redo=U18RedoPort(self.store,self.redo,runner_for=lambda task,ctx:'worker')
        if self.integration is None:self.integration=Integration(self.repo,repo_id=repo_id,controller_epoch=1)
        self.acceptance=WorkshopAcceptance(client=self.client,evidence_client=evidence,integration=self.integration,repo_id=repo_id,journal_root=self.root/'accept',
            plan_for=lambda task,attempt:CandidatePlan(self.run.base_sha,self.run.candidate_sha,self.impact,self.run) if self.run and task.spec.task_id==self.task_id else None,authorize=authorize)
        self.flags=WorkshopFlagsClient(self.client,principal)
        self.binding=HostBinding(self.client,self.supervisor,'cancel-isolated',self.authority.confirm_exit,redo=self.redo,acceptance=self.acceptance,delivery=DeliveryService(()),flags=self.flags)
        self.control=WorkshopControl({(principal,repo_id):self.binding})

    def request(self, action, payload):
        from engineering.parallel_control.contracts import ControlRequest
        result=self.client.dispatch(ControlRequest(request_id=uuid.uuid4().hex,expected_revision=self.client.snapshot(self.repo_id).revision,action=action,payload=payload))
        if result.status!='ok':raise RuntimeError(result)
        return result

    def collect_candidate(self, app):
        from engineering.parallel_control.contracts import TaskSpec,RegisterTask,Transition
        from server.app import Request
        self.request('register_task',RegisterTask(task=TaskSpec(task_id=self.task_id,repo_id=self.repo_id,goal='Verify exact local candidate',acceptance_refs=('unit','smoke'),base_sha=self.run.combined_sha,write_set=('src',))))
        self.request('transition',Transition(entity_kind='task',entity_id=self.task_id,state='READY'))
        def route(suffix,body):
            status,result=app.handle(Request('POST','/api/features/workshop_redo/'+suffix,{}, {'Cookie':'ui26_test_session='+app.test_boundary['token']},json=body))
            if status!=200:raise RuntimeError((status,result))
            return result
        intent=dict(task_id=self.task_id,attempt_id=None,expected_version=self.client.snapshot(self.repo_id).revision,request_key='candidate-first-attempt',runner_ref='worker')
        deadline=time.monotonic()+20
        while True:
            result=route('redo',intent)
            if result['status']=='started':break
            if time.monotonic()>deadline:raise TimeoutError(result)
            time.sleep(.02)
        self.attempt_id=result['attempt_id']
        collect=dict(task_id=self.task_id,attempt_id=self.attempt_id,expected_version=self.client.snapshot(self.repo_id).revision,request_key='candidate-collect')
        while True:
            result=route('collect',collect)
            if result['status']=='collected':break
            if time.monotonic()>deadline:raise TimeoutError(result)
            time.sleep(.02)
        if result['task_state']!='REVIEW_READY':raise AssertionError(result)
        return result

    def delivery_for(self, accepted):
        from engineering.parallel_control.contracts import Operation
        from engineering.parallel_control.effects import P1EffectAdapter,EffectPort
        from engineering.parallel_control.ui26_workshop_hold import WorkshopControlClient
        from engineering.parallel_control.ui26_workshop_deliver import DeliveryService,bind_accepted_candidate,git_cas_action
        if accepted['run_id']!=self.run.run_id:raise ValueError('different actual candidate')
        action=git_cas_action(name='deliver-isolated',target_ref='target:isolated',repo=self.repo,expected_sha=self.run.target_sha,desired_sha=self.run.combined_sha,receipt_root=self.root/'git-results',git=self.git)
        sink=WorkshopControlClient(self.service.socket_path,self.authority.bind_channel('sink'))
        self.port=EffectPort(P1EffectAdapter(self.authority,sink,self.repo_id,'sink'),(action,),self.root/'receipts',self.root/'locks')
        def operation(run,ctx):
            return Operation(op_id=run.run_id,kind=action.name,target_ref=action.target_ref,payload_digest=action.payload_digest,expected_target_version=run.target_sha,grant_ref=ctx.grant_ref,executor_ref='sink')
        def artifacts(*args):
            raise RuntimeError('No U09 artifact transfer installed for this local CAS test')
        binding=bind_accepted_candidate(acceptance=self.acceptance,run_id=self.run.run_id,task_id=self.task_id,session_id=self.session_id,attempt_id=self.attempt_id,port=self.port,action_ref=action.name,context_for=lambda identity:self.ctx,operation_for=operation,authorize=lambda identity:identity.get('principal')==self.principal,artifacts=artifacts,atomic_compare_and_swap=True)
        return DeliveryService((binding,))

    def close(self):
        for attempt in self.store.snapshot(self.repo_id).attempts:
            if (self.supervisor.root/attempt.attempt_id).exists():
                observed=self.supervisor.reconcile(attempt.attempt_id)
                if observed.process_ref and not observed.confirmed_terminal:
                    self.supervisor.cancel(observed.process_ref,'cancel-isolated')
        if self.port:self.port.close()
        self.service.close();self.store.close()
        if self.preserve:
            # Keep the actual issued run/worktree/check outputs at their original
            # evidence refs, as well as the exact P5 journals and local Git CAS.
            self.integration._temp._finalizer.detach()
        else:
            self.integration.close()


@contextmanager
def workshop_gate():
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from isolated_host import build,SCOPE,SELECTOR
    directory=tempfile.mkdtemp(prefix='u26-workshop-',dir='/tmp')
    state=Path(directory).resolve();store=Store(state/'core.db',state/'blobs');host=CoreServiceHost(store,scopes={})
    cleanup=None
    try:
        app,cleanup=build(host,Path(__file__).resolve().parents[3],state,workshop_prepare=True)
        # This in-process original-owner gate has no HTTP cookie transport.
        # Resolve only the fixed host selector, never request/body identity.
        app.auth_provider=lambda request: app.test_boundary['identities'].get(SELECTOR)
        workshop=app.test_boundary['workshop'];workshop.preserve=True;workshop.collect_candidate(app)
        yield dict(app=app,service=workshop.service,principal=SCOPE[0],repo_id=workshop.repo_id,task_id=workshop.task_id,attempt_id=workshop.attempt_id,request_key='candidate-accept',scratch_root=state,delivery_for=workshop.delivery_for)
    finally:
        if cleanup:cleanup()
        host.material_authority.close();store.close()
