// Actual browser + full imported native Session host, only the model HTTP leaf is synthetic.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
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
function start(name,cmd,args){const p=spawn(cmd,args,{cwd:root,env:childEnv,stdio:['ignore','pipe','pipe']});processes.push(p);logs[name]='';for(const stream of [p.stdout,p.stderr])stream.on('data',b=>logs[name]+=b);p.on('error',e=>logs[name]+=e.message);return p;}
async function waitFor(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('startup timeout '+url);}
let socket,cdp,evaluate,failure;
async function sources() {
 const inventory=JSON.parse(await readFile('snapshot-inventory.json','utf8'));
 const files={};for(const file of inventory)files[file]=createHash('sha256').update(await readFile(path.join(root,file))).digest('hex');
 return {snapshot:files};
}
const sourceBefore=await sources();
try{
 if(!process.env.UI26_NATIVE_ROOT)throw Error('UI26_NATIVE_ROOT must name the marked isolated source');
 start('host',python,['tools/run-ui26-model.py','--python',python,'--backend','.local/backend','--native',process.env.UI26_NATIVE_ROOT,'--state-root',state,'--fake-model','--port','18265']);
 await waitFor('http://127.0.0.1:18265/api/health');
 start('chrome',chrome,['--headless=new','--proxy-server=http://127.0.0.1:1','--proxy-bypass-list=127.0.0.1;localhost;[::1]','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--disable-quic','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank']);
 await waitFor('http://127.0.0.1:18268/json/version');
 const pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')consoleErrors.push(m.params.args.map(x=>x.value??x.description));});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Network.setCookie',{name:'ui26_test_session',value:(await readFile(path.join(state,'browser-session-token'),'utf8')).trim(),url:'http://127.0.0.1:18265',httpOnly:true,sameSite:'Strict'});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18265/'});
 for(let i=0;i<200;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(100);}
 const check=async(name,expression)=>{try{const actual=await evaluate(expression);checks.push({name,status:actual===true?'PASS':'FAIL',actual});}catch(e){checks.push({name,status:'FAIL',error:e.message});}};
 const shot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
 await check('all 25 features mount on full-native host',`window.ui26?.mounted.length===25 && window.ui26.failed.length===0`);
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 await evaluate(`window.__shellErrors=[];window.ui26.ctx.on('shell:error',e=>window.__shellErrors.push({action:e.action,error:e.error.message}));window.__appTicks={};window.addEventListener('message',e=>{if(e.data?.ui26_native_app)window.__appTicks[e.data.ui26_native_app]=e.data.tick});window.ui26.ctx.on('chat:recovered',e=>window.__nativeRecovered=e.session_id);document.querySelector('#input').value='Generate a mimi-ui Slider, Button and App';document.querySelector('#composer').requestSubmit();true`);
 for(let i=0;i<400;i++){if(await evaluate(`window.__nativeRecovered==='session-a' && !!document.querySelector('[data-gu-block] [data-gu-slider]:not(:disabled)')`))break;await delay(100);}
 await check('native generation binds canonical row to live U13 controls',`!!document.querySelector('[data-gu-block] [data-gu-slider]:not(:disabled)') && !!document.querySelector('iframe.gu-app')`);
 await check('unchanged nested-button assertion',`document.querySelectorAll('[data-gu-block] button button').length===0 && !document.querySelector('[data-gu-block] button [data-act="notification-compose"]')`);
 for(let i=0;i<100;i++){if(await evaluate(`Object.keys(window.__appTicks).length>0`))break;await delay(50);}
