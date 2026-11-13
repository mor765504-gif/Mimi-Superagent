import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createSyncBridge, transportMode, compareShadow, httpSnapshot, discoverHttpTargets, captureHttpTargets, attendanceRecords } from '../sync_bridge.mjs';
import { moodleAssignmentEnvelopeArgs } from '../../lean_mapping.mjs';
import { watchConfig, runAttendanceWatchLoop } from '../../attendance_watch.mjs';
import { upsertAsset, discoverAttendanceTargets, captureAttendanceTargets } from '../../attendance_capture.mjs';
import { scope, ref, reply, transport, START, pgClient } from './changes_fakes.mjs';
const course={course_id:41,name:'MGW3681 MUM S2 2026',url:'https://moodle.example.test/course/view.php?id=41'};
const objects=Array.from({length:5},(_,i)=>({course_id:41,module_type:'forum',name:'Announcements',url:`https://moodle.example.test/mod/forum/view.php?id=${i+1}`,object_ref:ref('course_module',i+1),cmid:i+1}));
const catalog=async()=>reply({courses:[course],objects,cursor:null});
test('default/invalid browser does not construct transport; invalid logs',async()=>{
  const logs=[];assert.equal(transportMode({},()=>{}),'browser');assert.equal(transportMode({MOODLE_TRANSPORT:'bad'},x=>logs.push(x)),'browser');assert.equal(logs.length,1);
  const b=createSyncBridge({env:{},createTransport:()=>{throw Error('must not construct');},browserScrape:async()=>({assignments:0})});assert.deepEqual(await b.scrape(),{assignments:0});
});
test('shadow rejects missing/equal/normalized duplicate spool directories',()=>{
  for(const path of [undefined,'/production','/production/../production']) assert.equal(createSyncBridge({env:{MOODLE_TRANSPORT:'shadow',ASSISTHUB_SPOOL_DIR:'/production',MOODLE_SHADOW_SPOOL_DIR:path},log:()=>{}}).mode,'browser');
});
test('shadow writes only independent spool; browser writes production exactly once',async()=>{
  const calls=[];const b=createSyncBridge({env:{MOODLE_TRANSPORT:'shadow',ASSISTHUB_SPOOL_DIR:'/production',MOODLE_SHADOW_SPOOL_DIR:'/shadow'},getTransport:async()=>transport(),catalog,browserScrape:async()=>{calls.push('browser');return {courses:1,assignments:0};},saveSnapshot:async()=>{throw Error('HTTP PG forbidden');},assignmentSpooler:{append:async()=>{throw Error('production spool forbidden');}},shadowAppend:async(dir,entries)=>{calls.push(dir);assert.ok(entries.length>0);},log:()=>{}});
  await b.scrape();assert.deepEqual(calls,['browser','/shadow']);
});
test('legacy cmid identity and assignment envelope remain byte-identical',async()=>{
  const legacy={externalId:'73',courseExternalId:'41',title:'A2',url:'https://moodle.example.test/mod/assign/view.php?id=73',dueAt:null,dueText:null,submissionStatus:null};
  const t={read:async()=>reply({html:'<main><h2>A2</h2></main>'})};
  const r=await httpSnapshot(t,scope,{catalog:async()=>reply({courses:[course],objects:[{object_ref:ref('course_module',73),course_id:41,cmid:73,module_instance_id:999,module_type:'assign',name:'A2',url:legacy.url}]})});
  assert.equal(r.data.assignments[0].externalId,'73');assert.equal(JSON.stringify(moodleAssignmentEnvelopeArgs(r.data.assignments[0],'2026-10-03T03:00:00Z')),JSON.stringify(moodleAssignmentEnvelopeArgs(legacy,'2026-10-03T03:00:00Z')));
});
test('HTTP all five forums; rollback browser still chooses three',async()=>{
  const out=await discoverHttpTargets(transport(),scope,{catalog});assert.equal(out.length,5);
  const page={goto:async()=>{},waitForLoadState:async()=>{},locator:()=>({evaluateAll:async()=>objects.map(o=>({href:o.url,text:o.name}))})};
  assert.equal((await discoverAttendanceTargets(page,[{...course,externalId:'41'}])).length,3);
});
test('observed asset always supersedes competing versions through the shared writer',async()=>{
  const c=pgClient(),asset={postId:70,period:'S2 2026',courseCode:'MGW3681',kind:'moodle_image',url:'https://files.example.test/a.png',locator:'image',bytes:Buffer.from('a'),mime:'image/png',sha:'aaa',fetchStatus:'fetched'};
  assert.equal((await upsertAsset(c,asset)).isNew,true);assert.equal((await upsertAsset(c,asset)).isNew,false);await upsertAsset(c,{...asset,sha:'bbb'});
  assert.equal(c.calls.filter(x=>x.sql.includes("extraction_status='superseded'")).length,3);assert.deepEqual(c.calls.filter(x=>x.sql.includes("extraction_status='superseded'")).at(-1).params,[70,'image',2]);
});
test('HTTP records match browser body/image/document hash and locator semantics',async()=>{
  const post={postId:'101',title:'Week 9 attendance codes',text:'Week 9 attendance',html:'<p>Week 9 attendance</p>',author:'Teacher',postedAt:null,images:[],links:[],tables:[],attachments:[]};
  const records=await attendanceRecords(transport(),{courseCode:'MGW3681',period:'S2 2026',courseId:'41'},{id:'7',href:'https://moodle.example.test/mod/forum/discuss.php?d=7',title:post.title},post,{});
  assert.equal(records.assets[0].locator,'body');assert.deepEqual(JSON.parse(records.assets[0].bytes),{text:post.text,tables:[]});assert.equal(records.post.weekHint,9);
});
test('HTTP watcher defaults, calendar revision cache reset, unknown and historical reads',async()=>{
  assert.equal(watchConfig({}).intervalMs,90000);assert.equal(watchConfig({}).previousMs,900000);
  const fixture=JSON.parse(await readFile(new URL('../../fixtures/calendar/s2_2026_synthetic.json',import.meta.url),'utf8'));
  const abort=new AbortController();let pass=0;const captured=[];
  await runAttendanceWatchLoop({context:{},pool:{query:async()=>pass<1?fixture.query_result:{rows:[]}},page:{isClosed:()=>false},getCourses:async()=>[{...course,externalId:'41'}],signal:abort.signal,deps:{now:()=>START+pass*90000,ensureSession:async()=>true,discover:async()=>[],capture:async(_c,_p,_t,o)=>{captured.push(o.lastCaptured.size);assert.equal(o.shouldCapture({weekHint:9,currentWeek:9,lastCapturedAt:START-90000,now:START}),true);assert.equal(o.shouldCapture({weekHint:8,currentWeek:9,lastCapturedAt:START-90000,now:START}),false);if(pass===1)assert.equal(o.shouldCapture({weekHint:1,currentWeek:null,lastCapturedAt:START-90000,now:START}),true);o.lastCaptured.set('old',START);return {};},sleep:async()=>{if(++pass===2)abort.abort();}}});assert.deepEqual(captured,[0,0]);
  let reads=0;const targets=[{...objects[0],courseCode:'MGW3681',period:'S2 2026',courseId:'41',object_ref:ref('forum',1)}];
  await captureHttpTargets(transport(),{},targets,{explicitHistory:true,currentWeek:9,lastCaptured:new Map([['1',START]]),readObject:async()=>{reads++;return reply({posts:[],links:[],documents:[]});},shouldCapture:()=>false});assert.equal(reads,1);
});
test('comparison reports only IDs and content hashes; time does not differ',()=>{
  const a={assignments:[{externalId:'73',title:'A2',fetched_at:'old'},{externalId:'74',title:'A3'}]},b={assignments:[{externalId:'73',title:'Changed',fetched_at:'new'},{externalId:'75',title:'A4'}]};const r=compareShadow(a,b);assert.equal(r.only_legacy.length,1);assert.equal(r.only_http.length,1);assert.equal(r.hash_diff.length,1);assert.ok(!JSON.stringify(r).includes('Changed'));
});

