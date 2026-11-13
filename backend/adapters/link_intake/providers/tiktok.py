"""Bounded unauthenticated TikTok universal-page-state leaf.

Shape provenance and synthetic/live coverage are in tests/fixtures/tiktok/README.md.
Independent stdlib implementation; no extractor code or dependency is vendored.
Only source-declared direct video and identifiable static-cover representations
are candidates. Missing optional representations are not complete acquisition.
Host owns SecureFetcher, EphemeralLocators and clock. No app API, challenge solver,
cookies, login, signatures, proxy, Douyin assumptions or Core writes.
"""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
import re
from urllib.parse import parse_qs

from ..contracts import Candidate, ContractError, LinkResolution, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, fingerprint
from ..locators import EphemeralLocators

_SCRIPT = '__UNIVERSAL_DATA_FOR_REHYDRATION__'
_VIDEO_PATH = re.compile(r'/@([A-Za-z0-9_.-]{1,64})/video/([0-9]{1,32})/?\Z')
_SHORT_PATH = re.compile(r'/[A-Za-z0-9_-]{1,128}/?\Z')
_IMAGE_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
               '.webp': 'image/webp', '.gif': 'image/gif'}
_PAGE_LIMIT = 2 * 1024 * 1024


def _unavailable():
    return ProviderResolutionError('unavailable')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _unavailable()
        result[key] = value
    return result


class _StateParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.states = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and any(k == 'id' and v == _SCRIPT for k, v in attrs):
            if self.active or self.states or len([v for k, v in attrs if k == 'id']) != 1:
                raise _unavailable()
            self.active = True
            self.parts = []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            self.states.append(''.join(self.parts))
            self.active = False


def _detail(body):
    try:
        parser = _StateParser()
        parser.feed(body.decode('utf-8-sig'))
        parser.close()
        if parser.active or len(parser.states) != 1:
            raise _unavailable()
        state = json.loads(parser.states[0], object_pairs_hook=_unique_object)
        detail = state['__DEFAULT_SCOPE__']['webapp.video-detail']
        if not isinstance(detail, dict):
            raise _unavailable()
        return detail
    except ProviderResolutionError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError):
        raise _unavailable() from None


def _item(detail):
    # Firsthand author documents these two private codes. Other codes, including
    # IP blocks, do not establish deleted/rate/private semantics for this leaf.
    code = detail.get('statusCode')
    if type(code) is int and code in (10216, 10222):
        raise ProviderResolutionError('private')
    if type(code) is not int or code != 0:
        raise _unavailable()
    try:
        item = detail['itemInfo']['itemStruct']
        identifier = item['id']
        author = item['author']['uniqueId']
        if (type(identifier) is not str or not re.fullmatch(r'[0-9]{1,32}', identifier)
                or type(author) is not str
                or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', author)
                or not isinstance(item.get('video'), dict)):
            raise _unavailable()
        return item, author, identifier
    except (KeyError, TypeError):
        raise _unavailable() from None


def _metadata(value):
    if type(value) is not str:
        return None
    value = value.strip()
    return value if 0 < len(value) <= 4096 and not any(ord(c) < 32 for c in value) else None


