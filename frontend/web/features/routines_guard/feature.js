import {language} from '../../shared/i18n.js';
import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import {projectQuota, quotaHTML} from '../../shared/workshop/quota.js';
const say=(zh,en)=>language()==='en'?en:zh;
const states = new WeakMap();
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const base = '/api/features/routines_guard/';
const requestKey = () => globalThis.crypto.randomUUID();
const identity = r => ({provider:r.provider, job_id:r.job_id});
const current = r => r.current ?? r;
const displayTime = (stamp, zone) => stamp ? new Intl.DateTimeFormat('zh-CN', {timeZone:zone||'UTC',dateStyle:'short',timeStyle:'short'}).format(new Date(stamp)) + ` (${zone||'UTC'})` : '未查看';
const messageId = r => `routine-guard:${encodeURIComponent(r.provider)}:${encodeURIComponent(r.job_id)}`;
function itemFor(payload, ctx) {
  const s = states.get(ctx);
  const id = payload.id ?? payload.args?.[0];
  const item = s.items.find(r => r.id === id || messageId(r) === id);
  if (!item) throw new Error(say('例程来源未绑定，请刷新后再试','Routine source is not bound; refresh and try again'));
  return item;
}
async function post(ctx, op, body) { return ctx.http(base + op, {method:'POST', body}); }
function guardText(r) {
  const g = r.guard;
  if (!g) return null;
  return g.mode === 'pause' ? `已暂停「${r.name}」${r.enabled ? '；来源当前已恢复' : ''}` :
    g.mode === 'snooze' ? `30 天内不再问，到 ${displayTime(g.suppress_until,r.timezone)}` : `继续跑，到第 ${g.remind_at_count} 次再问`;
}
function guardTextEnglish(r) {
  const g=r.guard;if(!g)return '';
  return g.mode==='pause' ? `Paused “${r.name}”${r.enabled?'; source has since resumed':''}` :
    g.mode==='snooze' ? `Snoozed until ${g.suppress_until?displayTime(g.suppress_until,r.timezone):'not provided'}` : `Continue; ask again at run ${g.remind_at_count}`;
}
const isUnboundMonitorError = err => {
  const msg = String(err?.message || err || '');
  return /No monitor projection is bound/i.test(msg) || err?.code === 'ROUTINE_FORBIDDEN' || err?.status === 403 || err?.status === 404 || err?.status === 503;
};
const formatRoutineError = err => isUnboundMonitorError(err)
  ? say('暂未配置例行任务监控。', 'Routine monitoring is not configured yet.')
  : String(err?.message || err || '');

