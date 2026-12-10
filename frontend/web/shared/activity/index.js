// V15-UI02 · Native Activity Visuals & Motion (pure vanilla presentation module).
// Ported patterns from vercel/ai-elements (Apache-2.0) and n3r4zzurr0/svg-spinners (MIT).
// Dependency-free DOM/CSS renderer; no network, streaming, or external UI runtime imports.

import {
  getSpinnerMarkup,
  getStatusIconMarkup,
  getTypeIconMarkup,
  spinnerVariantForType,
  TYPE_ICON_MARKUP,
} from './spinners.js';
import {
  ACTIVITY_STATUSES,
  extractDomain,
  extractVisibleSummaryText,
  formatElapsed,
  getStatusLabel,
  normalizeSourceItem,
  normalizeStatus,
  parseTimestamp,
  resolveLang,
  safeFormatPayload,
  sanitizeIconSrc,
  sanitizeInlineSvg,
  stableActivityKey,
} from './sanitize.js';
import { getCachedSiteFavicon, enqueueSiteFaviconResolution } from '../icons/site-favicon-client.js';
import { websiteHostname } from '../icons/site-identity.js';
import { renderChatWorkingRow, CHAT_WORKING_MOTION } from './chat-working-row.js';

export { ACTIVITY_STATUSES, normalizeStatus, getStatusLabel, formatElapsed, extractVisibleSummaryText, renderChatWorkingRow, CHAT_WORKING_MOTION };

export const MOTION_DEFAULTS = Object.freeze({
  clickMs: 150,       // 120-180ms
  expandMs: 210,      // 180-250ms
  fadeInMs: 180,      // 150-200ms
  shimmerMs: 2000,    // 1.8-2.4s
  spinnerMs: 1000,    // 0.9-1.2s
});

let uidCounter = 0;
function nextUid(prefix = 'act') {
  uidCounter += 1;
  return `${prefix}-${uidCounter}`;
}

const COPY = Object.freeze({
  zh: {
    groupLabel: '实时活动',
    thinkingRunning: '正在思考',
    thinkingDone: '已完成思考',
    thinkingDoneFor: dur => `思考了 ${dur}`,
    thinkingFailed: '思考中断',
    thinkingWaiting: '等待确认',
    thinkingCancelled: '已取消思考',
    thinkingUnknown: '思考状态未知',
    cotDefault: '思考步骤',
    sourcesCount: n => `已引用 ${n} 个来源`,
    sourcesSearching: n => (n > 0 ? `正在检索来源 (${n})` : '正在检索来源'),
    sourcesToggleShow: n => `查看全部 ${n} 个来源`,
    sourcesToggleHide: '收起来源列表',
    paramsHeading: '输入参数',
    resultHeading: '执行结果',
    errorHeading: '错误信息',
    agentBadgeFallback: '外部 Agent',
    stepsHeading: '执行步骤',
    stepRunning: '进行中',
    stepCompleted: '已完成',
    stepFailed: '已失败',
    stepPending: '待执行',
    stepCancelled: '已取消',
    stepUnknown: '状态未知',
  },
  en: {
    groupLabel: 'Live activity',
    thinkingRunning: 'Thinking...',
    thinkingDone: 'Thought',
    thinkingDoneFor: dur => `Thought for ${dur}`,
    thinkingFailed: 'Thinking failed',
    thinkingWaiting: 'Waiting for input',
    thinkingCancelled: 'Thinking cancelled',
    thinkingUnknown: 'Thinking status unknown',
    cotDefault: 'Chain of thought',
    sourcesCount: n => `Used ${n} ${n === 1 ? 'source' : 'sources'}`,
    sourcesSearching: n => (n > 0 ? `Searching sources (${n})` : 'Searching sources'),
    sourcesToggleShow: n => `Show all ${n} ${n === 1 ? 'source' : 'sources'}`,
    sourcesToggleHide: 'Hide sources',
    paramsHeading: 'Parameters',
    resultHeading: 'Result',
    errorHeading: 'Error',
    agentBadgeFallback: 'External Agent',
    stepsHeading: 'Steps',
    stepRunning: 'Running',
    stepCompleted: 'Completed',
    stepFailed: 'Failed',
    stepPending: 'Pending',
    stepCancelled: 'Cancelled',
    stepUnknown: 'Unknown',
  },
});

function getDoc(container, options) {
  if (options?.document) return options.document;
  if (container?.ownerDocument) return container.ownerDocument;
  return globalThis.document;
}

function getView(doc) {
  return doc?.defaultView || globalThis;
}

function prefersReducedMotion(view) {
  try {
    return Boolean(view?.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  } catch {
    return false;
  }
}

function el(doc, tag, className, attrs) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (v === true) node.setAttribute(k, '');
      else node.setAttribute(k, String(v));
    }
  }
  return node;
}

function setNodeContent(node, markup) {
  node.innerHTML = markup;
}

