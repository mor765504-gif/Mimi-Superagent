/**
 * AssistHub Plugin Host Market Discovery, Compatibility & Exact Install Target Planner (V17P-W08).
 *
 * Security & Honesty invariants:
 * 1. Discovery NEVER executes plugin code, imports plugin modules, or spawns plugin processes.
 * 2. Market URLs disallow embedded credentials, fragments, path traversal, and shell injection;
 *    local `file:` (and `git+file:`) sources are rejected unless `allowFixtureFile: true` is set.
 * 3. Format-1 index fetches enforce strict byte caps (default 5 MiB) and deadlines, reporting
 *    honest `ok`, `stale`, `unreachable`, `malformed`, `oversized`, and `unsupported` states.
 * 4. Compatibility checks evaluate `engines.dsh` ("0.2.3-alpha.2"), `engines.node`, `platform`/`os`,
 *    `arch`/`cpu`, and bundle constraints with zero silent exemptions.
 * 5. Install targets are deterministic and pinned (exact SemVer, 40-hex Git commit, or digest-pinned
 *    tarball); floating Git refs and unsigned sources are never treated as trusted.
 * 6. Plugin installation state is derived SOLELY from the caller-supplied canonical `installedState`
 *    map and NEVER inferred from market index metadata.
 */

import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, open, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

import {
  DSH_UPSTREAM_RUNTIME_VERSION,
  MarketIndexError,
  MarketSearch,
  NODE_PLATFORMS,
  PACKAGE_NAME_MAX_LENGTH,
  PACKAGE_NAME_RE,
  RemoteError,
  UnsupportedBundlePlatformError,
  assertBundlePlatform,
  evaluatePluginCompatibility,
  marketInstallTarget,
  normalizeIndexUrl as dshNormalizeIndexUrl,
  parseGitMarketIndexSource,
  parseMarketIndex,
  pinnedGitOrigin,
  semver,
  validatePackageManifest,
} from '../vendor/dsh-market/index.mjs'

const execFileAsync = promisify(execFile)

export const DEFAULT_DSH_VERSION = DSH_UPSTREAM_RUNTIME_VERSION
export const DEFAULT_MAX_INDEX_BYTES = 5 * 1024 * 1024 // 5 MiB
export const DEFAULT_HTTP_TIMEOUT_MS = 10_000
export const DEFAULT_GIT_TIMEOUT_MS = 30_000
export const DEFAULT_CACHE_TTL_MS = 300_000

export const MARKET_STATES = Object.freeze([
  'ok',
  'stale',
  'unreachable',
  'malformed',
  'oversized',
  'unsupported',
])

