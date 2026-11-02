import test from 'node:test';
import assert from 'node:assert/strict';
import { GatewayResult } from '../contracts.mjs';
import { fakeTransport, fixture, scope, baseUrl, ajaxTransport, jsonFixture, timelineMethod, stateMethod } from './fake_transport.mjs';

async function api() {
  const url = new URL('../catalog.mjs', import.meta.url);
  const module = await import(url.href).catch(error => { if (error.code === 'ERR_MODULE_NOT_FOUND' && error.url === url.href) return {}; throw error; });
  assert.equal(typeof module.listCatalog, 'function', 'G2 listCatalog must be implemented');
  assert.equal(typeof module.resolveReference, 'function', 'G2 resolveReference must be implemented');
  return module;
}
const next = `${baseUrl}my/courses.php?page=1`;
const pages = () => ({ [scope.url]: fixture('catalog', 'first'), [next]: fixture('catalog', 'second') });
async function catalog() { const {listCatalog} = await api(); return listCatalog(fakeTransport(pages()), scope); }

test('HTML fallback reads both pages and preserves metadata without claiming complete', async () => {
  const {listCatalog} = await api(); const transport = fakeTransport(pages());
  const result = GatewayResult(await listCatalog(transport, scope));
  assert.equal(result.outcome, 'partial'); assert.equal(result.data.coverage.complete_within_scope, false);
  assert.ok(result.coverage_gaps.some(g=>g.name==='catalog:html-fallback'));
  assert.equal(transport.calls.length, 2); assert.equal(result.data.courses.length, 2);
  const course = result.data.courses[0];
  assert.equal(course.course_id, 41); assert.equal(course.term, '2026-S2'); assert.equal(course.campus, 'MY');
  assert.equal(course.name, 'MGM3782 Supply Chain Management'); assert.equal(course.code, 'MGM3782');
  assert.deepEqual(course.aliases, ['Supply Chain', 'SCM']); assert.equal(course.url, `${baseUrl}course/view.php?id=41`);
});
test('collapsed nested sections retain parent and course relationships', async () => {
  const {data} = await catalog(); const child = data.sections.find(s => s.section_id === 411);
  assert.equal(child.parent_section_id, 410); assert.equal(child.course_id, 41);
  assert.equal(data.sections.find(s => s.section_id === 410).collapsed, true);
  assert.equal(data.objects.find(o => o.cmid === 901).section_id, 411);
});
test('module IDs remain separate and restricted modules without links survive', async () => {
  const {data} = await catalog(); const assignment = data.objects.find(o => o.cmid === 901);
  assert.equal(assignment.module_instance_id, 1901); assert.equal(assignment.object_ref.object_id, 901);
  assert.equal(assignment.object_ref.kind, 'course_module'); assert.equal(assignment.module_type, 'assign');
  assert.equal(data.objects.find(o => o.cmid === 903).module_instance_id, null);
  const restricted = data.objects.find(o => o.cmid === 905);
  assert.equal(restricted.url, null); assert.match(restricted.access_restrictions, /Unavailable/);
});
test('failed second page is partial with retry cursor and never complete', async () => {
  const {listCatalog} = await api(); const entries = pages(); entries[next] = {outcome:'denied'};
  const result = GatewayResult(await listCatalog(fakeTransport(entries), scope));
  assert.equal(result.outcome, 'partial'); assert.equal(result.data.courses.length, 1);
  assert.equal(result.data.coverage.complete_within_scope, false);
  assert.ok(result.coverage_gaps.some(g=>g.name===next && g.status==='inaccessible')); assert.equal(result.data.cursor.url, next);
});
test('capacity budget stops inside a page and continuation loses no entries', async () => {
  const {listCatalog} = await api(); const transport = fakeTransport(pages(), {policy:{max_items:2}});
  const seen = []; let cursor = null; let result; let attempts = 0;
  do {
    result = GatewayResult(await listCatalog(transport, scope, cursor));
    seen.push(...result.data.courses.map(c => `c${c.course_id}`), ...result.data.sections.map(s => `s${s.section_id}`), ...result.data.objects.map(o => `m${o.cmid}`));
    cursor = result.data.cursor; assert.ok(++attempts < 20);
    if (cursor) { assert.equal(result.outcome,'partial'); assert.ok(result.coverage_gaps.some(g => g.status === 'budget_exceeded')); }
  } while (cursor);
  assert.equal(seen.length, 11); assert.equal(new Set(seen).size, 11);
});
test('time budget returns a continuation without claiming completeness', async () => {
  const {listCatalog} = await api(); const transport = fakeTransport(pages(), {policy:{max_duration_ms:0}});
  const result = await listCatalog(transport, scope);
  assert.equal(result.outcome,'partial'); assert.equal(result.data.cursor.url,scope.url); assert.equal(transport.calls.length,0);
});

