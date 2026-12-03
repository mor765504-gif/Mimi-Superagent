import test, {beforeEach} from 'node:test';
beforeEach(()=>{const values=new Map();Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});});
import assert from 'node:assert/strict';
import feature, {verifiedDelivery, renderDelivery} from '../../../web/features/workshop_deliver/feature.js';
import {artifactKey,renderArtifacts,renderPreview} from '../../../web/shared/workshop/artifacts.js';

const base={task_id:'t1',session_id:'s1',run_id:'r1',op_id:'r1',request_key:'r1',target_ref:'target:isolated',action_ref:'cas',expected_version:'old',desired_version:'new',observed_version:'old',result_refs:[],state:'READY'};
function setup(http) {
  const events=[];
  const ctx={http,auth:{authenticated:true,principal:'owner'},slots:{},root:{querySelector:()=>null},
    emit:(name,data)=>events.push({name,data}),on:()=>()=>{}, ui:{toast(){}},
    prototype:{get:name=>name==='TASKS'?[{id:'t1',at:4}]:null,
      call:(name,t)=>`<div class="prog">native phase ${t.at}</div>`}};
  return {ctx,events};
}

test('accepted is pending; only authoritative equal version + receipt produces delivered',()=>{
  const {ctx}=setup();
  assert.equal(verifiedDelivery(base),false);
  assert.doesNotMatch(renderDelivery(base,{at:4},ctx),/class="tdone"/);
  const nominal={...base,state:'SUCCEEDED',observed_version:'wrong',result_refs:['receipt']};
  assert.doesNotMatch(renderDelivery(nominal,{at:5},ctx),/class="tdone"/);
  assert.match(renderDelivery(nominal,{at:5},ctx),/native phase 4/);
  const delivered={...nominal,observed_version:'new'};
  assert.equal(verifiedDelivery(delivered),true);
  assert.match(renderDelivery(delivered,{at:4},ctx),/class="tdone"/);
  // Fixed original chainHTML completes only at STEPS.length (six), not index 5.
  assert.match(renderDelivery(delivered,{at:4},ctx),/native phase 6/);
});

test('original task:deliver action deduplicates pending clicks and preserves binding',async()=>{
  const calls=[];let release;
  const response=new Promise(r=>release=r);
  const {ctx}=setup(async(path,options)=>{
    calls.push({path,options});
    if(path.includes('/binding?')) return base;
    return response;
  });
  await feature.mount(ctx);
  const one=feature.actions['task:deliver']({id:'t1'},ctx);
  const two=feature.actions['task:deliver']({id:'t1'},ctx);
  release({...base,state:'UNKNOWN'});
  assert.equal((await one).state,'UNKNOWN');await two;
  const posts=calls.filter(x=>x.options?.method==='POST');assert.equal(posts.length,1);
  assert.deepEqual(posts[0].options.body,{task_id:'t1',session_id:'s1',run_id:'r1',request_key:'r1',op_id:'r1',target_ref:'target:isolated',action_ref:'cas',expected_target_version:'old'});
});

test('reload/unknown/dropped reply only query the same op_id',async()=>{
  const calls=[]; const {ctx,events}=setup(async(path,options)=>{
    calls.push({path,options});
    if(path.includes('/binding?')) return {...base,state:'UNKNOWN'};
    throw Object.assign(new Error('lost'),{code:'NETWORK'});
  });
  await feature.mount(ctx);
  await assert.rejects(feature.actions['task:deliver']({id:'t1'},ctx),/lost/);
  assert.ok(calls[1].path.endsWith('/reconcile'));
  assert.equal(calls[1].options.body.op_id,'r1');
  assert.equal(events.at(-1).data.state,'UNKNOWN');
  assert.equal(events.at(-1).data.delivered,false);
});

