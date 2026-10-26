// Isolated CDP harness based on I0 tests/integration/i0/browser-check.mjs.
// Source page, analysis, identity and in-memory senders are controlled fixtures.
// The shell, U09 UI/HTTP, ShareIntake, snapshot store and Core are real.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile,readFile,access} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {deflateSync} from 'node:zlib';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=process.cwd(),out=await mkdtemp('/private/tmp/ui26-u09-links-');
const args=process.argv.slice(2),options={};
let runName='final';
if(args[0]&&!args[0].startsWith('--'))runName=args.shift();
while(args.length){const key=args.shift();assert.ok(['--candidate-root','--backend-root','--evidence-dir'].includes(key),'Unknown argument '+key);const value=args.shift();assert.ok(value&&!value.startsWith('--'),'Missing '+key);options[key]=path.resolve(value);}
const candidateRoot=options['--candidate-root'],backendRoot=options['--backend-root'];
assert.equal(Boolean(candidateRoot),Boolean(backendRoot),'Select both candidate and backend roots');
assert.match(runName,/^[a-zA-Z0-9_-]+$/);
const evidence=options['--evidence-dir']||path.join(root,'tests/features/attachments/evidence/attempt3');
assert.ok(evidence.startsWith(path.join(root,'tests/features/attachments/evidence')+path.sep),'Evidence must remain U09 owned');
await mkdir(out,{recursive:true});await mkdir(evidence,{recursive:true});
const reportPath=path.join(evidence,`browser-links-${runName}-report.json`);
try{await access(reportPath);throw Error('Evidence already exists: '+reportPath);}catch(error){if(error.code!=='ENOENT')throw error;}
const selection={candidateRoot:candidateRoot||null,backendRoot:backendRoot||path.join(root,'.local/backend')};
let hostEvidence,boot;
const staticURLs=new Set();
const checks=[],exceptions=[],network=[],requests=[],observations=[],processes=[],consoleErrors=[],gateFailures=[],browserRequests=[];
let dropResponse=false;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
let socket,cdp;
async function stopCheck(){
 try {await readFile('/Users/run176504/.control-plane/failover/STOP_REQUESTED');}
 catch(error){if(error.code==='ENOENT')return;throw error;}
 throw Error('STOP_REQUESTED');
}
function start(cmd,args,name){
 const p=spawn(cmd,args,{cwd:root,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',UI26_U09_CANDIDATE_ROOT:candidateRoot||'',UI26_U09_BACKEND_ROOT:backendRoot||''},stdio:['ignore','pipe','pipe']});processes.push(p);
 let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);
 p.on('error',e=>log+=e.stack);return {p,name,log:()=>log};
}
const logs=[];
async function until(fn,label){
 for(let i=0;i<200;i++){if(await fn())return;await delay(100);}
 throw Error('Timed out: '+label);
}
async function available(port){
 try{await fetch(`http://127.0.0.1:${port}/json/version`);throw Error('Port already active '+port);}
 catch(e){if(e.message.startsWith('Port already'))throw e;}
}
let report={};
try{
 await stopCheck();
 // Never attach to another browser or use the user's profile.
 await available(18391);
 await available(18399); // Closed local proxy sink for all non-loopback browser traffic.
 try {await fetch('http://127.0.0.1:18390/api/health');throw Error('Host port already active');}
 catch(e){if(e.message==='Host port already active')throw e;}
 logs.push(start('/private/tmp/ui26-u09-runtime/bin/python',['tests/features/attachments/isolated_links_host.py','--port','18390','--evidence',path.join(evidence,`host-${runName}.json`)],'host'));
 await until(async()=>{try{return (await fetch('http://127.0.0.1:18390/api/health')).ok;}catch{return false;}},'isolated host');
 hostEvidence=JSON.parse(await readFile(path.join(evidence,`host-${runName}.json`)));
 if(candidateRoot){assert.equal(hostEvidence.static_root,candidateRoot);assert.equal(hostEvidence.source_overlay,false);assert.equal(hostEvidence.schema_initialization.mode,'store_registered_migration');}
 const profile=await mkdtemp(path.join(out,'chrome-'));
 logs.push(start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
  '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking',
  '--disable-quic','--proxy-server=http://127.0.0.1:18399','--proxy-bypass-list=127.0.0.1;localhost',
  '--disable-component-update','--disable-sync','--disable-extensions',
  '--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only',
  '--password-store=basic','--use-mock-keychain','--remote-debugging-port=18391',
  `--user-data-dir=${profile}`,'about:blank'],'chrome'));
 await until(async()=>{try{return (await fetch('http://127.0.0.1:18391/json/version')).ok;}catch{return false;}},'isolated Chrome');
 const version=await (await fetch('http://127.0.0.1:18391/json/version')).json();
 const pages=await (await fetch('http://127.0.0.1:18391/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let sequence=0;const pending=new Map();
 socket.addEventListener('message',event=>{
  const m=JSON.parse(event.data);
  if(m.method==='Network.requestWillBeSent'){
   const url=m.params.request.url;
   browserRequests.push(url.startsWith('data:')?{scheme:'data',bytes:url.length,sha256:hash(url)}:url);
  }
  if(m.id){const p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
  else if(m.method==='Fetch.requestPaused'){
   const id=m.params.requestId;
   if(dropResponse){dropResponse=false;void cdp('Fetch.failRequest',{requestId:id,errorReason:'ConnectionClosed'});}
   else void cdp('Fetch.continueResponse',{requestId:id});
  }
  else if(m.method==='Network.requestWillBeSent'&&new URL(m.params.request.url).origin==='http://127.0.0.1:18390'&&(new URL(m.params.request.url).pathname==='/'||new URL(m.params.request.url).pathname.startsWith('/web/')))
   staticURLs.add(new URL(m.params.request.url).pathname);
  else if(m.method==='Network.requestWillBeSent'&&m.params.request.url.includes('/links/'))
   requests.push({url:m.params.request.url,body:JSON.parse(m.params.request.postData)});
  else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);
  else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')consoleErrors.push(m.params.args);
  else if(m.method==='Network.responseReceived'&&m.params.response.url.includes('/api/features/attachments/'))
   network.push({url:m.params.response.url,status:m.params.response.status,requestId:m.params.requestId});
 });
 cdp=(method,params={})=>new Promise((resolve,reject)=>{
  const id=++sequence,timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout '+method));},15000);
  pending.set(id,{resolve,reject,timer});socket.send(JSON.stringify({id,method,params}));
 });
 const evaluate=async expression=>{
  const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;
 };
 const check=(name)=>checks.push({name,status:'PASS'});
 const gate=(name,assertion)=>{
  try{assertion();check(name);}
  catch(error){gateFailures.push({name,error:error.stack});checks.push({name,status:'FAIL'});}
 };
 const screenshot=async name=>{
  const r=await cdp('Page.captureScreenshot',{format:'png'});
  await writeFile(path.join(evidence,name),Buffer.from(r.data,'base64'),{flag:'wx'});
 };
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('DOM.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*','http://fonts.*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18390/'});
 await until(()=>evaluate('window.ui26?.ready===true'),'shell ready');
 const failedMounts=await evaluate('window.ui26.failed');
 boot=await evaluate(`(()=>{const ctx=window.ui26.ctx,threads=ctx.prototype.get('THREADS'),feed=ctx.prototype.get('FEED');
  return {fixture:ctx.fixture,mounted:window.ui26.mounted,failed:window.ui26.failed,
   threads:Object.fromEntries(Object.entries(threads).map(([id,ms])=>[id,ms.map(m=>({id:m.id,who:m.who,links:m.links}))])),
   feedIds:feed.map(f=>f.id)};})()`);
 gate('original shell no-failed-mount assertion',()=>assert.deepEqual(failedMounts,[]));
 if(candidateRoot){
  const expected=await evaluate(`(async()=>{const {featureEntries}=await import('/web/shell/feature-registry.generated.js');return featureEntries.map(entry=>entry.id);})()`);
  assert.ok(expected.includes('attachments'));
  const mounted=await evaluate('window.ui26.mounted');
  gate('all unmodified candidate registry entries mount',()=>assert.deepEqual(mounted,expected));
 }else assert.deepEqual(await evaluate('window.ui26.mounted'),['attachments']);
 assert.ok((await evaluate('window.ui26.mounted')).includes('attachments'));
 assert.equal(await evaluate(`(async()=>{const {getAttachments}=await import('/web/features/attachments/feature.js');window.attachments=getAttachments(window.ui26.ctx);return Object.isFrozen(window.ui26.ctx.runtimeKey);})()`),true);
 check('actual I0 shell mounts U09 and base-context exported API resolves');
 await stopCheck();
 await evaluate(`window.linkToasts=[];window.linkErrors=[];
  window.ui26.ctx.on('shell:error',e=>window.linkErrors.push({action:e.action,code:e.error.code,message:e.error.message}));
  const toast=window.ui26.ctx.ui.toast;
  window.ui26.ctx.ui.toast=text=>{window.linkToasts.push(text);toast(text);};true`);
 const nativeClick=async selector=>{
  const point=await evaluate(`(()=>{const b=document.querySelector(${JSON.stringify(selector)});b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()`);
  await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
  await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
 };
 const post=async(operation,body)=>evaluate(`(async()=>{const response=await fetch('/api/features/attachments/links/'+${JSON.stringify(operation)},
  {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(${JSON.stringify(body)})});
  return {http:response.status,body:await response.json()};})()`);
 const outcomes=[];
 for(const operation of ['apply','dismiss']) {
  await stopCheck();
  await evaluate(`window.attachments.setSession('session-a');true`);
  const created=await evaluate(`window.ui26.ctx.dispatch('attachment-link',{value:'https://chatgpt.com/share/68d1c492-1540-8006-aa29-ee2e0a831385'})`);
  assert.equal(created.status,'ok');assert.equal(created.session_id,'session-a');
  const controls=await evaluate(`[...document.querySelectorAll('#menu [data-snapshot]')].map(b=>({...b.dataset}))`);
  assert.equal(controls.length,2);
  for(const control of controls){assert.equal(control.session,'session-a');assert.equal(control.snapshot,created.snapshot.snapshot_id);assert.equal(control.hash,created.analysis.proposal_set_hash);}
  await evaluate(`window.ui26.ctx.emit('chat:session',{session_id:'session-b'});true`);
  assert.equal(await evaluate(`window.attachments.prepareSend().session_id`),'session-b');
  const selector=`#menu [data-act="attachment-link-${operation}"]`;
  const bounds=await evaluate(`[...document.querySelectorAll('#menu [data-snapshot]')].map(b=>{
   const r=b.getBoundingClientRect();return {action:b.dataset.act,top:r.top,bottom:r.bottom,left:r.left,right:r.right,visible:r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth};})`);
  observations.push({operation,controls,bounds});
  await screenshot(`browser-links-${runName}-${operation}-before-click.png`);
  assert.ok(bounds.every(b=>b.visible),'snapshot controls must fit the viewport: '+JSON.stringify(bounds));
  let count=await evaluate('window.linkToasts.length');
  const startRequests=requests.length;
  await nativeClick(selector);
  await until(()=>evaluate(`window.linkToasts.length>${count}`),operation+' toast');
  const result=JSON.parse(await evaluate('window.linkToasts.at(-1)'));
  assert.equal(result.session_id,'session-a');assert.ok(['ok','partial'].includes(result.status),JSON.stringify(result));
  assert.equal(requests.length,startRequests+1);assert.equal(requests.at(-1).body.session_id,'session-a');
  assert.equal(requests.at(-1).body.snapshot_id,created.snapshot.snapshot_id);
  assert.equal(requests.at(-1).body.proposal_set_hash,created.analysis.proposal_set_hash);
  check(`native ${operation} click after A -> B targets A through actual HTTP/ShareIntake/Core`);
  await screenshot(`browser-links-${runName}-${operation}.png`);
  // Drop a completed backend HTTP response once; the UI must keep the same
  // controls, show an error and permit an explicit retry against A.
  await cdp('Fetch.enable',{patterns:[{urlPattern:`*links/${operation}`,requestStage:'Response'}]});
  dropResponse=true;count=await evaluate('window.linkToasts.length');
  const errorCount=await evaluate('window.linkErrors.length');
  const priorRequest=requests.at(-1);
  await nativeClick(selector);
  await until(()=>evaluate(`window.linkErrors.length>${errorCount}`),'lost '+operation+' response error');
  assert.equal(dropResponse,false);
  const errorToast=await evaluate('window.linkToasts.at(-1)');
  assert.match(errorToast,/fetch/i);
  assert.equal(await evaluate(`document.querySelector(${JSON.stringify(selector)}).dataset.session`),'session-a');
  await cdp('Fetch.disable');count=await evaluate('window.linkToasts.length');
  await nativeClick(selector);
  await until(()=>evaluate(`window.linkToasts.length>${count}`),'explicit '+operation+' retry');
  const retried=JSON.parse(await evaluate('window.linkToasts.at(-1)'));
  assert.equal(retried.session_id,'session-a');assert.ok(['ok','partial'].includes(retried.status));
  assert.deepEqual(requests.at(-2),priorRequest);assert.deepEqual(requests.at(-1),priorRequest);
  check(`lost ${operation} response reports error; explicit native retry preserves A/snapshot/hash`);
  const body={session_id:'session-a',snapshot_id:created.snapshot.snapshot_id,proposal_set_hash:created.analysis.proposal_set_hash,
   ...(operation==='apply'?{proposal_ids:null}:{})};
  const wrongSession=await post(operation,{...body,session_id:'session-b'});
  assert.equal(wrongSession.http,403);assert.equal(wrongSession.body.error.code,'snapshot_forbidden');
  const wrongHash=await post(operation,{...body,proposal_set_hash:'tampered'});
  assert.equal(wrongHash.http,200);assert.equal(wrongHash.body.status,'refused');assert.equal(wrongHash.body.reason,'hash_mismatch');
  assert.equal(wrongHash.body.session_id,'session-a');
  const spoof=await post(operation,{...body,principal:'browser-spoof'});
  assert.equal(spoof.http,400);assert.equal(spoof.body.error.code,'invalid_link_arguments');
  outcomes.push({operation,created,controls,result,retried,errorToast,wrongSession,wrongHash,spoof});
  check(`actual ${operation} HTTP rejects session/hash/browser identity tampering without moving ownership`);
 }
 const served={};
 for(const [url,file] of [
  ['/web/shell/runtime.js','../I0/web/shell/runtime.js'],
  ['/web/features/attachments/feature.js','web/features/attachments/feature.js'],
  ['/web/shared/materials/links.js','web/shared/materials/links.js']]) {
  const source=await (await fetch('http://127.0.0.1:18390'+url)).text();
  served[url]=hash(source);assert.equal(served[url],hash(await readFile(candidateRoot?path.join(candidateRoot,url):path.join(root,file))));
 }
 for(const url of staticURLs){
  if(!candidateRoot)continue;
  const response=await fetch('http://127.0.0.1:18390'+url);assert.equal(response.status,200,url);
  const source=Buffer.from(await response.arrayBuffer()),file=path.join(candidateRoot,url==='/'?'index.html':url);
  served[url]=hash(source);assert.equal(served[url],hash(await readFile(file)),url+' must be exact candidate bytes');
 }
 await stopCheck();
 assert.deepEqual(exceptions,[]);
 report={status:gateFailures.length?'FAIL':'PASS',stage:'isolated_actual_link_consumer',selection,hostEvidence,boot,checks,gateFailures,failedMounts,consoleErrors,served,outcomes,observations,requests,network,exceptions,browserRequests,
  errors:await evaluate('window.linkErrors'),browser:version.Browser,
  scope:'Actual I0 shell/runtime, U09 UI/HTTP, ShareIntake/snapshot/hash enforcement and temporary Core. Synthetic identity, fixed page/analysis and fake in-memory senders. No external fetch/provider/send or live LinkHost/U01 history.'};
 if(gateFailures.length)process.exitCode=1;
}catch(error){report={status:'FAIL',selection,hostEvidence,boot,checks,gateFailures,consoleErrors,observations,requests,network,exceptions,browserRequests,error:error.stack};process.exitCode=1;console.error(error);}
finally{
 socket?.close();
 for(const p of processes.reverse())p.kill('SIGTERM');
 for(const log of logs){await writeFile(path.join(out,log.name+'.log'),log.log());await writeFile(path.join(evidence,`${runName}-${log.name}.log`),log.log(),{flag:'wx'});}
 await writeFile(reportPath,JSON.stringify({...report,temporary_runtime:out},null,2)+'\n',{flag:'wx'});
 console.log(JSON.stringify({status:report.status,checks:report.checks,error:report.error,report:reportPath},null,2));
 // CDP owns these children; finish even if Chrome leaves a shutdown pipe open.
 await delay(300);
 for(const p of processes){if(p.exitCode===null)p.kill('SIGKILL');p.stdout?.destroy();p.stderr?.destroy();}
 process.exit(process.exitCode||0);
}
