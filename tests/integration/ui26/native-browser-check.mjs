// Actual browser + full imported native Session host, only the model HTTP leaf is synthetic.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readSync, closeSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { parseArgs } from 'node:util';
const {values:args}=parseArgs({options:{'external-base-url':{type:'string'},'token-input-fd':{type:'string'},'remote-ui-input':{type:'string'},'remote-backend-input':{type:'string'},'readiness-timeout-ms':{type:'string'}}});
const external=!!args['external-base-url'];
// Bootstrap budget only; generation/turn limits and product assertions stay fixed.
const readinessTimeoutMs=Number(args['readiness-timeout-ms']??(external?120000:20000));
if(!Number.isInteger(readinessTimeoutMs)||readinessTimeoutMs<=0||readinessTimeoutMs>300000)throw Error('readiness-timeout-ms must be an integer from 1 through 300000');
let base='http://127.0.0.1:18265',sessionToken;
if(external){
 const url=new URL(args['external-base-url']);
 if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash||url.pathname!=='/')throw Error('external base must be an HTTP(S) origin without credentials/query/fragment');
 const fd=Number(args['token-input-fd']);
 if(!Number.isInteger(fd)||fd<3||!args['remote-ui-input']||!args['remote-backend-input'])throw Error('external mode needs token FD >= 3 and both C0 fixed input IDs');
 base=url.origin;
 // Read only the inherited token handle. No argv/env/file/bootstrap fallback.
 // Stop at the token's newline: an SSH session can keep stdout open while its
 // isolated server runs, so waiting for EOF would deadlock the browser handoff.
 try{
  const bytes=Buffer.alloc(129);let size=0;
  while(size<bytes.length){if(readSync(fd,bytes,size,1,null)!==1)throw Error('incomplete isolated token handle');if(bytes[size++]===10)break;}
  if(bytes[size-1]!==10)throw Error('oversized isolated token handle');
  sessionToken=bytes.subarray(0,size-1).toString('utf8');bytes.fill(0);
 }finally{closeSync(fd);}
 if(!/^[A-Za-z0-9_-]{24,128}$/.test(sessionToken))throw Error('invalid isolated session token handle');
}else if(args['token-input-fd']||args['remote-ui-input']||args['remote-backend-input'])throw Error('external options require external-base-url');
const realModelRequest='Generate one valid mimi-ui block with a Slider named hours, label Hours, integer range 1 through 8, initial value 2; a Button whose turn text is exactly Use {hours} hours (its visible label is your choice); and an App with a visible live counter. For browser continuity observation the App must post to parent every 50 ms an object with ui26_native_app set to one random string created once at App startup, and tick an increasing integer. Keep the same startup string for the lifetime of that App. Use the supplied catalog and expression syntax. Do not call tools.';
const root=process.cwd(),out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt7/native-browser');
await mkdir(out,{recursive:true});
const state=await mkdtemp(path.join('/tmp','u26-browser-'));
const profile=await mkdtemp(path.join(tmpdir(),'u26-chrome-'));
const python=process.env.UI26_PYTHON||'/private/tmp/ui26-i0-a5-runtime/bin/python';
const chrome=process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const processes=[],logs={},checks=[],exceptions=[],consoleErrors=[];
const childEnv=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(key=>process.env[key]).map(key=>[key,process.env[key]]));
Object.assign(childEnv,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const bootstrap=[];
async function waitForReady(phase){
 const started=performance.now();
 while(performance.now()-started<readinessTimeoutMs){
  if(await evaluate('window.ui26?.ready===true')){
   bootstrap.push({phase,status:'PASS',elapsedMs:Math.round(performance.now()-started),observed:{ready:true}});
   return;
  }
  await delay(Math.min(100,Math.max(0,readinessTimeoutMs-(performance.now()-started))));
 }
 const observation={phase,status:'FAIL',elapsedMs:Math.round(performance.now()-started)};
 try{
  observation.observed=await evaluate(`({documentReadyState:document.readyState,ui26Present:!!window.ui26,ready:window.ui26?.ready===true,mounted:window.ui26?.mounted??null,failed:window.ui26?.failed??null,shellError:document.querySelector('#app')?.getAttribute('data-shell-error')??null,completedModules:performance.getEntriesByType('resource').map(r=>new URL(r.name).pathname).filter(p=>p.startsWith('/web/')&&p.endsWith('.js'))})`);
 }catch(error){observation.observationError=error.message;}
 bootstrap.push(observation);
 throw Error(`TEST_HARNESS bootstrap readiness timeout (${phase}, ${readinessTimeoutMs} ms): window.ui26.ready was not true; stopped before further ctx/use/chat actions`);
}
function start(name,cmd,args){const p=spawn(cmd,args,{cwd:root,env:childEnv,stdio:['ignore','pipe','pipe']});processes.push(p);logs[name]='';for(const stream of [p.stdout,p.stderr])stream.on('data',b=>logs[name]+=b);p.on('error',e=>logs[name]+=e.message);return p;}
async function waitFor(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('startup timeout '+url);}
let socket,cdp,evaluate,failure;
async function sources() {
 if(external){
  // External mode consumes only this local harness, not a local backend tree.
  // Archive exports have no Git metadata; remote candidate IDs remain separate.
  const revision=spawnSync('git',['-C',root,'rev-parse','HEAD'],{encoding:'utf8'}),files={};
  for(const file of ['tools/run-ui26-model.py','tests/integration/ui26/native-browser-check.mjs','tests/integration/ui26/credential_handle_check.py','tests/integration/ui26/model_journey.py'])files[file]=createHash('sha256').update(await readFile(path.join(root,file))).digest('hex');
  return {localHarness:{head:revision.status===0?revision.stdout.trim():null,files}};
 }
 const result={};
 for(const [name,cwd] of [['lab',root],['backend',path.join(root,'.local/backend')]]) {
  const git=(...args)=>{const r=spawnSync('git',['-C',cwd,...args],{encoding:'utf8'});if(r.status)throw Error(r.stderr);return r.stdout.trim();};
  const files=git('ls-files','--modified','--others','--exclude-standard').split('\n').filter(Boolean)
   .filter(p=>!name.startsWith('lab')||/^(web\/|server\/|tools\/|tests\/integration\/ui26\/|package.json$|requirements.txt$)/.test(p));
  result[name]={head:git('rev-parse','HEAD'),files:{}};
  for(const file of files)result[name].files[file]=createHash('sha256').update(await readFile(path.join(cwd,file))).digest('hex');
 }
 return result;
}
const sourceBefore=await sources();
try{
 if(!external){
  if(!process.env.UI26_NATIVE_ROOT)throw Error('UI26_NATIVE_ROOT must name the marked isolated source');
  start('host',python,['tools/run-ui26-model.py','--python',python,'--backend','.local/backend','--native',process.env.UI26_NATIVE_ROOT,'--state-root',state,'--fake-model','--port','18265']);
 }
 await waitFor(base+'/api/health');
 start('chrome',chrome,['--headless=new',...(external?['--incognito']:[]),'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank']);
 await waitFor('http://127.0.0.1:18268/json/version');
 const pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')consoleErrors.push(m.params.args.map(x=>x.value??x.description));});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 if(external){
  // Keep even same-host/different-port requests away from other origins. Never
  // use global extra headers for this cookie or for provider credentials.
  socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.method==='Fetch.requestPaused'){
   const {requestId,request}=m.params;const allowed=new URL(request.url).origin===base;
   cdp(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId}:{requestId,errorReason:'BlockedByClient'}).catch(error=>{failure='external request interception failed: '+error.message;});
  }});
  await cdp('Fetch.enable',{patterns:[{urlPattern:'http://*'},{urlPattern:'https://*'}]});
 }else await cdp('Network.setBlockedURLs',{urls:['https://*']});
 if(!external)sessionToken=(await readFile(path.join(state,'browser-session-token'),'utf8')).trim();
 const cookie=await cdp('Network.setCookie',{name:'ui26_test_session',value:sessionToken,url:base+'/',httpOnly:true,secure:base.startsWith('https:'),sameSite:'Strict'});
 if(!cookie.success)throw Error('isolated session cookie rejected');
 if(external){
  const cookies=await cdp('Network.getCookies',{urls:[base+'/']});
  const actual=cookies.cookies.find(c=>c.name==='ui26_test_session');
  if(!actual||actual.value!==sessionToken||!actual.httpOnly||!actual.session||actual.domain!==new URL(base).hostname||actual.sameSite!=='Strict')throw Error('isolated cookie scope mismatch');
 }
 sessionToken=undefined;
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:base+'/'});
 await waitForReady('initial');
 const check=async(name,expression)=>{try{const actual=await evaluate(expression);checks.push({name,status:actual===true?'PASS':'FAIL',actual});}catch(e){checks.push({name,status:'FAIL',error:e.message});}};
 const shot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
 await check('all 25 features mount on full-native host',`window.ui26?.mounted.length===25 && window.ui26.failed.length===0`);
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 if(external)await check('external cookie is host-bound HTTP-only session cookie',`document.cookie.indexOf('ui26_test_session=')===-1`);
 await evaluate(`window.__shellErrors=[];window.ui26.ctx.on('shell:error',e=>window.__shellErrors.push({action:e.action,error:e.error.message}));window.__appTicks={};window.addEventListener('message',e=>{if(e.data?.ui26_native_app)window.__appTicks[e.data.ui26_native_app]=e.data.tick});window.ui26.ctx.on('chat:recovered',e=>window.__nativeRecovered=e.session_id);document.querySelector('#input').value=${JSON.stringify(external?realModelRequest:'Generate a mimi-ui Slider, Button and App')};document.querySelector('#composer').requestSubmit();true`);
 for(let i=0;i<(external?900:400);i++){if(await evaluate(`window.__nativeRecovered==='session-a' && !!document.querySelector('[data-gu-block] [data-gu-slider]:not(:disabled)')`))break;await delay(100);}
 await check('native generation binds canonical row to live U13 controls',`!!document.querySelector('[data-gu-block] [data-gu-slider]:not(:disabled)') && !!document.querySelector('iframe.gu-app')`);
 await check('unchanged nested-button assertion',`document.querySelectorAll('[data-gu-block] button button').length===0 && !document.querySelector('[data-gu-block] button [data-act="notification-compose"]')`);
 for(let i=0;i<100;i++){if(await evaluate(`Object.keys(window.__appTicks).length>0`))break;await delay(50);}
 await evaluate(`window.__firstApp=document.querySelector('iframe.gu-app');window.__firstWindow=window.__firstApp.contentWindow;window.__appBoot=Object.keys(window.__appTicks)[0];window.__tickBefore=window.__appTicks[window.__appBoot];window.__slider=document.querySelector('[data-gu-slider]');window.__canonical=window.__slider.dataset.messageId;window.__slider.value='5';window.__slider.dispatchEvent(new Event('input',{bubbles:true}));window.__slider.dispatchEvent(new Event('change',{bubbles:true}));true`);
 await delay(300);
 await check('slider retains App browsing context',`window.__firstApp===document.querySelector('iframe.gu-app') && window.__firstWindow===window.__firstApp.contentWindow && window.__appTicks[window.__appBoot]>window.__tickBefore`);
 await check('state PUT persisted on original canonical message',`(async()=>{const r=await fetch('/api/features/gu_renderer/blocks?session_id=session-a&message_id='+window.__canonical);const j=await r.json();return j.record.blocks[0].state.hours===5})()`);
 await shot('native-control.png');
 await writeFile(path.join(out,'pre-button.json'),JSON.stringify(await evaluate(`({ticks:window.__appTicks,boot:window.__appBoot,tickBefore:window.__tickBefore,sameNode:window.__firstApp===document.querySelector('iframe.gu-app'),button:document.querySelector('[data-act=\"gu-btn\"]').outerHTML,errors:window.__shellErrors})`)));
 await evaluate(`document.querySelector('[data-act="gu-btn"]').click();true`);
 for(let i=0;i<300;i++){if(await evaluate(`document.querySelectorAll('#thread .bub').length>=4`))break;await delay(100);}
 await writeFile(path.join(out,'post-button.json'),JSON.stringify(await evaluate(`({ticks:window.__appTicks,boot:window.__appBoot,tickBefore:window.__tickBefore,sameNode:window.__firstApp===document.querySelector('iframe.gu-app'),errors:window.__shellErrors,thread:document.querySelector('#thread').textContent})`)));
 await check('U14 clicked native next turn includes chosen state',`document.querySelector('#thread').textContent.includes('Use 5 hours')`);
 await check('App continuity across actual next native turn',`window.__firstApp.isConnected && window.__firstApp.contentWindow===window.__firstWindow && window.__appTicks[window.__appBoot]>window.__tickBefore`);
 await check('canonical assistant feedback saves through U25',`(async()=>{const r=await fetch('/api/features/chat_feedback/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:'session-a',message_id:window.__canonical,rating:'up',expected_version:0,request_key:'browser-native-feedback'})});const j=await r.json();return r.ok&&j.applied===true})()`);
 await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});
 await check('iPad native layout remains in viewport',`document.documentElement.scrollWidth<=innerWidth+1`);
 await shot('native-ipad.png');
 await cdp('Page.reload');
 await waitForReady('reload');
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);await delay(300);
 await check('native history restores persisted control',`document.querySelector('[data-gu-slider]')?.value==='5'`);
 await shot('native-history.png');
 await writeFile(path.join(out,'final-dom.html'),await evaluate('document.documentElement.outerHTML'));
}catch(error){failure=error.stack;}
finally{
 if(socket){try{socket.close();}catch{}}
 for(const p of processes.reverse()){if(p.exitCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null)p.kill('SIGTERM');}}
 for(const [name,log]of Object.entries(logs))await writeFile(path.join(out,name+'.log'),log);
 const sourceAfter=await sources();
 if(JSON.stringify(sourceBefore)!==JSON.stringify(sourceAfter))failure=(failure||'')+' source changed during browser verification';
 const report={boundary:external?'FULL_NATIVE_EXTERNAL_SERVER_PROVIDER_UNVERIFIED':'FULL_NATIVE_HOST_WITH_LOCAL_MODEL_HTTP_LEAF',externalServer:external?{baseURL:base,backendStarted:false,modelStarted:false,remoteFixedInputsSuppliedByC0:{ui:args['remote-ui-input'],backend:args['remote-backend-input']},remoteInputsVerifiedByDriver:false}:null,max_output_tokens:4096,max_iterations:4,bootstrap:{timeoutMs:readinessTimeoutMs,observations:bootstrap},childEnvironmentKeys:Object.keys(childEnv),sourceScope:external?'LOCAL_HARNESS_ONLY_REMOTE_IDS_RECORDED_SEPARATELY':'LOCAL_CANDIDATE',sourceBefore,sourceAfter,checks,exceptions,consoleErrors,failure,state,profile};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({checks,exceptions:exceptions.length,failure,out},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length)process.exitCode=1;
}
