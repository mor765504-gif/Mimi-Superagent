// SEAM-V17P Canonical PluginDescriptor, SourceRef, CapabilityDeclaration, CredentialRef, and UiEntry (JS/ESM)
// Mirrors adapters/plugin_gateway/contracts/manifest.py 1-to-1.

import {
  CONTRACT_VERSION,
  MCP_APP_PROTOCOL_VERSION,
  PluginContractError,
  SECRET_FIELD_NAMES,
  checkJsonValue,
  containsSecretLiteral,
  containsShellInterpolation,
  deepFreeze,
  hasPathTraversal,
  requireBool,
  requireCond,
  requireNonblankStr,
  requireObject,
} from './errors.mjs';

export const SUPPORTED_SOURCE_KINDS = Object.freeze([
  'npm', 'git', 'tarball', 'local', 'remote_mcp', 'first_party',
]);
export const SUPPORTED_RUNTIME_KINDS = Object.freeze([
  'mcp', 'dsh-native', 'hermes-native', 'external-agent',
]);
export const SUPPORTED_PLATFORMS = Object.freeze([
  'darwin', 'linux', 'win32',
  'darwin-arm64', 'darwin-x64',
  'linux-x64', 'linux-arm64',
  'win32-x64',
]);
export const SUPPORTED_CAPABILITY_KINDS = Object.freeze([
  'tool', 'resource', 'prompt', 'mcp_app', 'service',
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
export const SUPPORTED_AUTH_MODES = Object.freeze([
  'oauth', 'api_key_ref', 'bearer_ref', 'mtls_ref', 'session_broker',
]);
export const SUPPORTED_HOST_FEATURES = Object.freeze([
  'mcp.stdio',
  'mcp.streamable_http',
  'mcp.apps',
  'dsh.cordis.minimal',
  'hermes.native_tool',
  'external_agent.port',
]);
export const COMPATIBILITY_CLASSES = Object.freeze([
  'standard_mcp',
  'declarative_bundle',
  'tested_native_cordis',
  'hermes_native',
  'external_agent',
  'unsupported',
]);

const SOURCE_KIND_SET = new Set(SUPPORTED_SOURCE_KINDS);
const RUNTIME_KIND_SET = new Set(SUPPORTED_RUNTIME_KINDS);
const PLATFORM_SET = new Set(SUPPORTED_PLATFORMS);
const CAPABILITY_KIND_SET = new Set(SUPPORTED_CAPABILITY_KINDS);
const GRANT_SCOPE_SET = new Set(SUPPORTED_GRANT_SCOPES);
const AUTH_MODE_SET = new Set(SUPPORTED_AUTH_MODES);
const HOST_FEATURE_SET = new Set(SUPPORTED_HOST_FEATURES);
const COMPATIBILITY_CLASS_SET = new Set(COMPATIBILITY_CLASSES);

export const PLUGIN_ID_RE = /^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?)*$/;
export const PLUGIN_ID_MAX_LEN = 128;
export const NPM_PACKAGE_NAME_RE = /^(?:@[a-z0-9][a-z0-9._~-]*\/)?[a-z0-9][a-z0-9._~-]*$/;
export const NPM_PACKAGE_NAME_MAX_LEN = 214;

const NUMERIC = '(?:0|[1-9]\\d*)';
const PRERELEASE_PART = `(?:${NUMERIC}|\\d*[a-zA-Z-][0-9a-zA-Z-]*)`;
export const SEMVER_RE = new RegExp(
  `^${NUMERIC}\\.${NUMERIC}\\.${NUMERIC}(?:-${PRERELEASE_PART}(?:\\.${PRERELEASE_PART})*)?(?:\\+[0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)?$`,
);

const SEMVER_COMPARATOR = '(?:>=|<=|>|<|=|\\^|~)?(?:\\*|[0-9]+(?:\\.(?:[0-9]+|x|X|\\*)(?:\\.(?:[0-9]+|x|X|\\*)(?:-[0-9A-Za-z.-]+)?(?:\\+[0-9A-Za-z.-]+)?)?)?)';
export const SEMVER_RANGE_RE = new RegExp(
  `^\\s*(?:${SEMVER_COMPARATOR}(?:\\s+${SEMVER_COMPARATOR})*)(?:\\s*\\|\\|\\s*${SEMVER_COMPARATOR}(?:\\s+${SEMVER_COMPARATOR})*)*\\s*$`,
);

export const COMMIT_SHA_RE = /^[0-9a-f]{40}$/;
export const DIGEST_RE = /^(?:sha256:[0-9a-f]{64}|sha512:[0-9a-f]{128}|sha256-[A-Za-z0-9+/]{43}=|sha512-[A-Za-z0-9+/]{86}==)$/;
export const PATH_SEGMENT_RE = /^[A-Za-z0-9._@+-]+$/;
export const RAW_CAPABILITY_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
export const CREDENTIAL_REF_ID_RE = /^[a-z0-9][a-z0-9._:-]{0,127}$/;
export const UI_RESOURCE_URI_RE = /^ui:\/\/([a-zA-Z0-9._-]+)(\/[^\s\x00-\x1f\x7f]*)?$/;
export const MCP_APPS_MIME_RE = /^text\/html\s*;\s*profile\s*=\s*"?mcp-app"?$/i;

const ALLOWED_UI_SANDBOX_TOKENS = new Set(['allow-scripts']);
const FORBIDDEN_UI_SANDBOX_TOKENS = new Set([
  'allow-same-origin',
  'allow-top-navigation',
  'allow-top-navigation-by-user-activation',
  'allow-popups',
  'allow-popups-to-escape-sandbox',
  'allow-modals',
  'allow-pointer-lock',
]);
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]', '::1']);
const JSON_SCHEMA_TYPES = new Set(['object', 'array', 'string', 'number', 'integer', 'boolean', 'null']);

