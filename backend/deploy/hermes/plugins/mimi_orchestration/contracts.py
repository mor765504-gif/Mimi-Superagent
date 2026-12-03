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


HANDOFF_STAGES = ('Durable', 'Routed', 'Consumed', 'Accepted')
SPEAKER_MODES = ('autonomous', 'targeted', 'mention', 'reply', 'everyone')
COLLAB_MESSAGE_KINDS = (
    'discussion_message',
    'handoff_request',
    'handoff_result',
    'task_delegation',
    'progress_update',
    'blocked_notice',
    'revision_invalidation',
    'permission_approval',
    'sensitive_login',
    'payment_takeover',
)
DEFAULT_HOP_BUDGET = 6
_HEX64_RE = re.compile(r'^[0-9a-fA-F]{64}$')


def _safe_token(value, code):
    if not isinstance(value, str):
        raise ContractError(code)
    text = value.strip()
    if not text or '\0' in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ContractError(code)
    return text


def _safe_logical_ref(value, code):
    text = _safe_token(value, code)
    lowered = text.lower()
    if (
        text.startswith(('/', '\\', '~'))
        or '..' in text
        or '\\' in text
        or lowered.startswith(('file://', 'file:/', 'javascript:', 'data:'))
    ):
        raise ContractError(code)
    return text


def _normalize_sha256(value, code='ATTACHMENT_SHA256_INVALID'):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ContractError(code)
    cleaned = value.strip()
    if cleaned.lower().startswith('sha256:'):
        cleaned = cleaned[7:]
    if not _HEX64_RE.fullmatch(cleaned):
        raise ContractError(code)
    return cleaned.lower()


def validate_handoff_attachment(ref, *, expected_profile=None, expected_group_id=None, require_sha256=False):
    """Validate an immutable artifact/file/image/ResultCapsule reference for handoff."""
    if not isinstance(ref, dict):
        raise ContractError('ATTACHMENT_INVALID')
    kind = ref.get('kind') or ('result_capsule' if 'result_ref' in ref else 'artifact')
    kind = _safe_token(str(kind), 'ATTACHMENT_INVALID')
    raw_id = ref.get('result_ref') or ref.get('artifact_id') or ref.get('ref') or ref.get('material_id')
    ref_id = _safe_logical_ref(raw_id, 'ATTACHMENT_REF_INVALID')
    sha = _normalize_sha256(
        ref.get('sha256') or ref.get('content_sha256') or ref.get('expected_sha256')
    )
    if require_sha256 and sha is None:
        raise ContractError('ATTACHMENT_SHA256_MISSING')
    if '@sha256:' in ref_id and sha is not None:
        _, ref_digest = ref_id.rsplit('@sha256:', 1)
        if _HEX64_RE.fullmatch(ref_digest) and ref_digest.lower() != sha:
            raise ContractError('ATTACHMENT_SHA256_MISMATCH')
    att_profile = ref.get('profile')
    if att_profile is not None:
        att_profile = _safe_token(att_profile, 'CROSS_PROFILE_FORBIDDEN')
        if expected_profile is not None and att_profile != expected_profile:
            raise ContractError('CROSS_PROFILE_FORBIDDEN')
    allowed_groups = ref.get('allowed_groups')
    if allowed_groups is not None:
        if not isinstance(allowed_groups, (list, tuple, set, frozenset)):
            raise ContractError('UNAUTHORIZED_ATTACHMENT')
        if expected_group_id is not None and expected_group_id not in allowed_groups:
            raise ContractError('UNAUTHORIZED_ATTACHMENT')
    out = {
        'kind': kind,
        'ref': ref_id,
        'immutable': True,
    }
    if sha is not None:
        out['sha256'] = sha
    if 'version' in ref and ref['version'] is not None:
        out['version'] = ref['version']
    if 'revision' in ref and ref['revision'] is not None:
        if type(ref['revision']) is not int or ref['revision'] < 1:
            raise ContractError('ATTACHMENT_INVALID')
        out['revision'] = ref['revision']
    for opt in ('result_ref', 'artifact_id', 'mime', 'name', 'original_name', 'source_session_id', 'source_group_id', 'profile', 'task_id', 'result_id'):
        if ref.get(opt) is not None:
            out[opt] = _safe_token(str(ref[opt]), 'ATTACHMENT_INVALID') if opt != 'mime' else str(ref[opt]).strip()
    if allowed_groups is not None:
        out['allowed_groups'] = sorted(str(g) for g in allowed_groups)
    return out


