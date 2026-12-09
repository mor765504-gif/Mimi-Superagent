import unittest
from copy import deepcopy
from assisthub_core.enterprise_finance.repository import FakeRepository
from assisthub_core.enterprise_finance.jobs import save_revision, begin_processing, complete_processing
from assisthub_core.enterprise_finance.revisions import StaleRevision


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.repo = FakeRepository()
        self.cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')
        self.fact = dict(value='42', currency='USD', unit='ones', period='2026')
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])

    def test_recovery_and_idempotency(self):
        first = begin_processing(self.repo, 'key', 'doc', 'r1')
        second = begin_processing(self.repo, 'key', 'doc', 'r1')
        with self.assertRaises(ValueError):
            complete_processing(self.repo, 'key', first['attempt'], [self.fact])
        result = complete_processing(self.repo, 'key', second['attempt'], [self.fact])
        self.assertEqual(begin_processing(self.repo, 'key', 'doc', 'r1'), result)
        result['result'][0]['value'] = '0'
        self.assertEqual(begin_processing(self.repo, 'key', 'doc', 'r1')['result'][0]['value'], '42')

    def test_revision_and_original_preserved(self):
        attempt = begin_processing(self.repo, 'key', 'doc', 'r1')
        cell = dict(self.cell, revision='r2', text='43')
        save_revision(self.repo, 'doc', 'r1', 'r2', [cell])
        with self.assertRaises(StaleRevision):
            complete_processing(self.repo, 'key', attempt['attempt'], [self.fact])
        with self.assertRaises(StaleRevision):
            save_revision(self.repo, 'doc', 'r1', 'r3', [])
        self.assertEqual(self.repo.read_revision('doc', 'r1'), [self.cell])
        with self.assertRaises(ValueError):
            begin_processing(self.repo, 'key', 'doc', 'r2')

    def test_invalid_inputs_do_not_mutate(self):
        bad = deepcopy(self.cell)
        bad['verification_status'] = 'verified'
        with self.assertRaises(ValueError):
            save_revision(self.repo, 'doc', 'r1', 'r2', [bad])
        job = begin_processing(self.repo, 'key', 'doc', 'r1')
        with self.assertRaises(ValueError):
            complete_processing(self.repo, 'key', job['attempt'], [dict(self.fact, value='NaN')])
        self.assertEqual(begin_processing(self.repo, 'key', 'doc', 'r1')['attempt'], 2)

if __name__ == '__main__':
    unittest.main()

class SQLiteJobsTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'core.db')
        self.store = Store(self.path, str(Path(self.tmp.name) / 'blobs'))
        self.addCleanup(lambda: self.store.close())
        from assisthub_core import contracts
        from assisthub_core.store import MIGRATIONS
        self.assertEqual([version for version, _ in MIGRATIONS],
                         list(range(1, contracts.SCHEMA_VERSION + 1)))
        self.assertTrue(all(path.is_file() for _, path in MIGRATIONS))
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                         str(contracts.SCHEMA_VERSION))
        expected = {
            'finance_documents': ['document_id', 'current_revision'],
            'finance_revisions': ['document_id', 'revision', 'cells_json'],
            'finance_jobs': ['job_key', 'document_id', 'revision', 'attempt', 'state', 'result_json'],
            'finance_attempts': ['job_key', 'attempt', 'state'],
            'finance_edit_receipts': ['request_key', 'request_json', 'receipt_json'],
        }
        for table, columns in expected.items():
            self.assertEqual([row[1] for row in self.store.conn.execute(f'PRAGMA table_info({table})')], columns)
        self.repo = SQLiteRepository(self.store)
        self.cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')

    def test_reopen_interruption_and_idempotency(self):
        from assisthub_core.store import Store
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        first = begin_processing(self.repo, 'key', 'doc', 'r1')
        self.store.close()
        self.store = Store(self.path, str(__import__('pathlib').Path(self.tmp.name) / 'blobs'))
        self.repo.store = self.store
        second = begin_processing(self.repo, 'key', 'doc', 'r1')
        self.assertEqual(second['attempt'], 2)
        with self.assertRaises(ValueError):
            complete_processing(self.repo, 'key', first['attempt'], [])
        done = complete_processing(self.repo, 'key', second['attempt'], [])
        self.store.close()
        self.store = Store(self.path, str(__import__('pathlib').Path(self.tmp.name) / 'blobs'))
        self.repo.store = self.store
        self.assertEqual(begin_processing(self.repo, 'key', 'doc', 'r1'), done)
        self.assertEqual([tuple(row) for row in self.store.conn.execute('SELECT state FROM finance_attempts ORDER BY attempt')], [('interrupted',), ('complete',)])
        save_revision(self.repo, 'doc', 'r1', 'r2', [])
        self.assertEqual(self.repo.read_revision('doc', 'r1'), [self.cell])
        with self.assertRaises(StaleRevision):
            save_revision(self.repo, 'doc', 'r1', 'r3', [])
        with self.assertRaises(ValueError):
            begin_processing(self.repo, 'key', 'doc', 'r2')

    def test_caller_rollback_and_stale_completion(self):
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            owned = SQLiteRepository(self.store, caller_owned=True)
            begin_processing(owned, 'rolled-back', 'doc', 'r1')
            complete_processing(owned, 'rolled-back', 1, [])
            self.assertEqual(owned.read_revision('doc', 'r1'), [self.cell])
            self.assertTrue(self.store.conn.in_transaction)
            self.store.conn.rollback()
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_jobs').fetchone()[0], 0)
        job = begin_processing(self.repo, 'key', 'doc', 'r1')
        save_revision(self.repo, 'doc', 'r1', 'r2', [])
        with self.assertRaises(StaleRevision):
            complete_processing(self.repo, 'key', job['attempt'], [])

    def test_edit_receipt_reopen_replay_and_binding(self):
        from assisthub_core.store import Store
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        request = dict(document_id='doc', revision='r1', cell=dict(self.cell), text='43', request_key='edit-1')
        receipt = self.repo.edit_cell(request)
        self.assertEqual(receipt['base_revision'], 'r1')
        self.assertEqual(receipt['cell'], {k: self.cell[k] for k in ('page', 'table', 'row', 'column')})
        self.assertEqual(self.repo.read_revision('doc', 'r1'), [self.cell])
        self.assertEqual(self.repo.read_revision('doc', receipt['revision'])[0]['text'], '43')
        self.store.close()
        self.store = Store(self.path, str(__import__('pathlib').Path(self.tmp.name) / 'blobs'))
        self.repo.store = self.store
        self.assertEqual(self.repo.lookup_edit('edit-1'), receipt)
        self.assertIsNone(self.repo.lookup_edit('missing'))
        self.assertEqual(self.repo.edit_cell(request), receipt)
        with self.assertRaises(ValueError):
            self.repo.edit_cell(dict(request, text='different'))
        with self.assertRaises(StaleRevision):
            self.repo.edit_cell(dict(request, request_key='new-key'))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_revisions').fetchone()[0], 2)

    def test_edit_outer_rollback_and_missing_locator(self):
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        request = dict(document_id='doc', revision='r1', cell=dict(self.cell), text='43', request_key='edit-rollback')
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            owned = SQLiteRepository(self.store, caller_owned=True)
            receipt = owned.edit_cell(request)
            self.assertEqual(owned.lookup_edit('edit-rollback'), receipt)
            self.store.conn.rollback()
        self.assertIsNone(self.repo.lookup_edit('edit-rollback'))
        with self.assertRaises(KeyError):
            self.repo.read_revision('doc', receipt['revision'])
        bad = dict(request, cell=dict(self.cell, row=2))
        with self.assertRaises(ValueError):
            self.repo.edit_cell(bad)
        self.assertIsNone(self.repo.lookup_edit('edit-rollback'))
        self.assertNotEqual(self.repo.edit_cell(request)['revision'], 'r1')

    def test_competing_edits_same_base(self):
        import threading
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        barrier = threading.Barrier(2)
        outcomes = []
        def run(key):
            try:
                barrier.wait(timeout=5)
                request = dict(document_id='doc', revision='r1', cell=dict(self.cell), text=key, request_key=key)
                try:
                    outcomes.append(('success', self.repo.edit_cell(request)))
                except StaleRevision:
                    outcomes.append(('stale', key))
            except Exception as exc:
                outcomes.append(('error', repr(exc)))
        threads = [threading.Thread(target=run, args=(key,)) for key in ('a', 'b')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(kind for kind, _ in outcomes), ['stale', 'success'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_edit_receipts').fetchone()[0], 1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_revisions').fetchone()[0], 2)

    def test_receipt_insert_failure_rolls_back_edit(self):
        import sqlite3
        save_revision(self.repo, 'doc', None, 'r1', [self.cell])
        self.store.conn.execute("CREATE TRIGGER fail_receipt BEFORE INSERT ON finance_edit_receipts BEGIN SELECT RAISE(ABORT, 'injected'); END")
        request = dict(document_id='doc', revision='r1', cell=dict(self.cell), text='43', request_key='failed')
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo.edit_cell(request)
        self.assertIsNone(self.repo.lookup_edit('failed'))
        self.assertEqual(self.store.conn.execute('SELECT current_revision FROM finance_documents').fetchone()[0], 'r1')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_revisions').fetchone()[0], 1)
