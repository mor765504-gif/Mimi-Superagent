"""Bounded anonymous Douyin video resolution; host constructs real dependencies.

Native inputs: HTTPS douyin.com/video/<digits>, iesdouyin.com/share/video/<digits>
(or /share/video/<digits>) and v.douyin.com/<short-code>. Pages and the one known
web-detail endpoint use SecureFetcher, including each redirected DNS/pinned hop.
No cookies, signatures/challenge solving, URL rewriting to remove watermarks,
paid/app API fallback or HTTP implementation lives in this leaf.

Parsed shapes: window._ROUTER_DATA.loaderData['video_*'].videoInfoRes.item_list,
and native web JSON {status_code: 0, aweme_detail: {...}}. RENDER_DATA app.pathname
is only an identity hint for the existing detail fallback, never media/access.
Access needs literal
status.is_private and status.is_delete; public also needs private_status=0.
Unknown/error codes never declare private/deleted/rate_limited.

Supported representations: first usable video.play_addr/download_addr.url_list
MP4 URL and video.cover.url_list JPEG/PNG/WebP URL. URLs are unchanged. MIME is
only a candidate claim; host fetch/Core adoption verifies actual original bytes.
Optional unsupported/failing representations do not remove available video.
No complete representation coverage is claimed: albums/live photos, bit rates,
DASH/HLS, separate music/audio, captions, JSON and page snapshots are unsupported.
No HTTP200 rate-limit category is asserted without source-grounded semantics.
"""
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import hashlib
import json
import os
import re
import stat
from urllib.parse import parse_qsl, unquote, urlsplit

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, safe_url
from ..errors import ProviderResolutionError
from ..fetch import SecureFetcher, FetchError, fingerprint, private_root
from ..locators import EphemeralLocators

_MAX_PAGE = 2 * 1024 * 1024
_ID = r'[0-9]{1,32}'


def _input(url):
    if type(url) is not str: return None
    try:
        parsed = safe_url(url)
        if parsed.scheme != 'https' or parsed.port not in (None, 443): return None
        host = parsed.hostname.lower()
        if host in ('douyin.com', 'www.douyin.com'):
            match = re.fullmatch('/video/(' + _ID + ')/?', parsed.path)
        elif host in ('iesdouyin.com', 'www.iesdouyin.com'):
            match = re.fullmatch('/share/video/(' + _ID + ')/?', parsed.path)
        elif host == 'v.douyin.com':
            return (url, None) if re.fullmatch(r'/[a-zA-Z0-9_-]{1,64}/?', parsed.path) else None
        else: return None
        return (url, match[1]) if match else None
    except (ValueError, TypeError, UnicodeError): return None


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.inside = False; self.scripts = []; self.parts = []
        self.render_data = []; self.render = False
    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.inside = True; self.parts = []
            self.render = dict(attrs).get('id') == 'RENDER_DATA'
    def handle_data(self, data):
        if self.inside: self.parts.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.inside:
            text = ''.join(self.parts)
            self.scripts.append(text)
            if self.render: self.render_data.append(text)
            self.inside = False


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate_json_key')
        result[key] = value
    return result


_DECODER = json.JSONDecoder(object_pairs_hook=_unique_object,
                           parse_constant=lambda value: (_ for _ in ()).throw(ValueError('invalid_json')))


def _page_identity(text):
    """A native relative pathname is an ID hint, never a video/access payload.

    Resolve short-page shells through the existing detail endpoint. Do not scan
    promotional URLs or app configuration for arbitrary numbers/media. Detail
    identity and literal access checks still have to validate the hinted ID.
    """
    parser = _Scripts(); parser.feed(text); parser.close()
    identities = set()
    for script in parser.render_data:
        data = _DECODER.decode(unquote(script, encoding='utf-8', errors='strict'))
        app = data.get('app') if isinstance(data, dict) else None
        if not isinstance(app, dict): raise ProviderResolutionError('unavailable')
        path = app.get('pathname')
        if path is None: continue
        match = re.fullmatch('/(?:video|note)/(' + _ID + ')/?', path) if type(path) is str else None
        if match is None: raise ProviderResolutionError('unavailable')
        identities.add(match[1])
    if len(identities) > 1: raise ProviderResolutionError('unavailable')
    return next(iter(identities), None)


