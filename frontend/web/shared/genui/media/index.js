// VNext16 W08 · Native Media UI (pure vanilla ES leaf module).
// Zero network/search calls on render, zero external UI framework runtime,
// strict host-bound ref verification, fixed aspect-ratio placeholders, XSS-safe by construction.

const DEFAULT_ASPECT_IMAGE = '16 / 10';
const DEFAULT_ASPECT_THUMB = '4 / 3';
const DEFAULT_ASPECT_GALLERY = '4 / 3';
const MIN_ASPECT = 0.25;
const MAX_ASPECT = 4;

const COPY = Object.freeze({
  zh: Object.freeze({
    openLightbox: '查看大图',
    openSources: '查看来源',
    sourceBadgeFallback: '来源',
    sourceLinkLabel: '访问原网页',
    sourcesCount: n => `来源 (${n})`,
    prevSlide: '上一张',
    nextSlide: '下一张',
    carouselRegion: '图片轮播',
    galleryRegion: '图片画廊',
    mediaListRegion: '图文列表',
    imagePlaceholderAlt: '图片不可用',
    degradedUnresolved: '未核验的媒体引用，无法直接展示',
    degradedUnverified: '该媒体引用尚未通过作用域核验',
    degradedUnsafeUrl: '图片地址不符合安全协议，已拦截展示',
    degradedRemoteUnavailable: '远端图片暂不可用，已保留原出处信息',
    degradedLoadError: '图片加载失败，已保留图注与原始出处',
    emptyGallery: '暂无可展示图片',
    emptyMediaList: '暂无可展示内容',
    itemCount: n => `${n} 张图片`,
    listCount: n => `${n} 项`,
    unverifiedTag: '未核验',
    unavailableTag: '不可用',
  }),
  en: Object.freeze({
    openLightbox: 'View full image',
    openSources: 'View sources',
    sourceBadgeFallback: 'Source',
    sourceLinkLabel: 'Open source page',
    sourcesCount: n => `Sources (${n})`,
    prevSlide: 'Previous image',
    nextSlide: 'Next image',
    carouselRegion: 'Image carousel',
    galleryRegion: 'Image gallery',
    mediaListRegion: 'Media list',
    imagePlaceholderAlt: 'Image unavailable',
    degradedUnresolved: 'Unverified media reference cannot be displayed',
    degradedUnverified: 'Media reference did not pass scope verification',
    degradedUnsafeUrl: 'Blocked untrusted media URL protocol',
    degradedRemoteUnavailable: 'Remote image unavailable; source preserved',
    degradedLoadError: 'Image failed to load; caption and source preserved',
    emptyGallery: 'No images available',
    emptyMediaList: 'No media items available',
    itemCount: n => `${n} ${n === 1 ? 'image' : 'images'}`,
    listCount: n => `${n} ${n === 1 ? 'item' : 'items'}`,
    unverifiedTag: 'Unverified',
    unavailableTag: 'Unavailable',
  }),
});

const ICON_EXPAND =
  '<svg class="gu-media-ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 2.5h4v4"/><path d="M6.5 13.5h-4v-4"/><path d="M13.5 2.5L9 7"/><path d="M2.5 13.5L7 9"/></svg>';

const ICON_SOURCE =
  '<svg class="gu-media-ico" viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M2.4 8h11.2"/><path d="M8 2a9.5 9.5 0 0 1 0 12"/><path d="M8 2a9.5 9.5 0 0 0 0 12"/></svg>';

const ICON_EXT =
  '<svg class="gu-media-ico" viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 2.5h4v4"/><path d="M7.5 8.5l6-6"/><path d="M12.5 9.5v3a1 1 0 0 1-1 1h-8a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1h3"/></svg>';

const ICON_BROKEN =
  '<svg class="gu-media-ico gu-media-ico-lg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 16l5-5 4 4 3-3 6 5"/><circle cx="9" cy="9" r="1.4"/><path d="M3 3l18 18"/></svg>';

const ICON_PREV =
  '<svg class="gu-media-ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3.5L5.5 8 10 12.5"/></svg>';

const ICON_NEXT =
  '<svg class="gu-media-ico" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3.5L10.5 8 6 12.5"/></svg>';

const ESC_MAP = Object.freeze({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
});

export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ESC_MAP[ch]);
}

function cleanText(value) {
  if (typeof value !== 'string') return '';
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, '').trim();
}

function getLang(ctx) {
  const raw = cleanText(ctx?.lang || ctx?.locale || ctx?.identity?.lang || '').toLowerCase();
  return raw.startsWith('en') ? 'en' : 'zh';
}

function getCopy(ctx) {
  return COPY[getLang(ctx)] || COPY.zh;
}

function getContextIds(ctx) {
  const session_id = cleanText(
    ctx?.session_id ?? ctx?.identity?.session_id ?? ''
  );
  const message_id = cleanText(
    String(ctx?.message_id ?? ctx?.identity?.message_id ?? '')
  );
  const presentation_key = cleanText(
    String(ctx?.presentation_key ?? ctx?.identity?.presentation_key ?? '')
  );
  return { session_id, message_id, presentation_key };
}

/**
 * Strictly allows only public http: and https: URLs.
 * Rejects javascript:, data:, blob:, file:, vbscript:, relative paths, protocol-relative //,
 * control characters, and malformed URLs.
 */
