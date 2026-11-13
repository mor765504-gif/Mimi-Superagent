"""Bounded anonymous Bilibili video leaf; no credentials or business writes.

Host composition: BilibiliProvider(fetcher, locators, clock=clock), registered as
'bilibili'. The optional subtitle probe is host configuration, disabled by
default. All page/API reads go through the existing SecureFetcher with a tighter
byte cap and a target-checking wrapper over its host transport. Media candidates
are only vault tokens; the host service fetches them using its SecureFetcher.

Fields independently implemented from the read-only public yt-dlp extractor
(Unlicense); no extractor code or runtime dependency is imported. DASH tracks and
legacy fragments stay separate. Subtitle candidates describe original JSON,
never generated SRT. Missing formats, login-only subtitles and WBI-only playurl
acquisition are not invented. Offline fixtures do not establish live access.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
import re
import stat
from urllib.parse import parse_qsl, urlencode

from ..contracts import Candidate, LinkResolution, safe_url, LINK_TTL_SECONDS, SHARE_TTL_SECONDS
from ..fetch import SecureFetcher, FetchError, fingerprint, open_transport
from ..locators import EphemeralLocators
from adapters.link_intake.errors import ProviderResolutionError

PAGE_LIMIT = 2 * 1024 * 1024
_BV = re.compile(r'BV[0-9A-Za-z]{10}')
_AV = re.compile(r'av[1-9][0-9]{0,19}', re.I)
_VIDEO_HOSTS = frozenset(('bilibili.com', 'www.bilibili.com'))
_ASSIGNMENT = re.compile(r'\bwindow\.(?P<name>__INITIAL_STATE__|__playinfo__|_riskdata_)\s*=\s*')
_URL_IN_TEXT = re.compile(r'https?://|//[\w.-]+/|(?:sign(?:ature)?|token|cookie|auth_key|session|password)\s*=', re.I)

class BilibiliResolutionError(ValueError):
    """Fixed non-secret reason; access is explicit only when known restricted."""
    def __init__(self, code, *, access=None):
        self.code = code
        self.access = access
        super().__init__(code)


def _propagate_http(error):
    """Forward only typed, literal HTTP metadata; never inspect text or causes."""
    if not isinstance(error, FetchError): return
    try: code = error.http_status
    except Exception: return
    if type(code) is int and 100 <= code <= 599:
        raise FetchError('http_failed', http_status=code) from None


def _input(url):
    parsed = safe_url(url)
    if parsed.port not in (None, 80 if parsed.scheme == 'http' else 443):
        raise ValueError('port')
    query = parse_qsl(parsed.query, keep_blank_values=True)
    parts = [value for key, value in query if key == 'p']
    if len(parts) > 1 or (parts and (not re.fullmatch(r'[1-9][0-9]{0,3}', parts[0]))):
        raise ValueError('part')
    part = int(parts[0]) if parts else 1
    explicit_part = bool(parts)
    host = parsed.hostname.lower()
    if host in _VIDEO_HOSTS:
        match = re.fullmatch(r'/video/([^/]+)/?', parsed.path)
        identifier = match.group(1) if match else ''
        if not (_BV.fullmatch(identifier) or _AV.fullmatch(identifier)):
            raise ValueError('video_id')
        if _AV.fullmatch(identifier): identifier = identifier.lower()
        clean = 'https://www.bilibili.com/video/' + identifier
    elif host == 'b23.tv' and re.fullmatch(r'/[0-9A-Za-z]{1,32}/?', parsed.path):
        identifier = None
        clean = 'https://b23.tv/' + parsed.path.strip('/')
    else:
        raise ValueError('host_or_path')
    if explicit_part: clean += '?p=' + str(part)
    return clean, identifier, part, explicit_part


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.scripts = []
    def handle_starttag(self, tag, attrs):
        if tag == 'script': self.active = True
    def handle_endtag(self, tag):
        if tag == 'script': self.active = False
    def handle_data(self, data):
        if self.active: self.scripts.append(data)


def _page_payload(content):
    parser = _Scripts()
    parser.feed(content.decode('utf-8-sig'))
    values = {}
    decoder = json.JSONDecoder()
    for script in parser.scripts:
        for match in _ASSIGNMENT.finditer(script):
            # JSON only: no eval, JS object rewrite or guessed fallback schema.
            try: value, _ = decoder.raw_decode(script[match.end():])
            except (ValueError, RecursionError):
                raise BilibiliResolutionError('bilibili_payload_invalid') from None
            if not isinstance(value, dict) or match['name'] in values:
                raise BilibiliResolutionError('bilibili_payload_invalid')
            values[match['name']] = value
    risk = values.get('_riskdata_', {})
    if risk.get('v_voucher'):
        if type(risk['v_voucher']) is str:
            # A challenge voucher does not prove a rate-limit cause.
            raise ProviderResolutionError('unavailable')
        raise BilibiliResolutionError('bilibili_rate_limited')
    state = values.get('__INITIAL_STATE__')
    if state is None: raise BilibiliResolutionError('bilibili_payload_unsupported')
    return state, values.get('__playinfo__', {})


def _check_error(payload):
    error = payload.get('error')
    if isinstance(error, dict):
        code = error.get('trueCode', error.get('code'))
    else:
        code = payload.get('code')
    if code in (None, 0, 200): return
    if type(code) is not int:
        raise BilibiliResolutionError('bilibili_platform_unavailable')
    if code in (-403, -101):
        # Native auth/forbidden codes do not establish resource privacy.
        raise ProviderResolutionError('unavailable')
    if code == -404:
        # A platform -404 is not proof of deletion versus region/unavailability.
        raise ProviderResolutionError('unavailable')
    if code in (-412, -352, -401, 429):
        # Native rejection codes are not observed HTTP or proved rate limits.
        raise ProviderResolutionError('unavailable')
    raise ProviderResolutionError('unavailable')


class _ResolutionTransport:
    """Restrict resolution redirect targets; only SecureFetcher calls open()."""
    def __init__(self, transport, *, api_url=None):
        self.transport = transport
        self.api_url = api_url
        self.final_url = None
        self.failure = None
    def open_with_deadline(self,url,addresses,*,deadline):
        return self.open(url,addresses,deadline=deadline)
    def open(self, url, addresses, *, deadline=None):
        try:
            if self.api_url is not None:
                if url != self.api_url: raise ValueError('api_redirect')
            else:
                parsed = safe_url(url)
                if parsed.scheme != 'https': raise ValueError('downgrade')
                _input(url)
        except Exception:
            self.failure = 'bilibili_redirect_unsupported'
            raise BilibiliResolutionError(self.failure) from None
        self.final_url = url
        response = open_transport(self.transport,url,addresses,deadline)
        if response.status in (404, 410): self.failure = 'bilibili_deleted_or_unavailable'
        elif response.status in (412, 429): self.failure = 'bilibili_rate_limited'
        elif response.status in (401, 403): self.failure = 'bilibili_access_denied'
        return response


def _text(value):
    if not isinstance(value, str) or _URL_IN_TEXT.search(value): return None
    clean = ' '.join(value.split())[:4096]
    return clean if clean and not any(ord(c) < 32 for c in clean) else None


def _timestamp(value):
    if type(value) is not int or value <= 0: return None
    try: return datetime.fromtimestamp(value, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError): return None


def _raw_url(value):
    if not isinstance(value, str): return None
    if value.startswith('//'): value = 'https:' + value
    try:
        safe_url(value, ephemeral=True)
        return value
    except Exception: return None


def _expiry(url, now):
    end = now + timedelta(seconds=LINK_TTL_SECONDS)
    # Recognized URL expiries can shorten the host TTL, never extend it.
    for key, value in parse_qsl(safe_url(url, ephemeral=True).query):
        if key.lower() not in ('deadline', 'expires', 'expire', 'wstime'): continue
        try:
            if not re.fullmatch(r'[0-9a-fA-F]{1,16}', value): return None
            expires = int(value, 16 if key.lower() == 'wstime' else 10)
            end = min(end, datetime.fromtimestamp(expires, timezone.utc))
        except (ValueError, OverflowError, OSError): return None
    return end if end > now else None


class BilibiliProvider:
    def __init__(self, fetcher=None, locators=None, *, clock=None, include_subtitles=False):
        if type(include_subtitles) is not bool: raise ValueError('bilibili_host_configuration_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock
        self.include_subtitles = include_subtitles
        self._opus_adapter=None;self._video_scope=None
    def can_handle(self, url):
        from ..bilibili_opus import select_url
        if select_url(url) is not None:return True
        try: _input(url); return True
        except Exception: return False
    def _dependencies(self, ctx):
        if not isinstance(ctx, Mapping): raise BilibiliResolutionError('bilibili_host_configuration_required')
        fetcher = self.fetcher if self.fetcher is not None else ctx.get('fetcher')
        locators = self.locators if self.locators is not None else ctx.get('locators')
        clock = self.clock if self.clock is not None else ctx.get('clock')
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise BilibiliResolutionError('bilibili_host_configuration_required')
        clock = clock if clock is not None else fetcher.clock
        if not callable(clock): raise BilibiliResolutionError('bilibili_host_configuration_required')
        return fetcher, locators, clock
    def _read(self, url, fetcher, now, *, api=False, capture=False):
        wrapper = _ResolutionTransport(fetcher.transport, api_url=url if api else None)
        reader = SecureFetcher(fetcher.root, resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None), transport=wrapper,
                               clock=fetcher.clock, max_bytes=min(fetcher.max_bytes, PAGE_LIMIT),
                               max_redirects=min(fetcher.max_redirects, 5),deadline=fetcher.deadline,cancel_event=fetcher.cancel_event)
        if reader.root_identity != fetcher.root_identity:
            raise BilibiliResolutionError('bilibili_resolution_fetch_failed')
        probe = Candidate('resolution-page', 'web', 'application/json' if api else 'text/html',
                          None, 'locator:resolution_probe',
                          (now + timedelta(seconds=LINK_TTL_SECONDS)).isoformat())
        stage = None
        try:
            stage = reader.fetch(probe, url)
            reader.verify(stage)
            root_fd = reader._root_fd()
            try:
                fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
                with os.fdopen(fd, 'rb') as stream:
                    before = os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
                        raise ValueError('stage_changed')
                    content = stream.read(PAGE_LIMIT + 1)
                    if len(content) != stage.bytes or fingerprint(os.fstat(stream.fileno())) != stage.fingerprint:
                        raise ValueError('stage_changed')
            finally: os.close(root_fd)
            reader.verify(stage)
            if capture:
                captured=stage;stage=None
                return content,wrapper.final_url,captured
            return content, wrapper.final_url
        except Exception as exc:
            _propagate_http(exc)
            raise BilibiliResolutionError(wrapper.failure or 'bilibili_resolution_fetch_failed') from None
        finally:
            if stage is not None: reader.discard(stage)
    def resolve(self, url, host_ctx):
        from ..bilibili_opus import select_url,OpusLeaf
        if select_url(url) is not None:
            fetcher,locators,clock=self._dependencies(host_ctx)
            self._opus_adapter=OpusLeaf(fetcher,locators,clock)
            return self._opus_adapter.resolve(url,host_ctx)
        try:
            fetcher, locators, clock = self._dependencies(host_ctx)
            clean, requested_id, part, explicit_part = _input(url)
            now = clock()
            if not isinstance(now, datetime) or now.utcoffset() is None:
                raise BilibiliResolutionError('bilibili_host_configuration_required')
            content, final_url = self._read(clean, fetcher, now)
            _, final_id, final_part, final_explicit = _input(final_url)
            if final_id is None: raise BilibiliResolutionError('bilibili_redirect_unsupported')
            if explicit_part and final_part != part:
                raise BilibiliResolutionError('bilibili_part_mismatch')
            part, explicit_part = final_part, explicit_part or final_explicit
            state, play = _page_payload(content)
            _check_error(state)
            _check_error(play)
            video = state.get('videoData')
            if not isinstance(video, dict): raise BilibiliResolutionError('bilibili_payload_unsupported')
            bvid = video.get('bvid')
            if not isinstance(bvid, str) or not _BV.fullmatch(bvid):
                raise BilibiliResolutionError('bilibili_payload_invalid')
            for identifier in (requested_id, final_id):
                if identifier is None: continue
                if _BV.fullmatch(identifier) and identifier != bvid:
                    raise BilibiliResolutionError('bilibili_identity_mismatch')
                if _AV.fullmatch(identifier) and video.get('aid') != int(identifier[2:]):
                    raise BilibiliResolutionError('bilibili_identity_mismatch')
            pages = video.get('pages')
            cid = video.get('cid')
            if isinstance(pages, list) and pages:
                selected = [p for p in pages if isinstance(p, dict) and p.get('page') == part]
                if len(selected) != 1 or selected[0].get('cid') != cid:
                    raise BilibiliResolutionError('bilibili_part_mismatch')
            elif part != 1:
                raise BilibiliResolutionError('bilibili_part_mismatch')
            access = 'private' if video.get('is_upower_exclusive') else 'public'
            rows = []
            def add(kind, mime, value, suffix):
                raw = _raw_url(value)
                if raw is None: return
                expiry = _expiry(raw, now)
                if expiry is None: return
                if len(rows) >= 64: return
                if any(row[2] == raw for row in rows): return
                rows.append((kind, mime, raw, suffix, expiry))
            data = play.get('data')
            data = data if isinstance(data, dict) else {}
            dash = data.get('dash')
            dash = dash if isinstance(dash, dict) else {}
            for kind in ('video', 'audio'):
                tracks = dash.get(kind)
                if not isinstance(tracks, list): continue
                for track in tracks:
                    if not isinstance(track, dict): continue
                    mime = track.get('mimeType') or track.get('mime_type')
                    supported = {'video/mp4':'mp4', 'video/webm':'webm'} if kind == 'video' else {'audio/mp4':'m4a', 'audio/webm':'webm'}
                    if mime not in supported: continue
                    raw = track.get('baseUrl') or track.get('base_url') or track.get('url')
                    add(kind, mime, raw, supported[mime])
            durl = data.get('durl')
            if isinstance(durl, list):
                segments = [x for x in durl if isinstance(x, dict)]
                segments.sort(key=lambda x: x.get('order') if type(x.get('order')) is int else 0)
                for segment in segments:
                    raw = _raw_url(segment.get('url'))
                    if raw is None: continue
                    format_name = data.get('format')
                    path = safe_url(raw, ephemeral=True).path.lower()
                    if format_name == 'mp4' or path.endswith('.mp4'):
                        add('video', 'video/mp4', raw, 'mp4')
                    elif format_name == 'flv' or path.endswith('.flv'):
                        add('video', 'video/x-flv', raw, 'flv')
            cover = _raw_url(video.get('pic'))
            if cover:
                path = safe_url(cover, ephemeral=True).path.lower()
                image_types = {'.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.png':'image/png', '.webp':'image/webp', '.gif':'image/gif'}
                for ext, mime in image_types.items():
                    if path.endswith(ext): add('image', mime, cover, ext[1:]); break
            if self.include_subtitles and type(cid) is int and cid > 0:
                # Optional read-only probe; never manufactures a subtitle URL.
                api_url = 'https://api.bilibili.com/x/player/wbi/v2?' + urlencode({'bvid':bvid, 'cid':cid})
                try:
                    payload, _ = self._read(api_url, fetcher, now, api=True)
                    subtitle_payload = json.loads(payload)
                    if not isinstance(subtitle_payload, dict): raise ValueError('payload')
                    _check_error(subtitle_payload)
                    subtitle_data = subtitle_payload.get('data', {})
                    if isinstance(subtitle_data, dict) and not subtitle_data.get('need_login_subtitle'):
                        subs = subtitle_data.get('subtitle', {})
                        subs = subs.get('subtitles', []) if isinstance(subs, dict) else []
                        if isinstance(subs, list):
                            for sub in subs:
                                if isinstance(sub, dict): add('text', 'application/json', sub.get('subtitle_url'), 'json')
                except Exception:
                    # Optional subtitle outage does not remove original tracks.
                    pass
            if not rows: raise BilibiliResolutionError('bilibili_no_supported_representations', access=access)
            # TTL is computed from the resolution start; issuing after slow I/O
            # can only shorten usable duration. Recheck before minting tokens.
            current = clock()
            rows = [row for row in rows if row[4] > current]
            if not rows: raise BilibiliResolutionError('bilibili_representations_expired', access=access)
            candidates = tuple(Candidate(f'{kind}-{index}', kind, mime, f'{bvid}-{kind}-{index}.{suffix}',
                                         locators.issue(raw, expiry.isoformat()), expiry.isoformat())
                               for index, (kind, mime, raw, suffix, expiry) in enumerate(rows, 1))
            canonical = 'https://www.bilibili.com/video/' + bvid
            source_id = bvid
            if explicit_part:
                canonical += '?p=' + str(part)
                source_id += '_p' + str(part)
            owner = video.get('owner')
            up = state.get('upData')
            author = _text(owner.get('name')) if isinstance(owner, dict) else None
            if author is None and isinstance(up, dict): author = _text(up.get('name'))
            resolution = LinkResolution('bilibili', source_id, canonical, 'video', _text(video.get('title')),
                                        author, _timestamp(video.get('pubdate')), access, now.isoformat(),
                                        (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), candidates)
            resolution.validate()
            self._video_scope=(resolution,dict(bvid=bvid,cid=cid if type(cid) is int and cid>0 else None,
                selected_part=part,part_count=len(pages) if isinstance(pages,list) and pages else None,expand_playlist=False))
            return resolution
        except (BilibiliResolutionError, ProviderResolutionError): raise
        except Exception as exc:
            _propagate_http(exc)
            raise BilibiliResolutionError('bilibili_resolution_invalid') from None

    def describe_auxiliary(self,info,requested_url,**kwargs):
        from ..bilibili_auxiliary import describe
        return describe(info,requested_url,**kwargs)

    def read_subtitle_catalog(self,*,bvid,cid):
        """Host-private one normal exact-endpoint GET; caller owns returned stage.

        Invoke only for a confirmed selected CID, and only if no already captured
        native response exists. No signing, cookie bootstrap, refresh or retry.
        """
        from ..bilibili_auxiliary import parse_subtitle_catalog
        if type(bvid) is not str or _BV.fullmatch(bvid) is None or type(cid) is not int or cid<=0:raise ValueError('bilibili_identity_invalid')
        if not isinstance(self.fetcher,SecureFetcher):raise ValueError('bilibili_host_configuration_required')
        now=(self.clock or self.fetcher.clock)()
        url='https://api.bilibili.com/x/player/wbi/v2?'+urlencode({'bvid':bvid,'cid':cid})
        raw,_,stage=self._read(url,self.fetcher,now,api=True,capture=True)
        try:
            from ..bilibili_opus import _DECODER
            payload=_DECODER.decode(raw.decode('utf-8-sig'))
            plan=parse_subtitle_catalog(payload,bvid=bvid,cid=cid)
            self.fetcher._check_deadline()
            return dict(raw=raw,stage=stage,locator=url,plan=plan)
        except Exception:
            self.fetcher.discard(stage);raise

    def content_plan(self,resolution):
        import copy
        if self._opus_adapter and self._opus_adapter.resolution==resolution:return copy.deepcopy(self._opus_adapter.plan)
        if self._video_scope and self._video_scope[0]==resolution:return dict(scope=dict(self._video_scope[1]))
        return None

    def describe_candidates(self,resolution):
        if self._opus_adapter and self._opus_adapter.resolution==resolution:return self._opus_adapter.describe_candidates(resolution)
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='cover' if c.kind=='image' else 'content',priority=100)
            for c in resolution.candidates}

    def describe_original(self,resolution,candidate,stage):
        if self._opus_adapter and self._opus_adapter.resolution==resolution:return self._opus_adapter.describe_original(resolution,candidate,stage)
        return None

    def validate_original(self,resolution,candidate,stage):
        if candidate.candidate_id=='original_page':self.describe_original(resolution,candidate,stage)
        return None
