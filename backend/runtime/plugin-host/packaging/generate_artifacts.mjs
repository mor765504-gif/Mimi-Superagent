#!/usr/bin/env node
/**
 * Deterministic Packaging Artifact Generator & Verifier for V17P-W12.
 *
 * Generates and verifies:
 * - runtime/plugin-host/package.json (root @mimi/plugin-host pure-ESM workspace manifest)
 * - runtime/plugin-host/package-lock.json (lockfileVersion 3, zero external runtime npm deps)
 * - runtime/plugin-host/packaging/sbom.cdx.json (CycloneDX 1.5 JSON SBOM with real SHA-256 checksums)
 * - runtime/plugin-host/packaging/COMPATIBILITY_MATRIX.json (honest platform & plugin matrix)
 *
 * Usage:
 *   node runtime/plugin-host/packaging/generate_artifacts.mjs          # write artifacts
 *   node runtime/plugin-host/packaging/generate_artifacts.mjs --check  # verify committed artifacts match disk
 */

import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import { fileURLToPath } from 'node:url'

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url))
const PLUGIN_HOST_ROOT = path.resolve(THIS_DIR, '..')
const REPO_ROOT = path.resolve(PLUGIN_HOST_ROOT, '../..')

export const DSH_UPSTREAM_REPO = 'deepseek-ai/deepseek-harness'
export const DSH_UPSTREAM_COMMIT = '4b399c39a6d1479cd84ca591b4d7c88e24d38a96'
export const DSH_UPSTREAM_VERSION = '0.2.3-alpha.2'
export const TARGET_NODE_ENGINE = '>=26.13.1'
export const VERIFIED_NODE_VERSION = 'v26.13.1'
export const DETERMINISTIC_TIMESTAMP = '2026-11-27T00:00:00Z'

const WORKSPACES = ['cordis-host', 'installer', 'market']
const VENDOR_GROUPS = ['dsh-cordis', 'dsh-installer', 'dsh-market']

const SBOM_PLUGIN_HOST_SUBDIRS = ['contracts', 'cordis-host', 'installer', 'market', 'vendor']
const SBOM_GATEWAY_REL = 'adapters/plugin_gateway'

function sha256Buffer(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex')
}

function sha256File(absPath) {
  return sha256Buffer(fs.readFileSync(absPath))
}

function sha256Sri(buf) {
  return `sha256-${crypto.createHash('sha256').update(buf).digest('base64')}`
}

function toPosix(relPath) {
  return relPath.split(path.sep).join('/')
}

function walkRuntimeFiles(baseAbsDir, repoRelPrefix, { excludeDirs = new Set(['tests', '__pycache__', 'node_modules', '.git']) } = {}) {
  const results = []
  function walk(dirAbs, relPrefix) {
    const entries = fs.readdirSync(dirAbs, { withFileTypes: true })
      .sort((a, b) => a.name.localeCompare(b.name))
    for (const ent of entries) {
      if (ent.name.startsWith('.') || excludeDirs.has(ent.name)) continue
      const full = path.join(dirAbs, ent.name)
      const rel = relPrefix ? `${relPrefix}/${ent.name}` : ent.name
      if (ent.isDirectory()) {
        walk(full, rel)
      } else if (ent.isFile()) {
        if (ent.name.endsWith('.pyc') || ent.name.endsWith('.pyo')) continue
        results.push({
          relPath: rel,
          absPath: full,
          bytes: fs.statSync(full).size,
          sha256: sha256File(full),
        })
      }
    }
  }
  walk(baseAbsDir, repoRelPrefix)
  results.sort((a, b) => a.relPath.localeCompare(b.relPath))
  return results
}

function computeTreeDigest(fileEntries, stripPrefix = '') {
  const hash = crypto.createHash('sha256')
  const sorted = [...fileEntries].sort((a, b) => a.relPath.localeCompare(b.relPath))
  for (const entry of sorted) {
    const key = stripPrefix && entry.relPath.startsWith(stripPrefix)
      ? entry.relPath.slice(stripPrefix.length)
      : entry.relPath
    hash.update(`${key}:${entry.sha256}\n`)
  }
  return hash.digest('hex')
}

function deterministicUuidFromHex(hexStr) {
  const h = crypto.createHash('sha256').update(`mimi-sbom-v17p-w12:${hexStr}`).digest('hex')
  return `urn:uuid:${h.slice(0, 8)}-${h.slice(8, 12)}-5${h.slice(13, 16)}-8${h.slice(17, 20)}-${h.slice(20, 32)}`
}

function readJsonFile(absPath) {
  return JSON.parse(fs.readFileSync(absPath, 'utf8'))
}

function loadVendorProvenanceMap() {
  const map = {}
  for (const group of VENDOR_GROUPS) {
    const provPath = path.join(PLUGIN_HOST_ROOT, 'vendor', group, 'UPSTREAM_PROVENANCE.json')
    map[group] = readJsonFile(provPath)
  }
  return map
}

