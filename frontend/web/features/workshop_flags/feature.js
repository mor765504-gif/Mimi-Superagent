import {language,updateCopy} from '../../shared/i18n.js';
// U21 owns only flag projections/actions. Core is the decision authority.
const PREFIX = '/api/features/workshop_flags';
const states = new WeakMap();
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const text=(doc,zh,en)=>language(doc)==='en'?en:zh;
const effectText = (effect,doc) => {const p={pending:['重派尚未连接或尚未受理','Redispatch not connected or accepted'],dispatching:['正在核实重派回执','Checking redispatch receipt'],accepted:['重派已受理','Redispatch accepted'],failed:['重派失败','Redispatch failed'],unknown:['重派结果未知，需查询','Redispatch outcome unknown; check status'],cancelled:['重派已取消（历史回执）','Redispatch cancelled (historical receipt)']}[effect?.status] || ['尚无重派回执','No redispatch receipt'];return text(doc,...p)};
const actionText=(action,doc)=>text(doc,...({ok:['标为没问题','Marked OK'],redo:['决定打回重做','Redo requested'],correct:['已追加更正，疑点重新打开','Correction recorded; concern reopened']}[action]||['尚未决定','Not decided']));
const LOCAL_ERROR=Symbol();
const known=(ctx,zh,en)=>Object.assign(new Error(text(ctx.root?.ownerDocument,zh,en)),{[LOCAL_ERROR]:[zh,en]});
const errorText=(value,doc)=>value?.[LOCAL_ERROR]?text(doc,...value[LOCAL_ERROR]):text(doc,'错误详情（原文）：','Error detail (original): ')+(value?.message||value||'');
const unresolved = effect => ['pending','dispatching','unknown'].includes(effect?.status);
function redoDecisions(item) {
  const history = item.history || [];
  return item.current?.action === 'redo' && !history.some(d=>d.decision_ref===item.current.decision_ref)
    ? [...history,item.current] : history;
}

export function flagHTML(item, state, doc) {
  const t=(zh,en)=>text(doc,zh,en);
  const id = escape(item.incident_id), current = item.current;
  const closed = current && current.action !== 'correct';
  const effect = current?.action === 'redo' ? item.effects?.[current.decision_ref] : null;
  const recovery = redoDecisions(item).filter(d=>d.action==='redo' && unresolved(item.effects?.[d.decision_ref]));
  const expanded = state.expanded.has(item.incident_id);
  const evidence = (item.evidence || []).length ? item.evidence.map(e => `${e.evidence_id} · ${e.outcome} · ${(e.output_refs || []).join(' · ')}`) : (item.evidence_refs || []).filter(Boolean);
  const kinds={result_unverified:['结果未验证','Result unverified'],result_invalid:['结果无效','Result invalid'],execution_error:['执行错误','Execution error'],input_missed:['输入未送达','Input missed'],suspected_defensive_construction:['疑似防御性施工','Suspected defensive construction'],defensive_construction:['疑似防御性施工','Suspected defensive construction'],suspected_fake_acceptance:['疑似假验收','Suspected fake acceptance'],fake_acceptance:['疑似假验收','Suspected fake acceptance'],supervisor_flag:['督工疑点','Supervisor concern']};
  const claims={'Native result remains unverified':['原生结果尚未验证','Native result remains unverified'],'Native result is invalid':['原生结果无效','Native result is invalid']};
  const kind=kinds[item.kind]?t(...kinds[item.kind]):item.kind, claim=claims[item.claim]?t(...claims[item.claim]):item.claim;
  return `<div class="flag" style="overflow-wrap:anywhere" data-u21-incident="${id}"><span class="k">${escape(kind)}</span>`+
    `<b>${escape(item.task_id || t('未绑定任务','No task bound'))} · ${escape(item.attempt_id || t('未绑定尝试','No attempt bound'))}</b><p>${escape(claim)}</p>`+
    (expanded?`<ul>${evidence.map(e=>`<li>${escape(e)}</li>`).join('')}</ul>`:'')+
    `<button class="evbtn" data-act="flag-ev" data-id="${id}" aria-expanded="${expanded}">${expanded?t('收起证据','Hide evidence'):t(`看证据 · ${evidence.length} 条`,`View evidence · ${evidence.length}`)}</button>`+
    (current?`<p>${escape(actionText(current.action,doc))} · <code>${escape(current.decision_ref)}</code> · v${escape(current.version)}</p>`:'')+
    (effect?`<p role="status">${escape(effectText(effect,doc))}${effect.related_op_ref?` · ${escape(effect.related_op_ref)}`:''}${effect.new_attempt_id?` · ${escape(effect.new_attempt_id)}`:''}</p>`:'')+
    (state.errors.has(item.incident_id)?`<p class="ro" role="alert">${escape(errorText(state.errors.get(item.incident_id),doc))}</p>`:'')+
    (closed?`<div class="after flagdone"><span>${t('决定已记录','Decision recorded')}</span><button data-act="flag-undo" data-id="${id}">${t('撤销','Undo')}</button></div>`:
      `<div class="three two"><button data-act="flag" data-id="${id}" data-v="ok">${t('没问题','OK')}</button><button class="primary" data-act="flag" data-id="${id}" data-v="redo">${t('打回重做','Request redo')}</button></div>`)+
    recovery.map(d=>`<p role="status">${t('原重做决定','Original redo decision')} <code>${escape(d.decision_ref)}</code> · ${escape(effectText(item.effects[d.decision_ref],doc))}</p>`+
      `<button data-act="flag-redo-retry" data-id="${id}" data-decision-ref="${escape(d.decision_ref)}">${t('查询或继续重派','Check or continue redispatch')}</button>`).join('')+
    (recovery.length?`<p class="ro">${t('更正保留原重派；新重做需先核实以上决定。','Correction preserves the original redispatch; check it before a new redo.')}</p>`:'')+
    (item.history?.length?`<details><summary>${t('决定历史','Decision history')} · ${item.history.length}</summary>${item.history.map(d=>`<p>${escape(actionText(d.action,doc))} · ${escape(d.decision_ref)}${d.supersedes?` → ${escape(d.supersedes)}`:''} · ${escape(d.author_ref)} · ${escape(d.created_at)}${d.reason?` · ${escape(d.reason)}`:''}${d.action==='redo'?` · ${escape(effectText(item.effects?.[d.decision_ref],doc))}`:''}</p>`).join('')}</details>`:'')+
    `<p class="ro">${t('没问题仅关闭此疑点；撤销追加更正，已发生的执行保持原状。','OK closes only this concern; undo adds a correction and leaves prior execution intact.')}</p></div>`;
}

