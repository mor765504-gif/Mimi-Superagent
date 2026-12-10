// Shared pure semantic plain-text projector (V17M-W06 / SEAM-V17M S4).
// ZERO DOM / window / browser globals: safe for browser ES modules, Node, Bun, server & CLI.

import { safeHref, safeMediaUrl, parseInlineRefs } from './markdown.js';

export const PLAIN_PROJECTION_VERSION = 'v17m-plain/1';

const GU_FN = Object.freeze({
  ceil: Math.ceil,
  floor: Math.floor,
  round: (x, d = 0) => Math.round(x * 10 ** d) / 10 ** d,
  min: Math.min,
  max: Math.max,
  abs: Math.abs,
});

const FORBIDDEN_KEYS = new Set(['__proto__', 'prototype', 'constructor']);
const own = (o, k) => o != null && typeof o === 'object' && !FORBIDDEN_KEYS.has(k) && Object.prototype.hasOwnProperty.call(o, k);

// Keys that refer to safe opaque references or usage counters, NOT raw secrets.
const SAFE_REF_OR_COUNT_KEY_RE = /^(?:credential_ref(?:_id)?|[a-z0-9_]*_ref(?:_id)?|prompt_tokens|completion_tokens|total_tokens|max_tokens|token_count|tokens_used|input_tokens|output_tokens|cached_tokens)$/i;

// Keys whose values are treated as raw secrets/credentials and always redacted.
const SECRET_KEY_RE = /^(?:api[_-]?key|apikey|secret|secret[_-]?key|password|passwd|pwd|private[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|auth[_-]?token|token|bearer|authorization|cookie|set[_-]?cookie|session[_-]?cookie|session[_-]?token|client[_-]?secret|signing[_-]?key|webhook[_-]?secret|x[_-]?api[_-]?key|credentials?)$/i;
const SECRET_KEY_SUFFIX_RE = /(?:[_-])(?:api[_-]?key|secret|password|passwd|private[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|auth[_-]?token|session[_-]?cookie|session[_-]?token|client[_-]?secret|signing[_-]?key|webhook[_-]?secret)$/i;

const SENSITIVE_QUERY_KEYS = new Set([
  'token', 'access_token', 'refresh_token', 'id_token', 'auth_token',
  'api_key', 'apikey', 'key', 'secret', 'password', 'passwd', 'pwd',
  'auth', 'authorization', 'cookie', 'session', 'session_id', 'sig', 'signature',
]);

const PEM_KEY_RE = /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g;
const BEARER_RE = /\b(Bearer)\s+[A-Za-z0-9._~+\/-]{12,}=*/gi;
const COOKIE_SESSION_RE = /\b(ui26_session|sessionid|connect\.sid)=[^\s;,'"]+/gi;
const PROVIDER_KEY_RE = /\b(?:sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}|gh[pous]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b/g;
const JWT_RE = /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g;
const URL_USERINFO_RE = /(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi;

export function isSecretKey(key) {
  if (typeof key !== 'string' || !key) return false;
  const trimmed = key.trim();
  if (SAFE_REF_OR_COUNT_KEY_RE.test(trimmed)) return false;
  return SECRET_KEY_RE.test(trimmed) || SECRET_KEY_SUFFIX_RE.test(trimmed);
}

export function redactSecrets(input) {
  if (input == null) return '';
  let text = String(input);
  if (!text) return '';
  text = text.replace(PEM_KEY_RE, '[REDACTED_PRIVATE_KEY]');
  text = text.replace(URL_USERINFO_RE, '$1');
  text = text.replace(BEARER_RE, '$1 [REDACTED]');
  text = text.replace(COOKIE_SESSION_RE, '$1=[REDACTED]');
  text = text.replace(JWT_RE, '[REDACTED_JWT]');
  text = text.replace(PROVIDER_KEY_RE, '[REDACTED]');
  return text;
}

export function sanitizeUrl(raw) {
  const safe = safeHref(raw);
  if (!safe) return '';
  try {
    const parsed = new URL(safe);
    parsed.username = '';
    parsed.password = '';
    for (const key of [...parsed.searchParams.keys()]) {
      if (SENSITIVE_QUERY_KEYS.has(key.toLowerCase())) {
        parsed.searchParams.set(key, 'REDACTED');
      }
    }
    return parsed.toString();
  } catch {
    return '';
  }
}

export function sanitizeMediaTarget(raw) {
  const safe = safeMediaUrl(raw);
  if (!safe) return '';
  if (safe.startsWith('/api/')) return safe;
  return sanitizeUrl(safe);
}

function redactObjectDeep(value, depth = 0) {
  if (depth > 6) return '[…]';
  if (value === null || value === undefined) return value;
  if (typeof value === 'string') return redactSecrets(value);
  if (typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map(item => redactObjectDeep(item, depth + 1));
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    if (FORBIDDEN_KEYS.has(k)) continue;
    if (isSecretKey(k)) {
      out[k] = '[REDACTED]';
    } else {
      out[k] = redactObjectDeep(v, depth + 1);
    }
  }
  return out;
}

function formatNumberOrScalar(v) {
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) return '…';
    return (+v.toFixed(2)).toLocaleString('zh-CN');
  }
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (v == null) return '';
  return redactSecrets(String(v));
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1048576).toFixed(1)} MB`;
}

// Restricted pure expression evaluator matching renderer.js (zero eval/Function).
function evalExpr(src, scope) {
  const T = String(src ?? '').match(/\d+(?:\.\d+)?|[A-Za-z_][\w.]*|>=|<=|==|!=|&&|\|\||"[^"]*"|'[^']*'|[-+*/%()<>,!?:]/g) || [];
  if (T.join('').replace(/\s+/g, '') !== String(src ?? '').replace(/\s+/g, '') || !T.length) throw new Error('bad_expr');
  let p = 0;
  const pk = () => T[p];
  const nx = () => T[p++];
  const prim = () => {
    const t = nx();
    if (t == null) throw new Error('eof');
    if (t === '(') {
      const v = tern();
      if (nx() !== ')') throw new Error('paren');
      return v;
    }
    if (/^\d/.test(t)) return +t;
    if (t[0] === '"' || t[0] === "'") return t.slice(1, -1);
    if (t === 'true' || t === 'false') return t === 'true';
    if (/^[A-Za-z_]/.test(t)) {
      if (pk() === '(') {
        nx();
        if (!own(GU_FN, t)) throw new Error('fn');
        const args = [];
        if (pk() !== ')') {
          args.push(tern());
          while (pk() === ',') {
            nx();
            args.push(tern());
          }
        }
        if (nx() !== ')') throw new Error('fn_close');
        return GU_FN[t](...args);
      }
      const v = t.split('.').reduce((o, k) => (own(o, k) ? o[k] : undefined), scope);
      if (v === undefined || (typeof v === 'object' && v !== null)) throw new Error('undef');
      return v;
    }
    throw new Error('token');
  };
  const un = () => {
    if (pk() === '-') { nx(); return -un(); }
    if (pk() === '!') { nx(); return !un(); }
    return prim();
  };
  const mul = () => {
    let v = un();
    while (['*', '/', '%'].includes(pk())) {
      const o = nx(), r = un();
      v = o === '*' ? v * r : o === '/' ? v / r : v % r;
    }
    return v;
  };
  const add = () => {
    let v = mul();
    while (pk() === '+' || pk() === '-') {
      const o = nx(), r = mul();
      v = o === '+' ? v + r : v - r;
    }
    return v;
  };
  const cmp = () => {
    let v = add();
    while (['>', '<', '>=', '<=', '==', '!='].includes(pk())) {
      const o = nx(), r = add();
      v = o === '>' ? v > r : o === '<' ? v < r : o === '>=' ? v >= r : o === '<=' ? v <= r : o === '==' ? v == r : v != r;
    }
    return v;
  };
  const and = () => {
    let v = cmp();
    while (pk() === '&&') { nx(); const r = cmp(); v = v && r; }
    return v;
  };
  const or = () => {
    let v = and();
    while (pk() === '||') { nx(); const r = and(); v = v || r; }
    return v;
  };
  const tern = () => {
    const c = or();
    if (pk() === '?') {
      nx();
      const a = tern();
      if (nx() !== ':') throw new Error('tern');
      const b = tern();
      return c ? a : b;
    }
    return c;
  };
  const v = tern();
  if (p < T.length) throw new Error('trailing');
  if (typeof v === 'number' && !Number.isFinite(v)) throw new Error('nonfinite');
  return v;
}

function parseAttrs(s) {
  const a = Object.create(null);
  const re = /([A-Za-z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}))?/g;
  let m;
  while ((m = re.exec(s))) {
    const key = m[1];
    if (FORBIDDEN_KEYS.has(key)) continue;
    a[key] = m[2] != null ? m[2] : m[3] != null ? m[3] : m[4] != null ? { x: m[4] } : true;
  }
  return a;
}

// Pure markup parser matching renderer.js lexer (supports all native, V16 & V17M tags).
export function parseMarkup(src) {
  const input = String(src ?? '');
  const root = { t: '#root', a: Object.create(null), k: [] };
  const st = [root];
  const errors = [];
  let i = 0;
  let rawNode = null;
  const top = () => st[st.length - 1];
  const pushText = value => {
    if (!value) return;
    const last = top().k[top().k.length - 1];
    if (last?.t === '#text') last.v += value;
    else top().k.push({ t: '#text', v: value });
  };

  while (i < input.length) {
    if (rawNode) {
      const end = input.indexOf('</App>', i);
      if (end < 0) {
        rawNode.raw += input.slice(i);
        i = input.length;
        break;
      }
      rawNode.raw += input.slice(i, end);
      i = end + 6;
      delete rawNode.open;
      rawNode = null;
      continue;
    }
    const lt = input.indexOf('<', i);
    if (lt < 0) {
      pushText(input.slice(i));
      break;
    }
    pushText(input.slice(i, lt));
    i = lt;
    if (!/[A-Za-z\/]/.test(input[lt + 1] || '')) {
      pushText('<');
      i++;
      continue;
    }
    let quote = null;
    let depth = 0;
    let gt = -1;
    for (let j = lt + 1; j < input.length; j++) {
      const c = input[j];
      if (quote) {
        if (c === quote) quote = null;
        continue;
      }
      if (c === '"' || c === "'") {
        quote = c;
        continue;
      }
      if (c === '{') { depth++; continue; }
      if (c === '}') { depth--; continue; }
      if (c === '>' && depth <= 0) { gt = j; break; }
    }
    if (gt < 0) {
      errors.push('标签尚未写完');
      break;
    }
    const raw = input.slice(lt + 1, gt).trim();
    i = gt + 1;
    if (raw[0] === '/') {
      const nm = raw.slice(1).trim();
      const at = st.map(x => x.t).lastIndexOf(nm);
      if (at > 0) st.length = at;
      else errors.push(`多余的结束标签 </${nm}>`);
      continue;
    }
    const self = raw.endsWith('/');
    const body = self ? raw.slice(0, -1) : raw;
    const nameMatch = body.match(/^[A-Za-z]\w*/);
    if (!nameMatch) continue;
    const nm = nameMatch[0];
    const attrStr = body.slice(nm.length);
    const node = { t: nm, a: parseAttrs(attrStr), k: [] };
    top().k.push(node);
    if (nm === 'App' && !self) {
      node.raw = '';
      node.open = true;
      rawNode = node;
      continue;
    }
    if (!self) st.push(node);
  }
  for (let idx = 1; idx < st.length; idx++) {
    st[idx].open = true;
  }
  if (st.length > 1) errors.push('元素尚未闭合');
  return { root, D: errors };
}

// UTF-16 fence extractor matching blocks.js createIncrementalParser.
export function extractMessageSegments(content) {
  const src = String(content ?? '');
  const marker = line => line.match(/^ {0,3}(`{3,}|~{3,})([^\n]*)$/);
  let cursor = 0;
  let fence = null;
  let ordinal = 0;
  let last = 0;
  const blocks = [];
  const segments = [];

  const handleLine = (value, start, end) => {
    const mark = marker(value);
    if (!fence) {
      if (mark) {
        const next = { char: mark[1][0], size: mark[1].length, ui: mark[2].trim() === 'mimi-ui', offset: start, start: end };
        fence = next;
        if (next.ui && start > last) segments.push({ kind: 'text', start: last, end: start });
      }
    } else if (mark && mark[1][0] === fence.char && mark[1].length >= fence.size && !mark[2].trim()) {
      if (fence.ui) {
        const block_id = `ui_${ordinal++}`;
        blocks.push({ block_id, raw_markup: src.slice(fence.start, start), closed: true, start: fence.offset, end });
        segments.push({ kind: 'ui', start: fence.offset, end, block_id });
        last = end;
      }
      fence = null;
    }
  };

  let newline;
  while ((newline = src.indexOf('\n', cursor)) >= 0) {
    handleLine(src.slice(cursor, newline), cursor, newline + 1);
    cursor = newline + 1;
  }
  if (cursor < src.length) {
    handleLine(src.slice(cursor), cursor, src.length);
  }
  if (fence?.ui) {
    const block_id = `ui_${ordinal}`;
    blocks.push({ block_id, raw_markup: src.slice(fence.start), closed: false, start: fence.offset, end: src.length });
    segments.push({ kind: 'ui', start: fence.offset, end: src.length, block_id });
    last = src.length;
  }
  if (last < src.length && !fence?.ui) {
    segments.push({ kind: 'text', start: last, end: src.length });
  }
  return { blocks, segments };
}