export function collectRuntimeInventory() {
  const pluginHostFilesByGroup = {}
  const allPluginHostFiles = []
  for (const sub of SBOM_PLUGIN_HOST_SUBDIRS) {
    const absSub = path.join(PLUGIN_HOST_ROOT, sub)
    const files = walkRuntimeFiles(absSub, `runtime/plugin-host/${sub}`)
    pluginHostFilesByGroup[sub] = files
    allPluginHostFiles.push(...files)
  }
  allPluginHostFiles.sort((a, b) => a.relPath.localeCompare(b.relPath))

  const gatewayAbs = path.join(REPO_ROOT, SBOM_GATEWAY_REL)
  const gatewayFiles = walkRuntimeFiles(gatewayAbs, SBOM_GATEWAY_REL)

  const vendorFilesByGroup = {}
  for (const group of VENDOR_GROUPS) {
    const prefix = `runtime/plugin-host/vendor/${group}/`
    vendorFilesByGroup[group] = pluginHostFilesByGroup.vendor.filter((f) => f.relPath.startsWith(prefix))
  }

  return {
    pluginHostFilesByGroup,
    allPluginHostFiles,
    gatewayFiles,
    vendorFilesByGroup,
  }
}

export function buildRootPackageJson(inventory) {
  const workspaceMeta = {}
  for (const ws of WORKSPACES) {
    const wsPkgPath = path.join(PLUGIN_HOST_ROOT, ws, 'package.json')
    const wsPkg = readJsonFile(wsPkgPath)
    const wsFiles = inventory.pluginHostFilesByGroup[ws]
    workspaceMeta[ws] = {
      name: wsPkg.name,
      version: wsPkg.version,
      packageSha256: sha256File(wsPkgPath),
      treeSha256: computeTreeDigest(wsFiles, `runtime/plugin-host/${ws}/`),
      fileCount: wsFiles.length,
    }
  }

  const vendorClosures = {}
  for (const group of VENDOR_GROUPS) {
    const files = inventory.vendorFilesByGroup[group]
    const provPath = path.join(PLUGIN_HOST_ROOT, 'vendor', group, 'UPSTREAM_PROVENANCE.json')
    vendorClosures[group] = {
      upstreamCommit: DSH_UPSTREAM_COMMIT,
      upstreamVersion: DSH_UPSTREAM_VERSION,
      license: 'MIT',
      provenanceSha256: sha256File(provPath),
      treeSha256: computeTreeDigest(files, `runtime/plugin-host/vendor/${group}/`),
      fileCount: files.length,
    }
  }

  const contractsTreeSha256 = computeTreeDigest(
    inventory.pluginHostFilesByGroup.contracts,
    'runtime/plugin-host/contracts/',
  )
  const workspaceClosureSha256 = computeTreeDigest(
    inventory.allPluginHostFiles,
    'runtime/plugin-host/',
  )

  return {
    name: '@mimi/plugin-host',
    version: '0.1.0',
    private: true,
    type: 'module',
    license: 'MIT',
    description: 'Standalone pure-ESM plugin runtime host for Mimi (Cordis compatibility host, staged package installer, format-1 market client, and frozen v17p/1 contracts with zero external runtime npm dependencies).',
    engines: {
      node: TARGET_NODE_ENGINE,
    },
    workspaces: [...WORKSPACES],
    exports: {
      './contracts': './contracts/index.mjs',
      './cordis-host': './cordis-host/host.mjs',
      './installer': './installer/index.mjs',
      './installer/cli': './installer/cli.mjs',
      './market': './market/index.mjs',
      './market/cli': './market/cli.mjs',
      './vendor/dsh-cordis': './vendor/dsh-cordis/index.mjs',
      './vendor/dsh-installer': './vendor/dsh-installer/index.mjs',
      './vendor/dsh-market': './vendor/dsh-market/index.mjs',
    },
    scripts: {
      'generate:packaging': 'node ./packaging/generate_artifacts.mjs',
      'verify:packaging': 'node ./packaging/generate_artifacts.mjs --check',
      'test:packaging': 'node --test ./tests/test_w12_packaging.mjs',
      test: 'node --test ./tests/test_w*.mjs',
    },
    dependencies: {},
    devDependencies: {},
    optionalDependencies: {},
    mimiPackaging: {
      schemaVersion: 'v17p-w12-package-manifest/1',
      closureMode: 'zero-external-runtime-npm-precompiled-esm',
      closureTiersSatisfied: [
        'tier0_core_host',
        'tier1_market_and_compat',
        'tier2_yaml_and_search',
      ],
      externalRuntimeNpmDependencyCount: 0,
      nodeModulesRequired: false,
      verifiedTargetNode: '26.13.1',
      dshUpstreamPin: {
        repository: DSH_UPSTREAM_REPO,
        commit: DSH_UPSTREAM_COMMIT,
        version: DSH_UPSTREAM_VERSION,
        license: 'MIT',
      },
      contractsTreeSha256,
      workspaceClosureSha256,
      workspaces: workspaceMeta,
      vendorClosures,
    },
  }
}

