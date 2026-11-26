"""mount-v1 JSON endpoints; app.services contains trusted real host instances."""
from server.shared.materials import call_materials, MaterialAdapterError

PREFIX = '/api/features/attachments'

_MIME_ALIASES = {
    'image/jpg': 'image/jpeg',
    'audio/x-wav': 'audio/wav',
    'audio/wave': 'audio/wav',
    'text/x-markdown': 'text/markdown',
}
_SAFE_PERMISSION_CODES = frozenset({
    'material_not_registered',
    'original_changed',
    'material_binding_changed',
    'attachment_journal_invalid',
})


def _normalize_upload_payload(payload):
    raw_mime = payload.get('declared_mime')
    if not isinstance(raw_mime, str):
        return payload
    base = raw_mime.split(';', 1)[0].strip().lower()
    if not base:
        return payload
    normalized = _MIME_ALIASES.get(base, base)
    if normalized == raw_mime:
        return payload
    return {**payload, 'declared_mime': normalized}


def _classify_domain_fault(exc):
    raw_status = getattr(exc, 'status', None)
    raw_code = getattr(exc, 'code', None)
    if type(raw_status) is int and 400 <= raw_status < 600:
        code = raw_code if isinstance(raw_code, str) and raw_code else 'materials_host_unavailable'
        return raw_status, code
    gap = getattr(exc, 'gap', None)
    if isinstance(gap, str) and gap in ('blob_read_failed', 'unsafe_blob_path'):
        code = 'original_not_found' if gap == 'blob_read_failed' else 'original_integrity_failed'
        return (404 if gap == 'blob_read_failed' else 409), code
    if isinstance(exc, FileNotFoundError):
        return 404, 'original_not_found'
    if isinstance(exc, PermissionError) and str(exc) in _SAFE_PERMISSION_CODES:
        return 409, str(exc)
    code = raw_code if isinstance(raw_code, str) and raw_code else 'materials_host_unavailable'
    return 503, code


def register(app):
    def handler(operation, *, query=False, links=False):
        def handle(request):
            try:
                if query:
                    if any(len(values)!=1 for values in request.query.values()):
                        raise MaterialAdapterError(400,'ambiguous_material_query')
                    payload = {key:values[0] for key,values in request.query.items()}
                else:
                    payload = request.json
                if not isinstance(payload,dict):
                    raise MaterialAdapterError(400,'object_required')
                if not links and operation == 'upload':
                    payload = _normalize_upload_payload(payload)
                return call_materials(app,request,operation,payload,links=links)
            except MaterialAdapterError as exc:
                return exc.status, {'error':{'code':exc.code,'message':str(exc)}}
            except Exception as exc:
                # Host domain errors have explicit status/code. Unexpected host
                # faults are unavailable, never expose private paths or exception text.
                status, code = _classify_domain_fault(exc)
                return status, {'error':{'code':code,'message':code}}
        return handle
    for operation in ('policy','lookup','original','history'):
        app.route('GET',PREFIX+'/'+operation)(handler(operation,query=True))
    for operation in ('upload','cancel','bind'):
        app.route('POST',PREFIX+'/'+operation)(handler(operation))
    for operation in ('create','apply','dismiss','lookup'):
        app.route('POST',PREFIX+'/links/'+operation)(handler(operation,links=True))
