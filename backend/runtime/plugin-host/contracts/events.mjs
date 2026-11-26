// SEAM-V17P Plugin Results (capability/v1), mimi-ui/1 Plugin Events, and Confined MCP Apps Bridge (JS/ESM)
// Mirrors adapters/plugin_gateway/contracts/events.py 1-to-1.

import { PLUGIN_HOST_BINDING_FIELDS } from './authority.mjs';
import {
  CONTRACT_VERSION,
  MCP_APP_PROTOCOL_VERSION,
  PluginContractError,
  SECRET_FIELD_NAMES,
  checkJsonValue,
  containsSecretLiteral,
  deepFreeze,
  hasPathTraversal,
  redactSecrets,
  requireBool,
  requireCond,
  requireInt,
  requireNonblankStr,
  requireObject,
  validateErrorEnvelope,
} from './errors.mjs';
import {
  RAW_CAPABILITY_NAME_RE,
  UI_RESOURCE_URI_RE,
  validatePluginId,
  validateSemver,
} from './manifest.mjs';

export const CAPABILITY_PROTOCOL_VERSION = 'capability/v1';
export const CAPABILITY_STATUSES = Object.freeze([
  'ok', 'partial', 'empty', 'unavailable',
  'needs_authorization', 'running', 'failed', 'unknown',
]);
export const MIMI_UI_CONTRACT = 'mimi-ui/1';
export const PLUGIN_UI_EVENT_TYPES = Object.freeze(['tool.status', 'auth.required', 'genui.block', 'genui.state']);
export const PLUGIN_ACTIVITY_STATUSES = Object.freeze([
  'running', 'ok', 'partial', 'empty', 'failed',
  'cancelled', 'needs_authorization', 'unavailable', 'unknown',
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

export const MCP_APP_BRIDGE_METHODS = Object.freeze([
  'ui/initialize',
  'ui/action',
  'ui/tool_result',
  'ui/dispose',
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

const CAPABILITY_STATUS_SET = new Set(CAPABILITY_STATUSES);
const PLUGIN_UI_EVENT_TYPE_SET = new Set(PLUGIN_UI_EVENT_TYPES);
const PLUGIN_ACTIVITY_STATUS_SET = new Set(PLUGIN_ACTIVITY_STATUSES);
const MCP_APP_METHOD_SET = new Set(MCP_APP_BRIDGE_METHODS);
const ALLOWED_SB_SET = new Set(ALLOWED_MCP_APP_SANDBOX_TOKENS);
const FORBIDDEN_SB_SET = new Set(FORBIDDEN_MCP_APP_SANDBOX_TOKENS);

const REQUEST_ID_RE = /^[A-Za-z0-9._:-]{1,128}$/;
const RAW_HOST_PATH_RE = /^(?:file:\/\/|[A-Za-z]:\\|\/Users\/|\/home\/|\/etc\/|\/var\/|\/private\/)/i;

function assertNoSecretsOrHostBindings(value, path) {
  if (typeof value === 'string') {
    if (containsSecretLiteral(value)) {
      throw new PluginContractError('E_GRANT_DENIED', 'Host secrets or credentials are strictly forbidden in MCP Apps bridge payloads', { path });
    }
    if (RAW_HOST_PATH_RE.test(value.trim())) {
      throw new PluginContractError('E_GRANT_DENIED', 'Raw host filesystem paths are forbidden in MCP Apps bridge payloads', { path });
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
        throw new PluginContractError('E_GRANT_DENIED', `Host secret or authority binding field ${JSON.stringify(k)} is forbidden in MCP Apps bridge`, { path: `${path}.${k}` });
      }
      assertNoSecretsOrHostBindings(v, `${path}.${k}`);
    }
  }
}

function isEmptyData(data) {
  if (data === null || data === undefined) return true;
  if (Array.isArray(data)) return data.length === 0;
  if (typeof data === 'object') return Object.keys(data).length === 0;
  return false;
}

export function validatePluginInvocationResult(payload) {
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowed = new Set([
    'schema_version', 'capability_protocol', 'plugin_id', 'version',
    'installation_id', 'generation', 'raw_provider_id', 'raw_server_id',
    'raw_tool_name', 'status', 'transport_ok', 'data', 'evidence_refs',
    'gaps', 'usage_refs', 'job_ref', 'error',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown PluginInvocationResult fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  const schemaVersion = obj.schema_version ?? CONTRACT_VERSION;
  requireCond(schemaVersion === CONTRACT_VERSION, 'E_BAD_MANIFEST', `schema_version must equal ${JSON.stringify(CONTRACT_VERSION)}`, { path: '$.schema_version' });
  const capProto = obj.capability_protocol ?? CAPABILITY_PROTOCOL_VERSION;
  requireCond(capProto === CAPABILITY_PROTOCOL_VERSION, 'E_UNSUPPORTED', `capability_protocol must equal ${JSON.stringify(CAPABILITY_PROTOCOL_VERSION)}`, { path: '$.capability_protocol' });

  const pluginId = validatePluginId(obj.plugin_id, '$.plugin_id');
  const version = validateSemver(obj.version, '$.version');
  const installationId = requireNonblankStr(obj.installation_id, '$.installation_id', { maxLen: 128 });
  const generation = requireInt(obj.generation, '$.generation', { minValue: 1 });
  for (const field of ['raw_provider_id', 'raw_server_id', 'raw_tool_name']) {
    const val = requireNonblankStr(obj[field], `$.${field}`, { maxLen: 128 });
    requireCond(RAW_CAPABILITY_NAME_RE.test(val), 'E_BAD_MANIFEST', `Invalid ${field}`, { path: `$.${field}` });
  }
  const status = obj.status;
  requireCond(typeof status === 'string' && CAPABILITY_STATUS_SET.has(status), 'E_BAD_MANIFEST', `status must be a capability/v1 status, got ${JSON.stringify(status)}`, { path: '$.status' });
  const transportOk = requireBool(obj.transport_ok, '$.transport_ok');
  if (!transportOk && (status === 'ok' || status === 'empty')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Cannot report status ok/empty when transport_ok is false', { path: '$.status' });
  }
  const data = Object.hasOwn(obj, 'data') ? redactSecrets(obj.data) : null;
  const evidenceRefs = Object.hasOwn(obj, 'evidence_refs') ? obj.evidence_refs : [];
  const gaps = Object.hasOwn(obj, 'gaps') ? obj.gaps : [];
  const usageRefs = Object.hasOwn(obj, 'usage_refs') ? obj.usage_refs : [];
  requireCond(Array.isArray(evidenceRefs), 'E_BAD_MANIFEST', 'evidence_refs must be an array', { path: '$.evidence_refs' });
  requireCond(Array.isArray(gaps), 'E_BAD_MANIFEST', 'gaps must be an array', { path: '$.gaps' });
  requireCond(Array.isArray(usageRefs), 'E_BAD_MANIFEST', 'usage_refs must be an array', { path: '$.usage_refs' });
  const jobRef = obj.job_ref ?? null;
  if (jobRef !== null) requireNonblankStr(jobRef, '$.job_ref', { maxLen: 256 });

  // capability/v1 invariants (mirroring adapters/capability_contracts/models.py CapabilityResult)
  requireCond(status !== 'ok' || gaps.length === 0, 'E_BAD_MANIFEST', 'ok cannot carry gaps; use partial', { path: '$.gaps' });
  requireCond(status !== 'running' || jobRef !== null, 'E_BAD_MANIFEST', 'running requires job_ref', { path: '$.job_ref' });
  requireCond(status !== 'empty' || (gaps.length === 0 && isEmptyData(data)), 'E_BAD_MANIFEST', 'empty means covered and genuinely no results', { path: '$.data' });

  const out = {
    schema_version: schemaVersion,
    capability_protocol: capProto,
    plugin_id: pluginId,
    version,
    installation_id: installationId,
    generation,
    raw_provider_id: obj.raw_provider_id,
    raw_server_id: obj.raw_server_id,
    raw_tool_name: obj.raw_tool_name,
    status,
    transport_ok: transportOk,
    data,
    evidence_refs: evidenceRefs,
    gaps,
    usage_refs: usageRefs,
    job_ref: jobRef,
  };
  if (obj.error !== undefined && obj.error !== null) {
    out.error = validateErrorEnvelope(obj.error);
  }
  return deepFreeze(out);
}

export function validatePluginUiEvent(payload) {
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowed = new Set([
    'contract', 'type', 'session_id', 'run_id', 'activity_id',
    'plugin_id', 'version', 'tool_name', 'generation', 'status',
    'payload', 'seq',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown PluginUiEvent fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.contract === MIMI_UI_CONTRACT, 'E_UNSUPPORTED', `contract must be ${JSON.stringify(MIMI_UI_CONTRACT)}`, { path: '$.contract' });
  requireCond(typeof obj.type === 'string' && PLUGIN_UI_EVENT_TYPE_SET.has(obj.type), 'E_UNSUPPORTED', `Unsupported mimi-ui/1 plugin event type ${JSON.stringify(obj.type)}`, { path: '$.type' });
  const sessionId = requireNonblankStr(obj.session_id, '$.session_id', { maxLen: 128 });
  const runId = requireNonblankStr(obj.run_id, '$.run_id', { maxLen: 128 });
  const activityId = requireNonblankStr(obj.activity_id, '$.activity_id', { maxLen: 128 });
  const pluginId = validatePluginId(obj.plugin_id, '$.plugin_id');
  const version = validateSemver(obj.version, '$.version');
  const toolName = requireNonblankStr(obj.tool_name, '$.tool_name', { maxLen: 128 });
  requireCond(RAW_CAPABILITY_NAME_RE.test(toolName), 'E_BAD_MANIFEST', 'Invalid tool_name', { path: '$.tool_name' });
  const generation = requireInt(obj.generation, '$.generation', { minValue: 1 });
  requireCond(typeof obj.status === 'string' && PLUGIN_ACTIVITY_STATUS_SET.has(obj.status), 'E_BAD_MANIFEST', `Unsupported plugin activity status ${JSON.stringify(obj.status)}`, { path: '$.status' });
  const rawInner = requireObject(obj.payload ?? {}, '$.payload');
  const dropKeys = new Set([...SECRET_FIELD_NAMES, ...HIDDEN_REASONING_KEYS]);
  const safeInner = redactSecrets(rawInner, { dropKeys });
  const out = {
    contract: MIMI_UI_CONTRACT,
    type: obj.type,
    session_id: sessionId,
    run_id: runId,
    activity_id: activityId,
    plugin_id: pluginId,
    version,
    tool_name: toolName,
    generation,
    status: obj.status,
    payload: {
      ...safeInner,
      activity_id: activityId,
      plugin_id: pluginId,
      version,
      tool: toolName,
      tool_name: toolName,
      generation,
      status: obj.status,
    },
  };
  if (obj.seq !== undefined && obj.seq !== null) {
    out.seq = requireInt(obj.seq, '$.seq', { minValue: 0 });
  }
  return deepFreeze(out);
}

export function validateMcpAppBridgeMessage(payload, { expectedScope = null, disposed = false } = {}) {
  if (disposed) {
    throw new PluginContractError('E_GRANT_REVOKED', 'MCP Apps bridge has been disposed and no longer accepts messages', { path: '$' });
  }
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowed = new Set([
    'jsonrpc', 'protocol_version', 'id', 'method',
    'server_id', 'tool_name', 'session_id', 'run_id', 'generation',
    'sandbox', 'resource_uri', 'params',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown MCP Apps bridge fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.jsonrpc === '2.0', 'E_BAD_MANIFEST', "jsonrpc must be '2.0'", { path: '$.jsonrpc' });
  requireCond(obj.protocol_version === MCP_APP_PROTOCOL_VERSION, 'E_UNSUPPORTED', `MCP Apps bridge protocol_version must be ${JSON.stringify(MCP_APP_PROTOCOL_VERSION)}`, { path: '$.protocol_version' });

  const method = requireNonblankStr(obj.method, '$.method', { maxLen: 64 });
  if (
    ['tools/call', 'tools/list', 'resources/read', 'core/command'].includes(method)
    || method.startsWith('core/')
    || method.startsWith('authority/')
    || method.startsWith('host/')
  ) {
    throw new PluginContractError('E_GRANT_DENIED', `Direct unbrokered RPC method ${JSON.stringify(method)} is forbidden on MCP Apps bridge`, { path: '$.method' });
  }
  if (!MCP_APP_METHOD_SET.has(method)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported MCP Apps bridge method ${JSON.stringify(method)}`, { path: '$.method' });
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
    const tokens = sb.split(/\s+/).map((t) => t.trim().toLowerCase()).filter(Boolean);
    requireCond(tokens.length > 0, 'E_BAD_MANIFEST', 'sandbox must not be empty', { path: '$.sandbox' });
    for (const tok of tokens) {
      if (FORBIDDEN_SB_SET.has(tok)) {
        throw new PluginContractError('E_GRANT_DENIED', `Forbidden iframe sandbox token ${JSON.stringify(tok)}`, { path: '$.sandbox' });
      }
      if (!ALLOWED_SB_SET.has(tok)) {
        throw new PluginContractError('E_UNSUPPORTED', `Unsupported iframe sandbox token ${JSON.stringify(tok)}`, { path: '$.sandbox' });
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
    requireNonblankStr(params.action_id, '$.params.action_id', { maxLen: 128 });
  } else if (method === 'ui/tool_result') {
    requireCond(typeof params.status === 'string' && CAPABILITY_STATUS_SET.has(params.status), 'E_BAD_MANIFEST', 'ui/tool_result params.status must be a capability/v1 status', { path: '$.params.status' });
  }

  if (expectedScope !== null) {
    if (generation !== expectedScope.generation) {
      throw new PluginContractError('E_STALE_GENERATION', 'MCP Apps bridge message generation does not match active scope', { path: '$.generation' });
    }
    if (
      serverId !== expectedScope.server_id
      || toolName !== expectedScope.tool_name
      || sessionId !== expectedScope.session_id
      || runId !== expectedScope.run_id
    ) {
      throw new PluginContractError('E_GRANT_DENIED', 'MCP Apps bridge message scope mismatch (cross-session/server/tool denied)', { path: '$' });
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
