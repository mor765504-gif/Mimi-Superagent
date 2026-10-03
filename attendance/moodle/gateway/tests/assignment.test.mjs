import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { syntheticCourse, syntheticRanges, privateDir, hash, pdf, csv, ref, response, fixture } from './assignment_fakes.mjs';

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
// Synthetic intro only: strict fake downloads make decorative requests visible.
async function decorativeSetup(t, images, {blockedImage=false}={}) {
  const s=await setup(t,{blocked:false}),data=s.content.get(JSON.stringify(s.assignment));
  const brief='https://school.invalid/pluginfile.php/8/mod_assign/introattachment/0/invented-brief.pdf?forcedownload=1';
  const image='https://school.invalid/pluginfile.php/8/mod_assign/intro/0/invented-diagram.png';
  const png=Buffer.from([137,80,78,71,13,10,26,10,0,0,0,0]);
  data.html=`<div class="activity-description" id="intro"><p>Invented instructions.</p><div class="fileuploadsubmission"><a class="icon" href="${brief}">${images}Invented brief</a></div><img src="/pluginfile.php/8/mod_assign/intro/0/invented-diagram.png" width="16" height="16" alt="Synthetic content diagram"></div>`;
  data.introattachments=[];
  s.catalog.objects=[];
  const downloads=[];
  s.transport={async resolveHost(){return ['93.184.216.34'];},async read(route,args){
    assert.equal(route,'asset');
    const url=args.asset_ref.url;downloads.push(url);
    const result=url===brief?response(pdf):url===image&&!blockedImage?response(png,'image/png'):{status:403,headers:{},body:Buffer.from('synthetic denied')};
    return {outcome:'ok',data:result};
  }};
  return {...s,brief,image,png,downloads};
}
test('RW-G3d intro theme icon is skipped while PDF and pluginfile content image are fetched',async t=>{
  const icon='<img src="https://school.invalid/theme/image.php/boost/core/123/f/pdf" alt="PDF">';
  const s=await decorativeSetup(t,icon),bundle=await build(s);
  assert.deepEqual(s.downloads,[s.brief,s.image]);
  assert.deepEqual(bundle.attachments.map(a=>a.sha256),[hash(pdf),hash(s.png)]);
  assert.deepEqual(await s.readStagedEvidence(bundle.attachments[1]),s.png);
  assert.deepEqual(bundle.missing_items,[]);
  assert.equal(bundle.coverage.complete_within_scope,true);
  assert.equal(bundle.components.filter(c=>c.name.includes(':asset:')).length,2);
  assert.match(bundle.components.find(c=>c.name==='body').data.html,/theme\/image\.php/);
});
test('RW-G3d decorative src patterns match attendance helper semantics',async t=>{
  const sources=['/theme/image.php/boost/core/123/f/pdf','/pix/f/pdf.png','/user/icon.php/9/f1','/core/emoji/1/smile.png','https://gravatar.invalid/avatar/synthetic','/pluginfile.php/8/user/icon/0/f1?rev=1','/synthetic/f2?rev=2','/synthetic/f3?rev=3'];
  const s=await decorativeSetup(t,sources.map(src=>`<img src="${src}" alt="Synthetic decoration">`).join('')),bundle=await build(s);
  assert.deepEqual(s.downloads,[s.brief,s.image]);
  assert.equal(bundle.attachments.length,2);
  assert.deepEqual(bundle.missing_items,[]);
  assert.equal(bundle.coverage.complete_within_scope,true);
});
test('RW-G3d decorative classes match attendance helper semantics without filtering links',async t=>{
  const classes=['userpicture','icon','emoji','logo','avatar','smallicon','activityicon'];
  const s=await decorativeSetup(t,classes.map(cls=>`<img class="synthetic ${cls.toUpperCase()}" src="/pluginfile.php/8/mod_assign/intro/0/synthetic-${cls}.png">`).join('')),bundle=await build(s);
  assert.deepEqual(s.downloads,[s.brief,s.image]);
  assert.equal(bundle.attachments.length,2);
  assert.deepEqual(bundle.missing_items,[]);
  assert.equal(bundle.coverage.complete_within_scope,true);
});
test('RW-G3d inaccessible content image still creates a coverage gap',async t=>{
  const s=await decorativeSetup(t,'<img src="/theme/image.php/boost/core/123/f/pdf">',{blockedImage:true}),bundle=await build(s);
  assert.deepEqual(s.downloads,[s.brief,s.image]);
  assert.equal(bundle.attachments.length,1);
  assert.deepEqual(bundle.missing_items,[{name:'body:asset:2',status:'inaccessible'}]);
  assert.equal(bundle.coverage.complete_within_scope,false);
});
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

