import {translator} from '../../shared/i18n.js';
const copy = {
  "目标服务尚未挂载": [
    "目标服务尚未挂载",
    "Goals service is not mounted"
  ],
  "目标已不存在，请重新读取": [
    "目标已不存在，请重新读取",
    "Goal no longer exists. Read again."
  ],
  "目标已在别处更新，已读取最新内容；输入仍保留，请确认后重试。": [
    "目标已在别处更新，已读取最新内容；输入仍保留，请确认后重试。",
    "Goal changed elsewhere. Latest content loaded; your input is preserved. Review and retry."
  ],
  "目标已删除，可以在列表撤销。": [
    "目标已删除，可以在列表撤销。",
    "Goal deleted. Undo from the list."
  ],
  "目标已不存在。": [
    "目标已不存在。",
    "Goal no longer exists."
  ],
  "操作标识已被使用，请重新读取。": [
    "操作标识已被使用，请重新读取。",
    "Request key already used. Read again."
  ],
  "操作已保存，重新读取失败，请刷新确认。": [
    "操作已保存，重新读取失败，请刷新确认。",
    "Saved, but readback failed. Refresh to confirm."
  ],
  "当前身份无权使用这个会话": [
    "当前身份无权使用这个会话",
    "This identity cannot use this session."
  ],
  "目标已更新，请确认最新步骤后再推进。": [
    "目标已更新，请确认最新步骤后再推进。",
    "Goal updated. Review the latest steps before advancing."
  ],
  "尚未收到会话回执，请先到对话确认；不会自动重复提交。": [
    "尚未收到会话回执，请先到对话确认；不会自动重复提交。",
    "No session receipt yet. Check the conversation; this will not be submitted again automatically."
  ],
  "未能保存提交状态，请刷新后重试。": [
    "未能保存提交状态，请刷新后重试。",
    "Submission state could not be saved. Refresh and retry."
  ],
  "本次会话未接收目标，请稍后重试。": [
    "本次会话未接收目标，请稍后重试。",
    "The session did not accept the goal. Try again later."
  ],
  "尚未收到原生会话回执，请先到对话确认。": [
    "尚未收到原生会话回执，请先到对话确认。",
    "No native session receipt yet. Check the conversation."
  ],
  "会话回执与目标会话不一致，请到对话确认。": [
    "会话回执与目标会话不一致，请到对话确认。",
    "Receipt does not match the requested session. Check the conversation."
  ],
  "会话推进未完成，请到对话查看结果。": [
    "会话推进未完成，请到对话查看结果。",
    "Goal advance did not finish. Check the conversation for results."
  ],
  "目标已提交到对话": [
    "目标已提交到对话",
    "Goal submitted to conversation"
  ],
  "先给它起个名字": [
    "先给它起个名字",
    "Give it a name first"
  ],
  "写下要加的这一步": [
    "写下要加的这一步",
    "Write the step to add"
  ],
  "步骤已更新，请重新读取": [
    "步骤已更新，请重新读取",
    "Steps changed. Read again."
  ],
  "重新读取": [
    "重新读取",
    "Read again"
  ],
  "撤销": [
    "撤销",
    "Undo"
  ],
  "尚无步骤": [
    "尚无步骤",
    "No steps yet"
  ],
  "在推进的": [
    "在推进的",
    "Goals in progress"
  ],
  "新建": [
    "新建",
    "New"
  ],
  "想推进什么": [
    "想推进什么",
    "What would you like to work on?"
  ],
  "名字": [
    "名字",
    "Name"
  ],
  "第一步": [
    "第一步",
    "First step"
  ],
  "比如：写完方法论一章": [
    "比如：写完方法论一章",
    "For example: finish the methods chapter"
  ],
  "比如：列出要读的五篇": [
    "比如：列出要读的五篇",
    "For example: list five papers to read"
  ],
  "算了": [
    "算了",
    "Cancel"
  ],
  "建好": [
    "建好",
    "Create"
  ],
  "步骤": [
    "步骤",
    "Steps"
  ],
  "加一步": [
    "加一步",
    "Add a step"
  ],
  "加一步，回车确认": [
    "加一步，回车确认",
    "Add a step, press Enter to confirm"
  ],
  "加上": [
    "加上",
    "Add"
  ],
  "删掉": [
    "删掉",
    "Delete"
  ],
  "让秘秘推进": [
    "让秘秘推进",
    "Ask Mimi to advance"
  ],
  "收起": [
    "收起",
    "Show less"
  ]
};
copy.progress = [(d,n)=>`完成 ${d} / ${n}`,(d,n)=>`Completed ${d} / ${n}`];
copy.remaining = [n=>`还差 ${n} 步`,n=>`${n} steps remaining`];
copy.complete = ['都完成了','All complete'];
copy.deleted = [title=>`已删掉「${title}」`,title=>`Deleted “${title}”`];
copy.more = [n=>`还有 ${n} 个`,n=>`${n} more goals`];
copy.notApplied = [reason=>`操作未应用：${reason}`,reason=>`Not applied: ${reason}`];
copy.loading=['正在读取目标…','Loading goals…'];
copy.empty=['还没有目标。','No goals yet.'];
copy['目标列表返回格式有误']=['目标列表返回格式有误','Invalid goals list response'];
copy['目标操作回执格式有误']=['目标操作回执格式有误','Invalid goal mutation receipt'];
const text=translator(copy);
const errorText=value=>value && typeof value==='object' && 'reason' in value ? text('notApplied',value.reason) : text(value);
import { createGoalsAdapter, goalContext, advanceText } from './adapter.js';