test('time spent awaiting transport counts toward the catalog budget', async () => {
  const {listCatalog}=await api(); const fake=fakeTransport({[scope.url]:fixture('catalog','second')});
  const transport={policy:{max_duration_ms:5},async read(...args){await new Promise(resolve=>setTimeout(resolve,20)); return fake.read(...args);}};
  const result=await listCatalog(transport,scope); assert.equal(result.outcome,'partial'); assert.equal(result.data.cursor.url,scope.url); assert.equal(result.data.courses.length,0); assert.equal(result.coverage_gaps[0].status,'budget_exceeded');
});
test('course code across terms returns candidates without guessing', async () => {
  const {resolveReference} = await api(); const result = GatewayResult(resolveReference(await catalog(),'3782',scope));
  assert.equal(result.data.candidates.length,2); assert.equal(result.data.object_ref,null); assert.equal(result.data.resolution,'ambiguous');
});
test('term campus name and explicit alias narrow the course', async () => {
  const {resolveReference} = await api(); const index = await catalog();
  for (const query of ['3782','SCM','Supply Chain Management']) {
    const result = resolveReference(index,query,{...scope,term:'2026-S2',campus:'MY'});
    assert.equal(result.data.candidates.length,1);assert.equal(result.data.candidates[0].course_id,41);
    assert.deepEqual(result.data.object_ref,result.data.candidates[0].object_ref);assert.equal(result.data.resolution,'resolved');assert.equal(result.outcome,'partial');
  }
});
test('A2 Part A/B returns explicit components, never a single object', async () => {
  const {resolveReference} = await api(); const index = await catalog();
  for (const query of ['A2','Assignment 2','3782 A2']) {
    const result = GatewayResult(resolveReference(index,query,{...scope,course_id:41}));
    assert.equal(result.data.object_ref,null); assert.equal(result.data.components.length,2);
    assert.deepEqual(result.data.components.map(o => o.cmid),[901,902]);
  }
});
test('resolution preserves partial catalog gaps and rejects other account scope', async () => {
  const {listCatalog,resolveReference} = await api(); const entries=pages(); entries[next]=new Error('synthetic failure');
  const index=await listCatalog(fakeTransport(entries),scope);
  assert.equal(resolveReference(index,'3782',scope).outcome,'partial');
  assert.equal(resolveReference(index,'3782',{...scope,account_ref:'other'}).outcome,'denied');
});
test('empty HTML fallback stays unchecked; unknown HTML and pagination loops are parse gaps', async () => {
  const {listCatalog} = await api();
  const empty=await listCatalog(fakeTransport({[scope.url]:'<main id="region-main"><div data-region="courses-view"><p class="no-courses">No courses</p></div></main>'}),scope);
  assert.equal(empty.outcome,'partial'); assert.equal(empty.coverage_gaps[0].name,'catalog:html-fallback');
  const unknown=await listCatalog(fakeTransport({[scope.url]:'<main>Unrecognized body</main>'}),scope);
  assert.equal(unknown.outcome,'partial'); assert.equal(unknown.coverage_gaps[0].status,'parse_failed');
  const entries=pages(); entries[next]=fixture('catalog','second')+'<a rel="next" href="courses.php?page=1">Next</a>';
  const loop=await listCatalog(fakeTransport(entries),scope); assert.equal(loop.outcome,'partial'); assert.equal(loop.data.coverage.complete_within_scope,false);
});