export function validatePluginId(value, path = '$.plugin_id') {
  const str = requireNonblankStr(value, path, { code: 'E_BAD_MANIFEST', maxLen: PLUGIN_ID_MAX_LEN });
  if (hasPathTraversal(str) || !PLUGIN_ID_RE.test(str)) {
    throw new PluginContractError(
      'E_BAD_MANIFEST',
      'plugin_id must match strict slug pattern without path traversal',
      { path },
    );
  }
  return str;
}

export function validateSemver(value, path) {
  const str = requireNonblankStr(value, path, { code: 'E_BAD_MANIFEST', maxLen: 128 });
  if (!SEMVER_RE.test(str)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Expected exact SemVer 2.0.0 version', { path });
  }
  return str;
}

export function validateSemverRange(value, path) {
  const str = requireNonblankStr(value, path, { code: 'E_BAD_MANIFEST', maxLen: 128 });
  if (str.trim().startsWith('workspace:')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'workspace: ranges are forbidden', { path });
  }
  if (!SEMVER_RANGE_RE.test(str)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Invalid SemVer range', { path });
  }
  return str.trim();
}

function validateRelativePosixPath(value, path) {
  const str = requireNonblankStr(value, path, { code: 'E_BAD_MANIFEST', maxLen: 512 });
  if (hasPathTraversal(str) || str.startsWith('/')) {
    throw new PluginContractError(
      'E_BAD_MANIFEST',
      "Relative POSIX path must not be absolute or contain '..' traversal",
      { path },
    );
  }
  const segments = str.split('/');
  for (const seg of segments) {
    if (seg === '' || seg === '.' || seg === '..' || !PATH_SEGMENT_RE.test(seg)) {
      throw new PluginContractError(
        'E_BAD_MANIFEST',
        "Path segments must be safe POSIX identifiers without '.' or '..'",
        { path },
      );
    }
  }
  return str;
}