const mounted = new WeakMap();
const isGoalPanel = sub => sub === 'new-goal' || sub?.startsWith('goal:');
const key = () => globalThis.crypto.randomUUID();

function state(ctx) {
  const value = mounted.get(ctx);
  if (!value) throw new Error(text("目标服务尚未挂载"));
  return value;
}
function get(ctx, name) { return ctx.prototype.get(name); }
function panel(ctx, sub) {
  ctx.prototype.set('panelSub', sub);
  ctx.prototype.call('renderPanel');
}
function escape(ctx, text) { return ctx.prototype.call('esc', String(text)); }

function advanceJournal(ctx) {
  const storage = ctx.root.ownerDocument?.defaultView?.sessionStorage;
  const storageKey = `ui26:mimi_goals:advances:${JSON.stringify([ctx.auth.principal, ctx.auth.profile])}`;
  const entries = storage ? JSON.parse(storage.getItem(storageKey) || '[]') : [];
  return {
    entries: new Map(entries),
    write(attempts) {
      if (storage) storage.setItem(storageKey, JSON.stringify([...attempts].map(([signature, attempt]) =>
        [signature, { request_key: attempt.request_key, receipt: attempt.receipt }])));
    },
  };
}

function project(ctx, goals) {
  const s = state(ctx);
  s.goals = new Map(goals.map(g => [g.goal_id, g]));
  ctx.prototype.set('GOALS', goals.filter(g => !g.deleted_at).map(g => ({
    ...g, id: g.goal_id, steps: g.steps.map(st => [st.title, st.done]),
  })));
  // A tombstone survives reload. Undo is available for every deleted goal;
  // there is no timed purge and restoring retains stable IDs/order.
  ctx.emit('goals:changed', { goals: goals.filter(g => !g.deleted_at) });
}
async function reload(ctx) {
  const s = state(ctx);
  const sequence = ++s.readSequence;
  const goals = await s.adapter.list();
  if (sequence !== s.readSequence) return;
  project(ctx, goals);
  s.error = null;
  s.loading = false;
  const sub = get(ctx, 'panelSub');
  if (sub?.startsWith('goal:') && (!s.goals.get(sub.slice(5)) || s.goals.get(sub.slice(5)).deleted_at)) {
    ctx.prototype.set('panelSub', null);
  }
  ctx.prototype.call('renderPanel');
}