def _native_payload(text):
    stripped = text.lstrip()
    if stripped.startswith(('{', '[')):
        value, end = _DECODER.raw_decode(stripped)
        if stripped[end:].strip() or not isinstance(value, dict):
            raise ProviderResolutionError('unavailable')
        return value
    parser = _Scripts(); parser.feed(text); parser.close()
    payloads = []
    for script in parser.scripts:
        matches = list(re.finditer(r'\bwindow\._ROUTER_DATA\s*=\s*', script))
        for match in matches:
            suffix = script[match.end():].lstrip()
            data, end = _DECODER.raw_decode(suffix)
            if suffix[end:].strip() not in ('', ';') or not isinstance(data, dict):
                raise ProviderResolutionError('unavailable')
            loaders = data.get('loaderData')
            if not isinstance(loaders, dict): raise ProviderResolutionError('unavailable')
            for key, value in loaders.items():
                if key.startswith('video_') and isinstance(value, dict) and 'videoInfoRes' in value:
                    payloads.append(value['videoInfoRes'])
    if not payloads: return None
    if len(payloads) != 1 or not isinstance(payloads[0], dict):
        raise ProviderResolutionError('unavailable')
    return payloads[0]


def _detail(payload):
    if not isinstance(payload, dict) or type(payload.get('status_code')) is not int or payload['status_code'] != 0:
        raise ProviderResolutionError('unavailable')
    if 'aweme_detail' in payload and 'item_list' in payload:
        raise ProviderResolutionError('unavailable')
    detail = payload.get('aweme_detail')
    if 'item_list' in payload:
        items = payload['item_list']
        if not isinstance(items, list) or len(items) != 1:
            raise ProviderResolutionError('unavailable')
        detail = items[0]
    if not isinstance(detail, dict): raise ProviderResolutionError('unavailable')
    return detail


def _text(value):
    if not isinstance(value, str): return None
    value = ' '.join(value.split())
    return value[:4096] or None


