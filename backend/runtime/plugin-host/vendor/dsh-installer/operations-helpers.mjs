/**
 * Selective pure helpers extracted from DSH plugin-manager operations & run-tree.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/boot/plugin-manager/src/{operations,run-tree}.ts (MIT License).
 * Zero external dependencies (no execa, typert, chokidar, or DSH agent loop).
 */

import { readFileSync } from 'node:fs'
import { rm } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { writeFileAtomic } from './atomic-write.mjs'

const TREE_WAIT_MS = 5_000
const TREE_POLL_MS = 15

/**
 * Resolve relative package specs against the caller's directory.
 * @param {string} argument
 * @param {string} cwd
 * @returns {string}
 */
export function anchorPathSpec(argument, cwd) {
  const match = /^(?<prefix>(?:file|link):)?(?<path>\.{1,2}(?:[/\\].*)?)$/.exec(argument)
  if (match?.groups?.path === undefined) return argument
  return `${match.groups.prefix ?? ''}${resolve(cwd, match.groups.path)}`
}

/**
 * Collect all direct dependencies declared across dependencies/devDependencies/optionalDependencies.
 * @param {Record<string, unknown>} manifest
 * @returns {Record<string, string>}
 */
export function directDependencies(manifest) {
  const dev = manifest?.devDependencies && typeof manifest.devDependencies === 'object' ? manifest.devDependencies : {}
  const deps = manifest?.dependencies && typeof manifest.dependencies === 'object' ? manifest.dependencies : {}
  const opt = manifest?.optionalDependencies && typeof manifest.optionalDependencies === 'object' ? manifest.optionalDependencies : {}
  return { ...dev, ...deps, ...opt }
}

/**
 * Read an optional UTF-8 file, returning `undefined` on `ENOENT`.
 * @param {string} filePath
 * @returns {string | undefined}
 */
export function optionalFile(filePath) {
  try {
    return readFileSync(filePath, 'utf8')
  } catch (error) {
    if (error?.code === 'ENOENT') return undefined
    throw error
  }
}

/**
 * Build `--registry=<url>` CLI argument when a registry URL is specified.
 * @param {string | null | undefined} registry
 * @returns {string[]}
 */
export function registryArguments(registry) {
  return registry ? [`--registry=${registry}`] : []
}

/**
 * Verify that an installed package manifest matches expected name/version (and optional bundle requirement).
 * @param {Record<string, unknown>} installedManifest
 * @param {{ name?: string, version?: string, requireBundle?: boolean }} expected
 * @returns {{ ok: boolean, unmet?: 'unexpected-package' | 'not-bundle', reason?: string }}
 */
export function verifyExpectedPackage(installedManifest, expected) {
  if (!expected) return { ok: true }
  const actualName = typeof installedManifest?.name === 'string' ? installedManifest.name : ''
  const actualVersion = typeof installedManifest?.version === 'string' ? installedManifest.version : ''
  if (expected.name !== undefined && actualName !== expected.name) {
    return {
      ok: false,
      unmet: 'unexpected-package',
      reason: `${actualName}@${actualVersion} installed where package ${expected.name} was expected`,
    }
  }
  if (expected.version !== undefined && actualVersion !== expected.version) {
    return {
      ok: false,
      unmet: 'unexpected-package',
      reason: `${actualName}@${actualVersion} installed where version ${expected.version} was expected`,
    }
  }
  if (expected.requireBundle && installedManifest?.dsh?.bundle === undefined) {
    return {
      ok: false,
      unmet: 'not-bundle',
      reason: `${actualName}@${actualVersion} declares no dsh.bundle`,
    }
  }
  return { ok: true }
}

/**
 * Whether one run leads its own POSIX process group.
 * @param {'cli' | 'service'} execution
 * @param {NodeJS.Platform} [platform]
 */
export function leadsOwnGroup(execution, platform = process.platform) {
  return execution === 'service' && platform !== 'win32'
}

function targetOf(pid, grouped, platform) {
  return platform !== 'win32' && grouped ? -pid : pid
}

/**
 * Whether any member of a run's process tree is still alive.
 * @param {{ pid?: number, grouped: boolean }} tree
 * @param {{ platform?: NodeJS.Platform, alive?: (target: number) => boolean }} [internals]
 */
export function treeAlive(tree, internals = {}) {
  const pid = tree?.pid
  if (pid === undefined || !Number.isSafeInteger(pid) || pid <= 0) return false
  const platform = internals.platform ?? process.platform
  const alive = internals.alive ?? ((target) => {
    process.kill(target, 0)
    return true
  })
  try {
    return alive(targetOf(pid, Boolean(tree.grouped), platform))
  } catch (error) {
    if (error?.code === 'EPERM') return true
    return false
  }
}

/**
 * Wait until a terminated run's tree is gone or timeout elapses.
 * @param {{ pid?: number, grouped: boolean }} tree
 * @param {{ platform?: NodeJS.Platform, alive?: (target: number) => boolean, waitMs?: number }} [internals]
 */
