"""UI26 chat admission using real P1 ControlClient + existing effect readback.

Construct only in the trusted host. It does not start workers or substitute for
Hermes. Hermes creates the chat run; P1 records the target/digest and fences it.
"""
import hashlib
import json
import uuid
from adapters.capability_contracts.ui26_dispatch import DispatchRejected, select_seat
from .authority import Grant
from .contracts import Operation
from .effects import EffectRejected, P1EffectAdapter


class ControlDispatch:
    def __init__(self, adapter: P1EffectAdapter, principal_bindings, seat_targets):
        if not isinstance(adapter, P1EffectAdapter):
            raise TypeError('Existing P1EffectAdapter with real ControlClient required')
        self.adapter = adapter
        self.principals = dict(principal_bindings)
        self.targets = dict(seat_targets)

    def admit(self, registry, roles, identity, seat_id, expected_version, session_id, message):
        target = select_seat(registry, seat_id, expected_version, identity, roles)
        host_principal = self.principals.get(identity['principal'])
        binding = self.targets.get(seat_id)
        if not host_principal or not binding:
            raise DispatchRejected('DISPATCH_UNBOUND', 'Seat or principal has no Control host binding', 503)
        auth = self.adapter.authority
        ctx = auth.issue_context(host_principal)
        op_id = 'ui26-' + uuid.uuid4().hex
        target_ref = binding['target_ref']
        grant_ref = op_id + ':admit'
        digest = hashlib.sha256(json.dumps({'session_id':session_id,'message':message,'target':target,
                    'principal':identity['principal']},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        auth.bind_grant(Grant(grant_ref=grant_ref,principal_ref=ctx.principal_ref,repo_id=ctx.repo_id,
                       actions=('accept_operation',),operation_ids=(op_id,),resource_ids=(target_ref,)))
        # Extend only this trusted executor's existing grant, preserving its
        # restrictions. Browser input cannot mint a grant or choose a target.
        executor = auth.principals[self.adapter.executor_ref]
        old = auth.grants.get(executor.grant_ref)
        if old is None or not {'settle_operation','release_resources'} <= set(old.actions):
            raise DispatchRejected('EXECUTOR_UNBOUND', 'Host executor settlement grant required', 503)
        with auth._lock:
            old = auth.grants[executor.grant_ref]
            auth.bind_grant(Grant(grant_ref=old.grant_ref,principal_ref=old.principal_ref,repo_id=old.repo_id,
                actions=old.actions,task_ids=old.task_ids,resource_ids=tuple(set(old.resource_ids) | {target_ref}),
                attempt_ids=old.attempt_ids,operation_ids=old.operation_ids + (op_id,),expires_at=old.expires_at))
        operation = Operation(op_id=op_id,kind='ui26.session.chat',target_ref=target_ref,payload_digest=digest,
                    expected_target_version=registry['version'],grant_ref=grant_ref,executor_ref=self.adapter.executor_ref)
        try:
            accepted, replayed = self.adapter.accept(operation, ctx)
        except (EffectRejected, PermissionError, OSError, ValueError) as error:
            raise DispatchRejected('DISPATCH_DENIED', str(error)) from error
        if replayed:
            raise DispatchRejected('DISPATCH_UNKNOWN', 'Existing operation must be read back; never restart chat')
        return {'target':target,'operation':accepted,'context':ctx,'op_id':op_id,
                'enforcement_mode':self.adapter.authority.enforcement_mode}

    def fence(self, receipt):
        # Caller holds authority._lock until the physical upstream POST starts.
        self.adapter.fence(receipt['operation'], receipt['context'])

    def started(self, receipt, run_id):
        self.adapter.settle(receipt['op_id'], 'RUNNING', ('hermes:run:' + run_id,))

    def recover(self, identity, run):
        principal = self.principals.get(identity.get('principal'))
        if not principal or not run.get('run_id'):
            return
        for op in self.adapter.client.snapshot(self.adapter.repo_id).operations:
            grant = self.adapter.authority.grants.get(op.grant_ref)
            if (grant and grant.principal_ref == principal and op.state in ('ACCEPTED','RUNNING','UNKNOWN')
                    and 'hermes:run:' + run['run_id'] in op.result_refs):
                self.complete({'op_id':op.op_id}, run)

    def complete(self, receipt, run):
        if run.get('status') not in ('completed','cancelled','failed') or not run.get('run_id'):
            self.adapter.settle(receipt['op_id'], 'UNKNOWN')
            return
        ref = 'hermes:run:' + run['run_id'] + ':' + run['status']
        refs=(ref,)+tuple(receipt.get('message_refs',()))
        self.adapter.readback_complete(receipt['op_id'], 'SUCCEEDED' if run['status']=='completed' else 'FAILED', refs)

    def project_history(self, identity, history):
        principal=self.principals.get(identity.get('principal'))
        if not principal:return history
        targets={}
        for op in self.adapter.client.snapshot(self.adapter.repo_id).operations:
            grant=self.adapter.authority.grants.get(op.grant_ref)
            if not grant or grant.principal_ref!=principal:continue
            for ref in op.result_refs:
                if not ref.startswith('ui26:message:'):continue
                binding=json.loads(ref[len('ui26:message:'):])
                if binding['session_id']==history['session_id']:targets[str(binding['message_id'])]=binding['target']
        return {**history,'data':[{**row, **({'target':targets[str(row['id'])]} if str(row.get('id')) in targets else {})} for row in history.get('data',[])]}

    def unknown(self, receipt):
        self.adapter.settle(receipt['op_id'], 'UNKNOWN')