function setIconSlot(doc, slot, { identity, fallbackType, resolveIcon, theme, size = 16 }) {
  slot.innerHTML = '';
  slot.removeAttribute('data-icon-source');
  slot.removeAttribute('data-brand-color');
  slot.removeAttribute('data-icon-monochrome');

  let resolved = null;
  if (typeof resolveIcon === 'function' && identity) {
    try {
      resolved = resolveIcon(identity, { size, theme: theme || 'light', allowRemote: false });
    } catch {
      resolved = null;
    }
  }

  if (resolved && typeof resolved === 'object') {
    if (resolved.source) slot.setAttribute('data-icon-source', String(resolved.source));
    if (resolved.brandColorPreserved) slot.setAttribute('data-brand-color', 'true');
    const isMonochrome = resolved.monochrome === true || resolved.source === 'system_fallback';
    if (isMonochrome) slot.setAttribute('data-icon-monochrome', 'true');

    const cleanSvg = sanitizeInlineSvg(resolved.inlineSvg);
    if (cleanSvg) {
      slot.innerHTML = cleanSvg;
      return;
    }
    const cleanSrc = resolved.source==='cached_favicon' && typeof resolved.src==='string' && resolved.src.length<=90000 && /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(resolved.src) ? resolved.src : sanitizeIconSrc(resolved.src);
    if (cleanSrc) {
      const attrs = {
        src: cleanSrc,
        alt: '',
        width: String(size),
        height: String(size),
        loading: 'lazy',
        decoding: 'async',
        'aria-hidden': 'true',
      };
      if (isMonochrome) attrs['data-icon-monochrome'] = 'true';
      const img = el(doc, 'img', 'act-icon-img', attrs);
      slot.append(img);
      return;
    }
  } else if (typeof resolved === 'string') {
    const cleanSvg = sanitizeInlineSvg(resolved);
    if (cleanSvg) {
      slot.innerHTML = cleanSvg;
      return;
    }
    const cleanSrc = sanitizeIconSrc(resolved);
    if (cleanSrc) {
      const img = el(doc, 'img', 'act-icon-img', {
        src: cleanSrc,
        alt: '',
        width: String(size),
        height: String(size),
        loading: 'lazy',
        decoding: 'async',
        'aria-hidden': 'true',
      });
      slot.append(img);
      return;
    }
  }

  slot.setAttribute('data-icon-source', 'system_fallback');
  setNodeContent(slot, getTypeIconMarkup(fallbackType));
}

function detectComponentKind(activity) {
  const type = String(activity?.type || 'generic').toLowerCase();
  if (type === 'reasoning') return 'reasoning';
  if (type === 'chain_of_thought') return 'chain_of_thought';
  if (type === 'search' || type === 'source_read') return 'sources';
  if (type === 'external_agent') return 'external_agent';
  if (Array.isArray(activity?.sources) && activity.sources.length > 0 && !activity?.tool_name && type === 'generic') {
    return 'sources';
  }
  if (Array.isArray(activity?.steps) && activity.steps.length > 0 && type === 'generic') {
    return 'chain_of_thought';
  }
  return 'tool';
}

function normalizeStepStatus(rawStepStatus, parentStatus) {
  if (!rawStepStatus) {
    if (parentStatus === 'running') return 'running';
    if (parentStatus === 'completed') return 'completed';
    if (parentStatus === 'failed') return 'failed';
    if (parentStatus === 'cancelled') return 'cancelled';
    return 'unknown';
  }
  const s = String(rawStepStatus).trim().toLowerCase();
  if (s === 'active' || s === 'running' || s === 'in_progress') return 'running';
  if (s === 'complete' || s === 'completed' || s === 'done') return 'completed';
  if (s === 'pending' || s === 'queued' || s === 'waiting_user') return 'pending';
  if (s === 'failed' || s === 'error') return 'failed';
  if (s === 'cancelled' || s === 'canceled') return 'cancelled';
  return 'unknown';
}

function renderStatusPill(doc, pillEl, status, type, lang) {
  pillEl.setAttribute('data-status', status);
  pillEl.innerHTML = '';

  const iconWrap = el(doc, 'span', 'act-status-icon', { 'aria-hidden': 'true' });
  if (status === 'running') {
    setNodeContent(iconWrap, getSpinnerMarkup(spinnerVariantForType(type)));
  } else {
    setNodeContent(iconWrap, getStatusIconMarkup(status));
  }

  const labelEl = el(doc, 'span', 'act-status-label');
  labelEl.textContent = getStatusLabel(status, lang);

  pillEl.append(iconWrap, labelEl);
}

function bindSourceFaviconSlot(doc, favSlot, src, { resolveIcon, theme, size, pendingFavicons }) {
  const host = websiteHostname(src.url || '') || websiteHostname(src.domain || '', { domainOnly: true });
  const clientCached = !src.cached_favicon_url && host ? getCachedSiteFavicon(host) : null;
  setIconSlot(doc, favSlot, {
    identity: {
      id: src.domain || 'source',
      name: src.domain || src.title,
      kind: 'source',
      domain: src.domain,
      url: src.url,
      favicon_host: clientCached ? clientCached.favicon_host : src.favicon_host,
      cached_favicon_url: clientCached ? clientCached.cached_favicon_url : src.cached_favicon_url,
    },
    fallbackType: 'globe',
    resolveIcon,
    theme,
    size,
  });
  if (host && src.url && favSlot.getAttribute?.('data-icon-source') === 'system_fallback') {
    favSlot.setAttribute('data-site-favicon-host', host);
    pendingFavicons.push({ host, source_url: src.url, source_ref: src.ref, element: favSlot });
  }
}

function renderSourcePillsRow(doc, rowEl, sources, { resolveIcon, theme, fetchFn, sessionId }) {
  rowEl.innerHTML = '';
  if (!sources.length) {
    rowEl.setAttribute('data-empty', 'true');
    return;
  }
  rowEl.removeAttribute('data-empty');

  const seenDomains = new Set();
  const pendingFavicons = [];
  let staggerIndex = 0;

  for (const src of sources) {
    const label = src.domain || src.title;
    const dedupeKey = (src.domain || src.url || src.title).toLowerCase();
    if (seenDomains.has(dedupeKey)) continue;
    seenDomains.add(dedupeKey);

    const tagName = src.url ? 'a' : 'span';
    const attrs = src.url
      ? {
          href: src.url,
          target: '_blank',
          rel: 'noopener noreferrer',
          'data-source-pill': 'true',
          'data-domain': src.domain || '',
        }
      : {
          'data-source-pill': 'true',
          'data-domain': src.domain || '',
        };

    const pill = el(doc, tagName, 'act-source-pill', attrs);
    if (pill.style && typeof pill.style.setProperty === 'function') {
      pill.style.setProperty('--stagger-i', String(staggerIndex));
    } else if (pill.style) {
      pill.style['--stagger-i'] = String(staggerIndex);
    }
    pill.setAttribute('data-stagger-index', String(staggerIndex));
    staggerIndex += 1;

    const favSlot = el(doc, 'span', 'act-source-favicon', { 'aria-hidden': 'true' });
    bindSourceFaviconSlot(doc, favSlot, src, { resolveIcon, theme, size: 13, pendingFavicons });

    const text = el(doc, 'span', 'act-source-domain');
    text.textContent = label;

    pill.append(favSlot, text);
    rowEl.append(pill);
  }

  if (pendingFavicons.length > 0) {
    enqueueSiteFaviconResolution(pendingFavicons, { doc, root: rowEl, fetchFn, sessionId });
  }
}

