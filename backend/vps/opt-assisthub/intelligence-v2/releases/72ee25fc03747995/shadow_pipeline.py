"""Integration adapter for v2 shadow analysis; no network, writes, or promotion.

A future runner must reserve in the shared ledger, use an immutable counted
request and then submit. This adapter only prepares and validates candidates.
"""
from copy import deepcopy
from hashlib import sha256
import json

from budget_gateway import build_request
from contracts_v2 import SCHEMA_VERSION, schema_for, validate_result
from schema_adapter import schema_for_transport

ROLE_ROUTES = {'course': 'canonical_extraction', 'ra': 'ra_assessment',
               'astra': 'daily_strategy'}


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                     separators=(',', ':')).encode()
    return sha256(raw).hexdigest()


def prepare(role, payload, common_prompt, role_prompt, *, periodic=False):
    if role not in ROLE_ROUTES or (periodic and role != 'astra'):
        raise ValueError('unsupported_shadow_role')
    route = 'periodic_strategy' if periodic else ROLE_ROUTES[role]
    snapshot = deepcopy(payload)
    empty = {'schema_version': SCHEMA_VERSION, 'role': role}
    empty.update({key: [] for key in schema_for(role)['required'] if key not in empty})
    if not validate_result(role, empty, snapshot)['valid']:
        raise ValueError('invalid_evidence_payload')
    body = build_request(route, snapshot, common_prompt + '\n\n' + role_prompt,
                         schema_for_transport(role))
    return {'role': role, 'route': route, 'schema_version': SCHEMA_VERSION,
            'payload': snapshot, 'body': body,
            'request_hash': _digest(body), 'payload_hash': _digest(snapshot)}


def validate_response(prepared, result):
    # Metadata and data must still describe the exact request that was prepared.
    try:
        expected_route = ROLE_ROUTES[prepared['role']]
        routes = (expected_route, 'periodic_strategy') if prepared['role'] == 'astra' else (expected_route,)
        intact = (prepared['schema_version'] == SCHEMA_VERSION
                  and prepared['route'] in routes
                  and prepared['body']['text']['format']['schema'] == schema_for_transport(prepared['role'])
                  and _digest(prepared['body']) == prepared['request_hash']
                  and _digest(prepared['payload']) == prepared['payload_hash']
                  and json.loads(prepared['body']['input'][1]['content']) == prepared['payload'])
    except (KeyError, TypeError, ValueError, IndexError):
        intact = False
    if not intact:
        return {'structure_valid': False, 'valid': False, 'status': 'rejected',
                'shadow_only': True, 'errors': [{'code': 'prepared_request_changed', 'path': ''}],
                'review': []}
    return validate_result(prepared['role'], result, prepared['payload'])
