import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/mimi_memory/feature.js';

const fact = {context_id:'ctx-real',subject_key:'style',summary:'sentinel',scope:'shared:preferences',version:1,updated_at:'2026-10-26'};
const snapshot = (facts = [fact], revision = '1') => ({owner_ref:'owner',scope:fact.scope,facts,tombstones:[],scope_revision:revision});

function host(http) {
  const calls = [], listeners = new Map();
  const element = {innerHTML:'', insertAdjacentHTML(_, html) { this.innerHTML = html + this.innerHTML; }};
  const input = {value:'draft',focus(){},setSelectionRange(){}};
  const values = {MEMORY:[],panelSub:null,input,
    renderPanel(){ element.innerHTML='native panel'; },
    settingsPanel(el){ el.innerHTML = values.MEMORY.map(m=>`<div class="mem">${m.text} ${m.when}<button data-act="del-mem" data-id="${m.id}"></button></div>`).join('')+'<button data-act="add-mem">让秘秘记一条</button>'; },
    isWide:()=>true, grow(){}, closePanel(){}};
  const ctx = {root:{querySelector:()=>element,addEventListener:(n,fn)=>listeners.set(n,fn),removeEventListener:n=>listeners.delete(n)},slots:{'p-body':element},
    prototype:{get:n=>values[n],set:(n,v)=>values[n]=v,call:(n,...args)=>values[n](...args)},
    http:async(path,options)=>{calls.push([path,options]);return http(path,options);},
    ui:{toast:t=>calls.push(['toast',t])},emit:(n,d)=>calls.push([n,d]),auth:{authenticated:true,principal:'user',profile:'default'}};
  return {ctx,calls,values,element,listeners};
}
function response(path) {
  if (path.endsWith('/scopes')) return {scopes:[{scope:fact.scope,read:true,write:true}]};
  if (path.includes('/snapshot?')) return snapshot();
  throw new Error('unexpected route '+path);
}

test('mounted original actions load authoritative identity, version, revision and forget via CAS', async()=>{
  const h=host((path, options)=>path.endsWith('/forget') ? {receipt:{applied:true,context:null},snapshot:snapshot([], '2'),readback:'current'}:response(path));
  const cleanup=feature.mount(h.ctx);
  await feature.actions.memory({},h.ctx);
  assert.match(h.element.innerHTML,/data-scope-revision="1"/);
  assert.doesNotMatch(h.element.innerHTML,/scope_revision 1/);
  assert.doesNotMatch(h.element.innerHTML,/ctx-real · v1/);
  await feature.actions['del-mem']({id:fact.context_id},h.ctx);
  const body=h.calls.find(([p])=>p.endsWith('/forget'))[1].body;
  assert.equal(body.subject_key,'style'); assert.equal(body.expected_version,1); assert.equal(body.expected_scope_revision,'1');
  assert.equal('owner_ref' in body,false); assert.equal(h.values.MEMORY.length,0);
  assert.match(h.element.innerHTML,/data-scope-revision="2"/); cleanup();
});

test('explicit add keeps native composer and commits without chat/local array success',async()=>{
  const h=host((path,options)=>path.endsWith('/remember')?{receipt:{applied:true},snapshot:snapshot([{...fact,summary:options.body.summary}],'2'),readback:'current'}:response(path));
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx); await feature.actions['add-mem']({},h.ctx);
  assert.equal(h.values.input.value,'记住：');
  h.values.input.value='记住：new fact';
  let prevented=false;
  h.listeners.get('submit')({target:{id:'composer'},preventDefault(){prevented=true;},stopImmediatePropagation(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(prevented,true); assert.equal(h.values.input.value,'');
  assert.equal(h.values.MEMORY[0].text,'new fact');
  assert.equal(h.calls.find(([p])=>p.endsWith('/remember'))[1].body.expected_version,0);
});

test('normal composer text is not a remember command',async()=>{
  const h=host(response); feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  let prevented=false;
  h.values.input.value='普通聊天记住这句话';
  h.listeners.get('submit')({target:{id:'composer'},preventDefault(){prevented=true;}});
  assert.equal(prevented,false); assert.equal(h.calls.some(([p])=>p.endsWith('/remember')),false);
});

test('conflicts keep draft and use current authoritative list',async()=>{
  const h=host(path=>path.endsWith('/remember')?{receipt:{applied:false,reason:'version_conflict'},snapshot:snapshot([{...fact,summary:'newer',version:2}],'2'),readback:'current'}:response(path));
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  const before=h.values.input.value;
  await feature.actions['memory:remember']({summary:'draft'},h.ctx);
  assert.equal(h.values.input.value,before); assert.equal(h.values.MEMORY[0].text,'newer');
  assert.match(h.element.innerHTML,/version_conflict/);
});

test('lost response retries exact key and never restores old displayed facts',async()=>{
  let first=true;
  const h=host((path,options)=>{
    if (!path.endsWith('/remember')) return response(path);
    if (first) {first=false; throw new Error('timeout');}
    return {receipt:{applied:true},snapshot:snapshot([], '2'),readback:'current'};
  });
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  await assert.rejects(feature.actions['memory:remember']({summary:'draft'},h.ctx));
  assert.equal(h.values.MEMORY.length,0);
  await feature.actions['memory:remember']({summary:'draft'},h.ctx);
  const writes=h.calls.filter(([p])=>p.endsWith('/remember'));
  assert.deepEqual(writes[0][1].body,writes[1][1].body);
});

test('readback unavailable preserves acknowledged commit and clears stale list',async()=>{
  const h=host(path=>path.endsWith('/forget')?{receipt:{applied:true},snapshot:null,readback:'unavailable'}:response(path));
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  const result=await feature.actions['del-mem']({id:fact.context_id},h.ctx);
  assert.equal(result.receipt.applied,true);assert.equal(h.values.MEMORY.length,0);
  assert.match(h.element.innerHTML,/操作已提交/);
});

test('unavailable and denied authority cannot display fixture memory',async()=>{
  const h=host(()=>{throw new Error('scope denied');}); feature.mount(h.ctx);
  await assert.rejects(feature.actions.memory({},h.ctx));
  assert.equal(h.values.MEMORY.length,0);assert.match(h.element.innerHTML,/scope denied/);
  assert.match(h.element.innerHTML,/add-mem/);
});

test('permission rejection is unapplied and does not clear the composer draft',async()=>{
  const h=host(path=>{
    if(path.endsWith('/remember')) throw Object.assign(new Error('scope denied'),{status:403});
    return response(path);
  });
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  const draft=h.values.input.value;
  await assert.rejects(feature.actions['memory:remember']({summary:'draft'},h.ctx));
  assert.equal(h.values.input.value,draft); assert.match(h.element.innerHTML,/操作未应用：scope denied/);
});

test('a delayed pre-write refresh cannot resurrect a deleted UI fact',async()=>{
  let delayed=false, release;
  const h=host(path=>{
    if(path.endsWith('/forget')) return {receipt:{applied:true},snapshot:snapshot([],'2'),readback:'current'};
    if(delayed && path.includes('/snapshot?')) return new Promise(resolve=>release=()=>resolve(snapshot()));
    return response(path);
  });
  feature.mount(h.ctx); await feature.actions.memory({},h.ctx);
  delayed=true;
  const refresh=feature.actions['memory:refresh']({},h.ctx);
  await new Promise(resolve=>setImmediate(resolve));
  await feature.actions['del-mem']({id:fact.context_id},h.ctx);
  release(); await refresh;
  assert.equal(h.values.MEMORY.length,0); assert.match(h.element.innerHTML,/data-scope-revision="2"/);
});
