// V17P-W10 · Confined MCP Apps Broker Bridge (`v17p-mcp-app/1`)
// Sits alongside `mcp-apps-adapter.js` (leaving V17 W06 static adapter 100% untouched).
// Keeps `mimi-ui/1` and native GenUI authoritative; confines granted interactive
// `ui://` (`text/html;profile=mcp-app`) resources inside `<iframe sandbox="allow-scripts">`
// with per-mount cryptographic `bridge_token`, strict scope binding, and host HTTP brokering.

import { language } from '../../i18n.js';
import {
  escapeHTML,
  isRawHostPath,
  isSafeApiUrl,
  isSafeHttpUrl,
} from '../../workshop/artifacts.js';
import {
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  assessMcpAppResource,
  adaptMcpAppToNativeGenui,
} from './mcp-apps-adapter.js';

export {
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  assessMcpAppResource,
  adaptMcpAppToNativeGenui,
};
export {
  EXT_APPS_SDK_VERSION,
  STANDARD_MCP_APP_INVOKE_ENDPOINT,
  STANDARD_MCP_APP_RESOURCE_ENDPOINT,
  createMimiHostStyles,
  mountStandardMcpAppBridge,
  prepareStandardMcpAppHtml,
} from './standard-app-bridge.js';

export const AUTHORITATIVE_UI_PROTOCOL = 'mimi-ui/1';
export const MCP_APP_PROTOCOL_VERSION = 'v17p-mcp-app/1';
export const PLUGIN_CONTRACT_VERSION = 'v17p-plugin-contract/1';
export const CAPABILITY_PROTOCOL_VERSION = 'capability/v1';
export const MCP_APP_BROKER_ENDPOINT = '/api/features/plugins/apps/broker';
export const MAX_BRIDGE_MESSAGE_BYTES = 256 * 1024; // 256 KiB bounded postMessage frame

export const MCP_APP_BRIDGE_METHODS = Object.freeze([
  'ui/initialize',
  'ui/action',
  'ui/tool_result',
  'ui/dispose',
]);

export const INBOUND_GUEST_METHODS = Object.freeze([
  'ui/initialize',
  'ui/action',
  'ui/dispose',
]);

export const CAPABILITY_STATUSES = Object.freeze([
  'ok',
  'partial',
  'empty',
  'unavailable',
  'needs_authorization',
  'running',
  'failed',
  'unknown',
]);

export const ALLOWED_MCP_APP_SANDBOX_TOKENS = Object.freeze(['allow-scripts']);
export const FORBIDDEN_MCP_APP_SANDBOX_TOKENS = Object.freeze([
  'allow-same-origin',
  'allow-top-navigation',
  'allow-top-navigation-by-user-activation',
  'allow-popups',
  'allow-popups-to-escape-sandbox',
  'allow-modals',
  'allow-pointer-lock',
]);

export const BRIDGE_ERROR_TABLE = Object.freeze({
  E_BAD_MANIFEST: Object.freeze({
    code: 'E_BAD_MANIFEST',
    rpc_code: -32001,
    retryable: false,
    category: 'validation',
    default_message: 'MCP Apps bridge payload or descriptor is malformed.',
  }),
  E_UNSUPPORTED: Object.freeze({
    code: 'E_UNSUPPORTED',
    rpc_code: -32002,
    retryable: false,
    category: 'compatibility',
    default_message: 'Requested MCP Apps capability or protocol version is unsupported.',
  }),
  E_STALE_GENERATION: Object.freeze({
    code: 'E_STALE_GENERATION',
    rpc_code: -32004,
    retryable: false,
    category: 'concurrency',
    default_message: 'MCP Apps bridge generation does not match active scope.',
  }),
  E_GRANT_DENIED: Object.freeze({
    code: 'E_GRANT_DENIED',
    rpc_code: -32005,
    retryable: false,
    category: 'authority',
    default_message: 'Current host authority or valid bridge scope is required.',
  }),
  E_GRANT_REVOKED: Object.freeze({
    code: 'E_GRANT_REVOKED',
    rpc_code: -32006,
    retryable: false,
    category: 'authority',
    default_message: 'MCP Apps bridge session or capability grant has been revoked.',
  }),
  E_AUTH_REQUIRED: Object.freeze({
    code: 'E_AUTH_REQUIRED',
    rpc_code: -32007,
    retryable: false,
    category: 'auth',
    default_message: 'Authentication is required before invoking this plugin action.',
  }),
  E_AUTH_EXPIRED: Object.freeze({
    code: 'E_AUTH_EXPIRED',
    rpc_code: -32008,
    retryable: false,
    category: 'auth',
    default_message: 'Authentication lease has expired.',
  }),
  E_DEADLINE: Object.freeze({
    code: 'E_DEADLINE',
    rpc_code: -32011,
    retryable: true,
    category: 'timeout',
    default_message: 'Brokered MCP Apps action exceeded its bounded deadline.',
  }),
  E_CANCELLED: Object.freeze({
    code: 'E_CANCELLED',
    rpc_code: -32012,
    retryable: false,
    category: 'cancellation',
    default_message: 'Brokered MCP Apps action was cancelled.',
  }),
  E_TRANSPORT_FAILURE: Object.freeze({
    code: 'E_TRANSPORT_FAILURE',
    rpc_code: -32013,
    retryable: true,
    category: 'transport',
    default_message: 'Host MCP Apps broker transport failed.',
  }),
  E_UNKNOWN_SIDE_EFFECT: Object.freeze({
    code: 'E_UNKNOWN_SIDE_EFFECT',
    rpc_code: -32014,
    retryable: false,
    category: 'reconciliation',
    default_message: 'Remote tool outcome is unknown and requires reconciliation.',
  }),
});

const MCP_APP_METHOD_SET = new Set(MCP_APP_BRIDGE_METHODS);
const INBOUND_GUEST_METHOD_SET = new Set(INBOUND_GUEST_METHODS);
const CAPABILITY_STATUS_SET = new Set(CAPABILITY_STATUSES);
const ALLOWED_SB_SET = new Set(ALLOWED_MCP_APP_SANDBOX_TOKENS);
const FORBIDDEN_SB_SET = new Set(FORBIDDEN_MCP_APP_SANDBOX_TOKENS);
const FORBIDDEN_PROTO_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

export const SECRET_FIELD_NAMES = new Set([
  'password', 'passwd', 'pwd', 'secret', 'otp', 'totp', 'passcode',
  'token', 'access_token', 'refresh_token', 'id_token', 'session_token',
  'bearer', 'cookie', 'cookies', 'set_cookie', 'authorization',
  'auth_header', 'card_number', 'cvv', 'cvc', 'pan', 'pin',
  'credential', 'credentials', 'api_key', 'apikey', 'private_key',
  'client_secret', 'raw_secret', 'raw_token', 'secret_value',
]);

export const PLUGIN_HOST_BINDING_FIELDS = new Set([
  'owner', 'owner_id', 'owner_ref', 'chat', 'chat_id',
  'task_ref', 'credential_ref', 'budget', 'permissions', 'permission',
  'account_ref', 'request_key', 'authorization', 'auth_scope', 'paid_budget',
  'binding_ref', 'profile', 'role', '_meta',
  'principal', 'account', 'task_scope', 'generation',
  'installation_id', 'session_token', 'host_identity',
  'raw_provider_id', 'raw_server_id', 'raw_tool_name',
  'grant_id', 'plugin_version',
]);

export const HIDDEN_REASONING_KEYS = new Set([
  'reasoning_content',
  'raw_reasoning',
  'cot',
  'chain_of_thought',
  'chain_of_thought_raw',
  'internal_monologue',
  'internal_reasoning',
  'hidden_reasoning',
  'thought_signature',
  'thinking_raw',
]);

const FORBIDDEN_PRIVILEGED_METHOD_PREFIXES = [
  'core/',
  'core.',
  'assisthub_core',
  'host/',
  'authority/',
  'credential/',
  'credentials/',
  'admin/',
  'os/',
  'shell/',
  'system/',
  'store/',
  'db/',
  'eval',
  'exec',
];

const DIRECT_FORBIDDEN_RPC_METHODS = new Set([
  'tools/call',
  'tools/list',
  'resources/read',
  'resources/list',
  'prompts/get',
  'prompts/list',
  'core/command',
  'sampling/createMessage',
  'roots/list',
  'ui/open-link',
  'ui/message',
]);

const SECRET_LITERAL_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
  /\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|id_token|session_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&"',;]+)/gi,
  /\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b/g,
  /-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g,
  /(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi,
];

const PLUGIN_ID_RE = /^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?)*$/;
const RAW_CAPABILITY_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const REQUEST_ID_RE = /^[A-Za-z0-9._:-]{1,128}$/;
const BRIDGE_TOKEN_RE = /^[A-Za-z0-9_-]{32,128}$/;
const UI_RESOURCE_URI_RE = /^ui:\/\/([a-zA-Z0-9._-]+)(\/[^\s\x00-\x1f\x7f]*)?$/;
const MCP_APPS_MIME_RE = /^text\/html\s*;\s*profile\s*=\s*"?mcp-app"?$/i;
const BRIDGE_RAW_HOST_PATH_RE = /^(?:file:\/\/\/?|~\/|[A-Za-z]:\\|\\\\[^\\]+\\|\/(?:Users|home|etc|var|private|tmp|opt|usr|System|Library|Volumes|root|mnt|srv|proc)\/)/i;

