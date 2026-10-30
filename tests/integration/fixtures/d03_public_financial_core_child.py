"""Private test-only Core process. All identity, signing and approvals are synthetic."""
import base64,hashlib,json,os,socket,sys,time,threading
from datetime import datetime,timedelta,timezone
from pathlib import Path
backend=Path(os.environ['D03_BACKEND_ROOT']).resolve();sys.path[:0]=[str(backend),str(backend/'core')]
from adapters.capability_contracts import MaterialRef
from adapters.multimodal.ui26_materials import DocumentRegistry
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core.core_protocol import CoreClient,CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_finance.jobs import save_revision,begin_processing,complete_sourced_processing
from assisthub_core.server import CoreServer
from assisthub_core.enterprise_meetings.action_repository import encode
from deploy.mimi_cli.enterprise_service import EnterpriseService
from d03_public_financial_fixture import revision_selection, fingerprint_rows
def event(message='request-1',text='Read this attached image locally'):
 return dict(sender='owner',chat='chat',profile='secretary-school',event_id=message,text=text)
root=Path(sys.argv[1]); control=socket.socket(fileno=int(sys.argv[2])); control.settimeout(120)
asset=Path(os.environ['D03_PUBLIC_FINANCIAL_PDF']); metadata=json.loads((root/'extraction.json').read_text());pdf=asset.read_bytes(); assert len(pdf)==metadata['size'] and hashlib.sha256(pdf).hexdigest()==metadata['sha256']
key=b'x'*32;signer=TurnSigner(key,owner='owner',chat='chat');sources=[];observed=[];start=datetime.now(timezone.utc).isoformat()
server=CoreServer(root/'db',root/'blobs',root/'public.sock',host_socket_path=root/'host.sock',service_scopes={},material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'))
bindings=server.install_native_enterprise_bindings();deadline=datetime.now(timezone.utc)+timedelta(minutes=20)
grants=tuple(Grant('customer','owner','owner',kind,obj,action,deadline,False) for kind,obj,action in [('enterprise','context','read'),('financial_document','doc','read'),('financial_document','doc','write'),('financial_document','doc','export')])
proposal=hashlib.sha256(encode(['t',1,{'text':'synthetic proposed action','segmentIndexes':[0]}]).encode()).hexdigest()
grants+=tuple(Grant('customer','owner','owner',kind,obj,action,deadline,False) for kind,obj,action in [('transcript','t','read'),('transcript','t','write'),('meeting_action',proposal,'read'),('meeting_action',proposal,'write')])
authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,grants),server.notification_fence)
def select(c,p,q,r):
 if (c,p,q)!=('customer','owner','Revenue?') or not isinstance(r,str) or not r:raise ValueError('test semantic selector mismatch')
 return {'document_id':'doc','fact_ids':['revenue']}
def answer(q,e):return 'Total revenue 2025: '+e['facts'][0]['payload']['value']+' USD million'
def listing(customer):
 with server.store._lock: row=server.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(customer+':doc',)).fetchone()
 return [{'document_id':'doc','revision':row[0],'title':'IBM 2025 Annual Report'}] if row else []
stage_mode=os.environ.get('D03_RECOVERY_STAGE','');selector_calls=[]
def marker(name,data):
 path=root/name
 with path.open('x') as f:json.dump(data,f);f.flush();os.fsync(f.fileno())
def revision_selector(cells):
 selector_calls.append(1)
 if stage_mode=='stage':
  marker('stage-marker.json',dict(pid=os.getpid(),start=start,revision=cells[0]['revision'],calls=len(selector_calls)))
  threading.Event().wait(120)
 return revision_selection(cells,point,metadata['currency'],metadata['unit'],metadata['year'])
def resolve_recovery(*,binding,document_id,revision,request_key):
 if (binding.customer,binding.principal,binding.session,binding.generation,document_id)!=('customer','owner','session',1,'doc'):return None
 return dict(material=ref,read_query=read_query,processing_query=processing_query,registry=registry)

