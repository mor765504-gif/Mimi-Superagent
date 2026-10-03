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
      const sectionnumber=attr(section,'data-section')===null ? null:Number(attr(section,'data-section'));
      sections.push({course_id,section_id,parent_section_id:parent ? id(attr(parent,'data-sectionid') ?? attr(parent,'data-section-id')) ?? attr(parent,'id'):null,number:sectionnumber,sectionnumber,name:heading ? plainText(heading):null,collapsed:hasClass(section,'collapsed') || attr(section,'aria-expanded')==='false'});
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
      objects.push({course_id,section_id:section ? id(attr(section,'data-sectionid') ?? attr(section,'data-section-id')) ?? attr(section,'id'):null,sectionnumber:attr(section,'data-section')===null ? null:Number(attr(section,'data-section')),object_ref:cmid ? ref(scope,course_id,'course_module',cmid):null,cmid,module_instance_id:id(attr(activity,'data-instanceid') ?? attr(activity,'data-module-instance-id')),module_type,name:label ? plainText(label):'Unknown activity',access_restrictions:restriction ? plainText(restriction):null,url:link});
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

const TIMELINE = 'core_course_get_enrolled_courses_by_timeline_classification';
const STATE = 'core_courseformat_get_state';
const catalogModules = new Set(['resource','label','assign','page','book','folder','url','forum']);
const moduleGap = object => !catalogModules.has(object.module_type) ? {name:`module:${object.course_id}:${object.cmid ?? object.name}`,status:object.module_type==='lti' ? 'external_handoff':'not_checked'} : null;
const integer = value => Number.isSafeInteger(value) && value>=0 ? value:null;
const taskName = task => task.kind==='timeline' ? `timeline:${task.offset}` : task.kind==='state' ? `course:${task.course.course_id}:state` : task.url;
const record = (type,item) => ({type,item});