function buildRefMap(sources) {
  const map = new Map();
  const addEntry = (id, item) => {
    if (!id || typeof id !== 'string' || !item || typeof item !== 'object') return;
    const key = id.trim();
    if (!key) return;
    if (!map.has(key)) map.set(key, item);
  };
  const ingest = collection => {
    if (!collection) return;
    if (collection instanceof Map) {
      for (const [k, v] of collection.entries()) addEntry(String(k), v);
      return;
    }
    if (Array.isArray(collection)) {
      for (const item of collection) {
        if (!item || typeof item !== 'object') continue;
        const ids = [item.ref, item.ref_id, item.id, item.artifact_id, item.material_id, item.source_ref];
        for (const id of ids) {
          if (typeof id === 'string' && id.trim()) addEntry(id, item);
        }
      }
      return;
    }
    if (typeof collection === 'object') {
      for (const [k, v] of Object.entries(collection)) {
        if (v && typeof v === 'object') addEntry(k, v);
      }
    }
  };
  for (const s of sources) ingest(s);
  return map;
}

export function createRefResolver(options = {}, ...sources) {
  const fn = typeof options?.resolveRef === 'function' ? options.resolveRef : null;
  const map = buildRefMap([
    options?.refs,
    options?.evidence_bindings,
    options?.artifact_bindings,
    options?.sources,
    options?.artifacts,
    ...sources,
  ]);
  const identity = options?.identity || {};
  const scope = {
    session_id: options?.session_id || identity.session_id || '',
    message_id: options?.message_id || identity.message_id || '',
    presentation_key: options?.presentation_key || identity.presentation_key || '',
    run_id: options?.run_id || identity.run_id || '',
  };

  const candidatesOf = ref => {
    const out = [ref];
    if (!ref.includes(':')) {
      out.push(`src:${ref}`, `evd:${ref}`, `img:${ref}`, `art:${ref}`);
    } else {
      const stripped = ref.replace(/^(?:src|evd|img|art|ref):/, '');
      if (stripped && stripped !== ref) out.push(stripped);
    }
    return out;
  };

  return ref => {
    if (!ref || typeof ref !== 'string') return null;
    const trimmed = ref.trim();
    if (!trimmed) return null;
    for (const cand of candidatesOf(trimmed)) {
      if (fn) {
        try {
          const hit = fn(cand, scope);
          if (hit && typeof hit === 'object') return hit;
        } catch {
          // Resolver error degrades honestly to unverified.
        }
      }
      if (map.has(cand)) return map.get(cand);
    }
    return null;
  };
}

export function resolvePlainRef(ref, options = {}) {
  const resolver = typeof options === 'function' ? options : createRefResolver(options);
  return resolver(ref);
}

function classifyRefStatus(resolved) {
  if (!resolved || typeof resolved !== 'object') return 'unverified';
  const rawStatus = String(resolved.status || '').trim().toLowerCase();
  if (resolved.unverified === true || rawStatus === 'unverified') return 'unverified';
  if (resolved.missing === true || rawStatus === 'missing') return 'unavailable';
  if (rawStatus === 'remote_unavailable' || rawStatus === 'unavailable' || rawStatus === 'expired' || rawStatus === 'not_found') return 'unavailable';
  if (resolved.error || rawStatus === 'failed' || rawStatus === 'error' || rawStatus === 'denied' || rawStatus === 'rejected') return 'failed';
  return 'verified';
}

function buildScope(state, baseScope) {
  const out = {};
  if (baseScope && typeof baseScope === 'object') {
    for (const [k, v] of Object.entries(baseScope)) {
      if (k !== '__cl' && !FORBIDDEN_KEYS.has(k)) out[k] = v;
    }
  }
  if (state && typeof state === 'object') {
    for (const [k, v] of Object.entries(state)) {
      if (k !== '__cl' && !FORBIDDEN_KEYS.has(k)) out[k] = v;
    }
    if (state.__cl && typeof state.__cl === 'object') {
      for (const [k, arr] of Object.entries(state.__cl)) {
        if (!Array.isArray(arr) || FORBIDDEN_KEYS.has(k)) continue;
        const done = arr.filter(Boolean).length;
        out[k] = { done, total: arr.length, left: arr.length - done };
      }
    }
  }
  return out;
}

function cloneState(raw) {
  const state = { __cl: {} };
  if (raw && typeof raw === 'object') {
    for (const [k, v] of Object.entries(raw)) {
      if (FORBIDDEN_KEYS.has(k)) continue;
      if (k === '__cl' && v && typeof v === 'object') {
        for (const [ck, arr] of Object.entries(v)) {
          if (!FORBIDDEN_KEYS.has(ck) && Array.isArray(arr)) {
            state.__cl[ck] = [...arr];
          }
        }
      } else {
        state[k] = v;
      }
    }
  }
  return state;
}

