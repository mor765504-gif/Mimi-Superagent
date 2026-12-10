"""Canonical server-side authority for v17m-turn-context/1 (S3 / W04).

Parses, validates, resolves against Core authority, freezes for queued turns,
and re-checks live permissions at dequeue execution time without ever trusting
client-asserted permissions, forged host paths, or unconfirmed draft state.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

TURN_CONTEXT_SCHEMA_VERSION = 'v17m-turn-context/1'
ALLOWED_MODES = frozenset({'normal', 'brainstorm', 'study'})
ALLOWED_OBJECT_KINDS = frozenset({
    'material',
    'artifact',
    'source',
    'control_state',
    'plugin_tool',
    'agent_result',
})

ALLOWED_TOP_KEYS = frozenset({
    'schema_version',
    'mode',
    'origin',
    'objects',
    'confirmed_state',
    'draft_state',
    'approval_policy',
})
ALLOWED_APPROVAL_POLICY_KEYS = frozenset({'mode', 'file_write'})
ALLOWED_APPROVAL_POLICY_VALUES = frozenset({'require_explicit', 'explicit', 'strict'})
ALLOWED_ORIGIN_KEYS = frozenset({
    'session_id',
    'branch_path',
    'message_id',
    'block_id',
    'expected_state_revision',
    'content_generation',
    'request_key',
})
ALLOWED_OBJECT_KEYS = frozenset({
    'kind',
    'ref_id',
    'version',
    'checksum',
    'title',
    'source_url',
})

FORBIDDEN_AUTHORITY_KEYS = frozenset({
    'permissions',
    'permission',
    'grants',
    'grant',
    'allowed_sessions',
    'allowed_seats',
    'allowed_branches',
    'principal',
    'profile',
    'role',
    'roles',
    'system_prompt',
    'system_message',
    'instructions',
    'ephemeral_system_prompt',
    'trusted',
    'authorized',
    'allow',
    'author',
    'turn_author',
    'credentials',
    'token',
    'secret',
    'headers',
    'capabilities',
    'capability_context',
    'authority',
    'frozen_turn_context',
    'turn_context_snapshot',
})
FORBIDDEN_PATH_KEYS = frozenset({
    'path',
    'file_path',
    'local_path',
    'host_path',
    'fs_path',
    'blob_path',
    'blob_ref',
    'workdir',
    'cwd',
    'root_dir',
})

_MAX_OBJECTS = 64
_MAX_STATE_BYTES = 65536
_SHA256_RE = re.compile(r'^(?:sha256:)?([0-9a-fA-F]{64})$')
_WIN_DRIVE_RE = re.compile(r'^[A-Za-z]:[/\\]')
_TRAVERSAL_RE = re.compile(r'(?:^|[/\\])\.\.(?:[/\\]|$)')


class TurnContextError(ValueError):
    """Domain error mapped to ApiError / ActionError at transport boundaries."""

    def __init__(self, status: int, code: str, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details or {}


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _looks_like_host_path(value: str) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return False
    lower = stripped.lower()
    if lower.startswith(('file://', 'file:/', 'javascript:', 'data:')):
        return True
    if stripped.startswith(('/', '\\', '~/', '~\\')) or stripped == '~':
        return True
    if _WIN_DRIVE_RE.match(stripped):
        return True
    if _TRAVERSAL_RE.search(stripped):
        return True
    if '\x00' in stripped or '\\' in stripped:
        return True
    return False


def _check_allowed_keys(obj: Dict[str, Any], allowed: frozenset, context_label: str) -> None:
    for key in obj:
        if not isinstance(key, str):
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{context_label} keys must be strings')
        lower = key.lower()
        if lower in FORBIDDEN_PATH_KEYS:
            raise TurnContextError(
                400,
                'TURN_CONTEXT_FORGED_PATH',
                f'Client-supplied host path field "{key}" is forbidden in {context_label}',
            )
        if lower in FORBIDDEN_AUTHORITY_KEYS:
            raise TurnContextError(
                400,
                'TURN_CONTEXT_FORBIDDEN_FIELD',
                f'Client-asserted authority field "{key}" is forbidden in {context_label}',
            )
        if key not in allowed:
            raise TurnContextError(
                400,
                'INVALID_TURN_CONTEXT',
                f'Unexpected field "{key}" in {context_label}',
            )


def _normalize_optional_str(
    value: Any,
    *,
    field: str,
    max_len: int = 2048,
    allow_empty: bool = False,
    forbid_host_path: bool = True,
) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be a string')
    cleaned = value.strip()
    if not cleaned:
        if allow_empty:
            return None
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be a non-empty string')
    if len(cleaned) > max_len or _has_control_chars(cleaned):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} contains invalid characters or exceeds limit')
    if forbid_host_path and _looks_like_host_path(cleaned):
        raise TurnContextError(400, 'TURN_CONTEXT_FORGED_PATH', f'{field} cannot contain a host filesystem path')
    return cleaned


def _normalize_optional_nonneg_int(value: Any, *, field: str) -> Optional[int]:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be a non-negative integer')
    return value


def _normalize_checksum(value: Any, *, field: str = 'checksum') -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be a string')
    cleaned = value.strip()
    if not cleaned:
        return None
    match = _SHA256_RE.fullmatch(cleaned)
    if not match:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be a valid sha256 digest')
    return 'sha256:' + match.group(1).lower()


def _normalize_source_url(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'source_url must be a string')
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 2048 or _has_control_chars(cleaned):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'source_url is invalid')
    if _looks_like_host_path(cleaned):
        raise TurnContextError(400, 'TURN_CONTEXT_FORGED_PATH', 'source_url cannot reference a local host path or file URI')
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'source_url must be a clean http(s) URL')
    return cleaned


def _validate_state_dict(value: Any, *, field: str, allow_none: bool) -> Optional[Dict[str, Any]]:
    if value is None:
        return None if allow_none else {}
    if not isinstance(value, dict):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be an object')
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} must be JSON-serializable') from exc
    if len(encoded) > _MAX_STATE_BYTES:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'{field} exceeds size limit')
    return deepcopy(value)


def parse_turn_context(raw: Any) -> Optional[Dict[str, Any]]:
    """Parse and validate a minimal typed v17m-turn-context/1 wire object.

    Returns ``None`` when ``raw`` is ``None`` so legacy callers without
    ``turn_context`` remain 100% unchanged. Partial objects default omitted
    optional fields while strictly rejecting unknown fields, forged paths,
    and client-asserted permissions.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'turn_context must be an object')
    _check_allowed_keys(raw, ALLOWED_TOP_KEYS, 'turn_context')

    schema_version = raw.get('schema_version')
    if schema_version is None:
        schema_version = TURN_CONTEXT_SCHEMA_VERSION
    elif not isinstance(schema_version, str) or schema_version != TURN_CONTEXT_SCHEMA_VERSION:
        raise TurnContextError(
            400,
            'INVALID_TURN_CONTEXT',
            f'Unsupported turn_context schema_version (expected {TURN_CONTEXT_SCHEMA_VERSION})',
        )

    raw_mode = raw.get('mode')
    if raw_mode is None:
        mode = 'normal'
    elif not isinstance(raw_mode, str) or raw_mode not in ALLOWED_MODES:
        raise TurnContextError(
            400,
            'INVALID_TURN_MODE',
            'turn_context mode must be one of: normal, brainstorm, study',
        )
    else:
        mode = raw_mode

    raw_origin = raw.get('origin')
    origin: Dict[str, Any] = {}
    if raw_origin is not None:
        if not isinstance(raw_origin, dict):
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'turn_context.origin must be an object')
        _check_allowed_keys(raw_origin, ALLOWED_ORIGIN_KEYS, 'turn_context.origin')

        sid = _normalize_optional_str(raw_origin.get('session_id'), field='origin.session_id')
        if sid is not None:
            origin['session_id'] = sid

        branch = _normalize_optional_str(raw_origin.get('branch_path'), field='origin.branch_path', max_len=512)
        if branch is not None:
            origin['branch_path'] = branch

        raw_mid = raw_origin.get('message_id')
        if raw_mid is not None:
            if type(raw_mid) is int:
                origin['message_id'] = str(raw_mid)
            else:
                mid = _normalize_optional_str(raw_mid, field='origin.message_id')
                if mid is not None:
                    origin['message_id'] = mid

        bid = _normalize_optional_str(raw_origin.get('block_id'), field='origin.block_id', max_len=256)
        if bid is not None:
            origin['block_id'] = bid

        rev = _normalize_optional_nonneg_int(
            raw_origin.get('expected_state_revision'),
            field='origin.expected_state_revision',
        )
        if rev is not None:
            origin['expected_state_revision'] = rev

        gen = _normalize_optional_nonneg_int(
            raw_origin.get('content_generation'),
            field='origin.content_generation',
        )
        if gen is not None:
            origin['content_generation'] = gen

        rkey = _normalize_optional_str(raw_origin.get('request_key'), field='origin.request_key', max_len=256)
        if rkey is not None:
            origin['request_key'] = rkey

        if 'block_id' in origin and 'message_id' not in origin:
            raise TurnContextError(
                400,
                'INVALID_TURN_CONTEXT',
                'origin.block_id requires origin.message_id',
            )

    raw_objects = raw.get('objects')
    objects: List[Dict[str, Any]] = []
    if raw_objects is not None:
        if not isinstance(raw_objects, list):
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'turn_context.objects must be a list')
        if len(raw_objects) > _MAX_OBJECTS:
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'turn_context.objects exceeds limit ({_MAX_OBJECTS})')
        for idx, item in enumerate(raw_objects):
            if not isinstance(item, dict):
                raise TurnContextError(400, 'INVALID_TURN_CONTEXT', f'turn_context.objects[{idx}] must be an object')
            _check_allowed_keys(item, ALLOWED_OBJECT_KEYS, f'turn_context.objects[{idx}]')
            kind = item.get('kind')
            if not isinstance(kind, str) or kind not in ALLOWED_OBJECT_KINDS:
                raise TurnContextError(
                    400,
                    'INVALID_TURN_CONTEXT',
                    f'turn_context.objects[{idx}].kind is invalid',
                )
            ref_id = _normalize_optional_str(item.get('ref_id'), field=f'objects[{idx}].ref_id')
            if ref_id is None:
                raise TurnContextError(
                    400,
                    'INVALID_TURN_CONTEXT',
                    f'turn_context.objects[{idx}].ref_id is required',
                )
            raw_ver = item.get('version')
            if type(raw_ver) is int:
                version = str(raw_ver)
            else:
                version = _normalize_optional_str(
                    raw_ver,
                    field=f'objects[{idx}].version',
                    max_len=256,
                    allow_empty=True,
                )
            checksum = _normalize_checksum(item.get('checksum'), field=f'objects[{idx}].checksum')
            title = _normalize_optional_str(
                item.get('title'),
                field=f'objects[{idx}].title',
                max_len=512,
                allow_empty=True,
                forbid_host_path=False,
            )
            source_url = _normalize_source_url(item.get('source_url'))
            normalized_obj: Dict[str, Any] = {'kind': kind, 'ref_id': ref_id}
            if version is not None:
                normalized_obj['version'] = version
            if checksum is not None:
                normalized_obj['checksum'] = checksum
            if title is not None:
                normalized_obj['title'] = title
            if source_url is not None:
                normalized_obj['source_url'] = source_url
            objects.append(normalized_obj)

    confirmed_state = _validate_state_dict(raw.get('confirmed_state'), field='confirmed_state', allow_none=False)
    draft_state = _validate_state_dict(raw.get('draft_state'), field='draft_state', allow_none=True)

    raw_ap = raw.get('approval_policy')
    approval_policy: Optional[Dict[str, Any]] = None
    if raw_ap is not None:
        if not isinstance(raw_ap, dict) or not raw_ap:
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'turn_context.approval_policy must be a non-empty object')
        _check_allowed_keys(raw_ap, ALLOWED_APPROVAL_POLICY_KEYS, 'turn_context.approval_policy')
        approval_policy = {}
        for k, v in raw_ap.items():
            if not isinstance(v, str) or v.strip() not in ALLOWED_APPROVAL_POLICY_VALUES:
                raise TurnContextError(
                    400,
                    'TURN_CONTEXT_FORBIDDEN_FIELD',
                    f'turn_context.approval_policy.{k} may only tighten approval (require_explicit/explicit/strict)',
                )
            approval_policy[k] = v.strip()

    parsed_result = {
        'schema_version': schema_version,
        'mode': mode,
        'origin': origin,
        'objects': objects,
        'confirmed_state': confirmed_state,
        'draft_state': draft_state,
    }
    if approval_policy is not None:
        parsed_result['approval_policy'] = approval_policy
    return parsed_result


