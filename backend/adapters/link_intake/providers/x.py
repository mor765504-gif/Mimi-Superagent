"""Anonymous X embed metadata -> CDN media or official oEmbed JSON originals.

Native source: cdn.syndication.twimg.com/tweet-result. See fixtures/x/SOURCES.md
for inspected source shapes and limits. No OAuth, guest activation, browser
cookies, credential fallback or arbitrary HTTP. Legacy JSON is diagnostics;
the documented public oEmbed response can be an application/json original,
never disguised as text/HTML. Empty/TweetTombstone/error payloads cannot
prove private/deleted/rate causes; they remain unavailable.

The host supplies existing SecureFetcher/EphemeralLocators and owns authority.
Returned candidates contain only vault locators. unsupported_representations is
a host-local, per-call tuple of finite coverage labels, not extra contract data.
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import stat
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode

from ..contracts import Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS, instant, safe_url
from ..errors import ProviderResolutionError
from ..fetch import FetchError, SecureFetcher, fingerprint,open_transport
from ..locators import EphemeralLocators
from ..x_content import parse_original,to_markdown,original_completeness,render_offline

_HOSTS = frozenset(('x.com', 'www.x.com', 'm.x.com', 'mobile.x.com',
                    'twitter.com', 'www.twitter.com', 'm.twitter.com', 'mobile.twitter.com'))
_PATH = re.compile(r'/(?:[A-Za-z0-9_]{1,15}/status|i/web/status|i/status|statuses)/'
                   r'([1-9][0-9]{0,19})(?:/(?:photo|video)/[1-9][0-9]?)?/?\Z')
_HANDLE = re.compile(r'[A-Za-z0-9_]{1,15}\Z')
_IMAGE_MIMES = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png',
                'gif': 'image/gif', 'webp': 'image/webp'}
_PAGE_LIMIT = 2 * 1024 * 1024


def _source_id(url):
    parsed = safe_url(url)
    match = _PATH.fullmatch(parsed.path)
    if parsed.hostname not in _HOSTS or parsed.port is not None or match is None:
        raise ValueError('unsupported_x_url')
    return match[1]


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _metadata(value):
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    if not value or any(ord(c) < 32 for c in value):
        return None
    return value[:4096]


def _oembed_url(source_id):
    return 'https://publish.x.com/oembed?' + urlencode({
        'url': 'https://x.com/i/status/' + source_id, 'omit_script': 'true', 'dnt': 'true'})

class _ContentTransport:
    def __init__(self,transport,source_id,mode=None):self.transport=transport;self.source_id=source_id;self.mode=mode;self.final_url=None
    def open_with_deadline(self,url,addresses,*,deadline):return self.open(url,addresses,deadline=deadline)
    def check_target(self,url):
        try:
            p=safe_url(url,ephemeral=True);q=dict(parse_qsl(p.query))
            fx_path=re.fullmatch(r'/(?:[A-Za-z0-9_]{1,15}/)?status/([1-9][0-9]{0,19})',p.path)
            fx=(p.hostname=='api.fxtwitter.com' and p.port is None and not p.query and not p.fragment
                and fx_path is not None and fx_path[1]==self.source_id)
            syndication=p.hostname=='cdn.syndication.twimg.com' and p.path=='/tweet-result' and q.get('id')==self.source_id
            oembed=p.hostname in ('publish.x.com','publish.twitter.com') and p.path=='/oembed' and _source_id(q.get('url'))==self.source_id
            okay=fx if self.mode=='fxembed' else oembed if self.mode=='oembed' else syndication if self.mode=='syndication' else syndication or oembed
            if p.scheme!='https' or not okay:raise ValueError()
        except ValueError:raise FetchError('page_target_refused') from None
    def open(self,url,addresses,*,deadline=None):
        self.check_target(url)
        response=open_transport(self.transport,url,addresses,deadline)
        if response.status==200:self.final_url=url
        return response


class _EmbedBody(HTMLParser):
    """Check the anonymous public fallback markup without executing it."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.text, self.links = [], [], []
        self.blocks, self.bad = 0, False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag not in ('blockquote', 'p', 'a', 'br') or len(values) != len(attrs):
            self.bad = True
        if tag == 'blockquote':
            self.blocks += 1
            if self.stack or 'twitter-tweet' not in values.get('class', '').split(): self.bad = True
        elif not self.stack:
            self.bad = True
        if tag == 'a': self.links.append(values.get('href'))
        if tag != 'br': self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == 'br': return
        if not self.stack or self.stack.pop() != tag: self.bad = True

    def handle_data(self, data):
        if not self.stack and data.strip(): self.bad = True
        if 'p' in self.stack: self.text.append(data)