function renderSourcesList(doc, listEl, sources, { resolveIcon, theme, fetchFn, sessionId }) {
  listEl.innerHTML = '';
  const pendingFavicons = [];
  for (let i = 0; i < sources.length; i += 1) {
    const src = sources[i];
    const item = el(doc, 'li', 'act-source-item');
    if (item.style && typeof item.style.setProperty === 'function') {
      item.style.setProperty('--stagger-i', String(i));
    } else if (item.style) {
      item.style['--stagger-i'] = String(i);
    }

    const row = src.url
      ? el(doc, 'a', 'act-source-link', {
          href: src.url,
          target: '_blank',
          rel: 'noopener noreferrer',
        })
      : el(doc, 'span', 'act-source-link act-source-link-static');

    const favSlot = el(doc, 'span', 'act-source-favicon', { 'aria-hidden': 'true' });
    bindSourceFaviconSlot(doc, favSlot, src, { resolveIcon, theme, size: 14, pendingFavicons });

    const meta = el(doc, 'span', 'act-source-meta');
    const titleEl = el(doc, 'span', 'act-source-title');
    titleEl.textContent = src.title;
    meta.append(titleEl);

    if (src.domain && src.domain !== src.title) {
      const domEl = el(doc, 'span', 'act-source-host');
      domEl.textContent = src.domain;
      meta.append(domEl);
    }

    row.append(favSlot, meta);
    if (src.url) {
      const ext = el(doc, 'span', 'act-source-ext', { 'aria-hidden': 'true' });
      setNodeContent(ext, TYPE_ICON_MARKUP.external);
      row.append(ext);
    }

    item.append(row);

    if (src.snippet) {
      const snippetEl = el(doc, 'p', 'act-source-snippet');
      snippetEl.textContent = src.snippet;
      item.append(snippetEl);
    }

    listEl.append(item);
  }

  if (pendingFavicons.length > 0) {
    enqueueSiteFaviconResolution(pendingFavicons, { doc, root: listEl, fetchFn, sessionId });
  }
}

function renderStepsList(doc, listEl, steps, parentStatus, { resolveIcon, theme, lang, fetchFn, sessionId }) {
  const existingByKey = new Map();
  for (const child of Array.from(listEl.children || [])) {
    const k = child.getAttribute?.('data-step-key');
    if (k) existingByKey.set(k, child);
  }

  const nextNodes = [];
  const t = COPY[lang] || COPY.zh;

  for (let i = 0; i < steps.length; i += 1) {
    const raw = steps[i] || {};
    const stepKey = raw.id != null ? String(raw.id) : `step-${i}`;
    const stepStatus = normalizeStepStatus(raw.status, parentStatus);
    const isStepRunning = stepStatus === 'running' && parentStatus === 'running';
    const labelText = String(raw.label || raw.title || raw.name || '');
    const descText = typeof raw.description === 'string'
      ? raw.description
      : (typeof raw.summary === 'string' ? raw.summary : '');

    let li = existingByKey.get(stepKey);
    let iconNode;
    let labelNode;
    let descNode;
    let subSourcesNode;

    if (!li) {
      li = el(doc, 'li', 'act-cot-step act-step-enter', {
        'data-step-key': stepKey,
        'data-step-status': stepStatus,
      });

      const rail = el(doc, 'div', 'act-cot-rail', { 'aria-hidden': 'true' });
      iconNode = el(doc, 'span', 'act-cot-step-icon');
      const line = el(doc, 'span', 'act-cot-line');
      rail.append(iconNode, line);

      const content = el(doc, 'div', 'act-cot-step-body');
      labelNode = el(doc, 'div', 'act-cot-step-label');
      descNode = el(doc, 'div', 'act-cot-step-desc');
      subSourcesNode = el(doc, 'div', 'act-source-pills act-cot-step-sources');
      content.append(labelNode, descNode, subSourcesNode);

      li.append(rail, content);
      li._refs = { iconNode, labelNode, descNode, subSourcesNode };
    } else {
      li.setAttribute('data-step-status', stepStatus);
      ({ iconNode, labelNode, descNode, subSourcesNode } = li._refs);
    }

    // Update step icon — spinner ONLY when step is actively running AND parent is running
    iconNode.innerHTML = '';
    if (isStepRunning) {
      setNodeContent(iconNode, getSpinnerMarkup('ring'));
    } else if (raw.icon || raw.provider || raw.tool_name) {
      setIconSlot(doc, iconNode, {
        identity: {
          id: raw.icon || raw.provider || raw.tool_name,
          name: labelText,
          kind: raw.type || 'tool',
        },
        fallbackType: raw.type || 'dot',
        resolveIcon,
        theme,
        size: 14,
      });
    } else if (stepStatus === 'completed') {
      setNodeContent(iconNode, getStatusIconMarkup('completed'));
    } else if (stepStatus === 'failed') {
      setNodeContent(iconNode, getStatusIconMarkup('failed'));
    } else if (stepStatus === 'cancelled') {
      setNodeContent(iconNode, getStatusIconMarkup('cancelled'));
    } else if (stepStatus === 'pending') {
      setNodeContent(iconNode, TYPE_ICON_MARKUP.dot);
    } else {
      setNodeContent(iconNode, getStatusIconMarkup('unknown'));
    }

    labelNode.textContent = labelText;
    labelNode.className = isStepRunning ? 'act-cot-step-label act-shimmer' : 'act-cot-step-label';
    if (isStepRunning) labelNode.setAttribute('data-shimmer', 'active');
    else labelNode.removeAttribute('data-shimmer');

    const stepStatusReadable = {
      running: t.stepRunning,
      completed: t.stepCompleted,
      failed: t.stepFailed,
      pending: t.stepPending,
      cancelled: t.stepCancelled,
      unknown: t.stepUnknown,
    }[stepStatus] || t.stepUnknown;
    li.setAttribute('aria-label', labelText ? `${labelText} (${stepStatusReadable})` : stepStatusReadable);

    if (descText) {
      descNode.textContent = descText;
      descNode.removeAttribute('data-empty');
    } else {
      descNode.textContent = '';
      descNode.setAttribute('data-empty', 'true');
    }

    const stepSources = Array.isArray(raw.sources)
      ? raw.sources.map(normalizeSourceItem).filter(Boolean)
      : [];
    renderSourcePillsRow(doc, subSourcesNode, stepSources, { resolveIcon, theme, fetchFn, sessionId });

    nextNodes.push(li);
  }

  // Reconcile list children cleanly
  for (const [k, oldNode] of existingByKey) {
    if (!nextNodes.includes(oldNode)) {
      oldNode.remove?.();
    }
  }
  for (let i = 0; i < nextNodes.length; i += 1) {
    const target = nextNodes[i];
    const currentAt = listEl.children?.[i];
    if (currentAt !== target) {
      if (currentAt && typeof listEl.insertBefore === 'function') {
        listEl.insertBefore(target, currentAt);
      } else {
        listEl.append(target);
      }
    }
  }
}

