import {language} from '../../shared/i18n.js';
import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import { projectWorkers, workerDetail, escapeHTML as e } from '../../shared/workshop/workers.js';
import { overviewHTML } from '../../shared/workshop/monitor.js';

const say=(zh,en)=>language()==='en'?en:zh;
const bindingReason=code=>({WORKSHOP_WORKSPACE_UNCONFIGURED:ui('请先配置已有 Git 工作区','Configure an existing Git workspace'),WORKSHOP_GIT_UNAVAILABLE:ui('Git 不可用','Git is unavailable'),WORKSHOP_UNCONFIGURED:ui('工坊尚未配置','Workshop is not configured')})[code] || code;
const BASE = '/api/features/workshop_hold_stop';
const instances = new WeakMap();
const syncChannels = new WeakMap();
const opsOpenStates = new WeakMap();
const key = target => target.attempt_id || `task:${target.task_id}`;
const requestKey = () => globalThis.crypto?.randomUUID?.() || `u17-${Date.now()}-${Math.random().toString(16).slice(2)}`;
const isUnifiedConsole = (ctx, view, sub) => !sub && (view === 'c0' || (view === 'mimi' && !ctx.prototype.get('mimiOpen')));
const broadcastWorkshopChanged = (ctx, detail = {}) => {
  try { ctx.emit?.('workshop:changed', { ...detail, source: 'workshop_hold_stop', local: true }); } catch {}
  try {
    const chan = syncChannels.get(ctx);
    chan?.postMessage?.({ type: 'workshop_changed', ...detail, at: Date.now() });
  } catch {}
  try {
    const host = ctx.root?.ownerDocument?.defaultView?.__mimiHost || globalThis.__mimiHost;
    host?.notifyWorkshopChanged?.(detail);
  } catch {}
};

