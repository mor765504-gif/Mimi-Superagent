import test from 'node:test';
import assert from 'node:assert/strict';
import { chmod, symlink, readFile } from 'node:fs/promises';
import { GatewayResult } from '../contracts.mjs';
import { baseUrl, cookie, secret, sesskey, privateFixture, implementation, json, html, identityHTML, loginHTML, sequence } from './fixtures/transport/helpers.mjs';
import { liveBrowser } from './fixtures/transport/dom.mjs';
async function transport(t,responses,overrides={},policy={}) {
  const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t,overrides);const seen=[];
  return {client:createTransport({authStateRef:ref,baseUrl,policy,fetchImpl:sequence(responses,seen)}),seen};
}
function result(value,outcome) { assert.deepEqual(GatewayResult(value),value);assert.equal(value.outcome,outcome);assert.ok(!JSON.stringify(value).includes(secret));assert.ok(!JSON.stringify(value).includes(sesskey));if(outcome!=='ok')assert.notEqual(value.outcome,'empty'); }
test('200 login HTML is login_required, never empty',async t => {const {client,seen}=await transport(t,[html(loginHTML)]);result(await client.read('identity',{}),'login_required');assert.equal(seen.length,1);});
test('successful identity strips session material and verifies userid',async t => {const {client,seen}=await transport(t,[html(identityHTML)]);const value=await client.read('identity',{});result(value,'ok');assert.equal(value.data.userid,42);assert.equal(seen[0].headers.Cookie,`MoodleSession=${secret}`);});
test('AJAX batch single denied item preserves other results',async t => {
  const {client}=await transport(t,[json([{error:false,data:{courses:[{id:7}]}},{error:true,exception:{errorcode:'nopermissions',message:`${secret} ${sesskey}`}}])]);
  const batch=await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}},{methodname:'core_course_get_contents',args:{courseid:8}}]);
  assert.equal(batch.length,2);result(batch[0],'ok');result(batch[1],'denied');assert.equal(batch[0].data.courses[0].id,7);
});
for(const body of [[{error:true,exception:{errorcode:'invalidsesskey',message:secret}}],{errorcode:'invalidsesskey',message:secret}]) {
  test(`invalidsesskey ${Array.isArray(body)?'batch':'top level'} is login_required without retries`,async t => {
    const {client,seen}=await transport(t,[json(body)]);const [value]=await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}}]);result(value,'login_required');assert.equal(seen.length,1);
  });
}
for(const status of [301,302,303,307,308]) {
  test(`manual ${status} same-origin redirect re-evaluates cookies`,async t => {
    const {client,seen}=await transport(t,[new Response(null,{status,headers:{location:'/my/'}}),html(identityHTML)],{cookies:[cookie({path:'/my'})]});
    result(await client.read('identity',{}),'ok');assert.equal(seen.length,2);assert.equal(seen[0].headers.Cookie,undefined);assert.equal(seen[1].headers.Cookie,`MoodleSession=${secret}`);
  });
}
test('five redirects accepted but sixth refused',async t => {
  const redirect=()=>new Response(null,{status:302,headers:{location:'/my/'}});
  const a=await transport(t,[...Array.from({length:5},redirect),html(identityHTML)]);result(await a.client.read('identity',{}),'ok');assert.equal(a.seen.length,6);
  const b=await transport(t,Array.from({length:6},redirect));result(await b.client.read('identity',{}),'unavailable');assert.equal(b.seen.length,6);
});
test('cross-origin redirect never carries Cookie, Authorization, sesskey or body',async t => {
  const {client,seen}=await transport(t,[new Response(null,{status:307,headers:{location:'https://external.example.test/resource'}}),html('External')],{wstoken:'SYNTHETIC_REST_TOKEN'});
  const [value]=await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}}]);result(value,'unavailable');
  for(const req of seen.filter(req=>req.url.startsWith('https://external'))) {assert.equal(req.headers.Cookie,undefined);assert.equal(req.headers.Authorization,undefined);assert.equal(req.body,undefined);assert.ok(!req.url.includes(sesskey));}
});
test('redirect to login/SSO ends as login_required without SSO requests',async t => {
  const {client,seen}=await transport(t,[new Response(null,{status:302,headers:{location:'https://id.example.test/oauth2/authorize?token=secret'}})]);
  result(await client.read('identity',{}),'login_required');assert.equal(seen.length,1);
});
test('non-HTTP and credential-bearing redirect targets rejected',async t => {
  for(const location of ['file:///etc/passwd','http://127.0.0.1/','https://user:pass@moodle.example.test/my/','https://external.example.test/?sesskey=secret']) {
    const {client,seen}=await transport(t,[new Response(null,{status:302,headers:{location}})]);result(await client.read('identity',{}),'unavailable');assert.equal(seen.length,1);
  }
});
test('expired Moodle session requires login before any request',async t => {const {client,seen}=await transport(t,[],{cookies:[cookie({expires:1})]});result(await client.read('identity',{}),'login_required');assert.equal(seen.length,0);});
for(const body of [{userid:43},[{error:false,data:{userid:43}}]]) {
  test(`account mismatch ${Array.isArray(body)?'AJAX':'read'} denied`,async t => {const {client,seen}=await transport(t,[json(body)]);const value=Array.isArray(body)?(await client.ajax([{methodname:'core_webservice_get_site_info',args:{}}]))[0]:await client.read('identity',{});result(value,'denied');assert.equal(seen.length,1);});
}
test('identity without positive account proof is unresolved, not mismatch',async t => {const {client}=await transport(t,[html('<h1>Dashboard</h1>')]);const value=await client.read('identity',{});result(value,'unavailable');assert.equal(value.error.code,'identity_unresolved');});
test('student record IDs within course data are not mistaken for current account identity',async t => {const {client}=await transport(t,[json([{error:false,data:[{userid:77,postid:2}]}])]);result((await client.ajax([{methodname:'mod_forum_get_discussion_posts',args:{discussionid:9}}]))[0],'ok');});
test('auth scope mismatch, insecure file and symlink all refuse HTTP',async t => {
  const createTransport=await implementation('transport','createTransport');const {dir,ref}=await privateFixture(t);const seen=[];
  for(const mode of ['origin','mode','symlink']) {
    let authStateRef=ref;if(mode==='mode')await chmod(ref,0o644);if(mode==='symlink'){await chmod(ref,0o600);authStateRef=`${dir}/link`;await symlink(ref,authStateRef);}
    const client=createTransport({authStateRef,baseUrl:mode==='origin'?'https://other.example.test':baseUrl,fetchImpl:sequence([],seen)});result(await client.read('identity',{}),mode==='origin'?'denied':'login_required');
  }
  assert.equal(seen.length,0);
});
test('route/function/argument whitelist rejects raw URLs and writes without HTTP',async t => {
  const {client,seen}=await transport(t,[]);
  result(await client.read('https://evil.example.test',{}),'denied');result(await client.read('course',{id:7,url:'https://evil.example.test'}),'denied');result(await client.read('course',{id:'7&sesskey=bad'}),'denied');
  result((await client.ajax([{methodname:'mod_assign_submit_for_grading',args:{}}]))[0],'denied');result(await client.rest('core_user_update_users',{}),'denied');assert.equal(seen.length,0);
});
test('allowed route resolves relative to Moodle install subdirectory',async t => {const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t);const seen=[];const client=createTransport({authStateRef:ref,baseUrl:`${baseUrl}/moodle/`,fetchImpl:sequence([html('<h1>Course</h1>')],seen)});result(await client.read('course',{id:7}),'ok');assert.equal(seen[0].url,`${baseUrl}/moodle/course/view.php?id=7`);});
for(const status of [401,403]) test(`HTTP ${status} is terminal`,async t => {const {client,seen}=await transport(t,[json({message:secret},status)]);result(await client.read('identity',{}),status===401?'login_required':'denied');assert.equal(seen.length,1);});
test('network and 5xx retry at most twice, redact exception',async t => {
  const {client,seen}=await transport(t,[Error(secret),json({},503),html(identityHTML)]);result(await client.read('identity',{}),'ok');assert.equal(seen.length,3);
  const failed=await transport(t,[Error(secret),Error(sesskey),Error(secret)]);result(await failed.client.read('identity',{}),'unavailable');assert.equal(failed.seen.length,3);
});
test('429 respects Retry-After seconds and HTTP date before bounded retry',async t => {
  for(const retryAfter of ['2',new Date(4000).toUTCString()]) {
    const waits=[];const {client,seen}=await transport(t,[json({},429,{'retry-after':retryAfter}),html(identityHTML)],{}, {now:()=>1000,sleep:async ms=>waits.push(ms)});
    result(await client.read('identity',{}),'ok');assert.deepEqual(waits,[retryAfter==='2'?2000:3000]);assert.equal(seen.length,2);
  }
});
test('Retry-After beyond timeout budget does not retry early',async t => {const {client,seen}=await transport(t,[json({},429,{'retry-after':'120'})]);result(await client.read('identity',{}),'unavailable');assert.equal(seen.length,1);});
test('timeout aborts even a fetch that ignores the signal',async t => {const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t);let signal;const client=createTransport({authStateRef:ref,baseUrl,policy:{timeoutMs:20},fetchImpl:async (_url,opts)=>{signal=opts.signal;return new Promise(()=>{});}});const start=Date.now();result(await client.read('identity',{}),'unavailable');assert.ok(signal.aborted);assert.ok(Date.now()-start<1000);});
test('timeout also bounds response body consumption',async t => {const {client}=await transport(t,[()=>({status:200,headers:new Headers({'content-type':'text/html'}),text:()=>new Promise(()=>{})})],{}, {timeoutMs:20});result(await client.read('identity',{}),'unavailable');});
test('malformed/missing AJAX items remain unavailable, never empty',async t => {for(const body of [[],[{error:false}],{unexpected:1}]) {const {client}=await transport(t,[json(body)]);result((await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}}]))[0],'unavailable');}});
test('Moodle JSON errors in HTTP 200 are not empty',async t => {const {client}=await transport(t,[json({exception:'moodle_exception',errorcode:'nopermissions',message:secret})]);result(await client.read('course',{id:7}),'denied');});
test('REST never substitutes sesskey for wstoken',async t => {const {client,seen}=await transport(t,[]);result(await client.rest('core_webservice_get_site_info',{}),'unavailable');assert.equal(seen.length,0);});
test('REST token remains in POST body and response token is redacted',async t => {const token='SYNTHETIC_REST_TOKEN';const {client,seen}=await transport(t,[json({userid:42,token})],{wstoken:token});const value=await client.rest('core_webservice_get_site_info',{});result(value,'ok');assert.ok(!JSON.stringify(value).includes(token));assert.ok(!seen[0].url.includes(token));assert.equal(new URLSearchParams(seen[0].body).get('wstoken'),token);});
test('Set-Cookie rotation respects domain/path/secure and cannot inject an external cookie',async t => {const {client,seen}=await transport(t,[new Response(null,{status:302,headers:{location:'/my/','set-cookie':'MoodleSession=SYNTHETIC_ROTATED; Path=/my/; Secure; HttpOnly'}}),html(identityHTML)]);result(await client.read('identity',{}),'ok');assert.ok(seen[1].headers.Cookie.includes('MoodleSession=SYNTHETIC_ROTATED'));});
test('jar enforces host-only, domain, path boundary, secure, expiry and origin',async () => {
  const CookieJar=await implementation('cookie_jar','CookieJar');const jar=new CookieJar({baseUrl,cookies:[cookie(),cookie({name:'domain',value:'D',domain:'.example.test',hostOnly:false}),cookie({name:'path',value:'P',path:'/course'}),cookie({name:'expired',expires:1}),cookie({name:'okta',domain:'.okta.example.test'})]});
  assert.equal(jar.header(`${baseUrl}/course/view.php`),`path=P; MoodleSession=${secret}; domain=D`);
  assert.equal(jar.header(`${baseUrl}/courses`),`MoodleSession=${secret}; domain=D`);assert.equal(jar.header('http://moodle.example.test/'), '');assert.equal(jar.header('https://sub.moodle.example.test/'),'');assert.equal(jar.header('https://external.example.test/'),'');
});
for(const status of [301,302,303,307,308]) test(`AJAX ${status} method/body conversion preserves redirect semantics`,async t=>{
  const {client,seen}=await transport(t,[new Response(null,{status,headers:{location:'/lib/ajax/service.php'}}),json([{error:false,data:{items:[1]}}])]);
  result((await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}}]))[0],'ok');
  assert.equal(seen[1].method,[307,308].includes(status)?'POST':'GET');assert.equal(seen[1].body,[307,308].includes(status)?seen[0].body:undefined);
});
test('multiple cookie rotations redact initial and intermediate secret values',async t=>{
  const rotated='SYNTHETIC_INTERMEDIATE_COOKIE';const final='SYNTHETIC_FINAL_COOKIE';
  const {client}=await transport(t,[new Response(null,{status:302,headers:{location:'/my/','set-cookie':`MoodleSession=${rotated}; Path=/; Secure`}}),new Response(null,{status:302,headers:{location:'/my/','set-cookie':`MoodleSession=${final}; Path=/; Secure`}}),html(identityHTML+`<p>${secret} ${rotated} ${final}</p>`)]);
  const value=await client.read('identity',{});result(value,'ok');assert.ok(!JSON.stringify(value).includes(rotated));assert.ok(!JSON.stringify(value).includes(final));
});
test('jar rejects unrelated Set-Cookie domains and applies Max-Age over Expires',async()=>{
  const CookieJar=await implementation('cookie_jar','CookieJar');const jar=new CookieJar({baseUrl,cookies:[cookie()],now:()=>100000});
  jar.absorb(baseUrl+'/',new Headers({'set-cookie':'other=OUTSIDE; Domain=external.example.test; Path=/; Secure'}));assert.equal(jar.header(baseUrl),`MoodleSession=${secret}`);
  jar.absorb(baseUrl+'/',new Headers({'set-cookie':'MoodleSession=NEW; Max-Age=0; Expires=Wed, 01 Jan 2100 00:00:00 GMT; Path=/; Secure'}));assert.equal(jar.header(baseUrl),'');
});
test('cross-origin redirect explicitly hands off without an external request',async t=>{const {client,seen}=await transport(t,[new Response(null,{status:302,headers:{location:'https://external.example.test/file'}})]);const value=await client.read('course',{id:7});result(value,'unavailable');assert.equal(value.error.code,'external_handoff');assert.equal(seen.length,1);});
test('bootstrap-returned reference feeds transport after browser close',async t=>{
  const bootstrap=await implementation('auth','bootstrap');const createTransport=await implementation('transport','createTransport');const {dir}=await privateFixture(t);let closed=false;
  const contextFactory=async()=>({newPage:async()=>({goto:async()=>{},url:()=>baseUrl+'/my/',evaluate:async()=>({bodyUserid:'42',sesskey})}),cookies:async()=>[cookie()],close:async()=>{closed=true;}});
  const authStateRef=await bootstrap({profileDir:dir+'/profile',baseUrl,outRef:dir+'/bootstrapped.json',contextFactory});
  const client=createTransport({authStateRef,baseUrl,fetchImpl:async()=>{assert.ok(closed);return html(identityHTML);}});result(await client.read('identity',{}),'ok');
});
test('identity probe returns only verified userid, not dashboard HTML or unrelated profile data',async t=>{const {client}=await transport(t,[html(identityHTML)]);const value=await client.read('identity',{});result(value,'ok');assert.deepEqual(value.data,{userid:42});});
test('AJAX authentication/permission errors in 5xx batch are terminal per item',async t=>{
  const {client,seen}=await transport(t,[json([{error:true,exception:{errorcode:'invalidsesskey'}},{error:true,exception:{errorcode:'nopermissions'}}],503)]);
  const batch=await client.ajax([{methodname:'core_course_get_contents',args:{courseid:7}},{methodname:'core_course_get_contents',args:{courseid:8}}]);result(batch[0],'login_required');result(batch[1],'denied');assert.equal(seen.length,1);
});

