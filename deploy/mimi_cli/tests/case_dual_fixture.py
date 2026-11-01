"""Isolated real Core UDS; two cryptographically verified synthetic native identities."""
import base64,hashlib,io,os,socket,sys,threading,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
root=Path.cwd().resolve();app=Path(sys.argv[1]).resolve();sys.path[:0]=[str(app/'core'),str(app)]
rb,rc=socket.socket.bind,socket.socket.connect
def short(x):
 if isinstance(x,str) and os.path.isabs(x):
  try:return str(Path(x).relative_to(root))
  except ValueError:pass
 return x
socket.socket.bind=lambda self,x:rb(self,short(x));socket.socket.connect=lambda self,x:rc(self,short(x))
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
from deploy.mimi_cli.case_host import CaseHost

class FixtureVerifier:
 def __init__(self):
  self.clock=time.time;self.verifiers={('alice','chatA','profileA'):TurnVerifier(b'a'*32,owner='alice',chat='chatA',profile='profileA'),('bob','chatB','profileB'):TurnVerifier(b'b'*32,owner='bob',chat='chatB',profile='profileB')}
 def verify(self,credential,tool,args,**kwargs):
  ev=credential['claims']['event'];v=self.verifiers[(ev['sender'],ev['chat'],ev['profile'])];return v.verify(credential,tool,args,**kwargs)
server=CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=FixtureVerifier())
bindings=server.install_native_enterprise_bindings()
service=EnterpriseService(server.store,bindings.session_context,finance_key=lambda c,d:c+':'+d,finance_selector=lambda c,p,q,r:dict(document_id='doc',fact_ids=['f']),finance_answerer=lambda *_:'fixture').bind(server.services)
server.start();client=CoreClient(root/'host.sock');sessions=[]
def denied(f):
 try:f()
 except CoreError as e:
  assert e.code in ('SERVICE_REJECTED','SERVICE_UNAVAILABLE','BAD_REQUEST'),e.code;return
 raise AssertionError('unexpectedly allowed')