function decorate(ctx, body) {
  const s = state(ctx);
  localizeGoals(ctx,body);
  body.querySelectorAll('[data-act="step"]').forEach(button => {
    const goal = s.goals.get(button.dataset.id);
    const step = goal?.steps[Number(button.dataset.i)];
    if (step) Object.assign(button.dataset, { stepId: step.step_id, version: String(goal.version), done: String(step.done) });
  });
  body.querySelectorAll('[data-act="del-goal"], [data-act="push-goal"]').forEach(button => {
    const goal = s.goals.get(button.dataset.id);
    if (goal) button.dataset.version = String(goal.version);
  });
  const form = body.querySelector('.addstep');
  if (form) {
    const goal = s.goals.get(form.dataset.goal);
    if (goal) form.dataset.version = String(goal.version);
    const input = form.querySelector('input');
    if (s.stepDrafts.has(form.dataset.goal) && input.value !== s.stepDrafts.get(form.dataset.goal)) input.value = s.stepDrafts.get(form.dataset.goal);
  }
  if (get(ctx, 'panelSub') === 'new-goal' && s.createDraft) {
    const name = body.querySelector('#g-name'), step = body.querySelector('#g-step');
    if (name && name.value !== s.createDraft.title) name.value = s.createDraft.title;
    if (step && step.value !== s.createDraft.first_step) step.value = s.createDraft.first_step;
  }
  body.querySelector('[data-goal-read-status]')?.remove();
  const hasTodayGoalsEmpty = body.textContent?.includes('暂无进行中的目标');
  if(get(ctx,'panelSub')==null && (s.loading || (!s.error && !hasTodayGoalsEmpty && ![...s.goals.values()].some(g=>!g.deleted_at)))) body.insertAdjacentHTML('beforeend',`<p class="empty-line" role="status" data-goal-read-status>${text(s.loading?'loading':'empty')}</p>`);
  body.querySelector('[data-goal-recovery]')?.remove();
  if (get(ctx, 'panelSub') == null) {
    const deleted = [...s.goals.values()].filter(g => g.deleted_at);
    if (deleted.length) body.insertAdjacentHTML('beforeend', `<div data-goal-recovery>${deleted.map(g =>
      `<div class="after">${escape(ctx,text('deleted',g.title))}<button data-act="restore-goal" data-id="${escape(ctx, g.goal_id)}" data-version="${g.version}">${text('撤销')}</button></div>`).join('')}</div>`);
  }
  body.querySelector('[data-goal-error]')?.remove();
  if (s.error) body.insertAdjacentHTML('beforeend', `<div class="err" role="status" data-goal-error>${escape(ctx, errorText(s.error))} <button data-act="goals:refresh">${text('重新读取')}</button></div>`);
  // The native ring already displays 0/0 correctly; change its text projection
  // from completed to zero progress for the zero-step imported aggregate.
  for (const goal of s.goals.values()) {
    if (goal.steps.length || goal.deleted_at) continue;
    const item = [...body.querySelectorAll('[data-act="goal"]')].find(el => el.dataset.id === goal.goal_id);
    const meta = item?.querySelector('.t > span');
    if (meta) meta.textContent = `${text('尚无步骤')} · ${goal.sub}`;
    if (get(ctx, 'panelSub') === `goal:${goal.goal_id}`) {
      const detail = body.querySelector('.d-meta');
      if (detail) detail.textContent = `${text('尚无步骤')} · ${goal.sub}`;
    }
  }
}


function localizeGoals(ctx, body) {
  const put=(selector,key,attr)=>body.querySelectorAll(selector).forEach(el=>{
    const value=text(key); if(attr){if(el.getAttribute(attr)!==value)el.setAttribute(attr,value);}
    else if(el.textContent!==value)el.textContent=value;
  });
  const sub=get(ctx,'panelSub');
  for(const [action,key] of Object.entries({'new-goal':'新建','save-goal':'建好','del-goal':'删掉','push-goal':'让秘秘推进'})) put(`[data-act="${action}"]`,key);
  if(sub==='new-goal') {
    const title=ctx.root.querySelector('#p-title'); if(title)title.textContent=text('新建');
    put('.d-title','想推进什么'); put('label[for="g-name"]','名字'); put('label[for="g-step"]','第一步');
    put('#g-name','比如：写完方法论一章','placeholder'); put('#g-step','比如：列出要读的五篇','placeholder'); put('[data-act="sub-back"]','算了');
    if(body.querySelector('#g-err')?.dataset.goalValidation) put('#g-err','先给它起个名字');
  }
  if(sub?.startsWith('goal:')) {
    put('.d-h','步骤'); put('.addstep label','加一步'); put('.addstep input','加一步，回车确认','placeholder'); put('.addstep button','加上');
    const goal=state(ctx).goals.get(sub.slice(5));
    if(goal) {const left=goal.steps.filter(st=>!st.done).length; const meta=body.querySelector('.g-top .d-meta');
      if(meta) meta.textContent=`${left?text('remaining',left):text('complete')} · ${goal.sub}`;}
    const title=ctx.root.querySelector('#p-title'); if(title)title.textContent=text('在推进的');
  }
  body.querySelectorAll('[data-act="new-goal"]').forEach(el=>{const span=el.parentElement?.classList?.contains('label')?el.parentElement.querySelector('span'):null;if(span)span.textContent=text('在推进的');});
  body.querySelectorAll('[data-act="more-goals"]').forEach(el=>{const count=[...state(ctx).goals.values()].filter(g=>!g.deleted_at).length-2;el.textContent=get(ctx,'showAllGoals')?text('收起'):text('more',count);});
  body.querySelectorAll('[data-act="goal"]').forEach(el=>{const goal=state(ctx).goals.get(el.dataset.id);const meta=el.querySelector('.t > span');if(goal && meta){const left=goal.steps.filter(st=>!st.done).length;meta.textContent=`${left?text('remaining',left):text('complete')} · ${goal.sub}`;}});
  body.querySelectorAll('.ring').forEach(el=>{const goal=state(ctx).goals.get(el.closest('[data-act="goal"]')?.dataset.id || sub?.slice(5));if(goal)el.setAttribute('aria-label',text('progress',goal.steps.filter(s=>s.done).length,goal.steps.length));});
}

