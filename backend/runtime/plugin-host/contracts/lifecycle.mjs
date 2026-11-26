// SEAM-V17P Lifecycle State Machines, InstallPlan, ApplyResult, and Readiness (JS/ESM)
// Mirrors adapters/plugin_gateway/contracts/lifecycle.py 1-to-1.

import crypto from 'node:crypto';
import {
  CONTRACT_VERSION,
  PluginContractError,
  canonicalJson,
  checkJsonValue,
  deepFreeze,
  requireBool,
  requireCond,
  requireInt,
  requireIsoTimestamp,
  requireNonblankStr,
  requireObject,
  validateErrorEnvelope,
} from './errors.mjs';
import {
  SUPPORTED_GRANT_SCOPES,
  SUPPORTED_SOURCE_KINDS,
  validatePluginId,
  validateSemver,
  validateSourceRef,
} from './manifest.mjs';

export const PACKAGE_STATES = Object.freeze(['absent', 'staged', 'installed_disabled', 'removing']);
export const RUNTIME_STATES = Object.freeze([
  'stopped', 'starting', 'auth_required', 'ready',
  'degraded', 'stopping', 'failed', 'unknown',
]);
export const PROJECTION_FLAGS = Object.freeze(['incompatible', 'revoked']);
export const OPERATION_KINDS = Object.freeze(['install', 'update', 'remove']);

const PACKAGE_STATE_SET = new Set(PACKAGE_STATES);
const RUNTIME_STATE_SET = new Set(RUNTIME_STATES);
const PROJECTION_FLAG_SET = new Set(PROJECTION_FLAGS);
const OPERATION_KIND_SET = new Set(OPERATION_KINDS);
const GRANT_SCOPE_SET = new Set(SUPPORTED_GRANT_SCOPES);
const SOURCE_KIND_SET = new Set(SUPPORTED_SOURCE_KINDS);

export const PACKAGE_TRANSITIONS = Object.freeze({
  absent: Object.freeze(['staged']),
  staged: Object.freeze(['installed_disabled', 'absent']),
  installed_disabled: Object.freeze(['staged', 'removing', 'installed_disabled']),
  removing: Object.freeze(['absent', 'installed_disabled']),
});

export const RUNTIME_TRANSITIONS = Object.freeze({
  stopped: Object.freeze(['starting', 'auth_required', 'unknown']),
  starting: Object.freeze(['ready', 'auth_required', 'degraded', 'failed', 'stopping', 'stopped', 'unknown']),
  auth_required: Object.freeze(['starting', 'stopping', 'stopped', 'failed', 'unknown']),
  ready: Object.freeze(['degraded', 'auth_required', 'stopping', 'failed', 'unknown']),
  degraded: Object.freeze(['ready', 'auth_required', 'stopping', 'failed', 'unknown']),
  stopping: Object.freeze(['stopped', 'failed', 'unknown']),
  failed: Object.freeze(['starting', 'stopping', 'stopped', 'unknown']),
  unknown: Object.freeze(['stopped', 'starting', 'auth_required', 'ready', 'degraded', 'stopping', 'failed']),
});

export const IDEMPOTENCY_KEY_RE = /^[A-Za-z0-9._:-]{8,128}$/;
export const PLAN_DIGEST_RE = /^sha256:[0-9a-f]{64}$/;

export function validatePackageTransition(currentState, targetState) {
  if (!PACKAGE_STATE_SET.has(currentState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown package state ${JSON.stringify(currentState)}`, { path: '$.current_state' });
  }
  if (!PACKAGE_STATE_SET.has(targetState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown package state ${JSON.stringify(targetState)}`, { path: '$.target_state' });
  }
  if (!PACKAGE_TRANSITIONS[currentState].includes(targetState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Illegal package transition ${JSON.stringify(currentState)} -> ${JSON.stringify(targetState)}`, { path: '$.target_state' });
  }
  return true;
}

export function validateRuntimeTransition(currentState, targetState) {
  if (!RUNTIME_STATE_SET.has(currentState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown runtime state ${JSON.stringify(currentState)}`, { path: '$.current_state' });
  }
  if (!RUNTIME_STATE_SET.has(targetState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown runtime state ${JSON.stringify(targetState)}`, { path: '$.target_state' });
  }
  if (!RUNTIME_TRANSITIONS[currentState].includes(targetState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Illegal runtime transition ${JSON.stringify(currentState)} -> ${JSON.stringify(targetState)}`, { path: '$.target_state' });
  }
  return true;
}

