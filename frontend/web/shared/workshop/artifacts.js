import {language} from '../i18n.js';
import {
  buildStaticHtmlSrcdoc,
  buildIsolatedInteractiveHtmlSrcdoc,
  highlightCodeLines,
  parseDelimitedRows,
  renderMarkdownHtml,
  renderNumberedTextLines,
  renderDocumentPreview,
} from '../dsh_resources/document-preview.js';
const tr=(doc,zh,en)=>language(doc)==='en'?en:zh;
// U20 read-only output/evidence projection. No in-memory ARTS fallback.
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const e = escapeHTML;

export const TEXT_PREVIEW_MIME_RE = /^text\/|^application\/(json|ld\+json|xml|javascript|x-javascript|typescript|yaml|x-yaml|toml|sql|x-sh|xhtml\+xml)|\+json$|\+xml$/i;
export const IMAGE_PREVIEW_MIME_RE = /^image\/(png|jpeg|jpg|gif|webp|avif)$/i;
export const PDF_PREVIEW_MIME_RE = /^application\/pdf$/i;
export const HTML_PREVIEW_MIME_RE = /^(text\/html|application\/xhtml\+xml)$/i;

const RAW_HOST_PATH_RE = /^(?:file:\/\/\/?|~\/|[A-Za-z]:\\|\\\\[^\\]+\\|\/(?:Users|home|private|tmp|var|etc|opt|usr|System|Library|Volumes|root|mnt|srv|proc)\/)/i;

export function isRawHostPath(value) {
  if (typeof value !== 'string') return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  return RAW_HOST_PATH_RE.test(trimmed);
}

export function isSafeApiUrl(url) {
  if (typeof url !== 'string') return false;
  if (!url.startsWith('/api/') || url.startsWith('//')) return false;
  if (url.includes('\\') || /[\u0000-\u001f\u007f]/.test(url)) return false;
  const pathOnly = url.split(/[?#]/, 1)[0];
  if (pathOnly.split('/').some(seg => seg === '..')) return false;
  return true;
}

export function isSafeHttpUrl(url) {
  if (typeof url !== 'string') return false;
  const trimmed = url.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed) || isRawHostPath(trimmed)) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

export function classifyArtifactMime(mime) {
  const normalized = typeof mime === 'string' ? mime.split(';', 1)[0].trim().toLowerCase() : '';
  if (!normalized) return { category: 'binary', badge: 'FILE', previewable: false, mime: null };
  if (PDF_PREVIEW_MIME_RE.test(normalized)) {
    return { category: 'pdf', badge: 'PDF', previewable: true, mime: normalized };
  }
  if (IMAGE_PREVIEW_MIME_RE.test(normalized)) {
    return { category: 'image', badge: 'IMG', previewable: true, mime: normalized };
  }
  if (HTML_PREVIEW_MIME_RE.test(normalized)) {
    return { category: 'html', badge: 'HTML', previewable: true, mime: normalized };
  }
  if (normalized === 'text/markdown' || normalized === 'text/x-markdown') {
    return { category: 'markdown', badge: 'MD', previewable: true, mime: normalized };
  }
  if (normalized === 'text/csv' || normalized === 'text/tab-separated-values') {
    return { category: 'delimited', badge: 'CSV', previewable: true, mime: normalized };
  }
  if (/^audio\//i.test(normalized)) {
    return { category: 'audio', badge: 'AUDIO', previewable: true, mime: normalized };
  }
  if (/^video\//i.test(normalized)) {
    return { category: 'video', badge: 'VIDEO', previewable: true, mime: normalized };
  }
  if (normalized === 'application/zip' || normalized === 'application/x-tar' || normalized === 'application/gzip') {
    return { category: 'archive', badge: 'ZIP', previewable: true, mime: normalized };
  }
  if (normalized === 'application/epub+zip') {
    return { category: 'epub', badge: 'EPUB', previewable: true, mime: normalized };
  }
  if (/^font\//i.test(normalized)) {
    return { category: 'font', badge: 'FONT', previewable: true, mime: normalized };
  }
  if (/^application\/(json|ld\+json)$|\+json$/i.test(normalized)) {
    return { category: 'json', badge: 'JSON', previewable: true, mime: normalized };
  }
  if (
    /^text\/(javascript|typescript|css|xml|yaml|x-yaml|x-python|x-c|x-java|x-go|x-rust|x-shellscript|x-sh)/i.test(normalized) ||
    /^application\/(javascript|x-javascript|typescript|xml|yaml|x-yaml|toml|sql|x-sh)$/i.test(normalized) ||
    normalized === 'image/svg+xml' ||
    /\+xml$/i.test(normalized)
  ) {
    return { category: 'code', badge: 'CODE', previewable: true, mime: normalized };
  }
  if (/^text\//i.test(normalized)) {
    return { category: 'text', badge: 'TEXT', previewable: true, mime: normalized };
  }
  return { category: 'binary', badge: 'FILE', previewable: false, mime: normalized };
}

export function formatByteSize(bytes) {
  if (bytes === null || bytes === undefined || bytes === '') return null;
  const n = typeof bytes === 'number' ? bytes : Number(bytes);
  if (!Number.isFinite(n) || n < 0) return null;
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

export function computeSha256Hex(input) {
  const bytes = typeof input === 'string'
    ? new TextEncoder().encode(input)
    : input instanceof Uint8Array
      ? input
      : input instanceof ArrayBuffer
        ? new Uint8Array(input)
        : ArrayBuffer.isView(input)
          ? new Uint8Array(input.buffer, input.byteOffset, input.byteLength)
          : new Uint8Array(0);

  const len = bytes.length;
  const paddedLen = (len + 9 + 63) & ~63;
  const padded = new Uint8Array(paddedLen);
  padded.set(bytes);
  padded[len] = 0x80;
  const view = new DataView(padded.buffer);
  const bitLenHi = Math.floor((len * 8) / 0x100000000);
  const bitLenLo = (len * 8) >>> 0;
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;
  const w = new Int32Array(64);
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i++) {
      w[i] = view.getInt32(offset + i * 4, false);
    }
    for (let i = 16; i < 64; i++) {
      const w15 = w[i - 15];
      const w2 = w[i - 2];
      const s0 = rotr(w15, 7) ^ rotr(w15, 18) ^ (w15 >>> 3);
      const s1 = rotr(w2, 17) ^ rotr(w2, 19) ^ (w2 >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
    }

    let a = h0, b = h1, c = h2, d = h3, e0 = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e0, 6) ^ rotr(e0, 11) ^ rotr(e0, 25);
      const ch = (e0 & f) ^ (~e0 & g);
      const temp1 = (h + S1 + ch + (SHA256_K[i] | 0) + w[i]) | 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) | 0;

      h = g;
      g = f;
      f = e0;
      e0 = (d + temp1) | 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) | 0;
    }

    h0 = (h0 + a) | 0;
    h1 = (h1 + b) | 0;
    h2 = (h2 + c) | 0;
    h3 = (h3 + d) | 0;
    h4 = (h4 + e0) | 0;
    h5 = (h5 + f) | 0;
    h6 = (h6 + g) | 0;
    h7 = (h7 + h) | 0;
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map(v => (v >>> 0).toString(16).padStart(8, '0'))
    .join('');
}

