import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { GatewayResult, CapabilityRecord, PROTOCOL_VERSION } from '../contracts.mjs';
import { implementation, privateFixture, baseUrl, html, json, identityHTML, secret, sesskey, sequence } from './fixtures/transport/helpers.mjs';
const request=(operation='probe',params={})=>({protocol_version:PROTOCOL_VERSION,request_id:'synthetic-request',operation,params});
function check(value,outcome) {assert.deepEqual(GatewayResult(value),value);assert.equal(value.outcome,outcome);assert.ok(!JSON.stringify(value).includes(secret));assert.ok(!JSON.stringify(value).includes(sesskey));}
test('probe uses host-bound auth and returns verified identity',async t => {const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:false,data:{userid:42}}])],seen)});check(value,'ok');assert.equal(value.request_id,'synthetic-request');assert.equal(value.data.userid,42);assert.equal(seen.length,2);assert.equal(value.data.capabilities.length,2);for(const record of value.data.capabilities)assert.deepEqual(CapabilityRecord(record),record);});
for(const operation of ['catalog','read','bundle','changes']) test(`${operation} explicitly unavailable until its package connects`,async ()=>{const handleRequest=await implementation('cli','handleRequest');const value=await handleRequest(request(operation));check(value,'unavailable');assert.equal(value.error.code,'operation_unavailable');});
for(const bad of [request('arbitrary'),{...request(),protocol_version:'future/v2'},{...request(),request_id:''},{...request(),params:null}]) test(`rejects invalid protocol request ${JSON.stringify(bad)}`,async ()=>{const handleRequest=await implementation('cli','handleRequest');check(await handleRequest(bad),'denied');});
test('probe refuses model-supplied credential/path/origin bindings',async t => {const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];check(await handleRequest(request('probe',{authStateRef:ref,baseUrl:'https://evil.example.test'}),{authStateRef:ref,baseUrl,fetchImpl:sequence([],seen)}),'denied');assert.equal(seen.length,0);});
test('probe without host auth is login_required',async ()=>{const handleRequest=await implementation('cli','handleRequest');check(await handleRequest(request()),'login_required');});
async function run(input,env={}) {
  return new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,[fileURLToPath(new URL('../cli.mjs',import.meta.url))],{env:{PATH:process.env.PATH,...env},stdio:['pipe','pipe','pipe']});let stdout='',stderr='';child.stdout.on('data',data=>stdout+=data);child.stderr.on('data',data=>stderr+=data);child.on('error',reject);child.on('close',code=>resolve({code,stdout,stderr}));child.stdin.end(input);
  });
}
test('actual CLI outputs exactly one GatewayResult line and never logs input secrets',async ()=>{await implementation('cli','handleRequest');const output=await run(JSON.stringify(request('read',{cookie:secret,sesskey}))+'\n'+JSON.stringify(request())+'\n');assert.equal(output.code,0);assert.equal(output.stdout.trim().split('\n').length,1);check(JSON.parse(output.stdout),'unavailable');assert.equal(output.stderr,'');});
for(const input of ['not json SYNTHETIC_COOKIE_DO_NOT_LOG\n','',JSON.stringify({...request(),protocol_version:'unknown'})+'\n']) test(`actual CLI rejects malformed input ${input.slice(0,12)}`,async ()=>{await implementation('cli','handleRequest');const output=await run(input);check(JSON.parse(output.stdout),'denied');assert.equal(output.stderr,'');});

for(const payload of [[{error:true,exception:{errorcode:'servicenotavailable',message:secret}}],{errorcode:'servicenotavailable',message:sesskey}]) {
  test(`RW-G1 probe records unsupported site info ${Array.isArray(payload)?'batch':'top-level'} without failing HTML identity`,async t=>{
    const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];
    const content='<body><div data-userid="42"></div><a href="/user/profile.php?id=42">Profile</a></body>';
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(content),json(payload)],seen)});
    check(value,'ok');assert.equal(value.data.userid,42);assert.equal(seen.length,2);
    const record=value.data.capabilities.find(record=>record.function_or_route==='core_webservice_get_site_info');assert.deepEqual(CapabilityRecord(record),record);assert.equal(record.outcome,'unsupported');assert.equal(record.transport,'ajax');assert.ok(record.observed_at);assert.equal(record.evidence_ref,null);
  });
}
test('RW-G1 probe does not call AJAX or report mismatch when HTML identity unresolved',async t=>{
  const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];
  const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html('<body>Dashboard</body>')],seen)});
  check(value,'unavailable');assert.equal(value.error.code,'identity_unresolved');assert.equal(seen.length,1);
});
test('RW-G1 probe preserves AJAX invalid session and confirmed account mismatch',async t=>{
  const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);
  for(const [payload,outcome,code] of [[[{error:true,exception:{errorcode:'invalidsesskey'}}],'login_required','session_invalid'],[[{error:false,data:{userid:43}}],'denied','account_mismatch']]) {
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json(payload)])});check(value,outcome);assert.equal(value.error.code,code);
  }
});
test('RW-G1 repeated transport probes retry unsupported capability instead of caching permanently',async t=>{
  const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t);const seen=[];
  const client=createTransport({authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:true,exception:{errorcode:'servicenotavailable'}}]),html(identityHTML),json([{error:false,data:{userid:42}}])],seen)});
  assert.equal(typeof client.probe,'function');const first=await client.probe();const second=await client.probe();check(first,'ok');check(second,'ok');assert.equal(first.data.capabilities[1].outcome,'unsupported');assert.equal(second.data.capabilities[1].outcome,'supported');assert.equal(seen.length,4);
});
for(const [errorcode,expected] of [['nopermissions','denied'],['temporaryservicefailure','transient']]) {
  test(`RW-G1 site-info ${errorcode} is recorded as ${expected}, not unsupported`,async t=>{
    const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:true,exception:{errorcode}}])])});
    check(value,'ok');assert.equal(value.data.capabilities[1].outcome,expected);
  });
}