// Confined MCP Apps allow `parent.postMessage` ONLY for the `v17p-mcp-app/1` envelope,
// while still blocking external network, nested embeds, and direct host escape APIs.
const CONFINED_FORBIDDEN_NET_RE = /(?:<script\b[^>]*\bsrc\s*=|<link\b[^>]*\bhref\s*=\s*["']?\s*(?:https?:|\/\/)|<iframe\b|<object\b|<embed\b|<form\b[^>]*\baction\s*=|\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b|\bEventSource\b|\bnavigator\.sendBeacon\b|@import\s+url\(\s*["']?(?:https?:|\/\/))/i;
const CONFINED_FORBIDDEN_HOST_ESCAPE_RE = /(?:\bparent\.document\b|\bwindow\.parent\.document\b|\btop\.document\b|\btop\.location\b|\bwindow\.opener\b|\bwebkit\.messageHandlers\b|\bipcRenderer\b|\b__TAURI__\b|\bchrome\.runtime\b)/i;

const e = escapeHTML;
const tr = (doc, zh, en) => (language(doc) === 'en' ? en : zh);

export class McpAppBridgeError extends Error {
  constructor(code, message = null, { path = null, details = null } = {}) {
    const entry = Object.prototype.hasOwnProperty.call(BRIDGE_ERROR_TABLE, code)
      ? BRIDGE_ERROR_TABLE[code]
      : BRIDGE_ERROR_TABLE.E_BAD_MANIFEST;
    const resolvedCode = Object.prototype.hasOwnProperty.call(BRIDGE_ERROR_TABLE, code)
      ? code
      : 'E_BAD_MANIFEST';
    const safeMsg = (message ? sanitizeBridgeMessage(String(message)) : '') || entry.default_message;
    const safePath = path ? sanitizeBridgeMessage(String(path), { maxLen: 128 }) : null;
    super(`${resolvedCode}${safePath ? ` (${safePath})` : ''}: ${safeMsg}`);
    this.name = 'McpAppBridgeError';
    this.code = resolvedCode;
    this.rpc_code = entry.rpc_code;
    this.retryable = entry.retryable;
    this.category = entry.category;
    this.safeMessage = safeMsg;
    this.path = safePath;
    this.details = details && typeof details === 'object' && !Array.isArray(details)
      ? redactBridgeValue(details)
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

export function containsSecretLiteral(value) {
  if (typeof value !== 'string' || !value) return false;
  return SECRET_LITERAL_PATTERNS.some(re => {
    re.lastIndex = 0;
    return re.test(value);
  });
}

export function sanitizeBridgeMessage(message, { maxLen = 256 } = {}) {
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

export function redactBridgeValue(
  value,
  {
    dropKeys = SECRET_FIELD_NAMES,
    stripHostBindings = false,
    stripHiddenReasoning = true,
  } = {},
) {
  if (typeof value === 'string') {
    if (BRIDGE_RAW_HOST_PATH_RE.test(value.trim()) || isRawHostPath(value)) {
      return '[REDACTED_PATH]';
    }
    return sanitizeBridgeMessage(value, { maxLen: 4096 });
  }
  if (value === null || value === undefined || typeof value !== 'object') return value;
  if (Array.isArray(value)) {
    return value.map(item =>
      redactBridgeValue(item, { dropKeys, stripHostBindings, stripHiddenReasoning }),
    );
  }
  const cleaned = {};
  for (const [k, v] of Object.entries(value)) {
    const lower = k.toLowerCase();
    if (FORBIDDEN_PROTO_KEYS.has(k)) continue;
    if (dropKeys.has(lower)) continue;
    if (stripHiddenReasoning && HIDDEN_REASONING_KEYS.has(lower)) continue;
    if (stripHostBindings && PLUGIN_HOST_BINDING_FIELDS.has(k)) continue;
    cleaned[k] = redactBridgeValue(v, { dropKeys, stripHostBindings, stripHiddenReasoning });
  }
  return cleaned;
}

function hasPathTraversal(value) {
  if (typeof value !== 'string') return true;
  if (value.includes('\x00') || value.includes('\\')) return true;
  return value.split('/').some(part => part === '..');
}

function deepFreeze(value) {
  if (value === null || typeof value !== 'object') return value;
  if (Array.isArray(value)) return Object.freeze(value.map(deepFreeze));
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    out[k] = deepFreeze(v);
  }
  return Object.freeze(out);
}

function requireCond(condition, code, message, opts = {}) {
  if (!condition) throw new McpAppBridgeError(code, message, opts);
}

function requireObject(value, path = '$', code = 'E_BAD_MANIFEST') {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new McpAppBridgeError(code, 'Expected a JSON object', { path });
  }
  for (const k of Object.keys(value)) {
    if (FORBIDDEN_PROTO_KEYS.has(k)) {
      throw new McpAppBridgeError(code, `Forbidden key ${JSON.stringify(k)}`, { path: `${path}.${k}` });
    }
  }
  return value;
}

function requireNonblankStr(value, path, { code = 'E_BAD_MANIFEST', maxLen = 4096 } = {}) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new McpAppBridgeError(code, 'Expected a non-empty string', { path });
  }
  if (value.length > maxLen) {
    throw new McpAppBridgeError(code, `String exceeds max length ${maxLen}`, { path });
  }
  if (value.includes('\x00')) {
    throw new McpAppBridgeError(code, 'String must not contain NUL bytes', { path });
  }
  return value;
}

function requireInt(value, path, { code = 'E_BAD_MANIFEST', minValue = null, maxValue = null } = {}) {
  if (typeof value !== 'number' || !Number.isInteger(value) || !Number.isSafeInteger(value)) {
    throw new McpAppBridgeError(code, 'Expected an integer', { path });
  }
  if (minValue !== null && value < minValue) {
    throw new McpAppBridgeError(code, `Integer must be >= ${minValue}`, { path });
  }
  if (maxValue !== null && value > maxValue) {
    throw new McpAppBridgeError(code, `Integer must be <= ${maxValue}`, { path });
  }
  return value;
}

function checkJsonValue(value, path = '$', { code = 'E_BAD_MANIFEST', maxDepth = 32 } = {}) {
  if (maxDepth < 0) {
    throw new McpAppBridgeError(code, 'JSON nesting exceeds maximum depth', { path });
  }
  if (value === null || typeof value === 'boolean') return;
  if (typeof value === 'string') {
    if (value.includes('\x00')) {
      throw new McpAppBridgeError(code, 'String must not contain NUL bytes', { path });
    }
    return;
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      throw new McpAppBridgeError(code, 'JSON number must be finite', { path });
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
        throw new McpAppBridgeError(code, `Forbidden key ${JSON.stringify(k)}`, { path: `${path}.${k}` });
      }
      checkJsonValue(v, `${path}.${k}`, { code, maxDepth: maxDepth - 1 });
    }
    return;
  }
  throw new McpAppBridgeError(code, 'Value is not JSON-compatible', { path });
}

function assertNoSecretsOrHostBindings(value, path) {
  if (typeof value === 'string') {
    if (containsSecretLiteral(value)) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        'Host secrets or credentials are strictly forbidden in MCP Apps bridge payloads',
        { path },
      );
    }
    if (BRIDGE_RAW_HOST_PATH_RE.test(value.trim()) || isRawHostPath(value)) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        'Raw host filesystem paths are forbidden in MCP Apps bridge payloads',
        { path },
      );
    }
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((item, idx) => assertNoSecretsOrHostBindings(item, `${path}[${idx}]`));
    return;
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (SECRET_FIELD_NAMES.has(k.toLowerCase()) || PLUGIN_HOST_BINDING_FIELDS.has(k)) {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          `Host secret or authority binding field ${JSON.stringify(k)} is forbidden in MCP Apps bridge`,
          { path: `${path}.${k}` },
        );
      }
      assertNoSecretsOrHostBindings(v, `${path}.${k}`);
    }
  }
}

function isForbiddenPrivilegedMethod(method) {
  const lower = String(method || '').trim().toLowerCase();
  if (DIRECT_FORBIDDEN_RPC_METHODS.has(method) || DIRECT_FORBIDDEN_RPC_METHODS.has(lower)) {
    return true;
  }
  return FORBIDDEN_PRIVILEGED_METHOD_PREFIXES.some(prefix => lower.startsWith(prefix))
    || lower.includes('core_socket');
}

/**
 * Generate a fresh per-mount cryptographic random `bridge_token` using Web Crypto
 * (`globalThis.crypto.getRandomValues`, supported natively in WKWebView, Node >=20, and Bun).
 */
export function generateBridgeToken() {
  const cryptoObj = globalThis.crypto;
  if (!cryptoObj || typeof cryptoObj.getRandomValues !== 'function') {
    throw new McpAppBridgeError('E_UNSUPPORTED', 'Cryptographic RNG unavailable for MCP Apps bridge token');
  }
  const bytes = new Uint8Array(32);
  cryptoObj.getRandomValues(bytes);
  let hex = '';
  for (let i = 0; i < bytes.length; i += 1) {
    hex += bytes[i].toString(16).padStart(2, '0');
  }
  return `mcpb_${hex}`;
}

/**
 * Constant-time string comparison for `bridge_token` verification.
 */
