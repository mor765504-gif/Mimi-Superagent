/** G5 migration boundary: browser remains default; HTTP shares existing writers.
 * Shadow never receives the production pool/writer/spool ports.
 * All dependencies are host-bound, never selected by Moodle content.
 */
import { resolve, dirname, basename, join } from 'node:path';
import { mkdir, realpath } from 'node:fs/promises';
import { parse, serialize } from 'parse5';
import { bindPrivateStaging, storeWebSnapshot, fetchAsset as defaultFetchAsset, readStagedEvidence } from './files.mjs';
import { ObjectRef } from './contracts.mjs';
import { createTransport as defaultTransport } from './transport.mjs';
import { listCatalog } from './catalog.mjs';
import { readObject as defaultReadObject, result, failure, attr, nodes, hasClass, plainText, safeLink } from './content.mjs';
import { contentHash } from './changes.mjs';
import { resolveAssignmentTitle } from '../assignment_titles.mjs';
import { moodleChangeEnvelopeArgs } from '../lean_mapping.mjs';
import { courseCodeFromName, teachingPeriodFromName, isAttendanceCandidate, weekFromText, postContentHash, sha256, selectContentImages, imageLocator, linkedDocuments, shouldCaptureDiscussionRealtime } from '../attendance_helpers.mjs';

export function transportMode(env=process.env,log=console.error) {
  const mode=env.MOODLE_TRANSPORT ?? 'browser';
  if(['browser','http','shadow'].includes(mode)) return mode;
  log('moodle_transport_invalid');return 'browser';
}
const complete = r => ['ok','empty'].includes(r?.outcome) && !(r.coverage_gaps?.length);
const first=(root,predicate)=>nodes(root,predicate)[0];
const safeCall=async fn=>{try{return await fn();}catch{return failure('g5-http','unavailable','http_read_failed');}};
const errorGap=(name,r)=>({name,status:['denied','login_required'].includes(r?.outcome)?'inaccessible':'not_checked'});