test('HTTP discussion cadence selects before reading bodies, with full paginated discovery',async()=>{
  const { listHttpDiscussions }=await import('../sync_bridge.mjs');
  const calls=[];
  const t={policy:{max_pages:5},ajax:async batch=>batch.map(call=>{calls.push(call);return reply({discussions:call.args.page===0?[{discussion:11,name:'Week 9 attendance'},{discussion:12,name:'Week 8 attendance'}]:[]});})};
  const target={courseCode:'MGW3681',period:'S2 2026',courseId:'41',forumUrl:objects[0].url,object_ref:ref('course_module',1),module_instance_id:900};
  const bodyReads=[];
  await captureHttpTargets(t,{},[target],{now:START,currentWeek:9,lastCaptured:new Map([['11',START-90001],['12',START-90001]]),listDiscussions:listHttpDiscussions,readObject:async(_t,_r,discussion)=>{bodyReads.push(discussion.id);return reply({posts:[],documents:[]});}});
  assert.deepEqual(bodyReads,['11']);assert.equal(calls[0].args.forumid,900);
  assert.equal((await listHttpDiscussions(t,target)).data.discussions[0].href,'https://moodle.example.test/mod/forum/discuss.php?d=11');
  const limited=await listHttpDiscussions({...t,policy:{max_pages:1}},target,{perpage:2});
  assert.equal(limited.outcome,'partial');assert.equal(limited.data.cursor.page,1);assert.ok(limited.coverage_gaps.some(g=>g.status==='budget_exceeded'));
});