function captureDrafts(ctx) {
  const s = state(ctx), body = ctx.root.querySelector('#p-body');
  const form = body?.querySelector('.addstep');
  if (form) s.stepDrafts.set(form.dataset.goal, form.querySelector('input').value);
  if (get(ctx, 'panelSub') === 'new-goal' && body?.querySelector('#g-name')) {
    s.createDraft = { title: body.querySelector('#g-name').value, first_step: body.querySelector('#g-step').value };
  }
}
function goalFor(ctx, payload) {
  const id = payload.goal_id ?? payload.id ?? payload.dataset?.goal;
  const goal = state(ctx).goals.get(id);
  if (!goal) throw new Error(text("目标已不存在，请重新读取"));
  return goal;
}
function version(payload, goal) {
  const value = payload.expected_version ?? payload.dataset?.version;
  return value == null ? goal.version : Number(value);
}
async function mutate(ctx, operation, args, onSuccess) {
  const s = state(ctx);
  captureDrafts(ctx);
  let receipt;
  try { receipt = await s.adapter.command(operation, args); }
  catch (error) { s.error = error.message; ctx.prototype.call('renderPanel'); ctx.ui.toast(text(error.message)); throw error; }
  if (!receipt.applied && receipt.reason !== 'already_set') {
    const messages = { version_conflict: '目标已在别处更新，已读取最新内容；输入仍保留，请确认后重试。',
      deleted: '目标已删除，可以在列表撤销。', not_found: '目标已不存在。', request_key_conflict: '操作标识已被使用，请重新读取。' };
    s.error = messages[receipt.reason] || {reason:receipt.reason};
    const message = s.error;
    await reload(ctx);
    s.error = message;
    ctx.prototype.call('renderPanel');
    ctx.ui.toast(errorText(message));
    return receipt;
  }
  if (receipt.goal) {
    const current = s.goals.get(receipt.goal.goal_id);
    if (!current || current.version <= receipt.goal.version) {
      const known = [...s.goals.values()].filter(g => g.goal_id !== receipt.goal.goal_id);
      known.push(receipt.goal);
      known.sort((a, b) => b.created_at?.localeCompare(a.created_at) || a.goal_id.localeCompare(b.goal_id));
      project(ctx, known);
    }
  }
  onSuccess?.(receipt);
  // Replayed receipts can be older snapshots. Always read the Core authority.
  try { await reload(ctx); }
  catch (error) {
    s.error = '操作已保存，重新读取失败，请刷新确认。';
    ctx.prototype.call('renderPanel');
    ctx.ui.toast(text(s.error));
    throw error;
  }
  return receipt;
}