export function sanitizeMediaUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (!/^https?:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    if (!parsed.hostname) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export function extractDomain(rawUrl) {
  const safe = sanitizeMediaUrl(rawUrl);
  if (!safe) return '';
  try {
    return new URL(safe).hostname.replace(/^www\./i, '');
  } catch {
    return '';
  }
}

function parsePositiveInt(value) {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) {
    return Math.min(10000, Math.max(1, Math.round(value)));
  }
  if (typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value.trim())) {
    const num = Number(value.trim());
    if (Number.isFinite(num) && num > 0) {
      return Math.min(10000, Math.max(1, Math.round(num)));
    }
  }
  return null;
}

/**
 * Parses explicit aspect ratio or width/height into a safe CSS aspect-ratio value
 * plus intrinsic placeholder width/height attributes to prevent layout shift.
 */
export function resolveAspectMetrics({ aspect, width, height, fallbackAspect = DEFAULT_ASPECT_IMAGE } = {}) {
  let w = parsePositiveInt(width);
  let h = parsePositiveInt(height);
  let cssAspect = null;
  let ratio = null;

  if (typeof aspect === 'string' && aspect.trim()) {
    const normalized = aspect.trim();
    const pair = normalized.match(/^(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)$/);
    if (pair) {
      const aw = Number(pair[1]);
      const ah = Number(pair[2]);
      if (Number.isFinite(aw) && Number.isFinite(ah) && aw > 0 && ah > 0) {
        const r = aw / ah;
        if (r >= MIN_ASPECT && r <= MAX_ASPECT) {
          cssAspect = `${aw} / ${ah}`;
          ratio = r;
        }
      }
    } else if (/^\d+(?:\.\d+)?$/.test(normalized)) {
      const r = Number(normalized);
      if (Number.isFinite(r) && r >= MIN_ASPECT && r <= MAX_ASPECT) {
        cssAspect = String(r);
        ratio = r;
      }
    }
  }

  if (!cssAspect && w && h) {
    const rawRatio = w / h;
    const clamped = Math.min(MAX_ASPECT, Math.max(MIN_ASPECT, rawRatio));
    if (Math.abs(clamped - rawRatio) < 0.001) {
      cssAspect = `${w} / ${h}`;
      ratio = rawRatio;
    } else {
      cssAspect = String(Number(clamped.toFixed(3)));
      ratio = clamped;
    }
  }

  if (!cssAspect) {
    cssAspect = fallbackAspect;
    const fallbackMatch = fallbackAspect.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
    ratio = fallbackMatch ? Number(fallbackMatch[1]) / Number(fallbackMatch[2]) : 1.6;
  }

  const intrinsicWidth = w || Math.round(480 * Math.min(2, Math.max(0.5, ratio)));
  const intrinsicHeight = h || Math.max(1, Math.round(intrinsicWidth / ratio));

  return {
    cssAspect,
    width: intrinsicWidth,
    height: intrinsicHeight,
  };
}

function safeResolve(ctx, ref) {
  if (!ref || typeof ref !== 'string' || typeof ctx?.resolveRef !== 'function') return null;
  try {
    const sid = cleanText(ctx?.identity?.session_id || ctx?.scope?.session_id || ctx?.session_id || '');
    const mid = cleanText(ctx?.identity?.message_id || ctx?.scope?.message_id || ctx?.message_id || '');
    const pkey = cleanText(ctx?.identity?.presentation_key || ctx?.scope?.presentation_key || ctx?.presentation_key || '');
    const scope = sid || mid || pkey ? { session_id: sid, message_id: mid, presentation_key: pkey } : undefined;
    const result = scope ? ctx.resolveRef(ref, scope) : ctx.resolveRef(ref);
    return result && typeof result === 'object' ? result : null;
  } catch {
    return null;
  }
}

function isBindingUnverified(binding) {
  if (!binding || typeof binding !== 'object') return true;
  if (binding.verified === false || binding.unverified === true) return true;
  const status = cleanText(binding.status || '').toLowerCase();
  if (['unverified', 'invalid', 'denied', 'cross_scope', 'expired', 'unknown'].includes(status)) {
    return true;
  }
  return false;
}

/**
 * Resolves a media item strictly through ctx.resolveRef(props.ref).
 * Raw model-supplied props.src / props.thumb / props.source_url are NEVER promoted
 * to verified media or verified source URLs without host binding resolution.
 */
