import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/mimi_today_brief/feature.js';
import {todayHTML,scheduleHTML} from '../../../web/features/mimi_today_brief/view.js';
import {createSchedule,projectionStatus} from '../../../web/shared/tracking/schedule.js';

const time='2026-10-25T23:30:00Z';
const model = () => ({date:'2026-10-26',weekday:'周一',timezone:'+08:00',as_of:time,
  tasks:{status:'ok',as_of:time,today:[{task_id:'native-task',title:'Today <task>',due_at:'2026-10-26',status:'open'}],overdue:[],upcoming_count:2,undated_count:0,snoozed_count:0},
  waiting:{status:'ok',as_of:time,received:[{waiting_id:'native-waiting',subject:'A reply',status:'received',expect_by:'2026-10-26'}],waiting_count:1,needs_more_count:0},
  schedule:{status:'ok',as_of:time,today_commitments:[{event_id:'event-one',title:'Meeting',starts_at:'2026-10-26T09:00:00+08:00',ends_at:'2026-10-26T10:00:00+08:00',status:'confirmed'}],today_work:[{plan_id:'plan-one',title:'Writing',plan_date:'2026-10-26',minutes:90,status:'locked'}],lock_conflicts:[{task_id:'native-task',plan_date:'2026-10-26'}],unplaced:[{task_id:'unplaced-one',missing_minutes:120}],unfinished_yesterday:[{task_id:'old-task',plan_date:'2026-10-25'}],last_plan_run:{plan_run_id:'run-one'}},
  feed:{status:'ok',as_of:time,unread_count:3,version:7,items:[{content_id:'bilibili:BV-real-id',title:'Native feed',provider:'bilibili',unread:true}]},
  goals:{status:'ok',as_of:time,items:[{goal_id:'native-goal',title:'Goal',remaining_steps:2}]},
  morning:{status:'ok',as_of:time,job_id:'morning-real',job:{id:'morning-real',name:'Morning',schedule:'45 7 * * 1-5',timezone:'Asia/Shanghai',enabled:true,last_output:'Actual output'}}});

function context() {
  const body={innerHTML:''}, title={}, back={}, listeners=new Map(), events=new Map(), calls=[], toasts=[];
  const ports={panelSub:null,ring:()=>'<svg class="ring"></svg>',isMimiView:()=>true,showPanelWide:()=>calls.push('open'),todayHTML:()=>'',renderPanel:()=>{},view:'mimi'};
  const ctx={slots:{'p-body':body,'p-title':title,'sub-back':back},root:{querySelector:()=>null,addEventListener:(n,fn)=>listeners.set(n,fn),removeEventListener:n=>listeners.delete(n),contains:()=>true},
    prototype:{get:n=>ports[n],set:(n,v)=>ports[n]=v,call:(n,...args)=>ports[n](...args)},
    on:(n,fn)=>{events.set(n,fn);return ()=>events.delete(n);},emit:(n,p)=>{calls.push({n,p});events.get(n)?.(p);},
    ui:{toast:s=>toasts.push(s)},async http(path,options){calls.push({path,options});if(path.endsWith('/today'))return ctx.model;if(path.includes('/schedule/'))return {status:'ok',data:{applied:false,reason:'version_conflict'}};return {status:'ok',data:{commitments:[],day_plans:{}}};},model:model()};
  return {ctx,body,ports,events,calls,toasts};
}

