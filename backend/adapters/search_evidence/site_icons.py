"""Host-only, scoped website favicon retrieval for source presentation.

Use the existing authenticated source-reference projection, not a model tool or
a client-supplied URL. No credential loader, browser cookies, third-party logo
proxy or new database. This adapter requires an explicit current host grant.
"""
from __future__ import annotations
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
from threading import RLock
from urllib.parse import urljoin, urlsplit
import base64
import hashlib
import ipaddress
import math
import os
import re
import stat
import tempfile
import time

from adapters.link_intake.contracts import Candidate
from adapters.link_intake.fetch import SecureFetcher
from .ref_binding import normalize_scope

MAX_HTML = 512 * 1024
MAX_ICON = 256 * 1024
MAX_PNG = 32 * 1024
MAX_CANDIDATES = 3
ICON_SIZE = (64, 64)
RASTER_FORMATS = ('ICO', 'PNG', 'JPEG', 'WEBP', 'GIF')
POSITIVE_TTL_SECONDS = 86400
NEGATIVE_TTL_SECONDS = 900
_SHA256_HEX_RE = re.compile(r'^[a-f0-9]{64}$')


def https_origin(source_url):
    """Only the public origin; never transmit a source path, query or credentials."""
    try:
        if not isinstance(source_url, str) or len(source_url) > 4096:
            return None
        if any(c.isspace() or ord(c) < 32 for c in source_url) or chr(92) in source_url:
            return None
        u = urlsplit(source_url)
        if u.scheme not in ('https', 'http') or u.username or u.password:
            return None
        if u.port not in (None, 80, 443) or not u.hostname:
            return None
        host = u.hostname.rstrip('.').encode('idna').decode('ascii').lower()
        try:
            ipaddress.ip_address(host)
            return None
        except ValueError:
            pass
        if len(host) > 253 or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host):
            return None
        labels = host.split('.')
        if len(labels) < 2 or any(not x or len(x) > 63 or x.startswith('-') or x.endswith('-') for x in labels):
            return None
        if labels[-1] in {'local', 'localhost', 'internal', 'test', 'example', 'invalid', 'onion'}:
            return None
        return 'https://' + host
    except (ValueError, UnicodeError):
        return None


def same_host_icon_url(href, page_url, origin):
    if not isinstance(href, str) or not href.strip() or len(href) > 2048:
        return None
    if any(c.isspace() or ord(c) < 32 for c in href) or chr(92) in href:
        return None
    try:
        url = urljoin(page_url, href)
        p = urlsplit(url)
        if p.scheme != 'https' or p.username or p.password or p.query or p.fragment:
            return None
        if p.port not in (None, 443) or https_origin(url) != origin:
            return None
        return url
    except ValueError:
        return None


class _IconLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_head = False
        self.head_done = False
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'head' and not self.head_done:
            self.in_head = True
        if tag == 'body':
            self.in_head = False
            self.head_done = True
        if tag != 'link' or not self.in_head or len(self.links) >= 24:
            return
        a = dict(attrs)
        rel = set((a.get('rel') or '').lower().split())
        if 'icon' in rel or 'apple-touch-icon' in rel or 'apple-touch-icon-precomposed' in rel:
            self.links.append((0 if 'icon' in rel else 1, a.get('href')))

    def handle_endtag(self, tag):
        if tag == 'head':
            self.in_head = False
            self.head_done = True


def icon_candidates(html, page_url, origin):
    """Return bounded same-origin icon candidates; ignore base and active content."""
    parser = _IconLinks()
    if isinstance(html, bytes) and len(html) <= MAX_HTML:
        try:
            parser.feed(html.decode('utf-8', errors='replace'))
            parser.close()
        except (ValueError, AssertionError):
            pass
    out = []
    for _, href in sorted(parser.links, key=lambda row: row[0]):
        url = same_host_icon_url(href, page_url, origin)
        if url and url not in out:
            out.append(url)
        if len(out) >= MAX_CANDIDATES:
            break
    fallback = origin + '/favicon.ico'
    if fallback not in out:
        out.append(fallback)
    return out


