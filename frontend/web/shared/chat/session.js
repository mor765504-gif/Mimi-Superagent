export const CHAT_BASE = '/api/features/target_role';
export const terminalStatuses = new Set(['completed', 'failed', 'cancelled']);
export const chatError = (code, message) => Object.assign(new Error(message), {code});
export class ChatSession {
  constructor(session_id) {
    this.run_origin_session_id = this.origin_session_id = this.session_id = session_id;
    this.assistants = new Map();
    this.messages = []; this.runs = new Map(); this.status = 'idle'; this.run_id = null;
    this.identity_changes = [];
    this.pending = false; this.target = null; this.draft = ''; this.error = null;
  }
  identity(link, role = 'assistant') {
    if (!link || link.native_identity !== 'verified' || link.role !== role ||
        link.origin_session_id !== this.run_origin_session_id || link.run_id !== this.run_id ||
        link.session_id !== this.session_id || !((typeof link.message_id === 'string' && link.message_id.length) || Number.isSafeInteger(link.message_id)) || !link.stream_message_id) return false;
    const message = this.messages.find(m => m.run_id === link.run_id && m.role === role &&
      (role === 'user' || m.stream_message_id === link.stream_message_id));
    if (!message || (message.native_identity === 'verified' && String(message.message_id) !== String(link.message_id))) return false;
    if (message.native_identity === 'verified') return true;
    Object.assign(message, {message_id:String(link.message_id), native_message_id:String(link.message_id),
      native_identity:'verified', session_id:link.session_id});
    if (role === 'assistant') this.identity_changes.push({...link,message_id:String(link.message_id)});
    return true;
  }
  drainIdentities() { return this.identity_changes.splice(0); }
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
        this.messages.push({...p.user_message, message_id:null, native_identity:'pending', stream_message_id:null,
          presentation_key:rid + ':user', local_key:rid + ':user',origin_session_id:this.run_origin_session_id,session_id:this.session_id,run_id:rid,target:this.target});
      }
    }
    const mid = p.message_id ?? p.message?.id;
    if (mid != null && ['message.started', 'assistant.delta', 'assistant.completed'].includes(name)) {
      let message = this.assistants.get(JSON.stringify([rid,mid]));
      if (!message) { message = {message_id:null, native_identity:'pending', stream_message_id:mid, local_key:rid + ':' + mid, presentation_key:rid + ':' + mid, id:rid + ':' + mid, origin_session_id:this.run_origin_session_id, session_id: this.session_id, run_id: rid, role: 'assistant', content: '', status: 'running', target: this.target}; this.messages.push(message); }
      this.assistants.set(JSON.stringify([rid,mid]),message);
      message.session_id = this.session_id;
      if (name === 'assistant.delta') message.content += p.delta || '';
      if (name === 'assistant.completed') { message.content = p.content ?? ''; message.complete = true; }
    }
    if (name === 'tool.status') {
      const callId = String(p.call_id || `${rid}:tool`);
      const toolName = String(p.tool || '');
      let message = this.assistants.get(JSON.stringify([rid, mid])) ||
        [...this.messages].reverse().find(m => m.run_id === rid && m.role === 'assistant');
      if (!message) {
        const wireId = mid ?? `${rid}:assistant`;
        message = {
          message_id: null, native_identity: 'pending', stream_message_id: wireId,
          local_key: `${rid}:${wireId}`, presentation_key: `${rid}:${wireId}`, id: `${rid}:${wireId}`,
          origin_session_id: this.run_origin_session_id, session_id: this.session_id,
          run_id: rid, role: 'assistant', content: '', status: 'running', target: this.target, tool_calls: [],
        };
        this.messages.push(message);
        this.assistants.set(JSON.stringify([rid, wireId]), message);
      }
      if (!Array.isArray(message.tool_calls)) message.tool_calls = [];
      if (!message.tool_calls.some(c => c.id === callId)) {
        message.tool_calls.push({ id: callId, function: { name: toolName, arguments: '' } });
      }
      if (p.status === 'ok' || p.status === 'failed') {
        const summary = p.status === 'failed'
          ? `ERROR: ${p.error || 'failed'}`
          : (p.result !== undefined ? (typeof p.result === 'string' ? p.result : JSON.stringify(p.result)) : 'ok');
        const existing = this.messages.find(m => m.role === 'tool' && m.session_id === this.session_id && m.tool_call_id === callId);
        if (existing) existing.content = summary;
        else this.messages.push({ role: 'tool', session_id: this.session_id, run_id: rid, tool_call_id: callId, name: toolName, content: summary });
      }
    }
    this.identity(p.native_message_identity);
    this.identity(p.native_user_message_identity, 'user');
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
    // Recover explicit native links before merging. No content/order correlation.
    for (const row of rows) {
      const link = row.native_message_identity;
      if (link && String(link.message_id) === String(row.id) && link.session_id === row.session_id && link.role === row.role)
        this.identity(link, row.role);
    }
    if (run) {
      this.identity(run.native_message_identity);
      this.identity(run.native_user_message_identity, 'user');
    }
    const byId = new Map(this.messages.filter(m => m.message_id != null).map(m => [JSON.stringify([m.session_id,String(m.message_id)]), m]));
    const restored = [];
    for (const row of rows) {
      if (row.id == null) continue;
      const sid = row.session_id || this.session_id;
      const old = byId.get(JSON.stringify([sid,String(row.id)]));
      const link = row.native_message_identity;
      const key = old?.presentation_key || ('history:' + sid + ':' + row.id);
      const message = {...old, ...row, message_id:String(row.id), native_message_id:String(row.id), native_identity:'verified',
        session_id:sid, local_key:key, presentation_key:key,
        stream_message_id:old?.stream_message_id ?? (link?.role === 'assistant' ? link.stream_message_id : null),
        run_id:old?.run_id ?? link?.run_id, origin_session_id:old?.origin_session_id ?? link?.origin_session_id ?? sid, status:old?.status || link?.run_status || 'unknown'};
      restored.push(message);
    }
    // Keep unproven visible records pending, including successful terminal streams.
    const retained = this.messages.filter(m => (m.native_identity !== 'verified' || history.unavailable === true) && !restored.some(r => r.presentation_key === m.presentation_key));
    this.messages = [...restored, ...retained];
    this.assistants=new Map(this.messages.filter(m=>m.role==='assistant').map(m=>[JSON.stringify([m.run_id,m.stream_message_id]),m]));
    if (run) {
      this.run_id = run.run_id || run.id || this.run_id;
      this.status = run.status || this.status;
      this.runs.set(this.run_id,{...(this.runs.get(this.run_id)||{}),status:this.status});
      this.error = run.error || null;
      // Run output can recover content; it can never establish a row identity.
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
