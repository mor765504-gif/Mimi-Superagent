import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import feature from '../../../web/features/routines_guard/feature.js';
import {projectQuota,quotaHTML} from '../../../web/shared/workshop/quota.js';

const now=Date.parse('2026-01-01T00:00:00Z');
test('quota unknown/stale/age/lower-bound stay distinct; no currency inference',()=>{
  const status={sources:{quotas:{source:'fixture-monitor',items:[
    {label:'unknown',remaining_pct:null,status:'unknown'},
    {label:'stale',remaining_pct:91,stale:true,observed_at:'2026-01-01T00:00:00Z'},
    {label:'fresh',remaining_pct:18,observed_at:'2026-01-01T00:00:00Z',reset_at:'2026-01-01T02:00:00Z'},
    {label:'missing-time',remaining_pct:82},
    {label:'old',remaining_pct:90,observed_at:'2025-12-31T00:00:00Z'}]}}};
  const items=projectQuota(status,now);
  assert.deepEqual(items.map(x=>x.available_pct),[null,null,18,null,null]);
  assert.deepEqual(items.map(x=>x.freshness),['unknown','stale','fresh','stale','stale']);
  const html=quotaHTML(items,{execution:{counts:{confirmed:2,lower_bound:true}},usage:{currency:'USD',coverage:'bound_attempts_only',items:[{provider:'p',attempt_id:'x',billing_mode:'subscription',cost:null}]}});
  assert.equal((html.match(/class="meter/g)||[]).length,1);
  assert.match(html,/下界/);assert.match(html,/费用未知/);assert.match(html,/重置/);
  assert.doesNotMatch(html,/0 USD/);
});

test('native audit uses execution/fire identity and leaves missing accounting unknown',()=>{
  const html=quotaHTML([],{usage:{items:[],native_items:[{provider:'hermes',job_id:'native-job',
    execution_id:'execution-1',fire_id:'fire-2',prompt_tokens:17,completion_tokens:null,
    ts:'2026-01-01T00:00:00Z'}]}});
  assert.match(html,/execution-1/);assert.match(html,/fire-2/);
  assert.match(html,/输入 17 \/ 输出 未知/);assert.match(html,/费用未知/);
  assert.match(html,/审计下界/);assert.match(html,/Core attempt 关联未知/);
  assert.doesNotMatch(html,/0 USD|费用 0/);
});

function setup() {
  // Actual frozen prototype renderers, not duplicated UI implementation.
  const frozen=new URL('../../../../sources/workshop-panel.html',import.meta.url);
  const source=fs.readFileSync(fs.existsSync(frozen)?frozen:new URL('../../../web/shell/prototype.js',import.meta.url),'utf8');
  const start=source.indexOf('function routinesHTML('),end=source.indexOf('function renderPanel()',start);
  const original=vm.runInNewContext(source.slice(start,end)+';({routinesHTML,runsHTML,poolsHTML})',{
    esc:s=>String(s??''),isSmall:()=>false,bot:id=>({name:id}),RUNS:[],SPARK:{},POOLS:[]});
  const ports={...original,ROUTINES:[{id:'r1'}],THREADS:{'s1':[{id:'sample',guard:1}]},RUNS:[],SPARK:{},ARTS:{},panelSub:null,panelPrev:null,openPanel(){},renderPanel(){}};
  const listeners=new Map(), calls=[];
  let enabled=true,version=0,guard=null,fail=false;
  const row=()=>({id:'hermes:native',provider:'hermes',job_id:'native',name:'Actual',owner:'a1',session_id:'s1',
    enabled,version,guard,run_count:22,observed_run_count:22,coverage:'complete',last_viewed_at:null,
    runs:[{run_id:'run-1',status:'failed',terminal_at:'2026-01-01T00:00:00Z',result_ref:'ref'}],
    configuration_revision:'revision',should_prompt:!guard,prompt:{deadline:'2026-01-02T00:00:00Z'}});
  const ctx={fixture:true,auth:{authenticated:true,principal:'host-owner'},
    prototype:{get:k=>ports[k],set:(k,v)=>{ports[k]=v;},call:(k,...args)=>ports[k](...args)},
    ui:{refresh(){},toast(){}},emit(){},on:(name,fn)=>{listeners.set(name,fn);return()=>listeners.delete(name);},
    async http(path,options={}) {
      calls.push([path,options]);if(fail)throw new Error('provider unavailable');
      if(path.endsWith('/items'))return {items:[row()]};
      if(path.endsWith('/quota'))return {};
      if(path.endsWith('/usage'))return {items:[]};
      if(path.endsWith('/set_enabled')){enabled=options.body.enabled;version++;}
      if(path.endsWith('/set_guard')){guard={mode:options.body.mode,decision_ref:'decision-1',remind_at_count:42};version++;if(guard.mode==='pause')enabled=false;}
      if(path.endsWith('/undo_guard')){assert.equal(options.body.decision_ref,'decision-1');guard=null;version++;}
      if(path.endsWith('/result'))return {result:{text:'Actual result'},view_token:'view-token',routine:row()};
      return row();
    }};
  return {ctx,ports,calls,fail:()=>{fail=true;}};
}

test('owner actions, native runs renderer, guard undo and result opening exercise actual feature',async()=>{
  const fixture=setup(),{ctx,ports,calls}=fixture;
  const cleanup=await feature.mount(ctx);
  try {
    assert.equal(ports.ROUTINES[0].id,'hermes:native');
    assert.equal(ports.THREADS.s1.length,1);
    assert.equal(ports.THREADS.s1[0].provider,'hermes');
    assert.match(ports.routinesHTML(ports.ROUTINES),/aria-checked="true"/);
    assert.match(ports.runsHTML(['a1']),/run-1/);
    assert.match(ports.runsHTML(['a1']),/routine-result/);
    await feature.actions.guard({id:'hermes:native',dataset:{v:'pause'}},ctx);
    assert.equal(ports.ROUTINES[0].on,false);
    assert.match(ports.THREADS.s1[0].state,/已暂停/);
    await feature.actions['guard-undo']({id:'hermes:native'},ctx);
    const sent=calls.find(([path])=>path.endsWith('/undo_guard'))[1].body;
    assert.equal(sent.expected_version,1);
    assert.equal(sent.decision_ref,'decision-1');assert.equal(sent.principal,undefined);
    await feature.actions['routine-result']({id:'hermes:native',dataset:{runId:'run-1'}},ctx);
    assert.match(ports.panelSub,/^art:routine:/);
    assert.equal(ports.ARTS[ports.panelSub.slice(4)],'Actual result');
    fixture.fail();const before=ports.ROUTINES[0].on;
    await assert.rejects(()=>feature.actions.routine({id:'hermes:native'},ctx),/provider unavailable/);
    assert.equal(ports.ROUTINES[0].on,before);
  }finally{cleanup();}
});
