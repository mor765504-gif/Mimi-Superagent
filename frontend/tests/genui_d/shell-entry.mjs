// Actual shell prototype and native UI listeners; test-only bootstrap/native stream.
// This does not substitute for shell/main.js ProductRuntime/provider acceptance.
import {createRuntime} from '../../web/shell/runtime.js';
import {mountPrototype} from '../../web/shell/prototype.js';
import renderer,{getRenderer} from '../../web/features/gu_renderer/feature.js';
import targetRole from '../../web/features/target_role/feature.js';
import actions from '../../web/features/gu_actions/feature.js';
// Shared bootstrap: final workload and interactive fixture use identical real owners.
export const shellFlags=Object.freeze({incremental_rendering:true,local_streaming_interaction:true,motion:true});
export async function mountShellFixture({http,errors=[],observe=()=>{}}){
 const root=document.querySelector('#app');
 const runtime=createRuntime({root,auth:{authenticated:true,principal:'d-isolated',profile:'private',allowed_sessions:['s']},genuiFlags:shellFlags,http,ui:{toast:message=>errors.push(message)}});
 const proto=mountPrototype(runtime.ctx);runtime.attachPrototype(proto);
 runtime.ctx.on('genui:observe',observe);
 await runtime.mount(targetRole,'target_role');
 await runtime.mount(renderer,'gu_renderer');await runtime.mount(actions,'gu_actions');
 return {runtime,proto,store:getRenderer(runtime.ctx)};
}
if(new URL(import.meta.url).searchParams.has('final')){
 await (await import('./final-workload.mjs')).bootFinalWorkload();
}else if(!new URL(import.meta.url).searchParams.has('shared')){
const root=document.querySelector('#app'),observations=[],errors=[];
const flags={incremental_rendering:true,local_streaming_interaction:true,motion:true};
const http=async(url,opt={})=>{
 if(url==='/api/features/target_role/sessions')return {data:[]};
 if(url==='/api/features/target_role/targets')return {seats:[],version:1};const response=await fetch(url,{...opt,headers:{'content-type':'application/json'},body:opt.body?JSON.stringify(opt.body):undefined});const body=await response.json();if(!response.ok)throw Object.assign(Error(body.error),{status:response.status});return body;};
await http('/d/reset',{method:'POST'});
const runtime=createRuntime({root,auth:{authenticated:true,principal:'d-isolated',profile:'private',allowed_sessions:['s']},genuiFlags:flags,http,ui:{toast:message=>errors.push(message)}});
const proto=mountPrototype(runtime.ctx);runtime.attachPrototype(proto);
const history=Array.from({length:200},(_,i)=>({id:'h'+i,session_id:'s',role:'user',me:true,text:'历史消息 '+i,content:'历史消息 '+i,presentation_key:'h'+i}));
const live={id:'live',session_id:'s',role:'assistant',who:'mimi',text:'',presentation_key:'p',local_key:'p',stream_message_id:'wire'};
await runtime.mount(targetRole,'target_role');
 runtime.ctx.emit('groups:session-selected',{view:'mimi',session_id:'s'});
 runtime.ctx.emit('groups:history',{view:'mimi',session_id:'s',data:history.map(m=>({id:m.id,role:'user',content:m.content})).concat({id:'wire',role:'assistant',content:'before'})});
 const actualLive=proto.get('THREADS').mimi.find(m=>m.stream_message_id==='wire'||m.message_id==='wire');
 const presentationKey=actualLive?.presentation_key||'p';
runtime.ctx.on('genui:observe',o=>observations.push(o));
await runtime.mount(renderer,'gu_renderer');await runtime.mount(actions,'gu_actions');
const store=getRenderer(runtime.ctx);let seq=0;
async function feed(name,payload={}){const event={name,payload:{session_id:'s',run_id:'r',message_id:'wire',presentation_key:presentationKey,seq:++seq,...payload}};runtime.ctx.emit('chat:event',event);await http('/d/event',{method:'POST',body:event});}
const source='before\n```mimi-ui\n<Card title="真实 shell 控件"><Slider name="hours" label="时长" min="0" max="100" value="25"/><Choice name="plan" options="轻量|完整"/><Checklist name="steps"><Item>保留草稿</Item></Checklist>';
await feed('assistant.delta',{delta:source});
window.genuiDShell={ready:true,feed,source,store,ctx:runtime.ctx,observations,errors,flags,
 snapshot:()=>({visibility:document.visibilityState,focused:document.hasFocus(),scrollTop:document.querySelector('#scroll').scrollTop,scrollHeight:document.querySelector('#scroll').scrollHeight,view:store.controlView('s',presentationKey,'ui_0'),observations:[...observations],errors:[...errors]})};

}
