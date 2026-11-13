import {listHttpDiscussions} from './sync_bridge.mjs';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { isAbsolute, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { GatewayRequest, GatewayResult, ObjectRef, PROTOCOL_VERSION } from './contracts.mjs';
import { createTransport } from './transport.mjs';
import { siteURL } from './cookie_jar.mjs';
import { listCatalog, resolveReference } from './catalog.mjs';
import { readObject } from './content.mjs';
import { buildAssignmentBundle, writeBundlePackage } from './assignment.mjs';
import { bindPrivateStaging, storeWebSnapshot, storeOriginal, fetchAsset, readStagedEvidence } from './files.mjs';

const safeRequestId=value=>typeof value==='string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value)?value:'invalid-request';
const object=value=>value!==null && typeof value==='object' && !Array.isArray(value);
const identifier=value=>typeof value==='string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value);
const positive=value=>/^[1-9]\d*$/.test(String(value)) && Number.isSafeInteger(Number(value));
const keys=(value,allowed,required=[])=>object(value) && Object.keys(value).every(k=>allowed.includes(k)) && required.every(k=>Object.hasOwn(value,k));
const same=(a,b)=>a && b && ['site_ref','account_ref','kind'].every(k=>a[k]===b[k]) && ['course_id','object_id'].every(k=>String(a[k])===String(b[k]));
function failure(requestId,outcome,code) {
  return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:requestId,outcome,data:null,coverage_gaps:[],evidence:[],error:{code,message:outcome==='denied'?'Gateway request rejected':outcome==='login_required'?'Moodle login required':'Gateway operation unavailable'}});
}
function result(requestId,data,gaps=[],evidence=[]) {
  const unique=[...new Map(gaps.map(g=>[g.name,{name:g.name,status:g.status}])).values()];
  return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:requestId,outcome:unique.length?'partial':'ok',data,coverage_gaps:unique,evidence,error:null});
}
const rebind=(value,requestId)=>GatewayResult({...value,request_id:requestId});
function validRef(value) {
  ObjectRef(value);
  let siteIdentity=identifier(value.site_ref);
  try {siteIdentity ||= siteURL(value.site_ref).origin===value.site_ref;}catch{}
  if(!siteIdentity||!identifier(value.account_ref)||!identifier(value.kind)||!positive(value.course_id)||!positive(value.object_id))throw Error();
}
function validateParams(operation,p) {
  const allowed={probe:[],catalog:['scope','cursor'],read:['object_ref'],bundle:['query','assignment_ref','include_personal','freshness'],changes:[]};
  if(!keys(p,allowed[operation]))throw Error();
  if(operation==='catalog') {
    if(!keys(p.scope,['site_ref','account_ref'],['site_ref','account_ref']))throw Error();
    validRef({...p.scope,course_id:1,kind:'course',object_id:1});
    if(Object.hasOwn(p,'cursor') && p.cursor!==null && (typeof p.cursor!=='string'||p.cursor.length>1024))throw Error();
  }
  if(operation==='read')validRef(p.object_ref);
  if(operation==='bundle') {
    if(!Object.hasOwn(p,'query')&&!Object.hasOwn(p,'assignment_ref'))throw Error();
    if(Object.hasOwn(p,'query')&&(typeof p.query!=='string'||!p.query.trim()||p.query.length>2048||/https?:\/\/|[\\/]|[\x00-\x1f]/i.test(p.query)))throw Error();
    if(Object.hasOwn(p,'assignment_ref')){validRef(p.assignment_ref);if(!['assignment','course_module'].includes(p.assignment_ref.kind))throw Error();}
    if(Object.hasOwn(p,'include_personal')&&typeof p.include_personal!=='boolean')throw Error();
    if(Object.hasOwn(p,'freshness')&&!['refresh','cached'].includes(p.freshness))throw Error();
  }
}
function hostBinding(host) {
  return {site_ref:host.site_ref??host.policy?.siteRef,account_ref:host.account_ref??host.policy?.accountRef};
}
function checkScope(scope,bound) {
  if(['site_ref','account_ref'].some(k=>bound[k]!==undefined && bound[k]!==scope[k]))throw Error();
}
function entryScope(host,scope) {
  const url=siteURL(host.baseUrl);if(!url.pathname.endsWith('/'))url.pathname+='/';
  return {...scope,url:new URL('my/courses.php',url).href};
}
// The public cursor is a scope-bound replay position, never a supplied URL or
// cached catalog row. G2 cursors are consumed only after fresh host discovery.
// This keeps the one-shot CLI resumable without a new secret/state contract.
function cursorPosition(token,scope) {
  if(token==null)return 0;
  const value=JSON.parse(Buffer.from(token,'base64url').toString());
  if(!keys(value,['scope','chunk'],['scope','chunk'])||!keys(value.scope,['site_ref','account_ref'],['site_ref','account_ref'])||!Number.isSafeInteger(value.chunk)||value.chunk<1||value.chunk>256||value.scope.site_ref!==scope.site_ref||value.scope.account_ref!==scope.account_ref)throw Error();
  return value.chunk;
}
const cursorToken=(scope,chunk)=>Buffer.from(JSON.stringify({scope:{site_ref:scope.site_ref,account_ref:scope.account_ref},chunk})).toString('base64url');
async function catalogChunk(transport,scope,position) {
  let cursor=null,value;
  for(let i=0;i<=position;i++) {
    value=await listCatalog(transport,scope,cursor);
    if(!['ok','partial'].includes(value.outcome))break;
    if(!value.data.cursor) {
      if(i<position)return failure('g1b-catalog','denied','cursor_past_end');
      break;
    }
    cursor=value.data.cursor;
  }
  if(position && (!value || !object(value.data)))return value;
  if(value?.data?.cursor)value={...value,data:{...value.data,cursor:cursorToken(scope,position+1)}};
  return value;
}
async function collectCatalog(transport,scope) {
  const data={scope,courses:[],sections:[],objects:[],coverage:null,cursor:null};let cursor=null,previous=null;const evidence=[];
  for(let i=0;i<256;i++) {
    const value=await listCatalog(transport,scope,cursor);
    if(!['ok','partial'].includes(value.outcome))return value;
    for(const key of ['courses','sections','objects'])data[key].push(...value.data[key]);
    evidence.push(...value.evidence);data.coverage=value.data.coverage;data.cursor=value.data.cursor;
    if(!data.cursor)return result('g1b-catalog',data,value.coverage_gaps,evidence);
    const serialized=JSON.stringify(data.cursor);
    if(serialized===previous||i===255)return result('g1b-catalog',data,value.coverage_gaps.length?value.coverage_gaps:[{name:'catalog:remaining',status:'budget_exceeded'}],evidence);
    previous=serialized;cursor=data.cursor;
  }
}
function assignmentIdentity(component) {
  if(component.module_type!=='assign')return null;
  return positive(component.module_instance_id)?ObjectRef({...component.object_ref,kind:'assignment',object_id:component.module_instance_id}):component.object_ref.kind==='course_module'?ObjectRef(component.object_ref):null;
}
const matchesAssignment=(component,reference)=>component.module_type==='assign'&&(same(component.object_ref,reference)||same(assignmentIdentity(component),reference));
function summary(manifest) {
  return {assignment_ref:manifest.assignment_ref,as_of:manifest.as_of,coverage:manifest.coverage,missing_items:manifest.missing_items,conflicts:manifest.conflicts,file_count:manifest.files.length,total_bytes:manifest.files.reduce((n,f)=>n+f.bytes,0)};
}
/** Trusted host supplies binding and an optional G2/G3-shaped transport port.
 * No model parameter can select auth, origin, limits or a private directory.
 */