def _oembed_details(data, source_id):
    try:
        if (not isinstance(data, dict) or 'error' in data or 'errors' in data
                or data.get('type') != 'rich' or data.get('version') != '1.0'
                or data.get('provider_name') not in ('X', 'Twitter')
                or data.get('provider_url') not in ('https://x.com', 'https://twitter.com')):
            raise ValueError
        post = safe_url(data['url']); author = safe_url(data['author_url'])
        handle = author.path.removeprefix('/')
        if (post.scheme != 'https' or author.scheme != 'https'
                or post.hostname not in _HOSTS or author.hostname not in _HOSTS
                or post.port is not None or author.port is not None or post.query or author.query
                or not _HANDLE.fullmatch(handle) or post.path != '/' + handle + '/status/' + source_id):
            raise ValueError
        parser = _EmbedBody(); parser.feed(data['html']); parser.close()
        title = _metadata(''.join(parser.text))
        matching = []
        for raw in parser.links:
            try:
                parsed = safe_url(raw)
                if _source_id(raw) != source_id: raise ValueError
            except (ValueError, TypeError, AttributeError):
                continue
            matching.append(parsed.scheme == 'https' and parsed.path == post.path and parsed.port is None)
        if parser.bad or parser.stack or parser.blocks != 1 or title is None or matching != [True]:
            raise ValueError
        return handle, title
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ProviderResolutionError('unavailable') from None


