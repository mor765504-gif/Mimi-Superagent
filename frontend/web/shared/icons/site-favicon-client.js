// IC02/IC03: Lazy, deduplicated client-side favicon enrichment for arbitrary search domains.
// Never sends credentials to third parties; only calls same-origin POST /api/features/site_icons/resolve
// when running against an HTTP(S) origin (or explicit fetchFn) and strictly validates responses via safeSiteFavicon.

import { brandForWebsite, safeSiteFavicon, websiteHostname } from './site-identity.js';

const FALLBACK_GLOBE_SRC = '/web/assets/icons/system/globe.svg';
const MAX_BATCH = 16;
const MAX_CLIENT_CACHE = 512;
const RESOLVED_TTL_MS = 60 * 60 * 1000;
const FAILED_TTL_MS = 60 * 1000;

const hostCache = new Map(); // host -> { status, expiresAt, favicon_host?, cached_favicon_url? }
const inflightHosts = new Map(); // host -> { source_url, source_ref, targets: Set<{ element, doc, root }> }
let flushScheduled = false;
let activeFetchFn = null;
let activeSessionId = null;
let cacheGeneration = 0;

function canRunNetworkFetch(fetchFn) {
  if (typeof fetchFn === 'function') return true;
  if (typeof globalThis.fetch !== 'function') return false;
  const origin = globalThis.location?.origin;
  return typeof origin === 'string' && /^https?:/i.test(origin);
}

function resolveFetchFn(fetchFn) {
  if (typeof fetchFn === 'function') return fetchFn;
  return (...args) => globalThis.fetch(...args);
}

export function getCachedSiteFavicon(host) {
  const cleanHost = websiteHostname(host, { domainOnly: true });
  if (!cleanHost) return null;
  const entry = getFreshEntry(cleanHost);
  if (!entry || entry.status !== 'resolved') return null;
  const safe = safeSiteFavicon(entry.cached_favicon_url, cleanHost, entry.favicon_host);
  if (!safe) return null;
  return { favicon_host: entry.favicon_host, cached_favicon_url: safe };
}

export function resetSiteFaviconClientCache() {
  cacheGeneration += 1;
  hostCache.clear();
  inflightHosts.clear();
  flushScheduled = false;
  activeFetchFn = null;
  activeSessionId = null;
}

function getFreshEntry(host) {
  const entry = hostCache.get(host);
  if (entry && entry.expiresAt > Date.now()) return entry;
  hostCache.delete(host);
  return null;
}

function setCachedEntry(host, value) {
  hostCache.delete(host);
  if (hostCache.size >= MAX_CLIENT_CACHE) {
    const oldest = hostCache.keys().next().value;
    if (oldest !== undefined) hostCache.delete(oldest);
  }
  const ttl = value.status === 'resolved' ? RESOLVED_TTL_MS : FAILED_TTL_MS;
  hostCache.set(host, { ...value, expiresAt: Date.now() + ttl });
}

function invalidateImage(host, src) {
  if (hostCache.get(host)?.cached_favicon_url === src) hostCache.delete(host);
}

export function applyFaviconToElement(target, host, resolved) {
  if (!target || !resolved?.cached_favicon_url) return false;
  const safe = safeSiteFavicon(resolved.cached_favicon_url, host, resolved.favicon_host);
  if (!safe) return false;
  const isSlot = target.tagName !== 'IMG' && (target.classList?.contains?.('cwr-fav-slot') || target.getAttribute?.('data-site-favicon-host') === host);
  let img = target.tagName === 'IMG' ? target : target.querySelector?.('img');

  const commitIntoSlot = () => {
    if (target.dataset?.cwrDisposed === 'true') return false;
    if (!img && isSlot && target.ownerDocument?.createElement) {
      img = target.ownerDocument.createElement('img');
      img.className = 'cwr-fav-img';
      img.setAttribute('alt', '');
      img.setAttribute('width', '16');
      img.setAttribute('height', '16');
      img.setAttribute('decoding', 'async');
      img.setAttribute('aria-hidden', 'true');
      target.innerHTML = '';
      target.append(img);
    }
    if (!img) return false;
    if (img.getAttribute?.('src') !== safe) img.setAttribute?.('src', safe);
    img.setAttribute?.('data-icon-id', host);
    img.setAttribute?.('data-icon-source', 'cached_favicon');
    img.setAttribute?.('data-brand-hit', 'true');
    img.setAttribute?.('data-generic-fallback', 'false');
    img.setAttribute?.('data-brand-color', 'true');
    img.removeAttribute?.('data-icon-monochrome');
    if (target !== img) {
      target.setAttribute?.('data-icon-source', 'cached_favicon');
      target.setAttribute?.('data-brand-color', 'true');
      target.setAttribute?.('data-cwr-bitmap-src', safe);
      target.setAttribute?.('data-cwr-loaded', 'true');
      target.removeAttribute?.('data-cwr-decode-failed');
      target.removeAttribute?.('data-icon-monochrome');
    }
    if (typeof img.addEventListener === 'function' && img.dataset?.siteFaviconFallbackBound !== 'true') {
      if (img.dataset) img.dataset.siteFaviconFallbackBound = 'true';
      img.addEventListener('error', () => {
        const failedSrc = img.getAttribute?.('src');
        const failedHost = img.getAttribute?.('data-icon-id');
        if (img.getAttribute?.('data-icon-source') === 'cached_favicon' && failedSrc !== FALLBACK_GLOBE_SRC) {
          invalidateImage(failedHost, failedSrc);
          img.setAttribute('src', FALLBACK_GLOBE_SRC);
          img.setAttribute('data-icon-source', 'system_fallback');
          img.setAttribute('data-brand-hit', 'false');
          img.setAttribute('data-generic-fallback', 'true');
          img.setAttribute('data-brand-color', 'false');
          img.setAttribute('data-icon-monochrome', 'true');
        }
      });
    }
    return true;
  };

  if (!img && !isSlot) return false;

  // Decode off-DOM before replacing a fixed placeholder slot so failed decodes never flash broken images.
  const view = target.ownerDocument?.defaultView || globalThis;
  if (isSlot && typeof view?.Image === 'function') {
    try {
      const pre = new view.Image();
      const decodeFailed = () => {
        invalidateImage(host, safe);
        target.setAttribute?.('data-cwr-decode-failed', 'true');
      };
      pre.onload = () => {
        if (typeof pre.decode === 'function') {
          pre.decode().then(() => { commitIntoSlot(); }, decodeFailed);
        } else {
          commitIntoSlot();
        }
      };
      pre.onerror = decodeFailed;
      pre.src = safe;
      return true;
    } catch {
      return commitIntoSlot();
    }
  }
  return commitIntoSlot();
}

