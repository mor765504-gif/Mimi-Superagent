import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
const {default:feed}=await import(process.env.FEED_MODULE || '../../../web/features/mimi_feed_state/feature.js');
const {default:delivery}=await import(process.env.DELIVERY_MODULE || '../../../web/features/workshop_deliver/feature.js');
import {createEvents} from '../../../web/shared/ui/events.js';

const A='feed:bilibili:BV1ednc6jE3j';
async function fixture(t) {
  const child=spawn(process.env.PYTHON || 'python3',['-u','frontend/tests/features/workshop_deliver/intent_service_fixture.py'],{cwd:new URL('../../../../',import.meta.url),stdio:['pipe','pipe','inherit']});
  const queue=[];
  createInterface({input:child.stdout}).on('line',line=>{
    const reply=JSON.parse(line), next=queue.shift();
    if(reply.error) next.reject(Object.assign(new Error(reply.error.message || reply.error.code),reply.error));
    else next.resolve(reply.result);
  });
  const exited=new Promise(resolve=>child.on('exit',code=>{
    for(const pending of queue.splice(0)) pending.reject(new Error(`fixture exited ${code}`));
    resolve(code);
  }));
  t.after(async()=>{child.stdin.end();await exited;});
  const call=command=>new Promise((resolve,reject)=>{queue.push({resolve,reject});child.stdin.write(JSON.stringify(command)+'\n');});
  await call({op:'stats'});
  return {call,http:(path,options={})=>call({path,...options})};
}
function storage(t) {
  const before=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage'),values=new Map();
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});
  t.after(()=>{if(before)Object.defineProperty(globalThis,'sessionStorage',before);else delete globalThis.sessionStorage;});
  return values;
}
function context(http) {
  const data={FEED:[{content_id:A}],TASKS:[{id:'t1',at:4}]};
  const window=new EventTarget();
  return {...createEvents(),http,auth:{principal:'owner',profile:'default'},slots:{},
    root:{ownerDocument:{defaultView:window},querySelector:()=>null},ui:{toast(){}},
    prototype:{get:k=>data[k],set:(k,v)=>data[k]=v,call(){return '';}}};
}

test('real Core lost ACK, focus hydrate, reload/restart and permission preserve original rating request',async t=>{
  const values=storage(t),fx=await fixture(t),writes=[];
  let lose=true;
  const http=async(path,options)=>{
    const result=await fx.http(path,options);
    if(path.endsWith('/rating')){writes.push(options.body);if(lose){lose=false;throw new Error('lost ACK after commit');}}
    return result;
  };
  const first=context(http),dispose=await feed.mount(first);
  await assert.rejects(feed.actions.rate({id:A,value:'up'},first),/lost ACK/);
  first.root.ownerDocument.defaultView.dispatchEvent(new Event('focus'));
  await feed.actions['feed-state-refresh']({},first);
  assert.equal(first.prototype.get('FEED')[0].rate,'up');
  const original=[...values.values()][0];
  dispose();await fx.call({op:'restart'});
  const second=context(http);await feed.mount(second);
  await assert.rejects(feed.actions.rate({id:A,value:'down'},second),/unresolved/);
  await fx.call({op:'permission',allowed:false});
  await assert.rejects(feed.actions.rate({id:A,value:'up'},second));
  assert.equal([...values.values()][0],original);
  await fx.call({op:'permission',allowed:true});
  await feed.actions.rate({id:A,value:'up'},second);
  assert.deepEqual(writes[1],writes[0]);
  assert.equal(second.prototype.get('FEED')[0].rate,'up');
  assert.equal((await fx.call({op:'stats'})).feed_requests,1);
  // A subsequent explicit click may now cancel the settled rating.
  await feed.actions.rate({id:A,value:'up'},second);
  assert.equal(second.prototype.get('FEED')[0].rate,null);
  assert.equal((await fx.call({op:'stats'})).feed_requests,2);
});

test('real delivery lost ACK settles on restart and permits a new accepted binding with history',async t=>{
  const values=storage(t),fx=await fixture(t),calls=[];let lose=true;
  const http=async(path,options)=>{
    calls.push({path,body:options?.body});
    const result=await fx.http(path,options);
    if(path.endsWith('/execute') && lose){lose=false;throw new Error('lost committed ACK');}
    return result;
  };
  const first=context(http),dispose=await delivery.mount(first);
  await assert.rejects(delivery.actions['task:deliver']({id:'t1'},first),/lost committed ACK/);
  dispose();await fx.call({op:'restart'});
  const recovered=context(http),disposeRecovered=await delivery.mount(recovered);
  assert.equal((await delivery.actions['delivery-query']({id:'t1'},recovered)).state,'SUCCEEDED');
  assert.deepEqual((await fx.call({op:'stats'})).launches,['run1']);
  disposeRecovered();await fx.call({op:'next'});await fx.call({op:'restart'});
  const second=context(http);await delivery.mount(second);
  second.emit('workshop:acceptance',{accepted:true,task_id:'t1'});
  await delivery.actions['delivery-load']({id:'t1'},second);
  const result=await delivery.actions['task:deliver']({id:'t1'},second);
  assert.equal(result.state,'SUCCEEDED');assert.equal(result.desired_version,'v3');
  assert.deepEqual((await fx.call({op:'stats'})).launches,['run1','run2']);
  const saved=JSON.parse([...values.values()][0]).data[0][1];
  assert.equal(saved.history[0].response.op_id,'run1');
  assert.equal(saved.response.op_id,'run2');
});

test('real UNKNOWN delivery remains pinned across permission errors, changed binding and reload',async t=>{
  const values=storage(t),fx=await fixture(t),posts=[];
  const http=async(path,options)=>{if(options)posts.push({path,body:options.body});return fx.http(path,options);};
  await fx.call({op:'readback',allowed:false});
  const first=context(http),dispose=await delivery.mount(first);
  assert.equal((await delivery.actions['task:deliver']({id:'t1'},first)).state,'UNKNOWN');
  const original=JSON.parse([...values.values()][0]).data[0][1];
  dispose();await fx.call({op:'next'});
  const second=context(http);await delivery.mount(second);
  await fx.call({op:'permission',allowed:false});
  await assert.rejects(delivery.actions['task:deliver']({id:'t1'},second));
  await fx.call({op:'permission',allowed:true});
  await assert.rejects(delivery.actions['task:deliver']({id:'t1'},second),e=>e.code==='delivery_request_binding_mismatch');
  assert.deepEqual(JSON.parse([...values.values()][0]).data[0][1],original);
  assert.deepEqual(posts.at(-1).body,original.request);
  assert.deepEqual((await fx.call({op:'stats'})).launches,['run1']);
});


test('real Core focus hydrate after lost ACK replays exact body without reversing rating',async t=>{
  storage(t);const fx=await fixture(t),writes=[];let lose=true;
  const ctx=context(async(path,options)=>{
    const result=await fx.http(path,options);
    if(path.endsWith('/rating')){
      writes.push(options.body);
      if(lose){lose=false;throw new Error('lost committed ACK');}
    }
    return result;
  });
  await feed.mount(ctx);
  await assert.rejects(feed.actions.rate({id:A,value:'up'},ctx),/lost committed ACK/);
  ctx.root.ownerDocument.defaultView.dispatchEvent(new Event('focus'));
  await feed.actions['feed-state-refresh']({},ctx);
  await feed.actions.rate({id:A,value:'up'},ctx);
  assert.deepEqual(writes[1],writes[0]);
  assert.equal(ctx.prototype.get('FEED')[0].rate,'up');
  assert.equal((await fx.call({op:'stats'})).feed_requests,1);
});
