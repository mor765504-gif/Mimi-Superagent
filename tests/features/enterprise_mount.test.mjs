import test from 'node:test';
import assert from 'node:assert/strict';
import {enterpriseFeature} from '../../web/shell/enterprise.js';
import {featureEntries} from '../../web/shell/feature-registry.generated.js';
import {createRuntime} from '../../web/shell/runtime.js';
import financeFeature from '../../web/features/enterprise_finance/feature.js';
import browserFeature from '../../web/features/browser_runtime/feature.js';
class Element {
 constructor(doc) { this.ownerDocument=doc; this.children=[]; this.dataset={}; this.textContent=''; }
 append(...nodes) { for (const n of nodes) {n.parent=this; this.children.push(n);} }
 setAttribute() {}
 querySelectorAll() { return []; }
 remove() { if (this.parent) this.parent.children=this.parent.children.filter(x=>x!==this); }
}
const setup=()=>{const doc={}; const root=new Element(doc); doc.createElement=()=>new Element(doc); return {root,fixture:false};};
const texts=n=>[n.textContent,...n.children.flatMap(texts)];
test('registration and live unavailable without implicit fixtures or HTTP', async()=>{
 for(const id of ['enterprise_finance','enterprise_meetings','browser_runtime']) {
  assert.equal(featureEntries.filter(x=>x.id===id).length,1);
  const ctx=setup(); ctx.http=()=>{throw Error('unexpected HTTP');};
  const dispose=await enterpriseFeature(id).mount(ctx);
  await dispose.ready;
  assert.ok(texts(ctx.root).some(s=>s.includes('不可用'))); dispose(); assert.equal(ctx.root.children.length,0);
 }
});
test('injected domain mounts receive ports and cleanup; failed module is visible',async()=>{
 const ctx=setup(), calls=[], port={}, operationStore={}, operationScope={};
 const config={mode:'fixture',operationStore,operationScope,materials:port,answers:port,revision:'r1',newKey:()=> 'key',loader:async path=> path.includes('materials') ? {mountMaterials:(root,options)=>{calls.push(options);return {dispose(){calls.push('disposed');}};}} : Promise.reject(Error('missing module'))};
 const dispose=await enterpriseFeature('enterprise_finance',config).mount(ctx);
 await dispose.ready;
 assert.equal(calls[0].mode,'fixture'); assert.equal(calls[0].api,port); assert.equal(calls[0].operationStore,operationStore); assert.equal(calls[0].operationScope,operationScope); assert.equal(typeof calls[0].onSelection,'function');
 assert.ok(texts(ctx.root).some(s=>s.includes('missing module')));
 dispose(); assert.equal(calls[1],'disposed'); assert.equal(ctx.root.children.length,0);
});
test('meeting mount forwards the explicit transcript contract and action options',async()=>{
 const ctx=setup(), calls=[], audio={currentTime:0}, port={}, scope={}, recoveryStore={};
 const config={mode:'fixture',scope,recoveryStore,transcripts:port,audio,version:'v1',transcriptId:'t1',actions:port,transcript:{},minutes:[],loader:async path=>path.includes('transcripts')?{mountTranscripts:o=>{calls.push(o);return {dispose(){calls.push('transcript disposed')}}}}:{mountMeetingActions:(root,o)=>{calls.push(o);return {dispose(){calls.push('actions disposed')}}}}};
 const dispose=await enterpriseFeature('enterprise_meetings',config).mount(ctx);
 await dispose.ready;
 assert.equal(calls[0].port,port); assert.equal(calls[0].transcriptId,'t1'); assert.equal(calls[1].port,port); assert.equal(calls[1].scope,scope); assert.equal(calls[1].recoveryStore,recoveryStore);
 dispose(); assert.deepEqual(calls.slice(2),['actions disposed','transcript disposed']);
});
test('runtime disposal during a pending mount prevents the next domain and cleans late result',async()=>{
 const ctx=setup(), calls=[]; let resolve;
 const pending=new Promise(r=>resolve=r);
 const runtime=createRuntime({root:ctx.root, http:()=>{}, ui:{}, auth:{}});
 const feature=enterpriseFeature('enterprise_finance',{materials:{},answers:{},revision:'r',newKey:()=>1,
  loader:async path=>path.includes('materials')?{mountMaterials:()=>pending}:{mountAnswers:()=>calls.push('answers')}});
 await runtime.mount(feature,'enterprise_finance');
 runtime.dispose();
 resolve(()=>calls.push('late cleanup'));
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(calls,['late cleanup']); assert.equal(ctx.root.children.length,0);
});
test('cleanup attempts all disposers and removes container even when one throws',async()=>{
 const ctx=setup(), calls=[];
 const dispose=enterpriseFeature('enterprise_finance',{materials:{},answers:{},revision:'r',newKey:()=>1,
  loader:async path=>path.includes('materials')?{mountMaterials:()=>()=>calls.push('materials')}:
   {mountAnswers:()=>()=>{calls.push('answers');throw Error('cleanup failed')}}}).mount(ctx);
 await dispose.ready;
 assert.throws(dispose,AggregateError); assert.deepEqual(calls,['answers','materials']);
 assert.equal(ctx.root.children.length,0); assert.doesNotThrow(dispose);
});
test('registered runtime accepts explicit event ports and stops listening after disposal',async()=>{
 const ctx=setup(), calls=[], port={};
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 await runtime.mount(financeFeature,'enterprise_finance');
 runtime.ctx.emit('enterprise:configure',{id:'enterprise_finance',config:{materials:port,loader:async()=>({mountMaterials:(root,opts)=>{calls.push(opts.api);return ()=>calls.push('disposed')}})}});
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(calls,[port]);
 runtime.dispose(); assert.deepEqual(calls,[port,'disposed']);
 runtime.ctx.emit('enterprise:configure',{id:'enterprise_finance',config:{materials:port}});
 assert.equal(ctx.root.children.length,0);
});
test('registered browser feature mounts and cleans an explicitly supplied browser port',async()=>{
 const ctx=setup(), calls=[], port={};
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 await runtime.mount(browserFeature,'browser_runtime');
 runtime.ctx.emit('enterprise:configure',{id:'browser_runtime',config:{browser:port,mountBrowser:(root,opts)=>{calls.push(opts);return ()=>calls.push('disposed')}}});
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(calls,[{port,mode:'live'}]);
 assert.ok(!texts(ctx.root).some(s=>s.includes('不可用')));
 runtime.dispose(); assert.equal(calls[1],'disposed'); assert.equal(ctx.root.children.length,0);
});
test('reconfiguration cancels a pending loader without mounting the stale domain',async()=>{
 const ctx=setup(), calls=[]; let resolve;
 const pending=new Promise(r=>resolve=r);
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 await runtime.mount(financeFeature,'enterprise_finance');
 runtime.ctx.emit('enterprise:configure',{id:'enterprise_finance',config:{materials:{},loader:()=>pending}});
 runtime.ctx.emit('enterprise:configure',{id:'enterprise_finance',config:{materials:{},loader:async()=>({mountMaterials:()=>{calls.push('new');return ()=>calls.push('dispose new')}})}});
 resolve({mountMaterials:()=>calls.push('stale')});
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(calls,['new']);
 runtime.dispose(); assert.deepEqual(calls,['new','dispose new']);
});
test('browser configuration without a mount function remains visibly unavailable',async()=>{
 const ctx=setup();
 const dispose=enterpriseFeature('browser_runtime',{browser:{}}).mount(ctx);
 await dispose.ready;
 assert.ok(texts(ctx.root).some(s=>s.includes('不可用')));
 dispose();
});

