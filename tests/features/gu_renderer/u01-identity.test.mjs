// Real U01 parser/sender/session normalization -> real U13 store/history adapter.
// Native SSE/history responses here are frozen test inputs, not a live Hermes run.
import test from 'node:test';
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import {restoreNativeHistory} from '../../../web/features/gu_renderer/feature.js';
import {content} from './identity-fixture.mjs';
const root=process.env.UI26_U01_ROOT;
if(!root)throw Error('UI26_U01_ROOT must select the real U01 producer');
const {ChatSender}=await import(pathToFileURL(resolve(root,'web/shared/chat/send.js')).href);
const {createActionController}=await import('../../../web/features/gu_actions/actions.js');
const link={origin_session_id:'origin',session_id:'rotated',run_id:'run',stream_message_id:'wire',message_id:'native-42',native_identity:'verified',role:'assistant'};

for(const canonical of ['native-42',42])for(const recoveryOnly of [false,true])test(`U01 normal successful stream + restore resolves canonical ID (${canonical}, recoveryOnly=${recoveryOnly})`,async()=>{
 const proof={...link,message_id:canonical};const canonicalID=String(canonical);
 const store=createBlockStore(),published=[],posts=[],reads=[];
 const frames=[['run.started',{session_id:'origin'}],['message.started',{}],['assistant.delta',{delta:content.slice(0,70)}],
  ['assistant.completed',{content,...(!recoveryOnly?{native_message_identity:proof}:{})}],['run.completed',{}]];
 const wire=frames.map(([name,p],i)=>`event: ${name}\ndata: ${JSON.stringify({session_id:'rotated',message_id:'wire',run_id:'run',seq:i,...p})}\n\n`).join('');
 const sender=new ChatSender({
  fetch:async(path,options)=>{posts.push({path,options});return new Response(wire,{headers:{'Content-Type':'text/event-stream'}})},
  http:async path=>{reads.push(path);return path.endsWith('/messages')?
   {session_id:'rotated',data:[{id:canonical,session_id:'rotated',role:'assistant',content,native_message_identity:proof}]}:
   {session_id:'rotated',run_id:'run',status:'completed',native_message_identity:proof}},
  emit:(name,p)=>{
   published.push({name,p});
   if(name==='chat:event')store.consume(p);
   if(name==='chat:identity')store.bindIdentity(p);
   if(name==='chat:history')restoreNativeHistory(store,p);
  },
 });
 const session=await sender.send({session_id:'origin',text:'fixture prompt'});
 assert.equal(posts.length,1);assert.equal(reads.length,2);assert.equal(session.messages.length,1);
 const normalized=session.messages[0],record=store.snapshot('rotated',canonicalID);
 assert.equal(normalized.stream_message_id,'wire');assert.equal(String(normalized.message_id),canonicalID);
 assert.equal(normalized.native_identity,'verified');assert.equal(normalized.presentation_key,'run:wire');
 assert.equal(record.message_id,canonicalID);assert.equal(record.blocks[0].actions_enabled,true);assert.equal(store.all().length,1);
 const before=structuredClone(record);
 store.setControl('rotated',canonicalID,'ui_0','h',4,0);
 const saved=store.snapshot('rotated',canonicalID);
 const controller=createActionController({getBlock:(sid,mid)=>store.snapshot(sid,mid)?.blocks[0],authorize:()=>true,
  submit:async e=>e,lookup:()=>assert.fail('lookup'),writeText:()=>assert.fail('copy')});
 const action=await controller.click({dataset:{sessionId:'rotated',messageId:canonicalID,blockId:'ui_0',stateRevision:'1',k:Object.keys(saved.blocks[0].actions)[0]}});
 assert.equal(action.message_id,canonicalID);assert.equal(action.state_revision,1);
 await sender.history('origin');
 assert.deepEqual(store.snapshot('rotated',canonicalID),saved);
 const refreshed=createBlockStore();restoreNativeHistory(refreshed,{session_id:session.session_id,messages:session.messages});
 assert.equal(refreshed.snapshot('rotated',canonicalID).blocks[0].actions_enabled,false,'raw native history alone has no Core terminal proof');
 refreshed.restore(saved,{provenance:'core'});
 assert.equal(refreshed.snapshot('rotated',canonicalID).blocks[0].actions_enabled,true);
 assert.equal(refreshed.snapshot('rotated',canonicalID).blocks[0].state_revision,1);
 assert.equal(before.blocks[0].raw_markup,saved.blocks[0].raw_markup);
 const events=published.filter(x=>x.name==='chat:event');
 assert.ok(events.every(x=>x.p.payload.message_id==='wire'),'native wire IDs stay unchanged');
 assert.equal(published.filter(x=>x.name==='chat:identity').length,1);
});

