// Real read-only I0 candidate composition; only U12's source is supplied by CDP.
// Native Hermes/model/provider responses remain I0's explicit protocol fixtures.
import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdir, mkdtemp, readFile, writeFile, readdir} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=process.cwd(), candidate=path.resolve(process.env.U12_I0_ROOT||'../I0');
const phase=process.argv[2];
assert.ok(['red','green'].includes(phase),'choose red or green');
const evidenceRoot=path.join(root,'tests/features/notifications/attempt3');
const output=path.resolve(process.env.U12_EVIDENCE_DIR||path.join(evidenceRoot,phase));
assert.ok(output.startsWith(evidenceRoot+path.sep),'evidence stays in owned tests');
await mkdir(output); // Refuse to overwrite an earlier run or its failures.
const source=path.join(root,phase==='red'?'tests/features/notifications/attempt3/feature-before.js':'web/features/notifications/feature.js');
const moduleBytes=await readFile(source);
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const state=await mkdtemp('/private/tmp/u12-a3-state-'),profile=await mkdtemp('/private/tmp/u12-a3-chrome-');
const python=process.env.UI26_PYTHON||'/private/tmp/ui26-i0-a5-runtime/bin/python';
const port=Number(process.env.U12_TEST_PORT||18269),origin=`http://127.0.0.1:${port}`;
const env=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
Object.assign(env,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'});
const children=[],logs={},checks=[],exceptions=[],requests=[],networkViolations=[];
const delay=ms=>new Promise(r=>setTimeout(r,ms));
function stopCheck(){return readFile('/Users/run176504/.control-plane/failover/STOP_REQUESTED').then(()=>{throw Error('STOP_REQUESTED')},e=>{if(e.code!=='ENOENT')throw e});}
function start(name,command,args){const p=spawn(command,args,{cwd:candidate,env,stdio:['ignore','pipe','pipe']});children.push(p);logs[name]='';for(const stream of [p.stdout,p.stderr])stream.on('data',b=>logs[name]+=b);p.on('error',e=>logs[name]+=e.message);return p;}
async function until(fn,label){for(let i=0;i<200;i++){if(await fn())return;await delay(75);}throw Error('Timeout: '+label);}
async function inventory(){
 const files=['index.html','tools/run-ui26.py','tests/integration/ui26/isolated_host.py','server/app.py','server/shared/ui26_host.py','web/features/notifications/feature.js'];
 for(const dir of ['web/shell','web/features/target_role','web/shared/chat','web/features/gu_renderer','web/features/gu_actions','web/shared/genui'])
  for(const f of await readdir(path.join(candidate,dir)))if(f.endsWith('.js'))files.push(`${dir}/${f}`);
 files.push('web/shared/genui-state.js');
 const result={};for(const f of files)result[f]=hash(await readFile(path.join(candidate,f)));return result;
}
const sourceBefore=await inventory();
let socket,cdp,evaluate,failure,served=0;
async function check(name,expression){try{const actual=await evaluate(expression);checks.push({name,status:actual===true?'PASS':'FAIL',actual});}catch(e){checks.push({name,status:'FAIL',error:e.message});}}
try{
 await stopCheck();
 // Refuse to attach to a pre-existing host.
 let occupied=false;try{await fetch(origin+'/api/health');occupied=true;}catch{}assert.equal(occupied,false,'isolated port must be unused');
 start('host',python,['tools/run-ui26.py','--python',python,'--backend','.local/backend','--state-root',state,'--factory','tests/integration/ui26/isolated_host.py','--test-config','--port',String(port)]);
 await until(async()=>{try{return(await fetch(origin+'/api/health')).ok}catch{return false}},'host startup');
 start('chrome',process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
  '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
  '--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank']);
 let debugPort;
 await until(async()=>{try{debugPort=Number((await readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);return !!debugPort}catch{return false}},'isolated CDP startup');
 const pages=await(await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let next=0;const pending=new Map();
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
 socket.addEventListener('message',event=>{
  const m=JSON.parse(event.data);
  if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
  else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);
  else if(m.method==='Fetch.requestPaused'){
   const {requestId,request}=m.params,u=new URL(request.url);
   if(u.origin!==origin){networkViolations.push(request.url);void cdp('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});}
   else if(u.pathname==='/web/features/notifications/feature.js'){
    served++;void cdp('Fetch.fulfillRequest',{requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'text/javascript'}],body:moduleBytes.toString('base64')});
   }else{if(u.pathname.startsWith('/api/'))requests.push({method:request.method,path:u.pathname});void cdp('Fetch.continueRequest',{requestId});}
  }
 });
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
 await cdp('Network.setCookie',{name:'ui26_test_session',value:(await readFile(path.join(state,'browser-session-token'),'utf8')).trim(),url:origin,httpOnly:true,sameSite:'Strict'});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:origin+'/'});
 await until(()=>evaluate('window.ui26?.ready===true'),'actual UI ready');
 await check('actual U01 U12 U13 U14 features mount',`['target_role','notifications','gu_renderer','gu_actions'].every(x=>window.ui26.mounted.includes(x)) && window.ui26.failed.length===0`);
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'})).then(()=>true)`);
 await evaluate(`document.querySelector('#input').value='U12 attempt3 fixed composition turn';document.querySelector('#composer').requestSubmit();true`);
 await until(()=>evaluate(`document.querySelector('[data-chat-toolbar]')?.textContent.includes('已完成') && !!document.querySelector('[data-gu-block] [data-act="gu-btn"]')`),'native fixture turn renders actual GenUI');
 for(const [label,width,height] of [['desktop',1440,1000],['ipad',820,1180]]){
  await stopCheck();
  await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await delay(350);
  await check(`${label}: combined U01 message and U13/U14 control`, `!!document.querySelector('#thread > .grp > .bub[data-session-id][data-message-id] [data-gu-block] [data-act="gu-btn"]')`);
  // I0's exact mandatory composition assertion, unchanged.
  await check(`${label}: I0 nested-button assertion`,`document.querySelectorAll('[data-gu-block] button button').length===0 && !document.querySelector('[data-gu-block] button [data-act="notification-compose"]')`);
  await check(`${label}: no notification decoration on any generated descendant`,`!document.querySelector('[data-gu-block] [data-notifications-region]') && !document.querySelector('.gu-tabs [data-notifications-region]')`);
  await check(`${label}: Continue label and native identity remain intact`,`(()=>{const b=document.querySelector('[data-act="gu-btn"]'),m=b.closest('.bub');return b.textContent==='Continue' && !b.disabled && b.dataset.messageId===m.dataset.messageId && b.dataset.sessionId===m.dataset.sessionId && !!b.dataset.blockId})()`);
  await check(`${label}: exactly one direct notification per authoritative outer message`,`(()=>{const nodes=[...document.querySelectorAll('#thread > .mine[data-session-id][data-message-id],#thread > .grp > .bub[data-session-id][data-message-id]')];return nodes.length===2 && nodes.every(n=>{const r=n.querySelectorAll(':scope > [data-notifications-region="message"]');return r.length===1 && r[0].querySelectorAll('[data-act="notification-compose"]').length===1 && JSON.parse(r[0].querySelector('button').dataset.reference).message_id===n.dataset.messageId})})()`);
  await evaluate(`window.u12Continue=document.querySelector('[data-act="gu-btn"]');window.u12Slider=document.querySelector('[data-gu-slider]');window.u12ContinueMarkup=window.u12Continue.outerHTML;true`);
  await evaluate(`window.ui26.ctx.emit('shell:render-thread',{});window.ui26.ctx.emit('shell:ready',{});true`);await delay(150);
  await check(`${label}: repeated U12 paint preserves actual controls`,`window.u12Continue===document.querySelector('[data-act="gu-btn"]') && window.u12Slider===document.querySelector('[data-gu-slider]') && window.u12Continue.outerHTML===window.u12ContinueMarkup`);
  await check(`${label}: viewport contains chat`,`document.documentElement.scrollWidth<=innerWidth+1`);
  const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(output,label+'-chat.png'),Buffer.from(shot.data,'base64'));
  await writeFile(path.join(output,label+'-dom.html'),await evaluate('document.documentElement.outerHTML'));
  await evaluate(`document.querySelector('[data-act="m-src"]').click();true`);
  await until(()=>evaluate(`document.querySelectorAll('.gu-tabs button').length===3`),'actual U13 source tabs');
  await check(`${label}: source tabs keep labels and contain no notification controls`,`(()=>{const tabs=[...document.querySelectorAll('.gu-tabs button')];return tabs.map(b=>b.textContent).join('|')==='秘秘写的|企业微信里|诊断' && !document.querySelector('.gu-tabs [data-notifications-region]') && !document.querySelector('.gu-tabs button button')})()`);
  await evaluate(`document.querySelector('.gu-tabs [data-v="plain"]').click();true`);
  await check(`${label}: U13/U14 plain tab action remains intact`,`document.querySelector('.gu-tabs [data-v="plain"]').getAttribute('aria-selected')==='true' && document.querySelector('.gu-src pre').textContent.includes('Use selected hours')`);
  await evaluate(`document.querySelector('[data-act="m-src"]').click();true`);
  await until(()=>evaluate(`!!document.querySelector('[data-act="gu-btn"]')`),'return to actual rendered block');
 }
 // Both desktop and iPad use the actual U12 action; opening must not enqueue.
 for(const [label,width,height] of [['desktop',1440,1000],['ipad',820,1180]]){
  await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});
  await evaluate(`document.querySelector('#thread > .grp > .bub > [data-notifications-region="message"] [data-act="notification-compose"]').click();true`);
  await until(()=>evaluate(`!!document.querySelector('#notification-channel')`),'actual notification compose');
  await check(`${label}: notification opens for authoritative message without sending`,`(async()=>{const m=document.querySelector('#thread > .grp > .bub');return document.querySelector('#p-body').textContent.includes(m.dataset.messageId) && (await(await fetch('/api/features/notifications/items')).json()).items.length===0})()`);
  await evaluate(`window.ui26.ctx.dispatch('notification-cancel').then(()=>true)`);
 }
 const noSend=!requests.some(r=>r.method==='POST'&&r.path.includes('/notifications/'));
 checks.push({name:'no notification POST or real send',status:noSend?'PASS':'FAIL',actual:noSend});
 assert.equal(served,1,'exact U12 module was served once');
 await stopCheck();
}catch(error){failure=error.stack;}
finally{
 if(socket)socket.close();
 for(const p of children.reverse()){if(p.exitCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(4000)]);if(p.exitCode===null)p.kill('SIGTERM');}}
 for(const [name,log]of Object.entries(logs))await writeFile(path.join(output,name+'.log'),log);
 const sourceAfter=await inventory();if(JSON.stringify(sourceAfter)!==JSON.stringify(sourceBefore))failure=(failure||'')+' candidate source drifted';
 const report={phase,evidenceLevel:'REAL_I0_APP_CORE_P5_AND_U01_U13_U14_DOM_WITH_NATIVE_PROTOCOL_FIXTURE_AND_U12_SOURCE_OVERLAY',fixedLab:'70262a593b90115a921727a0be932c955af40966',fixedBackend:'30feeb7a471fc83171d628ca0198facc8cd2ff38',candidate,source,moduleSHA256:hash(moduleBytes),sourceBefore,sourceAfter,checks,exceptions,requests,networkViolations,failure,state,profile};
 await writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({phase,checks,exceptions:exceptions.length,networkViolations,failure,output},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length||networkViolations.length)process.exitCode=1;
}
