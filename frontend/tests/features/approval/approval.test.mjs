import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import feature, {approvalMarkup, createApprovalController, statusText} from '../../../web/features/approval/feature.js';

const pending = () => ({approval_id:'a1',request_id:'req1',session_id:'s1',run_id:'r1',message_id:'m1',summary:'测试动作',allowed_choices:['once','deny'],deadline:2000000000,status:'pending',version:1});
function host(http) {
 const listeners = new Map();
 return {auth:{authenticated:true,principal:'owner',profile:'school',allowed_sessions:['s1','s2']},http,
  on(n,f){listeners.set(n,f);return()=>listeners.delete(n)},emit(){},ui:{toast(){}},
  prototype:{get(n){return n==='THREADS'?{}:'mimi'}},listeners};
}
test('approval is authorization only; action receipt alone proves completion',()=>{
 assert.match(statusText({...pending(),status:'authorized'}),/已授权/);
 assert.doesNotMatch(statusText({...pending(),status:'authorized'}),/已完成/);
 assert.match(statusText({...pending(),status:'succeeded',receipt:{status:'succeeded'}}),/已完成/);
 assert.match(statusText({...pending(),status:'expired'}),/未执行/);
});
test('double clicks coalesce and target original run despite navigation', async()=>{
 let release, calls=[];
 const started=Promise.withResolvers();
 const ctx=host((path,opts)=>{calls.push({path,...opts});return new Promise(r=>{release=r;started.resolve()})});
 const controller=createApprovalController(ctx);controller.ingest(pending());
 const one=controller.decide({id:'m1',value:'yes'}),two=controller.decide({id:'m1',value:'yes'});
 await started.promise;assert.equal(calls.length,1);assert.equal(calls[0].body.request_id,'req1');
 release({...pending(),status:'authorized',version:2});await Promise.all([one,two]);
 assert.equal(controller.get('a1').status,'authorized');
 ctx.http=async(path,opts)=>{calls.push({path,...opts});return {...pending(),status:'authorized',run_status:'stopping',version:3}};
 await controller.stop({id:'m1'});assert.equal(calls.at(-1).body.run_id,'r1');
});
test('409 re-reads authoritative state and undo does not locally reset approval',async()=>{
 let calls=[];const ctx=host(async(path,opts={})=>{calls.push({path,...opts});if(opts.method==='POST')throw Object.assign(new Error('resolved'),{status:409});return {...pending(),status:'succeeded',version:4,receipt:{status:'succeeded'},undo:{status:'irreversible'}}});
 const c=createApprovalController(ctx);c.ingest(pending());await c.decide({id:'m1',value:'yes'});
 assert.equal(c.get('a1').status,'succeeded');assert.equal(calls.length,2);
 await c.undo({id:'m1'});assert.equal(c.get('a1').status,'succeeded');
 assert.match(statusText(c.get('a1')),/无法确认撤回/);
});
test('deadline-only 409 refresh keeps pending; next user decision uses the new version and same native target',async()=>{
 // Fixed authority responses test the actual controller recovery contract only.
 // Native/Core enforcement and file effects are covered by the Python boundary.
 const calls=[];let decisions=0;
 const ctx=host(async(path,opts={})=>{
  calls.push({path,...opts});
  if(opts.method==='POST'){
   decisions++;
   if(decisions===1)throw Object.assign(new Error('VERSION_CONFLICT'),{status:409});
   return {...pending(),status:'authorized',version:3,authorization:{status:'accepted'},receipt:null};
  }
  return {...pending(),version:2,deadline:2000000001,deadline_source:'native_poll_event',authorization:null,receipt:null};
 });
 const c=createApprovalController(ctx);c.ingest(pending());
 const refreshed=await c.decide({id:'m1',value:'yes'});
 assert.equal(calls.length,2);assert.equal(decisions,1); // No automatic resend.
 assert.equal(refreshed.status,'pending');assert.equal(refreshed.version,2);
 assert.equal(refreshed.authorization,null);assert.equal(refreshed.receipt,null);
 assert.equal(statusText(c.get('a1')),'等待点头');
 assert.equal(calls[0].body.expected_version,1);
 const one=c.decide({id:'m1',value:'yes'}),two=c.decide({id:'m1',value:'yes'});
 await Promise.all([one,two]);assert.equal(decisions,2);assert.equal(calls.length,3);
 const first=calls[0].body,next=calls[2].body;
 for(const field of ['session_id','run_id','request_id'])assert.equal(next[field],first[field]);
 assert.equal(calls[2].path,calls[0].path);assert.equal(next.expected_version,2);
 assert.notEqual(next.request_key,first.request_key);assert.equal(c.get('a1').status,'authorized');
 assert.equal(c.get('a1').receipt,null);assert.doesNotMatch(statusText(c.get('a1')),/已完成/);
});
test('invalid choice, foreign session and stale events never authorize',async()=>{
 const ctx=host(()=>{throw new Error('must not call')});const c=createApprovalController(ctx);
 assert.throws(()=>c.ingest({...pending(),session_id:'foreign'}));c.ingest(pending());
 await assert.rejects(c.decide({id:'m1',value:'always'}));
 c.ingest({...pending(),status:'authorized',version:3});c.ingest({...pending(),version:2});
 assert.equal(c.get('a1').status,'authorized');assert.equal(feature.id,'approval');
});
test('render stabilizes even when DOM serializes disabled as disabled=""',async()=>{
 let writes=0,release;
 const started=Promise.withResolvers();
 const box={dataset:{approvalMessage:'m1'},className:'',_html:'',get innerHTML(){return this._html},set innerHTML(s){writes++;this._html=s.replaceAll(' disabled>',' disabled="">')}};
 const ctx=host(()=>new Promise(r=>{release=r;started.resolve()}));ctx.root={querySelectorAll(){return [box]}};
 ctx.prototype.get=()=>({mimi:[{id:'m1',message_id:'m1',session_id:'s1',ask:{yes:'yes',no:'no'}}]});
 const c=createApprovalController(ctx);c.ingest(pending());
 const work=c.decide({id:'m1',value:'yes'});await started.promise;const busyWrites=writes;
 c.render();c.render();assert.equal(writes,busyWrites);
 await assert.rejects(c.undo({id:'m1'}),/处理中/);
 release({...pending(),status:'authorized',version:2});await work;
 const doneWrites=writes;c.render();assert.equal(writes,doneWrites);
});

