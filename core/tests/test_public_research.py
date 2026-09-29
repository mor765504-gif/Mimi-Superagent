import json
import tempfile
import unittest
from pathlib import Path
from assisthub_core.store import Store, WriterLockError
from assisthub_core.research.service import ResearchService

SQL = Path(__file__).resolve().parents[1] / 'assisthub_core/migrations_pending/public_research.sql'


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'core.db'
        self.blobs = Path(self.tmp.name) / 'blobs'
        self.store = Store(self.db, self.blobs)
        self.store.conn.executescript(SQL.read_text())
        self.core = ResearchService(self.store, 'owner', 'profile')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def create(self):
        return self.core.create_research_request('research_public', 'message', {'question': '测试'})['execution_id']

    def test_v8_preserved_and_single_writer(self):
        self.assertEqual('8', self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
        with self.assertRaises(WriterLockError):
            Store(self.db, self.blobs)

    def test_duplicate_and_conflict(self):
        eid = self.create()
        self.assertEqual(eid, self.create())
        with self.assertRaisesRegex(ValueError, 'idempotency_conflict'):
            self.core.create_research_request('research_public', 'message', {'question': 'changed'})
        self.assertFalse(self.store.conn.in_transaction)

    def test_scope_all_operations(self):
        eid = self.create()
        for owner, profile in [('other', 'profile'), ('owner', 'other')]:
            other = ResearchService(self.store, owner, profile)
            for call in (lambda: other.read_research_result(eid), lambda: other.begin_attempt(eid),
                         lambda: other.cancel_research_request(eid),
                         lambda: other.record_research_result(eid, 'x', 1, {'execution_id': eid, 'status': 'unknown'})):
                with self.assertRaises(LookupError):
                    call()
            self.assertNotEqual(eid, other.create_research_request('research_public', 'message', {'question': '测试'})['execution_id'])

    def test_cancel_and_stale_attempts_fenced(self):
        eid = self.create()
        first = self.core.begin_attempt(eid)
        current = self.core.begin_attempt(eid, first['generation'])
        result = {'execution_id': eid, 'status': 'unknown'}
        with self.assertRaisesRegex(ValueError, 'stale_attempt'):
            self.core.record_research_result(eid, result=result, **first)
        self.core.cancel_research_request(eid)
        with self.assertRaisesRegex(ValueError, 'stale_attempt'):
            self.core.record_research_result(eid, result=result, **current)
        self.assertEqual(['cancelled'], self.core.read_research_result(eid)['coverage']['gaps'])

    def test_usage_binding_and_stale_reference_retention(self):
        eid = self.create()
        old = self.core.begin_attempt(eid)
        self.core.begin_attempt(eid, old['generation'])
        self.core.record_usage_refs(eid, usage_refs=['actual-attempt'], **old)
        self.core.record_usage_refs(eid, usage_refs=['actual-attempt'], **old)
        with self.assertRaisesRegex(ValueError, 'unknown_usage_attempt'):
            self.core.record_usage_refs(eid, 'forged', 1, ['fake'])
        with self.assertRaisesRegex(ValueError, 'usage_reference_conflict'):
            self.core.record_usage_refs(eid, usage_refs=['changed'], **old)

    def test_result_idempotence_restart_and_rollback(self):
        eid = self.create()
        attempt = self.core.begin_attempt(eid)
        result = {'execution_id': eid, 'status': 'partial', 'coverage': {'gaps': ['unread']}}
        self.core.record_research_result(eid, result=result, **attempt)
        self.core.record_research_result(eid, result=result, **attempt)
        with self.assertRaisesRegex(ValueError, 'result_conflict'):
            self.core.record_research_result(eid, result=dict(result, status='ok'), **attempt)
        self.store.close()
        self.store = Store(self.db, self.blobs)
        self.core = ResearchService(self.store, 'owner', 'profile')
        self.assertEqual(result, self.core.read_research_result(eid))
