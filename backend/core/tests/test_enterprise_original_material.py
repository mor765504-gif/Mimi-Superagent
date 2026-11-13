"""Original PDF host operations use actual native Core authority."""
import unittest
from assisthub_core.core_protocol import CoreClient, CoreError


class OriginalMaterialTests(unittest.TestCase):
    def setUp(self):
        from core.tests.test_d03_enterprise_watch import EnterpriseWatchTests
        self.fixture = EnterpriseWatchTests('test_generation_from_held_source')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_unconfigured_original_never_opens(self):
        f=self.fixture
        from assisthub_core.enterprise_auth.grants import Grant,AuthoritySnapshot
        from datetime import datetime,timedelta,timezone
        snapshot=f.authority.current()
        f.authority.replace(AuthoritySnapshot(snapshot.principal,True,snapshot.grants+(Grant('customer','owner','owner','enterprise_finance','original_open','execute',datetime.now(timezone.utc)+timedelta(minutes=5),False),)))
        host=CoreClient(f.root/'host.sock')
        context=host.enterprise_access(f.native['selector'])
        self.assertEqual(context['operations']['original_open'],'unconfigured')
        with self.assertRaises(CoreError) as denied:
            host.call('enterprise_finance',{'selector':f.native['selector'],'operation':'original_open',
                'args':{'document_id':'doc','revision':'r1','citation':{'page':1,'table':1,'row':1,'column':1}}})
        self.assertEqual(denied.exception.code,'SERVICE_UNAVAILABLE')

    def test_watch_decoder_allows_legacy_and_rejects_unknown_operation(self):
        import json,socket,threading
        from assisthub_core.core_protocol import CoreUnavailable,EnterpriseWatchClient
        f=self.fixture
        context=CoreClient(f.root/'host.sock').enterprise_access(f.native['selector'])
        for unknown in (False,True):
            with self.subTest(unknown=unknown):
                path=f.root/('legacy-watch-'+str(unknown))
                listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(path));listener.listen(1)
                value=dict(context);value['operations']=dict(context['operations'])
                for name in ('original_open','original_read','original_release'):value['operations'].pop(name)
                if unknown:value['operations']['unexpected']='available'
                def serve():
                    conn,_=listener.accept()
                    with conn:
                        request=json.loads(conn.recv(65536))
                        frame={'version':'enterprise-watch/1','type':'snapshot','stream_epoch':'fixture',
                               'sequence':0,'context':value}
                        conn.sendall((json.dumps({'v':'1','id':request['id'],'ok':True,'result':frame,'error':None})+'\n').encode())
                    listener.close()
                thread=threading.Thread(target=serve);thread.start()
                client=EnterpriseWatchClient(path,'selector',timeout=3)
                try:
                    if unknown:
                        with self.assertRaises(CoreUnavailable):client.next_frame()
                    else:self.assertEqual(client.next_frame()['context']['generation'],1)
                finally:client.close();thread.join(3)


