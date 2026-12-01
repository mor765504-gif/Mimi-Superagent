// VNext16 W10 · Native Tool Templates Leaf Renderer & Plain-Text Fallback (SEAM-V16 S3/S4)
// Dependency-free vanilla ES module. Zero network/model calls during render.
// Preserves raw units, ISO timestamps, Decimal strings, and explicit UNKNOWN / unavailable fields.

import {
  TEMPLATE_IDS,
  TEMPLATE_METADATA,
  supportedTemplates,
  supportedTools,
  resolveTemplateId,
  rawOrUnknown,
  rawOptionalString,
  normalizeEnvelope,
  mapScheduleResult,
  mapTasksResult,
  mapInboxResult,
  mapFinanceResult,
  mapMetricsCostResult,
  mapGithubResult,
  mapMapRouteResult,
  mapToolResultToTemplate,
} from './mappers.js';
import { renderMapRouteBlock, projectMapRoutePlainText } from './map-route.js';

export {
  TEMPLATE_IDS,
  TEMPLATE_METADATA,
  supportedTemplates,
  supportedTools,
  resolveTemplateId,
  normalizeEnvelope,
  mapScheduleResult,
  mapTasksResult,
  mapInboxResult,
  mapFinanceResult,
  mapMetricsCostResult,
  mapGithubResult,
  mapMapRouteResult,
  mapToolResultToTemplate,
};

export const escapeHTML = value =>
  String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));

const e = escapeHTML;

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

/**
 * Strictly allows http: and https: URLs only.
 * Rejects javascript:, data:, vbscript:, file:, //, raw host paths, and control chars.
 */
export function sanitizeTemplateUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed) || trimmed.startsWith('//')) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    if (!parsed.hostname) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

function resolveLang(ctx) {
  const explicit = ctx?.locale || ctx?.lang;
  if (typeof explicit === 'string' && explicit.trim()) {
    return explicit.trim().toLowerCase().startsWith('en') ? 'en' : 'zh';
  }
  const doc = ctx?.doc || ctx?.root?.ownerDocument || globalThis.document;
  const docLang = doc?.documentElement?.lang;
  if (typeof docLang === 'string' && docLang.trim()) {
    return docLang.trim().toLowerCase().startsWith('en') ? 'en' : 'zh';
  }
  return 'zh';
}

const tr = (ctx, zh, en) => (resolveLang(ctx) === 'en' ? en : zh);

function getIdentity(ctx) {
  const id = isPlainObject(ctx?.identity) ? ctx.identity : {};
  const src = isPlainObject(ctx) ? ctx : {};
  const cg = id.content_generation ?? src.content_generation;
  const sr = id.state_revision ?? src.state_revision;
  return {
    mid: rawOptionalString(src.mid ?? id.id) || '',
    session_id: rawOptionalString(id.session_id ?? src.session_id) || '',
    message_id: rawOptionalString(id.message_id ?? src.message_id) || '',
    presentation_key: rawOptionalString(id.presentation_key ?? src.presentation_key) || '',
    stream_message_id: rawOptionalString(id.stream_message_id ?? src.stream_message_id) || '',
    run_id: rawOptionalString(id.run_id ?? src.run_id) || '',
    block_id: rawOptionalString(id.block_id ?? src.block_id) || '',
    content_generation: Number.isFinite(Number(cg)) ? Number(cg) : 0,
    state_revision: Number.isFinite(Number(sr)) ? Number(sr) : 0,
    native_identity: id.native_identity ?? src.native_identity,
    status: id.status ?? src.status,
  };
}

/**
 * Resolve a host-bound scoped reference (`src:...`, `img:...`, `evd:...`) via `ctx.resolveRef`.
 * Enforces session/owner/profile scope match; cross-scope or unknown refs NEVER verify.
 */
export function resolveTemplateRef(refId, ctx = {}) {
  if (typeof refId !== 'string' || !refId.trim()) {
    return { ref: null, verified: false, reason: 'missing_ref', record: null };
  }
  const ref = refId.trim();
  const identity = getIdentity(ctx);
  let resolved = null;
  try {
    if (typeof ctx?.resolveRef === 'function') {
      resolved = ctx.resolveRef(ref, {
        session_id: identity.session_id,
        message_id: identity.message_id,
        presentation_key: identity.presentation_key,
        run_id: identity.run_id,
      });
    } else if (ctx?.refs instanceof Map) {
      resolved = ctx.refs.get(ref) ?? null;
    } else if (isPlainObject(ctx?.refs) && Object.prototype.hasOwnProperty.call(ctx.refs, ref)) {
      resolved = ctx.refs[ref];
    }
  } catch {
    return { ref, verified: false, reason: 'resolver_error', record: null };
  }

  if (!isPlainObject(resolved)) {
    return { ref, verified: false, reason: 'unresolvable', record: null };
  }
  if (resolved.unverified === true || resolved.status === 'unverified' || resolved.error) {
    return { ref, verified: false, reason: 'unverified', record: resolved };
  }
  if (identity.session_id && resolved.session_id && String(resolved.session_id) !== identity.session_id) {
    return { ref, verified: false, reason: 'scope_mismatch', record: null };
  }
  return { ref, verified: true, reason: 'resolved', record: resolved };
}

function normalizeStatusTone(status) {
  const s = String(status || '').trim().toLowerCase();
  if (!s || s === 'unknown' || s === 'unverified' || s === 'unsupported') return 'unknown';
  if (['ok', 'completed', 'complete', 'success', 'passed', 'pass', 'merged', 'active', 'confirmed'].includes(s)) return 'ok';
  if (['running', 'pending', 'processing', 'in_progress', 'queued', 'waiting_user', 'partial', 'not_applied', 'warn'].includes(s)) return 'warn';
  if (['failed', 'failure', 'fail', 'error', 'denied', 'denial', 'conflict', 'unavailable', 'cancelled', 'timed_out', 'bad'].includes(s)) return 'bad';
  return 'plain';
}

function normalizeActionList(props) {
  const list = [];
  if (Array.isArray(props?.actions)) {
    for (const item of props.actions) {
      if (!isPlainObject(item)) continue;
      if (typeof item.turn === 'string' && item.turn.trim()) {
        list.push({
          id: String(item.id || `act_${list.length}`),
          kind: 'turn',
          label: String(item.label || item.turn),
          turn: item.turn,
          copy: null,
          confirm_required: Boolean(item.confirm_required),
          primary: Boolean(item.primary),
        });
      } else if (typeof item.copy === 'string') {
        list.push({
          id: String(item.id || `copy_${list.length}`),
          kind: 'copy',
          label: String(item.label || '复制'),
          turn: null,
          copy: item.copy,
          confirm_required: false,
          primary: Boolean(item.primary),
        });
      }
    }
  }

  if (props?.action) {
    if (typeof props.action === 'string' && props.action.trim()) {
      const raw = props.action.trim();
      let parsed = null;
      if (raw.startsWith('{') || raw.startsWith('[')) {
        try {
          parsed = JSON.parse(raw);
        } catch {
          parsed = null;
        }
      }
      if (Array.isArray(parsed)) {
        return [...list, ...normalizeActionList({ actions: parsed })];
      }
      if (isPlainObject(parsed)) {
        return [...list, ...normalizeActionList({ actions: [parsed] })];
      }
      list.push({
        id: 'card_action',
        kind: 'turn',
        label: raw.length <= 24 ? raw : '继续处理',
        turn: raw,
        copy: null,
        confirm_required: Boolean(props.confirm_required),
        primary: list.length === 0,
      });
    } else if (isPlainObject(props.action)) {
      return [...list, ...normalizeActionList({ actions: [props.action] })];
    }
  }

  return list;
}

/**
 * Coerce incoming `props` (either from `mapToolResultToTemplate` or from `<ToolCard>` attributes)
 * into a canonical template model without losing raw data or crashing on malformed input.
 */
