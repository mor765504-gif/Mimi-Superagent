"""Mount-v1 bridge to the owner-only enterprise_meetings Core operation.

Host config: app.services['enterprise_meetings'] = {'client': owner_client,
'selectors': {(principal, profile): selector}}. The selector and authenticated
identity never come from the request. No connection or state is created here.

M03-T: load/save POST /load and /save with their request objects.
M03-A: createTask POST /confirm with the reviewed draft; readReceipt and
findReceiptByKey POST /receipt and /receipt-by-key. The current Core operation
has no receipt-read capability, so those routes explicitly fail closed.
"""
from server.shared.transport import ApiError

BASE = '/api/features/enterprise_meetings'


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
            return config['client'].call('enterprise_meetings', {
                'selector': selector, 'operation': operation, 'args': body})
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

    def unavailable_receipt(request, fields):
        if not request.auth.get('authenticated') or not request.auth.get('principal') or not request.auth.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        if not isinstance(request.json, dict) or set(request.json) != fields:
            raise ApiError(400, 'INVALID_FIELDS', 'Invalid receipt request fields')
        # Neither lookup exists in the four-action Core contract. Never turn a
        # read into confirm_action: it could send an effect again after UNKNOWN.
        raise ApiError(503, 'MEETINGS_RECEIPT_UNAVAILABLE', 'Core receipt lookup is not configured')

    @app.route('POST', BASE + '/receipt')
    def read_receipt(request):
        return unavailable_receipt(request, {'receipt_id'})

    @app.route('POST', BASE + '/receipt-by-key')
    def find_receipt(request):
        return unavailable_receipt(request, {'idempotency_key'})
