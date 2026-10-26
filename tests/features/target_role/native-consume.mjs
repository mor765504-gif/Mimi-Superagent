import assert from 'node:assert/strict';
import {readFile,writeFile} from 'node:fs/promises';
import {ChatSender} from '../../../web/shared/chat/send.js';
import {ChatSession} from '../../../web/shared/chat/session.js';
import {createFeedbackController} from '../../../../U25/web/features/chat_feedback/feature.js';
const file=process.argv[2], evidence=JSON.parse(await readFile(file,'utf8'));
const {wire,history,run,link}=evidence;
let posts=0, startKey, startObject;
const notifications=[];
const sender=new ChatSender({
 http:async path=>path.includes('/runs/')?run:history,
 fetch:async()=>{posts++;return new Response(wire,{headers:{'Content-Type':'text/event-stream'}});},
 emit:(name,p)=>{
  notifications.push({name,p:structuredClone(p)});
  const state=sender.get('original');
  if(name==='chat:event'&&p.name==='message.started') {
   startObject=state.messages.find(m=>m.role==='assistant');startKey=startObject.presentation_key;
   assert.equal(startObject.message_id,null);assert.equal(startObject.native_identity,'pending');
  }
  if(name==='chat:event'&&p.name==='assistant.completed') {
   assert.equal(p.payload.message_id,link.stream_message_id); // native wire stays intact
   assert.equal(p.payload.native_message_id,String(link.message_id));
   assert.equal(p.payload.native_identity,'verified');
   assert.ok(notifications.some(n=>n.name==='chat:identity'));
   assert.equal(state.messages.find(m=>m.stream_message_id===link.stream_message_id),startObject);
  }
 }});
const state=await sender.send({session_id:'original',text:'same'});
const displayed=state.messages.find(m=>m.stream_message_id===link.stream_message_id);
assert.equal(displayed.message_id,String(link.message_id));assert.equal(displayed.status,'completed');
assert.equal(displayed.presentation_key,startKey);assert.equal(posts,1);
assert.equal(state.messages.filter(m=>m.presentation_key===startKey).length,1);
assert.equal(state.messages.find(m=>m.role==='user'&&m.run_id===run.run_id).message_id,String(run.native_user_message_identity.message_id));
const refreshed=new ChatSender({http:async()=>history});
await refreshed.history('original');
assert.equal(refreshed.get('original').messages.find(m=>m.message_id===String(link.message_id)).status,'completed');
// A truncated successful stream recovers from explicit native history metadata.
const recovery=new ChatSession('original');
for(const event of evidence.events) {
 if(event.name==='assistant.completed'||event.name.startsWith('run.c'))break;
 recovery.apply(event);
}
const key=recovery.messages.find(m=>m.role==='assistant').presentation_key;
recovery.restore(history,run);
assert.equal(recovery.messages.find(m=>m.presentation_key===key).message_id,String(link.message_id));
assert.equal(recovery.drainIdentities()[0].message_id,String(link.message_id));
// Same text/order, wrong session/run/origin never proves identity.
for(const bad of [{session_id:'foreign'},{origin_session_id:'foreign'},{run_id:'foreign'},{stream_message_id:'foreign'}]) {
 const unknown=new ChatSession('original');unknown.apply({name:'assistant.completed',payload:{session_id:link.session_id,run_id:link.run_id,message_id:link.stream_message_id,content:'same'}});
 unknown.apply({name:'run.completed',payload:{session_id:link.session_id,run_id:link.run_id,native_message_identity:{...link,...bad}}});
 assert.equal(unknown.messages[0].message_id,null);assert.equal(unknown.messages[0].native_identity,'pending');
}
// Even a native history with the same text and row order is not a stream link.
const unlinked=new ChatSession('original');
unlinked.apply({name:'assistant.completed',payload:{session_id:link.session_id,run_id:link.run_id,message_id:link.stream_message_id,content:displayed.content}});
const unlinkedKey=unlinked.messages[0].presentation_key;
unlinked.restore({...history,data:history.data.map(({native_message_identity,...row})=>row)});
assert.equal(unlinked.messages.find(m=>m.presentation_key===unlinkedKey).message_id,null);
assert.equal(unlinked.messages.find(m=>m.presentation_key===unlinkedKey).native_identity,'pending');
// Original U25 controller gates unresolved canonical IDs without any verifier changes.
let calls=0;const pendingMessage={id:'stable-ui-key',role:'assistant',session_id:link.session_id,status:'completed',message_id:null,native_identity:'pending'};
const ctx={auth:{authenticated:true,principal:'alice',profile:'default',allowed_sessions:[link.session_id]},root:{querySelectorAll:()=>[]},prototype:{get:n=>n==='view'?'mimi':{mimi:[pendingMessage]}},ui:{toast(){}},http:async()=>{calls++;throw Error('pending must not call');}};
const feedback=createFeedbackController(ctx);await feedback.sync();await feedback.rate({id:pendingMessage.id,value:'up'});assert.equal(calls,0);
if(evidence.next) {
 let turn=0;const turns=[evidence,evidence.next],seen=[];
 const aliasSender=new ChatSender({fetch:async()=>new Response(turns[turn++].wire,{headers:{'Content-Type':'text/event-stream'}}),
  http:async path=>path.includes('/runs/')?turns[turn-1].run:turns[turn-1].history,
  emit:(name,p)=>{if(name==='chat:identity')seen.push(p)}});
 await aliasSender.send({session_id:'original',text:'same'});
 const first=aliasSender.get('original');
 assert.equal(aliasSender.get('rotated'),first);
 await aliasSender.send({session_id:'rotated',text:'same'});
 const next=evidence.next;
 assert.equal(first.messages.find(m=>m.run_id===next.run.run_id&&m.role==='assistant').message_id,String(next.link.message_id));
 assert.equal(seen.at(-1).origin_session_id,'rotated');assert.equal(turn,2);
 assert.equal(first.origin_session_id,'original');
}
await writeFile(file+'.projection.json',JSON.stringify({displayed,notifications,checks:['canonical stream ID','identity before completed event','same object until history merge','stable presentation key','explicit history recovery','rotation/session binding','U25 pending gate','one POST']},null,2));
console.log('PASS native stream -> U01 canonical projection / recovery / pending gate',displayed.message_id);