function validateCredentialFreeUrl(
  value,
  path,
  { allowHttpLoopback = false, allowHttp = false, forbidQueryFragment = false } = {},
) {
  const str = requireNonblankStr(value, path, { code: 'E_BAD_MANIFEST', maxLen: 2048 });
  if (containsShellInterpolation(str)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'URL must not contain shell interpolation characters', { path });
  }
  if (containsSecretLiteral(str)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'URL must not contain embedded secrets', { path });
  }
  let parsed;
  try {
    parsed = new URL(str);
  } catch {
    throw new PluginContractError('E_BAD_MANIFEST', 'Expected an absolute URL', { path });
  }
  const scheme = parsed.protocol.replace(/:$/, '');
  const allowedSchemes = allowHttp ? ['https', 'http'] : ['https'];
  if (scheme === 'http' && allowHttpLoopback && LOOPBACK_HOSTS.has(parsed.hostname)) {
    // permitted local loopback for testing/local MCP
  } else if (!allowedSchemes.includes(scheme)) {
    throw new PluginContractError('E_BAD_MANIFEST', `URL scheme ${JSON.stringify(scheme)} is not permitted`, { path });
  }
  if (!parsed.hostname) {
    throw new PluginContractError('E_BAD_MANIFEST', 'URL must include a hostname', { path });
  }
  if (parsed.username !== '' || parsed.password !== '') {
    throw new PluginContractError('E_BAD_MANIFEST', 'URL must not contain credentials', { path });
  }
  if (forbidQueryFragment && (parsed.search !== '' || parsed.hash !== '' || str.includes('?') || str.includes('#'))) {
    throw new PluginContractError('E_BAD_MANIFEST', 'URL must not contain query or fragment', { path });
  }
  if (hasPathTraversal(parsed.pathname) || hasPathTraversal(str)) {
    throw new PluginContractError('E_BAD_MANIFEST', "URL path must not contain '..' traversal", { path });
  }
  return str;
}

function validateJsonSchema(schema, path) {
  const obj = requireObject(schema, path, 'E_BAD_MANIFEST');
  checkJsonValue(obj, path, { code: 'E_BAD_MANIFEST' });
  if (Object.hasOwn(obj, 'type') && obj.type !== undefined) {
    if (typeof obj.type === 'string') {
      requireCond(JSON_SCHEMA_TYPES.has(obj.type), 'E_BAD_MANIFEST', `Unknown JSON Schema type ${JSON.stringify(obj.type)}`, { path: `${path}.type` });
    } else if (Array.isArray(obj.type) && obj.type.length > 0) {
      obj.type.forEach((item, idx) => {
        requireCond(typeof item === 'string' && JSON_SCHEMA_TYPES.has(item), 'E_BAD_MANIFEST', 'Unknown JSON Schema type in union', { path: `${path}.type[${idx}]` });
      });
    } else {
      throw new PluginContractError('E_BAD_MANIFEST', 'Invalid JSON Schema type field', { path: `${path}.type` });
    }
  }
  if (Object.hasOwn(obj, 'properties')) {
    const props = requireObject(obj.properties, `${path}.properties`, 'E_BAD_MANIFEST');
    for (const [k, v] of Object.entries(props)) {
      requireObject(v, `${path}.properties.${k}`, 'E_BAD_MANIFEST');
    }
  }
  if (Object.hasOwn(obj, 'required')) {
    requireCond(
      Array.isArray(obj.required) && obj.required.every((x) => typeof x === 'string' && x.trim().length > 0),
      'E_BAD_MANIFEST',
      'JSON Schema required must be an array of non-empty strings',
      { path: `${path}.required` },
    );
  }
  return obj;
}

function scanDeclarativePayload(value, path, { forbidShell = true } = {}) {
  if (typeof value === 'string') {
    if (containsSecretLiteral(value)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Declarative payload must not contain raw secret or token literals', { path });
    }
    if (forbidShell && containsShellInterpolation(value)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Declarative bundle must not contain shell or executable interpolation', { path });
    }
    if (hasPathTraversal(value)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Declarative payload must not contain path traversal', { path });
    }
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((item, idx) => scanDeclarativePayload(item, `${path}[${idx}]`, { forbidShell }));
    return;
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (SECRET_FIELD_NAMES.has(k.toLowerCase())) {
        throw new PluginContractError('E_BAD_MANIFEST', `Raw secret field ${JSON.stringify(k)} is forbidden in declarative configuration`, { path: `${path}.${k}` });
      }
      scanDeclarativePayload(v, `${path}.${k}`, { forbidShell });
    }
  }
}

