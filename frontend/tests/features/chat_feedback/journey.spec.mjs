// Actual native I0 renderer/action table -> U25 HTTP adapter -> real temporary Core.
// Frozen native history and host identity are FIXTURES; no real model/live claim.
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=process.cwd(),out=path.join(root,'tests/features/chat_feedback/evidence');
await mkdir(out,{recursive:true});
const processes=[],checks=[],exceptions=[];
let socket;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
function start(cmd,args,name){
  const p=spawn(cmd,args,{cwd:root,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['ignore','pipe','pipe']});
  const record={p,name,output:''}; processes.push(record);
  p.stdout.on('data',b=>record.output+=b);p.stderr.on('data',b=>record.output+=b);p.on('error',e=>record.error=e);
  return record;
}
async function waitFor(url,record){
  for(let i=0;i<100;i++){
    if(record.error||record.p.exitCode!==null)throw Error(record.name+': '+(record.error||record.output));
    try{if((await fetch(url)).ok)return;}catch{} await delay(80);
  }throw Error('Timed out: '+url+' '+record.output);
}
try{
  for(const port of [18550,18559])await new Promise((resolve,reject)=>{
    const probe=createServer();probe.once('error',reject);probe.listen(port,'127.0.0.1',()=>probe.close(resolve));
  });
  const host=start('python3',['tests/features/chat_feedback/serve_fixture.py'],'host');
  await waitFor('http://127.0.0.1:18550/api/health',host);
  const profile=await mkdtemp('/private/tmp/u25-chrome-');
  const chrome=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
    '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update',
    '--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only',
    '--password-store=basic','--use-mock-keychain','--remote-debugging-port=18559',`--user-data-dir=${profile}`,'about:blank'],'chrome');
  await waitFor('http://127.0.0.1:18559/json/version',chrome);
  const pages=await(await fetch('http://127.0.0.1:18559/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let id=0;const pending=new Map();
  socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
  const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  const until=async expr=>{for(let i=0;i<100;i++){if(await evaluate(expr))return;await delay(50);}throw Error('Browser condition timed out: '+expr);};
  const check=async(name,expr)=>{assert.equal(await evaluate(expr),true,name);checks.push({name,status:'PASS'});};
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
  await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  const seed=async()=>{
    await until('window.ui26?.ready===true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

    await evaluate(`(()=>{const c=ui26.ctx;c.prototype.set('THREADS',{mimi:[{id:'shared-render-id',t:'09:00',who:'mimi',role:'assistant',status:'completed',session_id:'s-a',message_id:'71',text:'U25 隔离消息：评价只记录事实。'}],s1:[{id:'shared-render-id',t:'09:00',who:'mimi',role:'assistant',status:'completed',session_id:'s-b',message_id:'81',text:'U25 另一会话。'}]});c.prototype.call('renderThread');window.receipts=[];c.on('chat_feedback:receipt',r=>window.receipts.push(r));return true})()`);
    await until(`document.querySelector('[data-act="m-rate"]').getAttribute('aria-busy')==='false' && !document.querySelector('[data-chat-feedback-status]')?.textContent.includes('读取')`);
  };
  const button=value=>`document.querySelector('[data-act="m-rate"][data-v="${value}"]')`;
  const click=async(value,rating)=>{
    await evaluate(`${button(value)}.click();true`);
    await until('window.receipts.length>0');
    await check('native menu save '+String(rating),`window.receipts.at(-1).applied===true && window.receipts.at(-1).current_feedback.rating===${JSON.stringify(rating)}`);
    await evaluate('window.receipts=[];true');
  };
  const reload=async rating=>{
    await cdp('Page.reload');await seed();
    await check('page reload restores '+String(rating),`['up','down'].every(v=>document.querySelector('[data-act="m-rate"][data-v="'+v+'"]').getAttribute('aria-pressed')===String(v===${JSON.stringify(rating)}))`);
  };
  await cdp('Page.navigate',{url:'http://127.0.0.1:18550/'});await seed();
  await check('real generated owner mounts with native mascot retained',`ui26.mounted.includes('chat_feedback') && ui26.failed.length===0 && !!document.querySelector('#mimi-body') && ui26.ctx.fixture===true`);
  await click('up','up');await reload('up');
  await click('down','down');await reload('down');
  await click('down',null);await reload(null);
  await click('up','up');
  await evaluate(`ui26.ctx.prototype.call('go','s1');true`);
  await until(`document.querySelector('[data-act="m-rate"]')?.getAttribute('aria-busy')==='false'`);
  await check('same renderer ID in another native session has no leaked rating',`['up','down'].every(v=>document.querySelector('[data-act="m-rate"][data-v="'+v+'"]').getAttribute('aria-pressed')==='false')`);
  await evaluate(`ui26.ctx.prototype.call('go','mimi');true`);
  await until(`${button('up')}.getAttribute('aria-pressed')==='true'`);
  await check('returning main chat retains authoritative selection',`${button('up')}.getAttribute('aria-pressed')==='true'`);
  await check('forged owner is rejected at actual HTTP boundary',`(async()=>{const r=await fetch('/api/features/chat_feedback/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({owner:'bob',session_id:'s-a',message_id:'71',rating:'down',expected_version:4,request_key:'forged'})});return r.status===400})()`);
  await check('wrong session/message pair rejected by actual Core/history verifier',`(async()=>{const r=await fetch('/api/features/chat_feedback/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:'s-b',message_id:'71',rating:'down',expected_version:0,request_key:'wrong-session'})});return r.status===403})()`);
  await evaluate(`ui26.ctx.prototype.get('THREADS').mimi.push({id:'pending',who:'mimi',role:'assistant',status:'streaming',text:'等待原生身份的消息'});ui26.ctx.prototype.call('renderThread');true`);
  await until(`document.querySelector('[data-mid="pending"] [data-chat-feedback-status]')?.textContent.includes('原生消息身份')`);
  await check('temporary identity retains visible actionable explanation',`document.querySelectorAll('[data-mid="pending"] [data-act="m-rate"]').length===2`);
  await evaluate(`Object.assign(ui26.ctx.prototype.get('THREADS').mimi.at(-1),{session_id:'s-a',message_id:'73',status:'completed'});ui26.ctx.prototype.call('renderThread');true`);
  await until(`document.querySelector('[data-mid="pending"] [data-act="m-rate"]').getAttribute('aria-disabled')==='false'`);
  await check('same rendered message becomes rateable when native identity arrives',`document.querySelector('[data-mid="pending"] [data-act="m-rate"]').getAttribute('aria-disabled')==='false'`);
  await check('save text makes no learned-preference promise',`!document.querySelector('#shell-status').textContent.match(/学会|多来点|下次换/)&&document.querySelector('#shell-status').textContent.includes('已记录评价')`);
  await evaluate(`document.querySelector('[data-mid="shared-render-id"]').classList.add('show');true`);
  const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'browser.png'),Buffer.from(shot.data,'base64'));
  assert.deepEqual(exceptions,[]);
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'PASS',checks,exceptions,evidence_level:'real isolated shell/adapter/Core; fixture Hermes/identity, not live or independent acceptance'},null,2));
  console.log(JSON.stringify({status:'PASS',checks,exceptions},null,2));
}catch(error){await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack},null,2));console.error(error);process.exitCode=1;}
finally{
  socket?.close();
  for(const record of processes.reverse()){
    if(record.p.exitCode===null&&record.p.signalCode===null&&!record.error){const done=new Promise(r=>record.p.once('exit',r));record.p.kill(record.name==='host'?'SIGINT':'SIGTERM');await done;}
    await writeFile(path.join(out,record.name+'.log'),record.output);
  }
}