export function resolveMediaItem(props = {}, ctx = {}, options = {}) {
  const ref = cleanText(props?.ref || '');
  const preferThumb = Boolean(options.preferThumb);
  const fallbackAspect = options.fallbackAspect || DEFAULT_ASPECT_IMAGE;

  const explicitSourceRef = cleanText(props?.source_ref || '');
  const resolvedSourceBinding = explicitSourceRef ? safeResolve(ctx, explicitSourceRef) : null;
  const verifiedSourceBinding =
    resolvedSourceBinding && !isBindingUnverified(resolvedSourceBinding) ? resolvedSourceBinding : null;

  const binding = ref ? safeResolve(ctx, ref) : null;

  const fallbackCaption = cleanText(props?.caption || '');
  const fallbackTitle = cleanText(props?.title || '');
  const fallbackAlt = cleanText(props?.alt || '');
  const category = cleanText(props?.category || '');

  // Case 1: Missing ref or unresolved via ctx.resolveRef
  if (!ref || !binding) {
    const sourceUrl = verifiedSourceBinding
      ? sanitizeMediaUrl(verifiedSourceBinding.source_url || verifiedSourceBinding.url || '')
      : null;
    const sourceLabel = verifiedSourceBinding
      ? cleanText(verifiedSourceBinding.title || verifiedSourceBinding.source || '') || extractDomain(sourceUrl)
      : '';
    const metrics = resolveAspectMetrics({
      aspect: props?.aspect,
      width: props?.width,
      height: props?.height,
      fallbackAspect,
    });
    return {
      ok: false,
      state: 'unresolved',
      ref,
      src: null,
      thumb: null,
      displaySrc: null,
      alt: fallbackAlt || fallbackTitle || fallbackCaption,
      title: fallbackTitle,
      caption: fallbackCaption,
      source_ref: verifiedSourceBinding ? explicitSourceRef : '',
      source_url: sourceUrl,
      sourceLabel,
      category,
      license: '',
      metrics,
      verifiedRefs: verifiedSourceBinding && explicitSourceRef ? [explicitSourceRef] : [],
    };
  }

  // Case 2: Explicitly unverified / cross-scope / denied ref
  if (isBindingUnverified(binding)) {
    const metrics = resolveAspectMetrics({
      aspect: props?.aspect,
      width: props?.width,
      height: props?.height,
      fallbackAspect,
    });
    return {
      ok: false,
      state: 'unverified',
      ref,
      src: null,
      thumb: null,
      displaySrc: null,
      alt: fallbackAlt || fallbackTitle || fallbackCaption,
      title: fallbackTitle,
      caption: fallbackCaption,
      source_ref: '',
      source_url: null,
      sourceLabel: '',
      category,
      license: '',
      metrics,
      verifiedRefs: [],
    };
  }

  // Verified host binding: all URLs MUST come from the host-bound resolution, never raw props.
  const boundSourceRef = cleanText(binding.source_ref || '') || (verifiedSourceBinding ? explicitSourceRef : '');
  const boundSourceUrl =
    sanitizeMediaUrl(binding.source_url || '') ||
    (verifiedSourceBinding ? sanitizeMediaUrl(verifiedSourceBinding.source_url || verifiedSourceBinding.url || '') : null);

  const sourceDomain = extractDomain(boundSourceUrl || '');
  const sourceLabel =
    cleanText(
      props?.source ||
      binding.source ||
      binding.source_title ||
      (verifiedSourceBinding && verifiedSourceBinding.title) ||
      sourceDomain ||
      binding.provider ||
      ''
    );

  const title = fallbackTitle || cleanText(binding.title || '');
  const caption = fallbackCaption || cleanText(binding.caption || '');
  const alt = fallbackAlt || cleanText(binding.alt || '') || title || caption;
  const resolvedCategory = category || cleanText(binding.visual_category || binding.category || '');
  const license = cleanText(binding.license || '');
  const metrics = resolveAspectMetrics({
    aspect: props?.aspect || binding.aspect,
    width: binding.width ?? props?.width,
    height: binding.height ?? props?.height,
    fallbackAspect,
  });

  const verifiedRefs = [];
  if (ref) verifiedRefs.push(ref);
  if (boundSourceRef && boundSourceRef !== ref) verifiedRefs.push(boundSourceRef);

  const status = cleanText(binding.status || 'active').toLowerCase();
  if (status === 'remote_unavailable') {
    return {
      ok: false,
      state: 'remote-unavailable',
      ref,
      src: null,
      thumb: null,
      displaySrc: null,
      alt,
      title,
      caption,
      source_ref: boundSourceRef,
      source_url: boundSourceUrl,
      sourceLabel,
      category: resolvedCategory,
      license,
      metrics,
      verifiedRefs,
    };
  }

  const rawBoundSrc = binding.image_url ?? binding.src ?? '';
  const rawBoundThumb = binding.thumbnail_url ?? binding.thumb ?? '';

  const safeSrc = sanitizeMediaUrl(rawBoundSrc);
  const safeThumb = sanitizeMediaUrl(rawBoundThumb);

  // If primary bound src was supplied but failed http(s) validation, or neither src nor thumb is valid http(s), degrade honestly.
  if ((cleanText(rawBoundSrc) && !safeSrc) || (!safeSrc && !safeThumb)) {
    return {
      ok: false,
      state: 'unsafe-url',
      ref,
      src: null,
      thumb: null,
      displaySrc: null,
      alt,
      title,
      caption,
      source_ref: boundSourceRef,
      source_url: boundSourceUrl,
      sourceLabel,
      category: resolvedCategory,
      license,
      metrics,
      verifiedRefs,
    };
  }

  const canonicalSrc = safeSrc || safeThumb;
  const canonicalThumb = safeThumb || null;
  const displaySrc = preferThumb ? (canonicalThumb || canonicalSrc) : canonicalSrc;

  return {
    ok: true,
    state: 'verified',
    ref,
    src: canonicalSrc,
    thumb: canonicalThumb,
    displaySrc,
    alt,
    title,
    caption,
    source_ref: boundSourceRef,
    source_url: boundSourceUrl,
    sourceLabel,
    category: resolvedCategory,
    license,
    metrics,
    verifiedRefs,
  };
}

function degradedMessage(state, copy) {
  switch (state) {
    case 'unverified':
      return copy.degradedUnverified;
    case 'unsafe-url':
      return copy.degradedUnsafeUrl;
    case 'remote-unavailable':
      return copy.degradedRemoteUnavailable;
    case 'load-error':
      return copy.degradedLoadError;
    default:
      return copy.degradedUnresolved;
  }
}

function renderKeyAttrs(props, ctx) {
  const parts = [];
  const renderKey = cleanText(props?.renderKey || props?.render_key || '');
  const dataKey = cleanText(props?.key || props?.dataKey || '');
  if (renderKey) {
    parts.push(`data-render-key="${esc(renderKey)}"`);
  } else if (dataKey && (ctx?.identity?.render_prefix || ctx?.mid)) {
    parts.push(`data-render-key="${esc(`${ctx?.identity?.render_prefix || ctx?.mid}:${dataKey}`)}"`);
  }
  if (dataKey) {
    parts.push(`data-k="${esc(dataKey)}"`);
  }
  return parts.length ? ' ' + parts.join(' ') : '';
}

