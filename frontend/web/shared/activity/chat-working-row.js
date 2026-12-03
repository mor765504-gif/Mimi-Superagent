// Mimi Chat Working State — Single-row light-breathing indicator & multi-resource favicon strip.
// Contract: feat/v18-chat-working-state (approved 2026-12-02)
//   - Single working row on left of assistant reply, 13px/20px, zero blue box / shimmer / dev bar.
//   - Anti-flash delay: 180ms (instant replies never flash).
//   - Breathing dots: 3 x 3px dots, 3px gap, 1.55s cycle, 90ms stagger, opacity 0.35 -> 0.85 -> 0.35,
//     ZERO translation / ZERO scale.
//   - Multi-resource favicons on same row: up to 3 x 16px icons, -4px overlap, +N overflow,
//     expandable full sources preserving all links; stable insertion order, domain dedup.
//   - Coalescing & transitions: 80ms batch coalesce, 90ms fade-in, 110ms cross-fade swap (<= 2px shift),
//     <= 100ms collapse after all work settles (sources preserved). Never delays answer streaming.
//   - Favicon resolution: exact hostname from real HTTPS URLs, reuses site-favicon-client.js +
//     resolveIcon + protected backend /api/features/site_icons/resolve; fixed placeholder swapped
//     ONLY after decode succeeds; never fetches third-party URLs from frontend or leaks cookies.
//   - Stop lifecycle: '正在停止' until real cancel receipt -> '已停止', keeping streamed content.
//   - Prefers-reduced-motion: no breathing or displacement; status & Stop remain visible.

import {
  extractDomain,
  extractVisibleSummaryText,
  normalizeSourceItem,
  normalizeStatus,
  resolveLang,
  sanitizeIconSrc,
} from './sanitize.js';
import {
  getCachedSiteFavicon,
  enqueueSiteFaviconResolution,
} from '../icons/site-favicon-client.js';
import { websiteHostname, brandForWebsite } from '../icons/site-identity.js';
import { getTypeIconMarkup } from './spinners.js';

export const CHAT_WORKING_MOTION = Object.freeze({
  showDelayMs: 180,
  coalesceMs: 80,
  fadeInMs: 90,
  swapMs: 110,
  collapseMs: 100,
  breatheMs: 1550,
  dotStaggerMs: 90,
  dotSizePx: 3,
  dotGapPx: 3,
  dotOpacityMin: 0.35,
  dotOpacityMax: 0.85,
  iconSizePx: 16,
  iconOverlapPx: -4,
  maxVisibleIcons: 3,
  maxSwapShiftPx: 2,
});

const KNOWN_SITE_NAMES = Object.freeze({
  'github.com': 'GitHub',
  'www.github.com': 'GitHub',
  'docs.github.com': 'GitHub',
  'google.com': 'Google',
  'www.google.com': 'Google',
  'maps.google.com': 'Google Maps',
  'map.qq.com': '腾讯地图',
  'docs.python.org': 'Python Docs',
  'developer.mozilla.org': 'MDN',
  'stackoverflow.com': 'Stack Overflow',
  'wikipedia.org': 'Wikipedia',
  'en.wikipedia.org': 'Wikipedia',
  'zh.wikipedia.org': '维基百科',
  'arxiv.org': 'arXiv',
  'npmjs.com': 'npm',
  'www.npmjs.com': 'npm',
  'pypi.org': 'PyPI',
  'notion.so': 'Notion',
  'figma.com': 'Figma',
  'huggingface.co': 'Hugging Face',
  'openai.com': 'OpenAI',
  'anthropic.com': 'Anthropic',
  'deepseek.com': 'DeepSeek',
  'feishu.cn': '飞书',
  'cloud.tencent.com': '腾讯云',
});

