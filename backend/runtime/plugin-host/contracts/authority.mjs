// SEAM-V17P Authority, HostIdentity Mapping, and Binding Stripping (JS/ESM)
// Mirrors adapters/plugin_gateway/contracts/authority.py 1-to-1.

import {
  FORBIDDEN_PROTO_KEYS,
  PluginContractError,
  checkJsonValue,
  deepFreeze,
  requireBool,
  requireCond,
  requireInt,
  requireIsoTimestamp,
  requireNonblankStr,
  requireObject,
} from './errors.mjs';
import {
  RAW_CAPABILITY_NAME_RE,
  SUPPORTED_GRANT_SCOPES,
  validatePluginId,
  validateSemver,
} from './manifest.mjs';

export const CAPABILITY_HOST_BINDING_FIELDS = Object.freeze([
  'owner', 'owner_id', 'owner_ref', 'chat', 'chat_id',
  'task_ref', 'credential_ref', 'budget', 'permissions', 'permission',
  'account_ref', 'request_key', 'authorization', 'auth_scope', 'paid_budget',
]);

export const PLUGIN_HOST_BINDING_FIELDS = new Set([
  ...CAPABILITY_HOST_BINDING_FIELDS,
  'binding_ref', 'profile', 'role', '_meta',
  'principal', 'account', 'task_scope', 'generation',
  'installation_id', 'session_token', 'host_identity',
  'raw_provider_id', 'raw_server_id', 'raw_tool_name',
  'grant_id', 'plugin_version',
]);

const GRANT_SCOPE_SET = new Set(SUPPORTED_GRANT_SCOPES);

export function stripPluginModelBindings(payload) {
  checkJsonValue(payload, '$', { code: 'E_BAD_MANIFEST' });
  const walk = (node) => {
    if (Array.isArray(node)) return node.map(walk);
    if (node && typeof node === 'object') {
      const out = {};
      for (const [k, v] of Object.entries(node)) {
        if (PLUGIN_HOST_BINDING_FIELDS.has(k) || FORBIDDEN_PROTO_KEYS.has(k)) continue;
        out[k] = walk(v);
      }
      return out;
    }
    return node;
  };
  return walk(payload);
}

export function assertNoModelAuthorityClaims(rawArgs, path = '$.arguments') {
  checkJsonValue(rawArgs, path, { code: 'E_BAD_MANIFEST' });
  if (Array.isArray(rawArgs)) {
    rawArgs.forEach((item, idx) => assertNoModelAuthorityClaims(item, `${path}[${idx}]`));
    return;
  }
  if (rawArgs && typeof rawArgs === 'object') {
    for (const [k, v] of Object.entries(rawArgs)) {
      if (PLUGIN_HOST_BINDING_FIELDS.has(k)) {
        throw new PluginContractError(
          'E_GRANT_DENIED',
          `Model arguments must not carry host binding field ${JSON.stringify(k)}`,
          { path: `${path}.${k}` },
        );
      }
      assertNoModelAuthorityClaims(v, `${path}.${k}`);
    }
  }
}

export function validateHostIdentity(payload, path = '$.host_identity') {
  const obj = requireObject(payload, path);
  const expected = ['account', 'generation', 'principal', 'profile', 'task_scope'];
  const actual = Object.keys(obj).sort();
  if (actual.length !== expected.length || actual.some((k, i) => k !== expected[i])) {
    throw new PluginContractError('E_BAD_MANIFEST', 'HostIdentity fields mismatch', { path });
  }
  return deepFreeze({
    principal: requireNonblankStr(obj.principal, `${path}.principal`, { maxLen: 256 }),
    profile: requireNonblankStr(obj.profile, `${path}.profile`, { maxLen: 128 }),
    account: requireNonblankStr(obj.account, `${path}.account`, { maxLen: 256 }),
    task_scope: requireNonblankStr(obj.task_scope, `${path}.task_scope`, { maxLen: 256 }),
    generation: requireInt(obj.generation, `${path}.generation`, { minValue: 1 }),
  });
}

function validateRawId(value, path) {
  const str = requireNonblankStr(value, path, { maxLen: 128 });
  requireCond(RAW_CAPABILITY_NAME_RE.test(str), 'E_BAD_MANIFEST', 'Raw identity component must be a valid identifier', { path });
  return str;
}

export function authorityKeyOf(record) {
  const hi = record.host_identity;
  return JSON.stringify([
    hi.principal,
    hi.profile,
    hi.account,
    hi.task_scope,
    hi.generation,
    record.installation_id,
    record.plugin_id,
    record.version,
    record.generation,
    record.raw_provider_id,
    record.raw_server_id,
    record.raw_tool_name,
  ]);
}

