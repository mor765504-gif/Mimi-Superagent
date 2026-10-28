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
globalThis.document = {createElement: t => new Node(t)};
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
  assert.ok(find(root,'修订结果未确认：unknown: interrupted'));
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
  assert.ok(find(b,'提交内容：first')); assert.ok(find(b,'修订结果未确认：unknown: interrupted'));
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
  assert.ok(find(root,'修订结果未确认：disconnected')); assert.ok(find(root,'提交内容：edited')); unmount();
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
