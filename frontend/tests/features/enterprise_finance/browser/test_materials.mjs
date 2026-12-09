import test from 'node:test';
import assert from 'node:assert/strict';
import {mountMaterials} from '../../../../web/features/enterprise_finance/materials.js';
import {createReview, validateReceipt} from '../../../../web/features/enterprise_finance/review.js';
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.classList = {add(){}}; this.textContent = ''; this.disabled = false; }
  appendChild(n) { this.children.push(n); }
  replaceChildren() { this.children = []; }
  setAttribute() {}
  addEventListener(k, f) { this.listeners[k] = f; }
  click() { if (!this.disabled) return this.listeners.click?.(); }
}
globalThis.document = {documentElement:{lang:'zh'},events:new Map(),addEventListener(k,f){this.events.set(k,f)},removeEventListener(k){this.events.delete(k)},createElement: t => new Node(t)};
const ok = payload => ({version:'c-f/1.0', outcome:'success', payload, reason:null});
const cell = {document_id:'d',revision:'1',page:1,table:2,row:3,column:4,text:'42',verification_status:'unverified'};
const tick = () => new Promise(r => setTimeout(r, 0));
const find = (node, text) => node.textContent === text ? node : node.children.map(c => find(c,text)).find(Boolean);
const tag = (node, name) => node.tag === name ? node : node.children.map(c => tag(c,name)).find(Boolean);
const store = (backing = new Map()) => ({getItem:k=>backing.get(k) ?? null,setItem:(k,v)=>backing.set(k,v),removeItem:k=>backing.delete(k)});
const receipt = (r, overrides={}) => ({request_key:r.request_key,document_id:r.document_id,base_revision:r.revision,cell:{page:r.cell.page,table:r.cell.table,row:r.cell.row,column:r.cell.column},applied:true,revision:'2',...overrides});
const apiFor = revise => ({list:async()=>ok([{document_id:'d',revision:'1',title:'Report'},{document_id:'b',revision:'1',title:'Other'}]),read:async({document_id})=>ok({document_id,revision:'1',cells:document_id==='d'?[cell]:[]}),revise});
async function setup(api, operationStore=store()) { const root=new Node('root'); const unmount=mountMaterials(root,{mode:'fixture',api,operationStore}); await tick(); await find(root,'Report · 1').click(); return {root,unmount,operationStore}; }

