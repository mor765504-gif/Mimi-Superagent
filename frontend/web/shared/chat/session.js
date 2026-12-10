import { createActivityProjector } from './activity-projector.js';
import { DEFAULT_BRANCH_ID, MessageTree, extractTreeMeta, normalizeTreeId } from './message-tree.js';

export const CHAT_BASE = '/api/features/target_role';
export const terminalStatuses = new Set(['completed', 'failed', 'cancelled']);
export const chatError = (code, message) => Object.assign(new Error(message), { code });

function extractSeq(payload, event) {
  if (Number.isInteger(payload?.seq)) return payload.seq;
  if (Number.isInteger(event?.seq)) return event.seq;
  if (typeof event?.id === 'string' && /^\d+$/.test(event.id.trim())) {
    const parsed = Number.parseInt(event.id.trim(), 10);
    if (Number.isSafeInteger(parsed)) return parsed;
  }
  return null;
}

function parseDisplayMetadata(raw) {
  if (raw && typeof raw === 'object') return raw;
  if (typeof raw === 'string' && raw.trim()) {
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch {
      return null;
    }
  }
  return null;
}

export class ChatSession {
  constructor(session_id) {
    this.run_origin_session_id = this.origin_session_id = this.session_id = session_id;
    this.session_lineage = new Set(session_id ? [String(session_id)] : []);
    this.assistants = new Map();
    this.messages = [];
    this.runs = new Map();
    this.status = 'idle';
    this.run_id = null;
    this.identity_changes = [];
    this.pending = false;
    this.target = null;
    this.draft = '';
    this.error = null;
    this.active_branch_id = DEFAULT_BRANCH_ID;
    this.tree = new MessageTree({ sessionId: session_id, defaultBranchId: DEFAULT_BRANCH_ID });
    this.tool_messages_by_branch = new Map();
    this.scroll_state = null;
    this.activityProjector = createActivityProjector({ sessionId: session_id });
    this.lastActivityChanged = false;
  }

  _rememberSession(sid) {
    if (typeof sid === 'string' && sid.trim()) {
      this.session_lineage.add(sid.trim());
    }
  }

  _isInLineage(sid) {
    if (!sid) return true;
    const norm = String(sid).trim();
    if (!norm) return true;
    if (norm === this.session_id || norm === this.origin_session_id || norm === this.run_origin_session_id) {
      this.session_lineage.add(norm);
      return true;
    }
    return this.session_lineage.has(norm);
  }

  _projectActiveMessages() {
    const activeNodes = this.tree.getActivePath();
    const branchTools = this.tool_messages_by_branch.get(this.active_branch_id) || [];
    if (!branchTools.length) return activeNodes;
    // Interleave tool result rows right after the assistant message sharing their run_id/call_id.
    const out = [];
    const placedTools = new Set();
    for (const msg of activeNodes) {
      out.push(msg);
      if (msg.role === 'assistant' && Array.isArray(msg.tool_calls) && msg.tool_calls.length) {
        const callIds = new Set(msg.tool_calls.map(c => c?.id).filter(Boolean));
        for (const t of branchTools) {
          if (!placedTools.has(t) && t.tool_call_id && callIds.has(t.tool_call_id)) {
            out.push(t);
            placedTools.add(t);
          }
        }
      }
    }
    for (const t of branchTools) {
      if (!placedTools.has(t)) out.push(t);
    }
    return out;
  }

  _rebuildIndexes() {
    this.messages = this._projectActiveMessages();
    this.assistants = new Map(
      this.messages
        .filter(m => m.role === 'assistant')
        .map(m => [JSON.stringify([m.run_id, m.stream_message_id]), m]),
    );
  }

  lastSeqFor(runId = this.run_id) {
    if (!runId) return null;
    const run = this.runs.get(runId);
    return Number.isInteger(run?.seq) && run.seq >= 0 ? run.seq : null;
  }

