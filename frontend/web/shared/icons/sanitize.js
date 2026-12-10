// IC01-IC03: Strict SVG & Icon Source Sanitizer
// Strips scriptable tags, event handlers, javascript:/data:text/html URIs,
// external SSRF references, CSS expression()/url(), and oversized SVGs.

export const MAX_SVG_BYTES = 65536;

export const UNSAFE_SVG_PATTERN = /<\s*(script|foreignObject|iframe|object|embed|link|meta|base|animate|set)\b|\son[a-z0-9_-]+\s*=|javascript:|vbscript:|data\s*:\s*text\/html|expression\s*\(|@import|url\s*\(\s*["']?\s*(?:https?:|\/\/|javascript:|data\s*:\s*text\/html)|<\s*(?:use|image)\b[^>]*(?:https?:|\/\/|javascript:|data\s*:\s*text\/html)/i;

export function escAttr(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

/**
 * Strictly sanitize SVG markup by stripping dangerous elements, event handlers,
 * javascript:/data:text/html URIs, CSS expressions/imports, external references,
 * and enforcing a strict byte-size ceiling.
 * Returns empty string if no valid safe <svg> root remains.
 */
export function sanitizeSvgMarkup(svgText, { maxBytes = MAX_SVG_BYTES } = {}) {
  if (typeof svgText !== 'string' || !svgText.trim()) return '';
  if (svgText.length > maxBytes) return '';

  let s = svgText
    .replace(/<\?xml[\s\S]*?\?>/gi, '')
    .replace(/<!DOCTYPE[\s\S]*?>/gi, '')
    .replace(/<!--[\s\S]*?-->/g, '');

  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|link|meta|base|animate|set)\b[\s\S]*?<\s*\/\s*\1\s*>/gi, '');
  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|link|meta|base|animate|set)\b[^>]*\/?>/gi, '');
  s = s.replace(/\s+on[a-z0-9_-]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '');
  s = s.replace(/\s+(?:xlink:)?(?:href|src)\s*=\s*(["'])\s*(?:javascript:|vbscript:|data\s*:\s*text\/html|https?:|\/\/)[^"']*\1/gi, '');
  s = s.replace(/<\s*(use|image)\b[^>]*(?:https?:|\/\/|javascript:|vbscript:|data\s*:\s*text\/html)[^>]*\/?>/gi, '');
  s = s.replace(/expression\s*\([^)]*\)/gi, '');
  s = s.replace(/@import[^;]*;?/gi, '');
  s = s.replace(/url\s*\(\s*["']?\s*(?:https?:|\/\/|javascript:|vbscript:|data\s*:\s*text\/html)[^)]*\)/gi, 'none');

  const match = s.match(/<svg\b[\s\S]*?<\/svg>/i);
  if (!match) return '';
  const cleaned = match[0].trim();
  if (!cleaned || cleaned.length > maxBytes) return '';
  if (UNSAFE_SVG_PATTERN.test(cleaned)) return '';
  return cleaned;
}

export function decodeSvgDataUri(uri) {
  const m = String(uri).match(/^data:image\/svg\+xml(?:;(charset=[^;,]+|base64))*,([\s\S]*)$/i);
  if (!m) return null;
  const isBase64 = /;base64/i.test(uri.split(',')[0]);
  const payload = m[2] || '';
  try {
    if (isBase64) {
      if (typeof atob === 'function') return atob(payload);
      if (typeof Buffer !== 'undefined') return Buffer.from(payload, 'base64').toString('utf-8');
      return null;
    }
    return decodeURIComponent(payload);
  } catch {
    return null;
  }
}

export function isSafeHttpUrl(rawUrl, { allowCredentials = false } = {}) {
  try {
    const parsed = new URL(String(rawUrl));
    if (parsed.protocol !== 'https:') return false;
    if (!allowCredentials && (parsed.username || parsed.password)) return false;
    return true;
  } catch {
    return false;
  }
}

export function validateMcpIconEntry(entry, { allowRemote = false, maxBytes = MAX_SVG_BYTES } = {}) {
  if (!entry) return null;
  if (typeof entry === 'string') {
    const trimmed = entry.trim();
    if (trimmed.startsWith('<')) {
      if (UNSAFE_SVG_PATTERN.test(trimmed)) return null;
      const clean = sanitizeSvgMarkup(trimmed, { maxBytes });
      return clean ? { inlineSvg: clean, src: null } : null;
    }
    entry = { src: trimmed };
  }
  if (typeof entry !== 'object') return null;

  const rawSvg = typeof entry.svg === 'string' ? entry.svg : typeof entry.inlineSvg === 'string' ? entry.inlineSvg : null;
  if (rawSvg) {
    if (UNSAFE_SVG_PATTERN.test(rawSvg)) return null;
    const clean = sanitizeSvgMarkup(rawSvg, { maxBytes });
    return clean ? { inlineSvg: clean, src: null } : null;
  }

  const src = typeof entry.src === 'string' ? entry.src.trim() : typeof entry.url === 'string' ? entry.url.trim() : '';
  if (!src) return null;
  if (/^(?:javascript:|vbscript:|file:|data\s*:\s*text\/html)/i.test(src)) return null;

  if (/^data:image\/svg\+xml/i.test(src)) {
    const decoded = decodeSvgDataUri(src);
    if (!decoded || UNSAFE_SVG_PATTERN.test(decoded)) return null;
    const clean = sanitizeSvgMarkup(decoded, { maxBytes });
    return clean ? { inlineSvg: clean, src: null } : null;
  }

  if (/^data:image\/(?:png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(src)) {
    return { inlineSvg: null, src };
  }

  if (src.startsWith('/web/') && !src.includes('..')) {
    return { inlineSvg: null, src };
  }

  if (allowRemote && isSafeHttpUrl(src)) {
    return { inlineSvg: null, src };
  }

  return null;
}

export function validateCachedFavicon(rawUrl) {
  if (typeof rawUrl !== 'string' || !rawUrl.trim()) return null;
  const s = rawUrl.trim();
  if (/^(?:javascript:|vbscript:|file:|data\s*:\s*text\/html)/i.test(s)) return null;
  if (/^data:image\/(?:png|jpeg|jpg|webp|gif|x-icon|vnd\.microsoft\.icon);base64,[A-Za-z0-9+/=]+$/i.test(s)) {
    return s;
  }
  if ((s.startsWith('/web/') || s.startsWith('/cache/')) && !s.includes('..')) {
    return s;
  }
  if (isSafeHttpUrl(s)) {
    return s;
  }
  return null;
}

export function validateIconSrc(rawSrc) {
  if (typeof rawSrc !== 'string') return null;
  const trimmed = rawSrc.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('//') || trimmed.includes('..')) return null;
  if (/^(?:javascript:|vbscript:|file:|data\s*:\s*text\/html)/i.test(trimmed)) return null;
  if (trimmed.startsWith('/web/') || trimmed.startsWith('/cache/')) return trimmed;
  if (isSafeHttpUrl(trimmed)) return trimmed;
  return null;
}
