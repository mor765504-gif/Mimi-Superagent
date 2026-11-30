import {language} from '../../shared/i18n.js';
import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import { projectTasks, tasksHTML, taskSummary, taskSummaryEnglish, taskDetail as renderTaskDetail, taskHTML, escapeHTML } from '../../shared/workshop/tasks.js';
import { createWorkshopActions } from '../../shared/workshop/collect.js';
import { beam } from '../../shared/workshop/beam.js';

const say=(zh,en)=>language()==='en'?en:zh;
const mounted = new WeakMap();
const POLL_MS = 4000;
const MAX_POLL_BACKOFF_MS = 30000;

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
  if (!doc) return null;
  if (payload?.message_id != null) {
    const byMsgId = doc.querySelector(`#thread .mine[data-message-id="${CSS?.escape ? CSS.escape(String(payload.message_id)) : String(payload.message_id)}"]`);
    if (byMsgId) return byMsgId;
  }
  if (payload?.presentation_key) {
    const byKey = doc.querySelector(`#thread .mine[data-presentation-key="${CSS?.escape ? CSS.escape(String(payload.presentation_key)) : String(payload.presentation_key)}"]`);
    if (byKey) return byKey;
  }
  if (payload?.session_id || payload?.origin_session_id) {
    const sid = String(payload.session_id || payload.origin_session_id);
    const bySession = doc.querySelectorAll(`#thread .mine[data-session-id="${CSS?.escape ? CSS.escape(sid) : sid}"]`);
    if (bySession.length) return bySession[bySession.length - 1];
  }
  if (!payload) {
    const mine = doc.querySelectorAll('#thread .mine');
    return mine?.[mine.length - 1] || null;
  }
  return null;
}

function findBeamTarget(doc, payload) {
  if (!doc) return null;
  const seatId = payload?.target_seat || payload?.target?.seat_id;
  if (seatId && seatId !== 'c0') {
    const matchingLane = [...doc.querySelectorAll('.lanes .lane')].find(el => el.querySelector('.ls')?.textContent?.includes(seatId));
    if (matchingLane) return matchingLane.querySelector('.nd') || matchingLane;
  }
  return doc.querySelector('.lanes .lhead i');
}

