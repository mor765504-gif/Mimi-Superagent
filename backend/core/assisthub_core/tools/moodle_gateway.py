"""New-kind envelopes, confirmation-aware reads and host-injected dispatch.

No Store, adapter import, private directory or writer connection is used.
The Core envelope hashes the entire payload. snapshot_hash is a separate
content identity; confirmation metadata does not rewrite the original envelope.
"""
import copy
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote
from assisthub_core import contracts

TOOL_NAMES = ('search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
              'get_moodle_changes', 'export_moodle_materials')
PERMISSION_LEVELS = {name: 'P1' if name == 'export_moodle_materials' else 'P0' for name in TOOL_NAMES}
# Closed MCP schemas mirrored from the gateway; the frozen integration test
# checks equality. Core-only stdio must remain importable without adapters.
_FRESH = {'type': 'string', 'enum': ['cached', 'current', 'force'], 'default': 'cached'}
_SCOPE = {'type': ['object', 'null'], 'properties': {k: {'type': 'string'}
          for k in ('course', 'term', 'campus', 'kind')}, 'additionalProperties': False}
# Optional site/account identity lets callers reuse returned G0 ObjectRefs.
# These are compared to the host binding, never used to select an account.
_REF = {'type': 'object', 'properties': {'site_ref': {'type': 'string'},
    'account_ref': {'type': 'string'}, 'course_id': {'type': ['integer', 'string']},
    'kind': {'type': 'string'}, 'object_id': {'type': ['integer', 'string']}},
    'required': ['course_id', 'kind', 'object_id'], 'additionalProperties': False}
_PROPS = {
    'search_moodle': {'query': {'type': 'string'}, 'scope': _SCOPE, 'freshness': _FRESH},
    'read_moodle': {'object_ref': _REF, 'freshness': _FRESH},
    'get_moodle_assignment_bundle': {'object_ref': _REF, 'query': {'type': 'string'},
        'include_personal': {'type': 'boolean', 'default': False}, 'freshness': _FRESH},
    'get_moodle_changes': {'scope': _SCOPE, 'freshness': _FRESH},
    'export_moodle_materials': {'bundle_ref': {'type': 'string'},
        'format': {'type': 'string', 'enum': ['original_package'], 'default': 'original_package'}},
}
_REQUIRED = {'search_moodle': ['query'], 'read_moodle': ['object_ref'],
             'export_moodle_materials': ['bundle_ref']}
TOOL_SPECS = []
for name in TOOL_NAMES:
    schema = {'type': 'object', 'properties': _PROPS[name], 'additionalProperties': False,
              'required': _REQUIRED.get(name, [])}
    if name == 'get_moodle_assignment_bundle':
        schema['oneOf'] = [{'required': ['object_ref'], 'not': {'required': ['query']}},
                           {'required': ['query'], 'not': {'required': ['object_ref']}}]
    TOOL_SPECS.append({'name': name, 'inputSchema': schema,
        'description': ('只读已发现的 Moodle 对象。resource 文件模块取得原件并返回 text；PDF 提供 extracted_files.pages（从1开始的物理页码），DOCX 提供 paragraphs（正文段落序号，不伪造页码）；'
            'freshness=current 重新读取，cached 读取已存结果。登录、权限、下载策略和文本提取缺口分别报告，unknown 不等于没有文件。'
            if name == 'read_moodle' else '只读账号内 Moodle 课程资料；缓存、处理中、失败和空结果分别报告。'
            if name != 'export_moodle_materials' else '将原件资料包仅发送到宿主绑定的本人目的地；accepted 不等于 delivered。'),
        'annotations': {'readOnlyHint': name != 'export_moodle_materials',
                        'destructiveHint': False, 'openWorldHint': True}})

_NEW_KINDS = ('moodle_catalog', 'moodle_object', 'moodle_bundle')
_VOLATILE = frozenset(('observed_at', 'attempt_id', 'fetched_at', 'as_of', 'request_id', 'staging_ref', 'blob_ref'))


def _content(value):
    if isinstance(value, dict):
        return {k: _content(v) for k, v in value.items() if k not in _VOLATILE}
    if isinstance(value, list):
        return [_content(v) for v in value]
    return value


def _identity(kind, ref):
    if not isinstance(ref, dict) or set(ref) != {'site_ref', 'account_ref', 'course_id', 'kind', 'object_id'}:
        raise ValueError('ObjectRef required for persisted gateway data')
    namespace = {'course_module': 'cmid', 'assignment': 'module_instance_id'}.get(ref['kind'], ref['kind'])
    return 'gateway/' + '/'.join(quote(str(x), safe='') for x in
        (kind, ref['site_ref'], ref['account_ref'], ref['course_id'], namespace, ref['object_id']))


