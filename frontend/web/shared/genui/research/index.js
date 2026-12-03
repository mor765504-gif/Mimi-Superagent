// VNext16 W11 · Research Interaction Leaf (Inline Citations, Sources Panel, Image Lightbox, Evidence Follow-Up)
// Strictly adheres to SEAM-V16 S2 (Scoped Ref Binding) & S3 (Leaf Renderer & Viewer/Follow-Up Contracts).
// Pure vanilla ES module: zero network calls during render, zero fabricated metadata, strict session/cancel isolation.

import {
  extractDomain,
  resolveLang,
  sanitizeIconSrc,
  sanitizeUrl,
} from '../../activity/sanitize.js';
import { TYPE_ICON_MARKUP } from '../../activity/spinners.js';

export const RESEARCH_EVENTS = Object.freeze({
  MEDIA_OPEN: 'mimi:media-open',
  SOURCES_OPEN: 'mimi:sources-open',
  EVIDENCE_FOLLOWUP: 'mimi:evidence-followup',
  SESSION_CHANGE: 'mimi:session-change',
  RUN_CANCEL: 'mimi:run-cancel',
  RESEARCH_RESET: 'mimi:research-reset',
});

export const READ_DEPTHS = Object.freeze([
  'discovered',
  'snippet',
  'extracted',
  'verified',
]);

const READ_DEPTH_SET = new Set(READ_DEPTHS);
const SCOPED_REF_RE = /^(src|img|evd):([0-9a-f]{12})$/i;

const COPY = Object.freeze({
  zh: {
    sourcesTitle: '参考来源',
    sourcesSummary: n => `参考来源 (${n})`,
    sourcesEmpty: '暂无已核验结论引用',
    candidatesTitle: n => `过程候选来源（非结论证据 · ${n}）`,
    candidatesNote: '以下仅为检索过程候选，未作为最终结论引用。',
    unverifiedNote: n => `${n} 条未核验或跨会话引用已降级显示`,
    unverifiedLabel: '未核验',
    unverifiedTooltip: '该引用未通过当前会话作用域核验',
    candidateLabel: '候选',
    openSource: '查看出处',
    openOriginal: '查看原图',
    previewImage: '查看大图',
    askAboutItem: '追问',
    askWithSelected: n => `基于已选 ${n} 项继续提问`,
    askAboutImage: '围绕此图继续提问',
    clearSelection: '清空',
    selectForFollowup: '选择用于追问',
    selectedForFollowup: '已选用于追问',
    closeLightbox: '关闭图片查看器',
    prevImage: '上一张',
    nextImage: '下一张',
    lightboxLabel: '图片查看器',
    imageUnavailable: '原图暂不可用，已保留原出处与说明',
    previewFallbackNote: '原图加载失败，当前显示缩略图预览',
    remoteUnavailable: '远端暂不可用',
    licensePrefix: '许可',
    providerPrefix: '来源渠道',
    entityPrefix: '实体',
    pagePrefix: '页码',
    depth: {
      verified: '已核验',
      extracted: '已读正文',
      snippet: '仅摘要',
      discovered: '仅发现',
      unknown: '范围未知',
    },
    followupHintEntity: entity => `基于已读材料继续了解「${entity}」，只补充尚未覆盖的缺口`,
    followupHintRefs: n => `基于已选 ${n} 条已读材料继续深入，只检索尚未覆盖的缺口`,
    followupHintImage: title => `结合这张已核验图片「${title}」继续说明细节，只补充尚未覆盖的信息`,
  },
  en: {
    sourcesTitle: 'Sources',
    sourcesSummary: n => `Sources (${n})`,
    sourcesEmpty: 'No verified conclusion citations',
    candidatesTitle: n => `Process candidates (not cited as conclusion · ${n})`,
    candidatesNote: 'Discovered during search only; not treated as verified conclusion citations.',
    unverifiedNote: n => `${n} unverified or out-of-scope reference${n === 1 ? '' : 's'} downgraded`,
    unverifiedLabel: 'Unverified',
    unverifiedTooltip: 'Reference could not be verified in the active session scope',
    candidateLabel: 'Candidate',
    openSource: 'Open source',
    openOriginal: 'Original image',
    previewImage: 'Inspect image',
    askAboutItem: 'Follow up',
    askWithSelected: n => `Follow up with ${n} selected`,
    askAboutImage: 'Ask about this image',
    clearSelection: 'Clear',
    selectForFollowup: 'Select for follow-up',
    selectedForFollowup: 'Selected for follow-up',
    closeLightbox: 'Close image viewer',
    prevImage: 'Previous image',
    nextImage: 'Next image',
    lightboxLabel: 'Image viewer',
    imageUnavailable: 'Original image unavailable; provenance and caption preserved',
    previewFallbackNote: 'Original image failed to load; showing thumbnail preview',
    remoteUnavailable: 'Remote unavailable',
    licensePrefix: 'License',
    providerPrefix: 'Provider',
    entityPrefix: 'Entity',
    pagePrefix: 'Page',
    depth: {
      verified: 'Verified',
      extracted: 'Extracted',
      snippet: 'Snippet',
      discovered: 'Discovered',
      unknown: 'Scope unknown',
    },
    followupHintEntity: entity => `Continue researching "${entity}" using already-read materials and only search remaining gaps`,
    followupHintRefs: n => `Continue using the ${n} selected already-read material${n === 1 ? '' : 's'} and only search remaining gaps`,
    followupHintImage: title => `Continue with details about "${title}" using already-read materials and only search remaining gaps`,
  },
});

const INLINE_ICONS = Object.freeze({
  close: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M18 6 6 18M6 6l12 12"/></svg>`,
  prev: `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m15 18-6-6 6-6"/></svg>`,
  next: `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m9 18 6-6-6-6"/></svg>`,
  spark: `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9Z"/></svg>`,
  image: `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 16-5-5-7 7"/></svg>`,
  check: `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m5 12.5 4.2 4.2L19 7"/></svg>`,
});

let uidSeq = 0;
function nextUid(prefix = 'mimi-res') {
  uidSeq += 1;
  return `${prefix}-${uidSeq}`;
}

export function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
}

function getLang(ctx, doc) {
  const locale = ctx?.locale || ctx?.lang || doc?.documentElement?.lang || 'zh-CN';
  return resolveLang(locale, doc);
}

function getCopy(ctx, doc) {
  return COPY[getLang(ctx, doc)] || COPY.zh;
}

/**
 * Validates canonical S2 scoped ref IDs: src:<12hex>, img:<12hex>, evd:<12hex>.
 */
export function isValidScopedRef(ref) {
  return typeof ref === 'string' && SCOPED_REF_RE.test(ref.trim());
}

export function parseRefKind(ref) {
  if (typeof ref !== 'string') return 'unknown';
  const m = ref.trim().match(SCOPED_REF_RE);
  if (!m) return 'unknown';
  const prefix = m[1].toLowerCase();
  if (prefix === 'img') return 'image';
  if (prefix === 'evd') return 'evidence';
  return 'source';
}

export function normalizeReadDepth(value) {
  if (typeof value !== 'string') return 'unknown';
  const normalized = value.trim().toLowerCase();
  return READ_DEPTH_SET.has(normalized) ? normalized : 'unknown';
}

/**
 * Safe URL for rendered images/thumbnails:
 * - Allows http(s) URLs (strictly via sanitizeUrl)
 * - Allows safe same-origin material preview paths (/api/..., /web/...) and blob: previews
 * - Rejects javascript:, vbscript:, data:text/html, file:, protocol-relative //, and control chars
 */
export function sanitizeMediaUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('//')) return null;
  if (/^blob:/i.test(trimmed)) {
    return /^blob:(?:https?:\/\/|null\/)/i.test(trimmed) ? trimmed : null;
  }
  if ((trimmed.startsWith('/api/') || trimmed.startsWith('/web/')) && !trimmed.includes('..')) {
    return trimmed;
  }
  return sanitizeUrl(trimmed);
}

function extractScope(ctx, props = {}) {
  const identity = ctx?.identity || {};
  const scope = ctx?.scope || {};
  return {
    owner_ref: String(props.owner_ref ?? scope.owner_ref ?? ctx?.owner_ref ?? identity.owner_ref ?? '').trim(),
    profile_id: String(props.profile_id ?? scope.profile_id ?? ctx?.profile_id ?? identity.profile_id ?? '').trim(),
    session_id: String(props.session_id ?? scope.session_id ?? ctx?.session_id ?? identity.session_id ?? '').trim(),
    run_id: String(props.run_id ?? scope.run_id ?? ctx?.run_id ?? identity.run_id ?? '').trim(),
    message_id: String(props.message_id ?? scope.message_id ?? ctx?.message_id ?? identity.message_id ?? '').trim(),
    presentation_key: String(
      props.presentation_key ?? scope.presentation_key ?? ctx?.presentation_key ?? identity.presentation_key ?? ''
    ).trim(),
  };
}

function recordMatchesScope(record, activeScope) {
  if (!record || typeof record !== 'object') return false;
  const recScope = record.scope && typeof record.scope === 'object' ? record.scope : {};
  const recOwner = String(recScope.owner_ref ?? record.owner_ref ?? '').trim();
  const recProfile = String(recScope.profile_id ?? record.profile_id ?? '').trim();
  const recSession = String(recScope.session_id ?? record.session_id ?? '').trim();

  if (activeScope.owner_ref && recOwner && recOwner !== activeScope.owner_ref) return false;
  if (activeScope.profile_id && recProfile && recProfile !== activeScope.profile_id) return false;
  if (activeScope.session_id && recSession && recSession !== activeScope.session_id) return false;
  return true;
}

