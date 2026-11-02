// External host only. Actual U09/U10 controller + U01 draft; never chat/send/mic.
import {spawn} from 'node:child_process';
import {readSync,closeSync,writeFileSync} from 'node:fs';
import {mkdir,mkdtemp,readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {parseArgs} from 'node:util';
const {values:a}=parseArgs({options:{'external-base-url':{type:'string'},'token-input-fd':{type:'string'},
 'audio':{type:'string'},'submit-once':{type:'boolean'},'remote-ui-input':{type:'string'},
 'remote-backend-input':{type:'string'},'expect-fixture':{type:'string'}}});
const origin=new URL(a['external-base-url']);
if(!['http:','https:'].includes(origin.protocol)||origin.username||origin.password||origin.search||origin.hash||origin.pathname!=='/')throw Error('plain origin required');
const fd=Number(a['token-input-fd']);
if(!Number.isInteger(fd)||fd<3||!a.audio||!a['submit-once']||!a['remote-ui-input']||!a['remote-backend-input'])throw Error('FD/audio/explicit submit/fixed inputs required');
if(a['expect-fixture']&&!['completed','unknown','denied'].includes(a['expect-fixture']))throw Error('invalid fixture outcome');
const raw=await readFile(a.audio);
if(raw.length>1024*1024||raw.toString('ascii',0,4)!=='RIFF'||raw.toString('ascii',8,12)!=='WAVE')throw Error('short PCM16 WAV required');
let fmt,dataSize;for(let p=12;p+8<=raw.length;){const n=raw.readUInt32LE(p+4),tag=raw.toString('ascii',p,p+4);if(p+8+n>raw.length)throw Error('truncated WAV');if(tag==='fmt ')fmt=raw.subarray(p+8,p+8+n);if(tag==='data')dataSize=n;p+=8+n+(n%2);}
if(!fmt||fmt.length<16||fmt.readUInt16LE(0)!==1||![1,2].includes(fmt.readUInt16LE(2))||fmt.readUInt16LE(14)!==16||!dataSize)throw Error('PCM16 format required');
const duration=dataSize/(fmt.readUInt32LE(4)*fmt.readUInt16LE(2)*2);
if(Math.abs(duration-2.254)>0.0001)throw Error('supplied 2.254s synthetic canary required');
const audio={bytes:raw.length,duration_s:duration,sha256:createHash('sha256').update(raw).digest('hex')};
const out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt13/browser');await mkdir(out,{recursive:true});
let token;const bytes=Buffer.alloc(129);let size=0;
try{while(size<bytes.length){if(readSync(fd,bytes,size,1,null)!==1)throw Error('incomplete token');if(bytes[size++]===10)break;}if(bytes[size-1]!==10)throw Error('oversized token');token=bytes.subarray(0,size-1).toString('utf8');bytes.fill(0);}finally{closeSync(fd);}
if(!/^[A-Za-z0-9_-]{24,128}$/.test(token))throw Error('invalid token');
const profile=await mkdtemp(path.join(tmpdir(),'u26-asr-chrome-'));
const env=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
const chrome=spawn(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless=new','--incognito','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank'],{env,stdio:['ignore','pipe','pipe']});
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let socket,cdp,evaluate,failure,journey,log='',blockedRequests=0,forbiddenRequests=0;const exceptions=[];
for(const stream of [chrome.stdout,chrome.stderr])stream.on('data',b=>log+=b);
chrome.on('error',e=>{failure=e.name;});
async function ready(){for(let i=0;i<1200;i++){if(await evaluate('window.ui26?.ready===true'))return;await delay(100);}throw Error('readiness timeout');}
function persist(){writeFileSync(path.join(out,'report.json'),JSON.stringify({
 status:failure?'FAIL':'IN_PROGRESS',boundary:a['expect-fixture']?'FAKE_TRANSPORT_KEY_ACCOUNT':'C0_REAL_ASR_OBSERVATION',
 remoteInputsSuppliedByC0:{ui:a['remote-ui-input'],backend:a['remote-backend-input']},remoteInputsVerifiedByDriver:false,
 audio,journey,forbiddenRequests,blockedRequests,exceptions,failure},null,2)+'\n');}

async function browserJourney(encoded,fixture){
 const ctx=window.ui26.ctx,checks=[],r={checks};window.__i0ASRResult=r;
 const assert=(name,ok,evidence)=>{checks.push({name,status:ok?'PASS':'FAIL',evidence});if(!ok)throw Error(name);};
 const checkpoint=async()=>{await window.__i0ASRCheckpoint(JSON.stringify(r));};
 assert('complete mounted candidate',window.ui26.mounted.length===25&&window.ui26.failed.length===0);
 assert('HTTP-only UI token',!document.cookie.includes('ui26_test_session='));
 await ctx.dispatch('view',{id:'mimi'});await ctx.dispatch('chat:open',{session_id:'session-a'});
 const input=document.querySelector('#input');input.value='Original draft';input.dispatchEvent(new Event('input',{bubbles:true}));
 r.originalDraft=await ctx.dispatch('chat:draft-capture',{});
 r.before=await ctx.http('/api/features/i0-asr/observation');
 const {prepareCanary}=await import('/api/features/i0-asr/adapter.mjs');
 const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
 const canary=await prepareCanary(ctx,new Blob([bytes],{type:'audio/wav'}),{requestKey:'i0-a13-asr'});
 r.prepared=structuredClone(canary.prepared);
 const afterPrepare=await ctx.http('/api/features/i0-asr/observation');
 assert('U09 upload/U10 prepare keeps original draft and no dispatch',r.prepared.state==='prepared'&&input.value==='Original draft'&&afterPrepare.journal_attempts.length===0,afterPrepare);
 await checkpoint();
 r.providerOutcome=structuredClone(await canary.submitOnce());await checkpoint();
 let repeated=false;try{await canary.submitOnce();}catch{repeated=true;}
 assert('adapter admits exactly one explicit submission',repeated);
 r.resumed=structuredClone(await canary.resume());
 r.listed=await canary.persistedReadback();
 const attempt=r.prepared.attempt_id;
 assert('resume/list retain original attempt',r.providerOutcome.attempt_id===attempt&&r.resumed.attempt_id===attempt&&r.listed.jobs.length===1&&r.listed.jobs[0].attempt_id===attempt);
 r.original=await ctx.http('/api/features/attachments/original?'+new URLSearchParams({session_id:'session-a',request_key:'audio'}));
 assert('original PCM bytes read back unchanged',r.original.content_base64===encoded);
 // Original bytes stay in isolated storage; keep only fingerprint in report.
 delete r.original.content_base64;
 const completed=r.providerOutcome.state==='completed';
 if(completed){
   r.transcript=r.providerOutcome.capability_result.data.transcript_raw;
   assert('actual U01 inserts provider transcript into original draft',typeof r.transcript==='string'&&r.transcript.trim().length>0&&input.value.includes(r.transcript)&&input.value.startsWith('Original draft'));
   r.insertedDraft=await ctx.dispatch('chat:draft-capture',{});
   r.insertedText=input.value;
   await canary.insertOriginalDraft();await canary.insertOriginalDraft();
   // Exercise U01's durable attempt-key dedup as well as U10's in-memory guard.
   r.u01Duplicate=await ctx.dispatch('chat:draft-insert',{session_id:r.insertedDraft.session_id,
     draft_id:r.insertedDraft.draft_id,expected_revision:r.insertedDraft.revision,
     text:r.transcript,request_key:attempt,explicit:true});
   r.afterDuplicate=await ctx.dispatch('chat:draft-capture',{});
   assert('repeat insert leaves draft text and revision unchanged',r.u01Duplicate.inserted===false&&
     input.value===r.insertedText&&JSON.stringify(r.insertedDraft)===JSON.stringify(r.afterDuplicate));
 }else assert('denial/UNKNOWN never inserts transcript',input.value==='Original draft');
 r.after=await ctx.http('/api/features/i0-asr/observation');await checkpoint();
 r.recovery=await ctx.http('/api/features/i0-asr/fence-reopen',{method:'POST',body:{}});
 r.afterReopenResume=await ctx.http('/api/features/asr/resume',{method:'POST',body:{session_id:'session-a',request_key:'i0-a13-asr'}});
 assert('native source consent is lost after fence/reopen',r.afterReopenResume.state==='needs_authorization');
 // Explicit consent for readback of the original row only, never a new attempt.
 r.readback=await ctx.http('/api/features/asr/submit',{method:'POST',body:{session_id:'session-a',request_key:'i0-a13-asr'}});
 assert('persisted readback preserves original outcome/result',r.readback.attempt_id===attempt&&r.readback.state===r.providerOutcome.state&&
   (!completed||JSON.stringify(r.readback.capability_result)===JSON.stringify(r.providerOutcome.capability_result)));
 r.finalObservation=await ctx.http('/api/features/i0-asr/observation');
 assert('same MM owner and unchanged account mirror across reopen',r.recovery.same_mm_owner&&r.recovery.same_store_objects&&r.finalObservation.mirror_matches&&JSON.stringify(r.finalObservation.this_account_attempt)===JSON.stringify(r.after.this_account_attempt));
 assert('zero native messages and zero model agent construction',r.finalObservation.native_messages===0&&r.finalObservation.native_agent_constructions===0);
 if(fixture){
   const count=r.finalObservation.fixture_counts,expected=fixture==='denied'?0:1;
   assert('FAKE key/transport exact count, no refund/resend',count.key_calls===expected&&count.transport_calls===expected,count);
   assert('fixture outcome observed',fixture==='denied'?r.providerOutcome.state!=='completed':r.providerOutcome.state===fixture);
 }else assert('actual completed outcome required',completed);
 canary.dispose();await checkpoint();return r;
}

try{
 let pages;for(let i=0;i<150;i++){try{pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();if(pages.some(p=>p.type==='page'))break;}catch{}await delay(100);}
 if(!pages)throw Error('Chrome startup timeout');
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p){clearTimeout(p.timer);m.error?p.reject(Error('CDP error')):p.resolve(m.result);}}
 else if(m.method==='Runtime.exceptionThrown')exceptions.push({text:m.params.exceptionDetails.text});
 else if(m.method==='Runtime.bindingCalled'&&m.params.name==='__i0ASRCheckpoint'){
   journey=JSON.parse(m.params.payload);persist();
 }else if(m.method==='Fetch.requestPaused'){
   const {requestId,request}=m.params,u=new URL(request.url);
   const forbidden=/\/(chat|runs)(\/|$)/.test(u.pathname)&&request.method==='POST';
   if(forbidden)forbiddenRequests++;
   const allowed=u.origin===origin.origin&&!forbidden;if(!allowed)blockedRequests++;
   cdp(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId}:{requestId,errorReason:'BlockedByClient'}).catch(()=>{});
 }});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id,timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout'));},120000);pending.set(key,{resolve,reject,timer});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description?.split('\n')[0]||r.exceptionDetails.text);return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');await cdp('Runtime.addBinding',{name:'__i0ASRCheckpoint'});
 await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
 const cookie=await cdp('Network.setCookie',{name:'ui26_test_session',value:token,url:origin.origin+'/',httpOnly:true,secure:origin.protocol==='https:',sameSite:'Strict'});
 if(!cookie.success)throw Error('cookie rejected');token=undefined;
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:origin.origin+'/'});await ready();
 journey=await evaluate(`(${browserJourney.toString()})(${JSON.stringify(raw.toString('base64'))},${JSON.stringify(a['expect-fixture']||null)})`);
 const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,'draft.png'),Buffer.from(shot.data,'base64'));
}catch(error){failure=error.message;if(evaluate){try{journey=await evaluate('window.__i0ASRResult');}catch{}}}
finally{
 if(socket)socket.close();
 if(chrome.exitCode===null){chrome.kill('SIGINT');await Promise.race([new Promise(r=>chrome.once('exit',r)),delay(3000)]);if(chrome.exitCode===null)chrome.kill('SIGTERM');}
 await writeFile(path.join(out,'chrome.log'),log);
 await persist();
 const report=JSON.parse(await readFile(path.join(out,'report.json'),'utf8'));
 report.status=!failure&&journey?.checks.every(c=>c.status==='PASS')&&!exceptions.length&&forbiddenRequests===0?'PASS':'FAIL';
 report.profile=profile;report.backendStarted=false;report.modelStarted=false;
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({status:report.status,checks:journey?.checks.map(({name,status})=>({name,status})),failure}));
 if(report.status!=='PASS')process.exitCode=1;
}