export async function awaitTreeGone(tree, internals = {}) {
  const deadline = Date.now() + (internals.waitMs ?? TREE_WAIT_MS)
  while (treeAlive(tree, internals)) {
    if (Date.now() >= deadline) return
    await new Promise(resolveFn => setTimeout(resolveFn, TREE_POLL_MS))
  }
}

/**
 * Record an active installer subprocess run tree under a staging directory.
 * @param {string} recordPath
 * @param {{ pid?: number, grouped: boolean }} tree
 */
export async function recordRun(recordPath, tree) {
  if (tree?.pid === undefined) return
  await writeFileAtomic(recordPath, `${JSON.stringify(tree)}\n`, { mode: 0o600, dirMode: 0o700 })
}

/**
 * Remove a recorded run file once the operation finishes.
 * @param {string} recordPath
 */
export async function clearRunRecord(recordPath) {
  await rm(recordPath, { force: true })
}

/**
 * Check whether an earlier recorded run is still alive; cleans up dead records.
 * @param {string} recordPath
 * @param {{ waitMs?: number, alive?: (target: number) => boolean }} [internals]
 * @returns {Promise<string | undefined>}
 */
export async function activeRecordedRun(recordPath, internals = {}) {
  const text = optionalFile(recordPath)
  if (text === undefined) return undefined
  let tree
  try {
    const value = JSON.parse(text)
    const pid = value?.pid
    const grouped = value?.grouped
    if (Number.isSafeInteger(pid) && pid > 0 && typeof grouped === 'boolean') {
      tree = { pid, grouped }
    }
  } catch {
    // malformed record handled below
  }
  if (tree === undefined) {
    return `installer: ${recordPath} does not name a valid package run record`
  }
  await awaitTreeGone(tree, internals)
  if (treeAlive(tree, internals)) {
    return `installer: process ${String(tree.pid)} from an earlier package operation is still running`
  }
  await rm(recordPath, { force: true })
  return undefined
}

const SAFE_AMBIENT_ENV_KEYS = new Set([
  'PATH',
  'LANG',
  'LC_ALL',
  'LC_CTYPE',
  'TZ',
  'TERM',
  'SYSTEMROOT',
  'COMSPEC',
  'WINDIR',
])

const FORBIDDEN_ENV_NAME_RE = /^(?:MIMI_|ASSISTHUB_|AWS_|OPENAI_|ANTHROPIC_|DEEPSEEK_|GOOGLE_|GEMINI_|AZURE_|GH_|GITHUB_|GITLAB_|NPM_|NODE_AUTH_|SSH_|GPG_|HOME$|USERPROFILE$|XDG_CONFIG_|XDG_DATA_)|(?:SECRET|TOKEN|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|PRIVATE)/i

/**
 * Construct a strictly scrubbed child environment for isolated installer/build commands.
 * Never inherits `MIMI_*`, `ASSISTHUB_*`, tokens, keys, credentials, or ambient `$HOME`.
 *
 * @param {Record<string, string | undefined>} [baseEnv]
 * @param {{ isolatedHome?: string, tmpDir?: string, extraEnv?: Record<string, string> }} [options]
 * @returns {Record<string, string>}
 */
export function scrubbedInstallEnv(baseEnv = process.env, options = {}) {
  const clean = {}
  const source = baseEnv && typeof baseEnv === 'object' ? baseEnv : {}
  for (const [k, v] of Object.entries(source)) {
    if (typeof v !== 'string') continue
    if (!SAFE_AMBIENT_ENV_KEYS.has(k)) continue
    if (FORBIDDEN_ENV_NAME_RE.test(k)) continue
    clean[k] = v
  }
  if (!clean.PATH) {
    clean.PATH = '/usr/bin:/bin:/usr/sbin:/sbin'
  }
  clean.CI = '1'
  clean.NO_COLOR = '1'
  clean.GIT_TERMINAL_PROMPT = '0'
  clean.GIT_CONFIG_NOSYSTEM = '1'
  if (options.isolatedHome) {
    clean.HOME = options.isolatedHome
    clean.XDG_CONFIG_HOME = join(options.isolatedHome, '.config')
    clean.XDG_CACHE_HOME = join(options.isolatedHome, '.cache')
    clean.GIT_CONFIG_GLOBAL = '/dev/null'
  }
  if (options.tmpDir) {
    clean.TMPDIR = options.tmpDir
    clean.TMP = options.tmpDir
    clean.TEMP = options.tmpDir
  }
  if (options.extraEnv && typeof options.extraEnv === 'object') {
    for (const [k, v] of Object.entries(options.extraEnv)) {
      if (typeof v !== 'string') continue
      if (FORBIDDEN_ENV_NAME_RE.test(k)) continue
      clean[k] = v
    }
  }
  return clean
}