export function validateSourceRef(payload, path = '$.source_ref') {
  const obj = requireObject(payload, path, 'E_BAD_MANIFEST');
  const allowed = new Set(['kind', 'digest', 'commit', 'url', 'package_name', 'registry', 'path', 'lock_digest']);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.includes('ref')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Floating git ref field is forbidden; pin an immutable 40-hex commit SHA', { path: `${path}.ref` });
  }
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown source_ref fields: ${unknown.sort().join(', ')}`, { path });
  }

  const { kind } = obj;
  if (typeof kind !== 'string' || !SOURCE_KIND_SET.has(kind)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(kind)}`, { path: `${path}.kind` });
  }

  const out = { kind };
  if (obj.digest !== undefined && obj.digest !== null) {
    const dig = requireNonblankStr(obj.digest, `${path}.digest`, { code: 'E_BAD_MANIFEST', maxLen: 256 });
    requireCond(DIGEST_RE.test(dig), 'E_BAD_MANIFEST', 'digest must be a pinned sha256/sha512 hex or SRI integrity hash', { path: `${path}.digest` });
    out.digest = dig;
  }
  if (obj.lock_digest !== undefined && obj.lock_digest !== null) {
    const ldig = requireNonblankStr(obj.lock_digest, `${path}.lock_digest`, { code: 'E_BAD_MANIFEST', maxLen: 256 });
    requireCond(DIGEST_RE.test(ldig), 'E_BAD_MANIFEST', 'lock_digest must be a pinned sha256/sha512 hex or SRI integrity hash', { path: `${path}.lock_digest` });
    out.lock_digest = ldig;
  }
  if (obj.commit !== undefined && obj.commit !== null) {
    const commit = requireNonblankStr(obj.commit, `${path}.commit`, { code: 'E_BAD_MANIFEST', maxLen: 64 });
    requireCond(COMMIT_SHA_RE.test(commit), 'E_BAD_MANIFEST', 'git commit must be a lowercase 40-hex-digit SHA (floating refs/heads are forbidden)', { path: `${path}.commit` });
    out.commit = commit;
  }
  if (obj.package_name !== undefined && obj.package_name !== null) {
    const pkg = requireNonblankStr(obj.package_name, `${path}.package_name`, { code: 'E_BAD_MANIFEST', maxLen: NPM_PACKAGE_NAME_MAX_LEN });
    requireCond(NPM_PACKAGE_NAME_RE.test(pkg), 'E_BAD_MANIFEST', 'package_name must be a valid npm package name', { path: `${path}.package_name` });
    out.package_name = pkg;
  }
  if (obj.registry !== undefined && obj.registry !== null) {
    out.registry = validateCredentialFreeUrl(obj.registry, `${path}.registry`, { allowHttp: true, forbidQueryFragment: true });
  }

  if (kind === 'npm') {
    requireCond(out.digest !== undefined, 'E_BAD_MANIFEST', 'npm source requires immutable digest', { path: `${path}.digest` });
    requireCond(out.package_name !== undefined, 'E_BAD_MANIFEST', 'npm source requires package_name', { path: `${path}.package_name` });
  } else if (kind === 'git') {
    requireCond(out.commit !== undefined, 'E_BAD_MANIFEST', 'git source requires 40-hex commit SHA', { path: `${path}.commit` });
    requireCond(obj.url !== undefined && obj.url !== null, 'E_BAD_MANIFEST', 'git source requires canonical https URL', { path: `${path}.url` });
    const urlVal = validateCredentialFreeUrl(obj.url, `${path}.url`, { allowHttp: false, forbidQueryFragment: true });
    const parsed = new URL(urlVal);
    requireCond(/^(?:\/[^/]+){2,}$/.test(parsed.pathname), 'E_BAD_MANIFEST', 'git URL must name a repository with at least two path segments', { path: `${path}.url` });
    requireCond(!/\.(?:tgz|tar\.gz)$/i.test(parsed.pathname), 'E_BAD_MANIFEST', 'git URL must name a repository, not a tarball', { path: `${path}.url` });
    out.url = urlVal;
    if (obj.path !== undefined && obj.path !== null) {
      out.path = validateRelativePosixPath(obj.path, `${path}.path`);
    }
  } else if (kind === 'tarball') {
    requireCond(out.digest !== undefined, 'E_BAD_MANIFEST', 'tarball source requires immutable digest', { path: `${path}.digest` });
    requireCond(obj.url !== undefined && obj.url !== null, 'E_BAD_MANIFEST', 'tarball source requires URL', { path: `${path}.url` });
    out.url = validateCredentialFreeUrl(obj.url, `${path}.url`, { allowHttpLoopback: true });
  } else if (kind === 'local') {
    requireCond(out.digest !== undefined, 'E_BAD_MANIFEST', 'local source requires immutable digest', { path: `${path}.digest` });
    requireCond(obj.path !== undefined && obj.path !== null, 'E_BAD_MANIFEST', 'local source requires path', { path: `${path}.path` });
    const p = requireNonblankStr(obj.path, `${path}.path`, { code: 'E_BAD_MANIFEST', maxLen: 1024 });
    requireCond(!hasPathTraversal(p), 'E_BAD_MANIFEST', "local path must not contain '..' traversal", { path: `${path}.path` });
    requireCond(!containsShellInterpolation(p), 'E_BAD_MANIFEST', 'local path must not contain shell metacharacters', { path: `${path}.path` });
    out.path = p;
  } else if (kind === 'remote_mcp') {
    requireCond(obj.url !== undefined && obj.url !== null, 'E_BAD_MANIFEST', 'remote_mcp source requires endpoint URL', { path: `${path}.url` });
    out.url = validateCredentialFreeUrl(obj.url, `${path}.url`, { allowHttpLoopback: true });
  } else if (kind === 'first_party') {
    requireCond(out.digest !== undefined, 'E_BAD_MANIFEST', 'first_party source requires immutable digest', { path: `${path}.digest` });
    if (obj.path !== undefined && obj.path !== null) {
      out.path = validateRelativePosixPath(obj.path, `${path}.path`);
    }
  }
  return deepFreeze(out);
}

