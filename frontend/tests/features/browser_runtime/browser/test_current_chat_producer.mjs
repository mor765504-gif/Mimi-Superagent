import test from 'node:test';
import assert from 'node:assert/strict';
import {startBrowserProducer} from '../../../../web/shared/browser_runtime/producer.js';
const tick=()=>new Promise(r=>setImmediate(r));
const state=(handle='a'.repeat(32),generation=1,control='agent')=>({version:'browser-ui/1',handle,generation,control,status:'confirmed',viewport:{width:100,height:100}});
function fixture(){
 let sid='A', allowed=['A','B'], missing=false;
 const events=new Map(), emitted=[], calls=[], children=[], docEvents=new Map();
 const doc={documentElement:{lang:'zh'},addEventListener(k,f){const x=docEvents.get(k)||new Set();x.add(f);docEvents.set(k,x)},removeEventListener(k,f){docEvents.get(k)?.delete(f)}};
 const node=()=>({textContent:'',setAttribute(){},append(x){children.push(x)},remove(){}});
 doc.createElement=node;
 const ctx={root:{ownerDocument:doc,append(){}},slots:{enterprise:{append(x){children.push(x)}}},prototype:{get:()=> 'mimi'},
 get auth(){return {authenticated:true,principal:'p',profile:'q',allowed_sessions:allowed}},
 on(k,f){const x=events.get(k)||new Set();x.add(f);events.set(k,x);return()=>x.delete(f)},
 emit(k,v){if(k==='enterprise:configure')emitted.push(v.config);for(const f of events.get(k)||[])f(v)},
 async dispatch(){if(missing)throw Error('no bound session');return {session_id:sid}},
 async http(path,{body}){calls.push({path,body});if(path.endsWith('/context'))return {version:'browser-ui/1',session_id:body.session_id,availability:'available'};if(path.endsWith('/open'))return state();if(path.endsWith('/disconnect'))return {released:true};throw Error(path)} };
 return {ctx,calls,emitted,choose(v){sid=v;ctx.emit('chat:session',{view:'mimi',session_id:v})},revoke(){allowed=[];ctx.emit('auth:stale',{})},silentRevoke(){allowed=[]},missing(){missing=true},status:()=>children[0].textContent,language(lang){doc.documentElement.lang=lang;for(const fn of docEvents.get('mimi:language')||[])fn()},listenerCount(){return docEvents.get('mimi:language')?.size||0}};
}
async function current(f){for(let i=0;i<20;i++){await tick();const c=f.emitted.at(-1);if(c?.browser)return c.browser;}throw Error('not configured')}
test('current selected session, retirement, revocation and cleanup',async()=>{
 const f=fixture(),stop=startBrowserProducer(f.ctx),a=await current(f);
 await a.open();assert.equal(f.calls.find(x=>x.path.endsWith('/open')).body.session_id,'A');
 f.choose('B');assert.deepEqual(f.emitted.at(-1),{});await assert.rejects(()=>a.open(),/session_changed/);
 const b=await current(f);await b.open();assert.equal(f.calls.filter(x=>x.path.endsWith('/open')).at(-1).body.session_id,'B');
 f.revoke();assert.deepEqual(f.emitted.at(-1),{});await assert.rejects(()=>b.open(),/session_changed/);
 await b.disconnect('a'.repeat(32),1);assert.equal(f.calls.at(-1).path,'/api/features/browser_runtime/disconnect');stop();
});
test('unbound current chat stays unavailable and does not open',async()=>{
 const f=fixture();f.missing();const stop=startBrowserProducer(f.ctx);await tick();await tick();
 assert.equal(f.status(),'当前聊天浏览器不可用');assert.equal(f.calls.length,0);assert.ok(!f.emitted.some(x=>x.browser));stop();
});
test('late current-chat context never installs previous selection',async()=>{
 const f=fixture();const original=f.ctx.http;let release;
 f.ctx.http=async(path,opts)=>path.endsWith('/context')&&opts.body.session_id==='A'?await new Promise(r=>{release=()=>r({version:'browser-ui/1',session_id:'A',availability:'available'})}):original(path,opts);
 const stop=startBrowserProducer(f.ctx);await tick();f.choose('B');const b=await current(f);release();await tick();assert.equal(f.emitted.at(-1).browser,b);await b.open();assert.equal(f.calls.at(-1).body.session_id,'B');stop();
});