def _verify_session_authority(auth: Any, session_id: str, config: Optional[Dict[str, Any]]) -> None:
    if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal') or not auth.get('profile'):
        raise TurnContextError(401, 'AUTH_REQUIRED', 'Trusted host principal required')
    provider = (config or {}).get('authorize_session')
    allowed = bool(provider(auth, session_id) if callable(provider) else session_id in (auth.get('allowed_sessions') or []))
    if not allowed:
        raise TurnContextError(403, 'SESSION_FORBIDDEN', 'Host has not authorized this session')


def _verify_branch_authority(
    auth: Dict[str, Any],
    session_id: str,
    requested_branch: Optional[str],
    *,
    config: Optional[Dict[str, Any]],
    app: Any,
    frozen_mode: bool = False,
) -> Optional[str]:
    resolver = (config or {}).get('resolve_branch')
    if resolver is None and app is not None:
        resolver = app.services.get('turn_context_branch_resolver')
    if callable(resolver):
        try:
            info = resolver(auth, session_id, requested_branch)
        except TurnContextError:
            raise
        except PermissionError as exc:
            raise TurnContextError(403, 'TURN_CONTEXT_BRANCH_FORBIDDEN', str(exc) or 'Branch access forbidden') from exc
        except Exception as exc:
            status = getattr(exc, 'status', None)
            code = getattr(exc, 'code', None)
            if isinstance(status, int) and 400 <= status < 600:
                raise TurnContextError(status, str(code or 'TURN_CONTEXT_BRANCH_FORBIDDEN'), str(exc)) from exc
            raise TurnContextError(503, 'TURN_CONTEXT_BRANCH_UNAVAILABLE', 'Branch authority check failed') from exc
        if isinstance(info, str):
            active_branch = info.strip() or None
            if requested_branch is not None and active_branch is not None and requested_branch != active_branch:
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_BRANCH_MISMATCH',
                    f'Branch "{requested_branch}" does not match active session branch "{active_branch}"',
                )
            return requested_branch or active_branch
        if isinstance(info, dict):
            if info.get('authorized') is False:
                raise TurnContextError(403, 'TURN_CONTEXT_BRANCH_FORBIDDEN', info.get('reason') or 'Branch is not authorized')
            allowed_branches = info.get('allowed_branches')
            if requested_branch is not None and isinstance(allowed_branches, (list, tuple, set, frozenset)):
                if requested_branch not in allowed_branches:
                    raise TurnContextError(403, 'TURN_CONTEXT_BRANCH_FORBIDDEN', f'Branch "{requested_branch}" is not authorized for this session')
            active_branch = info.get('active_branch')
            strict_active = info.get('strict_active', True)
            if (
                requested_branch is not None
                and isinstance(active_branch, str)
                and active_branch
                and strict_active
                and not frozen_mode
                and requested_branch != active_branch
            ):
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_BRANCH_MISMATCH',
                    f'Branch "{requested_branch}" does not match active session branch "{active_branch}"',
                )
            return requested_branch or (active_branch if isinstance(active_branch, str) and active_branch else None)
        return requested_branch

    # Fallback to host-trusted auth metadata if present (never client-supplied).
    allowed_branches = auth.get('allowed_branches')
    if requested_branch is not None and isinstance(allowed_branches, (list, tuple, set, frozenset)):
        if requested_branch not in allowed_branches:
            raise TurnContextError(403, 'TURN_CONTEXT_BRANCH_FORBIDDEN', f'Branch "{requested_branch}" is not authorized')
    active_branch = auth.get('active_branch')
    if (
        requested_branch is not None
        and isinstance(active_branch, str)
        and active_branch
        and not frozen_mode
        and requested_branch != active_branch
    ):
        raise TurnContextError(
            409,
            'TURN_CONTEXT_BRANCH_MISMATCH',
            f'Branch "{requested_branch}" does not match active session branch "{active_branch}"',
        )
    return requested_branch or (active_branch if isinstance(active_branch, str) and active_branch else None)


