// External-only bounded U01/U02/U15 browser acceptance. No backend/model/SSH launch.
import {spawn} from 'node:child_process';
import {readSync,closeSync} from 'node:fs';
import {mkdir,mkdtemp,writeFile,readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {parseArgs} from 'node:util';
const {values:a}=parseArgs({options:{'external-base-url':{type:'string'},'token-input-fd':{type:'string'},'remote-ui-input':{type:'string'},'remote-backend-input':{type:'string'},'readiness-timeout-ms':{type:'string'}}});
const origin=new URL(a['external-base-url']);
if(!['http:','https:'].includes(origin.protocol)||origin.username||origin.password||origin.search||origin.hash||origin.pathname!=='/')throw Error('HTTP(S) origin without secrets required');
const fd=Number(a['token-input-fd']),budget=Number(a['readiness-timeout-ms']??120000);
if(!Number.isInteger(fd)||fd<3||!a['remote-ui-input']||!a['remote-backend-input'])throw Error('inherited FD >= 3 and C0 fixed source inputs required');
if(!Number.isInteger(budget)||budget<1||budget>300000)throw Error('bounded readiness budget required');
let token;const bytes=Buffer.alloc(129);let size=0;
try{while(size<bytes.length){if(readSync(fd,bytes,size,1,null)!==1)throw Error('incomplete token handle');if(bytes[size++]===10)break;}if(bytes[size-1]!==10)throw Error('oversized token handle');token=bytes.subarray(0,size-1).toString('utf8');bytes.fill(0);}finally{closeSync(fd);}
if(!/^[A-Za-z0-9_-]{24,128}$/.test(token))throw Error('invalid token handle');
const out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt11/browser');await mkdir(out,{recursive:true});
const profile=await mkdtemp(path.join(tmpdir(),'u26-role-chrome-'));
const env=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
const chrome=spawn(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless=new','--incognito','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank'],{env,stdio:['ignore','pipe','pipe']});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let log='',socket,cdp,evaluate,failure,journey,blockedRequests=0;const exceptions=[];
for(const stream of [chrome.stdout,chrome.stderr])stream.on('data',b=>log+=b);
chrome.on('error',error=>{failure=error.message;});
async function ready(){const start=performance.now();while(performance.now()-start<budget){if(await evaluate('window.ui26?.ready===true'))return;await delay(100);}throw Error('TEST_HARNESS readiness timeout before role/group actions');}

async function browserJourney(){
 const ctx=window.ui26.ctx,A='i0-test-seat-a',B='i0-test-seat-b',base='/api/features/target_role',gbase='/api/features/groups';
 const checks=[],ids={};
 window.__i0RoleResult={checks,ids};
 const assert=(name,condition,evidence)=>{checks.push({name,status:condition?'PASS':'FAIL',evidence});if(!condition)throw Error(name);};
 const registry=await ctx.http('/api/features/org_formal/registry'),targets=await ctx.http(base+'/targets');
 assert('trusted labelled test registry and same-model targets',registry.source.id==='I0_TRUSTED_ISOLATED_SYNTHETIC_REGISTRY'&&targets.seats.filter(s=>s.available).length===2&&targets.seats.find(s=>s.seat_id===A).model_id===targets.seats.find(s=>s.seat_id===B).model_id,{source:registry.source,version:targets.version,targets:targets.seats});
 assert('HTTP-only session token',!document.cookie.includes('ui26_test_session='));
 const created=await ctx.dispatch('chat:new',{});ids.ordinary=created.session.id;
 await ctx.dispatch('mention-menu',{element:document.querySelector('[data-act="mention-menu"]')});
 assert('actual mention menu uses stable seat IDs',!!document.querySelector('[data-act="mention"][data-id="'+A+'"]'));
 await ctx.dispatch('mention',{id:A});
 async function send(view,sid){
  const state=await ctx.dispatch('chat:send',{view,value:'ISOLATED I0 TEST: reply briefly; no tools.'});
  const row=state.messages.find(m=>m.role==='assistant'&&m.run_id===state.run_id&&m.native_identity==='verified');
  const history=await ctx.http(base+'/sessions/'+encodeURIComponent(sid)+'/messages');
  const saved=history.data.find(m=>String(m.id)===String(row?.message_id));
  assert('actual U01 send and exact native target history '+view,state.status==='completed'&&state.target?.seat_id===A&&saved?.session_id===sid&&saved?.target?.seat_id===A&&saved?.target?.model_id===targets.seats.find(s=>s.seat_id===A).model_id,{session_id:sid,run_id:state.run_id,message_id:row?.message_id,target:saved?.target});
  return {session_id:sid,run_id:state.run_id,message_id:row.message_id};
 }
 ids.target=await send('mimi',ids.ordinary);
 const ga=(await ctx.dispatch('create-group',{name:'ISOLATED browser group A',members:[A,B]})).item;
 const gb=(await ctx.dispatch('create-group',{name:'ISOLATED browser group B',members:[A,B]})).item;
 ids.groups=[ga,gb];assert('two actual groups have distinct exact native IDs',ga.session_id!==gb.session_id&&ga.resource_id!==gb.resource_id,{groups:ids.groups});
 // Select via the actual U02 view consumer, then use the same U01 mention/send.
 await ctx.dispatch('view',{id:ga.resource_id});await ctx.dispatch('groups:refresh',{});
 await ctx.dispatch('mention-menu',{element:document.querySelector('[data-act="mention-menu"]')});await ctx.dispatch('mention',{id:A});
 ids.groupTurn=await send(ga.resource_id,ga.session_id);
 const history=await ctx.http(gbase+'/items/'+ga.resource_id+'/messages');
 assert('group history belongs to selected actual session',history.session_id===ga.session_id&&history.data.some(m=>String(m.id)===ids.groupTurn.message_id));
 await ctx.dispatch('member',{id:A});
 const updated=(await ctx.http(gbase+'/items')).items.find(i=>i.resource_id===ga.resource_id);
 assert('actual membership update removes stable member',updated.version===ga.version+1&&!updated.members.includes(A)&&updated.members.includes(B),updated);
 const denied=await fetch(base+'/sessions/'+ga.session_id+'/chat/stream',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:'ISOLATED DENY',seat_id:A,expected_version:targets.version,group_id:ga.resource_id,group_expected_version:updated.version})});
 const deniedBody=await denied.json();assert('removed member denied at server',denied.status===403&&deniedBody.error.code==='MEMBER_REMOVED',{status:denied.status,code:deniedBody.error.code});
 await ctx.dispatch('groups:rename',{id:ga.resource_id,name:'ISOLATED browser renamed'});
 const renamed=(await ctx.http(gbase+'/items')).items.find(i=>i.resource_id===ga.resource_id);
 assert('rename retains exact mapping',renamed.session_id===ga.session_id&&renamed.name==='ISOLATED browser renamed');
 await ctx.dispatch('view',{id:ga.resource_id});await ctx.dispatch('groups:refresh',{});
 const side=(await ctx.dispatch('fork-side',{id:ga.resource_id,name:'ISOLATED browser fork'})).item;ids.side=side;
 const sideHistory=await ctx.http(gbase+'/items/'+side.resource_id+'/messages');
 assert('native fork history has exact child scope',side.parent_session_id===ga.session_id&&side.session_id!==ga.session_id&&sideHistory.session_id===side.session_id&&sideHistory.data.length===history.data.length,{side,history_ids:sideHistory.data.map(m=>m.id)});
 await ctx.dispatch('drop-side',{id:side.resource_id});await ctx.dispatch('drop-group',{id:ga.resource_id});
 const context=await ctx.http('/api/context');
 assert('delete revokes current group and side session access',!context.auth.allowed_sessions.includes(ga.session_id)&&!context.auth.allowed_sessions.includes(side.session_id)&&context.auth.allowed_sessions.includes(gb.session_id));
 const revoked=await fetch('/api/features/gu_renderer/blocks?session_id='+ga.session_id+'&message_id='+ids.groupTurn.message_id);
 assert('deleted exact native message cannot reopen App record',revoked.status===403,{session_id:ga.session_id,message_id:ids.groupTurn.message_id,status:revoked.status});
 await ctx.dispatch('chat:open',{session_id:ids.ordinary});
 ctx.prototype.call('closePanel');
 return {checks,ids};
}

