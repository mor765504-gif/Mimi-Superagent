"""Mount-v1 bridge to the owner-only enterprise_meetings Core operation.

Host config: app.services['enterprise_meetings'] = {'client': owner_client,
'selectors': {(principal, profile): selector}}. The selector and authenticated
identity never come from the request. No connection or state is created here.

M03-T: load/save POST /load and /save with their request objects.
M03-A receives validated flat receipts from the c-m/1.0 Core envelope.
Receipt routes are read-only Core operations, including when a result is unknown.
"""
import re
import threading
from copy import deepcopy
from server.app import Response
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
    audio_lock = threading.RLock()
    audio_entries = {}
    def expire_audio(handle):
        with audio_lock: row = audio_entries.pop(handle, None)
        if row:
            try: app.services['meeting_audio'].call('release', {'handle':handle}, row['auth'])
            except Exception: pass
    def invoke(request, operation, fields):
        identity = request.auth
        if not identity.get('authenticated') or not identity.get('principal') or not identity.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        body = request.json
        if not isinstance(body, dict) or set(body) != fields:
            raise ApiError(400, 'INVALID_FIELDS', 'Invalid meeting request fields')
        workspace = app.services.get('meeting_workspace')
        if workspace is not None:
            try:
                result = workspace.call(operation, body, identity)
                if operation in ('confirm_action', 'receipt', 'receipt_by_key'):
                    return receipt_payload(result, operation, body)
                return result
            except PermissionError:
                raise ApiError(403, 'MEETINGS_DENIED', 'Meeting operation denied') from None
            except (ValueError, KeyError, TypeError):
                raise ApiError(400, 'MEETINGS_INVALID', 'Meeting operation rejected') from None
            except Exception as error:
                code = getattr(error, 'code', None)
                status = 403 if code == 'SERVICE_REJECTED' else 400 if code == 'BAD_REQUEST' else 503
                raise ApiError(status, 'MEETINGS_UNAVAILABLE', 'Meeting operation unavailable') from None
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

    # The injected host owns the mapping, live authorization and handle lifecycle.
    @app.route('GET', BASE + '/workspace')
    def workspace_status(request):
        service = app.services.get('meeting_workspace')
        if not callable(getattr(service, 'call', None)):
            return {'available': False}
        try:
            return {'available': True, 'account': service.owner.account, 'sessions': service.available(request.auth)}
        except PermissionError:
            raise ApiError(403, 'MEETINGS_DENIED', 'Meeting identity unavailable') from None

    @app.route('POST', BASE + '/workspace/source')
    def workspace_source(request):
        service = app.services.get('meeting_workspace')
        if service is None: raise ApiError(503, 'MEETINGS_UNAVAILABLE', 'Meeting operation unavailable')
        if request.query or type(request.json) is not dict or set(request.json) != {'session_id'} or type(request.json['session_id']) is not str:
            raise ApiError(400, 'MEETINGS_INVALID', 'Invalid meeting source')
        try:
            return service.select_source(request.auth,request.json['session_id'])
        except PermissionError:
            raise ApiError(403, 'MEETINGS_DENIED', 'Meeting source unavailable') from None

    # It must fence every read against the current binding and source authority.
    def audio_call(request, operation, args):
        auth = request.auth
        if not auth.get('authenticated') or not auth.get('principal') or not auth.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        service = app.services.get('meeting_audio')
        if not callable(getattr(service, 'call', None)):
            if operation == 'status': return {'version':'meeting-audio/1', **args, 'availability':'unconfigured'}
            raise ApiError(503, 'AUDIO_UNAVAILABLE', 'Meeting audio is not configured')
        try:
            return service.call(operation, deepcopy(args), deepcopy(auth))
        except ApiError as error:
            status = error.status if error.status in (403, 410, 503) else 503
            raise ApiError(status, 'AUDIO_DENIED' if status == 403 else 'AUDIO_UNAVAILABLE', 'Meeting audio is unavailable') from None
        except PermissionError:
            raise ApiError(403, 'AUDIO_DENIED', 'Meeting audio is unavailable') from None
        except Exception:
            raise ApiError(503, 'AUDIO_UNAVAILABLE', 'Meeting audio is unavailable') from None

    def audio_selection(request):
        body = request.json
        if request.query or type(body) is not dict or set(body) != {'transcript_id','revision'} or type(body['transcript_id']) is not str or not body['transcript_id'] or body['transcript_id'] != body['transcript_id'].strip() or len(body['transcript_id']) > 256 or type(body['revision']) is not int or not 1 <= body['revision'] <= 9007199254740991:
            raise ApiError(400, 'INVALID_AUDIO_REQUEST', 'Invalid meeting audio request')
        return body
    def audio_handle(value):
        if type(value) is not str or not re.fullmatch(r'[0-9a-f]{32}', value):
            raise ApiError(400, 'INVALID_AUDIO_REQUEST', 'Invalid meeting audio request')
        return value
    @app.route('POST', BASE + '/audio/status')
    def audio_status(request):
        body = audio_selection(request); result = audio_call(request, 'status', body)
        if type(result) is not dict or set(result) != {'version','transcript_id','revision','availability'} or result.get('version') != 'meeting-audio/1' or result.get('transcript_id') != body['transcript_id'] or (type(result.get('revision')) is not int or result['revision'] != body['revision']) or result.get('availability') not in ('available','unconfigured'):
            raise ApiError(502, 'INVALID_AUDIO_RESPONSE', 'Invalid meeting audio response')
        return result
    @app.route('POST', BASE + '/audio/open')
    def audio_open(request):
        body = audio_selection(request); result = audio_call(request, 'open', body)
        if type(result) is not dict or set(result) != {'version','transcript_id','revision','handle','mime','total_bytes','sha256'} or result.get('version') != 'meeting-audio/1' or result.get('transcript_id') != body['transcript_id'] or (type(result.get('revision')) is not int or result['revision'] != body['revision']) or type(result.get('handle')) is not str or not re.fullmatch(r'[0-9a-f]{32}',result['handle']) or result.get('mime') not in ('audio/wav','audio/mpeg','audio/ogg','audio/webm','audio/mp4') or type(result.get('total_bytes')) is not int or not 1 <= result['total_bytes'] <= 9007199254740991 or type(result.get('sha256')) is not str or not re.fullmatch(r'[0-9a-f]{64}',result['sha256']):
            if type(result) is dict and type(result.get('handle')) is str and re.fullmatch(r'[0-9a-f]{32}',result['handle']):
                try: audio_call(request, 'release', {'handle':result['handle']})
                except ApiError: pass
            raise ApiError(502, 'INVALID_AUDIO_RESPONSE', 'Invalid meeting audio response')
        handle=result['handle']; row={'principal':request.auth['principal'],'profile':request.auth['profile'],'auth':deepcopy(request.auth),'mime':result['mime'],'total_bytes':result['total_bytes']}
        with audio_lock:
            if handle in audio_entries: raise ApiError(502, 'INVALID_AUDIO_RESPONSE', 'Invalid meeting audio response')
            if len(audio_entries)>=128:
                try: audio_call(request, 'release', {'handle':handle})
                except ApiError: pass
                raise ApiError(503, 'AUDIO_UNAVAILABLE', 'Meeting audio is unavailable')
            timer=threading.Timer(300,expire_audio,args=(handle,)); timer.daemon=True; row['timer']=timer; audio_entries[handle]=row; timer.start()
        return {**result, 'resource':BASE + '/audio/stream?handle=' + handle}
    @app.route('POST', BASE + '/audio/release')
    def audio_release(request):
        if request.query or type(request.json) is not dict or set(request.json) != {'handle'}: raise ApiError(400, 'INVALID_AUDIO_REQUEST', 'Invalid meeting audio request')
        handle = audio_handle(request.json['handle'])
        with audio_lock:
            row=audio_entries.get(handle)
            if row is None: raise ApiError(410, 'AUDIO_UNAVAILABLE', 'Meeting audio is unavailable')
            if (row['principal'],row['profile']) != (request.auth.get('principal'),request.auth.get('profile')): raise ApiError(403,'AUDIO_DENIED','Meeting audio is unavailable')
            audio_entries.pop(handle); row['timer'].cancel()
        result = audio_call(request, 'release', {'handle':handle})
        if type(result) is not dict or set(result) != {'version','released'} or result.get('version') != 'meeting-audio/1' or result.get('released') is not True: raise ApiError(502, 'INVALID_AUDIO_RESPONSE', 'Invalid meeting audio response')
        return result
    @app.route('GET', BASE + '/audio/stream')
    def audio_stream(request):
        if request.body or request.json is not None or set(request.query) != {'handle'} or type(request.query['handle']) is not list or len(request.query['handle']) != 1: raise ApiError(400, 'INVALID_AUDIO_REQUEST', 'Invalid meeting audio request')
        handle = audio_handle(request.query['handle'][0])
        with audio_lock:
            row=audio_entries.get(handle)
            if row is None: raise ApiError(410,'AUDIO_UNAVAILABLE','Meeting audio is unavailable')
            if (row['principal'],row['profile']) != (request.auth.get('principal'),request.auth.get('profile')): raise ApiError(403,'AUDIO_DENIED','Meeting audio is unavailable')
        meta=row
        value = request.headers.get('Range', request.headers.get('range', 'bytes=0-'))
        m = re.fullmatch(r'bytes=(0|[1-9][0-9]{0,15})-([0-9]{0,16})', value) if type(value) is str else None
        if not m: raise ApiError(416, 'INVALID_AUDIO_RANGE', 'Invalid meeting audio range')
        start=int(m.group(1)); end=int(m.group(2)) if m.group(2) else meta['total_bytes']-1
        if start >= meta['total_bytes'] or end < start: raise ApiError(416, 'INVALID_AUDIO_RANGE', 'Invalid meeting audio range')
        end=min(end,meta['total_bytes']-1,start+262143); length=end-start+1
        try: result = audio_call(request, 'read', {'handle':handle,'offset':start,'length':length})
        except ApiError as error:
            if error.status in (403,410): expire_audio(handle)
            raise
        if type(result) is not dict or set(result) != {'version','handle','offset','data'} or result.get('version') != 'meeting-audio/1' or result.get('handle') != handle or type(result.get('offset')) is not int or result['offset'] != start or type(result.get('data')) is not bytes or len(result['data']) != length:
            expire_audio(handle); raise ApiError(502, 'INVALID_AUDIO_RESPONSE', 'Invalid meeting audio response')
        with audio_lock:
            if audio_entries.get(handle) is not row: raise ApiError(410,'AUDIO_UNAVAILABLE','Meeting audio is unavailable')
        return Response(result['data'],meta['mime'],status=206,headers={'Content-Range':f'bytes {start}-{end}/{meta["total_bytes"]}','Accept-Ranges':'bytes','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    @app.route('POST', BASE + '/load')
    def load(request):
        return invoke(request, 'load_transcript', {'transcript_id'})

    @app.route('POST', BASE + '/create')
    def create(request):
        if 'meeting_workspace' not in app.services:
            raise ApiError(503, 'MEETINGS_UNAVAILABLE', 'Meeting operation unavailable')
        return invoke(request, 'create', {'transcript_id', 'segments'})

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