function renderItemDataAttrs(resolved, index) {
  return [
    `data-media-item="true"`,
    `data-media-index="${index}"`,
    `data-media-state="${esc(resolved.state)}"`,
    `data-media-ref="${esc(resolved.ref)}"`,
    `data-media-src="${esc(resolved.src || '')}"`,
    `data-media-thumb="${esc(resolved.thumb || '')}"`,
    `data-media-title="${esc(resolved.title)}"`,
    `data-media-caption="${esc(resolved.caption)}"`,
    `data-media-source-ref="${esc(resolved.source_ref)}"`,
    `data-media-source-url="${esc(resolved.source_url || '')}"`,
  ].join(' ');
}

function renderSourceControls(resolved, copy, { compact = false } = {}) {
  const parts = [];
  const hasVerifiedSource = resolved.verifiedRefs.length > 0;
  const label = resolved.sourceLabel || copy.sourceBadgeFallback;

  if (hasVerifiedSource) {
    const focusRef = resolved.source_ref || resolved.ref;
    const refsJson = JSON.stringify(resolved.verifiedRefs);
    parts.push(
      `<button type="button" class="gu-media-source-btn${compact ? ' is-compact' : ''}" data-media-action="open-sources" data-focus-ref="${esc(focusRef)}" data-source-refs="${esc(refsJson)}" aria-label="${esc(`${copy.openSources}: ${label}`)}">${ICON_SOURCE}<span>${esc(label)}</span></button>`
    );
  }

  if (resolved.source_url) {
    const domain = extractDomain(resolved.source_url) || copy.sourceLinkLabel;
    parts.push(
      `<a class="gu-media-source-link${compact ? ' is-compact' : ''}" href="${esc(resolved.source_url)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(`${copy.sourceLinkLabel}: ${domain}`)}">${ICON_EXT}<span>${esc(compact ? copy.sourceLinkLabel : domain)}</span></a>`
    );
  }

  return parts.join('');
}

function renderMediaFrame(resolved, copy, { compact = false, showExpandBadge = true } = {}) {
  const { cssAspect, width, height } = resolved.metrics;
  const frameStyle = `--media-aspect:${cssAspect};aspect-ratio:${cssAspect}`;

  if (!resolved.ok) {
    const msg = degradedMessage(resolved.state, copy);
    const statusTag = resolved.state === 'remote-unavailable' ? copy.unavailableTag : copy.unverifiedTag;
    return `<div class="gu-media-frame is-degraded" style="${esc(frameStyle)}" data-media-frame="true" data-media-state="${esc(resolved.state)}" role="img" aria-label="${esc(resolved.alt || msg)}"><div class="gu-media-fallback"><span class="gu-media-fallback-icon">${ICON_BROKEN}</span><span class="gu-media-fallback-tag">${esc(statusTag)}</span>${compact ? '' : `<p class="gu-media-fallback-msg">${esc(msg)}</p>`}</div></div>`;
  }

  const triggerLabel = resolved.title || resolved.caption || resolved.alt
    ? `${copy.openLightbox}: ${resolved.title || resolved.caption || resolved.alt}`
    : copy.openLightbox;

  return `<div class="gu-media-frame" style="${esc(frameStyle)}" data-media-frame="true" data-media-state="verified"><button type="button" class="gu-media-trigger" data-media-action="open-media" aria-label="${esc(triggerLabel)}"><img class="gu-media-img" data-media-img="true" src="${esc(resolved.displaySrc)}" alt="${esc(resolved.alt)}" width="${width}" height="${height}" loading="lazy" decoding="async" referrerpolicy="no-referrer">${showExpandBadge ? `<span class="gu-media-expand-badge" aria-hidden="true">${ICON_EXPAND}</span>` : ''}</button><div class="gu-media-error-fallback" data-media-error-slot="true" hidden role="status"><span class="gu-media-fallback-icon">${ICON_BROKEN}</span><span class="gu-media-fallback-tag">${esc(copy.unavailableTag)}</span>${compact ? '' : `<p class="gu-media-fallback-msg">${esc(copy.degradedLoadError)}</p>`}</div></div>`;
}

/**
 * Mode 1: Inline article image.
 * Resolves props.ref via ctx.resolveRef?.(props.ref). Uses full src for inline view
 * (unless props.preferThumb is explicitly true) and always emits full src in mimi:media-open.
 */