function paint(ctx, localeOnly=false) {
  const s = states.get(ctx);
  if (!s || ctx.prototype.get('panelSub') !== 'workers') return;
  const body = ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!body) return;
  const doc=body.ownerDocument,t=(zh,en)=>text(doc,zh,en);
  const logHtml=s.decisionLog?.length?`<details data-u21-decision-log><summary>${t('总控决策记录','Coordinator decision log')} · ${s.decisionLog.length}</summary><ul>${s.decisionLog.map(d=>`<li>${escape(actionText(d.action,doc))} · ${escape(d.task_id || d.incident_id)} · <code>${escape(d.decision_ref)}</code> · v${escape(d.version)}${d.reason?` · ${escape(d.reason)}`:''}</li>`).join('')}</ul></details>`:'';
  const html=`<div class="d-h">${t('督工的疑点','Supervisor concerns')} · ${s.items.filter(i=>!i.current||i.current.action==='correct').length}</div>`+(s.loadError?`<p class="ro" role="alert">${escape(errorText(s.loadError,doc))}</p>`:'')+(s.items.map(i=>flagHTML(i,s,doc)).join('') || (!s.loadError?`<p class="ro">${t('督工没发现问题。','No concerns found.')}</p>`:''))+logHtml;
  if(localeOnly){const existing=body.querySelector('[data-u21="flags"]');if(existing)updateCopy(existing,html);return;}
  // Remove only U21's original flags, never worker controls or other owner views.
  const headings = [...body.querySelectorAll('.d-h')];
  const oldHeading = headings.find(n=>n.textContent.startsWith('督工的疑点')||n.textContent.startsWith('Supervisor concerns'));
  const anchor = headings.find(n=>n.textContent === '全部 worker' || n.textContent === 'All workers');
  body.querySelectorAll('[data-u21],.flag,.flagdone').forEach(n=>n.remove());
  oldHeading?.remove();
  [...body.querySelectorAll('p.ro')].filter(n=>n.textContent==='督工没发现问题。'||n.textContent==='No concerns found.').forEach(n=>n.remove());
  const section = body.ownerDocument.createElement('section');
  section.dataset.u21 = 'flags';
  section.innerHTML = html;
  if (anchor?.parentNode === body) body.insertBefore(section, anchor); else body.prepend(section);
}

async function refresh(ctx) {
  const s = states.get(ctx), epoch = ++s.loadEpoch;
  try {
    const result = await ctx.http(PREFIX + '/incidents');
    if (!Array.isArray(result.incidents)) throw known(ctx,'疑点数据格式无效','Invalid concern data');
    if (s.disposed || epoch !== s.loadEpoch) return;
    s.items = result.incidents;
    s.decisionLog = Array.isArray(result.decision_log) ? result.decision_log : [];
    s.loadError = null;
    ctx.prototype.set('FLAGS', s.items.map(i=>({id:i.incident_id, st:i.current?.action==='correct'?null:i.current?.action || null,
      kind:i.kind,pkg:i.task_id || '',worker:i.attempt_id || '',claim:i.claim,ev:(i.evidence_refs||[])})));
    ctx.prototype.call('renderList');
  } catch (error) {
    if (!s.disposed && epoch === s.loadEpoch) s.loadError = error;
  }
  if (!s.disposed) paint(ctx);
}

