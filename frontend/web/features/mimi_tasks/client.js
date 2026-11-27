import {createWaiting} from '../../shared/tracking/waiting.js';
export const BASE = '/api/features/mimi_tasks';
const OPERATIONS = new Set(['complete_task','reopen_task','snooze','reschedule_task','update_task','record_task','record_waiting','update_waiting','manage_subscription_reminder','manage_event_tracking']);
export function commandFor(item, operation = 'toggle', value) {
  const p = {expected_version:item.version};
  if (item.domain === 'task') {
    const command = operation === 'toggle' ? (item.done ? 'reopen_task' : 'complete_task') : operation;
    if (!['reopen_task','complete_task','snooze','reschedule_task','update_task'].includes(command)) throw new Error('Invalid task action');
    return {command, payload:{...p, task_id:item.original_id, ...(command === 'snooze' ? {until:value} : command === 'reschedule_task' ? {due:value} : command === 'update_task' ? value : {})}};
  }
  if (item.domain === 'waiting') {
    const status = operation === 'toggle' ? (item.done ? (item.restore_status || 'waiting') : 'done') : value;
    if (!['toggle','update_waiting'].includes(operation) || !['waiting','needs_more','received','done','cancelled'].includes(status)) throw new Error('Invalid waiting action');
    return {command:'update_waiting', payload:{...p, waiting_id:item.original_id, status}};
  }
  if (item.domain === 'event' && operation === 'toggle') return {
    command:'manage_event_tracking', payload:{...p, event_id:item.original_id, handled:!item.done, expected_revision:item.state_revision},
  };
  if (item.domain === 'subscription' && operation === 'toggle') return {
    command:'manage_subscription_reminder', payload:{...p, reminder_id:item.original_id, action:item.done ? 'resume' : 'pause'},
  };
  throw new Error('Unsupported tracking action');
}

// Request keys live for one unresolved intent. Failed writes read before any retry;
// the same command/version/body/key is reused, never a new effect on a stale row.
export function createTasks(http, {emit = () => {}, key = () => crypto.randomUUID()} = {}) {
  const waiting = createWaiting(http, emit);
  let items = [], asOf = null, generation = 0;
  const attempts = new Map(), pending = new Map();
  async function refresh() {
    const request = ++generation;
    const model = await http(`${BASE}/items`);
    if (!Array.isArray(model.items)) throw new Error('Invalid tracking read');
    if (request === generation) { items = model.items; asOf = model.as_of; emit('tasks:model', model); }
    return model;
  }
  async function send(command, payload, intent) {
    if (!OPERATIONS.has(command)) throw new Error('Unknown task operation');
    const signature = JSON.stringify({command,payload});
    const previous = attempts.get(intent);
    if (previous && previous.signature !== signature) throw new Error('先确认上次操作结果，再修改请求');
    const attempt = previous || {signature, command, payload:{...payload,request_key:key()}, unknown:false};
    attempts.set(intent, attempt);
    if (attempt.unknown) await refresh();
    try {
      const receipt = command === 'record_waiting' ? await waiting.record(attempt.payload) : command === 'update_waiting' ? await waiting.update(attempt.payload) : await http(`${BASE}/commands/${command}`, {method:'POST',body:attempt.payload});
      if (typeof receipt.applied !== 'boolean') throw new Error('Invalid domain receipt');
      // The fresh read is authoritative even when a replay carries an older receipt.
      attempt.receipt = receipt;
      await refresh();
      attempts.delete(intent);
      emit('domain:receipt', {domain:command.includes('waiting') ? 'waiting' : 'tasks', operation:command,...receipt});
      return receipt;
    } catch (error) {
      const rejected = !attempt.receipt && [400,401,403,404,405,413,415,422].includes(error.status);
      if (rejected) attempts.delete(intent);
      attempt.unknown = !attempt.receipt && !rejected;
      try { await refresh(); } catch (readError) { error.readError = readError; }
      emit('tasks:error', {error, unknown:attempt.unknown, receipt:attempt.receipt});
      throw error;
    }
  }
  function single(intent, fn) {
    if (pending.has(intent)) return pending.get(intent);
    const operation = fn().finally(() => { pending.delete(intent); emit('tasks:settled', {id:intent}); });
    pending.set(intent,operation);
    return operation;
  }
  return {
    refresh,
    get items() { return items; },
    get asOf() { return asOf; },
    isPending: id => pending.has(id),
    act(id, operation = 'toggle', value) {
      return single(id, async () => {
        // On an unresolved request, retry its frozen intent, even if readback has
        // changed the checkbox. Never interpret a retry as the opposite toggle.
        const attempt = attempts.get(id);
        if (attempt) {
          if (operation !== 'toggle') {
            const item = items.find(row => row.id === id);
            if (!item) throw new Error('条目已变化，请刷新');
            const next = commandFor(item, operation, value);
            if (JSON.stringify(next) !== attempt.signature) throw new Error('先确认上次操作结果，再修改请求');
          }
          return send(attempt.command, Object.fromEntries(Object.entries(attempt.payload).filter(([k])=>k!=='request_key')), id);
        }
        const item = items.find(row => row.id === id);
        if (!item) throw new Error('条目已变化，请刷新');
        const next = commandFor(item,operation,value);
        return send(next.command,next.payload,id);
      });
    },
    command(command,payload,intent = command) { return single(intent, () => send(command,payload,intent)); },
    async reconcile(id) {
      await refresh();
      // Explicit user readback acknowledgement, never invoked by the failed write.
      attempts.delete(id);
    },
    clear() {
      ++generation;
      items = [];
      asOf = null;
      attempts.clear();
    },
  };
}

const CONSOLE_OPS = new Set(['hold', 'resume', 'stop', 'inspect']);

