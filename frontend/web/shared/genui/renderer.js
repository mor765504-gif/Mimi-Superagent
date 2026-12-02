// Native parser, restricted evaluator, renderer and DOM patch extracted from the fixed Mimi source.
import { GU_CAT, V17M_EXTENSION_TAGS, GENUI_BUDGETS } from './catalog.js';
import { safeHref, safeMediaUrl } from './markdown.js';
import { projectNodePlainLines, redactSecrets, isSecretKey } from './plain-projector.js';
import { renderIconHTML } from '../icons/resolve.js';
import { getCachedSiteFavicon, enqueueSiteFaviconResolution } from '../icons/site-favicon-client.js';
import { websiteHostname } from '../icons/site-identity.js';
import { renderCommercePaymentBlock } from './templates/commerce-payment.js';
import { LIFE_APPLE_CLOUD_TAGS, renderLifeAppleCloudBlock } from './templates/life-apple-cloud.js';

export const esc = v => String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic = name => `<svg class="ico"><use href="#i-${esc(name)}"/></svg>`;
const GU_FN={ceil:Math.ceil,floor:Math.floor,round:(x,d=0)=>Math.round(x*10**d)/10**d,min:Math.min,max:Math.max,abs:Math.abs};
const FORBIDDEN_KEYS=new Set(['__proto__','prototype','constructor']);
const GU_H={};
const workCounts={parse_chars:0,check_nodes:0,init_nodes:0,render_nodes:0,plain_nodes:0,inspect_nodes:0,control_nodes:0,cache_hits:0,dom_nodes:0,dom_cache_hits:0,html_chars:0};
export const guWorkCounters=()=>({...workCounts});
export const guCountWork=(kind,count=1)=>{workCounts[kind]=(workCounts[kind]||0)+count;};
const drain=iterator=>{let step;do{step=iterator.next();}while(!step.done);return step.value;};
const own=(o,k)=>o!=null&&typeof o==='object'&&!FORBIDDEN_KEYS.has(k)&&Object.prototype.hasOwnProperty.call(o,k);

// Additive VNext16 tags per SEAM-V16 S3.1 (supported without mutating catalog.js; C0 registers into catalog.js).
export const V16_FALLBACK_TAGS = Object.freeze({
 Image: Object.freeze({ p: Object.freeze({ ref:'s', src:'s', thumb:'s', alt:'s', caption:'s', source_ref:'s', source_url:'s', title:'s', width:'n', height:'n', aspect:'s', align:Object.freeze(['inline','center','full']) }), need:Object.freeze(['ref']) }),
 MediaList: Object.freeze({ p: Object.freeze({ title:'s' }) }),
 MediaItem: Object.freeze({ p: Object.freeze({ ref:'s', src:'s', thumb:'s', title:'s', caption:'s', source:'s', source_ref:'s', source_url:'s', category:'s', width:'n', height:'n' }), need:Object.freeze(['ref']) }),
 Gallery: Object.freeze({ p: Object.freeze({ layout:Object.freeze(['grid','carousel']), cols:'n', title:'s' }) }),
 Cite: Object.freeze({ p: Object.freeze({ ref:'s', label:'s', scope:'s' }), need:Object.freeze(['ref']) }),
 Sources: Object.freeze({ p: Object.freeze({ title:'s', refs:'s' }) }),
 Artifact: Object.freeze({ p: Object.freeze({ ref:'s', material_id:'s', name:'s', mime:'s', status:'s', version:'s', bytes:'n', preview_url:'s' }), need:Object.freeze(['name']) }),
 GithubCard: Object.freeze({ p: Object.freeze({ kind:Object.freeze(['repo','pr','check','issue']), title:'s', repo:'s', number:'s', status:'s', branch:'s', url:'s', source_ref:'s', image_ref:'s', summary:'s' }), need:Object.freeze(['title']) }),
 ToolCard: Object.freeze({ p: Object.freeze({ template:'s', title:'s', status:'s', ref:'s', data:'s', action:'s' }), need:Object.freeze(['template','title']) }),
});

const DEFAULT_MERGED_CATALOG = Object.freeze({ ...V16_FALLBACK_TAGS, ...V17M_EXTENSION_TAGS, ...GU_CAT });
const mergedCatalogCache = new WeakMap();
function resolveCatalog(customCatalog) {
 if (!customCatalog || customCatalog === GU_CAT || customCatalog === DEFAULT_MERGED_CATALOG) return DEFAULT_MERGED_CATALOG;
 let merged = mergedCatalogCache.get(customCatalog);
 if (!merged) {
  merged = Object.freeze({ ...V16_FALLBACK_TAGS, ...V17M_EXTENSION_TAGS, ...GU_CAT, ...customCatalog });
  mergedCatalogCache.set(customCatalog, merged);
 }
 return merged;
}

// Injectable leaf renderers & resolveRef registry (C0/host or standalone tests).
let globalLeaves = Object.freeze({});
let globalResolveRef = null;
let globalLeavesVersion = 0;
const objectIds = new WeakMap();
let nextObjectId = 1;
function idOf(obj) {
 if (!obj || (typeof obj !== 'object' && typeof obj !== 'function')) return 0;
 let id = objectIds.get(obj);
 if (!id) { id = nextObjectId++; objectIds.set(obj, id); }
 return id;
}

export function setGenuiLeaves(nextLeaves = {}, nextResolveRef) {
 if (nextLeaves && typeof nextLeaves === 'object') {
  const { resolveRef, ...rest } = nextLeaves;
  globalLeaves = Object.freeze({ ...rest });
  if (typeof nextResolveRef === 'function') globalResolveRef = nextResolveRef;
  else if (typeof resolveRef === 'function' || resolveRef === null) globalResolveRef = resolveRef;
 } else {
  globalLeaves = Object.freeze({});
  if (nextResolveRef !== undefined) globalResolveRef = typeof nextResolveRef === 'function' ? nextResolveRef : null;
 }
 globalLeavesVersion++;
 return globalLeaves;
}
export function getGenuiLeaves() { return globalLeaves; }
export function getGenuiResolveRef() { return globalResolveRef; }
export function getGenuiLeavesVersion() { return globalLeavesVersion; }

function guEval(src,S){
 if(typeof src!=='string'||src.length>GENUI_BUDGETS.maxExprLength) throw 0;
 const T=src.match(/\d+(?:\.\d+)?|[A-Za-z_][\w.]*|>=|<=|==|!=|&&|\|\||"[^"]*"|'[^']*'|[-+*/%()<>,!?:]/g)||[];
 if(T.length>GENUI_BUDGETS.maxExprTokens||T.join('').replace(/\s+/g,'')!==src.replace(/\s+/g,'')||!T.length) throw 0;
 let p=0; const pk=()=>T[p], nx=()=>T[p++];
 const prim=()=>{ const t=nx(); if(t==null) throw 0;
  if(t==='('){ const v=tern(); if(nx()!==')') throw 0; return v }
  if(/^\d/.test(t)) return +t;
  if(t[0]==='"'||t[0]==="'") return t.slice(1,-1);
  if(t==='true'||t==='false') return t==='true';
  if(/^[A-Za-z_]/.test(t)){
   if(pk()==='('){ nx(); if(!own(GU_FN,t)) throw 0; const args=[]; if(pk()!==')'){ args.push(tern()); while(pk()===','){ nx(); args.push(tern()) } } if(nx()!==')') throw 0; return GU_FN[t](...args) }
   const v=t.split('.').reduce((o,k)=>own(o,k)?o[k]:undefined,S); if(v===undefined||typeof v==='object') throw 0; return v }
  throw 0 };
 const un=()=>{ if(pk()==='-'){ nx(); return -un() } if(pk()==='!'){ nx(); return !un() } return prim() };
 const mul=()=>{ let v=un(); while(['*','/','%'].includes(pk())){ const o=nx(), r=un(); v=o==='*'?v*r:o==='/'?v/r:v%r } return v };
 const add=()=>{ let v=mul(); while(pk()==='+'||pk()==='-'){ const o=nx(), r=mul(); v=o==='+'?v+r:v-r } return v };
 const cmp=()=>{ let v=add(); while(['>','<','>=','<=','==','!='].includes(pk())){ const o=nx(), r=add(); v=o==='>'?v>r:o==='<'?v<r:o==='>='?v>=r:o==='<='?v<=r:o==='=='?v==r:v!=r } return v };
 const and=()=>{ let v=cmp(); while(pk()==='&&'){ nx(); const r=cmp(); v=v&&r } return v };
 const or=()=>{ let v=and(); while(pk()==='||'){ nx(); const r=and(); v=v||r } return v };
 const tern=()=>{ const c=or(); if(pk()==='?'){ nx(); const a=tern(); if(nx()!==':') throw 0; const b=tern(); return c?a:b } return c };
 const v=tern(); if(p<T.length) throw 0; if(typeof v==='number'&&!isFinite(v)) throw 0; return v }

