/** G5 host-owned checkpoint port. Proposals are inert until a Core receipt ack.
 * Store: load() -> scope map, save(map) -> atomic durable replacement.
 * Checkpoints carry hashes/versions so overlap survives process restarts.
 */
import { createHash } from 'node:crypto';
import { ObjectRef, GatewayResult } from './contracts.mjs';
import { listCatalog } from './catalog.mjs';
import { readObject as defaultReadObject, result, failure } from './content.mjs';

export function scopeKey(scope,surface) {
  return JSON.stringify([scope.site_ref,scope.account_ref,String(scope.course_id),surface]);
}
const metadata = new Set(['fetched_at','observed_at','fetchedAt','observedAt','headers','request_headers','response_headers','request_id','evidence_ref','evidence_refs','evidence','blob_ref','coverage','cursor','as_of']);
function content(value) {
  if(Buffer.isBuffer(value)||value instanceof Uint8Array) return [...value];
  if(Array.isArray(value)) return value.map(content);
  if(value && typeof value==='object') return Object.fromEntries(Object.keys(value).sort().filter(k=>!metadata.has(k)).map(k=>[k,content(value[k])]));
  return value;
}
export function contentHash(value) { return createHash('sha256').update(JSON.stringify(content(value))).digest('hex'); }
const successful = r => ['ok','empty'].includes(r?.outcome) && !(r.coverage_gaps?.length);
const isStructuralGap = g => g.name.startsWith('module:') || g.name.startsWith('cm:') || /^section:.*:parent_section_not_listed$/.test(g.name);
const fatalCatalogGaps = (r, course_id) => (r?.coverage_gaps ?? []).filter(g => {
  if (isStructuralGap(g)) return false;
  const match = g.name.match(/^(?:course|section|cm|module):([^:]+)/);
  if (match && String(match[1]) !== String(course_id)) return false;
  return true;
});
const surfaceOf = object => object.module_type==='assign' ? 'assignment' : object.module_type==='forum' ? 'forum' : ['resource','folder'].includes(object.module_type) ? 'file' : ['url','lti'].includes(object.module_type) ? 'external' : 'catalog';
const gapFor = (name,r) => ({name,status:['denied','login_required'].includes(r?.outcome)?'inaccessible':'not_checked'});
const safeRead = async fn => {try {return await fn();} catch {return failure('g5','unavailable','read_failed');}};
function due(old,started,policy) {
  if(policy.forceRefresh || !old?.catalog_checked_at) return true;
  if(typeof policy.dailyCatalogAt==='function') return policy.dailyCatalogAt(old.catalog_checked_at,started);
  if(Number.isFinite(policy.dailyCatalogAt)) return old.catalog_checked_at<policy.dailyCatalogAt && started>=policy.dailyCatalogAt;
  return started-old.catalog_checked_at>=86400000;
}
/** scope={site_ref,account_ref,url,course_id|courses:[id],surfaces:[...]}.
 * policy/ports are host-bound; fetchAsset has G3's four-argument signature.
 * G0 empty forbids payload: unchanged scans use ok with changes:[] until I0
 * resolves empty+checkpoint schema. No second capability/v1 type is defined.
 */
