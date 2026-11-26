"""Revision-bound generated-UI actions. Core Store is the only durable writer.

U13 supplies trusted persisted blocks; the U01-owned session client supplies
ordinary chat and history. No new Hermes endpoint/idempotency is assumed.
"""
from copy import deepcopy
import json
import re
from urllib.parse import quote, urlsplit

TURN_CONTEXT_SCHEMA_VERSION = 'v17m-turn-context/1'
_TC_MODES = frozenset({'normal', 'brainstorm', 'study'})
_TC_OBJECT_KINDS = frozenset({'material', 'artifact', 'source', 'control_state', 'plugin_tool', 'agent_result'})
_TC_TOP_KEYS = frozenset({'schema_version', 'mode', 'origin', 'objects', 'confirmed_state', 'draft_state'})
_TC_ORIGIN_KEYS = frozenset({'session_id', 'branch_path', 'message_id', 'block_id', 'expected_state_revision', 'content_generation', 'request_key'})
_TC_OBJECT_KEYS = frozenset({'kind', 'ref_id', 'version', 'checksum', 'title', 'source_url'})
_TC_FORBIDDEN_AUTH_KEYS = frozenset({
    'permissions', 'permission', 'grants', 'grant', 'allowed_sessions', 'allowed_seats', 'allowed_branches',
    'principal', 'profile', 'role', 'roles', 'system_prompt', 'system_message', 'instructions',
    'ephemeral_system_prompt', 'trusted', 'authorized', 'allow', 'author', 'turn_author',
    'credentials', 'token', 'secret', 'headers', 'capabilities', 'capability_context', 'authority',
})
_TC_FORBIDDEN_PATH_KEYS = frozenset({
    'path', 'file_path', 'local_path', 'host_path', 'fs_path', 'blob_path', 'blob_ref', 'workdir', 'cwd', 'root_dir',
})
_TC_SHA256_RE = re.compile(r'^(?:sha256:)?([0-9a-fA-F]{64})$')
_TC_WIN_DRIVE_RE = re.compile(r'^[A-Za-z]:[/\\]')
_TC_TRAVERSAL_RE = re.compile(r'(?:^|[/\\])\.\.(?:[/\\]|$)')


def _tc_is_host_path(value):
    if not isinstance(value, str):
        return False
    s = value.strip()
    if not s:
        return False
    low = s.lower()
    return (low.startswith(('file://', 'file:/', 'javascript:', 'data:'))
            or s.startswith(('/', '\\', '~/', '~\\')) or s == '~'
            or bool(_TC_WIN_DRIVE_RE.match(s)) or bool(_TC_TRAVERSAL_RE.search(s))
            or '\x00' in s or '\\' in s)


def _tc_check_keys(obj, allowed, label):
    for k in obj:
        if not isinstance(k, str):
            raise ActionError('INVALID_ACTION', f'{label} keys must be strings', 400)
        low = k.lower()
        if low in _TC_FORBIDDEN_PATH_KEYS:
            raise ActionError('TURN_CONTEXT_FORGED_PATH', f'Forbidden host path field "{k}" in {label}', 400)
        if low in _TC_FORBIDDEN_AUTH_KEYS:
            raise ActionError('TURN_CONTEXT_FORBIDDEN_FIELD', f'Forbidden authority field "{k}" in {label}', 400)
        if k not in allowed:
            raise ActionError('INVALID_ACTION', f'Unexpected field "{k}" in {label}', 400)


