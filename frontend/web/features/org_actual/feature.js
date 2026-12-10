import {language,updateCopy} from '../../shared/i18n.js';
import { scrollMotion } from '../../shared/ui/motion.js';
// U16: native organization presentation, Core-backed proposals and call evidence.
const mounted = new WeakMap();
const text=(doc,zh,en)=>language(doc)==='en'?en:zh;
const local=(ctx,zh,en)=>text(ctx.root?.ownerDocument,zh,en);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const LOCAL_ERROR=Symbol();
const known=(ctx,zh,en)=>Object.assign(new Error(local(ctx,zh,en)),{[LOCAL_ERROR]:[zh,en]});
const errorText=(ctx,error)=>error?.[LOCAL_ERROR]?local(ctx,...error[LOCAL_ERROR]):local(ctx,'错误详情（原文）：','Error detail (original): ')+(error?.message||'');
const state = ctx => { const s=mounted.get(ctx); if(!s) throw new Error('Actual organization is not mounted'); return s; };
const actual = ctx => ctx.prototype.get('view')==='org' && ctx.prototype.get('orgMode')==='actual';
const slot = (ctx,id) => ctx.root.querySelector(`#${id}`) || ctx.slots[id];
const count = (data,id) => data?.history.seat_totals?.find(c=>c.seat_id===id)?.count ?? data?.history.counts.filter(c=>c.seat_id===id).reduce((sum,c)=>sum+c.count,0) ?? 0;
const temps = (data,id) => data?.history.current.runs.filter(r=>r.spawned_by===id && (r.kind==='temporary' || r.seat_id!==id)).length ?? 0;
const name = (data,id,doc) => data?.seats.find(s=>s.id===id)?.name || id || text(doc,'未归属','Unassigned');
const mismatch = (data,id) => {const seat=data?.seats.find(s=>s.id===id);return seat?data.history.counts.filter(c=>c.seat_id===id && c.count>=5 && ![seat.parent,...(seat.called_via||[])].includes(c.caller_seat_id)):[];};

export function coverageHTML(data,doc) {
  const t=(zh,en)=>text(doc,zh,en);
  const h=data.history,c=h.coverage;
  const scope=c.complete?t('完整观察','Complete observation'):c.ratio==null?t('覆盖未知','Coverage unknown'):t(`部分观察 ${(c.ratio*100).toFixed(1)}%`,`Partial observation ${(c.ratio*100).toFixed(1)}%`);
  return `<div class="ro" data-org-coverage><p>${t('当前协作','Current collaboration')} · ${esc(h.current.source)} · ${esc(h.current.as_of)}<br>${t('读取文件更新','Source file updated')} ${esc(h.current.file_updated_at)} · ${t('仅已观察运行记录，非完整当前宿主清单','Observed runs only; not a complete current host inventory')}</p>`+
    `<p>${t('30 天调用','30-day calls')} · [${esc(h.window_start)}, ${esc(h.window_end)}) · ${esc(h.timezone)}<br>${esc(scope)} · ${t('同步','Synced')} ${esc(c.synced_at || t('未知','Unknown'))} · ${t('来源','Source')} ${esc(h.source.id)}<br>${t('稳定 run_id + call_id 去重；临时 agent 归入 spawned_by。未归属','Deduplicated by run_id and call_id; temporary agents are attributed to spawned_by. Unassigned')} ${h.unassigned.reduce((a,c)=>a+(c.count || 1),0)} ${t('次；不可计数记录','; uncountable records')} ${h.diagnostics.length} ${t('条。','.')}</p>`+
    c.intervals.map(i=>`<p>${esc(i.start)} → ${esc(i.end)} · ${esc(i.evidence_ref)}</p>`).join('')+'</div>';
}