function assignmentItem(object,html) {
  const document=parse(html),header=first(document,n=>hasClass(n,'activity-header'));
  const region=first(document,n=>attr(n,'id')==='region-main');
  const main=region && first(region,n=>attr(n,'role')==='main');
  const headings=[header && first(header,n=>n.tagName==='h1'),header && first(header,n=>n.tagName==='h2'),main?.childNodes?.find(n=>n.tagName==='h2'),region?.childNodes?.find(n=>n.tagName==='h2')];
  const pageTitle=headings.map(h=>h?plainText(h).replace(/\s+/g,' ').trim():null).find(t=>t && resolveAssignmentTitle(t,null)!=='Unknown assignment');
  const metadata={};
  for(const row of nodes(document,n=>n.tagName==='tr')) {
    const cells=nodes(row,n=>['td','th'].includes(n.tagName)).map(plainText);
    if(cells.length<2) continue;
    const key=cells[0].toLowerCase().replace(/:$/,'');
    if(key==='due date') metadata.dueText=cells.slice(1).join(' ');
    if(key==='submission status') metadata.submissionStatus=cells.slice(1).join(' ');
  }
  if(!metadata.dueText) {
    const dates=first(document,n=>attr(n,'data-region')==='activity-dates'||hasClass(n,'activity-dates'));
    const match=(dates?plainText(dates):'').match(/\bDue:\s*(.+?)(?=\s+(?:Opened|Modified|Closes):|$)/i);
    if(match) metadata.dueText=match[1].trim();
  }
  const due=metadata.dueText ? Date.parse(metadata.dueText):NaN;
  const cmid=object.cmid ?? new URL(object.url).searchParams.get('id');
  if(!cmid || String(new URL(object.url).searchParams.get('id'))!==String(cmid)) throw Error('cmid mismatch');
  return {externalId:String(cmid),courseExternalId:String(object.course_id),title:resolveAssignmentTitle(pageTitle,object.name),url:`${new URL(object.url).origin}${new URL(object.url).pathname}?id=${cmid}`,dueAt:Number.isFinite(due)?new Date(due).toISOString():null,dueText:metadata.dueText ?? null,submissionStatus:metadata.submissionStatus ?? null};
}
/** listCatalog owns full traversal. A cursor/budget gap is never discarded. */
export async function httpSnapshot(transport,scope,{catalog=listCatalog,cursor=null,maxAssignments=Infinity}={}) {
  const r=await safeCall(()=>catalog(transport,scope,cursor));
  if(!r.data || !['ok','empty','partial'].includes(r.outcome)) return r;
  const courses=(r.data.courses ?? []).map(c=>({externalId:String(c.course_id),name:c.name,url:c.url}));
  const assignments=[],gaps=[...(r.coverage_gaps ?? [])],objects=r.data.objects ?? [];
  const candidates=objects.filter(o=>o.module_type==='assign');
  for(const [index,object] of candidates.entries()) {
    if(index>=maxAssignments) {gaps.push({name:`assignment:${index}`,status:'budget_exceeded'});break;}
    const page=await safeCall(()=>transport.read('assignment',{id:Number(object.cmid ?? new URL(object.url).searchParams.get('id'))}));
    if(!complete(page)) {gaps.push(errorGap(`assignment:${object.cmid}`,page));continue;}
    try {assignments.push(assignmentItem(object,page.data.html));}catch{gaps.push({name:`assignment:${object.cmid}`,status:'parse_failed'});}
  }
  const targets=targetsFromCatalog(r.data,scope);
  return result('g5-http-snapshot',{courses,assignments,targets,objects,cursor:r.data.cursor ?? (assignments.length<candidates.length?{assignments:candidates.slice(assignments.length)}:null)},gaps,r.evidence ?? []);
}
function targetsFromCatalog(data,scope) {
  const courses=new Map((data.courses ?? []).map(c=>[String(c.course_id),c]));
  return (data.objects ?? []).filter(o=>o.module_type==='forum').flatMap(o=>{
    const course=courses.get(String(o.course_id));
    const courseCode=courseCodeFromName(course?.name),period=teachingPeriodFromName(course?.name);
    if(!courseCode || period!==(scope.period ?? process.env.ATTENDANCE_TEACHING_PERIOD ?? 'S2 2026') || !o.url || !o.object_ref) return [];
    return [{courseCode,period,courseId:String(o.course_id),forumUrl:o.url,forumTitle:o.name ?? '',object_ref:ObjectRef(o.object_ref),module_instance_id:o.module_instance_id ?? null}];
  });
}
export async function discoverHttpTargets(transport,scope,{catalog=listCatalog,cursor=null}={}) {
  const r=await safeCall(()=>catalog(transport,scope,cursor));
  const targets=targetsFromCatalog(r.data ?? {},scope);
  targets.errors=(r.coverage_gaps ?? []).map(g=>`${g.name}:${g.status}`);
  if(!['ok','empty','partial'].includes(r.outcome)) targets.errors.push(`catalog:${r.outcome}`);
  targets.outcome=r.outcome;targets.coverage_gaps=r.coverage_gaps ?? [];targets.cursor=r.data?.cursor ?? null;
  return targets;
}

