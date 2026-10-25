import test from 'node:test';
import assert from 'node:assert/strict';
import {createAttachmentController} from '../../../web/features/attachments/feature.js';
import {materialEnvelope,createMaterialsClient} from '../../../web/shared/materials/client.js';
import {signedPreview} from '../../../web/shared/materials/links.js';

const REF={source_ref:{surface:'ui26-attachments',session_id:'s-a',request_key:'fixture'},revision:'fixture',sha256:'a'.repeat(64),
 mime:'application/pdf',original_name:'test.pdf',blob_ref:'blob:fixture/original',fetched_at:'2026-10-26T00:00:00Z',locators:[],kind:'original'};
const file=new File(['%PDF-1.4\nfixture'], 'test.pdf',{type:'application/pdf'});
function setup(overrides={}) {
 const calls=[],proto={attached:[],view:'s-a',input:{focus(){}}},pending=new Map();
 const ctx={auth:{authenticated:true,principal:'p',profile:'t',allowed_sessions:['s-a','s-b']},
  root:{querySelector(){return null;}},emit(){},prototype:{get:k=>proto[k],set:(k,v)=>proto[k]=v,call(){}},http(){throw Error('unused');}};
 const client={policy:async()=>({max_bytes:1024,allowed_mimes:['application/pdf','image/png']}),
  upload:async body=>{calls.push(['upload',body]);const r={...body,status:'registered',material_ref:{...REF,source_ref:{...REF.source_ref,session_id:body.session_id},revision:body.request_key}};pending.set(body.request_key,r);return r;},
  lookup:async body=>{if(!pending.has(body.request_key))throw Object.assign(Error('missing'),{status:404});return pending.get(body.request_key);},
  cancel:async body=>{calls.push(['cancel',body]);return {...body,status:'cancelled'};},
  bind:async body=>{calls.push(['bind',body]);return {...body,attachments:body.request_keys.map(request_key=>({request_key,status:'bound'}))};},
  ...overrides};
 const revoked=[],url={createObjectURL:()=> 'blob:preview',revokeObjectURL:value=>revoked.push(value)};
 const api=createAttachmentController(ctx,{client,url});api.setSession('s-a');return {api,calls,proto,revoked,client};
}
test('real controller uploads bytes and keeps per-file failures visible',async()=>{
 const {api,calls,proto}=setup();
 await api.select([file,new File(['bad'],'bad.exe',{type:'application/octet-stream'})]);
 assert.equal(calls.filter(x=>x[0]==='upload').length,1);
 assert.equal(atob(calls[0][1].content_base64),await file.text());
 assert.deepEqual(api.items().map(x=>x.status),['registered','failed']);
 assert.match(proto.attached[1].name,/material_type_rejected/);
 assert.throws(()=>api.prepareSend(),/尚未登记/);
 await api.remove(1);assert.equal(api.items()[1].status,'cancelled');
 const prepared=api.prepareSend();assert.match(prepared.text_suffix,/mimi-materials/);
 assert.equal(prepared.session_id,'s-a');
 api.setSession('s-b');await api.commitSend(prepared.token,'native-user-7');
 assert.equal(calls.at(-1)[1].session_id,'s-a');
 api.setSession('s-a');assert.equal(proto.attached.length,0);
});
test('cancel during upload waits for real registration and never marks sent',async()=>{
 let finish;const wait=new Promise(resolve=>finish=resolve);
 const {api,calls,revoked}=setup({upload:async body=>{await wait;return {...body,status:'registered',material_ref:REF};}});
 const task=api.select([new File(['png'],'image.png',{type:'image/png'})]);
 await new Promise(resolve=>setImmediate(resolve));
 const item=api.items()[0];const cancellation=api.cancel(item);
 finish();await task;await cancellation;
 assert.equal(item.status,'cancelled');assert.equal(calls.filter(x=>x[0]==='cancel').length,1);
 assert.deepEqual(revoked,['blob:preview']);assert.notEqual(item.status,'bound');
});
test('upload response loss queries existing key without creating another request',async()=>{
 let body;const {api}=setup({upload:async value=>{body=value;throw Error('connection lost');},
 lookup:async value=>({...value,status:'registered',material_ref:REF})});
 await api.select([file]);assert.equal(api.items()[0].status,'registered');
 assert.equal(api.items()[0].request_key,body.request_key);
});
test('unknown send binding retains original token; retry only binding',async()=>{
 let failing=true;const {api,calls,client}=setup();await api.select([file]);const prepared=api.prepareSend();
 client.bind=async body=>{calls.push(['bind',body]);if(failing)throw Error('unknown');return {...body,attachments:body.request_keys.map(request_key=>({request_key,status:'bound'}))};};
 await assert.rejects(api.commitSend(prepared.token,'native-8'),/unknown/);
 assert.equal(api.items()[0].status,'binding_unknown');await assert.rejects(api.remove(0),/尚未确认/);
 assert.throws(()=>api.prepareSend(),/尚未登记/);failing=false;
 await api.commitSend(prepared.token,'native-8');assert.equal(api.items()[0].status,'bound');
 assert.equal(calls.filter(x=>x[0]==='upload').length,1);
});
test('busy rejection preserves registered draft and permits explicit next send',async()=>{
 const {api}=setup();await api.select([file]);const prepared=api.prepareSend();
 assert.throws(()=>api.releaseSend(prepared.token),/未知发送结果/);
 api.releaseSend(prepared.token,{rejected:true});assert.equal(api.items()[0].status,'registered');
});
test('client emits actual mount routes; expired and unsafe preview URLs reject',async()=>{
 const seen=[];const client=createMaterialsClient(async(...args)=>seen.push(args));
 await client.upload({session_id:'a',content_base64:'YQ=='});await client.original({session_id:'a',request_key:'b'});
 assert.equal(seen[0][0],'/api/features/attachments/upload');
 assert.equal(seen[1][0],'/api/features/attachments/original?session_id=a&request_key=b');
 assert.throws(()=>signedPreview({download_url:'javascript:alert(1)',exp:9999999999}),/地址/);
 assert.throws(()=>signedPreview({download_url:'https://example.test/a',exp:1}),/过期/);
 assert.equal(signedPreview({download_url:'https://example.test/a',download_expires_at:'2100-01-01T00:00:00Z'}),'https://example.test/a');
 assert.equal(JSON.parse(materialEnvelope([REF]).split('\n')[3])[0].blob_ref,REF.blob_ref);
});