const EXACT_SEMVER_RE = /^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$/u
const COMMIT_SHA_RE = /^[0-9a-f]{40}$/u
const SAFE_SUBPATH_SEGMENT_RE = /^[A-Za-z0-9._@+-]+$/u
const DIGEST_RE = /^(?:sha(?:256|384|512)-[A-Za-z0-9+/]+={0,2}|sha256:[0-9a-f]{64})$/u
const SHELL_CONTROL_RE = /[\x00-\x1f\x7f\\;|`$<>]/u
const RAW_TRAVERSAL_RE = /(?:^|[\\/])\.\.(?:[\\/?#]|$)|(?:^|[\\/])\.(?:[\\/?#]|$)|%2e%2e|%2f|%5c|%00/iu
const ALLOWED_RUNTIME_KINDS = new Set(['mcp', 'dsh-native', 'hermes-native', 'external-agent', 'declarative'])
const ARCH_ALIASES = Object.freeze({
  x86_64: 'x64',
  amd64: 'x64',
  aarch64: 'arm64',
})

export class MarketSourceUrlError extends Error {
  constructor(message, { code = 'INVALID_INDEX_URL', state = 'malformed', reason = 'invalid-url', url = '' } = {}) {
    super(message)
    this.name = 'MarketSourceUrlError'
    this.code = code
    this.state = state
    this.reason = reason
    this.url = url
  }
}

export class UnpinnedInstallTargetError extends Error {
  constructor(message, { code = 'UNPINNED_INSTALL_TARGET', field = 'source', details = {} } = {}) {
    super(message)
    this.name = 'UnpinnedInstallTargetError'
    this.code = code
    this.field = field
    this.details = details
  }
}

function normalizeArch(arch) {
  if (typeof arch !== 'string' || arch.trim() === '') return process.arch
  const lower = arch.trim().toLowerCase()
  return Object.hasOwn(ARCH_ALIASES, lower) ? ARCH_ALIASES[lower] : lower
}

function normalizeNodeVersion(raw) {
  if (typeof raw !== 'string' || raw.trim() === '') return process.versions.node
  const cleaned = raw.trim().startsWith('v') ? raw.trim().slice(1) : raw.trim()
  if (semver.valid(cleaned) === null) {
    throw new Error(`Invalid host nodeVersion: ${JSON.stringify(raw)}; expected a semantic version`)
  }
  return cleaned
}

/**
 * Resolve and validate the host compatibility configuration.
 */
export function getDefaultHostCompatibilityConfig(overrides = {}) {
  if (typeof overrides !== 'object' || overrides === null || Array.isArray(overrides)) {
    throw new Error('hostConfig must be an object')
  }
  const dshVersion = overrides.dshVersion ?? DEFAULT_DSH_VERSION
  if (typeof dshVersion !== 'string' || semver.valid(dshVersion) === null) {
    throw new Error(`Invalid host dshVersion: ${JSON.stringify(dshVersion)}; expected a semantic version`)
  }
  const nodeVersion = normalizeNodeVersion(overrides.nodeVersion ?? process.versions.node)
  const platform = typeof overrides.platform === 'string' && overrides.platform.trim() !== ''
    ? overrides.platform.trim()
    : process.platform
  const arch = normalizeArch(overrides.arch ?? process.arch)
  const allowDshClientModules = overrides.allowDshClientModules === true
  const osRelease = typeof overrides.osRelease === 'string' ? overrides.osRelease : undefined
  const env = typeof overrides.env === 'object' && overrides.env !== null && !Array.isArray(overrides.env)
    ? overrides.env
    : {}

  return Object.freeze({
    dshVersion,
    nodeVersion,
    platform,
    arch,
    allowDshClientModules,
    ...(osRelease === undefined ? {} : { osRelease }),
    env,
  })
}

function parseGitFileFixtureSource(trimmed) {
  const inner = trimmed.slice(4) // strip "git+"
  let parsed
  try {
    parsed = new URL(inner)
  } catch {
    throw new MarketSourceUrlError('Invalid git+file fixture URL', {
      state: 'malformed',
      reason: 'git-source',
      url: '',
    })
  }
  if (parsed.protocol !== 'file:' || (parsed.hostname !== '' && parsed.hostname !== 'localhost')) {
    throw new MarketSourceUrlError('git+file fixture URLs must target local filesystem', {
      state: 'unsupported',
      reason: 'git-source',
      url: '',
    })
  }
  if (parsed.username !== '' || parsed.password !== '' || inner.includes('#')) {
    throw new MarketSourceUrlError('Git index addresses cannot contain credentials or fragments', {
      state: 'malformed',
      reason: 'credentials-or-fragment',
      url: '',
    })
  }
  const options = parsed.searchParams
  const path = options.get('path') ?? 'index.json'
  const requestedRef = options.get('ref') ?? undefined
  if ([...options].some(([k]) => k !== 'path' && k !== 'ref')
    || options.getAll('path').length > 1
    || options.getAll('ref').length > 1) {
    throw new MarketSourceUrlError('A Git index address accepts one path and one ref option', {
      state: 'malformed',
      reason: 'git-options',
      url: '',
    })
  }
  if (/[\x00-\x1f\x7f\\]/u.test(path) || path.split('/').some(part => part === '' || part === '.' || part === '..')) {
    throw new MarketSourceUrlError('Use an index file path relative to the repository root', {
      state: 'malformed',
      reason: 'path-traversal',
      url: '',
    })
  }
  if (requestedRef !== undefined && (/[\x00-\x20\x7f~^:?*\[\\]/u.test(requestedRef)
    || requestedRef === '@'
    || requestedRef === 'HEAD'
    || requestedRef.startsWith('-')
    || requestedRef.includes('..')
    || requestedRef.includes('@{')
    || requestedRef.endsWith('.')
    || requestedRef.split('/').some(part => part === '' || part.startsWith('.') || part.endsWith('.lock')))) {
    throw new MarketSourceUrlError('Use a Git branch name or a full commit SHA', {
      state: 'malformed',
      reason: 'git-ref',
      url: '',
    })
  }
  const ref = requestedRef !== undefined && /^[0-9a-f]{40}$/iu.test(requestedRef) ? requestedRef.toLowerCase() : requestedRef
  const repoUrlObj = new URL(parsed.href)
  repoUrlObj.search = ''
  const repoPath = fileURLToPath(repoUrlObj)
  if (!isAbsolute(repoPath)) {
    throw new MarketSourceUrlError('Local Git fixture repository path must be absolute', {
      state: 'malformed',
      reason: 'not-absolute',
      url: '',
    })
  }
  const canonicalUrlObj = new URL(repoUrlObj.href)
  if (path !== 'index.json') canonicalUrlObj.searchParams.set('path', path)
  if (ref !== undefined) canonicalUrlObj.searchParams.set('ref', ref)
  return {
    url: `git+${canonicalUrlObj.href}`,
    repository: repoPath,
    path,
    ...(ref === undefined ? {} : { ref }),
  }
}

/**
 * Validate and normalize a market index URL (`http:`, `https:`, `git+`, and `file:` ONLY when `allowFixtureFile: true`).
 * Rejects embedded credentials, fragments, path traversal, and shell/argument injection characters.
 */
export function validateAndNormalizeIndexUrl(rawUrl, options = {}) {
  if (typeof rawUrl !== 'string' || rawUrl.trim() === '') {
    throw new MarketSourceUrlError('Market index URL must be a non-empty string', {
      state: 'malformed',
      reason: 'empty',
      url: '',
    })
  }
  const trimmed = rawUrl.trim()
  if (SHELL_CONTROL_RE.test(trimmed) || /\s/u.test(trimmed)) {
    throw new MarketSourceUrlError('Market index URL contains forbidden control, whitespace, or shell characters', {
      state: 'malformed',
      reason: 'unsafe-characters',
      url: '',
    })
  }

  // Inspect raw path portion before URL parser collapses dot-segments ("/../").
  const withoutGitPrefix = trimmed.startsWith('git+') ? trimmed.slice(4) : trimmed
  const schemeMatch = /^([A-Za-z][A-Za-z0-9+.-]*):/u.exec(trimmed)
  if (schemeMatch === null) {
    throw new MarketSourceUrlError(`Not an absolute URL: ${trimmed}`, {
      state: 'malformed',
      reason: 'not-absolute',
      url: trimmed,
    })
  }

  // Extract raw pathname before '?' or '#' to catch uncollapsed '.' or '..' segments.
  const afterScheme = withoutGitPrefix.replace(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//u, '')
  const slashIdx = afterScheme.indexOf('/')
  if (slashIdx !== -1) {
    const qIdx = afterScheme.indexOf('?', slashIdx)
    const hIdx = afterScheme.indexOf('#', slashIdx)
    const endIdx = [qIdx, hIdx].filter(i => i !== -1).reduce((a, b) => Math.min(a, b), afterScheme.length)
    const rawPathname = afterScheme.slice(slashIdx, endIdx)
    if (RAW_TRAVERSAL_RE.test(rawPathname)) {
      throw new MarketSourceUrlError('Market index URL must not contain path traversal segments', {
        state: 'malformed',
        reason: 'path-traversal',
        url: '',
      })
    }
  }

  if (trimmed.startsWith('git+')) {
    if (trimmed.startsWith('git+http://')) {
      throw new MarketSourceUrlError('Git index URLs must not use unencrypted git+http://', {
        code: 'UNSUPPORTED_INDEX_SOURCE',
        state: 'unsupported',
        reason: 'insecure-git-scheme',
        url: '',
      })
    }
    if (trimmed.startsWith('git+file://')) {
      if (options.allowFixtureFile !== true) {
        throw new MarketSourceUrlError('git+file:// index URLs are disallowed unless allowFixtureFile=true', {
          code: 'UNSUPPORTED_INDEX_SOURCE',
          state: 'unsupported',
          reason: 'fixture-flag-required',
          url: '',
        })
      }
      const parsedGitFile = parseGitFileFixtureSource(trimmed)
      return {
        url: parsedGitFile.url,
        scheme: 'git',
        isFixture: true,
        sourceClassification: 'fixture',
        indexPinned: Boolean(parsedGitFile.ref && COMMIT_SHA_RE.test(parsedGitFile.ref)),
        git: parsedGitFile,
      }
    }
    let parsedGit
    try {
      parsedGit = parseGitMarketIndexSource(trimmed)
    } catch (error) {
      throw new MarketSourceUrlError(error instanceof Error ? error.message : 'Invalid Git index URL', {
        state: 'malformed',
        reason: 'git-source',
        url: '',
      })
    }
    const repoHost = new URL(parsedGit.repository).hostname
    if (repoHost.startsWith('-') || parsedGit.repository.startsWith('-')) {
      throw new MarketSourceUrlError('Git repository host must not start with "-"', {
        state: 'malformed',
        reason: 'option-injection',
        url: '',
      })
    }
    return {
      url: parsedGit.url,
      scheme: 'git',
      isFixture: false,
      sourceClassification: 'live',
      indexPinned: Boolean(parsedGit.ref && COMMIT_SHA_RE.test(parsedGit.ref)),
      git: parsedGit,
    }
  }

  let parsedUrl
  try {
    parsedUrl = new URL(trimmed)
  } catch {
    throw new MarketSourceUrlError(`Not an absolute URL: ${trimmed}`, {
      state: 'malformed',
      reason: 'not-absolute',
      url: trimmed,
    })
  }

  if (parsedUrl.protocol === 'file:') {
    if (parsedUrl.username !== '' || parsedUrl.password !== '' || trimmed.includes('#') || trimmed.includes('?')) {
      throw new MarketSourceUrlError('file: index URLs must not contain credentials, query, or fragment', {
        state: 'malformed',
        reason: 'credentials-or-fragment',
        url: trimmed,
      })
    }
    if (parsedUrl.hostname !== '' && parsedUrl.hostname !== 'localhost') {
      throw new MarketSourceUrlError('file: index URLs must not specify a remote host', {
        code: 'UNSUPPORTED_INDEX_SOURCE',
        state: 'unsupported',
        reason: 'remote-file-host',
        url: trimmed,
      })
    }
    if (options.allowFixtureFile !== true) {
      throw new MarketSourceUrlError('file: index URLs are disallowed unless allowFixtureFile=true', {
        code: 'UNSUPPORTED_INDEX_SOURCE',
        state: 'unsupported',
        reason: 'fixture-flag-required',
        url: trimmed,
      })
    }
    let localPath
    try {
      localPath = fileURLToPath(parsedUrl)
    } catch {
      throw new MarketSourceUrlError('Invalid file: URL path', {
        state: 'malformed',
        reason: 'invalid-file-path',
        url: trimmed,
      })
    }
    if (!isAbsolute(localPath)) {
      throw new MarketSourceUrlError('file: URL must resolve to an absolute path', {
        state: 'malformed',
        reason: 'not-absolute',
        url: trimmed,
      })
    }
    return {
      url: parsedUrl.href,
      scheme: 'file',
      isFixture: true,
      sourceClassification: 'fixture',
      indexPinned: false,
      filePath: localPath,
    }
  }

  if (parsedUrl.protocol !== 'https:' && parsedUrl.protocol !== 'http:') {
    throw new MarketSourceUrlError(`Unsupported market index scheme ${parsedUrl.protocol}`, {
      code: 'UNSUPPORTED_INDEX_SOURCE',
      state: 'unsupported',
      reason: 'scheme',
      url: trimmed,
    })
  }

  try {
    const normalized = dshNormalizeIndexUrl(trimmed)
    const normalizedUrl = new URL(normalized)
    if (normalizedUrl.hostname.startsWith('-')) {
      throw new MarketSourceUrlError('Market host must not start with "-"', {
        state: 'malformed',
        reason: 'option-injection',
        url: trimmed,
      })
    }
    return {
      url: normalized,
      scheme: normalizedUrl.protocol.slice(0, -1),
      isFixture: false,
      sourceClassification: 'live',
      indexPinned: false,
    }
  } catch (error) {
    if (error instanceof MarketSourceUrlError) throw error
    if (error instanceof RemoteError) {
      throw new MarketSourceUrlError(error.message, {
        state: error.details?.reason === 'scheme' ? 'unsupported' : 'malformed',
        reason: error.details?.reason ?? 'invalid-url',
        url: error.details?.url ?? trimmed,
      })
    }
    throw error
  }
}

/**
 * Convenience string-returning normalizer matching upstream signature, with optional fixture allowance.
 */
export function normalizeMarketIndexUrl(rawUrl, options = {}) {
  return validateAndNormalizeIndexUrl(rawUrl, options).url
}

function checkNpmConstraintList(list, actualValue, normalizeFn = v => v) {
  const positives = []
  const negatives = []
  for (const rawItem of list) {
    if (typeof rawItem !== 'string' || rawItem.trim() === '') {
      return { valid: false, matched: false }
    }
    const item = rawItem.trim()
    if (item.startsWith('!')) {
      negatives.push(normalizeFn(item.slice(1)))
    } else {
      positives.push(normalizeFn(item))
    }
  }
  const normalizedActual = normalizeFn(actualValue)
  if (negatives.includes(normalizedActual)) return { valid: true, matched: false }
  if (positives.length > 0 && !positives.includes(normalizedActual)) return { valid: true, matched: false }
  return { valid: true, matched: true }
}

/**
 * Evaluate compatibility of a plugin version or `package.json` manifest against actual host config.
 * Never grants silent exemptions: `compatible` is `true` iff every declared engine, platform, arch,
 * and bundle constraint is satisfied.
 */
export function evaluateHostCompatibility(manifestOrVersion, hostConfigInput = {}, options = {}) {
  const host = getDefaultHostCompatibilityConfig(hostConfigInput)
  const explicitExemptions = options.exemptions && typeof options.exemptions === 'object' ? options.exemptions : {}

  if (typeof manifestOrVersion !== 'object' || manifestOrVersion === null || Array.isArray(manifestOrVersion)) {
    throw new Error('Plugin manifest or version descriptor must be an object')
  }

  const name = typeof manifestOrVersion.name === 'string' && manifestOrVersion.name.trim() !== ''
    ? manifestOrVersion.name
    : '@unknown/plugin'
  const version = typeof manifestOrVersion.version === 'string' && manifestOrVersion.version.trim() !== ''
    ? manifestOrVersion.version
    : '0.0.0'

  const reasons = []
  const requirements = {}
  let hasUnsupported = false
  let exempted = false

  // 1. Structural manifest checks when `dsh` or `icon` or `dependencies` are present
  if (Object.hasOwn(manifestOrVersion, 'dsh') || Object.hasOwn(manifestOrVersion, 'icon')) {
    try {
      validatePackageManifest({ ...manifestOrVersion, name, version })
    } catch (error) {
      hasUnsupported = true
      const field = error?.path ?? 'manifest'
      const reasonMsg = error instanceof Error ? error.message : String(error)
      requirements[field] = reasonMsg
      reasons.push({
        code: reasonMsg.includes('traversal') || reasonMsg.includes('relative')
          ? 'manifest_path_traversal'
          : 'unsupported_manifest_field',
        field,
        expected: 'valid DSH package manifest v1',
        actual: reasonMsg,
        message: reasonMsg,
      })
    }
  }

  // 2. DSH runtime check (`engines.dsh` or `@deepseek-ai/dsh*` peerDependencies)
  try {
    const candidateManifest = {
      name,
      version,
      ...(Object.hasOwn(manifestOrVersion, 'engines') && manifestOrVersion.engines !== undefined
        ? { engines: manifestOrVersion.engines }
        : {}),
      ...(Object.hasOwn(manifestOrVersion, 'peerDependencies') && manifestOrVersion.peerDependencies !== undefined
        ? { peerDependencies: manifestOrVersion.peerDependencies }
        : {}),
    }
    const dshIssue = evaluatePluginCompatibility(candidateManifest, explicitExemptions, host.dshVersion)
    if (dshIssue !== undefined) {
      exempted = dshIssue.exempted
      for (const [reqKey, reqRange] of Object.entries(dshIssue.requirements)) {
        requirements[reqKey] = reqRange
        reasons.push({
          code: reqKey === 'engines.dsh' ? 'incompatible_dsh_engine' : 'incompatible_dsh_peer',
          field: reqKey,
          expected: reqRange,
          actual: host.dshVersion,
          message: `${reqKey} requires "${reqRange}", host dshVersion is "${host.dshVersion}"`,
        })
      }
    }
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error)
    requirements['engines.dsh'] = msg
    reasons.push({
      code: 'invalid_dsh_requirement',
      field: 'engines.dsh',
      expected: 'valid SemVer range',
      actual: msg,
      message: msg,
    })
  }

  // 3. Node runtime check (`engines.node`)
  if (Object.hasOwn(manifestOrVersion, 'engines')
    && typeof manifestOrVersion.engines === 'object'
    && manifestOrVersion.engines !== null
    && !Array.isArray(manifestOrVersion.engines)
    && Object.hasOwn(manifestOrVersion.engines, 'node')
    && manifestOrVersion.engines.node !== undefined) {
    const nodeRange = manifestOrVersion.engines.node
    if (typeof nodeRange !== 'string'
      || nodeRange.trim() === ''
      || nodeRange.startsWith('workspace:')
      || semver.validRange(nodeRange) === null) {
      requirements['engines.node'] = String(nodeRange)
      reasons.push({
        code: 'invalid_node_engine',
        field: 'engines.node',
        expected: 'valid SemVer range',
        actual: String(nodeRange),
        message: `engines.node must be a valid non-workspace SemVer range, got ${JSON.stringify(nodeRange)}`,
      })
    } else if (!semver.satisfies(host.nodeVersion, nodeRange, { includePrerelease: true })) {
      requirements['engines.node'] = nodeRange
      reasons.push({
        code: 'incompatible_node_engine',
        field: 'engines.node',
        expected: nodeRange,
        actual: host.nodeVersion,
        message: `engines.node requires "${nodeRange}", host nodeVersion is "${host.nodeVersion}"`,
      })
    }
  }

  // 4. DSH bundle platforms (`dsh.bundle.platforms` and/or top-level `platforms`)
  const dshObj = Object.hasOwn(manifestOrVersion, 'dsh')
    && typeof manifestOrVersion.dsh === 'object'
    && manifestOrVersion.dsh !== null
    && !Array.isArray(manifestOrVersion.dsh)
    ? manifestOrVersion.dsh
    : undefined

  const bundlePlatforms = dshObj?.bundle && typeof dshObj.bundle === 'object' && !Array.isArray(dshObj.bundle)
    ? dshObj.bundle.platforms
    : undefined

  for (const [fieldLabel, declaredPlatforms] of [
    ['dsh.bundle.platforms', bundlePlatforms],
    ['platforms', Object.hasOwn(manifestOrVersion, 'platforms') ? manifestOrVersion.platforms : undefined],
  ]) {
    if (declaredPlatforms === undefined) continue
    try {
      assertBundlePlatform(declaredPlatforms, host.platform, { env: host.env, osRelease: host.osRelease })
    } catch (error) {
      if (error instanceof UnsupportedBundlePlatformError) {
        const expected = declaredPlatforms.join(', ')
        requirements[fieldLabel] = expected
        reasons.push({
          code: 'incompatible_platform',
          field: fieldLabel,
          expected,
          actual: host.platform,
          message: error.message,
        })
      } else {
        const msg = error instanceof Error ? error.message : String(error)
        hasUnsupported = true
        requirements[fieldLabel] = msg
        reasons.push({
          code: 'invalid_platform_declaration',
          field: fieldLabel,
          expected: `non-empty list of ${NODE_PLATFORMS.join('|')}|wsl`,
          actual: JSON.stringify(declaredPlatforms),
          message: msg,
        })
      }
    }
  }

  // 5. Standard npm `os` field
  if (Object.hasOwn(manifestOrVersion, 'os') && manifestOrVersion.os !== undefined) {
    if (!Array.isArray(manifestOrVersion.os) || manifestOrVersion.os.length === 0) {
      hasUnsupported = true
      requirements.os = JSON.stringify(manifestOrVersion.os)
      reasons.push({
        code: 'invalid_os_declaration',
        field: 'os',
        expected: 'non-empty string array',
        actual: JSON.stringify(manifestOrVersion.os),
        message: 'Manifest os must be a non-empty array of platform strings',
      })
    } else {
      const check = checkNpmConstraintList(manifestOrVersion.os, host.platform, s => s.toLowerCase())
      if (!check.valid) {
        hasUnsupported = true
        requirements.os = JSON.stringify(manifestOrVersion.os)
        reasons.push({
          code: 'invalid_os_declaration',
          field: 'os',
          expected: 'non-empty string entries',
          actual: JSON.stringify(manifestOrVersion.os),
          message: 'Manifest os entries must be non-empty strings',
        })
      } else if (!check.matched) {
        const expected = manifestOrVersion.os.join(', ')
        requirements.os = expected
        reasons.push({
          code: 'incompatible_os',
          field: 'os',
          expected,
          actual: host.platform,
          message: `Package os [${expected}] excludes host platform "${host.platform}"`,
        })
      }
    }
  }

  // 6. Architecture (`cpu` and/or `arch`)
  for (const archField of ['cpu', 'arch']) {
    if (!Object.hasOwn(manifestOrVersion, archField) || manifestOrVersion[archField] === undefined) continue
    const rawArch = manifestOrVersion[archField]
    const archList = typeof rawArch === 'string' ? [rawArch] : rawArch
    if (!Array.isArray(archList) || archList.length === 0) {
      hasUnsupported = true
      requirements[archField] = JSON.stringify(rawArch)
      reasons.push({
        code: 'invalid_arch_declaration',
        field: archField,
        expected: 'non-empty architecture list',
        actual: JSON.stringify(rawArch),
        message: `Manifest ${archField} must be a non-empty array of architecture names`,
      })
    } else {
      const check = checkNpmConstraintList(archList, host.arch, normalizeArch)
      if (!check.valid) {
        hasUnsupported = true
        requirements[archField] = JSON.stringify(rawArch)
        reasons.push({
          code: 'invalid_arch_declaration',
          field: archField,
          expected: 'non-empty architecture strings',
          actual: JSON.stringify(rawArch),
          message: `Manifest ${archField} entries must be non-empty strings`,
        })
      } else if (!check.matched) {
        const expected = archList.join(', ')
        requirements[archField] = expected
        reasons.push({
          code: 'incompatible_arch',
          field: archField,
          expected,
          actual: host.arch,
          message: `Package ${archField} [${expected}] excludes host arch "${host.arch}"`,
        })
      }
    }
  }

  // 7. Unsupported DSH full-frontend client bundles & unknown runtime kinds
  if (dshObj !== undefined && Object.hasOwn(dshObj, 'client') && dshObj.client !== undefined && !host.allowDshClientModules) {
    hasUnsupported = true
    const clientPlatform = typeof dshObj.client?.platform === 'string' ? dshObj.client.platform : 'web'
    requirements['dsh.client'] = clientPlatform
    reasons.push({
      code: 'unsupported_dsh_client_bundle',
      field: 'dsh.client',
      expected: 'headless MCP or Cordis host plugin',
      actual: `dsh.client (${clientPlatform})`,
      message: 'DSH Web client UI bundles require unverified DSH frontend runtime and are unsupported by default',
    })
  }

  if (Object.hasOwn(manifestOrVersion, 'runtimeKind') && manifestOrVersion.runtimeKind !== undefined) {
    const rk = manifestOrVersion.runtimeKind
    if (typeof rk !== 'string' || !ALLOWED_RUNTIME_KINDS.has(rk)) {
      hasUnsupported = true
      requirements.runtimeKind = String(rk)
      reasons.push({
        code: 'unsupported_runtime_kind',
        field: 'runtimeKind',
        expected: [...ALLOWED_RUNTIME_KINDS].join('|'),
        actual: String(rk),
        message: `Unsupported plugin runtimeKind: ${JSON.stringify(rk)}`,
      })
    }
  }

  const compatible = reasons.length === 0
  return {
    compatible,
    status: compatible ? 'compatible' : (hasUnsupported ? 'unsupported' : 'incompatible'),
    unsupported: hasUnsupported,
    ...(compatible
      ? {}
      : {
        runtimeVersion: host.dshVersion,
        requirements,
        exempted,
      }),
    host: {
      dshVersion: host.dshVersion,
      nodeVersion: host.nodeVersion,
      platform: host.platform,
      arch: host.arch,
    },
    reasons,
  }
}

function validateCleanHttpUrl(rawUrl, fieldLabel, allowedProtocols = ['https:', 'http:']) {
  if (typeof rawUrl !== 'string' || rawUrl.trim() === '' || SHELL_CONTROL_RE.test(rawUrl)) {
    throw new UnpinnedInstallTargetError(`${fieldLabel} must be a valid URL string`, {
      code: 'INVALID_TARGET_URL',
      field: fieldLabel,
    })
  }
  const trimmed = rawUrl.trim()
  let parsed
  try {
    parsed = new URL(trimmed)
  } catch {
    throw new UnpinnedInstallTargetError(`${fieldLabel} must be an absolute URL`, {
      code: 'INVALID_TARGET_URL',
      field: fieldLabel,
    })
  }
  if (!allowedProtocols.includes(parsed.protocol)) {
    throw new UnpinnedInstallTargetError(`${fieldLabel} must use ${allowedProtocols.join(' or ')}`, {
      code: 'INVALID_TARGET_URL',
      field: fieldLabel,
    })
  }
  if (parsed.username !== '' || parsed.password !== '' || trimmed.includes('?') || trimmed.includes('#')) {
    throw new UnpinnedInstallTargetError(`${fieldLabel} must not contain credentials, query, or fragment`, {
      code: 'INVALID_TARGET_URL',
      field: fieldLabel,
    })
  }
  return parsed
}

function validateDigestOptional(rawDigest, fieldLabel) {
  if (rawDigest === undefined || rawDigest === null) return null
  if (typeof rawDigest !== 'string' || !DIGEST_RE.test(rawDigest.trim())) {
    throw new UnpinnedInstallTargetError(
      `${fieldLabel} must be a sha256:<64hex> or SRI sha256/384/512 base64 digest`,
      { code: 'INVALID_TARGET_DIGEST', field: fieldLabel },
    )
  }
  return rawDigest.trim()
}

/**
 * Extract a deterministic, pinned install target from a validated `(packageName, versionRecord)` or descriptor.
 * Rejects ranges, tags, floating Git branches/HEAD/short SHAs, credentials, path traversal, and unpinned tarballs.
 * Never marks unsigned sources as `trusted: true`.
 */
export function resolveInstallTarget(descriptor) {
  if (typeof descriptor !== 'object' || descriptor === null || Array.isArray(descriptor)) {
    throw new UnpinnedInstallTargetError('Install target descriptor must be an object', {
      code: 'INVALID_TARGET_DESCRIPTOR',
      field: '$',
    })
  }
  const packageName = descriptor.packageName ?? descriptor.name
  if (typeof packageName !== 'string' || packageName.length > PACKAGE_NAME_MAX_LENGTH || !PACKAGE_NAME_RE.test(packageName)) {
    throw new UnpinnedInstallTargetError(`Invalid npm packageName: ${JSON.stringify(packageName)}`, {
      code: 'INVALID_PACKAGE_NAME',
      field: 'packageName',
    })
  }
  const version = descriptor.version
  if (typeof version !== 'string' || !EXACT_SEMVER_RE.test(version)) {
    throw new UnpinnedInstallTargetError(`Install target version must be an exact SemVer version, got ${JSON.stringify(version)}`, {
      code: 'UNPINNED_VERSION',
      field: 'version',
    })
  }
  const src = descriptor.source
  if (typeof src !== 'object' || src === null || Array.isArray(src)) {
    throw new UnpinnedInstallTargetError('Install target source must be an object', {
      code: 'INVALID_TARGET_SOURCE',
      field: 'source',
    })
  }

  const sourceType = src.type
  if (sourceType === 'npm') {
    const registry = src.registry !== undefined && src.registry !== null
      ? validateCleanHttpUrl(src.registry, 'source.registry', ['https:', 'http:']).href
      : null
    const digest = validateDigestOptional(src.digest ?? src.integrity, 'source.digest')
    const dshTarget = marketInstallTarget(packageName, {
      version,
      source: { type: 'npm', ...(registry === null ? {} : { registry }) },
    })
    return {
      packageName,
      version,
      sourceType: 'npm',
      spec: dshTarget.spec,
      digest,
      commit: null,
      registry,
      repositoryUrl: null,
      tarballUrl: null,
      subpath: null,
      pinned: true,
      requiresDigestResolution: digest === null,
      trusted: false,
      trustStatus: 'unsigned_pinned',
      requiresApproval: true,
    }
  }

  if (sourceType === 'git') {
    if (typeof src.commit !== 'string' || !COMMIT_SHA_RE.test(src.commit)) {
      throw new UnpinnedInstallTargetError(
        `Git install target requires a lowercase 40-hex commit SHA; floating refs/tags are forbidden (got ${JSON.stringify(src.commit)})`,
        { code: 'UNPINNED_GIT_SOURCE', field: 'source.commit' },
      )
    }
    const repoUrlParsed = validateCleanHttpUrl(src.url, 'source.url', ['https:'])
    if (repoUrlParsed.href !== src.url
      || !/^(?:\/[^/]+){2,}$/u.test(repoUrlParsed.pathname)
      || /\.(?:tgz|tar\.gz)$/iu.test(src.url)) {
      throw new UnpinnedInstallTargetError(
        'Git source.url must be a canonical https repository URL with at least two path segments and not a tarball',
        { code: 'INVALID_GIT_URL', field: 'source.url' },
      )
    }
    let subpath = null
    if (src.path !== undefined && src.path !== null) {
      if (typeof src.path !== 'string' || src.path.trim() === '') {
        throw new UnpinnedInstallTargetError('Git source.path must be a non-empty relative path', {
          code: 'INVALID_GIT_SUBPATH',
          field: 'source.path',
        })
      }
      const segments = src.path.split('/')
      if (segments.some(seg => seg === '' || seg === '.' || seg === '..' || !SAFE_SUBPATH_SEGMENT_RE.test(seg))) {
        throw new UnpinnedInstallTargetError('Git source.path contains invalid or traversal segments', {
          code: 'INVALID_GIT_SUBPATH',
          field: 'source.path',
        })
      }
      subpath = src.path
    }
    const dshTarget = marketInstallTarget(packageName, {
      version,
      source: {
        type: 'git',
        url: repoUrlParsed.href,
        commit: src.commit,
        ...(subpath === null ? {} : { path: subpath }),
      },
    })
    return {
      packageName,
      version,
      sourceType: 'git',
      spec: dshTarget.spec,
      digest: null,
      commit: src.commit,
      registry: null,
      repositoryUrl: repoUrlParsed.href,
      tarballUrl: null,
      subpath,
      pinned: true,
      requiresDigestResolution: false,
      trusted: false,
      trustStatus: 'unsigned_pinned',
      requiresApproval: true,
    }
  }

  if (sourceType === 'tarball') {
    const tarballUrlParsed = validateCleanHttpUrl(src.url, 'source.url', ['https:', 'http:'])
    if (!/\.(?:tgz|tar\.gz)$/iu.test(tarballUrlParsed.pathname)) {
      throw new UnpinnedInstallTargetError('Tarball source.url must end with .tgz or .tar.gz', {
        code: 'INVALID_TARBALL_URL',
        field: 'source.url',
      })
    }
    const digest = validateDigestOptional(src.digest ?? src.integrity, 'source.digest')
    if (digest === null) {
      throw new UnpinnedInstallTargetError('Tarball install target requires a cryptographic sha256/sha384/sha512 digest', {
        code: 'UNPINNED_TARBALL_SOURCE',
        field: 'source.digest',
      })
    }
    return {
      packageName,
      version,
      sourceType: 'tarball',
      spec: tarballUrlParsed.href,
      digest,
      commit: null,
      registry: null,
      repositoryUrl: null,
      tarballUrl: tarballUrlParsed.href,
      subpath: null,
      pinned: true,
      requiresDigestResolution: false,
      trusted: false,
      trustStatus: 'unsigned_pinned',
      requiresApproval: true,
    }
  }

  throw new UnpinnedInstallTargetError(`Unsupported install source type: ${JSON.stringify(sourceType)}`, {
    code: 'UNSUPPORTED_SOURCE_TYPE',
    field: 'source.type',
  })
}

/**
 * Normalize an optional canonical installed-state map passed by the trusted host.
 * Market metadata NEVER contributes to this map.
 */
export function normalizeInstalledStateMap(installedState) {
  const canonical = new Map()
  if (installedState === undefined || installedState === null) return canonical

  const addRecord = (name, rawValue) => {
    if (typeof name !== 'string' || name.trim() === '') return
    if (typeof rawValue === 'string') {
      canonical.set(name, {
        name,
        installed: true,
        version: rawValue,
        enabled: false,
        lifecycleState: 'installed_disabled',
      })
      return
    }
    if (typeof rawValue !== 'object' || rawValue === null || Array.isArray(rawValue)) return
    const lifecycleState = typeof rawValue.lifecycleState === 'string'
      ? rawValue.lifecycleState
      : (typeof rawValue.state === 'string' ? rawValue.state : undefined)
    const isInstalled = rawValue.installed !== undefined
      ? Boolean(rawValue.installed)
      : (lifecycleState !== undefined ? lifecycleState !== 'absent' : typeof rawValue.version === 'string')
    canonical.set(name, {
      name,
      installed: isInstalled,
      version: typeof rawValue.version === 'string' ? rawValue.version : (typeof rawValue.installedVersion === 'string' ? rawValue.installedVersion : undefined),
      enabled: rawValue.enabled === true,
      lifecycleState: lifecycleState ?? (isInstalled ? 'installed_disabled' : 'absent'),
      availability: typeof rawValue.availability === 'string' ? rawValue.availability : undefined,
      update: typeof rawValue.update === 'string' ? rawValue.update : undefined,
      source: typeof rawValue.source === 'string' ? rawValue.source : undefined,
    })
  }

  if (Array.isArray(installedState)) {
    for (const item of installedState) {
      if (typeof item === 'object' && item !== null) {
        const pkgName = item.packageName ?? item.name ?? item.pluginId
        addRecord(pkgName, item)
      }
    }
    return canonical
  }

  if (typeof installedState === 'object') {
    for (const key of Object.keys(installedState)) {
      if (Object.hasOwn(installedState, key)) {
        addRecord(key, installedState[key])
      }
    }
  }
  return canonical
}

function computeInstallationStatus(canonicalRecord, measuredVersion) {
  if (canonicalRecord === undefined || (!canonicalRecord.installed && canonicalRecord.availability !== 'installation')) {
    return { status: 'not-installed', installed: false, enabled: false }
  }
  if (!canonicalRecord.installed) {
    return {
      status: 'provided',
      installed: false,
      enabled: Boolean(canonicalRecord.enabled),
      ...(canonicalRecord.version === undefined ? {} : { installedVersion: canonicalRecord.version }),
    }
  }
  if (canonicalRecord.version === undefined) {
    return {
      status: 'different-version',
      installed: true,
      enabled: Boolean(canonicalRecord.enabled),
      lifecycleState: canonicalRecord.lifecycleState,
    }
  }
  const installedVersion = canonicalRecord.version
  if (installedVersion === measuredVersion) {
    return {
      status: 'installed',
      installed: true,
      installedVersion,
      enabled: Boolean(canonicalRecord.enabled),
      lifecycleState: canonicalRecord.lifecycleState,
    }
  }
  const newer = semver.valid(installedVersion) !== null
    && semver.valid(measuredVersion) !== null
    && semver.gt(measuredVersion, installedVersion)
  return {
    status: newer ? 'update-available' : 'different-version',
    installed: true,
    installedVersion,
    enabled: Boolean(canonicalRecord.enabled),
    lifecycleState: canonicalRecord.lifecycleState,
  }
}

/**
 * Extract supplementary per-plugin / per-version compatibility & digest fields from raw JSON
 * BEFORE `parseMarketIndex` strips fields outside DSH's core format-1 record shape.
 */
function extractRawSupplementaryMap(rawJson) {
  const byPlugin = new Map()
  if (typeof rawJson !== 'object' || rawJson === null || Array.isArray(rawJson) || !Array.isArray(rawJson.plugins)) {
    return byPlugin
  }
  for (const rawPlugin of rawJson.plugins) {
    if (typeof rawPlugin !== 'object' || rawPlugin === null || Array.isArray(rawPlugin) || typeof rawPlugin.name !== 'string') {
      continue
    }
    const pluginExtra = {
      ...(Object.hasOwn(rawPlugin, 'platforms') ? { platforms: rawPlugin.platforms } : {}),
      ...(Object.hasOwn(rawPlugin, 'os') ? { os: rawPlugin.os } : {}),
      ...(Object.hasOwn(rawPlugin, 'cpu') ? { cpu: rawPlugin.cpu } : {}),
      ...(Object.hasOwn(rawPlugin, 'arch') ? { arch: rawPlugin.arch } : {}),
      ...(Object.hasOwn(rawPlugin, 'dsh') ? { dsh: rawPlugin.dsh } : {}),
      ...(Object.hasOwn(rawPlugin, 'runtimeKind') ? { runtimeKind: rawPlugin.runtimeKind } : {}),
      versions: new Map(),
    }
    if (Array.isArray(rawPlugin.versions)) {
      for (const rawVer of rawPlugin.versions) {
        if (typeof rawVer !== 'object' || rawVer === null || Array.isArray(rawVer) || typeof rawVer.version !== 'string') {
          continue
        }
        const rawSrc = typeof rawVer.source === 'object' && rawVer.source !== null && !Array.isArray(rawVer.source)
          ? rawVer.source
          : {}
        pluginExtra.versions.set(rawVer.version, {
          ...(Object.hasOwn(rawVer, 'engines') ? { engines: rawVer.engines } : {}),
          ...(Object.hasOwn(rawVer, 'peerDependencies') ? { peerDependencies: rawVer.peerDependencies } : {}),
          ...(Object.hasOwn(rawVer, 'platforms') ? { platforms: rawVer.platforms } : {}),
          ...(Object.hasOwn(rawVer, 'os') ? { os: rawVer.os } : {}),
          ...(Object.hasOwn(rawVer, 'cpu') ? { cpu: rawVer.cpu } : {}),
          ...(Object.hasOwn(rawVer, 'arch') ? { arch: rawVer.arch } : {}),
          ...(Object.hasOwn(rawVer, 'dsh') ? { dsh: rawVer.dsh } : {}),
          ...(Object.hasOwn(rawVer, 'runtimeKind') ? { runtimeKind: rawVer.runtimeKind } : {}),
          ...(Object.hasOwn(rawSrc, 'digest') ? { digest: rawSrc.digest } : {}),
          ...(Object.hasOwn(rawSrc, 'integrity') ? { integrity: rawSrc.integrity } : {}),
        })
      }
    }
    byPlugin.set(rawPlugin.name, pluginExtra)
  }
  return byPlugin
}

/**
 * Annotate one validated MarketPlugin with host compatibility, deterministic install targets,
 * defaultVersion selection, and canonical installed state.
 */
export function annotateMarketPlugin(plugin, {
  hostConfig = {},
  installedStateMap = new Map(),
  exemptions = {},
  supplementaryPlugin = undefined,
} = {}) {
  const host = getDefaultHostCompatibilityConfig(hostConfig)
  const canonicalRecord = installedStateMap instanceof Map
    ? installedStateMap.get(plugin.name)
    : normalizeInstalledStateMap(installedStateMap).get(plugin.name)

  const gitOrigin = canonicalRecord?.update === 'git' && canonicalRecord.source !== undefined
    ? pinnedGitOrigin(canonicalRecord.source)
    : undefined
  const installedVersion = canonicalRecord?.version

  const versions = plugin.versions.map((ver) => {
    const rawVerExtra = supplementaryPlugin?.versions?.get(ver.version)
    const mergedEngines = {
      ...(rawVerExtra?.engines && typeof rawVerExtra.engines === 'object' && !Array.isArray(rawVerExtra.engines)
        ? rawVerExtra.engines
        : {}),
      ...ver.engines,
    }
    const compatCandidate = {
      name: plugin.name,
      version: ver.version,
      ...(Object.keys(mergedEngines).length > 0 ? { engines: mergedEngines } : {}),
      ...(rawVerExtra?.peerDependencies !== undefined ? { peerDependencies: rawVerExtra.peerDependencies } : {}),
      ...(rawVerExtra?.platforms !== undefined
        ? { platforms: rawVerExtra.platforms }
        : (supplementaryPlugin?.platforms !== undefined ? { platforms: supplementaryPlugin.platforms } : {})),
      ...(rawVerExtra?.os !== undefined
        ? { os: rawVerExtra.os }
        : (supplementaryPlugin?.os !== undefined ? { os: supplementaryPlugin.os } : {})),
      ...(rawVerExtra?.cpu !== undefined
        ? { cpu: rawVerExtra.cpu }
        : (supplementaryPlugin?.cpu !== undefined ? { cpu: supplementaryPlugin.cpu } : {})),
      ...(rawVerExtra?.arch !== undefined
        ? { arch: rawVerExtra.arch }
        : (supplementaryPlugin?.arch !== undefined ? { arch: supplementaryPlugin.arch } : {})),
      ...(rawVerExtra?.dsh !== undefined
        ? { dsh: rawVerExtra.dsh }
        : (supplementaryPlugin?.dsh !== undefined ? { dsh: supplementaryPlugin.dsh } : {})),
      ...(rawVerExtra?.runtimeKind !== undefined
        ? { runtimeKind: rawVerExtra.runtimeKind }
        : (supplementaryPlugin?.runtimeKind !== undefined ? { runtimeKind: supplementaryPlugin.runtimeKind } : {})),
    }

    const compatibility = evaluateHostCompatibility(compatCandidate, host, { exemptions })
    const rawDigest = rawVerExtra?.digest ?? rawVerExtra?.integrity
    const target = resolveInstallTarget({
      packageName: plugin.name,
      version: ver.version,
      source: {
        ...ver.source,
        ...(rawDigest !== undefined ? { digest: rawDigest } : {}),
      },
    })
    const install = marketInstallTarget(plugin.name, ver)
    const update = gitOrigin !== undefined
      && installedVersion !== undefined
      && semver.valid(installedVersion) !== null
      && semver.gt(ver.version, installedVersion)
      && pinnedGitOrigin(install.spec) === gitOrigin

    return {
      ...ver,
      install,
      target,
      compatibility,
      update,
    }
  })

  const compatibleVersions = versions.filter(v => v.compatibility.compatible)
  const hasStable = plugin.versions.some(v => semver.prerelease(v.version) === null)
  const defaultVersion = compatibleVersions.find(v => !hasStable || semver.prerelease(v.version) === null)?.version
  const measured = defaultVersion ?? versions[0]?.version ?? ''

  return {
    ...plugin,
    versions,
    ...(defaultVersion === undefined ? {} : { defaultVersion }),
    compatible: compatibleVersions.length > 0,
    trusted: false,
    installation: computeInstallationStatus(canonicalRecord, measured),
  }
}

/**
 * Decode UTF-8, parse JSON, validate supplementary digests if any, and validate format-1 index.
 */
export function parseAndValidateMarketBody(bytes, normalizedUrl) {
  let text
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    return {
      ok: false,
      state: 'malformed',
      code: 'PLUGIN_MARKET_INVALID_INDEX',
      path: '$',
      reason: 'must be UTF-8',
      message: `${normalizedUrl}: must be UTF-8`,
    }
  }

  let parsedJson
  try {
    parsedJson = JSON.parse(text)
  } catch (error) {
    const reason = `must be JSON: ${error instanceof Error ? error.message : String(error)}`
    return {
      ok: false,
      state: 'malformed',
      code: 'PLUGIN_MARKET_INVALID_INDEX',
      path: '$',
      reason,
      message: `${normalizedUrl}: ${reason}`,
    }
  }

  if (typeof parsedJson === 'object'
    && parsedJson !== null
    && !Array.isArray(parsedJson)
    && typeof parsedJson.format === 'number'
    && Number.isInteger(parsedJson.format)
    && parsedJson.format > 1) {
    return {
      ok: false,
      state: 'unsupported',
      code: 'PLUGIN_MARKET_UNSUPPORTED_FORMAT',
      path: '$.format',
      reason: `unsupported market index format ${String(parsedJson.format)} (only format 1 is supported)`,
      message: `${normalizedUrl}: unsupported market index format ${String(parsedJson.format)}`,
    }
  }

  let index
  try {
    index = parseMarketIndex(parsedJson, normalizedUrl)
  } catch (error) {
    if (error instanceof MarketIndexError) {
      return {
        ok: false,
        state: 'malformed',
        code: 'PLUGIN_MARKET_INVALID_INDEX',
        path: error.path,
        reason: error.reason,
        message: `${normalizedUrl}: ${error.message}`,
      }
    }
    throw error
  }

  const supplementary = extractRawSupplementaryMap(parsedJson)
  // Pre-validate any supplementary digest fields so malformed digests fail closed at parse time
  for (const [pkgName, pExtra] of supplementary.entries()) {
    for (const [verStr, vExtra] of pExtra.versions.entries()) {
      const rawDigest = vExtra.digest ?? vExtra.integrity
      if (rawDigest !== undefined && rawDigest !== null) {
        try {
          validateDigestOptional(rawDigest, `$.plugins[${pkgName}@${verStr}].source.digest`)
        } catch (err) {
          return {
            ok: false,
            state: 'malformed',
            code: 'PLUGIN_MARKET_INVALID_INDEX',
            path: `$.plugins[${pkgName}].versions[${verStr}].source.digest`,
            reason: err.message,
            message: `${normalizedUrl}: ${err.message}`,
          }
        }
      }
    }
  }

  return {
    ok: true,
    index,
    supplementary,
    sha256: `sha256:${createHash('sha256').update(bytes).digest('hex')}`,
  }
}

async function fetchHttpBytes(url, { maxBytes, timeoutMs, fetchImpl = globalThis.fetch }) {
  const signal = AbortSignal.timeout(timeoutMs)
  let response
  try {
    response = await fetchImpl(url, {
      method: 'GET',
      redirect: 'error',
      signal,
      headers: { accept: 'application/json' },
    })
  } catch (error) {
    const isTimeout = signal.aborted || error?.name === 'TimeoutError' || error?.name === 'AbortError'
    const causeMsg = error instanceof Error && error.cause instanceof Error
      ? `${error.message}: ${error.cause.message}`
      : (error instanceof Error ? error.message : String(error))
    return {
      ok: false,
      state: 'unreachable',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: isTimeout ? 'timeout' : 'network',
      message: `Could not fetch ${url}: ${isTimeout ? `timed out after ${timeoutMs}ms` : causeMsg}`,
    }
  }

  if (!response.ok) {
    try { await response.body?.cancel() } catch {}
    return {
      ok: false,
      state: 'unreachable',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: `http_${response.status}`,
      httpStatus: response.status,
      message: `Could not fetch ${url}: HTTP ${response.status}`,
    }
  }

  const declaredLenHeader = response.headers.get('content-length')
  if (declaredLenHeader !== null && declaredLenHeader.trim() !== '') {
    const declaredBytes = Number(declaredLenHeader)
    if (Number.isFinite(declaredBytes) && declaredBytes > maxBytes) {
      try { await response.body?.cancel() } catch {}
      return {
        ok: false,
        state: 'oversized',
        code: 'PLUGIN_MARKET_OVERSIZED',
        reason: 'content-length-exceeded',
        maxBytes,
        observedBytes: declaredBytes,
        message: `Market index ${url} exceeds size limit (${declaredBytes} > ${maxBytes} bytes)`,
      }
    }
  }

  const chunks = []
  let total = 0
  try {
    if (response.body !== null && response.body !== undefined) {
      for await (const chunk of response.body) {
        const buf = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk)
        total += buf.byteLength
        if (total > maxBytes) {
          try { await response.body.cancel() } catch {}
          return {
            ok: false,
            state: 'oversized',
            code: 'PLUGIN_MARKET_OVERSIZED',
            reason: 'stream-size-exceeded',
            maxBytes,
            observedBytes: total,
            message: `Market index ${url} stream exceeds size limit (${total} > ${maxBytes} bytes)`,
          }
        }
        chunks.push(buf)
      }
    }
  } catch (error) {
    const isTimeout = signal.aborted || error?.name === 'TimeoutError' || error?.name === 'AbortError'
    const msg = error instanceof Error ? error.message : String(error)
    return {
      ok: false,
      state: 'unreachable',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: isTimeout ? 'timeout' : 'stream-error',
      message: `Failed reading market index ${url}: ${isTimeout ? `timed out after ${timeoutMs}ms` : msg}`,
    }
  }

  const out = new Uint8Array(total)
  let offset = 0
  for (const chunk of chunks) {
    out.set(chunk, offset)
    offset += chunk.byteLength
  }
  return { ok: true, bytes: out }
}

async function fetchFixtureFileBytes(filePath, url, { maxBytes }) {
  let handle
  try {
    handle = await open(filePath, 'r')
    const info = await handle.stat()
    if (!info.isFile()) {
      return {
        ok: false,
        state: 'unreachable',
        code: 'PLUGIN_MARKET_FETCH_FAILED',
        reason: 'not-regular-file',
        message: `Fixture index ${url} is not a regular file`,
      }
    }
    if (info.size > maxBytes) {
      return {
        ok: false,
        state: 'oversized',
        code: 'PLUGIN_MARKET_OVERSIZED',
        reason: 'file-size-exceeded',
        maxBytes,
        observedBytes: info.size,
        message: `Fixture index ${url} exceeds size limit (${info.size} > ${maxBytes} bytes)`,
      }
    }
    const buf = await handle.readFile()
    if (buf.byteLength > maxBytes) {
      return {
        ok: false,
        state: 'oversized',
        code: 'PLUGIN_MARKET_OVERSIZED',
        reason: 'file-size-exceeded',
        maxBytes,
        observedBytes: buf.byteLength,
        message: `Fixture index ${url} exceeds size limit (${buf.byteLength} > ${maxBytes} bytes)`,
      }
    }
    return { ok: true, bytes: new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength) }
  } catch (error) {
    return {
      ok: false,
      state: 'unreachable',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: error?.code === 'ENOENT' ? 'missing-file' : 'fs-error',
      message: `Could not read fixture index ${url}: ${error instanceof Error ? error.message : String(error)}`,
    }
  } finally {
    await handle?.close().catch(() => {})
  }
}

function buildSafeGitEnv(allowFixtureFile) {
  const safeKeys = ['PATH', 'HOME', 'TMPDIR', 'LANG', 'SystemRoot', 'GIT_SSH', 'GIT_SSH_COMMAND']
  const env = {}
  for (const key of safeKeys) {
    if (typeof process.env[key] === 'string') env[key] = process.env[key]
  }
  if (!env.GIT_SSH && !env.GIT_SSH_COMMAND) {
    env.GIT_SSH_COMMAND = 'ssh -o BatchMode=yes'
  }
  env.LC_ALL = 'C'
  env.GIT_TERMINAL_PROMPT = '0'
  env.GIT_ASKPASS = ''
  env.SSH_ASKPASS = ''
  env.SSH_ASKPASS_REQUIRE = 'never'
  env.GCM_INTERACTIVE = 'never'
  env.GIT_LFS_SKIP_SMUDGE = '1'
  env.GIT_LITERAL_PATHSPECS = '1'
  env.GIT_ALLOW_PROTOCOL = allowFixtureFile ? 'https:ssh:file' : 'https:ssh'
  return env
}

async function fetchGitIndexBytes(gitSource, { maxBytes, gitTimeoutMs, allowFixtureFile }) {
  const transports = allowFixtureFile ? ['https', 'ssh', 'file'] : ['https', 'ssh']
  const safetyFlags = [
    'core.askPass=',
    'core.hooksPath=/dev/null',
    'core.fsmonitor=false',
    'submodule.recurse=false',
    'gc.auto=0',
    'maintenance.auto=false',
    'protocol.allow=never',
    ...transports.map(t => `protocol.${t}.allow=always`),
    'http.followRedirects=false',
  ].flatMap(cfg => ['-c', cfg])

  const env = buildSafeGitEnv(allowFixtureFile)
  try {
    await execFileAsync('git', ['--version'], {
      env,
      timeout: Math.min(5000, gitTimeoutMs),
      maxBuffer: 4096,
      windowsHide: true,
    })
  } catch {
    return {
      ok: false,
      state: 'unsupported',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: 'git-unavailable',
      message: 'Git binary is unavailable on the Host',
    }
  }

  const workDir = await mkdtemp(join(tmpdir(), 'assisthub-mkt-git-'))
  try {
    await execFileAsync('git', [...safetyFlags, 'init', '--quiet', '--bare', '--template='], {
      cwd: workDir,
      env,
      timeout: gitTimeoutMs,
      maxBuffer: 64 * 1024,
      windowsHide: true,
    })

    const targetRef = gitSource.ref === undefined
      ? 'HEAD'
      : (COMMIT_SHA_RE.test(gitSource.ref) ? gitSource.ref : `refs/heads/${gitSource.ref}`)

    try {
      await execFileAsync(
        'git',
        [...safetyFlags, 'fetch', '--quiet', '--depth', '1', '--filter=blob:none', '--no-tags', '--', gitSource.repository, targetRef],
        {
          cwd: workDir,
          env,
          timeout: gitTimeoutMs,
          maxBuffer: 1024 * 1024,
          killSignal: 'SIGKILL',
          windowsHide: true,
        },
      )
    } catch (error) {
      const timedOut = Boolean(error?.killed || error?.signal === 'SIGKILL' || error?.code === 'ETIMEDOUT')
      return {
        ok: false,
        state: 'unreachable',
        code: 'PLUGIN_MARKET_FETCH_FAILED',
        reason: timedOut ? 'timeout' : 'git-fetch-failed',
        message: timedOut
          ? `Git fetch timed out after ${gitTimeoutMs}ms for ${gitSource.url}`
          : `Git could not fetch ${gitSource.url}`,
      }
    }

    const { stdout: treeBuf } = await execFileAsync(
      'git',
      [...safetyFlags, 'ls-tree', '-z', 'FETCH_HEAD', '--', gitSource.path],
      {
        cwd: workDir,
        env,
        encoding: 'buffer',
        timeout: gitTimeoutMs,
        maxBuffer: 256 * 1024,
        windowsHide: true,
      },
    )
    const treeOut = treeBuf.toString('utf8')
    let blobSha = null
    for (const line of treeOut.split('\0')) {
      const m = /^100(?:644|755) blob ([0-9a-f]+)\t(.+)$/su.exec(line)
      if (m !== null && m[2] === gitSource.path) {
        blobSha = m[1]
        break
      }
    }
    if (blobSha === null) {
      return {
        ok: false,
        state: 'unreachable',
        code: 'PLUGIN_MARKET_FETCH_FAILED',
        reason: 'missing-index-file',
        message: `No regular index file at ${gitSource.path} in ${gitSource.url}`,
      }
    }

    const { stdout: sizeBuf } = await execFileAsync(
      'git',
      [...safetyFlags, 'cat-file', '-s', blobSha],
      {
        cwd: workDir,
        env,
        encoding: 'buffer',
        timeout: gitTimeoutMs,
        maxBuffer: 4096,
        windowsHide: true,
      },
    )
    const blobBytes = Number(sizeBuf.toString('utf8').trim())
    if (!Number.isFinite(blobBytes) || blobBytes > maxBytes) {
      return {
        ok: false,
        state: 'oversized',
        code: 'PLUGIN_MARKET_OVERSIZED',
        reason: 'git-blob-exceeded',
        maxBytes,
        observedBytes: blobBytes,
        message: `Git market index ${gitSource.url} exceeds size limit (${blobBytes} > ${maxBytes} bytes)`,
      }
    }

    const { stdout: contentBuf } = await execFileAsync(
      'git',
      [...safetyFlags, 'cat-file', 'blob', blobSha],
      {
        cwd: workDir,
        env,
        encoding: 'buffer',
        timeout: gitTimeoutMs,
        maxBuffer: maxBytes + 4096,
        killSignal: 'SIGKILL',
        windowsHide: true,
      },
    )
    if (contentBuf.byteLength > maxBytes) {
      return {
        ok: false,
        state: 'oversized',
        code: 'PLUGIN_MARKET_OVERSIZED',
        reason: 'git-blob-exceeded',
        maxBytes,
        observedBytes: contentBuf.byteLength,
        message: `Git market index ${gitSource.url} exceeds size limit`,
      }
    }
    return { ok: true, bytes: new Uint8Array(contentBuf.buffer, contentBuf.byteOffset, contentBuf.byteLength) }
  } catch (error) {
    return {
      ok: false,
      state: 'unreachable',
      code: 'PLUGIN_MARKET_FETCH_FAILED',
      reason: 'git-read-failed',
      message: `Git could not read market index from ${gitSource.url}: ${error instanceof Error ? error.message : String(error)}`,
    }
  } finally {
    await rm(workDir, { recursive: true, force: true }).catch(() => {})
  }
}

function diskCachePathFor(cacheDir, normalizedUrl) {
  const key = createHash('sha256').update(normalizedUrl).digest('hex')
  return join(cacheDir, `${key}.json`)
}

async function readDiskCacheEntry(cacheDir, normalizedUrl, maxBytes) {
  if (!cacheDir) return undefined
  const filePath = diskCachePathFor(cacheDir, normalizedUrl)
  if (!existsSync(filePath)) return undefined
  try {
    const info = await stat(filePath)
    if (!info.isFile() || info.size > maxBytes * 2 + 65536) return undefined
    const payload = JSON.parse(await readFile(filePath, 'utf8'))
    if (payload?.url !== normalizedUrl || typeof payload.bodyBase64 !== 'string' || typeof payload.fetchedAt !== 'number') {
      return undefined
    }
    const bytes = Uint8Array.from(Buffer.from(payload.bodyBase64, 'base64'))
    if (bytes.byteLength > maxBytes) return undefined
    const parsed = parseAndValidateMarketBody(bytes, normalizedUrl)
    if (!parsed.ok) return undefined
    return {
      url: normalizedUrl,
      fetchedAt: payload.fetchedAt,
      expiresAt: typeof payload.expiresAt === 'number' ? payload.expiresAt : 0,
      sha256: parsed.sha256,
      index: parsed.index,
      supplementary: parsed.supplementary,
      search: new MarketSearch(parsed.index),
    }
  } catch {
    return undefined
  }
}

async function writeDiskCacheEntry(cacheDir, normalizedUrl, bytes, fetchedAt, expiresAt) {
  if (!cacheDir) return
  await mkdir(cacheDir, { recursive: true, mode: 0o700 })
  const targetPath = diskCachePathFor(cacheDir, normalizedUrl)
  const tmpPath = `${targetPath}.tmp-${process.pid}-${Date.now()}`
  const serialized = JSON.stringify({
    schema: 'assisthub-market-cache/1',
    url: normalizedUrl,
    fetchedAt,
    expiresAt,
    bodyBase64: Buffer.from(bytes).toString('base64'),
  })
  try {
    await writeFile(tmpPath, serialized, { encoding: 'utf8', mode: 0o600 })
    await rename(tmpPath, targetPath)
  } finally {
    await rm(tmpPath, { force: true }).catch(() => {})
  }
}

/**
 * Stateful MarketDiscoveryService with memory + optional disk cache, concurrent fetch deduplication,
 * strict byte/time limits, honest stale fallback, compatibility checks, and pinned target resolution.
 */
export class MarketDiscoveryService {
  constructor(options = {}) {
    this.maxBytes = options.maxBytes ?? DEFAULT_MAX_INDEX_BYTES
    this.timeoutMs = options.timeoutMs ?? DEFAULT_HTTP_TIMEOUT_MS
    this.gitTimeoutMs = options.gitTimeoutMs ?? DEFAULT_GIT_TIMEOUT_MS
    this.cacheTtlMs = options.cacheTtlMs ?? DEFAULT_CACHE_TTL_MS
    this.cacheDir = options.cacheDir ?? null
    this.allowFixtureFile = options.allowFixtureFile === true
    this.hostConfig = getDefaultHostCompatibilityConfig(options.hostConfig ?? {})
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch
    this.now = options.now ?? (() => Date.now())

    this._memoryCache = new Map()
    this._inflight = new Map()
  }

  async _loadCached(normalizedUrl, maxBytes) {
    const mem = this._memoryCache.get(normalizedUrl)
    if (mem !== undefined) return mem
    const disk = await readDiskCacheEntry(this.cacheDir, normalizedUrl, maxBytes)
    if (disk !== undefined) {
      this._memoryCache.set(normalizedUrl, disk)
    }
    return disk
  }

  async _fetchLiveDocument(urlInfo, { maxBytes, timeoutMs, gitTimeoutMs, cacheTtlMs }) {
    const existing = this._inflight.get(urlInfo.url)
    if (existing !== undefined) return existing

    const promise = (async () => {
      let rawResult
      if (urlInfo.scheme === 'file') {
        rawResult = await fetchFixtureFileBytes(urlInfo.filePath, urlInfo.url, { maxBytes })
      } else if (urlInfo.scheme === 'git') {
        rawResult = await fetchGitIndexBytes(urlInfo.git, {
          maxBytes,
          gitTimeoutMs,
          allowFixtureFile: urlInfo.isFixture,
        })
      } else {
        rawResult = await fetchHttpBytes(urlInfo.url, {
          maxBytes,
          timeoutMs,
          fetchImpl: this.fetchImpl,
        })
      }

      if (!rawResult.ok) return rawResult

      const parsed = parseAndValidateMarketBody(rawResult.bytes, urlInfo.url)
      if (!parsed.ok) return parsed

      const prevFetchedAt = this._memoryCache.get(urlInfo.url)?.fetchedAt ?? 0
      const nowTs = this.now()
      const fetchedAt = Math.max(nowTs, prevFetchedAt + 1)
      const expiresAt = nowTs + cacheTtlMs
      const record = {
        url: urlInfo.url,
        fetchedAt,
        expiresAt,
        sha256: parsed.sha256,
        index: parsed.index,
        supplementary: parsed.supplementary,
        search: new MarketSearch(parsed.index),
      }
      this._memoryCache.set(urlInfo.url, record)
      await writeDiskCacheEntry(this.cacheDir, urlInfo.url, rawResult.bytes, fetchedAt, expiresAt)
      return { ok: true, record }
    })().finally(() => {
      this._inflight.delete(urlInfo.url)
    })

    this._inflight.set(urlInfo.url, promise)
    return promise
  }

  async _resolveDocument(rawUrl, callOptions = {}) {
    const allowFixtureFile = callOptions.allowFixtureFile ?? this.allowFixtureFile
    const maxBytes = callOptions.maxBytes ?? this.maxBytes
    const timeoutMs = callOptions.timeoutMs ?? this.timeoutMs
    const gitTimeoutMs = callOptions.gitTimeoutMs ?? this.gitTimeoutMs
    const cacheTtlMs = callOptions.cacheTtlMs ?? this.cacheTtlMs
    const refresh = callOptions.refresh === true
    const allowStale = callOptions.allowStale !== false

    let urlInfo
    try {
      urlInfo = validateAndNormalizeIndexUrl(rawUrl, { allowFixtureFile })
    } catch (error) {
      if (error instanceof MarketSourceUrlError) {
        return {
          ok: false,
          state: error.state,
          code: error.code,
          url: error.url,
          reason: error.reason,
          message: error.message,
          stale: false,
          fromCache: false,
          isFixture: false,
        }
      }
      throw error
    }

    const nowTs = this.now()
    const cached = await this._loadCached(urlInfo.url, maxBytes)
    if (!refresh && cached !== undefined && (cached.expiresAt > nowTs || cached.fetchedAt === callOptions.fetchedAt)) {
      return {
        ok: true,
        state: 'ok',
        urlInfo,
        record: cached,
        fromCache: true,
        stale: false,
        ageMs: Math.max(0, nowTs - cached.fetchedAt),
      }
    }

    const live = await this._fetchLiveDocument(urlInfo, {
      maxBytes,
      timeoutMs,
      gitTimeoutMs,
      cacheTtlMs,
    })

    if (live.ok) {
      return {
        ok: true,
        state: 'ok',
        urlInfo,
        record: live.record,
        fromCache: false,
        stale: false,
        ageMs: 0,
      }
    }

    // Honest stale cache fallback when live refresh is unreachable and a prior validated snapshot exists.
    if (allowStale && cached !== undefined && live.state === 'unreachable') {
      return {
        ok: true,
        state: 'stale',
        urlInfo,
        record: cached,
        fromCache: true,
        stale: true,
        ageMs: Math.max(0, this.now() - cached.fetchedAt),
        staleReason: {
          state: live.state,
          code: live.code,
          reason: live.reason,
          ...(live.httpStatus === undefined ? {} : { httpStatus: live.httpStatus }),
          message: live.message,
        },
      }
    }

    return {
      ...live,
      url: urlInfo.url,
      stale: false,
      fromCache: false,
      isFixture: urlInfo.isFixture,
      sourceClassification: urlInfo.sourceClassification,
    }
  }

  /**
   * Fetch, validate, and annotate an entire market index.
   */
  async discover(rawUrl, options = {}) {
    const resolved = await this._resolveDocument(rawUrl, options)
    if (!resolved.ok) return resolved

    const host = getDefaultHostCompatibilityConfig(options.hostConfig ?? this.hostConfig)
    const installedStateMap = normalizeInstalledStateMap(options.installedState)
    const exemptions = options.exemptions ?? {}
    const { record, urlInfo } = resolved
    const { index } = record

    const entries = index.plugins.map(plugin => annotateMarketPlugin(plugin, {
      hostConfig: host,
      installedStateMap,
      exemptions,
      supplementaryPlugin: record.supplementary.get(plugin.name),
    }))

    return {
      ok: true,
      state: resolved.state,
      url: urlInfo.url,
      scheme: urlInfo.scheme,
      isFixture: urlInfo.isFixture,
      sourceClassification: urlInfo.sourceClassification,
      indexPinned: urlInfo.indexPinned,
      trusted: false,
      stale: resolved.stale,
      fromCache: resolved.fromCache,
      fetchedAt: record.fetchedAt,
      ageMs: resolved.ageMs,
      sha256: record.sha256,
      ...(resolved.staleReason === undefined ? {} : { staleReason: resolved.staleReason }),
      host,
      title: index.title,
      ...(index.description === undefined ? {} : { description: index.description }),
      metadata: index.metadata,
      entries,
      total: entries.length,
    }
  }

  /**
   * Search and paginate a market index without executing any plugin code.
   */
  async search(rawUrl, query = {}, options = {}) {
    const offset = query.offset ?? 0
    const limit = query.limit ?? 50
    if (!Number.isSafeInteger(offset) || offset < 0) {
      return {
        ok: false,
        state: 'malformed',
        code: 'PLUGIN_MARKET_INVALID_QUERY',
        field: 'offset',
        reason: 'range',
        message: 'offset must be a non-negative integer',
      }
    }
    if (!Number.isInteger(limit) || limit < 1 || limit > 100) {
      return {
        ok: false,
        state: 'malformed',
        code: 'PLUGIN_MARKET_INVALID_QUERY',
        field: 'limit',
        reason: 'range',
        message: 'limit must be an integer from 1 to 100',
      }
    }

    const resolved = await this._resolveDocument(rawUrl, {
      ...options,
      refresh: query.refresh ?? options.refresh,
      fetchedAt: query.fetchedAt ?? options.fetchedAt,
    })
    if (!resolved.ok) return resolved

    const host = getDefaultHostCompatibilityConfig(options.hostConfig ?? this.hostConfig)
    const installedStateMap = normalizeInstalledStateMap(options.installedState)
    const exemptions = options.exemptions ?? {}
    const { record, urlInfo } = resolved
    const sort = query.sort ?? (query.text && query.text.trim() !== '' ? { kind: 'relevance' } : { kind: 'index' })

    const matching = await record.search.select({
      text: query.text,
      category: query.category,
      labels: query.labels,
      sort,
    })
    const page = matching.slice(offset, offset + limit)
    const next = offset + page.length

    const entries = page.map(plugin => annotateMarketPlugin(plugin, {
      hostConfig: host,
      installedStateMap,
      exemptions,
      supplementaryPlugin: record.supplementary.get(plugin.name),
    }))

    return {
      ok: true,
      state: resolved.state,
      url: urlInfo.url,
      isFixture: urlInfo.isFixture,
      sourceClassification: urlInfo.sourceClassification,
      trusted: false,
      stale: resolved.stale,
      fromCache: resolved.fromCache,
      fetchedAt: record.fetchedAt,
      ageMs: resolved.ageMs,
      sha256: record.sha256,
      ...(resolved.staleReason === undefined ? {} : { staleReason: resolved.staleReason }),
      host,
      title: record.index.title,
      ...(record.index.description === undefined ? {} : { description: record.index.description }),
      metadata: record.index.metadata,
      entries,
      total: matching.length,
      nextOffset: next < matching.length ? next : null,
    }
  }

  /**
   * Inspect one plugin entry and optionally select/plan a specific or default version target.
   */
  async inspectPlugin(rawUrl, packageName, options = {}) {
    const resolved = await this._resolveDocument(rawUrl, options)
    if (!resolved.ok) return resolved

    const { record, urlInfo } = resolved
    const plugin = record.index.plugins.find(candidate => candidate.name === packageName)
    if (plugin === undefined) {
      return {
        ok: false,
        state: 'not_found',
        code: 'PLUGIN_MARKET_PLUGIN_NOT_FOUND',
        url: urlInfo.url,
        packageName,
        message: `Plugin ${packageName} is not listed in ${urlInfo.url}`,
      }
    }

    const host = getDefaultHostCompatibilityConfig(options.hostConfig ?? this.hostConfig)
    const installedStateMap = normalizeInstalledStateMap(options.installedState)
    const entry = annotateMarketPlugin(plugin, {
      hostConfig: host,
      installedStateMap,
      exemptions: options.exemptions ?? {},
      supplementaryPlugin: record.supplementary.get(plugin.name),
    })

    const requestedVersion = options.version
    const selectedVersionStr = requestedVersion ?? entry.defaultVersion ?? entry.versions[0]?.version
    const selectedVersion = entry.versions.find(v => v.version === selectedVersionStr)
    if (requestedVersion !== undefined && selectedVersion === undefined) {
      return {
        ok: false,
        state: 'not_found',
        code: 'PLUGIN_MARKET_VERSION_NOT_FOUND',
        url: urlInfo.url,
        packageName,
        version: requestedVersion,
        message: `Version ${packageName}@${requestedVersion} is not listed in ${urlInfo.url}`,
      }
    }

    return {
      ok: true,
      state: resolved.state,
      url: urlInfo.url,
      isFixture: urlInfo.isFixture,
      sourceClassification: urlInfo.sourceClassification,
      stale: resolved.stale,
      fromCache: resolved.fromCache,
      fetchedAt: record.fetchedAt,
      sha256: record.sha256,
      ...(resolved.staleReason === undefined ? {} : { staleReason: resolved.staleReason }),
      host,
      entry,
      selectedVersion: selectedVersion ?? null,
      selectedTarget: selectedVersion?.target ?? null,
    }
  }

  /**
   * Plan an exact, deterministic install target from a market index entry.
   * Refuses incompatible versions unless `requireCompatible === false`.
   */
  async planInstallTarget(rawUrl, packageName, options = {}) {
    const requireCompatible = options.requireCompatible !== false
    const inspected = await this.inspectPlugin(rawUrl, packageName, options)
    if (!inspected.ok) return inspected

    const { entry, selectedVersion } = inspected
    if (options.version === undefined && entry.defaultVersion === undefined && requireCompatible) {
      return {
        ok: false,
        state: entry.versions.some(v => v.compatibility.unsupported) ? 'unsupported' : 'incompatible',
        code: 'PLUGIN_INCOMPATIBLE',
        url: inspected.url,
        packageName,
        host: inspected.host,
        reasons: entry.versions.flatMap(v => v.compatibility.reasons.map(r => ({ version: v.version, ...r }))),
        versions: entry.versions.map(v => ({ version: v.version, compatibility: v.compatibility })),
        message: `No compatible version of ${packageName} is available for DSH ${inspected.host.dshVersion} (${inspected.host.platform}/${inspected.host.arch})`,
      }
    }

    if (selectedVersion === null) {
      return {
        ok: false,
        state: 'not_found',
        code: 'PLUGIN_MARKET_VERSION_NOT_FOUND',
        url: inspected.url,
        packageName,
        message: `No version available for ${packageName}`,
      }
    }

    if (requireCompatible && !selectedVersion.compatibility.compatible) {
      return {
        ok: false,
        state: selectedVersion.compatibility.unsupported ? 'unsupported' : 'incompatible',
        code: 'PLUGIN_INCOMPATIBLE',
        url: inspected.url,
        packageName,
        version: selectedVersion.version,
        host: inspected.host,
        compatibility: selectedVersion.compatibility,
        reasons: selectedVersion.compatibility.reasons,
        target: selectedVersion.target,
        message: `${packageName}@${selectedVersion.version} is incompatible with current host: ${selectedVersion.compatibility.reasons.map(r => r.message).join('; ')}`,
      }
    }

    return {
      ok: true,
      state: inspected.state,
      url: inspected.url,
      isFixture: inspected.isFixture,
      stale: inspected.stale,
      fromCache: inspected.fromCache,
      fetchedAt: inspected.fetchedAt,
      host: inspected.host,
      packageName,
      version: selectedVersion.version,
      compatibility: selectedVersion.compatibility,
      installation: entry.installation,
      target: selectedVersion.target,
    }
  }
}

export async function discoverMarketIndex(rawUrl, options = {}) {
  const service = new MarketDiscoveryService(options)
  return service.discover(rawUrl, options)
}

export async function searchMarketIndex(rawUrl, query = {}, options = {}) {
  const service = new MarketDiscoveryService(options)
  return service.search(rawUrl, query, options)
}

export async function inspectMarketPlugin(rawUrl, packageName, options = {}) {
  const service = new MarketDiscoveryService(options)
  return service.inspectPlugin(rawUrl, packageName, options)
}

export async function planMarketInstallTarget(rawUrl, packageName, options = {}) {
  const service = new MarketDiscoveryService(options)
  return service.planInstallTarget(rawUrl, packageName, options)
}
