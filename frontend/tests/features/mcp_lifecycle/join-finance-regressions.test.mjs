// Candidate regression fixture: original assertions, explicit synthetic host finance permission proof. Original first-cut source/evidence unchanged.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createEnterpriseSurface, enterpriseFeature} from '../../../web/shell/enterprise.js';
class Element {
 constructor(doc){this.ownerDocument=doc;this.children=[];this.dataset={};this.attributes={};this.hidden=false;this.listeners={};}
 append(...nodes){for(const n of nodes){n.parentElement=this;this.children.push(n);}}
 setAttribute(k,v){this.attributes[k]=v;}
 addEventListener(k,f){this.listeners[k]=f;}
 removeEventListener(k){delete this.listeners[k];}
 querySelector(s){return s==='.t-head'?this.header:null;}
 remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(n=>n!==this);}
}
test('enterprise surface toggles existing panel and disposes domain mounts',async()=>{
 const doc={createElement:()=>new Element(doc)},root=new Element(doc),panel=new Element(doc),header=new Element(doc),parent=new Element(doc),body=new Element(doc);
 panel.header=header; parent.append(body);const ctx={root,slots:{panel,'p-body':body},fixture:false};
 const stop=createEnterpriseSurface(ctx),surface=ctx.slots.enterprise,button=header.children[0];
 assert.equal(surface.hidden,true);button.listeners.click();assert.equal(body.hidden,true);assert.equal(surface.hidden,false);
 const dispose=enterpriseFeature('enterprise_finance').mount(ctx);await dispose.ready;
 assert.equal(surface.children.length,1);dispose();assert.equal(surface.children.length,0);
 button.listeners.click();assert.equal(body.hidden,false);assert.equal(surface.hidden,true);
 stop();assert.equal(body.hidden,false);assert.equal(ctx.slots.enterprise,undefined);assert.equal(header.children.length,0);assert.equal(parent.children.length,1);
});
test('download starts only for the still-selected live export',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};
 const root=new Element(doc),events=[],listeners=new Set(),downloads=[];let resolve;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{assign(url){downloads.push(url)}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push(d);for(const f of listeners)f(d)},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve({version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{resolve=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 let pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));config.onSelection(null);resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,[]);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,['/api/features/enterprise_finance/download?export_id=valid']);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));stop({abort:false});resolve({outcome:'success',payload:{revision:'r1',export_id:'later'}});await assert.rejects(pending,/身份已改变/);assert.equal(downloads.length,1);
});
test('fenced generation change discards delayed export and clears scope',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};
 const root=new Element(doc),events=[],listeners=new Set(),downloads=[];let finish, gen=1;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{assign(url){downloads.push(url)}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve({version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:gen,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{finish=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));gen=2;finish({outcome:'success',payload:{revision:'r1',export_id:'old'}});
 await assert.rejects(pending,/身份已改变/);assert.deepEqual(downloads,[]);assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('fenced customer switch discards a delayed answer',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};const root=new Element(doc),events=[],listeners=new Set();let finish, customer='c';
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve({version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:customer,principal_id:'p',generation:1,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{finish=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.ask({question:'q',revision:'r1'});await new Promise(r=>setImmediate(r));customer='other';finish({outcome:'success',payload:{revision:'r1',answer:'old',citations:[]}});
 await assert.rejects(pending,/身份已改变/);assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('disposed scope never starts an operation after preflight',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let calls=0;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push(d)},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve({version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});calls++;return Promise.resolve({})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.ask({question:'q',revision:'r'});stop({abort:false});await assert.rejects(pending,/身份已改变/);assert.equal(calls,0);
});
test('trusted watch invalidation retires live enterprise scope',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[],listeners=new Set(),requests=[];let deliver;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){requests.push(path);if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'a'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise(r=>{deliver=r});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));assert.ok(events.some(e=>e.id==='enterprise_finance'));
 deliver({version:'enterprise-watch/1',type:'invalidate',stream_epoch:'e',sequence:1,reason:'source_eof'});await new Promise(r=>setImmediate(r));
 assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);assert.ok(requests.some(p=>p.endsWith('/watch/close')));stop();
});
test('malformed trusted watch frame invalidates and closes',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let deliver;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push({name:n,...d})},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'b'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise(r=>{deliver=r});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));deliver({version:'enterprise-watch/1',type:'invalidate',stream_epoch:'e',sequence:2,reason:'revoked'});await new Promise(r=>setImmediate(r));assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('unavailable watch never mounts an authenticated watched scope',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push(d)},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve(access);return Promise.reject(Error('watch unavailable'))}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));assert.ok(!events.some(e=>e.id==='enterprise_finance'));assert.ok(root.children.some(n=>n.children.some(x=>x.textContent.includes('watch unavailable'))));stop();
});
test('watch EOF or network error retires the scope',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let rejectPoll;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push({name:n,...d})},http(path){if(path==='/api/features/browser_runtime/context')return Promise.resolve({version:'browser-ui/1',session_id:'s',availability:'unconfigured'});if(path==='/api/features/enterprise_access/context')return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'c'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise((_,reject)=>{rejectPoll=reject});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));rejectPoll(Error('watch EOF'));await new Promise(r=>setImmediate(r));assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});

