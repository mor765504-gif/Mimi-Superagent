"""Revision-bound generated-UI actions. Core Store is the only durable writer.

U13 supplies trusted persisted blocks; the U01-owned session client supplies
ordinary chat and history. No new Hermes endpoint/idempotency is assumed.
"""
import json
from urllib.parse import quote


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
        return self.request('POST', '/api/sessions/' + quote(envelope['session_id'], safe='') + '/chat',
                            {'message': envelope['text']}, identity=identity)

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
        allowed = {*required, 'kind', 'state_revision'}
        if set(payload) - allowed:
            raise ActionError('INVALID_ACTION', 'Client cannot supply state, text, terminal or identity')
        if any(not isinstance(payload.get(k), str) or not payload[k].strip() or len(payload[k]) > 2048 for k in required):
            raise ActionError('INVALID_ACTION', 'Missing action identity')
        if type(payload.get('state_revision')) is not int or payload['state_revision'] < 0:
            raise ActionError('INVALID_ACTION', 'Invalid state revision')

    def _row(self, scope, payload):
        row = self.store.conn.execute(
            'SELECT envelope_json,status,receipt_json FROM ui26_gu_actions WHERE owner_ref=? AND profile=? AND request_key=?',
            (*scope, payload['request_key'])).fetchone()
        if row:
            saved = json.loads(row['envelope_json'])
            if any(saved[k] != payload[k] for k in payload):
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
            envelope = {**payload, 'state': block['state'], 'turn': action['turn'],
                        'text': turn_text(action['turn'], block['state']), 'catalog_version': block['catalog_version']}
            receipt = {'kind': 'turn', 'action_key': payload['action_key'], 'request_key': payload['request_key'], 'session_id': payload['session_id'],
                       'message_id': payload['message_id'], 'block_id': payload['block_id'],
                       'state_revision': payload['state_revision']}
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