export async function detectChanges(transport,scope,checkpoint={}, {
  now=Date.now,catalog=listCatalog,readObject=defaultReadObject,fetchAsset,policy={},
}={}) {
  const started=Number(now());
  if(!Number.isFinite(started)) return failure('g5-changes','denied','invalid_clock');
  const courses=(scope.courses ?? [scope.course_id]).map(c=>typeof c==='object'?c.course_id:c);
  const surfaces=scope.surfaces ?? ['catalog','forum','assignment','file','external'];
  const entries=courses.flatMap(course_id=>surfaces.map(surface=>({course_id,surface,key:scopeKey({...scope,course_id},surface)})));
  if(!scope.site_ref||!scope.account_ref||courses.some(c=>c==null)||!entries.length) return failure('g5-changes','denied','invalid_scope');
  const proposals={},changes=[],gaps=[],evidence=[],cursors={};
  const batch=await safeRead(()=>transport.ajax(courses.map(courseid=>({methodname:'core_course_get_updates_since',args:{courseid:Number(courseid),since:Math.floor(Math.max(0,Math.min(...entries.filter(e=>String(e.course_id)===String(courseid)).map(e=>checkpoint[e.key]?.watermark ?? 0)))/1000)}}))));
  if(!Array.isArray(batch)||batch.length!==courses.length) return failure('g5-changes','unavailable','invalid_updates_batch');
  try {batch.forEach(GatewayResult);}catch{return failure('g5-changes','unavailable','invalid_updates_item');}
  if(entries.length===1 && ['denied','login_required','unavailable'].includes(batch[0].outcome)) return failure('g5-changes',batch[0].outcome==='denied'?'unavailable':batch[0].outcome,'updates_unavailable');
  const hasHint = r => Boolean(r?.data?.instances?.length || r?.data?.updates?.length || r?.data?.changed === true);
  const needsCatalog = entry => (checkpoint[entry.key]?.scan_started_at ?? 0)<=started && (due(checkpoint[entry.key],started,policy) || (hasHint(batch[courses.findIndex(c=>String(c)===String(entry.course_id))]) && !(checkpoint[entry.key]?.objects?.length)));
  let catalogReply;
  if(entries.some(e=>successful(batch[courses.findIndex(c=>String(c)===String(e.course_id))]) && needsCatalog(e))) catalogReply=await safeRead(()=>catalog(transport,scope,null));
  let reads=0;
  const timedOut=()=>Number(now())-started >= (policy.max_duration_ms ?? policy.maxDurationMs ?? Infinity);
  const budgetExceeded=()=>timedOut() || reads >= (policy.maxObjects ?? transport.policy?.max_items ?? Infinity);
  for(const entry of entries) {
    const {key,surface,course_id}=entry,old=checkpoint[key] ?? null;
    if((old?.scan_started_at ?? 0)>started) {gaps.push({name:`${key}:stale_attempt`,status:'not_checked'});proposals[key]=old;continue;}
    const update=batch[courses.findIndex(c=>String(c)===String(course_id))];
    const local=[],next=structuredClone(old ?? {watermark:0,hashes:{},versions:{},objects:[],assets:[]});
    next.hashes ??={};next.versions ??={};next.objects ??=[];next.assets ??=[];
    const addGap = r => {
      local.push(...(r?.coverage_gaps?.length ? r.coverage_gaps.map(g=>({...g,name:`${key}:${g.name}`})):[gapFor(key,r)]));
      if(r?.data?.cursor) cursors[key]=r.data.cursor;
    };
    const emit=(identity,object_ref,value,sha=contentHash(value),proofs=[])=>{
      if(next.hashes[identity]===sha) return;
      const previous_sha256=next.hashes[identity] ?? null;
      changes.push({scope_key:key,surface,object_ref:ObjectRef(object_ref),identity,sha256:sha,previous_sha256,content:value,evidence:proofs,observed_at:new Date(started).toISOString()});
      next.hashes[identity]=sha;
      next.versions[identity] ??=[];
      next.versions[identity].push({sha256:sha,previous_sha256,evidence:proofs,observed_at:new Date(started).toISOString()});
    };
    if(!successful(update)) addGap(update);
    else {
      const refresh=needsCatalog(entry);
      if(refresh) {
        const fatalGaps=fatalCatalogGaps(catalogReply,course_id);
        if(!['ok','partial','empty'].includes(catalogReply?.outcome) || catalogReply?.data?.cursor || fatalGaps.length) {
          local.push(...(fatalGaps.length ? fatalGaps.map(g=>({...g,name:`${key}:${g.name}`})) : [gapFor(key,catalogReply)]));
          if(catalogReply?.data?.cursor) cursors[key]=catalogReply.data.cursor;
        } else {
          next.catalog_checked_at=started;
          const objects=(catalogReply.data?.objects ?? []).filter(o=>String(o.course_id ?? o.object_ref?.course_id)===String(course_id));
          next.objects=objects.filter(o=>surfaceOf(o)===surface);
          if(surface==='catalog') emit('catalog',ObjectRef({site_ref:scope.site_ref,account_ref:scope.account_ref,course_id,kind:'course',object_id:course_id}),{courses:(catalogReply.data?.courses ?? []).filter(c=>String(c.course_id)===String(course_id)),objects});
        }
      }
      const hints=update.data;
      const hinted = policy.forceRefresh || refresh || (hints && (hints.instances?.length || hints.updates?.length || hints.changed===true)) || (policy.fingerprint && policy.fingerprint[key]!==old?.fingerprint);
      if(hinted) {
        for(const [index,object] of next.objects.entries()) {
          if(budgetExceeded()) {local.push({name:`${key}:object:${index}`,status:'budget_exceeded'});cursors[key]={objects:next.objects.slice(index)};break;}
          reads++;
          const r=await safeRead(()=>readObject(transport,object.object_ref));
          if(!successful(r)) {addGap(r);continue;}
          evidence.push(...(r.evidence ?? []));
          emit(JSON.stringify(object.object_ref),object.object_ref,r.data,contentHash(r.data),r.evidence ?? []);
          for(const asset of r.data?.files ?? []) {
            const assetRef={...asset,source_ref:asset.source_ref ?? object.object_ref,original_name:asset.original_name ?? asset.name};
            if(!next.assets.some(a=>a.url===assetRef.url)) next.assets.push(assetRef);
          }
        }
      }
      // Files/external docs are independently checked, including unchanged
      // parents and persisted dependencies. No fingerprint shortcut here.
      for(const [index,asset] of next.assets.entries()) {
        if(budgetExceeded()) {local.push({name:`${key}:asset:${index}`,status:'budget_exceeded'});cursors[key]={assets:next.assets.slice(index)};break;}
        reads++;
        if(!fetchAsset) {local.push({name:`${key}:asset:${index}`,status:'not_checked'});continue;}
        const r=await safeRead(()=>fetchAsset(transport,asset,policy.limits ?? {},policy.staging));
        if(r?.status!=='fetched' && !r?.blob_ref && !successful(r)) {local.push({name:`${key}:asset:${index}`,status:r?.status && ['inaccessible','external_handoff','budget_exceeded','parse_failed'].includes(r.status)?r.status:'not_checked'});continue;}
        const proof=r.evidence_ref ?? r.evidence?.[0] ?? (r.blob_ref ? r : null),bytes=r.bytes ?? r.data?.bytes;
        const sha=proof?.sha256 ?? r.sha256 ?? (bytes ? createHash('sha256').update(bytes).digest('hex'):null);
        if(!sha) {local.push({name:`${key}:asset:${index}`,status:'parse_failed'});continue;}
        if(proof) evidence.push(proof);
        emit(asset.url,asset.source_ref,{url:asset.url,evidence_ref:proof ?? null},sha,proof?[proof]:[]);
      }
      if(policy.fingerprint) next.fingerprint=policy.fingerprint[key] ?? null;
    }
    if(timedOut() && !local.some(g=>g.status==='budget_exceeded')) {local.push({name:`${key}:scan_timeout`,status:'budget_exceeded'});cursors[key]={scope_key:key};}
    if(local.length) {gaps.push(...local);proposals[key]=old;}
    else {next.watermark=Math.max(old?.watermark ?? 0,started-120000);next.scan_started_at=started;proposals[key]=next;}
  }
  return result('g5-changes',{changes,proposed_checkpoint:proposals,scanned:{scope_key:entries.map(e=>e.key),surfaces},cursor:cursors},gaps,evidence);
}
const locks=new WeakMap();
/** ack.persisted must mean Core receipt, not merely a successful spool append.
 * Host store.save must be atomic; serializes writes through this store object.
 */