// Inserted ONLY into the disposable native browser harness. All HTTP responses
// are real; the wrapper delays their delivery without replacing bytes/status.
await evaluate(`(()=>{
 window.__firstApp=document.querySelector('iframe.gu-app');window.__firstWindow=window.__firstApp.contentWindow;
 window.__appBoot=Object.keys(window.__appTicks)[0];window.__tickBefore=window.__appTicks[window.__appBoot];
 window.__slider=document.querySelector('[data-gu-slider]');window.__canonical=window.__slider.dataset.messageId;
 const originalFetch=window.fetch.bind(window),s=window.__u14Queue={versions:[],readVersions:[],releases:[],completed:[],turns:[],puts:[]};
 window.fetch=async(input,init={})=>{
  const url=new URL(input?.url??String(input),location.href),method=(init.method||'GET').toUpperCase();
  if(url.pathname==='/api/features/gu_renderer/state'&&method==='PUT')s.versions.push(JSON.parse(init.body).expected_version);
  if(url.pathname==='/api/features/gu_actions/turns'&&method==='POST')s.turns.push(JSON.parse(init.body));
  const response=await originalFetch(input,init);
  if(url.pathname==='/api/features/gu_renderer/state'&&method==='PUT')s.puts.push({status:response.status,body:await response.clone().json()});
  if(url.pathname==='/api/features/gu_renderer/blocks'&&url.searchParams.get('message_id')===window.__canonical){
   const body=await response.clone().json();s.readVersions.push(body.record?.blocks[0]?.state_revision);
   await new Promise(resolve=>s.releases.push(resolve));
  }
  return response;
 };
 const ctx=ui26.ctx,d={...window.__slider.dataset},el=document.querySelector('[data-act="gu-btn"]'),button={dataset:{...el.dataset}};
 const first=ctx.dispatch('gu:slider',{dataset:d,value:4}).then(r=>{s.completed.push(r.record.blocks[0].state_revision);return r});
 const second=ctx.dispatch('gu:slider',{dataset:d,value:5}).then(r=>{s.completed.push(r.record.blocks[0].state_revision);return r});
 s.done=Promise.allSettled([first,second,ctx.dispatch('gu-btn',button),ctx.dispatch('gu-btn',button)]).then(results=>{s.results=results.map(r=>({status:r.status,error:r.reason?.message,revision:r.value?.record?.blocks[0]?.state_revision}));return true});
 s.restoreFetch=()=>window.fetch=originalFetch;return true;
})()`);
for(let i=0;i<100;i++){if(await evaluate('window.__u14Queue.releases.length===1'))break;await delay(50)}
await check('delayed real Core readback holds first control and queued turn',`JSON.stringify(window.__u14Queue.versions)==='[0]' && window.__u14Queue.completed.length===0 && window.__u14Queue.turns.length===0 && window.__u14Queue.readVersions[0]===1`);
await evaluate('window.__u14Queue.releases[0]();true');
for(let i=0;i<100;i++){if(await evaluate('window.__u14Queue.releases.length===2'))break;await delay(50)}
await check('second real PUT uses acknowledged revision 1 and still holds turn',`JSON.stringify(window.__u14Queue.versions)==='[0,1]' && JSON.stringify(window.__u14Queue.completed)==='[1]' && window.__u14Queue.turns.length===0 && window.__u14Queue.readVersions[1]===2`);
await evaluate('window.__u14Queue.releases[1]();window.__u14Queue.done');
await check('both real PUTs return after trusted readback and duplicate turn claims once at revision 2',`window.__u14Queue.results.every(r=>r.status==='fulfilled') && JSON.stringify(window.__u14Queue.completed)==='[1,2]' && window.__u14Queue.turns.length===1 && window.__u14Queue.turns[0].state_revision===2 && window.__u14Queue.puts.every(r=>r.status===200)`);
await check('U13 projects real Core revision 2 without duplicate block or App',`(()=>{const m=Object.values(ui26.ctx.prototype.get('THREADS')).flat().find(m=>m.session_id==='session-a'&&m.message_id===window.__canonical);return m.ui.blocks[0].state_revision===2 && m.ui.blocks[0].state.hours===5 && window.__firstApp.isConnected && window.__firstWindow===window.__firstApp.contentWindow && document.querySelectorAll('iframe.gu-app').length===1})()`);
await writeFile(path.join(out,'queue-trace.json'),JSON.stringify(await evaluate(`({versions:__u14Queue.versions,readVersions:__u14Queue.readVersions,completed:__u14Queue.completed,turns:__u14Queue.turns,puts:__u14Queue.puts,results:__u14Queue.results})`),null,2)+'\n');
await evaluate('window.__u14Queue.restoreFetch();true');

 await delay(300);
 await check('slider retains App browsing context',`window.__firstApp===document.querySelector('iframe.gu-app') && window.__firstWindow===window.__firstApp.contentWindow && window.__appTicks[window.__appBoot]>window.__tickBefore`);
 await check('state PUT persisted on original canonical message',`(async()=>{const r=await fetch('/api/features/gu_renderer/blocks?session_id=session-a&message_id='+window.__canonical);const j=await r.json();return j.record.blocks[0].state.hours===5})()`);
 await shot('native-control.png');
 await writeFile(path.join(out,'pre-button.json'),JSON.stringify(await evaluate(`({ticks:window.__appTicks,boot:window.__appBoot,tickBefore:window.__tickBefore,sameNode:window.__firstApp===document.querySelector('iframe.gu-app'),button:document.querySelector('[data-act=\"gu-btn\"]').outerHTML,errors:window.__shellErrors})`)));
 // Button was immediately queued above; no second click.
 for(let i=0;i<300;i++){if(await evaluate(`document.querySelectorAll('#thread .bub').length>=4`))break;await delay(100);}
 await writeFile(path.join(out,'post-button.json'),JSON.stringify(await evaluate(`({ticks:window.__appTicks,boot:window.__appBoot,tickBefore:window.__tickBefore,sameNode:window.__firstApp===document.querySelector('iframe.gu-app'),errors:window.__shellErrors,thread:document.querySelector('#thread').textContent})`)));
 await check('U14 clicked native next turn includes chosen state',`document.querySelector('#thread').textContent.includes('Use 5 hours')`);
 await check('App continuity across actual next native turn',`window.__firstApp.isConnected && window.__firstApp.contentWindow===window.__firstWindow && window.__appTicks[window.__appBoot]>window.__tickBefore`);
 await check('canonical assistant feedback saves through U25',`(async()=>{const r=await fetch('/api/features/chat_feedback/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:'session-a',message_id:window.__canonical,rating:'up',expected_version:0,request_key:'browser-native-feedback'})});const j=await r.json();return r.ok&&j.applied===true})()`);
 await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});
 await check('iPad native layout remains in viewport',`document.documentElement.scrollWidth<=innerWidth+1`);
 await shot('native-ipad.png');
 await cdp('Page.reload');
 for(let i=0;i<150;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(100);}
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
 const report={boundary:'FULL_NATIVE_HOST_WITH_LOCAL_MODEL_HTTP_LEAF',childEnvironmentKeys:Object.keys(childEnv),sourceBefore,sourceAfter,checks,exceptions,consoleErrors,failure,state,profile};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({checks,exceptions:exceptions.length,failure,out},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length)process.exitCode=1;
}