service=EnterpriseService(server.store,bindings.session_context,material_listing=listing,finance_key=lambda c,d:c+':'+d,finance_selector=select,finance_answerer=answer,finance_revision_selector=revision_selector,finance_recovery_resolver=resolve_recovery if stage_mode else None,minutes_generator=lambda snapshot:{'decisions':[],'disagreements':[],'unresolved':[],'actions':[{'text':'synthetic proposed action','segment_indices':[0]}]}).bind(server.services)
server.start();registry_root=root/'registry';doc='customer:doc';point={k:metadata[k] for k in ('page','table','row','column')}
if stage_mode in ('resume','complete'):
 ref=json.loads((root/'fixture-ref.json').read_text());registry=DocumentRegistry(registry_root,'owner');assert ref['sha256']==metadata['sha256']
 repo=SQLiteRepository(server.store)
else:
 stage=root/'stage';stage.mkdir(mode=0o700);(stage/'source.pdf').write_bytes(pdf)
 adopted=server.store.adopt_original(stage,staged_name='source.pdf',declared_mime='application/pdf',original_name='IBM-2025-Annual-Report.pdf',source_ref={'surface':'school-lark','event_id':'public-ibm'})
 assert adopted['sha256']==metadata['sha256']
 ref=dict(source_ref={'surface':'school-lark','event_id':'public-ibm'},revision='public-ibm',sha256=adopted['sha256'],mime='application/pdf',original_name='IBM-2025-Annual-Report.pdf',blob_ref=adopted['blob_ref'],fetched_at='2026-10-29T00:00:00Z',locators=[],kind='original')
 registry_root.mkdir(mode=0o700);registry=DocumentRegistry(registry_root,'owner');registry.register(MaterialRef.from_dict(ref),pdf,category='document')
 if stage_mode:marker('fixture-ref.json',ref)
 cell=dict(metadata['cf_cell'],document_id=doc);assert all(cell[k]==point[k] for k in point)
 repo=SQLiteRepository(server.store);save_revision(repo,doc,None,'r1',[cell]);job=begin_processing(repo,'public-job',doc,'r1');complete_sourced_processing(repo,'public-job',job['attempt'],doc,'r1',[dict(id='revenue',payload=dict(value=metadata['value'],currency=metadata['currency'],unit=metadata['unit'],period=metadata['year']),sources=[cell])])
del pdf
client=CoreClient(root/'host.sock');current={'generation':0};read_query=None;processing_query=None

def change():
 global read_query,processing_query
 gen=current['generation']+1;source=CoreSession(root/'host.sock').connect();sources.append(source)
 challenge=source.material_authority('challenge',{});payload=dict(challenge=challenge,materials=[ref],actions=['read']);native=source.material_authority('issue',dict(payload=payload,credential=signer.issue(event('public-ibm'),'material_issue',payload)))
 with server.notification_fence.hold():bindings.register(native,customer='customer',principal='owner',session='session',generation=gen,role='owner',authority=authority);current.update(selector=native['selector'],generation=gen)
 payload=dict(binding=native,material=ref,action='read',tool='parse_document',arguments={'material_ref':ref});issued=source.material_authority('begin',dict(payload=payload,credential=signer.issue(event('public-ibm'),'material_read',payload)));read_query=dict(ticket=issued['ticket'],binding=native,material=ref,action='read')
 principal={k:native[k] for k in ('owner','chat','profile','task')};principal['host']='synthetic-test-host'
 binding=dict(contract='MM-PROCESS/1',principal=principal,material_ref=ref,operation='parse_document',arguments_sha256=hashlib.sha256(b'public-pdf-extraction').hexdigest(),attempt_id='attempt-'+str(gen),store_epoch='epoch')
 approval=event('approval-'+str(gen),'Approve parsing this public report');payload=dict(binding=binding,allowed_actions=['release'],consent=dict(kind='explicit_processing_approval',event_id='approval-'+str(gen),action='parse_document'))
 issued=source.material_authority('processing_begin',dict(binding=binding,envelope=dict(payload=payload,credential=signer.issue(approval,'processing_issue',payload))));processing_query=dict(ticket=issued['ticket'],binding=binding,action='release')
 if stage_mode not in ('resume','complete'):
  client.call('enterprise_finance',dict(selector=native['selector'],operation='answer',args=dict(question='Revenue?',revision='r1')))
  service.register_original(native['selector'],document_id='doc',revision='r1',citation=point,material=ref,read_query=read_query,processing_query=processing_query,registry=registry)
 return dict(selector=native['selector'],generation=gen,customer='customer',session='session')
