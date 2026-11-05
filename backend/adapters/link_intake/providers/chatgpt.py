# Turbo-stream parsing adapted from:
# https://github.com/chickensintrees/chatgpt-share-reader/blob/e23dc9fd617f227dc169ec19f3028d5a4e670f6f/chatgpt_share_reader.py
# Commit: e23dc9fd617f227dc169ec19f3028d5a4e670f6f; MIT License.
# Reused: _read_js_string, extract_stream, Decoder, _parse_promise_lines,
# decode_stream, find_conversation, _ordered_nodes, parts_to_text and rendering.
# Adaptations enforce complete chunks, bounded graphs and explicit loss receipts.
# MIT License
#
# Copyright (c) 2026 chickensintrees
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

"""Bounded public ChatGPT shared-conversation leaf.

Host composition: ChatGPTProvider(fetcher=SecureFetcher(...),
locators=EphemeralLocators(binding), clock=clock), or the same dependencies in
host_ctx. Optional host-known provider_expires_at caps both lifetimes. No account,
proxy, cookies, model-supplied identity, API discovery or business writes.

The original representation is the HTML page containing the conversation, not a
fabricated JSON/Markdown download. The local pure parser reuses the MIT reader;
Markdown conversion, 24h snapshot persistence and analysis stay with the later
facade/deriver. Resolve's temporary inspection stage is discarded, and the host
subsequently fetches the candidate through its existing SecureFetcher.
"""
from collections.abc import Mapping
from datetime import timedelta
from html.parser import HTMLParser
import hashlib
import json
import os
import re
import stat
from urllib.parse import unquote, urlsplit

from adapters.share_intake.extractor import (
    ALLOWED_HOSTS, SHARE_PATH, ShareError, decode_flight, _scripts,
)
from adapters.link_intake.errors import ProviderResolutionError
from ..contracts import (
    Candidate, LinkResolution, Receipt, LINK_TTL_SECONDS, SHARE_TTL_SECONDS,
    instant, safe_url,
)
from ..fetch import SecureFetcher, FetchError, VerifiedStage, fingerprint, open_transport
from ..locators import EphemeralLocators

MAX_PAGE_BYTES = 32 * 1024 * 1024
_ENQUEUE_PATTERN = re.compile(r"streamController\.enqueue\(")