def blob_refs_for(evidence_refs) -> list[dict]:
    """Consume adopted evidence + host-side size, emit only the Core blob shape.

    G0 EvidenceRef has no byte count: the service adds the verified adopt receipt
    size to a private copy for this function, never to public G0 EvidenceRef.
    """
    refs = {}
    for ev in evidence_refs:
        sha = ev.get('sha256')
        size = ev.get('size', ev.get('bytes'))
        if ev.get('blob_ref') != 'blob:'+str(sha):
            continue
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha) or type(size) is not int or size < 0:
            raise ValueError('Verified blob sha256 and size required')
        ref = {'sha256': sha, 'media_type': ev['mime'], 'bytes': size}
        if sha in refs and refs[sha] != ref:
            raise ValueError('Conflicting blob metadata')
        refs[sha] = ref
    return list(refs.values())


def gateway_envelopes(result: dict, *, observed_at, attempt_id) -> list[dict]:
    data = result.get('data')
    if result.get('outcome') not in ('ok', 'partial') or data is None:
        return []
    if not isinstance(data, dict):
        raise ValueError('Gateway persistence requires identified structured data')
    bundle = data.get('bundle') or (data if 'assignment_ref' in data and 'components' in data else None)
    if bundle is not None:
        kind, ref = 'moodle_bundle', bundle['assignment_ref']
    elif 'catalog' in data or 'changes' in data or 'candidates' in data:
        kind, ref = 'moodle_catalog', data.get('catalog_ref')
        if ref is None and data.get('catalog'):
            # Direct pure-logic callers can provide one identified catalogue.
            first = data['catalog'][0].get('object_ref')
            if first:
                ref = dict(first, kind='catalog', object_id='catalog')
    else:
        kind, ref = 'moodle_object', data.get('object_ref')
    if not isinstance(attempt_id, str) or not attempt_id:
        raise ValueError('Attempt ID required')
    content = copy.deepcopy(data)
    source_id = _identity(kind, ref)
    payload = {'content': content, 'observed_at': observed_at, 'attempt_id': attempt_id,
               'parser_version': data.get('parser_version'),
               'snapshot_hash': contracts.content_hash(_content({
                   'data': content, 'evidence': result.get('evidence', []),
                   'coverage_gaps': result.get('coverage_gaps', [])})),
               'coverage_gaps': copy.deepcopy(result.get('coverage_gaps', [])),
               'evidence': copy.deepcopy(result.get('evidence', []))}
    # Keep the wire-valid full hash; do not manufacture invalid spool envelopes.
    return [contracts.make_envelope('moodle', source_id, kind, payload, observed_at)]


def _observed(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Observation time must have timezone')
    return parsed.astimezone(timezone.utc)


def _attempt_order(value):
    # Decimal sequences compare numerically (10 > 2). The service emits a fixed
    # width host time_ns prefix plus UUID, which orders lexically. Bare UUID
    # callers get deterministic lexical ties and must supply their own sequence.
    value = str(value)
    return (1, int(value)) if value.isdecimal() else (0, value)


def latest_object(reader_conn, key):
    """Return a source-event dict selected by payload time, then attempt order.

    key is the canonical moodle:<source_event_id> idempotency key. Only new kinds
    are eligible. Preserve G4's equal-time attempt ordering for compatibility;
    Core's source_event_latest view uses confirmation time, then version.
    """
    rows = reader_conn.execute(
        'SELECT id,version,source_event_id,kind,payload_json,observed_at,blob_refs_json,'
        'last_confirmed_at,last_confirmed_attempt_id '
        'FROM source_events WHERE source=? AND idempotency_key=? AND kind IN (?,?,?)',
        ('moodle', key, *_NEW_KINDS)).fetchall()
    candidates = []
    for row in rows:
        event_id, version, source_id, kind, payload_json, observed_at, refs, confirmed, confirmed_attempt = tuple(row)
        payload = json.loads(payload_json)
        time = _observed(confirmed or payload['observed_at'])
        order = (time, _attempt_order(confirmed_attempt or payload['attempt_id']), version)
        candidates.append((order, {'id': event_id, 'version': version, 'source_event_id': source_id,
            'kind': kind, 'observed_at': observed_at, 'payload': payload, 'blob_refs': json.loads(refs),
            'last_confirmed_at': confirmed, 'last_confirmed_attempt_id': confirmed_attempt}))
    return max(candidates, key=lambda c: c[0])[1] if candidates else None


def dispatch_tool(name, args, ctx):
    """Delegate only to an explicitly injected, owner/scope-bound gateway service.

    Core neither loads adapter credentials nor exposes these tools on its MCP.
    The service owns argument validation, cache authorization and publisher ports.
    """
    service = ctx.moodle_gateway
    if service is None:
        return contracts.make_tool_response(name, 'unavailable', ctx.now().isoformat(),
                                             error='moodle_gateway_not_configured')
    binding = getattr(service, 'host', {})
    if (binding.get('owner_ref'), binding.get('scope', 'shared')) != (ctx.owner_ref, ctx.scope):
        return contracts.make_tool_response(name, 'unavailable', ctx.now().isoformat(), error='host_bound_moodle')
    response = getattr(service, name)(**(args or {}))
    contracts.validate_tool_response(response)
    if response['tool'] != name:
        raise contracts.ContractError('moodle_gateway_tool_mismatch')
    return response