/* 解析：允许半截输入。最后一个没写完的标签丢掉，没闭合的元素标 open */
function guTagEnd(s,i){ let q=null,d=0; for(let j=i+1;j<s.length;j++){ const c=s[j]; if(q){ if(c===q) q=null; continue } if(c==='"'||c==="'"){ q=c; continue } if(c==='{'){ d++; continue } if(c==='}'){ d--; continue } if(c==='>'&&d<=0) return j } return -1 }
function guAttrs(s){ const a=Object.create(null), re=/([A-Za-z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}))?/g; let m; while((m=re.exec(s))) a[m[1]]=m[2]!=null?m[2]:m[3]!=null?m[3]:m[4]!=null?{x:m[4]}:true; return a }
// The full and streaming entries share this lexer. Only an unfinished token is revisited.
function createMarkupParser(){
 const root={t:'#root',a:{},k:[]}, st=[root], errors=[],parents=new WeakMap();
 let src='', i=0, rawNode=null, parsedChars=0,tagScan=null,scannedChars=0;
 const top=()=>st[st.length-1];
 function text(value){
  if(!value)return;
  const last=top().k.at(-1);
  if(last?.t==='#text')last.v+=value;
  else top().k.push({t:'#text',v:value});
 }
 function append(delta){
  src+=delta;workCounts.parse_chars+=delta.length; const pending=[];
  while(i<src.length){
   if(rawNode){
    const end=src.indexOf('</App>',i);
    if(end<0){
     const stop=Math.max(i,src.length-5);rawNode.raw+=src.slice(i,stop);parsedChars+=stop-i;i=stop;
     break;
    }
    rawNode.raw+=src.slice(i,end);parsedChars+=end+6-i;i=end+6;delete rawNode.open;rawNode=null;continue;
   }
   const lt=src.indexOf('<',i);
   if(lt<0){
    const tail=src.slice(i), open=tail.lastIndexOf('{');
    const stop=open>tail.lastIndexOf('}')?i+open:src.length;
    text(src.slice(i,stop));parsedChars+=stop-i;i=stop;
    if(i<src.length)pending.push('表达式尚未写完');break;
   }
   text(src.slice(i,lt));parsedChars+=lt-i;i=lt;
   if(!/[A-Za-z\/]/.test(src[lt+1]||'')){
    if(lt+1>=src.length)break;text('<');i++;parsedChars++;continue;
   }
   if(!tagScan||tagScan.start!==lt)tagScan={start:lt,pos:lt+1,quote:null,depth:0};
   let gt=-1;
   for(;tagScan.pos<src.length;tagScan.pos++){
    const c=src[tagScan.pos];scannedChars++;
    if(tagScan.quote){if(c===tagScan.quote)tagScan.quote=null;continue;}
    if(c==='"'||c==="'"){tagScan.quote=c;continue;}
    if(c==='{'){tagScan.depth++;continue;}
    if(c==='}'){tagScan.depth--;continue;}
    if(c==='>'&&tagScan.depth<=0){gt=tagScan.pos;break;}
   }
   if(gt<0){pending.push('标签尚未写完');break;}
   tagScan=null;
   const raw=src.slice(lt+1,gt).trim();parsedChars+=gt+1-i;i=gt+1;
   if(raw[0]==='/'){
    const nm=raw.slice(1).trim(),at=st.map(x=>x.t).lastIndexOf(nm);
    if(at>0){if(at!==st.length-1)errors.push(`结束标签 </${nm}> 前还有未闭合元素`);st.length=at;}
    else errors.push(`多余的结束标签 </${nm}>，已忽略`);
    continue;
   }
   const self=raw.endsWith('/'),body=self?raw.slice(0,-1):raw,nm=body.match(/^[A-Za-z]\w*/)[0];
   const attr=body.slice(nm.length),rest=attr.replace(/([A-Za-z_][\w-]*)(?:\s*=\s*(?:"[^"]*"|'[^']*'|\{[^}]*\}))?/g,'');
   if(rest.trim())errors.push(`<${nm}> 的属性语法不合法`);
   const node={t:nm,a:guAttrs(attr),k:[]};parents.set(node,{parent:top(),index:top().k.length});top().k.push(node);
   if(nm==='App'&&!self){node.raw='';node.open=true;rawNode=node;continue;}
   if(!self)st.push(node);
  }
  // Open markers are derived each time, leaving closed syntax nodes stable.
  for(const n of opened)delete n.open;
  opened=[...st.slice(1)];for(const n of opened)n.open=true;
  const D=[...errors,...pending];if(st.length>1)D.push('元素尚未闭合');
  if(rawNode){rawNode.open=true;return {root:withRawTail(root,rawNode,src.slice(i)),D,parsedChars,scannedChars};}
  return {root,D,parsedChars,scannedChars};
 }
 let opened=[];
 // App's held delimiter suffix belongs to its raw preview, never to the host parser.
 function withRawTail(n,target,tail){
  let child=target,copy={...target,raw:target.raw+tail};
  while(child!==n){const link=parents.get(child),children=link.parent.k.slice();children[link.index]=copy;copy={...link.parent,k:children};child=link.parent;}
  return copy;
 }
 return {append};
}
function guParse(src){return createMarkupParser().append(src);}

/* 校验：按目录清洗属性；key 用原始位置，流式变长时保持稳定 */
const checkedSyntax=new WeakMap(),openChecks=new WeakMap();
function guCheck(n,D,key,catalog){
 const cat=resolveCatalog(catalog);
 if(n.t!=='#root'&&n.t!=='#text'&&!n.open){
  const cached=checkedSyntax.get(n);if(cached?.key===key&&cached?.catalog===cat){D.push(...cached.diagnostics);return cached.node;}
  const diagnostics=[],node=guCheckNode(n,diagnostics,key,null,null,cat);checkedSyntax.set(n,{key,catalog:cat,node,diagnostics});D.push(...diagnostics);return node;
 }
 const prior=openChecks.get(n);const entry={catalog:cat};const result=guCheckNode(n,D,key,prior?.catalog===cat?prior:null,entry,cat);openChecks.set(n,entry);return result;
}
function guCheckNode(n,D,key,prior,entry,cat=DEFAULT_MERGED_CATALOG){
 workCounts.check_nodes++;
 const diagnosticStart=D.length;
 if(n.t==='#text') return n;
 const c=n.t==='#root'?{p:{}}:own(cat,n.t)?cat[n.t]:null; if(!c){ D.push(`不认识的组件 <${n.t}>，已去掉`); return null }
 const a={};
 for(const [p,v] of Object.entries(n.a)){ const ty=own(c.p,p)?c.p[p]:undefined; let out, ok=ty!==undefined;
  if(ok){ if(Array.isArray(ty)){ ok=ty.includes(v); out=v }
   else if(ty==='s'){ ok=v!==true; out=v }
   else if(ty==='n'){ if(typeof v==='object') out=v; else { out=+v; ok=v!==true&&v!==''&&isFinite(out) } }
   else if(ty==='b'){ ok=v===true||v==='true'||v==='false'; out=v===true||v==='true' }
   else if(ty==='id'){ ok=typeof v==='string'&&/^[A-Za-z_]\w*$/.test(v)&&!['__proto__','prototype','constructor','__cl'].includes(v); out=v }
   else if(ty==='x'){ ok=v!==true; out=typeof v==='object'?v.x:v } }
  if(ok) a[p]=out; else D.push(`<${n.t}> 的属性 ${p}${ty===undefined?' 不在目录里':' 值不合法'}，已去掉`) }
 const miss=(c.need||[]).filter(p=>!(p in a));
 if(miss.length){ if(!n.open) D.push(`<${n.t}> 缺 ${miss.join('、')}，这一块没画`); return null }
 const invalid=D.length>diagnosticStart;
 let k=[];
 if(!c.raw){
  const start=prior?Math.max(0,prior.count-(prior.lastMutable?1:0)):0;
  const results=prior?prior.results.slice(0,start):[],diagnostics=prior?prior.diagnostics.slice(0,start):[];
  for(let i=start;i<n.k.length;i++){const errors=[];results[i]=guCheck(n.k[i],errors,key+'.'+i,cat);diagnostics[i]=errors;}
  for(const errors of diagnostics)D.push(...errors);
  k=results.filter(Boolean);
  if(entry)Object.assign(entry,{count:n.k.length,lastMutable:n.k.at(-1)?.open||n.k.at(-1)?.t==='#text',results,diagnostics});
 }
 const result=prior?.node||{};
 Object.assign(result,{t:n.t,a,k,key,invalid,raw:n.raw,open:n.open,leaf:n.open&&!k.at(-1)?.open});if(entry)entry.node=result;return result; }

const defaultsCache=new WeakMap(),openDefaults=new WeakMap();
function* guDefaults(n){
 const stable=!n.open&&n.t!=='#root'&&n.t!=='#text',cached=stable&&defaultsCache.get(n);
 if(cached){workCounts.cache_hits++;return cached;}
 workCounts.init_nodes++;yield;
 const prior=!stable&&openDefaults.get(n);
 const defaults={values:[],checklists:[]};
 if(n.t==='Slider')defaults.values.push([n.a.name,typeof n.a.value==='number'?n.a.value:typeof n.a.min==='number'?n.a.min:0]);
 if(n.t==='Choice'){const options=String(n.a.options).split('|').map(x=>x.trim()).filter(Boolean);defaults.values.push([n.a.name,n.a.value&&options.includes(n.a.value)?n.a.value:options[0]||'']);}
 if(n.t==='Checklist')defaults.checklists.push([n.a.name,n.k.filter(x=>x.t==='Item').map(it=>!!it.a.done)]);
 if(n.t==='TextInput'){const raw=n.a.value??n.a.default;defaults.values.push([n.a.name,raw!=null&&typeof raw!=='object'?String(raw):'']);}
 if(n.t==='NumberInput'){const raw=n.a.value??n.a.default??n.a.min;const num=typeof raw==='number'?raw:(typeof raw==='string'&&raw.trim()!==''?Number(raw):NaN);defaults.values.push([n.a.name,Number.isFinite(num)?num:'']);}
 if(n.t==='Tabs'&&n.a.name){
  const tabs=(n.k||[]).filter(x=>x.t==='Tab'||x.t==='TabPanel');
  const first=tabs[0];
  const firstId=first?String(first.a.id??first.a.value??first.a.name??first.a.label??first.a.title??'0'):'';
  const raw=n.a.active??n.a.value??n.a.default;
  defaults.values.push([n.a.name,raw!=null&&typeof raw!=='object'?String(raw):firstId]);
 }
 if(n.t==='Fold'&&n.a.name){defaults.values.push([n.a.name,Boolean(n.a.open||n.a.expanded)]);}
 const start=prior?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 const children=prior?prior.children.slice(0,start):[];
 for(let i=start;i<(n.k||[]).length;i++)children[i]=yield* guDefaults(n.k[i]);
 for(const childDefaults of children){defaults.values.push(...childDefaults.values);defaults.checklists.push(...childDefaults.checklists);}
 if(!stable)openDefaults.set(n,{count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text',children});
 if(stable)defaultsCache.set(n,defaults);return defaults;
}
function guInit(n,S){const defaults=drain(guDefaults(n));for(const [name,value]of defaults.values)if(!own(S,name))S[name]=value;
 for(const [name,values]of defaults.checklists){const arr=S.__cl[name]||=[];values.forEach((value,i)=>{if(arr[i]===undefined)arr[i]=value;});}}
function guScope(S){ const o={}; Object.keys(S).forEach(k=>{ if(k!=='__cl') o[k]=S[k] }); Object.entries(S.__cl).forEach(([k,arr])=>{ const d=arr.filter(Boolean).length; o[k]={done:d,total:arr.length,left:arr.length-d} }); return o }

const guShow=v=>typeof v==='number'?(+v.toFixed(2)).toLocaleString('zh-CN'):typeof v==='boolean'?(v?'是':'否'):String(v);
function guX(X,e){ try{ return guEval(e,X.scope) }catch(_){ X.errs.add(`算不出 {${e}}`); return '…' } }
const guI=(s,X)=>String(s).replace(/\{([^{}]*)\}/g,(_,e)=>guShow(guX(X,e)));
const guV=(v,X)=>typeof v==='object'&&v?guX(X,v.x):typeof v==='string'?guI(v,X):v;
const guN=(v,X,d)=>{ const r=+guV(v,X); return v==null||!isFinite(r)?d:r };
const guTxt=n=>n.k.filter(x=>x.t==='#text').map(x=>x.v).join('').trim();
const guPend=n=>n.leaf?`<div class="gu-pend" data-k="${n.key}.p" aria-hidden="true"></div>`:'';
const childHTML=new WeakMap();
const guKids=(n,X)=>{
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision,X.renderRevision]),prior=childHTML.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 let html=start?prior.ends[start-1]:'';const ends=prior?.signature===signature?prior.ends.slice(0,start):[];
 const actionEnds=prior?.signature===signature?prior.actionEnds.slice(0,start):[],errorEnds=prior?.signature===signature?prior.errorEnds.slice(0,start):[];
 if(start){Object.assign(X.acts,actionEnds[start-1]);for(const error of errorEnds[start-1])X.errs.add(error);}
 for(let i=start;i<n.k.length;i++){html+=guR(n.k[i],X);ends[i]=html;actionEnds[i]={...X.acts};errorEnds[i]=[...X.errs];}
 childHTML.set(n,{signature,count:n.k.length,mutable:n.k.at(-1)?.open||n.k.at(-1)?.t==='#text',ends,actionEnds,errorEnds});return html+guPend(n);
};
const guOn=(X,e)=>{ const v=guX(X,e); return v!=='…'&&!!v };
const guAttr=(X,n)=>`data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-presentation-key="${esc(X.identity.presentation_key||'')}" data-stream-message-id="${esc(X.identity.stream_message_id||'')}" data-content-generation="${X.identity.content_generation||0}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}" data-name="${esc(n.a.name)}"`;
const controlReqKey=(X,act,name,target)=>JSON.stringify([X.identity.session_id||'',X.identity.message_id||X.identity.presentation_key||'',X.identity.block_id||'',X.identity.state_revision||0,act,name,target??null]);
const actionReqKey=(X,key,kind)=>JSON.stringify([X.identity.session_id||'',X.identity.message_id||X.identity.presentation_key||'',X.identity.block_id||'',X.identity.state_revision||0,key,kind]);
const renderKeyOf=(n,X)=>`${X.identity.render_prefix||X.mid}:${n.key}`;

function leafCtxOf(n,X){
 const scope={session_id:X.identity.session_id||'',message_id:X.identity.message_id||'',presentation_key:X.identity.presentation_key||'',run_id:X.identity.run_id||''};
 const scopedResolve=typeof X.resolveRef==='function'?(ref,scopeOverride)=>X.resolveRef(ref,scopeOverride||scope):X.resolveRef;
 return {
  mid:X.mid,
  renderKey:renderKeyOf(n,X),
  key:n.key,
  identity:X.identity,
  session_id:scope.session_id,
  message_id:scope.message_id,
  presentation_key:scope.presentation_key,
  live:X.live,
  done:!X.live,
  leaves:X.leaves,
  resolveRef:scopedResolve,
  emit:X.emit,
  esc,
 };
}

function lookupRef(ref,X){
 if(!ref||typeof X.resolveRef!=='function') return null;
 try {
  const res=X.resolveRef(ref,{session_id:X.identity.session_id||'',message_id:X.identity.message_id||'',presentation_key:X.identity.presentation_key||'',run_id:X.identity.run_id||''});
  return res&&typeof res==='object'?res:null;
 } catch { return null; }
}

function wrapLeafHTML(raw,n,X,fallbackClass){
 const rk=renderKeyOf(n,X);
 const trimmed=String(raw??'').trim();
 if(!trimmed) return '';
 if(/data-render-key="/.test(trimmed)) return trimmed;
 if(/^<[A-Za-z][\w-]*/.test(trimmed)) {
  return trimmed.replace(/^<([A-Za-z][\w-]*)/,`<$1 data-render-key="${esc(rk)}" data-k="${n.key}"`);
 }
 return `<div class="${esc(fallbackClass)}" data-render-key="${esc(rk)}" data-k="${n.key}">${trimmed}</div>`;
}

function evalOptStr(v,X){ return v!=null?String(guV(v,X)):''; }
function evalOptNum(v,X){ if(v==null)return undefined; const n=+guV(v,X); return isFinite(n)?n:undefined; }

function imagePropsOf(n,X){
 const ref=evalOptStr(n.a.ref,X);
 const resolved=lookupRef(ref,X);
 const verified=Boolean(resolved&&resolved.status!=='unverified');
 return {
  ref,
  src:verified?safeMediaUrl(resolved.image_url||resolved.src||''):'',
  thumb:verified?safeMediaUrl(resolved.thumbnail_url||resolved.thumb||''):'',
  alt:evalOptStr(n.a.alt,X)||resolved?.alt||resolved?.title||evalOptStr(n.a.title,X)||'图片',
  caption:evalOptStr(n.a.caption,X)||resolved?.caption||'',
  title:evalOptStr(n.a.title,X)||resolved?.title||'',
  source:evalOptStr(n.a.source,X)||resolved?.provider||resolved?.source||'',
  source_ref:evalOptStr(n.a.source_ref,X)||resolved?.source_ref||'',
  source_url:safeHref(evalOptStr(n.a.source_url,X)||resolved?.source_url||''),
  category:evalOptStr(n.a.category,X)||resolved?.visual_category||'',
  width:evalOptNum(n.a.width,X)??(Number.isFinite(Number(resolved?.width))?Number(resolved.width):undefined),
  height:evalOptNum(n.a.height,X)??(Number.isFinite(Number(resolved?.height))?Number(resolved.height):undefined),
  aspect:evalOptStr(n.a.aspect,X),
  align:n.a.align||'inline',
  status:verified?(resolved.status||'active'):'unverified',
  resolved:verified?resolved:null,
  key:n.key,
  renderKey:renderKeyOf(n,X),
 };
}

function renderFallbackImage(props,n,X,tag='figure',cls='gu-image'){
 const rk=renderKeyOf(n,X);
 const verified=Boolean(props.resolved);
 const displaySrc=props.thumb||props.src;
 const dimAttrs=(props.width>0&&props.height>0)
  ?` width="${Math.round(props.width)}" height="${Math.round(props.height)}" style="aspect-ratio:${Math.round(props.width)}/${Math.round(props.height)}"`
  :(props.aspect&&/^\d+(?:\.\d+)?\s*\/\s*\d+(?:\.\d+)?$/.test(props.aspect)?` style="aspect-ratio:${esc(props.aspect)}"`:'');
 if(!verified){
  return `<${tag} class="${cls} gu-img-unverified" data-render-key="${esc(rk)}" data-k="${n.key}" data-align="${esc(props.align||'inline')}" data-media-slot="true" data-ref="${esc(props.ref)}" data-ref-status="unverified" data-media-state="unverified"><div class="gu-img-fallback">${esc(props.title||props.caption||props.alt||'未核实图片引用')} <small>(${esc(props.ref)})</small></div></${tag}>`;
 }
 if(props.status==='remote_unavailable'||!displaySrc){
  const srcLink=props.source_url?` <a class="md-link" href="${esc(props.source_url)}" target="_blank" rel="noopener noreferrer">查看原出处</a>`:'';
  return `<${tag} class="${cls} gu-img-unavailable" data-render-key="${esc(rk)}" data-k="${n.key}" data-align="${esc(props.align||'inline')}" data-media-slot="true" data-ref="${esc(props.ref)}" data-ref-status="remote_unavailable" data-media-state="error"><div class="gu-img-fallback">${esc(props.title||props.caption||props.alt)}（原图暂不可访问）${srcLink}</div></${tag}>`;
 }
 const meta=props.caption||props.title||props.source;
 return `<${tag} class="${cls}" data-render-key="${esc(rk)}" data-k="${n.key}" data-align="${esc(props.align||'inline')}" data-media-slot="true" data-ref="${esc(props.ref)}" data-ref-status="verified" data-media-state="loading" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}"><button type="button" class="gu-img-trigger" data-mimi-media-open="true" data-ref="${esc(props.ref)}" data-src="${esc(props.src||displaySrc)}" data-thumb="${esc(props.thumb)}" data-alt="${esc(props.alt)}" data-caption="${esc(props.caption)}" data-title="${esc(props.title)}" data-source-ref="${esc(props.source_ref)}" data-source-url="${esc(props.source_url)}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}"><img class="gu-img-el" data-gu-media-img="true" loading="lazy" decoding="async" referrerpolicy="no-referrer" src="${esc(displaySrc)}" alt="${esc(props.alt)}"${dimAttrs}></button>${meta?`<figcaption class="gu-img-cap">${props.title?`<b>${esc(props.title)}</b>`:''}${props.caption?`<span>${esc(props.caption)}</span>`:''}${props.source_url?` <a class="md-link" href="${esc(props.source_url)}" target="_blank" rel="noopener noreferrer">${esc(props.source||'出处')}</a>`:props.source?` <small>${esc(props.source)}</small>`:''}</figcaption>`:''}<div class="gu-img-err-msg" hidden>图片加载失败${props.source_url?` · <a class="md-link" href="${esc(props.source_url)}" target="_blank" rel="noopener noreferrer">原出处</a>`:''}</div></${tag}>`;
}

function formatBytes(bytes){
 if(!Number.isFinite(bytes)||bytes<0)return '';
 if(bytes<1024)return `${Math.round(bytes)} B`;
 if(bytes<1048576)return `${(bytes/1024).toFixed(1)} KB`;
 return `${(bytes/1048576).toFixed(1)} MB`;
}

// Bounded helpers for V17M incremental primitives (zero eval, zero arbitrary network, zero unescaped HTML).
function safeGridGap(raw){
 if(!raw) return '10px';
 const s=String(raw).trim().toLowerCase();
 if(s==='sm') return '6px';
 if(s==='md') return '10px';
 if(s==='lg') return '16px';
 const num=Number.parseFloat(s);
 if(Number.isFinite(num)) return `${Math.max(4,Math.min(32,Math.round(num)))}px`;
 return '10px';
}

export function parseDataListProp(rawItems){
 if(rawItems==null||rawItems==='') return {items:[],invalid:false,count:0};
 const str=String(rawItems).trim();
 if(!str) return {items:[],invalid:false,count:0};
 if(str[0]==='['||str[0]==='{'){
  try{
   const parsed=JSON.parse(str);
   const list=Array.isArray(parsed)?parsed:(parsed&&typeof parsed==='object'?Object.entries(parsed).map(([k,v])=>({label:k,value:v})):null);
   if(!list) return {items:[],invalid:true,count:0};
   const items=[];
   for(const entry of list){
    if(entry==null) continue;
    if(typeof entry!=='object'){
     items.push({label:redactSecrets(String(entry)),value:'',sub:'',status:'',tone:'plain',url:''});
    } else {
     const label=String(entry.label??entry.title??entry.name??entry.key??'');
     const rawVal=entry.value??entry.detail??entry.summary??'';
     const safeVal=isSecretKey(label)?'[REDACTED]':(typeof rawVal==='object'&&rawVal!==null?redactSecrets(JSON.stringify(rawVal)):redactSecrets(String(rawVal??'')));
     items.push({
      label:redactSecrets(label),
      value:safeVal,
      sub:redactSecrets(String(entry.sub??entry.meta??'')),
      status:redactSecrets(String(entry.status??'')),
      tone:['plain','ok','warn','error'].includes(entry.tone)?entry.tone:'plain',
      url:entry.url||entry.source_url?safeHref(String(entry.url||entry.source_url)):'',
     });
    }
   }
   return {items,invalid:false,count:items.length};
  }catch{
   return {items:[],invalid:true,count:0};
  }
 }
 const parts=str.split('|').map(x=>x.trim()).filter(Boolean);
 return {
  items:parts.map(part=>{
   const idx=part.indexOf(':');
   if(idx>0){
    const label=redactSecrets(part.slice(0,idx).trim());
    const val=part.slice(idx+1).trim();
    return {label,value:isSecretKey(label)?'[REDACTED]':redactSecrets(val),sub:'',status:'',tone:'plain',url:''};
   }
   return {label:redactSecrets(part),value:'',sub:'',status:'',tone:'plain',url:''};
  }),
  invalid:false,
  count:parts.length,
 };
}

export function extractChartData(n,X){
 const points=[];
 let invalid=false;
 const pushPoint=(label,rawVal,tone='plain',seriesName='')=>{
  const num=typeof rawVal==='number'?rawVal:(rawVal!==''&&rawVal!=null?Number(rawVal):NaN);
  if(!Number.isFinite(num)) return;
  points.push({
   label:redactSecrets(String(label??'')),
   value:num,
   tone:['plain','ok','warn'].includes(tone)?tone:'plain',
   series:redactSecrets(String(seriesName||'')),
  });
 };
 const rawData=n.a.data??n.a.points??n.a.series;
 if(rawData!=null&&rawData!==''){
  const src=typeof rawData==='string'?rawData:String(guV(rawData,X)??'');
  const trimmed=src.trim();
  if(trimmed[0]==='['||trimmed[0]==='{'){
   try{
    const parsed=JSON.parse(trimmed);
    if(Array.isArray(parsed)){
     for(const item of parsed){
      if(!item||typeof item!=='object') continue;
      pushPoint(item.label??item.name??item.x??item.category??'',item.value??item.y??item.count,item.tone);
     }
    } else if(parsed&&typeof parsed==='object'){
     if(Array.isArray(parsed.series)){
      for(const s of parsed.series){
       if(!s||typeof s!=='object') continue;
       const pts=Array.isArray(s.data)?s.data:(Array.isArray(s.points)?s.points:[]);
       for(const pt of pts){
        if(pt&&typeof pt==='object') pushPoint(pt.label??pt.x??pt.name??'',pt.value??pt.y,pt.tone??s.tone,s.name??s.label);
        else pushPoint('',pt,s.tone,s.name??s.label);
       }
      }
     } else if(Array.isArray(parsed.points)){
      for(const pt of parsed.points){
       if(pt&&typeof pt==='object') pushPoint(pt.label??pt.x??pt.name??'',pt.value??pt.y,pt.tone);
      }
     } else {
      for(const [k,v] of Object.entries(parsed)){
       if(FORBIDDEN_KEYS.has(k)||isSecretKey(k)) continue;
       pushPoint(k,v);
      }
     }
    } else {
     invalid=true;
    }
   }catch{
    invalid=true;
   }
  } else if(trimmed.includes(':')){
   for(const part of trimmed.split('|').map(x=>x.trim()).filter(Boolean)){
    const idx=part.indexOf(':');
    if(idx>0) pushPoint(part.slice(0,idx).trim(),part.slice(idx+1).trim());
   }
  } else if(trimmed){
   invalid=true;
  }
 }
 for(const child of n.k||[]){
  if(child.t==='Series'){
   const sName=child.a.name||child.a.label?evalOptStr(child.a.name??child.a.label,X):'';
   const sTone=child.a.tone||'plain';
   for(const pt of child.k||[]){
    if(['Point','Bar'].includes(pt.t)){
     const lbl=evalOptStr(pt.a.label??pt.a.x??pt.a.name,X);
     const v=evalOptNum(pt.a.value??pt.a.y,X);
     if(v!==undefined) pushPoint(lbl,v,pt.a.tone||sTone,sName);
    }
   }
  } else if(['Point','Bar'].includes(child.t)){
   const lbl=evalOptStr(child.a.label??child.a.x??child.a.name,X);
   const v=evalOptNum(child.a.value??child.a.y,X);
   if(v!==undefined) pushPoint(lbl,v,child.a.tone||'plain');
  }
 }
 return {points,invalid};
}

function renderChartGeometry(kind,points,{title,unit,height,minOpt,maxOpt}){
 const capped=points.slice(0,GENUI_BUDGETS.maxChartPoints);
 const vals=capped.map(p=>p.value);
 const rawMin=minOpt!==undefined?minOpt:Math.min(0,...vals);
 const rawMax=maxOpt!==undefined?maxOpt:Math.max(0,...vals);
 const span=rawMax>rawMin?(rawMax-rawMin):Math.max(1,Math.abs(rawMax)||1);
 const lo=rawMin;
 const hi=rawMax>rawMin?rawMax:rawMin+span;
 const W=420;
 const H=Math.max(100,Math.min(360,Math.round(height||180)));
 const ariaLabel=`${title||'图表'}（${capped.length} 项数据）`;
 if(kind==='hbar'){
  const rowH=26,padT=10,padB=10,labelW=92,valW=64;
  const svgH=Math.max(72,Math.min(380,padT+padB+capped.length*rowH));
  const barAreaW=W-labelW-valW-12;
  const rows=capped.map((pt,idx)=>{
   const y=padT+idx*rowH;
   const ratio=Math.max(0,Math.min(1,(pt.value-lo)/(hi-lo)));
   const bw=Math.max(2,+(ratio*barAreaW).toFixed(1));
   const textVal=guShow(pt.value)+unit;
   return `<g><text class="gu-chart-lbl" x="${labelW-6}" y="${y+16}" text-anchor="end">${esc(pt.label.slice(0,12))}</text><rect class="gu-chart-bar" data-tone="${esc(pt.tone)}" x="${labelW}" y="${y+4}" width="${bw}" height="16"><title>${esc(pt.label)}: ${esc(textVal)}</title></rect><text class="gu-chart-val" x="${labelW+bw+6}" y="${y+16}">${esc(textVal)}</text></g>`;
  }).join('');
  return `<svg class="gu-chart-svg" role="img" aria-label="${esc(ariaLabel)}" viewBox="0 0 ${W} ${svgH}">${rows}</svg>`;
 }
 const padL=36,padR=16,padT=22,padB=28;
 const plotW=W-padL-padR,plotH=H-padT-padB;
 const yOf=v=>+(padT+plotH-((v-lo)/(hi-lo))*plotH).toFixed(1);
 const baseY=yOf(Math.max(lo,Math.min(hi,0)));
 const gridLines=[0,0.5,1].map(f=>{
  const gy=+(padT+plotH*(1-f)).toFixed(1);
  const gv=lo+(hi-lo)*f;
  return `<line class="gu-chart-grid" x1="${padL}" y1="${gy}" x2="${W-padR}" y2="${gy}"/><text class="gu-chart-lbl" x="${padL-6}" y="${gy+4}" text-anchor="end">${esc(guShow(gv))}</text>`;
 }).join('');
 if(kind==='line'){
  const stepX=capped.length>1?plotW/(capped.length-1):0;
  const coords=capped.map((pt,idx)=>({
   x:+(capped.length===1?padL+plotW/2:padL+idx*stepX).toFixed(1),
   y:yOf(pt.value),
   pt,
  }));
  const poly=coords.map(c=>`${c.x},${c.y}`).join(' ');
  const dots=coords.map(c=>{
   const textVal=guShow(c.pt.value)+unit;
   return `<g><circle class="gu-chart-dot" cx="${c.x}" cy="${c.y}" r="3.5"><title>${esc(c.pt.label)}: ${esc(textVal)}</title></circle><text class="gu-chart-val" x="${c.x}" y="${Math.max(12,c.y-7)}" text-anchor="middle">${esc(textVal)}</text><text class="gu-chart-lbl" x="${c.x}" y="${H-8}" text-anchor="middle">${esc(c.pt.label.slice(0,10))}</text></g>`;
  }).join('');
  return `<svg class="gu-chart-svg" role="img" aria-label="${esc(ariaLabel)}" viewBox="0 0 ${W} ${H}">${gridLines}<line class="gu-chart-axis" x1="${padL}" y1="${baseY}" x2="${W-padR}" y2="${baseY}"/>${coords.length>1?`<polyline class="gu-chart-line" points="${poly}"/>`:''}${dots}</svg>`;
 }
 // Vertical bar chart (default)
 const slotW=plotW/Math.max(1,capped.length);
 const barW=Math.max(8,Math.min(44,+(slotW*0.64).toFixed(1)));
 const bars=capped.map((pt,idx)=>{
  const cx=+(padL+idx*slotW+slotW/2).toFixed(1);
  const y=yOf(pt.value);
  const top=Math.min(y,baseY);
  const bh=Math.max(2,+Math.abs(baseY-y).toFixed(1));
  const textVal=guShow(pt.value)+unit;
  return `<g><rect class="gu-chart-bar" data-tone="${esc(pt.tone)}" x="${+(cx-barW/2).toFixed(1)}" y="${top}" width="${barW}" height="${bh}"><title>${esc(pt.label)}: ${esc(textVal)}</title></rect><text class="gu-chart-val" x="${cx}" y="${Math.max(12,top-5)}" text-anchor="middle">${esc(textVal)}</text><text class="gu-chart-lbl" x="${cx}" y="${H-8}" text-anchor="middle">${esc(pt.label.slice(0,10))}</text></g>`;
 }).join('');
 return `<svg class="gu-chart-svg" role="img" aria-label="${esc(ariaLabel)}" viewBox="0 0 ${W} ${H}">${gridLines}<line class="gu-chart-axis" x1="${padL}" y1="${baseY}" x2="${W-padR}" y2="${baseY}"/>${bars}</svg>`;
}

const GU_R={
 Card:(n,X)=>`<section class="gu-card" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-tone="${n.a.tone||'plain'}">${n.a.title||n.a.sub?`<header>${n.a.title?`<b>${esc(guV(n.a.title,X))}</b>`:''}${n.a.sub?`<span>${esc(guV(n.a.sub,X))}</span>`:''}</header>`:''}${guKids(n,X)}</section>`,
 Row:(n,X)=>`<div class="gu-row" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${guKids(n,X)}</div>`,
 Stat:(n,X)=>`<div class="gu-stat" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-tone="${n.a.tone||'plain'}"><span>${esc(guV(n.a.label,X))}</span><b>${esc(guV(n.a.value,X))}</b>${n.a.sub?`<small>${esc(guV(n.a.sub,X))}</small>`:''}</div>`,
 Text:(n,X)=>`<p class="gu-text${n.a.muted?' muted':''}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Slider:(n,X)=>{ const v=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):n.a.name, u=n.a.unit?guV(n.a.unit,X):'';
  return `<label class="gu-slider" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><span>${esc(l)}</span><input type="range" min="${guN(n.a.min,X,0)}" max="${guN(n.a.max,X,10)}" step="${guN(n.a.step,X,1)}" value="${esc(v)}" data-gu-slider ${guAttr(X,n)} data-request-key="${esc(controlReqKey(X,'gu:slider',n.a.name,v))}" aria-label="${esc(l)}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}><output>${esc(guShow(v)+u)}</output></label>` },
 Choice:(n,X)=>{ const o=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean), cur=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):'';
  return `<div class="gu-choice" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${l?`<span>${esc(l)}</span>`:''}<div class="gu-seg" role="group" aria-label="${esc(l||n.a.name)}">${o.map(x=>`<button type="button" data-k="${n.key}:${esc(x)}" data-act="gu-pick" ${guAttr(X,n)} data-v="${esc(x)}" data-request-key="${esc(controlReqKey(X,'gu-pick',n.a.name,x))}" aria-pressed="${x===cur}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}>${esc(x)}</button>`).join('')}</div></div>` },
 Checklist:(n,X)=>{ const arr=X.S.__cl[n.a.name]||[], it=n.k.filter(x=>x.t==='Item'), d=it.filter((_,i)=>arr[i]).length;
  return `<div class="gu-check" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><div class="gu-ch-h"><span>${d}/${it.length} 完成</span><div class="gu-meter"><i style="--w:${it.length?(d/it.length*100).toFixed(1):0}%"></i></div></div>${it.map((x,i)=>`<button type="button" class="gu-item" role="checkbox" aria-checked="${!!arr[i]}" data-render-key="${esc(renderKeyOf(x,X))}" data-k="${x.key}" data-act="gu-tick" ${guAttr(X,n)} data-i="${i}" data-request-key="${esc(controlReqKey(X,'gu-tick',n.a.name,{index:i,checked:!arr[i]}))}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}><span class="box">${ic('check')}</span><span class="tx"><b>${esc(guI(guTxt(x),X))}</b>${x.a.sub?`<small>${esc(guV(x.a.sub,X))}</small>`:''}</span></button>`).join('')}${guPend(n)}</div>` },
 Item:(n,X)=>`<p class="gu-text" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">· ${esc(guI(guTxt(n),X))}</p>`,
 Table:(n,X)=>{ const c=String(guV(n.a.cols,X)).split('|'), rows=n.k.filter(x=>x.t==='Tr');
  return `<div class="gu-tw" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><table><thead><tr>${c.map(x=>`<th>${esc(x.trim())}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr class="${r.a.hl?'hl':''}" data-render-key="${esc(renderKeyOf(r,X))}" data-k="${r.key}">${guI(guTxt(r),X).split('|').map(x=>`<td>${esc(x.trim())}</td>`).join('')}</tr>`).join('')}</tbody></table>${guPend(n)}</div>` },
 Tr:(n,X)=>`<p class="gu-text" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Bars:(n,X)=>{ const bs=n.k.filter(x=>x.t==='Bar'), v=bs.map(b=>guN(b.a.value,X,0)), mx=Math.max(1,...v), u=n.a.unit?guV(n.a.unit,X):'';
  return `<div class="gu-bars" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${bs.map((b,i)=>`<div class="gu-bar" data-render-key="${esc(renderKeyOf(b,X))}" data-k="${b.key}"><span>${esc(guV(b.a.label,X))}</span><span class="tr"><i style="--w:${(v[i]/mx*100).toFixed(1)}%"></i></span><b>${esc(u+guShow(v[i]))}</b></div>`).join('')}${guPend(n)}</div>` },
 Bar:()=>'',
 If:(n,X)=>`<div class="gu-if" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${guOn(X,n.a.test)?guKids(n,X):''}</div>`,
 Actions:(n,X)=>`<div class="gu-acts" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${guKids(n,X)}</div>`,
 Button:(n,X)=>{ const turnVal=n.a.turn!=null?guV(n.a.turn,X):null, copyVal=n.a.copy!=null?guV(n.a.copy,X):null; X.acts[n.key]={turn:turnVal,copy:copyVal}; const kind=copyVal!=null&&turnVal==null?'copy':'turn';
  return `<button type="button" class="gu-btn${n.a.primary?' primary':''}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-act="gu-btn" data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-presentation-key="${esc(X.identity.presentation_key||'')}" data-stream-message-id="${esc(X.identity.stream_message_id||'')}" data-content-generation="${X.identity.content_generation||0}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}" data-request-key="${esc(actionReqKey(X,n.key,kind))}"${X.live||n.open?' disabled':''}>${esc(guI(guTxt(n),X)||'好')}</button>` },
 App:(n,X)=>{ if(n.open||X.live) return `<div class="gu-app-wait" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${X.identity.status&&X.identity.status!=='streaming'?'本轮未成功，小工具未启动':'在写小工具…'}</div>`;
  const h=GU_H[X.mid+n.key]||Math.max(40,Math.min(4000,guN(n.a.height,X,160)));
  return `<iframe class="gu-app" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" title="秘秘写的小工具" sandbox="allow-scripts" referrerpolicy="no-referrer" style="height:${h}px" srcdoc="${esc(guDoc(n.raw))}"></iframe>` },

 // Additive VNext16 tags with injectable leaf renderers + clean degraded fallback.
 Image:(n,X)=>{
  const props=imagePropsOf(n,X);
  const leaf=X.leaves?.media?.renderImage;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-image'); }catch{}
  }
  return renderFallbackImage(props,n,X,'figure','gu-image');
 },
 MediaList:(n,X)=>{
  const title=evalOptStr(n.a.title,X);
  const itemNodes=n.k.filter(x=>x.t==='MediaItem'||x.t==='Image');
  const items=itemNodes.map(item=>imagePropsOf(item,X));
  const leaf=X.leaves?.media?.renderMediaList;
  if(typeof leaf==='function'){
   try{ const out=leaf(items,{title},leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-media-list'); }catch{}
  }
  return `<section class="gu-media-list" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<header class="gu-media-list-h"><b>${esc(title)}</b></header>`:''}<div class="gu-media-list-items">${itemNodes.map((item,i)=>renderFallbackImage(items[i],item,X,'article','gu-media-item')).join('')}</div>${guPend(n)}</section>`;
 },
 MediaItem:(n,X)=>{
  const props=imagePropsOf(n,X);
  const leaf=X.leaves?.media?.renderImage;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-media-item'); }catch{}
  }
  return renderFallbackImage(props,n,X,'article','gu-media-item');
 },
 Gallery:(n,X)=>{
  const layout=n.a.layout||'grid';
  const cols=evalOptNum(n.a.cols,X);
  const title=evalOptStr(n.a.title,X);
  const itemNodes=n.k.filter(x=>x.t==='MediaItem'||x.t==='Image');
  const items=itemNodes.map(item=>imagePropsOf(item,X));
  const leaf=X.leaves?.media?.renderGallery;
  if(typeof leaf==='function'){
   try{ const out=leaf(items,{layout,cols,title},leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-gallery'); }catch{}
  }
  const styleAttr=cols>0?` style="--gu-cols:${Math.max(1,Math.min(6,Math.round(cols)))}"`:'';
  return `<section class="gu-gallery" data-layout="${esc(layout)}"${styleAttr} data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<header class="gu-gallery-h"><b>${esc(title)}</b></header>`:''}<div class="gu-gallery-grid">${itemNodes.map((item,i)=>renderFallbackImage(items[i],item,X,'figure','gu-gallery-item')).join('')}</div>${guPend(n)}</section>`;
 },
 Cite:(n,X)=>{
  const ref=evalOptStr(n.a.ref,X);
  const resolved=lookupRef(ref,X);
  const verified=Boolean(resolved&&resolved.status!=='unverified');
  const label=evalOptStr(n.a.label,X)||guI(guTxt(n),X)||resolved?.title||ref;
  const scope=evalOptStr(n.a.scope,X)||resolved?.read_depth||'';
  const props={ref,label,scope,resolved:verified?resolved:null};
  const leaf=X.leaves?.research?.renderInlineCite;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-cite-wrap'); }catch{}
  }
  if(!verified){
   return `<span class="gu-cite gu-cite-unverified" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-ref="${esc(ref)}" data-ref-status="unverified">[${esc(label)}]</span>`;
  }
  const sourceUrl=safeHref(resolved.source_url||resolved.url||'');
  if(sourceUrl){
   const host=websiteHostname(sourceUrl);
   if(host&&!resolved.cached_favicon_url){
    enqueueSiteFaviconResolution([{host,source_url:sourceUrl,source_ref:ref}],{doc:globalThis.document,fetchFn:X.fetchFn,sessionId:X.identity?.session_id});
   }
  }
  return `<button type="button" class="gu-cite" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-ref="${esc(ref)}" data-ref-status="verified" data-mimi-sources-open="true" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}"${sourceUrl?` data-source-url="${esc(sourceUrl)}"`:''}>${esc(label)}</button>`;
 },
 Sources:(n,X)=>{
  const title=evalOptStr(n.a.title,X)||'来源';
  const rawRefs=evalOptStr(n.a.refs,X);
  const refList=[...new Set([
   ...rawRefs.split(/[|,\s]+/).map(s=>s.trim()).filter(Boolean),
   ...n.k.filter(x=>x.t==='Cite').map(c=>evalOptStr(c.a.ref,X)).filter(Boolean),
  ])];
  const entries=refList.map(ref=>{const resolved=lookupRef(ref,X);const verified=Boolean(resolved&&resolved.status!=='unverified');return {ref,verified,resolved:verified?resolved:null};});
  const props={title,refs:refList,entries};
  const leaf=X.leaves?.research?.renderSourcesPanel;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-sources'); }catch{}
  }
  const pendingFavicons=[];
  const sourceIc=(resolved,ref)=>{
   const url=safeHref(resolved?.source_url||resolved?.url||'');
   const host=websiteHostname(url||'');
   const clientCached=(!resolved?.cached_favicon_url&&host)?getCachedSiteFavicon(host):null;
   const html=renderIconHTML({id:host||'source',kind:'source',url:url||undefined,domain:host||undefined,cached_favicon_url:clientCached?clientCached.cached_favicon_url:resolved?.cached_favicon_url,favicon_host:clientCached?clientCached.favicon_host:resolved?.favicon_host,alt:''},{size:14,className:'gu-source-ic'});
   if(host&&url&&html.includes('data-icon-source="system_fallback"')){
    pendingFavicons.push({host,source_url:url,source_ref:ref});
   }
   return html;
  };
  const listHtml=entries.map(({ref,verified,resolved})=>{
   if(!verified) return `<li class="gu-source-item gu-source-unverified" data-ref="${esc(ref)}" data-ref-status="unverified">${renderIconHTML({id:'docs',alt:''},{size:14,className:'gu-source-ic'})}<span>${esc(ref)}（未核实）</span></li>`;
   const url=safeHref(resolved.source_url||resolved.url||'');
   const name=resolved.title||resolved.source_title||ref;
   return `<li class="gu-source-item" data-ref="${esc(ref)}" data-ref-status="verified">${sourceIc(resolved,ref)}${url?`<a class="md-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>`:`<span>${esc(name)}</span>`}${resolved.read_depth?` <small>${esc(resolved.read_depth)}</small>`:''}</li>`;
  }).join('');
  if(pendingFavicons.length>0){
   enqueueSiteFaviconResolution(pendingFavicons,{doc:globalThis.document,fetchFn:X.fetchFn,sessionId:X.identity?.session_id});
  }
  return `<section class="gu-sources" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><header class="gu-sources-h"><b>${esc(title)}</b><button type="button" class="gu-sources-open" data-mimi-sources-open="true" data-refs="${esc(refList.join(','))}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}">查看全部</button></header><ul class="gu-sources-list">${listHtml}</ul>${guPend(n)}</section>`;
 },
 Artifact:(n,X)=>{
  const ref=evalOptStr(n.a.ref,X);
  const resolved=lookupRef(ref,X);
  const isMissing=Boolean(resolved&&(resolved.missing===true||String(resolved.status||'').toLowerCase()==='missing'));
  const resValid=resolved&&!isMissing&&resolved.unverified!==true&&resolved.status!=='unverified'&&!resolved.error?resolved:null;
  const declMatId=evalOptStr(n.a.material_id,X);
  const resMatId=typeof resValid?.material_id==='string'?resValid.material_id:(typeof resValid?.material_ref?.material_id==='string'?resValid.material_ref.material_id:'');
  const declMime=evalOptStr(n.a.mime,X);
  const declStatus=evalOptStr(n.a.status,X);
  const declVer=evalOptStr(n.a.version,X);
  const declPreview=evalOptStr(n.a.preview_url,X);
  const safeDeclPreview=declPreview?safeMediaUrl(declPreview):'';
  const resPreview=resValid?.preview_url?safeMediaUrl(String(resValid.preview_url)):'';
  const resDownload=resValid?.download_url?safeMediaUrl(String(resValid.download_url)):'';
  const resBytesRaw=resValid?.bytes??resValid?.material_ref?.bytes;
  const resBytes=resBytesRaw!==undefined&&resBytesRaw!==null&&resBytesRaw!==''&&Number.isFinite(Number(resBytesRaw))?Number(resBytesRaw):undefined;
  const props={
   ref:ref||undefined,
   material_id:declMatId||resMatId||undefined,
   name:evalOptStr(n.a.name,X),
   mime:declMime||resValid?.mime||resValid?.material_ref?.mime||undefined,
   status:declStatus||(isMissing?'missing':resValid?.status)||undefined,
   version:declVer||resValid?.version||(resValid?.material_ref?.revision!=null?`r${resValid.material_ref.revision}`:undefined),
   bytes:evalOptNum(n.a.bytes,X)??resBytes,
   preview_url:safeDeclPreview||resPreview||undefined,
   download_url:resDownload||undefined,
   sha256:resValid?.sha256||resValid?.material_ref?.sha256||resValid?.result_capsule?.sha256||undefined,
   material_ref:resValid?.material_ref||undefined,
   result_capsule:resValid?.result_capsule||undefined,
   output_ref:resValid?.output_ref||undefined,
   task_id:resValid?.task_id||undefined,
   content_base64:resValid?.content_base64||undefined,
   content:resValid?.content??resValid?.text??undefined,
   versions:Array.isArray(resValid?.versions)?resValid.versions:undefined,
   missing:isMissing||undefined,
   resolved:isMissing?resolved:resValid,
  };
  const leaf=X.leaves?.artifacts?.renderArtifactCard;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-artifact'); }catch{}
  }
  const missingState=isMissing||String(props.status||'').toLowerCase()==='missing';
  const verified=Boolean(!missingState&&(resValid||props.material_ref||props.result_capsule||(!ref&&props.preview_url)));
  const statusLabel=missingState?'missing':(verified?(props.status||'ready'):'unverified');
  const meta=[props.mime,props.version,formatBytes(props.bytes),statusLabel].filter(Boolean).join(' · ');
  const artIcon=renderIconHTML({id:props.mime?.includes('pdf')?'docs':props.mime?.startsWith('image/')?'image':'docs',alt:''},{size:16,className:'gu-art-ic'});
  return `<article class="gu-artifact" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}" data-ref="${esc(ref)}" data-material-id="${esc(props.material_id||'')}" data-artifact-verified="${verified?'true':'false'}" data-artifact-status="${esc(statusLabel)}"${props.sha256?` data-sha256="${esc(props.sha256)}"`:''}><div class="gu-artifact-body">${artIcon}<b>${esc(props.name)}</b>${meta?`<small>${esc(meta)}</small>`:''}</div>${verified&&props.preview_url?`<a class="md-link gu-artifact-link" href="${esc(props.preview_url)}" target="_blank" rel="noopener noreferrer">预览 / 下载</a>`:''}</article>`;
 },
 GithubCard:(n,X)=>{
  const sourceRef=evalOptStr(n.a.source_ref,X);
  const imageRef=evalOptStr(n.a.image_ref,X);
  const props={
   kind:n.a.kind||'repo',
   title:evalOptStr(n.a.title,X),
   repo:evalOptStr(n.a.repo,X),
   number:evalOptStr(n.a.number,X),
   status:evalOptStr(n.a.status,X),
   branch:evalOptStr(n.a.branch,X),
   url:safeHref(evalOptStr(n.a.url,X)),
   source_ref:sourceRef,
   image_ref:imageRef,
   summary:evalOptStr(n.a.summary,X)||guI(guTxt(n),X),
   source_resolved:lookupRef(sourceRef,X),
   image_resolved:lookupRef(imageRef,X),
  };
  const leaf=X.leaves?.artifacts?.renderGithubCard;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-github-card'); }catch{}
  }
  const head=[props.repo,props.number?`#${props.number}`:''].filter(Boolean).join(' ');
  const ghIc=renderIconHTML({id:'github',alt:''},{size:16,className:'gu-gh-ic'});
  return `<article class="gu-github-card" data-kind="${esc(props.kind)}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><header>${ghIc}<span class="gu-gh-kind">${esc(props.kind)}</span>${head?` <code>${esc(head)}</code>`:''}${props.status?` <span class="gu-gh-status">${esc(props.status)}</span>`:''}</header><b>${props.url?`<a class="md-link" href="${esc(props.url)}" target="_blank" rel="noopener noreferrer">${esc(props.title)}</a>`:esc(props.title)}</b>${props.branch?`<small>branch: ${esc(props.branch)}</small>`:''}${props.summary?`<p class="gu-text">${esc(props.summary)}</p>`:''}</article>`;
 },
 ToolCard:(n,X)=>{
  const ref=evalOptStr(n.a.ref,X);
  const rawData=typeof n.a.data==='string'?n.a.data:evalOptStr(n.a.data,X);
  let parsedData=null;
  if(rawData){try{parsedData=JSON.parse(rawData);}catch{parsedData=rawData;}}
  const props={
   template:evalOptStr(n.a.template,X),
   title:evalOptStr(n.a.title,X),
   status:evalOptStr(n.a.status,X),
   ref,
   data:parsedData,
   raw_data:rawData,
   action:evalOptStr(n.a.action,X),
   body:guI(guTxt(n),X),
   resolved:lookupRef(ref,X),
  };
  const leaf=X.leaves?.templates?.renderToolTemplate;
  if(typeof leaf==='function'){
   try{ const out=leaf(props,leafCtxOf(n,X)); if(typeof out==='string'&&out.trim()) return wrapLeafHTML(out,n,X,'gu-tool-card'); }catch{}
  }
  if(/commerce|payment|checkout|order/i.test(String(props.template||''))){
   const payload=(parsedData&&typeof parsedData==='object'&&!Array.isArray(parsedData))?parsedData:{};
   const tmpl=String(props.template||'').toLowerCase();
   const explicitTag=payload.type||payload.tag;
   if(explicitTag && Object.prototype.hasOwnProperty.call(LIFE_APPLE_CLOUD_TAGS, explicitTag)){
    const res=renderLifeAppleCloudBlock({type:explicitTag,...payload},{...leafCtxOf(n,X),resolveRef:X.resolveRef});
    if(res&&typeof res.html==='string'&&res.html.trim()) return wrapLeafHTML(res.html,n,X,'gu-tool-card');
   }
   const guessedTag=tmpl.includes('takeover')?'UserTakeoverGate':tmpl.includes('receipt')?'PaymentReceipt':tmpl.includes('price')?'PriceChangeAlert':tmpl.includes('unknown')?'PaymentUnknownReconcile':tmpl.includes('product')?'ProductCard':'CheckoutSummary';
   const res=renderCommercePaymentBlock({type:explicitTag||guessedTag,...payload},{...leafCtxOf(n,X),resolveRef:X.resolveRef});
   if(res&&typeof res.html==='string'&&res.html.trim()) return wrapLeafHTML(res.html,n,X,'gu-tool-card');
  }
  {
   const payload=(parsedData&&typeof parsedData==='object'&&!Array.isArray(parsedData))?parsedData:{};
   const explicitTag=payload.type||payload.tag||props.template;
   if(explicitTag && Object.prototype.hasOwnProperty.call(LIFE_APPLE_CLOUD_TAGS, explicitTag)){
    const res=renderLifeAppleCloudBlock({type:explicitTag,...payload},{...leafCtxOf(n,X),resolveRef:X.resolveRef});
    if(res&&typeof res.html==='string'&&res.html.trim()) return wrapLeafHTML(res.html,n,X,'gu-tool-card');
   }
  }
  let bodyHtml='';
  if(parsedData&&typeof parsedData==='object'&&!Array.isArray(parsedData)){
   bodyHtml=`<dl class="gu-tool-kv">${Object.entries(parsedData).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(typeof v==='object'&&v!==null?JSON.stringify(v):v)}</dd>`).join('')}</dl>`;
  }else if(rawData||props.body){
   bodyHtml=`<p class="gu-text">${esc(props.body||rawData)}</p>`;
  }
  const providerKey=(parsedData&&typeof parsedData==='object'&&(parsedData.provider||parsedData.service))||props.template||props.title||'tool';
  const toolIc=renderIconHTML({id:String(providerKey),name:props.title,url:parsedData?.url,alt:''},{size:16,className:'gu-tool-ic'});
  return `<article class="gu-tool-card" data-template="${esc(props.template)}" data-status="${esc(props.status)}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><header>${toolIc}<b>${esc(props.title)}</b>${props.status?` <span>${esc(props.status)}</span>`:''}</header>${bodyHtml}${guPend(n)}</article>`;
 },

 // V17M bounded incremental primitives (SEAM-V17M S5): zero eval, zero arbitrary network, accessible.
 Grid:(n,X)=>{
  const title=evalOptStr(n.a.title,X);
  const colsNum=evalOptNum(n.a.cols,X);
  const minW=evalOptNum(n.a.min_width,X);
  const gap=safeGridGap(evalOptStr(n.a.gap,X));
  const fixedCols=colsNum>0;
  const colsCss=fixedCols?Math.max(1,Math.min(6,Math.round(colsNum))):'auto-fit';
  const minCss=minW>0?`${Math.max(120,Math.min(480,Math.round(minW)))}px`:'180px';
  return `<section class="gu-grid-wrap" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<header class="gu-grid-h"><b>${esc(title)}</b></header>`:''}<div class="gu-grid" data-fixed-cols="${fixedCols?'true':'false'}" style="--gu-grid-cols:${colsCss};--gu-grid-min:${minCss};--gu-grid-gap:${esc(gap)}">${guKids(n,X)}</div></section>`;
 },
 Tabs:(n,X)=>{
  const name=n.a.name||'';
  const label=evalOptStr(n.a.label??n.a.title,X);
  const tabs=n.k.filter(x=>x.t==='Tab'||x.t==='TabPanel').slice(0,GENUI_BUDGETS.maxTabs);
  const entries=tabs.map((tab,idx)=>{
   const id=evalOptStr(tab.a.id??tab.a.value??tab.a.name,X)||evalOptStr(tab.a.label??tab.a.title,X)||String(idx);
   const title=evalOptStr(tab.a.label??tab.a.title??tab.a.id??tab.a.name,X)||`Tab ${idx+1}`;
   return {tab,id,title,idx};
  });
  const activeRaw=(name&&own(X.S,name))?String(X.S[name]):(evalOptStr(n.a.active??n.a.value??n.a.default,X)||(entries[0]?.id||''));
  const activeEntry=entries.find(e=>e.id===activeRaw||e.title===activeRaw)||entries[0];
  const disabled=name&&X.live&&!X.controls[name]?.local_interactive;
  const rkBase=renderKeyOf(n,X);
  const tabButtons=entries.map(e=>{
   const sel=e===activeEntry;
   const btnId=`tab-${n.key}-${e.idx}`;
   const panelId=`panel-${n.key}-${e.idx}`;
   const stateAttrs=name?` ${guAttr(X,n)} data-act="gu-tabs" data-request-key="${esc(controlReqKey(X,'gu-tabs',name,e.id))}"`:'';
   return `<button type="button" role="tab" class="gu-tab-btn" id="${esc(btnId)}" aria-selected="${sel?'true':'false'}" aria-controls="${esc(panelId)}" tabindex="${sel?'0':'-1'}" data-gu-tab-btn="true" data-tab-id="${esc(e.id)}" data-v="${esc(e.id)}" data-k="${n.key}:tab:${e.idx}"${stateAttrs}${disabled?' disabled':''}>${esc(e.title)}</button>`;
  }).join('');
  const panels=entries.map(e=>{
   const sel=e===activeEntry;
   const btnId=`tab-${n.key}-${e.idx}`;
   const panelId=`panel-${n.key}-${e.idx}`;
   return `<div role="tabpanel" class="gu-tab-panel" id="${esc(panelId)}" aria-labelledby="${esc(btnId)}" data-tab-panel-id="${esc(e.id)}" data-render-key="${esc(renderKeyOf(e.tab,X))}" data-k="${e.tab.key}"${sel?'':' hidden'}>${guKids(e.tab,X)}</div>`;
  }).join('');
  return `<section class="gu-tabs-v17m" data-tabs-root="true" data-render-key="${esc(rkBase)}" data-k="${n.key}">${label?`<header class="gu-tabs-h"><b>${esc(label)}</b></header>`:''}<div class="gu-tabs-list" role="tablist" aria-label="${esc(label||name||'标签页')}">${tabButtons}</div>${panels}${guPend(n)}</section>`;
 },
 Tab:(n,X)=>{
  const title=evalOptStr(n.a.label??n.a.title??n.a.id??n.a.name,X);
  return `<div class="gu-tab-panel" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<p class="gu-text"><b>${esc(title)}</b></p>`:''}${guKids(n,X)}</div>`;
 },
 TabPanel:(n,X)=>{
  const title=evalOptStr(n.a.label??n.a.title??n.a.id??n.a.name,X);
  return `<div class="gu-tab-panel" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<p class="gu-text"><b>${esc(title)}</b></p>`:''}${guKids(n,X)}</div>`;
 },
 Fold:(n,X)=>{
  const name=n.a.name||'';
  const title=evalOptStr(n.a.title??n.a.label??n.a.summary,X)||'详情';
  const isOpen=(name&&own(X.S,name))?Boolean(X.S[name]):Boolean(n.a.open||n.a.expanded);
  const stateAttrs=name?` data-gu-fold="true" ${guAttr(X,n)} data-request-key="${esc(controlReqKey(X,'gu-fold',name,!isOpen))}"`:' data-gu-fold="true"';
  return `<details class="gu-fold" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"${stateAttrs}${isOpen?' open':''}><summary class="gu-fold-summary"><span>${esc(title)}</span></summary><div class="gu-fold-body">${guKids(n,X)}</div></details>`;
 },
 TextInput:(n,X)=>{
  const name=n.a.name;
  const val=own(X.S,name)?String(X.S[name]??''):evalOptStr(n.a.value??n.a.default,X);
  const label=n.a.label?evalOptStr(n.a.label,X):name;
  const placeholder=evalOptStr(n.a.placeholder,X);
  const hint=evalOptStr(n.a.hint,X);
  const maxLen=Math.max(1,Math.min(GENUI_BUDGETS.maxTextInputLength,Math.round(guN(n.a.max_length,X,GENUI_BUDGETS.maxTextInputLength))));
  const rows=Math.max(2,Math.min(12,Math.round(guN(n.a.rows,X,3))));
  const disabled=X.live&&!X.controls[name]?.local_interactive;
  const reqAttr=n.a.required?' required aria-required="true"':'';
  const phAttr=placeholder?` placeholder="${esc(placeholder)}"`:'';
  const common=`class="gu-field-input" data-gu-text-input ${guAttr(X,n)} maxlength="${maxLen}" aria-label="${esc(label)}" data-request-key="${esc(controlReqKey(X,'gu:text-input',name,val))}"${phAttr}${reqAttr}${disabled?' disabled':''}`;
  const field=n.a.multiline
   ?`<textarea ${common} rows="${rows}">${esc(val)}</textarea>`
   :`<input type="text" ${common} value="${esc(val)}">`;
  return `<label class="gu-field gu-text-input" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><span class="gu-field-label">${esc(label)}</span>${field}${hint?`<small class="gu-field-hint">${esc(hint)}</small>`:''}</label>`;
 },
 NumberInput:(n,X)=>{
  const name=n.a.name;
  const rawVal=own(X.S,name)?X.S[name]:(n.a.value??n.a.default??'');
  const valStr=rawVal===''||rawVal==null?'':String(rawVal);
  const label=n.a.label?evalOptStr(n.a.label,X):name;
  const unit=evalOptStr(n.a.unit,X);
  const placeholder=evalOptStr(n.a.placeholder,X);
  const hint=evalOptStr(n.a.hint,X);
  const min=evalOptNum(n.a.min,X);
  const max=evalOptNum(n.a.max,X);
  const step=evalOptNum(n.a.step,X);
  const disabled=X.live&&!X.controls[name]?.local_interactive;
  const bounds=`${min!==undefined?` min="${min}"`:''}${max!==undefined?` max="${max}"`:''}${step!==undefined&&step>0?` step="${step}"`:''}`;
  const reqAttr=n.a.required?' required aria-required="true"':'';
  const phAttr=placeholder?` placeholder="${esc(placeholder)}"`:'';
  return `<label class="gu-field gu-number-input" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><span class="gu-field-label">${esc(label)}</span><span class="gu-num-wrap"><input type="number" class="gu-field-input" data-gu-number-input ${guAttr(X,n)} value="${esc(valStr)}"${bounds} aria-label="${esc(label)}" data-request-key="${esc(controlReqKey(X,'gu:number-input',name,rawVal))}"${phAttr}${reqAttr}${disabled?' disabled':''}>${unit?`<span class="gu-unit">${esc(unit)}</span>`:''}</span>${hint?`<small class="gu-field-hint">${esc(hint)}</small>`:''}</label>`;
 },
 DataList:(n,X)=>{
  const title=evalOptStr(n.a.title,X);
  const status=n.a.status||'ready';
  const emptyMsg=evalOptStr(n.a.empty,X)||'暂无数据';
  const layout=n.a.layout||'list';
  const dense=Boolean(n.a.dense);
  const rawItems=typeof n.a.items==='string'?n.a.items:evalOptStr(n.a.items,X);
  const parsed=parseDataListProp(rawItems);
  const childItems=n.k.filter(x=>x.t==='DataItem'||x.t==='Item');
  let body='';
  if(status==='loading'){
   body=`<div class="gu-state-box gu-state-loading" role="status" aria-busy="true" data-datalist-state="loading">正在加载数据…</div>`;
  } else if(status==='failed'||status==='error'||parsed.invalid){
   body=`<div class="gu-state-box gu-state-error" role="alert" data-datalist-state="error">数据加载或解析失败，未生成占位值</div>`;
  } else if(status==='unverified'||status==='unavailable'){
   body=`<div class="gu-state-box gu-state-unverified" role="status" data-datalist-state="${esc(status)}">数据状态：${esc(status)}</div>`;
  } else if(status==='empty'||(!parsed.items.length&&!childItems.length)){
   body=`<div class="gu-state-box gu-state-empty" role="status" data-datalist-state="empty">${esc(emptyMsg)}</div>`;
  } else {
   const propRows=parsed.items.slice(0,GENUI_BUDGETS.maxDataListItems).map((it,idx)=>{
    const labelHtml=it.url?`<a class="md-link gu-datalist-label" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">${esc(it.label)}</a>`:`<span class="gu-datalist-label">${esc(it.label)}</span>`;
    return `<li class="gu-datalist-item" data-k="${n.key}:di:${idx}"><div class="gu-datalist-main">${labelHtml}${it.sub?`<small class="gu-datalist-sub">${esc(it.sub)}</small>`:''}</div><div class="gu-datalist-val">${it.value?`<span>${esc(it.value)}</span>`:''}${it.status?`<span class="gu-badge" data-tone="${esc(it.tone)}">${esc(it.status)}</span>`:''}</div></li>`;
   }).join('');
   const childRows=childItems.map(c=>guR(c,X)).join('');
   body=`<ul class="gu-datalist-items" role="list" data-datalist-state="ready">${propRows}${childRows}</ul>`;
  }
  return `<section class="gu-datalist" data-layout="${esc(layout)}" data-dense="${dense?'true':'false'}" data-status="${esc(status)}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">${title?`<header class="gu-datalist-h"><b>${esc(title)}</b></header>`:''}${body}${guPend(n)}</section>`;
 },
 DataItem:(n,X)=>{
  const label=evalOptStr(n.a.label??n.a.key??n.a.title,X);
  const rawVal=n.a.value!=null?evalOptStr(n.a.value,X):guI(guTxt(n),X);
  const safeVal=isSecretKey(label)?'[REDACTED]':redactSecrets(rawVal);
  const sub=evalOptStr(n.a.sub??n.a.meta,X);
  const status=evalOptStr(n.a.status,X);
  const tone=n.a.tone||'plain';
  const url=n.a.url?safeHref(evalOptStr(n.a.url,X)):'';
  const labelHtml=url?`<a class="md-link gu-datalist-label" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label||url)}</a>`:`<span class="gu-datalist-label">${esc(label)}</span>`;
  return `<li class="gu-datalist-item" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><div class="gu-datalist-main">${labelHtml}${sub?`<small class="gu-datalist-sub">${esc(sub)}</small>`:''}</div><div class="gu-datalist-val">${safeVal?`<span>${esc(safeVal)}</span>`:''}${status?`<span class="gu-badge" data-tone="${esc(tone)}">${esc(status)}</span>`:''}</div></li>`;
 },
 Chart:(n,X)=>{
  const kind=n.a.type||n.a.kind||'bar';
  const title=evalOptStr(n.a.title,X)||'图表';
  const sub=evalOptStr(n.a.sub,X);
  const unit=evalOptStr(n.a.unit,X);
  const status=n.a.status||'ready';
  const emptyMsg=evalOptStr(n.a.empty,X)||'暂无可展示数据';
  const errMsg=evalOptStr(n.a.error,X)||'图表数据加载失败';
  const height=evalOptNum(n.a.height,X);
  const minOpt=evalOptNum(n.a.min,X);
  const maxOpt=evalOptNum(n.a.max,X);
  const {points,invalid}=extractChartData(n,X);
  let body='';
  let stateAttr=status;
  if(status==='loading'){
   body=`<div class="gu-state-box gu-state-loading" role="status" aria-busy="true" data-chart-state="loading">正在加载图表数据…</div>`;
  } else if(status==='failed'||status==='error'||invalid){
   stateAttr='error';
   body=`<div class="gu-state-box gu-state-error" role="alert" data-chart-state="error">${esc(errMsg)}</div>`;
  } else if(status==='unverified'||status==='unavailable'){
   body=`<div class="gu-state-box gu-state-unverified" role="status" data-chart-state="${esc(status)}">图表数据状态：${esc(status)}（未编造数值）</div>`;
  } else if(status==='empty'||!points.length){
   stateAttr='empty';
   body=`<div class="gu-state-box gu-state-empty" role="status" data-chart-state="empty">${esc(emptyMsg)}</div>`;
  } else {
   stateAttr='ready';
   body=renderChartGeometry(kind,points,{title,unit,height,minOpt,maxOpt});
  }
  return `<figure class="gu-chart" data-chart-type="${esc(kind)}" data-chart-state="${esc(stateAttr)}" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}"><figcaption class="gu-chart-h"><b>${esc(title)}</b>${sub?`<span>${esc(sub)}</span>`:''}</figcaption>${body}${guPend(n)}</figure>`;
 },
 Series:()=>'',
 Point:()=>'',
};

