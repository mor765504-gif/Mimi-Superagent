// SEAM-2 (VNext17-W04 / V15-UI03): Canonical Live Activity Projector.
// Projects classic Hermes Session SSE events, `/v1/runs/{rid}/events` SSE frames,
// and `mimi-ui/1` frames into stable, deduplicated `ActivityItem` records keyed
// by `(session_id, run_id, activity_id)` without fabricating stages, domains,
// durations, tool outputs, or progress, and without leaking or fabricating CoT
// or credentials. AG-UI taxonomy is used as a coverage reference only; `mimi-ui/1`
// remains the sole UI contract.

import { UI_CONTRACT, stripSecrets, sanitizeUrlString } from './mimi-ui-events.js';

export const ACTIVITY_TYPES = Object.freeze([
  'reasoning',
  'memory',
  'search',
  'source_read',
  'mcp',
  'skill',
  'tool',
  'external_agent',
  'auth_wait',
  'browser_handoff',
  'task_recovery',
  'generic',
]);

export const ACTIVITY_STATUSES = Object.freeze([
  'running',
  'completed',
  'failed',
  'waiting_user',
  'cancelled',
  'unknown',
]);

/**
 * Explicit VNext17-W04 event coverage matrix mapping real Mimi/Hermes runtime events
 * and AG-UI reference event classes onto `mimi-ui/1` activity projection.
 * Reference only: AG-UI never replaces `mimi-ui/1`.
 */
export const ACTIVITY_EVENT_COVERAGE = Object.freeze([
  Object.freeze({
    event_class: 'run',
    ag_ui_reference: Object.freeze(['RUN_STARTED', 'STEP_STARTED', 'STEP_FINISHED']),
    mimi_ui_events: Object.freeze(['turn.started']),
    runtime_events: Object.freeze([
      'run.started',
      'run.queued',
      'run.stopping',
      'run.steered',
      'dispatch.accepted',
      'step.started',
      'step.completed',
      'step.failed',
    ]),
    projected_types: Object.freeze(['generic']),
    projected_statuses: Object.freeze(['running', 'completed', 'failed', 'cancelled']),
  }),
  Object.freeze({
    event_class: 'text',
    ag_ui_reference: Object.freeze([
      'TEXT_MESSAGE_START',
      'TEXT_MESSAGE_CONTENT',
      'TEXT_MESSAGE_END',
      'REASONING_START',
      'REASONING_MESSAGE_START',
      'REASONING_MESSAGE_CONTENT',
      'REASONING_MESSAGE_END',
      'REASONING_END',
      'REASONING_ENCRYPTED_VALUE',
    ]),
    mimi_ui_events: Object.freeze(['text.delta', 'genui.block']),
    runtime_events: Object.freeze([
      'message.started',
      'assistant.delta',
      'message.delta',
      'message.interim',
      'assistant.commentary',
      'assistant.completed',
      'reasoning.summary',
      'reasoning.summary.delta',
      'reasoning.summary.done',
      'response.reasoning_summary_text.delta',
      'response.reasoning_summary_text.done',
      'response.reasoning_summary_part.done',
      'response.output_item.added',
      'response.output_item.done',
    ]),
    suppressed_hidden_cot_events: Object.freeze([
      'reasoning.available',
      'reasoning.delta',
      'thinking.delta',
      'subagent.thinking',
      '_thinking',
    ]),
    projected_types: Object.freeze(['reasoning']),
    projected_statuses: Object.freeze(['running', 'completed']),
  }),
  Object.freeze({
    event_class: 'tool',
    ag_ui_reference: Object.freeze([
      'TOOL_CALL_START',
      'TOOL_CALL_ARGS',
      'TOOL_CALL_END',
      'TOOL_CALL_RESULT',
    ]),
    mimi_ui_events: Object.freeze(['tool.status']),
    runtime_events: Object.freeze([
      'tool.started',
      'tool.progress',
      'tool.completed',
      'tool.failed',
      'tool.output_risk',
    ]),
    projected_types: Object.freeze([
      'tool',
      'search',
      'source_read',
      'mcp',
      'skill',
      'memory',
      'external_agent',
      'task_recovery',
      'browser_handoff',
    ]),
    projected_statuses: Object.freeze(['running', 'completed', 'failed', 'waiting_user', 'cancelled', 'unknown']),
  }),
  Object.freeze({
    event_class: 'state',
    ag_ui_reference: Object.freeze(['STATE_SNAPSHOT', 'STATE_DELTA', 'MESSAGES_SNAPSHOT']),
    mimi_ui_events: Object.freeze(['genui.state', 'mimi-ui:state']),
    runtime_events: Object.freeze(['state.snapshot', 'state.delta']),
    projected_types: Object.freeze(['reasoning', 'memory', 'search', 'external_agent', 'auth_wait', 'task_recovery']),
    projected_statuses: Object.freeze(['running', 'completed', 'failed', 'waiting_user', 'cancelled', 'unknown']),
  }),
  Object.freeze({
    event_class: 'activity',
    ag_ui_reference: Object.freeze(['ACTIVITY_SNAPSHOT', 'ACTIVITY_DELTA']),
    mimi_ui_events: Object.freeze(['genui.state']),
    runtime_events: Object.freeze([
      'activity.snapshot',
      'activity.delta',
      'activity.started',
      'activity.updated',
      'activity.completed',
    ]),
    projected_types: Object.freeze(ACTIVITY_TYPES),
    projected_statuses: Object.freeze(ACTIVITY_STATUSES),
  }),
  Object.freeze({
    event_class: 'subagent',
    ag_ui_reference: Object.freeze(['CUSTOM:subagent', 'STEP_STARTED', 'STEP_FINISHED']),
    mimi_ui_events: Object.freeze(['tool.status', 'genui.state', 'collab.plan', 'collab.task.updated', 'collab.worker.status']),
    runtime_events: Object.freeze([
      'subagent.spawn_requested',
      'subagent.start',
      'subagent.started',
      'subagent.progress',
      'subagent_progress',
      'subagent.tool',
      'subagent.text',
      'subagent.complete',
      'subagent.completed',
      'subagent.failed',
      'subagent.cancelled',
      'collab.plan',
      'collab.task.updated',
      'collab.worker.status',
    ]),
    projected_types: Object.freeze(['external_agent']),
    projected_statuses: Object.freeze(['running', 'completed', 'failed', 'waiting_user', 'cancelled', 'unknown']),
  }),
  Object.freeze({
    event_class: 'waiting_approval_takeover',
    ag_ui_reference: Object.freeze(['CUSTOM:interrupt', 'CUSTOM:approval', 'CUSTOM:takeover']),
    mimi_ui_events: Object.freeze(['auth.required', 'browser.handoff']),
    runtime_events: Object.freeze([
      'capability:auth-required',
      'capability:auth-resolved',
      'auth.resolved',
      'approval.request',
      'approval.pending',
      'approval:pending',
      'approval.responded',
      'approval.resolved',
      'approval:updated',
      'browser:handoff',
      'browser:handoff-resumed',
      'browser:handoff-cancelled',
      'gui.takeover',
      'desktop.takeover',
      'takeover.requested',
      'takeover.resumed',
      'takeover.cancelled',
    ]),
    projected_types: Object.freeze(['auth_wait', 'browser_handoff', 'tool', 'external_agent']),
    projected_statuses: Object.freeze(['waiting_user', 'completed', 'cancelled', 'failed']),
  }),
  Object.freeze({
    event_class: 'cancelled_failed_unknown',
    ag_ui_reference: Object.freeze(['RUN_ERROR']),
    mimi_ui_events: Object.freeze(['turn.failed']),
    runtime_events: Object.freeze([
      'run.cancelled',
      'turn.cancelled',
      'run.failed',
      'run.interrupted',
      'error',
      'done',
    ]),
    projected_types: Object.freeze(ACTIVITY_TYPES),
    projected_statuses: Object.freeze(['cancelled', 'failed', 'unknown']),
  }),
  Object.freeze({
    event_class: 'completed',
    ag_ui_reference: Object.freeze(['RUN_FINISHED']),
    mimi_ui_events: Object.freeze(['turn.completed', 'collab.completed']),
    runtime_events: Object.freeze(['run.completed', 'collab.completed']),
    projected_types: Object.freeze(ACTIVITY_TYPES),
    projected_statuses: Object.freeze(['completed']),
  }),
]);

const ACTIVITY_TYPE_SET = new Set(ACTIVITY_TYPES);
const ACTIVITY_STATUS_SET = new Set(ACTIVITY_STATUSES);
export const COLLAB_STATUSES = Object.freeze([
  'idle',
  'thinking',
  'running',
  'done',
  'blocked',
  'wait_auth',
  'sleeping',
  'cancelled',
]);
const COLLAB_STATUS_SET = new Set(COLLAB_STATUSES);
const STRICT_COLLAB_TERMINAL_STATUSES = new Set(['done', 'blocked', 'cancelled']);
export const TERMINAL_ACTIVITY_STATUSES = Object.freeze(
  new Set(['completed', 'failed', 'cancelled', 'unknown']),
);

const STRICT_TERMINAL_STATUSES = new Set(['completed', 'failed', 'cancelled']);
const DOMAIN_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i;

const EXTRA_HIDDEN_COT_KEYS = new Set([
  'reasoning_content',
  'reasoning_details',
  'raw_reasoning',
  'cot',
  'chain_of_thought',
  'chain_of_thought_raw',
  'internal_monologue',
  'internal_reasoning',
  'hidden_reasoning',
  'thought_signature',
  'thinking_raw',
  'raw_thinking',
  'encrypted_content',
  'reasoning_encrypted_value',
  'redacted_thinking',
  'thinking_blocks',
  'scratchpad',
  'reasoning_scratchpad',
]);

const HIDDEN_BLOCK_TYPES = new Set([
  'thinking',
  'redacted_thinking',
  'reasoning_encrypted',
  'encrypted_reasoning',
  'internal_monologue',
  'cot',
]);

const VISIBLE_SUMMARY_BLOCK_TYPES = new Set([
  'summary_text',
  'summary',
  'reasoning_summary',
  'text',
]);

const SUPPRESSED_COT_EVENTS = new Set([
  'reasoning.available',
  'reasoning.delta',
  'thinking.delta',
  'subagent.thinking',
  '_thinking',
]);

const INLINE_SECRET_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]+/gi,
  /\b(password|passwd|pwd|secret|otp|totp|passcode|token|access_token|refresh_token|id_token|api_key|apikey|cookie|authorization|client_secret|private_key)\s*([:=])\s*([^\s&"',;]+)/gi,
  /\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,})\b/g,
  /(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi,
];

export function sanitizeSecretText(value) {
  if (typeof value !== 'string') return '';
  let out = value;
  out = out.replace(INLINE_SECRET_PATTERNS[0], 'Bearer [REDACTED]');
  out = out.replace(INLINE_SECRET_PATTERNS[1], '$1$2[REDACTED]');
  out = out.replace(INLINE_SECRET_PATTERNS[2], '[REDACTED]');
  out = out.replace(INLINE_SECRET_PATTERNS[3], '$1');
  return out.trim();
}

export function stripReasoningScratchpad(value) {
  if (typeof value !== 'string' || !value) return '';
  return value
    .replace(/<REASONING_SCRATCHPAD>[\s\S]*?<\/REASONING_SCRATCHPAD>/gi, '')
    .replace(/<REASONING_SCRATCHPAD>[\s\S]*$/gi, '')
    .replace(/<think>[\s\S]*?<\/think>/gi, '')
    .replace(/<think>[\s\S]*$/gi, '')
    .trim();
}

function sanitizeEventObject(value) {
  const secretStripped = stripSecrets(value);
  const scrub = node => {
    if (!node || typeof node !== 'object') return node;
    if (Array.isArray(node)) {
      return node
        .filter(entry => {
          if (!entry || typeof entry !== 'object') return true;
          const t = typeof entry.type === 'string' ? entry.type.trim().toLowerCase() : '';
          return !HIDDEN_BLOCK_TYPES.has(t);
        })
        .map(scrub);
    }
    const out = {};
    for (const [k, v] of Object.entries(node)) {
      if (EXTRA_HIDDEN_COT_KEYS.has(k.toLowerCase())) continue;
      out[k] = scrub(v);
    }
    return out;
  };
  return scrub(secretStripped);
}

function extractVisibleSummaryBlocks(blocks) {
  if (!Array.isArray(blocks)) return [];
  const texts = [];
  for (const block of blocks) {
    if (typeof block === 'string') {
      const cleaned = sanitizeSecretText(stripReasoningScratchpad(block));
      if (cleaned) texts.push(cleaned);
      continue;
    }
    if (!block || typeof block !== 'object') continue;
    const bType = typeof block.type === 'string' ? block.type.trim().toLowerCase() : '';
    if (bType && HIDDEN_BLOCK_TYPES.has(bType)) continue;
    if (bType && !VISIBLE_SUMMARY_BLOCK_TYPES.has(bType)) continue;
    const raw = typeof block.text === 'string'
      ? block.text
      : (typeof block.summary === 'string' ? block.summary : '');
    const cleaned = sanitizeSecretText(stripReasoningScratchpad(raw));
    if (cleaned) texts.push(cleaned);
  }
  return texts;
}

/**
 * Extracts ONLY real visible reasoning summary text/blocks from an event payload.
 * Hidden CoT (`reasoning_content`, `reasoning` raw string, `encrypted_content`,
 * `<think>`, `<REASONING_SCRATCHPAD>`, empty `summary: []`) returns null.
 */
