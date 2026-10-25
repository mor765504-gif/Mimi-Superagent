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
  };
}