test('discovered dashboard courses are followed and their section-only page inherits metadata', async () => {
  const {listCatalog}=await api(); const courseUrl=`${baseUrl}course/view.php?id=60`;
  const transport=fakeTransport({[scope.url]:'<main id="region-main"><div class="dashboard-card" data-course-id="60" data-shortname="SYN3782" data-term="2026-S2" data-campus="MY"><h3 class="coursename"><a href="../course/view.php?id=60">Synthetic course</a></h3></div></main>',[courseUrl]:'<main id="region-main"><ul><li class="section" data-sectionid="600"><h3 class="sectionname">Week One</h3><ul><li class="activity modtype_page" id="module-601"><a href="../mod/page/view.php?id=601">Guide</a></li></ul></li></ul></main>'});
  const result=await listCatalog(transport,scope); assert.equal(result.outcome,'partial'); assert.equal(transport.calls.length,2);
  assert.equal(result.data.courses.length,1); assert.equal(result.data.courses[0].term,'2026-S2'); assert.equal(result.data.objects[0].course_id,60);
});
test('course numeric aliases are exact and query may contain a term or a specific A2 part', async () => {
  const {resolveReference}=await api(); const index=await catalog();
  const term=resolveReference(index,'3782 2026-S2',scope); assert.equal(term.data.candidates.length,1); assert.equal(term.data.candidates[0].course_id,41);assert.deepEqual(term.data.object_ref,term.data.candidates[0].object_ref);
  const part=resolveReference(index,'3782 A2 Part A',{...scope,term:'2026-S2'}); assert.equal(part.data.candidates.length,1); assert.equal(part.data.candidates[0].object_ref.object_id,901);assert.equal(part.data.object_ref,null);
  const changed=structuredClone(index); changed.data.courses.push({...changed.data.courses[0],course_id:99,code:'MGM13782',name:'MGM13782 Synthetic',aliases:[]});
  assert.equal(resolveReference(changed,'3782',scope).data.candidates.length,2);
});
test('empty HTML fallback and no match preserve unchecked catalog gaps', async () => {
  const {listCatalog,resolveReference}=await api();
  const empty=await listCatalog(fakeTransport({[scope.url]:'<div class="no-courses">No courses</div>'}),scope);
  assert.equal(GatewayResult(resolveReference(empty,'3782',scope)).outcome,'partial');
  assert.equal(GatewayResult(resolveReference(await catalog(),'unmatched',scope)).outcome,'partial');
});
test('external pagination is a gap and cursors cannot be reused across account scope', async () => {
  const {listCatalog}=await api(); const transport=fakeTransport({[scope.url]:fixture('catalog','second')+'<a rel="next" href="https://other.example.test/catalog">Next</a>'});
  const external=await listCatalog(transport,scope); assert.equal(external.outcome,'partial'); assert.equal(transport.calls.length,1); assert.equal(external.coverage_gaps[0].status,'external_handoff');
  const limited=await listCatalog(fakeTransport(pages(),{policy:{max_pages:1}}),scope);
  assert.equal((await listCatalog(fakeTransport(pages()),{...scope,account_ref:'other'},limited.data.cursor)).outcome,'denied');
});

test('unsupported discovered course layout is partial, not an empty complete course', async () => {
  const {listCatalog}=await api(); const courseUrl=`${baseUrl}course/view.php?id=60`;
  const transport=fakeTransport({[scope.url]:'<div class="coursebox" data-courseid="60"><h3 class="coursename"><a href="../course/view.php?id=60">Synthetic course</a></h3></div>',[courseUrl]:'<main id="region-main"><p>Unknown course-format plugin</p></main>'});
  const result=await listCatalog(transport,scope); assert.equal(result.outcome,'partial'); assert.equal(result.data.coverage.complete_within_scope,false); assert.equal(result.coverage_gaps[0].status,'parse_failed');
});

const timeline = () => ({0:jsonFixture('timeline-first'),1:jsonFixture('timeline-second')});
const states = () => ({7101:JSON.stringify(jsonFixture('state')),7102:JSON.stringify({section:[],cm:[]})});
const ajaxCatalog = async () => (await api()).listCatalog(ajaxTransport(timeline(),states()),scope);

