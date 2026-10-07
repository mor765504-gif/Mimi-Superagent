"""Offline moodle-gateway/v1 validation and F0 projection.

JSON shapes mirror contracts.mjs and the shared fixture. Unknown scalars are
explicit null. Calendar intervals are inclusive ISO dates. Coverage is
{scope, items:[{name,status}], complete_within_scope}; components are
{name,status,data,evidence_refs}. No auth, provider I/O or Core writes occur here.
"""
import copy
from datetime import date, datetime
import re
from urllib.parse import urlsplit, parse_qsl
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from adapters.capability_contracts import CapabilityResult, ContractError, MaterialRef
from adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref
from adapters.capability_contracts.models import json_value, require, text

PROTOCOL_VERSION = 'moodle-gateway/v1'
OUTCOMES = ('ok', 'partial', 'empty', 'login_required', 'denied', 'unavailable')
OPERATIONS = ('probe', 'catalog', 'read', 'bundle', 'changes')
COVERAGE_STATUSES = ('fetched', 'explicitly_absent', 'inaccessible', 'not_checked',
                     'budget_exceeded', 'parse_failed', 'external_handoff')
CAPABILITY_OUTCOMES = ('supported', 'unsupported', 'denied', 'login_required', 'transient', 'unverified')
OUTCOME_STATUS_MAP = {'ok': 'ok', 'partial': 'partial', 'empty': 'empty',
                      'login_required': 'needs_authorization', 'denied': 'unavailable',
                      'unavailable': 'unavailable'}
AUTH_ERROR_CODES = frozenset(('permission_denied', 'http_forbidden', 'signed_url_rejected',
                             'login_required', 'session_expired', 'invalidsesskey', 'auth_unavailable'))


def _shape(value, required, optional=()):
    require(isinstance(value, dict), 'expected JSON object')
    require(set(required) <= set(value) <= set(required) | set(optional), 'fields mismatch')


def _text(value, nullable=False):
    text(value, 'value', nullable=nullable)


def _positive(value):
    require(type(value) is int and 0 < value <= 2**53 - 1, 'expected safe positive integer')


def _id(value):
    if isinstance(value, str):
        _text(value)
    else:
        _positive(value)


def _array(value, check=None):
    require(isinstance(value, list), 'expected JSON array')
    if check:
        for item in value:
            check(item)


def _one_of(value, choices):
    require(isinstance(value, str) and value in choices, 'unknown enum value')


def _date(value):
    require(isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value, re.ASCII), 'expected ISO date')
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ContractError('invalid date') from exc


def _timestamp(value, nullable=False):
    if value is None and nullable:
        return
    require(isinstance(value, str) and re.fullmatch(
        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value, re.ASCII),
        'expected timestamp with timezone')
    if not value.endswith('Z'):
        require(int(value[-5:-3]) < 24 and int(value[-2:]) < 60, 'invalid timezone offset')
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ContractError('invalid timestamp') from exc


def _safe_url(value):
    if value is None:
        return
    _text(value)
    try:
        url = urlsplit(value)
        require(url.scheme in ('http', 'https') and bool(url.hostname) and
                url.username is None and url.password is None, 'URL must be credential-free HTTP(S)')
        url.port
    except ValueError as exc:
        raise ContractError('invalid URL') from exc
    secret = re.compile(r'^(sesskey|wstoken|token|access_token|refresh_token|authorization|cookie|password|api_key|key|signature|sig|x-amz-.+|x-goog-.+)$', re.I)
    require(not any(secret.fullmatch(key) for key, _ in parse_qsl(url.query, keep_blank_values=True))
            and not url.fragment, 'URL must be stripped of credentials/fragments')


def _object_ref(value):
    _shape(value, ('site_ref', 'account_ref', 'course_id', 'kind', 'object_id'))
    for key in ('site_ref', 'account_ref', 'kind'):
        _text(value[key])
    _id(value['course_id'])
    _id(value['object_id'])


def _evidence_ref(value):
    _shape(value, ('source_ref', 'revision', 'sha256', 'mime', 'original_name', 'blob_ref',
                   'fetched_at', 'locators', 'kind', 'cmid', 'module_instance_id', 'url', 'parser_version'))
    _object_ref(value['source_ref'])
    # Delegate the common fields, locators and namespace mapping to F0.
    moodle_evidence_ref_to_material_ref(value)
    _timestamp(value['fetched_at'])
    _array(value['locators'])
    for key in ('cmid', 'module_instance_id'):
        if value.get(key) is not None:
            _positive(value[key])
    if 'url' in value:
        _safe_url(value['url'])
    if 'parser_version' in value:
        _text(value['parser_version'], True)


def _interval(value):
    _date(value['start_date'])
    _date(value['end_date'])
    require(value['start_date'] <= value['end_date'], 'reversed calendar interval')