function execute(payload, ctx, action) {
  const s = states.get(ctx), id = payload.id ?? payload.dataset?.id;
  if (s.inflight.has(id)) return s.inflight.get(id);
  const item = s.items.find(i=>i.incident_id===id);
  if (!item) return Promise.reject(known(ctx,'疑点尚未加载，请刷新后重试','Concern not loaded; refresh and retry'));
  const promise = Promise.resolve().then(async()=>{
    s.errors.delete(id);
    try {
      if (action === 'resume') {
        const ref = payload.decision_ref ?? payload.dataset?.decisionRef ?? item.current?.decision_ref;
        const decision = redoDecisions(item).find(d=>d.decision_ref===ref && d.action==='redo');
        if (!decision || !unresolved(item.effects?.[ref])) throw known(ctx,'没有可恢复的原重做决定，请刷新后重试','No original redo decision to recover; refresh and retry');
        const effect=item.effects[ref];
        if(['unknown','dispatching'].includes(effect.status)){
          const requestKey=effect.request?.request_key || effect.request_key;
          if(!requestKey)throw known(ctx,'原请求标识不可用，请等待宿主核验','Original request identifier unavailable; await host verification');
          const query=new URLSearchParams({operation:'redo',task_id:decision.task_id,request_key:requestKey});
          const observed=await ctx.http(`/api/features/workshop_redo/request-status?${query}`);
          if(!['started','pending'].includes(observed.status))throw known(ctx,'原重派结果未知，请继续查询','Original redo outcome unknown; continue checking');
        }
        await ctx.http(PREFIX + '/redo', {method:'POST',body:{decision_ref:ref}});
      } else {
        const key = [...s.uncertain].find(k=>k.startsWith(id+':') && k.endsWith(':'+action)) || `${id}:${item.version}:${action}`;
        if (!s.requests.has(key)) {s.requests.set(key, globalThis.crypto.randomUUID());s.save();}
        if(s.uncertain.has(key)){
          const observed=await ctx.http(PREFIX+'/decisions?incident_id='+encodeURIComponent(id));
          const found=(observed.history||[]).find(d=>d.request_key===s.requests.get(key));
          if(!found)throw known(ctx,'原决定结果未知，请继续查询','Original decision outcome unknown; continue checking');
          s.requests.delete(key);s.uncertain.delete(key);s.save();await refresh(ctx);return observed;
        }
        const body = {request_key:s.requests.get(key),incident_id:id,expected_version:item.version};
        if (action === 'correct') {
          if (!item.current || item.current.action === 'correct') throw known(ctx,'没有可撤销的当前决定','No current decision to undo');
          Object.assign(body,{supersedes:item.current.decision_ref,reason:'用户撤销决定'});
        } else Object.assign(body,{action});
        try {await ctx.http(PREFIX + (action==='correct'?'/corrections':'/decisions'),{method:'POST',body});}
        catch(error){if(!error.status || error.status>=500)s.uncertain.add(key);else if(['VERSION_CONFLICT','IDEMPOTENCY_CONFLICT'].includes(error.code)){s.requests.delete(key);s.uncertain.delete(key);}s.save();throw error;}
        s.requests.delete(key);s.uncertain.delete(key);s.save();
      }
      await refresh(ctx);
    } catch(error) {
      s.errors.set(id,error);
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
    const storage=ctx.auth?.principal && ctx.auth?.profile ? globalThis.sessionStorage : null;
    const storageKey=`ui26.u21.${ctx.auth?.principal}.${ctx.auth?.profile}`;
    let persisted={};try{persisted=JSON.parse(storage?.getItem(storageKey)||'{}');}catch{}
    const state = {items:[],decisionLog:[],expanded:new Set(),errors:new Map(),inflight:new Map(),requests:new Map(Array.isArray(persisted.requests)?persisted.requests:[]),uncertain:new Set(Array.isArray(persisted.uncertain)?persisted.uncertain:[]),loadError:null,loadEpoch:0,disposed:false};
    state.save=()=>{try{storage?.setItem(storageKey,JSON.stringify({requests:[...state.requests],uncertain:[...state.uncertain]}));}catch{}};
    states.set(ctx,state);
    const doc=ctx.root?.ownerDocument;const onLanguage=()=>queueMicrotask(()=>{if(!state.disposed)paint(ctx);});doc?.addEventListener?.('mimi:language',onLanguage);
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
    return ()=>{state.disposed=true;doc?.removeEventListener?.('mimi:language',onLanguage);off();offView();ctx.root?.removeEventListener('click',afterNavigation);states.delete(ctx);};
  },
  actions:{
    flag:(p,ctx)=>{
      const action=p.value ?? p.dataset?.v;
      if (!['redo','ok'].includes(action)) throw known(ctx,'无效决定','Invalid decision');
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