test('same synthetic post produces identical HTTP and browser SQL asset records',async()=>{
  const fixture=JSON.parse(await readFile(new URL('./fixtures/changes/post.json',import.meta.url),'utf8'));
  const browserClient=pgClient(),httpClient=pgClient(),post=fixture.post;
  const discussion={href:fixture.discussion_url,text:post.title};let current='';
  const page={goto:async href=>{current=href;},waitForLoadState:async()=>{},waitForFunction:async()=>{},evaluate:async()=>[structuredClone(post)],locator:()=>({evaluateAll:async()=>[discussion]}),context:()=>({request:{get:async()=>({ok:()=>true,headers:()=>({'content-type':'image/png'}),body:async()=>Buffer.from('synthetic pixels')})}})};
  const target={courseCode:'MGW3681',period:'S2 2026',courseId:'41',forumUrl:objects[0].url,object_ref:ref('course_module',1)};
  const browser=await captureAttendanceTargets(null,{connect:async()=>browserClient},[target],{page,currentWeek:9,now:START,lastCaptured:new Map(),shouldCapture:()=>true});
  const http=await captureAttendanceTargets(null,{connect:async()=>httpClient},[target],{transport:transport(),httpCapture:captureHttpTargets,readObject:async()=>reply({posts:[structuredClone(post)],documents:[{url:fixture.discussion_url,html:'p101'}]}),currentWeek:9,now:START,lastCaptured:new Map(),shouldCapture:()=>true,fetchAsset:async()=>({status:'fetched',bytes:Buffer.from('synthetic pixels'),mime:'image/png'})});
  assert.equal(browser.posts,1);assert.equal(http.posts,1);
  assert.deepEqual(httpClient.calls.filter(x=>x.sql.includes('INSERT INTO attendance_assets')).map(x=>x.params),browserClient.calls.filter(x=>x.sql.includes('INSERT INTO attendance_assets')).map(x=>x.params));
  assert.deepEqual(httpClient.calls.filter(x=>x.sql.includes('INSERT INTO attendance_posts')).map(x=>x.params),browserClient.calls.filter(x=>x.sql.includes('INSERT INTO attendance_posts')).map(x=>x.params));
});

test('shadow masks injected production writer and rejects symlink alias before append',async()=>{
  const {mkdtemp,mkdir,symlink,rm}=await import('node:fs/promises');
  const root=await mkdtemp('/tmp/g5-shadow-');try {
    await mkdir(`${root}/production`);await symlink(`${root}/production`,`${root}/shadow`);
    let writes=0;const logs=[];
    const b=createSyncBridge({env:{MOODLE_TRANSPORT:'shadow',ASSISTHUB_SPOOL_DIR:`${root}/production`,MOODLE_SHADOW_SPOOL_DIR:`${root}/shadow`},scope,getTransport:async()=>transport(),catalog,browserScrape:async()=>({courses:1}),shadowAppend:async()=>writes++,log:x=>logs.push(x)});
    await b.scrape();assert.equal(writes,0);assert.ok(logs.includes('moodle_shadow_failed'));
  }finally{await rm(root,{recursive:true,force:true});}
});

test('object envelopes share G4 namespace and consume capability/v1 MaterialRef mapping',async()=>{
  const { spawnSync }=await import('node:child_process');
  const { moodleChangeEnvelopeArgs }=await import('../../lean_mapping.mjs');
  const source_ref=ref('course_module',73);
  const change={object_ref:source_ref,sha256:'a'.repeat(64),content:{text:'synthetic'}};
  const args=moodleChangeEnvelopeArgs(change,'2026-10-03T03:00:00Z');
  const code='import json,sys\nfrom assisthub_core.tools.moodle_gateway import _identity\nfrom adapters.capability_contracts import moodle_evidence_ref_to_material_ref,PROTOCOL_VERSION\nx=json.load(sys.stdin)\nm=moodle_evidence_ref_to_material_ref(x["proof"])\nprint(json.dumps({"identity":_identity("moodle_object",dict(m.source_ref)),"protocol":PROTOCOL_VERSION}))';
  const proof={source_ref,revision:null,sha256:change.sha256,mime:'text/plain',original_name:'synthetic.txt',blob_ref:'fixture:synthetic',fetched_at:'2026-10-03T03:00:00Z',locators:[],kind:'original',cmid:73,module_instance_id:null,url:'https://moodle.example.test/mod/assign/view.php?id=73',parser_version:null};
  const r=spawnSync(process.env.ATTENDANCE_TEST_PYTHON ?? '/Users/run176504/.hermes/hermes-agent/venv/bin/python',['-c',code],{encoding:'utf8',input:JSON.stringify({proof}),env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'core:.'}});
  assert.equal(r.status,0,r.stderr);const expected=JSON.parse(r.stdout);assert.equal(expected.protocol,'capability/v1');assert.equal(args.sourceEventId,expected.identity);
  assert.equal(args.payload.observed_at,args.observedAt);assert.ok(args.payload.attempt_id);assert.equal(args.payload.snapshot_hash,`sha256:${change.sha256}`);
});

