import test from 'node:test';
import assert from 'node:assert/strict';
import feature,{coverageHTML,graphLayout} from '../../../web/features/org_actual/feature.js';
import {createRuntime} from '../../../web/shell/runtime.js';

const clone = data => structuredClone(data);
const snapshot = () => ({contract_version:'org_actual.v1',source:{id:'isolated-registry',kind:'registry'},registry_version:'sha256:initial',
  seats:[{id:'parent',seat_id:'parent',name:'Parent',layer:'apex',parent:null},{id:'worker',seat_id:'worker',name:'Worker',parent:'parent',layer:'core',called_via:[]}],
  proposals:[{proposal_id:'p1',text:'Allow observed caller',kind:'调整入口',operations:[{op:'add_caller',seat_id:'worker',caller_seat_id:'parent'}],revision:0,status:'open'}],decisions:[],
  history:{window_start:'2026-09-26T00:00:00+00:00',window_end:'2026-10-26T00:00:00+00:00',as_of:'2026-10-26T00:00:00+00:00',timezone:'UTC',
    source:{id:'test-log',kind:'registry'},coverage:{complete:false,status:'partial',ratio:.5,synced_at:'2026-10-26T00:00:00+00:00',intervals:[]},unassigned:[],diagnostics:[],
    current:{source:'test-log',as_of:'2026-10-26T00:00:00+00:00',file_updated_at:'2026-10-25T23:59:00+00:00',runs:[{run_id:'running',seat_id:'worker',spawned_by:'parent'}]},
    counts:[{caller_seat_id:'parent',seat_id:'worker',count:8,evidence:[{run_id:'r',call_id:'c',evidence_ref:'log:1'}]}]}});
function harness(http,{fixture=false}={}) {
  const store={view:'mimi',orgMode:'actual',orgView:'list',orgCollab:false,orgSel:null,CALLS:[],PROPOSALS:[],GROUPS:[],GR:{},treeLayout(){},nodeMark(){},graphTip(){},graphMount(){}};
  const writes=[];const prototype={get:key=>store[key],set:(key,value)=>{writes.push(key);store[key]=value;},call:(key,...args)=>store[key](...args)};
  const doc={documentElement:{lang:'zh'},listeners:{},addEventListener(k,f){this.listeners[k]=f},removeEventListener(k){delete this.listeners[k]}};const root={id:'app',ownerDocument:doc,querySelectorAll:()=>[],querySelector:()=>null};
  const auth={authenticated:true,principal:'trusted-host'};const wrapped=(path,options)=>path==='/api/context'?Promise.resolve({auth}):http(path,options);const runtime=createRuntime({http:wrapped,root,fixture,auth,ui:{toast(){},refresh(){}}});
  runtime.attachPrototype(prototype);
  return {runtime,ctx:runtime.ctx,store,writes};
}

test('mount-v1 actions submit actual adapter versions and retain state until receipt',async()=>{
  const initial=snapshot(),calls=[];let respond;
  const h=harness(async(path,options)=>{calls.push({path,options});if(!options?.method || options.method==='GET')return clone(initial);return new Promise(resolve=>{respond=resolve;});});
  await h.runtime.mount(feature,'org_actual');
  assert.equal(h.store.PROPOSALS[0].st,null);
  const promise=h.ctx.dispatch('prop',{id:'p1',dataset:{v:'ok'}});
  await new Promise(r=>setImmediate(r));assert.equal(h.store.PROPOSALS[0].st,null);
  const posted=calls[1];assert.equal(posted.path,'/api/features/org_actual/decisions');assert.equal(posted.options.body.choice,'accept');
  assert.equal(posted.options.body.expected_version,0);assert.equal(posted.options.body.expected_registry_version,'sha256:initial');
  assert.equal(Object.hasOwn(posted.options.body,'principal'),false);
  const accepted=clone(initial);accepted.registry_version='sha256:after';accepted.proposals[0].status='accepted';accepted.proposals[0].revision=1;accepted.receipt={decision_ref:'d1'};
  respond(accepted);await promise;
  assert.equal(h.store.PROPOSALS[0].st,'ok');assert.equal(h.writes.includes('SEATS'),false);
  h.runtime.dispose();
});