export function validateReadinessEvidence(payload, path = '$.readiness_evidence') {
  const obj = requireObject(payload, path);
  const allowed = new Set([
    'package_state', 'enabled', 'compatible', 'active_grant',
    'healthy_probe', 'callable_capabilities', 'probe_observed_at',
    'projection_flags', 'metadata_only',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown ReadinessEvidence fields: ${unknown.sort().join(', ')}`, { path });
  }
  requireCond(typeof obj.package_state === 'string' && PACKAGE_STATE_SET.has(obj.package_state), 'E_BAD_MANIFEST', `Unknown package_state ${JSON.stringify(obj.package_state)}`, { path: `${path}.package_state` });
  const enabled = requireBool(obj.enabled, `${path}.enabled`);
  const compatible = requireBool(obj.compatible, `${path}.compatible`);
  const activeGrant = requireBool(obj.active_grant, `${path}.active_grant`);
  const healthyProbe = requireBool(obj.healthy_probe, `${path}.healthy_probe`);
  const metadataOnly = Object.hasOwn(obj, 'metadata_only') ? requireBool(obj.metadata_only, `${path}.metadata_only`) : false;
  requireCond(Array.isArray(obj.callable_capabilities), 'E_BAD_MANIFEST', 'callable_capabilities must be an array', { path: `${path}.callable_capabilities` });
  const callableCaps = obj.callable_capabilities.map((cap, idx) => requireNonblankStr(cap, `${path}.callable_capabilities[${idx}]`, { maxLen: 128 }));
  const rawFlags = Object.hasOwn(obj, 'projection_flags') ? obj.projection_flags : [];
  requireCond(Array.isArray(rawFlags), 'E_BAD_MANIFEST', 'projection_flags must be an array', { path: `${path}.projection_flags` });
  const projectionFlags = rawFlags.map((flag, idx) => {
    requireCond(typeof flag === 'string' && PROJECTION_FLAG_SET.has(flag), 'E_BAD_MANIFEST', `Unknown projection flag ${JSON.stringify(flag)}`, { path: `${path}.projection_flags[${idx}]` });
    return flag;
  });
  const out = {
    package_state: obj.package_state,
    enabled,
    compatible,
    active_grant: activeGrant,
    healthy_probe: healthyProbe,
    callable_capabilities: callableCaps,
    projection_flags: projectionFlags,
    metadata_only: metadataOnly,
  };
  if (obj.probe_observed_at !== undefined && obj.probe_observed_at !== null) {
    out.probe_observed_at = requireIsoTimestamp(obj.probe_observed_at, `${path}.probe_observed_at`);
  }
  return deepFreeze(out);
}

export function evaluateReadiness(evidence) {
  const ev = validateReadinessEvidence(evidence);
  if (ev.metadata_only) return { ready: false, errorCode: 'E_HEALTH_FAILED' };
  if (ev.package_state !== 'installed_disabled') return { ready: false, errorCode: 'E_NOT_INSTALLED' };
  if (!ev.enabled) return { ready: false, errorCode: 'E_GRANT_DENIED' };
  if (ev.projection_flags.includes('incompatible') || !ev.compatible) return { ready: false, errorCode: 'E_UNSUPPORTED' };
  if (ev.projection_flags.includes('revoked')) return { ready: false, errorCode: 'E_GRANT_REVOKED' };
  if (!ev.active_grant) return { ready: false, errorCode: 'E_GRANT_DENIED' };
  if (!ev.healthy_probe || !ev.probe_observed_at) return { ready: false, errorCode: 'E_HEALTH_FAILED' };
  if (ev.callable_capabilities.length === 0) return { ready: false, errorCode: 'E_HEALTH_FAILED' };
  return { ready: true, errorCode: null };
}

export function assertRuntimeStateConsistent(runtimeState, evidence) {
  if (!RUNTIME_STATE_SET.has(runtimeState)) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown runtime_state ${JSON.stringify(runtimeState)}`, { path: '$.runtime_state' });
  }
  if (runtimeState === 'ready') {
    const res = evaluateReadiness(evidence);
    if (!res.ready) {
      throw new PluginContractError(
        res.errorCode || 'E_HEALTH_FAILED',
        'Runtime state cannot be READY without compatible installed version, active grant, healthy probe, and callable capabilities',
        { path: '$.runtime_state' },
      );
    }
  }
}

