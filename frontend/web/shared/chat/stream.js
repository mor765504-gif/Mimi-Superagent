// Hermes Session SSE & VNext17 Seam-2 cursor reconnect / snapshot fallback.
// Reconnect NEVER re-POSTs accepted user messages.
import { isMimiUiEvent, translateMimiUiEvent } from './mimi-ui-events.js';
import { CHAT_BASE, terminalStatuses } from './session.js';

export async function* parseSSE(response) {
  if (!response.body) throw new Error('Streaming response has no body');
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '', name = 'message', data = [], id, firstLine = true;
  function line(value) {
    if (firstLine) {
      firstLine = false;
      if (value.charCodeAt(0) === 0xFEFF) value = value.slice(1);
    }
    if (value === '') {
      const payload = data.length ? JSON.parse(data.join('\n')) : null;
      const event = data.length ? { name, data: payload, payload, ...(id === undefined ? {} : { id }) } : null;
      name = 'message'; data = []; id = undefined;
      return event;
    }
    if (value.startsWith(':')) return null;
    const at = value.indexOf(':'), key = at < 0 ? value : value.slice(0, at);
    let text = at < 0 ? '' : value.slice(at + 1); if (text.startsWith(' ')) text = text.slice(1);
    if (key === 'event') name = text;
    if (key === 'data') data.push(text);
    if (key === 'id') id = text;
    return null;
  }
  let ended = false;
  try {
    while (!ended) {
      const { value, done } = await reader.read(); ended = done;
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      let match;
      while ((match = /\r\n|\r|\n/.exec(buffer))) {
        if (!ended && match[0] === '\r' && match.index === buffer.length - 1) break;
        const event = line(buffer.slice(0, match.index)); buffer = buffer.slice(match.index + match[0].length);
        if (event) yield event;
      }
    }
    // An incomplete frame is not a terminal event.
  } finally { if (!ended) await reader.cancel(); reader.releaseLock(); }
}

export async function sessionStream(path, body, { fetch: fetcher = globalThis.fetch, signal } = {}) {
  const response = await fetcher(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    let payload; try { payload = await response.json(); } catch { payload = {}; }
    const error = new Error(payload.error?.message || payload.message || `Chat rejected (${response.status})`);
    Object.assign(error, {
      status: response.status,
      code: payload.error?.code || payload.code || 'CHAT_REJECTED',
      details: payload.error?.details ?? payload.details,
    });
    throw error;
  }
  if (!response.headers.get('content-type')?.startsWith('text/event-stream')) throw new Error('Expected Session SSE');
  return response;
}

export function buildRunEventsUrl(sessionId, runId, { afterSeq, chatBase = CHAT_BASE } = {}) {
  const base = `${chatBase}/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/events`;
  if (Number.isInteger(afterSeq) && afterSeq >= 0) {
    return `${base}?after_seq=${afterSeq}`;
  }
  return base;
}

export async function runEventsStream(path, { afterSeq, lastEventId, fetch: fetcher = globalThis.fetch, signal } = {}) {
  let targetUrl = path;
  if (Number.isInteger(afterSeq) && afterSeq >= 0 && !/[?&]after_seq=/.test(targetUrl)) {
    targetUrl += `${targetUrl.includes('?') ? '&' : '?'}after_seq=${afterSeq}`;
  }
  const headers = { Accept: 'text/event-stream' };
  const cursorHeader = lastEventId ?? (Number.isInteger(afterSeq) && afterSeq >= 0 ? String(afterSeq) : null);
  if (cursorHeader !== null && cursorHeader !== undefined && String(cursorHeader).length > 0) {
    headers['Last-Event-ID'] = String(cursorHeader);
  }
  const response = await fetcher(targetUrl, {
    method: 'GET',
    credentials: 'same-origin',
    headers,
    signal,
  });
  if (!response.ok) {
    let payload; try { payload = await response.json(); } catch { payload = {}; }
    const error = new Error(payload.error?.message || `Run events unavailable (${response.status})`);
    Object.assign(error, { status: response.status, code: payload.error?.code || 'RUN_EVENTS_UNAVAILABLE', details: payload.error?.details });
    throw error;
  }
  if (!response.headers.get('content-type')?.startsWith('text/event-stream')) {
    const error = new Error('Expected Run Events SSE');
    Object.assign(error, { status: response.status, code: 'INVALID_SSE_CONTENT_TYPE' });
    throw error;
  }
  return response;
}

/**
 * Normalize an incoming SSE frame from either `/chat/stream` (named Session SSE / mimi-ui/1)
 * or `/runs/{rid}/events` (Hermes unnamed JSON `{"event": ...}` frames) into `{ name, payload }`.
 */