function render(ctx) {
  const s = states.get(ctx);
  ctx.prototype.set('ROUTINES', s.items.map(r => ({...r, on:r.enabled,
    when_en:[r.provider, typeof r.schedule === 'object' ? JSON.stringify(r.schedule) : r.schedule,r.run_count==null?`Observed ${r.observed_run_count} runs (lower bound)`:`${r.run_count} runs`,`Last run ${r.last_run_at?displayTime(r.last_run_at,r.timezone):'unknown'}`,`Last viewed ${r.last_viewed_at?displayTime(r.last_viewed_at,r.timezone):'not viewed'}`].filter(Boolean).join(' · '),
    when:[r.provider, typeof r.schedule === 'object' ? JSON.stringify(r.schedule) : r.schedule,
      r.run_count == null ? `已观测 ${r.observed_run_count} 次（下界）` : `运行 ${r.run_count} 次`,
      `最近运行 ${r.last_run_at ? displayTime(r.last_run_at,r.timezone) : '未知'}`, `最后查看 ${displayTime(r.last_viewed_at,r.timezone)}`].filter(Boolean).join(' · ')})));
  // Only replace this owner's reminder messages; shared conversations remain intact.
  const threads = ctx.prototype.get('THREADS');
  for (const messages of Object.values(threads)) {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].routine_guard_owned) messages.splice(i, 1);
      // The source prototype's fixed sample reminder has no source identity.
      else if (messages[i].guard && !messages[i].provider) messages.splice(i, 1);
    }
  }
  for (const r of s.items) {
    if (!r.should_prompt && !r.guard) continue;
    const tid = r.session_id;
    if (!tid || !Array.isArray(threads[tid])) continue; // no group->session guessing
    threads[tid].push({id:messageId(r), guard:1, routine_guard_owned:true,
      provider:r.provider, job_id:r.job_id, state:r.should_prompt ? null : guardText(r),
      title:`「${r.name}」跑了 ${r.run_count ?? '未知'} 次，最后查看：${displayTime(r.last_viewed_at,r.timezone)}`});
  }
  ctx.ui.refresh();
  ctx.emit('routines_guard:projection', {items:s.items, evidence:ctx.fixture ? 'fixture' : 'unverified_source'});
}
async function reload(ctx) {
  const data = await ctx.http(base + 'items');
  if (!Array.isArray(data.items)) throw new Error(say('例程来源返回了无效数据','Routine source returned invalid data'));
  const s = states.get(ctx);
  s.items = data.items;
  s.error = null;
  render(ctx);
  return data;
}
async function mutate(ctx, op, r, more) {
  // No optimistic toggles. Receipt and provider readback must both succeed.
  const response = await post(ctx, op, {...identity(r), expected_version:r.version,
    configuration_revision:r.configuration_revision, request_key:requestKey(), ...more});
  await reload(ctx);
  return current(response);
}
export default {
  id:'routines_guard',
  async mount(ctx) {
    const stopCopy=mountCopy(ctx);
    const original = Object.fromEntries(['routinesHTML','runsHTML','poolsHTML'].map(k => [k,ctx.prototype.get(k)]));
    const s = {items:[], quotas:[], execution:null, usage:null, error:null, original};
    states.set(ctx,s);
    ctx.prototype.set('routinesHTML', list => {
      const html = list.map(r=>`<div class="routine"><span class="t"><b>${esc(r.name)}</b><span>${esc(r.owner)} · ${ui(r.when,r.when_en||r.when)}</span></span><button class="switch" role="switch" data-act="routine" data-id="${esc(r.id)}" aria-checked="${r.on}" aria-label="${esc(r.name)}"></button></div>`).join('');
      return html + (s.error ? `<p class="ro">${esc(s.error)}</p>` : '') +
        list.filter(r=>r.guard && !r.should_prompt).map(r=>`<div class="after"><span>${ui(guardText(r),guardTextEnglish(r))}</span><button data-act="guard-undo" data-id="${esc(r.id)}">${ui('撤销','Undo')}</button></div>`).join('') +
        list.filter(r=>r.should_prompt).map(r=>`<div class="guard"><span class="k">${ui('花费守卫','Usage guard')}</span><b>${esc(r.name)}</b><p>${ui(`还要继续吗？不理的话，${r.prompt?.deadline ? displayTime(r.prompt.deadline,r.timezone) : '待来源确认'} 会自动暂停。`,`Continue? If no action is taken, it will pause at ${r.prompt?.deadline ? displayTime(r.prompt.deadline,r.timezone) : 'a time to be confirmed by the source'}.`)}</p><div class="three">${[['pause','暂停'],['snooze','静音 30 天'],['keep','继续跑']].map(([v,label])=>`<button data-act="guard" data-id="${esc(r.id)}" data-v="${v}"${v==='keep'?' class="primary"':''}>${ui(label,({pause:'Pause',snooze:'Snooze 30 days',keep:'Continue'})[v])}</button>`).join('')}</div></div>`).join('');
    });
    ctx.prototype.set('runsHTML', owners => {
      const selected = s.items.filter(r => owners.includes(r.owner));
      const runs = selected.flatMap(r=>r.runs.map(run=>({owner:r.owner, ok:run.status==='succeeded', title:r.name,
        sub:`${r.provider} · ${run.run_id} · ${run.status}`, t:displayTime(run.terminal_at,r.timezone), art:[], routine_guard_owned:true, source:r, run})));
      // Original renderer reads RUNS/SPARK; scope the compatibility state for the call.
      const priorRuns = ctx.prototype.get('RUNS'), priorSpark = ctx.prototype.get('SPARK');
      const savedRuns = [...priorRuns], savedSpark = {...priorSpark};
      try {
        const retained = savedRuns.filter(run=>!run.routine_guard_owned && !selected.some(r=>run.provider===r.provider && run.job_id===r.job_id));
        const spark={...savedSpark};for(const r of selected)delete spark[r.owner];
        ctx.prototype.set('RUNS', [...retained,...runs]); ctx.prototype.set('SPARK', spark);
        return original.runsHTML(owners).replace('aria-label="最近 12 次运行"','aria-label="最近 12 次运行" data-workshop-aria-zh="最近 12 次运行" data-workshop-aria-en="Last 12 runs"').replace('<p class="ro">还没有运行记录。</p>',`<p class="ro">${ui('还没有运行记录。','No run history yet.')}</p>`) + runs.filter(r=>r.run.result_ref).map(r=>`<button class="artchip" data-act="routine-result" data-id="${esc(r.source.id)}" data-run-id="${esc(r.run.run_id)}">${ui(`查看 ${r.title} · ${r.run.run_id}`,`View ${r.title} · ${r.run.run_id}`)}</button>`).join('');
      } finally { ctx.prototype.set('RUNS', savedRuns); ctx.prototype.set('SPARK', savedSpark); }
    });
    ctx.prototype.set('poolsHTML', () => quotaHTML(s.quotas, {execution:s.execution,usage:s.usage}));
    const isPanelInScope = () => {
      const sub = ctx.prototype.get?.('panelSub');
      if (sub) return sub.startsWith('art:') || sub === 'pools';
      const view = ctx.prototype.get?.('view');
      if (!view || view === 'mimi' || view === 'a2' || view === 'org' || String(view).startsWith('s')) return false;
      return true;
    };
    const safeUiRefresh = () => {
      const sub = ctx.prototype.get?.('panelSub');
      if (sub === 'settings' || sub === 'memory') return;
      const active = ctx.root?.ownerDocument?.activeElement;
      const panelEl = ctx.slots?.panel || ctx.root?.querySelector?.('#panel');
      if (active && panelEl?.contains?.(active) && active.matches?.('input, textarea, select')) return;
      ctx.ui.refresh();
    };
    const renderPanel = ({element,panelSub}) => {
      if (ctx.fixture || !element) return;
      element.querySelector('[data-feature="routines_guard"]')?.remove();
      if (panelSub && !panelSub.startsWith('art:')) return;
      if (!panelSub) {
        const view = ctx.prototype.get?.('view');
        if (!view || view === 'mimi' || view === 'a2' || view === 'org' || String(view).startsWith('s')) return;
      }
      const node = element.ownerDocument.createElement('section');
      node.dataset.feature='routines_guard';
      if (panelSub?.startsWith('art:')) {
        const text = ctx.prototype.get('ARTS')[panelSub.slice(4)];
        if (text != null) node.innerHTML=`<div class="code">${esc(text)}</div>`;
      } else {
        const list=ctx.prototype.get('ROUTINES');
        node.innerHTML = `<div class="d-h">${ui('例行任务','Routines')}</div>${ctx.prototype.call('routinesHTML',list)}<div class="d-h">${ui('运行历史','Run history')}</div>${ctx.prototype.call('runsHTML', [...new Set(list.map(r=>r.owner))])}<div class="d-h">${ui('号池额度','Quota')}</div>${ctx.prototype.call('poolsHTML')}`;
      }
      element.append(node);
    };
    const doc=ctx.root?.ownerDocument;
    const paintReminders=()=>{if(!doc)return;const en=language(doc)==='en';for(const r of s.items){const node=doc.getElementById(messageId(r));if(!node)continue;const label=node.querySelector(':scope > b');const zh=`「${r.name}」跑了 ${r.run_count ?? '未知'} 次，最后查看：${displayTime(r.last_viewed_at,r.timezone)}`;const english=`“${r.name}” ran ${r.run_count ?? 'unknown'} times; last viewed: ${r.last_viewed_at?displayTime(r.last_viewed_at,r.timezone):'not viewed'}`;if(label&&label.textContent!==(en?english:zh))label.textContent=en?english:zh;const status=node.querySelector('.after > span');if(status&&r.guard){const v=en?guardTextEnglish(r):guardText(r);if(status.textContent!==v)status.textContent=v;}const buttons={pause:['暂停','Pause'],snooze:['静音 30 天','Snooze 30 days'],keep:['继续跑','Continue']};for(const b of node.querySelectorAll('[data-act=guard]')){const pair=buttons[b.dataset.v];if(pair&&b.textContent!==pair[en?1:0])b.textContent=pair[en?1:0];}const p=node.querySelector(':scope > p');if(p){const v=en?'Continue? If no action is taken, it will pause automatically tomorrow.':'还要继续吗？不理的话，明天这个时候会自动暂停。';if(p.textContent!==v)p.textContent=v;}const k=node.querySelector(':scope > .k');if(k){const v=en?'Usage guard':'花费守卫';if(k.textContent!==v)k.textContent=v;}const undo=node.querySelector('[data-act=guard-undo]');if(undo){const v=en?'Undo':'撤销';if(undo.textContent!==v)undo.textContent=v;}}};
    doc?.addEventListener('mimi:language',paintReminders);
    const reminderObserver=doc?.defaultView?.MutationObserver&&new doc.defaultView.MutationObserver(paintReminders);
    const thread=doc?.getElementById('thread');if(thread)reminderObserver?.observe(thread,{childList:true,subtree:true});
    const offPanel=ctx.on('shell:render-panel',renderPanel);
    // Clear the owner's fixture rows before requesting real authority.
    render(ctx);
    const outcomes = await Promise.allSettled([
      reload(ctx),
      ctx.http(base+'quota').then(status=>{s.quotas=projectQuota(status);s.execution=status?.sources?.execution;}),
      ctx.http(base+'usage').then(usage=>{s.usage=usage;})
    ]);
    for (const outcome of outcomes) if (outcome.status==='rejected') {
      const err = outcome.reason;
      s.error = formatRoutineError(err);
      if (!isUnboundMonitorError(err)) ctx.ui.toast(s.error);
    }
    ctx.ui.refresh();
    const timer = globalThis.setInterval(() => {
      if (doc?.visibilityState === 'hidden') return;
      const prevErr = s.error;
      void reload(ctx).catch(error => {
        s.error = formatRoutineError(error);
        if (!isUnboundMonitorError(error)) ctx.ui.toast(s.error);
        if (s.error !== prevErr && isPanelInScope()) safeUiRefresh();
      });
      void ctx.http(base+'quota').then(status=>{
        const nextQuotas = projectQuota(status);
        const changed = JSON.stringify(nextQuotas) !== JSON.stringify(s.quotas);
        s.quotas = nextQuotas;
        s.execution = status?.sources?.execution;
        if (changed && isPanelInScope()) safeUiRefresh();
      })
        .catch(error=>{
          const hadQuotas = s.quotas.length > 0;
          s.quotas=s.quotas.map(q=>({...q,freshness:'stale',available_pct:null}));
          if (!isUnboundMonitorError(error)) ctx.ui.toast(formatRoutineError(error));
          if (hadQuotas && isPanelInScope()) safeUiRefresh();
        });
    }, 60000);
    const off=ctx.on('routines_guard:refresh', ()=>{void reload(ctx).catch(error=>{s.error=formatRoutineError(error);if(!isUnboundMonitorError(error))ctx.ui.toast(s.error);if(isPanelInScope())safeUiRefresh();});});
    return () => {doc?.removeEventListener('mimi:language',paintReminders);reminderObserver?.disconnect();stopCopy();globalThis.clearInterval(timer);off();offPanel();for(const [k,v] of Object.entries(original))ctx.prototype.set(k,v);states.delete(ctx);};
  },
  actions:{
    routine:async(payload,ctx)=>{if(!payload.id && !payload.args?.[0]) {ctx.prototype.set('panelSub',null);ctx.ui.refresh();ctx.prototype.call('openPanel');return;}const r=itemFor(payload,ctx);return mutate(ctx,'set_enabled',r,{enabled:!r.enabled});},
    guard:async(payload,ctx)=>{const r=itemFor(payload,ctx);return mutate(ctx,'set_guard',r,{mode:payload.dataset?.v??payload.value});},
    'guard-undo':async(payload,ctx)=>{const r=itemFor(payload,ctx);if(!r.guard)throw new Error(say('当前没有可撤销的决定','There is no decision to undo'));return mutate(ctx,'undo_guard',r,{decision_ref:r.guard.decision_ref});},
    'routine-result':async(payload,ctx)=>{
      const r=itemFor(payload,ctx);
      const response=await post(ctx,'result',{...identity(r),run_id:payload.dataset?.runId??payload.run_id});
      // Original artifact detail panel renders escaped text; never interpolate result markup.
      const arts=ctx.prototype.get('ARTS');const key=`routine:${r.id}:${payload.dataset?.runId??payload.run_id}`;
      arts[key]=response.result.text;
      const prior=ctx.prototype.get('panelSub');
      ctx.prototype.set('panelPrev',prior?.startsWith('art:')?null:prior);
      ctx.prototype.set('panelSub','art:'+key);
      ctx.prototype.call('renderPanel');
      ctx.prototype.call('openPanel');
      await post(ctx,'mark_result_viewed',{...identity(r),run_id:payload.dataset?.runId??payload.run_id,view_token:response.view_token});
      await reload(ctx);
      return response;
    }
  }
};