test('reentrant configuration during disposal retains ownership of every mount',async()=>{
 const ctx=setup(), calls=[];
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 const config=(name, onDispose)=>({browser:{},mountBrowser:()=>{
  calls.push('mount '+name);
  return ()=>{calls.push('dispose '+name); onDispose?.();};
 }});
 await runtime.mount(browserFeature,'browser_runtime');
 const configure=c=>runtime.ctx.emit('enterprise:configure',{id:'browser_runtime',config:c});
 configure(config('A',()=>configure(config('C'))));
 await new Promise(r=>setImmediate(r));
 configure(config('B'));
 await new Promise(r=>setImmediate(r));
 runtime.dispose();
 assert.deepEqual(calls,['mount A','dispose A','mount B','mount C','dispose B','dispose C']);
 assert.equal(ctx.root.children.length,0);
});

test('disposal during reconfiguration cancels queued and outer mounts',async()=>{
 const ctx=setup(), calls=[];
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 const configure=config=>runtime.ctx.emit('enterprise:configure',{id:'browser_runtime',config});
 const config=(name, cleanup=()=>{})=>({browser:{},mountBrowser:()=>{calls.push('mount '+name); return cleanup;}});
 await runtime.mount(browserFeature,'browser_runtime');
 configure(config('A',()=>{calls.push('dispose A'); configure(config('C')); runtime.dispose();}));
 await new Promise(r=>setImmediate(r));
 configure(config('B'));
 assert.deepEqual(calls,['mount A','dispose A']);
 assert.equal(ctx.root.children.length,0);
});

