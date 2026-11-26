import test from 'node:test'
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

import {
  DSH_UPSTREAM_COMMIT,
  DSH_UPSTREAM_REPO,
  DSH_UPSTREAM_VERSION,
  TARGET_NODE_ENGINE,
  collectRuntimeInventory,
} from '../packaging/generate_artifacts.mjs'
import { CordisHost } from '../cordis-host/host.mjs'

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url))
const PLUGIN_HOST_ROOT = path.resolve(THIS_DIR, '..')
const REPO_ROOT = path.resolve(PLUGIN_HOST_ROOT, '../..')
const PACKAGING_DIR = path.join(PLUGIN_HOST_ROOT, 'packaging')
const SHA256_RE = /^[0-9a-f]{64}$/
const SRI_SHA256_RE = /^sha256-[A-Za-z0-9+/]+={0,2}$/

function sha256File(absPath) {
  return crypto.createHash('sha256').update(fs.readFileSync(absPath)).digest('hex')
}

function readJson(absPath) {
  assert.ok(fs.existsSync(absPath), `Expected JSON artifact to exist: ${absPath}`)
  return JSON.parse(fs.readFileSync(absPath, 'utf8'))
}

function computeTreeDigest(files, stripPrefix = '') {
  const hash = crypto.createHash('sha256')
  const sorted = [...files].sort((a, b) => a.relPath.localeCompare(b.relPath))
  for (const entry of sorted) {
    const key = stripPrefix && entry.relPath.startsWith(stripPrefix)
      ? entry.relPath.slice(stripPrefix.length)
      : entry.relPath
    hash.update(`${key}:${sha256File(entry.absPath)}\n`)
  }
  return hash.digest('hex')
}

function offlineEnv(extra = {}) {
  return {
    PATH: `${path.dirname(process.execPath)}:/usr/bin:/bin`,
    HOME: os.tmpdir(),
    TMPDIR: os.tmpdir(),
    LANG: 'en_US.UTF-8',
    NO_COLOR: '1',
    NODE_NO_WARNINGS: '1',
    // Poison proxies so any accidental external HTTP/HTTPS call fails immediately
    http_proxy: 'http://127.0.0.1:1',
    https_proxy: 'http://127.0.0.1:1',
    HTTP_PROXY: 'http://127.0.0.1:1',
    HTTPS_PROXY: 'http://127.0.0.1:1',
    NO_PROXY: '',
    ...extra,
  }
}

test('W12 root package.json pins @mimi/plugin-host pure-ESM workspace with zero runtime npm deps and real hashes', () => {
  const pkgPath = path.join(PLUGIN_HOST_ROOT, 'package.json')
  const pkg = readJson(pkgPath)

  assert.equal(pkg.name, '@mimi/plugin-host')
  assert.equal(pkg.type, 'module')
  assert.equal(pkg.private, true)
  assert.equal(pkg.engines?.node, TARGET_NODE_ENGINE)
  assert.deepEqual(pkg.workspaces, ['cordis-host', 'installer', 'market'])
  assert.deepEqual(pkg.dependencies ?? {}, {})
  assert.deepEqual(pkg.devDependencies ?? {}, {})
  assert.deepEqual(pkg.optionalDependencies ?? {}, {})

  // Zero node_modules bloat committed under runtime/plugin-host
  assert.equal(fs.existsSync(path.join(PLUGIN_HOST_ROOT, 'node_modules')), false)
  for (const ws of pkg.workspaces) {
    assert.equal(fs.existsSync(path.join(PLUGIN_HOST_ROOT, ws, 'node_modules')), false)
  }

  // Verify mimiPackaging integrity metadata against live files on disk
  const meta = pkg.mimiPackaging
  assert.ok(meta, 'Missing mimiPackaging metadata in root package.json')
  assert.equal(meta.externalRuntimeNpmDependencyCount, 0)
  assert.equal(meta.nodeModulesRequired, false)
  assert.equal(meta.dshUpstreamPin.repository, DSH_UPSTREAM_REPO)
  assert.equal(meta.dshUpstreamPin.commit, DSH_UPSTREAM_COMMIT)
  assert.equal(meta.dshUpstreamPin.version, DSH_UPSTREAM_VERSION)

  const inventory = collectRuntimeInventory()
  assert.equal(
    meta.workspaceClosureSha256,
    computeTreeDigest(inventory.allPluginHostFiles, 'runtime/plugin-host/'),
  )
  assert.equal(
    meta.contractsTreeSha256,
    computeTreeDigest(inventory.pluginHostFilesByGroup.contracts, 'runtime/plugin-host/contracts/'),
  )

  for (const ws of pkg.workspaces) {
    const wsMeta = meta.workspaces[ws]
    assert.ok(wsMeta, `Missing workspace metadata for ${ws}`)
    assert.match(wsMeta.packageSha256, SHA256_RE)
    assert.equal(wsMeta.packageSha256, sha256File(path.join(PLUGIN_HOST_ROOT, ws, 'package.json')))
    assert.equal(wsMeta.treeSha256, computeTreeDigest(inventory.pluginHostFilesByGroup[ws], `runtime/plugin-host/${ws}/`))
  }
})

