"""Owned synthetic Core child; control socket is inherited, private and bounded."""
import base64,hashlib,json,os,socket,sys,time
from datetime import datetime,timedelta,timezone
from pathlib import Path
backend=Path(os.environ['D03_BACKEND_ROOT']).resolve();sys.path[:0]=[str(backend),str(backend/'core')]
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core.core_protocol import CoreClient,CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_finance.jobs import save_revision,begin_processing,complete_sourced_processing
from assisthub_core.enterprise_meetings.action_repository import encode
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event,material
from deploy.mimi_cli.enterprise_service import bind_enterprise
child_start=datetime.now(timezone.utc).isoformat();root=Path(sys.argv[1]); control=socket.socket(fileno=int(sys.argv[2]));control.settimeout(120);sources=[];key=b'x'*32
server=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings();deadline=datetime.now(timezone.utc)+timedelta(hours=1)
grants=tuple(Grant(c,'owner','owner',kind,obj,action,deadline,False) for c in ('customer-a','customer-b') for kind,obj,actions in [('enterprise','context',('read',)),('financial_document','d',('read','write','export')),('transcript','t',('read','write'))] for action in actions)
proposal=hashlib.sha256(encode(['t',1,{'text':'synthetic proposed action','segmentIndexes':[0]}]).encode()).hexdigest()
grants+=tuple(Grant(c,'owner','owner','meeting_action',proposal,action,deadline,False) for c in ('customer-a','customer-b') for action in ('read','write'))
authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),server.notification_fence);repo=SQLiteRepository(server.store)
for customer,value in [('customer-a','12.50'),('customer-b','88.00')]:
 doc=customer+':d';cell=dict(document_id=doc,revision='r1',page=1,table=1,row=1,column=1,text=value,verification_status='unverified')
 save_revision(repo,doc,None,'r1',[cell]);job=begin_processing(repo,customer+'-job',doc,'r1');complete_sourced_processing(repo,customer+'-job',job['attempt'],doc,'r1',[dict(id='f',payload=dict(value=value,currency='USD',unit='million',period='2025'),sources=[cell])])
def listing(customer):
 with server.store._lock:row=server.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(customer+':d',)).fetchone()
 return [dict(document_id='d',revision=row[0],title='Synthetic native statement')] if row else []
def selector(c,p,q,r):
 if p!='owner' or q!='Revenue?' or r!='r1':raise ValueError('synthetic selector mismatch')
 return dict(document_id='d',fact_ids=['f'])
def answerer(q,e):return 'SYNTHETIC VALUE '+e['facts'][0]['payload']['value']
bind_enterprise(server.services,bindings.session_context,material_listing=listing,finance_key=lambda c,d:c+':'+d,finance_selector=selector,finance_answerer=answerer,minutes_generator=lambda snapshot:{'decisions':[],'disagreements':[],'unresolved':[],'actions':[{'text':'synthetic proposed action','segment_indices':[0]}]})
server.start();current={'selector':None,'generation':0}
def change():
 gen=current['generation']+1;source=CoreSession(root/'host.sock').connect();sources.append(source);challenge=source.material_authority('challenge',{});payload=dict(challenge=challenge,materials=[material('source-'+str(gen))],actions=['read']);signed=TurnSigner(key,owner='owner',chat='chat').issue(event('source-'+str(gen)),'material_issue',payload);native=source.material_authority('issue',dict(payload=payload,credential=signed));customer='customer-a' if gen<3 or gen>=4 else 'customer-b';session='session-a' if gen<3 or gen>=4 else 'session-b'
 with server.notification_fence.hold():
  bindings.register(native,customer=customer,principal='owner',session=session,generation=gen,role='owner',authority=authority);current.update(selector=native['selector'],generation=gen)
 return dict(selector=native['selector'],generation=gen,customer=customer,session=session)
initial=change();client=CoreClient(root/'host.sock');seed=client.call('enterprise_meetings',dict(selector=current['selector'],operation='save_transcript',args=dict(transcript_id='t',expected_revision=0,segments=[dict(text='SYNTHETIC MEETING SEGMENT',start_ms=0,end_ms=1000)])));assert seed['payload']['revision']==1
origins={name:sys.modules[name].__file__ for name in ('assisthub_core.server','assisthub_core.store','assisthub_core.core_protocol','deploy.mimi_cli.enterprise_service','deploy.mimi_cli.enterprise_native_context')}
print('CORE_CHILD_STARTED',os.getpid(),flush=True)
def handle(op,args):
 if op=='info':return dict(pid=os.getpid(),initial=initial,schema=server.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],origins=origins,start_time=child_start)
 if op=='transition':return change()
 if op=='status':
  with server.store._lock:n=server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
  return {'tasks':n}
 if op=='receipt':
  export_id=args.get('export_id')
  if set(args)!={'export_id'} or not isinstance(export_id,str) or len(export_id)>128:raise ValueError('invalid id')
  with server.store._lock:rows=server.store.conn.execute('SELECT customer,session,generation,export_id,revision,payload,digest FROM finance_export_receipts WHERE export_id=?',(export_id,)).fetchall()
  if len(rows)!=1:raise ValueError('receipt missing')
  row=rows[0];raw=bytes(row[5]);return dict(customer=row[0],session=row[1],generation=row[2],export_id=row[3],revision=row[4],payload=base64.b64encode(raw).decode(),digest=row[6],length=len(raw))
 if op=='shutdown':return {'stopping':True}
 raise ValueError('unknown control operation')
def unique(pairs):
 result={}
 for key,value in pairs:
  if key in result:raise ValueError('duplicate key')
  result[key]=value
 return result
def invalid_constant(value):raise ValueError('invalid JSON constant')
try:
 stream=control.makefile('rb');last_id=0
 while True:
  line=stream.readline(65537)
  if not line:break
  if len(line)>65536 or not line.endswith(b'\n'):break
  req=None
  try:
   req=json.loads(line,object_pairs_hook=unique,parse_constant=invalid_constant)
   if type(req) is not dict or set(req)!={'id','op','args'} or type(req['id']) is not int or req['id']!=last_id+1 or req['id']>1000000 or type(req['op']) is not str or type(req['args']) is not dict:raise ValueError('invalid control request')
   last_id=req['id']
   if req['op']!='receipt' and req['args']!={}:raise ValueError('invalid control arguments')
   result=handle(req['op'],req['args']);response={'id':req['id'],'ok':True,'result':result}
  except Exception:
   response={'id':req.get('id') if isinstance(req,dict) else None,'ok':False,'error':'invalid_control_request'}
  encoded=(json.dumps(response,separators=(',',':'),allow_nan=False)+'\n').encode()
  if len(encoded)>65536:break
  control.sendall(encoded)
  if response.get('ok') and req['op']=='shutdown':break
finally:
 for source in sources:source.close()
 server.stop();control.close();print('CORE_CHILD_STOPPED',os.getpid(),flush=True)
