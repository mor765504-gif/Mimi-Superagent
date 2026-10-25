"""Real consumer/adapters and Core; fixture only at external HTTP boundary."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

BACKEND = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(BACKEND / 'core'), str(BACKEND / 'deploy/mimi-bili'), str(BACKEND / 'deploy/hermes')]
from assisthub_core.store import Store
from assisthub_core.preferences import PreferencesService
from bili_api import BiliAPI
from bili_job import run_automatic, rated_video
from ui26_proactive import ProactiveConsumer, HermesSessionClient


class ConsumersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = Store(root / 'core.db', root / 'blobs')
        self.store.conn.executescript((BACKEND / 'core/assisthub_core/ui26_schema_preferences.sql').read_text())
        self.now = datetime(2026, 10, 26, 4, tzinfo=timezone.utc)
        self.prefs = PreferencesService(self.store, clock=lambda: self.now)
        self.profile = {'timezone': 'Asia/Shanghai'}
        self.calls = []
        self.response = {'code': 0, 'data': {'result': [{'bvid': 'BVrealNative1', 'aid': 123, 'mid': 456}]}}
        self.api = BiliAPI(cookie='test-boundary-only', csrf='test-boundary-only', opener=self.open)
        self.config = dict(principal='alice', profile=self.profile, threshold=80, folder_id=99,
                           authorized=lambda principal, operation: principal == 'alice')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def open(self, request, timeout):
        self.calls.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return io.BytesIO(json.dumps(self.response).encode())

    def save(self, changes, key):
        return self.prefs.save('alice', self.profile, changes, request_key=key,
                               expected_version=self.prefs.get('alice', self.profile)['version'])

    def test_browse_next_behavior_and_numeric_rated_real_actions(self):
        result = run_automatic(self.prefs, self.api, keyword='research', **self.config)
        self.assertTrue(result['allowed'])
        self.assertEqual(urlsplit(self.calls[-1].full_url).path, '/x/web-interface/search/type')
        self.save({'off_peak_browsing_enabled': False}, 'off')
        count = len(self.calls)
        self.assertEqual(run_automatic(self.prefs, self.api, keyword='research', **self.config)['reason'], 'disabled')
        self.assertEqual(len(self.calls), count)
        self.save({'off_peak_browsing_enabled': True}, 'on')
        self.assertEqual(run_automatic(self.prefs, self.api, keyword='research', **self.config)['version'], 2)
        video = {'content_id': 'bilibili:BVrealNative1', 'bvid': 'BVrealNative1', 'aid': 123, 'mid': 456}
        def rate(score, event):
            return rated_video(self.prefs, self.api, video=video, score=score, rating_id=event, **self.config)
        count = len(self.calls)
        self.assertEqual(rate(79, 'low')['collect']['reason'], 'below_threshold')
        self.assertEqual(len(self.calls), count)
        result = rate(80, 'passing')
        self.assertEqual(result['collect']['status'], 'succeeded')
        self.assertEqual(result['follow']['status'], 'succeeded')
        collect, follow = self.calls[-2:]
        self.assertEqual(urlsplit(collect.full_url).path, '/x/v3/fav/resource/deal')
        self.assertEqual(parse_qs(collect.data.decode())['rid'], ['123'])
        self.assertEqual(parse_qs(collect.data.decode())['add_media_ids'], ['99'])
        self.assertEqual(urlsplit(follow.full_url).path, '/x/relation/modify')
        self.assertEqual(parse_qs(follow.data.decode())['fid'], ['456'])
        count = len(self.calls)
        self.assertEqual(rate(80, 'passing')['collect']['reason'], 'duplicate')
        self.assertEqual(len(self.calls), count)
        self.save({'auto_collect_follow_enabled': False}, 'auto-off')
        self.assertEqual(rate(99, 'new')['follow']['reason'], 'disabled')
        self.assertEqual(len(self.calls), count)
        self.save({'auto_collect_follow_enabled': True}, 'auto-on')
        self.assertEqual(rate(99, 'new')['follow']['status'], 'succeeded')
        consumers = self.prefs.get('alice', self.profile)['consumers']
        self.assertEqual(consumers['bili_follow']['version'], 4)

    def test_unauthorized_and_source_failures_are_not_success(self):
        config = {**self.config, 'authorized': lambda *_: False}
        self.assertEqual(run_automatic(self.prefs, self.api, keyword='test', **config)['reason'], 'source_not_authorized')
        self.assertEqual(self.calls, [])
        video = {'content_id': 'bilibili:BVrealNative1', 'bvid': 'BVrealNative1', 'aid': 123, 'mid': 456}
        denied = rated_video(self.prefs, self.api, video=video, score=90, rating_id='denied', **config)
        self.assertEqual(denied['collect'], {'allowed': False, 'reason': 'source_not_authorized', 'version': 0})
        self.assertEqual(self.calls, [])
        malformed_auth = {**self.config, 'authorized': lambda *_: {'connected': False}}
        self.assertEqual(run_automatic(self.prefs, self.api, keyword='test', **malformed_auth)['reason'], 'source_not_authorized')
        self.assertEqual(self.calls, [])
        self.response = {'code': -101, 'message': 'test refusal'}
        result = rated_video(self.prefs, self.api, video=video, score=90, rating_id='rejected', **self.config)
        self.assertEqual(result['collect']['status'], 'failed')
        self.assertEqual(result['follow']['source_receipt'], {'code': -101})
        self.response = TimeoutError('test unknown outcome')
        with self.assertRaises(TimeoutError):
            rated_video(self.prefs, self.api, video=video, score=90, rating_id='timeout', **self.config)
        count = len(self.calls)
        self.response = {'code': 0}
        result = rated_video(self.prefs, self.api, video=video, score=90, rating_id='timeout', **self.config)
        self.assertEqual(result['collect']['status'], 'unknown')
        # Only follow, which was never attempted, may execute.
        self.assertEqual(len(self.calls), count + 1)

    def test_hermes_actual_session_protocol_daily_limit_and_replay(self):
        identity = {'authenticated': True, 'principal': 'alice', 'profile': self.profile, 'allowed_sessions': ['native/session']}
        self.response = {'object': 'hermes.session.chat.completion', 'session_id': 'native/session',
                         'message': {'role': 'assistant', 'content': 'Actual response boundary fixture'}, 'runtime': {}, 'usage': {}}
        client = HermesSessionClient('http://127.0.0.1:18389', opener=self.open)
        consumer = ProactiveConsumer(self.prefs, client)
        def propose(key):
            return consumer.propose(identity, proposal_id=key, session_id='native/session', prompt='Offer one useful suggestion')
        self.assertEqual(propose('p0')['reason'], 'disabled')
        self.save({'proactive_suggestions_enabled': True}, 'enable')
        self.assertEqual(propose('p1')['status'], 'succeeded')
        self.assertEqual(urlsplit(self.calls[-1].full_url).path, '/api/sessions/native%2Fsession/chat')
        self.assertEqual(json.loads(self.calls[-1].data), {'message': 'Offer one useful suggestion'})
        self.assertEqual(propose('p1')['reason'], 'duplicate')
        self.assertEqual(propose('p2')['status'], 'succeeded')
        self.assertEqual(propose('p3')['reason'], 'daily_limit')
        self.save({'proactive_suggestions_enabled': False}, 'disable')
        self.assertEqual(propose('p4')['reason'], 'disabled')
        self.save({'proactive_suggestions_enabled': True}, 're-enable')
        self.assertEqual(propose('p4')['reason'], 'daily_limit')
        self.assertEqual(len(self.calls), 2)
        with self.assertRaises(PermissionError):
            consumer.propose(identity, proposal_id='forged', session_id='other', prompt='x')

    def test_uncertain_hermes_response_keeps_reservation(self):
        self.save({'proactive_suggestions_enabled': True}, 'on')
        identity = {'authenticated': True, 'principal': 'alice', 'profile': self.profile, 'allowed_sessions': ['s']}
        consumer = ProactiveConsumer(self.prefs, HermesSessionClient('http://127.0.0.1:18389', opener=self.open))
        self.response = {'unexpected': 'response'}
        with self.assertRaises(ValueError):
            consumer.propose(identity, proposal_id='uncertain', session_id='s', prompt='x')
        replay = consumer.propose(identity, proposal_id='uncertain', session_id='s', prompt='x')
        self.assertEqual(replay['status'], 'unknown')
        self.assertEqual(len(self.calls), 1)


if __name__ == '__main__':
    unittest.main()