test('real renderer keeps dates, native IDs, source times, different schedule semantics and actual cron',()=>{
  const html=todayHTML(model());
  for(const value of ['2026-10-26','+08:00','native-task','native-waiting','received','90 分钟','锁定冲突','run-one','bilibili:BV-real-id','还差 2 步','45 7 * * 1-5','Actual output',time]) assert.ok(html.includes(value),value);
  assert.ok(html.includes('Today &lt;task&gt;'));
  assert.ok(!html.includes('工作日 8:00'));
  assert.ok(!html.includes('周末不发'));
});
test('unknown, stale, missing and explicit empty remain distinct',()=>{
  let m=model();m.feed={status:'unavailable',as_of:time,error:'offline'};m.goals={status:'unknown',as_of:time};m.tasks={status:'unknown',as_of:time};
  let html=todayHTML(m);assert.ok(html.includes('新内容 unknown'));assert.ok(html.includes('待办 unknown'));assert.ok(html.includes('offline'));assert.ok(!html.includes('没有新内容'));
  m.feed={status:'empty',as_of:time,unread_count:0,items:[]};html=todayHTML(m);assert.ok(html.includes('0 条新内容'));assert.ok(html.includes('没有新内容'));
});
test('mounted actions navigate stable IDs, retain conflicts, refresh after actual domain receipts, clean up',async()=>{
  const {ctx,body,ports,events,calls}=context();const old=ports.renderPanel;
  const dispose=await feature.mount(ctx);
  assert.ok(body.innerHTML.includes('native-task'));
  await feature.actions['today-open']({id:'native-task',dataset:{kind:'task'}},ctx);
  assert.equal(ports.panelSub,'today:detail');assert.ok(body.innerHTML.includes('data-id="native-task"'));
  assert.ok(body.innerHTML.includes('data-act="track" data-id="task:native-task"'));
  assert.equal(calls.find(x=>x.n==='today:navigate').p.kind,'task');
  ports.panelSub=null;ctx.model={...model(),feed:{status:'ok',as_of:time,unread_count:1,items:[]}};
  events.get('feed:changed')({version:8});await new Promise(resolve=>setImmediate(resolve));
  assert.ok(body.innerHTML.includes('1 条新内容'));
  await feature.actions['today-schedule']({},ctx);
  const receipt=await feature.actions['today-confirm']({id:'event-one',dataset:{version:'7'}},ctx);
  assert.equal(receipt.data.reason,'version_conflict');
  assert.ok(body.innerHTML.includes('version_conflict'));
  assert.deepEqual(calls.find(x=>x.path?.endsWith('/confirm_event')).options.body,{event_id:'event-one',expected_version:7});
  dispose();assert.equal(ports.renderPanel,old);assert.equal(events.size,0);
});
test('transport failure removes cached successful summary',async()=>{
  const {ctx,body}=context();const dispose=await feature.mount(ctx);
  ctx.http=async()=>{throw new Error('lost source');};
  await assert.rejects(feature.actions['today-refresh']({},ctx),/lost source/);
  assert.ok(body.innerHTML.includes('unavailable'));assert.ok(!body.innerHTML.includes('3 条新内容'));dispose();
});
test('real schedule adapter preserves request/version, unknown and etag conflict receipts',async()=>{
  let sent;const receipt={status:'ok',data:{applied:false,reason:'version_conflict'}};
  const adapter=createSchedule(async(path,options)=>{sent={path,options};return receipt;});
  assert.equal(await adapter.command('confirm_event',{event_id:'stable',expected_version:3}),receipt);
  assert.deepEqual(sent.options.body,{event_id:'stable',expected_version:3});
  assert.equal(projectionStatus({drift:[{kind:'etag_changed_during_write'}]}),'conflict');
  assert.equal(projectionStatus({created:1,events:{}}),'unknown');
  assert.equal(projectionStatus({readback_mismatch:['event:one']}),'readback_mismatch');
  assert.ok(scheduleHTML({status:'unavailable',error:'offline'},null).includes('record_event'));
});
test('local clock renders native UTC events in panel zone and date-only tasks retain their date',async()=>{
  const {localTime}=await import('../../../web/features/mimi_today_brief/view.js');
  assert.equal(localTime('2026-10-25T23:30:00Z','+08:00'),'2026-10-26 07:30 +08:00');
  assert.equal(localTime('2026-10-26','-05:00'),'2026-10-26');
  const m=model();m.schedule.today_commitments[0].starts_at='2026-10-26T01:00:00Z';
  assert.ok(todayHTML(m).includes('2026-10-26 09:00 +08:00'));
  m.feed.items=[];
  assert.ok(todayHTML(m).includes('未读 3 条 · 内容列表未提供'));
  assert.ok(!todayHTML(m).includes('没有新内容'));
});
test('form retry keeps record request key when Core write succeeds but readback fails',async()=>{
  const {ctx}=context();
  let submitHttp=ctx.http;
  ctx.http=(...args)=>submitHttp(...args);
  const forms=new Map();
  const add=ctx.root.addEventListener;ctx.root.addEventListener=(name,fn)=>{forms.set(name,fn);add(name,fn);};
  const dispose=await feature.mount(ctx);
  const NativeFormData=globalThis.FormData;
  globalThis.FormData=class { constructor(form){return new Map(Object.entries(form.values));} };
  try {
    const requests=[];let writes=0;
    const values={title:'retry event',starts_at:'2026-10-26T09:00:00+08:00',ends_at:'2026-10-26T10:00:00+08:00',kind:'FIXED'};
    submitHttp=async(path,options)=>{
      if(path.endsWith('/record_event')){requests.push(options.body);writes++;return {status:'ok',data:{applied:writes===1,reason:writes===1?null:'already_recorded'}};}
      if(writes===1)throw new Error('readback lost');
      return path.endsWith('/today')?model():{status:'ok',data:{commitments:[],day_plans:{}}};
    };
    function event(){const form={dataset:{todayForm:'record_event'},values};return {target:{closest:()=>form},preventDefault(){},stopPropagation(){}};}
    await forms.get('submit')(event());
    await forms.get('submit')(event());
    assert.equal(requests.length,2);assert.ok(requests[0].request_key);
    assert.equal(requests[0].request_key,requests[1].request_key);
  } finally {globalThis.FormData=NativeFormData;dispose();}
});


test('Mimi session binding refreshes Today after initial bootstrap',async()=>{
 const {ctx,body,events,calls}=context();const dispose=await feature.mount(ctx);const before=calls.filter(x=>x.path?.endsWith('/today')).length;
 ctx.model={...model(),date:'2026-11-05'};events.get('chat:session')({view:'mimi',session_id:'new-session'});await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls.filter(x=>x.path?.endsWith('/today')).length,before+1);assert.match(body.innerHTML,/2026-11-05/);dispose();
});