/**
 * Pure presentation renderer for a single activity card.
 * Supports: reasoning, chain_of_thought, tool/mcp/skill, search/source_read (sources), external_agent.
 */
export function renderActivity(activity, container, options = {}) {
  const doc = getDoc(container, options);
  const view = getView(doc);
  const lang = resolveLang(options.locale, doc);
  const t = COPY[lang] || COPY.zh;
  const nowFn = typeof options.now === 'function' ? options.now : () => Date.now();
  const setIntervalFn = typeof options.setIntervalFn === 'function'
    ? options.setIntervalFn
    : (fn, ms) => view.setInterval(fn, ms);
  const clearIntervalFn = typeof options.clearIntervalFn === 'function'
    ? options.clearIntervalFn
    : id => view.clearInterval(id);

  let current = { ...(activity || {}) };
  let destroyed = false;
  let elapsedTimerId = null;
  let observedRunningStartMs = null;
  let frozenElapsedMs = null;

  const initialStatus = normalizeStatus(current.status);
  const initialKind = detectComponentKind(current);

  // Default expanded state: honor options.defaultOpen; otherwise collapsed by default
  // (or open for reasoning if explicitly requested via defaultOpen: true).
  let expanded = typeof options.defaultOpen === 'boolean'
    ? options.defaultOpen
    : false;

  const panelId = nextUid('act-panel');
  const root = el(doc, 'article', `act-card act-kind-${initialKind}`, {
    'data-activity-card': 'true',
    'data-activity-id': current.activity_id != null ? String(current.activity_id) : '',
    'data-activity-type': String(current.type || 'generic'),
    'data-activity-kind': initialKind,
    'data-status': initialStatus,
    'data-state': expanded ? 'open' : 'closed',
  });
  if (options.theme === 'dark' || options.theme === 'light') {
    root.setAttribute('data-theme', options.theme);
  }

  // Header trigger button
  const trigger = el(doc, 'button', 'act-trigger', {
    type: 'button',
    'aria-expanded': expanded ? 'true' : 'false',
    'aria-controls': panelId,
  });

  const leadWrap = el(doc, 'span', 'act-lead');
  const iconSlot = el(doc, 'span', 'act-icon', { 'aria-hidden': 'true' });
  const titleGroup = el(doc, 'span', 'act-title-group');
  const titleEl = el(doc, 'span', 'act-title');
  const agentBadgeEl = el(doc, 'span', 'act-agent-badge', { 'data-empty': 'true' });
  const subtitleEl = el(doc, 'span', 'act-subtitle', { 'data-empty': 'true' });
  titleGroup.append(titleEl, agentBadgeEl, subtitleEl);
  leadWrap.append(iconSlot, titleGroup);

  const trailWrap = el(doc, 'span', 'act-trail');
  const elapsedEl = el(doc, 'span', 'act-elapsed', { 'data-empty': 'true' });
  const statusPill = el(doc, 'span', 'act-status-pill', {
    role: 'status',
    'aria-live': 'polite',
  });
  const chevronWrap = el(doc, 'span', 'act-chevron-wrap', { 'aria-hidden': 'true' });
  setNodeContent(chevronWrap, TYPE_ICON_MARKUP.chevron);
  trailWrap.append(elapsedEl, statusPill, chevronWrap);

  trigger.append(leadWrap, trailWrap);

  // Compact sources pills bar (shown directly on search/source_read cards even while collapsed)
  const topSourcesBar = el(doc, 'div', 'act-source-pills act-top-sources', {
    'data-empty': 'true',
  });

  // Collapsible body panel
  const panelWrap = el(doc, 'div', 'act-panel-wrap', {
    id: panelId,
    role: 'region',
    'data-state': expanded ? 'open' : 'closed',
    'aria-hidden': expanded ? 'false' : 'true',
  });
  const panelInner = el(doc, 'div', 'act-panel-inner');
  const bodyEl = el(doc, 'div', 'act-body');

  const summaryEl = el(doc, 'p', 'act-summary', { 'data-empty': 'true' });
  const reasoningBodyEl = el(doc, 'div', 'act-reasoning-text', { 'data-empty': 'true' });
  const stepsListEl = el(doc, 'ol', 'act-cot-steps', { 'data-empty': 'true' });
  const sourcesListEl = el(doc, 'ul', 'act-sources-list', { 'data-empty': 'true' });

  const inputSection = el(doc, 'div', 'act-io-section act-input-section', { 'data-empty': 'true' });
  const inputHeading = el(doc, 'div', 'act-io-heading');
  inputHeading.textContent = t.paramsHeading;
  const inputPre = el(doc, 'pre', 'act-code');
  inputSection.append(inputHeading, inputPre);

  const outputSection = el(doc, 'div', 'act-io-section act-output-section', { 'data-empty': 'true' });
  const outputHeading = el(doc, 'div', 'act-io-heading');
  outputHeading.textContent = t.resultHeading;
  const outputPre = el(doc, 'pre', 'act-code');
  outputSection.append(outputHeading, outputPre);

  const errorSection = el(doc, 'div', 'act-io-section act-error-section', { 'data-empty': 'true' });
  const errorHeading = el(doc, 'div', 'act-io-heading');
  errorHeading.textContent = t.errorHeading;
  const errorPre = el(doc, 'pre', 'act-code act-error-box');
  errorSection.append(errorHeading, errorPre);

  const actionWrap = el(doc, 'div', 'act-actions', { 'data-empty': 'true' });

  bodyEl.append(
    summaryEl,
    reasoningBodyEl,
    stepsListEl,
    sourcesListEl,
    inputSection,
    outputSection,
    errorSection,
    actionWrap
  );
  panelInner.append(bodyEl);
  panelWrap.append(panelInner);

  root.append(trigger, topSourcesBar, panelWrap);

  function stopTimer() {
    if (elapsedTimerId !== null) {
      clearIntervalFn(elapsedTimerId);
      elapsedTimerId = null;
    }
  }

  function shouldTickForItem(item, status, kind) {
    return status === 'running' && (
      kind === 'reasoning' ||
      kind === 'external_agent' ||
      parseTimestamp(item.started_at) !== null
    );
  }

  function computeElapsedMs(item, status, kind) {
    const startedMs = parseTimestamp(item.started_at);
    const finishedMs = parseTimestamp(item.finished_at);

    if (status === 'running') {
      if (startedMs !== null) {
        if (observedRunningStartMs === null) {
          observedRunningStartMs = startedMs;
        }
        return Math.max(0, nowFn() - startedMs);
      }
      if (!shouldTickForItem(item, status, kind)) {
        return null;
      }
      if (observedRunningStartMs === null) {
        observedRunningStartMs = nowFn();
      }
      return Math.max(0, nowFn() - observedRunningStartMs);
    }

    // Non-running: NEVER fabricate elapsed time if no real timestamps or observed live run exist.
    if (startedMs !== null && finishedMs !== null && finishedMs >= startedMs) {
      return Math.max(0, finishedMs - startedMs);
    }
    if (typeof item.duration_ms === 'number' && Number.isFinite(item.duration_ms) && item.duration_ms >= 0) {
      return item.duration_ms;
    }
    if (startedMs !== null && observedRunningStartMs !== null) {
      if (frozenElapsedMs === null) {
        frozenElapsedMs = Math.max(0, nowFn() - startedMs);
      }
      return frozenElapsedMs;
    }
    if (observedRunningStartMs !== null) {
      if (frozenElapsedMs === null) {
        frozenElapsedMs = Math.max(0, nowFn() - observedRunningStartMs);
      }
      return frozenElapsedMs;
    }
    return null;
  }

  function updateElapsedDisplay(item, status, kind) {
    const ms = computeElapsedMs(item, status, kind);
    const formatted = ms !== null ? formatElapsed(ms, lang) : '';

    if (formatted) {
      elapsedEl.textContent = formatted;
      elapsedEl.removeAttribute('data-empty');
      elapsedEl.setAttribute('data-elapsed-ms', String(Math.round(ms)));
    } else {
      elapsedEl.textContent = '';
      elapsedEl.setAttribute('data-empty', 'true');
      elapsedEl.removeAttribute('data-elapsed-ms');
    }

    // If reasoning has no custom title and completed with known duration, refine title cleanly
    if (kind === 'reasoning' && !item.title) {
      if (status === 'completed' && formatted) {
        titleEl.textContent = t.thinkingDoneFor(formatted);
      }
    }
  }

  function syncTimer(item, status, kind) {
    const shouldTick = shouldTickForItem(item, status, kind);

    if (!shouldTick || destroyed) {
      stopTimer();
      return;
    }

    if (observedRunningStartMs === null) {
      observedRunningStartMs = parseTimestamp(item.started_at) ?? nowFn();
    }
    frozenElapsedMs = null;

    if (elapsedTimerId === null) {
      elapsedTimerId = setIntervalFn(() => {
        if (destroyed) {
          stopTimer();
          return;
        }
        const liveStatus = normalizeStatus(current.status);
        if (liveStatus !== 'running') {
          stopTimer();
          return;
        }
        updateElapsedDisplay(current, liveStatus, detectComponentKind(current));
      }, 250);
    }
  }

  function syncExpansion(nextExpanded) {
    expanded = Boolean(nextExpanded);
    const state = expanded ? 'open' : 'closed';
    root.setAttribute('data-state', state);
    trigger.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    panelWrap.setAttribute('data-state', state);
    panelWrap.setAttribute('aria-hidden', expanded ? 'false' : 'true');
  }

  function deriveTitle(item, status, kind, sources) {
    if (typeof item.title === 'string' && item.title.trim()) {
      return item.title.trim();
    }
    if (kind === 'reasoning') {
      if (status === 'running') return t.thinkingRunning;
      if (status === 'completed') return t.thinkingDone;
      if (status === 'failed') return t.thinkingFailed;
      if (status === 'waiting_user') return t.thinkingWaiting;
      if (status === 'cancelled') return t.thinkingCancelled;
      return t.thinkingUnknown;
    }
    if (kind === 'chain_of_thought') {
      return t.cotDefault;
    }
    if (kind === 'sources') {
      return status === 'running'
        ? t.sourcesSearching(sources.length)
        : t.sourcesCount(sources.length);
    }
    if (kind === 'external_agent') {
      return item.agent_name || item.agent_id || item.provider || t.agentBadgeFallback;
    }
    return item.tool_name || item.provider || String(item.type || 'Activity');
  }

  function render() {
    if (destroyed) return;
    const item = current;
    const status = normalizeStatus(item.status);
    const type = String(item.type || 'generic').toLowerCase();
    const kind = detectComponentKind(item);
    const isRunning = status === 'running';

    root.className = `act-card act-kind-${kind}`;
    root.setAttribute('data-activity-id', item.activity_id != null ? String(item.activity_id) : '');
    root.setAttribute('data-activity-type', type);
    root.setAttribute('data-activity-kind', kind);
    root.setAttribute('data-status', status);

    const sources = Array.isArray(item.sources)
      ? item.sources.map(normalizeSourceItem).filter(Boolean)
      : [];
    const steps = Array.isArray(item.steps) ? item.steps : [];

    // Lead icon: spinner ONLY for running reasoning/minimal header; for tool/agent/sources, show identity icon
    // while status pill carries the live spinner (so brand/tool identity stays legible while running!)
    if (kind === 'reasoning' && isRunning) {
      iconSlot.innerHTML = '';
      iconSlot.setAttribute('data-icon-source', 'spinner');
      setNodeContent(iconSlot, getSpinnerMarkup('dots'));
    } else {
      const identityId = item.agent_id || item.provider || item.tool_name || type;
      const identityName = item.agent_name || item.provider || item.tool_name || item.title || type;
      setIconSlot(doc, iconSlot, {
        identity: {
          id: identityId,
          name: identityName,
          kind: type,
          domain: item.domain,
          mcp_icons: item.mcp_icons,
          cached_favicon_url: item.cached_favicon_url,
        },
        fallbackType: type,
        resolveIcon: options.resolveIcon,
        theme: options.theme,
        size: 16,
      });
    }

    // Title + shimmer (ONLY when status === 'running')
    const titleText = deriveTitle(item, status, kind, sources);
    titleEl.textContent = titleText;
    if (isRunning) {
      titleEl.className = 'act-title act-shimmer';
      titleEl.setAttribute('data-shimmer', 'active');
    } else {
      titleEl.className = 'act-title';
      titleEl.removeAttribute('data-shimmer');
    }

    // External agent identity badge
    if (kind === 'external_agent') {
      const badgeText = item.agent_name || item.agent_id || item.provider || t.agentBadgeFallback;
      agentBadgeEl.textContent = String(badgeText);
      agentBadgeEl.removeAttribute('data-empty');
    } else {
      agentBadgeEl.textContent = '';
      agentBadgeEl.setAttribute('data-empty', 'true');
    }

    // Optional subtitle (tool/provider tag or source count when distinct from title)
    let subtitleText = '';
    if (kind === 'sources' && sources.length > 0 && item.title) {
      subtitleText = t.sourcesCount(sources.length);
    } else if (kind === 'chain_of_thought' && steps.length > 0) {
      const doneCount = steps.filter(s => normalizeStepStatus(s?.status, status) === 'completed').length;
      subtitleText = `${doneCount}/${steps.length}`;
    } else if (kind === 'tool' && item.provider && item.provider !== titleText) {
      subtitleText = String(item.provider);
    } else if (kind === 'external_agent' && typeof item.progress === 'string' && item.progress.trim()) {
      subtitleText = item.progress.trim();
    }

    if (subtitleText) {
      subtitleEl.textContent = subtitleText;
      subtitleEl.removeAttribute('data-empty');
    } else {
      subtitleEl.textContent = '';
      subtitleEl.setAttribute('data-empty', 'true');
    }

    // Status pill (contains SVG spinner ONLY when status === 'running')
    renderStatusPill(doc, statusPill, status, type, lang);

    // Real elapsed timing + live interval ONLY when running
    updateElapsedDisplay(item, status, kind);
    syncTimer(item, status, kind);

    // Compact source pills bar (staggered domain/favicon tags)
    if (sources.length > 0) {
      renderSourcePillsRow(doc, topSourcesBar, sources, {
        resolveIcon: options.resolveIcon,
        theme: options.theme,
        fetchFn: options.fetchFn,
        sessionId: item.session_id,
      });
    } else {
      topSourcesBar.innerHTML = '';
      topSourcesBar.setAttribute('data-empty', 'true');
    }

    // Body: summary / reasoning text (ONLY visible summary text/blocks; never hidden CoT)
    const reasoningText = kind === 'reasoning' ? extractVisibleSummaryText(item) : '';
    const summaryText = kind !== 'reasoning' && typeof item.summary === 'string' ? item.summary : '';

    if (summaryText) {
      summaryEl.textContent = summaryText;
      summaryEl.removeAttribute('data-empty');
    } else {
      summaryEl.textContent = '';
      summaryEl.setAttribute('data-empty', 'true');
    }

    if (reasoningText) {
      reasoningBodyEl.textContent = reasoningText;
      reasoningBodyEl.removeAttribute('data-empty');
    } else {
      reasoningBodyEl.textContent = '';
      reasoningBodyEl.setAttribute('data-empty', 'true');
    }

    // Body: chain of thought steps
    if (steps.length > 0) {
      stepsListEl.removeAttribute('data-empty');
      renderStepsList(doc, stepsListEl, steps, status, {
        resolveIcon: options.resolveIcon,
        theme: options.theme,
        lang,
        fetchFn: options.fetchFn,
        sessionId: item.session_id,
      });
    } else {
      stepsListEl.innerHTML = '';
      stepsListEl.setAttribute('data-empty', 'true');
    }

    // Body: full expandable sources list
    if (sources.length > 0) {
      sourcesListEl.removeAttribute('data-empty');
      renderSourcesList(doc, sourcesListEl, sources, {
        resolveIcon: options.resolveIcon,
        theme: options.theme,
        fetchFn: options.fetchFn,
        sessionId: item.session_id,
      });
    } else {
      sourcesListEl.innerHTML = '';
      sourcesListEl.setAttribute('data-empty', 'true');
    }

    // Body: Tool/Agent input, output, error (strictly textContent — XSS-safe)
    const fallbackArgs = item.raw_record && typeof item.raw_record === 'object'
      ? (item.raw_record.args !== undefined
        ? item.raw_record.args
        : item.raw_record.call?.function?.arguments)
      : undefined;
    const rawInput = item.input !== undefined
      ? item.input
      : (item.parameters !== undefined
        ? item.parameters
        : (item.args !== undefined ? item.args : fallbackArgs));
    if (rawInput !== undefined && rawInput !== null && rawInput !== '') {
      inputPre.textContent = safeFormatPayload(rawInput);
      inputSection.removeAttribute('data-empty');
    } else {
      inputPre.textContent = '';
      inputSection.setAttribute('data-empty', 'true');
    }

    const fallbackResult = item.raw_record && typeof item.raw_record === 'object'
      ? (item.raw_record.call
        ? item.raw_record.result?.content
        : item.raw_record.result)
      : undefined;
    const rawOutput = item.output !== undefined
      ? item.output
      : (item.result !== undefined ? item.result : fallbackResult);
    if (rawOutput !== undefined && rawOutput !== null && rawOutput !== '') {
      outputPre.textContent = safeFormatPayload(rawOutput);
      outputSection.removeAttribute('data-empty');
    } else {
      outputPre.textContent = '';
      outputSection.setAttribute('data-empty', 'true');
    }

    if (item.error) {
      errorPre.textContent = typeof item.error === 'string' ? item.error : safeFormatPayload(item.error);
      errorSection.removeAttribute('data-empty');
    } else {
      errorPre.textContent = '';
      errorSection.setAttribute('data-empty', 'true');
    }

    // Optional action button (e.g. waiting_user CTA wired via options.onAction)
    actionWrap.innerHTML = '';
    if (typeof options.onAction === 'function' && item.action && typeof item.action === 'object' && item.action.label) {
      const btn = el(doc, 'button', 'act-action-btn', { type: 'button' });
      btn.textContent = String(item.action.label);
      btn.addEventListener('click', () => {
        if (!destroyed) options.onAction(current, item.action);
      });
      actionWrap.append(btn);
      actionWrap.removeAttribute('data-empty');
    } else {
      actionWrap.setAttribute('data-empty', 'true');
    }

    // Determine whether collapsible details exist
    const hasDetails = Boolean(
      summaryText ||
      reasoningText ||
      steps.length > 0 ||
      sources.length > 0 ||
      (rawInput !== undefined && rawInput !== null && rawInput !== '') ||
      (rawOutput !== undefined && rawOutput !== null && rawOutput !== '') ||
      item.error ||
      actionWrap.children.length > 0
    );
    root.setAttribute('data-has-details', hasDetails ? 'true' : 'false');
    syncExpansion(expanded);
  }

  function onTriggerClick() {
    if (destroyed) return;
    syncExpansion(!expanded);
  }

  function onTriggerKeydown(event) {
    if (destroyed) return;
    const key = event?.key;
    if (key === 'Enter' || key === ' ' || key === 'Spacebar') {
      if (typeof event.preventDefault === 'function') event.preventDefault();
      syncExpansion(!expanded);
    }
  }

  trigger.addEventListener('click', onTriggerClick);
  trigger.addEventListener('keydown', onTriggerKeydown);

  render();

  if (container && typeof container.append === 'function') {
    container.append(root);
  }

  return {
    element: root,
    update(nextActivity) {
      if (destroyed) return;
      const prevStatus = normalizeStatus(current.status);
      current = { ...(nextActivity || {}) };
      const nextStatus = normalizeStatus(current.status);
      if (prevStatus === 'running' && nextStatus !== 'running') {
        stopTimer();
      }
      render();
    },
    setExpanded(nextBool) {
      if (destroyed) return;
      syncExpansion(Boolean(nextBool));
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      stopTimer();
      trigger.removeEventListener('click', onTriggerClick);
      trigger.removeEventListener('keydown', onTriggerKeydown);
      root.remove?.();
    },
    getState() {
      const status = normalizeStatus(current.status);
      return {
        activity_id: current.activity_id ?? null,
        type: String(current.type || 'generic'),
        kind: detectComponentKind(current),
        status,
        expanded,
        timerActive: elapsedTimerId !== null,
        destroyed,
      };
    },
  };
}

