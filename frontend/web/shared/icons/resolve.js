// IC01-IC03: Unified Icon Registry & Sanitized Resolver
// Strict 4-tier resolution priority, zero eager network fetches, strict SVG/URL sanitization,
// and honest brandHit vs genericFallback telemetry (never inflates brandHit on fallback).

import {
  sanitizeSvgMarkup,
  validateMcpIconEntry,
  validateCachedFavicon,
  escAttr,
} from './sanitize.js';

import { brandForWebsite, websiteHostname, safeSiteFavicon, MCP_SERVICE_ICON_ALIASES, MCP_EXACT_ICON_ALIASES } from './site-identity.js';
import { FILETYPE_REGISTRY, VSCODE_ICONS_COMMIT, resolveFileTypeIcon } from './filetype.js';

export { sanitizeSvgMarkup, resolveFileTypeIcon, FILETYPE_REGISTRY };

const LOBE_COMMIT = '05260484d9f4de68f90cc87a634ae68fa4043efd';
const THESVG_COMMIT = '926287a24607a7e814514e2b99dc6742551a3cf1';
const SIMPLE_ICONS_COMMIT = '43ae128a54f326a1f3a5dd64e0b2a18ce14b5e48';
const LUCIDE_COMMIT = 'd912cb423d7822204e40ecd9f1d043c870fb8676';
const ELEPAY_COMMIT = '1d2caa44bc7782034959552f8c016e64c92953da';

const CREDIT_CARD_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="100%" height="100%" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="16" rx="3"/><path d="M2 10h20"/></svg>';

