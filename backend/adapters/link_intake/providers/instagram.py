"""Anonymous Instagram page intake, using host-bound secure staging only.

Supported native page data: legacy window._sharedData PostPage.graphql and
RelayPrefetchedStreamCache __bbox.result.data.xig_polaris_media's non-gated
product. No API session/token bootstrap, cookies, login or OpenGraph access
inference. Missing/ambiguous access or gated pages remain unavailable. Native
caption snapshots and ordered JPEG/PNG/WEBP/GIF/MP4 originals are supported;
video previews are covers. DASH-only, comments, stories, profiles, short share
links and newly changed schemas remain unresolved, with conservative receipts.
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
from ..fetch import SecureFetcher, FetchError, fingerprint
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
          '.png': ('image', 'image/png'), '.webp': ('image','image/webp'),
          '.gif': ('image','image/gif'), '.mp4': ('video', 'video/mp4')}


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
        self.page_fetcher = SecureFetcher(fetcher.root, resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None),
                                         transport=fetcher.transport, clock=self.clock,
                                         max_bytes=min(_PAGE_LIMIT, fetcher.max_bytes),
                                         max_redirects=fetcher.max_redirects,deadline=fetcher.deadline)
        self.page_fetcher.cancel_event = getattr(fetcher, 'cancel_event', None)
        self.page_fetcher.root_identity=fetcher.root_identity
        os.close(self.page_fetcher._root_fd())
        self._pending_page=None;self._capture_requested=False;self._last_page_bytes=None;self._resolved_content=None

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
        self.page_fetcher.deadline=self.fetcher.deadline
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
            self._last_page_bytes=b''.join(chunks)
            try:
                text=self._last_page_bytes.decode('utf-8-sig')
                if self._capture_requested:self._pending_page=stage
                return text
            except UnicodeError: raise ProviderResolutionError('unavailable') from None
        finally:
            if fd is not None: os.close(fd)
            if root_fd is not None: os.close(root_fd)
            if self._pending_page is not stage:self.page_fetcher.discard(stage)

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
        from ..instagram_content import parse_original
        canonical, shortcode = self.canonicalize(url)
        now = self.clock();self._capture_requested=host_ctx.get('capture_original') is True
        self._pending_page=None;self._last_page_bytes=None;self._resolved_content=None
        try:
            self._page(canonical,now)
            plan=parse_original(self._last_page_bytes,shortcode)
            self.fetcher._check_deadline()
            specs=[];gaps=[]
            # Source positions remain distinct even for identical URL/bytes.
            for asset in sorted(plan['assets'],key=lambda a:a['role']=='cover'):
                spec,reason=self._representation(asset['url'],asset['kind'],now)
                if spec is None:gaps.append('original_media_unavailable' if asset['role']=='content' else 'cover_unavailable');continue
                if len(specs)>=(63 if self._capture_requested else 64):
                    gaps.append('candidate_contract_limit');continue
                raw,kind,mime,suffix,end=spec
                candidate=Candidate(asset['candidate_id'],kind,mime,shortcode+'-'+asset['asset_id']+suffix,'locator:pending',end)
                specs.append((candidate,raw))
            if self._capture_requested:
                end=(now+timedelta(seconds=LINK_TTL_SECONDS)).isoformat()
                source=Candidate('original_page','web','text/html',shortcode+'-original_page.html','locator:pending',end)
                specs.insert(0,(source,canonical))
            if not specs:raise ProviderResolutionError('unsupported' if 'unsupported_original_mime' in plan['missing_reasons'] else 'unavailable')
            published=None
            if type(plan['published_at']) is int:
                try:published=datetime.fromtimestamp(plan['published_at'],timezone.utc).isoformat()
                except (ValueError,OverflowError,OSError):pass
            resolution=LinkResolution('instagram',shortcode,canonical,'web' if self._capture_requested else
                'video' if any(c.kind=='video' for c,_ in specs) else 'image',_text(plan['caption']),_text(plan['author']),
                published,'public',now.isoformat(),(now+timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(),tuple(c for c,_ in specs))
            resolution.validate()
            self.fetcher._check_deadline()
            issued=tuple(replace(c,locator=self.locators.issue(raw,c.expires_at)) for c,raw in specs)
            resolution=replace(resolution,candidates=issued)
            if self._capture_requested:
                self.fetcher.bind_capture(issued[0],canonical,self._pending_page);self._pending_page=None
            plan['missing_reasons']=list(dict.fromkeys(plan['missing_reasons']+gaps))
            self._resolved_content=(resolution,plan)
            return resolution
        except (ProviderResolutionError,FetchError):raise
        except (ValueError,TypeError,KeyError):raise ProviderResolutionError('unavailable') from None
        finally:
            if self._pending_page is not None:self.page_fetcher.discard(self._pending_page);self._pending_page=None
            self._capture_requested=False

    def _original_bytes(self,stage):
        self.fetcher.verify(stage);root_fd=self.fetcher._root_fd()
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:raise ValueError('staged_file_changed')
                body=stream.read(_PAGE_LIMIT+1)
                if fingerprint(os.fstat(stream.fileno()))!=stage.fingerprint:raise ValueError('staged_file_changed')
            if len(body)!=stage.bytes or len(body)>_PAGE_LIMIT or hashlib.sha256(body).hexdigest()!=stage.sha256:raise ValueError('staged_file_changed')
            self.fetcher.verify(stage);return body
        finally:os.close(root_fd)

    def describe_candidates(self,resolution):
        plan=self.content_plan(resolution)
        roles={a['candidate_id']:a['role'] for a in plan['assets']} if plan else {}
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id=='original_page' else roles.get(c.candidate_id,'content'),priority=100)
                for c in resolution.candidates}

    def content_plan(self,resolution):
        import copy
        return copy.deepcopy(self._resolved_content[1]) if self._resolved_content and self._resolved_content[0]==resolution else None

    def describe_auxiliary(self,info,requested_url):
        from ..instagram_content import describe
        return describe(info,requested_url)

    def original_expectations(self,resolution,candidate):
        plan=self.content_plan(resolution)
        asset=next((a for a in plan['assets'] if a['candidate_id']==candidate.candidate_id),None) if plan else None
        if asset is None:return None
        return dict(audio_expected=asset.get('audio_expected'),expected_duration=asset.get('duration'),
            expected_width=asset.get('width'),expected_height=asset.get('height'))

    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='original_page':return None
        if candidate not in resolution.candidates or resolution.source!='instagram':raise ValueError('instagram_original_binding_invalid')
        captured=self.content_plan(resolution)
        if captured is None or captured['source_snapshot_sha256']!=stage.sha256:
            raise ValueError('instagram_original_binding_invalid')
        from ..instagram_content import original_completeness
        description=original_completeness(self._original_bytes(stage),resolution.source_id)
        description['missing_reasons']=list(dict.fromkeys(description['missing_reasons']+captured['missing_reasons']))
        return description

    def validate_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='original_page':return None
        self.describe_original(resolution,candidate,stage)
        return None
