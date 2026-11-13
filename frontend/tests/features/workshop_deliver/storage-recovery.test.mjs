import test from 'node:test';
import assert from 'node:assert/strict';
import feed from '../../../web/features/mimi_feed_state/feature.js';
import delivery from '../../../web/features/workshop_deliver/feature.js';
import {createEvents} from '../../../web/shared/ui/events.js';
const descriptor=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage');
const native=globalThis.sessionStorage;
const A='feed:storage:a';
const result=(version=0,rating=null)=>({applied:true,states:[{content_id:A,version,rating,read_at:null}]});
const base={task_id:'t1',session_id:'s1',run_id:'r1',op_id:'r1',request_key:'r1',target_ref:'target',action_ref:'deliver',expected_version:'v1',desired_version:'v2',state:'READY'};
const success=view=>({...view,state:'SUCCEEDED',observed_version:view.desired_version,result_refs:['proof']});
const next={...base,run_id:'r2',op_id:'r2',request_key:'r2',expected_version:'v2',desired_version:'v3'};
function context(http,principal='owner',profile='default') {
  const data={FEED:[{content_id:A}],TASKS:[{id:'t1',at:4}]};
  return {...createEvents(),http,auth:{principal,profile},slots:{},ui:{toast(){}},
    root:{ownerDocument:{defaultView:new EventTarget()},querySelector:()=>null},
    prototype:{get:k=>data[k],set:(k,v)=>data[k]=v,call(){return '';}}};
}
function install(t,implementation) {
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:implementation});
  t.after(()=>Object.defineProperty(globalThis,'sessionStorage',descriptor));
}
function memory(t,entries=[]) {
  const values=new Map(entries);
  install(t,{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)});
  return values;
}
const action=(feature,ctx)=>feature===feed?feature.actions.rate({id:A,value:'up'},ctx):feature.actions['task:deliver']({id:'t1'},ctx);
const prefix=feature=>feature===feed?'ui26.feed-intent':'ui26.u20';
const key=(feature,subject=['owner','default'])=>`${prefix(feature)}.v2.${JSON.stringify(subject)}`;