initial=change()
if stage_mode not in ('resume','complete'):
 seed=client.call('enterprise_meetings',dict(selector=current['selector'],operation='save_transcript',args=dict(transcript_id='t',expected_revision=0,segments=[dict(text='SYNTHETIC MEETING SEGMENT',start_ms=0,end_ms=1000)])));assert seed['payload']['revision']==1
if stage_mode in ('stage','resume'):
 original_call=service.call
 def observed_call(domain,request):
  result=original_call(domain,request)
  if (stage_mode,request.get('operation')) in (('stage','revise'),('resume','revision_resume')):
   marker(stage_mode+'-caller-returned.json',dict(pid=os.getpid(),operation=request['operation']))
  return result
 service.call=observed_call
if stage_mode=='resume':
 from contextlib import contextmanager
 import deploy.mimi_cli.enterprise_service as service_module
 from assisthub_core.enterprise_finance.answers import evidence_digest
 real_transaction=service_module._transaction
 @contextmanager
 def observe_commit(store):
  with real_transaction(store) as conn:yield conn
  if selector_calls and not (root/'commit-marker.json').exists():
   revision=store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(doc,)).fetchone()[0]
   row=store.conn.execute("SELECT job_key,attempt,state FROM finance_jobs WHERE document_id=? AND revision=?",(doc,revision)).fetchone()
   assert row and row[1]==1 and row[2]=='complete'
   digest=evidence_digest(SQLiteRepository(store).read_completed_evidence(doc,revision,row[0]))
   marker('commit-marker.json',dict(pid=os.getpid(),start=start,revision=revision,attempt=row[1],digest=digest,calls=len(selector_calls)))
   threading.Event().wait(120)
 service_module._transaction=observe_commit
def snapshot():
 for token,row in list(service._original_handles.items()):
  if not any(x[0]==token for x in observed):observed.append((token,row['stream'],row['stream'].fileno()))
 with server.store._lock:
  tasks=server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
  current_revision=server.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(doc,)).fetchone()[0]
  receipts=server.store.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0]
  jobs=server.store.conn.execute('SELECT revision,state FROM finance_jobs WHERE document_id=?',(doc,)).fetchall()
  attempts=server.store.conn.execute('SELECT j.revision,a.attempt,a.state FROM finance_attempts a JOIN finance_jobs j ON j.job_key=a.job_key WHERE j.document_id=?',(doc,)).fetchall()
 baseline=repo.read_revision(doc,'r1')
 return dict(tasks=tasks,active=len(service._original_handles),observed=[dict(fd=fd,closed=stream.closed) for _,stream,fd in observed],finance=dict(current_revision=current_revision,receipts=receipts,jobs=[list(x) for x in jobs],attempts=[list(x) for x in attempts],baseline=baseline))