function isProcessCandidateRecord(record) {
  if (!record || typeof record !== 'object') return false;
  if (record.is_candidate === true || record.process_candidate === true) return true;
  const role = String(record.source_role || record.role || record.tier || record.stage || '').trim().toLowerCase();
  if (role === 'candidate' || role === 'process_candidate' || role === 'process' || role === 'raw_candidate') {
    return true;
  }
  return false;
}

function pickNonEmptyString(...values) {
  for (const v of values) {
    if (typeof v === 'string' && v.trim()) return v.trim();
  }
  return '';
}

/**
 * Resolves a scoped ref via ctx.resolveRef(ref, scope) and enforces:
 * - canonical ref format (src:/img:/evd:<12hex>)
 * - strict scope match (owner_ref, profile_id, session_id)
 * - safe URLs only (https?:// for external source links; safe media URL for images)
 * - zero fabricated favicons, summaries, dates, or page numbers
 */
export function resolveScopedRef(rawRef, ctx = {}, props = {}) {
  const ref = typeof rawRef === 'string' ? rawRef.trim() : '';
  const scope = extractScope(ctx, props);
  const kind = parseRefKind(ref);

  if (!isValidScopedRef(ref)) {
    return {
      ref,
      kind,
      resolved: false,
      verified: false,
      unverified: true,
      reason: 'invalid_ref_format',
      read_depth: 'unknown',
      is_candidate: false,
      status: 'unverified',
    };
  }

  let raw = null;
  if (typeof ctx?.resolveRef === 'function') {
    try {
      raw = ctx.resolveRef(ref, scope);
    } catch {
      raw = null;
    }
  } else if (ctx?.refs && typeof ctx.refs === 'object') {
    raw = ctx.refs instanceof Map ? ctx.refs.get(ref) : ctx.refs[ref];
  }

  if (!raw || typeof raw !== 'object') {
    return {
      ref,
      kind,
      resolved: false,
      verified: false,
      unverified: true,
      reason: 'not_found',
      read_depth: 'unknown',
      is_candidate: false,
      status: 'unverified',
    };
  }

  if (raw.unverified === true || raw.scope_mismatch === true || String(raw.status || '').toLowerCase() === 'unverified') {
    return {
      ref,
      kind,
      resolved: false,
      verified: false,
      unverified: true,
      reason: raw.scope_mismatch ? 'scope_mismatch' : 'unverified',
      read_depth: 'unknown',
      is_candidate: false,
      status: 'unverified',
    };
  }

  if (!recordMatchesScope(raw, scope)) {
    return {
      ref,
      kind,
      resolved: false,
      verified: false,
      unverified: true,
      reason: 'scope_mismatch',
      read_depth: 'unknown',
      is_candidate: false,
      status: 'unverified',
    };
  }

  const sourceUrl = sanitizeUrl(raw.source_url || raw.url || '');
  const imageUrl = sanitizeMediaUrl(raw.image_url || raw.src || '');
  const thumbnailUrl = sanitizeMediaUrl(raw.thumbnail_url || raw.thumb || '');
  const domain = extractDomain(raw.domain || sourceUrl || '');
  const readDepth = normalizeReadDepth(raw.read_depth);
  const candidate = isProcessCandidateRecord(raw) || readDepth === 'discovered';
  const status = String(raw.status || 'active').trim().toLowerCase() === 'remote_unavailable'
    ? 'remote_unavailable'
    : 'active';

  // ONLY preserve fields genuinely observed on the record (NEVER fabricate metadata)
  const title = pickNonEmptyString(raw.title, raw.label, domain);
  const caption = pickNonEmptyString(raw.caption);
  const excerpt = pickNonEmptyString(raw.excerpt, raw.snippet);
  const alt = pickNonEmptyString(raw.alt, caption, title);
  const entity = pickNonEmptyString(raw.entity, raw.entity_hint);
  const provider = pickNonEmptyString(raw.provider);
  const engine = pickNonEmptyString(raw.engine);
  const license = pickNonEmptyString(raw.license);
  const publishedAt = pickNonEmptyString(raw.published_at, raw.date);
  const retrievedAt = pickNonEmptyString(raw.retrieved_at);
  const page = raw.page != null && String(raw.page).trim() !== ''
    ? String(raw.page).trim()
    : pickNonEmptyString(raw.page_label, raw.locator);
  const cachedFaviconUrl = sanitizeIconSrc(raw.cached_favicon_url || '');
  const sourceRef = isValidScopedRef(raw.source_ref) ? raw.source_ref.trim() : '';
  const materialRef = pickNonEmptyString(raw.material_ref);
  const occurrences = Array.isArray(raw.occurrences) ? raw.occurrences : [];

  return {
    ref,
    kind: raw.kind === 'image' || raw.kind === 'evidence' || raw.kind === 'source' ? raw.kind : kind,
    resolved: true,
    verified: !candidate && readDepth === 'verified',
    unverified: false,
    is_candidate: candidate,
    read_depth: readDepth,
    status,
    title,
    domain,
    source_url: sourceUrl,
    source_ref: sourceRef,
    image_url: imageUrl,
    thumbnail_url: thumbnailUrl,
    caption,
    excerpt,
    alt,
    entity,
    provider,
    engine,
    license,
    published_at: publishedAt,
    retrieved_at: retrievedAt,
    page,
    cached_favicon_url: cachedFaviconUrl,
    material_ref: materialRef,
    occurrences,
    width: Number.isFinite(Number(raw.width)) && Number(raw.width) > 0 ? Number(raw.width) : null,
    height: Number.isFinite(Number(raw.height)) && Number(raw.height) > 0 ? Number(raw.height) : null,
    session_id: String(raw.scope?.session_id ?? raw.session_id ?? scope.session_id ?? '').trim(),
    message_id: String(raw.scope?.message_id ?? raw.message_id ?? scope.message_id ?? '').trim(),
    presentation_key: String(raw.scope?.presentation_key ?? raw.presentation_key ?? scope.presentation_key ?? '').trim(),
  };
}

function parseRefList(input) {
  if (!input) return [];
  const rawList = Array.isArray(input)
    ? input
    : typeof input === 'string'
      ? input.split(/[\s,|;]+/)
      : [];
  const seen = new Set();
  const out = [];
  for (const item of rawList) {
    const val = typeof item === 'string'
      ? item.trim()
      : (item && typeof item === 'object' && typeof item.ref === 'string' ? item.ref.trim() : '');
    if (!val || seen.has(val)) continue;
    seen.add(val);
    out.push(val);
  }
  return out;
}

function renderFaviconSlotHtml(record) {
  // NEVER fabricate favicons. Only render an explicit validated cached_favicon_url;
  // otherwise render the neutral local globe glyph from VNext15 activity spinners.
  if (record.cached_favicon_url) {
    return `<span class="mimi-research-favicon" data-icon-source="cached_favicon" aria-hidden="true"><img src="${esc(record.cached_favicon_url)}" alt="" width="14" height="14" loading="lazy" decoding="async"></span>`;
  }
  return `<span class="mimi-research-favicon" data-icon-source="system_fallback" aria-hidden="true">${TYPE_ICON_MARKUP.globe}</span>`;
}

function buildRenderAttrs(props, ctx) {
  const parts = [];
  const prefix = ctx?.identity?.render_prefix || ctx?.mid || '';
  const k = props?.k || props?.key || '';
  const renderKey = props?.render_key || (prefix && k ? `${prefix}:${k}` : '');
  if (renderKey) parts.push(`data-render-key="${esc(renderKey)}"`);
  if (k) parts.push(`data-k="${esc(k)}"`);
  return parts.length ? ' ' + parts.join(' ') : '';
}

function buildFollowupHint(records, entity, copy) {
  const cleanEntity = pickNonEmptyString(entity, records.find(r => r?.entity)?.entity);
  if (cleanEntity) {
    return copy.followupHintEntity(cleanEntity);
  }
  if (records.length === 1 && records[0]?.kind === 'image' && records[0]?.title) {
    return copy.followupHintImage(records[0].title);
  }
  return copy.followupHintRefs(Math.max(1, records.length));
}

/**
 * S3 Export 1: Inline Citation Badge
 * Resolves scoped src:/evd:/img: refs via ctx.resolveRef(ref).
 * Unresolved, malformed, or cross-scope refs NEVER render as verified citations.
 * Raw process candidates NEVER masquerade as verified conclusion citations.
 */
