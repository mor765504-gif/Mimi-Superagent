// Native parser, restricted evaluator, renderer and DOM patch extracted from the fixed Mimi source.
import { GU_CAT } from './catalog.js';
export const esc = v => String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic = name => `<svg class="ico"><use href="#i-${esc(name)}"/></svg>`;
const GU_FN={ceil:Math.ceil,floor:Math.floor,round:(x,d=0)=>Math.round(x*10**d)/10**d,min:Math.min,max:Math.max,abs:Math.abs};
const GU_H={};
const own=(o,k)=>o!=null&&typeof o==='object'&&Object.prototype.hasOwnProperty.call(o,k);

function guEval(src,S){
 const T=src.match(/\d+(?:\.\d+)?|[A-Za-z_][\w.]*|>=|<=|==|!=|&&|\|\||"[^"]*"|'[^']*'|[-+*/%()<>,!?:]/g)||[];
 if(T.join('').replace(/\s+/g,'')!==src.replace(/\s+/g,'')||!T.length) throw 0;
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
function guParse(src){
 const root={t:'#root',a:{},k:[]}, st=[root], D=[]; let i=0;
 const top=()=>st[st.length-1], text=s=>{ if(s) top().k.push({t:'#text',v:s}) };
 while(i<src.length){
  const lt=src.indexOf('<',i);
  if(lt<0){ let s=src.slice(i); const o=s.lastIndexOf('{'); if(o>s.lastIndexOf('}')){D.push('表达式尚未写完');s=s.slice(0,o);} text(s); break }
  text(src.slice(i,lt));
  if(!/[A-Za-z\/]/.test(src[lt+1]||'')){ if(lt+1>=src.length) break; text('<'); i=lt+1; continue }
  const gt=guTagEnd(src,lt); if(gt<0){ D.push('标签尚未写完'); break }
  const raw=src.slice(lt+1,gt).trim(); i=gt+1;
  if(raw[0]==='/'){ const nm=raw.slice(1).trim(), at=st.map(x=>x.t).lastIndexOf(nm); if(at>0){ if(at!==st.length-1) D.push(`结束标签 </${nm}> 前还有未闭合元素`); st.length=at; } else D.push(`多余的结束标签 </${nm}>，已忽略`); continue }
  const self=raw.endsWith('/'), body=self?raw.slice(0,-1):raw, nm=body.match(/^[A-Za-z]\w*/)[0];
  const attr=body.slice(nm.length); const rest=attr.replace(/([A-Za-z_][\w-]*)(?:\s*=\s*(?:"[^"]*"|'[^']*'|\{[^}]*\}))?/g,''); if(rest.trim()) D.push(`<${nm}> 的属性语法不合法`);
  const node={t:nm,a:guAttrs(attr),k:[]}; top().k.push(node);
  if(nm==='App'&&!self){ const end=src.indexOf('</App>',i); if(end<0){ node.raw=src.slice(i); node.open=true; i=src.length; break } node.raw=src.slice(i,end); i=end+6; continue }
  if(!self) st.push(node);
 }
 st.slice(1).forEach(x=>x.open=true); if(st.length>1) D.push('元素尚未闭合');
 return {root,D} }

/* 校验：按目录清洗属性；key 用原始位置，流式变长时保持稳定 */
function guCheck(n,D,key){
 if(n.t==='#text') return n;
 const c=n.t==='#root'?{p:{}}:own(GU_CAT,n.t)?GU_CAT[n.t]:null; if(!c){ D.push(`不认识的组件 <${n.t}>，已去掉`); return null }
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
 const k=c.raw?[]:n.k.map((ch,i)=>guCheck(ch,D,key+'.'+i)).filter(Boolean);
 return {t:n.t,a,k,key,raw:n.raw,open:n.open,leaf:n.open&&!k.some(x=>x.open)} }

function guInit(n,S){
 if(n.t==='Slider'&&!own(S,n.a.name)){ const v=typeof n.a.value==='number'?n.a.value:typeof n.a.min==='number'?n.a.min:0; S[n.a.name]=v }
 if(n.t==='Choice'&&!own(S,n.a.name)){ const o=String(n.a.options).split('|').map(x=>x.trim()).filter(Boolean); S[n.a.name]=n.a.value&&o.includes(n.a.value)?n.a.value:o[0]||'' }
 if(n.t==='Checklist'){ const arr=S.__cl[n.a.name]=S.__cl[n.a.name]||[]; n.k.filter(x=>x.t==='Item').forEach((it,i)=>{ if(arr[i]===undefined) arr[i]=!!it.a.done }) }
 (n.k||[]).forEach(x=>guInit(x,S)) }
function guScope(S){ const o={}; Object.keys(S).forEach(k=>{ if(k!=='__cl') o[k]=S[k] }); Object.entries(S.__cl).forEach(([k,arr])=>{ const d=arr.filter(Boolean).length; o[k]={done:d,total:arr.length,left:arr.length-d} }); return o }

const guShow=v=>typeof v==='number'?(+v.toFixed(2)).toLocaleString('zh-CN'):typeof v==='boolean'?(v?'是':'否'):String(v);
function guX(X,e){ try{ return guEval(e,X.scope) }catch(_){ X.errs.add(`算不出 {${e}}`); return '…' } }
const guI=(s,X)=>String(s).replace(/\{([^{}]*)\}/g,(_,e)=>guShow(guX(X,e)));
const guV=(v,X)=>typeof v==='object'&&v?guX(X,v.x):typeof v==='string'?guI(v,X):v;
const guN=(v,X,d)=>{ const r=+guV(v,X); return v==null||!isFinite(r)?d:r };
const guTxt=n=>n.k.filter(x=>x.t==='#text').map(x=>x.v).join('').trim();
const guPend=n=>n.leaf?`<div class="gu-pend" data-k="${n.key}.p" aria-hidden="true"></div>`:'';
const guKids=(n,X)=>n.k.map(c=>guR(c,X)).join('')+guPend(n);
const guOn=(X,e)=>{ const v=guX(X,e); return v!=='…'&&!!v };
const guAttr=(X,n)=>`data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}" data-name="${esc(n.a.name)}"`;
const GU_R={
 Card:(n,X)=>`<section class="gu-card" data-k="${n.key}" data-tone="${n.a.tone||'plain'}">${n.a.title||n.a.sub?`<header>${n.a.title?`<b>${esc(guV(n.a.title,X))}</b>`:''}${n.a.sub?`<span>${esc(guV(n.a.sub,X))}</span>`:''}</header>`:''}${guKids(n,X)}</section>`,
 Row:(n,X)=>`<div class="gu-row" data-k="${n.key}">${guKids(n,X)}</div>`,
 Stat:(n,X)=>`<div class="gu-stat" data-k="${n.key}" data-tone="${n.a.tone||'plain'}"><span>${esc(guV(n.a.label,X))}</span><b>${esc(guV(n.a.value,X))}</b>${n.a.sub?`<small>${esc(guV(n.a.sub,X))}</small>`:''}</div>`,
 Text:(n,X)=>`<p class="gu-text${n.a.muted?' muted':''}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Slider:(n,X)=>{ const v=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):n.a.name, u=n.a.unit?guV(n.a.unit,X):'';
  return `<label class="gu-slider" data-k="${n.key}"><span>${esc(l)}</span><input type="range" min="${guN(n.a.min,X,0)}" max="${guN(n.a.max,X,10)}" step="${guN(n.a.step,X,1)}" value="${esc(v)}" data-gu-slider ${guAttr(X,n)} aria-label="${esc(l)}"${X.live?' disabled':''}><output>${esc(guShow(v)+u)}</output></label>` },
 Choice:(n,X)=>{ const o=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean), cur=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):'';
  return `<div class="gu-choice" data-k="${n.key}">${l?`<span>${esc(l)}</span>`:''}<div class="gu-seg" role="group" aria-label="${esc(l||n.a.name)}">${o.map(x=>`<button type="button" data-k="${n.key}:${esc(x)}" data-act="gu-pick" ${guAttr(X,n)} data-v="${esc(x)}" aria-pressed="${x===cur}"${X.live?' disabled':''}>${esc(x)}</button>`).join('')}</div></div>` },
 Checklist:(n,X)=>{ const arr=X.S.__cl[n.a.name]||[], it=n.k.filter(x=>x.t==='Item'), d=it.filter((_,i)=>arr[i]).length;
  return `<div class="gu-check" data-k="${n.key}"><div class="gu-ch-h"><span>${d}/${it.length} 完成</span><div class="gu-meter"><i style="--w:${it.length?(d/it.length*100).toFixed(1):0}%"></i></div></div>${it.map((x,i)=>`<button type="button" class="gu-item" role="checkbox" aria-checked="${!!arr[i]}" data-k="${x.key}" data-act="gu-tick" ${guAttr(X,n)} data-i="${i}"${X.live?' disabled':''}><span class="box">${ic('check')}</span><span class="tx"><b>${esc(guI(guTxt(x),X))}</b>${x.a.sub?`<small>${esc(guV(x.a.sub,X))}</small>`:''}</span></button>`).join('')}${guPend(n)}</div>` },
 Item:(n,X)=>`<p class="gu-text" data-k="${n.key}">· ${esc(guI(guTxt(n),X))}</p>`,
 Table:(n,X)=>{ const c=String(guV(n.a.cols,X)).split('|'), rows=n.k.filter(x=>x.t==='Tr');
  return `<div class="gu-tw" data-k="${n.key}"><table><thead><tr>${c.map(x=>`<th>${esc(x.trim())}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr class="${r.a.hl?'hl':''}" data-k="${r.key}">${guI(guTxt(r),X).split('|').map(x=>`<td>${esc(x.trim())}</td>`).join('')}</tr>`).join('')}</tbody></table>${guPend(n)}</div>` },
 Tr:(n,X)=>`<p class="gu-text" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Bars:(n,X)=>{ const bs=n.k.filter(x=>x.t==='Bar'), v=bs.map(b=>guN(b.a.value,X,0)), mx=Math.max(1,...v), u=n.a.unit?guV(n.a.unit,X):'';
  return `<div class="gu-bars" data-k="${n.key}">${bs.map((b,i)=>`<div class="gu-bar" data-k="${b.key}"><span>${esc(guV(b.a.label,X))}</span><span class="tr"><i style="--w:${(v[i]/mx*100).toFixed(1)}%"></i></span><b>${esc(u+guShow(v[i]))}</b></div>`).join('')}${guPend(n)}</div>` },
 Bar:()=>'',
 If:(n,X)=>`<div class="gu-if" data-k="${n.key}">${guOn(X,n.a.test)?guKids(n,X):''}</div>`,
 Actions:(n,X)=>`<div class="gu-acts" data-k="${n.key}">${guKids(n,X)}</div>`,
 Button:(n,X)=>{ X.acts[n.key]={turn:n.a.turn!=null?guV(n.a.turn,X):null,copy:n.a.copy!=null?guV(n.a.copy,X):null};
  return `<button type="button" class="gu-btn${n.a.primary?' primary':''}" data-k="${n.key}" data-act="gu-btn" data-mid="${X.mid}" data-session-id="${esc(X.identity.session_id||'')}" data-message-id="${esc(X.identity.message_id||'')}" data-block-id="${esc(X.identity.block_id||'')}" data-state-revision="${X.identity.state_revision||0}"${X.live||n.open?' disabled':''}>${esc(guI(guTxt(n),X)||'好')}</button>` },
 App:(n,X)=>{ if(n.open||X.live) return `<div class="gu-app-wait" data-k="${n.key}">${X.identity.status&&X.identity.status!=='streaming'?'本轮未成功，小工具未启动':'在写小工具…'}</div>`;
  const h=GU_H[X.mid+n.key]||Math.max(40,Math.min(4000,guN(n.a.height,X,160)));
  return `<iframe class="gu-app" data-k="${n.key}" title="秘秘写的小工具" sandbox="allow-scripts" referrerpolicy="no-referrer" style="height:${h}px" srcdoc="${esc(guDoc(n.raw))}"></iframe>` }};
function guR(n,X){
 if(n.t==='#text'){ const s=n.v.trim(); return s?`<p class="gu-text">${esc(guI(s,X))}</p>`:'' }
 try{ return GU_R[n.t](n,X) }catch(e){ X.errs.add(`<${n.t}> 没画出来`); return `<div class="gu-err" data-k="${n.key}">这一块没画出来</div>` } }
function guDoc(raw){ const cs=typeof document==='undefined'?{getPropertyValue:()=>''}:getComputedStyle(document.documentElement), vars=['--ink','--ink-2','--ink-3','--sheet','--mist','--mist-2','--line','--font'].map(v=>`${v}:${cs.getPropertyValue(v)}`).join(';');
 return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"><style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--ink);font-family:var(--font)}</style><style>@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}</style></head><body>${raw}<script>new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement)<\/script></body></html>` }

function guBuild(m){
 const {root:r,D}=guParse(m.ui.src), root=guCheck(r,D,'k'); guInit(root,m.ui.S);
 const X={mid:esc(m.id),identity:m,S:m.ui.S,scope:guScope(m.ui.S),errs:new Set(),acts:{},live:!m.ui.done};
 return {root,X,D} }
function guHTML(m){ const {root,X,D}=guBuild(m); const inner=root.k.map(c=>guR(c,X)).join('')+(m.ui.done?'':guPend({leaf:1,key:'k'}));
 m.ui.acts=X.acts; m.ui.diag=[...new Set([...D,...X.errs])]; return `<div class="gu" data-gu="${esc(m.id)}">${inner}</div>` }
function guPlain(n,X,o){ const V=v=>guShow(guV(v,X)), kids=()=>n.k.forEach(c=>guPlain(c,X,o));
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
function guMorph(a,b,ops){
 for(const {name} of [...a.attributes]) if(!b.hasAttribute(name)){ a.removeAttribute(name); ops.set++ }
 for(const {name,value} of [...b.attributes]) if(a.getAttribute(name)!==value){ a.setAttribute(name,value); ops.set++ }
 if(a.tagName==='INPUT'){ if(document.activeElement!==a&&a.value!==b.value) a.value=b.value; return }
 if(a.tagName==='IFRAME') return;
 const B=[...b.childNodes], same=(x,y)=>x.nodeType===y.nodeType&&(x.nodeType!==1||(x.tagName===y.tagName&&x.dataset.k===y.dataset.k));
 B.forEach((bn,i)=>{ const an=a.childNodes[i];
  if(!an){ a.appendChild(bn); ops.create++ }
  else if(same(an,bn)){ if(an.nodeType===1) guMorph(an,bn,ops); else if(an.data!==bn.data){ an.data=bn.data; ops.set++ } }
  else { a.replaceChild(bn,an); ops.place++ } });
 while(a.childNodes.length>B.length){ a.lastChild.remove(); ops.remove++ } }

export { guEval, guParse, guCheck, guInit, guScope, guBuild, guHTML, guPlainText, guMorph, guR, guDoc, guV, guN };