export function createController(ctx, {repoId, render = () => {}} = {}) {
  let snapshot = null, workers = [], events = [], error = null, disposed = false, refreshSeq = 0;
  const pending = new Map(), holdDrafts=new Map();
  const storageKey=`ui26.u17.${ctx.auth?.principal ?? ''}.${ctx.auth?.profile ?? ''}`;
  const storage=ctx.auth?.principal && ctx.auth?.profile ? globalThis.sessionStorage : null;
  let intents={};try{intents=JSON.parse(storage?.getItem(storageKey)||'{}');}catch{}
  const save=()=>{try{storage?.setItem(storageKey,JSON.stringify(intents));}catch{}};
  const state = () => ({snapshot, workers, events, error, pending, repoId, holdDrafts});
  function draw() { if (!disposed) render(state()); }
  async function refresh(id = repoId) {
    if (!id) { error = '需要选择实际 repo_id'; draw(); return; }
    repoId = id;
    const seq = ++refreshSeq;
    try {
      const value = await ctx.http(`${BASE}/snapshot?repo_id=${encodeURIComponent(id)}`);
      if (disposed || seq !== refreshSeq) return;
      snapshot = value; workers = projectWorkers(value); error = null;
      ctx.prototype.set('WORKERS', workers);
      ctx.emit('workshop:snapshot', value); draw();
      const log = await ctx.http(`${BASE}/events?repo_id=${encodeURIComponent(id)}&after_seq=0&limit=500`);
      if (disposed || seq !== refreshSeq) return;
      events = log.events;
      ctx.emit('workshop:events', { repo_id: id, events, snapshot });
      draw();
    } catch (failure) {
      if (disposed || seq !== refreshSeq) return;
      error = failure.message; draw(); throw failure;
    }
  }
  function target(payload, requireAttempt) {
    if (!snapshot) throw new Error(error || say('先读取实际工坊状态','Load the workshop state first'));
    const id = payload.attempt_id || payload.id;
    const worker = workers.find(w => w.attempt_id === id);
    const taskId = payload.task_id || payload.dataset?.taskId || worker?.task_id || payload.id;
    const task = snapshot.tasks.find(t => t.spec.task_id === taskId);
    if (!task || (requireAttempt && !worker)) throw new Error(say('没有匹配的实际 task/attempt','No matching task or attempt'));
    return Object.freeze({repo_id: snapshot.repo_id, task_id: task.spec.task_id,
      ...(requireAttempt ? {attempt_id: worker.attempt_id} : {}), expected_revision: snapshot.revision,
      request_key: requestKey()});
  }
  async function operate(operation, payload = {}) {
    // Capture immutable IDs/revision before any await; navigation cannot retarget.
    let captured = target(payload, ['stop', 'inspect', 'release'].includes(operation));
    const id = key(captured);
    if (['preparing','sending', 'refreshing'].includes(pending.get(id)?.phase)) throw new Error(say('此对象请求仍在处理中','A request for this item is still pending'));
    pending.set(id,{phase:'preparing',operation});draw();
    const slot=operation+':'+id;
    const retained=intents[slot];let body=retained?.body || retained;
    if(body && !retained?.knownPending){
      try{
        const query=new URLSearchParams({operation,task_id:body.task_id,request_key:body.request_key});
        const status=await ctx.http(`${BASE}/request-status?${query}`);
        if(status.status==='acknowledged'){
          delete intents[slot];save();await refresh(body.repo_id);
          const result={...status,state:operation==='stop'?'STOP_REQUESTED':'REQUEST_RECORDED',confirmed:false};
          pending.set(id,{phase:'received',operation,state:result.state,result});draw();return result;
        }
        throw Object.assign(new Error(say('原请求结果尚未确认，请继续查询','Original request outcome is unknown; continue checking')),{code:'NATIVE_OUTCOME_UNKNOWN'});
      }catch(failure){pending.set(id,{phase:'error',operation,error:failure.message});draw();throw failure;}
    }
    try { if(!body){
      const baseline=snapshot.tasks.find(t=>t.spec.task_id===captured.task_id);
      const baselineWorker=workers.find(w=>w.attempt_id===captured.attempt_id);
      const baselineHeld=baseline?.admission_held===true || (snapshot.holds||[]).some(h=>h?.task_id===captured.task_id && h?.active===true);
      const fresh=await ctx.http(`${BASE}/snapshot?repo_id=${encodeURIComponent(captured.repo_id)}`);
      const current=fresh.tasks.find(t=>t.spec.task_id===captured.task_id);
      const currentWorker=(fresh.workers||[]).find(w=>w.attempt_id===captured.attempt_id);
      const currentHeld=current?.admission_held===true || (fresh.holds||[]).some(h=>h?.task_id===captured.task_id && h?.active===true);
      if(!current || current.current_attempt_id!==baseline.current_attempt_id || current.state!==baseline.state ||
          currentHeld!==baselineHeld || current.stop_requested!==baseline.stop_requested ||
          (baselineWorker && (!currentWorker || currentWorker.state!==baselineWorker.state || currentWorker.quiet!==baselineWorker.quiet))) {
        await refresh(captured.repo_id); throw Object.assign(new Error(say('任务状态已变化，请重试','Task state changed; retry')),{code:'STALE_STATE',status:409});
      }
      captured={...captured,expected_revision:fresh.revision}; body={...captured};
      if (operation === 'hold') {
        const scopedReason = [...(ctx.root?.querySelectorAll?.('[data-u17-reason]') || [])].find(el => el.dataset?.taskId === captured.task_id)?.value;
        body.reason = payload.reason || scopedReason || holdDrafts.get(captured.task_id) || ctx.root?.querySelector('[data-u17-reason]')?.value || '用户选择先放着，等待明确恢复';
        body.resume_rule = 'manual_after_terminal_and_claims_released';
      }
      if(!['inspect','release'].includes(operation)){intents[slot]={body,knownPending:false};save();}
    } } catch(failure) { pending.set(id,{phase:'error',operation,error:failure.message});draw();throw failure; }
    pending.set(id, {phase: 'sending', operation}); draw();
    try {
      const result = await ctx.http(`${BASE}/${operation}`, {method: 'POST', body});
      if(!['UNKNOWN','WAIT_QUIET'].includes(result.state)){delete intents[slot];save();}
      else if(!['inspect','release'].includes(operation)){intents[slot]={body,knownPending:result.state==='WAIT_QUIET'};save();}
      pending.set(id, {phase: 'refreshing', operation, state: result.state, result}); draw();
      ctx.emit('workshop:receipt', {operation, target: captured, result});
      await refresh(captured.repo_id);
      pending.set(id, {phase: 'received', operation, state: result.state, result}); draw();
      broadcastWorkshopChanged(ctx, {operation, task_id: captured.task_id, repo_id: captured.repo_id, state: result.state});
      return result;
    } catch (failure) {
      if(['STALE_STATE','STALE_ATTEMPT','REQUEST_CONFLICT'].includes(failure.code)){delete intents[slot];save();await refresh(captured.repo_id);}
      pending.set(id, {phase: 'error', operation, error: `${failure.message}；请继续查询确认`});
      ctx.emit('workshop:error', {operation, target: captured, error: failure}); draw(); throw failure;
    }
  }
  return {state, refresh, operate, unavailable(reason){error=reason;draw();}, dispose() {disposed = true; ++refreshSeq;}};
}