class TikTokProvider:
    """Construct with real host dependencies, then inject into ProviderRegistry."""
    def __init__(self, *, fetcher, locators, clock=None):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise TypeError('tiktok_host_dependencies_required')
        if clock is not None and not callable(clock):
            raise TypeError('tiktok_clock_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or fetcher.clock

    @staticmethod
    def _shape(url):
        try:
            parsed = safe_url(url)
            if parsed.scheme != 'https':
                return None
            if parsed.hostname in ('www.tiktok.com', 'tiktok.com'):
                match = _VIDEO_PATH.fullmatch(parsed.path)
                return ('video', *match.groups()) if match else None
            if parsed.hostname in ('vm.tiktok.com', 'vt.tiktok.com') and _SHORT_PATH.fullmatch(parsed.path):
                return ('short', None, None)
        except (ContractError, ValueError, TypeError):
            pass
        return None

    def can_handle(self, url):
        return self._shape(url) is not None

    def _page(self, url, start):
        # Reuse the existing implementation and host ports with a smaller page
        # byte cap. Never change the injected candidate fetcher or its policy.
        fetcher = SecureFetcher(self.fetcher.root, resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),
                                transport=self.fetcher.transport, clock=self.clock,
                                max_bytes=min(_PAGE_LIMIT, self.fetcher.max_bytes),
                                max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline,cancel_event=self.fetcher.cancel_event)
        probe = Candidate('page', 'web', 'text/html', None, 'locator:tiktok_page',
                          (start + timedelta(hours=1)).isoformat())
        stage = fetcher.fetch(probe, url)  # Actual FetchError.http_status propagates.
        try:
            fetcher.verify(stage)
            fd = os.open(fetcher.root / stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if fingerprint(before) != stage.fingerprint:
                    raise FetchError('staged_file_changed')
                body = stream.read(_PAGE_LIMIT + 1)
                if len(body) > _PAGE_LIMIT or fingerprint(os.fstat(stream.fileno())) != stage.fingerprint:
                    raise FetchError('staged_file_changed')
            fetcher.verify(stage)
            return _detail(body)
        finally:
            fetcher.discard(stage)

    def _candidate(self, raw, identifier, kind, mime, suffix, start):
        try:
            parsed = safe_url(raw, ephemeral=True)
            if parsed.scheme != 'https' or parsed.hostname in ('tiktok.com', 'www.tiktok.com'):
                return None
            end = start + timedelta(hours=1)
            # Only explicit timestamp fields are inspected; opaque signature
            # values are never mined, decoded or generated. URLs stay host-local.
            query = parse_qs(parsed.query)
            for key in ('expires', 'x-expires', 'Expires'):
                for value in query.get(key, ()):
                    if not value.isascii() or not value.isdecimal():
                        return None
                    end = min(end, datetime.fromtimestamp(int(value), timezone.utc))
            if self.clock() >= end:
                return None
        except (ContractError, ValueError, TypeError, OverflowError, OSError):
            return None
        locator = self.locators.issue(raw, end.isoformat())
        return Candidate(identifier, kind, mime, 'tiktok-' + identifier + suffix,
                         locator, end.isoformat())

    def resolve(self, url, host_ctx):
        # host_ctx does not supply credentials, owner, HTTP ports or source facts.
        shape = self._shape(url)
        if shape is None:
            raise ProviderResolutionError('unsupported')
        start = self.clock()
        item, author, identifier = _item(self._page(url, start))
        if shape[0] == 'video' and (author, identifier) != shape[1:]:
            raise _unavailable()
        canonical = f'https://www.tiktok.com/@{author}/video/{identifier}'
        if shape[0] == 'short':
            # SecureFetcher deliberately exposes no redirect-final URL. Recheck
            # canonical TikTok state rather than trusting short-link destination
            # content from another public host as TikTok identity evidence.
            item, checked_author, checked_id = _item(self._page(canonical, start))
            if (checked_author, checked_id) != (author, identifier):
                raise _unavailable()
        video = item['video']
        candidates = []
        play = video.get('playAddr')
        play_urls = [play] if isinstance(play, str) else [
            row.get('src') for row in play[:64] if isinstance(row, dict)
        ] if isinstance(play, list) else []
        download = video.get('downloadAddr')
        if isinstance(download, str):
            play_urls.append(download)
        for raw in play_urls:
            candidate = self._candidate(raw, 'video', 'video', 'video/mp4', '.mp4', start)
            if candidate is not None:
                candidates.append(candidate)
                break
        for field in ('cover', 'originCover', 'thumbnail'):
            raw = video.get(field)
            try:
                path = safe_url(raw, ephemeral=True).path.lower()
            except (ContractError, ValueError, TypeError):
                continue
            suffix = next((ext for ext in _IMAGE_MIME if path.endswith(ext)), None)
            if suffix is None:
                continue  # No MIME inference from JSON, HTML or extensionless URLs.
            candidate = self._candidate(raw, 'cover', 'image', _IMAGE_MIME[suffix], suffix, start)
            if candidate is not None:
                candidates.append(candidate)
                break
        if not candidates:
            raise _unavailable()
        published = None
        created = item.get('createTime')
        if type(created) is int:
            try:
                published = datetime.fromtimestamp(created, timezone.utc).isoformat()
            except (ValueError, OverflowError, OSError):
                pass
        return LinkResolution('tiktok', identifier, canonical, 'video', _metadata(item.get('desc')),
                              _metadata(item['author'].get('nickname')), published, 'public',
                              start.isoformat(), (start + timedelta(hours=24)).isoformat(), tuple(candidates))
