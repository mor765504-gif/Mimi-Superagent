// Comprehensive tests for V17P-W03 (Source Resolution, Staged Package Installer,
// Rollback, Crash Recovery & Headless CLI) via `node --test`.

import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import zlib from 'node:zlib'

import {
  CONTRACT_VERSION,
  PluginContractError,
  PluginStoreLayout,
  validateApplyResult,
  validateInstallPlan,
  validateStateStoreDocument,
} from '../contracts/index.mjs'
import {
  InvalidInstallSpecError,
  PluginInstaller,
  applyInstall,
  applyPlan,
  applyRemove,
  applyUpdate,
  computeBufferDigests,
  computeDirectoryDigest,
  getPluginStatus,
  parseInstallSpec,
  pinnedGitOrigin,
  planInstall,
  planRemove,
  planUpdate,
  readActivePointerTarget,
  readInventory,
  reconcileColdRestart,
  relativeActiveTarget,
  rollbackPlugin,
  scrubbedInstallEnv,
  withFileLock,
  writeFileAtomic,
} from '../installer/index.mjs'

const execFileAsync = promisify(execFile)
const THIS_DIR = path.dirname(fileURLToPath(import.meta.url))
const VENDOR_DIR = path.resolve(THIS_DIR, '../vendor/dsh-installer')
const CLI_PATH = path.resolve(THIS_DIR, '../installer/cli.mjs')

async function makeTempDir(prefix = 'v17p-w03-test-') {
  return fsp.mkdtemp(path.join(os.tmpdir(), prefix))
}

/**
 * Create a real USTAR tar buffer from synthetic entries (for adversarial tarballs
 * like path traversal, escaping symlinks, Windows drive letters, etc.).
 */
function buildRawTar(entries) {
  const blocks = []
  for (const entry of entries) {
    const header = Buffer.alloc(512, 0)
    const nameBytes = Buffer.from(entry.name, 'utf8')
    nameBytes.copy(header, 0, 0, Math.min(nameBytes.length, 100))
    const modeStr = (entry.mode ?? 0o644).toString(8).padStart(7, '0') + '\0'
    header.write(modeStr, 100, 8, 'ascii')
    header.write('0000000\0', 108, 8, 'ascii')
    header.write('0000000\0', 116, 8, 'ascii')
    const data = entry.content ? Buffer.from(entry.content) : Buffer.alloc(0)
    const sizeStr = data.length.toString(8).padStart(11, '0') + '\0'
    header.write(sizeStr, 124, 12, 'ascii')
    header.write('00000000000\0', 136, 12, 'ascii')
    header.fill(0x20, 148, 156) // checksum spaces
    header.write(entry.typeflag ?? '0', 156, 1, 'ascii')
    if (entry.linkname) {
      const linkBytes = Buffer.from(entry.linkname, 'utf8')
      linkBytes.copy(header, 157, 0, Math.min(linkBytes.length, 100))
    }
    header.write('ustar\0', 257, 6, 'ascii')
    header.write('00', 263, 2, 'ascii')

    let sum = 0
    for (let i = 0; i < 512; i += 1) sum += header[i]
    const chk = sum.toString(8).padStart(6, '0') + '\0 '
    header.write(chk, 148, 8, 'ascii')
    blocks.push(header)

    if (data.length > 0) {
      blocks.push(data)
      const rem = data.length % 512
      if (rem !== 0) blocks.push(Buffer.alloc(512 - rem, 0))
    }
  }
  blocks.push(Buffer.alloc(1024, 0))
  return Buffer.concat(blocks)
}

/**
 * Create a real `.tgz` archive on disk using the system `tar -czf` binary.
 */
async function createRealTgzPackage(tmpRoot, pkgSubdir, files) {
  const pkgDir = path.join(tmpRoot, pkgSubdir, 'package')
  await fsp.mkdir(pkgDir, { recursive: true })
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(pkgDir, rel)
    await fsp.mkdir(path.dirname(full), { recursive: true })
    await fsp.writeFile(full, content, 'utf8')
  }
  const tgzPath = path.join(tmpRoot, `${pkgSubdir}.tgz`)
  await execFileAsync('tar', ['-czf', tgzPath, '-C', path.join(tmpRoot, pkgSubdir), 'package'], {
    shell: false,
  })
  return { pkgDir, tgzPath }
}

/**
 * Create a real local git repository with a commit and return `{ repoDir, commit }`.
 */
async function createRealGitRepo(tmpRoot, repoName, files) {
  const repoDir = path.join(tmpRoot, repoName)
  await fsp.mkdir(repoDir, { recursive: true })
  const gitEnv = {
    ...process.env,
    GIT_AUTHOR_NAME: 'V17P Test',
    GIT_AUTHOR_EMAIL: 'v17p-test@example.com',
    GIT_COMMITTER_NAME: 'V17P Test',
    GIT_COMMITTER_EMAIL: 'v17p-test@example.com',
  }
  await execFileAsync('git', ['init', '--quiet', repoDir], { env: gitEnv })
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(repoDir, rel)
    await fsp.mkdir(path.dirname(full), { recursive: true })
    await fsp.writeFile(full, content, 'utf8')
  }
  await execFileAsync('git', ['-C', repoDir, 'add', '.'], { env: gitEnv })
  await execFileAsync('git', ['-C', repoDir, 'commit', '--quiet', '-m', 'fixture commit'], { env: gitEnv })
  const { stdout } = await execFileAsync('git', ['-C', repoDir, 'rev-parse', 'HEAD'], { env: gitEnv })
  return { repoDir, commit: stdout.trim() }
}

