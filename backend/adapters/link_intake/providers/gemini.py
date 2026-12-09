"""Anonymous Gemini public-share batchexecute originals and Markdown.

Adapted from https://github.com/bilalmughal1/convolvger
commit afb658a696f33846edcfe84611ac3916ee820ddb (MIT):
src/convolvger/providers/gemini/_fetch.py: _request_body, fetch
src/convolvger/providers/gemini/_batchexecute.py: documents, decode
src/convolvger/providers/gemini/_parse.py: _at, _timestamp, _messages, parse

Only network access is through SecureFetcher. The wire original retains the XSSI prefix, frame
wrapper and nested JSON strings byte for byte. Markdown and parsed metadata are
derivatives. No cookies, tokens, JS or media fetches.
"""
# SPDX-License-Identifier: MIT
# MIT License
#
# Copyright (c) 2026 Fahad Bilal Saleem
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
import hashlib
import os
import re
import stat
from urllib.parse import parse_qsl, urlencode

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, fingerprint, private_root
from ..locators import EphemeralLocators

CONVERSATION_RPC = 'ujx1Bf'
ENDPOINT = 'https://gemini.google.com/_/BardChatUi/data/batchexecute?rpcids=ujx1Bf'
_PREFIX = ")]}'"
_TRAILERS = frozenset(('di', 'af.httprm', 'e'))
_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
_MAX_BYTES = 4 * 1024 * 1024
_PUBLIC_SHARE_HOSTS=frozenset(('share.gemini.google','g.co','gemini.google.com'))