export const BRAND_REGISTRY = Object.freeze({
  aws: { file: 'aws.svg', label: 'AWS', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  azure: { file: 'azure.svg', label: 'Microsoft Azure', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  cloudflare: { file: 'cloudflare.svg', label: 'Cloudflare', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  notion: { file: 'notion.svg', label: 'Notion', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  figma: { file: 'figma.svg', label: 'Figma', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  huggingface: { file: 'huggingface.svg', label: 'Hugging Face', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  vercel: { file: 'vercel.svg', label: 'Vercel', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  zapier: { file: 'zapier.svg', label: 'Zapier', kind: 'service', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  // Pinned upstream additions for provider and migration surfaces.
  codex: { file: 'codex.svg', label: 'Codex', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  hermesagent: { file: 'hermesagent.svg', label: 'Hermes Agent', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  openclaw: { file: 'openclaw.svg', label: 'OpenClaw', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  minimax: { file: 'minimax.svg', label: 'MiniMax', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT' },
  ollama: { file: 'ollama.svg', label: 'Ollama', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  lmstudio: { file: 'lmstudio.svg', label: 'LM Studio', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  cursor: { file: 'cursor.svg', label: 'Cursor', kind: 'agent', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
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
  tencent_cloud: { file: 'tencent_cos.svg', label: 'Tencent Cloud', kind: 'cloud', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  tencent: { file: 'tencent.svg', label: 'Tencent', kind: 'cloud', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  douyin: { file: 'douyin.svg', label: 'Douyin', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  wecom: { file: 'wecom.svg', label: 'WeCom (Tencent)', kind: 'service', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
  tencent_docs: { file: 'tencent_docs.svg', label: 'Tencent Docs', kind: 'service', upstream: 'local_cn_fallback', commit: 'local', license: 'Apache-2.0' },
  slack: { file: 'slack.svg', label: 'Slack', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  twilio: { file: 'twilio.svg', label: 'Twilio', kind: 'service', upstream: 'glincker/thesvg', commit: THESVG_COMMIT, license: 'MIT' },
  groq: { file: 'groq.svg', label: 'Groq', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },
  xai: { file: 'xai.svg', label: 'xAI', kind: 'model', upstream: 'lobehub/lobe-icons', commit: LOBE_COMMIT, license: 'MIT', monochrome: true },

  // Simple Icons (CC0-1.0, normalized fill="currentColor" for 4-theme adaptation)
  linear: { file: 'linear.svg', label: 'Linear', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  jira: { file: 'jira.svg', label: 'Jira', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  confluence: { file: 'confluence.svg', label: 'Confluence', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  gitlab: { file: 'gitlab.svg', label: 'GitLab', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  bitbucket: { file: 'bitbucket.svg', label: 'Bitbucket', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  postgresql: { file: 'postgresql.svg', label: 'PostgreSQL', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  mongodb: { file: 'mongodb.svg', label: 'MongoDB', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  redis: { file: 'redis.svg', label: 'Redis', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  docker: { file: 'docker.svg', label: 'Docker', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  kubernetes: { file: 'kubernetes.svg', label: 'Kubernetes', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  stripe: { file: 'stripe.svg', label: 'Stripe', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  shopify: { file: 'shopify.svg', label: 'Shopify', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  airtable: { file: 'airtable.svg', label: 'Airtable', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  hubspot: { file: 'hubspot.svg', label: 'HubSpot', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  dropbox: { file: 'dropbox.svg', label: 'Dropbox', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  discord: { file: 'discord.svg', label: 'Discord', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  telegram: { file: 'telegram.svg', label: 'Telegram', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  whatsapp: { file: 'whatsapp.svg', label: 'WhatsApp', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  reddit: { file: 'reddit.svg', label: 'Reddit', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  x: { file: 'x.svg', label: 'X', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  wikipedia: { file: 'wikipedia.svg', label: 'Wikipedia', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  arxiv: { file: 'arxiv.svg', label: 'arXiv', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  stackoverflow: { file: 'stackoverflow.svg', label: 'Stack Overflow', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  npm: { file: 'npm.svg', label: 'npm', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  pypi: { file: 'pypi.svg', label: 'PyPI', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  digitalocean: { file: 'digitalocean.svg', label: 'DigitalOcean', kind: 'cloud', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  hetzner: { file: 'hetzner.svg', label: 'Hetzner', kind: 'cloud', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  alibabacloud: { file: 'alibabacloud.svg', label: 'Alibaba Cloud', kind: 'cloud', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  supabase: { file: 'supabase.svg', label: 'Supabase', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  prisma: { file: 'prisma.svg', label: 'Prisma', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  sentry: { file: 'sentry.svg', label: 'Sentry', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  datadog: { file: 'datadog.svg', label: 'Datadog', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  grafana: { file: 'grafana.svg', label: 'Grafana', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  paypal: { file: 'paypal.svg', label: 'PayPal', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  spotify: { file: 'spotify.svg', label: 'Spotify', kind: 'service', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  nvidia: { file: 'nvidia.svg', label: 'NVIDIA', kind: 'model', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  mistralai: { file: 'mistralai.svg', label: 'Mistral AI', kind: 'model', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },
  perplexity: { file: 'perplexity.svg', label: 'Perplexity', kind: 'model', upstream: 'simple-icons/simple-icons', commit: SIMPLE_ICONS_COMMIT, license: 'CC0-1.0', monochrome: true },

  // See assets/icons/payment/THIRD_PARTY_NOTICES.md for bundled usage terms.
  visa: { directory: 'payment', file: 'creditcard_visa.png', label: 'Visa', kind: 'payment', upstream: 'elestyle/elepay-payment-logos', commit: ELEPAY_COMMIT },
  mastercard: { directory: 'payment', file: 'creditcard_mastercard.png', label: 'Mastercard', kind: 'payment', upstream: 'elestyle/elepay-payment-logos', commit: ELEPAY_COMMIT },
  unionpay: { directory: 'payment', file: 'unionpay.png', label: 'UnionPay', kind: 'payment', upstream: 'elestyle/elepay-payment-logos', commit: ELEPAY_COMMIT },
});

export const BRAND_ALIASES = Object.freeze({
  'codex-agent': 'codex',
  hermes: 'hermesagent',
  'hermes-agent': 'hermesagent',
  'lm-studio': 'lmstudio',
  'open-claw': 'openclaw',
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
  aliyun: 'alibabacloud',
  'alibaba-cloud': 'alibabacloud',
  alibaba_cloud: 'alibabacloud',
  grok: 'xai',
  mistral: 'mistralai',
  'mistral-ai': 'mistralai',
  postgres: 'postgresql',
  k8s: 'kubernetes',
  twitter: 'x',
  stack_overflow: 'stackoverflow',
  'stack-overflow': 'stackoverflow',
  visa_intelligent_commerce: 'visa',
  visa_vic: 'visa',
  mastercard_agent_pay: 'mastercard',
  tencent_cloud_compute: 'tencent_cloud',
});

const FUNCTIONAL_FALLBACKS = Object.freeze({
  alipay: 'creditcard',
  wechat_pay: 'creditcard',
  apple_pay: 'creditcard',
  payment: 'creditcard',
  commerce: 'creditcard',
  apple_maps: 'globe',
  weatherkit: 'service_fallback',
  foodpanda: 'service_fallback',
  grabfood: 'service_fallback',
  taobao_shangou: 'service_fallback',
  jd_waimai: 'service_fallback',
});

export const SYSTEM_REGISTRY = Object.freeze({
  'file': 'file.svg',
  'folder': 'folder.svg',
  'folder-open': 'folder-open.svg',
  'file-spreadsheet': 'file-spreadsheet.svg',
  'file-archive': 'file-archive.svg',
  'server': 'server.svg',
  'laptop': 'laptop.svg',
  'book-open': 'book-open.svg',
  'key-round': 'key-round.svg',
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
  // Cloud providers without dedicated local brand icons fall back honestly
  cloudflare: 'globe.svg',
  netlify: 'globe.svg',
  vercel: 'globe.svg',
  aws: 'storage.svg',
  gcp: 'storage.svg',
  azure: 'storage.svg',
  cloud: 'storage.svg',
  service_fallback: 'generic.svg',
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
  if (Object.hasOwn(BRAND_ALIASES, s)) return BRAND_ALIASES[s];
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
      id: String(identity.id || identity.service_id || identity.provider || identity.agent_id || identity.tool_name || identity.model || '').trim(),
      name: String(identity.name || identity.title || identity.label || identity.id || '').trim(),
      kind: identity.kind ? String(identity.kind).trim().toLowerCase() : '',
      category: identity.category ? String(identity.category).trim().toLowerCase() : '',
      role: identity.role ? String(identity.role).trim().toLowerCase() : '',
      mcp_icons: identity.mcp_icons,
      cached_favicon_url: identity.cached_favicon_url,
      domain: identity.domain ? String(identity.domain).trim() : '',
      url: typeof identity.source_url === 'string' ? identity.source_url : (typeof identity.url === 'string' ? identity.url : ''),
      favicon_host: identity.favicon_host,
      mime: identity.mime ? String(identity.mime).trim() : '',
      open: identity.open === true,
    };
  }
  return { id: '', name: '' };
}

const VSCODE_UPSTREAM_ALIAS = Object.freeze(
  Object.fromEntries(
    Object.entries(FILETYPE_REGISTRY).map(([id, entry]) => [
      entry.upstreamFilename.replace(/\.svg$/i, '').toLowerCase(),
      id,
    ]),
  ),
);

function resolveNamespacedIcon(rawId, label) {
  const m = String(rawId || '').match(/^(lobe|thesvg|simple-icons|lucide|vscode-icons):([a-z0-9._-]+)$/i);
  if (!m) return null;
  const ns = m[1].toLowerCase();
  const slug = m[2].toLowerCase();

  const expectedUpstream =
    ns === 'lobe' ? 'lobehub/lobe-icons'
      : ns === 'thesvg' ? 'glincker/thesvg'
        : ns === 'simple-icons' ? 'simple-icons/simple-icons'
          : null;

  if (expectedUpstream) {
    const candidate = Object.hasOwn(BRAND_REGISTRY, slug)
      ? slug
      : (Object.hasOwn(BRAND_ALIASES, slug) ? BRAND_ALIASES[slug] : '');
    const brand = candidate && Object.hasOwn(BRAND_REGISTRY, candidate) ? BRAND_REGISTRY[candidate] : null;
    if (brand && brand.upstream === expectedUpstream) {
      recordResolution(true);
      return {
        id: candidate,
        iconifyId: `${ns}:${slug}`,
        src: localBrandSrc(brand),
        inlineSvg: null,
        alt: label || brand.label,
        label: label || brand.label,
        source: 'brand_local',
        brandHit: true,
        genericFallback: false,
        brandColorPreserved: true,
        monochrome: Boolean(brand.monochrome),
        upstream: `${brand.upstream}@${brand.commit}`,
      };
    }
  } else if (ns === 'lucide') {
    const sysFile = Object.hasOwn(SYSTEM_REGISTRY, slug) ? SYSTEM_REGISTRY[slug] : null;
    if (sysFile) {
      const src = `/web/assets/icons/system/${sysFile}`;
      recordResolution(false);
      return {
        id: slug,
        iconifyId: `lucide:${slug}`,
        src,
        fallbackSrc: src,
        inlineSvg: null,
        alt: label || slug,
        label: label || slug,
        source: 'system_fallback',
        brandHit: false,
        genericFallback: true,
        brandColorPreserved: false,
        monochrome: true,
        upstream: `lucide-icons/lucide@${LUCIDE_COMMIT}`,
      };
    }
  } else if (ns === 'vscode-icons') {
    const ftId = Object.hasOwn(FILETYPE_REGISTRY, slug)
      ? slug
      : (Object.hasOwn(VSCODE_UPSTREAM_ALIAS, slug) ? VSCODE_UPSTREAM_ALIAS[slug] : null);
    if (ftId) {
      const entry = FILETYPE_REGISTRY[ftId];
      const fallbackSrc = ftId === 'folder-open'
        ? '/web/assets/icons/system/folder-open.svg'
        : ftId === 'folder'
          ? '/web/assets/icons/system/folder.svg'
          : '/web/assets/icons/system/file.svg';
      recordResolution(false);
      return {
        id: ftId,
        iconifyId: `vscode-icons:${slug}`,
        src: `/web/assets/icons/filetype/${entry.file}`,
        fallbackSrc,
        inlineSvg: null,
        alt: label || entry.label,
        label: label || entry.label,
        source: 'filetype_local',
        brandHit: false,
        genericFallback: ftId === 'default-file',
        brandColorPreserved: true,
        monochrome: false,
        upstream: `vscode-icons/vscode-icons@${VSCODE_ICONS_COMMIT}`,
      };
    }
  }

  // Known local Iconify namespace with unbundled slug: honest local fallback, zero CDN fetch.
  const fallbackSrc = `/web/assets/icons/system/${SYSTEM_REGISTRY.generic}`;
  recordResolution(false);
  return {
    id: 'generic',
    iconifyId: `${ns}:${slug}`,
    src: fallbackSrc,
    fallbackSrc,
    inlineSvg: null,
    alt: label || slug,
    label: label || slug,
    source: 'system_fallback',
    brandHit: false,
    genericFallback: true,
    brandColorPreserved: false,
    monochrome: true,
    upstream: `lucide-icons/lucide@${LUCIDE_COMMIT}`,
  };
}

function recordResolution(brandHit) {
  resolutionStats.total += 1;
  if (brandHit) resolutionStats.brandHits += 1;
  else resolutionStats.genericFallbacks += 1;
}

function localBrandSrc(brand) {
  return `/web/assets/icons/${brand.directory || 'brand'}/${brand.file}`;
}

/**
 * Resolve an icon following strict 4-tier priority:
 * 1. Trusted & validated MCP icons metadata (brandHit: true)
 * 2. Bundled brand image (brandHit: true)
 * 3. Existing trusted cached favicon (never eager network fetch) (brandHit: true)
 * 4. Local Lucide system functional fallback (/web/assets/icons/system/...) (brandHit: false, genericFallback: true)
 */
// Website identities bypass model-family normalization (e.g. claude.example.com is not Claude).
function resolveWebsiteIcon(parsed) {
  const host=parsed.url?websiteHostname(parsed.url):websiteHostname(parsed.domain||parsed.id,{domainOnly:true});
  const label=parsed.name||host||'Source';
  const fallbackSrc='/web/assets/icons/system/globe.svg';
  const favicon=safeSiteFavicon(parsed.cached_favicon_url,host,parsed.favicon_host);
  if(favicon){recordResolution(true);return {id:host,src:favicon,fallbackSrc,inlineSvg:null,alt:label,label,source:'cached_favicon',brandHit:true,genericFallback:false,brandColorPreserved:true,monochrome:false,upstream:'host_site_favicon'};}
  const id=brandForWebsite(host);
  const brand=Object.hasOwn(BRAND_REGISTRY,id)?BRAND_REGISTRY[id]:null;
  if(brand){recordResolution(true);return {id,src:localBrandSrc(brand),fallbackSrc,inlineSvg:null,alt:label,label,source:'brand_local',brandHit:true,genericFallback:false,brandColorPreserved:true,monochrome:Boolean(brand.monochrome),upstream:brand.upstream+'@'+brand.commit};}
  recordResolution(false);return {id:'globe',host,src:fallbackSrc,fallbackSrc,inlineSvg:null,alt:label,label,source:'system_fallback',brandHit:false,genericFallback:true,brandColorPreserved:false,monochrome:true,upstream:'lucide-icons/lucide@'+LUCIDE_COMMIT};
}

export function resolveIcon(identity, options = {}) {
  const parsed = parseIdentity(identity);
  if(parsed.kind==='source'||parsed.kind==='website')return resolveWebsiteIcon(parsed);
  if(parsed.kind==='file'||parsed.kind==='filetype'||parsed.kind==='directory'||parsed.kind==='folder'){
    const ft=resolveFileTypeIcon(parsed.name||parsed.id,{isDirectory:parsed.kind==='directory'||parsed.kind==='folder',mime:parsed.mime,open:parsed.open,alt:parsed.name||parsed.id||undefined});
    recordResolution(false);
    return ft;
  }
  const serviceAlias=Object.hasOwn(MCP_SERVICE_ICON_ALIASES,parsed.id)?MCP_SERVICE_ICON_ALIASES[parsed.id]:null;
  const canonicalId = serviceAlias || normalizeId(parsed.id);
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

  // Local Iconify-compatible namespace layer (lobe:*, thesvg:*, simple-icons:*, lucide:*, vscode-icons:*)
  const namespaced = resolveNamespacedIcon(parsed.id, label);
  if (namespaced) return namespaced;

  // Tier 2: Bundled brand image
  const brand = Object.hasOwn(BRAND_REGISTRY, canonicalId) ? BRAND_REGISTRY[canonicalId] : null;
  if (brand) {
    const vendorAlias = (canonicalId === 'tencent_cloud' || brand.directory === 'payment') &&
      canonicalId !== parsed.id.toLowerCase();
    const brandLabel = serviceAlias || (vendorAlias && parsed.name && parsed.name !== parsed.id)
      ? label
      : (brand.label || label);
    recordResolution(true);
    return {
      id: canonicalId,
      src: localBrandSrc(brand),
      inlineSvg: null,
      alt: brandLabel,
      label: brandLabel,
      brand_scope: vendorAlias || (serviceAlias && !MCP_EXACT_ICON_ALIASES.includes(parsed.id)) ? 'vendor' : 'identity',
      source: 'brand_local',
      brandHit: true,
      genericFallback: false,
      brandColorPreserved: true,
      monochrome: Boolean(brand.monochrome),
      upstream: `${brand.upstream}@${brand.commit}`,
    };
  }

  const fallbackKey =
    [canonicalId, parsed.role, parsed.category, parsed.kind]
      .map(key => Object.hasOwn(FUNCTIONAL_FALLBACKS, key) ? FUNCTIONAL_FALLBACKS[key] : key)
      .find(key => key === 'creditcard' || Object.hasOwn(SYSTEM_REGISTRY, key)) ||
    'generic';
  const sysFile = fallbackKey === 'creditcard' ? SYSTEM_REGISTRY.generic : SYSTEM_REGISTRY[fallbackKey];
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
    inlineSvg: fallbackKey === 'creditcard' ? CREDIT_CARD_SVG : null,
    alt: label,
    label,
    source: 'system_fallback',
    brandHit: false,
    genericFallback: true,
    brandColorPreserved: false,
    monochrome: true,
    upstream: fallbackKey === 'creditcard' ? 'local' : `lucide-icons/lucide@${LUCIDE_COMMIT}`,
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
  const favHostAttr = resolved.source === 'system_fallback' && resolved.host ? ` data-site-favicon-host="${escAttr(resolved.host)}"` : '';

  if (resolved.inlineSvg) {
    return `<span class="mimi-icon mimi-icon--inline${extraClass}" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${hitAttr} ${colorAttr}${monoAttr} style="width:${size}px;height:${size}px" role="img" aria-label="${escAttr(resolved.alt)}">${resolved.inlineSvg}</span>`;
  }

  return `<img class="mimi-icon${extraClass}" src="${escAttr(resolved.src)}" alt="${escAttr(resolved.alt)}" width="${size}" height="${size}" loading="lazy" decoding="async" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" ${hitAttr} ${colorAttr}${monoAttr}${favHostAttr} />`;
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
  if (resolved.source === 'system_fallback' && resolved.host) img.setAttribute('data-site-favicon-host', resolved.host);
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
