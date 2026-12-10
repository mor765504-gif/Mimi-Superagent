import {updateCopy} from '../../shared/i18n.js';
import {ui, status} from './copy.js';
import {BASE, createSchedule} from '../../shared/tracking/schedule.js';
import {esc, localTime, todayHTML, scheduleHTML, moveHTML} from './view.js';
const instances = new WeakMap();
const current = ctx => { const value = instances.get(ctx); if (!value) throw new Error('Today feature is not mounted'); return value; };
const data = p => p.dataset || p.element?.dataset || {};
const id = p => p.id ?? data(p).id;

export async function mount(ctx) {
  const state = {model:{}, allTasks:false, allGoals:false, schedule:null, calendar:null, error:null, request:0, disposed:false, drafts:{}, pending:new Set()};
  const schedule = createSchedule(ctx.http, ctx.emit);
  const previous = {todayHTML:ctx.prototype.get('todayHTML'), renderPanel:ctx.prototype.get('renderPanel')};
  const body = () => ctx.slots?.['p-body'] || ctx.root.querySelector('#p-body');
  const isMimi = () => ctx.prototype.call('isMimiView');
  function paint(copyOnly = false) {
    if (state.disposed || !isMimi()) return;
    const sub = ctx.prototype.get('panelSub');
    if (sub && !sub.startsWith('today:')) return;
    if (!sub && ctx.prototype.get('isMimiVmOnlyRightRail')?.()) {
      body()?.replaceChildren?.();
      return;
    }
    const target = body();
    if (!target) return;
    let html = todayHTML(state.model, state, ctx.prototype.get('ring'));
    const displayError=state.receiptError ? (state.receiptError.conflicts ? ui('日程重叠：')+state.receiptError.conflicts.join('、') : ui('未应用')) : state.error;
    if (sub === 'today:schedule') html = scheduleHTML(state.schedule, state.calendar, displayError,state.model.timezone);
    else if (sub === 'today:move') html = (displayError ? `<p class="err" role="alert">${esc(displayError)}</p>` : '') + moveHTML(state.move.task_id, state.move.from_date);
    else if (sub === 'today:detail') html = state.detail.render();
    if (sub) {
      if (copyOnly) { const owned=target.querySelector('[data-today-panel]'); if (!owned || !updateCopy(owned,html)) return; }
      else target.innerHTML=`<div data-today-panel>${html}</div>`;
    } else if (copyOnly) { if (!updateCopy(target,html)) return; }
    else target.innerHTML=html;
    for (const form of copyOnly ? [] : target.querySelectorAll?.('form[data-today-form]') || []) {
      const draft = state.drafts[form.dataset.todayForm];
      if (draft) for (const [name,value] of Object.entries(draft)) {
        const input = form.elements.namedItem(name);
        if (input) input.value = value;
      }
    }
    if (copyOnly) for (const option of target.querySelectorAll?.('select[name=kind] option') || []) option.textContent=ui(option.value==='FIXED'?'固定':'半固定');
    const title = ctx.slots?.['p-title'] || ctx.root.querySelector('#p-title');
    if (title) title.textContent = sub ? ui('日程与摘要') : ui('今天');
    const back = ctx.slots?.['sub-back'] || ctx.root.querySelector('#sub-back');
    if (back) back.hidden = !sub;
    ctx.slots?.panel?.classList.toggle('in-detail', !!sub);
  }
  function render() { ctx.prototype.call('renderPanel'); }
  async function refresh() {
    const request = ++state.request;
    try {
      const model = await ctx.http(`${BASE}/today`);
      if (!state.disposed && request === state.request) {
        state.model = model;
        if (ctx.prototype.get('panelSub') === 'today:detail') ctx.prototype.set('panelSub',null);
        render();
      }
      return model;
    } catch (error) {
      if (!state.disposed && request === state.request) {
        state.model = {tasks:{status:'unavailable',error:error.message}, waiting:{status:'unavailable',error:error.message}, schedule:{status:'unavailable',error:error.message}, feed:{status:'unavailable',error:error.message},goals:{status:'unavailable',error:error.message},morning:{status:'unavailable',error:error.message}};
        render();
      }
      throw error;
    }
  }
  function open(sub) { ctx.prototype.set('panelSub', sub); render(); ctx.prototype.call('showPanelWide'); }
  async function readSchedule() {
    state.error = null; state.receiptError=null;
    try { state.schedule = await schedule.read(); }
    catch(error) { state.schedule = {status:'unavailable',error:error.message}; state.error=error.message; throw error; }
    finally { render(); }
  }
  async function command(name, payload) {
    let result;
    try {
      result = await schedule.command(name, payload);
      const receipt = result.data || {};
      let receiptError = receipt.applied === false ? receipt.reason || ui('未应用') : null;
      if (receipt.conflicts?.length) receiptError = ui('日程重叠：') + receipt.conflicts.map(c => c.title || c.event_id).join('、');
      ctx.ui.toast(receiptError || ui('Core 已返回操作回执'));
      await Promise.all([refresh(), readSchedule()]);
      state.receiptError=receipt.conflicts?.length ? {conflicts:receipt.conflicts.map(c=>c.title || c.event_id)} : receipt.applied === false && !receipt.reason ? {} : null;
      state.error = state.receiptError ? null : receiptError;
      render();
      return result;
    } catch (error) { state.receiptError=null; state.error = error.message; render(); throw error; }
  }
  const instance = {state, schedule, refresh, open, render, readSchedule, command};
  instances.set(ctx, instance);
  ctx.prototype.set('todayHTML', () => todayHTML(state.model,state,ctx.prototype.get('ring')));
  const wrapped = (...args) => { const value = previous.renderPanel(...args); paint(); return value; };
  ctx.prototype.set('renderPanel',wrapped);
  const unsubs = ['tasks:changed','waiting:changed','goals:changed','feed:changed','routines:changed'].map(event => ctx.on(event, () => { void refresh().catch(error => ctx.ui.toast(error.message)); }));
  unsubs.push(ctx.on('shell:view', ({id}) => { if(id==='mimi') void refresh().catch(error=>ctx.ui.toast(error.message)); }));
  unsubs.push(ctx.on('chat:session', ({view}) => { if(view==='mimi') void refresh().catch(error=>ctx.ui.toast(error.message)); }));
  unsubs.push(ctx.on('domain:receipt', receipt => {
    if (['tasks','waiting','goals','feed','jobs'].includes(receipt?.domain)) void refresh().catch(error => ctx.ui.toast(error.message));
  }));
  const submit = async event => {
    const form = event.target.closest?.('form[data-today-form]');
    if (!form || !ctx.root.contains(form)) return;
    event.preventDefault(); event.stopPropagation();
    const operation = form.dataset.todayForm;
    if (state.pending.has(operation)) return;
    const payload = Object.fromEntries(new FormData(form));
    state.drafts[operation] = {...payload};
    if (payload.horizon_days) payload.horizon_days = Number(payload.horizon_days);
    if (form.dataset.todayForm === 'record_event') {
      const signature = JSON.stringify(payload);
      if (state.recordAttempt?.signature !== signature) state.recordAttempt={signature,key:crypto.randomUUID()};
      payload.request_key = state.recordAttempt.key;
    }
    state.pending.add(operation);
    form.dataset.busy = 'true';
    try {
      const receipt = await command(form.dataset.todayForm,payload);
      if (receipt.data?.applied || receipt.data?.reason === 'already_recorded') {
        delete state.drafts[operation];
        if (operation === 'record_event') state.recordAttempt=null;
      }
    } catch(error) { ctx.ui.toast(error.message); }
    finally { state.pending.delete(operation); form.dataset.busy = 'false'; }
  };
  ctx.root.addEventListener('submit',submit,true);
  const doc=ctx.root.ownerDocument, onLanguage=()=>paint(true);
  doc?.addEventListener?.('mimi:language',onLanguage);
  // A failed initial read leaves a visible unavailable panel, with refresh enabled.
  await refresh().catch(error => ctx.ui.toast(error.message));
  return () => {
    doc?.removeEventListener?.('mimi:language',onLanguage);
    state.disposed=true; ++state.request; unsubs.forEach(fn=>fn());
    ctx.root.removeEventListener('submit',submit,true);
    if (ctx.prototype.get('renderPanel') === wrapped) ctx.prototype.set('renderPanel',previous.renderPanel);
    ctx.prototype.set('todayHTML',previous.todayHTML);
    instances.delete(ctx);
  };
}