def _get_block_repository(config: Optional[Dict[str, Any]], app: Any) -> Any:
    repo = (config or {}).get('gu_renderer')
    if repo is None and app is not None:
        repo = app.services.get('gu_renderer')
    return repo


def _resolve_core_block(
    *,
    repo: Any,
    auth: Dict[str, Any],
    session_id: str,
    message_id: str,
    block_id: str,
    expected_state_revision: Optional[int],
    content_generation: Optional[int],
    allow_newer_revision: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if repo is None:
        raise TurnContextError(503, 'TURN_CONTEXT_AUTHORITY_UNAVAILABLE', 'Core UI block authority is not configured')
    try:
        record = repo.get(session_id, str(message_id), identity=auth)
    except TurnContextError:
        raise
    except Exception as exc:
        status = getattr(exc, 'status', None)
        code = getattr(exc, 'code', None)
        if isinstance(status, int) and 400 <= status < 600:
            raise TurnContextError(status, str(code or 'TURN_CONTEXT_BLOCK_ERROR'), str(exc)) from exc
        raise TurnContextError(503, 'TURN_CONTEXT_AUTHORITY_UNAVAILABLE', 'Core UI block lookup failed') from exc

    if not isinstance(record, dict):
        raise TurnContextError(404, 'TURN_CONTEXT_BLOCK_NOT_FOUND', 'Referenced UI message not found in Core authority')
    record_sid = record.get('session_id')
    if record_sid is not None and str(record_sid) != str(session_id):
        raise TurnContextError(403, 'TURN_CONTEXT_SESSION_MISMATCH', 'Referenced UI message belongs to another session')
    if record.get('failure') or record.get('terminal') in ('failed', 'cancelled', 'interrupted'):
        raise TurnContextError(409, 'TURN_CONTEXT_BLOCK_INERT', 'Referenced UI message did not complete successfully')
    proj = record.get('projection')
    if isinstance(proj, dict) and proj.get('status') in ('pending', 'unavailable'):
        raise TurnContextError(409, 'TURN_CONTEXT_BLOCK_INERT', 'Referenced UI projection is not ready')

    blocks = record.get('blocks')
    block = next((b for b in (blocks if isinstance(blocks, list) else []) if isinstance(b, dict) and b.get('block_id') == block_id), None)
    if block is None:
        raise TurnContextError(404, 'TURN_CONTEXT_BLOCK_NOT_FOUND', f'Referenced UI block "{block_id}" not found')
    if block.get('valid') is False or block.get('closed') is False or (block.get('status') not in (None, 'complete')):
        raise TurnContextError(409, 'TURN_CONTEXT_BLOCK_INERT', 'Referenced UI block is incomplete or invalid')

    core_rev = block.get('state_revision')
    if type(core_rev) is not int or core_rev < 0:
        raise TurnContextError(502, 'TURN_CONTEXT_AUTHORITY_INVALID', 'Core block state_revision is invalid')

    if expected_state_revision is not None:
        if allow_newer_revision:
            if core_rev < expected_state_revision:
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_STALE_REVISION',
                    f'Core state_revision ({core_rev}) is behind frozen snapshot revision ({expected_state_revision})',
                )
        elif core_rev != expected_state_revision:
            raise TurnContextError(
                409,
                'TURN_CONTEXT_STALE_REVISION',
                f'Expected state_revision {expected_state_revision} does not match Core revision {core_rev}',
                {'expected_state_revision': expected_state_revision, 'actual_state_revision': core_rev},
            )

    if content_generation is not None and record.get('content_generation') is not None:
        if record.get('content_generation') != content_generation:
            raise TurnContextError(
                409,
                'TURN_CONTEXT_STALE_GENERATION',
                f'Expected content_generation {content_generation} does not match Core generation {record.get("content_generation")}',
            )

    return record, block