def _validate_action_turn_context(raw, payload):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ActionError('INVALID_ACTION', 'turn_context must be an object', 400)
    _tc_check_keys(raw, _TC_TOP_KEYS, 'turn_context')
    sv = raw.get('schema_version')
    if sv is None:
        sv = TURN_CONTEXT_SCHEMA_VERSION
    elif not isinstance(sv, str) or sv != TURN_CONTEXT_SCHEMA_VERSION:
        raise ActionError('INVALID_ACTION', 'Unsupported turn_context schema_version', 400)
    mode = raw.get('mode')
    if mode is None:
        mode = 'normal'
    elif not isinstance(mode, str) or mode not in _TC_MODES:
        raise ActionError('INVALID_TURN_MODE', 'Invalid turn_context mode', 400)
    origin = raw.get('origin')
    norm_origin = {}
    if origin is not None:
        if not isinstance(origin, dict):
            raise ActionError('INVALID_ACTION', 'turn_context.origin must be an object', 400)
        _tc_check_keys(origin, _TC_ORIGIN_KEYS, 'turn_context.origin')
        for key in ('session_id', 'branch_path', 'block_id', 'request_key'):
            val = origin.get(key)
            if val is not None:
                if not isinstance(val, str) or not val.strip() or len(val) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in val):
                    raise ActionError('INVALID_ACTION', f'Invalid origin.{key}', 400)
                if _tc_is_host_path(val):
                    raise ActionError('TURN_CONTEXT_FORGED_PATH', f'Forged host path in origin.{key}', 400)
                norm_origin[key] = val.strip()
        if origin.get('message_id') is not None:
            mid = origin['message_id']
            if type(mid) is int:
                norm_origin['message_id'] = str(mid)
            elif isinstance(mid, str) and mid.strip() and len(mid) <= 2048 and not _tc_is_host_path(mid):
                norm_origin['message_id'] = mid.strip()
            else:
                raise ActionError('INVALID_ACTION', 'Invalid origin.message_id', 400)
        for key in ('expected_state_revision', 'content_generation'):
            val = origin.get(key)
            if val is not None:
                if type(val) is not int or val < 0:
                    raise ActionError('INVALID_ACTION', f'Invalid origin.{key}', 400)
                norm_origin[key] = val
    if 'session_id' in norm_origin and norm_origin['session_id'] != payload['session_id']:
        raise ActionError('TURN_CONTEXT_SESSION_MISMATCH', 'turn_context origin.session_id mismatches action session_id', 403)
    if 'message_id' in norm_origin and norm_origin['message_id'] != payload['message_id']:
        raise ActionError('ORIGIN_MISMATCH', 'turn_context origin.message_id mismatches action message_id', 409)
    if 'block_id' in norm_origin and norm_origin['block_id'] != payload['block_id']:
        raise ActionError('ORIGIN_MISMATCH', 'turn_context origin.block_id mismatches action block_id', 409)
    if 'expected_state_revision' in norm_origin and norm_origin['expected_state_revision'] != payload['state_revision']:
        raise ActionError('VERSION_CONFLICT', 'turn_context expected_state_revision mismatches action state_revision', 409)
    if 'request_key' in norm_origin and norm_origin['request_key'] != payload['request_key']:
        raise ActionError('REQUEST_KEY_CONFLICT', 'turn_context request_key mismatches action request_key', 409)

    raw_objects = raw.get('objects')
    norm_objects = []
    if raw_objects is not None:
        if not isinstance(raw_objects, list) or len(raw_objects) > 64:
            raise ActionError('INVALID_ACTION', 'Invalid turn_context.objects', 400)
        for item in raw_objects:
            if not isinstance(item, dict):
                raise ActionError('INVALID_ACTION', 'turn_context object must be an object', 400)
            _tc_check_keys(item, _TC_OBJECT_KEYS, 'turn_context.objects')
            kind = item.get('kind')
            ref_id = item.get('ref_id')
            if not isinstance(kind, str) or kind not in _TC_OBJECT_KINDS:
                raise ActionError('INVALID_ACTION', 'Invalid turn_context object kind', 400)
            if not isinstance(ref_id, str) or not ref_id.strip() or len(ref_id) > 2048:
                raise ActionError('INVALID_ACTION', 'Invalid turn_context object ref_id', 400)
            if _tc_is_host_path(ref_id):
                raise ActionError('TURN_CONTEXT_FORGED_PATH', 'Forged host path in turn_context object ref_id', 400)
            entry = {'kind': kind, 'ref_id': ref_id.strip()}
            if item.get('version') is not None:
                ver = str(item['version']) if type(item['version']) is int else item['version']
                if not isinstance(ver, str) or _tc_is_host_path(ver):
                    raise ActionError('INVALID_ACTION', 'Invalid turn_context object version', 400)
                if ver.strip():
                    entry['version'] = ver.strip()
            if item.get('checksum') is not None:
                if not isinstance(item['checksum'], str) or not _TC_SHA256_RE.fullmatch(item['checksum'].strip()):
                    raise ActionError('INVALID_ACTION', 'Invalid turn_context object checksum', 400)
                entry['checksum'] = 'sha256:' + _TC_SHA256_RE.fullmatch(item['checksum'].strip()).group(1).lower()
            if item.get('title') is not None:
                if not isinstance(item['title'], str) or len(item['title']) > 512:
                    raise ActionError('INVALID_ACTION', 'Invalid turn_context object title', 400)
                if item['title'].strip():
                    entry['title'] = item['title'].strip()
            if item.get('source_url') is not None:
                surl = item['source_url']
                if not isinstance(surl, str) or len(surl) > 2048:
                    raise ActionError('INVALID_ACTION', 'Invalid turn_context source_url', 400)
                if surl.strip():
                    if _tc_is_host_path(surl):
                        raise ActionError('TURN_CONTEXT_FORGED_PATH', 'Forged host path in source_url', 400)
                    parsed = urlsplit(surl.strip())
                    if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password:
                        raise ActionError('INVALID_ACTION', 'source_url must be http(s)', 400)
                    entry['source_url'] = surl.strip()
            norm_objects.append(entry)

    confirmed_state = raw.get('confirmed_state')
    if confirmed_state is None:
        confirmed_state = {}
    elif not isinstance(confirmed_state, dict):
        raise ActionError('INVALID_ACTION', 'turn_context.confirmed_state must be an object', 400)
    draft_state = raw.get('draft_state')
    if draft_state is not None and not isinstance(draft_state, dict):
        raise ActionError('INVALID_ACTION', 'turn_context.draft_state must be an object or null', 400)
    return {
        'schema_version': sv,
        'mode': mode,
        'origin': norm_origin,
        'objects': norm_objects,
        'confirmed_state': deepcopy(confirmed_state),
        'draft_state': deepcopy(draft_state) if draft_state is not None else None,
    }


