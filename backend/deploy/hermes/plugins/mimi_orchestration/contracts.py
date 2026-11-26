"""Small JSON-only v1 contract helpers; trusted host context is never model input."""
import hashlib
import json
import re

_SEAT_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
_SESSION_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,255}$')
_MCP_SCOPE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,159}$')
_SECRET_LIKE_PREFIXES = ('sk-', 'ghp_', 'gho_', 'xoxb-', 'xoxp-', 'akia', 'bearer ', 'token=', 'api_key=')


class ContractError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def stable_id(*parts):
    return hashlib.sha256(canonical(parts).encode()).hexdigest()


def claims(value):
    if isinstance(value, list):
        pairs = [(v['resource_key'], v.get('units', 1)) for v in value]
        if len({k for k, _ in pairs}) != len(pairs):
            raise ContractError('RESOURCE_INVALID')
        value = dict(pairs)
    if not isinstance(value, dict) or any(not isinstance(k, str) or not k.strip() or
            type(v) is not int or v <= 0 for k, v in value.items()):
        raise ContractError('RESOURCE_INVALID')
    return dict(sorted(value.items()))


def response(request_id, outcome, refs=None, revision=None, waiting_reason=None):
    return dict(request_id=request_id, outcome=outcome, refs=refs or {},
                revision=revision, waiting_reason=waiting_reason)


def sanitize_seat_id(value):
    """Validate a safe per-seat directory token (never a path or traversal)."""
    if not isinstance(value, str):
        raise ContractError('SEAT_ID_INVALID')
    text = value.strip()
    if (not text or text in ('.', '..') or '/' in text or '\\' in text
            or '..' in text or '\0' in text or not _SEAT_ID_RE.fullmatch(text)):
        raise ContractError('SEAT_ID_INVALID')
    return text


def validate_session_id(value):
    """Validate an external agent session ID token (blocks flag injection/control chars)."""
    if not isinstance(value, str):
        raise ContractError('SESSION_ID_INVALID')
    text = value.strip()
    if (not text or text.startswith('-') or '\0' in text or '..' in text
            or any(ch.isspace() for ch in text) or not _SESSION_ID_RE.fullmatch(text)):
        raise ContractError('SESSION_ID_INVALID')
    return text


def validate_mcp_tool_scopes(scopes):
    """Validate explicit host-authorized S1 MCP tool scope tokens (no wildcards or secrets)."""
    if scopes is None:
        return ()
    if isinstance(scopes, (str, bytes)) or not isinstance(scopes, (list, tuple, set, frozenset)):
        raise ContractError('MCP_SCOPE_INVALID')
    normalized = set()
    for raw in scopes:
        if not isinstance(raw, str):
            raise ContractError('MCP_SCOPE_INVALID')
        text = raw.strip()
        lowered = text.lower()
        if (not text or '*' in text or '..' in text or '\\' in text or '\0' in text
                or any(ch.isspace() for ch in text)
                or any(lowered.startswith(prefix) for prefix in _SECRET_LIKE_PREFIXES)
                or not _MCP_SCOPE_RE.fullmatch(text)):
            raise ContractError('MCP_SCOPE_INVALID')
        normalized.add(text)
    return tuple(sorted(normalized))