const COPY = Object.freeze({
  zh: {
    working: '正在处理',
    thinking: '正在思考',
    searching: '正在搜索',
    reading: target => `正在读 ${target}`,
    usingTool: name => `正在调用 ${name}`,
    stopping: '正在停止',
    stopped: '已停止',
    waiting: '等待你确认',
    failed: '执行中断',
    sourcesCount: n => `已参考 ${n} 个来源`,
    sourcesToggle: n => `来源 (${n})`,
    summaryLabel: '公开摘要',
    rowLabel: '助手工作状态',
  },
  en: {
    working: 'Working',
    thinking: 'Thinking',
    searching: 'Searching',
    reading: target => `Reading ${target}`,
    usingTool: name => `Using ${name}`,
    stopping: 'Stopping',
    stopped: 'Stopped',
    waiting: 'Waiting for you',
    failed: 'Interrupted',
    sourcesCount: n => `Referenced ${n} ${n === 1 ? 'source' : 'sources'}`,
    sourcesToggle: n => `Sources (${n})`,
    summaryLabel: 'Public summary',
    rowLabel: 'Assistant working state',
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

function isReducedMotion(view, options) {
  if (typeof options?.reducedMotion === 'boolean') return options.reducedMotion;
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

function displaySiteLabel(host) {
  if (!host) return '';
  if (Object.hasOwn(KNOWN_SITE_NAMES, host)) return KNOWN_SITE_NAMES[host];
  const bare = host.startsWith('www.') ? host.slice(4) : host;
  if (Object.hasOwn(KNOWN_SITE_NAMES, bare)) return KNOWN_SITE_NAMES[bare];
  return bare;
}

function isTrustedBitmapSrc(src) {
  if (typeof src !== 'string' || !src) return false;
  if (/^data:image\/(?:png|webp|x-icon|vnd\.microsoft\.icon|jpeg|gif);base64,/i.test(src)) return true;
  if (/^\/cache\/site-icons\/[a-f0-9]{64}\.png$/i.test(src)) return true;
  if (/^\/web\/assets\/.*\.(?:png|webp|ico|jpg|jpeg)$/i.test(src)) return true;
  return false;
}

function extractActivitySources(activities) {
  const orderedLinks = [];
  const seenLinkKey = new Set();
  const orderedResources = []; // stable first-seen unique host / tool resources
  const resourceMap = new Map();

  for (const item of activities) {
    if (!item || typeof item !== 'object') continue;
    const rawSources = [];
    if (Array.isArray(item.sources)) rawSources.push(...item.sources);
    if (typeof item.url === 'string' && item.url.trim()) {
      rawSources.push({ url: item.url, title: item.title, domain: item.domain });
    }
    if (typeof item.source_url === 'string' && item.source_url.trim()) {
      rawSources.push({ url: item.source_url, title: item.title, domain: item.domain });
    }

    for (const raw of rawSources) {
      const normalized = normalizeSourceItem(raw);
      if (!normalized) continue;
      const url = normalized.url || '';
      const exactHost = url ? websiteHostname(url) : '';
      const host = exactHost || websiteHostname(normalized.domain || '', { domainOnly: true });
      const linkKey = url ? `url:${url}` : `dom:${host || normalized.title}`;
      if (!seenLinkKey.has(linkKey)) {
        seenLinkKey.add(linkKey);
        orderedLinks.push({
          ...normalized,
          host,
          label: displaySiteLabel(host) || normalized.domain || normalized.title,
        });
      }
      if (host) {
        const resKey = `host:${host}`;
        if (!resourceMap.has(resKey)) {
          const rec = {
            key: resKey,
            kind: 'site',
            host,
            label: displaySiteLabel(host) || host,
            url: /^https:\/\//i.test(url) ? url : '',
            ref: normalized.ref,
            favicon_host: normalized.favicon_host || null,
            cached_favicon_url: normalized.cached_favicon_url || null,
          };
          resourceMap.set(resKey, rec);
          orderedResources.push(rec);
        } else {
          const existing = resourceMap.get(resKey);
          if (!existing.url && /^https:\/\//i.test(url)) existing.url = url;
          if (!existing.cached_favicon_url && normalized.cached_favicon_url) {
            existing.cached_favicon_url = normalized.cached_favicon_url;
            existing.favicon_host = normalized.favicon_host;
          }
        }
      }
    }

    // Tools / skills / MCP without a real HTTPS URL: identify by tool/provider name only, NEVER guess a URL.
    const hasRealUrl = rawSources.some(s => {
      const u = typeof s === 'string' ? s : (s?.url || s?.href || '');
      return /^https:\/\//i.test(String(u || '').trim());
    });
    const toolIdentity = item.provider || item.tool_name || item.mcp_server || item.skill_name || '';
    if (!hasRealUrl && toolIdentity && item.type !== 'reasoning' && item.type !== 'generic') {
      const toolKey = `tool:${String(toolIdentity).trim().toLowerCase()}`;
      if (!resourceMap.has(toolKey)) {
        const rec = {
          key: toolKey,
          kind: 'tool',
          host: '',
          toolId: String(toolIdentity).trim(),
          label: String(item.title || toolIdentity).trim(),
          activityType: String(item.type || 'tool'),
        };
        resourceMap.set(toolKey, rec);
        orderedResources.push(rec);
      }
    }
  }

  return { orderedLinks, orderedResources };
}

function deriveWorkingLabel(activities, sessionStatus, orderedResources, lang) {
  const t = COPY[lang] || COPY.zh;
  if (sessionStatus === 'stopping') return { state: 'stopping', text: t.stopping };
  if (sessionStatus === 'stopped' || sessionStatus === 'cancelled') return { state: 'stopped', text: t.stopped };

  const list = Array.isArray(activities) ? activities : [];
  const running = list.filter(a => normalizeStatus(a?.status) === 'running');
  if (running.length > 0) {
    const active = running[running.length - 1];
    const type = String(active.type || 'generic').toLowerCase();
    // Check if the active event has an exact HTTPS URL we are reading
    const activeSources = [];
    if (Array.isArray(active.sources)) activeSources.push(...active.sources);
    if (active.url) activeSources.push({ url: active.url });
    if (active.source_url) activeSources.push({ url: active.source_url });
    let activeHost = '';
    for (const s of activeSources) {
      const u = typeof s === 'string' ? s : (s?.url || s?.href || '');
      const h = websiteHostname(u);
      if (h) { activeHost = h; break; }
    }

    if (type === 'source_read' || (activeHost && type !== 'reasoning' && type !== 'search')) {
      const site = displaySiteLabel(activeHost) || active.title || '';
      return { state: 'running', text: site ? t.reading(site) : t.working };
    }
    if (type === 'search') {
      if (activeHost) return { state: 'running', text: t.reading(displaySiteLabel(activeHost)) };
      return { state: 'running', text: t.searching };
    }
    if (type === 'reasoning') {
      return { state: 'running', text: t.thinking };
    }
    if (type === 'mcp' || type === 'tool' || type === 'skill' || type === 'external_agent' || type === 'memory') {
      const name = active.provider || active.tool_name || active.title || '';
      return { state: 'running', text: name ? t.usingTool(name) : t.working };
    }
    return { state: 'running', text: t.working };
  }

  if (sessionStatus === 'submitting' || sessionStatus === 'running') {
    return { state: 'running', text: t.working };
  }

  const waiting = list.find(a => normalizeStatus(a?.status) === 'waiting_user');
  if (waiting) return { state: 'waiting_user', text: waiting.title || t.waiting };

  const cancelled = list.some(a => normalizeStatus(a?.status) === 'cancelled');
  if (cancelled) return { state: 'stopped', text: t.stopped };

  const failed = list.find(a => normalizeStatus(a?.status) === 'failed');
  if (failed) return { state: 'failed', text: t.failed };

  return { state: 'settled', text: '' };
}

function extractPublicSummaries(activities) {
  const summaries = [];
  for (const item of activities) {
    if (!item || typeof item !== 'object') continue;
    // Strict privacy: ONLY visible public summaries via extractVisibleSummaryText; NEVER private reasoning.
    const text = extractVisibleSummaryText(item);
    if (text) summaries.push({ id: item.activity_id || item.id || '', text });
  }
  return summaries;
}

/**
 * Decode a bitmap URL off-DOM before mounting/swapping so failed loads never replace
 * the fixed neutral placeholder with a broken image icon.
 */
function swapIconAfterDecode(doc, slot, bitmapSrc, host, meta = {}) {
  const view = getView(doc);
  const applyBitmap = () => {
    if (!slot || slot.dataset?.cwrDisposed === 'true') return;
    if (slot.getAttribute?.('data-cwr-bitmap-src') === bitmapSrc) return;
    const img = el(doc, 'img', 'cwr-fav-img', {
      src: bitmapSrc,
      alt: '',
      width: String(CHAT_WORKING_MOTION.iconSizePx),
      height: String(CHAT_WORKING_MOTION.iconSizePx),
      decoding: 'async',
      'aria-hidden': 'true',
      'data-icon-source': meta.source || 'cached_favicon',
      'data-icon-id': host || meta.id || '',
    });
    slot.innerHTML = '';
    slot.append(img);
    slot.setAttribute('data-cwr-bitmap-src', bitmapSrc);
    slot.setAttribute('data-icon-source', meta.source || 'cached_favicon');
    slot.setAttribute('data-cwr-loaded', 'true');
  };

  if (typeof view?.Image === 'function') {
    try {
      const pre = new view.Image();
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        applyBitmap();
      };
      const fail = () => {
        if (settled) return;
        settled = true;
        slot?.setAttribute?.('data-cwr-decode-failed', 'true');
      };
      pre.onload = () => {
        if (typeof pre.decode === 'function') {
          pre.decode().then(done, fail);
        } else {
          done();
        }
      };
      pre.onerror = fail;
      pre.src = bitmapSrc;
      return;
    } catch {
      // Fall through to direct attach in non-browser DOM mocks
    }
  }
  applyBitmap();
}

function renderResourceSlot(doc, slot, res, { resolveIcon, theme, pendingFavicons }) {
  slot.setAttribute('data-resource-key', res.key);
  if (res.host) slot.setAttribute('data-site-favicon-host', res.host);
  slot.setAttribute('title', res.label || res.host || '');

  // Always start with a fixed 16x16 neutral placeholder (zero layout shift).
  const setPlaceholder = (fallbackKind = 'globe') => {
    slot.innerHTML = getTypeIconMarkup(fallbackKind);
    slot.setAttribute('data-icon-source', 'placeholder');
    slot.setAttribute('data-cwr-loaded', 'false');
  };

  if (res.kind === 'site') {
    const clientCached = !res.cached_favicon_url && res.host ? getCachedSiteFavicon(res.host) : null;
    const bitmapCandidate = clientCached?.cached_favicon_url || res.cached_favicon_url || null;

    if (bitmapCandidate && isTrustedBitmapSrc(bitmapCandidate)) {
      if (!slot.getAttribute('data-cwr-bitmap-src')) setPlaceholder('globe');
      swapIconAfterDecode(doc, slot, bitmapCandidate, res.host, { source: 'cached_favicon' });
      return;
    }

    // Check resolveIcon for any trusted bitmap first; if it only has SVG, still prefer protected
    // backend favicon bitmap when a real HTTPS URL is present.
    let resolved = null;
    if (typeof resolveIcon === 'function') {
      try {
        resolved = resolveIcon(
          {
            id: res.host,
            name: res.label,
            kind: 'source',
            domain: res.host,
            url: res.url,
            favicon_host: res.favicon_host,
            cached_favicon_url: res.cached_favicon_url,
          },
          { size: CHAT_WORKING_MOTION.iconSizePx, theme: theme || 'light', allowRemote: false },
        );
      } catch {
        resolved = null;
      }
    }

    const resolvedSrc = typeof resolved === 'object' ? resolved?.src : (typeof resolved === 'string' ? resolved : '');
    if (resolvedSrc && isTrustedBitmapSrc(resolvedSrc)) {
      if (!slot.getAttribute('data-cwr-bitmap-src')) setPlaceholder('globe');
      swapIconAfterDecode(doc, slot, resolvedSrc, res.host, { source: resolved?.source || 'cached_favicon' });
      return;
    }

    // Fixed placeholder first; queue protected same-origin backend favicon fetch (PNG/WebP/ICO).
    setPlaceholder('globe');
    if (res.host && res.url && /^https:\/\//i.test(res.url)) {
      pendingFavicons.push({
        host: res.host,
        source_url: res.url,
        source_ref: res.ref,
        element: slot,
      });
    } else if (resolvedSrc) {
      // No HTTPS URL to fetch a real favicon from; use known brand icon only if non-remote.
      const cleanSrc = sanitizeIconSrc(resolvedSrc);
      if (cleanSrc && Boolean(brandForWebsite(res.host))) {
        const img = el(doc, 'img', 'cwr-fav-img', {
          src: cleanSrc,
          alt: '',
          width: String(CHAT_WORKING_MOTION.iconSizePx),
          height: String(CHAT_WORKING_MOTION.iconSizePx),
          'aria-hidden': 'true',
          'data-icon-source': resolved?.source || 'brand',
        });
        if (resolved?.monochrome) img.setAttribute('data-icon-monochrome', 'true');
        slot.innerHTML = '';
        slot.append(img);
        slot.setAttribute('data-icon-source', resolved?.source || 'brand');
      }
    }
    return;
  }

  // Tool / MCP / Skill without real URL: use known icon from resolveIcon, never guess URL.
  let resolved = null;
  if (typeof resolveIcon === 'function') {
    try {
      resolved = resolveIcon(
        { id: res.toolId, name: res.label, kind: res.activityType || 'tool' },
        { size: CHAT_WORKING_MOTION.iconSizePx, theme: theme || 'light', allowRemote: false },
      );
    } catch {
      resolved = null;
    }
  }
  const cleanSrc = sanitizeIconSrc(typeof resolved === 'object' ? resolved?.src : (typeof resolved === 'string' ? resolved : ''));
  if (cleanSrc) {
    const img = el(doc, 'img', 'cwr-fav-img', {
      src: cleanSrc,
      alt: '',
      width: String(CHAT_WORKING_MOTION.iconSizePx),
      height: String(CHAT_WORKING_MOTION.iconSizePx),
      'aria-hidden': 'true',
      'data-icon-source': resolved?.source || 'brand',
    });
    if (resolved?.monochrome) img.setAttribute('data-icon-monochrome', 'true');
    slot.innerHTML = '';
    slot.append(img);
    slot.setAttribute('data-icon-source', resolved?.source || 'brand');
    slot.setAttribute('data-cwr-loaded', 'true');
  } else {
    setPlaceholder(res.activityType || 'tool');
  }
}

/**
 * Render the single-row ordinary chat working state.
 * Compatible with `renderActivityGroup(activities, container, options)` lifecycle handle.
 */
export function renderChatWorkingRow(initialActivities, container, options = {}) {
  const doc = getDoc(container, options);
  const view = getView(doc);
  const lang = resolveLang(options.locale, doc);
  const t = COPY[lang] || COPY.zh;

  const showDelayMs = Number.isFinite(options.showDelayMs) ? Math.max(0, options.showDelayMs) : CHAT_WORKING_MOTION.showDelayMs;
  const coalesceMs = Number.isFinite(options.coalesceMs) ? Math.max(0, options.coalesceMs) : CHAT_WORKING_MOTION.coalesceMs;
  const collapseMs = Number.isFinite(options.collapseMs) ? Math.max(0, options.collapseMs) : CHAT_WORKING_MOTION.collapseMs;

  const setTimeoutFn = typeof options.setTimeoutFn === 'function'
    ? options.setTimeoutFn
    : (fn, ms) => view.setTimeout(fn, ms);
  const clearTimeoutFn = typeof options.clearTimeoutFn === 'function'
    ? options.clearTimeoutFn
    : id => view.clearTimeout(id);
  const nowFn = typeof options.nowFn === 'function'
    ? options.nowFn
    : () => view?.performance?.now?.() ?? Date.now();

  let destroyed = false;
  let currentActivities = [];
  let currentSessionStatus = options.sessionStatus || 'idle';
  let currentHasBody = Boolean(options.hasVisibleBody);
  let visible = false;
  let activeStartedAt = null;
  let showTimerId = null;
  let coalesceTimerId = null;
  let collapseTimerId = null;
  let pendingPayload = null;
  let lastLabelText = '';
  let lastRenderedKeys = [];
  let sourcesExpanded = false;
  let summaryExpanded = false;
  let stableResourceOrder = []; // preserves insertion order across updates within this turn

  const root = el(doc, 'section', 'cwr-root', {
    role: 'status',
    'aria-live': 'polite',
    'aria-label': options.ariaLabel || t.rowLabel,
    'data-chat-working-row': 'true',
    'data-activity-group': 'true',
    'data-state': 'idle',
    'data-visible': 'false',
    'data-reduced-motion': isReducedMotion(view, options) ? 'true' : 'false',
  });
  if (options.theme === 'dark' || options.theme === 'light') {
    root.setAttribute('data-theme', options.theme);
  }
  root.hidden = true;

  const row = el(doc, 'div', 'cwr-row');

  // 3 x 3px breathing dots (3px gap, 1.55s, 90ms stagger, opacity 0.35->0.85->0.35, zero transform)
  const dotsWrap = el(doc, 'span', 'cwr-dots', { 'aria-hidden': 'true' });
  for (let i = 0; i < 3; i += 1) {
    const dot = el(doc, 'span', 'cwr-dot', { 'data-dot-index': String(i) });
    dotsWrap.append(dot);
  }

  // Primary status label
  const labelWrap = el(doc, 'span', 'cwr-label-wrap');
  const labelEl = el(doc, 'span', 'cwr-label');
  labelWrap.append(labelEl);

  // Up to 3 overlapping 16px favicons + "+N" overflow pill on the SAME row
  const favStrip = el(doc, 'span', 'cwr-favicons', { 'data-count': '0' });
  const favSlots = new Map(); // resourceKey -> slot element

  // Expand toggle (only shown when full sources or public summary exist)
  const expandBtn = el(doc, 'button', 'cwr-expand-btn', {
    type: 'button',
    'aria-expanded': 'false',
    'data-cwr-expand': 'true',
  });
  expandBtn.hidden = true;

  row.append(dotsWrap, labelWrap, favStrip, expandBtn);

  // Expandable drawer (full source links + optional public summary)
  const drawer = el(doc, 'div', 'cwr-drawer', { 'data-cwr-drawer': 'true' });
  drawer.hidden = true;
  const summaryBox = el(doc, 'p', 'cwr-public-summary', { 'data-cwr-summary': 'true' });
  summaryBox.hidden = true;
  const sourcesList = el(doc, 'ul', 'cwr-sources-list', { 'data-cwr-sources-list': 'true' });
  sourcesList.hidden = true;
  drawer.append(summaryBox, sourcesList);

  root.append(row, drawer);

  const onExpandClick = () => {
    if (destroyed) return;
    sourcesExpanded = !sourcesExpanded;
    summaryExpanded = sourcesExpanded;
    expandBtn.setAttribute('aria-expanded', sourcesExpanded ? 'true' : 'false');
    drawer.hidden = !sourcesExpanded;
    root.setAttribute('data-expanded', sourcesExpanded ? 'true' : 'false');
  };
  expandBtn.addEventListener('click', onExpandClick);

  function clearTimer(ref) {
    if (ref !== null) clearTimeoutFn(ref);
    return null;
  }

  function mergeStableResources(nextResources) {
    const byKey = new Map(nextResources.map(r => [r.key, r]));
    const nextOrder = [];
    for (const prev of stableResourceOrder) {
      if (byKey.has(prev.key)) {
        nextOrder.push(byKey.get(prev.key));
        byKey.delete(prev.key);
      } else {
        // Retain previously observed turn sources so links/icons don't vanish mid-turn
        nextOrder.push(prev);
      }
    }
    for (const added of byKey.values()) {
      nextOrder.push(added);
    }
    stableResourceOrder = nextOrder;
    return stableResourceOrder;
  }

  function paintNow(activities, meta = {}) {
    if (destroyed) return;
    currentActivities = Array.isArray(activities) ? activities.filter(Boolean) : [];
    if (meta.sessionStatus !== undefined) currentSessionStatus = meta.sessionStatus;
    if (meta.hasVisibleBody !== undefined) currentHasBody = Boolean(meta.hasVisibleBody);

    const reduced = isReducedMotion(view, options);
    root.setAttribute('data-reduced-motion', reduced ? 'true' : 'false');

    const { orderedLinks, orderedResources } = extractActivitySources(currentActivities);
    const resources = mergeStableResources(orderedResources);
    const derived = deriveWorkingLabel(currentActivities, currentSessionStatus, resources, lang);
    const summaries = extractPublicSummaries(currentActivities);

    const isActiveWork = derived.state === 'running' || derived.state === 'stopping';
    const isTerminalVisible = derived.state === 'stopped' || derived.state === 'waiting_user' || derived.state === 'failed';
    const hasRetainedSources = orderedLinks.length > 0;

    // Anti-flash 180ms guard: never flash for instant turns that complete < 180ms
    if (isActiveWork) {
      collapseTimerId = clearTimer(collapseTimerId);
      if (activeStartedAt === null) activeStartedAt = nowFn();
      const elapsed = nowFn() - activeStartedAt;
      if (!visible && showDelayMs > 0 && elapsed < showDelayMs && derived.state !== 'stopping') {
        if (showTimerId === null) {
          showTimerId = setTimeoutFn(() => {
            showTimerId = null;
            if (!destroyed) paintNow(currentActivities, { sessionStatus: currentSessionStatus, hasVisibleBody: currentHasBody });
          }, Math.max(1, Math.ceil(showDelayMs - elapsed)));
        }
        return;
      }
      visible = true;
      root.hidden = false;
      root.setAttribute('data-visible', 'true');
    } else if (isTerminalVisible) {
      showTimerId = clearTimer(showTimerId);
      collapseTimerId = clearTimer(collapseTimerId);
      visible = true;
      root.hidden = false;
      root.setAttribute('data-visible', 'true');
    } else {
      // All running work finished!
      showTimerId = clearTimer(showTimerId);
      const finishedBeforeDelay = !visible && activeStartedAt !== null && (nowFn() - activeStartedAt) < showDelayMs;
      if (finishedBeforeDelay && !hasRetainedSources) {
        activeStartedAt = null;
        root.hidden = true;
        root.setAttribute('data-visible', 'false');
        root.setAttribute('data-state', 'settled');
        return;
      }

      if (visible && !hasRetainedSources && summaries.length === 0) {
        // Collapse within 100ms when all work finishes and no sources need retention
        root.setAttribute('data-state', 'collapsing');
        dotsWrap.hidden = true;
        if (collapseTimerId === null) {
          collapseTimerId = setTimeoutFn(() => {
            collapseTimerId = null;
            if (destroyed) return;
            visible = false;
            activeStartedAt = null;
            root.hidden = true;
            root.setAttribute('data-visible', 'false');
            root.setAttribute('data-state', 'settled');
          }, Math.min(100, collapseMs));
        }
        return;
      }

      if (hasRetainedSources || summaries.length > 0) {
        visible = true;
        root.hidden = false;
        root.setAttribute('data-visible', 'true');
      } else {
        visible = false;
        root.hidden = true;
        root.setAttribute('data-visible', 'false');
        root.setAttribute('data-state', 'settled');
        return;
      }
    }

    root.setAttribute('data-state', derived.state);
    root.setAttribute('data-count', String(currentActivities.length));
    root.setAttribute('data-running-count', String(currentActivities.filter(a => normalizeStatus(a?.status) === 'running').length));
    root.setAttribute('data-source-count', String(orderedLinks.length));

    // Breathing dots ONLY while actively working (running or stopping)
    dotsWrap.hidden = !isActiveWork;

    // Label text with subtle <= 2px / 110ms cross-fade on swap
    const nextLabel = derived.text || (orderedLinks.length > 0 ? t.sourcesCount(orderedLinks.length) : '');
    if (nextLabel !== lastLabelText) {
      const wasPopulated = Boolean(lastLabelText);
      lastLabelText = nextLabel;
      labelEl.textContent = nextLabel;
      if (!reduced && wasPopulated && nextLabel) {
        labelEl.classList?.remove?.('cwr-swap-in');
        labelEl.classList?.add?.('cwr-swap-in');
      }
    }

    // Render up to 3 overlapping 16px favicons + "+N"
    const visibleRes = resources.slice(0, CHAT_WORKING_MOTION.maxVisibleIcons);
    const overflowCount = Math.max(0, resources.length - CHAT_WORKING_MOTION.maxVisibleIcons);
    const nextKeys = visibleRes.map(r => r.key);
    const pendingFavicons = [];

    favStrip.setAttribute('data-count', String(resources.length));
    const keysChanged = nextKeys.join('|') !== lastRenderedKeys.join('|')
      || Number(favStrip.getAttribute('data-overflow') || '0') !== overflowCount;

    if (keysChanged) {
      // Remove departed slots
      for (const [k, slotNode] of favSlots.entries()) {
        if (!nextKeys.includes(k)) {
          if (slotNode.dataset) slotNode.dataset.cwrDisposed = 'true';
          slotNode.remove?.();
          favSlots.delete(k);
        }
      }
      // Remove existing overflow pill before re-appending in order
      favStrip.querySelector?.('.cwr-fav-overflow')?.remove?.();

      for (let i = 0; i < visibleRes.length; i += 1) {
        const res = visibleRes[i];
        let slot = favSlots.get(res.key);
        const isNew = !slot;
        if (!slot) {
          slot = el(doc, 'span', isNew && !reduced ? 'cwr-fav-slot cwr-fade-in' : 'cwr-fav-slot', {
            'aria-hidden': 'true',
          });
          favSlots.set(res.key, slot);
          renderResourceSlot(doc, slot, res, {
            resolveIcon: options.resolveIcon,
            theme: options.theme,
            pendingFavicons,
          });
        }
        slot.setAttribute('data-slot-index', String(i));
        favStrip.append(slot);
      }

      if (overflowCount > 0) {
        const badge = el(doc, 'span', 'cwr-fav-overflow', {
          'data-overflow-count': String(overflowCount),
        });
        badge.textContent = `+${overflowCount}`;
        favStrip.append(badge);
      }
      favStrip.setAttribute('data-overflow', String(overflowCount));
      lastRenderedKeys = nextKeys;
    }

    if (pendingFavicons.length > 0) {
      enqueueSiteFaviconResolution(pendingFavicons, {
        doc,
        root: favStrip,
        fetchFn: options.fetchFn,
        sessionId: options.sessionId || currentActivities[0]?.session_id,
        preferBitmap: true,
      });
    }

    // Expandable full sources & public summary
    const hasExpandable = orderedLinks.length > 0 || summaries.length > 0;
    expandBtn.hidden = !hasExpandable;
    if (hasExpandable) {
      expandBtn.textContent = orderedLinks.length > 0 ? t.sourcesToggle(orderedLinks.length) : t.summaryLabel;
    }

    if (summaries.length > 0) {
      summaryBox.textContent = summaries.map(s => s.text).join('\n');
      summaryBox.hidden = false;
    } else {
      summaryBox.textContent = '';
      summaryBox.hidden = true;
    }

    if (orderedLinks.length > 0) {
      sourcesList.innerHTML = '';
      for (const link of orderedLinks) {
        const li = el(doc, 'li', 'cwr-source-item', { 'data-domain': link.host || link.domain || '' });
        if (link.url && /^https?:\/\//i.test(link.url)) {
          const a = el(doc, 'a', 'cwr-source-link', {
            href: link.url,
            target: '_blank',
            rel: 'noopener noreferrer',
          });
          a.textContent = link.title && link.title !== link.domain ? `${link.title} · ${link.host || link.domain}` : (link.host || link.domain || link.url);
          li.append(a);
        } else {
          li.textContent = link.title || link.host || link.domain || '';
        }
        sourcesList.append(li);
      }
      sourcesList.hidden = false;
    } else {
      sourcesList.innerHTML = '';
      sourcesList.hidden = true;
    }
  }

  function scheduleUpdate(nextActivities, meta = {}) {
    if (destroyed) return;
    const nextStatus = meta.sessionStatus !== undefined ? meta.sessionStatus : currentSessionStatus;
    const immediate = nextStatus === 'stopping' || nextStatus === 'stopped' || nextStatus === 'cancelled' || coalesceMs <= 0;

    if (immediate) {
      coalesceTimerId = clearTimer(coalesceTimerId);
      pendingPayload = null;
      paintNow(nextActivities, meta);
      return;
    }

    pendingPayload = { activities: nextActivities, meta };
    if (coalesceTimerId === null) {
      coalesceTimerId = setTimeoutFn(() => {
        coalesceTimerId = null;
        if (destroyed || !pendingPayload) return;
        const payload = pendingPayload;
        pendingPayload = null;
        paintNow(payload.activities, payload.meta);
      }, coalesceMs);
    }
  }

  paintNow(initialActivities, {
    sessionStatus: currentSessionStatus,
    hasVisibleBody: currentHasBody,
  });

  if (container && typeof container.append === 'function') {
    container.append(root);
  }

  return {
    element: root,
    update(nextActivities, meta = {}) {
      scheduleUpdate(nextActivities, meta);
    },
    flush() {
      if (destroyed) return;
      if (coalesceTimerId !== null) {
        coalesceTimerId = clearTimer(coalesceTimerId);
      }
      if (pendingPayload) {
        const payload = pendingPayload;
        pendingPayload = null;
        paintNow(payload.activities, payload.meta);
      }
    },
    setExpanded(nextBool) {
      if (destroyed) return;
      sourcesExpanded = Boolean(nextBool);
      summaryExpanded = sourcesExpanded;
      expandBtn.setAttribute('aria-expanded', sourcesExpanded ? 'true' : 'false');
      drawer.hidden = !sourcesExpanded;
      root.setAttribute('data-expanded', sourcesExpanded ? 'true' : 'false');
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      showTimerId = clearTimer(showTimerId);
      coalesceTimerId = clearTimer(coalesceTimerId);
      collapseTimerId = clearTimer(collapseTimerId);
      pendingPayload = null;
      expandBtn.removeEventListener('click', onExpandClick);
      for (const slotNode of favSlots.values()) {
        if (slotNode.dataset) slotNode.dataset.cwrDisposed = 'true';
      }
      favSlots.clear();
      root.remove?.();
    },
    getState() {
      return {
        destroyed,
        visible,
        state: root.getAttribute('data-state') || 'idle',
        label: labelEl.textContent || '',
        count: currentActivities.length,
        runningCount: currentActivities.filter(a => normalizeStatus(a?.status) === 'running').length,
        resourceKeys: stableResourceOrder.map(r => r.key),
        visibleIconCount: Math.min(CHAT_WORKING_MOTION.maxVisibleIcons, stableResourceOrder.length),
        overflowCount: Math.max(0, stableResourceOrder.length - CHAT_WORKING_MOTION.maxVisibleIcons),
        expanded: sourcesExpanded,
        reducedMotion: root.getAttribute('data-reduced-motion') === 'true',
      };
    },
  };
}
