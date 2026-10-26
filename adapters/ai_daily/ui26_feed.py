"""UI26 read-only Feed projection. No user state, domain database or external writes.

Identity v1: feed:<provider>:<percent-encoded native_key>. AI daily uses its
original story URL (never issue number/title/index); Bilibili uses BV identity.
The canonical projection lives here; the lab only adapts this service.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit
import importlib.util
import os
import threading

from . import feed
from .mcp_server import Source


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def safe_url(value):
    if not isinstance(value, str) or any(ord(c) <= 32 for c in value):
        raise ValueError('source URL must be an absolute HTTP(S) URL')
    parts = urlsplit(value)
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
        raise ValueError('source URL must be an absolute HTTP(S) URL')
    host = parts.hostname.lower()
    if ':' in host:
        host = '[' + host + ']'
    port = parts.port
    if port and not (parts.scheme.lower() == 'https' and port == 443 or parts.scheme.lower() == 'http' and port == 80):
        host += ':' + str(port)
    return urlunsplit((parts.scheme.lower(), host, parts.path or '/', parts.query, ''))


def content_id(provider, native_key):
    if provider not in ('ai_daily', 'bilibili') or not isinstance(native_key, str) or not native_key.strip():
        raise ValueError('provider and stable native key required')
    return 'feed:' + provider + ':' + quote(native_key, safe='')


def project_item(provider, native_key, *, title, url, author=None, published_at=None,
                 summary=None, points=None, fetched_at=None, as_of=None, provenance=None):
    # Validate without rewriting the link users open (anchors/playlist parts
    # can matter); normalization is used only for identity keys.
    safe_url(url)
    if points is not None and (not isinstance(points, list) or not all(isinstance(p, str) for p in points)):
        raise ValueError('source points must be strings')
    return {'content_id': content_id(provider, native_key), 'provider': provider,
            'native_key': native_key, 'title': str(title or ''), 'url': url,
            'author': author or None, 'published_at': published_at or None,
            'summary': summary or None, 'points': list(points or []),
            'fetched_at': fetched_at, 'as_of': as_of,
            'freshness': 'unknown', 'provenance': {
                **(provenance or {}), 'provider': provider, 'native_key': native_key,
                'source_url': url}}


def project_issues(issues, *, fetched_at=None, as_of=None, provenance=None):
    items = {}
    for issue in issues:
        for section in issue['sections']:
            for story in section['items']:
                # Missing original links cannot be safely identified by RSS #n.
                key = safe_url(story.get('url'))
                item = project_item('ai_daily', key, title=story['title'], url=story['url'],
                                    summary=story.get('summary'), fetched_at=fetched_at, as_of=as_of,
                                    provenance={**(provenance or {}), 'issue_url': issue['link'],
                                                'issue_date': issue['date'], 'section': section['name']})
                # Issues arrive newest first; an older repeated story cannot overwrite it.
                items.setdefault(item['content_id'], item)
    return list(items.values())


class AiDailyProvider:
    """Uses the existing RSS parser and Source TTL cache, with truthful timestamps.

    Saved RSS is a source artifact, not a newly fetched feed. Its mtime is as_of;
    the publisher's issue date is NOT fabricated into a story publication time.
    """
    def __init__(self, source, *, artifact=None, clock=utcnow):
        self.source, self.artifact, self.clock = source, artifact, clock
        self._source_at, self._fetched_at, self._as_of = None, None, None
        self._artifact_signature = None

    @classmethod
    def from_file(cls, path):
        artifact = Path(path)
        return cls(Source(artifact.read_bytes), artifact=artifact)

    @classmethod
    def from_network(cls):
        return cls(Source(feed.fetch))

    def read(self):
        if self.artifact:
            stat = self.artifact.stat()
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            if signature != self._artifact_signature:
                self.source._issues = None
                self._artifact_signature = signature
        issues = self.source.issues()
        if self.source._at != self._source_at:
            self._source_at = self.source._at
            if self.artifact:
                self._as_of = datetime.fromtimestamp(self.artifact.stat().st_mtime, timezone.utc).isoformat()
            else:
                self._fetched_at = self._as_of = self.clock()
        origin = {'reader': 'ai_daily.Source.issues', 'mode': 'artifact' if self.artifact else 'network'}
        return {'items': project_issues(issues, fetched_at=self._fetched_at, as_of=self._as_of,
                                       provenance=origin), 'fetched_at': self._fetched_at,
                'as_of': self._as_of, 'provenance': origin}


class FeedService:
    """Read-only aggregation with per-principal stale cache and source failures.

    providers may be a map, or a trusted host callable(principal)->map for
    per-user bindings. Never pass browser-provided identity into that callable.
    """
    def __init__(self, providers, *, max_age_s=600, clock=utcnow):
        self.providers, self.max_age_s, self.clock = providers, max_age_s, clock
        self._cache, self._lock = {}, threading.RLock()

    def _freshness(self, fetched_at):
        if not isinstance(fetched_at, str) or not fetched_at:
            return 'unknown'
        try:
            when, now = datetime.fromisoformat(fetched_at.replace('Z', '+00:00')), datetime.fromisoformat(self.clock().replace('Z', '+00:00'))
            age = (now - when).total_seconds()
            return 'fresh' if 0 <= age <= self.max_age_s else 'stale' if age > self.max_age_s else 'unknown'
        except (TypeError, ValueError):
            return 'unknown'

    def snapshot(self, identity, query=''):
        principal = identity.get('principal')
        if identity.get('authenticated') is not True or not isinstance(principal, str) or not principal:
            raise PermissionError('trusted principal required')
        with self._lock:
            providers = self.providers(principal) if callable(self.providers) else self.providers
            items, sources = {}, []
            for name in ('ai_daily', 'bilibili'):
                provider = providers.get(name)
                key = (principal, name)
                error = None
                try:
                    if provider is None:
                        raise LookupError('source is not configured')
                    data = provider.read()
                    # Validate a complete snapshot before replacing last good cache.
                    checked = {}
                    for raw in data['items']:
                        item = deepcopy(raw)
                        if item['provider'] != name or item['content_id'] != content_id(name, item['native_key']):
                            raise ValueError('inconsistent source identity')
                        safe_url(item['url'])
                        if item['content_id'] in checked and checked[item['content_id']]['url'] != item['url']:
                            raise ValueError('source identity collision')
                        checked[item['content_id']] = item
                    data = {**data, 'items': list(checked.values())}
                    self._cache[key] = deepcopy(data)
                except (OSError, ValueError, KeyError, TypeError, LookupError, feed.FeedUnavailable):
                    # Do not expose raw file paths, source credentials or source exception text.
                    error = 'SOURCE_UNAVAILABLE' if provider else 'SOURCE_NOT_CONFIGURED'
                    if provider is None:
                        # Removing a trusted binding can mean access revocation;
                        # cached data must not bypass that change.
                        self._cache.pop(key, None)
                    data = deepcopy(self._cache.get(key, {'items': [], 'fetched_at': None, 'as_of': None}))
                freshness = ('stale' if data['items'] else 'unavailable') if error else self._freshness(data.get('fetched_at'))
                sources.append({'provider': name, 'status': 'unavailable' if error else 'ok',
                                'freshness': freshness, 'error': error,
                                'fetched_at': data.get('fetched_at'), 'as_of': data.get('as_of')})
                for item in data['items']:
                    item['freshness'] = freshness
                    items[item['content_id']] = item
            words = query.lower().split()
            values = [item for item in items.values()
                      if all(word in (item['title'] + ' ' + (item['summary'] or '')).lower() for word in words)]
            return {'items': values, 'sources': sources, 'as_of': self.clock()}

    def detail(self, identity, item_id):
        return next((item for item in self.snapshot(identity)['items'] if item['content_id'] == item_id), None)


def configured_service(config=None):
    """Concrete host binding. No reads/network until a request calls snapshot().

    Bilibili is deliberately opt-in with a host-selected runtime version and
    reader artifact. It never imports or runs bili_job.main or bili_api.post.
    """
    config = os.environ if config is None else config
    providers = {}
    path = config.get('UI26_AI_DAILY_FEED_FILE')
    if path:
        providers['ai_daily'] = AiDailyProvider.from_file(path)
    elif config.get('UI26_AI_DAILY_ALLOW_NETWORK') == '1':
        providers['ai_daily'] = AiDailyProvider.from_network()
    bili_path, version = config.get('UI26_BILI_REPORTS_FILE'), config.get('UI26_BILI_RUNTIME_VERSION')
    if bili_path and version:
        module_path = Path(__file__).resolve().parents[2] / 'deploy/mimi-bili/ui26_feed.py'
        spec = importlib.util.spec_from_file_location('ui26_bili_feed', module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        providers['bilibili'] = module.BiliArtifactProvider(
            bili_path, runtime_version=version, artifact_root=config.get('UI26_BILI_ARTIFACT_ROOT'))
    return FeedService(providers)
