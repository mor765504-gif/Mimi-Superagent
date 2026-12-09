"""Evidence-bound cohort deadline candidates for the exact D10 S port.

Pure construction only. No latest-arrival rule, task mutation, source ingestion
or assumption that S2 is installed. A host readback must bind actual source
payload/key/version/hash. It supplies the current task identity/version and its
explicit school mapping; historical request keys are never used as provenance.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import json
from assisthub_core import contracts as c
from assisthub_core.tasks import parse_due
from .identity import SchoolObjectRef, school_source_event_id
from .provider import SchoolObservation

_ROLES={'lms':0,'extension':1,'interpreted':2,'manual':2}


def _source_ref(observation, row):
    if not isinstance(observation,SchoolObservation) or not isinstance(row,dict):
        raise ValueError('deadline_source_readback_required')
    try:
        payload=json.loads(row['payload_json'])
        version=row['version'];source=row['source'];key=row['idempotency_key']
        if type(version) is not int or version<1 or source not in c.SOURCES:
            raise ValueError('deadline_source_version_invalid')
        if not isinstance(key,str) or key!=c.idempotency_key(source,row['source_event_id']):
            raise ValueError('deadline_source_identity_mismatch')
        if c.content_hash(payload)!=row['content_hash']:
            raise ValueError('deadline_source_hash_mismatch')
        if 'school_observation' in payload:
            if payload['school_observation']!=observation.to_dict():
                raise ValueError('deadline_source_observation_mismatch')
        else:
            # Compatibility mapper remains the documented CMID producer. Only
            # its explicit opt-in SchoolObjectRef can be bound here, never an
            # inferred term/cohort or integer namespace.
            if (source!='moodle' or row['kind']!='assignment' or
                payload.get('school_object_ref')!=observation.ref.to_dict() or
                observation.ref.kind!='course_module' or
                row['source_event_id'] not in (str(observation.ref.object_id),school_source_event_id(observation.ref)) or
                payload.get('course_external_id')!=observation.ref.course_ref or
                observation.source_ref!=observation.ref.to_moodle_ref() or
                observation.data!={'due_at':row['occurred_at'],'deadline_role':'lms','deadline_audience':'global'}):
                raise ValueError('deadline_source_binding_missing')
        if observation.category!='assignment': raise ValueError('deadline_assignment_required')
        role=observation.data.get('deadline_role');audience=observation.data.get('deadline_audience')
        if role not in _ROLES or audience not in ('global','cohort','unresolved'):
            raise ValueError('deadline_source_semantics_required')
        if audience=='global' and observation.ref.cohort_ref is not None:
            raise ValueError('global_deadline_cannot_claim_cohort')
        if audience=='cohort' and observation.ref.cohort_ref is None:
            raise ValueError('cohort_deadline_requires_identity')
        due,kind=parse_due(observation.data.get('due_at'))
        if due is None: raise ValueError('deadline_due_unknown')
        return {'source':source,'idempotency_key':key,'version':version,'content_hash':row['content_hash']}
    except (KeyError,TypeError,json.JSONDecodeError) as exc:
        raise ValueError('deadline_source_readback_invalid') from exc


@dataclass(frozen=True)
class DeadlineEvidence:
    observation: SchoolObservation
    source_event: dict = field(repr=False)

    def __post_init__(self):
        _source_ref(self.observation,self.source_event)
        object.__setattr__(self,'source_event',deepcopy(self.source_event))

    @classmethod
    def from_source_event(cls, observation, source_event):
        return cls(observation,source_event)

    @property
    def observation_ref(self): return _source_ref(self.observation,self.source_event)


@dataclass(frozen=True)
class DeadlineTarget:
    ref: SchoolObjectRef
    task_id: str
    version: int
    due_at: str | None
    deadline_authority: str

    def __post_init__(self):
        if not isinstance(self.ref,SchoolObjectRef): raise ValueError('deadline_target_ref_required')
        c._nonblank(self.task_id,'task_id');c._positive_version(self.version)
        parse_due(self.due_at)
        if self.deadline_authority not in ('unknown','lms','interpreted','manual'):
            raise ValueError('deadline_target_authority_unknown')

    @classmethod
    def from_task(cls, ref, task, *, deadline_authority='unknown'):
        if task.get('status')!='open': raise ValueError('deadline_target_not_open')
        return cls(ref,task['task_id'],task['version'],task['due_at'],deadline_authority)


@dataclass(frozen=True)
class DeadlineCandidate:
    target: DeadlineTarget
    evidence_refs: tuple
    effects: tuple
    unresolved: tuple
    proposal: dict | None


def build_deadline_candidate(target, evidence, *, request_key, owner_ref='legacy', scope='shared'):
    """Host-only producer. Exact source/course/object/cohort and CAS intent.

    Global evidence applies to explicitly mapped cohorts; a cohort extension
    applies only to that cohort. Unknown term/audience and equal-priority
    contradictory due values stay unresolved. Unknown historical authority or
    protected interpreted/manual due cannot be replaced by an old LMS value.
    S, when integrated, re-resolves freshness/authority and every CAS atomically.
    """
    if not isinstance(target,DeadlineTarget): raise ValueError('deadline_target_required')
    c.validate_host_binding(owner_ref,scope);c.validate_request_key(request_key)
    matched=[]; unresolved=set(); all_refs=[]
    if (owner_ref,scope)!=('legacy','shared'): unresolved.add('task_authority_unavailable')
    if target.ref.term_ref is None: unresolved.add('target_term_unresolved')
    dimensions=('site_ref','account_ref','course_ref','kind','object_id')
    for item in evidence:
        if not isinstance(item,DeadlineEvidence): raise ValueError('deadline_evidence_required')
        source=item.observation_ref  # Revalidate even if a caller mutated data.
        ref=item.observation.ref
        if any(getattr(ref,k)!=getattr(target.ref,k) for k in dimensions): continue
        if ref.term_ref is not None and target.ref.term_ref is not None and ref.term_ref!=target.ref.term_ref: continue
        all_refs.append(source)
        if json.loads(item.source_event['payload_json']).get('coverage_gaps'):
            unresolved.add('source_coverage_incomplete');continue
        audience=item.observation.data['deadline_audience']
        if ref.term_ref is None or target.ref.term_ref is None:
            unresolved.add('source_term_unresolved');continue
        if audience=='unresolved': unresolved.add('source_cohort_unresolved');continue
        if audience=='cohort':
            if target.ref.cohort_ref is None: unresolved.add('target_cohort_unresolved');continue
            if ref.cohort_ref!=target.ref.cohort_ref: continue
        matched.append(item)
    if not matched: unresolved.add('no_bound_deadline_evidence')
    selected=[];due=None
    if matched:
        rank=max(_ROLES[e.observation.data['deadline_role']] for e in matched)
        selected=[e for e in matched if _ROLES[e.observation.data['deadline_role']]==rank]
        values={parse_due(e.observation.data['due_at'])[0] for e in selected}
        if len(values)!=1: unresolved.add('competing_deadline_evidence')
        else: due=values.pop()
        if rank==0 and target.deadline_authority!='lms' and due!=target.due_at:
            unresolved.add('lms_cannot_override_'+target.deadline_authority)
    refs={c.canonical_json(r):r for r in (e.observation_ref for e in selected)}
    if unresolved:
        refs={c.canonical_json(r):r for r in all_refs}
        return DeadlineCandidate(target,tuple(refs[k] for k in sorted(refs)),(),tuple(sorted(unresolved)),None)
    refs=tuple(refs[k] for k in sorted(refs))
    if due==target.due_at: return DeadlineCandidate(target,refs,(),(),None)
    effect={'type':'reschedule_task','args':{'task_id':target.task_id,'due':due,'expected_version':target.version}}
    c.validate_interpretation_effect(effect)
    proposal={'request_key':request_key,'proposal_hash':'0'*64,'observation_refs':list(refs),
              'expected_versions':[{'object_kind':'task','object_id':target.task_id,'version':target.version}],
              'effects':[effect]}
    proposal['proposal_hash']=c.interpretation_proposal_hash(proposal)
    proposal=c.validate_interpretation_proposal(proposal)
    return DeadlineCandidate(target,refs,(deepcopy(effect),),(),proposal)
