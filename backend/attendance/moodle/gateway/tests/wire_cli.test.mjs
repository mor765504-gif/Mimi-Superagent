import test from 'node:test';
import assert from 'node:assert/strict';
import {synthetic,privateDir,ref,pdf,hash} from './fixtures/cli/synthetic.mjs';
import {privateFixture,baseUrl} from './fixtures/transport/helpers.mjs';
import {utimes} from 'node:fs/promises';
import {readStagedEvidence} from '../files.mjs';
const req=(operation,params)=>({protocol_version:'moodle-gateway/v1',request_id:'wire-request',operation,params});
async function call(r,h) {return (await import('../wire_cli.mjs')).handleWireRequest(r,h);}
test('Python search parameters become a scoped catalog and preserve query resolution',async()=>{
  const s=synthetic();const value=await call(req('catalog',{query:'A2',scope:null,freshness:'current'}),s.host);
  assert.equal(value.outcome,'ok');assert.ok(value.data.catalog.length>0);assert.equal(value.request_id,'wire-request');
  const resolved=await call(req('catalog',{query:'MGM3782 A2',resolve:true,freshness:'current'}),s.host);
  assert.equal(resolved.outcome,'ok');assert.equal(resolved.data.candidates.length,1);assert.equal(resolved.data.candidates[0].object_ref.kind,'assignment');
});
test('Python bundle exposes actual Bundle and verified original sidecars for Core adoption',async t=>{
  const s=synthetic(),exportDir=await privateDir(t);
  const value=await call(req('bundle',{object_ref:ref('assignment',101),query:null,include_personal:false,freshness:'current'}),{...s.host,exportDir});
  assert.equal(value.outcome,'ok');assert.equal(value.data.bundle.assignment_ref.kind,'assignment');
  assert.ok(value.data.originals.some(o=>o.sha256===hash(pdf)&&o.size===pdf.length));
});
test('assignment refs returned by search are readable through existing G3 without personal feedback',async t=>{
  const s=synthetic(),exportDir=await privateDir(t);
  const value=await call(req('read',{object_ref:ref('assignment',101),freshness:'current'}),{...s.host,exportDir});
  assert.equal(value.outcome,'ok');assert.equal(value.data.object_ref.kind,'assignment');
  assert.match(JSON.stringify(value.data.content),/Verbatim synthetic assignment requirements/);
  assert.ok(!JSON.stringify(value).includes('Synthetic private feedback'));
});
test('changes invokes G5 with receipt-backed checkpoint, expiry never becomes empty',async()=>{
  const s=synthetic(),ajax=s.host.transport.ajax;s.host.transport.ajax=async calls=>calls[0].methodname==='core_course_get_updates_since'?calls.map(()=>({protocol_version:'moodle-gateway/v1',request_id:'fake',outcome:'login_required',data:null,coverage_gaps:[],evidence:[],error:{code:'session_expired',message:'login required'}})):ajax(calls);
  const value=await call(req('changes',{scope:null,freshness:'current'}),s.host);
  assert.equal(value.outcome,'login_required');
});
test('wire search classifies stale session as login_required before catalog aggregation',async t=>{
  const {ref:authStateRef}=await privateFixture(t);await utimes(authStateRef,1,1);let calls=0;
  const value=await call(req('catalog',{query:'A2',scope:null,freshness:'current'}),{
    authStateRef,baseUrl,site_ref:baseUrl,account_ref:'42',policy:{authMaxAgeMs:1200000,expectedUserid:42},
    fetchImpl:async()=>{calls++;throw Error('no network');}});
  assert.equal(value.outcome,'login_required');assert.equal(calls,0);
});
test('G5 changes reads assignment content with adoption sidecars and only proposes checkpoint',async t=>{
  const s=synthetic(),exportDir=await privateDir(t),ajax=s.host.transport.ajax;
  s.host.transport.ajax=async calls=>calls[0].methodname==='core_course_get_updates_since'?calls.map(()=>({protocol_version:'moodle-gateway/v1',request_id:'fake',outcome:'ok',data:{instances:[]},coverage_gaps:[],evidence:[],error:null})):ajax(calls);
  const value=await call(req('changes',{scope:null,freshness:'force'}),{...s.host,exportDir});
  assert.equal(value.outcome,'ok');assert.ok(value.data.changes.some(c=>c.surface==='assignment'));
  assert.ok(value.data.originals.some(o=>o.sha256===hash(pdf)));
  assert.ok(Object.keys(value.data.proposed_checkpoint).length>0);
});
const datedHtml='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> <time datetime="2026-10-15T04:00:00Z">15 October 2026</time></div><p>Verbatim synthetic assignment requirements.</p></div>';
test('N1 exact CMID and independent instance read retain real dated snapshot byte metadata',async t=>{
  for(const requested of [ref('course_module',71),ref('assignment',101)]) {
    const s=synthetic(),exportDir=await privateDir(t);s.object.html=datedHtml;
    const value=await call(req('read',{object_ref:requested,freshness:'current'}),{...s.host,exportDir});
    assert.equal(value.outcome,'ok');assert.deepEqual(value.data.object_ref,requested);
    assert.deepEqual(value.data.content.assignment_ref,ref('assignment',101));
    const dates=value.data.content.components.find(c=>c.name==='dates');
    assert.equal(dates.data.due.value,'2026-10-15T04:00:00Z');assert.ok(dates.evidence_refs.length);
    for(const ev of dates.evidence_refs) {
      assert.equal(ev.kind,'web_snapshot');assert.equal(ev.mime,'text/html');
      assert.deepEqual(ev.source_ref,requested);assert.equal(ev.cmid,71);assert.equal(ev.module_instance_id,101);
      const bytes=await readStagedEvidence(ev),meta=value.data.originals.find(m=>m.sha256===ev.sha256);
      assert.deepEqual(meta,{staging_ref:ev.blob_ref,sha256:hash(bytes),size:bytes.length});
      assert.match(bytes.toString(),/2026-10-15T04:00:00Z/);
    }
    assert.ok(value.data.originals.some(m=>m.sha256===hash(pdf)&&m.size===pdf.length));
  }
});
test('N1 unknown foreign and type-confused CMID identities refuse without object fetch',async()=>{
  for(const requested of [ref('course_module',999),ref('course_module',71,42),
    {...ref('course_module',71),site_ref:'foreign-site'},{...ref('course_module',71),account_ref:'foreign-account'},
    ref('course_module','71'),ref('course_module',71,'41')]) {
    const s=synthetic(),value=await call(req('read',{object_ref:requested,freshness:'current'}),s.host);
    assert.equal(value.outcome,'denied');assert.ok(!s.calls.some(c=>c.route==='object'));
  }
});
test('N1 duplicate CMID catalog identity is refused by existing native parser and unique guard',async()=>{
  const s=synthetic(),ajax=s.host.transport.ajax;
  s.host.transport.ajax=async calls=>{
    const values=await ajax(calls);
    for(const value of values)if(value.data?.cm)value.data.cm.push({...value.data.cm[0],instance:999});
    return values;
  };
  const value=await call(req('read',{object_ref:ref('course_module',71),freshness:'current'}),s.host);
  assert.equal(value.outcome,'denied');assert.ok(!s.calls.some(c=>c.route==='object'));
});
test('N1 other catalogued G2 modules retain their existing result',async()=>{
  const s=synthetic({lti:true}),requested=ref('course_module',72);
  const {handleRequest}=await import('../cli.mjs');
  const expected=await handleRequest(req('read',{object_ref:requested}),s.host);
  assert.deepEqual(await call(req('read',{object_ref:requested,freshness:'current'}),s.host),expected);
});