function applyResolvedToWaitingTargets(host, resolved, targets) {
  const seen = new Set();
  for (const entry of targets) {
    if (entry.element && !seen.has(entry.element)) {
      seen.add(entry.element);
      applyFaviconToElement(entry.element, host, resolved);
    }
    const scopeRoot = entry.root || entry.doc;
    if (typeof scopeRoot?.querySelectorAll === 'function') {
      const nodes = scopeRoot.querySelectorAll(`[data-site-favicon-host="${host}"]`);
      for (const node of nodes || []) {
        if (!seen.has(node)) {
          seen.add(node);
          applyFaviconToElement(node, host, resolved);
        }
      }
    }
  }
}

async function flushBatch() {
  flushScheduled = false;
  if (inflightHosts.size === 0) return;
  const generation = cacheGeneration;

  const batchEntries = [...inflightHosts.entries()].slice(0, MAX_BATCH);
  for (const [host] of batchEntries) {
    inflightHosts.delete(host);
  }
  if (inflightHosts.size > 0 && !flushScheduled) {
    flushScheduled = true;
    queueMicrotask(() => { void flushBatch(); });
  }

  const fetchImpl = resolveFetchFn(activeFetchFn);
  const reqItems = batchEntries.map(([, rec]) => ({
    ...(rec.source_ref ? { source_ref: rec.source_ref } : {}),
    source_url: rec.source_url,
  }));

  try {
    const resp = await fetchImpl('/api/features/site_icons/resolve', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-Mimi-CSRF': '1',
      },
      body: JSON.stringify({
        items: reqItems,
        ...(activeSessionId ? { session_id: activeSessionId } : {}),
      }),
    });
    if (generation !== cacheGeneration) return;
    if (!resp || !resp.ok) {
      for (const [host] of batchEntries) setCachedEntry(host, { status: 'failed' });
      return;
    }
    const data = await resp.json().catch(() => null);
    if (generation !== cacheGeneration) return;
    const outItems = Array.isArray(data?.items) ? data.items : [];
    for (let i = 0; i < batchEntries.length; i += 1) {
      const [host, rec] = batchEntries[i];
      const resItem = outItems[i];
      const safe = resItem
        ? safeSiteFavicon(resItem.cached_favicon_url, host, resItem.favicon_host)
        : null;
      if (safe) {
        const resolved = { favicon_host: resItem.favicon_host, cached_favicon_url: safe };
        setCachedEntry(host, { status: 'resolved', ...resolved });
        applyResolvedToWaitingTargets(host, resolved, rec.targets);
      } else {
        setCachedEntry(host, { status: 'failed' });
      }
    }
  } catch {
    if (generation !== cacheGeneration) return;
    for (const [host] of batchEntries) {
      setCachedEntry(host, { status: 'failed' });
    }
  }
}

export function enqueueSiteFaviconResolution(items, { doc, root, fetchFn, sessionId, preferBitmap = false } = {}) {
  if (!Array.isArray(items) || items.length === 0) return false;
  if (!canRunNetworkFetch(fetchFn)) return false;

  if (typeof fetchFn === 'function') activeFetchFn = fetchFn;
  if (typeof sessionId === 'string' && sessionId.trim()) activeSessionId = sessionId.trim();

  let queuedAny = false;
  for (const raw of items) {
    if (!raw || typeof raw !== 'object') continue;
    const url = typeof raw.source_url === 'string' ? raw.source_url : (typeof raw.url === 'string' ? raw.url : '');
    const host = websiteHostname(url) || websiteHostname(raw.host || raw.domain || '', { domainOnly: true });
    if (!host || (!preferBitmap && brandForWebsite(host))) continue;

    const existingSafe = safeSiteFavicon(raw.cached_favicon_url, host, raw.favicon_host);
    if (existingSafe) continue;

    const cached = getFreshEntry(host);
    if (cached?.status === 'resolved') {
      if (raw.element) applyFaviconToElement(raw.element, host, cached);
      else applyResolvedToWaitingTargets(host, cached, [{ doc, root }]);
      continue;
    }
    if (cached?.status === 'failed') continue;
    if (!url || !/^https?:\/\//i.test(url)) continue;

    let entry = inflightHosts.get(host);
    if (!entry) {
      entry = {
        source_url: url,
        source_ref: typeof raw.source_ref === 'string' ? raw.source_ref : undefined,
        targets: new Set(),
      };
      inflightHosts.set(host, entry);
      queuedAny = true;
    }
    entry.targets.add({ element: raw.element || null, doc: doc || null, root: root || null });
  }

  if (queuedAny && !flushScheduled) {
    flushScheduled = true;
    queueMicrotask(() => { void flushBatch(); });
  }
  return queuedAny;
}
