// SEAM-01: Canonical mimi-ui/1 SSE contract adapter for UI26 chat & GenUI.
// Preserves classic Hermes Session SSE events while translating mimi-ui/1 frames
// into normalized session/GenUI/capability/browser-handoff events.

export const UI_CONTRACT = 'mimi-ui/1';

export const UI_EVENT_TYPES = Object.freeze([
  'turn.started',
  'text.delta',
  'genui.block',
  'genui.state',
  'tool.status',
  'auth.required',
  'browser.handoff',
  'turn.completed',
  'turn.failed',
]);

const UI_EVENT_SET = new Set(UI_EVENT_TYPES);

const SECRET_KEYS = new Set([
  'password', 'passwd', 'secret', 'otp', 'code', 'token', 'access_token',
  'refresh_token', 'cookie', 'cookies', 'set_cookie', 'authorization',
  'headers', 'card_number', 'cvv', 'pan', 'pin', 'credential', 'api_key',
]);

export function stripSecrets(value) {
  if (!value || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map(stripSecrets);
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    if (SECRET_KEYS.has(k.toLowerCase())) continue;
    out[k] = stripSecrets(v);
  }
  return out;
}

export function isMimiUiEvent(event) {
  if (!event || typeof event !== 'object') return false;
  const raw = event.payload || event.data;
  if (raw && typeof raw === 'object' && raw.contract === UI_CONTRACT) return true;
  return typeof event.name === 'string' && UI_EVENT_SET.has(event.name);
}

export function normalizeGenuiFence(markup) {
  const text = typeof markup === 'string' ? markup : '';
  if (!text.trim()) return '';
  if (text.includes('```mimi-ui')) return text.endsWith('\n') ? text : `${text}\n`;
  const trimmed = text.endsWith('\n') ? text : `${text}\n`;
  return `\n\`\`\`mimi-ui\n${trimmed}\`\`\`\n`;
}

/**
 * Translate a `mimi-ui/1` SSE frame into:
 * - `sessionEvents`: 0..N classic U01/U13 events for `ChatSession` and `gu_renderer`
 * - `sideEvents`: 0..N typed domain events (`mimi-ui:event`, `capability:auth-required`, `browser:handoff`, `mimi-ui:state`)
 */
export function translateMimiUiEvent(event, { originSessionId, assistantContentForRun } = {}) {
  const envelope = event.payload || event.data || {};
  const type = String(envelope.type || event.name || '');
  if (!UI_EVENT_SET.has(type)) {
    return { recognized: false, sessionEvents: [event], sideEvents: [] };
  }
  const inner = envelope.contract === UI_CONTRACT && envelope.payload && typeof envelope.payload === 'object'
    ? envelope.payload
    : envelope;
  const session_id = String(envelope.session_id || inner.session_id || originSessionId || '');
  const run_id = String(envelope.run_id || inner.run_id || 'mimi-ui-run');
  const message_id = String(envelope.message_id || inner.message_id || `${run_id}:msg`);
  const state_revision = envelope.state_revision != null ? String(envelope.state_revision) : '0';
  const safeInner = stripSecrets(inner);

  const canonical = {
    contract: UI_CONTRACT,
    type,
    session_id,
    message_id,
    run_id,
    state_revision,
    payload: safeInner,
  };

  const sideEvents = [{ name: 'mimi-ui:event', payload: canonical }];
  const sessionEvents = [];

  switch (type) {
    case 'turn.started': {
      sessionEvents.push({
        name: 'run.started',
        payload: {
          session_id,
          run_id,
          ...(safeInner.user_message ? { user_message: safeInner.user_message } : {}),
        },
      });
      break;
    }
    case 'text.delta': {
      const delta = typeof safeInner.delta === 'string' ? safeInner.delta : String(safeInner.text ?? '');
      sessionEvents.push({
        name: 'assistant.delta',
        payload: { session_id, run_id, message_id, delta },
      });
      break;
    }
    case 'genui.block': {
      const rawMarkup = typeof safeInner.markup === 'string'
        ? safeInner.markup
        : typeof safeInner.raw_markup === 'string'
          ? safeInner.raw_markup
          : typeof safeInner.delta === 'string'
            ? safeInner.delta
            : '';
      const delta = normalizeGenuiFence(rawMarkup);
      if (delta) {
        sessionEvents.push({
          name: 'assistant.delta',
          payload: { session_id, run_id, message_id, delta },
        });
      }
      break;
    }
    case 'genui.state': {
      sideEvents.push({
        name: 'mimi-ui:state',
        payload: { session_id, run_id, message_id, state_revision, ...safeInner },
      });
      break;
    }
    case 'tool.status': {
      sessionEvents.push({
        name: 'tool.status',
        payload: {
          session_id,
          run_id,
          message_id,
          tool: String(safeInner.tool || safeInner.name || ''),
          call_id: String(safeInner.call_id || safeInner.id || `${run_id}:tool`),
          status: String(safeInner.status || 'running'),
          ...(safeInner.error ? { error: String(safeInner.error) } : {}),
          ...(safeInner.result !== undefined ? { result: safeInner.result } : {}),
        },
      });
      break;
    }
    case 'auth.required': {
      sideEvents.push({
        name: 'capability:auth-required',
        payload: {
          session_id,
          run_id,
          message_id,
          provider_id: String(safeInner.provider_id || safeInner.provider || safeInner.source || ''),
          auth_mode: String(safeInner.auth_mode || 'oauth'),
          reason: String(safeInner.reason || 'AUTH_REQUIRED'),
          manual_fallback_url: typeof safeInner.manual_fallback_url === 'string' ? safeInner.manual_fallback_url : null,
        },
      });
      break;
    }
    case 'browser.handoff': {
      sideEvents.push({
        name: 'browser:handoff',
        payload: {
          handoff_id: String(safeInner.handoff_id || ''),
          browser_app: String(safeInner.browser_app || 'ego_lite'),
          session_id: String(safeInner.session_id || session_id),
          reason: String(safeInner.reason || 'login'),
          target_url_origin: String(safeInner.target_url_origin || ''),
          status: String(safeInner.status || 'waiting_user'),
          run_id,
          message_id,
        },
      });
      break;
    }
    case 'turn.completed': {
      const prior = typeof assistantContentForRun === 'function' ? assistantContentForRun(run_id, message_id) : undefined;
      const finalContent = typeof safeInner.content === 'string'
        ? safeInner.content
        : typeof prior === 'string'
          ? prior
          : undefined;
      if (typeof finalContent === 'string') {
        sessionEvents.push({
          name: 'assistant.completed',
          payload: {
            session_id,
            run_id,
            message_id,
            content: finalContent,
            ...(safeInner.native_message_identity ? { native_message_identity: safeInner.native_message_identity } : {}),
          },
        });
      }
      sessionEvents.push({
        name: 'run.completed',
        payload: {
          session_id,
          run_id,
          message_id,
          ...(safeInner.native_message_identity ? { native_message_identity: safeInner.native_message_identity } : {}),
          ...(safeInner.native_user_message_identity ? { native_user_message_identity: safeInner.native_user_message_identity } : {}),
        },
      });
      break;
    }
    case 'turn.failed': {
      sessionEvents.push({
        name: 'run.failed',
        payload: {
          session_id,
          run_id,
          message_id,
          error: String(safeInner.reason || safeInner.error || 'Turn failed'),
        },
      });
      break;
    }
  }

  return { recognized: true, canonical, sessionEvents, sideEvents };
}
