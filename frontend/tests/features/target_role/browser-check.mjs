import {existsSync} from 'node:fs';
import {homedir} from 'node:os';
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import {createServer} from 'node:net';
const evidenceRoot=process.env.UI26_BROWSER_EVIDENCE||'tests/features/target_role/evidence';await mkdir(evidenceRoot,{recursive:true});
const out=await mkdtemp(evidenceRoot+'/host-');console.log('Evidence: '+out);
const processes=[],checks=[],exceptions=[];let ws;
function stopCheck(){if(existsSync(homedir()+'/.control-plane/failover/STOP_REQUESTED'))throw Error('STOP_REQUESTED');}
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const start=(bin,args)=>{const p=spawn(bin,args,{stdio:['ignore','pipe','pipe'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});processes.push(p);let log='',spawnError;p.stdout.on('data',b=>log=(log+b).slice(-12000));p.stderr.on('data',b=>log=(log+b).slice(-12000));p.on('error',e=>{spawnError=e;log=(log+e.stack).slice(-12000);});return {p,log:()=>log,error:()=>spawnError};};
async function ready(url,child){for(const deadline=Date.now()+60000;Date.now()<deadline;){
 stopCheck();if(child.p.exitCode!==null || child.p.signalCode!==null || child.error())throw Error('Child failed before ready: '+url+'\n'+child.log());
 try{if((await fetch(url,{signal:AbortSignal.timeout(1000)})).ok)return;}catch{}await delay(200);
}throw Error('Not ready: '+url+'\n'+child.log());}
let hostLog,chromeLog,diagnostic;const events=[];
try{
 stopCheck();
 for(const port of [18310,18319])await new Promise((resolve,reject)=>{const s=createServer();s.once('error',reject);s.listen(port,'127.0.0.1',()=>s.close(resolve));});
 hostLog=start(process.env.UI26_PYTHON||'python3',['tests/features/target_role/browser_host.py']);await ready('http://127.0.0.1:18310/api/health',hostLog);
 const profile=await mkdtemp('/tmp/u01-chrome-');
 chromeLog=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18319','--user-data-dir='+profile,'about:blank']);
 await ready('http://127.0.0.1:18319/json/version',chromeLog);
 const tabs=await(await fetch('http://127.0.0.1:18319/json/list')).json();ws=new WebSocket(tabs.find(x=>x.type==='page').webSocketDebuggerUrl);
 await new Promise((res,rej)=>{ws.onopen=res;ws.onerror=rej;});
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.method && /^(Network|Runtime.console)/.test(m.method)){events.push(m);if(events.length>500)events.shift();}if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);};
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{stopCheck();const key=++id;pending.set(key,{resolve,reject});ws.send(JSON.stringify({id:key,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,timeout:10000});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 diagnostic=async()=>{await writeFile(out+'/diagnostic.json',JSON.stringify({events,state:await evaluate(`({ready:window.ui26?.ready,failed:window.ui26?.failed,input:document.querySelector('#input')?.value,toolbar:document.querySelector('[data-chat-toolbar]')?.textContent,messages:[...document.querySelectorAll('#thread .mine,#thread .grp > .bub')].map(n=>({dataset:{...n.dataset},text:n.textContent})),dom:document.documentElement.outerHTML})`)},null,2));};
 const check=async(name,expression)=>{let result;for(let i=0;i<40;i++){result=await evaluate(expression);if(result===true)break;await delay(50);}if(result!==true)await writeFile(out+'/failed-dom.txt',await evaluate('document.body.innerText'));assert.equal(result,true,name);checks.push({name,status:'PASS'});};
 const screenshot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(out+'/'+name,Buffer.from(r.data,'base64'));};
 await cdp('Runtime.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18310/'});
 for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(50);}
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

 const preview=process.env.MIMI_READONLY_CHAT_PREVIEW==='1';
 await check('actual default feature mounts in native shell',preview
  ? `window.ui26?.ready===true && window.ui26.mounted.includes('target_role') && !!document.querySelector('#thread')`
  : `window.ui26?.mounted.includes('target_role') && window.ui26.failed.length===0 && !!document.querySelector('#mimi-body')`);
 await check('native history uses authoritative message IDs',`document.querySelector('[data-message-id="32"]')?.textContent.includes('全文')`);
 if(preview){
  const readCount=()=>evaluate("fetch('/api/features/target_role/test-read-only-preview-stats').then(r=>r.json()).then(x=>x.requests)");
  await check('model text naming a preview never enables one',`document.querySelector('[data-message-id="32"]').textContent.includes('model-text-only') && !document.querySelector('[data-chat-app-preview]')`);
  assert.equal(await readCount(),0);
  await evaluate(`document.querySelector('[data-act="mention-menu"]').click();true`);
  await check('normal composer selects an authorized local seat',`!!document.querySelector('#menu [data-id="seat-b"]')`);
  await evaluate(`document.querySelector('#menu [data-id="seat-b"]').click();document.querySelector('#input').value='Open local read-only app';document.querySelector('#composer').requestSubmit();true`);
  await check('new chat turn exposes a preview after automatic native history readback, before reload',`!!document.querySelector('[data-message-id="34"] [data-chat-app-preview] button') && !document.querySelector('[data-chat-app-frame]')`);
  assert.equal(await readCount(),1);
  await evaluate(`document.querySelector('[data-message-id="34"] [data-chat-app-preview] button').click()`);
  await check('actual click opens scriptless isolated resource from real stdio MCP',`(()=>{const f=document.querySelector('[data-chat-app-frame]');return !!f&&f.getAttribute('sandbox')===''&&f.srcdoc.includes('Rendered local MCP result')})()`);
  assert.equal(await readCount(),2);
  await delay(4700);  // Allow the unrelated isolated-harness route warning to expire naturally.
  await screenshot('read-only-chat-app.png');
  await cdp('Page.reload');await delay(100);
  await check('chat reload restores button but does not re-read or rerun MCP',`!!document.querySelector('[data-message-id="34"] [data-chat-app-preview] button') && !document.querySelector('[data-chat-app-frame]')`);
  assert.equal(await readCount(),2);
 }else{

 await evaluate(`document.querySelector('[data-act="mention-menu"]').click();true`);await delay(80);
 await check('same-name menu retains two distinct stable IDs',`document.querySelector('#menu [data-id="seat-a"]')?.textContent.includes('同名') && document.querySelector('#menu [data-id="seat-b"]')?.textContent.includes('同名')`);
 await evaluate(`document.querySelector('#menu [data-id="seat-b"]').click();document.querySelector('#input').value='browser target test';document.querySelector('#composer').requestSubmit();true`);
 for(let i=0;i<100;i++){if(await evaluate(`document.querySelector('[data-chat-toolbar]')?.textContent.includes('已完成')`))break;await delay(50);}
 await check('accepted native turn clears the unchanged draft',`document.querySelector('#input').value===''`);
 await check('real action carries selected seat and run receipt',`document.querySelector('[data-chat-toolbar]').textContent.includes('seat-b') && document.querySelector('[data-chat-toolbar]').textContent.includes('run-1')`);
 await check('stream identity binds saved native output without duplicate pending rows',`(()=>{const m=document.querySelector('#thread .grp > .bub[data-session-id="s1"][data-message-id="34"]');return m?.dataset.nativeIdentity==='verified' && m.dataset.runId==='run-1' && m.querySelector('[data-chat-text]')?.textContent==='全文' && document.querySelectorAll('#thread > .mine,#thread > .grp > .bub').length===4 && !document.querySelector('#thread [data-native-identity="pending"]')})()`);
 await check('speaker avatar is selected stable seat',`document.querySelector('#thread .grp:last-of-type .who')?.textContent.includes('同名') && document.querySelector('#thread .seatmini use')?.getAttribute('href')==='#d-research'`);
 await screenshot('desktop-target.png');
 await cdp('Page.reload');await delay(100);
 await check('reload restores native history and P1-confirmed target avatar',`window.ui26?.ready===true && document.querySelector('[data-message-id="34"]')?.textContent.includes('全文') && document.querySelector('#thread .grp:last-of-type .who')?.textContent.includes('同名')`);
 await evaluate(`document.querySelector('[data-act="mention-menu"]').click();true`);await delay(60);
 await evaluate(`document.querySelector('#menu [data-id="seat-paused"]').click();document.querySelector('#input').value='retain rejected draft';document.querySelector('#composer').requestSubmit();true`);await delay(180);
 await check('unavailable seat rejection keeps draft and exposes reason',`document.querySelector('#input').value==='retain rejected draft' && document.querySelector('[data-chat-toolbar]').textContent.includes('未派出') && document.querySelector('#shell-status').textContent.includes('paused')`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open-seat',{seat_id:'seat-a'}).then(()=>true)`);await delay(50);
 await check('seat navigation binds stable identity',`window.ui26.ctx.prototype.get('view')==='seat-a'`);
 await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});await delay(60);await screenshot('ipad-target.png');
 await check('iPad native layout remains within viewport',`document.documentElement.scrollWidth<=innerWidth+1`);
 await evaluate(`fetch('/api/features/target_role/test-empty',{method:'POST'}).then(r=>r.json())`);
 await cdp('Page.reload');await delay(100);
 await check('empty native session list keeps creation visible',`window.ui26?.ready===true && document.querySelector('[data-chat-toolbar]')?.textContent.includes('请创建或选择会话') && !!document.querySelector('[data-act="chat:new"]')`);
 await evaluate(`document.querySelector('[data-act="chat:new"]').click();true`);
 await check('new-session action binds actual returned native ID',`document.querySelector('#ident small')?.textContent.includes('snew') && !document.querySelector('#thread').textContent.includes('导师')`);
 }
 assert.deepEqual(exceptions,[]);checks.push({name:'no uncaught browser exceptions',status:'PASS'});
 await diagnostic();
 await writeFile(out+'/browser.json',JSON.stringify({status:'PASS',stage:preview?'normal_chat_browser_to_real_local_MCP_passive_readback':'actual_I0_host_browser_with_Hermes_fixture_and_real_P1',checks,exceptions},null,2));console.log(JSON.stringify(checks,null,2));
}catch(error){if(diagnostic)await diagnostic().catch(console.error);await writeFile(out+'/browser.json',JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack},null,2));console.error(error);process.exitCode=1;}
finally{ws?.close();for(const p of processes.reverse()){if(p.exitCode===null && p.signalCode===null && p.pid){const ended=new Promise(r=>p.once('exit',r));p.kill('SIGTERM');await Promise.race([ended,delay(4000)]);if(p.exitCode===null && p.signalCode===null){p.kill('SIGKILL');await ended;}}}if(hostLog)await writeFile(out+'/browser-host.log',hostLog.log());if(chromeLog)await writeFile(out+'/browser-chrome.log',chromeLog.log());}
