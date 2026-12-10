import {language,updateCopy} from '../../shared/i18n.js';
// U15: read-only registry projection through the frozen mount-v1 ports.
const mounted = new WeakMap();
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const display = value => value == null ? '未设置' : typeof value === 'object' ? JSON.stringify(value) : String(value);
const formatTime = value => {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const shortVersion = value => {
  const s = String(value ?? '');
  return s.startsWith('sha256:') && s.length > 19 ? `${s.slice(0, 15)}…` : s;
};
const isInternalInheritSeat = seat =>
  Boolean(seat && seat.name === 'inherit' && (seat.profile_ref === 'inherit' || seat.declaration_source === 'mimi_orchestration.execution_profiles'));
const l=(ctx,zh,en)=>language(ctx?.root?.ownerDocument)==='en'?en:zh;
const LOCAL_ERROR=Symbol();
const known=(ctx,zh,en)=>Object.assign(new Error(l(ctx,zh,en)),{[LOCAL_ERROR]:[zh,en]});
const errorText=(ctx,error)=>error?.[LOCAL_ERROR]?l(ctx,...error[LOCAL_ERROR]):l(ctx,'错误详情（原文）：','Error detail (original): ')+(error?.message||'');
const statusLabel=(ctx,status)=>({active:l(ctx,'启用','Active'),paused:l(ctx,'暂停','Paused'),archived:l(ctx,'归档','Archived')})[status]||l(ctx,'未知','Unknown');
const layerLabel=(ctx,layer)=>({apex:l(ctx,'你','You'),middle:l(ctx,'中间线','Middle line'),core:l(ctx,'干活的','Core workers'),techno:l(ctx,'定标准、做检查','Standards and checks'),support:l(ctx,'按需调用的部门','On-demand departments')})[layer] ?? ctx.prototype.get('LAYERS')[layer];
export function layoutSeats(seats, vertical = false, doc) {
  const byId = new Map(seats.map(s => [s.id, s])), nodes = new Map();
  let row = 0, leaf = 0;
  const visit = (s, depth) => {
    if (nodes.has(s.id)) return;
    const n = {id:s.id, x:0, y:0, label:s.name, kind:s.layer, role:statusLabel({root:{ownerDocument:doc}},s.status), temps:s.temp_count ?? 0};
    nodes.set(s.id, n);
    if (vertical) { n.x = depth * 64; n.y = row++ * 90; }
    const kids = seats.filter(x => x.parent === s.id);
    kids.forEach(k => visit(k, depth + 1));
    if (!vertical) { n.x = kids.length ? kids.reduce((a,k) => a + nodes.get(k.id).x, 0) / kids.length : leaf++ * 144; n.y = depth * 196; }
  };
  seats.filter(s => !byId.has(s.parent)).forEach(s => visit(s, 0));
  seats.forEach(s => visit(s, 0));
  const links = seats.filter(s => byId.has(s.parent)).map(s => ({s:s.parent,t:s.id,cls:'p'}));
  seats.forEach(s => (s.called_via || []).filter(id => byId.has(id)).forEach(id => links.push({s:id,t:s.id,cls:'v'})));
  return {nodes,links,vh:Math.max(0, (row - 1) * 90)};
}

function state(ctx) { const s = mounted.get(ctx); if (!s) throw new Error('Organization is not mounted'); return s; }
function isFormal(ctx) { return ctx.prototype.get('orgMode') !== 'actual'; }
function mark(ctx, seat, size=26) {
  if (seat.id === 'build' && !ctx.prototype.get('GROUPS').length) return ctx.prototype.call('seatMark', {...seat,id:'generic'}, size);
  return ctx.prototype.call('seatMark', seat, size);
}
function detail(ctx, seat) {
  const s = state(ctx), name = id => s.data?.seats.find(x => x.id === id)?.name || id || l(ctx,'无','None');
  const kv = (label, value, title = '') => `<div class="kv"><span style="flex-shrink:0">${escape(label)}</span><b style="min-width:0;overflow-wrap:anywhere;white-space:normal"${title ? ` title="${escape(title)}"` : ''}>${escape(value==null?l(ctx,'未设置','Not set'):display(value))}</b></div>`;
  return `<div class="d-meta">${escape(layerLabel(ctx,seat.layer))} · ${l(ctx,'上级','Parent')} ${escape(name(seat.parent))}</div><div class="d-title">${escape(seat.purpose || seat.name)}</div>` +
    kv(l(ctx,'岗位 ID','Seat ID'),seat.seat_id) + kv(l(ctx,'登记状态','Registry status'),statusLabel(ctx,seat.status)) + kv(l(ctx,'运行状态','Runtime status'),seat.runtime_availability === 'unknown' ? l(ctx,'已登记（待检测）','Registered') : seat.runtime_availability) +
    kv(l(ctx,'下属岗位','Child seats'),s.data.seats.filter(x=>x.parent===seat.id).map(x=>`${x.name} (${x.id})`).join('、') || l(ctx,'无','None')) +
    (seat.called_via?.length ? kv(l(ctx,'平时转来','Called via'),seat.called_via.map(name).join('、')) : '') +
    kv(l(ctx,'入口','Entry'),seat.entry) +
    `<div class="d-h">${l(ctx,'权限与配置','Permissions & configuration')}</div>` +
    kv(l(ctx,'注册权限','Registered permissions'),seat.permissions) +
    kv(l(ctx,'模型','Model'),seat.model) + kv(l(ctx,'记忆','Memory'),seat.memory) + kv(l(ctx,'派生执行者','Spawned workers'),seat.spawn) + kv(l(ctx,'预算','Budget'),seat.budget) +
    (seat.temp_count != null ? kv(l(ctx,'临时任务','Temporary runs'),seat.temp_count) : '') +
    kv(l(ctx,'登记版本','Registry version'),shortVersion(s.data.version),s.data.version) +
    `<div class="t-foot" style="padding:18px 6px 0"><button class="primary" data-act="oseat-go" data-id="${escape(seat.id)}">${l(ctx,'去对话','Open conversation')}</button></div>`;
}
function list(ctx) {
  const s = state(ctx), seats = s.data?.seats || [];
  const row = seat => `<button class="orow ${ctx.prototype.get('orgSel')===seat.id?'sel':''}" data-act="oseat" data-id="${escape(seat.id)}"><span class="om">${mark(ctx,seat,24)}</span><span class="ot"><b>${escape(seat.name)}</b><span class="opur">${escape(seat.purpose || '')}</span><span class="ometa"><i>${escape(seat.id)}</i><i>${escape(statusLabel(ctx,seat.status))}</i>${seat.model!=null?`<i>${escape(display(seat.model))}</i>`:''}${seat.spawn?.temps_only?`<i>${l(ctx,'仅临时执行者','Temporary workers only')}</i>`:''}</span></span>${seat.temp_count == null ? '' : `<span class="ou">${l(ctx,seat.temp_count+' 个临时',seat.temp_count+' temporary')}</span>`}</button>`;
  const subtree = seat => row(seat) + (seats.some(x=>x.parent===seat.id) ? `<div class="osub"><div class="otree">${seats.filter(x=>x.parent===seat.id).map(subtree).join('')}</div></div>` : '');
  const ids = new Set(seats.map(x=>x.id));
  return `<div class="ocols">${seats.filter(x=>!ids.has(x.parent)).map(x=>`<div class="ocol">${subtree(x)}</div>`).join('')}</div>`;
}
function overview(ctx) {
  return `<p class="d-p">${state(ctx).data?.seats.length ?? 0} ${l(ctx,'个登记岗位。点任一岗位查看配置与权限；此页只读。','registered seats. Select a seat to view configuration and permissions; this page is read-only.')}</p>`;
}
function syncHeader(ctx) {
  const ident=ctx.slots.ident || ctx.root.querySelector('#ident');
  if(ident){
    const sub=ident.querySelector('small'),n=state(ctx).data?.seats.length ?? 0,instances=state(ctx).data?.instances;
    if(sub)sub.textContent=instances==null
      ? l(ctx,`${n} 个登记岗位`,`${n} registered seats`)
      : l(ctx,`${n} 个登记岗位 · ${instances.length} 个临时在跑`,`${n} registered seats · ${instances.length} temporary running`);
  }
}
function orgHTML(ctx) {
  syncHeader(ctx);
  const s=state(ctx), graph=ctx.prototype.get('orgView')==='graph';
  const tabs=`<div class="seg oseg2" role="tablist"><button role="tab" data-act="orgview" data-id="graph" aria-selected="${graph}">${l(ctx,'图谱','Graph')}</button><button role="tab" data-act="orgview" data-id="list" aria-selected="${!graph}">${l(ctx,'列表','List')}</button></div>`;
  const toolbar=`<div class="org-toolbar">${tabs}<button type="button" class="org-refresh-btn" data-act="org-refresh">${l(ctx,'刷新','Refresh')}</button></div>`;
  const updated=formatTime(s.data?.as_of);
  const metaSummary=s.data
    ? (s.data.source.kind==='fixture'
        ? l(ctx,'示例组织（非真实组织）','Sample fixture (not live)')
        : l(ctx,`正式组织登记表${updated ? ' · 更新于 ' + updated : ''}`,`Organization registry${updated ? ' · Updated ' + updated : ''}`))
    : l(ctx,'正式组织尚未读取','Formal organization not loaded');
  const rawSource=s.data ? `正式 registry · ${s.data.source.id} · ${s.data.version} · ${s.data.as_of}` : '';
  const diagText=s.data?.diagnostics.length ? l(ctx,`${s.data.diagnostics.length} 项可选字段未填写（使用默认配置）`,`${s.data.diagnostics.length} optional fields unset (using defaults)`) : '';
  const metaBlock=s.data
    ? `<details class="org-source-meta"><summary data-org-source>${escape(metaSummary)}</summary><div class="org-source-meta-body"><p class="ro" style="overflow-wrap:anywhere">${escape(rawSource)}</p>${diagText?`<p class="ro">${escape(diagText)}</p>`:''}</div></details>`
    : `<p class="ro" data-org-source>${escape(metaSummary)}</p>`;
  const warning=s.error ? `<p class="ro" role="alert">${escape(errorText(ctx,s.error))} (${escape(s.error.code || 'READ_FAILED')})</p>` : '';
  return `<div class="org">${toolbar}${warning}` +
    (s.data?.seats.length ? graph ? ctx.prototype.call('graphHTML') + `<div class="oglegend"><span><i class="lk p"></i>${l(ctx,'上下级','Reporting line')}</span><span><i class="lk v"></i>${l(ctx,'平时转来','Called via')}</span></div>` : list(ctx) : `<p class="ro">${l(ctx,'没有可显示的正式岗位','No formal seats to display')}</p>`) +
    `${metaBlock}</div>`;
}
function render(ctx) {
  if (ctx.prototype.get('view') !== 'org') return;
  if (!isFormal(ctx)) { ctx.emit('org:controls', {source:'org_formal'}); return; }
  const thread=ctx.slots.thread || ctx.root.querySelector('#thread');
  if (thread) { thread.innerHTML=orgHTML(ctx); if (state(ctx).data?.seats.length && ctx.prototype.get('orgView')==='graph') ctx.prototype.call('graphMount'); }
  syncHeader(ctx);
  renderPanel(ctx);
  ctx.emit('org:controls', {source:'org_formal'});
}
function renderPanel(ctx, element) {
  if (ctx.prototype.get('view') !== 'org' || !isFormal(ctx)) return;
  const s=state(ctx), selected=s.data?.seats.find(x=>x.id===ctx.prototype.get('orgSel'));
  const panel=element || ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  const title=ctx.slots['p-title'] || ctx.root.querySelector('#p-title');
  if (title) title.textContent=selected?.name || l(ctx,'组织','Organization');
  if (panel) panel.innerHTML=selected ? detail(ctx,selected) : overview(ctx);
}
async function refresh(ctx) {
  const s=state(ctx), request=++s.request;
  try {
    const data=await ctx.http('/api/features/org_formal/registry');
    if (request!==s.request || s.disposed) return;
    if (data.contract_version!=='seats.v1' || !Array.isArray(data.seats) || (data.source.kind==='fixture' && !ctx.fixture)) throw known(ctx,'登记表契约或来源不匹配','Registry contract or source mismatch');
    const visibleSeats = data.seats.filter(seat => !isInternalInheritSeat(seat));
    const filteredData = { ...data, seats: visibleSeats };
    s.data=filteredData; s.error=null;
    visibleSeats.forEach(seat=>{ seat.temp_count=filteredData.instances==null?null:filteredData.instances.filter(x=>x.spawned_by===seat.id).length; });
    ctx.prototype.set('SEATS',visibleSeats.map(seat=>({...seat,via:seat.called_via,mem:seat.memory})));
    if (!visibleSeats.some(x=>x.id===ctx.prototype.get('orgSel'))) ctx.prototype.set('orgSel',null);
    ctx.emit('org:registry',{...filteredData});
  } catch (error) {
    if (request!==s.request || s.disposed) return;
    s.data=null; s.error=error; ctx.prototype.set('SEATS',[]); ctx.prototype.set('orgSel',null);
    ctx.emit('org:registry-unavailable',{code:error.code || 'READ_FAILED'});
  }
  render(ctx);
}
async function openSeat(payload,ctx) {
  const s=state(ctx), seat=s.data?.seats.find(x=>x.id===payload.id);
  if (!seat) throw known(ctx,'岗位已不存在，请刷新登记表','Seat no longer exists; refresh registry');
  if (seat.status!=='active') throw known(ctx,'该岗位已暂停或归档','Seat is paused or archived');
  if (!ctx.auth.authenticated || !ctx.auth.principal || !ctx.auth.allowed_seats?.includes(seat.seat_id)) throw known(ctx,'宿主未授权此岗位入口','Host has not authorized this seat');
  if (seat.entry==null) throw known(ctx,'岗位入口未配置','Seat entry is not configured');
  ctx.emit('org:seat-open',{seat_id:seat.seat_id,registry_version:s.data.version,entry:seat.entry});
  await ctx.dispatch('view',{id:seat.seat_id,seat_id:seat.seat_id,registry_version:s.data.version});
}

export default {
  id:'org_formal',
  async mount(ctx) {
    const s={data:null,error:null,request:0,disposed:false}; mounted.set(ctx,s);
    if (!ctx.fixture) { ctx.prototype.set('SEATS', []); ctx.prototype.set('orgSel', null); }
    const original=new Map(), replace=(name, fn)=>{original.set(name,ctx.prototype.get(name));ctx.prototype.set(name,fn);};
    replace('seatMark',(seat,size)=>{
      if(seat?.id==='build' && !ctx.prototype.get('GROUPS').length) return original.get('seatMark')({...seat,id:'generic'},size);
      return original.get('seatMark')(seat,size);
    });
    replace('treeLayout',()=>{
      if (!isFormal(ctx)) return original.get('treeLayout')();
      const gr=ctx.prototype.get('GR'), layout=layoutSeats(s.data?.seats || [],gr.vert,ctx.root?.ownerDocument);
      Object.assign(gr,layout,{caps:[],boxes:[],bands:[]});
      gr.links=layout.links.filter(l=>l.cls==='p'||ctx.prototype.get('orgCollab'));
    });
    replace('orgHTML',()=>isFormal(ctx)?orgHTML(ctx):original.get('orgHTML')());
    replace('seatDetail',(seat,inChat)=>isFormal(ctx)&&s.data?.seats.some(x=>x.id===seat.id)?detail(ctx,seat):original.get('seatDetail')(seat,inChat));
    replace('orgOverview',()=>isFormal(ctx)?overview(ctx):original.get('orgOverview')());
    replace('offCalls',id=>{
      const calls=original.get('offCalls')(id);
      return isFormal(ctx)?calls.filter(c=>s.data?.seats.some(seat=>seat.id===c[0])):calls;
    });
    replace('tempsOf',id=>s.data?.seats.find(x=>x.id===id)?.temp_count ?? 0);
    replace('graphTip',id=>{
      if (!isFormal(ctx)) return original.get('graphTip')(id);
      const el=ctx.root.querySelector('#ogtip'), seat=s.data?.seats.find(x=>x.id===id), gr=ctx.prototype.get('GR'), node=gr.nodes.get(id);
      if(!el)return;
      if(!seat || !node || ctx.root.ownerDocument.defaultView.matchMedia('(max-width:760px)').matches){el.hidden=true;return;}
      el.innerHTML=`<b>${escape(seat.name)}</b><span>${escape(seat.purpose || layerLabel(ctx, seat.layer) || seat.id)}</span><div class="tk"><i>${l(ctx,'登记状态','Registry status')}</i><em>${escape(statusLabel(ctx,seat.status))}</em></div>${seat.temp_count!=null?`<div class="tk"><i>${l(ctx,'临时任务','Temporary runs')}</i><em>${escape(display(seat.temp_count))}</em></div>`:''}<small>${l(ctx,'点一下看详情 · 双击进对话','Click for details · double-click for conversation')}</small>`;
      el.hidden=false;
      const sx=gr.tx+node.x*gr.k, sy=gr.ty+node.y*gr.k;
      let left=sx+40*gr.k+14;if(left+el.offsetWidth>gr.w-10)left=sx-40*gr.k-14-el.offsetWidth;
      el.style.left=Math.max(10,left)+'px';el.style.top=Math.max(10,sy-36)+'px';
    });
    replace('graphMount',()=>{
      if (!isFormal(ctx)) return original.get('graphMount')();
      if (!s.data?.seats.length) return;
      // Retain the original graph renderer, pointer pan, keyboard selection and zoom.
      original.get('graphMount')();
      const graph=ctx.root.querySelector('#ograph');
      // Formal registry has no call-history authority. Do not draw prototype log facts.
      graph?.querySelector('#ogflow')?.replaceChildren();
      graph?.querySelectorAll('.gbadge').forEach(badge=>badge.remove());
      graph?.querySelectorAll('.gn2').forEach(node=>{
        const seat=s.data.seats.find(x=>x.id===node.dataset.id);
        if(!seat)return;
        node.classList.remove('idle'); node.setAttribute('aria-label',`${seat.name}，${statusLabel(ctx,seat.status)}`);
        const sub=node.querySelector('small'); if(sub)sub.textContent=seat.temp_count==null ? (seat.purpose || statusLabel(ctx,seat.status)) : `${statusLabel(ctx,seat.status)} · ${l(ctx,seat.temp_count+' 个临时在跑',seat.temp_count+' temporary running')}`;
      });
      if(graph)graph.ondblclick=event=>{const id=event.target.closest('.gn2')?.dataset.id;if(id)void openSeat({id},ctx).catch(error=>ctx.ui.toast(error.message));};
    });
    const invalidateAuth = () => {
      s.request++;
      s.data = null;
      s.error = Object.assign(known(ctx, '身份状态需要重新确认', 'Identity requires re-confirmation'), { code: 'AUTH_REQUIRED' });
      ctx.prototype.set('SEATS', []);
      ctx.prototype.set('orgSel', null);
      ctx.emit('org:registry-unavailable', { code: 'AUTH_REQUIRED' });
      render(ctx);
    };
    const off=[ctx.on('org:registry-changed',()=>{void refresh(ctx);}),ctx.on('shell:render-thread',({view})=>{if(view==='org')render(ctx);}),
      ctx.on('shell:render-panel',({view,element})=>{if(view==='org')renderPanel(ctx,element);}),
      ctx.on('shell:view',({id})=>{if(id==='org')void refresh(ctx);}),
      ctx.on('auth:stale',invalidateAuth),ctx.on('auth:retired',invalidateAuth)];
    const doc=ctx.root?.ownerDocument;const onLanguage=()=>{if(ctx.prototype.get('view')!=='org'||!isFormal(ctx))return;const thread=ctx.slots.thread || ctx.root.querySelector('#thread'),current=thread?.querySelector('.org');if(current){const template=doc.createElement('template');template.innerHTML=orgHTML(ctx);const oldGraph=current.querySelector('#ograph'),newGraph=template.content.querySelector('#ograph');if(oldGraph&&newGraph)newGraph.replaceWith(oldGraph.cloneNode(true));updateCopy(current,template.content.firstElementChild.innerHTML);}const body=ctx.slots['p-body'] || ctx.root.querySelector('#p-body'),seat=s.data?.seats.find(x=>x.id===ctx.prototype.get('orgSel'));if(body)updateCopy(body,seat?detail(ctx,seat):overview(ctx));for(const el of thread?.querySelectorAll('.org-tabs [data-act=orgmode]')||[])el.textContent=el.dataset.id==='formal'?l(ctx,'正式组织','Formal organization'):l(ctx,'实际协作','Actual collaboration');const title=ctx.slots['p-title']||ctx.root.querySelector('#p-title');if(title&&!seat)title.textContent=l(ctx,'组织','Organization');for(const node of thread?.querySelectorAll('#ograph .gn2')||[]){const item=s.data?.seats.find(x=>x.id===node.dataset.id);if(!item)continue;node.setAttribute('aria-label',`${item.name}，${statusLabel(ctx,item.status)}`);const sub=node.querySelector('small');if(sub)sub.textContent=item.temp_count==null ? (item.purpose || statusLabel(ctx,item.status)) : `${statusLabel(ctx,item.status)} · ${l(ctx,item.temp_count+' 个临时在跑',item.temp_count+' temporary running')}`;}const hover=ctx.prototype.get('GR')?.hover;if(hover)ctx.prototype.call('graphTip',hover);};doc?.addEventListener?.('mimi:language',onLanguage);
    await refresh(ctx);
    return ()=>{s.disposed=true;doc?.removeEventListener?.('mimi:language',onLanguage);s.request++;off.forEach(fn=>fn());original.forEach((fn,name)=>ctx.prototype.set(name,fn));mounted.delete(ctx);};
  },
  actions:{
    'org-refresh':(_,ctx)=>refresh(ctx),
    'orgmode':({id},ctx)=>{if(!['formal','actual'].includes(id))throw known(ctx,'未知组织模式','Unknown organization mode');ctx.prototype.set('orgMode',id);ctx.prototype.call('renderThread');ctx.prototype.call('renderPanel');render(ctx);},
    'orgview':({id},ctx)=>{if(!['graph','list'].includes(id))throw known(ctx,'未知组织视图','Unknown organization view');ctx.prototype.set('orgView',id);if(isFormal(ctx))render(ctx);else ctx.prototype.call('renderThread');},
    'oseat':({id},ctx)=>{if(!state(ctx).data?.seats.some(x=>x.id===id))throw known(ctx,'未知岗位 ID','Unknown seat ID');ctx.prototype.set('orgSel',ctx.prototype.get('orgSel')===id&&ctx.root.ownerDocument.defaultView.matchMedia('(min-width:1181px)').matches?null:id);render(ctx);if(ctx.prototype.get('orgSel')){try{ctx.prototype.call('showPanelWide');}catch{ctx.prototype.call('openPanel');}}else{ctx.prototype.call('renderPanel');}},
    'org-bg':(_,ctx)=>{ctx.prototype.set('orgSel',null);render(ctx);},
    'oseat-go':openSeat,
    'og-collab':(_,ctx)=>{ctx.prototype.set('orgCollab',!ctx.prototype.get('orgCollab'));render(ctx);},
    'og-zoom':({id},ctx)=>{if(id==='fit')return ctx.prototype.call('graphFit');if(!['in','out'].includes(id))throw known(ctx,'未知缩放操作','Unknown zoom action');const gr=ctx.prototype.get('GR');ctx.prototype.call('zoomAt',gr.w/2,gr.h/2,id==='in'?1.25:.8);}
  }
};
