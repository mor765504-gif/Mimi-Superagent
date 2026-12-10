import {language} from '../../shared/i18n.js';
import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import { projectTasks, tasksHTML, taskSummary, taskSummaryEnglish, taskDetail as renderTaskDetail, taskHTML, escapeHTML } from '../../shared/workshop/tasks.js';
import { createWorkshopActions } from '../../shared/workshop/collect.js';
import { trackedBeam } from '../../shared/ui/motion.js';

const say=(zh,en)=>language()==='en'?en:zh;
const mounted = new WeakMap();
const POLL_MS = 4000;
const MAX_POLL_BACKOFF_MS = 30000;
const isUnifiedConsole = (ctx, view, sub) => !sub && (view === 'c0' || (view === 'mimi' && !ctx.prototype.get('mimiOpen')));
const isUnconfiguredWorkshopError = error => {
  const code = String(error?.code || '').toUpperCase();
  return code === 'WORKSHOP_WORKSPACE_UNCONFIGURED' || code === 'WORKSHOP_UNCONFIGURED' || code === 'WORKSHOP_GIT_UNAVAILABLE' ||
    /Configure an existing Git workspace/i.test(String(error?.message || ''));
};
const broadcastRedoChanged = (ctx, detail = {}) => {
  try { ctx.emit?.('workshop:changed', { ...detail, source: 'workshop_redo', local: true }); } catch {}
  try {
    const BC = ctx.root?.ownerDocument?.defaultView?.BroadcastChannel || globalThis.BroadcastChannel;
    if (typeof BC === 'function') {
      const ch = new BC('mimi-workshop-sync');
      ch.postMessage({ type: 'workshop_changed', ...detail, at: Date.now() });
      ch.close?.();
    }
  } catch {}
  try {
    const host = ctx.root?.ownerDocument?.defaultView?.__mimiHost || globalThis.__mimiHost;
    host?.notifyWorkshopChanged?.(detail);
  } catch {}
};

async function action(kind, payload, ctx) {
  const state = mounted.get(ctx);
  if (!state) throw new Error(say('工坊任务模块尚未挂载','Workshop task module is not mounted'));
  let result;
  try { result = await state.actions.run(kind, payload); }
  catch (error) {
    await state.refresh();
    // Translate only locally constructed control errors. Host diagnostics can
    // contain arbitrary text and remain unchanged, even if they match a label.
    const labels={'可信工坊身份尚未连接':'Trusted workshop identity is not connected','找不到对应的权威 task_id，请刷新任务记录':'Authoritative task not found; refresh tasks','上一次重派尚未确认，请先继续查询该次重派':'Previous redo is unconfirmed; continue checking it first','无效的控制回执':'Invalid control receipt'};
    if(language()==='en' && !state.hostErrors.has(error) && labels[error.message]) error.message=labels[error.message];
    throw error;
  }
  const verification=result.result?.verification;
  ctx.ui.toast(result.status==='started'?say(`已启动 ${result.linked?`关联任务 ${result.task_id} · `:''}${result.attempt_id}`,`Started ${result.linked?`linked task ${result.task_id} · `:''}${result.attempt_id}`):result.status==='collected'?(verification==='verified'?say('结果已收集 · 已验证','Result collected · verified'):verification==='unverified'?say('结果已收集 · 未验证','Result collected · unverified'):say('结果已收集 · 状态待核实','Result collected · status unknown')):result.status==='unknown'?say('回执未确认，续查同一次操作','Receipt unconfirmed; check the same operation'):say('等待结果，可继续查询','Waiting for result; continue checking'));
  await state.refresh();
  state.collected(result);
  broadcastRedoChanged(ctx, { operation: kind, task_id: result.task_id, attempt_id: result.attempt_id, status: result.status });
  return result;
}

function revisedEditor(payload, ctx) {
  const state = mounted.get(ctx);
  const task = state?.tasks.find(t => t.id === payload.id);
  const editor = payload.element?.closest('[data-redo-editor]');
  const field = editor?.querySelector('[data-redo-goal]');
  if (!task || !field) throw new Error(say('请在任务详情中编辑新思路','Edit the new approach in task details'));
  return {task, editor, field};
}

