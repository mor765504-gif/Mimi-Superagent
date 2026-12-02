// V18 Maps Routing GenUI Block (`template_id = "map_route"`).
// Zero Node built-ins; safe for browser ES modules, Node, and Bun.
// Fail-closed on WAIT_AUTH / ERROR: NEVER renders fabricated POIs or routes.

import { safeHref } from '../markdown.js';
import { redactSecrets } from '../plain-projector.js';

export const MAP_ROUTE_TEMPLATE_ID = 'map_route';

const SENSITIVE_MAP_QUERY_KEYS = new Set([
  'key', 'api_key', 'apikey', 'token', 'access_token', 'secret', 'signature', 'sig',
]);

export const escapeMapHTML = value =>
  String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));

const e = escapeMapHTML;

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function cleanText(value) {
  if (value === null || value === undefined) return '';
  return redactSecrets(String(value)).trim();
}

export function sanitizeMapUrl(rawUrl) {
  const safe = safeHref(rawUrl);
  if (!safe) return '';
  try {
    const parsed = new URL(safe);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return '';
    parsed.username = '';
    parsed.password = '';
    for (const k of [...parsed.searchParams.keys()]) {
      if (SENSITIVE_MAP_QUERY_KEYS.has(k.toLowerCase())) {
        parsed.searchParams.delete(k);
      }
    }
    return parsed.toString();
  } catch {
    return '';
  }
}

function sanitizePreviewDataUrl(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/i.test(trimmed)) {
    return trimmed;
  }
  return '';
}

function providerLabel(provider, lang = 'zh') {
  if (provider === 'apple_maps') return lang === 'en' ? 'Apple Maps' : 'Apple 地图';
  if (provider === 'tencent_maps') return '腾讯地图';
  if (provider === 'google_maps') return 'Google Maps';
  return cleanText(provider) || '未知地图';
}

function formatDistance(meters) {
  if (typeof meters !== 'number' || !Number.isFinite(meters) || meters < 0) return '';
  if (meters >= 1000) return `${(meters / 1000).toFixed(1)} km`;
  return `${Math.round(meters)} m`;
}

function formatDuration(seconds, lang = 'zh') {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '';
  const mins = Math.round(seconds / 60);
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    const rem = mins % 60;
    return lang === 'en'
      ? (rem ? `${hrs} hr ${rem} min` : `${hrs} hr`)
      : (rem ? `${hrs} 小时 ${rem} 分钟` : `${hrs} 小时`);
  }
  if (mins >= 1) return lang === 'en' ? `${mins} min` : `${mins} 分钟`;
  return lang === 'en' ? `${Math.round(seconds)} s` : `${Math.round(seconds)} 秒`;
}

function resolveLang(opts) {
  const raw = opts?.lang || opts?.locale;
  if (typeof raw === 'string' && raw.trim().toLowerCase().startsWith('en')) return 'en';
  return 'zh';
}

