// SEAM-V17P Authenticated Local IPC Contract (JSON-RPC 2.0 bounded envelope, v17p-ipc/1)
// Mirrors adapters/plugin_gateway/contracts/ipc.py 1-to-1.

import crypto from 'node:crypto';
import {
  ERROR_TABLE,
  IPC_PROTOCOL_VERSION,
  PluginContractError,
  checkJsonValue,
  deepFreeze,
  requireCond,
  requireInt,
  requireNonblankStr,
  requireObject,
  validateErrorEnvelope,
} from './errors.mjs';

export const MAX_PAYLOAD_BYTES = 1024 * 1024; // 1 MiB
export const MIN_DEADLINE_MS = 100;
export const MAX_DEADLINE_MS = 300_000;
export const MIN_SESSION_TOKEN_LEN = 32;
export const MIN_NONCE_LEN = 16;
export const MAX_NONCE_LEN = 128;

export const REQUEST_ID_RE = /^[A-Za-z0-9._:-]{1,128}$/;
export const PEER_ID_RE = /^[a-z0-9][a-z0-9._:-]{0,127}$/;
export const NONCE_RE = /^[A-Za-z0-9._-]{16,128}$/;
export const HEX_SHA256_RE = /^[0-9a-f]{64}$/;

export const ALLOWED_IPC_METHODS = Object.freeze([
  'ipc/handshake',
  'ipc/ping',
  'ipc/cancel',
  'plugin/load',
  'plugin/unload',
  'plugin/health',
  'plugin/status',
  'capability/list',
  'capability/invoke',
  'mcp/connect',
  'mcp/disconnect',
  'mcp/resources/list',
  'mcp/resources/read',
  'mcp/prompts/list',
  'mcp/prompts/get',
]);

const ALLOWED_METHOD_SET = new Set(ALLOWED_IPC_METHODS);

export const FORBIDDEN_PRIVILEGED_PREFIXES = Object.freeze([
  'core/',
  'core.',
  'assisthub_core',
  'host/socket',
  'authority/',
  'credential/raw',
  'credentials/',
  'admin/',
  'os/',
  'shell/',
  'system/',
  'store/',
  'db/',
  'eval',
  'exec',
]);

export function validateIpcMethod(method, path = '$.method') {
  const str = requireNonblankStr(method, path, { code: 'E_BAD_MANIFEST', maxLen: 128 });
  const lower = str.toLowerCase();
  if (FORBIDDEN_PRIVILEGED_PREFIXES.some((prefix) => lower.startsWith(prefix)) || lower.includes('core_socket')) {
    throw new PluginContractError(
      'E_GRANT_DENIED',
      `Privileged or Core-escalation IPC method ${JSON.stringify(str)} is forbidden`,
      { path },
    );
  }
  if (!ALLOWED_METHOD_SET.has(str)) {
    throw new PluginContractError(
      'E_UNSUPPORTED',
      `IPC method ${JSON.stringify(str)} is not in the explicit allowlist`,
      { path },
    );
  }
  return str;
}

export function computeHandshakeMac(
  sessionToken,
  { protocolVersion = IPC_PROTOCOL_VERSION, peerId, nonce, timestampMs },
) {
  if (typeof sessionToken !== 'string' || sessionToken.length < MIN_SESSION_TOKEN_LEN) {
    throw new PluginContractError(
      'E_AUTH_REQUIRED',
      `session_token must be at least ${MIN_SESSION_TOKEN_LEN} characters`,
      { path: '$.session_token' },
    );
  }
  if (protocolVersion !== IPC_PROTOCOL_VERSION) {
    throw new PluginContractError(
      'E_UNSUPPORTED',
      `Unsupported IPC protocol_version ${JSON.stringify(protocolVersion)}`,
      { path: '$.protocol_version' },
    );
  }
  const pid = requireNonblankStr(peerId, '$.params.peer_id', { code: 'E_AUTH_REQUIRED', maxLen: 128 });
  requireCond(PEER_ID_RE.test(pid), 'E_BAD_MANIFEST', 'Invalid peer_id', { path: '$.params.peer_id' });
  const n = requireNonblankStr(nonce, '$.params.nonce', { code: 'E_AUTH_REQUIRED', maxLen: MAX_NONCE_LEN });
  requireCond(NONCE_RE.test(n), 'E_BAD_MANIFEST', 'Invalid handshake nonce', { path: '$.params.nonce' });
  const ts = requireInt(timestampMs, '$.params.timestamp_ms', { code: 'E_BAD_MANIFEST', minValue: 1 });
  const canonical = `${protocolVersion}|${pid}|${n}|${ts}`;
  return crypto.createHmac('sha256', Buffer.from(sessionToken, 'utf8')).update(canonical, 'utf8').digest('hex');
}

