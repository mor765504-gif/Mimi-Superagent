// VNext16 W09 · GenUI Artifacts, GitHub Structured Cards & Static App Sandbox Leaf
// Implements SEAM-V16 S3/S4 exports:
//   renderArtifactCard(props, ctx)
//   renderGithubCard(props, ctx)
//   renderAppArtifact(props, ctx)
//   bindArtifactActions(root, ctx)

import { language } from '../../i18n.js';
import {
  escapeHTML,
  isSafeApiUrl,
  isSafeHttpUrl,
  isRawHostPath,
  formatByteSize,
  computeSha256Hex,
  expectedArtifactSha256,
  verifyArtifactIntegrity,
  normalizeArtifactRecord,
  createArtifactVersionStore,
  createRichArtifactPreview,
  createUnifiedArtifactPreview,
  decodeBase64Bytes,
} from '../../workshop/artifacts.js';
import { getMimiResourceController } from '../../dsh_resources/mimi-router.js';
import {
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  assessMcpAppResource,
  adaptMcpAppToNativeGenui,
} from './mcp-apps-adapter.js';

export {
  computeSha256Hex,
  createArtifactVersionStore,
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  assessMcpAppResource,
  adaptMcpAppToNativeGenui,
};

const e = escapeHTML;
const tr = (doc, zh, en) => (language(doc) === 'en' ? en : zh);

function getDoc(ctx) {
  return ctx?.doc || ctx?.root?.ownerDocument || globalThis.document;
}

function getIdentity(ctx) {
  const id = ctx?.identity || ctx || {};
  return {
    session_id: id.session_id ? String(id.session_id) : '',
    message_id: id.message_id != null ? String(id.message_id) : '',
    presentation_key: id.presentation_key ? String(id.presentation_key) : '',
    run_id: id.run_id ? String(id.run_id) : '',
    block_id: id.block_id ? String(id.block_id) : '',
  };
}

/**
 * Resolve a scoped ref (`src:...`, `img:...`, `evd:...`, etc.) via `ctx.resolveRef` or `ctx.refs`.
 * Cross-scope, missing, or unverified entries ALWAYS return `{ verified: false, record: null }`.
 */
export function resolveScopedRef(refId, ctx = {}) {
  if (typeof refId !== 'string' || !refId.trim()) {
    return { ref: null, verified: false, reason: 'missing_ref', record: null };
  }
  const ref = refId.trim();
  let resolved = null;
  try {
    if (typeof ctx?.resolveRef === 'function') {
      resolved = ctx.resolveRef(ref, ctx.identity || undefined);
    } else if (ctx?.refs instanceof Map) {
      resolved = ctx.refs.get(ref) ?? null;
    } else if (ctx?.refs && typeof ctx.refs === 'object' && Object.prototype.hasOwnProperty.call(ctx.refs, ref)) {
      resolved = ctx.refs[ref];
    }
  } catch {
    return { ref, verified: false, reason: 'resolver_error', record: null };
  }

  if (!resolved || typeof resolved !== 'object') {
    return { ref, verified: false, reason: 'unresolvable', record: null };
  }
  if (resolved.unverified === true || resolved.status === 'unverified' || resolved.error) {
    return { ref, verified: false, reason: 'unverified', record: resolved };
  }
  const identity = getIdentity(ctx);
  if (identity.session_id && resolved.session_id && String(resolved.session_id) !== identity.session_id) {
    return { ref, verified: false, reason: 'scope_mismatch', record: null };
  }
  return { ref, verified: true, reason: 'resolved', record: resolved };
}

function safeJsonAttr(obj) {
  return e(JSON.stringify(obj));
}