test('explicit mode, injected ports and recoverable storage required', () => {
  assert.throws(() => mountMaterials(new Node('root'), {}));
  assert.throws(() => mountMaterials(new Node('root'), {mode:'live'}));
  assert.throws(() => mountMaterials(new Node('root'), {mode:'live',api:apiFor(()=>{}),operationStore:null}), /存储/);
  assert.throws(() => mountMaterials(new Node('root'), {mode:'live',api:apiFor(()=>{}),operationStore:store(),operationScope:'shared'}), /scope/);
});
test('default sessionStorage remains usable and shared by simultaneous mounts', async () => {
  const previous=globalThis.sessionStorage; globalThis.sessionStorage=store();
  try {
    const calls=[]; const api=apiFor(async r=>{calls.push(r); return {version:'c-f/1.0',outcome:'unknown',payload:null,reason:'interrupted'};});
    const a=new Node('root'), b=new Node('root');
    mountMaterials(a,{mode:'fixture',api}); mountMaterials(b,{mode:'fixture',api});
    await tick(); await find(a,'Report · 1').click(); await find(b,'Report · 1').click();
    await find(a,'提交修订').click(); await find(b,'提交修订').click();
    assert.equal(calls.length,1); assert.ok(find(b,'恢复未确认修订'));
  } finally { if (previous === undefined) delete globalThis.sessionStorage; else globalThis.sessionStorage=previous; }
});
test('unknown survives edits, switching, refresh and remount; retry reuses exact request', async () => {
  const calls=[]; const backing=new Map();
  const api=apiFor(async r=>{calls.push(structuredClone(r)); return calls.length===1 ? {version:'c-f/1.0',outcome:'unknown',payload:null,reason:'interrupted'} : ok(receipt(r));});
  const {root,unmount}=await setup(api,store(backing));
  tag(root,'textarea').value='43'; await find(root,'提交修订').click();
  assert.ok(find(root,'修订结果未确认：未知 · 后端详情（原文）: interrupted'));
  tag(root,'textarea').value='44'; await find(root,'提交修订').click();
  await find(root,'Other · 1').click(); await find(root,'刷新资料').click(); await find(root,'Report · 1').click();
  await find(root,'提交修订').click(); assert.equal(calls.length,1);
  unmount(); const reloaded=new Node('root'); mountMaterials(reloaded,{mode:'fixture',api,operationStore:store(backing)}); await tick();
  await find(reloaded,'恢复未确认修订').click(); assert.deepEqual(calls[1],calls[0]); assert.equal(calls[1].text,'43');
  assert.ok(find(reloaded,'已提交修订 2；请刷新读取')); await find(reloaded,'确认并继续').click();
  await find(reloaded,'Report · 1').click(); tag(reloaded,'textarea').value='44'; await find(reloaded,'提交修订').click();
  assert.notEqual(calls[2].request_key,calls[0].request_key);
});
test('receipt identity and new revision are mandatory', () => {
  const r={document_id:'d',revision:'1',cell,text:'43',request_key:'key'};
  for (const bad of [{request_key:'other'},{document_id:'other'},{base_revision:'0'},{cell:{page:1,table:2,row:3,column:5}},{revision:'1'},{revision:''},{applied:'true'}]) {
    assert.throws(()=>validateReceipt(ok(receipt(r,bad)),r));
  }
  assert.throws(()=>validateReceipt(ok({document_id:'d',revision:'2'}),r));
  assert.equal(validateReceipt(ok(receipt(r)),r).revision,'2');
  assert.equal(validateReceipt(ok(receipt(r,{applied:false,revision:'1'})),r).applied,false);
});
test('invalid receipt remains pending, no new revision until bound result', async () => {
  const calls=[]; const api=apiFor(async r=>{calls.push(r); return ok(calls.length===1 ? receipt(r,{revision:'1'}) : receipt(r,{applied:false,revision:'1'}));});
  const {root}=await setup(api); await find(root,'提交修订').click();
  assert.ok(find(root,'修订结果未确认：修订回执版本无效'));
  await find(root,'提交修订').click(); assert.equal(calls.length,1);
  await find(root,'恢复未确认修订').click(); assert.equal(calls[0].request_key,calls[1].request_key);
  assert.ok(find(root,'已确认该修订未应用；可以重新编辑'));
});
test('in-flight result remains visible after selection change and remount', async () => {
  let resolve, request; const backing=new Map(); const storage=store(backing);
  const api=apiFor(r=>{request=r; return new Promise(done=>resolve=done);});
  const {root,unmount}=await setup(api,storage); const pending=find(root,'提交修订').click();
  await find(root,'Other · 1').click(); await find(root,'刷新资料').click(); unmount();
  const next=new Node('root'); mountMaterials(next,{mode:'fixture',api,operationStore:storage}); await tick();
  assert.equal(find(next,'恢复未确认修订').disabled,true);
  resolve(ok(receipt(request))); await pending;
  assert.ok(find(next,'已提交修订 2；请刷新读取'));
});
test('two wrappers for one backend share the pending intent through a host scope', async () => {
  const backing=new Map(), scope={}, calls=[]; let finish;
  const api=apiFor(r=>{ calls.push(structuredClone(r)); return calls.length===1 ? new Promise(resolve=>finish=resolve) : Promise.resolve(ok(receipt(r))); });
  const a=new Node('root'), b=new Node('root');
  mountMaterials(a,{mode:'fixture',api,operationStore:store(backing),operationScope:scope});
  mountMaterials(b,{mode:'fixture',api,operationStore:store(backing),operationScope:scope});
  await tick(); await find(a,'Report · 1').click(); await find(b,'Report · 1').click();
  tag(a,'textarea').value='first'; const pending=find(a,'提交修订').click();
  assert.equal(find(b,'恢复未确认修订').disabled,true);
  tag(b,'textarea').value='second'; await find(b,'提交修订').click();
  assert.equal(calls.length,1);
  finish({version:'c-f/1.0',outcome:'unknown',payload:null,reason:'interrupted'}); await pending;
  assert.ok(find(b,'提交内容：first')); assert.ok(find(b,'修订结果未确认：未知 · 后端详情（原文）: interrupted'));
  assert.equal(JSON.parse([...backing.values()][0]).request.request_key,calls[0].request_key);
  await find(b,'提交修订').click(); assert.equal(calls.length,1);
  await find(b,'恢复未确认修订').click(); assert.deepEqual(calls[1],calls[0]);
  assert.ok(find(a,'已提交修订 2；请刷新读取'));
  await find(a,'确认并继续').click(); await find(b,'提交修订').click();
  assert.equal(calls.length,3); assert.equal(calls[2].text,'second'); assert.notEqual(calls[2].request_key,calls[0].request_key);
});
test('independent storage scopes can submit independently', async () => {
  const calls=[]; const api=apiFor(async r=>{calls.push(structuredClone(r)); return {version:'c-f/1.0',outcome:'unknown',payload:null,reason:'interrupted'};});
  const a=new Node('root'), b=new Node('root');
  mountMaterials(a,{mode:'fixture',api,operationStore:store(),operationScope:{}});
  mountMaterials(b,{mode:'fixture',api,operationStore:store(),operationScope:{}});
  await tick(); await find(a,'Report · 1').click(); await find(b,'Report · 1').click();
  await find(a,'提交修订').click(); await find(b,'提交修订').click();
  assert.equal(calls.length,2); assert.notEqual(calls[0].request_key,calls[1].request_key);
  assert.ok(find(a,'恢复未确认修订')); assert.ok(find(b,'恢复未确认修订'));
});
test('source locator passes full coordinates and surfaces errors', async () => {
  let seen; const api=apiFor(async()=>{}); api.openSource=async locator=>{seen=locator; return ok(locator);};
  const {root}=await setup(api); await find(root,'打开原文位置').click();
  assert.deepEqual(seen,{document_id:'d',revision:'1',page:1,table:2,row:3,column:4}); assert.ok(find(root,'已打开原文位置'));
  api.openSource=async locator=>ok({...locator,page:9}); await find(root,'打开原文位置').click(); assert.ok(find(root,'原文定位回执不匹配'));
  delete api.openSource; await find(root,'打开原文位置').click(); assert.ok(find(root,'原文查看器尚未接入'));
});
test('storage failure prevents sending and corrupt record blocks new work', async () => {
  let calls=0; const api=apiFor(async()=>{calls++;});
  const broken={getItem:()=>null,setItem:()=>{throw Error('quota');},removeItem:()=>{}};
  const {root}=await setup(api,broken); await find(root,'提交修订').click(); assert.equal(calls,0); assert.ok(find(root,'无法保存修订记录，未提交'));
  const corrupt=store(new Map([['finance-materials-operation-v1','{bad']])); const next=await setup(api,corrupt);
  await find(next.root,'提交修订').click(); assert.equal(calls,0); assert.ok(find(next.root,'无法读取未确认修订记录；请恢复会话存储'));
});
test('transport failure retains the original request and other mode cannot replay it', async () => {
  const calls=[]; const backing=new Map(); const api=apiFor(async r=>{calls.push(structuredClone(r)); if (calls.length===1) throw Error('disconnected'); return ok(receipt(r));});
  const {root,unmount}=await setup(api,store(backing)); tag(root,'textarea').value='edited'; await find(root,'提交修订').click();
  assert.ok(find(root,'修订结果未确认：后端详情（原文）: disconnected')); assert.ok(find(root,'提交内容：edited')); unmount();
  const live=new Node('root'); mountMaterials(live,{mode:'live',api,operationStore:store(backing)}); await tick();
  assert.ok(find(live,'存在另一模式的未完成修订，请回到原模式处理')); assert.equal(find(live,'恢复未确认修订'),undefined);
  await find(live,'Report · 1').click(); await find(live,'提交修订').click(); assert.equal(calls.length,1);
  const fixture=new Node('root'); mountMaterials(fixture,{mode:'fixture',api,operationStore:store(backing)}); await tick(); await find(fixture,'恢复未确认修订').click();
  assert.deepEqual(calls[1],calls[0]);
});
test('failure to persist receipt keeps pending request instead of claiming success', async () => {
  let writes=0; const backing=new Map(); const s={getItem:k=>backing.get(k) ?? null,setItem:(k,v)=>{writes++; if(writes===2) throw Error('quota'); backing.set(k,v);},removeItem:k=>backing.delete(k)};
  const api=apiFor(async r=>ok(receipt(r))); const {root}=await setup(api,s); await find(root,'提交修订').click();
  assert.equal(find(root,'已提交修订 2；请刷新读取'),undefined); assert.ok(find(root,'恢复未确认修订'));
  assert.equal(JSON.parse([...backing.values()][0]).state,'pending');
});
test('reject wrong revision, invalid cell and non-success; stale read cannot replace selection', async () => {
  let response=ok({document_id:'d',revision:'2',cells:[cell]}); const review=createReview({read:async()=>response});
  await assert.rejects(review.read('d','1'),/不匹配/); response=ok({document_id:'d',revision:'1',cells:[{...cell,page:0}]}); await assert.rejects(review.read('d','1'),/不匹配/);
  response={version:'c-f/1.0',outcome:'denial',payload:null,reason:'revoked'}; await assert.rejects(review.read('d','1'),/denial/);
  let resolve; const api=apiFor(async()=>{}); api.read=({document_id})=>document_id==='d' ? new Promise(r=>resolve=r) : Promise.resolve(ok({document_id:'b',revision:'1',cells:[]}));
  const root=new Node('root'); mountMaterials(root,{mode:'live',api,operationStore:store()}); await tick();
  const old=find(root,'Report · 1').click(); await find(root,'Other · 1').click(); resolve(ok({document_id:'d',revision:'1',cells:[cell]})); await old;
  assert.ok(find(root,'没有可核对的单元格')); assert.equal(find(root,'Report · 1').tag,'button');
});

