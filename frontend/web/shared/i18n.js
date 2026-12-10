// Display preferences never change authority, sessions or chat drafts.
const read=k=>{try{return localStorage.getItem(k)}catch{return null}};
const save=(k,v)=>{try{localStorage.setItem(k,v)}catch{}};
let lang=read('mimi.language')==='en'?'en':'zh';

export const PRODUCT_NOTICES = Object.freeze({
  beta: Object.freeze({
    zh: '此为测试版，部分功能仅供预览。',
    en: 'This is a beta release; some features are preview-only.',
  }),
  aiDisclaimer: Object.freeze({
    zh: 'AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。',
    en: 'AI-generated information should be evaluated against actual circumstances; please verify important content with reliable sources.',
  }),
});

export function isAppStoreChannel(doc = globalThis.document) {
  const view = doc?.defaultView || globalThis;
  const hostChannel = view?.__mimiHost?.channel || doc?.documentElement?.dataset?.channel;
  return hostChannel === 'appstore';
}

const SECRET_RE = /(?:\bBearer\s+[A-Za-z0-9._~+/=-]{8,}|\b(?:sk|rk|pk)-[A-Za-z0-9_-]{10,}|\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,}|ntn_[A-Za-z0-9]{10,}|secret_[A-Za-z0-9]{10,})\b|-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b|https?:\/\/[^/\s:@]+:[^/\s@]+@)/gi;
const INTERNAL_JARGON_RE = /\b(AssistHub\s*Core|Hermes(?:Client)?|Harness|UnifiedPluginGateway|EgoLite|C0|T0|W\d{2}|V\d{2}[a-z]?|epoch|lease|fixture|candidate|traceback)\b/i;
const STACK_OR_PATH_RE = /(?:^\s*at\s+.+\(.+:\d+:\d+\)|\/(?:Users|home|var|tmp|private|opt|etc)\/[^\s,;]+|[A-Za-z]:\\[^\s,;]+|Traceback\s*\(most recent call last\)|HTTP\s+\d{3})/im;

const ERROR_CATALOG = Object.freeze({
  AUTH_REQUIRED: ['请先登录并完成身份确认后再试。', 'Please sign in and confirm your identity before retrying.'],
  AUTH_STALE: ['连接状态已过期，请刷新连接后重试。', 'Your connection expired. Please refresh and try again.'],
  AUTH_RETIRED: ['会话已变更，请重新打开工作区。', 'Your session changed. Please reopen the workspace.'],
  LOGIN_FAILED: ['密码不正确或登录未通过，请重试。', 'Sign-in failed. Please check your credentials and try again.'],
  VERSION_CONFLICT: ['设置已在其他位置更新，已为你刷新最新状态，请重试。', 'Settings changed elsewhere. Refreshed to the latest state; please try again.'],
  FEATURE_UNAVAILABLE: ['当前功能暂未连接或尚未就绪，请稍后再试。', 'This feature is not connected or ready yet. Please try again later.'],
  BACKEND_UNAVAILABLE: ['服务暂时不可用，请稍后重试。', 'The service is temporarily unavailable. Please try again later.'],
  RATE_LIMIT: ['请求过于频繁，请稍候再试。', 'Too many requests. Please wait a moment and try again.'],
  NETWORK_ERROR: ['网络连接中断，请检查网络后重试。', 'Network connection was interrupted. Please check your connection and retry.'],
  INVALID_HOST: ['当前访问地址不受信任，请通过官方入口打开。', 'This host address is not trusted. Please open Mimi from the official app or address.'],
  INVALID_ORIGIN: ['安全校验未通过，请刷新页面后重试。', 'Security check failed. Please reload and try again.'],
  INVALID_JSON: ['提交的数据格式有误，请检查后重试。', 'Submitted data could not be read. Please check and retry.'],
  BODY_TOO_LARGE: ['内容体积超出上限，请精简后再试。', 'The content exceeds the size limit. Please shorten it and try again.'],
  NOT_FOUND: ['未找到对应内容或操作入口。', 'The requested item could not be found.'],
  E_SYMLINK_ESCAPE: ['所选路径超出允许的目录范围，已安全拦截。', 'The selected path points outside the allowed folder and was blocked.'],
  BOOT_FAILED: ['工作区尚未就绪，请检查配置或重试连接。', 'The workspace is not ready yet. Please check your setup or retry.'],
  PRIVACY_GATEWAY_REFUSED: ['本地隐私网关已阻止发送（Fail-Closed）：敏感内容未离机。请检查隐私配置或本地检测引擎状态。', 'Blocked by local privacy gateway (fail-closed): unredacted content never left your device. Check Privacy Settings or detector readiness.'],
  PRIVACY_REFUSED: ['本地隐私保护拦截了本次发送（Fail-Closed），未向模型发出明文请求。', 'Blocked by local privacy protection (fail-closed); no unredacted request was sent to the model.'],
  PRIVACY_COVERAGE_INCOMPLETE: ['本地隐私检测覆盖未完成，已自动中止发送以确保零明文泄漏。', 'Local privacy scan did not finish covering all text; outbound send was aborted to prevent leaks.'],
});