def _teaching_calendar(value):
    _shape(value, ('period', 'timezone', 'revision', 'weeks', 'explicit_breaks', 'evidence_refs'))
    for key in ('period', 'timezone', 'revision'):
        _text(value[key])
    try:
        ZoneInfo(value['timezone'])
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ContractError('unknown timezone') from exc
    def week(item):
        _shape(item, ('week', 'start_date', 'end_date'))
        _positive(item['week'])
        _interval(item)
    def explicit_break(item):
        _shape(item, ('start_date', 'end_date', 'evidence_refs'))
        _interval(item)
        _array(item['evidence_refs'], _evidence_ref)
        require(bool(item['evidence_refs']), 'break requires evidence')
    _array(value['weeks'], week)
    _array(value['explicit_breaks'], explicit_break)
    require(len({item['week'] for item in value['weeks']}) == len(value['weeks']), 'duplicate teaching week')
    intervals = sorted(value['weeks'] + value['explicit_breaks'], key=lambda item: item['start_date'])
    for previous, current in zip(intervals, intervals[1:]):
        require(previous['end_date'] < current['start_date'], 'overlapping calendar intervals')
    _array(value['evidence_refs'], _evidence_ref)


def _coverage_entry(value):
    _shape(value, ('name', 'status'))
    _text(value['name'])
    _one_of(value['status'], COVERAGE_STATUSES)


def _resolved(value):
    return value['status'] in ('fetched', 'explicitly_absent')


def _coverage(value):
    _shape(value, ('scope', 'items', 'complete_within_scope'))
    _text(value['scope'])
    _array(value['items'], _coverage_entry)
    require(type(value['complete_within_scope']) is bool, 'complete flag must be boolean')
    require(len({item['name'] for item in value['items']}) == len(value['items']), 'duplicate coverage item')
    require(not value['complete_within_scope'] or
            (bool(value['items']) and all(_resolved(item) for item in value['items'])), 'coverage gaps prevent complete')


def _assignment_ref(value):
    _object_ref(value)
    _one_of(value['kind'], ('assignment', 'course_module'))


def _bundle(value):
    _shape(value, ('assignment_ref', 'components', 'evidence_refs', 'attachments', 'rubric',
                   'related_notices', 'conflicts', 'missing_items', 'coverage', 'as_of'), ('identity_note',))
    _assignment_ref(value['assignment_ref'])
    if value['assignment_ref']['kind'] == 'course_module':
        require(value.get('identity_note') == 'module_instance_id_unresolved',
                'module identity requires unresolved instance note')
    else:
        require('identity_note' not in value, 'instance identity cannot carry unresolved module note')
    def component(item):
        _shape(item, ('name', 'status', 'data', 'evidence_refs'))
        _text(item['name'])
        _one_of(item['status'], COVERAGE_STATUSES)
        _array(item['evidence_refs'], _evidence_ref)
        require(item['status'] != 'fetched' or bool(item['evidence_refs']), 'fetched requires material evidence')
        require(item['status'] != 'explicitly_absent' or
                (item['data'] is None and not item['evidence_refs']), 'absent component cannot contain material')
    _array(value['components'], component)
    _array(value['evidence_refs'], _evidence_ref)
    _array(value['attachments'], _evidence_ref)
    require(value['rubric'] is None or isinstance(value['rubric'], dict), 'rubric must be structured object or null')
    for key in ('related_notices', 'conflicts', 'missing_items'):
        _array(value[key])
    _coverage(value['coverage'])
    _timestamp(value['as_of'], True)
    require(len({item['name'] for item in value['components']}) == len(value['components']), 'duplicate component')
    for item in value['components']:
        require(any(entry['name'] == item['name'] and entry['status'] == item['status']
                    for entry in value['coverage']['items']), 'component coverage mismatch')
    require(not value['coverage']['complete_within_scope'] or
            all(any(item['name'] == entry['name'] for item in value['components'])
                for entry in value['coverage']['items']), 'complete coverage requires every source component')
    require(not value['coverage']['complete_within_scope'] or
            (not value['conflicts'] and not value['missing_items']), 'unresolved missing/conflicting items prevent complete')


def _capability_record(value):
    _shape(value, ('site_ref', 'account_ref', 'surface', 'transport', 'function_or_route',
                   'outcome', 'observed_at', 'parser_version', 'evidence_ref'))
    for key in ('site_ref', 'account_ref', 'surface', 'transport', 'function_or_route'):
        _text(value[key])
    _one_of(value['outcome'], CAPABILITY_OUTCOMES)
    _timestamp(value['observed_at'], True)
    _text(value['parser_version'], True)
    if value['evidence_ref'] is not None:
        _evidence_ref(value['evidence_ref'])
    require(value['outcome'] == 'unverified' or value['observed_at'] is not None, 'observed outcome requires timestamp')


def _header(value):
    require(value['protocol_version'] == PROTOCOL_VERSION, 'unknown protocol version')
    _text(value['request_id'])


