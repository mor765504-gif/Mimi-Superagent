import { parse } from 'parse5';
import { ObjectRef, GatewayResult, PROTOCOL_VERSION } from './contracts.mjs';
import { attr, hasClass, nodes, ancestor, plainText, safeLink, result, failure, coverage } from './content.mjs';

const id = value => /^\d+$/.test(value ?? '') && Number.isSafeInteger(Number(value)) && Number(value)>0 ? Number(value):null;
const courseNode = n => hasClass(n,'coursebox') || hasClass(n,'dashboard-card') || attr(n,'data-region')==='course-content';
const sectionNode = n => hasClass(n,'section') && (attr(n,'data-sectionid') || attr(n,'data-section-id') || attr(n,'id')?.startsWith('section-'));
const activityNode = n => hasClass(n,'activity') || attr(n,'data-for')==='cmitem';
const ref = (scope, course_id, kind, object_id) => ObjectRef({site_ref:scope.site_ref,account_ref:scope.account_ref,course_id,kind,object_id});
const first = (root,predicate) => nodes(root,predicate)[0];
const own = (root,predicate,owner) => first(root,n=>predicate(n) && ancestor(n,owner)===root);
const identity = (type,item) => `${type}:${item.course_id}:${type==='courses' ? item.course_id:type==='sections' ? item.section_id:item.cmid ?? item.name}`;