def _share_url(url):
    """Only established public-share routes, never app/account/internal endpoints."""
    try:
        parsed = safe_url(url)
        if parsed.scheme != 'https' or parsed.port not in (None, 443):
            return None
        prefix = '/share/' if parsed.hostname == 'gemini.google.com' else (
            '/gemini/share/' if parsed.hostname == 'g.co' else None)
        if prefix is None or not parsed.path.startswith(prefix):
            return None
        share_id = parsed.path[len(prefix):]
        if _ID.fullmatch(share_id) is None:
            return None
        # Drop known presentation/tracking options; do not guess functional query semantics.
        if any(key != 'hl' and not re.fullmatch(r'utm_[a-z_]+', key)
               for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
            return None
        clean = 'https://' + parsed.hostname + parsed.path
        return share_id, 'https://gemini.google.com/share/' + share_id, clean
    except (ValueError, TypeError):
        return None


def _short_url(url):
    try:
        parsed = safe_url(url)
        return (parsed.scheme == 'https' and parsed.hostname == 'share.gemini.google'
                and parsed.port in (None, 443) and not parsed.query
                and _ID.fullmatch(parsed.path[1:]) is not None)
    except (ValueError, TypeError):
        return False


def original_completeness(raw, share_id):
    parsed = parse_batchexecute(raw, share_id)
    count = len(parsed['messages'])
    return {'requested_scope': 'public_shared_conversation',
            'required': ['text', 'media', 'attachments'],
            'source_snapshot_sha256': hashlib.sha256(raw).hexdigest(),
            'text': {'status': 'partial' if any(w.startswith('canvas_') and w.endswith('unmapped') for w in parsed['warnings']) else 'complete',
                     'expected': count, 'observed': count},
            'media': {'status': 'unknown', 'expected': None, 'observed': 0},
            'attachments': {'status': 'unknown', 'expected': None, 'observed': 0},
            'missing_reasons': ['unmapped_jspb_fields_retained_in_raw',
                               'public_media_schema_unmapped', ('canvas_version_semantics_unverified' if parsed['canvases'] else 'canvas_original_unverified'),
                               *[w for w in parsed['warnings'] if w.startswith('canvas_')],
                               'public_attachments_unverified']}


def _request_body(conversation_id):
    # convolvger _fetch._request_body: [4] is reproduced, not reinterpreted.
    inner = json.dumps([None, conversation_id, [4]], separators=(',', ':'))
    outer = json.dumps([[[CONVERSATION_RPC, inner, None, 'generic']]], separators=(',', ':'))
    return urlencode({'f.req': outer, 'at': ''}).encode('ascii')


def _documents(raw):
    """Port of _batchexecute.documents: parser finds frame ends, not lengths."""
    if not raw.startswith(_PREFIX):
        # Normalized originals must be a single strict JSON document.
        return [json.loads(raw, parse_constant=_reject_constant)]
    decoder = json.JSONDecoder(parse_constant=_reject_constant)
    found = []
    position = len(_PREFIX)
    while position < len(raw):
        while position < len(raw) and raw[position].isspace():
            position += 1
        while position < len(raw) and raw[position].isdigit():
            position += 1
        while position < len(raw) and raw[position].isspace():
            position += 1
        if position >= len(raw):
            break
        document, position = decoder.raw_decode(raw, position)
        found.append(document)
    if not found:
        raise ProviderResolutionError('unavailable')
    return found


def _reject_constant(value):
    raise ValueError('non_json_constant')


def _decode(raw):
    """Port of _batchexecute.decode; only the named conversation RPC is used."""
    envelopes = []
    for rows in _documents(raw):
        if not isinstance(rows, list):
            raise ProviderResolutionError('unavailable')
        for row in rows:
            if not isinstance(row, list) or not row:
                continue
            tag = row[0]
            if tag in _TRAILERS or tag != 'wrb.fr':
                continue
            if len(row) < 3 or not isinstance(row[1], str):
                raise ProviderResolutionError('unavailable')
            if row[2] is None:
                envelopes.append((row[1], None))
            elif isinstance(row[2], str):
                envelopes.append((row[1], json.loads(row[2], parse_constant=_reject_constant)))
            else:
                raise ProviderResolutionError('unavailable')
    if not envelopes:
        raise ProviderResolutionError('unavailable')
    return envelopes


def _at(node, *indices):
    for index in indices:
        if not isinstance(node, list) or len(node) <= index:
            return None
        node = node[index]
    return node


def _timestamp(value):
    seconds, nanos = _at(value, 0), _at(value, 1)
    if type(seconds) not in (int, float):
        return None
    fraction = nanos / 1_000_000_000 if type(nanos) in (int, float) else 0.0
    try:
        return datetime.fromtimestamp(seconds + fraction, tz=timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def _messages(turn):
    # Measured positional paths from convolvger _parse._messages.
    prompt = _at(turn, 2, 0, 0)
    answer = _at(turn, 3, 0, 0, 1, 0)
    # Unlike an archival finding, intake must refuse empty/incomplete originals.
    if not all(isinstance(text, str) and text.strip() for text in (prompt, answer)):
        raise ProviderResolutionError('unavailable')
    metadata = {}
    content_id = _at(turn, 3, 0, 0, 0)
    if isinstance(content_id, str):
        metadata['response_content_id'] = content_id
    parent = _at(turn, 1)
    if parent is not None:
        metadata['parent'] = parent
    citations = _at(turn, 3, 0, 0, 2, 1)
    if citations:
        metadata['citations'] = citations
    queries = _at(turn, 3, 1)
    if queries:
        if not isinstance(queries, list):
            raise ProviderResolutionError('unavailable')
        metadata['search_queries'] = [_at(query, 0) for query in queries if _at(query, 0)]
    when = _timestamp(_at(turn, 4))
    response_id = _at(turn, 0, 1)
    return [
        {'role': 'user', 'text': prompt, 'timestamp': when, 'provider_metadata': {}},
        {'role': 'model', 'text': answer, 'timestamp': when,
         'id': response_id if isinstance(response_id, str) else None, 'provider_metadata': metadata},
    ]


def _canvas_sources(turn, turn_index, wire_sha, warnings):
    """Measured public Canvas slots only; field/version meanings remain unknown.

    A source occurrence is retained even when another occurrence has identical
    bytes. No referenced resource is fetched and no source is executed.
    """
    nodes = _at(turn, 3, 0, 0, 30)
    if nodes is None or nodes == []:
        return []
    if not isinstance(nodes, list) or len(nodes) > 256:
        warnings.append('canvas_schema_unmapped')
        return []
    result = []
    for node_index, node in enumerate(nodes):
        if not isinstance(node, list):
            warnings.append('canvas_schema_unmapped')
            continue
        path = [turn_index, 3, 0, 0, 30, node_index]
        variants = []

        def source(value, suffix, language=None, populated=False):
            if value is None:
                if populated:
                    warnings.append('canvas_source_slot_unmapped')
                return
            if not isinstance(value, str):
                warnings.append('canvas_source_slot_unmapped')
                return
            raw = value.encode('utf-8')
            variants.append(dict(text=value, source_path=path+suffix,
                                 sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                                 format=language if language in ('html', 'javascript', 'python', 'css') else None))

        source(_at(node, 4), [4])
        groups = _at(node, 8)
        if groups not in (None, []):
            if not isinstance(groups, list):
                warnings.append('canvas_source_slot_unmapped')
            else:
                for group_index, group in enumerate(groups):
                    if not isinstance(group, list):
                        warnings.append('canvas_source_slot_unmapped')
                        continue
                    for item_index, item in enumerate(group):
                        pair = _at(item, 3)
                        if not isinstance(pair, list) or not pair:
                            warnings.append('canvas_source_slot_unmapped')
                        else:
                            source(_at(pair, 0), [8, group_index, item_index, 3, 0], _at(pair, 1), populated=True)
        pair = _at(node, 14)
        if pair is not None:
            if not isinstance(pair, list) or not pair:
                warnings.append('canvas_source_slot_unmapped')
            else:
                source(_at(pair, 0), [14, 0], _at(pair, 1), populated=True)
        if not variants:
            warnings.append('canvas_source_slot_unmapped')
        # Opaque values are preserved, without assigning invented semantics.
        result.append(dict(turn_index=turn_index, node_path=path,
                           opaque_id=_at(node, 0), opaque_uuid=_at(node, 1),
                           title=_at(node, 2), filename=_at(node, 9),
                           variant_semantics='unknown', variants=variants,
                           source_snapshot_sha256=wire_sha))
    return result


def _source_fence(text, language=None):
    # Fence length strictly exceeds every backtick run in the inert source.
    fence = '`' * max(3, 1+max((len(m.group()) for m in re.finditer(r'`+', text)), default=0))
    language = language if language in ('html', 'javascript', 'python', 'css') else 'html'
    return fence+language+'\n'+text+'\n'+fence


def parse_batchexecute(body, share_id):
    """Decode exact wire bytes using convolvger's JSPB paths, validate identity.

    Error pages, absent/null payloads, missing roles, malformed nested JSON and
    cross-share responses are unavailable. Null is not proof of private/deleted.
    Metadata is enumerated as upstream; unmodelled fields remain in original.
    """
    try:
        if type(body) is not bytes or not 0 < len(body) <= _MAX_BYTES:
            raise ProviderResolutionError('unavailable')
        raw = body.decode('utf-8')
        if '\x00' in raw:
            raise ProviderResolutionError('unavailable')
        payloads = [payload for rpc, payload in _decode(raw) if rpc == CONVERSATION_RPC]
        if len(payloads) != 1 or payloads[0] is None:
            raise ProviderResolutionError('unavailable')
        root = _at(payloads[0], 0)
        turns = _at(root, 1)
        if not isinstance(turns, list) or not turns or _at(root, 3) != share_id:
            raise ProviderResolutionError('unavailable')
        messages, canvases = [], []
        warnings = ['unmapped_jspb_fields_retained_in_raw']
        wire_sha = hashlib.sha256(body).hexdigest()
        for index, turn in enumerate(turns):
            messages.extend(_messages(turn))
            canvases.extend(_canvas_sources(turn, index, wire_sha, warnings))
        metadata = {'share_id': share_id}
        model = _at(root, 2, 7, 2)
        if isinstance(model, str):
            metadata['model'] = model
        retrieved = _timestamp(_at(root, 4))
        if retrieved is not None:
            metadata['payload_timestamp'] = retrieved
        title = _at(root, 2, 1)
        if (not isinstance(title, str) or not title.strip() or len(title) > 4096
                or any(ord(c) < 32 for c in title)):
            title = None
        else:
            title = title.strip()
        return {'id': _at(turns[0], 0, 0), 'title': title, 'messages': messages,
                'turns': [{'index': index, 'message_indices': [index * 2, index * 2 + 1]}
                          for index in range(len(turns))],
                'canvases': canvases,
                'source_snapshot_sha256': wire_sha,
                'warnings': list(dict.fromkeys(warnings)),
                'provider_metadata': metadata}
    except ProviderResolutionError:
        raise
    except (UnicodeError, ValueError, TypeError, RecursionError, OverflowError):
        raise ProviderResolutionError('unavailable') from None


def to_markdown(conversation):
    """Render ordered user/model messages, without rewriting model Markdown.

    Citations stay in their native nested JSON shape; search terms are included
    separately. No referenced URLs/media are fetched or presented as attachments.
    """
    sections = ['# ' + (conversation['title'] or 'Gemini conversation')]
    for index, message in enumerate(conversation['messages']):
        if index % 2 == 0:
            sections.append('## Turn ' + str(index // 2 + 1))
        sections.append('### ' + message['role'] + '\n\n' + message['text'])
        metadata = message['provider_metadata']
        if 'citations' in metadata:
            sections.append('#### Citations\n\n' +
                            json.dumps(metadata['citations'], ensure_ascii=False, indent=2))
        if 'search_queries' in metadata:
            sections.append('#### Search queries\n\n' +
                            json.dumps(metadata['search_queries'], ensure_ascii=False, indent=2))
    for canvas in conversation.get('canvases', []):
        sections.append('## Canvas source — turn '+str(canvas['turn_index']+1)+'; variant semantics: unknown')
        for variant in canvas['variants']:
            sections.append('Source path: '+json.dumps(variant['source_path'])+'; UTF-8 SHA256: '+variant['sha256'])
            sections.append(_source_fence(variant['text'], variant['format']))
    return '\n\n'.join(sections) + '\n'


class GeminiProvider:
    """Anonymous public RPC through bound host dependencies; no separate HTTP path."""
    def __init__(self, fetcher, locators, *, clock=None, link_ttl_seconds=LINK_TTL_SECONDS,
                 max_page_bytes=_MAX_BYTES):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('gemini_host_dependencies_required')
        if type(link_ttl_seconds) is not int or not 0 < link_ttl_seconds <= LINK_TTL_SECONDS:
            raise ValueError('gemini_link_ttl_invalid')
        if type(max_page_bytes) is not int or not 0 < max_page_bytes <= _MAX_BYTES:
            raise ValueError('gemini_page_limit_invalid')
        if clock is not None and not callable(clock):
            raise ValueError('gemini_clock_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.link_ttl_seconds = link_ttl_seconds
        # Retain the existing constructor's host byte-budget name.
        self.max_page_bytes = max_page_bytes

    def can_handle(self, url):
        return _share_url(url) is not None or _short_url(url)

    def validate_original(self, resolution, candidate, stage) -> None:
        identity = _share_url(resolution.canonical_url)
        if (resolution.source != 'gemini' or identity is None
                or resolution.source_id != identity[0] or resolution.canonical_url != identity[1]
                or candidate.mime != 'text/plain' or candidate.candidate_id != 'original_wire'):
            raise ProviderResolutionError('unavailable')
        body = self._read_page(stage)
        parse_batchexecute(body, resolution.source_id)
        return None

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

    def describe_candidates(self, resolution):
        return {c.candidate_id: {'asset_id': 'original-wire', 'role': 'evidence', 'priority': 100}
                for c in resolution.candidates}

    def describe_original(self, resolution, candidate, stage):
        self.validate_original(resolution, candidate, stage)
        return original_completeness(self._read_page(stage), resolution.source_id)

    def resolve(self, url, host_ctx: Mapping):
        identity = _share_url(url)
        if identity is None:
            if _short_url(url):
                end=(self.clock()+timedelta(seconds=self.link_ttl_seconds)).isoformat()
                routing=Candidate('gemini_short','web','text/html',None,'locator:gemini-routing',end)
                stage=self.fetcher.fetch(routing,url,allowed_hosts=_PUBLIC_SHARE_HOSTS)
                try:
                    self.fetcher.verify(stage)
                    identity=_share_url(stage.effective_url)
                    if identity is None:raise ProviderResolutionError('unavailable')
                finally:self.fetcher.discard(stage)
            else:raise ProviderResolutionError('unsupported')
        share_id, canonical, _ = identity
        now = self.clock()
        end = now + timedelta(seconds=self.link_ttl_seconds)
        link_end = end.isoformat()
        inspection = Candidate('gemini_rpc', 'conversation', 'text/plain', None,
                               'locator:gemini-inspection', link_end)
        post = getattr(self.fetcher, 'post', None)
        if not callable(post):
            raise FetchError('post_transport_required')
        body = _request_body(share_id)
        stage = post(inspection, ENDPOINT, body)
        transferred = False
        try:
            parsed = parse_batchexecute(self._read_page(stage), share_id)
            if self.clock() >= end:
                raise ProviderResolutionError('unavailable')
            candidate = Candidate('original_wire', 'conversation', 'text/plain',
                                  'gemini-' + share_id + '.batchexecute.txt',
                                  self.locators.issue(ENDPOINT, link_end), link_end)
            if host_ctx.get('capture_original') is True:
                bind = getattr(self.fetcher, 'bind_capture', None)
                if not callable(bind):
                    raise FetchError('capture_transport_required')
                bind(candidate, ENDPOINT, stage)
                transferred = True
            else:
                bind = getattr(self.fetcher, 'bind_post', None)
                if not callable(bind):
                    raise FetchError('post_transport_required')
                bind(candidate, ENDPOINT, body)
            return LinkResolution('gemini', share_id, canonical, 'conversation', parsed['title'],
                                  None, None, 'public', now.isoformat(),
                                  (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), (candidate,))
        finally:
            if not transferred:
                self.fetcher.discard(stage)