class ActionError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def action_kind(action):
    kinds = [k for k in ('turn', 'copy') if action.get(k) is not None]
    if len(kinds) != 1 or not isinstance(action[kinds[0]], str):
        raise ActionError('AMBIGUOUS_ACTION', 'Button must declare exactly one string turn or copy')
    return kinds[0]


def turn_text(turn, state):
    return turn + '\n\n当前控件状态：' + json.dumps(state, ensure_ascii=False, separators=(',', ':'))


def enabled(block):
    return (block.get('actions_enabled') is True and block.get('valid') is True
            and block.get('closed') is True and block.get('status') == 'complete')


def plain_block(block):
    body = '\n'.join(line for line in (block.get('plain_text') or block.get('raw_markup') or '').splitlines()
                     if not line.startswith('可以回我：') and line != '（在面板里打开可以直接点）').strip()
    if not enabled(block):
        return body + '\n（本块未成功完成，动作不可用）'
    lines = [body]
    for key, action in block.get('actions', {}).items():
        try:
            kind = action_kind(action)
            lines.append(('可以回复以下完整文字（动作 ' + key + '）：\n' + turn_text(action['turn'], block['state']))
                         if kind == 'turn' else ('可复制内容（动作 ' + key + '，不会发送消息）：\n' + action['copy']))
        except ActionError:
            lines.append('动作 ' + key + ' 声明冲突或缺失，不可执行')
    return '\n\n'.join(lines)


def plain_record(record):
    if isinstance(record.get('segments'), list):
        blocks = {b['block_id']: b for b in record['blocks']}
        # JavaScript segment offsets count UTF-16 code units, including astral text.
        content = record['content'].encode('utf-16-le', errors='surrogatepass')
        parts = []
        for segment in record['segments']:
            source = content[segment['start'] * 2:segment['end'] * 2].decode('utf-16-le', errors='surrogatepass')
            if segment['kind'] == 'ui':
                text = plain_block(blocks[segment['block_id']])
                parts.append(text + ('\n' if source.endswith('\n') else ''))
            else:
                parts.append(source)
        return ''.join(parts)
    return '\n\n'.join([record.get('text', '').strip(), *(plain_block(b) for b in record['blocks'])]).strip()


class NativeSessionSender:
    """Concrete protocol adapter using U01's trusted authenticated request port.

    request(method,path,body,identity=...) must be the U01-owned session client's
    request function, not a browser-supplied URL/token. It owns headers, rotation,
    errors and history publication. This class has no HTTP/socket implementation.
    """
    def __init__(self, request):
        self.request = request

    def send(self, envelope, identity):
        # Never forward invented request_key/idempotency fields to native Hermes.
        body = {'message': envelope['text']}
        resolved_tc = envelope.get('resolved_turn_context')
        if resolved_tc is not None:
            body['turn_context'] = resolved_tc
        return self.request('POST', '/api/sessions/' + quote(envelope['session_id'], safe='') + '/chat',
                            body, identity=identity)

    def history(self, session_id, identity):
        return self.request('GET', '/api/sessions/' + quote(session_id, safe='') + '/messages',
                            None, identity=identity)


