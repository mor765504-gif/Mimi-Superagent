import test from 'node:test';
import assert from 'node:assert/strict';
import {projectWorkers,workerDetail} from '../../../web/shared/workshop/workers.js';
import {projectQuota,quotaHTML} from '../../../web/shared/workshop/quota.js';
import {laneOf,taskDetail} from '../../../web/shared/workshop/tasks.js';
test('English fixed state explanations keep unknown, exit and user data distinct',()=>{
 const previous=globalThis.document;globalThis.document={documentElement:{lang:'en'}};
 try {
  const raw={state:'CANCEL_REQUESTED',attempt_id:'a',task_id:'t',observed_at:1,model:'模型未知',goal:'权限',claims:['x'],output_refs:[],current:true};
  const snapshot={workers:[raw],source:'Control',observed_at:1};const worker=projectWorkers(snapshot)[0];
  let html=workerDetail(worker,snapshot,null,[]);assert.match(html,/>CANCEL_REQUESTED · awaiting exit confirmation</);assert.match(html,/模型未知/);assert.match(html,/权限/);assert.doesNotMatch(html,/>Stopped · exit confirmed</);
  html=workerDetail({...worker,state:'UNKNOWN'},snapshot,null,[]);assert.match(html,/>UNKNOWN · resources still claimed</);assert.doesNotMatch(html,/>Stopped · exit confirmed</);
  assert.equal(laneOf({state:'RUNNING',attempt:{state:'CANCELLED'}}).label,'已停止');
  const items=projectQuota({sources:{quotas:{source:'test',items:[{label:'额度来源未标明',remaining_pct:null}]}}});
  html=quotaHTML(items);assert.match(html,/>额度来源未标明</);assert.match(html,/>Remaining Unknown</);
  const task={id:'t',state:'BLOCKED',owner:'x',spec:{goal:'权限'},attempts:[],events:[],links:[],dependencies:[]};html=taskDetail(task);assert.match(html,/>Redo with a revised approach</);assert.match(html,/>权限<\/textarea>/);
 } finally {if(previous===undefined)delete globalThis.document;else globalThis.document=previous;}
});