let fragmentStamp=0,stampChars=0;
const fragmentStamps=new Map();
export function clearRenderStamps(){fragmentStamps.clear();stampChars=0;}
function stampHTML(html){
 let stamp=fragmentStamps.get(html);if(stamp)return stamp;
 stamp=++fragmentStamp;
 if(html.length<=2097152){
  while(fragmentStamps.size>=4096||stampChars+html.length>2097152){const first=fragmentStamps.keys().next().value;stampChars-=first.length;fragmentStamps.delete(first);}
  fragmentStamps.set(html,stamp);stampChars+=html.length;
 }
 return stamp;
}
const fragmentDependencies=new WeakMap(),htmlFragments=new WeakMap(),plainFragments=new WeakMap();
function dependencies(n){
 const cached=!n.open&&fragmentDependencies.get(n);if(cached)return cached;
 const names=new Set();
 if(n.a?.name)names.add(n.a.name);
 const strings=[n.v,...Object.values(n.a||{})].map(v=>typeof v==='object'?v?.x:String(v??''));
 for(const str of strings)for(const match of str.matchAll(/[A-Za-z_][\w]*/g))names.add(match[0]);
 for(const child of n.k||[])for(const name of dependencies(child))names.add(name);
 const result=[...names];if(!n.open)fragmentDependencies.set(n,result);return result;
}
function fragmentKey(n,X){return JSON.stringify([X.mid,X.identity.state_revision,X.live,X.renderRevision,dependencies(n).map(name=>[name,X.scope[name],X.S.__cl?.[name],X.controls?.[name]?.local_interactive])]);}
function cachedFragment(cache,n,X){if(n.open||n.t==='#root'||n.t==='#text')return null;const cached=cache.get(n);return cached?.key===fragmentKey(n,X)?cached:null;}
function guR(n,X){
 const cached=cachedFragment(htmlFragments,n,X);
 if(cached){workCounts.cache_hits++;Object.assign(X.acts,cached.actions);for(const error of cached.errors)X.errs.add(error);return cached.html;}
 const actions=X.acts,errors=X.errs;X.acts={};X.errs=new Set();
 let html=guRenderNode(n,X);if(!n.open&&n.t!=='#text')html=html.replace(/^<(\w+)/,`<$1 data-render-stamp="${stampHTML(html)}"`);
 const entry={key:n.open?null:fragmentKey(n,X),html,actions:X.acts,errors:[...X.errs]};
 X.acts=actions;Object.assign(actions,entry.actions);X.errs=errors;for(const error of entry.errors)errors.add(error);
 if(!n.open&&n.t!=='#root'&&n.t!=='#text')htmlFragments.set(n,entry);return html;
}
const preparedRender=new WeakMap(),preparedPlain=new WeakMap();
export function* guPrepareRender(root,X){
 if(cachedFragment(htmlFragments,root,X)){workCounts.cache_hits++;return;}
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision,X.renderRevision]),prior=preparedRender.get(root);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(root.k||[]).length;i++)yield* guPrepareRender(root.k[i],X);
 preparedRender.set(root,{signature,count:root.k?.length||0,mutable:root.k?.at(-1)?.open||root.k?.at(-1)?.t==='#text'});
 yield; if(root.t!=='#root')guR(root,X);
}
function guRenderNode(n,X){
 workCounts.render_nodes++;
 if(n.t==='#text'){ const s=n.v.trim(); return s?`<p class="gu-text">${esc(guI(s,X))}</p>`:'' }
 try{ return GU_R[n.t](n,X) }catch(e){ X.errs.add(`<${n.t}> 没画出来`); return `<div class="gu-err" data-render-key="${esc(renderKeyOf(n,X))}" data-k="${n.key}">这一块没画出来</div>` } }
