"""Portable Core writer tests; native authorization is supplied by the caller."""
import hashlib
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from assisthub_core.enterprise_finance.jobs import first_import, initial_import_status
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.store import Store


class InitialImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.path, self.blobs = root / 'core.db', root / 'blobs'
        self.store = Store(self.path, self.blobs)
        self.addCleanup(lambda: self.store.close())
        self.repo = SQLiteRepository(self.store)
        self.binding = dict(customer='customer', principal='alice', profile='work', session='chat', generation=1)
        digest = 'a' * 64
        scoped = json.dumps(['alice', 'work', 'chat', 'upload', digest], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        ref = dict(source_ref=dict(surface='ui26-attachments', session_id='chat', request_key='upload'),
                   revision='upload', sha256=digest, mime='application/pdf', original_name='example.pdf',
                   blob_ref='blob:ui26-attachments/' + hashlib.sha256(scoped.encode()).hexdigest(),
                   fetched_at='2026-01-01T00:00:00+00:00', locators=[], kind='original')
        self.intent = dict(upload_key='upload', material=ref, pages=[1])
        self.produced = 0

    def produce(self, document, revision):
        self.produced += 1
        cell = dict(document_id=document, revision=revision, page=1, table=1, row=1, column=1,
                    text='42', verification_status='unverified')
        fact = dict(id='f', payload=dict(value='42', currency='USD', unit='one', period='2025'), sources=[cell])
        return [cell], [fact]

    def call(self, authority, intent=None):
        return first_import(self.repo, self.binding, 'request', intent or self.intent, 'customer:doc', 'r1', self.produce, authority)

    def test_denial_rollback_and_replay_after_reopen(self):
        with self.assertRaises(PermissionError):
            self.call(lambda binding, intent: False)
        self.assertEqual(self.produced, 0)
        checks = iter((True, False))
        with self.assertRaises(PermissionError):
            self.call(lambda binding, intent: next(checks))
        for table in ('finance_documents', 'finance_revisions', 'finance_jobs', 'finance_attempts', 'finance_initial_import_receipts'):
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        receipt = self.call(lambda binding, intent: True)
        self.assertEqual(receipt['state'], 'COMPLETE')
        self.assertEqual(self.produced, 2)  # failed post-producer check, then successful commit
        self.store.close()
        self.store = Store(self.path, self.blobs)
        self.repo = SQLiteRepository(self.store)
        self.binding['generation'] = 2
        with self.assertRaises(PermissionError):
            initial_import_status(self.repo, self.binding, 'request', self.intent, 'customer:doc', lambda binding, intent: False)
        self.assertEqual(initial_import_status(self.repo, self.binding, 'request', self.intent, 'customer:doc', lambda binding, intent: True), receipt)
        self.assertEqual(self.call(lambda binding, intent: True), receipt)
        self.assertEqual(self.produced, 2)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0], 1)

    def test_changed_intent_and_untrusted_material_are_rejected(self):
        receipt = self.call(lambda binding, intent: True)
        changed = deepcopy(self.intent)
        changed['pages'] = [2]
        with self.assertRaises(ValueError):
            self.call(lambda binding, intent: True, changed)
        forged = deepcopy(self.intent)
        forged['material']['blob_ref'] = 'blob:ui26-attachments/' + '0' * 64
        with self.assertRaises(ValueError):
            self.call(lambda binding, intent: True, forged)
        self.assertEqual(self.produced, 1)
        self.assertEqual(initial_import_status(self.repo, self.binding, 'request', self.intent, 'customer:doc', lambda binding, intent: True), receipt)


if __name__ == '__main__':
    unittest.main()