function parseJsonAttr(raw) {
  if (typeof raw !== 'string' || !raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function formatShortSha(sha) {
  if (typeof sha !== 'string' || !sha.trim()) return null;
  return `sha256:${sha.trim().slice(0, 8)}`;
}

function artifactStatusTone(status, verified, authorityReason) {
  const s = String(status || '').toLowerCase();
  if (s === 'missing' || authorityReason === 'missing_file' || s === 'integrity_failed') return 'bad';
  if (!verified) return 'unverified';
  if (['ready', 'verified', 'bound', 'registered', 'delivered', 'succeeded', 'active', 'ok'].includes(s)) return 'ok';
  if (['pending', 'running', 'streaming', 'accepted'].includes(s)) return 'busy';
  if (['failed', 'error', 'denied', 'expired', 'remote_unavailable'].includes(s)) return 'bad';
  return 'neutral';
}

function artifactStatusLabel(status, verified, authorityReason, doc) {
  const s = String(status || '').toLowerCase();
  if (s === 'missing' || authorityReason === 'missing_file') {
    return tr(doc, '文件缺失', 'File missing');
  }
  if (s === 'integrity_failed') {
    return tr(doc, '校验失败', 'Hash mismatch');
  }
  if (!verified) {
    if (authorityReason === 'raw_host_path_rejected') return tr(doc, '未核验（拒绝本地路径）', 'Unverified (host path rejected)');
    if (authorityReason === 'remote_unavailable') return tr(doc, '远端不可用', 'Remote unavailable');
    return tr(doc, '未核验', 'Unverified');
  }
  const map = {
    bound: tr(doc, '已绑定', 'Bound'),
    verified: tr(doc, '已核验', 'Verified'),
    registered: tr(doc, '已登记', 'Registered'),
    ready: tr(doc, '可用', 'Ready'),
    delivered: tr(doc, '已交付', 'Delivered'),
    active: tr(doc, '可用', 'Active'),
  };
  return map[s] || String(status || tr(doc, '可用', 'Ready'));
}

/**
 * Build a follow-up prompt payload for "continue processing" an artifact.
 * Routes ONLY through existing composer/turn hooks (SEAM-V16 S3 `mimi:evidence-followup`).
 */
export function buildArtifactFollowupDetail(meta, ctx = {}) {
  const doc = getDoc(ctx);
  const identity = getIdentity(ctx);
  const name = meta?.name || tr(doc, '该产物', 'this artifact');
  const refs = [];
  if (meta?.ref) refs.push(meta.ref);
  if (meta?.output_ref && !refs.includes(meta.output_ref)) refs.push(meta.output_ref);
  const refTag = meta?.ref || meta?.material_id || meta?.output_ref || '';
  const verSuffix = meta?.version ? ` @${meta.version}` : '';
  const sessionId = meta?.session_id || identity.session_id || '';
  const messageId = meta?.message_id || identity.message_id || '';
  const requestKey =
    meta?.request_key ||
    JSON.stringify([sessionId, messageId, refTag || name, meta?.version || '', meta?.sha256 || '']);
  const promptHint =
    meta?.prompt_hint ||
    tr(
      doc,
      `继续处理产物「${name}${verSuffix}」${refTag ? `（${refTag}）` : ''}：`,
      `Continue working with artifact "${name}${verSuffix}"${refTag ? ` (${refTag})` : ''}: `,
    );
  return {
    prompt_hint: promptHint,
    selected_refs: refs,
    entity: name,
    request_key: requestKey,
    artifact: {
      ref: meta?.ref || null,
      material_id: meta?.material_id || null,
      output_ref: meta?.output_ref || null,
      task_id: meta?.task_id || null,
      name: meta?.name || null,
      mime: meta?.mime || null,
      bytes: meta?.bytes ?? null,
      version: meta?.version || null,
      version_count: Array.isArray(meta?.versions) ? meta.versions.length : (meta?.version ? 1 : 0),
      status: meta?.status || null,
      sha256: meta?.sha256 || null,
    },
    session_id: sessionId,
    message_id: messageId,
  };
}

/**
 * S3/S4: Render a normal-chat Artifact card backed by authorized Workshop / MaterialRef / ResultCapsule provenance.
 */
export function renderArtifactCard(props = {}, ctx = {}) {
  const doc = getDoc(ctx);
  const identity = getIdentity(ctx);
  const live = Boolean(ctx?.live || props?.open);

  const refCheck = props?.ref ? resolveScopedRef(props.ref, ctx) : null;
  const resolvedCandidate = refCheck?.verified
    ? refCheck.record
    : (refCheck?.record && (refCheck.record.missing === true || String(refCheck.record.status || '').toLowerCase() === 'missing')
      ? refCheck.record
      : null);
  const normalized = normalizeArtifactRecord(props, {
    resolvedRef: resolvedCandidate,
  });

  const versions = Array.isArray(normalized.versions) ? normalized.versions : [];
  let activeVersionIndex = versions.length > 0 ? versions.length - 1 : -1;
  if (versions.length > 0) {
    if (Number.isInteger(props?.active_version_index) && props.active_version_index >= 0 && props.active_version_index < versions.length) {
      activeVersionIndex = props.active_version_index;
    } else if (normalized.version) {
      const idxByVer = versions.findIndex(v => v.version === normalized.version);
      if (idxByVer >= 0) activeVersionIndex = idxByVer;
    }
  }
  const activeVer = activeVersionIndex >= 0 ? versions[activeVersionIndex] : null;
  const effectiveVersion = activeVer?.version || normalized.version;
  const effectiveBytes = activeVer?.bytes ?? normalized.bytes;
  const effectiveBytesLabel = activeVer?.bytes_label || normalized.bytes_label;
  const effectiveSha = activeVer?.sha256 || normalized.sha256;

  const tone = artifactStatusTone(normalized.status, normalized.verified, normalized.authority_reason);
  const statusText = artifactStatusLabel(normalized.status, normalized.verified, normalized.authority_reason, doc);
  const displayName = normalized.has_raw_host_path
    ? tr(doc, '未授权本地路径（已屏蔽）', 'Unauthorized host path (blocked)')
    : normalized.name || tr(doc, '未命名产物', 'Untitled artifact');

  const mimeText = normalized.mime || 'UNKNOWN';
  const sizeText = effectiveBytesLabel || 'UNKNOWN';
  const shortSha = formatShortSha(effectiveSha);

  const inlinePayload = normalized.verified
    ? {
        ref: activeVer?.ref || normalized.ref,
        material_id: activeVer?.material_id || normalized.material_id,
        output_ref: activeVer?.output_ref || normalized.output_ref,
        task_id: activeVer?.task_id || normalized.task_id,
        name: activeVer?.name || normalized.name,
        mime: activeVer?.mime || normalized.mime,
        bytes: effectiveBytes,
        version: effectiveVersion,
        versions: versions.length > 0 ? versions : undefined,
        active_version_index: activeVersionIndex >= 0 ? activeVersionIndex : undefined,
        view_mode: props?.sandbox_html === true ? 'sandbox' : 'source',
        status: normalized.status,
        sha256: effectiveSha,
        preview_url: activeVer?.preview_url || normalized.preview_url,
        download_url: activeVer?.download_url || normalized.download_url,
        material_ref: activeVer?.material_ref || normalized.material_ref,
        result_capsule: activeVer?.result_capsule || normalized.result_capsule,
        content_base64: activeVer?.content_base64 ?? normalized.content_base64,
        content: activeVer?.content ?? normalized.content,
        session_id: identity.session_id,
        message_id: identity.message_id,
      }
    : null;

  const metaChips = [
    `<span class="gu-art-chip" data-art-meta-mime title="MIME">${e(mimeText)}</span>`,
    `<span class="gu-art-chip" data-art-meta-bytes title="${e(tr(doc, '文件大小', 'File size'))}">${e(sizeText)}</span>`,
  ];
  if (effectiveVersion) {
    metaChips.push(`<span class="gu-art-chip" data-art-meta-version>${e(effectiveVersion)}</span>`);
  }
  if (normalized.verified && (normalized.ref || normalized.material_id || shortSha)) {
    const idLabel = normalized.ref || normalized.material_id || shortSha;
    metaChips.push(`<span class="gu-art-chip gu-art-chip-mono" data-art-meta-id>${e(idLabel)}</span>`);
  }

  let versionBarHtml = '';
  if (normalized.verified && versions.length > 1) {
    const pills = versions
      .map(
        (ver, idx) =>
          `<button type="button" class="gu-art-ver-pill${idx === activeVersionIndex ? ' is-active' : ''}" data-art-act="version-select" data-version-index="${idx}" aria-pressed="${idx === activeVersionIndex ? 'true' : 'false'}"${live ? ' disabled' : ''}>${e(ver.label || ver.version)}</button>`,
      )
      .join('');
    versionBarHtml =
      `<div class="gu-art-versions" data-art-versions role="group" aria-label="${e(tr(doc, '版本历史', 'Version history'))}">` +
      `<button type="button" class="gu-art-btn gu-art-btn-sm gu-art-ver-nav" data-art-act="version-prev" aria-label="${e(tr(doc, '上一版本', 'Previous version'))}"${activeVersionIndex <= 0 || live ? ' disabled' : ''}>‹</button>` +
      `<div class="gu-art-ver-pills">${pills}</div>` +
      `<button type="button" class="gu-art-btn gu-art-btn-sm gu-art-ver-nav" data-art-act="version-next" aria-label="${e(tr(doc, '下一版本', 'Next version'))}"${activeVersionIndex >= versions.length - 1 || live ? ' disabled' : ''}>›</button>` +
      `<span class="gu-art-ver-status" data-art-ver-indicator>${e(`${activeVersionIndex + 1} / ${versions.length}`)}</span>` +
      `</div>`;
  }

  let initialPreviewHtml = '';
  let previewExpanded = false;
  if (normalized.verified && props?.expanded === true && normalized.can_inline_preview) {
    try {
      // Only pre-render inline text/json/code or same-origin URLs synchronously; avoid leaking unmanaged blob URLs during pure string render.
      if (inlinePayload.content !== null || (inlinePayload.preview_url && (normalized.category === 'image' || normalized.category === 'pdf'))) {
        const rendered = createRichArtifactPreview(inlinePayload, { doc, sandboxHtml: props?.sandbox_html === true });
        if (!rendered.dispose) {
          initialPreviewHtml = rendered.html;
          previewExpanded = true;
        }
      }
    } catch {
      // Fall back cleanly to on-demand preview click.
    }
  }

  let warningHtml = '';
  if (normalized.status === 'missing' || normalized.authority_reason === 'missing_file') {
    const missingMsg = tr(
      doc,
      '绑定的原件文件缺失或已被移除，无法预览或下载。',
      'The bound artifact file is missing or unavailable; preview and download have failed.',
    );
    warningHtml = `<p class="gu-art-note gu-art-error" role="alert" data-art-error-code="ARTIFACT_FILE_MISSING" data-art-missing-note>${e(missingMsg)}</p>`;
  } else if (!normalized.verified) {
    const msg = normalized.has_raw_host_path
      ? tr(doc, '检测到原始宿主路径，未绑定授权材料引用；不会假装文件已生成或打开本地路径。', 'Raw host path detected without an authorized material binding. Local paths are never opened or presented as generated.')
      : tr(doc, '缺少已核验的材料引用或产物回执，当前仅显示声明信息；不可预览或下载。', 'Missing verified material binding or receipt. Showing declared metadata only; preview and download are disabled.');
    warningHtml = `<p class="gu-art-note" role="status" data-art-unverified-note>${e(msg)}</p>`;
  } else if (!normalized.previewable) {
    warningHtml = `<p class="gu-art-note" data-art-binary-note>${e(tr(doc, '该格式不支持在线预览，可直接下载授权原件。', 'Inline preview is not supported for this format. Download the authorized original instead.'))}</p>`;
  }

  const actions = [];
  if (normalized.verified) {
    const previewDisabled = !normalized.can_inline_preview || live;
    actions.push(
      `<button type="button" class="gu-art-btn${previewExpanded ? ' is-active' : ''}" data-art-act="preview" aria-expanded="${previewExpanded ? 'true' : 'false'}"${previewDisabled ? ' disabled' : ''}>${e(previewExpanded ? tr(doc, '收起预览', 'Hide preview') : tr(doc, '预览', 'Preview'))}</button>`,
    );

    if (normalized.category === 'html' && (props?.allow_live_html === true || props?.sandbox_html === true)) {
      const modeNow = props?.sandbox_html === true ? 'sandbox' : 'source';
      actions.push(
        `<button type="button" class="gu-art-btn" data-art-act="view-mode" data-view-mode="${e(modeNow)}"${live ? ' disabled' : ''}>${e(modeNow === 'sandbox' ? tr(doc, '查看源码', 'View source') : tr(doc, '沙箱渲染', 'Render HTML'))}</button>`,
      );
    }

    if (normalized.can_download) {
      const dlUrl = inlinePayload.download_url;
      if (dlUrl && !inlinePayload.content_base64 && inlinePayload.content === null) {
        actions.push(
          `<a class="gu-art-btn" data-art-act="download" href="${e(dlUrl)}" download="${e(inlinePayload.name || 'artifact')}" target="_blank" rel="noopener noreferrer">${e(tr(doc, '下载原件', 'Download original'))}</a>`,
        );
      } else {
        actions.push(
          `<button type="button" class="gu-art-btn" data-art-act="download"${live ? ' disabled' : ''}>${e(tr(doc, '下载原件', 'Download original'))}</button>`,
        );
      }
    }

    actions.push(
      `<button type="button" class="gu-art-btn primary" data-art-act="continue"${live ? ' disabled' : ''}>${e(tr(doc, '继续处理', 'Continue processing'))}</button>`,
    );
  }

  return (
    `<article class="gu-art-card" data-gu-artifact` +
    ` data-artifact-verified="${normalized.verified ? 'true' : 'false'}"` +
    ` data-authority-reason="${e(normalized.authority_reason)}"` +
    ` data-artifact-category="${e(normalized.category)}"` +
    ` data-artifact-status="${e(normalized.status)}"` +
    (normalized.ref ? ` data-artifact-ref="${e(normalized.ref)}"` : '') +
    (normalized.material_id ? ` data-material-id="${e(normalized.material_id)}"` : '') +
    (normalized.name && !normalized.has_raw_host_path ? ` data-artifact-name="${e(normalized.name)}"` : '') +
    (normalized.mime ? ` data-artifact-mime="${e(normalized.mime)}"` : '') +
    (effectiveBytes !== null ? ` data-artifact-bytes="${e(effectiveBytes)}"` : '') +
    (effectiveVersion ? ` data-artifact-version="${e(effectiveVersion)}"` : '') +
    (effectiveSha ? ` data-artifact-sha256="${e(effectiveSha)}"` : '') +
    (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
    (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
    (inlinePayload ? ` data-art-payload="${safeJsonAttr(inlinePayload)}"` : '') +
    `>` +
    `<header class="gu-art-head">` +
    `<span class="gu-art-kind" data-category="${e(normalized.category)}" aria-hidden="true">${e(normalized.badge)}</span>` +
    `<div class="gu-art-title-wrap">` +
    `<strong class="gu-art-name" title="${e(displayName)}">${e(displayName)}</strong>` +
    `<div class="gu-art-meta">${metaChips.join('')}</div>` +
    `</div>` +
    `<span class="gu-art-badge" data-tone="${e(tone)}">${e(statusText)}</span>` +
    `</header>` +
    versionBarHtml +
    (normalized.summary ? `<p class="gu-art-summary">${e(normalized.summary)}</p>` : '') +
    warningHtml +
    (actions.length ? `<div class="gu-art-actions">${actions.join('')}</div>` : '') +
    `<div class="gu-art-preview" data-art-preview-slot${previewExpanded ? '' : ' hidden'}>${initialPreviewHtml}</div>` +
    `</article>`
  );
}

/* ---------- GitHub Structured Cards (repo / pr / check / issue) ---------- */

const GITHUB_KINDS = new Set(['repo', 'pr', 'check', 'issue']);

function githubKindLabel(kind, doc) {
  const labels = {
    repo: tr(doc, '仓库', 'Repository'),
    pr: tr(doc, '拉取请求', 'Pull Request'),
    check: tr(doc, '检查', 'Check'),
    issue: tr(doc, '议题', 'Issue'),
  };
  return labels[kind] || tr(doc, 'GitHub', 'GitHub');
}

function githubStatusTone(status) {
  const s = String(status || '').trim().toLowerCase();
  if (!s || s === 'unknown' || s === 'unverified') return 'unverified';
  if (['open', 'passed', 'pass', 'success', 'passing', 'merged', 'completed', 'approved'].includes(s)) return 'ok';
  if (['failed', 'fail', 'failure', 'error', 'timed_out', 'action_required', 'changes_requested', 'cancelled'].includes(s)) return 'bad';
  if (['pending', 'running', 'queued', 'in_progress', 'draft'].includes(s)) return 'busy';
  if (['closed', 'skipped', 'neutral'].includes(s)) return 'neutral';
  return 'neutral';
}

function normalizeCheckItems(checks) {
  if (!Array.isArray(checks)) return [];
  return checks
    .filter(item => item && typeof item === 'object')
    .map(item => {
      const name = String(item.name || item.context || item.title || '').trim();
      const rawStatus = String(item.conclusion || item.status || item.state || 'unknown').trim();
      const url = isSafeHttpUrl(item.url || item.details_url || item.html_url) ? String(item.url || item.details_url || item.html_url).trim() : null;
      return { name: name || 'UNKNOWN', status: rawStatus, tone: githubStatusTone(rawStatus), url };
    });
}

/**
 * S3/S4: Render a structured GitHub card (`repo`, `pr`, `check`, `issue`).
 * Retains fixed `source_ref` / `image_ref` and real URL/branch/status/checks; degrades cleanly when unverified.
 */
export function renderGithubCard(props = {}, ctx = {}) {
  const doc = getDoc(ctx);
  const identity = getIdentity(ctx);
  const rawKind = String(props?.kind || 'repo').trim().toLowerCase();
  const kind = GITHUB_KINDS.has(rawKind) ? rawKind : 'repo';

  const sourceRefStr = typeof props?.source_ref === 'string' && props.source_ref.trim() ? props.source_ref.trim() : null;
  const imageRefStr = typeof props?.image_ref === 'string' && props.image_ref.trim() ? props.image_ref.trim() : null;

  const sourceCheck = sourceRefStr ? resolveScopedRef(sourceRefStr, ctx) : { ref: null, verified: false, reason: 'missing_ref', record: null };
  const imageCheck = imageRefStr ? resolveScopedRef(imageRefStr, ctx) : { ref: null, verified: false, reason: 'missing_ref', record: null };

  const sourceVerified = Boolean(sourceCheck.verified);
  const resolvedSourceUrl = sourceVerified && isSafeHttpUrl(sourceCheck.record?.source_url)
    ? sourceCheck.record.source_url.trim()
    : null;
  const declaredUrl = isSafeHttpUrl(props?.url) ? props.url.trim() : null;
  // Prefer canonical host-bound source_url over model-declared url when source_ref is verified.
  const linkUrl = resolvedSourceUrl || declaredUrl;

  const title = String(props?.title || sourceCheck.record?.title || props?.repo || tr(doc, 'GitHub 项目', 'GitHub item')).trim();
  const repo = typeof props?.repo === 'string' && props.repo.trim() ? props.repo.trim() : null;
  const numberRaw = props?.number != null && String(props.number).trim() !== '' ? String(props.number).trim().replace(/^#/, '') : null;
  const branch = typeof props?.branch === 'string' && props.branch.trim() ? props.branch.trim() : null;
  const baseBranch = typeof props?.base_branch === 'string' && props.base_branch.trim() ? props.base_branch.trim() : null;
  const status = typeof props?.status === 'string' && props.status.trim() ? props.status.trim() : null;
  const statusTone = status ? githubStatusTone(status) : 'unverified';
  const summary = typeof props?.summary === 'string' && props.summary.trim() ? props.summary.trim() : null;
  const sha = typeof props?.sha === 'string' && props.sha.trim() ? props.sha.trim().slice(0, 10) : null;
  const checks = normalizeCheckItems(props?.checks);

  // Screenshot bound via image_ref: NEVER swap or fabricate a URL.
  let screenshotHtml = '';
  let imageVerified = false;
  if (imageRefStr) {
    const imgRec = imageCheck.verified ? imageCheck.record : null;
    const remoteUnavailable = imgRec?.status === 'remote_unavailable';
    const rawImgSrc = imgRec?.material_ref?.preview_url || imgRec?.thumbnail_url || imgRec?.image_url || null;
    const safeImgSrc = !remoteUnavailable && (isSafeApiUrl(rawImgSrc) || isSafeHttpUrl(rawImgSrc)) ? rawImgSrc : null;
    const fullImgSrc = !remoteUnavailable && (isSafeApiUrl(imgRec?.image_url) || isSafeHttpUrl(imgRec?.image_url)) ? imgRec.image_url : safeImgSrc;

    if (imgRec && safeImgSrc) {
      imageVerified = true;
      const alt = imgRec.alt || imgRec.title || title;
      const caption = imgRec.caption || '';
      const mediaDetail = {
        ref: imageRefStr,
        src: fullImgSrc || safeImgSrc,
        thumb: safeImgSrc,
        title: imgRec.title || title,
        caption,
        source_ref: sourceRefStr || imgRec.source_ref || null,
        source_url: linkUrl || (isSafeHttpUrl(imgRec.source_url) ? imgRec.source_url : null),
        session_id: identity.session_id,
        message_id: identity.message_id,
      };
      screenshotHtml =
        `<figure class="gu-gh-shot" data-image-ref="${e(imageRefStr)}" data-image-verified="true">` +
        `<button type="button" class="gu-gh-shot-btn" data-gh-act="media" data-media-detail="${safeJsonAttr(mediaDetail)}" aria-label="${e(tr(doc, '查看绑定截图', 'Inspect bound screenshot'))}">` +
        `<img src="${e(safeImgSrc)}" alt="${e(alt)}" loading="lazy">` +
        `</button>` +
        (caption ? `<figcaption>${e(caption)}</figcaption>` : '') +
        `</figure>`;
    } else {
      const reasonText = remoteUnavailable
        ? tr(doc, `截图远端不可用（保留引用 ${imageRefStr}）`, `Screenshot remote unavailable (ref ${imageRefStr} retained)`)
        : tr(doc, `截图引用未核验（${imageRefStr}）`, `Unverified screenshot reference (${imageRefStr})`);
      screenshotHtml =
        `<div class="gu-gh-shot-fallback" role="status" data-image-ref="${e(imageRefStr)}" data-image-verified="false">` +
        `<span>${e(reasonText)}</span>` +
        `</div>`;
    }
  }

  const metaParts = [];
  if (repo) metaParts.push(`<span class="gu-art-chip gu-art-chip-mono" data-gh-repo>${e(repo)}${numberRaw ? `#${e(numberRaw)}` : ''}</span>`);
  else if (numberRaw) metaParts.push(`<span class="gu-art-chip gu-art-chip-mono">#${e(numberRaw)}</span>`);
  if (branch) {
    const branchLabel = baseBranch ? `${branch} → ${baseBranch}` : branch;
    metaParts.push(`<span class="gu-art-chip gu-art-chip-mono" data-gh-branch>${e(branchLabel)}</span>`);
  }
  if (sha) metaParts.push(`<span class="gu-art-chip gu-art-chip-mono" data-gh-sha>${e(sha)}</span>`);

  const checksHtml = checks.length
    ? `<ul class="gu-gh-checks" data-gh-checks>${checks
        .map(
          c =>
            `<li class="gu-gh-check-row" data-tone="${e(c.tone)}">` +
            `<span class="gu-gh-check-dot" aria-hidden="true"></span>` +
            `<span class="gu-gh-check-name">${c.url ? `<a href="${e(c.url)}" target="_blank" rel="noopener noreferrer">${e(c.name)}</a>` : e(c.name)}</span>` +
            `<span class="gu-art-badge" data-tone="${e(c.tone)}">${e(c.status)}</span>` +
            `</li>`,
        )
        .join('')}</ul>`
    : '';

  const fallbackBanner = !sourceVerified
    ? `<p class="gu-art-note" role="status" data-gh-unverified-note>${e(
        sourceRefStr
          ? tr(doc, `来源引用 ${sourceRefStr} 未通过当前会话核验，以下字段按未核验降级展示。`, `Source ref ${sourceRefStr} could not be verified in this session; displaying unverified fallback.`)
          : tr(doc, '未绑定已核验来源引用，请核对原始链接。', 'No verified source reference bound; verify against the original link.'),
      )}</p>`
    : '';

  const footerItems = [];
  if (linkUrl) {
    footerItems.push(
      `<a class="gu-art-btn" href="${e(linkUrl)}" target="_blank" rel="noopener noreferrer" data-gh-url data-url-verified="${sourceVerified && resolvedSourceUrl ? 'true' : 'false'}">${e(tr(doc, '在 GitHub 打开', 'Open on GitHub'))}</a>`,
    );
  }
  if (sourceRefStr) {
    footerItems.push(
      `<button type="button" class="gu-art-btn gu-art-btn-ref" data-gh-act="source" data-source-ref="${e(sourceRefStr)}" data-source-verified="${sourceVerified ? 'true' : 'false'}">${e(tr(doc, '出处', 'Source'))}: ${e(sourceRefStr)}</button>`,
    );
  }

  return (
    `<article class="gu-gh-card" data-gu-github` +
    ` data-gh-kind="${e(kind)}"` +
    ` data-source-verified="${sourceVerified ? 'true' : 'false'}"` +
    (sourceRefStr ? ` data-source-ref="${e(sourceRefStr)}"` : '') +
    (imageRefStr ? ` data-image-ref="${e(imageRefStr)}" data-image-verified="${imageVerified ? 'true' : 'false'}"` : '') +
    (status ? ` data-gh-status="${e(status)}"` : '') +
    (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
    (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
    `>` +
    `<header class="gu-art-head">` +
    `<span class="gu-gh-kind-pill" data-kind="${e(kind)}">${e(githubKindLabel(kind, doc))}</span>` +
    `<div class="gu-art-title-wrap">` +
    `<strong class="gu-art-name" title="${e(title)}">${e(title)}</strong>` +
    (metaParts.length ? `<div class="gu-art-meta">${metaParts.join('')}</div>` : '') +
    `</div>` +
    `<div class="gu-gh-badges">` +
    (status ? `<span class="gu-art-badge" data-tone="${e(statusTone)}">${e(status)}</span>` : '') +
    `<span class="gu-art-badge" data-tone="${sourceVerified ? 'ok' : 'unverified'}" data-gh-verify-badge>${e(sourceVerified ? tr(doc, '已绑定来源', 'Verified source') : tr(doc, '未核验', 'Unverified'))}</span>` +
    `</div>` +
    `</header>` +
    fallbackBanner +
    (summary ? `<p class="gu-art-summary">${e(summary)}</p>` : '') +
    checksHtml +
    screenshotHtml +
    (footerItems.length ? `<div class="gu-art-actions">${footerItems.join('')}</div>` : '') +
    `</article>`
  );
}

/* ---------- Sandboxed Static App Artifact ---------- */

const HEAVY_PROJECT_FILES_RE = /(?:^|\/)(?:package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|dockerfile|docker-compose\.ya?ml|pyproject\.toml|requirements\.txt|setup\.py|poetry\.lock|cargo\.toml|go\.mod|pom\.xml|build\.gradle|makefile|cmakelists\.txt|vite\.config\.[a-z]+|next\.config\.[a-z]+|webpack\.config\.[a-z]+|tsconfig\.json)$/i;
const NON_STATIC_SOURCE_RE = /\.(?:tsx?|jsx|py|rs|go|java|kt|rb|php|cs|cpp|c|h|sh|bash|zsh|dockerfile)$/i;
const HEAVY_RUNTIME_RE = /\b(?:node|nodejs|npm|pnpm|yarn|bun|python|pip|poetry|rust|cargo|go|golang|java|maven|gradle|docker|kubernetes|rails|ruby|php|dotnet|csharp|next|nextjs|nuxt|vite|webpack|parcel|rollup|esbuild|react|vue|svelte|angular|express|fastapi|django|flask|spring|prisma|postgres|mysql|redis|sqlite|electron|tauri)\b/i;

const FORBIDDEN_EXTERNAL_NET_RE = /(?:<script\b[^>]*\bsrc\s*=|<link\b[^>]*\bhref\s*=\s*["']?\s*(?:https?:|\/\/)|<iframe\b|<object\b|<embed\b|<form\b[^>]*\baction\s*=|\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b|\bEventSource\b|\bnavigator\.sendBeacon\b|@import\s+url\(\s*["']?(?:https?:|\/\/))/i;
const FORBIDDEN_BRIDGE_RE = /(?:\bwindow\.parent\b|\bparent\.document\b|\bwindow\.top\b|\btop\.location\b|\bwindow\.opener\b|\bwebkit\.messageHandlers\b|\bipcRenderer\b|\b__TAURI__\b|\bchrome\.runtime\b|\bparent\.postMessage\b)/i;

/**
 * Evaluate whether an App artifact is a compatible static HTML/CSS/JS bundle
 * or an out-of-scope / unsafe project that must NOT be mounted in an iframe.
 */
export function evaluateAppCompatibility(props = {}) {
  const reasons = [];
  const bundle = props?.bundle && typeof props.bundle === 'object' ? props.bundle : null;
  const html = typeof props?.html === 'string' ? props.html : typeof props?.raw === 'string' ? props.raw : typeof bundle?.html === 'string' ? bundle.html : '';
  const css = typeof props?.css === 'string' ? props.css : typeof bundle?.css === 'string' ? bundle.css : '';
  const js = typeof props?.js === 'string' ? props.js : typeof bundle?.js === 'string' ? bundle.js : '';

  const runtime = String(props?.runtime || '').trim();
  const framework = String(props?.framework || '').trim();
  const projectKind = String(props?.kind || props?.project_type || '').trim().toLowerCase();
  const dependencies = Array.isArray(props?.dependencies)
    ? props.dependencies.map(d => String(d).trim()).filter(Boolean)
    : props?.dependencies && typeof props.dependencies === 'object'
      ? Object.keys(props.dependencies)
      : [];
  const files = Array.isArray(props?.files) ? props.files.map(f => String(f?.path || f?.name || f || '').trim()).filter(Boolean) : [];

  if (props?.requires_build === true || props?.auto_build === true) {
    reasons.push('requires_build');
  }
  if (runtime && HEAVY_RUNTIME_RE.test(runtime)) {
    reasons.push(`runtime:${runtime}`);
  }
  if (framework && HEAVY_RUNTIME_RE.test(framework)) {
    reasons.push(`framework:${framework}`);
  }
  const heavyDeps = dependencies.filter(dep => HEAVY_RUNTIME_RE.test(dep));
  if (heavyDeps.length || dependencies.length > 0) {
    reasons.push(`dependencies:${(heavyDeps.length ? heavyDeps : dependencies).slice(0, 6).join(',')}`);
  }
  const heavyFiles = files.filter(f => HEAVY_PROJECT_FILES_RE.test(f) || NON_STATIC_SOURCE_RE.test(f));
  if (heavyFiles.length) {
    reasons.push(`project_files:${heavyFiles.slice(0, 4).join(',')}`);
  }
  if ((projectKind === 'repo' || projectKind === 'repository' || projectKind === 'fullstack') && !(html.trim() && !reasons.length)) {
    reasons.push('repository_project');
  }

  if (reasons.length) {
    return {
      runnable: false,
      kind: 'out_of_scope_project',
      reason_code: 'OUT_OF_SCOPE_PROJECT',
      reasons,
      dependencies,
      files,
      runtime: runtime || null,
      framework: framework || null,
    };
  }

  const combined = `${html}\n${css}\n${js}`;
  if (!combined.trim()) {
    return {
      runnable: false,
      kind: 'empty',
      reason_code: 'EMPTY_BUNDLE',
      reasons: ['empty_bundle'],
      dependencies,
      files,
      runtime: null,
      framework: null,
    };
  }

  if (FORBIDDEN_BRIDGE_RE.test(combined)) {
    return {
      runnable: false,
      kind: 'unsafe_bundle',
      reason_code: 'HOST_BRIDGE_FORBIDDEN',
      reasons: ['host_bridge_attempt'],
      dependencies,
      files,
      runtime: null,
      framework: null,
    };
  }

  if (FORBIDDEN_EXTERNAL_NET_RE.test(combined)) {
    return {
      runnable: false,
      kind: 'unsafe_bundle',
      reason_code: 'EXTERNAL_NETWORK_FORBIDDEN',
      reasons: ['external_network_or_embed'],
      dependencies,
      files,
      runtime: null,
      framework: null,
    };
  }

  return {
    runnable: true,
    kind: 'static_bundle',
    reason_code: 'OK',
    reasons: [],
    html,
    css,
    js,
    dependencies: [],
    files,
    runtime: null,
    framework: null,
  };
}

function sanitizeInlineStyleTag(css) {
  return String(css || '').replace(/<\/style/gi, '<\\/style');
}

function sanitizeInlineScriptTag(js) {
  return String(js || '').replace(/<\/script/gi, '<\\/script');
}

function extractBodyContent(html) {
  const source = String(html || '');
  const bodyMatch = source.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  if (!bodyMatch) {
    // Strip any meta CSP tags if a fragment tries to inject one.
    return source.replace(/<meta\b[^>]*http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/gi, '');
  }
  const headStyles = [];
  const headMatch = source.match(/<head\b[^>]*>([\s\S]*?)<\/head>/i);
  if (headMatch) {
    for (const m of headMatch[1].matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) {
      headStyles.push(m[1]);
    }
  }
  return {
    body: bodyMatch[1],
    extraCss: headStyles.join('\n'),
  };
}

/**
 * Construct a strict CSP-enforced static HTML srcdoc for the sandboxed iframe.
 */
export function buildSandboxedAppDoc({ html = '', css = '', js = '', doc = globalThis.document } = {}) {
  const cs =
    typeof getComputedStyle === 'function' && doc?.documentElement
      ? getComputedStyle(doc.documentElement)
      : { getPropertyValue: () => '' };
  const vars = ['--ink', '--ink-2', '--ink-3', '--sheet', '--mist', '--mist-2', '--line', '--font']
    .map(v => `${v}:${cs.getPropertyValue(v)}`)
    .join(';');

  const extracted = extractBodyContent(html);
  const bodyHtml = typeof extracted === 'string' ? extracted : extracted.body;
  const combinedCss = [typeof extracted === 'string' ? '' : extracted.extraCss, css].filter(Boolean).join('\n');

  return (
    `<!doctype html><html><head><meta charset="utf-8">` +
    `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:">` +
    `<style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--ink);font-family:var(--font)}${sanitizeInlineStyleTag(combinedCss)}</style>` +
    `<style>@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}</style>` +
    `</head><body>${bodyHtml}` +
    (js ? `<script>${sanitizeInlineScriptTag(js)}<\/script>` : '') +
    `<script>if(typeof ResizeObserver!=='undefined'){new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement)}<\/script>` +
    `</body></html>`
  );
}

/**
 * S3/S4: Render a sandboxed static HTML/CSS/JS App card, or an honest out-of-scope summary card.
 */
export function renderAppArtifact(props = {}, ctx = {}) {
  const doc = getDoc(ctx);
  const identity = getIdentity(ctx);
  const title = String(props?.title || props?.name || tr(doc, '静态应用沙箱', 'Static App Sandbox')).trim();
  const summary = typeof props?.summary === 'string' && props.summary.trim() ? props.summary.trim() : null;
  const sourceRefStr = typeof props?.source_ref === 'string' && props.source_ref.trim() ? props.source_ref.trim() : null;
  const sourceCheck = sourceRefStr ? resolveScopedRef(sourceRefStr, ctx) : null;
  const safeUrl = isSafeHttpUrl(sourceCheck?.verified ? sourceCheck.record?.source_url : null)
    ? sourceCheck.record.source_url
    : isSafeHttpUrl(props?.url)
      ? props.url.trim()
      : null;
  const safeArtifactUrl = isSafeApiUrl(props?.download_url || props?.preview_url) ? (props.download_url || props.preview_url) : null;

  // Streaming / unsuccessful terminal status gate (matches U13/U14 App lifecycle).
  const blockedStatus = props?.status && ['streaming', 'failed', 'cancelled', 'interrupted', 'incomplete'].includes(String(props.status));
  if (ctx?.live || props?.open || blockedStatus) {
    const waitText = blockedStatus && props.status !== 'streaming'
      ? tr(doc, '本轮未成功，应用沙箱未启动。', 'This turn did not complete; app sandbox was not launched.')
      : tr(doc, '正在生成静态应用…', 'Generating static app…');
    return (
      `<section class="gu-app-card" data-gu-app data-app-runnable="pending" data-app-reason="awaiting_completion"` +
      (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
      (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
      `>` +
      `<header class="gu-art-head">` +
      `<span class="gu-art-kind" data-category="app" aria-hidden="true">APP</span>` +
      `<div class="gu-art-title-wrap"><strong class="gu-art-name">${e(title)}</strong></div>` +
      `<span class="gu-art-badge" data-tone="busy">${e(tr(doc, '等待就绪', 'Waiting'))}</span>` +
      `</header>` +
      `<div class="gu-app-wait" role="status">${e(waitText)}</div>` +
      `</section>`
    );
  }

  const compat = evaluateAppCompatibility(props);
  if (!compat.runnable) {
    const isUnsafe = compat.kind === 'unsafe_bundle';
    const badgeText = isUnsafe
      ? tr(doc, '已拦截不安全脚本', 'Blocked by sandbox policy')
      : tr(doc, '仅展示摘要', 'Summary only');
    const noticeText = isUnsafe
      ? tr(
          doc,
          '检测到外部网络请求、内嵌框架或宿主桥接调用，已按沙箱策略拒绝运行。',
          'External network access, nested embeds, or host bridge calls are blocked by the static sandbox policy.',
        )
      : tr(
          doc,
          '该项目需要外部构建、依赖或运行环境，暂不支持在聊天中直接运行；以下仅展示项目摘要与来源链接。',
          'This project requires an external build, dependencies, or runtime and cannot run directly in chat. Showing summary and links only.',
        );

    const tags = [];
    if (compat.runtime) tags.push(`<span class="gu-art-chip gu-art-chip-mono">${e(compat.runtime)}</span>`);
    if (compat.framework) tags.push(`<span class="gu-art-chip gu-art-chip-mono">${e(compat.framework)}</span>`);
    for (const dep of (compat.dependencies || []).slice(0, 6)) {
      tags.push(`<span class="gu-art-chip gu-art-chip-mono">${e(dep)}</span>`);
    }
    for (const file of (compat.files || []).slice(0, 4)) {
      if (!isRawHostPath(file)) tags.push(`<span class="gu-art-chip">${e(file)}</span>`);
    }

    const links = [];
    if (safeUrl) {
      links.push(
        `<a class="gu-art-btn" href="${e(safeUrl)}" target="_blank" rel="noopener noreferrer" data-app-link>${e(tr(doc, '查看项目链接', 'Open project link'))}</a>`,
      );
    }
    if (safeArtifactUrl) {
      links.push(
        `<a class="gu-art-btn" href="${e(safeArtifactUrl)}" target="_blank" rel="noopener noreferrer" download="${e(title)}" data-app-download>${e(tr(doc, '下载产物归档', 'Download artifact archive'))}</a>`,
      );
    }
    if (sourceRefStr) {
      links.push(
        `<button type="button" class="gu-art-btn gu-art-btn-ref" data-gh-act="source" data-source-ref="${e(sourceRefStr)}" data-source-verified="${sourceCheck?.verified ? 'true' : 'false'}">${e(tr(doc, '出处', 'Source'))}: ${e(sourceRefStr)}</button>`,
      );
    }

    return (
      `<section class="gu-app-card is-summary-only" data-gu-app data-app-runnable="false" data-app-reason="${e(compat.reason_code)}"` +
      (sourceRefStr ? ` data-source-ref="${e(sourceRefStr)}"` : '') +
      (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
      (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
      `>` +
      `<header class="gu-art-head">` +
      `<span class="gu-art-kind" data-category="app" aria-hidden="true">APP</span>` +
      `<div class="gu-art-title-wrap">` +
      `<strong class="gu-art-name" title="${e(title)}">${e(title)}</strong>` +
      (tags.length ? `<div class="gu-art-meta">${tags.join('')}</div>` : '') +
      `</div>` +
      `<span class="gu-art-badge" data-tone="${isUnsafe ? 'bad' : 'unverified'}">${e(badgeText)}</span>` +
      `</header>` +
      `<p class="gu-art-note" role="status" data-app-unsupported-note>${e(noticeText)}</p>` +
      (summary ? `<p class="gu-art-summary">${e(summary)}</p>` : '') +
      (links.length ? `<div class="gu-art-actions">${links.join('')}</div>` : '') +
      `</section>`
    );
  }

  const rawHeight = Number(props?.height);
  const height = Number.isFinite(rawHeight) ? Math.max(80, Math.min(640, Math.round(rawHeight))) : 220;
  const srcdoc = buildSandboxedAppDoc({ html: compat.html, css: compat.css, js: compat.js, doc });

  return (
    `<section class="gu-app-card" data-gu-app data-app-runnable="true" data-app-reason="OK"` +
    (sourceRefStr ? ` data-source-ref="${e(sourceRefStr)}"` : '') +
    (identity.session_id ? ` data-session-id="${e(identity.session_id)}"` : '') +
    (identity.message_id ? ` data-message-id="${e(identity.message_id)}"` : '') +
    `>` +
    `<header class="gu-art-head">` +
    `<span class="gu-art-kind" data-category="app" aria-hidden="true">APP</span>` +
    `<div class="gu-art-title-wrap">` +
    `<strong class="gu-art-name" title="${e(title)}">${e(title)}</strong>` +
    `<div class="gu-art-meta"><span class="gu-art-chip">${e(tr(doc, '纯静态沙箱 · 无外网', 'Static sandbox · No network'))}</span></div>` +
    `</div>` +
    `<div class="gu-gh-badges">` +
    `<span class="gu-art-badge" data-tone="ok">${e(tr(doc, '沙箱预览', 'Sandboxed'))}</span>` +
    `<button type="button" class="gu-art-btn gu-art-btn-sm" data-app-act="toggle" aria-expanded="true">${e(tr(doc, '收起', 'Collapse'))}</button>` +
    `</div>` +
    `</header>` +
    (summary ? `<p class="gu-art-summary">${e(summary)}</p>` : '') +
    `<div class="gu-app-stage" data-app-stage>` +
    `<iframe class="gu-app gu-art-app-frame" title="${e(title)}" sandbox="allow-scripts" referrerpolicy="no-referrer" style="height:${height}px" srcdoc="${e(srcdoc)}"></iframe>` +
    `</div>` +
    `</section>`
  );
}

/* ---------- Plain-text Fallbacks ---------- */

export function renderArtifactPlainText(props = {}, ctx = {}) {
  const doc = getDoc(ctx);
  const refCheck = props?.ref ? resolveScopedRef(props.ref, ctx) : null;
  const norm = normalizeArtifactRecord(props, { resolvedRef: refCheck?.verified ? refCheck.record : null });
  const name = norm.has_raw_host_path ? tr(doc, '未授权本地路径', 'Unauthorized host path') : (norm.name || tr(doc, '未命名产物', 'Untitled artifact'));
  return `[Artifact] ${name} (${norm.mime || 'UNKNOWN'}, ${norm.bytes_label || 'UNKNOWN'}, ${norm.status})`;
}

export function renderGithubPlainText(props = {}, ctx = {}) {
  const kind = String(props?.kind || 'repo').toLowerCase();
  const title = props?.title || props?.repo || 'GitHub';
  const parts = [`[GitHub:${kind}] ${title}`];
  if (props?.repo) parts.push(props.repo + (props?.number ? `#${props.number}` : ''));
  if (props?.branch) parts.push(`branch:${props.branch}`);
  if (props?.status) parts.push(`status:${props.status}`);
  if (props?.source_ref) parts.push(`ref:${props.source_ref}`);
  if (isSafeHttpUrl(props?.url)) parts.push(props.url);
  return parts.join(' · ');
}

export function renderAppPlainText(props = {}, ctx = {}) {
  const doc = getDoc(ctx);
  const compat = evaluateAppCompatibility(props);
  const title = props?.title || props?.name || tr(doc, '应用', 'App');
  if (!compat.runnable) {
    return `[App:${tr(doc, '仅摘要', 'Summary')}] ${title}${props?.summary ? ` — ${props.summary}` : ''}${isSafeHttpUrl(props?.url) ? ` (${props.url})` : ''}`;
  }
  return `[App:${tr(doc, '静态沙箱', 'Static sandbox')}] ${title}`;
}

/* ---------- Interactive Action Binding ---------- */

const boundRoots = new WeakMap();

function dispatchCustom(target, root, name, detail, ctx) {
  const win = target?.ownerDocument?.defaultView || root?.ownerDocument?.defaultView || globalThis;
  const EventCtor = win?.CustomEvent || globalThis.CustomEvent;
  if (typeof EventCtor === 'function' && typeof target?.dispatchEvent === 'function') {
    target.dispatchEvent(new EventCtor(name, { bubbles: true, detail }));
  } else if (typeof EventCtor === 'function' && typeof root?.dispatchEvent === 'function') {
    root.dispatchEvent(new EventCtor(name, { bubbles: true, detail }));
  }
  ctx?.emit?.(name, detail);
}

function triggerComposerHook(detail, root, ctx) {
  if (typeof ctx?.onContinue === 'function') {
    return ctx.onContinue(detail);
  }
  if (typeof ctx?.submitTurn === 'function') {
    return ctx.submitTurn(detail);
  }
  const doc = ctx?.doc || root?.ownerDocument || globalThis.document;
  const input =
    ctx?.composer ||
    doc?.querySelector?.('#input, textarea[data-chat-input], .comp textarea');
  if (input) {
    const existing = String(input.value || '');
    input.value = existing ? `${existing}\n${detail.prompt_hint}` : detail.prompt_hint;
    const EventCtor = doc?.defaultView?.Event || globalThis.Event;
    if (typeof EventCtor === 'function' && typeof input.dispatchEvent === 'function') {
      input.dispatchEvent(new EventCtor('input', { bubbles: true }));
    }
    input.focus?.();
    return { routed: 'composer', input };
  }
  return { routed: 'event_only' };
}

function uint8ToBase64(bytes) {
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function classifyArtifactError(error) {
  const status = Number(error?.status || 0);
  const rawCode = String(error?.code || '').trim().toUpperCase();
  if (
    status === 404 ||
    status === 410 ||
    ['ARTIFACT_FILE_MISSING', 'ARTIFACT_NOT_FOUND', 'UPLOAD_NOT_FOUND', 'ORIGINAL_NOT_AVAILABLE', 'FILE_MISSING', 'ENOENT'].includes(rawCode) ||
    /missing|not[\s_-]?found|不存在|缺失/i.test(rawCode)
  ) {
    return { kind: 'missing', code: 'ARTIFACT_FILE_MISSING' };
  }
  if (
    ['ARTIFACT_SHA256_MISMATCH', 'ARTIFACT_BYTES_MISMATCH', 'ORIGINAL_INTEGRITY_FAILED', 'ARTIFACT_ORIGINAL_BINDING_CHANGED'].includes(rawCode)
  ) {
    return { kind: 'integrity_failed', code: 'ARTIFACT_SHA256_MISMATCH' };
  }
  if (status === 403 || rawCode === 'SESSION_SCOPE_MISMATCH' || rawCode === 'DELIVERY_FORBIDDEN') {
    return { kind: 'denied', code: rawCode || 'SESSION_SCOPE_MISMATCH' };
  }
  return { kind: 'error', code: rawCode || 'ARTIFACT_OPERATION_FAILED' };
}

function createFallbackApiHttp(doc) {
  const hostHttp = doc?.defaultView?.ui26?.ctx?.http || globalThis.ui26?.ctx?.http;
  if (typeof hostHttp === 'function') return hostHttp;
  const fetchFn = doc?.defaultView?.fetch || globalThis.fetch;
  if (typeof fetchFn !== 'function') return null;
  return async (url, options = {}) => {
    if (!isSafeApiUrl(url)) {
      throw Object.assign(new Error('Unsafe artifact API URL rejected'), { status: 403, code: 'UNSAFE_URL_REJECTED' });
    }
    const method = options.method || 'GET';
    const headers = { ...(options.headers || {}) };
    let body = options.body;
    if (body && typeof body === 'object' && !(body instanceof Uint8Array) && !(body instanceof ArrayBuffer)) {
      headers['Content-Type'] ||= 'application/json';
      body = JSON.stringify(body);
    }
    const resp = await fetchFn(url, { method, headers, body, credentials: 'same-origin' });
    const ctype = String(resp.headers?.get?.('content-type') || '').toLowerCase();
    if (!resp.ok) {
      let errPayload = null;
      if (ctype.includes('application/json')) {
        try { errPayload = await resp.json(); } catch {}
      }
      const code = errPayload?.code || errPayload?.error?.code || (resp.status === 404 ? 'ARTIFACT_FILE_MISSING' : 'HTTP_ERROR');
      const msg = errPayload?.message || errPayload?.error?.message || `HTTP ${resp.status}`;
      throw Object.assign(new Error(msg), { status: resp.status, code });
    }
    if (ctype.includes('application/json')) {
      return resp.json();
    }
    const ab = await resp.arrayBuffer();
    const bytes = new Uint8Array(ab);
    return {
      content_base64: uint8ToBase64(bytes),
      bytes: bytes.length,
      mime: ctype ? ctype.split(';', 1)[0].trim() : undefined,
    };
  };
}

/**
 * S3/S4: Bind delegated actions for Artifact cards, GitHub cards, and App sandbox cards inside `root`.
 * Returns a `dispose()` cleanup function that removes listeners and revokes all created object URLs.
 */
export function bindArtifactActions(root, ctx = {}) {
  if (!root || typeof root.addEventListener !== 'function') {
    return () => {};
  }
  const prior = boundRoots.get(root);
  if (prior) prior();

  const doc = ctx?.doc || root.ownerDocument || globalThis.document;
  const win = doc?.defaultView || globalThis;
  const activePreviews = new Map();
  const downloadUrls = new Set();
  const continueSentKeys = new Set();
  const httpClient = typeof ctx?.http === 'function' ? ctx.http : createFallbackApiHttp(doc);
  const hasManagedResolver = Boolean(
    typeof ctx?.http === 'function' ||
    typeof ctx?.fetchPreview === 'function' ||
    typeof ctx?.getArtifactData === 'function' ||
    typeof ctx?.downloadArtifact === 'function' ||
    typeof doc?.defaultView?.ui26?.ctx?.http === 'function',
  );
  const disposeTemplates = typeof ctx?.leaves?.templates?.bindTemplateActions === 'function'
    ? ctx.leaves.templates.bindTemplateActions(root, ctx)
    : null;

  const revokeCardPreview = card => {
    const prev = activePreviews.get(card);
    if (prev) {
      try { prev.dispose?.(); } catch {}
      activePreviews.delete(card);
    }
  };

  function assertCardSessionScope(card, payload = null) {
    const boundSid = getIdentity(ctx).session_id;
    const cardSid = card?.getAttribute?.('data-session-id') || payload?.session_id || '';
    if (boundSid && cardSid && boundSid !== cardSid) {
      throw Object.assign(
        new Error(tr(doc, '当前身份无权访问其他会话产物', 'Cross-session artifact access denied')),
        { status: 403, code: 'SESSION_SCOPE_MISMATCH' },
      );
    }
    if (Array.isArray(ctx?.auth?.allowed_sessions) && cardSid && !ctx.auth.allowed_sessions.includes(cardSid)) {
      throw Object.assign(
        new Error(tr(doc, '当前身份无权访问此会话产物', 'Session is not authorized for this artifact')),
        { status: 403, code: 'SESSION_SCOPE_MISMATCH' },
      );
    }
    if (typeof ctx?.authorize === 'function' && cardSid && !ctx.authorize(cardSid)) {
      throw Object.assign(
        new Error(tr(doc, '当前身份无权访问此会话产物', 'Session is not authorized for this artifact')),
        { status: 403, code: 'SESSION_SCOPE_MISMATCH' },
      );
    }
  }

  function renderCardFailure(card, button, error, fallbackZh, fallbackEn) {
    const classified = classifyArtifactError(error);
    const message = error?.message || tr(doc, fallbackZh, fallbackEn);
    if (classified.kind === 'missing') {
      card.setAttribute('data-artifact-status', 'missing');
      card.setAttribute('data-artifact-error', 'ARTIFACT_FILE_MISSING');
      const badge = card.querySelector?.('.gu-art-badge');
      if (badge) {
        badge.setAttribute('data-tone', 'bad');
        badge.textContent = tr(doc, '文件缺失', 'File missing');
      }
    } else if (classified.kind === 'integrity_failed') {
      card.setAttribute('data-artifact-status', 'integrity_failed');
      card.setAttribute('data-artifact-error', 'ARTIFACT_SHA256_MISMATCH');
      const badge = card.querySelector?.('.gu-art-badge');
      if (badge) {
        badge.setAttribute('data-tone', 'bad');
        badge.textContent = tr(doc, '校验失败', 'Hash mismatch');
      }
    }
    const slot = card.querySelector?.('[data-art-preview-slot]');
    if (slot) {
      revokeCardPreview(card);
      slot.innerHTML = `<p class="gu-art-note gu-art-error" role="alert" data-art-error-code="${e(classified.code)}">${e(message)}</p>`;
      slot.hidden = false;
    }
    const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
    dispatchCustom(button || card, root, 'mimi:artifact-error', {
      ref: payload.ref || card.getAttribute('data-artifact-ref') || null,
      material_id: payload.material_id || card.getAttribute('data-material-id') || null,
      name: payload.name || card.getAttribute('data-artifact-name') || null,
      code: classified.code,
      kind: classified.kind,
      message,
      session_id: payload.session_id || card.getAttribute('data-session-id') || getIdentity(ctx).session_id,
      message_id: payload.message_id || card.getAttribute('data-message-id') || getIdentity(ctx).message_id,
    }, ctx);
    ctx?.ui?.toast?.(message);
  }

  async function resolveArtifactPayload(card, { forDownload = false } = {}) {
    if (card.getAttribute('data-artifact-verified') !== 'true') {
      throw Object.assign(
        new Error(tr(doc, '未核验产物禁止预览或下载', 'Unverified artifact cannot be previewed or downloaded')),
        { status: 403, code: 'UNVERIFIED_ARTIFACT' },
      );
    }
    const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
    assertCardSessionScope(card, payload);

    if (card.getAttribute('data-artifact-status') === 'missing' || String(payload.status || '').toLowerCase() === 'missing') {
      throw Object.assign(
        new Error(tr(doc, '原件文件缺失，无法预览或下载', 'Artifact file is missing')),
        { status: 404, code: 'ARTIFACT_FILE_MISSING' },
      );
    }

    if (typeof ctx?.getArtifactData === 'function') {
      const custom = await ctx.getArtifactData(payload, card);
      if (custom && typeof custom === 'object') {
        if (custom.missing === true || String(custom.status || '').toLowerCase() === 'missing') {
          throw Object.assign(new Error(tr(doc, '原件文件缺失', 'Artifact file is missing')), { status: 404, code: 'ARTIFACT_FILE_MISSING' });
        }
        return { ...payload, ...custom };
      }
    }
    if (
      typeof payload.content_base64 === 'string' ||
      typeof payload.content === 'string' ||
      typeof payload.result_capsule?.body === 'string'
    ) {
      return payload;
    }
    if (typeof ctx?.fetchPreview === 'function') {
      const fetched = await ctx.fetchPreview(payload, card);
      if (fetched && typeof fetched === 'object') {
        if (fetched.missing === true || String(fetched.status || '').toLowerCase() === 'missing') {
          throw Object.assign(new Error(tr(doc, '原件文件缺失', 'Artifact file is missing')), { status: 404, code: 'ARTIFACT_FILE_MISSING' });
        }
        return { ...payload, ...fetched };
      }
    }
    if (typeof httpClient === 'function') {
      if (payload.task_id && payload.material_ref) {
        const fetched = await httpClient('/api/features/workshop_deliver/preview', {
          method: 'POST',
          body: { task_id: payload.task_id, material_ref: payload.material_ref },
        });
        if (fetched && typeof fetched === 'object') return { ...payload, ...fetched };
      } else {
        const apiUrl = forDownload
          ? (payload.download_url || payload.preview_url)
          : payload.preview_url;
        if (isSafeApiUrl(apiUrl) && (forDownload || typeof ctx?.http === 'function' || !/^image\/|^application\/pdf$/i.test(payload.mime || ''))) {
          const fetched = await httpClient(apiUrl);
          if (fetched instanceof Uint8Array) {
            return { ...payload, content_base64: uint8ToBase64(fetched), bytes: fetched.length };
          }
          if (fetched && typeof fetched === 'object') return { ...payload, ...fetched };
          if (typeof fetched === 'string') return { ...payload, content: fetched };
        }
      }
    }
    return payload;
  }

  async function renderOpenPreview(button, card, { forceSandboxMode = null } = {}) {
    const slot = card.querySelector('[data-art-preview-slot]');
    if (!slot) return;
    const data = await resolveArtifactPayload(card, { forDownload: false });
    const useSandbox = forceSandboxMode !== null
      ? forceSandboxMode === 'sandbox'
      : (data.view_mode === 'sandbox' || ctx?.sandboxHtml === true);
    revokeCardPreview(card);
    const resourceCtrl = getMimiResourceController(ctx);
    const preview = typeof createUnifiedArtifactPreview === 'function'
      ? await createUnifiedArtifactPreview(data, {
          doc,
          sandboxHtml: useSandbox,
          verifySha256: ctx?.verifySha256,
        })
      : createRichArtifactPreview(data, {
          doc,
          sandboxHtml: useSandbox,
          verifySha256: ctx?.verifySha256,
        });
    if (preview.dispose) activePreviews.set(card, preview);
    slot.innerHTML = preview.html;
    slot.hidden = false;
    preview.mount?.(slot);
    if (resourceCtrl && (data.ref || data.material_id || data.output_ref)) {
      const uri = resourceCtrl.registerArtifact(data);
      if (uri) {
        card.setAttribute('data-mimi-resource-uri', uri);
      }
    }
    if (button) {
      button.setAttribute('aria-expanded', 'true');
      button.classList?.add?.('is-active');
      button.textContent = tr(doc, '收起预览', 'Hide preview');
    }
    dispatchCustom(button || card, root, 'mimi:artifact-preview', {
      ref: data.ref || null,
      material_id: data.material_id || null,
      output_ref: data.output_ref || null,
      name: data.name || null,
      mime: preview.mime || data.mime || null,
      bytes: preview.bytes ?? data.bytes ?? null,
      version: data.version || null,
      sha256: preview.sha256 || expectedArtifactSha256(data) || null,
      category: preview.category,
      content: typeof data.content === 'string' ? data.content : null,
      text: typeof data.text === 'string' ? data.text : null,
      content_base64: typeof data.content_base64 === 'string' ? data.content_base64 : null,
      preview_url: data.preview_url || data.url || null,
      material_ref: data.material_ref || null,
      openInSidebar: true,
      session_id: data.session_id || getIdentity(ctx).session_id,
      message_id: data.message_id || getIdentity(ctx).message_id,
    }, ctx);
  }

  async function handlePreview(button, card) {
    const slot = card.querySelector('[data-art-preview-slot]');
    if (!slot) return;
    if (card.getAttribute('data-artifact-verified') !== 'true') return;

    const currentlyExpanded = button.getAttribute('aria-expanded') === 'true' && !slot.hidden;
    if (currentlyExpanded) {
      revokeCardPreview(card);
      slot.hidden = true;
      slot.innerHTML = '';
      button.setAttribute('aria-expanded', 'false');
      button.classList?.remove?.('is-active');
      button.textContent = tr(doc, '预览', 'Preview');
      return;
    }

    try {
      await renderOpenPreview(button, card);
    } catch (error) {
      renderCardFailure(card, button, error, '预览失败', 'Preview failed');
    }
  }

  async function handleDownload(button, card) {
    if (card.getAttribute('data-artifact-verified') !== 'true') return;
    // Unmanaged static anchor fallback ONLY when no HTTP/custom resolver is configured and card is not missing.
    if (button.tagName === 'A' && isSafeApiUrl(button.getAttribute('href')) && !hasManagedResolver) {
      try {
        const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
        assertCardSessionScope(card, payload);
        if (card.getAttribute('data-artifact-status') === 'missing') {
          throw Object.assign(new Error(tr(doc, '原件文件缺失', 'Artifact file is missing')), { status: 404, code: 'ARTIFACT_FILE_MISSING' });
        }
        dispatchCustom(button, root, 'mimi:artifact-download', {
          ref: payload.ref || null,
          material_id: payload.material_id || null,
          name: payload.name || null,
          version: payload.version || null,
          sha256: expectedArtifactSha256(payload) || null,
          url: button.getAttribute('href'),
          session_id: payload.session_id || getIdentity(ctx).session_id,
          message_id: payload.message_id || getIdentity(ctx).message_id,
        }, ctx);
      } catch (error) {
        renderCardFailure(card, button, error, '下载失败', 'Download failed');
      }
      return;
    }

    try {
      const data = await resolveArtifactPayload(card, { forDownload: true });
      const filename = data.material_ref?.original_name || data.name || 'artifact';
      const expectedSha = expectedArtifactSha256(data);
      let verifiedSha = expectedSha || null;
      let verifiedBytesLen = data.bytes ?? null;

      if (typeof ctx?.downloadArtifact === 'function') {
        if (typeof data.content_base64 === 'string') {
          const rawBytes = decodeBase64Bytes(data.content_base64, data.bytes, doc, expectedSha);
          verifiedSha = verifyArtifactIntegrity(rawBytes, { expectedBytes: data.bytes, expectedSha256: expectedSha, verifySha256: ctx?.verifySha256, doc });
          verifiedBytesLen = rawBytes.length;
        } else if (typeof data.content === 'string' || typeof data.result_capsule?.body === 'string') {
          const textBytes = new TextEncoder().encode(typeof data.content === 'string' ? data.content : data.result_capsule.body);
          verifiedSha = verifyArtifactIntegrity(textBytes, { expectedBytes: data.bytes, expectedSha256: expectedSha, verifySha256: ctx?.verifySha256, doc });
          verifiedBytesLen = textBytes.length;
        }
        await ctx.downloadArtifact({ ...data, sha256: verifiedSha, bytes: verifiedBytesLen }, card);
      } else if (typeof data.content_base64 === 'string') {
        const raw = atob(data.content_base64);
        const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
        verifiedSha = verifyArtifactIntegrity(bytes, {
          expectedBytes: data.bytes,
          expectedSha256: expectedSha,
          verifySha256: ctx?.verifySha256,
          doc,
        });
        verifiedBytesLen = bytes.length;
        const blobUrl = URL.createObjectURL(new Blob([bytes], { type: data.mime || data.material_ref?.mime || 'application/octet-stream' }));
        downloadUrls.add(blobUrl);
        const anchor = doc?.createElement?.('a');
        if (anchor) {
          anchor.href = blobUrl;
          anchor.download = filename;
          anchor.rel = 'noopener noreferrer';
          anchor.click?.();
        }
      } else if (typeof data.content === 'string' || typeof data.result_capsule?.body === 'string') {
        const text = typeof data.content === 'string' ? data.content : data.result_capsule.body;
        const encoded = new TextEncoder().encode(text);
        verifiedSha = verifyArtifactIntegrity(encoded, {
          expectedBytes: data.bytes,
          expectedSha256: expectedSha,
          verifySha256: ctx?.verifySha256,
          doc,
        });
        verifiedBytesLen = encoded.length;
        const blobUrl = URL.createObjectURL(new Blob([encoded], { type: data.mime || 'text/plain;charset=utf-8' }));
        downloadUrls.add(blobUrl);
        const anchor = doc?.createElement?.('a');
        if (anchor) {
          anchor.href = blobUrl;
          anchor.download = filename;
          anchor.rel = 'noopener noreferrer';
          anchor.click?.();
        }
      } else if (isSafeApiUrl(data.download_url || data.preview_url)) {
        const anchor = doc?.createElement?.('a');
        if (anchor) {
          anchor.href = data.download_url || data.preview_url;
          anchor.download = filename;
          anchor.rel = 'noopener noreferrer';
          anchor.click?.();
        }
      } else {
        throw Object.assign(
          new Error(tr(doc, '未提供可下载的授权原件', 'No authorized original available for download')),
          { status: 404, code: 'ARTIFACT_FILE_MISSING' },
        );
      }
      dispatchCustom(button, root, 'mimi:artifact-download', {
        ref: data.ref || null,
        material_id: data.material_id || null,
        name: filename,
        mime: data.mime || null,
        bytes: verifiedBytesLen,
        version: data.version || null,
        sha256: verifiedSha,
        session_id: data.session_id || getIdentity(ctx).session_id,
        message_id: data.message_id || getIdentity(ctx).message_id,
      }, ctx);
    } catch (error) {
      renderCardFailure(card, button, error, '下载失败', 'Download failed');
    }
  }

  async function selectVersionOnCard(card, nextIndex, triggerBtn) {
    const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
    try {
      assertCardSessionScope(card, payload);
    } catch (error) {
      renderCardFailure(card, triggerBtn, error, '切换版本被拒绝', 'Version switch denied');
      return;
    }
    const versions = Array.isArray(payload.versions) ? payload.versions : [];
    if (!versions.length || nextIndex < 0 || nextIndex >= versions.length) return;
    const chosen = versions[nextIndex];
    const updatedPayload = {
      ...payload,
      active_version_index: nextIndex,
      version: chosen.version,
      name: chosen.name || payload.name,
      mime: chosen.mime || payload.mime,
      bytes: chosen.bytes ?? null,
      sha256: chosen.sha256 || null,
      ref: chosen.ref || payload.ref,
      material_id: chosen.material_id || payload.material_id,
      output_ref: chosen.output_ref || payload.output_ref,
      task_id: chosen.task_id || payload.task_id,
      preview_url: chosen.preview_url || null,
      download_url: chosen.download_url || chosen.preview_url || null,
      material_ref: chosen.material_ref || null,
      result_capsule: chosen.result_capsule || null,
      content_base64: chosen.content_base64 ?? null,
      content: chosen.content ?? null,
      status: chosen.status || 'ready',
    };
    card.setAttribute('data-art-payload', JSON.stringify(updatedPayload));
    card.setAttribute('data-artifact-version', String(chosen.version || ''));
    if (chosen.sha256) card.setAttribute('data-artifact-sha256', chosen.sha256);
    if (chosen.bytes !== null && chosen.bytes !== undefined) card.setAttribute('data-artifact-bytes', String(chosen.bytes));

    const verChip = card.querySelector?.('[data-art-meta-version]');
    if (verChip) verChip.textContent = chosen.version || '';
    const bytesChip = card.querySelector?.('[data-art-meta-bytes]');
    if (bytesChip) bytesChip.textContent = formatByteSize(chosen.bytes) || 'UNKNOWN';
    const indicator = card.querySelector?.('[data-art-ver-indicator]');
    if (indicator) indicator.textContent = `${nextIndex + 1} / ${versions.length}`;

    for (const pill of card.querySelectorAll?.('[data-art-act="version-select"]') || []) {
      const idx = Number(pill.getAttribute('data-version-index'));
      const active = idx === nextIndex;
      pill.setAttribute('aria-pressed', active ? 'true' : 'false');
      if (active) pill.classList?.add?.('is-active');
      else pill.classList?.remove?.('is-active');
    }
    const prevBtn = card.querySelector?.('[data-art-act="version-prev"]');
    if (prevBtn) {
      if (nextIndex <= 0) prevBtn.setAttribute('disabled', '');
      else prevBtn.removeAttribute('disabled');
    }
    const nextBtn = card.querySelector?.('[data-art-act="version-next"]');
    if (nextBtn) {
      if (nextIndex >= versions.length - 1) nextBtn.setAttribute('disabled', '');
      else nextBtn.removeAttribute('disabled');
    }

    dispatchCustom(triggerBtn || card, root, 'mimi:artifact-version-change', {
      version: chosen.version,
      version_index: nextIndex,
      version_count: versions.length,
      sha256: chosen.sha256 || null,
      session_id: updatedPayload.session_id || getIdentity(ctx).session_id,
      message_id: updatedPayload.message_id || getIdentity(ctx).message_id,
    }, ctx);

    const slot = card.querySelector?.('[data-art-preview-slot]');
    const previewBtn = card.querySelector?.('[data-art-act="preview"]');
    if (slot && !slot.hidden) {
      try {
        await renderOpenPreview(previewBtn, card);
      } catch (error) {
        renderCardFailure(card, previewBtn, error, '预览失败', 'Preview failed');
      }
    }
  }

  async function handleViewModeToggle(button, card) {
    const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
    try {
      assertCardSessionScope(card, payload);
    } catch (error) {
      renderCardFailure(card, button, error, '切换视图被拒绝', 'View toggle denied');
      return;
    }
    const current = button.getAttribute('data-view-mode') === 'sandbox' ? 'sandbox' : 'source';
    const next = current === 'sandbox' ? 'source' : 'sandbox';
    button.setAttribute('data-view-mode', next);
    button.textContent = next === 'sandbox' ? tr(doc, '查看源码', 'View source') : tr(doc, '沙箱渲染', 'Render HTML');
    const updated = { ...payload, view_mode: next };
    card.setAttribute('data-art-payload', JSON.stringify(updated));
    const previewBtn = card.querySelector?.('[data-art-act="preview"]');
    try {
      await renderOpenPreview(previewBtn, card, { forceSandboxMode: next });
    } catch (error) {
      renderCardFailure(card, button, error, '预览失败', 'Preview failed');
    }
  }

  function handleContinue(button, card) {
    if (card.getAttribute('data-artifact-verified') !== 'true' || button.disabled) return;
    if (card.getAttribute('data-artifact-status') === 'missing') return;
    const payload = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
    try {
      assertCardSessionScope(card, payload);
    } catch (error) {
      renderCardFailure(card, button, error, '无权继续处理其他会话产物', 'Cross-session followup denied');
      return;
    }
    const detail = buildArtifactFollowupDetail(
      {
        ...payload,
        ref: payload.ref || card.getAttribute('data-artifact-ref') || null,
        material_id: payload.material_id || card.getAttribute('data-material-id') || null,
        name: payload.name || card.getAttribute('data-artifact-name') || null,
        mime: payload.mime || card.getAttribute('data-artifact-mime') || null,
        version: payload.version || card.getAttribute('data-artifact-version') || null,
        sha256: payload.sha256 || card.getAttribute('data-artifact-sha256') || null,
        session_id: payload.session_id || card.getAttribute('data-session-id') || getIdentity(ctx).session_id,
        message_id: payload.message_id || card.getAttribute('data-message-id') || getIdentity(ctx).message_id,
      },
      ctx,
    );
    const dedupeKey = JSON.stringify([detail.session_id, detail.request_key]);
    if ((typeof ctx?.onContinue === 'function' || typeof ctx?.submitTurn === 'function') && continueSentKeys.has(dedupeKey)) {
      return;
    }
    continueSentKeys.add(dedupeKey);
    dispatchCustom(button, root, 'mimi:evidence-followup', detail, ctx);
    triggerComposerHook(detail, root, ctx);
  }

  const onClick = event => {
    const target = event?.target;
    if (!target || typeof target.closest !== 'function') return;

    const artBtn = target.closest('[data-art-act]');
    if (artBtn) {
      const card = artBtn.closest('[data-gu-artifact]');
      if (!card) return;
      const act = artBtn.getAttribute('data-art-act');
      if (act === 'preview') {
        event.preventDefault?.();
        void handlePreview(artBtn, card);
      } else if (act === 'download') {
        if (artBtn.tagName !== 'A' || hasManagedResolver || card.getAttribute('data-artifact-status') === 'missing') {
          event.preventDefault?.();
        }
        void handleDownload(artBtn, card);
      } else if (act === 'continue') {
        event.preventDefault?.();
        handleContinue(artBtn, card);
      } else if (act === 'version-select') {
        event.preventDefault?.();
        const idx = Number(artBtn.getAttribute('data-version-index'));
        if (Number.isInteger(idx)) void selectVersionOnCard(card, idx, artBtn);
      } else if (act === 'version-prev' || act === 'version-next') {
        event.preventDefault?.();
        const p = parseJsonAttr(card.getAttribute('data-art-payload')) || {};
        const cur = Number.isInteger(p.active_version_index) ? p.active_version_index : ((p.versions?.length || 1) - 1);
        const nextIdx = act === 'version-prev' ? cur - 1 : cur + 1;
        void selectVersionOnCard(card, nextIdx, artBtn);
      } else if (act === 'view-mode') {
        event.preventDefault?.();
        void handleViewModeToggle(artBtn, card);
      }
      return;
    }

    const ghBtn = target.closest('[data-gh-act]');
    if (ghBtn) {
      const act = ghBtn.getAttribute('data-gh-act');
      const card = ghBtn.closest('[data-gu-github], [data-gu-app]');
      const cardSid = card?.getAttribute('data-session-id') || '';
      const boundSid = getIdentity(ctx).session_id;
      if (boundSid && cardSid && boundSid !== cardSid) {
        event.preventDefault?.();
        ctx?.ui?.toast?.(tr(doc, '当前身份无权操作其他会话卡片', 'Cross-session card action denied'));
        return;
      }
      if (act === 'source') {
        event.preventDefault?.();
        const ref = ghBtn.getAttribute('data-source-ref') || card?.getAttribute('data-source-ref');
        if (!ref) return;
        dispatchCustom(ghBtn, root, 'mimi:sources-open', {
          refs: [ref],
          focus_ref: ref,
          verified: ghBtn.getAttribute('data-source-verified') === 'true',
          session_id: cardSid || boundSid,
          message_id: card?.getAttribute('data-message-id') || getIdentity(ctx).message_id,
        }, ctx);
      } else if (act === 'media') {
        event.preventDefault?.();
        const detail = parseJsonAttr(ghBtn.getAttribute('data-media-detail'));
        if (!detail) return;
        dispatchCustom(ghBtn, root, 'mimi:media-open', {
          ...detail,
          items: [detail],
          index: 0,
        }, ctx);
      }
      return;
    }

    const appBtn = target.closest('[data-app-act="toggle"]');
    if (appBtn) {
      const card = appBtn.closest('[data-gu-app]');
      const stage = card?.querySelector('[data-app-stage]');
      if (!stage) return;
      const collapsed = !stage.hidden;
      stage.hidden = collapsed;
      appBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      appBtn.textContent = collapsed ? tr(doc, '展开', 'Expand') : tr(doc, '收起', 'Collapse');
    }
  };

  // Strict sandbox iframe height resize listener (only accepts finite `{gu:'h', h}` from allow-scripts frames).
  const onMessage = event => {
    if (event?.data?.gu !== 'h' || typeof event.data.h !== 'number' || !Number.isFinite(event.data.h) || !event.source) {
      return;
    }
    const frames = [...(root.querySelectorAll?.('iframe.gu-art-app-frame') || [])];
    const frame = frames.find(f => f.contentWindow === event.source);
    if (!frame || frame.getAttribute('sandbox') !== 'allow-scripts') return;
    const height = Math.min(640, Math.max(48, Math.ceil(event.data.h)));
    frame.style.height = `${height}px`;
  };

  root.addEventListener('click', onClick);
  win?.addEventListener?.('message', onMessage);

  const dispose = () => {
    root.removeEventListener('click', onClick);
    win?.removeEventListener?.('message', onMessage);
    try { disposeTemplates?.(); } catch {}
    for (const preview of activePreviews.values()) {
      try { preview.dispose?.(); } catch {}
    }
    activePreviews.clear();
    for (const url of downloadUrls) {
      try { URL.revokeObjectURL(url); } catch {}
    }
    downloadUrls.clear();
    continueSentKeys.clear();
    if (boundRoots.get(root) === dispose) boundRoots.delete(root);
  };

  boundRoots.set(root, dispose);
  return dispose;
}
