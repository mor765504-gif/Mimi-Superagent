"""Anonymous Xiaohongshu SSR note subset, using only the host SecureFetcher.

Grammar evidence and synthetic-fixture limits: ../tests/fixtures/xiaohongshu/README.md.
No signed API, cookies, account lookup, JS execution or inferred error codes.
The HTML original is fetched independently and semantically checked by the host
at fetch and pre-adopt. Recognizable direct media URLs are optional candidates;
Core alone verifies their MIME/signatures. No generated text/JSON exports.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import hashlib
import json
import os
import re
import stat
from urllib.parse import parse_qsl, unquote

from ..contracts import Candidate, LinkResolution, safe_url, instant, LINK_TTL_SECONDS, SHARE_TTL_SECONDS
from ..errors import ProviderResolutionError
from ..fetch import SecureFetcher, FetchError, VerifiedStage, fingerprint, open_transport
from ..locators import EphemeralLocators

PAGE_LIMIT = 2 * 1024 * 1024
_ID = r'[0-9a-f]{24}'
_ASSIGN = re.compile(r'^\s*window\.__INITIAL_STATE__\s*=\s*')
_HOSTS = frozenset(('www.xiaohongshu.com', 'xiaohongshu.com'))
_MEDIA = {'.jpg': ('image', 'image/jpeg'), '.jpeg': ('image', 'image/jpeg'),
          '.png': ('image', 'image/png'), '.webp': ('image', 'image/webp'),
          '.gif': ('image', 'image/gif'), '.mp4': ('video', 'video/mp4')}


def _input(url, *, redirect=False):
    # Public model URL must pass the frozen credential policy. A host-observed
    # short-link redirect may carry xsec_token only inside private fetch/locators.
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in unquote(url)):
        raise ValueError('xiaohongshu_url_invalid')
    parsed = safe_url(url, ephemeral=redirect)
    if parsed.port not in (None, 80 if parsed.scheme == 'http' else 443):
        raise ValueError('xiaohongshu_url_invalid')
    host = parsed.hostname.lower()
    identifier = None
    if host in _HOSTS:
        match = re.fullmatch(r'/(?:explore|discovery/item)/('+_ID+r')/?', parsed.path)
        if match is None: raise ValueError('xiaohongshu_url_invalid')
        identifier = match[1]
        canonical = 'https://www.xiaohongshu.com/explore/' + identifier
    elif host == 'xhslink.com' and re.fullmatch(r'/(?:[am]/)?[A-Za-z0-9]{1,64}/?', parsed.path):
        canonical = 'https://xhslink.com' + parsed.path.rstrip('/')
    else:
        raise ValueError('xiaohongshu_url_invalid')
    # Keep actual redirect parameters for acquisition; never expose them in
    # canonical_url. Public input tracking parameters are dropped before fetch.
    fetch_url = url if redirect else canonical
    return canonical, identifier, fetch_url


class _PageTransport:
    def __init__(self, transport):
        self.transport = transport
        self.final_url = None
    def open_with_deadline(self,url,addresses,*,deadline):
        return self.open(url,addresses,deadline=deadline)
    def open(self, url, addresses, *, deadline=None):
        try:
            _input(url, redirect=True)
            if safe_url(url, ephemeral=True).scheme != 'https': raise ValueError
        except ValueError:
            raise FetchError('page_target_refused') from None
        response = open_transport(self.transport,url,addresses,deadline)
        if response.status == 200: self.final_url = url
        return response


def _json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ProviderResolutionError('unavailable')
        result[key] = value
    return result


def _undefined_json(text):
    """One known JS literal extension outside strings; no eval/regex in strings.

    new Map/Set/Date, comments, expressions and all other JS remain unsupported.
    """
    out = []; index = 0; quoted = False; escaped = False
    while index < len(text):
        c = text[index]
        if quoted:
            out.append(c)
            if escaped: escaped = False
            elif c == '\\': escaped = True
            elif c == '"': quoted = False
            index += 1
        elif c == '"':
            quoted = True; out.append(c); index += 1
        elif text.startswith('undefined', index) and (index == 0 or text[index-1] in ':,[ \t\r\n') and (index+9 == len(text) or text[index+9] in ',}] \t\r\n'):
            out.append('null'); index += 9
        else:
            out.append(c); index += 1
    return ''.join(out)


class _Envelope(HTMLParser):
    """Require a complete HTML envelope and one standalone state assignment."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.html = self.head = self.body = self.script = False
        self.head_closed = self.body_closed = self.closed = self.bad = False
        self.parts = []; self.scripts = []
    def handle_starttag(self, tag, attrs):
        if self.closed: self.bad = True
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
            if self.script or not (self.head or self.body): self.bad = True
            self.script = True; self.parts = []
    def handle_startendtag(self, tag, attrs):
        if tag in ('html', 'head', 'body', 'script'): self.bad = True
        else: self.handle_starttag(tag, attrs)
    def handle_endtag(self, tag):
        if tag == 'script':
            if not self.script: self.bad = True
            self.script = False; self.scripts.append(''.join(self.parts))
        elif tag == 'head':
            if not self.head or self.script: self.bad = True
            self.head = False; self.head_closed = True
        elif tag == 'body':
            if not self.body or self.script: self.bad = True
            self.body = False; self.body_closed = True
        elif tag == 'html':
            if not self.html or self.head or self.body or not self.body_closed: self.bad = True
            self.closed = True
    def handle_data(self, data):
        if self.script: self.parts.append(data)
        if self.closed and data.strip(): self.bad = True


