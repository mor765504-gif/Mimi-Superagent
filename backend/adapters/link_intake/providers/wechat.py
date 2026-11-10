"""Public WeChat wire originals plus pure full-body/offline derivation helpers.

Host constructs WeChatProvider(secure_fetcher, bound_locators, clock=clock), then
ProviderRegistry({'wechat': provider}); no registry/export edit is needed.
Shape references and synthetic/live distinctions: tests/fixtures/wechat/PROVENANCE.md.
No account/API/signature mining, JS execution, proxy or alternative HTTP client.
HTML is the full fetched original, not a generated text/JSON representation.
Images are optional hints, verified only after service fetch/Core adoption.
The host-only capture path uses a per-hop identity-bound page reader and transfers
the real stage via bind_capture; the legacy refetch path retains its strict gate.
Audio/video/forwarded originals and HTTP200 private/rate semantics remain OPEN.
Unknown and verification pages fail conservatively as unavailable.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import os
import re
import stat
from urllib.parse import parse_qsl, urlencode, urlsplit

from ..contracts import Candidate, LinkResolution, safe_url, SHARE_TTL_SECONDS
from ..errors import ProviderResolutionError
from ..fetch import SecureFetcher, FetchError, fingerprint, private_root, open_transport
from ..locators import EphemeralLocators
from ..wechat_content import parse_original, to_markdown, original_completeness, render_offline
from ..xhs_backend import probe_image

PAGE_LIMIT = 8 * 1024 * 1024
CANDIDATE_TTL = 600  # Host policy, not a claimed WeChat signed-URL expiry.
_IMAGE_MIMES = {'png': 'image/png', 'jpeg': 'image/jpeg', 'jpg': 'image/jpeg',
                'gif': 'image/gif', 'webp': 'image/webp'}
_VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                   'link', 'meta', 'param', 'source', 'track', 'wbr'))
_INERT = frozenset(('script', 'style', 'noscript', 'template'))
_CONTROLS = frozenset(('form', 'button', 'select', 'textarea'))
_TIME = re.compile(r'\bvar\s+(?:create_time|ct)\s*=\s*([\'"]?)([0-9]{1,12})\1\s*;')

class _ContentTransport:
    """Capture identity binds every public redirect to the requested article."""
    def __init__(self,transport,expected):self.transport=transport;self.expected=expected
    def open_with_deadline(self,url,addresses,*,deadline):return self.open(url,addresses,deadline=deadline)
    def open(self,url,addresses,*,deadline=None):
        try:
            if _identity(url)!=self.expected:raise ValueError()
        except ValueError:raise FetchError('page_target_refused') from None
        return open_transport(self.transport,url,addresses,deadline)


def _identity(url):
    """Only article identities; drop tracking, never mine signed parameters."""
    if not isinstance(url, str):
        raise ValueError('unsupported_article_url')
    parsed = urlsplit(url)
    if parsed.fragment not in ('', 'wechat_redirect'):
        raise ValueError('unsupported_article_url')
    clean = parsed._replace(fragment='').geturl()
    safe_url(clean)  # Reject credentials BEFORE dropping unknown query keys.
    if parsed.scheme != 'https' or parsed.hostname != 'mp.weixin.qq.com' or parsed.port not in (None, 443):
        raise ValueError('unsupported_article_url')
    pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=64)
    short = re.fullmatch(r'/s/([A-Za-z0-9_-]{1,128})/?', parsed.path)
    if short:
        article_id = short[1]
        return 'https://mp.weixin.qq.com/s/' + article_id, article_id
    if parsed.path not in ('/s', '/s/'):
        raise ValueError('unsupported_article_url')
    fields = {}
    for key, value in pairs:
        if key in ('__biz', 'mid', 'idx', 'sn'):
            if key in fields:
                raise ValueError('ambiguous_article_url')
            fields[key] = value
    if (set(fields) != {'__biz', 'mid', 'idx', 'sn'}
            or not re.fullmatch(r'[A-Za-z0-9+/=_-]{1,256}', fields['__biz'])
            or not re.fullmatch(r'[0-9]{1,20}', fields['mid'])
            or not re.fullmatch(r'[0-9]{1,10}', fields['idx'])
            or not re.fullmatch(r'[0-9a-fA-F]{1,64}', fields['sn'])):
        raise ValueError('unsupported_article_url')
    query = urlencode([(key, fields[key]) for key in ('__biz', 'mid', 'idx', 'sn')])
    return 'https://mp.weixin.qq.com/s?' + query, ':'.join(fields[key] for key in ('__biz', 'mid', 'idx', 'sn'))


def _text(parts):
    return ' '.join(' '.join(parts).split())


def _check_identity(canonical, source_id, claims=()):
    try:
        expected = _identity(canonical)
        if expected != (canonical, source_id):
            raise ValueError('trusted_identity_conflict')
        # Explicit claims must agree; no signed JS mining or short/full alias
        # guessing. Without claims this binds the host-request identity only.
        for claim in claims:
            if _identity(claim) != expected:
                raise ValueError('article_identity_conflict')
    except (ValueError, TypeError, UnicodeError):
        raise ProviderResolutionError('unavailable') from None


def _metadata(values):
    values = {_text([value]) for value in values if _text([value])}
    if len(values) != 1:
        return None
    value = values.pop()
    return value if len(value) <= 4096 and not any(ord(char) < 32 for char in value) else None


def _image(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = safe_url(url, ephemeral=True)
        # A deliberately narrow, grounded body-image CDN shape.
        if parsed.scheme != 'https' or parsed.hostname != 'mmbiz.qpic.cn' or parsed.port not in (None, 443):
            return None
        formats = [value for key, value in parse_qsl(parsed.query, max_num_fields=64) if key == 'wx_fmt']
        if len(formats) != 1 or formats[0] not in _IMAGE_MIMES:
            return None
        return url, _IMAGE_MIMES[formats[0]]
    except ValueError:
        return None


@dataclass(frozen=True)
class Article:
    """Internal parse result; never a MaterialRef or a service JSON payload."""
    title: str | None
    author: str | None
    published_at: str | None
    text: str
    images: tuple
    canonical_urls: tuple = ()


class _ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.titles = []
        self.names = []
        self.meta_titles = []
        self.meta_authors = []
        self.body_text = []
        self.visible = []
        self.scripts = []
        self.images = []
        self.article_count = 0
        self.article_closed = False
        self.challenge = False
        self.malformed = False
        self.html_count = 0
        self.body_count = 0
        self.canonical_urls = []

    def handle_starttag(self, tag, attrs):
        # Duplicate attributes can change identity/body interpretation.
        attrs = list(attrs)
        if len({key for key, _ in attrs}) != len(attrs):
            self.malformed = True
        attrs = dict(attrs)
        if tag == 'html':
            self.html_count += 1
            if self.stack or self.html_count != 1:
                self.malformed = True
        if tag == 'body':
            self.body_count += 1
            if self.body_count != 1 or not any(frame['tag'] == 'html' for frame in self.stack):
                self.malformed = True
        classes = (attrs.get('class') or '').split()
        inert = any(frame['tag'] in _INERT | _CONTROLS for frame in self.stack)
        role = None
        if not inert:
            if tag == 'div' and attrs.get('id') == 'js_content':
                role = 'article'
                self.article_count += 1
                if not any(frame['tag'] == 'body' for frame in self.stack):
                    self.malformed = True
            elif tag in ('h1', 'h2') and 'rich_media_title' in classes:
                role = 'title'
            elif attrs.get('id') == 'js_name':
                role = 'name'
            if attrs.get('id') == 'js_verify' or any(value.startswith('weui-msg') for value in classes):
                self.challenge = True
            if tag == 'meta':
                value = attrs.get('content') or ''
                if attrs.get('property') == 'og:title': self.meta_titles.append(value)
                if attrs.get('name') == 'author': self.meta_authors.append(value)
            if any(frame['tag'] == 'head' for frame in self.stack):
                if tag == 'meta' and attrs.get('property') == 'og:url':
                    self.canonical_urls.append(attrs.get('content') or '')
                if tag == 'link' and 'canonical' in (attrs.get('rel') or '').lower().split():
                    self.canonical_urls.append(attrs.get('href') or '')
            if tag == 'img' and any(frame['role'] == 'article' for frame in self.stack):
                image = _image(attrs.get('data-src') or attrs.get('src'))
                if image is not None and image not in self.images and len(self.images) < 63:
                    self.images.append(image)
        if tag not in _VOID:
            if len(self.stack) >= 256:
                raise ProviderResolutionError('unavailable')
            self.stack.append({'tag': tag, 'role': role, 'parts': []})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        index = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i]['tag'] == tag), None)
        if index is None:
            if tag not in _VOID:
                self.malformed = True
            return
        frames = self.stack[index:]
        if len(frames) != 1:
            self.malformed = True
        del self.stack[index:]
        for frame in frames:
            if frame['role'] == 'article':
                if frame['tag'] != tag or len(frames) > 1:
                    self.malformed = True
                self.article_closed = True
            elif frame['role'] == 'title': self.titles.append(_text(frame['parts']))
            elif frame['role'] == 'name': self.names.append(_text(frame['parts']))
            if frame['tag'] == 'script': self.scripts.append(''.join(frame['parts']))

    def handle_data(self, data):
        if data.strip() and not any(frame['tag'] == 'html' for frame in self.stack):
            self.malformed = True
        if self.stack and self.stack[-1]['tag'] == 'script':
            self.stack[-1]['parts'].append(data)
        if any(frame['tag'] in _INERT | _CONTROLS for frame in self.stack):
            return
        if not any(frame['tag'] == 'head' for frame in self.stack): self.visible.append(data)
        if any(frame['role'] == 'article' for frame in self.stack): self.body_text.append(data)
        for frame in self.stack:
            if frame['role'] in ('title', 'name'): frame['parts'].append(data)


def parse_article(body, *, expected_identity=None, _strict_identity=False):
    """Parse a bounded UTF-8 HTML shape; scripts only supply decimal public time.

    Deletion needs a whole visible-message page without an article container.
    Verification is unavailable, never interpreted as private or rate-limited.
    Unknown status semantics, conflicting shape or malformed body fail closed.
    The leaf-private strict mode requires actual HEAD identity declarations;
    only validate_original uses it. Resolve inspection remains weaker.
    """
    if not isinstance(body, bytes) or len(body) > PAGE_LIMIT:
        raise ProviderResolutionError('unavailable')
    try:
        html = body.decode('utf-8-sig')
    except UnicodeError:
        raise ProviderResolutionError('unavailable') from None
    if not re.match(r'\s*(?:<!doctype\s+html\b|<html\b)', html, re.I):
        raise ProviderResolutionError('unavailable')
    parser = _ArticleParser()
    parser.feed(html)
    # HTMLParser otherwise tolerates unfinished comments/tags at EOF. This
    # supported subset requires an explicitly closed whole article/message.
    if parser.rawdata.strip():
        parser.malformed = True
    parser.close()
    if (parser.challenge or parser.malformed or parser.stack
            or parser.html_count != 1 or parser.body_count != 1):
        raise ProviderResolutionError('unavailable')
    if _strict_identity and (expected_identity is None or not parser.canonical_urls):
        raise ProviderResolutionError('unavailable')
    if expected_identity is not None:
        canonical, source_id = expected_identity
        # Check message identity before carrying a source-specific category.
        _check_identity(canonical, source_id, parser.canonical_urls)
    if parser.article_count == 0 and _text(parser.visible) == '该内容已被发布者删除':
        raise ProviderResolutionError('deleted')
    if (parser.article_count != 1 or not parser.article_closed or parser.stack
            or not (_text(parser.body_text) or parser.images)):
        raise ProviderResolutionError('unavailable')
    times = {match[2] for script in parser.scripts for match in _TIME.finditer(script)}
    published = None
    if len(times) == 1:
        try:
            published = datetime.fromtimestamp(int(times.pop()), timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    # Explicit author metadata conflicts stay null rather than falling back.
    author = _metadata(parser.meta_authors) if parser.meta_authors else _metadata(parser.names)
    return Article(_metadata(parser.titles) if parser.titles else _metadata(parser.meta_titles),
                   author, published, _text(parser.body_text), tuple(parser.images), tuple(parser.canonical_urls))


class WeChatProvider:
    def __init__(self, fetcher, locators, *, clock=None):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('wechat_host_dependencies_required')
        if clock is not None and not callable(clock):
            raise ValueError('wechat_host_clock_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or fetcher.clock

    def can_handle(self, url):
        try:
            _identity(url)
            return True
        except (ValueError, TypeError, UnicodeError):
            return False

    def _read_stage(self, stage):
        """Read-only bounded original bytes; no HTTP, stage mutation or cleanup.

        Shared host gates own representation, integrity and current authority.
        File descriptor/path/fingerprint checks here bound this local read only;
        they introduce no new inspected-byte identity or lifecycle protocol.
        """
        if (type(stage.bytes) is not int or not 0 < stage.bytes <= PAGE_LIMIT
                or type(stage.name) is not str or re.fullmatch(r'stage-[a-f0-9]{32}', stage.name) is None):
            raise ProviderResolutionError('unavailable')
        root_fd = private_root(self.fetcher.root)
        try:
            if fingerprint(os.fstat(root_fd))[:2] != self.fetcher.root_identity:
                raise ProviderResolutionError('unavailable')
            fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or fingerprint(info) != stage.fingerprint:
                    raise ProviderResolutionError('unavailable')
                body = stream.read(PAGE_LIMIT + 1)
                if len(body) != stage.bytes or fingerprint(os.fstat(stream.fileno())) != stage.fingerprint:
                    raise ProviderResolutionError('unavailable')
            return body
        finally:
            os.close(root_fd)

    def validate_original(self, resolution, candidate, stage) -> None:
        """Actual supported article/identity at fetch and pre-adopt, not equality.

        Pure bounded stage reader + existing parser. Never resolve again, consult
        credentials, change metadata/stage, delete, or grant authority. Unknown
        login/private/rate wording stays unavailable; only the parser's narrow
        complete deletion-message shape carries deleted AFTER explicit matching
        HEAD identity proof. Missing declarations never use the initial URL or
        SSRF-validated redirect as proof of actual final article identity.
        """
        if (resolution.source != 'wechat' or resolution.kind != 'web' or resolution.access != 'public'
                or candidate.candidate_id != 'article' or candidate.kind != 'web' or candidate.mime != 'text/html'):
            raise ProviderResolutionError('unavailable')
        try:
            _check_identity(resolution.canonical_url, resolution.source_id)
            captured=getattr(self,'_resolved_content',(None,None))
            if captured[0]==resolution and captured[1]['source_snapshot_sha256']==stage.sha256:
                # Exact once-captured wire snapshot has per-hop request identity
                # binding. Explicit HEAD declarations must still agree; ordinary
                # HTML optional end tags are parsed by the content dependency.
                parse_original(self._read_stage(stage),resolution.source_id)
                return None
            parse_article(self._read_stage(stage),
                          expected_identity=(resolution.canonical_url, resolution.source_id),
                          _strict_identity=True)
        except ProviderResolutionError:
            raise
        except Exception:
            raise ProviderResolutionError('unavailable') from None
        return None

    def _page_bytes(self, candidate, url):
        # The same trusted DNS/transport policy, with a lower page byte limit.
        # No mutation of the host fetcher's limits or policy and no unguarded IO.
        fetcher = SecureFetcher(self.fetcher.root, resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),
                                transport=self.fetcher.transport, clock=self.clock,
                                max_bytes=min(PAGE_LIMIT, self.fetcher.max_bytes),
                                max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline)
        if fetcher.root_identity != self.fetcher.root_identity:
            raise FetchError('staging_changed')
        stage = fetcher.fetch(candidate, url)  # Actual FetchError status propagates.
        try:
            fetcher.verify(stage)
            body = self._read_stage(stage)
            fetcher.verify(stage)
            return body
        finally:
            fetcher.discard(stage)  # Verify before removal; never delete unknown assets.

    def resolve(self, url, host_ctx):
        # Context is host-owned and deliberately supplies no owner/auth overrides.
        try:
            canonical, source_id = _identity(url)
        except (ValueError, TypeError, UnicodeError):
            raise ProviderResolutionError('unsupported') from None
        now = self.clock()
        expires = (now + timedelta(seconds=CANDIDATE_TTL)).isoformat()
        # Reserve a real host-bound article locator, reused on successful parsing.
        # Failed resolutions leave only a bounded expiring vault entry, no stage
        # or material. The frozen vault has no per-token revoke operation.
        page_request = Candidate('article', 'web', 'text/html', 'wechat-article.html',
                                 self.locators.issue(canonical, expires), expires)
        capture=host_ctx.get('capture_original') is True
        # Binding follows semantic validation, so an invalid page is never a
        # claimed capture. Use a bounded reader below for this host-only path.
        if capture:return self._resolve_content(page_request,canonical,source_id,now,expires)
        article = parse_article(self._page_bytes(page_request, canonical), expected_identity=(canonical, source_id))
        if self.clock() >= now + timedelta(seconds=CANDIDATE_TTL):
            raise ProviderResolutionError('unavailable')
        candidates = [page_request]
        for index, (image_url, mime) in enumerate(article.images, 1):
            extension = mime.split('/')[1]
            try:
                locator = self.locators.issue(image_url, expires)
            except ValueError:
                # Optional image locators must not erase the available original.
                # Resolution promises candidates, never complete representations.
                continue
            candidates.append(Candidate(f'image_{index:03d}', 'image', mime,
                                        f'wechat-image-{index:03d}.{extension}', locator, expires))
        return LinkResolution('wechat', source_id, canonical, 'web', article.title, article.author,
                              article.published_at, 'public', now.isoformat(),
                              (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), tuple(candidates))

    def _resolve_content(self,page_request,canonical,source_id,now,expires):
        reader=SecureFetcher(self.fetcher.root,resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),transport=_ContentTransport(self.fetcher.transport,(canonical,source_id)),
            clock=self.clock,max_bytes=min(PAGE_LIMIT,self.fetcher.max_bytes),max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline)
        stage=reader.fetch(page_request,canonical)
        try:
            raw=self._read_stage(stage);reader.verify(stage);parsed=parse_original(raw,source_id)
            candidates=[page_request]
            probe_count=0;probe_remaining=100*1024*1024-stage.bytes;acquisition_gaps=[];probe_blocked=False
            # LinkResolution wire format itself is capped at 64; full snapshot
            # expected counts remain uncapped in describe_original.
            for asset in parsed['assets'][:63]:
                if not asset['url']:continue
                mime=asset['mime'];probe=None
                if mime is None:
                    if probe_blocked:acquisition_gaps.append('image_probe_budget_unknown');continue
                    if probe_count>=32:acquisition_gaps.append('content_asset_limit');continue
                    if probe_remaining<=0:acquisition_gaps.append('total_bytes_limit');continue
                    probe_count+=1
                    try:
                        mime,probe_reader,probe=probe_image(self.fetcher,asset['url'],expires,max_bytes=probe_remaining)
                        probe_remaining-=probe.bytes
                    except (FetchError,ValueError):acquisition_gaps.append('image_acquisition_failed');probe_blocked=True;continue
                extension=mime.split('/')[1]
                try:
                    candidate=Candidate(asset['candidate_id'],'image',mime,'wechat-'+asset['asset_id']+'.'+extension,
                        self.locators.issue(asset['url'],expires),expires)
                    candidate.validate()
                    if probe is not None:
                        self.fetcher.bind_capture(candidate,asset['url'],probe);probe=None
                    candidates.append(candidate)
                finally:
                    if probe is not None:probe_reader.discard(probe)
            resolution=LinkResolution('wechat',source_id,canonical,'web',parsed['title'],parsed['author'],parsed['published_at'],
                'public',now.isoformat(),(now+timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(),tuple(candidates))
            resolution.validate()
            self.fetcher.bind_capture(page_request,canonical,stage);stage=None
            parsed['acquisition_gaps']=list(dict.fromkeys(acquisition_gaps))
            self._resolved_content=(resolution,parsed)
            return resolution
        finally:
            if stage is not None:reader.discard(stage)

    def describe_candidates(self,resolution):
        hints={c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id=='article' else 'content',priority=100)
            for c in resolution.candidates}
        return hints

    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='article':return None
        if candidate not in resolution.candidates or resolution.source!='wechat':raise ValueError('wechat_original_binding_invalid')
        description=original_completeness(self._read_stage(stage),resolution.source_id)
        captured=getattr(self,'_resolved_content',(None,None))
        if captured[0]==resolution and captured[1]['source_snapshot_sha256']==stage.sha256:
            description['missing_reasons']+=captured[1].get('acquisition_gaps',[])
        return description