function prepareTemplateModel(props = {}) {
  if (!isPlainObject(props)) {
    return {
      supported: false,
      canonicalTemplate: null,
      declaredTemplate: 'UNKNOWN',
      title: 'UNKNOWN',
      status: 'unknown',
      ref: null,
      data: null,
      rawText: String(props ?? ''),
      actions: [],
    };
  }

  const declaredTemplate = typeof props.template === 'string' && props.template.trim()
    ? props.template.trim()
    : (typeof props.tool === 'string' && props.tool.trim() ? props.tool.trim() : 'UNKNOWN');
  const canonicalTemplate = resolveTemplateId(declaredTemplate);

  let parsedData = props.data;
  let rawDataText = typeof props.raw_data === 'string' ? props.raw_data : '';
  if (typeof parsedData === 'string') {
    rawDataText = rawDataText || parsedData;
    try {
      parsedData = JSON.parse(parsedData);
    } catch {
      parsedData = null;
    }
  }

  if (!canonicalTemplate) {
    return {
      supported: false,
      canonicalTemplate: null,
      declaredTemplate,
      title: rawOptionalString(props.title) || declaredTemplate,
      status: rawOptionalString(props.status) || 'unavailable',
      ref: rawOptionalString(props.ref),
      data: isPlainObject(parsedData) ? parsedData : null,
      rawText: rawOptionalString(props.body) || rawDataText || null,
      actions: normalizeActionList(props),
    };
  }

  // Already normalized by `mapToolResultToTemplate`
  if (isPlainObject(parsedData) && parsedData.__normalized === canonicalTemplate) {
    return {
      supported: true,
      canonicalTemplate,
      declaredTemplate,
      title: rawOptionalString(props.title) || TEMPLATE_METADATA[canonicalTemplate].label_zh,
      status: rawOptionalString(props.status) || 'ok',
      ref: rawOptionalString(props.ref),
      data: parsedData,
      rawText: rawOptionalString(props.body) || null,
      actions: normalizeActionList(props),
    };
  }

  // Coerce raw tool result passed via `<ToolCard template="..." data='...' />`
  const mapped = isPlainObject(parsedData) || Array.isArray(parsedData)
    ? mapToolResultToTemplate(canonicalTemplate, parsedData)
    : null;

  if (mapped) {
    const mergedActions = normalizeActionList(props);
    return {
      supported: true,
      canonicalTemplate,
      declaredTemplate,
      title: rawOptionalString(props.title) || mapped.title,
      status: rawOptionalString(props.status) || mapped.status,
      ref: rawOptionalString(props.ref) || rawOptionalString(mapped.ref),
      data: mapped.data,
      rawText: rawOptionalString(props.body) || null,
      actions: mergedActions.length > 0 ? mergedActions : normalizeActionList(mapped),
    };
  }

  return {
    supported: true,
    canonicalTemplate,
    declaredTemplate,
    title: rawOptionalString(props.title) || TEMPLATE_METADATA[canonicalTemplate].label_zh,
    status: rawOptionalString(props.status) || 'unknown',
    ref: rawOptionalString(props.ref),
    data: {
      __normalized: canonicalTemplate,
      coverage_gaps: rawDataText ? ['unstructured_tool_data'] : ['empty_tool_data'],
    },
    rawText: rawOptionalString(props.body) || rawDataText || null,
    actions: normalizeActionList(props),
  };
}

/* ==========================================================================
 * Shared Sub-Renderers (Header, Stats, Gaps, Provenance, Actions)
 * ========================================================================== */

const GLYPHS = Object.freeze({
  schedule_itinerary: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="3" width="12" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5 1.8v2.4M11 1.8v2.4M2 6.5h12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
  task_board: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><rect x="2.2" y="2.2" width="11.6" height="11.6" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5.2 8.2l2 2 3.8-4.2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  inbox_digest: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><rect x="1.8" y="3" width="12.4" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M2.4 4.2L8 8.4l5.6-4.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  finance_metrics: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 13.5h11M4.5 11V7.5M8 11V4.5M11.5 11V6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
  compute_table: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="2.5" width="12" height="11" rx="1.8" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M2 6.2h12M6.2 6.2v7.3" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>',
  github_check_summary: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><circle cx="5" cy="4.5" r="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="5" cy="11.5" r="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="11" cy="8" r="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5 6.1v3.8M6.6 4.8c2 0 2.4 3.2 2.8 3.2" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>',
  unsupported: '<svg class="gu-tpl-ico" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8 5v3.5M8 11h.01" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
});

function renderStatStrip(stats) {
  if (!Array.isArray(stats) || stats.length === 0) return '';
  return `<div class="gu-tpl-stats" data-tpl-stats>${stats.map(s => {
    const tone = normalizeStatusTone(s.tone || (s.value === 'UNKNOWN' ? 'unknown' : 'plain'));
    const valWithUnit = s.unit ? `${s.value} ${s.unit}` : s.value;
    return (
      `<div class="gu-tpl-stat" data-tone="${e(tone)}">` +
      `<span class="gu-tpl-stat-label">${e(s.label)}</span>` +
      `<strong class="gu-tpl-stat-value">${e(valWithUnit)}</strong>` +
      (s.sub ? `<small class="gu-tpl-stat-sub">${e(s.sub)}</small>` : '') +
      `</div>`
    );
  }).join('')}</div>`;
}

function renderGapsAndError(error, gaps, ctx) {
  const parts = [];
  if (error) {
    parts.push(
      `<div class="gu-tpl-alert" data-tone="bad" role="status" data-tpl-error>` +
      `<strong>${e(tr(ctx, '异常/拒绝原因', 'Error / Refusal'))}:</strong> <span>${e(error)}</span>` +
      `</div>`
    );
  }
  if (Array.isArray(gaps) && gaps.length > 0) {
    parts.push(
      `<div class="gu-tpl-gaps" role="status" data-tpl-gaps>` +
      `<span class="gu-tpl-gaps-label">${e(tr(ctx, '覆盖缺口 / 未核验项', 'Coverage gaps'))}:</span>` +
      gaps.map(g => `<code class="gu-tpl-gap-chip">${e(g)}</code>`).join('') +
      `</div>`
    );
  }
  return parts.join('');
}

function renderRefBadge(refStr, ctx) {
  if (!refStr) return '';
  const identity = getIdentity(ctx);
  const check = resolveTemplateRef(refStr, ctx);
  if (!check.verified) {
    return (
      `<span class="gu-tpl-ref gu-tpl-ref-unverified" data-ref="${e(refStr)}" data-ref-status="unverified">` +
      `${e(refStr)} (UNVERIFIED · ${e(tr(ctx, '未核验', 'unverified'))})` +
      `</span>`
    );
  }
  const safeUrl = sanitizeTemplateUrl(check.record?.source_url || check.record?.url || '');
  return (
    `<button type="button" class="gu-tpl-ref" data-mimi-sources-open="true"` +
    ` data-ref="${e(refStr)}" data-ref-status="verified"` +
    ` data-session-id="${e(identity.session_id)}" data-message-id="${e(identity.message_id)}"` +
    (safeUrl ? ` data-source-url="${e(safeUrl)}"` : '') +
    `>${e(check.record?.title || refStr)}</button>`
  );
}

function isActionDisabled(ctx, props) {
  if (ctx?.live === true || props?.open === true || ctx?.done === false || ctx?.actionsEnabled === false) {
    return true;
  }
  const identity = getIdentity(ctx);
  if (identity.native_identity !== undefined && identity.native_identity !== 'verified') {
    return true;
  }
  if (identity.status && !['complete', 'completed'].includes(String(identity.status))) {
    return true;
  }
  return false;
}

function renderActionsBar(actions, model, props, ctx) {
  if (!Array.isArray(actions) || actions.length === 0) return '';
  const identity = getIdentity(ctx);
  const disabled = isActionDisabled(ctx, props);
  const baseKey = ctx?.key || 'tpl';
  const renderPrefix = ctx?.renderKey || `${identity.mid || 'tpl'}:${baseKey}`;
  const hasNativeActsMap = isPlainObject(ctx?.acts);

  const buttons = actions.map((act, idx) => {
    const actKey = `${baseKey}.act.${idx}`;
    const reqKey = JSON.stringify([
      identity.session_id || '',
      identity.message_id || identity.presentation_key || '',
      identity.block_id || baseKey,
      identity.state_revision || 0,
      actKey,
      act.kind,
    ]);
    if (hasNativeActsMap) {
      ctx.acts[actKey] = act.kind === 'copy'
        ? { turn: null, copy: act.copy }
        : { turn: act.turn, copy: null };
    }
    const nativeAttrs = hasNativeActsMap
      ? ` data-act="gu-btn" data-mid="${e(identity.mid)}" data-block-id="${e(identity.block_id)}" data-content-generation="${identity.content_generation}" data-state-revision="${identity.state_revision}" data-presentation-key="${e(identity.presentation_key)}" data-stream-message-id="${e(identity.stream_message_id)}"`
      : '';

    return (
      `<button type="button" class="gu-btn gu-tpl-btn${act.primary ? ' primary' : ''}"` +
      ` data-render-key="${e(`${renderPrefix}:act:${idx}`)}"` +
      ` data-k="${e(actKey)}"` +
      ` data-tpl-act="${e(act.kind)}"` +
      ` data-action-id="${e(act.id)}"` +
      ` data-request-key="${e(reqKey)}"` +
      (act.turn !== null ? ` data-turn="${e(act.turn)}"` : '') +
      (act.copy !== null ? ` data-copy="${e(act.copy)}"` : '') +
      ` data-confirm-required="${act.confirm_required ? 'true' : 'false'}"` +
      ` data-entity="${e(model.title)}"` +
      (model.ref ? ` data-ref="${e(model.ref)}"` : '') +
      ` data-session-id="${e(identity.session_id)}"` +
      ` data-message-id="${e(identity.message_id)}"` +
      nativeAttrs +
      (disabled ? ' disabled' : '') +
      `>${e(act.label)}${act.confirm_required ? ` <small class="gu-tpl-confirm-tag">${e(tr(ctx, '需确认', 'Confirm'))}</small>` : ''}</button>`
    );
  });

  return `<footer class="gu-tpl-actions" data-tpl-actions>${buttons.join('')}</footer>`;
}

/* ==========================================================================
 * Per-Template HTML Body Renderers
 * ========================================================================== */

