import {copy as ui} from './copy.js';
// Read projection only. IDs are native attempt/task IDs, never array indexes.
export const TERMINAL = new Set(['EXITED', 'FAILED', 'CANCELLED', 'SUPERSEDED']);
export const LABELS = Object.freeze({RESERVED: '已预留', STARTING: '启动中', RUNNING: '在跑',
  CANCEL_REQUESTED: 'CANCEL_REQUESTED · 等待退出确认', CANCELLED: '已停 · 退出已确认',
  EXITED: '已退出', FAILED: '失败 · 退出已确认', UNKNOWN: 'UNKNOWN · 仍占资源', SUPERSEDED: '已替代'});
const LABEL_EN={RESERVED:'Reserved',STARTING:'Starting',RUNNING:'Running',CANCEL_REQUESTED:'CANCEL_REQUESTED · awaiting exit confirmation',CANCELLED:'Stopped · exit confirmed',EXITED:'Exited',FAILED:'Failed · exit confirmed',UNKNOWN:'UNKNOWN · resources still claimed',SUPERSEDED:'Superseded'};
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, x =>
  ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[x]));

const WAIT_AUTH_REASONS = new Set([
  'waiting_auth', 'wait_auth', 'auth_required', 'routine_auth_required',
  'waiting_user', 'wait_user', 'waiting_takeover', 'wait_takeover',
]);
const BLOCKED_WAIT_REASONS = new Set([
  'wait_capability', 'wait_environment', 'wait_provider', 'wait_input',
  'reconciling', 'unknown', 'deadline_exceeded', 'result_verification_failed',
  'acceptance_failed', 'effect_class_blocks_auto_retry',
]);

/**
 * Resolve a canonical Wanzi expression state (`idle | thinking | running | done | blocked | wait_auth | sleeping`)
 * from a canonical multi-agent status, backend `mimi_orchestration` state, or task/worker record.
 * Enforces contract §2.3 fail-closed rules: UNKNOWN, RECONCILING, and TERMINAL with quiet=false
 * never map to `idle` or `done`.
 */
