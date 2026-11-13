import { parse, serialize } from 'parse5';
import { createHash } from 'node:crypto';
import { ObjectRef, EvidenceRef, GatewayResult, PROTOCOL_VERSION } from './contracts.mjs';

export const PARSER_VERSION = 'g2-dom/v1';
export const attr = (node, name) => node?.attrs?.find(a => a.name === name)?.value ?? null;
export const hasClass = (node, name) => (attr(node, 'class') ?? '').split(/\s+/).includes(name);
export function nodes(root, predicate) {
  const found = [];
  function visit(node) { if (predicate(node)) found.push(node); for (const child of node.childNodes ?? []) visit(child); }
  visit(root); return found;
}
export function ancestor(node, predicate) {
  for (let current = node?.parentNode; current; current = current.parentNode) if (predicate(current)) return current;
  return null;
}
export function plainText(node) {
  const blocks = new Set(['p','div','li','h1','h2','h3','h4','tr','section','article','br']);
  function visit(current) {
    if (['script','style'].includes(current.tagName)) return '';
    if (current.nodeName === '#text') return current.value;
    const text = (current.childNodes ?? []).map(visit).join(current.tagName === 'tr' ? '\t' : '');
    return blocks.has(current.tagName) ? `\n${text}\n` : text;
  }
  return visit(node).replace(/[ \t]+/g,' ').replace(/ *\n */g,'\n').replace(/\n{3,}/g,'\n\n').trim();
}
// Keep meaningful URL parameters, but never propagate credentials or fragments.
export function safeLink(raw, base) {
  if (!raw) return null;
  try {
    const url = new URL(raw,base);
    if (!['http:','https:'].includes(url.protocol) || url.username || url.password) return null;
    for (const name of [...url.searchParams.keys()]) if (/^(sesskey|wstoken|token|access_token|refresh_token|authorization|cookie|password|api_key|key|signature|sig|x-amz-.+|x-goog-.+)$/i.test(name)) url.searchParams.delete(name);
    url.hash = ''; return url.href;
  } catch { return null; }
}
export function result(request_id, data, gaps = [], evidence = []) {
  return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id,outcome:gaps.length ? 'partial' : 'ok',data,coverage_gaps:gaps,evidence,error:null});
}
export function failure(request_id, outcome, code) {
  return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id,outcome,data:null,coverage_gaps:[],evidence:[],error:{code,message:code}});
}
export function coverage(scope, entries) {
  return {scope,items:entries,complete_within_scope:entries.length > 0 && entries.every(e=>['fetched','explicitly_absent'].includes(e.status))};
}
const supported = new Set(['page','book','folder','url','forum','resource']);
const unknownModuleStatus = type => type==='lti' ? 'external_handoff' : 'not_checked';
const moduleFrom = url => { try { return new URL(url).pathname.match(/\/mod\/([^/]+)\//)?.[1] ?? null; } catch { return null; } };
const positive = value => /^\d+$/.test(value ?? '') && Number(value) > 0 ? Number(value) : null;

function snapshot(payload, object_ref) {
  // blob_ref must refer to these original fetched bytes, supplied by the host.
  // The parser does not pretend to persist bytes or invent a private blob path.
  if (typeof payload.html !== 'string' || !payload.blob_ref || !payload.fetched_at) throw new TypeError('HTML snapshot metadata required');
  const url = safeLink(payload.url);
  if (!url) throw new TypeError('Safe source URL required');
  if(payload.evidence_ref) {
    const proof=EvidenceRef(payload.evidence_ref);
    if(proof.kind!=='web_snapshot'||proof.mime!=='text/html'||proof.sha256!==createHash('sha256').update(payload.html).digest('hex')||proof.url!==url||
      !['site_ref','account_ref','course_id','kind','object_id'].every(k=>proof.source_ref[k]===object_ref[k]))throw new TypeError('Snapshot evidence mismatch');
    return proof;
  }
  return EvidenceRef({source_ref:object_ref,revision:null,sha256:createHash('sha256').update(payload.html).digest('hex'),mime:'text/html',original_name:null,blob_ref:payload.blob_ref,fetched_at:payload.fetched_at,locators:[],kind:'web_snapshot',cmid:object_ref.kind === 'course_module' ? positive(String(object_ref.object_id)) : positive(new URL(url).searchParams.get('id')),module_instance_id:null,url,parser_version:PARSER_VERSION});
}
function links(root, url) {
  return nodes(root,n=>n.tagName === 'a' && attr(n,'href')).map(n=>({name:plainText(n) || 'link',url:safeLink(attr(n,'href'),url)})).filter(l=>l.url).map(l=>({...l,status:new URL(l.url).origin === new URL(url).origin ? 'not_checked' : 'external_handoff'}));
}
function owned(root, predicate, ownerPredicate) { return nodes(root,n=>predicate(n) && ancestor(n,ownerPredicate) === root); }

function extract(document, type, url) {
  const main=nodes(document,n=>attr(n,'id')==='region-main')[0];
  if (!main) return null;
  const selectors={page:n=>hasClass(n,'mod_page') || attr(n,'data-region')==='page-content',book:n=>hasClass(n,'book_content'),folder:n=>hasClass(n,'foldertree') || hasClass(n,'filemanager'),url:n=>hasClass(n,'urlworkaround'),forum:n=>hasClass(n,'forumheaderlist') || hasClass(n,'forumpost') || attr(n,'data-region')==='post',resource:n=>hasClass(n,'resourceworkaround') || hasClass(n,'resourcecontent')};
  const roots=nodes(main,selectors[type]);
  if (!roots.length) return null;
  // For forum retain the entire main (all sibling and nested posts).
  const root=type==='forum' ? main : roots[0];
  const parsed={html:serialize(root),text:plainText(root),links:links(root,url),files:[],posts:[],follow:[],gaps:[]};
  if(type==='resource') {
    const candidates=[...parsed.links,...nodes(root,n=>['object','embed','iframe'].includes(n.tagName)).map(n=>({url:safeLink(attr(n,'data')??attr(n,'src'),url)}))];
    for(const link of candidates) {
      if(!link.url||parsed.files.some(f=>f.url===link.url))continue;
      const target=new URL(link.url);
      // Only Moodle's published file routes are downloadable. A resource page
      // can contain arbitrary links; they do not authorize fetching that host.
      if(target.origin!==new URL(url).origin||!/\/pluginfile\.php\//.test(target.pathname))continue;
      let name;try{name=decodeURIComponent(target.pathname.split('/').at(-1));}catch{continue;}
      parsed.files.push({name,url:link.url,path:[name],status:'not_checked'});
    }
    if(!parsed.files.length)parsed.gaps.push({name:'resource:file',status:'not_checked'});
  }
  if (type==='book') {
    if(!nodes(document,n=>hasClass(n,'book_toc')).length) parsed.gaps.push({name:`${url}:toc`,status:'not_checked'});
    parsed.follow=nodes(document,n=>n.tagName==='a' && ancestor(n,p=>hasClass(p,'book_toc'))).map(n=>safeLink(attr(n,'href'),url)).filter(u=>u && new URL(u).searchParams.has('chapterid'));
  }
  if (type==='folder') {
    for (const link of nodes(root,n=>n.tagName==='a' && attr(n,'href'))) {
      const linkUrl=safeLink(attr(link,'href'),url); if (!linkUrl) continue;
      if (moduleFrom(linkUrl)==='folder') { parsed.follow.push(linkUrl); continue; }
      const path=[];
      for (let parent=link.parentNode; parent && parent!==root; parent=parent.parentNode) {
        if (parent.tagName==='li' && hasClass(parent,'folder')) {
          const label=(parent.childNodes ?? []).find(n=>n.tagName==='span' || n.tagName==='a');
          if (label) path.unshift(plainText(label));
        }
      }
      parsed.files.push({name:plainText(link),url:linkUrl,path:[...path,plainText(link)],status:new URL(linkUrl).origin === new URL(url).origin ? 'not_checked':'external_handoff'});
    }
  }
  if (type==='forum') {
    const isPost=n=>hasClass(n,'forumpost') || attr(n,'data-region')==='post';
    for (const post of nodes(main,isPost)) {
      const postId=attr(post,'data-post-id') ?? attr(post,'id');
      const body=owned(post,n=>hasClass(n,'posting') || hasClass(n,'post-content-container'),isPost)[0];
      if(!body) parsed.gaps.push({name:`${url}:post:${postId ?? 'unknown'}`,status:'parse_failed'});
      const attachments=owned(post,n=>hasClass(n,'attachments'),isPost).flatMap(n=>links(n,url));
      const parent=ancestor(post,isPost);
      parsed.posts.push({post_id:postId,parent_post_id:parent ? attr(parent,'data-post-id') ?? attr(parent,'id'):null,html:body ? serialize(body):null,text:body ? plainText(body):null,attachments});
      parsed.files.push(...attachments.map(l=>({...l,path:[l.name]})));
    }
    parsed.follow=nodes(main,n=>n.tagName==='a' && ancestor(n,p=>hasClass(p,'forumheaderlist')) && !ancestor(n,isPost)).map(n=>safeLink(attr(n,'href'),url)).filter(u=>u && new URL(u).pathname.endsWith('/mod/forum/discuss.php'));
  }
  if(['forum','book','folder'].includes(type)) {
    const next=nodes(document,n=>n.tagName==='a' && ((attr(n,'rel') ?? '').split(/\s+/).includes('next') || (ancestor(n,p=>hasClass(p,'pagination') || hasClass(p,'paging')) && (hasClass(n,'next') || plainText(n).toLowerCase()==='next'))));
    parsed.follow.push(...next.map(n=>safeLink(attr(n,'href'),url)).filter(u=>u && (type!=='forum' ||
      (new URL(u).pathname===new URL(url).pathname && ['d','id'].every(k=>new URL(u).searchParams.get(k)===new URL(url).searchParams.get(k))))));
  }
  return parsed;
}

/** read('object',{object_ref,url:null|discoveredURL}) -> GatewayResult.
 * data={html,url,fetched_at,blob_ref}; host owns auth binding, route whitelist,
 * and byte persistence. policy={max_pages,max_duration_ms} is host-owned.
 * Complete means parsed pages/chapters/folder listings/posts; assets remain
 * not_checked and are fetched by G3. URL targets require separate handoff.
 */
export async function readObject(transport, reference) {
  const object_ref=ObjectRef(reference); const request_id='g2-read';
  let type=object_ref.kind==='course_module' ? null : object_ref.kind;
  const data={object_ref,module_type:type,html:'',text:'',documents:[],links:[],files:[],posts:[],coverage:null,cursor:null};
  const gaps=[]; const entries=[]; const evidence=[];
  const finish=() => { data.html=data.documents.map(d=>d.html).join('\n'); data.text=data.documents.map(d=>d.text).join('\n\n'); data.coverage=coverage('discovered Moodle content pages; attachments are enumerated only',entries); return result(request_id,data,gaps,evidence); };
  if (type && !supported.has(type)) { const gap={name:`module:${type}`,status:unknownModuleStatus(type)}; gaps.push(gap); entries.push(gap); return finish(); }
  const pending=[{url:null,path:[],object_ref}]; const visited=new Set(); let origin=null; const started=performance.now(); let count=0;
  const maxPages=transport.policy?.max_pages ?? 100; const maxMs=transport.policy?.max_duration_ms ?? 30000;
  while(pending.length) {
    if(count>=maxPages || performance.now()-started>=maxMs) {
      const gap={name:`remaining:${pending[0].url ?? 'initial'}`,status:'budget_exceeded'}; gaps.push(gap); entries.push(gap); data.cursor={object_ref,pending}; break;
    }
    const task=pending.shift(); const name=task.url ?? `object:${object_ref.kind}:${object_ref.object_id}`;
    if(task.url && visited.has(task.url)) continue;
    if(task.url && origin && new URL(task.url).origin!==origin) { const gap={name,status:'external_handoff'}; entries.push(gap); gaps.push(gap); continue; }
    let response;
    try { response=GatewayResult(await transport.read('object',{object_ref:task.object_ref,url:task.url})); }
    catch { response=failure(request_id,'unavailable','transport_read_failed'); }
    count++;
    if(response.outcome!=='ok') {
      if(!data.documents.length && !entries.length) return response;
      const gap={name,status:['denied','login_required'].includes(response.outcome)?'inaccessible':'not_checked'};
      gaps.push(gap); entries.push(gap); data.cursor={object_ref,pending:[task,...pending]}; break;
    }
    const payload=response.data; const url=safeLink(payload?.url);
    if(!origin && url) origin=new URL(url).origin;
    if(url && new URL(url).origin!==origin) { const gap={name,status:'external_handoff'}; gaps.push(gap); entries.push(gap); continue; }
    if(!type) type=moduleFrom(url); data.module_type=type;
    const currentType=task.module_type ?? type;
    if(!supported.has(currentType)) { const gap={name:`module:${currentType ?? 'unknown'}`,status:unknownModuleStatus(currentType)}; entries.push(gap); gaps.push(gap); break; }
    let parsed; let proof;
    try { proof=snapshot(payload,task.object_ref); parsed=extract(parse(payload.html),currentType,url); } catch { parsed=null; }
    if(proof) evidence.push(proof);
    if(!parsed) { const gap={name,status:'parse_failed'}; entries.push(gap); gaps.push(gap); break; }
    visited.add(url); if(task.url) visited.add(task.url);
    entries.push({name:url,status:'fetched'});
    entries.push(...parsed.gaps); gaps.push(...parsed.gaps);
    data.documents.push({object_ref:task.object_ref,url,html:parsed.html,text:parsed.text,evidence_ref:proof});
    data.links.push(...parsed.links); data.files.push(...parsed.files.map(f=>({...f,source_ref:task.object_ref,path:[...task.path,...f.path]}))); data.posts.push(...parsed.posts.map(p=>({...p,url,source_ref:task.object_ref})));
    if(currentType==='url') {
      const target=parsed.links[0];
      const targetType=target ? moduleFrom(target.url):null;
      const targetCmid=target ? positive(new URL(target.url).searchParams.get('id')):null;
      if(target?.status==='not_checked' && supported.has(targetType) && targetType!=='resource' && targetCmid && !visited.has(target.url)) {
        pending.push({url:target.url,object_ref:ObjectRef({...object_ref,kind:'course_module',object_id:targetCmid}),module_type:targetType,path:[]});
      } else {
        const gap={name:target?.url ?? 'url-target',status:target ? target.status:'parse_failed'}; entries.push(gap); gaps.push(gap);
      }
    }
    for(const next of parsed.follow) {
      // Never traverse another book via a TOC link or another module type.
      if(currentType==='book' && (moduleFrom(next)!=='book' || new URL(next).searchParams.get('id')!==new URL(url).searchParams.get('id'))) { const gap={name:next,status:'not_checked'}; entries.push(gap); gaps.push(gap); continue; }
      const childCmid=currentType==='folder' ? positive(new URL(next).searchParams.get('id')):null;
      const childRef=childCmid ? ObjectRef({...object_ref,kind:'course_module',object_id:childCmid}):task.object_ref;
      if(!visited.has(next) && !pending.some(p=>p.url===next)) pending.push({url:next,object_ref:childRef,module_type:currentType,path:currentType==='folder' ? [...task.path,parsed.links.find(l=>l.url===next)?.name ?? 'folder'] : []});
    }
  }
  return finish();
}