/**
 * Runtime Console client for Seam-5 (mimi_tasks side-drawer geek console).
 *
 * - Lazily fetches authoritative runtime state from `/api/features/mimi_tasks/runtime-console`
 *   (or `/api/features/workshop_hold_stop/{binding,snapshot,events}` fallback).
 * - Performs targeted P0 live intervention (`hold`, `resume`, `stop`, `inspect`)
 *   pinned to one exact `task_id` (and `attempt_id` for `stop`/`inspect`), never
 *   affecting unrelated workers.
 * - `dispose()` tears down local UI state only and NEVER sends `stop`/`cancel`
 *   to background workers.
 */
export function createRuntimeConsoleClient(http, {emit = () => {}, key = () => crypto.randomUUID()} = {}) {
  let snapshot = null, events = [], repoId = null, revision = null, configured = false, reason = null, error = null;
  let disposed = false, generation = 0;
  const pending = new Map();

  function state() {
    return {configured, reason, repoId, revision, snapshot, events, error, pending};
  }

  function applySnapshot(nextSnap, nextEvents = null, nextRepoId = null) {
    if (!nextSnap || typeof nextSnap !== 'object') return;
    snapshot = nextSnap;
    repoId = nextRepoId ?? nextSnap.repo_id ?? repoId;
    revision = Number.isInteger(nextSnap.revision) ? nextSnap.revision : revision;
    configured = true;
    reason = null;
    error = null;
    if (Array.isArray(nextEvents)) events = nextEvents;
    else if (Array.isArray(nextSnap.events)) events = nextSnap.events;
    emit('runtime-console:state', state());
  }

  async function refresh() {
    if (disposed) return state();
    const token = ++generation;
    try {
      const payload = await http(`${BASE}/runtime-console`);
      if (disposed || token !== generation) return state();
      if (payload && payload.configured === false) {
        configured = false;
        reason = payload.reason || 'WORKSHOP_UNCONFIGURED';
        snapshot = null;
        events = [];
        repoId = null;
        revision = null;
        error = null;
        emit('runtime-console:state', state());
        return state();
      }
      if (payload && payload.snapshot) {
        applySnapshot(payload.snapshot, payload.snapshot.events, payload.repo_id);
        return state();
      }
      if (payload && Array.isArray(payload.tasks)) {
        applySnapshot(payload, payload.events, payload.repo_id);
        return state();
      }
      throw new Error('Invalid runtime console response');
    } catch (err) {
      if (disposed || token !== generation) return state();
      error = err?.message || 'RUNTIME_CONSOLE_UNAVAILABLE';
      emit('runtime-console:state', state());
      throw err;
    }
  }

  async function intervene(operation, {taskId, attemptId, reason: holdReason} = {}) {
    if (disposed) throw new Error('Runtime console disposed');
    if (!CONSOLE_OPS.has(operation)) throw new Error('Unsupported runtime console operation');
    if (typeof taskId !== 'string' || !taskId.trim() || ['*', 'all'].includes(taskId.trim())) {
      throw new Error('Explicit task_id required');
    }
    const needsAttempt = operation === 'stop' || operation === 'inspect';
    if (needsAttempt && (typeof attemptId !== 'string' || !attemptId.trim() || ['*', 'all'].includes(attemptId.trim()))) {
      throw new Error('Explicit attempt_id required');
    }
    if (!snapshot || !repoId || !Number.isInteger(revision)) {
      await refresh();
    }
    if (!snapshot || !repoId || !Number.isInteger(revision)) {
      throw new Error(reason || error || 'WORKSHOP_UNCONFIGURED');
    }
    const targetKey = needsAttempt ? attemptId : `task:${taskId}`;
    if (['preparing', 'sending', 'refreshing'].includes(pending.get(targetKey)?.phase)) {
      throw new Error('Request already pending for this target');
    }
    const body = {
      repo_id: repoId,
      task_id: taskId,
      ...(needsAttempt ? {attempt_id: attemptId} : {}),
      expected_revision: revision,
      request_key: key(),
    };
    if (operation === 'hold') {
      body.reason = (typeof holdReason === 'string' && holdReason.trim()) ? holdReason.trim() : 'Runtime console user hold';
      body.resume_rule = 'manual_after_terminal_and_claims_released';
    }
    pending.set(targetKey, {phase: 'sending', operation});
    emit('runtime-console:state', state());
    try {
      const receipt = await http(`/api/features/workshop_hold_stop/${operation}`, {method: 'POST', body});
      if (disposed) return receipt;
      pending.set(targetKey, {phase: 'refreshing', operation, state: receipt?.state || 'RECORDED', result: receipt});
      emit('runtime-console:receipt', {operation, taskId, attemptId: attemptId ?? null, receipt});
      await refresh().catch(() => {});
      if (!disposed) {
        pending.set(targetKey, {phase: 'received', operation, state: receipt?.state || 'RECORDED', result: receipt});
        emit('runtime-console:state', state());
      }
      return receipt;
    } catch (err) {
      if (!disposed) {
        pending.set(targetKey, {phase: 'error', operation, error: err?.message || 'CONTROL_FAILED'});
        emit('runtime-console:error', {operation, taskId, attemptId: attemptId ?? null, error: err});
        emit('runtime-console:state', state());
      }
      throw err;
    }
  }

  return {
    state,
    refresh,
    applySnapshot,
    intervene,
    clear() {
      ++generation;
      snapshot = null;
      events = [];
      repoId = null;
      revision = null;
      configured = false;
      reason = null;
      error = null;
      pending.clear();
    },
    dispose() {
      // Closing the UI/client NEVER terminates running background workers.
      disposed = true;
      ++generation;
      pending.clear();
    },
  };
}