export function extractVisibleReasoningSummary(safePayload = {}) {
  if (!safePayload || typeof safePayload !== 'object') return null;

  const rawExplicit = safePayload.reasoning_summary ?? safePayload.thinking_summary;
  if (typeof rawExplicit === 'string') {
    const cleaned = sanitizeSecretText(stripReasoningScratchpad(rawExplicit));
    if (!cleaned) return null;
    return {
      id: safePayload.activity_id,
      title: safePayload.title || '思考摘要',
      status: safePayload.reasoning_done === true ? 'completed' : normalizeObservedStatus(safePayload.status, 'running'),
      summary: cleaned,
      provider: safePayload.provider || safePayload.runtime?.provider,
      started_at: safePayload.started_at,
      finished_at: safePayload.finished_at,
      duration_ms: safePayload.duration_ms,
    };
  }

  if (Array.isArray(rawExplicit)) {
    const blocks = extractVisibleSummaryBlocks(rawExplicit);
    if (!blocks.length) return null;
    return {
      id: safePayload.activity_id,
      title: safePayload.title || '思考摘要',
      status: safePayload.reasoning_done === true ? 'completed' : normalizeObservedStatus(safePayload.status, 'running'),
      summary: blocks.join('\n\n'),
      summary_blocks: blocks,
      provider: safePayload.provider || safePayload.runtime?.provider,
      started_at: safePayload.started_at,
      finished_at: safePayload.finished_at,
      duration_ms: safePayload.duration_ms,
    };
  }

  if (rawExplicit && typeof rawExplicit === 'object' && !Array.isArray(rawExplicit)) {
    let summaryText = '';
    let summaryBlocks;
    if (typeof rawExplicit.summary === 'string') {
      summaryText = sanitizeSecretText(stripReasoningScratchpad(rawExplicit.summary));
    } else if (Array.isArray(rawExplicit.summary)) {
      const blocks = extractVisibleSummaryBlocks(rawExplicit.summary);
      if (blocks.length) {
        summaryBlocks = blocks;
        summaryText = blocks.join('\n\n');
      }
    }
    if (!summaryText && typeof rawExplicit.text === 'string') {
      summaryText = sanitizeSecretText(stripReasoningScratchpad(rawExplicit.text));
    }
    if (!summaryText && Array.isArray(rawExplicit.blocks || rawExplicit.parts)) {
      const blocks = extractVisibleSummaryBlocks(rawExplicit.blocks || rawExplicit.parts);
      if (blocks.length) {
        summaryBlocks = blocks;
        summaryText = blocks.join('\n\n');
      }
    }
    return {
      id: rawExplicit.id || rawExplicit.activity_id || safePayload.activity_id,
      title: (typeof rawExplicit.title === 'string' && rawExplicit.title.trim()) ? rawExplicit.title.trim() : (safePayload.title || '思考摘要'),
      status: rawExplicit.status ? normalizeObservedStatus(rawExplicit.status, 'running') : (safePayload.reasoning_done === true ? 'completed' : 'running'),
      summary: summaryText || undefined,
      summary_blocks: summaryBlocks,
      provider: rawExplicit.provider || safePayload.provider || safePayload.runtime?.provider,
      started_at: rawExplicit.started_at ?? safePayload.started_at,
      finished_at: rawExplicit.finished_at ?? safePayload.finished_at,
      duration_ms: rawExplicit.duration_ms ?? safePayload.duration_ms,
      statusOnlyUpdate: !summaryText && Boolean(rawExplicit.status),
    };
  }

  // OpenAI Responses / structured `reasoning: { summary: ... }` object ONLY (never raw string `reasoning`).
  if (safePayload.reasoning && typeof safePayload.reasoning === 'object' && !Array.isArray(safePayload.reasoning)) {
    const rObj = safePayload.reasoning;
    let summaryText = '';
    let summaryBlocks;
    if (typeof rObj.summary === 'string') {
      summaryText = sanitizeSecretText(stripReasoningScratchpad(rObj.summary));
    } else if (Array.isArray(rObj.summary)) {
      const blocks = extractVisibleSummaryBlocks(rObj.summary);
      if (blocks.length) {
        summaryBlocks = blocks;
        summaryText = blocks.join('\n\n');
      }
    }
    if (!summaryText && !rObj.status) return null;
    return {
      id: rObj.id || rObj.activity_id || safePayload.activity_id,
      title: (typeof rObj.title === 'string' && rObj.title.trim()) ? rObj.title.trim() : '思考摘要',
      status: rObj.status ? normalizeObservedStatus(rObj.status, 'running') : 'running',
      summary: summaryText || undefined,
      summary_blocks: summaryBlocks,
      provider: rObj.provider || safePayload.provider || safePayload.runtime?.provider,
      started_at: rObj.started_at ?? safePayload.started_at,
      finished_at: rObj.finished_at ?? safePayload.finished_at,
      duration_ms: rObj.duration_ms ?? safePayload.duration_ms,
      statusOnlyUpdate: !summaryText && Boolean(rObj.status),
    };
  }

  // Explicit visible summary blocks array on payload (`summary_blocks` or `blocks` with `type: 'reasoning_summary'`).
  if (Array.isArray(safePayload.summary_blocks)) {
    const blocks = extractVisibleSummaryBlocks(safePayload.summary_blocks);
    if (blocks.length) {
      return {
        id: safePayload.activity_id,
        title: safePayload.title || '思考摘要',
        status: normalizeObservedStatus(safePayload.status, 'running'),
        summary: blocks.join('\n\n'),
        summary_blocks: blocks,
        provider: safePayload.provider || safePayload.runtime?.provider,
        started_at: safePayload.started_at,
        finished_at: safePayload.finished_at,
      };
    }
  }

  if (Array.isArray(safePayload.blocks)) {
    const explicitSummaryBlocks = safePayload.blocks.filter(
      b => b && typeof b === 'object' && ['reasoning_summary', 'summary_text'].includes(String(b.type || '').toLowerCase()),
    );
    const blocks = extractVisibleSummaryBlocks(explicitSummaryBlocks);
    if (blocks.length) {
      return {
        id: safePayload.activity_id,
        title: safePayload.title || '思考摘要',
        status: normalizeObservedStatus(safePayload.status, 'running'),
        summary: blocks.join('\n\n'),
        summary_blocks: blocks,
        provider: safePayload.provider || safePayload.runtime?.provider,
        started_at: safePayload.started_at,
        finished_at: safePayload.finished_at,
      };
    }
  }

  return null;
}

export function extractSafeDomain(urlOrDomain) {
  if (typeof urlOrDomain !== 'string') return null;
  const trimmed = urlOrDomain.trim();
  if (!trimmed) return null;
  if (/^https?:\/\//i.test(trimmed)) {
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
      const host = parsed.hostname.toLowerCase().replace(/\.$/, '');
      return host || null;
    } catch {
      return null;
    }
  }
  const clean = trimmed.toLowerCase().replace(/\.$/, '');
  if (DOMAIN_RE.test(clean)) return clean;
  return null;
}

function addCandidateSource(bucket, seen, raw) {
  if (!raw) return;
  if (typeof raw === 'string') {
    const cleanUrl = sanitizeUrlString(raw);
    const domain = extractSafeDomain(cleanUrl || raw);
    if (!domain) return;
    const key = cleanUrl || domain;
    if (seen.has(key)) return;
    seen.add(key);
    bucket.push({
      domain,
      ...(cleanUrl ? { url: cleanUrl } : {}),
    });
    return;
  }
  if (typeof raw !== 'object' || Array.isArray(raw)) return;
  const rawUrl = raw.url
    || raw.link
    || raw.canonical_url
    || raw.source_url
    || raw.page_url
    || raw.source_ref?.url
    || raw.material_ref?.source_ref?.url
    || '';
  const cleanUrl = typeof rawUrl === 'string' ? sanitizeUrlString(rawUrl) : '';
  const domain = extractSafeDomain(cleanUrl) || extractSafeDomain(raw.domain || raw.host || raw.hostname || '');
  if (!domain) return;
  const key = cleanUrl || domain;
  if (seen.has(key)) return;
  seen.add(key);
  const entry = { domain };
  if (cleanUrl) entry.url = cleanUrl;
  const title = sanitizeSecretText(raw.title || raw.label || raw.name || '');
  if (title) entry.title = title;
  const snippet = sanitizeSecretText(raw.snippet || raw.excerpt || '');
  if (snippet) entry.snippet = snippet.slice(0, 280);
  if (typeof raw.verified === 'boolean') entry.verified = raw.verified;
  bucket.push(entry);
}

/**
 * Extract real observed source records ONLY when genuinely present in event/tool data.
 * Never fabricates domains or URLs.
 */
export function extractObservedSources(...inputs) {
  const bucket = [];
  const seen = new Set();

  const visit = val => {
    if (!val) return;
    if (typeof val === 'string') {
      const trimmed = val.trim();
      if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
        try {
          visit(JSON.parse(trimmed));
        } catch {
          // Non-JSON tool string: do not guess or scrape unverified prose URLs.
        }
      }
      return;
    }
    if (Array.isArray(val)) {
      for (const item of val) addCandidateSource(bucket, seen, item);
      return;
    }
    if (typeof val !== 'object') return;

    if (Array.isArray(val.sources)) val.sources.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.evidence_refs)) val.evidence_refs.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.citations)) val.citations.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.citation_urls)) val.citation_urls.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.candidates)) val.candidates.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.results)) val.results.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.organic)) val.organic.forEach(s => addCandidateSource(bucket, seen, s));
    if (Array.isArray(val.images)) {
      for (const img of val.images) {
        if (img && typeof img === 'object' && (img.source_url || img.page_url || img.url || img.domain)) {
          addCandidateSource(bucket, seen, {
            url: img.source_url || img.page_url || img.url,
            domain: img.domain,
            title: img.title,
          });
        }
      }
    }
    if (Array.isArray(val.items)) {
      for (const item of val.items) {
        if (
          item
          && typeof item === 'object'
          && (item.url || item.source_url || item.page_url || item.domain || item.source_ref?.url || item.material_ref?.source_ref?.url)
        ) {
          addCandidateSource(bucket, seen, item);
        }
      }
    }
    if (typeof val.url === 'string' && /^https?:\/\//i.test(val.url.trim())) {
      addCandidateSource(bucket, seen, val);
    } else if (val.material_ref?.source_ref?.url) {
      addCandidateSource(bucket, seen, val.material_ref.source_ref);
    } else if (val.source_ref?.url) {
      addCandidateSource(bucket, seen, val.source_ref);
    }
    if (val.ref) {
      if (typeof val.ref === 'string' && /^https?:\/\//i.test(val.ref.trim())) {
        addCandidateSource(bucket, seen, val.ref);
      } else if (typeof val.ref === 'object') {
        visit(val.ref);
      }
    }
    if (val.data && typeof val.data === 'object') {
      visit(val.data);
    }
  };

  for (const input of inputs) visit(input);
  return bucket;
}

export function normalizeObservedStatus(rawStatus, fallback = 'running') {
  if (typeof rawStatus !== 'string' || !rawStatus.trim()) return fallback;
  const token = rawStatus.trim().toLowerCase();
  if (ACTIVITY_STATUS_SET.has(token)) return token;
  if ([
    'ok', 'done', 'success', 'succeeded', 'complete', 'confirmed', 'resumed', 'verified', 'settled', 'authorized',
  ].includes(token)) {
    return 'completed';
  }
  if ([
    'wait_user', 'waiting_user', 'user_input_required', 'input_required',
    'wait_auth', 'waiting_auth', 'auth_required', 'auth.required', 'needs_authorization',
    'waiting_for_approval', 'wait_approval', 'waiting_approval', 'approval_required', 'approval.request', 'pending_approval',
    'waiting_takeover', 'wait_takeover', 'takeover_required', 'handoff_required', 'human_takeover', 'manual_takeover', 'foreground_required',
  ].includes(token)) {
    return 'waiting_user';
  }
  if (['cancelled', 'canceled', 'stopped', 'interrupted', 'aborted', 'withdrawn'].includes(token)) {
    return 'cancelled';
  }
  if ([
    'failed', 'error', 'errored', 'rejected', 'conflict', 'denied', 'expired',
    'timed_out', 'timeout', 'max_iterations', 'partial', 'incomplete',
  ].includes(token)) {
    return 'failed';
  }
  if (['unknown', 'unverified', 'unavailable', 'not_started', 'wait_capability'].includes(token)) {
    return 'unknown';
  }
  if ([
    'running', 'bound', 'started', 'in_progress', 'pending', 'queued', 'claimed',
    'active', 'accepted', 'stopping', 'reconciling', 'submitting', 'authorizing', 'executing',
  ].includes(token)) {
    return 'running';
  }
  return fallback;
}

export function normalizeCollabStatus(rawStatus, fallback = 'running') {
  if (typeof rawStatus !== 'string' || !rawStatus.trim()) return fallback;
  const token = rawStatus.trim().toLowerCase();
  if (COLLAB_STATUS_SET.has(token)) return token;
  if (['planned', 'ready', 'reserved', 'queued'].includes(token)) return 'idle';
  if (['bound', 'starting'].includes(token)) return 'thinking';
  if (['running', 'in_progress', 'active', 'accepted', 'awaiting_quiet', 'native_awaiting_quiet', 'native_open', 'review_ready', 'integration_ready', 'executing'].includes(token)) {
    return 'running';
  }
  if (['ok', 'done', 'completed', 'complete', 'success', 'succeeded', 'satisfied', 'native_satisfied', 'verified', 'settled', 'exited'].includes(token)) {
    return 'done';
  }
  if ([
    'wait_auth', 'waiting_auth', 'auth_required', 'auth.required', 'routine_auth_required',
    'wait_user', 'waiting_user', 'waiting_takeover', 'wait_takeover', 'takeover_required',
    'needs_authorization', 'waiting_for_approval', 'approval_required', 'pending_approval',
  ].includes(token)) {
    return 'wait_auth';
  }
  if (['sleeping', 'wait_hold', 'deferred_quiet_hours', 'held', 'paused'].includes(token)) {
    return 'sleeping';
  }
  if (['cancelled', 'canceled', 'stopped', 'stopping', 'cancel_requested', 'native_cancelled', 'interrupted', 'aborted', 'withdrawn'].includes(token)) {
    return 'cancelled';
  }
  if ([
    'blocked', 'failed', 'failed_acceptance', 'native_failed', 'error', 'errored',
    'rejected', 'conflict', 'denied', 'expired', 'timed_out', 'timeout',
    'reconciling', 'unknown', 'native_unknown', 'unverified', 'unavailable',
    'wait_capability', 'wait_environment', 'wait_provider', 'wait_input',
  ].includes(token)) {
    return 'blocked';
  }
  return fallback;
}

function collabStatusToActivityStatus(collabStatus) {
  switch (collabStatus) {
    case 'done': return 'completed';
    case 'blocked': return 'failed';
    case 'wait_auth': return 'waiting_user';
    case 'sleeping': return 'waiting_user';
    case 'cancelled': return 'cancelled';
    case 'idle':
    case 'thinking':
    case 'running':
      return 'running';
    default:
      return 'unknown';
  }
}

export function classifyActivityType(payload = {}) {
  if (typeof payload.activity_type === 'string' && ACTIVITY_TYPE_SET.has(payload.activity_type)) {
    return payload.activity_type;
  }
  const toolName = String(payload.tool || payload.tool_name || payload.name || '').trim();
  const lowerTool = toolName.toLowerCase();

  if (payload.task_recovery || /^(resume_task|mimi_resume_task|mimi_orchestration_resume_task|recover_task|task_recovery)$/.test(lowerTool)) {
    return 'task_recovery';
  }
  if (
    payload.browser_handoff
    || /^(browser_handoff|mimi_browser_handoff|request_browser_handoff)$/.test(lowerTool)
  ) {
    return 'browser_handoff';
  }
  if (
    payload.external_agent
    || payload.subagent
    || payload.oar
    || payload.backend_kind === 'oar'
    || payload.native_ref?.backend_kind === 'oar'
    || /^(oar(?:_.*)?|delegate(?:_task|_agent)?|subagent(?:_.*)?|spawn_subagent|invoke_subagent|check_subagent|submit_plan|amend_task|append_context|stop_task|mimi_(?:submit_plan|amend_task|append_context|stop_task|status|list_tasks)|mimi_orchestration_(?:submit_plan|amend_task|append_context|stop_task|status|list_tasks|get_task|cancel_task|dispatch_task)|external_agent.*)$/.test(lowerTool)
  ) {
    return 'external_agent';
  }
  if (
    payload.memory
    || payload.recall
    || /^(mimi_memory(?:_remember|_recall|_forget|_search)?|memory_(?:recall|remember|search|read|store)|recall_memory)$/.test(lowerTool)
  ) {
    return 'memory';
  }
  if (/^(read_source|resolve_media_ref|web_extract|extract_url|fetch_url|read_webpage|read_url|mimi_browser_navigate)$/.test(lowerTool)) {
    return 'source_read';
  }
  if (
    payload.search
    || /^(search_sources|image_search|build_evidence|web_search|web_search_preview|file_search|searxng_search|parallel_search|brave_search|ddg_search|openalex_search|crossref_search|scholar_search|news_search)$/.test(lowerTool)
    || lowerTool.endsWith('_search_sources')
  ) {
    return 'search';
  }
  if (payload.mcp || payload.mcp_server || /^(?:mcp__|mcp_|mcp:|mimi_mcp_app_read$)/.test(lowerTool)) {
    return 'mcp';
  }
  if (payload.skill || payload.skill_name || /^(skill__|skill_|use_skill|run_skill|load_skill|skill_view)$/.test(lowerTool)) {
    return 'skill';
  }
  if (extractVisibleReasoningSummary(payload)?.summary) {
    return 'reasoning';
  }
  if (toolName) {
    return 'tool';
  }
  return 'generic';
}

function parseMcpToolIdentity(toolName, payload = {}) {
  const explicitServer = typeof payload.mcp_server === 'string' && payload.mcp_server.trim()
    ? payload.mcp_server.trim()
    : typeof payload.mcp === 'string' && payload.mcp.trim()
      ? payload.mcp.trim()
      : typeof payload.mcp?.server === 'string' && payload.mcp.server.trim()
        ? payload.mcp.server.trim()
        : null;
  if (explicitServer) return explicitServer;
  if (typeof toolName === 'string') {
    const match = toolName.match(/^mcp__([^_]+(?:_[^_]+)*?)__/) || toolName.match(/^mcp:([^:/]+)[/:]/);
    if (match) return match[1];
  }
  return null;
}