export function constantTimeEqualStr(expected, provided) {
  if (typeof expected !== 'string' || typeof provided !== 'string') return false;
  if (!expected || expected.length !== provided.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i += 1) {
    diff |= expected.charCodeAt(i) ^ provided.charCodeAt(i);
  }
  return diff === 0;
}

/**
 * Validate the bound bridge scope `(session_id, run_id, plugin_id, server_id, tool_name, generation)`.
 */
export function validateMcpAppScope(rawScope = {}) {
  const obj = requireObject(rawScope, '$.scope');
  const sessionId = requireNonblankStr(obj.session_id, '$.scope.session_id', { maxLen: 128 });
  const runId = requireNonblankStr(obj.run_id, '$.scope.run_id', { maxLen: 128 });
  const pluginId = requireNonblankStr(obj.plugin_id, '$.scope.plugin_id', { maxLen: 128 });
  requireCond(
    !hasPathTraversal(pluginId) && PLUGIN_ID_RE.test(pluginId),
    'E_BAD_MANIFEST',
    'Invalid plugin_id in bridge scope',
    { path: '$.scope.plugin_id' },
  );
  const serverId = requireNonblankStr(obj.server_id, '$.scope.server_id', { maxLen: 128 });
  requireCond(
    RAW_CAPABILITY_NAME_RE.test(serverId) && !hasPathTraversal(serverId),
    'E_BAD_MANIFEST',
    'Invalid server_id in bridge scope',
    { path: '$.scope.server_id' },
  );
  const toolName = requireNonblankStr(obj.tool_name, '$.scope.tool_name', { maxLen: 128 });
  requireCond(
    RAW_CAPABILITY_NAME_RE.test(toolName) && !hasPathTraversal(toolName),
    'E_BAD_MANIFEST',
    'Invalid tool_name in bridge scope',
    { path: '$.scope.tool_name' },
  );
  const generation = requireInt(obj.generation, '$.scope.generation', { minValue: 1 });

  const out = {
    session_id: sessionId,
    run_id: runId,
    plugin_id: pluginId,
    server_id: serverId,
    tool_name: toolName,
    generation,
  };
  if (obj.version !== undefined && obj.version !== null) {
    out.version = requireNonblankStr(obj.version, '$.scope.version', { maxLen: 128 });
  }
  if (obj.activity_id !== undefined && obj.activity_id !== null) {
    out.activity_id = requireNonblankStr(obj.activity_id, '$.scope.activity_id', { maxLen: 128 });
  }
  if (obj.resource_uri !== undefined && obj.resource_uri !== null) {
    const uri = requireNonblankStr(obj.resource_uri, '$.scope.resource_uri', { maxLen: 512 });
    requireCond(
      !hasPathTraversal(uri) && UI_RESOURCE_URI_RE.test(uri),
      'E_BAD_MANIFEST',
      'Invalid ui:// resource_uri in bridge scope',
      { path: '$.scope.resource_uri' },
    );
    out.resource_uri = uri;
  }
  if (Array.isArray(obj.allowed_actions)) {
    out.allowed_actions = obj.allowed_actions.map((act, idx) => {
      const a = requireNonblankStr(act, `$.scope.allowed_actions[${idx}]`, { maxLen: 128 });
      requireCond(RAW_CAPABILITY_NAME_RE.test(a), 'E_BAD_MANIFEST', 'Invalid allowed action id');
      return a;
    });
  }
  return deepFreeze(out);
}

/**
 * Browser-safe 1-to-1 mirror of W02 `validateMcpAppBridgeMessage` (`runtime/plugin-host/contracts/events.mjs`).
 */
export function validateMcpAppBridgeMessage(payload, { expectedScope = null, disposed = false } = {}) {
  if (disposed) {
    throw new McpAppBridgeError(
      'E_GRANT_REVOKED',
      'MCP Apps bridge has been disposed and no longer accepts messages',
      { path: '$' },
    );
  }
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');

  const allowed = new Set([
    'jsonrpc',
    'protocol_version',
    'id',
    'method',
    'server_id',
    'tool_name',
    'session_id',
    'run_id',
    'generation',
    'sandbox',
    'resource_uri',
    'params',
  ]);
  const unknown = Object.keys(obj).filter(k => !allowed.has(k));
  if (unknown.length > 0) {
    throw new McpAppBridgeError(
      'E_BAD_MANIFEST',
      `Unknown MCP Apps bridge fields: ${unknown.sort().join(', ')}`,
      { path: '$' },
    );
  }

  requireCond(obj.jsonrpc === '2.0', 'E_BAD_MANIFEST', "jsonrpc must be '2.0'", { path: '$.jsonrpc' });
  requireCond(
    obj.protocol_version === MCP_APP_PROTOCOL_VERSION,
    'E_UNSUPPORTED',
    `MCP Apps bridge protocol_version must be ${JSON.stringify(MCP_APP_PROTOCOL_VERSION)}`,
    { path: '$.protocol_version' },
  );

  const method = requireNonblankStr(obj.method, '$.method', { maxLen: 64 });
  if (isForbiddenPrivilegedMethod(method)) {
    throw new McpAppBridgeError(
      'E_GRANT_DENIED',
      `Direct unbrokered RPC method ${JSON.stringify(method)} is forbidden on MCP Apps bridge`,
      { path: '$.method' },
    );
  }
  if (!MCP_APP_METHOD_SET.has(method)) {
    throw new McpAppBridgeError(
      'E_UNSUPPORTED',
      `Unsupported MCP Apps bridge method ${JSON.stringify(method)}`,
      { path: '$.method' },
    );
  }

  if (method !== 'ui/dispose') {
    const id = requireNonblankStr(obj.id, '$.id', { maxLen: 128 });
    requireCond(REQUEST_ID_RE.test(id), 'E_BAD_MANIFEST', 'Invalid bridge message id', { path: '$.id' });
  } else if (obj.id !== undefined && obj.id !== null) {
    const id = requireNonblankStr(obj.id, '$.id', { maxLen: 128 });
    requireCond(REQUEST_ID_RE.test(id), 'E_BAD_MANIFEST', 'Invalid bridge message id', { path: '$.id' });
  }

  const serverId = requireNonblankStr(obj.server_id, '$.server_id', { maxLen: 128 });
  requireCond(RAW_CAPABILITY_NAME_RE.test(serverId), 'E_BAD_MANIFEST', 'Invalid server_id', { path: '$.server_id' });
  const toolName = requireNonblankStr(obj.tool_name, '$.tool_name', { maxLen: 128 });
  requireCond(RAW_CAPABILITY_NAME_RE.test(toolName), 'E_BAD_MANIFEST', 'Invalid tool_name', { path: '$.tool_name' });
  const sessionId = requireNonblankStr(obj.session_id, '$.session_id', { maxLen: 128 });
  const runId = requireNonblankStr(obj.run_id, '$.run_id', { maxLen: 128 });
  const generation = requireInt(obj.generation, '$.generation', { minValue: 1 });

  const params = requireObject(obj.params ?? {}, '$.params');
  assertNoSecretsOrHostBindings(params, '$.params');

  if (obj.sandbox !== undefined && obj.sandbox !== null) {
    const sb = requireNonblankStr(obj.sandbox, '$.sandbox', { maxLen: 128 });
    const tokens = sb.split(/\s+/).map(t => t.trim().toLowerCase()).filter(Boolean);
    requireCond(tokens.length > 0, 'E_BAD_MANIFEST', 'sandbox must not be empty', { path: '$.sandbox' });
    for (const tok of tokens) {
      if (FORBIDDEN_SB_SET.has(tok)) {
        throw new McpAppBridgeError('E_GRANT_DENIED', `Forbidden iframe sandbox token ${JSON.stringify(tok)}`, { path: '$.sandbox' });
      }
      if (!ALLOWED_SB_SET.has(tok)) {
        throw new McpAppBridgeError('E_UNSUPPORTED', `Unsupported iframe sandbox token ${JSON.stringify(tok)}`, { path: '$.sandbox' });
      }
    }
  }

  if (method === 'ui/initialize') {
    requireCond(obj.sandbox === 'allow-scripts', 'E_GRANT_DENIED', "ui/initialize requires sandbox='allow-scripts'", { path: '$.sandbox' });
    const uri = requireNonblankStr(obj.resource_uri, '$.resource_uri', { maxLen: 512 });
    requireCond(!hasPathTraversal(uri) && UI_RESOURCE_URI_RE.test(uri), 'E_BAD_MANIFEST', 'ui/initialize requires a safe ui:// resource_uri', { path: '$.resource_uri' });
  } else if (obj.resource_uri !== undefined && obj.resource_uri !== null) {
    const uri = requireNonblankStr(obj.resource_uri, '$.resource_uri', { maxLen: 512 });
    requireCond(!hasPathTraversal(uri) && UI_RESOURCE_URI_RE.test(uri), 'E_BAD_MANIFEST', 'resource_uri must be a safe ui:// URI', { path: '$.resource_uri' });
  }

  if (method === 'ui/action') {
    const actionId = requireNonblankStr(params.action_id, '$.params.action_id', { maxLen: 128 });
    if (hasPathTraversal(actionId) || isForbiddenPrivilegedMethod(actionId)) {
      throw new McpAppBridgeError('E_GRANT_DENIED', `Forbidden action_id ${JSON.stringify(actionId)}`, { path: '$.params.action_id' });
    }
    requireCond(RAW_CAPABILITY_NAME_RE.test(actionId), 'E_BAD_MANIFEST', 'Invalid action_id format', { path: '$.params.action_id' });
  } else if (method === 'ui/tool_result') {
    requireCond(
      typeof params.status === 'string' && CAPABILITY_STATUS_SET.has(params.status),
      'E_BAD_MANIFEST',
      'ui/tool_result params.status must be a capability/v1 status',
      { path: '$.params.status' },
    );
  }

  if (expectedScope !== null) {
    if (generation !== expectedScope.generation) {
      throw new McpAppBridgeError(
        'E_STALE_GENERATION',
        'MCP Apps bridge message generation does not match active scope',
        { path: '$.generation' },
      );
    }
    if (
      serverId !== expectedScope.server_id ||
      toolName !== expectedScope.tool_name ||
      sessionId !== expectedScope.session_id ||
      runId !== expectedScope.run_id
    ) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        'MCP Apps bridge message scope mismatch (cross-session/run/server/tool denied)',
        { path: '$' },
      );
    }
    if (
      expectedScope.resource_uri &&
      obj.resource_uri !== undefined &&
      obj.resource_uri !== null &&
      obj.resource_uri !== expectedScope.resource_uri
    ) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        'MCP Apps bridge resource_uri does not match bound originating UI resource',
        { path: '$.resource_uri' },
      );
    }
    if (
      method === 'ui/action' &&
      Array.isArray(expectedScope.allowed_actions) &&
      expectedScope.allowed_actions.length > 0 &&
      !expectedScope.allowed_actions.includes(params.action_id)
    ) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        `Action ${JSON.stringify(params.action_id)} is not granted for this MCP App`,
        { path: '$.params.action_id' },
      );
    }
  }

  const out = {
    jsonrpc: '2.0',
    protocol_version: MCP_APP_PROTOCOL_VERSION,
    method,
    server_id: serverId,
    tool_name: toolName,
    session_id: sessionId,
    run_id: runId,
    generation,
    params,
  };
  if (obj.id !== undefined && obj.id !== null) out.id = obj.id;
  if (obj.sandbox !== undefined && obj.sandbox !== null) out.sandbox = obj.sandbox;
  if (obj.resource_uri !== undefined && obj.resource_uri !== null) out.resource_uri = obj.resource_uri;
  return deepFreeze(out);
}

