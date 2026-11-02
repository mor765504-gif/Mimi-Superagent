import tempfile
import unittest
from pathlib import Path

from assisthub_core.store import Store
from assisthub_core.chat_feedback import ChatFeedbackService, FeedbackError, HermesMessageAuthorizer


def identity(owner='alice', sessions=('s-a',)):
    return dict(authenticated=True, principal=owner, profile='default', allowed_sessions=list(sessions), allowed_seats=[])


class HistoryTransport:
    """Frozen native history shape, explicitly NOT a live Hermes service."""
    def __init__(self):
        self.calls = []
        self.rows = [{'id': 71, 'session_id': 's-a', 'role': 'assistant'},
                     {'id': 72, 'session_id': 's-a', 'role': 'user'}]

    def request(self, service, path, **kwargs):
        self.calls.append((service, path))
        return {'object': 'list', 'session_id': 's-a', 'data': self.rows,
                'pagination': {'returned': len(self.rows)}}


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.transport = HistoryTransport()
        self.open()

    def open(self):
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        # Pending feature SQL applied only to this isolated test Store. I0 owns registration.
        self.store.conn.executescript((Path(__file__).parents[1] / 'assisthub_core/ui26_schema_chat_feedback.sql').read_text())
        self.service = ChatFeedbackService(self.store, HermesMessageAuthorizer(self.transport))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def set_rating(self, value, version, key, **kwargs):
        return self.service.set_chat_feedback(identity(), 's-a', '71', value, key, version, **kwargs)

    def test_persistent_full_cycle_and_same_value_no_duplicate(self):
        for version, value in enumerate(('up', 'down', None), 1):
            result = self.set_rating(value, version - 1, 'key-' + str(version))
            self.assertTrue(result['applied'])
            self.assertEqual(result['feedback']['version'], version)
            self.store.close()
            self.open()
            self.assertEqual(self.service.get_chat_feedback(identity(), 's-a', ['71'])['feedback'][0]['rating'], value)
        result = self.set_rating(None, 3, 'same-value')
        self.assertEqual(result['feedback']['version'], 3)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM chat_feedback').fetchone()[0], 1)

    def test_retry_conflict_and_query_unknown_request(self):
        original = self.set_rating('up', 0, 'retry')
        self.assertEqual(self.set_rating('up', 0, 'retry')['feedback'], original['feedback'])
        self.assertTrue(self.set_rating('up', 0, 'retry')['replayed'])
        changed = self.set_rating('down', 1, 'retry')
        self.assertEqual(changed['reason'], 'request_key_conflict')
        conflict = self.set_rating('down', 0, 'stale')
        self.assertFalse(conflict['applied'])
        self.assertEqual(conflict['feedback']['rating'], 'up')
        self.assertEqual(conflict['reason'], 'version_conflict')
        query = self.service.get_chat_feedback_request(identity(), 's-a', '71', 'retry')
        self.assertTrue(query['known'])
        self.assertTrue(query['receipt']['applied'])
        self.assertFalse(self.service.get_chat_feedback_request(identity(), 's-a', '71', 'missing')['known'])
        self.store.close()
        self.open()
        self.assertTrue(self.set_rating('up', 0, 'retry')['replayed'])

    def test_unauthorized_wrong_session_role_and_revoked_replay(self):
        self.set_rating('up', 0, 'authorized')
        cases = [(identity('bob', ('s-b',)), 's-a', '71'),
                 (identity(), 's-b', '71'), (identity(), 's-a', '72'),
                 (identity(), 's-a', '999'), (identity(), 's-a', 'msg_stream_transient')]
        for auth, session, message in cases:
            with self.subTest(auth=auth, session=session, message=message):
                with self.assertRaises(FeedbackError):
                    self.service.set_chat_feedback(auth, session, message, 'down', 'denied', 1)
                with self.assertRaises(FeedbackError):
                    self.service.get_chat_feedback(auth, session, [message])
        self.transport.rows = []
        with self.assertRaises(FeedbackError):
            self.set_rating('up', 0, 'authorized')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM chat_feedback_requests').fetchone()[0], 1)

    def test_owner_isolation_and_strict_input(self):
        self.set_rating('up', 0, 'a')
        # Host can grant another principal the same session, but its rating is independent.
        bob = identity('bob')
        self.assertEqual(self.service.get_chat_feedback(bob, 's-a', ['71'])['feedback'][0]['version'], 0)
        self.service.set_chat_feedback(bob, 's-a', '71', 'down', 'a', 0)
        self.assertEqual(self.service.get_chat_feedback(identity(), 's-a', ['71'])['feedback'][0]['rating'], 'up')
        for version in (True, -1, '1', None):
            with self.assertRaises(FeedbackError):
                self.set_rating('up', version, 'bad')
        with self.assertRaises(FeedbackError):
            self.set_rating('toggle', 1, 'bad')

    def test_history_session_mismatch_and_pagination(self):
        self.transport.rows[0]['session_id'] = 'other'
        with self.assertRaises(FeedbackError):
            self.set_rating('up', 0, 'wrong-pair')
        class Pages:
            def __init__(self): self.calls = []
            def request(self, service, path):
                self.calls.append(path)
                offset = 0 if 'offset=0' in path else 500
                rows = [dict(id=n, session_id='s-a', role='assistant') for n in range(offset, offset + (500 if offset == 0 else 1))]
                return {'session_id': 's-a', 'data': rows}
        pages = Pages()
        ChatFeedbackService(self.store, HermesMessageAuthorizer(pages)).set_chat_feedback(identity(), 's-a', '500', 'up', 'page', 0)
        self.assertEqual(len(pages.calls), 2)

    def test_receipt_write_failure_rolls_back_rating(self):
        self.store.conn.execute("CREATE TRIGGER fail_receipt BEFORE INSERT ON chat_feedback_requests BEGIN SELECT RAISE(ABORT,'injected durable-write failure'); END")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.set_rating('up', 0, 'atomic')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM chat_feedback').fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM chat_feedback_requests').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