export function renderImage(props = {}, ctx = {}) {
  const copy = getCopy(ctx);
  const { session_id, message_id, presentation_key } = getContextIds(ctx);
  const pkeyAttr = presentation_key ? ` data-presentation-key="${esc(presentation_key)}"` : '';
  const rawAlign = cleanText(props?.align || 'inline').toLowerCase();
  const align = ['inline', 'center', 'full'].includes(rawAlign) ? rawAlign : 'inline';

  const resolved = resolveMediaItem(props, ctx, {
    preferThumb: props?.preferThumb === true,
    fallbackAspect: DEFAULT_ASPECT_IMAGE,
  });

  const frameHtml = renderMediaFrame(resolved, copy, {
    compact: false,
    showExpandBadge: true,
  });

  const sourceControls = renderSourceControls(resolved, copy, { compact: false });
  const hasCaptionBlock = Boolean(
    resolved.title || resolved.caption || resolved.license || sourceControls
  );

  const captionHtml = hasCaptionBlock
    ? `<figcaption class="gu-media-caption-bar"><div class="gu-media-caption-text">${resolved.title ? `<strong class="gu-media-title">${esc(resolved.title)}</strong>` : ''}${resolved.caption ? `<span class="gu-media-caption">${esc(resolved.caption)}</span>` : ''}${resolved.license ? `<span class="gu-media-license">${esc(resolved.license)}</span>` : ''}</div>${sourceControls ? `<div class="gu-media-actions">${sourceControls}</div>` : ''}</figcaption>`
    : '';

  const refsJson = JSON.stringify(resolved.verifiedRefs);

  return `<figure class="gu-media gu-media-image gu-media-align-${align}" data-media-kind="image" data-session-id="${esc(session_id)}" data-message-id="${esc(message_id)}"${pkeyAttr} data-media-refs="${esc(refsJson)}" ${renderItemDataAttrs(resolved, 0)}${renderKeyAttrs(props, ctx)}>${frameHtml}${captionHtml}</figure>`;
}

function normalizeCollectionArgs(items, props, ctx) {
  if (!Array.isArray(items) && items && typeof items === 'object' && Array.isArray(items.items)) {
    return {
      list: items.items,
      opts: items,
      context: props && typeof props === 'object' ? props : {},
    };
  }
  return {
    list: Array.isArray(items) ? items : [],
    opts: props && typeof props === 'object' ? props : {},
    context: ctx && typeof ctx === 'object' ? ctx : {},
  };
}

function collectUniqueRefs(resolvedItems) {
  const seen = new Set();
  const out = [];
  for (const item of resolvedItems) {
    for (const ref of item.verifiedRefs) {
      if (ref && !seen.has(ref)) {
        seen.add(ref);
        out.push(ref);
      }
    }
  }
  return out;
}

/**
 * Mode 2: Media list (left image / right text + clear source badge).
 * Prefers thumb for left thumbnail and full src for lightbox full view.
 */
export function renderMediaList(items, props = {}, ctx = {}) {
  const { list, opts, context } = normalizeCollectionArgs(items, props, ctx);
  const copy = getCopy(context);
  const { session_id, message_id, presentation_key } = getContextIds(context);
  const pkeyAttr = presentation_key ? ` data-presentation-key="${esc(presentation_key)}"` : '';
  const title = cleanText(opts.title || '');

  const resolvedItems = list.map(item =>
    resolveMediaItem(item, context, {
      preferThumb: true,
      fallbackAspect: DEFAULT_ASPECT_THUMB,
    })
  );

  const allRefs = collectUniqueRefs(resolvedItems);
  const allRefsJson = JSON.stringify(allRefs);

  const headerSourcesBtn = allRefs.length
    ? `<button type="button" class="gu-media-sources-trigger" data-media-action="open-sources" data-focus-ref="${esc(allRefs[0])}" data-source-refs="${esc(allRefsJson)}" aria-label="${esc(copy.sourcesCount(allRefs.length))}">${ICON_SOURCE}<span>${esc(copy.sourcesCount(allRefs.length))}</span></button>`
    : '';

  const headerHtml =
    title || headerSourcesBtn
      ? `<header class="gu-media-header"><div class="gu-media-header-left">${title ? `<h3 class="gu-media-heading">${esc(title)}</h3>` : ''}${resolvedItems.length ? `<span class="gu-media-count">${esc(copy.listCount(resolvedItems.length))}</span>` : ''}</div>${headerSourcesBtn ? `<div class="gu-media-header-right">${headerSourcesBtn}</div>` : ''}</header>`
      : '';

  if (!resolvedItems.length) {
    return `<section class="gu-media gu-media-list is-empty" data-media-kind="media-list" data-session-id="${esc(session_id)}" data-message-id="${esc(message_id)}"${pkeyAttr} data-media-refs="[]" aria-label="${esc(title || copy.mediaListRegion)}"${renderKeyAttrs(opts, context)}>${headerHtml}<p class="gu-media-empty">${esc(copy.emptyMediaList)}</p></section>`;
  }

  const rowsHtml = resolvedItems
    .map((resolved, index) => {
      const thumbHtml = renderMediaFrame(resolved, copy, {
        compact: true,
        showExpandBadge: false,
      });
      const sourceControls = renderSourceControls(resolved, copy, { compact: true });
      const titleText = resolved.title || resolved.caption || (resolved.ok ? '' : degradedMessage(resolved.state, copy));
      const captionText = resolved.title && resolved.caption ? resolved.caption : (!resolved.ok && resolved.title ? degradedMessage(resolved.state, copy) : '');
      const lightboxBtn = resolved.ok
        ? `<button type="button" class="gu-media-lightbox-btn" data-media-action="open-media" aria-label="${esc(copy.openLightbox)}">${ICON_EXPAND}<span>${esc(copy.openLightbox)}</span></button>`
        : '';

      return `<li class="gu-media-list-item" ${renderItemDataAttrs(resolved, index)}><div class="gu-media-list-thumb">${thumbHtml}</div><div class="gu-media-list-body">${titleText ? `<div class="gu-media-item-title">${esc(titleText)}</div>` : ''}${captionText ? `<p class="gu-media-item-caption">${esc(captionText)}</p>` : ''}<div class="gu-media-item-meta">${resolved.category ? `<span class="gu-media-category-chip">${esc(resolved.category)}</span>` : ''}${sourceControls}${lightboxBtn}</div></div></li>`;
    })
    .join('');

  return `<section class="gu-media gu-media-list" data-media-kind="media-list" data-session-id="${esc(session_id)}" data-message-id="${esc(message_id)}"${pkeyAttr} data-media-refs="${esc(allRefsJson)}" aria-label="${esc(title || copy.mediaListRegion)}"${renderKeyAttrs(opts, context)}>${headerHtml}<ul class="gu-media-list-items" role="list">${rowsHtml}</ul></section>`;
}