export async function handleRequest(input,host={}) {
  const requestId=safeRequestId(input?.request_id);let request;
  try {request=GatewayRequest(input);if(requestId!==request.request_id)throw Error();validateParams(request.operation,request.params);}
  catch {return failure(requestId,'denied','invalid_request');}
  const {operation,params:p}=request,bound=hostBinding(host);
  let scope=p.scope??p.object_ref??p.assignment_ref??bound;
  scope={site_ref:scope.site_ref,account_ref:scope.account_ref};
  let position;
  try {checkScope(scope,bound);if(operation==='catalog')position=cursorPosition(p.cursor,scope);}
  catch {return failure(requestId,'denied','scope_or_cursor_mismatch');}
  if(operation==='changes')return failure(requestId,'unavailable','operation_unavailable');
  let staging;
  if(operation==='bundle') {
    try {if(typeof host.exportDir!=='string'||!isAbsolute(host.exportDir))throw Error();staging=await bindPrivateStaging(host.exportDir);}
    catch {return failure(requestId,'unavailable','export_unavailable');}
  }
  if(!host.transport && (!host.authStateRef||!host.baseUrl))return failure(requestId,'login_required','auth_unavailable');
  try {
    const transport=host.transport??{...createTransport({...host,policy:{...host.policy,requestId}}),policy:host.policy};
    if(operation==='probe')return rebind(await transport.probe(),requestId);
    if(!host.baseUrl)return failure(requestId,'unavailable','site_unavailable');
    if(!host.transport && (!bound.site_ref||!bound.account_ref)) {
      const probe=await transport.probe();
      if(probe.outcome!=='ok')return rebind(probe,requestId);
      const verified=probe.data.capabilities.find(c=>c.outcome==='supported');
      const authenticated={site_ref:bound.site_ref??verified?.site_ref,account_ref:bound.account_ref??verified?.account_ref};
      if(scope.site_ref && scope.account_ref) {
        try {checkScope(scope,authenticated);}catch{return failure(requestId,'denied','scope_mismatch');}
      } else scope=authenticated;
    }
    if(!scope.site_ref||!scope.account_ref)return failure(requestId,'unavailable','scope_unavailable');
    const scopeWithUrl=entryScope(host,scope);
    if(operation==='catalog')return rebind(await catalogChunk(transport,scopeWithUrl,position),requestId);
    // Injected ports already implement G2 object and G3 asset reads. The default
    // G1 transport needs discovery to translate ObjectRef into a named route.
    let catalog;
    async function discovered() {catalog??=await collectCatalog(transport,scopeWithUrl);return catalog;}
    let resourceValue;
    const port=host.transport??{
      policy:host.policy,
      resolveHost(hostname) {return transport.resolveHost(hostname);},
      async read(route,args) {
        if(route==='asset')return transport.read('asset',args);
        if(route!=='object')return failure(requestId,'unavailable','asset_port_unavailable');
        const found=await discovered();if(!['ok','partial'].includes(found.outcome))return found;
        const reference=args.object_ref;
        const candidates=found.data.objects.filter(o=>reference.kind==='assignment'?same(assignmentIdentity(o),reference):same(o.object_ref,reference));
        if(candidates.length!==1)return failure(requestId,'unavailable','object_unresolved');
        const item=candidates[0];
        if(item.module_type==='lti')return failure(requestId,'unavailable','external_handoff');
        let url=new URL(item.url),root=new URL(scopeWithUrl.url);root=new URL('../',root);
        if(args.url)url=new URL(args.url);
        if(url.origin!==root.origin||!url.pathname.startsWith(root.pathname)||url.username||url.password||url.hash)return failure(requestId,'denied','object_route_refused');
        const relative=url.pathname.slice(root.pathname.length),routes={'assign':'assignment','page':'page','book':'book','folder':'folder','resource':'resource','forum':'forum'};
        const name=relative.match(/^mod\/([^/]+)\/view\.php$/)?.[1];
        const discussion=relative==='mod/forum/discuss.php' && item.module_type==='forum';
        const named=discussion?'discussion':routes[name];
        if(!named||(!discussion&&name!==item.module_type))return failure(requestId,'unavailable','object_route_unavailable');
        const declared=discussion?['d','page']:name==='book'?['id','chapterid']:['id'];
        if([...url.searchParams.keys()].some(k=>!declared.includes(k))||(!discussion&&String(url.searchParams.get('id'))!==String(item.cmid)))return failure(requestId,'denied','object_route_refused');
        if(discussion) {
          const listing=await listHttpDiscussions(transport,{courseId:reference.course_id,object_ref:item.object_ref,
            forumUrl:item.url,module_instance_id:item.module_instance_id});
          if(listing.outcome!=='ok' || listing.coverage_gaps.length)return failure(requestId,'unavailable','discussion_membership_unverified');
          if(!listing.data.discussions.some(d=>String(d.id)===url.searchParams.get('d')))return failure(requestId,'denied','discussion_membership_mismatch');
        }
        const routeArgs={};for(const [key,value]of url.searchParams){if(Object.hasOwn(routeArgs,key)||!/^\d+$/.test(value))return failure(requestId,'denied','object_route_refused');routeArgs[key]=Number(value);}
        const value=named==='resource'&&resourceValue?resourceValue:await transport.read(named,routeArgs);
        if(value.outcome!=='ok')return value;
        const data={...value.data,url:url.href,cmid:item.cmid,module_instance_id:item.module_instance_id,fetched_at:new Date().toISOString()};
        // G1 HTML alone carries no checked-absence assertions. G3 keeps gaps.
        if(staging && typeof data.html==='string') {
          const proof=await storeWebSnapshot(staging,{source_ref:reference,url:data.url,cmid:data.cmid,module_instance_id:reference.kind==='assignment'?data.module_instance_id:null},data.html);
          if(proof.sha256){data.blob_ref=proof.blob_ref;data.evidence_ref=proof;}
        }
        return result(requestId,data);
      }
    };
    if(operation==='read') {
      if(!host.transport && host.exportDir) {
        try {if(!isAbsolute(host.exportDir))throw Error();staging=await bindPrivateStaging(host.exportDir);}catch{return failure(requestId,'unavailable','export_unavailable');}
      }
      if(!host.transport) {
        const index=await discovered();if(!['ok','partial'].includes(index.outcome))return rebind(index,requestId);
        const matches=index.data.objects.filter(o=>same(o.object_ref,p.object_ref));
        if(matches.length===1&&matches[0].module_type==='resource') {
          if(!staging)return failure(requestId,'unavailable','export_unavailable');
          const item=matches[0];
          // Bind to freshly discovered cmid; no model URL/filename enters the
          // download route. Named transport validates auth and every CDN hop.
          resourceValue=await transport.read('resource',{id:item.cmid});
          if(resourceValue.outcome!=='ok')return rebind(resourceValue,requestId);
          if(resourceValue.data.mime!=='text/html') {
            const original=await storeOriginal(staging,{source_ref:p.object_ref,original_name:resourceValue.data.filename,
              url:resourceValue.data.source_url,cmid:item.cmid,module_instance_id:null},resourceValue.data.bytes,resourceValue.data.mime,host.limits);
            const status=original.sha256?'fetched':original.status;
            return result(requestId,{object_ref:p.object_ref,module_type:'resource',text:'',files:original.sha256?[{name:original.original_name,status,evidence_ref:original}]:[],
              coverage:{scope:'selected Moodle resource original',items:[{name:item.name,status}],complete_within_scope:status==='fetched'}},
              original.sha256?[]:[{name:item.name,status}],original.sha256?[original]:[]);
          }
          const value=await readObject(port,p.object_ref);
          if(!['ok','partial'].includes(value.outcome))return rebind(value,requestId);
          for(const file of value.data.files) {
            const original=await fetchAsset(port,{source_ref:file.source_ref,original_name:file.name,url:file.url,cmid:item.cmid,module_instance_id:null},host.limits,staging);
            if(['login_required','denied'].includes(original.outcome))return failure(requestId,original.outcome,original.code);
            file.status=original.sha256?'fetched':original.status;
            value.data.coverage.items.push({name:file.name,status:file.status});
            if(original.sha256){file.evidence_ref=original;value.evidence.push(original);}
            else value.coverage_gaps.push({name:file.name,status:file.status});
          }
          value.data.coverage.complete_within_scope=value.coverage_gaps.length===0;
          return result(requestId,value.data,value.coverage_gaps,value.evidence);
        }
      }
      return rebind(await readObject(port,p.object_ref),requestId);
    }
    const index=await discovered();if(!['ok','partial'].includes(index.outcome))return rebind(index,requestId);
    // Orphan cm/section relationships and unsupported contents do not mean
    // enumeration failed. A listed cm missing from state still leaves a real
    // enumeration hole; page/state/parse/budget gaps also remain conservative.
    const catalogGaps=index.coverage_gaps.filter(g=>!g.name.startsWith('module:')&&!g.name.startsWith('cm:')&&!/^section:.*:parent_section_not_listed$/.test(g.name));
    const catalogComplete=!index.data.cursor&&catalogGaps.length===0;
    const enumerationIndex={...index,coverage_gaps:catalogGaps,data:{...index.data,coverage:{...index.data.coverage,complete_within_scope:catalogComplete}}};
    let explicit;
    if(p.assignment_ref) {
      const candidates=index.data.objects.filter(o=>matchesAssignment(o,p.assignment_ref));
      if(candidates.length!==1)return failure(requestId,'denied','assignment_reference_unresolved');
      explicit=candidates[0];
    }
    let resolution;
    if(p.query) {
      resolution=resolveReference(enumerationIndex,p.query,scope);
      if(!['ok','partial'].includes(resolution.outcome))return rebind(resolution,requestId);
      if(!['resolved','components'].includes(resolution.data.resolution))return result(requestId,{...resolution.data,complete_within_scope:false},[...resolution.coverage_gaps,{name:'reference:unresolved',status:'not_checked'}]);
    }
    const components=resolution?.data.resolution==='components'?resolution.data.components:resolution?.data.candidates??[];
    if(p.assignment_ref && resolution && (components.length!==1||!matchesAssignment(components[0],p.assignment_ref)))return result(requestId,{...resolution.data,complete_within_scope:false},[...resolution.coverage_gaps,{name:'reference:selection_conflict',status:'not_checked'}]);
    const selected=components.length?components:[explicit];
    const results=[],gaps=[],evidence=[];
    const bundleCatalog={...index.data,complete_within_scope:catalogComplete,coverage_gaps:catalogGaps,async readObject(_transport,reference,options) {
      const item=index.data.objects.find(o=>same(o.object_ref,reference));
      if(host.transport||item?.module_type==='assign'||reference.kind==='assignment')return port.read('object',{object_ref:reference,url:null,...options});
      // Reuse G2's bounded chapter/discussion/pagination reader for actual G1
      // HTML; a forum listing alone cannot establish checked related absence.
      const value=await readObject(port,reference);
      if(!['ok','partial'].includes(value.outcome)||!value.data)return value;
      return {...value,data:{...value.data,url:item?.url,cmid:item?.cmid??null,module_instance_id:item?.module_instance_id??null,fetched_at:value.evidence[0]?.fetched_at,checked:{assets:true,related:value.outcome==='ok'}}};
    }};
    for(const component of selected) {
      const assignment_ref=p.assignment_ref??(component.object_ref.kind==='assignment'?component.object_ref:assignmentIdentity(component));
      if(component.module_type==='lti'||!assignment_ref) {
        const status=component.module_type==='lti'?'external_handoff':'not_checked';
        results.push({object_ref:component.object_ref,module_type:component.module_type,name:component.name,status,bundle_ref:null,manifest:null});gaps.push({name:`component:${component.object_ref.object_id}`,status});continue;
      }
      let bundle,bundle_ref,manifest;
      try {
        bundle=await buildAssignmentBundle(port,bundleCatalog,assignment_ref,{freshness:p.freshness??'refresh',includePersonal:p.include_personal??false,limits:host.limits,staging});
        bundle_ref=`bundle-${randomUUID()}`;manifest=await writeBundlePackage(bundle,join(host.exportDir,bundle_ref));
      }catch {
        results.push({object_ref:component.object_ref,module_type:component.module_type,name:component.name,status:'inaccessible',bundle_ref:null,manifest:null});
        gaps.push({name:`component:${component.object_ref.object_id}`,status:'inaccessible'});continue;
      }
      const componentGaps=bundle.coverage.items.filter(c=>!['fetched','explicitly_absent'].includes(c.status));
      if(bundle.conflicts.length)componentGaps.push({name:'conflicts',status:'not_checked'});
      gaps.push(...componentGaps.map(g=>({...g,name:selected.length>1?`${assignment_ref.object_id}:${g.name}`:g.name})));evidence.push(...bundle.evidence_refs);
      if(host.coreBundle && selected.length===1) {
        const originals=[];
        for(const ev of bundle.evidence_refs.filter(e=>e.kind==='original')) {
          if(originals.some(o=>o.sha256===ev.sha256))continue;
          originals.push({sha256:ev.sha256,staging_ref:ev.blob_ref,size:(await readStagedEvidence(ev)).length});
        }
        return result(requestId,{bundle,originals},gaps,evidence);
      }
      results.push({object_ref:component.object_ref,module_type:component.module_type,name:component.name,status:bundle.coverage.complete_within_scope?'fetched':'not_checked',bundle_ref,manifest:summary(manifest)});
    }
    const complete=results.length>0 && results.every(c=>c.status==='fetched'&&c.manifest.coverage.complete_within_scope);
    const data=selected.length===1&&results[0].bundle_ref?{bundle_ref:results[0].bundle_ref,manifest:results[0].manifest,complete_within_scope:complete}:{resolution:'components',components:results,complete_within_scope:complete};
    return result(requestId,data,gaps,evidence);
  } catch {return failure(requestId,'unavailable',`${operation}_unavailable`);}
}
async function main() {
  const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let first;
  for await(const line of lines){first=line;break;}lines.close();
  let request;try{request=JSON.parse(first);}catch{}
  const result=await handleRequest(request,{authStateRef:process.env.MOODLE_GATEWAY_AUTH_STATE_REF,baseUrl:process.env.MOODLE_GATEWAY_BASE_URL,exportDir:process.env.MOODLE_GATEWAY_EXPORT_DIR,site_ref:process.env.MOODLE_GATEWAY_SITE_REF,account_ref:process.env.MOODLE_GATEWAY_ACCOUNT_REF});
  process.stdout.write(`${JSON.stringify(result)}\n`);
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  main().catch(()=>process.stdout.write(`${JSON.stringify(failure('invalid-request','unavailable','cli_unavailable'))}\n`));
}
