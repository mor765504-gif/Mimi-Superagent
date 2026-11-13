/** Host-pinned Python service -> existing G1/G2/G3/G5 protocol boundary. */
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {handleRequest} from './cli.mjs';
import {createTransport} from './transport.mjs';
import {detectChanges} from './changes.mjs';
import {bindPrivateStaging,fetchAsset,readStagedEvidence} from './files.mjs';
import {GatewayRequest,GatewayResult,PROTOCOL_VERSION} from './contracts.mjs';

const response=(rid,outcome,data=null,gaps=[],evidence=[],code=null)=>GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:rid,outcome,data,coverage_gaps:gaps,evidence,error:code?{code,message:'Moodle gateway unavailable'}:null});
const request=(r,operation,params)=>({...r,operation,params});
function assignment(item) {
  return item.module_type==='assign' && item.module_instance_id?{...item,object_ref:{...item.object_ref,kind:'assignment',object_id:item.module_instance_id}}:item;
}
async function catalog(r,host,preserveDuplicates=false) {
  let cursor=null,objects=[],courses=[],gaps=[],evidence=[];
  for(let i=0;i<32;i++) {
    const value=await handleRequest(request(r,'catalog',{scope:{site_ref:host.site_ref,account_ref:host.account_ref},cursor}),host);
    if(!['ok','partial'].includes(value.outcome))return value;
    objects.push(...value.data.objects);courses.push(...value.data.courses);
    // listCatalog carries unresolved source gaps through its cursor. The
    // latest chunk supersedes earlier temporary remaining-work gaps.
    gaps=value.coverage_gaps;evidence.push(...value.evidence);
    cursor=value.data.cursor;if(!cursor)break;
  }
  if(cursor)gaps.push({name:'catalog:page_budget',status:'budget_exceeded'});
  if(!preserveDuplicates)objects=[...new Map(objects.map(o=>[JSON.stringify(o.object_ref),o])).values()];
  courses=[...new Map(courses.map(c=>[String(c.course_id),c])).values()];
  return response(r.request_id,gaps.length?'partial':'ok',{objects,courses,cursor},gaps,evidence);
}
async function adoptionMetadata(value) {
  if(!value.data || !['ok','partial'].includes(value.outcome))return value;
  const originals=new Map();
  async function visit(item) {
    if(!item || typeof item!=='object')return;
    if(item.source_ref && ['original','web_snapshot'].includes(item.kind) && item.blob_ref?.startsWith('staging:')) {
      // The registry verifies source metadata, private file and digest. Size is
      // measured from actual bytes, never inferred from a public EvidenceRef.
      const bytes=await readStagedEvidence(item);
      if(!originals.has(item.sha256))originals.set(item.sha256,{staging_ref:item.blob_ref,sha256:item.sha256,size:bytes.length});
      return;
    }
    for(const child of Object.values(item))await visit(child);
  }
  await visit(value);
  return {...value,data:{...value.data,originals:[...originals.values()]}};
}
export async function handleWireRequest(input,host={}) {
  const rid=typeof input?.request_id==='string'&&/^[A-Za-z0-9_.:-]{1,128}$/.test(input.request_id)?input.request_id:'invalid-request';
  try {
    const r=GatewayRequest(input),p=r.params;
    const allowed={catalog:['query','scope','freshness','resolve'],read:['object_ref','freshness'],
      bundle:['object_ref','query','include_personal','freshness'],changes:['scope','freshness','checkpoint']};
    if(!allowed[r.operation] || Object.keys(p).some(k=>!allowed[r.operation].includes(k)))return response(rid,'denied',null,[],[],'invalid_request');
    if(!host.transport) {
      // Preserve auth-required before G2's conservative aggregation of surface
      // failures. This is HTTP only; it never touches the user's browser.
      const identity=await createTransport({...host,policy:{...host.policy,requestId:rid}}).read('identity');
      if(identity.outcome!=='ok')return {...identity,request_id:rid};
    }
    if(r.operation==='read') {
      if(p.object_ref?.kind==='course_module') {
        const index=await catalog(r,host,true);
        if(!['ok','partial'].includes(index.outcome))return index;
        const candidates=index.data.objects.filter(item=>['site_ref','account_ref','course_id','kind','object_id']
          .every(key=>item.object_ref?.[key]===p.object_ref[key]));
        if(candidates.length!==1)return response(rid,'denied',null,[],[],'assignment_reference_unresolved');
        if(candidates[0].module_type!=='assign')return adoptionMetadata(await handleRequest(request(r,'read',{object_ref:p.object_ref}),host));
      }else if(p.object_ref?.kind!=='assignment')return adoptionMetadata(await handleRequest(request(r,'read',{object_ref:p.object_ref}),host));
      // G2 reads pages/books/forums; G3 already owns assignment parsing and
      // excluding personal feedback. Reuse it for the assignment refs returned
      // by search instead of letting G2 report an unsupported module.
      const value=await adoptionMetadata(await handleRequest(request(r,'bundle',{assignment_ref:p.object_ref,
        include_personal:false,freshness:'refresh'}),{...host,coreBundle:true}));
      if(!value.data?.bundle)return value;
      return {...value,data:{object_ref:p.object_ref,content:value.data.bundle,originals:value.data.originals}};
    }
    if(r.operation==='bundle')return await adoptionMetadata(await handleRequest(request(r,'bundle',{
      ...(p.object_ref?{assignment_ref:p.object_ref}:{query:p.query}),include_personal:p.include_personal??false,
      freshness:'refresh'}),{...host,coreBundle:true}));
    const index=await catalog(r,host);if(!['ok','partial'].includes(index.outcome))return index;
    const scope=p.scope??{};
    if(Object.keys(scope).some(k=>!['course','term','campus','kind'].includes(k)))return response(rid,'denied',null,[],[],'invalid_scope');
    const filteredCourses=index.data.courses.filter(c=>['course','term','campus'].every(k=>!scope[k]||`${c.name??''} ${c.code??''} ${c.term??''} ${c.campus??''} ${c.course_id}`.toLowerCase().includes(String(scope[k]).toLowerCase())));
    const ids=new Set(filteredCourses.map(c=>String(c.course_id)));
    const items=index.data.objects.filter(o=>ids.has(String(o.course_id??o.object_ref.course_id)) && (!scope.kind||o.module_type===scope.kind||o.object_ref.kind===scope.kind));
    if(r.operation==='catalog') {
      const query=p.query.trim().toLowerCase();
      const matched=items.map(assignment).filter(o=>{
        const course=filteredCourses.find(c=>String(c.course_id)===String(o.object_ref.course_id));
        const text=`${course?.name??''} ${course?.code??''} ${o.name??''}`.toLowerCase();
        return query.split(/\s+/).every(word=>text.includes(word));
      });
      return response(rid,index.outcome,{[p.resolve?'candidates':'catalog']:matched},index.coverage_gaps,index.evidence);
    }
    if(!filteredCourses.length)return index.coverage_gaps.length?response(rid,'partial',{changes:[],proposed_checkpoint:{}},index.coverage_gaps):response(rid,'empty');
    const transport=host.transport??createTransport({...host,policy:{...host.policy,requestId:rid}});
    let authFailure;
    const originals=new Map();
    const staging=host.staging ?? (host.exportDir ? await bindPrivateStaging(host.exportDir) : undefined);
    const changeTransport={...transport,async ajax(calls){const values=await transport.ajax(calls);authFailure=values.find(v=>v.outcome==='login_required');return values;}};
    const changes=await detectChanges(changeTransport,{site_ref:host.site_ref,account_ref:host.account_ref,
      courses:filteredCourses.map(c=>c.course_id),url:new URL('/my/courses.php',host.baseUrl).href},p.checkpoint??{},
      {catalog:async()=>index,fetchAsset:async(t,asset,limits)=>{
        const value=await (host.fetchAsset ?? fetchAsset)(t,asset,limits,staging);
        const proof=value.evidence_ref ?? (value.blob_ref ? value : null);
        if(proof?.blob_ref?.startsWith('staging:')) {
          const bytes=await readStagedEvidence(proof);
          originals.set(proof.sha256,{staging_ref:proof.blob_ref,sha256:proof.sha256,size:bytes.length});
        }
        return value;
      },readObject:async(_transport,reference)=>{
        const item=index.data.objects.find(o=>String(o.object_ref.course_id)===String(reference.course_id) && String(o.object_ref.object_id)===String(reference.object_id));
        const selected=item?assignment(item).object_ref:reference;
        const value=await handleWireRequest(request(r,'read',{object_ref:selected,freshness:'current'}),host);
        if(value.data?.originals) {
          for(const meta of value.data.originals)originals.set(meta.sha256,meta);
          const {originals:sidecars,...data}=value.data;
          return {...value,data};
        }
        return value;
      },
        policy:{forceRefresh:p.freshness==='force',max_duration_ms:90000,maxObjects:200}});
    if(authFailure)return {...authFailure,request_id:rid};
    // Auth failures in any course must remain an authorization signal, not an empty change list.
    if(changes.coverage_gaps.some(g=>g.status==='inaccessible')) {
      const probe=await transport.probe?.();
      if(probe?.outcome==='login_required')return {...probe,request_id:rid};
    }
    return {...changes,request_id:rid,...(changes.data?{data:{...changes.data,originals:[...originals.values()]}}:{})};
  }catch{return response(rid,'unavailable',null,[],[],'wire_operation_unavailable');}
}
async function main() {
  const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let first;
  for await(const line of lines){first=line;break;}lines.close();
  let input;try{input=JSON.parse(first);}catch{}
  const host={baseUrl:process.env.MOODLE_GATEWAY_BASE_URL,authStateRef:process.env.MOODLE_GATEWAY_AUTH_STATE_REF,
    site_ref:process.env.MOODLE_GATEWAY_SITE_REF,account_ref:process.env.MOODLE_GATEWAY_ACCOUNT_REF,
    exportDir:process.env.MOODLE_GATEWAY_EXPORT_DIR,policy:{authMaxAgeMs:1200000,
      expectedUserid:Number(process.env.MOODLE_GATEWAY_ACCOUNT_REF)}};
  process.stdout.write(JSON.stringify(await handleWireRequest(input,host))+'\n');
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)main().catch(()=>process.stdout.write(JSON.stringify(response('invalid-request','unavailable',null,[],[],'wire_operation_unavailable'))+'\n'));