export function validateCapabilityDeclaration(payload, path = '$.capabilities[]') {
  const obj = requireObject(payload, path, 'E_BAD_MANIFEST');
  const allowed = new Set([
    'raw_name', 'kind', 'input_schema', 'display_alias',
    'description', 'output_schema', 'required', 'mutating',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown capability fields: ${unknown.sort().join(', ')}`, { path });
  }
  const rawName = requireNonblankStr(obj.raw_name, `${path}.raw_name`, { code: 'E_BAD_MANIFEST', maxLen: 128 });
  requireCond(RAW_CAPABILITY_NAME_RE.test(rawName) && !hasPathTraversal(rawName), 'E_BAD_MANIFEST', 'Capability raw_name must be a valid identifier without traversal', { path: `${path}.raw_name` });
  const required = Object.hasOwn(obj, 'required') ? requireBool(obj.required, `${path}.required`) : true;
  const mutating = Object.hasOwn(obj, 'mutating') ? requireBool(obj.mutating, `${path}.mutating`) : false;
  if (typeof obj.kind !== 'string' || !CAPABILITY_KIND_SET.has(obj.kind)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported capability kind ${JSON.stringify(obj.kind)}`, { path: `${path}.kind` });
  }
  const out = {
    raw_name: rawName,
    kind: obj.kind,
    input_schema: validateJsonSchema(obj.input_schema, `${path}.input_schema`),
    required,
    mutating,
  };
  if (obj.display_alias !== undefined && obj.display_alias !== null) {
    const alias = requireNonblankStr(obj.display_alias, `${path}.display_alias`, { maxLen: 128 });
    requireCond(!containsSecretLiteral(alias), 'E_BAD_MANIFEST', 'display_alias must not contain secret literals', { path: `${path}.display_alias` });
    out.display_alias = alias;
  }
  if (obj.description !== undefined && obj.description !== null) {
    out.description = requireNonblankStr(obj.description, `${path}.description`, { maxLen: 1024 });
  }
  if (obj.output_schema !== undefined && obj.output_schema !== null) {
    out.output_schema = validateJsonSchema(obj.output_schema, `${path}.output_schema`);
  }
  return deepFreeze(out);
}

