import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { syntheticCourse, privateDir, hash, pdf, csv, ref, response } from './assignment_fakes.mjs';

async function setup(t, options) {
  let api;
  try { api = await import('../assignment.mjs'); }
  catch (error) { if (error.code === 'ERR_MODULE_NOT_FOUND' && error.url?.endsWith('/assignment.mjs')) assert.fail('G3 buildAssignmentBundle implementation is missing'); throw error; }
  const files = await import('../files.mjs');
  const root = await privateDir(t), staging = await files.bindPrivateStaging(root);
  const course = await syntheticCourse(options);
  return {...api,...files,...course,root,staging};
}
const build = s => s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{freshness:'refresh',includePersonal:false,staging:s.staging});
test('synthetic A2 preserves source, two real attachments, all rubric levels and blocked gap', async t => {
  const s = await setup(t), bundle = await build(s);
  const body = bundle.components.find(c => c.name === 'body');
  assert.match(body.data.text,/Verbatim teacher instructions & source text/);
  assert.equal(body.data.html,s.html); assert.equal(body.evidence_refs[0].kind,'web_snapshot');
  assert.deepEqual(new Set(bundle.attachments.map(a => a.sha256)),new Set([hash(pdf),hash(csv)]));
  assert.equal(bundle.rubric.criteria.length,2);
  assert.deepEqual(bundle.rubric.criteria[0].levels.map(l => l.points),[0,1,2,3]);
  assert.equal(bundle.rubric.criteria[0].levels[0].description,'No submission');
  assert.match(bundle.rubric.criteria[1].levels[3].description,/Keep the final remark/);
  assert.ok(bundle.components.some(c => c.data?.text?.includes('Verbatim instructions in another section')));
  assert.equal(bundle.related_notices.length,1); assert.equal(bundle.related_notices[0].source_ref.object_id,23);
  assert.ok(bundle.missing_items.length>0); assert.equal(bundle.coverage.complete_within_scope,false);
  assert.ok(!JSON.stringify(bundle).includes('SYNTHETIC_SECRET'));
  assert.ok(!JSON.stringify(bundle).includes('Synthetic personal feedback'));
  const { Bundle } = await import('../contracts.mjs'); assert.deepEqual(Bundle(bundle),bundle);
});
test('fully checked finite scope complete, unknown cutoff null; unseen sources not absent', async t => {
  const s = await setup(t,{blocked:false});
  s.content.get(JSON.stringify(ref('forum_post',23))).conflicts=[];
  let bundle = await build(s);
  assert.equal(bundle.coverage.complete_within_scope,true);
  assert.deepEqual(bundle.components.find(c=>c.name==='dates').data.cutoff,{value:null,source:null,timezone:null});
  s.content.get(JSON.stringify(s.assignment)).checked.rubric=false;
  delete s.content.get(JSON.stringify(s.assignment)).rubric_html;
  bundle = await build(s); assert.equal(bundle.components.find(c=>c.name==='rubric').status,'not_checked');
  assert.equal(bundle.coverage.complete_within_scope,false);
});
test('includePersonal isolates submission and feedback without rubric-based status inference', async t => {
  const s = await setup(t);
  const bundle = await s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{freshness:'refresh',includePersonal:true,staging:s.staging});
  assert.equal(bundle.components.find(c=>c.name==='personal:submission').data.text,'Synthetic submitted work');
  assert.equal(bundle.components.find(c=>c.name==='personal:feedback').data.text,'Synthetic personal feedback');
  assert.ok(!Object.hasOwn(bundle.rubric,'submission_status'));
});
test('catalog incompleteness, unknown reader and missing folder traversal remain coverage gaps', async t => {
  const s = await setup(t,{blocked:false});
  s.catalog.complete_within_scope=false;
  s.catalog.coverage_gaps=[{name:'catalog page 2',status:'inaccessible'}];
  delete s.content.get(JSON.stringify(ref('folder',24))).children;
  s.content.get(JSON.stringify(ref('folder',24))).checked.children=false;
  const bundle = await build(s);
  assert.equal(bundle.coverage.complete_within_scope,false);
  assert.ok(bundle.missing_items.some(x=>x.name.includes('children')));
  assert.ok(bundle.missing_items.some(x=>x.name.includes('catalog')));
});
test('bounded graph traversal reports budget; similar titles do not establish relation', async t => {
  const s = await setup(t);
  const bundle = await s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{freshness:'refresh',staging:s.staging,limits:{maxObjects:1}});
  assert.ok(bundle.missing_items.some(x=>x.status==='budget_exceeded'));
  assert.ok(!bundle.related_notices.some(x=>x.source_ref.object_id===99));
});
test('manifest has byte-verified originals and derived; tampering prevents export', async t => {
  const s = await setup(t), bundle = await build(s), outDir=join(s.root,'export');
  const manifest = await s.writeBundlePackage(bundle,outDir);
  assert.ok((await readdir(outDir)).includes('originals')); assert.ok((await readdir(outDir)).includes('derived'));
  assert.deepEqual(JSON.parse(await readFile(join(outDir,'manifest.json'),'utf8')),manifest);
  for (const entry of manifest.files) assert.equal(hash(await readFile(join(outDir,entry.path))),entry.sha256);
  assert.ok(manifest.files.some(x=>x.path.startsWith('originals/')&&x.sha256===hash(pdf)));
  assert.ok(manifest.files.some(x=>x.path.startsWith('derived/')));
  await assert.rejects(s.writeBundlePackage(bundle,outDir),/exist/);
  await writeFile(s.resolveStagedEvidence(bundle.attachments[0]),'tampered');
  await assert.rejects(s.writeBundlePackage(bundle,join(s.root,'tampered-export')),/hash/);
});
test('JSON evidence consumes the existing F0 MaterialRef mapping', async t => {
  const s = await setup(t), bundle=await build(s);
  const script='import json,sys\nfrom adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref\nitems=json.load(sys.stdin)\nfor item in items: moodle_evidence_ref_to_material_ref(item).validate()\nprint("validated",len(items),"MaterialRef values")';
  const result = spawnSync(`${process.env.HOME}/.hermes/hermes-agent/venv/bin/python`,['-c',script],{input:JSON.stringify(bundle.evidence_refs),encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'core:.'}});
  assert.equal(result.status,0,result.stderr); assert.match(result.stdout,/validated [1-9]\d* MaterialRef values/);
});
test('rubric embedded in body and marking guide are fully parsed from DOM', async t => {
  const s=await setup(t,{blocked:false}),data=s.content.get(JSON.stringify(s.assignment));
  data.html+=s.rubric; delete data.rubric_html;
  let bundle=await build(s);
  assert.equal(bundle.rubric.criteria.length,2); assert.equal(bundle.rubric.criteria[1].levels.length,4);
  data.rubric_html='<table class="markingguide"><tr class="criterion"><td>Argument <b>original detail</b></td><td class="score">Maximum score 20</td><td class="remark">Teacher note</td></tr><tr class="criterion"><td>Evidence</td><td class="score">Maximum score 10</td><td>Second note</td></tr></table>';
  data.rubric_kind='marking_guide';bundle=await build(s);
  assert.equal(bundle.rubric.kind,'marking_guide');assert.equal(bundle.rubric.criteria.length,2);assert.equal(bundle.rubric.criteria[0].levels[0].points,20);
  assert.match(bundle.rubric.criteria[0].description,/original detail/);
});
test('malformed rubric remains parse_failed; explicitly absent requires observed check', async t => {
  const s=await setup(t,{blocked:false}),data=s.content.get(JSON.stringify(s.assignment));
  data.rubric_html='<p>Unparseable grading table</p>';
  let bundle=await build(s);assert.equal(bundle.components.find(c=>c.name==='rubric').status,'parse_failed');
  assert.equal(bundle.coverage.complete_within_scope,false);
  delete data.rubric_html;bundle=await build(s);assert.equal(bundle.components.find(c=>c.name==='rubric').status,'explicitly_absent');
});
test('nested related folder, direct body file and unresolved association are all accounted', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment)),child=ref('page',25);
  data.html+='<p><a href="/file/two">Direct teacher file</a></p>';
  s.content.get(JSON.stringify(ref('folder',24))).children=[child];
  s.content.set(JSON.stringify(child),{html:'<p>Nested original instructions.</p>',url:'https://school.invalid/page/25',checked:{assets:true}});
  s.catalog.objects.push({object_ref:ref('page',26),url:'https://school.invalid/page/26',relationships:[{assignment_ref:s.assignment,type:'similar_name',evidence:'A2'}]});
  const bundle=await build(s);
  assert.ok(bundle.components.some(c=>c.data?.text==='Nested original instructions.'));
  assert.ok(bundle.missing_items.some(x=>x.name.startsWith('unresolved_relation:')));
  assert.equal(bundle.attachments.filter(a=>a.sha256===hash(csv)).length,1);
});
test('personal files are excluded by default and stored exclusively in personal export directory', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  data.personal.submission.assets=[{...s.first,original_name:'synthetic-personal.pdf',source_ref:ref('submission_file',30)}];
  const bundle=await s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{freshness:'refresh',includePersonal:true,staging:s.staging});
  const personal=bundle.components.find(c=>c.name.startsWith('personal:submission:asset:'));
  assert.equal(personal.status,'fetched');assert.ok(!bundle.attachments.some(a=>a.source_ref.kind==='submission_file'));
  const out=join(s.root,'personal-export'),manifest=await s.writeBundlePackage(bundle,out);
  assert.ok(manifest.files.some(f=>f.path.startsWith('personal/')&&f.evidence_ref?.source_ref.kind==='submission_file'));
  assert.ok(!manifest.files.some(f=>f.path.startsWith('originals/')&&f.evidence_ref?.source_ref.kind==='submission_file'));
  assert.ok(!(await readFile(join(out,'derived/bundle.json'),'utf8')).includes('Synthetic personal feedback'));
});
test('cross-account related references never reach reader and cannot mark complete', async t => {
  const s=await setup(t),other={...ref('page',27),account_ref:'different-synthetic-account'};
  s.content.get(JSON.stringify(s.assignment)).related_refs=[other];
  const bundle=await build(s);assert.ok(bundle.missing_items.some(x=>x.status==='inaccessible'));assert.equal(bundle.coverage.complete_within_scope,false);
});
test('body snapshots and derived text redact signed links while evidence bytes match', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  data.html+='<p><a href="https://external.invalid/file.pdf?token=SYNTHETIC_SECRET">External</a></p>';
  const bundle=await build(s);assert.ok(!JSON.stringify(bundle).includes('SYNTHETIC_SECRET'));
  const body=bundle.components.find(c=>c.name==='body');
  assert.equal(hash(await s.readStagedEvidence(body.evidence_refs[0])),body.evidence_refs[0].sha256);
});
test('visible personal DOM blocks never enter teacher snapshots or derived text', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  data.html+='<section data-personal="submission"><p>PRIVATE_SYNTHETIC_SUBMISSION</p></section><table class="feedbacktable"><tr><td>PRIVATE_SYNTHETIC_FEEDBACK</td></tr></table>';
  const bundle=await build(s);
  assert.ok(!JSON.stringify(bundle).includes('PRIVATE_SYNTHETIC_'));
  assert.match(bundle.components.find(c=>c.name==='body').data.text,/Verbatim teacher instructions/);
});
test('rubric derived cells also redact signed links and preserve all descriptions', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  data.rubric_html=s.rubric.replace('Sound analysis','<a href="https://external.invalid/file?token=SYNTHETIC_SECRET">Sound analysis</a>');
  const bundle=await build(s);
  assert.ok(!JSON.stringify(bundle).includes('SYNTHETIC_SECRET'));assert.match(bundle.rubric.criteria[0].levels[2].description,/Sound analysis/);
});
test('forged evidence metadata cannot escape originals export or spoof MIME', async t => {
  const s=await setup(t),bundle=await build(s),forged=structuredClone(bundle);
  forged.evidence_refs[0].original_name='../escape.pdf';
  await assert.rejects(s.writeBundlePackage(forged,join(s.root,'forged-export')),/metadata/);
});
test('signed original URL is used only inside fetch, never in bundle output', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment)),signed='https://external.invalid/synthetic-extra.pdf?token=SYNTHETIC_SECRET';
  const bytes=Buffer.from('%PDF-1.4\n% synthetic signed original\n%%EOF\n'),read=s.transport.read;
  data.html+=`<a href="${signed}">Extra teacher original</a>`;
  s.transport.read=async (route,args)=>{
    if(args.asset_ref.url.startsWith('https://external.invalid/synthetic-extra.pdf')) {
      if(args.asset_ref.url!==signed)throw new Error('synthetic signed token required');
      return {outcome:'ok',data:response(bytes)};
    }
    return read(route,args);
  };
  const bundle=await build(s);assert.ok(bundle.attachments.some(e=>e.sha256===hash(bytes)));
  assert.ok(!JSON.stringify(bundle).includes('SYNTHETIC_SECRET'));
});
test('explicitly related second rubric is preserved as another form, with no truncated levels', async t => {
  const s=await setup(t),data=s.content.get(JSON.stringify(ref('section',22)));
  data.rubric_html=s.rubric;data.rubric_kind='rubric';
  const bundle=await build(s);
  assert.equal(bundle.rubric.forms.length,2);
  assert.equal(bundle.rubric.forms[1].criteria[1].levels.length,4);
  assert.ok(bundle.components.some(c=>c.name.startsWith('related:')&&c.name.endsWith(':rubric')&&c.status==='fetched'));
});
