import {language} from '../../shared/i18n.js';
import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import { projectWorkers, workerDetail, escapeHTML as e } from '../../shared/workshop/workers.js';
import { overviewHTML } from '../../shared/workshop/monitor.js';

const say=(zh,en)=>language()==='en'?en:zh;
const BASE = '/api/features/workshop_hold_stop';
const instances = new WeakMap();
const key = target => target.attempt_id || `task:${target.task_id}`;
const requestKey = () => globalThis.crypto?.randomUUID?.() || `u17-${Date.now()}-${Math.random().toString(16).slice(2)}`;

export function createController(ctx, {repoId, render = () => {}} = {}) {
  let snapshot = null, workers = [], events = [], error = null, disposed = false, refreshSeq = 0;
  const pending = new Map();
  const state = () => ({snapshot, workers, events, error, pending});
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
      events = log.events; draw();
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
    const captured = target(payload, ['stop', 'inspect', 'release'].includes(operation));
    const id = key(captured);
    if (['sending', 'refreshing'].includes(pending.get(id)?.phase)) throw new Error(say('此对象请求仍在处理中','A request for this item is still pending'));
    const body = {...captured};
    if (operation === 'hold') {
      body.reason = payload.reason || ctx.root?.querySelector('[data-u17-reason]')?.value || '用户选择先放着，等待明确恢复';
      body.resume_rule = 'manual_after_terminal_and_claims_released';
    }
    pending.set(id, {phase: 'sending', operation}); draw();
    try {
      const result = await ctx.http(`${BASE}/${operation}`, {method: 'POST', body});
      pending.set(id, {phase: 'refreshing', operation, state: result.state, result}); draw();
      ctx.emit('workshop:receipt', {operation, target: captured, result});
      await refresh(captured.repo_id);
      pending.set(id, {phase: 'received', operation, state: result.state, result}); draw();
      return result;
    } catch (failure) {
      pending.set(id, {phase: 'error', operation, error: `${failure.message}；请继续查询确认`});
      ctx.emit('workshop:error', {operation, target: captured, error: failure}); draw(); throw failure;
    }
  }
  return {state, refresh, operate, dispose() {disposed = true; ++refreshSeq;}};
}

