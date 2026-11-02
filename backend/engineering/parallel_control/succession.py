"""Host-driven cold succession, without spawning or killing workers."""
from dataclasses import dataclass
import uuid
from .contracts import Contract, HostContext, Checkpoint, Lease, StateView, Event, ProcessRef, ControlRequest, PrepareHandoff, from_wire, to_wire

@dataclass(frozen=True, kw_only=True)
class Observation(Contract):
    attempt_id: str
    state: str
    process_ref: ProcessRef | None = None

@dataclass(frozen=True, kw_only=True)
class Readiness(Contract):
    status: str
    checkpoint_id: str
    revision: int
    through_seq: int
    view: StateView
    events: tuple[Event, ...] = ()
    reason: str | None = None

class Succession:
    def __init__(self, store, repo_id: str, new_principal: str):
        self.store, self.repo_id, self.new_principal = store, repo_id, new_principal
        self._readiness = {}
    def prepare_successor(self, ctx: HostContext) -> Checkpoint:
        if not self.store.authority.authentic(ctx) or ctx.repo_id!=self.repo_id or ctx.role!='C0':
            raise PermissionError('host-bound controller required')
        state=self.store.handoff_state(self.repo_id)
        checkpoint_id=state.checkpoint.checkpoint_id if state.controller_state=='DRAINING' and state.checkpoint else uuid.uuid4().hex
        if state.new_writes_allowed and ctx.principal_ref==state.principal_ref:
            request=ControlRequest(request_id='handoff-'+checkpoint_id,expected_revision=state.view.revision,
                action='prepare_handoff',payload=PrepareHandoff(checkpoint_id=checkpoint_id,new_principal=self.new_principal))
            result=self.store.dispatch(request,ctx)
        else:
            result=self.store.prepare_reconciled_handoff(self.repo_id,checkpoint_id,self.new_principal,
                expected_epoch=state.view.controller_epoch,expected_revision=state.view.revision,
                through_seq=state.through_seq,host_authority=self.store.authority)
        if result.status!='ok': raise PermissionError(result.reason)
        return from_wire(Checkpoint,to_wire(result.data['checkpoint']))
    def reconcile_successor(self, checkpoint_id: str, observations: list[Observation]) -> Readiness:
        checkpoint=self.store.checkpoint(checkpoint_id,self.repo_id)
        state=self.store.handoff_state(self.repo_id)
        # Read-only catchup of durable events, never replay their effects or re-spawn an attempt.
        events=[]; cursor=checkpoint.through_seq
        while cursor<state.through_seq:
            page=self.store.events(cursor,1000,repo_id=self.repo_id)
            page=[event for event in page if event.seq<=state.through_seq]
            if not page: break
            events.extend(page); cursor=page[-1].seq
        reason=None
        if state.checkpoint is None or state.checkpoint.checkpoint_id!=checkpoint_id or state.controller_state!='DRAINING':
            reason='checkpoint is not the current draining handoff'
        attempts={a.attempt_id:a for a in state.view.attempts}
        for observation in observations:
            if not isinstance(observation,Observation): raise ValueError('typed process observation required')
            attempt=attempts.get(observation.attempt_id)
            if attempt is None or (attempt.state,attempt.process_ref)!=(observation.state,observation.process_ref):
                reason='process observation differs from durable attempt; reconcile through executor'
        observed={observation.attempt_id for observation in observations}
        if any(a.process_ref is not None and a.attempt_id not in observed for a in state.view.attempts):
            reason='host process identity observation required for cold handoff'
        if any(a.state not in ('EXITED','FAILED','CANCELLED','SUPERSEDED') for a in state.view.attempts):
            reason='cold handoff requires a safe point; in-flight attempts preserved'
        if any(op.state in ('ACCEPTED','RUNNING','UNKNOWN') for op in state.view.operations):
            reason='accepted or unknown operation requires reconciliation'
        if not self.store.authority.successor_ready(checkpoint_id,self.new_principal,state.view.controller_epoch+1):
            reason='host sink reconciliation not confirmed'
        current=self.store.handoff_state(self.repo_id)
        if (current.view.revision,current.through_seq)!=(state.view.revision,state.through_seq):
            reason='state changed during catchup; reconcile again'
        ready=Readiness(status='blocked' if reason else 'ok',checkpoint_id=checkpoint_id,
            revision=state.view.revision,through_seq=state.through_seq,view=state.view,events=tuple(events),reason=reason)
        self._readiness[checkpoint_id]=ready
        return ready
    def activate_successor(self, checkpoint_id: str, expected_epoch: int, new_principal: str) -> Lease:
        ready=self._readiness.get(checkpoint_id)
        if ready is None or ready.status!='ok': raise PermissionError('successful read-only reconciliation required')
        if new_principal!=self.new_principal: raise PermissionError('successor differs from reconciled principal')
        result = self.store.activate_reconciled_successor(self.repo_id, checkpoint_id, expected_epoch, new_principal,
            expected_revision=ready.revision, through_seq=ready.through_seq, host_authority=self.store.authority)
        if result.status != 'ok': raise PermissionError(result.reason)
        return from_wire(Lease,to_wire(result.data['lease']))
