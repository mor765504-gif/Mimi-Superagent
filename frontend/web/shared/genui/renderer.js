// Native parser, restricted evaluator, renderer and DOM patch extracted from the fixed Mimi source.
import { GU_CAT, V2_GENUI_TAGS, GENUI_BUDGETS } from './catalog.js';
import { niceLinearScale, formatTickValue, colorForSeries } from './d3-scale-axis.js';
import { renderLucideIconSvg } from './lucide-icons.js';
const DEFAULT_CAT = Object.freeze({ ...V2_GENUI_TAGS, ...GU_CAT });
const FORBIDDEN_KEYS = new Set(['__proto__', 'prototype', 'constructor']);
const catCache = new WeakMap();
function resolveCat(customCatalog) {
 if (!customCatalog || customCatalog === GU_CAT || customCatalog === DEFAULT_CAT) return DEFAULT_CAT;
 let merged = catCache.get(customCatalog);
 if (!merged) { merged = Object.freeze({ ...V2_GENUI_TAGS, ...GU_CAT, ...customCatalog }); catCache.set(customCatalog, merged); }
 return merged;
}
export const esc = v => String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic = name => `<svg class="ico"><use href="#i-${esc(name)}"/></svg>`;
const GU_FN={ceil:Math.ceil,floor:Math.floor,round:(x,d=0)=>Math.round(x*10**d)/10**d,min:Math.min,max:Math.max,abs:Math.abs};
const GU_H={};
const workCounts={parse_chars:0,check_nodes:0,init_nodes:0,render_nodes:0,plain_nodes:0,inspect_nodes:0,control_nodes:0,cache_hits:0,dom_nodes:0,dom_cache_hits:0,html_chars:0};
export const guWorkCounters=()=>({...workCounts});
export const guCountWork=(kind,count=1)=>{workCounts[kind]=(workCounts[kind]||0)+count;};
const drain=iterator=>{let step;do{step=iterator.next();}while(!step.done);return step.value;};
const own=(o,k)=>o!=null&&typeof o==='object'&&!FORBIDDEN_KEYS.has(k)&&Object.prototype.hasOwnProperty.call(o,k);

function _evalPredicate(item, expr) {
 if (item == null || typeof item !== 'object') return false;
 try { return Boolean(guEval(String(expr), item)); } catch { return false; }
}
const GU_V2_FN = {
 ...GU_FN,
 sum: arr => Array.isArray(arr) ? arr.reduce((a, b) => a + (Number(b) || 0), 0) : (Number(arr) || 0),
 avg: arr => Array.isArray(arr) && arr.length ? arr.reduce((a, b) => a + (Number(b) || 0), 0) / arr.length : 0,
 len: v => Array.isArray(v) || typeof v === 'string' ? v.length : 0,
 count: (arr, pred) => !Array.isArray(arr) ? 0 : (pred == null ? arr.length : arr.filter(x => _evalPredicate(x, pred)).length),
 filter: (arr, pred) => Array.isArray(arr) ? arr.filter(x => _evalPredicate(x, pred)) : [],
 pluck: (arr, key) => Array.isArray(arr) && typeof key === 'string' && !FORBIDDEN_KEYS.has(key) ? arr.map(x => own(x, key) ? x[key] : undefined).filter(v => v !== undefined) : [],
 join: (arr, sep = ', ') => Array.isArray(arr) ? arr.join(String(sep)) : String(arr ?? ''),
 fmtNum: (n, d = 0) => Number.isFinite(Number(n)) ? Number(n).toFixed(Math.max(0, Math.min(6, Number(d) || 0))) : '0',
 pct: (num, den, d = 0) => { const denom = Number(den); if (!denom) return '0%'; const r = (Number(num) / denom) * 100; return `${d > 0 ? r.toFixed(Math.min(4, d)) : Math.round(r)}%`; },
 clamp: (v, lo, hi) => Math.max(Number(lo), Math.min(Number(hi), Number(v))),
 upper: s => String(s ?? '').toUpperCase(),
 lower: s => String(s ?? '').toLowerCase(),
 trim: s => String(s ?? '').trim(),
};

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
   if(pk()==='('){ nx(); if(!own(GU_V2_FN,t)) throw 0; const args=[]; if(pk()!==')'){ args.push(tern()); while(pk()===','){ nx(); args.push(tern()) } } if(nx()!==')') throw 0; return GU_V2_FN[t](...args) }
   const parts=t.split('.');
   if(parts.some(k=>FORBIDDEN_KEYS.has(k))) throw 0;
   const v=parts.reduce((o,k)=>{ if(o==null) return undefined; if(Array.isArray(o)&&/^\d+$/.test(k)) return o[+k]; return own(o,k)?o[k]:undefined; },S);
   if(v===undefined) throw 0;
   return v }
  throw 0 };
 const un=()=>{ if(pk()==='-'){ nx(); return -un() } if(pk()==='!'){ nx(); return !un() } return prim() };
 const mul=()=>{ let v=un(); while(['*','/','%'].includes(pk())){ const o=nx(), r=un(); v=o==='*'?v*r:o==='/'?v/r:v%r } return v };
 const add=()=>{ let v=mul(); while(pk()==='+'||pk()==='-'){ const o=nx(), r=mul(); v=o==='+'?v+r:v-r } return v };
 const cmp=()=>{ let v=add(); while(['>','<','>=','<=','==','!='].includes(pk())){ const o=nx(), r=add(); v=o==='>'?v>r:o==='<'?v<r:o==='>='?v>=r:o==='<='?v<=r:o==='=='?v==r:v!=r } return v };
 const and=()=>{ let v=cmp(); while(pk()==='&&'){ nx(); const r=cmp(); v=v&&r } return v };
 const or=()=>{ let v=and(); while(pk()==='||'){ nx(); const r=and(); v=v||r } return v };
 const tern=()=>{ const c=or(); if(pk()==='?'){ nx(); const a=tern(); if(nx()!==':') throw 0; const b=tern(); return c?a:b } return c };
 const v=tern(); if(p<T.length) throw 0; if(typeof v==='number'&&!isFinite(v)) throw 0; if(v!==null&&typeof v==='object'&&!Array.isArray(v)) throw 0; return Array.isArray(v)?v.join(', '):v }

