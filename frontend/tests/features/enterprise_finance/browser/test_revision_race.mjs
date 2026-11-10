import test from 'node:test';
import assert from 'node:assert/strict';
import {createAnswers, mountAnswers} from '../../../../web/features/enterprise_finance/answers.js';
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => {resolve=a; reject=b}); return {promise,resolve,reject}; };
const ok = (revision, answer) => ({outcome:'success',payload:{revision,answer,citations:[]}});

test('new generation gets one request while old settles; old finally cannot release current fence', async () => {
  const a=deferred(), b=deferred(), calls=[];
  const c=createAnswers({ask:r=>{calls.push(r);return calls.length===1?a.promise:b.promise}});
  c.setRevision('r1'); const first=c.ask('old');
  c.setRevision('r2'); const second=c.ask('new'); await c.ask('duplicate');
  assert.deepEqual(calls,[{question:'old',revision:'r1'},{question:'new',revision:'r2'}]);
  a.resolve(ok('r1','stale')); await first;
  assert.equal(c.state.status,'waiting'); assert.equal(c.state.answer,null);
  await c.ask('duplicate after old completion'); assert.equal(calls.length,2);
  b.resolve(ok('r2','current')); await second;
  assert.equal(c.state.answer.answer,'current'); assert.equal(c.state.status,'success');
});

test('late rejection and late export receipt cannot affect new selection', async () => {
  const a=deferred(), exp=deferred(), b=deferred(); let count=0;
  const c=createAnswers({ask:()=>++count===1?a.promise:count===2?Promise.resolve(ok('r2','current')):b.promise, exportRevision:()=>exp.promise});
  c.setRevision('r1'); const old=c.ask('old'); c.setRevision('r2'); await c.ask('new');
  a.reject(Error('old denial')); await old; assert.equal(c.state.answer.answer,'current'); assert.equal(c.state.status,'success');
  const oldExport=c.export('key'); c.setRevision('r3'); const next=c.ask('third');
  exp.resolve({outcome:'success',payload:{revision:'r2',export_id:'e2'}}); await oldExport;
  assert.equal(c.state.revision,'r3'); assert.equal(c.state.exportResult,null); assert.equal(c.state.status,'waiting');
  b.resolve(ok('r3','third')); await next; assert.equal(c.state.answer.answer,'third');
});

test('disposed controller ignores pending replies and prevents new calls', async () => {
  const p=deferred(), changes=[]; let calls=0;
  const c=createAnswers({ask:()=>{calls++;return p.promise}},s=>changes.push(s));
  c.setRevision('r1'); const pending=c.ask('q'); c.dispose(); const before=changes.length;
  p.resolve(ok('r1','revoked')); await pending; await c.ask('again');
  assert.equal(calls,1); assert.equal(changes.length,before); assert.equal(c.state.answer,null);
});

test('mounted consumer submits new selected revision while old is pending', async () => {
  const previous=globalThis.FormData;
  globalThis.FormData=class {constructor(target){this.target=target} get(name){return name==='question'?this.target.value:null}};
  const listeners=new Map(); const root={ownerDocument:{documentElement:{lang:'en'}},innerHTML:'',addEventListener:(k,f)=>listeners.set(k,f),removeEventListener:k=>listeners.delete(k),querySelectorAll:()=>[]};
  const a=deferred(), b=deferred(), calls=[];
  try {
    const c=mountAnswers(root,{ask:r=>{calls.push(r);return calls.length===1?a.promise:b.promise}}, {revision:'r1',newKey:()=> 'key'});
    const submit=value=>listeners.get('submit')({target:{value,matches:s=>s==='[data-finance-question]'},preventDefault(){}});
    submit('old'); c.setRevision('r2'); submit('new'); submit('duplicate');
    assert.deepEqual(calls,[{question:'old',revision:'r1'},{question:'new',revision:'r2'}]);
    a.resolve(ok('r1','stale')); await new Promise(r=>setImmediate(r));
    assert.match(root.innerHTML,/Processing/); assert.doesNotMatch(root.innerHTML,/stale/);
    b.resolve(ok('r2','current')); await new Promise(r=>setImmediate(r));
    assert.match(root.innerHTML,/current/); assert.match(root.innerHTML,/Current revision: r2/);
    c.dispose(); assert.equal(listeners.size,0);
  } finally {globalThis.FormData=previous;}
});