def _extract_sha256_hex(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    m = _SHA256_RE.fullmatch(value.strip())
    return m.group(1).lower() if m else None


def _resolve_material_object(
    obj: Dict[str, Any],
    *,
    auth: Dict[str, Any],
    session_id: str,
    config: Optional[Dict[str, Any]],
    app: Any,
) -> Dict[str, Any]:
    custom = (config or {}).get('resolve_material')
    if callable(custom):
        try:
            receipt = custom(auth, session_id, deepcopy(obj))
        except TurnContextError:
            raise
        except PermissionError as exc:
            raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', str(exc) or 'Material access forbidden') from exc
        except FileNotFoundError as exc:
            raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', str(exc) or 'Material not found') from exc
        except Exception as exc:
            status = getattr(exc, 'status', None)
            code = getattr(exc, 'code', None)
            if isinstance(status, int) and 400 <= status < 600:
                raise TurnContextError(status, str(code or 'TURN_CONTEXT_OBJECT_FORBIDDEN'), str(exc)) from exc
            raise TurnContextError(503, 'MATERIALS_UNBOUND', 'Material authority lookup failed') from exc
    else:
        material_host = (config or {}).get('attachments')
        if material_host is None and app is not None:
            material_host = app.services.get('attachments')
        if material_host is None:
            raise TurnContextError(503, 'MATERIALS_UNBOUND', 'Material authority host is not configured')
        try:
            receipt = material_host.call('lookup', {'session_id': session_id, 'request_key': obj['ref_id']}, auth)
        except Exception as exc:
            status = getattr(exc, 'status', None)
            code = str(getattr(exc, 'code', '') or '')
            if status in (401, 403) or isinstance(exc, PermissionError):
                raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Material is not authorized for this session') from exc
            if status == 404 or isinstance(exc, FileNotFoundError) or code in ('upload_not_found', 'material_not_found'):
                raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', f'Material not found: {obj["ref_id"]}') from exc
            if isinstance(status, int) and 400 <= status < 600:
                raise TurnContextError(status, code.upper() or 'TURN_CONTEXT_OBJECT_UNAVAILABLE', str(exc)) from exc
            raise TurnContextError(503, 'MATERIALS_UNBOUND', 'Material authority lookup failed') from exc

    if not isinstance(receipt, dict):
        raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', f'Material not found: {obj["ref_id"]}')
    status_val = receipt.get('status')
    if status_val not in ('registered', 'bound', 'verified', None):
        raise TurnContextError(409, 'TURN_CONTEXT_OBJECT_UNAVAILABLE', f'Material status "{status_val}" is not active')
    mat_ref = receipt.get('material_ref')
    if not isinstance(mat_ref, dict):
        raise TurnContextError(409, 'TURN_CONTEXT_OBJECT_UNAVAILABLE', 'Core material lookup returned no MaterialRef')

    source_ref = mat_ref.get('source_ref')
    if isinstance(source_ref, dict) and source_ref.get('session_id') is not None:
        if str(source_ref['session_id']) != str(session_id):
            raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Material belongs to another session')
    if receipt.get('session_id') is not None and str(receipt['session_id']) != str(session_id):
        raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Material receipt belongs to another session')

    core_sha = _extract_sha256_hex(mat_ref.get('sha256') or receipt.get('sha256'))
    req_sha = _extract_sha256_hex(obj.get('checksum'))
    if req_sha is not None and core_sha is not None and req_sha != core_sha:
        raise TurnContextError(409, 'TURN_CONTEXT_CHECKSUM_MISMATCH', 'Material checksum does not match Core authority')

    core_ver = mat_ref.get('revision') or receipt.get('version')
    if obj.get('version') is not None and core_ver is not None and str(obj['version']) != str(core_ver):
        raise TurnContextError(409, 'TURN_CONTEXT_STALE_REVISION', 'Material version does not match Core authority')

    resolved: Dict[str, Any] = {
        'kind': 'material',
        'ref_id': obj['ref_id'],
        'authority_verified': True,
        'authority_grant': False,
    }
    final_ver = str(core_ver) if core_ver is not None else obj.get('version')
    if final_ver is not None:
        resolved['version'] = final_ver
    final_sha = ('sha256:' + core_sha) if core_sha is not None else obj.get('checksum')
    if final_sha is not None:
        resolved['checksum'] = final_sha
    title = mat_ref.get('original_name') or obj.get('title')
    if isinstance(title, str) and title.strip():
        resolved['title'] = title.strip()[:512]
    if isinstance(mat_ref.get('mime'), str) and mat_ref['mime'].strip():
        resolved['mime'] = mat_ref['mime'].strip()
    if type(mat_ref.get('bytes')) is int and mat_ref['bytes'] >= 0:
        resolved['bytes'] = mat_ref['bytes']
    return resolved


def _canonical_artifact_version(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r'r(?:[0-9]+|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})', text):
        return text[1:]
    return text


def _resolve_artifact_object(
    obj: Dict[str, Any],
    *,
    auth: Dict[str, Any],
    session_id: str,
    config: Optional[Dict[str, Any]],
    app: Any,
) -> Dict[str, Any]:
    custom = (config or {}).get('resolve_artifact')
    if callable(custom):
        try:
            result = custom(auth, session_id, deepcopy(obj))
        except TurnContextError:
            raise
        except PermissionError as exc:
            raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', str(exc) or 'Artifact access forbidden') from exc
        except FileNotFoundError as exc:
            raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', str(exc) or 'Artifact not found') from exc
        except Exception as exc:
            status = getattr(exc, 'status', None)
            code = getattr(exc, 'code', None)
            if isinstance(status, int) and 400 <= status < 600:
                raise TurnContextError(status, str(code or 'TURN_CONTEXT_OBJECT_FORBIDDEN'), str(exc)) from exc
            raise TurnContextError(503, 'ARTIFACTS_UNBOUND', 'Artifact authority lookup failed') from exc
    else:
        control = (config or {}).get('workshop_control')
        repo_id = (config or {}).get('workshop_deliver_repo_id')
        if app is not None:
            if control is None:
                control = app.services.get('workshop_control')
            if repo_id is None:
                repo_id = app.services.get('workshop_deliver_repo_id')
        if control is None or not callable(getattr(control, 'call', None)):
            raise TurnContextError(503, 'ARTIFACTS_UNBOUND', 'Artifact authority host is not configured')
        payload: Dict[str, Any] = {'output_ref': obj['ref_id'], 'session_id': session_id}
        if isinstance(repo_id, str) and repo_id:
            payload['repo_id'] = repo_id
        if obj.get('version') is not None:
            norm_ver = _canonical_artifact_version(obj['version'])
            if norm_ver is not None:
                payload['version'] = norm_ver
        try:
            result = control.call('delivery.resolve_artifact', payload, auth)
        except Exception as exc:
            status = getattr(exc, 'status', None)
            code = str(getattr(exc, 'code', '') or '')
            if status in (401, 403) or isinstance(exc, PermissionError):
                raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Artifact is not authorized for this session') from exc
            if status == 404 or isinstance(exc, FileNotFoundError):
                raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', f'Artifact not found: {obj["ref_id"]}') from exc
            if isinstance(status, int) and 400 <= status < 600:
                raise TurnContextError(status, code.upper() or 'TURN_CONTEXT_OBJECT_UNAVAILABLE', str(exc)) from exc
            raise TurnContextError(503, 'ARTIFACTS_UNBOUND', 'Artifact authority lookup failed') from exc

    if not isinstance(result, dict):
        raise TurnContextError(404, 'TURN_CONTEXT_OBJECT_NOT_FOUND', f'Artifact not found: {obj["ref_id"]}')
    top_sid = result.get('session_id')
    if top_sid is not None and str(top_sid) != str(session_id):
        raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Artifact belongs to another session')
    item = result.get('item') if isinstance(result.get('item'), dict) else result
    if item.get('session_id') is not None and str(item['session_id']) != str(session_id):
        raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', 'Artifact belongs to another session')

    mat_ref = item.get('material_ref') if isinstance(item.get('material_ref'), dict) else {}
    core_sha = _extract_sha256_hex(item.get('sha256') or mat_ref.get('sha256'))
    req_sha = _extract_sha256_hex(obj.get('checksum'))
    if req_sha is not None and core_sha is not None and req_sha != core_sha:
        raise TurnContextError(409, 'TURN_CONTEXT_CHECKSUM_MISMATCH', 'Artifact checksum does not match Core authority')

    core_ver = item.get('version') or mat_ref.get('revision') or item.get('revision')
    norm_req_ver = _canonical_artifact_version(obj.get('version'))
    norm_core_ver = _canonical_artifact_version(core_ver)
    if norm_req_ver is not None and norm_core_ver is not None and norm_req_ver != norm_core_ver:
        raise TurnContextError(409, 'TURN_CONTEXT_STALE_REVISION', 'Artifact version does not match Core authority')

    unverified_fields: List[str] = []
    if req_sha is not None and core_sha is None:
        unverified_fields.append('checksum')
    if norm_req_ver is not None and norm_core_ver is None:
        unverified_fields.append('version')
    authority_verified = bool(not unverified_fields and (core_sha is not None or norm_core_ver is not None))

    resolved: Dict[str, Any] = {
        'kind': 'artifact',
        'ref_id': str(item.get('output_ref') or obj['ref_id']),
        'authority_verified': authority_verified,
        'authority_grant': False,
    }
    if unverified_fields:
        resolved['unverified_fields'] = unverified_fields
    if norm_core_ver is not None:
        resolved['version'] = norm_core_ver
    if core_sha is not None:
        resolved['checksum'] = 'sha256:' + core_sha
    title = item.get('name') or mat_ref.get('original_name') or obj.get('title')
    if isinstance(title, str) and title.strip():
        resolved['title'] = title.strip()[:512]
    return resolved


def _parse_control_ref(ref_id: str, origin: Dict[str, Any]) -> Tuple[str, str]:
    if ':' in ref_id:
        mid, bid = ref_id.split(':', 1)
        if mid.strip() and bid.strip():
            return mid.strip(), bid.strip()
    if origin.get('message_id') and origin.get('block_id'):
        if ref_id == origin['block_id'] or ref_id == f"{origin['message_id']}:{origin['block_id']}":
            return str(origin['message_id']), str(origin['block_id'])
    raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'control_state ref_id must be "<message_id>:<block_id>"')


