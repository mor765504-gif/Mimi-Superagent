"""Synthetic trusted bootstrap for an actual serve() subprocess; no provider."""
import asyncio,hashlib,json,os,signal,sys,threading,time,traceback,subprocess
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
from assisthub_core.core_protocol import CoreClient,CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot,FencedAuthorityPort,Grant
from assisthub_core.server import serve
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
from deploy.mimi_cli.ui26_host import compose
from assisthub_core import schedule_reminders as sch

root=Path(sys.argv[1]);result_path=root/'result.json';key=b'x'*32
import assisthub_core.server as _server_module
import assisthub_core.schedule_admission as _admission_module
import deploy.mimi_cli.ui26_host as _host_module
for _module in (_server_module,_admission_module,_host_module):
 assert Path(_module.__file__).resolve().is_relative_to(root/'stage'/'app'),_module.__file__
identity={'authenticated':True,'principal':'owner','profile':'secretary-school','allowed_sessions':['session']}
class Source:
 def observe(self):return {'configured':True,'authorized':True,'healthy':True,'target':'bot','permissions':['receive'],'lifecycle_enabled':True}
class FakeExternalSender:
 is_connected=True;_ws=SimpleNamespace(closed=False)
 def __init__(self,ambiguous=False):self.calls=[];self.ambiguous=ambiguous
 async def _send_proactive_markdown(self,chat,content):
  self.calls.append((chat,content))
  if self.ambiguous:raise RuntimeError('synthetic unknown')
  return {'errcode':0,'headers':{'req_id':'fake-ack'}}
