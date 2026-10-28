import json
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


class SQLiteAnswerIntegrationTest(unittest.TestCase):
    def test_actual_producers_store_selection_reopen_and_rollback(self):
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import save_revision, begin_processing, complete_processing, complete_sourced_processing, edit_cell
        from adapters.enterprise_finance.parser import SyntheticDocument, SyntheticFinancialParser
        from assisthub_core.enterprise_finance.facts import FinancialFact, SourcedFact
        from assisthub_core.enterprise_finance.rules import calculate_with_lineage
        from assisthub_core.enterprise_finance.revisions import StaleRevision

        with tempfile.TemporaryDirectory() as tmp:
            path, blobs = Path(tmp) / 'core.sqlite', Path(tmp) / 'blobs'
            store = Store(path, blobs)
            try:
                repo = SQLiteRepository(store)
                parsed = SyntheticFinancialParser().parse(
                    'c:d', 'r1', SyntheticDocument((((('12.5',), ('2',)),),)))
                cells = [cell.to_cf_cell() for cell in parsed.cells]
                save_revision(repo, 'c:d', None, 'r1', cells)
                inputs = [SourcedFact('f'+str(i), FinancialFact(cell['text'], 'USD', 'million', '2025'), cell)
                          for i, cell in enumerate(cells)]
                calculated = calculate_with_lineage('add', *inputs)
                facts = [dict(id='sum', payload=calculated['result'], sources=[item['cell'] for item in calculated['inputs']])]
                job = begin_processing(repo, 'job', 'c:d', 'r1')
                with self.assertRaises(ValueError):
                    complete_sourced_processing(repo, 'job', job['attempt'] + 1, 'c:d', 'r1', facts)
                with self.assertRaises(ValueError):
                    complete_sourced_processing(repo, 'job', job['attempt'], 'other', 'r1', facts)
                forged = json.loads(json.dumps(facts))
                forged[0]['sources'][0]['text'] = 'forged'
                with self.assertRaises(ValueError):
                    complete_sourced_processing(repo, 'job', job['attempt'], 'c:d', 'r1', forged)
                with self.assertRaises(ValueError):
                    complete_sourced_processing(repo, 'job', job['attempt'], 'c:d', 'r1', [dict(facts[0], payload=dict(facts[0]['payload'], value='NaN'))])
                complete_sourced_processing(repo, 'job', job['attempt'], 'c:d', 'r1', facts)
                bare = begin_processing(repo, 'bare', 'c:d', 'r1')
                complete_processing(repo, 'bare', bare['attempt'], [inputs[0].fact.to_wire()])
                args = dict(customer='c', principal='p', document='d', revision='r1', fact_ids=['sum'])
                resolve = lambda c, d: 'c:d' if (c, d) == ('c', 'd') else None
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    owned = SQLiteRepository(store, caller_owned=True)
                    reader = SQLiteRevisionReader(owned, resolve)
                    result = answer(reader, allow, **args)
                    self.assertEqual(result['facts'][0]['payload']['value'], '14.5')
                    self.assertEqual([x['document_id'] for x in result['facts'][0]['sources']], ['d', 'd'])
                    self.assertEqual(json.loads(export(reader, allow, **args)), result)
                    with self.assertRaises(EvidenceError):
                        answer(reader, allow, **dict(args, customer='other'))
                    with self.assertRaises(ValueError):
                        answer(SQLiteRevisionReader(owned, resolve, 'bare'), allow, **args)
                    with self.assertRaises(ValueError):
                        answer(SQLiteRevisionReader(owned, resolve, 'missing'), allow, **args)
                    duplicate = begin_processing(owned, 'second', 'c:d', 'r1')
                    complete_sourced_processing(owned, 'second', duplicate['attempt'], 'c:d', 'r1', facts)
                    with self.assertRaises(ValueError): answer(reader, allow, **args)
                    self.assertEqual(answer(SQLiteRevisionReader(owned, resolve, 'job'), allow, **args), result)
                    store.conn.rollback()
                store.close()
                store = Store(path, blobs)
                repo = SQLiteRepository(store)
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    reader = SQLiteRevisionReader(SQLiteRepository(store, caller_owned=True), resolve, 'job')
                    self.assertEqual(answer(reader, allow, **args), result)
                    store.conn.rollback()
                self.assertEqual(store.conn.execute("SELECT count(*) FROM finance_jobs WHERE job_key='second'").fetchone()[0], 0)
                pending = begin_processing(repo, 'pending', 'c:d', 'r1')
                receipt = edit_cell(repo, dict(document_id='c:d', revision='r1', cell=cells[0], text='13', request_key='edit'))
                with self.assertRaises(StaleRevision):
                    complete_sourced_processing(repo, 'pending', pending['attempt'], 'c:d', 'r1', facts)
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    reader = SQLiteRevisionReader(SQLiteRepository(store, caller_owned=True), resolve, 'job')
                    with self.assertRaises(StaleRevision): answer(reader, allow, **args)
                    with self.assertRaises(ValueError): answer(reader, allow, **dict(args, revision=receipt['revision']))
                    store.conn.rollback()
                new_revision = receipt['revision']
                new_cells = repo.read_revision('c:d', new_revision)
                new_inputs = [SourcedFact('new'+str(i), FinancialFact(c['text'], 'USD', 'million', '2025'), c)
                              for i, c in enumerate(new_cells)]
                new_calc = calculate_with_lineage('add', *new_inputs)
                new_facts = [dict(id='sum', payload=new_calc['result'], sources=[item['cell'] for item in new_calc['inputs']])]
                new_job = begin_processing(repo, 'new-job', 'c:d', new_revision)
                complete_sourced_processing(repo, 'new-job', new_job['attempt'], 'c:d', new_revision, new_facts)
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    reader = SQLiteRevisionReader(SQLiteRepository(store, caller_owned=True), resolve, 'new-job')
                    updated = answer(reader, allow, **dict(args, revision=new_revision))
                    self.assertEqual(updated['facts'][0]['payload']['value'], '15')
                    self.assertEqual(updated['facts'][0]['sources'][0]['text'], '13')
                    self.assertEqual(json.loads(export(reader, allow, **dict(args, revision=new_revision))), updated)
                    store.conn.rollback()
            finally:
                store.close()
