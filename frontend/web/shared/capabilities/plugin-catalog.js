// V17P-W09: Shared Plugin Catalog, Truthful State Normalization & Badge Projection.
// Strictly mirrors SEAM-V17P frozen contracts (runtime/plugin-host/contracts/{lifecycle,manifest,errors}.mjs)
// using browser-safe ES module primitives (zero Node built-ins) while preserving existing
// SEAM-04 CN / Global presets and connectors in ./catalog.js.

import {
  CATALOG_PRESETS,
  ENTRY_PRESETS,
  AUTH_MODES,
  AVAILABILITY_STATES,
  CONNECTION_STATES,
  OFFICIAL_SHARED_AUTH_PROVIDERS,
  MANUAL_FALLBACK_URLS,
  DEFAULT_CAPABILITY_CATALOG,
  resolveProviderAvailability,
  queryConnectionStatus,
  buildCapabilityCatalog,
  buildAuthQueue,
} from './catalog.js';
import { resolveIcon } from '../icons/resolve.js';

export {
  CATALOG_PRESETS,
  ENTRY_PRESETS,
  AUTH_MODES,
  AVAILABILITY_STATES,
  CONNECTION_STATES,
  OFFICIAL_SHARED_AUTH_PROVIDERS,
  MANUAL_FALLBACK_URLS,
  DEFAULT_CAPABILITY_CATALOG,
  resolveProviderAvailability,
  queryConnectionStatus,
  buildCapabilityCatalog,
  buildAuthQueue,
};

export const CONTRACT_VERSION = 'v17p-plugin-contract/1';

export const PACKAGE_STATES = Object.freeze([
  'absent',
  'staged',
  'installed_disabled',
  'removing',
]);

export const RUNTIME_STATES = Object.freeze([
  'stopped',
  'starting',
  'auth_required',
  'ready',
  'degraded',
  'stopping',
  'failed',
  'unknown',
]);

export const PROJECTION_FLAGS = Object.freeze([
  'incompatible',
  'revoked',
]);

export const OPERATION_KINDS = Object.freeze([
  'install',
  'update',
  'remove',
]);

export const MARKET_STATES = Object.freeze([
  'ok',
  'stale',
  'unreachable',
  'malformed',
  'oversized',
  'unsupported',
]);

export const SUPPORTED_RUNTIME_KINDS = Object.freeze([
  'mcp',
  'dsh-native',
  'hermes-native',
  'external-agent',
]);

export const SUPPORTED_SOURCE_KINDS = Object.freeze([
  'npm',
  'git',
  'tarball',
  'local',
  'remote_mcp',
  'first_party',
]);

export const SUPPORTED_GRANT_SCOPES = Object.freeze([
  'tool.invoke',
  'resource.read',
  'prompt.read',
  'network.egress',
  'fs.read',
  'fs.write',
  'credential.use',
  'ui.render',
  'process.spawn',
  'build.script',
]);

export const PLUGIN_BADGE_STATES = Object.freeze([
  'READY',
  'INCOMPATIBLE',
  'REVOKED',
  'AUTH_REQUIRED',
  'DEGRADED',
  'FAILED',
  'STARTING',
  'STOPPING',
  'STAGED',
  'REMOVING',
  'INSTALLED_DISABLED',
  'STOPPED',
  'ABSENT',
  'UNKNOWN',
]);

const PACKAGE_STATE_SET = new Set(PACKAGE_STATES);
const RUNTIME_STATE_SET = new Set(RUNTIME_STATES);
const PROJECTION_FLAG_SET = new Set(PROJECTION_FLAGS);
const MARKET_STATE_SET = new Set(MARKET_STATES);
const RUNTIME_KIND_SET = new Set(SUPPORTED_RUNTIME_KINDS);
const SOURCE_KIND_SET = new Set(SUPPORTED_SOURCE_KINDS);
const GRANT_SCOPE_SET = new Set(SUPPORTED_GRANT_SCOPES);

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

const FORBIDDEN_PROTO_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

const SECRET_LITERAL_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
  /\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|id_token|session_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&"',;]+)/gi,
  /\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b/g,
  /-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g,
  /(https?:\/\/)([^/\s:@]+):([^/\s@]+)@/gi,
];

const ISO_TZ_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

const BADGE_META = Object.freeze({
  READY: Object.freeze({ zh: '已就绪', en: 'Ready', tone: 'ok' }),
  INCOMPATIBLE: Object.freeze({ zh: '不兼容', en: 'Incompatible', tone: 'bad' }),
  REVOKED: Object.freeze({ zh: '已撤权', en: 'Revoked', tone: 'bad' }),
  AUTH_REQUIRED: Object.freeze({ zh: '待授权', en: 'Auth / Grant Required', tone: 'busy' }),
  DEGRADED: Object.freeze({ zh: '运行降级', en: 'Degraded', tone: 'busy' }),
  FAILED: Object.freeze({ zh: '运行失败', en: 'Failed', tone: 'bad' }),
  STARTING: Object.freeze({ zh: '启动中', en: 'Starting', tone: 'busy' }),
  STOPPING: Object.freeze({ zh: '停止中', en: 'Stopping', tone: 'muted' }),
  STAGED: Object.freeze({ zh: '已暂存待提交', en: 'Staged', tone: 'busy' }),
  REMOVING: Object.freeze({ zh: '卸载中', en: 'Removing', tone: 'muted' }),
  INSTALLED_DISABLED: Object.freeze({ zh: '已安装 · 未启用', en: 'Installed · Disabled', tone: 'muted' }),
  STOPPED: Object.freeze({ zh: '已停止', en: 'Stopped', tone: 'muted' }),
  ABSENT: Object.freeze({ zh: '未安装', en: 'Not Installed', tone: 'outline' }),
  UNKNOWN: Object.freeze({ zh: '状态未知', en: 'Unknown', tone: 'outline' }),
});