function guDoc(raw){ const cs=typeof document==='undefined'?{getPropertyValue:()=>''}:getComputedStyle(document.documentElement), vars=['--ink','--ink-2','--ink-3','--sheet','--mist','--mist-2','--line','--font'].map(v=>`${v}:${cs.getPropertyValue(v)}`).join(';');
 return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"><style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--ink);font-family:var(--font)}</style><style>@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}</style></head><body>${raw}<script>new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement)<\/script></body></html>` }

const preparedSyntax=new WeakMap();
export function* guPrepareSyntax(n,key='k',catalog){
 const cat=resolveCatalog(catalog);
 if(!n.open&&n.t!=='#root'&&checkedSyntax.get(n)?.key===key&&checkedSyntax.get(n)?.catalog===cat){workCounts.cache_hits++;return;}
 const prior=preparedSyntax.get(n),start=prior?.catalog===cat?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(n.k||[]).length;i++)yield* guPrepareSyntax(n.k[i],key+'.'+i,cat);
 preparedSyntax.set(n,{catalog:cat,count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text'});
 yield;guCheck(n,[],key,cat);
}
export function* guPreparePlain(n,X){
 if(cachedFragment(plainFragments,n,X)){workCounts.cache_hits++;return;}
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision,X.renderRevision]),prior=preparedPlain.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(n.k||[]).length;i++)yield* guPreparePlain(n.k[i],X);
 preparedPlain.set(n,{signature,count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text'});
 yield;if(n.t!=='#root')guPlain(n,X,[]);
}
function guBuild(m){
 const catalog=resolveCatalog(m.ui.catalog);
 let built=m.ui.built;
 if(!built||built.catalog!==catalog){
  const parsed=m.ui.parsed||guParse(m.ui.src),D=[...parsed.D],root=guCheck(parsed.root,D,'k',catalog);guInit(root,m.ui.S);
  built=m.ui.built={root,D,catalog};
 }
 const leaves=m.ui.leaves?{...globalLeaves,...m.ui.leaves}:globalLeaves;
 const resolveRef=typeof m.ui.resolveRef==='function'?m.ui.resolveRef:globalResolveRef;
 const renderRevision=`${globalLeavesVersion}:${idOf(m.ui.leaves)}:${idOf(resolveRef)}:${m.ui.refVersion||0}:${idOf(catalog)}`;
 const X={mid:esc(m.id),identity:m,S:m.ui.S,scope:guScope(m.ui.S),errs:new Set(),acts:{},live:!m.ui.done,controls:m.ui.controls||{},catalog,leaves,resolveRef,emit:m.ui.emit||null,fetchFn:m.ui.fetchFn||null,renderRevision};
 return {root:built.root,X,D:[...built.D]};
}
export function guDependencyValues(n,scope){return dependencies(n).map(name=>[name,scope[name]]);}
function guHTML(m){ const {root,X,D}=guBuild(m); const inner=root.k.map(c=>guR(c,X)).join('')+(m.ui.done?'':guPend({leaf:1,key:'k'}));
 m.ui.acts=X.acts; m.ui.diag=[...new Set([...D,...X.errs])]; workCounts.html_chars+=inner.length;
 return `<div class="gu" data-gu="${esc(m.id)}">${inner}</div>` }

function guPlain(n,X,o){
 const cached=cachedFragment(plainFragments,n,X);if(cached){workCounts.cache_hits++;o.push(...cached.lines);return o;}
 const lines=[];guPlainNode(n,X,lines);o.push(...lines);
 if(!n.open&&n.t!=='#root'&&n.t!=='#text')plainFragments.set(n,{key:fragmentKey(n,X),lines});return o;
}
const plainChildrenCache=new WeakMap();
function plainChildren(n,X,o){
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision,X.renderRevision]),prior=plainChildrenCache.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 const children=prior?.signature===signature?prior.children.slice(0,start):[];
 for(let i=start;i<n.k.length;i++)children[i]=guPlain(n.k[i],X,[]);
 for(const lines of children)o.push(...lines);
 plainChildrenCache.set(n,{signature,count:n.k.length,mutable:n.k.at(-1)?.open||n.k.at(-1)?.t==='#text',children});
}
function guPlainNode(n,X,o){
 workCounts.plain_nodes++;
 const kids=()=>plainChildren(n,X,o);
 const opts={includeActionsInNode:false,resolveRef:X.resolveRef,identity:X.identity};
 switch(n.t){
  case '#root':
  case 'Row':
   kids();
   break;
  case 'Card':{
   const head=[];
   projectNodePlainLines({t:'Card',a:n.a,k:[]},X,head,opts);
   if(head.length&&head[head.length-1]==='') head.pop();
   o.push(...head);
   kids();
   o.push('');
   break;
  }
  case 'Grid':
  case 'MediaList':
  case 'Gallery':
  case 'Fold':{
   projectNodePlainLines({t:n.t,a:n.a,k:[]},X,o,opts);
   kids();
   break;
  }
  case 'If':
   if(guOn(X,n.a.test)) kids();
   break;
  default:
   projectNodePlainLines(n,X,o,opts);
   break;
 }
 return o;
}
function guPlainText(m){
 const {root,X}=guBuild(m);
 const projected=guPlain(root,X,[]).join('\n').replace(/\n{3,}/g,'\n\n').trim();
 return redactSecrets(((m.text?m.text+'\n\n':'')+projected).replace(/\n{3,}/g,'\n\n').trim());
}

