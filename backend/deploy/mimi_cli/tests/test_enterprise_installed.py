"""Finite installed original-material consumer, with controlled host authority."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from deploy.mimi_cli.payload import payload

class EnterpriseInstalledTests(unittest.TestCase):
    def test_installed_original_material_consumer(self):
        with tempfile.TemporaryDirectory(prefix='ib116-installed-') as tmp:
            root = Path(tmp).resolve()
            self.assertFalse(root.is_relative_to(Path(__file__).resolve().parents[3]))
            for target, data in payload(root, 'synthetic').items():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                self.assertEqual(target.read_bytes(), data)
            app = root / 'app'
            code = r"""
import base64, hashlib, io, os, socket, sys, time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from copy import deepcopy
app=Path(sys.argv[1]).resolve(); root=Path.cwd().resolve()
sys.path[:0]=[str(app/'core'),str(app)]
real_bind, real_connect=socket.socket.bind,socket.socket.connect
def addr(value):
    if isinstance(value,str) and os.path.isabs(value):
        try:return str(Path(value).relative_to(root))
        except ValueError:pass
    return value
socket.socket.bind=lambda self, value:real_bind(self,addr(value))
socket.socket.connect=lambda self, value:real_connect(self,addr(value))
from pypdf import PdfWriter
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.ui26_materials import DocumentRegistry
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreSession,CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_finance.jobs import begin_processing,complete_sourced_processing
from deploy.mimi_cli.enterprise_service import EnterpriseService
for name,module in tuple(sys.modules.items()):
    if name.startswith(('assisthub_core.','adapters.','deploy.mimi_cli.')) and getattr(module,'__file__',None):
        assert Path(module.__file__).resolve().is_relative_to(app),(name,module.__file__)
key=b'x'*32
server=CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',
                  service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings()
service=EnterpriseService(server.store,bindings.session_context,finance_key=lambda c,d:c+':'+d,
    finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f']),
    finance_answerer=lambda q,e:'synthetic answer').bind(server.services)