def normalized_png(raw):
    """Decode a bounded raster, strip metadata, resize; never serve remote SVG."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ICON:
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(BytesIO(raw), formats=RASTER_FORMATS) as im:
            if not (0 < im.width <= 1024 and 0 < im.height <= 1024):
                return None
            im.seek(0)
            image = im.convert('RGBA')
            image.thumbnail(ICON_SIZE, Image.Resampling.LANCZOS)
            clean = Image.new('RGBA', ICON_SIZE)
            clean.paste(image, ((ICON_SIZE[0] - image.width) // 2, (ICON_SIZE[1] - image.height) // 2))
            output = BytesIO()
            clean.save(output, format='PNG')
            png = output.getvalue()
        return png if 0 < len(png) <= MAX_PNG else None
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return None


def _host_sha256(host: str) -> str:
    return hashlib.sha256(host.encode('ascii')).hexdigest()


def _entry_is_fresh(entry, now):
    expiry = entry.get('expires_at') if isinstance(entry, dict) else None
    return type(expiry) in (float, int) and math.isfinite(expiry) and expiry > now


def _atomic_write_bytes(dest: Path, data: bytes, mode: int = 0o600) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(dest.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix='.tmp-icon-', dir=dest.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dest)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class PublicSiteIconResolver:
    """A bounded, host-owned presentation cache; authority checked even on hits.

    Instantiate on the existing authorized source UI host. The callback must
    enforce current scoped public-web egress permission for the requested origin,
    not merely trust a model field. Never expose resolve() as arbitrary URL RPC.
    """
    def __init__(self, *, registry, staging_root, current_public_authority,
                 capacity=256, max_inflight=4, clock=time.monotonic,
                 wall_clock=time.time, cache_dir=None, cache_url_prefix=None):
        if not callable(current_public_authority):
            raise ValueError('current_public_authority_required')
        if not 1 <= capacity <= 1024 or not 1 <= max_inflight <= 8:
            raise ValueError('invalid_icon_limits')
        self.registry = registry
        self.staging_root = Path(staging_root)
        self.authority = current_public_authority
        self.capacity = capacity
        self.max_inflight = max_inflight
        self.clock = clock
        self.wall_clock = wall_clock
        self.cache_dir = Path(cache_dir).resolve() if cache_dir is not None else None
        self.cache_url_prefix = cache_url_prefix.rstrip('/') if isinstance(cache_url_prefix, str) and cache_url_prefix.strip() else None
        self.cache = OrderedDict()
        self.inflight = set()
        self.lock = RLock()

    def _binding(self, ref, scope):
        try:
            record = self.registry.resolve_ref(ref, scope=scope, return_unverified=True)
            if not isinstance(record, dict) or record.get('kind') != 'source':
                return None, None
            if record.get('verified') is not True or record.get('unverified') is True or record.get('status') != 'active':
                return None, None
            origin = https_origin(record.get('source_url'))
            if not origin or self.authority(scope, origin) is not True:
                return None, None
            return record, origin
        except Exception:
            return None, None

    def _format_icon_payload(self, host: str, png: bytes | None, digest: str | None = None) -> dict | None:
        if png is None and digest is None:
            return None
        if self.cache_dir is not None and self.cache_url_prefix is not None and digest:
            return {
                'favicon_host': host,
                'cached_favicon_url': f'{self.cache_url_prefix}/{digest}.png',
            }
        if png is None:
            return None
        return {
            'favicon_host': host,
            'cached_favicon_url': 'data:image/png;base64,' + base64.b64encode(png).decode('ascii'),
        }

    def _index_path(self) -> Path:
        return self.cache_dir / 'index.json'

    def _load_index(self) -> dict:
        if self.cache_dir is None:
            return {'entries': {}}
        path = self._index_path()
        if not path.is_file() or path.is_symlink():
            return {'entries': {}}
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict) and isinstance(data.get('entries'), dict):
                return data
        except Exception:
            pass
        return {'entries': {}}

    def _save_index(self, index: dict) -> None:
        if self.cache_dir is None:
            return
        payload = json.dumps(index, ensure_ascii=False, indent=2).encode('utf-8')
        _atomic_write_bytes(self._index_path(), payload, mode=0o600)

    def _read_disk_cache(self, host: str):
        """Return `(value_dict_or_None, cache_hit_bool)` from persistent `cache_dir`."""
        digest = _host_sha256(host)
        with self.lock:
            entry = self._load_index()['entries'].get(digest)
            if not _entry_is_fresh(entry, self.wall_clock()):
                return None, False
            if entry.get('status') == 'miss':
                return None, True
            if entry.get('status') == 'ok':
                png = self._read_png_file(digest)
                if png is not None:
                    return self._format_icon_payload(host, png, digest=digest), True
        return None, False

    def _read_png_file(self, digest: str) -> bytes | None:
        try:
            from PIL import Image
        except ImportError:
            return None
        try:
            fd = os.open(self.cache_dir / f'{digest}.png', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as fh:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PNG:
                    return None
                raw = fh.read(MAX_PNG + 1)
            if len(raw) != info.st_size:
                return None
            with Image.open(BytesIO(raw), formats=('PNG',)) as image:
                if image.size != ICON_SIZE or image.mode != 'RGBA':
                    return None
                image.verify()
            return raw
        except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
            return None

    def read_cached_png(self, digest: str) -> bytes | None:
        """Read only an unexpired indexed PNG from the private cache."""
        if self.cache_dir is None or not _SHA256_HEX_RE.fullmatch(digest):
            return None
        with self.lock:
            entry = self._load_index()['entries'].get(digest)
            if _entry_is_fresh(entry, self.wall_clock()) and entry.get('status') == 'ok':
                return self._read_png_file(digest)
        return None

    def _write_disk_cache(self, host: str, origin: str, png: bytes | None) -> dict | None:
        if self.cache_dir is None:
            return self._format_icon_payload(host, png)
        digest = _host_sha256(host)
        now_wall = float(self.wall_clock())
        with self.lock:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.cache_dir, 0o700)
            except OSError:
                pass
            index = self._load_index()
            entries = index['entries']
            # Prune expired entries first
            expired = [key for key, entry in entries.items() if not _entry_is_fresh(entry, now_wall)]
            for k in expired:
                entries.pop(k, None)
                if _SHA256_HEX_RE.fullmatch(k):
                    try:
                        (self.cache_dir / f'{k}.png').unlink(missing_ok=True)
                    except OSError:
                        pass

            png_path = self.cache_dir / f'{digest}.png'
            if png is not None:
                _atomic_write_bytes(png_path, png, mode=0o600)
                entries[digest] = {
                    'host': host,
                    'origin': origin,
                    'status': 'ok',
                    'filename': f'{digest}.png',
                    'expires_at': now_wall + POSITIVE_TTL_SECONDS,
                    'updated_at': now_wall,
                }
            else:
                try:
                    png_path.unlink(missing_ok=True)
                except OSError:
                    pass
                entries[digest] = {
                    'host': host,
                    'origin': origin,
                    'status': 'miss',
                    'filename': None,
                    'expires_at': now_wall + NEGATIVE_TTL_SECONDS,
                    'updated_at': now_wall,
                }

            while len(entries) > self.capacity:
                oldest_key = min(
                    entries.keys(),
                    key=lambda k: float((entries.get(k) or {}).get('updated_at', 0)),
                )
                entries.pop(oldest_key, None)
                if _SHA256_HEX_RE.fullmatch(oldest_key):
                    try:
                        (self.cache_dir / f'{oldest_key}.png').unlink(missing_ok=True)
                    except OSError:
                        pass
            self._save_index(index)
            return self._format_icon_payload(host, png, digest=digest) if png is not None else None

    def _persist_value_to_disk(self, origin: str, value: dict | None) -> dict | None:
        host = urlsplit(origin).hostname
        if self.cache_dir is None:
            return value
        if value is None:
            return self._write_disk_cache(host, origin, None)
        url = value.get('cached_favicon_url') if isinstance(value, dict) else None
        if isinstance(url, str) and url.startswith('data:image/png;base64,'):
            try:
                png = base64.b64decode(url.split(',', 1)[1], validate=True)
                return self._write_disk_cache(host, origin, png)
            except Exception:
                return value
        return value

    def _fetch(self, url, origin, *, deadline, maximum, cancel_event):
        host = urlsplit(origin).hostname
        self.staging_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.staging_root, 0o700)
        except OSError:
            pass
        with tempfile.TemporaryDirectory(prefix='site-icon-', dir=self.staging_root) as directory:
            fetcher = SecureFetcher(directory, max_bytes=maximum, max_redirects=3,
                                    deadline=deadline, cancel_event=cancel_event)
            candidate = Candidate('site-icon', 'web', 'application/octet-stream', None,
                                  'locator:siteicon',
                                  (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat())
            stage = fetcher.fetch(candidate, url, allowed_hosts=(host,))
            fetcher.verify(stage)
            fd = os.open(Path(directory) / stage.name, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as file:
                raw = file.read(maximum + 1)
            if len(raw) != stage.bytes or hashlib.sha256(raw).hexdigest() != stage.sha256:
                return None, None
            if len(raw) > maximum or https_origin(stage.effective_url) != origin:
                return None, None
            return raw, stage.effective_url

    def _retrieve_origin(self, origin, *, check_allowed, cancel_event):
        # One shared deadline for DNS, HTML and all icon candidates.
        deadline = time.monotonic() + 5
        html, page = b'', origin + '/'
        try:
            if check_allowed():
                raw, effective = self._fetch(page, origin, deadline=deadline,
                                             maximum=MAX_HTML, cancel_event=cancel_event)
                if raw is not None:
                    html, page = raw, effective
        except Exception:
            pass
        for url in icon_candidates(html, page, origin):
            if time.monotonic() >= deadline or not check_allowed():
                break
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                raw, _ = self._fetch(url, origin, deadline=deadline,
                                     maximum=MAX_ICON, cancel_event=cancel_event)
                png = normalized_png(raw)
                if png is not None:
                    return {
                        'favicon_host': urlsplit(origin).hostname,
                        'cached_favicon_url': 'data:image/png;base64,' + base64.b64encode(png).decode('ascii'),
                    }
            except Exception:
                continue
        return None

    def _retrieve(self, ref, scope, origin, *, cancel_event):
        return self._retrieve_origin(
            origin,
            check_allowed=lambda: self._binding(ref, scope)[1] == origin,
            cancel_event=cancel_event,
        )

    def _resolve_cached(self, *, key, host, origin, check_allowed, retrieve_fn, cancel_event):
        if cancel_event is not None and cancel_event.is_set():
            return None
        with self.lock:
            entry = self.cache.get(key)
            if entry is not None and entry[0] > self.clock():
                self.cache.move_to_end(key)
                value = entry[1]
                hit = True
            else:
                hit = False
                self.cache.pop(key, None)
                if key in self.inflight or len(self.inflight) >= self.max_inflight:
                    return None
                self.inflight.add(key)
        if hit:
            return dict(value) if value is not None and check_allowed() else None
        try:
            if self.cache_dir is not None:
                disk_val, disk_hit = self._read_disk_cache(host)
                if disk_hit:
                    if not check_allowed() or (cancel_event is not None and cancel_event.is_set()):
                        return None
                    return dict(disk_val) if disk_val is not None else None

            value = retrieve_fn()
            if not check_allowed() or (cancel_event is not None and cancel_event.is_set()):
                return None
            value = self._persist_value_to_disk(origin, value)
            # Persistent entries already carry an expiry and may be evicted by another scope.
            if self.cache_dir is None:
                with self.lock:
                    self.cache[key] = (self.clock() + (POSITIVE_TTL_SECONDS if value else NEGATIVE_TTL_SECONDS), value)
                    self.cache.move_to_end(key)
                    while len(self.cache) > self.capacity:
                        self.cache.popitem(last=False)
            return dict(value) if value is not None else None
        finally:
            with self.lock:
                self.inflight.discard(key)

    def resolve(self, ref, *, scope, cancel_event=None):
        scope = normalize_scope(scope)
        record, origin = self._binding(ref, scope)
        if record is None:
            return None
        host = urlsplit(origin).hostname
        return self._resolve_cached(
            key=(*scope.session_key, origin),
            host=host,
            origin=origin,
            check_allowed=lambda: self._binding(ref, scope)[1] == origin,
            retrieve_fn=lambda: self._retrieve(ref, scope, origin, cancel_event=cancel_event),
            cancel_event=cancel_event,
        )

    def resolve_url(self, source_url, *, scope, cancel_event=None):
        """Authenticated host-side resolution for an arbitrary public HTTPS search result URL."""
        scope = normalize_scope(scope)
        origin = https_origin(source_url)
        if not origin or self.authority(scope, origin) is not True:
            return None
        host = urlsplit(origin).hostname
        return self._resolve_cached(
            key=(*scope.session_key, origin),
            host=host,
            origin=origin,
            check_allowed=lambda: self.authority(scope, origin) is True,
            retrieve_fn=lambda: self._retrieve_origin(
                origin,
                check_allowed=lambda: self.authority(scope, origin) is True,
                cancel_event=cancel_event,
            ),
            cancel_event=cancel_event,
        )

    def for_presentation(self, ref, *, scope, cancel_event=None):
        """Return only current authorized source presentation; keep image out of model context."""
        scope = normalize_scope(scope)
        record, origin = self._binding(ref, scope)
        if record is None:
            return None
        icon = self.resolve(ref, scope=scope, cancel_event=cancel_event)
        current, current_origin = self._binding(ref, scope)
        if current is None or current_origin != origin:
            return None
        return {**current, **(icon or {})}
