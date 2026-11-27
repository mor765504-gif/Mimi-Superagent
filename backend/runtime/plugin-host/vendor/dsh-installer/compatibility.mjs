/**
 * Evaluate plugin DSH requirements without importing plugin code.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/boot/app-boot/src/plugin-compatibility.ts (MIT License).
 */

import semver from './semver.mjs'

export const DSH_UPSTREAM_RUNTIME_VERSION = '0.2.3-alpha.2'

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
    if (range.trim().startsWith('workspace:')) {
      return { 'engines.dsh': range }
    }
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
    if (range.trim().startsWith('workspace:')) {
      unmet[name] = range
      continue
    }
    if (!satisfies(runtimeVersion, range)) unmet[name] = range
  }
  return unmet
}

/**
 * Check `engines.dsh` (else `@deepseek-ai/dsh*` peerDependencies) against pinned host DSH version.
 * Silent exemptions are disallowed (exempted is always false unless caller explicitly matches).
 *
 * @param {Record<string, unknown>} manifest
 * @param {string} [runtimeVersion]
 */
export function evaluatePluginCompatibility(manifest, runtimeVersion = getDshRuntimeVersion()) {
  runtimeVersionOf(runtimeVersion)
  const fields = objectOf(manifest, 'Plugin manifest')
  const requirements = unmetRequirements(fields, runtimeVersion)
  if (Object.keys(requirements).length === 0) return undefined
  const name = identityField(fields, 'name')
  const version = identityField(fields, 'version')
  return { name, version, runtimeVersion, requirements, exempted: false }
}