export function renderInlineCite(props = {}, ctx = {}) {
  const copy = getCopy(ctx);
  const scope = extractScope(ctx, props);
  const ref = typeof props?.ref === 'string' ? props.ref.trim() : '';
  const resolved = resolveScopedRef(ref, ctx, props);
  const renderAttrs = buildRenderAttrs(props, ctx);

  if (!resolved.resolved) {
    const label = pickNonEmptyString(props?.label, copy.unverifiedLabel);
    return `<span class="mimi-cite mimi-cite--unverified" data-research-cite="unverified" data-ref="${esc(ref)}" data-cite-status="unverified" data-read-depth="unknown" data-unverified-reason="${esc(resolved.reason || 'unverified')}" title="${esc(copy.unverifiedTooltip)}"${renderAttrs}><span class="mimi-cite-text">${esc(label)}</span></span>`;
  }

  const depth = resolved.read_depth;
  const depthText = copy.depth[depth] || copy.depth.unknown;
  const label = pickNonEmptyString(
    props?.label,
    props?.index != null ? String(props.index) : '',
    resolved.domain,
    resolved.title,
    resolved.ref,
  );
  const tooltipParts = [resolved.title || resolved.domain || resolved.ref, depthText];
  if (resolved.is_candidate) tooltipParts.push(copy.candidateLabel);
  const tooltip = tooltipParts.filter(Boolean).join(' · ');

  const siblingRefs = parseRefList(props?.refs);
  const refsAttr = siblingRefs.length ? siblingRefs.join(',') : resolved.ref;
  const cls = resolved.is_candidate ? 'mimi-cite mimi-cite--candidate' : 'mimi-cite mimi-cite--resolved';
  const citeMode = resolved.is_candidate ? 'candidate' : 'resolved';
  const citeStatus = resolved.is_candidate ? 'candidate' : depth;
  const pkeyAttr = scope.presentation_key ? ` data-presentation-key="${esc(scope.presentation_key)}"` : '';

  return `<button type="button" class="${cls}" data-research-cite="${citeMode}" data-ref="${esc(resolved.ref)}" data-ref-kind="${esc(resolved.kind)}" data-refs="${esc(refsAttr)}" data-cite-status="${esc(citeStatus)}" data-read-depth="${esc(depth)}"${resolved.is_candidate ? ' data-candidate-only="true"' : ''} data-session-id="${esc(scope.session_id)}" data-message-id="${esc(scope.message_id)}"${pkeyAttr}${resolved.source_url ? ` data-source-url="${esc(resolved.source_url)}"` : ''} title="${esc(tooltip)}" aria-label="${esc(tooltip)}"${renderAttrs}><span class="mimi-cite-text">${esc(label)}</span><span class="mimi-cite-dot" data-depth="${esc(depth)}" aria-hidden="true"></span></button>`;
}

function renderSourceRowHtml(record, { index, isCandidate, copy, sessionId, messageId, presentationKey = '' }) {
  const depthText = copy.depth[record.read_depth] || copy.depth.unknown;
  const pkeyAttr = presentationKey ? ` data-presentation-key="${esc(presentationKey)}"` : '';
  const provenanceChips = [];

  provenanceChips.push(
    `<span class="mimi-research-depth" data-read-depth-badge="${esc(record.read_depth)}">${esc(depthText)}</span>`,
  );

  if (record.domain) {
    provenanceChips.push(`<span class="mimi-research-meta-chip" data-meta-kind="domain">${esc(record.domain)}</span>`);
  }

  if (record.provider || record.engine) {
    const provLabel = [record.provider, record.engine].filter(Boolean).join(' · ');
    provenanceChips.push(`<span class="mimi-research-meta-chip" data-meta-kind="provider" title="${esc(copy.providerPrefix)}">${esc(provLabel)}</span>`);
  }

  if (record.entity) {
    provenanceChips.push(`<span class="mimi-research-meta-chip mimi-research-meta-chip--entity" data-meta-kind="entity" title="${esc(copy.entityPrefix)}">${esc(record.entity)}</span>`);
  }

  if (record.license) {
    provenanceChips.push(`<span class="mimi-research-meta-chip" data-meta-kind="license" title="${esc(copy.licensePrefix)}">${esc(copy.licensePrefix)}: ${esc(record.license)}</span>`);
  }

  if (record.page) {
    provenanceChips.push(`<span class="mimi-research-meta-chip" data-meta-kind="page">${esc(copy.pagePrefix)} ${esc(record.page)}</span>`);
  }

  if (record.published_at) {
    provenanceChips.push(`<time class="mimi-research-meta-chip" data-meta-kind="date">${esc(record.published_at)}</time>`);
  }

  if (record.status === 'remote_unavailable') {
    provenanceChips.push(`<span class="mimi-research-meta-chip mimi-research-meta-chip--warn" data-meta-kind="status">${esc(copy.remoteUnavailable)}</span>`);
  }

  const displayTitle = record.title || record.domain || record.ref;
  const titleHtml = record.source_url
    ? `<a class="mimi-research-link" href="${esc(record.source_url)}" target="_blank" rel="noopener noreferrer" data-research-source-link><span class="mimi-research-title">${esc(displayTitle)}</span><span class="mimi-research-ext" aria-hidden="true">${TYPE_ICON_MARKUP.external}</span></a>`
    : `<span class="mimi-research-title mimi-research-title--static">${esc(displayTitle)}</span>`;

  const textBody = record.caption || record.excerpt;
  const excerptHtml = textBody
    ? `<p class="mimi-research-excerpt" data-research-excerpt>${esc(textBody)}</p>`
    : '';

  const previewSrc = record.thumbnail_url || record.image_url;
  const thumbHtml = previewSrc
    ? `<button type="button" class="mimi-research-thumb-btn" data-research-open-image data-ref="${esc(record.ref)}" data-src="${esc(record.image_url || previewSrc)}" data-thumb="${esc(previewSrc)}" data-title="${esc(displayTitle)}" data-caption="${esc(record.caption || '')}" data-source-ref="${esc(record.source_ref || '')}" data-source-url="${esc(record.source_url || '')}" data-entity="${esc(record.entity || '')}" data-read-depth="${esc(record.read_depth)}" data-session-id="${esc(sessionId)}" data-message-id="${esc(messageId)}"${pkeyAttr} aria-label="${esc(copy.previewImage)}: ${esc(displayTitle)}"><img src="${esc(previewSrc)}" alt="${esc(record.alt || displayTitle)}" loading="lazy" decoding="async" width="44" height="44"></button>`
    : '';

  const selectBtnHtml = !isCandidate
    ? `<button type="button" class="mimi-research-select-btn" data-research-select-ref="${esc(record.ref)}" data-entity="${esc(record.entity || '')}" data-title="${esc(displayTitle)}" aria-pressed="false" aria-label="${esc(copy.selectForFollowup)}: ${esc(displayTitle)}" title="${esc(copy.selectForFollowup)}"><span class="mimi-research-check" aria-hidden="true">${INLINE_ICONS.check}</span></button>`
    : '';

  const followupBtnHtml = !isCandidate
    ? `<button type="button" class="mimi-research-item-followup" data-research-followup-item data-ref="${esc(record.ref)}" data-entity="${esc(record.entity || '')}" data-title="${esc(displayTitle)}" data-session-id="${esc(sessionId)}" data-message-id="${esc(messageId)}"${pkeyAttr} title="${esc(copy.askAboutItem)}">${INLINE_ICONS.spark}<span>${esc(copy.askAboutItem)}</span></button>`
    : '';

  const indexBadge = !isCandidate && index != null
    ? `<span class="mimi-research-index" aria-hidden="true">${index}</span>`
    : `<span class="mimi-research-index mimi-research-index--cand" aria-hidden="true">·</span>`;

  return `<li class="mimi-research-item${isCandidate ? ' is-candidate' : ''}" data-research-item data-ref="${esc(record.ref)}" data-ref-kind="${esc(record.kind)}" data-read-depth="${esc(record.read_depth)}" data-item-status="${esc(record.status)}"${isCandidate ? ' data-candidate-only="true"' : ''}${record.entity ? ` data-entity="${esc(record.entity)}"` : ''} data-selected="false"><div class="mimi-research-item-row">${selectBtnHtml}${indexBadge}${renderFaviconSlotHtml(record)}<div class="mimi-research-item-main"><div class="mimi-research-item-head">${titleHtml}${followupBtnHtml}</div><div class="mimi-research-meta">${provenanceChips.join('')}</div>${excerptHtml}</div>${thumbHtml}</div></li>`;
}

/**
 * S3 Export 2: Expandable Sources Panel
 * Displays actual provenance, reading scope (discovered|snippet|extracted|verified),
 * title, safe https?:// link, and caption/excerpt without fabricating metadata.
 * Raw process candidates are kept strictly separated from verified conclusion citations.
 */
