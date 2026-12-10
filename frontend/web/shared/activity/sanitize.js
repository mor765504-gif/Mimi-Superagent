// Pure presentation sanitization, status normalization, and formatting helpers.
// Zero network calls, zero state mutation, XSS-safe by construction.

export const ACTIVITY_STATUSES = Object.freeze([
  'running',
  'completed',
  'failed',
  'waiting_user',
  'cancelled',
  'unknown',
]);

const STATUS_SET = new Set(ACTIVITY_STATUSES);

const STATUS_LABELS = Object.freeze({
  zh: Object.freeze({
    running: '进行中',
    completed: '已完成',
    failed: '已失败',
    waiting_user: '等待确认',
    cancelled: '已取消',
    unknown: '状态未知',
  }),
  en: Object.freeze({
    running: 'Running',
    completed: 'Completed',
    failed: 'Failed',
    waiting_user: 'Waiting for you',
    cancelled: 'Cancelled',
    unknown: 'Unknown',
  }),
});

export function resolveLang(locale, doc) {
  const raw = typeof locale === 'string' && locale.trim()
    ? locale.trim().toLowerCase()
    : String(doc?.documentElement?.lang || 'zh-CN').toLowerCase();
  return raw.startsWith('en') ? 'en' : 'zh';
}

export function normalizeStatus(status) {
  if (typeof status !== 'string') return 'unknown';
  const normalized = status.trim().toLowerCase();
  return STATUS_SET.has(normalized) ? normalized : 'unknown';
}

export function getStatusLabel(status, lang = 'zh') {
  const canonical = normalizeStatus(status);
  const table = lang === 'en' ? STATUS_LABELS.en : STATUS_LABELS.zh;
  return table[canonical] || table.unknown;
}

/**
 * Strictly allows only http: and https: URLs.
 * Rejects javascript:, data:, vbscript:, file:, control characters, etc.
 */
export function sanitizeUrl(rawUrl) {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    if (!parsed.hostname) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Allows local static asset paths (e.g. /web/assets/icons/...) or http/https URLs
 * for trusted icon images. Rejects protocol-relative //, javascript:, data:text/html, etc.
 */
export function sanitizeIconSrc(rawSrc) {
  if (typeof rawSrc !== 'string') return null;
  const trimmed = rawSrc.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('//')) return null;
  if (trimmed.startsWith('/') || trimmed.startsWith('./') || trimmed.startsWith('../')) {
    return trimmed;
  }
  return sanitizeUrl(trimmed);
}

/**
 * Defensively validates inline SVG returned by an external icon resolver.
 * Rejects scripts, event handlers, foreignObject, javascript:, data:text/html,
 * and external <use>/<image> references.
 */