class ChatGPTProviderError(ValueError):
    """Finite failure reason only; raw URL, payload, headers and causes stay private."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _typed_http_error(exc):
    if not isinstance(exc, FetchError):
        return None
    try:
        code = exc.http_status
    except Exception:
        return None
    if type(code) is int and 100 <= code <= 599:
        return FetchError('http_failed', http_status=code)
    return None


def _read_js_string(s, start):
    """Read a double-quoted JS string literal.

    ``start`` indexes the opening quote. Returns ``(raw_escaped_body, end)``
    where ``end`` is the index just past the closing quote and
    ``raw_escaped_body`` still contains backslash escapes (so it can be handed
    back to ``json.loads`` wrapped in quotes).
    """
    if start >= len(s) or s[start] != '"':
        raise ValueError("expected opening quote")
    i = start + 1
    out = []
    while i < len(s):
        c = s[i]
        if c == "\\":
            # Keep the escape pair intact; let json.loads interpret it.
            out.append(s[i : i + 2])
            i += 2
            continue
        if c == '"':
            return "".join(out), i + 1
        out.append(c)
        i += 1
    raise ShareError("unsupported_page", "unterminated stream chunk")


def extract_stream(html):
    """Extract and concatenate the turbo-stream payload from page HTML.

    Every ``streamController.enqueue("...")`` argument is JS-unescaped and
    joined in order. Returns the concatenated payload string (possibly empty if
    no enqueue calls are present).
    """
    chunks = []
    scripts = "\n".join(text for _attrs, text in _scripts(html))
    cursor = 0
    while True:
        m = _ENQUEUE_PATTERN.search(scripts, cursor)
        if m is None:
            break
        # Consume each complete argument before searching again. A message may
        # quote enqueue source inside this escaped string; it is not a JS call.
        start = m.end()
        j = start
        # Skip whitespace between '(' and the string literal.
        while j < len(scripts) and scripts[j] in " \n\t\r":
            j += 1
        if j < len(scripts) and scripts[j] == '"':
            raw, end = _read_js_string(scripts, j)
            try:
                closing = end
                while closing < len(scripts) and scripts[closing].isspace():
                    closing += 1
                if closing >= len(scripts) or scripts[closing] != ")":
                    raise ShareError("unsupported_page", "incomplete enqueue call")
                chunks.append(json.loads('"' + raw + '"'))
                cursor = end
            except json.JSONDecodeError:
                raise ShareError("unsupported_page", "malformed stream chunk") from None
        else:
            raise ShareError("unsupported_page", "unsupported stream chunk")
    return "".join(chunks)



class Decoder:
    """Resolve a positional-flatten ``flat`` array into a real object tree.

    Indices are pointers into ``flat``; ``promises`` maps an index to an
    already-resolved value (spliced in for deferred promise slots). Results are
    memoised, and a cycle guard prevents infinite recursion on self-referential
    graphs.
    """

    def __init__(self, flat, promises=None):
        self.flat = flat
        self.promises = promises or {}
        self.memo = {}
        self.inprogress = set()
        self.issues = set()

    def resolve_edge(self, e):
        """Resolve a single edge: an index pointer or an inline literal."""
        # bool is a subclass of int, so check it first.
        if isinstance(e, bool):
            return e
        if isinstance(e, int):
            if e < 0:
                return None  # sentinel: undefined / hole
            if e in self.promises:
                return self.promises[e]
            if 0 <= e < len(self.flat):
                return self.resolve_index(e)
            self.issues.add("invalid_stream_reference")
            return None
        return e  # inline literal (str / float / None)

    def resolve_index(self, i):
        """Resolve the value living at ``flat[i]`` (recursively, memoised)."""
        if len(self.inprogress) >= 200:
            self.issues.add("stream_depth_limit")
            return None
        if i in self.memo:
            return self.memo[i]
        if i in self.inprogress:
            return None  # cycle guard
        self.inprogress.add(i)
        node = self.flat[i]

        if isinstance(node, bool):
            val = node
        elif isinstance(node, dict):
            val = {}
            self.memo[i] = val  # publish early so cycles resolve to this dict
            for k, v in node.items():
                if isinstance(k, str) and k.startswith("_"):
                    rest = k[1:]
                    key = self.resolve_edge(int(rest)) if rest.lstrip("-").isdigit() else k
                else:
                    key = k
                # Object keys must be hashable strings; coerce defensively.
                if not isinstance(key, str):
                    key = str(key)
                val[key] = self.resolve_edge(v)
        elif isinstance(node, list):
            val = []
            self.memo[i] = val
            if (len(node) == 2 and node[0] == 'P'
                    and type(node[1]) is int and node[1] not in self.promises):
                self.issues.add('unresolved_deferred_data')
            for x in node:
                val.append(self.resolve_edge(x))
        else:
            val = node  # str / float / None

        self.memo[i] = val
        self.inprogress.discard(i)
        return val


def _parse_promise_lines(lines):
    """Decode ``P<idx>:<json>`` promise lines into ``{idx: value}``.

    Each promise value is itself a positional-flatten payload (its own ``flat``
    array), so we recursively decode it. Malformed lines record incompleteness.
    """
    promises = {}
    issues = set()
    for ln in lines:
        m = re.match(r"^P(\d+):(.*)$", ln)
        if not m:
            if ln.strip(): issues.add("malformed_deferred_data")
            continue
        idx = int(m.group(1))
        body = m.group(2)
        try:
            sub_flat = json.loads(body)
        except json.JSONDecodeError:
            issues.add("malformed_deferred_data")
            continue
        if isinstance(sub_flat, list) and sub_flat:
            try:
                sub = Decoder(sub_flat)
                promises[idx] = sub.resolve_index(0)
                issues.update(sub.issues)
            except Exception:
                issues.add("malformed_deferred_data")
                promises[idx] = None
        else:
            promises[idx] = sub_flat
    return promises, issues


def decode_stream(stream):
    """Decode a turbo-stream payload string.

    Returns ``(root, decoder)`` where ``root`` is the hydrated object tree
    (slot 0 fully resolved) and ``decoder`` is the :class:`Decoder` used (handy
    for resolving other slots). Raises ``ValueError`` if the payload has no
    parseable first line.
    """
    if not stream or not stream.strip():
        raise ValueError("empty turbo-stream payload")
    lines = stream.split("\n")
    try:
        flat = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise ValueError(f"first turbo-stream line is not JSON: {exc}") from exc
    if not isinstance(flat, list) or not flat:
        raise ValueError("first turbo-stream line is not a JSON array")
    promises, issues = _parse_promise_lines(lines[1:])
    dec = Decoder(flat, promises)
    # Compatibility: historical router streams use null + alternating keys.
    root = decode_flight(flat) if flat[0] is None else dec.resolve_index(0)
    dec.issues.update(issues)
    return root, dec



def find_conversation(root):
    """Find the conversation payload inside a hydrated turbo-stream tree.

    Tries the known React Router loader path first, then falls back to a
    bounded depth-first search for any dict containing ``mapping`` or
    ``linear_conversation``. Returns the conversation dict, or ``None``.
    """
    # Known fast path: React Router loaderData for the share route.
    try:
        ld = root["loaderData"]
        for route_key, route in ld.items():
            if not isinstance(route, dict):
                continue
            server = route.get("serverResponse")
            if isinstance(server, dict):
                data = server.get("data")
                if isinstance(data, dict) and (
                    "mapping" in data or "linear_conversation" in data
                ):
                    return data
    except Exception:
        pass

    # Fallback: bounded DFS for a conversation-shaped dict.
    found = []
    seen_ids = set()

    def walk(n, depth=0):
        if depth > 60 or found:
            return
        if isinstance(n, dict):
            if id(n) in seen_ids:
                return
            seen_ids.add(id(n))
            if "mapping" in n or "linear_conversation" in n:
                found.append(n)
                return
            for v in n.values():
                walk(v, depth + 1)
        elif isinstance(n, list):
            if id(n) in seen_ids:
                return
            seen_ids.add(id(n))
            for v in n:
                walk(v, depth + 1)

    walk(root)
    return found[0] if found else None



def _error_reason(root):
    """Only explicit provider error objects classify a 200 error page."""
    if not isinstance(root, dict):
        return None
    responses = []
    routes = root.get('loaderData')
    if isinstance(routes, dict):
        responses.extend(v.get('serverResponse') for k, v in routes.items()
                         if isinstance(k, str) and k.startswith('routes/share') and isinstance(v, dict))
    if 'serverResponse' in root:
        responses.append(root['serverResponse'])
    for response in responses:
        if not isinstance(response, dict) or response.get('type') != 'error':
            continue
        words = response.get('error')
        words = ' '.join(words.split()).casefold() if isinstance(words, str) else ''
        if words == 'you do not have access':
            return 'private'
        if words == 'conversation has been deleted. start a new chat.':
            return 'deleted'
        return 'unavailable'
    if root.get('errors'):
        return 'unavailable'
    return None


def _page_payload(html):
    stream = extract_stream(html)
    if stream:
        try:
            root, decoder = decode_stream(stream)
            return root, decoder.issues
        except (ValueError, TypeError, IndexError, RecursionError):
            raise ShareError('unsupported_page', 'invalid turbo stream') from None
    for attrs, text in _scripts(html):
        if attrs.get('id') == '__NEXT_DATA__':
            try:
                return json.loads(text)['props']['pageProps'], set()
            except (ValueError, KeyError, TypeError):
                raise ShareError('unsupported_page', 'invalid legacy payload') from None
        # Older non-stream router hydration is ordinary JSON, never JavaScript
        # execution. raw_decode preserves text escapes and cannot invoke code.
        match = re.search(r'(?:window\.)?__reactRouterContext\s*=\s*', text)
        if match:
            try:
                start = match.end()
                while start < len(text) and text[start].isspace():
                    start += 1
                root, _end = json.JSONDecoder().raw_decode(text, start)
            except ValueError:
                continue
            if isinstance(root, dict):
                state = root.get('state', root)
                if isinstance(state, dict) and 'loaderData' in state:
                    return state, set()
    raise ShareError('unsupported_page', 'no conversation payload')


def _ordered_nodes(conv, issues):
    """Adapt the reader's linear preference / mapping DFS with loss detection.

    Mapping checks cover all supplied links. Linear order is authoritative for
    the displayed branch; alternate complete branches are not appended to it.
    Historical fixtures need not carry parent/children fields.
    """
    mapping = conv.get('mapping')
    if mapping is not None and not isinstance(mapping, dict):
        issues.add('mapping_invalid')
        mapping = {}
    mapping = mapping or {}
    for nid, node in mapping.items():
        if not isinstance(node, dict):
            issues.add('mapping_invalid_node')
            continue
        if node.get('id') not in (None, nid):
            issues.add('mapping_invalid_node')
        parent = node.get('parent')
        if parent is not None:
            if not isinstance(parent, str) or parent not in mapping:
                issues.add('mapping_broken_link')
            else:
                parent_node = mapping[parent]
                if isinstance(parent_node, dict) and 'children' in parent_node and nid not in (parent_node.get('children') or []):
                    issues.add('mapping_broken_link')
        children = node.get('children')
        if children is not None and not isinstance(children, list):
            issues.add('mapping_broken_link')
            continue
        for child in children or []:
            if not isinstance(child, str) or child not in mapping:
                issues.add('mapping_broken_link')
            elif isinstance(mapping[child], dict) and 'parent' in mapping[child] and mapping[child]['parent'] != nid:
                issues.add('mapping_broken_link')

    # Parent links can contain a cycle even when child arrays are absent.
    checked_parents = set()
    for nid in mapping:
        path = set()
        current = nid
        while isinstance(current, str) and current in mapping and current not in checked_parents:
            if current in path:
                issues.add('mapping_cycle')
                break
            path.add(current)
            node = mapping[current]
            current = node.get('parent') if isinstance(node, dict) else None
        checked_parents.update(path)

    # Iterative DFS retains upstream child ordering without Python stack limits.
    roots = [k for k, v in mapping.items() if isinstance(v, dict) and not v.get('parent')]
    order, colors = [], {}
    for nid in roots + list(mapping):
        if colors.get(nid):
            continue
        stack = [(nid, False)]
        while stack:
            current, leaving = stack.pop()
            if leaving:
                colors[current] = 2
                continue
            if colors.get(current) == 1:
                issues.add('mapping_cycle')
                continue
            if colors.get(current) == 2:
                continue
            colors[current] = 1
            node = mapping[current]
            order.append(node)
            stack.append((current, True))
            children = node.get('children') if isinstance(node, dict) else None
            if isinstance(children, list):
                stack.extend((c, False) for c in reversed(children) if isinstance(c, str) and c in mapping)
    if mapping and not roots:
        issues.add('mapping_cycle')

    linear = conv.get('linear_conversation')
    if linear is not None and not isinstance(linear, list):
        issues.add('linear_invalid')
    if isinstance(linear, list) and linear:
        nodes, seen = [], set()
        for node in linear:
            if not isinstance(node, dict):
                issues.add('linear_invalid_node')
                nodes.append(None)
                continue
            nid = node.get('id')
            if nid is not None:
                if not isinstance(nid, str) or nid in seen:
                    issues.add('linear_invalid_node')
                else:
                    seen.add(nid)
                if isinstance(nid, str) and isinstance(conv.get('mapping'), dict):
                    if nid not in mapping:
                        issues.add('mapping_missing_node')
                    else:
                        mapped = mapping[nid]
                        if isinstance(mapped, dict) and 'message' in node and node['message'] != mapped.get('message'):
                            issues.add('linear_mapping_conflict')
                        node = mapped
            elif 'message' not in node:
                issues.add('linear_invalid_node')
            nodes.append(node)
        # A linear list selects one displayed branch, but must not drop visible
        # ancestors on that branch. Complete alternate branches remain excluded.
        ancestors = set()
        for nid in seen:
            current = mapping.get(nid)
            parent = current.get('parent') if isinstance(current, dict) else None
            while isinstance(parent, str) and parent in mapping and parent not in ancestors:
                ancestors.add(parent)
                node = mapping[parent]
                message = node.get('message') if isinstance(node, dict) else None
                if parent not in seen and isinstance(message, dict) and not _hidden_message(message):
                    issues.add('linear_missing_node')
                parent = node.get('parent') if isinstance(node, dict) else None
        return nodes
    return order


def _fenced_code(text, language):
    # An embedded fence in code must not close the outer fence prematurely.
    longest = max((len(m[0]) for m in re.finditer(r'`{3,}', text)), default=2)
    fence = '`' * (longest + 1)
    language = language if isinstance(language, str) and re.fullmatch(r'[\w.+-]{0,64}', language) else ''
    if language == 'unknown':
        language = ''
    return fence + language + '\n' + text + ('' if text.endswith('\n') else '\n') + fence


def parts_to_text(content, issues, multimodal):
    """Reader's parts/text/code rendering, with explicit modality placeholders.

    Strings stay byte-for-byte text-equivalent: no citation cleaning, stripping
    or lossy encoding round-trip. Asset locators are never exported or fetched.
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, dict):
        return ''
    ctype = content.get('content_type') or content.get('type')
    if ctype == 'code' and isinstance(content.get('text'), str):
        return _fenced_code(content['text'], content.get('language')) if content['text'].strip() else ''
    if ctype in ('image_asset_pointer', 'image'):
        multimodal.add('image')
        return '[图片占位：未包含图片原件]'
    if isinstance(ctype, str) and ('audio' in ctype or ctype in ('input_audio', 'output_audio')):
        multimodal.add('audio')
        parts = content.get('parts')
        text = '\n'.join(parts_to_text(p, issues, multimodal) for p in parts) if isinstance(parts, list) else content.get('text', '')
        return (text + '\n' if isinstance(text, str) and text else '') + '[音频占位：未包含音频原件]'
    if ctype in ('file', 'file_asset_pointer', 'video', 'video_asset_pointer'):
        multimodal.add('video' if 'video' in ctype else 'file')
        return '[附件占位：未包含附件原件]'
    parts = content.get('parts')
    if isinstance(parts, list):
        out = []
        for part in parts:
            if isinstance(part, (str, dict)):
                text = parts_to_text(part, issues, multimodal)
                if text:
                    out.append(text)
                elif isinstance(part, dict):
                    issues.add('unsupported_content')
                    out.append('[未解析的消息片段]')
            else:
                issues.add('unsupported_content')
                out.append('[未解析的消息片段]')
        return '\n'.join(out)
    if isinstance(content.get('text'), str):
        return content['text']
    if ctype in ('tool_response', 'execution_output') and isinstance(content.get('output'), str):
        return content['output']
    if ctype not in (None, 'text', 'multimodal_text'):
        issues.add('unsupported_content')
    return ''


