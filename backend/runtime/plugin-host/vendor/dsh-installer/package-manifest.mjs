/**
 * Package manifest contracts and non-executing inspection helpers.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/util/package-manifest/src/{index,types}.ts (MIT License).
 * @module @deepseek-ai/dsh-package-manifest
 */

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

/**
 * Lifecycle script keys in npm package.json that execute code during install/build.
 */
export const LIFECYCLE_SCRIPT_KEYS = Object.freeze([
  'preinstall',
  'install',
  'postinstall',
  'prepare',
  'preprepare',
  'postprepare',
  'prepack',
  'postpack',
  'prepublish',
  'prepublishOnly',
])

const LIFECYCLE_SCRIPT_SET = new Set(LIFECYCLE_SCRIPT_KEYS)

/**
 * Parse a package.json object without executing any module code.
 *
 * @param {unknown} raw
 * @returns {Record<string, unknown>}
 */
export function normalizePackageManifest(raw) {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('package.json must be a JSON object')
  }
  const name = Object.hasOwn(raw, 'name') ? raw.name : undefined
  const version = Object.hasOwn(raw, 'version') ? raw.version : undefined
  if (typeof name !== 'string' || name.trim() === '') {
    throw new Error('package.json name must be a non-empty string')
  }
  if (typeof version !== 'string' || version.trim() === '') {
    throw new Error('package.json version must be a non-empty string')
  }
  return raw
}

/**
 * Read and parse `<dir>/package.json` without executing any JS.
 *
 * @param {string} dir
 * @returns {Record<string, unknown>}
 */
export function readPackageManifestFile(dir) {
  const filename = join(dir, 'package.json')
  const text = readFileSync(filename, 'utf8')
  return normalizePackageManifest(JSON.parse(text))
}

/**
 * Detect lifecycle install/build scripts declared in package.json `scripts`
 * (and optional `hasBindingGyp` hint for native node-gyp addons).
 *
 * @param {Record<string, unknown>} manifest
 * @param {{ hasBindingGyp?: boolean }} [options]
 * @returns {{ hasBuildScripts: boolean, detectedScripts: string[], scripts: Record<string, string>, hasNativeBinding: boolean }}
 */
export function detectLifecycleScripts(manifest, options = {}) {
  const detectedScripts = []
  const scripts = {}
  const rawScripts = manifest && typeof manifest === 'object' && Object.hasOwn(manifest, 'scripts')
    ? manifest.scripts
    : undefined

  if (rawScripts && typeof rawScripts === 'object' && !Array.isArray(rawScripts)) {
    for (const [key, val] of Object.entries(rawScripts)) {
      if (LIFECYCLE_SCRIPT_SET.has(key) && typeof val === 'string' && val.trim() !== '') {
        detectedScripts.push(key)
        scripts[key] = val
      }
    }
  }
  const hasNativeBinding = Boolean(options.hasBindingGyp)
  return {
    hasBuildScripts: detectedScripts.length > 0 || hasNativeBinding,
    detectedScripts: Object.freeze(detectedScripts),
    scripts: Object.freeze(scripts),
    hasNativeBinding,
  }
}

/**
 * Extract DSH-specific bundle/engines metadata without importing code.
 *
 * @param {Record<string, unknown>} manifest
 */
export function extractDshManifestInfo(manifest) {
  const engines = manifest?.engines && typeof manifest.engines === 'object' && !Array.isArray(manifest.engines)
    ? manifest.engines
    : {}
  const dsh = manifest?.dsh && typeof manifest.dsh === 'object' && !Array.isArray(manifest.dsh)
    ? manifest.dsh
    : undefined
  const bundle = dsh?.bundle && typeof dsh.bundle === 'object' && !Array.isArray(dsh.bundle)
    ? dsh.bundle
    : undefined
  const bundlePatches = bundle?.patch === undefined
    ? []
    : (Array.isArray(bundle.patch) ? bundle.patch : [bundle.patch])

  return {
    name: manifest.name,
    version: manifest.version,
    description: typeof manifest.description === 'string' ? manifest.description : undefined,
    enginesDsh: typeof engines.dsh === 'string' ? engines.dsh : undefined,
    enginesNode: typeof engines.node === 'string' ? engines.node : undefined,
    bundlePlatforms: Array.isArray(bundle?.platforms) ? [...bundle.platforms] : undefined,
    bundlePatches,
    hasClientUi: Boolean(dsh?.client),
    os: Array.isArray(manifest.os) ? [...manifest.os] : undefined,
    cpu: Array.isArray(manifest.cpu) ? [...manifest.cpu] : undefined,
  }
}
