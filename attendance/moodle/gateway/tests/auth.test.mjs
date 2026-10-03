import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, stat, access, writeFile, symlink } from 'node:fs/promises';
import { baseUrl, cookie, secret, sesskey, privateFixture, implementation } from './fixtures/transport/helpers.mjs';
function browser(cookies, identity = {userid:42,sesskey}) {
  const seen = {closed:false};
  const context = {cookies:async () => cookies,newPage:async () => ({goto:async url => {seen.url=url;},url:()=>seen.url,evaluate:async () => identity}),close:async () => {seen.closed=true;}};
  return {seen,contextFactory:async profile => {seen.profile=profile;return context;}};
}
test('bootstrap exports only application cookies with scope, private mode and closes browser',async t => {
  const bootstrap = await implementation('auth','bootstrap');
  const {dir} = await privateFixture(t);
  const outRef = `${dir}/export.json`;
  const app = cookie({domain:'.example.test',hostOnly:undefined,path:'/my',expires:4102444800});
  const fake = browser([app,cookie({name:'okta',domain:'.okta.example.test'}),cookie({expires:1}),cookie({name:'MoodleSession',path:'/outside'})]);
  const ref = await bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef,contextFactory:fake.contextFactory});
  assert.equal(ref,outRef);
  const exported = JSON.parse(await readFile(ref,'utf8'));
  assert.equal(exported.origin,baseUrl);assert.equal(exported.userid,42);assert.equal(exported.sesskey,sesskey);
  assert.equal(exported.cookies.length,2);
  assert.deepEqual(exported.cookies[0],{...app,hostOnly:false});
  assert.equal((await stat(ref)).mode & 0o777,0o600);
  assert.ok(fake.seen.closed);assert.equal(fake.seen.profile,`${dir}/profile`);
});
for (const identity of [{userid:0,sesskey},{userid:42,sesskey:null},{userid:42,sesskey,loginRequired:true}]) {
  test(`bootstrap rejects absent/invalid logged-in identity ${JSON.stringify(identity).replace(sesskey,'[redacted]')}`,async t => {
    const bootstrap = await implementation('auth','bootstrap');const {dir} = await privateFixture(t);const fake = browser([cookie()],identity);const outRef=`${dir}/absent.json`;
    await assert.rejects(bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef,contextFactory:fake.contextFactory}),error => !error.message.includes(sesskey) && !error.message.includes(secret));
    await assert.rejects(access(outRef));assert.ok(fake.seen.closed);
  });
}
test('bootstrap failure sanitizes browser exceptions and still closes context',async t => {
  const bootstrap = await implementation('auth','bootstrap');const {dir} = await privateFixture(t);const fake=browser([cookie()]);
  fake.contextFactory = async () => ({newPage:async () => {throw Error(`${secret} ${sesskey}`);},close:async () => {fake.seen.closed=true;}});
  await assert.rejects(bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef:`${dir}/failed.json`,contextFactory:fake.contextFactory}),error => !error.message.includes(secret) && !error.message.includes(sesskey));
  assert.ok(fake.seen.closed);
});
test('bootstrap atomically replaces output without following a symlink',async t => {
  const bootstrap=await implementation('auth','bootstrap');const {dir}=await privateFixture(t);const target=`${dir}/untouched`;const outRef=`${dir}/link`;
  await writeFile(target,'do not change');await symlink(target,outRef);const fake=browser([cookie()]);
  await bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef,contextFactory:fake.contextFactory});
  assert.equal(await readFile(target,'utf8'),'do not change');assert.equal((await stat(outRef)).mode & 0o777,0o600);
});
test('bootstrap refuses identity obtained after navigation to another origin',async t => {
  const bootstrap=await implementation('auth','bootstrap');const {dir}=await privateFixture(t);const outRef=`${dir}/foreign.json`;let closed=false;
  const contextFactory=async()=>({newPage:async()=>({goto:async()=>{},url:()=> 'https://id.example.test/',evaluate:async()=>({userid:42,sesskey})}),cookies:async()=>[cookie()],close:async()=>{closed=true;}});
  await assert.rejects(bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef,contextFactory}));await assert.rejects(access(outRef));assert.ok(closed);
});
test('bootstrap never emits session values through console',async t => {
  const bootstrap=await implementation('auth','bootstrap');const {dir}=await privateFixture(t);const fake=browser([cookie()]);const messages=[];const original={log:console.log,warn:console.warn,error:console.error};
  try {for(const method of Object.keys(original)) console[method]=(...args)=>messages.push(args.join(' '));await bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef:`${dir}/silent.json`,contextFactory:fake.contextFactory});}
  finally {Object.assign(console,original);}
  assert.ok(!messages.join('\n').includes(secret));assert.ok(!messages.join('\n').includes(sesskey));
});