export function buildPackageLockJson(rootPackageObj, rootPackageText, inventory) {
  const rootPkgBuf = Buffer.from(rootPackageText, 'utf8')
  const rootPackageSha256 = sha256Buffer(rootPkgBuf)
  const packages = {
    '': {
      name: rootPackageObj.name,
      version: rootPackageObj.version,
      license: rootPackageObj.license,
      workspaces: [...WORKSPACES],
      dependencies: {},
      devDependencies: {},
      optionalDependencies: {},
      engines: {
        node: TARGET_NODE_ENGINE,
      },
    },
  }

  const workspaceIntegrity = {}
  for (const ws of WORKSPACES) {
    const wsPkgPath = path.join(PLUGIN_HOST_ROOT, ws, 'package.json')
    const wsPkgBuf = fs.readFileSync(wsPkgPath)
    const wsPkg = JSON.parse(wsPkgBuf.toString('utf8'))
    const wsFiles = inventory.pluginHostFilesByGroup[ws]
    const treeSha = computeTreeDigest(wsFiles, `runtime/plugin-host/${ws}/`)
    const pkgSha = sha256Buffer(wsPkgBuf)

    packages[ws] = {
      name: wsPkg.name,
      version: wsPkg.version,
      ...(wsPkg.license ? { license: wsPkg.license } : { license: 'MIT' }),
      dependencies: {},
      ...(wsPkg.engines ? { engines: wsPkg.engines } : { engines: { node: TARGET_NODE_ENGINE } }),
      integrity: sha256Sri(wsPkgBuf),
      packageSha256: pkgSha,
    }
    packages[`node_modules/${wsPkg.name}`] = {
      resolved: ws,
      link: true,
    }
    workspaceIntegrity[ws] = {
      name: wsPkg.name,
      version: wsPkg.version,
      packageSha256: pkgSha,
      treeSha256: treeSha,
    }
  }

  const vendorIntegrity = {}
  for (const group of VENDOR_GROUPS) {
    const files = inventory.vendorFilesByGroup[group]
    const provPath = path.join(PLUGIN_HOST_ROOT, 'vendor', group, 'UPSTREAM_PROVENANCE.json')
    vendorIntegrity[group] = {
      upstreamCommit: DSH_UPSTREAM_COMMIT,
      upstreamVersion: DSH_UPSTREAM_VERSION,
      provenanceSha256: sha256File(provPath),
      treeSha256: computeTreeDigest(files, `runtime/plugin-host/vendor/${group}/`),
    }
  }

  return {
    name: rootPackageObj.name,
    version: rootPackageObj.version,
    lockfileVersion: 3,
    requires: true,
    packages,
    mimiIntegrity: {
      schemaVersion: 'v17p-w12-lockfile-integrity/1',
      packageSha256: rootPackageSha256,
      packageIntegrity: sha256Sri(rootPkgBuf),
      contractsTreeSha256: rootPackageObj.mimiPackaging.contractsTreeSha256,
      workspaceClosureSha256: rootPackageObj.mimiPackaging.workspaceClosureSha256,
      externalRuntimeNpmDependencyCount: 0,
      nodeModulesRequired: false,
      targetNodeEngine: TARGET_NODE_ENGINE,
      dshUpstreamPin: {
        repository: DSH_UPSTREAM_REPO,
        commit: DSH_UPSTREAM_COMMIT,
        version: DSH_UPSTREAM_VERSION,
        license: 'MIT',
      },
      workspaces: workspaceIntegrity,
      vendorClosures: vendorIntegrity,
    },
  }
}

