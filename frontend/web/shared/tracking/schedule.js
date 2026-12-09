// U03 owns only the browser adapter; Core retains all event/day-plan state.
export const BASE = '/api/features/mimi_today_brief';
export const COMMANDS = new Set(['record_event', 'confirm_event', 'cancel_event', 'plan_schedule', 'move_day_plan']);
export function createSchedule(http, emit = () => {}) {
  return {
    read: (days = 14) => http(`${BASE}/schedule?days=${encodeURIComponent(days)}`),
    calendar: () => http(`${BASE}/calendar`),
    async reconcile() {
      const result = await http(`${BASE}/calendar/reconcile`, {method: 'POST', body: {}});
      emit('calendar:receipt', result);
      return result;
    },
    async command(name, payload) {
      if (!COMMANDS.has(name)) throw new Error('Unknown schedule operation');
      const result = await http(`${BASE}/schedule/${name}`, {method: 'POST', body: payload});
      // applied=false is a business receipt and must reach the caller unchanged.
      emit('schedule:receipt', {operation: name, ...result});
      return result;
    },
  };
}

export function projectionStatus(receipt) {
  if (!receipt) return 'unknown';
  if (receipt.drift && (Array.isArray(receipt.drift) ? receipt.drift.length : Object.keys(receipt.drift).length)) return 'conflict';
  if (receipt.unknown && (Array.isArray(receipt.unknown) ? receipt.unknown.length : Object.keys(receipt.unknown).length)) return 'unknown';
  if (receipt.pending && Object.keys(receipt.pending).length) return 'unknown';
  if (receipt.rejected?.length) return 'rejected';
  if (receipt.readback_mismatch?.length) return 'readback_mismatch';
  if (receipt.recovery && receipt.recovery.status !== 'ready') return receipt.recovery.status || 'unknown';
  // A mapping or write count alone is not a fresh external readback.
  return receipt.status || 'unknown';
}