export default {
  id: 'workshop_redo',
  async mount(ctx) {
    const stopCopy = mountCopy(ctx);
    const docForTitle=ctx.root?.ownerDocument;const updateTitle=()=>{const title=ctx.slots['p-title'];if(!ctx.prototype.get('panelSub')&&ctx.prototype.get('view')==='c0' && ['任务','Tasks'].includes(title?.textContent))title.textContent=say('任务','Tasks');};docForTitle?.addEventListener('mimi:language',updateTitle);
    const hostErrors=new WeakSet();
    const actionsCtx={...ctx,http:async(...args)=>{try{return await ctx.http(...args)}catch(error){if(error && typeof error==='object')hostErrors.add(error);throw error;}}};
    const state = {
      tasks:[], error:null, hostErrors, hydrated:false, consecutiveErrors:0, nextPollAt:0,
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
      } else if (!sub && view === 'c0') {
        if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = say('任务','Tasks');
        let slot=body.querySelector('[data-workshop-u18]');
        if (!slot) {slot=body.ownerDocument.createElement('section');slot.dataset.workshopU18='';body.prepend(slot);}
        slot.dataset.taskId='';
        if (state.error) {
          slot.innerHTML = `<p class="ro" role="alert">${escapeHTML(state.error.message)}</p><button data-act="workshop:refresh">${ui('重新连接任务','Reconnect tasks')}</button>`;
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
    const beamLifetime = new AbortController();
    let eventsHydrated = false;
    const beamStorage = ctx.auth?.principal && ctx.auth?.profile ? globalThis.sessionStorage : null;
    const beamSeqKey = repoId => `ui26.beam.seq.${ctx.auth?.principal ?? ''}.${ctx.auth?.profile ?? ''}.${repoId || 'default'}`;
    const readLastSeq = repoId => {
      try {
        const n = Number(beamStorage?.getItem?.(beamSeqKey(repoId)) || 0);
        return Number.isFinite(n) && n >= 0 ? n : 0;
      } catch { return 0; }
    };
    const writeLastSeq = (repoId, seq) => {
      try { beamStorage?.setItem?.(beamSeqKey(repoId), String(seq)); } catch {}
    };
    let lastBeamSeq = 0;

    function isReturnProducerEvent(ev) {
      const et = String(ev?.event_type || '');
      const st = String(ev?.payload?.payload?.state || ev?.payload?.state || '');
      if (['append_observation', 'record_evidence', 'attempt_exited', 'task_collected', 'task_accepted', 'task_delivered'].includes(et)) return true;
      return ['EXITED', 'FAILED', 'CANCELLED', 'REVIEW_READY', 'ACCEPTED', 'BLOCKED'].includes(st);
    }

    function fireProducerEventBeams(repoId, eventsList) {
      if (disposed || !doc || beamLifetime.signal.aborted || !Array.isArray(eventsList)) return;
      const storedSeq = readLastSeq(repoId);
      if (storedSeq > lastBeamSeq) lastBeamSeq = storedSeq;
      const maxSeq = eventsList.reduce((m, ev) => Math.max(m, Number(ev?.seq) || 0), 0);
      if (!eventsHydrated) {
        eventsHydrated = true;
        if (maxSeq > lastBeamSeq) {
          lastBeamSeq = maxSeq;
          writeLastSeq(repoId, lastBeamSeq);
        }
        return;
      }
      const fresh = eventsList
        .filter(ev => Number.isFinite(Number(ev?.seq)) && Number(ev.seq) > lastBeamSeq)
        .sort((a, b) => Number(a.seq) - Number(b.seq));
      if (!fresh.length) return;
      lastBeamSeq = Math.max(lastBeamSeq, maxSeq);
      writeLastSeq(repoId, lastBeamSeq);
      const view = ctx.prototype.get('view');
      if (!isWorkshopView(view)) return;
      const dispatchBeams = () => {
        if (disposed || beamLifetime.signal.aborted) return;
        const coordEl = doc.querySelector('.lanes .lhead i');
        if (!coordEl) return;
        fresh.slice(-6).forEach((ev, idx) => {
          const tid = ev?.task_id ? String(ev.task_id) : '';
          const escapedTid = tid && globalThis.CSS?.escape ? globalThis.CSS.escape(tid) : tid;
          const laneRow = escapedTid ? doc.querySelector(`.lanes .lane[data-task-id="${escapedTid}"]`) : null;
          const laneEl = laneRow?.querySelector('.nd') || laneRow || findBeamTarget(doc, ev);
          if (!laneEl || laneEl === coordEl) return;
          const returning = isReturnProducerEvent(ev);
          const fromEl = returning ? laneEl : coordEl;
          const toEl = returning ? coordEl : laneEl;
          const eventKey = ev.event_id ? `ws:${ev.event_id}` : `ws:seq:${ev.seq}`;
          beam(fromEl, toEl, idx * 90, beamLifetime.signal, { event_id: eventKey, scopeOk: true, coldLoad: false, durationMs: 950 });
        });
      };
      if (typeof doc.defaultView?.requestAnimationFrame === 'function') {
        doc.defaultView.requestAnimationFrame(() => dispatchBeams());
      } else {
        dispatchBeams();
      }
    }

    state.refresh = async () => {
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed) return;
        state.tasks = projectTasks(data); state.revision = data.revision; state.error = null;
        state.consecutiveErrors = 0;
        state.nextPollAt = 0;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
        if (Array.isArray(data.events)) {
          state._lastRefreshedEvents = data.events;
          state._lastRepoId = data.repo_id || 'default';
        }
      } catch (error) {
        if (disposed) return;
        state.error = error;
        state.consecutiveErrors += 1;
        state.tasks = []; state.actions.setTasks([]); ctx.prototype.set('TASKS',[]);
        ctx.emit('workshop:unavailable',{error});
      }
      if (!disposed) {
        ctx.ui.refresh();
        renderPanel();
        if (!state.error) {
          state.hydrated = true;
          if (Array.isArray(state._lastRefreshedEvents)) {
            fireProducerEventBeams(state._lastRepoId || 'default', state._lastRefreshedEvents);
            state._lastRefreshedEvents = null;
          }
        }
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
      if (!isWorkshopView(view, payload)) return;
      if (payload && payload.target?.seat_id && payload.target.seat_id !== 'c0' && !String(payload.target.seat_id).startsWith('w') && !view.startsWith('g')) {
        return;
      }
      const dedupeKey = payload ? `beam:${payload.message_id || payload.presentation_key || payload.run_id || ''}:${payload.session_id || payload.origin_session_id || ''}` : '';
      const tryFire = () => {
        if (disposed || beamLifetime.signal.aborted) return false;
        const fromEl = findCommittedMessageNode(doc, payload);
        const toEl = findBeamTarget(doc, payload);
        if (!fromEl || !toEl) return false;
        beam(fromEl, toEl, 0, beamLifetime.signal, { dedupeKey: dedupeKey && dedupeKey !== 'beam::' ? dedupeKey : '', scopeOk: true });
        return true;
      };
      if (tryFire()) return;
      if (typeof doc.defaultView?.MutationObserver !== 'function') return;
      const threadEl = doc.querySelector('#thread') || doc.body;
      let timer = 0;
      const obs = new doc.defaultView.MutationObserver(() => {
        if (tryFire()) {
          obs.disconnect();
          doc.defaultView?.clearTimeout?.(timer);
        }
      });
      obs.observe(threadEl, { childList: true, subtree: true, attributes: true });
      beamLifetime.signal.addEventListener('abort', () => {
        obs.disconnect();
        doc.defaultView?.clearTimeout?.(timer);
      }, { once: true });
      timer = doc.defaultView.setTimeout(() => obs.disconnect(), 1800);
    };

    const unsubscribers = [
      ctx.on('shell:render-panel', renderPanel),
      ctx.on('shell:view', () => { void state.refresh(); }),
      ctx.on('chat:accepted', sent),
      ctx.on('workshop:changed', () => { void state.refresh(); }),
      ctx.on('workshop:events', async payload => {
        if (disposed || !payload || !Array.isArray(payload.events)) return;
        const snapRev = payload.snapshot?.revision;
        if (snapRev != null && snapRev !== state.revision) {
          await state.refresh();
          if (disposed) return;
        }
        fireProducerEventBeams(payload.repo_id || state._lastRepoId || 'default', payload.events);
      }),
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
      if (polling || disposed || doc?.visibilityState === 'hidden') return;
      if (state.nextPollAt && Date.now() < state.nextPollAt) return;
      const sub=ctx.prototype.get('panelSub');
      if ((sub && !sub.startsWith('tk:')) || ctx.prototype.get('view') !== 'c0') return;
      polling = true;
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed) return;
        const hadError = Boolean(state.error);
        state.error = null;
        state.consecutiveErrors = 0;
        state.nextPollAt = 0;
        if (!hadError && data?.revision === state.revision) return;
        state.tasks = projectTasks(data); state.revision = data.revision;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
        ctx.ui.refresh();
        renderPanel();
        state.hydrated = true;
        if (Array.isArray(data.events)) {
          fireProducerEventBeams(data.repo_id || 'default', data.events);
        }
      } catch {
        state.consecutiveErrors += 1;
        const backoff = Math.min(MAX_POLL_BACKOFF_MS, POLL_MS * Math.pow(2, Math.min(3, state.consecutiveErrors)));
        state.nextPollAt = Date.now() + backoff;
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
    'workshop:refresh': (_payload,ctx) => mounted.get(ctx).refresh(),
  }
};
