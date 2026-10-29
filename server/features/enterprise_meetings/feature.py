"""Mount-v1 bridge to the owner-only enterprise_meetings Core operation.

Host config: app.services['enterprise_meetings'] = {'client': owner_client,
'selectors': {(principal, profile): selector}}. The selector and authenticated
identity never come from the request. No connection or state is created here.

M03-T: load/save POST /load and /save with their request objects.
M03-A receives validated flat receipts from the c-m/1.0 Core envelope.
Receipt routes are read-only Core operations, including when a result is unknown.
"""
from server.shared.transport import ApiError

BASE = '/api/features/enterprise_meetings'


def receipt_payload(result, operation, body):
    """Adapt the host envelope without treating missing or unknown as success."""
    if (not isinstance(result, dict) or result.get('version') != 'c-m/1.0'
            or result.get('outcome') != 'success' or result.get('reason') is not None
            or 'payload' not in result):
        raise ApiError(502, 'MEETINGS_INVALID_RECEIPT', 'Invalid Core receipt response')
    receipt = result['payload']
    if receipt is None and operation != 'confirm_action':
        return None
    if (not isinstance(receipt, dict) or set(receipt) != {'receipt_id', 'idempotency_key', 'status', 'task_id'}
            or any(not isinstance(receipt[k], str) or not receipt[k].strip() or receipt[k] != receipt[k].strip()
                   for k in ('receipt_id', 'idempotency_key'))
            or receipt['status'] not in ('created', 'unknown')
            or (receipt['status'] == 'created' and (not isinstance(receipt['task_id'], str) or not receipt['task_id'].strip()))
            or (receipt['status'] == 'unknown' and receipt['task_id'] is not None)
            or ('idempotency_key' in body and receipt['idempotency_key'] != body['idempotency_key'])
            or ('receipt_id' in body and receipt['receipt_id'] != body['receipt_id'])):
        raise ApiError(502, 'MEETINGS_INVALID_RECEIPT', 'Invalid Core receipt response')
    return receipt


def register(app):
    def invoke(request, operation, fields):
        identity = request.auth
        if not identity.get('authenticated') or not identity.get('principal') or not identity.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        body = request.json
        if not isinstance(body, dict) or set(body) != fields:
            raise ApiError(400, 'INVALID_FIELDS', 'Invalid meeting request fields')
        config = app.services.get('enterprise_meetings')
        if not isinstance(config, dict) or not callable(getattr(config.get('client'), 'call', None)) or not isinstance(config.get('selectors'), dict):
            raise ApiError(503, 'MEETINGS_UNAVAILABLE', 'Trusted meeting host operation is not configured')
        selector = config['selectors'].get((identity['principal'], identity['profile']))
        if not isinstance(selector, str) or not selector.strip():
            raise ApiError(403, 'MEETINGS_SCOPE_UNAVAILABLE', 'No host meeting scope for this identity')
        try:
            result = config['client'].call('enterprise_meetings', {
                'selector': selector, 'operation': operation, 'args': body})
            if operation in ('confirm_action', 'receipt', 'receipt_by_key'):
                return receipt_payload(result, operation, body)
            return result
        except ApiError:
            raise
        except Exception as error:
            # CoreClient's wire errors expose only standard error codes. Do not
            # leak backend exception text or convert an ambiguous write to success.
            code = getattr(error, 'code', None)
            if code == 'SERVICE_REJECTED' or error.__class__.__name__ == 'ServiceRejected':
                raise ApiError(403, 'MEETINGS_DENIED', 'Meeting operation denied') from error
            if code == 'BAD_REQUEST' or error.__class__.__name__ == 'ContractError':
                raise ApiError(400, 'MEETINGS_INVALID', 'Meeting operation rejected the request') from error
            if code in ('SERVICE_UNAVAILABLE', 'UNKNOWN_OP') or error.__class__.__name__ in ('CoreUnavailable', 'ServiceUnavailable'):
                raise ApiError(503, 'MEETINGS_ACTION_UNAVAILABLE', operation + ' is unavailable') from error
            raise

    @app.route('POST', BASE + '/load')
    def load(request):
        return invoke(request, 'load_transcript', {'transcript_id'})

    @app.route('POST', BASE + '/save')
    def save(request):
        return invoke(request, 'save_transcript', {'transcript_id', 'expected_revision', 'segments'})

    @app.route('POST', BASE + '/minutes')
    def minutes(request):
        return invoke(request, 'get_minutes', {'transcript_id', 'revision'})

    @app.route('POST', BASE + '/confirm')
    def confirm(request):
        return invoke(request, 'confirm_action', {'idempotency_key', 'minute', 'assignee', 'deadline'})

    @app.route('POST', BASE + '/receipt')
    def read_receipt(request):
        return invoke(request, 'receipt', {'receipt_id'})

    @app.route('POST', BASE + '/receipt-by-key')
    def find_receipt(request):
        return invoke(request, 'receipt_by_key', {'idempotency_key'})
