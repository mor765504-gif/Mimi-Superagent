"""Bounded YouTube watch-page leaf; host owns networking and locator authority.

Supported: watch/youtu.be/shorts inputs; embedded ytInitialPlayerResponse JSON;
metadata and direct, non-DRM, non-live formats/adaptiveFormats. A watch-page
candidate is a real HTML source snapshot, never fabricated metadata/media bytes.
No player JS/signature/n solver, Innertube API, cookies, PO tokens, manifests,
SABR, segments, authentication or media muxing. Direct URLs remain acquisition
claims until the host fetches/verifies/adopts them; this module does not adopt.

Host injects SecureFetcher, bound EphemeralLocators and clock in the constructor
or host_ctx keys fetcher/locators/clock. All page redirects use SecureFetcher.
Schema reference (inspection only, no copied extractor/runtime dependency):
https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/youtube/_video.py
"""
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
import os
import re
import stat
from urllib.parse import parse_qs

from ..contracts import (
    Candidate, LinkResolution, LINK_TTL_SECONDS, SHARE_TTL_SECONDS,
    instant, safe_url,
)
from ..fetch import SecureFetcher, FetchError, VerifiedStage, fingerprint
from ..errors import ProviderResolutionError
from ..locators import EphemeralLocators

PAGE_MAX_BYTES = 4 * 1024 * 1024
_VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
_ASSIGNMENT = re.compile(
    r'(?:\b(?:var\s+)?ytInitialPlayerResponse|'
    r'\bwindow\s*\.\s*ytInitialPlayerResponse|'
    r'\bwindow\s*\[\s*[\'"]ytInitialPlayerResponse[\'"]\s*\])\s*=\s*'
)
_MIME_EXTENSIONS = {
    'video/mp4': 'mp4', 'video/webm': 'webm',
    'audio/mp4': 'm4a', 'audio/webm': 'webm', 'audio/ogg': 'ogg',
}


class YouTubeError(ValueError):
    """Finite sanitized reason only; never include page text, URLs or cookies."""


def _propagate_http_failure(error):
    """Pass only frozen typed HTTP evidence; never infer from text or causes."""
    if not isinstance(error, FetchError):
        return
    try:
        code = getattr(error, 'http_status', None)
    except Exception:
        return
    if type(code) is int and 100 <= code <= 599:
        raise FetchError('http_failed', http_status=code) from None


def _identity(url):
    try:
        parsed = safe_url(url)
        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=100)
        if parsed.hostname in ('youtu.be', 'www.youtu.be'):
            video_id = parsed.path.removeprefix('/')
            if 'v' in query:
                raise ValueError()
        elif parsed.hostname in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'):
            if parsed.path == '/watch':
                values = query.get('v', [])
                if len(values) != 1:
                    raise ValueError()
                video_id = values[0]
            elif parsed.path.startswith('/shorts/'):
                video_id = parsed.path[len('/shorts/'):]
                if 'v' in query:
                    raise ValueError()
            else:
                raise ValueError()
        else:
            raise ValueError()
        if _VIDEO_ID.fullmatch(video_id) is None:
            raise ValueError()
        return video_id, 'https://www.youtube.com/watch?v=' + video_id
    except Exception:
        raise YouTubeError('youtube_url_unsupported') from None


def _unique_object(pairs):
    value = {}
    for key, child in pairs:
        if key in value:
            raise ValueError('duplicate_json_key')
        value[key] = child
    return value


def _invalid_constant(value):
    raise ValueError('invalid_json_constant')


