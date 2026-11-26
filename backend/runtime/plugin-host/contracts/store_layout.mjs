// SEAM-V17P Canonical Store Layout Contract (JS/ESM)
// Mirrors adapters/plugin_gateway/contracts/store_layout.py 1-to-1.

import path from 'node:path';
import {
  CONTRACT_VERSION,
  PluginContractError,
  SECRET_FIELD_NAMES,
  STORE_SCHEMA_VERSION,
  checkJsonValue,
  containsSecretLiteral,
  hasPathTraversal,
  requireBool,
  requireCond,
  requireInt,
  requireIsoTimestamp,
  requireNonblankStr,
  requireObject,
} from './errors.mjs';
import { PACKAGE_STATES, PROJECTION_FLAGS } from './lifecycle.mjs';
import {
  SUPPORTED_SOURCE_KINDS,
  validatePluginId,
  validateSemver,
  validateSourceRef,
} from './manifest.mjs';

export const PLUGINS_ROOT_DIRNAME = 'plugins';
export const STATE_FILENAME = 'state.json';
export const CANONICAL_SUBDIRS = Object.freeze(['packages', 'staging', 'active', 'cache', 'domain']);
export const FORBIDDEN_DB_EXTENSIONS = Object.freeze(['.sqlite', '.sqlite3', '.db', '.db-wal', '.db-shm']);

const SAFE_ENTRY_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const PACKAGE_STATE_SET = new Set(PACKAGE_STATES);
const PROJECTION_FLAG_SET = new Set(PROJECTION_FLAGS);
const SOURCE_KIND_SET = new Set(SUPPORTED_SOURCE_KINDS);

export function assertNoSecondSqliteDb(pathStr, fieldPath = '$.path') {
  const lower = String(pathStr).toLowerCase();
  for (const ext of FORBIDDEN_DB_EXTENSIONS) {
    if (lower.endsWith(ext)) {
      throw new PluginContractError(
        'E_BAD_MANIFEST',
        `Second SQLite database file (${ext}) is forbidden under plugin store layout`,
        { path: fieldPath },
      );
    }
  }
}

function safeSegment(value, fieldPath) {
  const str = requireNonblankStr(value, fieldPath, { maxLen: 128 });
  if (
    hasPathTraversal(str)
    || str.includes('/')
    || str.includes('\\')
    || str === '.'
    || str === '..'
    || !SAFE_ENTRY_NAME_RE.test(str)
  ) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Path segment must be a safe filename without traversal', { path: fieldPath });
  }
  assertNoSecondSqliteDb(str, fieldPath);
  return str;
}

export class PluginStoreLayout {
  constructor(stateRoot) {
    const raw = requireNonblankStr(stateRoot, '$.state_root', { maxLen: 2048 });
    if (hasPathTraversal(raw)) {
      throw new PluginContractError('E_BAD_MANIFEST', "state_root must not contain '..' segments", { path: '$.state_root' });
    }
    if (!path.isAbsolute(raw)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'state_root must be an absolute path', { path: '$.state_root' });
    }
    this.stateRoot = path.normalize(raw);
    Object.freeze(this);
  }

  get pluginsRoot() {
    return path.join(this.stateRoot, PLUGINS_ROOT_DIRNAME);
  }

  get stateFile() {
    return path.join(this.pluginsRoot, STATE_FILENAME);
  }

  get packagesDir() {
    return path.join(this.pluginsRoot, 'packages');
  }

  get stagingDir() {
    return path.join(this.pluginsRoot, 'staging');
  }

  get activeDir() {
    return path.join(this.pluginsRoot, 'active');
  }

  get cacheDir() {
    return path.join(this.pluginsRoot, 'cache');
  }

  get domainDir() {
    return path.join(this.pluginsRoot, 'domain');
  }

  canonicalDirectories() {
    return CANONICAL_SUBDIRS.map((sub) => path.join(this.pluginsRoot, sub));
  }

  packageDir(pluginId, version) {
    const pid = validatePluginId(pluginId, '$.plugin_id');
    const ver = validateSemver(version, '$.version');
    return path.join(this.packagesDir, pid, ver);
  }

  stagingEntry(stageId) {
    return path.join(this.stagingDir, safeSegment(stageId, '$.stage_id'));
  }

  activePointer(pluginId) {
    return path.join(this.activeDir, validatePluginId(pluginId, '$.plugin_id'));
  }

  cacheEntry(name) {
    return path.join(this.cacheDir, safeSegment(name, '$.cache_name'));
  }

  domainDirFor(pluginId) {
    return path.join(this.domainDir, validatePluginId(pluginId, '$.plugin_id'));
  }

  resolveContainedPath(subdir, ...parts) {
    requireCond(CANONICAL_SUBDIRS.includes(subdir), 'E_BAD_MANIFEST', `Unknown canonical plugin store subdir ${JSON.stringify(subdir)}`, { path: '$.subdir' });
    requireCond(parts.length > 0, 'E_BAD_MANIFEST', 'At least one relative path segment is required', { path: '$.parts' });
    const safeParts = parts.map((p, idx) => safeSegment(p, `$.parts[${idx}]`));
    const candidate = path.join(this.pluginsRoot, subdir, ...safeParts);
    assertNoSecondSqliteDb(candidate, '$.path');
    return candidate;
  }
}