export function validateCredentialRef(payload, path = '$.credential_refs[]') {
  const obj = requireObject(payload, path, 'E_BAD_MANIFEST');
  for (const key of Object.keys(obj)) {
    const lower = key.toLowerCase();
    if (SECRET_FIELD_NAMES.has(lower) || lower === 'value' || lower === 'raw') {
      throw new PluginContractError('E_BAD_MANIFEST', `Raw secret field ${JSON.stringify(key)} is strictly forbidden in credential_refs`, { path: `${path}.${key}` });
    }
  }
  const allowed = new Set(['ref_id', 'provider', 'auth_mode', 'scopes', 'required']);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown credential_ref fields: ${unknown.sort().join(', ')}`, { path });
  }
  const refId = requireNonblankStr(obj.ref_id, `${path}.ref_id`, { maxLen: 128 });
  requireCond(CREDENTIAL_REF_ID_RE.test(refId) && !containsSecretLiteral(refId), 'E_BAD_MANIFEST', 'credential ref_id must be a safe non-secret identifier', { path: `${path}.ref_id` });
  const provider = requireNonblankStr(obj.provider, `${path}.provider`, { maxLen: 128 });
  requireCond(!containsSecretLiteral(provider), 'E_BAD_MANIFEST', 'credential provider must not contain secret literals', { path: `${path}.provider` });
  if (typeof obj.auth_mode !== 'string' || !AUTH_MODE_SET.has(obj.auth_mode)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported credential auth_mode ${JSON.stringify(obj.auth_mode)}`, { path: `${path}.auth_mode` });
  }
  const rawScopes = Object.hasOwn(obj, 'scopes') ? obj.scopes : [];
  requireCond(Array.isArray(rawScopes), 'E_BAD_MANIFEST', 'scopes must be an array', { path: `${path}.scopes` });
  const scopes = rawScopes.map((s, idx) => {
    const val = requireNonblankStr(s, `${path}.scopes[${idx}]`, { maxLen: 256 });
    requireCond(!containsSecretLiteral(val), 'E_BAD_MANIFEST', 'scope must not contain secret literals', { path: `${path}.scopes[${idx}]` });
    return val;
  });
  const required = Object.hasOwn(obj, 'required') ? requireBool(obj.required, `${path}.required`) : true;
  return deepFreeze({ ref_id: refId, provider, auth_mode: obj.auth_mode, scopes, required });
}

export function validateUiEntry(payload, path = '$.ui_entry') {
  const obj = requireObject(payload, path, 'E_BAD_MANIFEST');
  const allowed = new Set(['resource_uri', 'mime_type', 'sandbox', 'protocol_version']);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown ui_entry fields: ${unknown.sort().join(', ')}`, { path });
  }
  const uri = requireNonblankStr(obj.resource_uri, `${path}.resource_uri`, { maxLen: 512 });
  if (/^(?:file:|\/|~|\\)/i.test(uri) || hasPathTraversal(uri)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'ui_entry.resource_uri must be a safe ui:// URI without host paths or traversal', { path: `${path}.resource_uri` });
  }
  requireCond(UI_RESOURCE_URI_RE.test(uri), 'E_BAD_MANIFEST', 'ui_entry.resource_uri must match ui://<host>[/<path>]', { path: `${path}.resource_uri` });
  const mime = requireNonblankStr(obj.mime_type ?? 'text/html;profile=mcp-app', `${path}.mime_type`, { maxLen: 128 });
  requireCond(MCP_APPS_MIME_RE.test(mime.trim()), 'E_BAD_MANIFEST', 'ui_entry.mime_type must be text/html;profile=mcp-app', { path: `${path}.mime_type` });
  const sb = requireNonblankStr(obj.sandbox ?? 'allow-scripts', `${path}.sandbox`, { maxLen: 256 });
  const tokens = sb.split(/\s+/).map((t) => t.trim().toLowerCase()).filter(Boolean);
  requireCond(tokens.length > 0, 'E_BAD_MANIFEST', 'ui_entry.sandbox must not be empty', { path: `${path}.sandbox` });
  for (const tok of tokens) {
    if (FORBIDDEN_UI_SANDBOX_TOKENS.has(tok)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Forbidden iframe sandbox directive ${JSON.stringify(tok)}`, { path: `${path}.sandbox` });
    }
    if (!ALLOWED_UI_SANDBOX_TOKENS.has(tok)) {
      throw new PluginContractError('E_UNSUPPORTED', `Unsupported iframe sandbox directive ${JSON.stringify(tok)}`, { path: `${path}.sandbox` });
    }
  }
  const proto = requireNonblankStr(obj.protocol_version ?? MCP_APP_PROTOCOL_VERSION, `${path}.protocol_version`, { maxLen: 64 });
  requireCond(proto === MCP_APP_PROTOCOL_VERSION, 'E_UNSUPPORTED', `Unsupported MCP Apps protocol version ${JSON.stringify(proto)}`, { path: `${path}.protocol_version` });
  return deepFreeze({ resource_uri: uri, mime_type: mime, sandbox: sb, protocol_version: proto });
}