def validate_handoff_envelope(envelope, *, expected_scope=None, expected_profile=None, expected_group_id=None):
    """Validate and normalize a COL02 cross-window / cross-group async handoff envelope."""
    if not isinstance(envelope, dict):
        raise ContractError('HANDOFF_ENVELOPE_INVALID')
    message_id = _safe_token(envelope.get('message_id'), 'MESSAGE_ID_INVALID')
    source_session_id = validate_session_id(envelope.get('source_session_id'))
    target_session_id = validate_session_id(envelope.get('target_session_id'))
    revision = envelope.get('revision', 1)
    if type(revision) is not int or revision < 1:
        raise ContractError('REVISION_INVALID')
    task_id = _safe_token(envelope['task_id'], 'TASK_ID_INVALID') if envelope.get('task_id') is not None else None
    attempt_id = _safe_token(envelope['attempt_id'], 'ATTEMPT_ID_INVALID') if envelope.get('attempt_id') is not None else None
    source_group_id = _safe_token(envelope['source_group_id'], 'GROUP_ID_INVALID') if envelope.get('source_group_id') is not None else None
    target_group_id = _safe_token(envelope['target_group_id'], 'GROUP_ID_INVALID') if envelope.get('target_group_id') is not None else None
    if expected_group_id is not None and target_group_id is not None and target_group_id != expected_group_id:
        raise ContractError('WRONG_GROUP')

    scope_ref = _safe_token(envelope['scope_ref'], 'SCOPE_INVALID') if envelope.get('scope_ref') is not None else None
    principal_ref = _safe_token(envelope['principal_ref'], 'PRINCIPAL_INVALID') if envelope.get('principal_ref') is not None else None
    profile = _safe_token(envelope['profile'], 'PROFILE_INVALID') if envelope.get('profile') is not None else None
    if expected_scope is not None and scope_ref is not None and scope_ref != expected_scope:
        raise ContractError('SCOPE_MISMATCH')
    if expected_profile is not None and profile is not None and profile != expected_profile:
        raise ContractError('CROSS_PROFILE_FORBIDDEN')

    grant_ref = envelope.get('grant_ref')
    if grant_ref is None:
        raise ContractError('GRANT_REF_REQUIRED')
    if isinstance(grant_ref, dict):
        grant_id = _safe_token(grant_ref.get('grant_id'), 'GRANT_REF_REQUIRED')
        normalized_grant_ref = dict(grant_ref, grant_id=grant_id)
    else:
        normalized_grant_ref = _safe_token(grant_ref, 'GRANT_REF_REQUIRED')

    hop_budget = envelope.get('hop_budget', DEFAULT_HOP_BUDGET)
    if type(hop_budget) is not int or hop_budget < 0 or hop_budget > 32:
        raise ContractError('HOP_BUDGET_INVALID')
    raw_chain = envelope.get('causality_chain', [])
    if not isinstance(raw_chain, (list, tuple)):
        raise ContractError('CAUSALITY_CHAIN_INVALID')
    causality_chain = list(raw_chain)
    hop_count = envelope.get('hop_count', len(causality_chain))
    if type(hop_count) is not int or hop_count < 0:
        raise ContractError('HOP_COUNT_INVALID')
    if hop_count > hop_budget or len(causality_chain) > hop_budget:
        raise ContractError('HOP_BUDGET_EXCEEDED')

    kind = envelope.get('kind', 'handoff_request')
    if kind not in COLLAB_MESSAGE_KINDS:
        raise ContractError('HANDOFF_KIND_INVALID')

    idempotency_key = envelope.get('idempotency_key')
    if idempotency_key is None:
        idempotency_key = stable_id(
            'handoff-idem',
            message_id,
            source_session_id,
            target_session_id,
            task_id or '',
            attempt_id or '',
            revision,
        )
    else:
        idempotency_key = _safe_token(idempotency_key, 'IDEMPOTENCY_KEY_INVALID')

    delivery_id = envelope.get('delivery_id')
    if delivery_id is None:
        delivery_id = stable_id(
            'handoff-delivery',
            message_id,
            source_session_id,
            target_session_id,
            task_id or '',
            attempt_id or '',
            revision,
        )
    else:
        delivery_id = _safe_token(delivery_id, 'DELIVERY_ID_INVALID')

    raw_attachments = envelope.get('attachments')
    if raw_attachments is None:
        raw_attachments = envelope.get('artifact_refs') or []
    if not isinstance(raw_attachments, (list, tuple)):
        raise ContractError('ATTACHMENT_INVALID')
    attachments = [
        validate_handoff_attachment(
            item,
            expected_profile=expected_profile or profile,
            expected_group_id=target_group_id or expected_group_id,
        )
        for item in raw_attachments
    ]

    capsule_refs = []
    raw_capsules = envelope.get('capsule_refs') or []
    if not isinstance(raw_capsules, (list, tuple)):
        raise ContractError('RESULT_CAPSULE_INVALID')
    for cap in raw_capsules:
        if isinstance(cap, dict):
            capsule_refs.append(dict(cap))
        else:
            raise ContractError('RESULT_CAPSULE_INVALID')

    mentions = envelope.get('mentions') or []
    if not isinstance(mentions, (list, tuple)) or any(not isinstance(m, str) or not m.strip() for m in mentions):
        raise ContractError('MENTIONS_INVALID')

    out = {
        'schema_version': 'mimi_handoff/1',
        'kind': kind,
        'message_id': message_id,
        'delivery_id': delivery_id,
        'idempotency_key': idempotency_key,
        'source_session_id': source_session_id,
        'target_session_id': target_session_id,
        'source_group_id': source_group_id,
        'target_group_id': target_group_id,
        'source_window_id': _safe_token(envelope['source_window_id'], 'WINDOW_ID_INVALID') if envelope.get('source_window_id') is not None else None,
        'target_window_id': _safe_token(envelope['target_window_id'], 'WINDOW_ID_INVALID') if envelope.get('target_window_id') is not None else None,
        'source_seat_id': _safe_token(envelope['source_seat_id'], 'SEAT_ID_INVALID') if envelope.get('source_seat_id') is not None else None,
        'target_seat_id': _safe_token(envelope['target_seat_id'], 'SEAT_ID_INVALID') if envelope.get('target_seat_id') is not None else None,
        'task_id': task_id,
        'attempt_id': attempt_id,
        'revision': revision,
        'causality_chain': causality_chain,
        'hop_count': hop_count,
        'hop_budget': hop_budget,
        'grant_ref': normalized_grant_ref,
        'scope_ref': scope_ref,
        'principal_ref': principal_ref,
        'profile': profile,
        'reply_to': _safe_token(envelope['reply_to'], 'REPLY_TO_INVALID') if envelope.get('reply_to') is not None else None,
        'mentions': [m.strip() for m in mentions],
        'body': envelope.get('body') if isinstance(envelope.get('body'), str) else '',
        'summary': envelope.get('summary') if isinstance(envelope.get('summary'), str) else '',
        'attachments': attachments,
        'capsule_refs': capsule_refs,
        'requires_formal_task': bool(envelope.get('requires_formal_task', False)),
        'steer': bool(envelope.get('steer', False)),
    }
    out['envelope_sha256'] = stable_id({k: v for k, v in out.items() if k != 'envelope_sha256'})
    return out


