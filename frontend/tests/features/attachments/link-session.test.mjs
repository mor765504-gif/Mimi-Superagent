import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/attachments/feature.js';
import {createRuntime} from '../../../../I0/web/shell/runtime.js';

function app(respond) {
 const requests=[],menus=[],toasts=[],state={view:'session-a'};
 const auth={authenticated:true,principal:'fixture-owner',profile:'fixture-profile',allowed_sessions:['session-a','session-b']};
 const runtime=createRuntime({auth,root:{id:'app',querySelectorAll:()=>[],querySelector:()=>null},
  ui:{toast:text=>toasts.push(text)},http:async(path,{body})=>{
   requests.push({path,body});
   return respond?respond(path,body):{status:'ok',session_id:body.session_id,snapshot:{snapshot_id:'si_fixture'},analysis:{proposal_set_hash:'hash-fixture'}};
  }});
 runtime.attachPrototype({get:key=>state[key],set:(key,value)=>state[key]=value,
  call:(name,...args)=>{if(name==='openMenu')menus.push(args[1]);}});
 return {runtime,requests,menus,toasts,auth};
}
const payload={dataset:{session:'session-a',snapshot:'si_fixture',hash:'hash-fixture'}};
for(const operation of ['apply','dismiss']) {
 test(`create in A -> switch B -> ${operation} and retry retain A`,async()=>{
  const {runtime,requests,menus}=app();
  try {
   await runtime.mount(feature,'attachments');
   await runtime.ctx.dispatch('attachment-link',{value:'https://fixture.invalid/source'});
   await runtime.ctx.dispatch('attachments:set-session',{session_id:'session-b'});
   await runtime.ctx.dispatch('attachment-link-'+operation,payload);
   assert.equal(requests.at(-1).body.session_id,'session-a');
   assert.match(menus[0],/data-session="session-a"/);
   await runtime.ctx.dispatch('attachment-link-'+operation,payload);
   assert.deepEqual(requests.at(-1),requests.at(-2));
   assert.equal((await runtime.ctx.dispatch('attachments:prepare-send')).session_id,'session-b');
  } finally {runtime.dispose();}
 });
}

test('in-flight create receipt retains A after switch to B',async()=>{
 let finish;const wait=new Promise(resolve=>finish=resolve);
 const {runtime,menus}=app(async(_,body)=>{await wait;return {status:'ok',session_id:body.session_id,snapshot_id:'si_slow',proposal_set_hash:'hash-slow'};});
 try {
  await runtime.mount(feature,'attachments');
  const creating=runtime.ctx.dispatch('attachment-link',{value:'https://fixture.invalid/source'});
  await runtime.ctx.dispatch('attachments:set-session',{session_id:'session-b'});finish();
  await creating;assert.match(menus[0],/data-session="session-a"/);
 } finally {finish();runtime.dispose();}
});

test('missing session, revoked authorization and unknown receipts cannot report success',async()=>{
 const {runtime,requests,auth,toasts}=app();
 try {
  await runtime.mount(feature,'attachments');
  await assert.rejects(runtime.ctx.dispatch('attachment-link-apply',{dataset:{snapshot:'si_fixture',hash:'hash-fixture'}}),/会话/);
  assert.equal(requests.length,0);
  auth.allowed_sessions=['session-b'];
  await assert.rejects(runtime.ctx.dispatch('attachment-link-dismiss',payload),/会话/);
  assert.equal(requests.length,0);assert.equal(toasts.length,0);
 } finally {runtime.dispose();}
 for(const receipt of [undefined,{status:'ok'},{status:'ok',session_id:'session-b'}]) {
  const {runtime,menus,toasts}=app(()=>receipt);
  try {
   await runtime.mount(feature,'attachments');
   await assert.rejects(runtime.ctx.dispatch('attachment-link',{value:'https://fixture.invalid/source'}),/回执/);
   await assert.rejects(runtime.ctx.dispatch('attachment-link-apply',payload),/回执/);
   assert.deepEqual(menus,[]);assert.deepEqual(toasts,[]);
  } finally {runtime.dispose();}
 }
});

for(const operation of ['apply','dismiss']) {
 test(`unknown ${operation} response preserves explicit retry identity and hash`,async()=>{
  let attempts=0;const {runtime,requests,toasts}=app((_,body)=>{
   if(++attempts===1)throw Error('connection lost after request');
   return {status:'refused',reason:'hash_mismatch',session_id:body.session_id};
  });
  try {
   await runtime.mount(feature,'attachments');
   await runtime.ctx.dispatch('attachments:set-session',{session_id:'session-b'});
   await assert.rejects(runtime.ctx.dispatch('attachment-link-'+operation,payload),/connection lost/);
   assert.equal(toasts.length,0);
   const receipt=await runtime.ctx.dispatch('attachment-link-'+operation,payload);
   assert.equal(receipt.status,'refused');assert.equal(receipt.reason,'hash_mismatch');
   assert.equal(requests[0].body.session_id,'session-a');assert.deepEqual(requests[0],requests[1]);
   assert.match(toasts[0],/hash_mismatch/);
  } finally {runtime.dispose();}
 });
}
