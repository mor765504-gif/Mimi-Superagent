// U15: read-only registry projection through the frozen mount-v1 ports.
const mounted = new WeakMap();
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const display = value => value == null ? '未配置 / 未知' : typeof value === 'object' ? JSON.stringify(value) : String(value);
const labels = {active:'启用',paused:'暂停',archived:'归档'};
export function layoutSeats(seats, vertical = false) {
  const byId = new Map(seats.map(s => [s.id, s])), nodes = new Map();
  let row = 0, leaf = 0;
  const visit = (s, depth) => {
    if (nodes.has(s.id)) return;
    const n = {id:s.id, x:0, y:0, label:s.name, kind:s.layer, role:labels[s.status] || '未知', temps:s.temp_count ?? 0};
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
  const s = state(ctx), name = id => s.data?.seats.find(x => x.id === id)?.name || id || '无';
  const kv = (label, value) => `<div class="kv"><span style="flex-shrink:0">${escape(label)}</span><b style="min-width:0;overflow-wrap:anywhere;white-space:normal">${escape(display(value))}</b></div>`;
  return `<div class="d-meta">${escape(ctx.prototype.get('LAYERS')[seat.layer])} · 上级 ${escape(name(seat.parent))}</div><div class="d-title">${escape(seat.purpose || seat.name)}</div>` +
    kv('岗位 ID',seat.seat_id) + kv('登记状态',labels[seat.status]) + kv('运行可用性',seat.runtime_availability === 'unknown' ? '未知（登记状态不代表运行可用）' : seat.runtime_availability) +
    kv('下属岗位',s.data.seats.filter(x=>x.parent===seat.id).map(x=>`${x.name} (${x.id})`).join('、') || '无') +
    kv('平时转来',seat.called_via?.map(name).join('、')) + kv('入口',seat.entry) +
    `<div class="d-h">权限</div>${kv('注册权限',seat.permissions)}<div class="d-h">配置</div>` +
    kv('模型',seat.model) + kv('记忆',seat.memory) + kv('派生执行者',seat.spawn) + kv('预算',seat.budget) +
    kv('临时 agent 在跑',seat.temp_count) + kv('来源版本',s.data.version) +
    `<div class="t-foot" style="padding:18px 6px 0"><button class="primary" data-act="oseat-go" data-id="${escape(seat.id)}">去对话</button></div>`;
}
function list(ctx) {
  const s = state(ctx), seats = s.data?.seats || [];
  const row = seat => `<button class="orow ${ctx.prototype.get('orgSel')===seat.id?'sel':''}" data-act="oseat" data-id="${escape(seat.id)}"><span class="om">${mark(ctx,seat,24)}</span><span class="ot"><b>${escape(seat.name)}</b><span class="opur">${escape(seat.purpose || '')}</span><span class="ometa"><i>${escape(seat.id)}</i><i>${escape(labels[seat.status])}</i><i>${escape(display(seat.model))}</i>${seat.spawn?.temps_only?'<i>仅临时执行者</i>':''}</span></span><span class="ou">${seat.temp_count == null?'未知':seat.temp_count+' 个临时'}</span></button>`;
  const subtree = seat => row(seat) + (seats.some(x=>x.parent===seat.id) ? `<div class="osub"><div class="otree">${seats.filter(x=>x.parent===seat.id).map(subtree).join('')}</div></div>` : '');
  const ids = new Set(seats.map(x=>x.id));
  return `<div class="ocols">${seats.filter(x=>!ids.has(x.parent)).map(x=>`<div class="ocol">${subtree(x)}</div>`).join('')}</div>`;
}
function overview(ctx) {
  return `<p class="d-p">${state(ctx).data?.seats.length ?? 0} 个登记岗位。点任一岗位查看配置与权限；此页只读。</p>`;
}
function syncHeader(ctx) {
  const ident=ctx.slots.ident || ctx.root.querySelector('#ident');
  if(ident){const sub=ident.querySelector('small');if(sub)sub.textContent=`${state(ctx).data?.seats.length ?? 0} 个登记岗位 · 临时数量${state(ctx).data?.instances==null?'未知':state(ctx).data.instances.length+' 个'}`;}
}
function orgHTML(ctx) {
  syncHeader(ctx);
  const s=state(ctx), graph=ctx.prototype.get('orgView')==='graph';
  const tabs=`<div class="seg oseg2" role="tablist"><button role="tab" data-act="orgview" data-id="graph" aria-selected="${graph}">图谱</button><button role="tab" data-act="orgview" data-id="list" aria-selected="${!graph}">列表</button></div>`;
  const source=s.data ? `${s.data.source.kind==='fixture'?'示例 / fixture · 非真实组织':'正式 registry'} · ${s.data.source.id} · ${s.data.version} · ${s.data.as_of}` : '正式组织尚未读取';
  const warning=s.error ? `<p class="ro" role="alert">${escape(s.error.message)} (${escape(s.error.code || 'READ_FAILED')})</p>` : '';
  return `<div class="org">${tabs}<p class="ro" style="overflow-wrap:anywhere" data-org-source>${escape(source)}</p><button data-act="org-refresh">刷新登记表</button>${warning}` +
    (s.data?.seats.length ? graph ? ctx.prototype.call('graphHTML') + '<div class="oglegend"><span><i class="lk p"></i>上下级</span><span><i class="lk v"></i>平时转来</span></div>' : list(ctx) : '<p class="ro">没有可显示的正式岗位</p>') +
    (s.data?.diagnostics.length ? `<p class="ro">${s.data.diagnostics.length} 项未配置字段；岗位详情显示未知。</p>` : '') + '</div>';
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
  if (title) title.textContent=selected?.name || '组织';
  if (panel) panel.innerHTML=selected ? detail(ctx,selected) : overview(ctx);
}
async function refresh(ctx) {
  const s=state(ctx), request=++s.request;
  try {
    const data=await ctx.http('/api/features/org_formal/registry');
    if (request!==s.request || s.disposed) return;
    if (data.contract_version!=='seats.v1' || !Array.isArray(data.seats) || (data.source.kind==='fixture' && !ctx.fixture)) throw new Error('登记表契约或来源不匹配');
    s.data=data; s.error=null;
    data.seats.forEach(seat=>{ seat.temp_count=data.instances==null?null:data.instances.filter(x=>x.spawned_by===seat.id).length; });
    ctx.prototype.set('SEATS',data.seats.map(seat=>({...seat,via:seat.called_via,mem:seat.memory})));
    if (!data.seats.some(x=>x.id===ctx.prototype.get('orgSel'))) ctx.prototype.set('orgSel',null);
    ctx.emit('org:registry',{...data});
  } catch (error) {
    if (request!==s.request || s.disposed) return;
    s.data=null; s.error=error; ctx.prototype.set('SEATS',[]); ctx.prototype.set('orgSel',null);
    ctx.emit('org:registry-unavailable',{code:error.code || 'READ_FAILED'});
  }
  render(ctx);
}
async function openSeat(payload,ctx) {
  const s=state(ctx), seat=s.data?.seats.find(x=>x.id===payload.id);
  if (!seat) throw new Error('岗位已不存在，请刷新登记表');
  if (seat.status!=='active') throw new Error('该岗位已暂停或归档');
  if (!ctx.auth.authenticated || !ctx.auth.principal || !ctx.auth.allowed_seats?.includes(seat.seat_id)) throw new Error('宿主未授权此岗位入口');
  if (seat.entry==null) throw new Error('岗位入口未配置');
  ctx.emit('org:seat-open',{seat_id:seat.seat_id,registry_version:s.data.version,entry:seat.entry});
  await ctx.dispatch('view',{id:seat.seat_id,seat_id:seat.seat_id,registry_version:s.data.version});
}

export default {
  id:'org_formal',
  async mount(ctx) {
    const s={data:null,error:null,request:0,disposed:false}; mounted.set(ctx,s);
    const original=new Map(), replace=(name, fn)=>{original.set(name,ctx.prototype.get(name));ctx.prototype.set(name,fn);};
    replace('seatMark',(seat,size)=>{
      if(seat.id==='build' && !ctx.prototype.get('GROUPS').length) return original.get('seatMark')({...seat,id:'generic'},size);
      return original.get('seatMark')(seat,size);
    });
    replace('treeLayout',()=>{
      if (!isFormal(ctx)) return original.get('treeLayout')();
      const gr=ctx.prototype.get('GR'), layout=layoutSeats(s.data?.seats || [],gr.vert);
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
      el.innerHTML=`<b>${escape(seat.name)}</b><span>${escape(seat.purpose || seat.id)}</span><div class="tk"><i>登记状态</i><em>${escape(labels[seat.status])}</em></div><div class="tk"><i>临时 agent 在跑</i><em>${escape(display(seat.temp_count))}</em></div><small>点一下看详情 · 双击进对话</small>`;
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
        node.classList.remove('idle'); node.setAttribute('aria-label',`${seat.name}，${labels[seat.status]}`);
        const sub=node.querySelector('small'); if(sub)sub.textContent=`${labels[seat.status]} · ${seat.temp_count==null?'临时数量未知':seat.temp_count+' 个临时在跑'}`;
      });
      if(graph)graph.ondblclick=event=>{const id=event.target.closest('.gn2')?.dataset.id;if(id)void openSeat({id},ctx).catch(error=>ctx.ui.toast(error.message));};
    });
    const off=[ctx.on('org:registry-changed',()=>{void refresh(ctx);}),ctx.on('shell:render-thread',({view})=>{if(view==='org')render(ctx);}),
      ctx.on('shell:render-panel',({view,element})=>{if(view==='org')renderPanel(ctx,element);}),
      ctx.on('shell:view',({id})=>{if(id==='org')void refresh(ctx);})];
    await refresh(ctx);
    return ()=>{s.disposed=true;s.request++;off.forEach(fn=>fn());original.forEach((fn,name)=>ctx.prototype.set(name,fn));mounted.delete(ctx);};
  },
  actions:{
    'org-refresh':(_,ctx)=>refresh(ctx),
    'orgmode':({id},ctx)=>{if(!['formal','actual'].includes(id))throw new Error('未知组织模式');ctx.prototype.set('orgMode',id);ctx.prototype.call('renderThread');ctx.prototype.call('renderPanel');render(ctx);},
    'orgview':({id},ctx)=>{if(!['graph','list'].includes(id))throw new Error('未知组织视图');ctx.prototype.set('orgView',id);if(isFormal(ctx))render(ctx);else ctx.prototype.call('renderThread');},
    'oseat':({id},ctx)=>{if(!state(ctx).data?.seats.some(x=>x.id===id))throw new Error('未知岗位 ID');ctx.prototype.set('orgSel',ctx.prototype.get('orgSel')===id&&ctx.root.ownerDocument.defaultView.matchMedia('(min-width:1181px)').matches?null:id);render(ctx);if(ctx.prototype.get('orgSel'))ctx.prototype.call('openPanel');},
    'org-bg':(_,ctx)=>{ctx.prototype.set('orgSel',null);render(ctx);},
    'oseat-go':openSeat,
    'og-collab':(_,ctx)=>{ctx.prototype.set('orgCollab',!ctx.prototype.get('orgCollab'));render(ctx);},
    'og-zoom':({id},ctx)=>{if(id==='fit')return ctx.prototype.call('graphFit');if(!['in','out'].includes(id))throw new Error('未知缩放操作');const gr=ctx.prototype.get('GR');ctx.prototype.call('zoomAt',gr.w/2,gr.h/2,id==='in'?1.25:.8);}
  }
};