test('reentrant configuration reports disposal errors and still owns subsequent mounts',async()=>{
 const ctx=setup(), calls=[], errors=[];
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 runtime.ctx.on('shell:error',detail=>errors.push(detail));
 const configure=config=>runtime.ctx.emit('enterprise:configure',{id:'browser_runtime',config});
 const config=(name, cleanup=()=>{})=>({browser:{},mountBrowser:()=>{calls.push('mount '+name); return ()=>{calls.push('dispose '+name); cleanup();};}});
 await runtime.mount(browserFeature,'browser_runtime');
 configure(config('A',()=>{configure(config('C')); throw Error('disposer failed');}));
 await new Promise(r=>setImmediate(r));
 configure(config('B'));
 await new Promise(r=>setImmediate(r));
 runtime.dispose();
 assert.deepEqual(calls,['mount A','dispose A','mount B','mount C','dispose B','dispose C']);
 assert.equal(errors.length,1);
 assert.equal(errors[0].action,'enterprise:configure');
 assert.equal(errors[0].error.errors[0].message,'disposer failed');
 assert.equal(ctx.root.children.length,0);
});

test('late cleanup failure is reported after reconfiguration',async()=>{
 const ctx=setup(), errors=[]; let resolve;
 const pending=new Promise(r=>resolve=r);
 const runtime=createRuntime({root:ctx.root,http:()=>{},ui:{},auth:{}});
 runtime.ctx.on('shell:error',detail=>errors.push(detail));
 await runtime.mount(browserFeature,'browser_runtime');
 const configure=config=>runtime.ctx.emit('enterprise:configure',{id:'browser_runtime',config});
 configure({browser:{},mountBrowser:()=>pending});
 configure({browser:{},mountBrowser:()=>()=>{}});
 resolve(()=>{throw Error('late cleanup failed');});
 await new Promise(r=>setImmediate(r));
 assert.equal(errors.length,1);
 assert.equal(errors[0].action,'enterprise:cleanup');
 assert.equal(errors[0].error.message,'late cleanup failed');
 runtime.dispose();
 assert.equal(ctx.root.children.length,0);
});

test('late cleanup failure rejects ready when no error reporter exists',async()=>{
 const ctx=setup(); let resolve;
 const pending=new Promise(r=>resolve=r);
 const dispose=enterpriseFeature('browser_runtime',{browser:{},mountBrowser:()=>pending}).mount(ctx);
 dispose();
 resolve(()=>{throw Error('late cleanup failed');});
 await assert.rejects(dispose.ready,/late cleanup failed/);
 assert.equal(ctx.root.children.length,0);
});

test('producer cancels a late context response on disposal', async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), listeners=new Set(), events=[]; let resolve;
 ctx.on=(name,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(name,detail)=>{events.push(detail); for(const fn of listeners)fn(detail)};
 ctx.http=()=>new Promise(r=>resolve=r);
 const stop=startEnterpriseProducer(ctx); stop();
 resolve({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'available',browser:'unconfigured'}});
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(events,[]); assert.equal(listeners.size,0); assert.equal(ctx.root.children.length,0);
});

test('answer revision changes discard late answer and do not retain stale evidence',async()=>{
 const {createAnswers}=await import('../../web/features/enterprise_finance/answers.js');
 let resolve; const controller=createAnswers({ask:()=>new Promise(r=>resolve=r)});
 controller.setRevision('r1'); const pending=controller.ask('question'); controller.setRevision('r2');
 resolve({version:'c-f/1.0',outcome:'success',reason:null,payload:{revision:'r1',answer:'old',citations:[]}});
 await pending; assert.equal(controller.state.revision,'r2'); assert.equal(controller.state.answer,null); assert.equal(controller.state.status,'idle');
 controller.dispose();
});

test('unavailable finance storage does not block meeting producer',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), listeners=new Set(), events=[];
 const doc=ctx.root.ownerDocument;
 Object.defineProperty(doc,'defaultView',{value:{get sessionStorage(){throw Error('storage denied')}}});
 const create=doc.createElement; doc.createElement=tag=>{const el=create(tag);el.addEventListener=()=>{};return el};
 ctx.on=(name,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(name,detail)=>{events.push(detail); for(const fn of listeners)fn(detail)};
 ctx.http=async()=>({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'available',browser:'unconfigured'}});
 const stop=startEnterpriseProducer(ctx); await new Promise(r=>setImmediate(r));
 assert.ok(texts(ctx.root).some(t=>t.includes('财务存储不可用')));
 assert.ok(texts(ctx.root).some(t=>t.includes('打开转录'))); assert.equal(events.length,0); stop();
});