test('W12 package-lock.json is lockfileVersion 3 pure JSON with zero external deps and verified integrity', () => {
  const pkgPath = path.join(PLUGIN_HOST_ROOT, 'package.json')
  const lockPath = path.join(PLUGIN_HOST_ROOT, 'package-lock.json')
  const pkg = readJson(pkgPath)
  const lock = readJson(lockPath)

  assert.equal(lock.name, '@mimi/plugin-host')
  assert.equal(lock.version, pkg.version)
  assert.equal(lock.lockfileVersion, 3)
  assert.equal(lock.requires, true)

  const pkgEntries = Object.entries(lock.packages ?? {})
  assert.ok(pkgEntries.length >= 4)
  for (const [key, entry] of pkgEntries) {
    if (key.startsWith('node_modules/')) {
      assert.equal(entry.link, true, `Unexpected external npm package in package-lock.json: ${key}`)
      assert.ok(pkg.workspaces.includes(entry.resolved), `Workspace link ${key} must resolve to local workspace`)
    } else {
      assert.ok(key === '' || pkg.workspaces.includes(key), `Unexpected package entry in lockfile: ${key}`)
      assert.deepEqual(entry.dependencies ?? {}, {}, `Package ${key || '<root>'} must have zero runtime dependencies`)
      if (key !== '') {
        assert.match(entry.integrity, SRI_SHA256_RE)
        assert.equal(entry.packageSha256, sha256File(path.join(PLUGIN_HOST_ROOT, key, 'package.json')))
      }
    }
  }

  assert.ok(lock.mimiIntegrity, 'Missing mimiIntegrity metadata in package-lock.json')
  assert.equal(lock.mimiIntegrity.packageSha256, sha256File(pkgPath))
  assert.equal(lock.mimiIntegrity.workspaceClosureSha256, pkg.mimiPackaging.workspaceClosureSha256)
  assert.equal(lock.mimiIntegrity.externalRuntimeNpmDependencyCount, 0)
  assert.equal(lock.mimiIntegrity.nodeModulesRequired, false)
  assert.equal(lock.mimiIntegrity.dshUpstreamPin.commit, DSH_UPSTREAM_COMMIT)
})

