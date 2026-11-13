import test from 'node:test';
import assert from 'node:assert/strict';
import {createControlQueue} from '../../../web/features/gu_actions/actions.js';
const tick=()=>new Promise(r=>setImmediate(r));
test('single in flight, pending targets coalesce per field, flush bypasses debounce',async()=>{
 const calls=[],releases=[];
 const q=createControlQueue({write:async x=>{calls.push(x);await new Promise(r=>releases.push(r));return x}});
 const first=q.enqueue('a',1);await tick();
 const second=q.enqueue('a',2,150),third=q.enqueue('a',3,150),other=q.enqueue('b',4);
 assert.deepEqual(calls,[1]);releases.shift()();await tick();
 assert.deepEqual(calls,[1,4]);releases.shift()();await tick();
 const flushed=q.flush();await tick();assert.deepEqual(calls,[1,4,3]);releases.shift()();
 await Promise.all([first,second,third,other,flushed]);q.dispose();
});
test('failed lane pauses, rejects waiters, explicit resume permits later writes',async()=>{
 let fail=true,calls=0;
 const q=createControlQueue({write:async()=>{calls++;if(fail)throw Error('conflict')}});
 await assert.rejects(q.enqueue('a',1),/conflict/);
 await assert.rejects(q.enqueue('b',2),/conflict/);assert.equal(calls,1);
 fail=false;q.resume();await q.enqueue('b',3);assert.equal(calls,2);q.dispose();
});

for(const outcome of ['success','failure','unknown','unknown-error'])test('dispose active '+outcome+' settles queued and flush with retirement, preserves active outcome',async()=>{
 let resolveWrite,rejectWrite;
 const writes=[],result={status:outcome==='unknown'?'unknown':'committed'},failure=Object.assign(Error(outcome),{status:outcome==='unknown-error'?503:400});
 const q=createControlQueue({write:value=>{writes.push(value);return new Promise((resolve,reject)=>{resolveWrite=resolve;rejectWrite=reject})}});
 const active=q.enqueue('a',1),activeResult=Promise.allSettled([active]);await tick();
 const statuses={};
 const watch=(name,promise)=>promise.then(value=>{statuses[name]={status:'fulfilled',value}},reason=>{statuses[name]={status:'rejected',reason}});
 const queued=watch('queued',q.enqueue('b',2,100));
 const flushed=watch('flush',q.flush());
 q.dispose();q.dispose();await tick();
 assert.equal(statuses.queued?.status,'rejected');assert.equal(statuses.flush?.status,'rejected');
 const retirement=statuses.queued.reason;assert.equal(retirement.code,'AUTH_RETIRED');assert.equal(statuses.flush.reason,retirement);
 await assert.rejects(q.enqueue('c',3),error=>error===retirement);await assert.rejects(q.flush(),error=>error===retirement);
 q.resume();q.dispose();
 if(outcome==='failure'||outcome==='unknown-error')rejectWrite(failure);else resolveWrite(result);
 const [actual]=await activeResult;
 if(outcome==='failure'||outcome==='unknown-error'){assert.equal(actual.status,'rejected');assert.equal(actual.reason,failure)}
 else {assert.equal(actual.status,'fulfilled');assert.equal(actual.value,result)}
 await Promise.all([queued,flushed]);await tick();assert.deepEqual(writes,[1]);
 await assert.rejects(q.flush(),error=>error===retirement);
});
test('dispose active-only flush rejects immediately while issued write stays unresolved',async()=>{
 let finish,settled=false;
 const q=createControlQueue({write:()=>new Promise(resolve=>{finish=resolve})});
 const active=q.enqueue('a',1).then(value=>{settled=true;return value});await tick();
 const flushed=q.flush();const rejected=assert.rejects(flushed,{code:'AUTH_RETIRED'});q.dispose();await rejected;
 assert.equal(settled,false);finish('server-committed');assert.equal(await active,'server-committed');
});
test('dispose clears delayed unsent work and closes pre-dispatch microtask gap',async()=>{
 let writes=0;
 const q=createControlQueue({write:()=>{writes++;return 'committed'}});
 const active=q.enqueue('a',1),delayed=q.enqueue('b',2,20),out=Promise.allSettled([active,delayed]);
 q.dispose();q.dispose();
 const results=await out;assert.ok(results.every(r=>r.status==='rejected'&&r.reason.code==='AUTH_RETIRED'));
 await new Promise(resolve=>setTimeout(resolve,30));assert.equal(writes,0);
});