for (const [fixture,outcome,code] of [['monash','ok',null],['ambiguous','unavailable','identity_unresolved'],['conflicting-profile','unavailable','identity_unresolved'],['unresolved','unavailable','identity_unresolved']]) {
  test(`RW-G1 identity synthetic ${fixture} HTML`,async t=>{
    const content=await readFile(new URL(`./fixtures/transport/${fixture}.html`,import.meta.url),'utf8');
    const {client}=await transport(t,[html(content)]);const value=await client.read('identity');result(value,outcome);
    if(code) assert.equal(value.error.code,code);else assert.deepEqual(value.data,{userid:42});
  });
}
for (const [name,content,userid] of [
  ['body priority','<body data-userid="42"><div data-userid="43"></div><a href="/user/profile.php?id=43">Profile</a></body>',42],
  ['duplicate same IDs',"<body><div data-userid='42'></div><div data-userid=42></div><a href='/user/profile.php?course=1&amp;id=42'>Profile</a><a href='/user/profile.php?id=42'>Again</a></body>",42],
  ['no profile link','<body><div data-userid="42"></div></body>',42],
  ['multiple profile IDs','<body><div data-userid="42"></div><a href="/user/profile.php?id=42">A</a><a href="/user/profile.php?id=43">B</a></body>',null],
  ['profile only','<body><a href="/user/profile.php?id=42">Profile</a></body>',null],
  ['cfg only','<body><script>M.cfg = {"userid":42};</script></body>',null],
  ['invalid ID alongside valid','<body><div data-userid="42"></div><div data-userid="bad"></div></body>',null],
  ['comment and script are not attributes','<body><!-- <div data-userid="43"> --><script>const s=\'<div data-userid="43">\';</script><div data-userid="42"></div></body>',42],
  ['confirmed different account','<body><div data-userid="43"></div><a href="/user/profile.php?id=43">Profile</a></body>',43],
  ['invalid JSON identity',null,null]
]) {
  test(`RW-G1 identity ${name}`,async t=>{
    const {client}=await transport(t,[content===null?json({userid:0}):html(content)]);const value=await client.read('identity');
    result(value,userid===42?'ok':userid===43?'denied':'unavailable');
    if(userid===43)assert.equal(value.error.code,'account_mismatch');
    if(userid===null)assert.equal(value.error.code,'identity_unresolved');
  });
}