test('authority changes during open retire view but return lease for cleanup',async()=>{
 const f=fixture(),original=f.ctx.http;let release;
 f.ctx.http=async(path,opts)=>path.endsWith('/open')?await new Promise(r=>{release=()=>r(state())}):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f),pending=port.open();await tick();
 f.silentRevoke();release();const lease=await pending;assert.equal(lease.handle,'a'.repeat(32));
 assert.deepEqual(f.emitted.at(-1),{});await port.disconnect(lease.handle,lease.generation);stop();
});

test('locale changes preserve connection state, selection, active port and lease',async()=>{
 const f=fixture(), original=f.ctx.http;let release;
 f.ctx.http=async(path,opts)=>path.endsWith('/context')?await new Promise(r=>{release=()=>r({version:'browser-ui/1',session_id:'A',availability:'available'})}):original(path,opts);
 const stop=startBrowserProducer(f.ctx);assert.equal(f.status(),'正在连接当前聊天浏览器…');
 f.language('en');assert.equal(f.status(),'Connecting to the current chat browser…');
 await tick();release();const port=await current(f);const lease=await port.open();
 const events=f.emitted.length,calls=f.calls.length;
 f.language('zh');f.language('en');assert.equal(f.status(),'');assert.equal(f.emitted.length,events);assert.equal(f.calls.length,calls);
 await port.disconnect(lease.handle,lease.generation);assert.deepEqual(f.calls.at(-1).body,{handle:lease.handle,generation:1});
 f.revoke();assert.equal(f.status(),'Browser unavailable for the current chat');f.language('zh');assert.equal(f.status(),'当前聊天浏览器不可用');
 stop();assert.equal(f.listenerCount(),0);
});
test('English unavailable state hides service detail and is not presented as success',async()=>{
 const f=fixture();f.language('en');f.ctx.http=async()=>{throw Object.assign(Error('SECRET fixture detail'),{status:403})};
 const stop=startBrowserProducer(f.ctx);await tick();await tick();assert.equal(f.status(),'Browser unavailable for the current chat');assert.ok(!f.emitted.some(x=>x.browser));
 f.language('zh');assert.equal(f.status(),'当前聊天浏览器不可用');stop();
});
test('operation errors retain authorization status while exposing only localized safe copy',async()=>{
 const f=fixture(), original=f.ctx.http, denied=Object.assign(Error('SECRET fixture detail'),{status:503});f.ctx.http=async(path,opts)=>path.endsWith('/open')?Promise.reject(denied):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 await assert.rejects(()=>port.open(),error=>error===denied&&error.status===503&&error.browserCopyKey==='浏览器状态未确认');
 stop();
});
test('changing language during pending open retains the accepted lease',async()=>{
 const f=fixture(),original=f.ctx.http;let release;
 f.ctx.http=async(path,opts)=>path.endsWith('/open')?await new Promise(r=>{release=()=>r(state())}):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f),pending=port.open();await tick();
 const events=f.emitted.length;f.language('en');assert.equal(f.emitted.length,events);release();
 const lease=await pending;assert.equal(lease.handle,'a'.repeat(32));assert.equal(f.emitted.at(-1).browser,port);
 await port.disconnect(lease.handle,lease.generation);assert.equal(f.calls.at(-1).body.generation,1);stop();
});
test('unbound selection in English stays unavailable without issuing a request',async()=>{
 const f=fixture();f.language('en');f.missing();const stop=startBrowserProducer(f.ctx);await tick();await tick();
 assert.equal(f.status(),'Browser unavailable for the current chat');assert.equal(f.calls.length,0);stop();
});