const PACKAGE_STATE_LABELS = Object.freeze({
  absent: Object.freeze({ zh: '未安装', en: 'absent' }),
  staged: Object.freeze({ zh: '暂存中', en: 'staged' }),
  installed_disabled: Object.freeze({ zh: '已安装包', en: 'installed_disabled' }),
  removing: Object.freeze({ zh: '移除中', en: 'removing' }),
});

const RUNTIME_STATE_LABELS = Object.freeze({
  stopped: Object.freeze({ zh: '已停止', en: 'stopped' }),
  starting: Object.freeze({ zh: '启动中', en: 'starting' }),
  auth_required: Object.freeze({ zh: '待认证', en: 'auth_required' }),
  ready: Object.freeze({ zh: '运行就绪', en: 'ready' }),
  degraded: Object.freeze({ zh: '降级', en: 'degraded' }),
  stopping: Object.freeze({ zh: '停止中', en: 'stopping' }),
  failed: Object.freeze({ zh: '故障', en: 'failed' }),
  unknown: Object.freeze({ zh: '未知', en: 'unknown' }),
});

export function containsSecretLiteral(value) {
  if (typeof value !== 'string' || !value) return false;
  return SECRET_LITERAL_PATTERNS.some(re => {
    re.lastIndex = 0;
    return re.test(value);
  });
}

export function sanitizeDisplayText(message, { maxLen = 320 } = {}) {
  if (typeof message !== 'string') return '';
  let out = message;
  out = out.replace(SECRET_LITERAL_PATTERNS[0], 'Bearer [REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[1], '$1$2[REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[2], '[REDACTED]');
  out = out.replace(SECRET_LITERAL_PATTERNS[3], '[REDACTED_PRIVATE_KEY]');
  out = out.replace(SECRET_LITERAL_PATTERNS[4], '[REDACTED_JWT]');
  out = out.replace(SECRET_LITERAL_PATTERNS[5], '$1[REDACTED]@');
  out = out.replace(/[\x00-\x1f\x7f]+/g, ' ').trim();
  if (out.length > maxLen) out = `${out.slice(0, maxLen - 3)}...`;
  return out;
}

export function redactPluginSecrets(value, { dropKeys = SECRET_FIELD_NAMES } = {}) {
  if (typeof value === 'string') return sanitizeDisplayText(value, { maxLen: 4096 });
  if (value === null || value === undefined || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map(item => redactPluginSecrets(item, { dropKeys }));
  const cleaned = {};
  for (const [k, v] of Object.entries(value)) {
    const lower = k.toLowerCase();
    if (dropKeys.has(lower) || FORBIDDEN_PROTO_KEYS.has(k)) continue;
    cleaned[k] = redactPluginSecrets(v, { dropKeys });
  }
  return cleaned;
}

export function stripToolModelBindings(value) {
  if (Array.isArray(value)) return value.map(stripToolModelBindings);
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      if (PLUGIN_HOST_BINDING_FIELDS.has(k) || SECRET_FIELD_NAMES.has(k.toLowerCase()) || FORBIDDEN_PROTO_KEYS.has(k)) {
        continue;
      }
      out[k] = stripToolModelBindings(v);
    }
    return out;
  }
  return value;
}

function isValidIsoTimestamp(value) {
  return typeof value === 'string' && ISO_TZ_RE.test(value) && !Number.isNaN(Date.parse(value));
}