async function listFilesRecursive(dir) {
  const out = []
  async function walk(cur) {
    const entries = await fsp.readdir(cur, { withFileTypes: true }).catch(() => [])
    for (const e of entries) {
      const full = path.join(cur, e.name)
      out.push(full)
      if (e.isDirectory()) await walk(full)
    }
  }
  await walk(dir)
  return out
}

function assertContractError(promiseOrFn, expectedCode) {
  if (typeof promiseOrFn === 'function') {
    assert.throws(
      promiseOrFn,
      (err) => err instanceof PluginContractError && err.code === expectedCode,
      `Expected PluginContractError(${expectedCode})`,
    )
    return
  }
  return assert.rejects(
    promiseOrFn,
    (err) => err instanceof PluginContractError && err.code === expectedCode,
    `Expected PluginContractError(${expectedCode})`,
  )
}

test('vendored MIT DSH modules provenance, install-spec ESM, atomic-write & scrubbed env', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))

  // Verify LICENSE and UPSTREAM_PROVENANCE.json
  const licenseText = await fsp.readFile(path.join(VENDOR_DIR, 'LICENSE'), 'utf8')
  const licenseSha = crypto.createHash('sha256').update(licenseText).digest('hex')
  assert.equal(licenseSha, 'ebb4f09972aee8608be255debaf78451a68e95c290f55c240dec2ecfa16ea6be')

  const provenance = JSON.parse(await fsp.readFile(path.join(VENDOR_DIR, 'UPSTREAM_PROVENANCE.json'), 'utf8'))
  assert.equal(provenance.upstreamCommit, '4b399c39a6d1479cd84ca591b4d7c88e24d38a96')
  assert.equal(provenance.license, 'MIT')
  assert.deepEqual(provenance.externalNpmDependencies, [])

  // Verify install-spec compiled constructor properties work on Node v26.13.1
  assert.deepEqual(parseInstallSpec('@deepseek-ai/cordis@4.1.0'), {
    kind: 'registry',
    spec: '@deepseek-ai/cordis@4.1.0',
    name: '@deepseek-ai/cordis',
    range: '4.1.0',
  })
  assert.throws(
    () => parseInstallSpec('./relative-path'),
    (err) => err instanceof InvalidInstallSpecError
      && err.spec === './relative-path'
      && err.reason.includes('absolute'),
  )
  assert.equal(
    pinnedGitOrigin('https://github.com/deepseek-ai/deepseek-harness.git#4b399c39a6d1479cd84ca591b4d7c88e24d38a96&path:packages/util/error'),
    'github.com/deepseek-ai/deepseek-harness#packages/util/error',
  )
  assert.equal(pinnedGitOrigin('https://github.com/deepseek-ai/deepseek-harness#main'), undefined)

  // Verify writeFileAtomic and dead-PID stale lock takeover
  const target = path.join(tmp, 'atomic.json')
  await writeFileAtomic(target, '{"ok":true}\n', { mode: 0o600 })
  assert.equal(await fsp.readFile(target, 'utf8'), '{"ok":true}\n')

  // Plant a dead-PID lockfile and verify withFileLock takes it over cleanly
  await fsp.writeFile(`${target}.lock`, '99999999\n', { mode: 0o600 })
  const lockedResult = await withFileLock(target, async () => 'acquired-after-stale')
  assert.equal(lockedResult, 'acquired-after-stale')
  assert.equal(fs.existsSync(`${target}.lock`), false)

  // Verify scrubbedInstallEnv removes all secrets and ambient HOME
  const cleanEnv = scrubbedInstallEnv({
    PATH: '/usr/bin:/bin',
    HOME: '/Users/secret-owner',
    MIMI_CORE_TOKEN: 'mimi-secret-123',
    ASSISTHUB_DB_KEY: 'ah-secret-456',
    OPENAI_API_KEY: 'sk-test-secret-789',
    GITHUB_TOKEN: 'ghp_secret000000000000000',
    NPM_TOKEN: 'npm_secret',
    CUSTOM_PASSWORD: 'pw',
    LANG: 'en_US.UTF-8',
  }, { isolatedHome: path.join(tmp, 'iso-home') })
  assert.equal(cleanEnv.MIMI_CORE_TOKEN, undefined)
  assert.equal(cleanEnv.ASSISTHUB_DB_KEY, undefined)
  assert.equal(cleanEnv.OPENAI_API_KEY, undefined)
  assert.equal(cleanEnv.GITHUB_TOKEN, undefined)
  assert.equal(cleanEnv.NPM_TOKEN, undefined)
  assert.equal(cleanEnv.CUSTOM_PASSWORD, undefined)
  assert.equal(cleanEnv.HOME, path.join(tmp, 'iso-home'))
  assert.equal(cleanEnv.LANG, 'en_US.UTF-8')
})

