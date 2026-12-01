"""UI26 chat_identity.v1: exact native saved-row evidence, no message store.

I0 applies patched_sources() to an isolated pinned Hermes source tree and copies
this module to its root. No import side effects, installation or runtime patching.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import hashlib
import json
import re

MARK = '# ui26-chat-identity-v1'
META = 'ui26_chat_identity_v1'
TREE_META = 'ui26_message_tree_v1'
MEDIA_META = 'mimi_media_evidence_v1'
CHAT_APP_META = 'ui26_chat_app_receipts_v1'


def _normalize_id(value):
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if type(value) is int:
        return str(value)
    return None


def bind_turn(agent, *, origin_session_id, run_id, stream_message_id,
              parent_message_id=None, branch_id=None, edited_from_id=None):
    agent._ui26_identity_context = dict(origin_session_id=origin_session_id,
        run_id=run_id, stream_message_id=stream_message_id)
    tree_ctx = {}
    norm_parent = _normalize_id(parent_message_id)
    norm_branch = _normalize_id(branch_id)
    norm_edited = _normalize_id(edited_from_id)
    if norm_parent is not None:
        tree_ctx['parent_message_id'] = norm_parent
    if norm_branch is not None:
        tree_ctx['branch_id'] = norm_branch
    if norm_edited is not None:
        tree_ctx['edited_from_id'] = norm_edited
    agent._ui26_tree_context = tree_ctx or None
    agent._ui26_chat_app_finalize = None
    agent._ui26_final_message = None
    agent._ui26_user_message = None


def select_final_message(agent, message):
    """Called by native tail finalization with the row it explicitly closes."""
    agent._ui26_final_message = message


def select_user_message(agent, message):
    """Native _stage_turn_user_message passes THIS turn's exact user object."""
    agent._ui26_user_message = message if isinstance(message, dict) and message.get('role') == 'user' else None


def _query_one(db_or_conn, sql, params):
    reader = getattr(db_or_conn, '_read_one', None)
    if callable(reader):
        return reader(sql, params)
    return db_or_conn.execute(sql, params).fetchone()


def _is_compression_ancestor(db_or_conn, ancestor_sid, descendant_sid):
    """True when ancestor_sid closed with end_reason='compression' on descendant_sid's parent chain."""
    cur = descendant_sid
    seen = set()
    while cur and cur not in seen and len(seen) < 64:
        seen.add(cur)
        row = _query_one(db_or_conn, 'SELECT parent_session_id FROM sessions WHERE id=?', (cur,))
        if row is None:
            return False
        parent = row['parent_session_id']
        if not parent:
            return False
        parent_row = _query_one(db_or_conn, 'SELECT end_reason FROM sessions WHERE id=?', (parent,))
        if parent_row is None or parent_row['end_reason'] != 'compression':
            return False
        if parent == ancestor_sid:
            return True
        cur = parent
    return False


