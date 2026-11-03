// Native DOM/actions + real U02 routes/Core. Hermes/seats/admission are fixtures.
import {spawn} from 'node:child_process';
import {mkdir,writeFile,mkdtemp} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const patch=process.argv.includes('--apply-i0-bot-patch');
const out=path.resolve('tests/features/groups/evidence',patch?'browser-with-i0-patch':'browser-unpatched');
await mkdir(out,{recursive:true});
const children=[],errors=[],checks=[];let socket;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
function start(cmd,args){const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe']});children.push(p);let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);p.on('error',e=>log+=e.message);return()=>log;}
async function waitFor(url){for(let i=0;i<300;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await pause(100);}throw Error('not ready: '+url);}
let hostlog,chromelog;
try{
  hostlog=start('python3',['tests/features/groups/isolated_host.py',...(patch?['--apply-i0-bot-patch']:[])]);
  await waitFor('http://127.0.0.1:18320/api/health');
  const profile=await mkdtemp('/private/tmp/u02-chrome-');
  chromelog=start('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18328',`--user-data-dir=${profile}`,'about:blank']);
  await waitFor('http://127.0.0.1:18328/json/version');
  const pages=await(await fetch('http://127.0.0.1:18328/json/list')).json();
  socket=new WebSocket(pages.find(x=>x.type==='page').webSocketDebuggerUrl);
  await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true});});
  let id=0;const pending=new Map();
  socket.addEventListener('message',({data})=>{const m=JSON.parse(data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);});
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
  const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
  const until=async expression=>{for(let i=0;i<100;i++){if(await evaluate(expression))return;await pause(50);}throw Error('Timed out: '+expression);};
  const check=async(name,expression)=>{assert.equal(await evaluate(expression),true,name);checks.push({name,status:'PASS'});};
  const click=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click();true`);
  const screenshot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
  await cdp('Network.setBlockedURLs',{urls:['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  await cdp('Page.navigate',{url:'http://127.0.0.1:18320/'});await until('window.ui26?.ready===true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await check('native mascot and U02 mounted',`!!document.querySelector('#mimi-body')&&window.ui26.mounted.includes('groups')&&window.ui26.failed.length===0`);
  await click('[data-act="new-group"]');await click('[data-act="nk"][data-id="group"]');
  await evaluate(`document.querySelector('#mf-name').value='U02 group';true`);await click('[data-act="create-group"]');
  await until(`window.ui26.ctx.prototype.get('GROUPS').some(x=>x.name==='U02 group')&&!!document.querySelector('[data-act="member"][data-id="seat.a"]')`);
  const group=await evaluate(`window.ui26.ctx.prototype.get('GROUPS').find(x=>x.name==='U02 group')`);
  await click('[data-act="member"][data-id="seat.a"]');
  await until(`window.ui26.ctx.prototype.get('GROUPS').find(x=>x.id===${JSON.stringify(group.id)})?.members.includes('seat.a')`);
  await check('member selection saves authoritative seat id',`document.querySelector('[data-act="member"][data-id="seat.a"]').getAttribute('aria-pressed')==='true'`);
  await evaluate(`document.querySelector('#groups-name').value='Renamed group';document.querySelector('#groups-name').dispatchEvent(new Event('input',{bubbles:true}));true`);
  await click('[data-act="groups:rename"]');await until(`window.ui26.ctx.prototype.get('GROUPS')[0]?.name==='Renamed group'`);
  await evaluate(`window.ui26.ctx.http('/api/features/groups-test/seed-history',{method:'POST',body:{session_id:${JSON.stringify(group.session_id)},messages:[{id:'native-group-msg',role:'assistant',content:'persistent group history',session_id:${JSON.stringify(group.session_id)}}]}})`);
  await evaluate(`window.ui26.ctx.dispatch('groups:refresh').then(()=>true)`);
  await check('native message identity and visible history',`document.querySelector('#thread').textContent.includes('persistent group history')&&window.ui26.ctx.prototype.get('THREADS')[${JSON.stringify(group.id)}][0].id==='native-group-msg'`);
  await screenshot('group-desktop.png');
  await cdp('Page.reload');await until('window.ui26?.ready===true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await evaluate(`window.ui26.ctx.dispatch('view',{id:${JSON.stringify(group.id)}}).then(()=>true)`);
  await until(`document.querySelector('#thread').textContent.includes('persistent group history')`);
  await check('refresh restores name members and native history',`window.ui26.ctx.prototype.get('GROUPS')[0].name==='Renamed group'&&window.ui26.ctx.prototype.get('GROUPS')[0].members[0]==='seat.a'`);
  await click('[data-act="manage-members"]');await click('[data-act="member"][data-id="seat.a"]');
  await until(`window.ui26.ctx.prototype.get('GROUPS')[0].members.length===0`);
  await check('server rejects next removed-member admission',`(async()=>{const g=window.ui26.ctx.prototype.get('GROUPS')[0];try{await window.ui26.ctx.http('/api/features/groups-test/dispatch',{method:'POST',body:{group_id:g.group_id,session_id:g.session_id,seat_id:'seat.a',expected_version:g.version}});return false}catch(e){return e.status===403&&e.code==='MEMBER_REMOVED'}})()`);
  await evaluate(`window.ui26.ctx.dispatch('create-side',{name:'Side original'}).then(()=>true)`);
  const side=await evaluate(`window.ui26.ctx.prototype.get('SIDES')[0]`);
  await evaluate(`window.ui26.ctx.dispatch('rename-side',{id:${JSON.stringify(side.id)},name:'Side renamed'}).then(()=>true)`);
  await check('side rename uses persisted native binding',`window.ui26.ctx.prototype.get('SIDES')[0].name==='Side renamed'`);
  await click('[data-act="fork-side"]');await until(`window.ui26.ctx.prototype.get('SIDES').length===2`);
  await check('fork has explicit native parent and full-history basis',`window.ui26.ctx.prototype.get('SIDES').find(x=>x.id!==${JSON.stringify(side.id)}).parent_session_id===${JSON.stringify(side.session_id)}&&window.ui26.ctx.prototype.get('SIDES').find(x=>x.id!==${JSON.stringify(side.id)}).fork_basis==='all_messages_at_fork'`);
  await click('[data-act="drop-side"]');await until(`window.ui26.ctx.prototype.get('SIDES').length===1`);
  await check('deleting fork keeps original side',`window.ui26.ctx.prototype.get('SIDES')[0].session_id===${JSON.stringify(side.session_id)}`);
  await evaluate(`window.ui26.ctx.dispatch('view',{id:${JSON.stringify(group.id)}}).then(()=>true)`);await until(`!!document.querySelector('[data-act="drop-group"]')`);
  await click('[data-act="drop-group"]');await until(`window.ui26.ctx.prototype.get('GROUPS').length===0`);
  await check('group deletion preserves independent side',`window.ui26.ctx.prototype.get('SIDES')[0].session_id===${JSON.stringify(side.session_id)}`);
  await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});
  await evaluate(`window.ui26.ctx.dispatch('view',{id:${JSON.stringify(side.id)}}).then(()=>true)`);await pause(100);
  await screenshot('side-ipad.png');
  await check('native layout within iPad viewport',`document.documentElement.scrollWidth<=innerWidth+1&&!!document.querySelector('#mimi-body')`);
  assert.deepEqual(errors,[],'no uncaught browser exceptions');
  await writeFile(path.join(out,'report.json'),JSON.stringify({status:'PASS',stage:'native_browser_isolated_core_with_fixture_dependencies',bot_patch_in_test_overlay:patch,checks,errors,evidence_level:'real I0/U02 application + real Core temp DB; Hermes, seats and dispatch admission fixture; not live or independent acceptance'},null,2));
  console.log(JSON.stringify({status:'PASS',checks,bot_patch_in_test_overlay:patch,out},null,2));
}catch(error){await writeFile(path.join(out,'report.json'),JSON.stringify({status:'FAIL',checks,errors,error:error.stack,bot_patch_in_test_overlay:patch},null,2));console.error(error);process.exitCode=1;}
finally{socket?.close();for(const child of children.reverse())child.kill('SIGTERM');await writeFile(path.join(out,'host.log'),hostlog?.()||'');await writeFile(path.join(out,'chrome.log'),chromelog?.()||'');}