/* 解析：支持嵌套花括号属性 */
function guTagEnd(s,i){ let q=null,d=0; for(let j=i+1;j<s.length;j++){ const c=s[j]; if(q){ if(c===q) q=null; continue } if(c==='"'||c==="'"){ q=c; continue } if(c==='{'){ d++; continue } if(c==='}'){ d--; continue } if(c==='>'&&d<=0) return j } return -1 }
function scanTagAttributes(s){
 const a=Object.create(null); let i=0, ok=true; const n=s.length;
 while(i<n){
  while(i<n && /\s/.test(s[i])) i++;
  if(i>=n) break;
  const nameStart=i;
  if(!/[A-Za-z_]/.test(s[i])){ ok=false; break; }
  while(i<n && /[\w-]/.test(s[i])) i++;
  const name=s.slice(nameStart,i);
  while(i<n && /\s/.test(s[i])) i++;
  if(i>=n || s[i]!=='='){ a[name]=true; continue; }
  i++;
  while(i<n && /\s/.test(s[i])) i++;
  if(i>=n){ ok=false; break; }
  const ch=s[i];
  if(ch==='"'||ch==="'"){
   const q=ch; i++; const vStart=i;
   while(i<n && s[i]!==q) i++;
   if(i>=n){ ok=false; break; }
   a[name]=s.slice(vStart,i); i++;
  }else if(ch==='{'){
   i++; const vStart=i; let depth=1, q=null;
   while(i<n && depth>0){
    const c=s[i];
    if(q){ if(c===q) q=null; }
    else if(c==='"'||c==="'"){ q=c; }
    else if(c==='{'){ depth++; }
    else if(c==='}'){ depth--; if(depth===0) break; }
    i++;
   }
   if(depth!==0){ ok=false; break; }
   a[name]={x:s.slice(vStart,i)}; i++;
  }else{ ok=false; break; }
 }
 return {attrs:a, ok};
}
function guAttrs(s){ return scanTagAttributes(s).attrs; }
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
    const closeTag=`</${rawNode.t}>`;
    const end=src.indexOf(closeTag,i);
    if(end<0){
     const stop=Math.max(i,src.length-(closeTag.length-1));rawNode.raw+=src.slice(i,stop);parsedChars+=stop-i;i=stop;
     break;
    }
    rawNode.raw+=src.slice(i,end);parsedChars+=end+closeTag.length-i;i=end+closeTag.length;delete rawNode.open;rawNode=null;continue;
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
   const attr=body.slice(nm.length),scannedAttr=scanTagAttributes(attr);
   if(!scannedAttr.ok)errors.push(`<${nm}> 的属性语法不合法`);
   const node={t:nm,a:scannedAttr.attrs,k:[]};parents.set(node,{parent:top(),index:top().k.length});top().k.push(node);
   if((nm==='App'||nm==='Svg'||nm==='Code')&&!self){node.raw='';node.open=true;rawNode=node;continue;}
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
function guCheck(n,D,key,customCatalog){
 const cat=resolveCat(customCatalog);
 if(n.t!=='#root'&&n.t!=='#text'&&!n.open){
  const cached=checkedSyntax.get(n);if(cached?.key===key&&cached?.cat===cat){D.push(...cached.diagnostics);return cached.node;}
  const diagnostics=[],node=guCheckNode(n,diagnostics,key,null,null,cat);checkedSyntax.set(n,{key,cat,node,diagnostics});D.push(...diagnostics);return node;
 }
 const prior=openChecks.get(n);const entry={cat};const result=guCheckNode(n,D,key,prior?.cat===cat?prior:null,entry,cat);openChecks.set(n,entry);return result;
}
function guCheckNode(n,D,key,prior,entry,cat=DEFAULT_CAT){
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
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision]),prior=childHTML.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 let html=start?prior.ends[start-1]:'';const ends=prior?.signature===signature?prior.ends.slice(0,start):[];
 const actionEnds=prior?.signature===signature?prior.actionEnds.slice(0,start):[],errorEnds=prior?.signature===signature?prior.errorEnds.slice(0,start):[];
 if(start){Object.assign(X.acts,actionEnds[start-1]);for(const error of errorEnds[start-1])X.errs.add(error);}
 for(let i=start;i<n.k.length;i++){html+=guR(n.k[i],X);ends[i]=html;actionEnds[i]={...X.acts};errorEnds[i]=[...X.errs];}
 childHTML.set(n,{signature,count:n.k.length,mutable:n.k.at(-1)?.open||n.k.at(-1)?.t==='#text',ends,actionEnds,errorEnds});return html+guPend(n);
};
const guOn=(X,e)=>{ const v=guX(X,e); return v!=='…'&&!!v };
const guAttr=(X,n)=>`data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-presentation-key="${esc(X.identity.presentation_key||'')}" data-stream-message-id="${esc(X.identity.stream_message_id||'')}" data-content-generation="${X.identity.content_generation||0}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}" data-name="${esc(n.a.name)}"`;
const evalOptStr=(v,X)=>v==null?'':String(guV(v,X));
const evalOptNum=(v,X)=>{ if(v==null) return undefined; const n=+guV(v,X); return isFinite(n)?n:undefined; };
const GU_R={
 Card:(n,X)=>{
  const nested=(X.cardDepth||0)>0;
  X.cardDepth=(X.cardDepth||0)+1;
  try{
   return `<section class="gu-card${nested?' gu-card-flat':''}" data-nested="${nested?'true':'false'}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}" data-tone="${n.a.tone||'plain'}">${n.a.title||n.a.sub?`<header>${n.a.title?`<b>${esc(guV(n.a.title,X))}</b>`:''}${n.a.sub?`<span>${esc(guV(n.a.sub,X))}</span>`:''}</header>`:''}${guKids(n,X)}</section>`;
  }finally{ X.cardDepth--; }
 },
 Row:(n,X)=>`<div class="gu-row" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${guKids(n,X)}</div>`,
 Stat:(n,X)=>`<div class="gu-stat" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}" data-tone="${n.a.tone||'plain'}"><span>${esc(guV(n.a.label,X))}</span><b>${esc(guV(n.a.value,X))}</b>${n.a.sub?`<small>${esc(guV(n.a.sub,X))}</small>`:''}</div>`,
 Text:(n,X)=>`<p class="gu-text${n.a.muted?' muted':''}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Slider:(n,X)=>{ const v=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):n.a.name, u=n.a.unit?guV(n.a.unit,X):'';
  return `<label class="gu-slider" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><span>${esc(l)}</span><input type="range" min="${guN(n.a.min,X,0)}" max="${guN(n.a.max,X,10)}" step="${guN(n.a.step,X,1)}" value="${esc(v)}" data-gu-slider ${guAttr(X,n)} aria-label="${esc(l)}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}><output>${esc(guShow(v)+u)}</output></label>` },
 Choice:(n,X)=>{ const o=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean), cur=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):'';
  return `<div class="gu-choice" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${l?`<span>${esc(l)}</span>`:''}<div class="gu-seg" role="group" aria-label="${esc(l||n.a.name)}">${o.map(x=>`<button type="button" data-k="${n.key}:${esc(x)}" data-act="gu-pick" ${guAttr(X,n)} data-v="${esc(x)}" aria-pressed="${x===cur}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}>${esc(x)}</button>`).join('')}</div></div>` },
 Checklist:(n,X)=>{ const arr=X.S.__cl[n.a.name]||[], it=n.k.filter(x=>x.t==='Item'), d=it.filter((_,i)=>arr[i]).length;
  return `<div class="gu-check" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><div class="gu-ch-h"><span>${d}/${it.length} 完成</span><div class="gu-meter"><i style="--w:${it.length?(d/it.length*100).toFixed(1):0}%"></i></div></div>${it.map((x,i)=>`<button type="button" class="gu-item" role="checkbox" aria-checked="${!!arr[i]}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${x.key}" data-k="${x.key}" data-act="gu-tick" ${guAttr(X,n)} data-i="${i}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}><span class="box">${ic('check')}</span><span class="tx"><b>${esc(guI(guTxt(x),X))}</b>${x.a.sub?`<small>${esc(guV(x.a.sub,X))}</small>`:''}</span></button>`).join('')}${guPend(n)}</div>` },
 Item:(n,X)=>`<p class="gu-text" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">· ${esc(guI(guTxt(n),X))}</p>`,
 Table:(n,X)=>{ const c=String(guV(n.a.cols,X)).split('|'), rows=n.k.filter(x=>x.t==='Tr');
  return `<div class="gu-tw" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><table><thead><tr>${c.map(x=>`<th>${esc(x.trim())}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr class="${r.a.hl?'hl':''}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${r.key}" data-k="${r.key}">${guI(guTxt(r),X).split('|').map(x=>`<td>${esc(x.trim())}</td>`).join('')}</tr>`).join('')}</tbody></table>${guPend(n)}</div>` },
 Tr:(n,X)=>`<p class="gu-text" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Bars:(n,X)=>{ const bs=n.k.filter(x=>x.t==='Bar'), v=bs.map(b=>guN(b.a.value,X,0)), mx=Math.max(1,...v), u=n.a.unit?guV(n.a.unit,X):'';
  return `<div class="gu-bars" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${bs.map((b,i)=>`<div class="gu-bar" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${b.key}" data-k="${b.key}"><span>${esc(guV(b.a.label,X))}</span><span class="tr"><i style="--w:${(v[i]/mx*100).toFixed(1)}%"></i></span><b>${esc(u+guShow(v[i]))}</b></div>`).join('')}${guPend(n)}</div>` },
 Bar:()=>'',
 If:(n,X)=>`<div class="gu-if" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${guOn(X,n.a.test)?guKids(n,X):''}</div>`,
 Actions:(n,X)=>`<div class="gu-acts" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${guKids(n,X)}</div>`,
 Button:(n,X)=>{ X.acts[n.key]={turn:n.a.turn!=null?guV(n.a.turn,X):null,copy:n.a.copy!=null?guV(n.a.copy,X):null};
  return `<button type="button" class="gu-btn${n.a.primary?' primary':''}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}" data-act="gu-btn" data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-presentation-key="${esc(X.identity.presentation_key||'')}" data-stream-message-id="${esc(X.identity.stream_message_id||'')}" data-content-generation="${X.identity.content_generation||0}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}"${X.live||n.open?' disabled':''}>${esc(guI(guTxt(n),X)||'好')}</button>` },
 App:(n,X)=>{ if(n.open||X.live) return `<div class="gu-app-wait" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${X.identity.status&&X.identity.status!=='streaming'?'本轮未成功，小工具未启动':'在写小工具…'}</div>`;
  const h=GU_H[X.mid+n.key]||Math.max(40,Math.min(4000,guN(n.a.height,X,160)));
  return `<iframe class="gu-app" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}" title="秘秘写的小工具" sandbox="allow-scripts" referrerpolicy="no-referrer" style="height:${h}px" srcdoc="${esc(guDoc(n.raw))}"></iframe>` },
 Chart:(n,X)=>{
  const kind=n.a.type||n.a.kind||'bar';
  const title=evalOptStr(n.a.title,X)||'图表';
  const sub=evalOptStr(n.a.sub,X);
  const unit=evalOptStr(n.a.unit,X);
  const pts=[];
  for(const ch of n.k||[]){
   if(ch.t==='Point'||ch.t==='Bar'){
    const lbl=evalOptStr(ch.a.label??ch.a.x??ch.a.name,X);
    const val=evalOptNum(ch.a.value??ch.a.y,X);
    if(val!==undefined) pts.push({label:lbl,value:val,tone:ch.a.tone||'plain'});
   }
  }
  const vals=pts.map(p=>p.value);
  const lin=niceLinearScale(Math.min(0,...vals),Math.max(1,...vals),{tickCount:5});
  const [lo,hi]=lin.domain;
  const W=420,H=192,padL=44,padR=16,padT=22,padB=28,plotW=W-padL-padR,plotH=H-padT-padB;
  const yOf=v=>+(padT+plotH-((v-lo)/(hi-lo||1))*plotH).toFixed(1);
  const baseY=yOf(Math.max(lo,Math.min(hi,0)));
  const grid=lin.ticks.map(gv=>`<line class="gu-chart-grid" x1="${padL}" y1="${yOf(gv)}" x2="${W-padR}" y2="${yOf(gv)}"/><text class="gu-chart-lbl" x="${padL-6}" y="${yOf(gv)+4}" text-anchor="end">${esc(formatTickValue(gv))}</text>`).join('');
  const slotW=plotW/Math.max(1,pts.length),barW=Math.max(8,Math.min(44,+(slotW*0.64).toFixed(1)));
  const bars=pts.map((pt,idx)=>{
   const cx=+(padL+idx*slotW+slotW/2).toFixed(1),y=yOf(pt.value),top=Math.min(y,baseY),bh=Math.max(2,+Math.abs(baseY-y).toFixed(1));
   return `<g><rect class="gu-chart-bar" fill="${colorForSeries(idx,pt.tone)}" x="${+(cx-barW/2).toFixed(1)}" y="${top}" width="${barW}" height="${bh}" rx="3"><title>${esc(pt.label)}: ${esc(guShow(pt.value)+unit)}</title></rect><text class="gu-chart-lbl" x="${cx}" y="${H-8}" text-anchor="middle">${esc(pt.label.slice(0,10))}</text></g>`;
  }).join('');
  return `<figure class="gu-chart" data-chart-type="${esc(kind)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><figcaption class="gu-chart-h"><b>${esc(title)}</b>${sub?`<span>${esc(sub)}</span>`:''}</figcaption><svg class="gu-chart-svg" role="img" data-scale="d3-nice" aria-label="${esc(title)}" viewBox="0 0 ${W} ${H}">${grid}<line class="gu-chart-axis" x1="${padL}" y1="${baseY}" x2="${W-padR}" y2="${baseY}"/>${bars}</svg></figure>`;
 },
 Point:()=>'',
 Series:()=>'',
 Icon:(n,X)=>{
  const name=evalOptStr(n.a.name,X)||'dot', size=evalOptNum(n.a.size,X)||16, tone=n.a.tone||'plain', label=evalOptStr(n.a.label,X);
  return `<span class="gu-icon" data-tone="${esc(tone)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${renderLucideIconSvg(name,{size})}${label?`<span>${esc(label)}</span>`:''}</span>`;
 },
 Diagram:(n,X)=>{
  const kind=n.a.kind||'flowchart', dir=n.a.direction||'LR', title=evalOptStr(n.a.title,X);
  const items=(evalOptStr(n.a.nodes,X)||'Start|Process|Done').split('|').map(s=>s.trim()).filter(Boolean);
  const horiz=dir==='LR', boxW=112, boxH=34, gap=28;
  const W=horiz?Math.max(240,items.length*(boxW+gap)+20):260, H=horiz?96:Math.max(120,items.length*(boxH+gap)+24);
  const nodesSvg=items.map((lbl,i)=>{ const x=horiz?(16+i*(boxW+gap)):74, y=horiz?30:(14+i*(boxH+gap)); return `<g><rect x="${x}" y="${y}" width="${boxW}" height="${boxH}" rx="8" fill="#ffffff" stroke="${colorForSeries(i,'plain')}" stroke-width="1.6"/><text x="${x+boxW/2}" y="${y+21}" text-anchor="middle" font-size="11" fill="#0f172a">${esc(lbl.slice(0,14))}</text></g>`; }).join('');
  return `<figure class="gu-diagram" data-diagram-kind="${esc(kind)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${title?`<figcaption><b>${esc(title)}</b></figcaption>`:''}<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title||kind)}">${nodesSvg}</svg></figure>`;
 },
 Svg:(n,X)=>{
  const vb=evalOptStr(n.a.viewBox,X)||'0 0 240 120', title=evalOptStr(n.a.title,X);
  const clean=String(n.raw||'').replace(/<script[\s\S]*?<\/script>/gi,'').replace(/<foreignObject[\s\S]*?<\/foreignObject>/gi,'').replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi,'').replace(/(?:xlink:)?href\s*=\s*(?:"javascript:[^"]*"|'javascript:[^']*')/gi,'');
  return `<figure class="gu-svg" data-sanitized="true" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${title?`<figcaption><b>${esc(title)}</b></figcaption>`:''}<svg xmlns="http://www.w3.org/2000/svg" viewBox="${esc(vb)}">${clean}</svg></figure>`;
 },
 Math:(n,X)=>{
  const expr=evalOptStr(n.a.expr,X)||guI(guTxt(n),X), display=Boolean(n.a.display), label=evalOptStr(n.a.label,X), tag=display?'div':'span';
  return `<${tag} class="gu-math" data-katex-expr="${esc(expr)}" data-display="${display?'block':'inline'}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${label?`<small>${esc(label)}</small> `:''}<code class="gu-math-src">${esc(expr)}</code></${tag}>`;
 },
 Code:(n,X)=>{
  const lang=evalOptStr(n.a.lang,X)||'text', title=evalOptStr(n.a.title,X);
  return `<div class="gu-code" data-lang="${esc(lang)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${title?`<header><b>${esc(title)}</b><span>${esc(lang)}</span></header>`:''}<pre><code class="lang-${esc(lang)}">${esc(String(n.raw||'').trim())}</code></pre></div>`;
 },
 Map:(n,X)=>{
  const title=evalOptStr(n.a.title,X)||'地图', lat=evalOptNum(n.a.lat,X)??31.2304, lng=evalOptNum(n.a.lng,X)??121.4737, zoom=evalOptNum(n.a.zoom,X)??12;
  const height=Math.max(120,Math.min(360,Math.round(evalOptNum(n.a.height,X)||180))), stopKids=(n.k||[]).filter(c=>c.t==='Stop');
  const markers=stopKids.map(s=>({title:evalOptStr(s.a.title,X)||'Stop',lat:evalOptNum(s.a.lat,X)??lat,lng:evalOptNum(s.a.lng,X)??lng,kind:s.a.kind||'waypoint'}));
  if(!markers.length) markers.push({title,lat,lng,kind:'origin'});
  const nativeSpec=JSON.stringify({title,center:{lat,lng},zoom,markers});
  return `<figure class="gu-map" data-native-map="${esc(nativeSpec)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><figcaption><b>${renderLucideIconSvg('map-pin',{size:14})} ${esc(title)}</b></figcaption>${stopKids.map(c=>guR(c,X)).join('')}</figure>`;
 },
 Stop:(n,X)=>{
  const title=evalOptStr(n.a.title,X), kind=n.a.kind||'waypoint', status=evalOptStr(n.a.status,X);
  return `<div class="gu-stop" data-stop-kind="${esc(kind)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${renderLucideIconSvg(kind==='transit'?'train':'map-pin',{size:16})}<b>${esc(title)}</b>${status?`<span class="gu-badge">${esc(status)}</span>`:''}</div>`;
 },
 ActionCard:(n,X)=>{
  const title=evalOptStr(n.a.title,X), sub=evalOptStr(n.a.sub,X), icon=evalOptStr(n.a.icon,X)||'sparkles', tone=n.a.tone||'plain', promptVal=evalOptStr(n.a.prompt,X), cta=evalOptStr(n.a.cta,X)||'继续';
  let btnHtml='';
  if(promptVal){ X.acts[n.key]={turn:promptVal,copy:null}; btnHtml=`<button type="button" class="gu-btn${n.a.primary?' primary':''}" data-act="gu-btn" data-k="${n.key}" data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}"${X.live||n.open?' disabled':''}>${esc(cta)}</button>`; }
  return `<article class="gu-action-card" data-tone="${esc(tone)}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}"><div class="gu-action-head">${renderLucideIconSvg(icon,{size:18})}<div><b>${esc(title)}</b>${sub?`<small>${esc(sub)}</small>`:''}</div></div>${guKids(n,X)}${btnHtml}</article>`;
 },
 ChoiceChips:(n,X)=>{
  const opts=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean), cur=X.S[n.a.name], lbl=n.a.label?guV(n.a.label,X):'';
  return `<div class="gu-chips-wrap" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${lbl?`<span>${esc(lbl)}</span>`:''}<div class="gu-chips" role="group">${opts.map(opt=>`<button type="button" class="gu-chip" data-act="gu-pick" ${guAttr(X,n)} data-v="${esc(opt)}" aria-pressed="${opt===cur}"${(X.live&&!X.controls[n.a.name]?.local_interactive)?' disabled':''}>${esc(opt)}</button>`).join('')}</div></div>`;
 },
 StepTracker:(n,X)=>{
  const title=evalOptStr(n.a.title,X), steps=String(guV(n.a.steps,X)).split('|').map(x=>x.trim()).filter(Boolean), current=Math.max(0,Math.min(steps.length,Math.round(evalOptNum(n.a.current,X)??1)));
  return `<div class="gu-steps" data-current="${current}" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">${title?`<b>${esc(title)}</b>`:''}<ol>${steps.map((s,i)=>`<li data-state="${i+1<current?'done':i+1===current?'active':'pending'}"><span>${i+1}</span>${esc(s)}</li>`).join('')}</ol></div>`;
 },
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
function fragmentKey(n,X){return JSON.stringify([X.mid,X.identity.state_revision,X.live,dependencies(n).map(name=>[name,X.scope[name],X.S.__cl?.[name],X.controls?.[name]?.local_interactive])]);}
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
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision]),prior=preparedRender.get(root);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(root.k||[]).length;i++)yield* guPrepareRender(root.k[i],X);
 preparedRender.set(root,{signature,count:root.k?.length||0,mutable:root.k?.at(-1)?.open||root.k?.at(-1)?.t==='#text'});
 yield; if(root.t!=='#root')guR(root,X);
}
function guRenderNode(n,X){
 workCounts.render_nodes++;
 if(n.t==='#text'){ const s=n.v.trim(); return s?`<p class="gu-text">${esc(guI(s,X))}</p>`:'' }
 if(typeof GU_R[n.t]!=='function'){
  X.errs.add(`<${n.t}> 没画出来`);
  return `<div class="gu-err gu-err-isolated" role="status" data-isolated-error="true" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">这一块没画出来</div>`;
 }
 try{ return GU_R[n.t](n,X) }catch(e){ X.errs.add(`<${n.t}> 没画出来`); return `<div class="gu-err gu-err-isolated" role="status" data-isolated-error="true" data-render-key="${esc(X.identity.render_prefix||X.mid)}:${n.key}" data-k="${n.key}">这一块没画出来</div>` } }