function parseCatalog(html,url,scope,context=null) {
  const document=parse(html); const courses=[]; const sections=[]; const objects=[]; const follow=[];
  const roots=nodes(document,courseNode).filter(n=>!ancestor(n,courseNode));
  if(context && !roots.length && (nodes(document,sectionNode).length || nodes(document,activityNode).length || first(document,n=>hasClass(n,'no-sections')))) roots.push(document);
  for(const root of roots) {
    const title=first(root,n=>hasClass(n,'coursename') || hasClass(n,'coursename-text'));
    const anchor=first(title ?? root,n=>n.tagName==='a' && attr(n,'href')?.includes('/course/view.php')) ?? first(root,n=>n.tagName==='a' && attr(n,'href')?.includes('course/view.php'));
    const courseUrl=safeLink(attr(anchor,'href'),url) ?? context?.url ?? null;
    const course_id=id(attr(root,'data-courseid') ?? attr(root,'data-course-id')) ?? (courseUrl ? id(new URL(courseUrl).searchParams.get('id')):null) ?? context?.course_id;
    if(!course_id) continue;
    const name=title ? plainText(title):context?.name ?? (anchor ? plainText(anchor):null);
    const course={course_id,object_ref:ref(scope,course_id,'course',course_id),code:attr(root,'data-shortname') ?? context?.code ?? name?.match(/\b[A-Z]{2,}\d{4}\b/)?.[0] ?? null,name:name || null,term:attr(root,'data-term') ?? context?.term ?? null,campus:attr(root,'data-campus') ?? context?.campus ?? null,aliases:attr(root,'data-aliases')?.split('|').map(s=>s.trim()).filter(Boolean) ?? context?.aliases ?? [],url:courseUrl};
    courses.push(course);
    const sectionRoots=nodes(root,sectionNode).filter(n=>root===document || ancestor(n,courseNode)===root);
    for(const section of sectionRoots) {
      const section_id=id(attr(section,'data-sectionid') ?? attr(section,'data-section-id')) ?? attr(section,'id');
      const parent=ancestor(section,sectionNode);
      const heading=own(section,n=>hasClass(n,'sectionname'),sectionNode);
      sections.push({course_id,section_id,parent_section_id:parent ? id(attr(parent,'data-sectionid') ?? attr(parent,'data-section-id')) ?? attr(parent,'id'):null,number:attr(section,'data-section')===null ? null:Number(attr(section,'data-section')),name:heading ? plainText(heading):null,collapsed:hasClass(section,'collapsed') || attr(section,'aria-expanded')==='false'});
    }
    for(const activity of nodes(root,activityNode).filter(n=>!ancestor(n,activityNode))) {
      const anchor=first(activity,n=>n.tagName==='a' && attr(n,'href')?.includes('/mod/'));
      const link=safeLink(attr(anchor,'href'),url);
      const cmid=id(attr(activity,'data-cmid') ?? attr(activity,'data-id')) ?? id(attr(activity,'id')?.replace(/^module-/,'')) ?? (link ? id(new URL(link).searchParams.get('id')):null);
      const modClass=(attr(activity,'class') ?? '').split(/\s+/).find(c=>c.startsWith('modtype_'));
      const module_type=attr(activity,'data-modname') ?? modClass?.slice(8) ?? (link ? new URL(link).pathname.match(/\/mod\/([^/]+)\//)?.[1]:null) ?? null;
      const section=ancestor(activity,sectionNode);
      const label=first(activity,n=>hasClass(n,'instancename')) ?? anchor;
      const restriction=first(activity,n=>hasClass(n,'availabilityinfo') || hasClass(n,'availability-information'));
      objects.push({course_id,section_id:section ? id(attr(section,'data-sectionid') ?? attr(section,'data-section-id')) ?? attr(section,'id'):null,object_ref:cmid ? ref(scope,course_id,'course_module',cmid):null,cmid,module_instance_id:id(attr(activity,'data-instanceid') ?? attr(activity,'data-module-instance-id')),module_type,name:label ? plainText(label):'Unknown activity',access_restrictions:restriction ? plainText(restriction):null,url:link});
    }
    // An index discovers course routes; a full embedded course never needs a
    // speculative course-ID scan. Section-only course pages retain context.
    if(!sectionRoots.length && !nodes(root,activityNode).length && courseUrl && courseUrl!==url) follow.push({url:courseUrl,course});
  }
  for(const anchor of nodes(document,n=>n.tagName==='a' && ((attr(n,'rel') ?? '').split(/\s+/).includes('next') || (ancestor(n,p=>hasClass(p,'pagination') || hasClass(p,'paging')) && (hasClass(n,'next') || attr(n,'aria-label')?.toLowerCase()==='next' || plainText(n).toLowerCase()==='next'))))) {
    const next=safeLink(attr(anchor,'href'),url); if(next) follow.push({url:next,course:context});
  }
  const empty=!!first(document,n=>hasClass(n,'no-courses') || attr(n,'data-region')==='empty-message');
  return {records:[...courses.map(item=>({type:'courses',item})),...sections.map(item=>({type:'sections',item})),...objects.map(item=>({type:'objects',item}))],follow,recognized:roots.length>0 || empty};
}

/** Host port read('catalog',{scope,url}); response data holds html and final url.
 * Scope identity and entry URL are host-owned. Cursor contains the same binding,
 * queued discovered routes, the unconsumed row offset, visited routes and IDs.
 * Results are page chunks: the consumer combines them; this is NOT an ingest
 * watermark, which can advance only after I0/Core has acknowledged persistence.
 */
export async function listCatalog(transport, scope, cursor=null) {
  const request_id='g2-catalog'; const startUrl=safeLink(scope.url);
  if(!startUrl || !scope.site_ref || !scope.account_ref) return failure(request_id,'denied','invalid_host_scope');
  const binding={site_ref:scope.site_ref,account_ref:scope.account_ref,url:startUrl};
  if(cursor && JSON.stringify(cursor.binding)!==JSON.stringify(binding)) return failure(request_id,'denied','cursor_scope_mismatch');
  const pending=cursor ? structuredClone(cursor.pending):[{url:startUrl,course:null}];
  const visited=new Set(cursor?.visited ?? []); const emitted=new Set(cursor?.emitted ?? []);
  let offset=cursor?.offset ?? 0;
  const data={scope:binding,courses:[],sections:[],objects:[],coverage:null,cursor:null};
  const gaps=[]; const entries=[]; const evidence=[]; const started=performance.now(); let pages=0; let items=0;
  const maxPages=transport.policy?.max_pages ?? 100; const maxItems=transport.policy?.max_items ?? 10000; const maxMs=transport.policy?.max_duration_ms ?? 30000;
  const continuation=()=>({binding,url:pending[0].url,pending:structuredClone(pending),offset,visited:[...visited],emitted:[...emitted]});
  while(pending.length) {
    const task=pending[0];
    if(pages>=maxPages || items>=maxItems || performance.now()-started>=maxMs) { const gap={name:`remaining:${task.url}`,status:'budget_exceeded'}; entries.push(gap); gaps.push(gap); data.cursor=continuation(); break; }
    if(new URL(task.url).origin!==new URL(startUrl).origin) { const gap={name:task.url,status:'external_handoff'}; entries.push(gap); gaps.push(gap); pending.shift(); offset=0; continue; }
    if(visited.has(task.url)) { const gap={name:task.url,status:'parse_failed'}; entries.push(gap); gaps.push(gap); pending.shift(); offset=0; continue; }
    let response;
    try { response=GatewayResult(await transport.read('catalog',{scope:binding,url:task.url})); } catch { response=failure(request_id,'unavailable','transport_read_failed'); }
    pages++;
    if(response.outcome!=='ok') {
      const gap={name:task.url,status:['denied','login_required'].includes(response.outcome)?'inaccessible':'not_checked'}; entries.push(gap); gaps.push(gap); data.cursor=continuation(); break;
    }
    if(performance.now()-started>=maxMs) {
      const gap={name:`remaining:${task.url}`,status:'budget_exceeded'}; entries.push(gap); gaps.push(gap); data.cursor=continuation(); break;
    }
    const payload=response.data; const url=safeLink(payload?.url);
    let parsed;
    if(url && new URL(url).origin===new URL(startUrl).origin && typeof payload?.html==='string') parsed=parseCatalog(payload.html,url,scope,task.course);
    if(!parsed?.recognized) { const gap={name:task.url,status:'parse_failed'}; entries.push(gap); gaps.push(gap); data.cursor=continuation(); break; }
    evidence.push(...response.evidence);
    let position=offset;
    for(;position<parsed.records.length;position++) {
      const {type,item}=parsed.records[position]; const key=identity(type,item);
      if(emitted.has(key)) continue;
      if(items>=maxItems || performance.now()-started>=maxMs) break;
      data[type].push(item); emitted.add(key); items++;
    }
    if(position<parsed.records.length) { offset=position; const gap={name:`remaining:${task.url}`,status:'budget_exceeded'}; entries.push(gap); gaps.push(gap); data.cursor=continuation(); break; }
    entries.push({name:task.url,status:'fetched'}); visited.add(task.url); pending.shift(); offset=0;
    for(const next of parsed.follow) {
      if(!pending.some(p=>p.url===next.url)) pending.push(next);
    }
  }
  data.coverage=coverage('host-bound discovered course catalog pages',entries);
  if(!gaps.length && !items) return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id,outcome:'empty',data:[],coverage_gaps:[],evidence,error:null});
  return result(request_id,data,gaps,evidence);
}