function canonicalPosts(data) {
  if(data.posts?.every(p=>Object.hasOwn(p,'postId'))) return data.posts;
  const out=[],seen=new Set();
  for(const document of data.documents ?? []) {
    const root=parse(document.html);
    for(const el of nodes(root,n=>attr(n,'data-post-id') || (['article','div'].includes(n.tagName)&&/^p\d+$/.test(attr(n,'id') ?? '')))) {
      const postId=String(attr(el,'data-post-id') ?? attr(el,'id').replace(/^p/,''));
      if(seen.has(postId)) continue;seen.add(postId);
      const body=first(el,n=>hasClass(n,'post-content-container')||attr(n,'data-region-content')==='forum-post-core-content'||hasClass(n,'posting')||hasClass(n,'content')) ?? el;
      const subject=first(el,n=>attr(n,'data-region-content')==='forum-post-core-subject'||hasClass(n,'subject')||['h3','h4'].includes(n.tagName));
      const author=first(el,n=>attr(n,'data-region-content')==='forum-post-core-author'||hasClass(n,'author'));
      const images=nodes(body,n=>n.tagName==='img').map((img,index)=>({index,src:safeLink(attr(img,'src'),document.url),className:attr(img,'class') ?? '',alt:attr(img,'alt') ?? '',width:Number(attr(img,'width'))||0,height:Number(attr(img,'height'))||0,inHeader:false}));
      const links=nodes(body,n=>n.tagName==='a' && attr(n,'href')).map(n=>({href:safeLink(attr(n,'href'),document.url),text:plainText(n)})).filter(l=>l.href);
      const tables=nodes(body,n=>n.tagName==='table').map(t=>nodes(t,n=>n.tagName==='tr').map(tr=>nodes(tr,n=>['th','td'].includes(n.tagName)).map(plainText)));
      out.push({postId,title:subject?plainText(subject):'',author:author?plainText(author):'',postedAt:attr(first(el,n=>n.tagName==='time'),'datetime'),html:serialize(body),text:plainText(body),images,links,tables,attachments:(data.posts ?? []).find(p=>String(p.post_id).replace(/^p/,'')===postId)?.attachments?.map(a=>({href:a.url,text:a.name})) ?? []});
    }
  }
  if(!out.length && data.posts?.length) throw Error('post_snapshot_metadata_missing');
  return out;
}
/** Pure legacy-shape builder; writer is still attendance_capture's one SQL path.
 * G3 returns an EvidenceRef directly, or a gap. readAssetBytes is host-bound.
 */
