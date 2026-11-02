import test from 'node:test';
import assert from 'node:assert/strict';
import { projectTasks, taskDetail, tasksHTML } from '../../../web/shared/workshop/tasks.js';
import { createWorkshopActions } from '../../../web/shared/workshop/collect.js';
import feature from '../../../web/features/workshop_redo/feature.js';

const snapshot = () => ({revision:8,tasks:[{spec:{task_id:'t',goal:'<goal>',dependencies:['dep']},state:'BLOCKED',current_attempt_id:'a'}],
  attempts:[{task_id:'t',attempt_id:'old',generation:1,state:'FAILED',result_refs:['old-failure.log']},
    {task_id:'t',attempt_id:'a',generation:2,state:'UNKNOWN',runner_ref:'runner',result_refs:[]}],
  events:[{task_id:'t',seq:9,event_id:'e',event_type:'transition',observed_at:10,occurred_at:null,attempt_id:'a',payload:{payload:{state:'UNKNOWN'}}}],
  links:[{source_task_id:'t',old_attempt_id:'old',task_id:'t',attempt_id:'a'}]});

function setup(http) {
  const saved = new Map();
  const storage = {getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)};
  const emitted = [];
  const ctx = {auth:{authenticated:true,principal:'host'},http,emit:(...args)=>emitted.push(args),
    prototype:{get:()=>[{id:'worker-ui-id',task_id:'t',attempt_id:'a'}]}};
  return {ctx,storage,emitted};
}

test('projection preserves native IDs, old failure evidence and real event time without at',()=>{
  const [t] = projectTasks(snapshot());
  assert.equal(t.attempt_id,'a'); assert.equal(t.at,undefined);
  assert.equal(t.events[0].event_id,'e');
  const html = taskDetail(t);
  assert.match(html,/old-failure.log/); assert.match(html,/UNKNOWN/);
  assert.match(html,/记录时间/); assert.match(html,/data-v="redo"/);
  assert.match(html,/&lt;goal&gt;|BLOCKED/); assert.doesNotMatch(tasksHTML([t]),/<goal>/);
  assert.match(html,/dep/); assert.doesNotMatch(html,/STEPS/);
});

test('pending/lost acknowledgements retain request identity through reload; clicks coalesce',async()=>{
  const bodies=[]; let resolve;
  const {ctx,storage} = setup((_url,{body})=>{bodies.push(body);return new Promise(r=>resolve=r);});
  const actions = createWorkshopActions(ctx,{storage,keygen:()=> 'fixed-key'});
  actions.setTasks(projectTasks(snapshot()));
  const first=actions.run('redo',{id:'t'}), duplicate=actions.run('redo',{id:'t'});
  assert.equal(bodies.length,1);
  resolve({status:'pending'}); await Promise.all([first,duplicate]);
  ctx.http=async(_url,{body})=>{bodies.push(body);throw Object.assign(new Error('lost ack'),{status:503});};
  await assert.rejects(actions.run('redo',{id:'t'}),/lost ack/);
  ctx.http=async(_url,{body})=>{bodies.push(body);return {status:'started',attempt_id:'new'};};
  const reloaded = createWorkshopActions(ctx,{storage,keygen:()=>{throw new Error('must retain key');}});
  reloaded.setTasks(projectTasks({...snapshot(),revision:19}));
  await reloaded.run('redo',{id:'t'});
  assert.equal(bodies.length,3); assert.deepEqual(bodies[0],bodies[2]);
});

test('worker action resolves actual task/attempt fields and refuses display-name guess',async()=>{
  const bodies=[];
  const {ctx,storage}=setup(async(_url,{body})=>{bodies.push(body);return {status:'pending'};});
  const actions=createWorkshopActions(ctx,{storage,keygen:()=> 'k'}); actions.setTasks(projectTasks(snapshot()));
  await actions.run('collect',{id:'worker-ui-id',dataset:{act:'wcollect'}});
  assert.equal(bodies[0].task_id,'t'); assert.equal(bodies[0].attempt_id,'a');
  await assert.rejects(actions.run('redo',{id:'<goal>',dataset:{act:'wredo'}}),/task_id/);
});

test('unknown startup is displayed truthfully and does not clear receipt',async()=>{
  let calls=0;
  const {ctx,storage}=setup(async()=>({status:'unknown',attempt_id:'new'}));
  const actions=createWorkshopActions(ctx,{storage,keygen:()=>String(++calls)});
  actions.setTasks(projectTasks(snapshot()));
  assert.equal((await actions.run('redo',{id:'t'})).status,'unknown');
  await actions.run('redo',{id:'t'}); assert.equal(calls,1);
  assert.deepEqual(Object.keys(feature.actions).sort(),['task:collect','task:redo','workshop:redo-cancel','workshop:redo-revised','workshop:refresh']);
});

test('mount preserves prototype renderer ports, projects c0 panel and clears fake tasks on errors',async()=>{
  const ports={TASKS:[],WORKERS:[],panelSub:null,view:'c0',tasksHTML:()=>'',taskSummary:()=>'',taskDetail:()=>'',taskHTML:()=>''};
  const original=ports.taskDetail, events=new Map();
  const body={innerHTML:''}, title={textContent:''}; let fail=false;
  const ctx={auth:{authenticated:true,principal:'p'},http:async()=>{if(fail)throw new Error('offline');return snapshot();},
    prototype:{get:k=>ports[k],set:(k,v)=>ports[k]=v},slots:{'p-body':body,'p-title':title},
    ui:{toast(){},refresh(){}},emit(){},on:(name,fn)=>{events.set(name,fn);return ()=>events.delete(name);}};
  const cleanup=await feature.mount(ctx);
  assert.equal(ports.TASKS[0].id,'t'); assert.match(body.innerHTML,/&lt;goal&gt;/);
  events.get('shell:render-panel')({panelSub:'tk:t',element:body});
  assert.match(body.innerHTML,/old-failure.log/); assert.match(body.innerHTML,/data-v="collect"/);
  let refreshes=0;
  ctx.http=async(_url,options)=>{
    if(options?.method==='POST') throw Object.assign(new Error('stale revision'),{code:'STALE_STATE'});
    refreshes++; return snapshot();
  };
  await assert.rejects(feature.actions['task:redo']({id:'t'},ctx),/stale revision/);
  assert.equal(refreshes,1);
  ctx.http=async()=>{if(fail)throw new Error('offline');return snapshot();};
  fail=true; await feature.actions['workshop:refresh']({},ctx);
  assert.deepEqual(ports.TASKS,[]); assert.match(body.innerHTML,/offline/);
  cleanup(); assert.equal(ports.taskDetail,original); assert.equal(events.size,0);
});