test('RW-G2 timeline AJAX reads nextoffset to completion without dashboard HTML',async()=>{
  const {listCatalog}=await api();const transport=ajaxTransport(timeline(),states());
  const value=GatewayResult(await listCatalog(transport,scope));
  assert.deepEqual(value.data.courses.map(c=>c.course_id),[7101,7102]);
  assert.equal(value.data.courses[0].code,'SYN2468');assert.equal(value.data.courses[0].term,'2026-T2');
  assert.deepEqual(value.data.courses[0].aliases,['Systems Lab']);
  assert.deepEqual(transport.calls.filter(c=>c.methodname===timelineMethod).map(c=>c.args.offset),[0,1]);
  assert.equal(transport.calls.filter(c=>c.methodname===stateMethod).length,2);
  assert.ok(transport.calls.every(c=>!c.route),'No HTML reads on available AJAX path');
});
test('RW-G2 double parses state and retains sections, independent IDs and every module',async()=>{
  const value=await ajaxCatalog();assert.equal(value.data.objects.length,9);
  const child=value.data.sections.find(s=>s.section_id===8102);
  assert.equal(child.parent_section_id,8101);assert.equal(child.sectionnumber,1);assert.equal(child.number,1);assert.equal(child.collapsed,true);
  const cm=value.data.objects.find(o=>o.cmid===9102);assert.equal(cm.module_instance_id,null);
  assert.equal(cm.object_ref.kind,'course_module');assert.equal(cm.object_ref.object_id,9102);assert.equal(cm.sectionnumber,1);
  assert.deepEqual(value.data.objects.find(o=>o.cmid===9104).access_restrictions,{uservisible:false,hascmrestrictions:true});
  assert.deepEqual(value.data.objects.find(o=>o.cmid===9105).access_restrictions,{uservisible:true,hascmrestrictions:true});
  assert.equal(value.data.objects.find(o=>o.cmid===9101).access_restrictions,null);
  for(const type of ['cms','groupselect','h5pactivity','lti']) {
    const object=value.data.objects.find(o=>o.module_type===type);assert.ok(object);
    assert.ok(value.data.coverage.items.some(g=>g.name===`module:7101:${object.cmid}` && ['not_checked','external_handoff'].includes(g.status)));
  }
  assert.equal(value.outcome,'partial');assert.equal(value.data.coverage.complete_within_scope,false);
});
test('RW-G2 A2 assign plus lti resolves to components; multiple terms stay candidates',async()=>{
  const {resolveReference}=await api();const value=await ajaxCatalog();
  const r=resolveReference(value,'2468 A2',{...scope,course_id:7101});
  assert.equal(r.data.resolution,'components');assert.equal(r.data.object_ref,null);
  assert.deepEqual(r.data.components.map(o=>o.module_type),['assign','lti']);
  const terms=resolveReference(value,'2468',scope);assert.equal(terms.data.resolution,'ambiguous');assert.equal(terms.data.candidates.length,2);
  const across=structuredClone(value);across.data.objects.push({...across.data.objects[1],course_id:7102});
  const a2=resolveReference(across,'2468 A2',scope);assert.equal(a2.data.resolution,'ambiguous');assert.deepEqual(a2.data.components,[]);
});
test('RW-G2 malformed state marks only that course parse_failed and continues',async()=>{
  const {listCatalog}=await api();const s=states();s[7101]='{bad-json';
  const value=await listCatalog(ajaxTransport(timeline(),s),scope);
  assert.equal(value.outcome,'partial');assert.equal(value.data.courses.length,2);
  assert.ok(value.coverage_gaps.some(g=>g.name==='course:7101:state' && g.status==='parse_failed'));
  assert.ok(value.data.coverage.items.some(g=>g.name==='course:7102:state' && g.status==='fetched'));
});
test('RW-G2 unavailable get_state falls back to named course read and remains partial',async()=>{
  const {listCatalog}=await api();const s=states();s[7101]={outcome:'unavailable'};
  const url=`${baseUrl}course/view.php?id=7101`;
  const html='<main id="region-main"><li class="section" data-sectionid="8101" data-section="0"><h3 class="sectionname">Synthetic lazy section</h3><li class="activity modtype_assign" id="module-9102"><a href="../mod/assign/view.php?id=9102">A2</a></li></li></main>';
  const transport=ajaxTransport(timeline(),s,{pages:{[url]:html}});const value=await listCatalog(transport,scope);
  assert.equal(value.outcome,'partial');assert.equal(value.data.objects[0].cmid,9102);
  assert.ok(value.coverage_gaps.some(g=>g.name==='course:7101:state' && g.status==='not_checked'));
  assert.deepEqual(transport.calls.find(c=>c.route),{route:'course',args:{id:7101}});
});
test('RW-G2 forbidden state is inaccessible and never triggers HTML bypass',async()=>{
  const {listCatalog}=await api();const s=states();s[7101]={outcome:'denied'};
  const transport=ajaxTransport(timeline(),s);const value=await listCatalog(transport,scope);
  assert.ok(value.coverage_gaps.some(g=>g.name==='course:7101:state' && g.status==='inaccessible'));
  assert.equal(value.data.courses.length,2);assert.ok(transport.calls.every(c=>!c.route));
});
test('RW-G2 timeline failure has retry cursor; failed page never becomes empty',async()=>{
  const {listCatalog}=await api();const pages=timeline();pages[1]={outcome:'denied'};
  const value=await listCatalog(ajaxTransport(pages,states()),scope);
  assert.equal(value.outcome,'partial');assert.equal(value.data.courses.length,1);
  assert.ok(value.data.cursor);assert.ok(value.coverage_gaps.some(g=>g.status==='inaccessible'));
  const retry=await listCatalog(ajaxTransport(timeline(),states()),scope,value.data.cursor);
  assert.equal(retry.data.courses[0].course_id,7102);
});
test('RW-G2 AJAX item budget resumes without missing or duplicate rows',async()=>{
  const {listCatalog}=await api();const transport=ajaxTransport(timeline(),states(),{policy:{max_items:2}});
  let cursor=null;const rows=[];let attempts=0;let value;
  do {
    value=await listCatalog(transport,scope,cursor);assert.ok(value.data);
    rows.push(...value.data.courses.map(c=>`c${c.course_id}`),...value.data.sections.map(s=>`s${s.section_id}`),...value.data.objects.map(o=>`m${o.cmid}`));
    cursor=value.data.cursor;assert.ok(++attempts<20);
    if(cursor) assert.ok(value.coverage_gaps.some(g=>g.status==='budget_exceeded'));
  }while(cursor);
  assert.equal(rows.length,13);assert.equal(new Set(rows).size,13);
  assert.equal(value.outcome,'partial','Prior unknown modules remain gaps across budget cursors');
});
test('RW-G2 malformed pages and malformed cm identities are parse gaps',async()=>{
  const {listCatalog}=await api();
  for(const pages of [{0:{courses:null,nextoffset:0}},{0:{courses:[{id:'bad'}],nextoffset:0}}]) {
    const value=await listCatalog(ajaxTransport(pages,{}),scope);
    assert.equal(value.outcome,'partial');assert.ok(value.coverage_gaps.some(g=>g.status==='parse_failed'));
  }
  const s=states();s[7101]=JSON.stringify({section:[],cm:[{id:0,modname:'page'}]});
  const value=await listCatalog(ajaxTransport(timeline(),s),scope);
  assert.ok(value.coverage_gaps.some(g=>g.name==='course:7101:state' && g.status==='parse_failed'));
});