def _resolve_active_user_row(db_or_conn, sid, old_id, *, before_id=None):
    """Resolve an active, non-hidden user row for old_id, following in-place or rotated compaction."""
    old_row = _query_one(
        db_or_conn,
        'SELECT id, session_id, role, content, active, compacted, display_kind FROM messages WHERE id=?',
        (old_id,),
    )
    if old_row is None or old_row['role'] != 'user' or old_row['display_kind'] == 'hidden':
        return None
    if old_row['session_id'] == sid and old_row['active'] == 1 and old_row['compacted'] == 0:
        return old_row
    content = old_row['content']
    if content is None:
        return None
    if old_row['session_id'] == sid and old_row['active'] == 0:
        # In-place archive_and_compact archived old_id and inserted a fresh active copy with id > old_id.
        sql = (
            "SELECT id, session_id, role, content, active, compacted, display_kind FROM messages "
            "WHERE session_id=? AND role='user' AND active=1 AND compacted=0 "
            "AND COALESCE(display_kind,'')!='hidden' AND id>? AND content=?"
        )
        params = [sid, old_id, content]
        if before_id is not None:
            sql += ' AND id<?'
            params.append(before_id)
        sql += ' ORDER BY id DESC LIMIT 1'
        return _query_one(db_or_conn, sql, tuple(params))
    if old_row['session_id'] != sid and _is_compression_ancestor(db_or_conn, old_row['session_id'], sid):
        # Rotated publish_compression_child closed parent with end_reason='compression' and cloned/carried rows.
        sql = (
            "SELECT id, session_id, role, content, active, compacted, display_kind FROM messages "
            "WHERE session_id=? AND role='user' AND active=1 AND compacted=0 "
            "AND COALESCE(display_kind,'')!='hidden' AND content=?"
        )
        params = [sid, content]
        if before_id is not None:
            sql += ' AND id<?'
            params.append(before_id)
        sql += ' ORDER BY id DESC LIMIT 1'
        return _query_one(db_or_conn, sql, tuple(params))
    return None


def reanchor_user_message(agent, messages=None, *, before_id=None):
    """Re-anchor agent._ui26_user_message onto the active compacted user row after in-place or rotated compaction."""
    from agent.context_compressor import _DB_PERSISTED_MARKER

    current = getattr(agent, '_ui26_user_message', None)
    if not isinstance(current, dict) or current.get('role') != 'user':
        return None

    db = getattr(agent, '_session_db', None)
    sid = getattr(agent, 'session_id', None)

    if isinstance(messages, (list, tuple)):
        target_content = current.get('content')
        if target_content is None and db is not None and type(current.get('_row_id')) is int:
            orig = _query_one(db, 'SELECT content FROM messages WHERE id=?', (current['_row_id'],))
            if orig is not None:
                target_content = orig['content']
        if target_content is not None:
            for candidate in reversed(messages):
                if (isinstance(candidate, dict) and candidate.get('role') == 'user'
                        and not candidate.get('_compressed_summary')
                        and candidate.get('display_kind') != 'hidden'
                        and candidate.get('content') == target_content):
                    agent._ui26_user_message = candidate
                    return candidate

    if db is None or not sid or not current.get(_DB_PERSISTED_MARKER) or type(current.get('_row_id')) is not int:
        return None
    resolved = _resolve_active_user_row(db, sid, current['_row_id'], before_id=before_id)
    if resolved is None:
        return None
    if resolved['id'] == current['_row_id']:
        return current
    # Never mutate the pre-compaction dict in place; rebind agent onto a fresh descriptor.
    rebound = {
        'role': 'user',
        'content': resolved['content'],
        _DB_PERSISTED_MARKER: True,
        '_row_id': resolved['id'],
    }
    agent._ui26_user_message = rebound
    return rebound