export function validatePluginCapabilityBinding(payload, path = '$') {
  const obj = requireObject(payload, path);
  checkJsonValue(obj, path);
  const allowed = new Set([
    'host_identity', 'installation_id', 'plugin_id', 'version', 'generation',
    'raw_provider_id', 'raw_server_id', 'raw_tool_name', 'display_alias',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown binding fields: ${unknown.sort().join(', ')}`, { path });
  }
  const out = {
    host_identity: validateHostIdentity(obj.host_identity, `${path}.host_identity`),
    installation_id: requireNonblankStr(obj.installation_id, `${path}.installation_id`, { maxLen: 128 }),
    plugin_id: validatePluginId(obj.plugin_id, `${path}.plugin_id`),
    version: validateSemver(obj.version, `${path}.version`),
    generation: requireInt(obj.generation, `${path}.generation`, { minValue: 1 }),
    raw_provider_id: validateRawId(obj.raw_provider_id, `${path}.raw_provider_id`),
    raw_server_id: validateRawId(obj.raw_server_id, `${path}.raw_server_id`),
    raw_tool_name: validateRawId(obj.raw_tool_name, `${path}.raw_tool_name`),
  };
  if (obj.display_alias !== undefined && obj.display_alias !== null) {
    out.display_alias = requireNonblankStr(obj.display_alias, `${path}.display_alias`, { maxLen: 128 });
  }
  return deepFreeze(out);
}

export function validateCapabilityGrant(payload, path = '$') {
  const obj = requireObject(payload, path);
  checkJsonValue(obj, path);
  const allowed = new Set([
    'grant_id', 'host_identity', 'installation_id', 'plugin_id', 'version',
    'generation', 'raw_provider_id', 'raw_server_id', 'raw_tool_name',
    'scopes', 'issued_at', 'expires_at', 'revoked',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown grant fields: ${unknown.sort().join(', ')}`, { path });
  }
  requireCond(Array.isArray(obj.scopes) && obj.scopes.length > 0, 'E_BAD_MANIFEST', 'scopes must be non-empty', { path: `${path}.scopes` });
  const scopes = obj.scopes.map((s, idx) => {
    requireCond(typeof s === 'string' && GRANT_SCOPE_SET.has(s), 'E_UNSUPPORTED', `Unsupported scope ${JSON.stringify(s)}`, { path: `${path}.scopes[${idx}]` });
    return s;
  });
  const issuedAt = requireIsoTimestamp(obj.issued_at, `${path}.issued_at`);
  const expiresAt = requireIsoTimestamp(obj.expires_at, `${path}.expires_at`);
  requireCond(Date.parse(expiresAt) > Date.parse(issuedAt), 'E_BAD_MANIFEST', 'expires_at must be after issued_at', { path: `${path}.expires_at` });
  const revoked = Object.hasOwn(obj, 'revoked') ? requireBool(obj.revoked, `${path}.revoked`) : false;
  return deepFreeze({
    grant_id: requireNonblankStr(obj.grant_id, `${path}.grant_id`, { maxLen: 128 }),
    host_identity: validateHostIdentity(obj.host_identity, `${path}.host_identity`),
    installation_id: requireNonblankStr(obj.installation_id, `${path}.installation_id`, { maxLen: 128 }),
    plugin_id: validatePluginId(obj.plugin_id, `${path}.plugin_id`),
    version: validateSemver(obj.version, `${path}.version`),
    generation: requireInt(obj.generation, `${path}.generation`, { minValue: 1 }),
    raw_provider_id: validateRawId(obj.raw_provider_id, `${path}.raw_provider_id`),
    raw_server_id: validateRawId(obj.raw_server_id, `${path}.raw_server_id`),
    raw_tool_name: validateRawId(obj.raw_tool_name, `${path}.raw_tool_name`),
    scopes,
    issued_at: issuedAt,
    expires_at: expiresAt,
    revoked,
  });
}

export function authorizeInvocation(
  bindingPayload,
  grantPayload,
  { currentHostIdentity, currentInstallationGeneration, requiredScope = 'tool.invoke', now = null },
) {
  const binding = validatePluginCapabilityBinding(bindingPayload);
  const grant = validateCapabilityGrant(grantPayload);
  const currentHost = validateHostIdentity(currentHostIdentity, '$.current_host_identity');
  requireInt(currentInstallationGeneration, '$.current_installation_generation', { minValue: 1 });

  if (grant.revoked) {
    throw new PluginContractError('E_GRANT_REVOKED', 'Capability grant has been revoked');
  }
  if (
    binding.host_identity.principal !== currentHost.principal
    || binding.host_identity.profile !== currentHost.profile
    || binding.host_identity.account !== currentHost.account
    || binding.host_identity.task_scope !== currentHost.task_scope
  ) {
    throw new PluginContractError('E_GRANT_DENIED', 'Host identity scope mismatch');
  }
  if (binding.host_identity.generation !== currentHost.generation) {
    throw new PluginContractError('E_STALE_GENERATION', 'Stale host identity generation (ABA fenced)');
  }
  if (binding.generation !== currentInstallationGeneration || grant.generation !== currentInstallationGeneration) {
    throw new PluginContractError('E_STALE_GENERATION', 'Stale plugin installation generation');
  }
  if (authorityKeyOf(binding) !== authorityKeyOf(grant)) {
    throw new PluginContractError('E_GRANT_DENIED', 'Raw capability binding does not match active grant');
  }
  if (!grant.scopes.includes(requiredScope)) {
    throw new PluginContractError('E_GRANT_DENIED', `Required scope ${JSON.stringify(requiredScope)} not present in grant`);
  }
  const nowMs = now === null ? Date.now() : Date.parse(requireIsoTimestamp(now, '$.now'));
  if (nowMs >= Date.parse(grant.expires_at)) {
    throw new PluginContractError('E_AUTH_EXPIRED', 'Capability grant has expired');
  }
  return authorityKeyOf(binding);
}
