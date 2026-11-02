"""Read-only crash inspection; no generation, reservation release or promotion.

A single SELECT observes ledger/result metadata in one PostgreSQL snapshot.
The connection must provide mapping rows. safe_to_retry is only an observation:
the next attempt still needs the ledger's atomic unique-key reserve. No payload,
quote, model output, provider error or validation narrative is selected/returned.
"""
import re
from decimal import Decimal, InvalidOperation

_QUERY = '''SELECT
 r.id AS reservation_id, r.status AS ledger_status,
 r.route AS ledger_route, r.settled_at,
 r.actual_usd, r.usage->>'budget_cost_uncertain' AS cost_uncertain,
 r.usage->>'budget_request_hash' AS ledger_hash,
 s.request_key AS result_key, s.reservation_id AS result_reservation_id,
 s.route AS result_route, s.role AS result_role, s.request_hash AS result_hash,
 s.status AS result_status, s.shadow_only,
 to_jsonb(s)->>'generation_terminal' AS generation_terminal,
 s.error_code IS NOT NULL AS has_error,
 s.validation->>'status' AS validation_status,
 s.validation->>'valid' AS validation_valid,
 s.validation->>'structure_valid' AS structure_valid,
 s.validation->>'shadow_only' AS validation_shadow
 FROM (SELECT %s::text AS request_key) requested
 LEFT JOIN ai_budget_reservations r ON r.request_key=requested.request_key
 LEFT JOIN ai_shadow_results s ON s.request_key=requested.request_key'''
_ROUTES = {'course': {'canonical_extraction'}, 'ra': {'ra_assessment'},
           'astra': {'daily_strategy', 'periodic_strategy'}}


def inspect_attempt(conn, request_key):
    """Return classification/IDs/safe flags; malformed or unavailable is blocked.

    No completed business state is ever returned. recoverable_result identifies
    a settled durable *shadow* result, still review/rejected/failed. A completed
    HTTP request with settled conservative billing can finish despite unknown usage.
    Failed requests require a durable program-owned generation_terminal=true.
    """
    valid_key = isinstance(request_key, str) and bool(request_key.strip()) and len(request_key) <= 240
    base = {'request_key': request_key if valid_key else None, 'reservation_id': None,
            'status': None, 'safe_to_retry': False, 'recoverable': False,
            'shadow_only': True, 'error_code': None}

    def answer(classification, error=None, **changes):
        return {**base, 'classification': classification, 'error_code': error, **changes}

    if not valid_key:
        return answer('invalid_request', 'invalid_request_key')
    try:
        row = conn.execute(_QUERY, (request_key,)).fetchone()
        if row is None:
            return answer('inspection_unavailable', 'inspection_snapshot_missing')
        row = dict(row)
    except Exception:
        return answer('inspection_unavailable', 'inspection_failed')
    reservation_id = row.get('reservation_id')
    if reservation_id is not None:
        base['reservation_id'] = str(reservation_id)
    result_key = row.get('result_key')
    if reservation_id is None:
        if result_key is not None:
            return answer('inconsistent', 'orphan_shadow_result')
        return answer('safe_to_retry', safe_to_retry=True)
    ledger = row.get('ledger_status')
    if ledger not in ('reserved', 'settled', 'failed'):
        return answer('inconsistent', 'unexpected_ledger_status')
    if result_key is None:
        return answer({'reserved': 'uncertain', 'settled': 'missing_result',
                       'failed': 'failed_unknown'}[ledger],
                      {'reserved': 'attempt_may_have_been_sent', 'settled': 'durable_result_missing',
                       'failed': 'failed_attempt_requires_reconciliation'}[ledger])

    if (result_key != request_key or str(row.get('result_reservation_id')) != str(reservation_id)
            or row.get('ledger_route') != row.get('result_route')
            or row.get('result_route') not in _ROUTES.get(row.get('result_role'), set())
            or not isinstance(row.get('ledger_hash'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', row['ledger_hash'])
            or row['ledger_hash'] != row.get('result_hash')
            or row.get('shadow_only') is not True):
        return answer('inconsistent', 'shadow_identity_mismatch')
    status = row.get('result_status')
    if status not in ('review', 'rejected', 'failed'):
        return answer('inconsistent', 'unexpected_shadow_status')
    base['status'] = status
    try:
        amount = Decimal(str(row.get('actual_usd')))
        amount_ok = amount.is_finite() and amount >= 0
    except (InvalidOperation, ValueError):
        amount_ok = False
    terminal_failure = (ledger == 'failed' and status == 'failed'
                        and row.get('generation_terminal') == 'true')
    if ((ledger != 'settled' and not terminal_failure)
            or (status == 'failed' and row.get('generation_terminal') != 'true')
            or row.get('cost_uncertain') not in ('true', 'false')
            or row.get('settled_at') is None or not amount_ok):
        return answer('accounting_pending', 'accounting_not_definitive')
    if status == 'failed':
        if row.get('has_error') is not True:
            return answer('inconsistent', 'failure_code_missing')
    elif (row.get('has_error') is not False
          or row.get('validation_status') != status
          or row.get('validation_shadow') != 'true'
          or row.get('validation_valid') != ('true' if status == 'review' else 'false')
          or row.get('structure_valid') not in ('true', 'false')
          or (status == 'review' and row.get('structure_valid') != 'true')):
        return answer('inconsistent', 'shadow_validation_mismatch')
    return answer('recoverable_result', 'persisted_attempt_failed' if status == 'failed' else None,
                  recoverable=True)


def recover_outcome(conn, request_key):
    """Return a reliable queue-finish shadow outcome or None; never retries."""
    state = inspect_attempt(conn, request_key)
    if not state['recoverable']:
        return None
    return {key: state[key] for key in ('request_key', 'reservation_id', 'status', 'error_code', 'shadow_only')} | {
        'durable_result': True, 'recovered': True}
