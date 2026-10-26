// Focused mount fixtures; real U13 store, renderer and Core restore consumer.
import test from 'node:test';
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
const root=process.env.UI26_U13_CANDIDATE;
if(!root)throw Error('UI26_U13_CANDIDATE must select the frozen working composition');
const {default:feature,getRenderer,restoreNativeHistory}=await import(pathToFileURL(resolve(root,'web/features/gu_renderer/feature.js')));
const {createBlockStore}=await import(pathToFileURL(resolve(root,'web/shared/genui-state.js')));
import {finish,binding,content} from './identity-fixture.mjs';

function mount(messages,records=[]) {
 const callbacks=new Map(),reads=[],toasts=[];
 const values={THREADS:{mimi:messages},view:'elsewhere',guHTML:()=>'',guSrcHTML:()=>'',renderThread:()=>{}};
 const original={...values};
 const ctx={root:{},http:async url=>{reads.push(url);return {records}},ui:{toast:x=>toasts.push(x)},
  prototype:{get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...args)=>values[k](...args)},
  on:(name,fn)=>{callbacks.set(name,fn);return()=>callbacks.delete(name)},emit:()=>{}};
 const unmount=feature.mount(ctx);
 return {ctx,store:getRenderer(ctx),reads,toasts,values,original,callbacks,unmount};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test('cold bootstrap never promotes native user/who:mimi or absent/non-assistant roles',async()=>{
 for(const role of ['user','system','tool',undefined]) {
  const message={session_id:'native-session',message_id:'native-message',native_identity:'verified',role,who:'mimi',
   content:'Exact human prefix\n\n```mimi-materials\n[]\n```\n'+content,text:'native display'};
  const before=structuredClone(message),m=mount([message]);
  try {
   await tick();
   assert.deepEqual(m.store.all(),[],String(role));
   assert.equal(message.ui?.record,undefined,String(role));
   assert.deepEqual(message,before,'native role, content, identity and display stay untouched');
   assert.deepEqual(m.reads,[],'no assistant Core history query for non-assistant-only session');
   const direct=createBlockStore();restoreNativeHistory(direct,{session_id:message.session_id,messages:[before]});
   assert.deepEqual(direct.all(),[],'bootstrap and native history apply the same role restriction');
  } finally {m.unmount()}
 }
});

test('cold genuine assistant ignores display name and restores valid native GenUI without inventing success',async()=>{
 for(const who of ['human',undefined]) {
  const message={...binding,role:'assistant',who,content,text:'display fallback'};
  const m=mount([message]);
  try {
   await tick();const record=m.store.snapshot('rotated','native-42');
   assert.equal(record.content,content);assert.equal(record.blocks.length,1);
   assert.match(record.blocks[0].html,/input/);assert.equal(record.blocks[0].actions_enabled,false);
   assert.equal(message.role,'assistant');assert.equal(message.content,content);assert.equal(message.ui.record.content,content);
   assert.deepEqual(m.reads,['/api/features/gu_renderer/blocks?session_id=rotated']);
   assert.deepEqual(m.toasts,[]);
  } finally {m.unmount()}
 }
});

test('cold assistant retains canonical Core identity, markup, control revision and actions',async()=>{
 const core=createBlockStore();finish(core);core.bindIdentity(binding);
 core.setControl('rotated','native-42','ui_0','h',4,0);
 const saved=core.snapshot('rotated','native-42');
 const user={session_id:'rotated',message_id:'native-user',role:'user',who:'mimi',content:'untouched user'};
 const message={...binding,role:'assistant',who:'mimi',content};
 const m=mount([user,message],[saved]);
 try {
  await tick();const restored=m.store.snapshot('rotated','native-42');
  assert.equal(m.store.all().length,1);assert.equal(user.ui,undefined);assert.equal(user.role,'user');
  assert.equal(restored.native_identity,'verified');assert.equal(restored.message_id,saved.message_id);
  assert.equal(restored.run_id,saved.run_id);assert.equal(restored.presentation_key,saved.presentation_key);
  assert.deepEqual(restored.blocks,saved.blocks);assert.equal(restored.blocks[0].state.h,4);
  assert.equal(restored.blocks[0].state_revision,1);assert.equal(restored.blocks[0].actions_enabled,true);
  assert.equal(message.content,content);assert.deepEqual(m.toasts,[]);
 } finally {m.unmount()}
 assert.equal(getRenderer(m.ctx),undefined);assert.equal(m.callbacks.size,0);
 for(const key of ['guHTML','guSrcHTML','renderThread'])assert.equal(m.values[key],m.original[key]);
});
