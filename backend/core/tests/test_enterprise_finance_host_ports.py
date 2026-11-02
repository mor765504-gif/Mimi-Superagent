"""F02-Q host over current Core Store; selector and answerer are synthetic fixtures."""
import importlib
import importlib.util
import json
import hashlib
from datetime import timedelta
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / 'core'))
import deploy.mimi_cli
import deploy.mimi_cli.enterprise_binding  # frozen trusted projection
# Preserve the canonical module identity shared by CaseHost and other suites.
service_module = importlib.import_module('deploy.mimi_cli.enterprise_service')
spec = importlib.util.spec_from_file_location('frozen_enterprise_host_tests', BACKEND / 'core/tests/test_enterprise_host.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

class FinancePorts(base.EnterpriseSocketTests):
    def setUp(self):
        super().setUp()
        self.assertEqual(Path(service_module.__file__).resolve(), (ROOT / 'deploy/mimi_cli/enterprise_service.py').resolve())
        import assisthub_core.enterprise_finance.answers as answers
        import assisthub_core.enterprise_finance.exports as exports
        self.assertEqual(Path(answers.__file__).resolve(), (BACKEND / 'core/assisthub_core/enterprise_finance/answers.py').resolve())
        self.assertEqual(Path(exports.__file__).resolve(), (BACKEND / 'core/assisthub_core/enterprise_finance/exports.py').resolve())

    def test_unconfigured_case_uses_canonical_service_and_stays_unavailable(self):
        from deploy.mimi_cli import case_host
        from assisthub_core.core_protocol import CoreError
        self.assertIs(case_host.EnterpriseService, service_module.EnterpriseService)
        service = self.bind()
        self.assertIsNone(service._native_originals)
        self.assertNotIn('enterprise_cases', self.server.services.enterprise_hosts)
        with self.assertRaises(CoreError) as rejected:
            self.client.call('enterprise_cases', dict(selector='trusted', operation='list',
                                                      args={'case_id': 'case'}))
        self.assertEqual(rejected.exception.code, 'SERVICE_UNAVAILABLE')

    def setup_finance(self):
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing, complete_sourced_processing
        self.service = self.bind(finance_key=lambda c, d: c + ':' + d,
                  finance_selector=lambda c, p, q, r: dict(document_id='doc', fact_ids=['f']),
                  finance_answerer=lambda q, e: '42')
        cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')
        self.call('finance', 'revise', dict(document_id='doc', expected=None, revision='r1', cells=[cell]))
        repo = SQLiteRepository(self.server.store)
        job = begin_processing(repo, 'job', 'customer-a:doc', 'r1')
        fact = dict(id='f', payload=dict(value='42', currency='USD', unit='one', period='2025'), sources=[dict(cell, document_id='customer-a:doc')])
        complete_sourced_processing(repo, 'job', job['attempt'], 'customer-a:doc', 'r1', [fact])

    def install_schema(self):
        self.assertEqual(self.server.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '41')

    def question(self):
        return self.call('finance', 'answer', dict(question='Revenue?', revision='r1'))['payload']

    def test_unconfigured_and_legacy(self):
        self.setup_finance()
        self.service.finance_selector = None
        self.assertEqual(self.client.enterprise_access('trusted')['operations']['answer'], 'unconfigured')
        self.error('SERVICE_UNAVAILABLE', self.question)
        old = dict(document_id='doc', revision='r1', fact_ids=['f'])
        answer = self.call('finance', 'answer', old)['payload']
        self.assertEqual(json.loads(self.call('finance', 'export', old)['payload']), answer)
        self.error('BAD_REQUEST', lambda: self.call('finance', 'answer', dict(old, fact_ids=['missing'])))

    def test_persisted_bytes_reopen_conflict_and_scope(self):
        self.setup_finance(); self.install_schema(); self.question()
        args = dict(revision='r1', idempotencyKey='same')
        receipt = self.call('finance', 'export', args)['payload']
        row = self.server.store.conn.execute('SELECT payload, digest, fingerprint FROM finance_export_receipts').fetchone()
        self.assertEqual(hashlib.sha256(row[0]).hexdigest(), row[1])
        self.assertEqual(json.loads(row[0])['facts'][0]['sources'][0]['revision'], 'r1')
        self.error('BAD_REQUEST', lambda: self.call('finance', 'export', dict(revision='other', idempotencyKey='same')))
        self.server.stop(); self._start()
        self.bind(finance_key=lambda c,d: c+':'+d, finance_selector=lambda c,p,q,r: dict(document_id='doc', fact_ids=['f']), finance_answerer=lambda q,e: '42')
        self.assertEqual(self.call('finance', 'export', args)['payload'], receipt)
        previous_binding, previous_value = self.binding, self.value
        self.binding = self.projection.HostBinding('customer-a', 'alice', 'other-session', 2)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', previous_value.authority)
        self.error('BAD_REQUEST', lambda: self.call('finance', 'export', args))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0], 1)
        self.binding, self.value = previous_binding, previous_value

    def test_ambiguous_binding_rejected_and_conflict(self):
        self.setup_finance(); self.install_schema(); self.question()
        args = dict(revision='r1', idempotencyKey='same')
        receipt = self.call('finance', 'export', args)['payload']
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing, complete_sourced_processing
        repo = SQLiteRepository(self.server.store)
        cell = dict(document_id='customer-a:doc2', revision='r1', page=1, table=1, row=1, column=1, text='9', verification_status='unverified')
        from assisthub_core.enterprise_finance.jobs import save_revision
        save_revision(repo, 'customer-a:doc2', None, 'r1', [cell])
        job = begin_processing(repo, 'job2', 'customer-a:doc2', 'r1')
        complete_sourced_processing(repo, 'job2', job['attempt'], 'customer-a:doc2', 'r1', [dict(id='g', payload=dict(value='9',currency='USD',unit='one',period='2025'),sources=[cell])])
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        grants = self.value.authority.grants + tuple(Grant('customer-a', 'alice', 'owner', 'financial_document', 'doc2', a, self.now + timedelta(days=1), False) for a in ('read','export'))
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', True, grants))
        self.service.finance_selector = lambda c,p,q,r: dict(document_id='doc2', fact_ids=['g'])
        self.question()
        self.error('BAD_REQUEST', lambda: self.call('finance', 'export', args))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'export', dict(revision='r1', idempotencyKey='new')))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0], 1)
        self.assertTrue(receipt['export_id'])

    def test_same_key_different_valid_revision_conflicts(self):
        self.setup_finance(); self.install_schema(); self.question()
        first = self.call('finance', 'export', dict(revision='r1', idempotencyKey='k'))['payload']
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing, complete_sourced_processing
        cell = dict(document_id='doc', revision='r2', page=1, table=1, row=1, column=1, text='44', verification_status='unverified')
        self.call('finance', 'revise', dict(document_id='doc', expected='r1', revision='r2', cells=[cell]))
        repo = SQLiteRepository(self.server.store)
        job = begin_processing(repo, 'job2', 'customer-a:doc', 'r2')
        complete_sourced_processing(repo, 'job2', job['attempt'], 'customer-a:doc', 'r2', [dict(id='f', payload=dict(value='44',currency='USD',unit='one',period='2025'),sources=[dict(cell,document_id='customer-a:doc')])])
        self.call('finance', 'answer', dict(question='Revenue?', revision='r2'))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'export', dict(revision='r2', idempotencyKey='k')))
        rows = self.server.store.conn.execute('SELECT revision, export_id FROM finance_export_receipts').fetchall()
        self.assertEqual([tuple(row) for row in rows], [('r1', first['export_id'])])

    def test_incomplete_schema_is_unconfigured(self):
        self.setup_finance()
        self.server.store.conn.execute('DROP TABLE finance_answer_bindings')
        self.server.store.conn.execute('DROP TABLE finance_export_receipts')
        self.server.store.conn.execute('CREATE TABLE finance_answer_bindings (customer TEXT)')
        self.server.store.conn.execute('CREATE TABLE finance_export_receipts (customer TEXT)')
        self.assertEqual(self.client.enterprise_access('trusted')['operations']['export'], 'unconfigured')
        self.error('SERVICE_UNAVAILABLE', self.question)

    def test_final_revocation_rolls_back_answer_and_export(self):
        self.setup_finance(); self.install_schema()
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
        original = self.value
        def revoke_answer(q, e):
            self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
            return '42'
        self.service.finance_answerer = revoke_answer
        self.error('SERVICE_REJECTED', self.question)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_answer_bindings').fetchone()[0], 0)
        self.value = original; self.service.finance_answerer = lambda q,e: '42'
        original_lifecycle = self.service._enforce_lifecycle
        def revoke_after_binding(domain, op):
            if op == 'answer' and self.server.store.conn.execute('SELECT count(*) FROM finance_answer_bindings').fetchone()[0]:
                self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
            original_lifecycle(domain, op)
        self.service._enforce_lifecycle = revoke_after_binding
        self.error('SERVICE_REJECTED', self.question)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_answer_bindings').fetchone()[0], 0)
        self.value = original; self.service._enforce_lifecycle = original_lifecycle; self.question()
        # Expire during the post-persist authorization check; effect must roll back.
        original_lifecycle = self.service._enforce_lifecycle
        def lifecycle(domain, op):
            if op == 'export' and self.server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0]:
                self.now += timedelta(days=2)
            original_lifecycle(domain, op)
        self.service._enforce_lifecycle = lifecycle
        self.error('SERVICE_REJECTED', lambda: self.call('finance', 'export', dict(revision='r1', idempotencyKey='k')))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0], 0)

    def test_natural_socket_and_replay(self):
        self.setup_finance()
        self.install_schema()
        self.error('SERVICE_REJECTED', lambda: self.public.call('enterprise_finance', dict(selector='trusted', operation='answer', args=dict(question='Revenue?', revision='r1'))))
        self.assertEqual(self.client.enterprise_access('trusted')['operations']['answer'], 'available')
        result = self.call('finance', 'answer', dict(question='Revenue?', revision='r1'))['payload']
        self.assertEqual((result['answer'], result['revision'], result['citations'][0]['document_id']), ('42', 'r1', 'doc'))
        args = dict(revision='r1', idempotencyKey='k')
        receipt = self.call('finance', 'export', args)['payload']
        self.assertEqual(self.call('finance', 'export', args)['payload'], receipt)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0], 1)

    def test_download_current_scope_evidence_and_reauthorization(self):
        import base64
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
        self.setup_finance(); self.install_schema(); self.question()
        receipt = self.call('finance', 'export', dict(revision='r1', idempotencyKey='download'))['payload']
        args = {'export_id': receipt['export_id']}
        row = self.server.store.conn.execute('SELECT payload,digest FROM finance_export_receipts').fetchone()
        result = self.call('finance', 'download', args)['payload']
        self.assertEqual(base64.b64decode(result['data']), bytes(row[0]))
        self.assertEqual(result['sha256'], row[1])
        original_binding, original_value = self.binding, self.value
        self.binding = self.projection.HostBinding('customer-a', 'alice', 'another-session', 2)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', original_value.authority)
        self.error('BAD_REQUEST', lambda: self.call('finance', 'download', args))
        self.binding = original_binding
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
        self.error('SERVICE_REJECTED', lambda: self.call('finance', 'download', args))
        self.value = original_value
        current = self.server.store.conn.execute("SELECT result_json FROM finance_jobs WHERE job_key='job'").fetchone()[0]
        self.assertIn('42', current)
        self.server.store.conn.execute("UPDATE finance_jobs SET result_json=? WHERE job_key='job'", (current.replace('42', '43'),))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'download', args))

if __name__ == '__main__':
    unittest.main()