def setup(owner,chat,profile,customer,key,tag):
 source=CoreSession(root/'host.sock').connect();sessions.append(source);signer=TurnSigner(key,owner=owner,chat=chat,profile=profile)
 case=server.store.command('record_case',dict(kind='visa',subject='Fixture '+tag,lifecycle='open',outcome=None,request_key='case-'+tag),owner_ref=owner,scope=customer)['case']
 w=PdfWriter();w.add_blank_page(width=72 if tag=='A' else 90,height=72);buf=io.BytesIO();w.write(buf);pdf=buf.getvalue()
 stage=root/('stage'+tag);stage.mkdir(mode=0o700);(stage/'one.pdf').write_bytes(pdf)
 source_ref={'surface':'school-lark','event_id':'request-'+tag}
 adopted=server.store.adopt_original(stage,staged_name='one.pdf',declared_mime='application/pdf',original_name='one.pdf',source_ref=source_ref)
 ref=dict(source_ref=source_ref,revision='request-'+tag,sha256=adopted['sha256'],mime='application/pdf',original_name='one.pdf',blob_ref=adopted['blob_ref'],fetched_at='2026-10-09T00:00:00Z',locators=[],kind='original')
 folder=root/('reg'+tag);folder.mkdir(mode=0o700);registry=DocumentRegistry(folder,owner);registry.register(MaterialRef.from_dict(ref),pdf,category='document')
 def event(msg='request-'+tag,text='Read material'):return dict(sender=owner,chat=chat,profile=profile,event_id=msg,text=text)
 payload={'challenge':source.material_authority('challenge',{}),'materials':[ref],'actions':['read']};native=source.material_authority('issue',dict(payload=payload,credential=signer.issue(event(),'material_issue',payload)))
 expiry=datetime.now(timezone.utc)+timedelta(minutes=20)
 grants=tuple(Grant(customer,owner,'owner',kind,obj,act,expiry,False) for kind,obj,act in [('case',case['case_id'],'read'),('case',case['case_id'],'write'),('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write')])
 authority=FencedAuthorityPort(AuthoritySnapshot(owner,True,grants),server.notification_fence);bindings.register(native,customer=customer,principal=owner,session='session'+tag,generation=1,role='owner',authority=authority)
 payload=dict(binding=native,material=ref,action='read',tool='parse_document',arguments={'material_ref':ref});issued=source.material_authority('begin',dict(payload=payload,credential=signer.issue(event(),'material_read',payload)));read=dict(ticket=issued['ticket'],binding=native,material=ref,action='read')
 principal={k:native[k] for k in ('owner','chat','profile','task')};principal['host']='fixture-host'
 pb=dict(contract='MM-PROCESS/1',principal=principal,material_ref=ref,operation='parse_document',arguments_sha256=hashlib.sha256(b'args').hexdigest(),attempt_id='attempt'+tag,store_epoch='epoch')
 payload=dict(binding=pb,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approve'+tag,action='parse_document'))
 issued=source.material_authority('processing_begin',dict(binding=pb,envelope=dict(payload=payload,credential=signer.issue(event('approve'+tag,'Approve'),'processing_issue',payload))));processing=dict(ticket=issued['ticket'],binding=pb,action='release')
 def finance(op,args):return client.call('enterprise_finance',dict(selector=native['selector'],operation=op,args=args))['payload']
 point=dict(page=1,table=1,row=1,column=1);cell=dict(document_id='doc',revision='r1',**point,text='42',verification_status='unverified')
 finance('revise',dict(document_id='doc',expected=None,revision='r1',cells=[cell]));repo=SQLiteRepository(server.store);job=begin_processing(repo,'job'+tag,customer+':doc','r1');complete_sourced_processing(repo,'job'+tag,job['attempt'],customer+':doc','r1',[dict(id='f',payload=dict(value='42',currency='USD',unit='one',period='2025'),sources=[dict(cell,document_id=customer+':doc')])]);finance('answer',dict(question='value?',revision='r1'))
 service.register_original(native['selector'],document_id='doc',revision='r1',citation=point,material=ref,read_query=read,processing_query=processing,registry=registry)
 return dict(source=source,signer=signer,event=event,native=native,case=case,authority=authority,grants=grants,point=point,pdf=pdf,ref=ref,registry=registry,finance=finance)
def call(x,op,args):return client.call('enterprise_cases',dict(selector=x['native']['selector'],operation=op,args=args))
def target(x):return dict(case_id=x['case']['case_id'],kind='material',document_id='doc',revision='r1',citation=x['point'])
try:
 a=setup('alice','chatA','profileA','customerA',b'a'*32,'A');b=setup('bob','chatB','profileB','customerB',b'b'*32,'B')
 for x in (a,b):
  r=call(x,'link',target(x));assert r['applied'];assert call(x,'link',target(x))==r;assert base64.b64decode(call(x,'read_source',target(x))['data_base64'])==x['pdf'];assert len(call(x,'list',{'case_id':x['case']['case_id']}))==1
 for x,y in ((a,b),(b,a)):
  for op in ('link','read_source'):denied(lambda:call(x,op,target(y)))
  denied(lambda:call(x,'list',{'case_id':y['case']['case_id']}))
  denied(lambda:call(x,'read_source',dict(target(x),revision='r2')))
 with server.store._lock:server.store.conn.execute('DELETE FROM case_relations WHERE case_id=?',(a['case']['case_id'],))
 denied(lambda:call(a,'read_source',target(a)))
 opened=a['finance']('original_open',dict(document_id='doc',revision='r1',citation=a['point']))
 assert base64.b64decode(a['finance']('original_read',dict(handle=opened['handle'],offset=0,length=262144))['data_base64'])==a['pdf']
 a['finance']('original_release',{'handle':opened['handle']});assert call(a,'link',target(a))['applied']
 # A mapped revision changed without a new read grant must not be replayed.
 mapkey=next(k for k in service._original_mappings if k[0]==a['native']['selector'])
 saved=service._original_mappings[mapkey]['material']; altered=saved.to_dict();altered['revision']='changed'
 service._original_mappings[mapkey]['material']=MaterialRef.from_dict(altered)
 try:
  for op in ('link','read_source'):denied(lambda:call(a,op,target(a)))
 finally:service._original_mappings[mapkey]['material']=saved
 # Deliberately uncooperative host-map replacement during the read: never return B bytes to A.
 ka=mapkey;kb=next(k for k in service._original_mappings if k[0]==b['native']['selector']);ra=service._original_mappings[ka];rb2=service._original_mappings[kb]
 entered_map=threading.Event();release_map=threading.Event();results=[];failures=[];original_reader=CaseHost._read_registered
 def blocked_map(record, *, offset=0, length=262144):entered_map.set();assert release_map.wait(5);return original_reader(record, offset=offset, length=length)
 def read_a():
  try:results.append(call(a,'read_source',target(a)))
  except CoreError:pass
  except Exception as e:failures.append(e)
 CaseHost._read_registered=staticmethod(blocked_map);t=threading.Thread(target=read_a)
 try:
  t.start();assert entered_map.wait(5);service._original_mappings[ka]=rb2;release_map.set();t.join(6)
  assert not t.is_alive() and not failures
  for result in results:assert base64.b64decode(result['data_base64'])==a['pdf'] and a['pdf']!=b['pdf']
 finally:release_map.set();t.join(6);service._original_mappings[ka]=ra;CaseHost._read_registered=staticmethod(original_reader)
 # Changing current case visibility and repeat-link cannot reuse the old receipt.
 a['authority'].replace(AuthoritySnapshot('alice',True,tuple(g for g in a['grants'] if g.object_kind!='case')))
 for op in ('link','read_source'):denied(lambda:call(a,op,target(a)))
 # Concurrent revocation must wait for the held effect fence; no foreign bytes may be returned.
 entered=threading.Event();release=threading.Event();changed=threading.Event();answers=[];errors=[];orig=CaseHost._read_registered
 def blocked(record, *, offset=0, length=262144):
  entered.set();assert release.wait(5);return orig(record, offset=offset, length=length)
 def reader():
  try:answers.append(call(b,'read_source',target(b)))
  except Exception as e:errors.append(e)
 def revoke():
  try:b['authority'].replace(AuthoritySnapshot('bob',False,()))
  finally:changed.set()
 CaseHost._read_registered=staticmethod(blocked)
 thread=threading.Thread(target=reader);worker=threading.Thread(target=revoke)
 try:
  thread.start();assert entered.wait(5);worker.start();assert not changed.wait(.2);release.set();thread.join(6);worker.join(6)
  assert not errors and len(answers)==1 and base64.b64decode(answers[0]['data_base64'])==b['pdf'];assert changed.is_set()
 finally:release.set();thread.join(6);worker.join(6);CaseHost._read_registered=staticmethod(orig)
 for op in ('link','read_source'):denied(lambda:call(b,op,target(b)))
 # Every loaded product module must be imported from the installed app.
 checked=[]
 for name,module in tuple(sys.modules.items()):
  if name.startswith(('assisthub_core','adapters','deploy.mimi_cli','deploy.hermes')):
   location=getattr(module,'__file__',None)
   if location:
    assert Path(location).resolve().is_relative_to(app), (name,location,app)
    checked.append(name)
 assert {'deploy.mimi_cli.case_host','deploy.mimi_cli.enterprise_service','assisthub_core.server'} <= set(checked)
 print('INSTALLED_PRODUCT_ORIGINS_OK',len(checked),flush=True)
 print('INSTALLED_CASE_ORIGIN',sys.modules['deploy.mimi_cli.case_host'].__file__,flush=True)
 print('INSTALLED_CORE_ORIGIN',sys.modules['assisthub_core.server'].__file__,flush=True)
 print('DUAL_CASE_OK',flush=True)
finally:
 for s in sessions:s.close()
 server.stop();print('NORMAL_SHUTDOWN',flush=True)