def build_handoff_envelope(
    *,
    message_id,
    source_session_id,
    target_session_id,
    grant_ref,
    revision=1,
    source_group_id=None,
    target_group_id=None,
    source_window_id=None,
    target_window_id=None,
    source_seat_id=None,
    target_seat_id=None,
    task_id=None,
    attempt_id=None,
    causality_chain=(),
    hop_count=None,
    hop_budget=DEFAULT_HOP_BUDGET,
    scope_ref=None,
    principal_ref=None,
    profile=None,
    kind='handoff_request',
    body='',
    summary='',
    reply_to=None,
    mentions=(),
    attachments=(),
    capsule_refs=(),
    idempotency_key=None,
    delivery_id=None,
    requires_formal_task=False,
    steer=False,
):
    raw = {
        'kind': kind,
        'message_id': message_id,
        'delivery_id': delivery_id,
        'idempotency_key': idempotency_key,
        'source_session_id': source_session_id,
        'target_session_id': target_session_id,
        'source_group_id': source_group_id,
        'target_group_id': target_group_id,
        'source_window_id': source_window_id,
        'target_window_id': target_window_id,
        'source_seat_id': source_seat_id,
        'target_seat_id': target_seat_id,
        'task_id': task_id,
        'attempt_id': attempt_id,
        'revision': revision,
        'causality_chain': list(causality_chain),
        'hop_count': len(causality_chain) if hop_count is None else hop_count,
        'hop_budget': hop_budget,
        'grant_ref': grant_ref,
        'scope_ref': scope_ref,
        'principal_ref': principal_ref,
        'profile': profile,
        'reply_to': reply_to,
        'mentions': list(mentions),
        'body': body,
        'summary': summary,
        'attachments': list(attachments),
        'capsule_refs': list(capsule_refs),
        'requires_formal_task': requires_formal_task,
        'steer': steer,
    }
    return validate_handoff_envelope(raw)


