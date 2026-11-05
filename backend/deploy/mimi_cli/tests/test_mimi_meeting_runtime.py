import json, os, sys, tempfile, threading, unittest, uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError

@unittest.skipUnless(os.environ.get('MIMI_TEST_NATIVE_SOURCE') and (os.environ.get('MIMI_REAL_MODEL_TEST') or os.environ.get('MIMI_CONTROLLED_MEETING_TEST')), 'requires pinned Hermes and an explicit model test mode')
class ServedMeetingRuntime(unittest.TestCase):
 def test_real_api_adapter_c1_and_model(self):
  sys.path.insert(0,os.environ['MIMI_TEST_NATIVE_SOURCE']); self.addCleanup(lambda:sys.path.remove(os.environ['MIMI_TEST_NATIVE_SOURCE']))
  from hermes_state import SessionDB
  from gateway.config import PlatformConfig
  from gateway.platforms.api_server import APIServerAdapter
  from assisthub_core.server import CoreServer
  from assisthub_core.tools.authority import HostIdentity
  from assisthub_core.ui26_profiles import NativeReadback
  from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
  from deploy.mimi_cli.mimi_meeting_runtime import mount
  from server.shared.ui26_host import create_application
  from server.app import create_server
  from http.cookies import SimpleCookie
  import secrets
  token='meeting-test-token-0123456789abcdef'
  def verify(request):
   cookie=SimpleCookie();cookie.load(request.headers.get('Cookie',''));item=cookie.get('ui26_session')
   return 'live-owner' if item and secrets.compare_digest(item.value,token) else None
  controlled=os.environ.get('MIMI_CONTROLLED_MEETING_TEST')=='1'
  model_calls=[]
  if controlled:
   from unittest.mock import patch
   from run_agent import AIAgent
   from openai.types.chat import ChatCompletion
   import httpx
   def answer(agent,kwargs,**extra):
    self.assertEqual(agent.model,'deepseek-flash')
    self.assertEqual(agent.tools,[]);self.assertEqual(agent.valid_tool_names,set())
    model_calls.append(agent.model)
    text=json.dumps({'decisions':[],'disagreements':[],'unresolved':[],'actions':[{'text':'Send the synthetic notes','segment_indices':[0]}]})
    return ChatCompletion(id='controlled',created=1,model=agent.model,object='chat.completion',choices=[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':text}}])
   for name in ('_interruptible_api_call','_interruptible_streaming_api_call'):
    p=patch.object(AIAgent,name,answer);p.start();self.addCleanup(p.stop)
   p=patch.object(httpx.Client,'send',side_effect=AssertionError('external provider forbidden'));p.start();self.addCleanup(p.stop)
   cfg={'model':'deepseek-flash'}
  else:
   cfg=json.loads(Path('/tmp/mimi-real-provider-20261105/config.json').read_text())
   os.environ['DEEPSEEK_API_KEY']=Path(cfg['provider_key_file']).expanduser().read_text().strip()
  with tempfile.TemporaryDirectory(prefix='meeting-app-',dir='/private/tmp') as td:
   root=Path(td); account=str(uuid.uuid4()); owner=MimiEnterprise(root,'owner','default',account)
   core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=owner.material_turn_verifier)
   owner.bind_core(core);core.start();native=SessionDB(root/'native.db')
   adapter=APIServerAdapter(PlatformConfig(extra={'host':'127.0.0.1','port':18299,'key':'x'*32}));adapter._session_db=native
   kernel=SimpleNamespace(runner=SimpleNamespace(_session_db=native),adapter=adapter)
   identity=HostIdentity('owner','default',account,'shared',1);port=object();auth=dict(authenticated=True,principal='owner',profile='default')
   core.services.material_staging_dir=str(root/'stage');(root/'stage').mkdir(mode=0o700)
   options=owner.application_options(kernel,None,lambda:identity)
   profile=dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)
   app=create_application(core.services,root=Path(__file__).resolve().parents[4]/'frontend',identity_for=lambda _:auth,verify_session=verify,native_for=lambda _:None,selectors={('owner','default'):'live-owner'},profile_config=dict(scopes={('owner','default'):profile}),materials=dict(registry_root=root/'materials',allowed_mimes=['application/pdf']),**options)
   owner.bind_application(app)
   service=app.services['mimi_profiles'].services[('owner','default')]
   reservation=service.reserve('mimi','test');attempt=service.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
   route=service.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
   # Real API-created C1 sessions do not require gateway identity fields.
   sid=route['native_sid'];native.create_session(sid,'api_server',**({} if controlled else {'profile_name':'default'}))
   row=native.get_session(sid)
   self.assertFalse(row.get('session_key'));self.assertIsNone(row.get('user_id'))
   if controlled:self.assertIsNone(row.get('profile_name'))
   native.append_message(sid,'user','Please create a meeting transcript.')
   cleanup=mount(app,owner,kernel);http=create_server(app,0)
   base=http.RequestHandlerClass
   class FixturePage(base):
    def do_GET(self):
     if self.path != '/meeting-workspace-proof': return super().do_GET()
     page='''<!doctype html><html lang="en"><body><main id="app"></main><script type="module">
import {startEnterpriseProducer} from '/web/shell/enterprise.js';
const root=document.querySelector('#app'); const http=async(path,opt={})=>{const r=await fetch(path,{method:opt.method||'GET',headers:{'Content-Type':'application/json'},body:opt.body?JSON.stringify(opt.body):undefined});const data=await r.json();if(!r.ok)throw Error(data.error?.code||'request failed');return data};
startEnterpriseProducer({root,auth:{principal:'owner',profile:'default'},http,on:()=>()=>{},emit:()=>{}},{domains:['enterprise_meetings']});</script></body></html>'''
     self.send_bytes(200,page.encode(),'text/html; charset=utf-8')
   http.RequestHandlerClass=FixturePage
   thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
   def post(path,body):
    req=Request('http://127.0.0.1:'+str(http.server_port)+'/api/features/enterprise_meetings/'+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json','Cookie':'ui26_session='+token})
    with urlopen(req,timeout=120) as response:return json.load(response)
   try:
    with self.assertRaises(HTTPError) as unauth:
     urlopen('http://127.0.0.1:'+str(http.server_port)+'/api/features/enterprise_meetings/workspace',timeout=10)
    self.assertEqual(unauth.exception.code,401)
    seg={'text':'Alice: I will send the meeting notes to the team tomorrow.','start_ms':0,'end_ms':100}
    self.assertEqual(post('create',{'transcript_id':'meeting-1','segments':[seg]})['payload']['revision'],1)
    self.assertEqual(post('load',{'transcript_id':'meeting-1'})['payload']['segments'],[seg])
    original_get=native.get_session
    try:
     for field,value in (('user_id','foreign'),('profile_name','foreign'),('profile_name',''),('id','foreign'),('source','foreign')):
      native.get_session=lambda key,field=field,value=value:{**original_get(key),field:value}
      with self.assertRaises(HTTPError) as denied:post('minutes',{'transcript_id':'meeting-1','revision':1})
      self.assertEqual(denied.exception.code,403)
    finally:native.get_session=original_get
    if controlled:
     other=SessionDB(root/'other-native.db');adapter._session_db=other
     try:
      with self.assertRaises(HTTPError) as wrong_store:post('minutes',{'transcript_id':'meeting-1','revision':1})
      self.assertEqual(wrong_store.exception.code,403)
     finally:adapter._session_db=native;other.close()
     generation=owner._native['generation'];owner._native['generation']=generation+1
     try:
      with self.assertRaises(HTTPError) as stale:post('minutes',{'transcript_id':'meeting-1','revision':1})
      self.assertEqual(stale.exception.code,403)
     finally:owner._native['generation']=generation
     self.assertEqual(model_calls,[])
    view=post('minutes',{'transcript_id':'meeting-1','revision':1})['payload']; action=view['sections']['actions'][0]
    if controlled:
     self.assertEqual(model_calls,['deepseek-flash'])
     self.assertIsNone(original_get(sid).get('profile_name'))
    self.assertEqual(action['segmentIndexes'],[0]); minute={'text':action['text'].strip(),'sources':[{'transcript_id':'meeting-1','revision':1,**seg}]}
    draft={'idempotency_key':'meeting-key','minute':minute,'assignee':'owner','deadline':'2026-11-30'}
    post('confirm',draft)  # Simulate a response lost after the Core commit.
    receipt=post('receipt-by-key',{'idempotency_key':'meeting-key'});self.assertEqual(receipt['status'],'created')
    self.assertEqual(post('confirm',draft),receipt)
    self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
    with self.assertRaises(HTTPError) as foreign:post('load',{'transcript_id':'foreign'})
    self.assertEqual(foreign.exception.code,403)
    cleanup();cleanup=mount(app,owner,kernel)
    self.assertEqual(post('load',{'transcript_id':'meeting-1'})['payload']['revision'],1)
    self.assertEqual(post('receipt-by-key',{'idempotency_key':'meeting-key'}),receipt)
    if os.environ.get('MIMI_MEETING_BROWSER'):
     sys.path.insert(0,'/tmp/mimi-collab-verify-venv/lib/python3.13/site-packages')
     from playwright.sync_api import sync_playwright
     with sync_playwright() as play:
      browser=play.chromium.launch(headless=True,executable_path='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
      page=browser.new_page();page.context.add_cookies([{'name':'ui26_session','value':token,'url':'http://127.0.0.1:'+str(http.server_port)}]);page.goto('http://127.0.0.1:'+str(http.server_port)+'/meeting-workspace-proof')
      page.get_by_label('Transcript ID').fill('meeting-ui')
      page.get_by_label('Transcript text').fill('Alice: I will send the meeting notes to the team tomorrow.')
      page.get_by_role('button',name='Create transcript').click();page.get_by_text('Loaded',exact=True).wait_for()
      page.get_by_role('button',name='Save revision').click();page.get_by_text('Loaded',exact=True).wait_for()
      page.get_by_role('button',name='Generate minutes').click();page.get_by_text('Minutes generated',exact=True).wait_for(timeout=90000)
      page.get_by_label('Assignee').fill('owner');page.get_by_label('Deadline').fill('2026-11-30')
      page.get_by_role('button',name='Review task').click();page.get_by_role('button',name='Confirm task').click()
      page.get_by_text('Task created. Receipt:',exact=False).wait_for(timeout=20000)
      page.reload();page.get_by_role('button',name='Open transcript').click()
      page.get_by_role('button',name='Check receipt').click();page.get_by_text('Task created. Receipt:',exact=False).wait_for(timeout=20000)
      page.get_by_label('Transcript text').fill('Unsaved synthetic draft')
      page.evaluate("document.documentElement.lang='zh';document.dispatchEvent(new Event('mimi:language'))")
      self.assertEqual(page.get_by_label('转录文本').input_value(),'Unsaved synthetic draft')
      page.evaluate("document.documentElement.lang='en';document.dispatchEvent(new Event('mimi:language'))")
      self.assertEqual(page.get_by_label('Transcript text').input_value(),'Unsaved synthetic draft')
      page.reload();page.get_by_role('button',name='Open transcript').click()
      page.get_by_text('Loaded',exact=True).wait_for()
      self.assertEqual(page.get_by_label('Transcript text').input_value(),'Unsaved synthetic draft')
      self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],2)
      browser.close()
    import hashlib
    from assisthub_core.enterprise_meetings.action_repository import encode
    proposal=hashlib.sha256(encode(['meeting-1',1,action]).encode()).hexdigest()
    app.services['meeting_workspace'].admission.revoke(auth,'meeting_action',proposal,'write')
    # Rebuild the App, Core, C1 and native SessionDB using the same private state.
    cleanup();http.shutdown();http.server_close();thread.join();owner.close();native.close();core.stop()
    owner=MimiEnterprise(root,'owner','default',account)
    core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=owner.material_turn_verifier)
    owner.bind_core(core);core.start();native=SessionDB(root/'native.db')
    adapter=APIServerAdapter(PlatformConfig(extra={'host':'127.0.0.1','port':18299,'key':'x'*32}));adapter._session_db=native
    kernel=SimpleNamespace(runner=SimpleNamespace(_session_db=native),adapter=adapter)
    core.services.material_staging_dir=str(root/'stage')
    options=owner.application_options(kernel,None,lambda:identity)
    app=create_application(core.services,root=Path(__file__).resolve().parents[4]/'frontend',identity_for=lambda _:auth,verify_session=verify,native_for=lambda _:None,selectors={('owner','default'):'live-owner'},profile_config=dict(scopes={('owner','default'):profile}),materials=dict(registry_root=root/'materials',allowed_mimes=['application/pdf']),**options)
    owner.bind_application(app);cleanup=mount(app,owner,kernel)
    http=create_server(app,0);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
    self.assertEqual(post('load',{'transcript_id':'meeting-1'})['payload']['revision'],1)
    self.assertEqual(post('receipt-by-key',{'idempotency_key':'meeting-key'}),receipt)
    with self.assertRaises(HTTPError) as revoked:post('confirm',draft)
    self.assertEqual(revoked.exception.code,403)
    self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],2 if os.environ.get('MIMI_MEETING_BROWSER') else 1)
    if controlled:
     current_service=app.services['mimi_profiles'].services[('owner','default')]
     current_route=current_service._public(current_service._resolve(sid))
     current_service.revoke(port,current_route['route_id'],current_route['revision'])
     with self.assertRaises(HTTPError) as revoked_c1:post('minutes',{'transcript_id':'meeting-1','revision':1})
     self.assertEqual(revoked_c1.exception.code,403)
     self.assertEqual(model_calls,['deepseek-flash'])
   finally:
    cleanup();http.shutdown();http.server_close();thread.join();owner.close();native.close();core.stop()