function normalizeMapData(raw, lang = 'zh') {
  const d = isPlainObject(raw) ? raw : {};
  const routedProvider = cleanText(d.routed_provider || d.provider);
  const authState = cleanText(d.auth_state || d.status || 'WAIT_AUTH').toUpperCase();
  const status = cleanText(d.status || authState).toUpperCase();
  const isReady = (authState === 'READY' || authState === 'READY_DIRECT_URL') && status !== 'WAIT_AUTH' && status !== 'ERROR';
  const renderMode = cleanText(d.render_mode) || (
    routedProvider === 'apple_maps' && authState === 'READY_DIRECT_URL'
      ? 'native_mapkit'
      : (authState === 'READY_DIRECT_URL' ? 'direct_url' : '')
  );
  const destination = cleanText(d.destination);
  const query = cleanText(d.query || d.destination);
  const name = cleanText(d.name);
  const address = cleanText(d.address);
  const countryCode = cleanText(d.country_code);
  const lat = typeof d.lat === 'number' && Number.isFinite(d.lat) ? d.lat : null;
  const lng = typeof d.lng === 'number' && Number.isFinite(d.lng) ? d.lng : null;
  const origin = cleanText(d.origin);
  const routingReason = cleanText(d.routing_reason);
  const destinationRegion = cleanText(d.destination_region);
  const resultId = cleanText(d.result_id);
  const errorCode = cleanText(d.error_code);
  const deepLink = sanitizeMapUrl(d.deep_link || d.map_url);
  const mapUrl = sanitizeMapUrl(d.map_url || d.deep_link);
  const embedUrl = sanitizeMapUrl(d.embed_url);
  const previewFrameDataUrl = isReady ? sanitizePreviewDataUrl(d.preview_frame_data_url) : '';

  // Fail-closed: never expose items or route when WAIT_AUTH or ERROR.
  const items = isReady && Array.isArray(d.items)
    ? d.items.filter(isPlainObject).map((item, idx) => ({
        id: cleanText(item.id) || `poi-${idx + 1}`,
        name: cleanText(item.name || item.title) || `POI ${idx + 1}`,
        address: cleanText(item.address),
        category: cleanText(item.category),
        lat: typeof item.lat === 'number' && Number.isFinite(item.lat) ? item.lat : null,
        lng: typeof item.lng === 'number' && Number.isFinite(item.lng) ? item.lng : null,
        distance_m: typeof item.distance_m === 'number' && Number.isFinite(item.distance_m) ? item.distance_m : null,
        rating: typeof item.rating === 'number' && Number.isFinite(item.rating) ? item.rating : null,
        weather: cleanText(item.weather),
        temperature: item.temperature ?? null,
        map_url: sanitizeMapUrl(item.map_url),
      }))
    : [];

  const rawRoute = isReady && isPlainObject(d.route) ? d.route : null;
  const route = rawRoute
    ? {
        origin: cleanText(rawRoute.origin) || origin,
        destination: cleanText(rawRoute.destination) || destination,
        distance_m: typeof rawRoute.distance_m === 'number' && Number.isFinite(rawRoute.distance_m) ? rawRoute.distance_m : null,
        duration_s: typeof rawRoute.duration_s === 'number' && Number.isFinite(rawRoute.duration_s) ? rawRoute.duration_s : null,
        summary: cleanText(rawRoute.summary),
        steps: Array.isArray(rawRoute.steps)
          ? rawRoute.steps.filter(isPlainObject).map((st, idx) => ({
              index: idx + 1,
              instruction: cleanText(st.instruction),
              distance_m: typeof st.distance_m === 'number' && Number.isFinite(st.distance_m) ? st.distance_m : null,
              duration_s: typeof st.duration_s === 'number' && Number.isFinite(st.duration_s) ? st.duration_s : null,
            }))
          : [],
      }
    : null;

  return {
    result_id: resultId,
    routed_provider: routedProvider,
    provider_label: providerLabel(routedProvider, lang),
    routing_reason: routingReason,
    destination_region: destinationRegion,
    auth_state: authState,
    status,
    render_mode: renderMode,
    is_ready: isReady,
    destination,
    query,
    name,
    address,
    country_code: countryCode,
    lat,
    lng,
    origin,
    error_code: errorCode,
    deep_link: deepLink,
    map_url: mapUrl,
    embed_url: embedUrl,
    preview_frame_data_url: previewFrameDataUrl,
    items,
    route,
  };
}

