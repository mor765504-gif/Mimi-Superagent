import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/workshop_redo/feature.js';
import { projectTasks, taskDetail } from '../../../web/shared/workshop/tasks.js';
import {panelFixture} from './panel-fixture.mjs';

const spec = {task_id:'t',repo_id:'r',goal:'original goal',base_sha:'fixed',acceptance_refs:['gate'],auth_refs:['host-grant'],write_set:['src/owned'],dependencies:[]};
const snapshot = {revision:8,tasks:[{spec,state:'RUNNING',current_attempt_id:'a'}],attempts:[{task_id:'t',attempt_id:'a',state:'RUNNING',generation:1,result_refs:['old.log']}],events:[],links:[]};
function setup() {
  const posts=[],ports={panelSub:'tk:t',view:'c0'},body=panelFixture();
  const ctx={auth:{authenticated:true,principal:'operator'},slots:{'p-body':body},
    http:async(_url,options)=>{if(options?.method==='POST'){posts.push(options.body);return {status:'started',linked:true,task_id:'linked',attempt_id:'new'};}return snapshot;},
    prototype:{get:k=>ports[k],set:(k,v)=>ports[k]=v},ui:{toast(){},refresh(){}},on:()=>()=>{},emit(){}};
  return {ctx,posts,ports,body};
}
function input(value) {
  const field={value,focus(){}},editor={open:true,querySelector:()=>field};
  return {payload:{id:'t',element:{closest:()=>editor}},field,editor};
}
test('task UI exposes revised approach editor and preserves same-brief redo',()=>{
  const html=taskDetail(projectTasks(snapshot)[0]);
  assert.match(html,/<textarea[^>]*data-redo-goal/);
  assert.match(html,/workshop:redo-revised/);assert.match(html,/workshop:redo-cancel/);
  assert.match(html,/data-v="redo"/);assert.match(html,/old.log/);
});
test('user-authored goal reaches full existing TaskSpec path without changing host fields',async()=>{
  const {ctx,posts}=setup(),cleanup=await feature.mount(ctx);
  const {payload}=input('  Compare evidence before implementation <safe>  ');
  await feature.actions['workshop:redo-revised'](payload,ctx);
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0].task_spec,{...spec,goal:'Compare evidence before implementation <safe>'});
  assert.equal(spec.goal,'original goal'); assert.equal(posts[0].attempt_id,'a');
  cleanup();
});
test('blank, unchanged and cancel do not dispatch; ordinary redo has no task_spec',async()=>{
  const {ctx,posts}=setup(),cleanup=await feature.mount(ctx);
  for(const value of ['', '   ', 'original goal']) {
    await feature.actions['workshop:redo-revised'](input(value).payload,ctx);
  }
  const cancelled=input('new approach');
  feature.actions['workshop:redo-cancel'](cancelled.payload,ctx);
  assert.equal(cancelled.editor.open,false); assert.equal(cancelled.field.value,'original goal');
  assert.equal(posts.length,0);
  await feature.actions['task:redo']({id:'t'},ctx);
  assert.equal(posts.length,1);assert.equal(posts[0].task_spec,undefined);
  cleanup();
});
test('pending revised intent is visible, replays exact spec, and refuses a competing edit',async()=>{
  const {ctx,posts,ports}=setup();
  ctx.http=async(_url,options)=>{if(options?.method==='POST'){posts.push(options.body);return {status:'pending'};}return snapshot;};
  const cleanup=await feature.mount(ctx),draft='Use retained failure evidence first';
  await feature.actions['workshop:redo-revised'](input(draft).payload,ctx);
  const html=ports.taskDetail(ports.TASKS[0]);
  assert.match(html,/<details data-redo-editor open>/);assert.match(html,/Use retained failure evidence first/);
  assert.match(html,/继续查询重派/);
  await assert.rejects(feature.actions['workshop:redo-revised'](input('Competing new intent').payload,ctx),/尚未确认/);
  assert.equal(posts.length,1);
  await feature.actions['workshop:redo-revised'](input(draft).payload,ctx);
  assert.equal(posts.length,2);assert.deepEqual(posts[0],posts[1]);
  cleanup();
});