def _resolve_control_state_object(
    obj: Dict[str, Any],
    *,
    origin: Dict[str, Any],
    auth: Dict[str, Any],
    session_id: str,
    config: Optional[Dict[str, Any]],
    app: Any,
    allow_newer_revision: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    mid, bid = _parse_control_ref(obj['ref_id'], origin)
    expected_rev: Optional[int] = None
    if obj.get('version') is not None:
        if not re.fullmatch(r'0|[1-9][0-9]*', str(obj['version'])):
            raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'control_state object version must be a non-negative integer string')
        expected_rev = int(obj['version'])
    elif origin.get('message_id') == mid and origin.get('block_id') == bid:
        expected_rev = origin.get('expected_state_revision')

    repo = _get_block_repository(config, app)
    _record, block = _resolve_core_block(
        repo=repo,
        auth=auth,
        session_id=session_id,
        message_id=mid,
        block_id=bid,
        expected_state_revision=expected_rev,
        content_generation=origin.get('content_generation') if (origin.get('message_id') == mid and origin.get('block_id') == bid) else None,
        allow_newer_revision=allow_newer_revision,
    )
    resolved: Dict[str, Any] = {
        'kind': 'control_state',
        'ref_id': f'{mid}:{bid}',
        'version': str(expected_rev if (allow_newer_revision and expected_rev is not None) else block['state_revision']),
        'authority_verified': True,
        'authority_grant': False,
    }
    if obj.get('title'):
        resolved['title'] = obj['title']
    return resolved, deepcopy(block.get('state') or {})


