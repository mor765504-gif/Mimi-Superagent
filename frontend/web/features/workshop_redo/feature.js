import {mountCopy, copy as ui} from '../../shared/workshop/copy.js';
import { projectTasks, tasksHTML, taskSummary, taskSummaryEnglish, taskDetail as renderTaskDetail, taskHTML, escapeHTML } from '../../shared/workshop/tasks.js';
import { createWorkshopActions } from '../../shared/workshop/collect.js';
import { beam } from '../../shared/workshop/beam.js';

const mounted = new WeakMap();
const POLL_MS = 4000;
async function action(kind, payload, ctx) {
  const state = mounted.get(ctx);
  if (!state) throw new Error('工坊任务模块尚未挂载');
  let result;
  try { result = await state.actions.run(kind, payload); }
  catch (error) { await state.refresh(); throw error; }
  ctx.ui.toast(result.status === 'started' ? `已启动 ${result.linked ? `关联任务 ${result.task_id} · ` : ''}${result.attempt_id}` :
    result.status === 'collected' ? `结果已收集 · ${result.task_state}` :
    result.status === 'unknown' ? '启动回执未确认，续查同一次尝试' : '等待旧尝试退出核验，可继续查询');
  await state.refresh();
  return result;
}

function revisedEditor(payload, ctx) {
  const state = mounted.get(ctx);
  const task = state?.tasks.find(t => t.id === payload.id);
  const editor = payload.element?.closest('[data-redo-editor]');
  const field = editor?.querySelector('[data-redo-goal]');
  if (!task || !field) throw new Error('请在任务详情中编辑新思路');
  return {task, editor, field};
}

export default {
  id: 'workshop_redo',
  async mount(ctx) {
    const stopCopy = mountCopy(ctx);
    const state = {tasks:[], error:null, actions:createWorkshopActions(ctx)};
    mounted.set(ctx, state);
    const taskDetail = task => renderTaskDetail(task, state.actions.pendingRedo(task.id));
    const renderers = {tasksHTML, taskSummary, taskDetail, taskHTML};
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
        body.innerHTML = taskDetail(task);
      } else if (!sub && view === 'c0') {
        if (ctx.slots['p-title']) ctx.slots['p-title'].textContent = '任务';
        body.innerHTML = state.error ? `<p class="ro" role="alert">${escapeHTML(state.error.message)}</p><button data-act="workshop:refresh">${ui('重新连接任务','Reconnect tasks')}</button>` : `<p class="wlead">${ui(taskSummary(state.tasks),taskSummaryEnglish(state.tasks))}</p>${tasksHTML(state.tasks)}`;
      }
    }
    let disposed = false;
    const beamLifetime = new AbortController();
    state.refresh = async () => {
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed) return;
        state.tasks = projectTasks(data); state.revision = data.revision; state.error = null;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
      } catch (error) {
        if (disposed) return;
        state.error = error;
        state.tasks = []; state.actions.setTasks([]); ctx.prototype.set('TASKS',[]);
        ctx.emit('workshop:unavailable',{error});
      }
      if (!disposed) { ctx.ui.refresh(); renderPanel(); }
    };
    // Lane view styles live beside the shared renderer, loaded once per document.
    const doc = ctx.slots?.['p-body']?.ownerDocument;
    if (doc && !doc.querySelector('link[data-workshop-lanes]')) {
      const sheet = doc.createElement('link');
      sheet.rel = 'stylesheet'; sheet.dataset.workshopLanes = '';
      sheet.href = new URL('../../shared/workshop/lanes.css', import.meta.url).href;
      doc.head.append(sheet);
    }
    // Once the host has accepted a message, light travels from it to the 总控 node.
    const sent = () => {
      const mine = doc?.querySelectorAll('#thread .mine');
      beam(mine?.[mine.length - 1], doc?.querySelector('.lanes .lhead i'), 0, beamLifetime.signal);
    };
    const unsubscribers = [ctx.on('shell:render-panel',renderPanel),
      ctx.on('shell:view',() => { void state.refresh(); }),
      ctx.on('chat:accepted',sent)];
    await state.refresh();
    // Keep the lanes moving with the host: re-read the snapshot while the task list is
    // on screen and redraw only when its revision changed. Never while a task detail
    // (and its redo editor) is open, so typing is not interrupted.
    let polling = false;
    const timer = setInterval(async () => {
      if (polling || disposed || doc?.visibilityState === 'hidden' || state.error) return;
      if (ctx.prototype.get('panelSub') || ctx.prototype.get('view') !== 'c0') return;
      polling = true;
      try {
        const data = await ctx.http('/api/features/workshop_redo/tasks');
        if (disposed || data?.revision === state.revision) return;
        state.tasks = projectTasks(data); state.revision = data.revision;
        state.actions.setTasks(state.tasks);
        ctx.prototype.set('TASKS',state.tasks);
        renderPanel();
      } catch { /* the next explicit refresh reports the error */ } finally { polling = false; }
    }, POLL_MS);
    return () => {
      disposed = true; stopCopy(); beamLifetime.abort(); clearInterval(timer); unsubscribers.forEach(fn => fn());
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
        ctx.ui.toast(!goal ? '请填写新的任务目标与思路' : '请修改思路，或选择按原任务重派');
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
