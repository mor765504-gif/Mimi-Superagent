"""Current reviewed finance revision uses real held native source and approvals."""
import unittest
import core.tests.test_enterprise_original_material as original_fixture


def _publish_marker(path, data):
    """Publish a complete child-process handoff to the polling parent."""
    import json, os
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('x') as out:
        json.dump(data, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)

class RevisionProducerTests(unittest.TestCase):
    def setUp(self):
        self.fixture=original_fixture.ActualOriginalMaterialTests('test_actual_signed_source_registration_open_range_and_release')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)

    def test_edited_current_revision_produces_real_sourced_evidence(self):
        f=self.fixture
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        current=f.authority.current()
        export=Grant('customer','owner','owner','financial_document','doc','export',datetime.now(timezone.utc)+timedelta(minutes=10),False)
        f.authority.replace(AuthoritySnapshot('owner',True,current.grants+(export,)))
        f.register()
        # Trusted host selection supplies semantics and locator, never a value or authority.
        f.service.finance_revision_selector=lambda cells:[dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='edit-1')
        receipt=f.call('revise',args);revision=receipt['revision']
        self.assertEqual(f.call('revise',args)['revision'],revision)
        answer=f.call('answer',dict(question='Revenue?',revision=revision))
        self.assertEqual(answer['revision'],revision)
        self.assertEqual(answer['citations'][0]['text'],'67,535')
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        evidence=SQLiteRepository(f.server.store).read_completed_evidence('customer:doc',revision)
        self.assertEqual(evidence['facts'][0]['payload']['value'],'67535')
        with f.server.store._lock:
            self.assertEqual(f.server.store.conn.execute("SELECT count(*) FROM finance_jobs WHERE revision=?",(revision,)).fetchone()[0],1)
        from assisthub_core.core_protocol import CoreError
        with self.assertRaises(CoreError):f.call('answer',dict(question='Revenue?',revision='r1'))
        with self.assertRaises(CoreError):f.call('export',dict(revision='r1',idempotencyKey='stale'))
        exported=f.call('export',dict(revision=revision,idempotencyKey='export-1'))
        self.assertEqual(exported,f.call('export',dict(revision=revision,idempotencyKey='export-1')))
        data=f.call('download',dict(export_id=exported['export_id']))
        import base64,hashlib
        self.assertEqual(data['sha256'],hashlib.sha256(base64.b64decode(data['data'])).hexdigest())
        opened=f.call('original_open',dict(document_id='doc',revision=revision,citation=f.citation))
        self.assertEqual(opened['sha256'],f.ref['sha256'])
        self.assertEqual(f.call('original_release',{'handle':opened['handle']}),{'released':True})
        current=f.authority.current()
        f.authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in current.grants if g.action!='write')))
        f.service.register_original(f.native['selector'],document_id='doc',revision=revision,citation=f.citation,
            material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        self.assertEqual(f.call('answer',dict(question='Revenue?',revision=revision))['revision'],revision)
        from core.tests.test_material_authority import event
        payload={'ticket':f.processing['ticket'],'binding':f.processing['binding']}
        f.source.material_authority('processing_revoke',{'payload':payload,'credential':f.signer.issue(event('stop-processing','/stop'),'processing_revoke',payload)})
        with self.assertRaises(CoreError):f.call('answer',dict(question='Revenue?',revision=revision))
        with self.assertRaises(CoreError):f.call('export',dict(revision=revision,idempotencyKey='after-revoke'))
        with self.assertRaises(CoreError):f.call('download',dict(export_id=exported['export_id']))

    def test_invalid_selector_leaves_durable_unreplayed_running_job(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register()
        f.service.finance_revision_selector=lambda cells:[dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025',value='999')]
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='bad')
        with self.assertRaises(CoreError):f.call('revise',args)
        with f.server.store._lock:
            conn=f.server.store.conn
            revision=conn.execute("SELECT current_revision FROM finance_documents WHERE document_id='customer:doc'").fetchone()[0]
            self.assertNotEqual(revision,'r1')
            self.assertEqual(tuple(conn.execute("SELECT state,attempt FROM finance_jobs WHERE revision=?",(revision,)).fetchone()),('running',1))
            self.assertEqual(conn.execute("SELECT count(*) FROM finance_edit_receipts").fetchone()[0],1)
        f.service.finance_revision_selector=lambda cells:self.fail('must not retry uncertain work')
        self.assertEqual(f.call('revise',args)['revision'],revision)

    def test_revoked_processing_cannot_create_revision_or_facts(self):
        from core.tests.test_material_authority import event
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register()
        f.service.finance_revision_selector=lambda cells:[dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        payload={'ticket':f.processing['ticket'],'binding':f.processing['binding']}
        f.source.material_authority('processing_revoke',{'payload':payload,'credential':f.signer.issue(event('stop-processing','/stop'),'processing_revoke',payload)})
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='revoked')
        with self.assertRaises(CoreError):f.call('revise',args)
        with f.server.store._lock:
            self.assertEqual(f.server.store.conn.execute("SELECT current_revision FROM finance_documents WHERE document_id='customer:doc'").fetchone()[0],'r1')
            self.assertEqual(f.server.store.conn.execute("SELECT count(*) FROM finance_jobs WHERE revision!='r1'").fetchone()[0],0)

    def test_expired_grant_after_selection_never_completes_job(self):
        import time
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        from assisthub_core.core_protocol import CoreError
        f=self.fixture; current=f.authority.current(); until=datetime.now(timezone.utc)+timedelta(seconds=3)
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,until,g.revoked) for g in current.grants)
        f.authority.replace(AuthoritySnapshot('owner',True,grants));f.register()
        def selector(cells):
            time.sleep(3.2)
            return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        f.service.finance_revision_selector=selector
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='expiry')
        with self.assertRaises(CoreError):f.call('revise',args)
        with f.server.store._lock:
            rows=f.server.store.conn.execute("SELECT state,attempt FROM finance_jobs WHERE revision!='r1'").fetchall()
            self.assertEqual([tuple(row) for row in rows],[('running',1)])

    def test_source_eof_prevents_new_revision(self):
        import time
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register();f.service.finance_revision_selector=lambda cells:self.fail('unexpected selection')
        f.source.close();deadline=time.monotonic()+3
        while f.native['selector'] in f.server.services.material_authority.grants and time.monotonic()<deadline:time.sleep(.01)
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='eof')
        with self.assertRaises(CoreError):f.call('revise',args)
        with f.server.store._lock:
            self.assertEqual(f.server.store.conn.execute("SELECT count(*) FROM finance_jobs WHERE revision!='r1'").fetchone()[0],0)

    def test_owner_reconciles_original_attempt_without_automatic_retry(self):
        from assisthub_core.core_protocol import CoreError
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        f=self.fixture;f.register();calls=[]
        def fail(cells):
            calls.append('uncertain');raise ValueError('synthetic_interruption')
        f.service.finance_revision_selector=fail
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='recover')
        with self.assertRaises(CoreError):f.call('revise',args)
        revision=f.call('revise',args)['revision']
        def selector(cells):
            calls.append('resume')
            return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        f.service.finance_revision_selector=selector
        kwargs=dict(document_id='doc',request_key='recover',material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        state=f.service.reconcile_revision(f.native['selector'],**kwargs)
        self.assertEqual((state['state'],state['revision'],state['attempt']),('UNKNOWN',revision,1))
        self.assertEqual(calls,['uncertain'])
        result=f.service.reconcile_revision(f.native['selector'],resume=True,**kwargs)
        self.assertEqual((result['state'],result['revision'],result['attempt']),('COMPLETE',revision,1))
        self.assertEqual(f.service.reconcile_revision(f.native['selector'],resume=True,**kwargs),result)
        self.assertEqual(calls,['uncertain','resume'])
        evidence=SQLiteRepository(f.server.store).read_completed_evidence('customer:doc',revision)
        self.assertEqual(evidence['facts'][0]['payload']['value'],'67535')
        self.assertEqual(f.call('answer',dict(question='Revenue?',revision=revision))['revision'],revision)
        opened=f.call('original_open',dict(document_id='doc',revision=revision,citation=f.citation))
        self.assertEqual(opened['sha256'],f.ref['sha256'])

    def test_real_core_kill_reopen_unknown_and_reconcile(self):
        import json, os, subprocess, sys, tempfile, time
        from pathlib import Path
        root=Path(tempfile.mkdtemp(prefix='crash-',dir=tempfile.gettempdir()))
        handoff=root/'handoff.json';stage_log=root/'stage.log';restart_log=root/'restart.log'
        stage=r"""
import json,os,sys,threading
from pathlib import Path
from core.tests.test_enterprise_original_material import ActualOriginalMaterialTests
f=ActualOriginalMaterialTests('test_actual_signed_source_registration_open_range_and_release');f.setUp();f.register()
def stop_after_stage(cells):
    path=Path(sys.argv[1]);data={'pid':os.getpid(),'root':str(f.root),'ref':f.ref,'revision':cells[0]['revision']}
    with path.open('w') as out:json.dump(data,out);out.flush();os.fsync(out.fileno())
    threading.Event().wait()
f.service.finance_revision_selector=stop_after_stage
f.call('revise',dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='crash'))
"""
        restart=r"""
import base64,hashlib,json,os,sys
from pathlib import Path
from datetime import datetime,timedelta,timezone
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from adapters.multimodal.ui26_materials import DocumentRegistry
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreSession,CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from deploy.mimi_cli.enterprise_service import EnterpriseService
from core.tests.test_material_authority import event
saved=json.loads(Path(sys.argv[1]).read_text());root=Path(saved['root']);ref=saved['ref'];key=b'x'*32
server=CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings(); trace=[]
def select(cells):
 trace.append('select');return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
service=EnterpriseService(server.store,bindings.session_context,finance_key=lambda c,d:c+':'+d,
 finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f']),finance_answerer=lambda q,e:'synthetic',finance_revision_selector=select).bind(server.services)
server.start();source=CoreSession(root/'host.sock').connect();signer=TurnSigner(key,owner='owner',chat='chat')
try:
 challenge=source.material_authority('challenge',{});payload={'challenge':challenge,'materials':[ref],'actions':['read']}
 native=source.material_authority('issue',{'payload':payload,'credential':signer.issue(event(),'material_issue',payload)})
 until=datetime.now(timezone.utc)+timedelta(minutes=10)
 grants=tuple(Grant('customer','owner','owner',kind,obj,action,until,False) for kind,obj,action in (('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write'),('financial_document','doc','export')))
 grants += tuple(Grant('customer','owner','owner','enterprise_finance',op,'execute',until,False) for op in __import__('deploy.mimi_cli.enterprise_service',fromlist=['FINANCE']).FINANCE)
 authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),server.notification_fence)
 bindings.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
 payload={'binding':native,'material':ref,'action':'read','tool':'parse_document','arguments':{'material_ref':ref}}
 r=source.material_authority('begin',{'payload':payload,'credential':signer.issue(event(),'material_read',payload)})
 read=dict(ticket=r['ticket'],binding=native,material=ref,action='read')
 principal={k:native[k] for k in ('owner','chat','profile','task')};principal['host']='fixture-host'
 binding=dict(contract='MM-PROCESS/1',principal=principal,material_ref=ref,operation='parse_document',arguments_sha256=hashlib.sha256(b'synthetic arguments').hexdigest(),attempt_id='attempt',store_epoch='epoch')
 payload=dict(binding=binding,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approval',action='parse_document'))
 issued=source.material_authority('processing_begin',{'binding':binding,'envelope':{'payload':payload,'credential':signer.issue(event('approval','Approve parsing this document'),'processing_issue',payload)}})
 processing=dict(ticket=issued['ticket'],binding=binding,action='release');registry=DocumentRegistry(root/'registry','owner')
 kwargs=dict(document_id='doc',request_key='crash',material=ref,read_query=read,processing_query=processing,registry=registry)
 state=service.reconcile_revision(native['selector'],**kwargs)
 if sys.argv[2]=='recover':
  assert (state['state'],state['revision'],state['attempt'])==('UNKNOWN',saved['revision'],1);assert trace==[]
  bad=dict(processing,ticket='forged')
  try:service.reconcile_revision(native['selector'],**dict(kwargs,processing_query=bad),resume=True);raise AssertionError('forged processing accepted')
  except PermissionError:pass
  service.finance_recovery_resolver=lambda **bound:dict(material=ref,read_query=read,processing_query=processing,registry=registry)
  rpc=CoreClient(root/'host.sock');rpc_args=dict(document_id='doc',revision=saved['revision'],request_key='crash')
  def rpc_call(op):return rpc.call('enterprise_finance',dict(selector=native['selector'],operation=op,args=rpc_args))['payload']
  assert rpc_call('revision_status')==dict(document_id='doc',revision=saved['revision'],request_key='crash',attempt=1,state='UNKNOWN',evidence_digest=None)
  rpc_result=rpc_call('revision_resume');assert rpc_result['state']=='COMPLETE' and rpc_result['attempt']==1
  result=service.reconcile_revision(native['selector'],**kwargs,resume=True);assert result['state']=='COMPLETE' and result['revision']==saved['revision']
  assert rpc_result['evidence_digest']==result['digest'] and rpc_call('revision_status')==rpc_result
  assert service.reconcile_revision(native['selector'],**kwargs,resume=True)==result and trace==['select']
  import threading
  with Path(sys.argv[3]).open('w') as out:json.dump({'pid':os.getpid(),'result':result},out);out.flush();os.fsync(out.fileno())
  threading.Event().wait()
 else:
  result=state;prior=json.loads(Path(sys.argv[3]).read_text())
  assert result==prior['result'] and result['state']=='COMPLETE' and trace==[]
 host=CoreClient(root/'host.sock')
 def call(op,args):return host.call('enterprise_finance',dict(selector=native['selector'],operation=op,args=args))['payload']
 answer=call('answer',dict(question='Revenue?',revision=saved['revision']));assert answer['citations'][0]['text']=='67,535'
 opened=call('original_open',dict(document_id='doc',revision=saved['revision'],citation=dict(page=1,table=1,row=1,column=1)));assert opened['sha256']==ref['sha256']
 export=call('export',dict(revision=saved['revision'],idempotencyKey='export'));download=call('download',dict(export_id=export['export_id']))
 assert hashlib.sha256(base64.b64decode(download['data'])).hexdigest()==download['sha256']
 print(json.dumps(dict(status=state,result=result,selector_calls=len(trace),digest=download['sha256'],root=str(root))))
finally:source.close();server.stop()
"""
        env=dict(os.environ,TMPDIR=str(root),PYTHONDONTWRITEBYTECODE='1')
        with stage_log.open('w') as log:
            child=subprocess.Popen([sys.executable,'-B','-c',stage,str(handoff)],env=env,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+15
                while not handoff.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue(handoff.exists(),stage_log.read_text())
                data=json.loads(handoff.read_text());self.assertEqual(data['pid'],child.pid);self.assertIsNone(child.poll())
                child.kill();self.assertEqual(child.wait(timeout=10),-9)
            finally:
                if child.poll() is None:child.kill();child.wait(timeout=10)
        completed=root/'completed.json'
        with restart_log.open('w') as log:
            worker=subprocess.Popen([sys.executable,'-B','-c',restart,str(handoff),'recover',str(completed)],env=env,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+15
                while not completed.exists() and worker.poll() is None and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue(completed.exists(),restart_log.read_text())
                self.assertEqual(json.loads(completed.read_text())['pid'],worker.pid);self.assertIsNone(worker.poll())
                worker.kill();self.assertEqual(worker.wait(timeout=10),-9)
            finally:
                if worker.poll() is None:worker.kill();worker.wait(timeout=10)
        restarted=subprocess.run([sys.executable,'-B','-c',restart,str(handoff),'verify',str(completed)],env=env,capture_output=True,text=True,timeout=30)
        (root/'verify.log').write_text(restarted.stdout+restarted.stderr)
        self.assertEqual(restarted.returncode,0,restarted.stdout+restarted.stderr)
        self.assertIn('"selector_calls": 0',restarted.stdout)

    def test_staged_old_attempt_cannot_complete_after_newer_revision(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register();calls=[]
        def fail(cells):calls.append('stage');raise ValueError('stage')
        f.service.finance_revision_selector=fail
        original=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='old')
        with self.assertRaises(CoreError):f.call('revise',original)
        old=f.call('revise',original)['revision']
        # Another authorized edit is committed by the existing public Core port.
        f.service.finance_revision_selector=None
        newer=dict(document_id='doc',revision=old,cell=dict(document_id='doc',revision=old,**f.citation),text='77,000',request_key='new')
        current=f.call('revise',newer)['revision'];self.assertNotEqual(current,old)
        f.service.finance_revision_selector=lambda cells:self.fail('old selector must not run')
        kw=dict(document_id='doc',request_key='old',material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        with self.assertRaises(PermissionError):f.service.reconcile_revision(f.native['selector'],resume=True,**kw)
        with f.server.store._lock:
            c=f.server.store.conn
            self.assertEqual(c.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',('customer:doc',)).fetchone()[0],current)
            row=c.execute('SELECT state,attempt,result_json FROM finance_jobs WHERE revision=?',(old,)).fetchone()
            self.assertEqual(tuple(row),('running',1,None))
        self.assertEqual(calls,['stage'])

    def test_recovery_denies_wrong_selector_expiry_revoke_and_eof(self):
        import time
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        from assisthub_core.core_protocol import CoreError
        from core.tests.test_material_authority import event
        f=self.fixture;f.register();f.service.finance_revision_selector=lambda cells:(_ for _ in ()).throw(ValueError('staged'))
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='deny')
        with self.assertRaises(CoreError):f.call('revise',args)
        revision=f.call('revise',args)['revision']
        f.service.finance_revision_selector=lambda cells:self.fail('must not run')
        kw=dict(document_id='doc',request_key='deny',material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        with self.assertRaises(PermissionError):f.service.reconcile_revision('wrong-selector',resume=True,**kw)
        from assisthub_core.core_protocol import CoreSession
        from adapters.secretary_school.turn_auth import TurnSigner
        foreign=CoreSession(f.root/'host.sock').connect();self.addCleanup(foreign.close)
        challenge=foreign.material_authority('challenge',{})
        packet={'challenge':challenge,'materials':[f.ref],'actions':['read']}
        foreign_event=dict(event(),sender='intruder')
        foreign_signer=TurnSigner(f.key,owner='intruder',chat='chat')
        with self.assertRaises(CoreError):foreign.material_authority('issue',{'payload':packet,'credential':foreign_signer.issue(foreign_event,'material_issue',packet)})
        other=dict(f.ref,sha256='0'*64)
        with self.assertRaises(PermissionError):f.service.reconcile_revision(f.native['selector'],resume=True,**dict(kw,material=other))
        expired=datetime.now(timezone.utc)-timedelta(seconds=1);snapshot=f.authority.current()
        old=snapshot.grants
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,expired,g.revoked) for g in old)
        f.authority.replace(AuthoritySnapshot('owner',True,grants))
        with self.assertRaises(PermissionError):f.service.reconcile_revision(f.native['selector'],resume=True,**kw)
        f.authority.replace(AuthoritySnapshot('owner',True,old))
        payload={'ticket':f.processing['ticket'],'binding':f.processing['binding']}
        f.source.material_authority('processing_revoke',{'payload':payload,'credential':f.signer.issue(event('stop-processing','/stop'),'processing_revoke',payload)})
        with self.assertRaises(PermissionError):f.service.reconcile_revision(f.native['selector'],resume=True,**kw)
        f.source.close();deadline=time.monotonic()+3
        while f.native['selector'] in f.server.services.material_authority.grants and time.monotonic()<deadline:time.sleep(.01)
        with self.assertRaises(PermissionError):f.service.reconcile_revision(f.native['selector'],resume=True,**kw)
        with f.server.store._lock:
            row=f.server.store.conn.execute('SELECT state,attempt,result_json FROM finance_jobs WHERE revision=?',(revision,)).fetchone()
            self.assertEqual(tuple(row),('running',1,None))

    def test_new_generation_cannot_resume_original_job(self):
        from assisthub_core.core_protocol import CoreError,CoreSession
        from core.tests.test_material_authority import event
        f=self.fixture;f.register();f.service.finance_revision_selector=lambda cells:(_ for _ in ()).throw(ValueError('staged'))
        args=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='generation')
        with self.assertRaises(CoreError):f.call('revise',args)
        revision=f.call('revise',args)['revision']
        second=CoreSession(f.root/'host.sock').connect();self.addCleanup(second.close)
        challenge=second.material_authority('challenge',{});payload={'challenge':challenge,'materials':[f.ref],'actions':['read']}
        native=second.material_authority('issue',{'payload':payload,'credential':f.signer.issue(event(),'material_issue',payload)})
        f.bindings.register(native,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=f.authority)
        payload={'binding':native,'material':f.ref,'action':'read','tool':'parse_document','arguments':{'material_ref':f.ref}}
        issued=second.material_authority('begin',{'payload':payload,'credential':f.signer.issue(event(),'material_read',payload)})
        read=dict(ticket=issued['ticket'],binding=native,material=f.ref,action='read')
        processing=dict(f.processing['binding']);processing['principal']=dict(processing['principal'],task=native['task'])
        payload=dict(binding=processing,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approval2',action='parse_document'))
        issued=second.material_authority('processing_begin',{'binding':processing,'envelope':{'payload':payload,'credential':f.signer.issue(event('approval2','Approve parsing this document'),'processing_issue',payload)}})
        processing=dict(ticket=issued['ticket'],binding=processing,action='release')
        f.service.finance_revision_selector=lambda cells:self.fail('must not run')
        with self.assertRaises(PermissionError):f.service.reconcile_revision(native['selector'],document_id='doc',request_key='generation',material=f.ref,read_query=read,processing_query=processing,registry=f.registry,resume=True)
        with f.server.store._lock:
            row=f.server.store.conn.execute('SELECT state,attempt,result_json FROM finance_jobs WHERE revision=?',(revision,)).fetchone()
            self.assertEqual(tuple(row),('running',1,None))

    def test_current_missing_and_running_evidence_are_unavailable(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='missing')
        missing=f.call('revise',edit)['revision']
        with self.assertRaises(CoreError) as failure:f.call('answer',dict(question='Revenue?',revision=missing))
        self.assertEqual(failure.exception.code,'SERVICE_UNAVAILABLE')
        with self.assertRaises(CoreError) as direct:f.call('answer',dict(document_id='doc',revision=missing,fact_ids=['f']))
        self.assertEqual(direct.exception.code,'SERVICE_UNAVAILABLE')
        with self.assertRaises(CoreError) as denied:f.call('export',dict(document_id='doc',revision=missing,fact_ids=['f']))
        self.assertEqual(denied.exception.code,'SERVICE_REJECTED')
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        current=f.authority.current();grant=Grant('customer','owner','owner','financial_document','doc','export',datetime.now(timezone.utc)+timedelta(minutes=10),False)
        f.authority.replace(AuthoritySnapshot('owner',True,current.grants+(grant,)))
        with self.assertRaises(CoreError) as unavailable:f.call('export',dict(document_id='doc',revision=missing,fact_ids=['f']))
        self.assertEqual(unavailable.exception.code,'SERVICE_UNAVAILABLE')
        with self.assertRaises(CoreError) as stale:f.call('answer',dict(question='Revenue?',revision='r1'))
        self.assertEqual(stale.exception.code,'BAD_REQUEST')
        with self.assertRaises(CoreError) as invalid:f.call('answer',dict(question='Revenue?',revision='not-a-revision'))
        self.assertEqual(invalid.exception.code,'BAD_REQUEST')

    def test_current_interrupted_evidence_is_unavailable(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register()
        f.service.finance_revision_selector=lambda cells:(_ for _ in ()).throw(ValueError('uncertain'))
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='running')
        with self.assertRaises(CoreError):f.call('revise',edit)
        revision=f.call('revise',edit)['revision']
        with self.assertRaises(CoreError) as failure:f.call('answer',dict(question='Revenue?',revision=revision))
        self.assertEqual(failure.exception.code,'SERVICE_UNAVAILABLE')
        with self.assertRaises(CoreError) as stale:f.call('answer',dict(question='Revenue?',revision='r1'))
        self.assertEqual(stale.exception.code,'BAD_REQUEST')

    def test_commit_before_reconcile_return_lost_response(self):
        import json, os, subprocess, sys, tempfile, time
        from pathlib import Path
        root=Path(tempfile.mkdtemp(prefix='crash-',dir=tempfile.gettempdir()))
        handoff=root/'handoff.json';stage_log=root/'stage.log';restart_log=root/'restart.log'
        stage=r"""
import json,os,sys,threading
from pathlib import Path
from core.tests.test_enterprise_original_material import ActualOriginalMaterialTests
from core.tests.test_enterprise_finance_revision_processing import _publish_marker
f=ActualOriginalMaterialTests('test_actual_signed_source_registration_open_range_and_release');f.setUp();f.register()
def stop_after_stage(cells):
    path=Path(sys.argv[1]);data={'pid':os.getpid(),'root':str(f.root),'ref':f.ref,'revision':cells[0]['revision']}
    _publish_marker(path,data)
    threading.Event().wait()
f.service.finance_revision_selector=stop_after_stage
f.call('revise',dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='crash'))
"""
        restart=r"""
import base64,hashlib,json,os,sys
from pathlib import Path
from datetime import datetime,timedelta,timezone
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from adapters.multimodal.ui26_materials import DocumentRegistry
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreSession,CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from deploy.mimi_cli.enterprise_service import EnterpriseService
from core.tests.test_material_authority import event
from core.tests.test_enterprise_finance_revision_processing import _publish_marker
saved=json.loads(Path(sys.argv[1]).read_text());root=Path(saved['root']);ref=saved['ref'];key=b'x'*32
server=CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings(); trace=[]
def select(cells):
 trace.append('select');return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
service=EnterpriseService(server.store,bindings.session_context,finance_key=lambda c,d:c+':'+d,
 finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f']),finance_answerer=lambda q,e:'synthetic',finance_revision_selector=select).bind(server.services)
server.start();source=CoreSession(root/'host.sock').connect();signer=TurnSigner(key,owner='owner',chat='chat')
try:
 challenge=source.material_authority('challenge',{});payload={'challenge':challenge,'materials':[ref],'actions':['read']}
 native=source.material_authority('issue',{'payload':payload,'credential':signer.issue(event(),'material_issue',payload)})
 until=datetime.now(timezone.utc)+timedelta(minutes=10)
 grants=tuple(Grant('customer','owner','owner',kind,obj,action,until,False) for kind,obj,action in (('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write'),('financial_document','doc','export')))
 grants += tuple(Grant('customer','owner','owner','enterprise_finance',op,'execute',until,False) for op in __import__('deploy.mimi_cli.enterprise_service',fromlist=['FINANCE']).FINANCE)
 authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),server.notification_fence)
 bindings.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
 payload={'binding':native,'material':ref,'action':'read','tool':'parse_document','arguments':{'material_ref':ref}}
 r=source.material_authority('begin',{'payload':payload,'credential':signer.issue(event(),'material_read',payload)})
 read=dict(ticket=r['ticket'],binding=native,material=ref,action='read')
 principal={k:native[k] for k in ('owner','chat','profile','task')};principal['host']='fixture-host'
 binding=dict(contract='MM-PROCESS/1',principal=principal,material_ref=ref,operation='parse_document',arguments_sha256=hashlib.sha256(b'synthetic arguments').hexdigest(),attempt_id='attempt',store_epoch='epoch')
 payload=dict(binding=binding,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approval',action='parse_document'))
 issued=source.material_authority('processing_begin',{'binding':binding,'envelope':{'payload':payload,'credential':signer.issue(event('approval','Approve parsing this document'),'processing_issue',payload)}})
 processing=dict(ticket=issued['ticket'],binding=binding,action='release');registry=DocumentRegistry(root/'registry','owner')
 kwargs=dict(document_id='doc',request_key='crash',material=ref,read_query=read,processing_query=processing,registry=registry)
 state=service.reconcile_revision(native['selector'],**kwargs)
 if sys.argv[2]=='recover':
  assert (state['state'],state['revision'],state['attempt'])==('UNKNOWN',saved['revision'],1);assert trace==[]
  bad=dict(processing,ticket='forged')
  try:service.reconcile_revision(native['selector'],**dict(kwargs,processing_query=bad),resume=True);raise AssertionError('forged processing accepted')
  except PermissionError:pass
  import threading
  from contextlib import contextmanager
  import deploy.mimi_cli.enterprise_service as service_module
  from assisthub_core.enterprise_finance.repository import SQLiteRepository
  from assisthub_core.enterprise_finance.answers import evidence_digest
  real_transaction=service_module._transaction
  @contextmanager
  def pause_after_commit(store):
   with real_transaction(store) as conn:
    yield conn
   assert trace==['select']
   job_key=service._revision_job_key(bindings._entries[native['selector']][2],'doc',saved['revision'],ref)
   evidence=SQLiteRepository(store).read_completed_evidence('customer:doc',saved['revision'],job_key)
   digest=evidence_digest(evidence)
   _publish_marker(Path(sys.argv[3]),{'pid':os.getpid(),'digest':digest,'revision':saved['revision']})
   threading.Event().wait()
  service_module._transaction=pause_after_commit
  result=service.reconcile_revision(native['selector'],**kwargs,resume=True)
  Path(sys.argv[3]+'.caller').write_text('caller-received-result')
 else:
  result=state;prior=json.loads(Path(sys.argv[3]).read_text())
  assert result['digest']==prior['digest'] and result['revision']==prior['revision'] and result['state']=='COMPLETE' and trace==[]
 host=CoreClient(root/'host.sock')
 def call(op,args):return host.call('enterprise_finance',dict(selector=native['selector'],operation=op,args=args))['payload']
 answer=call('answer',dict(question='Revenue?',revision=saved['revision']));assert answer['citations'][0]['text']=='67,535'
 opened=call('original_open',dict(document_id='doc',revision=saved['revision'],citation=dict(page=1,table=1,row=1,column=1)));assert opened['sha256']==ref['sha256']
 export=call('export',dict(revision=saved['revision'],idempotencyKey='export'));download=call('download',dict(export_id=export['export_id']))
 assert hashlib.sha256(base64.b64decode(download['data'])).hexdigest()==download['sha256']
 print(json.dumps(dict(status=state,result=result,selector_calls=len(trace),digest=download['sha256'],root=str(root))))
finally:source.close();server.stop()
"""
        env=dict(os.environ,TMPDIR=str(root),PYTHONDONTWRITEBYTECODE='1')
        with stage_log.open('w') as log:
            child=subprocess.Popen([sys.executable,'-B','-c',stage,str(handoff)],env=env,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+15
                while not handoff.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue(handoff.exists(),stage_log.read_text())
                data=json.loads(handoff.read_text());self.assertEqual(data['pid'],child.pid);self.assertIsNone(child.poll())
                child.kill();self.assertEqual(child.wait(timeout=10),-9)
            finally:
                if child.poll() is None:child.kill();child.wait(timeout=10)
        completed=root/'completed.json'
        with restart_log.open('w') as log:
            worker=subprocess.Popen([sys.executable,'-B','-c',restart,str(handoff),'recover',str(completed)],env=env,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+15
                while not completed.exists() and worker.poll() is None and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue(completed.exists(),restart_log.read_text())
                self.assertEqual(json.loads(completed.read_text())['pid'],worker.pid);self.assertIsNone(worker.poll())
                completion=json.loads(completed.read_text())
                self.assertEqual(completion['revision'],data['revision'])
                self.assertRegex(completion['digest'],r'^[0-9a-f]{64}$')
                self.assertFalse(Path(str(completed)+'.caller').exists())
                worker.kill();self.assertEqual(worker.wait(timeout=10),-9)
            finally:
                if worker.poll() is None:worker.kill();worker.wait(timeout=10)
        restarted=subprocess.run([sys.executable,'-B','-c',restart,str(handoff),'verify',str(completed)],env=env,capture_output=True,text=True,timeout=30)
        (root/'verify.log').write_text(restarted.stdout+restarted.stderr)
        self.assertEqual(restarted.returncode,0,restarted.stdout+restarted.stderr)
        self.assertIn('"selector_calls": 0',restarted.stdout)


    def test_ambiguous_completed_evidence_remains_bad_request(self):
        from assisthub_core.core_protocol import CoreError
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing,complete_sourced_processing
        f=self.fixture;repo=SQLiteRepository(f.server.store);cells=repo.read_revision('customer:doc','r1')
        job=begin_processing(repo,'duplicate-fixture','customer:doc','r1')
        complete_sourced_processing(repo,'duplicate-fixture',job['attempt'],'customer:doc','r1',[
            dict(id='f',payload=dict(value='42',currency='USD',unit='one',period='2025'),sources=[cells[0]])])
        with self.assertRaises(CoreError) as ambiguous:f.call('answer',dict(question='Revenue?',revision='r1'))
        self.assertEqual(ambiguous.exception.code,'BAD_REQUEST')

    def test_owner_recovery_operations_use_actual_held_source(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register();calls=[];resolver_calls=[]
        def fail(cells):calls.append('stage');raise ValueError('uncertain')
        f.service.finance_revision_selector=fail
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='owner')
        with self.assertRaises(CoreError):f.call('revise',edit)
        revision=f.call('revise',edit)['revision']
        def select(cells):
            calls.append('resume');return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        f.service.finance_revision_selector=select
        initial_args=dict(document_id='doc',revision=revision,request_key='owner')
        with self.assertRaises(CoreError) as absent:f.call('revision_status',initial_args)
        self.assertEqual(absent.exception.code,'SERVICE_UNAVAILABLE')
        def resolver(**kw):
            resolver_calls.append(kw)
            return dict(material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        f.service.finance_recovery_resolver=resolver
        args=dict(document_id='doc',revision=revision,request_key='owner')
        tables=('finance_documents','finance_revisions','finance_jobs','finance_attempts','finance_edit_receipts','finance_answer_bindings','finance_export_receipts')
        def state():
            with f.server.store._lock:
                return {table:sorted(repr(tuple(row)) for row in f.server.store.conn.execute('SELECT * FROM '+table)) for table in tables}
        before_status=state()
        status=f.call('revision_status',args)
        self.assertEqual(state(),before_status)
        self.assertEqual(status,dict(document_id='doc',revision=revision,request_key='owner',attempt=1,state='UNKNOWN',evidence_digest=None))
        self.assertEqual(calls,['stage'])
        bad_processing=dict(f.processing,ticket='forged')
        f.service.finance_recovery_resolver=lambda **kw:dict(material=f.ref,read_query=f.read,processing_query=bad_processing,registry=f.registry)
        with self.assertRaises(CoreError) as denied:f.call('revision_resume',args)
        self.assertEqual(denied.exception.code,'SERVICE_REJECTED');self.assertEqual(calls,['stage'])
        f.service.finance_recovery_resolver=resolver
        completed=f.call('revision_resume',args)
        self.assertEqual(completed['state'],'COMPLETE');self.assertEqual(len(completed['evidence_digest']),64)
        self.assertEqual(f.call('revision_status',args),completed)
        self.assertEqual(f.call('revision_resume',args),completed)
        self.assertEqual(calls,['stage','resume'])
        before=len(resolver_calls)
        for invalid in (dict(args,revision='r1'),dict(args,request_key='other'),dict(args,extra='x'),dict(args,revision=True)):
            with self.assertRaises(CoreError) as caught:f.call('revision_status',invalid)
            self.assertEqual(caught.exception.code,'BAD_REQUEST')
        self.assertEqual(len(resolver_calls),before)

    def test_recovery_availability_auth_validation_and_concurrent_resume(self):
        import threading,time
        from concurrent.futures import ThreadPoolExecutor
        from datetime import datetime,timedelta,timezone
        from assisthub_core.core_protocol import CoreError
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
        f=self.fixture;f.register();calls=[];resolves=[]
        self.assertNotIn('revision_status',f.host.enterprise_access(f.native['selector'])['operations'])
        f.service.finance_revision_selector=lambda cells:(_ for _ in ()).throw(ValueError('uncertain'))
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='race')
        with self.assertRaises(CoreError):f.call('revise',edit)
        revision=f.call('revise',edit)['revision'];args=dict(document_id='doc',revision=revision,request_key='race')
        def select(cells):
            calls.append('run');time.sleep(.1)
            return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        f.service.finance_revision_selector=select
        def resolver(**kw):
            resolves.append(kw);return dict(material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        f.service.finance_recovery_resolver=resolver
        ops=f.host.enterprise_access(f.native['selector'])['operations']
        self.assertEqual((ops['revision_status'],ops['revision_resume']),('available','available'))
        for bad in (dict(args,document_id=' '+args['document_id']),dict(args,request_key='x'*257),dict(args,revision='r1'),dict(args,request_key='other'),dict(args,material=f.ref),dict(args,revision=False)):
            with self.assertRaises(CoreError) as e:f.call('revision_status',bad)
            self.assertEqual(e.exception.code,'BAD_REQUEST')
        self.assertEqual(resolves,[])
        f.service.finance_recovery_resolver=lambda **kw:None
        with self.assertRaises(CoreError) as e:f.call('revision_status',args)
        self.assertEqual(e.exception.code,'SERVICE_UNAVAILABLE')
        f.service.finance_recovery_resolver=resolver
        snapshot=f.authority.current();f.authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in snapshot.grants if g.action!='write')))
        status=f.call('revision_status',args);self.assertEqual(status['state'],'UNKNOWN')
        before=len(resolves)
        with self.assertRaises(CoreError) as e:f.call('revision_resume',args)
        self.assertEqual(e.exception.code,'SERVICE_REJECTED');self.assertEqual(len(resolves),before)
        f.authority.replace(snapshot)
        gate=threading.Barrier(2)
        def resume(_):gate.wait();return f.call('revision_resume',args)
        with ThreadPoolExecutor(max_workers=2) as pool:both=list(pool.map(resume,range(2)))
        self.assertEqual(both[0],both[1]);self.assertEqual(both[0]['state'],'COMPLETE');self.assertEqual(calls,['run'])
        with f.server.store._lock:
            rows=f.server.store.conn.execute('SELECT attempt,state FROM finance_jobs WHERE revision=?',(revision,)).fetchall()
        self.assertEqual([tuple(r) for r in rows],[(1,'complete')])
        f.authority.replace(AuthoritySnapshot('owner',False,()))
        before=len(resolves)
        with self.assertRaises(CoreError) as e:f.call('revision_status',args)
        self.assertEqual(e.exception.code,'SERVICE_REJECTED');self.assertEqual(len(resolves),before)

    def test_recovery_resolver_authority_change_and_resume_lifecycle_fail_closed(self):
        from assisthub_core.core_protocol import CoreError
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
        f=self.fixture;f.register();runs=[]
        f.service.finance_revision_selector=lambda cells:(_ for _ in ()).throw(ValueError('uncertain'))
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='guard')
        with self.assertRaises(CoreError):f.call('revise',edit)
        revision=f.call('revise',edit)['revision'];args=dict(document_id='doc',revision=revision,request_key='guard')
        snapshot=f.authority.current();cap=dict(material=f.ref,read_query=f.read,processing_query=f.processing,registry=f.registry)
        def revoke(**kw):
            f.authority.replace(AuthoritySnapshot('owner',False,()));return cap
        f.service.finance_recovery_resolver=revoke
        with self.assertRaises(CoreError) as e:f.call('revision_status',args)
        self.assertEqual(e.exception.code,'SERVICE_REJECTED')
        f.authority.replace(snapshot);flag={'paused':False}
        f.service.finance_recovery_resolver=lambda **kw:cap
        f.service.lifecycle_status=lambda domain,op:'paused' if op=='revision_resume' and flag['paused'] else None
        def select(cells):
            runs.append('one');flag['paused']=True
            return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        f.service.finance_revision_selector=select
        with self.assertRaises(CoreError) as e:f.call('revision_resume',args)
        self.assertEqual(e.exception.code,'SERVICE_UNAVAILABLE');self.assertEqual(runs,['one'])
        with f.server.store._lock:
            row=f.server.store.conn.execute('SELECT state,attempt,result_json FROM finance_jobs WHERE revision=?',(revision,)).fetchone()
        self.assertEqual(tuple(row),('running',1,None))
        flag['paused']=False
        self.assertEqual(f.call('revision_status',args)['state'],'UNKNOWN')

    def test_recovery_missing_storage_is_unavailable_on_actual_core(self):
        import re
        from datetime import datetime,timedelta,timezone
        from unittest.mock import patch
        from assisthub_core import store
        from assisthub_core.core_protocol import CoreClient,CoreError,EnterpriseWatchClient
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        from core.tests.test_d03_enterprise_watch import EnterpriseWatchTests
        original=store._split_sql_statements
        for missing in ('finance_edit_receipts','finance_jobs','finance_attempts'):
            with self.subTest(missing=missing):
                # Create a separate synthetic Store with one migration statement
                # omitted before initial creation; never modify an existing schema.
                def initial_fixture(sql):
                    return [stmt for stmt in original(sql) if not re.search(r'\bCREATE\s+TABLE\s+'+re.escape(missing)+r'\b',stmt,re.I)]
                f=EnterpriseWatchTests('test_generation_from_held_source')
                with patch.object(store,'_split_sql_statements',side_effect=initial_fixture):f.setUp()
                try:
                    snap=f.authority.current();deadline=datetime.now(timezone.utc)+timedelta(minutes=10)
                    extras=tuple(Grant('customer','owner','owner','financial_document','doc',action,deadline,False) for action in ('read','write'))
                    extras += tuple(Grant('customer','owner','owner','enterprise_finance',op,'execute',deadline,False) for op in ('revision_status','revision_resume'))
                    f.authority.replace(AuthoritySnapshot('owner',True,snap.grants+extras))
                    called=[];f.service.finance_key=lambda c,d:c+':'+d
                    f.service.finance_revision_selector=lambda cells:called.append('producer')
                    f.service.finance_recovery_resolver=lambda **kw:called.append('resolver')
                    with f.server.store._lock:
                        conn=f.server.store.conn;actual={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        self.assertNotIn(missing,actual)
                        names=sorted(n for n in actual if n.startswith('finance_'))
                        before={n:sorted(repr(tuple(r)) for r in conn.execute('SELECT * FROM '+n)) for n in names}
                    watch=EnterpriseWatchClient(f.root/'host.sock',f.native['selector'],timeout=3)
                    try:
                        operations=watch.next_frame()['context']['operations']
                        self.assertEqual((operations['revision_status'],operations['revision_resume']),('unconfigured','unconfigured'))
                    finally:watch.close()
                    f.service.lifecycle_status=lambda domain,op:'paused' if op in ('revision_status','revision_resume') else None
                    paused=CoreClient(f.root/'host.sock').enterprise_access(f.native['selector'])['operations']
                    self.assertEqual((paused['revision_status'],paused['revision_resume']),('unconfigured','unconfigured'))
                    f.service.lifecycle_status=None
                    host=CoreClient(f.root/'host.sock');args=dict(document_id='doc',revision='r1',request_key='key')
                    for op in ('revision_status','revision_resume'):
                        with self.assertRaises(CoreError) as err:host.call('enterprise_finance',dict(selector=f.native['selector'],operation=op,args=args))
                        self.assertEqual(err.exception.code,'SERVICE_UNAVAILABLE');self.assertNotIn(str(f.root),str(err.exception))
                    with f.server.store._lock:
                        after={n:sorted(repr(tuple(r)) for r in conn.execute('SELECT * FROM '+n)) for n in names}
                    self.assertEqual(before,after);self.assertEqual(called,[])
                    f.service.finance_recovery_resolver=None
                    self.assertNotIn('revision_status',host.enterprise_access(f.native['selector'])['operations'])
                finally:f.doCleanups()

    def test_recovery_resolver_denial_is_distinct_from_unavailable(self):
        from assisthub_core.core_protocol import CoreError
        f=self.fixture;f.register();calls=[]
        def stage(cells):calls.append('producer');raise ValueError('controlled interruption')
        f.service.finance_revision_selector=stage
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**f.citation),text='67,535',request_key='denial')
        with self.assertRaises(CoreError):f.call('revise',edit)
        revision=f.call('revise',edit)['revision'];args=dict(document_id='doc',revision=revision,request_key='denial')
        tables=('finance_documents','finance_revisions','finance_jobs','finance_attempts','finance_edit_receipts','finance_answer_bindings','finance_export_receipts')
        def state():
            with f.server.store._lock:return {t:sorted(repr(tuple(r)) for r in f.server.store.conn.execute('SELECT * FROM '+t)) for t in tables}
        before=state()
        def denied(**kw):raise PermissionError('/private/synthetic-path synthetic-capability')
        def broken(**kw):raise RuntimeError('/private/synthetic-path synthetic-capability')
        for resolver,code in ((denied,'SERVICE_REJECTED'),(broken,'SERVICE_UNAVAILABLE'),(lambda **kw:None,'SERVICE_UNAVAILABLE'),(lambda **kw:{},'SERVICE_UNAVAILABLE')):
            for op in ('revision_status','revision_resume'):
                with self.subTest(code=code,resolver=resolver,op=op):
                    f.service.finance_recovery_resolver=resolver
                    with self.assertRaises(CoreError) as err:f.call(op,args)
                    self.assertEqual(err.exception.code,code)
                    for secret in ('/private/synthetic-path','synthetic-capability',f.native['selector'],f.read['ticket'],f.processing['ticket']):self.assertNotIn(secret,str(err.exception))
                    self.assertEqual(state(),before);self.assertEqual(calls,['producer'])
