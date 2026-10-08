"""Consume adopted PDF/image/text derivation outputs; no OCR, auth or writes.

The intake/multimodal host supplies the exact MaterialRef and EvidenceItems.
Facts remain reviewable observations, never official/compliance assertions.
"""
from copy import deepcopy
from adapters.capability_contracts import MaterialRef, EvidenceItem
from .identity import SchoolObjectRef
from .provider import SchoolObservation, SchoolRead


class ManualProvider:
    def __init__(self, ref, material_ref, evidence_items, *, category='document', facts=None):
        if not isinstance(ref, SchoolObjectRef) or not isinstance(material_ref,MaterialRef):
            raise ValueError('manual_refs_required')
        if not (material_ref.mime == 'application/pdf' or
                material_ref.mime.startswith(('image/','text/'))):
            raise ValueError('manual_material_unsupported')
        items = tuple(evidence_items)
        if not items or any(not isinstance(e,EvidenceItem) or e.material_ref != material_ref for e in items):
            raise ValueError('manual_evidence_required')
        facts = {} if facts is None else deepcopy(facts)
        if not isinstance(facts,dict) or {'official','official_compliance','owner_ref','scope','request_key'} & facts.keys():
            raise ValueError('manual_facts_cannot_grant_authority')
        self.ref, self.category = ref, category
        self.observation = SchoolObservation(ref,category,dict(material_ref.to_dict()['source_ref']),
            material_ref.revision,dict(facts,official=False,official_compliance=False),
            (material_ref,),items)

    def _read(self, category, course_ref=None):
        if category != self.category:
            return SchoolRead('unavailable',gaps=('manual_category_not_supplied',))
        if course_ref is not None and course_ref != self.ref.course_ref:
            return SchoolRead('unavailable',gaps=('manual_course_not_supplied',))
        return SchoolRead('ok',(self.observation,))

    def read_material(self): return SchoolRead('ok',(self.observation,))
    def read_courses(self): return self._read('course')
    def read_assignments(self, course_ref=None): return self._read('assignment',course_ref)
    def read_deadlines(self, course_ref=None): return self._read('assignment',course_ref)
    def read_timetable(self, course_ref=None): return self._read('timetable',course_ref)
    def read_attendance(self, course_ref=None): return self._read('attendance',course_ref)
