// SEAM-V17P Frozen Error Table, Secret Redaction, and Fail-Closed Primitives (JS/ESM)
// Zero external dependencies (Node built-ins only).

export const CONTRACT_VERSION = 'v17p-plugin-contract/1';
export const IPC_PROTOCOL_VERSION = 'v17p-ipc/1';
export const MCP_APP_PROTOCOL_VERSION = 'v17p-mcp-app/1';
export const STORE_SCHEMA_VERSION = 'v17p-plugin-store/1';

export const ERROR_TABLE = Object.freeze({
  E_BAD_MANIFEST: Object.freeze({
    code: 'E_BAD_MANIFEST',
    rpc_code: -32001,
    retryable: false,
    category: 'validation',
    default_message: 'Plugin manifest or contract payload is malformed.',
  }),
  E_UNSUPPORTED: Object.freeze({
    code: 'E_UNSUPPORTED',
    rpc_code: -32002,
    retryable: false,
    category: 'compatibility',
    default_message: 'Requested runtime, capability, platform, or protocol version is unsupported.',
  }),
  E_NOT_INSTALLED: Object.freeze({
    code: 'E_NOT_INSTALLED',
    rpc_code: -32003,
    retryable: false,
    category: 'lifecycle',
    default_message: 'Plugin installation was not found.',
  }),
  E_STALE_GENERATION: Object.freeze({
    code: 'E_STALE_GENERATION',
    rpc_code: -32004,
    retryable: false,
    category: 'concurrency',
    default_message: 'Expected generation does not match current authoritative generation.',
  }),
  E_GRANT_DENIED: Object.freeze({
    code: 'E_GRANT_DENIED',
    rpc_code: -32005,
    retryable: false,
    category: 'authority',
    default_message: 'Current host authority or explicit approval is required.',
  }),
  E_GRANT_REVOKED: Object.freeze({
    code: 'E_GRANT_REVOKED',
    rpc_code: -32006,
    retryable: false,
    category: 'authority',
    default_message: 'Capability grant or bridge session has been revoked.',
  }),
  E_AUTH_REQUIRED: Object.freeze({
    code: 'E_AUTH_REQUIRED',
    rpc_code: -32007,
    retryable: false,
    category: 'auth',
    default_message: 'Authentication is required before proceeding.',
  }),
  E_AUTH_EXPIRED: Object.freeze({
    code: 'E_AUTH_EXPIRED',
    rpc_code: -32008,
    retryable: false,
    category: 'auth',
    default_message: 'Authentication lease or credential grant has expired.',
  }),
  E_DEP_BUILD_FAILED: Object.freeze({
    code: 'E_DEP_BUILD_FAILED',
    rpc_code: -32009,
    retryable: false,
    category: 'installer',
    default_message: 'Plugin dependency resolution or build step failed.',
  }),
  E_HEALTH_FAILED: Object.freeze({
    code: 'E_HEALTH_FAILED',
    rpc_code: -32010,
    retryable: true,
    category: 'runtime',
    default_message: 'Plugin runtime health probe failed.',
  }),
  E_DEADLINE: Object.freeze({
    code: 'E_DEADLINE',
    rpc_code: -32011,
    retryable: true,
    category: 'timeout',
    default_message: 'Operation exceeded its bounded deadline.',
  }),
  E_CANCELLED: Object.freeze({
    code: 'E_CANCELLED',
    rpc_code: -32012,
    retryable: false,
    category: 'cancellation',
    default_message: 'Operation was cancelled.',
  }),
  E_TRANSPORT_FAILURE: Object.freeze({
    code: 'E_TRANSPORT_FAILURE',
    rpc_code: -32013,
    retryable: true,
    category: 'transport',
    default_message: 'Local IPC or plugin transport failed.',
  }),
  E_UNKNOWN_SIDE_EFFECT: Object.freeze({
    code: 'E_UNKNOWN_SIDE_EFFECT',
    rpc_code: -32014,
    retryable: false,
    category: 'reconciliation',
    default_message: 'Remote or external side effect outcome is unknown and requires reconciliation.',
  }),
  E_OS_ISOLATION_UNAVAILABLE: Object.freeze({
    code: 'E_OS_ISOLATION_UNAVAILABLE',
    rpc_code: -32015,
    retryable: false,
    category: 'isolation',
    default_message: 'Required OS-level isolation boundary is unavailable on this host.',
  }),
});

export const ERROR_CODES = Object.freeze(Object.keys(ERROR_TABLE));