function extractDescriptorMeta(descriptor = {}) {
  const meta = descriptor?._meta && typeof descriptor._meta === 'object' ? descriptor._meta : {};
  const uiObj = meta.ui && typeof meta.ui === 'object' ? meta.ui : {};
  const resource = descriptor?.resource && typeof descriptor.resource === 'object' ? descriptor.resource : descriptor;
  const legacyUri = typeof meta['ui/resourceUri'] === 'string' ? meta['ui/resourceUri'].trim() : '';
  const resourceUri = typeof uiObj.resourceUri === 'string'
    ? uiObj.resourceUri.trim()
    : typeof descriptor?.resourceUri === 'string'
      ? descriptor.resourceUri.trim()
      : typeof descriptor?.resource_uri === 'string'
        ? descriptor.resource_uri.trim()
        : typeof resource?.uri === 'string'
          ? resource.uri.trim()
          : legacyUri;
  const permissions = uiObj.permissions && typeof uiObj.permissions === 'object'
    ? uiObj.permissions
    : descriptor?.permissions && typeof descriptor.permissions === 'object'
      ? descriptor.permissions
      : null;
  const csp = uiObj.csp && typeof uiObj.csp === 'object'
    ? uiObj.csp
    : descriptor?.csp && typeof descriptor.csp === 'object'
      ? descriptor.csp
      : null;
  const mimeType = String(resource?.mimeType || resource?.mime_type || descriptor?.mimeType || descriptor?.mime_type || '').trim();
  const html = typeof resource?.text === 'string'
    ? resource.text
    : typeof descriptor?.html === 'string'
      ? descriptor.html
      : '';
  const css = typeof resource?.css === 'string' ? resource.css : (typeof descriptor?.css === 'string' ? descriptor.css : '');
  const js = typeof resource?.js === 'string' ? resource.js : (typeof descriptor?.js === 'string' ? descriptor.js : '');
  const sandbox = typeof descriptor?.sandbox === 'string'
    ? descriptor.sandbox.trim()
    : typeof uiObj.sandbox === 'string'
      ? uiObj.sandbox.trim()
      : 'allow-scripts';
  return { resourceUri, permissions, csp, mimeType, html, css, js, sandbox };
}

/**
 * Assess an MCP App resource descriptor:
 * - When `bridgeGranted !== true`, preserves exact V17 W06 `assessMcpAppResource` static assessment!
 * - When `bridgeGranted === true` with a valid scope, evaluates eligibility for confined `v17p-mcp-app/1` mounting.
 */
export function assessConfinedMcpApp(descriptor = {}, { bridgeGranted = false, scope = null } = {}) {
  if (!bridgeGranted) {
    return assessMcpAppResource(descriptor);
  }
  if (!descriptor || typeof descriptor !== 'object' || Array.isArray(descriptor)) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'INVALID_DESCRIPTOR',
      reason_code: 'INVALID_DESCRIPTOR',
      reasons: ['descriptor_not_object'],
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  let validatedScope;
  try {
    validatedScope = validateMcpAppScope(scope || {});
  } catch (err) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SCOPE_POLICY',
      reason_code: err instanceof McpAppBridgeError ? err.code : 'INVALID_BRIDGE_SCOPE',
      reasons: ['invalid_or_missing_bridge_scope'],
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  const { resourceUri, permissions, csp, mimeType, html, css, js, sandbox } = extractDescriptorMeta(descriptor);
  const effectiveUri = resourceUri || validatedScope.resource_uri || '';

  if (
    isRawHostPath(effectiveUri) ||
    BRIDGE_RAW_HOST_PATH_RE.test(effectiveUri) ||
    isRawHostPath(descriptor?.url)
  ) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: 'RAW_HOST_PATH_FORBIDDEN',
      reasons: ['raw_host_path_forbidden'],
      resource_uri: null,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  const reasons = [];
  if (!effectiveUri || hasPathTraversal(effectiveUri) || !UI_RESOURCE_URI_RE.test(effectiveUri)) {
    reasons.push('invalid_or_missing_ui_resource_uri');
  } else if (validatedScope.resource_uri && effectiveUri !== validatedScope.resource_uri) {
    reasons.push('resource_uri_scope_mismatch');
  }

  const sbTokens = String(sandbox || 'allow-scripts').split(/\s+/).map(t => t.trim().toLowerCase()).filter(Boolean);
  if (!sbTokens.length) {
    reasons.push('empty_sandbox_policy');
  } else {
    for (const tok of sbTokens) {
      if (FORBIDDEN_SB_SET.has(tok)) reasons.push(`forbidden_sandbox:${tok}`);
      else if (!ALLOWED_SB_SET.has(tok)) reasons.push(`unsupported_sandbox:${tok}`);
    }
  }

  if (descriptor?.protocol_version && descriptor.protocol_version !== MCP_APP_PROTOCOL_VERSION) {
    reasons.push(`unsupported_protocol:${descriptor.protocol_version}`);
  }
  if (permissions && Object.keys(permissions).some(k => Boolean(permissions[k]))) {
    reasons.push(`elevated_permissions:${Object.keys(permissions).filter(k => permissions[k]).join(',')}`);
  }
  if (
    csp && (
      (Array.isArray(csp.connectDomains) && csp.connectDomains.length > 0) ||
      (Array.isArray(csp.resourceDomains) && csp.resourceDomains.length > 0) ||
      (Array.isArray(csp.frameDomains) && csp.frameDomains.length > 0)
    )
  ) {
    reasons.push('external_csp_domains_requested');
  }
  if (mimeType && !MCP_APPS_MIME_RE.test(mimeType) && !/^text\/html\b/i.test(mimeType)) {
    reasons.push(`unsupported_mime:${mimeType}`);
  }

  if (reasons.length > 0) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: reasons.some(r => r.startsWith('unsupported_')) ? 'UNSUPPORTED_MCP_APP' : 'BLOCKED_BY_SANDBOX_POLICY',
      reasons,
      resource_uri: UI_RESOURCE_URI_RE.test(effectiveUri) ? effectiveUri : null,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  const combinedSource = `${html}\n${css}\n${js}`;
  if (!html.trim()) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'UNVERIFIED_MCP_RESOURCE',
      reason_code: 'MISSING_RESOURCE_CONTENT',
      reasons: ['ui_resource_content_unavailable'],
      resource_uri: effectiveUri,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  if (CONFINED_FORBIDDEN_NET_RE.test(combinedSource)) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: 'EXTERNAL_NETWORK_FORBIDDEN',
      reasons: ['external_network_or_embed_forbidden'],
      resource_uri: effectiveUri,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  if (CONFINED_FORBIDDEN_HOST_ESCAPE_RE.test(combinedSource)) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: 'HOST_ESCAPE_FORBIDDEN',
      reasons: ['host_dom_or_native_escape_attempt'],
      resource_uri: effectiveUri,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  if (containsSecretLiteral(combinedSource)) {
    return {
      compatible: false,
      target: 'degraded_summary',
      status: 'BLOCKED_BY_SANDBOX_POLICY',
      reason_code: 'EMBEDDED_SECRET_FORBIDDEN',
      reasons: ['embedded_secret_literal_detected'],
      resource_uri: effectiveUri,
      authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
      bridge_protocol: MCP_APP_PROTOCOL_VERSION,
    };
  }

  return {
    compatible: true,
    target: 'confined_mcp_app_bridge',
    status: 'CONFINED_BRIDGE_ELIGIBLE',
    reason_code: 'OK',
    reasons: [],
    resource_uri: effectiveUri,
    mime_type: mimeType || 'text/html;profile=mcp-app',
    sandbox: 'allow-scripts',
    scope: validatedScope,
    authoritative_protocol: AUTHORITATIVE_UI_PROTOCOL,
    bridge_protocol: MCP_APP_PROTOCOL_VERSION,
  };
}