def _player_response(data):
    try:
        text = data.decode('utf-8')
        decoder = json.JSONDecoder(object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        responses = []
        # Decode balanced JSON with its strings/escapes, never evaluate JS.
        for match in _ASSIGNMENT.finditer(text):
            if len(responses) >= 8:
                raise YouTubeError('youtube_payload_ambiguous')
            value, _ = decoder.raw_decode(text, match.end())
            if not isinstance(value, dict):
                raise ValueError()
            responses.append(value)
        if not responses:
            raise ValueError()
        if any(value != responses[0] for value in responses[1:]):
            raise YouTubeError('youtube_payload_ambiguous')
        return responses[0]
    except YouTubeError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise YouTubeError('youtube_payload_unsupported') from None


def _object(value):
    return value if isinstance(value, dict) else {}


def _reason_text(playability):
    reason = playability.get('reason')
    reason = reason if isinstance(reason, str) else ''
    renderer = _object(_object(playability.get('errorScreen')).get('playerErrorMessageRenderer'))
    # Structured fallback is used only to classify, never returned to the caller.
    for field in ('reason', 'subreason'):
        item = _object(renderer.get(field))
        simple = item.get('simpleText')
        if isinstance(simple, str):
            reason += ' ' + simple
        runs = item.get('runs')
        if isinstance(runs, list):
            reason += ' ' + ' '.join(row['text'] for row in runs[:64]
                                    if isinstance(row, dict) and isinstance(row.get('text'), str))
    return reason.lower()


def _check_playability(response):
    playability = _object(response.get('playabilityStatus'))
    if playability.get('status') == 'OK':
        return
    reason = _reason_text(playability)
    if 'too many requests' in reason or 'rate limit' in reason:
        code = 'rate_limited'
    elif 'private video' in reason:
        code = 'private'
    elif any(word in reason for word in ('removed by', 'has been removed', 'deleted')):
        code = 'deleted'
    elif playability.get('status') in ('LOGIN_REQUIRED', 'AGE_CHECK_REQUIRED', 'AGE_VERIFICATION_REQUIRED'):
        code = 'authentication_required'
    else:
        code = 'unavailable'
    if code in ('private', 'deleted', 'rate_limited', 'unavailable'):
        raise ProviderResolutionError(code) from None
    raise YouTubeError('youtube_' + code)


def _metadata_text(value):
    if not isinstance(value, str):
        return None
    # Title/author are free text; strip query-bearing links rather than allowing
    # signed links hidden in those metadata fields into a public receipt.
    value = re.sub(r'https?://[^\s<>"\']+\?[^\s<>"\']*', '[redacted URL]', value, flags=re.I)
    value = re.sub(r'(?i)\b(?:cookie|authorization)\s*:[^\r\n]*', '[redacted]', value)
    value = ' '.join(''.join(' ' if ord(c) < 32 else c for c in value).split())
    return value[:4096] or None


def _published_at(microformat):
    value = microformat.get('publishDate') or microformat.get('uploadDate')
    # Date-only platform metadata does not identify an instant/timezone.
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        instant(value)
        return value
    except ValueError:
        return None


def _relative_expiry(streaming, now, end):
    if 'expiresInSeconds' not in streaming:
        return end
    value = streaming['expiresInSeconds']
    if type(value) is int:
        seconds = value
    elif isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value):
        seconds = int(value)
    else:
        return None
    if seconds <= 0:
        return None
    return min(end, now + timedelta(seconds=min(seconds, LINK_TTL_SECONDS)))