test('RW-G1 online context export feeds HTTP identity and catalog after caller closes browser',async t=>{
  const bootstrapFromContext=await implementation('auth','bootstrapFromContext');const createTransport=await implementation('transport','createTransport');const {dir}=await privateFixture(t);const fake=liveBrowser();
  const authStateRef=await bootstrapFromContext({context:fake.context,page:fake.page,baseUrl,outRef:`${dir}/online-export.json`});
  assert.equal(fake.seen.closed,false);await fake.context.close();const seen=[];
  const content=await readFile(new URL('./fixtures/transport/monash.html',import.meta.url),'utf8');
  const client=createTransport({authStateRef,baseUrl,fetchImpl:sequence([html(content),html('<body><h1>Synthetic courses</h1></body>')],seen)});
  result(await client.read('identity'),'ok');result(await client.read('catalog'),'ok');assert.equal(seen.length,2);
  for(const request of seen)assert.equal(request.headers.Cookie,`MoodleSession=${secret}`);
});

test('RW-G2 permits timeline/state AJAX and rejects undeclared parameters',async t=>{
  const {client,seen}=await transport(t,[json([{error:false,data:{courses:[],nextoffset:0}},{error:false,data:'{"section":[],"cm":[]}'}])]);
  const methods=[{methodname:'core_course_get_enrolled_courses_by_timeline_classification',args:{classification:'all',offset:0,limit:0,sort:'fullname'}},{methodname:'core_courseformat_get_state',args:{courseid:7101}}];
  const values=await client.ajax(methods);assert.equal(values.length,2);values.forEach(v=>result(v,'ok'));
  assert.equal(seen.length,1);assert.deepEqual(JSON.parse(seen[0].body).map(({index,...call})=>call),methods);
  for(const call of methods) result((await client.ajax([{...call,args:{...call.args,url:'https://evil.example.test'}}]))[0],'denied');
  assert.equal(seen.length,1);
});
test('RW-G2 named catalog/course/section route tables align with G2 and reject scope/url',async t=>{
  const {client,seen}=await transport(t,[html('<main>Synthetic catalog</main>'),html('<main>Synthetic course</main>'),html('<main>Synthetic section</main>'),html('<main>Synthetic course section</main>')]);
  for(const [route,args] of [['catalog',{page:1}],['course',{id:7101}],['section',{id:8101}],['course',{id:7101,section:1}]]) result(await client.read(route,args),'ok');
  assert.deepEqual(seen.map(r=>r.url),[`${baseUrl}/my/courses.php?page=1`,`${baseUrl}/course/view.php?id=7101`,`${baseUrl}/course/section.php?id=8101`,`${baseUrl}/course/view.php?id=7101&section=1`]);
  for(const route of ['catalog','course','section']) for(const extra of [{url:'https://evil.example.test'},{scope:{site_ref:'synthetic'}}]) result(await client.read(route,{...(route==='catalog'?{}:{id:7101}),...extra}),'denied');
  result(await client.read('section',{}),'denied');assert.equal(seen.length,4);
});