function initStateDefaults(node, state) {
  if (!node || typeof node !== 'object') return;
  const a = node.a || {};
  if (node.t === 'Slider' && typeof a.name === 'string' && a.name && !own(state, a.name)) {
    const val = a.value != null && typeof a.value !== 'object' ? Number(a.value) : NaN;
    const min = a.min != null && typeof a.min !== 'object' ? Number(a.min) : NaN;
    state[a.name] = Number.isFinite(val) ? val : (Number.isFinite(min) ? min : 0);
  } else if (node.t === 'Choice' && typeof a.name === 'string' && a.name && !own(state, a.name)) {
    const opts = typeof a.options === 'string' ? a.options.split('|').map(x => x.trim()).filter(Boolean) : [];
    const def = typeof a.value === 'string' ? a.value : '';
    state[a.name] = def && opts.includes(def) ? def : (opts[0] || '');
  } else if (node.t === 'Checklist' && typeof a.name === 'string' && a.name) {
    const items = (node.k || []).filter(x => x.t === 'Item');
    const arr = state.__cl[a.name] || (state.__cl[a.name] = []);
    items.forEach((it, idx) => {
      if (arr[idx] === undefined) {
        arr[idx] = it.a?.done === true || it.a?.done === 'true';
      }
    });
  } else if (node.t === 'TextInput' && typeof a.name === 'string' && a.name && !own(state, a.name)) {
    const raw = a.value ?? a.default;
    state[a.name] = raw != null && typeof raw !== 'object' ? String(raw) : '';
  } else if (node.t === 'NumberInput' && typeof a.name === 'string' && a.name && !own(state, a.name)) {
    const raw = a.value ?? a.default ?? a.min;
    const n = raw != null && typeof raw !== 'object' && raw !== '' ? Number(raw) : NaN;
    state[a.name] = Number.isFinite(n) ? n : '';
  } else if (node.t === 'Tabs' && typeof a.name === 'string' && a.name && !own(state, a.name)) {
    const tabs = (node.k || []).filter(x => x.t === 'Tab' || x.t === 'TabPanel');
    const first = tabs[0];
    const firstVal = first?.a?.id ?? first?.a?.value ?? first?.a?.name ?? first?.a?.label ?? first?.a?.title ?? '';
    const raw = a.active ?? a.value ?? a.default;
    state[a.name] = raw != null && typeof raw !== 'object' ? String(raw) : String(firstVal);
  }
  for (const child of node.k || []) initStateDefaults(child, state);
}

function normalizeContext(scopeOrCtx, options = {}) {
  const isRendererCtx = scopeOrCtx && typeof scopeOrCtx === 'object' && scopeOrCtx.S && scopeOrCtx.scope;
  const rawState = isRendererCtx
    ? scopeOrCtx.S
    : (options.state || options.S || (scopeOrCtx && typeof scopeOrCtx === 'object' && own(scopeOrCtx, '__cl') ? scopeOrCtx : null));
  const state = cloneState(rawState || (scopeOrCtx && typeof scopeOrCtx === 'object' && !isRendererCtx ? scopeOrCtx : {}));
  const scope = buildScope(state, isRendererCtx ? scopeOrCtx.scope : (options.scope || (scopeOrCtx && typeof scopeOrCtx === 'object' ? scopeOrCtx : {})));
  const resolveRef = createRefResolver({
    ...options,
    resolveRef: options.resolveRef || (isRendererCtx ? scopeOrCtx.resolveRef : null),
    identity: options.identity || (isRendererCtx ? scopeOrCtx.identity : undefined),
  });
  return {
    state,
    scope,
    resolveRef,
    includeActionsInNode: options.includeActionsInNode ?? true,
    actionStyle: options.actionStyle || 'semantic',
  };
}

function evalVal(v, ctx) {
  if (v == null) return '';
  if (typeof v === 'object' && 'x' in v) {
    try { return evalExpr(v.x, ctx.scope); } catch { return '…'; }
  }
  if (typeof v === 'string') return interpolate(v, ctx);
  return v;
}

function interpolate(str, ctx) {
  return String(str ?? '').replace(/\{([^{}]*)\}/g, (_, expr) => {
    try { return formatNumberOrScalar(evalExpr(expr, ctx.scope)); } catch { return '…'; }
  });
}

function evalStr(v, ctx) {
  if (v == null) return '';
  return formatNumberOrScalar(evalVal(v, ctx));
}

function evalNum(v, ctx, fallback = undefined) {
  if (v == null) return fallback;
  const n = Number(evalVal(v, ctx));
  return Number.isFinite(n) ? n : fallback;
}

function evalBool(expr, ctx) {
  try {
    const val = evalExpr(typeof expr === 'object' && expr ? expr.x : expr, ctx.scope);
    return val !== '…' && !!val;
  } catch {
    return false;
  }
}

function nodeText(node) {
  return (node.k || []).filter(x => x.t === '#text').map(x => x.v).join('').trim();
}

// Project inline [cite:...], [img:...], [ref:...] tokens into readable plain text.
export function projectInlineRefs(text, options = {}) {
  const src = String(text ?? '');
  if (!src) return '';
  const tokens = parseInlineRefs(src);
  if (!tokens.length) return redactSecrets(src);
  const resolveRef = typeof options === 'function' ? options : createRefResolver(options);
  let out = '';
  let cursor = 0;
  for (const token of tokens) {
    out += redactSecrets(src.slice(cursor, token.start));
    const resolved = resolveRef(token.ref) || (token.canonicalRef ? resolveRef(token.canonicalRef) : null);
    const status = classifyRefStatus(resolved);
    if (token.kind === 'img') {
      const label = redactSecrets(token.label || resolved?.title || resolved?.caption || resolved?.alt || '');
      const url = status === 'verified' ? sanitizeUrl(resolved?.source_url || resolved?.url || '') : '';
      if (status !== 'verified') {
        out += `[图片 · ${status}] ${label || token.ref} (${token.ref})`;
      } else {
        out += `[图片] ${label || token.ref} (${token.ref})${url ? ` - ${url}` : ''}`;
      }
    } else if (token.ref.startsWith('art:') || resolved?.artifact_id || resolved?.material_id || resolved?.sha256 || resolved?.checksum) {
      const name = redactSecrets(token.label || resolved?.name || resolved?.title || token.ref);
      const id = resolved?.artifact_id || resolved?.material_id || resolved?.ref || token.ref;
      const version = resolved?.version || (resolved?.material_ref?.revision != null ? `r${resolved.material_ref.revision}` : '');
      const checksum = resolved?.sha256 || resolved?.checksum || resolved?.material_ref?.sha256 || '';
      const parts = [`id: ${id}`];
      if (version) parts.push(`version: ${version}`);
      if (checksum) parts.push(`checksum: ${checksum}`);
      parts.push(`status: ${status === 'verified' ? (resolved?.status || 'ready') : status}`);
      out += `[Artifact] ${name} (${parts.join(', ')})`;
    } else {
      // Citation / source ref
      const label = redactSecrets(token.label || resolved?.title || resolved?.source_title || token.ref);
      const url = status === 'verified' ? sanitizeUrl(resolved?.source_url || resolved?.url || '') : '';
      if (status !== 'verified') {
        out += `[${label} (${token.ref}, ${status})]`;
      } else if (url) {
        out += `[${label} (${url})]`;
      } else {
        out += `[${label} (${token.ref})]`;
      }
    }
    cursor = token.end;
  }
  out += redactSecrets(src.slice(cursor));
  return out;
}

// Render structured data objects/arrays cleanly as human-readable lines without dumping raw JSON or secrets.
export function formatPlainValue(value, { indent = '', depth = 0, maxDepth = 4 } = {}) {
  const lines = [];
  if (value === null || value === undefined) return lines;
  if (typeof value !== 'object') {
    const s = formatNumberOrScalar(value).trim();
    if (s) lines.push(`${indent}${s}`);
    return lines;
  }
  if (depth >= maxDepth) {
    lines.push(`${indent}[…]`);
    return lines;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      if (item == null) continue;
      if (typeof item !== 'object') {
        lines.push(`${indent}- ${formatNumberOrScalar(item)}`);
      } else {
        const title = item.title || item.name || item.label || item.key || '';
        const val = item.value ?? item.detail ?? item.summary ?? '';
        const status = item.status ? ` [${redactSecrets(String(item.status))}]` : '';
        const url = sanitizeUrl(item.url || item.source_url || '');
        const extraKeys = Object.keys(item).filter(k => !['title', 'name', 'label', 'key', 'value', 'detail', 'summary', 'status', 'url', 'source_url'].includes(k) && !FORBIDDEN_KEYS.has(k));
        if (title && extraKeys.length === 0) {
          const valStr = typeof val === 'object' && val !== null ? '' : (val !== '' ? `：${formatNumberOrScalar(val)}` : '');
          lines.push(`${indent}- ${redactSecrets(String(title))}${valStr}${status}${url ? ` - ${url}` : ''}`);
        } else {
          const pairs = [];
          for (const [k, v] of Object.entries(item)) {
            if (FORBIDDEN_KEYS.has(k) || v == null || v === '') continue;
            if (isSecretKey(k)) {
              pairs.push(`${k}: [REDACTED]`);
            } else if (typeof v !== 'object') {
              const formatted = (k === 'url' || k === 'source_url') ? (sanitizeUrl(v) || redactSecrets(String(v))) : formatNumberOrScalar(v);
              pairs.push(`${k}: ${formatted}`);
            }
          }
          if (pairs.length) lines.push(`${indent}- ${pairs.join(' | ')}`);
          for (const [k, v] of Object.entries(item)) {
            if (FORBIDDEN_KEYS.has(k) || !v || typeof v !== 'object') continue;
            if (isSecretKey(k)) {
              lines.push(`${indent}  - ${k}: [REDACTED]`);
            } else {
              lines.push(`${indent}  - ${k}:`);
              lines.push(...formatPlainValue(v, { indent: indent + '    ', depth: depth + 1, maxDepth }));
            }
          }
        }
      }
    }
    return lines;
  }
  for (const [k, v] of Object.entries(value)) {
    if (FORBIDDEN_KEYS.has(k) || v === undefined || v === null || v === '') continue;
    if (isSecretKey(k)) {
      lines.push(`${indent}- ${k}: [REDACTED]`);
      continue;
    }
    if (typeof v !== 'object') {
      const formatted = (k === 'url' || k === 'source_url') ? (sanitizeUrl(v) || redactSecrets(String(v))) : formatNumberOrScalar(v);
      lines.push(`${indent}- ${k}: ${formatted}`);
    } else if (Array.isArray(v) && v.every(x => x == null || typeof x !== 'object')) {
      const joined = v.filter(x => x != null && x !== '').map(formatNumberOrScalar).join(', ');
      if (joined) lines.push(`${indent}- ${k}: ${joined}`);
    } else {
      lines.push(`${indent}- ${k}:`);
      lines.push(...formatPlainValue(v, { indent: indent + '  ', depth: depth + 1, maxDepth }));
    }
  }
  return lines;
}