  canResumeRun(runId = this.run_id) {
    if (!runId) return false;
    const run = this.runs.get(runId);
    return !terminalStatuses.has(run?.status);
  }

  saveScrollState(scrollState) {
    if (!scrollState || typeof scrollState !== 'object') return;
    this.scroll_state = {
      scrollTop: Number.isFinite(scrollState.scrollTop) ? scrollState.scrollTop : 0,
      scrollHeight: Number.isFinite(scrollState.scrollHeight) ? scrollState.scrollHeight : 0,
      following: Boolean(scrollState.following),
    };
  }

  getScrollState() {
    return this.scroll_state ? { ...this.scroll_state } : null;
  }

  get activities() {
    return this.activityProjector.getSessionActivities(this.session_id);
  }

  activitiesForRun(runId) {
    return this.activityProjector.getRunActivities(runId);
  }

  activitiesForMessage(message, projectedMessages = null) {
    if (!message || message.role !== 'assistant') return [];
    if (message.run_id) {
      const rid = String(message.run_id);
      if (Array.isArray(projectedMessages)) {
        const primary = projectedMessages.find(m => m && m.role === 'assistant' && String(m.run_id || '') === rid);
        const mKey = message.presentation_key || message.local_key;
        const pKey = primary && (primary.presentation_key || primary.local_key);
        if (primary && pKey && mKey && pKey !== mKey) return [];
      }
      return this.activityProjector.getRunActivities(rid);
    }
    const sid = message.session_id || this.session_id;
    if (message.message_id != null) {
      return this.activityProjector.getRunActivities(`history:${sid}:${message.message_id}`);
    }
    return [];
  }

  observeUiEvent(event) {
    if (!event || typeof event !== 'object') return false;
    const p = event.payload || event.data || event;
    if (!p || typeof p !== 'object') return false;

    const originSid = event.origin_session_id || p.origin_session_id;
    if (originSid && !this._isInLineage(originSid)) return false;

    const rid = event.run_id || p.run_id;
    const incomingSid = event.session_id || p.session_id;
    const isResolutionEvent = event.name === 'browser:handoff-resumed'
      || event.name === 'browser:handoff-cancelled'
      || (event.name === 'capability:auth-required' && p.status === 'completed');

    if (incomingSid && !this._isInLineage(incomingSid)) {
      // Only allow session rotation on the currently active run (with matching/absent origin).
      const canRotate = Boolean(rid && this.run_id && rid === this.run_id);
      if (!canRotate) return false;
    }

    if (rid && !this.tree.canProjectRun(rid, this.active_branch_id)) return false;
    if (this.run_id && rid && rid !== this.run_id && this.runs.has(rid) && !isResolutionEvent) return false;

    const existingRun = rid ? this.runs.get(rid) : null;
    if (existingRun && terminalStatuses.has(existingRun.status) && !isResolutionEvent) return false;

    const seq = extractSeq(p, event);
    if (seq !== null) {
      if (seq < 0) return false;
      if (existingRun && seq <= existingRun.seq && !isResolutionEvent) return false;
    }

    if (rid && !this.run_id && !isResolutionEvent) this.run_id = rid;
    if (incomingSid && (this._isInLineage(incomingSid) || (rid && rid === this.run_id))) {
      this.session_id = String(incomingSid);
      this._rememberSession(this.session_id);
      this.activityProjector.setSessionId(this.session_id);
    }

    const changed = this.activityProjector.consume(event, {
      sessionId: this.session_id,
      originSessionId: this.run_origin_session_id,
      target: this.target,
    });
    this.lastActivityChanged = changed;
    return changed;
  }