for(const feature of [feed,delivery]) {
  for(const failure of ['quota','security'])test(`${feature.id} ${failure} prevents effect until original command is saved and read back`,async t=>{
    let fail=true,proposed;
    if(failure==='quota'){
      native.clear();let low=0,high=11*1024*1024;
      while(low+1<high){const size=Math.floor((low+high)/2);try{native.setItem('fill','x'.repeat(size));low=size;}catch(error){assert.equal(error.name,'QuotaExceededError');high=size;}}
      native.setItem('fill','x'.repeat(low));
      t.after(()=>native.clear());
    }
    const values=new Map();
    install(t,{getItem:k=>failure==='quota'?native.getItem(k):values.get(k),setItem(k,v){
      proposed??=JSON.parse(v);
      if(failure==='quota')native.setItem(k,v);
      else{if(fail)throw new DOMException('denied','SecurityError');values.set(k,v);}
    }});
    const posts=[];
    const ctx=context(async(path,options)=>{
      if(path.endsWith('/get'))return result();
      if(path.includes('/binding?'))return base;
      posts.push({path,body:options.body});
      if(path.endsWith('/reconcile'))return {...base,state:'NOT_STARTED'};
      return feature===feed?result(1,'up'):success(base);
    });
    await feature.mount(ctx);
    await assert.rejects(action(feature,ctx),{name:failure==='quota'?'QuotaExceededError':'SecurityError'});assert.equal(posts.length,0);
    const original=feature===feed?{...proposed.data.body,request_key:proposed.data.key}:proposed.data[0][1].request;
    fail=false;if(failure==='quota')native.removeItem('fill');
    await action(feature,ctx);
    if(feature===delivery)await action(feature,ctx);
    assert.deepEqual(posts.at(-1).body,original);
    assert.equal(posts.filter(p=>p.path.endsWith('/execute')).length,feature===delivery?1:0);
  });

  test(`${feature.id} getter/read failures preserve mount and prevent effects`,async t=>{
    Object.defineProperty(globalThis,'sessionStorage',{configurable:true,get(){throw new DOMException('opaque','SecurityError');}});
    t.after(()=>Object.defineProperty(globalThis,'sessionStorage',descriptor));
    let posts=0;
    const ctx=context(async(path)=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;posts++;});
    await feature.mount(ctx);await assert.rejects(action(feature,ctx));assert.equal(posts,0);
    install(t,{getItem(){throw new DOMException('read denied','SecurityError');},setItem(){assert.fail('save after unreadable state');}});
    await assert.rejects(action(feature,ctx));assert.equal(posts,0);
  });

  test(`${feature.id} tuple scopes and ambiguous legacy identity remain isolated`,async t=>{
    const values=memory(t),posts=[];
    for(const subject of [['a.b','c'],['a','b.c']]){
      const ctx=context(async(path,options)=>{
        if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;
        posts.push(options.body);throw new Error('lost');
      },...subject);
      const dispose=await feature.mount(ctx);await assert.rejects(action(feature,ctx));dispose();
    }
    assert.equal(values.size,2);assert.equal(posts.length,2);
    values.clear();values.set(`${prefix(feature)}.a.b.c`,'unresolved legacy bytes');
    for(const subject of [['a.b','c'],['a','b.c']]){
      const ctx=context(async(path)=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;assert.fail('ambiguous legacy replay');},...subject);
      await feature.mount(ctx);await assert.rejects(action(feature,ctx),/legacy/i);
    }
    assert.equal(values.get(`${prefix(feature)}.a.b.c`),'unresolved legacy bytes');
  });

  test(`${feature.id} malformed legacy and versioned envelopes retain raw bytes without effects`,async t=>{
    const values=memory(t);
    for(const raw of ['{','{}','[]','"bad"','[null]','[["t1",{}]]']){
      values.clear();const old=`${prefix(feature)}.owner.default`;values.set(old,raw);
      const ctx=context(async(path)=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;assert.fail('malformed effect');});
      await feature.mount(ctx);
      // Empty legacy workshop list has no pending identity to preserve.
      if(feature===delivery && raw==='[]')continue;
      await assert.rejects(action(feature,ctx));assert.equal(values.get(old),raw);
    }
    for(const envelope of [{version:2,subject:['other','default'],data:null},{version:1,subject:['owner','default'],data:[]},{version:2,subject:['owner','default'],data:{}}]){
      values.clear();const raw=JSON.stringify(envelope);values.set(key(feature),raw);
      const ctx=context(async(path)=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;assert.fail('invalid envelope effect');});
      await feature.mount(ctx);await assert.rejects(action(feature,ctx));assert.equal(values.get(key(feature)),raw);
    }
  });
}

for(const feature of [feed,delivery])for(const outcome of ['success','conflict','failure'])test(`${feature.id} late disposed ${outcome} cannot replace a newer unknown`,async t=>{
  const values=memory(t);let finish,entered;
  const started=new Promise(r=>entered=r);
  const first=context(async(path)=>{
    if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;
    entered();return new Promise((resolve,reject)=>{finish=()=>outcome==='success'?resolve(feature===feed?result(1,'up'):success(base)):reject(Object.assign(new Error('late failure'),{status:outcome==='conflict'?409:503,code:'FEED_STATE_CONFLICT'}));});
  });
  const dispose=await feature.mount(first),old=action(feature,first);old.catch(()=>{});await started;dispose();
  let binding=base;
  const second=context(async(path)=>{
    if(path.endsWith('/get'))return result(1,'up');if(path.includes('/binding?'))return binding;
    if(path.endsWith('/reconcile'))return success(base);
    if(feature===feed && binding===base){binding=next;return result(1,'up');}
    throw new Error('new unknown');
  });
  await feature.mount(second);
  if(feature===feed){await action(feature,second);await assert.rejects(feed.actions.rate({id:A,value:'down'},second));}
  else{await delivery.actions['delivery-query']({id:'t1'},second);binding=next;await assert.rejects(action(feature,second));}
  const raw=values.get(key(feature));finish();if(outcome==='success')await old;else await assert.rejects(old);
  assert.equal(values.get(key(feature)),raw);
  const data=JSON.parse(raw).data;
  assert.equal(feature===feed?data.body.rating:data[0][1].request.op_id,feature===feed?'down':'r2');
});