/**
 * Mode 3: Grid / Carousel gallery.
 * Prefers thumb for tiles and passes full src + gallery items & index on mimi:media-open.
 */
export function renderGallery(items, props = {}, ctx = {}) {
  const { list, opts, context } = normalizeCollectionArgs(items, props, ctx);
  const copy = getCopy(context);
  const { session_id, message_id, presentation_key } = getContextIds(context);
  const pkeyAttr = presentation_key ? ` data-presentation-key="${esc(presentation_key)}"` : '';

  const rawLayout = cleanText(opts.layout || 'grid').toLowerCase();
  const layout = rawLayout === 'carousel' ? 'carousel' : 'grid';
  const title = cleanText(opts.title || '');
  const parsedCols = parsePositiveInt(opts.cols);
  const cols = parsedCols ? Math.min(4, Math.max(1, parsedCols)) : (list.length === 1 ? 1 : list.length === 2 ? 2 : 3);

  const resolvedItems = list.map(item =>
    resolveMediaItem(item, context, {
      preferThumb: true,
      fallbackAspect: DEFAULT_ASPECT_GALLERY,
    })
  );

  const allRefs = collectUniqueRefs(resolvedItems);
  const allRefsJson = JSON.stringify(allRefs);

  const navBtns =
    layout === 'carousel' && resolvedItems.length > 1
      ? `<div class="gu-media-carousel-nav" role="group" aria-label="${esc(copy.carouselRegion)}"><button type="button" class="gu-media-nav-btn" data-media-action="carousel-prev" aria-label="${esc(copy.prevSlide)}">${ICON_PREV}</button><button type="button" class="gu-media-nav-btn" data-media-action="carousel-next" aria-label="${esc(copy.nextSlide)}">${ICON_NEXT}</button></div>`
      : '';

  const headerSourcesBtn = allRefs.length
    ? `<button type="button" class="gu-media-sources-trigger" data-media-action="open-sources" data-focus-ref="${esc(allRefs[0])}" data-source-refs="${esc(allRefsJson)}" aria-label="${esc(copy.sourcesCount(allRefs.length))}">${ICON_SOURCE}<span>${esc(copy.sourcesCount(allRefs.length))}</span></button>`
    : '';

  const headerHtml =
    title || navBtns || headerSourcesBtn || resolvedItems.length
      ? `<header class="gu-media-header"><div class="gu-media-header-left">${title ? `<h3 class="gu-media-heading">${esc(title)}</h3>` : ''}${resolvedItems.length ? `<span class="gu-media-count">${esc(copy.itemCount(resolvedItems.length))}</span>` : ''}</div><div class="gu-media-header-right">${navBtns}${headerSourcesBtn}</div></header>`
      : '';

  if (!resolvedItems.length) {
    return `<section class="gu-media gu-media-gallery gu-media-gallery-${layout} is-empty" data-media-kind="gallery" data-gallery-layout="${layout}" data-session-id="${esc(session_id)}" data-message-id="${esc(message_id)}"${pkeyAttr} data-media-refs="[]" aria-label="${esc(title || copy.galleryRegion)}"${renderKeyAttrs(opts, context)}>${headerHtml}<p class="gu-media-empty">${esc(copy.emptyGallery)}</p></section>`;
  }

  const cardsHtml = resolvedItems
    .map((resolved, index) => {
      const frameHtml = renderMediaFrame(resolved, copy, {
        compact: true,
        showExpandBadge: true,
      });
      const sourceControls = renderSourceControls(resolved, copy, { compact: true });
      const labelText = resolved.title || resolved.caption;
      const footerHtml =
        labelText || sourceControls || resolved.category
          ? `<figcaption class="gu-media-tile-caption">${labelText ? `<span class="gu-media-tile-title">${esc(labelText)}</span>` : ''}${sourceControls || resolved.category ? `<div class="gu-media-tile-meta">${resolved.category ? `<span class="gu-media-category-chip">${esc(resolved.category)}</span>` : ''}${sourceControls}</div>` : ''}</figcaption>`
          : '';

      return `<figure class="gu-media-tile" ${renderItemDataAttrs(resolved, index)}>${frameHtml}${footerHtml}</figure>`;
    })
    .join('');

  const bodyHtml =
    layout === 'carousel'
      ? `<div class="gu-media-carousel-track" data-media-carousel-track="true" tabindex="0" role="region" aria-label="${esc(title || copy.carouselRegion)}">${cardsHtml}</div>`
      : `<div class="gu-media-grid" style="--media-cols:${cols}">${cardsHtml}</div>`;

  return `<section class="gu-media gu-media-gallery gu-media-gallery-${layout}" data-media-kind="gallery" data-gallery-layout="${layout}" data-session-id="${esc(session_id)}" data-message-id="${esc(message_id)}"${pkeyAttr} data-media-refs="${esc(allRefsJson)}" aria-label="${esc(title || copy.galleryRegion)}"${renderKeyAttrs(opts, context)}>${headerHtml}${bodyHtml}</section>`;
}

function parseRefsAttr(raw) {
  if (!raw || typeof raw !== 'string') return [];
  try {
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return [...new Set(parsed.map(x => cleanText(String(x || ''))).filter(Boolean))];
    }
  } catch {
    // fallback comma-delimited
  }
  return [...new Set(raw.split(',').map(x => cleanText(x)).filter(Boolean))];
}

