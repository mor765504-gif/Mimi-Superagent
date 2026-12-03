/**
 * Hardened staging, archive/git/local extraction, digest verification, and
 * install/build script isolation for V17P-W03.
 *
 * Security invariants:
 * - Zero external npm dependencies (Node built-ins + vendored MIT DSH helpers).
 * - Pure-JS USTAR/GNU/PAX tar parser rejects path traversal, absolute paths,
 *   Windows drive prefixes, escaping symlinks/hardlinks, device/FIFO nodes,
 *   and tar bombs BEFORE touching disk.
 * - Default package materialization NEVER executes lifecycle install scripts
 *   (`ignoreScripts: true`). Unapproved scripts fail closed (`E_DEP_BUILD_FAILED`).
 * - Approved build scripts run ONLY with scrubbed env (never inheriting MIMI_*,
 *   ASSISTHUB_*, tokens, keys, or ambient $HOME) and optional OS sandbox wrapper.
 */

import { execFile } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import path from 'node:path'
import zlib from 'node:zlib'

import {
  PluginContractError,
  containsShellInterpolation,
  hasPathTraversal,
  validatePluginDescriptor,
} from '../contracts/index.mjs'
import {
  activeRecordedRun,
  clearRunRecord,
  detectLifecycleScripts,
  evaluatePluginCompatibility,
  extractDshManifestInfo,
  leadsOwnGroup,
  normalizePackageManifest,
  recordRun,
  scrubbedInstallEnv,
  semver,
  verifyExpectedPackage,
  writeFileAtomic,
} from '../vendor/dsh-installer/index.mjs'

export const DEFAULT_MAX_ARCHIVE_BYTES = 32 * 1024 * 1024 // 32 MiB
export const DEFAULT_MAX_EXTRACTED_BYTES = 64 * 1024 * 1024 // 64 MiB
export const DEFAULT_MAX_ENTRY_BYTES = 32 * 1024 * 1024 // 32 MiB
export const DEFAULT_MAX_FILES = 5_000
export const DEFAULT_COMMAND_TIMEOUT_MS = 60_000

const WINDOWS_DRIVE_RE = /^[A-Za-z]:/
const YAML_JS_TAG_RE = /(?:^|\s)!!js(?:\/|\b)/i
const COMMIT_SHA_RE = /^[0-9a-f]{40}$/

/**
 * Compute deterministic SHA-256 hex digest and SHA-512 SRI integrity of a buffer.
 * @param {Uint8Array | Buffer} buffer
 * @returns {{ sha256: string, sha512: string, sri: string, sha256Sri: string, bytes: number }}
 */
export function computeBufferDigests(buffer) {
  const buf = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer)
  const sha256Hex = crypto.createHash('sha256').update(buf).digest('hex')
  const sha256B64 = crypto.createHash('sha256').update(buf).digest('base64')
  const sha512Hash = crypto.createHash('sha512').update(buf)
  const sha512Hex = sha512Hash.copy().digest('hex')
  const sha512B64 = sha512Hash.digest('base64')
  return {
    sha256: `sha256:${sha256Hex}`,
    sha512: `sha512:${sha512Hex}`,
    sri: `sha512-${sha512B64}`,
    sha256Sri: `sha256-${sha256B64}`,
    bytes: buf.length,
  }
}

function timingSafeStringEqual(a, b) {
  const ba = Buffer.from(String(a), 'utf8')
  const bb = Buffer.from(String(b), 'utf8')
  if (ba.length !== bb.length) return false
  return crypto.timingSafeEqual(ba, bb)
}

/**
 * Verify an expected digest (sha256:..., sha512:..., sha256-..., or sha512-...)
 * against computed digests. Throws `E_DEP_BUILD_FAILED` on mismatch.
 */
export function verifyDigestMatches(expectedDigest, digests, label = 'artifact') {
  if (!expectedDigest) return true
  let actual = null
  if (expectedDigest.startsWith('sha256:')) actual = digests.sha256
  else if (expectedDigest.startsWith('sha512:')) actual = digests.sha512
  else if (expectedDigest.startsWith('sha512-')) actual = digests.sri
  else if (expectedDigest.startsWith('sha256-')) actual = digests.sha256Sri
  else {
    throw new PluginContractError('E_BAD_MANIFEST', `Unsupported digest algorithm for ${label}`, {
      path: '$.source_ref.digest',
    })
  }
  if (!timingSafeStringEqual(expectedDigest, actual)) {
    throw new PluginContractError(
      'E_DEP_BUILD_FAILED',
      `Digest mismatch for ${label}: expected ${expectedDigest}, got ${actual}`,
      { path: '$.source_ref.digest', details: { expected: expectedDigest, actual } },
    )
  }
  return true
}

/**
 * Validate a tar entry name BEFORE any prefix stripping.
 * Rejects NUL bytes, backslashes, Windows drive letters, absolute paths, and `..`.
 */
function validateRawArchivePath(rawName, fieldLabel = 'archive entry') {
  if (typeof rawName !== 'string' || rawName.length === 0) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Empty ${fieldLabel} path`)
  }
  if (rawName.includes('\x00')) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `NUL byte forbidden in ${fieldLabel} path`)
  }
  if (rawName.includes('\\')) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Backslash forbidden in ${fieldLabel} path: ${rawName}`)
  }
  if (WINDOWS_DRIVE_RE.test(rawName)) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Windows drive prefix forbidden in ${fieldLabel} path: ${rawName}`)
  }
  if (rawName.startsWith('/')) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Absolute path forbidden in ${fieldLabel}: ${rawName}`)
  }
  const segments = rawName.split('/')
  for (const seg of segments) {
    if (seg === '..') {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Path traversal '..' forbidden in ${fieldLabel}: ${rawName}`)
    }
  }
  // Remove leading './' segments and trailing '/'
  const cleaned = segments.filter((seg, idx) => seg !== '' && !(seg === '.' && idx >= 0))
  return cleaned.join('/')
}

/**
 * Ensure `candidatePath` stays strictly inside `rootDir` (including equal to `rootDir` only when allowed).
 */
function assertContainedInRoot(rootDir, candidatePath, label = 'path', { allowRoot = false } = {}) {
  const absRoot = path.resolve(rootDir)
  const absCand = path.resolve(candidatePath)
  const rel = path.relative(absRoot, absCand)
  if (rel === '' && !allowRoot) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `${label} resolves to staging root`)
  }
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `${label} escapes staging root`)
  }
  return absCand
}

function readTarString(buf, offset, length) {
  let end = offset
  const max = offset + length
  while (end < max && buf[end] !== 0) end += 1
  return buf.subarray(offset, end).toString('utf8')
}

function readTarOctal(buf, offset, length) {
  // Support GNU binary base-256 size encoding when high bit is set.
  if (length > 0 && (buf[offset] & 0x80) !== 0) {
    let val = 0
    for (let i = 1; i < length; i += 1) {
      val = val * 256 + buf[offset + i]
    }
    return val
  }
  const raw = readTarString(buf, offset, length).trim()
  if (raw === '') return 0
  if (!/^[0-7]+$/.test(raw)) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Invalid tar octal header field: ${raw}`)
  }
  return Number.parseInt(raw, 8)
}

