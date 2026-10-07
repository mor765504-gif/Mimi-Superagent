"""Bounded worker orchestration. No SQLite, network or provider implementation.

Integration supplies a canonical Core transport and the P2 runner (Luna via
OpenRouter). P4/local upload supplies artifacts through the Core host-only port.
Statuses deliberately follow the user's P5 contract: ok/partial/unknown/failed;
the P2 integration shim must map its native statuses without promoting unknown.
"""
from dataclasses import dataclass
from typing import Any, Protocol

from assisthub_core.core_protocol import CoreError
from assisthub_core.learning.contracts import LearningError, require
from .notes import book_note_schema, check_note, note_failure_codes


class CorePort(Protocol):
    def call(self, operation: str, args: dict) -> dict: ...


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: str
    policy_role: str
    input_payload: dict
    source_refs: list
    output_schema: dict
    budget: dict


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: str
    payload: Any
    sources: list
    unknowns: list
    errors: list
    usage_refs: list


class ExecutionPort(Protocol):
    async def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class ResourcePort(Protocol):
    """P4 integration: only host-bound uploads, never arbitrary model file paths."""
    def resolve_uploaded_book(self, trusted_event: object) -> object: ...


class StudentPackService:
    """Host-assembled Student reader and optional trusted interpretation port.

    Kept separate from the existing SchoolService learning workflow. No new
    model tools or broker/auth bypass: Moodle uses its current bound read port;
    deadline application requires an independently configured S2 host port.
    """
    def __init__(self, provider, *, interpretation_port=None, host_owner_ref='legacy',
                 host_scope='shared', request_key_factory=None):
        from assisthub_core.contracts import validate_host_binding
        from uuid import uuid4
        validate_host_binding(host_owner_ref,host_scope)
        self.provider, self.interpretation_port = provider, interpretation_port
        self.owner_ref,self.scope=host_owner_ref,host_scope
        self.request_key_factory=request_key_factory or (lambda:'student-deadline:'+uuid4().hex)

    def read(self, category, course_ref=None):
        methods={'courses':'read_courses','assignments':'read_assignments',
                 'deadlines':'read_deadlines','timetable':'read_timetable','attendance':'read_attendance'}
        if category not in methods: raise ValueError('unsupported_student_read')
        if category=='courses':
            if course_ref is not None: raise ValueError('course_catalog_filter_not_supported')
            return self.provider.read_courses()
        return getattr(self.provider,methods[category])(course_ref)

    def prepare_deadline(self,target,evidence):
        """Host supplies actual readbacks/mapping; key and binding are host-only."""
        from .deadline_mapping import build_deadline_candidate
        return build_deadline_candidate(target,evidence,request_key=self.request_key_factory(),
                                         owner_ref=self.owner_ref,scope=self.scope)

    def submit_deadline(self, candidate):
        from .deadline_mapping import DeadlineCandidate
        if not isinstance(candidate,DeadlineCandidate): raise ValueError('deadline_candidate_required')
        if candidate.unresolved or candidate.proposal is None:
            return {'applied':False,'reason':'unresolved' if candidate.unresolved else 'unchanged'}
        if self.interpretation_port is None:
            return {'applied':False,'reason':'student_interpretation_unconfigured'}
        # This callable is a host-only consumer. It is absent from School MCP
        # and CoreMCP. S owns source authority/CAS/replay and atomic apply.
        from assisthub_core.contracts import validate_interpretation_proposal
        return self.interpretation_port.submit(validate_interpretation_proposal(candidate.proposal))


class SchoolService:
    def __init__(self, core: CorePort, runner: ExecutionPort):
        self.core, self.runner = core, runner

    async def study(self, enrollment_id, batch_limit=3, unit_ref=None, resume=True):
        require(type(batch_limit) is int and 1<=batch_limit<=3, 'invalid_batch_limit')
        require(resume is True, 'restart_requires_new_authorization')
        if self.runner is None or getattr(self.runner, 'unavailable', None):
            raise CoreError('SERVICE_UNAVAILABLE', 'school_execution_unconfigured')
        count=0; status='ok'; unknowns=[]
        for _ in range(1 if unit_ref else batch_limit):
            args={'enrollment_id':enrollment_id}
            if unit_ref is not None: args['unit_ref']=unit_ref
            claim=self.core.call('claim_unit',args)
            if claim['status']!='claimed':
                status='ok' if claim['status'] in ('complete','already_committed') else 'partial'
                if status!='ok': unknowns.append(claim['status'])
                break
            binding={k:claim[k] for k in ('enrollment_id','unit_ref','attempt_id','operation_id')}
            unit=self.core.call('read_unit',binding)
            source=dict(text=unit['text'],source_ref=claim['source_ref'],locator=claim['locator'])
            schema=book_note_schema(unit['text'])
            input_payload=dict(source,excerpt_choices=schema['properties']['supporting_excerpt'].get('enum', []))
            request=ExecutionRequest(claim['attempt_id'],enrollment_id,'book_note','cheap_semantic',input_payload,
                [dict(source_ref=claim['source_ref'],revision=claim['revision'],locator=claim['locator'])],
                schema,dict(max_model_calls=3,max_web_calls=0,max_local_calls=6,max_output_tokens=8192,timeout_seconds=60))
            # The injected runner owns provider usage/attempt recording even if revoked
            # while in flight. Core refuses a late learning commit after revocation.
            try:
                result=await self.runner.execute(request)
            except Exception:
                result=ExecutionResult(request.execution_id,'unknown',None,[],['execution_outcome_unknown'],['runner_unavailable'],[])
            require(isinstance(result,ExecutionResult) and result.execution_id==request.execution_id, 'execution_binding_mismatch')
            require(result.status in ('ok','partial','unknown','failed'), 'invalid_execution_status')
            note=None; result_status=result.status; errors=list(result.errors)
            attempt_unknowns=list(result.unknowns)
            unknowns.extend(result.unknowns)
            if result_status=='ok':
                try: note=check_note(result.payload,source)
                except LearningError as exc:
                    result_status='unknown'
                    codes=note_failure_codes(exc,result.payload,source)
                    errors.extend(codes);unknowns.extend(codes);attempt_unknowns.extend(codes)
            commit=self.core.call('commit_unit',dict(binding,note=note,status=result_status,
                evidence=result.sources,usage_refs=result.usage_refs,errors=errors,unknowns=attempt_unknowns))
            if not commit['committed']:
                status=result_status;break
            count+=1
        return {'status':status,'committed_units':count,'unknowns':unknowns,
                'progress':self.core.call('read_enrollment',{'enrollment_id':enrollment_id})}