/**
 * Pure presentation renderer for a live group of activities.
 * Reconciles items in-place by stable identity (preserving expanded state and DOM nodes)
 * and destroys removed cards cleanly with zero timer leaks.
 */
export function renderActivityGroup(activities, container, options = {}) {
  if (options?.presentation === 'chat_working_row') {
    return renderChatWorkingRow(activities, container, options);
  }
  const doc = getDoc(container, options);
  const lang = resolveLang(options.locale, doc);
  const t = COPY[lang] || COPY.zh;

  let destroyed = false;
  const instances = new Map(); // key -> renderActivity handle
  let orderedKeys = [];

  const groupEl = el(doc, 'section', 'act-group', {
    role: 'region',
    'aria-label': options.ariaLabel || t.groupLabel,
    'data-activity-group': 'true',
    'data-count': '0',
    'data-running-count': '0',
  });
  if (options.theme === 'dark' || options.theme === 'light') {
    groupEl.setAttribute('data-theme', options.theme);
  }

  function reconcile(nextList) {
    if (destroyed) return;
    const list = Array.isArray(nextList) ? nextList : [];
    const seenKeys = new Set();
    const nextOrder = [];
    let runningCount = 0;

    for (let i = 0; i < list.length; i += 1) {
      const item = list[i];
      if (!item || typeof item !== 'object') continue;
      let key = stableActivityKey(item, i);
      if (seenKeys.has(key)) {
        // Deduplicate duplicate keys in same update by updating in place
        const existing = instances.get(key);
        if (existing) existing.update(item);
        continue;
      }
      seenKeys.add(key);
      nextOrder.push(key);

      if (normalizeStatus(item.status) === 'running') {
        runningCount += 1;
      }

      if (instances.has(key)) {
        instances.get(key).update(item);
      } else {
        const inst = renderActivity(item, null, {
          ...options,
          document: doc,
        });
        instances.set(key, inst);
        groupEl.append(inst.element);
      }
    }

    // Remove & destroy departed items
    for (const [key, inst] of instances) {
      if (!seenKeys.has(key)) {
        inst.destroy();
        instances.delete(key);
      }
    }

    // Align DOM order only when changed (zero unnecessary reflows)
    for (let i = 0; i < nextOrder.length; i += 1) {
      const targetEl = instances.get(nextOrder[i])?.element;
      const currentAt = groupEl.children?.[i];
      if (targetEl && currentAt !== targetEl) {
        if (currentAt && typeof groupEl.insertBefore === 'function') {
          groupEl.insertBefore(targetEl, currentAt);
        } else {
          groupEl.append(targetEl);
        }
      }
    }

    orderedKeys = nextOrder;
    groupEl.setAttribute('data-count', String(orderedKeys.length));
    groupEl.setAttribute('data-running-count', String(runningCount));
    groupEl.setAttribute('data-has-running', runningCount > 0 ? 'true' : 'false');
  }

  reconcile(activities);

  if (container && typeof container.append === 'function') {
    container.append(groupEl);
  }

  return {
    element: groupEl,
    update(nextActivities) {
      reconcile(nextActivities);
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const inst of instances.values()) {
        inst.destroy();
      }
      instances.clear();
      orderedKeys = [];
      groupEl.remove?.();
    },
    getState() {
      const items = orderedKeys.map(k => ({
        key: k,
        ...instances.get(k).getState(),
      }));
      return {
        count: items.length,
        runningCount: items.filter(i => i.status === 'running').length,
        keys: [...orderedKeys],
        items,
        destroyed,
      };
    },
  };
}

