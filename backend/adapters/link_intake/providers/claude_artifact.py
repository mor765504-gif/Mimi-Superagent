"""Inert source from published Claude Artifact Flight HTML, via SecureFetcher only.

This scope is independent of shared-conversation snapshots. Neither renderer
iframes nor source resource references are fetched or executed.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
from html import escape
from html.parser import HTMLParser
import json
import re
import string

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher
from ..locators import EphemeralLocators
from .claude import ClaudeProvider

_MAX_BYTES = 4 * 1024 * 1024
_MAX_RECORDS = 16384
_UUID = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
_PATH = re.compile(r'/public/artifacts/(' + _UUID + r')(/embed)?\Z')
_PUSH = re.compile(r'\s*self\.__next_f\.push\((.*)\)\s*;?\s*\Z', re.S)
_REFERENCE = re.compile(r'\$([0-9a-f]{1,16})\Z')
_LANGUAGES = {'application/vnd.ant.react': 'jsx', 'text/html': 'html',
              'application/javascript': 'javascript', 'text/css': 'css',
              'text/markdown': 'markdown', 'image/svg+xml': 'xml'}
_SCRIPT_TYPES = frozenset(('application/ecmascript', 'application/javascript',
    'application/x-ecmascript', 'application/x-javascript', 'text/ecmascript',
    'text/javascript', 'text/javascript1.0', 'text/javascript1.1', 'text/javascript1.2',
    'text/javascript1.3', 'text/javascript1.4', 'text/javascript1.5', 'text/jscript',
    'text/livescript', 'text/x-ecmascript', 'text/x-javascript'))


def _identity(url):
    try:
        parsed = safe_url(url)
        match = _PATH.fullmatch(parsed.path)
        if (parsed.scheme != 'https' or parsed.port not in (None, 443)
                or parsed.query or match is None
                or (parsed.hostname, bool(match[2])) not in
                   (('claude.ai', False), ('claude.site', True))):
            return None
        sid = match[1].lower()
        return sid, 'https://claude.ai/public/artifacts/' + sid
    except (ValueError, TypeError):
        return None


def _embed_url(sid):
    return 'https://claude.site/public/artifacts/' + sid + '/embed'


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('non_json_constant')


def _json(raw):
    # Bound nesting before json.loads; strings/escapes do not count as structure.
    depth = 0
    quoted = escaped = False
    for char in raw:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > 64:
                raise ValueError('json_depth')
        elif char in ']}':
            depth -= 1
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)


class _FlightHTML(HTMLParser):
    # In a scripting-enabled page these bodies cannot contain executable child
    # scripts or real template end tags. Also cover older HTMLParser versions.
    CDATA_CONTENT_ELEMENTS = ('script', 'style', 'textarea', 'title', 'xmp',
                              'iframe', 'noembed', 'noframes', 'noscript')

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.script = False
        self.eligible = False
        self.template_depth = 0
        self.parts = []
        self.chunks = []
        self.total = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'template':
            self.template_depth += 1
        if tag == 'script':
            if self.script:
                raise ValueError('nested_script')
            self.script = True
            # HTML keeps the first occurrence of a duplicate attribute.
            attributes = {}
            for name, value in attrs:
                attributes.setdefault(name, value)
            script_type = (attributes.get('type') or '').strip(' \t\r\n\f').lower()
            if 'type' not in attributes and attributes.get('language'):
                script_type = 'text/' + attributes['language'].lower()
            self.eligible = (self.template_depth == 0 and 'src' not in attributes
                and (script_type == 'module' or 'nomodule' not in attributes)
                and (script_type in ('', 'module') or script_type in _SCRIPT_TYPES))
            self.parts = []

    def handle_startendtag(self, tag, attrs):
        # The slash does not close non-void HTML template/script elements.
        self.handle_starttag(tag, attrs)
        if tag in self.CDATA_CONTENT_ELEMENTS:
            self.set_cdata_mode(tag)

    def handle_data(self, data):
        if self.script and self.eligible:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'template':
            self.template_depth = max(0, self.template_depth - 1)
        if tag != 'script' or not self.script:
            return
        self.script = False
        if not self.eligible:
            return
        self.eligible = False
        body = ''.join(self.parts)
        match = _PUSH.fullmatch(body)
        if match is None:
            return
        frame = _json(match[1])
        if isinstance(frame, list) and len(frame) == 1 and type(frame[0]) is int and frame[0] == 0:
            return
        if (not isinstance(frame, list) or len(frame) != 2
                or type(frame[0]) is not int or frame[0] != 1
                or not isinstance(frame[1], str)):
            raise ValueError('flight_channel_unmapped')
        chunk = frame[1].encode('utf-8')
        self.total += len(chunk)
        if self.total > _MAX_BYTES or len(self.chunks) >= _MAX_RECORDS:
            raise ValueError('flight_limit')
        self.chunks.append(chunk)


def _records(stream):
    """Flight T lengths count UTF-8 bytes, not Python characters or lines."""
    records, text_ids = {}, set()
    position = count = 0
    while position < len(stream):
        count += 1
        if count > _MAX_RECORDS:
            raise ValueError('record_limit')
        match = re.match(rb'([0-9a-f]{0,16}):', stream[position:position+18])
        if match is None:
            raise ValueError('record_header')
        key = match[1].decode('ascii')
        position += match.end()
        control = False
        if stream[position:position+1] == b'T':
            header = re.match(rb'T([0-9a-f]{1,8}),', stream[position:position+10])
            if header is None:
                raise ValueError('text_header')
            size = int(header[1], 16)
            position += header.end()
            if size > _MAX_BYTES or position + size > len(stream):
                raise ValueError('text_length')
            value = stream[position:position+size].decode('utf-8')
            text_ids.add(key)
            position += size
            if stream[position:position+1] == b'\n':
                position += 1
        else:
            end = stream.find(b'\n', position)
            if end < 0:
                raise ValueError('record_truncated')
            line = stream[position:end].decode('utf-8')
            position = end + 1
            tag = re.match(r'[A-Z]+', line)
            if tag:
                name = tag[0]
                if name == 'HL':
                    _json(line[2:])
                    control = True
                elif name in ('X', 'C') and line == name:
                    control = True
                elif name == 'I':
                    value = _json(line[1:])
                else:
                    raise ValueError('flight_tag_unmapped')
            else:
                value = _json(line)
        if not control:
            if not key or key in records:
                raise ValueError('duplicate_or_anonymous_data_id')
            records[key] = value
    return records, text_ids


def _props(records):
    found = []
    pending = list(records.values())
    visited = 0
    while pending:
        node = pending.pop()
        visited += 1
        if visited > 100000:
            raise ValueError('structure_limit')
        if isinstance(node, list):
            if (len(node) == 4 and node[0] == '$' and isinstance(node[3], dict)
                    and 'artifactId' in node[3] and 'artifact' in node[3]):
                found.append(node[3])
            pending.extend(node)
        elif isinstance(node, dict):
            pending.extend(node.values())
    if len(found) != 1:
        raise ValueError('artifact_props_ambiguous_or_missing')
    return found[0]


def parse_published_artifact(raw, artifact_id, final_url):
    try:
        identity = _identity(final_url)
        if (type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES
                or not isinstance(artifact_id, str) or re.fullmatch(_UUID, artifact_id) is None
                or identity is None or identity[0] != artifact_id.lower()
                or safe_url(final_url).hostname != 'claude.site'):
            raise ValueError('artifact_identity')
        parser = _FlightHTML()
        parser.feed(raw.decode('utf-8'))
        parser.close()
        if parser.script or not parser.chunks:
            raise ValueError('flight_missing_or_truncated')
        records, text_ids = _records(b''.join(parser.chunks))
        props = _props(records)
        if props['artifactId'] != artifact_id.lower() or not isinstance(props['artifact'], dict):
            raise ValueError('artifact_props_identity')
        artifact = props['artifact']
        content = artifact.get('content')
        seen = set()
        while isinstance(content, str) and content.startswith('$'):
            # Flight escapes a literal dollar with $$; other reference forms refuse.
            if content.startswith('$$'):
                content = content[1:]
                break
            ref = _REFERENCE.fullmatch(content)
            if ref is None or ref[1] in seen or ref[1] not in records or len(seen) >= 64:
                raise ValueError('source_reference')
            seen.add(ref[1])
            content = records[ref[1]]
            if ref[1] in text_ids:
                break  # Length-prefixed text is literal source, even if it starts with $.
        if not isinstance(content, str) or not content.strip():
            raise ValueError('source_missing')
        mime = artifact.get('type')
        if not isinstance(mime, str) or re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+', mime) is None:
            raise ValueError('artifact_type')
        title = artifact.get('title')
        if (not isinstance(title, str) or not title.strip() or len(title) > 4096
                or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in title)):
            title = None
        else:
            title = title.strip()
        source = content.encode('utf-8')
        return {'id': identity[0], 'title': title, 'mime': mime, 'content': content,
                'source_bytes': len(source), 'source_sha256': hashlib.sha256(source).hexdigest(),
                'source_snapshot_sha256': hashlib.sha256(raw).hexdigest(),
                'rendered': False, 'external_resources': 'unknown'}
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderResolutionError('unavailable') from None


def to_markdown(artifact):
    content = artifact['content']
    fence = '`' * max(3, 1 + max((len(m[0]) for m in re.finditer(r'`+', content)), default=0))
    title = artifact['title'] or 'Claude published Artifact'
    # Escape only the Markdown view. Canonical title and inert source stay exact.
    heading = ''.join(escape(c, quote=False) if c in '&<>' else
                      '\\' + c if c in string.punctuation else c for c in title)
    return ('# ' + heading + '\n\n'
            'Scope: public_published_artifact; rendered: false; external resources: unknown\n\n'
            + fence + _LANGUAGES.get(artifact['mime'], '') + '\n' + content + '\n' + fence + '\n')


def original_completeness(raw, artifact_id, final_url):
    parsed = parse_published_artifact(raw, artifact_id, final_url)
    return {'requested_scope': 'public_published_artifact',
            'required': ['text', 'media', 'attachments'],
            'source_snapshot_sha256': parsed['source_snapshot_sha256'],
            'text': {'status': 'complete', 'expected': 1, 'observed': 1},
            'media': {'status': 'unknown', 'expected': None, 'observed': 0},
            'attachments': {'status': 'unknown', 'expected': None, 'observed': 0},
            'missing_reasons': ['artifact_not_rendered', 'artifact_external_resources_unverified']}


class ClaudePublishedArtifactProvider:
    # Reuse only the existing bounded, no-follow, hash/fingerprint-checked reader.
    _read_page = ClaudeProvider._read_page

    def __init__(self, fetcher, locators, *, clock=None, max_page_bytes=_MAX_BYTES,
                 link_ttl_seconds=LINK_TTL_SECONDS):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('claude_artifact_host_dependencies_required')
        if (type(max_page_bytes) is not int or not 0 < max_page_bytes <= _MAX_BYTES
                or type(link_ttl_seconds) is not int or not 0 < link_ttl_seconds <= LINK_TTL_SECONDS
                or (clock is not None and not callable(clock))):
            raise ValueError('claude_artifact_bounds_invalid')
        self.fetcher, self.locators = fetcher, locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_page_bytes, self.link_ttl_seconds = max_page_bytes, link_ttl_seconds

    def can_handle(self, url):
        return _identity(url) is not None

    def validate_original(self, resolution, candidate, stage):
        identity = _identity(resolution.canonical_url)
        if (resolution.source != 'claude_artifact' or resolution.kind != 'document'
                or resolution.access != 'public' or identity is None
                or resolution.canonical_url != identity[1] or resolution.source_id != identity[0]
                or candidate not in resolution.candidates or candidate.kind != 'document'
                or candidate.candidate_id != 'original_html' or candidate.mime != 'text/html'):
            raise ProviderResolutionError('unavailable')
        self.fetcher.verify_representation(stage, candidate.mime)
        parse_published_artifact(self._read_page(stage), identity[0], stage.effective_url)

    def describe_candidates(self, resolution):
        return {c.candidate_id: {'asset_id': 'original-published-artifact', 'role': 'evidence', 'priority': 100}
                for c in resolution.candidates}

    def describe_original(self, resolution, candidate, stage):
        self.validate_original(resolution, candidate, stage)
        return original_completeness(self._read_page(stage), resolution.source_id, stage.effective_url)

    def resolve(self, url, host_ctx: Mapping):
        identity = _identity(url)
        if identity is None:
            raise ProviderResolutionError('unsupported')
        sid, canonical = identity
        now = self.clock()
        end = now + timedelta(seconds=self.link_ttl_seconds)
        target = _embed_url(sid)
        inspection = Candidate('claude_artifact_inspection', 'document', 'text/html', None,
                               'locator:claude-artifact-inspection', end.isoformat())
        stage = self.fetcher.fetch(inspection, target, allowed_hosts=frozenset(('claude.site',)))
        transferred = False
        try:
            self.fetcher.verify_representation(stage, 'text/html')
            parsed = parse_published_artifact(self._read_page(stage), sid, stage.effective_url)
            if self.clock() >= end:
                raise ProviderResolutionError('unavailable')
            candidate = Candidate('original_html', 'document', 'text/html',
                                  'claude-artifact-' + sid + '.html',
                                  self.locators.issue(target, end.isoformat()), end.isoformat())
            resolution = LinkResolution('claude_artifact', sid, canonical, 'document', parsed['title'],
                                        None, None, 'public', now.isoformat(),
                                        (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), (candidate,))
            if host_ctx.get('capture_original') is True:
                self.fetcher.bind_capture(candidate, target, stage)
                transferred = True
            return resolution
        finally:
            if not transferred:
                self.fetcher.discard(stage)
