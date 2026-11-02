/** Real A2 catalog shape and IDs; all content, identity and HTTP are synthetic. */
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {pdf,hash,privateDir} from './synthetic.mjs';
export {pdf,hash,privateDir};
export const scope={site_ref:'https://school.invalid',account_ref:'synthetic-account'};
export const assignment={...scope,course_id:44669,kind:'course_module',object_id:5734372};
export const name='Assessment 2 (A2) (Weightage 30%)';
export async function syntheticA2({module='assign',lti=false}={}) {
  const calls=[],baseUrl=scope.site_ref+'/',url=baseUrl+`mod/${module}/view.php?id=5734372`;
  let html=await readFile(new URL('../assignment/ranges-descending.html',import.meta.url),'utf8');
  html=html.replace(' data-assignmentid="901"','').replace(/<p><a href="\/pluginfile.php\/8\/mod_assign\/intro\/0\/descending-data.pdf">.*?<\/p>/,'');
  const envelope=data=>({protocol_version:'moodle-gateway/v1',request_id:'synthetic-a2',outcome:'ok',data,coverage_gaps:[],evidence:[],error:null});
  const transport={async resolveHost(){return ['93.184.216.34'];},async ajax(batch){return batch.map(({methodname,args})=>{
    calls.push({methodname,args});
    if(methodname==='core_course_get_enrolled_courses_by_timeline_classification')return envelope({courses:[{id:44669,shortname:'MGM3782',fullname:'Synthetic MGM3782',viewurl:baseUrl+'course/view.php?id=44669'}],nextoffset:-1});
    assert.equal(methodname,'core_courseformat_get_state');assert.equal(args.courseid,44669);
    const cm=[{id:5734372,instance:null,sectionid:8,modname:module,name,url}];
    if(lti)cm.push({id:5734373,instance:null,sectionid:8,modname:'lti',name:'Assessment 2 (A2) external component',url:baseUrl+'mod/lti/view.php?id=5734373'});
    return envelope({section:[{id:8,sectionnumber:1,cmlist:cm.map(c=>c.id)}],cm});
  });},async read(route,args){
    calls.push({route,args});
    if(route==='asset') {
      assert.equal(args.asset_ref.url,baseUrl+'pluginfile.php/8/mod_assign/introattachment/0/descending-brief.pdf');
      return {outcome:'ok',data:{status:200,headers:{'content-type':'application/pdf','content-length':String(pdf.length)},body:pdf}};
    }
    assert.equal(route,'object');assert.equal(module,'assign');assert.deepEqual(args.object_ref,assignment);
    assert.equal(args.includePersonal,false);
    return envelope({html,url,cmid:5734372,module_instance_id:null,fetched_at:'2026-10-04T00:00:00Z'});
  }};
  return {host:{transport,baseUrl,...scope},calls};
}