const repairFixture = () => jsonFixture('rw-g2b');
async function repairCatalog(options={}) {
  const {listCatalog}=await api();const fixture=repairFixture();
  return listCatalog(ajaxTransport(fixture.timeline,{7301:JSON.stringify(fixture.state)},options),scope);
}

test('RW-G2b orphan modules retain identity, restrictions and per-module coverage reasons',async()=>{
  const value=GatewayResult(await repairCatalog());const fixture=repairFixture();
  assert.equal(value.data.objects.length,fixture.state.cm.length);
  assert.equal(value.data.cursor,null);assert.equal(value.outcome,'partial');
  assert.ok(!value.coverage_gaps.some(g=>g.status==='parse_failed'));
  for(const cm of fixture.state.cm) {
    const object=value.data.objects.find(o=>o.cmid===cm.id);
    assert.equal(object.section_id,cm.sectionid);assert.equal(object.module_type,cm.module);assert.equal(object.module_label,cm.modname);
    assert.equal(object.section_listed,cm.sectionid===8301);
    assert.equal(object.object_ref.object_id,cm.id);
    if(cm.sectionid!==8301) {
      const gap=value.data.coverage.items.find(g=>g.name===`cm:7301:${cm.id}:section_not_listed`);
      assert.ok(gap);assert.equal(gap.status,'not_checked');assert.equal(gap.reason,'section_not_listed');
      assert.ok(value.coverage_gaps.some(g=>g.name===gap.name && g.status==='not_checked'));
    }
  }
  assert.equal(value.data.objects.find(o=>o.cmid===9312).access_restrictions.uservisible,false);
  assert.ok(value.data.coverage.items.some(g=>g.name==='module:7301:9302' && g.status==='external_handoff'));
  assert.equal(value.data.coverage.complete_within_scope,false);
});

test('RW-G2c state retains display labels while classifying component short names',async()=>{
  const value=await ajaxCatalog();const state=jsonFixture('state');
  for(const cm of state.cm) {
    const object=value.data.objects.find(o=>o.cmid===cm.id);
    assert.equal(object.module_type,cm.module);assert.equal(object.module_label,cm.modname);
    const gap=value.data.coverage.items.find(g=>g.name===`module:7101:${cm.id}`);
    if(['cms','groupselect','h5pactivity','lti'].includes(cm.module)) {
      assert.equal(gap.status,cm.module==='lti' ? 'external_handoff':'not_checked');
    } else assert.equal(gap,undefined,'Known short names must not produce unknown-module gaps');
  }
});