function timelineCourse(course,scope,base) {
  const course_id=id(String(course?.id));
  if(!course_id) throw new TypeError('Invalid enrolled course ID');
  const url=safeLink(course.viewurl,base) ?? new URL(`course/view.php?id=${course_id}`,base).href;
  // IDs are discovery results, never a speculative scan. Only the bound site
  // can supply the course HTML fallback; external links stay metadata.
  return {course_id,object_ref:ref(scope,course_id,'course',course_id),code:course.shortname || null,name:course.fullname || null,term:course.term || null,campus:course.campus || null,aliases:Array.isArray(course.aliases) ? course.aliases.filter(a=>typeof a==='string' && a.trim()):[],url};
}
function parseState(payload,course,scope,base) {
  const state=typeof payload==='string' ? JSON.parse(payload):payload;
  if(!state || typeof state!=='object' || Array.isArray(state) || !Array.isArray(state.section) || !Array.isArray(state.cm)) throw new TypeError('Invalid course state');
  const sectionIds=new Set();const cmIds=new Set();const gaps=[];
  const relationGap=(kind,object_id,reason)=>({name:`${kind}:${course.course_id}:${object_id}:${reason}`,status:'not_checked',reason});
  const sections=state.section.map(section=>{
    const section_id=id(String(section?.id));
    if(!section_id || sectionIds.has(section_id)) throw new TypeError('Invalid section ID');
    sectionIds.add(section_id);
    const sectionnumber=integer(section.sectionnumber ?? section.number);
    return {course_id:course.course_id,section_id,parent_section_id:id(String(section.parentsectionid ?? section.parentid ?? section.parent_section_id)),sectionnumber,number:sectionnumber,name:section.title || section.name || null,collapsed:section.collapsed===true};
  });
  for(const section of sections) if(section.parent_section_id!==null && !sectionIds.has(section.parent_section_id)) gaps.push(relationGap('section',section.section_id,'parent_section_not_listed'));
  const objects=state.cm.map(cm=>{
    const cmid=id(String(cm?.id));
    if(!cmid || cmIds.has(cmid)) throw new TypeError('Invalid cm ID');
    cmIds.add(cmid);
    const section_id=id(String(cm.sectionid));
    const section_listed=sectionIds.has(section_id);
    if(!section_listed) gaps.push(relationGap('cm',cmid,'section_not_listed'));
    const parent=sections.find(s=>s.section_id===section_id);
    return {course_id:course.course_id,section_id,section_listed,sectionnumber:integer(cm.sectionnumber) ?? parent?.sectionnumber ?? null,object_ref:ref(scope,course.course_id,'course_module',cmid),cmid,
      // Moodle format state exposes cm.id, not the activity's instance ID.
      // module is the component short name; modname is its localized label.
      module_instance_id:id(String(cm.instance ?? cm.module_instance_id)),module_type:cm.module ?? cm.modname ?? null,module_label:cm.modname ?? null,name:cm.name || 'Unknown activity',
      access_restrictions:cm.uservisible===false || cm.hascmrestrictions===true ? {uservisible:cm.uservisible ?? null,hascmrestrictions:cm.hascmrestrictions ?? null}:null,
      url:safeLink(cm.url,base),anchor:cm.anchor ?? null,visible:cm.visible ?? null,stealth:cm.stealth ?? null,uservisible:cm.uservisible ?? null,hascmrestrictions:cm.hascmrestrictions ?? null,indent:cm.indent ?? null,groupmode:cm.groupmode ?? null,module:cm.module ?? null,plugin:cm.plugin ?? null};
  });
  // cmlist is a discovered membership list, not permission to fetch missing IDs.
  for(const section of state.section) if(Array.isArray(section.cmlist) && section.cmlist.some(cmid=>!cmIds.has(id(String(cmid))))) gaps.push(relationGap('section',id(String(section.id)),'cm_not_listed'));
  return {records:[...sections.map(s=>record('sections',s)),...objects.map(o=>record('objects',o))],follow:[],gaps:[...gaps,...objects.map(moduleGap).filter(Boolean)]};
}
function htmlRoute(raw,base) {
  const url=new URL(raw);const root=new URL(base);
  if(url.origin!==root.origin || !url.pathname.startsWith(root.pathname)) return null;
  const path=url.pathname.slice(root.pathname.length);
  const table={'my/courses.php':['catalog',['page']],'course/view.php':['course',['id','section']],'course/section.php':['section',['id']]};
  const route=table[path];if(!route || [...url.searchParams.keys()].some(key=>!route[1].includes(key))) return null;
  const args={};
  for(const [key,value] of url.searchParams) {
    if(Object.hasOwn(args,key) || !/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value)<(key==='page'?0:1)) return null;
    args[key]=Number(value);
  }
  if(route[0]!=='catalog' && !args.id) return null;
  return {route:route[0],args};
}

/** G1 port: ajax([{methodname,args}]) and read(namedRoute, declaredArgs).
 * Cursor binds the host site/account/entry URL. Cached rows, queued work and
 * accumulated coverage survive budget chunks. This is not a Core watermark.
 */