function localizeNativeWorkers(ctx,state){
  if(ctx.prototype.get('panelSub')!=='workers') return;
  const body=ctx.root?.querySelector('#p-body');if(!body)return;
  const en=language(body.ownerDocument)==='en';
  const tabs={all:['全部','All'],run:['在跑','Running'],stuck:['卡住','Blocked'],done:['静默已确认','Quiet confirmed'],unknown:['UNKNOWN','UNKNOWN'],cancel:['停止待确认','Stop pending']};
  for(const el of body.querySelectorAll('[data-act="wfilter"]')){const pair=tabs[el.dataset.id];const text=[...el.childNodes].find(n=>n.nodeType===3);if(pair&&text&&text.data!==pair[en?1:0])text.data=pair[en?1:0];}
  const field=body.querySelector('#wq');if(field)field.placeholder=en?'Search task packages, models':'搜任务包、模型';
  const label=field?.closest('label')?.querySelector('.sr');if(label)label.textContent=en?'Search workers':'搜 worker';
  const english={RESERVED:'Reserved',STARTING:'Starting',RUNNING:'Running',CANCEL_REQUESTED:'CANCEL_REQUESTED · awaiting exit confirmation',CANCELLED:'Stopped · exit confirmed',EXITED:'Exited',FAILED:'Failed · exit confirmed',UNKNOWN:'UNKNOWN · resources still claimed',SUPERSEDED:'Superseded'};
  for(const el of body.querySelectorAll('[data-act="worker"]')){const worker=state.workers?.find(w=>w.id===el.dataset.id),target=el.querySelector('.t b');if(!worker||!target)continue;const native={'静默已确认':'Quiet confirmed','终止结果已见，等待静默确认':'Terminal result observed; awaiting quiet','停止请求已记录 · 静默已确认':'Stop requested · quiet confirmed','停止请求已记录 · 等待静默确认':'Stop requested · awaiting quiet'};const translated=native[worker.what]||english[worker.state];if(!translated)continue;const zh=`${worker.pkg} · ${worker.what}`,enText=`${worker.pkg} · ${translated}`;if(target.textContent===zh||target.textContent===enText)target.textContent=en?enText:zh;}
}
function renderFeature(ctx, state) {
  const body = ctx.root?.querySelector('#p-body');
  if (!body) return;
  const domDisclosure = body.querySelector('[data-u17] .workshop-ops-disclosure');
  if (domDisclosure) opsOpenStates.set(ctx, Boolean(domDisclosure.open));
  const wasOpsOpen = Boolean(opsOpenStates.get(ctx));
  body.querySelector('[data-u17]')?.remove();
  const sub = ctx.prototype.get('panelSub'), view = ctx.prototype.get('view');
  const consoleOpen = isUnifiedConsole(ctx, view, sub);
  const inScope = sub === 'workers' || sub?.startsWith('wk:') || sub?.startsWith('tk:') || consoleOpen;
  if (!inScope) return;
  // On Mimi home chat, do not clutter the Today panel with Workshop controls when Workshop is unconfigured/idle.
  if (view === 'mimi' && !sub && (!state.snapshot || !(state.snapshot.tasks || []).length)) return;
  const section = body.ownerDocument.createElement('section'); section.dataset.u17 = '';
  const monitorNav = `<div class="workshop-monitor-nav"><button type="button" data-act="pools">${ui('配额与用量','Quota and usage')}</button></div>`;
  if (!state.snapshot) {
    if (state.error === 'WORKSHOP_WORKSPACE_UNCONFIGURED' && consoleOpen) {
      section.innerHTML = monitorNav;
    } else {
      section.innerHTML = monitorNav + `<div class="workshop-empty-card" role="status"><p>${state.error?e(bindingReason(state.error)):ui('读取工坊状态中…','Loading workshop state…')}</p><button type="button" data-act="workshop:refresh">${ui('重新检查','Check again')}</button></div>`;
    }
    if (consoleOpen && !sub) body.append(section);
    else body.prepend(section);
    return;
  }
  const snapshot = state.snapshot;
  if (sub === 'workers') {
    // Normal mode's shell emits this hook after its unavailable projection.
    // Reuse the frozen native list renderer with our actual WORKERS projection.
    ctx.prototype.get('original:renderPanel')();
    const tabs = body.querySelector('.seg');
    if (tabs) {
      tabs.insertAdjacentHTML('afterend', '<div class="seg" role="tablist" aria-label="待确认状态" data-workshop-aria-zh="待确认状态" data-workshop-aria-en="Pending states">' + ['unknown', 'cancel'].map(filter =>
        `<button role="tab" data-act="wfilter" data-id="${filter}" aria-selected="${ctx.prototype.get('wFilter') === filter}">${filter === 'unknown' ? 'UNKNOWN' : ui('取消中','Cancelling')}<em>${state.workers.filter(w => w.st === filter).length}</em></button>`).join('') + '</div>');
    }
    if (!ctx.fixture && !ctx.prototype.get('FLAGS').length) {
      for (const note of body.querySelectorAll('.ro')) {
        if (note.textContent === '督工没发现问题。') note.innerHTML = ui('当前没有疑点记录。','No concerns recorded.');
      }
    }
  }
  if (sub?.startsWith('wk:')) {
    const worker = state.workers.find(w => w.id === sub.slice(3));
    const title = ctx.root.querySelector('#p-title');
    if (title && worker) title.textContent = worker.task_id;
    body.innerHTML = worker ? workerDetail(worker, snapshot, state.pending.get(worker.id), state.events) : `<p class="ro">${ui('没有此 attempt 的观察记录','No observations for this attempt')}</p>`;
    if (state.error) body.insertAdjacentHTML('afterbegin', `<p class="ro" role="alert">${e(state.error)}${ui('；以下为旧观察','; observations below are stale')}</p>`);
    return;
  }
  const errorBanner = state.error ? `<p class="ro" role="alert">${e(state.error)}${ui('；以下为旧观察','; observations below are stale')}</p>` : '';
  const buildTaskControls = tasks => {
    const activeHolds = new Map((Array.isArray(snapshot.holds) ? snapshot.holds : []).filter(h => h?.active === true).map(h => [h.task_id, h]));
    return tasks.map(task => {
      const id = task.spec.task_id, holdRow = activeHolds.get(id), hold = {active:task.admission_held===true || holdRow != null, reason:task.hold_reason ?? holdRow?.reason}, p = state.pending.get(`task:${id}`);
      const business=task.stop_requested?ui('停止请求已记录','Stop requested'):task.state==='NATIVE_SATISFIED'?ui('原生结果已验证','Native result verified'):task.state==='NATIVE_OPEN'?ui('任务未完成','Task open'):task.state==='NATIVE_CANCELLED'?ui('任务取消意图已记录','Cancellation intent recorded'):e(task.state);
      return `<div class="task"><div class="top"><b>${e(task.spec.goal)}</b><span class="model">${business}</span></div>
        <p class="ro">${e(id)}${hold?.active ? ` · ${ui('先放着：','On hold: ')}${e(hold.reason)}${ui(' · 恢复需旧 attempt 确认退出并释放资源',' · Resume requires confirmed exit and released resources for the previous attempt')}` : ''}</p>
        <label class="wfind">${ui('暂停原因','Hold reason')}<input data-u17-reason data-task-id="${e(id)}" value="${e(state.holdDrafts.get(id) ?? hold?.reason ?? '用户选择先放着，等待明确恢复')}"></label>
        <div class="three two"><button data-act="hold" data-id="${e(id)}"${['sending', 'refreshing'].includes(p?.phase) ? ' disabled' : ''}>${ui('先放着','Hold')}</button>
        <button data-act="workshop:resume" data-id="${e(id)}"${['sending', 'refreshing'].includes(p?.phase) ? ' disabled' : ''}>${ui('恢复','Resume')}</button></div>
        <p class="ro" role="status">${p?.phase==='sending'?ui('请求中…','Requesting…'):p?.error?`${e(p.error.replace(/；请继续查询确认$/, ''))}${p.error.endsWith('；请继续查询确认')?ui('；请继续查询确认','; continue checking to confirm'):''}`:hold?.active?ui('阻止再次调度；不终止当前进程','Prevents redispatch; does not terminate the current process'):''}</p></div>`;
    }).join('');
  };
  if (consoleOpen && !sub) {
    // Keep the default right rail focused on the clean coordinator GitTree;
    // fold quota, workshop overview, runtime console, and pause/resume cards into a collapsed footer drawer.
    const opsBodyHtml = monitorNav + `<p class="ro">${ui('工坊','Workshop')}: ${e(snapshot.repo_id)}</p>` + overviewHTML(snapshot) + buildTaskControls(snapshot.tasks || []);
    section.innerHTML = `${errorBanner}<div class="workshop-ops-footer"><details class="workshop-ops-disclosure"${wasOpsOpen ? ' open' : ''}><summary class="workshop-ops-summary"><span>${ui('运行详情','Runtime details')}</span></summary><div class="workshop-ops-body">${opsBodyHtml}</div></details><button type="button" class="workshop-ops-refresh" data-act="workshop:refresh">${ui('刷新','Refresh')}</button></div>`;
    section.querySelector('.workshop-ops-disclosure')?.addEventListener('toggle', event => {
      opsOpenStates.set(ctx, Boolean(event.currentTarget.open));
    });
    section.addEventListener('input',event=>{const input=event.target.closest?.('[data-u17-reason]');if(input)state.holdDrafts.set(input.dataset.taskId,input.value);});
    body.append(section);
    return;
  }
  section.innerHTML = monitorNav + errorBanner + `<p class="ro">${ui('工坊','Workshop')}: ${e(snapshot.repo_id)}</p>` + overviewHTML(snapshot) +
    `<div class="three two"><button data-act="workshop:refresh">${ui('刷新观察','Refresh observations')}</button></div>`;
  if (sub?.startsWith('tk:')) {
    section.innerHTML += buildTaskControls(snapshot.tasks.filter(t => t.spec.task_id === sub.slice(3)));
  }
  if (sub === 'workers') {
    localizeNativeWorkers(ctx,state);
    const lead = body.querySelector('.wlead');
    if (lead) lead.innerHTML = ui('执行状态来自可信工坊观察；取消请求与退出确认分别显示。','Execution states come from trusted observations; cancellation requests and confirmed exits are shown separately.');
  }
  section.addEventListener('input',event=>{const input=event.target.closest?.('[data-u17-reason]');if(input)state.holdDrafts.set(input.dataset.taskId,input.value);});
  body.prepend(section);
}