function tryParseJson(raw) {
  if (typeof raw !== 'string') return { ok: false, value: raw };
  const trimmed = raw.trim();
  if (!trimmed || (trimmed[0] !== '{' && trimmed[0] !== '[')) return { ok: false, value: raw };
  try {
    return { ok: true, value: JSON.parse(trimmed) };
  } catch {
    return { ok: false, value: raw };
  }
}

function projectImageLike(n, ctx, bullet = false) {
  const a = n.a || {};
  const ref = evalStr(a.ref, ctx);
  const resolved = ctx.resolveRef(ref);
  const status = classifyRefStatus(resolved);
  const title = evalStr(a.title, ctx) || redactSecrets(resolved?.title || '');
  const caption = evalStr(a.caption, ctx) || redactSecrets(resolved?.caption || '');
  const alt = evalStr(a.alt, ctx) || redactSecrets(resolved?.alt || '');
  const label = title || caption || alt || (status === 'unverified' ? '未核实图片' : ref || '图片');
  const rawUrl = evalStr(a.source_url, ctx) || resolved?.source_url || resolved?.url || '';
  const sourceUrl = status === 'verified' ? sanitizeUrl(rawUrl) : '';
  const hasMediaSrc = status === 'verified' && Boolean(sanitizeMediaTarget(resolved?.image_url || resolved?.src || resolved?.thumbnail_url || resolved?.thumb || ''));
  const effectiveStatus = status === 'verified' && !hasMediaSrc && resolved && !resolved.image_url && !resolved.src && !resolved.thumbnail_url && !resolved.thumb && resolved.status === 'remote_unavailable'
    ? 'unavailable'
    : status;
  const prefix = bullet ? '- ' : (effectiveStatus === 'verified' ? '[图片] ' : `[图片 · ${effectiveStatus}] `);
  const bulletStatus = bullet && effectiveStatus !== 'verified' ? ` [${effectiveStatus}]` : '';
  const capPart = bullet && caption && caption !== label ? `：${caption}` : '';
  const refPart = ref ? ` (${ref})` : '';
  const urlPart = sourceUrl ? ` - ${sourceUrl}` : '';
  return `${prefix}${label}${capPart}${refPart}${bulletStatus}${urlPart}`;
}

function projectChartData(rawData, unit) {
  const lines = [];
  if (!rawData) return lines;
  const parsed = typeof rawData === 'string' ? tryParseJson(rawData) : { ok: true, value: rawData };
  if (parsed.ok && parsed.value && typeof parsed.value === 'object') {
    const val = parsed.value;
    if (Array.isArray(val)) {
      for (const item of val) {
        if (!item || typeof item !== 'object') continue;
        const label = item.label ?? item.name ?? item.x ?? item.category ?? '';
        const num = item.value ?? item.y ?? item.count ?? '';
        if (label !== '' || num !== '') {
          lines.push(`- ${redactSecrets(String(label))}：${formatNumberOrScalar(num)}${unit}`);
        }
      }
      return lines;
    }
    if (Array.isArray(val.series)) {
      for (const s of val.series) {
        if (!s || typeof s !== 'object') continue;
        if (s.name) lines.push(`* ${redactSecrets(String(s.name))}`);
        const pts = Array.isArray(s.data) ? s.data : (Array.isArray(s.points) ? s.points : []);
        for (const pt of pts) {
          if (pt && typeof pt === 'object') {
            const label = pt.label ?? pt.x ?? pt.name ?? '';
            const num = pt.value ?? pt.y ?? '';
            lines.push(`- ${redactSecrets(String(label))}：${formatNumberOrScalar(num)}${unit}`);
          } else if (pt != null) {
            lines.push(`- ${formatNumberOrScalar(pt)}${unit}`);
          }
        }
      }
      return lines;
    }
    if (Array.isArray(val.points)) {
      return projectChartData(val.points, unit);
    }
    for (const [k, v] of Object.entries(val)) {
      if (FORBIDDEN_KEYS.has(k) || isSecretKey(k)) continue;
      if (typeof v !== 'object') {
        lines.push(`- ${redactSecrets(k)}：${formatNumberOrScalar(v)}${unit}`);
      }
    }
    return lines;
  }
  // Support compact shorthand: "Mon:12|Tue:18"
  if (typeof rawData === 'string' && rawData.includes(':')) {
    for (const part of rawData.split('|').map(x => x.trim()).filter(Boolean)) {
      const idx = part.indexOf(':');
      if (idx > 0) {
        const k = redactSecrets(part.slice(0, idx).trim());
        const v = redactSecrets(part.slice(idx + 1).trim());
        lines.push(`- ${k}：${v}${unit}`);
      }
    }
  }
  return lines;
}