function sanitizeInlineStyle(css) {
  return String(css || '').replace(/<\/style/gi, '<\\/style');
}

function sanitizeInlineScript(js) {
  return String(js || '').replace(/<\/script/gi, '<\\/script');
}

function extractHtmlParts(rawHtml) {
  const cleaned = String(rawHtml || '').replace(
    /<meta\b[^>]*http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/gi,
    '',
  );
  const headStyles = [];
  const headMatch = cleaned.match(/<head\b[^>]*>([\s\S]*?)<\/head>/i);
  if (headMatch) {
    for (const m of headMatch[1].matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) {
      headStyles.push(m[1]);
    }
  }
  const bodyMatch = cleaned.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  return {
    bodyHtml: bodyMatch ? bodyMatch[1] : cleaned,
    headCss: headStyles.join('\n'),
  };
}

/**
 * Build a strictly confined `srcdoc` for an `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">`.
 * Injects ZERO host cookies, ZERO auth/session tokens, ZERO HostIdentity fields, and ZERO host DOM APIs.
 * Closes over the random per-mount `bridgeToken` inside a private IIFE for `window.mimiMcpApp`.
 */
export function buildConfinedMcpAppSrcdoc({
  html = '',
  css = '',
  js = '',
  scope,
  bridgeToken,
  resourceUri,
  doc = globalThis.document,
} = {}) {
  const validatedScope = validateMcpAppScope(scope);
  requireCond(
    typeof bridgeToken === 'string' && BRIDGE_TOKEN_RE.test(bridgeToken),
    'E_GRANT_DENIED',
    'Valid per-mount bridgeToken is required to build confined srcdoc',
  );
  const uri = requireNonblankStr(resourceUri || validatedScope.resource_uri, '$.resource_uri', { maxLen: 512 });
  requireCond(!hasPathTraversal(uri) && UI_RESOURCE_URI_RE.test(uri), 'E_BAD_MANIFEST', 'Invalid ui:// resource_uri');

  const cs = typeof getComputedStyle === 'function' && doc?.documentElement
    ? getComputedStyle(doc.documentElement)
    : { getPropertyValue: () => '' };
  const theme = doc?.documentElement?.dataset?.theme === 'dark' ? 'dark' : 'light';
  const vars = ['--ink', '--ink-2', '--ink-3', '--sheet', '--mist', '--mist-2', '--line', '--font', '--ok', '--bad']
    .map(v => `${v}:${cs.getPropertyValue(v)}`)
    .join(';');

  const { bodyHtml, headCss } = extractHtmlParts(html);
  const combinedCss = [headCss, css].filter(Boolean).join('\n');

  const bootstrapPayload = JSON.stringify({
    protocol_version: MCP_APP_PROTOCOL_VERSION,
    resource_uri: uri,
    server_id: validatedScope.server_id,
    tool_name: validatedScope.tool_name,
    session_id: validatedScope.session_id,
    run_id: validatedScope.run_id,
    generation: validatedScope.generation,
    bridge_token: bridgeToken,
    theme,
  }).replace(/</g, '\\u003c');

  const guestShim =
    `(function(){` +
    `const cfg=${bootstrapPayload};` +
    `let seq=0,disposed=false;` +
    `const pending=new Map(),resultHandlers=new Set(),teardownHandlers=new Set();` +
    `function nextId(p){seq+=1;return p+'-'+seq;}` +
    `function post(method,params,extra){` +
    `if(disposed)return Promise.reject(new Error('E_GRANT_REVOKED'));` +
    `const id=method==='ui/dispose'?undefined:nextId('ui-req');` +
    `const msg=Object.assign({jsonrpc:'2.0',protocol_version:cfg.protocol_version,method:method,` +
    `server_id:cfg.server_id,tool_name:cfg.tool_name,session_id:cfg.session_id,run_id:cfg.run_id,` +
    `generation:cfg.generation,resource_uri:cfg.resource_uri,` +
    `params:Object.assign({},params||{},{bridge_token:cfg.bridge_token})},extra||{});` +
    `if(id)msg.id=id;` +
    `parent.postMessage(msg,'*');` +
    `if(method!=='ui/action')return Promise.resolve(method==='ui/initialize'?{initialized:true,theme:cfg.theme}:{disposed:true});` +
    `return new Promise((resolve,reject)=>pending.set(id,{resolve,reject}));` +
    `}` +
    `window.addEventListener('message',function(ev){` +
    `const d=ev&&ev.data;if(!d||d.jsonrpc!=='2.0'||d.protocol_version!==cfg.protocol_version)return;` +
    `if(d.session_id!==cfg.session_id||d.run_id!==cfg.run_id||d.generation!==cfg.generation)return;` +
    `if(d.method==='ui/tool_result'){` +
    `if(d.id&&pending.has(d.id)){const p=pending.get(d.id);pending.delete(d.id);p.resolve(d.params);}` +
    `resultHandlers.forEach(fn=>{try{fn(d.params,d);}catch(_){}});` +
    `}else if(d.method==='ui/dispose'){` +
    `disposed=true;pending.forEach(p=>p.reject(new Error('E_GRANT_REVOKED')));pending.clear();` +
    `teardownHandlers.forEach(fn=>{try{fn(d.params||{});}catch(_){}});` +
    `}` +
    `});` +
    `window.mimiMcpApp=Object.freeze({` +
    `protocolVersion:cfg.protocol_version,` +
    `theme:cfg.theme,` +
    `initialize:function(info){return post('ui/initialize',{app_info:info||{}},{sandbox:'allow-scripts'});},` +
    `action:function(actionId,args){return post('ui/action',{action_id:String(actionId||cfg.tool_name),arguments:args||{}});},` +
    `dispose:function(reason){const p=post('ui/dispose',{reason:String(reason||'guest_dispose')});disposed=true;return p;},` +
    `onToolResult:function(fn){if(typeof fn==='function')resultHandlers.add(fn);return ()=>resultHandlers.delete(fn);},` +
    `onTeardown:function(fn){if(typeof fn==='function')teardownHandlers.add(fn);return ()=>teardownHandlers.delete(fn);}` +
    `});` +
    `if(typeof ResizeObserver!=='undefined'){new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement);}` +
    `})();`;

  return (
    `<!doctype html><html data-theme="${e(theme)}"><head><meta charset="utf-8">` +
    `<meta name="viewport" content="width=device-width, initial-scale=1.0">` +
    `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:">` +
    `<style>:root{${vars}}html,body{margin:0;padding:0;background:transparent;color:var(--ink,#070B0E);font-family:var(--font,system-ui,sans-serif);box-sizing:border-box}*,*::before,*::after{box-sizing:inherit}${sanitizeInlineStyle(combinedCss)}</style>` +
    `<style>@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}</style>` +
    `<script>${guestShim}<\/script>` +
    `</head><body>${bodyHtml}` +
    (js ? `<script>${sanitizeInlineScript(js)}<\/script>` : '') +
    `</body></html>`
  );
}

/**
 * Render an honest native GenUI degraded fallback card when an MCP App descriptor is unsupported or policy-blocked.
 * Produces ZERO `<iframe>` elements and never claims READY.
 */
