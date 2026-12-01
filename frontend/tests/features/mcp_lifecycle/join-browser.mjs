import {reloadDocument} from './navigation.mjs';
import {writeFile} from 'node:fs/promises';
import {setTimeout as pause} from 'node:timers/promises';
const [port,out,httpPort,phase]=process.argv.slice(2),base=`http://127.0.0.1:${httpPort}`;
let diagnosticPhase='bootstrap',pointerStep=0;
// Covers setup failures before the guarded browser journey starts; the handler
// emits fixed facts only and does not suppress Node's normal failure behavior.
process.on('uncaughtExceptionMonitor',()=>console.error('MCP_JOIN_DIAGNOSTIC '+JSON.stringify({phase:diagnosticPhase,code:'UNCAUGHT_ERROR',step:pointerStep})));
const page=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(x=>x.type==='page');
if(!page?.webSocketDebuggerUrl)throw Object.assign(Error('CDP page target missing webSocketDebuggerUrl'),{joinDiagnosticCode:'CDP_ERROR'});
const ws=new WebSocket(page.webSocketDebuggerUrl);let seq=0,wsFailure=null;const pending=new Map(),requests=[],bodies=[],diagnostics=[];
const rejectPending=err=>{
 const error=Object.assign(err instanceof Error?err:Error(String(err)),{joinDiagnosticCode:'CDP_ERROR'});
 if(!wsFailure)wsFailure=error;
 for(const [id,p] of pending){pending.delete(id);p.reject(wsFailure);}
};
ws.addEventListener('close',e=>rejectPending(Error(`CDP WebSocket closed unexpectedly (code=${e.code}, reason=${e.reason||'none'})`)));
ws.addEventListener('error',e=>rejectPending(Error(`CDP WebSocket error: ${e?.message||e?.error?.message||'connection error'}`)));
await new Promise((resolve,reject)=>{
 if(wsFailure)return reject(wsFailure);
 const onOpen=()=>{cleanup();resolve();};
 const onClose=e=>{cleanup();reject(wsFailure||Error(`CDP WebSocket closed before open (code=${e.code}, reason=${e.reason||'none'})`));};
 const onError=e=>{cleanup();reject(wsFailure||Error(`CDP WebSocket error before open: ${e?.message||e?.error?.message||'connection error'}`));};
 const cleanup=()=>{ws.removeEventListener('open',onOpen);ws.removeEventListener('close',onClose);ws.removeEventListener('error',onError);};
 ws.addEventListener('open',onOpen);ws.addEventListener('close',onClose);ws.addEventListener('error',onError);
});
ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method==='Network.responseReceived')requests.push(m.params);if(m.method==='Network.loadingFinished')bodies.push(m.params);if(['Runtime.consoleAPICalled','Runtime.exceptionThrown','Network.loadingFailed'].includes(m.method))diagnostics.push(m);if(m.method==='Fetch.requestPaused')globalThis.pausedResponse=m.params;const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Object.assign(Error(JSON.stringify(m.error)),{joinDiagnosticCode:'CDP_ERROR'})):p.resolve(m.result);}});
const call=(method,params={})=>new Promise((resolve,reject)=>{
 if(wsFailure||ws.readyState>=WebSocket.CLOSING){reject(wsFailure||Object.assign(Error(`CDP WebSocket not open (readyState=${ws.readyState})`),{joinDiagnosticCode:'CDP_ERROR'}));return;}
 const id=++seq;pending.set(id,{resolve,reject});
 try{ws.send(JSON.stringify({id,method,params}));}catch(err){pending.delete(id);reject(Object.assign(err,{joinDiagnosticCode:'CDP_ERROR'}));}
});
const ev=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails){const error=Error(JSON.stringify(r.exceptionDetails));error.joinDiagnosticCode='RUNTIME_ERROR';throw error;}return r.result.value;};
const wait=async e=>{for(let i=0;i<750;i++){if(await ev(e))return;await pause(40);}throw Error('timeout '+e);};
const assertionCodes = {"A private UI or auth survived subject retirement":"ASSERT_01","A private UI survived subject retirement":"ASSERT_02","A/B scope mismatch":"ASSERT_03","MCP receipt missing or replay differs":"ASSERT_04","actual Core receipt missing while away":"ASSERT_05","approval receipt missing":"ASSERT_06","away chat history missing":"ASSERT_07","chat readback missing":"ASSERT_08","denial not checked with finance open":"ASSERT_09","draft lost":"ASSERT_10","duplicate finance":"ASSERT_11","export not accepted":"ASSERT_12","late watch resurrected":"ASSERT_13","lazy A intent not held":"ASSERT_14","no accepted export response":"ASSERT_15","no answer before permission revoke":"ASSERT_16","no held old answer":"ASSERT_17","no in-flight native SSE":"ASSERT_18","notification delivery receipt missing":"ASSERT_19","notification not queued":"ASSERT_20","old answer published":"ASSERT_21","old auth or UI survived false context":"ASSERT_22","old runtime survived false context reload":"ASSERT_23","ordinary MCP write/read/receipt replay failed":"ASSERT_24","persisted pageshow did not reload":"ASSERT_25","queued A memory request ran under B":"ASSERT_26","revoked finance direct read admitted":"ASSERT_27","revoked late output published":"ASSERT_28","specialized home resource":"ASSERT_29","watch close was not exactly once":"ASSERT_30","watch creation not held":"ASSERT_31"};
const pointer=async expression=>{
 const step=++pointerStep;
 await ev(`(${expression})?.scrollIntoView({block:'center'})`);await pause(120);
 const point=await ev(`(()=>{const e=${expression};if(!e)return{missing:true};const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,top=document.elementFromPoint(x,y);const tags=new Set(['HTML','BODY','DIV','SECTION','DIALOG','BUTTON','INPUT','TEXTAREA','SPAN','P','FORM','LABEL','HEADER','FOOTER','NAV','MAIN','ASIDE','ARTICLE','A','IMG','UL','LI','H1','H2','H3']);const ids=new Set(['app','overview-enter','overview-entry','overview-close','mimi-overview','pbtn','workspace-recovery','input','thread']);const classes=new Set(['app','enterprise-nav','overview-entry','mimi-overview','workspace-recovery','toast','on','meeting-transcripts','meeting-actions','enterprise-panel','enterprise-surface','modal','backdrop']);const clean=n=>{if(!n)return null;const q=n.getBoundingClientRect(),path=[];for(let a=n;a&&path.length<8;a=a.parentElement)path.unshift((tags.has(a.tagName)?a.tagName:'OTHER')+':'+(a.parentElement?[...a.parentElement.children].indexOf(a)+1:1));return{tag:tags.has(n.tagName)?n.tagName:'OTHER',id:ids.has(n.id)?n.id:null,classes:[...n.classList].filter(c=>classes.has(c)).sort().slice(0,6),path:path.join('/'),rect:{x:q.x,y:q.y,width:q.width,height:q.height}}};return{x,y,hit:!!top&&(top===e||e.contains(top)),safe:{target:clean(e),hit:clean(top),point:{x,y},viewport:{width:innerWidth,height:innerHeight},dialogs:{total:document.querySelectorAll('dialog').length,open:document.querySelectorAll('dialog[open]').length}}}})()`);
 if(!point.hit){if(point.safe)console.error('MCP_HIT_DIAGNOSTIC '+JSON.stringify({step,...point.safe}));throw Error(point.missing?'missing target':'target obscured');}
 await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,x:point.x,y:point.y});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,x:point.x,y:point.y});
};
const shot=async name=>{const r=await call('Page.captureScreenshot');await writeFile(out+'/'+name+'.png',Buffer.from(r.data,'base64'));};
try {
 await call('Page.enable');
 await call('Runtime.enable');
 await call('Page.addScriptToEvaluateOnNewDocument',{source:`(()=>{const intervals=new Set(),timeouts=new Set();const si=setInterval,ci=clearInterval,st=setTimeout,ct=clearTimeout;window.setInterval=(fn,ms,...a)=>{const id=si(fn,ms,...a);intervals.add(id);return id};window.clearInterval=id=>{intervals.delete(id);ci(id)};window.setTimeout=(fn,ms,...a)=>{const id=st(()=>{timeouts.delete(id);fn(...a)},ms);timeouts.add(id);return id};window.clearTimeout=id=>{timeouts.delete(id);ct(id)};window.__timers=()=>({intervals:intervals.size,timeouts:timeouts.size});})();`});
 await call('Network.enable');await call('Network.setCacheDisabled',{cacheDisabled:true});await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await call('Page.navigate',{url:base});await wait('window.ui26?.ready');await pause(600);
 const snapshot=async()=>({mounted:await ev('window.ui26?.mounted'),inspection:await ev('window.ui26?.inspect?.()'),timers:await ev('window.__timers()'),resources:await ev('performance.getEntriesByType("resource").map(x=>({name:new URL(x.name).pathname,bytes:x.decodedBodySize,transfer:x.transferSize,duration:x.duration}))'),counts:await ev('fetch("/fixture-counts").then(r=>r.json())')});
 diagnosticPhase='home';
 const home=await snapshot();await writeFile(out+'/home.json',JSON.stringify(home,null,2));
 if(phase==='candidate'&&home.resources.some(x=>/enterprise\.js|enterprise_finance\/|enterprise_meetings\/|browser_runtime\//.test(x.name)))throw Error('specialized home resource');
 diagnosticPhase='chat';
 await pointer(`document.querySelector('#overview-enter')`);await shot('desktop-home');
 const chatStarted=Date.now();await pointer(`document.querySelector('#input')`);await call('Input.insertText',{text:'lifecycle first actual chat'});await pointer(`document.querySelector('#composer button[type=submit]')`);await wait(`document.querySelector('#thread').textContent.includes('Isolated protocol output')`);
 const chat=await ev(`fetch('/api/features/target_role/sessions/session-a/messages').then(r=>r.json())`);if(!JSON.stringify(chat).includes('lifecycle first actual chat'))throw Error('chat readback missing');
 await writeFile(out+'/chat.json',JSON.stringify({durationMs:Date.now()-chatStarted,readback:chat},null,2));
 diagnosticPhase='watch';
 const financeStarted=Date.now();await pointer(`document.querySelector('#pbtn')`);await pause(400);
 globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_access/watch/open',requestStage:'Response'}]});await pointer(`document.querySelector('.enterprise-nav')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('watch creation not held');const heldWatch=globalThis.pausedResponse;await pointer(`document.querySelector('.enterprise-nav')`);await call('Fetch.continueRequest',{requestId:heldWatch.requestId});await call('Fetch.disable');await wait(`fetch('/fixture-watch-count').then(r=>r.json()).then(x=>x.watches===0)`);if(await ev(`document.querySelector('[data-enterprise-feature]')!==null`))throw Error('late watch resurrected');const settled=await ev(`fetch('/fixture-counts').then(r=>r.json())`);if(settled['/api/features/enterprise_access/watch/open']!==1||settled['/api/features/enterprise_access/watch/close']!==1)throw Error('watch close was not exactly once');await writeFile(out+'/watch-settlement.json',JSON.stringify(settled,null,2));
 diagnosticPhase='finance';
 await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);const financeActivationMs=Date.now()-financeStarted;
 const click=text=>pointer(`[...document.querySelectorAll('button')].find(x=>x.textContent===${JSON.stringify(text)})`);
 await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers > p')?.textContent === (document.documentElement.lang.toLowerCase().startsWith('en') ? 'Current revision: r1' : '当前版本: r1')`);
 await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);await wait(`document.body.textContent.includes('SYNTHETIC VALUE 12.50')`);
 await shot('desktop-finance');
 diagnosticPhase='receipts';
 const mcp=await ev(`fetch('/fixture-mcp').then(r=>r.json())`);if(mcp.write?.result?.isError!==false || mcp.read?.result?.isError!==false || mcp.replay?.result?.isError!==false || mcp.task_count!==1)throw Error('ordinary MCP write/read/receipt replay failed');const writeReceipt=JSON.parse(mcp.write.result.content[0].text),replayReceipt=JSON.parse(mcp.replay.result.content[0].text);if(writeReceipt.data?.applied!==true || replayReceipt.data?.applied!==false || replayReceipt.data?.reason!=='already_recorded' || JSON.stringify(writeReceipt.data.task)!==JSON.stringify(replayReceipt.data.task))throw Error('MCP receipt missing or replay differs');
 const decision=await ev(`fetch('/api/features/approval/items/a/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:'session-a',run_id:'r',request_id:'q',request_key:'join-approval',expected_version:1,choice:'once'})}).then(r=>r.json())`);
 await pointer(`document.querySelector('.enterprise-nav')`);const approvalReceipt=await ev(`fetch('/fixture-global-execute').then(r=>r.json())`);if(approvalReceipt.receipt?.receipt_id!=='actual-core-approval-receipt')throw Error('approval receipt missing');
 const queued=await ev(`fetch('/api/features/notifications/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reference:{session_id:'session-a',message_id:'message-a'},channel_id:'private',action:'notify',dedupe_key:'join-notification'})}).then(r=>r.json())`);if(queued.item?.status!=='queued')throw Error('notification not queued');
 const delivered=await ev(`fetch('/fixture-deliver').then(r=>r.json())`);if(!delivered.items?.[0]?.delivered||delivered.items[0].remote_receipt_id!=='fixture-remote-ack')throw Error('notification delivery receipt missing');const read=await ev(`fetch('/api/features/notifications/items/'+${JSON.stringify(queued.item.notification_id)}+'/read',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json())`);await writeFile(out+'/global-receipts.json',JSON.stringify({mcp,decision,approvalReceipt,queued,delivered,read},null,2));
 await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers > p')?.textContent === (document.documentElement.lang.toLowerCase().startsWith('en') ? 'Current revision: r1' : '当前版本: r1')`);
 diagnosticPhase='chat_away';
 const finance={...await snapshot(),activationMs:financeActivationMs};
 if(phase==='candidate'){
  globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/target_role/sessions/*/chat/stream',requestStage:'Response'}]});
  await ev(`window.__awayChatDone=false;void window.ui26.ctx.dispatch('chat:send',{value:'SSE completes while finance away'}).then(()=>window.__awayChatDone=true)`);
  for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no in-flight native SSE');
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);await call('Fetch.continueRequest',{requestId:globalThis.pausedResponse.requestId});await call('Fetch.disable');await wait('window.__awayChatDone');
  const history=await ev(`fetch('/api/features/target_role/sessions/session-a/messages').then(r=>r.json())`);if(!JSON.stringify(history).includes('SSE completes while finance away'))throw Error('away chat history missing');await writeFile(out+'/chat-away.json',JSON.stringify({history,inspection:await ev('window.ui26.inspect()')},null,2));
  globalThis.pausedResponse=null;await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers > p')?.textContent === (document.documentElement.lang.toLowerCase().startsWith('en') ? 'Current revision: r1' : '当前版本: r1')`);
 }
 if(phase==='candidate'){
 diagnosticPhase='export_away';
  await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);await wait(`document.body.textContent.includes('SYNTHETIC VALUE 12.50')`);
  await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/export',requestStage:'Response'}]});
  await pointer(`document.querySelector('[data-finance-export]')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no accepted export response');
  const paused=globalThis.pausedResponse,body=await call('Fetch.getResponseBody',{requestId:paused.requestId}),receipt=JSON.parse(body.base64Encoded?atob(body.body):body.body);
  if(receipt.outcome!=='success')throw Error('export not accepted');
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);await call('Fetch.continueRequest',{requestId:paused.requestId});await call('Fetch.disable');
  const readback=await ev(`fetch('/fixture-receipt?export_id='+${JSON.stringify(receipt.payload.export_id)}).then(r=>r.json())`);if(readback.export_id!==receipt.payload.export_id||!readback.digest)throw Error('actual Core receipt missing while away');await writeFile(out+'/accepted-away.json',JSON.stringify({receipt,readback},null,2));
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);
 }

 if(phase==='candidate'){
 diagnosticPhase='scope_switch';
  await ev(`document.querySelector('#input').value='preserved draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}))`);await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);
  if(!await ev(`document.querySelector('#input').value==='preserved draft'`))throw Error('draft lost');
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);
  if(await ev(`document.querySelectorAll('[data-enterprise-feature="enterprise_finance"]').length`)!==1)throw Error('duplicate finance');
  await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers > p')?.textContent === (document.documentElement.lang.toLowerCase().startsWith('en') ? 'Current revision: r1' : '当前版本: r1')`);
  globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/answer',requestStage:'Response'}]});
  await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no held old answer');const oldAnswer=globalThis.pausedResponse;
  const scopes=[];for(const expected of [2,3]){await ev(`fetch('/fixture-host-replace')`);await pause(1300);await wait(`document.body.textContent.includes('Synthetic native statement')`);scopes.push(await ev(`fetch('/api/features/enterprise_access/context').then(r=>r.json())`));if(expected===2){await call('Fetch.continueRequest',{requestId:oldAnswer.requestId});await call('Fetch.disable');await pause(300);if(await ev(`document.querySelector('.finance-answers')?.textContent.includes('SYNTHETIC VALUE')`))throw Error('old answer published');}}
  if(scopes[0].generation!==2||scopes[1].generation!==3||scopes[1].customer_id!=='customer-b')throw Error('A/B scope mismatch');await writeFile(out+'/scope-switch.json',JSON.stringify({scopes,oldAnswerDiscarded:true},null,2));
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);
 }
 await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers > p')?.textContent === (document.documentElement.lang.toLowerCase().startsWith('en') ? 'Current revision: r1' : '当前版本: r1')`);
 diagnosticPhase='revoke';
 globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/answer',requestStage:'Response'}]});await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no answer before permission revoke');const revokedAnswer=globalThis.pausedResponse;
 const proofBefore=await ev(`fetch('/api/features/enterprise_access/context').then(r=>r.json())`);await ev(`fetch('/fixture-revoke')`);await pause(1300);const proofAfter=await ev(`fetch('/api/features/enterprise_access/context').then(r=>r.json())`);await call('Fetch.continueRequest',{requestId:revokedAnswer.requestId});await call('Fetch.disable');await pause(200);if(await ev(`document.querySelector('.finance-answers')?.textContent.includes('SYNTHETIC VALUE')`))throw Error('revoked late output published');if(!await ev(`document.querySelector('[data-enterprise-feature]')!==null`))throw Error('denial not checked with finance open');const denied=await ev(`fetch('/api/features/enterprise_finance/materials').then(async r=>({status:r.status,body:await r.json()}))`);if(proofAfter.permissions.finance.list_materials!==false||denied.status<400)throw Error('revoked finance direct read admitted');await writeFile(out+'/permission-revoke.json',JSON.stringify({proofBefore,proofAfter,denied},null,2));
 diagnosticPhase='subject_switch';
 await ev(`document.querySelector('#input').value='PRIVATE A DRAFT';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}));void window.ui26.ctx.dispatch('quote',{name:'PRIVATE A ATTACHMENT',text:'private A quote'})`);
 globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/web/features/mimi_memory/feature.js',requestStage:'Response'}]});await ev(`void window.ui26.ctx.dispatch('memory:remember',{value:'QUEUED A WRITE'}).catch(()=>{})`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('lazy A intent not held');
 await ev(`fetch('/fixture-subject-B')`);await ev(`void window.ui26.activate('enterprise_finance')`);await pause(800);await call('Fetch.disable');
 await wait(`window.ui26?.inspect().retired && document.querySelector('#workspace-recovery button')`);
 if(await ev(`window.ui26.ctx.auth.authenticated || document.querySelector('#app').children.length || document.body.textContent.includes('PRIVATE A ATTACHMENT') || document.body.textContent.includes('lifecycle first actual chat')`))throw Error('A private UI or auth survived subject retirement');
 await reloadDocument({call,ev,wait,trigger:()=>pointer(`document.querySelector('#workspace-recovery button')`)});
 await wait(`window.ui26?.ready && window.ui26.ctx.auth.principal==='principal-B'`);if(await ev(`document.body.textContent.includes('PRIVATE A ATTACHMENT')||document.querySelector('#input').value==='PRIVATE A DRAFT'||document.body.textContent.includes('lifecycle first actual chat')`))throw Error('A private UI survived subject retirement');const afterSubject=await ev(`fetch('/fixture-counts').then(r=>r.json())`);if(Object.entries(afterSubject).some(([path,count])=>path.includes('/mimi_memory/')&&!path.endsWith('.js')&&count>0))throw Error('queued A memory request ran under B');await writeFile(out+'/subject-retirement.json',JSON.stringify({auth:await ev('window.ui26.ctx.auth'),counts:afterSubject,privateAAbsent:true},null,2));
 await writeFile(out+'/subject-bootstrap.json',JSON.stringify({state:await ev(`(async()=>({context:await fetch('/api/context').then(async r=>({status:r.status,body:await r.json()})),shellError:document.querySelector('#app')?.dataset.shellError||null,failed:window.ui26.failed,inspection:window.ui26.inspect()}))()`),diagnostics},null,2));
 if(phase==='candidate'){
  await ev(`document.querySelector('#input').value='preserved draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}))`);
 diagnosticPhase='narrow';
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:false});await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
  await ev(`localStorage.setItem('mimi.language','en')`);
  await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});await call('Input.dispatchKeyEvent',{type:'keyUp',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
  await reloadDocument({call,ev,wait,trigger:()=>ev(`window.__beforeRestore=performance.timeOrigin;window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))`)});if(await ev('Boolean(window.__beforeRestore)'))throw Error('persisted pageshow did not reload');await wait(`document.querySelector('#input').value==='preserved draft'`);
  if(await ev(`document.querySelector('#mimi-overview').open`))await pointer(`document.querySelector('#overview-enter')`);await shot('narrow-home');
  await ev(`fetch('/fixture-auth-failure')`);await ev(`void window.ui26.ctx.http('/api/context').catch(()=>{})`);await wait(`window.ui26?.inspect().retired && document.querySelector('#workspace-recovery button')`);if(await ev(`window.ui26.ctx.auth.authenticated || document.querySelector('#app').children.length`))throw Error('old auth or UI survived false context');
  const beforeAuthReload=await ev('performance.timeOrigin');await pointer(`document.querySelector('#workspace-recovery button')`);await wait(`performance.timeOrigin!==${JSON.stringify(beforeAuthReload)}`);await wait(`document.querySelector('#app').dataset.shellError==='AUTH_REQUIRED'`);if(await ev(`Boolean(window.ui26)`))throw Error('old runtime survived false context reload');


 }
 diagnosticPhase='result';
 await writeFile(out+'/result.json',JSON.stringify({phase,home,finance,final:await snapshot(),requests:requests.map(x=>({url:x.response.url,type:x.type,encoded:x.response.encodedDataLength})),bodies},null,2));
 await shot('home');console.log('PASS actual App/Core synthetic native finance list/select/answer',phase);
} catch(error) {
 const message=typeof error?.message==='string'?error.message:'';const code=Object.hasOwn(assertionCodes,message)?assertionCodes[message] : (error?.joinDiagnosticCode==='CDP_ERROR'||error?.joinDiagnosticCode==='RUNTIME_ERROR'?error.joinDiagnosticCode:message==='missing target'?'TARGET_MISSING':message==='target obscured'?'TARGET_OBSCURED':message.startsWith('timeout ')?'WAIT_TIMEOUT':error?.name==='TypeError'?'TYPE_ERROR':error?.name==='SyntaxError'?'SYNTAX_ERROR':error?.name==='ReferenceError'?'REFERENCE_ERROR':'OTHER_ERROR');
 console.error('MCP_JOIN_DIAGNOSTIC '+JSON.stringify({phase:diagnosticPhase,code,step:pointerStep}));
 try {
  const state=await ev(`(async()=>({url:location.href,readyState:document.readyState,shellError:document.querySelector('#app')?.dataset.shellError,ui:window.ui26?{ready:window.ui26.ready,auth:window.ui26.ctx.auth,inspection:window.ui26.inspect(),failed:window.ui26.failed}:null,context:await fetch('/api/context').then(async r=>({status:r.status,body:await r.text()})),resources:performance.getEntriesByType('resource').map(x=>x.name),alerts:[...document.querySelectorAll('[role=alert]')].map(x=>x.textContent)}))()`);
  await writeFile(out+'/failure-diagnostics.json',JSON.stringify({error:String(error),state,diagnostics,requests:requests.map(x=>({url:x.response.url,status:x.response.status,type:x.type}))},null,2));
  await shot('failure');
 } catch(diagnosticError) {console.error('diagnostic capture failed',diagnosticError);}
 throw error;
} finally {ws.close();}
