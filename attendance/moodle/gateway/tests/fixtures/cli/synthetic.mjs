import assert from 'node:assert/strict';
import { mkdtemp, rm, realpath, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { GatewayResult, PROTOCOL_VERSION } from '../../../contracts.mjs';
import { state } from '../transport/helpers.mjs';

export const base = 'https://moodle.example.test/learning/';
export const scope = {site_ref:'synthetic-site',account_ref:'synthetic-account'};
export const ref = (kind='assignment',object_id=101,course_id=41) => ({...scope,course_id,kind,object_id});
export const pdf = Buffer.from('%PDF-1.4\n% Synthetic CLI original\n%%EOF\n');
export const hash = bytes => createHash('sha256').update(bytes).digest('hex');
export async function privateDir(t) {
  const root = await realpath(await mkdtemp(join(tmpdir(),'g1b-synthetic-')));
  t.after(()=>rm(root,{recursive:true,force:true}));
  return root;
}
export async function privateFixture(t) {
  const dir=await privateDir(t),ref=join(dir,'auth.json');
  await writeFile(ref,JSON.stringify(state()),{mode:0o600});
  return {dir,ref};
}
// All responses are synthetic. Unexpected requests fail the test immediately.
export function synthetic({lti=false,twoAssign=false,ambiguous=false,blocked=false,policy={},incomplete=false,noInstance=false,rawAssignmentHtml=null,related=null,relatedBlocked=false,unlistedModule=false,orphanModule=false,enumerationFailure=null}={}) {
  const calls=[];
  const assignment=ref(),url=`${base}mod/assign/view.php?id=71`;
  const course={id:41,shortname:'MGM3782',fullname:'Synthetic course',viewurl:`${base}course/view.php?id=41`};
  const cm={id:71,instance:101,sectionid:8,modname:'assign',name:'A2 Part A',url};
  const modules=[cm,...(lti||twoAssign?[{id:72,instance:102,sectionid:8,modname:twoAssign?'assign':'lti',name:'A2 Part B',url:`${base}mod/${twoAssign?'assign':'lti'}/view.php?id=72`}]:[])];
  if(related!==null)modules.push(...[74,75].map(id=>({id,instance:200+id,sectionid:8,modname:'forum',name:id===74?'A2 announcement':'A2 similar notice',url:`${base}mod/forum/view.php?id=${id}`})));
  const object={html:'<main><p>Verbatim synthetic assignment requirements.</p></main>',url,cmid:71,module_instance_id:101,fetched_at:'2026-10-03T00:00:00Z',introattachments:[{source_ref:assignment,original_name:'synthetic-brief.pdf',url:`${base}pluginfile.php/8/brief.pdf`,cmid:71,module_instance_id:101}],checked:{dates:true,introattachments:true,rubric:true,related:true,personal:true},personal:{feedback:{html:'<p>Synthetic private feedback</p>'}}};
  const envelope = (data,outcome='ok') => GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:'fake-port',outcome,data:outcome==='ok'?data:null,coverage_gaps:[],evidence:[],error:outcome==='ok'?null:{code:'synthetic_failure',message:'Synthetic failure'}});
  const transport={policy,calls,async resolveHost(){return ['93.184.216.34'];},async ajax(batch){
    return batch.map(({methodname,args})=>{
      calls.push({methodname,args});
      if(methodname==='core_course_get_enrolled_courses_by_timeline_classification'&&args.offset===1)return envelope(null,'denied');
      if(methodname==='core_course_get_enrolled_courses_by_timeline_classification')return envelope({courses:[course,...(ambiguous||enumerationFailure?.startsWith('state')?[{...course,id:42,viewurl:`${base}course/view.php?id=42`}]:[])],nextoffset:enumerationFailure==='timeline'?1:-1});
      assert.equal(methodname,'core_courseformat_get_state');
      if(incomplete||args.courseid===42&&enumerationFailure==='state')return envelope(null,'denied');
      if(args.courseid===42&&enumerationFailure==='state_parse')return envelope({section:[],cm:'malformed synthetic state'});
      const offset=args.courseid===42?10:0;
      return envelope({section:[{id:8,sectionnumber:1,cmlist:[...modules.map(m=>m.id+offset),...(unlistedModule?[999]:[])]}],cm:[...modules,...(orphanModule?[{id:73,instance:203,sectionid:999,modname:'page',name:'Synthetic orphan page',url:`${base}mod/page/view.php?id=73`}]:[])].map(m=>({...m,id:m.id+offset,instance:noInstance?null:m.instance+offset}))});
    });
  },async read(route,args){
    calls.push({route,args});
    if(route==='asset')return {outcome:'ok',data:{status:blocked?403:200,headers:{'content-type':'application/pdf','content-length':String(pdf.length)},body:pdf}};
    assert.equal(route,'object');
    if(args.object_ref.kind==='assignment'||args.object_ref.kind==='course_module'&&[71,...(twoAssign?[72]:[])].includes(args.object_ref.object_id)) {
      assert.ok([101,71,...(twoAssign?[102,72]:[])].includes(args.object_ref.object_id));
      const data=structuredClone(object);if(!args.includePersonal)delete data.personal;
      if([102,72].includes(args.object_ref.object_id)){data.url=`${base}mod/assign/view.php?id=72`;data.cmid=72;data.module_instance_id=102;data.introattachments=data.introattachments.map(a=>({...a,source_ref:ref('assignment',102),cmid:72,module_instance_id:102}));}
      if(rawAssignmentHtml!==null)return envelope({html:rawAssignmentHtml,url:data.url,cmid:data.cmid,module_instance_id:null,fetched_at:data.fetched_at});
      if(noInstance){data.html=`<div data-assignmentid="${data.module_instance_id}">${data.html}</div>`;data.module_instance_id=null;}
      return envelope(data);
    }
    if([74,75].includes(args.object_ref.object_id)) {
      if(relatedBlocked&&args.object_ref.object_id===74)return envelope(null,'denied');
      const html=args.object_ref.object_id===74&&related==='alias'?'<div id="region-main"><div class="forumpost"><div class="posting">For A2, use the explicitly referenced synthetic instructions.</div></div></div>':args.object_ref.object_id===74&&related==='reference'?'<div id="region-main"><div class="forumpost"><div class="posting">For A2 Part A, use these explicitly referenced synthetic instructions.</div></div></div>':args.object_ref.object_id===74&&related?`<div id="region-main"><div class="forumpost"><div class="posting"><p>Linked synthetic announcement: <a href="${url}">A2</a> updated instructions.</p></div></div></div>`:'<div id="region-main"><div class="forumpost"><div class="posting">UNRELATED_SYNTHETIC_NOTICE A2 similar title, no activity reference.</div></div></div>';
      return envelope({html,url:`${base}mod/forum/view.php?id=${args.object_ref.object_id}`,fetched_at:object.fetched_at,checked:{assets:true}});
    }
    assert.equal(args.object_ref.object_id,73);
    const html='<div id="region-main"><div class="mod_page"><p>Synthetic readable page</p></div></div>';
    return envelope({html,url:`${base}mod/page/view.php?id=73`,blob_ref:`fixture:sha256:${hash(html)}`,fetched_at:'2026-10-03T00:00:00Z'});
  }};
  return {transport,host:{transport,baseUrl:base,...scope},object,calls};
}
