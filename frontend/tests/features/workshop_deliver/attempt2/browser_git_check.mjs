// Isolated Chrome/CDP only. Never connects to the user's browser/profile.
import {spawn} from 'node:child_process';
import {mkdtemp, rm, writeFile, readFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';

const out=fileURLToPath(new URL('.',import.meta.url));
const profile=await mkdtemp(`${tmpdir()}/u20-a2-cdp-`);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let chrome,ws,seq=0;
const pending=new Map(),errors=[];
async function until(fn,label) {
  for(let i=0;i<200;i++) {const value=await fn();if(value)return value;await delay(100);}
  throw new Error(`Timed out: ${label}`);
}
function cdp(method,params={}) {
  const id=++seq;
  return new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>{pending.delete(id);reject(new Error(`CDP timeout ${method}`));},15000);
    pending.set(id,{resolve:v=>{clearTimeout(timeout);resolve(v);},reject});
    ws.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression) {
  const value=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(value.exceptionDetails)throw new Error(JSON.stringify(value.exceptionDetails));
  return value.result.value;
}
async function click(selector) {
  let last,stable=0;
  const point=await until(async()=>{
    const current=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('button missing');e.scrollIntoView({block:'center',behavior:'instant'});const r=e.getBoundingClientRect();const x=r.x+r.width/2,y=r.y+r.height/2;return {x,y,reachable:document.elementFromPoint(x,y)===e};})()`);
    stable=current.reachable&&last&&Math.abs(current.x-last.x)<0.1&&Math.abs(current.y-last.y)<0.1?stable+1:0;
    last=current;return stable>=3?{x:current.x,y:current.y}:null;
  },'button position stable after panel animation');
  await cdp('Input.dispatchMouseEvent',{type:'mouseMoved',...point});
  await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
  await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
}
async function state() {
  return evaluate(`(()=>{const e=document.querySelector('[data-u20-delivery]');return e?{text:e.innerText,status:e.querySelector('[role=status]')?.innerText,done:!!e.querySelector('.tdone')}:null;})()`);
}
try {
  const existing=await fetch('http://127.0.0.1:18509/json/version').catch(()=>null);
  assert.equal(existing,null,'assigned CDP port occupied; do not reuse a shared browser');
  chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
    '--headless=new',`--user-data-dir=${profile}`,'--remote-debugging-address=127.0.0.1',
    '--remote-debugging-port=18509','--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--disable-sync','--disable-component-update',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
    '--window-size=1280,1000','about:blank'],{stdio:'ignore'});
  const tabs=await until(async()=>fetch('http://127.0.0.1:18509/json/list').then(r=>r.json()).catch(()=>null),'isolated CDP');
  const page=tabs.find(t=>t.type==='page');assert.ok(page);
  ws=new WebSocket(page.webSocketDebuggerUrl);
  ws.onmessage=event=>{
    const data=JSON.parse(event.data);
    if(data.id) {const p=pending.get(data.id);pending.delete(data.id);if(p)data.error?p.reject(data.error):p.resolve(data.result);}
    if(data.method==='Runtime.exceptionThrown')errors.push(data.params.exceptionDetails);
  };
  await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j;});
  await cdp('Runtime.enable');await cdp('Page.enable');
  // Only local resources may load during this isolated consumer test.
  await cdp('Network.enable');
  await cdp('Fetch.enable',{patterns:[{urlPattern:'*'}]});
  ws.addEventListener('message',event=>{
    const msg=JSON.parse(event.data);
    if(msg.method==='Fetch.requestPaused') {
      const {requestId,request}=msg.params;
      const local=request.url.startsWith('http://127.0.0.1:18500/');
      void cdp(local?'Fetch.continueRequest':'Fetch.failRequest',local?{requestId}:{requestId,errorReason:'BlockedByClient'});
    }
  });
  await cdp('Page.navigate',{url:'http://127.0.0.1:18500/'});
  const ready=await until(async()=>{const s=await state();return s?.status==='已验收，待交付'&&s;},'visible ready delivery');
  assert.equal(ready.done,false);
  await click('[data-u20-delivery] [data-act=task][data-v=deliver]');
  const unknown=await until(async()=>{const s=await state();return s?.status==='结果未知，请查询同一操作'&&s;},'post-crash UNKNOWN DOM');
  assert.equal(unknown.done,false);
  await cdp('Page.reload');
  const reloaded=await until(async()=>{const s=await state();return s?.status==='结果未知，请查询同一操作'&&s;},'reload retains UNKNOWN');
  assert.equal(reloaded.done,false);
  await click('[data-u20-delivery] [data-act=delivery-query]');
  const recovered=await until(async()=>{const s=await state();return s?.status==='交付成功'&&s;},'same-op proof recovery DOM');
  assert.equal(recovered.done,true);
  assert.match(recovered.text,/refs\/ui26-delivery\//);
  assert.doesNotMatch(recovered.text,/下一步/,'a completed delivery must not show a pending next step');
  assert.equal(await evaluate(`document.querySelectorAll('[data-u20-delivery] .segs i.done').length`),6);
  const shot=await cdp('Page.captureScreenshot',{format:'png'});
  await writeFile(`${out}browser-recovered.png`,Buffer.from(shot.data,'base64'));
  const events=(await readFile(`${out}browser-git-http-complete.jsonl`,'utf8')).trim().split('\n').map(JSON.parse);
  const effects=events.filter(e=>e.operation==='delivery.execute');assert.equal(effects.length,1);
  assert.equal(effects[0].state,'UNKNOWN');
  const recovery=events.find(e=>e.operation==='delivery.reconcile');assert.equal(recovery.state,'SUCCEEDED');
  assert.equal(recovery.op_id,effects[0].op_id);
  assert.equal(Math.max(...events.map(e=>e.launch_count)),1);
  assert.deepEqual(errors,[]);
  await writeFile(`${out}browser-dom.json`,JSON.stringify({ready,unknown,reloaded,recovered,events,errors},null,2)+'\n');
  console.log('PASS: original I0 shell + real U20 route/actions/DOM; crash UNKNOWN -> reload UNKNOWN -> same-op SUCCEEDED; actual disposable Git/P1/P3/P6; one effect launch. U19/U09/monitor remain fixtures.');
} catch(error) {
  if(ws?.readyState===WebSocket.OPEN) {
    const diagnostic=await evaluate(`({body:document.body.innerText,html:document.querySelector('#p-body')?.innerHTML,ready:window.ui26?.ready,failed:window.ui26?.failed})`);
    await writeFile(`${out}browser-diagnostic.json`,JSON.stringify({diagnostic,errors,error:String(error)},null,2)+'\n');
    const shot=await cdp('Page.captureScreenshot',{format:'png'});
    await writeFile(`${out}browser-failure.png`,Buffer.from(shot.data,'base64'));
  }
  throw error;
} finally {
  ws?.close();chrome?.kill('SIGTERM');
  if(chrome&&chrome.exitCode===null)await new Promise(r=>chrome.once('exit',r));
  await rm(profile,{recursive:true,force:true});
}