export function graphLayout(data, vertical, collab) {
  const nodes=new Map(), links=[], seats=data.seats;
  const byId=new Map(seats.map(s=>[s.id,s])); let index=0,leaf=0;
  const visit=(seat,depth,seen=new Set())=>{
    if(nodes.has(seat.id)||seen.has(seat.id))return;
    const node={id:seat.id,label:seat.name,kind:seat.layer,role:seat.purpose || '',temps:temps(data,seat.id),x:vertical?depth*64:0,y:vertical?index++*90:depth*196};
    nodes.set(seat.id,node);
    const children=seats.filter(s=>s.parent===seat.id); children.forEach(s=>visit(s,depth+1,new Set([...seen,seat.id])));
    if(!vertical)node.x=children.length?children.reduce((a,s)=>a+nodes.get(s.id).x,0)/children.length:leaf++*144;
  };
  seats.filter(s=>!byId.has(s.parent)).forEach(s=>visit(s,0));seats.forEach(s=>visit(s,0));
  const seen=new Set(),add=(a,b,cls,n=0)=>{if(a===b||!nodes.has(a)||!nodes.has(b))return;const key=`${a}/${b}/${cls}`;if(seen.has(key))return;seen.add(key);links.push({s:a,t:b,cls,count:n});};
  // The current graph uses only current run evidence; 30-day counts animate
  // separate optional links, labelled as historical rather than current runs.
  data.history.current.runs.forEach(r=>add(r.spawned_by,byId.has(r.seat_id)?r.seat_id:r.spawned_by,'p'));
  if(collab){
    data.history.counts.forEach(c=>add(c.caller_seat_id,c.seat_id,mismatch(data,c.seat_id).includes(c)?'off':'v',c.count));
    seats.forEach(s=>{if(s.parent)add(s.parent,s.id,'g');});
  }
  return {nodes,links,vh:Math.max(0,(index-1)*90),caps:[],boxes:[],bands:[]};
}