export function normalizeSha256Hex(raw) {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim().replace(/^sha256:/i, '').toLowerCase();
  return trimmed || null;
}

export function canonicalArtifactRevision(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (!text) return null;
  if (/^r(?:[0-9]+|[0-9a-f]{40}|[0-9a-f]{64})$/i.test(text)) {
    return text.slice(1);
  }
  return text;
}

export function expectedArtifactSha256(data) {
  return normalizeSha256Hex(
    data?.sha256 ??
    data?.checksum ??
    data?.material_ref?.sha256 ??
    data?.result_capsule?.sha256 ??
    null,
  );
}

function isBinaryPayload(value) {
  return (
    value instanceof Uint8Array ||
    value instanceof ArrayBuffer ||
    ArrayBuffer.isView(value) ||
    typeof value === 'string'
  );
}

export function verifyArtifactIntegrity(bytesOrMeta, optsOrBytes = {}) {
  let bytes = bytesOrMeta;
  let opts = optsOrBytes;
  if (!isBinaryPayload(bytesOrMeta) && bytesOrMeta && typeof bytesOrMeta === 'object' && isBinaryPayload(optsOrBytes)) {
    bytes = typeof optsOrBytes === 'string'
      ? new TextEncoder().encode(optsOrBytes)
      : optsOrBytes instanceof Uint8Array
        ? optsOrBytes
        : optsOrBytes instanceof ArrayBuffer
          ? new Uint8Array(optsOrBytes)
          : new Uint8Array(optsOrBytes.buffer, optsOrBytes.byteOffset, optsOrBytes.byteLength);
    opts = {
      expectedBytes: bytesOrMeta.bytes ?? bytesOrMeta.material_ref?.bytes,
      expectedSha256: expectedArtifactSha256(bytesOrMeta),
      verifySha256: bytesOrMeta.verifySha256,
      doc: bytesOrMeta.doc,
    };
  } else if (typeof bytes === 'string') {
    bytes = new TextEncoder().encode(bytes);
  } else if (bytes instanceof ArrayBuffer) {
    bytes = new Uint8Array(bytes);
  } else if (ArrayBuffer.isView(bytes) && !(bytes instanceof Uint8Array)) {
    bytes = new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  }
  const { expectedBytes, expectedSha256, verifySha256, doc } = opts && typeof opts === 'object' ? opts : {};
  if (expectedBytes !== undefined && expectedBytes !== null && expectedBytes !== '' && bytes.length !== Number(expectedBytes)) {
    throw Object.assign(
      new Error(tr(doc || globalThis.document, '原件长度不匹配', 'Original length mismatch')),
      { code: 'ARTIFACT_BYTES_MISMATCH' },
    );
  }
  const computedSha256 = computeSha256Hex(bytes);
  const normalizedExpected = normalizeSha256Hex(expectedSha256);
  if (normalizedExpected && verifySha256 !== false) {
    if (!/^[0-9a-f]{64}$/.test(normalizedExpected) || computedSha256 !== normalizedExpected) {
      throw Object.assign(
        new Error(tr(doc || globalThis.document, '产物内容 SHA-256 校验失败', 'Artifact content SHA-256 verification failed')),
        {
          code: 'ARTIFACT_SHA256_MISMATCH',
          expected_sha256: normalizedExpected,
          actual_sha256: computedSha256,
        },
      );
    }
  }
  return computedSha256;
}

export function decodeBase64Bytes(base64, expectedBytes, doc, expectedSha256) {
  const raw = atob(base64);
  const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
  verifyArtifactIntegrity(bytes, { expectedBytes, expectedSha256, doc });
  return bytes;
}

export function isValidMaterialRef(ref) {
  if (!ref || typeof ref !== 'object' || Array.isArray(ref)) return false;
  const hasBinding =
    (typeof ref.sha256 === 'string' && ref.sha256.trim().length > 0) ||
    (typeof ref.blob_ref === 'string' && ref.blob_ref.trim().length > 0) ||
    (ref.source_ref && typeof ref.source_ref === 'object') ||
    (typeof ref.source_ref === 'string' && ref.source_ref.trim().length > 0) ||
    (typeof ref.material_id === 'string' && ref.material_id.trim().length > 0);
  return Boolean(hasBinding);
}

export function isValidResultCapsule(capsule) {
  if (!capsule || typeof capsule !== 'object' || Array.isArray(capsule)) return false;
  return (
    typeof capsule.result_ref === 'string' &&
    capsule.result_ref.trim().length > 0 &&
    typeof capsule.sha256 === 'string' &&
    capsule.sha256.trim().length > 0 &&
    typeof capsule.body === 'string'
  );
}

