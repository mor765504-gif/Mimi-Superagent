// IC01-IC03: Unified Icon Registry & Sanitized Resolver
// Strict 4-tier resolution priority, zero eager network fetches, strict SVG/URL sanitization,
// and honest brandHit vs genericFallback telemetry (never inflates brandHit on fallback).

import {
  sanitizeSvgMarkup,
  validateMcpIconEntry,
  validateCachedFavicon,
  escAttr,
} from './sanitize.js';

export { sanitizeSvgMarkup };

const LOBE_COMMIT = '05260484d9f4de68f90cc87a634ae68fa4043efd';
const THESVG_COMMIT = '926287a24607a7e814514e2b99dc6742551a3cf1';
const LUCIDE_COMMIT = 'd912cb423d7822204e40ecd9f1d043c870fb8676';

export const BRAND_REGISTRY = Object.freeze({
  // AI Providers, Models & External Agents (Lobe Icons)
  deepseek: { file: 'deepseek.svg', label: 'DeepSeek', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  openrouter: { file: 'openrouter.svg', label: 'OpenRouter', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  openai: { file: 'openai.svg', label: 'OpenAI', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  anthropic: { file: 'anthropic.svg', label: 'Anthropic', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  claude: { file: 'claude.svg', label: 'Claude', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  claudecode: { file: 'claudecode.svg', label: 'Claude Code', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  google: { file: 'google.svg', label: 'Google', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  gemini: { file: 'gemini.svg', label: 'Gemini', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  geminicli: { file: 'geminicli.svg', label: 'Gemini CLI', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  qwen: { file: 'qwen.svg', label: 'Qwen', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  bailian: { file: 'bailian.svg', label: 'Bailian', kind: 'cloud', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  kimi: { file: 'kimi.svg', label: 'Kimi', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },

  // MCP, Apps, Cloud & Service Brands (TheSVG + compliant CN local marks)
  bilibili: { file: 'bilibili.svg', label: 'Bilibili', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  gmail: { file: 'gmail.svg', label: 'Gmail', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  calendar: { file: 'calendar.svg', label: 'Google Calendar', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  github: { file: 'github.svg', label: 'GitHub', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT', monochrome: true },
  youtube: { file: 'youtube.svg', label: 'YouTube', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  zotero: { file: 'zotero.svg', label: 'Zotero', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  feishu: { file: 'feishu.svg', label: 'Feishu / Lark', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  tencent_cos: { file: 'tencent_cos.svg', label: 'Tencent COS', kind: 'cloud', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  tencent: { file: 'tencent.svg', label: 'Tencent', kind: 'cloud', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  douyin: { file: 'douyin.svg', label: 'Douyin', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  wecom: { file: 'wecom.svg', label: 'WeCom (Tencent)', kind: 'service', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
  tencent_docs: { file: 'tencent_docs.svg', label: 'Tencent Docs', kind: 'service', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
});

export const BRAND_ALIASES = Object.freeze({
  'claude-code': 'claudecode',
  claude_code: 'claudecode',
  'gemini-cli': 'geminicli',
  gemini_cli: 'geminicli',
  codex: 'openai',
  'gpt-4': 'openai',
  'gpt-5': 'openai',
  'gpt-6': 'openai',
  chatgpt: 'openai',
  opus: 'anthropic',
  haiku: 'anthropic',
  sonnet: 'anthropic',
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
  'qwen-plus': 'qwen',
  'qwen-max': 'qwen',
  moonshot: 'kimi',
});

export const SYSTEM_REGISTRY = Object.freeze({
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
  // Roles
  coordinator: 'agent.svg',
  worker: 'code.svg',
  reviewer: 'check.svg',
  auditor: 'auth.svg',
  finance: 'docs.svg',
  law: 'docs.svg',
  security: 'auth.svg',
  ops: 'tool.svg',
  // Cloud & payment providers without dedicated local brand SVGs fall back honestly
  cloudflare: 'globe.svg',
  netlify: 'globe.svg',
  vercel: 'globe.svg',
  aws: 'storage.svg',
  gcp: 'storage.svg',
  azure: 'storage.svg',
  cloud: 'storage.svg',
  stripe: 'auth.svg',
  alipay: 'auth.svg',
  wechat_pay: 'auth.svg',
  apple_pay: 'auth.svg',
  payment: 'auth.svg',
  commerce: 'auth.svg',
  generic: 'generic.svg',
});

const resolutionStats = {
  total: 0,
  brandHits: 0,
  genericFallbacks: 0,
};

export function getIconResolutionStats() {
  return { ...resolutionStats };
}

export function resetIconResolutionStats() {
  resolutionStats.total = 0;
  resolutionStats.brandHits = 0;
  resolutionStats.genericFallbacks = 0;
}

function normalizeId(raw) {
  const s = String(raw || '').trim().toLowerCase();
  if (!s) return '';
  if (BRAND_ALIASES[s]) return BRAND_ALIASES[s];
  // Match model families by prefix (e.g. gpt-6.1-sol -> openai, claude-3.7 -> claude, deepseek-v4 -> deepseek)
  if (/^(gpt-|o[134]-|chatgpt)/.test(s)) return 'openai';
  if (/^claude/.test(s)) return s.includes('code') ? 'claudecode' : 'claude';
  if (/^gemini/.test(s)) return s.includes('cli') ? 'geminicli' : 'gemini';
  if (/^deepseek/.test(s)) return 'deepseek';
  if (/^qwen/.test(s)) return 'qwen';
  if (/^kimi/.test(s)) return 'kimi';
  return s;
}

function parseIdentity(identity) {
  if (typeof identity === 'string') {
    return { id: identity.trim(), name: identity.trim() };
  }
  if (identity && typeof identity === 'object') {
    return {
      id: String(identity.id || identity.provider || identity.agent_id || identity.tool_name || identity.model || '').trim(),
      name: String(identity.name || identity.title || identity.label || identity.id || '').trim(),
      kind: identity.kind ? String(identity.kind).trim().toLowerCase() : '',
      category: identity.category ? String(identity.category).trim().toLowerCase() : '',
      role: identity.role ? String(identity.role).trim().toLowerCase() : '',
      mcp_icons: identity.mcp_icons,
      cached_favicon_url: identity.cached_favicon_url,
      domain: identity.domain ? String(identity.domain).trim() : '',
    };
  }
  return { id: '', name: '' };
}

function recordResolution(brandHit) {
  resolutionStats.total += 1;
  if (brandHit) resolutionStats.brandHits += 1;
  else resolutionStats.genericFallbacks += 1;
}

/**
 * Resolve an icon following strict 4-tier priority:
 * 1. Trusted & validated MCP icons metadata (brandHit: true)
 * 2. Local static brand SVG (/web/assets/icons/brand/...) (brandHit: true)
 * 3. Existing trusted cached favicon (never eager network fetch) (brandHit: true)
 * 4. Local Lucide system functional fallback (/web/assets/icons/system/...) (brandHit: false, genericFallback: true)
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
      recordResolution(true);
      return {
        id: canonicalId || 'mcp',
        src: valid.src,
        inlineSvg: valid.inlineSvg,
        alt: label,
        label,
        source: 'mcp_metadata',
        brandHit: true,
        genericFallback: false,
        brandColorPreserved: true,
        monochrome: false,
        upstream: 'mcp_metadata',
      };
    }
  }

  // Tier 2: Local static brand SVG
  const brand = BRAND_REGISTRY[canonicalId];
  if (brand) {
    recordResolution(true);
    return {
      id: canonicalId,
      src: `/web/assets/icons/brand/${brand.file}`,
      inlineSvg: null,
      alt: brand.label || label,
      label: brand.label || label,
      source: 'brand_local',
      brandHit: true,
      genericFallback: false,
      brandColorPreserved: true,
      monochrome: Boolean(brand.monochrome),
      upstream: `${brand.upstream}@${brand.commit}`,
    };
  }

  const fallbackKey =
    (SYSTEM_REGISTRY[canonicalId] && canonicalId) ||
    (SYSTEM_REGISTRY[parsed.role] && parsed.role) ||
    (SYSTEM_REGISTRY[parsed.category] && parsed.category) ||
    (SYSTEM_REGISTRY[parsed.kind] && parsed.kind) ||
    'generic';
  const sysFile = SYSTEM_REGISTRY[fallbackKey] || SYSTEM_REGISTRY.generic;
  const fallbackSrc = `/web/assets/icons/system/${sysFile}`;

  // Tier 3: Existing trusted cached favicon (supplied/cached only; zero startup fetch)
  const favicon = validateCachedFavicon(parsed.cached_favicon_url);
  if (favicon) {
    recordResolution(true);
    return {
      id: canonicalId || parsed.domain || 'favicon',
      src: favicon,
      fallbackSrc,
      inlineSvg: null,
      alt: label,
      label,
      source: 'cached_favicon',
      brandHit: true,
      genericFallback: false,
      brandColorPreserved: true,
      monochrome: false,
      upstream: 'cached_favicon',
    };
  }

  // Tier 4: Local Lucide system functional fallback (honestly marked genericFallback: true, brandHit: false)
  recordResolution(false);
  return {
    id: fallbackKey,
    src: fallbackSrc,
    fallbackSrc,
    inlineSvg: null,
    alt: label,
    label,
    source: 'system_fallback',
    brandHit: false,
    genericFallback: true,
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
  const hitAttr = `data-brand-hit="${resolved.brandHit ? 'true' : 'false'}" data-generic-fallback="${resolved.genericFallback ? 'true' : 'false'}"`;
  const monoAttr = resolved.monochrome === true ? ' data-icon-monochrome="true"' : '';

  if (resolved.inlineSvg) {
    return `<span class="mimi-icon mimi-icon--inline${extraClass}" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${hitAttr} ${colorAttr}${monoAttr} style="width:${size}px;height:${size}px" role="img" aria-label="${escAttr(resolved.alt)}">${resolved.inlineSvg}</span>`;
  }

  return `<img class="mimi-icon${extraClass}" src="${escAttr(resolved.src)}" alt="${escAttr(resolved.alt)}" width="${size}" height="${size}" loading="lazy" decoding="async" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${hitAttr} ${colorAttr}${monoAttr} />`;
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
    wrap.setAttribute('data-brand-hit', String(Boolean(resolved.brandHit)));
    wrap.setAttribute('data-generic-fallback', String(Boolean(resolved.genericFallback)));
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
  img.setAttribute('data-brand-hit', String(Boolean(resolved.brandHit)));
  img.setAttribute('data-generic-fallback', String(Boolean(resolved.genericFallback)));
  img.setAttribute('data-brand-color', String(resolved.brandColorPreserved));
  if (resolved.monochrome === true) img.setAttribute('data-icon-monochrome', 'true');
  if (resolved.fallbackSrc && resolved.fallbackSrc !== resolved.src && typeof img.addEventListener === 'function') {
    img.addEventListener('error', () => {
      if (img.getAttribute?.('src') !== resolved.fallbackSrc) {
        img.setAttribute('src', resolved.fallbackSrc);
        img.setAttribute('data-icon-source', 'system_fallback');
        img.setAttribute('data-brand-hit', 'false');
        img.setAttribute('data-generic-fallback', 'true');
        img.setAttribute('data-brand-color', 'false');
        img.setAttribute('data-icon-monochrome', 'true');
      }
    }, { once: true });
  }
  return img;
}
