"""Explicit public-PDF local proof; synthetic identity and approval, real Core/UI."""
import hashlib,importlib.util,json,os,re,socket,subprocess,sys,tempfile,threading,time
from datetime import datetime,timezone
from pathlib import Path

def make_output(explicit,base):
 if explicit is not None:
  if not str(explicit) or not Path(explicit).is_absolute():raise ValueError('D03_PUBLIC_FINANCIAL_OUT must be absolute and new')
  path=Path(explicit);path.mkdir(mode=0o700);return path
 base.mkdir(mode=0o700,parents=True,exist_ok=True);return Path(tempfile.mkdtemp(prefix='run-',dir=base))

def visible_context(path):
 import pdfplumber
 digest=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(262144),b''):digest.update(block)
 with pdfplumber.open(path) as f:
  page=f.pages[43]; words=page.crop((0,0,page.width, min(page.height,360))).extract_words();lines=[]
  for word in sorted(words,key=lambda w:(w['top'],w['x0'])):
   row=next((x for x in lines if abs(x[0]['top']-word['top'])<2),None)
   if row is None:row=[];lines.append(row)
   row.append(word)
  lines=[sorted(x,key=lambda w:w['x0']) for x in lines];text=[' '.join(w['text'] for w in row) for row in lines]
  if not any('Consolidated Income Statement' in line for line in text):raise ValueError('visible page statement title missing')
  if not any('($ in millions except per share amounts)' in line for line in text):raise ValueError('visible USD million context missing')
  header=next(row for row in lines if all(any(w['text']==y for w in row) for y in ('2025','2024','2023')))
  year=next(w for w in header if w['text']=='2025');line=next(row for row in lines if len(row)>2 and row[0]['text']=='Total' and row[1]['text']=='revenue')
  candidates=[w for w in line if re.fullmatch(r'[\d,]+',w['text'])];value=min(candidates,key=lambda w:abs(w['x1']-year['x1']))
  revenue_index=next(i for i,row in enumerate(lines) if len(row)==1 and row[0]['text']=='Revenue');total_index=lines.index(line)
  data_rows=[row for row in lines[revenue_index+1:total_index+1] if any(re.fullmatch(r'[\d,]+',w['text']) for w in row)]
  years=sorted((w for w in header if w['text'] in ('2025','2024','2023')),key=lambda w:w['x0'])
  return dict(page=44,table=1,row=len(data_rows),column=years.index(year)+1,year=year['text'],currency='USD',unit='million',raw_value=value['text'],value=value['text'].replace(',',''),size=path.stat().st_size,sha256=digest.hexdigest(),page_count=len(f.pages),bbox=[value[k] for k in ('x0','top','x1','bottom')],method='pdfplumber visible top region; first statement; 1-based numeric data rows after Revenue header, year columns left to right',source_line=' '.join(w['text'] for w in line))

def require_same_material(expected, current):
 if type(expected) is not dict or type(current) is not dict or expected!=current:
  raise ValueError('restarted host material identity changed')

