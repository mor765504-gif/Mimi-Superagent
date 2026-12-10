import {copy as ui} from './copy.js';
import { escapeHTML as e, TERMINAL } from './workers.js';
import { mapUserError } from '../i18n.js';

export const UNKNOWN = 'UNKNOWN';

export function displayOrUnknown(value) {
  if (value === null || value === undefined) return UNKNOWN;
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : UNKNOWN;
  const text = String(value).trim();
  return text ? text : UNKNOWN;
}

function finiteOrNull(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function formatClock(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return UNKNOWN;
  const d = new Date(value * 1000);
  if (Number.isNaN(d.getTime())) return UNKNOWN;
  const pad = n => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function orderTaskTree(nodes) {
  const byId = new Map(nodes.map(n => [n.task_id, n]));
  const children = new Map();
  const roots = [];
  for (const node of nodes) {
    const pid = node.parent_task_id && byId.has(node.parent_task_id) && node.parent_task_id !== node.task_id
      ? node.parent_task_id : null;
    if (pid) {
      if (!children.has(pid)) children.set(pid, []);
      children.get(pid).push(node);
    } else {
      roots.push(node);
    }
  }
  const ordered = [];
  const visited = new Set();
  function walk(node, depth) {
    if (!node || visited.has(node.task_id)) return;
    visited.add(node.task_id);
    ordered.push({...node, depth});
    for (const child of children.get(node.task_id) || []) walk(child, depth + 1);
  }
  for (const root of roots) walk(root, 0);
  for (const node of nodes) walk(node, 0);
  return ordered;
}

export function projectRuntimeConsole(snapshot, events = []) {
  if (!snapshot || typeof snapshot !== 'object') {
    return {
      available: false,
      repo_id: null,
      revision: null,
      source: null,
      observed_at: null,
      disconnect_policy: 'client_disconnect_preserves_workers',
      seat_occupancy: {occupied: null, capacity: null, resource_capacities: null, by_seat: []},
      task_tree: [],
      active_workers: [],
      waiting_takeover: [],
      failures: [],
      cancellations: [],
      queues: [],
      locks: [],
      links: {logs: [], results: []},
    };
  }
  const nativeConsole = snapshot.runtime_console && typeof snapshot.runtime_console === 'object'
    ? snapshot.runtime_console : null;
  if (nativeConsole) {
    const seatOcc = nativeConsole.seat_occupancy || {};
    return {
      available: true,
      repo_id: nativeConsole.repo_id ?? snapshot.repo_id ?? null,
      revision: Number.isInteger(nativeConsole.revision) ? nativeConsole.revision : (Number.isInteger(snapshot.revision) ? snapshot.revision : null),
      source: nativeConsole.source ?? snapshot.source ?? null,
      observed_at: finiteOrNull(nativeConsole.observed_at ?? snapshot.observed_at),
      disconnect_policy: nativeConsole.disconnect_policy || 'client_disconnect_preserves_workers',
      seat_occupancy: {
        occupied: finiteOrNull(seatOcc.occupied),
        capacity: finiteOrNull(seatOcc.capacity),
        resource_capacities: seatOcc.resource_capacities && typeof seatOcc.resource_capacities === 'object' ? seatOcc.resource_capacities : null,
        by_seat: Array.isArray(seatOcc.by_seat) ? seatOcc.by_seat : [],
      },
      task_tree: orderTaskTree(Array.isArray(nativeConsole.task_tree) ? nativeConsole.task_tree : []),
      active_workers: Array.isArray(nativeConsole.active_workers) ? nativeConsole.active_workers : [],
      waiting_takeover: Array.isArray(nativeConsole.waiting_takeover) ? nativeConsole.waiting_takeover : [],
      failures: Array.isArray(nativeConsole.failures) ? nativeConsole.failures : [],
      cancellations: Array.isArray(nativeConsole.cancellations) ? nativeConsole.cancellations : [],
      queues: Array.isArray(nativeConsole.queues) ? nativeConsole.queues : [],
      locks: Array.isArray(nativeConsole.locks) ? nativeConsole.locks : [],
      links: {
        logs: Array.isArray(nativeConsole.links?.logs) ? nativeConsole.links.logs : [],
        results: Array.isArray(nativeConsole.links?.results) ? nativeConsole.links.results : [],
      },
    };
  }

  const tasks = Array.isArray(snapshot.tasks) ? snapshot.tasks : [];
  const workers = Array.isArray(snapshot.workers) ? snapshot.workers : [];
  const attempts = Array.isArray(snapshot.attempts) ? snapshot.attempts : [];
  const claims = Array.isArray(snapshot.claims) ? snapshot.claims : [];
  const holds = Array.isArray(snapshot.holds) ? snapshot.holds : [];
  const allEvents = Array.isArray(events) && events.length ? events : (Array.isArray(snapshot.events) ? snapshot.events : []);
  const activeHolds = new Map(holds.filter(h => h?.active === true).map(h => [h.task_id, h]));
  const attemptsById = new Map(attempts.map(a => [a.attempt_id, a]));
  const workersById = new Map(workers.map(w => [w.attempt_id, w]));

  const locks = claims.map(c => {
    const worker = workersById.get(c.owner_ref);
    return {
      owner_ref: c.owner_ref ?? null,
      task_id: worker?.task_id ?? null,
      seat: worker?.seat ?? worker?.executor ?? null,
      resource: c.resource ?? c.resource_key ?? null,
      units: finiteOrNull(c.units),
      environment_id: worker?.environment_id ?? null,
      held: true,
    };
  });

  const activeWorkers = [];
  const seatCounts = new Map();
  for (const w of workers) {
    if (w.quiet !== true && !TERMINAL.has(w.state)) {
      const seatKey = w.seat || w.executor || UNKNOWN;
      seatCounts.set(seatKey, (seatCounts.get(seatKey) || 0) + 1);
      activeWorkers.push({
        attempt_id: w.attempt_id ?? null,
        task_id: w.task_id ?? null,
        parent_task_id: w.parent_task_id ?? null,
        seat: w.seat ?? w.executor ?? null,
        state: w.state ?? null,
        quiet: w.quiet ?? null,
        stop_requested: w.stop_requested === true || w.state === 'CANCEL_REQUESTED',
        admission_held: w.admission_held === true || activeHolds.has(w.task_id),
        environment_id: w.environment_id ?? null,
        node_id: w.node_id ?? null,
        window_id: w.window_id ?? null,
        model: w.model ?? null,
        activity: w.activity ?? null,
        locks: locks.filter(l => l.owner_ref === w.attempt_id),
        log_refs: Array.isArray(w.log_refs) ? w.log_refs : [],
        result_links: Array.isArray(w.result_links) ? w.result_links : (w.output_refs || []).map(ref => ({ref, attempt_id: w.attempt_id, verification: null})),
      });
    }
  }

  const rawTree = [];
  const waitingTakeover = [];
  const failures = [];
  const cancellations = [];
  const queues = [];
  const logs = [];
  const results = [];
  const seenLogs = new Set();
  const seenResults = new Set();

  for (const t of tasks) {
    const spec = t.spec || {};
    const tid = spec.task_id ?? t.task_id ?? null;
    const aid = t.current_attempt_id ?? null;
    const att = attemptsById.get(aid) || null;
    const worker = workersById.get(aid) || null;
    const holdRow = activeHolds.get(tid) || null;
    const admissionHeld = t.admission_held === true || holdRow != null;
    const holdReason = t.hold_reason ?? holdRow?.reason ?? null;
    const stopRequested = t.stop_requested === true || t.state === 'CANCEL_REQUESTED' || t.state === 'CANCELLED' || att?.state === 'CANCEL_REQUESTED' || att?.state === 'CANCELLED' || att?.state === 'STOPPING';
    const phase = att?.state ?? null;
    const seat = t.seat ?? worker?.seat ?? worker?.executor ?? att?.runner_ref ?? null;
    const envId = t.environment_id ?? worker?.environment_id ?? att?.environment_id ?? null;
    const nodeId = t.node_id ?? worker?.node_id ?? att?.node_id ?? null;
    const windowId = t.window_id ?? worker?.window_id ?? att?.window_id ?? null;
    const tEvents = allEvents.filter(ev => ev.task_id === tid || (aid && ev.attempt_id === aid));
    const lastEv = tEvents.at(-1) || null;
    const activity = t.activity ?? worker?.activity ?? (lastEv || aid ? {
      attempt_id: aid,
      phase,
      quiet: att?.quiet ?? null,
      active: Boolean(aid && att?.quiet !== true && ['RESERVED', 'BOUND', 'STARTING', 'RUNNING', 'STOPPING'].includes(phase)),
      kind: lastEv?.event_type ?? lastEv?.kind ?? null,
      tool: lastEv?.tool ?? null,
      summary: lastEv?.summary ?? null,
      observed_at: finiteOrNull(lastEv?.occurred_at ?? lastEv?.observed_at),
    } : null);
    const waitingReason = t.waiting_reason ?? worker?.waiting_reason ?? null;
    const takeover = t.takeover ?? worker?.takeover ?? (
      ['waiting_user', 'WAIT_USER', 'waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED', 'waiting_takeover', 'WAIT_TAKEOVER'].includes(waitingReason)
        ? {pending: true, kind: waitingReason, reason: waitingReason, prompt: null, attempt_id: aid}
        : null
    );
    const failure = t.failure ?? worker?.failure ?? (
      phase === 'FAILED' || (t.state === 'BLOCKED' && !admissionHeld)
        ? {kind: phase === 'FAILED' ? 'failed' : 'blocked', error: null, attempt_id: aid}
        : null
    );
    const cancellation = t.cancellation ?? worker?.cancellation ?? (
      stopRequested
        ? {stop_requested: true, confirmed: Boolean(att?.quiet === true || phase === 'CANCELLED' || t.state === 'CANCELLED'), quiet: att?.quiet ?? null, phase, reason: null, attempt_id: aid}
        : null
    );
    const queued = typeof t.queued === 'boolean' ? t.queued : Boolean(
      !stopRequested && (['PLANNED', 'READY'].includes(t.state) || admissionHeld || phase === 'RESERVED' || ['WAIT_DEPENDENCY', 'WAIT_RESOURCE', 'WAIT_HOLD', 'WAIT_ENVIRONMENT', 'WAIT_CAPABILITY'].includes(waitingReason))
    );
    const tLocks = Array.isArray(t.locks) ? t.locks : locks.filter(l => l.owner_ref === aid);
    const tLogs = Array.isArray(t.log_refs) ? t.log_refs : (Array.isArray(worker?.log_refs) ? worker.log_refs : []);
    const tResults = Array.isArray(t.result_links) ? t.result_links : (att?.result_refs || worker?.output_refs || []).map(ref => ({ref, attempt_id: aid, verification: null}));

    const node = {
      task_id: tid,
      parent_task_id: t.parent_task_id ?? null,
      child_task_ids: Array.isArray(t.child_task_ids) ? t.child_task_ids : [],
      dependencies: Array.isArray(spec.dependencies) ? spec.dependencies : [],
      goal: spec.goal ?? null,
      state: t.state ?? null,
      disposition: t.native_disposition ?? null,
      phase,
      quiet: att?.quiet ?? null,
      current_attempt_id: aid,
      seat,
      environment_id: envId,
      node_id: nodeId,
      window_id: windowId,
      waiting_reason: waitingReason,
      admission_held: admissionHeld,
      hold_reason: holdReason,
      stop_requested: stopRequested,
      activity,
      takeover,
      failure,
      cancellation,
      queued,
      locks: tLocks,
      log_refs: tLogs,
      result_links: tResults,
    };
    rawTree.push(node);
    if (takeover?.pending) waitingTakeover.push({task_id: tid, goal: node.goal, seat, environment_id: envId, node_id: nodeId, window_id: windowId, ...takeover});
    if (failure) failures.push({task_id: tid, goal: node.goal, seat, environment_id: envId, node_id: nodeId, ...failure});
    if (cancellation) cancellations.push({task_id: tid, goal: node.goal, seat, environment_id: envId, node_id: nodeId, ...cancellation});
    if (queued) queues.push({task_id: tid, goal: node.goal, seat, phase, waiting_reason: waitingReason, admission_held: admissionHeld, hold_reason: holdReason, dependencies: node.dependencies, environment_id: envId, node_id: nodeId});
    for (const ref of tLogs) {
      if (ref && !seenLogs.has(ref)) { seenLogs.add(ref); logs.push({task_id: tid, ref}); }
    }
    for (const link of tResults) {
      if (link?.ref && !seenResults.has(link.ref)) { seenResults.add(link.ref); results.push({task_id: tid, ...link}); }
    }
  }

  return {
    available: true,
    repo_id: snapshot.repo_id ?? null,
    revision: Number.isInteger(snapshot.revision) ? snapshot.revision : null,
    source: snapshot.source ?? null,
    observed_at: finiteOrNull(snapshot.observed_at),
    disconnect_policy: 'client_disconnect_preserves_workers',
    seat_occupancy: {
      occupied: activeWorkers.length,
      capacity: null,
      resource_capacities: null,
      by_seat: [...seatCounts.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([seat, occupied]) => ({seat, occupied, capacity: null})),
    },
    task_tree: orderTaskTree(rawTree),
    active_workers: activeWorkers,
    waiting_takeover: waitingTakeover,
    failures,
    cancellations,
    queues,
    locks,
    links: {logs, results},
  };
}

export function renderRuntimeConsole(snapshot, {
  open = false,
  actionMode = 'workshop',
  pending = null,
  events = [],
  unavailableReason = null,
  error = null,
} = {}) {
  const c = projectRuntimeConsole(snapshot, events);
  const actAttr = name => {
    if (actionMode === 'console') return `data-rt-act="${e(name)}"`;
    const mapped = {hold: 'hold', resume: 'workshop:resume', stop: 'wstop', inspect: 'workshop:inspect', refresh: 'workshop:refresh'};
    return `data-act="${e(mapped[name] || name)}"`;
  };
  const isBusy = targetId => {
    if (!pending) return false;
    const entry = pending instanceof Map ? pending.get(targetId) : pending[targetId];
    return ['preparing', 'sending', 'refreshing'].includes(entry?.phase);
  };
  const statusOf = targetId => {
    if (!pending) return null;
    return pending instanceof Map ? pending.get(targetId) : pending[targetId];
  };
  const occText = c.available
    ? `${displayOrUnknown(c.seat_occupancy.occupied)} / ${displayOrUnknown(c.seat_occupancy.capacity)}`
    : UNKNOWN;
  const alerts = [
    c.waiting_takeover.length ? ui(`${c.waiting_takeover.length} 待接管`, `${c.waiting_takeover.length} takeover`) : '',
    c.failures.length ? ui(`${c.failures.length} 失败`, `${c.failures.length} failed`) : '',
    c.cancellations.length ? ui(`${c.cancellations.length} 取消`, `${c.cancellations.length} cancelled`) : '',
  ].filter(Boolean).join(' · ');

  let body = '';
  if (error) {
    body += `<p class="ro rt-alert" role="alert">${e(typeof error === 'string' ? error : mapUserError(error))}</p>`;
  }
  if (!c.available) {
    body += `<div class="rt-card"><div class="rt-kv"><span><b>${ui('席位占用','Seat occupancy')}</b> ${UNKNOWN}</span><span><b>${ui('运行环境','Environment')}</b> ${UNKNOWN}</span><span><b>${ui('节点','Node')}</b> ${UNKNOWN}</span><span><b>${ui('窗口','Window')}</b> ${UNKNOWN}</span></div><p class="ro">${unavailableReason ? e(unavailableReason) : ui('运行控制台尚未连接工坊服务；缺失指标保持 UNKNOWN。','Runtime console is not connected to workshop services; missing metrics stay UNKNOWN.')}</p><button type="button" ${actAttr('refresh')}>${ui('刷新控制台','Refresh console')}</button></div>`;
  } else {
    const bySeatHTML = c.seat_occupancy.by_seat.length
      ? c.seat_occupancy.by_seat.map(s => `<span class="rt-pill">${e(displayOrUnknown(s.seat))}: ${e(displayOrUnknown(s.occupied))} / ${e(displayOrUnknown(s.capacity))}</span>`).join('')
      : `<span class="rt-pill rt-unknown">${UNKNOWN}</span>`;
    body += `<div class="rt-card" data-rt-section="seats">
      <div class="rt-head"><b>${ui('席位占用','Seat occupancy')}</b><button type="button" class="linkish" ${actAttr('refresh')}>${ui('刷新','Refresh')}</button></div>
      <div class="rt-kv"><span><b>${ui('活跃席位','Occupied')}</b> ${e(occText)}</span><span><b>${ui('排队','Queued')}</b> ${c.queues.length}</span><span><b>${ui('待接管','Waiting takeover')}</b> ${c.waiting_takeover.length}</span><span><b>${ui('失败','Failures')}</b> ${c.failures.length}</span><span><b>${ui('取消','Cancellations')}</b> ${c.cancellations.length}</span><span><b>${ui('资源锁','Locks')}</b> ${c.locks.length}</span></div>
      <div class="rt-pills">${bySeatHTML}</div>
      <p class="ro rt-policy">${ui('关闭页面或断开客户端不会终止后台 Worker；仅明确停止并收到静默回执后才会结束。','Closing this view or disconnecting never terminates background workers; only explicit stop with quiet confirmation ends them.')}</p>
    </div>`;

    const treeRows = c.task_tree.length ? c.task_tree.map(node => {
      const tid = node.task_id;
      const aid = node.current_attempt_id;
      const busy = isBusy(`task:${tid}`) || (aid ? isBusy(aid) : false);
      const pendingInfo = statusOf(`task:${tid}`) || (aid ? statusOf(aid) : null);
      const actStr = node.activity ? [node.activity.kind, node.activity.tool, node.activity.summary].filter(Boolean).join(' · ') : null;
      const lockStr = (node.locks || []).map(l => `${displayOrUnknown(l.resource)}${l.units != null ? `×${l.units}` : ''}`).join(', ');
      const stopBtn = aid
        ? `<button type="button" ${actAttr('stop')} data-id="${e(aid)}" data-task-id="${e(tid)}" data-attempt-id="${e(aid)}"${busy ? ' disabled' : ''}>${ui('停止执行','Stop task')}</button>`
        : `<button type="button" disabled title="${UNKNOWN}">${ui('停止执行','Stop task')}</button>`;
      const holdBtn = `<button type="button" ${actAttr('hold')} data-id="${e(tid)}" data-task-id="${e(tid)}"${busy ? ' disabled' : ''}>${ui('暂停准入','Hold')}</button>`;
      const resumeBtn = `<button type="button" ${actAttr('resume')} data-id="${e(tid)}" data-task-id="${e(tid)}"${busy ? ' disabled' : ''}>${ui('恢复','Resume')}</button>`;
      const linkSummary = [
        ...(node.log_refs || []).map(r => `<span class="rt-link" data-rt-log="${e(r)}">${ui('日志','Log')}: ${e(r)}</span>`),
        ...(node.result_links || []).map(l => `<span class="rt-link" data-rt-result="${e(l.ref)}">${ui('结果','Result')}: ${e(l.ref)}${l.verification ? ` (${e(l.verification)})` : ''}</span>`),
      ].join(' ');
      return `<div class="rt-node" data-rt-task="${e(tid)}" data-depth="${node.depth || 0}" style="--rt-depth:${node.depth || 0}">
        <div class="rt-node-top"><b>${e(displayOrUnknown(node.goal))}</b><span class="rt-pill">${e(displayOrUnknown(node.state))}${node.phase ? ` · ${e(node.phase)}` : ''}</span></div>
        <div class="rt-kv">
          <span><b>${ui('任务编号','Task')}</b> ${e(displayOrUnknown(tid))}</span>
          <span><b>${ui('父任务','Parent')}</b> ${e(displayOrUnknown(node.parent_task_id))}</span>
          <span><b>${ui('席位','Seat')}</b> ${e(displayOrUnknown(node.seat))}</span>
          <span><b>${ui('运行环境','Environment')}</b> ${e(displayOrUnknown(node.environment_id))}</span>
          <span><b>${ui('节点','Node')}</b> ${e(displayOrUnknown(node.node_id))}</span>
          <span><b>${ui('窗口','Window')}</b> ${e(displayOrUnknown(node.window_id))}</span>
          <span><b>${ui('实时活动','Activity')}</b> ${e(displayOrUnknown(actStr))}</span>
          <span><b>${ui('资源锁','Locks')}</b> ${lockStr ? e(lockStr) : UNKNOWN}</span>
        </div>
        ${node.takeover?.pending ? `<p class="ro rt-takeover">${ui('等待接管','Waiting takeover')}: ${e(displayOrUnknown(node.takeover.reason || node.takeover.prompt || node.takeover.kind))}</p>` : ''}
        ${node.failure ? `<p class="ro rt-fail">${ui('失败','Failure')}: ${e(displayOrUnknown(node.failure.kind))}${node.failure.error ? ` · ${e(node.failure.error)}` : ''}</p>` : ''}
        ${node.cancellation ? `<p class="ro rt-cancel">${ui('取消状态','Cancellation')}: ${node.cancellation.confirmed ? ui('静默已确认','Quiet confirmed') : ui('停止请求已记录，等待静默','Stop requested, awaiting quiet')}${node.cancellation.reason ? ` · ${e(node.cancellation.reason)}` : ''}</p>` : ''}
        ${linkSummary ? `<div class="rt-links">${linkSummary}</div>` : `<div class="rt-links"><span class="rt-unknown">${ui('日志/结果','Logs/Results')}: ${UNKNOWN}</span></div>`}
        <div class="rt-actions">${holdBtn}${resumeBtn}${stopBtn}</div>
        ${pendingInfo?.error ? `<p class="ro rt-alert" role="alert">${e(mapUserError(pendingInfo.error))}</p>` : pendingInfo?.state ? `<p class="ro" role="status">${e(pendingInfo.state)}</p>` : ''}
      </div>`;
    }).join('') : `<p class="ro">${ui('当前没有活动或已记录的任务树。','No active or recorded task tree yet.')}</p>`;
    body += `<div class="rt-card" data-rt-section="tree"><div class="rt-head"><b>${ui('任务树与实时控制','Task tree & live controls')}</b></div><div class="rt-tree">${treeRows}</div></div>`;

    const takeoverHTML = c.waiting_takeover.length
      ? c.waiting_takeover.map(item => `<li><b>${e(displayOrUnknown(item.task_id))}</b> · ${e(displayOrUnknown(item.kind))} · ${e(displayOrUnknown(item.prompt || item.reason))} · ${e(displayOrUnknown(item.environment_id))} · ${e(displayOrUnknown(item.node_id))} · ${e(displayOrUnknown(item.window_id))}</li>`).join('')
      : `<li>${ui('无待接管任务','No tasks waiting for takeover')}</li>`;
    const failureHTML = c.failures.length
      ? c.failures.map(item => `<li><b>${e(displayOrUnknown(item.task_id))}</b> · ${e(displayOrUnknown(item.kind))} · ${e(displayOrUnknown(item.error))}</li>`).join('')
      : `<li>${ui('无失败记录','No failures recorded')}</li>`;
    const cancelHTML = c.cancellations.length
      ? c.cancellations.map(item => `<li><b>${e(displayOrUnknown(item.task_id))}</b> · ${item.confirmed ? ui('静默已确认','Quiet confirmed') : ui('等待静默','Awaiting quiet')} · ${e(displayOrUnknown(item.reason))}</li>`).join('')
      : `<li>${ui('无取消记录','No cancellations recorded')}</li>`;
    const queueHTML = c.queues.length
      ? c.queues.map(item => `<li><b>${e(displayOrUnknown(item.task_id))}</b> · ${e(displayOrUnknown(item.waiting_reason || (item.admission_held ? 'WAIT_HOLD' : item.phase)))} · deps ${item.dependencies?.length ? e(item.dependencies.join(', ')) : '0'}</li>`).join('')
      : `<li>${ui('队列为空','Queue is empty')}</li>`;
    const lockHTML = c.locks.length
      ? c.locks.map(l => `<li><b>${e(displayOrUnknown(l.resource))}</b> × ${e(displayOrUnknown(l.units))} · ${ui('执行方','Assignee')} ${e(displayOrUnknown(l.owner_ref))} · ${ui('任务','Task')} ${e(displayOrUnknown(l.task_id))} · ${e(displayOrUnknown(l.environment_id))}</li>`).join('')
      : `<li>${ui('无占用中的资源锁','No active resource locks')}</li>`;
    const linksHTML = (c.links.logs.length || c.links.results.length)
      ? [
          ...c.links.logs.map(l => `<li>${ui('日志','Log')} · ${e(displayOrUnknown(l.task_id))} · <code>${e(l.ref)}</code></li>`),
          ...c.links.results.map(r => `<li>${ui('结果','Result')} · ${e(displayOrUnknown(r.task_id))} · <code>${e(r.ref)}</code> · ${e(displayOrUnknown(r.verification))}</li>`),
        ].join('')
      : `<li>${UNKNOWN}</li>`;

    body += `<div class="rt-grid">
      <div class="rt-card" data-rt-section="takeover"><b>${ui('等待接管','Waiting takeover')}</b><ul class="rt-list">${takeoverHTML}</ul></div>
      <div class="rt-card" data-rt-section="failures"><b>${ui('失败','Failures')}</b><ul class="rt-list">${failureHTML}</ul></div>
      <div class="rt-card" data-rt-section="cancellations"><b>${ui('取消','Cancellations')}</b><ul class="rt-list">${cancelHTML}</ul></div>
      <div class="rt-card" data-rt-section="queues"><b>${ui('队列','Queues')}</b><ul class="rt-list">${queueHTML}</ul></div>
      <div class="rt-card" data-rt-section="locks"><b>${ui('资源锁','Resource locks')}</b><ul class="rt-list">${lockHTML}</ul></div>
      <div class="rt-card" data-rt-section="links"><b>${ui('日志与结果入口','Log & result links')}</b><ul class="rt-list">${linksHTML}</ul></div>
    </div>`;
    body += `<p class="ro">${ui('来源','Source')} ${e(displayOrUnknown(c.source))} · ${ui('版本','Version')} ${e(displayOrUnknown(c.revision))} · ${ui('观察于','Observed at')} ${e(formatClock(c.observed_at))}</p>`;
  }

  return `<details class="rt-console" data-runtime-console${open ? ' open' : ''}>
    <summary class="rt-console-summary"><b>${ui('运行控制台','Runtime Console')}</b><span class="rt-summary-meta">${ui('席位','Seats')} ${e(occText)}${alerts ? ` · ${alerts}` : ''}</span></summary>
    <div class="rt-console-body">${body}</div>
  </details>`;
}

export function overview(snapshot) {
  if (!snapshot) return null;
  const workers = snapshot.workers || [];
  const consoleData = projectRuntimeConsole(snapshot);
  return {running: workers.filter(w => w.state === 'RUNNING' && !w.stop_requested && !w.quiet).length,
    cancelling: workers.filter(w => (w.state === 'CANCEL_REQUESTED' || w.stop_requested) && !w.quiet).length,
    unknown: workers.filter(w => w.state === 'UNKNOWN').length,
    terminal: workers.filter(w => w.quiet===true || TERMINAL.has(w.state)).length,
    claims: snapshot.claims.length, held: snapshot.tasks?.filter(t=>t.admission_held===true).length ?? null,
    seats_occupied: consoleData.seat_occupancy.occupied,
    seats_capacity: consoleData.seat_occupancy.capacity,
    waiting_takeover: consoleData.waiting_takeover.length,
    failed: consoleData.failures.length,
    queued: consoleData.queues.length,
    locks_count: consoleData.locks.length,
    observed_at: snapshot.observed_at, source: snapshot.source, revision: snapshot.revision};
}
export function overviewHTML(snapshot, options = {}) {
  const m = overview(snapshot);
  const statusParts = [
    ui(`${m.running} 个在跑`, `${m.running} running`),
    ui(`${m.cancelling} 个待确认`, `${m.cancelling} stop pending`),
    ui(`${m.terminal} 个已确认`, `${m.terminal} confirmed`),
  ];
  if (m.unknown > 0) statusParts.push(ui(`${m.unknown} 个待核查`, `${m.unknown} unverified`));
  const seatCopy = m.seats_capacity == null
    ? ui(`占用 ${m.seats_occupied} 席（按需分配）`, `${m.seats_occupied} seats active (on-demand)`)
    : ui(`席位 ${m.seats_occupied}/${m.seats_capacity}`, `Seats ${m.seats_occupied}/${m.seats_capacity}`);
  return `<div class="d-h">${ui('工坊运行概览','Workshop overview')}</div><p class="wlead">${statusParts.join(' · ')}</p>
    <p class="ro">${ui(`${m.claims} 项资源占用 · ${m.held ?? 0} 个暂挂`,`${m.claims} resource claims · ${m.held ?? 0} on hold`)} · ${seatCopy} · r${m.revision}</p>
    <p class="ro">${ui('更新于','Updated')} ${e(formatClock(m.observed_at))}</p>
    ${renderRuntimeConsole(snapshot, {open: options.consoleOpen === true, actionMode: 'workshop', pending: options.pending, events: options.events})}`;
}