function resolveFileMetadata(entry, provenanceMap) {
  const rel = entry.relPath
  if (rel.startsWith('runtime/plugin-host/vendor/')) {
    const parts = rel.split('/')
    const group = parts[3]
    const localName = parts.slice(4).join('/')
    const prov = provenanceMap[group]
    const extractedMatches = (prov?.extractedModules ?? []).filter((m) => m.vendoredPath === localName)

    let version = DSH_UPSTREAM_VERSION
    let upstreamPath = null
    let upstreamOrigin = `https://github.com/${DSH_UPSTREAM_REPO}@${DSH_UPSTREAM_COMMIT}`
    let upstreamPackage = null

    if (extractedMatches.length > 0) {
      upstreamPath = extractedMatches.map((m) => m.upstreamPath).join(',')
      if (extractedMatches[0].version) version = extractedMatches[0].version
      if (extractedMatches[0].upstreamOrigin) upstreamOrigin = extractedMatches[0].upstreamOrigin
      if (extractedMatches[0].name) upstreamPackage = extractedMatches[0].name
    } else if (localName === 'LICENSE') {
      upstreamPath = group === 'dsh-cordis' ? 'vendor/cordis/LICENSE' : 'LICENSE'
    }

    const purlSubpath = upstreamPath
      ? `#${encodeURI(upstreamPath.split(',')[0])}`
      : `#${encodeURI(rel)}`

    const properties = [
      { name: 'mimi:path', value: rel },
      { name: 'mimi:group', value: `vendor/${group}` },
      { name: 'mimi:bytes', value: String(entry.bytes) },
      { name: 'mimi:upstream_repo', value: DSH_UPSTREAM_REPO },
      { name: 'mimi:upstream_commit', value: DSH_UPSTREAM_COMMIT },
      { name: 'mimi:upstream_origin', value: upstreamOrigin },
    ]
    if (upstreamPath) properties.push({ name: 'mimi:upstream_path', value: upstreamPath })
    if (upstreamPackage) properties.push({ name: 'mimi:upstream_package', value: upstreamPackage })

    return {
      group: `vendor/${group}`,
      parentRef: `pkg:vendor/${group}`,
      version,
      purl: `pkg:github/${DSH_UPSTREAM_REPO}@${DSH_UPSTREAM_COMMIT}${purlSubpath}`,
      licenses: [{ license: { id: 'MIT' } }],
      externalReferences: [
        {
          type: 'vcs',
          url: `https://github.com/${DSH_UPSTREAM_REPO}/commit/${DSH_UPSTREAM_COMMIT}`,
        },
      ],
      properties,
    }
  }

  if (rel.startsWith('runtime/plugin-host/')) {
    const group = rel.split('/')[2]
    return {
      group,
      parentRef: `pkg:workspace/${group}`,
      version: '0.1.0',
      purl: `pkg:generic/mimi-plugin-host@0.1.0#${encodeURI(rel)}`,
      licenses: [{ license: { id: 'MIT' } }],
      properties: [
        { name: 'mimi:path', value: rel },
        { name: 'mimi:group', value: group },
        { name: 'mimi:bytes', value: String(entry.bytes) },
      ],
    }
  }

  // adapters/plugin_gateway/*
  return {
    group: 'plugin_gateway',
    parentRef: 'pkg:adapter/plugin_gateway',
    version: '0.1.0',
    purl: `pkg:generic/mimi-plugin-gateway@0.1.0#${encodeURI(rel)}`,
    licenses: [{ license: { name: 'Mimi First-Party' } }],
    properties: [
      { name: 'mimi:path', value: rel },
      { name: 'mimi:group', value: 'plugin_gateway' },
      { name: 'mimi:bytes', value: String(entry.bytes) },
    ],
  }
}