def _hidden_message(message):
    metadata = message.get('metadata')
    content = message.get('content')
    ctype = content.get('content_type') if isinstance(content, dict) else None
    return ((isinstance(metadata, dict) and metadata.get('is_visually_hidden_from_conversation') is True)
            or ctype in ('model_editable_context', 'thoughts', 'reasoning_recap'))


def parse_share_html(html):
    """Pure parse: title/ordered turns plus completeness and modality evidence.

    A no-message root and explicitly hidden/internal records are intentional
    omissions. A visible empty/missing message gets a placeholder and partial;
    it cannot pass either provider original-validation boundary.
    """
    root, decoder_issues = _page_payload(html)
    reason = _error_reason(root)
    if reason:
        raise ProviderResolutionError(reason) from None
    conv = find_conversation(root)
    if conv is None:
        raise ShareError('unsupported_page', 'no conversation payload')
    issues, multimodal, turns = set(decoder_issues), set(), []
    omitted = 0
    for node in _ordered_nodes(conv, issues):
        message = node.get('message') if isinstance(node, dict) else None
        if not isinstance(message, dict):
            if (isinstance(node, dict) and node.get('parent') is None
                    and node.get('message') is None and isinstance(node.get('children'), list)):
                continue  # captured structural roots can omit message entirely
            issues.add('missing_message')
            turns.append({'role':'unknown', 'text':'[消息缺失：无法恢复角色和正文]'})
            continue
        author = message.get('author')
        role = author.get('role') if isinstance(author, dict) else None
        content = message.get('content')
        if _hidden_message(message):
            omitted += 1
            continue
        if role not in ('user', 'assistant', 'tool', 'system'):
            issues.add('unknown_role')
            role = 'unknown'
        text = parts_to_text(content, issues, multimodal)
        if not text.strip():
            issues.add('empty_message')
            text = '[消息内容为空：无法确认完整性]'
        turns.append({'role':role, 'text':text})
    if not any(t['role'] in ('user', 'assistant') for t in turns):
        raise ShareError('unsupported_page', 'no visible conversational messages')
    return dict(title=conv.get('title') if isinstance(conv.get('title'), str) else '',
                turns=turns, issues=sorted(issues), multimodal=sorted(multimodal),
                multimodal_original=False, omitted_internal_messages=omitted)


