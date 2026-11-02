// U21 owns only flag projections/actions. Core is the decision authority.
const PREFIX = '/api/features/workshop_flags';
const states = new WeakMap();
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const effectText = effect => ({pending:'重派尚未连接或尚未受理', dispatching:'正在核实重派回执', accepted:'重派已受理',
  failed:'重派失败', unknown:'重派结果未知，需查询', cancelled:'重派已取消（历史回执）'}[effect?.status] || '尚无重派回执');
const actionText = action => ({ok:'标为没问题', redo:'决定打回重做', correct:'已追加更正，疑点重新打开'}[action] || '尚未决定');
const unresolved = effect => ['pending','dispatching','unknown'].includes(effect?.status);
function redoDecisions(item) {
  const history = item.history || [];
  return item.current?.action === 'redo' && !history.some(d=>d.decision_ref===item.current.decision_ref)
    ? [...history,item.current] : history;
}

export function flagHTML(item, state) {
  const id = escape(item.incident_id), current = item.current;
  const closed = current && current.action !== 'correct';
  const effect = current?.action === 'redo' ? item.effects?.[current.decision_ref] : null;
  const recovery = redoDecisions(item).filter(d=>d.action==='redo' && unresolved(item.effects?.[d.decision_ref]));
  const expanded = state.expanded.has(item.incident_id);
  const evidence = (item.evidence || []).map(e => `${e.evidence_id} · ${e.outcome} · ${(e.output_refs || []).join(' · ')}`);
  return `<div class="flag" style="overflow-wrap:anywhere" data-u21-incident="${id}"><span class="k">${escape(item.kind)}</span>`+
    `<b>${escape(item.task_id || '未绑定任务')} · ${escape(item.attempt_id || '未绑定尝试')}</b><p>${escape(item.claim)}</p>`+
    (expanded?`<ul>${evidence.map(e=>`<li>${escape(e)}</li>`).join('')}</ul>`:'')+
    `<button class="evbtn" data-act="flag-ev" data-id="${id}" aria-expanded="${expanded}">${expanded?'收起证据':`看证据 · ${evidence.length} 条`}</button>`+
    (current?`<p>${escape(actionText(current.action))} · <code>${escape(current.decision_ref)}</code> · v${escape(current.version)}</p>`:'')+
    (effect?`<p role="status">${escape(effectText(effect))}${effect.related_op_ref?` · ${escape(effect.related_op_ref)}`:''}${effect.new_attempt_id?` · ${escape(effect.new_attempt_id)}`:''}</p>`:'')+
    (state.errors.has(item.incident_id)?`<p class="ro" role="alert">${escape(state.errors.get(item.incident_id))}</p>`:'')+
    (closed?`<div class="after flagdone"><span>决定已记录</span><button data-act="flag-undo" data-id="${id}">撤销</button></div>`:
      `<div class="three two"><button data-act="flag" data-id="${id}" data-v="ok">没问题</button><button class="primary" data-act="flag" data-id="${id}" data-v="redo">打回重做</button></div>`)+
    recovery.map(d=>`<p role="status">原重做决定 <code>${escape(d.decision_ref)}</code> · ${escape(effectText(item.effects[d.decision_ref]))}</p>`+
      `<button data-act="flag-redo-retry" data-id="${id}" data-decision-ref="${escape(d.decision_ref)}">查询或继续重派</button>`).join('')+
    (recovery.length?'<p class="ro">更正保留原重派；新重做需先核实以上决定。</p>':'')+
    (item.history?.length?`<details><summary>决定历史 · ${item.history.length}</summary>${item.history.map(d=>`<p>${escape(actionText(d.action))} · ${escape(d.decision_ref)}${d.supersedes?` → ${escape(d.supersedes)}`:''} · ${escape(d.author_ref)} · ${escape(d.created_at)}${d.reason?` · ${escape(d.reason)}`:''}${d.action==='redo'?` · ${escape(effectText(item.effects?.[d.decision_ref]))}`:''}</p>`).join('')}</details>`:'')+
    `<p class="ro">没问题仅关闭此疑点；撤销追加更正，已发生的执行保持原状。</p></div>`;
}

function paint(ctx) {
  const s = states.get(ctx);
  if (!s || ctx.prototype.get('panelSub') !== 'workers') return;
  const body = ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!body) return;
  // Remove only U21's original flags, never worker controls or other owner views.
  const headings = [...body.querySelectorAll('.d-h')];
  const oldHeading = headings.find(n=>n.textContent.startsWith('督工的疑点'));
  const anchor = headings.find(n=>n.textContent === '全部 worker');
  body.querySelectorAll('[data-u21],.flag,.flagdone').forEach(n=>n.remove());
  oldHeading?.remove();
  [...body.querySelectorAll('p.ro')].filter(n=>n.textContent==='督工没发现问题。').forEach(n=>n.remove());
  const section = body.ownerDocument.createElement('section');
  section.dataset.u21 = 'flags';
  section.innerHTML = `<div class="d-h">督工的疑点 · ${s.items.filter(i=>!i.current||i.current.action==='correct').length}</div>`+
    (s.loadError?`<p class="ro" role="alert">${escape(s.loadError)}</p>`:'')+
    (s.items.map(i=>flagHTML(i,s)).join('') || (!s.loadError?'<p class="ro">督工没发现问题。</p>':''));
  if (anchor?.parentNode === body) body.insertBefore(section, anchor); else body.prepend(section);
}

