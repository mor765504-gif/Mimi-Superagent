/** G3 uses G0 Bundle/EvidenceRef, not an independent cross-line contract.
 * Inject G2 via catalog={objects,complete_within_scope,coverage_gaps,readObject}.
 * readObject(transport,ObjectRef,{freshness,includePersonal}) -> GatewayResult;
 * data includes html,url,fetched_at,cmid,module_instance_id,dates,
 * introattachments/assets,children/related_refs,rubric_html,rubric_kind,
 * checked:{introattachments,rubric,dates,related,assets,children,personal},
 * personal:{submission,feedback,grade},conflicts. Missing checks are NOT absence.
 * catalog objects carry object_ref,url,title,relationships; association proof is
 * an observed link/context/activity_id/exact verified_title, never fuzzy names.
 * This is an injection profile pending I0's G1/G2 wiring, not a new protocol.
 */
import { parse, parseFragment, serialize } from 'parse5';
import { mkdir, writeFile, rename, rm, lstat, realpath } from 'node:fs/promises';
import { join, resolve, dirname } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { Bundle, ObjectRef, COVERAGE_STATUSES } from './contracts.mjs';
import { fetchAsset, storeWebSnapshot, credentialFreeUrl, readStagedEvidence } from './files.mjs';

const attr=(node,name)=>node.attrs?.find(a=>a.name===name)?.value;
const classes=node=>(attr(node,'class')??'').split(/\s+/);
const isClass=(node,name)=>classes(node).includes(name);
function walk(node,predicate,found=[]) { if(predicate(node))found.push(node); for(const child of node.childNodes??[])walk(child,predicate,found); return found; }
function text(node) { if(node.nodeName==='#text')return node.value; if(['script','style'].includes(node.tagName))return ''; return (node.childNodes??[]).map(text).join(['td','th','p','div','tr','li','br'].includes(node.tagName)?' ':''); }
const cleanText=node=>text(node).replace(/\s+/g,' ').trim();
const htmlOf=node=>serialize({nodeName:'#document-fragment',childNodes:[node]});
const positive=value=>/^[1-9]\d*$/.test(String(value))&&Number.isSafeInteger(Number(value))?Number(value):null;
// Keep only unchanged, builder-produced cmid artifacts exportable in-process.
// The wire contract records the unresolved instance explicitly; no fake ID.
const unresolvedBundles=new WeakMap();
const identity=ref=>JSON.stringify([ref.site_ref,ref.account_ref,ref.course_id,ref.kind,String(ref.object_id)]);
const same=(a,b)=>a&&b&&identity(a)===identity(b);
function inScope(ref,assignment) { ObjectRef(ref); if(ref.site_ref!==assignment.site_ref||ref.account_ref!==assignment.account_ref||ref.course_id!==assignment.course_id)throw new TypeError('cross-account/course object refused'); }
function personalPart(node) {
  return attr(node,'data-personal')??(isClass(node,'submissionstatustable')?'submission':isClass(node,'feedbacktable')?'feedback':null);
}
function omitPersonalHtml(html) {
  const doc=parseFragment(html);let changed=false;
  for(const node of walk(doc,n=>personalPart(n)!==null))if(node.parentNode){node.parentNode.childNodes=node.parentNode.childNodes.filter(child=>child!==node);changed=true;}
  return changed?serialize(doc):html;
}
function rubricContainers(doc) {
  const containers=walk(doc,n=>['table','div'].includes(n.tagName)&&(['rubric','markingguide','gradingform_rubric','gradingform_markingguide','gradingform_rubric_ranges','gradingform_rubric_ranges-description'].some(c=>isClass(n,c))||['rubric-rubricranges','rubricranges-criteria'].includes(attr(n,'id'))));
  return {containers,roots:containers.filter(node=>!containers.some(other=>other!==node&&walk(other,n=>n===node).length))};
}
function observedRubric(data,html) {
  if(data.rubric_html)return {html:data.rubric_html,kind:data.rubric_kind??'rubric'};
  const {containers,roots}=rubricContainers(parseFragment(html));
  return roots.length?{html:roots.map(htmlOf).join('\n'),kind:data.rubric_kind??(containers.some(n=>attr(n,'id')==='rubricranges-criteria'||isClass(n,'gradingform_rubric_ranges'))?'rubric_ranges':roots.some(n=>isClass(n,'markingguide')||isClass(n,'gradingform_markingguide'))?'marking_guide':'rubric')}:null;
}
const selectionClass=name=>['selected','checked','chosen'].includes(name);
function personalRubricNode(node) {
  if(personalPart(node)!==null||['input','textarea','select','button'].includes(node.tagName)||['awardedscore','awarded-score','personal-score','gradinggrade','grade','feedback'].some(c=>isClass(node,c)))return true;
  if(!['remark','remarktext'].some(c=>isClass(node,c)))return false;
  // Static notes inside a level are teacher descriptors. Criterion remarks in
  // a graded form, or editable remarks anywhere, belong to student feedback.
  if(walk(node,n=>['input','textarea','select'].includes(n.tagName)).length)return true;
  for(let parent=node.parentNode;parent;parent=parent.parentNode)if(isClass(parent,'level'))return false;
  return true;
}
function teacherRubric(html) {
  const doc=parseFragment(html);
  const graded=walk(doc,node=>classes(node).some(selectionClass)||node.attrs?.some(a=>['checked','data-selected','data-awarded-score'].includes(a.name)||['aria-selected','aria-checked'].includes(a.name)&&a.value==='true')||personalPart(node)!==null||['input','textarea','select'].includes(node.tagName)||['awardedscore','awarded-score','personal-score','gradinggrade','grade','feedback'].some(c=>isClass(node,c))).length>0;
  if(!graded)return {html,graded:false};
  for(const node of walk(doc,personalRubricNode))if(node.parentNode)node.parentNode.childNodes=node.parentNode.childNodes.filter(child=>child!==node);
  for(const node of walk(doc,n=>!!n.attrs)) {
    node.attrs=node.attrs.filter(a=>!['checked','aria-selected','aria-checked','data-selected','data-awarded-score'].includes(a.name));
    const cls=node.attrs.find(a=>a.name==='class');if(cls)cls.value=cls.value.split(/\s+/).filter(c=>!selectionClass(c)).join(' ');
  }
  return {html:serialize(doc),graded:true};
}