function renderScheduleBody(d, ctx) {
  const parts = [];
  if (d.window_from || d.window_to) {
    parts.push(
      `<div class="gu-tpl-meta-bar" data-tpl-window>` +
      `<span>${e(tr(ctx, '时间范围', 'Window'))}:</span> ` +
      `<code>${e(d.window_from || 'UNKNOWN')}</code> → <code>${e(d.window_to || 'UNKNOWN')}</code>` +
      (d.last_plan_run ? ` <span class="gu-tpl-sep">·</span> <span>plan_run: <code>${e(d.last_plan_run.plan_run_id)}</code> @ <code>${e(d.last_plan_run.started_at)}</code></span>` : '') +
      `</div>`
    );
  }

  parts.push(renderStatStrip(d.stats));

  if (Array.isArray(d.conflicts) && d.conflicts.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-conflicts>` +
      `<h4 class="gu-tpl-sec-title" data-tone="bad">${e(tr(ctx, '冲突与约束告警', 'Conflicts'))} (${d.conflicts.length})</h4>` +
      `<ul class="gu-tpl-list">${d.conflicts.map(c =>
        `<li class="gu-tpl-row" data-tone="bad">` +
        `<div class="gu-tpl-row-main"><strong>${e(c.title)}</strong> <code>[${e(c.id)}]</code></div>` +
        `<span class="gu-tpl-pill" data-tone="bad">${e(c.reason)}</span>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.commitments) && d.commitments.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-commitments>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '日程事项', 'Commitments'))} (${d.commitments.length})</h4>` +
      `<ul class="gu-tpl-list">${d.commitments.map(item => {
        const tone = item.kind === 'UNKNOWN' ? 'unknown' : (item.kind === 'DRIFT' ? 'warn' : normalizeStatusTone(item.status));
        return (
          `<li class="gu-tpl-row" data-tone="${e(tone)}" data-event-id="${e(item.event_id)}">` +
          `<div class="gu-tpl-row-main">` +
          `<strong class="gu-tpl-row-title">${e(item.title)}</strong>` +
          `<div class="gu-tpl-row-time"><code>${e(item.starts_at)}</code> → <code>${e(item.ends_at)}</code></div>` +
          (item.notes ? `<p class="gu-tpl-row-note">${e(item.notes)}</p>` : '') +
          `</div>` +
          `<div class="gu-tpl-row-badges">` +
          `<span class="gu-tpl-pill" data-tone="${e(tone)}">${e(item.kind)}</span>` +
          `<span class="gu-tpl-pill" data-tone="${e(normalizeStatusTone(item.status))}">${e(item.status)}</span>` +
          (item.source ? `<code class="gu-tpl-mono-chip">${e(item.source)}</code>` : '') +
          (item.version ? `<code class="gu-tpl-mono-chip">${e(item.version)}</code>` : '') +
          `</div>` +
          `</li>`
        );
      }).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.day_plans) && d.day_plans.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-day-plans>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '按日分配任务块', 'Day Plans'))} (${d.day_plans.length})</h4>` +
      `<ul class="gu-tpl-list">${d.day_plans.map(p =>
        `<li class="gu-tpl-row" data-task-id="${e(p.task_id)}">` +
        `<div class="gu-tpl-row-main">` +
        `<code>${e(p.date)}</code> · <strong>${e(p.title)}</strong>` +
        `</div>` +
        `<div class="gu-tpl-row-badges">` +
        `<code class="gu-tpl-mono-chip">${e(p.minutes)}</code>` +
        `<span class="gu-tpl-pill" data-tone="${e(normalizeStatusTone(p.status))}">${e(p.status)}${p.manual ? ' · manual' : ''}</span>` +
        `</div>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.unfinished_yesterday) && d.unfinished_yesterday.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-unfinished>` +
      `<h4 class="gu-tpl-sec-title" data-tone="warn">${e(tr(ctx, '过往未完计划', 'Unfinished Past Work'))} (${d.unfinished_yesterday.length})</h4>` +
      `<ul class="gu-tpl-list">${d.unfinished_yesterday.map(u =>
        `<li class="gu-tpl-row" data-tone="warn">` +
        `<div class="gu-tpl-row-main"><code>${e(u.date)}</code> · <strong>${e(u.title)}</strong></div>` +
        `<code class="gu-tpl-mono-chip">${e(u.minutes)}</code>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.unplaced) && d.unplaced.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-unplaced>` +
      `<h4 class="gu-tpl-sec-title" data-tone="warn">${e(tr(ctx, '未能排入任务 (unplaced)', 'Unplaced Tasks'))} (${d.unplaced.length})</h4>` +
      `<ul class="gu-tpl-list">${d.unplaced.map(u =>
        `<li class="gu-tpl-row" data-tone="warn">` +
        `<div class="gu-tpl-row-main"><strong>${e(u.title)}</strong>${u.due_at ? ` · due <code>${e(u.due_at)}</code>` : ''}</div>` +
        `<div class="gu-tpl-row-badges">` +
        (u.remaining_minutes ? `<code class="gu-tpl-mono-chip">${e(u.remaining_minutes)}</code>` : '') +
        (u.reason ? `<span class="gu-tpl-pill" data-tone="warn">${e(u.reason)}</span>` : '') +
        `</div>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.notices) && d.notices.length > 0) {
    parts.push(
      `<ul class="gu-tpl-notes">${d.notices.map(n => `<li>${e(n)}</li>`).join('')}</ul>`
    );
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

function renderTaskBoardBody(d, ctx) {
  const parts = [];
  if (d.receipt && d.receipt.applied === false) {
    parts.push(
      `<div class="gu-tpl-alert" data-tone="warn" role="status" data-tpl-not-applied>` +
      `<strong>applied=false</strong> · <span>${e(d.receipt.reason || 'unchanged')}</span>` +
      `</div>`
    );
  }

  parts.push(renderStatStrip(d.stats));

  if (Array.isArray(d.groups)) {
    for (const group of d.groups) {
      const label = resolveLang(ctx) === 'en' ? group.label_en : group.label_zh;
      parts.push(
        `<section class="gu-tpl-section" data-tpl-task-group="${e(group.key)}">` +
        `<h4 class="gu-tpl-sec-title" data-tone="${e(group.tone || 'plain')}">${e(label)} (${group.items.length})</h4>` +
        `<ul class="gu-tpl-list">${group.items.map(item => {
          const itemTone = group.key === 'overdue' ? 'bad' : normalizeStatusTone(item.status);
          return (
            `<li class="gu-tpl-row" data-tone="${e(itemTone)}" data-record-id="${e(item.id)}" data-domain="${e(item.domain)}">` +
            `<div class="gu-tpl-row-main">` +
            `<strong class="gu-tpl-row-title">${e(item.title)}</strong>` +
            `<div class="gu-tpl-row-sub">` +
            `<code>#${e(item.id)}</code>` +
            (item.due_at ? ` · <span>due: <code>${e(item.due_at)}</code>${item.due_kind ? ` (${e(item.due_kind)})` : ''}</span>` : '') +
            (item.snoozed_until ? ` · <span>snoozed_until: <code>${e(item.snoozed_until)}</code></span>` : '') +
            (item.counterparty ? ` · <span>counterparty: ${e(item.counterparty)}</span>` : '') +
            (item.earliest_start ? ` · <span>earliest_start: <code>${e(item.earliest_start)}</code></span>` : '') +
            `</div>` +
            (item.notes ? `<p class="gu-tpl-row-note">${e(item.notes)}</p>` : '') +
            `</div>` +
            `<div class="gu-tpl-row-badges">` +
            `<span class="gu-tpl-pill" data-tone="${e(itemTone)}">${e(item.status)}</span>` +
            (item.estimate_minutes ? `<code class="gu-tpl-mono-chip">${e(item.estimate_minutes)}</code>` : '') +
            (item.kind ? `<code class="gu-tpl-mono-chip">${e(item.kind)}</code>` : '') +
            (item.version ? `<code class="gu-tpl-mono-chip">${e(item.version)}</code>` : '') +
            `</div>` +
            `</li>`
          );
        }).join('')}</ul></section>`
      );
    }
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

function renderInboxBody(d, ctx) {
  const parts = [];
  parts.push(renderStatStrip(d.stats));

  if (d.remote_error) {
    parts.push(
      `<div class="gu-tpl-alert" data-tone="warn" role="status" data-tpl-remote-error>` +
      `<strong>remote_error:</strong> <code>${e(d.remote_error)}</code>` +
      `</div>`
    );
  }

  if (Array.isArray(d.workspace_items) && d.workspace_items.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-workspace-inbox>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '本机工作区通知', 'Workspace Notifications'))} (${d.workspace_items.length})</h4>` +
      `<ul class="gu-tpl-list">${d.workspace_items.map(n =>
        `<li class="gu-tpl-row" data-notification-id="${e(n.notification_id)}">` +
        `<div class="gu-tpl-row-main">` +
        `<strong class="gu-tpl-row-title">${e(n.title)}</strong>` +
        `<p class="gu-tpl-row-note">${e(n.content)}</p>` +
        `<div class="gu-tpl-row-sub">` +
        `<code>${e(n.created_at)}</code>` +
        (n.read_at ? ` · read_at: <code>${e(n.read_at)}</code>` : ' · <span>unread</span>') +
        (n.reference_label ? ` · ref: <code>${e(n.reference_label)}</code>` : '') +
        `</div>` +
        `</div>` +
        `<div class="gu-tpl-row-badges">` +
        `<span class="gu-tpl-pill" data-tone="plain">${e(n.status)}</span>` +
        `<code class="gu-tpl-mono-chip">delivered=${e(String(n.delivered))}</code>` +
        `<code class="gu-tpl-mono-chip">os_displayed=${e(n.os_displayed)}</code>` +
        `</div>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.mail_confirms) && d.mail_confirms.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-mail-confirms>` +
      `<h4 class="gu-tpl-sec-title" data-tone="warn">${e(tr(ctx, '待你确认的邮件日期事项', 'Mail Items Needing Confirmation'))} (${d.mail_confirms.length})</h4>` +
      `<ul class="gu-tpl-list">${d.mail_confirms.map(c =>
        `<li class="gu-tpl-row" data-tone="warn">` +
        `<div class="gu-tpl-row-main">` +
        `<strong>${e(c.title)}</strong>${c.course ? ` · <code>${e(c.course)}</code>` : ''}` +
        `<div class="gu-tpl-row-sub">when: <code>${e(c.when)}</code>${c.subject ? ` · subject: ${e(c.subject)}` : ''}</div>` +
        (c.evidence ? `<p class="gu-tpl-row-note">${e(c.evidence)}</p>` : '') +
        `</div>` +
        `<span class="gu-tpl-pill" data-tone="warn">confirm</span>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.mail_notices) && d.mail_notices.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-mail-notices>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '邮件变更/取消通知', 'Mail Notices'))} (${d.mail_notices.length})</h4>` +
      `<ul class="gu-tpl-list">${d.mail_notices.map(n =>
        `<li class="gu-tpl-row" data-tone="warn">` +
        `<div class="gu-tpl-row-main">` +
        `<strong>${e(n.title)}</strong>${n.course ? ` · <code>${e(n.course)}</code>` : ''}` +
        `<div class="gu-tpl-row-sub"><code>${e(n.when)}</code></div>` +
        (n.evidence ? `<p class="gu-tpl-row-note">${e(n.evidence)}</p>` : '') +
        `</div>` +
        `<span class="gu-tpl-pill" data-tone="warn">${e(n.kind)}</span>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.unread_mail) && d.unread_mail.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-unread-mail>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '重点未读邮件', 'Unread Mail'))} (${d.unread_mail.length})</h4>` +
      `<ul class="gu-tpl-list">${d.unread_mail.map(m =>
        `<li class="gu-tpl-row"${m.important ? ' data-tone="warn"' : ''}>` +
        `<div class="gu-tpl-row-main">` +
        `<strong class="gu-tpl-row-title">${e(m.subject)}</strong>` +
        `<div class="gu-tpl-row-sub">${e(m.from)} · <code>${e(m.at)}</code></div>` +
        (m.snippet ? `<p class="gu-tpl-row-note">${e(m.snippet)}</p>` : '') +
        `</div>` +
        (m.important ? `<span class="gu-tpl-pill" data-tone="warn">IMPORTANT</span>` : '') +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.no_reply_threads) && d.no_reply_threads.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-no-reply>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '发出待回复会话', 'Awaiting Reply'))} (${d.no_reply_threads.length})</h4>` +
      `<ul class="gu-tpl-list">${d.no_reply_threads.map(t =>
        `<li class="gu-tpl-row">` +
        `<div class="gu-tpl-row-main"><strong>${e(t.subject)}</strong> · to: ${e(t.to)}</div>` +
        `<code class="gu-tpl-mono-chip">${e(t.last_at)}</code>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.email_threads) && d.email_threads.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-email-threads>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '邮件正文记录', 'Email Threads'))} (${d.email_threads.length})</h4>` +
      d.email_threads.map(th =>
        `<div class="gu-tpl-thread" data-thread-id="${e(th.thread_id)}">` +
        `<div class="gu-tpl-thread-head"><strong>${e(th.subject)}</strong> <code>(${th.message_count} msgs · ${e(th.thread_id)})</code></div>` +
        th.messages.map(m =>
          `<article class="gu-tpl-msg" data-email-message-id="${e(m.message_id)}">` +
          `<div class="gu-tpl-row-sub">from: ${e(m.from)} → to: ${e(m.to)}${m.cc ? ` · cc: ${e(m.cc)}` : ''} · <code>${e(m.sent_at)}</code></div>` +
          `<pre class="gu-tpl-pre">${e(m.body_text)}</pre>` +
          (m.body_truncated ? `<span class="gu-tpl-pill" data-tone="warn">body_truncated=true (source budget)</span>` : '') +
          (m.attachments.length > 0 ? `<div class="gu-tpl-row-sub">attachments: ${m.attachments.map(a => `<code>${e(a)}</code>`).join(' ')}</div>` : '') +
          `</article>`
        ).join('') +
        `</div>`
      ).join('') +
      `</section>`
    );
  }

  if (Array.isArray(d.drive_files) && d.drive_files.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-drive-files>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, 'Drive 文件动态', 'Drive Activity'))} (${d.drive_files.length})</h4>` +
      `<ul class="gu-tpl-list">${d.drive_files.map(f => {
        const safeLink = sanitizeTemplateUrl(f.link);
        return (
          `<li class="gu-tpl-row">` +
          `<div class="gu-tpl-row-main">` +
          (safeLink
            ? `<a class="gu-tpl-link" href="${e(safeLink)}" target="_blank" rel="noopener noreferrer">${e(f.name)}</a>`
            : `<strong>${e(f.name)}</strong>`) +
          `<div class="gu-tpl-row-sub">by: ${e(f.by)} · <code>${e(f.at)}</code></div>` +
          `</div>` +
          (f.newly_shared ? `<span class="gu-tpl-pill" data-tone="ok">newly_shared</span>` : '') +
          `</li>`
        );
      }).join('')}</ul></section>`
    );
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

function renderFinanceBody(d, ctx) {
  const parts = [];

  const metaBits = [];
  if (d.protocol_version) metaBits.push(`protocol: <code>${e(d.protocol_version)}</code>`);
  if (d.document_id) metaBits.push(`document_id: <code>${e(d.document_id)}</code>`);
  if (d.revision) metaBits.push(`revision: <code>${e(d.revision)}</code>`);
  if (d.formula) metaBits.push(`formula: <code>${e(d.formula.operation)}(${e(d.formula.operands)})</code>`);
  if (d.rounding) metaBits.push(`rounding: <code>prec=${e(d.rounding.precision)}, ${e(d.rounding.mode)}</code>`);

  if (metaBits.length > 0) {
    parts.push(`<div class="gu-tpl-meta-bar" data-tpl-finance-meta>${metaBits.join(' <span class="gu-tpl-sep">·</span> ')}</div>`);
  }

  if (d.import_state) {
    const s = d.import_state;
    const stTone = s.state === 'UNKNOWN' ? 'unknown' : (s.state === 'COMPLETE' ? 'ok' : (s.state === 'DENIED' ? 'bad' : 'warn'));
    parts.push(
      `<div class="gu-tpl-stats" data-tpl-import-state>` +
      `<div class="gu-tpl-stat" data-tone="${e(stTone)}"><span class="gu-tpl-stat-label">state</span><strong class="gu-tpl-stat-value">${e(s.state)}</strong></div>` +
      `<div class="gu-tpl-stat" data-tone="plain"><span class="gu-tpl-stat-label">request_id</span><strong class="gu-tpl-stat-value">${e(s.request_id)}</strong></div>` +
      (s.revision ? `<div class="gu-tpl-stat" data-tone="plain"><span class="gu-tpl-stat-label">revision</span><strong class="gu-tpl-stat-value">${e(s.revision)}</strong></div>` : '') +
      (s.attempt ? `<div class="gu-tpl-stat" data-tone="plain"><span class="gu-tpl-stat-label">attempt</span><strong class="gu-tpl-stat-value">${e(s.attempt)}</strong></div>` : '') +
      `</div>`
    );
  }

  if (Array.isArray(d.facts) && d.facts.length > 0) {
    parts.push(
      `<div class="gu-tpl-stats" data-tpl-finance-facts>${d.facts.map(f =>
        `<div class="gu-tpl-stat" data-tone="${f.is_unknown ? 'unknown' : 'ok'}" data-fact-unknown="${f.is_unknown ? 'true' : 'false'}">` +
        `<span class="gu-tpl-stat-label">${e(f.label || 'FinancialFact')} · ${e(f.period)}</span>` +
        `<strong class="gu-tpl-stat-value">${e(f.value)}</strong>` +
        `<small class="gu-tpl-stat-sub">currency=${e(f.currency)} · unit=${e(f.unit)}</small>` +
        `</div>`
      ).join('')}</div>`
    );
  }

  if (typeof d.answer === 'string') {
    parts.push(`<div class="gu-tpl-prose" data-tpl-finance-answer>${e(d.answer)}</div>`);
  }

  if (Array.isArray(d.inputs) && d.inputs.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-finance-inputs>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '计算输入操作数 (SourcedFact)', 'Lineage Operands'))} (${d.inputs.length})</h4>` +
      `<div class="gu-tpl-table-wrap"><table class="gu-tpl-table">` +
      `<thead><tr><th>fact_ref</th><th>value</th><th>currency</th><th>unit</th><th>period</th><th>cell locator</th><th>verification</th></tr></thead>` +
      `<tbody>${d.inputs.map(inp => {
        const f = inp.fact || { value: 'UNKNOWN', currency: 'UNKNOWN', unit: 'UNKNOWN', period: 'UNKNOWN' };
        const c = inp.cell;
        const loc = c ? `${c.document_id}@${c.revision} p${c.page}·t${c.table}·r${c.row}·c${c.column}` : 'UNKNOWN';
        const ver = c ? c.verification_status : 'unverified';
        return (
          `<tr>` +
          `<td><code>${e(inp.fact_ref)}</code></td>` +
          `<td><code>${e(f.value)}</code></td>` +
          `<td><code>${e(f.currency)}</code></td>` +
          `<td><code>${e(f.unit)}</code></td>` +
          `<td><code>${e(f.period)}</code></td>` +
          `<td><code>${e(loc)}</code></td>` +
          `<td><span class="gu-tpl-pill" data-tone="unknown">${e(ver)}</span></td>` +
          `</tr>`
        );
      }).join('')}</tbody></table></div></section>`
    );
  }

  if (Array.isArray(d.citations) && d.citations.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-finance-citations>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '原文单元格引证', 'Cell Citations'))} (${d.citations.length})</h4>` +
      `<ul class="gu-tpl-list">${d.citations.map(c =>
        `<li class="gu-tpl-row" data-tone="unknown">` +
        `<div class="gu-tpl-row-main">` +
        `<code>${e(c.document_id)} · ${e(c.revision)} · page ${e(c.page)} table ${e(c.table)} row ${e(c.row)} column ${e(c.column)}</code>` +
        `<p class="gu-tpl-row-note">${e(c.text)}</p>` +
        `</div>` +
        `<span class="gu-tpl-pill" data-tone="unknown">${e(c.verification_status)}</span>` +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.materials) && d.materials.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-finance-materials>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '授权资料列表', 'Authorized Materials'))} (${d.materials.length})</h4>` +
      `<ul class="gu-tpl-list">${d.materials.map(m =>
        `<li class="gu-tpl-row">` +
        `<div class="gu-tpl-row-main"><strong>${e(m.title)}</strong> · <code>${e(m.document_id)}@${e(m.revision)}</code></div>` +
        (m.needs_reauthorize ? `<span class="gu-tpl-pill" data-tone="warn">reauthorize_required</span>` : `<span class="gu-tpl-pill" data-tone="ok">bound</span>`) +
        `</li>`
      ).join('')}</ul></section>`
    );
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

function renderComputeTableBody(d, ctx) {
  const parts = [];

  if (d.since || d.until || d.group_by) {
    const bits = [];
    if (d.since || d.until) bits.push(`range: <code>${e(d.since || 'UNKNOWN')}</code> → <code>${e(d.until || 'UNKNOWN')}</code>`);
    if (d.group_by) bits.push(`group_by: <code>${e(d.group_by)}</code>`);
    parts.push(`<div class="gu-tpl-meta-bar" data-tpl-range>${bits.join(' <span class="gu-tpl-sep">·</span> ')}</div>`);
  }

  parts.push(renderStatStrip(d.metrics));

  if (Array.isArray(d.columns) && d.columns.length > 0 && Array.isArray(d.rows)) {
    parts.push(
      `<div class="gu-tpl-table-wrap" data-tpl-table>` +
      `<table class="gu-tpl-table">` +
      `<thead><tr>${d.columns.map(col => `<th>${e(col)}</th>`).join('')}</tr></thead>` +
      `<tbody>${
        d.rows.length > 0
          ? d.rows.map(row =>
              `<tr>${row.map(cell =>
                `<td${cell === 'UNKNOWN' || String(cell).includes('(UNKNOWN)') ? ' data-cell-unknown="true"' : ''}>${e(cell)}</td>`
              ).join('')}</tr>`
            ).join('')
          : `<tr><td colspan="${d.columns.length}" class="gu-tpl-empty">${e(tr(ctx, '无数据行 (0 rows)', '0 rows'))}</td></tr>`
      }</tbody>` +
      `</table></div>`
    );
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

function renderBuiltInGithubCard(ghProps, ctx) {
  const identity = getIdentity(ctx);
  const sourceRef = rawOptionalString(ghProps.source_ref);
  const imageRef = rawOptionalString(ghProps.image_ref);
  const sourceCheck = sourceRef ? resolveTemplateRef(sourceRef, ctx) : { verified: false, record: null };
  const imageCheck = imageRef ? resolveTemplateRef(imageRef, ctx) : { verified: false, record: null };

  const verifiedSourceUrl = sourceCheck.verified ? sanitizeTemplateUrl(sourceCheck.record?.source_url || '') : null;
  const declaredUrl = sanitizeTemplateUrl(ghProps.url || '');
  const href = verifiedSourceUrl || declaredUrl;
  const tone = normalizeStatusTone(ghProps.status);

  // Delegate image rendering to W08 leaf if verified & injected, else safe trigger/unverified fallback.
  let mediaHtml = '';
  let imageVerified = false;
  if (imageRef) {
    const imgRec = imageCheck.verified ? imageCheck.record : null;
    const remoteUnavailable = imgRec?.status === 'remote_unavailable';
    const imgSrc = !remoteUnavailable ? sanitizeTemplateUrl(imgRec?.thumbnail_url || imgRec?.image_url || '') : null;
    if (imgRec && imgSrc) {
      imageVerified = true;
      const w08RenderImage = ctx?.leaves?.media?.renderImage;
      if (typeof w08RenderImage === 'function') {
        try {
          const w08Out = w08RenderImage(
            {
              ref: imageRef,
              src: sanitizeTemplateUrl(imgRec.image_url || '') || imgSrc,
              thumb: imgSrc,
              title: imgRec.title || ghProps.title,
              caption: imgRec.caption || '',
              alt: imgRec.alt || imgRec.title || ghProps.title,
              source_ref: sourceRef || imgRec.source_ref || '',
              source_url: href || sanitizeTemplateUrl(imgRec.source_url || '') || '',
              width: imgRec.width,
              height: imgRec.height,
              resolved: imgRec,
              status: imgRec.status || 'active',
            },
            ctx
          );
          if (typeof w08Out === 'string' && w08Out.trim()) {
            mediaHtml = w08Out;
          }
        } catch {
          mediaHtml = '';
        }
      }
      if (!mediaHtml) {
        mediaHtml =
          `<figure class="gu-tpl-gh-shot" data-image-ref="${e(imageRef)}" data-image-verified="true">` +
          `<button type="button" class="gu-tpl-media-btn" data-mimi-media-open="true"` +
          ` data-ref="${e(imageRef)}" data-src="${e(sanitizeTemplateUrl(imgRec.image_url || '') || imgSrc)}"` +
          ` data-thumb="${e(imgSrc)}" data-title="${e(imgRec.title || ghProps.title)}"` +
          ` data-caption="${e(imgRec.caption || '')}" data-source-ref="${e(sourceRef || '')}"` +
          (href ? ` data-source-url="${e(href)}"` : '') +
          ` data-session-id="${e(identity.session_id)}" data-message-id="${e(identity.message_id)}">` +
          `<img src="${e(imgSrc)}" alt="${e(imgRec.alt || ghProps.title)}" loading="lazy" decoding="async" referrerpolicy="no-referrer">` +
          `</button></figure>`;
      }
    } else {
      mediaHtml =
        `<div class="gu-tpl-gh-shot-fallback" role="status" data-image-ref="${e(imageRef)}" data-image-verified="false">` +
        `<code>${e(imageRef)}</code> · <span>${e(remoteUnavailable ? tr(ctx, 'remote_unavailable · 远端图片不可用', 'remote_unavailable') : tr(ctx, 'UNVERIFIED · 截图引用未核验', 'UNVERIFIED'))}</span>` +
        `</div>`;
    }
  }

  const headRepo = [ghProps.repo, ghProps.number ? `#${ghProps.number}` : ''].filter(Boolean).join('');
  const branchText = ghProps.branch
    ? (ghProps.base_branch ? `${ghProps.branch} → ${ghProps.base_branch}` : ghProps.branch)
    : null;

  return (
    `<div class="gu-gh-card gu-tpl-gh-card" data-gu-github` +
    ` data-gh-kind="${e(ghProps.kind || 'repo')}"` +
    ` data-source-verified="${sourceCheck.verified ? 'true' : 'false'}"` +
    (sourceRef ? ` data-source-ref="${e(sourceRef)}"` : '') +
    (imageRef ? ` data-image-ref="${e(imageRef)}" data-image-verified="${imageVerified ? 'true' : 'false'}"` : '') +
    `>` +
    `<div class="gu-tpl-gh-top">` +
    `<span class="gu-tpl-pill" data-tone="plain">${e(ghProps.kind || 'repo')}</span>` +
    (headRepo ? `<code class="gu-tpl-mono-chip">${e(headRepo)}</code>` : '') +
    (branchText ? `<code class="gu-tpl-mono-chip">${e(branchText)}</code>` : '') +
    (ghProps.sha ? `<code class="gu-tpl-mono-chip">${e(ghProps.sha)}</code>` : '') +
    (ghProps.status ? `<span class="gu-tpl-pill" data-tone="${e(tone)}">${e(ghProps.status)}</span>` : '') +
    `</div>` +
    `<div class="gu-tpl-gh-title">` +
    (href
      ? `<a class="gu-tpl-link" href="${e(href)}" target="_blank" rel="noopener noreferrer" data-url-verified="${sourceCheck.verified && verifiedSourceUrl ? 'true' : 'false'}">${e(ghProps.title)}</a>`
      : `<strong>${e(ghProps.title)}</strong>`) +
    `</div>` +
    (ghProps.summary ? `<p class="gu-tpl-row-note">${e(ghProps.summary)}</p>` : '') +
    (!sourceCheck.verified && sourceRef
      ? `<p class="gu-tpl-unverified-note" role="status" data-gh-unverified-note><code>${e(sourceRef)}</code> · ${e(tr(ctx, '来源引用未通过当前会话核验', 'Source ref unverified in current scope'))}</p>`
      : '') +
    mediaHtml +
    `</div>`
  );
}

