import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';
const out=path.resolve(process.env.UI26_EVIDENCE_DIR||'tests/features/mimi_tasks/evidence');await mkdir(out,{recursive:true});
const children=[],checks=[],exceptions=[];let socket;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function start(command,args){const p=spawn(command,args,{stdio:['ignore','pipe','pipe']});children.push(p);let output='';p.stdout.on('data',x=>output+=x);p.stderr.on('data',x=>output+=x);p.on('error',x=>output+=x);return()=>output;}
async function waitURL(url){for(let n=0;n<100;n++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('Timed out '+url);}
let hostLog=()=>'',chromeLog=()=>'';
try{
 hostLog=start(process.env.PYTHON_BIN||'python3.11',['tests/features/mimi_tasks/browser_host.py']);
 await waitURL('http://127.0.0.1:18340/api/health');
 const profile=await mkdtemp('/tmp/u04-chrome-');
 chromeLog=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18349',`--user-data-dir=${profile}`,'about:blank']);
 await waitURL('http://127.0.0.1:18349/json/version');
 const pages=await(await fetch('http://127.0.0.1:18349/json/list')).json();socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let next=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const until=async(expression,name)=>{const deadline=Date.now()+15000;while(Date.now()<deadline){if(await evaluate(expression)){checks.push({name,status:'PASS'});return;}await delay(50);}throw Error('DOM check failed: '+name+' '+JSON.stringify(await evaluate('({ready:window.ui26?.ready,failed:window.ui26?.failed,mounted:window.ui26?.mounted,text:document.body.innerText.slice(-2000),view:window.ui26?.ctx.prototype.get("view")})')));};
 const click=async selector=>{
  await evaluate(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('Missing '+${JSON.stringify(selector)});el.scrollIntoView({block:'center',behavior:'instant'});return true;})()`);
  await delay(180); // wait for native panel transitions and producer repaint
  let last=null,stable=0,point;
  for(let n=0;n<30;n++){
   const current=await evaluate(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)return null;const r=el.getBoundingClientRect();if(getComputedStyle(el).visibility!=='visible'||r.width<=0||r.height<=0)throw Error('Hidden '+${JSON.stringify(selector)});const x=r.x+r.width/2,y=r.y+r.height/2;const hit=document.elementFromPoint(x,y);return hit===el||el.contains(hit) ? {x,y}:null;})()`);
   if(current&&JSON.stringify(current)===JSON.stringify(last)){if(++stable>=2){point=current;break;}}else{stable=0;last=current;}
   await delay(50);
  }
  if(!point)throw Error('Not stable/interactable: '+selector);
  await cdp('Input.dispatchMouseEvent',{type:'mousePressed',...point,button:'left',clickCount:1});
  await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',...point,button:'left',clickCount:1});
 };

 const submitTaskForm=(operation,value,itemId)=>evaluate(`new Promise((resolve,reject)=>{
  const timeout=setTimeout(()=>{
   unsubscribe();
   reject(Error('Task form did not settle'));
  },5000);
  const unsubscribe=window.ui26.ctx.on('tasks:settled',({id})=>{
   if(id===${JSON.stringify(itemId)}){
    clearTimeout(timeout);
    unsubscribe();
    resolve(true);
   }
  });
  const form=document.querySelector('form[data-tracking-form="'+${JSON.stringify(operation)}+'"]');
  form.querySelector('input').value=${JSON.stringify(value)};
  form.requestSubmit();
 })`);
 const read=()=>evaluate(`fetch('/api/features/mimi_tasks/items').then(r=>r.json())`);
 const screenshot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18340/'});
 await until("window.ui26?.ready && window.ui26.failed.length===0 && !!document.querySelector('[data-mimi-tasks] [role=checkbox]')",'actual I0 + U03 + U04 mounts without sample fallback');
 await click('#overview-enter');await delay(200);
 await click('#pbtn');await delay(200);
 await until("document.querySelectorAll('[data-track-row]').length===3",'collapsed list keeps native first-three projection');
 await click('[data-act="more-track"]');
 await until("document.querySelectorAll('[data-track-row]').length===5",'expand shows all four domain types');
 const initial=await read();const ids=Object.fromEntries(initial.items.filter(i=>i.title!=='Second task').map(i=>[i.domain,i.id]));
 for(const domain of ['task','waiting','event','subscription']){
  const selector=`[data-act="track"][data-id="${ids[domain]}"]`;
  await click(selector);
  await until(`document.querySelector(${JSON.stringify(selector)})?.getAttribute('aria-checked')==='true' && !document.querySelector(${JSON.stringify(selector)})?.disabled`,`${domain} checkbox waits for Core receipt and fresh read`);
 }
 const closed=await read();assert(closed.items.filter(i=>i.title!=='Second task').every(i=>i.done));
 assert.equal(closed.items.find(i=>i.domain==='event').record.status,'confirmed');
 const nativeRenewal=closed.items.find(i=>i.domain==='subscription').renewal_at;
 await cdp('Page.reload');
 await until("window.ui26?.ready && document.querySelectorAll('[data-track-row]').length===3",'full page reload reads persisted domain state');
 await click('#pbtn');await delay(200);
 await click('[data-act="more-track"]');
 for(const domain of ['task','waiting','event','subscription']){
  const selector=`[data-act="track"][data-id="${ids[domain]}"]`;
  await until(`document.querySelector(${JSON.stringify(selector)})?.getAttribute('aria-checked')==='true'`,`${domain} completion survives reload`);
  await click(selector);
  await until(`document.querySelector(${JSON.stringify(selector)})?.getAttribute('aria-checked')==='false' && !document.querySelector(${JSON.stringify(selector)})?.disabled`,`${domain} undo persists through real domain command`);
 }
 const reopened=await read();assert(reopened.items.every(i=>!i.done));assert.equal(reopened.items.find(i=>i.domain==='subscription').renewal_at,nativeRenewal);
 const taskSelector=`[data-act="track-details"][data-id="${ids.task}"]`;
 await click(taskSelector);
 await submitTaskForm('snooze','2026-10-30',ids.task);
 await until(`(async()=>{const data=await fetch('/api/features/mimi_tasks/items').then(r=>r.json());const item=data.items.find(i=>i.id===${JSON.stringify(ids.task)});return Date.parse(item?.record.snoozed_until)===Date.parse('2026-10-30T00:00:00+08:00') && !document.querySelector('[data-act="track"][data-id="'+${JSON.stringify(ids.task)}+'"]')?.disabled && document.querySelector('[data-mimi-tasks]').textContent.includes('稍后至');})()`,'task snooze submits actual form');
 await submitTaskForm('reschedule_task','2026-11-05',ids.task);
 await until("document.querySelector('[data-mimi-tasks]').textContent.includes('2026-11-05')",'task reschedule submits actual form');
 await evaluate(`(()=>{const input=document.querySelector('form[data-tracking-form=snooze] input');input.value='2026-12-01';input.dispatchEvent(new Event('input',{bubbles:true}));return window.ui26.ctx.dispatch('today-refresh');})()`);
 await until("document.querySelector('form[data-tracking-form=snooze] input')?.value==='2026-12-01'",'unsent task draft survives U03 repaint');
 const second=(await read()).items.find(i=>i.title==='Second task');
 await click(`[data-act="track-details"][data-id="${second.id}"]`);
 await until("document.querySelector('form[data-tracking-form=reschedule_task] input')?.value==='2026-10-26'",'task form drafts do not leak to another task');
 await click('[data-act="waiting-new"]');
 await evaluate(`(()=>{const f=document.querySelector('form[data-tracking-form=record_waiting]');f.elements.subject.value='Browser waiting';f.elements.counterparty.value='Reviewer';f.elements.channel.value='email';f.requestSubmit();return true;})()`);
 await until("document.querySelector('[data-mimi-tasks]').textContent.includes('Browser waiting')",'waiting record actual form is persisted and rendered');
 await evaluate("document.querySelector('[data-mimi-tasks]').scrollIntoView({block:'start'});true");
 await screenshot('desktop.png');
 await cdp('Emulation.setDeviceMetricsOverride',{width:834,height:1194,deviceScaleFactor:1,mobile:false});await delay(100);
 await click('#pbtn');await delay(200);
 await screenshot('ipad.png');
 await until("document.documentElement.scrollWidth<=innerWidth+1",'iPad shell fits viewport');
 await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await delay(100);
 if(!await evaluate("document.querySelector('#app').classList.contains('today-open')")) await click('#pbtn');
 await delay(200);
 await until("getComputedStyle(document.querySelector('[data-mimi-tasks]')).visibility==='visible' && document.querySelector('#app').classList.contains('today-open')",'mobile task panel is visible');
 await screenshot('mobile.png');
 await until("document.documentElement.scrollWidth<=innerWidth+1",'mobile shell fits viewport');
 assert.deepEqual(exceptions,[]);
 checks.push({name:'no uncaught browser exceptions',status:'PASS'});
 await writeFile(path.join(out,'browser-report.json'),JSON.stringify({status:'PASS',stage:'isolated_actual_application',checks,exceptions,scope:'Synthetic owner/profile; temporary Core DB; actual I0/U03/U04 code; no external services or independent acceptance'},null,2));
 console.log(JSON.stringify({status:'PASS',checks},null,2));
}catch(error){await writeFile(path.join(out,'browser-report.json'),JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack},null,2));console.error(error);process.exitCode=1;}
finally{socket?.close();for(const child of children.reverse())child.kill('SIGTERM');await writeFile(path.join(out,'browser-host.log'),hostLog());await writeFile(path.join(out,'browser-chrome.log'),chromeLog());}