function parsePaxRecords(buf) {
  const records = {}
  const text = buf.toString('utf8')
  let idx = 0
  while (idx < text.length) {
    const spaceIdx = text.indexOf(' ', idx)
    if (spaceIdx === -1) break
    const len = Number.parseInt(text.slice(idx, spaceIdx), 10)
    if (!Number.isSafeInteger(len) || len <= 0) break
    const recordEnd = idx + len
    const body = text.slice(spaceIdx + 1, recordEnd).replace(/\n$/, '')
    const eqIdx = body.indexOf('=')
    if (eqIdx !== -1) {
      const key = body.slice(0, eqIdx)
      const value = body.slice(eqIdx + 1)
      records[key] = value
    }
    idx = recordEnd
  }
  return records
}

function isZeroBlock(buf, offset) {
  for (let i = 0; i < 512; i += 1) {
    if (buf[offset + i] !== 0) return false
  }
  return true
}

function gunzipIfNeeded(rawBuffer, maxBytes) {
  const buf = Buffer.isBuffer(rawBuffer) ? rawBuffer : Buffer.from(rawBuffer)
  if (buf.length >= 2 && buf[0] === 0x1f && buf[1] === 0x8b) {
    try {
      return zlib.gunzipSync(buf, { maxOutputLength: maxBytes + 1024 * 1024 })
    } catch (error) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Failed to decompress gzip archive: ${error?.message ?? String(error)}`)
    }
  }
  return buf
}

/**
 * Parse a .tar / .tgz / .tar.gz buffer in memory with strict traversal, link,
 * and bomb checks.
 */
export function parseTarArchive(rawBuffer, options = {}) {
  const maxFiles = options.maxFiles ?? DEFAULT_MAX_FILES
  const maxTotalBytes = options.maxTotalBytes ?? DEFAULT_MAX_EXTRACTED_BYTES
  const maxEntryBytes = options.maxEntryBytes ?? DEFAULT_MAX_ENTRY_BYTES

  const tarBuf = gunzipIfNeeded(rawBuffer, maxTotalBytes)
  if (tarBuf.length === 0 || tarBuf.length % 512 !== 0) {
    // Allow trailing non-padded empty check only if >= 512
    if (tarBuf.length < 512) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', 'Truncated or invalid tar archive')
    }
  }

  const rawEntries = []
  let offset = 0
  let totalBytes = 0
  let nextPax = null
  let globalPax = {}
  let nextLongName = null
  let nextLongLink = null

  while (offset + 512 <= tarBuf.length) {
    if (isZeroBlock(tarBuf, offset)) {
      offset += 512
      continue
    }

    const nameField = readTarString(tarBuf, offset, 100)
    const mode = readTarOctal(tarBuf, offset + 100, 8)
    const size = readTarOctal(tarBuf, offset + 124, 12)
    const typeflagByte = tarBuf[offset + 156]
    const typeflag = typeflagByte === 0 ? '0' : String.fromCharCode(typeflagByte)
    const linkField = readTarString(tarBuf, offset + 157, 100)
    const prefixField = readTarString(tarBuf, offset + 345, 155)

    if (!Number.isSafeInteger(size) || size < 0 || size > maxEntryBytes) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Tar entry size out of bounds (${size})`)
    }
    const dataStart = offset + 512
    const dataEnd = dataStart + size
    if (dataEnd > tarBuf.length) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', 'Truncated tar entry payload')
    }
    const payload = tarBuf.subarray(dataStart, dataEnd)
    const paddedSize = Math.ceil(size / 512) * 512
    offset = dataStart + paddedSize

    if (typeflag === 'x') {
      nextPax = parsePaxRecords(payload)
      continue
    }
    if (typeflag === 'g') {
      globalPax = { ...globalPax, ...parsePaxRecords(payload) }
      continue
    }
    if (typeflag === 'L') {
      nextLongName = payload.toString('utf8').replace(/\x00+$/, '')
      continue
    }
    if (typeflag === 'K') {
      nextLongLink = payload.toString('utf8').replace(/\x00+$/, '')
      continue
    }

    const pax = { ...globalPax, ...(nextPax ?? {}) }
    const defaultName = prefixField ? `${prefixField}/${nameField}` : nameField
    const rawName = nextLongName ?? pax.path ?? defaultName
    const rawLink = nextLongLink ?? pax.linkpath ?? linkField
    nextPax = null
    nextLongName = null
    nextLongLink = null

    // Ignore PaxHeader metadata pseudo-files generated by git archive / bsdtar
    if (rawName === 'pax_global_header') continue

    // Ignore macOS bsdtar AppleDouble extended-attribute sidecar files (magic 0x00051607)
    const entryBase = rawName.split('/').pop() ?? ''
    if (
      typeflag === '0'
      && entryBase.startsWith('._')
      && payload.length >= 4
      && payload[0] === 0x00
      && payload[1] === 0x05
      && payload[2] === 0x16
      && payload[3] === 0x07
    ) {
      continue
    }

    // Strictly validate entry path BEFORE any stripping
    const normalizedName = validateRawArchivePath(rawName, 'archive entry')
    if (normalizedName === '') {
      // Root '.' directory entry
      if (typeflag === '5') continue
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Invalid root archive entry: ${rawName}`)
    }

    if (rawEntries.length + 1 > maxFiles) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Archive exceeds max file count (${maxFiles})`)
    }

    // Allowed types: '0' (file), '5' (dir), '2' (symlink - validated strictly), '1' (hardlink - validated strictly)
    if (!['0', '1', '2', '5'].includes(typeflag)) {
      throw new PluginContractError(
        'E_DEP_BUILD_FAILED',
        `Forbidden special file type (${JSON.stringify(typeflag)}) in archive entry: ${rawName}`,
      )
    }

    if (typeflag === '0') {
      totalBytes += size
      if (totalBytes > maxTotalBytes) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Archive exceeds max extracted size (${maxTotalBytes} bytes)`)
      }
    }

    rawEntries.push({
      rawName,
      name: normalizedName,
      typeflag,
      mode: mode & 0o777, // strip setuid, setgid, sticky
      size,
      linkname: rawLink,
      content: typeflag === '0' ? Buffer.from(payload) : null,
    })
  }

  // Decide whether to strip a single common top-level directory (e.g. `package/` in npm tarballs)
  const shouldStripTopDir = options.stripCommonPrefix !== false
    && rawEntries.length > 0
    && (() => {
      const roots = new Set(rawEntries.map((e) => e.name.split('/')[0]))
      if (roots.size !== 1) return false
      const [onlyRoot] = roots
      // Only strip if there is a nested entry inside that single top-level directory
      // (so a flat archive with a single file is not stripped to empty)
      return rawEntries.some((e) => e.name.startsWith(`${onlyRoot}/`))
    })()

  const entries = []
  const virtualRoot = '/v17p-stage-root'
  for (const entry of rawEntries) {
    let relPath = entry.name
    if (shouldStripTopDir) {
      const slash = relPath.indexOf('/')
      if (slash === -1) {
        // The single top-level dir entry itself
        if (entry.typeflag === '5') continue
        continue
      }
      relPath = relPath.slice(slash + 1)
      if (!relPath) continue
    }
    // Re-validate after stripping
    relPath = validateRawArchivePath(relPath, 'normalized archive entry')
    const virtualDest = assertContainedInRoot(virtualRoot, path.posix.join(virtualRoot, relPath), `entry ${relPath}`)

    if (entry.typeflag === '2') {
      // Symlink security validation
      const target = entry.linkname
      if (typeof target !== 'string' || target.length === 0 || target.includes('\x00') || target.includes('\\')) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Invalid symlink target in archive: ${relPath}`)
      }
      if (path.posix.isAbsolute(target) || WINDOWS_DRIVE_RE.test(target)) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Absolute symlink target forbidden in archive: ${relPath} -> ${target}`)
      }
      const resolvedLink = path.posix.resolve(path.posix.dirname(virtualDest), target)
      const relFromRoot = path.posix.relative(virtualRoot, resolvedLink)
      if (relFromRoot === '' || relFromRoot.startsWith('..') || path.posix.isAbsolute(relFromRoot)) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Escaping symlink forbidden in archive: ${relPath} -> ${target}`)
      }
    } else if (entry.typeflag === '1') {
      // Hardlink security validation
      const rawTarget = entry.linkname
      const normTarget = validateRawArchivePath(rawTarget, `hardlink target for ${relPath}`)
      let linkRel = normTarget
      if (shouldStripTopDir) {
        const slash = linkRel.indexOf('/')
        if (slash === -1) {
          throw new PluginContractError('E_DEP_BUILD_FAILED', `Escaping hardlink target forbidden in archive: ${relPath} -> ${rawTarget}`)
        }
        linkRel = linkRel.slice(slash + 1)
      }
      if (!linkRel) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Invalid hardlink target in archive: ${relPath}`)
      }
      assertContainedInRoot(virtualRoot, path.posix.join(virtualRoot, linkRel), `hardlink ${relPath}`)
      entry.resolvedHardlink = linkRel
    }

    entries.push({
      path: relPath,
      typeflag: entry.typeflag,
      mode: entry.mode,
      size: entry.size,
      linkname: entry.linkname,
      resolvedHardlink: entry.resolvedHardlink ?? null,
      content: entry.content,
    })
  }

  return { entries, totalBytes, strippedTopDir: shouldStripTopDir }
}

/**
 * Inspect a tarball buffer in memory (zero disk writes, zero code execution).
 */
export function inspectTarball(rawBuffer, options = {}) {
  const digests = computeBufferDigests(rawBuffer)
  const parsed = parseTarArchive(rawBuffer, options)
  let packageManifest = null
  let pluginDescriptorRaw = null
  let hasBindingGyp = false
  let cordisPatchTexts = []

  for (const entry of parsed.entries) {
    if (entry.typeflag !== '0' || !entry.content) continue
    if (entry.path === 'package.json') {
      try {
        packageManifest = normalizePackageManifest(JSON.parse(entry.content.toString('utf8')))
      } catch (error) {
        throw new PluginContractError('E_BAD_MANIFEST', `Invalid package.json in tarball: ${error?.message ?? String(error)}`)
      }
    } else if (entry.path === 'mimi-plugin.json' || entry.path === 'plugin.json') {
      try {
        pluginDescriptorRaw = JSON.parse(entry.content.toString('utf8'))
      } catch (error) {
        throw new PluginContractError('E_BAD_MANIFEST', `Invalid ${entry.path} in tarball: ${error?.message ?? String(error)}`)
      }
    } else if (entry.path === 'binding.gyp') {
      hasBindingGyp = true
    } else if (/cordis\.patch\.ya?ml$/i.test(entry.path)) {
      cordisPatchTexts.push({ path: entry.path, text: entry.content.toString('utf8') })
    }
  }

  for (const patch of cordisPatchTexts) {
    if (YAML_JS_TAG_RE.test(patch.text)) {
      throw new PluginContractError(
        'E_BAD_MANIFEST',
        `Forbidden !!js YAML tag detected in ${patch.path}`,
        { path: patch.path },
      )
    }
  }

  return {
    digests,
    entries: parsed.entries,
    totalBytes: parsed.totalBytes,
    packageManifest,
    pluginDescriptorRaw,
    hasBindingGyp,
  }
}

/**
 * Safely extract a verified tarball buffer into `destDir`.
 */
export async function extractTarballSafely(rawBuffer, destDir, options = {}) {
  const inspected = inspectTarball(rawBuffer, options)
  const absDest = path.resolve(destDir)
  await fsp.mkdir(absDest, { recursive: true, mode: 0o700 })

  // 1. Create directories and regular files first
  for (const entry of inspected.entries) {
    const targetPath = assertContainedInRoot(absDest, path.join(absDest, entry.path), `entry ${entry.path}`)
    if (entry.typeflag === '5') {
      await fsp.mkdir(targetPath, { recursive: true, mode: 0o755 })
    } else if (entry.typeflag === '0') {
      await fsp.mkdir(path.dirname(targetPath), { recursive: true, mode: 0o755 })
      const safeMode = (entry.mode & 0o111) ? 0o755 : 0o644
      await fsp.writeFile(targetPath, entry.content, { mode: safeMode, flag: 'wx' })
    }
  }

  // 2. Create validated symlinks and hardlinks after files exist, re-checking realpath containment
  const realDest = await fsp.realpath(absDest)
  for (const entry of inspected.entries) {
    const targetPath = assertContainedInRoot(absDest, path.join(absDest, entry.path), `link ${entry.path}`)
    if (entry.typeflag === '2') {
      await fsp.mkdir(path.dirname(targetPath), { recursive: true, mode: 0o755 })
      const resolvedLink = assertContainedInRoot(
        absDest,
        path.resolve(path.dirname(targetPath), entry.linkname),
        `symlink ${entry.path}`,
      )
      // Verify symlink target does not escape realDest via intermediate symlinks
      if (fs.existsSync(resolvedLink)) {
        const realTarget = await fsp.realpath(resolvedLink)
        assertContainedInRoot(realDest, realTarget, `symlink realpath ${entry.path}`)
      }
      await fsp.symlink(entry.linkname, targetPath)
    } else if (entry.typeflag === '1') {
      const linkSource = assertContainedInRoot(absDest, path.join(absDest, entry.resolvedHardlink), `hardlink ${entry.path}`)
      await fsp.mkdir(path.dirname(targetPath), { recursive: true, mode: 0o755 })
      await fsp.link(linkSource, targetPath)
    }
  }

  return inspected
}

/**
 * Walk a local directory deterministically (without following symlinks outside root)
 * and compute a stable SHA-256 content tree digest + SHA-512 SRI.
 */
export async function computeDirectoryDigest(rootDir, options = {}) {
  const maxFiles = options.maxFiles ?? DEFAULT_MAX_FILES
  const maxTotalBytes = options.maxTotalBytes ?? DEFAULT_MAX_EXTRACTED_BYTES
  const absRoot = path.resolve(rootDir)
  let rootStat
  try {
    rootStat = await fsp.lstat(absRoot)
  } catch (error) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Local package directory not found: ${absRoot}`, {
      details: { code: error?.code ?? 'ENOENT' },
    })
  }
  if (!rootStat.isDirectory()) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Local package path is not a directory: ${absRoot}`)
  }
  const realRoot = await fsp.realpath(absRoot)

  const collected = []
  let totalBytes = 0
  let hasBindingGyp = false

  async function walk(relDir) {
    const absDir = relDir ? path.join(absRoot, relDir) : absRoot
    const dirents = await fsp.readdir(absDir, { withFileTypes: true })
    dirents.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
    for (const d of dirents) {
      if (d.name === '.git' || d.name === '.DS_Store') continue
      const relPosix = relDir ? `${relDir}/${d.name}` : d.name
      const absEntry = path.join(absDir, d.name)
      const st = await fsp.lstat(absEntry)
      if (collected.length + 1 > maxFiles) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Local directory exceeds max file count (${maxFiles})`)
      }
      if (st.isSymbolicLink()) {
        const linkTarget = await fsp.readlink(absEntry)
        if (path.isAbsolute(linkTarget) || WINDOWS_DRIVE_RE.test(linkTarget)) {
          throw new PluginContractError('E_DEP_BUILD_FAILED', `Absolute symlink forbidden in local package: ${relPosix}`)
        }
        const resolved = assertContainedInRoot(absRoot, path.resolve(path.dirname(absEntry), linkTarget), `symlink ${relPosix}`)
        if (fs.existsSync(resolved)) {
          const realTarget = await fsp.realpath(resolved)
          assertContainedInRoot(realRoot, realTarget, `symlink realpath ${relPosix}`)
        }
        collected.push({ relPosix, kind: 'symlink', linkTarget })
      } else if (st.isDirectory()) {
        collected.push({ relPosix, kind: 'dir' })
        await walk(relPosix)
      } else if (st.isFile()) {
        totalBytes += st.size
        if (totalBytes > maxTotalBytes) {
          throw new PluginContractError('E_DEP_BUILD_FAILED', `Local directory exceeds max size (${maxTotalBytes} bytes)`)
        }
        if (relPosix === 'binding.gyp') hasBindingGyp = true
        collected.push({ relPosix, kind: 'file', absEntry, mode: st.mode & 0o777, size: st.size })
      } else {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Forbidden special file in local package: ${relPosix}`)
      }
    }
  }

  await walk('')
  collected.sort((a, b) => (a.relPosix < b.relPosix ? -1 : a.relPosix > b.relPosix ? 1 : 0))

  const sha256 = crypto.createHash('sha256')
  const sha512 = crypto.createHash('sha512')
  for (const item of collected) {
    if (item.kind === 'dir') {
      const header = `D:${item.relPosix}\n`
      sha256.update(header)
      sha512.update(header)
    } else if (item.kind === 'symlink') {
      const header = `L:${item.relPosix}->${item.linkTarget}\n`
      sha256.update(header)
      sha512.update(header)
    } else {
      const content = await fsp.readFile(item.absEntry)
      const fileHash = crypto.createHash('sha256').update(content).digest('hex')
      const header = `F:${item.relPosix}:${content.length}:${fileHash}\n`
      sha256.update(header)
      sha512.update(header)
    }
  }

  const sha256Hex = sha256.copy().digest('hex')
  const sha256B64 = sha256.digest('base64')
  const sha512Hex = sha512.copy().digest('hex')
  const sha512B64 = sha512.digest('base64')

  return {
    digests: {
      sha256: `sha256:${sha256Hex}`,
      sha512: `sha512:${sha512Hex}`,
      sri: `sha512-${sha512B64}`,
      sha256Sri: `sha256-${sha256B64}`,
      bytes: totalBytes,
    },
    entries: collected,
    fileCount: collected.length,
    totalBytes,
    hasBindingGyp,
  }
}

/**
 * Safely copy a validated local directory into `destDir`.
 */
export async function copyLocalDirectorySafely(srcDir, destDir, options = {}) {
  const walked = await computeDirectoryDigest(srcDir, options)
  const absDest = path.resolve(destDir)
  await fsp.mkdir(absDest, { recursive: true, mode: 0o700 })

  for (const item of walked.entries) {
    const targetPath = assertContainedInRoot(absDest, path.join(absDest, item.relPosix), `local entry ${item.relPosix}`)
    if (item.kind === 'dir') {
      await fsp.mkdir(targetPath, { recursive: true, mode: 0o755 })
    } else if (item.kind === 'file') {
      await fsp.mkdir(path.dirname(targetPath), { recursive: true, mode: 0o755 })
      const data = await fsp.readFile(item.absEntry)
      const safeMode = (item.mode & 0o111) ? 0o755 : 0o644
      await fsp.writeFile(targetPath, data, { mode: safeMode, flag: 'wx' })
    }
  }
  for (const item of walked.entries) {
    if (item.kind !== 'symlink') continue
    const targetPath = assertContainedInRoot(absDest, path.join(absDest, item.relPosix), `local symlink ${item.relPosix}`)
    await fsp.mkdir(path.dirname(targetPath), { recursive: true, mode: 0o755 })
    await fsp.symlink(item.linkTarget, targetPath)
  }
  return walked
}

/**
 * Run a subprocess without a shell, with stdin ignored, scrubbed env, timeout, and AbortSignal.
 */
export function runExecFileIsolated(command, args, options = {}) {
  const timeoutMs = options.timeoutMs ?? DEFAULT_COMMAND_TIMEOUT_MS
  const signal = options.signal
  if (signal?.aborted) {
    return Promise.reject(new PluginContractError('E_CANCELLED', 'Operation cancelled before subprocess launch'))
  }
  return new Promise((resolveFn, rejectFn) => {
    const child = execFile(command, args, {
      cwd: options.cwd,
      env: options.env,
      shell: false,
      encoding: options.encoding ?? 'utf8',
      maxBuffer: options.maxBuffer ?? DEFAULT_MAX_ARCHIVE_BYTES,
      timeout: timeoutMs,
      killSignal: 'SIGKILL',
    }, (error, stdout, stderr) => {
      if (signal) signal.removeEventListener('abort', onAbort)
      if (error) {
        if (signal?.aborted) {
          rejectFn(new PluginContractError('E_CANCELLED', `Subprocess ${path.basename(command)} cancelled`))
          return
        }
        if (error.killed && error.signal === 'SIGKILL' && !signal?.aborted) {
          rejectFn(new PluginContractError('E_DEADLINE', `Subprocess ${path.basename(command)} timed out after ${timeoutMs}ms`))
          return
        }
        const detail = typeof stderr === 'string' && stderr.trim() ? stderr.trim().slice(0, 240) : error.message
        rejectFn(new PluginContractError('E_DEP_BUILD_FAILED', `${path.basename(command)} failed: ${detail}`, {
          details: { exit_code: error.code ?? 1 },
        }))
        return
      }
      resolveFn({ stdout, stderr, exitCode: 0, pid: child.pid })
    })

    if (child.stdin) child.stdin.end()

    const onAbort = () => {
      try { child.kill('SIGKILL') } catch {}
    }
    if (signal) signal.addEventListener('abort', onAbort, { once: true })

    if (typeof options.onSpawn === 'function' && child.pid) {
      options.onSpawn(child.pid)
    }
  })
}

/**
 * Fetch a remote tarball with bounded size, redirect refusal, and timeout.
 */
export async function fetchTarballBounded(url, options = {}) {
  const maxBytes = options.maxBytes ?? DEFAULT_MAX_ARCHIVE_BYTES
  const timeoutMs = options.timeoutMs ?? 20_000
  if (containsShellInterpolation(url)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Tarball URL contains forbidden shell metacharacters')
  }
  const parsed = new URL(url)
  if (parsed.username || parsed.password) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Tarball URL must not contain embedded credentials')
  }

  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(new Error('timeout')), timeoutMs)
  const combinedSignal = options.signal
    ? AbortSignal.any([controller.signal, options.signal])
    : controller.signal

  try {
    const fetchFn = options.fetchImpl ?? globalThis.fetch
    const resp = await fetchFn(url, {
      method: 'GET',
      redirect: 'error',
      signal: combinedSignal,
    })
    if (!resp.ok) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Tarball fetch returned HTTP ${resp.status}`)
    }
    const contentLength = Number(resp.headers?.get?.('content-length') ?? 0)
    if (Number.isFinite(contentLength) && contentLength > maxBytes) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Tarball exceeds maximum allowed size (${maxBytes} bytes)`)
    }
    if (resp.body && typeof resp.body.getReader === 'function') {
      const reader = resp.body.getReader()
      const chunks = []
      let total = 0
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        const chunk = Buffer.from(value)
        total += chunk.length
        if (total > maxBytes) {
          await reader.cancel().catch(() => {})
          throw new PluginContractError('E_DEP_BUILD_FAILED', `Tarball stream exceeded maximum allowed size (${maxBytes} bytes)`)
        }
        chunks.push(chunk)
      }
      return Buffer.concat(chunks)
    }
    const arr = await resp.arrayBuffer()
    if (arr.byteLength > maxBytes) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Tarball exceeds maximum allowed size (${maxBytes} bytes)`)
    }
    return Buffer.from(arr)
  } catch (error) {
    if (error instanceof PluginContractError) throw error
    if (options.signal?.aborted) {
      throw new PluginContractError('E_CANCELLED', 'Tarball download cancelled')
    }
    if (controller.signal.aborted) {
      throw new PluginContractError('E_DEADLINE', `Tarball download timed out after ${timeoutMs}ms`)
    }
    throw new PluginContractError('E_DEP_BUILD_FAILED', `Tarball download failed: ${error?.message ?? String(error)}`)
  } finally {
    clearTimeout(timer)
  }
}