test('recovery response binds exact intent, attempt and digest', async()=>{
 const {validateRecovery}=await import('../../../../web/features/enterprise_finance/review.js');
 const r={document_id:'d',revision:'2',request_key:'k'};const p={...r,attempt:1,state:'UNKNOWN',evidence_digest:null};
 assert.equal(validateRecovery(ok(p),r).state,'UNKNOWN');
 for(const bad of [{attempt:true},{attempt:2},{revision:'3'},{evidence_digest:'a'.repeat(64)},{state:'COMPLETE',evidence_digest:null},{extra:1}]) assert.throws(()=>validateRecovery(ok({...p,...bad}),r));
 assert.equal(validateRecovery(ok({...p,state:'COMPLETE',evidence_digest:'a'.repeat(64)}),r).state,'COMPLETE');
});

test('scoped recovery checks candidate explicitly and resumes only after UNKNOWN',async()=>{
 const backing=new Map(), storage=store(backing), root=new Node('root'), calls=[], selections=[];
 const scope={customer:'c',principal:'p',session:'s',generation:1};let resumes=0;
 const api=apiFor(async r=>{calls.push(['edit',structuredClone(r)]);throw Error('lost reply')});
 api.list=async()=>ok([{document_id:'d',revision:calls.some(x=>x[0]==='edit')?'2':'1',title:'Report'}]);
 api.revisionStatus=async r=>{calls.push(['status',structuredClone(r)]);return ok({...r,attempt:1,state:resumes?'COMPLETE':'UNKNOWN',evidence_digest:resumes?'a'.repeat(64):null})};
 api.revisionResume=async r=>{calls.push(['resume',structuredClone(r)]);resumes++;throw Error('lost resume')};
 const dispose=mountMaterials(root,{mode:'live',api,operationStore:storage,recoveryScope:scope,onSelection:x=>selections.push(x)});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();
 assert.equal(calls.length,1);assert.ok(find(root,'检查修订状态'));assert.equal(find(root,'继续此处理'),undefined);assert.equal(selections.at(-1),null);
 const saved=JSON.parse([...backing.values()][0]);assert.deepEqual(saved.binding,{...scope,mode:'live'});
 await find(root,'检查修订状态').click();assert.deepEqual(calls[1][1],{document_id:'d',revision:'2',request_key:calls[0][1].request_key});assert.ok(find(root,'继续此处理'));
 await find(root,'继续此处理').click();assert.equal(find(root,'继续此处理'),undefined);assert.ok(find(root,'检查修订状态'));assert.equal(calls.length,3);
 await find(root,'检查修订状态').click();assert.ok(find(root,'修订处理已完成 2；请刷新读取'));assert.equal(calls.length,4);dispose();
});

