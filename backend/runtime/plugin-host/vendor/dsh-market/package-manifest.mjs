/**
 * Shared declarations and non-executing validator for package.json.dsh fields.
 * Adapted from @deepseek-ai/dsh-package-manifest (packages/util/package-manifest/src/types.ts)
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 */

import semver from './semver.mjs'

export const PACKAGE_NAME_RE = /^(?:@[a-z0-9][a-z0-9._~-]*\/)?[a-z0-9][a-z0-9._~-]*$/u
export const PACKAGE_NAME_MAX_LENGTH = 214
export const LANGUAGE_ID_RE = /^[a-z]{2,8}(?:-[a-z0-9]{1,8})*$/u
export const ICON_EXT_RE = /\.(?:svg|png|jpe?g|webp)$/iu

export class PackageManifestValidationError extends Error {
  constructor(path, reason) {
    super(`${path} ${reason}`)
    this.name = 'PackageManifestValidationError'
    this.path = path
    this.reason = reason
  }
}

function fail(path, reason) {
  throw new PackageManifestValidationError(path, reason)
}

function plainObject(value, path) {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    fail(path, 'must be an object')
  }
  return value
}

function nonEmptyString(value, path) {
  if (typeof value !== 'string' || value.trim() === '') {
    fail(path, 'must be a non-empty string')
  }
  return value
}

function validateRelativeAssetPath(rawPath, path) {
  const text = nonEmptyString(rawPath, path)
  if (/[\x00-\x1f\x7f\\]/u.test(text) || text.startsWith('/') || /^[A-Za-z][A-Za-z0-9+.-]*:/u.test(text)) {
    fail(path, 'must be a relative POSIX path inside the package root')
  }
  const normalized = text.startsWith('./') ? text.slice(2) : text
  const parts = normalized.split('/')
  if (parts.length === 0 || parts.some(part => part === '' || part === '.' || part === '..')) {
    fail(path, 'must not contain empty, ".", or ".." path traversal segments')
  }
  return text
}

function validateDependencyMap(value, path) {
  const obj = plainObject(value, path)
  const out = {}
  for (const [depName, range] of Object.entries(obj)) {
    if (depName.length > PACKAGE_NAME_MAX_LENGTH || !PACKAGE_NAME_RE.test(depName)) {
      fail(`${path}[${JSON.stringify(depName)}]`, 'must be a valid npm package name')
    }
    if (typeof range !== 'string' || range.trim() === '') {
      fail(`${path}[${JSON.stringify(depName)}]`, 'must be a non-empty version specifier string')
    }
    Object.defineProperty(out, depName, { value: range, enumerable: true, writable: true, configurable: true })
  }
  return out
}

function validateStringList(value, path) {
  if (!Array.isArray(value)) fail(path, 'must be an array of strings')
  return value.map((item, idx) => nonEmptyString(item, `${path}[${idx}]`))
}

/**
 * Validate a parsed plugin `package.json` manifest against `DshPackageManifest` rules
 * without executing scripts or importing modules.
 */