test('RW-G2c Assignment display name with assign component matches A2',async()=>{
  const {resolveReference}=await api();const value=await repairCatalog();
  const assignment=value.data.objects.find(o=>o.cmid===9301);
  assert.equal(assignment.module_label,'Assignment');assert.equal(assignment.module_type,'assign');
  const components=resolveReference(value,'A2',scope);
  assert.equal(components.data.resolution,'components');
  assert.deepEqual(components.data.components.map(o=>[o.cmid,o.module_type,o.module_label]),[[9301,'assign','Assignment'],[9302,'lti','External tool']]);
  const single=structuredClone(value);single.data.objects=single.data.objects.filter(o=>o.cmid!==9302);
  const resolved=resolveReference(single,'A2',scope);
  assert.equal(resolved.data.resolution,'ambiguous','A single match in a partial catalog remains a candidate');
  assert.deepEqual(resolved.data.candidates.map(o=>o.object_ref),[assignment.object_ref]);assert.equal(resolved.data.object_ref,null);
});

test('RW-G2c module falls back to modname only when absent or null',async()=>{
  const {listCatalog,resolveReference}=await api();
  for(const module of [undefined,null]) {
    const fixture=repairFixture();fixture.state.cm=[{id:9301,sectionid:8301,modname:'assign',module,name:'Assessment 2'}];
    if(module===undefined) delete fixture.state.cm[0].module;
    fixture.state.section[0].cmlist=[9301];
    const value=await listCatalog(ajaxTransport(fixture.timeline,{7301:fixture.state}),scope);
    assert.equal(value.data.objects[0].module_type,'assign');assert.equal(value.data.objects[0].module_label,'assign');
    assert.equal(resolveReference(value,'A2',scope).data.resolution,'resolved');
  }
  const fixture=repairFixture();fixture.state.cm=[{id:9301,sectionid:8301,module:'assign',modname:'课程作业',name:'Assessment 2'}];
  fixture.state.section[0].cmlist=[9301];
  const value=await listCatalog(ajaxTransport(fixture.timeline,{7301:fixture.state}),scope);
  assert.equal(value.data.objects[0].module_type,'assign');assert.equal(value.data.objects[0].module_label,'课程作业');
  assert.equal(resolveReference(value,'A2',scope).data.resolution,'resolved');
});

test('RW-G2b isolated parent and cmlist anomalies remain local coverage gaps',async()=>{
  const {listCatalog}=await api();const fixture=repairFixture();
  fixture.state.section[0].parentsectionid=8396;fixture.state.section[0].cmlist.push(9399);
  const value=await listCatalog(ajaxTransport(fixture.timeline,{7301:fixture.state}),scope);
  assert.equal(value.data.sections[0].parent_section_id,8396);
  assert.equal(value.data.objects.length,fixture.state.cm.length);
  assert.ok(value.data.coverage.items.some(g=>g.reason==='parent_section_not_listed' && g.status==='not_checked'));
  assert.ok(value.data.coverage.items.some(g=>g.reason==='cm_not_listed' && g.status==='not_checked'));
  assert.ok(!value.coverage_gaps.some(g=>g.status==='parse_failed'));
});

test('RW-G2b structural corruption still fails only the affected course',async t=>{
  const {listCatalog}=await api();const good={section:[{id:8501}],cm:[{id:9501,sectionid:8501,modname:'page'}]};
  const badStates={null:null,array:[],sections:{section:{},cm:[]},modules:{section:[],cm:{}},duplicateSection:{section:[{id:8401},{id:8401}],cm:[]},duplicateCm:{section:[],cm:[{id:9401},{id:9401}]}};
  for(const [name,bad] of Object.entries(badStates)) await t.test(name,async()=>{
    const page={courses:[{id:7401,shortname:'SYN1357'},{id:7501,shortname:'SYN9753'}],nextoffset:0};
    const value=await listCatalog(ajaxTransport({0:page},{7401:JSON.stringify(bad),7501:JSON.stringify(good)}),scope);
    assert.equal(value.data.objects.length,1);assert.equal(value.data.objects[0].cmid,9501);
    assert.ok(value.coverage_gaps.some(g=>g.name==='course:7401:state' && g.status==='parse_failed'));
    assert.ok(value.data.coverage.items.some(g=>g.name==='course:7501:state' && g.status==='fetched'));
  });
});