def _note(content, expected_id):
    try:
        parser = _Envelope(); parser.feed(content.decode('utf-8-sig', 'strict')); parser.close()
        if parser.bad or not parser.closed or not parser.head_closed or not parser.body_closed or parser.script:
            raise ProviderResolutionError('unsupported')
        states = []
        for script in parser.scripts:
            match = _ASSIGN.match(script)
            if match:
                text = _undefined_json(script[match.end():].strip())
                if text.endswith(';'): text = text[:-1].rstrip()
                def invalid_constant(value): raise ValueError
                states.append(json.loads(text, object_pairs_hook=_json_pairs, parse_constant=invalid_constant))
        if not states: raise ProviderResolutionError('unavailable')
        if len(states) != 1: raise ProviderResolutionError('unavailable')
        state = states[0]
        note_root = state.get('note') if isinstance(state, dict) else None
        detail_map = note_root.get('noteDetailMap') if isinstance(note_root, dict) else None
        entry = detail_map.get(expected_id) if isinstance(detail_map, dict) else None
        note = entry.get('note') if isinstance(entry, dict) else None
        if not isinstance(note, dict) or not note:
            # Empty note / generic error page can mean private, deleted, risk,
            # missing token or login. No cause is promoted from missing content.
            raise ProviderResolutionError('unavailable')
        if 'noteId' in note and note['noteId'] != expected_id:
            raise ProviderResolutionError('unavailable')
        if not any(isinstance(note.get(k), str) and note[k].strip() for k in ('desc',)):
            # A populated known representation is affirmative readable content;
            # a title/ID/empty shell by itself never proves public access.
            if not _media_urls(note): raise ProviderResolutionError('unavailable')
        return note
    except ProviderResolutionError: raise
    except (ValueError, UnicodeError, RecursionError):
        raise ProviderResolutionError('unsupported') from None


def _read(fetcher, stage):
    fetcher.verify_representation(stage, 'text/html')
    root_fd = fetcher._root_fd(); fd = None
    try:
        fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        chunks = []; digest = hashlib.sha256(); size = 0
        while True:
            chunk = os.read(fd, min(65536, PAGE_LIMIT-size+1))
            if not chunk: break
            size += len(chunk)
            if size > PAGE_LIMIT: raise FetchError('size_limit')
            chunks.append(chunk); digest.update(chunk)
        if size != stage.bytes or digest.hexdigest() != stage.sha256 or fingerprint(os.fstat(fd)) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        return b''.join(chunks)
    finally:
        if fd is not None: os.close(fd)
        os.close(root_fd)


def _media_urls(note):
    values = []
    images = note.get('imageList')
    if isinstance(images, list):
        for image in images[:64]:
            if isinstance(image, dict):
                values.extend((('image',image.get('urlDefault')),('image',image.get('urlPre'))))
    video = note.get('video')
    media = video.get('media') if isinstance(video, dict) else None
    streams = media.get('stream') if isinstance(media, dict) else None
    if isinstance(streams, dict):
        for tracks in list(streams.values())[:16]:
            if not isinstance(tracks, list): continue
            for track in tracks[:64]:
                if isinstance(track, dict):
                    values.append(('video',track.get('masterUrl')))
                    backups = track.get('backupUrls')
                    if isinstance(backups, list): values.extend(('video',v) for v in backups[:8])
    rows = []; seen = set()
    for kind, raw in values:
        if not isinstance(raw, str): continue
        if raw.startswith('//'): raw = 'https:' + raw
        try:
            parsed = safe_url(raw, ephemeral=True)
            if parsed.scheme != 'https': continue
        except ValueError: continue
        for ext, (media_kind, mime) in _MEDIA.items():
            if parsed.path.lower().endswith(ext) and kind == media_kind and raw not in seen:
                rows.append((kind,mime,raw,ext[1:])); seen.add(raw); break
        if len(rows) == 63: break
    return rows


def _expiry(raw, start, end):
    for key, value in parse_qsl(safe_url(raw, ephemeral=True).query):
        if key.casefold() not in ('expires', 'expire', 'deadline'): continue
        if not re.fullmatch(r'[0-9]{1,16}', value): return None
        try:
            # Recognized standard epoch expiry is only a conservative cap.
            end = min(end, datetime.fromtimestamp(int(value), timezone.utc))
        except (ValueError, OverflowError, OSError): return None
    return end if start < end else None


