import json
import os
from pathlib import Path
import tempfile
import unittest
from assisthub_core.enterprise_finance.answers import answer, EvidenceError, SQLiteRevisionReader
from assisthub_core.enterprise_finance.exports import export


class Repo:
    def __init__(self):
        self.data = {'document_id': 'd', 'revision': 'r1', 'facts': [{'id': 'f', 'payload': {'value': '12.5', 'currency': 'USD', 'unit': 'million', 'period': '2025'}, 'sources': [{'document_id': 'd', 'revision': 'r1', 'page': 1, 'table': 1, 'row': 2, 'column': 3, 'text': '12.5', 'verification_status': 'unverified'}]}]}
    def read_revision(self, customer, document, revision):
        return self.data


def allow(req):
    return {'version': 'c-a/1.0', 'request': req, 'outcome': 'allow', 'reason': None}


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.args = dict(customer='c', principal='p', document='d', revision='r1', fact_ids=['f'])
    def test_evidence_and_export_idempotent(self):
        a = answer(self.repo, allow, **self.args)
        self.assertEqual(a['facts'][0]['sources'][0]['row'], 2)
        first = export(self.repo, allow, **self.args)
        self.assertEqual(first, export(self.repo, allow, **self.args))
        self.assertEqual(json.loads(first), a)
    def test_revocation_and_recovery(self):
        calls = []
        def revoked(req):
            calls.append(req)
            return allow(req) if len(calls) == 1 else dict(allow(req), outcome='deny', reason='revoked')
        with self.assertRaises(PermissionError): answer(self.repo, revoked, **self.args)
        self.assertEqual(answer(self.repo, allow, **self.args)['revision'], 'r1')
    def test_mismatch_missing_and_bounds(self):
        with self.assertRaises(PermissionError): answer(self.repo, lambda r: dict(allow(r), request={}), **self.args)
        with self.assertRaises(EvidenceError): answer(self.repo, allow, **dict(self.args, revision='r2'))
        with self.assertRaises(EvidenceError): answer(self.repo, allow, **dict(self.args, fact_ids=['missing']))
        self.repo.data['facts'][0]['sources'][0]['revision'] = 'r2'
        with self.assertRaises(EvidenceError): answer(self.repo, allow, **self.args)
    def test_export_permission_revoked(self):
        def permission(req):
            result = allow(req)
            if req['action'] == 'export': result.update(outcome='unknown', reason='unavailable')
            return result
        with self.assertRaises(PermissionError): export(self.repo, permission, **self.args)


@unittest.skipUnless(os.environ.get('F02_J_FINANCE_DIR'), 'F02-J candidate path not supplied')
class SQLiteAnswerIntegrationTest(unittest.TestCase):
    def test_caller_owned_snapshot_and_policy(self):
        # Load the actual sibling candidate, without copying it into this package.
        import assisthub_core.enterprise_finance as finance
        from assisthub_core.store import Store
        finance.__path__.append(os.environ['F02_J_FINANCE_DIR'])
        from assisthub_core.enterprise_finance.repository import SQLiteRepository

        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / 'core.sqlite', Path(tmp) / 'blobs') as store:
                schema = Path(os.environ['F02_J_FINANCE_DIR'], 'schema.pending.sql').read_text()
                store.conn.executescript(schema)
                args = dict(customer='c', principal='p', document='d', revision='r1', fact_ids=['f'])
                snapshot = Repo().data
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    repo = SQLiteRepository(store, caller_owned=True)
                    reader = SQLiteRevisionReader(repo, lambda c, d: 'c:d' if (c, d) == ('c', 'd') else None)
                    repo.create_revision('c:d', None, 'r1', snapshot)
                    newer = json.loads(json.dumps(snapshot))
                    newer['revision'] = 'r2'
                    newer['facts'][0]['sources'][0]['revision'] = 'r2'
                    newer['facts'][0]['payload']['value'] = '99'
                    repo.create_revision('c:d', 'r1', 'r2', newer)
                    result = answer(reader, allow, **args)
                    self.assertEqual(result, snapshot)
                    self.assertEqual(json.loads(export(reader, allow, **args)), result)
                    self.assertEqual(json.loads(export(reader, allow, **dict(args, revision='r2')))['facts'][0]['payload']['value'], '99')
                    with self.assertRaises(EvidenceError):
                        answer(reader, allow, **dict(args, customer='other'))
                    calls = []
                    def revoke(req):
                        calls.append(req)
                        return allow(req) if len(calls) == 1 else dict(allow(req), outcome='deny', reason='revoked')
                    with self.assertRaises(PermissionError):
                        answer(reader, revoke, **args)
                    calls.clear()
                    def revoke_export(req):
                        if req['action'] == 'export':
                            calls.append(req)
                            if len(calls) == 2:
                                return dict(allow(req), outcome='deny', reason='revoked')
                        return allow(req)
                    with self.assertRaises(PermissionError):
                        export(reader, revoke_export, **args)
                    malformed = json.loads(json.dumps(newer))
                    malformed['revision'] = 'r3'
                    repo.create_revision('c:d', 'r2', 'r3', malformed)
                    with self.assertRaises(EvidenceError):
                        answer(reader, allow, **dict(args, revision='r3'))
                    with self.assertRaises(KeyError):
                        answer(reader, allow, **dict(args, revision='absent'))
                    self.assertTrue(store.conn.in_transaction)
                    store.conn.execute('ROLLBACK')
                with self.assertRaises(RuntimeError):
                    answer(reader, allow, **args)
                self.assertEqual(store.conn.execute('SELECT COUNT(*) FROM finance_revisions').fetchone()[0], 0)
