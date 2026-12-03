import {copy as ui} from './copy.js';
import { resolveWanziStateFromTaskStatus } from './workers.js';
export { resolveWanziStateFromTaskStatus };
// Projection only: no fixed stage numbers or browser lifecycle transitions.
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const esc = escapeHTML;
const clock = value => value == null ? '' : new Date(value * 1000).toLocaleString();
// Lane rows show a short time: hh:mm today, otherwise month-day.
const shortClock = value => {
  if (value == null) return '';
  const d = new Date(value * 1000), now = new Date(), two = n => String(n).padStart(2, '0');
  return d.toDateString() === now.toDateString() ? `${two(d.getHours())}:${two(d.getMinutes())}` : `${two(d.getMonth() + 1)}-${two(d.getDate())}`;
};

export function projectTasks(snapshot) {
  if (!snapshot || !Array.isArray(snapshot.tasks) || !Array.isArray(snapshot.attempts) ||
      !Array.isArray(snapshot.events) || !Number.isInteger(snapshot.revision)) {
    throw new Error('Invalid authoritative workshop snapshot');
  }
  const childMap = new Map();
  for (const task of snapshot.tasks) {
    const pid = task.parent_task_id;
    const tid = task.spec?.task_id;
    if (pid && tid && pid !== tid) {
      if (!childMap.has(pid)) childMap.set(pid, []);
      childMap.get(pid).push(tid);
    }
  }
  return snapshot.tasks.map(task => {
    const spec = task.spec;
    const attempts = snapshot.attempts.filter(a => a.task_id === spec.task_id);
    const attempt = attempts.find(a => a.attempt_id === task.current_attempt_id);
    const childIds = Array.isArray(task.child_task_ids) && task.child_task_ids.length
      ? task.child_task_ids : (childMap.get(spec.task_id) ?? []);
    const seatId = task.seat_id ?? task.seat ?? attempt?.seat_id ?? attempt?.runner_ref ?? null;
    const agentId = task.agent_id ?? attempt?.agent_id ?? attempt?.runner_ref ?? seatId ?? null;
    const agentName = task.agent_name ?? task.seat_name ?? attempt?.agent_name ?? seatId ?? null;
    return { ...task, id: spec.task_id, task_id: spec.task_id, name: spec.goal, owner: attempt?.runner_ref ?? '',
      parent_task_id: task.parent_task_id ?? null,
      child_task_ids: childIds,
      seat_id: seatId,
      agent_id: agentId,
      agent_name: agentName,
      model: task.model ?? attempt?.model ?? null,
      wanziState: resolveWanziStateFromTaskStatus(task, attempt),
      seat: task.seat ?? attempt?.runner_ref ?? null,
      environment_id: task.environment_id ?? attempt?.environment_id ?? null,
      node_id: task.node_id ?? attempt?.node_id ?? null,
      window_id: task.window_id ?? attempt?.window_id ?? null,
      locks: Array.isArray(task.locks) ? task.locks : (snapshot.claims ?? []).filter(c => c.owner_ref === task.current_attempt_id),
      activity: task.activity ?? attempt?.activity ?? null,
      takeover: task.takeover ?? null,
      failure: task.failure ?? null,
      cancellation: task.cancellation ?? null,
      acceptance: task.acceptance ?? null,
      delivery: task.delivery ?? null,
      queued: typeof task.queued === 'boolean' ? task.queued : false,
      log_refs: Array.isArray(task.log_refs) ? task.log_refs : [...new Set(attempts.flatMap(a => a.log_refs ?? []))],
      result_links: Array.isArray(task.result_links) ? task.result_links : [],
      attempt_id: task.current_attempt_id, attempt, attempts, dependencies: spec.dependencies ?? [],
      revision: snapshot.revision, events: snapshot.events.filter(e => e.task_id === spec.task_id)
        .sort((a,b) => a.seq - b.seq),
      links: (snapshot.links ?? []).filter(l => l.source_task_id === spec.task_id || l.task_id === spec.task_id),
      arts: [...new Set(attempts.flatMap(a => a.result_refs ?? []))] };
  });
}