test('scoped recovery discards late results on selection change and preserves old scope storage',async()=>{
 const backing=new Map(),storage=store(backing),root=new Node('root');let finish;const calls=[];
 const api=apiFor(async r=>{calls.push(r);throw Error('lost')});api.revisionStatus=r=>new Promise(resolve=>finish=()=>resolve(ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null})));api.revisionResume=async()=>{throw Error('not called')};
 const old={customer:'c',principal:'p',session:'s',generation:1};const dispose=mountMaterials(root,{mode:'live',api,operationStore:storage,recoveryScope:old});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();const checking=find(root,'检查修订状态').click();await tick();await find(root,'Other · 1').click();finish();await checking;assert.equal(find(root,'继续此处理'),undefined);dispose();
 const prior=[...backing.entries()];const next=new Node('root');mountMaterials(next,{mode:'live',api,operationStore:storage,recoveryScope:{...old,generation:2}});await tick();assert.equal(find(next,'继续此处理'),undefined);assert.deepEqual([...backing.entries()],prior);
});

test('legacy unbound pending data is preserved and not offered as scoped recovery',async()=>{
 const legacy=JSON.stringify({state:'pending',mode:'live',request:{document_id:'d',revision:'1',cell,text:'42',request_key:'k'}}),backing=new Map([['finance-materials-operation-v1',legacy]]),root=new Node('root');const api=apiFor(async()=>{throw Error('unexpected')});api.revisionStatus=async()=>{throw Error('unexpected')};api.revisionResume=async()=>{throw Error('unexpected')};
 mountMaterials(root,{mode:'live',api,operationStore:store(backing),recoveryScope:{customer:'c',principal:'p',session:'s',generation:1}});await tick();assert.ok(find(root,'旧版修订记录未绑定当前身份，不能用于新恢复'));assert.equal(find(root,'恢复未确认修订'),undefined);assert.equal(backing.get('finance-materials-operation-v1'),legacy);
});

