import base64,hashlib,unittest
from server.app import App,Request,Response
from server.shared.transport import ApiError
from server.features.enterprise_finance.feature import HostFinance,register
from server.features.enterprise_access.feature import HostAccess
PDF=b'%PDF-1.4\nsynthetic controlled fixture\n%%EOF\n'
AUTH={'authenticated':True,'principal':'p','profile':'profile'}
class Viewer(unittest.TestCase):
 def setUp(self):
  self.context=dict(version='enterprise-context/1',customer_id='c',principal_id='p',session_id='s',generation=1,capabilities=dict(finance='available',meetings='unconfigured',browser='unconfigured'))
  self.calls=[]
  def host(domain,request):
   if domain=='enterprise_access':return self.context.copy()
   op=request['operation'];args=request['args'];self.calls.append((op,args))
   if op=='original_open':p=dict(handle='core-secret',document_id='d',revision='r1',locator=dict(kind='page',page=2),mime='application/pdf',size=len(PDF),sha256=hashlib.sha256(PDF).hexdigest(),expires_in_s=60)
   elif op=='original_read':
    b=PDF[args['offset']:args['offset']+args['length']];p=dict(handle='core-secret',offset=args['offset'],data_base64=base64.b64encode(b).decode(),total_bytes=len(PDF),eof=args['offset']+len(b)==len(PDF))
   elif op=='original_release':p={'released':True}
   else:raise ValueError('unexpected operation')
   return dict(version='c-f/1.0',outcome='success',reason=None,payload=p)
  self.app=App(services={'enterprise_finance':HostFinance(host,lambda a:'trusted'), 'enterprise_access':HostAccess(host,lambda a:'trusted')});self.app.set_auth_provider(lambda _:AUTH);register(self.app)
 def test_open_read_close_no_core_handle(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4))
  _,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  self.assertNotIn('handle',opened);vid=opened['viewer_id']
  _,result=self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['262144']},{}))
  self.assertIsInstance(result,Response);self.assertEqual(result.body,PDF)
  self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':vid}));self.assertEqual(self.calls[-1][0],'original_release')

class Negative(Viewer):
 def test_wrong_generation_rejects_and_range_is_bounded(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body));vid=opened['viewer_id']
  with self.assertRaises(ApiError) as invalid:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['262145']},{}))
  self.assertEqual(invalid.exception.status,400)
  with self.assertRaises(ApiError) as body_error:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['4']},{},body=b'forged'))
  self.assertEqual(body_error.exception.status,400)
  self.context['generation']=2
  with self.assertRaises(ApiError) as stale:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['4']},{}))
  self.assertEqual(stale.exception.status,403);self.assertFalse(any(op=='original_read' for op,args in self.calls))
 def test_anonymous_and_unknown_scope_denied(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body));vid=opened['viewer_id']
  self.app.auth_provider=lambda _:None
  with self.assertRaises(ApiError) as anon:self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':vid}))
  self.assertEqual(anon.exception.status,401)
  self.app.auth_provider=lambda _:dict(authenticated=True,principal='p',profile='other')
  with self.assertRaises(ApiError) as denied:self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':vid}))
  self.assertEqual(denied.exception.status,403)
  self.app.auth_provider=lambda _:AUTH
  _,read=self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['4']},{}));self.assertEqual(read.body,PDF[:4])
  _,closed=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':vid}));self.assertTrue(closed['released'])

class Races(Viewer):
 def test_late_read_is_not_released_after_scope_change(self):
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body));vid=opened['viewer_id']
  original=self.app.services['enterprise_finance'].host_call
  def mutate(domain,request):
   value=original(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_read':self.context['generation']=2
   return value
  self.app.services['enterprise_finance'].host_call=mutate
  with self.assertRaises(ApiError) as denied:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[vid],'offset':['0'],'length':['4']},{}))
  self.assertEqual(denied.exception.status,403)
 def test_optional_original_operation_flags_are_projected(self):
  from server.features.enterprise_access.feature import _project
  context=dict(self.context,operations={'original_open':'available','original_read':'unconfigured','original_release':'paused'})
  self.assertEqual(_project(context,AUTH)['operations'],context['operations'])


