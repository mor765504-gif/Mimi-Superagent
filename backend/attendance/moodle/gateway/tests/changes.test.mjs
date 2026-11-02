import test from 'node:test';
import assert from 'node:assert/strict';
import { detectChanges, commitCheckpoint, persistChanges, contentHash, scopeKey } from '../changes.mjs';
import { GatewayResult } from '../contracts.mjs';
import { START, scope, ref, transport, reply, memoryStore } from './changes_fakes.mjs';
const one={...scope,course_id:41,surfaces:['forum']};
const key=scopeKey(one,'forum');
const checkpoint=()=>({[key]:{watermark:START-600000,catalog_checked_at:START,objects:[],hashes:{},versions:{}}});
const scan=(t,cp=checkpoint(),extra={})=>detectChanges(t,one,cp,{now:()=>START,...extra});
test('no hints before daily review: zero page navigations and scan-start overlap',async()=>{
  const t=transport();const r=await scan(t);
  // G0 forbids empty with checkpoint data; preserve its contract until I0 changes it.
  assert.equal(r.outcome,'ok');assert.deepEqual(r.data.changes,[]);GatewayResult(r);
  assert.equal(t.calls.filter(c=>c.route).length,0);assert.equal(r.data.proposed_checkpoint[key].watermark,START-120000);
  assert.equal(t.calls[0].methodname,'core_course_get_updates_since');
});
test('batch denied scope frozen; independent successful course advances',async()=>{
  const s={...scope,courses:[41,42],surfaces:['forum']}, k2=scopeKey({...scope,course_id:42},'forum');
  const cp={...checkpoint(),[k2]:{...checkpoint()[key]}};
  const r=await detectChanges(transport([reply({instances:[]}),reply(null,'denied')]),s,cp,{now:()=>START});
  assert.equal(r.outcome,'partial');assert.deepEqual(r.data.proposed_checkpoint[k2],cp[k2]);assert.equal(r.data.proposed_checkpoint[key].watermark,START-120000);
});
test('EACCES, ENOSPC and SpoolFull cannot commit; receipt false cannot commit',async()=>{
  for(const code of ['EACCES','ENOSPC','SpoolFull']) {
    const store=memoryStore(checkpoint()), before=structuredClone(store.value), r=await scan(transport());
    const out=await persistChanges(store,r,{append:async()=>{throw Object.assign(Error(code),{code});},ack:async()=>({persisted:true})});
    assert.notEqual(out.outcome,'ok');assert.deepEqual(store.value,before);assert.equal(store.writes,0);
  }
  const store=memoryStore();assert.notEqual((await commitCheckpoint(store,{x:{}},{persisted:false})).outcome,'ok');assert.equal(store.writes,0);
});
test('missing catalog page and budget cursor freeze the affected scope',async()=>{
  for(const status of ['not_checked','budget_exceeded']) {
    const cp=checkpoint(),cursor={page:2};
    const r=await scan(transport(),cp,{policy:{forceRefresh:true},catalog:async()=>reply({objects:[],courses:[],cursor},'partial',[{name:'catalog:page:2',status}])});
    assert.equal(r.outcome,'partial');assert.deepEqual(r.data.proposed_checkpoint[key],cp[key]);assert.match(r.coverage_gaps[0].name,/page:2/);assert.deepEqual(r.data.cursor[key],cursor);
  }
});
test('overlap duplicates and fetched times never create another version',async()=>{
  const t=transport([reply({instances:[{id:2}]})]);
  const catalog=async()=>reply({objects:[{object_ref:ref('forum',2),module_type:'forum'}],courses:[]});
  const readObject=async()=>reply({text:'same post',fetched_at:new Date().toISOString()});
  const a=await scan(t,checkpoint(),{catalog,readObject});assert.equal(a.data.changes.length,1);
  const b=await scan(t,a.data.proposed_checkpoint,{catalog,readObject});assert.equal(b.data.changes.length,0);
  assert.equal(contentHash({text:'same',observed_at:'a',headers:{cookie:'never'}}),contentHash({text:'same',observed_at:'b'}));
});
test('same URL changed bytes and external content bypass unchanged parent',async()=>{
  for(const surface of ['file','external']) {
    const s={...scope,course_id:41,surfaces:[surface]}, k=scopeKey(s,surface);
    const asset={source_ref:ref('forum',2),url:'https://files.example.test/code.docx',original_name:'code.docx'};
    const cp={[k]:{watermark:1,catalog_checked_at:START,assets:[asset],hashes:{},versions:{}}};
    const a=await detectChanges(transport(),s,cp,{now:()=>START,fetchAsset:async()=>({status:'fetched',bytes:Buffer.from('old')})});
    const b=await detectChanges(transport(),s,a.data.proposed_checkpoint,{now:()=>START+90000,fetchAsset:async()=>({status:'fetched',bytes:Buffer.from('new')})});
    assert.equal(a.data.changes.length,1);assert.equal(b.data.changes.length,1);
    assert.notEqual(a.data.changes[0].sha256,b.data.changes[0].sha256);
    assert.equal(b.data.changes[0].previous_sha256,a.data.changes[0].sha256);assert.equal(b.data.proposed_checkpoint[k].versions[asset.url].length,2);
  }
});
test('daily review and forced dependencies are read, incomplete object freezes scope',async()=>{
  let count=0;const cp=checkpoint();cp[key].catalog_checked_at=START-86400001;
  const r=await scan(transport(),cp,{catalog:async()=>{count++;return reply({objects:[{object_ref:ref('forum',2),module_type:'forum'}],courses:[]});},readObject:async()=>reply({cursor:{page:2}},'partial',[{name:'discussion:2',status:'not_checked'}])});
  assert.equal(count,1);assert.equal(r.outcome,'partial');assert.deepEqual(r.data.proposed_checkpoint[key],cp[key]);
});
test('absent receipt retries changes; late attempt cannot overwrite newer checkpoint',async()=>{
  const store=memoryStore({[key]:{watermark:START,scan_started_at:START+1000}});
  const r=await commitCheckpoint(store,{[key]:{watermark:1,scan_started_at:START}},{persisted:true});
  assert.notEqual(r.outcome,'ok');assert.equal(store.writes,0);
  const next=memoryStore();assert.equal((await commitCheckpoint(next,{[key]:{watermark:START,scan_started_at:START}},{persisted:true})).outcome,'ok');assert.equal(next.writes,1);
});
test('updates whitelist rejection is unavailable, not empty or cursor advancement',async()=>{
  const cp=checkpoint();const r=await scan(transport([reply(null,'unavailable')]),cp);assert.equal(r.outcome,'unavailable');assert.equal(r.data,null);assert.deepEqual(cp,checkpoint());
});

