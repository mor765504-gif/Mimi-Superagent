// Real native shell + real file adapter, isolated config. No production registry.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile,readFile,rm} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const fixture=process.env.U15_FIXTURE==='1';
const out=path.resolve('tests/features/org_formal/evidence'+(fixture?'/fixture-browser':''));await mkdir(out,{recursive:true});
const temp=await mkdtemp(path.join(out,'run-')), registry=path.join(temp,'seats.yaml');
let rows=[{id:'chief',name:'同名',layer:'apex',parent:null,status:'active',model:'model-a',entry:{kind:'hermes'},permissions:{send:'ask'},spawn:{temps_only:true}},{id:'worker',name:'同名',layer:'core',parent:'chief',called_via:['chief'],status:'active',entry:{kind:'hermes'}},{id:'build',name:'施工',layer:'core',parent:'worker',status:'paused'}];
await writeFile(registry,JSON.stringify({seats:rows}));
const processes=[], exceptions=[], checks=[];let socket, closeBrowser, diagnose;
function start(cmd,args){const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe']});processes.push(p);let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);p.on('error',e=>log+=e.stack);return()=>log;}
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function ready(url){for(let i=0;i<80;i++){try{if((await fetch(url)).ok)return;}catch{}await sleep(100);}throw Error('Unreachable '+url);}
let hostLog=()=>'',browserLog=()=>'';
try{
  hostLog=start('python3',['tests/features/org_formal/isolated_host.py','--registry',registry,...(fixture?['--fixture']:[])]);await ready('http://127.0.0.1:18450/api/health');
  browserLog=start(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18459',`--user-data-dir=${path.join(temp,'chrome')}`,'about:blank']);
  await ready('http://127.0.0.1:18459/json/version');const pages=await(await fetch('http://127.0.0.1:18459/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let id=0;const pending=new Map();socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);});
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
  closeBrowser=()=>cdp('Browser.close');
  const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  diagnose=()=>evaluate(`({orgView:window.ui26?.ctx.prototype.get('orgView'),html:document.querySelector('#thread')?.innerHTML.slice(0,1000),nodes:document.querySelectorAll('#ograph .gn2').length,seats:window.ui26?.ctx.prototype.get('SEATS').length})`);
  const check=async(name,expression)=>{assert.equal(await evaluate(expression),true,name);checks.push({name,status:'PASS'});};
  const act=async(name,payload={})=>{await evaluate(`window.ui26.ctx.dispatch(${JSON.stringify(name)},${JSON.stringify(payload)}).then(()=>true)`);await sleep(70);};
  const screenshot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});await cdp('Page.navigate',{url:'http://127.0.0.1:18450/'});
  for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready===true'))break;await sleep(50);}
  await check('actual feature mounted in explicit host mode',`window.ui26.mounted.includes('org_formal') && window.ui26.failed.length===0 && window.ui26.ctx.fixture===${fixture}`);
  await act('view',{id:'org'});await act('orgview',{id:'graph'});await sleep(150);
  await check('arbitrary IDs render all graph depths without sample roots',`document.querySelectorAll('#ograph .gn2').length===3 && !document.querySelector('#ograph [data-id="run"]') && document.querySelector('[data-id="build"]')!==null`);
  await check('actual version/source and real temporary attribution',`document.querySelector('[data-org-source]').textContent.includes('sha256:') && document.querySelector('[data-org-source]').textContent.includes('isolated-test-file') && document.querySelector('[data-org-source]').textContent.includes(${JSON.stringify(fixture?'非真实组织':'正式 registry')}) && window.ui26.ctx.prototype.get('SEATS').find(s=>s.id==='chief').temp_count===1`);
  await evaluate(`(()=>{const n=document.querySelector('#ograph [data-id="worker"]');n.focus();n.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));return true})()`);
  await check('native keyboard node selection opens stable detail',`document.querySelector('#p-body').textContent.includes('worker')`);
  await screenshot('desktop-graph.png');
  const before=await evaluate(`window.ui26.ctx.prototype.get('GR').k`);await act('og-zoom',{id:'in'});assert.ok(await evaluate(`window.ui26.ctx.prototype.get('GR').k`)>before);checks.push({name:'native zoom changes graph scale',status:'PASS'});
  await act('org-bg');await act('oseat',{id:'worker'});await check('same name opens stable selected seat detail',`document.querySelector('#p-body').textContent.includes('worker') && document.querySelector('#p-body').textContent.includes('未配置 / 未知')`);
  await act('orgview',{id:'list'});await check('list retains all hierarchy depths',`document.querySelectorAll('#thread .orow').length===3`);
  await check('detail values wrap inside panel',`document.querySelector('#p-body').scrollWidth<=document.querySelector('#p-body').clientWidth+1`);await screenshot('desktop-list-detail.png');
  rows[1].name='改名岗位';rows[1].status='paused';rows.push({id:'added',name:'新增岗位',layer:'support',parent:'chief',status:'active'});await writeFile(registry,JSON.stringify({seats:rows}));
  await act('org-refresh');await check('actual file add pause rename appears after refresh',`document.querySelectorAll('#thread .orow').length===4 && document.querySelector('#p-title').textContent==='改名岗位' && document.querySelector('#p-body').textContent.includes('暂停')`);
  await act('orgview',{id:'graph'});await cdp('Emulation.setDeviceMetricsOverride',{width:834,height:1194,deviceScaleFactor:1,mobile:false});await sleep(220);await act('orgview',{id:'graph'});await act('org-bg');await act('panel-close');await screenshot('ipad-graph.png');
  await check('iPad graph contains all registry seats with no page overflow',`document.querySelectorAll('#ograph .gn2').length===4 && document.documentElement.scrollWidth<=innerWidth+1`);
  await writeFile(registry,'seats: [');await act('org-refresh');await check('invalid source clears stale graph and exposes error',`window.ui26.ctx.prototype.get('SEATS').length===0 && document.querySelector('#thread').textContent.includes('REGISTRY_INVALID') && !document.querySelector('#ograph')`);
  await screenshot('source-failure.png');assert.deepEqual(exceptions,[]);
  checks.push({name:'no uncaught browser exceptions',status:'PASS'});
  await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'PASS',stage:fixture?'fixture_ui_adapter':'real_isolated_application',fixture,checks,exceptions,scope:'U15 implementation verification; no live or independent acceptance'},null,2));console.log(JSON.stringify(checks,null,2));
}catch(error){await writeFile(path.join(out,'browser.json'),JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack,dom:diagnose?await diagnose().catch(()=>null):null},null,2));console.error(error);process.exitCode=1;}
finally{if(closeBrowser)await Promise.race([closeBrowser().catch(()=>{}),sleep(1000)]);socket?.close();for(const p of processes.reverse()){p.kill('SIGTERM');p.stdout.destroy();p.stderr.destroy();p.unref();}await writeFile(path.join(out,'host.log'),hostLog());await writeFile(path.join(out,'chrome.log'),browserLog());await sleep(200);await rm(temp,{recursive:true,force:true,maxRetries:5,retryDelay:200});}
