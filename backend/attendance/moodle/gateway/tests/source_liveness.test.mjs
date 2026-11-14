import test from 'node:test';
import assert from 'node:assert/strict';
import {upsertAsset,captureAttendanceTargets} from '../../attendance_capture.mjs';
import {runAttendanceWatchLoop,watchConfig} from '../../attendance_watch.mjs';
import {readObject} from '../content.mjs';
import {handleWireRequest} from '../wire_cli.mjs';
import {synthetic,privateDir,ref,base} from './fixtures/cli/synthetic.mjs';
import {fakeTransport,ref as contentRef,baseUrl,fixture} from './fake_transport.mjs';
import {reply} from './changes_fakes.mjs';
const req=(operation,params)=>({protocol_version:'moodle-gateway/v1',request_id:'audit-fixture',operation,params});
test('AP7-F02 conflict A must supersede B and queue A',async()=>{
 const calls=[];
 const client={query:async(sql,params)=>{calls.push({sql,params});return {rows:[{id:1,inserted:false,fetch_status:'fetched',extraction_status:'pending'}]};}};
 await upsertAsset(client,{postId:1,period:'synthetic',courseCode:'TEST',kind:'moodle_text',url:'fixture',locator:'body',sha:'A',bytes:Buffer.from('A'),fetchStatus:'fetched'});
 assert.ok(calls.some(c=>c.sql.includes("SET extraction_status='superseded'")));
 assert.match(calls.find(c=>c.sql.includes('INSERT INTO')).sql,/superseded/);
});
test('AP7-F04 browser failure preserves last successful timestamp',async()=>{
 const abort=new AbortController(),health=[];
 const target={courseCode:'TEST',period:'S2 2026',forumUrl:'https://fixture.test/mod/forum/view.php?id=1'};
 const page={isClosed:()=>false,goto:async()=>{throw Error('fixture timeout');}};
 await runAttendanceWatchLoop({context:{},pool:{},page,getCourses:async()=>[{url:'fixture'}],signal:abort.signal,healthSink:r=>health.push(r),config:watchConfig({}),deps:{ensureSession:async()=>true,discover:async()=>[target],capture:captureAttendanceTargets,sleep:async()=>abort.abort()}});
 assert.equal(health[0].status,'partial');assert.equal(health[0].last_success,null);
});
test('AP8-F2 post cross-discussion link never acquires original forum identity',async()=>{
 const url=`${baseUrl}mod/forum/discuss.php?d=51`,foreign=`${baseUrl}mod/forum/discuss.php?d=999`;
 const html=fixture('content','discussion').replace('Updated requirements.',`Updated requirements.<a href="${foreign}">foreign</a>`);
 const t=fakeTransport({'forum:920':{url,html},[foreign]:{url:foreign,html:fixture('content','discussion')}});
 const r=await readObject(t,contentRef('forum',920));
 assert.equal(t.calls.length,1);assert.equal(r.data.documents.length,1);
});
test('AP8-F3 final catalog replay clears transient remaining gaps',async()=>{
 const s=synthetic({policy:{max_pages:1}});
 const r=await handleWireRequest(req('catalog',{query:'A2',scope:null,freshness:'current'}),s.host);
 assert.equal(r.outcome,'ok');assert.deepEqual(r.coverage_gaps,[]);
});
test('AP8-F4 wire checks enumerated assets and proposes full checkpoint',async t=>{
 const s=synthetic(),exportDir=await privateDir(t),ajax=s.transport.ajax,read=s.transport.read;
 s.transport.ajax=async calls=>calls[0].methodname==='core_course_get_updates_since'?calls.map(()=>reply({instances:[]})):ajax(calls);
 s.transport.read=async(route,args)=>route==='object'?reply({html:'<main id="region-main"><div class="foldertree"><a href="../../pluginfile.php/8/brief.pdf">brief.pdf</a></div></main>',url:`${base}mod/folder/view.php?id=71`,blob_ref:'fixture:folder',fetched_at:'2026-11-11T00:00:00Z'}):read(route,args);
 s.transport.ajax= ((orig)=>async calls=>{const values=await orig(calls);for(const v of values)for(const cm of v.data?.cm??[])cm.modname='folder';return values;})(s.transport.ajax);
 const r=await handleWireRequest(req('changes',{scope:null,freshness:'force'}),{...s.host,exportDir});
 assert.equal(r.outcome,'ok');assert.ok(s.calls.some(c=>c.route==='asset'));assert.ok(r.data.originals.length);
 const previous=structuredClone(r.data.proposed_checkpoint),readWithFiles=s.transport.read;
 s.transport.read=async(route,args)=>route==='asset'?{outcome:'denied',data:null}:readWithFiles(route,args);
 const failed=await handleWireRequest(req('changes',{scope:null,freshness:'force',checkpoint:previous}),{...s.host,exportDir});
 assert.equal(failed.outcome,'partial');
 const fileKey=Object.keys(previous).find(key=>JSON.parse(key)[3]==='file');
 assert.deepEqual(failed.data.proposed_checkpoint[fileKey],previous[fileKey]);
});
