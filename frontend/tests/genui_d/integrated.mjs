import {createRuntime} from '../../web/shell/runtime.js';
import renderer,{getRenderer} from '../../web/features/gu_renderer/feature.js';
import actions from '../../web/features/gu_actions/feature.js';
import {extractBlocks,compileBlock} from '../../web/shared/genui/blocks.js';
import {makeScenario} from './workload.mjs?revision=4';
import {createMetrics} from './metrics.mjs?revision=5';
import {measureAnimationFrames} from './active-slices.mjs';
const root=document.querySelector('#root'),thread=document.querySelector('#thread');
let runtime,store,seq,observations=[],historyChanges=0,threadCalls=0,errors=[],longtasks=[];
let appFrame,appWindow,appReports=[],appLoads=0;
window.addEventListener('message',e=>{if(e.source===appFrame?.contentWindow&&e.data?.type==='d-perf-app')appReports.push(e.data);});
document.addEventListener('load',e=>{if(e.target.matches?.('[data-mid="app-live"] iframe'))appLoads++;},true);
const flags={incremental_rendering:true,local_streaming_interaction:true,motion:true};
try{new PerformanceObserver(list=>longtasks.push(...list.getEntries().map(e=>({start:e.startTime,duration:e.duration})))).observe({type:'longtask',buffered:false});}catch{}
const http=async(url,opt={})=>{const response=await fetch(url,{...opt,headers:{'content-type':'application/json'},body:opt.body?JSON.stringify(opt.body):undefined});const data=await response.json();if(!response.ok)throw Object.assign(Error(data.error),{status:response.status});return data;};
let historyObserver,inputEvents=[],stage='idle',wireChars=0,physicalFrames=[];
const physicalTick=timestamp=>{if(physicalFrames.length<100000)physicalFrames.push({timestamp,at:performance.now()});requestAnimationFrame(physicalTick);};requestAnimationFrame(physicalTick);
const active=measureAnimationFrames(window,{context:()=>({observationIndex:observations.length,visibility:document.visibilityState,focused:document.hasFocus()})});
function summarize(){const m=createMetrics();for(const o of observations)m.observe(o);return m.summary();}
function diagnostics(){return {stage,observations:[...observations],inputEvents:[...inputEvents],active:active.snapshot(),metrics:summarize(),historyChanges,threadCalls,errors:[...errors],longtasks:[...longtasks],visibility:document.visibilityState,focused:document.hasFocus()};}
async function setup(scenario){
 runtime?.dispose();historyObserver?.disconnect();await http('/d/reset',{method:'POST'});thread.replaceChildren();
 const appSource='```mimi-ui\n<App><p>Persistent App</p><script>const nonce=crypto.randomUUID();let state=7;const report=()=>parent.postMessage({type:"d-perf-app",nonce,state},"*");addEventListener("message",e=>{if(e.source===parent&&e.data?.type==="d-ping")report()});report();</script></App>\n```';
 for(const [name,payload]of [['assistant.completed',{content:appSource}],['run.completed',{}],['chat:identity',{stream_message_id:'app-wire',message_id:'app-native',native_identity:'verified',role:'assistant'}]])await http('/d/event',{method:'POST',body:{name,payload:{session_id:'s',origin_session_id:'s',run_id:'app-r',message_id:'app-wire',presentation_key:'app-p',...payload}}});
 const rows=scenario.history.map(m=>({...m,session_id:'s',role:'user',presentation_key:m.id}));
 rows[199]={id:'app-live',session_id:'s',role:'assistant',presentation_key:'app-p',message_id:'app-native',stream_message_id:'app-wire',run_id:'app-r',native_identity:'verified',content:appSource};
 for(const m of rows){const article=document.createElement('article');article.dataset.history=m.id;article.dataset.mid=m.id;article.dataset.presentationKey=m.presentation_key;article.textContent=m.content.slice(0,m.content.indexOf('```'));const gu=document.createElement('div');gu.className='gu';for(const b of (m.id==='app-live'?[]:extractBlocks(m.content).blocks)){gu.insertAdjacentHTML('beforeend',compileBlock({...b,status:'complete',state:{__cl:{}},state_revision:0,catalog_version:'mimi-ui/1'}).html);}article.append(gu);thread.append(article);}
 const live={id:'live',presentation_key:'p',local_key:'p',session_id:'s',role:'user'};rows.push(live);
 const article=document.createElement('article');article.id='live';article.dataset.mid='live';article.dataset.presentationKey='p';thread.append(article);
 const values={THREADS:{mimi:rows},view:'mimi',thread,guHTML:()=>'',guSrcHTML:()=>'',guPlainText:()=>'',renderThread:()=>{threadCalls++;}};
 runtime=createRuntime({genuiFlags:flags,root,auth:{authenticated:true,principal:'d-isolated',profile:'private',allowed_sessions:['s']},ui:{toast:x=>errors.push(x)},http});
 runtime.attachPrototype({get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...a)=>values[k](...a)});
 runtime.ctx.on('genui:observe',sample=>observations.push(sample));
 await runtime.mount(renderer,'gu_renderer');await runtime.mount(actions,'gu_actions');store=getRenderer(runtime.ctx);seq=0;
 historyChanges=0;threadCalls=0;errors=[];observations=[];longtasks=[];inputEvents=[];wireChars=0;active.reset();physicalFrames=[];
 historyObserver=new MutationObserver(records=>historyChanges+=records.filter(r=>(r.target.nodeType===1?r.target:r.target.parentElement)?.closest('[data-history]')).length);
 historyObserver.observe(thread,{subtree:true,childList:true,attributes:true,characterData:true});
 article.scrollIntoView({block:'start'});
 await until(()=>thread.querySelector('[data-mid="app-live"] iframe'));
 appFrame=thread.querySelector('[data-mid="app-live"] iframe');appWindow=appFrame.contentWindow;appReports=[];appLoads=0;appFrame.contentWindow.postMessage({type:'d-ping'},'*');await until(()=>appReports.length>0);
 await until(()=>!appFrame.closest('[data-genui-slot]').dataset.guResize);
 await new Promise(r=>setTimeout(r,250));await new Promise(requestAnimationFrame);await new Promise(requestAnimationFrame);historyChanges=0;appLoads=0;return article;
}
async function feed(name,payload={}){
 const event={name,payload:{session_id:'s',run_id:'r',message_id:'wire',presentation_key:'p',seq:++seq,...payload}};
 const at=performance.now(),before=observations.length;
 if(name==='assistant.delta')wireChars+=payload.delta.length;
 if(name==='assistant.completed')wireChars=payload.content.length;
 runtime.ctx.emit('chat:event',event);
 inputEvents.push({name,wire_seq:seq,received_at:at,prefix_utf16:wireChars,observer_event_ids:observations.slice(before).filter(s=>s.phase==='event_received').map(s=>s.event_id),visibility:document.visibilityState,focused:document.hasFocus()});
 await http('/d/event',{method:'POST',body:event});
}
const until=async fn=>{const deadline=performance.now()+5000;while(!fn()){if(performance.now()>deadline)throw Error('bounded wait expired');await new Promise(r=>setTimeout(r,10));}};
function forward(event){const element=event.target.closest('[data-gu-slider],[data-act]');if(!element)return;const act=element.dataset.guSlider!==undefined?'gu:slider':element.dataset.act;if(event.type==='input'&&act!=='gu:slider'||event.type==='click'&&act==='gu:slider')return;runtime.ctx.dispatch(act,{element,dataset:{...element.dataset,act},value:element.matches('input')?Number(element.value):undefined,event}).catch(e=>errors.push(e.message));}
root.addEventListener('input',forward);root.addEventListener('click',forward);
async function run(size,rate){
 stage='setup';const scenario=makeScenario(size,rate);await setup(scenario);stage='deltas';const started=performance.now(),arrivals=[];
 for(const item of scenario.schedule){const wait=started+item.at_ms-performance.now();if(wait>0)await new Promise(r=>setTimeout(r,wait));arrivals.push(performance.now()-started);await feed('assistant.delta',{delta:item.delta});}
 stage='delta-coverage';await until(()=>observations.filter(s=>s.phase==='patch_end').flatMap(s=>s.event_ids).length===scenario.chunks.length);
 stage='final-full';const beforeFinal=observations.length,finalStart=performance.now();await feed('assistant.completed',{content:scenario.finalCorrection});await feed('run.completed');
 const identity={session_id:'s',origin_session_id:'s',run_id:'r',stream_message_id:'wire',message_id:'native',role:'assistant',native_identity:'verified'};
 await http('/d/event',{method:'POST',body:{name:'chat:identity',payload:identity}});runtime.ctx.emit('chat:identity',identity);
 stage='readback-and-DOM';await until(()=>observations.some(s=>s.phase==='readback')&&summarize().coverageComplete);await new Promise(requestAnimationFrame);
 const metric=createMetrics();for(const sample of observations)metric.observe(sample);
 const summary=metric.summary(),patches=observations.filter(s=>s.phase==='patch_end'),frames=new Map();for(const p of patches){const key=p.frame_id+':'+p.presentation_key;frames.set(key,(frames.get(key)||0)+1);}
 appFrame.contentWindow.postMessage({type:'d-ping'},'*');await new Promise(requestAnimationFrame);
 const result={AppContinuity:{sameNode:thread.querySelector('[data-mid="app-live"] iframe')===appFrame,sameWindow:appFrame.contentWindow===appWindow,extraLoads:appLoads,reports:[...appReports],sandbox:appFrame.getAttribute('sandbox')},size,rate,flags,history:thread.querySelectorAll('[data-history]').length,historyDOM:thread.querySelectorAll('[data-history] *').length,historyChanges,threadCalls,arrivals,metrics:summary,patchesPerFrameMax:Math.max(...frames.values()),final:{elapsed:performance.now()-finalStart,observations:observations.slice(beforeFinal)},observations,inputEvents,physicalFrames:[...physicalFrames],active:active.snapshot(),foreground:{visibility:document.visibilityState,focused:document.hasFocus()},longtasks,errors,counts:await http('/d/counts'),dom:thread.querySelectorAll('*').length,controls:thread.querySelectorAll('input,button').length,app:thread.querySelectorAll('iframe').length};
 result.status=result.AppContinuity.sameNode&&result.AppContinuity.sameWindow&&result.AppContinuity.extraLoads===0&&new Set(result.AppContinuity.reports.map(r=>r.nonce)).size===1&&summary.coverageComplete&&summary.eventToDOMp95<=50&&summary.activeJobSumP95!==null&&summary.activeJobSumP95<=8&&historyChanges===0&&threadCalls===0&&result.patchesPerFrameMax<=1?'PASS':'FAIL';
 document.querySelector('#status').textContent=`${size}/${rate} ${result.status}`;return result;
}
window.genuiDIntegrated={ready:true,run,setup,diagnostics,store:()=>store,ctx:()=>runtime.ctx,feed,observations:()=>observations,counts:()=>http('/d/counts'),flags};document.querySelector('#status').textContent='ready';