const normalized = value => (value ?? '').toLowerCase().replace(/\s+/g,' ').trim();
function courseMatch(course,query) {
  const q=normalized(query);
  const fields=[course.code,course.name,course.term,course.campus,...course.aliases].map(normalized);
  return !q || q.split(' ').every(token=>{
    // A numeric code is an alias of the complete numeric suffix, never a
    // substring of a different course such as MGM13782 or MGM37820.
    if(/^\d+$/.test(token)) return fields.some(field=>field.match(/\d+/g)?.includes(token));
    return fields.some(field=>field.includes(token));
  });
}
/** Offline reference resolution: never chooses between terms or A2 parts.
 * Accepts catalog GatewayResult (retains gaps) or its accumulated data.
 */
export function resolveReference(catalog, query, scope) {
  const request_id='g2-resolve'; const index=catalog?.protocol_version ? catalog.data:catalog;
  const sourceGaps=catalog?.coverage_gaps ?? [];
  const empty=()=>GatewayResult({protocol_version:PROTOCOL_VERSION,request_id,outcome:'empty',data:[],coverage_gaps:[],evidence:[],error:null});
  if(catalog?.outcome==='empty') return empty();
  if(!index || !index.scope || index.scope.site_ref!==scope.site_ref || index.scope.account_ref!==scope.account_ref) return failure(request_id,'denied','catalog_scope_mismatch');
  const match=normalized(query).match(/\b(?:a\s*2|assignment\s*2|assessment\s*2)\b/);
  const part=match ? normalized(query).match(/\bpart\s+([a-z])\b/):null;
  let courseQuery=match ? normalized(query).replace(match[0],'').trim():query;
  if(part) courseQuery=courseQuery.replace(part[0],'').trim();
  const courses=index.courses.filter(c=>(scope.course_id==null || String(c.course_id)===String(scope.course_id)) && (scope.term==null || normalized(c.term)===normalized(scope.term)) && (scope.campus==null || normalized(c.campus)===normalized(scope.campus)) && courseMatch(c,courseQuery));
  const candidates=match ? index.objects.filter(o=>courses.some(c=>c.course_id===o.course_id) && o.module_type==='assign' && /\b(?:a\s*2|assignment\s*2|assessment\s*2)\b/i.test(o.name) && (!part || normalized(o.name).match(/\bpart\s+([a-z])\b/)?.[1]===part[1])):courses;
  const components=match && candidates.length>1 && new Set(candidates.map(c=>c.course_id)).size===1 && candidates.every(c=>/\bpart\s+[a-z]\b/i.test(c.name)) ? candidates:[];
  const complete=index.coverage?.complete_within_scope===true;
  const gaps=[...sourceGaps]; if(!complete && !gaps.length) gaps.push({name:'catalog-unchecked',status:'not_checked'});
  if(!candidates.length && !gaps.length) return empty();
  const data={resolution:!candidates.length ? 'not_found':components.length ? 'components':candidates.length===1 && complete ? 'resolved':'ambiguous',object_ref:candidates.length===1 && complete ? candidates[0].object_ref:null,candidates,components};
  return result(request_id,data,gaps);
}