export function resolveWanziStateFromTaskStatus(taskOrStatus, attempt = null) {
  if (typeof taskOrStatus === 'string') {
    const token = taskOrStatus.trim();
    const lower = token.toLowerCase();
    const upper = token.toUpperCase();
    if (lower === 'idle' || upper === 'PLANNED' || upper === 'READY' || upper === 'RESERVED') return 'idle';
    if (lower === 'thinking' || upper === 'BOUND' || upper === 'STARTING') return 'thinking';
    if (lower === 'running' || upper === 'RUNNING' || upper === 'AWAITING_QUIET' || upper === 'NATIVE_AWAITING_QUIET' || upper === 'REVIEW_READY' || upper === 'INTEGRATION_READY' || upper === 'NATIVE_OPEN') return 'running';
    if (lower === 'done' || lower === 'completed' || upper === 'SATISFIED' || upper === 'NATIVE_SATISFIED' || upper === 'ACCEPTED' || upper === 'EXITED' || upper === 'SUCCEEDED') return 'done';
    if (lower === 'wait_auth' || lower === 'waiting_user' || WAIT_AUTH_REASONS.has(lower)) return 'wait_auth';
    if (lower === 'sleeping' || lower === 'cancelled' || lower === 'canceled' || upper === 'CANCEL_REQUESTED' || upper === 'STOPPING' || upper === 'CANCELLED' || upper === 'NATIVE_CANCELLED' || upper === 'WAIT_HOLD' || upper === 'DEFERRED_QUIET_HOURS') return 'sleeping';
    if (lower === 'blocked' || lower === 'failed' || upper === 'FAILED' || upper === 'FAILED_ACCEPTANCE' || upper === 'BLOCKED' || upper === 'NATIVE_FAILED' || upper === 'RECONCILING' || upper === 'UNKNOWN' || upper === 'NATIVE_UNKNOWN') return 'blocked';
    return 'blocked';
  }
  if (!taskOrStatus || typeof taskOrStatus !== 'object') return 'idle';

  const rec = taskOrStatus;
  const att = attempt && typeof attempt === 'object' ? attempt : (rec.attempt && typeof rec.attempt === 'object' ? rec.attempt : null);
  const waitReason = String(rec.waiting_reason ?? att?.waiting_reason ?? rec.repair_needed?.kind ?? '').trim().toLowerCase();
  const stopReq = Boolean(rec.stop_requested || att?.stop_requested);
  const held = Boolean(rec.admission_held || att?.admission_held);
  const quiet = rec.quiet ?? att?.quiet;
  const phase = String(att?.state ?? att?.phase ?? rec.phase ?? rec.state ?? '').trim().toUpperCase();
  const disp = String(rec.disposition ?? rec.state ?? '').trim().toUpperCase();
  const rawStatus = String(rec.status ?? '').trim().toLowerCase();

  if (rec.takeover?.pending || WAIT_AUTH_REASONS.has(waitReason) || rawStatus === 'wait_auth' || rawStatus === 'waiting_user') {
    return 'wait_auth';
  }
  if (stopReq || held || ['STOPPING', 'CANCEL_REQUESTED', 'CANCELLED', 'NATIVE_CANCELLED', 'WAIT_HOLD', 'DEFERRED_QUIET_HOURS'].includes(phase) || ['CANCELLED', 'NATIVE_CANCELLED'].includes(disp) || rawStatus === 'cancelled' || rawStatus === 'sleeping' || waitReason === 'wait_hold') {
    return 'sleeping';
  }
  if (phase === 'UNKNOWN' || phase === 'RECONCILING' || disp === 'UNKNOWN' || disp === 'NATIVE_UNKNOWN' || disp === 'RECONCILING' || BLOCKED_WAIT_REASONS.has(waitReason)) {
    return 'blocked';
  }
  if (phase === 'FAILED' || disp === 'FAILED' || disp === 'FAILED_ACCEPTANCE' || disp === 'NATIVE_FAILED' || disp === 'BLOCKED' || rawStatus === 'blocked' || rawStatus === 'failed') {
    return 'blocked';
  }
  if (phase === 'AWAITING_QUIET' || disp === 'NATIVE_AWAITING_QUIET' || (phase === 'TERMINAL' && quiet === false)) {
    return 'running';
  }
  if (disp === 'SATISFIED' || disp === 'NATIVE_SATISFIED' || disp === 'ACCEPTED' || (phase === 'EXITED' && quiet !== false) || (phase === 'TERMINAL' && quiet === true) || rawStatus === 'done' || rawStatus === 'completed') {
    return 'done';
  }
  if (phase === 'RUNNING' || rawStatus === 'running') return 'running';
  if (['BOUND', 'STARTING'].includes(phase) || rawStatus === 'thinking') return 'thinking';
  if (phase === 'RESERVED') return att || rec.current_attempt_id ? 'thinking' : 'idle';
  if (disp === 'PLANNED' || disp === 'READY' || (disp === 'OPEN' && !att) || (disp === 'NATIVE_OPEN' && !att) || rawStatus === 'idle') {
    return 'idle';
  }
  return 'idle';
}