class ActualOriginalMaterialTests(unittest.TestCase):
    def setUp(self):
        import tempfile,hashlib,io
        from pathlib import Path
        from datetime import datetime,timedelta,timezone
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.ui26_materials import DocumentRegistry
        from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreSession
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
        from core.tests.test_material_authority import event
        from deploy.mimi_cli.enterprise_service import EnterpriseService
        self.tmp=tempfile.TemporaryDirectory(prefix='original106-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve(); self.key=b'x'*32
        from pypdf import PdfReader, PdfWriter
        generated=io.BytesIO();writer=PdfWriter();writer.add_blank_page(width=72,height=72);writer.write(generated)
        self.pdf=generated.getvalue()
        self.assertEqual(len(PdfReader(io.BytesIO(self.pdf)).pages),1)
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'core.sock',
            host_socket_path=self.root/'host.sock',service_scopes={},
            material_turn_verifier=TurnVerifier(self.key,owner='owner',chat='chat'))
        self.bindings=self.server.install_native_enterprise_bindings()
        self.service=EnterpriseService(self.server.store,self.bindings.session_context,
            finance_key=lambda c,d:c+':'+d,finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f']),
            finance_answerer=lambda q,e:'synthetic answer').bind(self.server.services)
        self.server.start();self.addCleanup(self.server.stop)
        stage=self.root/'staging';stage.mkdir(mode=0o700);(stage/'one.pdf').write_bytes(self.pdf)
        adopted=self.server.store.adopt_original(stage,staged_name='one.pdf',declared_mime='application/pdf',
            original_name='one.pdf',source_ref={'surface':'school-lark','event_id':'request-1'})
        self.assertEqual(adopted['sha256'],hashlib.sha256(self.pdf).hexdigest())
        self.ref=dict(source_ref={'surface':'school-lark','event_id':'request-1'},revision='request-1',
            sha256=adopted['sha256'],mime='application/pdf',original_name='one.pdf',blob_ref=adopted['blob_ref'],
            fetched_at='2026-10-09T00:00:00Z',locators=[],kind='original')
        registry_root=self.root/'registry';registry_root.mkdir(mode=0o700)
        self.registry=DocumentRegistry(registry_root,'owner')
        self.registry.register(MaterialRef.from_dict(self.ref),self.pdf,category='document')
        self.signer=TurnSigner(self.key,owner='owner',chat='chat')
        self.source=CoreSession(self.root/'host.sock').connect();self.addCleanup(self.source.close)
        challenge=self.source.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[self.ref],'actions':['read']}
        self.native=self.source.material_authority('issue',{'payload':payload,'credential':self.signer.issue(event(),'material_issue',payload)})
        deadline=datetime.now(timezone.utc)+timedelta(minutes=20)
        grants=tuple(Grant('customer','owner','owner',kind,obj,action,deadline,False) for kind,obj,action in (
            ('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write')))
        from deploy.mimi_cli.enterprise_service import FINANCE
        grants += tuple(Grant('customer','owner','owner','enterprise_finance',op,'execute',deadline,False) for op in FINANCE)
        self.authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),self.server.notification_fence)
        self.bindings.register(self.native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=self.authority)
        payload={'binding':self.native,'material':self.ref,'action':'read','tool':'parse_document',
                 'arguments':{'material_ref':self.ref}}
        read=self.source.material_authority('begin',{'payload':payload,'credential':self.signer.issue(event(),'material_read',payload)})
        self.read=dict(ticket=read['ticket'],binding=self.native,material=self.ref,action='read')
        principal={k:self.native[k] for k in ('owner','chat','profile','task')};principal['host']='fixture-host'
        processing=dict(contract='MM-PROCESS/1',principal=principal,material_ref=self.ref,operation='parse_document',
            arguments_sha256=hashlib.sha256(b'synthetic arguments').hexdigest(),attempt_id='attempt',store_epoch='epoch')
        approve=event('approval','Approve parsing this document')
        payload=dict(binding=processing,allowed_actions=['release'],
                     consent=dict(kind='explicit_processing_approval',event_id='approval',action='parse_document'))
        issued=self.source.material_authority('processing_begin',{'binding':processing,'envelope':
            {'payload':payload,'credential':self.signer.issue(approve,'processing_issue',payload)}})
        self.processing=dict(ticket=issued['ticket'],binding=processing,action='release')
        self.host=CoreClient(self.root/'host.sock')
        self.citation=dict(page=1,table=1,row=1,column=1)
        cell=dict(document_id='doc',revision='r1',**self.citation,text='42',verification_status='unverified')
        self.call('revise',dict(document_id='doc',expected=None,revision='r1',cells=[cell]))
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing,complete_sourced_processing
        repo=SQLiteRepository(self.server.store)
        job=begin_processing(repo,'job','customer:doc','r1')
        complete_sourced_processing(repo,'job',job['attempt'],'customer:doc','r1',[
            dict(id='f',payload=dict(value='42',currency='USD',unit='one',period='2025'),
                 sources=[dict(cell,document_id='customer:doc')])])
        self.call('answer',dict(question='Revenue?',revision='r1'))

    def call(self,operation,args,selector=None):
        return self.host.call('enterprise_finance',dict(selector=selector or self.native['selector'],operation=operation,args=args))['payload']

    def register(self):
        self.service.register_original(self.native['selector'],document_id='doc',revision='r1',citation=self.citation,
            material=self.ref,read_query=self.read,processing_query=self.processing,registry=self.registry)

    def test_actual_signed_source_registration_open_range_and_release(self):
        import base64,hashlib
        self.register()
        operations=self.host.enterprise_access(self.native['selector'])['operations']
        self.assertEqual([operations[name] for name in ('original_open','original_read','original_release')],['available']*3)
        item=self.call('original_open',dict(document_id='doc',revision='r1',citation=self.citation))
        self.assertEqual(item['locator'],{'kind':'page','page':1})
        self.assertEqual((item['size'],item['sha256']),(len(self.pdf),hashlib.sha256(self.pdf).hexdigest()))
        first=self.call('original_read',dict(handle=item['handle'],offset=0,length=9))
        rest=self.call('original_read',dict(handle=item['handle'],offset=9,length=262144))
        self.assertEqual(base64.b64decode(first['data_base64'])+base64.b64decode(rest['data_base64']),self.pdf)
        self.assertFalse(first['eof']);self.assertTrue(rest['eof'])
        self.assertEqual(self.call('original_release',{'handle':item['handle']}),{'released':True})
        self.assertEqual(self.source.material_authority('check',self.read),{'allowed':True})
        self.assertEqual(self.source.material_authority('processing_release',self.processing),{'allowed':True})
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def open(self):
        return self.call('original_open',dict(document_id='doc',revision='r1',citation=self.citation))

    def test_forged_registration_and_requests_fail_closed(self):
        from copy import deepcopy
        forged=deepcopy(self.processing);forged['ticket']='forged'
        with self.assertRaises(PermissionError):
            self.service.register_original(self.native['selector'],document_id='doc',revision='r1',citation=self.citation,
                material=self.ref,read_query=self.read,processing_query=forged,registry=self.registry)
        self.register()
        for args in (dict(document_id='doc',revision='other',citation=self.citation),
                     dict(document_id='doc',revision='r1',citation=dict(self.citation,page=2)),
                     dict(document_id='doc',revision='r1',citation=self.citation,path='/etc/passwd')):
            with self.assertRaises(CoreError): self.call('original_open',args)
        item=self.open()
        for args in (dict(handle=item['handle'],offset=-1,length=1),dict(handle=item['handle'],offset=0,length=262145),
                     dict(handle=item['handle'],offset=True,length=1),dict(handle='forged',offset=0,length=1)):
            with self.assertRaises(CoreError):self.call('original_read',args)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1),selector='other')
        self.assertEqual(self.call('original_release',{'handle':item['handle']}),{'released':True})

    def test_other_current_source_processing_ticket_is_not_accepted(self):
        from assisthub_core.core_protocol import CoreSession
        from core.tests.test_material_authority import event
        source=CoreSession(self.root/'host.sock').connect();self.addCleanup(source.close)
        challenge=source.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[self.ref],'actions':['read']}
        other=source.material_authority('issue',{'payload':payload,'credential':self.signer.issue(event(),'material_issue',payload)})
        binding=dict(self.processing['binding'])
        binding['principal']=dict(binding['principal'],task=other['task'])
        approval=event('other-approval','Approve parsing this document')
        payload=dict(binding=binding,allowed_actions=['release'],
                     consent=dict(kind='explicit_processing_approval',event_id='other-approval',action='parse_document'))
        issued=source.material_authority('processing_begin',{'binding':binding,'envelope':
            {'payload':payload,'credential':self.signer.issue(approval,'processing_issue',payload)}})
        with self.assertRaises(PermissionError):
            self.service.register_original(self.native['selector'],document_id='doc',revision='r1',citation=self.citation,
                material=self.ref,read_query=self.read,
                processing_query=dict(ticket=issued['ticket'],binding=binding,action='release'),registry=self.registry)

    def test_real_processing_revoke_closes_owned_handle(self):
        from core.tests.test_material_authority import event
        self.register();item=self.open()
        payload={'ticket':self.processing['ticket'],'binding':self.processing['binding']}
        stop=event('stop-processing','/stop')
        self.source.material_authority('processing_revoke',{'payload':payload,
            'credential':self.signer.issue(stop,'processing_revoke',payload)})
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def test_real_authority_revoke_and_source_eof_close_handles(self):
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
        self.register();item=self.open()
        self.authority.replace(AuthoritySnapshot('owner',False,()))
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def test_source_eof_closes_handles(self):
        import time
        self.register();item=self.open();self.source.close()
        deadline=time.monotonic()+3
        while item['handle'] in self.service._original_handles and time.monotonic()<deadline:time.sleep(.01)
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def test_changed_file_and_current_revision_deny(self):
        from adapters.capability_contracts import MaterialRef
        self.register();item=self.open()
        self.registry.resolve(MaterialRef.from_dict(self.ref)).write_bytes(b'%PDF-1.4\nchanged')
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))
        self.assertNotIn(item['handle'],self.service._original_handles)

    def test_registry_symlink_is_never_followed(self):
        from adapters.capability_contracts import MaterialRef
        self.register()
        path=self.registry.resolve(MaterialRef.from_dict(self.ref))
        path.rename(self.root/'saved-original')
        outside=self.root/'other.pdf';outside.write_bytes(self.pdf)
        path.symlink_to(outside)
        with self.assertRaises(CoreError):self.open()
        self.assertFalse(self.service._original_handles)

    def test_revision_change_invalidates_prior_evidence(self):
        self.register();item=self.open()
        cell=dict(document_id='doc',revision='r2',**self.citation,text='43',verification_status='unverified')
        self.call('revise',dict(document_id='doc',expected='r1',revision='r2',cells=[cell]))
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))
        self.assertNotIn(item['handle'],self.service._original_handles)

    def test_bounded_handles_close_on_source_stop(self):
        from core.tests.test_material_authority import event
        self.register()
        handles=[self.open()['handle'] for _ in range(128)]
        self.assertEqual(len(set(handles)),128)
        with self.assertRaises(CoreError):self.open()
        stop=event('stop-source','/stop');payload={'binding':self.native}
        self.source.material_authority('revoke',{'payload':payload,'credential':self.signer.issue(stop,'material_revoke',payload)})
        self.assertFalse(self.service._original_handles)

    def test_processing_expiry_closes_handle_without_request(self):
        import time
        from adapters.secretary_school.turn_auth import TurnSigner
        from core.tests.test_material_authority import event
        binding=self.processing['binding']
        approve=event('short-approval','Approve parsing this document')
        payload=dict(binding=binding,allowed_actions=['release'],
            consent=dict(kind='explicit_processing_approval',event_id='short-approval',action='parse_document'))
        signer=TurnSigner(self.key,owner='owner',chat='chat',clock=lambda:time.time()-295)
        issued=self.source.material_authority('processing_begin',{'binding':binding,'envelope':
            {'payload':payload,'credential':signer.issue(approve,'processing_issue',payload)}})
        self.processing=dict(ticket=issued['ticket'],binding=binding,action='release')
        self.register();item=self.open()
        deadline=time.monotonic()+8
        while item['handle'] in self.service._original_handles and time.monotonic()<deadline:time.sleep(.02)
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def test_real_generation_replacement_closes_old_handle(self):
        from assisthub_core.core_protocol import CoreSession
        from core.tests.test_material_authority import event
        self.register();item=self.open()
        source=CoreSession(self.root/'host.sock').connect();self.addCleanup(source.close)
        ref=dict(self.ref,source_ref={'surface':'school-lark','event_id':'new-event'},revision='new-event')
        challenge=source.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[ref],'actions':['read']}
        new=source.material_authority('issue',{'payload':payload,
            'credential':self.signer.issue(event('new-event'),'material_issue',payload)})
        self.bindings.register(new,customer='customer',principal='owner',session='session',generation=2,
                               role='owner',authority=self.authority)
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1),selector=new['selector'])

    def test_real_wrong_principal_and_customer_cannot_use_old_handle(self):
        from datetime import datetime,timedelta,timezone
        from assisthub_core.core_protocol import CoreSession
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
        from core.tests.test_material_authority import event
        self.register();item=self.open()
        source=CoreSession(self.root/'host.sock').connect();self.addCleanup(source.close)
        ref=dict(self.ref,source_ref={'surface':'school-lark','event_id':'foreign-event'},revision='foreign-event')
        challenge=source.material_authority('challenge',{})
        payload={'challenge':challenge,'materials':[ref],'actions':['read']}
        new=source.material_authority('issue',{'payload':payload,
            'credential':self.signer.issue(event('foreign-event'),'material_issue',payload)})
        grant=Grant('foreign','other','owner','enterprise','context','read',
                    datetime.now(timezone.utc)+timedelta(minutes=10),False)
        authority=FencedAuthorityPort(AuthoritySnapshot('other',True,(grant,)),self.server.notification_fence)
        self.bindings.register(new,customer='foreign',principal='other',session='other-session',generation=2,
                               role='owner',authority=authority)
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1),selector=new['selector'])

    def test_actual_policy_expiry_closes_handle_without_request(self):
        import time
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        until=datetime.now(timezone.utc)+timedelta(seconds=5)
        current=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,until,g.revoked) for g in current.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants))
        self.register();item=self.open()
        deadline=time.monotonic()+8
        while item['handle'] in self.service._original_handles and time.monotonic()<deadline:time.sleep(.02)
        self.assertNotIn(item['handle'],self.service._original_handles)
        with self.assertRaises(CoreError):self.call('original_read',dict(handle=item['handle'],offset=0,length=1))

    def test_separate_process_uses_real_owner_socket(self):
        import os,subprocess,sys,json,base64
        self.register()
        code='''import json,sys
from assisthub_core.core_protocol import CoreClient
c=CoreClient(sys.argv[1]);selector=sys.argv[2]
def call(op,args):return c.call('enterprise_finance',{'selector':selector,'operation':op,'args':args})['payload']
p=call('original_open',{'document_id':'doc','revision':'r1','citation':{'page':1,'table':1,'row':1,'column':1}})
r=call('original_read',{'handle':p['handle'],'offset':0,'length':262144})
assert call('original_release',{'handle':p['handle']})=={'released':True}
print(json.dumps({'open':p,'read':r}))
'''
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
        result=subprocess.run([sys.executable,'-B','-c',code,str(self.root/'host.sock'),self.native['selector']],
                              env=env,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(result.stdout)
        self.assertEqual(base64.b64decode(data['read']['data_base64']),self.pdf)
        self.assertEqual(data['open']['locator'],{'kind':'page','page':1})

    def test_expiry110_no_bytes_when_deadline_crosses_after_real_final_check(self):
        import time
        from datetime import datetime,timedelta,timezone
        from unittest.mock import patch
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        until=datetime.now(timezone.utc)+timedelta(seconds=4)
        initial=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,
            until if (g.object_kind,g.object_id,g.action)==('financial_document','doc','read') else g.expires_at,g.revoked) for g in initial.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants))
        self.register();item=self.open();token=item['handle']; original=self.service._original_current; calls=[]
        def delayed(*args):
            result=original(*args);calls.append(1)
            if len(calls)==2:
                deadline=self.service._original_handles[token]['deadline']
                time.sleep(max(0,deadline-time.monotonic())+.08)
            return result
        with patch.object(self.service,'_original_current',side_effect=delayed):
            with self.assertRaises(CoreError):self.call('original_read',dict(handle=token,offset=0,length=16))
        self.assertEqual(len(calls),2)
        self.assertNotIn(token,self.service._original_handles)

    def test_expiry110_slow_hash_never_extends_real_approval_or_fd(self):
        import os,time
        from contextlib import contextmanager
        from datetime import datetime,timedelta,timezone
        from unittest.mock import patch
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        import adapters.multimodal.intake as intake
        until=datetime.now(timezone.utc)+timedelta(seconds=5)
        initial=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,
            until if (g.object_kind,g.object_id,g.action)==('financial_document','doc','read') else g.expires_at,g.revoked) for g in initial.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants));self.register()
        real_open=intake._open_controlled
        @contextmanager
        def slower(*args):
            with real_open(*args) as (stream,directory,filename):
                class Slow:
                    def __init__(self):self.once=False
                    def fileno(self):return stream.fileno()
                    def read(self,n):
                        data=stream.read(n)
                        if not self.once:self.once=True;time.sleep(1.4)
                        return data
                yield Slow(),directory,filename
        true_deadline=time.monotonic()+(until-datetime.now(timezone.utc)).total_seconds()
        with patch.object(intake,'_open_controlled',slower):item=self.open()
        token=item['handle']; row=self.service._original_handles[token];fd=row['stream'].fileno()
        returned_at=time.monotonic(); advertised=item['expires_in_s'];actual_deadline=row['deadline']
        try:
            time.sleep(max(0,true_deadline-time.monotonic())+.35)
            self.assertNotIn(token,self.service._original_handles,'FD outlived real approval')
            with self.assertRaises(OSError):os.fstat(fd)
            self.assertLessEqual(actual_deadline,true_deadline+.15)
            self.assertLessEqual(advertised,max(0,true_deadline-returned_at)+.15)
        finally:
            with self.server.services.material_authority.lock:self.service._original_drop(token)

    def test_expiry110_policy_exact_matches_not_unrelated_grants(self):
        from datetime import datetime,timedelta,timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        now=datetime.now(timezone.utc);initial=self.authority.current()
        extra=(Grant('customer','owner','owner','financial_document','other','read',now-timedelta(seconds=1),False),
               Grant('foreign','owner','owner','financial_document','doc','read',now-timedelta(seconds=1),False),
               Grant('customer','other','owner','financial_document','doc','read',now-timedelta(seconds=1),False),
               Grant('customer','owner','owner','financial_document','*','read',now-timedelta(seconds=1),False),
               Grant('customer','owner','owner','financial_document','doc','read',now-timedelta(seconds=1),False),
               Grant('customer','owner','owner','financial_document','doc','read',now+timedelta(seconds=3),False))
        self.authority.replace(AuthoritySnapshot('owner',True,initial.grants+extra))
        self.register();item=self.open()
        self.assertGreater(item['expires_in_s'],10)
        self.assertEqual(self.call('original_release',{'handle':item['handle']}),{'released':True})
        self.assertEqual(self.source.material_authority('check',self.read),{'allowed':True})
        self.assertEqual(self.source.material_authority('processing_release',self.processing),{'allowed':True})
        revoked=Grant('customer','owner','owner','financial_document','doc','read',now-timedelta(days=1),True)
        self.authority.replace(AuthoritySnapshot('owner',True,initial.grants+(revoked,)))
        with self.assertRaises(PermissionError):self.register()
        no_exact=tuple(g for g in initial.grants if (g.object_kind,g.object_id,g.action)!=('financial_document','doc','read'))
        valid=now+timedelta(minutes=10)
        nonmatching=(Grant('customer','owner','owner','financial_document','*','read',valid,False),
                     Grant('customer','other','owner','financial_document','doc','read',valid,False),
                     Grant('foreign','owner','owner','financial_document','doc','read',valid,False),
                     Grant('customer','owner','other-role','financial_document','doc','read',valid,False))
        self.authority.replace(AuthoritySnapshot('owner',True,no_exact+nonmatching))
        with self.assertRaises(PermissionError):self.register()

    def test_expiry112_policy_utc_fallback_transition(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        from assisthub_core.enterprise_auth.policy import Policy
        zone=ZoneInfo('America/New_York')
        now=datetime(2026,11,1,1,45,tzinfo=zone,fold=0)
        expiry=datetime(2026,11,1,1,15,tzinfo=zone,fold=1)
        later=datetime(2026,11,1,2,30,tzinfo=zone)
        initial=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,
            expiry if (g.object_kind,g.object_id,g.action)==('financial_document','doc','read') else later,g.revoked) for g in initial.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants))
        self.service.clock=lambda:now
        self.assertTrue(Policy(self.authority).authorize(domain='customer',role='owner',object_kind='financial_document',object_id='doc',action='read',now=now).allowed)
        # The real Core projection serializes offsets. Restore the same ZoneInfo
        # after decoding the verified projection to cover same-zone fold semantics.
        from dataclasses import replace
        from unittest.mock import patch
        import deploy.mimi_cli.enterprise_native_context as native_context
        decode=native_context._decode_projection
        def restore_zone(value):
            projection=decode(value)
            if projection is None:return None
            authority=projection.authority
            converted=tuple(replace(g,expires_at=g.expires_at.astimezone(zone)) for g in authority.grants)
            return replace(projection,authority=replace(authority,grants=converted))
        with patch.object(native_context,'_decode_projection',side_effect=restore_zone):
            self.register();item=self.open()
            self.assertGreater(item['expires_in_s'],0)
            self.assertEqual(self.call('original_release',{'handle':item['handle']}),{'released':True})

    def test_expiry110_hash_crosses_actual_approval_before_open(self):
        import os,time
        from contextlib import contextmanager
        from datetime import datetime,timedelta,timezone
        from unittest.mock import patch
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        import adapters.multimodal.intake as intake
        until=datetime.now(timezone.utc)+timedelta(seconds=4)
        initial=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,
            until if (g.object_kind,g.object_id,g.action)==('financial_document','doc','read') else g.expires_at,g.revoked) for g in initial.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants));self.register()
        real_open=intake._open_controlled; fds=[]
        @contextmanager
        def slower(*args):
            with real_open(*args) as (stream,directory,filename):
                fds.append(stream.fileno())
                class Slow:
                    def __init__(self):self.once=False
                    def fileno(self):return stream.fileno()
                    def read(self,n):
                        data=stream.read(n)
                        if not self.once:
                            self.once=True
                            time.sleep(max(0,(until-datetime.now(timezone.utc)).total_seconds())+.1)
                        return data
                yield Slow(),directory,filename
        with patch.object(intake,'_open_controlled',slower):
            with self.assertRaises(CoreError):self.open()
        self.assertEqual(len(fds),1)
        self.assertFalse(self.service._original_handles)
        with self.assertRaises(OSError):os.fstat(fds[0])

    def test_expiry110_real_pread_crosses_real_deadline(self):
        import os,time
        from datetime import datetime,timedelta,timezone
        from unittest.mock import patch
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,Grant
        until=datetime.now(timezone.utc)+timedelta(seconds=4)
        initial=self.authority.current()
        grants=tuple(Grant(g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action,
            until if (g.object_kind,g.object_id,g.action)==('financial_document','doc','read') else g.expires_at,g.revoked) for g in initial.grants)
        self.authority.replace(AuthoritySnapshot('owner',True,grants));self.register()
        item=self.open();token=item['handle'];deadline=self.service._original_handles[token]['deadline']
        real_pread=os.pread;calls=[]
        def delayed(fd,length,offset):
            calls.append((length,offset))
            time.sleep(max(0,deadline-time.monotonic())+.08)
            return real_pread(fd,length,offset)
        with patch.object(os,'pread',side_effect=delayed):
            with self.assertRaises(CoreError):self.call('original_read',dict(handle=token,offset=0,length=16))
        self.assertEqual(calls,[(16,0)])
        self.assertNotIn(token,self.service._original_handles)
