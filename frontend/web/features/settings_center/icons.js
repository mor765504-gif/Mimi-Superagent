// Sanitized Brand Icon Helper for Settings Center (Model Providers & Cloud Environments).

const BRAND_FILES = Object.freeze({
  'openai-codex': 'openai.svg',
  openai: 'openai.svg',
  anthropic: 'anthropic.svg',
  claude: 'claude.svg',
  deepseek: 'deepseek.svg',
  openrouter: 'openrouter.svg',
  google: 'google.svg',
  gemini: 'gemini.svg',
  qwen: 'qwen.svg',
  bailian: 'bailian.svg',
  kimi: 'kimi.svg',
  ollama: 'ollama.svg',
  lmstudio: 'lmstudio.svg',
  'nous-portal': 'nous.svg',
  nous: 'nous.svg',
  aliyun: 'aliyun.svg',
  aws: 'aws.svg',
  digitalocean: 'digitalocean.svg',
  hetzner: 'hetzner.svg',
  volcengine: 'volcengine.svg',
  tencent: 'tencent.svg',
  tencent_cos: 'tencent_cos.svg',
});

const escAttr = v => String(v ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

const MONO_BRAND_IDS = new Set([
  'openai-codex',
  'openai',
  'anthropic',
  'ollama',
  'lmstudio',
  'digitalocean',
  'hetzner',
  'github',
  'generic',
]);

export function resolveBrandIconPath(brandId) {
  const key = String(brandId || '').trim().toLowerCase();
  const file = BRAND_FILES[key];
  if (file) return `/web/assets/icons/brand/${file}`;
  return '/web/assets/icons/system/generic.svg';
}

export function renderBrandIconHTML(brandId, label = '') {
  const key = String(brandId || '').trim().toLowerCase();
  const path = resolveBrandIconPath(brandId);
  const alt = escAttr(label || brandId || 'Provider');
  const isMono = MONO_BRAND_IDS.has(key) || !BRAND_FILES[key];
  return `<span class="sc-brand-icon" data-brand-icon="${escAttr(String(brandId || 'generic'))}"${isMono ? ' data-mono="true"' : ''} aria-hidden="true"><img src="${escAttr(path)}" alt="${alt}" loading="lazy"></span>`;
}