  identity(link, role = 'assistant', { allowHistoricalRun = false } = {}) {
    if (!link || link.native_identity !== 'verified' || link.role !== role
        || !((typeof link.message_id === 'string' && link.message_id.length) || Number.isSafeInteger(link.message_id))
        || !link.stream_message_id || !link.run_id) return false;

    const originMatches = allowHistoricalRun
      ? this._isInLineage(link.origin_session_id)
      : (link.origin_session_id === this.run_origin_session_id);
    if (!originMatches) return false;

    const sessionMatches = allowHistoricalRun
      ? this._isInLineage(link.session_id)
      : (link.session_id === this.session_id);
    if (!sessionMatches) return false;

    if (!allowHistoricalRun && link.run_id !== this.run_id) return false;

    const candidates = allowHistoricalRun ? [...this.tree.allMessages(), ...this.messages] : this.messages;
    const message = candidates.find(m => m.run_id === link.run_id && m.role === role
      && (role === 'user' || m.stream_message_id === link.stream_message_id));
    if (!message || (message.native_identity === 'verified' && String(message.message_id) !== String(link.message_id))) return false;
    if (message.native_identity === 'verified') return true;
    Object.assign(message, {
      message_id: String(link.message_id),
      native_message_id: String(link.message_id),
      native_identity: 'verified',
      session_id: link.session_id,
    });
    this.tree.upsertMessage(message);
    if (role === 'assistant') this.identity_changes.push({ ...link, message_id: String(link.message_id) });
    return true;
  }

  drainIdentities() { return this.identity_changes.splice(0); }

  editMessage(targetId, newContent, options = {}) {
    const result = this.tree.editMessage(targetId, newContent, options);
    this.active_branch_id = result.branch_id;
    this.run_id = options.runId || null;
    this.status = options.runId ? 'running' : 'idle';
    this.pending = Boolean(options.runId);
    this.error = null;
    this._rebuildIndexes();
    return result;
  }

  regenerateFrom(targetId, options = {}) {
    const result = this.tree.regenerateFrom(targetId, options);
    this.active_branch_id = result.branch_id;
    this.run_id = options.runId || null;
    this.status = options.runId ? 'running' : 'idle';
    this.pending = Boolean(options.runId);
    this.error = null;
    this._rebuildIndexes();
    return result;
  }

  branchFrom(anchorId, options = {}) {
    const result = this.tree.branchFrom(anchorId, options);
    this.active_branch_id = result.branch_id;
    this.run_id = options.runId || null;
    this.status = options.runId ? 'running' : 'idle';
    this.pending = Boolean(options.runId);
    this.error = null;
    this._rebuildIndexes();
    return result;
  }

  selectBranch(branchId) {
    if (!this.tree.selectBranch(branchId)) return false;
    this.active_branch_id = this.tree.activeBranchId;
    this._rebuildIndexes();
    return true;
  }