function scanStoreForSecrets(value, fieldPath) {
  if (typeof value === 'string') {
    if (containsSecretLiteral(value)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'state.json must never persist raw secrets or tokens', { path: fieldPath });
    }
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((item, idx) => scanStoreForSecrets(item, `${fieldPath}[${idx}]`));
    return;
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (SECRET_FIELD_NAMES.has(k.toLowerCase())) {
        throw new PluginContractError('E_BAD_MANIFEST', `Forbidden secret field ${JSON.stringify(k)} in state.json`, { path: `${fieldPath}.${k}` });
      }
      scanStoreForSecrets(v, `${fieldPath}.${k}`);
    }
  }
}

export function validateStateStoreDocument(payload) {
  const obj = requireObject(payload, '$');
  checkJsonValue(obj, '$');
  const allowedTop = new Set(['schema_version', 'contract_version', 'updated_at', 'installations']);
  const unknownTop = Object.keys(obj).filter((k) => !allowedTop.has(k));
  if (unknownTop.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown state.json top-level fields: ${unknownTop.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.schema_version === STORE_SCHEMA_VERSION, 'E_BAD_MANIFEST', `state.json schema_version must be ${JSON.stringify(STORE_SCHEMA_VERSION)}`, { path: '$.schema_version' });
  requireCond(obj.contract_version === CONTRACT_VERSION, 'E_BAD_MANIFEST', `state.json contract_version must be ${JSON.stringify(CONTRACT_VERSION)}`, { path: '$.contract_version' });
  requireIsoTimestamp(obj.updated_at, '$.updated_at');
  const installations = requireObject(obj.installations, '$.installations');
  scanStoreForSecrets(obj, '$');

  const allowedRec = new Set([
    'installation_id', 'plugin_id', 'generation', 'package_state',
    'desired_version', 'active_version', 'rollback_version', 'enabled',
    'source_kind', 'source_ref', 'projection_flags', 'installed_at',
  ]);
  for (const [key, rec] of Object.entries(installations)) {
    const pid = validatePluginId(key, `$.installations.${key}`);
    const record = requireObject(rec, `$.installations.${key}`);
    if (Object.hasOwn(record, 'runtime_state')) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Observed runtime_state must not be persisted as authoritative state in state.json', { path: `$.installations.${key}.runtime_state` });
    }
    const unknown = Object.keys(record).filter((k) => !allowedRec.has(k));
    if (unknown.length > 0) {
      throw new PluginContractError('E_BAD_MANIFEST', `Unknown installation record fields: ${unknown.sort().join(', ')}`, { path: `$.installations.${key}` });
    }
    requireNonblankStr(record.installation_id, `$.installations.${key}.installation_id`, { maxLen: 128 });
    const recPid = validatePluginId(record.plugin_id, `$.installations.${key}.plugin_id`);
    requireCond(recPid === pid, 'E_BAD_MANIFEST', 'Record plugin_id must match map key', { path: `$.installations.${key}.plugin_id` });
    requireInt(record.generation, `$.installations.${key}.generation`, { minValue: 1 });
    requireCond(typeof record.package_state === 'string' && PACKAGE_STATE_SET.has(record.package_state), 'E_BAD_MANIFEST', `Invalid package_state ${JSON.stringify(record.package_state)}`, { path: `$.installations.${key}.package_state` });
    if (record.desired_version !== undefined && record.desired_version !== null) {
      validateSemver(record.desired_version, `$.installations.${key}.desired_version`);
    }
    if (record.active_version !== undefined && record.active_version !== null) {
      validateSemver(record.active_version, `$.installations.${key}.active_version`);
    }
    if (record.rollback_version !== undefined && record.rollback_version !== null) {
      validateSemver(record.rollback_version, `$.installations.${key}.rollback_version`);
    }
    requireBool(record.enabled, `$.installations.${key}.enabled`);
    requireCond(typeof record.source_kind === 'string' && SOURCE_KIND_SET.has(record.source_kind), 'E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(record.source_kind)}`, { path: `$.installations.${key}.source_kind` });
    const sref = validateSourceRef(record.source_ref, `$.installations.${key}.source_ref`);
    requireCond(sref.kind === record.source_kind, 'E_BAD_MANIFEST', 'source_ref.kind must match source_kind', { path: `$.installations.${key}.source_ref.kind` });
    const flags = Object.hasOwn(record, 'projection_flags') ? record.projection_flags : [];
    requireCond(Array.isArray(flags), 'E_BAD_MANIFEST', 'projection_flags must be an array', { path: `$.installations.${key}.projection_flags` });
    flags.forEach((flag, idx) => {
      requireCond(typeof flag === 'string' && PROJECTION_FLAG_SET.has(flag), 'E_BAD_MANIFEST', `Unknown projection flag ${JSON.stringify(flag)}`, { path: `$.installations.${key}.projection_flags[${idx}]` });
    });
    requireIsoTimestamp(record.installed_at, `$.installations.${key}.installed_at`);
  }
  return obj;
}
