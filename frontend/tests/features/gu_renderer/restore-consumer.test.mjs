import test from 'node:test';
import assert from 'node:assert/strict';
import feature,{getRenderer} from '../../../web/features/gu_renderer/feature.js';
import {finish,binding} from './identity-fixture.mjs';
import actionsFeature from '../../../web/features/gu_actions/feature.js';

function mounted(http) {
 const callbacks=new Map(),toasts=[];
 const values={THREADS:{mimi:[]},view:'elsewhere',guHTML:()=>'',guSrcHTML:()=>'',guPlainText:()=>'',renderThread:()=>{}};
 const ctx={root:{querySelectorAll:()=>[]},http,auth:{authenticated:true,principal:'test',allowed_sessions:['rotated']},ui:{toast:m=>toasts.push(m)},
  prototype:{get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...args)=>values[k](...args)},
  on:(n,f)=>{callbacks.set(n,f);return()=>callbacks.delete(n)},emit:(n,r)=>callbacks.get(n)?.(r)};
 const unmount=feature.mount(ctx),store=getRenderer(ctx);
 values.THREADS.mimi.push({session_id:'rotated',message_id:'native-42',stream_message_id:'wire'});
 finish(store);store.bindIdentity(binding);
 // Synthetic trusted Core projection for queue tests, separate from browser completion.
 store.restore(store.snapshot(binding.session_id,binding.message_id),{provenance:'core'});
 return {ctx,store,toasts,unmount,restore:r=>callbacks.get('genui:restore')(r)};
}
function revision(store,n,value) {
 const r=store.snapshot('rotated','native-42');
 r.blocks[0].state_revision=n;r.blocks[0].state.h=value;return r;
}

test('mounted restore event re-reads canonical Core state instead of trusting event flags or content',async()=>{
 let canonical,calls=[];
 const m=mounted(async url=>{calls.push(url);return {record:canonical}});
 const before=m.store.snapshot('rotated','native-42');canonical=revision(m.store,1,4);
 await m.restore({...canonical,content:'browser forged content',native_identity:'pending',terminal:'failed'});
 const after=m.store.snapshot('rotated','native-42');
 assert.deepEqual(calls,['/api/features/gu_renderer/blocks?session_id=rotated&message_id=native-42']);
 assert.equal(after.native_identity,'verified');assert.equal(after.message_id,'native-42');
 assert.equal(after.session_id,before.session_id);assert.equal(after.run_id,before.run_id);
 assert.equal(after.presentation_key,before.presentation_key);assert.equal(after.content,before.content);
 assert.equal(after.blocks[0].state_revision,1);assert.equal(after.blocks[0].state.h,4);
 assert.equal(after.blocks[0].actions_enabled,true);assert.equal(m.toasts.length,0);m.unmount();
});

test('unsolicited unknown identity cannot seed a record, failed read and mismatched Core identity cannot mutate it',async()=>{
 for(const result of ['reject','missing','session','message','run']) {
  let calls=0,canonical;
  const m=mounted(async()=>{calls++;if(result==='reject')throw Error('denied');return {record:canonical}});
  const before=m.store.snapshot('rotated','native-42');canonical=structuredClone(before);
  if(result==='missing')canonical=null;
  if(result==='session')canonical.session_id='elsewhere';
  if(result==='message')canonical.message_id='different';
  if(result==='run')canonical.run_id='another-run';
  await m.restore({...before,message_id:'unknown'});assert.equal(calls,0);
  await m.restore(before);assert.equal(calls,1);
  assert.deepEqual(m.store.snapshot('rotated','native-42'),before,result);
  assert.equal(m.toasts.length,2,result);m.unmount();
 }
});

