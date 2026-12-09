"""CORE05 default-lock, caller transaction and source-binding regressions."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from assisthub_core.store import Store
from assisthub_core.enterprise_finance.repository import SQLiteRepository, CurrentEvidenceUnavailable
from assisthub_core.enterprise_finance.jobs import save_revision, begin_processing, complete_sourced_processing
from assisthub_core.enterprise_finance.revisions import StaleRevision
from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader, answer, EvidenceError


class CompletedEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db', Path(self.tmp.name) / 'blobs')
        self.addCleanup(self.store.close)
        self.repo = SQLiteRepository(self.store)
        self.cell = dict(document_id='c:d', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')
        save_revision(self.repo, 'c:d', None, 'r1', [self.cell])

    def complete(self, repo=None, key='job'):
        repo = repo or self.repo
        job = begin_processing(repo, key, 'c:d', 'r1')
        facts = [dict(id='f', payload=dict(value='42', currency='USD', unit='ones', period='2026'), sources=[self.cell])]
        complete_sourced_processing(repo, key, job['attempt'], 'c:d', 'r1', facts)

    def test_default_missing_evidence_is_bounded_subprocess(self):
        code = '''import sys
from pathlib import Path
from assisthub_core.store import Store
from assisthub_core.enterprise_finance.repository import SQLiteRepository, CurrentEvidenceUnavailable
with Store(Path(sys.argv[1])/'child', Path(sys.argv[1])/'child-blobs') as s:
 r=SQLiteRepository(s)
 r.create_revision('d',None,'r',[])
 try: r.read_completed_evidence('d','r')
 except CurrentEvidenceUnavailable: print('PROMPT_UNAVAILABLE')
 else: raise AssertionError('expected unavailable')
'''
        result = subprocess.run([sys.executable, '-c', code, self.tmp.name], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PROMPT_UNAVAILABLE', result.stdout)

    def test_default_read_and_authorization(self):
        lock = self.store._lock
        self.complete()
        result = self.repo.read_completed_evidence('c:d', 'r1')
        self.assertEqual(result['facts'][0]['sources'], [self.cell])
        self.assertIs(lock, self.store._lock)
        self.assertTrue(lock.acquire(blocking=False))
        self.assertFalse(lock.acquire(blocking=False))  # original nonreentrant Store lock
        lock.release()
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                reader = SQLiteRevisionReader(SQLiteRepository(self.store, caller_owned=True), lambda c, d: 'c:d' if (c, d) == ('c', 'd') else None)
                args = dict(customer='c', principal='p', document='d', revision='r1', fact_ids=['f'])
                def allow(req):
                    return dict(version='c-a/1.0', request=req, outcome='allow', reason=None)
                self.assertEqual(answer(reader, allow, **args)['facts'][0]['payload']['value'], '42')
                with self.assertRaises(PermissionError):
                    answer(reader, lambda r: dict(allow(r), outcome='deny', reason='revoked'), **args)
                with self.assertRaises((PermissionError, EvidenceError)):
                    answer(reader, allow, **dict(args, customer='other'))
            finally:
                self.store.conn.rollback()

    def test_caller_owned_rollback_and_commit(self):
        owned = SQLiteRepository(self.store, caller_owned=True)
        with self.assertRaises(RuntimeError):
            owned.read_completed_evidence('c:d', 'r1')
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            self.complete(owned)
            self.assertEqual(owned.read_completed_evidence('c:d', 'r1')['revision'], 'r1')
            self.assertTrue(self.store.conn.in_transaction)
            self.store.conn.rollback()
        with self.assertRaises(CurrentEvidenceUnavailable):
            self.repo.read_completed_evidence('c:d', 'r1')
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            self.complete(owned)
            owned.read_completed_evidence('c:d', 'r1')
            self.assertTrue(self.store.conn.in_transaction)
            self.store.conn.commit()
        self.assertEqual(self.repo.read_completed_evidence('c:d', 'r1')['revision'], 'r1')

    def test_invalid_stored_binding_and_source_are_revalidated(self):
        self.complete()
        original = json.loads(self.store.conn.execute('SELECT result_json FROM finance_jobs').fetchone()[0])
        for field, value in (('attempt', 999), ('revision', 'wrong'), ('job_key', 'wrong'), ('document_id', 'wrong')):
            forged = dict(original, **{field: value})
            with self.store._lock:
                self.store.conn.execute('UPDATE finance_jobs SET result_json=?', (json.dumps(forged),))
            with self.subTest(field=field), self.assertRaises(ValueError): self.repo.read_completed_evidence('c:d', 'r1', 'job')
        forged = deepcopy(original)
        forged['facts'][0]['sources'][0]['text'] = 'forged'
        with self.store._lock:
            self.store.conn.execute('UPDATE finance_jobs SET result_json=?', (json.dumps(forged),))
        with self.assertRaises(ValueError):
            self.repo.read_completed_evidence('c:d', 'r1')

    def test_concurrent_revision_cas_and_read(self):
        self.complete()
        barrier = threading.Barrier(3)
        outcomes = []
        errors = []
        def write(revision):
            try:
                barrier.wait(timeout=5)
                self.repo.create_revision('c:d', 'r1', revision, [])
                outcomes.append('written')
            except StaleRevision:
                outcomes.append('stale')
            except BaseException as exc:
                errors.append(exc)
        threads = [threading.Thread(target=write, args=(r,), daemon=True) for r in ('r2', 'r3')]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=5)
        try:
            self.assertEqual(self.repo.read_completed_evidence('c:d', 'r1')['revision'], 'r1')
        except StaleRevision:
            pass  # a writer won the same Store guard first
        for thread in threads:
            thread.join(timeout=5)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(outcomes), ['stale', 'written'])
        with self.assertRaises(StaleRevision):
            self.repo.read_completed_evidence('c:d', 'r1')
        self.assertEqual(self.repo.read_revision('c:d', 'r1'), [self.cell])
