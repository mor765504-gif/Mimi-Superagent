import test from 'node:test';
import assert from 'node:assert/strict';
import {synthetic,privateDir,ref,pdf,hash} from './fixtures/cli/synthetic.mjs';
import {privateFixture,baseUrl} from './fixtures/transport/helpers.mjs';
import {utimes} from 'node:fs/promises';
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