def _embedded(value):
    if isinstance(value, list):
        for item in value:
            _embedded(item)
    elif isinstance(value, dict):
        if 'assignment_ref' in value and 'components' in value:
            _bundle(value)
            return
        for key, child in value.items():
            if child is not None and key == 'assignment_ref':
                _assignment_ref(child)
            elif child is not None and key in ('object_ref', 'source_ref'):
                _object_ref(child)
            elif child is not None and key == 'bundle':
                _bundle(child)
            elif child is not None and key == 'calendar':
                _teaching_calendar(child)
            else:
                _embedded(child)


def _gateway_request(value):
    _shape(value, ('protocol_version', 'request_id', 'operation', 'params'))
    _header(value)
    _one_of(value['operation'], OPERATIONS)
    require(isinstance(value['params'], dict), 'params must be object')
    _embedded(value['params'])


def _gateway_result(value):
    _shape(value, ('protocol_version', 'request_id', 'outcome', 'data', 'coverage_gaps', 'evidence', 'error'))
    _header(value)
    _one_of(value['outcome'], OUTCOMES)
    def gap(item):
        _coverage_entry(item)
        require(not _resolved(item), 'resolved entry is not a gap')
    _array(value['coverage_gaps'], gap)
    _array(value['evidence'], _evidence_ref)
    _embedded(value['data'])
    if value['error'] is not None:
        _shape(value['error'], ('code', 'message'), ('details',))
        _text(value['error']['code'])
        _text(value['error']['message'])
    success = value['outcome'] in ('ok', 'empty', 'partial')
    require(not success or value['error'] is None, 'success/empty cannot conceal error')
    require(success or (value['data'] is None and value['error'] is not None), 'failure must carry error and null data')
    require(value['outcome'] not in ('ok', 'empty') or not value['coverage_gaps'], 'ok/empty cannot carry coverage gaps')
    require(value['outcome'] != 'partial' or bool(value['coverage_gaps']), 'partial requires coverage gap')
    require(value['outcome'] != 'empty' or value['data'] is None or value['data'] == [] or value['data'] == {}, 'empty cannot carry content')
    def check_complete(data):
        if isinstance(data, list):
            for item in data:
                check_complete(item)
        elif isinstance(data, dict):
            if 'assignment_ref' in data and 'components' in data:
                require(value['outcome'] != 'ok' or data['coverage']['complete_within_scope'], 'incomplete bundle cannot be ok')
            for item in data.values():
                check_complete(item)
    check_complete(value['data'])


_VALIDATORS = {'ObjectRef': _object_ref, 'EvidenceRef': _evidence_ref,
               'TeachingCalendar': _teaching_calendar, 'Bundle': _bundle,
               'CapabilityRecord': _capability_record, 'GatewayRequest': _gateway_request,
               'GatewayResult': _gateway_result}


def validate_contract(type_name: str, payload: dict) -> dict:
    """Validate trusted adapter JSON and return an independent copy, not authority."""
    require(isinstance(type_name, str) and type_name in _VALIDATORS, 'unknown contract type')
    json_value(payload)
    _VALIDATORS[type_name](payload)
    return copy.deepcopy(payload)


def validate_object_ref(payload: dict) -> dict:
    return validate_contract('ObjectRef', payload)


def validate_evidence_ref(payload: dict) -> dict:
    return validate_contract('EvidenceRef', payload)


def validate_teaching_calendar(payload: dict) -> dict:
    return validate_contract('TeachingCalendar', payload)


def validate_bundle(payload: dict) -> dict:
    return validate_contract('Bundle', payload)


def validate_capability_record(payload: dict) -> dict:
    return validate_contract('CapabilityRecord', payload)


def validate_request(payload: dict) -> dict:
    return validate_contract('GatewayRequest', payload)


def validate_result(payload: dict) -> dict:
    return validate_contract('GatewayResult', payload)


def to_material_ref(payload: dict) -> MaterialRef:
    return moodle_evidence_ref_to_material_ref(validate_evidence_ref(payload))


def to_capability_result(payload: dict) -> CapabilityResult:
    """Keep the gateway envelope in data; F0 empty must retain genuinely empty data.

    Gap statuses map conservatively to unknown; authorization and unavailability
    retain their more specific status even when also accompanied by gaps. I0
    retains the original empty envelope if it needs request/protocol metadata.
    """
    result = validate_result(payload)
    status = OUTCOME_STATUS_MAP[result['outcome']]
    # Denied also covers invalid references, scope/route checks and policy
    # refusals. Only observed authentication/permission causes ask for login.
    if result['outcome'] == 'denied' and result['error']['code'] in AUTH_ERROR_CODES:
        status = 'needs_authorization'
    data = None if status == 'empty' else result
    return CapabilityResult(status, data, tuple(result['evidence']),
                            tuple(result['coverage_gaps']), (), None)