def _title(value):
    if not isinstance(value, str): return None
    value = ' '.join(value.split())[:4096].rstrip()
    if not value or re.search(r'https?://|(?:token|secret|cookie|signature|password)\s*=', value, re.I): return None
    return value


class XiaohongshuProvider:
    def __init__(self, fetcher=None, locators=None, *, clock=None):
        self.fetcher = fetcher; self.locators = locators; self.clock = clock

    def can_handle(self, url):
        try: _input(url); return True
        except (ValueError, TypeError, UnicodeError): return False

    def resolve(self, url, host_ctx):
        if not isinstance(host_ctx, Mapping): raise ValueError('xiaohongshu_host_dependencies_required')
        fetcher = self.fetcher if self.fetcher is not None else host_ctx.get('fetcher')
        locators = self.locators if self.locators is not None else host_ctx.get('locators')
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('xiaohongshu_host_dependencies_required')
        clock = self.clock or host_ctx.get('clock', fetcher.clock)
        canonical, requested_id, clean = _input(url)
        start = clock(); deadline = start+timedelta(seconds=LINK_TTL_SECONDS)
        snapshot = start+timedelta(seconds=SHARE_TTL_SECONDS)
        provider_end = host_ctx.get('provider_expires_at')
        if provider_end is not None:
            provider_end = instant(provider_end)
            deadline = min(deadline,provider_end); snapshot = min(snapshot,provider_end)
        if deadline <= start: raise ProviderResolutionError('unavailable')
        guard = _PageTransport(fetcher.transport)
        reader = SecureFetcher(fetcher.root, resolver=fetcher.resolver, transport=guard, clock=clock,
                               max_bytes=min(fetcher.max_bytes,PAGE_LIMIT), max_redirects=fetcher.max_redirects,
                               deadline=fetcher.deadline)
        if reader.root_identity != fetcher.root_identity: raise ProviderResolutionError('unavailable')
        inspection = Candidate('inspect_page','web','text/html',None,'locator:inspection',deadline.isoformat())
        stage = None
        try:
            stage = reader.fetch(inspection,clean)
            final_canonical, final_id, final_url = _input(guard.final_url,redirect=True)
            if final_id is None or (requested_id is not None and requested_id != final_id):
                raise ProviderResolutionError('unavailable')
            note = _note(_read(reader,stage),final_id)
            current = clock()
            if current >= deadline: raise ProviderResolutionError('unavailable')
            rows = [('original_page','web','text/html',final_url,'html',deadline)]
            for index, (kind,mime,raw,extension) in enumerate(_media_urls(note),1):
                end = _expiry(raw,current,deadline)
                if end is not None: rows.append((f'{kind}-{index}',kind,mime,raw,extension,end))
            # No locator is minted while an inspection stage awaits cleanup.
            reader.discard(stage); stage = None
            candidates = tuple(Candidate(cid,kind,mime,final_id+'-'+cid+'.'+extension,
                                locators.issue(raw,end.isoformat()),end.isoformat())
                               for cid,kind,mime,raw,extension,end in rows)
            return LinkResolution('xiaohongshu',final_id,final_canonical,'web',_title(note.get('title')),
                                  None,None,'public',start.isoformat(),snapshot.isoformat(),candidates)
        except (ProviderResolutionError, FetchError) as error:
            # Observed HTTP evidence passes through as the very same FetchError.
            if isinstance(error, FetchError) and error.http_status is None:
                raise ProviderResolutionError('unavailable') from None
            raise
        except Exception:
            raise ProviderResolutionError('unsupported') from None
        finally:
            if stage is not None: reader.discard(stage)

    def validate_original(self, resolution, candidate, stage):
        """Bounded read-only parse of actual final HTML; no refetch or mutation."""
        try:
            if (type(resolution) is not LinkResolution or type(candidate) is not Candidate
                    or type(stage) is not VerifiedStage or not isinstance(self.fetcher,SecureFetcher)):
                raise ProviderResolutionError('unavailable')
            resolution.validate(); candidate.validate()
            canonical, identifier, _ = _input(resolution.canonical_url)
            if (resolution.source != 'xiaohongshu' or resolution.source_id != identifier
                    or resolution.canonical_url != canonical or resolution.kind != 'web'
                    or resolution.access != 'public' or candidate not in resolution.candidates
                    or candidate.candidate_id != 'original_page' or candidate.kind != 'web'
                    or candidate.mime != 'text/html' or candidate.original_name != identifier+'-original_page.html'):
                raise ProviderResolutionError('unavailable')
            _note(_read(self.fetcher,stage),identifier)
        except ProviderResolutionError: raise
        except Exception: raise ProviderResolutionError('unavailable') from None
        return None