def to_markdown(conversation):
    """Role-labelled derived text; HTML remains the only acquisition original."""
    lines = ['# ' + (conversation['title'] or 'ChatGPT 对话'), '']
    labels = {'user':'User', 'assistant':'ChatGPT', 'tool':'Tool', 'system':'System', 'unknown':'Unknown'}
    for turn in conversation['turns']:
        lines.extend(['### ' + labels[turn['role']], '', turn['text'], ''])
    # Do not strip the message body: code indentation and trailing newlines matter.
    return '\n'.join(lines)


def transcript_receipt(html):
    """Local derivation receipt, not a resolve/adopt or multimodal-original claim.

    Frozen host resolve/validate_original contracts have no partial metadata
    channel. The deriver can use this pure helper on authorized original HTML;
    structural partials are separately refused by resolve/validate_original.
    """
    conversation = parse_share_html(html)
    conversation['markdown'] = to_markdown(conversation)
    partial = bool(conversation['issues'] or conversation['multimodal'])
    reason = ('conversation_incomplete' if conversation['issues'] else
              'multimodal_original_not_acquired' if conversation['multimodal'] else None)
    return Receipt('derive', 'partial' if partial else 'ok', conversation, reason=reason)


def _share_error_reason(html):
    """Refine only a parsed share error, without the legacy private default.

    These two messages are grounded in the existing source fixtures. Unknown
    errors, 'not found', negated deletion and rate/challenge text prove no cause.
    """
    try:
        root, _issues = _page_payload(html)
        return _error_reason(root) or 'unavailable'
    except Exception:
        pass
    return 'unavailable'