function proposals(ctx) {
  const s=state(ctx); if(!s.data)return '';
  if(!s.data.proposals?.length && !s.data.decisions?.length) return '';
  // Keep the fixed propsHTML renderer and original prop/prop-undo controls.
  const previous=ctx.prototype.get('PROPOSALS');const projected=previous.map(p=>({...p,kind:s.data.proposals.find(x=>x.proposal_id===p.id)?.kind || local(ctx,'组织建议','Organization proposal')}));let html;try{ctx.prototype.set('PROPOSALS',projected);html=ctx.prototype.call('propsHTML');}finally{ctx.prototype.set('PROPOSALS',previous);}
  const receipts=s.data.decisions.map(d=>`<div class="ro" style="overflow-wrap:anywhere" data-decision-ref="${esc(d.decision_ref)}">${esc(d.decision_ref)} · v${d.revision} · ${esc(({prepared:local(ctx,'已准备，待提交','Prepared; awaiting commit'),committed:local(ctx,'已提交','Committed'),conflict:local(ctx,'冲突','Conflict')})[d.state]||d.state)}${d.correction_of?` · ${local(ctx,'更正','Correction')} ${esc(d.correction_of)}`:''}<br>${esc(d.before_version)} → ${esc(d.after_version)}</div>`).join('');
  let output=html.replace('模型对照登记表和 30 天调用记录写的','对照登记表和有来源的调用证据提出');
  if(language(ctx.root?.ownerDocument)==='en')output=output.replace('调整建议','Change proposals').replace('对照登记表和有来源的调用证据提出，你采纳了才改登记表','Proposals use the registry and sourced call evidence; the registry changes only when accepted').replaceAll('>撤销</button>','>Undo</button>').replaceAll('>知道了</button>','>Acknowledge</button>').replaceAll('>不采纳</button>','>Reject</button>').replaceAll('>采纳</button>','>Accept</button>').replaceAll('>知道了：','>Acknowledged: ').replaceAll('>已采纳：','>Accepted: ').replaceAll('>不采纳：','>Rejected: ');
  return output+receipts;
}
function mark(ctx,seat,size=24) {
  // Native mascot and icon renderer, with concrete seat object (no sample ID).
  const groups=ctx.prototype.get('GROUPS');
  return ctx.prototype.call('seatMark',seat.id==='build'&&!groups.length?{...seat,id:'generic'}:seat,size);
}
function row(ctx,seat) {
  const d=state(ctx).data,n=count(d,seat.id),off=mismatch(d,seat.id);
  return `<button class="orow ${ctx.prototype.get('orgSel')===seat.id?'sel':''}" data-act="oseat" data-id="${esc(seat.id)}"><span class="om">${mark(ctx,seat)}</span><span class="ot"><b>${esc(seat.name)}</b><span class="opur">${esc(seat.purpose || '')}</span><span class="ometa"><i>${esc(seat.id)}</i><i>${temps(d,seat.id)} ${local(ctx,'个临时在跑','temporary runs')}</i>${off.map(c=>`<i class="offtag">${esc(name(d,c.caller_seat_id,ctx.root?.ownerDocument))} ${local(ctx,'常叫 · 未登记','frequently calls · unregistered')}</i>`).join('')}</span></span><span class="ou"><b>${n}<small>${local(ctx,'次已观察',' observed calls')}</small></b></span></button>`;
}
function viewHTML(ctx) {
  const s=state(ctx),graph=ctx.prototype.get('orgView')==='graph';
  const tabs=`<div class="seg oseg2" role="tablist"><button role="tab" data-act="orgview" data-id="graph" aria-selected="${graph}">${local(ctx,'图谱','Graph')}</button><button role="tab" data-act="orgview" data-id="list" aria-selected="${!graph}">${local(ctx,'列表','List')}</button></div>`;
  const toolbar=`<div class="org-toolbar">${tabs}<button type="button" class="org-refresh-btn" data-act="org-actual-refresh">${local(ctx,'刷新','Refresh')}</button></div>`;
  const error=s.error?`<p class="ro" role="alert">${esc(errorText(ctx,s.error))} · ${esc(s.error.code || 'READ_FAILED')}</p>`:'';
  const totalCalls=s.data?(s.data.history.seat_totals||s.data.history.counts).reduce((a,c)=>a+c.count,0):0;
  const meta=s.data?`<details class="org-source-meta"><summary>${local(ctx,`近 30 天已观察 ${totalCalls} 次协作调用 · 查看统计来源`,`${totalCalls} observed collaboration calls (30d) · Details`)}</summary><div class="org-source-meta-body">${coverageHTML(s.data,ctx.root?.ownerDocument)}</div></details>`:'';
  return `<div class="org">${toolbar}${error}`+(s.data?
    `${s.data.source.kind==='fixture'?`<p class="ro">${local(ctx,'示例数据（非实时）','Sample fixture (not live)')}</p>`:''}`+
    (graph && s.data.seats.length?ctx.prototype.call('graphHTML')+`<div class="oglegend"><span><i class="lk p"></i>${local(ctx,'当前运行派生关系','Relationships from current runs')}</span><span><i class="lk v"></i>${local(ctx,'30 天历史调用','30-day call history')}</span><span><i class="lk g"></i>${local(ctx,'正式组织参照','Formal organization reference')}</span></div>`:`<div class="ocols"><div class="ocol"><div class="otree">${s.data.seats.map(seat=>row(ctx,seat)).join('')}</div></div></div>`)+meta+proposals(ctx):`<p class="ro">${local(ctx,'暂无实际协作记录。','No collaboration observations yet.')}</p>`)+'</div>';
}
function panel(ctx,element,localeOnly=false) {
  if(!actual(ctx))return;
  const s=state(ctx),seat=s.data?.seats.find(x=>x.id===ctx.prototype.get('orgSel'));
  const body=element||slot(ctx,'p-body'),title=slot(ctx,'p-title');
  if(title)title.textContent=seat?.name || local(ctx,'实际协作','Actual collaboration');
  if(!body)return;
  if(!s.data){const html=`<p class="ro">${local(ctx,'实际协作尚未连接','Actual collaboration not connected')}</p>`;if(localeOnly)updateCopy(body,html);else body.innerHTML=html;return;}
  const d=s.data,h=d.history;
  const evidence=h.counts.filter(c=>!seat||c.seat_id===seat.id);
  const diffs=seat?mismatch(d,seat.id):d.seats.flatMap(x=>mismatch(d,x.id));
  const totalCalls=seat?count(d,seat.id):(h.seat_totals || h.counts).reduce((a,c)=>a+c.count,0);
  const html=(seat?`<div class="d-title">${esc(seat.purpose || seat.name)}</div>`:'')+
    `<div class="ostat"><div><b>${totalCalls}</b><span>${local(ctx,'30 天已观察调用','Observed calls in 30 days')}</span></div><div><b>${seat?temps(d,seat.id):h.current.runs.length}</b><span>${local(ctx,'当前运行记录','Current run records')}</span></div></div>`+
    (diffs.length ? `<div class="d-h">${local(ctx,'和登记表不一致','Differences from registry')}</div>${diffs.map(c=>`<div class="kv"><span>${esc(name(d,c.caller_seat_id,ctx.root?.ownerDocument))} → ${esc(name(d,c.seat_id,ctx.root?.ownerDocument))}</span><b>${c.count} ${local(ctx,'次','calls')}</b></div>`).join('')}` : '')+
    (evidence.length ? `<div class="d-h">${local(ctx,'调用证据','Call evidence')}</div>${evidence.map(c=>`<details><summary>${esc(name(d,c.caller_seat_id,ctx.root?.ownerDocument))} → ${esc(name(d,c.seat_id,ctx.root?.ownerDocument))} · ${c.count} ${local(ctx,'次','calls')}</summary>${c.evidence.map(e=>`<p class="ro">${esc(e.run_id)} / ${esc(e.call_id)} · ${esc(e.occurred_at || `${e.interval_start} → ${e.interval_end}`)} · ${e.count || 1} ${local(ctx,'次','calls')} · ${esc(e.evidence_ref)}</p>`).join('')}</details>`).join('')}` : '')+
    (h.unassigned.length ? `<div class="d-h">${local(ctx,'未归属','Unassigned')}</div>${h.unassigned.map(c=>`<p class="ro">${esc(c.run_id)} / ${esc(c.call_id)} · ${esc(c.unassigned_reason || local(ctx,'身份未识别','Unidentified'))} · ${esc(c.evidence_ref)}</p>`).join('')}` : '')+
    (!diffs.length && !evidence.length && !h.unassigned.length ? `<p class="empty-line">${local(ctx,'近 30 天暂无跨岗位协作调用记录。','No cross-seat collaboration calls recorded in the last 30 days.')}</p>` : '')+
    `<details class="org-source-meta"><summary>${local(ctx,'统计范围与来源','Observation coverage & source')}</summary><div class="org-source-meta-body">${coverageHTML(d,ctx.root?.ownerDocument)}</div></details>`;
  if(localeOnly)updateCopy(body,html);else body.innerHTML=html;
}
function modeTabs(ctx) {
  if(ctx.prototype.get('view')!=='org')return;
  const thread=slot(ctx,'thread');if(!thread||thread.querySelector('.org-tabs'))return;
  const mode=ctx.prototype.get('orgMode');
  thread.insertAdjacentHTML('afterbegin',`<div class="org-tabs"><button data-act="orgmode" data-id="formal" aria-pressed="${mode==='formal'}">${local(ctx,'正式组织','Formal organization')}</button><button data-act="orgmode" data-id="actual" aria-pressed="${mode==='actual'}">${local(ctx,'实际协作','Actual collaboration')}</button></div>`);
}
function render(ctx) {
  if(!actual(ctx)){modeTabs(ctx);return;}
  const thread=slot(ctx,'thread');if(thread)thread.innerHTML=viewHTML(ctx);
  if(state(ctx).data?.seats.length && ctx.prototype.get('orgView')==='graph')ctx.prototype.call('graphMount');
  panel(ctx);modeTabs(ctx);
}
function ingest(ctx,data) {
  if(data.contract_version!=='org_actual.v1'||!Array.isArray(data.seats)||!Array.isArray(data.proposals)||!Array.isArray(data.history?.counts))throw known(ctx,'实际协作契约不匹配','Actual collaboration contract mismatch');
  if((data.source.kind==='fixture'||data.history.source.kind==='fixture')&&!ctx.fixture)throw known(ctx,'真实模式拒绝 fixture 数据','Live mode rejects fixture data');
  const filteredSeats=data.seats.filter(seat=>!(seat&&seat.name==='inherit'&&(seat.profile_ref==='inherit'||seat.declaration_source==='mimi_orchestration.execution_profiles')));
  const s=state(ctx);s.data={...data,seats:filteredSeats};s.error=null;
  // These are U16-owned compatibility projections, never the authority. U15
  // owns SEATS; mutation emits a readback event rather than writing its state.
  ctx.prototype.set('CALLS',data.history.counts.map(c=>[c.caller_seat_id,c.seat_id,c.count]));
  ctx.prototype.set('PROPOSALS',data.proposals.map(p=>({id:p.proposal_id,seat:p.seat_id,kind:p.kind || '组织建议',text:p.text,
    info:!p.operations.length,st:p.status==='open'?null:p.status==='rejected'?'no':'ok'})));
}
async function refresh(ctx,{throwErrors=false,force=false}={}) {
  const s=state(ctx);if(s.busy.size&&!force){s.refreshQueued=true;return;}const token=++s.request;
  try {const data=await ctx.http('/api/features/org_actual/snapshot');if(s.disposed||token!==s.request)return;ingest(ctx,data);}
  catch(error){if(s.disposed||token!==s.request)return;s.error=error;s.data=null;ctx.prototype.set('CALLS',[]);ctx.prototype.set('PROPOSALS',[]);if(throwErrors){render(ctx);throw error;}}
  render(ctx);
}
async function decide(payload,ctx,undo=false) {
  const s=state(ctx),id=payload.id || payload.args?.[0];
  if(s.busy.has(id))throw known(ctx,'此建议正在写回，请等待回执','This proposal is being written; await its receipt');
  const p=s.data?.proposals.find(p=>p.proposal_id===id);if(!p)throw known(ctx,'建议已变更，请刷新','Proposal changed; refresh');
  const value=payload.value ?? payload.dataset?.v ?? payload.args?.[1];
  const choice=undo?'undo':value==='ok'?'accept':value==='no'?'reject':null;if(!choice)throw known(ctx,'未知组织决定','Unknown organization decision');
  if(!ctx.auth.authenticated||!ctx.auth.principal)throw known(ctx,'可信宿主身份尚未连接','Trusted host identity not connected');
  const signature=JSON.stringify([id,choice,p.revision,s.data.registry_version]);
  // Retain key after transport failure so a real retry replays the same intent.
  let pending=s.pending.get(id);if(pending?.signature!==signature){pending={signature,key:globalThis.crypto.randomUUID()};s.pending.set(id,pending);}
  const token=++s.request;s.busy.add(id);
  try {
    const data=await ctx.http('/api/features/org_actual/decisions',{method:'POST',body:{proposal_id:id,choice,
      expected_version:p.revision,expected_registry_version:s.data.registry_version,request_key:pending.key}});
    if(!s.disposed&&token===s.request){ingest(ctx,data);s.pending.delete(id);ctx.emit('org:registry-changed',{registry_version:data.registry_version,decision_ref:data.receipt.decision_ref});render(ctx);}
    return data.receipt;
  }catch(error){
    if(!s.disposed){s.error=error;if(error.status===409){s.pending.delete(id);await refresh(ctx,{force:true});s.error=error;}render(ctx);}
    throw error;
  }finally{s.busy.delete(id);if(!s.busy.size&&s.refreshQueued){s.refreshQueued=false;await refresh(ctx);}}
}

