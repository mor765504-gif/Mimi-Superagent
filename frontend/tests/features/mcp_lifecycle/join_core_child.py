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
from deploy.mimi_cli.enterprise_service import bind_enterprise, FINANCE
from assisthub_core.tools.authority import HostIdentity,bind_local_client
child_start=datetime.now(timezone.utc).isoformat();root=Path(sys.argv[1]); control=socket.socket(fileno=int(sys.argv[2]));control.settimeout(120);sources=[];key=b'x'*32
server=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings();deadline=datetime.now(timezone.utc)+timedelta(hours=1)
grants=tuple(Grant(c,'owner','owner',kind,obj,action,deadline,False) for c in ('customer-a','customer-b') for kind,obj,actions in [('enterprise','context',('read',)),('financial_document','d',('read','write','export')),('transcript','t',('read','write'))] for action in actions)
grants+=tuple(Grant(c,'owner','owner','enterprise_finance',op,'execute',deadline,False) for c in ('customer-a','customer-b') for op in FINANCE)
grants+=(Grant('customer-a','owner','owner','notification_channel','private','send',deadline,False),)
# Explicit grant for this existing fixture's transcript seed only, not view-generated authority.
grants+=tuple(Grant(c,'owner','owner','enterprise_meetings','save_transcript','execute',deadline,False) for c in ('customer-a','customer-b'))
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
tool_identity=HostIdentity('owner','secretary-school','fixture-account','shared',1)
tool=bind_local_client(server,current=lambda:tool_identity,permits=lambda i,d,o:o in {'get_tasks','record_task'})
tool_bindings={('owner','secretary-school'):(server.tool_authority,tool.binding_ref)}
server.start();current={'selector':None,'generation':0}
def change():
 gen=current['generation']+1;source=CoreSession(root/'host.sock').connect();sources.append(source);challenge=source.material_authority('challenge',{});payload=dict(challenge=challenge,materials=[material('source-'+str(gen))],actions=['read']);signed=TurnSigner(key,owner='owner',chat='chat').issue(event('source-'+str(gen)),'material_issue',payload);native=source.material_authority('issue',dict(payload=payload,credential=signed));customer='customer-a' if gen<3 or gen>=4 else 'customer-b';session='session-a' if gen<3 or gen>=4 else 'session-b'
 with server.notification_fence.hold():
  bindings.register(native,customer=customer,principal='owner',session=session,generation=gen,role='owner',authority=authority);current.update(selector=native['selector'],generation=gen)
 return dict(selector=native['selector'],generation=gen,customer=customer,session=session)
initial=change();client=CoreClient(root/'host.sock');seed=client.call('enterprise_meetings',dict(selector=current['selector'],operation='save_transcript',args=dict(transcript_id='t',expected_revision=0,segments=[dict(text='SYNTHETIC MEETING SEGMENT',start_ms=0,end_ms=1000)])));assert seed['payload']['revision']==1
from deploy.hermes.patch_hermes_approval import ApprovalAuthority
from adapters.notify.ui26_notifications import NotificationService,NotificationSources,TrustedChannels,ReservedOutbox,NotificationDeliveryAuthority
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from core.tests.test_ui26_notifications import HermesFixture,FeedFixture,ConnectionsFixture,AdapterFixture
import asyncio
AUTH=dict(authenticated=True,principal='owner',profile='secretary-school',allowed_sessions=['session-a','session-b'])
approval=ApprovalAuthority(server.store,approve=lambda *a:{'status':'accepted'},stop=lambda *a:{'status':'stopping'})
approval.bind_action('write',lambda args:{'receipt_id':'actual-core-approval-receipt'})
approval.register_pending(AUTH,approval_id='a',request_id='q',session_id='session-a',run_id='r',message_id='m',summary='synthetic typed write',allowed_choices=['once','deny'],deadline=2000000000,action_kind='write',action_args={'value':1})
channels=TrustedChannels(ConnectionsFixture(),{('owner','secretary-school'):{'private':dict(label='Private',to='chat:test-only',binding_target='personal/bot-native')}})
notifier=ReservedOutbox(root/'spool',source='ui26_notifications')
notifications=NotificationService(server.store,notifier,NotificationSources(HermesFixture(),FeedFixture()),channels)
receiver=AdapterFixture()
async def delivery(mid,callback):
 request={'version':'c-a/1.0','customer':{'id':'customer-a'},'principal':{'id':'owner'},'object':{'kind':'notification','id':mid},'action':'notification.send'}
 response={'version':'c-a/1.0','request':request,'outcome':'allow','reason':None}
 from assisthub_core.enterprise_auth.policy import Policy
 with server.notification_fence.hold():
  decision=Policy(authority).authorize(domain='customer-a',role='owner',object_kind='notification_channel',object_id='private',action='send',now=datetime.now(timezone.utc))
  if not decision.allowed:raise PermissionError('notification_current_grant_denied')
  return await callback(AUTH,request,response)