function renderRoster(ctx, state) {
  if (!state.snapshot) return;
  const button = ctx.root?.querySelector('.wsum');
  if (!button) return;
  const running = state.workers.filter(w => w.state === 'RUNNING').length;
  const stuck = state.workers.filter(w => w.st === 'stuck').length;
  const unknown = state.workers.filter(w => w.state === 'UNKNOWN').length;
  const cancelling = state.workers.filter(w => w.state === 'CANCEL_REQUESTED').length;
  const title = button.querySelector('.t b'), status = button.querySelector('.s');
  if (title) title.textContent = say(`${state.workers.length} 个 worker`,`${state.workers.length} workers`);
  if (status?.firstChild?.nodeType === 3) status.firstChild.nodeValue = say(`${running} 在跑${stuck ? ` · ${stuck} 卡住` : ''} · ${cancelling} 取消中 · ${unknown} UNKNOWN`,`${running} running${stuck ? ` · ${stuck} blocked` : ''} · ${cancelling} cancelling · ${unknown} UNKNOWN`);
  button.title = `${state.snapshot.source} · ${new Date(state.snapshot.observed_at * 1000).toLocaleString()}${state.error ? say(' · 旧观察',' · stale observation') : ''}`;
  button.querySelectorAll('.bars i').forEach((bar, i) => bar.classList.toggle('on', i < running));
}

