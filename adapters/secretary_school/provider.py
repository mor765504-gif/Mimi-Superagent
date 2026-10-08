"""Read-only Student Pack facade over the existing Moodle read port.

Providers return observations and existing capability contracts. No provider
has a Store, a command transport, an auth selector, or a Core business writer.
MoodleCorePort/SchoolBroker still perform their existing authority checks.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Protocol
from adapters.capability_contracts import CapabilityResult, MaterialRef, EvidenceItem
from adapters.moodle_gateway.contract import to_material_ref
from assisthub_core import contracts
from .identity import SchoolObjectRef, _text, school_source_event_id


@dataclass(frozen=True)
class SchoolObservation:
    ref: SchoolObjectRef
    category: str
    source_ref: dict
    revision: str | None
    data: dict
    material_refs: tuple[MaterialRef, ...] = ()
    evidence_items: tuple[EvidenceItem, ...] = ()

    def __post_init__(self):
        if not isinstance(self.ref, SchoolObjectRef) or not isinstance(self.data, dict):
            raise ValueError('school_observation_required')
        _text(self.category, 'category')
        if not isinstance(self.source_ref, dict) or not self.source_ref:
            raise ValueError('school_source_required')
        _text(self.revision, 'revision', nullable=True)
        for mat in self.material_refs:
            if not isinstance(mat, MaterialRef): raise ValueError('material_ref_required')
        for ev in self.evidence_items:
            if not isinstance(ev, EvidenceItem) or ev.material_ref not in self.material_refs:
                raise ValueError('evidence_material_mismatch')
        object.__setattr__(self, 'source_ref', deepcopy(self.source_ref))
        object.__setattr__(self, 'data', deepcopy(self.data))

    def to_dict(self):
        return dict(ref=self.ref.to_dict(), category=self.category,
                    source_ref=deepcopy(self.source_ref), revision=self.revision,
                    data=deepcopy(self.data), material_refs=[m.to_dict() for m in self.material_refs],
                    evidence_items=[e.to_dict() for e in self.evidence_items])

    def to_envelope(self,source,observed_at,*,coverage_gaps=()):
        """Actual source-ingest boundary, with generic identity and no writes.

        Source is selected by the host provider. Native IDs and all instance
        dimensions survive into the Core idempotency key, not just a dataclass.
        """
        return contracts.make_envelope(source,school_source_event_id(self.ref),'school_observation',
            {'school_observation':self.to_dict(),'coverage_gaps':list(coverage_gaps)},observed_at)


@dataclass(frozen=True)
class SchoolRead:
    status: str
    observations: tuple[SchoolObservation, ...] = ()
    gaps: tuple = ()
    job_ref: str | None = None
    raw: dict | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        self.capability_result.validate()

    @property
    def capability_result(self):
        return CapabilityResult(self.status,
            tuple(o.to_dict() for o in self.observations) or None,
            tuple(m.to_dict() for o in self.observations for m in o.material_refs),
            self.gaps, (), self.job_ref)

    def envelopes(self,source,observed_at):
        return [o.to_envelope(source,observed_at,coverage_gaps=self.gaps) for o in self.observations]


class SchoolProvider(Protocol):
    def read_courses(self) -> SchoolRead: ...
    def read_assignments(self, course_ref=None) -> SchoolRead: ...
    def read_deadlines(self, course_ref=None) -> SchoolRead: ...
    def read_timetable(self, course_ref=None) -> SchoolRead: ...
    def read_attendance(self, course_ref=None) -> SchoolRead: ...


class MoodleProvider:
    """Wrap search_moodle/read_moodle, preserving native namespace and gaps.

    term_ref/cohort_ref come from explicit host course configuration. A caller's
    reference is compared to the current host site/account; it never selects auth.
    Optional metadata is retained rather than inferred from titles or integer IDs.
    """
    def __init__(self, read_port, *, site_ref, account_ref, term_ref=None, cohort_ref=None,
                 query=None, observation_refs=None, freshness='cached'):
        SchoolObjectRef(site_ref, account_ref, term_ref, 'catalog', 'catalog', 'catalog', cohort_ref)
        self.port = read_port
        self.site_ref, self.account_ref = site_ref, account_ref
        self.term_ref, self.cohort_ref = term_ref, cohort_ref
        _text(query,'query',nullable=True)
        self.query = query
        if freshness not in ('cached','current','force'): raise ValueError('invalid_school_freshness')
        self.freshness=freshness
        self.observation_refs = deepcopy(observation_refs or {})
        if set(self.observation_refs)-{'timetable','attendance'}:
            raise ValueError('unsupported_school_read_category')
        for refs in self.observation_refs.values():
            for native in refs: self._ref(native)

    def _ref(self, native):
        ref = SchoolObjectRef.from_moodle_ref(native, term_ref=self.term_ref, cohort_ref=self.cohort_ref)
        if (ref.site_ref, ref.account_ref) != (self.site_ref, self.account_ref):
            raise ValueError('school_moodle_binding_mismatch')
        return ref

    def _call(self, name, args):
        response = self.port.call(name, args)
        contracts.validate_tool_response(response)
        if response['tool'] != name:
            raise ValueError('school_moodle_response_mismatch')
        return response

    @staticmethod
    def _state(response):
        status = response.get('capability_outcome')
        if status is None:
            status = {'ok':'ok', 'empty':'empty', 'unavailable':'unavailable',
                      'unknown':'unknown'}[response['status']]
        return status, tuple(response.get('coverage_gaps', ())), response.get('job_ref')

    def read_object(self, ref, *, category='assignment'):
        if not isinstance(ref, SchoolObjectRef): raise ValueError('school_ref_required')
        if (ref.term_ref, ref.cohort_ref) != (self.term_ref, self.cohort_ref):
            raise ValueError('school_moodle_instance_mismatch')
        self._ref(ref.to_moodle_ref())
        response = self._call('read_moodle', {'object_ref':ref.to_moodle_ref(), 'freshness':self.freshness})
        status, gaps, job = self._state(response)
        data = response.get('data')
        if status not in ('ok','partial') or not isinstance(data,dict):
            return SchoolRead(status, gaps=gaps, job_ref=job, raw=response)
        if data.get('object_ref') != ref.to_moodle_ref():
            return SchoolRead('partial', gaps=gaps+('school_moodle_response_identity_missing',), raw=response)
        mats = tuple(to_material_ref(e) for e in response.get('evidence', ()))
        content = deepcopy(data)
        content['official_compliance'] = False
        obs = SchoolObservation(ref,category,ref.to_moodle_ref(),data.get('revision'),content,mats)
        return SchoolRead(status,(obs,),gaps,job,response)

    def _catalog(self, category, course_ref=None):
        if self.query is None:
            return SchoolRead('unavailable',gaps=('moodle_catalog_query_required',))
        # Actual wire_cli uses module_type=assign, not a fabricated generic
        # assignment keyword. query matches course/name, so it is explicit.
        scope = {'kind':'assign'} if category=='assignment' else {}
        if self.term_ref is not None: scope['term'] = self.term_ref
        if course_ref is not None: scope['course'] = str(course_ref)
        response = self._call('search_moodle', {'query':self.query, 'scope':scope, 'freshness':self.freshness})
        status, gaps, job = self._state(response)
        data = response.get('data')
        if status not in ('ok','partial') or not isinstance(data, dict):
            return SchoolRead(status,gaps=gaps,job_ref=job,raw=response)
        catalog = data.get('catalog')
        if not isinstance(catalog, list):
            return SchoolRead('partial',gaps=gaps+('school_catalog_missing',),raw=response)
        observations = []; seen_courses=set()
        for entry in catalog:
            try:
                ref = self._ref(entry['object_ref'])
                if course_ref is not None and ref.course_ref != course_ref:
                    raise ValueError('school_course_mismatch')
                mats = tuple(to_material_ref(e) for e in entry.get('evidence_refs', ()))
                content = deepcopy(entry)
                content['official_compliance'] = False
                if category=='course':
                    if ref.course_ref in seen_courses: continue
                    seen_courses.add(ref.course_ref)
                    # Derive only the discovered course identity, never term,
                    # course metadata or an official status from activity text.
                    native=dict(ref.to_moodle_ref(),kind='course',object_id=ref.course_ref)
                    ref=self._ref(native)
                    content={'object_ref':native,'discovered_from':entry['object_ref'],
                             'official_compliance':False}
                observations.append(SchoolObservation(ref,category,entry['object_ref'],
                    entry.get('revision'),content,mats))
            except (ValueError,KeyError,TypeError):
                gaps += ('school_catalog_identity_or_evidence_unresolved',)
        if category=='course': gaps+=('moodle_course_metadata_not_exposed',)
        if gaps and status == 'ok': status = 'partial'
        # A declared catalog with no rows is empty only when there are no gaps.
        if not observations and status == 'ok': status = 'empty'
        return SchoolRead(status,tuple(observations),gaps,job,response)

    def read_courses(self): return self._catalog('course')
    def read_assignments(self, course_ref=None): return self._catalog('assignment',course_ref)

    def read_deadlines(self,course_ref=None,*,object_ref=None):
        """Read native G3 dates through the existing reference port, bounded.

        Preserve exact EvidenceRef/MaterialRef; unknown/local-only dates or
        incomplete coverage do not become a writable canonical deadline.
        An explicit SchoolObjectRef selects one object; omitted object_ref
        retains the existing catalog query and read budget.
        """
        from assisthub_core.tasks import parse_due
        if object_ref is None:
            catalog=self.read_assignments(course_ref)
            if catalog.status not in ('ok','partial'): return catalog
            refs=[entry.ref for entry in catalog.observations]
            gaps=list(catalog.gaps);status=catalog.status
        else:
            if not isinstance(object_ref,SchoolObjectRef): raise ValueError('school_ref_required')
            if course_ref is not None and (course_ref!=object_ref.course_ref or type(course_ref) is not type(object_ref.course_ref)):
                raise ValueError('school_course_mismatch')
            refs=[object_ref];gaps=[];status='ok'
        observations=[];job=None
        if len(refs)>16: gaps.append('moodle_deadline_read_budget')
        for ref in refs[:16]:
            result=self.read_object(ref)
            gaps.extend(result.gaps)
            if result.status not in ('ok','partial'):
                status=result.status;job=result.job_ref;continue
            if result.status=='partial' and status=='ok': status='partial'
            for observation in result.observations:
                try:
                    bundle=observation.data.get('content')
                    if not isinstance(bundle,dict) or not isinstance(bundle.get('assignment_ref'),dict):
                        raise ValueError('moodle_deadline_bundle_identity_missing')
                    components=[part for part in bundle.get('components',()) if part['name']=='dates']
                    if len(components)!=1 or components[0]['status']!='fetched' or not components[0]['evidence_refs']:
                        raise ValueError('moodle_deadline_dates_unresolved')
                    native=ref.to_moodle_ref();resolved=bundle['assignment_ref']
                    for ev in components[0]['evidence_refs']:
                        if ev['source_ref']!=native or ev['kind']!='web_snapshot' or ev['blob_ref']!='blob:'+ev['sha256']:
                            raise ValueError('moodle_deadline_dates_unresolved')
                    if resolved!=native:
                        # N1 keeps dated evidence bound to the requested CMID;
                        # the separately observed assignment instance is not an
                        # alias or a replacement for that source identity.
                        if (ref.kind!='course_module' or resolved.get('kind')!='assignment' or
                            set(resolved)!=set(native) or any(resolved[k]!=native[k] or type(resolved[k]) is not type(native[k])
                                for k in ('site_ref','account_ref','course_id')) or
                            any(ev.get('cmid')!=ref.object_id or type(ev.get('cmid')) is not type(ref.object_id) or
                                ev.get('module_instance_id')!=resolved['object_id'] or
                                type(ev.get('module_instance_id')) is not type(resolved['object_id'])
                                for ev in components[0]['evidence_refs'])):
                            raise ValueError('moodle_deadline_bundle_identity_missing')
                    value=components[0]['data']['due']['value']
                    due,_=parse_due(value)
                    if due is None: raise ValueError('moodle_deadline_due_unknown')
                    mats=tuple(to_material_ref(ev) for ev in components[0]['evidence_refs'])
                    data=dict(observation.data,due_at=due,deadline_role='lms',
                              deadline_audience='cohort' if ref.cohort_ref is not None else 'global')
                    observations.append(SchoolObservation(ref,'assignment',observation.source_ref,
                        observation.revision,data,mats))
                    if not bundle.get('coverage',{}).get('complete_within_scope'):
                        gaps.append('moodle_deadline_bundle_incomplete')
                except (ValueError,TypeError,KeyError):
                    gaps.append('moodle_deadline_dates_unresolved')
        if gaps and status=='ok': status='partial'
        if not observations and status=='ok': status='empty'
        return SchoolRead(status,tuple(observations),tuple(gaps),job)

    def _documents(self, category, course_ref):
        refs=self.observation_refs.get(category,())
        if not refs: return SchoolRead('unavailable',gaps=('moodle_'+category+'_refs_not_supplied',))
        observations=[]; gaps=[]; status='partial'; job=None
        for native in refs:
            ref=self._ref(native)
            if course_ref is not None and ref.course_ref!=course_ref: continue
            result=self.read_object(ref,category=category)
            observations.extend(result.observations);gaps.extend(result.gaps)
            if result.status in ('needs_authorization','unavailable','running','unknown'):
                status=result.status;job=result.job_ref
        gaps.append('moodle_'+category+'_semantic_extraction_required')
        return SchoolRead(status,tuple(observations),tuple(gaps),job)

    def read_timetable(self, course_ref=None): return self._documents('timetable',course_ref)
    def read_attendance(self, course_ref=None): return self._documents('attendance',course_ref)
