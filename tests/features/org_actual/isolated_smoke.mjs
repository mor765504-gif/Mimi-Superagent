// Actual action -> HTTP -> mount-v1 adapter -> Core -> U15 readback.
// Run with isolated_app.py on owned port 18460. Seeded events are fixtures.
import assert from 'node:assert/strict';
import feature from '../../../web/features/org_actual/feature.js';
import {createRuntime} from '../../../../I0/web/shell/runtime.js';
const port=process.argv[2] || '18460';assert.ok(['18460','18469'].includes(port));
const base=`http://127.0.0.1:${port}`;
async function http(path,options={}){
  const response=await fetch(base+path,{method:options.method || 'GET',headers:{'Content-Type':'application/json'},body:options.body?JSON.stringify(options.body):undefined});
  const body=await response.json();if(!response.ok)throw Object.assign(new Error(body.error.message),{status:response.status,...body.error});return body;
}
function runtime(){
  const store={view:'mimi',orgMode:'actual',orgView:'list',orgCollab:false,orgSel:null,CALLS:[],PROPOSALS:[],GROUPS:[],GR:{},treeLayout(){},nodeMark(){},graphTip(){},graphMount(){}};
  const root={id:'app',querySelectorAll:()=>[],querySelector:()=>null};
  const app=createRuntime({http,root,fixture:false,auth:{authenticated:true,principal:'isolated-test-owner'},ui:{toast(){},refresh(){}}});
  app.attachPrototype({get:key=>store[key],set:(key,value)=>{store[key]=value;},call:(key,...args)=>store[key](...args)});
  return {app,store};
}
const initial=await http('/api/features/org_actual/snapshot');
assert.equal(initial.history.counts[0].count,7);
assert.equal(initial.history.coverage.status,'partial');
const caller=initial.proposals.find(p=>p.operations[0]?.op==='add_caller');assert.ok(caller);
const {app}=runtime();await app.mount(feature,'org_actual');
const accept=await app.ctx.dispatch('prop',{id:caller.proposal_id,value:'ok'});
let formal=await http('/api/features/org_formal/registry');
assert.ok(formal.seats.find(s=>s.id==='sec').called_via.includes('c0'));
assert.equal(formal.version,accept.after_version);
const fresh=runtime();await fresh.app.mount(feature,'org_actual');
assert.equal(fresh.store.PROPOSALS.find(p=>p.id===caller.proposal_id).st,'ok');
const undo=await fresh.app.ctx.dispatch('prop-undo',{id:caller.proposal_id});
assert.equal(undo.correction_of,accept.decision_ref);
formal=await http('/api/features/org_formal/registry');
assert.equal(formal.version,initial.registry_version);
assert.deepEqual(formal.seats.find(s=>s.id==='sec').called_via,['mimi']);
await app.ctx.dispatch('org-actual-refresh');
const created=await app.ctx.dispatch('prop',{id:'create-transcribe',value:'ok'});
formal=await http('/api/features/org_formal/registry');assert.equal(formal.version,created.after_version);
assert.equal(formal.seats.find(s=>s.id==='zhuanxie').name,'转写');
const removed=await app.ctx.dispatch('prop-undo',{id:'create-transcribe'});
formal=await http('/api/features/org_formal/registry');assert.equal(formal.seats.some(s=>s.id==='zhuanxie'),false);
const report={status:'PASS',stage:'isolated_real_application_seeded_fixture_observations',expected:'Native actions persist caller/seat changes, fresh mount and U15 readback, versioned correction',
  actual:'7 observed calls; partial coverage; caller and create-seat accept/undo verified across real HTTP, fresh mount and U15 registry reader',
  evidence:{accept,undo,created,removed,final_registry_version:formal.version},suspected_class:null,reproducibility:'node tests/features/org_actual/isolated_smoke.mjs',downstream_impact:['U15','I0'],
  visual_ui:'NOT_RUN',live:'NOT_RUN',independent_acceptance:'NOT_RUN'};
console.log(JSON.stringify(report,null,2));app.dispose();fresh.app.dispose();
