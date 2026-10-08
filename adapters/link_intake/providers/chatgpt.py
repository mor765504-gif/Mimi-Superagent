"""Bounded public ChatGPT shared-conversation leaf.

Host composition: ChatGPTProvider(fetcher=SecureFetcher(...),
locators=EphemeralLocators(binding), clock=clock), or the same dependencies in
host_ctx. Optional host-known provider_expires_at caps both lifetimes. No account,
proxy, cookies, model-supplied identity, API discovery or business writes.

The original representation is the HTML page containing the conversation, not a
fabricated JSON/Markdown download. Reuse only the existing pure share parser;
Markdown conversion, 24h snapshot persistence and analysis stay with the later
facade/deriver. Resolve's temporary inspection stage is discarded, and the host
subsequently fetches the candidate through its existing SecureFetcher.
"""
from collections.abc import Mapping
from datetime import timedelta
import hashlib
import os
import re
import stat
from urllib.parse import unquote, urlsplit

from adapters.share_intake.extractor import (
    ALLOWED_HOSTS, SHARE_PATH, ShareError, parse_share_html, flight_payload, decode_flight,
)
from adapters.link_intake.errors import ProviderResolutionError
from ..contracts import (
    Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS,
    instant, safe_url,
)
from ..fetch import SecureFetcher, FetchError, fingerprint
from ..locators import EphemeralLocators

MAX_PAGE_BYTES = 32 * 1024 * 1024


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


def _share_error_reason(html):
    """Refine only a parsed share error, without the legacy private default.

    These two messages are grounded in the existing source fixtures. Unknown
    errors, 'not found', negated deletion and rate/challenge text prove no cause.
    """
    try:
        flat = flight_payload(html)
        routes = (decode_flight(flat).get('loaderData') or {}) if flat is not None else {}
        route = next((value for key, value in routes.items()
                      if key.startswith('routes/share.') and isinstance(value, dict)), {})
        response = route.get('serverResponse') or {}
        if not isinstance(response, dict) or response.get('type') != 'error':
            return 'unavailable'
        words = response.get('error')
        if type(words) is not str:
            return 'unavailable'
        words = ' '.join(words.split()).casefold()
        if words == 'you do not have access':
            return 'private'
        if words == 'conversation has been deleted. start a new chat.':
            return 'deleted'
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

    def open(self, url, addresses):
        try:
            _canonical(url)
        except ChatGPTProviderError:
            parsed = urlsplit(url)
            self.reason = ('private' if parsed.hostname in ALLOWED_HOSTS
                           and parsed.path.startswith(('/auth/', '/login'))
                           else 'unsafe_resolution')
            raise FetchError('page_target_refused') from None
        response = self.transport.open(url, addresses)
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
                fetcher.root, resolver=fetcher.resolver, transport=guard, clock=clock,
                max_bytes=min(fetcher.max_bytes, MAX_PAGE_BYTES),
                max_redirects=min(fetcher.max_redirects, 3),
            )
            if page_fetcher.root_identity != fetcher.root_identity:
                raise FetchError('staging_changed')
            inspection = Candidate('inspect_page', 'conversation', 'text/html', None,
                                   'locator:inspection', deadline.isoformat())
            stage = page_fetcher.fetch(inspection, canonical)
            html = _read_page(page_fetcher, stage)
            conversation = parse_share_html(html)
            resolved = clock()
            if resolved >= deadline:
                raise ChatGPTProviderError('provider_expired')
            final_url = guard.final_url
            canonical = _canonical(final_url)
            source_id = canonical.rsplit('/', 1)[1]
            snapshot_end = resolved + timedelta(seconds=SHARE_TTL_SECONDS)
            if provider_end is not None:
                snapshot_end = min(snapshot_end, provider_end)
            # Discard only our verified inspection stage before issuing a locator.
            # The original is fetched/adopted by the host, never by this leaf.
            page_fetcher.discard(stage)
            stage = None
            candidate = Candidate('original_page', 'conversation', 'text/html',
                                  source_id + '.html', locators.issue(final_url, deadline.isoformat()),
                                  deadline.isoformat())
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