export async function listCatalog(transport, scope, cursor=null) {
  const request_id='g2-catalog';const startUrl=safeLink(scope?.url);
  if(!startUrl || !scope.site_ref || !scope.account_ref) return failure(request_id,'denied','invalid_host_scope');
  const entry=new URL(startUrl);
  if(!entry.pathname.endsWith('/my/courses.php')) return failure(request_id,'denied','invalid_host_scope');
  const base=new URL('../',entry).href;
  if(!htmlRoute(startUrl,base)) return failure(request_id,'denied','invalid_host_scope');
  const binding={site_ref:scope.site_ref,account_ref:scope.account_ref,url:startUrl};
  if(cursor && JSON.stringify(cursor.binding)!==JSON.stringify(binding)) return failure(request_id,'denied','cursor_scope_mismatch');
  if(cursor && (cursor.version!==2 || !Array.isArray(cursor.pending) || !Array.isArray(cursor.entries) || !Array.isArray(cursor.emitted) || !Array.isArray(cursor.visited))) return failure(request_id,'denied','invalid_cursor');
  const pending=cursor ? structuredClone(cursor.pending):[{kind:typeof transport.ajax==='function' ? 'timeline':'html',offset:0,url:startUrl,course:null}];
  const entries=structuredClone(cursor?.entries ?? []);const visited=new Set(cursor?.visited ?? []);const emitted=new Set(cursor?.emitted ?? []);
  let htmlFallback=cursor?.htmlFallback ?? typeof transport.ajax!=='function';
  const data={scope:binding,courses:[],sections:[],objects:[],coverage:null,cursor:null};
  const evidence=[];const transient=[];const started=performance.now();let pages=0;let items=0;
  const maxPages=transport.policy?.max_pages ?? 100;const maxItems=transport.policy?.max_items ?? 10000;const maxMs=transport.policy?.max_duration_ms ?? 30000;
  const add=entry=>{const previous=entries.find(e=>e.name===entry.name);if(!previous) entries.push(entry);};
  const save=()=>({version:2,binding,url:pending[0].url,pending:structuredClone(pending),entries:structuredClone(entries),visited:[...visited],emitted:[...emitted],htmlFallback});
  const pause=(name,status)=>{transient.push({name,status});data.cursor=save();};
  const timeExceeded=()=>performance.now()-started>=maxMs;
  while(pending.length) {
    const task=pending[0];const name=taskName(task);
    if(items>=maxItems || timeExceeded() || (!task.parsed && pages>=maxPages)) {pause(`remaining:${name}`,'budget_exceeded');break;}
    if(!task.parsed) {
      if(visited.has(name)) {add({name:`loop:${name}`,status:'parse_failed'});pending.shift();continue;}
      let response;
      if(task.kind==='html') {
        const named=htmlRoute(task.url,base);
        if(!named) {add({name,status:new URL(task.url).origin!==entry.origin ? 'external_handoff':'not_checked'});pending.shift();continue;}
        try {response=GatewayResult(await transport.read(named.route,named.args));} catch {response=failure(request_id,'unavailable','transport_read_failed');}
      } else {
        const call=task.kind==='timeline' ? {methodname:TIMELINE,args:{classification:'all',offset:task.offset,limit:0,sort:'fullname'}} : {methodname:STATE,args:{courseid:task.course.course_id}};
        try {
          const replies=await transport.ajax([call]);
          if(!Array.isArray(replies) || replies.length!==1) throw new TypeError('Invalid AJAX batch');
          response=GatewayResult(replies[0]);
        } catch {response=failure(request_id,'unavailable','transport_read_failed');}
      }
      pages++;
      if(timeExceeded()) {pause(`remaining:${name}`,'budget_exceeded');break;}
      if(response.outcome!=='ok') {
        const inaccessible=['denied','login_required'].includes(response.outcome);
        if(!inaccessible && response.outcome==='unavailable' && task.kind==='timeline' && task.offset===0) {
          // The legacy dashboard is a best-effort fallback, never proof of a
          // complete Moodle 4.x catalog, even if it contains no course cards.
          htmlFallback=true;pending[0]={kind:'html',url:startUrl,course:null};continue;
        }
        if(task.kind==='state') {
          add({name,status:inaccessible ? 'inaccessible':'not_checked'});
          pending.shift();
          if(!inaccessible && response.outcome==='unavailable') pending.unshift({kind:'html',url:task.course.url,course:task.course});
          continue;
        }
        pause(name,inaccessible ? 'inaccessible':'not_checked');break;
      }
      evidence.push(...response.evidence);
      try {
        let parsed;
        if(task.kind==='timeline') {
          const payload=response.data;
          if(!payload || !Array.isArray(payload.courses) || !(payload.nextoffset===-1 || integer(payload.nextoffset)!==null)) throw new TypeError('Invalid timeline page');
          const courses=payload.courses.map(c=>timelineCourse(c,scope,base));
          const follow=courses.filter(c=>!emitted.has(identity('courses',c))).map(course=>({kind:'state',course,url:course.url}));
          if(courses.length && payload.nextoffset>task.offset) follow.push({kind:'timeline',offset:payload.nextoffset,url:startUrl,course:null});
          parsed={records:courses.map(c=>record('courses',c)),follow,gaps:[]};
        } else if(task.kind==='state') parsed=parseState(response.data,task.course,scope,base);
        else {
          const payload=response.data;const url=safeLink(payload?.url) ?? task.url;
          if(new URL(url).origin!==entry.origin || typeof payload?.html!=='string') throw new TypeError('Invalid HTML response');
          parsed=parseCatalog(payload.html,url,scope,task.course);
          if(!parsed.recognized) throw new TypeError('Unknown HTML layout');
          parsed.follow=parsed.follow.map(next=>({kind:'html',url:next.url,course:next.course}));
          parsed.gaps=parsed.records.filter(r=>r.type==='objects').map(r=>moduleGap(r.item)).filter(Boolean);
        }
        task.parsed=parsed;task.position=0;
      } catch {
        add({name,status:'parse_failed'});visited.add(name);pending.shift();continue;
      }
    }
    const parsed=task.parsed;
    for(;task.position<parsed.records.length;task.position++) {
      const {type,item}=parsed.records[task.position];const key=identity(type,item);
      if(emitted.has(key)) continue;
      if(items>=maxItems || timeExceeded()) break;
      data[type].push(item);emitted.add(key);items++;
    }
    if(task.position<parsed.records.length) {pause(`remaining:${name}`,'budget_exceeded');break;}
    add({name,status:'fetched'});parsed.gaps.forEach(add);visited.add(name);pending.shift();
    for(const next of [...parsed.follow].reverse()) if(!pending.some(p=>taskName(p)===taskName(next))) pending.unshift(next);
  }
  const all=[...entries,...transient];
  if(htmlFallback) all.push({name:'catalog:html-fallback',status:'not_checked'});
  data.coverage=coverage('all enrolled timeline courses and discovered Moodle course-format modules',all);
  // Gateway v1 gaps are strictly {name,status}; retain diagnostic reasons in
  // catalog coverage and in each relation gap's stable name.
  const gaps=all.filter(e=>!['fetched','explicitly_absent'].includes(e.status)).map(({name,status})=>({name,status}));
  if(!gaps.length && !emitted.size) return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id,outcome:'empty',data:[],coverage_gaps:[],evidence,error:null});
  return result(request_id,data,gaps,evidence);
}