def _canonical(url):
    try:
        if not isinstance(url, str) or not url or len(url) > 4096:
            raise ValueError
        if any(ord(c) < 32 or c.isspace() for c in unquote(url)):
            raise ValueError
        # Initial share tracking queries/fragments are stripped; never echoed.
        parsed = safe_url(url.split('#', 1)[0], ephemeral=True)
        if (parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS
                or parsed.port not in (None, 443) or not SHARE_PATH.fullmatch(parsed.path)):
            raise ValueError
        return 'https://chatgpt.com' + parsed.path.rstrip('/')
    except (TypeError, ValueError, UnicodeError):
        raise ChatGPTProviderError('invalid_url') from None


class _PageTransport:
    """Allowlist/status observer around the host transport, inside SecureFetcher.

    SecureFetcher performs ALL resolution, every-hop DNS checks, pinning, redirect
    limits, byte limits and staging. This wrapper neither follows redirects nor
    opens a separate network path; it adds ChatGPT page semantics.
    """
    def __init__(self, transport):
        self.transport = transport
        self.reason = None
        self.final_url = None

    def open_with_deadline(self,url,addresses,*,deadline):
        return self.open(url,addresses,deadline=deadline)
    def open(self, url, addresses, *, deadline=None):
        try:
            _canonical(url)
        except ChatGPTProviderError:
            parsed = urlsplit(url)
            self.reason = ('private' if parsed.hostname in ALLOWED_HOSTS
                           and parsed.path.startswith(('/auth/', '/login'))
                           else 'unsafe_resolution')
            raise FetchError('page_target_refused') from None
        response = open_transport(self.transport,url,addresses,deadline)
        self.reason = {401: 'private', 403: 'access_denied', 404: 'deleted',
                       410: 'deleted', 429: 'rate_limited'}.get(response.status)
        if response.status == 200:
            try:
                mime = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
                if mime and mime not in ('text/html', 'application/xhtml+xml'):
                    self.reason = 'unsupported_page'
                    raise FetchError('page_mime_refused')
            except Exception:
                response.close()
                raise
            self.final_url = url
        return response