test('C0 compatibility probe: current U14 mount needs string-normalized U01 IDs',async()=>{
 const {default:actionsFeature}=await import('../../../web/features/gu_actions/feature.js');
 for(const native of ['42',42]) {
  const sender=new ChatSender({http:async()=>({})}),session=sender.get('origin');
  session.restore({session_id:'rotated',data:[{id:native,session_id:'rotated',role:'assistant',content}]});
  const store=createBlockStore();store.restore({session_id:'rotated',message_id:native,native_identity:'verified',run_id:'run',
   content,blocks:[],terminal:'completed',final_received:true,failure:null},{provenance:'core'});
  const record=store.all()[0],m={...session.messages[0],ui:{record,blocks:record.blocks}};
  let writes=0;
  const values={THREADS:{mimi:[m]},view:'mimi',guPlainText:()=>'',guSrcHTML:()=>''};
  const ctx={root:{querySelectorAll:()=>[]},auth:{authenticated:true,principal:'owner',allowed_sessions:['rotated']},
   prototype:{get:k=>values[k],set:(k,v)=>values[k]=v},on:()=>()=>{},emit:()=>{},ui:{toast:()=>{}},
   http:async(_path,{body})=>{writes++;return {...body,status:'accepted'}}};
  const unmount=actionsFeature.mount(ctx);
  const dataset={sessionId:'rotated',messageId:'42',blockId:'ui_0',stateRevision:'0',k:Object.keys(record.blocks[0].actions)[0]};
  let outcome;
  try {outcome=await actionsFeature.actions['gu-btn']({dataset},ctx)}catch(error){outcome={error:error.message}}
  unmount();
  console.log(JSON.stringify({compatibility_probe:'U01 normalized -> U14 actual mount',native_id_type:typeof native,normalized_id_type:typeof m.message_id,outcome,writes}));
  if(typeof m.message_id==='string'){assert.equal(outcome.message_id,'42');assert.equal(writes,1)}
  else {assert.match(outcome.error,/尚未成功完成/);assert.equal(writes,0)}
 }
});

test('real U01 unproven completion remains explicit pending without speculative matching',async()=>{
 const store=createBlockStore();let posts=0;
 const sender=new ChatSender({fetch:async()=>{posts++;return new Response(
  ['assistant.completed','run.completed'].map((name,seq)=>`event: ${name}\ndata: ${JSON.stringify({session_id:'rotated',run_id:'run',message_id:'wire',content,seq})}\n\n`).join(''),
  {headers:{'Content-Type':'text/event-stream'}})},http:async path=>path.endsWith('/messages')?{session_id:'rotated',data:[]}:{run_id:'run',status:'completed'},
  emit:(name,p)=>{if(name==='chat:event')store.consume(p);if(name==='chat:history')restoreNativeHistory(store,p);if(name==='chat:identity')store.bindIdentity(p)}});
 const session=await sender.send({session_id:'origin',text:'fixture'});
 assert.equal(posts,1);assert.equal(session.messages[0].message_id,null);assert.equal(session.messages[0].native_identity,'pending');
 assert.equal(store.snapshot('rotated','wire').blocks[0].actions_enabled,false);
});