export function renderSourcesPanel(props = {}, ctx = {}) {
  const copy = getCopy(ctx);
  const scope = extractScope(ctx, props);
  const renderAttrs = buildRenderAttrs(props, ctx);

  const primaryRefs = parseRefList(props?.refs);
  const explicitCandidateRefs = parseRefList(props?.candidates || props?.process_candidates);

  const citations = [];
  const supplementary = [];
  const unverified = [];
  const seenRefs = new Set();

  for (const ref of primaryRefs) {
    if (seenRefs.has(ref)) continue;
    seenRefs.add(ref);
    const resolved = resolveScopedRef(ref, ctx, props);
    if (!resolved.resolved) {
      unverified.push(resolved);
    } else if (resolved.is_candidate) {
      supplementary.push(resolved);
    } else {
      citations.push(resolved);
    }
  }

  for (const ref of explicitCandidateRefs) {
    if (seenRefs.has(ref)) continue;
    seenRefs.add(ref);
    const resolved = resolveScopedRef(ref, ctx, props);
    if (!resolved.resolved) {
      unverified.push(resolved);
    } else {
      supplementary.push({ ...resolved, is_candidate: true });
    }
  }

  const isOpen = props?.expanded === true || props?.open === true;
  const panelId = nextUid('mimi-sources-panel');
  const candPanelId = nextUid('mimi-sources-cands');
  const heading = pickNonEmptyString(props?.title) || copy.sourcesSummary(citations.length);

  // Domain pills preview ONLY from conclusion citations (never mixing raw candidates)
  const previewDomains = [];
  const seenDomains = new Set();
  for (const item of citations) {
    const dom = item.domain;
    if (!dom || seenDomains.has(dom)) continue;
    seenDomains.add(dom);
    previewDomains.push(dom);
    if (previewDomains.length >= 4) break;
  }

  const pillsHtml = previewDomains.length
    ? `<span class="mimi-research-domain-pills" aria-hidden="true">${previewDomains.map(d => `<span class="mimi-research-domain-pill">${esc(d)}</span>`).join('')}</span>`
    : '';

  const pkeyAttr = scope.presentation_key ? ` data-presentation-key="${esc(scope.presentation_key)}"` : '';
  const citationsHtml = citations.length
    ? `<ol class="mimi-research-list" data-research-section="citations">${citations.map((rec, idx) => renderSourceRowHtml(rec, {
        index: idx + 1,
        isCandidate: false,
        copy,
        sessionId: scope.session_id,
        messageId: scope.message_id,
        presentationKey: scope.presentation_key,
      })).join('')}</ol>`
    : `<p class="mimi-research-empty" data-research-section="citations-empty">${esc(copy.sourcesEmpty)}</p>`;

  const followupBarHtml = citations.length
    ? `<div class="mimi-research-followup-bar" data-research-followup-bar hidden><span class="mimi-research-followup-count" data-research-selected-count>0</span><button type="button" class="mimi-research-followup-btn" data-research-followup data-session-id="${esc(scope.session_id)}" data-message-id="${esc(scope.message_id)}"${pkeyAttr}${props?.entity ? ` data-entity="${esc(props.entity)}"` : ''}>${INLINE_ICONS.spark}<span data-research-followup-label>${esc(copy.askWithSelected(1))}</span></button><button type="button" class="mimi-research-clear-btn" data-research-clear-selection>${esc(copy.clearSelection)}</button></div>`
    : '';

  const candidatesHtml = supplementary.length
    ? `<div class="mimi-research-candidates" data-research-section="supplementary" data-candidate-only="true" data-state="closed"><button type="button" class="mimi-research-cand-toggle" data-research-candidates-toggle aria-expanded="false" aria-controls="${esc(candPanelId)}"><span>${esc(copy.candidatesTitle(supplementary.length))}</span><span class="mimi-research-chevron" aria-hidden="true">${TYPE_ICON_MARKUP.chevron}</span></button><div id="${esc(candPanelId)}" class="mimi-research-cand-body" data-research-candidates-body hidden><p class="mimi-research-cand-note">${esc(copy.candidatesNote)}</p><ul class="mimi-research-list mimi-research-list--candidates">${supplementary.map(rec => renderSourceRowHtml(rec, {
        index: null,
        isCandidate: true,
        copy,
        sessionId: scope.session_id,
        messageId: scope.message_id,
        presentationKey: scope.presentation_key,
      })).join('')}</ul></div></div>`
    : '';

  const unverifiedHtml = unverified.length
    ? `<div class="mimi-research-unverified-note" data-research-section="unverified" data-unverified-count="${unverified.length}">${esc(copy.unverifiedNote(unverified.length))}</div>`
    : '';

  return `<section class="mimi-research-sources" data-research-sources data-state="${isOpen ? 'open' : 'closed'}" data-session-id="${esc(scope.session_id)}" data-message-id="${esc(scope.message_id)}"${pkeyAttr} data-citation-count="${citations.length}" data-candidate-count="${supplementary.length}" data-unverified-count="${unverified.length}"${props?.entity ? ` data-entity="${esc(props.entity)}"` : ''}${renderAttrs}><button type="button" class="mimi-research-header" data-research-sources-toggle aria-expanded="${isOpen ? 'true' : 'false'}" aria-controls="${esc(panelId)}"><span class="mimi-research-header-lead"><span class="mimi-research-header-icon" aria-hidden="true">${TYPE_ICON_MARKUP.source_read}</span><span class="mimi-research-header-title">${esc(heading)}</span>${pillsHtml}</span><span class="mimi-research-chevron" aria-hidden="true">${TYPE_ICON_MARKUP.chevron}</span></button><div id="${esc(panelId)}" class="mimi-research-panel-wrap" data-research-panel-body data-state="${isOpen ? 'open' : 'closed'}"${isOpen ? '' : ' hidden'}><div class="mimi-research-panel-inner">${followupBarHtml}${citationsHtml}${candidatesHtml}${unverifiedHtml}</div></div></section>`;
}

/**
 * Plain-text fallback summary for WKWebView / plain-text channels / copy actions.
 */
export function renderPlainResearchSummary(props = {}, ctx = {}) {
  const copy = getCopy(ctx);
  const refs = parseRefList(props?.refs);
  const lines = [];
  let idx = 0;
  for (const ref of refs) {
    const rec = resolveScopedRef(ref, ctx, props);
    if (!rec.resolved || rec.is_candidate) continue;
    idx += 1;
    const depthText = copy.depth[rec.read_depth] || copy.depth.unknown;
    const urlPart = rec.source_url ? ` (${rec.source_url})` : '';
    lines.push(`[${idx}] ${rec.title || rec.domain || rec.ref} [${depthText}]${urlPart}`);
  }
  return lines.join('\n');
}

// ---------- Lightbox Singleton Registry (per Document) ----------
const activeLightboxes = new WeakMap();

function normalizeLightboxItem(raw, ctx, fallbackScope) {
  if (!raw || typeof raw !== 'object') return null;
  const ref = typeof raw.ref === 'string' ? raw.ref.trim() : '';
  const resolved = ref ? resolveScopedRef(ref, ctx, fallbackScope) : null;

  // If a ref was supplied and explicitly failed scope check, reject it cleanly!
  if (ref && resolved && resolved.reason === 'scope_mismatch') {
    return null;
  }

  const base = resolved?.resolved ? resolved : {};
  const src = sanitizeMediaUrl(base.image_url || raw.src || raw.image_url || '');
  const thumb = sanitizeMediaUrl(base.thumbnail_url || raw.thumb || raw.thumbnail_url || '');
  const sourceUrl = sanitizeUrl(base.source_url || raw.source_url || raw.url || '');
  const sourceRef = isValidScopedRef(base.source_ref || raw.source_ref)
    ? String(base.source_ref || raw.source_ref).trim()
    : '';
  const title = pickNonEmptyString(base.title, raw.title, extractDomain(sourceUrl));
  const caption = pickNonEmptyString(base.caption, raw.caption);
  const alt = pickNonEmptyString(base.alt, raw.alt, caption, title);
  const entity = pickNonEmptyString(base.entity, raw.entity, raw.entity_hint);
  const readDepth = base.read_depth && base.read_depth !== 'unknown'
    ? base.read_depth
    : normalizeReadDepth(raw.read_depth);
  const provider = pickNonEmptyString(base.provider, raw.provider);
  const engine = pickNonEmptyString(base.engine, raw.engine);
  const license = pickNonEmptyString(base.license, raw.license);
  const status = (base.status === 'remote_unavailable' || String(raw.status || '').toLowerCase() === 'remote_unavailable')
    ? 'remote_unavailable'
    : 'active';
  const sessionId = pickNonEmptyString(base.session_id, raw.session_id, fallbackScope.session_id);
  const messageId = pickNonEmptyString(base.message_id, raw.message_id, fallbackScope.message_id);
  const presentationKey = pickNonEmptyString(base.presentation_key, raw.presentation_key, fallbackScope.presentation_key);

  return {
    ref: resolved?.resolved ? resolved.ref : (isValidScopedRef(ref) ? ref : ''),
    ref_verified: Boolean(resolved?.resolved),
    src,
    thumb,
    title,
    caption,
    alt,
    source_ref: sourceRef,
    source_url: sourceUrl,
    domain: extractDomain(sourceUrl),
    entity,
    read_depth: readDepth,
    provider,
    engine,
    license,
    status,
    session_id: sessionId,
    message_id: messageId,
    presentation_key: presentationKey,
  };
}

function emitEvent(target, name, detail, ctx) {
  if (typeof ctx?.emit === 'function') {
    try {
      ctx.emit(name, detail);
    } catch {
      // Do not break DOM interaction on host listener failure
    }
  }
  if (target && typeof target.dispatchEvent === 'function') {
    const Ctor = target.ownerDocument?.defaultView?.CustomEvent || globalThis.CustomEvent;
    if (typeof Ctor === 'function') {
      try {
        target.dispatchEvent(new Ctor(name, { bubbles: true, composed: true, detail }));
      } catch {
        // Safe no-op in minimal test stubs
      }
    }
  }
}

/**
 * S3 Export 3: Image Lightbox / Viewer
 * Triggered directly or via `mimi:media-open` (from W08).
 * Supports Prev/Next navigation, original image & source link, Escape/backdrop close,
 * keyboard focus trapping, touch swipe, reduced-motion, narrow viewports,
 * honest remote_unavailable fallback, and follow-up trigger.
 */