def _read_page(fetcher, stage):
    """Read verified private staging with bounded reads and identity rechecks."""
    fetcher.verify(stage)
    root_fd = fetcher._root_fd()
    fd = None
    try:
        fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or fingerprint(info) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        chunks = []
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_PAGE_BYTES - size + 1))
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_PAGE_BYTES:
                raise FetchError('size_limit')
            chunks.append(chunk)
            digest.update(chunk)
        if (size != stage.bytes or digest.hexdigest() != stage.sha256
                or fingerprint(os.fstat(fd)) != stage.fingerprint):
            raise FetchError('staged_file_changed')
        return b''.join(chunks).decode('utf-8', 'strict')
    finally:
        if fd is not None:
            os.close(fd)
        os.close(root_fd)


def _title(value):
    title = ' '.join(value.split()) if isinstance(value, str) else ''
    # A conversation title may itself contain a signed URL. Do not put it in
    # resolution metadata; only original page bytes carry provider content.
    for url in re.findall(r'https?://[^\s<>"\']+', title):
        try:
            safe_url(url)
        except ValueError:
            return None
    if any(ord(c) < 32 for c in title):
        return None
    return title[:4096].rstrip() or None


class _OriginalEnvelope(HTMLParser):
    """Conservative complete HTML envelope and explicit canonical-link evidence.

    The shared payload parser does not check either. A router's internal
    sharedConversationId is not assumed to be the URL share ID. Missing identity
    evidence refuses adoption; this is not a claim about current live markup.
    """
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.html = self.head = self.body = self.script = False
        self.head_closed = self.body_closed = self.closed = self.bad = False
        self.canonicals = []
        self.bad_identity = False

    def handle_starttag(self, tag, attrs):
        if self.closed:
            self.bad = True
        if tag == 'html':
            if self.html: self.bad = True
            self.html = True
        elif tag == 'head':
            if not self.html or self.head or self.head_closed or self.body: self.bad = True
            self.head = True
        elif tag == 'body':
            if not self.html or not self.head_closed or self.body or self.body_closed: self.bad = True
            self.body = True
        elif tag == 'script':
            if not (self.head or self.body) or self.script: self.bad = True
            self.script = True
        elif tag == 'link':
            rels = [v for k, v in attrs if k == 'rel']
            if any('canonical' in (v or '').casefold().split() for v in rels):
                hrefs = [v for k, v in attrs if k == 'href']
                if not self.head or len(rels) != 1 or len(hrefs) != 1:
                    self.bad_identity = True
                self.canonicals.extend(hrefs)

    def handle_startendtag(self, tag, attrs):
        if tag in ('html', 'head', 'body', 'script'):
            self.bad = True
        else:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == 'script':
            if not self.script: self.bad = True
            self.script = False
        elif tag == 'head':
            if not self.head or self.script: self.bad = True
            self.head = False
            self.head_closed = True
        elif tag == 'body':
            if not self.body or self.script: self.bad = True
            self.body = False
            self.body_closed = True
        elif tag == 'html':
            if not self.html or self.head or self.body or not self.body_closed: self.bad = True
            self.closed = True

    def handle_data(self, data):
        if self.closed and data.strip(): self.bad = True