export function renderMapRouteBlock(data, opts = {}) {
  const lang = resolveLang(opts);
  const m = normalizeMapData(data, lang);
  const tone = m.auth_state === 'WAIT_AUTH' ? 'unknown' : (m.auth_state === 'ERROR' ? 'bad' : 'ok');
  const selectedId = cleanText(opts?.selectedId);
  const isNativeAppleMaps = m.routed_provider === 'apple_maps' || m.render_mode === 'native_mapkit';
  const queryText = m.query || m.destination || m.name;
  const panelId = m.result_id || (queryText ? `apple-map-${queryText.replace(/\s+/g, '-').slice(0, 32)}` : 'apple-map-default');

  const summaryBits = [];
  if (m.origin && m.destination) {
    summaryBits.push(`${e(m.origin)} &rarr; ${e(m.destination)}`);
  } else if (m.destination) {
    summaryBits.push(e(m.destination));
  } else if (m.origin) {
    summaryBits.push(e(m.origin));
  }

  const headHtml =
    `<header class="gu-tpl-head">` +
    `<div class="gu-tpl-title-group">` +
    `<strong class="gu-tpl-title">${summaryBits.length ? summaryBits.join(' ') : (lang === 'en' ? 'Map & Route' : '地图与路线')}</strong>` +
    `</div>` +
    `<div class="gu-tpl-row-badges">` +
    `<span class="gu-tpl-pill" data-map-provider="${e(m.routed_provider)}" data-tone="accent">${e(m.provider_label)}</span>` +
    (m.destination_region ? `<code class="gu-tpl-mono-chip" data-map-region="${e(m.destination_region)}">${e(m.destination_region)}</code>` : '') +
    `<span class="gu-tpl-pill" data-map-auth-state="${e(m.auth_state)}" data-tone="${e(tone)}">${e(m.auth_state)}</span>` +
    `</div>` +
    `</header>`;

  const metaHtml =
    `<div class="gu-tpl-row-sub" data-map-meta="true">` +
    (m.routing_reason ? `<span data-map-routing-reason="${e(m.routing_reason)}">${lang === 'en' ? 'Routing' : '路由依据'}: <code>${e(m.routing_reason)}</code></span>` : '') +
    (m.result_id ? `${m.routing_reason ? ' · ' : ''}<code>${e(m.result_id)}</code>` : '') +
    `</div>`;

  let bodyHtml = '';
  let hasViewport = false;
  if (!m.is_ready && m.auth_state === 'WAIT_AUTH') {
    bodyHtml =
      `<div class="gu-tpl-alert" data-tone="warn" role="status" data-map-wait-auth="true">` +
      `<strong>${e('未授权 / 待配置地图 API Key')}</strong>` +
      (m.error_code ? ` · <code>${e(m.error_code)}</code>` : '') +
      `</div>`;
  } else if (!m.is_ready) {
    bodyHtml =
      `<div class="gu-tpl-alert" data-tone="bad" role="status" data-map-error="true">` +
      `<strong>${e(lang === 'en' ? 'Map query unavailable' : '地图服务暂不可用')}</strong>` +
      (m.error_code ? ` · <code>${e(m.error_code)}</code>` : '') +
      `</div>`;
  } else {
    const sections = [];
    const primaryUrl = m.map_url || m.deep_link;
    const shouldRenderDirectViewport = Boolean(
      (primaryUrl || isNativeAppleMaps) && (m.render_mode === 'direct_url' || m.render_mode === 'native_mapkit' || (m.items.length === 0 && !m.route))
    );
    if (shouldRenderDirectViewport) {
      hasViewport = true;
      const altText = m.destination
        ? (lang === 'en' ? `Live map preview for ${m.destination}` : `${m.destination} 实时地图预览`)
        : (lang === 'en' ? 'Live map preview' : '实时地图预览');
      const statusMsg = isNativeAppleMaps
        ? (lang === 'en' ? 'Loading Apple Maps snapshot...' : '正在加载 Apple 地图实时预览...')
        : (lang === 'en' ? 'Loading live map via built-in browser...' : '正在通过内置浏览器加载实时地图...');
      const refreshLabel = lang === 'en' ? 'Refresh map' : '刷新地图';
      const openPanelLabel = lang === 'en' ? 'View in right panel' : '在右栏查看地图';
      const openBrowserLabel = lang === 'en' ? 'Interact in built-in browser' : '在内置浏览器中交互';
      const openExternalLabel = lang === 'en' ? `Open in ${m.provider_label}` : `在${m.provider_label}中打开`;
      const preloaded = Boolean(m.preview_frame_data_url);
      const coordText = m.lat !== null && m.lng !== null ? `${m.lat.toFixed(4)}, ${m.lng.toFixed(4)}` : '';
      const placeMetaText = [m.address, coordText, m.country_code].filter(Boolean).join(' · ');
      const imgTag =
        `<img class="gu-map-preview-img" alt="${e(altText)}" style="width:100%;aspect-ratio:16 / 9;max-height:360px;border-radius:10px;object-fit:contain;background:rgba(15,23,42,0.06);"${preloaded ? ` src="${e(m.preview_frame_data_url)}"` : ' hidden'}>`;
      const mediaHtml = isNativeAppleMaps
        ? `<button type="button" class="gu-map-preview-trigger" data-map-open-panel="true" data-map-panel-id="${e(panelId)}" data-map-query="${e(queryText)}" aria-label="${e(openPanelLabel)}">${imgTag}</button>`
        : imgTag;
      const placeMetaHtml = isNativeAppleMaps
        ? `<div class="gu-tpl-row-sub" data-map-place-meta="true"${placeMetaText ? '' : ' hidden'}>${e(placeMetaText)}</div>`
        : '';
      const primaryActionBtn = isNativeAppleMaps
        ? `<button type="button" class="gu-tpl-btn gu-tpl-btn-primary" data-map-open-panel="true" data-map-panel-id="${e(panelId)}" data-map-query="${e(queryText)}">${e(openPanelLabel)}</button>`
        : `<button type="button" class="gu-tpl-btn" data-map-open-browser="${e(primaryUrl)}">${e(openBrowserLabel)}</button>`;
      const extraViewportAttrs = isNativeAppleMaps
        ? ` data-map-render-mode="${e(m.render_mode || 'native_mapkit')}" data-map-panel-id="${e(panelId)}" data-map-query="${e(queryText)}"`
          + (m.name ? ` data-map-name="${e(m.name)}"` : '')
          + (m.address ? ` data-map-address="${e(m.address)}"` : '')
          + (m.country_code ? ` data-map-country-code="${e(m.country_code)}"` : '')
          + (m.destination_region ? ` data-map-region="${e(m.destination_region)}"` : '')
          + (m.lat !== null && m.lng !== null ? ` data-map-lat="${e(m.lat)}" data-map-lng="${e(m.lng)}"` : '')
          + (primaryUrl ? ` data-map-url="${e(primaryUrl)}"` : '')
        : '';
      sections.push(
        `<div class="gu-map-viewport" data-map-viewport="true" data-map-preview-url="${e(primaryUrl)}" data-map-embed-url="${e(m.embed_url)}" data-map-provider="${e(m.routed_provider)}"${extraViewportAttrs} data-map-state="${preloaded ? 'live' : 'loading'}"${preloaded ? ' data-map-hydrated="true"' : ''} style="display:flex;flex-direction:column;gap:8px;margin-top:8px;">` +
        mediaHtml +
        placeMetaHtml +
        `<div class="gu-map-viewport-status gu-tpl-row-sub" data-map-viewport-status="true" role="status"${preloaded ? ' hidden' : ''}>${e(statusMsg)}</div>` +
        `<div class="gu-map-viewport-actions" style="display:flex;flex-wrap:wrap;gap:8px;">` +
        `<button type="button" class="gu-tpl-btn" data-map-refresh="true">${e(refreshLabel)}</button>` +
        primaryActionBtn +
        (m.deep_link || primaryUrl
          ? `<a class="gu-tpl-btn" href="${e(m.deep_link || primaryUrl)}" target="_blank" rel="noopener noreferrer" data-map-deep-link="true">${e(openExternalLabel)}</a>`
          : '') +
        `</div>` +
        `</div>`
      );
    }

    if (m.route) {
      const distText = formatDistance(m.route.distance_m);
      const durText = formatDuration(m.route.duration_s, lang);
      const stepRows = m.route.steps.map(st => {
        const stepId = `route-step-${st.index}`;
        const stepSelected = selectedId === stepId ? ' aria-pressed="true"' : ' aria-pressed="false"';
        const stepMeta = [formatDistance(st.distance_m), formatDuration(st.duration_s, lang)].filter(Boolean).join(' · ');
        return (
          `<li class="gu-tpl-row" data-map-route-step="${st.index}">` +
          `<button type="button" class="gu-tpl-btn" data-map-select="${e(stepId)}" data-map-kind="route_step" data-map-step="${st.index}"${stepSelected}>` +
          `<span class="gu-tpl-row-main">${st.index}. ${e(st.instruction || (lang === 'en' ? 'Continue' : '沿当前道路行驶'))}</span>` +
          (stepMeta ? ` <code class="gu-tpl-mono-chip">${e(stepMeta)}</code>` : '') +
          `</button>` +
          `</li>`
        );
      }).join('');

      sections.push(
        `<section class="gu-tpl-section" data-map-route="true">` +
        `<div class="gu-tpl-row-badges">` +
        (m.route.summary ? `<span class="gu-tpl-pill">${e(m.route.summary)}</span>` : '') +
        (distText ? `<code class="gu-tpl-mono-chip" data-map-distance>${e(distText)}</code>` : '') +
        (durText ? `<code class="gu-tpl-mono-chip" data-map-duration>${e(durText)}</code>` : '') +
        `</div>` +
        (stepRows ? `<ul class="gu-tpl-list" data-map-steps="true">${stepRows}</ul>` : '') +
        `</section>`
      );
    }

    if (m.items.length > 0) {
      const poiRows = m.items.map(item => {
        const isSelected = selectedId === item.id ? ' aria-pressed="true"' : ' aria-pressed="false"';
        const coords = item.lat !== null && item.lng !== null ? `${item.lat},${item.lng}` : '';
        const dist = formatDistance(item.distance_m);
        return (
          `<li class="gu-tpl-row" data-map-poi-item="${e(item.id)}">` +
          `<button type="button" class="gu-tpl-btn" data-map-select="${e(item.id)}" data-map-kind="poi" data-map-name="${e(item.name)}"` +
          (coords ? ` data-map-coords="${e(coords)}"` : '') +
          `${isSelected}>` +
          `<span class="gu-tpl-row-main">` +
          `<strong>${e(item.name)}</strong>` +
          (item.address ? ` · <span class="gu-tpl-row-sub">${e(item.address)}</span>` : '') +
          `</span>` +
          `<span class="gu-tpl-row-badges">` +
          (item.category ? `<span class="gu-tpl-pill">${e(item.category)}</span>` : '') +
          (dist ? `<code class="gu-tpl-mono-chip">${e(dist)}</code>` : '') +
          (item.rating !== null ? `<code class="gu-tpl-mono-chip">★ ${e(item.rating)}</code>` : '') +
          `</span>` +
          `</button>` +
          (item.map_url
            ? `<a class="gu-tpl-link" href="${e(item.map_url)}" target="_blank" rel="noopener noreferrer">${e(lang === 'en' ? 'Open' : '查看')}</a>`
            : '') +
          `</li>`
        );
      }).join('');
      sections.push(
        `<section class="gu-tpl-section" data-map-pois="true">` +
        `<ul class="gu-tpl-list">${poiRows}</ul>` +
        `</section>`
      );
    }

    if (sections.length === 0) {
      sections.push(
        `<div class="gu-tpl-row-sub" data-map-empty="true">${e(lang === 'en' ? 'No map results returned.' : '暂无匹配的地点或路线结果。')}</div>`
      );
    }
    bodyHtml = sections.join('');
  }

  const footerHtml = !hasViewport && m.deep_link
    ? `<footer class="gu-tpl-actions">` +
      `<a class="gu-tpl-btn" href="${e(m.deep_link)}" target="_blank" rel="noopener noreferrer" data-map-deep-link="true">` +
      `${e(lang === 'en' ? `Open in ${m.provider_label}` : `在${m.provider_label}中打开`)}` +
      `</a>` +
      `</footer>`
    : '';

  return (
    `<article class="gu-tool-card gu-map-card" data-template="${MAP_ROUTE_TEMPLATE_ID}" data-tone="${e(tone)}" data-map-provider="${e(m.routed_provider)}" data-map-auth-state="${e(m.auth_state)}"${m.render_mode ? ` data-map-render-mode="${e(m.render_mode)}"` : ''}${isNativeAppleMaps ? ` data-map-panel-id="${e(panelId)}" data-map-query="${e(queryText)}"` : ''}${m.destination_region ? ` data-map-region="${e(m.destination_region)}"` : ''}${m.country_code ? ` data-map-country-code="${e(m.country_code)}"` : ''}${opts?.session_id ? ` data-session-id="${e(opts.session_id)}"` : ''}>` +
    headHtml +
    metaHtml +
    bodyHtml +
    footerHtml +
    `</article>`
  );
}

