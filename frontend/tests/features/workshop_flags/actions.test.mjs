import test from 'node:test';
import assert from 'node:assert/strict';
import feature, {flagHTML} from '../../../web/features/workshop_flags/feature.js';

const baseItem = () => ({incident_id:'canonical-incident',task_id:'task-real',attempt_id:'attempt-real',kind:'PRODUCT_DEFECT',
 claim:'Source <evidence>',evidence_refs:['e-1'],evidence:[{evidence_id:'e-1',outcome:'FAIL',output_refs:['out']}],
 version:0,current:null,history:[],effects:{}});

async function harness() {
 const events=new Map(), calls=[], rows={items:[baseItem()]}, flags=[];
 const ctx={auth:{authenticated:true,principal:'host'},fixture:false,
  prototype:{call:name=>{assert.equal(name,'renderList');},get:name=>name==='panelSub'?null:flags,set:(name,value)=>{assert.equal(name,'FLAGS');flags.splice(0,flags.length,...value);}},
  on:(name,fn)=>{events.set(name,fn);return ()=>events.delete(name);},
  http:async(path,options)=>{
   calls.push({path,options});
   if (!options) return {incidents:structuredClone(rows.items)};
   return {decision:{decision_ref:'real-receipt'}};
  }};
 const dispose=await feature.mount(ctx);
 return {ctx,calls,rows,flags,dispose,events};
}

test('mount projects actual incidents, preserves canonical identity and open count state',async()=>{
 const h=await harness();
 assert.equal(h.flags[0].id,'canonical-incident');
 assert.equal(h.flags[0].st,null);
 h.dispose();assert.equal(h.events.size,0);
});

test('real owner action uses CAS/idempotency payload and coalesces concurrent clicks',async()=>{
 const h=await harness();let release;
 const gate=new Promise(resolve=>release=resolve);
 h.ctx.http=async(path,options)=>{
  h.calls.push({path,options});
  if (!options) return {incidents:structuredClone(h.rows.items)};
  await gate;
  h.rows.items[0]={...h.rows.items[0],version:1,current:{action:'ok',version:1,decision_ref:'d1'}};
  return {decision:{decision_ref:'d1'}};
 };
 const first=feature.actions.flag({id:'canonical-incident',value:'ok'},h.ctx);
 const duplicate=feature.actions.flag({id:'canonical-incident',value:'ok'},h.ctx);
 assert.equal(first,duplicate);
 release();await first;
 const writes=h.calls.filter(c=>c.options);
 assert.equal(writes.length,1);
 assert.equal(writes[0].options.body.expected_version,0);
 assert.equal(writes[0].options.body.action,'ok');
 assert.ok(writes[0].options.body.request_key);
 assert.equal(Object.hasOwn(writes[0].options.body,'principal'),false);
 assert.equal(h.flags[0].st,'ok');h.dispose();
});

test('ambiguous failure reads same request before any retry and never optimistically closes',async()=>{
 const h=await harness();const writes=[],reads=[];
 h.ctx.http=async(path,options)=>{
  if (!options) {reads.push(path);return path.includes('/decisions?')?{history:[]}:{incidents:h.rows.items};}
  writes.push(options.body);
  throw new Error('reply lost');
 };
 await assert.rejects(feature.actions.flag({id:'canonical-incident',dataset:{v:'redo'}},h.ctx),/reply lost/);
 await assert.rejects(feature.actions.flag({id:'canonical-incident',dataset:{v:'redo'}},h.ctx),/结果未知/);
 assert.equal(writes.length,1);assert.ok(reads.some(x=>x.includes('/decisions?')));
 assert.equal(h.flags[0].st,null);h.dispose();
});

test('undo appends supersedes and does not invoke a cancellation or task state action',async()=>{
 const h=await harness();h.rows.items[0]={...h.rows.items[0],version:1,current:{action:'redo',decision_ref:'d1',version:1}};
 await h.events.get('shell:view')();
 // Event refresh is asynchronous; wait until the actual microtask completes.
 await new Promise(resolve=>setImmediate(resolve));
 await feature.actions['flag-undo']({id:'canonical-incident'},h.ctx);
 const write=h.calls.find(c=>c.options);
 assert.equal(write.path,'/api/features/workshop_flags/corrections');
 assert.equal(write.options.body.supersedes,'d1');
 assert.equal(write.options.body.expected_version,1);
 assert.equal(h.calls.filter(c=>c.options).length,1);h.dispose();
});

test('409 refreshes authoritative current state before next decision',async()=>{
 const h=await harness();
 h.ctx.http=async(path,options)=>{
  if(options) {h.rows.items[0]={...h.rows.items[0],version:1,current:{action:'ok',decision_ref:'other'}};const error=new Error('version changed');error.status=409;throw error;}
  return {incidents:h.rows.items};
 };
 await assert.rejects(feature.actions.flag({id:'canonical-incident',value:'redo'},h.ctx),/version changed/);
 assert.equal(h.flags[0].st,'ok');h.dispose();
});