test('delivery salvages independent valid tasks and preserves malformed entries on save',async t=>{
  const bad=['broken',{}],raw=JSON.stringify({version:2,subject:['owner','default'],data:[bad]},null,2),values=memory(t,[[key(delivery),raw]]);
  const ctx=context(async path=>path.includes('/binding?')?base:success(base));await delivery.mount(ctx);
  await assert.rejects(delivery.actions['task:deliver']({id:'broken'},ctx));
  await action(delivery,ctx);
  assert.deepEqual(JSON.parse(values.get(key(delivery))).data[0],bad);
  assert.equal(JSON.parse(values.get(key(delivery))).retained_raw,raw);
});

test('unambiguous legacy migration retains raw entry and exact command/versions',async t=>{
  for(const feature of [feed,delivery]){
    const pending=feature===feed?{path:'/rating',body:{content_id:A,rating:'up',expected_version:3},ids:[A],intent:{path:'/rating',id:A,choice:'up'},key:'original'}:{view:base,request:{task_id:'t1',session_id:'s1',run_id:'r1',request_key:'r1',op_id:'r1',target_ref:'target',action_ref:'deliver',expected_target_version:'v1'},history:[]};
    const old=`${prefix(feature)}.owner.default`,raw=JSON.stringify(feature===feed?pending:[['t1',pending]]),values=memory(t,[[old,raw]]),posts=[];
    const ctx=context(async(path,options)=>{if(path.endsWith('/get'))return result(7,'up');posts.push(options.body);return feature===feed?result(4,'up'):success(base);});
    await feature.mount(ctx);await action(feature,ctx);
    assert.equal(values.get(old),raw);
    assert.deepEqual(posts[0],feature===feed?{...pending.body,request_key:pending.key}:pending.request);
    assert.equal(JSON.parse(values.get(key(feature))).legacy.raw,raw);
  }
});

for(const feature of [feed,delivery])test(`${feature.id} missing identity or unconfirmed setItem fails before submission`,async t=>{
  memory(t);let posts=0;
  const http=async path=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;posts++;};
  const unauth=context(http);delete unauth.auth;
  await feature.mount(unauth);await assert.rejects(action(feature,unauth));assert.equal(posts,0);
  install(t,{getItem:()=>null,setItem(){}});
  const ctx=context(http);await feature.mount(ctx);
  await assert.rejects(action(feature,ctx),/unconfirmed/);assert.equal(posts,0);
});

for(const feature of [feed,delivery])test(`${feature.id} changed persisted bytes reject late live-owner ACK without replacing uncertainty`,async t=>{
  const values=memory(t);let finish,entered;const started=new Promise(r=>entered=r);
  const ctx=context(async path=>{if(path.endsWith('/get'))return result();if(path.includes('/binding?'))return base;entered();return new Promise(resolve=>finish=resolve);});
  await feature.mount(ctx);const pending=action(feature,ctx);pending.catch(()=>{});await started;
  const raw=values.get(key(feature));values.set(key(feature),raw+' ');
  finish(feature===feed?result(1,'up'):success(base));
  await assert.rejects(pending,/intent changed/);assert.equal(values.get(key(feature)),raw+' ');
});


for(const feature of [feed,delivery])test(`${feature.id} post-send receipt-save failure keeps original command for remount`,async t=>{
  const values=new Map();let saves=0,fail=true;const posts=[];
  install(t,{getItem:k=>values.get(k),setItem(k,v){if(++saves>1 && fail)throw new DOMException('receipt quota','QuotaExceededError');values.set(k,v);}});
  const http=async(path,options)=>{if(path.endsWith('/get'))return result(1,'up');if(path.includes('/binding?'))return base;posts.push(options.body);return feature===feed?result(1,'up'):success(base);};
  const first=context(http),dispose=await feature.mount(first);
  await assert.rejects(action(feature,first),{name:'QuotaExceededError'});
  const raw=values.get(key(feature));assert.ok(raw);dispose();fail=false;
  const second=context(http);await feature.mount(second);await action(feature,second);
  assert.deepEqual(posts[1],posts[0]);
});