function localDate(raw) {
  const months=['january','february','march','april','may','june','july','august','september','october','november','december'];
  const match=raw.match(/\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4}),?\s+(\d{1,2}):(\d{2})\s*(AM|PM)?\b/i);
  if(!match)return null;
  const month=months.indexOf(match[2].toLowerCase()),year=Number(match[3]),day=Number(match[1]),minute=Number(match[5]);
  let hour=Number(match[4]);
  if(month<0||minute>59||hour>(match[6]?12:23)||match[6]&&hour<1)return null;
  if(match[6])hour=hour%12+(match[6].toUpperCase()==='PM'?12:0);
  const check=new Date(Date.UTC(year,month,day));
  if(check.getUTCFullYear()!==year||check.getUTCMonth()!==month||check.getUTCDate()!==day)return null;
  const pad=value=>String(value).padStart(2,'0');
  return `${year}-${pad(month+1)}-${pad(day)}T${pad(hour)}:${pad(minute)}:00`;
}
function assignmentPage(data,reference) {
  const doc=parseFragment(data.html??''),intro=walk(doc,n=>attr(n,'id')==='intro'&&isClass(n,'activity-description'))[0];
  const dateBlocks=walk(doc,n=>isClass(n,'activity-dates'));
  const ids=walk(doc,n=>attr(n,'data-assignmentid')!==undefined).map(n=>positive(attr(n,'data-assignmentid'))).filter(Boolean);
  // Form id is an instance only on a POST assignment form, never a GET view id
  // or another plugin's form. The URL's id is exclusively the course module.
  for(const form of walk(doc,n=>n.tagName==='form'&&(attr(n,'method')??'').toLowerCase()==='post')) {
    let url;try{url=new URL(attr(form,'action')??data.url,data.url);}catch{continue;}
    if(!url.pathname.endsWith('/mod/assign/view.php')||url.origin!==new URL(data.url).origin)continue;
    for(const input of walk(form,n=>n.tagName==='input'&&attr(n,'name')==='id'&&(attr(n,'type')??'').toLowerCase()==='hidden')) {
      const id=positive(attr(input,'value')),cmid=positive(data.cmid)??(reference.kind==='course_module'?positive(reference.object_id):null);
      if(id&&id!==cmid)ids.push(id);
    }
  }
  const declared=positive(data.module_instance_id);if(declared)ids.push(declared);
  if(reference.kind==='assignment')ids.push(positive(reference.object_id));
  const unique=[...new Set(ids.filter(Boolean))],module_instance_id=unique.length===1?unique[0]:null;
  const conflicts=[...(data.conflicts??[])];
  if(unique.length>1)conflicts.push({reason:'module_instance_id_conflict',observed_ids:unique});
  const dates={...data.dates};
  for(const block of dateBlocks)for(const label of walk(block,n=>['strong','b'].includes(n.tagName))) {
    const key=/^opened?\s*:/i.test(cleanText(label))?'open':/^due\s*:/i.test(cleanText(label))?'due':/^cut[ -]?off(?: date)?\s*:/i.test(cleanText(label))?'cutoff':null;
    if(!key)continue;
    const raw=cleanText(label.parentNode),dateTime=walk(label.parentNode,n=>n.tagName==='time'&&attr(n,'datetime'))[0];
    const explicit=dateTime?attr(dateTime,'datetime'):null;
    // Locale wall-clock text is preserved, never assigned the host timezone.
    const zoned=explicit&&/(?:Z|[+-]\d\d:\d\d)$/.test(explicit)&&Number.isFinite(Date.parse(explicit));
    dates[key]={value:zoned?explicit:null,local_value:zoned?null:localDate(raw),source:raw,timezone:zoned?(explicit.endsWith('Z')?'UTC':explicit.slice(-6)):null};
  }
  const introattachments=intro?walk(intro,n=>isClass(n,'fileuploadsubmission')).flatMap(node=>observedLinks(htmlOf(node),data.url)).filter(link=>new URL(link.url).pathname.includes('/pluginfile.php/')).map(link=>({...link,source_ref:reference,cmid:data.cmid??(reference.kind==='course_module'?positive(reference.object_id):null),module_instance_id})):[];
  return {...data,module_instance_id,conflicts,dates,
    ...(intro?{intro_html:htmlOf(intro),introattachments:[...(data.introattachments??[]),...introattachments]}:{}),
    ...(dateBlocks.length?{dates_html:dateBlocks.map(htmlOf).join('\n')}:{}),
    checked:{...data.checked,...(intro?{introattachments:true,related:true}:{}),...(dateBlocks.length?{dates:true}:{})}};
}
function sanitizedHtml(html,teacherOnly=true) {
  // These credential attributes are presentation derivatives of the snapshot;
  // ordinary teacher HTML remains byte-identical. Never expose signed URLs.
  const doc=parseFragment(html); let changed=false;
  if(teacherOnly) {
    for(const node of rubricContainers(doc).roots) {
      const safe=teacherRubric(htmlOf(node));if(!safe.graded||!node.parentNode)continue;
      const parent=node.parentNode,replacements=parseFragment(safe.html).childNodes;
      for(const child of replacements)child.parentNode=parent;
      parent.childNodes.splice(parent.childNodes.indexOf(node),1,...replacements);changed=true;
    }
  }
  if(teacherOnly)for(const node of walk(doc,n=>personalPart(n)!==null)) {
    if(node.parentNode){node.parentNode.childNodes=node.parentNode.childNodes.filter(child=>child!==node);changed=true;}
  }
  for(const node of walk(doc,n=>!!n.attrs))for(const a of node.attrs) {
    if(['href','src','action','poster'].includes(a.name)) {
      try { const url=new URL(a.value); const stripped=credentialFreeUrl(a.value); if(stripped&&stripped!==url.href){a.value=stripped;changed=true;} } catch {
        if(a.value.includes('?')) { const url=new URL(a.value,'https://relative.invalid'),safe=new URL(credentialFreeUrl(url.href)); if(url.search!==safe.search||url.hash!==safe.hash){a.value=safe.pathname+safe.search;changed=true;} }
      }
    }
  }
  return changed?serialize(doc):html;
}
function observedLinks(html,url) {
  // Same src/class exclusion semantics as attendance_helpers.mjs
  // EXCLUDED_IMAGE_SRC / EXCLUDED_IMAGE_CLASS. Do not apply its size/header
  // heuristics here: even a small teacher content image remains an asset.
  const excludedImageClass=/\b(userpicture|icon|emoji|logo|avatar|smallicon|activityicon)\b/i;
  const excludedImageSrc=/\/(user\/icon|theme\/image\.php|pix\/|core\/emoji)|gravatar|\/f[123]\?rev/i;
  const doc=parseFragment(html), links=[];
  for(const node of walk(doc,n=>['a','img','source'].includes(n.tagName))) {
    const raw=attr(node,node.tagName==='a'?'href':'src'); if(!raw)continue;
    try { const target=new URL(raw,url); if(!['https:','http:'].includes(target.protocol))continue;
      if(node.tagName==='img'&&(excludedImageClass.test(attr(node,'class')??'')||excludedImageSrc.test(target.href)))continue;
      const name=attr(node,'download')||decodeURIComponent(target.pathname.split('/').at(-1));
      links.push({url:target.href,original_name:name,embedded:node.tagName!=='a'});
    }catch{}
  }
  return links;
}
function derivedRubric(html,kind) {
  const doc=parseFragment(html),tables=walk(doc,n=>n.tagName==='table');
  if(!tables.length)throw new TypeError('rubric has no observed table');
  const tableData=tables.map((table,index)=>({order:index,rows:walk(table,n=>n.tagName==='tr').map((row,rowIndex)=>({order:rowIndex,cells:(row.childNodes??[]).filter(n=>['td','th'].includes(n.tagName)).map((cell,column)=>({order:column,text:cleanText(cell),html:serialize(cell)}))}))}));
  const rangesTable=tables.find(n=>attr(n,'id')==='rubricranges-criteria');
  if(rangesTable)kind='rubric_ranges';
  const ownerTable=node=>{for(let p=node.parentNode;p;p=p.parentNode)if(p.tagName==='table')return p;return null;};
  // Every data row of the outer ranges table must parse, even if a malformed
  // criterion loses its class/id. Nested level rows are owned by other tables.
  let rows=rangesTable?walk(rangesTable,n=>n.tagName==='tr'&&ownerTable(n)===rangesTable&&(n.childNodes??[]).some(c=>c.tagName==='td')):walk(doc,n=>n.tagName==='tr'&&(attr(n,'data-criterion')!==undefined||isClass(n,'criterion')));
  if(!rows.length&&kind!=='rubric_ranges')rows=walk(tables[0],n=>n.tagName==='tr').filter(n=>walk(n,c=>isClass(c,'level')).length||kind==='marking_guide'&&(n.childNodes??[]).some(c=>c.tagName==='td'));
  const criteria=rows.map((row,order)=>{
    const cells=(row.childNodes??[]).filter(n=>['th','td'].includes(n.tagName));
    const description=cleanText(cells.find(c=>isClass(c,'description'))??cells[0]??row);
    let levels=walk(row,n=>isClass(n,'level'));
    if(kind==='rubric_ranges') {
      const table=walk(row,n=>n.tagName==='table'&&/-levels-table$/.test(attr(n,'id')??''))[0];
      if(!table)throw new TypeError('criterion has no levels table');
      const levelCells=walk(table,n=>n.tagName==='tr').flatMap(n=>(n.childNodes??[]).filter(c=>c.tagName==='td'));
      if(levels.length&&levelCells.length!==levels.length)throw new TypeError('criterion has unparsed level cells');
      levels=levels.length?levels:levelCells;
    }
    if(!levels.length&&kind==='marking_guide')levels=cells.slice(1);
    if(!description||!levels.length)throw new TypeError('criterion description/levels missing');
    return {order,description,remarks:walk(row,n=>isClass(n,'remark')||isClass(n,'remarktext')).map(cleanText),levels:levels.map((level,index)=>{
      const scores=walk(level,n=>isClass(n,'score'));
      const raw=attr(level,'data-score')??(scores.length?scores.map(cleanText).join(' '):null);
      const values=raw?.match(/-?\d+(?:\.\d+)?/g)?.map(Number)??[];
      let points=null,points_range=null;
      if(kind==='rubric_ranges') {
        // A hyphen separating positive endpoints is not a negative sign.
        const match=raw?.match(/^\s*(?:points?\s*:?\s*)?(-?\d+(?:\.\d+)?)\s*(?:[–—-]|to)\s*(-?\d+(?:\.\d+)?)\s*(?:points?)?\s*$/i);
        if(match) {
          const first=Number(match[1]),second=Number(match[2]);
          if(!Number.isFinite(first)||!Number.isFinite(second))throw new TypeError('nonfinite score interval');
          points_range={min:Math.min(first,second),max:Math.max(first,second)};
        }else {
          // A single numeric score is supported, but a broken interval must
          // never become a single score by ignoring its missing endpoint.
          const single=raw?.match(/^\s*(?:points?\s*:?\s*)?(-?\d+(?:\.\d+)?)\s*(?:points?)?\s*$/i);
          if(!single||!Number.isFinite(Number(single[1])))throw new TypeError('unparseable score interval');
          points=Number(single[1]);
        }
      }else {
        if(values.length!==1&&!(kind==='marking_guide'&&raw===null))throw new TypeError('unparseable score');
        points=values[0]??null;
      }
      const definition=walk(level,n=>isClass(n,'description')||isClass(n,'definition'))[0];
      const content=parseFragment(htmlOf(level));
      for(const score of walk(content,n=>isClass(n,'score')))if(score.parentNode)score.parentNode.childNodes=score.parentNode.childNodes.filter(n=>n!==score);
      const levelDescription=cleanText(definition??(kind==='marking_guide'?level:content));
      if(!levelDescription)throw new TypeError('level description missing');
      return {order:index,description:levelDescription,points,points_range,score_source:raw,...(kind==='rubric_ranges'?{raw}:{}),remarks:walk(level,n=>isClass(n,'remark')||isClass(n,'remarktext')).map(cleanText)};
    })};
  });
  if(!criteria.length)throw new TypeError('rubric/guide criteria could not be parsed');
  return {kind,criteria,tables:tableData,parser_version:'g3/parse5-v1'};
}
function relation(object,assignment,assignmentHtml,assignmentUrl) {
  if(observedLinks(assignmentHtml,assignmentUrl).some(link=>credentialFreeUrl(link.url)===credentialFreeUrl(object.url)))return {type:'link',evidence:credentialFreeUrl(object.url)};
  for(const proof of object.relationships??[]) {
    if(!same(proof.assignment_ref,assignment))continue;
    if(proof.type==='link'&&credentialFreeUrl(proof.evidence)===credentialFreeUrl(object.url)&&credentialFreeUrl(object.url))return proof;
    if(proof.type==='activity_id'&&String(proof.evidence)===String(assignment.object_id))return proof;
    if(proof.type==='context'&&typeof proof.evidence==='string'&&proof.evidence.trim())return proof;
    if(proof.type==='verified_title'&&proof.evidence?.verified===true&&proof.evidence.title===object.title&&typeof object.title==='string'&&object.title.trim())return proof;
  }
  return null;
}
export function serializableSafe(value) {
  if(Array.isArray(value))return value.map(serializableSafe);
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,k==='site_ref'?v:serializableSafe(v)]));
  if(typeof value==='string'&&/^https?:\/\//i.test(value))return credentialFreeUrl(value);
  return value;
}
export async function buildAssignmentBundle(transport,catalog,assignmentRef,{freshness='refresh',includePersonal=false,limits={},staging}={}) {
  const assignment=ObjectRef(assignmentRef);
  if(!['assignment','course_module'].includes(assignment.kind))throw new TypeError('assign reference required');
  if(assignment.kind==='course_module') {
    const matches=(catalog.objects??[]).filter(object=>same(object.object_ref,assignment));
    if(matches.length!==1||matches[0].module_type!=='assign')throw new TypeError('catalog-verified assign course module required');
  }
  const components=[], evidence_refs=[], attachments=[], notices=[], missing=[], conflicts=[],seen=new Set(),assetSeen=new Set();
  let rubric=null,objectsRead=0;
  const maxObjects=limits.maxObjects??256; if(!Number.isSafeInteger(maxObjects)||maxObjects<1)throw new TypeError('invalid object budget');
  function add(name,status,data=null,refs=[]) {
    if(!COVERAGE_STATUSES.includes(status))throw new TypeError('invalid component status');
    if(components.some(c=>c.name===name))throw new TypeError('duplicate source component');
    const component={name,status,data:serializableSafe(data),evidence_refs:refs};components.push(component);
    for(const e of refs)if(!evidence_refs.some(x=>x.blob_ref===e.blob_ref))evidence_refs.push(e);
    if(name!=='module_instance_id_unresolved'&&!['fetched','explicitly_absent'].includes(status))missing.push({name,status});
    return component;
  }
  async function snapshot(name,source,html) {
    if(typeof html!=='string'||!html.trim())return add(name,'parse_failed');
    const safe=sanitizedHtml(html,!name.startsWith('personal:')), evidence=await storeWebSnapshot(staging,source,safe,limits);
    return evidence.sha256?add(name,'fetched',{html:safe,text:cleanText(parse(safe)),kind:'web_snapshot'},[evidence]):add(name,evidence.status,{reason:evidence.reason});
  }
  async function collectRubric(data,ref,name,fullHtml) {
    const observed=observedRubric(data,fullHtml);if(!observed)return false;
    const teacher=teacherRubric(observed.html);
    const component=await snapshot(name,source(ref,data),teacher.html);
    if(includePersonal&&same(ref,assignment)&&teacher.graded)await snapshot('personal:rubric',source(ref,data),observed.html);
    if(component.status==='fetched') {
      try {
        const parsed=derivedRubric(component.data.html,observed.kind);component.data.derived=parsed;
        const forms=[...(rubric?.forms??[]),{...parsed,source_ref:ref,evidence_refs:component.evidence_refs}];
        rubric={kind:forms.every(f=>f.kind===parsed.kind)?parsed.kind:'mixed',criteria:forms.flatMap(f=>f.criteria),tables:forms.flatMap(f=>f.tables),forms,parser_version:'g3/parse5-v1'};
      }catch{component.status='parse_failed';missing.push({name,status:'parse_failed'});}
    }
    return true;
  }
  async function assets(items,prefix,sourceRef) {
    for(const item of items??[]) {
      const asset={...item,source_ref:item.source_ref??sourceRef};
      try { inScope(asset.source_ref,assignment); }catch{add(`${prefix}:asset:${assetSeen.size}`,'inaccessible',{reason:'cross-account/course asset refused'});continue;}
      const key=(prefix.startsWith('personal:')?'personal|':'teacher|')+asset.url;
      if(assetSeen.has(key))continue;assetSeen.add(key);
      const result=await fetchAsset(transport,asset,limits,staging), name=`${prefix}:asset:${assetSeen.size}`;
      if(result.sha256){if(!prefix.startsWith('personal:'))attachments.push(result);add(name,'fetched',{original_name:result.original_name,url:result.url},[result]);}
      else add(name,result.status,result);
    }
  }
  function absentOrUnchecked(name,checked,refs) { add(name,checked?'explicitly_absent':'not_checked',null,[]); }
  async function read(ref,name) {
    try {inScope(ref,assignment);}catch {add(name,'inaccessible',{reason:'cross-account/course reference refused'});return null;}
    if(objectsRead>=maxObjects){add(name,'budget_exceeded');return null;}objectsRead++;
    if(typeof catalog.readObject!=='function'){add(name,'not_checked');return null;}
    let result;
    try {result=await catalog.readObject(transport,ref,{freshness,includePersonal:includePersonal&&same(ref,assignment)});}catch{add(name,'inaccessible');return null;}
    if(!['ok','partial'].includes(result.outcome)||!result.data){add(name,result.outcome==='unavailable'?'external_handoff':'inaccessible');return null;}
    if(result.outcome==='partial'){add(`${name}:reader_coverage`,'not_checked',{gaps:result.coverage_gaps??[]});}
    return result.data;
  }
  function source(ref,data) {return {source_ref:ref,url:data.url??null,cmid:data.cmid??null,module_instance_id:data.module_instance_id??null,fetched_at:data.fetched_at??new Date().toISOString()};}
  const rawMain=await read(assignment,'body');
  const main=rawMain?assignmentPage(rawMain,assignment):null;
  const resolvedAssignment=main?.module_instance_id?ObjectRef({...assignment,kind:'assignment',object_id:main.module_instance_id}):assignment;
  const catalogComplete=catalog.complete_within_scope===true&&!(catalog.coverage_gaps?.length);
  // The main snapshot is the observed evidence for discovery assertions; there
  // is no fabricated MaterialRef for an empty directory or an unvisited source.
  if(main) {
    // Rubrics can be nested inside the otherwise personal submission table.
    // Extract and strip student grading before any teacher-page cleanup.
    const rubricObserved=await collectRubric(main,assignment,'rubric',main.html??'');
    const body=await snapshot('body',source(assignment,main),main.intro_html??main.html);
    const refs=body.evidence_refs;
    if(!main.module_instance_id)add('module_instance_id_unresolved',refs.length?'fetched':'not_checked',{informational:true,cmid:main.cmid??(assignment.kind==='course_module'?positive(assignment.object_id):null),module_instance_id:null},refs);
    add('catalog',catalogComplete&&refs.length?'fetched':'not_checked',{scope:'discovered course publishing entrances',gaps:catalog.coverage_gaps??[]},catalogComplete?refs:[]);
    const dates=Object.fromEntries(['open','due','cutoff'].map(key=>{
      const value=main.dates?.[key];return [key,{value:value?.value??null,...(value&&Object.hasOwn(value,'local_value')?{local_value:value.local_value}:{}),source:value?.source??null,timezone:value?.timezone??null}];
    }));
    const dateSnapshot=main.dates_html?await snapshot('activity_dates',source(assignment,main),main.dates_html):null;
    const dateRefs=dateSnapshot?dateSnapshot.evidence_refs:refs;
    add('dates',main.checked?.dates&&dateRefs.length?'fetched':'not_checked',dates,main.checked?.dates?dateRefs:[]);
    if(main.introattachments?.length)await assets(main.introattachments,'introattachment',assignment);
    else absentOrUnchecked('introattachments',main.checked?.introattachments);
    const teacherHtml=sanitizedHtml(main.intro_html??main.html??'');
    if(!rubricObserved)absentOrUnchecked('rubric',main.checked?.rubric);
    conflicts.push(...(main.conflicts??[]));
    const objects=catalog.objects??[];
    const queue=[],cached=new Map();let relatedChecked=main.checked?.related===true;
    for(const object of objects) {
      const proof=relation(object,assignment,teacherHtml,main.url)??relation(object,resolvedAssignment,teacherHtml,main.url);
      if(proof)queue.push({...object,proof});
      else if((object.relationships??[]).some(p=>same(p.assignment_ref,assignment)))add(`unresolved_relation:${identity(object.object_ref)}`,'not_checked');
    }
    for(const linked of main.related_refs??[])queue.push({object_ref:linked,proof:{type:'activity_id',evidence:assignment.object_id}});
    const assignmentObject=objects.find(o=>same(o.object_ref,assignment)||same(o.object_ref,resolvedAssignment)||o.module_type==='assign'&&String(o.cmid)===String(main.cmid));
    // Section membership selects candidates to inspect, never proves relation.
    const assessmentSections=new Set((catalog.sections??[]).filter(s=>String(s.course_id)===String(assignment.course_id)&&/\bassessment(?:s)?\b/i.test(s.name??'')).map(s=>String(s.section_id)));
    const candidates=objects.filter(o=>o.object_ref&&o.object_ref.site_ref===assignment.site_ref&&o.object_ref.account_ref===assignment.account_ref&&String(o.object_ref.course_id)===String(assignment.course_id)&&!same(o.object_ref,assignment)&&!same(o.object_ref,resolvedAssignment)&&o.module_type!=='assign'&&o.section_id!=null&&(assignmentObject?.section_id!=null&&String(o.section_id)===String(assignmentObject.section_id)||assessmentSections.has(String(o.section_id)))&&(['forum','page','book','folder','resource','url'].includes(o.module_type)||['forum_post','notice','faq'].includes(o.object_ref.kind)));
    let discoverySucceeded=true;
    for(const object of candidates) {
      if(queue.some(o=>same(o.object_ref,object.object_ref)))continue;
      const name=`related_check:${identity(object.object_ref)}`,data=await read(object.object_ref,name);
      if(!data||typeof data.html!=='string'||!data.html.trim()){discoverySucceeded=false;if(data)add(name,'parse_failed');continue;}
      cached.set(identity(object.object_ref),data);
      if(data.checked?.related===false)discoverySucceeded=false;
      const doc=parseFragment(data.html),root=walk(doc,n=>attr(n,'id')==='region-main')[0]??doc;
      for(const node of walk(root,n=>['nav','header','footer'].includes(n.tagName)||isClass(n,'breadcrumb')))if(node.parentNode)node.parentNode.childNodes=node.parentNode.childNodes.filter(c=>c!==node);
      const content=sanitizedHtml(serialize(root));
      const linked=observedLinks(content,data.url??object.url).find(l=>credentialFreeUrl(l.url)===credentialFreeUrl(main.url));
      if(linked)queue.push({...object,proof:{type:'link',evidence:credentialFreeUrl(linked.url)}});
      else {
        const title=(assignmentObject?.name??assignmentObject?.title??'').trim();
        const escaped=title.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
        // A verified full activity title in an explicit body reference is proof;
        // the candidate's name/heading and fuzzy A2 aliases are never proof.
        const bodyNodes=walk(parseFragment(content),n=>['posting','post-content-container','mod_page','book_content'].some(c=>isClass(n,c)));
        const bodyText=cleanText(bodyNodes.length?{childNodes:bodyNodes}:parseFragment(content));
        const referencePrefix='\\b(?:for|regarding|about|refers? to|changes? to|applies to)\\s+["\'“]?';
        if(title&&new RegExp(`${referencePrefix}${escaped}(?![\\p{L}\\p{N}])`,'iu').test(bodyText))queue.push({...object,proof:{type:'verified_title',evidence:{verified:true,title,source_url:credentialFreeUrl(data.url??object.url)}}});
        else if(new RegExp(`${referencePrefix}(?:a\\s*2|(?:assignment|assessment)\\s*2)(?![\\p{L}\\p{N}])`,'iu').test(bodyText)) {
          const assessmentTwo=/\b(?:a\s*2|(?:assignment|assessment)\s*2)\b/i;
          const matches=objects.filter(o=>o.module_type==='assign'&&o.object_ref?.site_ref===assignment.site_ref&&o.object_ref?.account_ref===assignment.account_ref&&String(o.object_ref?.course_id)===String(assignment.course_id)&&assessmentTwo.test(o.name??o.title??''));
          if(matches.length===1&&matches[0]===assignmentObject)queue.push({...object,proof:{type:'context',evidence:'Explicit A2 body reference to the unique catalog assessment in this course',source_url:credentialFreeUrl(data.url??object.url)}});
          else discoverySucceeded=false;
        }
      }
    }
    relatedChecked=relatedChecked||assignmentObject?.section_id!=null;
    const discoveryComplete=relatedChecked&&catalogComplete&&discoverySucceeded&&refs.length>0;
    if(discoveryComplete&&!queue.length)add('related_discovery','explicitly_absent');
    else add('related_discovery',discoveryComplete?'fetched':'not_checked',{observed_related_count:queue.length,checked_candidates:candidates.length},discoveryComplete?refs:[]);
    async function collectBodyAssets(data,prefix,ref) {
      const listed=data.assets??[], found=[];
      for(const link of observedLinks(prefix.startsWith('personal:')?(data.html??''):omitPersonalHtml(data.html??''),data.url)) {
        if(objects.some(o=>credentialFreeUrl(o.url)===credentialFreeUrl(link.url)))continue;
        if((data.documents??[]).some(d=>credentialFreeUrl(d.url)===credentialFreeUrl(link.url)))continue;
        if(listed.some(a=>a.url===link.url)||main.introattachments?.some(a=>a.url===link.url))continue;
        found.push({...source(ref,data),...link});
      }
      if(listed.length||found.length)await assets([...listed,...found],prefix,ref);
      else if(!same(ref,assignment))absentOrUnchecked(`${prefix}:assets`,data.checked?.assets);
    }
    // Discovery uses original credential URLs for fetching, but ignores personal
    // DOM blocks. Signed URLs remain internal; only evidence is credential-free.
    await collectBodyAssets({...main,html:main.intro_html??main.html},'body',assignment);
    while(queue.length) {
      const object=queue.shift(),ref=object.object_ref,key=identity(ref);
      if(seen.has(key))continue;seen.add(key);
      const name=`related:${key}`,data=cached.get(key)??await read(ref,name); if(!data)continue;
      await collectRubric(data,ref,`${name}:rubric`,data.html??'');
      const component=await snapshot(name,source(ref,data),data.html);
      conflicts.push(...(data.conflicts??[]));
      if((['forum_post','notice','faq'].includes(ref.kind)||object.module_type==='forum')&&component.status==='fetched')notices.push({source_ref:ref,relationship:object.proof,html:component.data.html,text:component.data.text,evidence_refs:component.evidence_refs});
      await collectBodyAssets(data,name,ref);
      if(ref.kind==='folder') {
        if(Array.isArray(data.children)&&data.checked?.children) {
          if(data.children.length===0)absentOrUnchecked(`${name}:children`,true);
          for(const child of data.children)queue.push({object_ref:child,proof:{type:'context',evidence:'child of explicitly related folder'}});
        } else add(`${name}:children`,'not_checked');
      }
      for(const child of data.related_refs??[])queue.push({object_ref:child,proof:{type:'link',evidence:data.url??null}});
    }
    if(includePersonal) {
      const observedPersonal=walk(parseFragment(main.html??''),node=>['submission','feedback','grade'].includes(personalPart(node)));
      for(const key of ['submission','feedback','grade']) {
        const visible=observedPersonal.filter(node=>personalPart(node)===key);
        const entry=main.personal?.[key]??(visible.length?{html:visible.map(node=>serialize({nodeName:'#document-fragment',childNodes:[node]})).join('\n')}:null),name=`personal:${key}`;
        if(entry?.html) {
          await snapshot(name,source(assignment,{...main,...entry}),entry.html);
          await assets(entry.assets??[],name,assignment);
        }
        else absentOrUnchecked(name,main.checked?.personal===true);
      }
    }
  } else add('catalog','not_checked');
  const safeConflicts=serializableSafe(conflicts);
  const bundle={assignment_ref:resolvedAssignment,components,evidence_refs,attachments,rubric,related_notices:serializableSafe(notices),conflicts:safeConflicts,missing_items:missing,coverage:{scope:'Assignment page and explicitly related sources in discovered course publishing entrances'+(includePersonal?'; requested personal submission/feedback/grade':''),items:components.map(c=>({name:c.name,status:c.status})),complete_within_scope:missing.length===0&&safeConflicts.length===0},as_of:new Date().toISOString()};
  if(resolvedAssignment.kind==='assignment')return Bundle(bundle);
  // Unknown instance identity is informational, not missing teacher material
  // (D009). Preserve cmid with the existing G0 wire identity note.
  if(!components.some(c=>c.name==='module_instance_id_unresolved')) {
    add('module_instance_id_unresolved','not_checked',{informational:true,cmid:positive(assignment.object_id),module_instance_id:null});
    bundle.coverage.items=components.map(c=>({name:c.name,status:c.status}));bundle.coverage.complete_within_scope=false;
  }
  bundle.identity_note='module_instance_id_unresolved';
  const validated=Bundle(bundle);
  unresolvedBundles.set(validated,JSON.stringify(validated));return validated;
}

