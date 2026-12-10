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

export const COLLAB_UI_EVENT_TYPES = Object.freeze([
  'collab.plan',
  'collab.task.updated',
  'collab.worker.status',
  'collab.completed',
]);

export const ALL_UI_EVENT_TYPES = Object.freeze([
  ...UI_EVENT_TYPES,
  ...COLLAB_UI_EVENT_TYPES,
]);

const UI_EVENT_SET = new Set(ALL_UI_EVENT_TYPES);

const SECRET_KEYS = new Set([
  'password', 'passwd', 'pwd', 'secret', 'otp', 'totp', 'code', 'passcode',
  'token', 'access_token', 'refresh_token', 'id_token', 'session_token', 'bearer',
  'cookie', 'cookies', 'set_cookie', 'authorization', 'auth_header', 'headers',
  'card_number', 'cvv', 'cvc', 'pan', 'pin', 'credential', 'credentials',
  'api_key', 'apikey', 'private_key', 'client_secret',
]);

export const HIDDEN_REASONING_KEYS = new Set([
  'reasoning_content',
  'raw_reasoning',
  'cot',
  'chain_of_thought',
  'chain_of_thought_raw',
  'internal_monologue',
  'internal_reasoning',
  'hidden_reasoning',
  'thought_signature',
  'thinking_raw',
]);

const URL_SECRET_QUERY_KEYS = new Set([
  ...SECRET_KEYS,
  'key', 'sig', 'signature', 'auth', 'session', 'ticket',
]);

export function sanitizeUrlString(rawUrl, { originOnly = false } = {}) {
  if (typeof rawUrl !== 'string' || !rawUrl.trim()) return '';
  try {
    const parsed = new URL(rawUrl.trim());
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return originOnly ? '' : '';
    }
    parsed.username = '';
    parsed.password = '';
    if (originOnly) return parsed.origin;
    for (const key of [...parsed.searchParams.keys()]) {
      const lower = key.toLowerCase();
      if (URL_SECRET_QUERY_KEYS.has(lower) || lower.startsWith('utm_') || ['fbclid', 'gclid', 'msclkid', 'dclid'].includes(lower)) {
        parsed.searchParams.delete(key);
      }
    }
    parsed.hash = '';
    return parsed.toString();
  } catch {
    return '';
  }
}

const INLINE_CREDENTIAL_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
  /\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|id_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&"',;]+)/gi,
  /\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,})\b/g,
];

