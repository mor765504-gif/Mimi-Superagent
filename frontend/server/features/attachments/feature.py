"""mount-v1 JSON endpoints; app.services contains trusted real host instances."""
import base64

from server.shared.materials import call_materials, MaterialAdapterError
from server.features.attachments.workspace_preview import (
    DEFAULT_MAX_RAW_BYTES,
    handle_workspace_list,
    handle_workspace_meta,
    handle_workspace_raw,
    handle_workspace_read,
    handle_workspace_stat,
    inspect_preview_archive,
)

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


def _preview_original(result):
    ref = result['material_ref']
    if result['bytes'] > DEFAULT_MAX_RAW_BYTES:
        return {**result, 'preview_error': 'too-large'}
    encoded = result['content_base64']
    if len(encoded) > 4 * ((DEFAULT_MAX_RAW_BYTES + 2) // 3):
        raise MaterialAdapterError(409, 'original_integrity_failed')
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise MaterialAdapterError(409, 'original_integrity_failed') from exc
    if len(data) != result['bytes']:
        raise MaterialAdapterError(409, 'original_integrity_failed')
    try:
        inspect_preview_archive(data, ref['original_name'], ref['mime'])
    except MaterialAdapterError as exc:
        # The authorized original remains downloadable, including when its
        # contents fall outside the preview policy.
        return {**result, 'preview_error': exc.code}
    return {**result, 'preview_error': None}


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
                preview = False
                if not links and operation == 'original' and 'preview' in payload:
                    if payload.pop('preview') != '1':
                        raise MaterialAdapterError(400, 'invalid_preview')
                    preview = True
                result = call_materials(app,request,operation,payload,links=links)
                return _preview_original(result) if preview else result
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

    @app.route('GET', PREFIX + '/library')
    def library_list(request):
        try:
            auth = request.auth
            if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
                raise MaterialAdapterError(401, 'authenticated_host_identity_required')
            service = app.services.get('attachments')
            if service is None:
                raise MaterialAdapterError(503, 'materials_host_unconfigured')
            core_res = service.call('library', {}, auth) or {}
            core_items = list(core_res.get('attachments') or [])
            migrated = list_library_attachments(app, auth)
            return {'attachments': core_items, 'migrated_attachments': migrated}
        except MaterialAdapterError as exc:
            return exc.status, {'error': {'code': exc.code, 'message': str(exc)}}
        except Exception as exc:
            status, code = _classify_domain_fault(exc)
            return status, {'error': {'code': code, 'message': code}}

    for operation in ('upload','cancel','bind'):
        app.route('POST',PREFIX+'/'+operation)(handler(operation))
    for operation in ('create','apply','dismiss','lookup'):
        app.route('POST',PREFIX+'/links/'+operation)(handler(operation,links=True))

    def workspace_handler(fn):
        def handle(request):
            try:
                return fn(app, request)
            except MaterialAdapterError as exc:
                return exc.status, {'error':{'code':exc.code,'message':str(exc)}}
            except Exception as exc:
                status, code = _classify_domain_fault(exc)
                return status, {'error':{'code':code,'message':code}}
        return handle

    for op, fn in (
        ('list', handle_workspace_list),
        ('stat', handle_workspace_stat),
        ('read', handle_workspace_read),
        ('raw', handle_workspace_raw),
        ('meta', handle_workspace_meta),
    ):
        app.route('GET', f'{PREFIX}/workspace/{op}')(workspace_handler(fn))


def register_library_attachments(app_or_services, identity, attachments, *, migration_id):
    """Register migrated attachments into the existing Library projection with DSH `mimi-resource://` refs."""
    import hashlib
    import re as _re
    services = getattr(app_or_services, 'services', app_or_services)
    if not isinstance(services, dict):
        services = {}
    principal = str((identity or {}).get('principal') or '').strip()
    profile = str((identity or {}).get('profile') or '').strip()
    if not principal or not profile:
        raise MaterialAdapterError(401, 'authenticated_host_identity_required')
    scope_key = (principal, profile)
    store = services.setdefault('library_migrated_attachments', {})
    bucket = store.setdefault(scope_key, {})

    registered = []
    deduplicated = []
    for idx, att in enumerate(attachments or ()):
        if not isinstance(att, dict):
            continue
        fname = str(att.get('filename') or att.get('name') or f'attachment-{idx}')
        source_ref = str(att.get('source_ref') or fname)
        source_client = str(att.get('source_client') or 'migration')
        digest = hashlib.sha256(f'{source_client}:{source_ref}:{fname}'.encode('utf-8')).hexdigest()[:16]
        att_id = f'lib-att-{digest}'
        if att_id in bucket:
            deduplicated.append(att_id)
            continue
        safe_name = _re.sub(r'[^A-Za-z0-9._-]+', '_', fname).strip('._') or 'attachment'
        dsh_ref = str(att.get('dsh_preview_ref') or f'mimi-resource://file/{digest}/{safe_name}')
        artifact_ref = f'mimi-resource://artifact/{migration_id}/{safe_name}'
        rec = {
            'attachment_id': att_id,
            'filename': fname,
            'mime_type': str(att.get('mime_type') or 'application/octet-stream'),
            'size_bytes': int(att.get('size_bytes') or 0),
            'source_client': source_client,
            'source_ref': source_ref,
            'dsh_preview_ref': dsh_ref,
            'dsh_artifact_ref': artifact_ref,
            'preview_component': 'ui-sidebar-documentpreview',
            'destination_route': 'library',
            'extracted_preview': str(att.get('extracted_preview') or ''),
            'migration_id': migration_id,
        }
        bucket[att_id] = rec
        registered.append(rec)
    return {'registered': registered, 'deduplicated': deduplicated}


def list_library_attachments(app_or_services, identity):
    services = getattr(app_or_services, 'services', app_or_services)
    if not isinstance(services, dict):
        return []
    scope_key = (str((identity or {}).get('principal') or ''), str((identity or {}).get('profile') or ''))
    bucket = (services.get('library_migrated_attachments') or {}).get(scope_key) or {}
    return [dict(rec) for rec in bucket.values()]


def rollback_library_attachments(app_or_services, identity, attachment_ids, *, migration_id):
    services = getattr(app_or_services, 'services', app_or_services)
    if not isinstance(services, dict):
        return {'removed_attachment_ids': []}
    scope_key = (str((identity or {}).get('principal') or ''), str((identity or {}).get('profile') or ''))
    bucket = (services.get('library_migrated_attachments') or {}).get(scope_key) or {}
    removed = []
    for aid in attachment_ids or ():
        rec = bucket.get(aid)
        if rec and rec.get('migration_id') == migration_id:
            bucket.pop(aid, None)
            removed.append(aid)
    return {'removed_attachment_ids': removed}