/**
 * Fetch an exact pinned 40-hex git commit into a tar buffer via `git archive`
 * without executing hooks or smudge filters.
 */
export async function archivePinnedGitCommit({
  url,
  commit,
  subPath = null,
  scratchDir,
  gitRemoteOverride = null,
  signal = undefined,
  timeoutMs = DEFAULT_COMMAND_TIMEOUT_MS,
}) {
  if (typeof commit !== 'string' || !COMMIT_SHA_RE.test(commit)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Git source requires an immutable lowercase 40-hex commit SHA', {
      path: '$.source_ref.commit',
    })
  }
  if (subPath !== null && (hasPathTraversal(subPath) || path.isAbsolute(subPath))) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Git source subpath must be a safe relative POSIX path', {
      path: '$.source_ref.path',
    })
  }

  const effectiveRemote = gitRemoteOverride ?? url
  if (containsShellInterpolation(effectiveRemote)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Git remote contains forbidden shell metacharacters')
  }
  if (effectiveRemote.startsWith('-')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Git remote must not start with "-"')
  }

  const isoHome = path.join(scratchDir, 'git-home')
  const isoTmp = path.join(scratchDir, 'git-tmp')
  const repoDir = path.join(scratchDir, 'git-repo')
  await fsp.mkdir(isoHome, { recursive: true, mode: 0o700 })
  await fsp.mkdir(isoTmp, { recursive: true, mode: 0o700 })
  await fsp.mkdir(repoDir, { recursive: true, mode: 0o700 })

  const env = scrubbedInstallEnv(process.env, { isolatedHome: isoHome, tmpDir: isoTmp })
  const baseGitFlags = [
    '-c', 'core.hooksPath=/dev/null',
    '-c', 'core.symlinks=false',
    '-c', 'filter.lfs.smudge=',
    '-c', 'filter.lfs.clean=',
    '-c', 'submodule.recurse=false',
  ]
  if (gitRemoteOverride) {
    baseGitFlags.push('-c', 'protocol.file.allow=user')
  }

  await runExecFileIsolated('git', [...baseGitFlags, 'init', '--bare', '--quiet', repoDir], {
    cwd: scratchDir,
    env,
    signal,
    timeoutMs,
  })

  await runExecFileIsolated('git', [
    ...baseGitFlags,
    '--git-dir', repoDir,
    'fetch', '--no-tags', '--depth=1', '--quiet',
    '--', effectiveRemote, commit,
  ], {
    cwd: scratchDir,
    env,
    signal,
    timeoutMs,
  })

  const rev = await runExecFileIsolated('git', [
    ...baseGitFlags,
    '--git-dir', repoDir,
    'rev-parse', '--verify', 'FETCH_HEAD',
  ], {
    cwd: scratchDir,
    env,
    signal,
    timeoutMs,
  })

  const fetchedSha = rev.stdout.trim()
  if (fetchedSha !== commit) {
    throw new PluginContractError(
      'E_DEP_BUILD_FAILED',
      `Fetched git commit ${fetchedSha} does not match pinned commit ${commit}`,
      { path: '$.source_ref.commit' },
    )
  }

  const treeish = subPath ? `${commit}:${subPath}` : commit
  const archiveArgs = [
    ...baseGitFlags,
    '--git-dir', repoDir,
    'archive', '--format=tar', treeish,
  ]

  const archive = await runExecFileIsolated('git', archiveArgs, {
    cwd: scratchDir,
    env,
    encoding: 'buffer',
    signal,
    timeoutMs,
  })

  const tarBuffer = Buffer.isBuffer(archive.stdout) ? archive.stdout : Buffer.from(archive.stdout)
  return {
    tarBuffer,
    digests: computeBufferDigests(tarBuffer),
    commit: fetchedSha,
  }
}

