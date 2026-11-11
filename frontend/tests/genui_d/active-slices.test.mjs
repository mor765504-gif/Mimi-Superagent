import test from 'node:test';
import assert from 'node:assert/strict';
import {measureAnimationFrames} from './active-slices.mjs';
test('active callback duration excludes idle gaps and retains cancellation semantics',()=>{
 let time=0,id=0;const queue=new Map();
 const win={performance:{now:()=>time},requestAnimationFrame:fn=>{queue.set(++id,fn);return id},cancelAnimationFrame:n=>queue.delete(n)};
 const native=win.requestAnimationFrame,m=measureAnimationFrames(win);
 const cancelled=win.requestAnimationFrame(()=>{throw Error('cancel failed')});win.cancelAnimationFrame(cancelled);
 win.requestAnimationFrame(()=>{time+=3});time=900;queue.get(2)(900);
 assert.equal(m.snapshot().samples[0].activeCallbackMs,3);assert.equal(queue.has(cancelled),false);
 m.restore();assert.equal(win.requestAnimationFrame,native);
});
test('throwing callback is still measured and exception propagated',()=>{
 let time=0,callback;const win={performance:{now:()=>time},requestAnimationFrame:fn=>{callback=fn}};
 const m=measureAnimationFrames(win);win.requestAnimationFrame(()=>{time+=2;throw Error('fixture')});
 assert.throws(()=>callback(0),/fixture/);assert.equal(m.snapshot().samples[0].activeCallbackMs,2);
});
