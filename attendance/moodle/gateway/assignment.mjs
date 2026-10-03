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
function observedRubric(data,html) {
  if(data.rubric_html)return {html:data.rubric_html,kind:data.rubric_kind??'rubric'};
  const containers=walk(parseFragment(html),n=>['table','div'].includes(n.tagName)&&['rubric','markingguide','gradingform_rubric','gradingform_markingguide'].some(c=>isClass(n,c)));
  const roots=containers.filter(node=>!containers.some(other=>other!==node&&walk(other,n=>n===node).length));
  return roots.length?{html:roots.map(node=>serialize({nodeName:'#document-fragment',childNodes:[node]})).join('\n'),kind:data.rubric_kind??(roots.some(n=>isClass(n,'markingguide')||isClass(n,'gradingform_markingguide'))?'marking_guide':'rubric')}:null;
}
function sanitizedHtml(html,teacherOnly=true) {
  // These credential attributes are presentation derivatives of the snapshot;
  // ordinary teacher HTML remains byte-identical. Never expose signed URLs.
  const doc=parseFragment(html); let changed=false;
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
  const doc=parseFragment(html), links=[];
  for(const node of walk(doc,n=>['a','img','source'].includes(n.tagName))) {
    const raw=attr(node,node.tagName==='a'?'href':'src'); if(!raw)continue;
    try { const target=new URL(raw,url); if(!['https:','http:'].includes(target.protocol))continue;
      const name=attr(node,'download')||decodeURIComponent(target.pathname.split('/').at(-1));
      links.push({url:target.href,original_name:name,embedded:node.tagName!=='a'});
    }catch{}
  }
  return links;
}
function derivedRubric(html,kind) {
  const doc=parseFragment(html), tables=walk(doc,n=>n.tagName==='table');
  if(!tables.length)throw new TypeError('rubric has no observed table');
  const tableData=tables.map((table,index)=>({order:index,rows:walk(table,n=>n.tagName==='tr').map((row,rowIndex)=>({order:rowIndex,cells:(row.childNodes??[]).filter(n=>['td','th'].includes(n.tagName)).map((cell,column)=>({order:column,text:cleanText(cell),html:serialize(cell)}))}))}));
  let rows=walk(doc,n=>n.tagName==='tr'&&(attr(n,'data-criterion')!==undefined||isClass(n,'criterion')));
  if(!rows.length)rows=walk(tables[0],n=>n.tagName==='tr').filter(n=>walk(n,c=>isClass(c,'level')).length||kind==='marking_guide'&&(n.childNodes??[]).some(c=>c.tagName==='td'));
  const criteria=rows.map((row,order)=>{
    const cells=(row.childNodes??[]).filter(n=>['th','td'].includes(n.tagName));
    let levels=walk(row,n=>isClass(n,'level'));
    if(!levels.length&&kind==='marking_guide')levels=cells.slice(1);
    return {order,description:cleanText(cells[0]??row),remarks:walk(row,n=>isClass(n,'remark')||isClass(n,'remarktext')).map(cleanText),levels:levels.map((level,index)=>{
      const score=attr(level,'data-score')??walk(level,n=>isClass(n,'score'))[0];
      const raw=typeof score==='string'?score:score?cleanText(score):null;
      const match=raw?.match(/-?\d+(?:\.\d+)?/);
      return {order:index,description:cleanText(level),points:match?Number(match[0]):null,remarks:walk(level,n=>isClass(n,'remark')||isClass(n,'remarktext')).map(cleanText)};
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
function serializableSafe(value) {
  if(Array.isArray(value))return value.map(serializableSafe);
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,serializableSafe(v)]));
  if(typeof value==='string'&&/^https?:\/\//i.test(value))return credentialFreeUrl(value);
  return value;
}
export async function buildAssignmentBundle(transport,catalog,assignmentRef,{freshness='refresh',includePersonal=false,limits={},staging}={}) {
  const assignment=ObjectRef(assignmentRef); if(assignment.kind!=='assignment')throw new TypeError('assignment instance reference required');
  const components=[], evidence_refs=[], attachments=[], notices=[], missing=[], conflicts=[],seen=new Set(),assetSeen=new Set();
  let rubric=null,objectsRead=0;
  const maxObjects=limits.maxObjects??256; if(!Number.isSafeInteger(maxObjects)||maxObjects<1)throw new TypeError('invalid object budget');
  function add(name,status,data=null,refs=[]) {
    if(!COVERAGE_STATUSES.includes(status))throw new TypeError('invalid component status');
    if(components.some(c=>c.name===name))throw new TypeError('duplicate source component');
    const component={name,status,data:serializableSafe(data),evidence_refs:refs};components.push(component);
    for(const e of refs)if(!evidence_refs.some(x=>x.blob_ref===e.blob_ref))evidence_refs.push(e);
    if(!['fetched','explicitly_absent'].includes(status))missing.push({name,status});
    return component;
  }
  async function snapshot(name,source,html) {
    if(typeof html!=='string'||!html.trim())return add(name,'parse_failed');
    const safe=sanitizedHtml(html,!name.startsWith('personal:')), evidence=await storeWebSnapshot(staging,source,safe,limits);
    return evidence.sha256?add(name,'fetched',{html:safe,text:cleanText(parse(safe)),kind:'web_snapshot'},[evidence]):add(name,evidence.status,{reason:evidence.reason});
  }
  async function collectRubric(data,ref,name,teacherHtml) {
    const observed=observedRubric(data,teacherHtml);if(!observed)return false;
    const component=await snapshot(name,source(ref,data),observed.html);
    if(component.status==='fetched') {
      try {
        const parsed=derivedRubric(component.data.html,observed.kind);component.data.derived=parsed;
        const forms=[...(rubric?.forms??[]),{...parsed,source_ref:ref,evidence_refs:component.evidence_refs}];
        rubric={kind:forms.every(f=>f.kind===observed.kind)?observed.kind:'mixed',criteria:forms.flatMap(f=>f.criteria),tables:forms.flatMap(f=>f.tables),forms,parser_version:'g3/parse5-v1'};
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
  const main=await read(assignment,'body');
  const catalogComplete=catalog.complete_within_scope===true&&!(catalog.coverage_gaps?.length);
  // The main snapshot is the observed evidence for discovery assertions; there
  // is no fabricated MaterialRef for an empty directory or an unvisited source.
  if(main) {
    const body=await snapshot('body',source(assignment,main),main.html);
    const refs=body.evidence_refs;
    add('catalog',catalogComplete&&refs.length?'fetched':'not_checked',{scope:'discovered course publishing entrances',gaps:catalog.coverage_gaps??[]},catalogComplete?refs:[]);
    const dates=Object.fromEntries(['open','due','cutoff'].map(key=>{
      const value=main.dates?.[key];return [key,{value:value?.value??null,source:value?.source??null,timezone:value?.timezone??null}];
    }));
    add('dates',main.checked?.dates&&refs.length?'fetched':'not_checked',dates,main.checked?.dates?refs:[]);
    if(main.introattachments?.length)await assets(main.introattachments,'introattachment',assignment);
    else absentOrUnchecked('introattachments',main.checked?.introattachments);
    const teacherHtml=body.data?.html??sanitizedHtml(main.html??'');
    if(!await collectRubric(main,assignment,'rubric',teacherHtml))absentOrUnchecked('rubric',main.checked?.rubric);
    conflicts.push(...(main.conflicts??[]));
    const objects=catalog.objects??[];
    const queue=[];
    for(const object of objects) {
      const proof=relation(object,assignment,teacherHtml,main.url);
      if(proof)queue.push({...object,proof});
      else if((object.relationships??[]).some(p=>same(p.assignment_ref,assignment)))add(`unresolved_relation:${identity(object.object_ref)}`,'not_checked');
    }
    for(const linked of main.related_refs??[])queue.push({object_ref:linked,proof:{type:'activity_id',evidence:assignment.object_id}});
    add('related_discovery',main.checked?.related&&catalogComplete&&refs.length?'fetched':'not_checked',{observed_related_count:queue.length},main.checked?.related&&catalogComplete?refs:[]);
    async function collectBodyAssets(data,prefix,ref) {
      const listed=data.assets??[], found=[];
      for(const link of observedLinks(prefix.startsWith('personal:')?(data.html??''):omitPersonalHtml(data.html??''),data.url)) {
        if(objects.some(o=>credentialFreeUrl(o.url)===credentialFreeUrl(link.url)))continue;
        if(listed.some(a=>a.url===link.url)||main.introattachments?.some(a=>a.url===link.url))continue;
        found.push({...link,source_ref:ref});
      }
      if(listed.length||found.length)await assets([...listed,...found],prefix,ref);
      else if(ref.kind!=='assignment')absentOrUnchecked(`${prefix}:assets`,data.checked?.assets);
    }
    // Discovery uses original credential URLs for fetching, but ignores personal
    // DOM blocks. Signed URLs remain internal; only evidence is credential-free.
    await collectBodyAssets(main,'body',assignment);
    while(queue.length) {
      const object=queue.shift(),ref=object.object_ref,key=identity(ref);
      if(seen.has(key))continue;seen.add(key);
      const name=`related:${key}`,data=await read(ref,name); if(!data)continue;
      const component=await snapshot(name,source(ref,data),data.html);
      await collectRubric(data,ref,`${name}:rubric`,component.data?.html??omitPersonalHtml(data.html??''));
      conflicts.push(...(data.conflicts??[]));
      if(['forum_post','notice','faq'].includes(ref.kind)&&component.status==='fetched')notices.push({source_ref:ref,relationship:object.proof,html:component.data.html,text:component.data.text,evidence_refs:component.evidence_refs});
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
  return Bundle({assignment_ref:assignment,components,evidence_refs,attachments,rubric,related_notices:serializableSafe(notices),conflicts:safeConflicts,missing_items:missing,coverage:{scope:'Assignment and explicitly related sources in discovered course publishing entrances'+(includePersonal?'; requested personal submission/feedback/grade':''),items:components.map(c=>({name:c.name,status:c.status})),complete_within_scope:missing.length===0&&safeConflicts.length===0},as_of:new Date().toISOString()});
}

/** Host API only: outDir is a new private export directory, never a model tool
 * parameter. Source refs resolve only through this process's trusted staging.
 * I0 must persist/rebind private blob refs for export across process restarts.
 */
export async function writeBundlePackage(bundle,outDir) {
  Bundle(bundle);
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