test('W12 THIRD_PARTY_NOTICES.md preserves verbatim notices, pinned samples, exclusions, and zero privacy leaks', () => {
  const noticesPath = path.join(PLUGIN_HOST_ROOT, 'THIRD_PARTY_NOTICES.md')
  assert.ok(fs.existsSync(noticesPath), 'Missing THIRD_PARTY_NOTICES.md')
  const text = fs.readFileSync(noticesPath, 'utf8')
  assert.ok(text.length > 4000, 'THIRD_PARTY_NOTICES.md should preserve full verbatim notices')

  // Required verbatim copyright & license texts
  for (const required of [
    'Copyright (c) 2026 DeepSeek',
    'Copyright (c) 2021-present Shigma',
    'Permission is hereby granted, free of charge, to any person obtaining a copy',
    'ISC License',
    'CC0 1.0 Universal (CC0 1.0) Public Domain Dedication',
    // Upstream pin & vendored Cordis
    DSH_UPSTREAM_REPO,
    DSH_UPSTREAM_COMMIT,
    DSH_UPSTREAM_VERSION,
    '@deepseek-ai/cordis',
    '@deepseek-ai/cosmokit',
    '@deepseek-ai/schemastery',
    'timer',
    // Extracted utilities
    'plugin-market-index',
    'package-manifest',
    'install-spec',
    'atomic-write',
    'plugin-compatibility',
    // Pinned verified samples & test-only note
    'dsh-test-autofix@0.1.3',
    'qiushi-dsh-evidence-audit@0.1.0',
    '@modelcontextprotocol/server-basic-vanillajs@2.1.0',
    'dsh-plugin-catalog@2026.1126.27880',
    '@modelcontextprotocol/sdk',
    '@modelcontextprotocol/server-everything',
    'TEST-ONLY',
    // Explicit exclusions
    'MPL-2.0',
    'LGPL-3.0-only',
    'BlueOak-1.0.0',
    'Electron',
    'Typert',
    '@anthropic-ai/claude-agent-sdk',
  ]) {
    assert.ok(text.includes(required), `THIRD_PARTY_NOTICES.md missing required notice content: ${required}`)
  }

  // Privacy checks: zero developer home paths or private repo names
  assert.doesNotMatch(text, /\/Users\/[A-Za-z0-9_.-]+\//)
  assert.doesNotMatch(text, /mor765504-gif/i)
})

test('W12 sbom.cdx.json is valid CycloneDX 1.5 and every component SHA-256 matches actual files on disk', () => {
  const sbomPath = path.join(PACKAGING_DIR, 'sbom.cdx.json')
  const sbom = readJson(sbomPath)

  assert.equal(sbom.bomFormat, 'CycloneDX')
  assert.equal(sbom.specVersion, '1.5')
  assert.match(sbom.serialNumber, /^urn:uuid:[0-9a-f-]{36}$/)
  assert.equal(sbom.metadata?.component?.name, '@mimi/plugin-host')
  assert.ok(Array.isArray(sbom.components) && sbom.components.length > 90)
  assert.ok(Array.isArray(sbom.dependencies) && sbom.dependencies.length >= 8)

  const inventory = collectRuntimeInventory()
  const expectedFiles = new Map(
    [...inventory.allPluginHostFiles, ...inventory.gatewayFiles].map((f) => [f.relPath, f]),
  )

  const fileComponents = sbom.components.filter((c) => c.type === 'file')
  assert.equal(
    fileComponents.length,
    expectedFiles.size,
    `SBOM file component count (${fileComponents.length}) must equal actual runtime file count (${expectedFiles.size})`,
  )

  const seenPaths = new Set()
  for (const comp of fileComponents) {
    const rel = comp.name
    assert.ok(!seenPaths.has(rel), `Duplicate file component in SBOM: ${rel}`)
    seenPaths.add(rel)
    assert.ok(expectedFiles.has(rel), `Unexpected file in SBOM not found in runtime inventory: ${rel}`)

    const absPath = path.join(REPO_ROOT, rel)
    assert.ok(fs.existsSync(absPath), `SBOM file missing on disk: ${rel}`)
    const shaEntry = (comp.hashes ?? []).find((h) => h.alg === 'SHA-256')
    assert.ok(shaEntry, `Missing SHA-256 hash in SBOM for ${rel}`)
    assert.match(shaEntry.content, SHA256_RE)
    assert.equal(
      shaEntry.content,
      sha256File(absPath),
      `SHA-256 mismatch between SBOM and file on disk for ${rel}`,
    )

    assert.ok(Array.isArray(comp.licenses) && comp.licenses.length >= 1, `Missing license for ${rel}`)
    assert.ok(typeof comp.purl === 'string' && comp.purl.startsWith('pkg:'), `Invalid purl for ${rel}`)

    if (rel.startsWith('runtime/plugin-host/vendor/')) {
      assert.equal(comp.licenses[0]?.license?.id, 'MIT', `Vendored file ${rel} must declare MIT`)
      assert.ok(
        comp.purl.includes(DSH_UPSTREAM_COMMIT),
        `Vendored file ${rel} purl must pin upstream commit ${DSH_UPSTREAM_COMMIT}`,
      )
      const vcsRef = (comp.externalReferences ?? []).find((r) => r.type === 'vcs')
      assert.ok(vcsRef?.url?.includes(DSH_UPSTREAM_COMMIT), `Vendored file ${rel} missing pinned VCS ref`)
    }
  }

  for (const expectedRel of expectedFiles.keys()) {
    assert.ok(seenPaths.has(expectedRel), `Runtime file missing from SBOM: ${expectedRel}`)
  }

  // Confirm generator --check reports zero drift
  const genOut = execFileSync(
    process.execPath,
    [path.join(PACKAGING_DIR, 'generate_artifacts.mjs'), '--check'],
    { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
  )
  const summary = JSON.parse(genOut)
  assert.equal(summary.ok, true)
  assert.deepEqual(summary.mismatches, [])
})

test('W12 COMPATIBILITY_MATRIX.json records verified darwin-arm64, honest NOT_RUN Linux, tested & unsupported plugin classes', () => {
  const matrixPath = path.join(PACKAGING_DIR, 'COMPATIBILITY_MATRIX.json')
  const matrix = readJson(matrixPath)

  assert.equal(matrix.schema_version, 'v17p-w12-compatibility-matrix/1')
  assert.equal(matrix.dsh_compatibility_target?.commit, DSH_UPSTREAM_COMMIT)
  assert.equal(matrix.dsh_compatibility_target?.version, DSH_UPSTREAM_VERSION)
  assert.equal(matrix.runtime_requirements?.node_engine, TARGET_NODE_ENGINE)
  assert.equal(matrix.runtime_requirements?.external_runtime_npm_dependencies, 0)

  const byPlatform = new Map(matrix.platforms.map((p) => [p.platform_id, p]))
  const darwin = byPlatform.get('darwin-arm64')
  assert.ok(darwin, 'Missing darwin-arm64 platform entry')
  assert.equal(darwin.status, 'PASS')
  assert.equal(darwin.os_version, '27.2')
  assert.equal(darwin.node_version, 'v26.13.1')
  assert.equal(darwin.os_isolation?.binary, '/usr/bin/sandbox-exec')
  assert.equal(darwin.os_isolation?.verified, true)

  for (const linuxId of ['linux-x64', 'linux-arm64']) {
    const entry = byPlatform.get(linuxId)
    assert.ok(entry, `Missing ${linuxId} platform entry`)
    assert.equal(entry.status, 'NOT_RUN', `${linuxId} MUST NOT claim PASS without Linux execution`)
    assert.equal(entry.reason, 'linux_server_host_or_container_unavailable')
    assert.equal(entry.os_isolation?.verified, false)
    assert.equal(entry.native_cordis_policy, 'fail_closed_E_OS_ISOLATION_UNAVAILABLE')
  }

  const byPlugin = new Map(matrix.tested_plugins.map((p) => [p.id, p]))
  assert.equal(byPlugin.get('dsh-test-autofix@0.1.3')?.compatibility_class, 'tested_native_cordis')
  assert.equal(byPlugin.get('dsh-test-autofix@0.1.3')?.status, 'PASS')
  assert.equal(byPlugin.get('qiushi-dsh-evidence-audit@0.1.0')?.status, 'AUDITED')
  assert.equal(byPlugin.get('@modelcontextprotocol/server-basic-vanillajs@2.1.0')?.compatibility_class, 'mcp_app')
  assert.equal(byPlugin.get('@modelcontextprotocol/server-basic-vanillajs@2.1.0')?.status, 'PASS')
  assert.equal(byPlugin.get('blueprint-local-git')?.compatibility_class, 'first_party_mcp')
  assert.equal(byPlugin.get('blueprint-local-git')?.status, 'PASS')
  assert.equal(byPlugin.get('learning-source-tutor')?.compatibility_class, 'first_party_mcp')
  assert.equal(byPlugin.get('learning-source-tutor')?.status, 'PASS')

  const unsupportedServices = new Set(
    matrix.unsupported_plugin_classes.flatMap((c) => c.requested_services),
  )
  for (const svc of ['ctx.agent', 'ctx.ui', 'dsh.client', 'ctx.typert']) {
    assert.ok(unsupportedServices.has(svc), `Missing unsupported host service entry: ${svc}`)
  }
  for (const cls of matrix.unsupported_plugin_classes) {
    assert.equal(cls.compatibility_class, 'unsupported_host_service')
    assert.equal(cls.policy, 'fail_closed')
  }

  // Privacy check on generated packaging JSON files
  for (const rel of ['package.json', 'package-lock.json', 'packaging/sbom.cdx.json', 'packaging/COMPATIBILITY_MATRIX.json']) {
    const raw = fs.readFileSync(path.join(PLUGIN_HOST_ROOT, rel), 'utf8')
    assert.doesNotMatch(raw, /\/Users\/[A-Za-z0-9_.-]+\//, `Developer home path leaked in ${rel}`)
    assert.doesNotMatch(raw, /mor765504-gif/i, `Private repo reference leaked in ${rel}`)
  }
})

test('W12 Node offline cold startup of installer, market, and OS-isolated cordis-host with zero external network', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'v17p-w12-cold-'))
  try {
    const stateRoot = path.join(tmpDir, 'state')
    fs.mkdirSync(stateRoot, { recursive: true })

    // 1. Cold offline startup of installer CLI
    const instHostOut = execFileSync(
      process.execPath,
      [
        path.join(PLUGIN_HOST_ROOT, 'installer/cli.mjs'),
        '--request-json',
        JSON.stringify({ action: 'host-info', stateRoot }),
      ],
      { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
    )
    const instHost = JSON.parse(instHostOut)
    assert.equal(instHost.ok, true)
    assert.equal(instHost.host.dsh, DSH_UPSTREAM_VERSION)

    const instInvOut = execFileSync(
      process.execPath,
      [
        path.join(PLUGIN_HOST_ROOT, 'installer/cli.mjs'),
        '--request-json',
        JSON.stringify({ action: 'inventory', stateRoot }),
      ],
      { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
    )
    const instInv = JSON.parse(instInvOut)
    assert.equal(instInv.ok, true)
    assert.deepEqual(instInv.state.installations, {})

    // 2. Cold offline startup of market CLI (compatible vs unsupported dsh.client full-frontend)
    const mktHostOut = execFileSync(
      process.execPath,
      [
        path.join(PLUGIN_HOST_ROOT, 'market/cli.mjs'),
        '--request-json',
        JSON.stringify({ action: 'host-info' }),
      ],
      { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
    )
    const mktHost = JSON.parse(mktHostOut)
    assert.equal(mktHost.ok, true)
    assert.equal(mktHost.host.dshVersion, DSH_UPSTREAM_VERSION)

    const mktCompatOut = execFileSync(
      process.execPath,
      [
        path.join(PLUGIN_HOST_ROOT, 'market/cli.mjs'),
        '--request-json',
        JSON.stringify({
          action: 'compatibility',
          manifest: {
            name: 'sample-headless-plugin',
            version: '1.0.0',
            engines: { dsh: '>=0.2.0-alpha.0', node: '>=22.0.0' },
          },
        }),
      ],
      { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
    )
    const mktCompat = JSON.parse(mktCompatOut)
    assert.equal(mktCompat.ok, true)
    assert.equal(mktCompat.compatibility.compatible, true)

    const mktUnsupportedOut = execFileSync(
      process.execPath,
      [
        path.join(PLUGIN_HOST_ROOT, 'market/cli.mjs'),
        '--request-json',
        JSON.stringify({
          action: 'compatibility',
          manifest: {
            name: 'sample-full-frontend-plugin',
            version: '1.0.0',
            engines: { dsh: '>=0.2.0-alpha.0' },
            dsh: { client: { entry: './client.js', platform: 'web' } },
          },
        }),
      ],
      { env: offlineEnv(), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
    )
    const mktUnsupported = JSON.parse(mktUnsupportedOut)
    assert.equal(mktUnsupported.ok, true)
    assert.equal(mktUnsupported.compatibility.compatible, false)
    assert.equal(mktUnsupported.compatibility.status, 'unsupported')

    // 3. Cold offline startup of cordis-host under real macOS Seatbelt (/usr/bin/sandbox-exec) with allowNetwork=false
    const pluginDir = path.join(tmpDir, 'offline-cordis-plugin')
    fs.mkdirSync(pluginDir, { recursive: true })
    const entryPath = path.join(pluginDir, 'index.mjs')
    fs.writeFileSync(
      entryPath,
      [
        "export const name = 'w12-offline-probe';",
        "export const inject = ['tools'];",
        'export function apply(ctx) {',
        '  ctx.tools.register({',
        "    name: 'offline_ping',",
        "    description: 'Offline cold-start probe tool',",
        "    parameters: { type: 'object', properties: { msg: { type: 'string' } }, required: ['msg'] },",
        '    async execute(args) {',
        "      return { ok: true, pong: String(args.msg || '') };",
        '    },',
        '  });',
        '}',
        '',
      ].join('\n'),
      'utf8',
    )

    const host = new CordisHost({
      requireOsIsolation: true,
      pluginRoots: [pluginDir],
      grants: { subprocess: false, network: false, tmpDir },
    })

    let workerPid = null
    try {
      const started = await host.start()
      workerPid = started.pid
      assert.equal(started.isolation.verified, true)
      assert.equal(started.isolation.mode, 'macos_seatbelt')
      assert.ok(Number.isInteger(workerPid) && workerPid > 0)

      const pong = await host.ping()
      assert.equal(pong.pong, true)

      const loaded = await host.loadPlugin({
        pluginId: 'w12.offline-probe',
        version: '1.0.0',
        installationId: 'inst-w12-offline',
        generation: 1,
        entryPath,
      })
      assert.deepEqual(loaded.owned_tools, ['offline_ping'])

      const inv = await host.invokeCapability({
        installationId: 'inst-w12-offline',
        generation: 1,
        rawServerId: 'w12.offline-probe',
        rawToolName: 'offline_ping',
        arguments: { msg: 'cold-offline-ok' },
      })
      assert.equal(inv.status, 'ok')
      assert.equal(inv.transport_ok, true)
      assert.equal(inv.data.result.ok, true)
      assert.equal(inv.data.result.pong, 'cold-offline-ok')

      await host.unloadPlugin({ pluginId: 'w12.offline-probe' })
      assert.deepEqual(host.registeredTools, [])
    } finally {
      await host.shutdown()
    }

    // Verify zero orphan Cordis worker process left behind
    if (workerPid !== null) {
      assert.throws(() => process.kill(workerPid, 0), (err) => err && err.code === 'ESRCH')
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true })
  }
})