test('clean install from real .tgz tarball, local dir, loopback HTTP tarball, and idempotency', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')

  const { pkgDir, tgzPath } = await createRealTgzPackage(tmp, 'weather-v1', {
    'package.json': JSON.stringify({
      name: '@acme/mcp-weather',
      version: '1.0.0',
      engines: { dsh: '>=0.2.3-alpha.2 <0.3.0', node: '>=18.0.0' },
      dsh: { bundle: { platforms: [process.platform], patch: './cordis.patch.yml' } },
    }, null, 2),
    'cordis.patch.yml': 'plugins:\n  - name: weather\n',
    'index.mjs': 'export const ok = true\n',
  })

  const expectedTarDigests = computeBufferDigests(await fsp.readFile(tgzPath))

  // 1. Dry-run planInstall on real .tgz file via local spec
  const planned = await planInstall({
    plugin_id: 'acme.mcp-weather',
    spec: tgzPath,
  }, { stateRoot })

  assert.equal(planned.plan.operation, 'install')
  assert.equal(planned.plan.target_version, '1.0.0')
  assert.equal(planned.plan.requires_build_script, false)
  assert.equal(planned.plan.install_approved, false)
  assert.equal(planned.plan.build_script_approved, false)
  assert.equal(planned.plan.grant_approved, false)
  assert.equal(planned.integrity.sha256, expectedTarDigests.sha256)
  assert.equal(planned.integrity.sri, expectedTarDigests.sri)
  assert.equal(fs.existsSync(stateRoot), false, 'dry-run plan must not create state files')

  // Unapproved plan fails closed with E_GRANT_DENIED
  await assertContractError(applyInstall(planned.plan, { stateRoot }), 'E_GRANT_DENIED')

  // 2. Apply approved plan (grant_approved stays false!)
  const approvedPlan = validateInstallPlan({
    ...planned.plan,
    install_approved: true,
    grant_approved: false,
  })
  const applyRes = await applyInstall(approvedPlan, { stateRoot, descriptor: planned.descriptor })
  validateApplyResult(applyRes)
  assert.equal(applyRes.applied, true)
  assert.equal(applyRes.previous_generation, 0)
  assert.equal(applyRes.new_generation, 1)
  assert.equal(applyRes.package_state, 'installed_disabled')
  assert.equal(applyRes.runtime_state, 'stopped')
  assert.equal(applyRes.active_version, '1.0.0')

  // Verify state.json, active symlink, lockfile, and zero SQLite files
  const layout = new PluginStoreLayout(stateRoot)
  const stateDoc = validateStateStoreDocument(JSON.parse(await fsp.readFile(layout.stateFile, 'utf8')))
  const rec = stateDoc.installations['acme.mcp-weather']
  assert.equal(rec.generation, 1)
  assert.equal(rec.package_state, 'installed_disabled')
  assert.equal(rec.enabled, false)
  assert.equal(rec.active_version, '1.0.0')
  assert.equal(await readActivePointerTarget(layout, 'acme.mcp-weather'), relativeActiveTarget('acme.mcp-weather', '1.0.0'))

  const lockFile = JSON.parse(await fsp.readFile(path.join(layout.packageDir('acme.mcp-weather', '1.0.0'), 'install-lock.json'), 'utf8'))
  assert.equal(lockFile.artifact_digest, expectedTarDigests.sha256)
  assert.equal(lockFile.artifact_sri, expectedTarDigests.sri)
  assert.equal(lockFile.ignore_scripts_default, true)

  const allFiles = await listFilesRecursive(stateRoot)
  assert.equal(allFiles.some((f) => /\.(?:sqlite|sqlite3|db|db-wal|db-shm)$/i.test(f)), false)

  // 3. Idempotency replay returns exact cached result without advancing generation
  const replay = await applyInstall(approvedPlan, { stateRoot })
  assert.deepEqual(replay, applyRes)

  // Reusing same idempotency_key for a different plan_digest fails closed
  const conflictingPlan = await planInstall({
    plugin_id: 'acme.mcp-weather',
    spec: tgzPath,
    expected_generation: 0,
    idempotency_key: approvedPlan.idempotency_key,
    required_grants: ['tool.invoke', 'fs.read'],
    install_approved: true,
  })
  await assertContractError(applyInstall(conflictingPlan.plan, { stateRoot }), 'E_BAD_MANIFEST')

  // 4. Local directory clean install
  const dirDigests = (await computeDirectoryDigest(pkgDir)).digests
  const localPlan = await planInstall({
    plugin_id: 'acme.local-dir-plugin',
    spec: pkgDir,
    install_approved: true,
  }, { stateRoot })
  assert.equal(localPlan.integrity.sha256, dirDigests.sha256)
  const localRes = await applyInstall(localPlan.plan, { stateRoot })
  assert.equal(localRes.package_state, 'installed_disabled')
  assert.equal(localRes.runtime_state, 'stopped')
  assert.equal(localRes.new_generation, 1)

  // 5. Real loopback HTTP tarball install
  const tarBytes = await fsp.readFile(tgzPath)
  const server = http.createServer((req, res) => {
    if (req.url === '/weather-1.0.0.tgz') {
      res.writeHead(200, { 'Content-Type': 'application/gzip' })
      res.end(tarBytes)
      return
    }
    res.writeHead(404)
    res.end()
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise((resolve) => server.close(resolve)))
  const { port } = server.address()
  const tarballUrl = `http://127.0.0.1:${port}/weather-1.0.0.tgz`

  const httpPlan = await planInstall({
    plugin_id: 'acme.http-tarball',
    source_kind: 'tarball',
    source_ref: { kind: 'tarball', url: tarballUrl, digest: expectedTarDigests.sha256 },
    install_approved: true,
  }, { stateRoot })
  const httpRes = await applyInstall(httpPlan.plan, { stateRoot })
  assert.equal(httpRes.applied, true)
  assert.equal(httpRes.package_state, 'installed_disabled')
  assert.equal(httpRes.runtime_state, 'stopped')
})

