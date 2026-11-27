/**
 * Evaluate plugin DSH & Host platform requirements without importing plugin code.
 * Adapted from:
 * - packages/boot/app-boot/src/plugin-compatibility.ts
 * - packages/boot/app-boot/src/bundle-platform.ts
 * - packages/util/native-command/src/host-environment.ts
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 */

import { release } from 'node:os'
import semver from './semver.mjs'

/** Exact pinned upstream DSH runtime version at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96. */
export const DSH_UPSTREAM_RUNTIME_VERSION = '0.2.3-alpha.2'

export const NODE_PLATFORMS = Object.freeze([
  'aix', 'android', 'darwin', 'freebsd', 'haiku', 'linux', 'openbsd', 'sunos', 'win32', 'cygwin', 'netbsd',
])

function objectOf(value, field) {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${field} must be an object`)
  }
  return value
}

function runtimeVersionOf(value) {
  if (typeof value !== 'string' || semver.valid(value) === null) {
    throw new Error(`Invalid dsh runtime version: ${JSON.stringify(value)}; expected a semantic version`)
  }
  return value
}

function identityField(manifest, field) {
  const value = Object.hasOwn(manifest, field) ? manifest[field] : undefined
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error(`Plugin manifest ${field} must be a non-empty string when dsh requirements are unmet`)
  }
  return value
}

/**
 * Return the pinned DSH compatibility host version ("0.2.3-alpha.2").
 */
export function getDshRuntimeVersion() {
  return runtimeVersionOf(DSH_UPSTREAM_RUNTIME_VERSION)
}

function satisfies(runtimeVersion, range) {
  return range.trim() !== '' && semver.satisfies(runtimeVersion, range, { includePrerelease: true })
}

function unmetRequirements(fields, runtimeVersion) {
  const engines = Object.hasOwn(fields, 'engines') ? objectOf(fields.engines, 'Plugin manifest engines') : {}
  if (Object.hasOwn(engines, 'dsh')) {
    const range = engines.dsh
    if (typeof range !== 'string') throw new Error('Plugin manifest engines.dsh must be a string')
    return satisfies(runtimeVersion, range) ? {} : { 'engines.dsh': range }
  }
  if (!Object.hasOwn(fields, 'peerDependencies')) return {}
  const dependencies = objectOf(fields.peerDependencies, 'Plugin manifest peerDependencies')
  const unmet = {}
  for (const [name, range] of Object.entries(dependencies)) {
    if (typeof range !== 'string') {
      throw new Error(`Plugin manifest peerDependencies[${JSON.stringify(name)}] must be a string`)
    }
    if (name !== '@deepseek-ai/dsh' && !name.startsWith('@deepseek-ai/dsh-')) continue
    const requirement = ['workspace:^', 'workspace:~', 'workspace:*'].includes(range) ? runtimeVersion : range
    if (!satisfies(runtimeVersion, requirement)) unmet[name] = range
  }
  return unmet
}

/**
 * Check the plugin's dsh requirements against the runtime. An own `engines.dsh` range decides alone and
 * peerDependencies are ignored; otherwise every @deepseek-ai/dsh or @deepseek-ai/dsh-* peer must match.
 * Prereleases participate in ranges.
 */
export function evaluatePluginCompatibility(
  manifest,
  exemptions = {},
  runtimeVersion = getDshRuntimeVersion(),
) {
  runtimeVersionOf(runtimeVersion)
  const fields = objectOf(manifest, 'Plugin manifest')
  const requirements = unmetRequirements(fields, runtimeVersion)
  if (Object.keys(requirements).length === 0) return undefined
  const name = identityField(fields, 'name')
  const version = identityField(fields, 'version')
  const key = `${name}@${version}`
  const exemptedVersions = Object.hasOwn(exemptions, key) ? exemptions[key] : undefined
  const exempted = exemptedVersions?.includes(runtimeVersion) === true
  return { name, version, runtimeVersion, requirements, exempted }
}

export function pluginCompatibilityWarning(issue) {
  const key = `${issue.name}@${issue.version}`
  return `Plugin ${key} is incompatible with dsh ${issue.runtimeVersion}: requirements ${JSON.stringify(issue.requirements)}. `
    + 'Running it may cause crashes or data loss. '
    + 'Update the plugin or install a plugin version compatible with this dsh runtime. '
    + `To accept this risk explicitly, grant the exact-version exemption for ${key} on dsh ${issue.runtimeVersion} with \`dsh plugin allow-version\` or the plugin manager, then retry the installation or restart dsh. `
    + `Exact-version exemption: ${issue.exempted ? 'active' : 'not active'}.`
}

/**
 * Identify a Linux process running under Windows Subsystem for Linux.
 */
export function isWsl(facts = {}) {
  if ((facts.platform ?? process.platform) !== 'linux') return false
  const env = facts.env ?? process.env
  return Boolean(env.WSL_DISTRO_NAME || env.WSL_INTEROP)
    || (facts.osRelease ?? release()).toLowerCase().includes('microsoft')
}

/** A valid bundle declaration excludes the operating system running DSH. */
export class UnsupportedBundlePlatformError extends Error {
  constructor(platforms, platform) {
    super(`Bundle supports Host platforms ${platforms.join(', ')}; the DSH Host is running ${platform}`)
    this.name = 'UnsupportedBundlePlatformError'
    this.platforms = platforms
    this.platform = platform
  }
}

/**
 * Validate package metadata and reject an unsupported Host before selecting or composing a bundle.
 */
export function assertBundlePlatform(platforms, platform, facts = {}) {
  if (platforms === undefined) return
  if (!Array.isArray(platforms) || platforms.length === 0
    || !platforms.every(value => typeof value === 'string' && (value === 'wsl' || NODE_PLATFORMS.includes(value)))) {
    throw new Error('dsh.bundle.platforms must be a nonempty list of Node platform names or wsl')
  }
  if (!platforms.includes(platform) && !(platforms.includes('wsl') && isWsl({ ...facts, platform }))) {
    throw new UnsupportedBundlePlatformError(platforms, platform)
  }
}