function renderGithubSummaryBody(d, ctx) {
  const parts = [];
  const ghCard = isPlainObject(d.github_card) ? d.github_card : null;

  // Reuse W09 `renderGithubCard` primitive when injected via `ctx.leaves.artifacts`, else compatible built-in card.
  if (ghCard) {
    const w09Github = ctx?.leaves?.artifacts?.renderGithubCard;
    let renderedCard = '';
    if (typeof w09Github === 'function') {
      try {
        // Omit inline checks when we render our full detailed check matrix with durations/timestamps below.
        const cardInput = Array.isArray(d.checks) && d.checks.some(c => c.duration || c.started_at || c.completed_at || c.summary)
          ? { ...ghCard, checks: [] }
          : ghCard;
        const out = w09Github(cardInput, ctx);
        if (typeof out === 'string' && out.trim()) renderedCard = out;
      } catch {
        renderedCard = '';
      }
    }
    if (!renderedCard) {
      renderedCard = renderBuiltInGithubCard(ghCard, ctx);
    }
    parts.push(renderedCard);
  }

  if (d.total_count !== null && d.total_count !== undefined) {
    parts.push(
      `<div class="gu-tpl-meta-bar" data-tpl-gh-totals>` +
      `<span>total_count: <code>${e(String(d.total_count))}</code></span>` +
      (d.next_page ? ` <span class="gu-tpl-sep">·</span> <span>next_page: <code>${e(String(d.next_page))}</code></span>` : '') +
      `</div>`
    );
  }

  if (Array.isArray(d.checks) && d.checks.length > 0) {
    const needsDetailMatrix = typeof ctx?.leaves?.artifacts?.renderGithubCard !== 'function'
      || d.checks.some(c => c.duration || c.started_at || c.completed_at || c.summary);
    if (needsDetailMatrix) {
      parts.push(
        `<section class="gu-tpl-section" data-tpl-gh-checks>` +
        `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '检查流水线明细', 'Check Runs'))} (${d.checks.length})</h4>` +
        `<ul class="gu-tpl-list">${d.checks.map(c => {
          const cTone = normalizeStatusTone(c.conclusion !== 'UNKNOWN' ? c.conclusion : c.status);
          const safeUrl = sanitizeTemplateUrl(c.url);
          return (
            `<li class="gu-tpl-row" data-tone="${e(cTone)}">` +
            `<div class="gu-tpl-row-main">` +
            (safeUrl
              ? `<a class="gu-tpl-link" href="${e(safeUrl)}" target="_blank" rel="noopener noreferrer">${e(c.name)}</a>`
              : `<strong>${e(c.name)}</strong>`) +
            (c.required ? ` <code class="gu-tpl-mono-chip">required</code>` : '') +
            (c.started_at || c.completed_at
              ? `<div class="gu-tpl-row-sub"><code>${e(c.started_at || '—')}</code> → <code>${e(c.completed_at || '—')}</code></div>`
              : '') +
            (c.summary ? `<p class="gu-tpl-row-note">${e(c.summary)}</p>` : '') +
            `</div>` +
            `<div class="gu-tpl-row-badges">` +
            (c.duration ? `<code class="gu-tpl-mono-chip">${e(c.duration)}</code>` : '') +
            `<span class="gu-tpl-pill" data-tone="${e(cTone)}">${e(c.conclusion !== 'UNKNOWN' ? c.conclusion : c.status)}</span>` +
            `</div>` +
            `</li>`
          );
        }).join('')}</ul></section>`
      );
    }
  }

  if (Array.isArray(d.repositories) && d.repositories.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-gh-repos>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '公开仓库结果', 'Repositories'))} (${d.repositories.length})</h4>` +
      `<ul class="gu-tpl-list">${d.repositories.map(r => {
        const safeUrl = sanitizeTemplateUrl(r.url);
        return (
          `<li class="gu-tpl-row">` +
          `<div class="gu-tpl-row-main">` +
          (safeUrl
            ? `<a class="gu-tpl-link" href="${e(safeUrl)}" target="_blank" rel="noopener noreferrer">${e(r.full_name)}</a>`
            : `<strong>${e(r.full_name)}</strong>`) +
          (r.description ? `<p class="gu-tpl-row-note">${e(r.description)}</p>` : '') +
          `</div>` +
          `</li>`
        );
      }).join('')}</ul></section>`
    );
  }

  if (Array.isArray(d.files) && d.files.length > 0) {
    parts.push(
      `<section class="gu-tpl-section" data-tpl-gh-files>` +
      `<h4 class="gu-tpl-sec-title">${e(tr(ctx, '已读取文件快照', 'Repository Files'))} (${d.files.length})</h4>` +
      d.files.map(f =>
        `<div class="gu-tpl-file">` +
        `<div class="gu-tpl-meta-bar"><code>${e(f.path)}</code> @ <code>${e(f.ref)}</code> · blob: <code>${e(f.blob_sha)}</code></div>` +
        (f.text !== null ? `<pre class="gu-tpl-pre">${e(f.text)}</pre>` : '') +
        `</div>`
      ).join('') +
      `</section>`
    );
  }

  parts.push(renderGapsAndError(d.error, d.coverage_gaps, ctx));
  return parts.join('');
}

/* ==========================================================================
 * Primary Entry: `renderToolTemplate(props, ctx)`
 * ========================================================================== */

export function renderToolTemplate(props = {}, ctx = {}) {
  const model = prepareTemplateModel(props);
  const identity = getIdentity(ctx);
  const renderKeyAttr = ctx?.renderKey ? ` data-render-key="${e(ctx.renderKey)}"` : '';
  const keyAttr = ctx?.key ? ` data-k="${e(ctx.key)}"` : '';

  if (!model.supported) {
    const rawFallback = model.rawText
      ? `<pre class="gu-tpl-pre">${e(model.rawText)}</pre>`
      : (model.data ? `<pre class="gu-tpl-pre">${e(JSON.stringify(model.data, null, 2))}</pre>` : '');
    return (
      `<article class="gu-tool-card gu-tpl-unsupported"${renderKeyAttr}${keyAttr}` +
      ` data-template="${e(model.declaredTemplate)}"` +
      ` data-template-supported="false"` +
      ` data-status="unavailable"` +
      ` data-tone="unknown"` +
      (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
      (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
      `>` +
      `<header class="gu-tpl-head">` +
      `<div class="gu-tpl-title-group">${GLYPHS.unsupported}<strong class="gu-tpl-title">${e(model.title)}</strong></div>` +
      `<div class="gu-tpl-head-meta">` +
      `<span class="gu-tpl-pill" data-tone="unknown">UNSUPPORTED_PROVIDER</span>` +
      `</div>` +
      `</header>` +
      `<p class="gu-tpl-unverified-note" role="status" data-tpl-unsupported-note>` +
      `${e(tr(ctx, `模板「${model.declaredTemplate}」未接通真实已授权数据源，不伪造展示数据。`, `Template "${model.declaredTemplate}" has no wired authorized provider; no synthetic data is rendered.`))}` +
      `</p>` +
      rawFallback +
      renderActionsBar(model.actions, model, props, ctx) +
      `</article>`
    );
  }

  const d = model.data || {};
  if (model.canonicalTemplate === 'map_route') {
    return renderMapRouteBlock(d, ctx);
  }
  const tone = normalizeStatusTone(model.status);
  const glyph = GLYPHS[model.canonicalTemplate] || GLYPHS.compute_table;
  const asOf = rawOptionalString(props?.as_of) || rawOptionalString(d.as_of);

  let bodyHtml = '';
  switch (model.canonicalTemplate) {
    case 'schedule_itinerary':
      bodyHtml = renderScheduleBody(d, ctx);
      break;
    case 'task_board':
      bodyHtml = renderTaskBoardBody(d, ctx);
      break;
    case 'inbox_digest':
      bodyHtml = renderInboxBody(d, ctx);
      break;
    case 'finance_metrics':
      bodyHtml = renderFinanceBody(d, ctx);
      break;
    case 'compute_table':
      bodyHtml = renderComputeTableBody(d, ctx);
      break;
    case 'github_check_summary':
      bodyHtml = renderGithubSummaryBody(d, ctx);
      break;
    default:
      bodyHtml = '';
  }

  if (model.rawText && !bodyHtml) {
    bodyHtml = `<pre class="gu-tpl-pre">${e(model.rawText)}</pre>`;
  }

  return (
    `<article class="gu-tool-card"${renderKeyAttr}${keyAttr}` +
    ` data-template="${e(model.canonicalTemplate)}"` +
    ` data-declared-template="${e(model.declaredTemplate)}"` +
    ` data-template-supported="true"` +
    ` data-status="${e(model.status)}"` +
    ` data-tone="${e(tone)}"` +
    (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
    (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
    `>` +
    `<header class="gu-tpl-head">` +
    `<div class="gu-tpl-title-group">` +
    glyph +
    `<strong class="gu-tpl-title">${e(model.title)}</strong>` +
    `</div>` +
    `<div class="gu-tpl-head-meta">` +
    (asOf ? `<time class="gu-tpl-asof" datetime="${e(asOf)}" data-tpl-asof>${e(asOf)}</time>` : '') +
    renderRefBadge(model.ref, ctx) +
    `<span class="gu-tpl-pill" data-tone="${e(tone)}" data-tpl-status>${e(model.status)}</span>` +
    `</div>` +
    `</header>` +
    `<div class="gu-tpl-body">${bodyHtml}</div>` +
    renderActionsBar(model.actions, model, props, ctx) +
    `</article>`
  );
}

/* ==========================================================================
 * Plain-Text Fallback: `toPlainText(props, ctx)`
 * Untruncated, preserves raw units, timestamps, and explicit UNKNOWN values.
 * ========================================================================== */

export function toPlainText(props = {}, ctx = {}) {
  const model = prepareTemplateModel(props);
  const lines = [];
  const d = model.data || {};
  const asOf = rawOptionalString(props?.as_of) || rawOptionalString(d.as_of);

  if (!model.supported) {
    lines.push(`[${model.title} · UNSUPPORTED_PROVIDER (${model.declaredTemplate})]`);
    lines.push(
      tr(
        ctx,
        `说明：模板「${model.declaredTemplate}」未接通真实已授权数据源，不伪造数据。`,
        `Note: Template "${model.declaredTemplate}" has no wired authorized provider; no synthetic data rendered.`
      )
    );
    if (model.rawText) lines.push(model.rawText);
    else if (model.data) lines.push(JSON.stringify(model.data));
    return lines.join('\n');
  }

  lines.push(`**${model.title}** [${model.canonicalTemplate} · status=${model.status}${asOf ? ` · as_of=${asOf}` : ''}]`);

  if (model.ref) {
    const check = resolveTemplateRef(model.ref, ctx);
    lines.push(`ref: ${model.ref} (${check.verified ? 'verified' : 'UNVERIFIED'})`);
  }

  switch (model.canonicalTemplate) {
    case 'schedule_itinerary': {
      if (d.window_from || d.window_to) {
        lines.push(`window: ${d.window_from || 'UNKNOWN'} -> ${d.window_to || 'UNKNOWN'}`);
      }
      for (const s of d.stats || []) {
        lines.push(`${s.label}: ${s.value}${s.sub ? ` (${s.sub})` : ''}`);
      }
      for (const c of d.conflicts || []) {
        lines.push(`! conflict: ${c.title} [${c.id}] (${c.reason})`);
      }
      for (const ev of d.commitments || []) {
        lines.push(
          `- [${ev.kind} · ${ev.status}] ${ev.title} | ${ev.starts_at} -> ${ev.ends_at}` +
          (ev.version ? ` | ${ev.version}` : '') +
          (ev.source ? ` | source=${ev.source}` : '') +
          (ev.notes ? `\n  notes: ${ev.notes}` : '')
        );
      }
      for (const p of d.day_plans || []) {
        lines.push(`- [day_plan ${p.date} · ${p.status}] ${p.title} (${p.minutes})`);
      }
      for (const u of d.unfinished_yesterday || []) {
        lines.push(`- [unfinished ${u.date}] ${u.title} (${u.minutes})`);
      }
      for (const u of d.unplaced || []) {
        lines.push(`- [unplaced] ${u.title}${u.remaining_minutes ? ` (${u.remaining_minutes})` : ''}${u.reason ? ` · ${u.reason}` : ''}`);
      }
      for (const n of d.notices || []) lines.push(`note: ${n}`);
      break;
    }

    case 'task_board': {
      if (d.receipt) {
        lines.push(`receipt: applied=${d.receipt.applied}${d.receipt.reason ? ` (${d.receipt.reason})` : ''}`);
      }
      for (const s of d.stats || []) {
        lines.push(`${s.label}: ${s.value}${s.sub ? ` (${s.sub})` : ''}`);
      }
      for (const group of d.groups || []) {
        lines.push(`### ${resolveLang(ctx) === 'en' ? group.label_en : group.label_zh}`);
        for (const item of group.items) {
          const bits = [`[${item.status}]`, item.title, `(#${item.id})`];
          if (item.due_at) bits.push(`due=${item.due_at}${item.due_kind ? `/${item.due_kind}` : ''}`);
          if (item.snoozed_until) bits.push(`snoozed_until=${item.snoozed_until}`);
          if (item.estimate_minutes) bits.push(`estimate=${item.estimate_minutes}`);
          if (item.kind) bits.push(`kind=${item.kind}`);
          if (item.version) bits.push(item.version);
          if (item.counterparty) bits.push(`counterparty=${item.counterparty}`);
          lines.push(`- ${bits.join(' · ')}`);
          if (item.notes) lines.push(`  notes: ${item.notes}`);
        }
      }
      break;
    }

    case 'inbox_digest': {
      for (const s of d.stats || []) {
        lines.push(`${s.label}: ${s.value}${s.sub ? ` (${s.sub})` : ''}`);
      }
      if (d.remote_error) lines.push(`remote_error: ${d.remote_error}`);
      for (const n of d.workspace_items || []) {
        lines.push(`- [${n.status} · delivered=${n.delivered} · os_displayed=${n.os_displayed}] ${n.title} @ ${n.created_at}`);
        lines.push(`  ${n.content}`);
      }
      for (const c of d.mail_confirms || []) {
        lines.push(`- [confirm] ${c.title}${c.course ? ` (${c.course})` : ''} @ ${c.when}`);
        if (c.evidence) lines.push(`  evidence: ${c.evidence}`);
      }
      for (const n of d.mail_notices || []) {
        lines.push(`- [${n.kind}] ${n.title}${n.course ? ` (${n.course})` : ''} @ ${n.when}`);
      }
      for (const m of d.unread_mail || []) {
        lines.push(`- [unread${m.important ? ' IMPORTANT' : ''}] ${m.subject} | from=${m.from} | at=${m.at}`);
        if (m.snippet) lines.push(`  ${m.snippet}`);
      }
      for (const t of d.no_reply_threads || []) {
        lines.push(`- [no_reply] ${t.subject} | to=${t.to} | last_at=${t.last_at}`);
      }
      for (const th of d.email_threads || []) {
        lines.push(`### Thread ${th.thread_id}: ${th.subject} (${th.message_count} messages)`);
        for (const m of th.messages) {
          lines.push(`From: ${m.from} | To: ${m.to}${m.cc ? ` | Cc: ${m.cc}` : ''} | Sent: ${m.sent_at}`);
          lines.push(m.body_text);
          if (m.body_truncated) lines.push('[body_truncated=true]');
          if (m.attachments.length > 0) lines.push(`Attachments: ${m.attachments.join(', ')}`);
        }
      }
      for (const f of d.drive_files || []) {
        lines.push(`- [drive${f.newly_shared ? ' newly_shared' : ''}] ${f.name} | by=${f.by} | at=${f.at}${f.link ? ` | ${f.link}` : ''}`);
      }
      break;
    }

    case 'finance_metrics': {
      if (d.document_id || d.revision) {
        lines.push(`document=${d.document_id || 'UNKNOWN'} · revision=${d.revision || 'UNKNOWN'}`);
      }
      if (d.import_state) {
        lines.push(`import_state: request_id=${d.import_state.request_id} · state=${d.import_state.state}`);
      }
      if (d.formula) {
        lines.push(`formula: ${d.formula.operation}(${d.formula.operands})${d.rounding ? ` [precision=${d.rounding.precision}, mode=${d.rounding.mode}]` : ''}`);
      }
      for (const f of d.facts || []) {
        lines.push(`${f.label || 'fact'}: ${f.value} | currency=${f.currency} | unit=${f.unit} | period=${f.period}`);
      }
      if (typeof d.answer === 'string') {
        lines.push(d.answer);
      }
      for (const inp of d.inputs || []) {
        const f = inp.fact || {};
        const c = inp.cell;
        lines.push(
          `- input ${inp.fact_ref}: ${rawOrUnknown(f.value)} (${rawOrUnknown(f.currency)} / ${rawOrUnknown(f.unit)} / ${rawOrUnknown(f.period)})` +
          (c ? ` @ ${c.document_id}:${c.revision} p${c.page}·t${c.table}·r${c.row}·c${c.column} [${c.verification_status}]` : '')
        );
      }
      for (const c of d.citations || []) {
        lines.push(`- citation: ${c.document_id} · ${c.revision} · page ${c.page} table ${c.table} row ${c.row} column ${c.column}: ${c.text} (${c.verification_status})`);
      }
      for (const m of d.materials || []) {
        lines.push(`- material: ${m.title} (${m.document_id}@${m.revision})${m.needs_reauthorize ? ' [reauthorize_required]' : ''}`);
      }
      break;
    }

    case 'compute_table': {
      if (d.since || d.until) {
        lines.push(`range: ${d.since || 'UNKNOWN'} -> ${d.until || 'UNKNOWN'}`);
      }
      for (const m of d.metrics || []) {
        lines.push(`${m.label}: ${m.unit ? `${m.value} ${m.unit}` : m.value}${m.sub ? ` (${m.sub})` : ''}`);
      }
      if (Array.isArray(d.columns) && d.columns.length > 0) {
        lines.push(`| ${d.columns.join(' | ')} |`);
        lines.push(`| ${d.columns.map(() => '---').join(' | ')} |`);
        for (const row of d.rows || []) {
          lines.push(`| ${row.join(' | ')} |`);
        }
      }
      break;
    }

    case 'github_check_summary': {
      const gh = d.github_card;
      if (gh) {
        const repoPart = [gh.repo, gh.number ? `#${gh.number}` : ''].filter(Boolean).join('');
        lines.push(
          `[GitHub ${gh.kind || 'repo'}] ${repoPart ? `${repoPart} ` : ''}${gh.title}` +
          (gh.branch ? ` | branch=${gh.branch}${gh.base_branch ? `->${gh.base_branch}` : ''}` : '') +
          (gh.sha ? ` | sha=${gh.sha}` : '') +
          (gh.status ? ` | status=${gh.status}` : '') +
          (gh.url ? ` | ${gh.url}` : '')
        );
        if (gh.summary) lines.push(gh.summary);
      }
      if (d.total_count !== null && d.total_count !== undefined) {
        lines.push(`total_count: ${d.total_count}${d.next_page ? ` · next_page=${d.next_page}` : ''}`);
      }
      for (const c of d.checks || []) {
        lines.push(
          `- check ${c.name}: ${c.conclusion !== 'UNKNOWN' ? c.conclusion : c.status}` +
          (c.duration ? ` (${c.duration})` : '') +
          (c.started_at || c.completed_at ? ` [${c.started_at || '—'} -> ${c.completed_at || '—'}]` : '') +
          (c.url ? ` ${c.url}` : '')
        );
      }
      for (const r of d.repositories || []) {
        lines.push(`- repo ${r.full_name}${r.description ? `: ${r.description}` : ''}${r.url ? ` (${r.url})` : ''}`);
      }
      for (const f of d.files || []) {
        lines.push(`- file ${f.path}@${f.ref} (blob:${f.blob_sha})`);
        if (f.text !== null) lines.push(f.text);
      }
      break;
    }

    case 'map_route':
      return projectMapRoutePlainText(d, ctx);

    default:
      break;
  }

  if (model.rawText && lines.length <= 2) {
    lines.push(model.rawText);
  }
  if (d.error) lines.push(`error: ${d.error}`);
  if (Array.isArray(d.coverage_gaps) && d.coverage_gaps.length > 0) {
    lines.push(`coverage_gaps: ${d.coverage_gaps.join(', ')}`);
  }
  if (model.actions.length > 0) {
    for (const act of model.actions) {
      if (act.kind === 'turn') {
        lines.push(`follow_up (${act.label}${act.confirm_required ? ', confirm_required' : ''}): ${act.turn}`);
      } else if (act.kind === 'copy') {
        lines.push(`copy (${act.label}): ${act.copy}`);
      }
    }
  }

  return lines.join('\n');
}