test('mount integrates with actual frozen I0 context and shared actions',async()=>{
 const {createRuntime}=await import('../../../../I0/web/shell/runtime.js');
 const {default:feature,getAttachments}=await import('../../../web/features/attachments/feature.js');
 const prototype={attached:[],view:'native-session'};
 const root={id:'app',querySelectorAll:()=>[],querySelector:()=>null};
 const runtime=createRuntime({http:async()=>{},auth:{authenticated:true,principal:'p',profile:'t',allowed_sessions:['native-session','second']},root,ui:{toast(){}}});
 runtime.attachPrototype({get:name=>prototype[name],set:(name,value)=>prototype[name]=value,call(){}});
 assert.equal(Object.isFrozen(runtime.ctx),true);
 await runtime.mount(feature,'attachments');
 assert.equal(runtime.mounted.has('attachments'),true);
 assert.equal(getAttachments(runtime.ctx).items().length,0);
 runtime.ctx.emit('chat:session',{session_id:'second'});
 assert.equal((await runtime.ctx.dispatch('attachments:prepare-send',{})).session_id,'second');
 runtime.dispose();assert.throws(()=>getAttachments(runtime.ctx),/尚未挂载/);
});

test('consumer feature contexts share only their own runtime controller and cleanup',async()=>{
 const {createRuntime}=await import('../../../../I0/web/shell/runtime.js');
 const {default:feature,getAttachments}=await import('../../../web/features/attachments/feature.js');
 function app(){
  const state={attached:[],view:'native-session'};
  const runtime=createRuntime({http:async()=>{},auth:{authenticated:true,allowed_sessions:['native-session','second']},
   root:{id:'app',querySelectorAll:()=>[],querySelector:()=>null},ui:{toast(){}}});
  runtime.attachPrototype({get:k=>state[k],set:(k,v)=>state[k]=v,call(){}});
  return runtime;
 }
 const first=app(),second=app();
 let producer,consumer,other;
 try {
  await first.mount({...feature,mount(ctx){producer=ctx;return feature.mount(ctx);}},'attachments');
  await first.mount({id:'consumer',mount(ctx){consumer=ctx;},actions:{'consumer:attachments':(_,ctx)=>getAttachments(ctx)}},'consumer');
  await second.mount({...feature,mount(ctx){other=ctx;return feature.mount(ctx);}},'attachments');
  assert.notEqual(first.ctx,producer);assert.notEqual(producer,consumer);
  assert.equal(Object.isFrozen(first.ctx.runtimeKey),true);
  assert.equal(producer.runtimeKey,first.ctx.runtimeKey);
  assert.equal(consumer.runtimeKey,first.ctx.runtimeKey);
  assert.notEqual(first.ctx.runtimeKey,second.ctx.runtimeKey);
  const api=getAttachments(first.ctx),otherApi=getAttachments(second.ctx);
  assert.equal(getAttachments(consumer),api);assert.equal(getAttachments(producer),api);
  assert.equal(await first.ctx.dispatch('consumer:attachments'),api);
  assert.equal(getAttachments(other),otherApi);assert.notEqual(api,otherApi);
  first.ctx.emit('chat:session',{session_id:'second'});
  assert.equal(api.prepareSend().session_id,'second');
  assert.equal(otherApi.prepareSend().session_id,'native-session');
  first.dispose();
  for(const ctx of [first.ctx,producer,consumer])assert.throws(()=>getAttachments(ctx),/尚未挂载/);
  assert.equal(getAttachments(second.ctx),otherApi);
  second.dispose();assert.throws(()=>getAttachments(other),/尚未挂载/);
 } finally {first.dispose();second.dispose();}
});