def resolve_turn_context(
    raw_context: Any,
    *,
    auth: Dict[str, Any],
    session_id: str,
    config: Optional[Dict[str, Any]] = None,
    app: Any = None,
) -> Optional[Dict[str, Any]]:
    """Parse and authoritatively resolve ``turn_context`` against Core.

    Returns ``None`` when ``raw_context`` is ``None``.
    """
    parsed = parse_turn_context(raw_context)
    if parsed is None:
        return None

    _verify_session_authority(auth, session_id, config)

    origin = dict(parsed['origin'])
    if 'session_id' in origin and origin['session_id'] != session_id:
        raise TurnContextError(
            403,
            'TURN_CONTEXT_SESSION_MISMATCH',
            'turn_context origin.session_id does not match target session',
        )
    origin['session_id'] = session_id

    resolved_branch = _verify_branch_authority(
        auth,
        session_id,
        origin.get('branch_path'),
        config=config,
        app=app,
        frozen_mode=False,
    )
    if resolved_branch is not None:
        origin['branch_path'] = resolved_branch

    resolved_confirmed_state: Dict[str, Any] = {}
    has_core_state_source = False

    # 1. Resolve origin block if referenced.
    if origin.get('block_id') is not None:
        repo = _get_block_repository(config, app)
        record, block = _resolve_core_block(
            repo=repo,
            auth=auth,
            session_id=session_id,
            message_id=str(origin['message_id']),
            block_id=str(origin['block_id']),
            expected_state_revision=origin.get('expected_state_revision'),
            content_generation=origin.get('content_generation'),
            allow_newer_revision=False,
        )
        core_state = deepcopy(block.get('state') or {})
        origin['expected_state_revision'] = block['state_revision']
        if record.get('content_generation') is not None:
            origin['content_generation'] = record['content_generation']
        client_confirmed = parsed['confirmed_state']
        if client_confirmed:
            if client_confirmed != core_state and client_confirmed != {origin['block_id']: core_state}:
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_STATE_MISMATCH',
                    'Client confirmed_state does not match Core persisted block state',
                )
        resolved_confirmed_state = core_state
        has_core_state_source = True

    # 2. Resolve objects on Core authority.
    resolved_objects: List[Dict[str, Any]] = []
    control_object_states: Dict[str, Dict[str, Any]] = {}
    custom_obj_resolver = (config or {}).get('resolve_object')

    for obj in parsed['objects']:
        kind = obj['kind']
        if kind == 'material':
            resolved_objects.append(_resolve_material_object(obj, auth=auth, session_id=session_id, config=config, app=app))
        elif kind == 'artifact':
            resolved_objects.append(_resolve_artifact_object(obj, auth=auth, session_id=session_id, config=config, app=app))
        elif kind == 'control_state':
            resolved_ctrl, ctrl_state = _resolve_control_state_object(
                obj,
                origin=origin,
                auth=auth,
                session_id=session_id,
                config=config,
                app=app,
                allow_newer_revision=False,
            )
            resolved_objects.append(resolved_ctrl)
            control_object_states[resolved_ctrl['ref_id']] = ctrl_state
            has_core_state_source = True
        elif kind == 'source':
            resolved_objects.append({
                **deepcopy(obj),
                'authority_verified': True,
                'authority_grant': False,
            })
        else:
            # plugin_tool / agent_result: never grants execution authority on its own.
            if callable(custom_obj_resolver):
                try:
                    extra = custom_obj_resolver(auth, session_id, deepcopy(obj))
                except TurnContextError:
                    raise
                except PermissionError as exc:
                    raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', str(exc) or 'Object access forbidden') from exc
                except Exception as exc:
                    status = getattr(exc, 'status', None)
                    code = getattr(exc, 'code', None)
                    if isinstance(status, int) and 400 <= status < 600:
                        raise TurnContextError(status, str(code or 'TURN_CONTEXT_OBJECT_FORBIDDEN'), str(exc)) from exc
                    raise TurnContextError(503, 'TURN_CONTEXT_AUTHORITY_UNAVAILABLE', 'Object authority lookup failed') from exc
                if extra is False:
                    raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', f'Object "{obj["ref_id"]}" is not authorized')
            resolved_objects.append({
                **deepcopy(obj),
                'authority_verified': callable(custom_obj_resolver),
                'authority_grant': False,
            })

    # Populate confirmed_state from control_state objects if origin block wasn't directly given.
    if not origin.get('block_id') and control_object_states:
        if len(control_object_states) == 1:
            only_state = next(iter(control_object_states.values()))
            only_ref = next(iter(control_object_states.keys()))
            client_confirmed = parsed['confirmed_state']
            if client_confirmed and client_confirmed != only_state and client_confirmed != {only_ref: only_state}:
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_STATE_MISMATCH',
                    'Client confirmed_state does not match Core control_state object',
                )
            resolved_confirmed_state = only_state
        else:
            client_confirmed = parsed['confirmed_state']
            if client_confirmed and client_confirmed != control_object_states:
                raise TurnContextError(
                    409,
                    'TURN_CONTEXT_STATE_MISMATCH',
                    'Client confirmed_state does not match Core control_state objects',
                )
            resolved_confirmed_state = control_object_states

    if parsed['confirmed_state'] and not has_core_state_source:
        raise TurnContextError(
            400,
            'UNVERIFIED_CONFIRMED_STATE',
            'confirmed_state requires a Core-backed origin block or control_state reference',
        )

    resolved = {
        'schema_version': TURN_CONTEXT_SCHEMA_VERSION,
        'mode': parsed['mode'],
        'origin': origin,
        'objects': resolved_objects,
        'confirmed_state': resolved_confirmed_state,
        'draft_state': deepcopy(parsed['draft_state']) if parsed['draft_state'] is not None else None,
        'authority': {
            'verified': True,
            'session_id': session_id,
            'branch_path': origin.get('branch_path'),
            'mode_grants_authority': False,
            'draft_is_confirmed': False,
        },
    }
    if parsed.get('approval_policy') is not None:
        resolved['approval_policy'] = deepcopy(parsed['approval_policy'])
    return resolved