export function sanitizeInlineSvg(rawSvg) {
  if (typeof rawSvg !== 'string') return null;
  const trimmed = rawSvg.trim();
  if (!trimmed.startsWith('<svg') || !trimmed.endsWith('</svg>')) return null;
  const forbidden = [
    /<\s*script\b/i,
    /<\s*foreignObject\b/i,
    /<\s*iframe\b/i,
    /<\s*object\b/i,
    /<\s*embed\b/i,
    /\bon[a-z]+\s*=/i,
    /javascript\s*:/i,
    /vbscript\s*:/i,
    /data\s*:\s*text\/html/i,
    /<\s*(?:use|image)\b[^>]*(?:xlink:)?href\s*=\s*["']\s*(?:https?:|\/\/|data:|javascript:)/i,
  ];
  for (const pattern of forbidden) {
    if (pattern.test(trimmed)) return null;
  }
  return trimmed;
}

export function extractDomain(urlOrDomain) {
  if (typeof urlOrDomain !== 'string') return '';
  const trimmed = urlOrDomain.trim();
  if (!trimmed) return '';
  const safe = sanitizeUrl(trimmed);
  if (safe) {
    try {
      return new URL(safe).hostname.replace(/^www\./i, '');
    } catch {
      return '';
    }
  }
  // Plain domain fallback (no scheme, no path/spaces/dangerous chars)
  if (/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(trimmed)) {
    return trimmed.replace(/^www\./i, '').toLowerCase();
  }
  return '';
}

export function parseTimestamp(value) {
  if (value == null || value === '') return null;
  if (typeof value === 'number' && Number.isFinite(value)) {
    // Support both epoch ms (> 1e11) and epoch seconds (> 1e9)
    if (value > 1e11) return value;
    if (value > 1e9) return value * 1000;
    return null;
  }
  if (typeof value === 'string') {
    const num = Number(value);
    if (Number.isFinite(num) && value.trim() !== '') {
      return parseTimestamp(num);
    }
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function formatElapsed(ms, lang = 'zh') {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return '';
  const totalSeconds = Math.floor(ms / 1000);
  if (totalSeconds < 1) {
    return lang === 'en' ? '<1s' : '<1 秒';
  }
  if (totalSeconds < 60) {
    return lang === 'en' ? `${totalSeconds}s` : `${totalSeconds} 秒`;
  }
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  const padded = String(secs).padStart(2, '0');
  return lang === 'en' ? `${mins}m ${padded}s` : `${mins} 分 ${padded} 秒`;
}

export function safeFormatPayload(value) {
  if (value === undefined || value === null) return '';
  if (typeof value === 'string') return value;
  try {
    const seen = new WeakSet();
    return JSON.stringify(
      value,
      (_key, val) => {
        if (val && typeof val === 'object') {
          if (seen.has(val)) return '[Circular]';
          seen.add(val);
        }
        return val;
      },
      2
    );
  } catch {
    return String(value);
  }
}

export function stableActivityKey(activity, fallbackIndex = 0) {
  if (!activity || typeof activity !== 'object') return `activity:${fallbackIndex}`;
  const aid = activity.activity_id != null ? String(activity.activity_id) : '';
  const sid = activity.session_id != null ? String(activity.session_id) : '';
  const rid = activity.run_id != null ? String(activity.run_id) : '';
  if (aid) {
    return sid || rid ? `${sid}::${rid}::${aid}` : aid;
  }
  const type = String(activity.type || 'generic');
  const title = String(activity.title || activity.tool_name || '');
  return `${sid}::${rid}::${type}::${title}::${fallbackIndex}`;
}

const HIDDEN_BLOCK_TYPES = new Set([
  'thinking',
  'redacted_thinking',
  'reasoning_encrypted',
  'encrypted_reasoning',
  'internal_monologue',
  'cot',
]);

const VISIBLE_SUMMARY_BLOCK_TYPES = new Set([
  'summary_text',
  'summary',
  'reasoning_summary',
  'text',
]);

export function stripReasoningScratchpadTags(raw) {
  if (typeof raw !== 'string' || !raw) return '';
  let cleaned = raw
    .replace(/<REASONING_SCRATCHPAD>[\s\S]*?<\/REASONING_SCRATCHPAD>/gi, '')
    .replace(/<REASONING_SCRATCHPAD>[\s\S]*$/gi, '')
    .replace(/<think>[\s\S]*?<\/think>/gi, '')
    .replace(/<think>[\s\S]*$/gi, '');
  return cleaned.trim();
}

export function extractVisibleSummaryBlocks(blocks) {
  if (!Array.isArray(blocks)) return [];
  const out = [];
  for (const block of blocks) {
    if (typeof block === 'string') {
      const text = stripReasoningScratchpadTags(block);
      if (text) out.push(text);
      continue;
    }
    if (!block || typeof block !== 'object') continue;
    const bType = typeof block.type === 'string' ? block.type.trim().toLowerCase() : '';
    if (bType && HIDDEN_BLOCK_TYPES.has(bType)) continue;
    if (bType && !VISIBLE_SUMMARY_BLOCK_TYPES.has(bType)) continue;
    const rawText = typeof block.text === 'string'
      ? block.text
      : (typeof block.summary === 'string' ? block.summary : '');
    const text = stripReasoningScratchpadTags(rawText);
    if (text) out.push(text);
  }
  return out;
}

/**
 * Extracts ONLY visible reasoning summary text from an ActivityItem.
 * Never reads hidden CoT fields (reasoning_content, chain_of_thought, encrypted_content, etc.)
 * and strips raw <think> / <REASONING_SCRATCHPAD> blocks.
 */
export function extractVisibleSummaryText(activity) {
  if (!activity || typeof activity !== 'object') return '';
  if (typeof activity.summary === 'string') {
    const cleaned = stripReasoningScratchpadTags(activity.summary);
    if (cleaned) return cleaned;
  } else if (Array.isArray(activity.summary)) {
    const parts = extractVisibleSummaryBlocks(activity.summary);
    if (parts.length > 0) return parts.join('\n\n');
  }
  if (Array.isArray(activity.summary_blocks)) {
    const parts = extractVisibleSummaryBlocks(activity.summary_blocks);
    if (parts.length > 0) return parts.join('\n\n');
  }
  if (typeof activity.reasoning === 'string') {
    const cleaned = stripReasoningScratchpadTags(activity.reasoning);
    if (cleaned) return cleaned;
  }
  if (typeof activity.content === 'string') {
    const cleaned = stripReasoningScratchpadTags(activity.content);
    if (cleaned) return cleaned;
  }
  return '';
}

export function normalizeSourceItem(item) {
  if (!item) return null;
  if (typeof item === 'string') {
    const url = sanitizeUrl(item);
    const domain = extractDomain(url || item);
    if (!url && !domain) return null;
    return {
      title: domain || item,
      domain,
      url,
      snippet: '',
      cached_favicon_url: null,
    };
  }
  if (typeof item !== 'object') return null;
  const url = sanitizeUrl(item.source_url || item.url || item.href || '');
  const domain = extractDomain(item.domain || item.host || url || '');
  const rawTitle = typeof item.title === 'string' && item.title.trim()
    ? item.title.trim()
    : (typeof item.label === 'string' && item.label.trim() ? item.label.trim() : '');
  const title = rawTitle || domain || (url ? url : '');
  if (!title && !domain && !url) return null;
  const snippet = typeof item.snippet === 'string'
    ? item.snippet
    : (typeof item.summary === 'string' ? item.summary : '');
  const rawFavicon=item.cached_favicon_url;
  const cachedFavicon=typeof rawFavicon==='string' && rawFavicon.length<=90000 && /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(rawFavicon)?rawFavicon:sanitizeIconSrc(rawFavicon || item.favicon || '');
  return {
    title,
    domain: domain || title,
    url,
    snippet,
    cached_favicon_url: cachedFavicon,
    favicon_host: typeof item.favicon_host==='string'?item.favicon_host:null,
  };
}