test('real G3-shaped EvidenceRef updates file version without fabricated asset status',async()=>{
  const s={...scope,course_id:41,surfaces:['file']},k=scopeKey(s,'file');
  const asset={source_ref:ref('course_module',2),url:'https://moodle.example.test/pluginfile.php/1/file.docx',original_name:'file.docx'};
  const proof={source_ref:asset.source_ref,revision:null,sha256:'a'.repeat(64),mime:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',original_name:'file.docx',blob_ref:'fixture:original',fetched_at:'2026-10-03T03:00:00Z',locators:[],kind:'original',cmid:2,module_instance_id:null,url:asset.url,parser_version:null};
  const r=await detectChanges(transport(),s,{[k]:{catalog_checked_at:START,assets:[asset]}},{now:()=>START,fetchAsset:async()=>proof});
  assert.equal(r.outcome,'ok');assert.equal(r.data.changes[0].sha256,proof.sha256);GatewayResult(r);
});

test('force refresh reads known object and independently checks discovered dependency',async()=>{
  let reads=0,assets=0;
  const object={course_id:41,module_type:'forum',object_ref:ref('course_module',2)};
  const r=await scan(transport(),checkpoint(),{policy:{forceRefresh:true},catalog:async()=>reply({courses:[],objects:[object]}),readObject:async()=>{reads++;return reply({text:'same parent',files:[{name:'code.docx',url:'https://files.example.test/code.docx'}]});},fetchAsset:async()=>{assets++;return {status:'fetched',bytes:Buffer.from('dependency')};}});
  assert.equal(r.outcome,'ok');assert.equal(reads,1);assert.equal(assets,1);assert.equal(r.data.changes.length,2);
});

test('stale scans cannot emit an old version even before commit fencing',async()=>{
  const cp=checkpoint();cp[key].scan_started_at=START+1000;
  const r=await scan(transport(),cp,{policy:{forceRefresh:true},catalog:async()=>reply({courses:[],objects:[]})});
  assert.equal(r.outcome,'partial');assert.deepEqual(r.data.changes,[]);assert.deepEqual(r.data.proposed_checkpoint[key],cp[key]);
});

test('failed proposal cannot roll a newly committed scope back to null',async()=>{
  const store=memoryStore({[key]:{watermark:START,scan_started_at:START}});
  await commitCheckpoint(store,{[key]:null},{persisted:true});assert.equal(store.value[key].watermark,START);
});

test('partial AJAX item retains gap and checkpoint; malformed item is unavailable',async()=>{
  const cp=checkpoint();
  const r=await scan(transport([reply({updates:[]},'partial',[{name:'batch:item:0',status:'not_checked'}])]),cp);
  assert.equal(r.outcome,'partial');assert.deepEqual(r.data.proposed_checkpoint[key],cp[key]);
  const bad=await scan({ajax:async()=>[null]},cp);assert.equal(bad.outcome,'unavailable');
});

test('own object budget has resumable cursor and total scan timeout freezes scope',async()=>{
  const objects=[2,3].map(id=>({course_id:41,module_type:'forum',object_ref:ref('course_module',id)}));
  const options={catalog:async()=>reply({courses:[],objects}),readObject:async()=>reply({text:'synthetic'}),policy:{forceRefresh:true,maxObjects:1}};
  const r=await scan(transport(),checkpoint(),options);assert.equal(r.outcome,'partial');assert.equal(r.data.cursor[key].objects.length,1);assert.deepEqual(r.data.proposed_checkpoint[key],checkpoint()[key]);
  let clock=START;
  const expired=await scan(transport(),checkpoint(),{...options,now:()=>clock+=10,policy:{forceRefresh:true,max_duration_ms:5}});
  assert.equal(expired.outcome,'partial');assert.equal(expired.data.changes.length,0);
});

test('orphan cm with section_not_listed does not freeze watermark and advances catalog checkpoint',async()=>{
  const object={course_id:41,module_type:'forum',object_ref:ref('course_module',999),name:'Orphaned activity'};
  const gaps=[
    {name:'cm:41:999:section_not_listed',status:'not_checked'},
    {name:'section:41:100:parent_section_not_listed',status:'not_checked'},
    {name:'module:41:998',status:'not_checked'},
  ];
  const catalog=async()=>reply({courses:[],objects:[object]},'partial',gaps);
  const readObject=async()=>reply({text:'orphan content'});
  const r=await scan(transport(),checkpoint(),{policy:{forceRefresh:true},catalog,readObject});
  assert.equal(r.outcome,'ok');
  assert.equal(r.data.proposed_checkpoint[key].watermark,START-120000);
  assert.equal(r.data.proposed_checkpoint[key].catalog_checked_at,START);
  assert.equal(r.data.proposed_checkpoint[key].objects.length,1);
  assert.equal(r.data.changes.length,1);
});

test('course-specific fatal gap freezes only affected course while orphan cm advances',async()=>{
  const s={...scope,courses:[41,42],surfaces:['forum']}, k2=scopeKey({...scope,course_id:42},'forum');
  const cp={...checkpoint(),[k2]:{...checkpoint()[key]}};
  const o41={course_id:41,module_type:'forum',object_ref:ref('course_module',101)};
  const o42={course_id:42,module_type:'forum',object_ref:ref('course_module',102)};
  const gaps=[
    {name:'cm:41:101:section_not_listed',status:'not_checked'},
    {name:'course:42:state',status:'not_checked'},
  ];
  const catalog=async()=>reply({courses:[],objects:[o41,o42]},'partial',gaps);
  const readObject=async()=>reply({text:'ok'});
  const r=await detectChanges(transport([reply({instances:[]}),reply({instances:[]})]),s,cp,{now:()=>START,policy:{forceRefresh:true},catalog,readObject});
  assert.equal(r.outcome,'partial');
  assert.equal(r.data.proposed_checkpoint[key].watermark,START-120000);
  assert.deepEqual(r.data.proposed_checkpoint[k2],cp[k2]);
});
