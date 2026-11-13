import test from 'node:test';
import assert from 'node:assert/strict';
import {collectFinal,requiredCases} from './final-collector.mjs';
import {makeScenario} from './workload.mjs';
function fixture(size=10000,rate=50){
 const scenario=makeScenario(size,rate),inputs=[],observations=[];let prefix=0;
 for(let i=1;i<=102;i++){
  prefix=i<=100?prefix+scenario.chunks[i-1].length:scenario.finalCorrection.length;
  inputs.push({wire_seq:i,name:i<=100?'assistant.delta':i===101?'assistant.completed':'run.completed',arrival_at:i*20,prefix_utf16:prefix,event_ids:[i],presentation_key:'p'});
  observations.push({phase:'event_received',at:i*20+5,event_id:i,presentation_key:'p'});
  if(i%2===0){const job={job_id:i,presentation_key:'p',frame_id:i,raf_timestamp:i,through_event_id:i,prefix_end_utf16:prefix};
   for(const [phase,t]of [['parse_start',6],['parse_end',7],['patch_start',8],['patch_end',9]])observations.push({...job,phase,at:i*20+t,event_ids:[i-1,i]});
   observations.push({...job,phase:'work_slice',at:i*20+9,active_js_ms:3,stage:'compile'});
  }
 }
 return {inputs,observations,u01Samples:inputs.flatMap(i=>['session_apply','u01_emit_and_projection'].map(phase=>({wire_seq:i.wire_seq,phase,duration_ms:.1}))),active:{samples:[{activeCallbackMs:4,observationIndex:0,after:{observationIndex:observations.length}}],dropped:0}};
}
test('six exact workloads retain all 102 pre-U01 merged/final/terminal waits',()=>{
 assert.equal(requiredCases.length,6);
 for(const [size,rate]of requiredCases){const f=fixture(size,rate),s=collectFinal(f);assert.equal(s.passed,true);assert.equal(s.waits.length,102);assert.equal(s.metrics.eventToDOMp95,29);assert.equal(s.waits[100].name,'assistant.completed');assert.equal(s.waits[101].name,'run.completed');assert.equal(f.inputs[99].prefix_utf16,size);}
});
test('preprocessing is included, not rebased at renderer event_received',()=>{
 const f=fixture();for(const i of f.inputs)i.arrival_at-=60;const s=collectFinal(f);assert.equal(s.metrics.eventToDOMp95,89);assert.equal(s.passed,false);
});
test('missing/duplicate wire bindings and incorrect exact cursor fail closed',()=>{
 for(const mutate of [f=>f.inputs.pop(),f=>f.u01Samples.pop(),f=>f.inputs[0].event_ids=[],f=>f.inputs[0].event_ids=[2],f=>f.observations.find(o=>o.phase==='patch_end').prefix_end_utf16++,f=>f.observations.find(o=>o.phase==='patch_end').through_event_id=1]){const f=fixture();mutate(f);assert.equal(collectFinal(f).passed,false);}
});
test('missing native frame, multiple patches/frame, callback overrun and drops fail',()=>{
 for(const mutate of [f=>delete f.observations.find(o=>o.phase==='patch_end').raf_timestamp,f=>{for(const o of f.observations.filter(o=>o.phase==='patch_end'))o.frame_id=o.raf_timestamp=1;},f=>f.active.samples[0].activeCallbackMs=9,f=>f.active.dropped++]){const f=fixture();mutate(f);assert.equal(collectFinal(f).passed,false);}
});

test('native scroll overhead and U01 preprocessing count toward inclusive 8ms budget',()=>{
 const f=fixture();f.active.samples=[{activeCallbackMs:6,observationIndex:0,after:{observationIndex:f.observations.length}}];
 assert.equal(collectFinal(f).passed,false);
 const g=fixture();g.u01Samples=g.inputs.map(i=>({wire_seq:i.wire_seq,duration_ms:5}));
 assert.equal(collectFinal(g).passed,false);
});