export function renderMcpAppFallbackCard(descriptor = {}, assessment = null, ctx = {}) {
  const doc = ctx?.doc || ctx?.root?.ownerDocument || globalThis.document;
  const resolved = assessment || assessConfinedMcpApp(descriptor, { bridgeGranted: false });
  const title = String(descriptor?.title || descriptor?.name || descriptor?.tool_name || tr(doc, 'MCP 应用组件', 'MCP App View')).trim();
  const summary = typeof descriptor?.summary === 'string' && descriptor.summary.trim()
    ? descriptor.summary.trim()
    : typeof descriptor?.description === 'string' && descriptor.description.trim()
      ? descriptor.description.trim()
      : '';
  const safeUrl = isSafeHttpUrl(descriptor?.url) ? descriptor.url.trim() : null;
  const reasonCode = String(resolved?.reason_code || 'UNSUPPORTED_MCP_APP');
  const isPolicyBlocked = [
    'BLOCKED_BY_SANDBOX_POLICY',
    'RAW_HOST_PATH_FORBIDDEN',
    'EXTERNAL_NETWORK_FORBIDDEN',
    'HOST_ESCAPE_FORBIDDEN',
    'EMBEDDED_SECRET_FORBIDDEN',
  ].includes(reasonCode);

  const badgeText = isPolicyBlocked
    ? tr(doc, '沙箱策略拦截', 'Blocked by sandbox')
    : tr(doc, '已降级展示', 'Fallback summary');
  const noteText = isPolicyBlocked
    ? tr(
        doc,
        `该 MCP App 请求了被禁止的权限、外部网络或宿主访问（${reasonCode}），已按隔离策略拒绝挂载交互式视图。`,
        `This MCP App requested forbidden privileges, external network, or host access (${reasonCode}) and was blocked by confinement policy.`,
      )
    : tr(
        doc,
        `当前资源未满足受限交互桥接条件（${reasonCode}），已诚实降级为原生摘要卡片。`,
        `This resource is not eligible for the confined MCP Apps bridge (${reasonCode}); showing honest native fallback summary.`,
      );

  return (
    `<section class="gu-app-card is-summary-only plugin-app-fallback" data-gu-app data-plugin-app-fallback` +
    ` data-app-runnable="false" data-plugin-app-runnable="false" data-app-reason="${e(reasonCode)}" data-fallback-reason="${e(reasonCode)}">` +
    `<header class="gu-art-head">` +
    `<span class="gu-art-kind" data-category="app" aria-hidden="true">MCP APP</span>` +
    `<div class="gu-art-title-wrap">` +
    `<strong class="gu-art-name" title="${e(title)}">${e(title)}</strong>` +
    (resolved?.resource_uri && !isRawHostPath(resolved.resource_uri)
      ? `<div class="gu-art-meta"><span class="gu-art-chip gu-art-chip-mono">${e(resolved.resource_uri)}</span></div>`
      : '') +
    `</div>` +
    `<span class="gu-art-badge" data-tone="${isPolicyBlocked ? 'bad' : 'unverified'}" data-plugin-app-badge>${e(badgeText)}</span>` +
    `</header>` +
    `<p class="gu-art-note${isPolicyBlocked ? ' gu-art-error' : ''}" role="status" data-app-unsupported-note data-plugin-app-notice>${e(noteText)}</p>` +
    (summary ? `<p class="gu-art-summary">${e(summary)}</p>` : '') +
    (safeUrl
      ? `<div class="gu-art-actions"><a class="gu-art-btn" href="${e(safeUrl)}" target="_blank" rel="noopener noreferrer">${e(tr(doc, '查看来源说明', 'Open reference'))}</a></div>`
      : '') +
    `</section>`
  );
}

/**
 * Normalize and validate the broker HTTP response into a safe `capability/v1` result payload
 * suitable for `ui/tool_result` projection (stripping secrets, hidden reasoning, and host binding keys).
 */
export function normalizeBrokerToolResult(rawResponse, scope) {
  const outer = requireObject(rawResponse, '$.broker_response', 'E_TRANSPORT_FAILURE');
  checkJsonValue(outer, '$.broker_response', { code: 'E_TRANSPORT_FAILURE' });

  const candidate = outer.result && typeof outer.result === 'object' && !Array.isArray(outer.result)
    ? outer.result
    : outer;

  if (candidate.error && typeof candidate.error === 'object') {
    const errCode = candidate.error.code || candidate.error?.data?.error_code || '';
    if (errCode === 'E_GRANT_REVOKED') {
      throw new McpAppBridgeError('E_GRANT_REVOKED', candidate.error.message || 'Capability grant revoked');
    }
    if (errCode === 'E_STALE_GENERATION') {
      throw new McpAppBridgeError('E_STALE_GENERATION', candidate.error.message || 'Stale plugin generation');
    }
    if (errCode === 'E_GRANT_DENIED') {
      throw new McpAppBridgeError('E_GRANT_DENIED', candidate.error.message || 'Broker denied action');
    }
  }

  // Enforce scope echo integrity if broker returned scope fields
  if (candidate.plugin_id !== undefined && candidate.plugin_id !== scope.plugin_id) {
    throw new McpAppBridgeError('E_GRANT_DENIED', 'Broker result plugin_id mismatch');
  }
  if (candidate.generation !== undefined && candidate.generation !== scope.generation) {
    throw new McpAppBridgeError('E_STALE_GENERATION', 'Broker result generation mismatch');
  }
  if (candidate.raw_server_id !== undefined && candidate.raw_server_id !== scope.server_id) {
    throw new McpAppBridgeError('E_GRANT_DENIED', 'Broker result server_id mismatch');
  }

  const transportOk = typeof candidate.transport_ok === 'boolean'
    ? candidate.transport_ok
    : candidate.isError !== true;
  let status = typeof candidate.status === 'string' && CAPABILITY_STATUS_SET.has(candidate.status)
    ? candidate.status
    : candidate.isError === true
      ? 'failed'
      : transportOk
        ? 'ok'
        : 'failed';

  if (!transportOk && (status === 'ok' || status === 'empty')) {
    throw new McpAppBridgeError(
      'E_TRANSPORT_FAILURE',
      'Broker cannot report ok/empty when transport_ok is false',
    );
  }

  const rawData = candidate.data !== undefined
    ? candidate.data
    : {
        ...(candidate.structuredContent !== undefined ? { structuredContent: candidate.structuredContent } : {}),
        ...(candidate.content !== undefined ? { content: candidate.content } : {}),
      };

  const cleanData = redactBridgeValue(rawData, {
    dropKeys: SECRET_FIELD_NAMES,
    stripHostBindings: true,
    stripHiddenReasoning: true,
  });

  const structuredContent = cleanData && typeof cleanData === 'object' && !Array.isArray(cleanData)
    ? (cleanData.structuredContent ?? (candidate.structuredContent !== undefined
      ? redactBridgeValue(candidate.structuredContent, { stripHostBindings: true })
      : undefined))
    : undefined;

  const contentBlocks = cleanData && typeof cleanData === 'object' && Array.isArray(cleanData.content)
    ? cleanData.content
    : Array.isArray(candidate.content)
      ? redactBridgeValue(candidate.content, { stripHostBindings: true })
      : undefined;

  const errorMessage = candidate.error
    ? sanitizeBridgeMessage(
        typeof candidate.error === 'string'
          ? candidate.error
          : String(candidate.error.message || 'Tool execution failed'),
      )
    : undefined;

  return {
    status,
    transport_ok: transportOk,
    data: cleanData,
    ...(structuredContent !== undefined ? { structuredContent } : {}),
    ...(contentBlocks !== undefined ? { content: contentBlocks } : {}),
    ...(Array.isArray(candidate.gaps) && candidate.gaps.length
      ? { gaps: candidate.gaps.map(g => sanitizeBridgeMessage(String(g))) }
      : {}),
    ...(errorMessage ? { error_message: errorMessage } : {}),
  };
}

function extractInboundBridgeToken(rawPayload) {
  const obj = requireObject(rawPayload, '$');
  const byteLen = JSON.stringify(obj).length;
  if (byteLen > MAX_BRIDGE_MESSAGE_BYTES) {
    throw new McpAppBridgeError(
      'E_BAD_MANIFEST',
      `MCP Apps bridge frame exceeds max bytes (${MAX_BRIDGE_MESSAGE_BYTES})`,
      { path: '$' },
    );
  }

  const topToken = Object.prototype.hasOwnProperty.call(obj, 'bridge_token') ? obj.bridge_token : undefined;
  const rawParams = obj.params && typeof obj.params === 'object' && !Array.isArray(obj.params) ? obj.params : null;
  const paramToken = rawParams && Object.prototype.hasOwnProperty.call(rawParams, 'bridge_token')
    ? rawParams.bridge_token
    : undefined;

  if (topToken !== undefined && paramToken !== undefined && topToken !== paramToken) {
    throw new McpAppBridgeError('E_GRANT_DENIED', 'Conflicting bridge_token fields in MCP Apps frame', { path: '$.bridge_token' });
  }

  const token = topToken !== undefined ? topToken : paramToken;
  const cleanEnvelope = { ...obj };
  delete cleanEnvelope.bridge_token;
  if (rawParams && Object.prototype.hasOwnProperty.call(rawParams, 'bridge_token')) {
    const nextParams = { ...rawParams };
    delete nextParams.bridge_token;
    cleanEnvelope.params = nextParams;
  }
  return { token, cleanEnvelope };
}

/**
 * Create a confined, stateful `v17p-mcp-app/1` host bridge instance bound to a single
 * `(session_id, run_id, plugin_id, server_id, tool_name, generation)` + random `bridge_token`.
 */