def _format(row, now, media_end):
    if not isinstance(row, dict) or media_end is None:
        return None
    if (row.get('drmFamilies') or row.get('drmTrackType') or row.get('targetDurationSec')
            or row.get('type') == 'FORMAT_STREAM_TYPE_OTF'
            or row.get('signatureCipher') or row.get('cipher')):
        return None
    itag = row.get('itag')
    if type(itag) is int:
        itag = str(itag)
    if not isinstance(itag, str) or re.fullmatch(r'[0-9]{1,6}', itag) is None:
        return None
    mime = row.get('mimeType')
    if not isinstance(mime, str):
        return None
    mime = mime.split(';', 1)[0].strip().lower()
    if mime not in _MIME_EXTENSIONS:
        return None
    raw_url = row.get('url')
    try:
        parsed = safe_url(raw_url, ephemeral=True)
        if (parsed.scheme != 'https' or parsed.hostname is None
                or not parsed.hostname.endswith('.googlevideo.com')
                or parsed.path != '/videoplayback'):
            return None
        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=100)
        if any(key in query for key in ('n', 's', 'sq', 'otf', 'sabr')):
            return None
        end = media_end
        for value in query.get('expire', []):
            if re.fullmatch(r'[0-9]{1,12}', value) is None:
                return None
            end = min(end, datetime.fromtimestamp(int(value), timezone.utc))
        if end <= now:
            return None
        return 'format-' + itag, mime.split('/')[0], mime, raw_url, end
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _read_page_stage(fetcher, stage):
    """Existing bounded private reader, shared by resolve and semantic validation."""
    if (type(stage) is not VerifiedStage or type(stage.bytes) is not int
            or not 0 < stage.bytes <= PAGE_MAX_BYTES
            or re.fullmatch(r'stage-[0-9a-f]{32}', stage.name) is None):
        raise FetchError('staged_page_invalid')
    fetcher.verify(stage)
    # Pin the staging parent and descriptor; never follow an arbitrary path.
    root_fd = fetcher._root_fd()
    try:
        fd = os.open(stage.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
    finally:
        os.close(root_fd)
    with os.fdopen(fd, 'rb') as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or fingerprint(before) != stage.fingerprint:
            raise FetchError('staged_file_changed')
        data = source.read(PAGE_MAX_BYTES + 1)
        if (len(data) != stage.bytes or len(data) > PAGE_MAX_BYTES
                or fingerprint(os.fstat(source.fileno())) != stage.fingerprint):
            raise FetchError('staged_file_changed')
    fetcher.verify(stage)
    return data


class YouTubeProvider:
    def __init__(self, *, fetcher=None, locators=None, clock=None):
        self.fetcher = fetcher
        self.locators = locators
        self.clock = clock
        self._original_fetcher = fetcher

    def can_handle(self, url) -> bool:
        try:
            _identity(url)
            return True
        except YouTubeError:
            return False

    def describe_auxiliary(self,info,requested_url,**kwargs):
        from ..youtube_auxiliary import describe
        return describe(info,requested_url,**kwargs)

    def _page(self, fetcher, url, expires_at):
        # Reuse the actual foundation path and identical host resolver/transport,
        # with an independent small page budget, never an unguarded HTTP client.
        stage = None
        try:
            bounded = SecureFetcher(
                fetcher.root, resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None), transport=fetcher.transport,
                clock=fetcher.clock, max_bytes=min(fetcher.max_bytes, PAGE_MAX_BYTES),
                max_redirects=fetcher.max_redirects,
                deadline=fetcher.deadline,
            )
            if bounded.root_identity != fetcher.root_identity:
                raise FetchError('staging_changed')
            request = Candidate('resolution-page', 'web', 'text/html', None,
                                'locator:resolution_page', expires_at)
            stage = bounded.fetch(request, url)
            return _read_page_stage(bounded, stage)
        except Exception as exc:
            _propagate_http_failure(exc)
            raise YouTubeError('youtube_page_fetch_failed') from None
        finally:
            if stage is not None:
                try:
                    bounded.discard(stage)
                except Exception as exc:
                    _propagate_http_failure(exc)
                    # Do not delete an unknown/replaced file or expose its path.
                    raise YouTubeError('youtube_page_cleanup_failed') from None

    def validate_original(self, resolution: LinkResolution, candidate: Candidate,
                          stage: VerifiedStage) -> None:
        """Validate actual HTML original bytes, not inspection metadata or authority.

        No network/refetch, credentials, writes, deletion or metadata mutation.
        Supported player payload/identity only; no full-page completeness or
        equality-to-inspection promise. Binary candidates retain host policy.
        """
        try:
            if type(resolution) is not LinkResolution or type(candidate) is not Candidate:
                raise ProviderResolutionError('unsupported')
            resolution.validate(); candidate.validate()
            video_id, canonical_url = _identity(resolution.canonical_url)
            if (resolution.source != 'youtube' or resolution.source_id != video_id
                    or resolution.canonical_url != canonical_url
                    or candidate not in resolution.candidates
                    or candidate.candidate_id != 'watch-page' or candidate.kind != 'web'
                    or candidate.mime != 'text/html'):
                raise ProviderResolutionError('unsupported')
            fetcher = self.fetcher if self.fetcher is not None else self._original_fetcher
            if not isinstance(fetcher, SecureFetcher):
                raise ProviderResolutionError('unavailable')
            data = _read_page_stage(fetcher, stage)
            try:
                response = _player_response(data)
            except YouTubeError:
                raise ProviderResolutionError('unsupported') from None
            details = _object(response.get('videoDetails'))
            # An explicit different identity cannot supply private/deleted proof
            # about the trusted source, even if its reason text says otherwise.
            if details.get('videoId') is not None and details.get('videoId') != video_id:
                raise ProviderResolutionError('unsupported')
            status = _object(response.get('playabilityStatus')).get('status')
            if status not in ('OK', 'ERROR', 'UNPLAYABLE', 'LOGIN_REQUIRED',
                              'AGE_CHECK_REQUIRED', 'AGE_VERIFICATION_REQUIRED'):
                raise ProviderResolutionError('unavailable')
            try:
                _check_playability(response)
            except YouTubeError:
                # Login/bot/age challenge alone does not prove source private.
                raise ProviderResolutionError('unavailable') from None
            if details.get('videoId') != video_id or type(details.get('isPrivate')) is not bool:
                raise ProviderResolutionError('unavailable')
            microformat = _object(_object(response.get('microformat')).get('playerMicroformatRenderer'))
            if resolution.access == 'public' and (details['isPrivate'] or microformat.get('isUnlisted') is True):
                raise ProviderResolutionError('private')
            return None
        except ProviderResolutionError:
            raise
        except Exception:
            raise ProviderResolutionError('unavailable') from None

    def resolve(self, url, host_ctx: Mapping) -> LinkResolution:
        video_id, canonical_url = _identity(url)
        if not isinstance(host_ctx, Mapping):
            raise YouTubeError('youtube_host_configuration_required')
        fetcher = self.fetcher if self.fetcher is not None else host_ctx.get('fetcher')
        locators = self.locators if self.locators is not None else host_ctx.get('locators')
        clock = self.clock if self.clock is not None else host_ctx.get('clock')
        if not isinstance(fetcher, SecureFetcher) or not isinstance(locators, EphemeralLocators):
            raise YouTubeError('youtube_host_configuration_required')
        # Remember only the effective trusted host dependency for context injection.
        self._original_fetcher = fetcher
        clock = clock if clock is not None else fetcher.clock
        if not callable(clock):
            raise YouTubeError('youtube_host_configuration_required')
        try:
            started = clock()
            if not isinstance(started, datetime) or started.tzinfo is None or started.utcoffset() is None:
                raise ValueError()
            started = started.astimezone(timezone.utc)
        except Exception:
            raise YouTubeError('youtube_clock_invalid') from None
        page_end = started + timedelta(seconds=LINK_TTL_SECONDS)
        response = _player_response(self._page(fetcher, canonical_url, page_end.isoformat()))
        _check_playability(response)
        details = _object(response.get('videoDetails'))
        if details.get('videoId') != video_id:
            raise YouTubeError('youtube_video_id_mismatch')
        if type(details.get('isPrivate')) is not bool:
            raise YouTubeError('youtube_access_unknown')
        microformat = _object(_object(response.get('microformat')).get('playerMicroformatRenderer'))
        # Unlisted content is conservatively private for downstream Q admission.
        access = 'private' if details['isPrivate'] or microformat.get('isUnlisted') is True else 'public'
        streaming = _object(response.get('streamingData'))
        media_end = _relative_expiry(streaming, started, page_end)
        descriptors = [('watch-page', 'web', 'text/html', canonical_url, page_end)]
        seen = {'watch-page'}
        if details.get('isLiveContent') is not True:
            for field in ('formats', 'adaptiveFormats'):
                rows = streaming.get(field)
                if not isinstance(rows, list):
                    continue
                for row in rows[:256]:
                    descriptor = _format(row, started, media_end)
                    if descriptor is not None and descriptor[0] not in seen and len(descriptors) < 64:
                        descriptors.append(descriptor)
                        seen.add(descriptor[0])
        # No raw signed URLs in Candidate/LinkResolution or exception messages.
        # Each real representation is issued into the host's bound vault only.
        try:
            candidates = []
            for candidate_id, kind, mime, raw_url, end in descriptors:
                name = (video_id + '.html' if candidate_id == 'watch-page' else
                        video_id + '-' + candidate_id + '.' + _MIME_EXTENSIONS[mime])
                candidates.append(Candidate(candidate_id, kind, mime, name,
                                            locators.issue(raw_url, end.isoformat()), end.isoformat()))
            return LinkResolution(
                'youtube', video_id, canonical_url, 'video',
                _metadata_text(details.get('title')), _metadata_text(details.get('author')),
                _published_at(microformat), access, started.isoformat(),
                (started + timedelta(seconds=SHARE_TTL_SECONDS)).isoformat(), tuple(candidates),
            )
        except Exception as exc:
            _propagate_http_failure(exc)
            raise YouTubeError('youtube_locator_or_contract_failed') from None