// Keyed incremental patch of the workshop lane list inside slot so active CSS
// animations (lborn/ldraw/lgrow/lpop/lflow) and row DOM identities survive updates.
function patchLaneListDOM(slot, nextHtml, doc) {
  if (!slot || typeof slot.querySelectorAll !== 'function' || typeof doc?.createElement !== 'function') return false;
  const existingLanes = slot.querySelector(':scope > .lanes');
  if (!existingLanes) return false;

  const tpl = doc.createElement('div');
  tpl.innerHTML = nextHtml;
  const nextLead = tpl.querySelector(':scope > .wlead');
  const nextLanes = tpl.querySelector(':scope > .lanes');
  const nextLegend = tpl.querySelector(':scope > .llegend');
  if (!nextLanes) return false;

  const oldLead = slot.querySelector(':scope > .wlead');
  if (oldLead && nextLead && oldLead.textContent !== nextLead.textContent) {
    oldLead.textContent = nextLead.textContent;
  }

  const oldHead = existingLanes.querySelector(':scope > .lhead');
  const nextHead = nextLanes.querySelector(':scope > .lhead');
  if (oldHead && nextHead && oldHead.innerHTML !== nextHead.innerHTML) {
    oldHead.innerHTML = nextHead.innerHTML;
  }

  const existingRows = new Map();
  for (const row of existingLanes.querySelectorAll(':scope > .lane[data-lane-key]')) {
    existingRows.set(row.dataset.laneKey, row);
  }

  const desiredRows = [...nextLanes.querySelectorAll(':scope > .lane[data-lane-key]')];
  const kept = new Set();
  let cursor = existingHeadOrFirst(existingLanes);

  for (const nextRow of desiredRows) {
    const key = nextRow.dataset.laneKey;
    const oldRow = existingRows.get(key);
    if (oldRow) {
      kept.add(oldRow);
      if (oldRow !== cursor) existingLanes.insertBefore(oldRow, cursor);
      else cursor = cursor.nextSibling;

      // Update attributes and inner parts only when stage/state changed, keeping running animations intact
      if (oldRow.className !== nextRow.className) oldRow.className = nextRow.className;
      for (const attr of ['data-stage-at', 'data-stage-kind', 'title', 'aria-label', 'data-workshop-aria-zh', 'data-workshop-aria-en']) {
        const val = nextRow.getAttribute(attr);
        if (val == null) oldRow.removeAttribute(attr);
        else if (oldRow.getAttribute(attr) !== val) oldRow.setAttribute(attr, val);
      }
      const oldLt = oldRow.querySelector('.lt'), nextLt = nextRow.querySelector('.lt');
      if (oldLt && nextLt && oldLt.innerHTML !== nextLt.innerHTML) oldLt.innerHTML = nextLt.innerHTML;
      const oldLs = oldRow.querySelector('.ls'), nextLs = nextRow.querySelector('.ls');
      if (oldLs && nextLs && oldLs.innerHTML !== nextLs.innerHTML) oldLs.innerHTML = nextLs.innerHTML;
      const oldTrk = oldRow.querySelector('.trk'), nextTrk = nextRow.querySelector('.trk');
      if (oldTrk && nextTrk && oldTrk.innerHTML !== nextTrk.innerHTML) oldTrk.innerHTML = nextTrk.innerHTML;
    } else {
      existingLanes.insertBefore(nextRow, cursor);
      kept.add(nextRow);
    }
  }

  for (const oldRow of existingRows.values()) {
    if (!kept.has(oldRow)) oldRow.remove();
  }

  const oldLegend = slot.querySelector(':scope > .llegend');
  if (oldLegend && nextLegend && oldLegend.innerHTML !== nextLegend.innerHTML) {
    oldLegend.innerHTML = nextLegend.innerHTML;
  } else if (!oldLegend && nextLegend) {
    slot.append(nextLegend);
  }
  return true;
}

function existingHeadOrFirst(lanesEl) {
  const head = lanesEl.querySelector(':scope > .lhead');
  return head ? head.nextSibling : lanesEl.firstChild;
}

function isWorkshopView(view, payload) {
  if (!view) return false;
  if (view === 'c0') return true;
  if (view.startsWith?.('g')) return true;
  if (payload?.group_id && payload.group_id === view) return true;
  return false;
}

function findCommittedMessageNode(doc, payload) {
  // Match committed identity, never the last message in a session/thread.
  return [...(doc?.querySelectorAll('#thread .mine') || [])].find(node =>
    (payload?.message_id != null && node.dataset.messageId === String(payload.message_id) ||
     payload?.presentation_key && node.dataset.presentationKey === String(payload.presentation_key)) &&
    (!(payload.session_id || payload.origin_session_id) || node.dataset.sessionId === String(payload.session_id || payload.origin_session_id))) || null;
}

