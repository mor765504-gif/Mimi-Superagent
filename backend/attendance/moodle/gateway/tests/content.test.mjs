import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { homedir } from 'node:os';
import { GatewayResult } from '../contracts.mjs';
import { fakeTransport, fixture, ref, baseUrl } from './fake_transport.mjs';

async function api() {
  const url = new URL('../content.mjs',import.meta.url);
  const module=await import(url.href).catch(error => { if(error.code==='ERR_MODULE_NOT_FOUND' && error.url===url.href) return {}; throw error; });
  assert.equal(typeof module.readObject,'function','G2 readObject must be implemented'); return module;
}
const bookUrl=`${baseUrl}mod/book/view.php?id=910&chapterid=1`;
const chapter2=`${baseUrl}mod/book/view.php?id=910&chapterid=2`;
const page = (name,url) => ({html:fixture('content',name),url});

test('Page separates original HTML, text and evidence and preserves tables',async () => {
  const {readObject}=await api(); const object=ref('page',904);
  const result=GatewayResult(await readObject(fakeTransport({'page:904':page('page',`${baseUrl}mod/page/view.php?id=904`)}),object));
  assert.equal(result.outcome,'ok'); assert.match(result.data.html,/<table>/); assert.match(result.data.html,/<thead>/);
  assert.match(result.data.text,/Reasoning\s+10/); assert.doesNotMatch(result.data.text,/Navigation noise/);
  assert.equal(result.evidence.length,1); assert.deepEqual(result.evidence[0].source_ref,object);
  assert.equal(result.evidence[0].kind,'web_snapshot');
  assert.equal(result.evidence[0].sha256,createHash('sha256').update(fixture('content','page')).digest('hex'));
});
test('relative same-origin links retain Moodle subdirectory and external handoff is explicit',async () => {
  const {readObject}=await api(); const transport=fakeTransport({'page:904':page('page',`${baseUrl}mod/page/view.php?id=904`)});
  const result=await readObject(transport,ref('page',904));
  assert.equal(result.data.links.find(l=>l.name==='Guide').url,`${baseUrl}pluginfile.php/41/guide.pdf`);
  assert.equal(result.data.links.find(l=>l.name==='External reading').status,'external_handoff'); assert.equal(transport.calls.length,1);
  assert.equal(result.data.coverage.complete_within_scope,true,'Page scope is original page, not linked downloads');
});
test('Book traverses every discovered chapter once',async () => {
  const {readObject}=await api(); const transport=fakeTransport({'book:910':page('book-first',bookUrl),[chapter2]:page('book-second',chapter2)});
  const result=GatewayResult(await readObject(transport,ref('book',910)));
  assert.equal(result.outcome,'ok'); assert.equal(result.data.documents.length,2); assert.equal(transport.calls.length,2);
  assert.match(result.data.text,/First chapter text/); assert.match(result.data.text,/Second chapter text/); assert.equal(result.evidence.length,2);
});
test('Book chapter failure and read budget produce partial coverage',async () => {
  const {readObject}=await api();
  for (const transport of [fakeTransport({'book:910':page('book-first',bookUrl),[chapter2]:{outcome:'denied'}}),fakeTransport({'book:910':page('book-first',bookUrl)},{policy:{max_pages:1}})]) {
    const result=GatewayResult(await readObject(transport,ref('book',910)));
    assert.equal(result.outcome,'partial'); assert.equal(result.data.coverage.complete_within_scope,false); assert.equal(result.data.cursor.pending[0].url,chapter2);
  }
});
test('nested Folder preserves hierarchy and enumerates linked child folder',async () => {
  const {readObject}=await api(); const child=`${baseUrl}mod/folder/view.php?id=912`;
  const result=GatewayResult(await readObject(fakeTransport({'folder:911':page('folder',`${baseUrl}mod/folder/view.php?id=911`),[child]:page('folder-child',child)}),ref('folder',911)));
  assert.equal(result.outcome,'ok'); assert.equal(result.data.files.length,3);
  const file=result.data.files.find(f=>f.name==='sample.csv'); assert.deepEqual(file.path,['Week 1','Datasets','sample.csv']);
  assert.equal(file.status,'not_checked','enumeration is not a downloaded attachment'); assert.equal(result.data.documents.length,2);
  const childProof=result.evidence.find(e=>e.url===child); assert.equal(childProof.source_ref.object_id,912); assert.equal(childProof.source_ref.kind,'course_module');
});
test('forum follows discussion, retains nested posts and all attachment relationships',async () => {
  const {readObject}=await api(); const discussion=`${baseUrl}mod/forum/discuss.php?d=51`;
  const result=GatewayResult(await readObject(fakeTransport({'forum:920':page('forum',`${baseUrl}mod/forum/view.php?id=920`),[discussion]:page('discussion',discussion)}),ref('forum',920)));
  assert.equal(result.outcome,'ok'); assert.equal(result.data.posts.length,2); assert.equal(result.data.files.length,2);
  const parent=result.data.posts.find(p=>p.post_id==='501'); const reply=result.data.posts.find(p=>p.post_id==='502');
  assert.equal(reply.parent_post_id,'501'); assert.equal(parent.attachments.length,1); assert.match(parent.text,/Updated requirements/); assert.doesNotMatch(parent.text,/Clarification reply/);
});
test('URL is an external handoff and does not fetch the target',async () => {
  const {readObject}=await api(); const transport=fakeTransport({'url:930':page('url',`${baseUrl}mod/url/view.php?id=930`)});
  const result=GatewayResult(await readObject(transport,ref('url',930)));
  assert.equal(result.outcome,'partial'); assert.equal(result.coverage_gaps[0].status,'external_handoff'); assert.equal(transport.calls.length,1);
});