test('Deny, Revoke and Stop bind the original request, generation and operation', async()=>{
 const calls=[];
 const a={...pending(),session_id:'会话',generation:7};
 const ctx=host(async(path,{body})=>{calls.push({path,body});return a});
 ctx.auth.allowed_sessions.push(a.session_id);
 const c=createApprovalController(ctx);
 c.ingest(a);
 await c.decide({id:'m1',choice:'deny'});
 await c.undo({id:'m1'});
 await c.stop({id:'m1'});

 for(const [index,operation] of ['decision','undo','stop'].entries()){
  const {path,body}=calls[index];
  assert.ok(path.endsWith('/'+operation));
  assert.equal(body.expected_generation,7);
  assert.equal(body.expected_version,1);
  const fields=[operation,'a1','会话','r1','req1',body.request_key,1,7,index===0?'deny':null];
  assert.equal(body.body_hash,createHash('sha256').update(JSON.stringify(fields)).digest('hex'));
  assert.ok(!Object.hasOwn(body,'actor'));
 }
 assert.equal(new Set(calls.map(({body})=>body.request_key)).size,3);
});

test('a retry against the same approval snapshot preserves its key and body hash', async()=>{
 const calls=[];
 const ctx=host(async(path,options)=>{
  if(!options) return pending();
  calls.push(options.body);
  throw Object.assign(new Error('RAW_NATIVE_ERROR'),{status:503});
 });
 const c=createApprovalController(ctx);
 c.ingest(pending());
 for(let attempt=0;attempt<2;attempt++){
  await assert.rejects(c.stop({id:'a1'}),error=>/无法确认操作结果/.test(error.message)&&!error.message.includes('RAW_NATIVE_ERROR'));
 }
 assert.deepEqual(calls[0],calls[1]);
 assert.equal(calls[0].expected_generation,null);
});

test('model actors cannot issue mutations and statuses omit internal details', async()=>{
 const ctx=host(()=>{assert.fail('A model actor must never send a decision')});
 ctx.auth.actor='model';
 const c=createApprovalController(ctx);
 c.ingest(pending());
 await assert.rejects(c.decide({id:'a1',choice:'once'}),/已登录的用户/);
 await assert.rejects(c.undo({id:'a1'}),/已登录的用户/);
 await assert.rejects(c.stop({id:'a1'}),/已登录的用户/);

 const html=approvalMarkup({
  ...pending(),status:'cancelled',revocation_error:'E_GRANT_REVOKED',run_status:'interrupted',
  receipt:{status:'unknown',receipt_id:null,detail:'RAW_NATIVE_ERROR'},
  undo:{status:'unknown',detail:'RAW_UNDO_ERROR'},
 });
 assert.match(html,/权限已失效，动作未执行/);
 assert.match(html,/原运行已中断/);
 assert.match(html,/补偿结果待核实/);
 assert.doesNotMatch(html,/E_GRANT_REVOKED|RAW_NATIVE_ERROR|RAW_UNDO_ERROR|interrupted|动作回执/);
});
