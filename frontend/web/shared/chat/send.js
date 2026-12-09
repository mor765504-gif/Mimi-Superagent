import {CHAT_BASE, ChatSession, chatError, terminalStatuses, sessionAPI} from './session.js';
import {parseSSE, sessionStream} from './stream.js';
import {isMimiUiEvent, translateMimiUiEvent} from './mimi-ui-events.js';
export class ChatSender {
  constructor({http, fetch, emit = () => {}}) { this.api = sessionAPI(http); this.fetch = fetch; this.emit = emit; this.sessions = new Map(); }
  get(id) { if (!this.sessions.has(id)) this.sessions.set(id, new ChatSession(id)); return this.sessions.get(id); }
  publishIdentities(state) {
    for (const link of state.drainIdentities()) this.emit('chat:identity', link);
  }
  normalized(event, state, origin_session_id) {
    const p = event.payload || event.data;
    const mid = p.message_id ?? p.message?.id;
    const message = state.assistants.get(JSON.stringify([p.run_id,mid]));
    const payload = {...p, native_message_id:message?.message_id ?? null, native_identity:message?.native_identity || 'pending', stream_message_id:message?.stream_message_id ?? mid ?? null, presentation_key:message?.presentation_key ?? null};
    return {...event, data:payload, payload, origin_session_id};
  }
  async history(id) {
    const state = this.get(id); state.restore(await this.api.history(id)); this.sessions.set(state.session_id, state);
    this.publishIdentities(state);
    this.emit('chat:history', {session_id: state.session_id, origin_session_id: state.run_origin_session_id, messages: state.messages}); return state;
  }
  async recover(id) {
    const state = this.get(id);
    let run = null, error = null;
    try { if (state.run_id) run = await this.api.run(state.origin_session_id, state.run_id); } catch (e) { error = e; }
    try { state.restore(await this.api.history(state.origin_session_id), run); } catch (e) { error = e; if(run)state.restore({data:[],unavailable:true},run); }
    if (!run && state.pending) state.status = 'unknown';
    if (error) state.error = error.message;
    this.sessions.set(state.session_id, state);
    this.publishIdentities(state);
    this.emit('chat:history', {session_id:state.session_id, origin_session_id:state.run_origin_session_id, messages:state.messages});
    this.emit('chat:recovered', {session_id:state.session_id, origin_session_id:state.run_origin_session_id, run_id:state.run_id, status:state.status, error:state.error});
    return state;
  }
  async send({session_id, text, seat_id = null, expected_version, attachments = [], quote, group_id, group_expected_version, signal}) {
    const state = this.get(session_id);
    if (state.pending) throw chatError('SESSION_BUSY', '该会话正在运行或上次提交结果未知，请先回读状态');
    if (!String(text || '').trim() && !attachments.length) throw chatError('EMPTY_MESSAGE', '请输入消息');
    state.run_origin_session_id = session_id;
    state.pending = true; state.status = 'submitting'; state.draft = text; state.error = null; state.target = null; state.run_id = null;
    const body = {message: text, ...(group_id ? {group_id,group_expected_version} : {}), ...(seat_id ? {seat_id, expected_version} : {}), ...(attachments.length ? {attachments} : {}), ...(quote ? {quote} : {})};
    let accepted = false;
    try {
      const response = await sessionStream(`${CHAT_BASE}/sessions/${encodeURIComponent(session_id)}/chat/stream`, body, {fetch:this.fetch, signal});
      for await (const rawEvent of parseSSE(response)) {
        let sessionEvents = [rawEvent];
        if (isMimiUiEvent(rawEvent)) {
          const translated = translateMimiUiEvent(rawEvent, {
            originSessionId: session_id,
            assistantContentForRun: (rid, mid) => state.assistants.get(JSON.stringify([rid, mid]))?.content,
          });
          sessionEvents = translated.sessionEvents;
          for (const side of translated.sideEvents) {
            this.emit(side.name, {...side.payload, origin_session_id: session_id});
          }
        }
        for (const event of sessionEvents) {
          if (!state.apply(event)) continue;
          this.sessions.set(state.session_id, state);
          if (event.name === 'run.started' && !accepted) {
            accepted = true; state.draft = '';
            this.emit('chat:accepted', {origin_session_id:session_id, session_id:state.session_id, run_id:state.run_id, target:state.target, text});
          }
          this.publishIdentities(state);
          this.emit('chat:event', this.normalized(event, state, session_id));
        }
      }
      if (!terminalStatuses.has(state.status)) state.status = 'unknown';
      // Even successful streams read the saved native rows. Recovery never reposts.
      await this.recover(session_id);
      return state;
    } catch (error) {
      // Only explicit HTTP rejections prove no chat was admitted. Network/parse
      // errors may have occurred after submission and must not trigger a replay.
      if (error.status >= 400 && error.status < 500) { state.pending = false; state.status = 'rejected'; }
      else { state.status = 'unknown'; await this.recover(session_id); }
      state.error = error.message;
      this.emit('chat:error', {origin_session_id:session_id, session_id:state.session_id, run_id:state.run_id, status:state.status, error});
      throw error;
    }
  }
}