function localizeNativeWorkers(ctx,state){
  if(ctx.prototype.get('panelSub')!=='workers') return;
  const body=ctx.root?.querySelector('#p-body');if(!body)return;
  const en=language(body.ownerDocument)==='en';
  const tabs={all:['全部','All'],run:['在跑','Running'],stuck:['卡住','Blocked'],done:['已完成','Completed'],unknown:['UNKNOWN','UNKNOWN'],cancel:['取消中','Cancelling']};
  for(const el of body.querySelectorAll('[data-act="wfilter"]')){const pair=tabs[el.dataset.id];const text=[...el.childNodes].find(n=>n.nodeType===3);if(pair&&text&&text.data!==pair[en?1:0])text.data=pair[en?1:0];}
  const field=body.querySelector('#wq');if(field)field.placeholder=en?'Search task packages, models':'搜任务包、模型';
  const label=field?.closest('label')?.querySelector('.sr');if(label)label.textContent=en?'Search workers':'搜 worker';
  const english={RESERVED:'Reserved',STARTING:'Starting',RUNNING:'Running',CANCEL_REQUESTED:'CANCEL_REQUESTED · awaiting exit confirmation',CANCELLED:'Stopped · exit confirmed',EXITED:'Exited',FAILED:'Failed · exit confirmed',UNKNOWN:'UNKNOWN · resources still claimed',SUPERSEDED:'Superseded'};
  for(const el of body.querySelectorAll('[data-act="worker"]')){const worker=state.workers?.find(w=>w.id===el.dataset.id),target=el.querySelector('.t b');if(!worker||!target||!english[worker.state])continue;const zh=`${worker.pkg} · ${worker.what}`,translated=`${worker.pkg} · ${english[worker.state]}`;if(target.textContent===zh||target.textContent===translated)target.textContent=en?translated:zh;}
}
function renderFeature(ctx, state) {
  const body = ctx.root?.querySelector('#p-body');
  if (!body) return;
  body.querySelector('[data-u17]')?.remove();
  const sub = ctx.prototype.get('panelSub'), view = ctx.prototype.get('view');
  const inScope = sub === 'workers' || sub?.startsWith('wk:') || sub?.startsWith('tk:') || (!sub && view === 'c0');
  if (!inScope) return;
  const section = body.ownerDocument.createElement('section'); section.dataset.u17 = '';
  if (!state.snapshot) {
    section.innerHTML = `<p class="ro" role="status">${state.error==='需要选择实际 repo_id'?ui(state.error,'Select a workshop repository'):state.error?e(state.error):ui('读取工坊状态中…','Loading workshop state…')}</p>
      <label class="wfind">${ui('工坊 repo_id','Workshop repository')}<input data-u17-repo value="${e(ctx.root.dataset.workshopRepoId || '')}"></label>
      <button data-act="workshop:refresh">${ui('读取工坊','Load workshop')}</button>`;
    body.prepend(section); return;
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
  section.innerHTML = (state.error ? `<p class="ro" role="alert">${e(state.error)}${ui('；以下为旧观察','; observations below are stale')}</p>` : '') + overviewHTML(snapshot) +
    `<div class="three two"><button data-act="workshop:refresh">${ui('刷新观察','Refresh observations')}</button></div>`;
  if (sub?.startsWith('tk:') || (!sub && view === 'c0')) {
    const tasks = sub?.startsWith('tk:') ? snapshot.tasks.filter(t => t.spec.task_id === sub.slice(3)) : snapshot.tasks;
    section.innerHTML += tasks.map(task => {
      const id = task.spec.task_id, hold = snapshot.holds?.find(h => h.task_id === id), p = state.pending.get(`task:${id}`);
      return `<div class="task"><div class="top"><b>${e(task.spec.goal)}</b><span class="model">${e(task.state)}</span></div>
        <p class="ro">${e(id)}${hold?.active ? ` · ${ui('先放着：','On hold: ')}${e(hold.reason)}${ui(' · 恢复需旧 attempt 确认退出并释放资源',' · Resume requires confirmed exit and released resources for the previous attempt')}` : ''}</p>
        <label class="wfind">${ui('暂停原因','Hold reason')}<input data-u17-reason value="${e(hold?.reason || '用户选择先放着，等待明确恢复')}"></label>
        <div class="three two"><button data-act="hold" data-id="${e(id)}"${['sending', 'refreshing'].includes(p?.phase) ? ' disabled' : ''}>${ui('先放着','Hold')}</button>
        <button data-act="workshop:resume" data-id="${e(id)}"${['sending', 'refreshing'].includes(p?.phase) ? ' disabled' : ''}>${ui('恢复','Resume')}</button></div>
        <p class="ro" role="status">${p?.phase==='sending'?ui('请求中…','Requesting…'):p?.error?`${e(p.error.replace(/；请继续查询确认$/, ''))}${p.error.endsWith('；请继续查询确认')?ui('；请继续查询确认','; continue checking to confirm'):''}`:hold?.active?ui('阻止再次调度；不终止当前进程','Prevents redispatch; does not terminate the current process'):''}</p></div>`;
    }).join('');
  }
  if (sub === 'workers') {
    localizeNativeWorkers(ctx,state);
    const lead = body.querySelector('.wlead');
    if (lead) lead.innerHTML = ui('执行状态来自可信工坊观察；取消请求与退出确认分别显示。','Execution states come from trusted observations; cancellation requests and confirmed exits are shown separately.');
  }
  body.prepend(section);
}

function renderRoster(ctx, state) {
  if (!state.snapshot) return;
  const button = ctx.root?.querySelector('.wsum');
  if (!button) return;
  const running = state.workers.filter(w => w.state === 'RUNNING').length;
  const unknown = state.workers.filter(w => w.state === 'UNKNOWN').length;
  const cancelling = state.workers.filter(w => w.state === 'CANCEL_REQUESTED').length;
  const title = button.querySelector('.t b'), status = button.querySelector('.s');
  if (title) title.textContent = say(`${state.workers.length} 个 worker`,`${state.workers.length} workers`);
  if (status?.firstChild?.nodeType === 3) status.firstChild.nodeValue = say(`${running} 在跑 · ${cancelling} 取消中 · ${unknown} UNKNOWN`,`${running} running · ${cancelling} cancelling · ${unknown} UNKNOWN`);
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
    const onLanguage=()=>{const current=instances.get(ctx)?.state()||{};renderRoster(ctx,current);localizeNativeWorkers(ctx,current);};
    ctx.root?.ownerDocument?.addEventListener('mimi:language',onLanguage);
    const controller = createController(ctx, {repoId: ctx.root?.dataset.workshopRepoId,
      render: state => {renderFeature(ctx, state); renderRoster(ctx, state);}});
    instances.set(ctx, controller);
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
    try { await controller.refresh(); } catch (error) { ctx.emit('workshop:error', {operation: 'snapshot', error}); }
    return () => {ctx.root?.ownerDocument?.removeEventListener('mimi:language',onLanguage);stopCopy();controller.dispose(); off(); snapshotOff(); observer?.disconnect(); instances.delete(ctx);};
  },
  actions: {hold: invoke('hold'), wstop: invoke('stop'), 'workshop:resume': invoke('resume'),
    'workshop:inspect': invoke('inspect'), 'workshop:release': invoke('release'),
    workers: navigate((payload, ctx) => {
      if (ctx.prototype.get('view') === 'mimi') ctx.prototype.call('go', 'c0');
      ctx.prototype.set('panelSub', 'workers'); ctx.prototype.call('openPanel');
    }),
    worker: navigate((payload, ctx) => ctx.prototype.set('panelSub', `wk:${payload.id}`)),
    wfilter: navigate((payload, ctx) => ctx.prototype.set('wFilter', payload.id)),
    'workshop:refresh': (payload, ctx) => instances.get(ctx).refresh(payload.repo_id ||
      ctx.root?.querySelector('[data-u17-repo]')?.value || ctx.root?.dataset.workshopRepoId)}
};