// Lane view: one thin line per task under a 总控 trunk. laneOf only reads the
// authoritative task state, current attempt state, and real acceptance/delivery
// receipts at render time; never a client-side transition or faked green delivery.
const LANE_NODES = ['派出', '运行中', 'worker 完成', '已收结果', '已验收', '已交付'];
const LANE_NODES_EN=['Dispatched','Running','Worker completed','Collected','Accepted','Delivered'];
const LAST = LANE_NODES.length - 1;

function hasVerifiedAcceptance(t, acc) {
  return Boolean(acc && acc.accepted === true && acc.state === 'ACCEPTED');
}

function hasVerifiedDelivery(del) {
  return Boolean(
    del && del.state === 'SUCCEEDED' && del.desired_version &&
    del.observed_version === del.desired_version &&
    Array.isArray(del.result_refs) && del.result_refs.length > 0
  );
}

// at: index of the furthest node reached (-1 = not dispatched yet).
// kind: run (flowing toward the next node), wait (worker exited, result not
// collected), bad (needs a decision), queue, hold, done.
// NATIVE_SATISFIED never skips to node 4/5; ACCEPTED stops at node 4 unless
// a real NativeDelivery receipt confirms node 5 (已交付).
export function laneOf(t, { acceptance = null, delivery = null } = {}) {
  const a = t.attempt?.state, reached = a === 'EXITED' ? 2 : t.attempt ? 1 : 0;
  const acc = acceptance ?? t.acceptance ?? null;
  const del = delivery ?? t.delivery ?? null;

  if(t.state?.startsWith('NATIVE_')) {
    const quiet=t.attempt?.quiet===true, at=quiet?2:t.attempt?1:-1;
    if(t.stop_requested)return {at,kind:'hold',label:quiet?'停止请求已记录，静默已确认':'停止请求已记录，等待静默'};
    if(t.admission_held)return {at,kind:'hold',label:t.attempt && !quiet?'暂停新尝试，当前尝试继续':'暂停新尝试'};
    if(t.state==='NATIVE_SATISFIED') {
      if (hasVerifiedDelivery(del)) return {at: 5, kind: 'done', label: '已交付'};
      if (hasVerifiedAcceptance(t, acc)) {
        if (del && ['FAILED','DENIED','BLOCKED','STALE'].includes(del.state)) return {at: 4, kind: 'bad', label: '交付受阻'};
        if (del && ['RUNNING','ACCEPTED'].includes(del.state)) return {at: 4, kind: 'run', label: '正在交付'};
        if (del?.state === 'UNKNOWN') return {at: 4, kind: 'wait', label: '交付结果待核实'};
        return {at: 4, kind: 'done', label: '已验收'};
      }
      if (acc && ['FAILED','FAIL','REJECTED','DENIED','STALE','BLOCKED'].includes(acc.state)) {
        return {at: 3, kind: 'bad', label: '验收未通过'};
      }
      if (acc?.state === 'RUNNING') return {at: 3, kind: 'run', label: '已收结果，等验收'};
      return {at: 2, kind: 'wait', label: '原生结果已验证'};
    }
    if(a==='RUNNING')return {at:1,kind:'run',label:'在做'};
    if(a==='TERMINAL' && !quiet)return {at:1,kind:'wait',label:'等待静默确认'};
    if(t.waiting_reason)return {at,kind:'bad',label:'等待处理'};
    return {at,kind:'queue',label:'待派出'};
  }
  switch (t.state) {
    case 'PLANNED': return {at: -1, kind: 'queue', label: '排队，等依赖'};
    case 'READY': return {at: -1, kind: 'queue', label: '待派出'};
    case 'RUNNING':
      if (a === 'RESERVED' || a === 'STARTING') return {at: 0, kind: 'run', label: '刚派出，正在启动'};
      if (a === 'RUNNING') return {at: 1, kind: 'run', label: '在做'};
      if (a === 'EXITED') return {at: 2, kind: 'wait', label: '写完了，等总控收结果'};
      if (a === 'FAILED') return {at: 1, kind: 'bad', label: 'worker 失败了，收结果后可重派'};
      if (a === 'CANCEL_REQUESTED') return {at: 1, kind: 'hold', label: '正在停止 worker'};
      if (a === 'CANCELLED') return {at: 1, kind: 'hold', label: '已停止'};
      return {at: 1, kind: 'bad', label: '进程状态不明，正在核实'};
    case 'REVIEW_READY':
      if (acc?.state === 'RUNNING') return {at: 3, kind: 'run', label: '正在只读验收'};
      if (acc && ['FAILED','FAIL','REJECTED','DENIED','STALE','BLOCKED'].includes(acc.state)) return {at: 3, kind: 'bad', label: '验收未通过'};
      return {at: 3, kind: 'run', label: '已收结果，等验收'};
    case 'INTEGRATION_READY': return {at: 3, kind: 'run', label: '验收检查已过，正在记录'};
    case 'ACCEPTED': {
      if (hasVerifiedDelivery(del)) return {at: 5, kind: 'done', label: '已交付'};
      if (del && ['FAILED','DENIED','BLOCKED','STALE'].includes(del.state)) return {at: 4, kind: 'bad', label: '交付受阻'};
      if (del && ['RUNNING','ACCEPTED'].includes(del.state)) return {at: 4, kind: 'run', label: '正在交付'};
      if (del?.state === 'UNKNOWN') return {at: 4, kind: 'wait', label: '交付结果待核实'};
      return {at: 4, kind: 'done', label: '已验收'};
    }
    case 'BLOCKED': return {at: reached, kind: 'bad', label: '卡住了，等你定要不要重派'};
    case 'CANCEL_REQUESTED': return {at: reached, kind: 'hold', label: '正在停止'};
    case 'CANCELLED': return {at: reached, kind: 'hold', label: '已停止'};
    default: return {at: -1, kind: 'queue', label: t.state};
  }
}

