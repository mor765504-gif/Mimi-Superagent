import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile,stat,writeFile,access} from 'node:fs/promises';
import {privateFixture,baseUrl,cookie,sesskey} from './fixtures/transport/helpers.mjs';
import {liveBrowser} from './fixtures/transport/dom.mjs';
import {utimes} from 'node:fs/promises';
import {createTransport} from '../transport.mjs';
async function refreshGatewaySession(args) {return (await import('../session_export.mjs')).refreshGatewaySession(args);}

test('refresh exports minimal private state atomically without navigation or closing context',async t=>{
  const {dir}=await privateFixture(t),fake=liveBrowser(),outRef=`${dir}/wire.json`;
  await writeFile(outRef,'old');const old=(await stat(outRef)).ino;
  const observations=[];
  assert.equal(await refreshGatewaySession({context:fake.context,page:fake.page,baseUrl,outRef,loginMonitor:{observe:async(...a)=>observations.push(a)}}),'ok');
  const state=JSON.parse(await readFile(outRef));
  assert.deepEqual(Object.keys(state).sort(),['cookies','origin','sesskey','userid','version']);
  assert.equal(state.cookies.length,1);assert.equal(state.cookies[0].name,'MoodleSession');
  assert.equal((await stat(outRef)).mode&0o777,0o600);assert.notEqual((await stat(outRef)).ino,old);
  assert.deepEqual(fake.seen.navigations,[]);assert.equal(fake.seen.closed,false);
});
test('wire auth age and pinned userid are checked before any HTTP call',async t=>{
  const {ref}=await privateFixture(t);let fetches=0;
  const fetchImpl=async()=>{fetches++;throw Error('must not fetch');};
  await utimes(ref,1,1);
  const expired=await createTransport({authStateRef:ref,baseUrl,fetchImpl,policy:{authMaxAgeMs:1200000}}).read('catalog');
  assert.equal(expired.outcome,'login_required');assert.equal(fetches,0);
  await utimes(ref,new Date(),new Date());
  const mismatch=await createTransport({authStateRef:ref,baseUrl,fetchImpl,policy:{expectedUserid:43}}).read('catalog');
  assert.equal(mismatch.outcome,'denied');assert.equal(fetches,0);
});
test('expired cookies invalidate export without touching collector login monitor, no new page or navigation',async t=>{
  const {dir}=await privateFixture(t),fake=liveBrowser(undefined,{cookies:[cookie({expires:1})]}),outRef=`${dir}/wire.json`;
  await writeFile(outRef,'old');const seen=[];
  assert.equal(await refreshGatewaySession({context:fake.context,page:fake.page,baseUrl,outRef,loginMonitor:{observe:async(...a)=>seen.push(a)}}),'login_required');
  await assert.rejects(access(outRef));assert.deepEqual(seen,[]);
  assert.deepEqual(fake.seen.navigations,[]);assert.equal(fake.seen.newPages,0);
});
test('missing Moodle page never navigates to login and secret exceptions do not escape',async t=>{
  const {dir}=await privateFixture(t),fake=liveBrowser();fake.context.pages=()=>[];
  assert.equal(await refreshGatewaySession({context:fake.context,baseUrl,outRef:`${dir}/wire.json`}),'login_required');
  assert.equal(fake.seen.newPages,0);
  fake.page.evaluate=async()=>{throw Error(sesskey);};
  assert.equal(await refreshGatewaySession({context:fake.context,page:fake.page,baseUrl,outRef:`${dir}/wire.json`}),'unavailable');
});

test('indeterminate auth or export error deletes stale file without login observation',async t=>{
  const {dir}=await privateFixture(t),fake=liveBrowser(),outRef=`${dir}/wire.json`,seen=[];
  await writeFile(outRef,'stale');
  fake.page.evaluate=async()=>{throw Error('synthetic export error');};
  assert.equal(await refreshGatewaySession({context:fake.context,page:fake.page,baseUrl,outRef,loginMonitor:{observe:async(...args)=>seen.push(args)}}),'unavailable');
  await assert.rejects(access(outRef));assert.deepEqual(seen,[]);
});