function deriveCompatibilityClass(runtimeKind, declarativeOnly) {
  if (runtimeKind === 'mcp') return declarativeOnly ? 'declarative_bundle' : 'standard_mcp';
  if (runtimeKind === 'dsh-native') return 'tested_native_cordis';
  if (runtimeKind === 'hermes-native') return 'hermes_native';
  if (runtimeKind === 'external-agent') return 'external_agent';
  return 'unsupported';
}

export function validatePluginDescriptor(payload) {
  const obj = requireObject(payload, '$', 'E_BAD_MANIFEST');
  checkJsonValue(obj, '$', { code: 'E_BAD_MANIFEST' });
  const allowed = new Set([
    'schema_version', 'plugin_id', 'version', 'publisher',
    'source_kind', 'source_ref', 'runtime_kind', 'platforms',
    'engines_dsh', 'capabilities', 'required_grants', 'credential_refs',
    'ui_entry', 'declarative_only', 'declarative_config',
    'dependencies', 'required_host_features', 'compatibility_class',
  ]);
  const unknown = Object.keys(obj).filter((k) => !allowed.has(k));
  if (unknown.length > 0) {
    throw new PluginContractError('E_BAD_MANIFEST', `Unknown PluginDescriptor fields: ${unknown.sort().join(', ')}`, { path: '$' });
  }
  requireCond(obj.schema_version === CONTRACT_VERSION, 'E_BAD_MANIFEST', `schema_version must equal ${JSON.stringify(CONTRACT_VERSION)}`, { path: '$.schema_version' });
  const pluginId = validatePluginId(obj.plugin_id, '$.plugin_id');
  const version = validateSemver(obj.version, '$.version');
  const publisher = requireNonblankStr(obj.publisher, '$.publisher', { maxLen: 128 });
  requireCond(!hasPathTraversal(publisher) && !containsSecretLiteral(publisher), 'E_BAD_MANIFEST', 'publisher contains forbidden traversal or secret content', { path: '$.publisher' });
  if (typeof obj.source_kind !== 'string' || !SOURCE_KIND_SET.has(obj.source_kind)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(obj.source_kind)}`, { path: '$.source_kind' });
  }
  const sourceRef = validateSourceRef(obj.source_ref, '$.source_ref');
  requireCond(sourceRef.kind === obj.source_kind, 'E_BAD_MANIFEST', 'source_ref.kind must match source_kind', { path: '$.source_ref.kind' });
  if (typeof obj.runtime_kind !== 'string' || !RUNTIME_KIND_SET.has(obj.runtime_kind)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported runtime_kind ${JSON.stringify(obj.runtime_kind)}`, { path: '$.runtime_kind' });
  }
  const declarativeOnly = Object.hasOwn(obj, 'declarative_only') ? requireBool(obj.declarative_only, '$.declarative_only') : false;

  requireCond(Array.isArray(obj.platforms) && obj.platforms.length > 0, 'E_BAD_MANIFEST', 'platforms must be a non-empty array', { path: '$.platforms' });
  const platforms = obj.platforms.map((p, idx) => {
    if (typeof p !== 'string' || !PLATFORM_SET.has(p)) {
      throw new PluginContractError('E_UNSUPPORTED', `Unsupported platform ${JSON.stringify(p)}`, { path: `$.platforms[${idx}]` });
    }
    return p;
  });

  const out = {
    schema_version: CONTRACT_VERSION,
    plugin_id: pluginId,
    version,
    publisher,
    source_kind: obj.source_kind,
    source_ref: sourceRef,
    runtime_kind: obj.runtime_kind,
    platforms,
    declarative_only: declarativeOnly,
  };

  if (obj.engines_dsh !== undefined && obj.engines_dsh !== null) {
    out.engines_dsh = validateSemverRange(obj.engines_dsh, '$.engines_dsh');
  }

  requireCond(Array.isArray(obj.capabilities) && obj.capabilities.length > 0, 'E_BAD_MANIFEST', 'capabilities must be a non-empty array', { path: '$.capabilities' });
  const seenCaps = new Set();
  out.capabilities = obj.capabilities.map((cap, idx) => {
    const validated = validateCapabilityDeclaration(cap, `$.capabilities[${idx}]`);
    if (seenCaps.has(validated.raw_name)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Duplicate capability raw_name ${JSON.stringify(validated.raw_name)}`, { path: `$.capabilities[${idx}].raw_name` });
    }
    seenCaps.add(validated.raw_name);
    return validated;
  });

  const rawGrants = Object.hasOwn(obj, 'required_grants') ? obj.required_grants : [];
  requireCond(Array.isArray(rawGrants), 'E_BAD_MANIFEST', 'required_grants must be an array', { path: '$.required_grants' });
  out.required_grants = rawGrants.map((g, idx) => {
    if (typeof g !== 'string' || !GRANT_SCOPE_SET.has(g)) {
      throw new PluginContractError('E_UNSUPPORTED', `Unsupported required_grant ${JSON.stringify(g)}`, { path: `$.required_grants[${idx}]` });
    }
    return g;
  });

  const rawCreds = Object.hasOwn(obj, 'credential_refs') ? obj.credential_refs : [];
  requireCond(Array.isArray(rawCreds), 'E_BAD_MANIFEST', 'credential_refs must be an array', { path: '$.credential_refs' });
  const seenCreds = new Set();
  out.credential_refs = rawCreds.map((c, idx) => {
    const validated = validateCredentialRef(c, `$.credential_refs[${idx}]`);
    if (seenCreds.has(validated.ref_id)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Duplicate credential ref_id ${JSON.stringify(validated.ref_id)}`, { path: `$.credential_refs[${idx}].ref_id` });
    }
    seenCreds.add(validated.ref_id);
    return validated;
  });

  if (obj.ui_entry !== undefined && obj.ui_entry !== null) {
    out.ui_entry = validateUiEntry(obj.ui_entry, '$.ui_entry');
  }

  if (obj.declarative_config !== undefined && obj.declarative_config !== null) {
    const dcfg = requireObject(obj.declarative_config, '$.declarative_config', 'E_BAD_MANIFEST');
    scanDeclarativePayload(dcfg, '$.declarative_config', { forbidShell: true });
    out.declarative_config = dcfg;
  }

  if (obj.dependencies !== undefined && obj.dependencies !== null) {
    const deps = requireObject(obj.dependencies, '$.dependencies', 'E_BAD_MANIFEST');
    const cleanDeps = {};
    for (const [depName, depVer] of Object.entries(deps)) {
      requireCond(depName.length <= NPM_PACKAGE_NAME_MAX_LEN && NPM_PACKAGE_NAME_RE.test(depName), 'E_BAD_MANIFEST', `Invalid dependency package name ${JSON.stringify(depName)}`, { path: `$.dependencies.${depName}` });
      cleanDeps[depName] = validateSemverRange(depVer, `$.dependencies.${depName}`);
    }
    out.dependencies = cleanDeps;
  }

  const rawFeats = Object.hasOwn(obj, 'required_host_features') ? obj.required_host_features : [];
  requireCond(Array.isArray(rawFeats), 'E_BAD_MANIFEST', 'required_host_features must be an array', { path: '$.required_host_features' });
  out.required_host_features = rawFeats.map((f, idx) => {
    if (typeof f !== 'string' || !HOST_FEATURE_SET.has(f)) {
      throw new PluginContractError('E_UNSUPPORTED', `Unsupported required_host_feature ${JSON.stringify(f)}`, { path: `$.required_host_features[${idx}]` });
    }
    return f;
  });

  const compatClass = obj.compatibility_class ?? deriveCompatibilityClass(obj.runtime_kind, declarativeOnly);
  if (typeof compatClass !== 'string' || !COMPATIBILITY_CLASS_SET.has(compatClass)) {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported compatibility_class ${JSON.stringify(compatClass)}`, { path: '$.compatibility_class' });
  }
  out.compatibility_class = compatClass;

  return deepFreeze(out);
}