const LANE_LABEL_EN={'排队，等依赖':'Queued for dependencies','待派出':'Ready to dispatch','刚派出，正在启动':'Dispatched, starting','在做':'In progress','写完了，等总控收结果':'Completed, awaiting collection','worker 失败了，收结果后可重派':'Worker failed; collect the result before redo','正在停止 worker':'Stopping worker','进程状态不明，正在核实':'Process state unknown; checking','已收结果，等验收':'Collected, awaiting acceptance','正在只读验收':'Read-only acceptance running','验收未通过':'Acceptance failed','验收检查已过，正在记录':'Acceptance checks passed; recording','已验收':'Accepted','正在交付':'Delivering','交付受阻':'Delivery blocked','交付结果待核实':'Delivery status unknown','已交付':'Delivered','卡住了，等你定要不要重派':'Blocked, awaiting a redo decision','正在停止':'Stopping','已停止':'Stopped'};
Object.assign(LANE_LABEL_EN,{'停止请求已记录，静默已确认':'Stop requested; quiet confirmed','停止请求已记录，等待静默':'Stop requested; awaiting quiet','暂停新尝试，当前尝试继续':'New attempts held; current attempt continues','暂停新尝试':'New attempts held','原生结果已验证':'Native result verified','等待静默确认':'Awaiting quiet','等待处理':'Waiting for action'});
export function taskSummaryEnglish(tasks, opts = {}){const count=k=>tasks.filter(t=>laneOf(t, optsForTask(t, opts)).kind===k).length;return `${tasks.length} tasks: ${[['bad','awaiting decision'],['wait','awaiting collection'],['run','in progress'],['queue','queued'],['hold','on hold'],['done','accepted']].filter(([k])=>count(k)).map(([k,label])=>`${count(k)} ${label}`).join(', ')}`;}

// Composite-scoped laneSeen prevents cross-window/group/session/attempt animation leakage.
const laneSeen = new Map(), hydratedScopes = new Set(), FRESH_MS = 1200;

export function laneKeyOf(t, { scope = 'default', groupId = '', sessionId = '' } = {}) {
  const tid = t?.id ?? t?.spec?.task_id ?? '';
  const aid = t?.attempt_id ?? t?.current_attempt_id ?? t?.attempt?.attempt_id ?? '';
  return `${scope}:${groupId}:${sessionId}:${tid}:${aid}`;
}