class ChatGPTProvider:
    def __init__(self, *, fetcher=None, locators=None, clock=None):
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock

    def can_handle(self, url):
        try:
            _canonical(url)
            return True
        except ChatGPTProviderError:
            return False

    def validate_original(self, resolution: LinkResolution, candidate: Candidate,
                          stage: VerifiedStage) -> None:
        """Read only the actual verified original; no refetch or stage cleanup.

        Semantic retention requires the constructor-bound host SecureFetcher.
        Context-only resolution remains supported, but cannot silently supply a
        different staging root to this context-free host API.
        """
        try:
            if (type(resolution) is not LinkResolution or type(candidate) is not Candidate
                    or type(stage) is not VerifiedStage or not isinstance(self.fetcher, SecureFetcher)):
                raise ProviderResolutionError('unavailable')
            resolution.validate()
            candidate.validate()
            canonical = _canonical(resolution.canonical_url)
            source_id = canonical.rsplit('/', 1)[1]
            if (resolution.source != 'chatgpt' or resolution.source_id != source_id
                    or resolution.canonical_url != canonical or resolution.kind != 'conversation'
                    or candidate not in resolution.candidates or candidate.candidate_id != 'original_page'
                    or candidate.kind != 'conversation' or candidate.mime != 'text/html'
                    or candidate.original_name != source_id + '.html'):
                raise ProviderResolutionError('unavailable')
            html = _read_page(self.fetcher, stage)
            envelope = _OriginalEnvelope()
            envelope.feed(html)
            envelope.close()
            if (envelope.bad or not envelope.closed or not envelope.head_closed
                    or not envelope.body_closed or envelope.script):
                raise ProviderResolutionError('unsupported')
            identities = set(envelope.canonicals)
            if envelope.bad_identity or len(identities) != 1:
                raise ProviderResolutionError('unavailable')
            identity = next(iter(identities))
            parsed = safe_url(identity)
            if parsed.query or _canonical(identity) != canonical:
                raise ProviderResolutionError('unavailable')
            # The shared pure parser verifies turbo-stream and historical data,
            # and refuses incomplete message graphs at the original boundary.
            conversation = parse_share_html(html)
            if conversation['issues']:
                raise ProviderResolutionError('unsupported')
        except ProviderResolutionError:
            raise
        except ShareError as exc:
            reason = ('unsupported' if exc.reason == 'unsupported_page'
                      else _share_error_reason(html) if exc.reason in ('private', 'deleted')
                      else 'unavailable')
            raise ProviderResolutionError(reason) from None
        except Exception:
            raise ProviderResolutionError('unavailable') from None
        return None

    def resolve(self, url, host_ctx):
        canonical = _canonical(url)
        if not isinstance(host_ctx, Mapping):
            raise ChatGPTProviderError('host_dependencies_required')
        fetcher = self.fetcher if self.fetcher is not None else host_ctx.get('fetcher')
        locators = self.locators if self.locators is not None else host_ctx.get('locators')
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ChatGPTProviderError('host_dependencies_required')
        clock = self.clock if self.clock is not None else host_ctx.get('clock', fetcher.clock)
        if not callable(clock):
            raise ChatGPTProviderError('host_dependencies_required')
        stage = None
        page_fetcher = None
        guard = _PageTransport(fetcher.transport)
        try:
            start = clock()
            deadline = start + timedelta(seconds=LINK_TTL_SECONDS)
            provider_end = host_ctx.get('provider_expires_at')
            if provider_end is not None:
                try:
                    provider_end = instant(provider_end)
                except (TypeError, ValueError):
                    raise ChatGPTProviderError('provider_expired') from None
                deadline = min(deadline, provider_end)
            if deadline <= start:
                raise ChatGPTProviderError('provider_expired')
            # Same actual SecureFetcher and host DNS/transport, only tighter page
            # limits. Never mutate host dependencies or their shared transport.
            page_fetcher = SecureFetcher(
                fetcher.root, resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None), transport=guard, clock=clock,
                max_bytes=min(fetcher.max_bytes, MAX_PAGE_BYTES),
                max_redirects=min(fetcher.max_redirects, 3),
                deadline=fetcher.deadline,
            )
            page_fetcher.cancel_event = getattr(fetcher, 'cancel_event', None)
            if page_fetcher.root_identity != fetcher.root_identity:
                raise FetchError('staging_changed')
            inspection = Candidate('inspect_page', 'conversation', 'text/html', None,
                                   'locator:inspection', deadline.isoformat())
            stage = page_fetcher.fetch(inspection, canonical)
            html = _read_page(page_fetcher, stage)
            conversation = parse_share_html(html)
            if conversation['issues']:
                raise ProviderResolutionError('unsupported')
            resolved = clock()
            if resolved >= deadline:
                raise ChatGPTProviderError('provider_expired')
            final_url = guard.final_url
            canonical = _canonical(final_url)
            source_id = canonical.rsplit('/', 1)[1]
            snapshot_end = resolved + timedelta(seconds=SHARE_TTL_SECONDS)
            if provider_end is not None:
                snapshot_end = min(snapshot_end, provider_end)
            candidate = Candidate('original_page', 'conversation', 'text/html',
                                  source_id + '.html', locators.issue(final_url, deadline.isoformat()),
                                  deadline.isoformat())
            if host_ctx.get('capture_original') is True:
                fetcher.bind_capture(candidate, final_url, stage)
            else:
                page_fetcher.discard(stage)
            stage = None  # exact capture ownership has moved to the host
            return LinkResolution('chatgpt', source_id, canonical, 'conversation',
                                  _title(conversation['title']), None, None, 'public',
                                  resolved.isoformat(), snapshot_end.isoformat(), (candidate,))
        except ProviderResolutionError:
            raise
        except ChatGPTProviderError:
            raise
        except ShareError as exc:
            if exc.reason == 'unsupported_page':
                raise ProviderResolutionError('unsupported') from None
            if exc.reason in ('private', 'deleted'):
                raise ProviderResolutionError(_share_error_reason(html)) from None
            raise ChatGPTProviderError(exc.reason) from None
        except FetchError as exc:
            http_error = _typed_http_error(exc)
            if http_error is not None:
                raise http_error from None
            reason = guard.reason
            if reason is None:
                code = str(exc)
                if code == 'candidate_expired':
                    reason = 'provider_expired'
                elif code in ('size_limit', 'length_invalid', 'length_mismatch', 'encoding_unsupported'):
                    reason = 'unsupported_page'
                elif code.startswith(('unsafe_', 'redirect_', 'staging_', 'staged_')):
                    reason = 'unsafe_resolution'
                else:
                    reason = 'network_error'
            raise ChatGPTProviderError(reason) from None
        except (UnicodeError, TypeError, KeyError, AttributeError, RecursionError):
            raise ChatGPTProviderError('unsupported_page') from None
        except Exception:
            raise ChatGPTProviderError('network_error') from None
        finally:
            if stage is not None:
                try:
                    page_fetcher.discard(stage)
                except ProviderResolutionError:
                    raise
                except Exception as exc:
                    http_error = _typed_http_error(exc)
                    if http_error is not None:
                        raise http_error from None
                    # Refuse deletion of a changed/unverifiable stage; no scan/GC
                    # of staging owned by another operation. Host must reconcile.
                    raise ChatGPTProviderError('unsafe_resolution') from None