class DouyinProvider:
    """Host example: DouyinProvider(SecureFetcher(private_stage), bound_vault).

    Both dependencies are required; defaults are the existing real system DNS /
    pinned transport and UTC clock, never an always-unavailable mock provider.
    Use the SAME vault in LinkIntakeService; host_ctx is trusted but carries no
    additional credential/transport/access override in this implementation.
    """
    def __init__(self, fetcher, locators, *, clock=None):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('douyin_host_dependencies_required')
        self.fetcher = fetcher; self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def can_handle(self, url):
        return _input(url) is not None

    def _page(self, url, expiry):
        # Internal page candidate is never exported or entered in the URL vault.
        candidate = Candidate('resolve_page', 'web', 'text/html', None, 'locator:resolvepage', expiry)
        stage = self.fetcher.fetch(candidate, url)
        try:
            self.fetcher.verify(stage)
            if stage.bytes > _MAX_PAGE: raise ProviderResolutionError('unavailable')
            root_fd = private_root(self.fetcher.root)
            fd = None
            try:
                if fingerprint(os.fstat(root_fd))[:2] != self.fetcher.root_identity:
                    raise FetchError('staging_changed')
                fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
                    raise FetchError('staged_file_changed')
                with os.fdopen(fd, 'rb') as stream:
                    fd = None
                    body = stream.read(_MAX_PAGE + 1)
                    if fingerprint(os.fstat(stream.fileno())) != stage.fingerprint:
                        raise FetchError('staged_file_changed')
                if len(body) != stage.bytes or hashlib.sha256(body).hexdigest() != stage.sha256:
                    raise FetchError('staged_file_changed')
                text = body.decode('utf-8-sig')
                return _native_payload(text), _page_identity(text)
            finally:
                if fd is not None: os.close(fd)
                os.close(root_fd)
        finally:
            self.fetcher.discard(stage)

    def _representation(self, address, candidate_id, kind, now):
        if not isinstance(address, dict) or not isinstance(address.get('url_list'), list): return None
        for url in address['url_list']:
            try:
                parsed = safe_url(url, ephemeral=True)
                if parsed.scheme != 'https': continue
                suffix = parsed.path.lower().rsplit('.', 1)[-1]
                if kind == 'image':
                    mime = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png',
                            'webp': 'image/webp'}.get(suffix)
                    if mime is None: continue
                    extension = 'jpg' if mime == 'image/jpeg' else suffix
                else:
                    # Native play endpoints may be extensionless; playlists and
                    # obvious non-MP4 resources are excluded, not relabelled.
                    basename = parsed.path.rstrip('/').rsplit('/', 1)[-1]
                    if '.' in basename and not basename.lower().endswith('.mp4'): continue
                    mime = 'video/mp4'; extension = 'mp4'
                expiry = now + timedelta(seconds=LINK_TTL_SECONDS)
                for key, value in parse_qsl(parsed.query):
                    if key.lower() in ('expire', 'expires', 'x-expires'):
                        if not value.isascii() or not value.isdecimal() or len(value) > 12:
                            raise ValueError('unknown_provider_expiry')
                        expiry = min(expiry, datetime.fromtimestamp(int(value), timezone.utc))
                if expiry <= now: continue
                candidate = Candidate(candidate_id, kind, mime, candidate_id + '.' + extension,
                                      'locator:pending', expiry.isoformat())
                return candidate, url
            except (ValueError, TypeError, OverflowError, OSError): continue
        return None

    def resolve(self, url, host_ctx):
        parsed = _input(url)
        if parsed is None: raise ProviderResolutionError('unsupported')
        if not isinstance(host_ctx, Mapping): raise ValueError('douyin_host_context_required')
        try:
            now = self.clock()
            page_expiry = (now + timedelta(seconds=LINK_TTL_SECONDS)).isoformat()
            payload, page_id = self._page(url, page_expiry)
            expected_id = parsed[1]
            if expected_id and page_id and expected_id != page_id:
                raise ProviderResolutionError('unavailable')
            expected_id = expected_id or page_id
            if payload is None and expected_id is not None:
                payload, detail_page_id = self._page(
                    'https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=' + expected_id, page_expiry)
                if detail_page_id and detail_page_id != expected_id:
                    raise ProviderResolutionError('unavailable')
            item = _detail(payload)
            source_id = item.get('aweme_id')
            if type(source_id) is not str or not re.fullmatch(_ID, source_id) or (expected_id and source_id != expected_id):
                raise ProviderResolutionError('unavailable')
            state = item.get('status')
            if not isinstance(state, dict): raise ProviderResolutionError('unavailable')
            private, deleted = state.get('is_private'), state.get('is_delete')
            if type(private) is not bool or type(deleted) is not bool:
                raise ProviderResolutionError('unavailable')
            if private and deleted: raise ProviderResolutionError('unavailable')
            if deleted: raise ProviderResolutionError('deleted')
            visibility = state.get('private_status')
            if not private and (type(visibility) is not int or visibility != 0):
                raise ProviderResolutionError('unavailable')
            if state.get('is_prohibited') is True or state.get('in_reviewing') is True or state.get('part_see', 0) != 0:
                raise ProviderResolutionError('unavailable')
            if not private and state.get('self_see') is True: raise ProviderResolutionError('unavailable')
            video = item.get('video')
            video = video if isinstance(video, dict) else {}
            specs = []; seen = set()
            for field, candidate_id in [('play_addr', 'play'), ('download_addr', 'download')]:
                spec = self._representation(video.get(field), candidate_id, 'video', now)
                if spec is not None and spec[1] not in seen:
                    specs.append(spec); seen.add(spec[1])
            if not specs:
                if private: raise ProviderResolutionError('private')
                if item.get('images') or video.get('bit_rate') or video.get('play_addr') or video.get('download_addr'):
                    # Expired/malformed URLs are availability failures; known
                    # album/quality-only formats are unsupported representations.
                    reason = 'unsupported' if item.get('images') or video.get('bit_rate') else 'unavailable'
                    raise ProviderResolutionError(reason)
                raise ProviderResolutionError('unsupported')
            cover = self._representation(video.get('cover'), 'cover', 'image', now)
            if cover is not None and cover[1] not in seen: specs.append(cover)
            published = None
            timestamp = item.get('create_time')
            if type(timestamp) is int:
                try: published = datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
                except (ValueError, OverflowError, OSError): pass
            author = item.get('author'); author = author if isinstance(author, dict) else {}
            resolution = LinkResolution('douyin', source_id, 'https://www.douyin.com/video/' + source_id,
                'video', _text(item.get('desc')), _text(author.get('nickname')), published,
                'private' if private else 'public', now.isoformat(),
                (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), tuple(c for c, _ in specs))
            # All parsing/contract checks precede vault issuance. A capacity or
            # expiry failure on an optional representation preserves the first
            # available original; it does not turn a partial selection into failure.
            candidates = []
            for candidate, raw_url in specs:
                try: token = self.locators.issue(raw_url, candidate.expires_at)
                except ValueError:
                    if candidates: break
                    raise ProviderResolutionError('unavailable') from None
                candidates.append(replace(candidate, locator=token))
            return replace(resolution, candidates=tuple(candidates))
        except (FetchError, ProviderResolutionError): raise
        except Exception:
            raise ProviderResolutionError('unavailable') from None