const invoke = operation => (payload, ctx) => instances.get(ctx).operate(operation,
  {...payload, reason: payload.reason || payload.element?.closest('.task')?.querySelector('[data-u17-reason]')?.value});
const navigate = update => (payload, ctx) => {
  update(payload, ctx);
  ctx.prototype.call('renderPanel');
  renderFeature(ctx, instances.get(ctx).state());
};
export default {
  id: 'workshop_hold_stop',
  async mount(ctx) {
    const stopCopy=mountCopy(ctx);
    const onLanguage=()=>{const current=instances.get(ctx)?.state()||{};renderFeature(ctx,current);renderRoster(ctx,current);localizeNativeWorkers(ctx,current);};
    ctx.root?.ownerDocument?.addEventListener('mimi:language',onLanguage);
    const controller = createController(ctx, {repoId: ctx.root?.dataset.workshopRepoId,
      render: state => {renderFeature(ctx, state); renderRoster(ctx, state);}});
    instances.set(ctx, controller);
    const changedOff = ctx.on('workshop:changed', d => { if (d?.source === 'workshop_hold_stop' && d?.local === true) return; void controller.refresh().catch(() => {}); });
    const BC = ctx.root?.ownerDocument?.defaultView?.BroadcastChannel || globalThis.BroadcastChannel;
    let syncChannel = null;
    if (typeof BC === 'function') {
      try {
        syncChannel = new BC('mimi-workshop-sync');
        syncChannels.set(ctx, syncChannel);
        syncChannel.onmessage = ev => {
          if (ev?.data?.type === 'workshop_changed') {
            ctx.emit('workshop:changed', ev.data);
          }
        };
      } catch {}
    }
    const off = ctx.on('shell:render-panel', () => renderFeature(ctx, controller.state()));
    // Use the existing renderer and its search/filter/group interactions. U17
    // augments only its own worker detail and task controls after the shell event.
    const snapshotOff = ctx.on('workshop:snapshot', () => {
      ctx.prototype.call('renderPanel'); ctx.prototype.call('renderList');
    });
    const roster = ctx.root?.querySelector('#list');
    const observer = roster && new MutationObserver(() => renderRoster(ctx, controller.state()));
    // Only roster child replacement is observed; updating our own text cannot
    // trigger another observation or interfere with other owners' renderers.
    observer?.observe(roster, {childList: true});
    try {
      const binding=await ctx.http(`${BASE}/binding`);
      if(binding.configured && binding.repo_id) await controller.refresh(binding.repo_id);
      else {controller.unavailable(binding.reason || 'WORKSHOP_UNCONFIGURED');ctx.emit('workshop:error', {operation:'binding',error:new Error(binding.reason || 'WORKSHOP_UNCONFIGURED')});}
    } catch (error) { controller.unavailable(error.message);ctx.emit('workshop:error', {operation: 'binding', error}); }
    return () => {try{syncChannel?.close?.();}catch{} syncChannels.delete(ctx); ctx.root?.ownerDocument?.removeEventListener('mimi:language',onLanguage);stopCopy();controller.dispose(); changedOff(); off(); snapshotOff(); observer?.disconnect(); instances.delete(ctx);};
  },
  actions: {hold: invoke('hold'), wstop: invoke('stop'), 'workshop:resume': invoke('resume'),
    'workshop:inspect': invoke('inspect'), 'workshop:release': invoke('release'),
    workers: navigate((payload, ctx) => {
      if (ctx.prototype.get('view') === 'mimi') ctx.prototype.call('go', 'c0');
      ctx.prototype.set('panelSub', 'workers'); ctx.prototype.call('openPanel');
    }),
    worker: navigate((payload, ctx) => ctx.prototype.set('panelSub', `wk:${payload.id}`)),
    wfilter: navigate((payload, ctx) => ctx.prototype.set('wFilter', payload.id)),
    'workshop:refresh': async (payload, ctx) => {const c=instances.get(ctx);const b=await ctx.http(`${BASE}/binding`);if(!b.configured || !b.repo_id){c.unavailable(b.reason || 'WORKSHOP_UNCONFIGURED');return;}return c.refresh(b.repo_id);}}
};
