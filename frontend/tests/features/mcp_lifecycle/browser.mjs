import {reloadDocument} from './navigation.mjs';
import {writeFile} from 'node:fs/promises';
import {setTimeout as pause} from 'node:timers/promises';
const [port,out,httpPort,phase]=process.argv.slice(2),base=`http://127.0.0.1:${httpPort}`;
const page=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(x=>x.type==='page');
const ws=new WebSocket(page.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r));let seq=0;const pending=new Map(),requests=[],bodies=[];
ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.method==='Network.responseReceived')requests.push(m.params);if(m.method==='Network.loadingFinished')bodies.push(m.params);if(m.method==='Fetch.requestPaused')globalThis.pausedResponse=m.params;const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
const ev=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const wait=async e=>{for(let i=0;i<750;i++){if(await ev(e))return;await pause(40);}throw Error('timeout '+e);};
const pointer=async expression=>{
 await ev(`(${expression})?.scrollIntoView({block:'center'})`);await pause(120);
 const point=await ev(`(()=>{const e=${expression};if(!e)throw Error('missing target');const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,top=document.elementFromPoint(x,y);if(!(top===e||e.contains(top)))throw Error('target obscured: '+e.textContent);return{x,y}})()`);
 await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
};
const shot=async name=>{const r=await call('Page.captureScreenshot');await writeFile(out+'/'+name+'.png',Buffer.from(r.data,'base64'));};
try {
 await call('Page.enable');
 await call('Page.addScriptToEvaluateOnNewDocument',{source:`(()=>{const intervals=new Set(),timeouts=new Set();const si=setInterval,ci=clearInterval,st=setTimeout,ct=clearTimeout;window.setInterval=(fn,ms,...a)=>{const id=si(fn,ms,...a);intervals.add(id);return id};window.clearInterval=id=>{intervals.delete(id);ci(id)};window.setTimeout=(fn,ms,...a)=>{const id=st(()=>{timeouts.delete(id);fn(...a)},ms);timeouts.add(id);return id};window.clearTimeout=id=>{timeouts.delete(id);ct(id)};window.__timers=()=>({intervals:intervals.size,timeouts:timeouts.size});})();`});
 await call('Network.enable');await call('Network.setCacheDisabled',{cacheDisabled:true});await call('Emulation.setDeviceMetricsOverride',{width:1280,height:900,deviceScaleFactor:1,mobile:false});await call('Page.navigate',{url:base});await wait('window.ui26?.ready');await pause(600);
 const snapshot=async()=>({mounted:await ev('window.ui26.mounted'),inspection:await ev('window.ui26.inspect?.()'),timers:await ev('window.__timers()'),resources:await ev('performance.getEntriesByType("resource").map(x=>({name:new URL(x.name).pathname,bytes:x.decodedBodySize,transfer:x.transferSize,duration:x.duration}))'),counts:await ev('fetch("/fixture-counts").then(r=>r.json())')});
 const home=await snapshot();await writeFile(out+'/home.json',JSON.stringify(home,null,2));
 if(phase==='candidate'&&home.resources.some(x=>/enterprise\.js|enterprise_finance\/|enterprise_meetings\/|browser_runtime\//.test(x.name)))throw Error('specialized home resource');
 await pointer(`document.querySelector('#overview-enter')`);await shot('desktop-home');
 const chatStarted=Date.now();await pointer(`document.querySelector('#input')`);await call('Input.insertText',{text:'lifecycle first actual chat'});await pointer(`document.querySelector('#composer button[type=submit]')`);await wait(`document.querySelector('#thread').textContent.includes('Isolated protocol output')`);
 const chat=await ev(`fetch('/api/features/target_role/sessions/session-a/messages').then(r=>r.json())`);if(!JSON.stringify(chat).includes('lifecycle first actual chat'))throw Error('chat readback missing');
 await writeFile(out+'/chat.json',JSON.stringify({durationMs:Date.now()-chatStarted,readback:chat},null,2));
 const financeStarted=Date.now();await pointer(`document.querySelector('#pbtn')`);await pause(400);await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);const financeActivationMs=Date.now()-financeStarted;
 const click=text=>pointer(`[...document.querySelectorAll('button')].find(x=>x.textContent===${JSON.stringify(text)})`);
 await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers')?.innerText.includes('Current revision: r1')`);
 await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);await wait(`document.body.textContent.includes('SYNTHETIC VALUE 12.50')`);
 await shot('desktop-finance');
 const finance={...await snapshot(),activationMs:financeActivationMs};
 if(phase==='candidate'){
  globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/target_role/sessions/*/chat/stream',requestStage:'Response'}]});
  await ev(`window.__awayChatDone=false;void window.ui26.ctx.dispatch('chat:send',{value:'SSE completes while finance away'}).then(()=>window.__awayChatDone=true)`);
  for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no in-flight native SSE');
  await pointer(`document.querySelector('.enterprise-nav')`);await wait(`!document.querySelector('[data-enterprise-feature]')`);await call('Fetch.continueRequest',{requestId:globalThis.pausedResponse.requestId});await call('Fetch.disable');await wait('window.__awayChatDone');
  const history=await ev(`fetch('/api/features/target_role/sessions/session-a/messages').then(r=>r.json())`);if(!JSON.stringify(history).includes('SSE completes while finance away'))throw Error('away chat history missing');await writeFile(out+'/chat-away.json',JSON.stringify({history,inspection:await ev('window.ui26.inspect()')},null,2));
  globalThis.pausedResponse=null;await pointer(`document.querySelector('.enterprise-nav')`);await wait(`document.body.textContent.includes('Synthetic native statement')`);await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers')?.innerText.includes('Current revision: r1')`);
 }
 if(phase==='candidate'){
  await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);await wait(`document.body.textContent.includes('SYNTHETIC VALUE 12.50')`);
  await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/export',requestStage:'Response'}]});
  await pointer(`document.querySelector('[data-finance-export]')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no accepted export response');
  const paused=globalThis.pausedResponse,body=await call('Fetch.getResponseBody',{requestId:paused.requestId}),receipt=JSON.parse(body.base64Encoded?atob(body.body):body.body);
  if(receipt.outcome!=='success')throw Error('export not accepted');
  await ev(`document.querySelector('.enterprise-nav').click()`);await wait(`!document.querySelector('[data-enterprise-feature]')`);await call('Fetch.continueRequest',{requestId:paused.requestId});await call('Fetch.disable');
  const readback=await ev(`fetch('/fixture-receipt?export_id='+${JSON.stringify(receipt.payload.export_id)}).then(r=>r.json())`);if(readback.export_id!==receipt.payload.export_id||!readback.digest)throw Error('actual Core receipt missing while away');await writeFile(out+'/accepted-away.json',JSON.stringify({receipt,readback},null,2));
  await ev(`document.querySelector('.enterprise-nav').click()`);await wait(`document.body.textContent.includes('Synthetic native statement')`);
 }

 if(phase==='candidate'){
  await ev(`document.querySelector('#input').value='preserved draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('.enterprise-nav').click()`);await wait(`!document.querySelector('[data-enterprise-feature]')`);
  if(!await ev(`document.querySelector('#input').value==='preserved draft'`))throw Error('draft lost');
  await ev(`document.querySelector('.enterprise-nav').click()`);await wait(`document.body.textContent.includes('Synthetic native statement')`);
  if(await ev(`document.querySelectorAll('[data-enterprise-feature="enterprise_finance"]').length`)!==1)throw Error('duplicate finance');
  await click('Synthetic native statement · r1');await wait(`document.querySelector('.finance-answers')?.innerText.includes('Current revision: r1')`);
  globalThis.pausedResponse=null;await call('Fetch.enable',{patterns:[{urlPattern:'*/api/features/enterprise_finance/answer',requestStage:'Response'}]});
  await pointer(`document.querySelector('[data-finance-question] input')`);await call('Input.insertText',{text:'Revenue?'});await pointer(`document.querySelector('[data-finance-question] button')`);for(let i=0;i<250&&!globalThis.pausedResponse;i++)await pause(30);if(!globalThis.pausedResponse)throw Error('no held old answer');const oldAnswer=globalThis.pausedResponse;
  const scopes=[];for(const expected of [2,3]){await ev(`fetch('/fixture-host-replace')`);await pause(1300);await wait(`document.body.textContent.includes('Synthetic native statement')`);scopes.push(await ev(`fetch('/api/features/enterprise_access/context').then(r=>r.json())`));if(expected===2){await call('Fetch.continueRequest',{requestId:oldAnswer.requestId});await call('Fetch.disable');await pause(300);if(await ev(`document.querySelector('.finance-answers')?.textContent.includes('SYNTHETIC VALUE')`))throw Error('old answer published');}}
  if(scopes[0].generation!==2||scopes[1].generation!==3||scopes[1].customer_id!=='customer-b')throw Error('A/B scope mismatch');await writeFile(out+'/scope-switch.json',JSON.stringify({scopes,oldAnswerDiscarded:true},null,2));
  await ev(`document.querySelector('.enterprise-nav').click()`);await wait(`!document.querySelector('[data-enterprise-feature]')`);
 }
 if(phase==='candidate'){
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:false});await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
  await ev(`localStorage.setItem('mimi.language','en');document.querySelector('#overview-language')?.click()`);
  await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});await call('Input.dispatchKeyEvent',{type:'keyUp',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
  await reloadDocument({call,ev,wait,trigger:()=>ev(`window.__beforeRestore=performance.timeOrigin;window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))`)});if(await ev('Boolean(window.__beforeRestore)'))throw Error('persisted pageshow did not reload');await wait(`document.querySelector('#input').value==='preserved draft'`);
  if(await ev(`document.querySelector('#mimi-overview').open`))await pointer(`document.querySelector('#overview-enter')`);await shot('narrow-home');
  await ev(`fetch('/fixture-auth-failure')`);await ev(`document.querySelector('.enterprise-nav').click()`);await wait(`document.body.textContent.includes('企业上下文不可用')`);if(await ev(`document.querySelectorAll('.finance-materials').length`))throw Error('finance data on failed auth');await ev(`document.querySelector('.enterprise-nav').click();fetch('/fixture-auth-failure')`);

 }
 await writeFile(out+'/result.json',JSON.stringify({phase,home,finance,final:await snapshot(),requests:requests.map(x=>({url:x.response.url,type:x.type,encoded:x.response.encodedDataLength})),bodies},null,2));
 await shot('home');console.log('PASS actual App/Core synthetic native finance list/select/answer',phase);
} finally {ws.close();}