def fingerprint_rows(columns, rows):
 # Preserve all column names, SQL scalar types and content; blobs are hashed, not exposed.
 def scalar(v):
  if v is None:return ['null']
  if isinstance(v,bytes):return ['blob',len(v),hashlib.sha256(v).hexdigest()]
  if type(v) is int:return ['int',str(v)]
  if type(v) is float:return ['float',v.hex()]
  if type(v) is str:return ['text',v]
  raise TypeError('unsupported SQL cell type')
 normalized=sorted(json.dumps([scalar(v) for v in row],ensure_ascii=False,separators=(',',':')) for row in rows)
 data=json.dumps({'columns':list(columns),'rows':normalized},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
 return {'count':len(normalized),'sha256':hashlib.sha256(data).hexdigest()}

def revision_selection(cells, point, currency, unit, period):
 # Controlled semantic selection only; the actual Core producer derives the value.
 matches=[c for c in cells if all(c[k]==v for k,v in point.items())]
 if len(matches)!=1:raise ValueError('expected one selected source cell')
 return [dict(id='revenue',cell=dict(point),currency=currency,unit=unit,period=period)]

def extract_pdf(path):
 # Visible text geometry corroborates financial context; locator and text come only from the product parser.
 from adapters.enterprise_finance.pdf_parser import PDFFinancialParser, PDFSource
 import adapters.enterprise_finance.pdf_parser as parser_module
 context=visible_context(path)
 raw=path.read_bytes()
 parsed=PDFFinancialParser().parse('doc','r1',PDFSource(raw,(44,)))
 candidates=[c for c in parsed.cells if c.text.strip().replace(',','')=='67535']
 if len(candidates)!=1:raise ValueError('expected one product parser revenue candidate')
 selected=candidates[0];cf=selected.to_cf_cell();box=selected.bbox
 if cf['page']!=44 or cf['verification_status']!='unverified' or box is None:raise ValueError('invalid parser candidate')
 if any(c.bbox is None or not (0<=c.bbox[0]<=c.bbox[2]<=594 and 0<=c.bbox[1]<=c.bbox[3]<=774) for c in parsed.cells):raise ValueError('parser produced off-page cell')
 visual=context['bbox']
 if not (box[0]<=visual[0] and box[1]<=visual[1]+1 and box[2]>=visual[2] and box[3]>=visual[3]-1):raise ValueError('parser cell does not cover visible 2025 revenue value')
 if selected.text.strip()!=context['raw_value'] or context['year']!='2025':raise ValueError('parser text does not match visible revenue context')
 return dict(context,**{k:cf[k] for k in ('page','table','row','column')},raw_value=cf['text'],cf_cell=cf,parser_bbox=list(box),parser_module=parser_module.__file__,parser_sha256=hashlib.sha256(Path(parser_module.__file__).read_bytes()).hexdigest(),parser_cell_count=len(parsed.cells),method='PDFFinancialParser.to_cf_cell; pdfplumber visible text cross-check only')

def verify_legacy(app,control,extraction,approved_intent,dest):
 from server.app import Request
 from server.shared.transport import ApiError
 body=dict(document_id='doc',revision='r1',citation={k:extraction[k] for k in ('page','table','row','column')})
 _,opened=app.handle(Request('POST','/api/features/enterprise_finance/viewer/open',{}, {},body));viewer=opened['viewer_id']
 def denied(request,expected):
  try:app.handle(request)
  except ApiError as error:
   if error.status==expected:return expected
   raise
  raise AssertionError('expected HTTP denial')
 invalid=denied(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[viewer],'offset':['0'],'length':['262145']},{}),400)
 app.auth_provider=lambda _:dict(authenticated=True,principal='owner',profile='other')
 wrong=denied(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[viewer],'offset':['0'],'length':['1']},{}),403)
 app.auth_provider=lambda _:None
 anonymous=denied(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[viewer],'offset':['0'],'length':['1']},{}),401)
 app.auth_provider=lambda _:dict(authenticated=True,principal='owner',profile='secretary-school')
 _,valid=app.handle(Request('GET','/api/features/enterprise_finance/viewer/read',{'viewer_id':[viewer],'offset':['0'],'length':['5']},{}));assert valid.body==b'%PDF-'
 _,result=app.handle(Request('POST','/api/features/enterprise_finance/viewer/close',{}, {},{'viewer_id':viewer}));assert result['released']
 assert approved_intent;negatives=control.call('negatives',{'intent':approved_intent});negative_evidence=dict(ui_wrong_profile=wrong,ui_unauthenticated=anonymous,ui_oversize=invalid,owner_read_after_denials=True,core=negatives)
 (dest/'negative-result.json').write_text(json.dumps(negative_evidence,indent=2));print('ACTUAL_NEGATIVES',json.dumps(negative_evidence),flush=True)

