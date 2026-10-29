"""Explicit finance integration against a supplied paired backend source."""
import os,sys,json,tempfile,unittest
from pathlib import Path
from contextlib import contextmanager
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
value=os.environ.get('D03_BACKEND_ROOT')
if not value: raise SystemExit('D03_BACKEND_ROOT must explicitly specify the paired backend root')
backend=Path(value).resolve()
if not (backend/'core/assisthub_core/enterprise_finance/repository.py').is_file(): raise SystemExit('D03_BACKEND_ROOT must point to the paired backend source')
sys.path[:0]=[str(backend),str(backend/'core')]
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import register, TrustedFinance, HostFinance
AUTH=dict(authenticated=True,principal='alice',profile='p')

def req(app,path,body=None,method='POST'):
    return app.handle(Request(method,'/api/features/enterprise_finance/'+path,{}, {},body))

class Routes(unittest.TestCase):
    def make(self,service=None,auth=AUTH):
        app=App(services={} if service is None else {'enterprise_finance':service})
        app.set_auth_provider(lambda _:auth)
        register(app)
        return app

    def test_actual_sqlite_reader_and_f02j_edit(self):
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'core.sqlite', Path(temp)/'blobs') as store:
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
                with self.assertRaises(ApiError) as e: req(app, 'export', dict(revision='r1',idempotencyKey='k'))
                self.assertEqual(e.exception.code, 'EXPORT_PROVIDER_UNAVAILABLE')
                with self.assertRaises(ApiError) as e: req(app, 'materials', method='GET')
                self.assertEqual(e.exception.code, 'MATERIAL_LIST_UNAVAILABLE')

    def test_real_answer_and_export(self):
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import save_revision, begin_processing, complete_sourced_processing
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'core.sqlite', Path(temp)/'blobs') as store:
                source = dict(document_id='d', revision='r1', page=1, table=1, row=1, column=1, text='12', verification_status='unverified')
                snapshot = dict(document_id='d', revision='r1', facts=[dict(id='f', payload=dict(value='12',currency='USD',unit='m',period='2025'), sources=[source])])
                storage_source = dict(source, document_id='tenant:d')
                repo = SQLiteRepository(store)
                save_revision(repo, 'tenant:d', None, 'r1', [storage_source])
                job = begin_processing(repo, 'job', 'tenant:d', 'r1')
                facts = [dict(id='f', payload=snapshot['facts'][0]['payload'], sources=[storage_source])]
                complete_sourced_processing(repo, 'job', job['attempt'], 'tenant:d', 'r1', facts)
                checks = []
                evidence_binding = {'job_key': None}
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
                            yield dict(customer='tenant', principal=auth['principal'], repository=SQLiteRepository(store, caller_owned=True), resolve_key=lambda c,d:c+':'+d, permission=permission, evidence_job_key=evidence_binding['job_key'], answer_provider=lambda c,p,a:dict(document_id='d',fact_ids=['f'],answer='12' if a['revision'] == 'r1' else '13'), export_provider=provider)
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
                second = begin_processing(repo, 'second', 'tenant:d', 'r1')
                complete_sourced_processing(repo, 'second', second['attempt'], 'tenant:d', 'r1', facts)
                with self.assertRaises(ApiError) as e:
                    req(app, 'answer', dict(question='q',revision='r1'))
                self.assertEqual(e.exception.status, 409)
                evidence_binding['job_key'] = 'job'
                self.assertEqual(req(app, 'answer', dict(question='q',revision='r1'))[1]['payload']['citations'], [source])
                edit = dict(document_id='d', revision='r1', cell=source, text='13', request_key='edit')
                receipt = req(app, 'revise', edit)[1]['payload']
                self.assertEqual(req(app, 'revise', edit)[1]['payload'], receipt)
                with self.assertRaises(ApiError) as e:
                    req(app, 'revise', dict(edit, text='different'))
                self.assertEqual(e.exception.status, 409)
                with self.assertRaises(ApiError) as e:
                    req(app, 'answer', dict(question='q',revision='r1'))
                self.assertEqual(e.exception.status, 409)
                new_revision = receipt['revision']
                with self.assertRaises(ApiError) as e:
                    req(app, 'answer', dict(question='q',revision=new_revision))
                self.assertEqual(e.exception.status, 409)
                new_cells = repo.read_revision('tenant:d', new_revision)
                new_job = begin_processing(repo, 'new-job', 'tenant:d', new_revision)
                complete_sourced_processing(repo, 'new-job', new_job['attempt'], 'tenant:d', new_revision,
                    [dict(id='f', payload=dict(value='13',currency='USD',unit='m',period='2025'), sources=new_cells)])
                evidence_binding['job_key'] = 'new-job'
                updated = req(app, 'answer', dict(question='q',revision=new_revision))[1]['payload']
                self.assertEqual((updated['answer'], updated['citations'][0]['text']), ('13', '13'))
                req(app, 'export', dict(revision=new_revision,idempotencyKey='new'))
                self.assertEqual(exported[-1]['facts'][0]['payload']['value'], '13')

    def test_revocation_after_edit_rolls_back(self):
        from assisthub_core.store import Store
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        with tempfile.TemporaryDirectory() as temp:
            with Store(Path(temp)/'db', Path(temp)/'blobs') as store:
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


if __name__ == '__main__': unittest.main()