export function verifyHandshakeMac(
  sessionToken,
  providedMac,
  { protocolVersion = IPC_PROTOCOL_VERSION, peerId, nonce, timestampMs },
) {
  if (typeof providedMac !== 'string' || !HEX_SHA256_RE.test(providedMac)) {
    throw new PluginContractError('E_AUTH_REQUIRED', 'Malformed handshake MAC', { path: '$.params.mac' });
  }
  const expected = computeHandshakeMac(sessionToken, { protocolVersion, peerId, nonce, timestampMs });
  const expectedBuf = Buffer.from(expected, 'hex');
  const providedBuf = Buffer.from(providedMac, 'hex');
  if (expectedBuf.length !== providedBuf.length || !crypto.timingSafeEqual(expectedBuf, providedBuf)) {
    throw new PluginContractError('E_AUTH_REQUIRED', 'Peer handshake authentication failed', { path: '$.params.mac' });
  }
  return true;
}

export function validateIpcRequest(payload) {
  const obj = requireObject(payload, '$', 'E_BAD_MANIFEST');
  const allowed = new Set(['jsonrpc', 'protocol_version', 'id', 'method', 'deadline_ms', 'params']);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown IPC request fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.jsonrpc === '2.0', 'E_BAD_MANIFEST', "jsonrpc must be '2.0'", { path: '$.jsonrpc' });
  if (obj.protocol_version !== IPC_PROTOCOL_VERSION) {
    throw new PluginContractError('E_UNSUPPORTED', `IPC protocol_version must be ${JSON.stringify(IPC_PROTOCOL_VERSION)}`, { path: '$.protocol_version' });
  }
  const id = requireNonblankStr(obj.id, '$.id', { code: 'E_BAD_MANIFEST', maxLen: 128 });
  requireCond(REQUEST_ID_RE.test(id), 'E_BAD_MANIFEST', 'Invalid request_id format', { path: '$.id' });
  const method = validateIpcMethod(obj.method, '$.method');
  const deadlineMs = requireInt(obj.deadline_ms, '$.deadline_ms', {
    code: 'E_BAD_MANIFEST',
    minValue: MIN_DEADLINE_MS,
    maxValue: MAX_DEADLINE_MS,
  });
  const params = requireObject(obj.params ?? {}, '$.params', 'E_BAD_MANIFEST');
  checkJsonValue(params, '$.params', { code: 'E_BAD_MANIFEST' });

  if (method === 'ipc/handshake') {
    const pid = requireNonblankStr(params.peer_id, '$.params.peer_id', { code: 'E_AUTH_REQUIRED', maxLen: 128 });
    requireCond(PEER_ID_RE.test(pid), 'E_BAD_MANIFEST', 'Invalid peer_id', { path: '$.params.peer_id' });
    const nonce = requireNonblankStr(params.nonce, '$.params.nonce', { code: 'E_AUTH_REQUIRED', maxLen: MAX_NONCE_LEN });
    requireCond(NONCE_RE.test(nonce), 'E_BAD_MANIFEST', 'Invalid nonce', { path: '$.params.nonce' });
    requireInt(params.timestamp_ms, '$.params.timestamp_ms', { code: 'E_BAD_MANIFEST', minValue: 1 });
    const mac = requireNonblankStr(params.mac, '$.params.mac', { code: 'E_AUTH_REQUIRED', maxLen: 64 });
    requireCond(HEX_SHA256_RE.test(mac), 'E_AUTH_REQUIRED', 'Invalid handshake MAC', { path: '$.params.mac' });
  } else if (method === 'ipc/cancel') {
    const targetId = requireNonblankStr(params.target_request_id, '$.params.target_request_id', { code: 'E_BAD_MANIFEST', maxLen: 128 });
    requireCond(REQUEST_ID_RE.test(targetId), 'E_BAD_MANIFEST', 'Invalid target_request_id', { path: '$.params.target_request_id' });
  } else if (method === 'ipc/ping') {
    if (Object.hasOwn(params, 'sent_at_ms')) {
      requireInt(params.sent_at_ms, '$.params.sent_at_ms', { code: 'E_BAD_MANIFEST', minValue: 1 });
    }
  } else if (method === 'capability/invoke') {
    requireNonblankStr(params.installation_id, '$.params.installation_id', { maxLen: 128 });
    requireInt(params.generation, '$.params.generation', { minValue: 1 });
    requireNonblankStr(params.raw_provider_id, '$.params.raw_provider_id', { maxLen: 128 });
    requireNonblankStr(params.raw_server_id, '$.params.raw_server_id', { maxLen: 128 });
    requireNonblankStr(params.raw_tool_name, '$.params.raw_tool_name', { maxLen: 128 });
    requireObject(params.arguments, '$.params.arguments');
  }

  return deepFreeze({
    jsonrpc: '2.0',
    protocol_version: IPC_PROTOCOL_VERSION,
    id,
    method,
    deadline_ms: deadlineMs,
    params,
  });
}

