/**
 * Reading an install spec before pnpm sees it: which of pnpm's spec forms it
 * takes, for a registry name whether it is one the registry can accept, and
 * for a Git spec pinned to a commit the repository directory it installs from.
 * Adapted from @deepseek-ai/dsh-plugin-manager/install-spec (packages/boot/plugin-manager/src/install-spec.ts)
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 */

import { homedir } from 'node:os'
import { isAbsolute, resolve } from 'node:path'

const GIT_SHORTHAND = /^(?:github|gitlab|bitbucket|gist):/i
const GIT_URL = /^git(?:\+[a-z]+)?:\/\/|^git@[^:]+:/i
const HOSTED_REPOSITORY_URL = /^https?:\/\/[^/]+\/[^/]+\/[^/#]+(?:\.git)?(?:#.*)?$/i
const GIT_SHORTHAND_HOSTS = Object.freeze({
  github: 'github.com', gitlab: 'gitlab.com', bitbucket: 'bitbucket.org', gist: 'gist.github.com',
})
const TARBALL_SPEC = /\.(?:tgz|tar\.gz)(?:#.*)?$/i
const PACKAGE_NAME = /^(?:@[a-z0-9][a-z0-9._~-]*\/)?[a-z0-9][a-z0-9._~-]*$/
const PACKAGE_NAME_MAX_LENGTH = 214
const FULL_COMMIT = /^[0-9a-f]{40}$/i
export const HTTP_USER_INFO = /^((?:git\+)?https?:\/\/)[^/]*@/i
const NON_REGISTRY_VALUE = /^(?!(?:npm|jsr|workspace|catalog):)[a-z][a-z0-9+.-]*:|^[^@/:\s]+@[^:/\s]+:/i

export class InvalidInstallSpecError extends Error {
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

function gitHost(spec) {
  const shorthand = /^([a-z]+):/i.exec(spec)?.[1]?.toLowerCase()
  if (shorthand !== undefined && Object.hasOwn(GIT_SHORTHAND_HOSTS, shorthand)) return GIT_SHORTHAND_HOSTS[shorthand]
  const scp = /^git@([^:]+):/i.exec(spec)?.[1]
  if (scp !== undefined) return scp.toLowerCase()
  return new URL(spec.replace(/^git\+/i, '')).host
}

export function parseInstallSpec(raw) {
  const spec = raw.trim()
  if (spec === '') throw invalid(spec, 'the package spec must not be empty')
  const path = spec.replace(/^(?:file|link):/, '')
  if (path !== spec || isAbsolute(path)) {
    if (!isAbsolute(path)) throw invalid(spec, 'a local path must be absolute')
    return TARBALL_SPEC.test(path) ? { kind: 'tarball', spec, path } : { kind: 'path', spec, path }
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
  const path = (paths[0]?.slice('path:'.length) ?? '').replace(/^\/+|\/+$/g, '')
  const location = parsed.spec.slice(0, hash)
    .replace(/^(github|gitlab|bitbucket|gist):/i, (_prefix, shorthand) => `${GIT_SHORTHAND_HOSTS[shorthand.toLowerCase()]}/`)
    .replace(/^git\+/i, '').replace(/^[a-z][a-z0-9+.-]*:\/\//i, '').replace(/^[^@/]+@/, '').replace(/^([^/:]+):(?!\d)/, '$1/')
    .replace(/\/+$/, '').replace(/\.git$/i, '').replace(/^[^/]+/, host => host.toLowerCase())
  return `${location}#${path}`
}

export function dependencySpec(name, recorded, profileDir, packageName = name) {
  const local = /^(file|link):(.*)$/s.exec(recorded)
  let spec
  if (local !== null) {
    const path = local[2].replace(/^~(?=$|[\\/])/, () => homedir())
    spec = `${local[1]}:${resolve(profileDir, path)}`
  } else if (NON_REGISTRY_VALUE.test(recorded)) {
    spec = recorded.replace(HTTP_USER_INFO, '$1')
  } else {
    return `${name}@${recorded}`
  }
  return packageName === name ? spec : `${name}@${spec}`
}