export function buildSbom(inventory) {
  const provenanceMap = loadVendorProvenanceMap()
  const allFiles = [...inventory.allPluginHostFiles, ...inventory.gatewayFiles]
    .sort((a, b) => a.relPath.localeCompare(b.relPath))
  const combinedClosureDigest = computeTreeDigest(allFiles)
  const workspaceClosureSha256 = computeTreeDigest(inventory.allPluginHostFiles, 'runtime/plugin-host/')
  const gatewayTreeSha256 = computeTreeDigest(inventory.gatewayFiles, `${SBOM_GATEWAY_REL}/`)

  const logicalComponents = [
    {
      type: 'library',
      'bom-ref': 'pkg:workspace/contracts',
      name: '@mimi/plugin-host-contracts',
      version: '0.1.0',
      purl: 'pkg:generic/mimi-plugin-host-contracts@0.1.0',
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.pluginHostFilesByGroup.contracts, 'runtime/plugin-host/contracts/') }],
      properties: [{ name: 'mimi:path', value: 'runtime/plugin-host/contracts' }],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:workspace/cordis-host',
      name: '@mimi/cordis-host',
      version: '0.1.0',
      purl: 'pkg:npm/%40mimi/cordis-host@0.1.0',
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.pluginHostFilesByGroup['cordis-host'], 'runtime/plugin-host/cordis-host/') }],
      properties: [{ name: 'mimi:path', value: 'runtime/plugin-host/cordis-host' }],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:workspace/installer',
      name: '@assisthub/plugin-host-installer',
      version: '0.1.0',
      purl: 'pkg:npm/%40assisthub/plugin-host-installer@0.1.0',
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.pluginHostFilesByGroup.installer, 'runtime/plugin-host/installer/') }],
      properties: [{ name: 'mimi:path', value: 'runtime/plugin-host/installer' }],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:workspace/market',
      name: '@assisthub/plugin-host-market',
      version: '0.1.0',
      purl: 'pkg:npm/%40assisthub/plugin-host-market@0.1.0',
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.pluginHostFilesByGroup.market, 'runtime/plugin-host/market/') }],
      properties: [{ name: 'mimi:path', value: 'runtime/plugin-host/market' }],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:vendor/dsh-cordis',
      name: '@deepseek-ai/cordis-bundle',
      version: '4.2.0-alpha.1',
      purl: `pkg:github/${DSH_UPSTREAM_REPO}@${DSH_UPSTREAM_COMMIT}#vendor/cordis`,
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.vendorFilesByGroup['dsh-cordis'], 'runtime/plugin-host/vendor/dsh-cordis/') }],
      externalReferences: [
        { type: 'vcs', url: `https://github.com/${DSH_UPSTREAM_REPO}/commit/${DSH_UPSTREAM_COMMIT}` },
      ],
      properties: [
        { name: 'mimi:path', value: 'runtime/plugin-host/vendor/dsh-cordis' },
        { name: 'mimi:upstream_commit', value: DSH_UPSTREAM_COMMIT },
        { name: 'mimi:upstream_version', value: DSH_UPSTREAM_VERSION },
      ],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:vendor/dsh-installer',
      name: '@deepseek-ai/dsh-installer-extract',
      version: DSH_UPSTREAM_VERSION,
      purl: `pkg:github/${DSH_UPSTREAM_REPO}@${DSH_UPSTREAM_COMMIT}#packages/boot/plugin-manager`,
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.vendorFilesByGroup['dsh-installer'], 'runtime/plugin-host/vendor/dsh-installer/') }],
      externalReferences: [
        { type: 'vcs', url: `https://github.com/${DSH_UPSTREAM_REPO}/commit/${DSH_UPSTREAM_COMMIT}` },
      ],
      properties: [
        { name: 'mimi:path', value: 'runtime/plugin-host/vendor/dsh-installer' },
        { name: 'mimi:upstream_commit', value: DSH_UPSTREAM_COMMIT },
        { name: 'mimi:upstream_version', value: DSH_UPSTREAM_VERSION },
      ],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:vendor/dsh-market',
      name: '@deepseek-ai/dsh-market-extract',
      version: DSH_UPSTREAM_VERSION,
      purl: `pkg:github/${DSH_UPSTREAM_REPO}@${DSH_UPSTREAM_COMMIT}#packages/util/plugin-market-index`,
      licenses: [{ license: { id: 'MIT' } }],
      hashes: [{ alg: 'SHA-256', content: computeTreeDigest(inventory.vendorFilesByGroup['dsh-market'], 'runtime/plugin-host/vendor/dsh-market/') }],
      externalReferences: [
        { type: 'vcs', url: `https://github.com/${DSH_UPSTREAM_REPO}/commit/${DSH_UPSTREAM_COMMIT}` },
      ],
      properties: [
        { name: 'mimi:path', value: 'runtime/plugin-host/vendor/dsh-market' },
        { name: 'mimi:upstream_commit', value: DSH_UPSTREAM_COMMIT },
        { name: 'mimi:upstream_version', value: DSH_UPSTREAM_VERSION },
      ],
    },
    {
      type: 'library',
      'bom-ref': 'pkg:adapter/plugin_gateway',
      name: 'mimi-plugin-gateway',
      version: '0.1.0',
      purl: 'pkg:generic/mimi-plugin-gateway@0.1.0',
      licenses: [{ license: { name: 'Mimi First-Party' } }],
      hashes: [{ alg: 'SHA-256', content: gatewayTreeSha256 }],
      properties: [{ name: 'mimi:path', value: SBOM_GATEWAY_REL }],
    },
  ]

  const childrenByParent = new Map()
  for (const comp of logicalComponents) {
    childrenByParent.set(comp['bom-ref'], [])
  }

  const fileComponents = []
  for (const entry of allFiles) {
    const meta = resolveFileMetadata(entry, provenanceMap)
    const bomRef = `file:${entry.relPath}`
    const comp = {
      type: 'file',
      'bom-ref': bomRef,
      name: entry.relPath,
      version: meta.version,
      purl: meta.purl,
      licenses: meta.licenses,
      hashes: [{ alg: 'SHA-256', content: entry.sha256 }],
      ...(meta.externalReferences ? { externalReferences: meta.externalReferences } : {}),
      properties: meta.properties,
    }
    fileComponents.push(comp)
    childrenByParent.get(meta.parentRef)?.push(bomRef)
  }

  const dependencies = [
    {
      ref: 'pkg:root/mimi-plugin-ecosystem',
      dependsOn: logicalComponents.map((c) => c['bom-ref']),
    },
    {
      ref: 'pkg:workspace/cordis-host',
      dependsOn: ['pkg:workspace/contracts', 'pkg:vendor/dsh-cordis', ...childrenByParent.get('pkg:workspace/cordis-host')],
    },
    {
      ref: 'pkg:workspace/installer',
      dependsOn: ['pkg:workspace/contracts', 'pkg:vendor/dsh-installer', ...childrenByParent.get('pkg:workspace/installer')],
    },
    {
      ref: 'pkg:workspace/market',
      dependsOn: ['pkg:vendor/dsh-market', ...childrenByParent.get('pkg:workspace/market')],
    },
    {
      ref: 'pkg:workspace/contracts',
      dependsOn: [...childrenByParent.get('pkg:workspace/contracts')],
    },
    {
      ref: 'pkg:vendor/dsh-cordis',
      dependsOn: [...childrenByParent.get('pkg:vendor/dsh-cordis')],
    },
    {
      ref: 'pkg:vendor/dsh-installer',
      dependsOn: [...childrenByParent.get('pkg:vendor/dsh-installer')],
    },
    {
      ref: 'pkg:vendor/dsh-market',
      dependsOn: [...childrenByParent.get('pkg:vendor/dsh-market')],
    },
    {
      ref: 'pkg:adapter/plugin_gateway',
      dependsOn: ['pkg:workspace/cordis-host', 'pkg:workspace/installer', 'pkg:workspace/market', ...childrenByParent.get('pkg:adapter/plugin_gateway')],
    },
  ]

  return {
    $schema: 'http://cyclonedx.org/schema/bom-1.5.schema.json',
    bomFormat: 'CycloneDX',
    specVersion: '1.5',
    serialNumber: deterministicUuidFromHex(combinedClosureDigest),
    version: 1,
    metadata: {
      timestamp: DETERMINISTIC_TIMESTAMP,
      tools: {
        components: [
          {
            type: 'application',
            name: '@mimi/plugin-host-packaging-generator',
            version: '0.1.0',
          },
        ],
      },
      component: {
        type: 'application',
        'bom-ref': 'pkg:root/mimi-plugin-ecosystem',
        name: '@mimi/plugin-host',
        version: '0.1.0',
        purl: 'pkg:npm/%40mimi/plugin-host@0.1.0',
        licenses: [{ license: { id: 'MIT' } }],
        hashes: [{ alg: 'SHA-256', content: combinedClosureDigest }],
        properties: [
          { name: 'mimi:dsh_upstream_repo', value: DSH_UPSTREAM_REPO },
          { name: 'mimi:dsh_upstream_commit', value: DSH_UPSTREAM_COMMIT },
          { name: 'mimi:dsh_upstream_version', value: DSH_UPSTREAM_VERSION },
          { name: 'mimi:plugin_host_closure_sha256', value: workspaceClosureSha256 },
          { name: 'mimi:plugin_gateway_tree_sha256', value: gatewayTreeSha256 },
          { name: 'mimi:covered_file_count', value: String(allFiles.length) },
          { name: 'mimi:external_runtime_npm_dependencies', value: '0' },
        ],
      },
    },
    components: [...logicalComponents, ...fileComponents],
    dependencies,
  }
}