// Track active transition cleanups per element so repeated transitions never stack timers.
const activeCardTransitions = new WeakMap();

const GENUI_PHASE_CLASS = Object.freeze({
  enter: 'act-genui-enter',
  update: 'act-genui-update',
  exit: 'act-genui-exit',
});

/**
 * Applies a smooth GPU-composited transition class for GenUI card insertion or state updates.
 * Never forces synchronous layout, respects prefers-reduced-motion, and cleans up all classes
 * and fallback timers automatically.
 */
export function applyGenuiCardTransition(element, phase = 'enter', options = {}) {
  if (!element || typeof element !== 'object') {
    return () => {};
  }

  // Cancel any prior transition on this element first
  const prior = activeCardTransitions.get(element);
  if (typeof prior === 'function') prior();

  const normalizedPhase = GENUI_PHASE_CLASS[phase] ? phase : 'enter';
  const cls = GENUI_PHASE_CLASS[normalizedPhase];
  const doc = element.ownerDocument || globalThis.document;
  const view = getView(doc);

  // Respect prefers-reduced-motion: no animation class, no timers
  if (prefersReducedMotion(view)) {
    element.removeAttribute?.('data-act-transition');
    return () => {};
  }

  const setTimeoutFn = typeof options.setTimeoutFn === 'function'
    ? options.setTimeoutFn
    : (fn, ms) => view.setTimeout(fn, ms);
  const clearTimeoutFn = typeof options.clearTimeoutFn === 'function'
    ? options.clearTimeoutFn
    : id => view.clearTimeout(id);

  const durationMs = normalizedPhase === 'exit'
    ? MOTION_DEFAULTS.clickMs + 30
    : MOTION_DEFAULTS.fadeInMs + 40;

  let cleaned = false;
  let timerId = null;

  const addClass = name => {
    if (element.classList?.add) {
      element.classList.add(name);
    } else {
      const parts = new Set(String(element.className || '').split(/\s+/).filter(Boolean));
      parts.add(name);
      element.className = [...parts].join(' ');
    }
  };

  const removeClass = name => {
    if (element.classList?.remove) {
      element.classList.remove(name);
    } else {
      const parts = String(element.className || '').split(/\s+/).filter(Boolean).filter(c => c !== name);
      element.className = parts.join(' ');
    }
  };

  const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    if (timerId !== null) {
      clearTimeoutFn(timerId);
      timerId = null;
    }
    element.removeEventListener?.('animationend', onEnd);
    element.removeEventListener?.('transitionend', onEnd);
    removeClass(cls);
    if (element.getAttribute?.('data-act-transition') === normalizedPhase) {
      element.removeAttribute?.('data-act-transition');
    }
    if (activeCardTransitions.get(element) === cleanup) {
      activeCardTransitions.delete(element);
    }
  };

  const onEnd = event => {
    if (!event || !event.target || event.target === element) {
      cleanup();
    }
  };

  addClass(cls);
  element.setAttribute?.('data-act-transition', normalizedPhase);
  element.addEventListener?.('animationend', onEnd);
  element.addEventListener?.('transitionend', onEnd);
  timerId = setTimeoutFn(cleanup, durationMs);

  activeCardTransitions.set(element, cleanup);
  return cleanup;
}