async function refresh(ctx) {
  const s = states.get(ctx), epoch = ++s.loadEpoch;
  try {
    const result = await ctx.http(PREFIX + '/incidents');
    if (!Array.isArray(result.incidents)) throw new Error('疑点数据格式无效');
    if (s.disposed || epoch !== s.loadEpoch) return;
    s.items = result.incidents;
    s.loadError = null;
    ctx.prototype.set('FLAGS', s.items.map(i=>({id:i.incident_id, st:i.current?.action==='correct'?null:i.current?.action || null,
      kind:i.kind,pkg:i.task_id || '',worker:i.attempt_id || '',claim:i.claim,ev:(i.evidence_refs||[])})));
    ctx.prototype.call('renderList');
  } catch (error) {
    if (!s.disposed && epoch === s.loadEpoch) s.loadError = error.message;
  }
  if (!s.disposed) paint(ctx);
}

function execute(payload, ctx, action) {
  const s = states.get(ctx), id = payload.id ?? payload.dataset?.id;
  if (s.inflight.has(id)) return s.inflight.get(id);
  const item = s.items.find(i=>i.incident_id===id);
  if (!item) return Promise.reject(new Error('疑点尚未加载，请刷新后重试'));
  const promise = Promise.resolve().then(async()=>{
    s.errors.delete(id);
    try {
      if (action === 'resume') {
        const ref = payload.decision_ref ?? payload.dataset?.decisionRef ?? item.current?.decision_ref;
        const decision = redoDecisions(item).find(d=>d.decision_ref===ref && d.action==='redo');
        if (!decision || !unresolved(item.effects?.[ref])) throw new Error('没有可恢复的原重做决定，请刷新后重试');
        await ctx.http(PREFIX + '/redo', {method:'POST',body:{decision_ref:ref}});
      } else {
        const key = `${id}:${item.version}:${action}`;
        if (!s.requests.has(key)) s.requests.set(key, globalThis.crypto.randomUUID());
        const body = {request_key:s.requests.get(key),incident_id:id,expected_version:item.version};
        if (action === 'correct') {
          if (!item.current || item.current.action === 'correct') throw new Error('没有可撤销的当前决定');
          Object.assign(body,{supersedes:item.current.decision_ref,reason:'用户撤销决定'});
        } else Object.assign(body,{action});
        await ctx.http(PREFIX + (action==='correct'?'/corrections':'/decisions'),{method:'POST',body});
        s.requests.delete(key);
      }
      await refresh(ctx);
    } catch(error) {
      s.errors.set(id,error.message);
      if (error.status===409) await refresh(ctx);
      paint(ctx);
      throw error;
    } finally { s.inflight.delete(id); }
  });
  s.inflight.set(id,promise);
  return promise;
}

export default {
  id:'workshop_flags',
  async mount(ctx) {
    const state = {items:[],expanded:new Set(),errors:new Map(),inflight:new Map(),requests:new Map(),loadError:null,loadEpoch:0,disposed:false};
    states.set(ctx,state);
    const off = ctx.on('shell:render-panel',()=>paint(ctx));
    const offView = ctx.on('shell:view',()=>{void refresh(ctx);});
    // Fixture shell keeps the imported local navigation without render events.
    // Observe its clicks without taking ownership of U17's worker actions.
    const afterNavigation = event => {
      const name=event.target.closest?.('[data-act]')?.dataset.act;
      if (['workers','wfilter','pkg','flag-ev'].includes(name)) queueMicrotask(()=>{
        if (!state.disposed) {paint(ctx); if(name==='workers') void refresh(ctx);}
      });
    };
    ctx.root?.addEventListener('click',afterNavigation);
    await refresh(ctx);
    return ()=>{state.disposed=true;off();offView();ctx.root?.removeEventListener('click',afterNavigation);states.delete(ctx);};
  },
  actions:{
    flag:(p,ctx)=>{
      const action=p.value ?? p.dataset?.v;
      if (!['redo','ok'].includes(action)) throw new Error('无效决定');
      return execute(p,ctx,action);
    },
    'flag-undo':(p,ctx)=>execute(p,ctx,'correct'),
    'flag-redo-retry':(p,ctx)=>execute(p,ctx,'resume'),
    'flag-ev':(p,ctx)=>{
      const s=states.get(ctx),id=p.id ?? p.dataset?.id;
      s.expanded.has(id)?s.expanded.delete(id):s.expanded.add(id);paint(ctx);
    },
  },
};