export function resetLaneTracking(scope = null) {
  if (!scope) {
    laneSeen.clear();
    hydratedScopes.clear();
    return;
  }
  const prefix = `${scope}:`;
  for (const k of [...laneSeen.keys()]) {
    if (k.startsWith(prefix)) laneSeen.delete(k);
  }
  for (const s of [...hydratedScopes]) {
    if (s === scope || s.startsWith(prefix)) hydratedScopes.delete(s);
  }
}

function optsForTask(t, opts = {}) {
  return {
    acceptance: opts.acceptanceByTask?.get?.(t.id) ?? opts.acceptanceByTask?.[t.id] ?? null,
    delivery: opts.deliveryByTask?.get?.(t.id) ?? opts.deliveryByTask?.[t.id] ?? null,
  };
}

function laneTrack(t, lane, ctxOpts = {}) {
  const scope = ctxOpts.scope || 'default';
  const groupId = ctxOpts.groupId || '';
  const sessionId = ctxOpts.sessionId || '';
  const scopeTag = `${scope}:${groupId}:${sessionId}`;
  const isColdHydration = ctxOpts.coldLoad === true || (ctxOpts.coldLoad !== false && !hydratedScopes.has(scopeTag) && laneSeen.size === 0);
  const key = laneKeyOf(t, { scope, groupId, sessionId });
  const at = lane.at, now = performance.now();
  let r = laneSeen.get(key);
  if (!r) {
    const canBorn = !isColdHydration && hydratedScopes.has(scopeTag);
    r = {at, from: null, t: now, born: canBorn ? now : null};
    laneSeen.set(key, r);
  } else if (at !== r.at) {
    r = {at, from: at > r.at ? r.at : null, t: now, born: r.born};
    laneSeen.set(key, r);
  }
  const age = now - r.t, live = r.from != null && age < FRESH_MS;
  const fresh = i => live && i > r.from && i <= at ? ` fresh" style="--ld:${-Math.round(age)}ms` : '';
  const k = lane.kind;
  let h = '';
  for (let i = 0; i <= LAST; i++) {
    if (i) {
      const c = i <= at ? 'done' + fresh(i) : i === at + 1 ? ({run: 'flow', wait: 'gap', bad: 'bad'}[k] ?? '') : '';
      h += `<i class="sg ${c}"></i>`;
    }
    let c = '', okStage = '';
    if (k === 'done' && i === at) { c = 'ok'; okStage = at === 5 ? 'delivered' : 'accepted'; }
    else if (i < at) c = 'done';
    else if (i === at) c = ({run: 'now', done: 'done', hold: 'done'}[k] ?? k);
    const isOk = c === 'ok';
    const stageAttr = okStage ? ` data-ok-stage="${okStage}"` : '';
    h += `<i class="nd ${c}${fresh(i)}"${stageAttr} title="${LANE_NODES[i]}" data-workshop-title-zh="${LANE_NODES[i]}" data-workshop-title-en="${LANE_NODES_EN[i]}">${isOk ? '<svg viewBox="0 0 8 8"><path d="M1.6 4.2l1.6 1.6 3.2-3.4" fill="none" stroke="var(--sheet)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>' : ''}</i>`;
  }
  const bornAge = r.born == null ? Infinity : now - r.born;
  return {key, html: h, born: bornAge < FRESH_MS ? ` style="--bd:${-Math.round(bornAge)}ms" data-born="1"` : ''};
}

export function taskStateMeta(t, lane, when = '') {
  const statusLabel = lane?.label ? (LANE_LABEL_EN[lane.label] ? ui(lane.label, LANE_LABEL_EN[lane.label]) : esc(lane.label)) : '—';
  const owner = t?.owner ? String(t.owner).trim() : '';
  const time = when ? String(when).trim() : '';
  return {
    statusText: statusLabel || '—',
    ownerText: owner || '—',
    timeText: time || '—',
  };
}