def finance_state():
 # The edit table is keyed by customer only; answer/export tables
 # are scoped by the complete host tuple and lack a document column. Capture
 # their entire scoped rows rather than exclude a newly inserted wrong revision.
 scope=('customer','owner','session',current['generation']);document='customer:doc';edit_prefix=json.dumps(['customer'],ensure_ascii=False,separators=(',',':'))[:-1]+','
 queries={
  'documents':('SELECT * FROM finance_documents WHERE document_id=?',(document,)),
  'revisions':('SELECT * FROM finance_revisions WHERE document_id=?',(document,)),
  'edits':('SELECT * FROM finance_edit_receipts WHERE substr(request_key,1,?)=?',(len(edit_prefix),edit_prefix)),
  'jobs':('SELECT * FROM finance_jobs WHERE document_id=?',(document,)),
  'attempts':('SELECT * FROM finance_attempts WHERE job_key IN (SELECT job_key FROM finance_jobs WHERE document_id=?)',(document,)),
  'answers':('SELECT * FROM finance_answer_bindings WHERE customer=? AND principal=? AND session=? AND generation=?',scope),
  'exports':('SELECT * FROM finance_export_receipts WHERE customer=? AND principal=? AND session=? AND generation=?',scope),
 }
 tables={}
 with server.store._lock:
  for name,(sql,params) in queries.items():
   cursor=server.store.conn.execute(sql,params);columns=[x[0] for x in cursor.description];tables[name]=fingerprint_rows(columns,cursor.fetchall())
 return dict(scope=dict(customer=scope[0],principal=scope[1],session=scope[2],generation=scope[3],document_id=document,edit_key_scope='customer_all_documents',answer_export_scope='full_session_all_documents'),tables=tables)

def negatives(intent):
 from assisthub_core.core_protocol import CoreError
 def call(op,args,selector=None):return client.call('enterprise_finance',dict(selector=selector or current['selector'],operation=op,args=args))['payload']
 def opened():
  result=call('original_open',dict(document_id='doc',revision='r1',citation=point));row=service._original_handles[result['handle']];return result['handle'],row['stream']
 def rejected(op,args,selector=None):
  try:call(op,args,selector)
  except CoreError as e:return e.code
  raise AssertionError('expected Core denial')
 closed_fds=[]
 def closed(stream,fd):
  until=time.monotonic()+4
  while not stream.closed and time.monotonic()<until:time.sleep(.01)
  assert stream.closed
  try:os.fstat(fd)
  except OSError as exc:
   import errno
   assert exc.errno==errno.EBADF;closed_fds.append(fd)
  else:raise AssertionError('Core FD remains open')
 token,stream=opened();fd=stream.fileno();bad_range=rejected('original_read',dict(handle=token,offset=0,length=262145));wrong=rejected('original_read',dict(handle=token,offset=0,length=1),'wrong-selector');assert not stream.closed
 assert call('original_release',dict(handle=token))=={'released':True};closed(stream,fd)
 assert sources[-1].material_authority('check',read_query)=={'allowed':True};assert sources[-1].material_authority('processing_release',processing_query)=={'allowed':True}
 token,stream=opened();fd=stream.fileno();payload=dict(ticket=processing_query['ticket'],binding=processing_query['binding']);stop=event('stop-processing','/stop');sources[-1].material_authority('processing_revoke',dict(payload=payload,credential=signer.issue(stop,'processing_revoke',payload)));closed(stream,fd)
 change();token,stream=opened();fd=stream.fileno();sources[-1].close();closed(stream,fd)
 change();token,stream=opened();fd=stream.fileno();payload=dict(binding=sources_native());stop=event('stop-source','/stop');sources[-1].material_authority('revoke',dict(payload=payload,credential=signer.issue(stop,'material_revoke',payload)));closed(stream,fd)
 before=server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
 try:client.call('enterprise_meetings',dict(selector=current['selector'],operation='confirm_action',args=intent))
 except CoreError as e:revoked_denial=e.code
 else:raise AssertionError('revoked meeting intent accepted')
 assert server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]==before==1
 change();token,stream=opened();fd=stream.fileno();change();closed(stream,fd)
 return dict(range_denial=bad_range,wrong_selector_denial=wrong,explicit_close=True,read_and_processing_preserved=True,processing_revoke_closed=True,source_eof_closed=True,source_stop_closed=True,revoked_meeting_denial=revoked_denial,tasks_after_revocation=before,generation_replacement_closed=True,ebadf_observations=closed_fds,recovered_generation=current['generation'])