function defaultTitleForType(type, { toolName, provider, agentId, skillName } = {}) {
  switch (type) {
    case 'reasoning':
      return '思考摘要';
    case 'memory':
      return toolName || '记忆检索';
    case 'search':
      return toolName || '网页搜索';
    case 'source_read':
      return toolName || '来源读取';
    case 'mcp':
      return toolName || (provider ? `MCP · ${provider}` : 'MCP 调用');
    case 'skill':
      return skillName || toolName || '技能执行';
    case 'external_agent':
      return agentId ? `外部协作 · ${agentId}` : (toolName || '外部 Agent');
    case 'auth_wait':
      return provider ? `等待授权 · ${provider}` : '等待授权';
    case 'browser_handoff':
      return (provider === 'mimi_browser' || provider === 'ego_lite')
        ? 'Mimi 浏览器接管'
        : (provider ? `浏览器接管 · ${provider}` : '浏览器人工接管');
    case 'task_recovery':
      return toolName || '任务状态恢复';
    case 'tool':
      return toolName || '工具调用';
    case 'generic':
    default:
      return '正在运行';
  }
}

function terminalGenericTitle(status) {
  switch (status) {
    case 'completed':
      return '已完成';
    case 'cancelled':
      return '已取消';
    case 'failed':
      return '执行失败';
    case 'unknown':
    default:
      return '状态未知';
  }
}

function validTimestamp(value) {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
  if (typeof value === 'string' && value.trim()) return value.trim();
  return undefined;
}

function validDurationMs(value) {
  if (typeof value === 'number' && Number.isFinite(value) && value >= 0) {
    return Math.round(value);
  }
  return undefined;
}

function durationMsFromSeconds(seconds) {
  if (typeof seconds === 'number' && Number.isFinite(seconds) && seconds >= 0) {
    return Math.round(seconds * 1000);
  }
  return undefined;
}

function parseMaybeJson(value) {
  if (typeof value !== 'string') return value;
  const trimmed = value.trim();
  if (!trimmed || (!trimmed.startsWith('{') && !trimmed.startsWith('['))) return undefined;
  try {
    return JSON.parse(trimmed);
  } catch {
    return undefined;
  }
}

function sanitizeSteps(steps) {
  if (!Array.isArray(steps) || !steps.length) return undefined;
  const cleaned = [];
  for (let i = 0; i < steps.length; i += 1) {
    const raw = steps[i];
    if (!raw || typeof raw !== 'object') continue;
    const label = sanitizeSecretText(String(raw.label || raw.title || raw.name || ''));
    const description = typeof raw.description === 'string'
      ? sanitizeSecretText(raw.description)
      : (typeof raw.summary === 'string' ? sanitizeSecretText(raw.summary) : '');
    if (!label && !description) continue;
    const step = {
      id: raw.id != null ? String(raw.id) : `step-${i}`,
      label: label || description,
      status: normalizeObservedStatus(raw.status, 'running'),
    };
    if (description && description !== step.label) step.description = description;
    if (typeof raw.tool_name === 'string' && raw.tool_name.trim()) step.tool_name = sanitizeSecretText(raw.tool_name);
    if (typeof raw.provider === 'string' && raw.provider.trim()) step.provider = sanitizeSecretText(raw.provider);
    if (Array.isArray(raw.sources) && raw.sources.length) {
      const s = extractObservedSources({ sources: raw.sources });
      if (s.length) step.sources = s;
    }
    cleaned.push(step);
  }
  return cleaned.length ? cleaned : undefined;
}

function buildCanonicalItem(fields) {
  const item = {
    session_id: String(fields.session_id || ''),
    run_id: String(fields.run_id || ''),
    activity_id: String(fields.activity_id || ''),
    type: ACTIVITY_TYPE_SET.has(fields.type) ? fields.type : 'generic',
    title: sanitizeSecretText(String(fields.title || defaultTitleForType(fields.type))) || defaultTitleForType(fields.type),
    status: ACTIVITY_STATUS_SET.has(fields.status) ? fields.status : 'unknown',
  };
  if (typeof fields.summary === 'string' && fields.summary.trim()) {
    const cleanSummary = sanitizeSecretText(stripReasoningScratchpad(fields.summary));
    if (cleanSummary) item.summary = cleanSummary;
  }
  if (Array.isArray(fields.summary_blocks) && fields.summary_blocks.length > 0) {
    const cleanBlocks = extractVisibleSummaryBlocks(fields.summary_blocks);
    if (cleanBlocks.length > 0) item.summary_blocks = cleanBlocks;
  }
  if (typeof fields.provider === 'string' && fields.provider.trim()) {
    item.provider = sanitizeSecretText(fields.provider);
  }
  if (typeof fields.tool_name === 'string' && fields.tool_name.trim()) {
    item.tool_name = sanitizeSecretText(fields.tool_name);
  }
  if (typeof fields.agent_id === 'string' && fields.agent_id.trim()) {
    item.agent_id = sanitizeSecretText(fields.agent_id);
  }
  if (typeof fields.agent_name === 'string' && fields.agent_name.trim()) {
    item.agent_name = sanitizeSecretText(fields.agent_name);
  }
  if (typeof fields.task_id === 'string' && fields.task_id.trim()) {
    item.task_id = sanitizeSecretText(fields.task_id);
  }
  if (typeof fields.attempt_id === 'string' && fields.attempt_id.trim()) {
    item.attempt_id = sanitizeSecretText(fields.attempt_id);
  }
  if (typeof fields.parent_task_id === 'string' && fields.parent_task_id.trim()) {
    item.parent_task_id = sanitizeSecretText(fields.parent_task_id);
  }
  if (typeof fields.seat_id === 'string' && fields.seat_id.trim()) {
    item.seat_id = sanitizeSecretText(fields.seat_id);
  }
  if (typeof fields.approval_id === 'string' && fields.approval_id.trim()) {
    item.approval_id = sanitizeSecretText(fields.approval_id);
  }
  if (typeof fields.model === 'string' && fields.model.trim()) {
    item.model = sanitizeSecretText(fields.model);
  }
  if (typeof fields.collab_status === 'string' && COLLAB_STATUS_SET.has(fields.collab_status)) {
    item.collab_status = fields.collab_status;
  }
  if (fields.avatar_spec && typeof fields.avatar_spec === 'object' && !Array.isArray(fields.avatar_spec)) {
    item.avatar_spec = sanitizeEventObject(fields.avatar_spec);
  }
  if (typeof fields.progress === 'string' && fields.progress.trim()) {
    item.progress = sanitizeSecretText(fields.progress);
  }
  if (Array.isArray(fields.sources) && fields.sources.length > 0) {
    item.sources = fields.sources.map(s => ({ ...s }));
  }
  const cleanSteps = sanitizeSteps(fields.steps);
  if (cleanSteps) {
    item.steps = cleanSteps;
  }
  const startedAt = validTimestamp(fields.started_at);
  if (startedAt !== undefined) item.started_at = startedAt;
  const finishedAt = validTimestamp(fields.finished_at);
  if (finishedAt !== undefined) item.finished_at = finishedAt;
  const durationMs = validDurationMs(fields.duration_ms);
  if (durationMs !== undefined) item.duration_ms = durationMs;
  if (typeof fields.error === 'string' && fields.error.trim()) {
    const cleanError = sanitizeSecretText(fields.error);
    if (cleanError) item.error = cleanError;
  }
  if (fields.action && typeof fields.action === 'object' && typeof fields.action.label === 'string' && fields.action.label.trim()) {
    item.action = sanitizeEventObject(fields.action);
  }
  if (fields.raw_record && typeof fields.raw_record === 'object') {
    item.raw_record = sanitizeEventObject(fields.raw_record);
  }
  return item;
}

function clonePublicItem(item) {
  return {
    ...item,
    ...(item.avatar_spec ? { avatar_spec: { ...item.avatar_spec } } : {}),
    ...(item.sources ? { sources: item.sources.map(s => ({ ...s })) } : {}),
    ...(item.steps ? { steps: item.steps.map(s => ({ ...s, ...(s.sources ? { sources: s.sources.map(src => ({ ...src })) } : {}) })) } : {}),
    ...(item.summary_blocks ? { summary_blocks: [...item.summary_blocks] } : {}),
  };
}

export class ActivityProjector {
  constructor({ sessionId = '' } = {}) {
    this.sessionId = sessionId ? String(sessionId) : '';
    this.runs = new Map(); // storageKey -> { key, runId, sessionId, originSessionId, lastSeq, terminal, items: Map, unkeyedTools: Map, nextUnkeyedSeq: number }
    this.handoffToRun = new Map(); // handoffId -> { runKey, runId, sessionId, activityId }
    this.takeoverToRun = new Map(); // takeoverId -> { runKey, runId, sessionId, activityId }
    this.targetBySession = new Map();
  }

  setSessionId(nextSessionId) {
    if (!nextSessionId) return;
    const sid = String(nextSessionId);
    const prevSid = this.sessionId;
    this.sessionId = sid;
    for (const runState of this.runs.values()) {
      // Only migrate runs belonging to this projector's prior active session (e.g. compression rotation),
      // never stealing runs that belong to a separate concurrent session.
      if (!runState.sessionId || !prevSid || runState.sessionId === prevSid) {
        runState.sessionId = sid;
        for (const [aid, item] of runState.items.entries()) {
          if (item.session_id !== sid) {
            runState.items.set(aid, { ...item, session_id: sid });
          }
        }
      }
    }
  }

  _findRunState(runId, sessionId = '', originSessionId = '') {
    const rid = String(runId || '');
    if (!rid) return null;
    const sid = String(sessionId || '');
    const originSid = String(originSessionId || '');

    if (sid) {
      const scoped = this.runs.get(`${sid}::${rid}`);
      if (scoped) return scoped;
    }

    const direct = this.runs.get(rid);
    if (direct) {
      if (!sid || !direct.sessionId || direct.sessionId === sid) {
        return direct;
      }
      if (originSid && direct.originSessionId && direct.originSessionId === originSid) {
        return direct;
      }
    }

    if (sid) {
      for (const candidate of this.runs.values()) {
        if (candidate.runId === rid && (candidate.sessionId === sid || (originSid && candidate.originSessionId === originSid))) {
          return candidate;
        }
      }
    }
    return null;
  }

  _ensureRun(runId, sessionId, originSessionId = '') {
    const rid = String(runId || 'default-run');
    const sid = String(sessionId || this.sessionId || '');
    const originSid = String(originSessionId || '');
    if (sid && !this.sessionId) this.sessionId = sid;

    const existing = this._findRunState(rid, sid, originSid);
    if (existing) {
      if (originSid && !existing.originSessionId) {
        existing.originSessionId = originSid;
      }
      // Allow legitimate compression session rotation ONLY when originSessionId matches.
      if (sid && existing.sessionId && sid !== existing.sessionId && originSid && existing.originSessionId === originSid) {
        existing.sessionId = sid;
        for (const [aid, item] of existing.items.entries()) {
          if (item.session_id !== sid) {
            existing.items.set(aid, { ...item, session_id: sid });
          }
        }
      } else if (sid && !existing.sessionId) {
        existing.sessionId = sid;
        for (const [aid, item] of existing.items.entries()) {
          if (item.session_id !== sid) {
            existing.items.set(aid, { ...item, session_id: sid });
          }
        }
      }
      return existing;
    }

    // If `rid` is already occupied by a DIFFERENT session, isolate under `${sid}::${rid}` so sessions never cross!
    const storageKey = this.runs.has(rid) && sid ? `${sid}::${rid}` : rid;
    const runState = {
      key: storageKey,
      runId: rid,
      sessionId: sid,
      originSessionId: originSid || sid,
      lastSeq: -1,
      terminal: null,
      items: new Map(),
      unkeyedTools: new Map(),
      nextUnkeyedSeq: 0,
      collabPlan: null,
    };
    this.runs.set(storageKey, runState);
    return runState;
  }

  _retireGenericIfSuperseded(runState) {
    const genericKey = `${runState.runId}:generic`;
    const generic = runState.items.get(genericKey);
    if (!generic) return;
    const hasSpecific = [...runState.items.keys()].some(k => k !== genericKey);
    if (hasSpecific && generic.status === 'running' && (!generic.steps || generic.steps.length === 0)) {
      runState.items.delete(genericKey);
    }
  }

  _upsert(runState, nextFields, { allowTerminalOverride = false } = {}) {
    const aid = String(nextFields.activity_id);
    const existing = runState.items.get(aid);

    const candidateType = nextFields.type || existing?.type || 'generic';
    if (candidateType === 'reasoning') {
      const candidateSummary = nextFields.summary !== undefined ? nextFields.summary : existing?.summary;
      const candidateBlocks = nextFields.summary_blocks !== undefined ? nextFields.summary_blocks : existing?.summary_blocks;
      const hasVisibleSummary = (typeof candidateSummary === 'string' && stripReasoningScratchpad(candidateSummary).length > 0)
        || (Array.isArray(candidateBlocks) && candidateBlocks.length > 0);
      // Never create or fabricated a summary-less reasoning card!
      if (!hasVisibleSummary) {
        return false;
      }
    }

    // Sticky terminal guard: a settled activity (completed/failed/cancelled) or
    // a settled run cannot regress back to `running` on replayed frames.
    let nextStatus = nextFields.status || existing?.status || 'running';
    if (!allowTerminalOverride) {
      if (runState.terminal && STRICT_TERMINAL_STATUSES.has(runState.terminal) && nextStatus === 'running') {
        nextStatus = existing?.status && STRICT_TERMINAL_STATUSES.has(existing.status)
          ? existing.status
          : runState.terminal;
      } else if (existing && STRICT_TERMINAL_STATUSES.has(existing.status) && nextStatus === 'running') {
        nextStatus = existing.status;
      }
    }

    const mergedSources = (() => {
      const prior = existing?.sources || [];
      const incoming = nextFields.sources || [];
      if (!prior.length && !incoming.length) return undefined;
      return extractObservedSources({ sources: [...prior, ...incoming] });
    })();

    const mergedSteps = (() => {
      if (Array.isArray(nextFields.steps) && nextFields.steps.length > 0) {
        if (!existing?.steps?.length) return nextFields.steps;
        const byId = new Map(existing.steps.map((s, idx) => [String(s.id ?? `step-${idx}`), s]));
        for (let i = 0; i < nextFields.steps.length; i += 1) {
          const inc = nextFields.steps[i];
          if (!inc || typeof inc !== 'object') continue;
          const sid = String(inc.id ?? `step-${i}`);
          byId.set(sid, { ...(byId.get(sid) || {}), ...inc, id: sid });
        }
        return [...byId.values()];
      }
      return existing?.steps;
    })();

    const merged = buildCanonicalItem({
      session_id: runState.sessionId || nextFields.session_id || existing?.session_id || this.sessionId,
      run_id: runState.runId,
      activity_id: aid,
      type: candidateType,
      title: nextFields.title || existing?.title,
      status: nextStatus,
      summary: nextFields.summary !== undefined ? nextFields.summary : existing?.summary,
      summary_blocks: nextFields.summary_blocks !== undefined ? nextFields.summary_blocks : existing?.summary_blocks,
      provider: nextFields.provider !== undefined ? nextFields.provider : existing?.provider,
      tool_name: nextFields.tool_name !== undefined ? nextFields.tool_name : existing?.tool_name,
      agent_id: nextFields.agent_id !== undefined ? nextFields.agent_id : existing?.agent_id,
      agent_name: nextFields.agent_name !== undefined ? nextFields.agent_name : existing?.agent_name,
      task_id: nextFields.task_id !== undefined ? nextFields.task_id : existing?.task_id,
      attempt_id: nextFields.attempt_id !== undefined ? nextFields.attempt_id : existing?.attempt_id,
      parent_task_id: nextFields.parent_task_id !== undefined ? nextFields.parent_task_id : existing?.parent_task_id,
      seat_id: nextFields.seat_id !== undefined ? nextFields.seat_id : existing?.seat_id,
      approval_id: nextFields.approval_id !== undefined ? nextFields.approval_id : existing?.approval_id,
      model: nextFields.model !== undefined ? nextFields.model : existing?.model,
      collab_status: nextFields.collab_status !== undefined ? nextFields.collab_status : existing?.collab_status,
      avatar_spec: nextFields.avatar_spec !== undefined ? nextFields.avatar_spec : existing?.avatar_spec,
      progress: nextFields.progress !== undefined ? nextFields.progress : existing?.progress,
      sources: mergedSources,
      steps: mergedSteps,
      started_at: existing?.started_at !== undefined ? existing.started_at : nextFields.started_at,
      finished_at: nextFields.finished_at !== undefined ? nextFields.finished_at : existing?.finished_at,
      duration_ms: nextFields.duration_ms !== undefined ? nextFields.duration_ms : existing?.duration_ms,
      error: nextFields.error !== undefined ? nextFields.error : (nextStatus === 'completed' ? undefined : existing?.error),
      action: nextFields.action !== undefined ? nextFields.action : existing?.action,
      raw_record: nextFields.raw_record !== undefined ? nextFields.raw_record : existing?.raw_record,
    });

    const prevJson = existing ? JSON.stringify(existing) : '';
    const nextJson = JSON.stringify(merged);
    if (prevJson === nextJson) return false;

    runState.items.set(aid, merged);
    if (merged.type !== 'generic') {
      this._retireGenericIfSuperseded(runState);
    }
    return true;
  }