async function advance(payload, ctx) {
  const s = state(ctx), snapshot = goalFor(ctx, payload);
  const view = get(ctx, 'view'); // U01 resolves this captured view to its native session.
  const requestedSession = payload.session_id ?? payload.dataset?.sessionId;
  if (requestedSession && !ctx.auth.allowed_sessions?.includes(requestedSession)) throw new Error(text("当前身份无权使用这个会话"));
  const goal = await s.adapter.get(snapshot.goal_id);
  if (goal.deleted_at || goal.version !== version(payload, snapshot)) {
    await reload(ctx);
    ctx.ui.toast(text("目标已更新，请确认最新步骤后再推进。"));
    return { applied: false, reason: 'version_conflict', goal };
  }
  const signature = JSON.stringify([view, requestedSession ?? null, goal.goal_id, goal.version]);
  const previous = s.advances.get(signature);
  if (previous) {
    if (previous.promise) return previous.promise;
    if (previous.receipt) return previous.receipt;
    throw new Error(text("尚未收到会话回执，请先到对话确认；不会自动重复提交。"));
  }
  const attempt = { request_key: key() };
  s.advances.set(signature, attempt);
  try { s.journal.write(s.advances); }
  catch (error) { s.advances.delete(signature); throw new Error(text("未能保存提交状态，请刷新后重试。"), { cause: error }); }
  attempt.promise = (async () => {
    try {
      const receipt = await ctx.dispatch('chat:send', {
        value: advanceText(goal), view, attachments: [], request_key: attempt.request_key,
        ...(requestedSession ? { session_id: requestedSession } : {}),
        source: 'mimi_goals', goal_context: goalContext(goal),
      });
      if (receipt?.accepted === false || receipt?.applied === false) {
        throw Object.assign(new Error(text("本次会话未接收目标，请稍后重试。")), { code: 'SEND_REJECTED' });
      }
      if (!receipt?.session_id || (!receipt.message_id && !receipt.run_id)) {
        throw new Error(text("尚未收到原生会话回执，请先到对话确认。"));
      }
      if (requestedSession && receipt.session_id !== requestedSession) throw new Error(text("会话回执与目标会话不一致，请到对话确认。"));
      attempt.receipt = receipt;
      s.journal.write(s.advances);
      if (['failed', 'cancelled', 'interrupted'].includes(receipt.status)) throw new Error(text("会话推进未完成，请到对话查看结果。"));
      ctx.emit('goals:advanced', { goal_id: goal.goal_id, version: goal.version, ...receipt });
      ctx.ui.toast(text("目标已提交到对话"));
      return receipt;
    } catch (error) {
      // These codes prove dispatch did not send; unknown transport outcomes stay
      // locked. Native Session POST has no claimed request-key idempotency.
      if (['FEATURE_UNAVAILABLE', 'BUSY', 'AUTH_REQUIRED', 'SEND_REJECTED'].includes(error.code)) {
        s.advances.delete(signature);
        s.journal.write(s.advances);
      }
      throw error;
    } finally { attempt.promise = null; }
  })();
  return attempt.promise;
}