  apply(event) {
    if (!event || typeof event !== 'object') throw chatError('INVALID_EVENT', 'Invalid Session event');
    const name = event.name;
    const p = event.payload || event.data;
    if (!p || typeof p !== 'object') throw chatError('INVALID_EVENT', 'Invalid Session event');

    // Enforce strict (origin_session_id, session_id) isolation against cross-session bleed.
    const originSid = p.origin_session_id ?? event.origin_session_id;
    if (originSid && !this._isInLineage(originSid)) return false;

    const rid = p.run_id;
    const frameBranch = normalizeTreeId(p.branch_id ?? event.branch_id);
    if (frameBranch && frameBranch !== this.active_branch_id) return false;
    if (rid && !this.tree.canProjectRun(rid, this.active_branch_id)) return false;

    // Ignore stale/replayed frames for an older run and prevent foreign runs hijacking an active run.
    if (this.run_id && rid && rid !== this.run_id) {
      if (this.runs.has(rid)) return false;
      if (name !== 'run.started') return false;
      const currentRun = this.runs.get(this.run_id);
      if (!currentRun || !terminalStatuses.has(currentRun.status)) return false;
    }

    const run = (rid ? this.runs.get(rid) : null) || {
      seq: -1,
      partial_seq: -1,
      status: null,
      origin_session_id: this.run_origin_session_id,
      branch_id: this.active_branch_id,
    };

    // Strict terminal state dominance: once a run is settled (completed/failed/cancelled),
    // late deltas, tool updates, or conflicting terminal frames cannot reopen or flip it.
    if (terminalStatuses.has(run.status)) return false;

    // Monotonic seq per run_id: reject negative, duplicate, or out-of-order frames.
    const seq = extractSeq(p, event);
    const sameFramePartial = p._same_frame_partial === true;
    if (seq !== null) {
      if (seq < 0) return false;
      if (seq <= run.seq) return false;
      if (sameFramePartial && seq <= run.partial_seq) return false;
    }

    // Check duplicate/post-completion assistant frame BEFORE advancing seq or mutating state.
    const mid = p.message_id ?? p.message?.id;
    const assistKey = mid != null ? JSON.stringify([rid, mid]) : null;
    if (assistKey && (name === 'assistant.delta' || name === 'assistant.completed')) {
      const existingMsg = this.assistants.get(assistKey);
      if (existingMsg?.complete === true) return false;
    }

    if (rid) {
      this.run_id = rid;
      this.tree.bindRunToBranch(rid, this.active_branch_id);
    }
    if (seq !== null) {
      if (sameFramePartial) run.partial_seq = seq;
      else run.seq = seq;
    }
    if (rid) this.runs.set(rid, run);

    if (p.session_id) {
      this.session_id = String(p.session_id);
      this._rememberSession(this.session_id);
      this.activityProjector.setSessionId(this.session_id);
    }
    if (name === 'dispatch.accepted') this.target = p.target;

    this.lastActivityChanged = this.activityProjector.consume(event, {
      sessionId: this.session_id,
      originSessionId: this.run_origin_session_id,
      target: this.target,
    });

    const treeHints = extractTreeMeta(p);

    if (name === 'run.started') {
      this.status = 'running';
      run.status = 'running';
      this.error = null;
      if (p.user_message && !this.messages.some(m => m.run_id === rid && m.role === 'user')) {
        const userMsg = {
          ...p.user_message,
          message_id: null,
          native_identity: 'pending',
          stream_message_id: null,
          presentation_key: `${rid}:user`,
          local_key: `${rid}:user`,
          origin_session_id: this.run_origin_session_id,
          session_id: this.session_id,
          run_id: rid,
          target: this.target,
          branch_id: this.active_branch_id,
          ...(treeHints.parent_message_id !== undefined ? { parent_message_id: treeHints.parent_message_id } : {}),
          ...(treeHints.edited_from_id ? { edited_from_id: treeHints.edited_from_id } : {}),
        };
        this.tree.upsertMessage(userMsg, { branchId: this.active_branch_id, select: true });
        this._rebuildIndexes();
      }
    }

    if (mid != null && ['message.started', 'assistant.delta', 'assistant.completed'].includes(name)) {
      let message = this.assistants.get(assistKey);
      if (!message) {
        message = {
          message_id: null,
          native_identity: 'pending',
          stream_message_id: mid,
          local_key: `${rid}:${mid}`,
          presentation_key: `${rid}:${mid}`,
          id: `${rid}:${mid}`,
          origin_session_id: this.run_origin_session_id,
          session_id: this.session_id,
          run_id: rid,
          role: 'assistant',
          content: '',
          status: 'running',
          target: this.target,
          branch_id: this.active_branch_id,
          ...(treeHints.parent_message_id !== undefined ? { parent_message_id: treeHints.parent_message_id } : {}),
          ...(treeHints.edited_from_id ? { edited_from_id: treeHints.edited_from_id } : {}),
        };
        this.tree.upsertMessage(message, { branchId: this.active_branch_id, select: true });
        this._rebuildIndexes();
        message = this.assistants.get(assistKey) || message;
      }
      this.assistants.set(assistKey, message);
      message.session_id = this.session_id;
      if (p.refs && typeof p.refs === 'object') {
        message.refs = { ...(message.refs || {}), ...p.refs };
      }
      if (name === 'assistant.delta') message.content += p.delta || '';
      if (name === 'assistant.completed') {
        message.content = p.content ?? '';
        message.complete = true;
      }
    }

    if (name === 'tool.status') {
      const callId = String(p.call_id || `${rid}:tool`);
      const toolName = String(p.tool || '');
      let message = (assistKey ? this.assistants.get(assistKey) : null)
        || [...this.messages].reverse().find(m => m.run_id === rid && m.role === 'assistant');
      if (!message) {
        const wireId = mid ?? `${rid}:assistant`;
        message = {
          message_id: null,
          native_identity: 'pending',
          stream_message_id: wireId,
          local_key: `${rid}:${wireId}`,
          presentation_key: `${rid}:${wireId}`,
          id: `${rid}:${wireId}`,
          origin_session_id: this.run_origin_session_id,
          session_id: this.session_id,
          run_id: rid,
          role: 'assistant',
          content: '',
          status: 'running',
          target: this.target,
          tool_calls: [],
          branch_id: this.active_branch_id,
        };
        this.tree.upsertMessage(message, { branchId: this.active_branch_id, select: true });
        this._rebuildIndexes();
      }
      if (!Array.isArray(message.tool_calls)) message.tool_calls = [];
      if (!message.tool_calls.some(c => c.id === callId)) {
        message.tool_calls.push({ id: callId, function: { name: toolName, arguments: '' } });
      }
      if (p.status === 'ok' || p.status === 'failed') {
        const summary = p.status === 'failed'
          ? `ERROR: ${p.error || 'failed'}`
          : (p.result !== undefined ? (typeof p.result === 'string' ? p.result : JSON.stringify(p.result)) : 'ok');
        let branchTools = this.tool_messages_by_branch.get(this.active_branch_id);
        if (!branchTools) {
          branchTools = [];
          this.tool_messages_by_branch.set(this.active_branch_id, branchTools);
        }
        const existing = branchTools.find(m => m.role === 'tool' && m.session_id === this.session_id && m.tool_call_id === callId);
        if (existing) existing.content = summary;
        else {
          branchTools.push({
            role: 'tool',
            session_id: this.session_id,
            run_id: rid,
            branch_id: this.active_branch_id,
            tool_call_id: callId,
            name: toolName,
            content: summary,
          });
        }
        this._rebuildIndexes();
      }
    }

    this.identity(p.native_message_identity);
    this.identity(p.native_user_message_identity, 'user');

    let status = name.startsWith('run.') ? name.slice(4) : null;
    if (status === 'completed' && (p.cancelled || p.interrupted || p.unfinished || p.failed || p.error)) {
      status = p.cancelled || p.interrupted ? 'cancelled' : 'failed';
    }
    if (terminalStatuses.has(status)) {
      this.status = run.status = status;
      this.pending = false;
      this.error = p.error || p.reason || null;
      this.messages.filter(m => m.run_id === rid).forEach(m => { m.status = status; });
      if (rid) {
        this.lastActivityChanged = this.activityProjector.settleRun(rid, status, {
          sessionId: this.session_id,
          error: this.error,
          finishedAt: p.finished_at,
        }) || this.lastActivityChanged;
      }
    }
    if (name === 'error') {
      this.error = p.message || 'Run failed';
      if (rid) {
        this.lastActivityChanged = this.activityProjector.settleRun(rid, 'failed', {
          sessionId: this.session_id,
          error: this.error,
        }) || this.lastActivityChanged;
      } else {
        this.lastActivityChanged = this.activityProjector.settleAllRunning('failed', { error: this.error }) || this.lastActivityChanged;
      }
    }
    return true;
  }

