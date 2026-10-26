"""Callable real source consumers. Source binding/rating inputs are trusted.

The source rule supplies its actual numeric threshold; no U24 vote conversion or
made-up score. A source event supplies content_id, bvid, aid and uploader mid.
"""
import math
from bili_api import BiliAPIError, _positive


class BiliPreferencesConsumer:
    def __init__(self, preferences, api, *, threshold, folder_id, authorized):
        if type(threshold) not in (int, float) or not math.isfinite(threshold):
            raise ValueError('Trusted numeric source threshold required')
        self.preferences, self.api = preferences, api
        self.threshold, self.folder_id = threshold, _positive(folder_id)
        # authorized(principal, operation) must consult the actual U07 source binding.
        self.authorized = authorized

    def browse(self, principal, profile, keyword):
        decision = self.preferences.browse_decision(principal, profile)
        if not decision['allowed']:
            return decision
        if self.authorized(principal, 'browse') is not True:
            return {**decision, 'allowed': False, 'reason': 'source_not_authorized'}
        return {**decision, 'source_receipt': self.api.search(keyword)}

    def rated(self, principal, profile, video, score, rating_id):
        if not isinstance(rating_id, str) or not rating_id.strip():
            raise ValueError('Stable source rating event identity required')
        if not isinstance(video, dict) or not isinstance(video.get('bvid'), str) or not video['bvid'].startswith('BV'):
            raise ValueError('Native Bilibili video identity required')
        if video.get('content_id') != 'bilibili:' + video['bvid']:
            raise ValueError('content_id must bind provider and native bvid')
        aid, mid = _positive(video.get('aid')), _positive(video.get('mid'))
        results = {}
        for operation, consumer in (('collect', 'bili_collect'), ('follow', 'bili_follow')):
            if self.authorized(principal, operation) is not True:
                current = self.preferences.get(principal, profile)
                results[operation] = {'allowed': False, 'reason': 'source_not_authorized', 'version': current['version']}
                continue
            payload = {**{k: video[k] for k in ('content_id', 'bvid')}, 'aid': aid, 'mid': mid,
                       'score': score, 'threshold': self.threshold}
            if operation == 'collect':
                payload['folder_id'] = self.folder_id
            # Retry the same source event without sending either action twice.
            key = rating_id + ':' + video['content_id']
            decision = self.preferences.begin_effect(principal, profile, consumer, key, payload)
            results[operation] = {**decision, 'rating_id': rating_id}
            if not decision['allowed']:
                continue
            try:
                receipt = self.api.collect(aid, self.folder_id) if operation == 'collect' else self.api.follow(mid)
            except BiliAPIError as exc:
                self.preferences.finish_effect(principal, consumer, key, 'failed', {'code': exc.code})
                results[operation].update(status='failed', source_receipt={'code': exc.code})
            except Exception:
                # A timeout may follow a committed source action. Keep it unknown,
                # and never auto-retry an effect with an ambiguous outcome.
                self.preferences.finish_effect(principal, consumer, key, 'unknown', {'code': 'SOURCE_OUTCOME_UNKNOWN'})
                raise
            else:
                self.preferences.finish_effect(principal, consumer, key, 'succeeded', receipt)
                results[operation].update(status='succeeded', source_receipt=receipt)
        return results
