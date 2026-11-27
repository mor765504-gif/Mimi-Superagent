// SEAM-UI / UI01: Static Brand & System Icon Resolver
// Strict 4-tier resolution priority, zero eager network fetches, strict SVG/URL sanitization.

const LOBE_COMMIT = '05260484d9f4de68f90cc87a634ae68fa4043efd';
const THESVG_COMMIT = '926287a24607a7e814514e2b99dc6742551a3cf1';
const LUCIDE_COMMIT = 'd912cb423d7822204e40ecd9f1d043c870fb8676';

const BRAND_REGISTRY = Object.freeze({
  // AI Providers, Models & External Agents (Lobe Icons)
  deepseek: { file: 'deepseek.svg', label: 'DeepSeek', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  openrouter: { file: 'openrouter.svg', label: 'OpenRouter', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  openai: { file: 'openai.svg', label: 'OpenAI', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  anthropic: { file: 'anthropic.svg', label: 'Anthropic', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  claude: { file: 'claude.svg', label: 'Claude', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  claudecode: { file: 'claudecode.svg', label: 'Claude Code', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  google: { file: 'google.svg', label: 'Google', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  gemini: { file: 'gemini.svg', label: 'Gemini', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  geminicli: { file: 'geminicli.svg', label: 'Gemini CLI', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  qwen: { file: 'qwen.svg', label: 'Qwen', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  bailian: { file: 'bailian.svg', label: 'Bailian', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  kimi: { file: 'kimi.svg', label: 'Kimi', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },

  // MCP, Apps & Service Brands (TheSVG + compliant CN local marks)
  bilibili: { file: 'bilibili.svg', label: 'Bilibili', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  gmail: { file: 'gmail.svg', label: 'Gmail', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  calendar: { file: 'calendar.svg', label: 'Google Calendar', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  github: { file: 'github.svg', label: 'GitHub', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT', monochrome: true },
  youtube: { file: 'youtube.svg', label: 'YouTube', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  zotero: { file: 'zotero.svg', label: 'Zotero', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  feishu: { file: 'feishu.svg', label: 'Feishu / Lark', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  tencent_cos: { file: 'tencent_cos.svg', label: 'Tencent COS', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  tencent: { file: 'tencent.svg', label: 'Tencent', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  douyin: { file: 'douyin.svg', label: 'Douyin', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  wecom: { file: 'wecom.svg', label: 'WeCom (Tencent)', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
  tencent_docs: { file: 'tencent_docs.svg', label: 'Tencent Docs', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
});

const BRAND_ALIASES = Object.freeze({
  'claude-code': 'claudecode',
  claude_code: 'claudecode',
  'gemini-cli': 'geminicli',
  gemini_cli: 'geminicli',
  codex: 'openai',
  'google-calendar': 'calendar',
  google_calendar: 'calendar',
  lark: 'feishu',
  'tencent-cos': 'tencent_cos',
  tencentcloud: 'tencent_cos',
  'tencent-docs': 'tencent_docs',
  'bilibili-video-teardown': 'bilibili',
  'douyin-video-teardown': 'douyin',
  'deepseek-flash': 'deepseek',
  'deepseek-chat': 'deepseek',
  'deepseek-reasoner': 'deepseek',
});

const SYSTEM_REGISTRY = Object.freeze({
  messaging: 'messaging.svg',
  docs: 'docs.svg',
  storage: 'storage.svg',
  media: 'media.svg',
  mail: 'mail.svg',
  calendar: 'calendar.svg',
  code: 'code.svg',
  research: 'research.svg',
  search: 'search.svg',
  web_search: 'globe.svg',
  globe: 'globe.svg',
  tool: 'tool.svg',
  mcp: 'mcp.svg',
  skill: 'skill.svg',
  agent: 'agent.svg',
  external_agent: 'agent.svg',
  reasoning: 'reasoning.svg',
  memory: 'reasoning.svg',
  auth: 'auth.svg',
  auth_wait: 'auth.svg',
  shield: 'auth.svg',
  link: 'link.svg',
  'link-intake': 'link.svg',
  'share-intake': 'link.svg',
  'video-analysis': 'media.svg',
  'flight-compare': 'globe.svg',
  browser_handoff: 'globe.svg',
  task_recovery: 'clock.svg',
  check: 'check.svg',
  clock: 'clock.svg',
  generic: 'generic.svg',
});

const UNSAFE_SVG_PATTERN = /<\s*(script|foreignObject|iframe|object|embed|link|meta)\b|\son[a-z0-9_-]+\s*=|javascript:|data\s*:\s*text\/html|expression\s*\(|<\s*(?:use|image)\b[^>]*(?:https?:|\/\/)/i;

function escAttr(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function normalizeId(raw) {
  const s = String(raw || '').trim().toLowerCase();
  if (!s) return '';
  return BRAND_ALIASES[s] || s;
}

/**
 * Strictly sanitize SVG markup by stripping dangerous elements, event handlers,
 * javascript:/data:text/html URIs, and external references.
 * Returns empty string if no valid <svg> root remains.
 */
export function sanitizeSvgMarkup(svgText) {
  if (typeof svgText !== 'string' || !svgText.trim()) return '';
  let s = svgText
    .replace(/<\?xml[\s\S]*?\?>/gi, '')
    .replace(/<!DOCTYPE[\s\S]*?>/gi, '')
    .replace(/<!--[\s\S]*?-->/g, '');

  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|link|meta)\b[\s\S]*?<\s*\/\s*\1\s*>/gi, '');
  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|link|meta)\b[^>]*\/?>/gi, '');
  s = s.replace(/\s+on[a-z0-9_-]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '');
  s = s.replace(/\s+(?:xlink:)?(?:href|src)\s*=\s*(["'])\s*(?:javascript:|data\s*:\s*text\/html|vbscript:|https?:|\/\/)[^"']*\1/gi, '');
  s = s.replace(/<\s*(use|image)\b[^>]*(?:https?:|\/\/|javascript:|data\s*:\s*text\/html)[^>]*\/?>/gi, '');

  const match = s.match(/<svg\b[\s\S]*?<\/svg>/i);
  if (!match) return '';
  return match[0].trim();
}

function decodeSvgDataUri(uri) {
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

function isSafeHttpUrl(rawUrl, { allowCredentials = false } = {}) {
  try {
    const parsed = new URL(String(rawUrl));
    if (parsed.protocol !== 'https:') return false;
    if (!allowCredentials && (parsed.username || parsed.password)) return false;
    return true;
  } catch {
    return false;
  }
}

function validateMcpIconEntry(entry, { allowRemote = false } = {}) {
  if (!entry) return null;
  if (typeof entry === 'string') {
    const trimmed = entry.trim();
    if (trimmed.startsWith('<')) {
      if (UNSAFE_SVG_PATTERN.test(trimmed)) return null;
      const clean = sanitizeSvgMarkup(trimmed);
      return clean ? { inlineSvg: clean, src: null } : null;
    }
    entry = { src: trimmed };
  }
  if (typeof entry !== 'object') return null;

  const rawSvg = typeof entry.svg === 'string' ? entry.svg : typeof entry.inlineSvg === 'string' ? entry.inlineSvg : null;
  if (rawSvg) {
    if (UNSAFE_SVG_PATTERN.test(rawSvg)) return null;
    const clean = sanitizeSvgMarkup(rawSvg);
    return clean ? { inlineSvg: clean, src: null } : null;
  }

  const src = typeof entry.src === 'string' ? entry.src.trim() : typeof entry.url === 'string' ? entry.url.trim() : '';
  if (!src) return null;
  if (/^(?:javascript:|vbscript:|file:|data\s*:\s*text\/html)/i.test(src)) return null;

  if (/^data:image\/svg\+xml/i.test(src)) {
    const decoded = decodeSvgDataUri(src);
    if (!decoded || UNSAFE_SVG_PATTERN.test(decoded)) return null;
    const clean = sanitizeSvgMarkup(decoded);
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

function validateCachedFavicon(rawUrl) {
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

function parseIdentity(identity) {
  if (typeof identity === 'string') {
    return { id: identity.trim(), name: identity.trim() };
  }
  if (identity && typeof identity === 'object') {
    return {
      id: String(identity.id || identity.provider || identity.agent_id || identity.tool_name || '').trim(),
      name: String(identity.name || identity.title || identity.label || identity.id || '').trim(),
      kind: identity.kind ? String(identity.kind).trim().toLowerCase() : '',
      category: identity.category ? String(identity.category).trim().toLowerCase() : '',
      mcp_icons: identity.mcp_icons,
      cached_favicon_url: identity.cached_favicon_url,
      domain: identity.domain ? String(identity.domain).trim() : '',
    };
  }
  return { id: '', name: '' };
}

/**
 * Resolve an icon following strict 4-tier priority:
 * 1. Trusted & validated MCP icons metadata
 * 2. Local static brand SVG (/web/assets/icons/brand/...)
 * 3. Existing trusted cached favicon (never eager network fetch)
 * 4. Local Lucide system functional fallback (/web/assets/icons/system/...)
 */
export function resolveIcon(identity, options = {}) {
  const parsed = parseIdentity(identity);
  const canonicalId = normalizeId(parsed.id);
  const label = parsed.name || parsed.id || 'Capability';
  const allowRemote = options.allowRemote === true;

  // Tier 1: Trusted & validated MCP icons metadata
  const mcpList = Array.isArray(parsed.mcp_icons)
    ? parsed.mcp_icons
    : parsed.mcp_icons
      ? [parsed.mcp_icons]
      : [];
  for (const entry of mcpList) {
    const valid = validateMcpIconEntry(entry, { allowRemote });
    if (valid) {
      return {
        id: canonicalId || 'mcp',
        src: valid.src,
        inlineSvg: valid.inlineSvg,
        alt: label,
        label,
        source: 'mcp_metadata',
        brandColorPreserved: true,
        monochrome: false,
        upstream: 'mcp_metadata',
      };
    }
  }

  // Tier 2: Local static brand SVG
  const brand = BRAND_REGISTRY[canonicalId];
  if (brand) {
    return {
      id: canonicalId,
      src: `/web/assets/icons/brand/${brand.file}`,
      inlineSvg: null,
      alt: brand.label || label,
      label: brand.label || label,
      source: 'brand_local',
      brandColorPreserved: true,
      monochrome: Boolean(brand.monochrome),
      upstream: `${brand.upstream}@${brand.commit}`,
    };
  }

  const fallbackKey =
    (SYSTEM_REGISTRY[canonicalId] && canonicalId) ||
    (SYSTEM_REGISTRY[parsed.category] && parsed.category) ||
    (SYSTEM_REGISTRY[parsed.kind] && parsed.kind) ||
    'generic';
  const sysFile = SYSTEM_REGISTRY[fallbackKey] || SYSTEM_REGISTRY.generic;
  const fallbackSrc = `/web/assets/icons/system/${sysFile}`;

  // Tier 3: Existing trusted cached favicon (supplied/cached only; zero startup fetch)
  const favicon = validateCachedFavicon(parsed.cached_favicon_url);
  if (favicon) {
    return {
      id: canonicalId || parsed.domain || 'favicon',
      src: favicon,
      fallbackSrc,
      inlineSvg: null,
      alt: label,
      label,
      source: 'cached_favicon',
      brandColorPreserved: true,
      monochrome: false,
      upstream: 'cached_favicon',
    };
  }

  // Tier 4: Local Lucide system functional fallback
  return {
    id: fallbackKey,
    src: fallbackSrc,
    fallbackSrc,
    inlineSvg: null,
    alt: label,
    label,
    source: 'system_fallback',
    brandColorPreserved: false,
    monochrome: true,
    upstream: `lucide-icons/lucide@${LUCIDE_COMMIT}`,
  };
}

/**
 * Render safe HTML string for a resolved icon (<img> or sanitized inline <svg>).
 */
export function renderIconHTML(identity, options = {}) {
  const size = Number.isFinite(options.size) && options.size > 0 ? Math.round(options.size) : 20;
  const resolved = resolveIcon(identity, options);
  const extraClass = options.className ? ` ${escAttr(options.className)}` : '';
  const colorAttr = resolved.brandColorPreserved ? 'data-brand-color="true"' : 'data-brand-color="false"';
  const monoAttr = resolved.monochrome === true ? ' data-icon-monochrome="true"' : '';

  if (resolved.inlineSvg) {
    return `<span class="mimi-icon mimi-icon--inline${extraClass}" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${colorAttr}${monoAttr} style="width:${size}px;height:${size}px" role="img" aria-label="${escAttr(resolved.alt)}">${resolved.inlineSvg}</span>`;
  }

  return `<img class="mimi-icon${extraClass}" src="${escAttr(resolved.src)}" alt="${escAttr(resolved.alt)}" width="${size}" height="${size}" loading="lazy" decoding="async" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${colorAttr}${monoAttr} />`;
}

/**
 * Create a DOM element for a resolved icon without executing unsafe HTML.
 */
export function createIconElement(doc, identity, options = {}) {
  const targetDoc = doc || globalThis.document;
  if (!targetDoc?.createElement) return null;
  const size = Number.isFinite(options.size) && options.size > 0 ? Math.round(options.size) : 20;
  const resolved = resolveIcon(identity, options);

  if (resolved.inlineSvg) {
    const wrap = targetDoc.createElement('span');
    wrap.className = `mimi-icon mimi-icon--inline${options.className ? ` ${options.className}` : ''}`;
    wrap.setAttribute('role', 'img');
    wrap.setAttribute('aria-label', resolved.alt);
    wrap.setAttribute('data-icon-id', resolved.id);
    wrap.setAttribute('data-icon-source', resolved.source);
    wrap.setAttribute('data-brand-color', String(resolved.brandColorPreserved));
    if (resolved.monochrome === true) wrap.setAttribute('data-icon-monochrome', 'true');
    if (wrap.style) {
      wrap.style.width = `${size}px`;
      wrap.style.height = `${size}px`;
    }
    wrap.innerHTML = resolved.inlineSvg;
    return wrap;
  }

  const img = targetDoc.createElement('img');
  img.className = `mimi-icon${options.className ? ` ${options.className}` : ''}`;
  img.setAttribute('src', resolved.src);
  img.setAttribute('alt', resolved.alt);
  img.setAttribute('width', String(size));
  img.setAttribute('height', String(size));
  img.setAttribute('loading', 'lazy');
  img.setAttribute('decoding', 'async');
  img.setAttribute('data-icon-id', resolved.id);
  img.setAttribute('data-icon-source', resolved.source);
  img.setAttribute('data-brand-color', String(resolved.brandColorPreserved));
  if (resolved.monochrome === true) img.setAttribute('data-icon-monochrome', 'true');
  if (resolved.fallbackSrc && resolved.fallbackSrc !== resolved.src && typeof img.addEventListener === 'function') {
    img.addEventListener('error', () => {
      if (img.getAttribute?.('src') !== resolved.fallbackSrc) {
        img.setAttribute('src', resolved.fallbackSrc);
        img.setAttribute('data-icon-source', 'system_fallback');
        img.setAttribute('data-brand-color', 'false');
        img.setAttribute('data-icon-monochrome', 'true');
      }
    }, { once: true });
  }
  return img;
}
