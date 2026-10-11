"""Anonymous Instagram page intake, using host-bound secure staging only.

Supported native page data: legacy window._sharedData PostPage.graphql and
RelayPrefetchedStreamCache __bbox.result.data.xig_polaris_media's non-gated
product. No API session/token bootstrap, cookies, login or OpenGraph access
inference. Missing/ambiguous access or gated pages remain unavailable. Direct
JPEG/PNG/MP4 representations only; WEBP, DASH, captions/comments as materials,
stories, profiles, short share links and newly changed schemas are unsupported.
See the synthetic fixture provenance for primary source references and limits.
"""
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import PurePosixPath
import re
import stat
from urllib.parse import parse_qsl

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, safe_url
from ..errors import ProviderResolutionError
from ..fetch import SecureFetcher, fingerprint
from ..locators import EphemeralLocators

_PAGE_LIMIT = 2 * 1024 * 1024
_PATH = re.compile(r'/(p|reel|reels|tv)/([A-Za-z0-9_-]{1,64})/?(?:embed/?)?\Z')
def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ProviderResolutionError('unavailable')
        result[key] = value
    return result


_MIMES = {'.jpg': ('image', 'image/jpeg'), '.jpeg': ('image', 'image/jpeg'),
          '.png': ('image', 'image/png'), '.mp4': ('video', 'video/mp4')}


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self.current = None
        self.sjs = False
    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.current = []
            self.sjs = 'data-sjs' in dict(attrs)
    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.current is not None:
            self.scripts.append((self.sjs, ''.join(self.current)))
            self.current = None


def _walk(value):
    """Bounded iterative traversal of JSON, never execute scripts."""
    stack = [(value, 0)]
    count = 0
    while stack:
        item, depth = stack.pop()
        count += 1
        if count > 20000 or depth > 64:
            raise ProviderResolutionError('unavailable')
        yield item
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)


def _get(value, *keys):
    for key in keys:
        if not isinstance(value, dict): return None
        value = value.get(key)
    return value


def _text(value):
    if not isinstance(value, str): return None
    value = ' '.join(value.split())
    if not value or len(value) > 4096 or any(ord(c) < 32 for c in value): return None
    return value


def _payload(page):
    parser = _Scripts()
    parser.feed(page)
    found = []
    for sjs, script in parser.scripts:
        match = re.match(r'^\s*window\._sharedData\s*=\s*', script)
        try:
            if match:
                root, end = json.JSONDecoder(object_pairs_hook=_unique_object).raw_decode(script, match.end())
                if script[end:].strip() not in ('', ';'):
                    raise ProviderResolutionError('unavailable')
                for _ in _walk(root): pass
                pages = _get(root, 'entry_data', 'PostPage')
                if isinstance(pages, list):
                    for post in pages:
                        media = _get(post, 'graphql', 'shortcode_media')
                        if isinstance(media, dict): found.append(('legacy', media))
            elif sjs:
                root = json.loads(script, object_pairs_hook=_unique_object)
                # Only a native Relay cache record can supply modern media data.
                for record in _walk(root):
                    if not (isinstance(record, list) and len(record) == 4
                            and record[0] == 'RelayPrefetchedStreamCache'):
                        continue
                    for box in _walk(record[3]):
                        media = _get(box, '__bbox', 'result', 'data', 'xig_polaris_media')
                        if isinstance(media, dict):
                            product = media.get('if_not_gated_logged_out')
                            if not isinstance(product, dict):
                                raise ProviderResolutionError('unavailable')
                            found.append(('modern', product))
        except (ValueError, RecursionError) as exc:
            if type(exc) is ProviderResolutionError: raise
            raise ProviderResolutionError('unavailable') from None
    if not found:
        # A login, generic removed/broken page or waiting message does not prove
        # private/deleted/rate-limited semantics. No DOM/text heuristic grants access.
        raise ProviderResolutionError('unavailable')
    first = found[0]
    if any(item != first for item in found[1:]):
        raise ProviderResolutionError('unavailable')
    return first