function originalTransitionFixture({browserSession}={}) {
 const doc={}; doc.createElement=()=>new Element(doc); const root=new Element(doc), events=[],listeners=new Map(), calls=[];
 let current={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},customer_id:'c',principal_id:'p',session_id:'s',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'},operations:{answer:'available',original_open:'unconfigured',original_read:'available',original_release:'available'}};
 let pollResolve, answerResolve, contextHook, openHook, browserContextResolve;
 const browserContextCalled=new Promise(resolve=>{browserContextResolve=resolve});
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{assign(){}}};
 const ctx={root,fixture:false,on(n,f){if(!listeners.has(n))listeners.set(n,new Set());listeners.get(n).add(f);return()=>listeners.get(n).delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners.get(n)||[])f(d)},http(path,opts){calls.push({path,body:opts?.body});if(path==='/api/features/browser_runtime/context'){browserContextResolve();return Promise.resolve({version:'browser-ui/1',session_id:opts?.body?.session_id,availability:'unconfigured'});}if(path==='/api/context' && browserSession)return Promise.resolve({auth:ctx.auth});if(path==='/api/features/enterprise_access/context')return contextHook?contextHook():Promise.resolve(structuredClone(current));if(path.endsWith('/watch/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'d'.repeat(32),stream_epoch:'e',sequence:0,context:current});if(path.endsWith('/watch/poll'))return new Promise(r=>{pollResolve=r});if(path.endsWith('/watch/close'))return Promise.resolve({});if(path.endsWith('/answer'))return new Promise(r=>{answerResolve=r});if(path.endsWith('/viewer/open'))return openHook?openHook():Promise.resolve({viewer_id:'f'.repeat(32)});if(path.endsWith('/viewer/close'))return Promise.resolve({});throw Error('unexpected '+path)}};
 if(browserSession){ctx.auth={authenticated:true,principal:'p',profile:'default',allowed_sessions:['s',browserSession]};ctx.prototype={get:name=>name==='view'?'mimi':undefined};ctx.dispatch=async action=>{assert.equal(action,'chat:draft-capture');return {session_id:browserSession}};}
 return {ctx,events,calls,browserContextCalled,listenerCount:()=>[...listeners.values()].reduce((n,set)=>n+set.size,0),get config(){return events.find(e=>e.id==='enterprise_finance')?.config},setContext(v){current=v},getContext(){return structuredClone(current)},hook(fn){contextHook=fn},openHook(fn){openHook=fn},answer(v){answerResolve(v)},invalidate(){pollResolve({version:'enterprise-watch/1',type:'invalidate',stream_epoch:'e',sequence:1,reason:'revoked'})}};
}
const tick=()=>new Promise(r=>setImmediate(r));
const originalSuccess={version:'c-f/1.0',outcome:'success',reason:null,payload:{revision:'r2',answer:'answer',citations:[{document_id:'doc',revision:'r2',page:44,table:1,row:11,column:4,text:'67535',verification_status:'unverified'}]}};
test('first current answer refreshes original capabilities in the same scope without remount',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');const f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const config=f.config;
 assert.equal(config.original.available,false);config.onSelection({revision:'r2'});const pending=config.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);assert.deepEqual(await pending,originalSuccess);
 assert.equal(config.original.available,true);assert.equal(f.events.filter(e=>e.id==='enterprise_finance').length,1);const request={document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}};await config.original.open(request);assert.deepEqual(f.calls.find(c=>c.path.endsWith('/viewer/open')).body,request);stop();
});
test('late answers, revoked watch and failed or incomplete fresh capability do not enable original',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 for(const kind of ['selection','generation','revoked','failed','partial']){
  const f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});const pending=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';if(kind==='selection')c.onSelection({revision:'r3'});if(kind==='generation')fresh.generation=2;if(kind==='partial')fresh.operations.original_release='paused';f.setContext(fresh);if(kind==='revoked')f.invalidate();if(kind==='failed')f.hook(()=>Promise.reject(Error('context unavailable')));f.answer(originalSuccess);await pending.catch(()=>{});await tick();assert.equal(c.original.available,false,kind);await assert.rejects(c.original.open({document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}}),undefined,kind);assert.equal(f.calls.filter(x=>x.path.endsWith('/viewer/open')).length,0,kind);stop();
 }
});
test('late capability context after changing selection cannot enable the original viewer',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});const pending=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);let count=0,resolve;f.hook(()=>++count===1?Promise.resolve(fresh):new Promise(r=>{resolve=r}));f.answer(originalSuccess);await tick();assert.equal(typeof resolve,'function');const releaseAnswerRefresh=resolve;const next=f.getContext();next.operations.original_open='unconfigured';f.hook(()=>Promise.resolve(next));c.onSelection({revision:'r3'});releaseAnswerRefresh(fresh);await assert.rejects(pending,/失效/);await tick();assert.equal(c.original.available,false);assert.equal(f.events.filter(e=>e.id==='enterprise_finance').length,1);stop();
});
test('late authorized viewer open is closed when the trusted watch is revoked',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});const answer=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);await answer;let release;f.openHook(()=>new Promise(r=>{release=r}));const pending=c.original.open({document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}});await tick();assert.equal(typeof release,'function');f.invalidate();await tick();release({viewer_id:'f'.repeat(32)});await assert.rejects(pending,/不可用/);await tick();assert.deepEqual(f.calls.filter(x=>x.path.endsWith('/viewer/close')).map(x=>x.body),[{viewer_id:'f'.repeat(32)}]);assert.equal(c.original.available,false);stop();
});
test('missing, unknown or malformed fresh operation metadata never enables original',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 for(const mutate of [x=>{delete x.operations},x=>{delete x.operations.original_read},x=>{x.operations.unexpected='available'},x=>{x.operations.original_release='retired'},x=>{x.capabilities.finance='paused'},x=>{x.watch_available=false}]){
  const f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});const pending=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';mutate(fresh);f.setContext(fresh);f.answer(originalSuccess);if(fresh.capabilities.finance!=='available' || fresh.watch_available!==true || fresh.operations?.unexpected) await assert.rejects(pending,/财务服务不可用/);else await pending;assert.equal(c.original.available,false);assert.equal(f.calls.filter(x=>x.path.endsWith('/viewer/open')).length,0);stop();
 }
});
test('malformed answer cannot trigger original capability refresh',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 for(const bad of [{...originalSuccess,reason:'wrong'},{...originalSuccess,unexpected:true},{...originalSuccess,version:'bad'},{...originalSuccess,payload:{...originalSuccess.payload,citations:[{...originalSuccess.payload.citations[0],revision:'r1'}]}}]){
  const f=originalTransitionFixture({browserSession:'chat-s'}),stop=startEnterpriseProducer(f.ctx,{domains:['enterprise_finance','browser_runtime']});
  try {
   await tick();await f.browserContextCalled;const c=f.config;const startupContexts=f.calls.filter(x=>x.path==='/api/features/enterprise_access/context').length;assert.equal(startupContexts,3);c.onSelection({revision:'r2'});await tick();const selectedContexts=f.calls.filter(x=>x.path==='/api/features/enterprise_access/context').length;assert.equal(selectedContexts-startupContexts,1);const pending=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(bad);await pending;
   assert.equal(c.original.available,false);assert.equal(f.calls.filter(x=>x.path==='/api/features/enterprise_access/context').length-selectedContexts,2);
   assert.equal(f.getContext().session_id,'s');assert.deepEqual(f.calls.filter(x=>x.path==='/api/features/browser_runtime/context').map(x=>x.body),[{session_id:'chat-s'}]);
  } finally {stop();}
  await tick();assert.equal(f.calls.filter(x=>x.path.endsWith('/watch/close')).length,1);assert.equal(f.listenerCount(),0);
 }
});
test('combined producer cleans browser listeners and finance watch on assertion failure',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js');
 const f=originalTransitionFixture({browserSession:'chat-s'}),stop=startEnterpriseProducer(f.ctx,{domains:['enterprise_finance','browser_runtime']});
 async function exercise(){try {await tick();await f.browserContextCalled;assert.ok(f.config);assert.fail('synthetic assertion failure');} finally {stop();}}
 await assert.rejects(exercise(),/synthetic assertion failure/);await tick();
 assert.equal(f.calls.filter(x=>x.path.endsWith('/watch/close')).length,1);assert.equal(f.listenerCount(),0);
});
test('an original host denial disables the port until another verified answer refresh',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});const answer=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);await answer;assert.equal(c.original.available,true);f.openHook(()=>Promise.reject(Error('denied')));await assert.rejects(c.original.open({document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}}),/denied/);assert.equal(c.original.available,false);stop();
});
test('164 mounted answer discards extra-refresh finance pause but accepts original-only unavailability',async()=>{
 const {startEnterpriseProducer,mountEnterprise}=await import('../../../web/shell/enterprise.js');const {mountAnswers}=await import('../../../web/features/enterprise_finance/answers.js');
 for(const kind of ['paused','retired','failed','denied','unconfigured','error','revoked']){
  const f=originalTransitionFixture();class MountNode extends Element{replaceChildren(...n){this.children=n} querySelectorAll(){return []}}f.ctx.root.ownerDocument.createElement=()=>new MountNode(f.ctx.root.ownerDocument);
  const stop=startEnterpriseProducer(f.ctx);await tick();const config=f.config;let opts,controller;config.loader=async p=>p.includes('materials')?{mountMaterials:(_r,o)=>{opts=o;return ()=>{}}}:{mountAnswers:(r,p,o)=>controller=mountAnswers(r,p,o)};
  const unmount=mountEnterprise(f.ctx,'enterprise_finance',config);await unmount.ready;opts.onSelection({revision:'r2'});const pending=controller.ask('q');await tick();let count=0;const fresh=f.getContext();fresh.operations.original_open='unconfigured';if(['paused','retired','failed'].includes(kind))fresh.capabilities.finance=kind;if(kind==='denied')fresh.operations.answer='retired';f.hook(()=>{count++;if(count===1)return Promise.resolve(f.getContext());if(kind==='error')return Promise.reject(Error('failure'));if(kind==='revoked'){f.invalidate();return Promise.resolve(fresh)}return Promise.resolve(fresh)});f.answer(originalSuccess);await pending;await tick();
  assert.equal(controller.state.answer?.answer,kind==='unconfigured'?'answer':undefined,kind);assert.equal(config.original.available,false);unmount();stop();
 }
});
test('164 newer viewer denial wins over older pending answer capability refresh',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});let a=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);await a;
 let rejectOpen;f.openHook(()=>new Promise((_,reject)=>{rejectOpen=reject}));const op=c.original.open({document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}});await tick();a=c.answers.ask({revision:'r2',question:'q'});await tick();let count=0,resolve;f.hook(()=>++count===1?Promise.resolve(fresh):new Promise(r=>{resolve=r}));f.answer(originalSuccess);await tick();rejectOpen(Error('denied'));await assert.rejects(op,/denied/);assert.equal(c.original.available,false);resolve(fresh);await a.catch(()=>{});assert.equal(c.original.available,false);stop();
});
test('164 newer viewer read denial prevents an older pending refresh from restoring availability',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);const previous=globalThis.fetch;try{await tick();const c=f.config;c.onSelection({revision:'r2'});let a=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);await a;
 let finishRead;globalThis.fetch=()=>new Promise(r=>{finishRead=r});const op=c.original.read('f'.repeat(32),0,10);await tick();a=c.answers.ask({revision:'r2',question:'q'});await tick();let count=0,resolve;f.hook(()=>++count===1?Promise.resolve(fresh):new Promise(r=>{resolve=r}));f.answer(originalSuccess);await tick();finishRead({status:403});await assert.rejects(op,/读取失败/);assert.equal(c.original.available,false);resolve(fresh);await assert.rejects(a,/失效/);assert.equal(c.original.available,false);
 }finally{globalThis.fetch=previous;stop()}
});
test('164 denial while already unavailable invalidates an older pending refresh',async()=>{
 const {startEnterpriseProducer}=await import('../../../web/shell/enterprise.js'),f=originalTransitionFixture(),stop=startEnterpriseProducer(f.ctx);await tick();const c=f.config;c.onSelection({revision:'r2'});let a=c.answers.ask({revision:'r2',question:'q'});await tick();const fresh=f.getContext();fresh.operations.original_open='available';f.setContext(fresh);f.answer(originalSuccess);await a;const rejects=[];f.openHook(()=>new Promise((_,reject)=>rejects.push(reject)));const req={document_id:'doc',revision:'r2',citation:{page:44,table:1,row:11,column:4}};const one=c.original.open(req);await tick();const two=c.original.open(req);await tick();assert.equal(rejects.length,2);rejects[0](Error('first denial'));await assert.rejects(one,/first denial/);assert.equal(c.original.available,false);
 a=c.answers.ask({revision:'r2',question:'q'});await tick();let count=0,resolve;f.hook(()=>++count===1?Promise.resolve(fresh):new Promise(r=>{resolve=r}));f.answer(originalSuccess);await tick();rejects[1](Error('second denial'));await assert.rejects(two,/second denial/);resolve(fresh);await assert.rejects(a,/失效/);assert.equal(c.original.available,false);f.hook(null);a=c.answers.ask({revision:'r2',question:'q'});await tick();f.answer(originalSuccess);await a;assert.equal(c.original.available,true);stop();
});
