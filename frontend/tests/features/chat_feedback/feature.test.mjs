import test from 'node:test';
import assert from 'node:assert/strict';
import { createFeedbackController } from '../../../web/features/chat_feedback/feature.js';
const message = (sid='s-a', mid='71') => ({ id: 'ui-same', role: 'assistant', status: 'completed', session_id: sid, message_id: mid });
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => {resolve=a;reject=b;}); return {promise,resolve,reject}; };
function setup(http, messages=[message()]) {
  const state = { view:'mimi', THREADS:{mimi:messages, s1:[message('s-b', '81')]} }, toasts=[], calls=[];
  const ctx = { auth:{authenticated:true, principal:'alice', profile:'default', allowed_sessions:['s-a','s-b']},
    root:{querySelectorAll:()=>[]}, prototype:{get:n=>state[n]}, ui:{toast:t=>toasts.push(t)}, emit:()=>{},
    http:async (url, options) => {calls.push([url,options]); return http(url,options);}};
  let count=0;
  return {controller:createFeedbackController(ctx,{requestKey:()=>`req-${++count}`}), state,toasts,calls};
}
const row = (rating=null,version=0,sid='s-a',mid='71') => ({session_id:sid,message_id:mid,rating,version,updated_at:null});

test('real action explicit up/down/null; same-value cancels; no training claims', async()=>{
  let current=row();
  const s=setup(async (url, options) => {
    if (!options) return {feedback:[current]};
    const command=options.body;
    current=row(command.rating,current.version+1);
    return {applied:true, feedback:current, request_key:command.request_key};
  });
  await s.controller.sync();
  for (const value of ['up','down','down']) await s.controller.rate({id:'ui-same',value});
  assert.deepEqual(s.calls.filter(x=>x[1]).map(x=>x[1].body.rating),['up','down',null]);
  assert.equal(s.controller.snapshot('s-a','71').rating,null);
  assert.deepEqual(s.toasts,['已记录评价','已记录评价','已取消评价']);
});

test('captured native pair survives view switch and late receipt',async()=>{
  const pending=deferred();
  const s=setup(async(url,options)=>options?pending.promise:{feedback:[url.includes('s-b')?row(null,0,'s-b','81'):row()]});
  await s.controller.sync();
  const action=s.controller.rate({id:'ui-same',value:'up'});
  s.state.view='s1'; await s.controller.sync();
  pending.resolve({applied:true,feedback:row('up',1),request_key:'req-1'}); await action;
  assert.equal(s.controller.snapshot('s-a','71').rating,'up');
  assert.equal(s.controller.snapshot('s-b','81').rating,null);
});

test('ambiguous network result queries same key and replays exact request',async()=>{
  let posts=0;
  const s=setup(async(url,options)=>{
    if(url.includes('/request?')) return {known:false,feedback:row()};
    if (!options) return {feedback:[row()]};
    if(++posts===1) throw new Error('response lost');
    return {applied:true,feedback:row('up',1),request_key:options.body.request_key};
  });
  await s.controller.sync(); await s.controller.rate({id:'ui-same',value:'up'});
  assert.ok(s.controller.snapshot('s-a','71').command);
  await s.controller.rate({id:'ui-same',value:'down'});
  const commands=s.calls.filter(x=>x[1]).map(x=>x[1].body);
  assert.deepEqual(commands[0],commands[1]);
  assert.equal(s.controller.snapshot('s-a','71').rating,'up');
});

test('saved but lost response recovered without repeat post; conflict projects current',async()=>{
  const s=setup(async(url,options)=>{
    if(url.includes('/request?')) return {known:true,feedback:row('down',2),receipt:{applied:true,feedback:row('up',1),request_key:'req-1'}};
    if (!options) return {feedback:[row()]};
    throw Error('lost after commit');
  });
  await s.controller.sync(); await s.controller.rate({id:'ui-same',value:'up'});
  assert.equal(s.controller.snapshot('s-a','71').rating,'down');
  assert.equal(s.calls.filter(x=>x[1]).length,1);
  const c=setup(async(url,options)=>options?{applied:false,reason:'version_conflict',feedback:row('down',2),request_key:options.body.request_key}:{feedback:[row()]});
  await c.controller.sync(); await c.controller.rate({id:'ui-same',value:'up'});
  assert.equal(c.controller.snapshot('s-a','71').rating,'down');
  assert.match(c.toasts[0],/已读取当前值/);
});

test('pending native ID recovers when producer publishes identity; read errors do not spin',async()=>{
  const m={id:'ui-same',role:'assistant',status:'streaming'};
  const s=setup(async()=>({feedback:[row()]}),[m]);
  await s.controller.sync(); await s.controller.rate({id:'ui-same',value:'up'});
  assert.equal(s.calls.length,0); assert.match(s.toasts[0],/原生消息身份/);
  Object.assign(m,message()); await s.controller.sync(); assert.equal(s.calls.length,1);
  const failed=setup(async()=>{throw Error('offline');});
  await failed.controller.sync(); await failed.controller.sync();
  assert.equal(failed.calls.length,1);
});

test('concurrent clicks during history load issue one command; stale refresh cannot regress revision',async()=>{
  const d=deferred(); let reads=0, posts=0;
  const s=setup(async(url,options)=>{
    if(options){posts++;return {applied:true,feedback:row('up',2),request_key:options.body.request_key};}
    if(++reads===1) return d.promise;
    return {feedback:[row(null,0)]};
  });
  const syncing=s.controller.sync();
  const a=s.controller.rate({id:'ui-same',value:'up'}), b=s.controller.rate({id:'ui-same',value:'up'});
  d.resolve({feedback:[row()]}); await Promise.all([syncing,a,b]);
  assert.equal(posts,1);
  await s.controller.sync(true); assert.equal(s.controller.snapshot('s-a','71').version,2);
});

test('language repaint keeps pending feedback request and diagnostic detail', async()=>{
  let posts=0;
  const s=setup(async()=>({feedback:[row()]}));
  const attrs={}; const note={textContent:''};
  const button={dataset:{id:'ui-same',v:'up'},setAttribute:(k,v)=>{attrs[k]=v;},closest:()=>({querySelector:()=>note})};
  s.controller = createFeedbackController({auth:{authenticated:true,principal:'a',profile:'p',allowed_sessions:['s-a']},
    root:{querySelectorAll:()=>[button]},prototype:{get:n=>s.state[n]},ui:{toast:()=>{}},emit:()=>{},
    http:async(url,options)=>{if(url.includes('/request?')) throw Error('diagnostic-原文'); if(!options)return {feedback:[row()]};posts++;throw Error('lost');}}, {requestKey:()=> 'same-key'});
  globalThis.document={documentElement:{lang:'zh-CN'}};
  try {
    await s.controller.sync();await s.controller.rate({id:'ui-same',value:'up'});
    assert.match(note.textContent,/保存结果待确认：diagnostic-原文/);
    const command=s.controller.snapshot('s-a','71').command;
    globalThis.document.documentElement.lang='en';s.controller.paint();
    assert.equal(note.textContent,'Save outcome pending: diagnostic-原文');
    assert.equal(s.controller.snapshot('s-a','71').command,command);assert.equal(posts,1);
  } finally {delete globalThis.document;}
});