test('duplicate resume is disabled; a late completion after disposal cannot replace pending state',async()=>{
 const backing=new Map(),root=new Node('root');let finish,resumes=0;const scope={customer:'c',principal:'p',session:'s',generation:1},api=apiFor(async()=>{throw Error('lost')});
 api.revisionStatus=async r=>ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null});api.revisionResume=r=>{resumes++;return new Promise(resolve=>finish=()=>resolve(ok({...r,attempt:1,state:'COMPLETE',evidence_digest:'b'.repeat(64)})))};
 const dispose=mountMaterials(root,{mode:'live',api,operationStore:store(backing),recoveryScope:scope});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();await find(root,'检查修订状态').click();const pending=find(root,'继续此处理').click();assert.equal(find(root,'继续此处理').disabled,true);await find(root,'继续此处理').click();assert.equal(resumes,1);dispose();const prior=[...backing.entries()];finish();await pending;assert.deepEqual([...backing.entries()],prior);
});

test('mismatched status does not enable resume or erase pending request',async()=>{
 const backing=new Map(),root=new Node('root'),api=apiFor(async()=>{throw Error('lost')});api.revisionStatus=async r=>ok({...r,request_key:'other',attempt:1,state:'UNKNOWN',evidence_digest:null});api.revisionResume=async()=>{throw Error('must not resume')};
 mountMaterials(root,{mode:'live',api,operationStore:store(backing),recoveryScope:{customer:'c',principal:'p',session:'s',generation:1}});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();const saved=[...backing.entries()];await find(root,'检查修订状态').click();assert.equal(find(root,'继续此处理'),undefined);assert.deepEqual([...backing.entries()],saved);
});

