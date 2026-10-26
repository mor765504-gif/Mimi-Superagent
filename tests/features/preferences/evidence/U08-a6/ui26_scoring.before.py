"""Captured Bili source -> one Mimi analysis -> existing preference effects.

No timer, transport authority or database. The trusted source host calls consume
at capture completion, or the existing job invokes it via its artifact port.
"""
from __future__ import annotations

from ui26_rating import RatingInput, MimiRating, canonical, validate_native_receipt
from ui26_preferences import BiliPreferencesConsumer, finite


class MimiBiliScoring:
    def __init__(self, preferences, api, analysis, *, identity_provider,
                 interests_provider, authorized, threshold=None,
                 author_threshold=None, folder_id=None):
        for value in (threshold, author_threshold):
            if value is not None and (not finite(value) or not 0 <= value <= 10):
                raise ValueError('Trusted rating thresholds must be 0–10 or unconfigured/None')
        self.preferences, self.analysis = preferences, analysis
        self.identity_provider, self.interests_provider = identity_provider, interests_provider
        self.authorized = authorized
        self.consumer = BiliPreferencesConsumer(preferences, api, authorized=authorized,
            threshold=threshold, author_threshold=author_threshold, folder_id=folder_id)

    def _current(self):
        identity = self.identity_provider()
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not isinstance(identity.get('principal'), str)
                or self.analysis.session_id not in identity.get('allowed_sessions', [])):
            raise PermissionError('Current owner/profile and allowed native analysis session required')
        return identity

    def consume(self, captured_source, *, expected_identity=None):
        identity = self._current()
        if expected_identity is not None and any(
                identity.get(k) != expected_identity.get(k) for k in ('principal', 'profile_id', 'profile')):
            raise PermissionError('Captured job owner/profile differs from scoring owner/profile')
        source = RatingInput.bind(captured_source, identity, self.interests_provider(identity))
        principal, profile = identity['principal'], identity['profile']
        if self.authorized(principal, 'browse') is not True:
            return {'allowed': False, 'reason': 'source_not_authorized',
                    'version': self.preferences.get(principal, profile)['version']}
        decision = self.preferences.begin_effect(principal, profile, 'mimi_rating', source.key, source.binding)
        raw = None
        if not decision['allowed']:
            if decision.get('status') != 'succeeded':
                return decision
            cached = decision.get('receipt')
            if not isinstance(cached, dict) or set(cached) != {'rating', 'native'}:
                raise ValueError('Stored rating receipt is malformed')
            raw = canonical(cached['rating'])
            native = cached['native']
        else:
            self.analysis.last_receipt = None
            try:
                # Reservation precedes any native call; identity/interests/grant may
                # have changed while Core serialized this effect.
                current = self._current()
                rebound = RatingInput.bind(captured_source, current, self.interests_provider(current))
                if rebound.binding != source.binding or self.authorized(principal, 'browse') is not True:
                    raise PermissionError('Analysis source scope changed before native invocation')
                latest = self.preferences.get(principal, profile)
                if not latest['values']['auto_collect_follow_enabled']:
                    raise PermissionError('Rating preference disabled before native invocation')
                raw = self.analysis.analyze(source)
                native = self.analysis.last_receipt
                rating = MimiRating.parse(raw, source)
                validate_native_receipt(native, rating, source)
            except Exception:
                self.preferences.finish_effect(principal, 'mimi_rating', source.key, 'unknown',
                    {'code': 'MIMI_ANALYSIS_UNCERTAIN_OR_INVALID',
                     'native': self.analysis.last_receipt})
                raise
            self.preferences.finish_effect(principal, 'mimi_rating', source.key, 'succeeded',
                                            {'rating': rating.data, 'native': native})
        # Reparse persisted result too; a replay never trusts a bare numeric cache.
        rating = MimiRating.parse(raw, source)
        validate_native_receipt(native, rating, source)
        current = self._current()
        rebound = RatingInput.bind(captured_source, current, self.interests_provider(current))
        if rebound.binding != source.binding:
            raise PermissionError('Rating owner/profile/source changed before consumption')
        effects = self.consumer.rated(principal, profile, source.video,
            rating.data['video']['score'], source.binding['source_event_id'],
            author_score=rating.data['author']['score'])
        needs_configuration = any(r.get('reason') in ('rating_policy_pending', 'favorite_folder_pending')
                                  for r in effects.values())
        return {'status': 'needs_configuration' if needs_configuration else 'rated',
                'analysis_status': 'succeeded', 'reason': 'cached' if not decision['allowed'] else 'analyzed',
                'rating': rating.data, 'native': native, 'effects': effects}
