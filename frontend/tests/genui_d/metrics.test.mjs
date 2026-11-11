import test from 'node:test';
import assert from 'node:assert/strict';
import {createMetrics} from './metrics.mjs';
test('all merged events contribute their own wait',()=>{
  const m=createMetrics();
  m.observe({phase:'event_received',event_id:1,at:0});
  m.observe({phase:'event_received',event_id:2,at:10});
  const job={job_id:1,presentation_key:'p',content_generation:0};
  for(const [phase,at] of [['parse_start',11],['parse_end',12],['patch_start',13],['patch_end',20]]) m.observe({...job,phase,at,event_ids:[1,2]});
  const s=m.summary();assert.deepEqual(s.eventWaitMs,[20,10]);assert.equal(s.eventToDOMp95,20);assert.equal(s.parsePlusPatchP95,8);assert.equal(s.coverageComplete,true);
});
test('missing commits and unmatched spans cannot become complete',()=>{
  const m=createMetrics();m.observe({phase:'event_received',event_id:1,at:1});m.observe({phase:'patch_end',at:2});
  assert.equal(m.summary().coverageComplete,false);assert.equal(m.summary().uncommittedEvents,1);
});
test('bounded collector reports dropped samples',()=>{
  const m=createMetrics({limit:1});m.observe({phase:'event_received',event_id:1,at:0});m.observe({phase:'patch_end',at:1});
  assert.equal(m.summary().dropped,1);assert.equal(m.summary().coverageComplete,false);
});
test('full final may advance generation within one measured job',()=>{
 const m=createMetrics();m.observe({phase:'event_received',event_id:1,at:0});
 m.observe({phase:'parse_start',at:1,presentation_key:'p',content_generation:0,job_id:1});
 m.observe({phase:'parse_end',at:2,presentation_key:'p',content_generation:1,job_id:1});
 m.observe({phase:'patch_start',at:3,presentation_key:'p',content_generation:1,job_id:1});
 m.observe({phase:'patch_end',at:4,presentation_key:'p',content_generation:1,job_id:1,event_ids:[1]});
 assert.equal(m.summary().coverageComplete,true);
});
test('canceled prefix work retains all received waits until replacement commit',()=>{
 const m=createMetrics(),key={presentation_key:'p'};
 m.observe({...key,phase:'event_received',event_id:1,at:0});
 m.observe({...key,phase:'parse_start',job_id:1,at:1});
 m.observe({...key,phase:'active_slice',job_id:1,duration_ms:2,at:3});
 m.observe({...key,phase:'job_cancelled',job_id:1,reason:'final_replacement',at:5});
 m.observe({...key,phase:'event_received',event_id:2,at:10});
 m.observe({...key,phase:'parse_start',job_id:2,at:1000});
 m.observe({...key,phase:'active_slice',job_id:2,duration_ms:1,at:1001});
 m.observe({...key,phase:'parse_end',job_id:2,at:1001});
 m.observe({...key,phase:'patch_start',job_id:2,at:1002});
 m.observe({...key,phase:'active_slice',job_id:2,duration_ms:2,at:1004});
 m.observe({...key,phase:'patch_end',job_id:2,at:1004,event_ids:[1,2],render_event_cursor:2});
 const s=m.summary();assert.deepEqual(s.eventWaitMs,[1004,994]);assert.equal(s.activeJobSumP95,3);assert.equal(s.coverageComplete,true);assert.equal(s.cancelledJobs.length,1);
});
test('post-prefix events cannot be reported as committed by that prefix',()=>{
 const m=createMetrics();m.observe({phase:'event_received',event_id:2,at:0});
 m.observe({phase:'patch_start',at:1});m.observe({phase:'patch_end',at:2,event_ids:[2],render_event_cursor:1});
 assert.equal(m.summary().coverageComplete,false);assert.ok(m.summary().errors.includes('commit exceeds prefix cursor'));
});