test('same-scope reload retains bound intent and requires a fresh explicit check',async()=>{
 const backing=new Map(),scope={customer:'c',principal:'p',session:'s',generation:1};let submitted=false,checks=0,resumes=0;const api=apiFor(async()=>{submitted=true;throw Error('lost')});api.list=async()=>ok([{document_id:'d',revision:submitted?'2':'1',title:'Report'}]);
 api.revisionStatus=async r=>{checks++;return ok({...r,attempt:1,state:checks===1?'UNKNOWN':'COMPLETE',evidence_digest:checks===1?null:'d'.repeat(64)})};api.revisionResume=async()=>{resumes++;throw Error('unexpected')};
 const first=new Node('root'),dispose=mountMaterials(first,{mode:'live',api,operationStore:store(backing),recoveryScope:scope});await tick();await find(first,'Report · 1').click();await find(first,'提交修订').click();await find(first,'检查修订状态').click();assert.ok(find(first,'继续此处理'));dispose();
 const next=new Node('root');mountMaterials(next,{mode:'live',api,operationStore:store(backing),recoveryScope:scope});await tick();assert.ok(find(next,'检查修订状态'));assert.equal(find(next,'继续此处理'),undefined);assert.equal(checks,1);assert.equal(resumes,0);await find(next,'检查修订状态').click();assert.ok(find(next,'修订处理已完成 2；请刷新读取'));assert.equal(checks,2);
});

test('152 no-op receipt can be acknowledged without recovery operation',async()=>{
 let checks=0;const root=new Node('root'),api=apiFor(async r=>ok(receipt(r,{applied:false,revision:'1'})));api.revisionStatus=async()=>{checks++;throw Error('not needed')};api.revisionResume=async()=>{throw Error('not needed')};
 mountMaterials(root,{mode:'live',api,operationStore:store(),recoveryScope:{customer:'c',principal:'p',session:'s',generation:1}});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();assert.ok(find(root,'已确认该修订未应用；可以重新编辑'));await find(root,'确认并继续').click();await find(root,'Report · 1').click();assert.ok(find(root,'原文：42'));assert.equal(checks,0);
});
test('152 old v1 intent blocks v2 edit without rebinding or recovery call',async()=>{
 const legacy=JSON.stringify({state:'pending',mode:'live',request:{document_id:'d',revision:'1',cell,text:'42',request_key:'old'}}),backing=new Map([['finance-materials-operation-v1',legacy]]),root=new Node('root');let edits=0,checks=0;
 const api=apiFor(async()=>{edits++});api.revisionStatus=async()=>{checks++};api.revisionResume=async()=>{checks++};mountMaterials(root,{mode:'live',api,operationStore:store(backing),recoveryScope:{customer:'c',principal:'p',session:'s',generation:1}});await tick();await find(root,'Report · 1').click();const submit=find(root,'提交修订');if(submit)await submit.click();assert.equal(edits,0);assert.equal(checks,0);assert.equal(backing.get('finance-materials-operation-v1'),legacy);
});
test('152 bound v2 intent blocks same-scope downgrade without changing stored bytes',async()=>{
 const backing=new Map(),scope={customer:'c',principal:'p',session:'s',generation:1},storage=store(backing);let edits=0;const api=apiFor(async()=>{edits++;throw Error('lost')});api.revisionStatus=async r=>ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null});api.revisionResume=async()=>{};
 const first=new Node('root'),dispose=mountMaterials(first,{mode:'live',api,operationStore:storage,recoveryScope:scope,intentScope:scope});await tick();await find(first,'Report · 1').click();await find(first,'提交修订').click();dispose();const saved=[...backing.entries()];
 const legacy={...api};delete legacy.revisionStatus;delete legacy.revisionResume;const next=new Node('root');mountMaterials(next,{mode:'live',api:legacy,operationStore:store(backing),intentScope:scope});await tick();await find(next,'Report · 1').click();const submit=find(next,'提交修订');if(submit)await submit.click();assert.equal(edits,1);assert.deepEqual([...backing.entries()],saved);
});
test('152 shared pending edit clears other selection and discards an in-flight read',async()=>{
 const backing=new Map(),shared={},scope={customer:'c',principal:'p',session:'s',generation:1},a=new Node('root'),b=new Node('root'),seen=[];let finishRead,finishEdit,readCount=0;
 const api=apiFor(()=>new Promise(r=>finishEdit=r));api.read=({document_id})=>{readCount++;if(readCount===2)return new Promise(r=>finishRead=()=>r(ok({document_id,revision:'1',cells:[cell]})));return Promise.resolve(ok({document_id,revision:'1',cells:[cell]}))};api.revisionStatus=async r=>ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null});api.revisionResume=async()=>{};
 mountMaterials(a,{mode:'live',api,operationStore:store(backing),operationScope:shared,recoveryScope:scope,intentScope:scope});mountMaterials(b,{mode:'live',api,operationStore:store(backing),operationScope:shared,recoveryScope:scope,intentScope:scope,onSelection:x=>seen.push(x)});await tick();await find(a,'Report · 1').click();const read=find(b,'Report · 1').click();const edit=find(a,'提交修订').click();finishRead();await read;assert.equal(seen.at(-1),null);assert.equal(find(b,'原文：42'),undefined);finishEdit({version:'c-f/1.0',outcome:'unknown',payload:null,reason:'lost'});await edit;
});
test('152 failed status recheck clears cached UNKNOWN until a new successful check',async()=>{
 const root=new Node('root'),api=apiFor(async()=>{throw Error('lost')});let checks=0;api.revisionStatus=async r=>{checks++;if(checks===2)throw Error('denied');return ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null})};api.revisionResume=async()=>{throw Error('unexpected')};mountMaterials(root,{mode:'live',api,operationStore:store(),recoveryScope:{customer:'c',principal:'p',session:'s',generation:1}});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();await find(root,'检查修订状态').click();assert.ok(find(root,'继续此处理'));await find(root,'检查修订状态').click();assert.equal(find(root,'继续此处理'),undefined);await find(root,'检查修订状态').click();assert.ok(find(root,'继续此处理'));
});