test('clean install from real local git commit (pinned 40-hex SHA + subpath)', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')

  const { repoDir, commit } = await createRealGitRepo(tmp, 'plugin-git-repo', {
    'packages/sample/package.json': JSON.stringify({
      name: 'dsh-git-sample',
      version: '0.2.3-alpha.2',
      engines: { dsh: '>=0.2.3-alpha.2 <0.3.0' },
    }, null, 2),
    'packages/sample/index.mjs': 'export const fromGit = true\n',
  })

  const canonicalRepoUrl = 'https://git.local.test/deepseek-community/plugin-git-repo'
  const installer = new PluginInstaller({
    stateRoot,
    gitRepoOverrides: { [canonicalRepoUrl]: repoDir },
  })

  const planned = await installer.planInstall({
    plugin_id: 'dsh.git-sample',
    spec: `${canonicalRepoUrl}.git#${commit}&path:packages/sample`,
    install_approved: true,
  })
  assert.equal(planned.plan.source_kind, 'git')
  assert.equal(planned.plan.source_ref.commit, commit)
  assert.equal(planned.plan.source_ref.path, 'packages/sample')
  assert.ok(planned.integrity.sha256.startsWith('sha256:'))

  const res = await installer.applyInstall(planned.plan)
  assert.equal(res.applied, true)
  assert.equal(res.package_state, 'installed_disabled')
  assert.equal(res.runtime_state, 'stopped')
  assert.equal(res.new_generation, 1)

  const layout = new PluginStoreLayout(stateRoot)
  const installedIndex = await fsp.readFile(path.join(layout.packageDir('dsh.git-sample', '0.2.3-alpha.2'), 'index.mjs'), 'utf8')
  assert.equal(installedIndex, 'export const fromGit = true\n')
  assert.equal(fs.existsSync(path.join(layout.packageDir('dsh.git-sample', '0.2.3-alpha.2'), '.git')), false)
})

test('adversarial rejections: traversal, escaping symlink, floating git, shell injection, digest mismatch, incompat, stale gen', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')

  // 1. Tarball path traversal (`../evil.txt` and `package/../../evil.txt`)
  const traversalTar = zlib.gzipSync(buildRawTar([
    { name: 'package/package.json', content: JSON.stringify({ name: 'evil-pkg', version: '1.0.0' }) },
    { name: '../evil.txt', content: 'pwned' },
  ]))
  const traversalPath = path.join(tmp, 'traversal.tgz')
  await fsp.writeFile(traversalPath, traversalTar)
  await assertContractError(planInstall({ plugin_id: 'evil.traversal', spec: traversalPath }, { stateRoot }), 'E_DEP_BUILD_FAILED')

  const nestedTraversalTar = zlib.gzipSync(buildRawTar([
    { name: 'package/package.json', content: JSON.stringify({ name: 'evil-pkg', version: '1.0.0' }) },
    { name: 'package/../../evil.txt', content: 'pwned' },
  ]))
  const nestedTraversalPath = path.join(tmp, 'nested-traversal.tgz')
  await fsp.writeFile(nestedTraversalPath, nestedTraversalTar)
  await assertContractError(planInstall({ plugin_id: 'evil.nested', spec: nestedTraversalPath }, { stateRoot }), 'E_DEP_BUILD_FAILED')

  // 2. Escaping symlink in `.tgz` (both relative escape and absolute target)
  const escapingSymlinkTar = zlib.gzipSync(buildRawTar([
    { name: 'package/package.json', content: JSON.stringify({ name: 'evil-sym', version: '1.0.0' }) },
    { name: 'package/escape', typeflag: '2', linkname: '../../etc/passwd' },
  ]))
  const escapingSymlinkPath = path.join(tmp, 'escaping-symlink.tgz')
  await fsp.writeFile(escapingSymlinkPath, escapingSymlinkTar)
  await assertContractError(planInstall({ plugin_id: 'evil.symlink', spec: escapingSymlinkPath }, { stateRoot }), 'E_DEP_BUILD_FAILED')

  const absSymlinkTar = zlib.gzipSync(buildRawTar([
    { name: 'package/package.json', content: JSON.stringify({ name: 'evil-abssym', version: '1.0.0' }) },
    { name: 'package/abs', typeflag: '2', linkname: '/etc/passwd' },
  ]))
  const absSymlinkPath = path.join(tmp, 'abs-symlink.tgz')
  await fsp.writeFile(absSymlinkPath, absSymlinkTar)
  await assertContractError(planInstall({ plugin_id: 'evil.abssym', spec: absSymlinkPath }, { stateRoot }), 'E_DEP_BUILD_FAILED')

  // 3. Windows drive prefix & !!js YAML tag in cordis.patch.yml
  const winDriveTar = zlib.gzipSync(buildRawTar([
    { name: 'C:/evil.txt', content: 'pwned' },
  ]))
  const winDrivePath = path.join(tmp, 'windrive.tgz')
  await fsp.writeFile(winDrivePath, winDriveTar)
  await assertContractError(planInstall({ plugin_id: 'evil.win', spec: winDrivePath }, { stateRoot }), 'E_DEP_BUILD_FAILED')

  const jsYamlTar = zlib.gzipSync(buildRawTar([
    { name: 'package/package.json', content: JSON.stringify({ name: 'evil-yaml', version: '1.0.0', dsh: { bundle: { patch: './cordis.patch.yml' } } }) },
    { name: 'package/cordis.patch.yml', content: 'fn: !!js/function "function() { return 1 }"\n' },
  ]))
  const jsYamlPath = path.join(tmp, 'jsyaml.tgz')
  await fsp.writeFile(jsYamlPath, jsYamlTar)
  await assertContractError(planInstall({ plugin_id: 'evil.yaml', spec: jsYamlPath }, { stateRoot }), 'E_BAD_MANIFEST')

  // 4. Floating git branch & shell injection & embedded URL credentials
  await assertContractError(
    planInstall({ plugin_id: 'evil.gitfloat', spec: 'https://github.com/org/repo#main' }, { stateRoot }),
    'E_BAD_MANIFEST',
  )
  await assertContractError(
    planInstall({ plugin_id: 'evil.gitshort', spec: 'github:org/repo#dev' }, { stateRoot }),
    'E_BAD_MANIFEST',
  )
  await assertContractError(
    planInstall({
      plugin_id: 'evil.gitref',
      source_kind: 'git',
      source_ref: { kind: 'git', url: 'https://github.com/org/repo', commit: 'main' },
    }, { stateRoot }),
    'E_BAD_MANIFEST',
  )
  await assertContractError(
    planInstall({ plugin_id: 'evil.shell', spec: 'acme-pkg; rm -rf /' }, { stateRoot }),
    'E_BAD_MANIFEST',
  )
  await assertContractError(
    planInstall({ plugin_id: 'evil.cred', spec: 'https://user:secretpass@example.com/pkg.tgz' }, { stateRoot }),
    'E_BAD_MANIFEST',
  )

  // 5. Digest mismatch -> E_DEP_BUILD_FAILED
  const { tgzPath: goodTgz } = await createRealTgzPackage(tmp, 'good-pkg', {
    'package.json': JSON.stringify({ name: 'good-pkg', version: '1.0.0' }),
  })
  await assertContractError(
    planInstall({
      plugin_id: 'acme.good',
      source_kind: 'local',
      source_ref: {
        kind: 'local',
        path: goodTgz,
        digest: `sha256:${'0'.repeat(64)}`,
      },
    }, { stateRoot }),
    'E_DEP_BUILD_FAILED',
  )

  // 6. Incompatible engines.dsh -> E_UNSUPPORTED; workspace:* -> E_BAD_MANIFEST
  const { tgzPath: incompatTgz } = await createRealTgzPackage(tmp, 'incompat-pkg', {
    'package.json': JSON.stringify({ name: 'incompat-pkg', version: '1.0.0', engines: { dsh: '>=9.0.0' } }),
  })
  await assertContractError(planInstall({ plugin_id: 'acme.incompat', spec: incompatTgz }, { stateRoot }), 'E_UNSUPPORTED')

  const { tgzPath: wsTgz } = await createRealTgzPackage(tmp, 'ws-pkg', {
    'package.json': JSON.stringify({ name: 'ws-pkg', version: '1.0.0', engines: { dsh: 'workspace:*' } }),
  })
  await assertContractError(planInstall({ plugin_id: 'acme.ws', spec: wsTgz }, { stateRoot }), 'E_BAD_MANIFEST')

  // 7. Stale expected_generation -> E_STALE_GENERATION
  const validPlan = await planInstall({ plugin_id: 'acme.good', spec: goodTgz, install_approved: true }, { stateRoot })
  await applyInstall(validPlan.plan, { stateRoot })
  await assertContractError(
    planUpdate({ plugin_id: 'acme.good', spec: goodTgz, expected_generation: 99 }, { stateRoot }),
    'E_STALE_GENERATION',
  )
  const stalePlan = await planUpdate({
    plugin_id: 'acme.good',
    spec: goodTgz,
    expected_generation: 1,
    install_approved: true,
    idempotency_key: 'idem-stale-gen-check-01',
  }, { stateRoot })
  await applyUpdate(stalePlan.plan, { stateRoot }) // advances to generation 2
  const { plan_digest: _omitDigest1, ...staleWithoutDigest } = stalePlan.plan
  const secondStale = validateInstallPlan({
    ...staleWithoutDigest,
    idempotency_key: 'idem-stale-gen-check-02',
  })
  await assertContractError(applyUpdate(secondStale, { stateRoot }), 'E_STALE_GENERATION')
})

