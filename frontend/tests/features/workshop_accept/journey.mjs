// Actual Chrome -> I0 shell -> U19 action/routes -> U17 proposed port -> native
// ControlClient/Store. Candidate preparation/tree identity is explicit fixture.
import {spawn} from 'node:child_process';
import {mkdtemp,writeFile,mkdir} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const out=path.resolve('tests/features/workshop_accept/evidence');
await mkdir(out,{recursive:true});
const processes=[], errors=[], checks=[];
let socket;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
function start(cmd,args,env){
  const proc=spawn(cmd,args,{stdio:['ignore','pipe','pipe'],env:{...process.env,...env}});processes.push(proc);
  proc.stdout.on('data',b=>process.stdout.write(b)); proc.stderr.on('data',b=>process.stderr.write(b));
  proc.on('error',e=>errors.push(e.message));return proc;
}
async function waitFor(url){for(let i=0;i<100;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('Timed out '+url);}
try {
  start('python3.11',['tests/features/workshop_accept/browser_host.py'],{PYTHONPATH:path.resolve('.local/backend')});
  await waitFor('http://127.0.0.1:18490/api/health');
  const profile=await mkdtemp('/tmp/u19-chrome-');
  start('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18499',`--user-data-dir=${profile}`,'about:blank']);
  await waitFor('http://127.0.0.1:18499/json/version');
  const pages=await(await fetch('http://127.0.0.1:18499/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let sequence=0;const pending=new Map();
  socket.addEventListener('message',event=>{const message=JSON.parse(event.data);if(message.id){const p=pending.get(message.id);pending.delete(message.id);message.error?p.reject(Error(JSON.stringify(message.error))):p.resolve(message.result);}else if(message.method==='Runtime.exceptionThrown')errors.push(message.params.exceptionDetails);});
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
  const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
  await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  async function load(){
    await cdp('Page.navigate',{url:'http://127.0.0.1:18490/'});
    for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(50);}
    assert.equal(await evaluate("window.ui26.mounted.includes('workshop_accept')"),true);
    await evaluate("window.ui26.ctx.prototype.set('TASKS',[{id:'t',name:'U19 隔离候选',owner:'w1',at:3,ts:[],arts:[]}]);window.ui26.ctx.prototype.set('panelSub','tk:t');window.ui26.ctx.prototype.call('go','c0');window.ui26.ctx.prototype.set('panelSub','tk:t');window.ui26.ctx.prototype.call('renderPanel');true");
    for(let i=0;i<50;i++){if(await evaluate("document.querySelector('[data-workshop-accept]')?.textContent.includes('尚未派验收')||document.querySelector('[data-workshop-accept]')?.textContent.includes('验收通过')"))return;await delay(50);}
    throw Error('Acceptance panel did not mount');
  }
  async function check(name,expression){assert.equal(await evaluate(expression),true,name);checks.push({name,status:'PASS'});}
  await load();
  await check('original layout and acceptance controls coexist',"!!document.querySelector('#thread')&&!!document.querySelector('#p-body .tl')&&!!document.querySelector('[data-workshop-accept] button[data-v=accept]')");
  await evaluate("window.u19receipt=window.ui26.ctx.dispatch('task:accept',{id:'t'});true");
  await check('actual action resolves current Store ACCEPTED',"window.u19receipt.then(r=>r.accepted===true&&r.state==='ACCEPTED'&&r.candidate_sha==='input'&&r.combined_sha==='combined')");
  await check('native evidence command, producer and output shown',"(()=>{const t=document.querySelector('[data-workshop-accept]').textContent;return t.includes('p6.verify')&&t.includes('unit')&&t.includes('smoke')&&t.includes('combined')&&t.includes('.txt')})()");
  const before=await evaluate("window.u19receipt.then(r=>({run_id:r.run_id,request_key:r.request_key,evidence_refs:r.evidence_refs}))");
  const screen=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'accepted-desktop.png'),Buffer.from(screen.data,'base64'));
  await load();
  await check('reload reads same authoritative request/run/evidence',`(async()=>{const r=await window.ui26.ctx.http('/api/features/workshop_accept/current?task_id=t');return r.accepted&&r.run_id===${JSON.stringify(before.run_id)}&&r.request_key===${JSON.stringify(before.request_key)}&&JSON.stringify(r.evidence_refs)===${JSON.stringify(JSON.stringify(before.evidence_refs))}})()`);
  await check('repeat original action does not create another run',`window.ui26.ctx.dispatch('task:accept',{id:'t'}).then(r=>r.run_id===${JSON.stringify(before.run_id)})`);
  assert.deepEqual(errors,[]);
  await writeFile(path.join(out,'journey.json'),JSON.stringify({status:'PASS',stage:'isolated_browser_application_with_candidate_fixture',checks,evidence:before,limitations:['U17 patch applied only in memory','Git candidate preparation/tree identity fixture','No U18 combined flow or independent Luna/live acceptance']},null,2));
  console.log(JSON.stringify({status:'PASS',checks},null,2));
} catch(error) {
  await writeFile(path.join(out,'journey.json'),JSON.stringify({status:'FAIL',checks,error:error.stack,errors},null,2));
  console.error(error);process.exitCode=1;
} finally {
  socket?.close();
  for(const proc of processes.reverse()) {
    proc.kill('SIGTERM'); proc.stdout.destroy(); proc.stderr.destroy(); proc.unref();
  }
  // Bound the DevTools close handshake after all owned processes were stopped.
  await delay(500);
  process.exit(process.exitCode || 0);
}
