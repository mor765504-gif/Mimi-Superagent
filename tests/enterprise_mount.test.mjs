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
 let pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});config.onSelection(null);resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,[]);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});resolve({outcome:'success',payload:{revision:'r1',export_id:'valid'}});await pending;assert.deepEqual(downloads,['/api/features/enterprise_finance/download?export_id=valid']);
 pending=config.answers.exportRevision({revision:'r1',idempotencyKey:'k'});stop({abort:false});resolve({outcome:'success',payload:{revision:'r1',export_id:'later'}});await pending;assert.equal(downloads.length,1);
});