  restore(history, run) {
    const safeHistory = history && typeof history === 'object' ? history : { data: [] };
    if (safeHistory.origin_session_id && !this._isInLineage(safeHistory.origin_session_id)) {
      return false;
    }
    if (safeHistory.session_id) {
      this.session_id = String(safeHistory.session_id);
      this._rememberSession(this.session_id);
      this.activityProjector.setSessionId(this.session_id);
    }
    const rows = Array.isArray(safeHistory.data) ? safeHistory.data : [];

    // Recover explicit native links before merging. No content/order correlation.
    for (const row of rows) {
      const link = row?.native_message_identity;
      if (link && String(link.message_id) === String(row.id) && link.session_id === row.session_id && link.role === row.role) {
        this.identity(link, row.role, { allowHistoricalRun: true });
      }
    }
    if (run) {
      this.identity(run.native_message_identity, 'assistant', { allowHistoricalRun: true });
      this.identity(run.native_user_message_identity, 'user', { allowHistoricalRun: true });
    }

    const knownMessages = [...this.tree.allMessages(), ...this.messages];
    const byId = new Map(
      knownMessages
        .filter(m => m.message_id != null)
        .map(m => [JSON.stringify([m.session_id, String(m.message_id)]), m]),
    );
    const restored = [];
    const restoredToolRows = [];
    let prevRestoredCanonicalId = null;

    for (const row of rows) {
      if (!row || row.id == null) continue;
      const sid = String(row.session_id || this.session_id);
      this._rememberSession(sid);
      const old = byId.get(JSON.stringify([sid, String(row.id)]));
      const link = row.native_message_identity;
      const key = old?.presentation_key || (`history:${sid}:${row.id}`);
      const displayMeta = parseDisplayMetadata(row.display_metadata);
      const metaMedia = displayMeta?.mimi_media_evidence_v1;
      const restoredRefs = row.refs || metaMedia?.bindings || metaMedia?.refs || old?.refs || null;
      const treeHints = extractTreeMeta(row);
      const rowBranch = treeHints.branch_id || old?.branch_id || DEFAULT_BRANCH_ID;
      const rowParent = treeHints.parent_message_id !== undefined
        ? treeHints.parent_message_id
        : (old?.parent_message_id !== undefined ? old.parent_message_id : prevRestoredCanonicalId);
      const rowEditedFrom = treeHints.edited_from_id ?? old?.edited_from_id ?? null;

      const message = {
        ...old,
        ...row,
        message_id: String(row.id),
        native_message_id: String(row.id),
        native_identity: 'verified',
        session_id: sid,
        local_key: key,
        presentation_key: key,
        ...(displayMeta ? { display_metadata: displayMeta } : {}),
        ...(restoredRefs ? { refs: restoredRefs } : {}),
        stream_message_id: old?.stream_message_id ?? (link?.role === 'assistant' ? link.stream_message_id : null),
        run_id: old?.run_id ?? link?.run_id,
        origin_session_id: old?.origin_session_id ?? link?.origin_session_id ?? sid,
        status: old?.status || link?.run_status || 'unknown',
        chat_app_preview: row.chat_app_preview === true,
        branch_id: rowBranch,
        parent_message_id: rowParent,
        edited_from_id: rowEditedFrom,
      };
      if (message.role === 'tool') {
        restoredToolRows.push(message);
      } else {
        restored.push(message);
        if (rowBranch === DEFAULT_BRANCH_ID) prevRestoredCanonicalId = message.message_id;
      }
    }

    for (const message of restored) {
      this.tree.upsertMessage(message, {
        branchId: message.branch_id,
        parentMessageId: message.parent_message_id,
        editedFromId: message.edited_from_id,
      });
    }
    if (restoredToolRows.length) {
      for (const toolRow of restoredToolRows) {
        const bid = toolRow.branch_id || DEFAULT_BRANCH_ID;
        const list = this.tool_messages_by_branch.get(bid) || [];
        const existingIdx = list.findIndex(t => t.tool_call_id === toolRow.tool_call_id && t.session_id === toolRow.session_id);
        if (existingIdx >= 0) list[existingIdx] = toolRow;
        else list.push(toolRow);
        this.tool_messages_by_branch.set(bid, list);
      }
    }

    // Keep unproven visible records pending, including successful terminal streams and incomplete streaming text.
    const activeBranch = this.active_branch_id;
    const restoredActive = restored.filter(r => (r.branch_id || DEFAULT_BRANCH_ID) === activeBranch);
    const retained = this.messages.filter(m =>
      (m.native_identity !== 'verified' || safeHistory.unavailable === true)
      && (m.branch_id || DEFAULT_BRANCH_ID) === activeBranch
      && !restoredActive.some(r => r.presentation_key === m.presentation_key),
    );

    if (this.tree.branches.size > 1) {
      // Preserve tree-projected active branch view when multiple branches exist.
      const treeActive = this._projectActiveMessages();
      const extraRetained = retained.filter(m => !treeActive.some(t => t.presentation_key === m.presentation_key));
      this.messages = [...treeActive, ...extraRetained];
    } else {
      const mergedTools = this.tool_messages_by_branch.get(activeBranch) || [];
      const combined = [...restoredActive, ...retained];
      for (const t of mergedTools) {
        if (!combined.some(m => m.role === 'tool' && m.tool_call_id === t.tool_call_id && m.session_id === t.session_id)) {
          combined.push(t);
        }
      }
      this.messages = combined;
    }

    this.assistants = new Map(
      this.messages
        .filter(m => m.role === 'assistant')
        .map(m => [JSON.stringify([m.run_id, m.stream_message_id]), m]),
    );

    if (run) {
      const runId = run.run_id || run.id || this.run_id;
      const runAllowedForActiveBranch = !runId || this.tree.canProjectRun(runId, this.active_branch_id);
      if (runAllowedForActiveBranch) {
        this.run_id = runId;
        const existingRun = runId ? this.runs.get(runId) : null;
        const incomingStatus = run.status || this.status;
        // Terminal state dominance: never regress an already terminal run back to running/unknown.
        const effectiveStatus = (existingRun && terminalStatuses.has(existingRun.status) && !terminalStatuses.has(incomingStatus))
          ? existingRun.status
          : incomingStatus;
        this.status = effectiveStatus;
        const incomingSeq = Number.isInteger(run.last_seq) ? run.last_seq : (Number.isInteger(run.seq) ? run.seq : -1);
        const mergedSeq = Math.max(existingRun?.seq ?? -1, incomingSeq);
        if (this.run_id) {
          this.runs.set(this.run_id, {
            ...(existingRun || {}),
            seq: mergedSeq,
            partial_seq: existingRun?.partial_seq ?? -1,
            status: effectiveStatus,
          });
          this.tree.bindRunToBranch(this.run_id, this.active_branch_id);
        }
        this.error = run.error || null;
        // Run output can recover content; it can never establish a row identity and never wipes
        // non-empty incomplete streaming text with an empty string.
        if (typeof run.output === 'string' && run.output.length > 0) {
          const m = this.messages.find(msg => msg.run_id === this.run_id && msg.role === 'assistant');
          if (m && (terminalStatuses.has(this.status) || run.output.length >= String(m.content || '').length)) {
            m.content = run.output;
          }
        }
        this.messages.filter(m => m.run_id === this.run_id).forEach(m => { m.status = this.status; });
      }
    }

    this.pending = !terminalStatuses.has(this.status) && this.status !== 'idle';
    this.activityProjector.restore(safeHistory, run, {
      sessionId: this.session_id,
      sessionStatus: this.status,
      error: this.error,
    });
    return true;
  }
}

export function sessionAPI(http) {
  return {
    list: () => http(`${CHAT_BASE}/sessions`),
    create: body => http(`${CHAT_BASE}/sessions`, { method: 'POST', body }),
    history: id => http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/messages`),
    run: (id, run_id) => http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/runs/${encodeURIComponent(run_id)}`),
    runEventsUrl: (id, run_id, { after_seq } = {}) => {
      const base = `${CHAT_BASE}/sessions/${encodeURIComponent(id)}/runs/${encodeURIComponent(run_id)}/events`;
      return Number.isInteger(after_seq) && after_seq >= 0 ? `${base}?after_seq=${after_seq}` : base;
    },
  };
}
