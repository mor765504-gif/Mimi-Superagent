import {existsSync} from 'node:fs';
import {homedir} from 'node:os';
// Actual I0 browser shell, U12 production actions, temp Core + native queue.
// All external readers/channel evidence synthetic; never a live/independent claim.
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=process.cwd(), evidenceRoot=path.join(root,'tests/features/notifications/evidence');
await mkdir(evidenceRoot,{recursive:true});
const out=await mkdtemp(path.join(evidenceRoot,'host-'));console.log('Evidence: '+out);
function stopCheck(){if(existsSync(homedir()+'/.control-plane/failover/STOP_REQUESTED'))throw Error('STOP_REQUESTED');}
const delay = ms => new Promise(resolve=>setTimeout(resolve,ms));
const processes=[], checks=[], exceptions=[];
let socket,diagnostic;const events=[];
const start=(cmd,args,name)=>{
  const p=spawn(cmd,args,{cwd:root,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['ignore','pipe','pipe']});
  const r={p,name,output:'',error:null}; processes.push(r);
  p.on('error',e=>r.error=e); p.stdout.on('data',b=>r.output+=b); p.stderr.on('data',b=>r.output+=b); return r;
};
async function waitFor(url,r){
  for(let i=0;i<100;i++){
    stopCheck();if(r.error||r.p.exitCode!==null||r.p.signalCode!==null) throw Error(r.output+String(r.error||''));
    try{const result=await fetch(url,{signal:AbortSignal.timeout(1000)});if(result.ok)return result;}catch{}
    await delay(80);
  }
  throw Error('Timed out '+url+'\n'+r.output);
}
try{
  stopCheck();
  for(const port of [18420,18429]) await new Promise((resolve,reject)=>{
    const s=createServer();s.once('error',reject);s.listen(port,'127.0.0.1',()=>s.close(resolve));
  });
  const host=start(process.env.UI26_PYTHON||'python3',['-B','tests/features/notifications/serve_fixture.py'],'host');
  await waitFor('http://127.0.0.1:18420/api/health',host);
  const profile=await mkdtemp('/private/tmp/u12-browser-');
  const chrome=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
    '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking',
    '--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints',
    '--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18429',`--user-data-dir=${profile}`,'about:blank'],'chrome');
  await waitFor('http://127.0.0.1:18429/json/version',chrome);
  const pages=await (await fetch('http://127.0.0.1:18429/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let id=0;const pending=new Map();
  socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method && /^(Network|Runtime.console)/.test(m.method)){events.push(m);if(events.length>500)events.shift();}if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{stopCheck();const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
  const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,timeout:10000});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  diagnostic=async()=>{await writeFile(path.join(out,'diagnostic.json'),JSON.stringify({events,state:await evaluate(`({ready:window.ui26?.ready,failed:window.ui26?.failed,url:location.href,dom:document.documentElement.outerHTML})`)},null,2));};
  const until=async expression=>{for(let i=0;i<100;i++){if(await evaluate(expression))return;await delay(60);}throw Error('Condition timed out: '+expression);};
  const check=async(name,expression)=>{assert.equal(await evaluate(expression),true,name);checks.push({name,status:'PASS'});};
  const click=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click(); true`);
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
  await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  await cdp('Page.navigate',{url:'http://127.0.0.1:18420/'});
  await until('window.ui26?.ready === true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await check('I0 real registry mounts notifications',`['target_role','notifications'].every(id=>window.ui26.mounted.includes(id)) && window.ui26.failed.length === 0`);
  await evaluate(`window.ui26.ctx.prototype.call('showPanelWide'); window.ui26.ctx.prototype.call('renderPanel'); true`);
  await until(`!!document.querySelector('[data-act="notifications-open"]')`);
  await check('mounting and opening causes zero notification records',`(async()=>{const e=await(await fetch('/api/features/notifications/test-evidence')).json();return e.items.length===0 && e.queue.length===0})()`);
  await click('[data-act="notifications-open"]');
  await until(`document.querySelector('#p-body').textContent.includes('通知中心')`);
  await check('native mascot preserved',`!!document.querySelector('#mimi-body') && !!document.querySelector('#thread .hero')`);
  // Native source identities are injected as upstream fixtures through original ports.
  await evaluate(`window.ui26.ctx.prototype.set('panelSub','feed-source:bilibili:BV-native'); window.ui26.ctx.prototype.call('renderPanel'); true`);
  await until(`!!document.querySelector('[data-notifications-region="feed"] [data-act="notification-compose"]')`);
  await click('[data-notifications-region="feed"] [data-act="notification-compose"]');
  await until(`document.querySelector('#notification-channel')?.options.length === 1`);
  await check('opening source composer never sends',`(async()=>{const e=await(await fetch('/api/features/notifications/test-evidence')).json();return e.items.length===0 && e.queue.length===0})()`);
  await click('[data-act="notification-send"]');
  await until(`!!document.querySelector('[data-notification-id]')`);
  await check('explicit send shows queued only and native content identity',`document.querySelector('[data-notification-id]').textContent.includes('queued · 排队中') && !document.querySelector('[data-notification-id]').textContent.includes('已送达')`);
  await evaluate(`(async()=>{window.firstItem=(await (await fetch('/api/features/notifications/items')).json()).items[0]; return true;})()`);
  await click('[data-act="notification-read"]');
  await until(`document.querySelector('[data-notification-id]').textContent.includes('已读') && !document.querySelector('[data-notification-id]').textContent.includes('未读')`);
  const beforeReload=await evaluate('performance.timeOrigin');
  await cdp('Page.reload');
  await until(`performance.timeOrigin!==${beforeReload} && window.ui26?.ready === true`);
  checks.push({name:'reload reaches a new document with fresh ready state',status:'PASS'});
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await evaluate(`window.ui26.ctx.prototype.call('showPanelWide');window.ui26.ctx.prototype.call('renderPanel');true`);
  await until(`!!document.querySelector('[data-act="notifications-open"]')`);
  await click('[data-act="notifications-open"]');
  await check('read persists across actual page reload',`document.querySelector('[data-notification-id]').textContent.includes('已读') && !document.querySelector('[data-notification-id]').textContent.includes('未读')`);
  // Bind through the real U01 history adapter; never decorate or inject THREADS.
  await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
  await until(`!!document.querySelector('#thread > .grp > .bub[data-session-id="session-a"][data-message-id="message-a"] > [data-notifications-region="message"] [data-act="notification-compose"]')`);
  await check('U01 native history produces authoritative outer message identity',`(()=>{const m=document.querySelector('#thread > .grp > .bub[data-session-id="session-a"][data-message-id="message-a"]');return m?.dataset.nativeIdentity==='verified' && m.querySelector('[data-chat-text]')?.textContent==='Real reader synthetic content' && !m.querySelector('[data-chat-text] [data-notifications-region]')})()`);
  await click('#thread > .grp > .bub[data-session-id="session-a"][data-message-id="message-a"] > [data-notifications-region="message"] [data-act="notification-compose"]');
  await until(`document.querySelector('#notification-channel')?.options.length === 1`);
  await check('opening native message composer does not enqueue',`(async()=>{const e=await(await fetch('/api/features/notifications/test-evidence')).json();return e.items.length===1 && e.queue.length===1})()`);
  await click('[data-act="notification-send"]');
  await until(`document.querySelectorAll('[data-notification-id]').length === 2`);
  await check('message notification preserves session and message ids',`(async()=> (await (await fetch('/api/features/notifications/items')).json()).items.some(i=>i.reference.session_id==='session-a' && i.reference.message_id==='message-a'))()`);
  await click('#thread > .grp > .bub[data-session-id="session-a"][data-message-id="message-a"] > [data-notifications-region="message"] [data-act="notification-compose"]');
  await until(`document.querySelector('#notification-channel')?.options.length === 1`);
  await click('[data-act="notification-send"]');
  await until(`!document.querySelector('[data-act="notification-send"]')`);
  await check('duplicate explicit message action merges instead of enqueueing another notification',`(async()=> (await (await fetch('/api/features/notifications/items')).json()).items.length === 2)()`);
  const nativeEvidence=await evaluate(`fetch('/api/features/notifications/test-evidence').then(r=>r.json())`);
  assert.equal(nativeEvidence.queue.length,2,'dedup preserves exactly two actual queue envelopes');
  for(const item of nativeEvidence.items){
    const envelope=nativeEvidence.queue.find(q=>q.id===item.outbox_id);
    const reservation=nativeEvidence.reservations.find(r=>r.outbox_id===item.outbox_id);
    assert.ok(envelope,'Core receipt identifies on-disk outbox envelope');
    assert.equal(envelope.dedupe_key,reservation.outbox_key);
    assert.deepEqual(JSON.parse(reservation.reference),item.reference);
    assert.equal(item.status,'queued');assert.equal(item.delivered,false);
    assert.ok(!item.remote_receipt_id,'no fabricated delivery ACK');
    if(item.reference.message_id){
      const source=nativeEvidence.history.data.find(m=>m.id===item.reference.message_id && m.session_id===item.reference.session_id);
      assert.ok(source);assert.equal(envelope.body.content,source.content);
    }
  }
  checks.push({name:'same native source IDs bind real Core reservations and queued outbox receipts',status:'PASS'});
  await writeFile(path.join(out,'native-source-outbox.json'),JSON.stringify(nativeEvidence,null,2));
  const image=await cdp('Page.captureScreenshot',{format:'png'});
  await writeFile(path.join(out,'desktop.png'),Buffer.from(image.data,'base64'));
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await evaluate(`window.ui26.ctx.prototype.call('showPanelWide');true`);await delay(100);
  await check('mobile page fits viewport',`document.documentElement.scrollWidth <= innerWidth+1`);
  const mobile=await cdp('Page.captureScreenshot',{format:'png'});
  await writeFile(path.join(out,'mobile.png'),Buffer.from(mobile.data,'base64'));
  assert.deepEqual(exceptions,[]);
  await diagnostic();
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'PASS',stage:'isolated_browser_fixture',checks,exceptions,scope:'Actual I0 shell + U12 + Core/outbox; source/channel transports synthetic; not live or independent acceptance'},null,2));
  console.log(JSON.stringify({status:'PASS',checks},null,2));
}catch(error){
  if(diagnostic)await diagnostic().catch(console.error);
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack},null,2));
  console.error(error);process.exitCode=1;
}finally{
  socket?.close();
  for(const r of processes.reverse()){
    if(r.p.exitCode===null&&r.p.signalCode===null&&!r.error){const ended=new Promise(resolve=>r.p.once('exit',resolve));r.p.kill(r.name==='host'?'SIGINT':'SIGTERM');await Promise.race([ended,delay(4000)]);if(r.p.exitCode===null&&r.p.signalCode===null){r.p.kill('SIGKILL');await ended;}}
    await writeFile(path.join(out,r.name+'.log'),r.output);
  }
}
