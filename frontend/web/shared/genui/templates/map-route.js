// V18 Maps Routing GenUI Block (`template_id = "map_route"`).
// Zero Node built-ins; safe for browser ES modules, Node, and Bun.
// Fail-closed on WAIT_AUTH / ERROR: NEVER renders fabricated POIs or routes.

import { safeHref } from '../markdown.js';
import { redactSecrets } from '../plain-projector.js';
import { mapRegionLabel } from './apple-maps-client.js';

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
  if (provider === 'amap' || provider === 'amap_maps' || provider === 'gaode_maps') return lang === 'en' ? 'Amap' : '高德地图';
  if (provider === 'tencent_maps') return lang === 'en' ? 'Tencent Maps' : '腾讯地图';
  if (provider === 'google_maps') return 'Google Maps';
  return lang === 'en' ? 'Map service' : '地图服务';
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

function normalizeStep(step, index) {
  const transit = step.transit_details || step.transitDetails || step.transit || {};
  const line = transit.transit_line || transit.transitLine || {};
  const stops = transit.stop_details || transit.stopDetails || {};
  const stopName = stop => cleanText(isPlainObject(stop) ? stop.name || stop.title : stop);
  const duration = step.duration_s ?? step.duration_seconds;
  const count = step.stop_count ?? step.num_stops ?? transit.stop_count ?? transit.stopCount;
  const mode = cleanText(step.mode || step.travel_mode || step.travelMode || step.vehicle_type || step.type || step.kind).toLowerCase();
  const lineName = stopName(step.line_name || step.transit_line || step.line || transit.line_name || line.nameShort || line.name || step.route_name);
  return {
    index: index + 1,
    instruction: cleanText(step.instruction),
    line: lineName,
    from: stopName(step.boarding_stop || step.departure_stop || step.from_stop || transit.departure_stop || stops.departureStop),
    to: stopName(step.alighting_stop || step.arrival_stop || step.to_stop || transit.arrival_stop || stops.arrivalStop),
    count: Number.isInteger(count) && count >= 0 ? count : null,
    distance_m: step.distance_m,
    duration_s: duration,
    transit: ['transit', 'bus', 'subway', 'metro', 'rail', 'train', 'transfer'].includes(mode) || Boolean(lineName || step.transit_details || step.transitDetails || step.transit),
    transfer: step.transfer === true || step.is_transfer === true || mode === 'transfer',
  };
}

function stepCopy(step, lang) {
  const stops = [step.from, step.to].filter(Boolean).join(' → ');
  const count = step.count === null ? '' : (lang === 'en' ? `${step.count} ${step.count === 1 ? 'stop' : 'stops'}` : `${step.count} 站`);
  return {
    title: step.line || step.instruction || (lang === 'en' ? (step.transit ? 'Public transit' : 'Continue') : (step.transit ? '公交地铁' : '继续前行')),
    meta: [stops, count, formatDistance(step.distance_m), formatDuration(step.duration_s, lang)].filter(Boolean).join(' · '),
    transfer: step.transfer ? (lang === 'en' ? 'Transfer' : '换乘') : '',
  };
}

function mapCardLabel(map, lang) {
  if (map.routed_provider === 'apple_maps' || map.render_mode === 'native_mapkit') {
    return lang === 'en' ? 'Native Apple Maps view' : 'Apple 地图原生视图';
  }
  if (map.is_transit) return `${map.provider_label} · ${lang === 'en' ? 'Public transit' : '公交地铁'}`;
  return map.provider_label;
}

function routeSummary(summary, lang) {
  const labels = {
    drive: ['驾车', 'Driving'], driving: ['驾车', 'Driving'],
    walk: ['步行', 'Walking'], walking: ['步行', 'Walking'],
    transit: ['公交地铁', 'Public transit'], public_transit: ['公交地铁', 'Public transit'],
    bicycling: ['骑行', 'Cycling'], bicycle: ['骑行', 'Cycling'],
  };
  const text = cleanText(summary);
  return Object.hasOwn(labels, text.toLowerCase()) ? labels[text.toLowerCase()][lang === 'en' ? 1 : 0] : text;
}