def saved_identity(agent, *, run_status=None):
    """Commit links on existing native rows via SessionDB's transaction API.

    _row_id is supplied by append_messages_batch -> sync_flushed_message_markers,
    never inferred from final text, chronology, or the newest SQLite row.
    """
    context = getattr(agent, '_ui26_identity_context', None)
    tree_context = getattr(agent, '_ui26_tree_context', None)
    db = getattr(agent, '_session_db', None)
    sid = getattr(agent, 'session_id', None)
    if not context or db is None or not sid:
        return {}
    from agent.context_compressor import _DB_PERSISTED_MARKER
    candidates = {}
    for role, attr in (('assistant', '_ui26_final_message'), ('user', '_ui26_user_message')):
        msg = getattr(agent, attr, None)
        if isinstance(msg, dict) and msg.get('role') == role and msg.get(_DB_PERSISTED_MARKER) and type(msg.get('_row_id')) is int:
            candidates[role] = msg['_row_id']
    if not candidates:
        return {}
    rebound_user = {}
    def commit(conn):
        resolved = {}
        if 'assistant' in candidates:
            resolved['assistant'] = candidates['assistant']
        if 'user' in candidates:
            user_row = _resolve_active_user_row(conn, sid, candidates['user'], before_id=resolved.get('assistant'))
            if user_row is not None:
                resolved['user'] = user_row['id']
                if user_row['id'] != candidates['user']:
                    rebound_user['row'] = {'id': user_row['id'], 'content': user_row['content']}
        evidence = {}
        for role, mid in resolved.items():
            row = conn.execute('SELECT display_metadata,display_kind FROM messages WHERE id=? AND session_id=? AND role=? AND active=1',
                               (mid, sid, role)).fetchone()
            if row is None or row['display_kind'] == 'hidden':
                continue
            meta = json.loads(row['display_metadata']) if row['display_metadata'] else {}
            # No replacement of other domains' metadata or an older turn binding.
            link = {**context, 'session_id':sid, 'message_id':mid, 'native_identity':'verified', 'role':role, **({'run_status':run_status} if run_status in ('completed','failed','cancelled') else {})}
            previous = meta.get(META)
            if previous is not None and previous != link:
                continue
            meta[META] = link
            finalize_chat_app = getattr(agent, '_ui26_chat_app_finalize', None)
            if role == 'assistant' and run_status == 'completed' and CHAT_APP_META not in meta and callable(finalize_chat_app):
                receipts = finalize_chat_app(link)
                if receipts:
                    # Opaque and process-local. Never copy app bytes, a grant, or a tool result into history.
                    meta[CHAT_APP_META] = receipts
            if isinstance(tree_context, dict) and tree_context:
                tree_link = {
                    'session_id': sid,
                    'message_id': mid,
                    'role': role,
                    'branch_id': tree_context.get('branch_id', 'main'),
                }
                if role == 'user':
                    if 'parent_message_id' in tree_context:
                        tree_link['parent_message_id'] = tree_context['parent_message_id']
                    if 'edited_from_id' in tree_context:
                        tree_link['edited_from_id'] = tree_context['edited_from_id']
                else:
                    if 'user' in resolved:
                        tree_link['parent_message_id'] = str(resolved['user'])
                    elif 'parent_message_id' in tree_context:
                        tree_link['parent_message_id'] = tree_context['parent_message_id']
                prev_tree = meta.get(TREE_META)
                if prev_tree is None or prev_tree == tree_link:
                    meta[TREE_META] = tree_link
            conn.execute('UPDATE messages SET display_metadata=? WHERE id=? AND session_id=?',
                         (json.dumps(meta), mid, sid))
            evidence[role] = link
        return evidence
    result = db._execute_write(commit)
    if 'row' in rebound_user:
        agent._ui26_user_message = {
            'role': 'user',
            'content': rebound_user['row']['content'],
            _DB_PERSISTED_MARKER: True,
            '_row_id': rebound_user['row']['id'],
        }
    return result


_CHAT_APP_SECRET_KEYS = frozenset({
    'grant_id', 'grant_ref', 'access_token', 'refresh_token', 'id_token', 'session_token',
    'secret', 'password', 'passwd', 'pwd', 'api_key', 'apikey', 'private_key', 'client_secret',
    'credentials', 'credential', 'headers', 'env', 'bearer', 'authorization', 'cookie', 'cookies',
    'raw_secret', 'raw_token', 'secret_value',
})
_CHAT_APP_SECRET_RE = re.compile(
    r'(?:\bBearer\s+[A-Za-z0-9._~+/=-]{8,}|\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b)',
    re.IGNORECASE,
)
_CHAT_APP_DESCRIPTOR_KEYS = frozenset({
    'token', 'receipt', 'plugin_id', 'server_id', 'tool_name', 'resource_uri', 'protocol',
    'generation', 'version', 'title', 'name', 'session_id', 'run_id', 'message_id',
    'mutating', 'ext_app_meta',
})


