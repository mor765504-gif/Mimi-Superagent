"""Reddit post/comment listing and static HTML metadata, without credentials.

Host composition: RedditProvider(fetcher=SecureFetcher(...),
locators=EphemeralLocators(binding), clock=clock, page_format='json'|'html').
The same dependencies may instead come from host_ctx['fetcher'/'locators'/'clock'].
The vault must be the service's bound vault. No owner/auth/model options are read.
HTML defaults to public unauthenticated pages; host-owned private page transports
must set html_access='private'. JSON requires known subreddit_type metadata.

JSON sources are original Listing bytes (application/json), not extracted prose.
JSON adoption revalidates the final Listing identity and access before Core's
separate bounded syntax check stores its unchanged original bytes.
HTML uses canonical/OG metadata; it never executes scripts. Media candidates are
explicit direct URLs or previews, never invented audio or manifest downloads.
Video fallback may be video-only: no muxing/audio completeness claim is made.
Offline fixture checks are not evidence of live Reddit access or authentication.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
import json
import math
import os
import re
import stat
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from ..contracts import Candidate, ContractError, LinkResolution, safe_url
from ..contracts import LINK_TTL_SECONDS, SHARE_TTL_SECONDS
from ..fetch import FetchError, SecureFetcher, VerifiedStage, fingerprint,open_transport
from ..locators import EphemeralLocators
from ..reddit_content import parse_original,to_markdown,original_completeness,render_offline
from adapters.link_intake.errors import ProviderResolutionError


PAGE_MAX_BYTES = 2 * 1024 * 1024
REDDIT_HOSTS = frozenset(('reddit.com', 'www.reddit.com', 'old.reddit.com',
                          'new.reddit.com', 'np.reddit.com', 'm.reddit.com'))
NATIVE_IMAGE_HOSTS = frozenset(('i.redd.it', 'preview.redd.it', 'external-preview.redd.it'))
IMAGE_MIMES = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
               '.gif': 'image/gif', '.webp': 'image/webp'}
ID = re.compile(r'[a-z0-9]{1,32}', re.I)
SUBREDDIT = re.compile(r'[a-z0-9_]{1,64}', re.I)


class RedditResolutionError(ValueError):
    """Only constant, credential-free reasons; no payload/HTTP exception text."""


@dataclass(frozen=True)
class _Target:
    post: str
    comment: str | None
    subreddit: str | None

    @property
    def canonical(self):
        prefix = '/r/' + self.subreddit if self.subreddit else ''
        suffix = '/_/' + self.comment if self.comment else ''
        return 'https://www.reddit.com' + prefix + '/comments/' + self.post + suffix + '/'


def _target(url):
    parsed = safe_url(url)
    focal = [value for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if key == 'comment']
    if len(focal) > 1 or (focal and not ID.fullmatch(focal[0])):
        raise RedditResolutionError('reddit_url_unsupported')
    focal_comment = focal[0].lower() if focal else None
    path = parsed.path.rstrip('/')
    if path.endswith('.json'):
        path = path[:-5].rstrip('/')
    parts = path.split('/')[1:]
    host = parsed.hostname.lower()
    if host == 'redd.it':
        if len(parts) != 1 or not ID.fullmatch(parts[0]):
            raise RedditResolutionError('reddit_url_unsupported')
        return _Target(parts[0].lower(), focal_comment, None)
    if host not in REDDIT_HOSTS:
        raise RedditResolutionError('reddit_url_unsupported')
    if len(parts) == 2 and parts[0] == 'gallery' and ID.fullmatch(parts[1]):
        return _Target(parts[1].lower(), focal_comment, None)
    subreddit = None
    if len(parts) >= 2 and parts[0] == 'r' and SUBREDDIT.fullmatch(parts[1]):
        subreddit = parts[1].lower()
        parts = parts[2:]
    if not 2 <= len(parts) <= 4 or parts[0] != 'comments' or not ID.fullmatch(parts[1]):
        raise RedditResolutionError('reddit_url_unsupported')
    if len(parts) >= 3 and not parts[2]:
        raise RedditResolutionError('reddit_url_unsupported')
    comment = None
    if len(parts) == 4:
        if not ID.fullmatch(parts[3]):
            raise RedditResolutionError('reddit_url_unsupported')
        comment = parts[3].lower()
    if comment and focal_comment and comment != focal_comment:
        raise RedditResolutionError('reddit_url_unsupported')
    return _Target(parts[1].lower(), comment or focal_comment, subreddit)


def _text(value):
    if not isinstance(value, str):
        return None
    # Provider text can itself contain signed URLs. Strip their query/userinfo,
    # not just the dedicated media fields, before creating public metadata.
    def scrub(match):
        try:
            parsed = urlsplit(match.group())
            return urlunsplit((parsed.scheme, parsed.hostname or '', parsed.path, '', ''))
        except ValueError:
            return '[url]'
    value = re.sub(r'https?://\S+', scrub, unescape(value), flags=re.I)
    value = ' '.join(''.join(c if ord(c) >= 32 else ' ' for c in value).split())[:4096].strip()
    return value if value and value not in ('[deleted]', '[removed]') else None


def _published(value):
    try:
        if type(value) in (float, int) and math.isfinite(value):
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        if isinstance(value, str):
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.utcoffset() is not None:
                return stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _now(clock):
    value = clock()
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise RedditResolutionError('reddit_host_clock_invalid')
    return value.astimezone(timezone.utc)


def _removed(row, body):
    return (row.get(body) in ('[deleted]', '[removed]') or row.get('removed') is True
            or row.get('deleted') is True or bool(row.get('removed_by_category')))


def _access(post):
    value = post.get('subreddit_type')
    if value in ('public', 'restricted', 'user', 'archived'):
        return 'public'
    if value in ('private', 'gold_only', 'gold_restricted', 'employees_only'):
        return 'private'
    raise RedditResolutionError('reddit_access_unknown')


def _children(listing):
    if not isinstance(listing, dict) or listing.get('kind') != 'Listing':
        raise RedditResolutionError('reddit_payload_unsupported')
    data = listing.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('children'), list):
        raise RedditResolutionError('reddit_payload_unsupported')
    return data['children']


def _find_comment(listing, comment_id):
    pending = list(reversed(_children(listing)))
    visited = 0
    while pending:
        row = pending.pop()
        visited += 1
        if visited > 10000:
            raise RedditResolutionError('reddit_comment_limit')
        if not isinstance(row, dict) or row.get('kind') != 't1':
            continue  # 'more' placeholders are not fetched or fabricated.
        data = row.get('data')
        if not isinstance(data, dict):
            raise RedditResolutionError('reddit_payload_unsupported')
        if data.get('id') == comment_id:
            return data
        replies = data.get('replies')
        if isinstance(replies, dict):
            pending.extend(reversed(_children(replies)))
    raise RedditResolutionError('reddit_comment_unavailable')


def _permalink(row, expected):
    value = row.get('permalink')
    if value is None:
        return expected.canonical
    if not isinstance(value, str):
        raise RedditResolutionError('reddit_identity_mismatch')
    try:
        actual = _target(urljoin('https://www.reddit.com', value))
    except (ValueError, ContractError):
        raise RedditResolutionError('reddit_identity_mismatch') from None
    if (actual.post, actual.comment) != (expected.post, expected.comment):
        raise RedditResolutionError('reddit_identity_mismatch')
    if expected.subreddit and actual.subreddit != expected.subreddit:
        raise RedditResolutionError('reddit_identity_mismatch')
    return actual.canonical


def _json_post(payload, target):
    if isinstance(payload, dict) and 'error' in payload:
        error = payload['error']
        if type(error) is not int:
            raise ProviderResolutionError('unavailable')
        if error == 429:
            raise ProviderResolutionError('rate_limited')
        if error in (401, 403):
            raise ProviderResolutionError('private' if payload.get('reason') == 'private' else 'unavailable')
        if error in (404, 410):
            raise ProviderResolutionError('unavailable')
        raise ProviderResolutionError('unavailable')
    if not isinstance(payload, list) or not 1 <= len(payload) <= 2:
        raise RedditResolutionError('reddit_payload_unsupported')
    rows = _children(payload[0])
    if not rows:
        raise ProviderResolutionError('unavailable')
    if len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get('kind') != 't3':
        raise RedditResolutionError('reddit_payload_unsupported')
    post = rows[0].get('data')
    if not isinstance(post, dict) or post.get('id') != target.post:
        raise RedditResolutionError('reddit_identity_mismatch')
    _permalink(post, _Target(target.post, None, target.subreddit))
    access = _access(post)
    selected = post
    if target.comment:
        if len(payload) != 2:
            raise RedditResolutionError('reddit_comment_unavailable')
        selected = _find_comment(payload[1], target.comment)
        if selected.get('link_id') != 't3_' + target.post:
            raise RedditResolutionError('reddit_identity_mismatch')
    if _removed(selected, 'body' if target.comment else 'selftext'):
        body = 'body' if target.comment else 'selftext'
        reason = 'deleted' if selected.get(body) == '[deleted]' or selected.get('deleted') is True else 'unavailable'
        raise ProviderResolutionError(reason)
    canonical = _permalink(selected, target)
    return post, selected, canonical, access


class _Metadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.canonical = None
        self.visible = []
        self.hidden_depth = 0
        # Semantic adoption supports complete static HTML with readable article
        # content. OG metadata alone does not establish an original post page.
        self.structure = []
        self.structure_invalid = False
        self.closed_document = False
        self.article_text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('html', 'body', 'article'):
            expected = {'html': (), 'body': ('html',), 'article': ('html', 'body')}
            if tuple(self.structure) != expected[tag] or self.closed_document:
                self.structure_invalid = True
            self.structure.append(tag)
        if tag in ('script', 'style'):
            self.hidden_depth += 1
        if tag == 'link' and 'canonical' in (attrs.get('rel') or '').lower().split():
            self.canonical = attrs.get('href')
        if tag == 'meta':
            key = (attrs.get('property') or attrs.get('name') or '').lower()
            if key and isinstance(attrs.get('content'), str):
                self.meta.setdefault(key, []).append(attrs['content'])

    def handle_endtag(self, tag):
        if tag in ('html', 'body', 'article'):
            if not self.structure or self.structure[-1] != tag:
                self.structure_invalid = True
            else:
                self.structure.pop()
                if tag == 'html':
                    self.closed_document = True
        if tag in ('script', 'style'):
            self.hidden_depth = max(0, self.hidden_depth - 1)

    def handle_data(self, value):
        if not self.hidden_depth:
            self.visible.append(value)
            if self.structure == ['html', 'body', 'article']:
                self.article_text.append(value)

    def first(self, *keys):
        for key in keys:
            if self.meta.get(key):
                return self.meta[key][0]
        return None


def _html_metadata(content, target):
    page = _Metadata()
    page.feed(content)
    visible = ' '.join(page.visible).lower()
    gates = (('too many requests', 'rate_limited'),
             ('this community is private', 'private'),
             ('this subreddit is private', 'private'),
             ('this post was deleted', 'deleted'),
             ('this post was removed', 'unavailable'),
             ("you've been blocked by network security", 'unavailable'))
    # Without identity metadata a gate page cannot be treated as a post.
    canonical = page.canonical or page.first('og:url')
    if not canonical:
        reasons = {reason for marker, reason in gates if marker in visible}
        if reasons:
            raise ProviderResolutionError(next(iter(reasons)) if len(reasons) == 1 else 'unavailable')
        if 'log in to continue' in visible:
            raise ProviderResolutionError('unavailable')
        raise RedditResolutionError('reddit_html_metadata_unavailable')
    normalized = _permalink({'permalink': canonical}, target)
    for marker, reason in gates:
        if marker in visible:
            # A marker alongside post metadata may be quoted content, not a gate.
            raise ProviderResolutionError('unavailable')
    if not page.first('og:title') or target.comment:
        # OG fields describe the post, not an individual comment body.
        raise RedditResolutionError('reddit_html_metadata_unavailable')
    return page, normalized


def _media_url(raw, now):
    if not isinstance(raw, str):
        return None
    raw = unescape(raw)
    try:
        parsed = safe_url(raw, ephemeral=True)
        if parsed.scheme != 'https':
            return None
        expiry = now + timedelta(seconds=LINK_TTL_SECONDS)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        for key, value in query:
            if key.lower() in ('expires', 'expiry', 'exp'):
                if not value.isascii() or not value.isdecimal():
                    return None
                expiry = min(expiry, datetime.fromtimestamp(int(value), timezone.utc))
        # Honor explicit AWS-style provider expiry without returning its fields.
        lower = {k.lower(): v for k, v in query}
        if 'x-amz-expires' in lower:
            if any(sum(k.lower() == field for k, _ in query) > 1
                   for field in ('x-amz-date', 'x-amz-expires')):
                return None
            duration = lower['x-amz-expires']
            if not duration.isascii() or not duration.isdecimal() or 'x-amz-date' not in lower:
                return None
            signed = datetime.strptime(lower['x-amz-date'], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            expiry = min(expiry, signed + timedelta(seconds=int(duration)))
        if expiry <= now:
            return None
        return raw, expiry
    except (ValueError, ContractError, OverflowError, OSError):
        return None


def _image_mime(raw):
    if not isinstance(raw, str):
        return None
    try:
        parsed = urlsplit(unescape(raw))
        if parsed.hostname in NATIVE_IMAGE_HOSTS:
            fmt = dict(parse_qsl(parsed.query)).get('format')
            if fmt in ('png', 'webp', 'gif', 'jpg', 'jpeg', 'pjpg'):
                return 'image/jpeg' if fmt in ('jpg', 'jpeg', 'pjpg') else 'image/' + fmt
        path = parsed.path.lower()
        return next((mime for ext, mime in IMAGE_MIMES.items() if path.endswith(ext)), None)
    except ValueError:
        return None


def _direct_video(raw):
    if not isinstance(raw, str):
        return False
    try:
        parsed = urlsplit(unescape(raw))
        return parsed.path.lower().endswith('.mp4') or (
            parsed.hostname == 'v.redd.it' and re.search(r'/DASH_[0-9]+$', parsed.path) is not None)
    except ValueError:
        return False


def _json_media(post):
    """Return URL descriptions only; every issued URL still needs guarded fetch."""
    media = []
    if post.get('is_gallery') is True:
        gallery = post.get('gallery_data')
        metadata = post.get('media_metadata')
        if isinstance(gallery, dict) and isinstance(metadata, dict):
            items = gallery.get('items')
            if not isinstance(items, list):
                raise RedditResolutionError('reddit_payload_unsupported')
            if len(items) > 63:
                raise RedditResolutionError('reddit_representation_limit')
            for item in items:
                media_id = item.get('media_id') if isinstance(item, dict) else None
                if not isinstance(media_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', media_id):
                    continue
                row = metadata.get(media_id)
                if not isinstance(row, dict) or row.get('status') != 'valid':
                    continue
                source = row.get('s')
                if not isinstance(source, dict):
                    continue
                prefix = 'gallery_' + media_id
                if row.get('e') == 'Image' and row.get('m') in IMAGE_MIMES.values():
                    media.append((prefix, 'image', row['m'], source.get('u')))
                elif row.get('e') == 'AnimatedImage':
                    if source.get('gif'):
                        media.append((prefix + '_gif', 'image', 'image/gif', source['gif']))
                    if _direct_video(source.get('mp4')):
                        media.append((prefix + '_mp4', 'video', 'video/mp4', source['mp4']))
        return 'image', media
    video = None
    for key in ('secure_media', 'media'):
        value = post.get(key)
        if isinstance(value, dict) and isinstance(value.get('reddit_video'), dict):
            video = value['reddit_video']
            if video.get('fallback_url'):
                break
    if video and _direct_video(video.get('fallback_url')):
        media.append(('video_1', 'video', 'video/mp4', video['fallback_url']))
        return 'video', media
    direct = post.get('url_overridden_by_dest') or post.get('url')
    mime = _image_mime(direct)
    if mime and post.get('is_self') is not True:
        media.append(('image_1', 'image', mime, direct))
        return 'image', media
    # Previews are explicitly named previews, not originals of an external page.
    preview = post.get('preview')
    images = preview.get('images') if isinstance(preview, dict) else None
    if isinstance(images, list):
        if len(images) > 63:
            raise RedditResolutionError('reddit_representation_limit')
        for index, row in enumerate(images, 1):
            source = row.get('source') if isinstance(row, dict) else None
            raw = source.get('url') if isinstance(source, dict) else None
            mime = _image_mime(raw)
            if mime:
                media.append(('preview_' + str(index), 'image', mime, raw))
    kind = 'text' if post.get('is_self') is True else 'video' if post.get('is_video') is True else 'web'
    return kind, media


def _html_media(page):
    media = []
    video = page.first('og:video:secure_url', 'og:video:url', 'og:video')
    if _direct_video(video) and page.first('og:video:type') == 'video/mp4':
        media.append(('video_1', 'video', 'video/mp4', video))
    images = page.meta.get('og:image:secure_url') or page.meta.get('og:image') or []
    for index, raw in enumerate(images, 1):
        mime = _image_mime(raw)
        try:
            if mime and urlsplit(unescape(raw)).hostname in NATIVE_IMAGE_HOSTS:
                media.append(('image_' + str(index), 'image', mime, raw))
        except ValueError:
            pass
    return ('video' if any(row[1] == 'video' for row in media) else
            'image' if media else 'web'), media


def _read_page(fetcher, stage):
    """Bounded, race-checked read of exactly our verified ephemeral stage."""
    fetcher.verify(stage)
    root_fd = fetcher._root_fd()
    fd = None
    try:
        fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or fingerprint(info) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, PAGE_MAX_BYTES - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > PAGE_MAX_BYTES:
                raise FetchError('size_limit')
            chunks.append(chunk)
        if total != stage.bytes or fingerprint(os.fstat(fd)) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        fetcher.verify(stage)
        return b''.join(chunks)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(root_fd)


class RedditProvider:
    def __init__(self, *, fetcher=None, locators=None, clock=None, page_format='json',
                 html_access='public'):
        if page_format not in ('json', 'html'):
            raise ValueError('reddit_page_format_invalid')
        if html_access not in ('public', 'private'):
            raise ValueError('reddit_html_access_invalid')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock
        self.page_format = page_format
        self.html_access = html_access
        self._original_fetcher = None

    def can_handle(self, url):
        try:
            _target(url)
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def resolve(self, url, host_ctx):
        try:
            return self._resolve(url, host_ctx)
        except (RedditResolutionError, ProviderResolutionError):
            raise
        except FetchError as exc:
            try:
                code = getattr(exc, 'http_status', None)
            except Exception:
                code = None
            if type(code) is int and 100 <= code <= 599:
                raise FetchError('http_failed', http_status=code) from None
            # Preserve legacy reason labels only; text never supplies HTTP metadata.
            reason = 'reddit_http_unavailable' if str(exc) == 'http_failed' else 'reddit_page_fetch_failed'
            raise RedditResolutionError(reason) from None
        except Exception:
            raise RedditResolutionError('reddit_resolution_failed') from None

    def validate_original(self, resolution: LinkResolution, candidate: Candidate,
                          stage: VerifiedStage) -> None:
        """Read-only final JSON/HTML validation, not permission or completeness.

        Reuse the bounded verified stage reader and identity/gate parser. No
        network, locator lookup, staging changes or comparison to inspected bytes.
        Script-rendered/metadata-only and incomplete documents are unsupported.
        """
        try:
            if (type(resolution) is not LinkResolution or type(candidate) is not Candidate
                    or type(stage) is not VerifiedStage):
                raise ProviderResolutionError('unavailable')
            resolution.validate()
            candidate.validate()
            target = _target(resolution.canonical_url)
            source_id = 't1_' + target.comment if target.comment else 't3_' + target.post
            if (resolution.source != 'reddit'
                    or (target.comment is not None and candidate.mime != 'application/json')
                    or resolution.source_id != source_id or candidate not in resolution.candidates
                    or (candidate.candidate_id, candidate.mime) not in (
                        ('source_html', 'text/html'), ('source_json', 'application/json'))):
                raise ProviderResolutionError('unavailable')
            fetcher = self.fetcher if self.fetcher is not None else self._original_fetcher
            if not isinstance(fetcher, SecureFetcher):
                raise ProviderResolutionError('unavailable')
            content = _read_page(fetcher, stage).decode('utf-8-sig')
            if candidate.mime == 'application/json':
                _, _, canonical, access = _json_post(json.loads(content), target)
                if canonical != target.canonical:
                    raise ProviderResolutionError('unavailable')
                if access != resolution.access:
                    raise ProviderResolutionError('private' if access == 'private' else 'unavailable')
                return None
            page, canonical = _html_metadata(content, target)
            page.close()
            if (canonical != target.canonical or page.structure_invalid or page.structure
                    or not page.closed_document or not _text(' '.join(page.article_text))
                    or 'log in to continue' in ' '.join(page.visible).lower()):
                raise ProviderResolutionError('unavailable')
            return None
        except ProviderResolutionError:
            raise
        except Exception:
            raise ProviderResolutionError('unavailable') from None

    def _resolve(self, url, host_ctx):
        if isinstance(host_ctx,Mapping) and host_ctx.get('capture_original') is True and self.page_format=='json':
            return self._resolve_content(url,host_ctx)
        target = _target(url)
        if not isinstance(host_ctx, Mapping):
            raise RedditResolutionError('reddit_host_dependencies_required')
        fetcher = self.fetcher if self.fetcher is not None else host_ctx.get('fetcher')
        locators = self.locators if self.locators is not None else host_ctx.get('locators')
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise RedditResolutionError('reddit_host_dependencies_required')
        clock = self.clock or host_ctx.get('clock') or fetcher.clock
        now = _now(clock)
        # Clone only the limit, preserving the existing host DNS and transport.
        # This uses the real foundation policy without mutating host dependencies.
        fd = fetcher._root_fd()
        os.close(fd)
        page_fetcher = SecureFetcher(fetcher.root, resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None),
                                     transport=fetcher.transport, clock=fetcher.clock,
                                     max_bytes=min(PAGE_MAX_BYTES, fetcher.max_bytes),
                                     max_redirects=fetcher.max_redirects,deadline=fetcher.deadline,cancel_event=fetcher.cancel_event)
        if page_fetcher.root_identity != fetcher.root_identity:
            raise FetchError('staging_changed')
        page_url = target.canonical
        if self.page_format == 'json':
            page_url = page_url.rstrip('/') + '.json?raw_json=1&limit=100&depth=10'
        deadline = (now + timedelta(seconds=LINK_TTL_SECONDS)).isoformat()
        page_mime = 'application/json' if self.page_format == 'json' else 'text/html'
        page_candidate = Candidate('resolution_page', 'web', page_mime, None,
                                   'locator:reddit_resolution_page', deadline)
        stage = page_fetcher.fetch(page_candidate, page_url)
        try:
            content = _read_page(page_fetcher, stage).decode('utf-8-sig')
        finally:
            page_fetcher.discard(stage)
        if content.lstrip().startswith('<'):
            page, canonical = _html_metadata(content, target)
            kind, media = _html_media(page)
            title = _text(page.first('og:title'))
            author = _text(page.first('author', 'article:author'))
            published = _published(page.first('article:published_time'))
            access = self.html_access
            source_id = 't3_' + target.post
            source = ('source_html', 'web', 'text/html', canonical)
        else:
            try:
                payload = json.loads(content)
            except (ValueError, RecursionError):
                raise RedditResolutionError('reddit_payload_unsupported') from None
            post, selected, canonical, access = _json_post(payload, target)
            kind, media = ('text', []) if target.comment else _json_media(post)
            title = _text(post.get('title'))
            author = _text(selected.get('author'))
            published = _published(selected.get('created_utc'))
            source_id = ('t1_' + target.comment) if target.comment else ('t3_' + target.post)
            source_url = canonical.rstrip('/') + '.json?raw_json=1&limit=100&depth=10'
            source = ('source_json', 'text' if target.comment or kind == 'text' else 'web',
                      'application/json', source_url)
        # Validate and deduplicate the whole list before exposing any tokens.
        specs = []
        seen = set()
        for candidate_id, candidate_kind, mime, raw in [source, *media]:
            value = _media_url(raw, now)
            if value is None:
                continue
            raw, expiry = value
            if raw in seen:
                continue
            seen.add(raw)
            if len(specs) == 64:
                raise RedditResolutionError('reddit_representation_limit')
            # Names contain only generated IDs/extensions; never raw URL fields.
            extension = '.json' if mime == 'application/json' else '.html' if mime == 'text/html' else \
                        '.mp4' if mime == 'video/mp4' else '.' + mime.split('/')[1]
            specs.append((candidate_id, candidate_kind, mime, candidate_id + extension, raw, expiry))
        if not specs:
            raise RedditResolutionError('reddit_representation_unavailable')
        current = _now(clock)
        if current >= now + timedelta(seconds=LINK_TTL_SECONDS):
            raise RedditResolutionError('reddit_resolution_expired')
        # Drop media which expired while page acquisition/parsing was in flight.
        specs = [row for row in specs if row[-1] > current]
        candidates = tuple(Candidate(cid, ck, mime, name, locators.issue(raw, expiry.isoformat()),
                                     expiry.isoformat())
                           for cid, ck, mime, name, raw, expiry in specs)
        # Retain only the host's reader dependency when resolve used host_ctx.
        # validate_original has no context argument and never acquires a page.
        self._original_fetcher = fetcher
        return LinkResolution('reddit', source_id, canonical, kind, title, author, published,
                              access, now.isoformat(),
                              (now + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), candidates)

    def _resolve_content(self,url,host_ctx):
        target=_target(url);fetcher=self.fetcher or host_ctx.get('fetcher');locators=self.locators or host_ctx.get('locators')
        if not isinstance(fetcher,SecureFetcher) or not isinstance(locators,EphemeralLocators):raise ValueError('reddit_host_dependencies_required')
        clock=self.clock or host_ctx.get('clock') or fetcher.clock;now=_now(clock);end=now+timedelta(seconds=LINK_TTL_SECONDS)
        source_id='t1_'+target.comment if target.comment else 't3_'+target.post
        scope=host_ctx.get('reddit_comment_scope','loaded_snapshot')
        page_url=target.canonical.rstrip('/')+'.json?raw_json=1&limit=100&depth=10'
        reader=SecureFetcher(fetcher.root,resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None),transport=fetcher.transport,clock=clock,
            max_bytes=min(PAGE_MAX_BYTES,fetcher.max_bytes),max_redirects=fetcher.max_redirects,deadline=fetcher.deadline,cancel_event=fetcher.cancel_event)
        if reader.root_identity!=fetcher.root_identity:raise FetchError('staging_changed')
        stage=reader.fetch(Candidate('inspect_reddit','web','application/json',None,'locator:inspection',end.isoformat()),page_url)
        try:
            raw=_read_page(reader,stage);parsed=parse_original(raw,source_id,comment_scope=scope,deadline=fetcher.deadline)
            candidate=Candidate('source_json','text','application/json','source_json.json',locators.issue(page_url,end.isoformat()),end.isoformat())
            candidates=[candidate];seen=set()
            for asset in parsed['assets']:
                if asset['asset_id'] in seen:continue
                seen.add(asset['asset_id'])
                if len(candidates)>=64:break
                if not asset['url'] or not asset['mime']:continue
                checked=_media_url(asset['url'],now)
                if checked is None:continue
                raw_url,expiry=checked
                candidates.append(Candidate(asset['candidate_id'],asset['kind'],asset['mime'],asset['candidate_id']+'.'+asset['mime'].split('/')[1],
                    locators.issue(raw_url,expiry.isoformat()),expiry.isoformat()))
            resolution=LinkResolution('reddit',source_id,parsed['canonical_url'],'text' if len(candidates)==1 else 'web',_text(parsed['title']),_text(parsed['author']),None,
                parsed['access'],now.isoformat(),(now+timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(),tuple(candidates))
            resolution.validate();fetcher.bind_capture(candidate,page_url,stage);stage=None
            self._original_fetcher=fetcher;self._comment_scope=scope;self._resolved_content=(resolution,parsed)
            return resolution
        finally:
            if stage is not None:reader.discard(stage)

    def describe_candidates(self,resolution):
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id in ('source_json','source_html') else 'content',priority=100) for c in resolution.candidates}

    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='source_json':return None
        if resolution.source!='reddit' or candidate not in resolution.candidates:raise ValueError('reddit_original_binding_invalid')
        return original_completeness(_read_page(self._original_fetcher or self.fetcher,stage),resolution.source_id,
            comment_scope=getattr(self,'_comment_scope','loaded_snapshot'),deadline=(self._original_fetcher or self.fetcher).deadline)
