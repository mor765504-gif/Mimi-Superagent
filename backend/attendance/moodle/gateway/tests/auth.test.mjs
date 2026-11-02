import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, stat, access, writeFile, symlink, mkdir, readdir } from 'node:fs/promises';
import { baseUrl, cookie, secret, sesskey, privateFixture, implementation } from './fixtures/transport/helpers.mjs';
import { identityCases, liveBrowser } from './fixtures/transport/dom.mjs';
function browser(cookies, identity = {userid:42,sesskey}) {
  const seen = {closed:false};
  const context = {cookies:async () => cookies,newPage:async () => ({goto:async url => {seen.url=url;},url:()=>seen.url,evaluate:async () => ({...identity,bodyUserid:String(identity.userid)})}),close:async () => {seen.closed=true;}};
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

for(const sources of identityCases) {
  test(`RW-G1 bootstrapFromContext ${sources.name} executes DOM callback`,async t=>{
    const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);
    const fake=liveBrowser(sources);const outRef=`${dir}/live.json`;
    if(sources.expected===null) {
      await assert.rejects(bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}));await assert.rejects(access(outRef));
    } else {
      assert.equal(await bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}),outRef);
      const exported=JSON.parse(await readFile(outRef,'utf8'));assert.equal(exported.userid,sources.expected);assert.equal(exported.sesskey,sesskey);assert.equal(exported.cookies.length,1);assert.equal((await stat(outRef)).mode&0o777,0o600);
    }
    assert.equal(fake.seen.evaluations,1);assert.deepEqual(fake.seen.navigations,[]);assert.equal(fake.seen.newPages,0);assert.equal(fake.seen.closed,false);
  });
}
test('RW-G1 bootstrapFromContext reuses logged-in page when page omitted',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser();
  await bootstrapFromContext({context:fake.context,baseUrl,outRef:`${dir}/reused.json`});assert.equal(fake.seen.newPages,0);assert.deepEqual(fake.seen.navigations,[]);assert.equal(fake.seen.closed,false);
});
test('RW-G1 legacy bootstrap uses same DOM rules and closes its owned context',async t=>{
  const bootstrap=await implementation('auth','bootstrap');const {dir}=await privateFixture(t);const fake=liveBrowser();
  const ref=await bootstrap({profileDir:`${dir}/profile`,baseUrl,outRef:`${dir}/legacy.json`,contextFactory:async()=>fake.context});
  assert.equal(JSON.parse(await readFile(ref,'utf8')).userid,42);assert.equal(fake.seen.closed,true);
});
for(const options of [{url:'https://id.example.test/'},{loginRequired:true},{sesskey:null},{cookies:[]}]) {
  test(`RW-G1 live context rejects invalid login ${JSON.stringify(options)}`,async t=>{
    const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser(undefined,options);const outRef=`${dir}/rejected.json`;
    await assert.rejects(bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}));await assert.rejects(access(outRef));assert.equal(fake.seen.closed,false);assert.deepEqual(fake.seen.navigations,[]);
  });
}
test('RW-G1 live export sanitizes errors, keeps caller context and prior file, emits no console output',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser();const outRef=`${dir}/existing.json`;await writeFile(outRef,'prior');
  fake.page.evaluate=async()=>{throw Error(`${secret} ${sesskey}`);};const messages=[];const original={log:console.log,warn:console.warn,error:console.error};
  try {for(const method of Object.keys(original))console[method]=(...args)=>messages.push(args);await assert.rejects(bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}),error=>!error.message.includes(secret)&&!error.message.includes(sesskey));}
  finally {Object.assign(console,original);}
  assert.equal(await readFile(outRef,'utf8'),'prior');assert.equal(fake.seen.closed,false);assert.deepEqual(messages,[]);
});
test('RW-G1 absent same-origin page navigates only within caller context',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser();fake.context.pages=()=>[];
  await bootstrapFromContext({context:fake.context,baseUrl,outRef:`${dir}/new-page.json`});assert.equal(fake.seen.newPages,1);assert.deepEqual(fake.seen.navigations,[`${baseUrl}/my/`]);assert.equal(fake.seen.closed,false);
});
test('RW-G1 failed atomic output removes temporary state and leaves caller context open',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser();const outRef=`${dir}/blocked`;await mkdir(outRef);
  await assert.rejects(bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}));assert.equal(fake.seen.closed,false);assert.deepEqual((await readdir(dir)).sort(),['auth.json','blocked']);
});
test('RW-G1 origin change during DOM inspection is rejected without state export',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const {dir}=await privateFixture(t);const fake=liveBrowser();const evaluate=fake.page.evaluate;
  fake.page.evaluate=async callback=>{const sources=await evaluate(callback);fake.page.url=()=> 'https://id.example.test/';return sources;};const outRef=`${dir}/raced.json`;
  await assert.rejects(bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef}));await assert.rejects(access(outRef));assert.equal(fake.seen.closed,false);
});