test('URL to a same-origin Moodle Page follows its discovered route and retains child identity',async () => {
  const {readObject}=await api(); const target=`${baseUrl}mod/page/view.php?id=904`;
  const transport=fakeTransport({'url:930':{html:'<main id="region-main"><div class="urlworkaround"><a href="../page/view.php?id=904">Internal Page</a></div></main>',url:`${baseUrl}mod/url/view.php?id=930`},[target]:page('page',target)});
  const result=GatewayResult(await readObject(transport,ref('url',930)));
  assert.equal(result.outcome,'ok'); assert.equal(transport.calls.length,2); assert.match(result.data.text,/Original guide/);
  assert.equal(result.evidence[1].source_ref.object_id,904); assert.equal(result.data.links[0].status,'not_checked');
});

test('URL to same-origin attachment is not falsely labeled external or claimed downloaded',async () => {
  const {readObject}=await api(); const transport=fakeTransport({'url:930':{html:'<main id="region-main"><div class="urlworkaround"><a href="../../pluginfile.php/41/guide.pdf">Internal asset</a></div></main>',url:`${baseUrl}mod/url/view.php?id=930`}});
  const result=await readObject(transport,ref('url',930)); assert.equal(result.outcome,'partial'); assert.equal(result.coverage_gaps[0].status,'not_checked'); assert.equal(transport.calls.length,1);
});
test('unknown module is retained with not_checked gap',async () => {
  const {readObject}=await api(); const object=ref('custom_plugin',940); const transport=fakeTransport({});
  const result=GatewayResult(await readObject(transport,object));
  assert.equal(result.outcome,'partial'); assert.deepEqual(result.data.object_ref,object); assert.equal(result.coverage_gaps[0].status,'not_checked'); assert.equal(transport.calls.length,0);
});
test('course_module identity dispatches by observed module route without converting cmid to instance',async () => {
  const {readObject}=await api(); const object=ref('course_module',904);
  const result=await readObject(fakeTransport({'course_module:904':page('page',`${baseUrl}mod/page/view.php?id=904`)}),object);
  assert.equal(result.data.module_type,'page'); assert.equal(result.evidence[0].cmid,904); assert.equal(result.evidence[0].module_instance_id,null); assert.deepEqual(result.evidence[0].source_ref,object);
});
test('first read auth failure is not empty and missing content container is partial',async () => {
  const {readObject}=await api();
  const auth=GatewayResult(await readObject(fakeTransport({'page:904':{outcome:'login_required'}}),ref('page',904))); assert.equal(auth.outcome,'login_required'); assert.equal(auth.data,null);
  const bad=await readObject(fakeTransport({'page:904':{html:'<main id="region-main">Unsupported layout</main>',url:`${baseUrl}mod/page/view.php?id=904`}}),ref('page',904));
  assert.equal(bad.outcome,'partial'); assert.ok(bad.coverage_gaps.some(g=>g.status==='parse_failed'));
});
test('EvidenceRef maps through actual capability/v1 MaterialRef type',async () => {
  const {readObject}=await api(); const result=await readObject(fakeTransport({'page:904':page('page',`${baseUrl}mod/page/view.php?id=904`)}),ref('page',904));
  const check=spawnSync(process.env.ATTENDANCE_TEST_PYTHON ?? `${homedir()}/.hermes/hermes-agent/venv/bin/python`,['-c','import json,sys; from adapters.capability_contracts import moodle_evidence_ref_to_material_ref; print(json.dumps([moodle_evidence_ref_to_material_ref(e).to_dict() for e in json.load(sys.stdin)]))'],{input:JSON.stringify(result.evidence),encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'core:.'}});
  assert.equal(check.status,0,check.stderr); const materials=JSON.parse(check.stdout); assert.equal(materials.length,1); assert.equal(materials[0].blob_ref,result.evidence[0].blob_ref);
});