class MoreRaces(Viewer):
 def test_late_open_releases_stale_core_capability(self):
  original=self.app.services['enterprise_finance'].host_call
  def mutate(domain,request):
   value=original(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_open':self.context['generation']=2
   return value
  self.app.services['enterprise_finance'].host_call=mutate
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4))
  with self.assertRaises(ApiError) as denied:self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  self.assertEqual(denied.exception.status,403);self.assertEqual(self.calls[-1][0],'original_release')
 def test_host_denial_is_403_and_never_returns_bytes(self):
  original=self.app.services['enterprise_finance'].host_call
  def deny(domain,request):
   if domain=='enterprise_finance' and request['operation']=='original_read':return dict(version='c-f/1.0',outcome='denial',reason='revoked',payload=None)
   return original(domain,request)
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body));self.app.services['enterprise_finance'].host_call=deny
  with self.assertRaises(ApiError) as denied:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[opened['viewer_id']],'offset':['0'],'length':['4']},{}))
  self.assertEqual(denied.exception.status,403);self.assertEqual(self.calls[-1][0],'original_release')
 def test_close_reports_release_failure_without_claiming_host_release(self):
  original=self.app.services['enterprise_finance'].host_call
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  def fail(domain,request):
   if domain=='enterprise_finance' and request['operation']=='original_release':raise RuntimeError('offline')
   return original(domain,request)
  self.app.services['enterprise_finance'].host_call=fail
  _,result=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':opened['viewer_id']}));self.assertEqual(result,{'closed':True,'released':False})



class PartialRead(Viewer):
 def test_partial_range_returns_exact_bytes(self):
  original=self.app.services['enterprise_finance'].host_call
  def partial(domain,request):
   if domain=='enterprise_finance' and request['operation']=='original_read':
    request=dict(request,args=dict(request['args'],length=min(request['args']['length'],3)))
   return original(domain,request)
  self.app.services['enterprise_finance'].host_call=partial
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  _,response=self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[opened['viewer_id']],'offset':['0'],'length':['20']},{}));self.assertEqual(response.body,PDF[:3]);self.assertEqual(response.headers['Content-Range'],f'bytes 0-2/{len(PDF)}')
  self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':opened['viewer_id']}))


class StrictShapes(Viewer):
 def test_boolean_locator_and_nonboolean_release_rejected(self):
  original=self.app.services['enterprise_finance'].host_call
  def boolean_page(domain,request):
   value=original(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_open':value['payload']['locator']['page']=True
   return value
  self.app.services['enterprise_finance'].host_call=boolean_page
  body=dict(document_id='d',revision='r1',citation=dict(page=1,table=1,row=3,column=4))
  with self.assertRaises(ApiError) as invalid:self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  self.assertEqual(invalid.exception.status,502);self.assertEqual(self.calls[-1][0],'original_release')
  self.app.services['enterprise_finance'].host_call=original;body['citation']['page']=2;_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  def bad_release(domain,request):
   result=original(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_release':result['payload']['released']=1
   return result
  self.app.services['enterprise_finance'].host_call=bad_release
  _,result=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':opened['viewer_id']}));self.assertFalse(result['released'])

class Expiry(Viewer):
 def test_idle_expiry_releases_handle(self):
  import time
  original=self.app.services['enterprise_finance'].host_call
  def short(domain,request):
   result=original(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_open':result['payload']['expires_in_s']=1
   return result
  self.app.services['enterprise_finance'].host_call=short
  body=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4));_,opened=self.app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body))
  deadline=time.monotonic()+3
  while not any(op=='original_release' for op,args in self.calls) and time.monotonic()<deadline:time.sleep(.02)
  self.assertTrue(any(op=='original_release' for op,args in self.calls))
  with self.assertRaises(ApiError) as denied:self.app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[opened['viewer_id']],'offset':['0'],'length':['4']},{}))
  self.assertEqual(denied.exception.status,403)