export function projectNodePlainLines(node, scope = {}, out = [], options = {}) {
  if (!node || typeof node !== 'object') return out;
  const ctx = options.__normalizedCtx || normalizeContext(scope, options);
  const childOpts = options.__normalizedCtx ? options : { ...options, __normalizedCtx: ctx };
  const a = node.a || {};
  const V = v => evalStr(v, ctx);
  const kids = () => {
    for (const child of node.k || []) {
      projectNodePlainLines(child, ctx.scope, out, childOpts);
    }
  };

  switch (node.t) {
    case '#root':
    case 'Row':
      kids();
      break;
    case '#text': {
      const s = String(node.v || '').trim();
      if (s) out.push(projectInlineRefs(interpolate(s, ctx), ctx.resolveRef));
      break;
    }
    case 'Card': {
      const title = a.title ? V(a.title) : '';
      const sub = a.sub ? V(a.sub) : '';
      if (title || sub) {
        const tone = a.tone === 'warn' ? ' [warn]' : '';
        out.push(`${title ? `**${title}**` : ''}${sub ? (title ? ' · ' : '') + sub : ''}${tone}`);
      }
      kids();
      out.push('');
      break;
    }
    case 'Grid': {
      const title = a.title ? V(a.title) : '';
      if (title) out.push(`**${title}**`);
      kids();
      break;
    }
    case 'Stat': {
      const label = V(a.label);
      const value = V(a.value);
      const sub = a.sub ? `（${V(a.sub)}）` : '';
      out.push(`${label}：${value}${sub}`);
      break;
    }
    case 'Text':
    case 'Tr': {
      const txt = projectInlineRefs(interpolate(nodeText(node), ctx), ctx.resolveRef);
      if (txt) out.push(txt);
      break;
    }
    case 'Item': {
      const label = a.label ? V(a.label) : '';
      const value = a.value != null ? V(a.value) : '';
      const txt = projectInlineRefs(interpolate(nodeText(node), ctx), ctx.resolveRef);
      const sub = a.sub ? `（${V(a.sub)}）` : '';
      const status = a.status ? ` [${V(a.status)}]` : '';
      if (label && value) out.push(`- ${label}：${value}${sub}${status}`);
      else if (txt) out.push(`- ${txt}${sub}${status}`);
      else if (label) out.push(`- ${label}${sub}${status}`);
      break;
    }
    case 'Slider': {
      const name = String(a.name || '');
      const val = own(ctx.state, name) ? ctx.state[name] : evalNum(a.value, ctx, evalNum(a.min, ctx, 0));
      const label = a.label ? V(a.label) : name;
      const unit = a.unit ? V(a.unit) : '';
      out.push(`${label}：${formatNumberOrScalar(val)}${unit}`);
      break;
    }
    case 'Choice': {
      const name = String(a.name || '');
      const opts = String(evalVal(a.options, ctx) || '').split('|').map(x => x.trim()).filter(Boolean);
      const cur = own(ctx.state, name) ? ctx.state[name] : (a.value ? V(a.value) : (opts[0] || ''));
      const label = a.label ? `${V(a.label)}：` : '';
      out.push(`${label}${formatNumberOrScalar(cur)}${opts.length ? `（可选：${opts.join(' / ')}）` : ''}`);
      break;
    }
    case 'Checklist': {
      const name = String(a.name || '');
      const arr = ctx.state.__cl?.[name] || [];
      const items = (node.k || []).filter(x => x.t === 'Item');
      items.forEach((it, idx) => {
        const checked = arr[idx] !== undefined ? !!arr[idx] : (it.a?.done === true || it.a?.done === 'true');
        const txt = projectInlineRefs(interpolate(nodeText(it), ctx), ctx.resolveRef);
        const sub = it.a?.sub ? `（${V(it.a.sub)}）` : '';
        out.push(`- [${checked ? 'x' : ' '}] ${txt}${sub}`);
      });
      break;
    }
    case 'TextInput': {
      const name = String(a.name || '');
      const label = a.label ? V(a.label) : name;
      const rawVal = own(ctx.state, name) ? ctx.state[name] : (a.value != null ? V(a.value) : (a.default != null ? V(a.default) : ''));
      const placeholder = a.placeholder ? V(a.placeholder) : '';
      let display;
      if (isSecretKey(name) || isSecretKey(label)) {
        display = rawVal ? '[REDACTED]' : '（未填写）';
      } else if (rawVal !== '' && rawVal != null) {
        display = redactSecrets(String(rawVal));
      } else {
        display = placeholder ? `（未填写；提示：${placeholder}）` : '（未填写）';
      }
      out.push(`${label}：${display}`);
      break;
    }
    case 'NumberInput': {
      const name = String(a.name || '');
      const label = a.label ? V(a.label) : name;
      const unit = a.unit ? V(a.unit) : '';
      const rawVal = own(ctx.state, name) ? ctx.state[name] : (a.value != null ? evalNum(a.value, ctx, '') : (a.default != null ? evalNum(a.default, ctx, '') : ''));
      const display = rawVal !== '' && rawVal != null ? `${formatNumberOrScalar(rawVal)}${unit}` : '（未填写）';
      out.push(`${label}：${display}`);
      break;
    }
    case 'Tabs': {
      const name = String(a.name || '');
      const label = a.label ? V(a.label) : (a.title ? V(a.title) : '');
      const tabs = (node.k || []).filter(x => x.t === 'Tab' || x.t === 'TabPanel');
      const tabIds = tabs.map((t, idx) => ({
        node: t,
        id: String(t.a?.id ?? t.a?.value ?? t.a?.name ?? t.a?.label ?? t.a?.title ?? idx),
        title: V(t.a?.label ?? t.a?.title ?? t.a?.id ?? t.a?.name ?? `Tab ${idx + 1}`),
      }));
      const activeRaw = (name && own(ctx.state, name)) ? String(ctx.state[name]) : (a.active != null ? V(a.active) : (a.value != null ? V(a.value) : (tabIds[0]?.id || '')));
      const activeEntry = tabIds.find(t => t.id === activeRaw || t.title === activeRaw) || tabIds[0];
      if (label || tabIds.length) {
        const optsList = tabIds.map(t => t.title).join(' / ');
        const headerPrefix = label ? `${label}：` : '标签：';
        out.push(`${headerPrefix}${activeEntry ? activeEntry.title : ''}${optsList ? `（可选：${optsList}）` : ''}`);
      }
      for (const entry of tabIds) {
        const mark = entry === activeEntry ? ' [当前]' : '';
        out.push(`### ${entry.title}${mark}`);
        for (const child of entry.node.k || []) {
          projectNodePlainLines(child, ctx.scope, out, childOpts);
        }
      }
      break;
    }
    case 'Tab':
    case 'TabPanel': {
      const title = V(a.label ?? a.title ?? a.id ?? a.name ?? '');
      if (title) out.push(`### ${title}`);
      kids();
      break;
    }
    case 'Fold': {
      const title = V(a.title ?? a.label ?? a.summary ?? '详情');
      const name = String(a.name || '');
      const isOpen = (name && own(ctx.state, name)) ? Boolean(ctx.state[name]) : (a.open === true || a.open === 'true' || a.expanded === true || a.expanded === 'true');
      out.push(`**${title}**${a.open != null || a.expanded != null || name ? `（${isOpen ? '已展开' : '已折叠'}）` : ''}`);
      kids();
      break;
    }
    case 'DataList': {
      const title = a.title ? V(a.title) : '';
      if (title) out.push(`**${title}**`);
      const beforeLen = out.length;
      if (a.items != null) {
        const rawItems = typeof a.items === 'string' ? a.items : V(a.items);
        const parsed = tryParseJson(rawItems);
        if (parsed.ok) {
          out.push(...formatPlainValue(parsed.value));
        } else if (typeof rawItems === 'string' && rawItems.trim()) {
          for (const part of rawItems.split('|').map(x => x.trim()).filter(Boolean)) {
            out.push(`- ${projectInlineRefs(interpolate(part, ctx), ctx.resolveRef)}`);
          }
        }
      }
      kids();
      if (out.length === beforeLen && (a.status || a.empty)) {
        out.push(V(a.empty || a.status));
      }
      break;
    }
    case 'DataItem':
    case 'KV':
    case 'Entry': {
      const label = V(a.label ?? a.key ?? a.title ?? '');
      const value = a.value != null ? V(a.value) : projectInlineRefs(interpolate(nodeText(node), ctx), ctx.resolveRef);
      const sub = a.sub || a.meta ? `（${V(a.sub ?? a.meta)}）` : '';
      const status = a.status ? ` [${V(a.status)}]` : '';
      const url = a.url ? sanitizeUrl(V(a.url)) : '';
      const safeVal = isSecretKey(label) ? '[REDACTED]' : value;
      if (label && safeVal) out.push(`- ${label}：${safeVal}${sub}${status}${url ? ` - ${url}` : ''}`);
      else if (label || safeVal) out.push(`- ${label || safeVal}${sub}${status}${url ? ` - ${url}` : ''}`);
      break;
    }
    case 'Table': {
      const cols = String(evalVal(a.cols, ctx) || '').split('|').map(x => x.trim());
      if (cols.length) {
        out.push('| ' + cols.join(' | ') + ' |');
        out.push('|' + cols.map(() => ' --- |').join(''));
      }
      for (const r of (node.k || []).filter(x => x.t === 'Tr')) {
        const cells = projectInlineRefs(interpolate(nodeText(r), ctx), ctx.resolveRef)
          .split('|')
          .map(x => x.trim());
        out.push('| ' + cells.join(' | ') + ' |');
      }
      break;
    }
    case 'Bars': {
      const unit = a.unit ? V(a.unit) : '';
      for (const b of (node.k || []).filter(x => x.t === 'Bar')) {
        out.push(`- ${V(b.a?.label)}：${unit}${V(b.a?.value)}`);
      }
      break;
    }
    case 'Bar': {
      if (a.label || a.value != null) out.push(`- ${V(a.label)}：${V(a.value)}`);
      break;
    }
    case 'Chart': {
      const kind = a.type || a.kind ? V(a.type ?? a.kind) : '';
      const title = a.title ? V(a.title) : '图表';
      const unit = a.unit ? V(a.unit) : '';
      const status = a.status ? V(a.status) : '';
      out.push(`[Chart${kind ? `:${kind}` : ''}] ${title}${status ? ` (${status})` : ''}`);
      const beforeLen = out.length;
      const rawData = a.data ?? a.points ?? a.series;
      if (rawData != null) {
        const evaled = typeof rawData === 'string' ? rawData : evalVal(rawData, ctx);
        out.push(...projectChartData(evaled, unit));
      }
      for (const child of node.k || []) {
        if (child.t === 'Series') {
          const sName = child.a?.name || child.a?.label ? V(child.a.name ?? child.a.label) : '';
          if (sName) out.push(`* ${sName}`);
          for (const pt of child.k || []) {
            const pLabel = V(pt.a?.label ?? pt.a?.x ?? pt.a?.name ?? '');
            const pVal = V(pt.a?.value ?? pt.a?.y ?? '');
            if (pLabel || pVal) out.push(`- ${pLabel}：${pVal}${unit}`);
          }
        } else if (['Point', 'Bar', 'Slice', 'Datum'].includes(child.t)) {
          const pLabel = V(child.a?.label ?? child.a?.x ?? child.a?.name ?? '');
          const pVal = V(child.a?.value ?? child.a?.y ?? '');
          if (pLabel || pVal) out.push(`- ${pLabel}：${pVal}${unit}`);
        }
      }
      if (out.length === beforeLen && !status) {
        out.push('（暂无数据）');
      }
      break;
    }
    case 'If': {
      if (evalBool(a.test, ctx)) kids();
      break;
    }
    case 'Actions': {
      if (!ctx.includeActionsInNode) break;
      const buttons = (node.k || []).filter(x => x.t === 'Button');
      if (ctx.actionStyle === 'legacy-labels') {
        const labels = buttons.map(x => interpolate(nodeText(x), ctx)).filter(Boolean);
        if (labels.length) out.push('可以回我：' + labels.map(x => `「${x}」`).join(' '));
      } else {
        for (const btn of buttons) {
          projectNodePlainLines(btn, ctx.scope, out, childOpts);
        }
      }
      break;
    }
    case 'Button': {
      if (!ctx.includeActionsInNode) break;
      const label = interpolate(nodeText(node), ctx) || '动作';
      const hasTurn = a.turn != null;
      const hasCopy = a.copy != null;
      if (hasTurn && !hasCopy) {
        out.push(`- [动作] ${label}：${V(a.turn)}`);
      } else if (hasCopy && !hasTurn) {
        out.push(`- [复制] ${label}：${V(a.copy)}`);
      } else if (hasTurn && hasCopy) {
        out.push(`- [动作冲突] ${label}（不可执行）`);
      }
      break;
    }
    case 'App': {
      out.push('（这里有个小工具，要在面板里打开才能用）');
      break;
    }
    case 'Image': {
      out.push(projectImageLike(node, ctx, false));
      break;
    }
    case 'MediaList':
    case 'Gallery': {
      if (a.title) out.push(`**${V(a.title)}**`);
      kids();
      break;
    }
    case 'MediaItem': {
      out.push(projectImageLike(node, ctx, true));
      break;
    }
    case 'Cite': {
      const ref = V(a.ref);
      const resolved = ctx.resolveRef(ref);
      const status = classifyRefStatus(resolved);
      const label = V(a.label) || interpolate(nodeText(node), ctx) || redactSecrets(resolved?.title || resolved?.source_title || '') || ref;
      if (status !== 'verified') {
        out.push(`[cite:${ref} · ${status}] ${label}`);
      } else {
        const url = sanitizeUrl(resolved?.source_url || resolved?.url || '');
        out.push(`[cite:${ref}] ${label}${url ? ` (${url})` : ''}`);
      }
      break;
    }
    case 'Sources': {
      const title = V(a.title) || 'Sources';
      const rawRefs = V(a.refs);
      const childCites = (node.k || []).filter(x => x.t === 'Cite');
      const labelsByRef = new Map();
      const orderedRefs = [];
      const addRef = (r, lbl) => {
        const clean = String(r || '').trim();
        if (!clean) return;
        if (!labelsByRef.has(clean)) {
          orderedRefs.push(clean);
          labelsByRef.set(clean, lbl || '');
        } else if (lbl && !labelsByRef.get(clean)) {
          labelsByRef.set(clean, lbl);
        }
      };
      for (const r of rawRefs.split(/[|,\s]+/).map(s => s.trim()).filter(Boolean)) addRef(r, '');
      for (const c of childCites) {
        const r = V(c.a?.ref);
        const lbl = V(c.a?.label) || interpolate(nodeText(c), ctx);
        addRef(r, lbl);
      }
      out.push(`${title}：`);
      for (const ref of orderedRefs) {
        const resolved = ctx.resolveRef(ref);
        const status = classifyRefStatus(resolved);
        const fallbackLabel = labelsByRef.get(ref);
        if (status !== 'verified') {
          const shown = fallbackLabel || redactSecrets(resolved?.title || '') || ref;
          out.push(`- ${shown} [${ref}] (${status})`);
        } else {
          const name = redactSecrets(resolved?.title || resolved?.source_title || fallbackLabel || ref);
          const url = sanitizeUrl(resolved?.source_url || resolved?.url || '');
          const depth = resolved?.read_depth ? ` (${redactSecrets(String(resolved.read_depth))})` : '';
          out.push(`- ${name} [${ref}]${url ? ` - ${url}` : ''}${depth}`);
        }
      }
      break;
    }
    case 'Artifact': {
      const ref = V(a.ref);
      const resolved = ctx.resolveRef(ref);
      const refStatus = ref ? classifyRefStatus(resolved) : (resolved ? classifyRefStatus(resolved) : null);
      const declStatus = V(a.status);
      const materialId = V(a.material_id) || resolved?.material_id || resolved?.material_ref?.material_id || '';
      const artifactId = resolved?.artifact_id || materialId || ref || '';
      const name = V(a.name) || redactSecrets(resolved?.name || resolved?.title || artifactId || 'artifact');
      const version = V(a.version) || resolved?.version || (resolved?.material_ref?.revision != null ? `r${resolved.material_ref.revision}` : '');
      const checksum = V(a.sha256 || a.checksum) || resolved?.sha256 || resolved?.checksum || resolved?.material_ref?.sha256 || resolved?.result_capsule?.sha256 || '';
      const mime = V(a.mime) || resolved?.mime || resolved?.material_ref?.mime || '';
      const bytes = evalNum(a.bytes, ctx, Number.isFinite(Number(resolved?.bytes ?? resolved?.material_ref?.bytes)) ? Number(resolved?.bytes ?? resolved?.material_ref?.bytes) : undefined);

      let statusLabel;
      const lowerDecl = declStatus.toLowerCase();
      if (refStatus === 'failed' || lowerDecl === 'failed' || lowerDecl === 'error') {
        statusLabel = 'failed';
      } else if (refStatus === 'unavailable' || lowerDecl === 'missing' || lowerDecl === 'unavailable') {
        statusLabel = 'unavailable';
      } else if (refStatus === 'unverified' || lowerDecl === 'unverified') {
        statusLabel = 'unverified';
      } else if (ref && !resolved) {
        statusLabel = 'unverified';
      } else {
        statusLabel = declStatus || resolved?.status || 'ready';
      }

      const parts = [];
      if (artifactId) parts.push(`id: ${redactSecrets(String(artifactId))}`);
      if (ref && ref !== artifactId) parts.push(`ref: ${redactSecrets(String(ref))}`);
      if (version) parts.push(`version: ${redactSecrets(String(version))}`);
      if (checksum) parts.push(`checksum: ${redactSecrets(String(checksum))}`);
      if (mime) parts.push(`mime: ${redactSecrets(String(mime))}`);
      const sizeStr = formatBytes(bytes);
      if (sizeStr) parts.push(`size: ${sizeStr}`);
      parts.push(`status: ${redactSecrets(String(statusLabel))}`);
      out.push(`[Artifact] ${name} (${parts.join(' | ')})`);
      break;
    }
    case 'GithubCard': {
      const kind = a.kind ? V(a.kind) : 'repo';
      const title = V(a.title);
      const repo = a.repo ? V(a.repo) : '';
      const number = a.number ? `#${V(a.number)}` : '';
      const status = a.status ? V(a.status) : '';
      const branch = a.branch ? V(a.branch) : '';
      const url = sanitizeUrl(V(a.url));
      const head = [repo, number].filter(Boolean).join('');
      const parts = [`[GitHub ${kind}]`];
      if (head) parts.push(head);
      if (title) parts.push(title);
      if (status) parts.push(`(${status})`);
      if (branch) parts.push(`[branch: ${branch}]`);
      if (url) parts.push(`- ${url}`);
      out.push(parts.join(' '));
      const summary = V(a.summary) || projectInlineRefs(interpolate(nodeText(node), ctx), ctx.resolveRef);
      if (summary) out.push(summary);
      if (a.source_ref) {
        const sref = V(a.source_ref);
        const sres = ctx.resolveRef(sref);
        const sstat = classifyRefStatus(sres);
        if (sstat !== 'verified') {
          out.push(`- source [${sref}] (${sstat})`);
        } else {
          const surl = sanitizeUrl(sres?.source_url || sres?.url || '');
          const stitle = redactSecrets(sres?.title || sref);
          if (surl && surl !== url) out.push(`- source: ${stitle} - ${surl}`);
        }
      }
      break;
    }
    case 'ToolCard': {
      const template = a.template ? V(a.template) : '';
      const title = V(a.title) || template || 'Tool';
      const ref = a.ref ? V(a.ref) : '';
      const resolved = ref ? ctx.resolveRef(ref) : null;
      const refStatus = ref ? classifyRefStatus(resolved) : null;
      const declStatus = a.status ? V(a.status) : '';
      const status = declStatus || (refStatus && refStatus !== 'verified' ? refStatus : (resolved?.status ? redactSecrets(String(resolved.status)) : ''));
      const headerMeta = [template, status].filter(Boolean).join(' · ');
      out.push(`[Tool: ${title}${headerMeta ? ` (${headerMeta})` : ''}]`);

      const rawData = typeof a.data === 'string' ? a.data : (a.data != null ? evalVal(a.data, ctx) : '');
      const parsed = typeof rawData === 'string' ? tryParseJson(rawData) : { ok: typeof rawData === 'object' && rawData !== null, value: rawData };
      if (parsed.ok && parsed.value && typeof parsed.value === 'object') {
        out.push(...formatPlainValue(parsed.value));
      } else if (typeof rawData === 'string' && rawData.trim()) {
        out.push(projectInlineRefs(interpolate(rawData.trim(), ctx), ctx.resolveRef));
      }
      const body = projectInlineRefs(interpolate(nodeText(node), ctx), ctx.resolveRef);
      if (body) out.push(body);
      if (resolved && typeof resolved === 'object') {
        const summaryFields = {};
        if (resolved.summary) summaryFields.summary = resolved.summary;
        if (resolved.error) summaryFields.error = resolved.error;
        if (resolved.fields && typeof resolved.fields === 'object') Object.assign(summaryFields, resolved.fields);
        if (Object.keys(summaryFields).length) out.push(...formatPlainValue(summaryFields));
      }
      break;
    }
    case 'Icon': {
      const label = a.label ? V(a.label) : V(a.name || '');
      if (label) out.push(`[${label}]`);
      break;
    }
    case 'Diagram': {
      const kind = a.kind ? V(a.kind) : 'flowchart';
      const title = a.title ? V(a.title) : kind;
      const rawNodes = a.nodes ? V(a.nodes) : (a.steps ? V(a.steps) : '');
      const nodes = rawNodes ? rawNodes.split(/[|,]/).map(x => x.trim()).filter(Boolean) : [];
      const rawEdges = a.edges ? V(a.edges) : '';
      const edges = rawEdges ? rawEdges.split('|').map(x => x.trim()).filter(Boolean) : [];
      const parts = [nodes.length ? nodes.join(' → ') : '', edges.length ? edges.join('; ') : ''].filter(Boolean).join(' · ');
      out.push(`[Diagram:${kind}] ${title}${parts ? ` (${parts})` : ''}`);
      break;
    }
    case 'Svg': {
      const title = a.title ? V(a.title) : 'SVG 图形';
      out.push(`[Svg] ${title}`);
      break;
    }
    case 'Math': {
      const expr = V(a.expr) || interpolate(nodeText(node), ctx);
      const label = a.label ? `${V(a.label)}：` : '';
      if (expr) out.push(`${label}${expr}`);
      break;
    }
    case 'Code': {
      const lang = V(a.lang) || 'text';
      const title = a.title ? `${V(a.title)} (${lang})` : lang;
      out.push(`\`\`\`${lang}`);
      out.push(`// ${title}`);
      const codeBody = String(node.raw ?? nodeText(node) ?? '').trim();
      if (codeBody) out.push(redactSecrets(codeBody));
      out.push('```');
      break;
    }
    case 'Map': {
      const title = V(a.title) || '地图';
      out.push(`[Map] ${title}`);
      if (a.markers) {
        for (const m of V(a.markers).split('|').map(x => x.trim()).filter(Boolean)) {
          out.push(`- ${m}`);
        }
      }
      kids();
      break;
    }
    case 'Stop': {
      const title = V(a.title);
      const meta = [a.time ? V(a.time) : '', a.eta ? `预计 ${V(a.eta)}` : '', a.status ? V(a.status) : ''].filter(Boolean).join(' · ');
      const addr = a.address ? V(a.address) : '';
      const note = a.note ? V(a.note) : '';
      out.push(`- ${title}${meta ? ` (${meta})` : ''}${addr ? ` — ${addr}` : ''}${note ? `；${note}` : ''}`);
      break;
    }
    case 'ActionCard': {
      const title = V(a.title);
      const sub = a.sub ? V(a.sub) : '';
      const cta = a.cta ? V(a.cta) : '继续';
      out.push(`**${title}**${sub ? `：${sub}` : ''}`);
      kids();
      if (a.prompt && ctx.includeActionsInNode) {
        out.push(`- [动作] ${cta}：${V(a.prompt)}`);
      }
      break;
    }
    case 'ChoiceChips': {
      const name = String(a.name || '');
      const label = a.label ? V(a.label) : name;
      const opts = String(V(a.options) || '').split('|').map(x => x.trim()).filter(Boolean);
      const cur = (name && own(ctx.state, name)) ? String(ctx.state[name]) : (a.value ? V(a.value) : opts[0] || '');
      out.push(`${label ? `${label}：` : ''}${cur || '（未选择）'}${opts.length ? `（可选：${opts.join(' / ')}）` : ''}`);
      break;
    }
    case 'StepTracker': {
      const title = a.title ? V(a.title) : '';
      if (title) out.push(`**${title}**`);
      const steps = String(V(a.steps) || '').split('|').map(x => x.trim()).filter(Boolean);
      const cur = Math.max(0, Math.min(steps.length, Math.round(evalNum(a.current, ctx, 1) || 1)));
      steps.forEach((step, idx) => {
        const mark = idx + 1 < cur ? '✓' : idx + 1 === cur ? '●' : '○';
        out.push(`${idx + 1}. [${mark}] ${step}`);
      });
      break;
    }
    default: {
      const heading = a.title || a.label ? V(a.title ?? a.label) : '';
      if (heading) out.push(heading);
      kids();
      break;
    }
  }
  return out;
}

