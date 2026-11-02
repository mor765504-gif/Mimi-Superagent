"""Pure Moodle common-field mapping and conservative Core projection."""
from collections.abc import Mapping
from dataclasses import fields
from .models import MaterialRef, CapabilityResult, require, text

CORE_STATUS_MAP = {
    'ok': 'ok', 'partial': 'unknown', 'empty': 'empty', 'unavailable': 'unavailable',
    'needs_authorization': 'unavailable', 'running': 'unknown', 'failed': 'unavailable',
    'unknown': 'unknown',
}
OBJECT_REF_FIELDS = frozenset(('site_ref', 'account_ref', 'course_id', 'kind', 'object_id'))


def _object_ref(ref):
    require(isinstance(ref, Mapping) and set(ref) == OBJECT_REF_FIELDS,
            'Moodle source_ref must be the serialized ObjectRef')
    for name in ('site_ref', 'account_ref', 'kind'):
        text(ref[name], 'ObjectRef.' + name, nullable=False)
    for name in ('course_id', 'object_id'):
        value = ref[name]
        require((type(value) is int and value > 0) or
                (isinstance(value, str) and bool(value.strip())), 'ObjectRef.' + name + ' required')


def moodle_evidence_ref_to_material_ref(evidence_ref: dict) -> MaterialRef:
    """Consume capability/v1 common-field profile, never create new IDs.

    Extra Moodle metadata is intentionally not a MaterialRef field. Optional
    cmid/module_instance_id are checked against the identified object namespace.
    """
    require(isinstance(evidence_ref, Mapping), 'Moodle EvidenceRef must be an object')
    common = {field.name for field in fields(MaterialRef)}
    allowed = common | {'cmid', 'module_instance_id', 'url', 'parser_version'}
    require(common <= set(evidence_ref) <= allowed, 'Moodle common fields missing or undeclared fields')
    ref = evidence_ref['source_ref']
    _object_ref(ref)
    for name in ('cmid', 'module_instance_id'):
        if name in evidence_ref and evidence_ref[name] is not None:
            require(type(evidence_ref[name]) is int and evidence_ref[name] > 0,
                    name + ' must be a positive integer or null')
    # These namespaces have separate meanings even if numerical IDs coincide.
    expected_field = {'course_module': 'cmid', 'assignment': 'module_instance_id'}.get(ref['kind'])
    if expected_field is not None and evidence_ref.get(expected_field) is not None:
        require(str(ref['object_id']) == str(evidence_ref[expected_field]),
                'ObjectRef.object_id disagrees with ' + expected_field)
    if expected_field is not None:
        other = 'cmid' if expected_field == 'module_instance_id' else 'module_instance_id'
        require(evidence_ref.get(expected_field) is not None or evidence_ref.get(other) is None,
                'cannot substitute ' + other + ' for ' + expected_field)
    return MaterialRef.from_dict({key: evidence_ref[key] for key in common})


def material_ref_to_moodle_evidence_ref(material_ref: MaterialRef) -> dict:
    """Project only shared fields; no guessed URL, parser version or secondary IDs."""
    require(isinstance(material_ref, MaterialRef), 'material_ref must be MaterialRef')
    material_ref.validate()
    _object_ref(material_ref.source_ref)
    return material_ref.to_dict()


def to_core_semantics(result: CapabilityResult) -> dict:
    """Keyword subset for Core make_tool_response; host supplies tool/as_of.

    No Core import (in particular, no socket client). Original business status,
    usage and job references remain under data or error.capability_result. The
    additive top-level outcome selects Core's response-only 1.1 envelope.
    """
    require(isinstance(result, CapabilityResult), 'result must be CapabilityResult')
    result.validate()
    payload = result.to_dict()
    status = CORE_STATUS_MAP[result.status]
    unavailable = status == 'unavailable'
    return {
        'status': status,
        'capability_outcome': result.status,
        'data': None if unavailable else {'capability_result': payload},
        'coverage_gaps': payload['gaps'],
        'pending_count': int(result.status == 'running'),
        'evidence': payload['evidence_refs'],
        'error': {'code': result.status, 'message': 'Capability ' + result.status,
                  'capability_result': payload} if unavailable else None,
    }