function findBeamTarget(doc, payload) {
  if (!doc) return null;
  if (payload?.task_id && payload?.attempt_id) {
    const row = [...doc.querySelectorAll('.lanes .lane[data-task-id]')].find(node =>
      node.dataset.taskId === String(payload.task_id) && node.dataset.attemptId === String(payload.attempt_id));
    return row?.querySelector('.nd') || null;
  }
  return payload?.target?.seat_id === 'c0' || payload?.target_seat === 'c0'
    ? doc.querySelector('.lanes .lhead i') : null;
}

function laneBeamEndpoints(doc, payload, reverse = false) {
  const target = findBeamTarget(doc, payload);
  const source = target?.closest('.lanes')?.querySelector('.lhead i');
  return reverse ? [target, source] : [source, target];
}

export default {
  id: 'workshop_redo',
  async mount(ctx) {
    const stopCopy = mountCopy(ctx);
    const docForTitle=ctx.root?.ownerDocument;const updateTitle=()=>{const title=ctx.slots['p-title'];if(isUnifiedConsole(ctx,ctx.prototype.get('view'),ctx.prototype.get('panelSub')) && ['任务','Tasks'].includes(title?.textContent))title.textContent=say('任务','Tasks');};docForTitle?.addEventListener('mimi:language',updateTitle);
    const hostErrors=new WeakSet();
    const actionsCtx={...ctx,http:async(...args)=>{try{return await ctx.http(...args)}catch(error){if(error && typeof error==='object')hostErrors.add(error);throw error;}}};
    const state = {
      tasks:[], error:null, hostErrors, hydrated:false, consecutiveErrors:0, nextPollAt:0, pausedUnconfigured:false,
      acceptanceByTask: new Map(), deliveryByTask: new Map(),
      actions:createWorkshopActions(actionsCtx)
    };
    mounted.set(ctx, state);
    const laneScopeOpts = () => ({
      localizeEmpty: true,
      scope: String(ctx.auth?.principal || 'anon'),
      groupId: String(ctx.prototype.get('view') || 'c0'),
      sessionId: '',
      coldLoad: !state.hydrated,
      acceptanceByTask: state.acceptanceByTask,
      deliveryByTask: state.deliveryByTask,
    });
    const taskDetailBody = task => renderTaskDetail(task, state.actions.pendingRedo(task.id));
    const taskDetail = task => `<section data-workshop-u18 data-task-id="${escapeHTML(task.id)}">${taskDetailBody(task)}</section>`;
    const localizedTasksHTML = tasks => tasksHTML(tasks, laneScopeOpts());
    const renderers = {
      tasksHTML: localizedTasksHTML,
      taskSummary: tasks => ui(taskSummary(tasks, laneScopeOpts()), taskSummaryEnglish(tasks, laneScopeOpts())),
      taskDetail,
      taskHTML,
    };
    const previous = new Map(Object.keys(renderers).map(k => [k, ctx.prototype.get(k)]));
    Object.entries(renderers).forEach(([k,v]) => ctx.prototype.set(k,v));

    function renderPanel(detail) {
      const sub = detail?.panelSub ?? ctx.prototype.get('panelSub');
      const view = detail?.view ?? ctx.prototype.get('view');
      const body = detail?.element ?? ctx.slots['p-body'];
      if (!body) return;
      const task = sub?.startsWith('tk:') ? state.tasks.find(t => t.id === sub.slice(3)) : null;
      if (task) {
        if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = task.name;
        let slot=body.querySelector('[data-workshop-u18]');
        if (!slot) { slot=body.ownerDocument.createElement('section'); slot.dataset.workshopU18=''; body.prepend(slot); }
        const same=slot.dataset.taskId===task.id, oldField=same?slot.querySelector('[data-redo-goal]'):null;
        const draft=oldField?.value, wasOpen=oldField?.closest('details')?.open, focused=oldField===body.ownerDocument.activeElement;
        const start=oldField?.selectionStart,end=oldField?.selectionEnd;
        slot.dataset.taskId=task.id; slot.innerHTML=taskDetailBody(task);
        const field=slot.querySelector('[data-redo-goal]');
        if(field && draft!==undefined){field.value=draft;field.closest('details').open=!!wasOpen;if(focused){field.focus({preventScroll:true});field.setSelectionRange(start,end);}}
      } else if (isUnifiedConsole(ctx, view, sub)) {
        // On Mimi home chat, only inject Workshop lane console when there are actual tasks;
        // keep Workshop setup cards scoped to the Workshop ('c0') tab.
        if (view === 'mimi' && (state.error || !state.tasks.length)) {
          body.querySelector('[data-workshop-u18]')?.remove();
          return;
        }
        if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = say('任务','Tasks');
        let slot=body.querySelector('[data-workshop-u18]');
        if (!slot) {
          for (const stale of body.querySelectorAll?.(':scope > .wlead, :scope > .lanes, :scope > .llegend') || []) stale.remove();
          slot=body.ownerDocument.createElement('section');slot.dataset.workshopU18='';body.prepend(slot);
        }
        slot.dataset.taskId='';
        if (state.error) {
          if (isUnconfiguredWorkshopError(state.error)) {
            slot.innerHTML = `<div class="workshop-empty-card" role="status"><b>${ui('工坊需要 Git 工作区','Git workspace required')}</b><p>${ui('当前默认工作区还不是 Git 仓库，暂时无法调度代码任务。请在配置中指定一个 Git 项目目录后重新检查。','The current workspace is not a Git repository yet. Configure a Git project directory and check again.')}</p><button type="button" data-act="workshop:refresh">${ui('重新检查','Check again')}</button></div>`;
          } else {
            slot.innerHTML = `<div class="workshop-empty-card" role="alert"><p>${escapeHTML(state.error.message)}</p><button type="button" data-act="workshop:refresh">${ui('重新连接任务','Reconnect tasks')}</button></div>`;
          }
          return;
        }
        const opts = laneScopeOpts();
        const nextHtml = `<p class="wlead">${ui(taskSummary(state.tasks, opts),taskSummaryEnglish(state.tasks, opts))}</p>${tasksHTML(state.tasks, opts)}`;
        if (!patchLaneListDOM(slot, nextHtml, body.ownerDocument)) {
          slot.innerHTML = nextHtml;
        }
      }
    }
    let disposed = false;
    let beamLifetime = new AbortController();
    const resetFlights = () => { beamLifetime.abort(); retryBeams.clear(); beamLifetime = new AbortController(); };
    let refreshSeq = 0;
    const cursors = new Map();
    let currentRepo = null;
    let beamStorage;
    try { if (ctx.auth?.principal && ctx.auth?.profile) beamStorage = globalThis.sessionStorage; } catch {}
    const receiptKey = `ui26.beam.receipts.${ctx.auth?.principal || ''}.${ctx.auth?.profile || ''}`;
    let receipts;
    try { receipts = new Set(JSON.parse(beamStorage?.getItem(receiptKey) || '[]')); } catch {}
    receipts ||= new Set();
    const remember = key => {
      receipts.add(key);
      if (receipts.size > 512) receipts.delete(receipts.values().next().value);
      try { beamStorage?.setItem(receiptKey, JSON.stringify([...receipts])); } catch {}
    };
    const pendingBeams = new Set(), retryBeams = new Set();
    const visibleScope = event => {
      if (ctx.prototype.get('view') !== 'c0' || ctx.prototype.get('panelSub')) return false;
      if (event?.scope && (event.scope.principal !== ctx.auth?.principal || event.scope.profile !== ctx.auth?.profile)) return false;
      if (event) {
        const task = state.tasks.find(t => t.id === event.task_id && t.attempt_id === event.attempt_id);
        if (!task || (event.group_id && event.group_id !== task.group_id) ||
            (event.session_id && event.session_id !== task.session_id)) return false;
      }
      return true;
    };
    const fly = (key, resolve, valid) => {
      const motionAllowed = () => !doc?.hidden && doc?.documentElement?.dataset?.presentationMode !== 'performance' &&
        !doc?.defaultView?.matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (receipts.has(key) || pendingBeams.has(key) || !motionAllowed()) return;
      const signal = beamLifetime.signal, repo = currentRepo;
      const principal = ctx.auth?.principal, profile = ctx.auth?.profile;
      pendingBeams.add(key);
      trackedBeam(doc, resolve, {signal, dedupeKey:key,
        scopeOk: () => !disposed && !state.error && repo === currentRepo &&
          principal === ctx.auth?.principal && profile === ctx.auth?.profile && valid(),
        onPaint: () => { remember(key); retryBeams.delete(key); },
        onFinish: (painted, reason) => {
          pendingBeams.delete(key);
          if (reason === 'clipped') retryBeams.delete(key);
          if (!painted && reason !== 'clipped' && !signal.aborted && !disposed && repo === currentRepo &&
              principal === ctx.auth?.principal && profile === ctx.auth?.profile && valid() && motionAllowed()) {
            retryBeams.add(key);
            if (retryBeams.size > 512) retryBeams.delete(retryBeams.values().next().value);
          }
        },
      });
    };
    function producerEvents(data) {
      const repo = data?.repo_id;
      if (!repo || !Array.isArray(data.events)) return;
      currentRepo = repo;
      const ordered = data.events.filter(e => Number.isSafeInteger(e.seq) && e.seq > 0).sort((a,b) => a.seq-b.seq);
      const high = ordered.reduce((max, e) => Math.max(max, e.seq), 0);
      const previous = cursors.get(repo);
      cursors.set(repo, Math.max(previous || 0, high));
      // Initial snapshot, including a remount, never replays historical effects.
      if (previous === undefined) return;
      for (const ev of ordered) {
        if (!ev.event_id || !visibleScope(ev)) continue;
        // A terminal event is not proof of parent collection or delivery.
        if (ev.event_type !== 'execution_started') continue;
        const key = JSON.stringify([ctx.auth?.principal, ctx.auth?.profile, repo, ev.task_id, ev.attempt_id, ev.event_id]);
        if (ev.seq <= previous && !retryBeams.has(key)) continue;
        fly(key, () => laneBeamEndpoints(doc, ev), () => visibleScope(ev));
      }
    }
    function collected(result) {
      if (disposed || state.error || !currentRepo || result?.status !== 'collected' || !result.operation_id || !result.result || !visibleScope()) return;
      const key = JSON.stringify([ctx.auth?.principal, ctx.auth?.profile, currentRepo, result.task_id, result.attempt_id, result.operation_id]);
      fly(key, () => laneBeamEndpoints(doc, result, true), () => visibleScope(result));
    }

    state.collected = collected;
    state.refresh = async ({ manual = false } = {}) => {
      if (manual) state.pausedUnconfigured = false;
      const seq = ++refreshSeq;
      let snapshot;
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed || seq !== refreshSeq) return;
        snapshot = data;
        state.tasks = projectTasks(data); state.revision = data.revision; state.error = null;
        state.pausedUnconfigured = false;
        state.consecutiveErrors = 0;
        state.nextPollAt = 0;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
      } catch (error) {
        if (disposed || seq !== refreshSeq) return;
        state.error = error;
        state.pausedUnconfigured = isUnconfiguredWorkshopError(error);
        state.consecutiveErrors += 1;
        state.tasks = []; state.actions.setTasks([]); ctx.prototype.set('TASKS',[]);
        ctx.emit('workshop:unavailable',{error});
      }
      if (!disposed) {
        ctx.ui.refresh();
        renderPanel();
        if (!state.error) { state.hydrated = true; producerEvents(snapshot); }
      }
    };
    // Lane view styles live beside the shared renderer, loaded once per document.
    const doc = ctx.slots?.['p-body']?.ownerDocument;
    if (doc && !doc.querySelector('link[data-workshop-lanes]')) {
      const sheet = doc.createElement('link');
      sheet.rel = 'stylesheet'; sheet.dataset.workshopLanes = '';
      sheet.href = new URL('../../shared/workshop/lanes.css', import.meta.url).href;
      doc.head.append(sheet);
    }

    // Payload-matched chat:accepted beam after committed DOM node appears in active workshop view.
    const sent = payload => {
      if (disposed || !doc || beamLifetime.signal.aborted) return;
      const view = ctx.prototype.get('view');
      if (!isWorkshopView(view, payload) || view !== 'c0' || ctx.prototype.get('panelSub')) return;
      if (payload?.scope && (payload.scope.principal !== ctx.auth?.principal || payload.scope.profile !== ctx.auth?.profile)) return;
      if (payload && payload.target?.seat_id && payload.target.seat_id !== 'c0' && !String(payload.target.seat_id).startsWith('w') && !view.startsWith('g')) {
        return;
      }
      const dedupeKey = payload ? `beam:${payload.message_id || payload.presentation_key || payload.run_id || ''}:${payload.session_id || payload.origin_session_id || ''}` : '';
      fly(dedupeKey, () => [findCommittedMessageNode(doc, payload), findBeamTarget(doc, payload)],
        () => visibleScope() && (!payload?.scope ||
          payload.scope.principal === ctx.auth?.principal && payload.scope.profile === ctx.auth?.profile));
    };

    const unsubscribers = [
      ctx.on('shell:render-panel', renderPanel),
      ctx.on('shell:view', detail => { resetFlights(); if (!state.pausedUnconfigured || detail?.id === 'c0') void state.refresh(); }),
      ctx.on('chat:accepted', sent),
      ctx.on('workshop:changed', d => { if (d?.source === 'workshop_redo' && d?.local === true) return; void state.refresh({ manual: true }); }),
      ctx.on('workshop:events', () => { if (!state.pausedUnconfigured) void state.refresh(); }),
      ctx.on('workshop:acceptance', view => {
        if (disposed || !view?.task_id) return;
        state.acceptanceByTask.set(view.task_id, view);
        ctx.ui.refresh();
        renderPanel();
      }),
      ctx.on('workshop:delivery', view => {
        if (disposed || !view?.task_id) return;
        state.deliveryByTask.set(view.task_id, view);
        ctx.ui.refresh();
        renderPanel();
      }),
    ];
    await state.refresh();
    // Resilient polling fallback: survives transient errors with exponential backoff
    // so live host recovery restores lane projection automatically.
    let polling = false;
    const timer = setInterval(async () => {
      if (polling || disposed || state.pausedUnconfigured || doc?.visibilityState === 'hidden') return;
      if (state.nextPollAt && Date.now() < state.nextPollAt) return;
      const sub=ctx.prototype.get('panelSub'), curView=ctx.prototype.get('view');
      if ((sub && !sub.startsWith('tk:')) || (!sub && !isUnifiedConsole(ctx, curView, sub))) return;
      polling = true;
      const seq = ++refreshSeq;
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed || seq !== refreshSeq) return;
        const hadError = Boolean(state.error);
        state.error = null;
        state.pausedUnconfigured = false;
        state.consecutiveErrors = 0;
        state.nextPollAt = 0;
        if (!hadError && data?.revision === state.revision) return;
        state.tasks = projectTasks(data); state.revision = data.revision;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
        ctx.ui.refresh();
        renderPanel();
        state.hydrated = true;
        producerEvents(data);
      } catch (err) {
        if (isUnconfiguredWorkshopError(err)) {
          state.error = err;
          state.pausedUnconfigured = true;
          renderPanel();
        } else {
          state.consecutiveErrors += 1;
          const backoff = Math.min(MAX_POLL_BACKOFF_MS, POLL_MS * Math.pow(2, Math.min(3, state.consecutiveErrors)));
          state.nextPollAt = Date.now() + backoff;
        }
      } finally { polling = false; }
    }, POLL_MS);
    return () => {
      disposed = true; docForTitle?.removeEventListener('mimi:language',updateTitle); stopCopy(); beamLifetime.abort(); clearInterval(timer); unsubscribers.forEach(fn => fn());
      previous.forEach((value,key) => ctx.prototype.set(key,value));
      mounted.delete(ctx);
    };
  },
  actions: {
    'task:redo': (payload,ctx) => action('redo',payload,ctx),
    'task:collect': (payload,ctx) => action('collect',payload,ctx),
    'workshop:redo-revised': (payload,ctx) => {
      const {task, field} = revisedEditor(payload,ctx);
      const goal = field.value.trim();
      if (!goal || goal === task.spec.goal.trim()) {
        ctx.ui.toast(!goal ? say('请填写新的任务目标与思路','Enter a new goal and approach') : say('请修改思路，或选择按原任务重派','Change the approach or redo the original task'));
        field.focus();
        return;
      }
      return action('redo',{id:task.id,task_spec:{...task.spec,goal}},ctx);
    },
    'workshop:redo-cancel': (payload,ctx) => {
      const {task, editor, field} = revisedEditor(payload,ctx);
      field.value = task.spec.goal;
      editor.open = false;
    },
    'workshop:refresh': (_payload,ctx) => mounted.get(ctx).refresh({ manual: true }),
  }
};