function isBlockEnabled(b) {
  return b?.action_ready !== false && b?.actions_enabled === true && b?.valid === true && b?.closed === true && b?.status === 'complete';
}

function resolveActionKind(action) {
  const kinds = ['turn', 'copy'].filter(k => action?.[k] != null);
  if (kinds.length !== 1 || typeof action[kinds[0]] !== 'string') {
    throw new Error('按钮须明确声明一个 turn 或 copy 动作');
  }
  return kinds[0];
}

function formatSafeTurnText(turn, state) {
  const safeTurn = redactSecrets(turn);
  const safeState = redactObjectDeep(state ?? {});
  return `${safeTurn}\n\n当前控件状态：${JSON.stringify(safeState)}`;
}

function stripLegacyChrome(text) {
  return String(text ?? '')
    .split('\n')
    .filter(line => !line.startsWith('可以回我：') && line !== '（在面板里打开可以直接点）')
    .join('\n')
    .trim();
}

function extractInlineButtonActions(root, ctx) {
  const actions = {};
  let index = 0;
  const walk = node => {
    if (!node || typeof node !== 'object') return;
    if (node.t === 'Button') {
      const a = node.a || {};
      const turnVal = a.turn != null ? evalStr(a.turn, ctx) : null;
      const copyVal = a.copy != null ? evalStr(a.copy, ctx) : null;
      if (turnVal != null || copyVal != null) {
        actions[`btn_${index++}`] = { turn: turnVal, copy: copyVal };
      }
    }
    for (const child of node.k || []) walk(child);
  };
  walk(root);
  return actions;
}