def _sanitize_chat_app_value(val, *, depth=0):
    if depth > 4:
        return None
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return val if val == val else None
    if isinstance(val, str):
        s = val.strip()
        if not s or len(s) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in s):
            return None
        if _CHAT_APP_SECRET_RE.search(s):
            return None
        return s
    if isinstance(val, dict):
        cleaned = {}
        for k, v in val.items():
            if not isinstance(k, str) or k.lower() in _CHAT_APP_SECRET_KEYS:
                continue
            sv = _sanitize_chat_app_value(v, depth=depth + 1)
            if sv is not None:
                cleaned[k] = sv
        return cleaned
    if isinstance(val, (list, tuple)):
        out = []
        for item in val[:16]:
            sv = _sanitize_chat_app_value(item, depth=depth + 1)
            if sv is not None:
                out.append(sv)
        return out
    return None


def _sanitize_chat_app_receipts(raw_receipts):
    if not isinstance(raw_receipts, (list, tuple)):
        return []
    safe = []
    for item in raw_receipts[:8]:
        if isinstance(item, str):
            tok = item.strip()
            if tok and len(tok) <= 256 and not any(ord(c) < 32 or ord(c) == 127 for c in tok) and not _CHAT_APP_SECRET_RE.search(tok):
                safe.append(tok)
        elif isinstance(item, dict):
            entry = {}
            for key in _CHAT_APP_DESCRIPTOR_KEYS:
                if key not in item or key.lower() in _CHAT_APP_SECRET_KEYS:
                    continue
                val = _sanitize_chat_app_value(item[key])
                if val is not None:
                    if key in ('token', 'receipt') and isinstance(val, str):
                        val = val[:256]
                    entry[key] = val
            if entry:
                safe.append(entry)
    return safe


def project_identity(message):
    """Expose only validated native metadata links, tree lineage, and scoped media evidence."""
    if not isinstance(message, dict) or message.get('display_kind') == 'hidden':
        return {}
    raw_meta = message.get('display_metadata')
    if isinstance(raw_meta, str):
        try:
            meta = json.loads(raw_meta) if raw_meta.strip() else {}
        except (ValueError, TypeError):
            meta = {}
    elif isinstance(raw_meta, dict):
        meta = raw_meta
    else:
        meta = {}
    if not isinstance(meta, dict):
        return {}

    out = {}
    link = meta.get(META)
    if (isinstance(link, dict) and link.get('native_identity') == 'verified'
        and link.get('message_id') == message.get('id') and link.get('session_id') == message.get('session_id')
        and link.get('role') == message.get('role')
        and all(isinstance(link.get(k), str) and link[k] for k in ('origin_session_id', 'run_id', 'stream_message_id'))):
        out['native_message_identity'] = dict(link)

    tree = meta.get(TREE_META)
    if (isinstance(tree, dict)
        and (tree.get('session_id') in (None, message.get('session_id')))
        and (tree.get('message_id') in (None, message.get('id')))
        and (tree.get('role') in (None, message.get('role')))):
        projected_tree = {}
        for key in ('parent_message_id', 'branch_id', 'edited_from_id'):
            norm = _normalize_id(tree.get(key))
            if norm is not None:
                projected_tree[key] = norm
        if projected_tree:
            out.update(projected_tree)
            out['message_tree_identity'] = dict(projected_tree)

    media = meta.get(MEDIA_META)
    if isinstance(media, dict):
        scope = media.get('scope')
        scope_sid = scope.get('session_id') if isinstance(scope, dict) else None
        if scope_sid is None or scope_sid == message.get('session_id'):
            out['display_metadata'] = {MEDIA_META: dict(media)}

    if (out.get('native_message_identity') and message.get('role') == 'assistant'
            and out['native_message_identity'].get('run_status') in (None, 'completed')):
        safe_receipts = _sanitize_chat_app_receipts(meta.get(CHAT_APP_META))
        if safe_receipts:
            out.setdefault('display_metadata', {})[CHAT_APP_META] = safe_receipts

    return out


