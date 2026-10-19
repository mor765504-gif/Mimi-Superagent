"""Anonymous public snapshot JSON; no account/browser/challenge fallback.

Schema and Artifact operation semantics follow daohoangson/chat-dl (MIT),
https://github.com/daohoangson/chat-dl/tree/main/src/providers/claude
Retrieved 2026-10-12. Independent Python adapter; no copied TypeScript code.
Only SecureFetcher performs network access. Unknown blocks remain in canonical
and exact raw bytes. Artifact source is never executed or called rendered.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import stat
from urllib.parse import parse_qsl
from ..contracts import Candidate, LinkResolution, safe_url, SHARE_TTL_SECONDS
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, fingerprint, private_root
from ..locators import EphemeralLocators

_SHARE_PATH = re.compile(r'/share/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/?\Z')
_MAX_BYTES = 4 * 1024 * 1024


def _identity(url):
    try:
        parsed = safe_url(url)
        match = _SHARE_PATH.fullmatch(parsed.path)
        if (parsed.scheme != 'https' or parsed.hostname != 'claude.ai'
                or parsed.port not in (None, 443) or parsed.query or match is None):
            return None
        source_id = match[1].lower()
        return source_id, 'https://claude.ai/share/' + source_id
    except (ValueError, TypeError):
        return None


def snapshot_url(snapshot_id):
    if _identity('https://claude.ai/share/' + snapshot_id) is None:
        raise ProviderResolutionError('unsupported')
    return ('https://claude.ai/api/chat_snapshots/' + snapshot_id
            + '?rendering_mode=messages&render_all_tools=true')

def _snapshot_identity(url,snapshot_id):
    """Bind JSON without snapshot_uuid to verified final transport identity."""
    try:
        parsed=safe_url(url)
        prefix='/api/chat_snapshots/'
        if (parsed.scheme!='https' or parsed.hostname!='claude.ai' or parsed.port not in (None,443)
                or not parsed.path.startswith(prefix)):
            return False
        identity=_identity('https://claude.ai/share/'+parsed.path[len(prefix):])
        pairs=parse_qsl(parsed.query,keep_blank_values=True)
        return (identity is not None and identity[0]==snapshot_id.lower()
                and len(pairs)==2 and dict(pairs)=={'rendering_mode':'messages','render_all_tools':'true'})
    except (TypeError,ValueError):return False


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('invalid_constant')


def _artifact(block, state, warnings):
    operation = block.get('input')
    if not isinstance(operation, dict) or not isinstance(operation.get('id'), str):
        warnings.append('artifact_operation_unmapped')
        return
    identity = operation['id']
    command = operation.get('command')
    if command == 'create' and isinstance(operation.get('content'), str):
        if identity in state:
            warnings.append('artifact_duplicate_create:' + identity)
            state[identity]['status'] = 'partial'
            return
        state[identity] = {'id': identity, 'title': operation.get('title'),
                           'mime': operation.get('type'), 'content': operation['content'],
                           'status': 'source_captured', 'rendered': False}
    elif command == 'rewrite' and identity in state and isinstance(operation.get('content'), str):
        state[identity]['content'] = operation['content']
        # A full rewrite repairs previous incremental uncertainty.
        state[identity]['status'] = 'source_captured'
    elif command == 'update' and identity in state:
        old, new = operation.get('old_str'), operation.get('new_str')
        if not isinstance(old, str) or not old or not isinstance(new, str) or state[identity]['content'].count(old) != 1:
            warnings.append('artifact_update_match_invalid:' + identity)
            state[identity]['status'] = 'partial'
        else:
            state[identity]['content'] = state[identity]['content'].replace(old, new, 1)
    else:
        warnings.append('artifact_operation_unmapped:' + identity)
        if identity in state:
            state[identity]['status'] = 'partial'


def parse_snapshot(raw, snapshot_id):
    """Supported snapshot schema; identity is public request-bound, never account data.

    The share ID is bound to the checked request path. A generic uuid may
    identify its conversation; only an explicit snapshot_uuid is share identity.
    Unknown blocks are retained verbatim and mark extraction partial.
    """
    try:
        if type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
            raise ValueError('size')
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs, parse_constant=_constant)
        if not isinstance(value, dict) or 'error' in value or value.get('type') == 'error':
            raise ValueError('error')
        if 'snapshot_uuid' in value and value['snapshot_uuid'] != snapshot_id:
            raise ValueError('identity')
        messages = value.get('chat_messages')
        if not isinstance(messages, list) or not messages or len(messages) > 10000:
            raise ValueError('messages')
        normalized, warnings, artifacts = [], [], {}
        for index, message in enumerate(messages):
            if not isinstance(message, dict) or message.get('sender') not in ('human', 'assistant'):
                raise ValueError('role')
            blocks = message.get('content')
            if not isinstance(blocks, list) or not blocks or any(not isinstance(b, dict) for b in blocks):
                raise ValueError('blocks')
            texts = []
            for block in blocks:
                kind = block.get('type')
                if kind == 'text':
                    if not isinstance(block.get('text'), str):
                        raise ValueError('text')
                    texts.append(block['text'])
                elif kind == 'tool_use':
                    if block.get('name') == 'artifacts':
                        _artifact(block, artifacts, warnings)
                    else:
                        warnings.append('tool_use_unmapped:' + str(block.get('name'))[:128])
                elif kind == 'tool_result':
                    if not isinstance(block.get('content'), list):
                        warnings.append('tool_result_content_unmapped')
                else:
                    warnings.append('unknown_content_block:' + str(kind)[:128])
            if message['sender'] == 'human' and not any(t.strip() for t in texts):
                raise ValueError('empty_human')
            normalized.append({'id': message.get('uuid'), 'sequence': index,
                               'role': 'user' if message['sender'] == 'human' else 'assistant',
                               'text': '\n\n'.join(texts), 'blocks': blocks,
                               'timestamp': message.get('created_at'),
                               'provider_metadata': {k: v for k, v in message.items() if k not in ('content', 'sender')}})
        if {m['role'] for m in normalized} != {'user', 'assistant'}:
            raise ValueError('roles')
        title = value.get('name')
        if not isinstance(title, str) or not title.strip() or len(title) > 4096 or any(ord(c) < 32 for c in title):
            title = None
        return {'id': snapshot_id, 'title': title, 'messages': normalized,
                'artifacts': list(artifacts.values()), 'warnings': list(dict.fromkeys(warnings)),
                'provider_metadata': {k: v for k, v in value.items() if k != 'chat_messages'}}
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProviderResolutionError('unavailable') from None


_SOURCE_LANGUAGES = {
    'text/html': 'html',
    'application/vnd.ant.react': 'jsx',
    'text/javascript': 'javascript',
    'application/javascript': 'javascript',
    'text/css': 'css',
    'application/json': 'json',
    'image/svg+xml': 'xml',
}


def _fenced_source(content, language=''):
    """Keep source verbatim inside a fence longer than any source backtick run."""
    longest = max((len(run) for run in re.findall(r'`+', content)), default=0)
    fence = '`' * max(3, longest + 1)
    # Language is exclusively supplied by a static whitelist, never source MIME.
    return fence + language + '\n' + content + '\n' + fence


def to_markdown(conversation):
    sections = ['# ' + (conversation['title'] or 'Claude shared conversation')]
    for message in conversation['messages']:
        sections.append('## ' + message['role'])
        for block in message['blocks']:
            if block.get('type') == 'text':
                sections.append(block['text'])
                if block.get('citations'):
                    sections.append('Citations:\n\n' + _fenced_source(
                        json.dumps(block['citations'], ensure_ascii=False, indent=2), 'json'))
            else:
                sections.append('Content block (source):\n\n' + _fenced_source(
                    json.dumps(block, ensure_ascii=False, indent=2), 'json'))
    for artifact in conversation['artifacts']:
        sections.append('## Artifact source: ' + str(artifact['title'] or artifact['id']))
        sections.append(_fenced_source(artifact['content'], _SOURCE_LANGUAGES.get(artifact['mime'], '')))
        sections.append('Source status: ' + artifact['status'] + '; rendered: false')
    if conversation['warnings']:
        sections.append('Extraction findings:\n\n' + '\n'.join(conversation['warnings']))
    return '\n\n'.join(sections) + '\n'


def original_completeness(raw, snapshot_id):
    conversation = parse_snapshot(raw, snapshot_id)
    warnings = conversation['warnings']
    reasons = list(dict.fromkeys(warning.split(':', 1)[0] for warning in warnings))
    reasons += ['public_upload_attachments_not_in_share', 'artifact_render_resources_unverified']
    count = len(conversation['messages'])
    return {'requested_scope': 'public_shared_conversation',
            'required': ['text', 'media', 'attachments'],
            'source_snapshot_sha256': hashlib.sha256(raw).hexdigest(),
            'text': {'status': 'partial' if warnings else 'complete',
                     'expected': count, 'observed': count},
            'media': {'status': 'unknown', 'expected': None, 'observed': 0},
            'attachments': {'status': 'unavailable', 'expected': None, 'observed': 0},
            'missing_reasons': reasons}


class ClaudeProvider:
    def __init__(self, fetcher, locators, *, clock=None, max_page_bytes=_MAX_BYTES, link_ttl_seconds=3600):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('claude_trusted_host_dependencies_required')
        if (type(max_page_bytes) is not int or not 0 < max_page_bytes <= _MAX_BYTES
                or type(link_ttl_seconds) is not int or not 0 < link_ttl_seconds <= 3600):
            raise ValueError('claude_bounds_invalid')
        if clock is not None and not callable(clock):
            raise ValueError('claude_clock_invalid')
        self.fetcher, self.locators = fetcher, locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_page_bytes, self.link_ttl_seconds = max_page_bytes, link_ttl_seconds

    def can_handle(self, url):
        return _identity(url) is not None

    def _read_page(self, stage):
        self.fetcher.verify(stage)
        if stage.bytes > self.max_page_bytes:
            raise ProviderResolutionError('unavailable')
        root_fd = private_root(self.fetcher.root)
        fd = None
        try:
            if fingerprint(os.fstat(root_fd))[:2] != self.fetcher.root_identity:
                raise FetchError('staging_changed')
            fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
                raise FetchError('staged_file_changed')
            chunks, total = [], 0
            while True:
                chunk = os.read(fd, min(65536, self.max_page_bytes-total+1))
                if not chunk:
                    break
                chunks.append(chunk); total += len(chunk)
                if total > self.max_page_bytes:
                    raise FetchError('size_limit')
            raw = b''.join(chunks)
            if (total != stage.bytes or hashlib.sha256(raw).hexdigest() != stage.sha256
                    or fingerprint(os.fstat(fd)) != stage.fingerprint):
                raise FetchError('staged_file_changed')
            self.fetcher.verify(stage)
            return raw
        finally:
            if fd is not None:
                os.close(fd)
            os.close(root_fd)

    def validate_original(self, resolution, candidate, stage):
        identity = _identity(resolution.canonical_url)
        if (resolution.source != 'claude' or identity is None or resolution.source_id != identity[0]
                or resolution.canonical_url!=identity[1] or candidate not in resolution.candidates
                or candidate.candidate_id != 'original_json' or candidate.mime != 'application/json'
                or not _snapshot_identity(stage.effective_url,identity[0])):
            raise ProviderResolutionError('unavailable')
        parse_snapshot(self._read_page(stage), identity[0])

    def describe_candidates(self, resolution):
        return {c.candidate_id: {'asset_id': 'original-snapshot', 'role': 'evidence', 'priority': 100}
                for c in resolution.candidates}

    def describe_original(self, resolution, candidate, stage):
        self.validate_original(resolution, candidate, stage)
        return original_completeness(self._read_page(stage), resolution.source_id)

    def resolve(self, url, host_ctx: Mapping):
        identity = _identity(url)
        if identity is None:
            raise ProviderResolutionError('unsupported')
        source_id, canonical = identity
        now = self.clock(); end = now + timedelta(seconds=self.link_ttl_seconds)
        target = snapshot_url(source_id)
        inspection = Candidate('claude_snapshot', 'conversation', 'application/json', None,
                               'locator:claude-inspection', end.isoformat())
        # Preserve SecureFetcher HTTP 401/403/429 evidence for host classification.
        stage = self.fetcher.fetch(inspection,target,allowed_hosts=frozenset(('claude.ai',)))
        transferred = False
        try:
            if not _snapshot_identity(stage.effective_url,source_id):
                raise ProviderResolutionError('unavailable')
            parsed = parse_snapshot(self._read_page(stage), source_id)
            if self.clock() >= end:
                raise ProviderResolutionError('unavailable')
            candidate = Candidate('original_json', 'conversation', 'application/json',
                                  'claude-' + source_id + '.snapshot.json',
                                  self.locators.issue(target, end.isoformat()), end.isoformat())
            if host_ctx.get('capture_original') is True:
                bind = getattr(self.fetcher, 'bind_capture', None)
                if not callable(bind):
                    raise FetchError('capture_transport_required')
                bind(candidate, target, stage); transferred = True
            return LinkResolution('claude', source_id, canonical, 'conversation', parsed['title'],
                                  None, None, 'public', now.isoformat(),
                                  (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), (candidate,))
        finally:
            if not transferred:
                self.fetcher.discard(stage)