export function derivePluginId(raw) {
  if (!raw || typeof raw !== 'object') return '';
  const direct = raw.plugin_id ?? raw.pluginId ?? raw.id ?? raw.package_name ?? raw.packageName ?? raw.name ?? '';
  const cleaned = String(direct)
    .trim()
    .toLowerCase()
    .replace(/^@/, '')
    .replace(/\//g, '.')
    .replace(/[^a-z0-9._-]+/g, '-')
    .replace(/\.+/g, '.')
    .replace(/^[._-]+|[._-]+$/g, '');
  return cleaned;
}

export function normalizeCompatibility(rawCompat, fallbackSource = {}) {
  const src = rawCompat && typeof rawCompat === 'object' && !Array.isArray(rawCompat) ? rawCompat : {};
  const rawReasons = Array.isArray(src.reasons)
    ? src.reasons
    : Array.isArray(fallbackSource?.incompatibility_reasons)
      ? fallbackSource.incompatibility_reasons
      : [];

  const reasons = rawReasons
    .map(item => {
      if (typeof item === 'string') {
        const msg = sanitizeDisplayText(item);
        return msg ? { code: 'incompatible', field: 'host', expected: '', actual: '', message: msg } : null;
      }
      if (!item || typeof item !== 'object') return null;
      const field = sanitizeDisplayText(String(item.field || item.path || 'host'), { maxLen: 96 });
      const expected = sanitizeDisplayText(String(item.expected ?? ''), { maxLen: 96 });
      const actual = sanitizeDisplayText(String(item.actual ?? ''), { maxLen: 96 });
      const code = sanitizeDisplayText(String(item.code || 'incompatible'), { maxLen: 64 });
      const fallbackMsg = expected && actual
        ? `${field} requires ${expected} (host: ${actual})`
        : expected
          ? `${field}: requires ${expected}`
          : code;
      const message = sanitizeDisplayText(String(item.message || item.reason || fallbackMsg));
      return { code, field, expected, actual, message };
    })
    .filter(Boolean);

  if (reasons.length === 0 && typeof src.reason === 'string' && src.reason.trim()) {
    reasons.push({
      code: sanitizeDisplayText(String(src.code || 'incompatible'), { maxLen: 64 }),
      field: sanitizeDisplayText(String(src.field || 'host'), { maxLen: 96 }),
      expected: '',
      actual: '',
      message: sanitizeDisplayText(src.reason),
    });
  }

  let status = typeof src.status === 'string' ? src.status.trim().toLowerCase() : '';
  let compatible;
  if (typeof src.compatible === 'boolean') {
    compatible = src.compatible;
  } else if (status === 'compatible') {
    compatible = true;
  } else if (status === 'incompatible' || status === 'unsupported') {
    compatible = false;
  } else if (typeof fallbackSource?.compatible === 'boolean') {
    compatible = fallbackSource.compatible;
  } else if (fallbackSource?.compatibility_class === 'unsupported') {
    compatible = false;
    status = 'unsupported';
  } else if (reasons.length > 0) {
    compatible = false;
  } else if (status === 'unknown') {
    compatible = false;
  } else {
    compatible = true;
    status = 'compatible';
  }

  if (reasons.length > 0 && compatible) {
    // Never claim compatible when explicit incompatibility reasons are present.
    compatible = false;
  }

  if (!['compatible', 'incompatible', 'unsupported', 'unknown'].includes(status)) {
    status = compatible ? 'compatible' : 'incompatible';
  }
  if (!compatible && status === 'compatible') {
    status = 'incompatible';
  }

  const explicitlyIncompatible = status === 'incompatible' || status === 'unsupported' || reasons.length > 0;

  const summary = reasons.length > 0
    ? reasons.map(r => r.message).join('; ')
    : (!compatible ? sanitizeDisplayText(String(src.message || fallbackSource?.reason || 'Host compatibility check failed')) : '');

  return Object.freeze({
    compatible,
    explicitly_incompatible: explicitlyIncompatible,
    status,
    reasons: Object.freeze(reasons.map(r => Object.freeze(r))),
    summary,
    engines_dsh: sanitizeDisplayText(String(
      src.engines_dsh
      || fallbackSource?.engines_dsh
      || fallbackSource?.engines?.dsh
      || '',
    ), { maxLen: 96 }) || null,
    platforms: Object.freeze(
      Array.isArray(fallbackSource?.platforms)
        ? fallbackSource.platforms.map(p => String(p))
        : Array.isArray(fallbackSource?.os)
          ? fallbackSource.os.map(p => String(p))
          : [],
    ),
  });
}

/**
 * Evaluate plugin readiness strictly matching W02 `evaluateReadiness` in
 * `runtime/plugin-host/contracts/lifecycle.mjs`:
 *  1. Not metadata_only
 *  2. package_state === 'installed_disabled' (the sole committed installed package state)
 *  3. enabled === true
 *  4. compatible === true and projection_flags excludes 'incompatible'
 *  5. projection_flags excludes 'revoked'
 *  6. active_grant === true
 *  7. healthy_probe === true and valid ISO probe_observed_at timestamp
 *  8. callable_capabilities.length > 0
 */
export function evaluatePluginReadiness(evidence = {}) {
  const packageState = PACKAGE_STATE_SET.has(evidence.package_state) ? evidence.package_state : 'absent';
  const flags = Array.isArray(evidence.projection_flags)
    ? evidence.projection_flags.filter(f => PROJECTION_FLAG_SET.has(f))
    : [];
  const callable = Array.isArray(evidence.callable_capabilities)
    ? evidence.callable_capabilities.filter(c => typeof c === 'string' && c.trim().length > 0)
    : [];

  if (evidence.metadata_only === true) {
    return Object.freeze({ ready: false, errorCode: 'E_HEALTH_FAILED', reason: 'Metadata-only entry is not an active runtime' });
  }
  if (packageState !== 'installed_disabled') {
    return Object.freeze({ ready: false, errorCode: 'E_NOT_INSTALLED', reason: `Package state is ${packageState}` });
  }
  if (evidence.enabled !== true) {
    return Object.freeze({ ready: false, errorCode: 'E_GRANT_DENIED', reason: 'Plugin is installed but disabled' });
  }
  if (flags.includes('incompatible') || evidence.compatible !== true) {
    return Object.freeze({ ready: false, errorCode: 'E_UNSUPPORTED', reason: 'Plugin is incompatible with host' });
  }
  if (flags.includes('revoked')) {
    return Object.freeze({ ready: false, errorCode: 'E_GRANT_REVOKED', reason: 'Capability or credential grant has been revoked' });
  }
  if (evidence.active_grant !== true) {
    return Object.freeze({ ready: false, errorCode: 'E_GRANT_DENIED', reason: 'Scoped capability grant is required' });
  }
  if (evidence.healthy_probe !== true || !isValidIsoTimestamp(evidence.probe_observed_at)) {
    return Object.freeze({ ready: false, errorCode: 'E_HEALTH_FAILED', reason: 'Healthy runtime probe has not been observed' });
  }
  if (callable.length === 0) {
    return Object.freeze({ ready: false, errorCode: 'E_HEALTH_FAILED', reason: 'No callable capabilities registered' });
  }
  return Object.freeze({ ready: true, errorCode: null, reason: null });
}

export function projectPluginBadge({
  package_state,
  runtime_state,
  enabled = false,
  compatible = true,
  projection_flags = [],
  active_grant = false,
  healthy_probe = false,
  probe_observed_at = null,
  callable_capabilities = [],
  metadata_only = false,
  compatibility_summary = '',
  error_message = '',
} = {}) {
  const pkgValid = PACKAGE_STATE_SET.has(package_state);
  const pkg = pkgValid ? package_state : 'absent';
  const rtValid = RUNTIME_STATE_SET.has(runtime_state);
  const rt = rtValid ? runtime_state : (pkg === 'absent' || !enabled ? 'stopped' : 'unknown');
  const flags = [...new Set(
    (Array.isArray(projection_flags) ? projection_flags : []).filter(f => PROJECTION_FLAG_SET.has(f)),
  )];
  if (!compatible && !flags.includes('incompatible')) flags.push('incompatible');

  const readiness = evaluatePluginReadiness({
    package_state: pkgValid ? pkg : 'absent',
    enabled: enabled === true,
    compatible: compatible === true,
    active_grant: active_grant === true,
    healthy_probe: healthy_probe === true,
    probe_observed_at,
    callable_capabilities,
    projection_flags: flags,
    metadata_only: metadata_only === true || !pkgValid,
  });

  let state = 'UNKNOWN';
  let reason = '';

  if (flags.includes('incompatible') || compatible === false) {
    state = 'INCOMPATIBLE';
    reason = compatibility_summary || readiness.reason || 'Host compatibility requirements unmet';
  } else if (flags.includes('revoked')) {
    state = 'REVOKED';
    reason = error_message || readiness.reason || 'Grant revoked';
  } else if (!pkgValid) {
    state = 'UNKNOWN';
    reason = 'Unrecognized package state';
  } else if (pkg === 'absent') {
    state = 'ABSENT';
    reason = 'Package not installed';
  } else if (pkg === 'staged') {
    state = 'STAGED';
    reason = 'Package staged; awaiting commit';
  } else if (pkg === 'removing') {
    state = 'REMOVING';
    reason = 'Package removal in progress';
  } else if (pkg === 'installed_disabled' && enabled !== true) {
    // Committed package installation with enabled=false is strictly INSTALLED_DISABLED (never READY).
    state = 'INSTALLED_DISABLED';
    reason = 'Installed and disabled until granted and enabled';
  } else if (rt === 'failed') {
    state = 'FAILED';
    reason = error_message || 'Runtime failed';
  } else if (rt === 'degraded') {
    state = 'DEGRADED';
    reason = error_message || 'Runtime degraded';
  } else if (rt === 'auth_required' || active_grant !== true) {
    state = 'AUTH_REQUIRED';
    reason = error_message || readiness.reason || 'Authorization or capability grant required';
  } else if (rt === 'starting') {
    state = 'STARTING';
    reason = 'Runtime starting';
  } else if (rt === 'stopping') {
    state = 'STOPPING';
    reason = 'Runtime stopping';
  } else if (rt === 'ready') {
    // Hard honesty gate: NEVER project READY unless BOTH runtime_state === 'ready' AND W02 readiness passes!
    if (readiness.ready) {
      state = 'READY';
      reason = '';
    } else {
      state = active_grant !== true ? 'AUTH_REQUIRED' : 'DEGRADED';
      reason = readiness.reason || 'Readiness evidence incomplete';
    }
  } else if (rt === 'stopped') {
    state = enabled ? 'STOPPED' : 'INSTALLED_DISABLED';
    reason = readiness.reason || 'Runtime stopped';
  } else {
    state = 'UNKNOWN';
    reason = error_message || readiness.reason || 'Runtime state unknown';
  }

  const meta = BADGE_META[state] || BADGE_META.UNKNOWN;
  const pkgLabels = PACKAGE_STATE_LABELS[pkg] || PACKAGE_STATE_LABELS.absent;
  const rtLabels = RUNTIME_STATE_LABELS[rt] || RUNTIME_STATE_LABELS.unknown;

  return Object.freeze({
    state,
    is_ready: state === 'READY',
    tone: meta.tone,
    label_zh: meta.zh,
    label_en: meta.en,
    package_state: pkg,
    package_label_zh: pkgLabels.zh,
    package_label_en: pkgLabels.en,
    runtime_state: rt,
    runtime_label_zh: rtLabels.zh,
    runtime_label_en: rtLabels.en,
    projection_flags: Object.freeze(flags),
    readiness_error_code: readiness.errorCode,
    reason: sanitizeDisplayText(reason),
  });
}

function normalizeSourceDigest(sourceRef, raw) {
  const candidate = sourceRef?.digest
    || sourceRef?.lock_digest
    || sourceRef?.commit
    || raw?.source_digest
    || raw?.digest
    || raw?.commit
    || raw?.target?.digest
    || raw?.target?.commit
    || null;
  return candidate ? sanitizeDisplayText(String(candidate), { maxLen: 140 }) : null;
}

function normalizeCapabilities(rawCaps) {
  if (!Array.isArray(rawCaps)) return Object.freeze([]);
  const out = [];
  for (const item of rawCaps) {
    if (typeof item === 'string' && item.trim()) {
      out.push(Object.freeze({
        raw_name: sanitizeDisplayText(item.trim(), { maxLen: 128 }),
        display_alias: null,
        kind: 'tool',
        description: '',
        input_schema: Object.freeze({ type: 'object' }),
        mutating: false,
        required: true,
      }));
      continue;
    }
    if (!item || typeof item !== 'object') continue;
    const rawName = sanitizeDisplayText(String(item.raw_name || item.raw_tool_name || item.name || '').trim(), { maxLen: 128 });
    if (!rawName) continue;
    out.push(Object.freeze({
      raw_name: rawName,
      display_alias: item.display_alias ? sanitizeDisplayText(String(item.display_alias), { maxLen: 128 }) : null,
      kind: sanitizeDisplayText(String(item.kind || 'tool'), { maxLen: 32 }),
      description: item.description ? sanitizeDisplayText(String(item.description), { maxLen: 280 }) : '',
      input_schema: item.input_schema && typeof item.input_schema === 'object'
        ? redactPluginSecrets(item.input_schema)
        : Object.freeze({ type: 'object' }),
      mutating: item.mutating === true,
      required: item.required !== false,
    }));
  }
  return Object.freeze(out);
}

function normalizeCredentialRefs(rawRefs) {
  if (!Array.isArray(rawRefs)) return Object.freeze([]);
  const out = [];
  for (const item of rawRefs) {
    if (typeof item === 'string' && item.trim()) {
      out.push(Object.freeze({
        ref_id: sanitizeDisplayText(item.trim(), { maxLen: 128 }),
        provider: 'host-broker',
        auth_mode: 'oauth',
        scopes: Object.freeze([]),
        required: true,
      }));
      continue;
    }
    if (!item || typeof item !== 'object') continue;
    const refId = sanitizeDisplayText(String(item.ref_id || item.id || '').trim(), { maxLen: 128 });
    if (!refId || containsSecretLiteral(refId)) continue;
    out.push(Object.freeze({
      ref_id: refId,
      provider: sanitizeDisplayText(String(item.provider || 'host-broker'), { maxLen: 128 }),
      auth_mode: sanitizeDisplayText(String(item.auth_mode || 'oauth'), { maxLen: 64 }),
      scopes: Object.freeze(
        Array.isArray(item.scopes)
          ? item.scopes.map(s => sanitizeDisplayText(String(s), { maxLen: 128 })).filter(Boolean)
          : [],
      ),
      required: item.required !== false,
    }));
  }
  return Object.freeze(out);
}

function normalizeErrorEnvelope(rawErr) {
  if (!rawErr) return null;
  if (typeof rawErr === 'string') {
    const msg = sanitizeDisplayText(rawErr);
    return msg ? Object.freeze({ code: 'E_RUNTIME_ERROR', message: msg, retryable: true, category: 'runtime' }) : null;
  }
  if (typeof rawErr !== 'object') return null;
  const code = sanitizeDisplayText(String(rawErr.code || rawErr.error_code || 'E_RUNTIME_ERROR'), { maxLen: 64 });
  const message = sanitizeDisplayText(String(rawErr.message || rawErr.reason || code));
  return Object.freeze({
    code,
    message,
    retryable: rawErr.retryable === true,
    category: sanitizeDisplayText(String(rawErr.category || 'runtime'), { maxLen: 64 }),
    path: rawErr.path ? sanitizeDisplayText(String(rawErr.path), { maxLen: 128 }) : null,
  });
}

export function normalizePluginEntry(raw, { metadataOnly = false, hostCompatibility = null } = {}) {
  if (!raw || typeof raw !== 'object') return null;
  const descriptor = raw.descriptor && typeof raw.descriptor === 'object' ? raw.descriptor : raw;
  const installation = raw.installation && typeof raw.installation === 'object' ? raw.installation : raw;
  const evidence = raw.readiness_evidence && typeof raw.readiness_evidence === 'object' ? raw.readiness_evidence : {};

  const pluginId = derivePluginId(raw) || derivePluginId(descriptor);
  if (!pluginId) return null;

  const rawPkgState = metadataOnly
    ? 'absent'
    : (installation.package_state ?? evidence.package_state ?? raw.package_state ?? 'absent');
  const packageStateValid = PACKAGE_STATE_SET.has(rawPkgState);
  const packageState = packageStateValid ? rawPkgState : 'absent';

  const enabled = metadataOnly
    ? false
    : Boolean(installation.enabled === true || evidence.enabled === true || raw.enabled === true);

  const rawRuntimeState = metadataOnly
    ? 'stopped'
    : (raw.runtime_state ?? (packageState === 'absent' || !enabled ? 'stopped' : 'unknown'));
  const runtimeState = RUNTIME_STATE_SET.has(rawRuntimeState) ? rawRuntimeState : 'unknown';

  const compatibility = normalizeCompatibility(
    raw.compatibility ?? descriptor.compatibility ?? hostCompatibility,
    descriptor,
  );

  const rawFlags = [
    ...(Array.isArray(raw.projection_flags) ? raw.projection_flags : []),
    ...(Array.isArray(installation.projection_flags) ? installation.projection_flags : []),
    ...(Array.isArray(evidence.projection_flags) ? evidence.projection_flags : []),
  ].filter(f => PROJECTION_FLAG_SET.has(f));

  if ( compatibility.explicitly_incompatible && !rawFlags.includes('incompatible')) {
    rawFlags.push('incompatible');
  }
  const error = normalizeErrorEnvelope(raw.error ?? raw.last_error);
  if ((raw.revoked === true || raw.grant_revoked === true || error?.code === 'E_GRANT_REVOKED') && !rawFlags.includes('revoked')) {
    rawFlags.push('revoked');
  }
  const projectionFlags = [...new Set(rawFlags)];

  const rawRuntimeKind = String(descriptor.runtime_kind || raw.runtime_kind || raw.runtimeKind || 'mcp').trim();
  const runtimeKind = RUNTIME_KIND_SET.has(rawRuntimeKind) ? rawRuntimeKind : 'unsupported';

  const rawSourceRef = installation.source_ref ?? descriptor.source_ref ?? raw.source_ref ?? raw.target ?? null;
  const sourceRef = rawSourceRef && typeof rawSourceRef === 'object'
    ? Object.freeze(redactPluginSecrets(rawSourceRef))
    : null;
  const rawSourceKind = String(
    installation.source_kind || descriptor.source_kind || sourceRef?.kind || raw.source_kind || raw.sourceType || 'npm',
  ).trim();
  const sourceKind = SOURCE_KIND_SET.has(rawSourceKind) ? rawSourceKind : 'npm';
  const sourceDigest = normalizeSourceDigest(sourceRef, raw);

  const capabilities = normalizeCapabilities(
    descriptor.capabilities ?? raw.capabilities ?? raw.tools ?? [],
  );

  const callableCapabilities = metadataOnly
    ? []
    : (Array.isArray(evidence.callable_capabilities)
      ? evidence.callable_capabilities
      : Array.isArray(raw.callable_capabilities)
        ? raw.callable_capabilities
        : []
    ).map(c => sanitizeDisplayText(String(c), { maxLen: 128 })).filter(Boolean);

  const activeGrantsList = Array.isArray(raw.grants)
    ? raw.grants.filter(g => g && typeof g === 'object' && g.revoked !== true)
    : [];
  const grantedScopes = [...new Set([
    ...(Array.isArray(raw.granted_scopes) ? raw.granted_scopes : []),
    ...activeGrantsList.flatMap(g => (Array.isArray(g.scopes) ? g.scopes : [])),
  ].filter(s => GRANT_SCOPE_SET.has(s)))];

  const activeGrant = !metadataOnly && !projectionFlags.includes('revoked') && Boolean(
    evidence.active_grant === true
    || raw.active_grant === true
    || activeGrantsList.length > 0
    || grantedScopes.length > 0,
  );

  const healthyProbe = !metadataOnly && Boolean(
    evidence.healthy_probe === true
    || raw.healthy_probe === true
    || raw.probe?.healthy === true,
  );
  const probeObservedAt = !metadataOnly
    ? (evidence.probe_observed_at || raw.probe_observed_at || raw.probe?.observed_at || null)
    : null;

  const requiredGrants = [...new Set(
    (Array.isArray(descriptor.required_grants) ? descriptor.required_grants : Array.isArray(raw.required_grants) ? raw.required_grants : [])
      .filter(g => GRANT_SCOPE_SET.has(g)),
  )];
  const requiresBuildScript = Boolean(
    raw.requires_build_script === true
    || descriptor.requires_build_script === true
    || requiredGrants.includes('build.script')
    || (Array.isArray(raw.lifecycle_scripts) && raw.lifecycle_scripts.length > 0),
  );

  const credentialRefs = normalizeCredentialRefs(descriptor.credential_refs ?? raw.credential_refs ?? []);
  const selectedCredentialRef = typeof raw.selected_credential_ref === 'string' && !containsSecretLiteral(raw.selected_credential_ref)
    ? sanitizeDisplayText(raw.selected_credential_ref, { maxLen: 128 })
    : (typeof raw.credential_ref === 'string' && !containsSecretLiteral(raw.credential_ref)
      ? sanitizeDisplayText(raw.credential_ref, { maxLen: 128 })
      : null);

  const config = raw.config && typeof raw.config === 'object' && !Array.isArray(raw.config)
    ? Object.freeze(redactPluginSecrets(raw.config))
    : Object.freeze({});
  const configSchema = (descriptor.config_schema || raw.config_schema) && typeof (descriptor.config_schema || raw.config_schema) === 'object'
    ? Object.freeze(redactPluginSecrets(descriptor.config_schema || raw.config_schema))
    : null;

  const badge = projectPluginBadge({
    package_state: packageStateValid ? packageState : '__invalid__',
    runtime_state: rawRuntimeState,
    enabled,
    compatible: compatibility.compatible && runtimeKind !== 'unsupported',
    projection_flags: projectionFlags,
    active_grant: activeGrant,
    healthy_probe: healthyProbe,
    probe_observed_at: probeObservedAt,
    callable_capabilities: callableCapabilities,
    metadata_only: metadataOnly,
    compatibility_summary: runtimeKind === 'unsupported'
      ? `Unsupported runtime_kind: ${rawRuntimeKind}`
      : compatibility.summary,
    error_message: error?.message || '',
  });

  const activeVersion = installation.active_version || raw.active_version || descriptor.version || raw.version || raw.latestVersion || '0.0.0';
  const rollbackVersion = installation.rollback_version || raw.rollback_version || null;
  const availableVersion = raw.available_version || raw.latest_version || raw.latestVersion || null;
  const generation = Number.isInteger(installation.generation) && installation.generation >= 0
    ? installation.generation
    : (Number.isInteger(raw.generation) && raw.generation >= 0 ? raw.generation : 0);

  const name = sanitizeDisplayText(String(
    raw.title || raw.display_name || raw.name || descriptor.name || pluginId,
  ), { maxLen: 128 });
  const description = sanitizeDisplayText(String(
    raw.description || descriptor.description || '',
  ), { maxLen: 360 });
  const publisher = sanitizeDisplayText(String(
    descriptor.publisher || raw.publisher || raw.author?.name || raw.author || 'community',
  ), { maxLen: 128 });

  const icon = resolveIcon({
    id: pluginId,
    name,
    category: raw.category || (runtimeKind === 'mcp' ? 'mcp' : 'tool'),
    kind: 'capability',
    mcp_icons: raw.mcp_icons || descriptor.mcp_icons,
    cached_favicon_url: raw.cached_favicon_url,
    domain: raw.domain,
  });

  return Object.freeze({
    plugin_id: pluginId,
    package_name: sanitizeDisplayText(String(raw.package_name || raw.packageName || sourceRef?.package_name || raw.name || pluginId), { maxLen: 214 }),
    name,
    description,
    publisher,
    category: sanitizeDisplayText(String(raw.category || 'general'), { maxLen: 64 }),
    version: sanitizeDisplayText(String(activeVersion), { maxLen: 64 }),
    active_version: installation.active_version ? sanitizeDisplayText(String(installation.active_version), { maxLen: 64 }) : null,
    desired_version: installation.desired_version ? sanitizeDisplayText(String(installation.desired_version), { maxLen: 64 }) : null,
    rollback_version: rollbackVersion ? sanitizeDisplayText(String(rollbackVersion), { maxLen: 64 }) : null,
    available_version: availableVersion ? sanitizeDisplayText(String(availableVersion), { maxLen: 64 }) : null,
    generation,
    installation_id: installation.installation_id ? sanitizeDisplayText(String(installation.installation_id), { maxLen: 128 }) : null,
    runtime_kind: runtimeKind,
    compatibility_class: sanitizeDisplayText(String(descriptor.compatibility_class || raw.compatibility_class || ''), { maxLen: 64 }) || null,
    source_kind: sourceKind,
    source_ref: sourceRef,
    source_digest: sourceDigest,
    package_state: badge.package_state,
    runtime_state: badge.runtime_state,
    projection_flags: badge.projection_flags,
    enabled,
    active_grant: activeGrant,
    granted_scopes: Object.freeze(grantedScopes),
    required_grants: Object.freeze(requiredGrants),
    requires_build_script: requiresBuildScript,
    healthy_probe: healthyProbe,
    probe_observed_at: probeObservedAt,
    capabilities,
    callable_capabilities: Object.freeze(callableCapabilities),
    credential_refs: credentialRefs,
    selected_credential_ref: selectedCredentialRef,
    config,
    config_schema: configSchema,
    compatibility,
    error,
    badge,
    metadata_only: metadataOnly,
    icon,
    ui_entry: descriptor.ui_entry && typeof descriptor.ui_entry === 'object'
      ? Object.freeze(redactPluginSecrets(descriptor.ui_entry))
      : null,
    dependencies: descriptor.dependencies && typeof descriptor.dependencies === 'object'
      ? Object.freeze(redactPluginSecrets(descriptor.dependencies))
      : Object.freeze({}),
  });
}

export function normalizePluginInventory(payload) {
  const obj = payload && typeof payload === 'object' ? payload : {};
  const rawList = Array.isArray(obj.entries)
    ? obj.entries
    : Array.isArray(obj.plugins)
      ? obj.plugins
      : obj.installations && typeof obj.installations === 'object'
        ? Object.values(obj.installations)
        : [];
  const entries = rawList
    .map(item => normalizePluginEntry(item, { metadataOnly: false }))
    .filter(Boolean);
  entries.sort((a, b) => a.plugin_id.localeCompare(b.plugin_id));

  const availableCredRefs = normalizeCredentialRefs(
    obj.available_credential_refs ?? obj.credential_refs ?? [],
  );

  return Object.freeze({
    entries: Object.freeze(entries),
    compatibility: obj.compatibility && typeof obj.compatibility === 'object'
      ? Object.freeze(redactPluginSecrets(obj.compatibility))
      : null,
    available_credential_refs: availableCredRefs,
  });
}

export function normalizeMarketDiscovery(payload, { installedById = new Map() } = {}) {
  const obj = payload && typeof payload === 'object' ? payload : {};
  const rawState = String(obj.market_state ?? obj.state ?? 'malformed').trim().toLowerCase();
  const marketState = MARKET_STATE_SET.has(rawState) ? rawState : 'malformed';

  const rawEntries = Array.isArray(obj.entries) ? obj.entries : [];
  const installedMap = installedById instanceof Map
    ? installedById
    : new Map(
      (Array.isArray(installedById) ? installedById : []).map(p => [p.plugin_id, p]),
    );

  // Market entries NEVER self-attest installation or READY runtime; canonical host readback wins.
  const entries = rawEntries
    .map(raw => {
      const marketItem = normalizePluginEntry(raw, { metadataOnly: true });
      if (!marketItem) return null;
      const canonical = installedMap.get(marketItem.plugin_id) || null;
      return Object.freeze({
        ...marketItem,
        installed_entry: canonical,
        is_installed: Boolean(canonical && canonical.package_state !== 'absent'),
        has_update: Boolean(
          canonical
          && canonical.package_state === 'installed_disabled'
          && marketItem.version
          && canonical.version
          && marketItem.version !== canonical.version,
        ),
      });
    })
    .filter(Boolean);

  const staleReasonMsg = typeof obj.stale_reason === 'string'
    ? obj.stale_reason
    : (obj.stale_reason?.message || obj.staleReason?.message || obj.message || '');

  const healthMeta = {
    ok: { tone: 'ok', zh: '索引正常', en: 'Market index healthy' },
    stale: { tone: 'busy', zh: '缓存快照（上游暂不可达）', en: 'Stale cached index (upstream unreachable)' },
    unreachable: { tone: 'bad', zh: '市场索引不可达', en: 'Market index unreachable' },
    malformed: { tone: 'bad', zh: '市场索引格式错误（已拒绝加载）', en: 'Market index malformed (rejected)' },
    oversized: { tone: 'bad', zh: '市场索引超出大小上限', en: 'Market index exceeds size limit' },
    unsupported: { tone: 'bad', zh: '不支持的市场索引源协议', en: 'Unsupported market index source' },
  }[marketState];

  return Object.freeze({
    index_url: sanitizeDisplayText(String(obj.index_url || obj.url || ''), { maxLen: 512 }),
    query: typeof obj.query === 'string'
      ? sanitizeDisplayText(obj.query, { maxLen: 160 })
      : sanitizeDisplayText(String(obj.query?.text || ''), { maxLen: 160 }),
    market_state: marketState,
    is_healthy: marketState === 'ok',
    is_stale: marketState === 'stale' || obj.stale === true,
    tone: healthMeta.tone,
    status_label_zh: healthMeta.zh,
    status_label_en: healthMeta.en,
    message: sanitizeDisplayText(staleReasonMsg || String(obj.error?.message || '')),
    entries: Object.freeze(entries),
  });
}

/**
 * Combines existing Capability Center preset catalog (`cn` / `global`) with normalized
 * installed plugins without altering CN Tencent priority ordering or connector availability.
 */
export function buildUnifiedCapabilityCatalog(
  preset,
  {
    runtimeVerifications = {},
    authStatuses = {},
    disabledIds = new Set(),
    customEntries = null,
    pluginInventory = null,
    marketDiscovery = null,
  } = {},
) {
  const connectors = buildCapabilityCatalog(preset, {
    runtimeVerifications,
    authStatuses,
    disabledIds,
    customEntries,
  });
  const normalizedInventory = normalizePluginInventory(pluginInventory || {});
  const installedById = new Map(normalizedInventory.entries.map(e => [e.plugin_id, e]));
  const market = marketDiscovery
    ? normalizeMarketDiscovery(marketDiscovery, { installedById })
    : null;

  return Object.freeze({
    preset,
    connectors: Object.freeze(connectors),
    plugins: normalizedInventory.entries,
    available_credential_refs: normalizedInventory.available_credential_refs,
    host_compatibility: normalizedInventory.compatibility,
    market,
  });
}