test('delivery keeps same-run/new-op contract-negative binding on original reconcile path',async t=>{
  memory(t);let binding=base;const posts=[];
  const ctx=context(async(path,options)=>{if(path.includes('/binding?'))return binding;posts.push({path,body:options.body});return success(base);});
  await delivery.mount(ctx);await action(delivery,ctx);
  binding={...base,op_id:'r2'};await action(delivery,ctx);
  assert.ok(posts[1].path.endsWith('/reconcile'));assert.equal(posts[1].body.op_id,'r1');
});

for(const feature of [feed,delivery])test(`${feature.id} durable legacy quota replay preserves original evidence through completion failure`,async t=>{
  native.clear();t.after(()=>native.clear());
  const command=feature===feed?{path:'/rating',body:{content_id:A,rating:'up',expected_version:3},ids:[A],intent:{path:'/rating',id:A,choice:'up'},key:'durable-legacy-key'}:{view:base,request:{task_id:'t1',session_id:'s1',run_id:'r1',request_key:'r1',op_id:'r1',target_ref:'target',action_ref:'deliver',expected_target_version:'v1'},history:[],response:{...base,state:'UNKNOWN'}};
  const old=`${prefix(feature)}.owner.default`,raw=JSON.stringify(feature===feed?command:[['t1',command]]);
  native.setItem(old,raw);
  let low=0,high=11*1024*1024;
  while(low+1<high){const size=Math.floor((low+high)/2);try{native.setItem('fill','x'.repeat(size));low=size;}catch(error){assert.equal(error.name,'QuotaExceededError');high=size;}}
  native.setItem('fill','x'.repeat(low));
  assert.throws(()=>native.setItem('probe','x'),{name:'QuotaExceededError'});
  install(t,native);
  const posts=[];let binding=base;
  const ctx=context(async(path,options)=>{
    if(path.endsWith('/get'))return result(9,'down');
    if(path.includes('/binding?'))return binding;
    posts.push({path,body:options.body});
    return feature===feed?result(4,'up'):success(base);
  });
  const dispose=await feature.mount(ctx);
  // The RPC succeeds, but recording its completion still needs unavailable space.
  await assert.rejects(action(feature,ctx),{name:'QuotaExceededError'});
  assert.equal(posts.length,1);
  const original=feature===feed?{...command.body,request_key:command.key}:command.request;
  assert.deepEqual(posts[0].body,original);
  if(feature===delivery)assert.ok(posts[0].path.endsWith('/reconcile'));
  assert.equal(native.getItem(old),raw);assert.equal(native.getItem(key(feature)),null);
  if(feature===feed)await assert.rejects(action(feature,ctx),{name:'QuotaExceededError'});
  else await assert.rejects(delivery.actions['delivery-query']({id:'t1'},ctx),{name:'QuotaExceededError'});
  assert.deepEqual(posts[1].body,original);
  // The exception applies to the durable original command, not another intent.
  if(feature===feed)await assert.rejects(feed.actions.rate({id:A,value:'down'},ctx),/unresolved/);
  else{binding=next;await assert.rejects(action(feature,ctx),{name:'QuotaExceededError'});}
  assert.equal(posts.length,2);assert.equal(native.getItem(old),raw);
  dispose();
  const remount=context(async(path,options)=>{
    if(path.endsWith('/get'))return result(9,'down');
    posts.push({path,body:options.body});throw new Error('still unknown');
  });
  await feature.mount(remount);await assert.rejects(action(feature,remount),/still unknown/);
  assert.deepEqual(posts[2].body,original);assert.equal(native.getItem(old),raw);
  remount.auth.principal='other';
  await assert.rejects(action(feature,remount),/identity changed/);
  assert.equal(posts.length,3);
});
