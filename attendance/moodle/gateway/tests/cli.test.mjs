import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { GatewayResult, PROTOCOL_VERSION } from '../contracts.mjs';
import { implementation, privateFixture, baseUrl, html, identityHTML, secret, sesskey, sequence } from './fixtures/transport/helpers.mjs';
const request=(operation='probe',params={})=>({protocol_version:PROTOCOL_VERSION,request_id:'synthetic-request',operation,params});
function check(value,outcome) {assert.deepEqual(GatewayResult(value),value);assert.equal(value.outcome,outcome);assert.ok(!JSON.stringify(value).includes(secret));assert.ok(!JSON.stringify(value).includes(sesskey));}
test('probe uses host-bound auth and returns verified identity',async t => {const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML)],seen)});check(value,'ok');assert.equal(value.request_id,'synthetic-request');assert.equal(value.data.userid,42);assert.equal(seen.length,1);});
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