def _snapshot_digest(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return 'sha256:' + hashlib.sha256(canonical).hexdigest()


def freeze_turn_context_snapshot(
    resolved_context: Dict[str, Any],
    *,
    request_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Freeze a Core-resolved turn_context for immutable queue execution."""
    core_payload = {
        'schema_version': resolved_context['schema_version'],
        'mode': resolved_context['mode'],
        'origin': deepcopy(resolved_context['origin']),
        'objects': deepcopy(resolved_context['objects']),
        'confirmed_state': deepcopy(resolved_context['confirmed_state']),
        'draft_state': deepcopy(resolved_context['draft_state']) if resolved_context.get('draft_state') is not None else None,
    }
    if resolved_context.get('approval_policy') is not None:
        core_payload['approval_policy'] = deepcopy(resolved_context['approval_policy'])
    if request_key and not core_payload['origin'].get('request_key'):
        core_payload['origin']['request_key'] = request_key
    digest = _snapshot_digest(core_payload)
    return {
        **core_payload,
        'authority': {
            **deepcopy(resolved_context.get('authority') or {}),
            'verified': True,
            'frozen': True,
            'mode_grants_authority': False,
            'draft_is_confirmed': False,
        },
        'frozen_at': time.time(),
        'snapshot_digest': digest,
    }


def recheck_frozen_turn_context(
    snapshot: Dict[str, Any],
    *,
    auth: Dict[str, Any],
    session_id: str,
    config: Optional[Dict[str, Any]] = None,
    app: Any = None,
) -> Dict[str, Any]:
    """Re-validate live permissions for a frozen queue snapshot at dequeue time.

    Preserves the frozen ``confirmed_state``, ``objects``, ``mode``, and
    ``expected_state_revision`` even when subsequent UI edits advanced Core's
    ``state_revision`` (e.g. ``3 -> 4``), while failing closed if live
    session/branch/material/artifact/block authority was revoked.
    """
    if not isinstance(snapshot, dict) or snapshot.get('schema_version') != TURN_CONTEXT_SCHEMA_VERSION:
        raise TurnContextError(400, 'INVALID_TURN_CONTEXT', 'Invalid frozen turn_context snapshot')

    core_payload = {
        'schema_version': snapshot['schema_version'],
        'mode': snapshot['mode'],
        'origin': snapshot.get('origin') or {},
        'objects': snapshot.get('objects') or [],
        'confirmed_state': snapshot.get('confirmed_state') or {},
        'draft_state': snapshot.get('draft_state'),
    }
    if snapshot.get('approval_policy') is not None:
        core_payload['approval_policy'] = snapshot['approval_policy']
    expected_digest = snapshot.get('snapshot_digest')
    if not isinstance(expected_digest, str) or expected_digest != _snapshot_digest(core_payload):
        raise TurnContextError(409, 'TURN_CONTEXT_SNAPSHOT_CORRUPT', 'Frozen turn_context snapshot integrity check failed')

    _verify_session_authority(auth, session_id, config)

    origin = core_payload['origin']
    if origin.get('session_id') != session_id:
        raise TurnContextError(403, 'TURN_CONTEXT_SESSION_MISMATCH', 'Frozen turn_context belongs to another session')

    _verify_branch_authority(
        auth,
        session_id,
        origin.get('branch_path'),
        config=config,
        app=app,
        frozen_mode=True,
    )

    # Re-verify block ownership & non-failed status without overwriting frozen confirmed_state.
    if origin.get('block_id') is not None:
        repo = _get_block_repository(config, app)
        _resolve_core_block(
            repo=repo,
            auth=auth,
            session_id=session_id,
            message_id=str(origin['message_id']),
            block_id=str(origin['block_id']),
            expected_state_revision=origin.get('expected_state_revision'),
            content_generation=origin.get('content_generation'),
            allow_newer_revision=True,
        )

    # Re-verify live object permissions without mutating the frozen snapshot.
    custom_obj_resolver = (config or {}).get('resolve_object')
    for obj in core_payload['objects']:
        kind = obj.get('kind')
        if kind == 'material':
            _resolve_material_object(obj, auth=auth, session_id=session_id, config=config, app=app)
        elif kind == 'artifact':
            _resolve_artifact_object(obj, auth=auth, session_id=session_id, config=config, app=app)
        elif kind == 'control_state':
            _resolve_control_state_object(
                obj,
                origin=origin,
                auth=auth,
                session_id=session_id,
                config=config,
                app=app,
                allow_newer_revision=True,
            )
        elif kind in ('plugin_tool', 'agent_result') and callable(custom_obj_resolver):
            try:
                ok = custom_obj_resolver(auth, session_id, deepcopy(obj))
            except TurnContextError:
                raise
            except PermissionError as exc:
                raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', str(exc) or 'Object access revoked') from exc
            except Exception as exc:
                status = getattr(exc, 'status', None)
                code = getattr(exc, 'code', None)
                if isinstance(status, int) and 400 <= status < 600:
                    raise TurnContextError(status, str(code or 'TURN_CONTEXT_OBJECT_FORBIDDEN'), str(exc)) from exc
                raise TurnContextError(503, 'TURN_CONTEXT_AUTHORITY_UNAVAILABLE', 'Object authority re-check failed') from exc
            if ok is False:
                raise TurnContextError(403, 'TURN_CONTEXT_OBJECT_FORBIDDEN', f'Object "{obj.get("ref_id")}" is no longer authorized')

    return deepcopy(snapshot)


def format_turn_context_instructions(resolved_context: Dict[str, Any]) -> str:
    """Format a resolved turn_context into a trusted ephemeral instruction block.

    Keeps Core-confirmed state strictly separated from any unconfirmed draft
    state and states explicitly that mode never grants execution permissions.
    """
    payload: Dict[str, Any] = {
        'schema_version': resolved_context['schema_version'],
        'mode': resolved_context['mode'],
        'mode_grants_authority': False,
        'origin': resolved_context.get('origin') or {},
        'objects': resolved_context.get('objects') or [],
        'confirmed_state': resolved_context.get('confirmed_state') or {},
        'confirmed_state_authority': 'core',
    }
    if resolved_context.get('draft_state') is not None:
        payload['unconfirmed_draft_state'] = resolved_context['draft_state']
        payload['draft_state_confirmed'] = False
    if (resolved_context.get('authority') or {}).get('frozen') is True:
        payload['queued_snapshot_frozen'] = True

    lines = [
        '[mimi-turn-context]',
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
        'Mode is a response tendency only and grants zero permissions or tool authority.',
    ]
    if resolved_context.get('draft_state') is not None:
        lines.append('unconfirmed_draft_state is NOT confirmed by Core; treat confirmed_state as the only confirmed state.')
    lines.append('[/mimi-turn-context]')
    return '\n'.join(lines)