test('lost execute reply persists original target version for explicit same-operation reconciliation',async()=>{
  const before=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage'), values=new Map();
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});
  try {
    const calls=[];const first=setup(async(path,options)=>{calls.push({path,options});if(path.includes('/binding?'))return base;throw Object.assign(new Error('lost'),{status:503});});
    first.ctx.auth.profile='default';await feature.mount(first.ctx);
    await assert.rejects(feature.actions['task:deliver']({id:'t1'},first.ctx),/lost/);
    const second=setup(async(path,options)=>{calls.push({path,options});return {...base,state:'SUCCEEDED',observed_version:'new',result_refs:['proof']};});
    second.ctx.auth.profile='default';await feature.mount(second.ctx);
    const result=await feature.actions['delivery-query']({id:'t1'},second.ctx);
    assert.equal(result.state,'SUCCEEDED');assert.ok(calls.at(-1).path.endsWith('/reconcile'));
    assert.equal(calls.at(-1).options.body.expected_target_version,'old');
    assert.equal(calls.filter(c=>c.path.endsWith('/execute')).length,1);
  } finally {if(before)Object.defineProperty(globalThis,'sessionStorage',before);else delete globalThis.sessionStorage;}
});

test('authoritative not-started retains history and waits for explicit execution',async()=>{
  const before=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage'), values=new Map();
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});
  try {
    const calls=[];let fail=true;
    const {ctx}=setup(async(path,options)=>{calls.push(path);if(path.includes('/binding?'))return base;if(path.endsWith('/execute')&&fail){fail=false;throw Object.assign(new Error('lost'),{status:503});}if(path.endsWith('/reconcile'))return {...base,state:'NOT_STARTED',reason:'no_durable_intent'};return {...base,state:'UNKNOWN'};});
    ctx.auth.profile='default';await feature.mount(ctx);
    await assert.rejects(feature.actions['task:deliver']({id:'t1'},ctx),/lost/);
    assert.equal((await feature.actions['delivery-query']({id:'t1'},ctx)).state,'NOT_STARTED');
    assert.equal(calls.filter(x=>x.endsWith('/execute')).length,1);
    await feature.actions['task:deliver']({id:'t1'},ctx);
    assert.equal(calls.filter(x=>x.endsWith('/execute')).length,2);
  } finally {if(before)Object.defineProperty(globalThis,'sessionStorage',before);else delete globalThis.sessionStorage;}
});

test('backend inconsistent success is visibly UNKNOWN',async()=>{
  const {ctx}=setup(async path=>path.includes('binding?')?base:{...base,state:'SUCCEEDED',result_refs:['ref'],observed_version:'other'});
  await feature.mount(ctx);
  assert.equal((await feature.actions['task:deliver']({id:'t1'},ctx)).state,'UNKNOWN');
});

test('GitHub refresh is read-only and artifact preview only selects producer references',async()=>{
  const okSha256='2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c49699a4f1df';
  const scriptSha256='5b63e5b2097fc6906601e85e381d998a7db971aca73c9213dc2b107ccab734d4';
  const ref={source_ref:{provider:'test',id:'material'},revision:1,sha256:okSha256,mime:'text/plain',original_name:'report.txt',blob_ref:'blob1',fetched_at:'2026-10-26T00:00:00Z',locators:[],kind:'original'};
  const scriptRef={...ref,sha256:scriptSha256};
  const calls=[];const {ctx}=setup(async(path,options)=>{
    calls.push({path,options});
    if(path.includes('/artifacts?'))return {items:[{name:'report.txt',material_ref:ref}]};
    if(path.endsWith('/preview'))return {material_ref:ref,content_base64:'b2s=',bytes:2};
    return {};
  });
  await feature.mount(ctx);
  await feature.actions['delivery-github']({id:'t1'},ctx);
  assert.deepEqual(calls.map(x=>x.path.split('/workshop_deliver/')[1]),['github/refresh','github?task_id=t1']);
  await feature.actions.art({id:artifactKey({material_ref:ref}),dataset:{taskId:'t1'}},ctx);
  assert.deepEqual(calls.at(-1).options.body.material_ref,ref);
  await assert.rejects(feature.actions.art({id:'/private/secret',dataset:{taskId:'t1'}},ctx),/未授权/);
  assert.match(renderPreview({material_ref:scriptRef,content_base64:'PHNjcmlwdD4=',bytes:8}),/&lt;script&gt;/);
  assert.throws(()=>renderPreview({preview_url:'javascript:alert(1)'}),/未提供/);
  assert.throws(()=>renderPreview({preview_url:'/api/\\evil'}),/未提供/);
  assert.match(renderArtifacts([{name:'<script>',material_ref:ref}],'t1'),/&lt;script&gt;/);
});