export function projectWorkers(snapshot) {
  const tasksById = new Map((snapshot?.tasks || []).map(t => [t.spec?.task_id ?? t.task_id, t]));
  return (snapshot.workers || []).map(w => {
    const task = tasksById.get(w.task_id);
    const taskId = w.task_id ?? task?.spec?.task_id ?? task?.task_id ?? null;
    const attemptId = w.attempt_id ?? task?.current_attempt_id ?? null;
    const seatId = w.seat_id ?? w.seat ?? w.execution_profile_ref ?? w.executor ?? task?.seat_id ?? task?.seat ?? w.runner_ref ?? null;
    const agentId = w.agent_id ?? w.runtime ?? task?.agent_id ?? seatId ?? null;
    const agentName = w.agent_name ?? w.seat_name ?? task?.agent_name ?? seatId ?? null;
    return {...w, id: w.attempt_id, pkg: w.task_id,
      task_id: taskId,
      attempt_id: attemptId,
      seat_id: seatId,
      agent_id: agentId,
      agent_name: agentName,
      parent_task_id: w.parent_task_id ?? task?.parent_task_id ?? null,
      seat: w.seat ?? w.executor ?? task?.seat ?? null,
      environment_id: w.environment_id ?? task?.environment_id ?? null,
      node_id: w.node_id ?? task?.node_id ?? null,
      window_id: w.window_id ?? task?.window_id ?? null,
      activity: w.activity ?? task?.activity ?? null,
      takeover: w.takeover ?? task?.takeover ?? null,
      failure: w.failure ?? task?.failure ?? null,
      cancellation: w.cancellation ?? task?.cancellation ?? null,
      locks: Array.isArray(w.locks) ? w.locks : (Array.isArray(w.claims) ? w.claims : []),
      log_refs: Array.isArray(w.log_refs) ? w.log_refs : (Array.isArray(task?.log_refs) ? task.log_refs : []),
      result_links: Array.isArray(w.result_links) ? w.result_links : (Array.isArray(task?.result_links) ? task.result_links : []),
      waiting_reason: w.waiting_reason ?? task?.waiting_reason ?? null,
      admission_held: w.admission_held ?? task?.admission_held ?? false,
      hold_reason: w.hold_reason ?? task?.hold_reason ?? null,
      model: w.model ?? '模型未知', model_missing: w.model == null, t: new Date(w.observed_at * 1000).toLocaleString(),
      wanziState: resolveWanziStateFromTaskStatus(w, task),
      st: (w.state === 'FAILED' || w.state === 'BLOCKED' || Boolean(w.failure ?? task?.failure) ||
          (!w.stop_requested && w.state !== 'CANCEL_REQUESTED' && BLOCKED_WAIT_REASONS.has(String(w.waiting_reason ?? task?.waiting_reason ?? '').trim().toLowerCase())))
        ? 'stuck'
        : w.quiet === true ? 'done'
        : w.stop_requested || w.state === 'CANCEL_REQUESTED' ? 'cancel'
        : w.state === 'TERMINAL' ? 'wait'
        : w.state === 'RUNNING' ? 'run'
        : TERMINAL.has(w.state) ? 'done'
        : 'unknown',
      what: w.stop_requested ? (w.quiet===true?'停止请求已记录 · 静默已确认':'停止请求已记录 · 等待静默确认') : w.state==='TERMINAL' ? (w.quiet===true?'静默已确认':'终止结果已见，等待静默确认') : LABELS[w.state] ?? w.state};
  });
}
export function workerDetail(worker, snapshot, pending, events = []) {
  const e = escapeHTML, id = e(worker.attempt_id), task = e(worker.task_id);
  const unk = value => (value == null || value === '') ? 'UNKNOWN' : e(value);
  const busy = ['sending', 'refreshing'].includes(pending?.phase);
  const label = pending?.phase === 'sending' ? '请求中…' :
    pending?.state==='STOP_REQUESTED' || worker.stop_requested ? (worker.quiet===true?'停止请求已记录 · 静默已确认':'停止请求已记录 · 等待静默确认') :
    worker.state==='TERMINAL' ? (worker.quiet===true?'静默已确认':'终止结果已见，等待静默确认') :
    worker.state === 'UNKNOWN' || pending?.state === 'UNKNOWN' ? LABELS.UNKNOWN :
    pending?.state === 'CANCEL_REQUESTED' && !TERMINAL.has(worker.state) ? LABELS.CANCEL_REQUESTED :
    LABELS[worker.state] ?? worker.state;
  const button = (act, text, english) => `<button data-act="${act}" data-id="${id}" data-task-id="${task}"${busy ? ' disabled' : ''}>${ui(text,english)}</button>`;
  const taskBtn = (act, text, english) => `<button data-act="${act}" data-id="${task}" data-task-id="${task}"${busy ? ' disabled' : ''}>${ui(text,english)}</button>`;
  const actText = worker.activity ? [worker.activity.kind, worker.activity.tool, worker.activity.summary].filter(Boolean).join(' · ') : null;
  const locksText = (worker.locks?.length ? worker.locks : worker.claims || []).map(l => `${l.resource ?? l.resource_key ?? 'UNKNOWN'}${l.units != null ? `×${l.units}` : ''}`).join(', ');
  const logs = Array.isArray(worker.log_refs) ? worker.log_refs : [];
  return `<div class="d-meta">${worker.model_missing ? ui('模型未知','Model unknown') : e(worker.model)} · ${e(worker.t)}</div>
    <div class="d-title" role="status">${label==='请求中…'?ui(label,'Requesting…'):label==='静默已确认'?ui(label,'Quiet confirmed'):label==='终止结果已见，等待静默确认'?ui(label,'Terminal result observed; awaiting quiet'):label==='停止请求已记录 · 静默已确认'?ui(label,'Stop requested · quiet confirmed'):label==='停止请求已记录 · 等待静默确认'?ui(label,'Stop requested · awaiting quiet'):Object.values(LABELS).includes(label)?ui(label,LABEL_EN[Object.keys(LABELS).find(k=>LABELS[k]===label)]):e(label)}</div>${pending?.error ? `<p class="ro" role="alert">${e(pending.error.replace(/；请继续查询确认$/, ''))}${pending.error.endsWith('；请继续查询确认')?ui('；请继续查询确认','; continue checking to confirm'):''}</p>` : ''}<p class="d-p">${e(worker.goal)}</p>
    <p class="ro">${task} / ${id} · generation ${e(worker.generation)}${worker.current ? '' : ui(' · 历史 attempt',' · historical attempt')}</p>
    <div class="rt-kv"><span><b>${ui('席位','Seat')}</b> ${unk(worker.seat ?? worker.executor)}</span><span><b>${ui('父任务','Parent')}</b> ${unk(worker.parent_task_id)}</span><span><b>environment_id</b> ${unk(worker.environment_id)}</span><span><b>node_id</b> ${unk(worker.node_id)}</span><span><b>window</b> ${unk(worker.window_id)}</span><span><b>${ui('活动','Activity')}</b> ${unk(actText)}</span></div>
    ${worker.takeover?.pending ? `<p class="ro" role="status">${ui('等待人工接管：','Waiting for takeover: ')}${unk(worker.takeover.reason || worker.takeover.prompt || worker.takeover.kind)}</p>` : ''}
    <div class="three two">${button('workshop:inspect', '继续查询','Continue checking')}${button('wstop', '停止 Worker','Stop worker')}${taskBtn('hold', '先放着','Hold')}${taskBtn('workshop:resume', '恢复','Resume')}</div>
    <p class="ro">${worker.claims.length ? ui(`仍占用 ${worker.claims.length} 项资源`,`${worker.claims.length} resources still claimed`) : ui('当前资源声明为空','No resources currently claimed')}${locksText ? ` (${e(locksText)})` : ''}${ui('；仅可信退出回执可确认停止。','; only a trusted exit receipt confirms that it stopped.')}</p>
    ${TERMINAL.has(worker.state) && worker.claims.length ? button('workshop:release', '释放已退出资源','Release exited resources') : ''}
    <div class="d-h">${ui('日志与输入','Logs and input')}</div><div class="code">${logs.length ? e(logs.join('\n')) : 'UNKNOWN'}</div><div class="code">${e(JSON.stringify(worker.input, null, 2))}</div>
    <div class="d-h">${ui('交回的东西','Outputs')}</div><div class="code">${worker.output_refs.length?e(worker.output_refs.join('\n')):ui('尚无输出引用','No output references yet')}</div>
    <div class="d-h">${ui('运行历史','Run history')}</div><ul class="log">${events.filter(x => x.attempt_id === worker.attempt_id || x.task_id === worker.task_id)
      .map(x => `<li><time>${e(new Date(x.observed_at * 1000).toLocaleString())}</time><span>${e(x.event_type)} · #${e(x.seq)}</span></li>`).join('') || `<li>${ui('当前查询范围没有关联事件','No related events in the current query')}</li>`}</ul>
    <p class="ro">${ui('来源','Source')} ${e(snapshot.source)} · ${ui('观察于','Observed at')} ${e(new Date(snapshot.observed_at * 1000).toLocaleString() )}</p>`;
}