export function projectMapRoutePlainText(data, opts = {}) {
  const lang = resolveLang(opts);
  const m = normalizeMapData(data, lang);
  const lines = [];

  lines.push(`[${m.provider_label}] ${m.auth_state}${m.destination_region ? ` (${m.destination_region})` : ''}`);
  if (m.origin && m.destination) {
    lines.push(`${lang === 'en' ? 'Route' : '路线'}: ${m.origin} -> ${m.destination}`);
  } else if (m.destination) {
    lines.push(`${lang === 'en' ? 'Destination' : '目的地'}: ${m.destination}`);
  }
  if (m.routing_reason) {
    lines.push(`routing_reason=${m.routing_reason}`);
  }

  if (!m.is_ready && m.auth_state === 'WAIT_AUTH') {
    lines.push(`未授权 / 待配置地图 API Key${m.error_code ? ` (${m.error_code})` : ''}`);
  } else if (!m.is_ready) {
    lines.push(`error=${m.error_code || 'MAP_UPSTREAM_FAILED'}`);
  } else {
    if (m.route) {
      const distText = formatDistance(m.route.distance_m);
      const durText = formatDuration(m.route.duration_s, lang);
      lines.push(
        `route: ${[m.route.summary, distText, durText].filter(Boolean).join(' · ')}`
      );
      for (const st of m.route.steps) {
        const meta = [formatDistance(st.distance_m), formatDuration(st.duration_s, lang)].filter(Boolean).join(' · ');
        lines.push(`  ${st.index}. ${st.instruction}${meta ? ` (${meta})` : ''}`);
      }
    }
    for (const item of m.items) {
      const coords = item.lat !== null && item.lng !== null ? ` [${item.lat}, ${item.lng}]` : '';
      lines.push(`- ${item.name}${item.address ? ` · ${item.address}` : ''}${coords}`);
    }
  }

  if (m.deep_link) {
    lines.push(`deep_link: ${m.deep_link}`);
  }
  return lines.join('\n');
}