/**
 * Verify staged package `cordis.patch.yml` files (if declared) stay contained
 * within `payloadDir` and contain no `!!js` YAML tags.
 */
async function verifyCordisPatchFiles(payloadDir, manifestInfo) {
  const realRoot = await fsp.realpath(payloadDir)
  for (const patchRel of manifestInfo.bundlePatches) {
    if (typeof patchRel !== 'string' || hasPathTraversal(patchRel) || path.isAbsolute(patchRel)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Invalid dsh.bundle.patch path: ${String(patchRel)}`)
    }
    const candidate = assertContainedInRoot(payloadDir, path.resolve(payloadDir, patchRel), `bundle patch ${patchRel}`)
    if (!fs.existsSync(candidate)) {
      throw new PluginContractError('E_DEP_BUILD_FAILED', `Declared dsh.bundle.patch missing: ${patchRel}`)
    }
    const realPatch = await fsp.realpath(candidate)
    assertContainedInRoot(realRoot, realPatch, `bundle patch realpath ${patchRel}`)
    const text = await fsp.readFile(realPatch, 'utf8')
    if (YAML_JS_TAG_RE.test(text)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Forbidden !!js YAML tag in bundle patch: ${patchRel}`)
    }
  }
}

/**
 * Verify staged package host compatibility (engines.dsh, engines.node, platforms, cpu).
 */