test('authoritative refusal stays distinct from uncertain transport loss',async()=>{
  const {ctx,events}=setup(async path=>{
    if(path.includes('/binding?')) return base;
    throw Object.assign(new Error('not accepted'),{status:409,code:'candidate_not_accepted'});
  });
  await feature.mount(ctx);
  await assert.rejects(feature.actions['task:deliver']({id:'t1'},ctx),/not accepted/);
  assert.equal(events.at(-1).data.state,'NOT_READY');
});

test('native run artifact action resolves a real output_ref without a task panel',async()=>{
  const ref={source_ref:{id:'artifact'},revision:'1',sha256:'2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c49699a4f1df',mime:'text/plain',original_name:'r.txt',blob_ref:'blob',fetched_at:'2026-10-26T00:00:00Z',locators:[],kind:'original'};
  const calls=[];const {ctx}=setup(async(path,options)=>{
    calls.push({path,options});
    if(path.includes('/artifact?')) return {task_id:'t1',item:{name:'r.txt',output_ref:'output:r',material_ref:ref}};
    return {material_ref:ref,content_base64:'b2s=',bytes:2};
  });
  await feature.mount(ctx);
  await feature.actions.art({id:'output:r'},ctx);
  assert.match(calls[0].path,/artifact\?output_ref=output%3Ar$/);
  assert.equal(calls[1].options.body.task_id,'t1');
});
test('English delivery distinguishes accepted, unknown and verified delivery',()=>{const {ctx}=setup();ctx.root.ownerDocument={documentElement:{lang:'en'}};const accepted=renderDelivery({...base,state:'ACCEPTED'},{at:4},ctx),unknown=renderDelivery({...base,state:'UNKNOWN'},{at:4},ctx),success=renderDelivery({...base,state:'SUCCEEDED',observed_version:'new',result_refs:['receipt']},{at:4},ctx);assert.match(accepted,/Accepted for processing/);assert.doesNotMatch(accepted,/Delivered<\/span>/);assert.match(unknown,/Outcome unknown/);assert.match(success,/Delivery succeeded/);assert.match(success,/Delivered<\/span>/);assert.match(success,/receipt/);});

test('GitHub status only reads the existing snapshot; refresh stays explicit',async()=>{
  const calls=[];const {ctx}=setup(async(path,options)=>{calls.push({path,options});return {status:'unknown',reason:'not_refreshed'};});
  await feature.mount(ctx);
  const result=await feature.actions['delivery-github']({id:'t1',dataset:{v:'status'}},ctx);
  assert.equal(result.reason,'not_refreshed');
  assert.deepEqual(calls.map(c=>c.path.split('/workshop_deliver/')[1]),['github?task_id=t1']);
  assert.equal(calls[0].options,undefined);
  assert.match(renderDelivery(base,{at:4},ctx),/data-v="status"/);
});