export function buildCompatibilityMatrix() {
  return {
    schema_version: 'v17p-w12-compatibility-matrix/1',
    generated_at: DETERMINISTIC_TIMESTAMP,
    workstream: 'V17P-W12',
    acceptance_gates: ['P01', 'P19', 'P20'],
    dsh_compatibility_target: {
      repository: DSH_UPSTREAM_REPO,
      commit: DSH_UPSTREAM_COMMIT,
      version: DSH_UPSTREAM_VERSION,
      license: 'MIT',
    },
    runtime_requirements: {
      node_engine: TARGET_NODE_ENGINE,
      verified_node_version: VERIFIED_NODE_VERSION,
      python_requirement: '>=3.12',
      verified_python_version: '3.12.16',
      external_runtime_npm_dependencies: 0,
      node_modules_required: false,
    },
    platforms: [
      {
        platform_id: 'darwin-arm64',
        os: 'macOS',
        os_version: '27.2',
        os_build: '26B123',
        kernel: 'Darwin 27.2.0',
        arch: 'arm64',
        role: 'verified_release_platform',
        node_version: VERIFIED_NODE_VERSION,
        python_version: '3.12.16',
        os_isolation: {
          backend: 'macos-seatbelt',
          binary: '/usr/bin/sandbox-exec',
          verified: true,
          status: 'sandbox-exec_verified',
        },
        status: 'PASS',
        supported_runtime_kinds: ['mcp', 'dsh-native', 'hermes-native', 'external-agent'],
        notes: 'Verified live on macOS 27.2 arm64 with Node v26.13.1, Python 3.12.16, and /usr/bin/sandbox-exec deny-by-default SBPL OS isolation.',
      },
      {
        platform_id: 'linux-x64',
        os: 'Linux',
        os_version: null,
        arch: 'x64',
        role: 'intended_server_platform',
        node_version: null,
        python_version: null,
        os_isolation: {
          backend: 'none_verified',
          binary: null,
          verified: false,
          status: 'not_verified_fails_closed',
        },
        status: 'NOT_RUN',
        reason: 'linux_server_host_or_container_unavailable',
        supported_runtime_kinds: [],
        native_cordis_policy: 'fail_closed_E_OS_ISOLATION_UNAVAILABLE',
        notes: 'Intended server platform; NOT verified on Linux because no Linux server host or container was available. Native third-party Cordis plugins and package build scripts fail closed with E_OS_ISOLATION_UNAVAILABLE until a Linux OS sandbox backend is verified on Linux.',
      },
      {
        platform_id: 'linux-arm64',
        os: 'Linux',
        os_version: null,
        arch: 'arm64',
        role: 'intended_server_platform',
        node_version: null,
        python_version: null,
        os_isolation: {
          backend: 'none_verified',
          binary: null,
          verified: false,
          status: 'not_verified_fails_closed',
        },
        status: 'NOT_RUN',
        reason: 'linux_server_host_or_container_unavailable',
        supported_runtime_kinds: [],
        native_cordis_policy: 'fail_closed_E_OS_ISOLATION_UNAVAILABLE',
        notes: 'Intended server platform; NOT verified on Linux because no Linux server host or container was available. Native third-party Cordis plugins and package build scripts fail closed with E_OS_ISOLATION_UNAVAILABLE until a Linux OS sandbox backend is verified on Linux.',
      },
      {
        platform_id: 'win32-x64',
        os: 'Windows',
        os_version: null,
        arch: 'x64',
        role: 'unsupported',
        node_version: null,
        python_version: null,
        os_isolation: {
          backend: 'none',
          binary: null,
          verified: false,
          status: 'unsupported_fails_closed',
        },
        status: 'UNSUPPORTED',
        reason: 'windows_host_out_of_scope_p1',
        supported_runtime_kinds: [],
        native_cordis_policy: 'fail_closed_E_OS_ISOLATION_UNAVAILABLE',
        notes: 'Windows host execution is out of scope for V17P P0 and fails closed.',
      },
    ],
    tested_plugins: [
      {
        id: 'dsh-test-autofix@0.1.3',
        package_name: 'dsh-test-autofix',
        version: '0.1.3',
        compatibility_class: 'tested_native_cordis',
        runtime_kind: 'dsh-native',
        license: 'MIT',
        repository: 'https://github.com/1250589385/DSH-Test-Autofix',
        tarball_sha256: '7973c41f8d2c8d8031d7b313c8a92f94a5996735998e27ee5ad487a0309bb4c8',
        required_ctx_services: ['tools'],
        optional_ctx_services: ['subprocess'],
        registered_tools: ['run_tests'],
        status: 'PASS',
        verified_platforms: ['darwin-arm64'],
        notes: 'Verified in isolated W04 Node/Cordis host under macOS Seatbelt (/usr/bin/sandbox-exec) and W06 UnifiedPluginGateway; graceful refusal when subprocess grant is absent; clean unload/reload.',
      },
      {
        id: 'qiushi-dsh-evidence-audit@0.1.0',
        package_name: 'qiushi-dsh-evidence-audit',
        version: '0.1.0',
        compatibility_class: 'tested_native_cordis',
        runtime_kind: 'dsh-native',
        license: 'MIT',
        repository: 'https://github.com/030611/qiushi-dsh-evidence-audit',
        tarball_sha256: '2faf1b1cdd60437b54b43097464ae5062804f58865d5666c0593027c8beee0cb',
        required_ctx_services: ['cordis_core_events', 'logger'],
        optional_ctx_services: [],
        registered_tools: [],
        status: 'AUDITED',
        verified_platforms: ['darwin-arm64'],
        notes: 'Audited in W01 (PINNED_SAMPLES.json, LICENSE_AUDIT.json) as secondary Cordis lifecycle observer plugin using @deepseek-ai/schemastery, ctx.on("tools/result"), and ctx.effect(); pinned MIT tarball digest recorded.',
      },
      {
        id: '@modelcontextprotocol/server-basic-vanillajs@2.1.0',
        package_name: '@modelcontextprotocol/server-basic-vanillajs',
        version: '2.1.0',
        compatibility_class: 'mcp_app',
        runtime_kind: 'mcp',
        license: 'MIT',
        repository: 'https://github.com/modelcontextprotocol/ext-apps',
        pinned_commit: '87bcdc8cb626d214917f7485595169d1540db61d',
        resource_uri: 'ui://get-time/mcp-app.html',
        resource_mime_type: 'text/html;profile=mcp-app',
        registered_tools: ['get-time'],
        status: 'PASS',
        verified_platforms: ['darwin-arm64'],
        notes: 'Verified confined MCP Apps bidirectional broker (ui/initialize -> ui/action -> tools/call get-time -> ui/tool_result -> ui/dispose) without allow-same-origin; forged and revoked bridge calls fail closed.',
      },
      {
        id: 'blueprint-local-git',
        plugin_id: 'mimi.vertical.blueprint',
        version: '1.0.0',
        compatibility_class: 'first_party_mcp',
        runtime_kind: 'mcp',
        license: 'MIT',
        registered_tools: [
          'blueprint_inspect_repos',
          'blueprint_diff_inventory',
          'blueprint_generate_spec',
          'blueprint_resume_job',
        ],
        status: 'PASS',
        verified_platforms: ['darwin-arm64'],
        notes: 'First-party stdio MCP Blueprint P0 vertical verified on two local Git repos with interrupt/restart resume and zero duplicate stage execution (P16, P18).',
      },
      {
        id: 'learning-source-tutor',
        plugin_id: 'mimi.vertical.learning',
        version: '1.0.0',
        compatibility_class: 'first_party_mcp',
        runtime_kind: 'mcp',
        license: 'MIT',
        registered_tools: [
          'learning_create_outline',
          'learning_build_lesson',
          'learning_record_read',
          'learning_assess_answer',
          'learning_resume_session',
        ],
        status: 'PASS',
        verified_platforms: ['darwin-arm64'],
        notes: 'First-party stdio MCP Learning P0 vertical verified with source-linked citations, read-vs-mastered separation, and durable resume (P17).',
      },
    ],
    unsupported_plugin_classes: [
      {
        id: 'dsh-agent-and-llm-plugins',
        compatibility_class: 'unsupported_host_service',
        requested_services: ['ctx.agent', 'ctx.agents', 'ctx.llm'],
        policy: 'fail_closed',
        error_code: 'E_UNSUPPORTED',
        rationale: 'Mimi Hermes + MGRS + Core remain sole agent loop and model router; DSH agent-loop services are explicitly excluded.',
      },
      {
        id: 'dsh-ui-and-full-frontend-plugins',
        compatibility_class: 'unsupported_host_service',
        requested_services: ['ctx.ui', 'dsh.client', '@deepseek-ai/dsh-client-ui-*'],
        policy: 'fail_closed',
        error_code: 'E_UNSUPPORTED',
        rationale: 'mimi-ui/1 and Mimi Capability Center remain sole UI authority; arbitrary DSH React/Electron frontend extensions fail closed.',
      },
      {
        id: 'dsh-sessions-storage-settings-hmr-plugins',
        compatibility_class: 'unsupported_host_service',
        requested_services: ['ctx.sessions', 'ctx.sessionQuery', 'ctx.storage', 'ctx.settings', 'ctx.configEditor', 'ctx.hmr'],
        policy: 'fail_closed',
        error_code: 'E_UNSUPPORTED',
        rationale: 'Mimi Core owns canonical state and explicit generation-fenced lifecycle; DSH YAML config mutation, HMR watchers, and shadow DBs are unsupported.',
      },
      {
        id: 'dsh-typert-webserver-raw-credentials-plugins',
        compatibility_class: 'unsupported_host_service',
        requested_services: ['ctx.connection', 'ctx.webserver', 'ctx.typert', 'ctx.credentials'],
        policy: 'fail_closed',
        error_code: 'E_UNSUPPORTED',
        rationale: 'Typert RPC and raw credential stores are excluded; Mimi W07 CredentialBroker keeps raw secrets outside third-party plugin processes.',
      },
    ],
    market_index_pins: [
      {
        id: 'dsh-plugin-catalog@2026.1126.27880',
        format: 1,
        license: 'CC0-1.0',
        pinned_url: 'https://cdn.jsdelivr.net/npm/dsh-plugin-catalog@2026.1126.27880/index.json',
        index_sha256: '6ef15cd8cc52d0256c4e69d7aeff765d2bf21f937bedd7fd5b9d5d80cceaac72',
        observed_plugin_count: 6974,
      },
    ],
  }
}