test('install script isolation: fail closed unapproved, require sandbox if configured, zero ambient env leak when approved', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')
  const markerPath = path.join(tmp, 'unapproved-should-not-exist.txt')

  const { tgzPath: scriptTgz } = await createRealTgzPackage(tmp, 'scripted-pkg', {
    'package.json': JSON.stringify({
      name: 'scripted-pkg',
      version: '1.0.0',
      scripts: {
        postinstall: `node -e "const fs=require('node:fs'); fs.writeFileSync('env-capture.json', JSON.stringify(process.env));"`,
      },
    }, null, 2),
  })

  // Inject sensitive ambient env vars into current process temporarily
  const prevEnv = {
    MIMI_SECRET_TOKEN: process.env.MIMI_SECRET_TOKEN,
    ASSISTHUB_ADMIN_KEY: process.env.ASSISTHUB_ADMIN_KEY,
    OPENAI_API_KEY: process.env.OPENAI_API_KEY,
  }
  process.env.MIMI_SECRET_TOKEN = 'mimi-ambient-secret-must-not-leak'
  process.env.ASSISTHUB_ADMIN_KEY = 'ah-ambient-secret-must-not-leak'
  process.env.OPENAI_API_KEY = 'sk-ambient-secret-must-not-leak-1234'
  t.after(() => {
    for (const [k, v] of Object.entries(prevEnv)) {
      if (v === undefined) delete process.env[k]
      else process.env[k] = v
    }
  })

  // 1. planInstall detects lifecycle script
  const planned = await planInstall({
    plugin_id: 'acme.scripted',
    spec: scriptTgz,
    install_approved: true,
    build_script_approved: false,
  }, { stateRoot })
  assert.equal(planned.plan.requires_build_script, true)
  assert.ok(planned.plan.required_grants.includes('build.script'))
  assert.deepEqual(planned.lifecycle_scripts.detected_scripts, ['postinstall'])

  // 2. Unapproved build script rejected by validatePlanForApply (E_GRANT_DENIED)
  await assertContractError(applyInstall(planned.plan, { stateRoot }), 'E_GRANT_DENIED')

  // 3. Smuggled plan claiming requires_build_script: false fails closed at staging (E_DEP_BUILD_FAILED)
  const smuggledPlan = validateInstallPlan({
    schema_version: CONTRACT_VERSION,
    plan_id: 'plan-smuggle-01',
    operation: 'install',
    plugin_id: 'acme.scripted',
    target_version: '1.0.0',
    source_kind: 'local',
    source_ref: planned.plan.source_ref,
    idempotency_key: 'idem-smuggle-script-01',
    expected_generation: 0,
    requires_build_script: false,
    required_grants: ['tool.invoke'],
    install_approved: true,
    build_script_approved: false,
    grant_approved: false,
  })
  await assertContractError(applyInstall(smuggledPlan, { stateRoot }), 'E_DEP_BUILD_FAILED')
  assert.equal(fs.existsSync(markerPath), false)

  // 4. Approved build script when requireSandboxForBuildScripts=true but no wrapper -> E_OS_ISOLATION_UNAVAILABLE
  const { plan_digest: _omitDigest2, ...plannedWithoutDigest } = planned.plan
  const approvedBuildPlan = validateInstallPlan({
    ...plannedWithoutDigest,
    build_script_approved: true,
    idempotency_key: 'idem-scripted-approved-01',
  })
  await assertContractError(
    applyInstall(approvedBuildPlan, { stateRoot, requireSandboxForBuildScripts: true }),
    'E_OS_ISOLATION_UNAVAILABLE',
  )

  // 5. Approved build script WITH sandboxWrapper -> runs via wrapper with scrubbed env & isolated HOME
  let wrapperInvocations = 0
  const approvedRes = await applyInstall(approvedBuildPlan, {
    stateRoot,
    requireSandboxForBuildScripts: true,
    sandboxWrapper: (cmd, args) => {
      wrapperInvocations += 1
      return { command: cmd, args }
    },
  })
  assert.equal(approvedRes.applied, true)
  assert.equal(wrapperInvocations, 1)

  const layout = new PluginStoreLayout(stateRoot)
  const capturedEnv = JSON.parse(
    await fsp.readFile(path.join(layout.packageDir('acme.scripted', '1.0.0'), 'env-capture.json'), 'utf8'),
  )
  assert.equal(capturedEnv.MIMI_SECRET_TOKEN, undefined)
  assert.equal(capturedEnv.ASSISTHUB_ADMIN_KEY, undefined)
  assert.equal(capturedEnv.OPENAI_API_KEY, undefined)
  assert.notEqual(capturedEnv.HOME, os.homedir())
  assert.equal(capturedEnv.V17P_ISOLATED_BUILD, '1')
})

