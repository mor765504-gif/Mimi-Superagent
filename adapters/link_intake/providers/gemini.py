"""Anonymous Gemini public-share original HTML, when native turns are present.

Grounding: Google Help 13743730 (public snapshots and g.co/gemini/share URLs),
Aiuanyu's Gemini to Markdown v0.9 (MIT), source selector observations at
https://greasyfork.org/en/scripts/560007-gemini-to-markdown/code (2026-10-08).
Independent stdlib parser, no copied extractor code. That author observes rendered
DOM; anonymous initial GET availability is NOT established. Script-only shells
are unavailable. Never evaluate JS, use internal RPC/Bard API, sign in, mine tokens,
or fetch embedded Canvas/media. One original HTML candidate is partial coverage,
not a complete transcript or artifact bundle. Fixtures document the exact limits.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import os
import re
import stat
from urllib.parse import parse_qsl

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, fingerprint
from ..locators import EphemeralLocators

_VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                   'link', 'meta', 'param', 'source', 'track', 'wbr'))
_INERT = frozenset(('script', 'style', 'template', 'noscript'))
_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')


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


class _Node:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def has_class(self, value):
        return value in self.attrs.get('class', '').split()

    def inert(self):
        return (self.tag in _INERT or 'hidden' in self.attrs
                or self.attrs.get('aria-hidden', '').lower() == 'true')


class _ShareHTML(HTMLParser):
    """Bounded structural parse; no JS/URL fetch or platform error guessing."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node('root')
        self.stack = [self.root]
        self.nodes = 0
        self.document = False

    def handle_starttag(self, tag, attrs):
        if len(self.stack) == 1:
            if tag != 'html' or self.document:
                raise ProviderResolutionError('unavailable')
            self.document = True
        elif tag == 'html':
            raise ProviderResolutionError('unavailable')
        self.nodes += 1
        if self.nodes > 50000 or len(self.stack) >= 128:
            raise ProviderResolutionError('unavailable')
        # Ambiguous duplicate attributes must not decide identity/structure.
        if len({key for key, _ in attrs}) != len(attrs):
            raise ProviderResolutionError('unavailable')
        node = _Node(tag, [(key, value or '') for key, value in attrs])
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if len(self.stack) == 1 or self.stack[-1].tag != tag:
            raise ProviderResolutionError('unavailable')
        self.stack.pop()

    def handle_data(self, data):
        # HTMLParser.close() can turn unfinished trailing markup into text.
        # It cannot silently belong to an already closed native document.
        if len(self.stack) == 1 and data.strip():
            raise ProviderResolutionError('unavailable')
        self.stack[-1].children.append(data)


def _elements(node, *, skip_tags=frozenset()):
    pending = list(reversed(node.children))
    while pending:
        child = pending.pop()
        if isinstance(child, _Node) and not child.inert() and child.tag not in skip_tags:
            yield child
            pending.extend(reversed(child.children))


def _text(node):
    parts = []
    pending = list(reversed(node.children))
    while pending:
        child = pending.pop()
        if isinstance(child, str):
            parts.append(child)
        elif not child.inert():
            pending.extend(reversed(child.children))
    return ' '.join(' '.join(parts).split())


def parse_share_page(body, share_id):
    """Validate observed native share DOM; return optional title, never content JSON.

    Only .chat-history share-turn-viewer with nonempty user-query and native
    model-response-text/message-content are supported. Generic metadata, bootstrap
    scripts, shell/login/deletion prose and arbitrary codes cannot prove content,
    access, or a provider-specific failure category.
    """
    try:
        if not isinstance(body, bytes) or len(body) > 4 * 1024 * 1024:
            raise ProviderResolutionError('unavailable')
        text = body.decode('utf-8-sig')
        if not text.lstrip().lower().startswith(('<!doctype html', '<html')) or '\x00' in text:
            raise ProviderResolutionError('unavailable')
        parser = _ShareHTML()
        parser.feed(text)
        # close() can silently discard a buffered unfinished tag/comment tail.
        if parser.rawdata:
            raise ProviderResolutionError('unavailable')
        parser.close()
        if len(parser.stack) != 1 or not parser.document:
            raise ProviderResolutionError('unavailable')
        nodes = list(_elements(parser.root))
        for node in nodes:
            is_canonical = node.tag == 'link' and 'canonical' in node.attrs.get('rel', '').split()
            is_og_url = node.tag == 'meta' and node.attrs.get('property') == 'og:url'
            if is_canonical or is_og_url:
                identity = _share_url(node.attrs.get('href' if is_canonical else 'content'))
                if identity is None or identity[0] != share_id:
                    raise ProviderResolutionError('unavailable')
        turns = [turn for history in nodes if history.has_class('chat-history')
                 for turn in _elements(history) if turn.tag == 'share-turn-viewer']
        if not turns:
            raise ProviderResolutionError('unavailable')
        for turn in turns:
            children = list(_elements(turn))
            if any(node.tag == 'share-turn-viewer' for node in children):
                raise ProviderResolutionError('unavailable')
            has_user = any(node.tag == 'user-query' and _text(node) for node in children)
            has_model = any((node.has_class('model-response-text') or node.has_class('message-content'))
                            and _text(node) for node in _elements(turn, skip_tags={'user-query'}))
            if not (has_user and has_model):
                raise ProviderResolutionError('unavailable')
        titles = [_text(strong) for heading in nodes if heading.tag == 'h1'
                  for strong in _elements(heading) if strong.tag == 'strong']
        title = titles[0] if len(titles) == 1 else None
        # Optional metadata cannot invalidate available original conversation bytes.
        if title and (len(title) > 4096 or any(ord(c) < 32 for c in title)):
            title = None
        return title or None
    except ProviderResolutionError:
        raise
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise ProviderResolutionError('unavailable') from None