server.start()
source=CoreSession(root/'host.sock').connect()
try:
    out=io.BytesIO();writer=PdfWriter();writer.add_blank_page(width=72,height=72);writer.write(out);pdf=out.getvalue()
    stage=root/'staging';stage.mkdir(mode=0o700);(stage/'one.pdf').write_bytes(pdf)
    adopted=server.store.adopt_original(stage,staged_name='one.pdf',declared_mime='application/pdf',
        original_name='one.pdf',source_ref={'surface':'school-lark','event_id':'request-1'})
    ref=dict(source_ref={'surface':'school-lark','event_id':'request-1'},revision='request-1',
      sha256=adopted['sha256'],mime='application/pdf',original_name='one.pdf',blob_ref=adopted['blob_ref'],
      fetched_at='2026-10-09T00:00:00Z',locators=[],kind='original')
    regroot=root/'registry';regroot.mkdir(mode=0o700);registry=DocumentRegistry(regroot,'owner')
    registry.register(MaterialRef.from_dict(ref),pdf,category='document')
    signer=TurnSigner(key,owner='owner',chat='chat')
    def event(message='request-1',text='Read this attached image locally'):
        return dict(sender='owner',chat='chat',profile='secretary-school',event_id=message,text=text)
    challenge=source.material_authority('challenge',{});payload={'challenge':challenge,'materials':[ref],'actions':['read']}
    native=source.material_authority('issue',{'payload':payload,'credential':signer.issue(event(),'material_issue',payload)})
    def grants(until):
        return tuple(Grant('customer','owner','owner',kind,obj,action,until,False) for kind,obj,action in (
           ('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write'))) + tuple(
            Grant('customer','owner','owner','enterprise_finance',op,'execute',until,False)
            for op in __import__('deploy.mimi_cli.enterprise_service',fromlist=['FINANCE']).FINANCE)
    authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants(datetime.now(timezone.utc)+timedelta(minutes=20))),server.notification_fence)
    bindings.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
    payload={'binding':native,'material':ref,'action':'read','tool':'parse_document','arguments':{'material_ref':ref}}
    read=source.material_authority('begin',{'payload':payload,'credential':signer.issue(event(),'material_read',payload)})
    read=dict(ticket=read['ticket'],binding=native,material=ref,action='read')
    principal={k:native[k] for k in ('owner','chat','profile','task')};principal['host']='fixture-host'
    processing=dict(contract='MM-PROCESS/1',principal=principal,material_ref=ref,operation='parse_document',
       arguments_sha256=hashlib.sha256(b'synthetic arguments').hexdigest(),attempt_id='attempt',store_epoch='epoch')
    payload=dict(binding=processing,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approval',action='parse_document'))
    issued=source.material_authority('processing_begin',{'binding':processing,'envelope':{'payload':payload,
      'credential':signer.issue(event('approval','Approve parsing this document'),'processing_issue',payload)}})
    processing=dict(ticket=issued['ticket'],binding=processing,action='release')
    host=CoreClient(root/'host.sock');citation=dict(page=1,table=1,row=1,column=1)
    assert host.enterprise_access(native['selector'])['operations']['original_open']=='unconfigured'
    def call(op,args,selector=None):return host.call('enterprise_finance',dict(selector=selector or native['selector'],operation=op,args=args))['payload']
    cell=dict(document_id='doc',revision='r1',**citation,text='42',verification_status='unverified')
    second_citation=dict(page=1,table=1,row=2,column=1)
    second_cell=dict(document_id='doc',revision='r1',**second_citation,text='7',verification_status='unverified')
    call('revise',dict(document_id='doc',expected=None,revision='r1',cells=[cell,second_cell]))
    repo=SQLiteRepository(server.store);job=begin_processing(repo,'job','customer:doc','r1')
    complete_sourced_processing(repo,'job',job['attempt'],'customer:doc','r1',[
      dict(id='f',payload=dict(value='42',currency='USD',unit='one',period='2025'),sources=[dict(cell,document_id='customer:doc')]),
      dict(id='g',payload=dict(value='7',currency='USD',unit='one',period='2025'),sources=[dict(second_cell,document_id='customer:doc')])])
    call('answer',dict(question='Revenue?',revision='r1'))
    initial_digest=server.store.conn.execute('SELECT digest FROM finance_answer_bindings WHERE revision=?',('r1',)).fetchone()[0]
    def register(proc=processing):
        return service.register_original(native['selector'],document_id='doc',revision='r1',citation=citation,
          material=ref,read_query=read,processing_query=proc,registry=registry,evidence_digest=initial_digest)
    def denied(fn):
        try:fn()
        except (CoreError,PermissionError,ValueError,TypeError):return
        raise AssertionError('operation unexpectedly allowed')
    def owned_stream(item):
        stream=service._original_handles[item['handle']]['stream']
        assert not stream.closed and not stream.raw.closed and stream.raw.closefd is True
        os.fstat(stream.fileno())
        return stream
    def assert_closed(item,stream):
        assert item['handle'] not in service._original_handles
        assert stream.closed and stream.raw.closed and stream.raw.closefd is True
        try:stream.fileno()
        except ValueError:pass
        else:raise AssertionError('original stream remains open')
        denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1)))
    denied(lambda:register(None))
    forged=deepcopy(processing);forged['ticket']='forged';denied(lambda:register(forged))
    register()
    args=dict(document_id='doc',revision='r1',citation=citation)
    denied(lambda:call('original_open',dict(args,path='/etc/passwd')))
    denied(lambda:call('original_open',args,selector='wrong'))
    item=call('original_open',args);assert item['locator']=={'kind':'page','page':1}
    assert (item['size'],item['sha256'])==(len(pdf),hashlib.sha256(pdf).hexdigest())
    stream=owned_stream(item)
    # A different fact selection for the same revision must not retarget the
    # previously opened handle; the new citation is pinned to its own digest.
    old_record=service._original_mappings[(native['selector'],'doc','r1',tuple(citation.values()))]
    old_digest=old_record['digest']
    service.finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f','g'])
    call('answer',dict(question='Both?',revision='r1'))
    import json
    rows=server.store.conn.execute('SELECT digest,binding_json FROM finance_answer_bindings WHERE revision=?',('r1',)).fetchall()
    wide=[digest for digest,raw in rows if json.loads(raw)['fact_ids']==['f','g']]
    assert len(wide)==1 and wide[0]!=old_digest
    service.register_original(native['selector'],document_id='doc',revision='r1',citation=second_citation,
      material=ref,read_query=read,processing_query=processing,registry=registry,evidence_digest=wide[0])
    with bindings.session_context(native['selector']) as context:
        b=context[1]; allow=lambda *_:True
        denied(lambda:service._original_evidence(b,allow,'doc','r1',tuple(second_citation.values()),old_digest))
        denied(lambda:service._original_evidence(b,lambda *_:False,'doc','r1',tuple(citation.values()),old_digest))
    second=call('original_open',dict(document_id='doc',revision='r1',citation=second_citation))
    assert base64.b64decode(call('original_read',dict(handle=second['handle'],offset=0,length=262144))['data_base64'])==pdf
    assert call('original_release',{'handle':second['handle']})=={'released':True}
    service.finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f'])
    result=call('original_read',dict(handle=item['handle'],offset=0,length=262144))
    assert base64.b64decode(result['data_base64'])==pdf
    assert call('original_release',{'handle':item['handle']})=={'released':True}
    assert_closed(item,stream)
    assert source.material_authority('check',read)=={'allowed':True}
    assert source.material_authority('processing_release',processing)=={'allowed':True}
    if sys.argv[2]=='revision':
        calls=[]
        def fail(cells):calls.append('stage');raise ValueError('uncertain')
        service.finance_revision_selector=fail
        edit=dict(document_id='doc',revision='r1',cell=dict(document_id='doc',revision='r1',**citation),text='67,535',request_key='installed-edit')
        denied(lambda:call('revise',edit));revision=call('revise',edit)['revision']
        def select(cells):
            calls.append('resume')
            return [dict(id='f',cell=dict(page=1,table=1,row=1,column=1),currency='USD',unit='one',period='2025')]
        service.finance_revision_selector=select
        kw=dict(document_id='doc',request_key='installed-edit',material=ref,read_query=read,processing_query=processing,registry=registry)
        status=service.reconcile_revision(native['selector'],**kw);assert status['state']=='UNKNOWN' and calls==['stage']
        service.finance_recovery_resolver=lambda **bound:dict(material=ref,read_query=read,processing_query=processing,registry=registry)
        owner_args=dict(document_id='doc',revision=revision,request_key='installed-edit')
        rpc_status=call('revision_status',owner_args)
        assert rpc_status==dict(document_id='doc',revision=revision,request_key='installed-edit',attempt=1,state='UNKNOWN',evidence_digest=None)
        rpc_complete=call('revision_resume',owner_args);assert rpc_complete['state']=='COMPLETE'
        assert call('revision_status',owner_args)==rpc_complete
        complete=service.reconcile_revision(native['selector'],resume=True,**kw)
        assert rpc_complete['evidence_digest']==complete['digest']
        assert complete['state']=='COMPLETE' and complete['revision']==revision and complete['attempt']==1
        assert service.reconcile_revision(native['selector'],resume=True,**kw)==complete and calls==['stage','resume']
        result=call('answer',dict(question='Revenue?',revision=revision));assert result['citations'][0]['text']=='67,535'
        opened=call('original_open',dict(document_id='doc',revision=revision,citation=citation));assert opened['sha256']==ref['sha256']
        print('INSTALLED_REVISION_RECOVERY_OK')
    else:
        item=call('original_open',args);stream=owned_stream(item)
        authority.replace(AuthoritySnapshot('owner',False,()))
        denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1)))
        assert_closed(item,stream)
        authority.replace(AuthoritySnapshot('owner',True,grants(datetime.now(timezone.utc)+timedelta(seconds=3))))
        register();item=call('original_open',args);stream=owned_stream(item);time.sleep(3.2)
        denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1)))
        assert_closed(item,stream)
        authority.replace(AuthoritySnapshot('owner',True,grants(datetime.now(timezone.utc)+timedelta(minutes=20))))
        register();item=call('original_open',args);stream=owned_stream(item)
        if sys.argv[2]=='generation':
            second=CoreSession(root/'host.sock').connect()
            try:
                newref=dict(ref,source_ref={'surface':'school-lark','event_id':'new-event'},revision='new-event')
                challenge=second.material_authority('challenge',{})
                payload={'challenge':challenge,'materials':[newref],'actions':['read']}
                new=second.material_authority('issue',{'payload':payload,'credential':signer.issue(event('new-event'),'material_issue',payload)})
                bindings.register(new,customer='customer',principal='owner',session='session',generation=2,role='owner',authority=authority)
                denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1),selector=new['selector']))
            finally:second.close()
        elif sys.argv[2]=='processing':
            payload={'ticket':processing['ticket'],'binding':processing['binding']}
            source.material_authority('processing_revoke',{'payload':payload,
                'credential':signer.issue(event('stop-processing','/stop'),'processing_revoke',payload)})
            denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1)))
        else:
            source.close();deadline=time.monotonic()+3
            while item['handle'] in service._original_handles and time.monotonic()<deadline:time.sleep(.01)
            assert item['handle'] not in service._original_handles
            denied(lambda:call('original_read',dict(handle=item['handle'],offset=0,length=1)))
        assert_closed(item,stream)
    for name,module in tuple(sys.modules.items()):
        if name.startswith(('assisthub_core.','adapters.','deploy.mimi_cli.')) and getattr(module,'__file__',None):
            path=Path(module.__file__).resolve(); assert path.is_relative_to(app),(name,path)
            print('INSTALLED_MODULE',name,path)
    assert not any(name.startswith('core.tests') for name in sys.modules)
    print('INSTALLED_ORIGINAL_OK',app,'synthetic host, actual Core socket and independent approvals')
finally:
    source.close();server.stop()
"""
            for phase in ('eof','generation','processing','revision'):
                case=root/phase;case.mkdir()
                result=subprocess.run([sys.executable,'-I','-B','-c',code,str(app),phase],cwd=case,
                    env={'PATH':'/usr/bin:/bin','HOME':str(case),'TMPDIR':str(case)},
                    capture_output=True,text=True,timeout=40)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn('INSTALLED_ORIGINAL_OK',result.stdout)
                print(result.stdout, end='')