  _resolveToolActivityId(runState, safePayload, toolName, phase = 'status') {
    const rawCallId = safePayload.call_id ?? safePayload.tool_call_id ?? safePayload.toolCallId ?? safePayload.id;
    const rawActId = safePayload.activity_id;

    if (rawCallId !== undefined && rawCallId !== null && String(rawCallId).trim()) {
      const cid = String(rawCallId).trim();
      const canonicalAid = cid.startsWith('tool:') ? cid : `tool:${cid}`;
      if (!runState.items.has(canonicalAid) && rawActId && runState.items.has(String(rawActId).trim())) {
        return String(rawActId).trim();
      }
      return canonicalAid;
    }

    if (rawActId !== undefined && rawActId !== null && String(rawActId).trim()) {
      const explicitAid = String(rawActId).trim();
      if (runState.items.has(explicitAid)) return explicitAid;
      const prefixed = explicitAid.startsWith('tool:') ? explicitAid : `tool:${explicitAid}`;
      if (runState.items.has(prefixed)) return prefixed;
      return prefixed;
    }

    // Unkeyed Hermes tool.started / tool.progress / tool.completed / tool.failed correlation:
    if (toolName && (phase === 'start' || phase === 'progress' || phase === 'complete')) {
      const queue = runState.unkeyedTools.get(toolName) || [];
      if (phase === 'start') {
        runState.nextUnkeyedSeq += 1;
        const aid = `tool:${runState.runId}:${toolName}:${runState.nextUnkeyedSeq}`;
        queue.push({ aid, settled: false });
        runState.unkeyedTools.set(toolName, queue);
        return aid;
      }
      const openEntry = queue.find(e => !e.settled);
      if (openEntry) {
        if (phase === 'complete') openEntry.settled = true;
        return openEntry.aid;
      }
      runState.nextUnkeyedSeq += 1;
      const fallbackAid = `tool:${runState.runId}:${toolName}:${runState.nextUnkeyedSeq}`;
      queue.push({ aid: fallbackAid, settled: phase === 'complete' });
      runState.unkeyedTools.set(toolName, queue);
      return fallbackAid;
    }

    return `tool:${runState.runId}:tool`;
  }

  _consumeSubagentPayload(runState, rawSubagent, safePayload, { defaultStatus = 'running', eventTime } = {}) {
    if (!rawSubagent || typeof rawSubagent !== 'object' || Array.isArray(rawSubagent)) return false;

    const subagentId = String(rawSubagent.subagent_id || '').trim();
    const delegationId = String(rawSubagent.delegation_id || '').trim();
    const childSessionId = String(rawSubagent.child_session_id || '').trim();
    const taskIndex = Number.isInteger(rawSubagent.task_index) ? rawSubagent.task_index : null;
    const taskCount = Number.isInteger(rawSubagent.task_count) ? rawSubagent.task_count : null;

    const agentId = String(
      subagentId
      || rawSubagent.agent_id
      || rawSubagent.runtime
      || rawSubagent.id
      || rawSubagent.native_ref?.runtime
      || childSessionId
      || rawSubagent.model
      || safePayload.agent_id
      || '',
    ).trim() || undefined;

    const rawExplicitAid = String(rawSubagent.activity_id || '').trim();
    const taskId = String(rawSubagent.task_id || safePayload.task_id || '').trim() || undefined;
    const attemptId = String(rawSubagent.attempt_id || safePayload.attempt_id || '').trim() || undefined;
    const parentTaskId = String(rawSubagent.parent_task_id || safePayload.parent_task_id || '').trim() || undefined;
    const seatId = String(
      rawSubagent.seat_id
      || rawSubagent.seat
      || rawSubagent.execution_profile_ref
      || rawSubagent.executor
      || rawSubagent.runner_ref
      || safePayload.seat_id
      || safePayload.seat
      || '',
    ).trim() || undefined;
    const agentName = String(
      rawSubagent.agent_name
      || rawSubagent.seat_name
      || rawSubagent.name
      || safePayload.agent_name
      || '',
    ).trim() || undefined;
    const modelId = String(
      rawSubagent.execution_binding?.model
      || rawSubagent.model
      || safePayload.execution_binding?.model
      || safePayload.model
      || '',
    ).trim() || undefined;
    const avatarSpec = (rawSubagent.avatar_spec && typeof rawSubagent.avatar_spec === 'object' && !Array.isArray(rawSubagent.avatar_spec))
      ? rawSubagent.avatar_spec
      : (safePayload.avatar_spec && typeof safePayload.avatar_spec === 'object' && !Array.isArray(safePayload.avatar_spec)
        ? safePayload.avatar_spec
        : undefined);
    let aid;
    if (rawExplicitAid) {
      aid = rawExplicitAid;
    } else if (subagentId) {
      aid = `subagent:${subagentId}`;
    } else if (attemptId) {
      aid = attemptId;
    } else if (taskId) {
      aid = `collab:${taskId}`;
    } else if (rawSubagent.native_ref?.execution_id) {
      aid = String(rawSubagent.native_ref.execution_id);
    } else if (delegationId && taskIndex !== null) {
      aid = `subagent:${delegationId}:${taskIndex}`;
    } else if (delegationId) {
      aid = `subagent:${delegationId}`;
    } else if (childSessionId) {
      aid = `subagent:${childSessionId}`;
    } else if (taskIndex !== null) {
      aid = `${runState.runId}:subagent:${taskIndex}`;
    } else {
      aid = `${runState.runId}:agent:${agentId || 'external'}`;
    }

    const rawStatus = rawSubagent.auth_required === true || rawSubagent.auth_state === 'auth.required'
      ? 'waiting_user'
      : normalizeObservedStatus(rawSubagent.status, defaultStatus);

    const summaryCandidate = rawSubagent.result_capsule?.summary
      || rawSubagent.summary
      || rawSubagent.login_prompt
      || rawSubagent.prompt
      || rawSubagent.preview
      || rawSubagent.goal
      || undefined;

    const progressParts = [];
    if (typeof rawSubagent.progress === 'string' && rawSubagent.progress.trim()) {
      progressParts.push(rawSubagent.progress.trim());
    } else {
      if (taskIndex !== null && taskCount !== null && taskCount > 1) {
        progressParts.push(`#${taskIndex + 1}/${taskCount}`);
      }
      if (typeof rawSubagent.tool_count === 'number' && rawSubagent.tool_count > 0) {
        progressParts.push(`${rawSubagent.tool_count} tools`);
      }
    }

    const provider = rawSubagent.provider
      || (rawSubagent.native_ref?.backend_kind === 'oar' || safePayload.oar ? 'oar' : undefined)
      || safePayload.provider
      || safePayload.runtime?.provider;

    const errorText = typeof rawSubagent.error === 'string' && rawSubagent.error.trim()
      ? rawSubagent.error
      : (rawStatus === 'failed' && typeof rawSubagent.failure_reason === 'string' && rawSubagent.failure_reason.trim()
        ? rawSubagent.failure_reason
        : undefined);

    const existing = runState.items.get(aid);
    const startedAt = rawSubagent.started_at ?? safePayload.started_at ?? (rawStatus === 'running' ? eventTime : undefined);
    const finishedAt = rawSubagent.finished_at ?? safePayload.finished_at ?? (TERMINAL_ACTIVITY_STATUSES.has(rawStatus) && (existing?.started_at !== undefined || startedAt !== undefined) ? eventTime : undefined);
    const durationMs = validDurationMs(rawSubagent.duration_ms) ?? durationMsFromSeconds(rawSubagent.duration_seconds);

    return this._upsert(runState, {
      activity_id: aid,
      type: 'external_agent',
      title: rawSubagent.title || (typeof rawSubagent.goal === 'string' && rawSubagent.goal.trim() ? rawSubagent.goal.trim().slice(0, 120) : undefined) || defaultTitleForType('external_agent', { agentId }),
      status: rawStatus,
      summary: typeof summaryCandidate === 'string' && summaryCandidate.trim() ? summaryCandidate : undefined,
      provider,
      agent_id: agentId,
      agent_name: agentName,
      task_id: taskId,
      attempt_id: attemptId,
      parent_task_id: parentTaskId,
      seat_id: seatId,
      model: modelId,
      avatar_spec: avatarSpec,
      progress: progressParts.length ? progressParts.join(' · ') : undefined,
      started_at: startedAt,
      finished_at: finishedAt,
      duration_ms: durationMs,
      error: errorText,
      raw_record: rawSubagent,
    });
  }

  _ensureCollabPlan(runState, rawMeta = {}, { eventTime } = {}) {
    if (!runState.collabPlan) {
      runState.collabPlan = {
        run_id: runState.runId,
        session_id: runState.sessionId,
        origin_session_id: runState.originSessionId || runState.sessionId,
        title: '协同执行计划',
        summary: '',
        status: 'running',
        tasks: new Map(),
        taskOrder: [],
        completedCount: 0,
        totalCount: 0,
        updatedAt: eventTime ?? null,
      };
    }
    const plan = runState.collabPlan;
    if (runState.sessionId) plan.session_id = runState.sessionId;
    if (runState.originSessionId) plan.origin_session_id = runState.originSessionId;
    if (typeof rawMeta.title === 'string' && rawMeta.title.trim()) {
      plan.title = sanitizeSecretText(rawMeta.title.trim());
    }
    if (typeof rawMeta.summary === 'string' && rawMeta.summary.trim()) {
      plan.summary = sanitizeSecretText(stripReasoningScratchpad(rawMeta.summary.trim()));
    }
    if (rawMeta.updated_at !== undefined && rawMeta.updated_at !== null) {
      plan.updatedAt = rawMeta.updated_at;
    } else if (eventTime !== undefined) {
      plan.updatedAt = eventTime;
    }
    return plan;
  }

  _recomputeCollabCounts(plan, explicit = {}) {
    const tasks = [...plan.tasks.values()];
    const derivedCompleted = tasks.filter(t => t.status === 'done').length;
    const derivedTotal = tasks.length;
    if (Number.isInteger(explicit.total_count) && explicit.total_count >= derivedTotal) {
      plan.totalCount = explicit.total_count;
    } else {
      plan.totalCount = derivedTotal;
    }
    if (Number.isInteger(explicit.completed_count) && derivedTotal === 0) {
      plan.completedCount = explicit.completed_count;
    } else {
      plan.completedCount = derivedCompleted;
    }
  }

  _upsertCollabTask(runState, rawTask, { defaultStatus = 'idle', eventTime, allowTerminalOverride = false } = {}) {
    if (!rawTask || typeof rawTask !== 'object' || Array.isArray(rawTask)) return false;
    const plan = this._ensureCollabPlan(runState, {}, { eventTime });
    const taskId = String(rawTask.task_id || rawTask.id || '').trim();
    if (!taskId) return false;

    const existing = plan.tasks.get(taskId);
    const nextAttemptId = rawTask.attempt_id !== undefined
      ? (rawTask.attempt_id ? String(rawTask.attempt_id).trim() : null)
      : (existing?.attempt_id ?? null);
    const attemptChanged = Boolean(existing && nextAttemptId && existing.attempt_id && nextAttemptId !== existing.attempt_id);

    let nextCollabStatus = rawTask.status !== undefined
      ? normalizeCollabStatus(rawTask.status, existing?.status || defaultStatus)
      : (existing?.status || defaultStatus);

    if (!allowTerminalOverride && !attemptChanged && existing && STRICT_COLLAB_TERMINAL_STATUSES.has(existing.status)) {
      if (!STRICT_COLLAB_TERMINAL_STATUSES.has(nextCollabStatus)) {
        nextCollabStatus = existing.status;
      }
    }

    const agentId = String(
      rawTask.agent_id
      || rawTask.runtime
      || rawTask.native_ref?.runtime
      || existing?.agent_id
      || '',
    ).trim() || null;
    const seatId = String(
      rawTask.seat_id
      || rawTask.seat
      || rawTask.execution_profile_ref
      || rawTask.executor
      || rawTask.runner_ref
      || existing?.seat_id
      || agentId
      || '',
    ).trim() || null;
    const agentName = String(
      rawTask.agent_name
      || rawTask.seat_name
      || rawTask.name
      || existing?.agent_name
      || seatId
      || agentId
      || '',
    ).trim() || null;
    const model = rawTask.execution_binding?.model !== undefined
      ? (rawTask.execution_binding.model ? String(rawTask.execution_binding.model).trim() : null)
      : rawTask.model !== undefined
        ? (rawTask.model ? String(rawTask.model).trim() : null)
        : (existing?.model ?? null);

    const parentTaskId = rawTask.parent_task_id !== undefined
      ? (rawTask.parent_task_id ? String(rawTask.parent_task_id).trim() : null)
      : (existing?.parent_task_id ?? null);

    const rawTitle = rawTask.title || rawTask.goal || existing?.title || agentName || taskId;
    const title = sanitizeSecretText(String(rawTitle)).slice(0, 160) || taskId;
    const rawSummary = rawTask.result_capsule?.summary
      ?? rawTask.summary
      ?? rawTask.activity
      ?? rawTask.goal;
    const summary = typeof rawSummary === 'string' && rawSummary.trim()
      ? sanitizeSecretText(stripReasoningScratchpad(rawSummary.trim()))
      : (existing?.summary ?? null);
    const rawDetail = rawTask.detail
      ?? rawTask.takeover?.reason
      ?? rawTask.takeover?.prompt
      ?? rawTask.failure?.error
      ?? rawTask.cancellation?.reason
      ?? rawTask.error;
    const detail = typeof rawDetail === 'string' && rawDetail.trim()
      ? sanitizeSecretText(stripReasoningScratchpad(rawDetail.trim()))
      : (existing?.detail ?? null);
    const progress = typeof rawTask.progress === 'string' && rawTask.progress.trim()
      ? sanitizeSecretText(rawTask.progress.trim())
      : (existing?.progress ?? null);
    const avatarSpec = rawTask.avatar_spec && typeof rawTask.avatar_spec === 'object' && !Array.isArray(rawTask.avatar_spec)
      ? sanitizeEventObject(rawTask.avatar_spec)
      : (existing?.avatar_spec ?? null);

    const incomingLogs = [];
    if (Array.isArray(rawTask.logs)) {
      for (const line of rawTask.logs) {
        const cleaned = sanitizeSecretText(stripReasoningScratchpad(String(line ?? '')));
        if (cleaned) incomingLogs.push(cleaned);
      }
    } else if (typeof rawTask.output_delta === 'string' && rawTask.output_delta) {
      const cleaned = sanitizeSecretText(stripReasoningScratchpad(rawTask.output_delta));
      if (cleaned) incomingLogs.push(...(existing?.logs || []), cleaned);
    } else if (typeof rawTask.logs === 'string' && rawTask.logs.trim()) {
      const cleaned = sanitizeSecretText(stripReasoningScratchpad(rawTask.logs));
      if (cleaned) incomingLogs.push(cleaned);
    }
    const logs = incomingLogs.length ? incomingLogs.slice(-50) : (existing?.logs || []);

    const updatedAt = rawTask.updated_at ?? eventTime ?? existing?.updated_at ?? null;
    const nextTask = {
      task_id: taskId,
      attempt_id: nextAttemptId,
      run_id: runState.runId,
      parent_task_id: parentTaskId,
      agent_id: agentId,
      seat_id: seatId,
      agent_name: agentName,
      model,
      status: nextCollabStatus,
      title,
      summary,
      detail,
      progress,
      logs,
      avatar_spec: avatarSpec,
      updated_at: updatedAt,
    };

    if (!plan.taskOrder.includes(taskId)) plan.taskOrder.push(taskId);
    const prevJson = existing ? JSON.stringify(existing) : '';
    plan.tasks.set(taskId, nextTask);
    this._recomputeCollabCounts(plan, rawTask);

    const aid = String(rawTask.activity_id || '').trim() || `collab:${taskId}`;
    const activityStatus = collabStatusToActivityStatus(nextCollabStatus);
    const activityChanged = this._upsert(runState, {
      activity_id: aid,
      type: 'external_agent',
      title,
      status: activityStatus,
      collab_status: nextCollabStatus,
      summary: summary || undefined,
      provider: rawTask.provider || undefined,
      agent_id: agentId || undefined,
      agent_name: agentName || undefined,
      task_id: taskId,
      attempt_id: nextAttemptId || undefined,
      parent_task_id: parentTaskId || undefined,
      seat_id: seatId || undefined,
      model: model || undefined,
      avatar_spec: avatarSpec || undefined,
      progress: progress || undefined,
      started_at: rawTask.started_at ?? (nextCollabStatus === 'running' ? eventTime : undefined),
      finished_at: rawTask.finished_at ?? (STRICT_COLLAB_TERMINAL_STATUSES.has(nextCollabStatus) ? eventTime : undefined),
      error: nextCollabStatus === 'blocked' ? (detail || undefined) : undefined,
      raw_record: rawTask,
    }, { allowTerminalOverride: allowTerminalOverride || attemptChanged || STRICT_COLLAB_TERMINAL_STATUSES.has(nextCollabStatus) });

    return activityChanged || prevJson !== JSON.stringify(nextTask);
  }