/* 打补丁：同标签、同 data-k 的节点原地改属性，其余新建或替换；正在拖的滑块不动它的值 */
const composing=new WeakSet(),pointing=new WeakSet();
export function trackControlInteraction(root){
 const onStart=e=>composing.add(e.target),onEnd=e=>composing.delete(e.target);
 const down=e=>pointing.add(e.target),up=e=>pointing.delete(e.target);
 root.addEventListener('compositionstart',onStart);root.addEventListener('compositionend',onEnd);
 root.addEventListener('pointerdown',down);root.addEventListener('pointerup',up);root.addEventListener('pointercancel',up);
 return ()=>{root.removeEventListener('compositionstart',onStart);root.removeEventListener('compositionend',onEnd);root.removeEventListener('pointerdown',down);root.removeEventListener('pointerup',up);root.removeEventListener('pointercancel',up);};
}
function guMorph(a,b,ops,observe=()=>{}){return drain(guMorphWork(a,b,ops,observe));}
export function* guMorphWork(a,b,ops,observe=()=>{}){
 workCounts.dom_nodes++;yield;
 if(a.dataset?.renderStamp&&a.dataset.renderStamp===b.dataset?.renderStamp){workCounts.dom_cache_hits++;return;}
 function* countNodes(root){let count=0;const stack=[root];while(stack.length){const node=stack.pop();count++;workCounts.dom_nodes++;stack.push(...(node.childNodes||[]));if(count%32===0)yield;}return count;}
 const record=(phase,node,n=1,reason)=>{ops[phase]=(ops[phase]||0)+n;observe({phase,at:performance.now(),render_key:node?.dataset?.renderKey,count:n,reason});};
 // srcdoc and iframe attributes are immutable for the lifetime of this anchor.
 if(a.tagName==='IFRAME')return;
 // Preserve async media slot settled state ('loaded'/'error') across streaming morphs for the same ref.
 const preserveMediaState=a.dataset?.mediaSlot==='true'&&a.dataset?.ref===b.dataset?.ref&&['loaded','error'].includes(a.dataset?.mediaState)&&b.getAttribute?.('data-media-state')==='loading';
 // A stamp certifies the entire subtree. A superseding render may abandon this
 // generator at any yield, so invalidate before mutation and publish only after
 // all descendants finish. Otherwise a retry can skip a partially updated Card.
 if(a.hasAttribute('data-render-stamp')){a.removeAttribute('data-render-stamp');record('set',a);record('update',a);}
 const finishStamp=()=>{
  const stamp=b.getAttribute('data-render-stamp');
  if(stamp!==null){a.setAttribute('data-render-stamp',stamp);record('set',a);record('update',a);}
 };
 const protectedValue=composing.has(a)||pointing.has(a)||a.ownerDocument?.activeElement===a||a.dataset?.guDirty==='true';
 const preserveFoldOpen=a.tagName==='DETAILS'&&a.dataset?.foldUserToggled==='true';
 for(const {name}of [...a.attributes])if(!b.hasAttribute(name)&&!['data-gu-enter','data-genui-motion','data-media-loaded','data-media-error','data-gu-dirty','data-fold-user-toggled'].includes(name)&&!(a.dataset.guResize==='true'&&['style','data-gu-resize'].includes(name))&&!(protectedValue&&['value','checked'].includes(name))&&!(preserveFoldOpen&&name==='open')){a.removeAttribute(name);record('set',a);record('update',a);}
 for(const {name,value}of [...b.attributes])if(name!=='data-render-stamp'&&a.getAttribute(name)!==value&&!(protectedValue&&['value','checked'].includes(name))&&!(preserveMediaState&&name==='data-media-state')&&!(preserveFoldOpen&&name==='open')){a.setAttribute(name,value);record('set',a);record('update',a);}
 if(a.tagName==='INPUT'||a.tagName==='TEXTAREA'||a.tagName==='SELECT'){
  if(!protectedValue&&a.value!==b.value){a.value=b.value;record('value',a);}
  if(!protectedValue&&a.checked!==b.checked){a.checked=b.checked;record('value',a);}
  if(a.tagName!=='SELECT'){finishStamp();return;}
 }
 const identity=n=>n.nodeType===1?(n.dataset.renderKey||n.dataset.k):undefined;
 const same=(x,y)=>x.nodeType===y.nodeType&&(x.nodeType!==1||(x.tagName===y.tagName&&identity(x)===identity(y)));
 const keyed=new Map();let indexed=0;for(const node of a.childNodes){const key=identity(node);if(key&&!keyed.has(key))keyed.set(key,node);if(++indexed%32===0)yield;}
 const desired=[...b.childNodes],retained=new Set();
 for(let i=0;i<desired.length;i++){const bn=desired[i];
  let an=a.childNodes[i],key=identity(bn),match=key?keyed.get(key):an;
  if(match&&same(match,bn)&&!retained.has(match)){
   if(match!==an){
    const app=match.nodeType===1&&(match.tagName==='IFRAME'||match.querySelector?.('iframe'));
    if(app){
     // Move intervening siblings around the stationary App ancestor.
     while(an&&an!==match){const next=an.nextSibling;a.appendChild(an);record('move',an);an=next;}
    }else{a.insertBefore(match,an||null);record('move',match);}
   }
   retained.add(match);
   if(match.nodeType===1)yield* guMorphWork(match,bn,ops,observe);
   else if(match.data!==bn.data){match.data=bn.data;record('set',match);record('text',match);}
  }else{
   a.insertBefore(bn,an||null);retained.add(bn);record('create',bn,(yield* countNodes(bn)));
   if(an){ops.place=(ops.place||0)+1;}
   if(bn.nodeType===1&&(bn.tagName==='IFRAME'||bn.querySelector?.('iframe')))observe({phase:'app_mount',at:performance.now(),render_key:identity(bn),reason:'confirmed_source'});
  }
 }
 for(const node of [...a.childNodes])if(!retained.has(node)){
  if(node.nodeType===1&&(node.tagName==='IFRAME'||node.querySelector?.('iframe')))observe({phase:'app_unmount',at:performance.now(),render_key:identity(node),reason:'source_or_visibility_changed'});
  record('remove',node,(yield* countNodes(node)));record('detach',node);node.remove();
 }
 finishStamp();
}

export { createMarkupParser, guEval, guParse, guCheck, guInit, guScope, guBuild, guHTML, guPlainText, guMorph, guR, guDoc, guV, guN };
