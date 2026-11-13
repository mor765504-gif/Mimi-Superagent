import test from 'node:test';import assert from 'node:assert/strict';import {reloadDocument} from './navigation.mjs';
for(const persisted of [false,true])test(`reload waits for new document before readiness (${persisted?'persisted trigger':'Page.reload'})`,async()=>{
 let origin=1,reload=false,release;const navigated=new Promise(r=>release=r),seen=[];
 const ev=async expression=>{assert.equal(expression,'performance.timeOrigin');return origin;};
 const call=async method=>{assert.equal(method,'Page.reload');reload=true;};
 const wait=async expression=>{seen.push(expression);if(expression==='performance.timeOrigin!==1')await navigated;else{assert.equal(expression,'window.ui26?.ready');assert.equal(origin,2,'old ready must not be consulted');}};
 const pending=reloadDocument({ev,call,wait,...(persisted?{trigger:async()=>{reload=true;}}:{})});await new Promise(r=>setImmediate(r));assert.equal(reload,true);assert.deepEqual(seen,['performance.timeOrigin!==1']);origin=2;release();await pending;assert.deepEqual(seen,['performance.timeOrigin!==1','window.ui26?.ready']);
});