def main():
 ui=Path(os.environ['D03_UI_ROOT']).resolve();backend=Path(os.environ['D03_BACKEND_ROOT']).resolve();dest=make_output(os.environ.get('D03_PUBLIC_FINANCIAL_OUT'),ui/'work/d03/I-U/epoch8/recovery162');print('ACTUAL_EVIDENCE_DIR',dest,flush=True)
 asset=os.environ.get('D03_PUBLIC_FINANCIAL_PDF')
 if not asset or not Path(asset).is_absolute() or not Path(asset).is_file():raise SystemExit('D03_PUBLIC_FINANCIAL_PDF must name an existing absolute PDF')
 sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
 extraction=extract_pdf(Path(asset));(dest/'extraction.json').write_text(json.dumps(extraction,indent=2));(dest/'extraction.json').chmod(0o600);print('PUBLIC_PDF_EXTRACTION',json.dumps(extraction),flush=True)
 sys.path[:0]=[str(ui),str(backend),str(backend/'core')]
 from assisthub_core.core_protocol import CoreClient,EnterpriseWatchClient
 from server.app import App,create_server
 from server.features.enterprise_access.feature import HostAccess,register as access_register
 from server.features.enterprise_finance.feature import HostFinance,register as finance_register
 spec=importlib.util.spec_from_file_location('process103',ui/'tests/integration/fixtures/d03_native_watch_process_fixture.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
 root=Path(tempfile.mkdtemp(prefix='d03-p109-',dir=os.environ['TMPDIR'])).resolve();root.chmod(0o700);(root/'extraction.json').write_text(json.dumps(extraction));print('PRIVATE_RUNTIME_ROOT',root,flush=True)
 control=None;http=None;thread=None;chrome=None;cleanup=None;child_log=None;chrome_log=None
 try:
  child_logs=[]
  def launch(stage):
   parent,child=socket.socketpair();path=dest/('core-'+(stage or 'normal')+'.log');log=path.open('x');path.chmod(0o600);child_logs.append(log)
   try:
    env=dict(os.environ,D03_RECOVERY_STAGE=stage,PYTHONDONTWRITEBYTECODE='1')
    proc=subprocess.Popen([sys.executable,'-B',str(Path(__file__).with_name('d03_public_financial_core_child.py')),str(root),str(child.fileno())],pass_fds=(child.fileno(),),stdin=subprocess.DEVNULL,stdout=log,stderr=log,env=env)
   finally:child.close()
   ctl=mod.Control(parent,proc);data=ctl.call('info');assert data['pid']==proc.pid and proc.pid!=os.getpid();return ctl,data
  control,info=launch('stage' if os.environ.get('D03_FINANCE_RECOVERY')=='1' else '');proc=control.process;initial_material_ref=info['material_ref']
  hashes={p:hashlib.sha256((backend/p).read_bytes()).hexdigest() for p in ('deploy/mimi_cli/enterprise_service.py','deploy/mimi_cli/enterprise_native_context.py','core/assisthub_core/core_protocol.py','adapters/enterprise_finance/pdf_parser.py','core/assisthub_core/enterprise_finance/parsing.py','core/assisthub_core/enterprise_finance/repository.py','core/assisthub_core/server.py')}
  print('ACTUAL_PIDS',json.dumps({'core':proc.pid,'ui':os.getpid(),'child_start':info['start'],'origins':info['origins'],'hashes':hashes}),flush=True)
  (dest/'identity.json').write_text(json.dumps(dict(core=proc.pid,ui=os.getpid(),child_start=info['start'],origins=info['origins'],hashes=hashes,initial_approval_hashes=info['approval_hashes'],ui_hashes={p:hashlib.sha256((ui/p).read_bytes()).hexdigest() for p in ('server/features/enterprise_access/feature.py','server/features/enterprise_finance/feature.py','web/shell/enterprise.js','web/features/enterprise_finance/materials.js','web/features/enterprise_finance/review.js')},material_ref=info['material_ref'],parser_cf_cell=extraction['cf_cell'],parser_bbox=extraction['parser_bbox']),indent=2));(dest/'identity.json').chmod(0o600)
  initial_approval_hashes=info['approval_hashes'];client=CoreClient(root/'host.sock');current=info['initial'];guard=threading.Lock();terminals=[];reads=[];approved_intent={}
  def getselector(auth):
   with guard:return current['selector'] if auth.get('principal')=='owner' and auth.get('profile')=='secretary-school' else None
  def call(domain,request):
   response=client.call(domain,request)
   if domain=='enterprise_finance' and request['operation']=='original_read':reads.append({'offset':request['args']['offset'],'length':request['args']['length']})
   return response
  class AuditedAccess(HostAccess):
   def poll_watch(self,*args):
    frame=super().poll_watch(*args)
    if frame.get('type')=='invalidate':terminals.append({'reason':frame['reason'],'sequence':frame['sequence']});print('ACTUAL_WATCH_TERMINAL',frame['reason'],frame['sequence'],flush=True)
    return frame
  access=AuditedAccess(call,getselector,watch_factory=lambda selector:EnterpriseWatchClient(root/'host.sock',selector,timeout=310),poll_wait=1)
  def build(core_host,ui_root,state_root):
   app=App(root=ui_root,services={'enterprise_access':access,'enterprise_finance':HostFinance(call,getselector),'enterprise_meetings':{'client':client,'selectors':{('owner','secretary-school'):current['selector']}}});app.set_auth_provider(lambda _:dict(authenticated=True,principal='owner',profile='secretary-school'));app.register_features();return app,access.close
  app,cleanup=build(client,ui,root);http=create_server(app,0);base=http.RequestHandlerClass
  restart_records=[]
  class Handler(base):
   def do_POST(self):
    if self.path=='/fixture-capture-intent':
     n=int(self.headers.get('Content-Length','0'))
     if not 0<n<=8192:raise ValueError('invalid fixture intent size')
     body=json.loads(self.rfile.read(n));assert set(body)=={'idempotency_key','minute','assignee','deadline'};approved_intent.update(body);self.send_bytes(200,b'{}','application/json')
    else:super().do_POST()
   def do_GET(self):
    if self.path in ('/fixture-restart-stage','/fixture-restart-resume'):
     nonlocal control,info
     expected='stage' if self.path.endswith('stage') else 'resume';target='resume' if expected=='stage' else 'complete';mark=root/('stage-marker.json' if expected=='stage' else 'commit-marker.json')
     until=time.monotonic()+20
     while not mark.is_file() and time.monotonic()<until:
      if control.process.poll() is not None:raise RuntimeError('owned Core exited before marker')
      time.sleep(.05)
     if not mark.is_file():raise RuntimeError('Core marker timeout')
     data=json.loads(mark.read_text());assert info['stage']==expected and data['pid']==control.process.pid and data['start']==info['start']
     old=control.process;assert not (root/(expected+'-caller-returned.json')).exists();old.kill();old.wait(timeout=8);assert old.returncode is not None and not (root/(expected+'-caller-returned.json')).exists();control.close()
     with guard:
      control,info=launch(target);require_same_material(initial_material_ref,info['material_ref']);current.update(info['initial']);app.services['enterprise_meetings']['selectors'][('owner','secretary-school')]=current['selector']
     row=dict(stage=expected,old_pid=old.pid,exit=old.returncode,marker=data,new_pid=info['pid'],new_start=info['start'],new_approval_hashes=info['approval_hashes']);restart_records.append(row);print('OWNED_RESTART',json.dumps(row),flush=True)
     self.send_bytes(200,json.dumps(row).encode(),'application/json')
    elif self.path in ('/fixture-policy-deny','/fixture-policy-restore'):
     op='policy_deny' if self.path.endswith('deny') else 'policy_restore';self.send_bytes(200,json.dumps(control.call(op)).encode(),'application/json')
    elif self.path=='/fixture-trace':self.send_bytes(200,json.dumps({'current':control.call('trace'),'restarts':restart_records}).encode(),'application/json')
    elif self.path=='/fixture-finance-state':self.send_bytes(200,json.dumps(control.call('finance_state')).encode(),'application/json')
    elif self.path=='/fixture-status':self.send_bytes(200,json.dumps({'terminal':terminals,'handles':control.call('snapshot'),'reads':reads,'pdf':extraction}).encode(),'application/json')
    elif self.path=='/fixture-permissions':self.send_bytes(200,json.dumps(control.call('permissions')).encode(),'application/json')
    elif self.path=='/fixture-host-replace':
     with guard:
      changed=control.call('transition');current.update(changed);app.services['enterprise_meetings']['selectors'][('owner','secretary-school')]=current['selector']
     self.send_bytes(200,json.dumps({k:changed[k] for k in ('generation','customer','session')}).encode(),'application/json')
    else:super().do_GET()
  http.RequestHandlerClass=Handler;thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start();chrome_log=(dest/'chrome.log').open('x');os.chmod(dest/'chrome.log',0o600)
  chrome=subprocess.Popen(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(root/'profile'),f'http://127.0.0.1:{http.server_port}/'],stdout=chrome_log,stderr=chrome_log)
  portfile=root/'profile/DevToolsActivePort'
  for _ in range(200):
   if portfile.is_file():break
   if chrome.poll() is not None:raise RuntimeError('Chrome exited')
   time.sleep(.05)
  if not portfile.is_file():raise RuntimeError('Chrome timeout')
  browser=subprocess.run(['node',str(Path(__file__).with_name('d03_public_financial_browser.mjs')),portfile.read_text().splitlines()[0],str(dest),str(http.server_port)],capture_output=True,text=True,timeout=180)
  print(browser.stdout,end='',flush=True);print(browser.stderr,end='',file=sys.stderr,flush=True)
  if browser.returncode:raise RuntimeError('public browser failed')
  if os.environ.get('D03_FINANCE_RECOVERY')=='1':
   from decimal import Decimal
   import base64
   result=json.loads((dest/'recovery-result.json').read_text());intent=control.call('intent',{'request_key':result['request_key']});edit=intent['request'];committed=intent['receipt']
   assert edit==dict(document_id='customer:doc',revision='r1',cell={k:extraction[k] for k in ('page','table','row','column')},text='67535') and committed['applied'] is True and committed['revision']==result['revision'] and committed['base_revision']=='r1'
   result['edit_intent_sha256']=hashlib.sha256(json.dumps(edit,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
   receipt=control.call('receipt',{'export_id':result['export_id']});download=(dest/'downloads'/'recovered'/'finance-export.json').read_bytes();actual=base64.b64decode(receipt['payload'],validate=True)
   assert download==actual and len(download)==receipt['length'] and hashlib.sha256(download).hexdigest()==receipt['digest'] and receipt['revision']==result['revision']
   payload=json.loads(download);fact=payload['facts'][0];source=fact['sources'][0];assert Decimal(fact['payload']['value'])==Decimal('67535') and (fact['payload']['currency'],fact['payload']['unit'],fact['payload']['period'])==('USD','million','2025') and payload['revision']==result['revision'] and source['revision']==result['revision'] and source['text']=='67535' and all(source[k]==extraction[k] for k in ('page','table','row','column'))
   assert len(restart_records)==2 and restart_records[0]['marker']['revision']==result['revision'] and restart_records[1]['marker']['digest']==result['digest']
   approvals=[initial_approval_hashes]+[x['new_approval_hashes'] for x in restart_records];assert all(len({p[k] for p in approvals})==3 for k in ('selector','read','processing'))
   result['download']={'size':len(download),'digest':receipt['digest']};result['restarts']=restart_records
   (dest/'recovery-verification.json').write_text(json.dumps(result,indent=2));print('RECOVERY_RECEIPT_VERIFIED',json.dumps(result['download']),flush=True)
  elif os.environ.get('D03_FINANCE_REVISION')=='1':
   from decimal import Decimal
   import base64
   result=json.loads((dest/'revision-result.json').read_text())
   for stage in ('r1','revised'):
    item=result[stage];receipt=control.call('receipt',{'export_id':item['export_id']});download=(dest/'downloads'/stage/'finance-export.json').read_bytes();actual=base64.b64decode(receipt['payload'],validate=True)
    assert actual==download and receipt['length']==len(download) and receipt['digest']==hashlib.sha256(download).hexdigest() and receipt['revision']==item['revision']
    payload=json.loads(download);fact=payload['facts'][0];source=fact['sources'][0]
    assert payload['document_id']=='doc' and payload['revision']==item['revision'] and fact['id']=='revenue' and Decimal(fact['payload']['value'])==Decimal('67535') and (fact['payload']['currency'],fact['payload']['unit'],fact['payload']['period'])==('USD','million','2025')
    assert source['document_id']=='doc' and source['revision']==item['revision'] and all(source[k]==extraction[k] for k in ('page','table','row','column')) and source['text']==('67,535' if stage=='r1' else '67535') and source['verification_status']=='unverified'
    item.update(size=len(download),digest=receipt['digest'])
   (dest/'receipt-verification.json').write_text(json.dumps(result,indent=2));print('REVISION_RECEIPTS_VERIFIED',json.dumps({k:{'revision':result[k]['revision'],'export_id':result[k]['export_id'],'size':result[k]['size'],'digest':result[k]['digest']} for k in ('r1','revised')}),flush=True)
  else:
   verify_legacy(app,control,extraction,approved_intent,dest)
 finally:
  if chrome:
   try:chrome.wait(timeout=5)
   except subprocess.TimeoutExpired:
    chrome.terminate()
    try:chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:chrome.kill();chrome.wait(timeout=5)
  if cleanup:cleanup()
  if http:http.shutdown();http.server_close();thread.join()
  if control:print('OWNED_CORE_CHILD_EXIT',mod.stop_child(control),flush=True)
  if child_log:child_log.close()
  for log in locals().get('child_logs',[]):log.close()
  if chrome_log:chrome_log.close()
  for p in dest.iterdir():
   if p.is_file():p.chmod(0o600)
if __name__=='__main__':main()