test('forum pagination is followed after a discussion and denied later page remains partial',async () => {
  const {readObject}=await api(); const discussion=`${baseUrl}mod/forum/discuss.php?d=51`;
  const next=`${baseUrl}mod/forum/discuss.php?d=51&page=1`;
  const pages={'forum:920':page('forum',`${baseUrl}mod/forum/view.php?id=920`),[discussion]:{html:fixture('content','discussion')+'<nav class="pagination"><a rel="next" href="discuss.php?d=51&amp;page=1">Next</a></nav>',url:discussion},[next]:{outcome:'denied'}};
  const transport=fakeTransport(pages); const result=await readObject(transport,ref('forum',920));
  assert.equal(result.outcome,'partial'); assert.equal(transport.calls.length,3); assert.equal(result.data.coverage.complete_within_scope,false);
});
test('same-domain Book URL with a different book ID is not silently fetched',async () => {
  const {readObject}=await api(); const html=fixture('content','book-first').replace('id=910&amp;chapterid=2','id=999&amp;chapterid=2');
  const result=await readObject(fakeTransport({'book:910':{html,url:bookUrl}}),ref('book',910));
  assert.equal(result.outcome,'partial'); assert.equal(result.data.documents.length,1);
});
test('source snapshots require a real host blob reference and safe HTML body',async () => {
  const {readObject}=await api();
  const transport={async read(){return GatewayResult({protocol_version:'moodle-gateway/v1',request_id:'test-host',outcome:'ok',data:{html:fixture('content','page'),url:`${baseUrl}mod/page/view.php?id=904`,fetched_at:'2026-10-03T03:00:00Z'},coverage_gaps:[],evidence:[],error:null});}};
  const result=await readObject(transport,ref('page',904)); assert.equal(result.outcome,'partial'); assert.deepEqual(result.evidence,[]);
});

test('forum post with unknown body markup and Book with no TOC have explicit coverage gaps',async () => {
  const {readObject}=await api();
  const forum=await readObject(fakeTransport({'forum:920':{html:'<main id="region-main"><article class="forumpost" data-post-id="501"><div class="unknown-layout">Unparsed original body</div></article></main>',url:`${baseUrl}mod/forum/view.php?id=920`}}),ref('forum',920));
  assert.equal(forum.outcome,'partial'); assert.equal(forum.data.posts[0].post_id,'501'); assert.ok(forum.coverage_gaps.some(g=>g.status==='parse_failed'));
  const book=await readObject(fakeTransport({'book:910':{html:'<main id="region-main"><div class="book_content">First chapter</div></main>',url:bookUrl}}),ref('book',910));
  assert.equal(book.outcome,'partial'); assert.ok(book.coverage_gaps.some(g=>g.status==='not_checked'));
});

test('malformed transport result is a coverage gap, not an escaped empty result',async () => {
  const {readObject}=await api(); const response={async read(){return {unexpected:true};}};
  const result=GatewayResult(await readObject(response,ref('page',904))); assert.equal(result.outcome,'unavailable'); assert.equal(result.data,null);
});

test('RW-G2 lti is an explicit external handoff, including observed course_module routes',async()=>{
  const {readObject}=await api();const transport=fakeTransport({});
  const direct=await readObject(transport,ref('lti',950));
  assert.equal(direct.outcome,'partial');assert.equal(direct.coverage_gaps[0].status,'external_handoff');assert.equal(transport.calls.length,0);
  const observed=await readObject(fakeTransport({'course_module:950':{html:'<main>Synthetic launch</main>',url:`${baseUrl}mod/lti/view.php?id=950`}}),ref('course_module',950));
  assert.equal(observed.data.module_type,'lti');assert.equal(observed.coverage_gaps[0].status,'external_handoff');
  for(const type of ['cms','groupselect','h5pactivity']) {
    const unknown=await readObject(transport,ref(type,950));assert.equal(unknown.coverage_gaps[0].status,'not_checked');
  }
});
