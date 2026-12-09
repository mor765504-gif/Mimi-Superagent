import test from 'node:test';
import assert from 'node:assert/strict';
import {makeScenario,sizes,rates} from './workload.mjs';
for(const size of sizes)for(const rate of rates)test(`${size} chars at ${rate} deltas/s preserves exact input and 200 histories`,()=>{
 const s=makeScenario(size,rate);assert.equal(s.history.length,200);assert.equal(s.content.length,size);assert.equal(s.content.isWellFormed(),true);assert.equal(s.chunks.join(''),s.content);assert.equal(s.schedule[1].at_ms,1000/rate);assert.notEqual(s.finalCorrection,s.content);
});