export function verifyStagedHostCompatibility(packageManifest, descriptor, host) {
  const dshVersion = host?.dsh ?? '0.2.3-alpha.2'
  const nodeVersion = host?.node ?? process.versions.node
  const platform = host?.platform ?? process.platform
  const arch = host?.arch ?? process.arch
  const platformArch = host?.platformArch ?? `${platform}-${arch}`

  if (packageManifest?.engines?.dsh && String(packageManifest.engines.dsh).trim().startsWith('workspace:')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'workspace: range is forbidden in engines.dsh', {
      path: '$.engines.dsh',
    })
  }

  let dshIssue
  try {
    dshIssue = evaluatePluginCompatibility(packageManifest, dshVersion)
  } catch (error) {
    throw new PluginContractError('E_BAD_MANIFEST', error?.message ?? 'Invalid engines.dsh declaration')
  }
  if (dshIssue !== undefined && !dshIssue.exempted) {
    throw new PluginContractError(
      'E_UNSUPPORTED',
      `Plugin ${dshIssue.name}@${dshIssue.version} incompatible with dsh ${dshVersion}: ${JSON.stringify(dshIssue.requirements)}`,
      { path: '$.engines_dsh', details: { requirements: dshIssue.requirements, host_dsh: dshVersion } },
    )
  }

  if (typeof packageManifest?.engines?.node === 'string' && packageManifest.engines.node.trim() !== '') {
    const nodeRange = packageManifest.engines.node.trim()
    if (!semver.satisfies(nodeVersion, nodeRange, { includePrerelease: true })) {
      throw new PluginContractError(
        'E_UNSUPPORTED',
        `Plugin requires Node ${nodeRange}, host is running ${nodeVersion}`,
        { path: '$.engines.node' },
      )
    }
  }

  const info = extractDshManifestInfo(packageManifest)
  const declaredPlatforms = descriptor?.platforms ?? info.bundlePlatforms ?? info.os
  if (Array.isArray(declaredPlatforms) && declaredPlatforms.length > 0) {
    const matched = declaredPlatforms.some((p) => p === platform || p === platformArch)
    if (!matched) {
      throw new PluginContractError(
        'E_UNSUPPORTED',
        `Plugin platforms [${declaredPlatforms.join(', ')}] do not support host ${platformArch}`,
        { path: '$.platforms' },
      )
    }
  }

  if (Array.isArray(info.cpu) && info.cpu.length > 0) {
    const blocked = info.cpu.includes(`!${arch}`)
    const positives = info.cpu.filter((c) => !c.startsWith('!'))
    if (blocked || (positives.length > 0 && !positives.includes(arch))) {
      throw new PluginContractError(
        'E_UNSUPPORTED',
        `Plugin cpu [${info.cpu.join(', ')}] does not support host arch ${arch}`,
        { path: '$.cpu' },
      )
    }
  }

  return { compatible: true, host: { dsh: dshVersion, node: nodeVersion, platform, arch, platformArch } }
}

