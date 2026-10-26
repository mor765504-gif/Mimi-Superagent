"""U17's single browser-to-host ControlClient boundary for U17-U21.

Host installs app.services['workshop_control'] = WorkshopControl(bindings).
Bindings are keyed by (trusted principal, repo_id); never create them from a
browser token, PID, grant or display name. No domain state lives in this module.
"""
from dataclasses import dataclass
import time
from typing import Protocol


class CompanionPort(Protocol):
    """U18 WorkshopRedo / U20 DeliveryService / U21 WorkshopFlagsClient."""
    def call(self, operation: str, payload: dict, identity: dict) -> dict: ...


class AcceptancePort(Protocol):
    """U19's named methods, deliberately not a generic ControlClient dispatch."""
    def context(self, task_id: str, identity: dict, attempt_id: str = None) -> dict: ...
    def dispatch_acceptance(self, payload: dict, identity: dict) -> dict: ...


REDO_OPERATIONS = frozenset(('workshop_redo.tasks', 'workshop_redo.redo', 'workshop_redo.collect'))
ACCEPTANCE_OPERATIONS = frozenset(('workshop_accept.current', 'workshop_accept.dispatch'))
DELIVERY_OPERATIONS = frozenset(('delivery.describe', 'delivery.execute', 'delivery.reconcile',
    'delivery.artifacts', 'delivery.resolve_artifact', 'delivery.preview', 'delivery.runs',
    'delivery.github_status', 'delivery.github_refresh'))
FLAGS_OPERATIONS = frozenset(('read_ui_incidents', 'read_ui_decisions',
    'record_ui_decision', 'correct_ui_decision', 'resume_ui_redo'))


class WorkshopError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


@dataclass(frozen=True)
class HostBinding:
    client: object
    supervisor: object = None
    cancel_grant: str = None
    confirm_exit: object = None
    redo: CompanionPort = None
    acceptance: AcceptancePort = None
    delivery: CompanionPort = None
    flags: CompanionPort = None


