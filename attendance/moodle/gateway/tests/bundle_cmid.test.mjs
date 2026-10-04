import test from 'node:test';
import assert from 'node:assert/strict';
import {handleWireRequest} from '../wire_cli.mjs';
import {readStagedEvidence} from '../files.mjs';
import {syntheticA2,assignment,name,pdf,hash,privateDir} from './fixtures/cli/cmid_a2.mjs';
const req=params=>({protocol_version:'moodle-gateway/v1',request_id:'cmid-a2',operation:'bundle',params});
for(const query of [false,true])test(`R5 A2 cmid bundle with original and 5x5 ranges; query=${query}`,async t=>{
  const s=await syntheticA2(),exportDir=await privateDir(t);
  const found=await handleWireRequest({...req({}),operation:'catalog',params:{query:'MGM3782 Assessment 2'}},s.host);
  assert.equal(found.data.catalog[0].name,name);assert.deepEqual(found.data.catalog[0].object_ref,assignment);
  const value=await handleWireRequest(req(query?{query:'MGM3782 Assessment 2'}:{object_ref:assignment}),{...s.host,exportDir});
  assert.equal(value.outcome,'ok');assert.ok(value.data.bundle,'Core must receive a wire Bundle, not only a manifest');
  const b=value.data.bundle;assert.deepEqual(b.assignment_ref,assignment);
  assert.equal(b.identity_note,'module_instance_id_unresolved');assert.equal(b.coverage.complete_within_scope,true);
  assert.equal(b.rubric.kind,'rubric_ranges');assert.equal(b.rubric.criteria.length,5);
  assert.ok(b.rubric.criteria.every(c=>c.levels.length===5));
  assert.ok(b.evidence_refs.every(e=>e.cmid===5734372&&e.module_instance_id===null));
  assert.equal(b.attachments.length,1);assert.equal(b.attachments[0].sha256,hash(pdf));
  assert.deepEqual(await readStagedEvidence(b.attachments[0]),pdf);
  assert.ok(value.data.originals.some(o=>o.sha256===hash(pdf)&&o.size===pdf.length));
});
test('R5 non-assign cmid is rejected before any object read',async t=>{
  const s=await syntheticA2({module:'page'}),exportDir=await privateDir(t);
  const value=await handleWireRequest(req({object_ref:assignment}),{...s.host,exportDir});
  assert.equal(value.outcome,'denied');assert.equal(value.error.code,'assignment_reference_unresolved');
  assert.ok(!s.calls.some(c=>c.route==='object'));
});
test('R5 cmid query with assign plus lti preserves components and external handoff',async t=>{
  const s=await syntheticA2({lti:true}),exportDir=await privateDir(t);
  const value=await handleWireRequest(req({query:'MGM3782 Assessment 2'}),{...s.host,exportDir});
  assert.equal(value.outcome,'partial');assert.equal(value.data.resolution,'components');
  assert.equal(value.data.components.length,2);assert.equal(value.data.complete_within_scope,false);
  assert.equal(value.data.components.find(c=>c.module_type==='lti').status,'external_handoff');
  assert.equal(value.data.components.find(c=>c.module_type==='assign').manifest.assignment_ref.kind,'course_module');
});
