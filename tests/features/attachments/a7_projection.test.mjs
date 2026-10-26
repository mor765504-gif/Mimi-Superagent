// Focused U09 consumer checks using the immutable candidate's actual runtime.
import test from 'node:test';
import assert from 'node:assert/strict';
import feature,{getAttachments} from '../../../web/features/attachments/feature.js';
import {createRuntime} from '../../../.local/rc-a13-source/web/shell/runtime.js';
const REF={source_ref:{surface:'ui26-attachments',session_id:'a',request_key:'k'},revision:'r',sha256:'a'.repeat(64),
 mime:'text/plain',original_name:'original.txt',blob_ref:'blob:test/original',fetched_at:'2026-10-26T00:00:00Z',locators:[],kind:'original'};
const tick=()=>new Promise(r=>setImmediate(r));
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
function element(dataset={}) {
 const node={dataset,children:[],isConnected:true,textContent:'',ownerDocument:{createElement:()=>element()},
  append(child){child.parent=this;this.children.push(child);},remove(){this.parent.children.splice(this.parent.children.indexOf(this),1);},
  querySelector(){return this.children.find(x=>x.dataset.materialHistory!=null)||null;}};
 return node;
}
const message=(id='1')=>({message_id:id,session_id:'a',role:'user',native_identity:'verified',id:'presentation:'+id});
const receipt=(body,bound=true)=>({...body,attachments:bound?[{...body,request_key:'k',status:'bound',material_ref:REF}]:[]});
async function setup(history=body=>receipt(body)) {
 const calls=[],errors=[],toasts=[],listeners=new Map();
 const node=element({sessionId:'a',messageId:'1'}),other=element({sessionId:'b',messageId:'1'});
 const root={id:'app',querySelector:()=>null,querySelectorAll:selector=>selector==='[id]'?[]:[node,other]};
 let bound=false;
 const runtime=createRuntime({root,auth:{authenticated:true,allowed_sessions:['a','b']},ui:{toast:e=>toasts.push(e)},
  http:async(route,options={})=>{calls.push({route,options});const body=route.includes('?')?Object.fromEntries(new URLSearchParams(route.split('?')[1])):options.body;
   if(route.includes('/history?'))return history(body,bound);
   if(route.includes('/policy?'))return {allowed_mimes:['text/plain'],max_bytes:1024};
   if(route.endsWith('/upload'))return {...body,status:'registered',material_ref:REF};
   if(route.endsWith('/bind')){bound=true;return {...body,attachments:body.request_keys.map(request_key=>({request_key,status:'bound'}))};}
   throw Error('unexpected route '+route);
  }});
 const proto={view:'a',attached:[]};runtime.attachPrototype({get:k=>proto[k],set:(k,v)=>proto[k]=v,call(){}});
 runtime.ctx.on('shell:error',e=>errors.push(e));
 // Count owned subscriptions while still using the real runtime event transport.
 await runtime.mount({...feature,mount(ctx){return feature.mount({...ctx,on(name,fn){listeners.set(name,fn);const off=ctx.on(name,fn);return ()=>{listeners.delete(name);off();};}});}},'attachments');
 const api=getAttachments(runtime.ctx);
 const emit=(status='running',messages=[message()])=>runtime.ctx.emit('chat:projection',{session_id:'a',status,messages});
 const requests=()=>calls.filter(x=>x.route.includes('/history?')).length;
 return {runtime,api,node,other,emit,requests,errors,toasts,listeners};
}
test('mount consumes canonical projection, coalesces deltas and replaces chips on current nodes',async()=>{
 const pending=deferred(),s=await setup(()=>pending.promise);
 s.emit();for(let i=0;i<100;i++)s.emit();await tick();assert.equal(s.requests(),1);
 pending.resolve(receipt({session_id:'a',message_id:'1'}));await tick();
 assert.equal(s.node.children.length,1);assert.equal(s.node.children[0].children.length,1);
 assert.equal(s.node.children[0].children[0].dataset.act,'attachment-original');assert.equal(s.other.children.length,0);
 for(let i=0;i<100;i++)s.emit();await tick();assert.equal(s.requests(),1);assert.equal(s.node.children.length,1);
 // A redraw uses a new canonical node and the same receipt, without a new read.
 s.node.children=[];s.emit();await tick();assert.equal(s.node.children.length,1);assert.equal(s.requests(),1);
 s.emit('running',[{...message(),message_id:null,id:'1'}]);await tick();assert.equal(s.requests(),1);
 s.runtime.dispose();assert.equal(s.listeners.size,0);
});
test('empty precommit history refreshes on completed projection and on actual own binding commit',async()=>{
 const s=await setup((body,bound)=>receipt(body,bound));
 s.emit();await tick();assert.equal(s.node.children[0].children.length,0);
 s.emit('completed');await tick();assert.equal(s.requests(),2);assert.equal(s.node.children[0].children.length,0);
 await s.api.select([new File(['authored'],'original.txt',{type:'text/plain'})]);
 const prepared=s.api.prepareSend();await s.api.commitSend(prepared.token,'1');await tick();
 assert.equal(s.requests(),3);assert.equal(s.node.children[0].children.length,1);
 for(let i=0;i<50;i++)s.emit('completed');await tick();assert.equal(s.requests(),3);assert.equal(s.node.children.length,1);
 s.runtime.dispose();
});
test('late A response cannot touch B or a newly reopened A generation',async()=>{
 const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();
 s.runtime.ctx.emit('chat:session',{session_id:'b'});s.runtime.ctx.emit('chat:session',{session_id:'a'});
 pending.resolve(receipt({session_id:'a',message_id:'1'}));await tick();assert.equal(s.node.children.length,0);
 s.emit('idle');await tick();assert.equal(s.node.children.length,1);assert.equal(s.requests(),2);
 s.runtime.dispose();
});
test('late failed history does not toast or report into the new session',async()=>{
 const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();
 s.runtime.ctx.emit('chat:session',{session_id:'b'});pending.reject(Error('old A failed'));await tick();
 assert.equal(s.errors.length,0);assert.equal(s.toasts.length,0);assert.equal(s.node.children.length,0);s.runtime.dispose();
});
test('disposed controller removes listeners and suppresses pending DOM writes and requests',async()=>{
 const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();assert.equal(s.requests(),1);
 s.runtime.dispose();assert.equal(s.listeners.size,0);assert.throws(()=>getAttachments(s.runtime.ctx),/尚未挂载/);
 pending.resolve(receipt({session_id:'a',message_id:'1'}));await tick();assert.equal(s.node.children.length,0);
 s.emit('completed');s.runtime.ctx.emit('chat:session',{session_id:'b'});await tick();assert.equal(s.requests(),1);
});
test('returned identity mismatch and backend errors stay visible without per-token retry storms',async()=>{
 for(const kind of ['identity','backend']){
  const s=await setup(body=>kind==='identity'?receipt({...body,session_id:'b'}):Promise.reject(Error('history unavailable')));
  s.emit();await tick();for(let i=0;i<50;i++)s.emit();await tick();assert.equal(s.requests(),1);assert.equal(s.node.children.length,0);
  assert.equal(s.errors.length,1);assert.equal(s.toasts.length,1);s.runtime.dispose();
 }
});
test('late callback refuses a detached node or reassigned canonical identity',async()=>{
 for(const changed of ['detached','identity']){
  const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();
  if(changed==='detached')s.node.isConnected=false;else s.node.dataset.messageId='different';
  pending.resolve(receipt({session_id:'a',message_id:'1'}));await tick();assert.equal(s.node.children.length,0);s.runtime.dispose();
 }
});
