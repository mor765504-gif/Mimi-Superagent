// Normal DOM clicks in the real mounted I0 + U15 + U16 application.
// Temporary Core and registry are real; call observations/proposal are seeded fixtures.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile,readFile,rm} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const label=process.argv[2] || 'green';
assert.match(label,/^[a-z0-9-]+$/);
const out=path.resolve('tests/features/org_formal/attempt2',label);
await mkdir(out,{recursive:true});
const temp=await mkdtemp('/private/tmp/u15-attempt2-chrome-');
const checks=[],exceptions=[],responses=[],events=[],processes=[];
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let socket,cdp,evaluate,diagnose,hostLog=()=>'',chromeLog=()=>'';
function start(command,args) {
  const child=spawn(command,args,{stdio:['ignore','pipe','pipe'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
  processes.push(child);let log='';child.stdout.on('data',b=>log+=b);child.stderr.on('data',b=>log+=b);child.on('error',e=>log+=e.stack);return()=>log;
}
async function ready(url) {for(let i=0;i<100;i++){try{if((await fetch(url)).ok)return;}catch{}await sleep(100);}throw Error('Unreachable '+url);}
try {
  hostLog=start(process.env.U15_PYTHON || '/Users/run176504/.local/bin/python3.11',['-B','tests/features/org_formal/u16_host.py','--evidence',out]);
  await ready('http://127.0.0.1:18450/api/health');
  chromeLog=start(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
    '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update',
    '--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only',
    '--password-store=basic','--use-mock-keychain','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--proxy-server=http://127.0.0.1:9','--proxy-bypass-list=127.0.0.1',
    '--remote-debugging-port=18459',`--user-data-dir=${temp}`,'about:blank']);
  await ready('http://127.0.0.1:18459/json/version');
  const pages=await(await fetch('http://127.0.0.1:18459/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let id=0;const pending=new Map();
  socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
    else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);
    else if(m.method==='Network.responseReceived' && m.params.response.url.includes('/api/features/'))responses.push({url:m.params.response.url,status:m.params.response.status});});
  cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
  evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  diagnose=()=>evaluate(`({mode:window.ui26?.ctx.prototype.get('orgMode'),view:window.ui26?.ctx.prototype.get('orgView'),seats:window.ui26?.ctx.prototype.get('SEATS'),html:document.querySelector('#thread')?.innerHTML,panel:document.querySelector('#p-body')?.textContent,events:window.u15Evidence})`);
  const wait=async expression=>{for(let i=0;i<100;i++){if(await evaluate(expression))return;await sleep(50);}throw Error('Timed out: '+expression);};
  const check=async(name,expression)=>{assert.equal(await evaluate(expression),true,name);checks.push({name,status:'PASS'});};
  const click=async selector=>{
    const point=await evaluate(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw Error('Missing control '+${JSON.stringify(selector)});el.scrollIntoView({block:'center'});const r=el.getBoundingClientRect();if(!r.width||!r.height)throw Error('Hidden control');return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});await sleep(80);
  };
  const shot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
  const formal=()=>fetch('http://127.0.0.1:18450/api/features/org_formal/registry').then(r=>{assert.equal(r.status,200);return r.json();});
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
  // Browser proxy and resolver settings restrict connections to local sockets.
  await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  await cdp('Page.navigate',{url:'http://127.0.0.1:18450/'});await wait('window.ui26?.ready===true');
  await check('real current owners mount without fixture mode or failures',`window.ui26.mounted.includes('org_formal') && window.ui26.mounted.includes('org_actual') && !window.ui26.failed.length && !window.ui26.ctx.fixture`);
  await evaluate(`window.u15Evidence=[];['org:registry-changed','org:registry','org:controls','shell:error'].forEach(name=>window.ui26.ctx.on(name,detail=>window.u15Evidence.push({name,version:detail.version||detail.registry_version,source:detail.source,code:detail.error?.code})));true`);
  await click('[data-act="view"][data-id="org"]');await wait(`document.querySelector('[data-org-source]')!==null`);
  await check('formal mode controls survive initial owner render',`document.querySelectorAll('.org-tabs button').length===2 && document.querySelector('.org-tabs [data-id="formal"]').getAttribute('aria-pressed')==='true'`);
  await click('[data-act="orgview"][data-id="list"]');
  const before=await formal();await writeFile(path.join(out,'before.json'),JSON.stringify(before,null,2));
  await check('formal registry diagnostics and unknowns retained',`document.querySelectorAll('#thread .orow').length===4 && document.querySelector('#thread').textContent.includes('项未配置字段') && document.querySelector('#thread').textContent.includes('未知')`);
  await click('.org-tabs [data-id="actual"]');await wait(`document.querySelector('[data-org-coverage]')!==null`);
  await check('normal mode click renders U16 controls and fixture observation provenance',`document.querySelectorAll('.org-tabs button').length===2 && document.querySelector('.org-tabs [data-id="actual"]').getAttribute('aria-pressed')==='true' && document.querySelector('[data-org-coverage]').textContent.includes('isolated-fixture-observations') && document.querySelector('[data-org-coverage]').textContent.includes('部分观察')`);
  await click('[data-act="orgview"][data-id="graph"]');
  await check('actual native graph mounted with all four seats',`document.querySelectorAll('#ograph .gn2').length===4 && !!document.querySelector('#ograph [data-id="mimi"] svg')`);
  const scale=await evaluate(`window.ui26.ctx.prototype.get('GR').k`);await click('[data-act="og-zoom"][data-id="in"]');
  assert.ok(await evaluate(`window.ui26.ctx.prototype.get('GR').k`)>scale);checks.push({name:'native actual graph zoom responds to normal UI click',status:'PASS'});
  await click('[data-act="orgview"][data-id="list"]');await shot('actual-before.png');
  await click('#prop-create-transcribe [data-act="prop"][data-v="ok"]');
  await wait(`document.querySelector('[data-decision-ref]')!==null`);
  const accepted=await formal();await writeFile(path.join(out,'accepted.json'),JSON.stringify(accepted,null,2));
  assert.equal(accepted.seats.find(s=>s.id==='zhuanxie').name,'转写');
  assert.deepEqual(accepted.seats.find(s=>s.id==='sec').called_via,['mimi']);
  assert.notEqual(accepted.version,before.version);checks.push({name:'U16 create-seat decision persists to real file; caller permissions unchanged',status:'PASS'});
  await wait(`window.u15Evidence.some(e=>e.name==='org:registry' && e.version===${JSON.stringify(accepted.version)})`);
  await check('mutation event causes U15 authoritative readback while still in actual mode',`window.ui26.ctx.prototype.get('orgMode')==='actual' && window.ui26.ctx.prototype.get('SEATS').some(s=>s.id==='zhuanxie') && window.u15Evidence.some(e=>e.name==='org:controls' && e.source==='org_formal')`);
  await click('.org-tabs [data-id="formal"]');
  await check('accepted U16 mutation automatically refreshes visible U15 formal list',`document.querySelectorAll('#thread .orow').length===5 && document.querySelector('#thread .orow[data-id="zhuanxie"]').textContent.includes('转写') && document.querySelector('[data-org-source]').textContent.includes(${JSON.stringify(accepted.version)})`);
  await click('#thread .orow[data-id="zhuanxie"]');
  await check('new stable seat details preserve unknown availability and readonly controls',`document.querySelector('#p-body').textContent.includes('zhuanxie') && document.querySelector('#p-body').textContent.includes('登记状态不代表运行可用') && !document.querySelector('#thread [data-act="prop"]')`);
  await shot('formal-accepted.png');
  await click('[data-act="orgview"][data-id="graph"]');
  await check('formal graph reflects accepted registry without manual refresh',`document.querySelectorAll('#ograph .gn2').length===5`);
  await click('.org-tabs [data-id="actual"]');await click('[data-act="orgview"][data-id="list"]');
  await click('[data-act="prop-undo"][data-id="create-transcribe"]');
  await wait(`document.querySelectorAll('[data-decision-ref]').length===2`);
  const corrected=await formal();await writeFile(path.join(out,'corrected.json'),JSON.stringify(corrected,null,2));
  assert.equal(corrected.version,before.version);assert.deepEqual(corrected.seats.find(s=>s.id==='sec').called_via,['mimi']);
  await wait(`window.u15Evidence.filter(e=>e.name==='org:registry-changed').length===2 && window.u15Evidence.filter(e=>e.name==='org:registry').at(-1)?.version===${JSON.stringify(corrected.version)}`);
  await click('.org-tabs [data-id="formal"]');
  await check('U16 correction removes seat and stale selection in visible U15 readback',`document.querySelectorAll('#thread .orow').length===4 && !document.querySelector('#thread .orow[data-id="zhuanxie"]') && window.ui26.ctx.prototype.get('orgSel')===null && document.querySelector('#p-title').textContent==='组织' && document.querySelector('[data-org-source]').textContent.includes(${JSON.stringify(before.version)})`);
  events.push(...await evaluate('window.u15Evidence'));
  await cdp('Page.reload',{ignoreCache:true});await wait('window.ui26?.ready===true');
  await click('[data-act="view"][data-id="org"]');await click('[data-act="orgview"][data-id="list"]');
  await check('fresh application mount reads corrected persisted registry',`document.querySelectorAll('#thread .orow').length===4 && !window.ui26.ctx.prototype.get('SEATS').some(s=>s.id==='zhuanxie')`);
  await click('.org-tabs [data-id="actual"]');
  await check('Core correction receipt survives fresh browser mount',`document.querySelectorAll('[data-decision-ref]').length===2 && document.querySelector('#thread').textContent.includes('更正')`);
  await click('.org-tabs [data-id="formal"]');await click('[data-act="orgview"][data-id="graph"]');
  await cdp('Emulation.setDeviceMetricsOverride',{width:834,height:1194,deviceScaleFactor:1,mobile:false});await sleep(250);
  await check('iPad native graph and controls fit viewport',`document.querySelectorAll('#ograph .gn2').length===4 && document.querySelectorAll('.org-tabs button').length===2 && document.documentElement.scrollWidth<=innerWidth+1`);
  await shot('ipad-corrected.png');
  assert.deepEqual(exceptions,[]);assert.ok(responses.filter(r=>r.url.endsWith('/decisions') && r.status===200).length===2);
  checks.push({name:'two real successful decision HTTP requests; no browser exceptions',status:'PASS'});
  const snapshot=await(await fetch('http://127.0.0.1:18450/api/features/org_actual/snapshot')).json();
  assert.equal(snapshot.decisions.length,2);assert.equal(snapshot.decisions[1].correction_of,snapshot.decisions[0].decision_ref);
  await writeFile(path.join(out,'final-snapshot.json'),JSON.stringify(snapshot,null,2));
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'PASS',stage:'real_isolated_Core_registry_UI_with_fixture_observations',checks,responses,exceptions,
    caller_permission_mutation:false,u15_request_applied:false,in_memory_product_patch:false,live:'NOT_RUN',independent_luna:'NOT_RUN'},null,2));
  console.log(JSON.stringify({status:'PASS',checks:checks.length,evidence:out}));
} catch(error) {
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'FAIL',checks,responses,exceptions,error:error.stack,dom:diagnose?await diagnose().catch(()=>null):null},null,2));
  console.error(error);process.exitCode=1;
} finally {
  if(evaluate){try{events.push(...await evaluate('window.u15Evidence || []'));}catch{}}
  await writeFile(path.join(out,'events.json'),JSON.stringify(events,null,2));
  if(cdp)await Promise.race([cdp('Browser.close').catch(()=>{}),sleep(1000)]);socket?.close();
  for(const child of processes.reverse()){child.kill('SIGTERM');await Promise.race([new Promise(resolve=>child.once('exit',resolve)),sleep(3000)]);child.stdout.destroy();child.stderr.destroy();child.unref();}
  await writeFile(path.join(out,'host.log'),hostLog());await writeFile(path.join(out,'chrome.log'),chromeLog());
  await rm(temp,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