export const renderToolTemplatePlainText = toPlainText;

/* ==========================================================================
 * Delegated Interaction Wiring: `bindTemplateActions(root, ctx)`
 * Routes follow-up turns & source/media triggers through SEAM-V16 S3 & U14/U01.
 * ========================================================================== */

function dispatchDomEvent(target, name, detail) {
  if (!target || typeof target.dispatchEvent !== 'function' || typeof CustomEvent !== 'function') return;
  target.dispatchEvent(new CustomEvent(name, { bubbles: true, composed: true, detail }));
}

export function bindTemplateActions(root, ctx = {}) {
  if (!root || typeof root.addEventListener !== 'function') return () => {};
  const executedRequests = new Map();
  const inFlightRequests = new Map();

  const checkScopeAllowed = targetSessionId => {
    const boundSid = getIdentity(ctx).session_id;
    if (boundSid && targetSessionId && targetSessionId !== boundSid) {
      return false;
    }
    if (Array.isArray(ctx?.auth?.allowed_sessions) && targetSessionId && !ctx.auth.allowed_sessions.includes(targetSessionId)) {
      return false;
    }
    if (typeof ctx?.authorize === 'function' && targetSessionId && !ctx.authorize(targetSessionId)) {
      return false;
    }
    return true;
  };

  const onClick = async event => {
    const mediaBtn = event.target?.closest?.('[data-mimi-media-open="true"]');
    if (mediaBtn && root.contains(mediaBtn)) {
      if (mediaBtn.disabled) return;
      const d = mediaBtn.dataset || {};
      if (!checkScopeAllowed(d.sessionId || '')) {
        ctx?.notify?.('当前身份无权操作此会话');
        return;
      }
      const detail = {
        ref: d.ref || '',
        src: d.src || '',
        thumb: d.thumb || '',
        caption: d.caption || '',
        title: d.title || '',
        source_ref: d.sourceRef || '',
        source_url: d.sourceUrl || '',
        session_id: d.sessionId || '',
        message_id: d.messageId || '',
        items: [],
        index: 0,
      };
      ctx?.emit?.('mimi:media-open', detail);
      dispatchDomEvent(mediaBtn, 'mimi:media-open', detail);
      return;
    }

    const sourceBtn = event.target?.closest?.('[data-mimi-sources-open="true"]');
    if (sourceBtn && root.contains(sourceBtn)) {
      if (sourceBtn.disabled) return;
      const d = sourceBtn.dataset || {};
      if (!checkScopeAllowed(d.sessionId || '')) {
        ctx?.notify?.('当前身份无权操作此会话');
        return;
      }
      const ref = d.ref || '';
      const detail = {
        refs: ref ? [ref] : [],
        focus_ref: ref || null,
        session_id: d.sessionId || '',
        message_id: d.messageId || '',
        };
      ctx?.emit?.('mimi:sources-open', detail);
      dispatchDomEvent(sourceBtn, 'mimi:sources-open', detail);
      return;
    }

    const actBtn = event.target?.closest?.('[data-tpl-act]');
    if (!actBtn || !root.contains(actBtn) || actBtn.disabled) return;
    // If wired directly to U14's native `[data-act="gu-btn"]`, let U14 own execution.
    if (actBtn.getAttribute('data-act') === 'gu-btn') return;

    const d = actBtn.dataset || {};
    const kind = d.tplAct;
    const cardSession = actBtn.closest?.('[data-session-id]')?.getAttribute?.('data-session-id') || '';
    const declaredSid = d.sessionId || cardSession;
    const sessionId = declaredSid || getIdentity(ctx).session_id;
    const messageId = d.messageId || getIdentity(ctx).message_id;

    if (!checkScopeAllowed(sessionId)) {
      const err = new Error('当前身份无权操作此会话');
      ctx?.notify?.(err.message);
      ctx?.emit?.('mimi:template-action-denied', { session_id: sessionId, message_id: messageId, code: 'SESSION_SCOPE_MISMATCH' });
      return;
    }

    const requestKey = d.requestKey || JSON.stringify([sessionId || '', messageId || '', d.k || d.actionId || '', kind || '']);
    const sig = JSON.stringify([sessionId || '', messageId || '', d.actionId || '', kind || '', d.turn || d.copy || '']);
    if (executedRequests.has(requestKey)) {
      const prev = executedRequests.get(requestKey);
      if (prev.sig !== sig) {
        ctx?.notify?.('请求幂等键冲突');
        ctx?.emit?.('mimi:template-action-denied', { session_id: sessionId, message_id: messageId, request_key: requestKey, code: 'REQUEST_KEY_CONFLICT' });
        return;
      }
      if (kind === 'turn') {
        return prev.result;
      }
    }
    if (inFlightRequests.has(requestKey)) {
      return inFlightRequests.get(requestKey);
    }

    if (kind === 'copy') {
      const text = d.copy ?? '';
      const writer = ctx?.writeText || (globalThis.navigator?.clipboard?.writeText
        ? t => globalThis.navigator.clipboard.writeText(t)
        : null);
      if (writer) {
        await writer(text);
      }
      const receipt = { kind: 'copy', action_id: d.actionId || '', session_id: sessionId, message_id: messageId, request_key: requestKey, status: 'copied' };
      executedRequests.set(requestKey, { sig, result: receipt });
      ctx?.emit?.('genui:action-receipt', receipt);
      dispatchDomEvent(actBtn, 'mimi:template-action', receipt);
      return;
    }

    if (kind === 'turn') {
      const runTurn = (async () => {
        const turnPrompt = d.turn || '';
        const confirmRequired = d.confirmRequired === 'true';
        const selectedRefs = d.ref ? [d.ref] : [];
        const followupDetail = {
          prompt_hint: turnPrompt,
          selected_refs: selectedRefs,
          entity: d.entity || '',
          session_id: sessionId,
          message_id: messageId,
          request_key: requestKey,
          confirm_required: confirmRequired,
          action_id: d.actionId || '',
        };

        if (confirmRequired && typeof ctx?.confirmAction === 'function') {
          const confirmed = await ctx.confirmAction(followupDetail);
          if (!confirmed) {
            const cancelledReceipt = { ...followupDetail, status: 'cancelled_by_user' };
            ctx?.emit?.('mimi:template-action-cancelled', cancelledReceipt);
            dispatchDomEvent(actBtn, 'mimi:template-action', cancelledReceipt);
            return cancelledReceipt;
          }
        }

        const handler = ctx?.onAction || ctx?.submitTurn;
        if (typeof handler === 'function') {
          const rawReceipt = await handler(followupDetail);
          const receipt = rawReceipt && typeof rawReceipt === 'object'
            ? { request_key: requestKey, session_id: sessionId, message_id: messageId, ...rawReceipt }
            : rawReceipt;
          executedRequests.set(requestKey, { sig, result: receipt });
          if (receipt) {
            ctx?.emit?.('genui:action-receipt', receipt);
            dispatchDomEvent(actBtn, 'mimi:template-action', { ...followupDetail, receipt });
          }
          return receipt;
        }

        executedRequests.set(requestKey, { sig, result: followupDetail });
        ctx?.emit?.('mimi:evidence-followup', followupDetail);
        dispatchDomEvent(actBtn, 'mimi:evidence-followup', followupDetail);
        dispatchDomEvent(actBtn, 'mimi:template-action', followupDetail);
        return followupDetail;
      })();
      inFlightRequests.set(requestKey, runTurn);
      try {
        return await runTurn;
      } finally {
        inFlightRequests.delete(requestKey);
      }
    }
  };

  root.addEventListener('click', onClick);
  return () => {
    root.removeEventListener('click', onClick);
    executedRequests.clear();
    inFlightRequests.clear();
  };
}