def validate_frame_identity(frame, *, expected_origin_session_id=None, expected_session_id=None,
                            expected_run_id=None, last_seq=None):
    """Validate Seam-2 stream frame identity (session_id, origin_session_id, run_id, message_id?, seq)."""
    if not isinstance(frame, dict):
        return False, 'INVALID_FRAME'
    sid = _normalize_id(frame.get('session_id'))
    origin = _normalize_id(frame.get('origin_session_id'))
    rid = _normalize_id(frame.get('run_id'))
    if not sid or not rid:
        return False, 'MISSING_IDENTITY'
    if expected_origin_session_id is not None and origin is not None and origin != expected_origin_session_id:
        return False, 'ORIGIN_SESSION_MISMATCH'
    if expected_session_id is not None and sid != expected_session_id and origin != expected_origin_session_id:
        return False, 'SESSION_MISMATCH'
    if expected_run_id is not None and rid != expected_run_id:
        return False, 'RUN_MISMATCH'
    seq = frame.get('seq')
    if seq is not None:
        if type(seq) is not int or seq < 0:
            return False, 'INVALID_SEQ'
        if last_seq is not None and seq <= last_seq:
            return False, 'STALE_OR_DUPLICATE_SEQ'
    return True, 'OK'


# Opaque Core source_ref, containing only the operation, native row, span and
# a commitment. Authority always comes from the current signed native route.
_MEMORY_ORIGIN = 'ui26_signed_user_source_v1'
_MEMORY_EVIDENCE = ContextVar('ui26_current_memory_evidence', default=None)
_MEMORY_REF = re.compile(
    r'mimi-native-user:v1:(turn_[0-9a-f]{32})\.([1-9][0-9]{0,18})\.'
    r'([0-9a-f]{1,8})-([0-9a-f]{1,3})\.([0-9a-f]{64})'
)


def user_text_digest(body):
    """Only ordinary text in the signed native request can anchor a memory."""
    value = (body.get('message') or body.get('input')) if isinstance(body, dict) else None
    if not isinstance(value, str) or not value:
        return None
    try:
        return hashlib.sha256(value.encode()).hexdigest()
    except UnicodeEncodeError:
        # Hermes may sanitize an unpaired surrogate before persisting this message.
        return None


@contextmanager
def memory_evidence_scope(agent, binding):
    """Unsigned/nested calls mask the parent; unrelated Python contexts share no capability."""
    port = NativeMessageEvidence(agent, binding) if binding is not None else None
    token = _MEMORY_EVIDENCE.set(port)
    try:
        yield port
    finally:
        _MEMORY_EVIDENCE.reset(token)


def memory_evidence_for(manager):
    port = _MEMORY_EVIDENCE.get()
    if (port is not None and getattr(port.agent, '_memory_manager', None) is manager
            and port.binding.is_current()):
        return port
    return None