try{
 let pages;
 for(let i=0;i<150;i++){try{pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();if(pages.some(p=>p.type==='page'))break;}catch{}await delay(100);}
 if(!pages)throw Error('Chrome startup timeout');
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p){clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);else if(m.method==='Fetch.requestPaused'){
   const {requestId,request}=m.params,allowed=new URL(request.url).origin===origin.origin;if(!allowed)blockedRequests++;
   cdp(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId}:{requestId,errorReason:'BlockedByClient'}).catch(error=>{failure=error.message;});
 }});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id,timer=setTimeout(()=>{pending.delete(key);reject(Error('bounded CDP timeout '+method));},300000);pending.set(key,{resolve,reject,timer});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
 const cookie=await cdp('Network.setCookie',{name:'ui26_test_session',value:token,url:origin.origin+'/',httpOnly:true,secure:origin.protocol==='https:',sameSite:'Strict'});
 if(!cookie.success)throw Error('session cookie rejected');token=undefined;
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:origin.origin+'/'});await ready();
 // Preserve partial assertions if an actual owner contract fails mid-journey.
 await evaluate('window.__i0RoleResult=null;true');
 journey=await evaluate(`(${browserJourney.toString()})().then(r=>(window.__i0RoleResult=r,r))`);
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'role-group.png'),Buffer.from(shot.data,'base64'));
 await cdp('Page.reload');await ready();
 const reopen=await evaluate(`(async()=>{const ctx=window.ui26.ctx;await ctx.dispatch('chat:open',{session_id:${JSON.stringify(journey.ids.ordinary)}});const h=await ctx.http('/api/features/target_role/sessions/'+${JSON.stringify(journey.ids.ordinary)}+'/messages');const items=await ctx.http('/api/features/groups/items');const r=await ctx.http('/api/context');return h.data.some(m=>String(m.id)===${JSON.stringify(journey.ids.target.message_id)})&&items.items.some(i=>i.resource_id===${JSON.stringify(journey.ids.groups[1].resource_id)})&&!r.auth.allowed_sessions.includes(${JSON.stringify(journey.ids.groups[0].session_id)})&&!r.auth.allowed_sessions.includes(${JSON.stringify(journey.ids.side.session_id)});})()`);
 journey.checks.push({name:'browser reload restores native target history and current group scope',status:reopen?'PASS':'FAIL'});
}catch(error){failure=error.stack;if(evaluate){try{journey=await evaluate('window.__i0RoleResult');}catch{}}}
finally{
 if(socket){try{socket.close();}catch{}}
 if(chrome.exitCode===null){chrome.kill('SIGINT');await Promise.race([new Promise(r=>chrome.once('exit',r)),delay(3000)]);if(chrome.exitCode===null)chrome.kill('SIGTERM');}
 await writeFile(path.join(out,'chrome.log'),log);
 const file='tests/integration/ui26/role-group-browser.mjs',sha256=createHash('sha256').update(await readFile(file)).digest('hex');
 const report={status:!failure&&journey?.checks.every(c=>c.status==='PASS')&&!exceptions.length?'PASS':'FAIL',boundary:'EXTERNAL_NATIVE_ROLE_GROUP_BROWSER_PROVIDER_UNVERIFIED',remoteInputsSuppliedByC0:{ui:a['remote-ui-input'],backend:a['remote-backend-input']},remoteInputsVerifiedByDriver:false,backendStarted:false,modelStarted:false,max_output_tokens:4096,max_iterations:4,synthetic:['registry','identity','test text'],harness:{file,sha256},journey,exceptions,failure,blockedRequests,profile,childEnvironmentKeys:Object.keys(env)};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify({status:report.status,checks:journey?.checks,failure,out}));
 if(report.status!=='PASS')process.exitCode=1;
}