test('awaitable U13 dispatch settles only after canonical readback and propagates errors to the producer queue',async()=>{
 let resolve,settled=false;
 const m=mounted(()=>new Promise(r=>resolve=r)),saved=revision(m.store,1,4);
 const p=feature.actions['genui:restore'](saved,m.ctx).then(()=>settled=true);
 await Promise.resolve();assert.equal(settled,false);
 resolve({record:saved});await p;assert.equal(settled,true);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,1);
 const failed=feature.actions['genui:restore'](saved,m.ctx);resolve({record:null});
 await assert.rejects(failed,/identity mismatch/);
 m.unmount();assert.throws(()=>feature.actions['genui:restore'](saved,m.ctx),/not mounted/);
});

test('U14 control queue waits for dispatched canonical readback before the next write',async()=>{
 let saved;
 const putBodies=[],reads=[],dispatches=[];
 const m=mounted(async(url,options)=>{
  if(options?.method==='PUT'){
   putBodies.push(options.body);
   assert.equal(url,'/api/features/gu_renderer/state');
   assert.equal(options.body.expected_version,putBodies.length-1);
   saved=revision(m.store,putBodies.length,options.body.value);
   return {record:saved};
  }
  assert.equal(url,'/api/features/gu_renderer/blocks?session_id=rotated&message_id=native-42');
  return new Promise(resolve=>reads.push(()=>resolve({record:saved})));
 });
 // Runtime dispatch invokes the registered action and returns its settlement.
 m.ctx.dispatch=(name,payload)=>{
  dispatches.push({name,payload});
  assert.equal(name,'genui:restore');
  return feature.actions[name](payload,m.ctx);
 };
 const unmount=actionsFeature.mount(m.ctx);
 const payload={dataset:{sessionId:'rotated',messageId:'native-42',blockId:'ui_0',name:'h',act:'gu:slider',stateRevision:'0'},value:4};
 const first=actionsFeature.actions['gu:slider'](payload,m.ctx);
 const second=actionsFeature.actions['gu:slider']({...payload,value:5},m.ctx);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(putBodies.length,1);assert.equal(reads.length,1);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,0);
 reads[0]();await first;await new Promise(resolve=>setImmediate(resolve));
 assert.equal(putBodies.length,2);assert.equal(reads.length,2);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,1);
 reads[1]();await second;
 assert.deepEqual(putBodies.map(p=>p.expected_version),[0,1]);
 assert.deepEqual(putBodies.map(p=>p.value),[4,5]);
 for(const body of putBodies)assert.deepEqual({...body,value:0,expected_version:0},
  {session_id:'rotated',message_id:'native-42',block_id:'ui_0',name:'h',value:0,expected_version:0});
 assert.deepEqual(dispatches.map(d=>d.payload),[{session_id:'rotated',message_id:'native-42'},{session_id:'rotated',message_id:'native-42'}]);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,2);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state.h,5);
 unmount();m.unmount();
});

test('late read preserves newer revision and ignores read completion after unmount',async()=>{
 const waiting=[];const m=mounted(()=>new Promise(resolve=>waiting.push(resolve)));
 const old=revision(m.store,1,3),newer=revision(m.store,2,5);
 const a=m.restore(old),b=m.restore(newer);
 waiting[1]({record:newer});await b;waiting[0]({record:old});await a;
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,2);
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state.h,5);
 const c=m.restore(newer);m.unmount();waiting[2]({record:revision(m.store,3,6)});await c;
 assert.equal(m.store.snapshot('rotated','native-42').blocks[0].state_revision,2);
});

test('Core failed, invalid and unverified outputs remain inert after event readback',async()=>{
 for(const kind of ['failed','invalid','pending']) {
  let canonical;const m=mounted(async()=>({record:canonical}));canonical=revision(m.store,1,4);
  if(kind==='failed')canonical.failure='failed';
  if(kind==='invalid')canonical.content='```mimi-ui\n<Card><Button turn="x" copy="y">bad</Button></Card>\n```';
  if(kind==='pending')canonical.native_identity='pending';
  await m.restore(canonical);
  const after=m.store.snapshot('rotated','native-42');assert.equal(after.blocks[0].actions_enabled,false,kind);
  assert.doesNotMatch(after.blocks[0].html,/<iframe/,kind);m.unmount();
 }
});