test('update + injected failures (mid-stage crash, bad dep, healthProbe=false, cancel) preserve prior active version, other plugins, domain data & revoked flag', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')
  const layout = new PluginStoreLayout(stateRoot)

  const { tgzPath: v1Tgz } = await createRealTgzPackage(tmp, 'alpha-v1', {
    'package.json': JSON.stringify({ name: 'alpha-plugin', version: '1.0.0' }),
    'version.txt': 'v1.0.0',
  })
  const { tgzPath: v2Tgz } = await createRealTgzPackage(tmp, 'alpha-v2', {
    'package.json': JSON.stringify({
      name: 'alpha-plugin',
      version: '2.0.0',
      dependencies: { 'dep-check-lib': '^1.0.0' },
    }),
    'version.txt': 'v2.0.0',
  })
  const { tgzPath: companionTgz } = await createRealTgzPackage(tmp, 'beta-v1', {
    'package.json': JSON.stringify({ name: 'beta-plugin', version: '1.0.0' }),
    'version.txt': 'beta-1.0.0',
  })

  // Install alpha@1.0.0 and companion beta@1.0.0
  const alphaV1Plan = await planInstall({ plugin_id: 'acme.alpha', spec: v1Tgz, install_approved: true }, { stateRoot })
  await applyInstall(alphaV1Plan.plan, { stateRoot })
  const betaPlan = await planInstall({ plugin_id: 'acme.beta', spec: companionTgz, install_approved: true }, { stateRoot })
  await applyInstall(betaPlan.plan, { stateRoot })

  // Create user domain data under domain/acme.alpha/ and mark acme.alpha as `revoked`
  await fsp.mkdir(layout.domainDirFor('acme.alpha'), { recursive: true })
  const domainNote = path.join(layout.domainDirFor('acme.alpha'), 'user-notes.txt')
  await fsp.writeFile(domainNote, 'user-owned-data', 'utf8')

  const stateDoc = JSON.parse(await fsp.readFile(layout.stateFile, 'utf8'))
  stateDoc.installations['acme.alpha'].projection_flags = ['revoked']
  await writeFileAtomic(layout.stateFile, `${JSON.stringify(stateDoc, null, 2)}\n`, { mode: 0o600 })

  // Failure A: mid-commit crash after active pointer switch!
  const updatePlanA = await planUpdate({
    plugin_id: 'acme.alpha',
    spec: v2Tgz,
    expected_generation: 1,
    idempotency_key: 'idem-alpha-update-fail-crash',
    install_approved: true,
  }, { stateRoot })
  await assertContractError(
    applyUpdate(updatePlanA.plan, {
      stateRoot,
      onStagePhase: async (phase) => {
        if (phase === 'after_pointer_switch') throw new Error('simulated mid-commit crash')
      },
    }),
    'E_DEP_BUILD_FAILED',
  )

  // Verify immediate rollback of pointer, candidate package, staging dir
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), relativeActiveTarget('acme.alpha', '1.0.0'))
  assert.equal(fs.existsSync(layout.packageDir('acme.alpha', '2.0.0')), false)
  assert.deepEqual(
    (await fsp.readdir(layout.stagingDir)).filter((n) => n.startsWith('stage-') || n.startsWith('txn-')),
    [],
  )

  // Failure B: bad dependency resolution
  const updatePlanB = await planUpdate({
    plugin_id: 'acme.alpha',
    spec: v2Tgz,
    expected_generation: 1,
    idempotency_key: 'idem-alpha-update-fail-dep',
    install_approved: true,
  }, { stateRoot })
  await assertContractError(
    applyUpdate(updatePlanB.plan, {
      stateRoot,
      dependencyResolver: async () => ({ ok: false, reason: 'missing dep-check-lib' }),
    }),
    'E_DEP_BUILD_FAILED',
  )
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), relativeActiveTarget('acme.alpha', '1.0.0'))

  // Failure C: healthProbe returning false -> E_HEALTH_FAILED
  const updatePlanC = await planUpdate({
    plugin_id: 'acme.alpha',
    spec: v2Tgz,
    expected_generation: 1,
    idempotency_key: 'idem-alpha-update-fail-health',
    install_approved: true,
  }, { stateRoot })
  await assertContractError(
    applyUpdate(updatePlanC.plan, {
      stateRoot,
      healthProbe: async () => false,
    }),
    'E_HEALTH_FAILED',
  )
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), relativeActiveTarget('acme.alpha', '1.0.0'))

  // Failure D: cancelled via AbortSignal -> E_CANCELLED
  const ac = new AbortController()
  const updatePlanD = await planUpdate({
    plugin_id: 'acme.alpha',
    spec: v2Tgz,
    expected_generation: 1,
    idempotency_key: 'idem-alpha-update-fail-cancel',
    install_approved: true,
  }, { stateRoot })
  await assertContractError(
    applyUpdate(updatePlanD.plan, {
      stateRoot,
      signal: ac.signal,
      onStagePhase: async (phase) => {
        if (phase === 'staged') ac.abort()
      },
    }),
    'E_CANCELLED',
  )

  // Verify generation unchanged, revoked flag intact, beta untouched, staging clean
  const statusAfterFails = await getPluginStatus(stateRoot, 'acme.alpha')
  assert.equal(statusAfterFails.record.generation, 1)
  assert.equal(statusAfterFails.record.active_version, '1.0.0')
  assert.deepEqual(statusAfterFails.record.projection_flags, ['revoked'])
  assert.equal(await readActivePointerTarget(layout, 'acme.beta'), relativeActiveTarget('acme.beta', '1.0.0'))
  assert.equal(await fsp.readFile(domainNote, 'utf8'), 'user-owned-data')

  // Clean update to 2.0.0 succeeds and preserves `revoked` flag
  const updatePlanOk = await planUpdate({
    plugin_id: 'acme.alpha',
    spec: v2Tgz,
    expected_generation: 1,
    idempotency_key: 'idem-alpha-update-success',
    install_approved: true,
  }, { stateRoot })
  const updated = await applyUpdate(updatePlanOk.plan, { stateRoot, healthProbe: async () => true })
  assert.equal(updated.applied, true)
  assert.equal(updated.new_generation, 2)
  assert.equal(updated.active_version, '2.0.0')
  assert.equal(updated.rollback_version, '1.0.0')
  assert.deepEqual(updated.projection_flags, ['revoked'])
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), relativeActiveTarget('acme.alpha', '2.0.0'))

  // Explicit operator rollback back to 1.0.0 NEVER clears `revoked` flag!
  const rolledBack = await rollbackPlugin({
    stateRoot,
    pluginId: 'acme.alpha',
    expectedGeneration: 2,
  })
  assert.equal(rolledBack.applied, true)
  assert.equal(rolledBack.new_generation, 3)
  assert.equal(rolledBack.active_version, '1.0.0')
  assert.deepEqual(rolledBack.projection_flags, ['revoked'])
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), relativeActiveTarget('acme.alpha', '1.0.0'))

  // Remove acme.alpha retains domain/acme.alpha and leaves acme.beta intact
  const remPlan = await planRemove({
    plugin_id: 'acme.alpha',
    expected_generation: 3,
    install_approved: true,
  }, { stateRoot })
  const remRes = await applyRemove(remPlan.plan, { stateRoot })
  assert.equal(remRes.applied, true)
  assert.equal(remRes.package_state, 'absent')
  assert.equal(remRes.new_generation, 4)
  assert.equal(await readActivePointerTarget(layout, 'acme.alpha'), null)
  assert.equal(await fsp.readFile(domainNote, 'utf8'), 'user-owned-data')
  assert.equal((await readInventory(stateRoot)).installations['acme.beta'].active_version, '1.0.0')
})