test('settled delivery retains history and permits a distinct host READY candidate after reload',async()=>{
  const before=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage'),values=new Map(),calls=[];
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});
  const next={...base,run_id:'r2',op_id:'r2',request_key:'r2',expected_version:'new',desired_version:'newer',observed_version:'new'};
  let binding=base;
  const http=async(path,options)=>{
    calls.push({path,body:options?.body});
    if(path.includes('/binding?')) return binding;
    const view=options.body.op_id==='r1'?base:next;
    return {...view,state:'SUCCEEDED',observed_version:view.desired_version,result_refs:['proof:'+view.op_id]};
  };
  try{
    const first=setup(http);first.ctx.auth.profile='default';const dispose=await feature.mount(first.ctx);
    await feature.actions['task:deliver']({id:'t1'},first.ctx);dispose();
    binding=next;
    const second=setup(http);second.ctx.auth.profile='default';await feature.mount(second.ctx);
    await feature.actions['delivery-load']({id:'t1'},second.ctx);
    const result=await feature.actions['task:deliver']({id:'t1'},second.ctx);
    assert.equal(result.op_id,'r2');
    assert.deepEqual(calls.filter(c=>c.path.endsWith('/execute')).map(c=>c.body.op_id),['r1','r2']);
    const persisted=JSON.parse([...values.values()][0]).data[0][1];
    assert.equal(persisted.history[0].response.op_id,'r1');
    assert.equal(persisted.history[0].response.state,'SUCCEEDED');
  }finally{if(before)Object.defineProperty(globalThis,'sessionStorage',before);else delete globalThis.sessionStorage;}
});

test('matched terminal responses permit distinct READY candidates while same operation remains recovery-only',async()=>{
  for(const terminal of ['SUCCEEDED','FAILED','STALE','DENIED','BLOCKED']){
    let binding=base;const calls=[];
    const {ctx}=setup(async(path,options)=>{
      if(path.includes('/binding?'))return binding;
      calls.push({path,body:options.body});
      return {...binding,state:terminal,observed_version:binding.desired_version,result_refs:['proof']};
    });
    await feature.mount(ctx);
    await feature.actions['task:deliver']({id:'t1'},ctx);
    await feature.actions['task:deliver']({id:'t1'},ctx);
    assert.ok(calls[1].path.endsWith('/reconcile'));
    binding={...base,op_id:'r2',run_id:'r2',request_key:'r2',desired_version:'newer',expected_version:'new'};
    await feature.actions['task:deliver']({id:'t1'},ctx);
    assert.ok(calls[2].path.endsWith('/execute'));
    assert.equal(calls[2].body.op_id,'r2');
  }
});

test('HTTP rejection and mismatched receipt never settle a retained unknown operation',async()=>{
  for(const reply of [{state:'NOT_STARTED'},Object.assign(new Error('denied'),{status:403}),{...base,op_id:'wrong',state:'SUCCEEDED',observed_version:'new',result_refs:['proof']}]){
    let binding=base,first=true;const calls=[];
    const {ctx}=setup(async(path,options)=>{
      if(path.includes('/binding?'))return binding;
      calls.push({path,body:options.body});
      if(first){first=false;if(reply instanceof Error)throw reply;return reply;}
      return {...base,state:'UNKNOWN'};
    });
    await feature.mount(ctx);
    await assert.rejects(feature.actions['task:deliver']({id:'t1'},ctx));
    binding={...base,op_id:'r2',run_id:'r2',request_key:'r2'};
    await feature.actions['task:deliver']({id:'t1'},ctx);
    assert.ok(calls[1].path.endsWith('/reconcile'));
    assert.deepEqual(calls[1].body,calls[0].body);
  }
});

test('settlement proof survives later target drift observations before a distinct candidate',async()=>{
  let binding=base,reply={...base,state:'SUCCEEDED',observed_version:'new',result_refs:['proof']};
  const posts=[];const {ctx}=setup(async(path,options)=>{
    if(path.includes('/binding?'))return binding;
    posts.push(options.body);return reply;
  });
  await feature.mount(ctx);
  await feature.actions['task:deliver']({id:'t1'},ctx);
  reply={...base,state:'UNKNOWN',observed_version:'other',reason:'successful_receipt_without_matching_authoritative_readback'};
  await feature.actions['delivery-query']({id:'t1'},ctx);
  binding={...base,op_id:'r2',run_id:'r2',request_key:'r2',expected_version:'other',desired_version:'newer'};
  reply={...binding,state:'SUCCEEDED',observed_version:'newer',result_refs:['proof2']};
  assert.equal((await feature.actions['task:deliver']({id:'t1'},ctx)).op_id,'r2');
  assert.equal(posts.at(-1).expected_target_version,'other');
});
