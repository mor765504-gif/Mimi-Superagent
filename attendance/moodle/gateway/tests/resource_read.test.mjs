import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {privateFixture} from './fixtures/transport/helpers.mjs';
import {privateDir} from './fixtures/cli/synthetic.mjs';
import {resourceHost,resourceRef,resourcePDF} from './fixtures/resource_host.mjs';
import {handleWireRequest} from '../wire_cli.mjs';
import {readStagedEvidence} from '../files.mjs';

const request={protocol_version:'moodle-gateway/v1',request_id:'resource-read',operation:'read',params:{object_ref:resourceRef,freshness:'current'}};
test('named resource read follows Moodle → pluginfile → approved CDN with no CDN cookie',async t=>{
  const {ref}=await privateFixture(t),s=resourceHost({authStateRef:ref});
  const value=await s.transport.read('resource',{id:71});
  assert.equal(value.outcome,'ok',JSON.stringify(value));assert.deepEqual(value.data.body,resourcePDF);
  assert.equal(s.seen.length,3);assert.ok(s.seen[0].options.headers.Cookie);
  assert.equal(s.seen[2].options.headers.Cookie,undefined);
  assert.ok(!JSON.stringify({...value,data:{...value.data,body:null,bytes:null}}).includes('SYNTHETIC_SIGNED_SECRET'));
});
for(const mode of ['redirect','wrapper'])test(`wire resource ${mode} stages original bytes and returns adoption metadata`,async t=>{
  const {ref}=await privateFixture(t),exportDir=await privateDir(t),s=resourceHost({authStateRef:ref,exportDir,mode});
  const value=await handleWireRequest(request,s.host);
  assert.equal(value.outcome,'ok',JSON.stringify(value));assert.equal(value.data.module_type,'resource');
  const ev=value.evidence.find(e=>e.kind==='original');assert.ok(ev,'original evidence required');
  assert.equal(ev.cmid,71);assert.equal(ev.module_instance_id,null);
  assert.equal(ev.sha256,createHash('sha256').update(resourcePDF).digest('hex'));
  assert.deepEqual(await readStagedEvidence(ev),resourcePDF);
  assert.ok(value.data.originals.some(o=>o.sha256===ev.sha256&&o.size===resourcePDF.length));
  assert.ok(!JSON.stringify(value).includes('SYNTHETIC_SIGNED_SECRET'));
});
for(const [mode,outcome,code] of [['login','login_required','login_redirect'],['forbidden','denied','http_forbidden'],['wrapper-login','login_required','login_redirect'],['wrapper-forbidden','denied','http_forbidden'],['external','denied','asset_redirect_host_not_allowed']])test(`resource ${mode} preserves refusal reason`,async t=>{
  const {ref}=await privateFixture(t),exportDir=await privateDir(t),s=resourceHost({authStateRef:ref,exportDir,mode});
  const value=await handleWireRequest(request,s.host);
  assert.equal(value.outcome,outcome,JSON.stringify(value));assert.equal(value.error.code,code);
  assert.ok(!s.seen.some(r=>r.url.includes('untrusted.example.test')));
});