class XProvider:
    def __init__(self, fetcher, locators, *, clock=None):
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise ValueError('x_host_fetcher_and_locators_required')
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.unsupported_representations = ()

    def can_handle(self, url):
        try:
            _source_id(url)
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def canonicalize(self, url):
        """Offline identity; author comes only from the checked source payload."""
        return 'https://x.com/i/web/status/' + _source_id(url)

    def _read_page(self, source_id, expires_at):
        page_url = ('https://cdn.syndication.twimg.com/tweet-result?id=' + source_id
                    + '&lang=en&token=0')
        return self._fetch_json(page_url, expires_at)

    def _fetch_json(self, page_url, expires_at):
        # Internal fetch budget descriptor, never issued as a resolution candidate
        # or entered in the locator vault. Returned originals use vault tokens.
        budget = Candidate('x_resolution_page', 'web', 'application/json', None,
                           'locator:x_resolution_page', expires_at)
        stage = self.fetcher.fetch(budget, page_url)
        try:
            return self._stage_json(stage)
        finally:
            self.fetcher.discard(stage)

    def _stage_json(self, stage, *, raw=False):
        try:
            if stage.bytes > _PAGE_LIMIT:
                raise ProviderResolutionError('unavailable')
            self.fetcher.verify(stage)
            root_fd = self.fetcher._root_fd()
            try:
                fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            finally:
                os.close(root_fd)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
                    raise FetchError('staged_file_changed')
                body = stream.read(_PAGE_LIMIT + 1)
                if (len(body) != stage.bytes or hashlib.sha256(body).hexdigest() != stage.sha256
                        or fingerprint(os.fstat(stream.fileno())) != stage.fingerprint):
                    raise FetchError('staged_file_changed')
            if raw:return body
            try:
                data = json.loads(body.decode('utf-8'), object_pairs_hook=_unique_object,
                                  parse_constant=lambda value: (_ for _ in ()).throw(ValueError('invalid_json')))
            except (ValueError, UnicodeError, RecursionError):
                raise ProviderResolutionError('unavailable') from None
            return data
        except ProviderResolutionError: raise

    def validate_original(self, resolution, candidate, stage):
        if candidate.candidate_id in ('original_syndication','original_fxembed'):
            if resolution.source!='x' or resolution.access!='public' or candidate not in resolution.candidates or candidate.mime!='application/json':raise ProviderResolutionError('unavailable')
            try:
                if candidate.candidate_id=='original_fxembed':
                    _ContentTransport(None,resolution.source_id,'fxembed').check_target(stage.effective_url)
                parsed=parse_original(self._stage_json(stage,raw=True),resolution.source_id)
                if candidate.candidate_id=='original_fxembed' and (parsed['source_kind']!='fxembed'
                    or parsed['author']!=resolution.author
                    or resolution.canonical_url!='https://x.com/'+parsed['author']+'/status/'+resolution.source_id):
                    raise ValueError('x_original_binding_invalid')
            except FetchError:raise
            except ValueError:raise ProviderResolutionError('unavailable') from None
            return None
        if (resolution.source != 'x' or resolution.access != 'public'
                or candidate.candidate_id != 'original_oembed' or candidate.mime != 'application/json'
                or candidate not in resolution.candidates):
            raise ProviderResolutionError('unavailable')
        _ContentTransport(None,resolution.source_id,'oembed').check_target(stage.effective_url)
        handle, title = _oembed_details(self._stage_json(stage), resolution.source_id)
        if (resolution.canonical_url != 'https://x.com/' + handle + '/status/' + resolution.source_id
                or resolution.author != handle or resolution.title != title):
            raise ProviderResolutionError('unavailable')
        return None

    def _representations(self, data, link_end, omitted):
        representations = []
        seen = set()

        def add(raw_url, kind, mime, candidate_id):
            try:
                parsed = safe_url(raw_url, ephemeral=True)
                host = 'pbs.twimg.com' if kind == 'image' else 'video.twimg.com'
                if parsed.scheme != 'https' or parsed.hostname != host or parsed.port is not None:
                    raise ValueError('unsupported_media_url')
                suffix = parsed.path.rsplit('.', 1)[-1].lower()
                if kind == 'image':
                    formats = [v.lower() for k, v in parse_qsl(parsed.query) if k == 'format']
                    if len(formats) > 1:
                        raise ValueError('ambiguous_media_format')
                    image_format = formats[0] if formats else suffix
                    mime = _IMAGE_MIMES.get(image_format)
                    if mime is None or not parsed.path.startswith('/media/'):
                        raise ValueError('unsupported_image')
                elif suffix != 'mp4':
                    raise ValueError('unsupported_video')
                expiry = link_end
                # Explicit URL expiry only SHORTENS host TTL; never authorizes.
                expires = [v for k, v in parse_qsl(parsed.query) if k.lower() == 'expires']
                if expires:
                    if len(expires) != 1 or not re.fullmatch(r'[0-9]{1,12}', expires[0]):
                        raise ValueError('invalid_media_expiry')
                    expiry = min(expiry, datetime.fromtimestamp(int(expires[0]), timezone.utc))
                if expiry <= self.clock():
                    omitted.add('expired_media')
                    return
                if raw_url in seen:
                    return
                if len(representations) >= 64:
                    omitted.add('candidate_limit')
                    return
                seen.add(raw_url)
                extension = 'jpg' if mime == 'image/jpeg' else mime.split('/')[1]
                representations.append((candidate_id, kind, mime, candidate_id + '.' + extension,
                                        raw_url, expiry.isoformat()))
            except (ValueError, TypeError, OverflowError, OSError):
                omitted.add('unsupported_media_url')

        details = data.get('mediaDetails')
        if details is not None:
            if not isinstance(details, list):
                omitted.add('malformed_media')
                details = []
            if len(details) > 64:
                omitted.add('candidate_limit')
            for index, media in enumerate(details[:64], 1):
                if not isinstance(media, dict):
                    omitted.add('malformed_media')
                    continue
                availability = media.get('ext_media_availability')
                if availability is not None and (not isinstance(availability, dict)
                                                 or availability.get('status') != 'Available'):
                    omitted.add('unavailable_media')
                    continue
                if media.get('type') == 'photo':
                    add(media.get('media_url_https'), 'image', None, 'photo_' + str(index))
                elif media.get('type') in ('video', 'animated_gif'):
                    info = media.get('video_info')
                    variants = info.get('variants') if isinstance(info, dict) else None
                    self._videos(variants, 'video_' + str(index), add, omitted)
                else:
                    omitted.add('unsupported_media')
        # Native top-level aliases are independent optional representations.
        # A malformed mediaDetails branch cannot erase available alias bytes.
        photos = data.get('photos', [])
        if isinstance(photos, list):
            if len(photos) > 64:
                omitted.add('candidate_limit')
            for index, photo in enumerate(photos[:64], 1):
                if isinstance(photo, dict):
                    add(photo.get('url'), 'image', None, 'alias_photo_' + str(index))
                else:
                    omitted.add('malformed_media')
        else:
            omitted.add('malformed_media')
        video = data.get('video')
        if isinstance(video, dict):
            availability = video.get('mediaAvailability')
            if availability is not None and (not isinstance(availability, dict)
                                             or availability.get('status') != 'Available'):
                omitted.add('unavailable_media')
            else:
                self._videos(video.get('variants'), 'alias_video_1', add, omitted, legacy=True)
        elif video is not None:
            omitted.add('malformed_media')
        return representations

    @staticmethod
    def _videos(variants, prefix, add, omitted, *, legacy=False):
        if not isinstance(variants, list):
            omitted.add('malformed_media')
            return
        if len(variants) > 64:
            omitted.add('candidate_limit')
        for index, variant in enumerate(variants[:64], 1):
            if not isinstance(variant, dict):
                omitted.add('malformed_media')
                continue
            mime = variant.get('type' if legacy else 'content_type')
            if mime == 'video/mp4':
                add(variant.get('src' if legacy else 'url'), 'video', mime, prefix + '_' + str(index))
            else:
                omitted.add('hls' if mime in ('application/x-mpegURL', 'application/vnd.apple.mpegurl')
                            else 'unsupported_video')

    def resolve(self, url, host_ctx):
        self.unsupported_representations = ()
        if not isinstance(host_ctx, Mapping):
            raise ValueError('x_host_context_required')
        if host_ctx.get('capture_original') is True:return self._resolve_content(url,host_ctx)
        try:
            source_id = _source_id(url)
        except (ValueError, TypeError, AttributeError):
            raise ProviderResolutionError('unsupported') from None
        now = self.clock()
        snapshot_end = now + timedelta(seconds=SHARE_TTL_SECONDS)
        if 'x_expires_at' in host_ctx:
            try:
                snapshot_end = min(snapshot_end, instant(host_ctx['x_expires_at']))
            except (ValueError, TypeError, AttributeError):
                raise ProviderResolutionError('unavailable') from None
        link_end = min(snapshot_end, now + timedelta(seconds=LINK_TTL_SECONDS))
        if link_end <= now:
            raise ProviderResolutionError('unavailable')
        try:
            data = self._read_page(source_id, link_end.isoformat())
        except FetchError as exc:
            # The retired request shape gives a bad request, not an access grant.
            # Only this observed 400 permits the documented anonymous oEmbed API.
            if exc.http_status != 400: raise
            raw_url = _oembed_url(source_id)
            data = self._fetch_json(raw_url, link_end.isoformat())
            handle, title = _oembed_details(data, source_id)
            candidate = Candidate('original_oembed', 'text', 'application/json', source_id + '-oembed.json',
                self.locators.issue(raw_url, link_end.isoformat()), link_end.isoformat())
            self.unsupported_representations = ('media_unavailable',)
            return LinkResolution('x', source_id, 'https://x.com/' + handle + '/status/' + source_id,
                'text', title, handle, None, 'public', now.isoformat(), snapshot_end.isoformat(), (candidate,))
        # The positive proof is a complete matching Tweet returned by the fixed
        # anonymous public-embed source, not the absence of a private boolean.
        if (not isinstance(data, dict) or data.get('__typename') != 'Tweet'
                or data.get('id_str') != source_id or 'error' in data or 'errors' in data):
            raise ProviderResolutionError('unavailable')
        user = data.get('user')
        if (not isinstance(user, dict) or not isinstance(user.get('screen_name'), str)
                or not _HANDLE.fullmatch(user['screen_name'])
                or ('protected' in user and user['protected'] is not False)
                or ('possibly_sensitive' in data and data['possibly_sensitive'] is not False)):
            # Conflicting/restricted markers are not a new private-access API.
            raise ProviderResolutionError('unavailable')
        try:
            published_at = instant(data['created_at']).isoformat()
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ProviderResolutionError('unavailable') from None
        if not isinstance(data.get('text'), str):
            raise ProviderResolutionError('unavailable')
        omitted = {'json_snapshot'}
        for key, label in (('quoted_tweet', 'quoted_tweet'), ('parent', 'thread'),
                           ('note_tweet', 'long_text'), ('card', 'card')):
            if key in data:
                omitted.add(label)
        plans = self._representations(data, link_end, omitted)
        self.unsupported_representations = tuple(sorted(omitted))
        if not plans:
            raise ProviderResolutionError('unsupported')
        if self.clock() >= link_end:
            raise ProviderResolutionError('unavailable')
        # Parse/validate all representations before issuing any opaque locator.
        candidates = tuple(Candidate(cid, kind, mime, name, self.locators.issue(raw_url, expiry), expiry)
                           for cid, kind, mime, name, raw_url, expiry in plans)
        return LinkResolution('x', source_id, 'https://x.com/' + user['screen_name'] + '/status/' + source_id,
                              'video' if any(c.kind == 'video' for c in candidates) else 'image',
                              _metadata(data['text']), user['screen_name'], published_at, 'public',
                              now.isoformat(), snapshot_end.isoformat(), candidates)

    def _resolve_content(self,url,host_ctx):
        try:source_id=_source_id(url)
        except ValueError:raise ProviderResolutionError('unsupported') from None
        mode=host_ctx.get('x_content_source','oembed')
        if mode not in ('oembed','syndication','fxembed'):raise ValueError('x_content_source_invalid')
        now=self.clock();end=now+timedelta(seconds=SHARE_TTL_SECONDS)
        if host_ctx.get('x_expires_at') is not None:end=min(end,instant(host_ctx['x_expires_at']))
        link_end=min(end,now+timedelta(seconds=LINK_TTL_SECONDS))
        if link_end<=now:raise ProviderResolutionError('unavailable')
        target=(_oembed_url(source_id) if mode=='oembed' else 'https://api.fxtwitter.com/status/'+source_id
            if mode=='fxembed' else 'https://cdn.syndication.twimg.com/tweet-result?id='+source_id+'&lang=en&token=0')
        def inspect(target,mode):
            guard=_ContentTransport(self.fetcher.transport,source_id,mode)
            reader=SecureFetcher(self.fetcher.root,resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None),transport=guard,clock=self.clock,
                max_bytes=min(_PAGE_LIMIT,self.fetcher.max_bytes),max_redirects=self.fetcher.max_redirects,deadline=self.fetcher.deadline)
            if reader.root_identity!=self.fetcher.root_identity:raise FetchError('staging_changed')
            stage=reader.fetch(Candidate('inspect_x','web','application/json',None,'locator:inspection',link_end.isoformat()),target)
            return reader,guard,stage
        try:reader,guard,stage=inspect(target,mode)
        except FetchError as exc:
            # Invalid/not-found structured endpoint permits one independent public
            # embed snapshot, never another Fx call or an access/challenge retry.
            if mode!='fxembed' or exc.http_status not in (400,404):raise
            mode='oembed';target=_oembed_url(source_id);reader,guard,stage=inspect(target,mode)
        try:
            raw=self._stage_json(stage,raw=True);parsed=parse_original(raw,source_id)
            if (mode=='fxembed' and parsed['source_kind']!='fxembed'
                or mode=='oembed' and parsed['source_kind']!='oembed'):
                raise ValueError('x_source_shape_mismatch')
            final=guard.final_url or target;cid='original_'+mode
            candidate=Candidate(cid,'text','application/json',source_id+'-'+cid+'.json',self.locators.issue(final,link_end.isoformat()),link_end.isoformat())
            candidates=[candidate]
            for asset in parsed['assets'][:63]:
                if asset['kind']!='image' or not asset['url'] or not asset['mime']:continue
                candidates.append(Candidate(asset['candidate_id'],'image',asset['mime'],source_id+'-'+asset['asset_id']+'.'+asset['mime'].split('/')[1],
                    self.locators.issue(asset['url'],link_end.isoformat()),link_end.isoformat()))
            title=(_oembed_details(json.loads(raw),source_id)[1] if mode=='oembed' else _metadata(parsed['text']));published=None
            resolution=LinkResolution('x',source_id,'https://x.com/'+parsed['author']+'/status/'+source_id,
                'web' if len(candidates)>1 else 'text',title,parsed['author'],published,'public',now.isoformat(),end.isoformat(),tuple(candidates))
            resolution.validate();self.fetcher.bind_capture(candidate,final,stage);stage=None
            self._resolved_content=(resolution,parsed)
            self.unsupported_representations=tuple(parsed['missing_reasons'])
            return resolution
        except FetchError:raise
        except ValueError:raise ProviderResolutionError('unavailable') from None
        finally:
            if stage is not None:reader.discard(stage)

    def describe_candidates(self,resolution):
        roles={}
        if getattr(self,'_resolved_content',(None,))[0]==resolution:roles={a['candidate_id']:a['role'] for a in self._resolved_content[1]['assets']}
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.mime=='application/json' else roles.get(c.candidate_id,'content'),priority=100) for c in resolution.candidates}

    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id not in ('original_oembed','original_syndication','original_fxembed'):return None
        self.validate_original(resolution,candidate,stage)
        return original_completeness(self._stage_json(stage,raw=True),resolution.source_id)