class WorkshopControl:
    """call(operation, payload, identity), identity exclusively from request.auth.

    snapshot, events, event_payload, checkpoint, handoff_state, lease and dispatch
    wrap actual named P1 calls. hold/resume use the U17 companion. stop/inspect/
    release use native Supervisor + P1; browser never supplies process evidence.
    """
    def __init__(self, bindings):
        self.bindings = dict(bindings)

    def call(self, operation, payload, identity):
        from engineering.parallel_control.contracts import ControlRequest, ReleaseResources, from_wire, to_wire
        if not isinstance(identity, dict) or identity.get('authenticated') is not True or not identity.get('principal'):
            raise WorkshopError(401, 'AUTH_REQUIRED', '需要已验证的宿主身份')
        if not isinstance(payload, dict) or not isinstance(payload.get('repo_id'), str):
            raise WorkshopError(400, 'INVALID_CONTROL_REQUEST', '需要 repo_id')
        repo_id = payload['repo_id']
        binding = self.bindings.get((identity['principal'], repo_id))
        if binding is None:
            raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', '当前身份没有此工坊的可信绑定')
        # All authority-bearing fields are server-only, also on read calls.
        forbidden = {'principal', 'identity', 'pid', 'process_ref', 'binding_token', 'grant_ref', 'confirm_exit'}
        if forbidden & payload.keys():
            raise WorkshopError(400, 'HOST_FIELDS_FORBIDDEN', '进程与权限必须来自可信宿主')
        client = binding.client
        try:
            # Resolve authentication/repository/host-field fences above before
            # handing an intent to the existing owner. No domain state here.
            if operation in REDO_OPERATIONS:
                if binding.redo is None:
                    raise WorkshopError(503, 'REDO_COMPANION_UNAVAILABLE', 'U18 companion is not bound')
                return binding.redo.call(operation, payload, identity)
            if operation in ACCEPTANCE_OPERATIONS:
                if binding.acceptance is None:
                    raise WorkshopError(503, 'ACCEPTANCE_COMPANION_UNAVAILABLE', 'U19 acceptance companion is not bound')
                if operation == 'workshop_accept.current':
                    return binding.acceptance.context(payload['task_id'], identity, payload.get('attempt_id'))
                return binding.acceptance.dispatch_acceptance(payload, identity)
            if operation in DELIVERY_OPERATIONS:
                if binding.delivery is None:
                    raise WorkshopError(503, 'DELIVERY_UNAVAILABLE', 'Host delivery finalizer is not bound')
                return binding.delivery.call(operation, payload, identity)
            if operation in FLAGS_OPERATIONS:
                if binding.flags is None:
                    raise WorkshopError(503, 'FLAGS_COMPANION_UNAVAILABLE', 'U21 decision writer is not bound')
                # U21's IPC payload has an exact shape; repo is already bound
                # by this boundary and by the issued P5 channel, not a field.
                return binding.flags.call(operation,
                    {k: v for k, v in payload.items() if k != 'repo_id'}, identity)
            if operation == 'snapshot':
                view = client.snapshot(repo_id)
                holds = client.holds(repo_id) if hasattr(client, 'holds') else None
                return self._snapshot(view, holds, binding)
            if operation == 'events':
                return {'events': to_wire(client.events(payload.get('after_seq', 0), payload.get('limit', 100))),
                        'source': 'ControlClient.events', 'observed_at': time.time()}
            if operation == 'event_payload':
                return to_wire(client.event_payload(payload['payload_ref']))
            if operation == 'checkpoint':
                return to_wire(client.checkpoint(payload['checkpoint_id']))
            if operation in ('handoff_state', 'lease'):
                return to_wire(getattr(client, operation)(repo_id))
            if operation == 'dispatch':
                request = from_wire(ControlRequest, payload['request'])
                # U18-U21 may submit existing typed domain intents. Host lifecycle
                # publication and release remain the dedicated operations below.
                if request.action == 'release_resources' or (request.action == 'transition'
                        and request.payload.entity_kind == 'attempt'):
                    raise WorkshopError(403, 'HOST_LIFECYCLE_ONLY', '进程生命周期由可信宿主发布')
                return self._result(client.dispatch(request))
            if operation in ('hold', 'resume'):
                fn = getattr(client, operation, None)
                if fn is None:
                    raise WorkshopError(503, 'HOLD_COMPANION_UNAVAILABLE', '宿主尚未绑定 hold/resume companion')
                args = dict(repo_id=repo_id, task_id=payload['task_id'], request_key=payload['request_key'],
                            expected_revision=payload['expected_revision'])
                if operation == 'hold':
                    args.update(reason=payload['reason'],
                                resume_rule=payload.get('resume_rule', 'manual_after_terminal_and_claims_released'))
                return self._result(fn(**args))
            if operation not in ('stop', 'inspect', 'release'):
                raise WorkshopError(400, 'UNKNOWN_CONTROL_OPERATION', '未知工坊操作')
            view = client.snapshot(repo_id)
            task = next((t for t in view.tasks if t.spec.task_id == payload.get('task_id')), None)
            attempt = next((a for a in view.attempts if a.attempt_id == payload.get('attempt_id')), None)
            if task is None or attempt is None or attempt.task_id != task.spec.task_id:
                raise WorkshopError(404, 'CONTROL_TARGET_NOT_FOUND', '任务与 attempt 不匹配')
            if task.current_attempt_id != attempt.attempt_id:
                raise WorkshopError(409, 'STALE_ATTEMPT', '此 attempt 已非当前执行；请重新读取')
            if operation in ('stop', 'release') and payload.get('expected_revision') != view.revision:
                raise WorkshopError(409, 'STALE_REVISION', '观察已过期；请重新读取')
            if operation == 'release':
                return self._result(client.dispatch(ControlRequest(request_id=payload['request_key'],
                    expected_revision=payload['expected_revision'], action='release_resources',
                    payload=ReleaseResources(owner_ref=attempt.attempt_id))))
            if binding.supervisor is None:
                raise WorkshopError(503, 'SUPERVISOR_UNAVAILABLE', '此宿主未绑定 Supervisor')
            if operation == 'inspect':
                # Registrar is invoked only by native publish_control after a
                # verified durable receipt; UNKNOWN cannot register exit or free claims.
                result = binding.supervisor.publish_control(attempt.attempt_id, client=client,
                    repo_id=repo_id, confirm_exit=binding.confirm_exit)
                self._result(result)
                return self._snapshot(client.snapshot(repo_id),
                    client.holds(repo_id) if hasattr(client, 'holds') else None, binding)
            if not binding.cancel_grant:
                raise WorkshopError(503, 'CANCEL_GRANT_UNAVAILABLE', '此宿主未绑定取消权限')
            if attempt.state in ('EXITED', 'FAILED', 'CANCELLED'):
                return {'state': attempt.state, 'confirmed': True, 'attempt_id': attempt.attempt_id,
                        'claims_released': not any(c.owner_ref == attempt.attempt_id for c in view.claims)}
            if attempt.process_ref is None:
                return {'state': 'UNKNOWN', 'confirmed': False, 'reason': 'process_identity_unverified',
                        'attempt_id': attempt.attempt_id, 'claims_released': False}
            receipt = binding.supervisor.cancel_controlled(attempt.process_ref, binding.cancel_grant,
                                                           client=client, repo_id=repo_id)
            if receipt.reason and receipt.state != 'UNKNOWN':
                raise WorkshopError(409, 'CANCEL_NOT_ADMITTED', receipt.reason)
            return dict(to_wire(receipt), attempt_id=attempt.attempt_id,
                        claims_released=not any(c.owner_ref == attempt.attempt_id for c in view.claims))
        except WorkshopError:
            raise
        except PermissionError as error:
            raise WorkshopError(403, 'CONTROL_DENIED', str(error)) from error
        except (KeyError, TypeError, ValueError) as error:
            raise WorkshopError(400, 'INVALID_CONTROL_REQUEST', str(error)) from error
        except (OSError, TimeoutError) as error:
            raise WorkshopError(503, 'CONTROL_UNAVAILABLE', '控制宿主不可达；操作结果需回读确认') from error

    @staticmethod
    def _result(result):
        from engineering.parallel_control.contracts import to_wire
        if result.status != 'ok':
            status = {'denied': 403, 'stale': 409, 'blocked': 409, 'unknown': 503, 'failed': 503}[result.status]
            raise WorkshopError(status, 'CONTROL_' + result.status.upper(), result.reason, to_wire(result))
        return to_wire(result)

    @staticmethod
    def _snapshot(view, holds, binding):
        from engineering.parallel_control.contracts import to_wire
        observed_at = time.time()
        tasks = {t.spec.task_id: t for t in view.tasks}
        workers = []
        for attempt in view.attempts:
            runner = None if binding.supervisor is None else binding.supervisor.bindings.get(attempt.runner_ref)
            task = tasks[attempt.task_id]
            workers.append(dict(attempt_id=attempt.attempt_id, task_id=attempt.task_id,
                repo_id=view.repo_id, generation=attempt.generation, current=task.current_attempt_id == attempt.attempt_id,
                executor=attempt.runner_ref, model=runner.model_id if runner else None,
                state=attempt.state, goal=task.spec.goal, input=to_wire(task.spec),
                output_refs=list(attempt.result_refs),
                claims=[to_wire(c) for c in view.claims if c.owner_ref == attempt.attempt_id],
                observed_at=observed_at, source='ControlClient.snapshot'))
        return dict(to_wire(view), workers=workers, holds=holds, source='ControlClient.snapshot',
                    observed_at=observed_at, hold_source='WorkshopControlClient.holds' if holds is not None else None)