test('caller configuration received while context is pending takes precedence',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), listeners=new Set(), events=[]; let resolve;
 ctx.root.ownerDocument.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 ctx.on=(name,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(name,detail)=>{events.push(detail);for(const fn of listeners)fn(detail)};
 ctx.http=()=>new Promise(r=>resolve=r);
 const stop=startEnterpriseProducer(ctx);
 ctx.emit('enterprise:configure',{id:'enterprise_finance',config:{materials:{custom:true}}});
 resolve({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}});
 await new Promise(r=>setImmediate(r)); assert.equal(events.length,1); assert.equal(events[0].config.materials.custom,true); stop();
});

test('context failure is visible without configuring features',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), events=[]; ctx.on=()=>()=>{};ctx.emit=(name,detail)=>events.push(detail);
 ctx.http=async()=>{throw Error('synthetic context unavailable')};
 const stop=startEnterpriseProducer(ctx); await new Promise(r=>setImmediate(r));
 assert.ok(texts(ctx.root).some(x=>x.includes('synthetic context unavailable'))); assert.deepEqual(events,[]); stop();
});

test('operation metadata gates individual actions while basic routes remain usable',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), events=[], requests=[], listeners=new Set(), doc=ctx.root.ownerDocument;
 doc.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 const create=doc.createElement;doc.createElement=tag=>{const el=create(tag);el.addEventListener=()=>{};return el};
 const operations={list_materials:'available',get_revision:'available',revise:'available',answer:'unconfigured',export:'paused',load_transcript:'available',save_transcript:'available',get_minutes:'unconfigured',confirm_action:'unconfigured'};
 ctx.on=(name,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(name,detail)=>{events.push(detail);for(const fn of listeners)fn(detail)};
 ctx.http=async(path,options)=>{requests.push(path);return path.includes('enterprise_access')?{version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'available',browser:'unconfigured'},operations}:{ok:true}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));
 const config=events.find(x=>x.id==='enterprise_finance').config;
 await config.materials.list();await config.materials.read({document_id:'d',revision:'r'});await config.materials.revise({});
 await assert.rejects(config.answers.ask({question:'x',revision:'r'}),/answer: unconfigured/);
 await assert.rejects(config.answers.exportRevision({}),/export: paused/);
 assert.ok(!requests.some(p=>p.endsWith('/answer')||p.endsWith('/export')));
 assert.ok(texts(ctx.root).some(x=>x.includes('问答 unconfigured') && x.includes('导出 paused')));
 assert.ok(texts(ctx.root).some(x=>x.includes('任务确认 unconfigured'))); stop();
});

test('invalid operation states do not configure features',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(),events=[];ctx.on=()=>()=>{};ctx.emit=(n,d)=>events.push(d);
 ctx.http=async()=>({version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'available',browser:'available'},operations:{answer:'ready'}});
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));
 assert.deepEqual(events,[]);assert.ok(texts(ctx.root).some(x=>x.includes('企业操作状态格式无效')));stop();
});