test('HTTP writes existing snapshot/spool once; failed partial snapshot writes nothing',async()=>{
  for(const partial of [false,true]) {
    const calls=[];const b=createSyncBridge({env:{MOODLE_TRANSPORT:'http'},scope,getTransport:async()=>transport(),catalog:async()=>reply({courses:[course],objects:[]},partial?'partial':'ok',partial?[{name:'page:2',status:'not_checked'}]:[]),browserScrape:()=>{throw Error('no browser scrape');},saveSnapshot:async()=>{calls.push('pg');return {courses:1,assignments:0};},assignmentSpooler:{enabled:true,append:async()=>{calls.push('spool');return 0;}}});
    if(partial) {await assert.rejects(()=>b.scrape(),/partial/);assert.deepEqual(calls,[]);}else{assert.equal((await b.scrape()).courses,1);assert.deepEqual(calls,['pg','spool']);}
  }
});

test('content route binding exercises G1-shaped named reads through real G2 forum parser',async()=>{
  const {contentTransport}=await import('../sync_bridge.mjs');
  const {readObject}=await import('../content.mjs');
  const calls=[],blobs=[];
  const object={...objects[0],module_instance_id:900};
  const t={read:async(route,args)=>{calls.push({route,args});return reply({html:'<main id="region-main"><article class="forumpost" id="p101"><h3>Week 9 attendance</h3><div class="posting"><p>Week 9 attendance</p></div></article></main>'});}};
  const bound=contentTransport(t,scope,[object],{persistSnapshot:async html=>{blobs.push(html);return 'fixture:private-snapshot';},now:()=>START});
  // scope uses /learning/: preserve the configured site prefix.
  const prefixed={...object,url:'https://moodle.example.test/learning/mod/forum/view.php?id=1'};
  const adapter=contentTransport(t,scope,[prefixed],{persistSnapshot:async()=> 'fixture:private-snapshot',now:()=>START});
  const r=await readObject(adapter,object.object_ref);assert.equal(r.outcome,'ok');assert.equal(r.data.posts[0].post_id,'p101');assert.equal(calls[0].route,'forum');assert.equal(calls[0].args.id,1);
  assert.equal((await bound.read('object',{object_ref:object.object_ref,url:'https://external.example.test/mod/forum/view.php?id=1'})).outcome,'denied');
});

test('HTTP assignment title ignores course h1 and preserves legacy canonical cmid URL',async()=>{
  const url='https://moodle.example.test/mod/assign/view.php?id=73&action=view';
  const r=await httpSnapshot({read:async()=>reply({html:'<body><h1>MGW3681 Course</h1><div class="activity-header"><h2>A2 Real Activity</h2></div></body>'})},scope,{catalog:async()=>reply({courses:[course],objects:[{course_id:41,cmid:73,module_type:'assign',module_instance_id:999,name:'A2 Link',object_ref:ref('course_module',73),url}]})});
  assert.equal(r.data.assignments[0].title,'A2 Real Activity');assert.equal(r.data.assignments[0].url,'https://moodle.example.test/mod/assign/view.php?id=73');
});

test('HTTP capture resolves GC calendar and revision without browser navigation',async()=>{
  const fixture=JSON.parse(await readFile(new URL('../../fixtures/calendar/s2_2026_synthetic.json',import.meta.url),'utf8'));
  let queries=0;
  const stats=await captureAttendanceTargets(null,{query:async()=>{queries++;return fixture.query_result;}},[],{transport:transport(),httpCapture:async(_t,_pool,_targets,options)=>({currentWeek:options.currentWeek,calendarRevision:options.calendarRevision}),now:START});
  assert.equal(queries,1);assert.equal(stats.currentWeek,9);assert.equal(stats.calendarRevision,fixture.loaded_revision);
});