function guDoc(raw){ const cs=typeof document==='undefined'?{getPropertyValue:()=>''}:getComputedStyle(document.documentElement), vars=['--ink','--ink-2','--ink-3','--sheet','--mist','--mist-2','--line','--font'].map(v=>`${v}:${cs.getPropertyValue(v)}`).join(';');
 return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"><style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--ink);font-family:var(--font)}</style><style>@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}</style></head><body>${raw}<script>new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement)<\/script></body></html>` }

const preparedSyntax=new WeakMap();
export function* guPrepareSyntax(n,key='k'){
 if(!n.open&&n.t!=='#root'&&checkedSyntax.get(n)?.key===key){workCounts.cache_hits++;return;}
 const prior=preparedSyntax.get(n),start=prior?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(n.k||[]).length;i++)yield* guPrepareSyntax(n.k[i],key+'.'+i);
 preparedSyntax.set(n,{count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text'});
 yield;guCheck(n,[],key);
}
export function* guPreparePlain(n,X){
 if(cachedFragment(plainFragments,n,X)){workCounts.cache_hits++;return;}
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision]),prior=preparedPlain.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 for(let i=start;i<(n.k||[]).length;i++)yield* guPreparePlain(n.k[i],X);
 preparedPlain.set(n,{signature,count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text'});
 yield;if(n.t!=='#root')guPlain(n,X,[]);
}
function guBuild(m){
 let built=m.ui.built;
 if(!built){
  const parsed=m.ui.parsed||guParse(m.ui.src),D=[...parsed.D],root=guCheck(parsed.root,D,'k',m.ui.catalog);guInit(root,m.ui.S);
  built=m.ui.built={root,D};
 }
 const X={mid:esc(m.id),identity:m,S:m.ui.S,scope:guScope(m.ui.S),errs:new Set(),acts:{},live:!m.ui.done,controls:m.ui.controls||{}};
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
 const signature=JSON.stringify([X.scope,X.live,X.identity.state_revision]),prior=plainChildrenCache.get(n);
 const start=prior?.signature===signature?Math.max(0,prior.count-(prior.mutable?1:0)):0;
 const children=prior?.signature===signature?prior.children.slice(0,start):[];
 for(let i=start;i<n.k.length;i++)children[i]=guPlain(n.k[i],X,[]);
 for(const lines of children)o.push(...lines);
 plainChildrenCache.set(n,{signature,count:n.k.length,mutable:n.k.at(-1)?.open||n.k.at(-1)?.t==='#text',children});
}
function guPlainNode(n,X,o){workCounts.plain_nodes++; const V=v=>guShow(guV(v,X)), kids=()=>plainChildren(n,X,o);
 switch(n.t){
  case '#root': case 'Row': kids(); break;
  case '#text': { const s=n.v.trim(); if(s) o.push(guI(s,X)); break }
  case 'Card': o.push(`**${n.a.title?V(n.a.title):''}**${n.a.sub?' · '+V(n.a.sub):''}`); kids(); o.push(''); break;
  case 'Stat': o.push(`${V(n.a.label)}：${V(n.a.value)}${n.a.sub?'（'+V(n.a.sub)+'）':''}`); break;
  case 'Text': case 'Item': case 'Tr': o.push(guI(guTxt(n),X)); break;
  case 'Slider': o.push(`${n.a.label?V(n.a.label):n.a.name}：${guShow(X.S[n.a.name])}${n.a.unit?V(n.a.unit):''}`); break;
  case 'Choice': { const opts=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean); o.push(`${n.a.label?V(n.a.label)+'：':''}${X.S[n.a.name]}（可选：${opts.join(' / ')}）`); break }
  case 'Checklist': { const arr=X.S.__cl[n.a.name]||[]; n.k.filter(x=>x.t==='Item').forEach((it,i)=>o.push(`- [${arr[i]?'x':' '}] ${guI(guTxt(it),X)}${it.a.sub?'（'+V(it.a.sub)+'）':''}`)); break }
  case 'Table': { const c=String(guV(n.a.cols,X)).split('|').map(x=>x.trim()); o.push('| '+c.join(' | ')+' |','|'+c.map(()=>' --- |').join('')); n.k.filter(x=>x.t==='Tr').forEach(r=>o.push('| '+guI(guTxt(r),X).split('|').map(x=>x.trim()).join(' | ')+' |')); break }
  case 'Bars': { const u=n.a.unit?V(n.a.unit):''; n.k.filter(x=>x.t==='Bar').forEach(b=>o.push(`- ${V(b.a.label)}：${u}${V(b.a.value)}`)); break }
  case 'If': if(guOn(X,n.a.test)) kids(); break;
  case 'Actions': { const b=n.k.filter(x=>x.t==='Button').map(x=>guI(guTxt(x),X)); if(b.length) o.push('可以回我：'+b.map(x=>'「'+x+'」').join(' ')); break }
  case 'App': o.push('（这里有个小工具，要在面板里打开才能用）'); break }
 return o }
function guPlainText(m){ const {root,X}=guBuild(m); return ((m.text?m.text+'\n\n':'')+guPlain(root,X,[]).join('\n')).replace(/\n{3,}/g,'\n\n').trim()+'\n\n（在面板里打开可以直接点）' }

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
 // A stamp certifies the entire subtree. A superseding render may abandon this
 // generator at any yield, so invalidate before mutation and publish only after
 // all descendants finish. Otherwise a retry can skip a partially updated Card.
 if(a.hasAttribute('data-render-stamp')){a.removeAttribute('data-render-stamp');record('set',a);record('update',a);}
 const finishStamp=()=>{
  const stamp=b.getAttribute('data-render-stamp');
  if(stamp!==null){a.setAttribute('data-render-stamp',stamp);record('set',a);record('update',a);}
 };
 const protectedValue=composing.has(a)||pointing.has(a)||a.ownerDocument?.activeElement===a;
 for(const {name}of [...a.attributes])if(!b.hasAttribute(name)&&!['data-gu-enter','data-genui-motion'].includes(name)&&!(a.dataset.guResize==='true'&&['style','data-gu-resize'].includes(name))&&!(protectedValue&&['value','checked'].includes(name))){a.removeAttribute(name);record('set',a);record('update',a);}
 for(const {name,value}of [...b.attributes])if(name!=='data-render-stamp'&&a.getAttribute(name)!==value&&!(protectedValue&&['value','checked'].includes(name))){a.setAttribute(name,value);record('set',a);record('update',a);}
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