export const SECRET_FIELD_NAMES = new Set([
  'password', 'passwd', 'pwd', 'secret', 'otp', 'totp', 'passcode',
  'token', 'access_token', 'refresh_token', 'id_token', 'session_token',
  'bearer', 'cookie', 'cookies', 'set_cookie', 'authorization',
  'auth_header', 'card_number', 'cvv', 'cvc', 'pan', 'pin',
  'credential', 'credentials', 'api_key', 'apikey', 'private_key',
  'client_secret', 'raw_secret', 'raw_token', 'secret_value',
]);

export const FORBIDDEN_PROTO_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

const SECRET_LITERAL_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
  /\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|id_token|session_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&"',;]+)/gi,
  /\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b/g,
  /-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g,
  /(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi,
];

const SHELL_INTERPOLATION_RE = /(`|\$\(|\$\{|[\x00-\x1f\x7f]|\|\||&&|[;|<>])/;

const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

export function containsSecretLiteral(value) {
  if (typeof value !== 'string' || !value) return false;
  return SECRET_LITERAL_PATTERNS.some((re) => {
    re.lastIndex = 0;
    return re.test(value);
  });
}

export function sanitizeErrorMessage(message, { maxLen = 256 } = {}) {
  if (typeof message !== 'string') return '';
  let out = message;
  out = out.replace(SECRET_LITERAL_PATTERNS[0], 'Bearer [REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[1], '$1$2[REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[2], '[REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[3], '[REDACTED_PRIVATE_KEY]');
  out = out.replace(SECRET_LITERAL_PATTERNS[4], '[REDACTED_JWT]');
  out = out.replace(SECRET_LITERAL_PATTERNS[5], '$1[REDACTED]@');
  out = out.replace(/[\x00-\x1f\x7f]+/g, ' ').trim();
  if (out.length > maxLen) {
    out = `${out.slice(0, maxLen - 3)}...`;
  }
  return out;
}

export function redactSecrets(value, { dropKeys = SECRET_FIELD_NAMES } = {}) {
  if (typeof value === 'string') return sanitizeErrorMessage(value, { maxLen: 4096 });
  if (value === null || value === undefined || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map((item) => redactSecrets(item, { dropKeys }));
  const cleaned = {};
  for (const [k, v] of Object.entries(value)) {
    const lower = k.toLowerCase();
    if (dropKeys.has(lower) || FORBIDDEN_PROTO_KEYS.has(k)) continue;
    cleaned[k] = redactSecrets(v, { dropKeys });
  }
  return cleaned;
}

export function containsShellInterpolation(value) {
  if (typeof value !== 'string') return false;
  return SHELL_INTERPOLATION_RE.test(value);
}

export function hasPathTraversal(value) {
  if (typeof value !== 'string') return true;
  if (value.includes('\x00') || value.includes('\\')) return true;
  return value.split('/').some((part) => part === '..');
}

export class PluginContractError extends Error {
  constructor(code, message = null, { path = null, details = null } = {}) {
    if (!Object.hasOwn(ERROR_TABLE, code)) {
      throw new Error(`Unknown plugin contract error code: ${String(code)}`);
    }
    const entry = ERROR_TABLE[code];
    const safeMsg = (message ? sanitizeErrorMessage(String(message)) : '') || entry.default_message;
    const safePath = path ? sanitizeErrorMessage(String(path), { maxLen: 128 }) : null;
    const full = `${code}${safePath ? ` (${safePath})` : ''}: ${safeMsg}`;
    super(full);
    this.name = 'PluginContractError';
    this.code = code;
    this.rpc_code = entry.rpc_code;
    this.retryable = entry.retryable;
    this.category = entry.category;
    this.safeMessage = safeMsg;
    this.path = safePath;
    this.details = details && typeof details === 'object' && !Array.isArray(details)
      ? redactSecrets(details)
      : {};
  }

  toDict() {
    const out = {
      code: this.code,
      rpc_code: this.rpc_code,
      message: this.safeMessage,
      retryable: this.retryable,
      category: this.category,
    };
    if (this.path) out.path = this.path;
    if (Object.keys(this.details).length > 0) out.details = this.details;
    return out;
  }

  toRpcError() {
    const data = {
      error_code: this.code,
      retryable: this.retryable,
      category: this.category,
    };
    if (this.path) data.path = this.path;
    if (Object.keys(this.details).length > 0) data.details = this.details;
    return {
      code: this.rpc_code,
      message: this.safeMessage,
      data,
    };
  }
}

export function makeErrorEnvelope(code, message = null, opts = {}) {
  return new PluginContractError(code, message, opts).toDict();
}

export function validateErrorEnvelope(payload) {
  const obj = requireObject(payload, '$', 'E_BAD_MANIFEST');
  const { code } = obj;
  if (typeof code !== 'string' || !Object.hasOwn(ERROR_TABLE, code)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Unknown error code in error envelope', { path: '$.code' });
  }
  const entry = ERROR_TABLE[code];
  const rpcCode = Object.hasOwn(obj, 'rpc_code') ? obj.rpc_code : entry.rpc_code;
  if (!Number.isInteger(rpcCode) || rpcCode !== entry.rpc_code) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Mismatched rpc_code for error envelope', { path: '$.rpc_code' });
  }
  const msg = requireNonblankStr(obj.message, '$.message', { code: 'E_BAD_MANIFEST' });
  if (containsSecretLiteral(msg)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Error message must not contain raw secret literals', { path: '$.message' });
  }
  const retryable = Object.hasOwn(obj, 'retryable') ? obj.retryable : entry.retryable;
  if (typeof retryable !== 'boolean' || retryable !== entry.retryable) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Mismatched retryable flag for error envelope', { path: '$.retryable' });
  }
  return makeErrorEnvelope(code, msg, {
    path: obj.path ?? null,
    details: obj.details && typeof obj.details === 'object' && !Array.isArray(obj.details) ? obj.details : null,
  });
}

export function requireCond(condition, code, message, { path = null, details = null } = {}) {
  if (!condition) {
    throw new PluginContractError(code, message, { path, details });
  }
}

export function requireObject(value, path = '$', code = 'E_BAD_MANIFEST') {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new PluginContractError(code, 'Expected a JSON object', { path });
  }
  for (const k of Object.keys(value)) {
    if (FORBIDDEN_PROTO_KEYS.has(k)) {
      throw new PluginContractError(code, `Forbidden key ${JSON.stringify(k)}`, { path: `${path}.${k}` });
    }
  }
  return value;
}

export function requireNonblankStr(value, path, { code = 'E_BAD_MANIFEST', maxLen = 4096 } = {}) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new PluginContractError(code, 'Expected a non-empty string', { path });
  }
  if (value.length > maxLen) {
    throw new PluginContractError(code, `String exceeds max length ${maxLen}`, { path });
  }
  if (value.includes('\x00')) {
    throw new PluginContractError(code, 'String must not contain NUL bytes', { path });
  }
  return value;
}

export function requireBool(value, path, { code = 'E_BAD_MANIFEST' } = {}) {
  if (typeof value !== 'boolean') {
    throw new PluginContractError(code, 'Expected a boolean', { path });
  }
  return value;
}

export function requireInt(value, path, { code = 'E_BAD_MANIFEST', minValue = null, maxValue = null } = {}) {
  if (typeof value !== 'number' || !Number.isInteger(value) || !Number.isSafeInteger(value)) {
    throw new PluginContractError(code, 'Expected an integer', { path });
  }
  if (minValue !== null && value < minValue) {
    throw new PluginContractError(code, `Integer must be >= ${minValue}`, { path });
  }
  if (maxValue !== null && value > maxValue) {
    throw new PluginContractError(code, `Integer must be <= ${maxValue}`, { path });
  }
  return value;
}

export function requireIsoTimestamp(value, path, { code = 'E_BAD_MANIFEST' } = {}) {
  const str = requireNonblankStr(value, path, { code, maxLen: 64 });
  if (!ISO_TZ_RE.test(str) || Number.isNaN(Date.parse(str))) {
    throw new PluginContractError(code, 'Expected ISO-8601 timestamp with timezone offset', { path });
  }
  return str;
}

export function checkJsonValue(value, path = '$', { code = 'E_BAD_MANIFEST', maxDepth = 32 } = {}) {
  if (maxDepth < 0) {
    throw new PluginContractError(code, 'JSON nesting exceeds maximum depth', { path });
  }
  if (value === null || typeof value === 'boolean') return;
  if (typeof value === 'string') {
    if (value.includes('\x00')) {
      throw new PluginContractError(code, 'String must not contain NUL bytes', { path });
    }
    return;
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      throw new PluginContractError(code, 'JSON number must be finite', { path });
    }
    return;
  }
  if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i += 1) {
      checkJsonValue(value[i], `${path}[${i}]`, { code, maxDepth: maxDepth - 1 });
    }
    return;
  }
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (FORBIDDEN_PROTO_KEYS.has(k)) {
        throw new PluginContractError(code, `Forbidden key ${JSON.stringify(k)}`, { path: `${path}.${k}` });
      }
      checkJsonValue(v, `${path}.${k}`, { code, maxDepth: maxDepth - 1 });
    }
    return;
  }
  throw new PluginContractError(code, 'Value is not JSON-compatible', { path });
}

export function deepFreeze(value) {
  if (value === null || typeof value !== 'object') return value;
  if (Array.isArray(value)) {
    return Object.freeze(value.map((item) => deepFreeze(item)));
  }
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    out[k] = deepFreeze(v);
  }
  return Object.freeze(out);
}

export function canonicalJson(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(',')}]`;
  }
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`).join(',')}}`;
}