export function projectBlockPlainText(blockOrRecord, options = {}) {
  if (blockOrRecord == null) return '';

  // If caller passed a message record with blocks/segments, delegate to message projector.
  if (typeof blockOrRecord === 'object' && (Array.isArray(blockOrRecord.blocks) || Array.isArray(blockOrRecord.segments))) {
    return projectMessagePlainText(blockOrRecord, options);
  }

  // Raw markup string mode (pure snippet projection).
  if (typeof blockOrRecord === 'string') {
    let raw = blockOrRecord;
    const extracted = extractMessageSegments(raw);
    if (extracted.blocks.length === 1 && extracted.segments.length === 1 && extracted.segments[0].kind === 'ui') {
      raw = extracted.blocks[0].raw_markup;
    }
    const { root } = parseMarkup(raw);
    const state = cloneState(options.state || options.S || {});
    initStateDefaults(root, state);
    const ctx = normalizeContext(state, { ...options, includeActionsInNode: options.includeActionsInNode ?? false });
    const lines = [];
    projectNodePlainLines(root, ctx.scope, lines, { ...options, __normalizedCtx: ctx });
    let body = lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();
    if (options.includeActions === true) {
      const inlineActions = extractInlineButtonActions(root, ctx);
      const actionLines = [];
      for (const [key, action] of Object.entries(inlineActions)) {
        try {
          const kind = resolveActionKind(action);
          actionLines.push(kind === 'turn'
            ? `可以回复以下完整文字（动作 ${key}）：\n${formatSafeTurnText(action.turn, state)}`
            : `可复制内容（动作 ${key}，不会发送消息）：\n${redactSecrets(action.copy)}`);
        } catch {
          actionLines.push(`动作 ${key} 声明冲突或缺失，不可执行`);
        }
      }
      if (actionLines.length) body = [body, ...actionLines].filter(Boolean).join('\n\n');
    }
    return redactSecrets(body);
  }

  const b = blockOrRecord;
  const resolveRef = createRefResolver(
    options,
    b.refs,
    b.evidence_bindings,
    b.artifact_bindings,
    b.sources,
    b.artifacts,
  );
  const state = cloneState(options.state ?? b.state ?? b.committed_state ?? {});
  let body = '';
  let parsedRoot = null;
  let ctx = null;

  if (typeof b.raw_markup === 'string' && b.raw_markup.trim()) {
    const parsed = parseMarkup(b.raw_markup);
    parsedRoot = parsed.root;
    initStateDefaults(parsedRoot, state);
    ctx = normalizeContext(state, {
      ...options,
      resolveRef,
      includeActionsInNode: false,
    });
    const lines = [];
    projectNodePlainLines(parsedRoot, ctx.scope, lines, { ...options, __normalizedCtx: ctx });
    body = lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  } else if (typeof b.plain_text === 'string' && b.plain_text.trim()) {
    body = projectInlineRefs(stripLegacyChrome(b.plain_text), resolveRef);
  }

  if (!body && Array.isArray(b.diagnostics) && b.diagnostics.length) {
    body = `[${b.status || 'invalid'}] ${redactSecrets(b.diagnostics.join('；'))}`;
  }

  const includeActions = options.includeActions !== false;
  if (!includeActions) {
    return redactSecrets(body);
  }

  const blockEnabled = isBlockEnabled(b);
  if (!blockEnabled) {
    const explicitBadStatus = ['failed', 'unavailable', 'unverified', 'cancelled', 'interrupted', 'incomplete', 'invalid'].includes(b.status)
      ? b.status
      : null;
    if (options.rawFenceMode && b.closed !== false && !explicitBadStatus) {
      // Standalone CLI / raw markdown fence without Core actions metadata: still surface real turn/copy commands cleanly.
      const inlineActions = parsedRoot && ctx ? extractInlineButtonActions(parsedRoot, ctx) : {};
      const actionEntries = Object.entries(inlineActions);
      if (!actionEntries.length) return redactSecrets(body);
      const lines = [body];
      for (const [key, action] of actionEntries) {
        try {
          const kind = resolveActionKind(action);
          lines.push(kind === 'turn'
            ? `可以回复以下完整文字（动作 ${key}）：\n${formatSafeTurnText(action.turn, state)}`
            : `可复制内容（动作 ${key}，不会发送消息）：\n${redactSecrets(action.copy)}`);
        } catch {
          lines.push(`动作 ${key} 声明冲突或缺失，不可执行`);
        }
      }
      return redactSecrets(lines.filter(Boolean).join('\n\n'));
    }
    const suffix = explicitBadStatus
      ? `（本块未成功完成，动作不可用 · status: ${explicitBadStatus}）`
      : '（本块未成功完成，动作不可用）';
    return redactSecrets(body ? `${body}\n${suffix}` : suffix);
  }

  const lines = [body];
  const actionsMap = (b.actions && Object.keys(b.actions).length)
    ? b.actions
    : (parsedRoot && ctx ? extractInlineButtonActions(parsedRoot, ctx) : {});
  for (const [key, action] of Object.entries(actionsMap)) {
    try {
      const kind = resolveActionKind(action);
      lines.push(kind === 'turn'
        ? `可以回复以下完整文字（动作 ${key}）：\n${formatSafeTurnText(action.turn, b.state ?? state)}`
        : `可复制内容（动作 ${key}，不会发送消息）：\n${redactSecrets(action.copy)}`);
    } catch {
      lines.push(`动作 ${key} 声明冲突或缺失，不可执行`);
    }
  }
  return redactSecrets(lines.filter(Boolean).join('\n\n'));
}