export function openImageLightbox(item = {}, ctx = {}) {
  const doc = ctx?.document || ctx?.root?.ownerDocument || globalThis.document;
  if (!doc?.createElement) return null;

  const win = doc.defaultView || globalThis;
  const copy = getCopy(ctx, doc);
  const fallbackScope = extractScope(ctx, item);

  // Close any prior lightbox in this document so overlays never stack or leak
  const prior = activeLightboxes.get(doc);
  if (prior && typeof prior.close === 'function') {
    prior.close({ reason: 'replaced' });
  }

  const rawItems = Array.isArray(item?.items) && item.items.length > 0 ? item.items : [item];
  const items = rawItems
    .map(entry => normalizeLightboxItem(entry, ctx, fallbackScope))
    .filter(Boolean);

  if (!items.length) return null;

  let currentIndex = Number.isInteger(item?.index)
    ? Math.max(0, Math.min(items.length - 1, item.index))
    : 0;

  // If item.ref is specified alongside items[], align starting index if index wasn't explicit
  if (!Number.isInteger(item?.index) && typeof item?.ref === 'string' && item.ref.trim()) {
    const foundIdx = items.findIndex(entry => entry.ref === item.ref.trim());
    if (foundIdx >= 0) currentIndex = foundIdx;
  }

  const sessionId = pickNonEmptyString(item?.session_id, items[currentIndex]?.session_id, fallbackScope.session_id);
  const messageId = pickNonEmptyString(item?.message_id, items[currentIndex]?.message_id, fallbackScope.message_id);
  const presentationKey = pickNonEmptyString(item?.presentation_key, items[currentIndex]?.presentation_key, fallbackScope.presentation_key);
  const previousFocus = doc.activeElement || null;

  let closed = false;
  let touchStartX = null;
  let touchStartY = null;

  const overlay = doc.createElement('div');
  overlay.className = 'mimi-lightbox';
  overlay.setAttribute('data-research-lightbox', 'open');
  overlay.setAttribute('data-session-id', sessionId);
  overlay.setAttribute('data-message-id', messageId);
  if (presentationKey) {
    overlay.setAttribute('data-presentation-key', presentationKey);
  }

  const backdrop = doc.createElement('div');
  backdrop.className = 'mimi-lightbox-backdrop';
  backdrop.setAttribute('data-lightbox-backdrop', 'true');
  backdrop.setAttribute('aria-hidden', 'true');

  const dialog = doc.createElement('div');
  dialog.className = 'mimi-lightbox-dialog';
  dialog.setAttribute('role', 'dialog');
  dialog.setAttribute('aria-modal', 'true');
  dialog.setAttribute('aria-label', copy.lightboxLabel);
  dialog.setAttribute('tabindex', '-1');

  const topbar = doc.createElement('div');
  topbar.className = 'mimi-lightbox-topbar';

  const counterEl = doc.createElement('span');
  counterEl.className = 'mimi-lightbox-counter';
  counterEl.setAttribute('data-lightbox-counter', '');

  const closeBtn = doc.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'mimi-lightbox-close';
  closeBtn.setAttribute('data-lightbox-close', 'true');
  closeBtn.setAttribute('aria-label', copy.closeLightbox);
  closeBtn.innerHTML = INLINE_ICONS.close;

  topbar.append(counterEl, closeBtn);

  const stage = doc.createElement('div');
  stage.className = 'mimi-lightbox-stage';
  stage.setAttribute('data-lightbox-stage', 'true');

  const prevBtn = doc.createElement('button');
  prevBtn.type = 'button';
  prevBtn.className = 'mimi-lightbox-nav mimi-lightbox-nav--prev';
  prevBtn.setAttribute('data-lightbox-prev', 'true');
  prevBtn.setAttribute('aria-label', copy.prevImage);
  prevBtn.innerHTML = INLINE_ICONS.prev;

  const mediaWrap = doc.createElement('div');
  mediaWrap.className = 'mimi-lightbox-media';

  const nextBtn = doc.createElement('button');
  nextBtn.type = 'button';
  nextBtn.className = 'mimi-lightbox-nav mimi-lightbox-nav--next';
  nextBtn.setAttribute('data-lightbox-next', 'true');
  nextBtn.setAttribute('aria-label', copy.nextImage);
  nextBtn.innerHTML = INLINE_ICONS.next;

  stage.append(prevBtn, mediaWrap, nextBtn);

  const footer = doc.createElement('div');
  footer.className = 'mimi-lightbox-footer';

  const metaEl = doc.createElement('div');
  metaEl.className = 'mimi-lightbox-meta';

  const actionsEl = doc.createElement('div');
  actionsEl.className = 'mimi-lightbox-actions';

  footer.append(metaEl, actionsEl);
  dialog.append(topbar, stage, footer);
  overlay.append(backdrop, dialog);

  const mountTarget = ctx?.overlayContainer || doc.body || doc.documentElement || ctx?.root;
  if (mountTarget && typeof mountTarget.append === 'function') {
    mountTarget.append(overlay);
  } else if (mountTarget && typeof mountTarget.appendChild === 'function') {
    mountTarget.appendChild(overlay);
  }

  const hasResolver = typeof ctx?.resolveRef === 'function' || Boolean(ctx?.refs);
  function collectVerifiedFollowRefs(cur) {
    const out = [];
    if (cur.ref && isValidScopedRef(cur.ref)) {
      if (!hasResolver || cur.ref_verified) out.push(cur.ref);
    }
    if (cur.source_ref && isValidScopedRef(cur.source_ref)) {
      if (!hasResolver) {
        out.push(cur.source_ref);
      } else {
        const check = resolveScopedRef(cur.source_ref, ctx, fallbackScope);
        if (check.resolved && !check.is_candidate) out.push(cur.source_ref);
      }
    }
    return [...new Set(out)];
  }

  function renderUnavailableState(cur) {
    mediaWrap.innerHTML = '';
    const box = doc.createElement('div');
    box.className = 'mimi-lightbox-fallback';
    box.setAttribute('data-lightbox-fallback', 'true');
    const icon = doc.createElement('span');
    icon.className = 'mimi-lightbox-fallback-icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.innerHTML = INLINE_ICONS.image;
    const text = doc.createElement('p');
    text.className = 'mimi-lightbox-fallback-text';
    text.textContent = copy.imageUnavailable;
    box.append(icon, text);
    mediaWrap.append(box);
  }

  function renderCurrent() {
    if (closed) return;
    const cur = items[currentIndex];
    if (!cur) return;

    overlay.setAttribute('data-current-index', String(currentIndex));
    overlay.setAttribute('data-current-ref', cur.ref || '');

    counterEl.textContent = items.length > 1 ? `${currentIndex + 1} / ${items.length}` : (cur.domain || '');

    const hasMultiple = items.length > 1;
    prevBtn.hidden = !hasMultiple;
    nextBtn.hidden = !hasMultiple;
    prevBtn.disabled = !hasMultiple || currentIndex <= 0;
    nextBtn.disabled = !hasMultiple || currentIndex >= items.length - 1;

    // Render stage media
    mediaWrap.innerHTML = '';
    const primarySrc = cur.status === 'remote_unavailable' ? cur.thumb : (cur.src || cur.thumb);
    if (!primarySrc) {
      renderUnavailableState(cur);
    } else {
      const img = doc.createElement('img');
      img.className = 'mimi-lightbox-img';
      img.setAttribute('data-lightbox-img', 'true');
      img.setAttribute('src', primarySrc);
      img.setAttribute('alt', cur.alt || cur.title || '');
      img.setAttribute('decoding', 'async');

      let triedThumb = primarySrc === cur.thumb;
      const onError = () => {
        if (!triedThumb && cur.thumb && cur.thumb !== primarySrc) {
          triedThumb = true;
          img.setAttribute('src', cur.thumb);
          img.setAttribute('data-fallback-thumb', 'true');
          const note = doc.createElement('p');
          note.className = 'mimi-lightbox-fallback-note';
          note.textContent = copy.previewFallbackNote;
          mediaWrap.append(note);
        } else {
          renderUnavailableState(cur);
        }
      };
      if (typeof img.addEventListener === 'function') {
        img.addEventListener('error', onError);
      }
      mediaWrap.append(img);
    }

    // Render metadata (strictly observed fields only, zero fabrication)
    metaEl.innerHTML = '';
    if (cur.title) {
      const titleNode = doc.createElement('h3');
      titleNode.className = 'mimi-lightbox-title';
      titleNode.setAttribute('data-lightbox-title', 'true');
      titleNode.textContent = cur.title;
      metaEl.append(titleNode);
    }
    if (cur.caption) {
      const captionNode = doc.createElement('p');
      captionNode.className = 'mimi-lightbox-caption';
      captionNode.setAttribute('data-lightbox-caption', 'true');
      captionNode.textContent = cur.caption;
      metaEl.append(captionNode);
    }

    const badges = doc.createElement('div');
    badges.className = 'mimi-lightbox-badges';
    if (cur.read_depth && cur.read_depth !== 'unknown') {
      const depthBadge = doc.createElement('span');
      depthBadge.className = 'mimi-research-depth';
      depthBadge.setAttribute('data-read-depth-badge', cur.read_depth);
      depthBadge.textContent = copy.depth[cur.read_depth] || copy.depth.unknown;
      badges.append(depthBadge);
    }
    if (cur.provider || cur.engine) {
      const provBadge = doc.createElement('span');
      provBadge.className = 'mimi-research-meta-chip';
      provBadge.textContent = [cur.provider, cur.engine].filter(Boolean).join(' · ');
      badges.append(provBadge);
    }
    if (cur.license) {
      const licBadge = doc.createElement('span');
      licBadge.className = 'mimi-research-meta-chip';
      licBadge.textContent = `${copy.licensePrefix}: ${cur.license}`;
      badges.append(licBadge);
    }
    if (cur.status === 'remote_unavailable') {
      const warnBadge = doc.createElement('span');
      warnBadge.className = 'mimi-research-meta-chip mimi-research-meta-chip--warn';
      warnBadge.textContent = copy.remoteUnavailable;
      badges.append(warnBadge);
    }
    if (badges.children.length > 0) {
      metaEl.append(badges);
    }

    // Render actions: Original image link, Source link, Follow-up button
    actionsEl.innerHTML = '';

    const safeOriginalHttp = sanitizeUrl(cur.src || '');
    if (safeOriginalHttp) {
      const origLink = doc.createElement('a');
      origLink.className = 'mimi-lightbox-action';
      origLink.setAttribute('data-lightbox-original-link', 'true');
      origLink.setAttribute('href', safeOriginalHttp);
      origLink.setAttribute('target', '_blank');
      origLink.setAttribute('rel', 'noopener noreferrer');
      origLink.textContent = copy.openOriginal;
      actionsEl.append(origLink);
    }

    if (cur.source_url) {
      const srcLink = doc.createElement('a');
      srcLink.className = 'mimi-lightbox-action';
      srcLink.setAttribute('data-lightbox-source-link', 'true');
      srcLink.setAttribute('href', cur.source_url);
      srcLink.setAttribute('target', '_blank');
      srcLink.setAttribute('rel', 'noopener noreferrer');
      srcLink.textContent = cur.domain ? `${copy.openSource} (${cur.domain})` : copy.openSource;
      actionsEl.append(srcLink);
    }

    const uniqueFollowRefs = collectVerifiedFollowRefs(cur);
    if (uniqueFollowRefs.length > 0) {
      const followBtn = doc.createElement('button');
      followBtn.type = 'button';
      followBtn.className = 'mimi-lightbox-action mimi-lightbox-action--primary';
      followBtn.setAttribute('data-lightbox-followup', 'true');
      followBtn.innerHTML = `${INLINE_ICONS.spark}<span>${esc(copy.askAboutImage)}</span>`;
      followBtn.addEventListener('click', () => {
        selectForFollowup();
      });
      actionsEl.append(followBtn);
    }
  }

  function goTo(index) {
    if (closed || !items.length) return currentIndex;
    const clamped = Math.max(0, Math.min(items.length - 1, Number(index) || 0));
    if (clamped !== currentIndex) {
      currentIndex = clamped;
      renderCurrent();
    }
    return currentIndex;
  }

  function prev() {
    return goTo(currentIndex - 1);
  }

  function next() {
    return goTo(currentIndex + 1);
  }

  function selectForFollowup() {
    if (closed) return null;
    const cur = items[currentIndex];
    if (!cur) return null;
    const selectedRefs = collectVerifiedFollowRefs(cur);
    if (!selectedRefs.length) return null;
    const curPkey = cur.presentation_key || presentationKey || '';
    const detail = {
      prompt_hint: buildFollowupHint([cur], cur.entity, copy),
      selected_refs: selectedRefs,
      entity: cur.entity || null,
      session_id: cur.session_id || sessionId,
      message_id: cur.message_id || messageId || null,
      ...(curPkey ? { presentation_key: curPkey } : {}),
    };
    const dispatchTarget = ctx?.root || overlay;
    emitEvent(dispatchTarget, RESEARCH_EVENTS.EVIDENCE_FOLLOWUP, detail, ctx);
    if (typeof ctx?.onFollowup === 'function') {
      try {
        ctx.onFollowup(detail);
      } catch {
        // Keep UI clean
      }
    }
    close({ reason: 'followup' });
    return detail;
  }

  function onKeyDown(ev) {
    if (closed) return;
    const key = ev?.key;
    if (key === 'Escape') {
      ev.preventDefault?.();
      close({ reason: 'escape' });
      return;
    }
    if (key === 'ArrowLeft') {
      ev.preventDefault?.();
      prev();
      return;
    }
    if (key === 'ArrowRight') {
      ev.preventDefault?.();
      next();
      return;
    }
    if (key === 'Home') {
      ev.preventDefault?.();
      goTo(0);
      return;
    }
    if (key === 'End') {
      ev.preventDefault?.();
      goTo(items.length - 1);
      return;
    }
    if (key === 'Tab' && typeof dialog.querySelectorAll === 'function') {
      const focusables = [...dialog.querySelectorAll('button:not([disabled]):not([hidden]), a[href], [tabindex]:not([tabindex="-1"])')];
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (ev.shiftKey && doc.activeElement === first) {
        ev.preventDefault?.();
        last.focus?.();
      } else if (!ev.shiftKey && doc.activeElement === last) {
        ev.preventDefault?.();
        first.focus?.();
      }
    }
  }

  function onBackdropClick(ev) {
    if (closed) return;
    if (ev.target === backdrop || ev.target === overlay) {
      close({ reason: 'backdrop' });
    }
  }

  function onTouchStart(ev) {
    const touch = ev?.touches?.[0] || ev?.changedTouches?.[0];
    if (!touch) return;
    touchStartX = touch.clientX;
    touchStartY = touch.clientY;
  }

  function onTouchEnd(ev) {
    if (touchStartX == null || touchStartY == null) return;
    const touch = ev?.changedTouches?.[0] || ev?.touches?.[0];
    if (!touch) {
      touchStartX = null;
      touchStartY = null;
      return;
    }
    const dx = touch.clientX - touchStartX;
    const dy = touch.clientY - touchStartY;
    touchStartX = null;
    touchStartY = null;
    if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(dy)) {
      if (dx < 0) next();
      else prev();
    }
  }

  function onPrevClick() {
    prev();
  }
  function onNextClick() {
    next();
  }
  function onCloseClick() {
    close({ reason: 'button' });
  }

  closeBtn.addEventListener?.('click', onCloseClick);
  prevBtn.addEventListener?.('click', onPrevClick);
  nextBtn.addEventListener?.('click', onNextClick);
  backdrop.addEventListener?.('click', onBackdropClick);
  overlay.addEventListener?.('click', onBackdropClick);
  stage.addEventListener?.('touchstart', onTouchStart, { passive: true });
  stage.addEventListener?.('touchend', onTouchEnd, { passive: true });
  doc.addEventListener?.('keydown', onKeyDown);

  function close({ reason = 'close' } = {}) {
    if (closed) return;
    closed = true;
    closeBtn.removeEventListener?.('click', onCloseClick);
    prevBtn.removeEventListener?.('click', onPrevClick);
    nextBtn.removeEventListener?.('click', onNextClick);
    backdrop.removeEventListener?.('click', onBackdropClick);
    overlay.removeEventListener?.('click', onBackdropClick);
    stage.removeEventListener?.('touchstart', onTouchStart);
    stage.removeEventListener?.('touchend', onTouchEnd);
    doc.removeEventListener?.('keydown', onKeyDown);
    overlay.remove?.();
    if (activeLightboxes.get(doc) === controller) {
      activeLightboxes.delete(doc);
    }
    if (previousFocus && typeof previousFocus.focus === 'function' && previousFocus.isConnected !== false) {
      try {
        previousFocus.focus();
      } catch {
        // Safe in detached/fake DOM
      }
    }
    if (typeof ctx?.onLightboxClose === 'function') {
      try {
        ctx.onLightboxClose({ reason, session_id: sessionId });
      } catch {
        // Ignore callback error
      }
    }
  }

  renderCurrent();
  closeBtn.focus?.();

  const controller = {
    element: overlay,
    close,
    destroy: () => close({ reason: 'destroy' }),
    prev,
    next,
    goTo,
    selectForFollowup,
    getState() {
      const cur = items[currentIndex] || null;
      return {
        open: !closed,
        index: currentIndex,
        total: items.length,
        canPrev: currentIndex > 0,
        canNext: currentIndex < items.length - 1,
        current: cur ? { ...cur } : null,
        session_id: sessionId,
        message_id: messageId,
      };
    },
  };

  activeLightboxes.set(doc, controller);
  return controller;
}