async function rangesSetup(t,options={}) {
  const api=await import('../assignment.mjs'),files=await import('../files.mjs'),root=await privateDir(t);
  return {...api,...files,...await syntheticRanges(options),root,staging:await files.bindPrivateStaging(root)};
}
test('RW-G3c descending and equal score intervals preserve all 25 raw cells in source order',async t=>{
  const html=await fixture('ranges-descending.html');
  const s=await rangesSetup(t,{mutate:()=>html}),bundle=await build(s);
  assert.equal(bundle.components.find(c=>c.name==='rubric').status,'fetched');
  assert.equal(bundle.rubric.criteria.length,5);
  for(const [order,criterion] of bundle.rubric.criteria.entries()) {
    assert.equal(criterion.order,order);
    assert.deepEqual(criterion.levels.map(l=>l.order),[0,1,2,3,4]);
    assert.deepEqual(criterion.levels.map(l=>l.points_range),[{min:24,max:30},{min:14,max:24},{min:7,max:14},{min:7,max:7},{min:0,max:7}]);
    assert.deepEqual(criterion.levels.map(l=>l.raw),['30 to 24 points','24 to 14 points','14 to 7 points','7 to 7 points','7 to 0 points']);
    assert.deepEqual(criterion.levels.map(l=>l.score_source),criterion.levels.map(l=>l.raw));
  }
  const rubric=bundle.components.find(c=>c.name==='rubric');
  assert.match((await s.readStagedEvidence(rubric.evidence_refs[0])).toString(),/30 to 24/);
});
for(const score of ['30 to points','to 24 points','X to 24 points','30 to X points','X to X points','30 nonsense points'])test(`RW-G3c incomplete/nonnumeric interval remains parse_failed: ${score}`,async t=>{
  const s=await rangesSetup(t,{mutate:html=>html.replace('1–4',score)}),bundle=await build(s);
  assert.equal(bundle.components.find(c=>c.name==='rubric').status,'parse_failed');
  assert.equal(bundle.rubric,null);assert.equal(bundle.coverage.complete_within_scope,false);
});
test('RW-G3 cmid builds five ranges criteria, exact original bytes, intro and date snapshots',async t=>{
  const s=await rangesSetup(t),bundle=await build(s);
  assert.deepEqual(bundle.assignment_ref,ref('assignment',901));
  assert.equal(bundle.coverage.complete_within_scope,true);
  const body=bundle.components.find(c=>c.name==='body');
  assert.match(body.data.html,/id="intro"/);assert.match(body.data.text,/fictional supply network & explain/);
  assert.ok(!body.data.text.includes('Invented framing'));
  assert.ok(!JSON.stringify(bundle).includes('PRIVATE_SYNTHETIC_PENDING'));
  assert.equal(bundle.rubric.kind,'rubric_ranges');assert.equal(bundle.rubric.criteria.length,5);
  assert.deepEqual(bundle.rubric.criteria.map(c=>c.order),[0,1,2,3,4]);
  assert.equal(bundle.rubric.criteria[0].description,'Invented framing');
  assert.deepEqual(bundle.rubric.criteria[0].levels.map(l=>l.points_range),[{min:0,max:0},{min:1,max:4},{min:5,max:8},{min:9,max:10}]);
  assert.equal(bundle.rubric.criteria[0].levels[0].description,'No submission');
  assert.equal(bundle.rubric.criteria[0].levels[1].points,null);
  assert.equal(bundle.rubric.criteria[0].levels[1].score_source,'1–4');
  assert.ok(!Object.hasOwn(bundle.rubric,'submission_status'));
  const rubric=bundle.components.find(c=>c.name==='rubric');
  assert.match(rubric.data.html,/rubricranges-criteria-4-levels-table/);assert.equal(rubric.evidence_refs[0].kind,'web_snapshot');
  assert.equal(rubric.evidence_refs[0].cmid,71);assert.equal(rubric.evidence_refs[0].module_instance_id,901);
  const dates=bundle.components.find(c=>c.name==='dates');
  assert.match(dates.data.open.source,/Opened: Thursday/);assert.match(dates.data.due.source,/Due: Thursday/);assert.match(dates.data.cutoff.source,/Cut-off date: Friday/);
  assert.equal(dates.data.due.timezone,null);assert.equal(dates.data.due.value,null);
  assert.match((await s.readStagedEvidence(dates.evidence_refs[0])).toString(),/activity-dates/);
  assert.equal(bundle.attachments.length,1);assert.equal(bundle.attachments[0].sha256,hash(pdf));
  assert.deepEqual(await s.readStagedEvidence(bundle.attachments[0]),pdf);
  const result=spawnSync(`${process.env.HOME}/.hermes/hermes-agent/venv/bin/python`,['-c','import json,sys\nfrom adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref\nfor item in json.load(sys.stdin): moodle_evidence_ref_to_material_ref(item).validate()'],{input:JSON.stringify(bundle.evidence_refs),encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'core:.'}});
  assert.equal(result.status,0,result.stderr);
});
test('RW-G3 missing instance ID stays null and exports an informational cmid package without substitution',async t=>{
  const s=await rangesSetup(t,{instance:false}),bundle=await build(s);
  assert.deepEqual(bundle.assignment_ref,s.assignment);assert.equal(bundle.coverage.complete_within_scope,true);
  assert.ok(!bundle.missing_items.some(g=>g.name==='module_instance_id_unresolved'));
  assert.equal(bundle.components.find(c=>c.name==='module_instance_id_unresolved').data.informational,true);
  assert.ok(bundle.evidence_refs.every(e=>e.cmid===71&&e.module_instance_id===null));
  const manifest=await s.writeBundlePackage(bundle,join(s.root,'unresolved'));
  assert.deepEqual(manifest.assignment_ref,s.assignment);
  const forged=structuredClone(bundle);forged.assignment_ref.object_id=999;
  await assert.rejects(s.writeBundlePackage(forged,join(s.root,'forged-unresolved')));
});
for(const [name,mutate] of [
  ['form only',html=>html.replace(' data-assignmentid="901"','')],
  ['attribute only',html=>html.replace('<input type="hidden" name="id" value="901">','')],
])test(`RW-G3 resolves instance from ${name}`,async t=>{
  const s=await rangesSetup(t,{mutate}),bundle=await build(s);assert.equal(bundle.assignment_ref.object_id,901);
});
for(const [name,mutate] of [
  ['missing levels',html=>html.replace('class="level"','class="unknown"')],
  ['invalid interval',html=>html.replace('1–4','four-ish')],
  ['empty criterion',html=>html.replace('Made-up presentation','')],
])test(`RW-G3 one malformed ranges criterion fails whole rubric: ${name}`,async t=>{
  const s=await rangesSetup(t,{mutate}),bundle=await build(s);
  assert.equal(bundle.components.find(c=>c.name==='rubric').status,'parse_failed');
  assert.equal(bundle.rubric,null);assert.equal(bundle.coverage.complete_within_scope,false);
});
test('RW-G3 personal status is separated on request and never inferred from rubric levels',async t=>{
  const s=await rangesSetup(t),bundle=await s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{includePersonal:true,staging:s.staging});
  assert.match(bundle.components.find(c=>c.name==='personal:submission').data.text,/PRIVATE_SYNTHETIC_PENDING/);
  const out=join(s.root,'personal'),manifest=await s.writeBundlePackage(bundle,out);
  assert.ok(!(await readFile(join(out,'derived/bundle.json'),'utf8')).includes('PRIVATE_SYNTHETIC_PENDING'));
  assert.ok(manifest.files.some(f=>f.path.startsWith('personal/')));
});
test('RW-G3 inaccessible intro attachment prevents complete',async t=>{
  const s=await rangesSetup(t,{blocked:true}),bundle=await build(s);
  assert.equal(bundle.attachments.length,0);assert.equal(bundle.coverage.complete_within_scope,false);
  assert.ok(bundle.missing_items.some(g=>g.status==='inaccessible'));
});
test('RW-G3 course module must be catalog-verified as assign before reading',async t=>{
  const s=await rangesSetup(t);s.catalog.objects[0].module_type='page';
  await assert.rejects(build(s),/assign/);assert.equal(s.calls.length,0);
});
test('RW-G3 standard rubric cannot silently retain a criterion without levels',async t=>{
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  data.rubric_html='<table class="gradingform_rubric"><tr class="criterion"><td>Good</td><td class="level" data-score="1">Synthetic level</td></tr><tr class="criterion"><td>Broken</td></tr></table>';
  const bundle=await build(s);assert.equal(bundle.components.find(c=>c.name==='rubric').status,'parse_failed');assert.equal(bundle.coverage.complete_within_scope,false);
});
test('RW-G3 navigation links are not assignment-related teacher content',async t=>{
  const s=await rangesSetup(t,{mutate:html=>html.replace('<div id="region-main">','<nav><a href="/mod/page/view.php?id=88">Other course activity</a></nav><div id="region-main">')});
  s.catalog.objects.push({object_ref:ref('course_module',88),module_type:'page',url:'https://school.invalid/mod/page/view.php?id=88'});
  const bundle=await build(s);assert.equal(s.calls.length,1);assert.equal(bundle.coverage.complete_within_scope,true);
});
test('RW-G3 English date text retains parsed local dates with unknown timezone',async t=>{
  const s=await rangesSetup(t),bundle=await build(s),dates=bundle.components.find(c=>c.name==='dates').data;
  assert.equal(dates.open.local_value,'2026-10-01T09:00:00');
  assert.equal(dates.due.local_value,'2026-10-15T23:59:00');
  assert.equal(dates.cutoff.local_value,'2026-10-16T23:59:00');
  assert.equal(dates.due.value,null);assert.equal(dates.due.timezone,null);
});
test('RW-G3 conflicting page IDs remain unresolved with explicit conflict',async t=>{
  const s=await rangesSetup(t,{mutate:html=>html.replace('name="id" value="901"','name="id" value="902"')}),bundle=await build(s);
  assert.deepEqual(bundle.assignment_ref,s.assignment);assert.ok(bundle.conflicts.some(c=>c.reason==='module_instance_id_conflict'));
  assert.equal(bundle.coverage.complete_within_scope,false);assert.ok(bundle.evidence_refs.every(e=>e.module_instance_id===null));
});
test('RW-G3 GET navigation id and unrelated form id cannot become assignment instance',async t=>{
  const s=await rangesSetup(t,{instance:false,mutate:html=>html.replace('</body>','<form method="get" action="/mod/assign/view.php"><input type="hidden" name="id" value="71"></form><form method="post" action="/mod/quiz/view.php"><input type="hidden" name="id" value="19"></form></body>')}),bundle=await build(s);
  assert.deepEqual(bundle.assignment_ref,s.assignment);assert.ok(bundle.evidence_refs.every(e=>e.module_instance_id===null));
});
test('RW-G3 unexpected criterion row cannot be silently omitted from ranges table',async t=>{
  const s=await rangesSetup(t,{mutate:html=>html.replace('<tr class="criterion" id="rubricranges-criteria-4">','<tr class="unrecognized" id="rubricranges-criteria-4">').replace('Made-up presentation','')}),bundle=await build(s);
  assert.equal(bundle.components.find(c=>c.name==='rubric').status,'parse_failed');assert.equal(bundle.coverage.complete_within_scope,false);
});