def event():return dict(sender='owner',chat='chat',profile='secretary-school',event_id='fixture-1',text='Read synthetic image')
def material():return dict(source_ref={'surface':'school-lark','event_id':'fixture-1'},revision='fixture-1',sha256=hashlib.sha256(b'synthetic').hexdigest(),mime='image/png',original_name=None,blob_ref='blob:school-media/'+('a'*64),fetched_at='2026-10-09T00:00:00Z',locators=[],kind='original')
def bootstrap(server):
 bindings=server.install_native_enterprise_bindings();store=server.store
 with store._lock:store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',('owner','secretary-school','wecom','bot',1,1));store.conn.commit()
 compose(server.services,lab_root=root,identity_for=lambda selector:identity,native_for=lambda i:None,u01_request=lambda *a:None,
  source_objects={('owner','secretary-school'):{'wecom':Source()}},source_grants={('owner','secretary-school'):{'wecom':{'read','receive','disconnect'}}},
  notification={'spool_dir':root/'spool','hermes_get':lambda _: {},'channels':{('owner','secretary-school'):{'fixture':{'label':'fixture','to':'chat:test','binding_target':'bot'}}}},
  schedule={'server':server,'notification_identity_for':lambda b,r:identity,'can_read':lambda i,e:i['principal']=='owner' and i['profile']=='secretary-school','channel_for':lambda b,p:'fixture','quiet_for':lambda _:None})
 authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,()),store.notification_fence)
 def drive():
  holder=None
  try:
   end=time.monotonic()+10
   while True:
    try:host=CoreClient(root/'host.sock');host.ping();break
    except Exception:
     if time.monotonic()>end:raise
     time.sleep(.05)
   holder=CoreSession(root/'host.sock').connect();challenge=holder.material_authority('challenge',{});p={'challenge':challenge,'materials':[material()],'actions':['read']}
   native=holder.material_authority('issue',{'payload':p,'credential':TurnSigner(key,owner='owner',chat='chat').issue(event(),'material_issue',p)})
   bindings.register(native,customer='customer',principal='owner',session='session',generation=1,role='owner',authority=authority)
   def queue(eid,adv):return host.call('ui26_schedule_reminders',{'selector':native['selector'],'operation':'queue','args':{'event_id':eid,'version':1,'advance_seconds':adv,'channel':'chat:test'}})
   def make(title):
    now=datetime.now(timezone.utc);start=now+timedelta(minutes=4)
    e=store.command('record_event',{'title':title,'starts_at':start.isoformat(),'ends_at':(start+timedelta(hours=1)).isoformat()},now)['event']
    return e
   def waitcount(n):
    end=time.monotonic()+10
    while time.monotonic()<end:
     with store._lock:rows=store.conn.execute('SELECT * FROM ui26_notifications ORDER BY rowid').fetchall()
     if len(rows)>=n and all(r['phase']=='published' and (root/'spool/new'/(r['outbox_id']+'.json')).exists() for r in rows if r['outbox_id'] not in sent):return rows
     time.sleep(.05)
    raise AssertionError('reservation timeout')
   def grant(rows):
    gs=tuple(Grant('customer','owner','owner','notification',r['outbox_id'],'notification.send',datetime.now(timezone.utc)+timedelta(hours=1),False) for r in rows)
    authority.replace(AuthoritySnapshot('owner',True,gs))
   def consume(sender):
    with patch.dict(os.environ,{'ASSISTHUB_CORE_HOST_SOCKET':str(root/'host.sock'),'ASSISTHUB_DB_PATH':str(root/'db')}):asyncio.run(OutboxConsumer(root/'spool',lambda:sender).process_once())
   sent=set();title='长😀'*2400;e=make(title);a=queue(e['event_id'],3600);b=queue(e['event_id'],1800)
   rows=waitcount(2);assert len(rows)==2 and {r['dedupe_key'] for r in rows}=={a['key'],b['key']}
   for row in rows:
    msg=json.loads((root/'spool/new'/(row['outbox_id']+'.json')).read_text());assert row['dedupe_key'] in msg['body']['content'] and len(msg['body']['content'])<=4000
   assert store.conn.execute('SELECT title FROM events WHERE event_id=?',(e['event_id'],)).fetchone()[0]==title
   grant(rows);sender=FakeExternalSender();consume(sender);assert len(sender.calls)==2
   for row in rows:
    receipt=json.loads((root/'spool/sent'/(row['outbox_id']+'.receipt.json')).read_text());assert receipt['status']=='sent' and receipt['remote_receipt_id']=='fake-ack'
   sent.update(r['outbox_id'] for r in rows);consume(sender);assert len(sender.calls)==2
   after=make('cancel after reservation');queue(after['event_id'],3600);rows=waitcount(3);last=rows[-1];store.command('cancel_event',{'event_id':after['event_id'],'expected_version':1},datetime.now(timezone.utc));grant(rows);consume(sender);assert len(sender.calls)==2 and json.loads((root/'spool/failed'/(last['outbox_id']+'.receipt.json')).read_text())['status']=='rejected';sent.add(last['outbox_id'])
   unknown=make('unknown');queue(unknown['event_id'],3600);rows=waitcount(4);mid=rows[-1]['outbox_id'];grant(rows);uncertain=FakeExternalSender(True);consume(uncertain);assert len(uncertain.calls)==1;consume(uncertain);assert len(uncertain.calls)==1
   assert json.loads((root/'spool/failed'/(mid+'.receipt.json')).read_text())['status']=='delivery_unknown'
   code='''import asyncio,json,sys\nfrom types import SimpleNamespace\nfrom deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer\nclass A:\n def __init__(self): self.is_connected=True;self._ws=SimpleNamespace(closed=False);self.calls=0\n async def _send_proactive_markdown(self,*args): self.calls+=1;return {'errcode':0,'headers':{'req_id':'unexpected'}}\na=A();asyncio.run(OutboxConsumer(sys.argv[1],lambda:a).process_once());print(json.dumps(a.calls))'''
   env={'PATH':'/usr/bin:/bin','TMPDIR':str(root),'PYTHONPATH':os.environ['PYTHONPATH'],'PYTHONDONTWRITEBYTECODE':'1',
        'PYTHONNOUSERSITE':'1','ASSISTHUB_CORE_HOST_SOCKET':str(root/'host.sock'),'ASSISTHUB_DB_PATH':str(root/'db')}
   restart=subprocess.run([sys.executable,'-B','-c',code,str(root/'spool')],env=env,cwd=root,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=10)
   assert restart.returncode==0,(restart.stdout,restart.stderr);assert json.loads(restart.stdout)==0
   before=make('cancel before queue');store.command('cancel_event',{'event_id':before['event_id'],'expected_version':1},datetime.now(timezone.utc));q=queue(before['event_id'],3600);assert q['status']=='stale' or q['status']=='inactive';assert len(rows)==4
   result_path.write_text(json.dumps({'ok':True,'protected':4,'normal_fake_acks':2,'cancel_after_fake_effects':0,'cancel_before':q['status'],'unknown_fake_attempts':1,'schema':store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]}))
  except BaseException:
   result_path.write_text(json.dumps({'ok':False,'error':traceback.format_exc()}))
  finally:
   if holder:holder.close()
   os.kill(os.getpid(),signal.SIGTERM)
 threading.Thread(target=drive,daemon=True).start()
serve(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=TurnVerifier(key,owner='owner',chat='chat'),trusted_host_setup=bootstrap)