test('legacy context without operations keeps the existing finance port behavior',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), events=[], requests=[], listeners=new Set();
 ctx.root.ownerDocument.defaultView={sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}};
 ctx.on=(name,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(name,detail)=>{events.push(detail);for(const fn of listeners)fn(detail)};
 ctx.http=async(path)=>{requests.push(path);return path.includes('enterprise_access')?{version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'}}:{outcome:'unknown'}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));
 await events.find(x=>x.id==='enterprise_finance').config.answers.ask({question:'q',revision:'r'});
 assert.ok(requests.includes('/api/features/enterprise_finance/answer'));stop();
});

test('meeting ports unwrap minutes and validate flat receipts on exact routes',async()=>{
 const {createMeetingActionPorts}=await import('../../web/shell/enterprise.js');
 const calls=[], ok=payload=>({version:'c-m/1.0',outcome:'success',payload,reason:null});
 const receipt={receipt_id:'r',idempotency_key:'k',status:'created',task_id:'task'};
 const post=async(base,route,body)=>{calls.push({base,route,body}); return route==='minutes'?ok({sections:{actions:[]}}):receipt;};
 const ports=createMeetingActionPorts(post,(_name,call)=>call);
 assert.deepEqual(await ports.minutes({transcript_id:'t',revision:2}),{sections:{actions:[]}});
 assert.deepEqual(await ports.actions.createTask({idempotency_key:'k',minute:{},assignee:'a',deadline:'2026-10-29'}),receipt);
 assert.deepEqual(await ports.actions.readReceipt('r'),receipt); assert.deepEqual(await ports.actions.findReceiptByKey('k'),receipt);
 assert.deepEqual(calls.map(x=>[x.route,x.body]),[['minutes',{transcript_id:'t',revision:2}],['confirm',{idempotency_key:'k',minute:{},assignee:'a',deadline:'2026-10-29'}],['receipt',{receipt_id:'r'}],['receipt-by-key',{idempotency_key:'k'}]]);
 const fail=createMeetingActionPorts(async()=>({version:'c-m/1.0',outcome:'unknown',payload:null,reason:'uncertain'}),(_,call)=>call);
 await assert.rejects(fail.minutes({}),e=>e.outcome==='unknown');
 for (const value of [ok(receipt), {receipt_id:'fabricated'}, {...receipt,idempotency_key:'other'}, {...receipt,status:'unknown'}]) {
  const malformed=createMeetingActionPorts(async()=>value,(_,call)=>call);
  await assert.rejects(malformed.actions.findReceiptByKey('k'),/invalid_meeting_receipt/);
 }
 const wrongId=createMeetingActionPorts(async()=>receipt,(_,call)=>call);
 await assert.rejects(wrongId.actions.readReceipt('other'),/invalid_meeting_receipt/);
});

test('meeting loader binds actions to matching saved revision and stable proposal scope',async()=>{
 const {createMeetingActionsLoader}=await import('../../web/shell/enterprise.js');
 let revision=1, mismatch=false; const requests=[], store={}, scope={session:'s',domain:'d',proposal:'t'};
 const transcript=()=>({transcript_id:'t',revision,segments:[{text:'source',start_ms:0,end_ms:1}]});
 const transcripts={load:async()=>({version:'c-m/1.0',outcome:'success',payload:transcript(),reason:null})};
 const ports={actions:{},minutes:async r=>{requests.push(r);return {transcript:{...transcript(),revision:mismatch?revision+1:revision},sections:{actions:[{text:'task',segmentIndexes:[0]}]}};}};
 const load=createMeetingActionsLoader({transcriptId:'t',transcripts,ports,scope,openStore:async()=>store});
 const first=await load(); revision=2; const second=await load();
 assert.deepEqual(requests,[{transcript_id:'t',revision:1},{transcript_id:'t',revision:2}]);
 assert.equal(first.scope,second.scope); assert.equal(first.recoveryStore,store); assert.deepEqual(second.minutes,[{text:'task',segmentIndexes:[0]}]);
 mismatch=true; await assert.rejects(load(),/invalid_minutes/);
});

test('normal meeting producer exposes gated C-M ports after opening a transcript',async()=>{
 const {startEnterpriseProducer}=await import('../../web/shell/enterprise.js');
 const ctx=setup(), doc=ctx.root.ownerDocument, events=[], listeners=new Set(), requests=[];
 const create=doc.createElement; doc.createElement=tag=>{const el=create(tag);el.tag=tag;el.handlers={};el.addEventListener=(name,fn)=>{el.handlers[name]=fn};return el;};
 const operations={load_transcript:'available',save_transcript:'available',get_minutes:'available',confirm_action:'available',receipt:'available',receipt_by_key:'paused'};
 ctx.on=(_n,fn)=>{listeners.add(fn);return ()=>listeners.delete(fn)};
 ctx.emit=(_n,value)=>{events.push(value);for(const fn of listeners)fn(value)};
 ctx.http=async(path,options)=>{requests.push([path,options?.body]);return path.endsWith('/context')?{version:'enterprise-context/1',session_id:'s',customer_id:'c',principal_id:'p',capabilities:{finance:'unconfigured',meetings:'available',browser:'unconfigured'},operations}:{version:'c-m/1.0',outcome:'success',reason:null,payload:{receipt_id:'r'}};};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));
 const find=(node,tag)=>node.tag===tag?node:node.children.map(x=>find(x,tag)).find(Boolean);
 find(ctx.root,'input').value='transcript';find(ctx.root,'form').handlers.submit({preventDefault(){}});
 const config=events.find(e=>e.id==='enterprise_meetings').config;
 assert.equal(typeof config.loadMeetingActions,'function'); assert.equal(config.transcriptId,'transcript');
 await config.transcripts.load({transcript_id:'transcript'});
 assert.deepEqual(requests.at(-1),['/api/features/enterprise_meetings/load',{transcript_id:'transcript'}]);
 assert.ok(!requests.some(([p])=>p.endsWith('/confirm'))); stop();
});