test('152 shared mounted selection is cleared once and active status still completes',async()=>{
 const shared={},backing=new Map(),scope={customer:'c',principal:'p',session:'s',generation:1},a=new Node('root'),b=new Node('root'),seen=[];let finish;
 const api=apiFor(async()=>{throw Error('lost')});api.revisionStatus=r=>new Promise(resolve=>finish=()=>resolve(ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null})));api.revisionResume=async()=>{};
 mountMaterials(a,{mode:'live',api,operationStore:store(backing),operationScope:shared,recoveryScope:scope,intentScope:scope});mountMaterials(b,{mode:'live',api,operationStore:store(backing),operationScope:shared,recoveryScope:scope,intentScope:scope,onSelection:x=>seen.push(x)});await tick();await find(a,'Report · 1').click();await find(b,'Report · 1').click();assert.equal(seen.at(-1).revision,'1');await find(a,'提交修订').click();assert.equal(seen.at(-1),null);await find(b,'Report · 1').click();assert.equal(seen.at(-1),null);assert.equal(find(b,'原文：42'),undefined);
 const pending=find(a,'检查修订状态').click();await tick();finish();await pending;assert.ok(find(a,'继续此处理'));
});
test('152 all failed status forms require fresh success before resume',async()=>{
 for(const variant of ['403','503','transport','malformed']){
  const root=new Node('root'),backing=new Map(),scope={customer:'c',principal:'p',session:'s',generation:1};let checks=0,resumes=0;const api=apiFor(async()=>{throw Error('lost')});
  api.revisionStatus=async r=>{checks++;if(checks===2){if(variant==='malformed')return ok({...r,attempt:2,state:'UNKNOWN',evidence_digest:null});throw Object.assign(Error(variant),{status:Number(variant)||undefined})}return ok({...r,attempt:1,state:'UNKNOWN',evidence_digest:null})};api.revisionResume=async()=>{resumes++};
  mountMaterials(root,{mode:'live',api,operationStore:store(backing),recoveryScope:scope,intentScope:scope});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();const original=JSON.parse([...backing.values()][0]).request;await find(root,'检查修订状态').click();assert.ok(find(root,'继续此处理'));await find(root,'检查修订状态').click();assert.equal(find(root,'继续此处理'),undefined);assert.deepEqual(JSON.parse([...backing.values()][0]).request,original);assert.equal(resumes,0);await find(root,'检查修订状态').click();assert.ok(find(root,'继续此处理'));
 }
});
test('152 bound v2 survives downgrade when either optional port disappears',async()=>{
 for(const missing of ['revisionStatus','revisionResume']){
  const backing=new Map(),scope={customer:'c',principal:'p',session:'s',generation:1};let edits=0;const api=apiFor(async()=>{edits++;throw Error('lost')});api.revisionStatus=async()=>{};api.revisionResume=async()=>{};
  const first=new Node('root'),dispose=mountMaterials(first,{mode:'live',api,operationStore:store(backing),recoveryScope:scope,intentScope:scope});await tick();await find(first,'Report · 1').click();await find(first,'提交修订').click();dispose();const saved=[...backing.entries()];const partial={...api};delete partial[missing];const second=new Node('root');mountMaterials(second,{mode:'live',api:partial,operationStore:store(backing),intentScope:scope});await tick();await find(second,'Report · 1').click();const submit=find(second,'提交修订');if(submit)await submit.click();assert.equal(edits,1);assert.deepEqual([...backing.entries()],saved);
 }
});