export default {
  id:'org_actual',
  async mount(ctx) {
    const s={data:null,error:null,request:0,disposed:false,busy:new Set(),pending:new Map()};mounted.set(ctx,s);
    if (!ctx.fixture) { ctx.prototype.set('CALLS', []); ctx.prototype.set('PROPOSALS', []); }
    const original=new Map(),replace=(key,fn)=>{original.set(key,ctx.prototype.get(key));ctx.prototype.set(key,fn);};
    replace('treeLayout',()=>{if(!actual(ctx))return original.get('treeLayout')();if(s.data)Object.assign(ctx.prototype.get('GR'),graphLayout(s.data,ctx.prototype.get('GR').vert,ctx.prototype.get('orgCollab')));});
    replace('nodeMark',node=>{if(!actual(ctx)||!s.data)return original.get('nodeMark')(node);const seat=s.data.seats.find(x=>x.id===node.id);return seat?mark(ctx,seat,node.kind==='apex'||node.kind==='middle'?26:20):original.get('nodeMark')(node);});
    replace('graphTip',id=>{
      if(!actual(ctx))return original.get('graphTip')(id);
      const el=slot(ctx,'ogtip'),seat=s.data?.seats.find(s=>s.id===id),gr=ctx.prototype.get('GR'),node=gr.nodes.get(id);
      if(!el)return;if(!seat||!node){el.hidden=true;return;}
      el.innerHTML=`<b>${esc(seat.name)}</b><span>${local(ctx,'30 天已观察','Observed in 30 days')} ${count(s.data,id)} ${local(ctx,'次','calls')} · ${s.data.history.coverage.complete?local(ctx,'完整观察','Complete observation'):local(ctx,'部分观察','Partial observation')}</span><small>${esc(s.data.history.current.as_of)}</small>`;
      el.hidden=false;el.style.left=Math.max(10,Math.min(gr.w-240,gr.tx+node.x*gr.k+40))+'px';el.style.top=Math.max(10,gr.ty+node.y*gr.k-36)+'px';
    });
    replace('graphMount',()=>{
      if(!actual(ctx))return original.get('graphMount')();if(!s.data?.seats.length)return;
      original.get('graphMount')();
      const graph=slot(ctx,'ograph');
      const select=id=>{if(!s.data.seats.some(x=>x.id===id))return;ctx.prototype.set('orgSel',ctx.prototype.get('orgSel')===id?null:id);ctx.prototype.call('graphHL');panel(ctx);if(ctx.prototype.get('orgSel'))ctx.prototype.call('openPanel');};
      if(graph){
        graph.onpointerup=event=>{const gr=ctx.prototype.get('GR'),pan=gr.pan;gr.pan=null;if(!pan||pan.moved)return;if(pan.node)select(pan.node);else{ctx.prototype.set('orgSel',null);ctx.prototype.call('graphHL');panel(ctx);}};
        graph.onkeydown=event=>{const node=event.target.closest('.gn2');if(node&&['Enter',' '].includes(event.key)){event.preventDefault();select(node.dataset.id);}};
        graph.ondblclick=event=>{const id=event.target.closest('.gn2')?.dataset.id;if(id)void ctx.dispatch('oseat-go',{id}).catch(error=>ctx.ui.toast(error.message));};
      }
      graph?.querySelectorAll('.gn2').forEach(node=>{node.classList.remove('idle');const sub=node.querySelector('small');if(sub)sub.textContent=local(ctx,`已观察 ${count(s.data,node.dataset.id)} 次`,`Observed ${count(s.data,node.dataset.id)} calls`);node.setAttribute('aria-label',name(s.data,node.dataset.id,ctx.root?.ownerDocument));});
    });
    const invalidateAuth = () => {
      s.request++;
      s.data = null;
      s.pending.clear();
      s.error = Object.assign(known(ctx, '身份状态需要重新确认', 'Identity requires re-confirmation'), { code: 'AUTH_REQUIRED' });
      ctx.prototype.set('CALLS', []);
      ctx.prototype.set('PROPOSALS', []);
      render(ctx);
    };
    const off=[ctx.on('shell:render-thread',({view})=>{if(view==='org')render(ctx);}),ctx.on('shell:render-panel',({view,element})=>{if(view==='org')panel(ctx,element);}),
      ctx.on('shell:view',({id})=>{if(id==='org')void refresh(ctx);}),ctx.on('org:controls',()=>{if(actual(ctx)&&!s.data&&!s.busy.size)void refresh(ctx);else render(ctx);}),
      ctx.on('org:registry',detail=>{if(actual(ctx)){if(detail?.version&&s.data?.registry_version&&detail.version!==s.data.registry_version&&!s.busy.size)void refresh(ctx);else render(ctx);}}),
      ctx.on('auth:stale',invalidateAuth),ctx.on('auth:retired',invalidateAuth)];
    const doc=ctx.root?.ownerDocument;const onLanguage=()=>{if(!actual(ctx))return;const thread=slot(ctx,'thread'),current=thread?.querySelector('.org');if(current){const template=doc.createElement('template');template.innerHTML=viewHTML(ctx);const oldGraph=current.querySelector('#ograph'),newGraph=template.content.querySelector('#ograph');if(oldGraph&&newGraph)newGraph.replaceWith(oldGraph.cloneNode(true));updateCopy(current,template.content.firstElementChild.innerHTML);}panel(ctx,undefined,true);for(const el of thread?.querySelectorAll('.org-tabs [data-act=orgmode]')||[])el.textContent=el.dataset.id==='formal'?local(ctx,'正式组织','Formal organization'):local(ctx,'实际协作','Actual collaboration');for(const node of thread?.querySelectorAll('#ograph .gn2')||[]){const sub=node.querySelector('small');if(sub&&s.data)sub.textContent=local(ctx,`已观察 ${count(s.data,node.dataset.id)} 次`,`Observed ${count(s.data,node.dataset.id)} calls`);}const hover=ctx.prototype.get('GR')?.hover;if(hover)ctx.prototype.call('graphTip',hover);};doc?.addEventListener?.('mimi:language',onLanguage);
    await refresh(ctx);
    return ()=>{s.disposed=true;doc?.removeEventListener?.('mimi:language',onLanguage);s.request++;off.forEach(fn=>fn());original.forEach((value,key)=>ctx.prototype.set(key,value));mounted.delete(ctx);};
  },
  actions:{
    'org-actual-refresh':(_,ctx)=>refresh(ctx,{throwErrors:true}),
    'org-prop':({id},ctx)=>{ctx.prototype.set('orgMode','actual');ctx.prototype.set('orgView','list');render(ctx);const el=ctx.root.ownerDocument.getElementById(`prop-${id}`);el?.scrollIntoView({behavior:scrollMotion(ctx.root.ownerDocument.defaultView),block:'center'});},
    'prop':(payload,ctx)=>decide(payload,ctx),
    'prop-undo':(payload,ctx)=>decide(payload,ctx,true)
  }
};