  _consumeCollabPlan(runState, safePayload, { eventTime, allowTerminalOverride = false } = {}) {
    const plan = this._ensureCollabPlan(runState, safePayload, { eventTime });
    if (typeof safePayload.status === 'string' && safePayload.status.trim()) {
      const nextPlanStatus = normalizeCollabStatus(safePayload.status, plan.status || 'running');
      if (allowTerminalOverride || !STRICT_COLLAB_TERMINAL_STATUSES.has(plan.status) || STRICT_COLLAB_TERMINAL_STATUSES.has(nextPlanStatus)) {
        plan.status = nextPlanStatus;
      }
    }
    let changed = false;
    const tasks = Array.isArray(safePayload.tasks) ? safePayload.tasks : [];
    for (const rawTask of tasks) {
      changed = this._upsertCollabTask(runState, rawTask, {
        defaultStatus: 'idle',
        eventTime,
        allowTerminalOverride,
      }) || changed;
    }
    this._recomputeCollabCounts(plan, safePayload);
    return changed || tasks.length > 0;
  }

  _consumeCollabTask(runState, safePayload, { eventTime } = {}) {
    const plan = this._ensureCollabPlan(runState, {}, { eventTime });
    const changed = this._upsertCollabTask(runState, safePayload, {
      defaultStatus: 'running',
      eventTime,
    });
    this._recomputeCollabCounts(plan, safePayload);
    if (plan.totalCount > 0 && plan.completedCount === plan.totalCount && !STRICT_COLLAB_TERMINAL_STATUSES.has(plan.status)) {
      plan.status = 'done';
    } else if ([...plan.tasks.values()].some(t => t.status === 'blocked') && ![...plan.tasks.values()].some(t => t.status === 'running' || t.status === 'thinking')) {
      plan.status = 'blocked';
    }
    return changed;
  }

  _consumeCollabWorkerStatus(runState, safePayload, { eventTime } = {}) {
    if (safePayload.task_id || safePayload.id) {
      return this._consumeCollabTask(runState, safePayload, { eventTime });
    }
    return this._consumeSubagentPayload(runState, safePayload, safePayload, {
      defaultStatus: 'running',
      eventTime,
    });
  }

  _consumeCollabCompleted(runState, safePayload, { eventTime } = {}) {
    const plan = this._ensureCollabPlan(runState, safePayload, { eventTime });
    const finalCollabStatus = normalizeCollabStatus(safePayload.status, 'done');
    const settledFallback = STRICT_COLLAB_TERMINAL_STATUSES.has(finalCollabStatus) ? finalCollabStatus : 'done';
    let changed = false;

    if (Array.isArray(safePayload.tasks)) {
      for (const rawTask of safePayload.tasks) {
        changed = this._upsertCollabTask(runState, rawTask, {
          defaultStatus: settledFallback,
          eventTime,
          allowTerminalOverride: true,
        }) || changed;
      }
    }

    for (const [taskId, task] of plan.tasks.entries()) {
      if (!STRICT_COLLAB_TERMINAL_STATUSES.has(task.status)) {
        changed = this._upsertCollabTask(runState, {
          ...task,
          task_id: taskId,
          status: settledFallback,
          updated_at: safePayload.updated_at ?? eventTime ?? task.updated_at,
        }, { defaultStatus: settledFallback, eventTime, allowTerminalOverride: true }) || changed;
      }
    }

    plan.status = settledFallback;
    this._recomputeCollabCounts(plan, safePayload);
    return changed || true;
  }

  _consumeApprovalPayload(runState, rawApproval, { defaultStatus = 'waiting_user', eventTime } = {}) {
    if (!rawApproval || typeof rawApproval !== 'object' || Array.isArray(rawApproval)) return false;
    const approvalId = String(rawApproval.approval_id || '').trim();
    const requestId = String(rawApproval.request_id || '').trim();
    let aid = String(rawApproval.activity_id || '').trim();
    if (!aid) {
      if (approvalId) aid = `approval:${approvalId}`;
      else if (requestId) aid = `approval:${requestId}`;
      else {
        const openApproval = [...runState.items.entries()].find(
          ([k, it]) => k.startsWith('approval:') && it.status === 'waiting_user',
        );
        aid = openApproval ? openApproval[0] : `${runState.runId}:approval`;
      }
    }

    let status = defaultStatus;
    const choice = typeof rawApproval.choice === 'string' ? rawApproval.choice.trim().toLowerCase() : '';
    if (choice) {
      if (['once', 'session', 'always', 'approve', 'approved', 'allow', 'yes'].includes(choice)) {
        status = 'completed';
      } else if (['deny', 'no', 'reject', 'rejected'].includes(choice)) {
        status = 'cancelled';
      }
    } else if (typeof rawApproval.status === 'string' && rawApproval.status.trim()) {
      const s = rawApproval.status.trim().toLowerCase();
      if (s === 'pending' || s === 'waiting_for_approval') status = 'waiting_user';
      else if (['authorized', 'executing', 'succeeded', 'completed'].includes(s)) status = 'completed';
      else if (['cancelled', 'denied', 'expired'].includes(s)) status = s === 'failed' ? 'failed' : 'cancelled';
      else status = normalizeObservedStatus(s, defaultStatus);
    }

    const summary = rawApproval.summary
      || rawApproval.reason
      || rawApproval.command
      || rawApproval.action_kind
      || undefined;

    const existing = runState.items.get(aid);
    const startedAt = rawApproval.started_at ?? (status === 'waiting_user' ? eventTime : undefined);
    const finishedAt = rawApproval.finished_at ?? (TERMINAL_ACTIVITY_STATUSES.has(status) && (existing?.started_at !== undefined || startedAt !== undefined) ? eventTime : undefined);

    return this._upsert(runState, {
      activity_id: aid,
      type: 'auth_wait',
      title: rawApproval.title || (rawApproval.action_kind ? `等待审批 · ${rawApproval.action_kind}` : '等待执行审批'),
      status,
      ...(approvalId ? { approval_id: approvalId } : {}),
      summary: typeof summary === 'string' ? summary : undefined,
      provider: rawApproval.provider_id || rawApproval.provider || undefined,
      started_at: startedAt,
      finished_at: finishedAt,
      raw_record: rawApproval,
    }, { allowTerminalOverride: true });
  }

  _consumeActivityRecord(runState, rawAct, { eventTime } = {}) {
    if (!rawAct || typeof rawAct !== 'object' || Array.isArray(rawAct)) return false;
    const content = rawAct.content && typeof rawAct.content === 'object' && !Array.isArray(rawAct.content)
      ? rawAct.content
      : rawAct;
    const aid = String(
      rawAct.activity_id
      || rawAct.messageId
      || rawAct.message_id
      || rawAct.id
      || content.activity_id
      || content.id
      || `${runState.runId}:activity`,
    ).trim();
    const rawType = String(content.type || rawAct.activityType || rawAct.activity_type || '').trim().toLowerCase();
    const type = ACTIVITY_TYPE_SET.has(rawType)
      ? rawType
      : classifyActivityType({ ...rawAct, ...content });

    if (type === 'reasoning') {
      const vis = extractVisibleReasoningSummary({ ...rawAct, ...content, activity_id: aid });
      if (!vis || (!vis.summary && !runState.items.has(aid))) return false;
      return this._upsert(runState, {
        activity_id: aid,
        type: 'reasoning',
        title: vis.title,
        status: vis.status,
        summary: vis.summary,
        summary_blocks: vis.summary_blocks,
        provider: vis.provider,
        started_at: vis.started_at ?? eventTime,
        finished_at: vis.finished_at,
        duration_ms: vis.duration_ms,
      });
    }

    const status = normalizeObservedStatus(content.status ?? rawAct.status, 'running');
    const sources = extractObservedSources(content, rawAct);
    return this._upsert(runState, {
      activity_id: aid,
      type,
      title: content.title || rawAct.title || defaultTitleForType(type, {
        toolName: content.tool_name || content.tool,
        provider: content.provider,
        agentId: content.agent_id,
      }),
      status,
      summary: typeof content.summary === 'string' ? content.summary : (typeof rawAct.summary === 'string' ? rawAct.summary : undefined),
      provider: content.provider ?? rawAct.provider,
      tool_name: content.tool_name ?? content.tool ?? rawAct.tool_name,
      agent_id: content.agent_id ?? rawAct.agent_id,
      agent_name: content.agent_name ?? rawAct.agent_name,
      progress: content.progress ?? rawAct.progress,
      sources: sources.length ? sources : undefined,
      steps: content.steps ?? rawAct.steps,
      started_at: content.started_at ?? rawAct.started_at ?? (status === 'running' ? eventTime : undefined),
      finished_at: content.finished_at ?? rawAct.finished_at,
      duration_ms: content.duration_ms ?? rawAct.duration_ms,
      error: content.error ?? rawAct.error,
      action: content.action ?? rawAct.action,
      raw_record: content,
    });
  }

  _consumeOptionalMetadata(runState, safePayload, { eventTime } = {}) {
    let changed = false;

    // 1. Public visible reasoning/thinking summary ONLY (never hidden CoT or empty summary!).
    const visReasoning = extractVisibleReasoningSummary(safePayload);
    if (visReasoning) {
      const aid = String(visReasoning.id || `${runState.runId}:reasoning`);
      const existing = runState.items.get(aid);
      if (visReasoning.summary || (visReasoning.statusOnlyUpdate && existing?.summary)) {
        changed = this._upsert(runState, {
          activity_id: aid,
          type: 'reasoning',
          title: visReasoning.title,
          status: visReasoning.status,
          summary: visReasoning.summary,
          summary_blocks: visReasoning.summary_blocks,
          provider: visReasoning.provider,
          started_at: visReasoning.started_at,
          finished_at: visReasoning.finished_at,
          duration_ms: visReasoning.duration_ms,
        }) || changed;
      }
    }

    // 2. Explicit memory / recall activity payload when emitted outside tool.status.
    const rawMemory = safePayload.memory ?? safePayload.recall;
    if (rawMemory && typeof rawMemory === 'object' && !Array.isArray(rawMemory) && !safePayload.tool) {
      const aid = rawMemory.activity_id || rawMemory.id || `${runState.runId}:memory`;
      changed = this._upsert(runState, {
        activity_id: aid,
        type: 'memory',
        title: rawMemory.title || '记忆检索',
        status: normalizeObservedStatus(rawMemory.status, 'completed'),
        summary: typeof rawMemory.summary === 'string' ? rawMemory.summary : undefined,
        started_at: rawMemory.started_at ?? safePayload.started_at,
        finished_at: rawMemory.finished_at ?? safePayload.finished_at,
        duration_ms: rawMemory.duration_ms,
        raw_record: rawMemory,
      }) || changed;
    }

    // 3. Explicit external_agent / OAR / subagent status payload when emitted outside tool.status.
    const rawAgent = safePayload.external_agent ?? safePayload.oar ?? safePayload.subagent;
    if (rawAgent && typeof rawAgent === 'object' && !Array.isArray(rawAgent) && !safePayload.tool) {
      changed = this._consumeSubagentPayload(runState, rawAgent, safePayload, { defaultStatus: 'running', eventTime }) || changed;
    }

    // 4. Explicit approval metadata when emitted in state/payload.
    if (safePayload.approval && typeof safePayload.approval === 'object' && !Array.isArray(safePayload.approval) && !safePayload.tool) {
      changed = this._consumeApprovalPayload(runState, safePayload.approval, { defaultStatus: 'waiting_user', eventTime }) || changed;
    }

    // 5. Explicit task_recovery metadata when emitted in payload.
    if (safePayload.task_recovery && typeof safePayload.task_recovery === 'object' && !safePayload.tool) {
      const rec = safePayload.task_recovery;
      const aid = rec.activity_id || rec.task_id || `${runState.runId}:recovery`;
      changed = this._upsert(runState, {
        activity_id: aid,
        type: 'task_recovery',
        title: rec.title || '任务状态恢复',
        status: normalizeObservedStatus(rec.status, 'unknown'),
        summary: typeof rec.summary === 'string' ? rec.summary : undefined,
        agent_id: typeof rec.agent_id === 'string' ? rec.agent_id : undefined,
        started_at: rec.started_at ?? safePayload.started_at,
        finished_at: rec.finished_at ?? safePayload.finished_at,
        error: typeof rec.error === 'string' ? rec.error : undefined,
        raw_record: rec,
      }) || changed;
    }

    // 6. Structured activities list or single activity object (e.g. genui.state / state.snapshot / state.delta).
    if (Array.isArray(safePayload.activities)) {
      for (const act of safePayload.activities) {
        changed = this._consumeActivityRecord(runState, act, { eventTime }) || changed;
      }
    } else if (safePayload.activity && typeof safePayload.activity === 'object' && !Array.isArray(safePayload.activity)) {
      changed = this._consumeActivityRecord(runState, safePayload.activity, { eventTime }) || changed;
    }

    // 7. Explicit steps timeline when emitted on state/run frames.
    if (!safePayload.tool && Array.isArray(safePayload.steps) && safePayload.steps.length > 0) {
      const aid = safePayload.activity_id || `${runState.runId}:steps`;
      changed = this._upsert(runState, {
        activity_id: aid,
        type: 'generic',
        title: safePayload.title || '执行步骤',
        status: normalizeObservedStatus(safePayload.status, 'running'),
        steps: safePayload.steps,
        started_at: safePayload.started_at,
        finished_at: safePayload.finished_at,
      }) || changed;
    }

    // 8. Explicit top-level sources/citations when emitted outside tool.status.
    if (!safePayload.tool && (Array.isArray(safePayload.sources) || Array.isArray(safePayload.citations))) {
      const sources = extractObservedSources(safePayload);
      if (sources.length > 0) {
        const aid = safePayload.activity_id || `${runState.runId}:sources`;
        changed = this._upsert(runState, {
          activity_id: aid,
          type: 'search',
          title: safePayload.title || '参考来源',
          status: normalizeObservedStatus(safePayload.status, 'completed'),
          sources,
          provider: safePayload.provider || safePayload.runtime?.provider,
          started_at: safePayload.started_at,
          finished_at: safePayload.finished_at,
        }) || changed;
      }
    }

    return changed;
  }

  _settleInFlightReasoning(runState, { finishedAt } = {}) {
    let changed = false;
    for (const [aid, item] of runState.items.entries()) {
      if (item.type === 'reasoning' && item.status === 'running') {
        changed = this._upsert(runState, {
          activity_id: aid,
          type: 'reasoning',
          status: 'completed',
          ...(finishedAt !== undefined && item.started_at !== undefined ? { finished_at: finishedAt } : {}),
        }) || changed;
      }
    }
    return changed;
  }

