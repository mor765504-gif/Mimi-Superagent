import test from 'node:test';
import assert from 'node:assert/strict';
import {privateDir,ref,base} from './fixtures/cli/synthetic.mjs';
import {reply} from './changes_fakes.mjs';
const {createSyncBridge,contentTransport}=await import('../sync_bridge.mjs');
const object={course_id:41,module_type:'forum',module_instance_id:900,cmid:71,url:`${base}mod/forum/view.php?id=71`,object_ref:ref('course_module',71),name:'Attendance'};
const scope={site_ref:object.object_ref.site_ref,account_ref:object.object_ref.account_ref,url:`${base}my/courses.php`};
const png=Buffer.from('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63606060000000040001f61738550000000049454e44ae426082','hex');
const html=`<main id="region-main"><article class="forumpost" id="p101"><h3>Week 9 attendance</h3><div class="posting">Attendance code ABCDE<img src="${base}pluginfile.php/8/code.png" width="800" height="600"></div></article></main>`;
function transport(discussionId=51){return {policy:{},resolveHost:async()=>['93.184.216.34'],ajax:async calls=>calls.map(c=>{assert.equal(c.methodname,'mod_forum_get_forum_discussions');assert.equal(c.args.forumid,900);return reply({discussions:[{discussion:discussionId,name:'Week 9 attendance'}]});}),read:async(route,args)=>{
 if(route==='discussion'){assert.equal(args.d,discussionId);return reply({html});}
 assert.equal(route,'asset');return {outcome:'ok',data:{status:200,headers:{'content-type':'image/png','content-length':String(png.length)},body:png}};
}};}
test('AP8-F1 HTTP collector bridge persists snapshot and image with existing writer',async t=>{
 const root=await privateDir(t),queries=[],client={release(){},async query(sql,params){queries.push({sql,params});return {rows:sql.includes('INSERT INTO attendance_posts')?[{id:101}]:sql.includes('INSERT INTO attendance_assets')?[{id:queries.length,inserted:true,fetch_status:'fetched',extraction_status:'pending'}]:[]};}};
 const bridge=createSyncBridge({env:{MOODLE_TRANSPORT:'http',MOODLE_GATEWAY_EXPORT_DIR:root},scope,getTransport:async()=>transport(),catalog:async()=>reply({courses:[{course_id:41,name:'MGM3782 S2 2026',url:`${base}course/view.php?id=41`}],objects:[object],cursor:null}),saveSnapshot:async()=>({courses:1}),attendancePool:{connect:async()=>client},watchEnabled:false});
 const result=await bridge.scrape();
 assert.equal(result.attendance.outcome,'ok');assert.equal(result.attendance.posts,1);assert.equal(result.attendance.images,1);assert.equal(result.attendance.errors.length,0);
 assert.ok(queries.some(q=>q.sql.includes('INSERT INTO attendance_assets')&&q.params[3]==='moodle_image'&&q.params[9].equals(png)));
});
test('AP8-F2 same-site foreign discussion is refused before fetching or persistence',async()=>{
 let reads=0,writes=0;const t=transport();t.read=async()=>{reads++;throw Error('foreign fetch');};
 const port=contentTransport(t,scope,[object],{persistSnapshot:async()=>{writes++;return 'fixture';}});
 const r=await port.read('object',{object_ref:object.object_ref,url:`${base}mod/forum/discuss.php?d=999`});
 assert.equal(r.outcome,'denied');assert.equal(reads,0);assert.equal(writes,0);
});

test('HTTP asset failure remains partial and retains unreadable evidence',async t=>{
 const root=await privateDir(t),client={release(){},async query(sql){return {rows:sql.includes('INSERT INTO attendance_posts')?[{id:101}]:sql.includes('INSERT INTO attendance_assets')?[{id:1,inserted:true,fetch_status:'unreadable',extraction_status:'resource_unreadable'}]:[]};}};
 const port=transport(52),read=port.read;
 port.read=async(route,args)=>route==='asset'?{outcome:'denied',data:null}:read(route,args);
 const bridge=createSyncBridge({env:{MOODLE_TRANSPORT:'http',MOODLE_GATEWAY_EXPORT_DIR:root},scope,getTransport:async()=>port,catalog:async()=>reply({courses:[{course_id:41,name:'MGM3782 S2 2026',url:`${base}course/view.php?id=41`}],objects:[object],cursor:null}),saveSnapshot:async()=>({courses:1}),attendancePool:{connect:async()=>client},watchEnabled:false});
 const result=await bridge.scrape();
 assert.equal(result.attendance.outcome,'partial');assert.equal(result.attendance.unreadable,1);assert.equal(result.attendance.images,0);
});

test('AP8-F1 shadow binds original storage and asset ports through its isolated writer',async t=>{
 const root=await privateDir(t),writes=[];
 const bridge=createSyncBridge({env:{MOODLE_TRANSPORT:'shadow',MOODLE_GATEWAY_EXPORT_DIR:`${root}/staging`,ASSISTHUB_SPOOL_DIR:`${root}/production`,MOODLE_SHADOW_SPOOL_DIR:`${root}/shadow`},scope,getTransport:async()=>transport(53),catalog:async()=>reply({courses:[{course_id:41,name:'MGM3782 S2 2026',url:`${base}course/view.php?id=41`}],objects:[object],cursor:null}),browserScrape:async()=>({courses:1}),shadowAppend:async(dir,entries)=>{assert.equal(dir,`${root}/shadow`);writes.push(...entries);},log:()=>{}});
 await bridge.scrape();
 const captured=writes.find(entry=>entry.payload.content.assets);
 assert.ok(captured);assert.deepEqual(captured.payload.content.object_ref,object.object_ref);
 assert.equal(captured.payload.content.assets.find(a=>a.kind==='moodle_image').bytes,png.toString('base64'));
});