function stripSecretString(str) {
  if (/^https?:\/\//i.test(str.trim()) && !/\s/.test(str.trim())) {
    return sanitizeUrlString(str) || str;
  }
  let out = str;
  out = out.replace(INLINE_CREDENTIAL_PATTERNS[0], 'Bearer [REDACTED]');
  out = out.replace(INLINE_CREDENTIAL_PATTERNS[1], '$1$2[REDACTED]');
  out = out.replace(INLINE_CREDENTIAL_PATTERNS[2], '[REDACTED]');
  out = out.replace(/(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi, '$1');
  return out;
}

const VERBATIM_TEXT_KEYS = new Set(['delta', 'content', 'markup', 'raw_markup', 'text']);

export function stripSecrets(value, keyHint = '') {
  if (typeof value === 'string') {
    return VERBATIM_TEXT_KEYS.has(keyHint) ? value : stripSecretString(value);
  }
  if (!value || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map(item => stripSecrets(item, keyHint));
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    const lower = k.toLowerCase();
    if (SECRET_KEYS.has(lower) || HIDDEN_REASONING_KEYS.has(lower)) continue;
    out[k] = stripSecrets(v, lower);
  }
  return out;
}

function parseIntCursor(value) {
  if (Number.isInteger(value)) return value;
  if (typeof value === 'string' && /^\d+$/.test(value.trim())) {
    const parsed = Number.parseInt(value.trim(), 10);
    if (Number.isSafeInteger(parsed)) return parsed;
  }
  return undefined;
}

function pickTreeLineage(safeInner, envelope = {}) {
  const lineage = {};
  for (const key of ['parent_message_id', 'branch_id', 'edited_from_id', 'regenerated_from_id']) {
    const raw = envelope[key] ?? safeInner[key];
    if (typeof raw === 'string' && raw.trim()) lineage[key] = raw.trim();
    else if (typeof raw === 'number' && Number.isSafeInteger(raw)) lineage[key] = String(raw);
  }
  return lineage;
}

function pickSafeActivityMeta(safeInner, envelope = {}, rawEvent = {}) {
  const meta = {};
  const seq = parseIntCursor(envelope.seq)
    ?? parseIntCursor(safeInner.seq)
    ?? parseIntCursor(rawEvent.seq)
    ?? parseIntCursor(rawEvent.id);
  if (seq !== undefined) meta.seq = seq;

  const reasoningSummary = safeInner.reasoning_summary ?? safeInner.thinking_summary;
  if (typeof reasoningSummary === 'string' && reasoningSummary.trim()) {
    meta.reasoning_summary = reasoningSummary.trim();
  } else if (reasoningSummary && typeof reasoningSummary === 'object' && !Array.isArray(reasoningSummary)) {
    meta.reasoning_summary = reasoningSummary;
  }

  const rawSources = safeInner.sources ?? safeInner.citations;
  if (Array.isArray(rawSources) && rawSources.length) {
    meta.sources = rawSources;
  }

  for (const key of [
    'provider',
    'agent_id',
    'agent_name',
    'seat_id',
    'task_id',
    'attempt_id',
    'parent_task_id',
    'model',
    'mcp_server',
    'skill_name',
    'activity_type',
    'activity_id',
    'title',
    'summary',
  ]) {
    if (typeof safeInner[key] === 'string' && safeInner[key].trim()) {
      meta[key] = safeInner[key].trim();
    }
  }

  if (Number.isInteger(safeInner.completed_count)) meta.completed_count = safeInner.completed_count;
  if (Number.isInteger(safeInner.total_count)) meta.total_count = safeInner.total_count;
  if (safeInner.avatar_spec && typeof safeInner.avatar_spec === 'object' && !Array.isArray(safeInner.avatar_spec)) {
    meta.avatar_spec = safeInner.avatar_spec;
  }

  if (!meta.mcp_server) {
    if (typeof safeInner.mcp === 'string' && safeInner.mcp.trim()) meta.mcp_server = safeInner.mcp.trim();
    else if (safeInner.mcp && typeof safeInner.mcp === 'object') meta.mcp = safeInner.mcp;
  } else if (safeInner.mcp && typeof safeInner.mcp === 'object') {
    meta.mcp = safeInner.mcp;
  }

  if (!meta.skill_name) {
    if (typeof safeInner.skill === 'string' && safeInner.skill.trim()) meta.skill_name = safeInner.skill.trim();
    else if (safeInner.skill && typeof safeInner.skill === 'object') meta.skill = safeInner.skill;
  } else if (safeInner.skill && typeof safeInner.skill === 'object') {
    meta.skill = safeInner.skill;
  }

  for (const key of ['memory', 'recall', 'search', 'external_agent', 'oar', 'task_recovery', 'result_capsule']) {
    if (safeInner[key] !== undefined && safeInner[key] !== null && safeInner[key] !== false) {
      meta[key] = safeInner[key];
    }
  }

  if (safeInner.started_at !== undefined && safeInner.started_at !== null && safeInner.started_at !== '') {
    meta.started_at = safeInner.started_at;
  }
  if (safeInner.finished_at !== undefined && safeInner.finished_at !== null && safeInner.finished_at !== '') {
    meta.finished_at = safeInner.finished_at;
  }
  return meta;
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
  const origin_session_id = String(
    envelope.origin_session_id
    || inner.origin_session_id
    || event.origin_session_id
    || originSessionId
    || session_id
    || '',
  );
  const run_id = String(envelope.run_id || inner.run_id || 'mimi-ui-run');
  const message_id = String(envelope.message_id || inner.message_id || `${run_id}:msg`);
  const state_revision = envelope.state_revision != null ? String(envelope.state_revision) : '0';
  const safeInner = stripSecrets(inner);
  const safeMeta = pickSafeActivityMeta(safeInner, envelope, event);
  const treeLineage = pickTreeLineage(safeInner, envelope);

  const canonical = {
    contract: UI_CONTRACT,
    type,
    session_id,
    origin_session_id,
    message_id,
    run_id,
    state_revision,
    ...(safeMeta.seq !== undefined ? { seq: safeMeta.seq } : {}),
    ...treeLineage,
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
          origin_session_id,
          run_id,
          ...safeMeta,
          ...treeLineage,
          ...(safeInner.user_message ? { user_message: safeInner.user_message } : {}),
        },
      });
      break;
    }
    case 'text.delta': {
      const delta = typeof safeInner.delta === 'string' ? safeInner.delta : String(safeInner.text ?? '');
      sessionEvents.push({
        name: 'assistant.delta',
        payload: { session_id, origin_session_id, run_id, message_id, delta, ...safeMeta, ...treeLineage },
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
          payload: { session_id, origin_session_id, run_id, message_id, delta, ...safeMeta, ...treeLineage },
        });
      }
      break;
    }
    case 'genui.state': {
      sideEvents.push({
        name: 'mimi-ui:state',
        payload: { session_id, origin_session_id, run_id, message_id, state_revision, ...treeLineage, ...safeInner },
      });
      const mediaRefs = safeInner.state_key === 'mimi_media_evidence_v1'
        ? (safeInner.refs || safeInner.bindings || safeInner.state?.bindings || safeInner.value?.bindings || null)
        : (safeInner.refs || null);
      if (mediaRefs && typeof mediaRefs === 'object') {
        sideEvents.push({
          name: 'genui:refs',
          payload: { session_id, origin_session_id, run_id, message_id, refs: mediaRefs },
        });
      }
      break;
    }
    case 'tool.status': {
      sessionEvents.push({
        name: 'tool.status',
        payload: {
          session_id,
          origin_session_id,
          run_id,
          message_id,
          tool: String(safeInner.tool || safeInner.name || ''),
          call_id: String(safeInner.call_id || safeInner.id || `${run_id}:tool`),
          status: String(safeInner.status || 'running'),
          ...safeMeta,
          ...treeLineage,
          ...(safeInner.args !== undefined ? { args: safeInner.args } : {}),
          ...(safeInner.arguments !== undefined ? { arguments: safeInner.arguments } : {}),
          ...(safeInner.error ? { error: String(safeInner.error) } : {}),
          ...(safeInner.result !== undefined ? { result: safeInner.result } : {}),
        },
      });
      const toolBindings = safeInner.bindings || safeInner.search?.bindings || safeInner.result?.bindings || safeInner.result?.refs;
      if (toolBindings && typeof toolBindings === 'object') {
        sideEvents.push({
          name: 'genui:refs',
          payload: { session_id, origin_session_id, run_id, message_id, refs: toolBindings },
        });
      }
      break;
    }
    case 'auth.required': {
      sideEvents.push({
        name: 'capability:auth-required',
        payload: {
          session_id,
          origin_session_id,
          run_id,
          message_id,
          provider_id: String(safeInner.provider_id || safeInner.provider || safeInner.source || ''),
          auth_mode: String(safeInner.auth_mode || 'oauth'),
          reason: String(safeInner.reason || 'AUTH_REQUIRED'),
          manual_fallback_url: typeof safeInner.manual_fallback_url === 'string' ? safeInner.manual_fallback_url : null,
          ...safeMeta,
          ...treeLineage,
        },
      });
      break;
    }
    case 'browser.handoff': {
      const rawOrigin = typeof safeInner.target_url_origin === 'string' ? safeInner.target_url_origin : '';
      const cleanOrigin = sanitizeUrlString(rawOrigin, { originOnly: true });
      sideEvents.push({
        name: 'browser:handoff',
        payload: {
          handoff_id: String(safeInner.handoff_id || ''),
          browser_app: String(safeInner.browser_app || 'mimi_browser'),
          session_id: String(safeInner.session_id || session_id),
          origin_session_id,
          reason: String(safeInner.reason || 'login'),
          target_url_origin: cleanOrigin,
          status: String(safeInner.status || 'waiting_user'),
          ...(safeInner.provider_id ? { provider_id: String(safeInner.provider_id) } : {}),
          ...safeMeta,
          ...treeLineage,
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
      const terminalFlags = {};
      if (safeInner.cancelled === true || safeInner.status === 'cancelled') terminalFlags.cancelled = true;
      if (safeInner.interrupted === true) terminalFlags.interrupted = true;
      if (safeInner.unfinished === true) terminalFlags.unfinished = true;
      if (safeInner.failed === true || safeInner.status === 'failed') terminalFlags.failed = true;
      if (safeInner.error) terminalFlags.error = String(safeInner.error);
      if (safeInner.reason) terminalFlags.reason = String(safeInner.reason);

      if (typeof finalContent === 'string') {
        sessionEvents.push({
          name: 'assistant.completed',
          payload: {
            session_id,
            origin_session_id,
            run_id,
            message_id,
            content: finalContent,
            ...(safeMeta.seq !== undefined ? { seq: safeMeta.seq, _same_frame_partial: true } : {}),
            ...treeLineage,
            ...terminalFlags,
            ...(safeInner.native_message_identity ? { native_message_identity: safeInner.native_message_identity } : {}),
          },
        });
      }
      sessionEvents.push({
        name: 'run.completed',
        payload: {
          session_id,
          origin_session_id,
          run_id,
          message_id,
          ...safeMeta,
          ...treeLineage,
          ...terminalFlags,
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
          origin_session_id,
          run_id,
          message_id,
          ...safeMeta,
          ...treeLineage,
          error: String(safeInner.reason || safeInner.error || 'Turn failed'),
        },
      });
      break;
    }
    case 'collab.plan':
    case 'collab.task.updated':
    case 'collab.worker.status':
    case 'collab.completed': {
      const collabSideMap = {
        'collab.plan': 'collab:plan',
        'collab.task.updated': 'collab:task-updated',
        'collab.worker.status': 'collab:worker-status',
        'collab.completed': 'collab:completed',
      };
      sideEvents.push({
        name: collabSideMap[type],
        payload: {
          session_id,
          origin_session_id,
          run_id,
          message_id,
          ...safeMeta,
          ...treeLineage,
          ...safeInner,
        },
      });
      break;
    }
  }

  return { recognized: true, canonical, sessionEvents, sideEvents };
}