export function validatePackageManifest(manifest, options = {}) {
  const requireVersion = options.requireVersion !== false
  const root = plainObject(manifest, '$')

  const name = nonEmptyString(root.name, '$.name')
  if (name.length > PACKAGE_NAME_MAX_LENGTH || !PACKAGE_NAME_RE.test(name)) {
    fail('$.name', 'must be a valid npm package name')
  }

  let version
  if (Object.hasOwn(root, 'version') && root.version !== undefined) {
    version = nonEmptyString(root.version, '$.version')
    if (semver.valid(version) === null || version.startsWith('v')) {
      fail('$.version', 'must be an exact SemVer version')
    }
  } else if (requireVersion) {
    fail('$.version', 'is required')
  }

  if (Object.hasOwn(root, 'description') && root.description !== undefined && typeof root.description !== 'string') {
    fail('$.description', 'must be a string')
  }

  if (Object.hasOwn(root, 'icon') && root.icon !== undefined) {
    const icon = validateRelativeAssetPath(root.icon, '$.icon')
    if (!ICON_EXT_RE.test(icon)) {
      fail('$.icon', 'must reference an SVG, PNG, JPEG, or WebP file')
    }
  }

  for (const depField of ['dependencies', 'optionalDependencies', 'peerDependencies']) {
    if (Object.hasOwn(root, depField) && root[depField] !== undefined) {
      validateDependencyMap(root[depField], `$.${depField}`)
    }
  }

  if (Object.hasOwn(root, 'engines') && root.engines !== undefined) {
    const engines = plainObject(root.engines, '$.engines')
    for (const [engineName, engineRange] of Object.entries(engines)) {
      if (engineRange !== undefined && typeof engineRange !== 'string') {
        fail(`$.engines.${engineName}`, 'must be a string')
      }
    }
  }

  for (const platformField of ['os', 'cpu']) {
    if (Object.hasOwn(root, platformField) && root[platformField] !== undefined) {
      validateStringList(root[platformField], `$.${platformField}`)
    }
  }

  if (Object.hasOwn(root, 'dsh') && root.dsh !== undefined) {
    const dsh = plainObject(root.dsh, '$.dsh')
    if (Object.hasOwn(dsh, 'manifestVersion') && dsh.manifestVersion !== undefined && dsh.manifestVersion !== 1) {
      fail('$.dsh.manifestVersion', 'must be 1')
    }
    if (Object.hasOwn(dsh, 'bundle') && dsh.bundle !== undefined) {
      const bundle = plainObject(dsh.bundle, '$.dsh.bundle')
      if (Object.hasOwn(bundle, 'platforms') && bundle.platforms !== undefined) {
        const platforms = validateStringList(bundle.platforms, '$.dsh.bundle.platforms')
        if (platforms.length === 0) fail('$.dsh.bundle.platforms', 'must not be empty')
      }
      if (Object.hasOwn(bundle, 'patch') && bundle.patch !== undefined) {
        if (typeof bundle.patch === 'string') {
          validateRelativeAssetPath(bundle.patch, '$.dsh.bundle.patch')
        } else if (Array.isArray(bundle.patch) && bundle.patch.length > 0) {
          bundle.patch.forEach((p, idx) => validateRelativeAssetPath(p, `$.dsh.bundle.patch[${idx}]`))
        } else {
          fail('$.dsh.bundle.patch', 'must be a relative path string or non-empty array of relative path strings')
        }
      }
      if (Object.hasOwn(bundle, 'listedByDefault')
        && bundle.listedByDefault !== undefined
        && typeof bundle.listedByDefault !== 'boolean') {
        fail('$.dsh.bundle.listedByDefault', 'must be a boolean')
      }
    }
    if (Object.hasOwn(dsh, 'client') && dsh.client !== undefined) {
      const client = plainObject(dsh.client, '$.dsh.client')
      nonEmptyString(client.platform, '$.dsh.client.platform')
    }
  }

  return {
    name,
    ...(version === undefined ? {} : { version }),
    ...(typeof root.description === 'string' ? { description: root.description } : {}),
    ...(typeof root.icon === 'string' ? { icon: root.icon } : {}),
    ...(root.engines !== undefined ? { engines: { ...root.engines } } : {}),
    ...(root.peerDependencies !== undefined ? { peerDependencies: { ...root.peerDependencies } } : {}),
    ...(root.dependencies !== undefined ? { dependencies: { ...root.dependencies } } : {}),
    ...(root.optionalDependencies !== undefined ? { optionalDependencies: { ...root.optionalDependencies } } : {}),
    ...(Array.isArray(root.os) ? { os: [...root.os] } : {}),
    ...(Array.isArray(root.cpu) ? { cpu: [...root.cpu] } : {}),
    ...(root.dsh !== undefined ? { dsh: structuredClone(root.dsh) } : {}),
  }
}