test('RW-G2b empty timeline page terminates even with unchanged or advancing nextoffset',async()=>{
  const {listCatalog}=await api();
  for(const nextoffset of [9,10,-1,0]) {
    const fixture=repairFixture();fixture.timeline[9].nextoffset=nextoffset;
    const transport=ajaxTransport(fixture.timeline,{7301:{section:[],cm:[]}});
    const value=await listCatalog(transport,scope);
    assert.equal(value.outcome,'ok');assert.equal(value.data.cursor,null);assert.deepEqual(value.coverage_gaps,[]);
    assert.deepEqual(transport.calls.filter(c=>c.methodname===timelineMethod).map(c=>c.args.offset),[0,9]);
    assert.equal(value.data.coverage.complete_within_scope,true);
  }
  const transport=ajaxTransport({0:{courses:[],nextoffset:9}},{});
  assert.equal((await listCatalog(transport,scope)).outcome,'empty');assert.equal(transport.calls.length,1);
});

test('RW-G2b nonempty timeline page with nonadvancing offset is retained and terminates',async()=>{
  const {listCatalog}=await api();
  for(const nextoffset of [9,3,0,-1]) {
    const pages={0:{courses:[{id:7301}],nextoffset:9},9:{courses:[{id:7302}],nextoffset}};
    const transport=ajaxTransport(pages,{7301:{section:[],cm:[]},7302:{section:[],cm:[]}});
    const value=await listCatalog(transport,scope);
    assert.equal(value.outcome,'ok');assert.deepEqual(value.data.courses.map(c=>c.course_id),[7301,7302]);
    assert.equal(value.data.cursor,null);assert.equal(transport.calls.length,4);
  }
});

test('RW-G2b unique course resolves from shortname or fullname despite unrelated catalog gaps',async()=>{
  const {resolveReference}=await api();const value=await repairCatalog();
  for(const field of ['code','name']) {
    const index=structuredClone(value);index.data.courses[0].code=null;index.data.courses[0].name='Synthetic workshop';
    index.data.courses[0][field]='Synthetic SYN8642 workshop';
    for(const query of ['8642','SYN8642','syn8642']) {
      const r=GatewayResult(resolveReference(index,query,scope));
      assert.equal(r.data.resolution,'resolved');assert.equal(r.data.object_ref.object_id,7301);
      assert.equal(r.outcome,'partial');assert.deepEqual(r.coverage_gaps,value.coverage_gaps);
    }
  }
  for(const invalid of ['SYN18642','SYN86420','XSYN8642','SYN8642X']) {
    const index=structuredClone(value);index.data.courses[0].code=invalid;index.data.courses[0].name='Synthetic workshop';
    for(const query of ['8642','SYN8642']) assert.equal(resolveReference(index,query,scope).data.resolution,'not_found');
  }
  const index=structuredClone(value);index.data.courses[0].code=null;index.data.courses[0].name='Synthetic workshop 8642';
  assert.equal(resolveReference(index,'8642',scope).data.resolution,'not_found');
});

test('RW-G2b A2 aliases return assign and lti components without confusing larger numbers',async()=>{
  const {resolveReference}=await api();const value=await repairCatalog();
  for(const query of ['8642 A2','SYN8642 (a 2)','A2','Assessment 2','Assignment 2','Assessment Task 2','(A2)','8642 Assessment (Task) (2)']) {
    const r=GatewayResult(resolveReference(value,query,scope));
    assert.equal(r.data.resolution,'components',query);assert.equal(r.data.object_ref,null);
    assert.deepEqual(r.data.components.map(o=>[o.cmid,o.module_type]),[[9301,'assign'],[9302,'lti']]);
    assert.deepEqual(r.coverage_gaps,value.coverage_gaps);
  }
  for(const title of ['A2','Assessment 2','Assignment 2','Assessment Task 2','(a 2)','Assessment (Task) (2)']) {
    const index=structuredClone(value);index.data.objects.find(o=>o.cmid===9301).name=title;
    assert.deepEqual(resolveReference(index,'A2',scope).data.components.map(o=>o.cmid),[9301,9302],title);
  }
});