const STATUS_FALLBACK = Object.freeze({
  400: ['请求内容有误，请检查输入后重试。', 'Please check your input and try again.'],
  401: ERROR_CATALOG.AUTH_REQUIRED,
  403: ['当前没有权限执行此操作。', 'You do not have permission to perform this action.'],
  404: ERROR_CATALOG.NOT_FOUND,
  409: ERROR_CATALOG.VERSION_CONFLICT,
  413: ERROR_CATALOG.BODY_TOO_LARGE,
  429: ERROR_CATALOG.RATE_LIMIT,
  500: ['服务遇到意外问题，请稍后重试。', 'Something went wrong on our side. Please try again later.'],
  502: ERROR_CATALOG.BACKEND_UNAVAILABLE,
  503: ERROR_CATALOG.BACKEND_UNAVAILABLE,
  504: ['服务响应超时，请稍后重试。', 'The request timed out. Please try again.'],
});

export function sanitizeUserText(raw, fallback = '') {
  if (raw == null) return fallback;
  let text = String(raw).replace(SECRET_RE, '[已隐藏]');
  if (STACK_OR_PATH_RE.test(text) || INTERNAL_JARGON_RE.test(text)) return fallback;
  text = text.replace(/\s+/g, ' ').trim();
  return text ? text.slice(0, 220) : fallback;
}

export function mapUserError(error, options = {}) {
  const isEn = (options.lang || language(options.doc)) === 'en';
  const pick = pair => (isEn ? pair[1] : pair[0]);
  const fallbackPair = [
    options.fallbackZh || '操作未能完成，请稍后重试。',
    options.fallbackEn || 'Could not complete this action. Please try again.',
  ];
  if (!error) return pick(fallbackPair);
  const code = typeof error === 'object' ? String(error.code || error.error?.code || '').trim().toUpperCase() : '';
  if (code && ERROR_CATALOG[code]) return pick(ERROR_CATALOG[code]);
  const status = typeof error === 'object' ? Number(error.status || error.error?.status || 0) : 0;
  if (status && STATUS_FALLBACK[status]) return pick(STATUS_FALLBACK[status]);
  const rawMessage = typeof error === 'string'
    ? error
    : (error?.userMessage || error?.details?.user_message || error?.message || error?.error?.message || '');
  if (/network|fetch|failed to fetch|econnrefused|timeout|aborted/i.test(String(rawMessage))) {
    return pick(ERROR_CATALOG.NETWORK_ERROR);
  }
  if (/version conflict|conflict/i.test(String(rawMessage))) {
    return pick(ERROR_CATALOG.VERSION_CONFLICT);
  }
  const clean = sanitizeUserText(rawMessage, '');
  if (clean && !/^error:?$/i.test(clean)) return clean;
  return pick(fallbackPair);
}

// Read the shell's preference; this module never stores a second preference.
export function language(doc = globalThis.document) {
  const langAttr = doc?.documentElement?.lang;
  if (langAttr) return langAttr.toLowerCase().startsWith('en') ? 'en' : 'zh';
  try { return globalThis.localStorage?.getItem('mimi.language') === 'en' ? 'en' : 'zh'; }
  catch { return 'zh'; }
}
export function translator(copy, doc) {
  return (key, ...args) => {
    const value = copy[key]?.[language(doc) === 'en' ? 1 : 0] ?? key;
    return typeof value === 'function' ? value(...args) : value;
  };
}
// Same template structure on locale changes: update text/attributes in place.
// Never replace controls, their values, selection, focus or IME composition.
export function updateCopy(target, html) {
  const template = target.ownerDocument.createElement('template');
  template.innerHTML = html;
  function patch(old, next) {
    if (old.nodeType === 3) { if (old.data !== next.data) old.data = next.data; return; }
    if (old.nodeType !== 1) return;
    if (old.tagName === 'OPTION' && next.hasAttribute('data-i18n-copy') && !old.hasAttribute('value') && old.textContent !== next.textContent) old.setAttribute('value', old.value);
    for (const attr of next.attributes) {
      if (['value','checked','selected'].includes(attr.name)) continue;
      if (old.getAttribute(attr.name) !== attr.value) old.setAttribute(attr.name, attr.value);
    }
    if (['INPUT','TEXTAREA'].includes(old.tagName)) return;
    // Options may contain user data. Only templates explicitly marking UI copy
    // opt in; the option nodes and their live selection are never replaced.
    if (old.tagName === 'OPTION' && !next.hasAttribute('data-i18n-copy')) return;
    [...old.childNodes].forEach((child, i) => patch(child, next.childNodes[i]));
  }
  function same(a,b) {
    return a.nodeType === b.nodeType && a.nodeName === b.nodeName && a.childNodes.length === b.childNodes.length && [...a.childNodes].every((n,i)=>same(n,b.childNodes[i]));
  }
  if (target.childNodes.length === template.content.childNodes.length && [...target.childNodes].every((n,i)=>same(n,template.content.childNodes[i]))) {
    [...target.childNodes].forEach((n,i)=>patch(n,template.content.childNodes[i]));
    return true;
  } else if (!target.contains(target.ownerDocument.activeElement)) { target.innerHTML = html; return true; }
  return false;
}