def browser_fixture():
 import json,os,queue,sys,tempfile,threading,time,subprocess,shutil
 from pathlib import Path
 from server.app import create_server
 from server.features.enterprise_access.feature import register as access_register
 root=Path(os.environ['D03_UI_ROOT']).resolve()
 sys.path.insert(0,str(root/'tests/features/mcp_lifecycle'))
 from fixture_support import chrome_binary, output_directory
 chrome_executable=chrome_binary()
 if os.environ.get('MCP_OUT'):out=output_directory()
 else:
  baseout=root/'work/d03/I-U/epoch7/viewer107';baseout.mkdir(parents=True,exist_ok=True);out=Path(tempfile.mkdtemp(prefix='browser-',dir=baseout))
 print('VIEWER_EVIDENCE_DIR',out,flush=True)
 # Synthetic, generated, two-page PDF; padding forces multiple bounded reads.
 objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>',b'<< /Length 61 >>\nstream\nBT /F1 18 Tf 50 700 Td (SYNTHETIC PAGE ONE) Tj ET           \nendstream',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>',b'<< /Length 61 >>\nstream\nBT /F1 18 Tf 50 700 Td (SYNTHETIC PAGE TWO) Tj ET           \nendstream',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
 data=bytearray(b'%PDF-1.4\n'); offsets=[0]
 for i,obj in enumerate(objects,1):offsets.append(len(data));data.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
 xref=len(data);data.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
 for value in offsets[1:]:data.extend(f'{value:010d} 00000 n \n'.encode())
 data.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode());data.extend(b'%synthetic-padding\n'*15000);pdf=bytes(data);digest=hashlib.sha256(pdf).hexdigest()
 from io import BytesIO
 import pdfplumber
 with pdfplumber.open(BytesIO(pdf)) as parsed:
  assert len(parsed.pages)==2 and 'SYNTHETIC PAGE TWO' in parsed.pages[1].extract_text()
 print('SYNTHETIC_PDF_PARSER_PAGE_2_OK',flush=True)
 state={'generation':1,'reads':[],'releases':0};watches=[]
 ops={name:'available' for name in ('list_materials','get_revision','answer','original_open','original_read','original_release')}
 def context():return dict(version='enterprise-context/1',customer_id='c',principal_id='p',session_id='s',generation=state['generation'],capabilities=dict(finance='available',meetings='unconfigured',browser='unconfigured'),operations=ops.copy(),permissions={'finance':{name:True for name in ops},'meetings':{}})
 class Watch:
  def __init__(self):self.q=queue.Queue();self.epoch='fixture-'+str(state['generation']);self.q.put(dict(version='enterprise-watch/1',type='snapshot',stream_epoch=self.epoch,sequence=0,context=context()));watches.append(self)
  def next_frame(self):
   value=self.q.get(timeout=310)
   if value is None:raise EOFError()
   return value
  def close(self):self.q.put(None)
 def host(domain,request):
  if domain=='enterprise_access':return context()
  op=request['operation'];a=request['args']
  if op=='list_materials':payload=[dict(document_id='d',revision='r1',title='Synthetic PDF statement')]
  elif op=='get_revision':payload=dict(document_id='d',revision='r1',cells=[dict(document_id='d',revision='r1',page=2,table=1,row=3,column=4,text='synthetic 42',verification_status='unverified')])
  elif op=='answer':payload=dict(revision='r1',answer='SYNTHETIC ANSWER 42',citations=[dict(document_id='d',revision='r1',page=2,table=1,row=3,column=4,text='synthetic 42',verification_status='unverified')])
  elif op=='original_open':
   if a!=dict(document_id='d',revision='r1',citation=dict(page=2,table=1,row=3,column=4)):raise PermissionError()
   payload=dict(handle='private-core-handle',document_id='d',revision='r1',locator=dict(kind='page',page=2),mime='application/pdf',size=len(pdf),sha256=digest,expires_in_s=60)
  elif op=='original_read':
   if a['handle']!='private-core-handle':raise PermissionError()
   offset,length=a['offset'],a['length'];part=pdf[offset:offset+length];state['reads'].append([offset,length]);payload=dict(handle=a['handle'],offset=offset,data_base64=base64.b64encode(part).decode(),total_bytes=len(pdf),eof=offset+len(part)==len(pdf))
  elif op=='original_release':state['releases']+=1;payload={'released':True}
  else:raise ValueError('unconfigured fixture operation')
  return dict(version='c-f/1.0',outcome='success',reason=None,payload=payload)
 access=HostAccess(host,lambda auth:'server-selector',watch_factory=lambda selector:Watch(),poll_wait=.5)
 app=App(root=root,services={'enterprise_access':access,'enterprise_finance':HostFinance(host,lambda auth:'server-selector')});app.set_auth_provider(lambda _:dict(authenticated=True,principal='p',profile='profile'));access_register(app);register(app)
 http=create_server(app,0);base=http.RequestHandlerClass
 html=(root/'index.html').read_text().replace('</body>','<button id="fixture-invalidate" style="position:fixed;bottom:4px;left:4px;z-index:100">SYNTHETIC WATCH CHANGE</button><script>document.getElementById("fixture-invalidate").onclick=()=>fetch("/fixture-invalidate");</script></body>')
 class Handler(base):
  def do_GET(self):
   if self.path=='/':self.send_bytes(200,html.encode(),'text/html; charset=utf-8')
   elif self.path=='/fixture-meta':self.send_bytes(200,json.dumps({'size':len(pdf),'sha256':digest,'reads':state['reads'],'releases':state['releases']}).encode(),'application/json')
   elif self.path=='/fixture-invalidate':
    old=state['generation'];state['generation']+=1
    for w in list(watches):w.q.put(dict(version='enterprise-watch/1',type='invalidate',stream_epoch='fixture-'+str(old),sequence=1,reason='binding_changed'))
    self.send_bytes(200,b'{}','application/json')
   else:super().do_GET()
 http.RequestHandlerClass=Handler;thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
 with tempfile.TemporaryDirectory(prefix='viewer107-',dir='/tmp') as tmp:
  work=Path(tmp);chrome=None;log=None
  try:
   log=(work/'chrome.log').open('w');chrome=subprocess.Popen([chrome_executable,'--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(work/'profile'),f'http://127.0.0.1:{http.server_port}/'],stdout=log,stderr=log)
   portfile=work/'profile/DevToolsActivePort'
   for _ in range(200):
    if portfile.is_file():break
    if chrome.poll() is not None:raise RuntimeError('Chrome exited')
    time.sleep(.05)
   if not portfile.is_file():raise RuntimeError('Chrome timeout')
   proc=subprocess.run(['node',str(root/'tests/features/enterprise_finance/original_viewer.test.mjs'),'--browser',portfile.read_text().splitlines()[0],str(work),str(http.server_port)],capture_output=True,text=True,timeout=80)
   print(proc.stdout,end='',flush=True);print(proc.stderr,end='',file=sys.stderr,flush=True)
   if proc.returncode:raise RuntimeError('browser fixture failed')
   print('SYNTHETIC_PDF_BYTES',len(pdf),'SHA256',digest,'READS',state['reads'],'RELEASES',state['releases'],flush=True)
  finally:
   if chrome is not None:
    try:chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:
     chrome.terminate()
     try:chrome.wait(timeout=5)
     except subprocess.TimeoutExpired:chrome.kill();chrome.wait(timeout=5)
   if log:log.close()
   access.close();http.shutdown();http.server_close();thread.join()
   for name in ('viewer-before.png','viewer-citation.png','viewer-watch-closed.png','viewer-after.png','viewer-failure.png','viewer-result.json'):
    if (work/name).exists():
     with (work/name).open('rb') as source,(out/name).open('xb') as dest:shutil.copyfileobj(source,dest)
     (out/name).chmod(0o600)
if __name__=='__main__':
 import os
 if os.environ.get('D03_ORIGINAL_BROWSER')=='1':browser_fixture()
 else:unittest.main()