function normalizeMapData(raw, lang = 'zh') {
  const d = isPlainObject(raw) ? raw : {};
  const routedProvider = cleanText(d.routed_provider || d.provider);
  const authState = cleanText(d.auth_state || d.status || 'WAIT_AUTH').toUpperCase();
  const status = cleanText(d.status || authState).toUpperCase();
  const isReady = (authState === 'READY' || authState === 'READY_DIRECT_URL') &&
    !status.startsWith('WAIT_') && !['ERROR', 'FAILED', 'REJECTED', 'UNAVAILABLE', 'UNVERIFIED'].includes(status);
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
  const destinationRegion = cleanText(d.destination_region);
  const resultId = cleanText(d.result_id);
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
  const rawSteps = isReady && [rawRoute?.transit_steps, rawRoute?.steps, rawRoute?.legs, d.transit_steps].find(steps => Array.isArray(steps) && steps.length);
  let previousLine = '';
  const steps = (rawSteps || []).filter(isPlainObject).map((step, index) => {
    const leg = normalizeStep(step, index);
    if (leg.line) {
      leg.transfer ||= Boolean(previousLine && previousLine !== leg.line);
      previousLine = leg.line;
    }
    return leg;
  });
  const route = rawRoute
    ? {
        origin: cleanText(rawRoute.origin) || origin,
        destination: cleanText(rawRoute.destination) || destination,
        distance_m: typeof rawRoute.distance_m === 'number' && Number.isFinite(rawRoute.distance_m) ? rawRoute.distance_m : null,
        duration_s: typeof rawRoute.duration_s === 'number' && Number.isFinite(rawRoute.duration_s) ? rawRoute.duration_s : null,
        summary: routeSummary(rawRoute.summary, lang),
        steps,
      }
    : (steps.length ? { steps } : null);

  return {
    result_id: resultId,
    routed_provider: routedProvider,
    provider_label: providerLabel(routedProvider, lang),
    destination_region: destinationRegion,
    auth_state: authState,
    status,
    render_mode: renderMode,
    is_ready: isReady,
    is_transit: /^(transit|public_transit|bus|subway|metro)$/i.test(d.travel_mode || d.mode || rawRoute?.travel_mode || rawRoute?.mode || rawRoute?.summary || d.query_type || '') || steps.some(step => step.transit),
    destination,
    query,
    name,
    address,
    country_code: countryCode,
    lat,
    lng,
    origin,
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
  const waiting = m.auth_state === 'WAIT_AUTH' || m.status === 'WAIT_AUTH';
  const tone = m.is_ready ? 'ok' : (waiting ? 'unknown' : 'bad');
  const regionLabel = mapRegionLabel(m.destination_region, lang);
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
    `<span class="gu-tpl-pill" data-map-provider="${e(m.routed_provider)}" data-tone="accent">${e(mapCardLabel(m, lang))}</span>` +
    (regionLabel || isNativeAppleMaps ? `<span class="gu-tpl-pill" data-map-region-label="true"${regionLabel ? '' : ' hidden'}>${e(regionLabel)}</span>` : '') +
    `</div>` +
    `</header>`;

  let bodyHtml = '';
  let hasViewport = false;
  if (!m.is_ready && waiting) {
    bodyHtml =
      `<div class="gu-tpl-alert" data-tone="warn" role="status" data-map-wait-auth="true">` +
      `<strong>${e(lang === 'en' ? 'Map service authorization required' : '未授权 / 待配置地图 API Key')}</strong>` +
      `</div>`;
  } else if (!m.is_ready) {
    bodyHtml =
      `<div class="gu-tpl-alert" data-tone="bad" role="status" data-map-error="true">` +
      `<strong>${e(lang === 'en' ? 'Map query unavailable' : '地图服务暂不可用')}</strong>` +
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
        const copy = stepCopy(st, lang);
        return (
          `<li class="gu-tpl-row" data-map-route-step="${st.index}">` +
          `<button type="button" class="gu-tpl-btn" data-map-select="${e(stepId)}" data-map-kind="route_step" data-map-step="${st.index}"${stepSelected}>` +
          `<span class="gu-tpl-row-main">${st.index}. ${e(copy.title)}</span>` +
          (copy.meta ? ` <span class="gu-tpl-row-sub">${e(copy.meta)}</span>` : '') +
          (copy.transfer ? ` <span class="gu-tpl-pill" data-tone="accent" data-map-transfer="true">${e(copy.transfer)}</span>` : '') +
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
    bodyHtml +
    footerHtml +
    `</article>`
  );
}

export function projectMapRoutePlainText(data, opts = {}) {
  const lang = resolveLang(opts);
  const m = normalizeMapData(data, lang);
  const lines = [];

  lines.push([mapCardLabel(m, lang), mapRegionLabel(m.destination_region, lang)].filter(Boolean).join(' · '));
  if (m.origin && m.destination) {
    lines.push(`${lang === 'en' ? 'Route' : '路线'}: ${m.origin} -> ${m.destination}`);
  } else if (m.destination) {
    lines.push(`${lang === 'en' ? 'Destination' : '目的地'}: ${m.destination}`);
  }
  if (!m.is_ready && (m.auth_state === 'WAIT_AUTH' || m.status === 'WAIT_AUTH')) {
    lines.push(lang === 'en' ? 'Map service authorization required' : '未授权 / 待配置地图 API Key');
  } else if (!m.is_ready) {
    lines.push(lang === 'en' ? 'Map query unavailable' : '地图服务暂不可用');
  } else {
    if (m.route) {
      const distText = formatDistance(m.route.distance_m);
      const durText = formatDuration(m.route.duration_s, lang);
      const overview = [m.route.summary, distText, durText].filter(Boolean).join(' · ');
      if (overview) lines.push(overview);
      for (const st of m.route.steps) {
        const copy = stepCopy(st, lang);
        lines.push(`  ${st.index}. ${[copy.title, copy.meta, copy.transfer].filter(Boolean).join(' · ')}`);
      }
    }
    for (const item of m.items) {
      const coords = item.lat !== null && item.lng !== null ? ` [${item.lat}, ${item.lng}]` : '';
      lines.push(`- ${item.name}${item.address ? ` · ${item.address}` : ''}${coords}`);
    }
  }

  if (m.deep_link) {
    lines.push(m.deep_link);
  }
  return lines.join('\n');
}