export const actions = {
  'today-refresh': (_,ctx) => current(ctx).refresh(),
  'today-more-tasks': (_,ctx) => { const x=current(ctx); x.state.allTasks=!x.state.allTasks; x.render(); },
  'today-more-goals': (_,ctx) => { const x=current(ctx); x.state.allGoals=!x.state.allGoals; x.render(); },
  'today-schedule': async (_,ctx) => { const x=current(ctx); x.open('today:schedule'); return x.readSchedule(); },
  'today-record': (p,ctx) => current(ctx).command('record_event',p.args?.[0] || p.value),
  'today-plan': (p,ctx) => current(ctx).command('plan_schedule',p.args?.[0] || p.value || {}),
  'today-move': (p,ctx) => current(ctx).command('move_day_plan',p.args?.[0] || p.value),
  'today-confirm': (p,ctx) => current(ctx).command('confirm_event',{event_id:id(p), expected_version:Number(data(p).version)}),
  'today-cancel': (p,ctx) => current(ctx).command('cancel_event',{event_id:id(p), expected_version:Number(data(p).version)}),
  'today-move-form': (p,ctx) => { const x=current(ctx); x.state.move={task_id:id(p),from_date:data(p).date}; x.open('today:move'); },
  'today-calendar-read': async (_,ctx) => { const x=current(ctx); try { x.state.calendar=await x.schedule.calendar(); x.state.error=null; } catch(e) {x.state.calendar={status:'unavailable',error:e.message}; throw e;} finally {x.render();} },
  'today-calendar-reconcile': async (_,ctx) => { const x=current(ctx); try { x.state.calendar=await x.schedule.reconcile(); x.state.error=null; } catch(e) {x.state.calendar={status:'unavailable',error:e.message}; throw e;} finally {x.render();} },
  'today-open': (p,ctx) => {
    const x=current(ctx), kind=data(p).kind, itemId=id(p), m=x.state.model;
    const rows = kind === 'task' ? ['overdue','today'].flatMap(k=>m.tasks?.[k] || []) : kind === 'waiting' ? ['overdue','quiet','received'].flatMap(k=>m.waiting?.[k] || []) : kind === 'event' ? [...(m.schedule?.today_commitments || []),...(x.state.schedule?.data?.commitments || [])] : kind === 'day_plan' ? [...(m.schedule?.today_work || []),...Object.values(x.state.schedule?.data?.day_plans || {}).flat(),...(x.state.schedule?.data?.unfinished_yesterday || [])] : kind === 'job' ? [m.morning?.job] : [];
    const key={task:'task_id',waiting:'waiting_id',event:'event_id',day_plan:'plan_id',job:'id'}[kind];
    const item=rows.find(r=>r && String(r[key] ?? r.job_id)===String(itemId));
    if (!item) throw new Error(ui('该事项已变化，请刷新摘要'));
    ctx.emit('today:navigate',{kind,id:itemId,item});
    const fields={job:['schedule','timezone','enabled','next_run_at','last_output'],task:['status','due_at'],waiting:['status','expect_by'],event:['status','starts_at','ends_at'],day_plan:['status','plan_date','minutes']}[kind];
    const names={status:'状态',due_at:'截止',expect_by:'期待回复',starts_at:'开始',ends_at:'结束',plan_date:'计划日期',minutes:'分钟预算',schedule:'排程',timezone:'时区',enabled:'启用',next_run_at:'下次运行',last_output:'早报'};
    x.state.detail={render:()=>`<div class="d-title" data-domain="${esc(kind)}" data-id="${esc(itemId)}">${esc(item.title || item.subject || item.name || ui('早报'))}</div>${fields.map(f=>`<p class="d-p">${ui(names[f])}: ${esc(item[f] == null ? 'unknown' : typeof item[f] === 'object' ? JSON.stringify(item[f]) : f === 'status' ? status(item[f]) : ['starts_at','ends_at','due_at','expect_by'].includes(f) ? localTime(item[f],m.timezone) : item[f])}</p>`).join('')}${kind==='task'?`<button class="primary" data-act="track" data-id="task:${esc(itemId)}" data-version="${esc(item.version)}">${ui("完成任务")}</button>`:''}${['event','day_plan'].includes(kind)?ui('<button class="linkish" data-act="today-schedule">管理日程与每日计划</button>'):''}`};
    x.open('today:detail');
  },
};
export default {id:'mimi_today_brief',mount,actions};