export function generateAllArtifacts({ checkOnly = false } = {}) {
  const inventory = collectRuntimeInventory()
  const rootPkg = buildRootPackageJson(inventory)
  const rootPkgText = `${JSON.stringify(rootPkg, null, 2)}\n`
  const lockObj = buildPackageLockJson(rootPkg, rootPkgText, inventory)
  const lockText = `${JSON.stringify(lockObj, null, 2)}\n`
  const sbomObj = buildSbom(inventory)
  const sbomText = `${JSON.stringify(sbomObj, null, 2)}\n`
  const matrixObj = buildCompatibilityMatrix()
  const matrixText = `${JSON.stringify(matrixObj, null, 2)}\n`

  const outputs = [
    { rel: 'runtime/plugin-host/package.json', abs: path.join(PLUGIN_HOST_ROOT, 'package.json'), text: rootPkgText },
    { rel: 'runtime/plugin-host/package-lock.json', abs: path.join(PLUGIN_HOST_ROOT, 'package-lock.json'), text: lockText },
    { rel: 'runtime/plugin-host/packaging/sbom.cdx.json', abs: path.join(THIS_DIR, 'sbom.cdx.json'), text: sbomText },
    { rel: 'runtime/plugin-host/packaging/COMPATIBILITY_MATRIX.json', abs: path.join(THIS_DIR, 'COMPATIBILITY_MATRIX.json'), text: matrixText },
  ]

  const mismatches = []
  for (const out of outputs) {
    if (checkOnly) {
      if (!fs.existsSync(out.abs)) {
        mismatches.push({ path: out.rel, reason: 'missing' })
      } else {
        const current = fs.readFileSync(out.abs, 'utf8')
        if (current !== out.text) {
          mismatches.push({ path: out.rel, reason: 'content_mismatch' })
        }
      }
    } else {
      fs.mkdirSync(path.dirname(out.abs), { recursive: true })
      fs.writeFileSync(out.abs, out.text, 'utf8')
    }
  }

  return {
    ok: mismatches.length === 0,
    checkOnly,
    coveredPluginHostFiles: inventory.allPluginHostFiles.length,
    coveredGatewayFiles: inventory.gatewayFiles.length,
    totalSbomFileComponents: inventory.allPluginHostFiles.length + inventory.gatewayFiles.length,
    workspaceClosureSha256: rootPkg.mimiPackaging.workspaceClosureSha256,
    packageSha256: lockObj.mimiIntegrity.packageSha256,
    mismatches,
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const checkOnly = process.argv.includes('--check')
  const summary = generateAllArtifacts({ checkOnly })
  process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`)
  if (!summary.ok) {
    process.exitCode = 1
  }
}