/** Host API only: outDir is a new private export directory, never a model tool
 * parameter. Source refs resolve only through this process's trusted staging.
 * I0 must persist/rebind private blob refs for export across process restarts.
 */
export async function writeBundlePackage(bundle,outDir) {
  if(bundle.assignment_ref?.kind==='course_module') {
    if(unresolvedBundles.get(bundle)!==JSON.stringify(bundle))throw new TypeError('only unchanged builder-produced unresolved bundles can be exported');
  }else Bundle(bundle);
  const destination=resolve(outDir),parent=dirname(destination),info=await lstat(parent);
  if(!info.isDirectory()||info.isSymbolicLink()||await realpath(parent)!==parent||(info.mode&0o077)!==0)throw new TypeError('private host export parent required');
  try {await lstat(destination);throw new TypeError('export already exists');}catch(e){if(e.code!=='ENOENT')throw e;}
  const pending=join(parent,`.bundle-${randomUUID()}`), files=[], validated=[];
  // Verify every staged original before creating any deliverable.
  for(const evidence of bundle.evidence_refs)validated.push({evidence,bytes:await readStagedEvidence(evidence)});
  await mkdir(pending,{mode:0o700});
  try {
    for(const dir of ['originals','derived','personal'])await mkdir(join(pending,dir),{mode:0o700});
    async function put(path,bytes,evidence=null) {
      await writeFile(join(pending,path),bytes,{flag:'wx',mode:0o600});
      files.push({path,sha256:createHash('sha256').update(bytes).digest('hex'),bytes:bytes.length,evidence_ref:evidence});
    }
    for(const {evidence,bytes} of validated) {
      const personal=bundle.components.some(c=>c.name.startsWith('personal:')&&c.evidence_refs.some(e=>e.blob_ref===evidence.blob_ref));
      const index=files.length+1,base=evidence.kind==='web_snapshot'?`web_snapshot-${index}.html`:`${index}-${evidence.original_name}`;
      await put(`${personal?'personal':'originals'}/${base}`,bytes,evidence);
    }
    const teacher={...bundle,components:bundle.components.filter(c=>!c.name.startsWith('personal:')),evidence_refs:bundle.evidence_refs.filter(e=>!bundle.components.some(c=>c.name.startsWith('personal:')&&c.evidence_refs.some(p=>p.blob_ref===e.blob_ref)))};
    await put('derived/bundle.json',Buffer.from(JSON.stringify(teacher,null,2)));
    for(const [index,component] of bundle.components.entries())if(component.data?.text)await put(`${component.name.startsWith('personal:')?'personal':'derived'}/text-${index+1}.txt`,Buffer.from(component.data.text));
    if(bundle.rubric)await put('derived/rubric.json',Buffer.from(JSON.stringify(bundle.rubric,null,2)));
    const manifest={assignment_ref:bundle.assignment_ref,as_of:bundle.as_of,coverage:bundle.coverage,missing_items:bundle.missing_items,conflicts:bundle.conflicts,files};
    await writeFile(join(pending,'manifest.json'),JSON.stringify(manifest,null,2),{flag:'wx',mode:0o600});
    // Reserve the output path exclusively. Rename to an existing empty private
    // directory is atomic on supported POSIX filesystems; no old bundle is lost.
    await mkdir(destination,{mode:0o700});
    try {await rename(pending,destination);}catch(error){await rm(destination,{recursive:true});throw error;}
    return manifest;
  }catch(error){await rm(pending,{recursive:true,force:true});throw error;}
}