export function tasksHTML(tasks, opts = {}) {
  const {localizeEmpty=false, scope='default', groupId='', sessionId=''} = opts;
  if (!tasks.length) return localizeEmpty?`<p class="ro">${ui('没有任务记录。','No task records.')}</p>`:'<p class="ro">没有任务记录。</p>';
  const scopeTag = `${scope}:${groupId}:${sessionId}`;
  // Preserve stable trunk/creation order so status updates never cause rows to jump.
  const lanes = tasks.map(t => ({t, lane: laneOf(t, optsForTask(t, opts))}));
  const row = ({t, lane}) => {
    const trk = laneTrack(t, lane, opts);
    const when = shortClock(t.events.at(-1)?.occurred_at ?? t.events.at(-1)?.observed_at);
    const meta = taskStateMeta(t, lane, when);
    const retryNote = (t.attempts?.length > 1 || t.links?.length > 0)
      ? ` · ${ui(`第${t.attempts?.length || 2}次尝试`, `Attempt ${t.attempts?.length || 2}`)}`
      : '';
    const taskName = t.name || t.id || '—';
    const actionsHTML = `<span class="lane-actions" role="group" aria-label="${esc(`${taskName} 操作`)}" data-workshop-aria-zh="${esc(`${taskName} 操作`)}" data-workshop-aria-en="${esc(`${taskName} actions`)}"><button type="button" class="lane-act" data-act="tdetail" data-id="${esc(t.id)}" aria-label="${esc(`详情：${taskName}`)}" data-workshop-aria-zh="${esc(`详情：${taskName}`)}" data-workshop-aria-en="${esc(`Details: ${taskName}`)}">${ui('详情','Details')}</button><button type="button" class="lane-act" data-act="task" data-v="redo" data-id="${esc(t.id)}" aria-label="${esc(`重派：${taskName}`)}" data-workshop-aria-zh="${esc(`重派：${taskName}`)}" data-workshop-aria-en="${esc(`Redo: ${taskName}`)}">${ui('重派','Redo')}</button><button type="button" class="lane-act" data-act="hold" data-id="${esc(t.id)}" aria-label="${esc(`暂挂：${taskName}`)}" data-workshop-aria-zh="${esc(`暂挂：${taskName}`)}" data-workshop-aria-en="${esc(`Hold: ${taskName}`)}">${ui('暂挂','Hold')}</button><button type="button" class="lane-act" data-act="wstop" data-id="${esc(t.id)}" data-attempt-id="${esc(t.attempt_id || '')}" aria-label="${esc(`停止：${taskName}`)}" data-workshop-aria-zh="${esc(`停止：${taskName}`)}" data-workshop-aria-en="${esc(`Stop: ${taskName}`)}">${ui('停止','Stop')}</button></span>`;
    return `<div class="lane st-${lane.kind}"${trk.born} role="button" tabindex="0" data-act="tdetail" data-id="${esc(t.id)}" data-lane-key="${esc(trk.key)}" data-task-id="${esc(t.id)}" data-attempt-id="${esc(t.attempt_id || '')}" data-stage-at="${lane.at}" data-stage-kind="${esc(lane.kind)}" title="${esc(t.state)}${t.attempt ? ' · ' + esc(t.attempt.state) : ''}" aria-label="${esc(taskName)}：${esc(lane.label)} · ${esc(meta.ownerText)} · ${esc(meta.timeText)}" data-workshop-aria-zh="${esc(taskName)}：${esc(lane.label)}（${esc(t.state)}）" data-workshop-aria-en="${esc(taskName)}: ${esc(LANE_LABEL_EN[lane.label]||lane.label)} (${esc(t.state)})"><svg class="fork" viewBox="0 0 26 20" aria-hidden="true"><path d="M7.25 0C7.25 7 9 10 16 10H26"/></svg><span class="lt"><b>${esc(taskName)}</b><time data-task-time>${esc(meta.timeText)}</time></span><span class="ls"><span class="ls-meta"><span class="ls-status" data-task-status>${meta.statusText}</span> · <span class="ls-owner" data-task-owner>${esc(meta.ownerText)}</span> · <span class="ls-time">${esc(meta.timeText)}</span>${retryNote}</span>${actionsHTML}</span><span class="trk" aria-hidden="true">${trk.html}</span></div>`;
  };
  const out = `<div class="lanes" data-lane-scope="${esc(scopeTag)}"><div class="lhead"><i></i><b>${ui('总控','Coordinator')}</b><span>${ui(`派出 ${lanes.filter(x => x.lane.at >= 0).length} 包`,`Dispatched ${lanes.filter(x => x.lane.at >= 0).length} tasks`)}</span></div>${lanes.map(row).join('')}</div>` +
    `<div class="llegend"><span><i style="background:var(--lane-run, #5C7CF6)"></i>${ui('在做','In progress')}</span><span><i style="background:var(--lane-wait, #E08A1E)"></i>${ui('写完没人收','Awaiting collection')}</span><span><i style="background:var(--lane-bad, var(--bad))"></i>${ui('卡住','Blocked')}</span><span><i style="background:var(--lane-ok, var(--ok))"></i>${ui('已验收 / 已交付','Accepted / Delivered')}</span></div>`;
  hydratedScopes.add(scopeTag);
  return out;
}

