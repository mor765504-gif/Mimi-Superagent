// Lifecycle routing & multi-session continuity coordinator.
// Core/native admission remains authoritative for every send.
import { ChatSession, terminalStatuses } from '../../shared/chat/session.js';

function matchesItem(item, session_id) {
  if (!item || typeof item !== 'object') return false;
  if (item.session_id === session_id || item.origin_session_id === session_id) return true;
  return Array.isArray(item.session_ids) && item.session_ids.includes(session_id);
}

function findRow(rows, session_id) {
  return rows.find(x => x && x.id === session_id)
    || rows.find(x => x && (x.origin_session_id === session_id || x.parent_session_id === session_id))
    || null;
}

export function conversationTarget(session_id, items = [], status, rows = []) {
  if (typeof session_id !== 'string' || !session_id.trim()) {
    throw Object.assign(Error('请选择已授权的真实会话'), { code: 'SESSION_REQUIRED' });
  }
  const safeItems = Array.isArray(items) ? items : [];
  const safeRows = Array.isArray(rows) ? rows : [];
  const item = safeItems.find(x => matchesItem(x, session_id));
  if (item && status === 'ready') return { view: item.resource_id, item };
  const row = findRow(safeRows, session_id);
  if (row?.conversation_kind === 'ordinary') return { view: 'mimi', item: null };
  if (status !== 'ready' || row?.conversation_kind === 'unknown' || ['group', 'side'].includes(row?.conversation_kind)) {
    throw Object.assign(Error('会话映射尚不可用，请重试群与侧聊读取'), { code: 'CONVERSATION_MAPPING_REQUIRED' });
  }
  if (!row) throw Object.assign(Error('请选择已授权的真实会话'), { code: 'SESSION_REQUIRED' });
  return { view: 'mimi', item: null };
}

/**
 * Multi-session coordinator preserving concurrent ChatSession instances,
 * session-rotation aliases, strict cross-session frame isolation, and
 * per-conversation draft / scroll / branch continuity across switches.
 */
export function createConversationCoordinator({ createSession = id => new ChatSession(id) } = {}) {
  const sessions = new Map(); // canonical or aliased session_id -> ChatSession
  const drafts = new Map(); // ChatSession -> string
  let activeSessionId = null;

  function get(sessionId) {
    if (typeof sessionId !== 'string' || !sessionId.trim()) {
      throw Object.assign(Error('请选择已授权的真实会话'), { code: 'SESSION_REQUIRED' });
    }
    const sid = sessionId.trim();
    let session = sessions.get(sid);
    if (!session) {
      session = createSession(sid);
      sessions.set(sid, session);
    }
    return session;
  }

  function aliasSession(originSessionId, rotatedSessionId) {
    const origin = typeof originSessionId === 'string' ? originSessionId.trim() : '';
    const rotated = typeof rotatedSessionId === 'string' ? rotatedSessionId.trim() : '';
    if (!origin || !rotated) return null;
    const session = get(origin);
    session._rememberSession?.(rotated);
    sessions.set(rotated, session);
    return session;
  }

  function resolveOwnerForEvent(event) {
    if (!event || typeof event !== 'object') return null;
    const p = event.payload || event.data || event;
    if (!p || typeof p !== 'object') return null;
    const originSid = typeof (p.origin_session_id ?? event.origin_session_id) === 'string'
      ? String(p.origin_session_id ?? event.origin_session_id).trim()
      : '';
    const sid = typeof (p.session_id ?? event.session_id) === 'string'
      ? String(p.session_id ?? event.session_id).trim()
      : '';

    const byOrigin = originSid ? sessions.get(originSid) : null;
    const bySession = sid ? sessions.get(sid) : null;

    // Cross-session conflict: origin and session point to two distinct ChatSession instances.
    if (byOrigin && bySession && byOrigin !== bySession) return null;
    if (byOrigin) return byOrigin;
    if (bySession) {
      if (originSid && !bySession._isInLineage?.(originSid)) return null;
      return bySession;
    }
    const targetSid = originSid || sid;
    return targetSid ? get(targetSid) : null;
  }

  function routeEvent(event) {
    const owner = resolveOwnerForEvent(event);
    if (!owner) return { applied: false, session: null };
    const applied = owner.apply(event);
    if (applied) {
      if (owner.session_id) sessions.set(owner.session_id, owner);
      if (owner.origin_session_id) sessions.set(owner.origin_session_id, owner);
    }
    return { applied, session: owner };
  }

  function setDraft(sessionId, text) {
    const session = get(sessionId);
    const val = String(text ?? '');
    drafts.set(session, val);
    session.draft = val;
    return val;
  }

  function getDraft(sessionId) {
    const session = get(sessionId);
    return drafts.has(session) ? drafts.get(session) : (session.draft || '');
  }

  function switchTo(sessionId, { saveDraft, saveScroll } = {}) {
    if (activeSessionId && sessions.has(activeSessionId)) {
      const prev = sessions.get(activeSessionId);
      if (typeof saveDraft === 'string') {
        drafts.set(prev, saveDraft);
        prev.draft = saveDraft;
      }
      if (saveScroll && typeof saveScroll === 'object') {
        prev.saveScrollState(saveScroll);
      }
    }
    const next = get(sessionId);
    activeSessionId = next.session_id;
    return {
      session: next,
      session_id: next.session_id,
      origin_session_id: next.origin_session_id,
      draft: drafts.has(next) ? drafts.get(next) : (next.draft || ''),
      scroll_state: next.getScrollState(),
      active_branch_id: next.active_branch_id,
      messages: next.messages,
    };
  }

  function hasActiveRun(sessionId) {
    const session = sessions.get(sessionId);
    if (!session || !session.run_id) return false;
    return !terminalStatuses.has(session.status) && session.status !== 'idle';
  }

  function listSessions() {
    return [...new Set(sessions.values())];
  }

  return {
    get,
    aliasSession,
    routeEvent,
    setDraft,
    getDraft,
    switchTo,
    hasActiveRun,
    listSessions,
    activeSessionId: () => activeSessionId,
  };
}