// ---------- Delegated Research Interactions & Session Lifecycle ----------
const boundRoots = new WeakMap();

/**
 * S3 Export 4: Bind delegated research interactions on `root`.
 * Wires inline citations, expandable sources panels, image lightbox (`mimi:media-open`),
 * selected-entity/image/evidence follow-up (`mimi:evidence-followup`), and strict
 * session-switch / cancel cleanup so stale lightbox or selected refs never leak across sessions.
 */
export function bindResearchInteractions(root, ctx = {}) {
  if (!root || typeof root.addEventListener !== 'function') {
    return {
      setSession() {},
      cancel() {},
      reset() {},
      openLightbox() { return null; },
      getState() {
        return {
          sessionId: '',
          selectedRefs: [],
          selectedEntity: null,
          lightboxOpen: false,
          lightboxState: null,
          disposed: true,
        };
      },
      dispose() {},
      destroy() {},
    };
  }

  // Prevent duplicate listener leaks if re-bound on the same root
  const existing = boundRoots.get(root);
  if (existing) {
    existing.dispose();
  }

  const doc = root.ownerDocument || ctx?.document || globalThis.document;
  let disposed = false;
  let activeSessionId = String(ctx?.session_id ?? ctx?.identity?.session_id ?? ctx?.scope?.session_id ?? '').trim();
  let activeLightbox = null;
  let lastLightboxBurst = null;
  let selectedEntity = null;
  let activeMessageId = '';
  let activePresentationKey = '';
  const selectedMap = new Map(); // ref -> { ref, title, entity, message_id, presentation_key }

  function isSessionMatch(candidateSessionId) {
    const incoming = String(candidateSessionId || '').trim();
    if (!activeSessionId || !incoming) return true;
    return incoming === activeSessionId;
  }

  function syncSelectionDom() {
    if (typeof root.querySelectorAll !== 'function') return;
    const copy = getCopy(ctx, doc);

    const buttons = root.querySelectorAll('[data-research-select-ref]');
    for (const btn of buttons) {
      const ref = btn.getAttribute?.('data-research-select-ref') || '';
      const isSelected = selectedMap.has(ref);
      btn.setAttribute?.('aria-pressed', isSelected ? 'true' : 'false');
      const itemEl = btn.closest?.('[data-research-item]');
      if (itemEl) {
        itemEl.setAttribute?.('data-selected', isSelected ? 'true' : 'false');
      }
    }

    const bars = root.querySelectorAll('[data-research-followup-bar]');
    const count = selectedMap.size;
    for (const bar of bars) {
      if (count > 0) {
        bar.hidden = false;
        bar.removeAttribute?.('hidden');
      } else {
        bar.hidden = true;
        bar.setAttribute?.('hidden', '');
      }
      const countNode = bar.querySelector?.('[data-research-selected-count]');
      if (countNode) countNode.textContent = String(count);
      const labelNode = bar.querySelector?.('[data-research-followup-label]');
      if (labelNode) labelNode.textContent = copy.askWithSelected(count);
    }
  }

  function clearSelection() {
    selectedMap.clear();
    selectedEntity = null;
    activeMessageId = '';
    activePresentationKey = '';
    syncSelectionDom();
  }

  function closeActiveLightbox(reason = 'reset') {
    lastLightboxBurst = null;
    if (activeLightbox) {
      const lb = activeLightbox;
      activeLightbox = null;
      lb.close({ reason });
    }
  }

  function reset(reason = 'reset') {
    closeActiveLightbox(reason);
    clearSelection();
  }

  function setSession(nextSessionId) {
    const normalized = String(nextSessionId || '').trim();
    if (normalized !== activeSessionId) {
      reset('session_change');
      activeSessionId = normalized;
    }
  }

  function cancel(reason = 'cancelled') {
    reset(reason);
  }

  function focusSourceInPanel(focusRef, messageId = '', presentationKey = '') {
    if (typeof root.querySelectorAll !== 'function') return false;
    const panels = [...root.querySelectorAll('[data-research-sources]')];
    let matchedPanel = null;
    let matchedItem = null;

    for (const panel of panels) {
      const pSid = panel.getAttribute?.('data-session-id') || '';
      if (!isSessionMatch(pSid)) continue;
      if (messageId) {
        const pMid = panel.getAttribute?.('data-message-id') || '';
        if (pMid && pMid !== messageId) continue;
      } else if (presentationKey) {
        const pPkey = panel.getAttribute?.('data-presentation-key') || '';
        if (pPkey && pPkey !== presentationKey) continue;
      }
      if (focusRef && typeof panel.querySelectorAll === 'function') {
        const items = [...panel.querySelectorAll('[data-research-item]')];
        const item = items.find(el => el.getAttribute?.('data-ref') === focusRef) || null;
        if (item) {
          matchedPanel = panel;
          matchedItem = item;
          break;
        }
      }
      if (!matchedPanel) matchedPanel = panel;
    }

    if (!matchedPanel) return false;

    // Expand the panel
    matchedPanel.setAttribute?.('data-state', 'open');
    const toggle = matchedPanel.querySelector?.('[data-research-sources-toggle]');
    toggle?.setAttribute?.('aria-expanded', 'true');
    const body = matchedPanel.querySelector?.('[data-research-panel-body]');
    if (body) {
      body.hidden = false;
      body.removeAttribute?.('hidden');
      body.setAttribute?.('data-state', 'open');
    }

    if (matchedItem) {
      // If item sits inside the supplementary candidates sub-panel, open that sub-panel too
      const candSection = matchedItem.closest?.('[data-research-section="supplementary"]');
      if (candSection) {
        candSection.setAttribute?.('data-state', 'open');
        const candToggle = candSection.querySelector?.('[data-research-candidates-toggle]');
        candToggle?.setAttribute?.('aria-expanded', 'true');
        const candBody = candSection.querySelector?.('[data-research-candidates-body]');
        if (candBody) {
          candBody.hidden = false;
          candBody.removeAttribute?.('hidden');
        }
      }

      // Clear prior focus highlights in this panel
      for (const node of matchedPanel.querySelectorAll?.('.is-focused') || []) {
        node.classList?.remove('is-focused');
      }
      matchedItem.classList?.add('is-focused');
      matchedItem.setAttribute?.('data-focused', 'true');
      matchedItem.scrollIntoView?.({ block: 'nearest', behavior: 'auto' });
    }
    return true;
  }

  function openLightboxForPayload(payload, { dedupBurst = false } = {}) {
    if (disposed || !payload || typeof payload !== 'object') return null;
    if (!isSessionMatch(payload.session_id)) return null;

    const sig = JSON.stringify([
      activeSessionId || payload.session_id || '',
      payload.ref || '',
      payload.src || '',
      Number.isInteger(payload.index) ? payload.index : 0,
      Array.isArray(payload.items) ? payload.items.length : 1,
    ]);

    if (dedupBurst && activeLightbox?.getState?.()?.open && lastLightboxBurst === sig) {
      return activeLightbox;
    }

    const lbCtx = {
      ...ctx,
      root,
      document: doc,
      session_id: activeSessionId || payload.session_id || '',
      message_id: payload.message_id || ctx?.message_id || '',
      presentation_key: payload.presentation_key || ctx?.presentation_key || '',
      onLightboxClose: info => {
        if (activeLightbox && activeLightbox.getState().open === false) {
          activeLightbox = null;
          lastLightboxBurst = null;
        }
        ctx?.onLightboxClose?.(info);
      },
    };
    const instance = openImageLightbox(payload, lbCtx);
    activeLightbox = instance;
    if (dedupBurst && instance) {
      lastLightboxBurst = sig;
      queueMicrotask(() => {
        if (lastLightboxBurst === sig) lastLightboxBurst = null;
      });
    }
    return instance;
  }

  function emitFollowup(refs, { entity = null, messageId = '', presentationKey = '', records = [] } = {}) {
    if (disposed) return null;
    const validRefs = [];
    const seen = new Set();
    const resolvedMid = messageId || activeMessageId || ctx?.message_id || '';
    const resolvedPkey = presentationKey || activePresentationKey || ctx?.presentation_key || '';

    for (const ref of refs) {
      if (!isValidScopedRef(ref) || seen.has(ref)) continue;
      // Double-check against resolver when present so cross-scope/unverified refs NEVER enter follow-up
      if (typeof ctx?.resolveRef === 'function' || ctx?.refs) {
        const check = resolveScopedRef(ref, {
          ...ctx,
          session_id: activeSessionId,
          message_id: resolvedMid,
          presentation_key: resolvedPkey,
        });
        if (!check.resolved || check.is_candidate) continue;
        if (!records.some(r => r?.ref === ref)) records.push(check);
      }
      seen.add(ref);
      validRefs.push(ref);
    }

    if (!validRefs.length) return null;
    const copy = getCopy(ctx, doc);
    const resolvedEntity = pickNonEmptyString(entity, selectedEntity, records.find(r => r?.entity)?.entity) || null;
    const detail = {
      prompt_hint: buildFollowupHint(records, resolvedEntity, copy),
      selected_refs: validRefs,
      entity: resolvedEntity,
      session_id: activeSessionId,
      message_id: messageId || activeMessageId || null,
      ...(resolvedPkey ? { presentation_key: resolvedPkey } : {}),
    };

    emitEvent(root, RESEARCH_EVENTS.EVIDENCE_FOLLOWUP, detail, ctx);
    if (typeof ctx?.onFollowup === 'function') {
      try {
        ctx.onFollowup(detail);
      } catch {
        // Ignore host error
      }
    }
    return detail;
  }

  function onClick(ev) {
    if (disposed) return;
    const target = ev?.target;
    if (!target || typeof target.closest !== 'function') return;

    // 1. Toggle Sources Panel open/closed
    const sourcesToggle = target.closest('[data-research-sources-toggle]');
    if (sourcesToggle) {
      const panel = sourcesToggle.closest('[data-research-sources]');
      if (!panel) return;
      const nextOpen = panel.getAttribute?.('data-state') !== 'open';
      panel.setAttribute?.('data-state', nextOpen ? 'open' : 'closed');
      sourcesToggle.setAttribute?.('aria-expanded', nextOpen ? 'true' : 'false');
      const body = panel.querySelector?.('[data-research-panel-body]');
      if (body) {
        body.hidden = !nextOpen;
        if (nextOpen) body.removeAttribute?.('hidden');
        else body.setAttribute?.('hidden', '');
        body.setAttribute?.('data-state', nextOpen ? 'open' : 'closed');
      }
      return;
    }

    // 2. Toggle Supplementary Candidates sub-panel
    const candToggle = target.closest('[data-research-candidates-toggle]');
    if (candToggle) {
      const section = candToggle.closest('[data-research-section="supplementary"]');
      if (!section) return;
      const nextOpen = section.getAttribute?.('data-state') !== 'open';
      section.setAttribute?.('data-state', nextOpen ? 'open' : 'closed');
      candToggle.setAttribute?.('aria-expanded', nextOpen ? 'true' : 'false');
      const body = section.querySelector?.('[data-research-candidates-body]');
      if (body) {
        body.hidden = !nextOpen;
        if (nextOpen) body.removeAttribute?.('hidden');
        else body.setAttribute?.('hidden', '');
      }
      return;
    }

    // 3. Inline Citation click -> dispatch mimi:sources-open & expand/focus source
    const citeBtn = target.closest('[data-research-cite]');
    if (citeBtn && citeBtn.getAttribute?.('data-research-cite') !== 'unverified') {
      const ref = citeBtn.getAttribute?.('data-ref') || '';
      const citeSid = citeBtn.getAttribute?.('data-session-id') || '';
      const citeMid = citeBtn.getAttribute?.('data-message-id') || '';
      const citePkey = citeBtn.getAttribute?.('data-presentation-key') || '';
      if (!isSessionMatch(citeSid)) return;
      const refs = parseRefList(citeBtn.getAttribute?.('data-refs') || ref);
      const detail = {
        refs: refs.length ? refs : [ref],
        session_id: citeSid || activeSessionId,
        message_id: citeMid || null,
        ...(citePkey ? { presentation_key: citePkey } : {}),
        focus_ref: ref,
      };
      emitEvent(citeBtn, RESEARCH_EVENTS.SOURCES_OPEN, detail, ctx);
      focusSourceInPanel(ref, citeMid, citePkey);
      return;
    }

    // 4. Thumbnail / image preview inside Sources Panel -> dispatch mimi:media-open
    const imgBtn = target.closest('[data-research-open-image]');
    if (imgBtn) {
      const imgSid = imgBtn.getAttribute?.('data-session-id') || '';
      const imgMid = imgBtn.getAttribute?.('data-message-id') || '';
      const imgPkey = imgBtn.getAttribute?.('data-presentation-key') || '';
      if (!isSessionMatch(imgSid)) return;

      // Gather sibling image buttons in the same sources panel for Prev/Next gallery support
      const panel = imgBtn.closest('[data-research-sources]');
      const allImgBtns = panel?.querySelectorAll
        ? [...panel.querySelectorAll('[data-research-open-image]')]
        : [imgBtn];
      const items = allImgBtns.map(btn => {
        const pkey = btn.getAttribute?.('data-presentation-key') || imgPkey;
        return {
          ref: btn.getAttribute?.('data-ref') || '',
          src: btn.getAttribute?.('data-src') || '',
          thumb: btn.getAttribute?.('data-thumb') || '',
          title: btn.getAttribute?.('data-title') || '',
          caption: btn.getAttribute?.('data-caption') || '',
          source_ref: btn.getAttribute?.('data-source-ref') || '',
          source_url: btn.getAttribute?.('data-source-url') || '',
          entity: btn.getAttribute?.('data-entity') || '',
          read_depth: btn.getAttribute?.('data-read-depth') || '',
          session_id: btn.getAttribute?.('data-session-id') || activeSessionId,
          message_id: btn.getAttribute?.('data-message-id') || imgMid,
          ...(pkey ? { presentation_key: pkey } : {}),
        };
      });
      const idx = Math.max(0, allImgBtns.indexOf(imgBtn));
      const cur = items[idx] || items[0];
      const detail = {
        ...cur,
        items,
        index: idx,
      };
      emitEvent(imgBtn, RESEARCH_EVENTS.MEDIA_OPEN, detail, ctx);
      return;
    }

    // 5. Select / deselect ref for follow-up
    const selectBtn = target.closest('[data-research-select-ref]');
    if (selectBtn) {
      const panel = selectBtn.closest('[data-research-sources]');
      const panelSid = panel?.getAttribute?.('data-session-id') || '';
      if (!isSessionMatch(panelSid)) return;
      const ref = selectBtn.getAttribute?.('data-research-select-ref') || '';
      if (!isValidScopedRef(ref)) return;

      if (selectedMap.has(ref)) {
        selectedMap.delete(ref);
      } else {
        const entity = selectBtn.getAttribute?.('data-entity') || panel?.getAttribute?.('data-entity') || '';
        const title = selectBtn.getAttribute?.('data-title') || '';
        const mid = panel?.getAttribute?.('data-message-id') || '';
        const pkey = panel?.getAttribute?.('data-presentation-key') || '';
        selectedMap.set(ref, { ref, title, entity, message_id: mid, presentation_key: pkey });
        if (entity) selectedEntity = entity;
        if (mid) activeMessageId = mid;
        if (pkey) activePresentationKey = pkey;
      }
      if (selectedMap.size === 0) {
        selectedEntity = null;
        activeMessageId = '';
        activePresentationKey = '';
      }
      syncSelectionDom();
      return;
    }

    // 6. Clear selection button
    if (target.closest('[data-research-clear-selection]')) {
      clearSelection();
      return;
    }

    // 7. Follow-up with multi-selected refs
    const followupBarBtn = target.closest('[data-research-followup]');
    if (followupBarBtn) {
      const sid = followupBarBtn.getAttribute?.('data-session-id') || '';
      if (!isSessionMatch(sid)) return;
      const mid = followupBarBtn.getAttribute?.('data-message-id') || activeMessageId;
      const pkey = followupBarBtn.getAttribute?.('data-presentation-key') || activePresentationKey;
      const entity = followupBarBtn.getAttribute?.('data-entity') || selectedEntity;
      const records = [...selectedMap.values()];
      const refs = records.map(r => r.ref);
      emitFollowup(refs, { entity, messageId: mid, presentationKey: pkey, records });
      return;
    }

    // 8. One-click follow-up on a single source item
    const itemFollowupBtn = target.closest('[data-research-followup-item]');
    if (itemFollowupBtn) {
      const sid = itemFollowupBtn.getAttribute?.('data-session-id') || '';
      if (!isSessionMatch(sid)) return;
      const ref = itemFollowupBtn.getAttribute?.('data-ref') || '';
      const entity = itemFollowupBtn.getAttribute?.('data-entity') || '';
      const title = itemFollowupBtn.getAttribute?.('data-title') || '';
      const mid = itemFollowupBtn.getAttribute?.('data-message-id') || '';
      const pkey = itemFollowupBtn.getAttribute?.('data-presentation-key') || '';
      emitFollowup([ref], { entity, messageId: mid, presentationKey: pkey, records: [{ ref, title, entity }] });
    }
  }

  function onMediaOpen(ev) {
    if (disposed) return;
    const detail = ev?.detail;
    if (!detail || typeof detail !== 'object') return;
    openLightboxForPayload(detail, { dedupBurst: true });
  }

  function onSourcesOpen(ev) {
    if (disposed) return;
    const detail = ev?.detail;
    if (!detail || typeof detail !== 'object') return;
    if (!isSessionMatch(detail.session_id)) return;
    focusSourceInPanel(detail.focus_ref || detail.refs?.[0] || '', detail.message_id || '', detail.presentation_key || '');
  }

  function onSessionChangeEvent(ev) {
    const nextSid = ev?.detail?.session_id ?? ev?.session_id ?? '';
    setSession(nextSid);
  }

  function onCancelEvent(ev) {
    const eventSid = ev?.detail?.session_id ?? ev?.session_id ?? '';
    if (!eventSid || isSessionMatch(eventSid)) {
      cancel('cancelled');
    }
  }

  root.addEventListener('click', onClick);
  root.addEventListener(RESEARCH_EVENTS.MEDIA_OPEN, onMediaOpen);
  root.addEventListener(RESEARCH_EVENTS.SOURCES_OPEN, onSourcesOpen);
  root.addEventListener(RESEARCH_EVENTS.SESSION_CHANGE, onSessionChangeEvent);
  root.addEventListener(RESEARCH_EVENTS.RUN_CANCEL, onCancelEvent);
  root.addEventListener(RESEARCH_EVENTS.RESEARCH_RESET, onCancelEvent);

  const busUnsubs = [];
  if (typeof ctx?.on === 'function') {
    const sub = (name, fn) => {
      try {
        const unsub = ctx.on(name, fn);
        if (typeof unsub === 'function') busUnsubs.push(unsub);
      } catch {
        // Ignore if host event bus rejects optional topic
      }
    };
    sub('chat:session', payload => setSession(payload?.session_id || ''));
    sub('run.cancelled', payload => {
      if (!payload?.session_id || isSessionMatch(payload.session_id)) cancel('run.cancelled');
    });
    sub('turn.cancelled', payload => {
      if (!payload?.session_id || isSessionMatch(payload.session_id)) cancel('turn.cancelled');
    });
    sub('chat:cancel', payload => {
      if (!payload?.session_id || isSessionMatch(payload.session_id)) cancel('chat:cancel');
    });
    sub('auth:retired', () => reset('auth:retired'));
    sub(RESEARCH_EVENTS.MEDIA_OPEN, payload => openLightboxForPayload(payload));
    sub(RESEARCH_EVENTS.SOURCES_OPEN, payload => {
      if (payload && isSessionMatch(payload.session_id)) {
        focusSourceInPanel(payload.focus_ref || payload.refs?.[0] || '', payload.message_id || '');
      }
    });
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    reset('dispose');
    root.removeEventListener?.('click', onClick);
    root.removeEventListener?.(RESEARCH_EVENTS.MEDIA_OPEN, onMediaOpen);
    root.removeEventListener?.(RESEARCH_EVENTS.SOURCES_OPEN, onSourcesOpen);
    root.removeEventListener?.(RESEARCH_EVENTS.SESSION_CHANGE, onSessionChangeEvent);
    root.removeEventListener?.(RESEARCH_EVENTS.RUN_CANCEL, onCancelEvent);
    root.removeEventListener?.(RESEARCH_EVENTS.RESEARCH_RESET, onCancelEvent);
    while (busUnsubs.length) {
      const unsub = busUnsubs.pop();
      try {
        unsub();
      } catch {
        // Ignore cleanup errors
      }
    }
    if (boundRoots.get(root) === api) {
      boundRoots.delete(root);
    }
  }

  const api = {
    setSession,
    cancel,
    reset,
    openLightbox: openLightboxForPayload,
    getState() {
      return {
        sessionId: activeSessionId,
        selectedRefs: [...selectedMap.keys()],
        selectedEntity,
        lightboxOpen: Boolean(activeLightbox && activeLightbox.getState().open),
        lightboxState: activeLightbox ? activeLightbox.getState() : null,
        disposed,
      };
    },
    dispose,
    destroy: dispose,
  };

  boundRoots.set(root, api);
  return api;
}

export default {
  RESEARCH_EVENTS,
  READ_DEPTHS,
  renderInlineCite,
  renderSourcesPanel,
  openImageLightbox,
  bindResearchInteractions,
  renderPlainResearchSummary,
  resolveScopedRef,
  isValidScopedRef,
};