def global_call(args):
 service=args['service'];op=args['operation'];payload=args.get('payload',{});identity=args.get('auth',AUTH)
 if service=='approval':
  if op=='execute':approval.execute('a');return approval.read('a',AUTH)
  return approval.call(op,payload,identity)
 if op=='deliver':
  asyncio.run(OutboxConsumer(notifier.spool_dir,lambda:receiver,notification_authority=NotificationDeliveryAuthority(notifications,delivery)).process_once());return notifications.list(AUTH)
 if op=='submit':return notifications.submit(identity,payload)
 if op=='mark_read':return notifications.mark_read(identity,payload['id'])
 return getattr(notifications,op)(identity)
origins={name:sys.modules[name].__file__ for name in ('assisthub_core.server','assisthub_core.store','assisthub_core.core_protocol','deploy.mimi_cli.enterprise_service','deploy.mimi_cli.enterprise_native_context')}
print('CORE_CHILD_STARTED',os.getpid(),flush=True)
def handle(op,args):
 if op=='info':return dict(pid=os.getpid(),initial=initial,schema=server.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],origins=origins,start_time=child_start)
 if op=='global':return global_call(args)
 if op=='mcp':
  import subprocess
  host_authority,host_ref=tool_bindings[('owner','secretary-school')];assert host_authority.identity(host_ref)==tool_identity
  def message(id,name,args):return dict(jsonrpc='2.0',id=id,method='tools/call',params=dict(name=name,arguments=args))
  request=dict(title='accepted independent work',request_key='join-task')
  messages=[message(1,'record_task',request),message(2,'get_tasks',{}),message(3,'record_task',request),message(4,'get_tasks',{})]
  env=dict(os.environ,PYTHONPATH=str(backend/'core')+os.pathsep+str(backend),ASSISTHUB_CORE_SOCKET=str(root/'public.sock'),ASSISTHUB_MCP_BINDING_REF=host_ref)
  process=subprocess.run([sys.executable,'-m','assisthub_core.tools.mcp_server'],input=''.join(json.dumps(m)+'\n' for m in messages),text=True,capture_output=True,env=env,timeout=15)
  if process.returncode:raise RuntimeError('MCP process failed: '+process.stderr)
  responses=[json.loads(line) for line in process.stdout.splitlines()]
  if len(responses)!=4 or any('error' in r or r['result']['isError'] for r in responses):raise RuntimeError('MCP response failed')
  envelopes=[json.loads(r['result']['content'][0]['text']) for r in responses]
  if envelopes[0]['data'].get('applied') is not True or envelopes[2]['data'].get('applied') is not False or envelopes[2]['data'].get('reason')!='already_recorded' or envelopes[0]['data']['task']!=envelopes[2]['data']['task']:raise RuntimeError('MCP write receipt/replay mismatch')
  with server.store._lock:rows=server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
  if rows!=1:raise RuntimeError('MCP replay created extra task')
  for envelope in (envelopes[1],envelopes[3]):
   if len(envelope['data']['undated'])!=1 or envelope['data']['undated'][0]['title']!=request['title']:raise RuntimeError('MCP business readback missing')
  return dict(write=responses[0],read=responses[1],replay=responses[2],read_after_replay=responses[3],task_count=rows,transport='actual MCP subprocess JSON-RPC',request_key=request['request_key'])
 if op=='revoke':authority.replace(AuthoritySnapshot('owner',True,tuple(g for g in grants if g.object_kind!='enterprise_finance')));return {}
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
   if req['op'] not in ('receipt','global') and req['args']!={}:raise ValueError('invalid control arguments')
   result=handle(req['op'],req['args']);response={'id':req['id'],'ok':True,'result':result}
  except Exception as error:
   print('CONTROL_ERROR',type(error).__name__,str(error),flush=True)
   response={'id':req.get('id') if isinstance(req,dict) else None,'ok':False,'error':'invalid_control_request'}
  encoded=(json.dumps(response,separators=(',',':'),allow_nan=False)+'\n').encode()
  if len(encoded)>65536:break
  control.sendall(encoded)
  if response.get('ok') and req['op']=='shutdown':break
finally:
 for source in sources:source.close()
 server.stop();control.close();print('CORE_CHILD_STOPPED',os.getpid(),flush=True)