function projectMessageToolResults(toolResults) {
  if (!Array.isArray(toolResults) || !toolResults.length) return '';
  const lines = ['Tools:'];
  for (const item of toolResults) {
    if (!item || typeof item !== 'object') continue;
    const name = redactSecrets(String(item.tool || item.name || item.title || 'tool'));
    const status = redactSecrets(String(item.status || (item.error ? 'failed' : 'ok')));
    lines.push(`- ${name} [${status}]`);
    if (item.summary) lines.push(`  - summary: ${redactSecrets(String(item.summary))}`);
    if (item.error) lines.push(`  - error: ${redactSecrets(String(item.error))}`);
    if (item.fields && typeof item.fields === 'object') {
      lines.push(...formatPlainValue(item.fields, { indent: '  ' }));
    } else if (item.result && typeof item.result === 'object') {
      lines.push(...formatPlainValue(item.result, { indent: '  ' }));
    } else if (typeof item.result === 'string' && item.result.trim()) {
      const parsed = tryParseJson(item.result);
      if (parsed.ok) lines.push(...formatPlainValue(parsed.value, { indent: '  ' }));
      else lines.push(`  - result: ${redactSecrets(item.result.trim())}`);
    }
  }
  return lines.length > 1 ? lines.join('\n') : '';
}

function projectMessageArtifacts(artifacts, alreadyInText) {
  if (!Array.isArray(artifacts) || !artifacts.length) return '';
  const lines = [];
  for (const art of artifacts) {
    if (!art || typeof art !== 'object') continue;
    const id = art.artifact_id || art.material_id || art.id || art.ref || '';
    if (id && alreadyInText.includes(String(id))) continue;
    const name = redactSecrets(String(art.name || art.title || id || 'artifact'));
    const version = art.version || (art.revision != null ? `r${art.revision}` : '');
    const checksum = art.sha256 || art.checksum || '';
    const status = classifyRefStatus(art) === 'verified' ? (art.status || 'ready') : classifyRefStatus(art);
    const parts = [];
    if (id) parts.push(`id: ${redactSecrets(String(id))}`);
    if (version) parts.push(`version: ${redactSecrets(String(version))}`);
    if (checksum) parts.push(`checksum: ${redactSecrets(String(checksum))}`);
    parts.push(`status: ${redactSecrets(String(status))}`);
    lines.push(`- [Artifact] ${name} (${parts.join(' | ')})`);
  }
  return lines.length ? `Artifacts:\n${lines.join('\n')}` : '';
}

function projectMessageSources(sources, alreadyInText) {
  if (!Array.isArray(sources) || !sources.length) return '';
  const lines = [];
  for (const src of sources) {
    if (!src || typeof src !== 'object') continue;
    const url = sanitizeUrl(src.source_url || src.url || '');
    const ref = src.ref || src.id || '';
    if (url && alreadyInText.includes(url)) continue;
    if (!url && ref && alreadyInText.includes(String(ref))) continue;
    const status = classifyRefStatus(src);
    const title = redactSecrets(String(src.title || src.label || ref || url || 'source'));
    if (status !== 'verified') {
      lines.push(`- ${title}${ref ? ` [${ref}]` : ''} (${status})`);
    } else {
      lines.push(`- ${title}${ref ? ` [${ref}]` : ''}${url ? ` - ${url}` : ''}`);
    }
  }
  return lines.length ? `Sources:\n${lines.join('\n')}` : '';
}

export function projectMessagePlainText(message, options = {}) {
  if (message == null) return '';

  if (typeof message === 'string') {
    const resolveRef = createRefResolver(options);
    const extracted = extractMessageSegments(message);
    let body;
    if (!extracted.blocks.length) {
      body = projectInlineRefs(message, resolveRef);
    } else {
      const blocksById = new Map(extracted.blocks.map(b => [b.block_id, b]));
      body = extracted.segments.map(seg => {
        const slice = message.slice(seg.start, seg.end);
        if (seg.kind === 'ui') {
          const blk = blocksById.get(seg.block_id);
          const projected = projectBlockPlainText(
            { ...blk, status: options.status || (blk.closed ? 'complete' : 'incomplete') },
            { ...options, resolveRef, rawFenceMode: true },
          );
          return projected + (slice.endsWith('\n') ? '\n' : '');
        }
        return projectInlineRefs(slice, resolveRef);
      }).join('');
    }
    const extras = [
      projectMessageToolResults(options.tool_results),
      projectMessageArtifacts(options.artifacts, body),
      projectMessageSources(options.sources, body),
    ].filter(Boolean);
    if (options.status && ['failed', 'unavailable', 'unverified'].includes(options.status) && !body.includes(options.status)) {
      extras.push(`[status: ${options.status}]`);
    }
    return extras.length ? [body.trimEnd(), ...extras].filter(Boolean).join('\n\n') : body;
  }

  // Unwrap chat message object with ui.record if present.
  const record = (message.ui && message.ui.record && typeof message.ui.record === 'object')
    ? { ...message, ...message.ui.record, refs: message.refs ?? message.ui.record.refs }
    : message;

  const resolveRef = createRefResolver(
    options,
    record.refs,
    record.evidence_bindings,
    record.artifact_bindings,
    record.display_metadata?.mimi_media_evidence_v1?.bindings,
    record.sources,
    record.artifacts,
  );
  const blockOpts = { ...options, resolveRef };

  let body = '';
  if (Array.isArray(record.segments) && typeof record.content === 'string') {
    const blocksById = new Map((record.blocks || []).map(b => [b.block_id, b]));
    body = record.segments.map(segment => {
      const slice = record.content.slice(segment.start, segment.end);
      if (segment.kind === 'ui') {
        const blk = blocksById.get(segment.block_id);
        const projected = blk ? projectBlockPlainText(blk, blockOpts) : '';
        return projected + (slice.endsWith('\n') ? '\n' : '');
      }
      return projectInlineRefs(slice, resolveRef);
    }).join('');
  } else if (Array.isArray(record.blocks) && record.blocks.length) {
    const textPart = record.text ? projectInlineRefs(record.text, resolveRef) : '';
    body = [textPart, ...record.blocks.map(b => projectBlockPlainText(b, blockOpts))]
      .filter(Boolean)
      .join('\n\n');
  } else if (typeof record.content === 'string') {
    body = projectMessagePlainText(record.content, {
      ...blockOpts,
      status: record.status || record.failure || options.status,
      tool_results: undefined,
      artifacts: undefined,
      sources: undefined,
    });
  } else if (typeof record.text === 'string') {
    body = projectInlineRefs(record.text, resolveRef);
  }

  const extras = [
    projectMessageToolResults(record.tool_results || options.tool_results),
    projectMessageArtifacts(record.artifacts || options.artifacts, body),
    projectMessageSources(record.sources || options.sources, body),
  ].filter(Boolean);

  const msgStatus = record.failure || record.status || options.status;
  if (msgStatus && ['failed', 'unavailable', 'unverified'].includes(String(msgStatus)) && !body.includes(String(msgStatus))) {
    extras.push(`[status: ${msgStatus}]`);
  }

  return extras.length ? [body.trimEnd(), ...extras].filter(Boolean).join('\n\n') : body;
}