class InstagramProvider:
    """Host construction: InstagramProvider(existing_fetcher, bound_locators).

    Required dependencies are real SecureFetcher/EphemeralLocators, not a
    mock-only/default-unavailable backend. The default transport on the existing
    fetcher is native pinned HTTP. Context is host-owned and never configures
    transport, access, headers or credentials in this leaf.
    """
    def __init__(self, fetcher, locators, *, clock=None):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('instagram_host_dependencies_required')
        self.fetcher, self.locators = fetcher, locators
        self.clock = clock or fetcher.clock
        # Reuse the host's exact DNS/transport/hop policy, with a smaller page
        # staging limit. Media byte acquisition remains the service's fetcher.
        self.page_fetcher = SecureFetcher(fetcher.root, resolver=fetcher.resolver,
                                         transport=fetcher.transport, clock=self.clock,
                                         max_bytes=min(_PAGE_LIMIT, fetcher.max_bytes),
                                         max_redirects=fetcher.max_redirects,deadline=fetcher.deadline)

    @staticmethod
    def canonicalize(url):
        if type(url) is not str: raise ValueError('instagram_url_unsupported')
        parsed = safe_url(url)
        if parsed.hostname not in ('instagram.com', 'www.instagram.com') or parsed.port is not None:
            raise ValueError('instagram_url_unsupported')
        match = _PATH.fullmatch(parsed.path)
        if match is None: raise ValueError('instagram_url_unsupported')
        section, shortcode = match.groups()
        if section == 'reels': section = 'reel'
        return f'https://www.instagram.com/{section}/{shortcode}/', shortcode

    def can_handle(self, url):
        try:
            self.canonicalize(url)
            return True
        except (ValueError, TypeError):
            return False

    def _page(self, url, now):
        candidate = Candidate('page', 'web', 'text/html', None, 'locator:instagram-page',
                              (now + timedelta(seconds=LINK_TTL_SECONDS)).isoformat())
        stage = self.page_fetcher.fetch(candidate, url)
        # Staging is read through the pinned private directory and checked against
        # the exact streamed bytes; symlink/replacement races cannot become page data.
        fd = root_fd = None
        try:
            self.page_fetcher.verify(stage)
            root_fd = self.page_fetcher._root_fd()
            fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
                raise ProviderResolutionError('unavailable')
            chunks, size, digest = [], 0, hashlib.sha256()
            while True:
                chunk = os.read(fd, 65536)
                if not chunk: break
                size += len(chunk)
                if size > _PAGE_LIMIT: raise ProviderResolutionError('unavailable')
                chunks.append(chunk)
                digest.update(chunk)
            if digest.hexdigest() != stage.sha256 or fingerprint(os.fstat(fd)) != stage.fingerprint:
                raise ProviderResolutionError('unavailable')
            self.page_fetcher.verify(stage)
            try: return b''.join(chunks).decode('utf-8-sig')
            except UnicodeError: raise ProviderResolutionError('unavailable') from None
        finally:
            if fd is not None: os.close(fd)
            if root_fd is not None: os.close(root_fd)
            self.page_fetcher.discard(stage)

    def _representation(self, url, expected_kind, now):
        if not isinstance(url, str): return None, 'unavailable'
        try:
            parsed = safe_url(url, ephemeral=True)
            host = parsed.hostname
            if (parsed.scheme != 'https' or parsed.port not in (None, 443)
                    or not any(host.endswith('.' + domain) for domain in ('cdninstagram.com', 'fbcdn.net'))):
                return None, 'unavailable'
            suffix = PurePosixPath(parsed.path).suffix.lower()
            kind, mime = _MIMES.get(suffix, (None, None))
            if kind != expected_kind: return None, 'unsupported'
            end = now + timedelta(seconds=LINK_TTL_SECONDS)
            # Instagram CDN oe is a hexadecimal Unix expiry; unknown/malformed
            # signed expiry is refused rather than extending a provider deadline.
            expiry = [value for key, value in parse_qsl(parsed.query) if key == 'oe']
            if expiry:
                if len(expiry) != 1 or re.fullmatch(r'[0-9a-fA-F]{1,16}', expiry[0]) is None:
                    return None, 'unavailable'
                end = min(end, datetime.fromtimestamp(int(expiry[0], 16), timezone.utc))
            if end <= now: return None, 'unavailable'
            return (url, kind, mime, suffix, end.isoformat()), None
        except (ValueError, TypeError, OverflowError, OSError):
            return None, 'unavailable'

    def resolve(self, url, host_ctx):
        if not isinstance(host_ctx, Mapping): raise ValueError('instagram_host_context_required')
        canonical, shortcode = self.canonicalize(url)
        now = self.clock()
        schema, media = _payload(self._page(canonical, now))
        identity = media.get('shortcode' if schema == 'legacy' else 'code')
        if type(identity) is not str or identity != shortcode:
            raise ProviderResolutionError('unavailable')
        account = media.get('owner' if schema == 'legacy' else 'user')
        private = _get(account, 'is_private')
        if private is True: raise ProviderResolutionError('private')
        if private is not False: raise ProviderResolutionError('unavailable')
        specs, seen = [], set()
        omissions = set()
        def add(raw, kind):
            spec, reason = self._representation(raw, kind, now)
            if spec is None:
                omissions.add(reason)
                return
            if spec[0] not in seen:
                seen.add(spec[0])
                specs.append(spec)
        if schema == 'legacy':
            nodes = [media]
            if media.get('__typename') == 'GraphSidecar':
                edges = _get(media, 'edge_sidecar_to_children', 'edges')
                if not isinstance(edges, list): raise ProviderResolutionError('unsupported')
                nodes = [_get(edge, 'node') for edge in edges]
            for node in nodes:
                if not isinstance(node, dict):
                    omissions.add('unsupported')
                    continue
                child_private = _get(node, 'owner', 'is_private')
                if child_private is not None and child_private is not False:
                    raise ProviderResolutionError('unavailable')
                typename = node.get('__typename')
                if typename == 'GraphVideo':
                    add(node.get('video_url'), 'video')
                    add(node.get('display_url'), 'image')
                elif typename == 'GraphImage': add(node.get('display_url'), 'image')
                else: omissions.add('unsupported')
            caption_edges = _get(media, 'edge_media_to_caption', 'edges')
            title = _text(_get(caption_edges[0], 'node', 'text')) if isinstance(caption_edges, list) and caption_edges else None
        else:
            nodes = media.get('carousel_media') if media.get('media_type') == 8 else [media]
            if not isinstance(nodes, list): raise ProviderResolutionError('unsupported')
            for node in nodes:
                if not isinstance(node, dict) or type(node.get('media_type')) is not int or node['media_type'] not in (1, 2):
                    omissions.add('unsupported')
                    continue
                child_private = _get(node, 'user', 'is_private')
                if child_private is not None and child_private is not False:
                    raise ProviderResolutionError('unavailable')
                if node['media_type'] == 2:
                    versions = node.get('video_versions')
                    if isinstance(versions, list):
                        for row in versions: add(_get(row, 'url'), 'video')
                    if node.get('video_dash_manifest'): omissions.add('unsupported')
                images = _get(node, 'image_versions2', 'candidates')
                if isinstance(images, list):
                    for row in images: add(_get(row, 'url'), 'image')
            title = _text(_get(media, 'caption', 'text'))
        if not specs:
            # Expired/unsafe/missing locators do not prove deletion or denial.
            if omissions == {'unsupported'}:
                raise ProviderResolutionError('unsupported')
            raise ProviderResolutionError('unavailable')
        if len(specs) > 64: raise ProviderResolutionError('unsupported')
        published = None
        timestamp = media.get('taken_at_timestamp' if schema == 'legacy' else 'taken_at')
        if type(timestamp) is int:
            try: published = datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
            except (ValueError, OverflowError, OSError): pass
        # Validate everything before issuing vault locators. Resolution never
        # contains raw media URLs, byte digests, credentials or a MaterialRef.
        candidates = tuple(Candidate(f'media-{index}', kind, mime, f'{shortcode}-{index}{suffix}',
                                     f'locator:instagram-{index}', end)
                           for index, (_, kind, mime, suffix, end) in enumerate(specs, 1))
        resolution = LinkResolution('instagram', shortcode, canonical,
                                    'video' if any(c.kind == 'video' for c in candidates) else 'image',
                                    title, _text(_get(account, 'username')), published, 'public',
                                    now.isoformat(), (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), candidates)
        resolution.validate()
        issued = tuple(replace(candidate, locator=self.locators.issue(spec[0], candidate.expires_at))
                       for candidate, spec in zip(candidates, specs))
        return replace(resolution, candidates=issued)