export function computePlanDigest({
  operation,
  plugin_id,
  target_version = null,
  source_kind = null,
  source_ref = null,
  idempotency_key,
  expected_generation,
  requires_build_script,
  required_grants = [],
}) {
  const payload = {
    schema_version: CONTRACT_VERSION,
    operation,
    plugin_id,
    target_version: target_version ?? null,
    source_kind: source_kind ?? null,
    source_ref: source_ref ?? null,
    idempotency_key,
    expected_generation,
    requires_build_script,
    required_grants: [...required_grants],
  };
  const digest = crypto.createHash('sha256').update(canonicalJson(payload), 'utf8').digest('hex');
  return `sha256:${digest}`;
}

export function validateInstallPlan(payload) {
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowed = new Set([
    'schema_version', 'plan_id', 'operation', 'plugin_id', 'target_version',
    'source_kind', 'source_ref', 'idempotency_key', 'expected_generation',
    'requires_build_script', 'required_grants',
    'install_approved', 'build_script_approved', 'grant_approved', 'plan_digest',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown InstallPlan fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.schema_version === CONTRACT_VERSION, 'E_BAD_MANIFEST', `schema_version must equal ${JSON.stringify(CONTRACT_VERSION)}`, { path: '$.schema_version' });
  const planId = requireNonblankStr(obj.plan_id, '$.plan_id', { maxLen: 128 });
  requireCond(typeof obj.operation === 'string' && OPERATION_KIND_SET.has(obj.operation), 'E_BAD_MANIFEST', `Unknown operation ${JSON.stringify(obj.operation)}`, { path: '$.operation' });
  const pluginId = validatePluginId(obj.plugin_id, '$.plugin_id');
  const idem = requireNonblankStr(obj.idempotency_key, '$.idempotency_key', { maxLen: 128 });
  requireCond(IDEMPOTENCY_KEY_RE.test(idem), 'E_BAD_MANIFEST', 'idempotency_key must match ^[A-Za-z0-9._:-]{8,128}$', { path: '$.idempotency_key' });
  const expectedGen = requireInt(obj.expected_generation, '$.expected_generation', { minValue: 0 });
  const requiresBuild = requireBool(obj.requires_build_script, '$.requires_build_script');
  const installApproved = requireBool(obj.install_approved, '$.install_approved');
  const buildApproved = requireBool(obj.build_script_approved, '$.build_script_approved');
  const grantApproved = requireBool(obj.grant_approved, '$.grant_approved');
  const rawGrants = Object.hasOwn(obj, 'required_grants') ? obj.required_grants : [];
  requireCond(Array.isArray(rawGrants), 'E_BAD_MANIFEST', 'required_grants must be an array', { path: '$.required_grants' });
  const requiredGrants = rawGrants.map((g, idx) => {
    requireCond(typeof g === 'string' && GRANT_SCOPE_SET.has(g), 'E_UNSUPPORTED', `Unsupported required_grant ${JSON.stringify(g)}`, { path: `$.required_grants[${idx}]` });
    return g;
  });

  let targetVersion = null;
  let sourceKind = null;
  let sourceRef = null;
  if (obj.operation === 'install' || obj.operation === 'update') {
    requireCond(obj.target_version !== undefined && obj.target_version !== null, 'E_BAD_MANIFEST', 'target_version required for install/update', { path: '$.target_version' });
    targetVersion = validateSemver(obj.target_version, '$.target_version');
    requireCond(typeof obj.source_kind === 'string' && SOURCE_KIND_SET.has(obj.source_kind), 'E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(obj.source_kind)}`, { path: '$.source_kind' });
    sourceKind = obj.source_kind;
    sourceRef = validateSourceRef(obj.source_ref, '$.source_ref');
    requireCond(sourceRef.kind === sourceKind, 'E_BAD_MANIFEST', 'source_ref.kind must match source_kind', { path: '$.source_ref.kind' });
    if (obj.operation === 'update') {
      requireCond(expectedGen >= 1, 'E_STALE_GENERATION', 'update requires expected_generation >= 1', { path: '$.expected_generation' });
    }
  } else if (obj.operation === 'remove') {
    requireCond(expectedGen >= 1, 'E_STALE_GENERATION', 'remove requires expected_generation >= 1', { path: '$.expected_generation' });
    requireCond(!requiresBuild, 'E_BAD_MANIFEST', 'remove operation cannot require build scripts', { path: '$.requires_build_script' });
  }

  const computed = computePlanDigest({
    operation: obj.operation,
    plugin_id: pluginId,
    target_version: targetVersion,
    source_kind: sourceKind,
    source_ref: sourceRef,
    idempotency_key: idem,
    expected_generation: expectedGen,
    requires_build_script: requiresBuild,
    required_grants: requiredGrants,
  });

  if (obj.plan_digest !== undefined && obj.plan_digest !== null) {
    const dig = requireNonblankStr(obj.plan_digest, '$.plan_digest', { maxLen: 128 });
    requireCond(PLAN_DIGEST_RE.test(dig), 'E_BAD_MANIFEST', 'Invalid plan_digest format', { path: '$.plan_digest' });
    if (dig !== computed) {
      throw new PluginContractError('E_BAD_MANIFEST', 'plan_digest does not match canonical plan fields', { path: '$.plan_digest' });
    }
  }

  const out = {
    schema_version: CONTRACT_VERSION,
    plan_id: planId,
    operation: obj.operation,
    plugin_id: pluginId,
    idempotency_key: idem,
    expected_generation: expectedGen,
    requires_build_script: requiresBuild,
    required_grants: requiredGrants,
    install_approved: installApproved,
    build_script_approved: buildApproved,
    grant_approved: grantApproved,
    plan_digest: computed,
  };
  if (targetVersion !== null) out.target_version = targetVersion;
  if (sourceKind !== null) out.source_kind = sourceKind;
  if (sourceRef !== null) out.source_ref = sourceRef;
  return deepFreeze(out);
}

export function validatePlanForApply(plan, { currentGeneration }) {
  const validPlan = validateInstallPlan(plan);
  requireInt(currentGeneration, '$.current_generation', { minValue: 0 });
  if (validPlan.expected_generation !== currentGeneration) {
    throw new PluginContractError(
      'E_STALE_GENERATION',
      `Expected generation ${validPlan.expected_generation} does not match current generation ${currentGeneration}`,
      { path: '$.expected_generation' },
    );
  }
  if (!validPlan.install_approved) {
    throw new PluginContractError(
      'E_GRANT_DENIED',
      'Explicit install_approved=true is required to apply package operation',
      { path: '$.install_approved' },
    );
  }
  if (validPlan.requires_build_script && !validPlan.build_script_approved) {
    throw new PluginContractError(
      'E_GRANT_DENIED',
      'Separate build_script_approved=true is required when package requires build scripts',
      { path: '$.build_script_approved' },
    );
  }
  return validPlan;
}

export function validateActivationApproval(plan) {
  const validPlan = validateInstallPlan(plan);
  if (!validPlan.grant_approved) {
    throw new PluginContractError(
      'E_GRANT_DENIED',
      'Separate grant_approved=true is required before enabling or activating plugin',
      { path: '$.grant_approved' },
    );
  }
  return validPlan;
}

export function validateApplyResult(payload) {
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowed = new Set([
    'schema_version', 'plan_id', 'operation', 'plugin_id', 'idempotency_key',
    'applied', 'previous_generation', 'new_generation', 'package_state',
    'runtime_state', 'projection_flags', 'active_version', 'rollback_version',
    'error', 'reconciled_at',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown ApplyResult fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.schema_version === CONTRACT_VERSION, 'E_BAD_MANIFEST', `schema_version must equal ${JSON.stringify(CONTRACT_VERSION)}`, { path: '$.schema_version' });
  const planId = requireNonblankStr(obj.plan_id, '$.plan_id', { maxLen: 128 });
  requireCond(typeof obj.operation === 'string' && OPERATION_KIND_SET.has(obj.operation), 'E_BAD_MANIFEST', `Unknown operation ${JSON.stringify(obj.operation)}`, { path: '$.operation' });
  const pluginId = validatePluginId(obj.plugin_id, '$.plugin_id');
  const idem = requireNonblankStr(obj.idempotency_key, '$.idempotency_key', { maxLen: 128 });
  requireCond(IDEMPOTENCY_KEY_RE.test(idem), 'E_BAD_MANIFEST', 'Invalid idempotency_key', { path: '$.idempotency_key' });
  const applied = requireBool(obj.applied, '$.applied');
  const prevGen = requireInt(obj.previous_generation, '$.previous_generation', { minValue: 0 });
  const newGen = requireInt(obj.new_generation, '$.new_generation', { minValue: 0 });
  const errorEnv = obj.error !== undefined && obj.error !== null ? validateErrorEnvelope(obj.error) : null;
  if (applied) {
    requireCond(newGen === prevGen + 1, 'E_STALE_GENERATION', 'Applied result must advance generation by exactly 1', { path: '$.new_generation' });
    requireCond(errorEnv === null, 'E_BAD_MANIFEST', 'Applied result must not carry an error envelope', { path: '$.error' });
  } else {
    requireCond(newGen === prevGen, 'E_STALE_GENERATION', 'Unapplied result must preserve previous_generation', { path: '$.new_generation' });
    requireCond(errorEnv !== null, 'E_BAD_MANIFEST', 'Unapplied result must carry a sanitized error envelope', { path: '$.error' });
  }
  requireCond(typeof obj.package_state === 'string' && PACKAGE_STATE_SET.has(obj.package_state), 'E_BAD_MANIFEST', `Unknown package_state ${JSON.stringify(obj.package_state)}`, { path: '$.package_state' });
  requireCond(typeof obj.runtime_state === 'string' && RUNTIME_STATE_SET.has(obj.runtime_state), 'E_BAD_MANIFEST', `Unknown runtime_state ${JSON.stringify(obj.runtime_state)}`, { path: '$.runtime_state' });
  if (applied && obj.operation === 'install') {
    requireCond(obj.package_state === 'installed_disabled', 'E_BAD_MANIFEST', 'Freshly installed plugin must commit in installed_disabled package state', { path: '$.package_state' });
    requireCond(obj.runtime_state === 'stopped', 'E_BAD_MANIFEST', 'Freshly installed plugin must remain stopped until explicitly granted and activated', { path: '$.runtime_state' });
  }
  const reconciledAt = requireIsoTimestamp(obj.reconciled_at, '$.reconciled_at');
  const rawFlags = Object.hasOwn(obj, 'projection_flags') ? obj.projection_flags : [];
  requireCond(Array.isArray(rawFlags), 'E_BAD_MANIFEST', 'projection_flags must be an array', { path: '$.projection_flags' });
  const flags = rawFlags.map((flag, idx) => {
    requireCond(typeof flag === 'string' && PROJECTION_FLAG_SET.has(flag), 'E_BAD_MANIFEST', `Unknown projection flag ${JSON.stringify(flag)}`, { path: `$.projection_flags[${idx}]` });
    return flag;
  });
  const out = {
    schema_version: CONTRACT_VERSION,
    plan_id: planId,
    operation: obj.operation,
    plugin_id: pluginId,
    idempotency_key: idem,
    applied,
    previous_generation: prevGen,
    new_generation: newGen,
    package_state: obj.package_state,
    runtime_state: obj.runtime_state,
    projection_flags: flags,
    reconciled_at: reconciledAt,
  };
  if (obj.active_version !== undefined && obj.active_version !== null) {
    out.active_version = validateSemver(obj.active_version, '$.active_version');
  }
  if (obj.rollback_version !== undefined && obj.rollback_version !== null) {
    out.rollback_version = validateSemver(obj.rollback_version, '$.rollback_version');
  }
  if (errorEnv !== null) out.error = errorEnv;
  return deepFreeze(out);
}
