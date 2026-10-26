"""Source consumers; video and author scores are separate trusted source facts.

Legacy browsing supplies neither numeric score. Missing source policy stays
pending; U24 votes and author subscription scores never become video ratings.
"""
from __future__ import annotations
from dataclasses import dataclass
import math
import re
from bili_api import BiliAPIError, _positive


def native_video(video):
    if (not isinstance(video, dict) or not isinstance(video.get('bvid'), str)
            or re.fullmatch(r'BV[1-9A-HJ-NP-Za-km-z]{10}', video['bvid']) is None):
        raise ValueError('Canonical native Bilibili bvid required')
    if video.get('content_id') != 'bilibili:' + video['bvid']:
        raise ValueError('content_id must bind provider and native bvid')
    return {'content_id': video['content_id'], 'bvid': video['bvid'],
            'aid': _positive(video.get('aid')), 'mid': _positive(video.get('mid'))}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class RatingPolicy:
    video_threshold: float | None = None
    author_threshold: float | None = None

    def __post_init__(self):
        if any(value is not None and not finite(value)
               for value in (self.video_threshold, self.author_threshold)):
            raise ValueError('Finite trusted thresholds required; None means pending policy')


@dataclass(frozen=True)
class SourceRating:
    event_id: str
    video_score: float | None
    author_score: float | None = None

    def __post_init__(self):
        if not isinstance(self.event_id, str) or not self.event_id.strip() or len(self.event_id) > 512:
            raise ValueError('Stable source rating event identity required')
        if any(value is not None and not finite(value)
               for value in (self.video_score, self.author_score)):
            raise ValueError('Finite source scores required; votes are not scores')


class _SourceWriteDenied(PermissionError):
    """Known permission refusal before any external write, never authorization."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class BiliPreferencesConsumer:
    def __init__(self, preferences, api, *, authorized, threshold=None,
                 author_threshold=None, folder_id=None):
        self.preferences, self.api = preferences, api
        self.policy = RatingPolicy(threshold, author_threshold)
        self.folder_id = _positive(folder_id) if folder_id is not None else None
        self.authorized = authorized

    def _require_write_grant(self, principal, operation):
        if self.authorized(principal, operation) is not True:
            raise _SourceWriteDenied('source_not_authorized')

    def browse(self, principal, profile, keyword):
        decision = self.preferences.browse_decision(principal, profile)
        if not decision['allowed']:
            return decision
        if self.authorized(principal, 'browse') is not True:
            return {**decision, 'allowed': False, 'reason': 'source_not_authorized'}
        return {**decision, 'source_receipt': self.api.search(keyword)}

    def rated(self, principal, profile, video, score, rating_id, *, author_score=None):
        event = SourceRating(rating_id, score, author_score)
        video = native_video(video)
        results = {}
        verified = False
        for operation, consumer, value, threshold in (
                ('collect', 'bili_collect', event.video_score, self.policy.video_threshold),
                ('follow', 'bili_follow', event.author_score, self.policy.author_threshold)):
            current = self.preferences.get(principal, profile)
            try:
                self._require_write_grant(principal, operation)
            except _SourceWriteDenied as exc:
                current = self.preferences.get(principal, profile)
                results[operation] = {'allowed': False, 'reason': exc.code, 'version': current['version']}
                continue
            if threshold is None or value is None:
                results[operation] = {'allowed': False, 'reason': 'rating_policy_pending' if threshold is None else 'rating_source_pending',
                                      'version': current['version']}
                continue
            if operation == 'collect' and self.folder_id is None:
                results[operation] = {'allowed': False, 'reason': 'favorite_folder_pending', 'version': current['version']}
                continue
            payload = {**video, 'score': value, 'threshold': threshold}
            if operation == 'collect':
                payload['folder_id'] = self.folder_id
            key = event.event_id + ':' + video['content_id']
            decision = self.preferences.begin_effect(principal, profile, consumer, key, payload)
            results[operation] = {**decision, 'rating_id': event.event_id}
            if not decision['allowed']:
                continue
            # Recheck current source grant after reservation, immediately before
            # the actual action; revocation must not consume external writes.
            try:
                self._require_write_grant(principal, operation)
                if not verified:
                    if native_video(self.api.resolve_video(video['bvid'])) != video:
                        raise BiliAPIError('NATIVE_IDENTITY_MISMATCH')
                    verified = True
                # Identity lookup may take time: consult the grant again after it.
                self._require_write_grant(principal, operation)
                latest = self.preferences.get(principal, profile)
                results[operation].update(effect_version=decision['version'], version=latest['version'])
                if not latest['values']['auto_collect_follow_enabled']:
                    raise BiliAPIError('PREFERENCE_REVOKED')
                receipt = self.api.collect(video['aid'], self.folder_id) if operation == 'collect' else self.api.follow(video['mid'])
            except _SourceWriteDenied as exc:
                # No write was entered: finalize only this reserved effect as a
                # failed/no-action refusal. Unexpected errors still stay unknown.
                denial = {'code': 'SOURCE_GRANT_REVOKED' if exc.code == 'source_not_authorized' else exc.code}
                self.preferences.finish_effect(principal, consumer, key, 'failed', denial)
                latest = self.preferences.get(principal, profile)
                results[operation].update(allowed=False, reason=exc.code, status='failed',
                    effect_version=decision['version'], version=latest['version'], source_receipt=denial)
            except BiliAPIError as exc:
                self.preferences.finish_effect(principal, consumer, key, 'failed', {'code': exc.code})
                results[operation].update(status='failed', source_receipt={'code': exc.code})
            except Exception:
                self.preferences.finish_effect(principal, consumer, key, 'unknown', {'code': 'SOURCE_OUTCOME_UNKNOWN'})
                raise
            else:
                self.preferences.finish_effect(principal, consumer, key, 'succeeded', receipt)
                results[operation].update(status='succeeded', source_receipt=receipt)
        return results


class U07BiliGrant:
    """Concrete current U07 ConnectionService.read_binding capability adapter.

    U07 identity.profile is the host scope string; U08 profile.timezone is a
    separate trusted profile fact. Host must supply each from its real registry.
    Current U07 BilibiliSource advertises only read: collect/follow remain denied
    until its owner supplies those explicit observed capabilities and grants.
    Only typed 403 source_permission_denied for collect/follow becomes an
    expected no-action refusal; all other ConnectionErrors retain their meaning.
    """
    def __init__(self, connections, identity_provider, *, account_mid):
        self.connections, self.identity_provider = connections, identity_provider
        self.account_mid = str(_positive(account_mid))

    def __call__(self, principal, operation):
        from adapters.ui26_connections import ConnectionError
        permission = {'browse': 'read', 'collect': 'collect', 'follow': 'follow'}.get(operation)
        identity = self.identity_provider()
        if (permission is None or not isinstance(identity, dict) or identity.get('authenticated') is not True
                or identity.get('principal') != principal):
            return False
        try:
            source, status = self.connections.read_binding(identity, 'bilibili', permission=permission)
        except ConnectionError as exc:
            if permission in ('collect', 'follow') and exc.status == 403 and exc.code == 'source_permission_denied':
                raise _SourceWriteDenied(exc.code) from exc
            raise
        return (isinstance(status, dict) and status.get('full_ready') is True
                and str(status.get('target')) == self.account_mid
                and permission in status.get('permissions', [])
                and str(getattr(source, 'account_id', '')) == self.account_mid)
