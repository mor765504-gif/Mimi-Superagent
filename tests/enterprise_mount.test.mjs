import test from 'node:test';
import assert from 'node:assert/strict';
import {createEnterpriseSurface, enterpriseFeature} from '../web/shell/enterprise.js';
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
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};
 const root=new Element(doc),events=[],listeners=new Set(),downloads=[];let resolve;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{assign(url){downloads.push(url)}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push(d);for(const f of listeners)f(d)},http(path){if(path.endsWith('/context'))return Promise.resolve({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{resolve=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 let pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));config.onSelection(null);resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,[]);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,['/api/features/enterprise_finance/download?export_id=valid']);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));stop({abort:false});resolve({outcome:'success',payload:{revision:'r1',export_id:'later'}});await assert.rejects(pending,/身份已改变/);assert.equal(downloads.length,1);
});
test('fenced generation change discards delayed export and clears scope',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};
 const root=new Element(doc),events=[],listeners=new Set(),downloads=[];let finish, gen=1;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{assign(url){downloads.push(url)}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){if(path.endsWith('/context'))return Promise.resolve({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:gen,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{finish=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});await new Promise(r=>setImmediate(r));gen=2;finish({outcome:'success',payload:{revision:'r1',export_id:'old'}});
 await assert.rejects(pending,/身份已改变/);assert.deepEqual(downloads,[]);assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('fenced customer switch discards a delayed answer',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>{const el=new Element(doc);el.textContent='';return el};const root=new Element(doc),events=[],listeners=new Set();let finish, customer='c';
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){if(path.endsWith('/context'))return Promise.resolve({version:'enterprise-context/1',session_id:'s',customer_id:customer,principal_id:'p',generation:1,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});return new Promise(r=>{finish=r})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.ask({question:'q',revision:'r1'});await new Promise(r=>setImmediate(r));customer='other';finish({outcome:'success',payload:{revision:'r1',answer:'old',citations:[]}});
 await assert.rejects(pending,/身份已改变/);assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('disposed scope never starts an operation after preflight',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let calls=0;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push(d)},http(path){if(path.endsWith('/context'))return Promise.resolve({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:1,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});calls++;return Promise.resolve({})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));const config=events.find(e=>e.id==='enterprise_finance').config;
 const pending=config.answers.ask({question:'q',revision:'r'});stop({abort:false});await assert.rejects(pending,/身份已改变/);assert.equal(calls,0);
});
test('trusted watch invalidation retires live enterprise scope',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');
 const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[],listeners=new Set(),requests=[];let deliver;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(n,f){listeners.add(f);return()=>listeners.delete(f)},emit(n,d){events.push({name:n,...d});for(const f of listeners)f(d)},http(path){requests.push(path);if(path.endsWith('/context'))return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'a'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise(r=>{deliver=r});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));assert.ok(events.some(e=>e.id==='enterprise_finance'));
 deliver({version:'enterprise-watch/1',type:'invalidate',stream_epoch:'e',sequence:1,reason:'source_eof'});await new Promise(r=>setImmediate(r));
 assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);assert.ok(requests.some(p=>p.endsWith('/watch/close')));stop();
});
test('malformed trusted watch frame invalidates and closes',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let deliver;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push({name:n,...d})},http(path){if(path.endsWith('/context'))return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'b'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise(r=>{deliver=r});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));deliver({version:'enterprise-watch/1',type:'invalidate',stream_epoch:'e',sequence:2,reason:'revoked'});await new Promise(r=>setImmediate(r));assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
test('unavailable watch never mounts an authenticated watched scope',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push(d)},http(path){if(path.endsWith('/context'))return Promise.resolve(access);return Promise.reject(Error('watch unavailable'))}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));assert.ok(!events.some(e=>e.id==='enterprise_finance'));assert.ok(root.children.some(n=>n.children.some(x=>x.textContent.includes('watch unavailable'))));stop();
});
test('watch EOF or network error retires the scope',async()=>{
 const {startEnterpriseProducer}=await import('../web/shell/enterprise.js');const doc={};doc.createElement=()=>new Element(doc);const root=new Element(doc),events=[];let rejectPoll;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const access={version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}};
 const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push({name:n,...d})},http(path){if(path.endsWith('/context'))return Promise.resolve(access);if(path.endsWith('/open'))return Promise.resolve({version:'enterprise-watch/1',type:'snapshot',watch_id:'c'.repeat(32),stream_epoch:'e',sequence:0,context:access});if(path.endsWith('/poll'))return new Promise((_,reject)=>{rejectPoll=reject});return Promise.resolve({closed:true})}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));rejectPoll(Error('watch EOF'));await new Promise(r=>setImmediate(r));assert.equal(events.filter(e=>e.name==='enterprise:scope-changed').length,1);stop();
});
