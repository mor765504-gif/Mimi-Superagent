import test from 'node:test';
import assert from 'node:assert/strict';
import {createTasks, commandFor} from '../../../web/features/mimi_tasks/client.js';
import {projectWaiting, createWaiting} from '../../../web/shared/tracking/waiting.js';
const task = (version=1,done=false) => ({id:'task:native-1',domain:'task',original_id:'native-1',version,done});

test('typed actions preserve native ids, version and each domain meaning',()=>{
  assert.deepEqual(commandFor(task()),{command:'complete_task',payload:{task_id:'native-1',expected_version:1}});
  assert.equal(commandFor(task(2,true)).command,'reopen_task');
  assert.deepEqual(commandFor(task(),'snooze','2026-11-01').payload,{task_id:'native-1',expected_version:1,until:'2026-11-01'});
  assert.equal(commandFor({domain:'waiting',original_id:'w',version:3,done:false}).payload.status,'done');
  assert.equal(commandFor({domain:'waiting',original_id:'w',version:4,done:true}).payload.status,'waiting');
  assert.equal(commandFor({domain:'waiting',original_id:'w',version:4,done:true,restore_status:'received'}).payload.status,'received');
  assert.deepEqual(commandFor({domain:'event',original_id:'e',version:8,state_revision:2,done:true}),{command:'manage_event_tracking',payload:{event_id:'e',expected_version:8,handled:false,expected_revision:2}});
  assert.equal(commandFor({domain:'subscription',original_id:'r',version:9,done:false}).payload.action,'pause');
  assert.equal(commandFor({domain:'subscription',original_id:'r',version:10,done:true}).payload.action,'resume');
  assert.throws(()=>commandFor({domain:'event'},'cancel_event'));
});

test('inflight double click shares one write and only readback updates checkbox',async()=>{
  let rows=[task()], writes=0, release;
  const gate=new Promise(resolve=>release=resolve);
  const client=createTasks(async(path,options)=>{
    if(!options) return {items:structuredClone(rows)};
    writes++; await gate;
    rows=[task(2,true)]; return {applied:true,task:{status:'done',version:2}};
  },{key:()=> 'stable-key'});
  await client.refresh();
  const first=client.act('task:native-1'), second=client.act('task:native-1');
  assert.equal(first,second); assert.equal(client.items[0].done,false); assert.equal(writes,1);
  release(); await first;
  assert.equal(client.items[0].done,true); assert.equal(client.isPending('task:native-1'),false);
});

test('lost receipt reads before retry and retries original intent after checkbox changed',async()=>{
  const calls=[]; let rows=[task()], lost=true;
  const client=createTasks(async(path,options)=>{
    calls.push({path,body:options?.body});
    if(!options) return {items:structuredClone(rows)};
    if(lost) {lost=false; rows=[task(2,true)]; throw Error('lost receipt');}
    return {applied:false,reason:'already_recorded',task:{status:'done',version:2}};
  },{key:()=> 'original-intent-key'});
  await client.refresh();
  await assert.rejects(client.act('task:native-1'),/lost receipt/);
  assert.equal(client.items[0].done,true);
  await client.act('task:native-1');
  const writes=calls.filter(call=>call.body);
  assert.equal(writes.length,2);
  assert.deepEqual(writes[0],writes[1]);
  assert.equal(writes[1].body.expected_version,1);
  assert.equal(writes[1].body.request_key,'original-intent-key');
  assert.equal(calls[calls.indexOf(writes[1])-1].body,undefined);
});

test('version conflict refreshes authoritative current state without replaying',async()=>{
  let rows=[task()], writes=0;
  const client=createTasks(async(_,options)=>{
    if(!options) return {items:structuredClone(rows)};
    writes++; rows=[task(8,false)];
    return {applied:false,reason:'version_conflict',task:{status:'open',version:8}};
  },{key:()=> 'conflict'});
  await client.refresh();
  const receipt=await client.act('task:native-1');
  assert.equal(receipt.reason,'version_conflict');assert.equal(writes,1);
  assert.equal(client.items[0].version,8);assert.equal(client.items[0].done,false);
});

test('out of order read cannot overwrite a newer read',async()=>{
  let finish; let call=0;
  const client=createTasks(async()=>++call===1 ? new Promise(resolve=>finish=resolve) : {items:[task(9,true)]});
  const old=client.refresh(); await client.refresh();
  finish({items:[task(1,false)]}); await old;
  assert.equal(client.items[0].version,9);
});

test('waiting five-group reuse retains fields and sends actual record/update paths',async()=>{
  const groups=Object.fromEntries(['overdue','quiet','waiting','needs_more','received'].map((group,i)=>[group,[{waiting_id:'w'+i,status:group==='received'?'received':'waiting',counterparty:'Tutor',channel:'email',since:'2026-10-01',expect_by:'2026-10-26',last_event_at:'2026-10-20',version:i+1}]]));
  const projected=projectWaiting(groups);
  assert.equal(projected.length,5);assert.equal(projected[0].group,'overdue');assert.equal(projected[0].status,'waiting');
  assert.equal(projected[4].channel,'email');assert.equal(projected[3].original_id,'w3');
  const calls=[];
  const waiting=createWaiting(async(path,options)=>{calls.push({path,options});return options ? {applied:true} : {waiting_groups:groups};});
  assert.equal((await waiting.read()).length,5);
  await waiting.record({subject:'reply',request_key:'record'});
  await waiting.update({waiting_id:'w0',status:'received',expected_version:1,request_key:'update'});
  assert.equal(calls[1].path,'/api/features/mimi_tasks/commands/record_waiting');
  assert.equal(calls[2].options.body.status,'received');
  await assert.rejects(waiting.update({status:'quiet'}),/Invalid waiting/);
});


test('definitively rejected input can be corrected without a frozen failed intent',async()=>{
  let first=true;const bodies=[];
  const client=createTasks(async(_,options)=>{
    if(!options)return {items:[]};
    bodies.push(options.body);
    if(first){first=false;throw Object.assign(Error('invalid date'),{status:400});}
    return {applied:true,waiting:{waiting_id:'new'}};
  },{key:()=> 'key-'+bodies.length});
  await assert.rejects(client.command('record_waiting',{subject:'reply',expect_by:'bad'},'new-waiting'),/invalid date/);
  await client.command('record_waiting',{subject:'reply',expect_by:'2026-11-01'},'new-waiting');
  assert.equal(bodies[1].expect_by,'2026-11-01');
  assert.notEqual(bodies[0].request_key,bodies[1].request_key);
});
