export const CHAT_BASE = '/api/features/target_role';
export const terminalStatuses = new Set(['completed', 'failed', 'cancelled']);
export const chatError = (code, message) => Object.assign(new Error(message), {code});
export class ChatSession {
  constructor(session_id) {
    this.origin_session_id = this.session_id = session_id;
    this.messages = []; this.runs = new Map(); this.status = 'idle'; this.run_id = null;
    this.pending = false; this.target = null; this.draft = ''; this.error = null;
  }
  apply(event) {
    const name=event.name,p=event.payload || event.data;
    if (!p || typeof p !== 'object') throw chatError('INVALID_EVENT', 'Invalid Session event');
    // Ignore stale/replayed frames for an older turn without reassigning the active run.
    const rid = p.run_id;
    if (this.run_id && rid && rid !== this.run_id && (name !== 'run.started' || this.runs.has(rid))) return false;
    if (rid) this.run_id = rid;
    const run = this.runs.get(rid) || {seq: -1};
    if(terminalStatuses.has(run.status) && ['run.started','message.started','assistant.delta','assistant.completed'].includes(name))return false;
    if (Number.isInteger(p.seq) && p.seq <= run.seq) return false;
    if (Number.isInteger(p.seq)) run.seq = p.seq;
    if (rid) this.runs.set(rid, run);
    if (p.session_id) this.session_id = p.session_id;
    if (name === 'dispatch.accepted') this.target = p.target;
    if (name === 'run.started') {
      this.status = 'running'; this.error = null;
      if (p.user_message && !this.messages.some(m => m.run_id === rid && m.role === 'user')) {
        this.messages.push({...p.user_message, message_id:p.user_message.id ?? null,
          local_key:rid + ':user',session_id:this.session_id,run_id:rid,target:this.target});
      }
    }
    const mid = p.message_id ?? p.message?.id;
    if (mid != null && ['message.started', 'assistant.delta', 'assistant.completed'].includes(name)) {
      let message = this.messages.find(m => m.message_id === mid && m.run_id === rid);
      if (!message) { message = {message_id: mid, id: mid, session_id: this.session_id, run_id: rid, role: 'assistant', content: '', status: 'running', target: this.target}; this.messages.push(message); }
      message.session_id = this.session_id;
      if (name === 'assistant.delta') message.content += p.delta || '';
      if (name === 'assistant.completed') { message.content = p.content ?? ''; message.complete = true; }
    }
    let status = name.startsWith('run.') ? name.slice(4) : null;
    if(status==='completed' && (p.cancelled || p.interrupted || p.unfinished || p.failed || p.error))status=p.cancelled||p.interrupted?'cancelled':'failed';
    if (terminalStatuses.has(status)) {
      this.status = run.status = status; this.pending = false;
      this.error = p.error || p.reason || null;
      this.messages.filter(m => m.run_id === rid).forEach(m => {m.status = status;});
    }
    if (name === 'error') this.error = p.message || 'Run failed';
    return true;
  }
  restore(history, run) {
    if (history.session_id) this.session_id = history.session_id;
    const rows = history.data || [];
    // History IDs are native; never match by text, UI index or timestamps.
    const byId = new Map(this.messages.filter(m => m.message_id != null).map(m => [String(m.message_id), m]));
    const restored = [];
    for (const row of rows) {
      if (row.id == null) continue;
      const old = byId.get(String(row.id));
      const message = {...old, ...row, message_id: row.id, session_id: row.session_id || this.session_id};
      byId.set(String(row.id), message); restored.push(message);
    }
    const nativeIds = new Set(rows.map(r => String(r.id)));
    const status = run?.status || this.status;
    const inflight = terminalStatuses.has(status) ? [] : this.messages.filter(m => m.run_id === this.run_id && !nativeIds.has(String(m.message_id)));
    this.messages = [...restored, ...inflight];
    if (run) {
      this.run_id = run.run_id || run.id || this.run_id;
      this.status = run.status || 'unknown';
      this.runs.set(this.run_id,{...(this.runs.get(this.run_id)||{}),status:this.status});
      this.error = run.error || null;
      // Some Hermes histories use database IDs distinct from streaming IDs. Keep
      // final stream message identity, but read authoritative output on recovery.
      if (typeof run.output === 'string') {
        const m = this.messages.find(m => m.run_id === this.run_id && m.role === 'assistant');
        if (m) m.content = run.output;
      }
      this.messages.filter(m => m.run_id === this.run_id).forEach(m => {m.status = this.status;});
    }
    this.pending = !terminalStatuses.has(this.status) && this.status !== 'idle';
  }
}
export function sessionAPI(http) {
  return {
    list: () => http(`${CHAT_BASE}/sessions`),
    create: body => http(`${CHAT_BASE}/sessions`, {method: 'POST', body}),
    history: id => http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/messages`),
    run: (id, run_id) => http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/runs/${encodeURIComponent(run_id)}`),
  };
}
