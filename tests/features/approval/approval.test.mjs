import test from 'node:test';
import assert from 'node:assert/strict';
import feature, {createApprovalController, statusText} from '../../../web/features/approval/feature.js';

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
 const ctx=host((path,opts)=>{calls.push({path,...opts});return new Promise(r=>release=r)});
 const controller=createApprovalController(ctx);controller.ingest(pending());
 const one=controller.decide({id:'m1',value:'yes'}),two=controller.decide({id:'m1',value:'yes'});
 await Promise.resolve();assert.equal(calls.length,1);assert.equal(calls[0].body.request_id,'req1');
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
 assert.match(statusText(c.get('a1')),/不可撤回/);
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
 const box={dataset:{approvalMessage:'m1'},className:'',_html:'',get innerHTML(){return this._html},set innerHTML(s){writes++;this._html=s.replaceAll(' disabled>',' disabled="">')}};
 const ctx=host(()=>new Promise(r=>release=r));ctx.root={querySelectorAll(){return [box]}};
 ctx.prototype.get=()=>({mimi:[{id:'m1',message_id:'m1',session_id:'s1',ask:{yes:'yes',no:'no'}}]});
 const c=createApprovalController(ctx);c.ingest(pending());
 const work=c.decide({id:'m1',value:'yes'});await Promise.resolve();const busyWrites=writes;
 c.render();c.render();assert.equal(writes,busyWrites);
 await assert.rejects(c.undo({id:'m1'}),/处理中/);
 release({...pending(),status:'authorized',version:2});await work;
 const doneWrites=writes;c.render();assert.equal(writes,doneWrites);
});
