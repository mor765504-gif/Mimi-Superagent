import {createTransport} from '../../transport.mjs';
import {baseUrl, identityHTML, json, html} from './transport/helpers.mjs';

export const resourceRef={site_ref:baseUrl,account_ref:'42',course_id:41,kind:'course_module',object_id:71};
export const fileURL=`${baseUrl}/pluginfile.php/8/mod_resource/content/1/report.pdf`;
export const cdnURL='https://files.cloudfront.net/report.pdf?Signature=SYNTHETIC_SIGNED_SECRET';
export const resourcePDF=Buffer.from('%PDF-1.4\n% synthetic report\n%%EOF\n');
export function resourceHost({authStateRef,exportDir,mode='redirect',bytes=resourcePDF,mime='application/pdf'}={}) {
  const seen=[];
  const fetchImpl=async (value,options)=>{
    const url=new URL(value);seen.push({url:value,options});
    if(url.pathname==='/')return html(identityHTML);
    if(url.pathname==='/lib/ajax/service.php') {
      const batch=JSON.parse(options.body);
      return json(batch.map(c=>({error:false,data:c.methodname==='core_course_get_enrolled_courses_by_timeline_classification'?
        {courses:[{id:41,shortname:'BTW3201',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}:
        {section:[{id:8,sectionnumber:1,cmlist:[71]}],cm:[{id:71,instance:101,sectionid:8,modname:'resource',name:'Synthetic report',url:`${baseUrl}/mod/resource/view.php?id=71`}]}})));
    }
    if(url.pathname==='/mod/resource/view.php') {
      if(mode==='forbidden')return new Response(null,{status:403});
      if(mode==='login')return new Response(null,{status:303,headers:{location:'/login/index.php'}});
      if(mode.startsWith('wrapper'))return html(`<div id="region-main"><div class="resourceworkaround"><a href="${fileURL}">report.pdf</a></div></div>`);
      return new Response(null,{status:303,headers:{location:mode==='external'?'https://untrusted.example.test/report.pdf':fileURL}});
    }
    if(url.href===fileURL) {
      if(mode==='wrapper-forbidden')return new Response(null,{status:403});
      if(mode==='wrapper-login')return new Response(null,{status:303,headers:{location:'/login/index.php'}});
      return new Response(null,{status:302,headers:{location:cdnURL}});
    }
    if(url.hostname==='files.cloudfront.net')return new Response(bytes,{headers:{'content-type':mime,'content-length':String(bytes.length),'content-disposition':`attachment; filename="report.${mime==='application/pdf'?'pdf':'docx'}"`}});
    throw Error('Unexpected synthetic request');
  };
  const policy={resolveHost:async()=>['93.184.216.34'],expectedUserid:42};
  return {host:{baseUrl,authStateRef,exportDir,...resourceRef,policy,fetchImpl},seen,transport:createTransport({baseUrl,authStateRef,policy,fetchImpl})};
}