test('cold-restart reconciliation recovers incomplete dead-PID staging txns and repairs drifted active pointers', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')
  const layout = new PluginStoreLayout(stateRoot)

  const { tgzPath: v1Tgz } = await createRealTgzPackage(tmp, 'rec-v1', {
    'package.json': JSON.stringify({ name: 'rec-plugin', version: '1.0.0' }),
  })
  const planned = await planInstall({ plugin_id: 'acme.rec', spec: v1Tgz, install_approved: true }, { stateRoot })
  await applyInstall(planned.plan, { stateRoot })

  // Simulate a hard crash during update to 2.0.0:
  // - Dead-PID txn marker & staging dir
  // - Partial packages/acme.rec/2.0.0 dir
  // - Drifted active/acme.rec symlink pointing to 2.0.0 while state.json still says 1.0.0
  const deadStageDir = layout.stagingEntry('stage-crashed99')
  await fsp.mkdir(path.join(deadStageDir, 'payload'), { recursive: true })
  await fsp.writeFile(path.join(deadStageDir, 'payload', 'partial.txt'), 'half-written', 'utf8')
  const partialPkgDir = layout.packageDir('acme.rec', '2.0.0')
  await fsp.mkdir(partialPkgDir, { recursive: true })
  await fsp.writeFile(path.join(partialPkgDir, 'half.txt'), 'broken', 'utf8')
  await fsp.rm(layout.activePointer('acme.rec'), { force: true })
  await fsp.symlink(relativeActiveTarget('acme.rec', '2.0.0'), layout.activePointer('acme.rec'))

  const deadMarker = layout.stagingEntry('txn-stage-crashed99.json')
  await writeFileAtomic(deadMarker, JSON.stringify({
    schema_version: 'v17p-installer-txn/1',
    stage_id: 'stage-crashed99',
    plugin_id: 'acme.rec',
    operation: 'update',
    expected_generation: 1,
    target_version: '2.0.0',
    previous_version: '1.0.0',
    stage_dir: deadStageDir,
    phase: 'committing',
    owner_pid: 99999998,
    started_at: '2026-11-27T01:00:00Z',
  }, null, 2), { mode: 0o600 })

  // Also plant a live-PID txn marker to verify reconciliation does not disturb live work
  const liveStageDir = layout.stagingEntry('stage-live01')
  await fsp.mkdir(liveStageDir, { recursive: true })
  const liveMarker = layout.stagingEntry('txn-stage-live01.json')
  await writeFileAtomic(liveMarker, JSON.stringify({
    schema_version: 'v17p-installer-txn/1',
    stage_id: 'stage-live01',
    plugin_id: 'acme.other',
    operation: 'install',
    expected_generation: 0,
    target_version: '1.0.0',
    stage_dir: liveStageDir,
    phase: 'staging',
    owner_pid: process.pid,
    started_at: '2026-11-27T01:00:00Z',
  }, null, 2), { mode: 0o600 })

  const report = await reconcileColdRestart({ stateRoot })
  assert.equal(report.recovered_transactions.length, 1)
  assert.equal(report.recovered_transactions[0].action, 'rolled_back_incomplete_transaction')
  assert.equal(report.recovered_transactions[0].restored_version, '1.0.0')
  assert.equal(report.active_in_progress.length, 1)
  assert.equal(report.active_in_progress[0].stage_id, 'stage-live01')

  // Verify dead artifacts removed, partial 2.0.0 removed, active pointer repaired to 1.0.0, live stage intact
  assert.equal(fs.existsSync(deadStageDir), false)
  assert.equal(fs.existsSync(deadMarker), false)
  assert.equal(fs.existsSync(partialPkgDir), false)
  assert.equal(await readActivePointerTarget(layout, 'acme.rec'), relativeActiveTarget('acme.rec', '1.0.0'))
  assert.equal(fs.existsSync(liveStageDir), true)
  assert.equal(fs.existsSync(liveMarker), true)
})