export default {
  id: 'mimi_goals',
  async mount(ctx) {
    const nativePanel = get(ctx, 'mimiPanel');
    const journal = advanceJournal(ctx);
    const s = { adapter: createGoalsAdapter(ctx), goals: new Map(), stepDrafts: new Map(), readSequence: 0,
      advances: journal.entries, journal, createDraft: null, error: null, loading: true };
    mounted.set(ctx, s);
    // Fixture rendering uses the original mimiPanel function directly. Normal
    // rendering exposes shell:render-panel. Both use the same original templates.
    const wrapper = body => {
      nativePanel(body);
      if (get(ctx, 'panelSub') == null || isGoalPanel(get(ctx, 'panelSub'))) decorate(ctx, body);
    };
    ctx.prototype.set('mimiPanel', wrapper);
    const off = ctx.on('shell:render-panel', ({ view, panelSub, element }) => {
      if (!ctx.prototype.call('isMimiView')) return;
      if (isGoalPanel(panelSub)) wrapper(element);
      else if (panelSub == null) {
        // Own only the goal section; keep U03/U04/U06 sections and shell layout.
        element.querySelector('[data-mimi-goals]')?.remove();
        if (!element.querySelector('[data-act="new-goal"]')) {
          const html = ctx.prototype.call('todayHTML');
          const marker = '<div class="label"><span>在推进的</span>';
          const start = html.indexOf(marker);
          if (start !== -1) element.insertAdjacentHTML('beforeend', `<div data-mimi-goals>${html.slice(start)}</div>`);
        }
        decorate(ctx, element);
      }
    });
    const onInput = event => {
      if (event.target?.closest('.addstep') || ['g-name', 'g-step'].includes(event.target?.id)) captureDrafts(ctx);
    };
    ctx.root.addEventListener('input', onInput);
    const doc=ctx.root.ownerDocument;
    const onLanguage=()=>{const body=ctx.root.querySelector('#p-body');if(body && (get(ctx,'panelSub')==null || isGoalPanel(get(ctx,'panelSub')))) decorate(ctx,body);};
    doc?.addEventListener?.('mimi:language',onLanguage);
    const offReady = ctx.on('shell:ready', () => ctx.prototype.call('renderPanel'));
    project(ctx,[]);
    ctx.prototype.call('renderPanel');
    try { await reload(ctx); }
    catch (error) {
      project(ctx, []); // Remove prototype sample goals; never fallback to fixtures.
      s.loading=false;
      s.error = error.message;
      ctx.prototype.call('renderPanel');
      ctx.ui.toast(text(error.message));
    }
    return () => {
      doc?.removeEventListener?.('mimi:language',onLanguage);
      off(); offReady(); ctx.root.removeEventListener('input', onInput);
      if (get(ctx, 'mimiPanel') === wrapper) ctx.prototype.set('mimiPanel', nativePanel);
      mounted.delete(ctx);
    };
  },
  actions: {
    'goals:refresh': async (_, ctx) => { captureDrafts(ctx); await reload(ctx); },
    'goal': (p, ctx) => {
      const goal = goalFor(ctx, p);
      if (goal.deleted_at) throw new Error(text("目标已删除，可以在列表撤销。"));
      panel(ctx, `goal:${goal.goal_id}`);
    },
    'new-goal': (_, ctx) => panel(ctx, 'new-goal'),
    'more-goals': (_, ctx) => { ctx.prototype.set('showAllGoals', !get(ctx, 'showAllGoals')); ctx.prototype.call('renderPanel'); },
    'save-goal': async (p, ctx) => {
      const body = ctx.root.querySelector('#p-body');
      const title = (p.title ?? body.querySelector('#g-name')?.value ?? '').trim();
      const first_step = (p.first_step ?? body.querySelector('#g-step')?.value ?? '').trim();
      if (!title) {
        const error = body.querySelector('#g-err');
        if (error) { error.textContent = text('先给它起个名字'); error.dataset.goalValidation='title'; }
        body.querySelector('#g-name')?.focus();
        return { applied: false, reason: 'invalid_title' };
      }
      return mutate(ctx, 'create_goal', { title, first_step }, receipt => {
        state(ctx).createDraft = null;
        ctx.prototype.set('panelSub', `goal:${receipt.goal.goal_id}`);
      });
    },
    'goal:add-step': async (p, ctx) => {
      const goal = goalFor(ctx, p), title = String(p.title ?? p.value ?? '').trim();
      if (!title) {
        ctx.ui.toast(text("写下要加的这一步")); p.element?.querySelector('input')?.focus();
        return { applied: false, reason: 'invalid_step' };
      }
      return mutate(ctx, 'append_step', { goal_id: goal.goal_id, title, expected_version: version(p, goal) }, () => {
        state(ctx).stepDrafts.delete(goal.goal_id);
      });
    },
    'step': (p, ctx) => {
      const goal = goalFor(ctx, p), step_id = p.step_id ?? p.dataset?.stepId;
      const step = goal.steps.find(st => st.step_id === step_id);
      if (!step) throw new Error(text("步骤已更新，请重新读取"));
      const done = typeof p.done === 'boolean' ? p.done : p.dataset?.done != null ? p.dataset.done !== 'true' : !step.done;
      return mutate(ctx, 'set_step_done', { goal_id: goal.goal_id, step_id, done, expected_version: version(p, goal) });
    },
    'del-goal': (p, ctx) => {
      const goal = goalFor(ctx, p);
      return mutate(ctx, 'delete_goal', { goal_id: goal.goal_id, expected_version: version(p, goal) }, () => ctx.prototype.set('panelSub', null));
    },
    'restore-goal': (p, ctx) => {
      const goal = goalFor(ctx, p);
      return mutate(ctx, 'restore_goal', { goal_id: goal.goal_id, expected_version: version(p, goal) });
    },
    'push-goal': advance,
  },
};
