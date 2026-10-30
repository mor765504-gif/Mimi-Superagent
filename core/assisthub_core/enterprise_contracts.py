"""C-A v1 exchange shape only; no authentication, policy or production binding.

Identity and decisions must originate from a trusted authority. Validation alone
never authenticates a caller. Consumers must bind the entire request to the
response and act only on an explicit allow.
"""
from copy import deepcopy
from .contracts import ContractError

CA_VERSION = 'c-a/1.0'


def _fields(value, names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise ContractError('C-A fields mismatch')


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def validate_ca_request(request):
    _fields(request, ('version', 'customer', 'principal', 'object', 'action'))
    if request['version'] != CA_VERSION:
        raise ContractError('unsupported C-A version')
    _fields(request['customer'], ('id',))
    _fields(request['principal'], ('id',))
    _fields(request['object'], ('kind', 'id'))
    if not all(_text(x) for x in (request['customer']['id'], request['principal']['id'],
                                  request['object']['kind'], request['object']['id'], request['action'])):
        raise ContractError('invalid C-A reference')
    return request


def validate_ca_response(response):
    _fields(response, ('version', 'request', 'outcome', 'reason'))
    if response['version'] != CA_VERSION:
        raise ContractError('unsupported C-A version')
    validate_ca_request(response['request'])
    if response['outcome'] not in ('allow', 'deny', 'failure', 'unknown'):
        raise ContractError('invalid C-A outcome')
    if response['outcome'] == 'allow':
        if response['reason'] is not None:
            raise ContractError('allow must not carry a reason')
    elif not _text(response['reason']):
        raise ContractError('non-allow requires reason')
    return response


def make_ca_response(request, outcome, reason=None):
    response = dict(version=CA_VERSION, request=deepcopy(request), outcome=outcome, reason=reason)
    validate_ca_response(response)
    return response


def fixture_matches_allow(request, response):
    """Fail closed for malformed, mismatched and non-allow responses.

    Fixture matching only: this is not an authorization decision. A real
    consumer needs a trusted live authority at the effect boundary. Its
    decision and effect must be atomic with respect to expiry, revocation
    and authority replacement; no such production interface is defined here.
    """
    try:
        validate_ca_request(request)
        validate_ca_response(response)
        return response['request'] == request and response['outcome'] == 'allow'
    except (ContractError, TypeError, KeyError):
        return False

# Provisional exchange fragments only; validation does not establish authority,
# persistence, factual verification, or production integration.
from decimal import Decimal, InvalidOperation
from typing import TypedDict, Optional, List


class FinancialCell(TypedDict):
    document_id: str
    revision: str
    page: int
    table: int
    row: int
    column: int
    text: str
    verification_status: str


class FinancialFactPayload(TypedDict):
    value: Optional[str]
    currency: str
    unit: str
    period: str


class TranscriptSegment(TypedDict):
    text: str
    start_ms: int
    end_ms: int


class TranscriptPayload(TypedDict):
    transcript_id: str
    revision: int
    segments: List[TranscriptSegment]


def validate_cf_cell(cell):
    _fields(cell, ('document_id', 'revision', 'page', 'table', 'row', 'column', 'text', 'verification_status'))
    if not all(_text(cell[k]) for k in ('document_id', 'revision')) or not isinstance(cell['text'], str):
        raise ContractError('invalid cell text or identity')
    if any(type(cell[k]) is not int or cell[k] < 1 for k in ('page', 'table', 'row', 'column')):
        raise ContractError('invalid cell coordinates')
    if cell['verification_status'] != 'unverified':
        raise ContractError('extraction is not verified fact')
    return cell


def validate_cf_fact(fact):
    _fields(fact, ('value', 'currency', 'unit', 'period'))
    if not all(_text(fact[k]) for k in ('currency', 'unit', 'period')):
        raise ContractError('invalid fact dimensions')
    value = fact['value']
    if value is not None:
        if not isinstance(value, str) or not _text(value):
            raise ContractError('value must be a decimal string or null')
        try:
            if not Decimal(value).is_finite():
                raise ContractError('nonfinite value')
        except InvalidOperation as exc:
            raise ContractError('invalid decimal') from exc
    return fact


def validate_cm_transcript(payload):
    _fields(payload, ('transcript_id', 'revision', 'segments'))
    if not _text(payload['transcript_id']) or type(payload['revision']) is not int or payload['revision'] < 1 or not isinstance(payload['segments'], list):
        raise ContractError('invalid transcript')
    previous = -1
    for segment in payload['segments']:
        _fields(segment, ('text', 'start_ms', 'end_ms'))
        start, end = segment['start_ms'], segment['end_ms']
        if not isinstance(segment['text'], str) or not segment['text'].strip() or type(start) is not int or type(end) is not int or start < previous or end < start:
            raise ContractError('invalid transcript segment')
        previous = start
    return payload


def validate_fragment_result(result, version, validate_payload):
    _fields(result, ('version', 'outcome', 'payload', 'reason'))
    if result['version'] != version or result['outcome'] not in ('success', 'denial', 'failure', 'unknown', 'conflict'):
        raise ContractError('invalid fragment result')
    if result['outcome'] == 'success':
        if result['reason'] is not None:
            raise ContractError('success has no reason')
        validate_payload(result['payload'])
    elif result['payload'] is not None or not _text(result['reason']):
        raise ContractError('non-success requires reason and no payload')
    return result

# C-B is a fixture exchange, not a browser implementation or authority.
# browser_capture provides observation, click input and context close; the
# takeover/release ports below are prospective and require an actual adapter.
CB_VERSION = 'c-b/1.0'
CB_OPERATIONS = ('observe', 'input', 'takeover', 'release', 'close')


class BrowserSessionRef(TypedDict):
    customer_domain: str
    identity: str
    profile_ref: str
    runtime_instance: str
    generation: int
    control_owner: str


def validate_browser_session_ref(ref):
    _fields(ref, ('customer_domain', 'identity', 'profile_ref', 'runtime_instance',
                  'generation', 'control_owner'))
    if not all(_text(ref[k]) for k in ('customer_domain', 'identity', 'profile_ref',
                                       'runtime_instance', 'control_owner')):
        raise ContractError('invalid browser session reference')
    if type(ref['generation']) is not int or ref['generation'] < 1:
        raise ContractError('invalid browser generation')
    return ref


# Operational fixture only. Opaque syntax and reason codes reduce accidental
# disclosure; they cannot detect arbitrary secrets or prove host confidentiality.
# A real authority must fence the check and effect atomically.
import re

_CB_OPAQUE = re.compile(r'opaque:[0-9a-f]{32}\Z')
CB_REASON_CODES = frozenset(('not_owner', 'already_owner', 'closed', 'stale', 'unavailable'))


def validate_cb_operational_request(request):
    _fields(request, ('operation', 'actor', 'session', 'closed'))
    if request['operation'] not in CB_OPERATIONS or not isinstance(request['actor'], str) or not _CB_OPAQUE.fullmatch(request['actor']):
        raise ContractError('invalid operation or actor')
    if type(request['closed']) is not bool:
        raise ContractError('invalid closed precondition')
    ref = request['session']
    validate_browser_session_ref(ref)
    if any(not _CB_OPAQUE.fullmatch(ref[k]) for k in ('customer_domain', 'identity', 'profile_ref', 'runtime_instance', 'control_owner')):
        raise ContractError('invalid opaque reference')
    return request



def validate_cb_result(result, expected_request):
    """Validate the entire request binding and legal fixture transition."""
    validate_cb_operational_request(expected_request)
    _fields(result, ('version', 'request', 'outcome', 'reason', 'session', 'closed'))
    if result['version'] != CB_VERSION or result['request'] != expected_request:
        raise ContractError('mismatched browser request')
    validate_cb_operational_request(result['request'])
    validate_browser_session_ref(result['session'])
    if type(result['closed']) is not bool:
        raise ContractError('invalid closed state')
    req = expected_request
    op, actor, ref = req['operation'], req['actor'], req['session']
    denial = ('closed' if req['closed'] else
              'not_owner' if op in ('input', 'release', 'close') and actor != ref['control_owner'] else
              'already_owner' if op == 'takeover' and actor == ref['control_owner'] else None)
    outcome, reason = result['outcome'], result['reason']
    if outcome not in ('success', 'denial', 'failure', 'unknown'):
        raise ContractError('invalid outcome')
    if outcome == 'success':
        if reason is not None or denial:
            raise ContractError('illegal success')
        expected = deepcopy(ref)
        closed = False
        if op == 'takeover':
            expected['control_owner'] = actor
            expected['generation'] += 1
        elif op == 'release':
            expected['control_owner'] = ref['identity']
            expected['generation'] += 1
        elif op == 'close':
            expected['generation'] += 1
            closed = True
        if result['session'] != expected or result['closed'] != closed:
            raise ContractError('illegal transition')
    else:
        if reason not in CB_REASON_CODES:
            raise ContractError('invalid reason code')
        if outcome == 'denial' and (not denial or reason != denial):
            raise ContractError('illegal denial')
        if outcome in ('failure', 'unknown') and reason not in ('stale', 'unavailable'):
            raise ContractError('invalid failure reason')
        if result['session'] != ref or result['closed'] != req['closed']:
            raise ContractError('unconfirmed transition')
    return result

def cb_fixture_operation(authority, request):
    """Exercise a fake trusted-current authority port; no real effect is made.

    The port's current() returns (reference, closed); apply() records a new
    reference and closed flag. This sequential fake does not establish atomicity.
    """
    validate_cb_operational_request(request)
    current, closed = authority.current()
    validate_browser_session_ref(current)
    if current != request['session'] or closed != request['closed']:
        raise ContractError('stale session')
    op, actor = request['operation'], request['actor']
    owner = current['control_owner']
    reason = None
    if closed:
        reason = 'closed'
    elif op in ('input', 'release', 'close') and actor != owner:
        reason = 'not_owner'
    elif op == 'takeover' and actor == owner:
        reason = 'already_owner'
    result = deepcopy(current)
    resulting_closed = closed
    if reason is None:
        if op == 'takeover':
            result['control_owner'] = actor
            result['generation'] += 1
        elif op == 'release':
            # Release transfers control to the session identity, the fixture's
            # designated default owner; it is not an unspecified null owner.
            result['control_owner'] = current['identity']
            result['generation'] += 1
        elif op == 'close':
            result['generation'] += 1
            resulting_closed = True
        authority.apply(result, resulting_closed)
    response = dict(version=CB_VERSION, request=deepcopy(request), outcome='denial' if reason else 'success',
                    reason=reason, session=result, closed=resulting_closed)
    validate_cb_result(response, request)
    return response

# Minimal F02-R lineage envelope. References and fact/cell associations are
# caller assertions; this validates shape, not provenance or arithmetic truth.
def validate_cf_calculation_lineage(envelope):
    _fields(envelope, ('result', 'inputs', 'formula', 'rounding'))
    validate_cf_fact(envelope['result'])
    inputs = envelope['inputs']
    if not isinstance(inputs, list) or len(inputs) != 2:
        raise ContractError('lineage requires two ordered inputs')
    for item in inputs:
        _fields(item, ('fact_ref', 'fact', 'cell'))
        if not _text(item['fact_ref']):
            raise ContractError('invalid fact reference')
        validate_cf_fact(item['fact'])
        validate_cf_cell(item['cell'])
    formula = envelope['formula']
    _fields(formula, ('operation', 'operands'))
    if formula['operation'] not in ('add', 'subtract', 'divide') or formula['operands'] != [0, 1] or any(type(x) is not int for x in formula['operands']):
        raise ContractError('invalid lineage formula')
    rounding = envelope['rounding']
    _fields(rounding, ('precision', 'mode', 'emin', 'emax'))
    if (type(rounding['precision']) is not int or type(rounding['emin']) is not int or type(rounding['emax']) is not int or
            rounding != dict(precision=28, mode='ROUND_HALF_EVEN', emin=-999999, emax=999999)):
        raise ContractError('invalid lineage rounding')
    return envelope
