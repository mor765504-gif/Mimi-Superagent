import test from 'node:test';
import assert from 'node:assert/strict';
import {createAcceptanceActions} from '../../../web/features/workshop_accept/actions.js';
import feature, {acceptanceHTML} from '../../../web/features/workshop_accept/feature.js';

const ready = () => ({task_id:'native-task',attempt_id:'attempt-2',expected_revision:7,base_sha:'base',candidate_sha:'input',candidate_input_sha:'input',acceptance_refs:['gate'],state:'NOT_REQUESTED',accepted:false,status:'ready'});
const accepted = body => ({...ready(),...body,run_id:'run',combined_sha:'combined',target_sha:'target',stage:'done',status:'ok',state:'ACCEPTED',accepted:true});
function harness(post) {
  let view=ready(), sends=0;
  const updates=[];
  const ctx={http:async(path,options) => {
    if (!options) return structuredClone(view);
    sends++;
    const result=await post(options.body, v => {view=v;});
    view=result; return result;
  }};
  return {actions:createAcceptanceActions(ctx,(id,v)=>updates.push([id,v])),updates,get sends(){return sends;},set view(v){view=v;}};
}

test('mount owns original task:accept; double click sends once and re-reads Store view',async()=>{
  assert.equal(feature.id,'workshop_accept');
  assert.equal(typeof feature.actions['task:accept'],'function');
  const h=harness(async body=>accepted(body));
  const first=h.actions.run({id:'native-task'}), second=h.actions.run({id:'native-task'});
  assert.equal(first,second);
  assert.equal((await first).accepted,true); assert.equal(h.sends,1);
  assert.equal(h.updates.at(-1)[1].combined_sha,'combined');
});

test('failed, stale and wrong evidence never display acceptance passed',async()=>{
  for (const status of ['failed','stale','blocked','unknown']) {
    const h=harness(async body=>({...accepted(body),accepted:false,state:status.toUpperCase(),status,reason:'actual rejection'}));
    const v=await h.actions.run({id:'native-task'});
    assert.equal(v.accepted,false); assert.doesNotMatch(acceptanceHTML(v,'native-task'),/验收通过/);
    assert.match(acceptanceHTML(v,'native-task'),/actual rejection/);
  }
  assert.doesNotMatch(acceptanceHTML({state:'ACCEPTED',accepted:false},'t'),/验收通过/);
});

test('lost response reads same committed request; reloaded actions do not redispatch',async()=>{
  const h=harness(async(body,setView)=>{setView(accepted(body)); throw new Error('connection lost');});
  assert.equal((await h.actions.run({id:'native-task'})).accepted,true);
  assert.equal((await h.actions.read('native-task')).run_id,'run');
  assert.equal((await h.actions.run({id:'native-task'})).accepted,true);
  assert.equal(h.sends,1);
});

test('unknown verification remains query-only and sources are escaped',async()=>{
  const h=harness(async()=>{throw new Error('must not send');});
  h.view={...ready(),request_key:'existing',run_id:'run-unknown',stage:'verifying',state:'UNKNOWN',status:'unknown'};
  const v=await h.actions.run({id:'native-task'}); assert.equal(v.run_id,'run-unknown'); assert.equal(h.sends,0);
  const html=acceptanceHTML({...v,reason:'<script>bad</script>',checks:[{command_ref:'actual-check',argv:['/python','check.py']}],evidence:[{producer:'p6.verify',command_ref:'actual-check',outcome:'FAIL',output_refs:['/tmp/output'],candidate_sha:'combined'}]},'t');
  assert.match(html,/p6.verify/); assert.match(html,/actual-check/); assert.match(html,/\/tmp\/output/); assert.doesNotMatch(html,/<script>/);
});

test('mount preserves original panel and unsubscribes',async()=>{
  const listeners=new Map(), operations=[];
  let sub='tk:native-task';
  const body={querySelectorAll:()=>[],insertAdjacentHTML:(_where,html)=>operations.push(html)};
  const ctx={http:async()=>ready(),prototype:{get:k=>{assert.equal(k,'panelSub');return sub;}},
    slots:{'p-body':body},on:(name,fn)=>{listeners.set(name,fn);return()=>listeners.delete(name);},emit:()=>{},ui:{toast:()=>{}}};
  const cleanup=await feature.mount(ctx); await new Promise(r=>setTimeout(r,0));
  assert.ok(operations.some(h=>h.includes('总控派验收')));
  assert.equal(listeners.size,1); cleanup(); assert.equal(listeners.size,0);
});

test('explicit stale refusal permits a new request after refreshed revision',async()=>{
  let sends=0,revision=7,body;
  const action=createAcceptanceActions({http:async(_path,options)=>{
    if (!options) return {...ready(),expected_revision:revision};
    sends++; body=options.body;
    if (sends===1) {revision++;throw Object.assign(new Error('state revision changed'),{status:409});}
    return accepted(body);
  }},()=>{});
  await assert.rejects(action.run({id:'native-task'}),/state revision/);
  // This fixture leaves GET unaccepted, so the action's final read stays false;
  // the assertions here are about exact new send identity after known refusal.
  await action.run({id:'native-task'});
  assert.equal(sends,2);assert.equal(body.expected_revision,8);
});
test('English acceptance preserves separate input and combined hashes and unknown state',()=>{const doc={documentElement:{lang:'en'}},view={state:'UNKNOWN',status:'unknown',accepted:false,candidate_input_sha:'input-sha',combined_sha:'combined-sha',target_sha:'target-sha'};const html=acceptanceHTML(view,'t',doc);assert.match(html,/Acceptance status unknown/);assert.match(html,/Input commit input-sha/);assert.match(html,/Combined commit combined-sha/);assert.doesNotMatch(html,/Acceptance passed/)});
