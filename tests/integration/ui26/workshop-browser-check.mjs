// Actual candidate UI + actual app/Core/P5, with explicitly synthetic native HTTP.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
const root=process.cwd(),out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt7/workshop-browser');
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
 start('host',python,['tools/run-ui26.py','--python',python,'--backend','.local/backend','--state-root',state,'--factory','tests/integration/ui26/workshop_browser_host.py','--test-config','--port','18265']);
 await waitFor('http://127.0.0.1:18265/api/health');
 start('chrome',chrome,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank']);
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
 await check('all original features mount with same native P5 host',`window.ui26.mounted.length===25 && window.ui26.failed.length===0`);
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'c0'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('tdetail',{id:'native-candidate'}).then(()=>true)`);
 for(let i=0;i<100;i++){if(await evaluate(`!!document.querySelector('[data-workshop-accept]') && !!document.querySelector('[data-delivery-task]')`))break;await delay(50);}
 await check('U19 and U20 actual controls coexist in task detail',`!!document.querySelector('[data-workshop-accept]') && !!document.querySelector('[data-delivery-task]')`);
 await evaluate(`(async()=>{window.__accepted=await window.ui26.ctx.dispatch('task:accept',{id:'native-candidate'});return true})()`);
 await check('UI U19 executes actual candidate/checks and accepts',`window.__accepted.accepted===true && window.__accepted.evidence.every(e=>e.outcome==='PASS') && document.querySelector('[data-workshop-accept]').textContent.includes('验收通过')`);
 await evaluate(`(async()=>{window.__delivered=await window.ui26.ctx.dispatch('task:deliver',{id:'native-candidate'});return true})()`);
 await check('UI U20 actual local CAS and exact authoritative readback',`window.__delivered.delivered===true && window.__delivered.observed_version===window.__accepted.combined_sha && window.__delivered.result_refs.length>0 && document.querySelector('[data-delivery-task]').textContent.includes('交付成功')`);
 await evaluate(`(async()=>{window.__again=await window.ui26.ctx.dispatch('delivery-query',{id:'native-candidate'});return true})()`);
 await check('UI U20 repeat follows same operation',`window.__again.op_id===window.__delivered.op_id && window.__again.state==='SUCCEEDED'`);
 await shot('workshop-delivered.png');
 await evaluate(`window.ui26.ctx.dispatch('workers').then(()=>true)`);await delay(100);
 await check('U21 actual incident is visible beside native workers',`!!document.querySelector('[data-u21-incident="browser-incident"]')`);
 await evaluate(`window.ui26.ctx.dispatch('flag',{id:'browser-incident',value:'ok'}).then(()=>true)`);
 await check('U21 UI decision persists',`document.querySelector('[data-u21-incident="browser-incident"]').textContent.includes('决定已记录')`);
 await evaluate(`window.ui26.ctx.dispatch('flag-undo',{id:'browser-incident'}).then(()=>true)`);
 await check('U21 UI correction reopens the incident',`document.querySelector('[data-u21-incident="browser-incident"]').textContent.includes('已追加更正')`);
 await shot('workshop-correction.png');
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 for(let i=0;i<100;i++){if(await evaluate(`!!document.querySelector('[data-approval-host-card][data-approval-id="isolated-card"]')`))break;await delay(50);}
 await check('U11 real authority card mounts through existing session event without demo ask',`!!document.querySelector('[data-approval-host-card][data-approval-id="isolated-card"]') && document.querySelector('[data-approval-id="isolated-card"]').dataset.runId==='isolated-native-boundary-run'`);
 await check('approval card creates no synthetic native chat rows',`Object.values(window.ui26.ctx.prototype.get('THREADS')).flat().every(m=>!m.ask&&!String(m.message_id||'').startsWith('ui_card_')) && document.querySelectorAll('#thread .bub').length===0`);
 await shot('approval-without-native-row.png');
 await writeFile(path.join(out,'final-dom.html'),await evaluate('document.documentElement.outerHTML'));
}catch(error){failure=error.stack;}
finally{
 if(socket){try{socket.close();}catch{}}
 for(const p of processes.reverse()){if(p.exitCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null)p.kill('SIGTERM');}}
 for(const [name,log]of Object.entries(logs))await writeFile(path.join(out,name+'.log'),log);
 const sourceAfter=await sources();
 if(JSON.stringify(sourceBefore)!==JSON.stringify(sourceAfter))failure=(failure||'')+' source changed during browser verification';
 const report={boundary:'REAL_APP_P5_INTEGRATION_CHECKS_LOCAL_GIT_CAS_WITH_NATIVE_HTTP_ACCOUNT_FIXTURES',childEnvironmentKeys:Object.keys(childEnv),sourceBefore,sourceAfter,checks,exceptions,consoleErrors,failure,state,profile};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({checks,exceptions:exceptions.length,failure,out},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length)process.exitCode=1;
}