  consume(event, { sessionId, originSessionId, target } = {}) {
    if (!event || typeof event !== 'object') return false;

    const rawEnvelope = event.payload || event.data || event;
    if (!rawEnvelope || typeof rawEnvelope !== 'object') return false;

    // Unwrap mimi-ui/1 canonical, Classic Hermes Session SSE, or `/v1/runs/{rid}/events` SSE seamlessly.
    const isUiEnvelope = rawEnvelope.contract === UI_CONTRACT || event.contract === UI_CONTRACT;
    const envelope = event.contract === UI_CONTRACT ? event : rawEnvelope;
    const rawEventName = typeof event.name === 'string' && event.name !== 'message' ? event.name : '';
    const eventType = String(
      event.name === 'mimi-ui:event'
        ? envelope.type
        : isUiEnvelope
          ? (envelope.type || rawEventName || envelope.event || event.event || '')
          : (rawEventName || envelope.event || event.event || envelope.type || event.type || ''),
    ).trim();
    if (!eventType) return false;

    // Never project hidden/raw CoT events!
    if (SUPPRESSED_COT_EVENTS.has(eventType)) return false;

    const innerPayload = isUiEnvelope && envelope.payload && typeof envelope.payload === 'object'
      ? envelope.payload
      : envelope;
    const safePayload = sanitizeEventObject(innerPayload);

    const callerSid = sessionId ? String(sessionId).trim() : '';
    const callerOriginSid = originSessionId ? String(originSessionId).trim() : '';
    const explicitEventSid = String(envelope.session_id || safePayload.session_id || '').trim();

    // Strict cross-session guard: if caller scoped to a session, reject events explicitly stamped for another session.
    if (
      callerSid
      && explicitEventSid
      && explicitEventSid !== callerSid
      && explicitEventSid !== callerOriginSid
      && explicitEventSid !== 'capability-setup'
    ) {
      return false;
    }

    const effectiveSessionId = String(
      callerSid
      || (explicitEventSid !== 'capability-setup' ? explicitEventSid : '')
      || callerOriginSid
      || this.sessionId
      || '',
    );

    const eventTime = validTimestamp(
      safePayload.finished_at ?? envelope.timestamp ?? safePayload.timestamp ?? envelope.ts ?? safePayload.ts,
    );

    if (eventType === 'dispatch.accepted') {
      if (safePayload.target && effectiveSessionId) {
        this.targetBySession.set(effectiveSessionId, sanitizeEventObject(safePayload.target));
      }
      return false;
    }

    if (eventType === 'browser:handoff-resumed' || eventType === 'browser:handoff-cancelled') {
      const hid = String(safePayload.handoff_id || '');
      const ref = this.handoffToRun.get(hid);
      if (ref && ref.sessionId && effectiveSessionId && ref.sessionId !== effectiveSessionId && ref.sessionId !== callerOriginSid) {
        return false;
      }
      const rid = String(safePayload.run_id || ref?.runId || 'handoff-run');
      const runState = this._ensureRun(rid, effectiveSessionId || ref?.sessionId || '', callerOriginSid);
      const aid = ref?.activityId || (hid ? `handoff:${hid}` : `${rid}:browser_handoff`);
      return this._upsert(runState, {
        activity_id: aid,
        type: 'browser_handoff',
        status: eventType === 'browser:handoff-resumed' ? 'completed' : 'cancelled',
        finished_at: safePayload.finished_at ?? eventTime,
      }, { allowTerminalOverride: true });
    }

    if (eventType === 'takeover.resumed' || eventType === 'takeover.cancelled') {
      const tid = String(safePayload.takeover_id || safePayload.handoff_id || '');
      const ref = this.takeoverToRun.get(tid);
      if (ref && ref.sessionId && effectiveSessionId && ref.sessionId !== effectiveSessionId && ref.sessionId !== callerOriginSid) {
        return false;
      }
      const rid = String(safePayload.run_id || ref?.runId || '');
      if (!rid) return false;
      const runState = this._ensureRun(rid, effectiveSessionId || ref?.sessionId || '', callerOriginSid);
      const aid = ref?.activityId || safePayload.activity_id || (tid ? `takeover:${tid}` : `${rid}:takeover`);
      return this._upsert(runState, {
        activity_id: aid,
        status: eventType === 'takeover.resumed' ? 'completed' : 'cancelled',
        finished_at: safePayload.finished_at ?? eventTime,
      }, { allowTerminalOverride: true });
    }

    if (eventType === 'auth.resolved' || eventType === 'capability:auth-resolved') {
      const providerId = String(safePayload.provider_id || safePayload.provider || safePayload.source || '').trim();
      if (!providerId) return false;
      let anyChanged = false;
      for (const runState of this.runs.values()) {
        if (effectiveSessionId && runState.sessionId && runState.sessionId !== effectiveSessionId) continue;
        for (const [aid, item] of runState.items.entries()) {
          if (item.type === 'auth_wait' && item.status === 'waiting_user' && item.provider === providerId) {
            anyChanged = this._upsert(runState, {
              activity_id: aid,
              type: 'auth_wait',
              status: 'completed',
              finished_at: safePayload.finished_at ?? eventTime,
            }, { allowTerminalOverride: true }) || anyChanged;
          }
        }
      }
      return anyChanged;
    }

    const runId = String(
      envelope.run_id
      || safePayload.run_id
      || (eventType === 'browser.handoff' || eventType === 'browser:handoff'
        ? (this.handoffToRun.get(String(safePayload.handoff_id || ''))?.runId || 'handoff-run')
        : '')
      || '',
    );
    if (!runId) return false;

    const runState = this._ensureRun(runId, effectiveSessionId, callerOriginSid);

    // Sequence idempotency check (allowing sticky failure/cancellation overrides).
    const seq = Number.isInteger(envelope.seq)
      ? envelope.seq
      : (Number.isInteger(safePayload.seq) ? safePayload.seq : null);
    const isTerminalControlFrame = [
      'run.failed', 'turn.failed', 'run.cancelled', 'turn.cancelled', 'run.interrupted',
      'run.completed', 'turn.completed', 'collab.completed', 'error', 'done',
      'approval.responded', 'approval.resolved', 'approval:updated',
    ].includes(eventType)
      || Boolean(safePayload.cancelled || safePayload.interrupted || safePayload.failed || safePayload.error);
    if (seq !== null) {
      if (seq <= runState.lastSeq && !isTerminalControlFrame) {
        return false;
      }
      if (seq > runState.lastSeq) runState.lastSeq = seq;
    }

    // Strict post-terminal guard: once settled (completed/failed/cancelled), late delta/start frames cannot reopen the run!
    const isSettledStrict = Boolean(runState.terminal && STRICT_TERMINAL_STATUSES.has(runState.terminal));
    if (isSettledStrict && !isTerminalControlFrame) {
      // Allow only explicit terminal resolution of an already-tracked item (e.g. late auth-required status=completed).
      const explicitStatus = normalizeObservedStatus(safePayload.status, 'running');
      if (!STRICT_TERMINAL_STATUSES.has(explicitStatus)) {
        return false;
      }
    }

    let changed = false;

    switch (eventType) {
      case 'turn.started':
      case 'run.started':
      case 'run.queued':
      case 'run.stopping':
      case 'run.steered': {
        if (isSettledStrict) return false;
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        if (runState.items.size === 0 && eventType !== 'run.steered') {
          const seatTarget = target || this.targetBySession.get(effectiveSessionId);
          const provider = safePayload.provider || safePayload.runtime?.provider;
          const title = eventType === 'run.stopping'
            ? '正在停止'
            : (eventType === 'run.queued' ? '排队等待中' : '正在运行');
          changed = this._upsert(runState, {
            activity_id: `${runId}:generic`,
            type: 'generic',
            title,
            status: 'running',
            provider,
            agent_id: safePayload.agent_id || seatTarget?.seat_id,
            started_at: safePayload.started_at,
          }) || changed;
        } else if (eventType === 'run.stopping') {
          const gen = runState.items.get(`${runId}:generic`);
          if (gen && gen.status === 'running' && gen.title === '正在运行') {
            changed = this._upsert(runState, {
              activity_id: `${runId}:generic`,
              type: 'generic',
              title: '正在停止',
              status: 'running',
            }) || changed;
          }
        } else if (eventType === 'run.steered') {
          const steerText = typeof safePayload.message === 'string'
            ? safePayload.message
            : (typeof safePayload.text === 'string' ? safePayload.text : undefined);
          changed = this._upsert(runState, {
            activity_id: safePayload.activity_id || `${runId}:steered:${safePayload.seq ?? runState.items.size}`,
            type: 'generic',
            title: '已按你的补充调整方向',
            status: 'completed',
            ...(steerText ? { summary: steerText } : {}),
            started_at: eventTime,
            finished_at: eventTime,
          }) || changed;
        }
        return changed;
      }

      case 'step.started':
      case 'step.completed':
      case 'step.failed': {
        const stepId = String(safePayload.step_id || safePayload.stepName || safePayload.name || safePayload.id || `step-${runState.items.size + 1}`);
        const stepLabel = String(safePayload.label || safePayload.title || safePayload.stepName || safePayload.name || stepId);
        const stepStatus = eventType === 'step.completed'
          ? 'completed'
          : (eventType === 'step.failed' ? 'failed' : normalizeObservedStatus(safePayload.status, 'running'));
        const aid = safePayload.activity_id || `${runId}:steps`;
        return this._upsert(runState, {
          activity_id: aid,
          type: 'generic',
          title: safePayload.group_title || '执行步骤',
          status: stepStatus === 'failed' ? 'failed' : 'running',
          steps: [{
            id: stepId,
            label: stepLabel,
            description: safePayload.description || safePayload.summary,
            status: stepStatus,
          }],
          started_at: safePayload.started_at ?? eventTime,
          ...(stepStatus === 'failed' && safePayload.error ? { error: safePayload.error } : {}),
        });
      }

      case 'reasoning.summary.delta':
      case 'response.reasoning_summary_text.delta': {
        const delta = typeof safePayload.delta === 'string'
          ? stripReasoningScratchpad(safePayload.delta)
          : (typeof safePayload.text === 'string' ? stripReasoningScratchpad(safePayload.text) : '');
        const aid = String(safePayload.item_id || safePayload.activity_id || `${runId}:reasoning`);
        const existing = runState.items.get(aid);
        const combined = `${existing?.summary || ''}${delta}`.trim();
        if (!combined) return false;
        return this._upsert(runState, {
          activity_id: aid,
          type: 'reasoning',
          title: safePayload.title || existing?.title || '思考摘要',
          status: 'running',
          summary: combined,
          provider: safePayload.provider || safePayload.runtime?.provider,
          started_at: safePayload.started_at ?? eventTime,
        });
      }

      case 'reasoning.summary':
      case 'reasoning.summary.done':
      case 'response.reasoning_summary_text.done':
      case 'response.reasoning_summary_part.done': {
        const aid = String(safePayload.item_id || safePayload.activity_id || `${runId}:reasoning`);
        const existing = runState.items.get(aid);
        const vis = extractVisibleReasoningSummary(safePayload);
        const directText = vis?.summary
          || (typeof safePayload.text === 'string' ? sanitizeSecretText(stripReasoningScratchpad(safePayload.text)) : '')
          || (typeof safePayload.part?.text === 'string' ? sanitizeSecretText(stripReasoningScratchpad(safePayload.part.text)) : '');
        const finalSummary = directText || existing?.summary || '';
        if (!finalSummary.trim()) return false;
        const isDone = eventType !== 'reasoning.summary' || safePayload.status === 'completed' || safePayload.done === true;
        return this._upsert(runState, {
          activity_id: aid,
          type: 'reasoning',
          title: vis?.title || safePayload.title || existing?.title || '思考摘要',
          status: isDone ? 'completed' : normalizeObservedStatus(safePayload.status, 'running'),
          summary: finalSummary,
          summary_blocks: vis?.summary_blocks,
          provider: vis?.provider || safePayload.provider || safePayload.runtime?.provider,
          started_at: vis?.started_at ?? safePayload.started_at ?? existing?.started_at,
          finished_at: vis?.finished_at ?? safePayload.finished_at ?? (isDone && (existing?.started_at !== undefined || safePayload.started_at !== undefined) ? eventTime : undefined),
          duration_ms: vis?.duration_ms ?? safePayload.duration_ms,
        });
      }

      case 'response.output_item.added':
      case 'response.output_item.done': {
        const item = safePayload.item;
        if (!item || typeof item !== 'object') return false;
        if (item.type === 'reasoning') {
          const blocks = extractVisibleSummaryBlocks(item.summary);
          const aid = String(item.id || safePayload.activity_id || `${runId}:reasoning`);
          const existing = runState.items.get(aid);
          const summaryText = blocks.length ? blocks.join('\n\n') : (existing?.summary || '');
          // Empty `summary: []` on `output_item.added` creates ZERO card!
          if (!summaryText) return false;
          const status = eventType === 'response.output_item.done'
            ? normalizeObservedStatus(item.status, 'completed')
            : normalizeObservedStatus(item.status, 'running');
          return this._upsert(runState, {
            activity_id: aid,
            type: 'reasoning',
            title: item.title || existing?.title || '思考摘要',
            status,
            summary: summaryText,
            ...(blocks.length ? { summary_blocks: blocks } : {}),
            started_at: item.started_at ?? safePayload.started_at ?? eventTime,
            finished_at: status === 'completed' ? (item.finished_at ?? safePayload.finished_at ?? eventTime) : undefined,
          });
        }
        return false;
      }

      case 'message.started':
      case 'text.delta':
      case 'assistant.delta':
      case 'message.delta':
      case 'message.interim':
      case 'assistant.commentary':
      case 'genui.block': {
        if (isSettledStrict) return false;
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        // Once visible answer/commentary deltas stream without new reasoning updates, settle in-flight reasoning summary.
        if (
          ['text.delta', 'assistant.delta', 'message.delta', 'message.interim', 'assistant.commentary'].includes(eventType)
          && safePayload.reasoning_summary === undefined
          && safePayload.thinking_summary === undefined
          && safePayload.reasoning === undefined
        ) {
          changed = this._settleInFlightReasoning(runState, { finishedAt: eventTime }) || changed;
        }
        return changed;
      }

      case 'genui.state':
      case 'mimi-ui:state':
      case 'state.snapshot':
      case 'state.delta': {
        return this._consumeOptionalMetadata(runState, safePayload, { eventTime });
      }

      case 'activity.snapshot':
      case 'activity.delta':
      case 'activity.started':
      case 'activity.updated':
      case 'activity.completed': {
        const defaultStatus = eventType === 'activity.completed' ? 'completed' : 'running';
        return this._consumeActivityRecord(
          runState,
          { status: defaultStatus, ...safePayload },
          { eventTime },
        );
      }

      case 'collab.plan': {
        return this._consumeCollabPlan(runState, safePayload, { eventTime });
      }

      case 'collab.task.updated': {
        return this._consumeCollabTask(runState, safePayload, { eventTime });
      }

      case 'collab.worker.status': {
        return this._consumeCollabWorkerStatus(runState, safePayload, { eventTime });
      }

      case 'collab.completed': {
        return this._consumeCollabCompleted(runState, safePayload, { eventTime });
      }

      case 'subagent.spawn_requested':
      case 'subagent.start':
      case 'subagent.started':
      case 'subagent.progress':
      case 'subagent_progress':
      case 'subagent.tool':
      case 'subagent.text':
      case 'subagent.complete':
      case 'subagent.completed':
      case 'subagent.failed':
      case 'subagent.cancelled': {
        const isTerminalSub = ['subagent.complete', 'subagent.completed', 'subagent.failed', 'subagent.cancelled'].includes(eventType);
        const defaultSubStatus = eventType === 'subagent.failed'
          ? 'failed'
          : eventType === 'subagent.cancelled'
            ? 'cancelled'
            : isTerminalSub
              ? 'completed'
              : 'running';
        return this._consumeSubagentPayload(runState, safePayload, safePayload, {
          defaultStatus: defaultSubStatus,
          eventTime,
        });
      }

      case 'tool.status':
      case 'tool.started':
      case 'tool.call':
      case 'tool.progress':
      case 'tool.completed':
      case 'tool.result':
      case 'tool.failed':
      case 'tool.output_risk': {
        const toolName = String(safePayload.tool || safePayload.tool_name || safePayload.name || '').trim();
        // Never surface Hermes internal `_thinking` scratchpad relay as a tool or reasoning card!
        if (toolName === '_thinking') return false;

        const phase = (eventType === 'tool.started' || eventType === 'tool.call')
          ? 'start'
          : (eventType === 'tool.progress' || eventType === 'tool.output_risk')
            ? 'progress'
            : (eventType === 'tool.completed' || eventType === 'tool.result' || eventType === 'tool.failed')
              ? 'complete'
              : 'status';
        const aid = this._resolveToolActivityId(runState, safePayload, toolName, phase);
        const existing = runState.items.get(aid);

        const rawResultInput = safePayload.result !== undefined
          ? safePayload.result
          : ((eventType === 'tool.completed' || eventType === 'tool.result') && safePayload.preview !== undefined ? safePayload.preview : undefined);
        const parsedResult = parseMaybeJson(rawResultInput) ?? rawResultInput;
        const parsedArgs = parseMaybeJson(safePayload.args ?? safePayload.arguments) ?? (safePayload.args ?? safePayload.arguments);

        const type = classifyActivityType({
          ...safePayload,
          tool: toolName || existing?.tool_name,
          ...(parsedResult && typeof parsedResult === 'object' ? { backend_kind: parsedResult.native_ref?.backend_kind } : {}),
        });

        let defaultToolStatus = 'running';
        if (eventType === 'tool.failed' || safePayload.error === true || safePayload.is_error === true) {
          defaultToolStatus = 'failed';
        } else if (eventType === 'tool.completed' || eventType === 'tool.result') {
          defaultToolStatus = 'completed';
        }
        let status = normalizeObservedStatus(safePayload.status, defaultToolStatus);
        if ((eventType === 'tool.completed' || eventType === 'tool.result') && (safePayload.error === true || safePayload.is_error === true)) {
          status = 'failed';
        }
        if (parsedResult && typeof parsedResult === 'object' && !Array.isArray(parsedResult)) {
          if (
            parsedResult.status === 'needs_authorization'
            || parsedResult.auth_required === true
            || parsedResult.auth_state === 'auth.required'
            || parsedResult.takeover_required === true
          ) {
            status = 'waiting_user';
          } else if (status === 'completed' && typeof parsedResult.status === 'string') {
            const innerStatus = normalizeObservedStatus(parsedResult.status, 'completed');
            if (['waiting_user', 'failed', 'cancelled', 'unknown'].includes(innerStatus)) {
              status = innerStatus;
            }
          }
        }

        const mcpServer = type === 'mcp' ? parseMcpToolIdentity(toolName || existing?.tool_name, safePayload) : null;
        const skillName = typeof safePayload.skill_name === 'string' && safePayload.skill_name.trim()
          ? safePayload.skill_name.trim()
          : typeof safePayload.skill === 'string' && safePayload.skill.trim()
            ? safePayload.skill.trim()
            : typeof safePayload.skill?.name === 'string'
              ? safePayload.skill.name.trim()
              : undefined;
        const agentId = safePayload.agent_id
          || safePayload.external_agent?.agent_id
          || safePayload.external_agent?.runtime
          || safePayload.external_agent?.native_ref?.runtime
          || safePayload.oar?.agent_id
          || safePayload.oar?.runtime
          || safePayload.oar?.native_ref?.runtime
          || (parsedResult && typeof parsedResult === 'object'
            ? (parsedResult.native_ref?.runtime || parsedResult.agent_id || parsedResult.oar_runtime || parsedResult.runtime)
            : undefined)
          || (parsedArgs && typeof parsedArgs === 'object'
            ? (parsedArgs.oar_runtime || parsedArgs.agent_id || parsedArgs.runtime)
            : undefined);

        const lowerTool = (toolName || existing?.tool_name || '').toLowerCase();
        const provider = safePayload.provider
          || mcpServer
          || (type === 'external_agent' && (parsedResult?.native_ref?.backend_kind === 'oar' || safePayload.oar) ? 'oar' : undefined)
          || (/^(computer_use|cua_|mimi_desktop_)/.test(lowerTool) ? 'cua' : undefined);

        const sources = extractObservedSources(safePayload, parsedResult, type === 'source_read' ? parsedArgs : null);

        let summary = typeof safePayload.summary === 'string' ? safePayload.summary : undefined;
        if (!summary && parsedResult && typeof parsedResult === 'object' && !Array.isArray(parsedResult)) {
          const candidateSummary = parsedResult.result_capsule?.summary
            || parsedResult.summary
            || parsedResult.prompt
            || parsedResult.login_prompt;
          if (typeof candidateSummary === 'string' && candidateSummary.trim()) {
            summary = candidateSummary;
          }
        }
        if (!summary && type === 'search' && parsedArgs && typeof parsedArgs === 'object' && typeof parsedArgs.query === 'string' && parsedArgs.query.trim()) {
          summary = parsedArgs.query.trim();
        }
        if (!summary && eventType === 'tool.started' && typeof safePayload.preview === 'string' && safePayload.preview.trim()) {
          summary = safePayload.preview.trim();
        }

        const errorText = typeof safePayload.error === 'string' && safePayload.error.trim()
          ? safePayload.error
          : (status === 'failed' && parsedResult && typeof parsedResult === 'object' && typeof parsedResult.error === 'string'
            ? parsedResult.error
            : (status === 'failed' && typeof safePayload.preview === 'string' && safePayload.preview.trim()
              ? safePayload.preview.trim()
              : undefined));

        const callIdForRecord = String(safePayload.call_id ?? safePayload.tool_call_id ?? safePayload.id ?? aid);
        const rawRecord = { ...(existing?.raw_record || {}) };
        if (toolName || existing?.tool_name) rawRecord.tool = toolName || existing?.tool_name;
        rawRecord.call_id = callIdForRecord;
        if (parsedArgs !== undefined) rawRecord.args = parsedArgs;
        if (rawResultInput !== undefined) rawRecord.result = parsedResult;
        if (safePayload.risk_metadata !== undefined) rawRecord.risk_metadata = safePayload.risk_metadata;

        const startedAt = safePayload.started_at ?? ((eventType === 'tool.started' || eventType === 'tool.call') ? eventTime : undefined);
        const finishedAt = safePayload.finished_at ?? (
          TERMINAL_ACTIVITY_STATUSES.has(status) && (existing?.started_at !== undefined || startedAt !== undefined)
            ? eventTime
            : undefined
        );
        const durationMs = validDurationMs(safePayload.duration_ms)
          ?? durationMsFromSeconds(safePayload.duration ?? safePayload.duration_seconds);

        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        changed = this._upsert(runState, {
          activity_id: aid,
          type,
          title: safePayload.title || existing?.title || defaultTitleForType(type, { toolName: toolName || existing?.tool_name, provider, agentId, skillName }),
          status,
          summary,
          provider,
          tool_name: toolName || existing?.tool_name || undefined,
          agent_id: typeof agentId === 'string' ? agentId : undefined,
          sources: sources.length ? sources : undefined,
          started_at: startedAt,
          finished_at: finishedAt,
          duration_ms: durationMs,
          error: errorText,
          raw_record: rawRecord,
        }) || changed;
        return changed;
      }

      case 'approval.request':
      case 'approval.pending':
      case 'approval:pending':
      case 'approval.required':
      case 'approval_required': {
        return this._consumeApprovalPayload(runState, safePayload, { defaultStatus: 'waiting_user', eventTime });
      }

      case 'approval.responded':
      case 'approval.resolved':
      case 'approval:updated': {
        return this._consumeApprovalPayload(runState, safePayload, { defaultStatus: 'completed', eventTime });
      }

      case 'auth.required':
      case 'capability:auth-required': {
        const providerId = String(safePayload.provider_id || safePayload.provider || safePayload.source || '').trim();
        const aid = safePayload.activity_id || `${runId}:auth:${providerId || 'default'}`;
        const status = normalizeObservedStatus(safePayload.status, 'waiting_user');
        const reason = typeof safePayload.reason === 'string' && safePayload.reason.trim()
          ? safePayload.reason.trim()
          : undefined;
        return this._upsert(runState, {
          activity_id: aid,
          type: 'auth_wait',
          title: safePayload.title || defaultTitleForType('auth_wait', { provider: providerId }),
          status,
          summary: safePayload.summary || reason,
          provider: providerId || undefined,
          started_at: safePayload.started_at,
          finished_at: safePayload.finished_at,
          raw_record: safePayload,
        }, { allowTerminalOverride: STRICT_TERMINAL_STATUSES.has(status) });
      }

      case 'browser.handoff':
      case 'browser:handoff': {
        const handoffId = String(safePayload.handoff_id || '').trim();
        const browserApp = String(safePayload.browser_app || 'mimi_browser').trim() || 'mimi_browser';
        const aid = safePayload.activity_id || (handoffId ? `handoff:${handoffId}` : `${runId}:browser_handoff`);
        if (handoffId) {
          this.handoffToRun.set(handoffId, {
            runKey: runState.key,
            runId,
            sessionId: runState.sessionId,
            activityId: aid,
          });
        }
        const status = normalizeObservedStatus(safePayload.status, 'waiting_user');
        const cleanOrigin = sanitizeUrlString(safePayload.target_url_origin || '', { originOnly: true });
        const reason = typeof safePayload.reason === 'string' && safePayload.reason.trim()
          ? safePayload.reason.trim()
          : '';
        const summaryParts = [reason, cleanOrigin].filter(Boolean);
        return this._upsert(runState, {
          activity_id: aid,
          type: 'browser_handoff',
          title: safePayload.title || defaultTitleForType('browser_handoff', { provider: browserApp }),
          status,
          summary: safePayload.summary || (summaryParts.length ? summaryParts.join(' · ') : undefined),
          provider: safePayload.provider_id || safePayload.provider || browserApp,
          started_at: safePayload.started_at,
          finished_at: safePayload.finished_at,
          raw_record: {
            ...safePayload,
            ...(cleanOrigin ? { target_url_origin: cleanOrigin } : {}),
          },
        }, { allowTerminalOverride: true });
      }

      case 'gui.takeover':
      case 'desktop.takeover':
      case 'takeover.requested': {
        const takeoverId = String(safePayload.takeover_id || safePayload.handoff_id || '').trim();
        const provider = String(safePayload.provider || (eventType.startsWith('gui.') || eventType.startsWith('desktop.') ? 'cua' : 'takeover')).trim();
        const aid = safePayload.activity_id || (takeoverId ? `takeover:${takeoverId}` : `${runId}:takeover`);
        if (takeoverId) {
          this.takeoverToRun.set(takeoverId, {
            runKey: runState.key,
            runId,
            sessionId: runState.sessionId,
            activityId: aid,
          });
        }
        const status = normalizeObservedStatus(safePayload.status, 'waiting_user');
        const summary = safePayload.summary || safePayload.reason || safePayload.window_title || undefined;
        return this._upsert(runState, {
          activity_id: aid,
          type: safePayload.browser_app ? 'browser_handoff' : 'tool',
          title: safePayload.title || (provider === 'cua' ? '桌面应用人工接管' : '等待人工接管'),
          status,
          summary: typeof summary === 'string' ? summary : undefined,
          provider,
          tool_name: safePayload.tool || (provider === 'cua' ? 'computer_use' : undefined),
          started_at: safePayload.started_at ?? eventTime,
          finished_at: safePayload.finished_at,
          raw_record: safePayload,
        }, { allowTerminalOverride: true });
      }

      case 'assistant.completed': {
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        changed = this._settleInFlightReasoning(runState, { finishedAt: eventTime }) || changed;
        return changed;
      }

      case 'turn.completed':
      case 'run.completed': {
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        let finalStatus = 'completed';
        if (safePayload.cancelled || safePayload.interrupted) {
          finalStatus = 'cancelled';
        } else if (safePayload.unfinished || safePayload.partial || safePayload.completed === false || safePayload.failed || safePayload.error) {
          finalStatus = 'failed';
        }
        return this.settleRun(runId, finalStatus, {
          sessionId: effectiveSessionId,
          originSessionId: callerOriginSid,
          error: safePayload.error || safePayload.reason || safePayload.turn_exit_reason,
          finishedAt: safePayload.finished_at ?? eventTime,
        }) || changed;
      }

      case 'turn.failed':
      case 'run.failed':
      case 'error': {
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        const err = safePayload.reason || safePayload.error || safePayload.message || safePayload.turn_exit_reason || 'Run failed';
        return this.settleRun(runId, 'failed', {
          sessionId: effectiveSessionId,
          originSessionId: callerOriginSid,
          error: String(err),
          finishedAt: safePayload.finished_at ?? eventTime,
        }) || changed;
      }

      case 'turn.cancelled':
      case 'run.cancelled':
      case 'run.interrupted': {
        changed = this._consumeOptionalMetadata(runState, safePayload, { eventTime }) || changed;
        const targetStatus = eventType === 'run.interrupted' && !safePayload.cancelled && safePayload.error
          ? 'cancelled'
          : 'cancelled';
        return this.settleRun(runId, targetStatus, {
          sessionId: effectiveSessionId,
          originSessionId: callerOriginSid,
          error: safePayload.reason || safePayload.error,
          finishedAt: safePayload.finished_at ?? eventTime,
        }) || changed;
      }

      case 'done': {
        // Native `done` without a prior proven terminal status means outcome is unknown/interrupted.
        if (!runState.terminal) {
          return this.settleRun(runId, safePayload.cancelled ? 'cancelled' : 'unknown', {
            sessionId: effectiveSessionId,
            originSessionId: callerOriginSid,
            finishedAt: safePayload.finished_at ?? eventTime,
          });
        }
        return false;
      }

      default: {
        return this._consumeOptionalMetadata(runState, safePayload, { eventTime });
      }
    }
  }

