// Candidate regression fixture: original assertions, explicit synthetic host finance permission proof. Original first-cut source/evidence unchanged.
import test from 'node:test';
import assert from 'node:assert/strict';
import {startEnterpriseProducer} from '../../../web/shell/enterprise.js';
import {mountMaterials} from '../../../web/features/enterprise_finance/materials.js';
class El {constructor(doc){this.ownerDocument=doc;this.children=[];this.dataset={};this.classList={add(){}};this.textContent='';this.listeners={};} append(...items){for(const x of items){x.parent=this;this.children.push(x)}} appendChild(x){this.append(x)} replaceChildren(){this.children=[]} setAttribute(){} addEventListener(k,f){this.listeners[k]=f} remove(){if(this.parent)this.parent.children=this.parent.children.filter(x=>x!==this)} }
const tick=ms=>new Promise(r=>setTimeout(r,ms));
const find=(n,t)=>n.textContent===t?n:n.children.map(c=>find(c,t)).find(Boolean);
const context={version:'enterprise-context/1',permissions:{"finance": {"download": true, "list_materials": true, "get_revision": true, "revise": true, "answer": true, "export": true, "original_open": true, "original_read": true, "original_release": true, "revision_status": true, "revision_resume": true, "import_prepare": true, "import_action_scope": true, "import_approve_read": true, "import_approve_processing": true, "import_status": true, "import_commit": true}},session_id:'s',customer_id:'c',principal_id:'p',generation:1,watch_available:true,capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'},operations:{list_materials:'available',get_revision:'available',revise:'available',answer:'available',export:'available',revision_status:'available',revision_resume:'available'}};
function setup() {
 const backing=new Map(), events=[], calls=[]; const doc={}; doc.createElement=()=>new El(doc);doc.defaultView={sessionStorage:{getItem:k=>backing.get(k)??null,setItem:(k,v)=>backing.set(k,v),removeItem:k=>backing.delete(k)}}; globalThis.document=doc;
 const root=new El(doc);const ctx={root,fixture:false,on(){return()=>{}},emit(n,d){events.push({name:n,...d})}};
 const prefix='enterprise-finance:'+JSON.stringify(['c','p','s'])+':'; const key='finance-materials-operation-v2:'+JSON.stringify(['c','p','s',1,'live']);
 const cell={document_id:'doc',revision:'r1',page:1,table:1,row:1,column:1,text:'old',verification_status:'unverified'};
 const record={state:'resolved',mode:'live',request:{document_id:'doc',revision:'r1',request_key:'key',cell,text:'new'},receipt:{request_key:'key',document_id:'doc',base_revision:'r1',revision:'r2',cell,applied:true},binding:{customer:'c',principal:'p',session:'s',generation:1,mode:'live'},recovery:{document_id:'doc',revision:'r2',request_key:'key',attempt:1,state:'UNKNOWN',evidence_digest:null}};
 backing.set(prefix+key,JSON.stringify(record)); return {ctx,doc,backing,events,calls};
}
async function waitFor(f){for(let i=0;i<100;i++){if(f())return;await tick(20)}throw Error('timeout waiting for configuration')}

test('503 during post-crash startup reconnects with fresh watch and remount requires status',async()=>{
 const f=setup();let contextCalls=0,opens=0;
 f.ctx.http=async path=>{f.calls.push(path);if(path==='/api/features/enterprise_access/context'){if(++contextCalls===1)throw Object.assign(Error('unavailable'),{status:503});return context}if(path.endsWith('/watch/open')){opens++;return {version:'enterprise-watch/1',type:'snapshot',watch_id:'a'.repeat(32),stream_epoch:'e',sequence:0,context}}if(path.endsWith('/watch/poll'))return new Promise(()=>{});if(path.endsWith('/watch/close'))return {};if(path.endsWith('/materials'))return {version:'c-f/1.0',outcome:'success',reason:null,payload:[]};throw Error('unexpected '+path)};
 const stop=startEnterpriseProducer(f.ctx);
 try{await waitFor(()=>f.events.some(e=>e.id==='enterprise_finance'));const config=f.events.find(e=>e.id==='enterprise_finance').config;assert.equal(contextCalls,2);assert.equal(opens,1);const target=new El(f.doc);const dispose=mountMaterials(target,{mode:'live',api:config.materials,operationStore:config.operationStore,operationScope:config.operationScope,intentScope:config.intentScope,recoveryScope:config.recoveryScope});await tick(0);assert.ok(find(target,'检查修订状态'));assert.equal(find(target,'继续此处理'),undefined);assert.ok(!f.calls.some(p=>p.endsWith('/revision/resume')||p.endsWith('/revision/status')));dispose();}finally{stop()}
});
test('403 is not retried and stop cancels pending transient retry',async()=>{
 const a=setup();let count=0;a.ctx.http=async()=>{count++;throw Object.assign(Error('denied'),{status:403})};const stopA=startEnterpriseProducer(a.ctx);await tick(350);assert.equal(count,1);assert.equal(a.events.length,0);stopA();
 const b=setup();let attempts=0;b.ctx.http=async()=>{attempts++;throw Object.assign(Error('unavailable'),{status:503})};const stopB=startEnterpriseProducer(b.ctx);await tick(20);stopB({abort:false});await tick(350);assert.equal(attempts,1);assert.equal(b.events.length,0);
});
test('watch-open 503 reacquires context and never publishes old scope',async()=>{
 const f=setup(), changed={...context,generation:2};let contexts=0,opens=0;
 f.ctx.http=async path=>{f.calls.push(path);if(path==='/api/features/enterprise_access/context')return ++contexts===1?context:changed;if(path.endsWith('/watch/open')){if(++opens===1)throw Object.assign(Error('unavailable'),{status:503});return {version:'enterprise-watch/1',type:'snapshot',watch_id:'b'.repeat(32),stream_epoch:'new',sequence:0,context:changed}}if(path.endsWith('/watch/poll'))return new Promise(()=>{});if(path.endsWith('/watch/close'))return {};throw Error('unexpected '+path)};
 const stop=startEnterpriseProducer(f.ctx);try{await waitFor(()=>f.events.some(e=>e.id==='enterprise_finance'));const config=f.events.find(e=>e.id==='enterprise_finance').config;assert.equal(contexts,2);assert.equal(opens,2);assert.equal(config.recoveryScope.generation,2);const root=new El(f.doc);const dispose=mountMaterials(root,{mode:'live',api:{...config.materials,list:async()=>({version:'c-f/1.0',outcome:'success',reason:null,payload:[]})},operationStore:config.operationStore,operationScope:config.operationScope,intentScope:config.intentScope,recoveryScope:config.recoveryScope});await tick(0);assert.equal(find(root,'检查修订状态'),undefined);assert.equal(find(root,'继续此处理'),undefined);dispose()}finally{stop()}
});
