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
        validate_host_binding(host_owner_ref,host_scope)
        self.provider, self.interpretation_port = provider, interpretation_port
        self.owner_ref,self.scope=host_owner_ref,host_scope
        self.request_key_factory=request_key_factory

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
        if self.request_key_factory is not None:
            return build_deadline_candidate(target,evidence,request_key=self.request_key_factory(),
                                             owner_ref=self.owner_ref,scope=self.scope)
        from .core_port import student_deadline_request_key
        candidate = build_deadline_candidate(target,evidence,request_key='student-deadline:selection',
                                             owner_ref=self.owner_ref,scope=self.scope)
        if candidate.proposal is None: return candidate
        key = student_deadline_request_key(self.owner_ref,self.scope,list(candidate.evidence_refs),target.task_id)
        return build_deadline_candidate(target,evidence,request_key=key,owner_ref=self.owner_ref,scope=self.scope)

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


class StudentHostAssembly:
    """Optional signed school host assembly; canonical writes use CoreClient.

    Local readers bind actual source receipts/task versions. Only S/I0 can
    validate/apply at transaction time; missing shared routes refuse. Private
    checkpoints retain original intent, never become canonical business state.
    """
    def __init__(self, store, config, *, host_socket, verifier, moodle_port,
                 client=None, provider_factory=None):
        from .core_runtime import validate_student_pack
        from .core_port import StudentDeadlineCorePort, StudentAdminCorePort
        from .provider import MoodleProvider
        from assisthub_core.core_protocol import CoreClient
        # Recheck config even for direct construction. Runtime additionally
        # compares it to the operator's actual moodle_gateway configuration.
        grants = config.get('school_grants', {}) if isinstance(config,dict) else {}
        identity = next(iter(grants.values()), None)
        self.config = validate_student_pack(config, moodle_gateway=identity)
        if self.config is None: raise ValueError('student_pack_unconfigured')
        if moodle_port is not None and hasattr(moodle_port, 'core'):
            from .core_port import MoodleCorePort
            if isinstance(moodle_port, MoodleCorePort):
                host = moodle_port.core.moodle_gateway.host
                validate_student_pack(config, moodle_gateway=host)
        self.store, self.verifier, self.moodle = store, verifier, moodle_port
        self.client = client if client is not None else CoreClient(host_socket)
        self.provider_factory = provider_factory or MoodleProvider
        self.deadlines = {selector: StudentDeadlineCorePort(host_socket,selector,grant,client=self.client)
                          for selector,grant in self.config['school_grants'].items()}
        self.admin = {selector: StudentAdminCorePort(host_socket,selector,grant,client=self.client)
                      for selector,grant in self.config['admin_grants'].items()}

    @staticmethod
    def _refuse(reason):
        return {'applied':False, 'reason':reason}

    def _checkpoints(self):
        import os
        from pathlib import Path
        from adapters.google_sources.mail_processing import Checkpoints
        root = Path(self.config['checkpoint_dir'])
        for node in (root,*root.parents):
            if node.is_symlink(): raise ValueError('student_checkpoint_symlink_refused')
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.stat()
        if not root.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('student_checkpoint_directory_not_private')
        # Existing checkpoint helper follows these paths; refuse foreign links
        # before calling it instead of accepting a fabricated original proposal.
        for path in root.iterdir():
            if path.is_symlink() or not path.is_file(): raise ValueError('student_checkpoint_path_invalid')
            info = path.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('student_checkpoint_file_not_private')
        return Checkpoints(root)

    @staticmethod
    def _checkpoint_key(event, binding, operation):
        from adapters.google_sources.mail_processing import digest, stage_key
        slot = digest({'principal':[event['sender'],event['chat'],event['profile']],
                       'event_id':event['event_id'],'binding':binding,'operation':operation})
        return stage_key(slot,'verified',rule_version='student-host-1')

    @staticmethod
    def _original(cp, key):
        row = cp.load_stage(key)
        if row is None and (cp.root/(key+'.json')).exists():
            raise ValueError('student_original_checkpoint_invalid')
        return row['payload'] if row is not None else None

    def _reader(self):
        from assisthub_core.store import open_reader
        reader = open_reader(self.store.db_path)
        reader.execute('BEGIN')
        return reader

    @staticmethod
    def _source(reader, receipt_id):
        import json
        from assisthub_core import contracts as c
        c._nonblank(receipt_id,'receipt_id')
        row = reader.execute('SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
                             (receipt_id,)).fetchone()
        if row is None: raise ValueError('student_source_not_found')
        row = dict(row)
        current = reader.execute('SELECT id FROM source_event_latest WHERE source=? AND idempotency_key=?',
                                (row['source'],row['idempotency_key'])).fetchone()
        if current is None or current['id'] != row['id']: raise ValueError('student_source_stale')
        payload = json.loads(row['payload_json'])
        if (c.content_hash(payload) != row['content_hash'] or
                c.idempotency_key(row['source'],row['source_event_id']) != row['idempotency_key']):
            raise ValueError('student_source_hash_mismatch')
        return row,payload

    def call(self, name, args, credential, event):
        from .school_commands import STUDENT_COMMANDS, parse_command
        from assisthub_core.core_protocol import CoreError, CoreUnavailable
        try:
            verified = self.verifier.verify(credential,name,args,consume=False)
            if verified != event or name not in STUDENT_COMMANDS or parse_command(event['text']) != (name,args):
                return self._refuse('student_intent_mismatch')
            if name == 'submit_student_deadline': return self._deadline(args,event)
            selector = args['admin_selector']
            port = self.admin.get(selector)
            if port is None: return self._refuse('student_admin_unconfigured')
            if name not in port.grant['operations']: return self._refuse('student_grant_denied')
            if name == 'read_admin_case': return port.read_admin_case(args['case_id'])
            if name == 'create_admin_case': return self._create(port,args,credential,event)
            return self._admin_source(port,name,{k:v for k,v in args.items() if k!='admin_selector'})
        except (CoreError, CoreUnavailable):
            return self._refuse('student_dependency_unconfigured')
        except (ValueError, KeyError, TypeError, OSError):
            # Source/config diagnostics contain private identifiers; expose a
            # fixed failure, never arbitrary exception text to the school user.
            return self._refuse('student_input_unresolved')

    def _deadline(self, args, event):
        from .identity import SchoolObjectRef
        from .deadline_mapping import DeadlineTarget, DeadlineEvidence
        from assisthub_core import tasks
        selector = args['school_selector']; port = self.deadlines.get(selector)
        if port is None: return self._refuse('student_interpretation_unconfigured')
        grant = port.grant
        if 'submit_student_deadline' not in grant['operations']: return self._refuse('student_grant_denied')
        if (grant['owner_ref'],grant['scope']) != ('legacy','shared'):
            return self._refuse('task_authority_unavailable')
        matches = [b for b in self.config['deadline_bindings'] if b['school_selector']==selector and b['task_id']==args['task_id']]
        if len(matches)!=1: return self._refuse('student_deadline_mapping_unresolved')
        mapping = matches[0]; ref = SchoolObjectRef.from_dict(mapping['school_ref'])
        if ref.term_ref is None or ref.cohort_ref is None or mapping['deadline_authority']=='unknown':
            return self._refuse('student_deadline_mapping_unresolved')
        cp = self._checkpoints()
        key = self._checkpoint_key(event,[grant['owner_ref'],grant['scope']],'submit_student_deadline')
        with cp.exclusive() as acquired:
            if not acquired: return self._refuse('student_host_busy')
            original = self._original(cp,key)
            if original is not None:
                if original.get('mapping') != mapping or original.get('grant') != grant:
                    return self._refuse('student_original_intent_conflict')
                # Send EXACT original CAS/source/hash. S owns saved success
                # replay before mutable checks and refusal of unapplied stales.
                return port.submit(original['proposal'])
            if self.moodle is None: return self._refuse('student_source_unconfigured')
            reader = self._reader()
            try: task = tasks._row(reader,mapping['task_id'])
            finally: reader.close()
            if task is None or task['version'] != mapping['authority_task_version']:
                return self._refuse('student_deadline_authority_stale')
            provider = self.provider_factory(self.moodle,site_ref=ref.site_ref,account_ref=ref.account_ref,
                term_ref=ref.term_ref,cohort_ref=ref.cohort_ref,freshness='current')
            read = provider.read_deadlines(ref.course_ref, object_ref=ref)
            if read.status!='ok' or read.gaps: return self._refuse('source_coverage_incomplete')
            observations = [obs for obs in read.observations if obs.ref==ref]
            if len(observations)!=1: return self._refuse('student_deadline_mapping_unresolved')
            obs = observations[0]
            if obs.data.get('deadline_role')!='lms' or obs.source_ref!=ref.to_moodle_ref():
                return self._refuse('student_source_unconfigured')
            from datetime import datetime, timezone
            receipt = self.client.ingest(obs.to_envelope('moodle',datetime.now(timezone.utc).isoformat()))
            if receipt.get('status') not in ('accepted','duplicate','updated') or not receipt.get('receipt_id'):
                return self._refuse('student_source_unconfirmed')
            reader = self._reader()
            try:
                row,_ = self._source(reader,receipt['receipt_id'])
                actual = tasks._row(reader,mapping['task_id'])
                if actual is None or actual['version']!=mapping['authority_task_version']:
                    return self._refuse('student_deadline_authority_stale')
                target = DeadlineTarget.from_task(ref,actual,deadline_authority=mapping['deadline_authority'])
                evidence = DeadlineEvidence.from_source_event(obs,row)
            finally: reader.close()
            pack = StudentPackService(provider,interpretation_port=port,host_owner_ref=grant['owner_ref'],host_scope=grant['scope'])
            candidate = pack.prepare_deadline(target,[evidence])
            if candidate.proposal is None: return pack.submit_deadline(candidate)
            cp.save_stage(key,'verified',{'mapping':mapping,'grant':grant,'proposal':candidate.proposal})
            return pack.submit_deadline(candidate)

    def _create(self, port, args, credential, event):
        from .core_port import student_create_request_key
        from .admin_cases import AdminCaseConsumer
        grant=port.grant; intent={'kind':args['kind'],'subject':args['subject']}
        request_key=student_create_request_key(grant['owner_ref'],grant['scope'],event,**intent)
        cp=self._checkpoints(); key=self._checkpoint_key(event,[grant['owner_ref'],grant['scope']],'create_admin_case')
        with cp.exclusive() as acquired:
            if not acquired: return self._refuse('student_host_busy')
            original=self._original(cp,key)
            record={'intent':intent,'request_key':request_key,'grant':grant}
            if original is not None and original!=record: return self._refuse('student_original_intent_conflict')
            if original is None: cp.save_stage(key,'verified',record)
            # Credentials expire and MUST NOT be checkpointed. The Core host
            # verifies the fresh signed event and independently derives this key.
            return AdminCaseConsumer(port).create_from_turn(args['kind'],args['subject'],credential)

    def _admin_source(self, port, operation, args):
        import hashlib
        import re
        from .admin_cases import AdminCaseConsumer
        from assisthub_core import contracts as c
        c._json_structure(args,reject_authority=True)
        if (port.grant['owner_ref'],port.grant['scope'])!=('legacy','shared'):
            return self._refuse('authority_unavailable')
        reader=self._reader()
        try: row,payload=self._source(reader,args['receipt_id'])
        finally: reader.close()
        prefix='account:'+hashlib.sha256(port.grant['mail_account_ref'].strip().lower().encode()).hexdigest()+':semantic:'
        if row['source']!='gmail' or row['kind']!='email_semantic' or not row['source_event_id'].startswith(prefix):
            return self._refuse('admin_source_authority_unavailable')
        coverage=payload.get('coverage')
        if (not isinstance(coverage,dict) or set(coverage)!={'complete','thread_complete','attachments_complete','scope_resolved'}
                or not all(value is True for value in coverage.values()) or payload.get('coverage_gaps') or payload.get('unresolved')
                or not all(isinstance(payload.get(k),str) and re.fullmatch(r'sha256:[0-9a-f]{64}',payload[k]) for k in ('body_hash','thread_hash'))):
            return self._refuse('admin_evidence_unresolved')
        fact=payload.get('admin_observation')
        phase={'request_admin_supplement':'needs_more','decide_admin_case':'decided','close_admin_case':'closed'}.get(operation,args.get('phase'))
        if not isinstance(fact,dict) or fact.get('case_id')!=args['case_id'] or fact.get('phase')!=phase or fact.get('unresolved'):
            return self._refuse('admin_evidence_mismatch')
        if operation=='decide_admin_case' and (args['outcome'] not in ('granted','rejected') or fact.get('outcome')!=args['outcome']):
            return self._refuse('admin_evidence_mismatch')
        if operation=='request_admin_supplement' and not all(isinstance(fact.get(k),str) and fact[k].strip() for k in ('supplement_title','counterparty')):
            return self._refuse('admin_evidence_unresolved')
        view=port.read_admin_case(args['case_id'])
        case=view.get('case')
        if not isinstance(case,dict): return self._refuse('student_admin_unconfigured')
        if (case.get('case_id')!=args['case_id'] or
                (case.get('owner_ref'),case.get('scope'))!=(port.grant['owner_ref'],port.grant['scope'])):
            return self._refuse('authority_unavailable')
        if case.get('lifecycle')!='open': return self._refuse('case_closed')
        current=view.get('phase_context'); version=current['version'] if current is not None else 0
        if case.get('version')!=args['expected_case_version'] or version!=args['expected_phase_version']:
            return self._refuse('version_conflict')
        # Raw bodies/semantic classification are S-owned. This only validates
        # an ACTUAL authorized source readback, not proof of a running producer.
        return AdminCaseConsumer(port).call(operation,args)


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