  settleRun(runId, terminalStatus, { sessionId, originSessionId, error, finishedAt } = {}) {
    if (!runId) return false;
    const status = normalizeObservedStatus(terminalStatus, 'unknown');
    const runState = this._ensureRun(runId, sessionId, originSessionId);
    if (STRICT_TERMINAL_STATUSES.has(status)) {
      runState.terminal = status;
    } else if (!runState.terminal) {
      runState.terminal = 'unknown';
    }

    let changed = false;
    let settledAnyFailure = false;

    for (const [aid, item] of runState.items.entries()) {
      const nextSteps = Array.isArray(item.steps) && item.steps.some(s => s.status === 'running' || s.status === 'pending')
        ? item.steps.map(s => (s.status === 'running' || s.status === 'pending' ? { ...s, status } : s))
        : undefined;
      const isGenericPlaceholder = item.type === 'generic' && (item.title === '正在运行' || item.title === '正在停止' || item.title === '排队等待中');

      if (item.status === 'running') {
        // Never coerce prior failure/cancellation, and settle running -> exact terminalStatus.
        changed = this._upsert(runState, {
          activity_id: aid,
          status,
          ...(isGenericPlaceholder ? { title: terminalGenericTitle(status) } : {}),
          ...(nextSteps ? { steps: nextSteps } : {}),
          ...(finishedAt !== undefined && item.started_at !== undefined ? { finished_at: finishedAt } : (finishedAt !== undefined && safeHasExplicitFinish(finishedAt, item) ? { finished_at: finishedAt } : {})),
          ...(status === 'failed' && error && !item.error ? { error } : {}),
        }, { allowTerminalOverride: true }) || changed;
        if (status === 'failed') settledAnyFailure = true;
      } else if (item.status === 'waiting_user' && ['completed', 'cancelled', 'failed'].includes(status)) {
        // Explicit run completion/cancellation/failure settles waiting_user;
        // `unknown` stream end preserves `waiting_user` for auth.required, approval.request & browser.handoff!
        changed = this._upsert(runState, {
          activity_id: aid,
          status,
          ...(nextSteps ? { steps: nextSteps } : {}),
          ...(finishedAt !== undefined && item.started_at !== undefined ? { finished_at: finishedAt } : {}),
          ...(status === 'failed' && error && !item.error ? { error } : {}),
        }, { allowTerminalOverride: true }) || changed;
        if (status === 'failed') settledAnyFailure = true;
      } else if (item.status === 'failed') {
        settledAnyFailure = true;
      }
    }

    if (status === 'failed' && !settledAnyFailure && error) {
      changed = this._upsert(runState, {
        activity_id: `${runState.runId}:generic`,
        type: 'generic',
        title: '执行失败',
        status: 'failed',
        error: String(error),
        ...(finishedAt !== undefined ? { finished_at: finishedAt } : {}),
      }, { allowTerminalOverride: true }) || changed;
    }

    return changed;
  }

