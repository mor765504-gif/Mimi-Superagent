import {createRuntime} from '/web/shell/runtime.js';
import {mountPrototype} from '/web/shell/prototype.js';
import producer from '/web/features/target_role/feature.js';
import {createASRController} from '/web/features/asr/feature.js';
const result=document.createElement('pre');result.id='result';document.body.append(result);
const saved=JSON.parse(sessionStorage.getItem('u01-a4-checkpoint')||'null');
const checks=saved?.checks||[],check=(value,name)=>{checks.push({name,status:value?'PASS':'FAIL'});if(!value)throw Error(name)};
let sends=0;const originalFetch=globalThis.fetch;
globalThis.fetch=(path,opts)=>{if(String(path).includes('/chat')){sends++;throw Error('draft actions must never send')};return originalFetch(path,opts)};
try {
 const http=async(path)=>{
  if(path.endsWith('/sessions'))return {data:[{id:'s1'},{id:'s2'}]};
  if(path.endsWith('/targets'))return {version:'fixed',seats:[]};
  if(path.includes('/messages'))return {session_id:path.includes('/s2/')?'s2':'s1',data:[]};
  throw Error('Unexpected HTTP '+path);
 };
 const runtime=createRuntime({root:document.querySelector('#app'),http,auth:{authenticated:true,principal:'alice',profile:'default',allowed_sessions:['s1','s2']},fixture:false,ui:{toast(){},refresh(){}}});
 runtime.attachPrototype(mountPrototype(runtime.ctx));
 const ctx=runtime.ctx,sessionEvents=[];ctx.on('chat:session',p=>sessionEvents.push(p));
 await runtime.mount(producer,'target_role');
 const edit=value=>{ctx.slots.input.value=value;ctx.slots.input.dispatchEvent(new Event('input',{bubbles:true}));};
 const capture=()=>ctx.dispatch('chat:draft-capture',{});
 const requests=[];const dispatch=ctx.dispatch;
 const consumerCtx={...ctx,dispatch:async(name,p)=>{if(name==='chat:draft-insert')requests.push(structuredClone(p));return dispatch(name,p)}};
 function consumer(row) {return createASRController(consumerCtx,{capture:{cancel:async()=>{}},client:{list:async()=>({jobs:[row]}),resume:async()=>structuredClone(row)},pollInterval:0,storage:{getItem:()=>null,setItem(){},removeItem(){}}});}
 if(!saved){
  edit('seed');const before=await capture();
  check(before.session_id==='s1'&&typeof before.draft_id==='string'&&Number.isInteger(before.revision),'capture uses real bound session and durable identity');
  const row={session_id:'s1',request_key:'asr-request',upload_request_key:'asr-request',draft_id:before.draft_id,draft_revision:before.revision,
    attempt_id:'original-native-asr-attempt',job_ref:'original-native-asr-attempt',state:'completed',capability_result:{status:'ok',data:{transcript_raw:'recognised phrase'}}};
  edit('edited');const api=consumer(row);await api.restore('s1');
  check(ctx.slots.input.value==='edited','actual U10 automatic insertion refuses edited draft');
  await ctx.dispatch('chat:open',{session_id:'s2'});await api.insert('asr-request');
  check(ctx.slots.input.value===''&&(await capture()).session_id==='s2','U10 explicit insertion refuses another active session');
  await ctx.dispatch('chat:open',{session_id:'s1'});await api.insert('asr-request');
  check(ctx.slots.input.value==='edited\nrecognised phrase','actual U10 explicit recapture inserts into original draft');
  check(requests.every(p=>p.request_key==='original-native-asr-attempt'),'U10 original attempt key is preserved');
  const after=await capture();
  check(after.draft_id===before.draft_id&&after.revision>before.revision,'identity stable through edit, session switch and insertion');
  check(sessionEvents.every(p=>['s1','s2'].includes(p.session_id))&&sessionEvents.some(p=>p.session_id==='s2'),'chat:session publishes genuine selected session');
  check(sends===0,'draft capture/insertion never sends');
  sessionStorage.setItem('u01-a4-checkpoint',JSON.stringify({checks,row,after}));
  api.dispose();location.reload();
 } else {
  const restored=await capture();check(JSON.stringify(restored)===JSON.stringify(saved.after),'real page refresh preserves draft identity and revision');
  check(ctx.slots.input.value==='edited\nrecognised phrase','real page refresh restores draft text');
  const api=consumer(saved.row);await api.restore('s1');await api.insert('asr-request');
  check(ctx.slots.input.value==='edited\nrecognised phrase','actual U10 resume and explicit recapture after refresh cannot duplicate original attempt');
  check((await capture()).revision===saved.after.revision,'duplicate after refresh does not bump revision');
  const attempts=await Promise.all([ctx.dispatch('chat:draft-insert',{session_id:'s1',draft_id:restored.draft_id,expected_revision:restored.revision,text:'once',request_key:'new-attempt',explicit:false}),ctx.dispatch('chat:draft-insert',{session_id:'s1',draft_id:restored.draft_id,expected_revision:restored.revision,text:'twice',request_key:'another-attempt',explicit:false})]);
  check(attempts.filter(r=>r.inserted).length===1,'concurrent insertion compares and commits revision atomically');
  check(sends===0,'U10 restore/dedup and concurrent draft inserts send no chat');
  api.dispose();result.dataset.status='PASS';result.textContent=JSON.stringify({evidence_level:'real Chrome sessionStorage refresh, actual I0 shell/U01 producer/U10 consumer; native session list/history and ASR result fixtures, no microphone/provider/send',checks},null,2);
 }
}catch(error){result.dataset.status='FAIL';result.textContent=JSON.stringify({checks,error:error.stack},null,2)}
