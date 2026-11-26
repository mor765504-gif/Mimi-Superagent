/**
 * Reading an install spec before materialization: which spec form it takes,
 * whether a registry name is accepted, and for a Git spec pinned to a commit
 * the canonical repository origin and subpath.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/boot/plugin-manager/src/install-spec.ts (MIT License).
 * Constructor parameter properties compiled to standard ESM fields for Node v26.13.1.
 * @module @deepseek-ai/dsh-plugin-manager/install-spec
 */

import { homedir } from 'node:os'
import { isAbsolute, resolve } from 'node:path'

/** The forms resolved through a git host: a host shorthand, a git URL, or a hosted repository URL. */
const GIT_SHORTHAND = /^(?:github|gitlab|bitbucket|gist):/i
const GIT_URL = /^git(?:\+[a-z]+)?:\/\/|^git@[^:]+:/i
const HOSTED_REPOSITORY_URL = /^https?:\/\/[^/]+\/[^/]+\/[^/#]+(?:\.git)?(?:#.*)?$/i

/** The hosts shorthands stand for. */
const GIT_SHORTHAND_HOSTS = Object.freeze({
  github: 'github.com',
  gitlab: 'gitlab.com',
  bitbucket: 'bitbucket.org',
  gist: 'gist.github.com',
})

/** A tarball, on disk or over HTTP. */
const TARBALL_SPEC = /\.(?:tgz|tar\.gz)(?:#.*)?$/i

/** An npm package name: lowercase URL-safe segments, an optional scope, no leading dot or underscore. */
const PACKAGE_NAME = /^(?:@[a-z0-9][a-z0-9._~-]*\/)?[a-z0-9][a-z0-9._~-]*$/
const PACKAGE_NAME_MAX_LENGTH = 214

/** A spec neither package manager nor registry would take; `reason` is what the caller reads. */
export class InvalidInstallSpecError extends Error {
  /**
   * @param {string} spec - the spec as typed, trimmed.
   * @param {string} reason - why it is refused, as one sentence.
   */
  constructor(spec, reason) {
    super(`plugin-manager: ${reason}: ${spec}`)
    this.name = 'InvalidInstallSpecError'
    this.spec = spec
    this.reason = reason
  }
}

function invalid(spec, reason) {
  return new InvalidInstallSpecError(spec, reason)
}

/** The host a git spec is cloned from: shorthand host, scp-like user@host, or URL host with port. */
function gitHost(spec) {
  const shorthand = /^([a-z]+):/i.exec(spec)?.[1]?.toLowerCase()
  if (shorthand !== undefined && Object.hasOwn(GIT_SHORTHAND_HOSTS, shorthand)) {
    return GIT_SHORTHAND_HOSTS[shorthand]
  }
  const scp = /^git@([^:]+):/i.exec(spec)?.[1]
  if (scp !== undefined) return scp.toLowerCase()
  return new URL(spec.replace(/^git\+/i, '')).host
}

/**
 * Parse a raw install spec into its normalized form.
 *
 * @param {string} raw
 * @returns {{ kind: 'registry', spec: string, name: string, range?: string }
 *   | { kind: 'path', spec: string, path: string }
 *   | { kind: 'tarball', spec: string, path?: string, host?: string }
 *   | { kind: 'git', spec: string, host: string }}
 */
export function parseInstallSpec(raw) {
  if (typeof raw !== 'string') throw invalid(String(raw ?? ''), 'the package spec must be a string')
  const spec = raw.trim()
  if (spec === '') throw invalid(spec, 'the package spec must not be empty')
  const localPath = spec.replace(/^(?:file|link):/, '')
  if (localPath !== spec || isAbsolute(localPath)) {
    if (!isAbsolute(localPath)) throw invalid(spec, 'a local path must be absolute')
    return TARBALL_SPEC.test(localPath)
      ? { kind: 'tarball', spec, path: localPath }
      : { kind: 'path', spec, path: localPath }
  }
  if (/^\.{1,2}(?:[\\/]|$)/.test(spec)) throw invalid(spec, 'a local path must be absolute')
  const git = GIT_SHORTHAND.test(spec) || GIT_URL.test(spec) || HOSTED_REPOSITORY_URL.test(spec)
  if (git && !TARBALL_SPEC.test(spec)) return { kind: 'git', spec, host: gitHost(spec) }
  if (/^https?:\/\//i.test(spec)) {
    if (TARBALL_SPEC.test(spec)) return { kind: 'tarball', spec, host: new URL(spec).host }
    throw invalid(spec, 'a URL must point at a git repository or a tarball')
  }
  const at = spec.indexOf('@', 1)
  const name = at === -1 ? spec : spec.slice(0, at)
  const range = at === -1 ? undefined : spec.slice(at + 1)
  if (name.length > PACKAGE_NAME_MAX_LENGTH || !PACKAGE_NAME.test(name)) {
    throw invalid(spec, 'not a package name the registry accepts')
  }
  if (range === '') throw invalid(spec, 'a version after @ must not be empty')
  return range === undefined ? { kind: 'registry', spec, name } : { kind: 'registry', spec, name, range }
}

/** A full SHA-1 commit name, as a fragment parameter of a Git spec. */
const FULL_COMMIT = /^[0-9a-f]{40}$/i

/**
 * Where a Git spec pinned to a full 40-hex commit installs from: lower-case host
 * and repository path without transport/user/.git, then `#` and the `path:` directory.
 * Returns `undefined` for non-Git specs or specs not pinned to a full 40-hex commit.
 *
 * @param {string} spec
 * @returns {string | undefined}
 */
export function pinnedGitOrigin(spec) {
  let parsed
  try {
    parsed = parseInstallSpec(spec)
  } catch (error) {
    if (!(error instanceof InvalidInstallSpecError)) throw error
    return undefined
  }
  const hash = parsed.spec.indexOf('#')
  if (parsed.kind !== 'git' || hash === -1) return undefined
  const parameters = parsed.spec.slice(hash + 1).split('&')
  const paths = parameters.filter(part => part.startsWith('path:'))
  const others = parameters.filter(part => !part.startsWith('path:'))
  if (paths.length > 1 || others.length !== 1 || !FULL_COMMIT.test(others.join(''))) return undefined
  const subPath = (paths[0]?.slice('path:'.length) ?? '').replace(/^\/+|\/+$/g, '')
  const location = parsed.spec.slice(0, hash)
    .replace(/^(github|gitlab|bitbucket|gist):/i, (_prefix, shorthand) => `${GIT_SHORTHAND_HOSTS[shorthand.toLowerCase()]}/`)
    .replace(/^git\+/i, '')
    .replace(/^[a-z][a-z0-9+.-]*:\/\//i, '')
    .replace(/^[^@/]+@/, '')
    .replace(/^([^/:]+):(?!\d)/, '$1/')
    .replace(/\/+$/, '')
    .replace(/\.git$/i, '')
    .replace(/^[^/]+/, host => host.toLowerCase())
  return `${location}#${subPath}`
}

/** A recorded dependency value resolved outside a registry. */
const NON_REGISTRY_VALUE = /^(?!(?:npm|jsr|workspace|catalog):)[a-z][a-z0-9+.-]*:|^[^@/:\s]+@[^:/\s]+:/i

/** User information in an http(s) URL, up to the last `@` before the path. */
export const HTTP_USER_INFO = /^((?:git\+)?https?:\/\/)[^/]*@/i

/**
 * Resolve a recorded dependency value to an installable spec without URL credentials.
 *
 * @param {string} name
 * @param {string} recorded
 * @param {string} profileDir
 * @param {string} [packageName]
 * @returns {string}
 */
export function dependencySpec(name, recorded, profileDir, packageName = name) {
  const local = /^(file|link):(.*)$/s.exec(recorded)
  let spec
  if (local !== null) {
    const resolvedPath = local[2].replace(/^~(?=$|[\\/])/, () => homedir())
    spec = `${local[1]}:${resolve(profileDir, resolvedPath)}`
  } else if (NON_REGISTRY_VALUE.test(recorded)) {
    spec = recorded.replace(HTTP_USER_INFO, '$1')
  } else {
    return `${name}@${recorded}`
  }
  return packageName === name ? spec : `${name}@${spec}`
}