function readItemPayload(itemEl) {
  if (!itemEl || typeof itemEl.getAttribute !== 'function') return null;
  const ref = cleanText(itemEl.getAttribute('data-media-ref') || '');
  const src = sanitizeMediaUrl(itemEl.getAttribute('data-media-src') || '');
  const thumb = sanitizeMediaUrl(itemEl.getAttribute('data-media-thumb') || '');
  const state = cleanText(itemEl.getAttribute('data-media-state') || '');
  if (state !== 'verified' || !ref || !src) return null;

  return {
    ref,
    src,
    thumb: thumb || null,
    caption: cleanText(itemEl.getAttribute('data-media-caption') || ''),
    title: cleanText(itemEl.getAttribute('data-media-title') || ''),
    source_ref: cleanText(itemEl.getAttribute('data-media-source-ref') || ''),
    source_url: sanitizeMediaUrl(itemEl.getAttribute('data-media-source-url') || '') || '',
  };
}

function dispatchMediaEvent(target, root, eventName, detail, ctx) {
  const doc = target?.ownerDocument || root?.ownerDocument || null;
  const CustomEventCtor = doc?.defaultView?.CustomEvent || globalThis.CustomEvent;
  if (typeof CustomEventCtor === 'function') {
    const ev = new CustomEventCtor(eventName, {
      bubbles: true,
      composed: true,
      cancelable: false,
      detail,
    });
    if (typeof target?.dispatchEvent === 'function') {
      target.dispatchEvent(ev);
    } else if (typeof root?.dispatchEvent === 'function') {
      root.dispatchEvent(ev);
    }
  } else if (typeof root?.dispatchEvent === 'function') {
    root.dispatchEvent({ type: eventName, detail, bubbles: true, composed: true });
  }

  if (typeof ctx?.emit === 'function') {
    ctx.emit(eventName, detail);
  }
}

function applyImageLoadError(imgEl) {
  if (!imgEl) return;
  const frame = imgEl.closest?.('[data-media-frame="true"]');
  const item = imgEl.closest?.('[data-media-item="true"]');
  if (frame?.getAttribute?.('data-media-state') === 'load-error') return;

  // Never swap img.src or call network/search; honestly mark degraded while preserving caption & source link.
  imgEl.hidden = true;
  imgEl.setAttribute?.('aria-hidden', 'true');

  const trigger = frame?.querySelector?.('[data-media-action="open-media"]');
  if (trigger) {
    trigger.hidden = true;
    trigger.disabled = true;
    trigger.setAttribute?.('aria-disabled', 'true');
  }

  const errorSlot = frame?.querySelector?.('[data-media-error-slot="true"]');
  if (errorSlot) {
    errorSlot.hidden = false;
    errorSlot.removeAttribute?.('hidden');
  }

  if (frame) {
    frame.setAttribute?.('data-media-state', 'load-error');
    frame.classList?.add?.('is-degraded', 'is-load-error');
  }

  if (item) {
    item.setAttribute?.('data-media-state', 'load-error');
    item.setAttribute?.('data-media-broken', 'true');
    const itemLightboxBtn = item.querySelector?.('.gu-media-lightbox-btn[data-media-action="open-media"]');
    if (itemLightboxBtn) {
      itemLightboxBtn.disabled = true;
      itemLightboxBtn.setAttribute?.('aria-disabled', 'true');
    }
  }
}

function applyImageLoaded(imgEl) {
  if (!imgEl) return;
  const frame = imgEl.closest?.('[data-media-frame="true"]');
  if (frame && frame.getAttribute?.('data-media-state') === 'verified') {
    frame.setAttribute?.('data-media-loaded', 'true');
    frame.classList?.add?.('is-loaded');
  }
}

