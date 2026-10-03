import test from 'node:test';
import assert from 'node:assert/strict';
import { GatewayResult } from '../contracts.mjs';
import { fakeTransport, fixture, scope, baseUrl } from './fake_transport.mjs';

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

test('reads both catalog pages and preserves course metadata', async () => {
  const {listCatalog} = await api(); const transport = fakeTransport(pages());
  const result = GatewayResult(await listCatalog(transport, scope));
  assert.equal(result.outcome, 'ok'); assert.equal(result.data.coverage.complete_within_scope, true);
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
  assert.equal(result.coverage_gaps[0].status, 'inaccessible'); assert.equal(result.data.cursor.url, next);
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
    assert.equal(result.data.object_ref.course_id,41); assert.equal(result.data.resolution,'resolved');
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
test('valid empty list differs from unknown HTML and pagination loops', async () => {
  const {listCatalog} = await api();
  const empty=await listCatalog(fakeTransport({[scope.url]:'<main id="region-main"><div data-region="courses-view"><p class="no-courses">No courses</p></div></main>'}),scope);
  assert.equal(empty.outcome,'empty'); assert.deepEqual(empty.coverage_gaps,[]);
  const unknown=await listCatalog(fakeTransport({[scope.url]:'<main>Unrecognized body</main>'}),scope);
  assert.equal(unknown.outcome,'partial'); assert.equal(unknown.coverage_gaps[0].status,'parse_failed');
  const entries=pages(); entries[next]=fixture('catalog','second')+'<a rel="next" href="courses.php?page=1">Next</a>';
  const loop=await listCatalog(fakeTransport(entries),scope); assert.equal(loop.outcome,'partial'); assert.equal(loop.data.coverage.complete_within_scope,false);
});

test('discovered dashboard courses are followed and their section-only page inherits metadata', async () => {
  const {listCatalog}=await api(); const courseUrl=`${baseUrl}course/view.php?id=60`;
  const transport=fakeTransport({[scope.url]:'<main id="region-main"><div class="dashboard-card" data-course-id="60" data-shortname="SYN3782" data-term="2026-S2" data-campus="MY"><h3 class="coursename"><a href="../course/view.php?id=60">Synthetic course</a></h3></div></main>',[courseUrl]:'<main id="region-main"><ul><li class="section" data-sectionid="600"><h3 class="sectionname">Week One</h3><ul><li class="activity modtype_page" id="module-601"><a href="../mod/page/view.php?id=601">Guide</a></li></ul></li></ul></main>'});
  const result=await listCatalog(transport,scope); assert.equal(result.outcome,'ok'); assert.equal(transport.calls.length,2);
  assert.equal(result.data.courses.length,1); assert.equal(result.data.courses[0].term,'2026-S2'); assert.equal(result.data.objects[0].course_id,60);
});
test('course numeric aliases are exact and query may contain a term or a specific A2 part', async () => {
  const {resolveReference}=await api(); const index=await catalog();
  const term=resolveReference(index,'3782 2026-S2',scope); assert.equal(term.data.candidates.length,1); assert.equal(term.data.object_ref.course_id,41);
  const part=resolveReference(index,'3782 A2 Part A',{...scope,term:'2026-S2'}); assert.equal(part.data.candidates.length,1); assert.equal(part.data.object_ref.object_id,901);
  const changed=structuredClone(index); changed.data.courses.push({...changed.data.courses[0],course_id:99,code:'MGM13782',name:'MGM13782 Synthetic',aliases:[]});
  assert.equal(resolveReference(changed,'3782',scope).data.candidates.length,2);
});
test('empty catalog and no match resolve to genuinely empty, not authorization failure', async () => {
  const {listCatalog,resolveReference}=await api();
  const empty=await listCatalog(fakeTransport({[scope.url]:'<div class="no-courses">No courses</div>'}),scope);
  assert.equal(GatewayResult(resolveReference(empty,'3782',scope)).outcome,'empty');
  assert.equal(GatewayResult(resolveReference(await catalog(),'unmatched',scope)).outcome,'empty');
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