def sources_native():return read_query['binding']
def handle(op,args):
 if op=='info':return dict(pid=os.getpid(),start=start,initial=initial,material_ref=ref,stage=stage_mode,selector_calls=len(selector_calls),approval_hashes={k:hashlib.sha256(v.encode()).hexdigest() for k,v in dict(selector=current['selector'],read=read_query['ticket'],processing=processing_query['ticket']).items()},origins={name:sys.modules[name].__file__ for name in ('assisthub_core.server','assisthub_core.core_protocol','deploy.mimi_cli.enterprise_service')})
 if op=='intent':
  request_key=args.get('request_key')
  if set(args)!={'request_key'} or type(request_key) is not str or not 1<=len(request_key)<=256:raise ValueError('invalid request key')
  scoped=json.dumps(['customer',request_key],ensure_ascii=False,separators=(',',':'))
  with server.store._lock:row=server.store.conn.execute('SELECT request_json,receipt_json FROM finance_edit_receipts WHERE request_key=?',(scoped,)).fetchone()
  if row is None:raise ValueError('receipt missing')
  return dict(request=json.loads(row[0]),receipt=json.loads(row[1]))
 if op=='receipt':
  ident=args.get('export_id')
  if set(args)!={'export_id'} or type(ident) is not str or not 1<=len(ident)<=128:raise ValueError('invalid export id')
  with server.store._lock:rows=server.store.conn.execute('SELECT revision,payload,digest FROM finance_export_receipts WHERE export_id=?',(ident,)).fetchall()
  if len(rows)!=1:raise ValueError('receipt missing')
  revision,raw,digest=rows[0];raw=bytes(raw);return dict(export_id=ident,revision=revision,payload=base64.b64encode(raw).decode(),digest=digest,length=len(raw))
 if op=='policy_deny':authority.replace(AuthoritySnapshot('owner',False,()));return {'updated':True}
 if op=='policy_restore':authority.replace(AuthoritySnapshot('owner',True,grants));return {'updated':True}
 if op=='trace':return dict(pid=os.getpid(),stage=stage_mode,selector_calls=len(selector_calls))
 if op=='finance_state':return finance_state()
 if op=='snapshot':return snapshot()
 if op=='negatives':return negatives(args['intent'])
 if op=='transition':return change()
 if op=='permissions':return dict(read=sources[-1].material_authority('check',read_query),processing=sources[-1].material_authority('processing_release',processing_query))
 if op=='eof':sources[-1].close();return {'closed':True}
 if op=='shutdown':return {'stopping':True}
 raise ValueError('unknown operation')
def unique(pairs):
 out={}
 for k,v in pairs:
  if k in out:raise ValueError('duplicate key')
  out[k]=v
 return out
try:
 stream=control.makefile('rb');last=0
 while True:
  line=stream.readline(65537)
  if not line or len(line)>65536 or not line.endswith(b'\n'):break
  request=None
  try:
   request=json.loads(line,object_pairs_hook=unique,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
   if type(request) is not dict or set(request)!={'id','op','args'} or type(request['id']) is not int or request['id']!=last+1 or request['id']>1000000 or type(request['op']) is not str or type(request['args']) is not dict or (request['op']=='negatives' and set(request['args'])!={'intent'}) or (request['op']=='receipt' and set(request['args'])!={'export_id'}) or (request['op']=='intent' and set(request['args'])!={'request_key'}) or (request['op'] not in ('negatives','receipt','intent') and request['args']!={}):raise ValueError('invalid request')
   last=request['id'];result=handle(request['op'],request['args']);response=dict(id=last,ok=True,result=result)
  except Exception as exc:response=dict(id=request.get('id') if isinstance(request,dict) else None,ok=False,error=type(exc).__name__+': '+str(exc))
  encoded=(json.dumps(response,separators=(',',':'),allow_nan=False)+'\n').encode()
  if len(encoded)>65536:break
  control.sendall(encoded)
  if response['ok'] and request['op']=='shutdown':break
finally:
 for source in sources:source.close()
 server.stop();control.close();print('CORE_CHILD_STOPPED',os.getpid(),flush=True)