function scrollCarousel(container, direction, root) {
  const track = container?.querySelector?.('[data-media-carousel-track="true"]');
  if (!track) return;
  const doc = track.ownerDocument || root?.ownerDocument;
  const reduced = Boolean(doc?.defaultView?.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  const firstTile = track.querySelector?.('.gu-media-tile');
  const step = Math.max(180, (firstTile?.offsetWidth || 240) + 12);
  const delta = direction * step;
  if (typeof track.scrollBy === 'function') {
    track.scrollBy({ left: delta, behavior: reduced ? 'auto' : 'smooth' });
  } else if (typeof track.scrollLeft === 'number') {
    track.scrollLeft = Math.max(0, track.scrollLeft + delta);
  }
}

const boundMediaRoots = new WeakMap();

/**
 * Mode 4 & runtime interaction wiring:
 * Delegates click, keyboard Enter/Space, carousel navigation, and image load/error
 * degradation on `root` without mutating or re-rendering surrounding thread DOM.
 * Returns a cleanup function that removes all registered listeners.
 */
export function bindMediaInteractions(root, ctx = {}) {
  if (!root || typeof root.addEventListener !== 'function') {
    return () => {};
  }

  const priorCleanup = boundMediaRoots.get(root);
  if (typeof priorCleanup === 'function') {
    priorCleanup();
  }

  const contextIds = getContextIds(ctx);

  function resolveIds(container) {
    const domSid = cleanText(container?.getAttribute?.('data-session-id') || '');
    const domMid = cleanText(container?.getAttribute?.('data-message-id') || '');
    const domPkey = cleanText(container?.getAttribute?.('data-presentation-key') || '');
    return {
      session_id: domSid || contextIds.session_id,
      message_id: domMid || contextIds.message_id,
      presentation_key: domPkey || contextIds.presentation_key,
    };
  }

  function activateAction(actionEl) {
    if (!actionEl) return;
    if (actionEl.disabled || actionEl.getAttribute?.('aria-disabled') === 'true') return;

    const action = cleanText(actionEl.getAttribute?.('data-media-action') || '');
    const container = actionEl.closest?.('.gu-media') || root;

    if (action === 'carousel-prev') {
      scrollCarousel(container, -1, root);
      return;
    }
    if (action === 'carousel-next') {
      scrollCarousel(container, 1, root);
      return;
    }

    if (action === 'open-media') {
      const itemEl = actionEl.closest?.('[data-media-item="true"]');
      const clicked = readItemPayload(itemEl);
      if (!clicked) return;

      const allItemEls = container?.querySelectorAll
        ? [...container.querySelectorAll('[data-media-item="true"]')]
        : [itemEl];
      const verifiedItems = [];
      let activeIndex = 0;

      for (const node of allItemEls) {
        const payload = readItemPayload(node);
        if (!payload) continue;
        if (node === itemEl) {
          activeIndex = verifiedItems.length;
        }
        verifiedItems.push(payload);
      }

      if (!verifiedItems.length) {
        verifiedItems.push(clicked);
        activeIndex = 0;
      }

      const { session_id, message_id, presentation_key } = resolveIds(container);
      const detail = {
        ref: clicked.ref,
        src: clicked.src,
        thumb: clicked.thumb,
        caption: clicked.caption,
        title: clicked.title,
        source_ref: clicked.source_ref,
        source_url: clicked.source_url,
        session_id,
        message_id,
        ...(presentation_key ? { presentation_key } : {}),
        items: verifiedItems,
        index: activeIndex,
      };
      dispatchMediaEvent(actionEl, root, 'mimi:media-open', detail, ctx);
      return;
    }

    if (action === 'open-sources') {
      const refsFromBtn = parseRefsAttr(actionEl.getAttribute?.('data-source-refs') || '');
      const refsFromContainer = parseRefsAttr(container?.getAttribute?.('data-media-refs') || '');
      const refs = refsFromBtn.length ? refsFromBtn : refsFromContainer;
      const focus_ref =
        cleanText(actionEl.getAttribute?.('data-focus-ref') || '') || refs[0] || '';
      if (!refs.length && !focus_ref) return;

      const { session_id, message_id, presentation_key } = resolveIds(container);
      const detail = {
        refs: refs.length ? refs : [focus_ref],
        session_id,
        message_id,
        ...(presentation_key ? { presentation_key } : {}),
        focus_ref,
      };
      dispatchMediaEvent(actionEl, root, 'mimi:sources-open', detail, ctx);
    }
  }

  function onClick(event) {
    const actionEl = event?.target?.closest?.('[data-media-action]');
    if (!actionEl) return;
    if (root.contains && !root.contains(actionEl)) return;
    activateAction(actionEl);
  }

  function onKeyDown(event) {
    const key = event?.key;
    if (!key) return;

    const track = event?.target?.closest?.('[data-media-carousel-track="true"]');
    if (track && (key === 'ArrowLeft' || key === 'ArrowRight')) {
      if (root.contains && !root.contains(track)) return;
      event.preventDefault?.();
      const container = track.closest?.('.gu-media') || root;
      scrollCarousel(container, key === 'ArrowRight' ? 1 : -1, root);
      return;
    }

    if (key !== 'Enter' && key !== ' ' && key !== 'Spacebar') return;
    const actionEl = event?.target?.closest?.('[data-media-action]');
    if (!actionEl) return;
    if (root.contains && !root.contains(actionEl)) return;
    event.preventDefault?.();
    activateAction(actionEl);
  }

  function onErrorCapture(event) {
    const target = event?.target;
    if (!target || target.tagName !== 'IMG') return;
    if (target.getAttribute?.('data-media-img') !== 'true') return;
    if (root.contains && !root.contains(target)) return;
    applyImageLoadError(target);
  }

  function onLoadCapture(event) {
    const target = event?.target;
    if (!target || target.tagName !== 'IMG') return;
    if (target.getAttribute?.('data-media-img') !== 'true') return;
    if (root.contains && !root.contains(target)) return;
    applyImageLoaded(target);
  }

  root.addEventListener('click', onClick);
  root.addEventListener('keydown', onKeyDown);
  root.addEventListener('error', onErrorCapture, true);
  root.addEventListener('load', onLoadCapture, true);

  // Reconcile any images that already finished loading or failed prior to binding.
  if (typeof root.querySelectorAll === 'function') {
    for (const img of root.querySelectorAll('img[data-media-img="true"]')) {
      if (img.complete === true && img.naturalWidth === 0) {
        applyImageLoadError(img);
      } else if (img.complete === true && img.naturalWidth > 0) {
        applyImageLoaded(img);
      }
    }
  }

  const cleanup = () => {
    root.removeEventListener('click', onClick);
    root.removeEventListener('keydown', onKeyDown);
    root.removeEventListener('error', onErrorCapture, true);
    root.removeEventListener('load', onLoadCapture, true);
    if (boundMediaRoots.get(root) === cleanup) {
      boundMediaRoots.delete(root);
    }
  };

  boundMediaRoots.set(root, cleanup);
  return cleanup;
}

export default Object.freeze({
  renderImage,
  renderMediaList,
  renderGallery,
  bindMediaInteractions,
  resolveMediaItem,
  sanitizeMediaUrl,
  resolveAspectMetrics,
  extractDomain,
});