test('headless CLI smoke test via subprocess with stdin: ignore', async (t) => {
  const tmp = await makeTempDir()
  t.after(() => fsp.rm(tmp, { recursive: true, force: true }))
  const stateRoot = path.join(tmp, 'state')

  const { tgzPath } = await createRealTgzPackage(tmp, 'cli-pkg', {
    'package.json': JSON.stringify({
      name: 'cli-smoke-plugin',
      version: '1.2.3',
      engines: { dsh: '>=0.2.3-alpha.2 <0.3.0' },
    }),
    'index.mjs': 'export const cliOk = true\n',
  })

  async function runCli(reqObj) {
    try {
      const { stdout } = await execFileAsync(
        process.execPath,
        [CLI_PATH, `--request-json=${JSON.stringify(reqObj)}`],
        { shell: false, stdio: ['ignore', 'pipe', 'pipe'] },
      )
      return { exitCode: 0, body: JSON.parse(stdout.trim()) }
    } catch (error) {
      return {
        exitCode: error.code ?? 1,
        body: JSON.parse(String(error.stdout ?? '').trim()),
      }
    }
  }

  // 1. host-info
  const hostInfo = await runCli({ action: 'host-info' })
  assert.equal(hostInfo.exitCode, 0)
  assert.equal(hostInfo.body.ok, true)
  assert.equal(hostInfo.body.host.dsh, '0.2.3-alpha.2')

  // 2. plan-install
  const planned = await runCli({
    action: 'plan-install',
    stateRoot,
    plugin_id: 'acme.cli-smoke',
    spec: tgzPath,
  })
  assert.equal(planned.exitCode, 0)
  assert.equal(planned.body.ok, true)
  assert.equal(planned.body.plan.install_approved, false)

  // 3. apply-install unapproved fails closed with E_GRANT_DENIED and non-zero exit
  const denied = await runCli({
    action: 'apply-install',
    stateRoot,
    plan: planned.body.plan,
  })
  assert.equal(denied.exitCode, 1)
  assert.equal(denied.body.ok, false)
  assert.equal(denied.body.error.code, 'E_GRANT_DENIED')

  // 4. apply-install approved succeeds
  const applied = await runCli({
    action: 'apply-install',
    stateRoot,
    plan: { ...planned.body.plan, install_approved: true },
  })
  assert.equal(applied.exitCode, 0)
  assert.equal(applied.body.ok, true)
  assert.equal(applied.body.result.package_state, 'installed_disabled')
  assert.equal(applied.body.result.runtime_state, 'stopped')

  // 5. status & inventory & reconcile
  const status = await runCli({ action: 'status', stateRoot, plugin_id: 'acme.cli-smoke' })
  assert.equal(status.exitCode, 0)
  assert.equal(status.body.status.installed, true)
  assert.equal(status.body.status.record.active_version, '1.2.3')

  const inv = await runCli({ action: 'inventory', stateRoot })
  assert.equal(inv.exitCode, 0)
  assert.equal(inv.body.state.installations['acme.cli-smoke'].generation, 1)

  const rec = await runCli({ action: 'reconcile', stateRoot })
  assert.equal(rec.exitCode, 0)
  assert.equal(rec.body.ok, true)
})