export function taskSummary(tasks, opts = {}) {
  const n = kind => tasks.filter(t => laneOf(t, optsForTask(t, opts)).kind === kind).length;
  const parts = [[n('bad'), '包等你定'], [n('wait'), '包写完没人收'], [n('run'), '包在做'],
    [n('queue'), '包排队'], [n('hold'), '包已停'], [n('done'), '包已收口']].filter(([count]) => count);
  return `${tasks.length} 包：${parts.map(([count, text]) => `${count} ${text}`).join('，')}`;
}

export function taskDetail(t, redoIntent = null) {
  const results = t.attempts.map(a => `<div class="d-h">${esc(a.attempt_id)} · generation ${esc(a.generation)} · ${esc(a.state)}</div><p class="d-p">${a.process_ref?esc(`PID ${a.process_ref.pid} · ${a.process_ref.start_token}`):ui('尚无进程身份','No process identity yet')}</p><div class="arts">${(a.result_refs ?? []).map(r => `<span class="artchip" style="max-width:100%;height:auto;min-height:32px;overflow-wrap:anywhere">${esc(r)}</span>`).join('')}</div>`).join('');
  const timeline = t.events.map(e => `<li class="done" style="height:auto;min-height:38px;align-items:flex-start;padding:8px 0"><i style="margin-top:6px"></i><span style="min-width:0;overflow-wrap:anywhere">${esc(e.event_type)}${e.payload?.payload?.state ? ` → ${esc(e.payload.payload.state)}` : ''} · #${esc(e.seq)}${e.attempt_id ? ` · ${esc(e.attempt_id)}` : ''}<time style="display:block">${esc(clock(e.occurred_at ?? e.observed_at))}${e.occurred_at == null ? ui('（记录时间）',' (recorded time)') : ''}</time></span></li>`).join('');
  const links = t.links.map(l => `<p class="d-p">${esc(l.source_task_id)} / ${esc(l.old_attempt_id)} → ${esc(l.task_id)} / ${l.attempt_id?esc(l.attempt_id):ui('等待新尝试','Awaiting new attempt')}${l.linked ? ` <button data-act="tdetail" data-id="${esc(t.id === l.task_id ? l.source_task_id : l.task_id)}">${t.id === l.task_id ? ui('查看原任务','View original task') : ui('查看新任务','View new task')}</button>` : ''}</p>`).join('');
  const editor = `<details data-redo-editor${redoIntent?.task_spec ? ' open' : ''}><summary class="d-h">${ui('换思路重派','Redo with a revised approach')}</summary><label class="d-p" style="display:block">${ui('新的任务目标与思路','New goal and approach')}<textarea data-redo-goal rows="5" style="display:block;width:100%;box-sizing:border-box;margin-top:8px;padding:12px;border:1px solid var(--line);border-radius:16px;background:var(--mist);resize:vertical">${esc(redoIntent?.task_spec?.goal ?? t.spec.goal)}</textarea></label><p class="ro">${ui('保留原任务的依赖、范围和验收条件，以新思路创建关联任务；旧尝试和证据仍可查看。','Create a linked task with the revised approach, retaining the dependencies, scope and acceptance criteria. Previous attempts and evidence remain available.')}</p><div class="three two"><button data-act="workshop:redo-cancel" data-id="${esc(t.id)}">${ui('取消编辑','Cancel editing')}</button><button class="primary" data-act="workshop:redo-revised" data-id="${esc(t.id)}">${redoIntent?.task_spec ? ui('继续查询','Continue checking') : ui('确认重派','Confirm redo')}</button></div></details>`;
  const business=t.stop_requested?ui('停止请求已记录','Stop requested'):t.state==='NATIVE_SATISFIED'?ui('原生结果已验证','Native result verified'):t.state==='NATIVE_OPEN'?ui('任务未完成','Task open'):t.state==='NATIVE_CANCELLED'?ui('任务取消意图已记录','Cancellation intent recorded'):esc(t.state);
  const unk = value => (value == null || value === '') ? 'UNKNOWN' : esc(value);
  const actText = t.activity ? [t.activity.kind, t.activity.tool, t.activity.summary].filter(Boolean).join(' · ') : null;
  const locksText = (t.locks ?? []).map(l => `${l.resource ?? l.resource_key ?? 'UNKNOWN'}${l.units != null ? `×${l.units}` : ''}`).join(', ');
  const envBlock = `<div class="rt-kv"><span><b>${ui('父任务','Parent')}</b> ${unk(t.parent_task_id)}</span><span><b>${ui('子任务','Children')}</b> ${t.child_task_ids?.length ? esc(t.child_task_ids.join(', ')) : 'UNKNOWN'}</span><span><b>${ui('席位','Seat')}</b> ${unk(t.seat || t.owner)}</span><span><b>environment_id</b> ${unk(t.environment_id)}</span><span><b>node_id</b> ${unk(t.node_id)}</span><span><b>window</b> ${unk(t.window_id)}</span><span><b>${ui('活动','Activity')}</b> ${unk(actText)}</span><span><b>${ui('资源锁','Locks')}</b> ${locksText ? esc(locksText) : 'UNKNOWN'}</span></div>`;
  const takeoverBlock = t.takeover?.pending ? `<p class="ro" role="status">${ui('等待人工接管：','Waiting for takeover: ')}${unk(t.takeover.reason || t.takeover.prompt || t.takeover.kind)}</p>` : '';
  const logBlock = `<div class="d-h">${ui('日志与结果入口','Logs and result links')}</div><p class="d-p">${(t.log_refs?.length ? t.log_refs.map(r => `<span class="artchip">${esc(r)}</span>`).join(' ') : 'UNKNOWN')}</p>`;
  return `<div class="d-meta" style="margin-top:4px">${esc(t.id)} · ${esc(t.owner)}</div><div class="d-title">${business}</div>${envBlock}${takeoverBlock}<div class="three two tdec"><button data-act="task" data-id="${esc(t.id)}" data-v="collect">${ui('收结果','Collect result')}</button><button class="primary" data-act="task" data-id="${esc(t.id)}" data-v="redo">${redoIntent ? ui('继续查询重派','Continue checking redo') : ui('按原任务重派','Redo original task')}</button></div><p class="ro">${ui('旧尝试确认退出并释放资源后，才会启动新尝试。','A new attempt starts only after the previous attempt is confirmed exited and resources are released.')}</p>${editor}<div class="d-h">${ui('依赖','Dependencies')}</div><p class="d-p">${t.dependencies.length?esc(t.dependencies.join('，')):ui('无执行依赖','No execution dependencies')}</p>${logBlock}<div class="d-h">${ui('经过','Timeline')}</div><ol class="tl">${timeline}</ol>${results}${links}`;
}

export function taskHTML(t) {
  return `<div class="task"><div class="top"><b>${esc(t.name)}</b><span class="model">${esc(t.owner)}</span></div><p class="d-p">${esc(t.state)} · ${t.attempt_id?esc(t.attempt_id):ui('尚无尝试','No attempt yet')}</p></div>`;
}