/**
 * Execute approved lifecycle build scripts ONLY through an isolated environment
 * (and OS sandbox wrapper when configured/required).
 */
async function executeIsolatedBuildScripts({
  payloadDir,
  stageDir,
  lifecycleInfo,
  options,
  signal,
}) {
  const { detectedScripts, scripts } = lifecycleInfo
  if (detectedScripts.length === 0) return []

  if (options.requireSandboxForBuildScripts && !options.sandboxWrapper) {
    throw new PluginContractError(
      'E_OS_ISOLATION_UNAVAILABLE',
      'OS sandbox wrapper is required to execute approved plugin lifecycle build scripts',
    )
  }

  const buildHome = path.join(stageDir, 'isolated-home')
  const buildTmp = path.join(stageDir, 'isolated-tmp')
  await fsp.mkdir(buildHome, { recursive: true, mode: 0o700 })
  await fsp.mkdir(buildTmp, { recursive: true, mode: 0o700 })

  const isolatedEnv = scrubbedInstallEnv(process.env, {
    isolatedHome: buildHome,
    tmpDir: buildTmp,
    extraEnv: {
      npm_lifecycle_event: '',
      V17P_ISOLATED_BUILD: '1',
    },
  })

  const runRecordFile = path.join(stageDir, 'build-run.json')
  const priorActive = await activeRecordedRun(runRecordFile)
  if (priorActive) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', priorActive)
  }

  const orderedHooks = ['preinstall', 'install', 'postinstall', 'prepare'].filter((h) => detectedScripts.includes(h))
  const executed = []

  try {
    for (const hook of orderedHooks) {
      const scriptBody = scripts[hook]
      const hookEnv = { ...isolatedEnv, npm_lifecycle_event: hook }
      const shellCmd = process.platform === 'win32' ? 'cmd.exe' : '/bin/sh'
      const shellArgs = process.platform === 'win32' ? ['/c', scriptBody] : ['-c', scriptBody]

      let command = shellCmd
      let args = shellArgs

      if (typeof options.sandboxWrapper === 'function') {
        const wrapped = options.sandboxWrapper(command, args, {
          cwd: payloadDir,
          stageDir,
          env: hookEnv,
          hook,
        })
        command = wrapped.command
        args = wrapped.args
      } else if (options.sandboxWrapper && typeof options.sandboxWrapper === 'object') {
        command = options.sandboxWrapper.command
        args = [...(options.sandboxWrapper.args ?? []), shellCmd, ...shellArgs]
      }

      const res = await runExecFileIsolated(command, args, {
        cwd: payloadDir,
        env: hookEnv,
        signal,
        timeoutMs: options.buildTimeoutMs ?? DEFAULT_COMMAND_TIMEOUT_MS,
        onSpawn: (pid) => {
          void recordRun(runRecordFile, { pid, grouped: leadsOwnGroup('service') })
        },
      })
      executed.push({
        hook,
        exit_code: res.exitCode,
        sandboxed: Boolean(options.sandboxWrapper),
      })
    }
  } finally {
    await clearRunRecord(runRecordFile)
  }
  return executed
}