class NativeMessageEvidence:
    """Read only one exact SessionDB user row, through an admitted UI26 operation."""

    def __init__(self, agent, binding):
        self.agent = agent
        self.binding = binding

    def _current(self, profile):
        if _MEMORY_EVIDENCE.get() is not self or not self.binding.is_current():
            return None
        descriptor = self.binding.validate()
        if (descriptor['operation_id'] == self.binding.operation_id
                and (descriptor['principal'], descriptor['core_profile']) == tuple(self.binding.scope)
                and descriptor['hermes_profile'] == profile
                and descriptor['effective_native_sid'] == self.agent.session_id
                and descriptor['state'] == 'admitted'):
            return descriptor
        return None

    def _row(self, row_id, source):
        # A source may have been hidden, compacted, edited or deleted since capture.
        # Use the existing, profile-bound native database; never open a path from a ref.
        row = self.agent._session_db._read_one(
            "SELECT m.id,m.session_id,m.content,m.display_metadata FROM messages m JOIN sessions s ON s.id=m.session_id "
            "WHERE m.id=? AND m.session_id IN (?,?) AND m.role='user' AND m.active=1 AND m.compacted=0 "
            "AND COALESCE(m.display_kind,'')='' AND s.source='api_server' "
            "AND (s.user_id IS NULL OR s.user_id IN (?,?)) "
            "AND (s.profile_name IS NULL OR s.profile_name IN (?,?))",
            (row_id, source['native_sid'], source['effective_native_sid'], source['principal'],
             self.binding.owner, source['core_profile'], source['hermes_profile']))
        if row and isinstance(row['content'], str):
            return row
        return None

    def _bind_source(self, row, source):
        # Reuse the native row's display metadata, without writing plaintext or
        # creating another transcript. This marker associates the specific signed
        # operation with its actual admitted row, even if Core/agent restarts.
        marker = {'operation_id': source['operation_id'], 'text_digest': self.binding.user_text_digest}
        def mark(conn):
            current = conn.execute(
                "SELECT display_metadata FROM messages WHERE id=? AND session_id=? "
                "AND role='user' AND active=1 AND compacted=0 AND COALESCE(display_kind,'')='' AND content=?",
                (row['id'], row['session_id'], row['content'])).fetchone()
            if current is None:
                return False
            metadata = json.loads(current['display_metadata'] or '{}')
            if not isinstance(metadata, dict):
                return False
            if _MEMORY_ORIGIN in metadata:
                return metadata[_MEMORY_ORIGIN] == marker
            metadata[_MEMORY_ORIGIN] = marker
            conn.execute('UPDATE messages SET display_metadata=? WHERE id=?',
                         (json.dumps(metadata), row['id']))
            return True
        return self.agent._session_db._execute_write(mark)

    @staticmethod
    def _ref(owner_ref, scope, summary, source, row, start, length):
        operation = source['operation_id']
        fields = [owner_ref, scope, summary, source['principal'], source['core_profile'],
                  source['hermes_profile'], source['route_id'], operation,
                  row['session_id'], row['id'], row['content'], start, length]
        seal = hashlib.sha256(json.dumps(fields, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()
        return f"mimi-native-user:v1:{operation}.{row['id']}.{start:x}-{length:x}.{seal}"

    def capture(self, *, owner_ref, scope, profile, summary, source_quote=None):
        from agent.context_compressor import _DB_PERSISTED_MARKER
        source = self._current(profile)
        message = getattr(self.agent, '_ui26_user_message', None)
        identity = getattr(self.agent, '_ui26_identity_context', None)
        quote = summary if source_quote is None else source_quote
        if (source is None or not self.binding.user_text_digest or not isinstance(identity, dict)
                or identity.get('origin_session_id') != source['native_sid']
                or not isinstance(message, dict) or message.get('role') != 'user'
                or not message.get(_DB_PERSISTED_MARKER) or type(message.get('_row_id')) is not int
                or not isinstance(quote, str) or not quote.strip() or len(quote) > 500):
            return None
        row = self._row(message['_row_id'], source)
        if row is None or row['session_id'] != self.agent.session_id:
            reanchored = reanchor_user_message(self.agent)
            if (isinstance(reanchored, dict) and reanchored.get('role') == 'user'
                    and reanchored.get(_DB_PERSISTED_MARKER) and type(reanchored.get('_row_id')) is int):
                row = self._row(reanchored['_row_id'], source)
        if (row is None or row['session_id'] != self.agent.session_id
                or hashlib.sha256(row['content'].encode()).hexdigest() != self.binding.user_text_digest):
            return None
        start = row['content'].find(quote)
        if (start < 0 or start > 0xffffffff or row['content'].find(quote, start + 1) >= 0
                or not self._bind_source(row, source)
                or self._current(profile) is None):
            return None
        return self._ref(owner_ref, scope, summary, source, row, start, len(quote))

    def resolve(self, *, owner_ref, scope, profile, source_ref, summary):
        match = _MEMORY_REF.fullmatch(source_ref) if isinstance(source_ref, str) else None
        if not match or self._current(profile) is None:
            return None
        operation, number, offset, size, _ = match.groups()
        row_id, start, length = int(number), int(offset, 16), int(size, 16)
        if not (1 <= row_id < 2**63 and 1 <= length <= 500):
            return None
        source = self.binding.client.call(self.binding.scope, 'validate', operation_id=operation)
        if (source['operation_id'] != operation or source['hermes_profile'] != profile
                or (source['principal'], source['core_profile']) != tuple(self.binding.scope)):
            return None
        row = self._row(row_id, source)
        if (row is None or start + length > len(row['content'])
                or self._ref(owner_ref, scope, summary, source, row, start, length) != source_ref):
            return None
        content = row['content']
        metadata = json.loads(row['display_metadata'] or '{}')
        if (not isinstance(metadata, dict) or metadata.get(_MEMORY_ORIGIN) != {
                'operation_id': operation, 'text_digest': hashlib.sha256(content.encode()).hexdigest()}):
            return None
        # Preserve nearby qualifications, negations and the full ordinary short turn.
        left = max(0, min(start - (700 - length) // 2, len(content) - 700))
        result = dict(role='user', verification='excerpt_matched', excerpt=content[left:left + 700],
                      matched_quote=content[start:start + length])
        # Recheck origin and requester after reading. A revoked route cannot release old text.
        self.binding.client.call(self.binding.scope, 'validate', operation_id=operation)
        if self._current(profile) is None or self._row(row_id, source) != row:
            return None
        return result


def _edit(source, edits, filename):
    for old, new in edits:
        if source.count(new) == 1:
            continue
        if source.count(old) != 1:
            raise ValueError(f'{filename}: identity anchor missing/ambiguous')
        source = source.replace(old, new, 1)
    compile(source, filename, 'exec')
    return source


def patched_sources(sources):
    """Return all validated copies; caller writes only after every anchor passes."""
    api = 'gateway/platforms/api_server.py'
    finalizer = 'agent/turn_finalizer.py'
    context = 'agent/turn_context.py'
    api_edits = [
      ('        payload.setdefault("session_id", self.session_id)\n        payload.setdefault("run_id", self.run_id)',
       '        payload.setdefault("session_id", self.session_id)\n        payload.setdefault("origin_session_id", self.session_id)  '+MARK+'\n        payload.setdefault("run_id", self.run_id)'),
      ('        result, usage = await self._run_agent(conversation_history=history, **ctx["run_kwargs"])',
       '        ui26_turn = {"origin_session_id":request.match_info["session_id"], "run_id":f"run_{uuid.uuid4().hex}", "stream_message_id":f"msg_{uuid.uuid4().hex}"}  # ui26-chat-identity-v1\n        result, usage = await self._run_agent(conversation_history=history, ui26_identity=ui26_turn, **ctx["run_kwargs"])'),
      ('                conversation_history=history, resume_unanswered_turn=True, **ctx["run_kwargs"])',
       '                conversation_history=history, resume_unanswered_turn=True, ui26_identity=ui26_turn, **ctx["run_kwargs"])  # ui26-chat-identity-v1'),
      ('             "runtime": self._effective_turn_runtime(ctx["runtime_request"], result, usage)},',
       '             "runtime": self._effective_turn_runtime(ctx["runtime_request"], result, usage),\n             "native_message_identity":result.get("native_message_identities", {}).get("assistant") if is_dict else None,\n             "native_user_message_identity":result.get("native_message_identities", {}).get("user") if is_dict else None,\n             "ui26_terminal_fields":{k:bool(result[k]) for k in ("cancelled","interrupted","unfinished","failed","error") if k in result} if is_dict else {}},  # ui26-chat-identity-v1'),
      ('        return {key: message.get(key) for key in safe_keys if key in message}',
       '        from ui26_message_identity import project_identity  '+MARK+'\n        return {**{key: message.get(key) for key in safe_keys if key in message}, **project_identity(message)}'),
      ('                    active_run_id=run_id, **ctx["run_kwargs"])',
       '                    active_run_id=run_id, ui26_identity={"origin_session_id":request.match_info["session_id"], "run_id":run_id, "stream_message_id":message_id}, **ctx["run_kwargs"])  '+MARK),
      ('        resume_unanswered_turn: bool = False) -> tuple:',
       '        resume_unanswered_turn: bool = False, ui26_identity: Optional[dict] = None) -> tuple:  '+MARK),
      ('                    if agent_ref is not None:\n',
       '                    if ui26_identity is not None:  '+MARK+'\n                        from ui26_message_identity import bind_turn\n                        bind_turn(agent, **ui26_identity)\n                    if agent_ref is not None:\n'),
      ('        return result, usage\n\n    async def _run_agent(',
       '        if getattr(agent, "_ui26_identity_context", None):  '+MARK+'\n            from ui26_message_identity import saved_identity\n            try:\n                result["native_message_identities"] = saved_identity(agent, run_status=_api_runs.terminal_run_status(result)[0])\n            except Exception:\n                logger.warning("UI26 native identity pending", exc_info=True)\n        return result, usage\n\n    async def _run_agent('),
      ('                is_dict = isinstance(result, dict)\n',
       '                is_dict = isinstance(result, dict)\n                identities = result.get("native_message_identities", {}) if is_dict else {}  '+MARK+'\n                identity_fields = {"native_message_identity":identities.get("assistant"), "native_user_message_identity":identities.get("user")}\n'),
      ('                    "content": final_response, **fields, "runtime": effective_runtime}))',
       '                    "content": final_response, **identity_fields, **fields, "runtime": effective_runtime}))  '+MARK),
      ('                    "session_id": effective_session_id, "message_id": message_id, **fields,\n',
       '                    "session_id": effective_session_id, "message_id": message_id, **identity_fields, **fields,  '+MARK+'\n'),
      ('                    output=final_response, usage=usage,\n',
       '                    output=final_response, usage=usage, **identity_fields,  '+MARK+'\n'),
    ]
    fin_edits = [
      ('        _tail = messages[-1] if messages else None\n',
       '        _tail = messages[-1] if messages else None\n        from ui26_message_identity import select_final_message  '+MARK+'\n        select_final_message(agent, _tail)\n'),
      ('            append_message(messages, {"role": "assistant", "content": final_response})\n',
       '            _ui26_final = {"role": "assistant", "content": final_response}  '+MARK+'\n            append_message(messages, _ui26_final)\n            select_final_message(agent, _ui26_final)\n'),
    ]
    context_edits = [('    return user_msg, pending_cli_message\n',
        '    from ui26_message_identity import select_user_message  '+MARK+'\n    select_user_message(agent, user_msg)\n    return user_msg, pending_cli_message\n')]
    return {api:_edit(sources[api], api_edits, api), finalizer:_edit(sources[finalizer], fin_edits, finalizer),
            context:_edit(sources[context], context_edits, context)}


def apply_isolated(root):
    """Explicit I0 source-copy operation; never called by import or these tests."""
    root = Path(root).resolve()
    if root == Path.home()/'.hermes/hermes-agent':
        raise ValueError('Official/installed Hermes is outside this patch operation')
    paths = ('gateway/platforms/api_server.py', 'agent/turn_finalizer.py', 'agent/turn_context.py')
    updated = patched_sources({p:(root/p).read_text() for p in paths})
    for path, source in updated.items():
        (root/path).write_text(source)
    (root/'ui26_message_identity.py').write_text(Path(__file__).read_text())