  settleRunningAsUnknown(runId, { sessionId } = {}) {
    if (runId) return this.settleRun(runId, 'unknown', { sessionId });
    return this.settleAllRunning('unknown', { sessionId });
  }

  settleAllRunning(status = 'unknown', { error, sessionId } = {}) {
    const normalized = STRICT_TERMINAL_STATUSES.has(status) ? status : 'unknown';
    const sid = sessionId ? String(sessionId) : '';
    let changed = false;
    for (const runState of this.runs.values()) {
      if (sid && runState.sessionId && runState.sessionId !== sid) continue;
      changed = this._settleRunState(runState, normalized, { error }) || changed;
    }
    return changed;
  }

  _settleRunState(runState, status, { error, finishedAt } = {}) {
    return this.settleRun(runState.runId, status, {
      sessionId: runState.sessionId,
      originSessionId: runState.originSessionId,
      error,
      finishedAt,
    });
  }

  /**
   * Reconcile activity state against persisted session history and optional Run readback.
   * Never leaves residual `running` spinners and NEVER coerces `unknown` or `cancelled` to `completed`.
   */
  restore(history = {}, run = null, { sessionId, sessionStatus, error } = {}) {
    const sid = String(sessionId || history?.session_id || this.sessionId || '');
    if (sid) this.setSessionId(sid);

    const targetRunId = run?.run_id || run?.id || null;
    const resolveTerminal = (rawRun, fallbackStatus) => {
      const candidate = String(rawRun?.status || fallbackStatus || '').trim().toLowerCase();
      if (rawRun?.cancelled || rawRun?.interrupted || candidate === 'cancelled' || candidate === 'interrupted') {
        return 'cancelled';
      }
      if (rawRun?.unfinished || rawRun?.partial || rawRun?.failed || rawRun?.error || candidate === 'failed') {
        return 'failed';
      }
      if (candidate === 'completed') return 'completed';
      // Cold history restore or disconnected recovery without completion proof MUST settle to `unknown`.
      return 'unknown';
    };

    if (targetRunId) {
      const targetRunState = this._ensureRun(targetRunId, sid);
      // If run readback reports waiting_for_approval with an active approval payload, project it cleanly!
      if (run?.status === 'waiting_for_approval' && run?.approval && typeof run.approval === 'object') {
        this._consumeApprovalPayload(targetRunState, sanitizeEventObject(run.approval), { defaultStatus: 'waiting_user' });
      }
      const targetTerminal = resolveTerminal(run, sessionStatus);
      this.settleRun(targetRunId, targetTerminal, {
        sessionId: sid,
        error: run?.error || error,
        finishedAt: run?.finished_at,
      });
    }

    // Settle any other runs for THIS session that still have in-flight `running` items (no live stream survives restore).
    for (const runState of this.runs.values()) {
      if (sid && runState.sessionId && runState.sessionId !== sid) continue;
      if (targetRunId && runState.runId === String(targetRunId)) continue;
      const hasRunning = [...runState.items.values()].some(i => i.status === 'running');
      if (hasRunning) {
        const fallback = STRICT_TERMINAL_STATUSES.has(runState.terminal) ? runState.terminal : 'unknown';
        this._settleRunState(runState, fallback);
      }
    }

    const rows = Array.isArray(history?.data) ? history.data : [];

    // Hydrate authoritative persisted `collab_runs` map (top-level or row-embedded) per contract §4.1.
    const hydrateCollabRunMap = (collabRuns, fallbackSid = sid) => {
      if (!collabRuns || typeof collabRuns !== 'object' || Array.isArray(collabRuns)) return;
      for (const [keyRunId, rawPlan] of Object.entries(collabRuns)) {
        if (!rawPlan || typeof rawPlan !== 'object' || Array.isArray(rawPlan)) continue;
        const planRunId = String(rawPlan.run_id || keyRunId || '').trim();
        if (!planRunId) continue;
        const planSid = String(rawPlan.session_id || fallbackSid || '').trim();
        const planOriginSid = String(rawPlan.origin_session_id || planSid || '').trim();
        if (sid && planSid && planSid !== sid && planOriginSid !== sid) continue;
        const planRunState = this._ensureRun(planRunId, planSid || sid, planOriginSid);
        this._consumeCollabPlan(planRunState, sanitizeEventObject(rawPlan), {
          eventTime: validTimestamp(rawPlan.updated_at),
        });
      }
    };
    hydrateCollabRunMap(history?.collab_runs, sid);

    for (let idx = 0; idx < rows.length; idx++) {
      const row = rows[idx];
      if (!row || row.role !== 'assistant') continue;
      const rowSid = String(row.session_id || sid || '');
      if (sid && rowSid && rowSid !== sid) continue;

      const rowMeta = row.display_metadata && typeof row.display_metadata === 'object' ? row.display_metadata : {};
      hydrateCollabRunMap(row.collab_runs ?? rowMeta.mimi_collab_runs_v1, rowSid);

      const calls = Array.isArray(row.tool_calls) ? row.tool_calls : [];
      const persistedVisReasoning = extractVisibleReasoningSummary({
        reasoning_summary: row.reasoning_summary ?? rowMeta.mimi_reasoning_summary_v1 ?? rowMeta.reasoning_summary,
        started_at: row.started_at,
        finished_at: row.finished_at,
        duration_ms: row.duration_ms,
      });
      if (!calls.length && !persistedVisReasoning?.summary) continue;

      const link = row.native_message_identity;
      const rowRunId = String(
        row.run_id
        || link?.run_id
        || `history:${rowSid}:${row.id ?? idx}`,
      );
      const runState = this._ensureRun(rowRunId, rowSid, link?.origin_session_id || rowSid);

      const following = rows.slice(idx + 1);
      const nextTurnIdx = following.findIndex(r => r && (r.role === 'assistant' || r.role === 'user'));
      const toolRows = nextTurnIdx < 0 ? following : following.slice(0, nextTurnIdx);

      const rowTerminal = (targetRunId && rowRunId === String(targetRunId))
        ? resolveTerminal(run, sessionStatus)
        : STRICT_TERMINAL_STATUSES.has(link?.run_status)
          ? link.run_status
          : STRICT_TERMINAL_STATUSES.has(row.status)
            ? row.status
            : (STRICT_TERMINAL_STATUSES.has(runState.terminal) ? runState.terminal : 'unknown');

      if (STRICT_TERMINAL_STATUSES.has(rowTerminal)) {
        runState.terminal = rowTerminal;
      }

      if (persistedVisReasoning?.summary) {
        const reasonAid = String(persistedVisReasoning.id || `${rowRunId}:reasoning`);
        const reasonStatus = STRICT_TERMINAL_STATUSES.has(rowTerminal) ? rowTerminal : 'completed';
        this._upsert(runState, {
          activity_id: reasonAid,
          type: 'reasoning',
          title: persistedVisReasoning.title || '思考摘要',
          status: reasonStatus,
          summary: persistedVisReasoning.summary,
          summary_blocks: persistedVisReasoning.summary_blocks,
          started_at: persistedVisReasoning.started_at,
          finished_at: persistedVisReasoning.finished_at,
          duration_ms: persistedVisReasoning.duration_ms,
        }, { allowTerminalOverride: true });
      }

      calls.forEach((call, callIdx) => {
        const callId = String(call?.id ?? `${rowRunId}:tool:${callIdx}`);
        const aid = callId.startsWith('tool:') ? callId : `tool:${callId}`;
        let existing = runState.items.get(aid);
        const toolName = String(call?.function?.name || call?.name || existing?.tool_name || '').trim();
        if (toolName === '_thinking') return;

        // Reconcile any unkeyed live `tool.started` / `tool.completed` item for the same `(run_id, toolName)`
        // so `tool.started` -> `restore()` NEVER leaves duplicate cards!
        if (!existing && toolName && runState.unkeyedTools?.has(toolName)) {
          const queue = runState.unkeyedTools.get(toolName);
          if (Array.isArray(queue) && queue.length > 0) {
            const matchedUnkeyed = queue.shift();
            if (!queue.length) runState.unkeyedTools.delete(toolName);
            const unkeyedItem = runState.items.get(matchedUnkeyed.aid);
            if (unkeyedItem) {
              runState.items.delete(matchedUnkeyed.aid);
              existing = unkeyedItem;
            }
          }
        }

        const rawArgs = call?.function?.arguments ?? call?.arguments;
        const parsedArgs = sanitizeEventObject(parseMaybeJson(rawArgs) ?? rawArgs);

        const resultRow = toolRows.find(
          r => r && r.role === 'tool' && String(r.session_id || rowSid) === rowSid && call?.id != null && r.tool_call_id === call.id,
        );
        const rawResultContent = resultRow?.content;
        const parsedResult = sanitizeEventObject(parseMaybeJson(rawResultContent) ?? rawResultContent);

        let itemStatus;
        let errorText;
        if (resultRow) {
          if (typeof rawResultContent === 'string' && rawResultContent.startsWith('ERROR:')) {
            itemStatus = 'failed';
            errorText = rawResultContent.slice(6).trim() || 'failed';
          } else if (parsedResult && typeof parsedResult === 'object' && !Array.isArray(parsedResult)) {
            if (
              parsedResult.status === 'needs_authorization'
              || parsedResult.auth_required === true
              || parsedResult.auth_state === 'auth.required'
              || parsedResult.takeover_required === true
            ) {
              itemStatus = 'waiting_user';
            } else if (typeof parsedResult.status === 'string' && parsedResult.status.trim()) {
              const norm = normalizeObservedStatus(parsedResult.status, 'completed');
              // A persisted cold history row can NEVER remain `running`!
              itemStatus = norm === 'running'
                ? (STRICT_TERMINAL_STATUSES.has(rowTerminal) ? rowTerminal : 'unknown')
                : norm;
              if (itemStatus === 'failed' && typeof parsedResult.error === 'string') {
                errorText = parsedResult.error;
              }
            } else if (parsedResult.error && !parsedResult.ok) {
              itemStatus = 'failed';
              errorText = typeof parsedResult.error === 'string' ? parsedResult.error : undefined;
            } else {
              itemStatus = 'completed';
            }
          } else {
            itemStatus = 'completed';
          }
        } else if (existing && STRICT_TERMINAL_STATUSES.has(existing.status)) {
          itemStatus = existing.status;
          errorText = existing.error;
        } else if (rowTerminal === 'cancelled') {
          itemStatus = 'cancelled';
        } else if (rowTerminal === 'failed') {
          itemStatus = 'failed';
        } else {
          // Missing tool result row without prior live completion proof stays `unknown` (never `completed`!).
          itemStatus = 'unknown';
        }

        const type = classifyActivityType({
          tool: toolName,
          ...(parsedResult && typeof parsedResult === 'object' ? { backend_kind: parsedResult.native_ref?.backend_kind } : {}),
        });
        const mcpServer = type === 'mcp' ? parseMcpToolIdentity(toolName, {}) : null;
        const agentId = (parsedResult && typeof parsedResult === 'object'
          ? (parsedResult.native_ref?.runtime || parsedResult.agent_id)
          : undefined)
          || (parsedArgs && typeof parsedArgs === 'object'
            ? (parsedArgs.oar_runtime || parsedArgs.agent_id)
            : undefined);
        const provider = existing?.provider
          || mcpServer
          || (type === 'external_agent' && parsedResult?.native_ref?.backend_kind === 'oar' ? 'oar' : undefined);
        const priorSources = existing?.sources || [];
        const newSources = extractObservedSources(parsedResult, type === 'source_read' ? parsedArgs : null);
        const mergedSources = priorSources.length || newSources.length
          ? extractObservedSources({ sources: [...priorSources, ...newSources] })
          : [];

        let summary = existing?.summary;
        if (parsedResult && typeof parsedResult === 'object' && !Array.isArray(parsedResult)) {
          const s = parsedResult.result_capsule?.summary || parsedResult.summary || parsedResult.prompt;
          if (typeof s === 'string' && s.trim()) summary = s;
        }
        if (!summary && type === 'search' && parsedArgs && typeof parsedArgs === 'object' && typeof parsedArgs.query === 'string' && parsedArgs.query.trim()) {
          summary = parsedArgs.query.trim();
        }

        const restoredDurationMs = existing?.duration_ms
          ?? validDurationMs(resultRow?.duration_ms ?? parsedResult?.duration_ms)
          ?? durationMsFromSeconds(resultRow?.duration ?? parsedResult?.duration_seconds);

        this._upsert(runState, {
          activity_id: aid,
          type,
          title: existing?.title || defaultTitleForType(type, { toolName, provider, agentId }),
          status: itemStatus,
          summary,
          provider,
          tool_name: toolName || undefined,
          agent_id: typeof agentId === 'string' ? agentId : undefined,
          sources: mergedSources.length ? mergedSources : undefined,
          started_at: existing?.started_at ?? call?.started_at,
          finished_at: existing?.finished_at ?? resultRow?.finished_at,
          duration_ms: restoredDurationMs,
          error: errorText,
          raw_record: {
            call: sanitizeEventObject(call),
            ...(resultRow ? { result: sanitizeEventObject(resultRow) } : {}),
          },
        }, { allowTerminalOverride: true });
      });
    }
  }

  getRunActivities(runId, sessionId = '') {
    if (!runId) return [];
    const rid = String(runId);
    const sid = String(sessionId || '');
    const runState = this._findRunState(rid, sid);
    if (!runState) return [];
    if (sid && runState.sessionId && runState.sessionId !== sid) return [];
    return [...runState.items.values()].map(clonePublicItem);
  }

  _cloneCollabPlan(plan) {
    if (!plan) return null;
    const tasks = plan.taskOrder
      .map(id => plan.tasks.get(id))
      .filter(Boolean)
      .map(t => ({
        ...t,
        logs: Array.isArray(t.logs) ? [...t.logs] : [],
        ...(t.avatar_spec ? { avatar_spec: { ...t.avatar_spec } } : { avatar_spec: null }),
      }));
    return {
      run_id: plan.run_id,
      session_id: plan.session_id,
      origin_session_id: plan.origin_session_id,
      title: plan.title,
      summary: plan.summary,
      status: plan.status,
      tasks,
      completedCount: plan.completedCount,
      totalCount: plan.totalCount,
      updatedAt: plan.updatedAt,
    };
  }

  getCollabPlan(runId, sessionId = '') {
    if (!runId) return null;
    const rid = String(runId);
    const sid = String(sessionId || '');
    const runState = this._findRunState(rid, sid);
    if (!runState || !runState.collabPlan) return null;
    if (sid && runState.sessionId && runState.sessionId !== sid) return null;
    return this._cloneCollabPlan(runState.collabPlan);
  }

  getSessionCollabPlans(sessionId = this.sessionId) {
    const out = [];
    const sid = sessionId ? String(sessionId) : '';
    for (const runState of this.runs.values()) {
      if (sid && runState.sessionId && runState.sessionId !== sid) continue;
      if (!runState.collabPlan) continue;
      out.push(this._cloneCollabPlan(runState.collabPlan));
    }
    return out;
  }

  getSessionActivities(sessionId = this.sessionId) {
    const out = [];
    const sid = sessionId ? String(sessionId) : '';
    for (const runState of this.runs.values()) {
      if (sid && runState.sessionId && runState.sessionId !== sid) continue;
      for (const item of runState.items.values()) {
        if (sid && item.session_id && item.session_id !== sid) continue;
        out.push(clonePublicItem(item));
      }
    }
    return out;
  }

  clear() {
    this.runs.clear();
    this.handoffToRun.clear();
    this.takeoverToRun.clear();
    this.targetBySession.clear();
  }
}

function safeHasExplicitFinish(finishedAt, item) {
  // Keep explicit `finished_at` on items when explicitly supplied on terminal event (e.g. UI03 r-rich test).
  return finishedAt !== undefined && item?.type !== 'generic';
}

export function createActivityProjector(options = {}) {
  return new ActivityProjector(options);
}