const MISSING_ARTIFACT_STATUSES = new Set([
  'missing',
  'file_missing',
  'artifact_missing',
  'artifact_file_missing',
  'not_found',
  'upload_not_found',
  'original_not_available',
  'deleted',
]);

function nonEmptyStr(value) {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function normalizeSingleVersionEntry(entry, index, fallbackName) {
  if (!entry || typeof entry !== 'object') return null;
  const matRef = isValidMaterialRef(entry.material_ref) ? entry.material_ref : null;
  const cap = isValidResultCapsule(entry.result_capsule) ? entry.result_capsule : null;
  const rawVer = nonEmptyStr(entry.version) ?? (matRef?.revision != null ? canonicalArtifactRevision(matRef.revision) : null) ?? (entry.revision != null ? canonicalArtifactRevision(entry.revision) : `v${index + 1}`);
  const ver = String(rawVer).trim();
  const sha = normalizeSha256Hex(entry.sha256 ?? matRef?.sha256 ?? cap?.sha256 ?? null);
  const rawBytes = entry.bytes ?? matRef?.bytes ?? cap?.bytes;
  let bytes = null;
  if (rawBytes !== undefined && rawBytes !== null && rawBytes !== '' && Number.isFinite(Number(rawBytes)) && Number(rawBytes) >= 0) {
    bytes = Number(rawBytes);
  } else if (typeof entry.content === 'string') {
    bytes = new TextEncoder().encode(entry.content).length;
  } else if (typeof cap?.body === 'string') {
    bytes = new TextEncoder().encode(cap.body).length;
  }
  const previewUrl = isSafeApiUrl(nonEmptyStr(entry.preview_url) ?? nonEmptyStr(entry.url)) ? (nonEmptyStr(entry.preview_url) ?? nonEmptyStr(entry.url)) : null;
  const downloadUrl = isSafeApiUrl(nonEmptyStr(entry.download_url)) ? nonEmptyStr(entry.download_url) : previewUrl;
  return {
    version: ver,
    label: nonEmptyStr(entry.label) || ver,
    name: nonEmptyStr(matRef?.original_name) || nonEmptyStr(entry.name) || fallbackName || null,
    mime: nonEmptyStr(matRef?.mime) || nonEmptyStr(entry.mime) || (cap ? nonEmptyStr(cap.mime) || 'text/plain' : null),
    bytes,
    bytes_label: formatByteSize(bytes),
    sha256: sha,
    status: nonEmptyStr(entry.status) || (matRef ? 'bound' : cap ? 'verified' : 'ready'),
    ref: nonEmptyStr(entry.ref),
    material_id: nonEmptyStr(entry.material_id) || nonEmptyStr(matRef?.material_id),
    output_ref: nonEmptyStr(entry.output_ref) || nonEmptyStr(cap?.result_ref),
    task_id: nonEmptyStr(entry.task_id),
    preview_url: previewUrl,
    download_url: downloadUrl,
    material_ref: matRef,
    result_capsule: cap,
    content_base64: typeof entry.content_base64 === 'string' ? entry.content_base64 : null,
    content: typeof entry.content === 'string' ? entry.content : (typeof entry.text === 'string' ? entry.text : (typeof cap?.body === 'string' ? cap.body : null)),
    created_at: nonEmptyStr(entry.created_at) || nonEmptyStr(matRef?.fetched_at) || null,
  };
}

export function normalizeArtifactRecord(input = {}, { resolvedRef = null } = {}) {
  const item = input && typeof input === 'object' ? input : {};
  const explicitResolved = resolvedRef || (item.resolved && typeof item.resolved === 'object' ? item.resolved : null);
  const resolvedMissing = Boolean(
    explicitResolved &&
    typeof explicitResolved === 'object' &&
    (explicitResolved.missing === true || MISSING_ARTIFACT_STATUSES.has(String(explicitResolved.status || '').trim().toLowerCase())),
  );
  const resolvedValid =
    explicitResolved &&
    typeof explicitResolved === 'object' &&
    !resolvedMissing &&
    explicitResolved.unverified !== true &&
    explicitResolved.status !== 'unverified' &&
    !explicitResolved.error;
  const resolved = resolvedValid ? explicitResolved : null;

  const materialRef = isValidMaterialRef(item.material_ref)
    ? item.material_ref
    : isValidMaterialRef(resolved?.material_ref)
      ? resolved.material_ref
      : isValidMaterialRef(item) && (item.original_name || item.blob_ref || item.sha256)
        ? item
        : null;

  const resultCapsule = isValidResultCapsule(item.result_capsule)
    ? item.result_capsule
    : isValidResultCapsule(resolved?.result_capsule)
      ? resolved.result_capsule
      : isValidResultCapsule(item)
        ? item
        : null;

  const rawPreviewUrl =
    nonEmptyStr(item.preview_url) ??
    nonEmptyStr(resolved?.preview_url) ??
    nonEmptyStr(item.url) ??
    nonEmptyStr(resolved?.url) ??
    null;
  const rawDownloadUrl =
    nonEmptyStr(item.download_url) ??
    nonEmptyStr(resolved?.download_url) ??
    null;
  const safePreviewUrl = isSafeApiUrl(rawPreviewUrl) ? rawPreviewUrl : null;
  const safeDownloadUrl = isSafeApiUrl(rawDownloadUrl) ? rawDownloadUrl : safePreviewUrl;

  const rawName =
    nonEmptyStr(materialRef?.original_name) ??
    nonEmptyStr(item.name) ??
    nonEmptyStr(item.title) ??
    nonEmptyStr(resolved?.original_name) ??
    nonEmptyStr(resolved?.name) ??
    nonEmptyStr(resolved?.title) ??
    nonEmptyStr(resultCapsule?.name) ??
    nonEmptyStr(resultCapsule?.title) ??
    '';
  const nameStr = String(rawName ?? '').trim();
  const hasRawHostPath =
    isRawHostPath(nameStr) ||
    isRawHostPath(rawPreviewUrl) ||
    isRawHostPath(rawDownloadUrl) ||
    isRawHostPath(item.path) ||
    isRawHostPath(item.file_path);

  const hasUnsafeUrl =
    (typeof rawPreviewUrl === 'string' && rawPreviewUrl.trim().length > 0 && !safePreviewUrl) ||
    (typeof rawDownloadUrl === 'string' && rawDownloadUrl.trim().length > 0 && !safeDownloadUrl);

  const refId = nonEmptyStr(item.ref);
  const materialId =
    nonEmptyStr(item.material_id) ||
    nonEmptyStr(materialRef?.material_id) ||
    nonEmptyStr(resolved?.material_id) ||
    null;

  const inlineBase64 =
    typeof item.content_base64 === 'string' && item.content_base64.length > 0
      ? item.content_base64
      : typeof resolved?.content_base64 === 'string' && resolved.content_base64.length > 0
        ? resolved.content_base64
        : null;
  const inlineText =
    typeof item.content === 'string'
      ? item.content
      : typeof item.text === 'string'
        ? item.text
        : typeof resultCapsule?.body === 'string'
          ? resultCapsule.body
          : typeof resolved?.content === 'string'
            ? resolved.content
            : typeof resolved?.text === 'string'
              ? resolved.text
              : null;

  const mimeRaw =
    nonEmptyStr(materialRef?.mime) ??
    nonEmptyStr(resolved?.mime) ??
    nonEmptyStr(item.mime) ??
    (resultCapsule ? nonEmptyStr(resultCapsule.mime) || 'text/plain' : null);
  const mimeInfo = classifyArtifactMime(mimeRaw);

  let bytes = null;
  const rawBytes = item.bytes ?? materialRef?.bytes ?? resolved?.bytes ?? resultCapsule?.bytes;
  if (rawBytes !== undefined && rawBytes !== null && rawBytes !== '') {
    const parsed = typeof rawBytes === 'number' ? rawBytes : Number(rawBytes);
    if (Number.isFinite(parsed) && parsed >= 0) bytes = parsed;
  } else if (typeof inlineText === 'string' && (resultCapsule || materialRef || resolved)) {
    bytes = new TextEncoder().encode(inlineText).length;
  }

  const versionRaw =
    nonEmptyStr(item.version) ??
    (materialRef?.revision != null ? canonicalArtifactRevision(materialRef.revision) : null) ??
    nonEmptyStr(resolved?.version) ??
    (resolved?.revision != null ? canonicalArtifactRevision(resolved.revision) : null) ??
    nonEmptyStr(resultCapsule?.version) ??
    null;
  const version = versionRaw !== null && versionRaw !== undefined && String(versionRaw).trim() !== ''
    ? String(versionRaw).trim()
    : null;

  const rawStatus =
    nonEmptyStr(item.status) ??
    nonEmptyStr(explicitResolved?.status) ??
    nonEmptyStr(materialRef?.status) ??
    (resultCapsule ? 'verified' : null);
  const rawStatusLower = rawStatus ? rawStatus.toLowerCase() : '';
  const explicitMissing = item.missing === true || resolvedMissing || MISSING_ARTIFACT_STATUSES.has(rawStatusLower);
  const refRequestedButUnverified = Boolean(refId && !resolvedValid && !resolvedMissing && !materialRef && !resultCapsule);
  const hasAuthoritativeSource = Boolean(
    materialRef ||
    resultCapsule ||
    (resolved && (resolved.material_ref || isSafeApiUrl(resolved.preview_url) || isSafeApiUrl(resolved.download_url) || typeof resolved.content === 'string' || typeof resolved.content_base64 === 'string' || resolved.status === 'active' || resolved.status === 'verified' || resolved.status === 'bound' || resolved.status === 'registered')) ||
    safePreviewUrl ||
    safeDownloadUrl
  );

  let verified = false;
  let authority_reason = 'missing_binding';
  if (hasRawHostPath) {
    verified = false;
    authority_reason = 'raw_host_path_rejected';
  } else if (explicitMissing) {
    verified = false;
    authority_reason = 'missing_file';
  } else if (refRequestedButUnverified) {
    verified = false;
    authority_reason = 'unverified_ref';
  } else if (hasUnsafeUrl && !materialRef && !resultCapsule) {
    verified = false;
    authority_reason = 'unsafe_url_rejected';
  } else if (rawStatusLower === 'unverified' || rawStatusLower === 'remote_unavailable') {
    verified = false;
    authority_reason = rawStatusLower;
  } else if (hasAuthoritativeSource) {
    verified = true;
    authority_reason = materialRef
      ? 'material_ref'
      : resultCapsule
        ? 'result_capsule'
        : resolved
          ? 'scoped_ref'
          : 'authorized_api';
  }

  const status = explicitMissing
    ? 'missing'
    : verified
      ? String(rawStatus || (materialRef ? 'bound' : resultCapsule ? 'verified' : 'ready'))
      : String(rawStatusLower === 'remote_unavailable' ? 'remote_unavailable' : 'unverified');

  const sha256 = normalizeSha256Hex(
    materialRef?.sha256 ?? resultCapsule?.sha256 ?? resolved?.sha256 ?? item.sha256 ?? null,
  );
  const outputRef = nonEmptyStr(item.output_ref) ?? nonEmptyStr(resultCapsule?.result_ref) ?? nonEmptyStr(resolved?.output_ref) ?? null;
  const taskId = nonEmptyStr(item.task_id) ?? nonEmptyStr(resolved?.task_id) ?? null;

  const rawVersions = Array.isArray(item.versions)
    ? item.versions
    : Array.isArray(resolved?.versions)
      ? resolved.versions
      : [];
  const versions = verified
    ? rawVersions
        .map((entry, idx) => normalizeSingleVersionEntry(entry, idx, nameStr || null))
        .filter(Boolean)
    : [];

  const effectiveCategory =
    mimeInfo.mime
      ? mimeInfo.category
      : inlineText !== null
        ? 'text'
        : 'binary';
  const canInlinePreview = verified && (
    mimeInfo.previewable ||
    (inlineText !== null && effectiveCategory !== 'binary')
  ) && (inlineBase64 !== null || inlineText !== null || Boolean(safePreviewUrl) || Boolean(materialRef && taskId) || Boolean(materialRef && materialId));

  return {
    verified,
    authority_reason,
    has_raw_host_path: hasRawHostPath,
    ref: refId,
    material_id: materialId,
    material_ref: materialRef,
    result_capsule: resultCapsule,
    output_ref: outputRef,
    task_id: taskId,
    name: nameStr || null,
    mime: mimeInfo.mime,
    category: effectiveCategory,
    badge: mimeInfo.mime ? mimeInfo.badge : (inlineText !== null ? 'TEXT' : 'FILE'),
    bytes,
    bytes_label: formatByteSize(bytes),
    version,
    versions,
    status,
    sha256,
    preview_url: safePreviewUrl,
    download_url: safeDownloadUrl,
    content_base64: verified ? inlineBase64 : null,
    content: verified ? inlineText : null,
    summary: nonEmptyStr(item.summary),
    previewable: mimeInfo.previewable || inlineText !== null,
    can_inline_preview: canInlinePreview,
    can_download: verified && Boolean(safeDownloadUrl || inlineBase64 !== null || inlineText !== null || materialRef || materialId),
  };
}

/**
 * Session-scoped, non-destructive iterative artifact version store (P1 / W05-5).
 * Preserves immutable prior revisions (`v1..vN`) without cross-session leakage,
 * persists across restarts via configured storage, and supports backend hydration.
 */
export function createArtifactVersionStore({ storage = null, storageKey = 'mimi:artifact-versions:v1', backendFetcher = null } = {}) {
  const bySession = new Map();
  const backing = storage || (typeof globalThis !== 'undefined' && globalThis.localStorage && typeof globalThis.localStorage.getItem === 'function' ? globalThis.localStorage : null);

  function loadFromStorage() {
    if (!backing || typeof backing.getItem !== 'function') return;
    try {
      const raw = backing.getItem(storageKey);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return;
      for (const [sid, entries] of Object.entries(parsed)) {
        if (!nonEmptyStr(sid) || !entries || typeof entries !== 'object' || Array.isArray(entries)) continue;
        const map = new Map();
        for (const [aid, list] of Object.entries(entries)) {
          if (nonEmptyStr(aid) && Array.isArray(list)) {
            map.set(aid, list.filter(v => v && typeof v === 'object'));
          }
        }
        bySession.set(sid, map);
      }
    } catch {
      // Corrupt persisted cache never crashes rendering; backend hydrate remains authoritative.
    }
  }

  function persistToStorage() {
    if (!backing || typeof backing.setItem !== 'function') return;
    try {
      const serialized = {};
      for (const [sid, map] of bySession.entries()) {
        serialized[sid] = Object.fromEntries(map.entries());
      }
      backing.setItem(storageKey, JSON.stringify(serialized));
    } catch {
      // Ignore storage quota errors in restricted environments.
    }
  }

  loadFromStorage();

  function bucket(sessionId) {
    const sid = nonEmptyStr(sessionId);
    if (!sid) throw new Error('session_id required for artifact version store');
    if (!bySession.has(sid)) bySession.set(sid, new Map());
    return bySession.get(sid);
  }

  function logicalKey(norm, explicitKey) {
    return (
      nonEmptyStr(explicitKey) ||
      norm.ref ||
      norm.output_ref ||
      norm.material_id ||
      norm.name ||
      'artifact'
    );
  }

  function record(sessionId, input, { artifactId = null, resolvedRef = null } = {}) {
    const map = bucket(sessionId);
    const norm = normalizeArtifactRecord(input, { resolvedRef });
    if (!norm.verified) return norm;
    const key = logicalKey(norm, artifactId);
    const existing = map.get(key) || [];
    const computedSha = norm.sha256 || (
      norm.content_base64
        ? computeSha256Hex(decodeBase64Bytes(norm.content_base64, norm.bytes))
        : norm.content !== null
          ? computeSha256Hex(norm.content)
          : null
    );
    const verLabel = norm.version || `v${existing.length + 1}`;
    const duplicateIdx = existing.findIndex(v =>
      (computedSha && v.sha256 && v.sha256 === computedSha && canonicalArtifactRevision(v.version) === canonicalArtifactRevision(verLabel)) ||
      (!computedSha && canonicalArtifactRevision(v.version) === canonicalArtifactRevision(verLabel) && v.preview_url === norm.preview_url && v.content === norm.content),
    );
    const snap = normalizeSingleVersionEntry(
      {
        ...norm,
        version: verLabel,
        sha256: computedSha,
      },
      duplicateIdx >= 0 ? duplicateIdx : existing.length,
      norm.name,
    );
    const nextList = duplicateIdx >= 0
      ? existing.map((item, idx) => (idx === duplicateIdx ? snap : item))
      : [...existing, snap];
    map.set(key, nextList);
    persistToStorage();
    return {
      ...norm,
      version: snap.version,
      sha256: snap.sha256,
      versions: structuredClone(nextList),
    };
  }

  function hydrate(sessionId, items, { artifactId = null } = {}) {
    const sid = nonEmptyStr(sessionId);
    if (!sid || !Array.isArray(items)) return [];
    const recorded = [];
    for (const item of items) {
      if (!item || typeof item !== 'object') continue;
      if (item.session_id && String(item.session_id) !== sid) continue;
      const res = record(sid, item, { artifactId: artifactId || item.artifact_id || null });
      if (res.verified) recorded.push(res);
    }
    return recorded;
  }

  async function hydrateFromBackend(sessionId, { fetcher = backendFetcher, url = null, artifactId = null } = {}) {
    const sid = nonEmptyStr(sessionId);
    if (!sid || typeof fetcher !== 'function') return [];
    const payload = await fetcher({ session_id: sid, url, artifact_id: artifactId });
    const items = Array.isArray(payload)
      ? payload
      : Array.isArray(payload?.items)
        ? payload.items
        : Array.isArray(payload?.versions)
          ? payload.versions
          : payload?.item
            ? [payload.item]
            : [];
    return hydrate(sid, items, { artifactId });
  }

  function listVersions(sessionId, artifactId) {
    const sid = nonEmptyStr(sessionId);
    if (!sid || !bySession.has(sid)) return [];
    const list = bySession.get(sid).get(nonEmptyStr(artifactId) || '') || [];
    return structuredClone(list);
  }

  function getVersion(sessionId, artifactId, versionOrIndex) {
    const list = listVersions(sessionId, artifactId);
    if (!list.length) return null;
    if (typeof versionOrIndex === 'number' && Number.isInteger(versionOrIndex)) {
      return list[versionOrIndex] || null;
    }
    const target = canonicalArtifactRevision(versionOrIndex);
    return list.find(v => v.version === String(versionOrIndex) || canonicalArtifactRevision(v.version) === target) || null;
  }

  function exportSnapshot(sessionId = null) {
    if (sessionId !== null) {
      const sid = nonEmptyStr(sessionId);
      if (!sid || !bySession.has(sid)) return {};
      return { [sid]: structuredClone(Object.fromEntries(bySession.get(sid).entries())) };
    }
    const out = {};
    for (const [sid, map] of bySession.entries()) {
      out[sid] = structuredClone(Object.fromEntries(map.entries()));
    }
    return out;
  }

  function clearSession(sessionId) {
    const sid = nonEmptyStr(sessionId);
    if (sid) {
      bySession.delete(sid);
      persistToStorage();
    }
  }

  function clear() {
    bySession.clear();
    persistToStorage();
  }

  return { record, hydrate, hydrateFromBackend, listVersions, getVersion, exportSnapshot, clearSession, clear };
}

export function artifactKey(item) {
  const ref = item?.material_ref;
  if (!ref || typeof ref !== 'object' || Array.isArray(ref)) throw new Error(tr(globalThis.document,'材料引用缺失','Material reference missing'));
  // Stable identity from the producer, never a display index or local path.
  return JSON.stringify(Object.fromEntries(Object.keys(ref).sort().map(k => [k, ref[k]])));
}

export function renderArtifacts(items, taskId, doc) {
  if (!Array.isArray(items)) throw new Error(tr(globalThis.document,'产物返回格式无效','Invalid artifact response'));
  return items.length ? `<div class="arts">${items.map(item => `<button class="artchip" data-act="art" data-task-id="${e(taskId)}" data-id="${e(artifactKey(item))}"><svg class="ico"><use href="#i-file"/></svg>${item.name||item.title?e(item.name||item.title):`<span data-delivery-artifact-fallback>${tr(doc,'产物','Artifact')}</span>`}</button>`).join('')}</div>` : `<p class="ro" data-delivery-empty>${tr(doc,'暂无授权产物。','No authorized artifacts.')}</p>`;
}

export function renderRuns(data) {
  const rows = data.evidence || [];
  return rows.map(row => `<div class="run"><b>${e(row.command_ref)}</b><span class="s">${e(row.outcome)} · ${e(row.producer)} · ${e(row.environment_ref)}</span><time>${e(row.observed_at)}</time><div class="code">${e(row.candidate_sha)}\n${e(row.target_sha)}\n${e((row.output_refs || []).join('\n'))}</div></div>`).join('') + `<div class="code">${e((data.output_refs || []).join('\n'))}</div>`;
}

export function renderGithub(data) {
  // Native monitor schema stays intact; rendering values as text retains branch,
  // PR/check status and observation times without treating monitor HTML as trusted.
  return `<div class="code">${e(JSON.stringify(data, null, 2))}</div>`;
}

export function renderPreview(data, doc) {
  const expectedSha = expectedArtifactSha256(data);
  if (typeof data.content_base64 === 'string') {
    const bytes = decodeBase64Bytes(data.content_base64, data.bytes, doc, expectedSha);
    const mime = data.material_ref?.mime || data.mime || 'application/octet-stream';
    if (/^text\/|^application\/(json|xml|javascript)/i.test(mime)) {
      return `<div class="code">${e(new TextDecoder().decode(bytes))}</div>`;
    }
    throw Object.assign(new Error(tr(doc || globalThis.document,'请通过材料原件入口查看此类型','Use the original material entry for this type')), {code:'BINARY_PREVIEW_REQUIRED'});
  }
  // U09 original/preview responses can supply readable text. URL grants stay
  // same-origin; the browser never opens raw output_refs or private host paths.
  if (typeof data.content === 'string' || typeof data.text === 'string') {
    const rawText = data.content ?? data.text;
    const bytes = new TextEncoder().encode(rawText);
    verifyArtifactIntegrity(bytes, { expectedBytes: data.bytes, expectedSha256: expectedSha, doc });
    return `<div class="code">${e(rawText)}</div>`;
  }
  const url = data.preview_url || data.url;
  if (isSafeApiUrl(url)) {
    return `<a class="artchip" href="${e(url)}" target="_blank" rel="noopener noreferrer" data-delivery-source-link>${tr(doc,'打开授权原件','Open authorized original')}</a>`;
  }
  throw Object.assign(new Error(tr(doc || globalThis.document,'授权预览未提供可读取内容','Authorized preview has no readable content')), {code: 'PREVIEW_UNAVAILABLE'});
}

export function createArtifactPreview(data, doc) {
  const mime = data.material_ref?.mime || data.mime || 'application/octet-stream';
  if (typeof data.content_base64 !== 'string' || /^text\/|^application\/(json|xml|javascript)/i.test(mime)) {
    return {html:renderPreview(data,doc)};
  }
  const expectedSha = expectedArtifactSha256(data);
  const bytes = decodeBase64Bytes(data.content_base64, data.bytes, doc, expectedSha);
  const computedSha256 = computeSha256Hex(bytes);
  const url = URL.createObjectURL(new Blob([bytes], {type:mime}));
  const originalName = data.material_ref?.original_name || data.name || 'artifact';
  const image = IMAGE_PREVIEW_MIME_RE.test(mime);
  const pdf = PDF_PREVIEW_MIME_RE.test(mime);
  const mediaHtml = image
    ? `<img src="${url}" alt="${e(originalName)}" style="max-width:100%">`
    : pdf
      ? `<iframe class="gu-art-pdf-frame" src="${url}" title="${e(originalName)}" referrerpolicy="no-referrer"></iframe>`
      : '';
  return {
    sha256: computedSha256,
    bytes: bytes.length,
    html: mediaHtml + `<a class="artchip" href="${url}" target="_blank" rel="noopener noreferrer" download="${e(originalName)}" data-delivery-source-link>${tr(doc,'打开授权原件','Open authorized original')}</a>`,
    dispose: () => URL.revokeObjectURL(url),
  };
}

export function createRichArtifactPreview(data, { doc, sandboxHtml = false, verifySha256 } = {}) {
  const mime = data?.material_ref?.mime || data?.mime || '';
  const info = classifyArtifactMime(mime);
  const name = data?.material_ref?.original_name || data?.name || tr(doc, '产物', 'Artifact');
  const expectedSha = expectedArtifactSha256(data);

  if (typeof data?.content_base64 === 'string') {
    const raw = atob(data.content_base64);
    const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
    const computedSha256 = verifyArtifactIntegrity(bytes, {
      expectedBytes: data.bytes,
      expectedSha256: expectedSha,
      verifySha256,
      doc,
    });
    if (info.category === 'json') {
      const rawText = new TextDecoder().decode(bytes);
      let formatted = rawText;
      try { formatted = JSON.stringify(JSON.parse(rawText), null, 2); } catch {}
      return {
        category: 'json',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<pre class="gu-art-pre gu-art-json"><code>${e(formatted)}</code></pre>`,
      };
    }
    if (info.category === 'html') {
      const rawHtml = new TextDecoder().decode(bytes);
      if (sandboxHtml) {
        const cspDoc = buildIsolatedInteractiveHtmlSrcdoc(rawHtml);
        return {
          category: 'html',
          mime: info.mime,
          bytes: bytes.length,
          sha256: computedSha256,
          html: `<iframe class="gu-art-html-frame" title="${e(name)}" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${e(cspDoc)}"></iframe>`,
        };
      }
      return {
        category: 'html',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="dsh-code-viewport">${highlightCodeLines(rawHtml, 'html')}</div>`,
      };
    }
    if (info.category === 'markdown') {
      const mdText = new TextDecoder().decode(bytes);
      return {
        category: 'markdown',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<article class="dsh-markdown-body">${renderMarkdownHtml(mdText)}</article>`,
      };
    }
    if (info.category === 'delimited') {
      const rawText = new TextDecoder().decode(bytes);
      const delim = info.mime === 'text/tab-separated-values' ? '\t' : ',';
      const { rows } = parseDelimitedRows(rawText, delim);
      const head = rows[0] || [];
      const bodyRows = rows.slice(1);
      return {
        category: 'delimited',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="dsh-table-wrap"><table class="dsh-table"><thead><tr>${head.map(c => `<th>${e(c)}</th>`).join('')}</tr></thead><tbody>${bodyRows.map(r => `<tr>${r.map(c => `<td>${e(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`,
      };
    }
    if (info.category === 'text' || info.category === 'code') {
      const text = new TextDecoder().decode(bytes);
      return {
        category: info.category,
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: info.category === 'code'
          ? `<div class="dsh-code-viewport">${highlightCodeLines(text, '')}</div>`
          : `<div class="dsh-code-viewport">${renderNumberedTextLines(text)}</div>`,
      };
    }
    const blobUrl = URL.createObjectURL(new Blob([bytes], { type: info.mime || 'application/octet-stream' }));
    if (info.category === 'image') {
      return {
        category: 'image',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="gu-art-media"><img class="gu-art-img" src="${blobUrl}" alt="${e(name)}" loading="lazy"></div>`,
        dispose: () => URL.revokeObjectURL(blobUrl),
      };
    }
    if (info.category === 'audio') {
      return {
        category: 'audio',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="dsh-media-card"><audio class="dsh-audio-player" controls preload="metadata" src="${blobUrl}"></audio></div>`,
        dispose: () => URL.revokeObjectURL(blobUrl),
      };
    }
    if (info.category === 'video') {
      return {
        category: 'video',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="dsh-media-card"><video class="dsh-video-player" controls playsinline preload="metadata" src="${blobUrl}"></video></div>`,
        dispose: () => URL.revokeObjectURL(blobUrl),
      };
    }
    if (info.category === 'pdf') {
      return {
        category: 'pdf',
        mime: info.mime,
        bytes: bytes.length,
        sha256: computedSha256,
        html: `<div class="gu-art-pdf"><iframe class="gu-art-pdf-frame" src="${blobUrl}" title="${e(name)}" referrerpolicy="no-referrer"></iframe></div>`,
        dispose: () => URL.revokeObjectURL(blobUrl),
      };
    }
    return {
      category: 'binary',
      mime: info.mime || 'application/octet-stream',
      bytes: bytes.length,
      sha256: computedSha256,
      html: `<div class="gu-art-unsupported" role="status"><p>${tr(doc, '此文件类型暂不支持在线预览，请下载授权原件查看。', 'Inline preview is not supported for this file type. Download the authorized original.')}</p><a class="gu-art-btn" href="${blobUrl}" target="_blank" rel="noopener noreferrer" download="${e(name)}">${tr(doc, '下载原件', 'Download original')}</a></div>`,
      dispose: () => URL.revokeObjectURL(blobUrl),
    };
  }

  const inlineText = typeof data?.content === 'string'
    ? data.content
    : typeof data?.text === 'string'
      ? data.text
      : typeof data?.result_capsule?.body === 'string'
        ? data.result_capsule.body
        : null;
  if (inlineText !== null) {
    const encoded = new TextEncoder().encode(inlineText);
    const computedSha256 = verifyArtifactIntegrity(encoded, {
      expectedBytes: data?.bytes,
      expectedSha256: expectedSha,
      verifySha256,
      doc,
    });
    if (info.category === 'json') {
      let formatted = inlineText;
      try { formatted = JSON.stringify(JSON.parse(inlineText), null, 2); } catch {}
      return {
        category: 'json',
        mime: info.mime || 'application/json',
        bytes: encoded.length,
        sha256: computedSha256,
        html: `<pre class="gu-art-pre gu-art-json"><code>${e(formatted)}</code></pre>`,
      };
    }
    if (info.category === 'html' && sandboxHtml) {
      const cspDoc = buildIsolatedInteractiveHtmlSrcdoc(inlineText);
      return {
        category: 'html',
        mime: info.mime || 'text/html',
        bytes: encoded.length,
        sha256: computedSha256,
        html: `<iframe class="gu-art-html-frame" title="${e(name)}" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${e(cspDoc)}"></iframe>`,
      };
    }
    if (info.category === 'markdown') {
      return {
        category: 'markdown',
        mime: info.mime || 'text/markdown',
        bytes: encoded.length,
        sha256: computedSha256,
        html: `<article class="dsh-markdown-body">${renderMarkdownHtml(inlineText)}</article>`,
      };
    }
    return {
      category: info.mime ? info.category : 'text',
      mime: info.mime || 'text/plain',
      bytes: encoded.length,
      sha256: computedSha256,
      html: `<pre class="gu-art-pre${info.category === 'code' ? ' gu-art-code' : ''}"><code>${e(inlineText)}</code></pre>`,
    };
  }

  const url = data?.preview_url || data?.url;
  if (isSafeApiUrl(url)) {
    if (info.category === 'image') {
      return {
        category: 'image',
        mime: info.mime,
        bytes: data?.bytes ?? null,
        sha256: expectedSha,
        html: `<div class="gu-art-media"><img class="gu-art-img" src="${e(url)}" alt="${e(name)}" loading="lazy"></div>`,
      };
    }
    if (info.category === 'pdf') {
      return {
        category: 'pdf',
        mime: info.mime,
        bytes: data?.bytes ?? null,
        sha256: expectedSha,
        html: `<div class="gu-art-pdf"><iframe class="gu-art-pdf-frame" src="${e(url)}" title="${e(name)}" referrerpolicy="no-referrer"></iframe></div>`,
      };
    }
    return {
      category: info.category,
      mime: info.mime,
      bytes: data?.bytes ?? null,
      sha256: expectedSha,
      html: `<div class="gu-art-unsupported" role="status"><p>${tr(doc, '此文件需通过授权原件入口打开。', 'Open this file through the authorized original link.')}</p><a class="gu-art-btn" href="${e(url)}" target="_blank" rel="noopener noreferrer" download="${e(name)}" data-delivery-source-link>${tr(doc, '打开授权原件', 'Open authorized original')}</a></div>`,
    };
  }

  throw Object.assign(
    new Error(tr(doc || globalThis.document, '授权预览未提供可读取内容', 'Authorized preview has no readable content')),
    { code: 'PREVIEW_UNAVAILABLE' },
  );
}

/** Async unified preview entrypoint backed directly by DSH document-preview renderers. */
export async function createUnifiedArtifactPreview(data, { doc, sandboxHtml = false, verifySha256, viewMode = null } = {}) {
  const mime = data?.material_ref?.mime || data?.mime || '';
  const name = data?.material_ref?.original_name || data?.name || 'artifact';
  const expectedSha = expectedArtifactSha256(data);
  let bytes = null;
  let text = null;
  let computedSha256 = expectedSha;

  if (typeof data?.content_base64 === 'string') {
    bytes = decodeBase64Bytes(data.content_base64, data.bytes, doc, expectedSha);
    computedSha256 = verifyArtifactIntegrity(bytes, { expectedBytes: data.bytes, expectedSha256: expectedSha, verifySha256, doc });
  } else if (typeof data?.content === 'string' || typeof data?.text === 'string' || typeof data?.result_capsule?.body === 'string') {
    text = data.content ?? data.text ?? data.result_capsule.body;
    computedSha256 = verifyArtifactIntegrity(new TextEncoder().encode(text), { expectedBytes: data.bytes, expectedSha256: expectedSha, verifySha256, doc });
  }

  const effectiveMode = viewMode || (mime === 'text/html' ? (sandboxHtml ? 'interactive' : 'source') : null);
  const rendered = await renderDocumentPreview({
    doc,
    name,
    mime,
    bytes,
    text,
    url: isSafeApiUrl(data?.preview_url || data?.url) ? (data.preview_url || data.url) : null,
    viewMode: effectiveMode,
  });
  return {
    ...rendered,
    sha256: computedSha256,
    bytes: bytes?.length ?? (text !== null ? new TextEncoder().encode(text).length : data?.bytes ?? null),
  };
}