test('renderer shows unknown, refs, append-only history, evidence and escapes native content',()=>{
 const item=baseItem();
 item.current={action:'redo',decision_ref:'d1',version:1};item.history=[item.current];
 item.effects={d1:{status:'unknown'}};
 const state={expanded:new Set(['canonical-incident']),errors:new Map()};
 const html=flagHTML(item,state);
 assert.match(html,/重派结果未知/);
 assert.match(html,/data-act="flag-undo"/);
 assert.match(html,/查询或继续重派/);
 assert.match(html,/决定历史/);
 assert.match(html,/Source &lt;evidence&gt;/);
 assert.match(html,/e-1 · FAIL · out/);
 assert.doesNotMatch(html,/带着证据重做|已打回/);
 item.current={action:'correct',decision_ref:'d2',version:2,supersedes:'d1'};item.history.push(item.current);
 const corrected=flagHTML(item,state);
 assert.match(corrected,/d2 → d1/);
 assert.match(corrected,/data-v="ok"/);
 assert.match(corrected,/已发生的执行保持原状/);
});


test('a synchronous local rejection clears in-flight state for the next real action',async()=>{
 const h=await harness();
 await assert.rejects(feature.actions['flag-undo']({id:'canonical-incident'},h.ctx),/没有可撤销/);
 await feature.actions.flag({id:'canonical-incident',value:'ok'},h.ctx);
 assert.equal(h.calls.filter(c=>c.options).length,1);h.dispose();
});

test('corrected unresolved history exposes recovery of the original decision',async()=>{
 const h=await harness();
 const redo={action:'redo',decision_ref:'original-ref',version:1,task_id:'task-real'};
 const correction={action:'correct',decision_ref:'correction-ref',version:2,supersedes:'original-ref'};
 h.rows.items[0]={...h.rows.items[0],version:2,current:correction,history:[redo,correction],effects:{'original-ref':{status:'unknown',request_key:'original-key'}}};
 const originalHttp=h.ctx.http;h.ctx.http=async(path,options)=>path.includes('/request-status?')?{status:'started'}:originalHttp(path,options);
 await h.events.get('shell:view')();await new Promise(resolve=>setImmediate(resolve));
 const html=flagHTML(h.rows.items[0],{expanded:new Set(),errors:new Map()});
 assert.match(html,/data-act="flag-redo-retry"[^>]*data-decision-ref="original-ref"/);
 await feature.actions['flag-redo-retry']({id:'canonical-incident',dataset:{decisionRef:'original-ref'}},h.ctx);
 const write=h.calls.find(c=>c.options);
 assert.equal(write.path,'/api/features/workshop_flags/redo');
 assert.deepEqual(write.options.body,{decision_ref:'original-ref'});
 h.dispose();
});

test('historical pending/dispatching/unknown remain recoverable after further decisions',()=>{
 const redo={action:'redo',decision_ref:'original-ref',version:1};
 const correction={action:'correct',decision_ref:'correction-ref',version:2,supersedes:'original-ref'};
 for(const status of ['pending','dispatching','unknown']) {
  const item={...baseItem(),version:3,current:{action:'ok',decision_ref:'ok-ref',version:3},
   history:[redo,correction],effects:{'original-ref':{status}}};
  const html=flagHTML(item,{expanded:new Set(),errors:new Map()});
  assert.match(html,/data-act="flag-redo-retry"[^>]*data-decision-ref="original-ref"/);
 }
});

test('recovery rejects a reference outside this incident without sending it',async()=>{
 const h=await harness();
 const redo={action:'redo',decision_ref:'original-ref',version:1};
 h.rows.items[0]={...h.rows.items[0],version:1,current:redo,history:[redo],effects:{'original-ref':{status:'unknown'}}};
 await h.events.get('shell:view')();await new Promise(resolve=>setImmediate(resolve));
 await assert.rejects(feature.actions['flag-redo-retry']({id:'canonical-incident',dataset:{decisionRef:'foreign-ref'}},h.ctx),/没有可恢复/);
 assert.equal(h.calls.filter(c=>c.options).length,0);
 h.dispose();
});
test('localized redispatch states preserve the original claim and decision reference',()=>{const item=baseItem();item.current={action:'redo',decision_ref:'stable-ref',version:1};item.effects={'stable-ref':{status:'unknown'}};const state={expanded:new Set(),errors:new Map()},en=flagHTML(item,state,{documentElement:{lang:'en'}}),zh=flagHTML(item,state,{documentElement:{lang:'zh'}});assert.match(en,/Redispatch outcome unknown/);assert.match(zh,/重派结果未知/);for(const html of [en,zh]){assert.match(html,/stable-ref/);assert.match(html,/Source &lt;evidence&gt;/)}});

test('supervisor defensive-construction and fake-acceptance kinds localize cleanly',()=>{
  for (const [kind, zhLabel, enLabel] of [
    ['suspected_defensive_construction', '疑似防御性施工', 'Suspected defensive construction'],
    ['suspected_fake_acceptance', '疑似假验收', 'Suspected fake acceptance'],
  ]) {
    const item={...baseItem(),kind};
    const state={expanded:new Set(),errors:new Map()};
    assert.match(flagHTML(item,state,{documentElement:{lang:'zh'}}), new RegExp(zhLabel));
    assert.match(flagHTML(item,state,{documentElement:{lang:'en'}}), new RegExp(enLabel));
  }
});