class GeminiProvider:
    """Host composition: GeminiProvider(fetcher, locators, clock=host_clock).

    Same SecureFetcher policy fetches page bytes here and original bytes via
    LinkIntakeService. Host supplies dependencies, not model owner/credentials.
    No default unconfigured/fixture path. Native error categories remain unknown
    unless actually observed as FetchError HTTP metadata; do not wrap that error.
    """
    def __init__(self, fetcher, locators, *, clock=None, link_ttl_seconds=LINK_TTL_SECONDS,
                 max_page_bytes=4 * 1024 * 1024):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('gemini_host_dependencies_required')
        if type(link_ttl_seconds) is not int or not 0 < link_ttl_seconds <= LINK_TTL_SECONDS:
            raise ValueError('gemini_link_ttl_invalid')
        if type(max_page_bytes) is not int or not 0 < max_page_bytes <= 4 * 1024 * 1024:
            raise ValueError('gemini_page_limit_invalid')
        if clock is not None and not callable(clock):
            raise ValueError('gemini_clock_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.link_ttl_seconds = link_ttl_seconds
        self.max_page_bytes = max_page_bytes

    def can_handle(self, url):
        return _share_url(url) is not None

    def validate_original(self, resolution, candidate, stage) -> None:
        """Read actual final staging with the existing bounded native parser.

        The host owns candidate membership, representation, integrity, authority
        and cleanup. This method does no fetch, credential operation or stage
        write/deletion. Successful parsing proves supported native content and
        identity here, not equality to inspection bytes or full conversation.
        """
        identity = _share_url(resolution.canonical_url)
        if (resolution.source != 'gemini' or identity is None
                or resolution.source_id != identity[0]
                or resolution.canonical_url != identity[1]
                or candidate.mime != 'text/html'):
            raise ProviderResolutionError('unavailable')
        parse_share_page(self._read_page(stage), resolution.source_id)
        return None

    def _read_page(self, stage):
        self.fetcher.verify(stage)
        if stage.bytes > self.max_page_bytes:
            raise ProviderResolutionError('unavailable')
        root_fd = os.open(self.fetcher.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fd = None
        try:
            fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or fingerprint(info) != stage.fingerprint:
                raise FetchError('staged_file_changed')
            with os.fdopen(fd, 'rb') as stream:
                fd = None
                body = stream.read(self.max_page_bytes + 1)
                if len(body) != stage.bytes or fingerprint(os.fstat(stream.fileno())) != stage.fingerprint:
                    raise FetchError('staged_file_changed')
            self.fetcher.verify(stage)
            return body
        finally:
            if fd is not None:
                os.close(fd)
            os.close(root_fd)

    def resolve(self, url, host_ctx: Mapping):
        identity = _share_url(url)
        if identity is None:
            raise ProviderResolutionError('unsupported')
        share_id, canonical, page_url = identity
        now = self.clock()
        link_end = (now + timedelta(seconds=self.link_ttl_seconds)).isoformat()
        # Fetch-only descriptor, never returned/issued before page validation.
        page_candidate = Candidate('gemini_page', 'web', 'text/html', None,
                                   'locator:gemini-page', link_end)
        stage = self.fetcher.fetch(page_candidate, page_url)
        try:
            title = parse_share_page(self._read_page(stage), share_id)
        finally:
            self.fetcher.discard(stage)
        # Issue the original page locator only after known native content exists.
        if self.clock() >= now + timedelta(seconds=self.link_ttl_seconds):
            raise ProviderResolutionError('unavailable')
        candidate = Candidate('original_html', 'conversation', 'text/html',
                              'gemini-' + share_id + '.html',
                              self.locators.issue(page_url, link_end), link_end)
        return LinkResolution('gemini', share_id, canonical, 'conversation', title,
                              None, None, 'public', now.isoformat(),
                              (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(),
                              (candidate,))