const normalized = value => (value ?? '').toLowerCase().replace(/\s+/g,' ').trim();
const assessmentText = value => normalized(value).replace(/[()]/g,' ').replace(/\s+/g,' ').trim();
const assessmentTwo = /\b(?:a\s*2|assignment\s*2|assessment\s*(?:task\s*)?2)\b/;
function courseMatch(course,query) {
  const q=normalized(query);
  const fields=[course.code,course.name,course.term,course.campus,...course.aliases].map(normalized);
  const codes=[course.code,course.name].flatMap(field=>normalized(field).match(/\b[a-z]{3}\d{4}\b/g) ?? []);
  return !q || q.split(' ').every(token=>{
    // A numeric code is an alias of the complete numeric suffix, never a
    // substring of a different course such as MGM13782 or MGM37820.
    if(/^\d+$/.test(token)) return /^\d{4}$/.test(token) && codes.some(code=>code.slice(-4)===token);
    if(/^[a-z]{3}\d{4}$/.test(token)) return codes.includes(token);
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
  const text=assessmentText(query);const match=text.match(assessmentTwo);
  const part=match ? text.match(/\bpart\s+([a-z])\b/):null;
  let courseQuery=match ? text.replace(match[0],'').trim():query;
  if(part) courseQuery=courseQuery.replace(part[0],'').trim();
  const courses=index.courses.filter(c=>(scope.course_id==null || String(c.course_id)===String(scope.course_id)) && (scope.term==null || normalized(c.term)===normalized(scope.term)) && (scope.campus==null || normalized(c.campus)===normalized(scope.campus)) && courseMatch(c,courseQuery));
  const candidates=match ? index.objects.filter(o=>courses.some(c=>c.course_id===o.course_id) && ['assign','lti'].includes(o.module_type) && assessmentTwo.test(assessmentText(o.name)) && (!part || normalized(o.name).match(/\bpart\s+([a-z])\b/)?.[1]===part[1])):courses;
  const components=match && courses.length===1 && candidates.length>1 ? candidates:[];
  const complete=index.coverage?.complete_within_scope===true;
  const gaps=[...sourceGaps]; if(!complete && !gaps.length) gaps.push({name:'catalog-unchecked',status:'not_checked'});
  if(!candidates.length && !gaps.length) return empty();
  const unique=courses.length===1 && candidates.length===1 && (!match || complete);
  const data={resolution:!candidates.length ? 'not_found':components.length ? 'components':unique ? 'resolved':'ambiguous',object_ref:unique ? candidates[0].object_ref:null,candidates,components};
  return result(request_id,data,gaps);
}