test('legacy context without runtimeKey preserves exported API',async()=>{
 const {default:feature,getAttachments}=await import('../../../web/features/attachments/feature.js');
 const ctx=Object.freeze({auth:{authenticated:true,allowed_sessions:['legacy']},
  root:{querySelector:()=>null},prototype:{get:()=>null,set(){},call(){}},http(){},emit(){},on:()=>()=>{}});
 const cleanup=feature.mount(ctx);
 assert.equal(getAttachments(ctx).prepareSend().session_id,'legacy');
 cleanup();assert.throws(()=>getAttachments(ctx),/尚未挂载/);
});

test('bound history projects native chips and stale session response does not render',async()=>{
 const {api,client}=setup();
 client.history=async({session_id,message_id})=>({session_id,message_id,attachments:[{
   session_id,request_key:'bound-key',message_id,status:'bound',material_ref:REF}]});
 function element(){return {dataset:{},children:[],isConnected:true,querySelector:()=>null,
  append(child){this.children.push(child);},ownerDocument:{createElement:()=>element()}};}
 const parent=element();await api.renderHistory({session_id:'s-a',message_id:'native-9',element:parent});
 const chip=parent.children[0].children[0];
 assert.equal(chip.textContent,'test.pdf');assert.equal(chip.dataset.act,'attachment-original');
 assert.equal(chip.dataset.session,'s-a');assert.equal(chip.dataset.key,'bound-key');
 api.setSession('s-b');const stale=element();
 await api.renderHistory({session_id:'s-a',message_id:'native-9',element:stale});assert.equal(stale.children.length,0);
});