test('RW-G2b multiple terms remain ambiguous even when only one course has matching components',async()=>{
  const {resolveReference}=await api();const value=await repairCatalog();
  value.data.courses.push({...value.data.courses[0],course_id:7302,term:'2025-T2',object_ref:{...value.data.courses[0].object_ref,course_id:7302,object_id:7302}});
  for(const query of ['8642','8642 A2','A2']) {
    const r=resolveReference(value,query,scope);assert.equal(r.data.resolution,'ambiguous');assert.equal(r.data.object_ref,null);assert.deepEqual(r.data.components,[]);
  }
  assert.equal(resolveReference(value,'8642',{...scope,term:'2026-T2'}).data.resolution,'resolved');
  assert.equal(resolveReference(value,'8642 A2',{...scope,term:'2026-T2'}).data.resolution,'components');
});

test('RW-G2b orphan coverage reasons survive item-budget continuation without lost modules',async()=>{
  const {listCatalog}=await api();const fixture=repairFixture();
  const transport=ajaxTransport(fixture.timeline,{7301:JSON.stringify(fixture.state)},{policy:{max_items:2}});
  let cursor=null;let final;const modules=[];let attempts=0;
  do {
    final=GatewayResult(await listCatalog(transport,scope,cursor));modules.push(...final.data.objects);cursor=final.data.cursor;
    assert.ok(++attempts<20);
  }while(cursor);
  assert.equal(modules.length,fixture.state.cm.length);assert.equal(new Set(modules.map(o=>o.cmid)).size,modules.length);
  assert.equal(final.data.coverage.items.filter(g=>g.reason==='section_not_listed').length,7);
  assert.ok(!final.coverage_gaps.some(g=>g.status==='parse_failed'));
});
test('RW-G2 valid empty AJAX catalog is empty; known modules can be fully enumerated',async()=>{
  const {listCatalog}=await api();
  const empty=await listCatalog(ajaxTransport({0:{courses:[],nextoffset:0}},{}),scope);
  assert.equal(empty.outcome,'empty');assert.deepEqual(empty.coverage_gaps,[]);
  const state=jsonFixture('state');state.cm=state.cm.filter(c=>['resource','assign','label','folder','forum'].includes(c.module));
  state.section.forEach(s=>s.cmlist=s.cmlist.filter(id=>state.cm.some(c=>c.id===id)));
  const value=await listCatalog(ajaxTransport(timeline(),{7101:JSON.stringify(state),7102:states()[7102]}),scope);
  assert.equal(value.outcome,'ok');assert.equal(value.data.coverage.complete_within_scope,true);
});
test('RW-G2 HTML fallback uses strict catalog/course/section route arguments',async()=>{
  const {listCatalog}=await api();const url=`${baseUrl}course/view.php?id=7201`;
  const section=`${baseUrl}course/section.php?id=8201`;
  const transport=fakeTransport({[scope.url]:'<div class="coursebox" data-courseid="7201"><h3 class="coursename"><a href="../course/view.php?id=7201">Synthetic fallback</a></h3></div>',[url]:'<li class="section" data-sectionid="8201"><h3 class="sectionname">Synthetic summary</h3></li><a rel="next" href="section.php?id=8201">Next</a>',[section]:'<li class="section" data-sectionid="8201"><li class="activity modtype_page" id="module-9201"><a href="../mod/page/view.php?id=9201">Synthetic guide</a></li></li>'});
  const value=await listCatalog(transport,scope);
  assert.deepEqual(transport.calls.map(c=>({route:c.route,args:c.args})),[{route:'catalog',args:{}},{route:'course',args:{id:7201}},{route:'section',args:{id:8201}}]);
  assert.equal(value.outcome,'partial');assert.equal(value.data.objects[0].cmid,9201);
});

test('RW-G2 negative nextoffset terminates timeline without omitting courses',async()=>{
  const {listCatalog}=await api();const page=jsonFixture('timeline-first');page.nextoffset=-1;
  const state={section:[],cm:[]};const transport=ajaxTransport({0:page},{7101:JSON.stringify(state)});
  const value=await listCatalog(transport,scope);assert.equal(value.outcome,'ok');assert.equal(value.data.courses.length,1);assert.equal(transport.calls.length,2);
});

test('RW-G2 exhausted empty state after a budget cursor is not a globally empty catalog',async()=>{
  const {listCatalog}=await api();const page=jsonFixture('timeline-first');page.nextoffset=0;
  const transport=ajaxTransport({0:page},{7101:JSON.stringify({section:[],cm:[]})},{policy:{max_items:1}});
  const first=await listCatalog(transport,scope);assert.equal(first.outcome,'partial');assert.ok(first.data.cursor);
  const final=await listCatalog(transport,scope,first.data.cursor);assert.equal(final.outcome,'ok');assert.equal(final.data.coverage.complete_within_scope,true);
});