export async function attendanceRecords(transport,meta,discussion,input,{fetchAsset,readAssetBytes,limits={},staging}={}) {
  const post={...input,images:input.images ?? [],links:input.links ?? [],tables:input.tables ?? [],attachments:input.attachments ?? []};
  const titleWeek=weekFromText(post.title) ?? weekFromText(discussion.title),bodyWeek=weekFromText(post.text);
  post.weekHint=titleWeek ?? bodyWeek ?? null;post.contentSha256=postContentHash(post);
  const url=`${discussion.href}#p${post.postId}`,base={postId:null,period:meta.period,courseCode:meta.courseCode,weekHint:post.weekHint,weekHintSource:titleWeek!=null?'post_title':bodyWeek!=null?'post_body':null};
  const payload=JSON.stringify({text:post.text,tables:post.tables});
  const assets=[{...base,kind:'moodle_text',url,locator:'body',bytes:Buffer.from(payload),mime:'application/json',sha:sha256(payload),fetchStatus:'fetched'}];
  for(const img of selectContentImages(post.images)) {
    let fetched;
    try {fetched=fetchAsset?await fetchAsset(transport,{url:img.src,original_name:decodeURIComponent(new URL(img.src).pathname.split('/').pop()),source_ref:meta.object_ref,cmid:null,module_instance_id:null},limits,staging):null;}catch{}
    const proof=fetched?.evidence_ref ?? (fetched?.blob_ref?fetched:null);
    let bytes=fetched?.bytes;
    if(!bytes && proof && readAssetBytes) {try{bytes=await readAssetBytes(proof);}catch{}}
    assets.push({...base,kind:'moodle_image',url:img.src.replace(/tokenpluginfile\.php\/[0-9a-f]+\//,'tokenpluginfile.php/<token>/'),locator:imageLocator(img),bytes:bytes ?? null,mime:proof?.mime ?? fetched?.mime,sha:bytes?sha256(bytes):'',fetchStatus:bytes?'fetched':'unreadable',fetchError:bytes?undefined:'http_asset_unavailable'});
  }
  for(const doc of linkedDocuments(post.links)) assets.push({...base,kind:'linked_document',url:doc.href.split('#')[0],locator:`${doc.kind}:${doc.fileId || ''}`,sha:'',fetchStatus:'fetched'});
  return {post,postUrl:url,assets};
}
/** persistDiscussion is injected by attendance_capture: its existing SQL and
 * upsertAsset are reused; no SQL, notifications or Core writes live here.
 */
export async function listHttpDiscussions(transport,target,{perpage=100,cursor=null}={}) {
  let forumid=target.module_instance_id;
  if(!forumid) {
    const forums=await safeCall(()=>transport.ajax([{methodname:'mod_forum_get_forums_by_courses',args:{courseids:[Number(target.courseId)]}}]));
    if(!Array.isArray(forums)||forums.length!==1) return failure('g5-forums','unavailable','invalid_forums_batch');
    if(!complete(forums[0])) return forums[0];
    const found=(Array.isArray(forums[0].data)?forums[0].data:forums[0].data?.forums ?? []).find(f=>String(f.cmid)===String(target.object_ref.object_id));
    if(!found?.id) return failure('g5-forums','unavailable','forum_instance_unresolved');
    forumid=found.id;
  }
  const discussions=[],gaps=[];let page=cursor?.page ?? 0,pages=0;const started=performance.now();
  const maxPages=transport.policy?.max_pages ?? 100,maxMs=transport.policy?.max_duration_ms ?? 30000;
  const base=new URL('../../',target.forumUrl);
  while(true) {
    if(pages>=maxPages || performance.now()-started>=maxMs) {gaps.push({name:`forum:${forumid}:page:${page}`,status:'budget_exceeded'});break;}
    const batch=await safeCall(()=>transport.ajax([{methodname:'mod_forum_get_forum_discussions',args:{forumid:Number(forumid),sortorder:1,page,perpage,groupid:0}}]));pages++;
    if(!Array.isArray(batch)||batch.length!==1) {gaps.push({name:`forum:${forumid}:page:${page}`,status:'parse_failed'});break;}
    const r=batch[0];
    if(!complete(r)) {
      if(!discussions.length && ['login_required','denied','unavailable'].includes(r.outcome)) return r;
      gaps.push(errorGap(`forum:${forumid}:page:${page}`,r));break;
    }
    const rows=r.data?.discussions;
    if(!Array.isArray(rows)) {gaps.push({name:`forum:${forumid}:page:${page}`,status:'parse_failed'});break;}
    let invalid=false;
    for(const row of rows) {
      const id=row.discussion ?? row.id,title=row.name ?? row.subject;
      if(!Number.isSafeInteger(Number(id)) || Number(id)<=0 || typeof title!=='string') {invalid=true;break;}
      const href=new URL('mod/forum/discuss.php',base);href.searchParams.set('d',String(id));
      if(!discussions.some(d=>d.id===String(id))) discussions.push({id:String(id),href:href.href,title});
    }
    if(invalid) {gaps.push({name:`forum:${forumid}:page:${page}`,status:'parse_failed'});break;}
    page++;
    if(rows.length<perpage) return result('g5-discussions',{discussions,cursor:null});
  }
  return result('g5-discussions',{discussions,cursor:{forumid,page}},gaps);
}
export async function captureHttpTargets(transport,pool,targets,options={}) {
  const stats={courses:new Set(targets.map(t=>t.courseCode)).size,forums:0,discussions:0,posts:0,images:0,unreadable:0,newAssets:0,errors:[],outcome:'ok',coverage_gaps:[]};
  const readObject=options.readObject ?? defaultReadObject,seen=options.lastCaptured ?? new Map(),now=options.now ?? Date.now();
  if(options.calendarRevision!==undefined) {
    if(httpCalendarRevisions.has(seen) && httpCalendarRevisions.get(seen)!==options.calendarRevision) seen.clear();
    httpCalendarRevisions.set(seen,options.calendarRevision);
  }
  const failed=(target,r)=>{
    stats.errors.push(`${target.courseCode}:${r.outcome}`);stats.coverage_gaps.push(...(r.coverage_gaps?.length?r.coverage_gaps:[errorGap(target.forumUrl,r)]));
    stats.outcome=r.outcome==='login_required'?'login_required':stats.outcome==='login_required'?stats.outcome:'partial';
  };
  const allowed=discussion=>{
    const ctx={discussion,weekHint:options.currentWeek==null?null:weekFromText(discussion.title),currentWeek:options.currentWeek,now,lastCapturedAt:seen.get(discussion.id)};
    return options.explicitHistory || (options.shouldCapture ?? (c=>shouldCaptureDiscussionRealtime({...c,activeMs:90000,previousMs:900000})))(ctx);
  };
  const persist=async(target,discussion,posts)=>{
    const candidates=posts.filter(p=>isAttendanceCandidate(discussion.title)||isAttendanceCandidate(p.title,p.text));
    if(!candidates.length) return;
    try {
      if(!options.persistDiscussion) throw Error('attendance_writer_unbound');
      await options.persistDiscussion(target,discussion,candidates,stats);
      seen.set(discussion.id,now);stats.discussions++;
    }catch{stats.errors.push(`${target.courseCode}:discussion:${discussion.id}:capture_failed`);stats.outcome='partial';stats.coverage_gaps.push({name:`discussion:${discussion.id}`,status:'not_checked'});}
  };
  for(const target of targets) {
    if(options.listDiscussions) {
      const listing=await safeCall(()=>options.listDiscussions(transport,target,options));
      if(!complete(listing)) failed(target,listing);
      if(!listing.data) continue;
      stats.forums++;
      for(const discussion of listing.data.discussions ?? []) {
        if(!isAttendanceCandidate(discussion.title) || !allowed(discussion)) continue;
        // G2 consumes the original forum ObjectRef, with the discovered
        // discussion as the host-bound initial route. All following pages
        // remain in G2's normal completeness/budget handling.
        const bound={...transport,read:(route,args)=>transport.read(route,route==='object' && !args.url?{...args,url:discussion.href}:args)};
        const r=await safeCall(()=>readObject(bound,target.object_ref,discussion));
        if(!complete(r)) {failed(target,r);continue;}
        try {await persist(target,discussion,canonicalPosts(r.data));}catch{failed(target,result('g5-post',{},[{name:discussion.href,status:'parse_failed'}]));}
      }
      continue;
    }
    // Direct injected G2 fixtures can supply the already-read forum snapshot.
    const r=await safeCall(()=>readObject(transport,target.object_ref));
    if(!complete(r)) {failed(target,r);continue;}
    stats.forums++;
    let posts;
    try {posts=canonicalPosts(r.data);}catch{failed(target,result('g5-post',{},[{name:target.forumUrl,status:'parse_failed'}]));continue;}
    const groups=new Map();
    for(const post of posts) {
      const href=(r.data.documents ?? []).find(d=>d.html?.includes(`p${post.postId}`))?.url ?? target.forumUrl;
      const id=new URL(href).searchParams.get('d') ?? String(target.object_ref.object_id);
      const group=groups.get(id) ?? {id,href,title:post.title,posts:[]};group.posts.push(post);groups.set(id,group);
    }
    for(const discussion of groups.values()) if(allowed(discussion)) await persist(target,discussion,discussion.posts);
  }
  return {...stats,outcome:stats.unreadable && stats.outcome==='ok'?'partial':stats.outcome,currentWeek:options.currentWeek ?? null};
}
const httpCalendarRevisions=new WeakMap();

function comparisonItems(input) {
  if(input?.data) input=input.data;
  const items=[...(input?.objects ?? []),...(input?.assignments ?? []),...(input?.targets ?? [])];
  return new Map(items.map(o=>[o.externalId!=null?`assignment:${o.externalId}`:o.object_ref?JSON.stringify(o.object_ref):`forum:${o.forumUrl}`,contentHash(o)]));
}
export function compareShadow(legacyResult,httpResult) {
  const a=comparisonItems(legacyResult),b=comparisonItems(httpResult);
  return {legacy_count:a.size,http_count:b.size,only_legacy:[...a.keys()].filter(k=>!b.has(k)),only_http:[...b.keys()].filter(k=>!a.has(k)),hash_diff:[...a.keys()].filter(k=>b.has(k)&&a.get(k)!==b.get(k)).map(identity=>({identity,legacy_hash:a.get(identity),http_hash:b.get(identity)}))};
}
/** G2's host object port -> G1 named routes. Only discovered references/links
 * inside the configured site are usable. persisting snapshot bytes is a host
 * port; absence is unavailable, never a made-up blob ref.
 */
export function contentTransport(transport,scope,objects,{persistSnapshot,now=Date.now}={}) {
  const byRef=new Map(objects.filter(o=>o.object_ref).map(o=>[JSON.stringify(o.object_ref),o]));
  const base=new URL('../',scope.url);
  return {...transport,async read(route,args={}) {
    if(route!=='object') return transport.read(route,args);
    const object=byRef.get(JSON.stringify(args.object_ref));
    if(!object || args.object_ref.site_ref!==scope.site_ref || args.object_ref.account_ref!==scope.account_ref) return failure('g5-object','denied','undiscovered_object');
    let url;
    try {url=new URL(args.url ?? object.url);if(url.origin!==base.origin || !url.pathname.startsWith(base.pathname) || url.username || url.password) throw Error();}catch{return failure('g5-object','denied','invalid_object_route');}
    const path=url.pathname.slice(base.pathname.length),match=path.match(/^mod\/(page|book|folder|url|forum)\/(view|discuss)\.php$/);
    if(!match) return failure('g5-object','unavailable','object_route_unavailable');
    if(match[1]!==object.module_type || (match[2]==='view' && String(url.searchParams.get('id'))!==String(object.cmid ?? object.object_ref.object_id))) return failure('g5-object','denied','object_route_mismatch');
    if(match[2]==='discuss') {
      const listing=await listHttpDiscussions(transport,{courseId:object.course_id ?? object.object_ref.course_id,
        object_ref:object.object_ref,forumUrl:object.url,module_instance_id:object.module_instance_id});
      if(!complete(listing)) return failure('g5-object','unavailable','discussion_membership_unverified');
      if(!listing.data.discussions.some(d=>String(d.id)===url.searchParams.get('d'))) return failure('g5-object','denied','discussion_membership_mismatch');
    }
    const named=match[2]==='discuss'&&match[1]==='forum'?'discussion':match[1],params=Object.fromEntries([...url.searchParams].map(([k,v])=>[k,Number(v)]));
    const r=await transport.read(named,params);if(!complete(r)) return r;
    if(!persistSnapshot) return failure('g5-object','unavailable','snapshot_storage_unbound');
    try {const fetched_at=new Date(now()).toISOString(),stored=await persistSnapshot(r.data.html,args.object_ref,url.href,fetched_at);return result('g5-object',{...r.data,url:url.href,fetched_at,blob_ref:typeof stored==='string'?stored:stored.blob_ref,...(typeof stored==='object'?{evidence_ref:stored}:{})});}catch{return failure('g5-object','unavailable','snapshot_storage_failed');}
  }};
}
async function canonicalDirectory(path) {
  const absolute=resolve(path);
  try {return await realpath(absolute);}catch(error) {
    if(error.code!=='ENOENT') throw error;
    if(dirname(absolute)===absolute) return absolute;
    return join(await canonicalDirectory(dirname(absolute)),basename(absolute));
  }
}
export function createSyncBridge({env=process.env,log=console.error,browserScrape,browserResult=()=>null,scope,createTransport=defaultTransport,getTransport,catalog=listCatalog,readObject=defaultReadObject,fetchAsset=defaultFetchAsset,readAssetBytes=readStagedEvidence,persistSnapshot,saveSnapshot,assignmentSpooler,shadowAppend,limits={},staging,attendancePool,captureEnabled=env.ATTENDANCE_CAPTURE_ENABLED!=='false',watchEnabled=env.ATTENDANCE_WATCH_ENABLED!=='false'}={}) {
  let mode=transportMode(env,log);
  const productionDir=env.ASSISTHUB_SPOOL_DIR,shadowDir=env.MOODLE_SHADOW_SPOOL_DIR;
  if(mode==='shadow' && (!shadowDir || !productionDir || resolve(shadowDir)===resolve(productionDir))) {log('moodle_shadow_spool_invalid');mode='browser';}
  const hostScope=scope ?? {site_ref:env.MOODLE_GATEWAY_SITE_REF,account_ref:env.MOODLE_GATEWAY_ACCOUNT_REF,url:env.MOODLE_URL ?? 'https://learning.monash.edu/my/courses.php'};
  let bound;let latest=null;let stagingPromise;
  const storage=async()=>staging ?? (stagingPromise ??= (async()=>{
    if(!env.MOODLE_GATEWAY_EXPORT_DIR) throw Error('snapshot_storage_unbound');
    await mkdir(env.MOODLE_GATEWAY_EXPORT_DIR,{recursive:true,mode:0o700});
    return bindPrivateStaging(env.MOODLE_GATEWAY_EXPORT_DIR);
  })());
  const assetStorage=async()=>staging ?? (fetchAsset===defaultFetchAsset ? storage() : undefined);
  const snapshotPort=persistSnapshot ?? (async(html,reference,url,fetched_at)=>{
    const proof=await storeWebSnapshot(await storage(),{source_ref:reference,url,fetched_at,cmid:reference.kind==='course_module'?Number(reference.object_id):null,module_instance_id:null},html,limits);
    if(!proof.blob_ref) throw Error('snapshot_storage_failed');
    return proof;
  });
  const transport=async()=>bound ??=Promise.resolve().then(()=>getTransport?getTransport():createTransport({authStateRef:env.MOODLE_GATEWAY_AUTH_STATE_REF,baseUrl:env.MOODLE_GATEWAY_BASE_URL,policy:{siteRef:hostScope.site_ref,accountRef:hostScope.account_ref}}));
  const writeShadow=async entries=>{
    // Runtime realpath catches aliasing via symlinks. Injected test ports use
    // synthetic paths and do not access the filesystem.
    if(!shadowAppend) throw Error('shadow_append_unbound');
    const paths=await Promise.all([canonicalDirectory(shadowDir),canonicalDirectory(productionDir)]);
    if(paths[0]===paths[1]) {mode='browser';throw Error('shadow_spool_alias');}
    await shadowAppend(shadowDir,entries);
  };
  const readTransport=async()=>contentTransport(await transport(),hostScope,latest?.objects ?? [],{persistSnapshot:snapshotPort});
  const httpCapture=async(_context,pool,targets,options={})=>{
    const t=await readTransport();
    if(mode==='shadow') {
      // No production pool or persistDiscussion can reach HTTP shadow.
      const records=[];
      const stats=await captureHttpTargets(t,null,targets,{...options,readObject,listDiscussions:listHttpDiscussions,persistDiscussion:async(meta,discussion,posts,stats)=>{
        for(const post of posts) {
          const built=await attendanceRecords(t,meta,discussion,post,{fetchAsset,readAssetBytes,limits,staging:await assetStorage()});
          stats.posts++;
          stats.unreadable+=built.assets.filter(a=>a.fetchStatus==='unreadable').length;
          stats.images+=built.assets.filter(a=>a.kind==='moodle_image' && a.fetchStatus==='fetched').length;
          records.push({scope_key:`attendance:${meta.courseId}`,object_ref:meta.object_ref,sha256:built.post.contentSha256,
            content:{post:built.post,assets:built.assets.map(a=>({...a,bytes:a.bytes?Buffer.from(a.bytes).toString('base64'):null}))}});
        }
      }});
      if(records.length) await writeShadow(records.map(c=>moodleChangeEnvelopeArgs(c,new Date(options.now ?? Date.now()).toISOString())));
      return stats;
    }
    // The capture module injects the one production writer below.
    return captureHttpTargets(t,pool,targets,{...options,readObject});
  };
  const watcherDeps=mode==='http'?{
    ensureSession:async()=>{const r=await (await transport()).read('identity');if(r.outcome==='login_required')return false;if(!complete(r))throw Error(`identity:${r.outcome}`);return true;},
    discover:async()=>{
      const r=await safeCall(async()=>catalog(await transport(),hostScope,null));if(r.data)latest={...latest,...r.data};
      const targets=targetsFromCatalog(r.data ?? {},hostScope);targets.errors=(r.coverage_gaps ?? []).map(g=>`${g.name}:${g.status}`);targets.outcome=r.outcome;return targets;
    },
    capture:async(context,pool,targets,options)=>{
      const { captureAttendanceTargets }=await import('../attendance_capture.mjs');
      return captureAttendanceTargets(context,pool,targets,{...options,transport:await readTransport(),httpCapture:captureHttpTargets,readObject,listDiscussions:listHttpDiscussions,fetchAsset,readAssetBytes,limits,staging:await assetStorage()});
    },
  }:{};
  return {get mode(){return mode;},watcherDeps,async scrape(page) {
    if(mode==='browser') return browserScrape(page);
    let legacy;
    if(mode==='shadow') legacy=await browserScrape(page);
    try {
      if(mode==='shadow') {
        const paths=await Promise.all([canonicalDirectory(shadowDir),canonicalDirectory(productionDir)]);
        if(paths[0]===paths[1]) {mode='browser';throw Error('shadow_spool_alias');}
      }
      const t=await transport(),r=await httpSnapshot(t,hostScope,{catalog});
      if(!r.data || !complete(r)) {
        log('moodle_http_incomplete',r.outcome,r.coverage_gaps);
        if(mode==='shadow') return legacy;
        throw Error(`moodle_http_${r.outcome}`);
      }
      latest=r.data;
      if(mode==='shadow') {
        const now=new Date().toISOString();
        const changes=[...latest.objects.map(o=>({surface:'catalog',object_ref:o.object_ref,sha256:contentHash(o),content:o})),...latest.assignments.map(a=>({object_ref:ObjectRef({site_ref:hostScope.site_ref,account_ref:hostScope.account_ref,course_id:a.courseExternalId,kind:'course_module',object_id:a.externalId}),sha256:contentHash(a),content:a}))].filter(c=>c.object_ref);
        await writeShadow(changes.map(c=>moodleChangeEnvelopeArgs(c,now)));
        const summary=compareShadow(browserResult() ?? legacy,r);log('moodle_shadow_compare',summary);
        // Independently exercise attendance HTTP reads with only shadow writer.
        await httpCapture(null,null,latest.targets,{explicitHistory:true});
        return legacy;
      }
      const counts=await saveSnapshot(latest.courses,latest.assignments);
      if(assignmentSpooler?.enabled) {
        const written=await assignmentSpooler.append(latest.assignments);
        if(written!==latest.assignments.length) throw Error('assignment_spool_incomplete');
      }
      if(captureEnabled && !watchEnabled && attendancePool) {
        const { captureAttendanceTargets }=await import('../attendance_capture.mjs');
        counts.attendance=await captureAttendanceTargets(null,attendancePool,latest.targets,{transport:await readTransport(),httpCapture:captureHttpTargets,readObject,listDiscussions:listHttpDiscussions,fetchAsset,readAssetBytes,limits,staging:await assetStorage()});
      }
      return {...counts,coursesData:latest.courses};
    }catch(error){if(legacy!==undefined && (mode==='shadow'||error.message==='shadow_spool_alias')){log('moodle_shadow_failed');return legacy;}throw error;}
  }};
}
