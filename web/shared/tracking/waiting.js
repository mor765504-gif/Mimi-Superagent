// U04 direct-reuse port. Query groups and domain status are different fields.
export const WAITING_GROUPS = Object.freeze(['overdue', 'quiet', 'waiting', 'needs_more', 'received']);
export const WAITING_STATUSES = Object.freeze(['waiting', 'needs_more', 'received', 'done', 'cancelled']);
export function projectWaiting(groups = {}) {
  return WAITING_GROUPS.flatMap(group => (groups[group] || []).map(record => ({
    domain: 'waiting', original_id: record.waiting_id, group, status: record.status,
    counterparty: record.counterparty, channel: record.channel, since: record.since,
    expect_by: record.expect_by, expect_kind: record.expect_kind, last_event_at: record.last_event_at,
    version: record.version, record,
  })));
}
export function createWaiting(http, emit = () => {}) {
  async function command(name, payload) {
    if (name === 'update_waiting' && !WAITING_STATUSES.includes(payload.status)) throw new Error('Invalid waiting domain status');
    const receipt = await http(`/api/features/mimi_tasks/commands/${name}`, {method: 'POST', body: payload});
    emit('waiting:receipt', {operation: name, ...receipt});
    return receipt;
  }
  return {
    read: async () => projectWaiting((await http('/api/features/mimi_tasks/items')).waiting_groups),
    record: payload => command('record_waiting', payload),
    update: payload => command('update_waiting', payload),
  };
}
