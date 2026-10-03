"""Offline Moodle gateway protocol consumer; no transport or Core writes."""
from .contract import (
    PROTOCOL_VERSION, OUTCOMES, OPERATIONS, COVERAGE_STATUSES,
    CAPABILITY_OUTCOMES, OUTCOME_STATUS_MAP, ContractError,
    validate_contract, validate_object_ref, validate_evidence_ref,
    validate_teaching_calendar, validate_bundle, validate_capability_record,
    validate_request, validate_result, to_material_ref, to_capability_result,
)

__all__ = [
    'PROTOCOL_VERSION', 'OUTCOMES', 'OPERATIONS', 'COVERAGE_STATUSES',
    'CAPABILITY_OUTCOMES', 'OUTCOME_STATUS_MAP', 'ContractError',
    'validate_contract', 'validate_object_ref', 'validate_evidence_ref',
    'validate_teaching_calendar', 'validate_bundle', 'validate_capability_record',
    'validate_request', 'validate_result', 'to_material_ref', 'to_capability_result',
]
