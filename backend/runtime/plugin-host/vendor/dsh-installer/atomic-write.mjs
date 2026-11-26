/**
 * Atomic file replacement and writer coordination.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/util/atomic-write/src/index.ts (MIT License).
 * @module @deepseek-ai/dsh-atomic-write
 */

import { createHash, randomBytes } from 'node:crypto'
import { lstat, mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { HarnessError } from './error.mjs'

const WINDOWS_TRANSIENT_RENAME_ERRORS = new Set(['EACCES', 'EBUSY', 'EPERM'])
const WINDOWS_RENAME_RETRY_INITIAL_MS = 20
const WINDOWS_RENAME_RETRY_MAX_MS = 200
const WINDOWS_RENAME_RETRY_LIMIT = 8

function isTransientWindowsRenameError(error) {
  if (process.platform !== 'win32') return false
  return WINDOWS_TRANSIENT_RENAME_ERRORS.has(error?.code ?? '')
}

async function renameAtomicTemp(temp, filename) {
  let delay = WINDOWS_RENAME_RETRY_INITIAL_MS
  for (let retries = 0; ; retries += 1) {
    try {
      await rename(temp, filename)
      return
    } catch (error) {
      if (!isTransientWindowsRenameError(error)) throw error
      if (retries >= WINDOWS_RENAME_RETRY_LIMIT) throw error
    }
    await new Promise(resolve => setTimeout(resolve, delay))
    delay = Math.min(delay * 2, WINDOWS_RENAME_RETRY_MAX_MS)
  }
}

/**
 * Replace `filename` with `content` in one atomic step, creating parent
 * directories. Writes a random-suffix sibling with exclusive create (`wx`)
 * and `options.mode`, then atomically renames it over `filename`.
 *
 * @param {string} filename
 * @param {string | Uint8Array} content
 * @param {{ mode: number, dirMode?: number }} options
 */
export async function writeFileAtomic(filename, content, options) {
  await mkdir(dirname(filename), {
    recursive: true,
    ...(options.dirMode === undefined ? {} : { mode: options.dirMode }),
  })
  const temp = `${filename}.${randomBytes(6).toString('hex')}.tmp`
  try {
    await writeFile(temp, content, { mode: options.mode, flag: 'wx' })
    await renameAtomicTemp(temp, filename)
  } catch (error) {
    await rm(temp, { force: true })
    throw error
  }
}

async function isLockContention(error, lockPath) {
  const code = error?.code
  if (code === 'EEXIST') return true
  if (code !== 'EPERM') return false
  try {
    await lstat(lockPath)
    return true
  } catch {
    return false
  }
}

function holderExited(record) {
  if (!/^\d+\n$/.test(record)) return false
  const pid = Number(record.trim())
  if (pid === 0 || pid > 0x7fffffff) return false
  if (pid === process.pid) return false
  try {
    process.kill(pid, 0)
    return false
  } catch (error) {
    return error?.code === 'ESRCH'
  }
}

async function readLockRecord(lockPath) {
  try {
    return await readFile(lockPath, 'utf8')
  } catch {
    return undefined
  }
}

async function takeOverExitedLock(lockPath) {
  const record = await readLockRecord(lockPath)
  if (record === undefined || !holderExited(record)) return false
  const claim = `${lockPath}.takeover-${createHash('sha256').update(record).digest('hex').slice(0, 16)}`
  try {
    await writeFile(claim, `${process.pid}\n`, { mode: 0o600, flag: 'wx' })
  } catch (error) {
    const code = error?.code
    if (code === 'EEXIST' || code === 'EPERM') return false
    throw error
  }
  try {
    if ((await readLockRecord(lockPath)) !== record || !holderExited(record)) return false
    try {
      await rm(lockPath, { force: true })
    } catch {
      return false
    }
    return true
  } finally {
    await rm(claim, { force: true }).catch(() => {})
  }
}

const LOCK_RETRY_INITIAL_MS = 20
const LOCK_RETRY_MAX_MS = 200
const DEFAULT_LOCK_WAIT_MS = 2_000

export class FileLockError extends HarnessError {
  /**
   * @param {string} lockPath
   */
  constructor(lockPath) {
    super(`atomic-write: timed out waiting for the writer lock at ${lockPath}`, 'FILE_LOCK_TIMEOUT')
    this.name = 'FileLockError'
    this.code = 'FILE_LOCK_TIMEOUT'
    this.lockPath = lockPath
  }
}

/**
 * Hold the cross-process writer lock for `filename` around one operation.
 *
 * @template T
 * @param {string} filename
 * @param {() => Promise<T>} operation
 * @param {{ signal?: AbortSignal, waitMs?: number }} [options]
 * @returns {Promise<T>}
 */
export async function withFileLock(filename, operation, options) {
  const lockPath = `${filename}.lock`
  await mkdir(dirname(lockPath), { recursive: true, mode: 0o700 })
  const deadline = Date.now() + (options?.waitMs ?? DEFAULT_LOCK_WAIT_MS)
  let delay = LOCK_RETRY_INITIAL_MS
  let retriedUnconfirmedPermissionError = false
  for (;;) {
    options?.signal?.throwIfAborted()
    try {
      await writeFile(lockPath, `${process.pid}\n`, { mode: 0o600, flag: 'wx' })
      break
    } catch (error) {
      if (!(await isLockContention(error, lockPath))) {
        if (process.platform !== 'win32'
          || error?.code !== 'EPERM'
          || retriedUnconfirmedPermissionError) throw error
        retriedUnconfirmedPermissionError = true
      } else if (await takeOverExitedLock(lockPath)) {
        continue
      }
    }
    if (Date.now() >= deadline) {
      throw new FileLockError(lockPath)
    }
    await wait(delay, undefined, { signal: options?.signal })
    delay = Math.min(delay * 2, LOCK_RETRY_MAX_MS)
  }
  try {
    options?.signal?.throwIfAborted()
    return await operation()
  } finally {
    await rm(lockPath, { force: true })
  }
}
