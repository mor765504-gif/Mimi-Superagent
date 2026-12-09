import concurrent.futures
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assisthub_core.store import MIGRATIONS, Store
from assisthub_core.feed_state import FeedStateService, FeedStateError

AUTH = {'authenticated': True, 'principal': 'alice', 'profile': 'default'}
IDS = ['feed:bilibili:BV1ednc6jE3j', 'feed:ai_daily:article-42', 'feed:ai_daily:article-43']


class ContentFixture:
    def detail(self, identity, cid):
        return {'content_id': cid} if cid in IDS and identity['principal'] != 'denied' else None


class FeedStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = Store(self.path/'core.db', self.path/'blobs')
        pending = Path(__file__).resolve().parents[1]/'assisthub_core/ui26_schema_mimi_feed_state.sql'
        pending_sql = pending.read_text()
        # I0 may register this fragment under an allocated schema_v<N> name.
        registered = [version for version, path in MIGRATIONS
                      if path.resolve() == pending or path.read_text() == pending_sql]
        if registered:
            applied = int(self.store.conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()[0])
            self.assertGreaterEqual(applied, max(registered),
                                    'Store did not apply the registered Feed state migration')
        else:
            self.store.conn.executescript(pending_sql)
        self.service = FeedStateService(self.store, ContentFixture())

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def call(self, op, args, auth=AUTH):
        return self.service.call(op, args, auth)

    def read(self, ids=IDS):
        return self.call('get_feed_states', {'content_ids': ids})

    def mark(self, ids, versions, key='read-1'):
        return self.call('mark_feed_read', {'content_ids': ids, 'expected_versions': dict(zip(ids, versions)), 'request_key': key})

    def rate(self, rating, version, key):
        return self.call('set_feed_rating', {'content_id': IDS[0], 'rating': rating, 'expected_version': version, 'request_key': key})

    def test_explicit_snapshot_does_not_swallow_new_content(self):
        result = self.mark(IDS[:2], [0, 0])
        self.assertTrue(result['applied'])
        self.assertEqual(result['unread_count'], 0)
        self.assertEqual(self.read()['unread_count'], 1)
        self.assertIsNone(next(s for s in self.read()['states'] if s['content_id'] == IDS[2])['read_at'])

    def test_rating_cancel_restart_and_other_session(self):
        for version, rating in enumerate(['up', 'down', None]):
            self.assertEqual(self.rate(rating, version, 'r'+str(version))['states'][0]['rating'], rating)
        self.mark(IDS[:1], [3])
        self.store.close()
        self.store = Store(self.path/'core.db', self.path/'blobs')
        self.service = FeedStateService(self.store, ContentFixture())
        other_session = {**AUTH, 'profile': 'other-session'}
        value = self.call('get_feed_states', {'content_ids': IDS[:1]}, other_session)['states'][0]
        self.assertEqual(value['version'], 4)
        self.assertIsNotNone(value['read_at'])
        self.assertIsNone(value['rating'])

    def test_atomic_conflict_and_retry(self):
        self.rate('up', 0, 'r')
        result = self.mark(IDS[:2], [0, 0])
        self.assertFalse(result['applied'])
        self.assertEqual(result['reason'], 'version_conflict')
        self.assertEqual(self.read()['unread_count'], 3)
        self.assertTrue(self.mark(IDS[:2], [1, 0])['applied'])

    def test_request_replay_and_reuse_rejection(self):
        first = self.rate('up', 0, 'r')
        again = self.rate('up', 0, 'r')
        self.assertTrue(again['replayed'])
        self.assertEqual(first['states'], again['states'])
        with self.assertRaisesRegex(FeedStateError, 'request_key_conflict'):
            self.rate('down', 1, 'r')
        self.assertEqual(next(s for s in self.read()['states'] if s['content_id'] == IDS[0])['version'], 1)

    def test_identity_and_content_isolation(self):
        self.rate('up', 0, 'r')
        bob = self.call('get_feed_states', {'content_ids': IDS[:1]}, {**AUTH, 'principal': 'bob'})
        self.assertEqual(bob['states'][0]['version'], 0)
        with self.assertRaisesRegex(FeedStateError, 'content_unavailable'):
            self.call('get_feed_states', {'content_ids': IDS[:1]}, {**AUTH, 'principal': 'denied'})
        with self.assertRaisesRegex(FeedStateError, 'trusted_identity_required'):
            self.call('get_feed_states', {'content_ids': IDS}, {})
        with self.assertRaisesRegex(FeedStateError, 'untrusted_or_unknown_fields'):
            self.call('get_feed_states', {'content_ids': IDS, 'owner': 'bob'})

    def test_bad_input_never_writes(self):
        for versions in ([True], [-1], ['0']):
            with self.assertRaises(FeedStateError): self.mark(IDS[:1], versions)
        with self.assertRaises(FeedStateError): self.mark(IDS[:1], [])
        with self.assertRaises(FeedStateError): self.rate('toggle', 0, 'r')
        with self.assertRaises(FeedStateError): self.mark([IDS[0], 'unknown'], [0, 0])
        self.assertEqual(self.read()['unread_count'], 3)

    def test_sql_failure_rolls_back_whole_batch(self):
        # Fail after one row was written; exercise real SQLite rollback.
        self.store.conn.execute("CREATE TRIGGER fail_feed BEFORE INSERT ON feed_states WHEN NEW.content_id LIKE '%bilibili%' BEGIN SELECT RAISE(ABORT,'injected storage failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.mark(IDS[:2], [0, 0])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM feed_states').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM feed_state_requests').fetchone()[0], 0)

    def test_two_sessions_compete_on_expected_version(self):
        def update(value):
            return FeedStateService(self.store, ContentFixture()).call('set_feed_rating',
                {'content_id': IDS[0], 'rating': value, 'expected_version': 0, 'request_key': value}, AUTH)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(update, ['up', 'down']))
        self.assertEqual(sum(r['applied'] for r in receipts), 1)
        self.assertEqual(next(s for s in self.read()['states'] if s['content_id'] == IDS[0])['version'], 1)


if __name__ == '__main__': unittest.main()