export function validateIpcResponse(payload) {
  const obj = requireObject(payload, '$', 'E_BAD_MANIFEST');
  const allowed = new Set(['jsonrpc', 'protocol_version', 'id', 'result', 'error']);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown IPC response fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.jsonrpc === '2.0', 'E_BAD_MANIFEST', "jsonrpc must be '2.0'", { path: '$.jsonrpc' });
  if (obj.protocol_version !== IPC_PROTOCOL_VERSION) {
    throw new PluginContractError('E_UNSUPPORTED', `IPC protocol_version must be ${JSON.stringify(IPC_PROTOCOL_VERSION)}`, { path: '$.protocol_version' });
  }
  const id = requireNonblankStr(obj.id, '$.id', { code: 'E_BAD_MANIFEST', maxLen: 128 });
  requireCond(REQUEST_ID_RE.test(id), 'E_BAD_MANIFEST', 'Invalid request_id format', { path: '$.id' });

  const hasResult = Object.hasOwn(obj, 'result') && obj.result !== undefined && obj.result !== null;
  const hasError = Object.hasOwn(obj, 'error') && obj.error !== undefined && obj.error !== null;
  requireCond(hasResult !== hasError, 'E_BAD_MANIFEST', 'IPC response must contain exactly one of result or error', { path: '$' });

  const out = { jsonrpc: '2.0', protocol_version: IPC_PROTOCOL_VERSION, id };
  if (hasResult) {
    checkJsonValue(obj.result, '$.result', { code: 'E_BAD_MANIFEST' });
    out.result = obj.result;
  } else {
    const err = requireObject(obj.error, '$.error', 'E_BAD_MANIFEST');
    const data = requireObject(err.data, '$.error.data', 'E_BAD_MANIFEST');
    const errCode = data.error_code;
    requireCond(typeof errCode === 'string' && Object.hasOwn(ERROR_TABLE, errCode), 'E_BAD_MANIFEST', 'IPC error.data.error_code must be a canonical sanitized error code', { path: '$.error.data.error_code' });
    validateErrorEnvelope({
      code: errCode,
      rpc_code: err.code,
      message: err.message,
      retryable: Object.hasOwn(data, 'retryable') ? data.retryable : ERROR_TABLE[errCode].retryable,
      path: data.path,
      details: data.details,
    });
    out.error = err;
  }
  return deepFreeze(out);
}

export function validateIpcMessage(payload) {
  const obj = requireObject(payload, '$', 'E_BAD_MANIFEST');
  if (Object.hasOwn(obj, 'method')) return validateIpcRequest(obj);
  return validateIpcResponse(obj);
}

export function encodeIpcFrame(message) {
  const validated = validateIpcMessage(message);
  const buf = Buffer.from(`${JSON.stringify(validated)}\n`, 'utf8');
  if (buf.byteLength > MAX_PAYLOAD_BYTES) {
    throw new PluginContractError(
      'E_TRANSPORT_FAILURE',
      `IPC frame exceeds max_payload_bytes (${MAX_PAYLOAD_BYTES})`,
      { details: { max_payload_bytes: MAX_PAYLOAD_BYTES, actual_bytes: buf.byteLength } },
    );
  }
  return buf;
}

export function decodeIpcFrame(raw) {
  let buf;
  if (typeof raw === 'string') buf = Buffer.from(raw, 'utf8');
  else if (Buffer.isBuffer(raw) || raw instanceof Uint8Array) buf = Buffer.from(raw);
  else throw new PluginContractError('E_TRANSPORT_FAILURE', 'IPC frame must be Buffer, Uint8Array, or string');

  if (buf.byteLength > MAX_PAYLOAD_BYTES) {
    throw new PluginContractError(
      'E_TRANSPORT_FAILURE',
      `IPC frame exceeds max_payload_bytes (${MAX_PAYLOAD_BYTES})`,
      { details: { max_payload_bytes: MAX_PAYLOAD_BYTES, actual_bytes: buf.byteLength } },
    );
  }
  const text = buf.toString('utf8').trim();
  if (!text) {
    throw new PluginContractError('E_TRANSPORT_FAILURE', 'IPC frame is empty');
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new PluginContractError('E_BAD_MANIFEST', 'IPC frame is not valid JSON');
  }
  return validateIpcMessage(parsed);
}
