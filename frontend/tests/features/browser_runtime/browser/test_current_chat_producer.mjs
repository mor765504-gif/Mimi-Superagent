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
test('operation errors preserve status, reason, details and identity',async()=>{
 const f=fixture(), original=f.ctx.http, denied=Object.assign(Error('fixture diagnostic detail'),{status:503,code:'FIXTURE_REASON'});f.ctx.http=async(path,opts)=>path.endsWith('/open')?Promise.reject(denied):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 await assert.rejects(()=>port.open(),error=>error===denied&&error.status===503&&error.code==='FIXTURE_REASON'&&error.message==='fixture diagnostic detail'&&error.browserCopyKey===undefined);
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
test('preserves localized protocol error from malformed frame',async()=>{
 const f=fixture(),original=f.ctx.http;
 f.ctx.http=async(path,opts)=>path.endsWith('/frame')?{}:original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 try { await assert.rejects(()=>port.frame('a'.repeat(32),1),error=>{assert.equal(error.browserCopyKey,'浏览器帧无效');assert.equal(error.message,'浏览器帧无效');return true}); }
 finally {stop();}
});
function previewRoot(f){
 const doc=f.ctx.root.ownerDocument;
 class Element{
  constructor(){this.ownerDocument=doc;this.children=[];this.listeners={};this.style={};this.disabled=false;this.value=''}
  append(...x){this.children.push(...x)} replaceChildren(...x){this.children=x} setAttribute(){} removeAttribute(k){delete this[k]}
  addEventListener(k,fn){this.listeners[k]=fn} click(event={}){if(!this.disabled)this.listeners.click?.(event)}
 }
 doc.createElement=()=>new Element();doc.defaultView={Blob,URL:{createObjectURL:()=> 'blob:fixture',revokeObjectURL(){}},setInterval:()=>1,clearInterval(){}};
 return new Element();
}
const rawPng=()=>btoa(String.fromCharCode(137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82,0,0,0,100,0,0,0,100));
const frameResult=(s=state())=>({state:s,frame:{mime:'image/png',data_base64:rawPng(),width:100,height:100}});
test('protocol errors retain distinct frame, expired-frame and state keys',async()=>{
 const f=fixture(),original=f.ctx.http;let mode='frame';
 f.ctx.http=async(path,opts)=>{
  if(path.endsWith('/open')&&mode==='state')return {};
  if(path.endsWith('/frame'))return mode==='frame'?{}:frameResult(state('b'.repeat(32)));
  return original(path,opts);
 };
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 try {
  await assert.rejects(()=>port.frame('a'.repeat(32),1),e=>e.browserCopyKey==='浏览器帧无效');
  mode='expired';await assert.rejects(()=>port.frame('a'.repeat(32),1),e=>e.browserCopyKey==='浏览器帧已失效');
  mode='state';await assert.rejects(()=>port.open(),e=>e.browserCopyKey==='浏览器状态无效');
 } finally {stop();}
});
test('preview displays existing localized protocol reason in English and Chinese',async()=>{
 const f=fixture(),original=f.ctx.http;
 f.ctx.http=async(path,opts)=>path.endsWith('/frame')?{}:original(path,opts);
 f.language('en');const stop=startBrowserProducer(f.ctx);await current(f);
 const config=f.emitted.at(-1),root=previewRoot(f),dispose=config.mountBrowser(root,{port:config.browser});
 try {
  root.children[1].click();await tick();await tick();
  assert.equal(root.children[0].textContent,'Invalid browser frame');
  f.language('zh');assert.equal(root.children[0].textContent,'浏览器帧无效');
 } finally {dispose();stop();}
});
test('preview retains unlocalized fallback error detail and original status',async()=>{
 const f=fixture(),original=f.ctx.http,reason=Object.assign(Error('fixture service diagnostic'),{status:503,code:'fixture_code'});
 f.ctx.http=async(path,opts)=>path.endsWith('/frame')?frameResult():path.endsWith('/status')?Promise.reject(reason):original(path,opts);
 f.language('en');const stop=startBrowserProducer(f.ctx);await current(f);
 const config=f.emitted.at(-1),root=previewRoot(f),dispose=config.mountBrowser(root,{port:config.browser});
 try {
  root.children[1].click();await tick();await tick();root.children[6].click();await tick();await tick();
  assert.match(root.children[0].textContent,/Error detail \(original\): fixture service diagnostic/);
  f.language('zh');assert.match(root.children[0].textContent,/错误详情（原文）: fixture service diagnostic/);
  assert.equal(reason.status,503);assert.equal(reason.code,'fixture_code');assert.equal(reason.browserCopyKey,undefined);
 } finally {dispose();stop();}
});
test('explicit denial retains original status and reason while retiring scope',async()=>{
 const f=fixture(),original=f.ctx.http,denial=Object.assign(Error('access denied'),{status:403,code:'BROWSER_DENIED'});
 f.ctx.http=async(path,opts)=>path.endsWith('/open')?Promise.reject(denial):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 try {
  await assert.rejects(()=>port.open(),e=>e===denial&&e.status===403&&e.code==='BROWSER_DENIED'&&e.message==='access denied'&&e.browserCopyKey===undefined);
  assert.deepEqual(f.emitted.at(-1),{});assert.equal(f.status(),'当前聊天浏览器不可用');
 } finally {stop();}
});
test('protocol copy keys and causal details pass through unchanged, including frozen errors',async()=>{
 const f=fixture(),original=f.ctx.http;let returned;
 f.ctx.http=async(path,opts)=>path.endsWith('/status')?Promise.reject(returned):original(path,opts);
 const stop=startBrowserProducer(f.ctx),port=await current(f);
 try {
  for(const key of ['浏览器帧无效','浏览器状态无效','浏览器上下文无效','浏览器帧已失效','浏览器断开回执无效']){
   returned=Object.freeze(Object.assign(Error('fixture detail'),{browserCopyKey:key,status:503,code:'FIXTURE_REASON',cause:'fixture cause'}));
   await assert.rejects(()=>port.status('a'.repeat(32)),e=>e===returned&&e.browserCopyKey===key&&e.status===503&&e.code==='FIXTURE_REASON'&&e.cause==='fixture cause');
  }
 } finally {stop();}
});