def verify_handoff_grant(
    envelope,
    grant,
    *,
    target_group_id=None,
    target_profile=None,
    target_session_id=None,
    current_revision=None,
):
    """Enforce MGRS G05/G07 grant, revision, group, profile, and attachment rules."""
    if not isinstance(grant, dict):
        raise ContractError('GRANT_MISSING')
    if grant.get('revoked') is True:
        raise ContractError('GRANT_REVOKED')
    grant_ref = envelope.get('grant_ref')
    env_grant_id = grant_ref.get('grant_id') if isinstance(grant_ref, dict) else grant_ref
    if not env_grant_id or grant.get('grant_id') != env_grant_id:
        raise ContractError('GRANT_MISMATCH')
    if grant.get('scope_ref') is not None and envelope.get('scope_ref') is not None and grant['scope_ref'] != envelope['scope_ref']:
        raise ContractError('SCOPE_MISMATCH')
    if grant.get('principal_ref') is not None and envelope.get('principal_ref') is not None and grant['principal_ref'] != envelope['principal_ref']:
        raise ContractError('PRINCIPAL_MISMATCH')

    env_profile = envelope.get('profile')
    grant_profile = grant.get('profile')
    if env_profile is not None and grant_profile is not None and env_profile != grant_profile:
        raise ContractError('CROSS_PROFILE_FORBIDDEN')
    if target_profile is not None:
        if grant_profile is not None and grant_profile != target_profile:
            raise ContractError('CROSS_PROFILE_FORBIDDEN')
        if env_profile is not None and env_profile != target_profile:
            raise ContractError('CROSS_PROFILE_FORBIDDEN')

    if current_revision is not None and envelope.get('revision') != current_revision:
        raise ContractError('STALE_REVISION')
    if grant.get('min_revision') is not None and envelope.get('revision', 0) < grant['min_revision']:
        raise ContractError('STALE_REVISION')

    effective_group = target_group_id if target_group_id is not None else envelope.get('target_group_id')
    if target_group_id is not None and envelope.get('target_group_id') is not None and envelope['target_group_id'] != target_group_id:
        raise ContractError('WRONG_GROUP')
    allowed_groups = grant.get('allowed_groups')
    if allowed_groups is not None and effective_group is not None and effective_group not in allowed_groups:
        raise ContractError('WRONG_GROUP')

    effective_session = target_session_id if target_session_id is not None else envelope.get('target_session_id')
    if target_session_id is not None and envelope.get('target_session_id') != target_session_id:
        raise ContractError('SESSION_FORBIDDEN')
    allowed_sessions = grant.get('allowed_sessions')
    if allowed_sessions is not None and effective_session not in allowed_sessions:
        raise ContractError('SESSION_FORBIDDEN')

    allowed_artifacts = grant.get('allowed_artifacts')
    for att in envelope.get('attachments', ()):
        if att.get('profile') is not None and grant_profile is not None and att['profile'] != grant_profile:
            raise ContractError('CROSS_PROFILE_FORBIDDEN')
        if att.get('allowed_groups') is not None and effective_group is not None and effective_group not in att['allowed_groups']:
            raise ContractError('UNAUTHORIZED_ATTACHMENT')
        if allowed_artifacts is not None:
            candidates = {x for x in (att.get('ref'), att.get('artifact_id'), att.get('result_ref')) if x}
            if not (candidates & set(allowed_artifacts)):
                raise ContractError('UNAUTHORIZED_ATTACHMENT')
    for cap in envelope.get('capsule_refs', ()):
        if cap.get('profile') is not None and grant_profile is not None and cap['profile'] != grant_profile:
            raise ContractError('CROSS_PROFILE_FORBIDDEN')
        if allowed_artifacts is not None:
            ref = cap.get('result_ref')
            if ref and ref not in allowed_artifacts:
                raise ContractError('UNAUTHORIZED_ATTACHMENT')
    return True

