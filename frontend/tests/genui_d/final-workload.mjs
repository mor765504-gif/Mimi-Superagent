import {mountShellFixture,shellFlags} from './shell-entry.mjs?shared';
import {ChatSender} from '../../web/shared/chat/send.js';
import {ChatSession} from '../../web/shared/chat/session.js';
import {makeScenario} from './workload.mjs';
import {measureAnimationFrames} from './active-slices.mjs';
import {collectFinal,requiredCases} from './final-collector.mjs';
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const until=async fn=>{const end=performance.now()+15000;while(!fn()){if(performance.now()>end)throw Error('bounded final workload wait expired');await delay(10);}};
const appSource='```mimi-ui\n<App><p>Persistent App</p><script>const nonce=crypto.randomUUID();let state=7;const report=()=>parent.postMessage({type:"d-final-app",nonce,state},"*");addEventListener("message",e=>{if(e.source===parent&&e.data?.type==="d-ping")report()});report();</script></App>\n```';
export async function bootFinalWorkload(){
 let mounted,scenario,history,finalHistory,observations=[],inputs=[],errors=[],current,stage='ready',measuring=false,observer,historyChanges=0,fullThreadMutations=0,projectionCount=0,appLoads=0;
 let u01Samples=[];
 let appFrame,appWindow,appReports=[],physicalFrames=[],stopped=false;
 // Observe real synchronous U01 work without substituting its Session or emitter.
 const originalApply=ChatSession.prototype.apply,originalGet=ChatSender.prototype.get;
 const wrappedSenders=new WeakSet();
 ChatSession.prototype.apply=function(event){const at=performance.now();try{return originalApply.call(this,event);}finally{if(measuring)u01Samples.push({wire_seq:event.payload?.seq,phase:'session_apply',duration_ms:performance.now()-at});}};
 ChatSender.prototype.get=function(...args){
  if(!wrappedSenders.has(this)){
   wrappedSenders.add(this);const emit=this.emit;
   this.emit=function(name,event){const at=performance.now();try{return emit(name,event);}finally{if(measuring&&name==='chat:event')u01Samples.push({wire_seq:event.payload?.seq,phase:'u01_emit_and_projection',duration_ms:performance.now()-at});}};
  }
  return originalGet.apply(this,args);
 };
 const nativeFetch=window.fetch.bind(window);
 const active=measureAnimationFrames(window,{context:()=>({observationIndex:observations.length,stage,visibility:document.visibilityState,focused:document.hasFocus()})});
 function tick(timestamp){if(measuring)physicalFrames.push({timestamp,at:performance.now(),visibility:document.visibilityState,focused:document.hasFocus()});if(!stopped)requestAnimationFrame(tick);}requestAnimationFrame(tick);
 const http=async(url,opt={})=>{
  if(url==='/api/features/target_role/sessions')return {data:[]};
  if(url==='/api/features/target_role/targets')return {seats:[],version:1};
  if(url==='/api/features/target_role/sessions/s/messages')return {session_id:'s',data:finalHistory||history};
  if(url==='/api/features/target_role/sessions/s/runs/r')return {run_id:'r',status:'completed',native_message_identity:identity()};
  const u=new URL(url,location.href);if(u.origin!==location.origin)throw Error('fixture external HTTP forbidden');
  const r=await nativeFetch(u,{...opt,headers:{'content-type':'application/json'},body:opt.body?JSON.stringify(opt.body):undefined});
  const data=await r.json();if(!r.ok)throw Object.assign(Error(data.error),{status:r.status});return data;
 };
 function identity(){return {session_id:'s',origin_session_id:'s',run_id:'r',stream_message_id:'wire',message_id:'native',role:'assistant',native_identity:'verified'};}
 let seq=0;
 async function deliver(controller,name,payload,measured=false,planned_at=null){
  // Do this first, before serialization, Core observation, SSE parsing and U01.
  const arrival_at=performance.now();
  const event={name,payload:{session_id:'s',run_id:'r',message_id:'wire',seq:++seq,...payload}};
  if(measured)inputs.push({name,wire_seq:seq,arrival_at,planned_at,lateness_ms:planned_at===null?null:arrival_at-planned_at,prefix_utf16:name==='assistant.delta'?(inputs.at(-1)?.prefix_utf16||0)+payload.delta.length:scenario.finalCorrection.length,event_ids:[],visibility:document.visibilityState,focused:document.hasFocus()});
  await http('/d/event',{method:'POST',body:event});
  controller.enqueue(new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(event.payload)}\n\n`));
 }
 window.fetch=async(url,options)=>{
  if(String(url)==='/api/features/target_role/sessions/s/chat/stream'){
   return new Response(new ReadableStream({start(controller){
    void (async()=>{
     try{
      await deliver(controller,'run.started',{});
      // Run admission is setup; all 102 measured events then enter actual U01.
      const start=performance.now();
      for(const item of scenario.schedule){const wait=start+item.at_ms-performance.now();if(wait>0)await delay(wait);await deliver(controller,'assistant.delta',{delta:item.delta},true,start+item.at_ms);}
      // Wait for delta coverage before final authoritative replacement; no event is discarded.
      await until(()=>observations.filter(o=>o.phase==='patch_end').flatMap(o=>o.event_ids||[]).length===100);
      await deliver(controller,'assistant.completed',{content:scenario.finalCorrection},true);
      finalHistory=history.concat({id:'native',session_id:'s',role:'assistant',content:scenario.finalCorrection,native_message_identity:identity()});
      await deliver(controller,'run.completed',{native_message_identity:identity()},true);
      controller.close();
     }catch(e){errors.push(String(e));controller.error(e);}
    })();
   }}),{headers:{'content-type':'text/event-stream'}});
  }
  const u=new URL(url,location.href);if(u.origin!==location.origin)throw Error('fixture external fetch forbidden');return nativeFetch(url,options);
 };
 window.addEventListener('message',e=>{if(e.source===appFrame?.contentWindow&&e.data?.type==='d-final-app')appReports.push(e.data);});
 document.addEventListener('load',e=>{if(measuring&&e.target===appFrame)appLoads++;},true);
 const observe=o=>{
  observations.push(o);
  if(o.phase==='event_received'){
   const i=inputs.find(i=>i.wire_seq===current?.payload?.seq);
   if(i){i.event_ids.push(o.event_id);i.presentation_key=o.presentation_key;i.renderer_received_at=o.at;}
  }
 };
 async function setup(size,rate){
  stage='setup';measuring=false;observer?.disconnect();mounted?.runtime.dispose();mounted?.proto.dispose();
  // Restore the original shell DOM for each case. Only setup performs this mutation.
  if(!originalHTML)originalHTML=document.querySelector('#app').innerHTML;
  else document.querySelector('#app').innerHTML=originalHTML;
  await http('/d/reset',{method:'POST'});scenario=makeScenario(size,rate);finalHistory=null;seq=0;
  history=scenario.history.map(m=>({id:m.id,session_id:'s',role:'user',content:m.content}));
  history[199]={id:'app-native',session_id:'s',role:'assistant',content:appSource,native_message_identity:{session_id:'s',origin_session_id:'s',run_id:'app-r',stream_message_id:'app-wire',message_id:'app-native',role:'assistant',native_identity:'verified',run_status:'completed'}};
  for(const [name,payload]of [['assistant.completed',{content:appSource}],['run.completed',{}],['chat:identity',{stream_message_id:'app-wire',message_id:'app-native',native_identity:'verified',role:'assistant'}]])await http('/d/event',{method:'POST',body:{name,payload:{session_id:'s',origin_session_id:'s',run_id:'app-r',message_id:'app-wire',...payload}}});
  mounted=await mountShellFixture({http,errors,observe});
  const {runtime,proto}=mounted;
  // Register BEFORE U13's consumer by wrapping emit without changing arguments or ordering.
  const emit=runtime.ctx.emit;
  runtime.ctx.emit=(name,payload)=>{if(name==='chat:event')current=payload;try{return emit(name,payload);}finally{if(name==='chat:event')current=null;}};
  runtime.ctx.on('chat:projection',()=>{projectionCount++;});
  runtime.ctx.emit('groups:session-selected',{view:'mimi',session_id:'s'});
  runtime.ctx.emit('groups:history',{view:'mimi',session_id:'s',data:history});
  const thread=runtime.ctx.slots.thread;
  await until(()=>thread.querySelector('iframe'));
  appFrame=thread.querySelector('iframe');appWindow=appFrame.contentWindow;appReports=[];
  appFrame.contentWindow.postMessage({type:'d-ping'},'*');await until(()=>appReports.length>0);
  await delay(300);await new Promise(requestAnimationFrame);await new Promise(requestAnimationFrame);
  const historicalNodes=[...thread.querySelectorAll('[data-message-row-key]')];
  if(historicalNodes.length!==200)throw Error('actual history topology must contain 200 rows');
  observer=new MutationObserver(records=>{
   for(const r of records){if(historicalNodes.some(n=>n===r.target||n.contains(r.target)))historyChanges++;
    if(r.target===thread&&r.type==='childList'&&[...r.removedNodes].some(n=>historicalNodes.includes(n)))fullThreadMutations++;
   }
  });observer.observe(thread,{subtree:true,childList:true,attributes:true,characterData:true});
  // Count full shell renders as well as destructive topology changes, preserving owner functions.
  for(const port of ['renderThread','original:renderThread']){
   const fn=proto.get(port);if(port==='renderThread')proto.set(port,(...a)=>{if(measuring)fullThreadMutations++;return fn(...a);});
  }
  observations=[];inputs=[];u01Samples=[];errors.length=0;physicalFrames=[];projectionCount=0;historyChanges=0;fullThreadMutations=0;appLoads=0;active.reset();
  return historicalNodes;
 }
 let originalHTML;
 function diagnostics(){return {stage,observations,inputs,u01Samples,active:active.snapshot(),errors,historyChanges,fullThreadMutations,projectionCount,physicalFrames};}
 async function run(size,rate){
  if(!requiredCases.some(c=>c[0]===size&&c[1]===rate))throw Error('required fixed case only');
  const historicalNodes=await setup(size,rate);stage='stream';measuring=true;
  await mounted.runtime.ctx.dispatch('chat:send',{value:'fixed workload synthetic model request'});
  stage='coverage';await until(()=>observations.some(o=>o.phase==='readback')&&observations.filter(o=>o.phase==='patch_end').flatMap(o=>o.event_ids||[]).length===102);
  await delay(300);await new Promise(requestAnimationFrame);
  appFrame.contentWindow.postMessage({type:'d-ping'},'*');await until(()=>appReports.length>=2);
  await new Promise(requestAnimationFrame);observer.takeRecords().forEach(()=>historyChanges++);measuring=false;stage='done';
  const thread=mounted.runtime.ctx.slots.thread,collection=collectFinal({observations,inputs,u01Samples,active:active.snapshot()});
  const AppContinuity={sameNode:thread.querySelector('iframe')===appFrame,sameWindow:appFrame.contentWindow===appWindow,extraLoads:appLoads,reports:appReports,sameNonce:new Set(appReports.map(r=>r.nonce)).size===1,statePreserved:appReports.every(r=>r.state===7)};
  const historyIntact=historicalNodes.every(n=>n.isConnected)&&historyChanges===0;
  const counts=await http('/d/counts');
  const foreground={visibility:document.visibilityState,focused:document.hasFocus(),allArrivalsForeground:inputs.every(i=>i.visibility==='visible'&&i.focused),allFramesForeground:physicalFrames.length>0&&physicalFrames.every(f=>f.visibility==='visible'&&f.focused)};
  const checks={collection:collection.passed,historyIntact,noFullThreadMutations:fullThreadMutations===0,AppContinuity:AppContinuity.sameNode&&AppContinuity.sameWindow&&!appLoads&&AppContinuity.sameNonce&&AppContinuity.statePreserved,actualProjection:projectionCount>0,actualCReadback:counts.GET>0,noExternalTurns:counts.turn===0,allFlags:Object.values(shellFlags).every(Boolean),foreground:foreground.allArrivalsForeground&&foreground.allFramesForeground&&foreground.visibility==='visible'&&foreground.focused,noErrors:errors.length===0};
  return {status:Object.values(checks).every(Boolean)?'PASS':'FAIL',size,rate,checks,flags:shellFlags,history:200,AppContinuity,foreground,counts,collection,...diagnostics(),scope:'actual original index/prototype + U01 ChatSender/ChatSession/SSE/projection + U13 + shell threadScroll + A/Core/validator/C; synthetic native SSE, history, identity, model; provider NOT_RUN'};
 }
 window.genuiDFinal={ready:true,run,diagnostics,requiredCases,source:()=>http('/d/source'),dispose(){stopped=true;measuring=false;observer?.disconnect();mounted?.runtime.dispose();mounted?.proto.dispose();active.restore();window.fetch=nativeFetch;ChatSession.prototype.apply=originalApply;ChatSender.prototype.get=originalGet;}};
}