export function createMcpAppBridge({
  scope,
  iframe = null,
  win = null,
  ctx = {},
  brokerEndpoint = MCP_APP_BROKER_ENDPOINT,
  onActivityEvent = null,
  onStateChange = null,
  onDispose = null,
} = {}) {
  const boundScope = validateMcpAppScope(scope);
  if (!isSafeApiUrl(brokerEndpoint)) {
    throw new McpAppBridgeError('E_BAD_MANIFEST', 'Broker endpoint must be a safe same-origin /api/ URL');
  }

  let activeBridgeToken = generateBridgeToken();
  let currentIframe = iframe || null;
  let initialized = false;
  let disposed = false;
  let revoked = false;
  let closeReason = null;
  let activitySeq = 0;
  const inFlightControllers = new Set();
  const rejectedAudit = [];

  const targetWin = win || currentIframe?.ownerDocument?.defaultView || ctx?.doc?.defaultView || globalThis.window || null;

  function emitActivity(status, extraPayload = {}) {
    activitySeq += 1;
    const activityId = boundScope.activity_id || `mcp-app:${boundScope.server_id}:${boundScope.tool_name}`;
    const eventFrame = {
      contract: AUTHORITATIVE_UI_PROTOCOL,
      type: status === 'needs_authorization' ? 'auth.required' : 'tool.status',
      session_id: boundScope.session_id,
      run_id: boundScope.run_id,
      activity_id: activityId,
      plugin_id: boundScope.plugin_id,
      version: boundScope.version || '0.0.0',
      tool_name: boundScope.tool_name,
      generation: boundScope.generation,
      status,
      seq: activitySeq,
      payload: {
        ...redactBridgeValue(extraPayload, { stripHostBindings: false }),
        mcp_server: boundScope.server_id,
        ...(boundScope.resource_uri ? { resource_uri: boundScope.resource_uri } : {}),
      },
    };
    if (typeof onActivityEvent === 'function') {
      onActivityEvent(eventFrame);
    }
    ctx?.emit?.('plugin:ui-event', eventFrame);
    ctx?.emit?.('mimi-ui:event', eventFrame);
    return eventFrame;
  }

  function recordRejection(err, rawMethod = null) {
    const bridgeErr = err instanceof McpAppBridgeError
      ? err
      : new McpAppBridgeError('E_BAD_MANIFEST', err?.message || 'Invalid bridge message');
    const entry = {
      code: bridgeErr.code,
      message: bridgeErr.safeMessage,
      method: typeof rawMethod === 'string' ? sanitizeBridgeMessage(rawMethod, { maxLen: 64 }) : null,
    };
    rejectedAudit.push(entry);
    ctx?.emit?.('plugin:app-bridge-rejected', {
      session_id: boundScope.session_id,
      run_id: boundScope.run_id,
      plugin_id: boundScope.plugin_id,
      server_id: boundScope.server_id,
      tool_name: boundScope.tool_name,
      generation: boundScope.generation,
      error: bridgeErr.toDict(),
    });
    return bridgeErr;
  }

  function assertSourceAndSandbox(event) {
    if (disposed || revoked || !activeBridgeToken) {
      throw new McpAppBridgeError(
        'E_GRANT_REVOKED',
        revoked ? 'Capability grant revoked; bridge closed' : 'MCP Apps bridge has been disposed',
      );
    }

    // Confined sandbox="allow-scripts" frames (without allow-same-origin) always have opaque origin ('null').
    // Any concrete external/web origin (e.g. https://evil.example) is a forged cross-window message.
    const rawOrigin = event?.origin;
    if (rawOrigin !== undefined && rawOrigin !== null && rawOrigin !== '' && rawOrigin !== 'null') {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        `Forged non-opaque postMessage origin ${JSON.stringify(String(rawOrigin).slice(0, 64))} rejected`,
        { path: '$.origin' },
      );
    }

    if (currentIframe) {
      const sbAttr = String(currentIframe.getAttribute?.('sandbox') ?? '').trim();
      if (sbAttr !== 'allow-scripts') {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          `Confined MCP App iframe must enforce exact sandbox="allow-scripts", observed ${JSON.stringify(sbAttr)}`,
          { path: '$.sandbox' },
        );
      }
      if (!currentIframe.contentWindow || !event || event.source !== currentIframe.contentWindow) {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          'Forged postMessage source window does not match confined iframe.contentWindow',
          { path: '$.source' },
        );
      }
    } else if (!event || !event.source) {
      throw new McpAppBridgeError(
        'E_GRANT_DENIED',
        'Missing postMessage source window',
        { path: '$.source' },
      );
    }
  }

  function postToConfinedView(frame) {
    if (disposed || revoked || !currentIframe?.contentWindow?.postMessage) return false;
    const validated = validateMcpAppBridgeMessage(frame, {
      expectedScope: boundScope,
      disposed: disposed || revoked,
    });
    currentIframe.contentWindow.postMessage(validated, '*');
    return true;
  }

  async function receiveMessage(event) {
    const rawData = event?.data;

    // Allow harmless static height resize ping ONLY from verified allow-scripts iframe
    if (
      rawData &&
      typeof rawData === 'object' &&
      rawData.gu === 'h' &&
      Object.keys(rawData).length === 2 &&
      typeof rawData.h === 'number' &&
      Number.isFinite(rawData.h)
    ) {
      if (
        !disposed &&
        !revoked &&
        currentIframe &&
        currentIframe.getAttribute?.('sandbox') === 'allow-scripts' &&
        currentIframe.contentWindow &&
        event.source === currentIframe.contentWindow
      ) {
        const clamped = Math.min(640, Math.max(80, Math.ceil(rawData.h)));
        if (currentIframe.style) currentIframe.style.height = `${clamped}px`;
        return { accepted: true, kind: 'resize', height: clamped };
      }
      return { accepted: false, ignored: true };
    }

    let validated;
    try {
      // 1. Disposal / revocation / origin / iframe.contentWindow gate FIRST
      assertSourceAndSandbox(event);

      // 2. Extract per-mount `bridge_token` and validate full W02 envelope BEFORE any token or broker work
      const { token, cleanEnvelope } = extractInboundBridgeToken(rawData);
      validated = validateMcpAppBridgeMessage(cleanEnvelope, {
        expectedScope: boundScope,
        disposed: disposed || revoked,
      });

      // 3. Enforce inbound guest method allowlist (`ui/tool_result` is strictly host -> guest!)
      if (!INBOUND_GUEST_METHOD_SET.has(validated.method)) {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          `Method ${JSON.stringify(validated.method)} cannot be sent by guest view`,
          { path: '$.method' },
        );
      }

      // 4. Verify fresh cryptographic per-mount `bridge_token`
      if (
        typeof token !== 'string' ||
        !BRIDGE_TOKEN_RE.test(token) ||
        !constantTimeEqualStr(activeBridgeToken, token)
      ) {
        throw new McpAppBridgeError(
          'E_GRANT_DENIED',
          'Missing or invalid per-mount bridge_token',
          { path: '$.bridge_token' },
        );
      }
    } catch (err) {
      const bridgeErr = recordRejection(err, rawData?.method);
      return {
        accepted: false,
        error: bridgeErr.toDict(),
        rpc_error: bridgeErr.toRpcError(),
      };
    }

    // --- Validated Inbound Dispatch ---
    if (validated.method === 'ui/initialize') {
      initialized = true;
      onStateChange?.({ state: 'ready', initialized: true, reason: null });
      return {
        accepted: true,
        method: 'ui/initialize',
        id: validated.id,
        scope: boundScope,
      };
    }

    if (validated.method === 'ui/dispose') {
      terminate({ revoke: false, reason: String(validated.params?.reason || 'guest_dispose'), notifyGuest: false });
      return {
        accepted: true,
        method: 'ui/dispose',
        disposed: true,
      };
    }

    // `ui/action` -> Broker HTTP transport
    if (typeof ctx?.http !== 'function') {
      const err = recordRejection(
        new McpAppBridgeError('E_TRANSPORT_FAILURE', 'Host HTTP broker is unavailable'),
        'ui/action',
      );
      emitActivity('failed', {
        summary: err.safeMessage,
        error: err.safeMessage,
      });
      return { accepted: false, error: err.toDict(), rpc_error: err.toRpcError() };
    }

    const actionId = validated.params.action_id;
    const rawArgs = validated.params.arguments !== undefined
      ? requireObject(validated.params.arguments, '$.params.arguments')
      : (() => {
          const rest = { ...validated.params };
          delete rest.action_id;
          return rest;
        })();

    assertNoSecretsOrHostBindings(rawArgs, '$.params.arguments');

    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    if (controller) inFlightControllers.add(controller);

    emitActivity('running', {
      summary: `MCP App action: ${actionId}`,
      action_id: actionId,
      args: rawArgs,
    });
    onStateChange?.({ state: 'busy', initialized, action_id: actionId });

    try {
      const brokerPayload = {
        protocol_version: MCP_APP_PROTOCOL_VERSION,
        contract: AUTHORITATIVE_UI_PROTOCOL,
        request_id: validated.id,
        session_id: boundScope.session_id,
        run_id: boundScope.run_id,
        plugin_id: boundScope.plugin_id,
        ...(boundScope.version ? { version: boundScope.version } : {}),
        server_id: boundScope.server_id,
        tool_name: boundScope.tool_name,
        generation: boundScope.generation,
        ...(boundScope.resource_uri ? { resource_uri: boundScope.resource_uri } : {}),
        action_id: actionId,
        arguments: rawArgs,
      };

      const rawResp = await ctx.http(brokerEndpoint, {
        method: 'POST',
        body: brokerPayload,
        ...(controller ? { signal: controller.signal } : {}),
      });

      // Re-check revocation/disposal at delivery boundary BEFORE projecting to view!
      if (disposed || revoked || !activeBridgeToken) {
        const revErr = recordRejection(
          new McpAppBridgeError('E_GRANT_REVOKED', 'Bridge revoked while broker call was in flight'),
          'ui/action',
        );
        return { accepted: false, error: revErr.toDict(), rpc_error: revErr.toRpcError() };
      }

      const normalized = normalizeBrokerToolResult(rawResp, boundScope);

      const toolResultEnvelope = validateMcpAppBridgeMessage(
        {
          jsonrpc: '2.0',
          protocol_version: MCP_APP_PROTOCOL_VERSION,
          id: validated.id,
          method: 'ui/tool_result',
          server_id: boundScope.server_id,
          tool_name: boundScope.tool_name,
          session_id: boundScope.session_id,
          run_id: boundScope.run_id,
          generation: boundScope.generation,
          ...(boundScope.resource_uri ? { resource_uri: boundScope.resource_uri } : {}),
          params: {
            action_id: actionId,
            status: normalized.status,
            transport_ok: normalized.transport_ok,
            data: normalized.data,
            ...(normalized.structuredContent !== undefined ? { structuredContent: normalized.structuredContent } : {}),
            ...(normalized.content !== undefined ? { content: normalized.content } : {}),
            ...(normalized.gaps ? { gaps: normalized.gaps } : {}),
            ...(normalized.error_message ? { error_message: normalized.error_message } : {}),
          },
        },
        { expectedScope: boundScope, disposed: false },
      );

      postToConfinedView(toolResultEnvelope);

      emitActivity(normalized.status, {
        action_id: actionId,
        result: normalized.data,
        ...(normalized.error_message ? { error: normalized.error_message } : {}),
      });
      onStateChange?.({
        state: normalized.status === 'failed' ? 'error' : 'ready',
        initialized,
        action_id: actionId,
        last_status: normalized.status,
      });

      return {
        accepted: true,
        method: 'ui/action',
        id: validated.id,
        status: normalized.status,
        tool_result: toolResultEnvelope,
      };
    } catch (err) {
      if (err instanceof McpAppBridgeError && err.code === 'E_GRANT_REVOKED') {
        terminate({ revoke: true, reason: err.safeMessage, notifyGuest: true });
        const revErr = recordRejection(err, 'ui/action');
        return { accepted: false, error: revErr.toDict(), rpc_error: revErr.toRpcError() };
      }

      if (disposed || revoked) {
        const revErr = recordRejection(
          new McpAppBridgeError('E_GRANT_REVOKED', 'Bridge disposed during broker request'),
          'ui/action',
        );
        return { accepted: false, error: revErr.toDict(), rpc_error: revErr.toRpcError() };
      }

      const isAbort = err?.name === 'AbortError' || err?.code === 'E_CANCELLED';
      const isTimeout = err?.code === 'E_DEADLINE' || err?.status === 504;
      const isUnknown = err?.code === 'E_UNKNOWN_SIDE_EFFECT';
      const mappedCode = err instanceof McpAppBridgeError
        ? err.code
        : isAbort
          ? 'E_CANCELLED'
          : isTimeout
            ? 'E_DEADLINE'
            : isUnknown
              ? 'E_UNKNOWN_SIDE_EFFECT'
              : Number(err?.status) === 403
                ? 'E_GRANT_DENIED'
                : Number(err?.status) === 401
                  ? 'E_AUTH_REQUIRED'
                  : 'E_TRANSPORT_FAILURE';

      const bridgeErr = err instanceof McpAppBridgeError
        ? err
        : new McpAppBridgeError(mappedCode, err?.message || 'Broker request failed');

      const capStatus = mappedCode === 'E_UNKNOWN_SIDE_EFFECT'
        ? 'unknown'
        : mappedCode === 'E_AUTH_REQUIRED' || mappedCode === 'E_AUTH_EXPIRED'
          ? 'needs_authorization'
          : mappedCode === 'E_CANCELLED'
            ? 'cancelled'
            : 'failed';

      if (capStatus !== 'cancelled') {
        try {
          postToConfinedView({
            jsonrpc: '2.0',
            protocol_version: MCP_APP_PROTOCOL_VERSION,
            id: validated.id,
            method: 'ui/tool_result',
            server_id: boundScope.server_id,
            tool_name: boundScope.tool_name,
            session_id: boundScope.session_id,
            run_id: boundScope.run_id,
            generation: boundScope.generation,
            ...(boundScope.resource_uri ? { resource_uri: boundScope.resource_uri } : {}),
            params: {
              action_id: actionId,
              status: capStatus === 'needs_authorization' ? 'needs_authorization' : (capStatus === 'unknown' ? 'unknown' : 'failed'),
              transport_ok: false,
              error_code: bridgeErr.code,
              error_message: bridgeErr.safeMessage,
            },
          });
        } catch {
          // Ignore guest notification errors on transport failure
        }
      }

      emitActivity(capStatus, {
        action_id: actionId,
        error: bridgeErr.safeMessage,
      });
      onStateChange?.({
        state: capStatus === 'unknown' ? 'unknown' : 'error',
        initialized,
        error: bridgeErr.toDict(),
      });

      return {
        accepted: false,
        status: capStatus,
        error: bridgeErr.toDict(),
        rpc_error: bridgeErr.toRpcError(),
      };
    } finally {
      if (controller) inFlightControllers.delete(controller);
    }
  }

  const onWindowMessage = event => {
    void receiveMessage(event);
  };

  targetWin?.addEventListener?.('message', onWindowMessage);

  const offSubs = [
    ctx?.on?.('plugin:revoked', payload => {
      if (!payload || !payload.plugin_id || payload.plugin_id === boundScope.plugin_id) {
        terminate({ revoke: true, reason: payload?.reason || 'plugin_revoked', notifyGuest: true });
      }
    }),
    ctx?.on?.('capability:revoked', payload => {
      if (
        !payload ||
        payload.plugin_id === boundScope.plugin_id ||
        payload.server_id === boundScope.server_id
      ) {
        terminate({ revoke: true, reason: payload?.reason || 'capability_revoked', notifyGuest: true });
      }
    }),
    ctx?.on?.('auth:stale', () => terminate({ revoke: true, reason: 'auth_stale', notifyGuest: true })),
    ctx?.on?.('auth:retired', () => terminate({ revoke: true, reason: 'auth_retired', notifyGuest: true })),
  ].filter(Boolean);

  function terminate({ revoke = false, reason = 'disposed', notifyGuest = true } = {}) {
    if (disposed) {
      if (revoke && !revoked) {
        revoked = true;
        closeReason = sanitizeBridgeMessage(String(reason));
        onStateChange?.({ state: 'revoked', initialized: false, reason: closeReason });
      }
      return;
    }

    if (notifyGuest && currentIframe?.contentWindow?.postMessage) {
      try {
        currentIframe.contentWindow.postMessage(
          {
            jsonrpc: '2.0',
            protocol_version: MCP_APP_PROTOCOL_VERSION,
            method: 'ui/dispose',
            server_id: boundScope.server_id,
            tool_name: boundScope.tool_name,
            session_id: boundScope.session_id,
            run_id: boundScope.run_id,
            generation: boundScope.generation,
            params: { reason: sanitizeBridgeMessage(String(reason)) },
          },
          '*',
        );
      } catch {
        // Ignore teardown post failure
      }
    }

    const hadInFlight = inFlightControllers.size > 0;
    disposed = true;
    revoked = Boolean(revoke);
    initialized = false;
    activeBridgeToken = null;
    closeReason = sanitizeBridgeMessage(String(reason));

    // Immediately drop window listener BEFORE any late postMessage can route
    targetWin?.removeEventListener?.('message', onWindowMessage);
    while (offSubs.length > 0) {
      const off = offSubs.pop();
      try { off?.(); } catch {}
    }

    for (const ctrl of inFlightControllers) {
      try { ctrl.abort(); } catch {}
    }
    inFlightControllers.clear();

    if (hadInFlight) {
      emitActivity(revoked ? 'cancelled' : 'unknown', {
        summary: revoked
          ? 'Plugin capability revoked; in-flight MCP App request fenced'
          : 'MCP App closed before in-flight action settled',
      });
    }

    const finalState = revoked ? 'revoked' : 'disposed';
    onStateChange?.({ state: finalState, initialized: false, reason: closeReason });
    onDispose?.({ state: finalState, revoked, reason: closeReason, scope: boundScope });
    currentIframe = null;
  }

  return {
    get scope() { return boundScope; },
    get bridgeToken() { return activeBridgeToken; },
    get initialized() { return initialized; },
    get disposed() { return disposed; },
    get revoked() { return revoked; },
    get closeReason() { return closeReason; },
    get rejectedMessages() { return rejectedAudit.map(item => ({ ...item })); },
    attachIframe(nextIframe) {
      if (disposed || revoked) {
        throw new McpAppBridgeError('E_GRANT_REVOKED', 'Cannot attach iframe to a disposed/revoked bridge');
      }
      currentIframe = nextIframe;
    },
    buildSrcdoc({ html = '', css = '', js = '', resourceUri = boundScope.resource_uri, doc } = {}) {
      if (disposed || revoked || !activeBridgeToken) {
        throw new McpAppBridgeError('E_GRANT_REVOKED', 'Cannot build srcdoc for a disposed/revoked bridge');
      }
      return buildConfinedMcpAppSrcdoc({
        html,
        css,
        js,
        scope: boundScope,
        bridgeToken: activeBridgeToken,
        resourceUri,
        doc,
      });
    },
    receiveMessage,
    revoke(reason = 'grant_revoked') {
      terminate({ revoke: true, reason, notifyGuest: true });
    },
    dispose(reason = 'disposed') {
      terminate({ revoke: false, reason, notifyGuest: true });
    },
  };
}