test('RW-G2 real G1 transport feeds catalog AJAX with synthetic HTTP only',async t=>{
  const {listCatalog,resolveReference}=await import('../catalog.mjs');
  const first=JSON.parse(await readFile(new URL('./fixtures/catalog/timeline-first.json',import.meta.url),'utf8'));
  first.nextoffset=0;const state=await readFile(new URL('./fixtures/catalog/state.json',import.meta.url),'utf8');
  const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t);
  const calls=[];const actual=createTransport({authStateRef:ref,baseUrl:`${baseUrl}/learning/`,fetchImpl:async(url,options)=>{
    calls.push({url,options});const payload=JSON.parse(options.body);
    return json(payload.map(call=>({error:false,data:call.methodname==='core_courseformat_get_state' ? state : first})));
  }});
  const binding={site_ref:'synthetic-site',account_ref:'synthetic-account',url:`${baseUrl}/learning/my/courses.php`};
  const value=GatewayResult(await listCatalog(actual,binding));assert.equal(value.data.courses.length,1);assert.equal(value.data.objects.length,9);
  assert.equal(resolveReference(value,'2468 A2',binding).data.components.length,2);
  assert.equal(calls.length,2);assert.ok(calls.every(c=>c.url.startsWith(`${baseUrl}/learning/lib/ajax/service.php?`)));
});
