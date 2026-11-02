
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
case=server.store.command('record_case',dict(kind='visa',subject='Synthetic case',lifecycle='open',outcome=None,request_key='fixture-case'),owner_ref='owner',scope='customer')['case']
server.start()
source=CoreSession(root/'host.sock').connect()
try:
    out=io.BytesIO();writer=PdfWriter();writer.add_blank_page(width=72,height=72);writer.add_metadata({'/SyntheticPadding':'z'*300000});writer.write(out);pdf=out.getvalue()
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
           ('case',case['case_id'],'read'),('case',case['case_id'],'write'),('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write')))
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
    call('revise',dict(document_id='doc',expected=None,revision='r1',cells=[cell]))
    repo=SQLiteRepository(server.store);job=begin_processing(repo,'job','customer:doc','r1')
    complete_sourced_processing(repo,'job',job['attempt'],'customer:doc','r1',[
      dict(id='f',payload=dict(value='42',currency='USD',unit='one',period='2025'),sources=[dict(cell,document_id='customer:doc')])])
    call('answer',dict(question='Revenue?',revision='r1'))
    def register(proc=processing):
        return service.register_original(native['selector'],document_id='doc',revision='r1',citation=citation,
          material=ref,read_query=read,processing_query=proc,registry=registry)
    def denied(fn):
        try:fn()
        except CoreError as exc:
            assert exc.code in ('SERVICE_REJECTED','SERVICE_UNAVAILABLE','BAD_REQUEST'), exc.code
            print('DENIED', exc.code)
            return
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
    register()
    def casecall(op, args, selector=None):
        return host.call('enterprise_cases',dict(selector=selector or native['selector'],operation=op,args=args))
    target=dict(case_id=case['case_id'],kind='material',document_id='doc',revision='r1',citation=citation)
    route=server.services.enterprise_hosts.pop('enterprise_cases')
    denied(lambda:casecall('list',{'case_id':case['case_id']}))
    server.services.enterprise_hosts['enterprise_cases']=route
    from pypdf import PdfReader
    assert len(pdf)>300000 and len(PdfReader(io.BytesIO(pdf)).pages)==1
    linked=casecall('link',target);assert linked['applied'] is True
    first=casecall('read_source',target)
    assert first['offset']==0 and first['total_bytes']==len(pdf) and first['eof'] is False
    chunk1=base64.b64decode(first['data_base64']);assert len(chunk1)==262144
    second=casecall('read_source',dict(target,offset=262144,length=262144))
    chunk2=base64.b64decode(second['data_base64'])
    assert second['offset']==262144 and second['eof'] is True and second['total_bytes']==len(pdf)
    assert chunk1+chunk2==pdf and hashlib.sha256(chunk1+chunk2).hexdigest()==ref['sha256'] and chunk2[-30:]==pdf[-30:]
    assert base64.b64decode(casecall('read_source',dict(target,length=10))['data_base64'])==pdf[:10]
    assert base64.b64decode(casecall('read_source',dict(target,offset=len(pdf)-1,length=262144))['data_base64'])==pdf[-1:]
    assert base64.b64decode(casecall('read_source',dict(target,offset=len(pdf)))['data_base64'])==b''
    assert casecall('read_source',dict(target,offset=len(pdf)))['eof'] is True
    def invalid_range(changes):
        try: casecall('read_source',dict(target,**changes))
        except CoreError as exc:
            assert exc.code=='BAD_REQUEST',exc.code
            return
        raise AssertionError('invalid range accepted')
    for changes in ({'offset':True},{'offset':-1},{'offset':1.5},{'offset':len(pdf)+1},
                    {'length':True},{'length':0},{'length':-1},{'length':262145},{'length':2.5}):
        invalid_range(changes)
    one=casecall('read_source',dict(target,offset=10,length=1))
    assert base64.b64decode(one['data_base64'])==pdf[10:11] and one['offset']==10 and one['eof'] is False
    denied(lambda:casecall('read_source',dict(target,offset=262144,revision='wrong')))
    key_mapping=next(k for k in service._original_mappings if k[0]==native['selector'])
    saved=service._original_mappings[key_mapping]['material']
    service._original_mappings[key_mapping]['material']=MaterialRef.from_dict(dict(saved.to_dict(),revision='changed'))
    try: denied(lambda:casecall('read_source',dict(target,offset=262144)))
    finally: service._original_mappings[key_mapping]['material']=saved
    with server.store._lock:server.store.conn.execute('DELETE FROM case_relations WHERE case_id=?',(case['case_id'],))
    denied(lambda:casecall('read_source',dict(target,offset=262144)))
    assert registry.resolve(MaterialRef.from_dict(ref)).read_bytes()==pdf
    casecall('link',target)
    authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in grants(datetime.now(timezone.utc)+timedelta(minutes=20)) if g.object_kind!='case')))
    denied(lambda:casecall('read_source',dict(target,offset=262144)))
    authority.replace(AuthoritySnapshot('owner',True,grants(datetime.now(timezone.utc)+timedelta(minutes=20))))
    register()
    assert base64.b64decode(casecall('read_source',dict(target,offset=262144))['data_base64'])==pdf[262144:]
    payload={'binding':native}
    source.material_authority('revoke',{'payload':payload,
        'credential':signer.issue(event('stop','/stop'),'material_revoke',payload)})
    denied(lambda:casecall('read_source',dict(target,offset=262144)))
    print('LARGE_CASE_CHUNKS_OK',len(pdf))
finally:
    source.close();server.stop()