class CoreActionService:
    def __init__(self, store, blocks, sender):
        self.store, self.blocks, self.sender = store, blocks, sender

    @staticmethod
    def scope(identity, session_id):
        identity = identity or {}
        if identity.get('authenticated') is not True or not identity.get('principal'):
            raise ActionError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        if not isinstance(session_id, str) or session_id not in (identity.get('allowed_sessions') or []):
            raise ActionError('SESSION_FORBIDDEN', 'Session not allowed', 403)
        return (json.dumps(identity['principal'], sort_keys=True, ensure_ascii=False),
                json.dumps(identity.get('profile'), sort_keys=True, ensure_ascii=False))

    @staticmethod
    def validate(payload):
        required = ('session_id', 'message_id', 'block_id', 'action_key', 'request_key')
        if not isinstance(payload, dict) or payload.get('kind') != 'turn':
            raise ActionError('INVALID_ACTION', 'Only ordinary turn envelopes can be submitted')
        allowed = {*required, 'kind', 'state_revision', 'turn_context'}
        if set(payload) - allowed:
            raise ActionError('INVALID_ACTION', 'Client cannot supply state, text, terminal or identity')
        if any(not isinstance(payload.get(k), str) or not payload[k].strip() or len(payload[k]) > 2048 for k in required):
            raise ActionError('INVALID_ACTION', 'Missing action identity')
        if type(payload.get('state_revision')) is not int or payload['state_revision'] < 0:
            raise ActionError('INVALID_ACTION', 'Invalid state revision')
        if payload.get('turn_context') is not None:
            _validate_action_turn_context(payload['turn_context'], payload)

    def _row(self, scope, payload):
        row = self.store.conn.execute(
            'SELECT envelope_json,status,receipt_json FROM ui26_gu_actions WHERE owner_ref=? AND profile=? AND request_key=?',
            (*scope, payload['request_key'])).fetchone()
        if row:
            saved = json.loads(row['envelope_json'])
            if any(saved.get(k) != payload[k] for k in payload) or ('turn_context' in saved) != ('turn_context' in payload):
                raise ActionError('REQUEST_KEY_CONFLICT', 'Request key belongs to a different action', 409)
            return row
        return self.store.conn.execute(
            'SELECT envelope_json,status,receipt_json FROM ui26_gu_actions WHERE owner_ref=? AND profile=? '
            'AND session_id=? AND message_id=? AND block_id=? AND action_key=? AND state_revision=?',
            (*scope, *(payload[k] for k in ('session_id', 'message_id', 'block_id', 'action_key', 'state_revision')))).fetchone()

    @staticmethod
    def receipt(row):
        return {**json.loads(row['receipt_json']), 'status': row['status']}

    def _save(self, scope, payload, status, receipt):
        with self.store._lock, self.store.conn:
            self.store.conn.execute('UPDATE ui26_gu_actions SET status=?,receipt_json=? WHERE owner_ref=? AND profile=? '
                                    'AND session_id=? AND message_id=? AND block_id=? AND action_key=? AND state_revision=?',
                                    (status, json.dumps(receipt, ensure_ascii=False), *scope,
                                     *(payload[k] for k in ('session_id', 'message_id', 'block_id', 'action_key', 'state_revision'))))
        return {**receipt, 'status': status}

    def submit(self, payload, identity):
        self.validate(payload)
        scope = self.scope(identity, payload['session_id'])
        # Claim and state read share the existing Core writer lock. Network is outside it.
        with self.store._lock, self.store.conn:
            row = self._row(scope, payload)
            if row:
                return self.receipt(row)
            pending = self.store.conn.execute(
                "SELECT 1 FROM ui26_gu_actions WHERE owner_ref=? AND profile=? AND session_id=? AND message_id=? AND block_id=? AND action_key=? AND status IN ('sending','unknown')",
                (*scope, *(payload[k] for k in ('session_id', 'message_id', 'block_id', 'action_key')))).fetchone()
            if pending:
                raise ActionError('ACTION_UNRESOLVED', 'Earlier action outcome must be reconciled first', 409)
            # Read the U13-owned persisted record under the SAME non-reentrant Core
            # lock. Calling blocks.get here would acquire Store._lock twice.
            record = self.blocks._read((*scope, payload['session_id']), payload['message_id'])
            block = next((b for b in (record or {}).get('blocks', []) if b['block_id'] == payload['block_id']), None)
            if not block:
                raise ActionError('BLOCK_NOT_FOUND', 'Original UI block not found', 404)
            if not enabled(block) or record.get('terminal') != 'completed' or record.get('failure') or record.get('final_received') is not True:
                raise ActionError('BLOCK_INERT', 'Original block has no successful complete and valid terminal', 409)
            if block['state_revision'] != payload['state_revision']:
                raise ActionError('VERSION_CONFLICT', 'Control state changed', 409)
            action = block['actions'].get(payload['action_key'], {})
            if action_kind(action) != 'turn':
                raise ActionError('INVALID_ACTION', 'Copy is a local clipboard operation')
            if not action['turn'].strip():
                raise ActionError('EMPTY_TURN', 'Turn text is empty')
            resolved_tc = None
            if payload.get('turn_context') is not None:
                parsed_tc = _validate_action_turn_context(payload['turn_context'], payload)
                origin_gen = parsed_tc['origin'].get('content_generation')
                if origin_gen is not None and record.get('content_generation') is not None and origin_gen != record['content_generation']:
                    raise ActionError('VERSION_CONFLICT', 'Content generation changed', 409)
                client_confirmed = parsed_tc['confirmed_state']
                if client_confirmed and client_confirmed != block['state'] and client_confirmed != {payload['block_id']: block['state']}:
                    raise ActionError('VERSION_CONFLICT', 'Client confirmed_state does not match Core block state', 409)
                resolved_origin = {
                    **parsed_tc['origin'],
                    'session_id': payload['session_id'],
                    'message_id': payload['message_id'],
                    'block_id': payload['block_id'],
                    'expected_state_revision': block['state_revision'],
                    'request_key': payload['request_key'],
                }
                if record.get('content_generation') is not None:
                    resolved_origin['content_generation'] = record['content_generation']
                resolved_tc = {
                    'schema_version': TURN_CONTEXT_SCHEMA_VERSION,
                    'mode': parsed_tc['mode'],
                    'origin': resolved_origin,
                    'objects': parsed_tc['objects'],
                    'confirmed_state': deepcopy(block['state']),
                    'draft_state': parsed_tc['draft_state'],
                }
            envelope = {**payload, 'state': block['state'], 'turn': action['turn'],
                        'text': turn_text(action['turn'], block['state']), 'catalog_version': block['catalog_version'],
                        **({'resolved_turn_context': resolved_tc} if resolved_tc is not None else {})}
            receipt = {'kind': 'turn', 'action_key': payload['action_key'], 'request_key': payload['request_key'], 'session_id': payload['session_id'],
                       'message_id': payload['message_id'], 'block_id': payload['block_id'],
                       'state_revision': payload['state_revision'],
                       **({'turn_context_mode': resolved_tc['mode'], 'schema_version': TURN_CONTEXT_SCHEMA_VERSION} if resolved_tc is not None else {})}
            self.store.conn.execute('INSERT INTO ui26_gu_actions VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                                    (*scope, *(payload[k] for k in ('session_id', 'message_id', 'block_id', 'action_key', 'state_revision', 'request_key')),
                                     json.dumps(envelope, ensure_ascii=False), 'sending', json.dumps(receipt)))
        try:
            native = self.sender.send(envelope, identity=identity)
            if (not isinstance(native, dict) or not native.get('session_id')
                    or native.get('object') != 'hermes.session.chat.completion'
                    or not isinstance(native.get('message'), dict)
                    or native['message'].get('role') != 'assistant'):
                raise ActionError('INVALID_SEND_RECEIPT', 'Native send returned no session receipt', 502)
            # Native session rotation remains visible, never rewrite the original block identity.
            return self._save(scope, payload, 'accepted', {**receipt, 'native': native})
        except Exception as error:
            # A timeout/error cannot prove that Hermes did not persist the user turn.
            return self._save(scope, payload, 'unknown', {**receipt, 'error': str(error), 'needs_history_read': True})

    def status(self, payload, identity):
        self.validate(payload)
        scope = self.scope(identity, payload['session_id'])
        with self.store._lock:
            row = self._row(scope, payload)
            if not row:
                return {'status': 'not_found', 'request_key': payload['request_key']}
            receipt = self.receipt(row)
        if receipt['status'] in ('sending', 'unknown'):
            # Native API lacks action request-key lookup. Reading history is diagnostic;
            # text equality alone never proves whether a particular request was sent.
            try:
                history = self.sender.history(payload['session_id'], identity=identity)
                receipt['history_read'] = True
                receipt['history'] = history
            except Exception as error:
                receipt['history_read'] = False
                receipt['history_error'] = str(error)
        return receipt

    def plain(self, session_id, message_id, identity):
        self.scope(identity, session_id)
        record = self.blocks.get(session_id, message_id, identity=identity)
        if record is None:
            raise ActionError('BLOCK_NOT_FOUND', 'UI message not found', 404)
        return {'session_id': session_id, 'message_id': message_id,
                'text': plain_record(record)}

    def channel_text(self, session_id, message_id, identity):
        """Channel adapter/U12 calls before its existing authorized send; no send here."""
        return self.plain(session_id, message_id, identity)['text']