for(const graded of [false,true])test(`RW-G3b nested rubric survives personal cleanup; graded=${graded}`,async t=>{
  const s=await rangesSetup(t,{graded}),bundle=await build(s),rubric=bundle.components.find(c=>c.name==='rubric');
  assert.equal(rubric.status,'fetched');assert.equal(bundle.rubric.criteria.length,5);
  assert.equal(bundle.rubric.criteria[0].levels.length,4);
  assert.equal((await s.readStagedEvidence(rubric.evidence_refs[0])).toString(),rubric.data.html);
  assert.ok(!JSON.stringify(bundle).includes('PRIVATE_SYNTHETIC_'));
  assert.ok(!/selected|aria-selected|data-selected/.test(rubric.data.html));
  if(!graded)assert.match(rubric.data.html,/Entirely fictional grading criteria/);
});
test('RW-G3b graded standard rubric strips selection and comments but keeps teacher scores',async t=>{
  const s=await setup(t),data=s.content.get(JSON.stringify(s.assignment));
  delete data.rubric_html;data.html+=`<div class="submissionstatustable">${s.rubric.replace('class="level"','class="level checked"').replace('Sound analysis','Sound analysis<span class="awardedscore">PRIVATE_SYNTHETIC_SCORE</span><textarea>PRIVATE_SYNTHETIC_COMMENT</textarea>')}</div>`;
  const bundle=await build(s);
  assert.equal(bundle.rubric.kind,'rubric');assert.deepEqual(bundle.rubric.criteria[0].levels.map(l=>l.points),[0,1,2,3]);
  assert.ok(!JSON.stringify(bundle).includes('PRIVATE_SYNTHETIC_'));
  assert.ok(!bundle.components.find(c=>c.name==='rubric').data.html.includes('checked'));
  assert.match(bundle.rubric.criteria[1].levels[3].description,/Keep the final remark/);
});
test('RW-G3b graded personal rubric is opt-in and exported separately',async t=>{
  const s=await rangesSetup(t,{graded:true}),bundle=await s.buildAssignmentBundle(s.transport,s.catalog,s.assignment,{includePersonal:true,staging:s.staging});
  const personal=bundle.components.find(c=>c.name==='personal:rubric');
  assert.equal(personal.status,'fetched');assert.match(personal.data.html,/PRIVATE_SYNTHETIC_COMMENT/);assert.match(personal.data.html,/selected/);
  const out=join(s.root,'graded-export'),manifest=await s.writeBundlePackage(bundle,out);
  assert.ok(!(await readFile(join(out,'derived/bundle.json'),'utf8')).includes('PRIVATE_SYNTHETIC_'));
  assert.ok(!JSON.stringify(bundle.rubric).includes('PRIVATE_SYNTHETIC_'));
  const file=manifest.files.find(f=>f.evidence_ref?.blob_ref===personal.evidence_refs[0].blob_ref);
  assert.ok(file.path.startsWith('personal/'));assert.match(await readFile(join(out,file.path),'utf8'),/PRIVATE_SYNTHETIC_COMMENT/);
});
test('RW-G3b POST id equal to cmid remains informational unresolved identity',async t=>{
  const s=await rangesSetup(t,{instance:false,mutate:html=>html.replace('</body>','<form method="post" action="/mod/assign/view.php"><input type="hidden" name="id" value="71"></form></body>')}),bundle=await build(s);
  assert.deepEqual(bundle.assignment_ref,s.assignment);assert.ok(bundle.evidence_refs.every(e=>e.module_instance_id===null));
  assert.ok(!bundle.missing_items.some(g=>g.name==='module_instance_id_unresolved'));
  assert.equal(bundle.components.find(c=>c.name==='module_instance_id_unresolved').data.informational,true);
});