test('152 COMPLETE acknowledgement allows a fresh current-revision read',async()=>{
 const root=new Node('root'),scope={customer:'c',principal:'p',session:'s',generation:1};let edited=false,reads=[];const api=apiFor(async()=>{edited=true;throw Error('lost')});
 api.list=async()=>ok([{document_id:'d',revision:edited?'2':'1',title:'Report'}]);api.read=async r=>{reads.push(r.revision);return ok({document_id:'d',revision:r.revision,cells:[{...cell,revision:r.revision}]})};api.revisionStatus=async r=>ok({...r,attempt:1,state:'COMPLETE',evidence_digest:'a'.repeat(64)});api.revisionResume=async()=>{throw Error('unexpected')};
 mountMaterials(root,{mode:'live',api,operationStore:store(),intentScope:scope,recoveryScope:scope});await tick();await find(root,'Report · 1').click();await find(root,'提交修订').click();await find(root,'检查修订状态').click();await find(root,'确认并继续').click();await find(root,'刷新资料').click();await find(root,'Report · 2').click();assert.ok(find(root,'原文：42'));assert.deepEqual(reads,['1','2']);
});

test('locale switch during pending revision preserves selected document, draft and request',async()=>{let resolve,calls=0;const api=apiFor(()=>{calls++;return new Promise(r=>resolve=r)});const {root,unmount}=await setup(api);const input=tag(root,'textarea');input.value='draft unchanged';const pending=find(root,'提交修订').click();assert.equal(calls,1);const retry=find(root,'恢复未确认修订');assert.equal(retry.disabled,true);document.documentElement.lang='en';document.events.get('mimi:language')();assert.equal(tag(root,'textarea'),input);assert.equal(input.value,'draft unchanged');assert.ok(find(root,'Report · 1'));assert.equal(retry.textContent,'Recover unconfirmed revision');assert.equal(calls,1);document.documentElement.lang='zh';document.events.get('mimi:language')();resolve({version:'c-f/1.0',outcome:'unknown',payload:null,reason:'synthetic'});await pending;assert.equal(calls,1);unmount();assert.equal(document.events.has('mimi:language'),false)});
test('owned selection and unsent text survive remount without writing revision',async()=>{
  const session=store(), previous=document.defaultView;document.defaultView={sessionStorage:session};
  try {
    let writes=0;const api=apiFor(async r=>{writes++;return ok(receipt(r))});
    const owner={customer:'c',principal:'p',session:'s',generation:1};
    const first=new Node('root');first.ownerDocument=document;
    const off=mountMaterials(first,{mode:'live',api,operationStore:store(),intentScope:owner,profile:'default'});
    await tick();await find(first,'Report · 1').click();
    const input=tag(first,'textarea');input.value='  Ω preserved\n原文  ';input.listeners.input();
    off();const second=new Node('root');second.ownerDocument=document;
    mountMaterials(second,{mode:'live',api,operationStore:store(),intentScope:owner,profile:'default'});
    await tick();await tick();assert.equal(tag(second,'textarea').value,'  Ω preserved\n原文  ');assert.equal(writes,0);
  } finally {document.defaultView=previous;}
});