test('transport retry reuses key and preserves rejected local state',async()=>{
  const initial=snapshot(),keys=[];const h=harness(async(path,options)=>{if(!options?.method || options.method==='GET')return clone(initial);keys.push(options.body.request_key);throw new Error('transport failed');});
  await h.runtime.mount(feature,'org_actual');
  await assert.rejects(h.ctx.dispatch('prop',{id:'p1',value:'ok'}),/transport failed/);
  await assert.rejects(h.ctx.dispatch('prop',{id:'p1',value:'ok'}),/transport failed/);
  assert.equal(keys[0],keys[1]);assert.equal(h.store.PROPOSALS[0].st,null);h.runtime.dispose();
});

test('undo uses current server revision; conflict refreshes and never invents success',async()=>{
  const initial=snapshot();initial.proposals[0].status='accepted';initial.proposals[0].revision=4;
  let reads=0,body;
  const h=harness(async(path,options)=>{if(!options?.method || options.method==='GET'){reads++;return clone(initial);}body=options.body;throw Object.assign(new Error('Registry changed'),{status:409,code:'RESTORE_CONFLICT'});});
  await h.runtime.mount(feature,'org_actual');
  await assert.rejects(h.ctx.dispatch('prop-undo',{id:'p1'}),/Registry changed/);
  assert.equal(body.choice,'undo');assert.equal(body.expected_version,4);assert.equal(reads,2);assert.equal(h.store.PROPOSALS[0].st,'ok');h.runtime.dispose();
});

test('fixture sources fail closed in normal mode and remain labelled in fixture mode',async()=>{
  const data=snapshot();data.source.kind='fixture';
  const h=harness(async()=>clone(data));await h.runtime.mount(feature,'org_actual');
  assert.deepEqual(h.store.PROPOSALS,[]);assert.deepEqual(h.store.CALLS,[]);h.runtime.dispose();
  const f=harness(async()=>clone(data),{fixture:true});await f.runtime.mount(feature,'org_actual');assert.equal(f.store.PROPOSALS.length,1);f.runtime.dispose();
});

test('current collaboration and historical overlay have separate edges and coverage labels',()=>{
  const data=snapshot(),base=graphLayout(data,false,false),overlay=graphLayout(data,false,true);
  assert.deepEqual(base.links,[{s:'parent',t:'worker',cls:'p',count:0}]);
  assert.ok(overlay.links.some(l=>l.count===8));
  assert.ok(coverageHTML(data).includes('部分观察 50.0%'));
  assert.ok(coverageHTML(data).includes('当前协作'));
  assert.ok(coverageHTML(data).includes('30 天调用'));
  data.history.coverage.ratio=null;assert.ok(coverageHTML(data).includes('覆盖未知'));
});

test('late read after dispose cannot restore an obsolete projection',async()=>{
  const data=snapshot();let resolveRead;let reads=0;
  const h=harness(async()=>++reads===1?clone(data):new Promise(resolve=>{resolveRead=resolve;}));
  await h.runtime.mount(feature,'org_actual');
  const pending=h.ctx.dispatch('org-actual-refresh');await new Promise(r=>setImmediate(r));h.runtime.dispose();const calls=h.writes.length;
  resolveRead(data);await pending;assert.equal(h.writes.length,calls);
});
test('coverage labels translate while original source and dates stay unchanged',()=>{const data=snapshot(),en=coverageHTML(data,{documentElement:{lang:'en'}}),zh=coverageHTML(data,{documentElement:{lang:'zh'}});assert.match(en,/Partial observation 50.0%/);assert.match(zh,/部分观察 50.0%/);for(const html of [en,zh]){assert.match(html,/test-log/);assert.match(html,/2026-10-26T00:00:00\+00:00/)}});

test('locale switch preserves selected proposal state and does not repeat a pending decision',async()=>{const initial=snapshot(),calls=[];let resolve;const h=harness(async(path,options)=>{calls.push({path,options});return options?.method==='POST'?new Promise(r=>resolve=r):clone(initial)});await h.runtime.mount(feature,'org_actual');h.store.view='org';h.store.orgSel='worker';const pending=h.ctx.dispatch('prop',{id:'p1',value:'ok'});await new Promise(r=>setImmediate(r));const count=calls.length;const doc=h.ctx.root.ownerDocument;doc.documentElement.lang='en';doc.listeners['mimi:language']();assert.equal(h.store.orgSel,'worker');assert.equal(h.store.PROPOSALS[0].st,null);assert.equal(calls.length,count);const accepted=clone(initial);accepted.proposals[0].status='accepted';accepted.receipt={decision_ref:'d'};resolve(accepted);await pending;assert.equal(calls.filter(x=>x.options?.method==='POST').length,1);h.runtime.dispose();assert.equal(doc.listeners['mimi:language'],undefined)});