export async function commitCheckpoint(store,proposed,ack) {
  if(ack?.persisted!==true) return failure('g5-checkpoint','unavailable','receipt_not_persisted');
  const previous=locks.get(store) ?? Promise.resolve();
  const operation=previous.catch(()=>{}).then(async()=>{
    try {
      const current=await store.load();
      for(const [key,value] of Object.entries(proposed)) if(value && (current[key]?.scan_started_at ?? 0)>(value.scan_started_at ?? 0)) return failure('g5-checkpoint','unavailable','stale_attempt');
      const accepted=Object.fromEntries(Object.entries(proposed).filter(([,value])=>value!==null));
      await store.save({...current,...accepted});return result('g5-checkpoint',{committed:true});
    } catch {return failure('g5-checkpoint','unavailable','checkpoint_write_failed');}
  });
  locks.set(store,operation);return operation;
}
/** append(changes) must throw on failures; ack(result) is the receipt port.
 * Legacy assignmentSpooler swallows errors and cannot be this append port.
 */
export async function persistChanges(store,scan,{append,ack}) {
  if(!scan.data?.proposed_checkpoint) return scan;
  try {
    await append(scan.data.changes);
    const committed=await commitCheckpoint(store,scan.data.proposed_checkpoint,await ack(scan));
    return committed.outcome==='ok' && scan.outcome==='partial' ? result('g5-checkpoint',committed.data,scan.coverage_gaps) : committed;
  } catch {return failure('g5-checkpoint','unavailable','spool_or_receipt_failed');}
}
