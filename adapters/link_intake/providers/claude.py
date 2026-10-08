"""Conditional original-HTML support for Claude public share snapshots.

Only native HTML already containing documented user-message and
font-claude-response bodies is supported. No hydration, browser, private API,
auth/proxy fallback, attachment extraction or full-transcript guarantee.
Selector provenance and synthetic-vs-live limitations: tests/fixtures/claude/
PROVENANCE.md. Unknown payloads are unavailable, never guessed platform codes.

Host composition (all dependencies are trusted host objects):
    provider = ClaudeProvider(fetcher, locators, clock=clock)
    registry = ProviderRegistry({'claude': provider})
Use the same fetcher/locator vault in LinkIntakeService. The host should set a
small SecureFetcher.max_bytes for these HTML originals (e.g. 2 MiB). Inspection
also caps in-memory bytes independently; service re-fetches the original URL.
Class-declared validate_original reads that actual verified stage at fetch and
pre-adopt. It requires a matching page canonical and conversation bodies; it
does not promise inspected-byte equality or complete conversation coverage.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import os
import re

from ..contracts import Candidate, ContractError, LinkResolution, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, VerifiedStage, fingerprint, private_root
from ..locators import EphemeralLocators

_SHARE_PATH = re.compile(r'/share/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/?\Z')
_VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                   'link', 'meta', 'param', 'source', 'track', 'wbr'))
_INERT = frozenset(('head', 'script', 'style', 'template', 'noscript', 'iframe', 'object'))


def _identity(url):
    try:
        parsed = safe_url(url)
        match = _SHARE_PATH.fullmatch(parsed.path)
        if (parsed.scheme != 'https' or parsed.hostname != 'claude.ai'
                or parsed.port not in (None, 443) or parsed.query or match is None):
            return None
        source_id = match[1].lower()
        return source_id, 'https://claude.ai/share/' + source_id
    except (ContractError, ValueError, TypeError, AttributeError):
        return None


class _ConversationHTML(HTMLParser):
    """Recognize documented visible bodies; preserve original bytes elsewhere.

    Deliberately strict balanced HTML subset. Unknown/malformed markup fails
    closed. Script strings, templates, generic markdown and headers are not
    conversation turns. No arbitrary model payload schema is interpreted.
    """
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.turns = []
        self.header = []
        self.canonicals = []
        self.html = self.body = False
        self.bad = False
        self.nodes = 0

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 100000 or len(self.stack) >= 256:
            raise ProviderResolutionError('unavailable')
        attributes = dict(attrs)
        if len(attributes) != len(attrs):
            self.bad = True
        parent_inert = bool(self.stack and self.stack[-1][1])
        classes = (attributes.get('class') or '').split()
        hidden_style = re.search(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!important\s*)?(?:;|$)',
                                 attributes.get('style') or '', re.I)
        inert = (parent_inert or tag in _INERT or 'hidden' in attributes
                 or (attributes.get('aria-hidden') or '').lower() == 'true'
                 or 'sr-only' in classes or bool(hidden_style))
        in_body = any(frame[0] == 'body' for frame in self.stack)
        if tag == 'html':
            if self.html or self.stack:
                self.bad = True
            self.html = True
        if tag == 'body':
            if self.body or not self.html:
                self.bad = True
            self.body = True
        # Canonical identity is metadata, even though head text is inert.
        if tag == 'link' and 'canonical' in (attributes.get('rel') or '').lower().split():
            self.canonicals.append(attributes.get('href'))
        turn = self.stack[-1][2] if self.stack else None
        header = bool(self.stack and self.stack[-1][3])
        if not inert and in_body:
            role = ('user' if attributes.get('data-testid') == 'user-message' else
                    'assistant' if 'font-claude-response' in classes else None)
            if role is not None:
                if turn is not None:
                    self.bad = True
                self.turns.append((role, []))
                turn = self.turns[-1][1]
            if attributes.get('data-testid') == 'page-header':
                header = True
            if tag in ('br', 'p', 'h1', 'h2', 'div') and header:
                self.header.append('\n')
        if tag not in _VOID:
            self.stack.append((tag, inert, turn, header))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            self.bad = True
            return
        self.stack.pop()

    def handle_data(self, data):
        if not self.stack:
            # A balanced conversation cannot bless stray document-external text.
            # Pending incomplete markup is checked separately in finish().
            if data.strip():
                self.bad = True
            return
        if self.stack[-1][1]:
            return
        _, _, turn, header = self.stack[-1]
        if turn is not None:
            turn.append(data)
        if header:
            self.header.append(data)

    def finish(self, expected):
        # HTMLParser may silently discard an unfinished comment/tag on close;
        # unconsumed tokenizer bytes are not a supported complete HTML page.
        if self.rawdata.strip():
            self.bad = True
        self.close()
        roles = {role for role, text in self.turns if ''.join(text).strip()}
        if (self.bad or self.stack or not self.html or not self.body
                or roles != {'user', 'assistant'}
                or any(_identity(url) != expected for url in self.canonicals)):
            raise ProviderResolutionError('unavailable')
        # Header's first nonempty line only; document.title is generally Claude.
        for line in ''.join(self.header).splitlines():
            title = ' '.join(line.split())
            if title:
                return title if len(title) <= 4096 and all(ord(c) >= 32 for c in title) else None
        return None


class ClaudeProvider:
    def __init__(self, fetcher, locators, *, clock=None, max_page_bytes=2*1024*1024,
                 link_ttl_seconds=60*60):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('claude_trusted_host_dependencies_required')
        if (type(max_page_bytes) is not int or not 1 <= max_page_bytes <= 2*1024*1024
                or type(link_ttl_seconds) is not int or not 1 <= link_ttl_seconds <= 60*60):
            raise ValueError('claude_bounds_invalid')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_page_bytes = max_page_bytes
        self.link_ttl_seconds = link_ttl_seconds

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
            if fingerprint(os.fstat(fd)) != stage.fingerprint:
                raise FetchError('staged_file_changed')
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, min(65536, self.max_page_bytes-total+1))
                if not chunk:
                    break
                total += len(chunk)
                if total > self.max_page_bytes:
                    raise ProviderResolutionError('unavailable')
                chunks.append(chunk)
            page = b''.join(chunks)
            if (total != stage.bytes or hashlib.sha256(page).hexdigest() != stage.sha256
                    or fingerprint(os.fstat(fd)) != stage.fingerprint):
                raise FetchError('staged_file_changed')
            return page
        finally:
            if fd is not None:
                os.close(fd)
            os.close(root_fd)

    def _parse_page(self, stage, identity, *, require_canonical=False):
        page = self._read_page(stage)
        prefix = page.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
        if not prefix.startswith((b'<!doctype html', b'<html')):
            raise ProviderResolutionError('unavailable')
        parser = _ConversationHTML()
        parser.feed(page.decode('utf-8-sig', errors='strict'))
        title = parser.finish(identity)
        # A later original must carry actual page identity evidence as well as
        # content. Missing identity is unknown, never a metadata-only success.
        if require_canonical and not parser.canonicals:
            raise ProviderResolutionError('unavailable')
        return title

    def validate_original(self, resolution: LinkResolution, candidate: Candidate,
                          stage: VerifiedStage) -> None:
        """Read-only semantic validation of actual host-verified original bytes.

        Host owns cleanup/current authority, descriptor integrity and Core RPC.
        No network, resolve retry, locator operation, writes or permission claim.
        Unknown state/identity/markup yields exact finite unavailable only.
        """
        try:
            if (type(resolution) is not LinkResolution or type(candidate) is not Candidate
                    or type(stage) is not VerifiedStage):
                raise ProviderResolutionError('unavailable')
            resolution.validate()
            candidate.validate()
            identity = _identity(resolution.canonical_url)
            if (resolution.source != 'claude' or identity is None
                    or resolution.source_id != identity[0]
                    or resolution.canonical_url != identity[1]
                    or resolution.kind != 'conversation' or resolution.access != 'public'
                    or candidate not in resolution.candidates
                    or candidate.candidate_id != 'original-html'
                    or candidate.kind != 'conversation' or candidate.mime != 'text/html'):
                raise ProviderResolutionError('unavailable')
            self._parse_page(stage, identity, require_canonical=True)
        except Exception:
            # No platform payload categories are established for these unknown
            # states. Do not attach body/URL/error text or fabricate HTTP status.
            pass
        else:
            return None
        raise ProviderResolutionError('unavailable')

    def resolve(self, url, host_ctx: Mapping):
        identity = _identity(url)
        if identity is None:
            raise ProviderResolutionError('unsupported')
        # host_ctx is deliberately not a model owner/credential/config channel.
        start = self.clock()
        expires = (start + timedelta(seconds=self.link_ttl_seconds)).isoformat()
        probe = Candidate('inspection', 'conversation', 'text/html', None,
                          'locator:claude-inspection', expires)
        stage = None
        try:
            # All per-hop DNS, pinned transport, redirects and byte limits remain
            # owned by the supplied SecureFetcher. No separate HTTP client here.
            stage = self.fetcher.fetch(probe, identity[1])
            title = self._parse_page(stage, identity)
            if self.clock() >= start + timedelta(seconds=self.link_ttl_seconds):
                raise FetchError('candidate_expired')
        except (FetchError, ProviderResolutionError):
            raise
        except (UnicodeError, ValueError, OSError) as exc:
            raise ProviderResolutionError('unavailable') from exc
        finally:
            if stage is not None:
                self.fetcher.discard(stage)
        # One actual supported original HTML representation. No minted hash,
        # MaterialRef or invented Markdown/video/attachment candidate.
        candidate = Candidate('original-html', 'conversation', 'text/html',
                              'claude-' + identity[0] + '.html',
                              self.locators.issue(identity[1], expires), expires)
        return LinkResolution('claude', identity[0], identity[1], 'conversation',
                              title, None, None, 'public', start.isoformat(),
                              (start + timedelta(hours=24)).isoformat(), (candidate,))