export function normalizeStreamFrame(rawEvent, { sessionId, originSessionId, runId } = {}) {
  if (!rawEvent || typeof rawEvent !== 'object') return null;
  const p = rawEvent.payload || rawEvent.data;
  if (!p || typeof p !== 'object') return rawEvent;

  let name = rawEvent.name;
  let normalizedPayload = { ...p };
  if ((name === 'message' || !name) && typeof p.event === 'string' && p.event) {
    const rawName = p.event;
    if (rawName === 'message.delta') {
      name = 'assistant.delta';
      if (normalizedPayload.message_id == null) normalizedPayload.message_id = `${p.run_id || runId || 'run'}:assistant`;
    } else if (rawName === 'run.interrupted') {
      name = 'run.cancelled';
      normalizedPayload.interrupted = true;
    } else if (rawName === 'tool.started' || rawName === 'tool.completed' || rawName === 'tool.failed') {
      name = 'tool.status';
      normalizedPayload.status = rawName === 'tool.started' ? 'running' : (rawName === 'tool.failed' || p.error ? 'failed' : 'ok');
      if (p.preview !== undefined && normalizedPayload.result === undefined && rawName === 'tool.completed') {
        normalizedPayload.result = p.preview;
      }
    } else {
      name = rawName;
    }
  }

  if (!normalizedPayload.session_id && sessionId) normalizedPayload.session_id = sessionId;
  if (!normalizedPayload.origin_session_id && originSessionId) normalizedPayload.origin_session_id = originSessionId;
  if (!normalizedPayload.run_id && runId) normalizedPayload.run_id = runId;
  if (!Number.isInteger(normalizedPayload.seq) && typeof rawEvent.id === 'string' && /^\d+$/.test(rawEvent.id.trim())) {
    const parsed = Number.parseInt(rawEvent.id.trim(), 10);
    if (Number.isSafeInteger(parsed)) normalizedPayload.seq = parsed;
  }

  return {
    ...rawEvent,
    name,
    data: normalizedPayload,
    payload: normalizedPayload,
  };
}

/**
 * Reconnect to a live/recently-settled run via GET `/runs/{rid}/events?after_seq=<cursor>`
 * and fall back to authoritative `run` + `history` snapshot restore when SSE replay is
 * unavailable or incomplete. Never re-POSTs accepted user messages.
 */
export async function reconnectRunStream({
  session,
  sessionId,
  runId,
  api,
  chatBase = CHAT_BASE,
  fetch: fetcher = globalThis.fetch,
  afterSeq,
  onEvent = () => {},
  onSideEvent = () => {},
  signal,
} = {}) {
  if (!session) throw new Error('ChatSession is required for reconnectRunStream');
  const originSid = String(sessionId || session.origin_session_id || session.session_id || '');
  const rid = String(runId || session.run_id || '');
  if (!originSid || !rid) throw new Error('sessionId and runId are required for reconnectRunStream');

  const cursor = Number.isInteger(afterSeq) && afterSeq >= 0 ? afterSeq : session.lastSeqFor(rid);
  let appliedEvents = 0;
  let sseConnected = false;
  let fallbackReason = null;

  try {
    const url = api && typeof api.runEventsUrl === 'function'
      ? api.runEventsUrl(originSid, rid, { after_seq: cursor })
      : buildRunEventsUrl(originSid, rid, { afterSeq: cursor, chatBase });
    const response = await runEventsStream(url, { afterSeq: cursor, fetch: fetcher, signal });
    sseConnected = true;

    for await (const rawEvent of parseSSE(response)) {
      let sessionEvents = [];
      if (isMimiUiEvent(rawEvent)) {
        const translated = translateMimiUiEvent(rawEvent, {
          originSessionId: originSid,
          assistantContentForRun: (r, m) => session.assistants.get(JSON.stringify([r, m]))?.content,
        });
        sessionEvents = translated.sessionEvents;
        if (!sessionEvents.length && translated.canonical) {
          session.observeUiEvent(translated.canonical);
        }
        for (const side of translated.sideEvents) {
          onSideEvent(side.name, { ...side.payload, origin_session_id: originSid });
        }
      } else {
        const normalized = normalizeStreamFrame(rawEvent, {
          sessionId: session.session_id || originSid,
          originSessionId: originSid,
          runId: rid,
        });
        if (normalized) sessionEvents = [normalized];
      }

      for (const ev of sessionEvents) {
        if (!session.apply(ev)) continue;
        appliedEvents += 1;
        onEvent(ev);
      }
    }

    if (!terminalStatuses.has(session.status)) {
      fallbackReason = 'SSE_ENDED_BEFORE_TERMINAL';
    }
  } catch (err) {
    fallbackReason = err?.code || (err?.status ? `HTTP_${err.status}` : 'SSE_RECONNECT_FAILED');
  }

  let usedSnapshot = false;
  if (api && (fallbackReason !== null || terminalStatuses.has(session.status))) {
    let runSnap = null;
    let histSnap = null;
    try {
      if (typeof api.run === 'function') runSnap = await api.run(originSid, rid);
    } catch {
      runSnap = null;
    }
    try {
      if (typeof api.history === 'function') histSnap = await api.history(originSid);
    } catch {
      histSnap = runSnap ? { data: [], unavailable: true } : null;
    }
    if (histSnap || runSnap) {
      session.restore(histSnap || { data: [], unavailable: true }, runSnap);
      usedSnapshot = true;
    }
  }

  const mode = !sseConnected
    ? 'snapshot_fallback'
    : (usedSnapshot && fallbackReason !== null ? 'sse_then_snapshot' : 'sse');

  return {
    mode,
    replay_complete: sseConnected && fallbackReason === null && terminalStatuses.has(session.status),
    after_seq: cursor,
    last_seq: session.lastSeqFor(rid),
    applied_events: appliedEvents,
    status: session.status,
    session_id: session.session_id,
    origin_session_id: originSid,
    run_id: rid,
    fallback_reason: fallbackReason,
    resent_user_message: false,
  };
}
