import test from 'node:test';
import assert from 'node:assert/strict';
import {mountMaterials} from '../../../../web/features/enterprise_finance/materials.js';
import {createReview} from '../../../../web/features/enterprise_finance/review.js';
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
test('explicit mode and injected port required', () => {
  assert.throws(() => mountMaterials(new Node('root'), {}));
  assert.throws(() => mountMaterials(new Node('root'), {mode:'live'}));
});
test('list, locator, retry with same key, revision and refresh', async () => {
  let calls = []; let fail = true;
  const api = {list:async()=>ok([{document_id:'d',revision:'1',title:'Report'}]),read:async()=>ok({document_id:'d',revision:'1',cells:[cell]}),revise:async r=>{calls.push(r); if(fail){fail=false; return {version:'c-f/1.0',outcome:'unknown',payload:null,reason:'interrupted'};} return ok({document_id:'d',revision:'2'});}};
  const root = new Node('root'); mountMaterials(root,{mode:'fixture',api}); await tick();
  await find(root,'Report · 1').click();
  assert.ok(find(root,'第 1 页 / 表 2 / 行 3 / 列 4 · 待核对'));
  tag(root,'textarea').value = '43'; const save = find(root,'提交修订'); await save.click();
  assert.ok(find(root,'unknown: interrupted')); await save.click();
  assert.equal(calls.length,2); assert.equal(calls[0].request_key,calls[1].request_key);
  assert.ok(find(root,'已提交修订 2；请刷新读取')); assert.equal(save.disabled,true);
  await find(root,'刷新资料').click(); assert.ok(find(root,'Report · 1'));
});
test('reject wrong revision, invalid cell and non-success', async () => {
  let response = ok({document_id:'d',revision:'2',cells:[cell]});
  const review = createReview({read:async()=>response});
  await assert.rejects(review.read('d','1'), /不匹配/);
  response = ok({document_id:'d',revision:'1',cells:[{...cell,page:0}]});
  await assert.rejects(review.read('d','1'), /不匹配/);
  response = {version:'c-f/1.0',outcome:'denial',payload:null,reason:'revoked'};
  await assert.rejects(review.read('d','1'), /denial/);
});
test('stale read cannot replace current selection', async () => {
  let resolve; const api={list:async()=>ok([{document_id:'a',revision:'1',title:'A'},{document_id:'b',revision:'1',title:'B'}]),read:({document_id})=>document_id==='a' ? new Promise(r=>resolve=r) : Promise.resolve(ok({document_id:'b',revision:'1',cells:[]})),revise:async()=>{}};
  const root=new Node('root'); mountMaterials(root,{mode:'live',api}); await tick();
  const old=find(root,'A · 1').click(); await find(root,'B · 1').click(); resolve(ok({document_id:'a',revision:'1',cells:[]})); await old;
  assert.ok(find(root,'B · 1')); assert.ok(find(root,'没有可核对的单元格')); assert.equal(find(root,'A · 1').tag,'button');
});
