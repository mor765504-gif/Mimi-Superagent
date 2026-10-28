import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import contextmanager

from server.app import App, Request
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import register, TrustedFinance, HostFinance

AUTH = dict(authenticated=True, principal='alice', profile='p')
ROOT = Path(__file__).resolve().parents[4]
BACKEND = Path(os.environ.get('F02Q_BACKEND', '/Users/run176504/Documents/Codex/assisthub-wt/d03-sol-f02-q-20261029'))
F02J = Path(os.environ.get('F02J_BACKEND', '/Users/run176504/Documents/Codex/assisthub-wt/d03-f02-j-20261029'))
sys.path.insert(0, str(BACKEND / 'core'))


def req(app, path, body=None, method='POST'):
    return app.handle(Request(method, '/api/features/enterprise_finance/' + path, {}, {}, body))


class Routes(unittest.TestCase):
    def make(self, service=None, auth=AUTH):
        app = App(services={} if service is None else {'enterprise_finance': service})
        app.set_auth_provider(lambda _: auth)
        register(app)
        return app

    def test_auth_unavailable_and_spoofing(self):
        app = self.make()
        with self.assertRaises(ApiError) as e: req(app, 'materials', method='GET')
        self.assertEqual((e.exception.status, e.exception.code), (503, 'FINANCE_UNAVAILABLE'))
        with self.assertRaises(ApiError) as e: req(self.make(auth=None), 'materials', method='GET')
        self.assertEqual(e.exception.status, 401)
        with self.assertRaises(ApiError) as e: req(app, 'answer', {'question':'q', 'revision':'r', 'principal':'mallory'})
        self.assertEqual(e.exception.status, 400)

    def test_frozen_host_operation_and_ui_requests(self):
        calls = []
        def host(op, payload):
            calls.append((op, payload))
            return dict(version='c-f/1.0', outcome='unknown', reason='unconfigured', payload=None)
        app = self.make(HostFinance(host, lambda auth: 'trusted-' + auth['principal']))
        for path, data in [('revision',dict(document_id='d',revision='r')), ('revise',dict(document_id='d',revision='r',cell={},text='x',request_key='k')), ('answer',dict(question='q',revision='r')), ('export',dict(revision='r',idempotencyKey='k'))]:
            self.assertEqual(req(app, path, data)[1]['outcome'], 'unknown')
        req(app, 'materials', method='GET')
        self.assertEqual([c[1]['operation'] for c in calls], ['get_revision','revise','answer','export','list_materials'])
        self.assertTrue(all(c[0] == 'enterprise_finance' and c[1]['selector'] == 'trusted-alice' for c in calls))

    def test_actual_sqlite_reader_and_f02j_edit(self):
        import assisthub_core.enterprise_finance as finance
        finance.__path__.append(str(F02J / 'core/assisthub_core/enterprise_finance'))
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'core.sqlite', Path(temp)/'blobs') as store:
                store.conn.executescript((F02J/'core/assisthub_core/enterprise_finance/schema.pending.sql').read_text())
                cell = dict(document_id='tenant:d', revision='r1', page=1, table=1, row=1, column=1, text='old', verification_status='unverified')
                SQLiteRepository(store).create_revision('tenant:d', None, 'r1', [cell])
                decisions = []
                def permission(request):
                    decisions.append(request)
                    return dict(version='c-a/1.0', request=request, outcome='allow', reason=None)
                @contextmanager
                def context(auth):
                    with store._lock:
                        store.conn.execute('BEGIN IMMEDIATE')
                        try:
                            yield dict(customer='tenant', principal=auth['principal'], repository=SQLiteRepository(store, caller_owned=True), resolve_key=lambda c,d: c+':'+d, permission=permission)
                            store.conn.execute('COMMIT')
                        except BaseException:
                            store.conn.execute('ROLLBACK')
                            raise
                app = self.make(TrustedFinance(context))
                data = req(app, 'revision', dict(document_id='d', revision='r1'))[1]['payload']
                self.assertEqual(data['cells'][0]['document_id'], 'd')
                request = dict(document_id='d', revision='r1', cell=data['cells'][0], text='new', request_key='k')
                receipt = req(app, 'revise', request)[1]['payload']
                self.assertTrue(receipt['applied'])
                self.assertEqual(receipt, req(app, 'revise', request)[1]['payload'])
                self.assertEqual(req(app, 'revision', dict(document_id='d', revision=receipt['revision']))[1]['payload']['cells'][0]['text'], 'new')
                self.assertEqual(len(decisions), 8)
                with self.assertRaises(ApiError) as e: req(app, 'answer', dict(question='q', revision='r1'))
                self.assertEqual(e.exception.code, 'ANSWER_PROVIDER_UNAVAILABLE')
                with self.assertRaises(ApiError) as e: req(app, 'materials', method='GET')
                self.assertEqual(e.exception.code, 'MATERIAL_LIST_UNAVAILABLE')

    def test_real_answer_and_export(self):
        import assisthub_core.enterprise_finance as finance
        finance.__path__.append(str(F02J / 'core/assisthub_core/enterprise_finance'))
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'core.sqlite', Path(temp)/'blobs') as store:
                store.conn.executescript((F02J/'core/assisthub_core/enterprise_finance/schema.pending.sql').read_text())
                source = dict(document_id='d', revision='r1', page=1, table=1, row=1, column=1, text='12', verification_status='unverified')
                snapshot = dict(document_id='d', revision='r1', facts=[dict(id='f', payload=dict(value='12',currency='USD',unit='m',period='2025'), sources=[source])])
                SQLiteRepository(store).create_revision('tenant:d', None, 'r1', snapshot)
                checks = []
                def permission(request):
                    checks.append(request)
                    return dict(version='c-a/1.0', request=request, outcome='allow', reason=None)
                exported = []
                def provider(stage, customer, principal, args, *payload):
                    if stage == 'resolve': return dict(document_id='d', fact_ids=['f'])
                    exported.append(json.loads(payload[0]))
                    return dict(revision=args['revision'], export_id='e1')
                @contextmanager
                def context(auth):
                    with store._lock:
                        store.conn.execute('BEGIN IMMEDIATE')
                        try:
                            yield dict(customer='tenant', principal=auth['principal'], repository=SQLiteRepository(store, caller_owned=True), resolve_key=lambda c,d:c+':'+d, permission=permission, answer_provider=lambda c,p,a:dict(document_id='d',fact_ids=['f'],answer='12'), export_provider=provider)
                            store.conn.execute('COMMIT')
                        except BaseException:
                            store.conn.execute('ROLLBACK')
                            raise
                app = self.make(TrustedFinance(context))
                result = req(app, 'answer', dict(question='q',revision='r1'))[1]['payload']
                self.assertEqual(result['citations'], [source])
                result = req(app, 'export', dict(revision='r1',idempotencyKey='k'))[1]['payload']
                self.assertEqual(result['export_id'], 'e1')
                self.assertEqual(exported, [snapshot])
                self.assertTrue(all(x['principal']['id'] == 'alice' and x['customer']['id'] == 'tenant' for x in checks))

    def test_revocation_after_edit_rolls_back(self):
        import assisthub_core.enterprise_finance as finance
        finance.__path__.append(str(F02J / 'core/assisthub_core/enterprise_finance'))
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'db', Path(temp)/'blobs') as store:
                store.conn.executescript((F02J/'core/assisthub_core/enterprise_finance/schema.pending.sql').read_text())
                cell = dict(document_id='c:d',revision='r1',page=1,table=1,row=1,column=1,text='old',verification_status='unverified')
                SQLiteRepository(store).create_revision('c:d', None, 'r1', [cell])
                count = []
                def permission(r):
                    count.append(r)
                    return dict(version='c-a/1.0',request=r,outcome='allow' if len(count)==1 else 'deny',reason=None if len(count)==1 else 'revoked')
                @contextmanager
                def context(auth):
                    with store._lock:
                        store.conn.execute('BEGIN IMMEDIATE')
                        try:
                            yield dict(customer='c',principal=auth['principal'],repository=SQLiteRepository(store,caller_owned=True),resolve_key=lambda c,d:c+':'+d,permission=permission)
                            store.conn.execute('COMMIT')
                        except BaseException:
                            store.conn.execute('ROLLBACK')
                            raise
                request = dict(document_id='d',revision='r1',cell=dict(cell,document_id='d'),text='new',request_key='key')
                with self.assertRaises(ApiError) as e: req(self.make(TrustedFinance(context)), 'revise', request)
                self.assertEqual(e.exception.status, 403)
                self.assertEqual(store.conn.execute('SELECT current_revision FROM finance_documents').fetchone()[0], 'r1')
                self.assertEqual(store.conn.execute('SELECT COUNT(*) FROM finance_edit_receipts').fetchone()[0], 0)

    def test_http_lifecycle(self):
        import threading
        import urllib.request
        from server.app import create_server
        class Service:
            def call(self, op, args, auth):
                return dict(version='c-f/1.0',outcome='success',reason=None,payload=[dict(document_id='d',revision='r',title='Title')])
        server = create_server(self.make(Service()), 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen('http://127.0.0.1:%s/api/features/enterprise_finance/materials' % server.server_port) as response:
                self.assertEqual(json.load(response)['payload'][0]['title'], 'Title')
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_reject_mismatched_success(self):
        class Service:
            def call(self, op, args, auth):
                return dict(version='c-f/1.0', outcome='success', reason=None, payload=dict(document_id='d', revision='r2', cells=[]))
        with self.assertRaises(ApiError) as e:
            req(self.make(Service()), 'revise', dict(document_id='d', revision='r1', cell={}, text='x', request_key='k'))
        self.assertEqual(e.exception.code, 'INVALID_FINANCE_RESPONSE')

if __name__ == '__main__': unittest.main()