/**
 * Resolve & materialize an approved InstallPlan into `<stageDir>/payload`,
 * verify manifest/digest/compatibility/build-script policy, write lockfile,
 * and run optional post-stage healthProbe.
 */
export async function materializeAndVerifyStage({
  plan,
  descriptor = null,
  stageDir,
  host = null,
  options = {},
  signal = undefined,
}) {
  if (signal?.aborted) {
    throw new PluginContractError('E_CANCELLED', 'Staging cancelled before materialization')
  }

  const payloadDir = path.join(stageDir, 'payload')
  const scratchDir = path.join(stageDir, 'scratch')
  await fsp.mkdir(payloadDir, { recursive: true, mode: 0o700 })
  await fsp.mkdir(scratchDir, { recursive: true, mode: 0o700 })

  const sourceKind = plan.source_kind
  const sourceRef = plan.source_ref
  let artifactDigests = null
  let hasBindingGyp = false

  if (sourceKind === 'remote_mcp') {
    // Declarative remote MCP server: write minimal validated manifest only
    const manifestObj = {
      name: plan.plugin_id,
      version: plan.target_version,
      mimi_remote_mcp: { url: sourceRef.url },
    }
    const raw = `${JSON.stringify(manifestObj, null, 2)}\n`
    await fsp.writeFile(path.join(payloadDir, 'package.json'), raw, { mode: 0o644, flag: 'wx' })
    artifactDigests = computeBufferDigests(Buffer.from(raw, 'utf8'))
  } else if (sourceKind === 'local' || sourceKind === 'first_party') {
    const localPath = sourceRef.path
    if (!localPath && sourceKind === 'first_party') {
      const manifestObj = { name: plan.plugin_id, version: plan.target_version }
      const raw = `${JSON.stringify(manifestObj, null, 2)}\n`
      await fsp.writeFile(path.join(payloadDir, 'package.json'), raw, { mode: 0o644, flag: 'wx' })
      artifactDigests = computeBufferDigests(Buffer.from(raw, 'utf8'))
    } else {
      const resolvedLocal = path.isAbsolute(localPath)
        ? localPath
        : path.resolve(options.firstPartyRoot ?? process.cwd(), localPath)
      const st = await fsp.lstat(resolvedLocal).catch(() => null)
      if (!st) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Local source path does not exist: ${resolvedLocal}`)
      }
      if (st.isFile() && /\.(?:tgz|tar\.gz|tar)$/i.test(resolvedLocal)) {
        const tarBuf = await fsp.readFile(resolvedLocal)
        artifactDigests = computeBufferDigests(tarBuf)
        verifyDigestMatches(sourceRef.digest, artifactDigests, `local tarball ${path.basename(resolvedLocal)}`)
        const extracted = await extractTarballSafely(tarBuf, payloadDir, options)
        hasBindingGyp = extracted.hasBindingGyp
      } else if (st.isDirectory()) {
        const copied = await copyLocalDirectorySafely(resolvedLocal, payloadDir, options)
        artifactDigests = copied.digests
        verifyDigestMatches(sourceRef.digest, artifactDigests, `local directory ${path.basename(resolvedLocal)}`)
        hasBindingGyp = copied.hasBindingGyp
      } else {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Unsupported local source type: ${resolvedLocal}`)
      }
    }
  } else if (sourceKind === 'tarball') {
    const overridePath = options.tarballOverrides?.[sourceRef.url] ?? options.localTarballPath ?? null
    const tarBuf = overridePath
      ? await fsp.readFile(overridePath)
      : await fetchTarballBounded(sourceRef.url, { ...options, signal })
    artifactDigests = computeBufferDigests(tarBuf)
    verifyDigestMatches(sourceRef.digest, artifactDigests, `tarball ${sourceRef.url}`)
    const extracted = await extractTarballSafely(tarBuf, payloadDir, options)
    hasBindingGyp = extracted.hasBindingGyp
  } else if (sourceKind === 'git') {
    const gitRemoteOverride = options.gitRepoOverrides?.[sourceRef.url] ?? options.localGitRepo ?? null
    const archived = await archivePinnedGitCommit({
      url: sourceRef.url,
      commit: sourceRef.commit,
      subPath: sourceRef.path ?? null,
      scratchDir,
      gitRemoteOverride,
      signal,
      timeoutMs: options.commandTimeoutMs ?? DEFAULT_COMMAND_TIMEOUT_MS,
    })
    artifactDigests = archived.digests
    if (sourceRef.digest) {
      verifyDigestMatches(sourceRef.digest, artifactDigests, `git archive ${sourceRef.commit}`)
    }
    const extracted = await extractTarballSafely(archived.tarBuffer, payloadDir, options)
    hasBindingGyp = extracted.hasBindingGyp
  } else if (sourceKind === 'npm') {
    const tarballUrl = options.resolvedTarballUrl
      ?? options.npmTarballMap?.[`${sourceRef.package_name}@${plan.target_version}`]
      ?? null
    const overridePath = (tarballUrl && options.tarballOverrides?.[tarballUrl])
      ?? options.npmTarballPathMap?.[`${sourceRef.package_name}@${plan.target_version}`]
      ?? options.localTarballPath
      ?? null

    let tarBuf
    if (overridePath) {
      tarBuf = await fsp.readFile(overridePath)
    } else if (tarballUrl) {
      tarBuf = await fetchTarballBounded(tarballUrl, { ...options, signal })
    } else if (typeof options.registryFetcher === 'function') {
      const fetched = await options.registryFetcher({
        packageName: sourceRef.package_name,
        version: plan.target_version,
        registry: sourceRef.registry ?? 'https://registry.npmjs.org',
        signal,
      })
      if (fetched?.tarballBuffer) {
        tarBuf = Buffer.isBuffer(fetched.tarballBuffer) ? fetched.tarballBuffer : Buffer.from(fetched.tarballBuffer)
      } else if (fetched?.tarballUrl) {
        tarBuf = await fetchTarballBounded(fetched.tarballUrl, { ...options, signal })
      } else {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Registry fetcher returned no tarball for ${sourceRef.package_name}@${plan.target_version}`)
      }
    } else {
      const reg = (sourceRef.registry ?? 'https://registry.npmjs.org').replace(/\/+$/, '')
      const pkgBase = sourceRef.package_name.includes('/')
        ? sourceRef.package_name.split('/')[1]
        : sourceRef.package_name
      const derivedUrl = `${reg}/${sourceRef.package_name}/-/${pkgBase}-${plan.target_version}.tgz`
      tarBuf = await fetchTarballBounded(derivedUrl, { ...options, signal })
    }
    artifactDigests = computeBufferDigests(tarBuf)
    verifyDigestMatches(sourceRef.digest, artifactDigests, `npm package ${sourceRef.package_name}@${plan.target_version}`)
    const extracted = await extractTarballSafely(tarBuf, payloadDir, options)
    hasBindingGyp = extracted.hasBindingGyp
  } else {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(sourceKind)}`)
  }

  if (typeof options.onStagePhase === 'function') {
    await options.onStagePhase('staged', { plan, stageDir, payloadDir })
  }
  if (signal?.aborted) {
    throw new PluginContractError('E_CANCELLED', 'Staging cancelled after extraction')
  }

  // Post-stage manifest & identity verification (no code execution)
  const pkgJsonPath = path.join(payloadDir, 'package.json')
  if (!fs.existsSync(pkgJsonPath)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Staged package is missing package.json')
  }
  let packageManifest
  try {
    packageManifest = normalizePackageManifest(JSON.parse(await fsp.readFile(pkgJsonPath, 'utf8')))
  } catch (error) {
    throw new PluginContractError('E_BAD_MANIFEST', `Malformed staged package.json: ${error?.message ?? String(error)}`)
  }

  // Verify expected package name (when npm) and exact version match
  const expectedCheck = verifyExpectedPackage(packageManifest, {
    ...(sourceRef.package_name ? { name: sourceRef.package_name } : {}),
    version: plan.target_version,
  })
  if (!expectedCheck.ok) {
    throw new PluginContractError('E_DEP_BUILD_FAILED', expectedCheck.reason, {
      details: { unmet: expectedCheck.unmet },
    })
  }

  // Verify bundled descriptor file if present
  for (const descName of ['mimi-plugin.json', 'plugin.json']) {
    const descPath = path.join(payloadDir, descName)
    if (fs.existsSync(descPath)) {
      let rawDesc
      try {
        rawDesc = JSON.parse(await fsp.readFile(descPath, 'utf8'))
      } catch (error) {
        throw new PluginContractError('E_BAD_MANIFEST', `Malformed ${descName}: ${error?.message ?? String(error)}`)
      }
      const validDesc = validatePluginDescriptor(rawDesc)
      if (validDesc.plugin_id !== plan.plugin_id || validDesc.version !== plan.target_version) {
        throw new PluginContractError(
          'E_DEP_BUILD_FAILED',
          `Staged ${descName} identity (${validDesc.plugin_id}@${validDesc.version}) does not match plan (${plan.plugin_id}@${plan.target_version})`,
        )
      }
    }
  }

  // Verify host compatibility & cordis.patch.yml static safety
  const compat = verifyStagedHostCompatibility(packageManifest, descriptor, host)
  const manifestInfo = extractDshManifestInfo(packageManifest)
  await verifyCordisPatchFiles(payloadDir, manifestInfo)

  // Verify declared dependencies do not contain forbidden workspace: ranges or unresolvable markers
  if (packageManifest.dependencies && typeof packageManifest.dependencies === 'object') {
    for (const [depName, depRange] of Object.entries(packageManifest.dependencies)) {
      if (typeof depRange !== 'string' || depRange.trim() === '' || depRange.trim().startsWith('workspace:')) {
        throw new PluginContractError(
          'E_DEP_BUILD_FAILED',
          `Invalid or forbidden dependency specification: ${depName}@${String(depRange)}`,
          { details: { dependency: depName } },
        )
      }
      if (typeof options.dependencyResolver === 'function') {
        const depRes = await options.dependencyResolver({ depName, depRange, payloadDir, signal })
        if (depRes === false || depRes?.ok === false) {
          throw new PluginContractError(
            'E_DEP_BUILD_FAILED',
            depRes?.reason ?? `Dependency resolution failed for ${depName}@${depRange}`,
            { details: { dependency: depName } },
          )
        }
      }
    }
  }

  // Lifecycle build script policy enforcement (ignoreScripts: true by default!)
  const lifecycleInfo = detectLifecycleScripts(packageManifest, { hasBindingGyp })
  let executedScripts = []
  if (lifecycleInfo.hasBuildScripts) {
    if (!plan.build_script_approved) {
      throw new PluginContractError(
        'E_DEP_BUILD_FAILED',
        `Package declares lifecycle build scripts [${lifecycleInfo.detectedScripts.join(', ')}] but build_script_approved is false`,
        { details: { detected_scripts: [...lifecycleInfo.detectedScripts] } },
      )
    }
    if (options.ignoreScripts !== true) {
      executedScripts = await executeIsolatedBuildScripts({
        payloadDir,
        stageDir,
        lifecycleInfo,
        options,
        signal,
      })
    }
  }

  if (typeof options.onStagePhase === 'function') {
    await options.onStagePhase('verified', { plan, stageDir, payloadDir, packageManifest })
  }
  if (signal?.aborted) {
    throw new PluginContractError('E_CANCELLED', 'Staging cancelled after verification')
  }

  // Compute final staged tree digest and write lockfile inside payloadDir
  const treeInfo = await computeDirectoryDigest(payloadDir, options)
  const lockDocument = {
    schema_version: 'v17p-install-lock/1',
    plugin_id: plan.plugin_id,
    version: plan.target_version,
    package_name: packageManifest.name,
    plan_id: plan.plan_id,
    plan_digest: plan.plan_digest,
    source_kind: sourceKind,
    source_ref: sourceRef,
    artifact_digest: artifactDigests.sha256,
    artifact_sri: artifactDigests.sri,
    tree_digest: treeInfo.digests.sha256,
    tree_sri: treeInfo.digests.sri,
    ignore_scripts_default: true,
    build_script_approved: plan.build_script_approved,
    detected_lifecycle_scripts: [...lifecycleInfo.detectedScripts],
    executed_scripts: executedScripts,
    staged_at: new Date().toISOString(),
  }
  await writeFileAtomic(
    path.join(payloadDir, 'install-lock.json'),
    `${JSON.stringify(lockDocument, null, 2)}\n`,
    { mode: 0o644 },
  )

  // Post-stage health probe callback (if supplied)
  if (typeof options.healthProbe === 'function') {
    let probeOutcome
    try {
      probeOutcome = await options.healthProbe({
        pluginId: plan.plugin_id,
        version: plan.target_version,
        packageDir: payloadDir,
        packageManifest,
        descriptor,
        plan,
        lockDocument,
        signal,
      })
    } catch (error) {
      if (error instanceof PluginContractError) throw error
      throw new PluginContractError(
        'E_HEALTH_FAILED',
        `Post-stage health probe threw: ${error?.message ?? String(error)}`,
      )
    }
    if (probeOutcome === false || (probeOutcome && typeof probeOutcome === 'object' && probeOutcome.ok === false)) {
      throw new PluginContractError(
        'E_HEALTH_FAILED',
        probeOutcome?.reason ?? 'Post-stage health probe returned unhealthy',
      )
    }
  }

  return {
    payloadDir,
    packageManifest,
    compat,
    lifecycleInfo,
    executedScripts,
    artifactDigests,
    treeDigests: treeInfo.digests,
    lockDocument,
  }
}
