/**
 * Deterministic dry-run planner for V17P-W03: `planInstall`, `planUpdate`, `planRemove`.
 *
 * - Resolves exact npm / git / tarball / local / first_party / remote_mcp source targets.
 * - Computes deterministic SHA-256 & SHA-512 SRI integrity without executing plugin code.
 * - Checks host compatibility (dsh: 0.2.3-alpha.2, node, platform, arch).
 * - Detects lifecycle install/build scripts in package.json.
 * - Produces contract-frozen InstallPlan with canonical `plan_digest` and separate
 *   approval flags (`install_approved`, `build_script_approved`, `grant_approved`).
 */

import crypto from 'node:crypto'
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'

import {
  CONTRACT_VERSION,
  PluginContractError,
  PluginStoreLayout,
  computePlanDigest,
  containsSecretLiteral,
  containsShellInterpolation,
  deepFreeze,
  hasPathTraversal,
  validateInstallPlan,
  validatePluginDescriptor,
  validatePluginId,
  validateSemver,
  validateSourceRef,
  validateStateStoreDocument,
} from '../contracts/index.mjs'
import {
  DSH_UPSTREAM_RUNTIME_VERSION,
  InvalidInstallSpecError,
  detectLifecycleScripts,
  extractDshManifestInfo,
  normalizePackageManifest,
  parseInstallSpec,
  pinnedGitOrigin,
} from '../vendor/dsh-installer/index.mjs'
import {
  archivePinnedGitCommit,
  computeBufferDigests,
  computeDirectoryDigest,
  fetchTarballBounded,
  inspectTarball,
  verifyDigestMatches,
  verifyStagedHostCompatibility,
} from './staging.mjs'

const COMMIT_SHA_RE = /^[0-9a-f]{40}$/

/**
 * Return host compatibility baseline (DSH 0.2.3-alpha.2 + observed Node/platform/arch).
 */
export function getDefaultHostConfig(overrides = {}) {
  const platform = overrides.platform ?? process.platform
  const arch = overrides.arch ?? process.arch
  return Object.freeze({
    dsh: overrides.dsh ?? DSH_UPSTREAM_RUNTIME_VERSION,
    node: overrides.node ?? process.versions.node,
    platform,
    arch,
    platformArch: overrides.platformArch ?? `${platform}-${arch}`,
  })
}

function readCurrentPluginRecord(stateRoot, pluginId) {
  if (!stateRoot) return null
  const layout = new PluginStoreLayout(stateRoot)
  if (!fs.existsSync(layout.stateFile)) return null
  const raw = JSON.parse(fs.readFileSync(layout.stateFile, 'utf8'))
  const doc = validateStateStoreDocument(raw)
  return Object.hasOwn(doc.installations, pluginId) ? doc.installations[pluginId] : null
}

function derivePluginIdFromPackageName(name) {
  const cleaned = String(name ?? '')
    .toLowerCase()
    .replace(/^@/, '')
    .replace(/\//g, '.')
    .replace(/[^a-z0-9._-]+/g, '-')
    .replace(/\.+/g, '.')
    .replace(/^[._-]+|[._-]+$/g, '')
  return validatePluginId(cleaned, '$.plugin_id')
}

function makeDeterministicId(prefix, seedParts) {
  const hash = crypto.createHash('sha256').update(JSON.stringify(seedParts)).digest('hex').slice(0, 16)
  return `${prefix}-${hash}`
}

/**
 * Parse and validate a raw install spec string using vendored DSH `parseInstallSpec`
 * and `pinnedGitOrigin`, enforcing fail-closed security checks (no shell metacharacters,
 * no floating git refs, no embedded credentials, no path traversal).
 */
export function parseAndValidateSourceSpec(rawSpec) {
  if (typeof rawSpec !== 'string' || rawSpec.trim() === '') {
    throw new PluginContractError('E_BAD_MANIFEST', 'Install spec must be a non-empty string', { path: '$.spec' })
  }
  const spec = rawSpec.trim()
  if (containsShellInterpolation(spec)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Install spec contains forbidden shell metacharacters', { path: '$.spec' })
  }
  if (containsSecretLiteral(spec)) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Install spec must not contain embedded secrets or credentials', { path: '$.spec' })
  }
  let parsed
  try {
    parsed = parseInstallSpec(spec)
  } catch (error) {
    if (error instanceof InvalidInstallSpecError) {
      throw new PluginContractError('E_BAD_MANIFEST', error.reason, { path: '$.spec' })
    }
    throw error
  }

  if (parsed.kind === 'git') {
    const origin = pinnedGitOrigin(spec)
    if (!origin) {
      throw new PluginContractError(
        'E_BAD_MANIFEST',
        'Floating git refs are forbidden; git specs must pin a full 40-hex commit SHA',
        { path: '$.spec' },
      )
    }
    const hashIdx = spec.indexOf('#')
    const params = spec.slice(hashIdx + 1).split('&')
    const commit = params.find((p) => !p.startsWith('path:'))?.toLowerCase() ?? ''
    const pathParam = params.find((p) => p.startsWith('path:'))?.slice('path:'.length) ?? null
    if (!COMMIT_SHA_RE.test(commit)) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Git commit must be a lowercase 40-hex SHA', { path: '$.spec' })
    }
    const [repoPath] = origin.split('#')
    const canonicalUrl = `https://${repoPath}`
    return {
      source_kind: 'git',
      source_ref: validateSourceRef({
        kind: 'git',
        url: canonicalUrl,
        commit,
        ...(pathParam ? { path: pathParam.replace(/^\/+|\/+$/g, '') } : {}),
      }),
      origin,
      parsed,
    }
  }

  if (parsed.kind === 'path') {
    if (hasPathTraversal(parsed.path)) {
      throw new PluginContractError('E_BAD_MANIFEST', "Local path must not contain '..' traversal", { path: '$.spec' })
    }
    return { source_kind: 'local', localPath: parsed.path, parsed }
  }

  if (parsed.kind === 'tarball') {
    if (parsed.path) {
      if (hasPathTraversal(parsed.path)) {
        throw new PluginContractError('E_BAD_MANIFEST', "Tarball path must not contain '..' traversal", { path: '$.spec' })
      }
      return { source_kind: 'local', localPath: parsed.path, isTarballFile: true, parsed }
    }
    return { source_kind: 'tarball', tarballUrl: spec, parsed }
  }

  // registry (npm)
  if (parsed.range && parsed.range.trim().startsWith('workspace:')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'workspace: ranges are forbidden', { path: '$.spec' })
  }
  return {
    source_kind: 'npm',
    package_name: parsed.name,
    requested_range: parsed.range ?? null,
    parsed,
  }
}

/**
 * Resolve source metadata, package.json, digest/SRI, lifecycle scripts, and descriptor
 * in dry-run mode (zero execution, zero writes under canonical store).
 */
async function resolveSourceDryRun(request, options = {}) {
  const host = getDefaultHostConfig(options.host ?? request.host ?? {})
  let sourceKind = request.source_kind ?? request.descriptor?.source_kind ?? null
  let inputSourceRef = request.source_ref ?? request.descriptor?.source_ref ?? null
  let parsedSpec = null

  if (request.spec !== undefined && request.spec !== null) {
    parsedSpec = parseAndValidateSourceSpec(request.spec)
    sourceKind = sourceKind ?? parsedSpec.source_kind
    if (!inputSourceRef && parsedSpec.source_ref) {
      inputSourceRef = parsedSpec.source_ref
    }
  }

  if (!sourceKind) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Either source_kind, descriptor, or spec must be provided')
  }

  let packageManifest = null
  let bundledDescriptorRaw = null
  let digests = null
  let hasBindingGyp = false
  let resolvedSourceRef = null
  let resolvedTarballUrl = null

  if (sourceKind === 'local' || sourceKind === 'first_party') {
    const rawPath = inputSourceRef?.path ?? parsedSpec?.localPath ?? request.path ?? null
    if (rawPath) {
      if (hasPathTraversal(rawPath) || containsShellInterpolation(rawPath)) {
        throw new PluginContractError('E_BAD_MANIFEST', 'Local path contains forbidden traversal or shell metacharacters', { path: '$.source_ref.path' })
      }
      const absPath = path.isAbsolute(rawPath)
        ? rawPath
        : path.resolve(options.firstPartyRoot ?? process.cwd(), rawPath)
      const st = await fsp.lstat(absPath).catch(() => null)
      if (!st) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Local source does not exist: ${absPath}`)
      }
      if (st.isFile() && /\.(?:tgz|tar\.gz|tar)$/i.test(absPath)) {
        const tarBuf = await fsp.readFile(absPath)
        const inspected = inspectTarball(tarBuf, options)
        digests = inspected.digests
        packageManifest = inspected.packageManifest
        bundledDescriptorRaw = inspected.pluginDescriptorRaw
        hasBindingGyp = inspected.hasBindingGyp
      } else if (st.isDirectory()) {
        const walked = await computeDirectoryDigest(absPath, options)
        digests = walked.digests
        hasBindingGyp = walked.hasBindingGyp
        const pkgPath = path.join(absPath, 'package.json')
        if (!fs.existsSync(pkgPath)) {
          throw new PluginContractError('E_BAD_MANIFEST', `Local package directory missing package.json: ${absPath}`)
        }
        packageManifest = normalizePackageManifest(JSON.parse(await fsp.readFile(pkgPath, 'utf8')))
        for (const candidate of ['mimi-plugin.json', 'plugin.json']) {
          const p = path.join(absPath, candidate)
          if (fs.existsSync(p)) {
            bundledDescriptorRaw = JSON.parse(await fsp.readFile(p, 'utf8'))
            break
          }
        }
      } else {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Unsupported local source file type: ${absPath}`)
      }
      if (inputSourceRef?.digest) {
        verifyDigestMatches(inputSourceRef.digest, digests, `local source ${absPath}`)
      }
      resolvedSourceRef = validateSourceRef({
        kind: sourceKind,
        path: sourceKind === 'first_party' && !path.isAbsolute(rawPath) ? rawPath : absPath,
        digest: inputSourceRef?.digest ?? digests.sha256,
        ...(inputSourceRef?.lock_digest ? { lock_digest: inputSourceRef.lock_digest } : {}),
      })
    } else if (sourceKind === 'first_party' && request.descriptor) {
      resolvedSourceRef = validateSourceRef(inputSourceRef)
      digests = { sha256: resolvedSourceRef.digest, sri: null }
      packageManifest = {
        name: request.descriptor.plugin_id,
        version: request.descriptor.version,
        ...(request.descriptor.engines_dsh ? { engines: { dsh: request.descriptor.engines_dsh } } : {}),
      }
    } else {
      throw new PluginContractError('E_BAD_MANIFEST', `${sourceKind} source requires path`)
    }
  } else if (sourceKind === 'tarball') {
    const url = inputSourceRef?.url ?? parsedSpec?.tarballUrl ?? request.url
    if (!url) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Tarball source requires URL', { path: '$.source_ref.url' })
    }
    const overridePath = options.tarballOverrides?.[url] ?? options.localTarballPath ?? null
    const tarBuf = overridePath
      ? await fsp.readFile(overridePath)
      : await fetchTarballBounded(url, { ...options, signal: options.signal })
    const inspected = inspectTarball(tarBuf, options)
    digests = inspected.digests
    packageManifest = inspected.packageManifest
    bundledDescriptorRaw = inspected.pluginDescriptorRaw
    hasBindingGyp = inspected.hasBindingGyp
    if (inputSourceRef?.digest) {
      verifyDigestMatches(inputSourceRef.digest, digests, `tarball ${url}`)
    }
    resolvedTarballUrl = url
    resolvedSourceRef = validateSourceRef({
      kind: 'tarball',
      url,
      digest: inputSourceRef?.digest ?? digests.sha256,
      ...(inputSourceRef?.lock_digest ? { lock_digest: inputSourceRef.lock_digest } : {}),
    })
  } else if (sourceKind === 'git') {
    if (!inputSourceRef) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Git source requires source_ref with canonical URL and 40-hex commit')
    }
    // validateSourceRef rejects floating `ref`, non-40-hex `commit`, non-https URL, credentials, traversal
    const validatedGitRef = validateSourceRef(inputSourceRef)
    const gitRemoteOverride = options.gitRepoOverrides?.[validatedGitRef.url] ?? options.localGitRepo ?? null
    const tempScratch = await fsp.mkdtemp(path.join(os.tmpdir(), 'v17p-plan-git-'))
    try {
      const archived = await archivePinnedGitCommit({
        url: validatedGitRef.url,
        commit: validatedGitRef.commit,
        subPath: validatedGitRef.path ?? null,
        scratchDir: tempScratch,
        gitRemoteOverride,
        signal: options.signal,
        timeoutMs: options.commandTimeoutMs,
      })
      const inspected = inspectTarball(archived.tarBuffer, options)
      digests = archived.digests
      packageManifest = inspected.packageManifest
      bundledDescriptorRaw = inspected.pluginDescriptorRaw
      hasBindingGyp = inspected.hasBindingGyp
      if (validatedGitRef.digest) {
        verifyDigestMatches(validatedGitRef.digest, digests, `git commit ${validatedGitRef.commit}`)
      }
      resolvedSourceRef = validateSourceRef({
        kind: 'git',
        url: validatedGitRef.url,
        commit: validatedGitRef.commit,
        ...(validatedGitRef.path ? { path: validatedGitRef.path } : {}),
        digest: validatedGitRef.digest ?? digests.sha256,
        ...(validatedGitRef.lock_digest ? { lock_digest: validatedGitRef.lock_digest } : {}),
      })
    } finally {
      await fsp.rm(tempScratch, { recursive: true, force: true }).catch(() => {})
    }
  } else if (sourceKind === 'npm') {
    const packageName = inputSourceRef?.package_name ?? parsedSpec?.package_name ?? request.package_name
    const registry = inputSourceRef?.registry ?? request.registry ?? 'https://registry.npmjs.org'
    const requestedVersion = request.target_version ?? request.descriptor?.version ?? parsedSpec?.requested_range ?? null
    if (!packageName) {
      throw new PluginContractError('E_BAD_MANIFEST', 'npm source requires package_name', { path: '$.source_ref.package_name' })
    }

    let tarBuf = null
    let metaVersion = requestedVersion
    if (typeof options.registryFetcher === 'function') {
      const fetched = await options.registryFetcher({
        packageName,
        version: requestedVersion,
        registry,
        signal: options.signal,
      })
      if (!fetched) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Package not found in registry: ${packageName}`)
      }
      metaVersion = fetched.version ?? metaVersion
      resolvedTarballUrl = fetched.tarballUrl ?? null
      if (fetched.tarballBuffer) {
        tarBuf = Buffer.isBuffer(fetched.tarballBuffer) ? fetched.tarballBuffer : Buffer.from(fetched.tarballBuffer)
      } else if (fetched.tarballUrl) {
        tarBuf = await fetchTarballBounded(fetched.tarballUrl, { ...options, signal: options.signal })
      } else if (fetched.packageManifest && fetched.digest) {
        packageManifest = normalizePackageManifest(fetched.packageManifest)
        digests = { sha256: fetched.digest, sri: fetched.sri ?? null }
      }
    } else if (options.localTarballPath || (metaVersion && options.npmTarballPathMap?.[`${packageName}@${metaVersion}`])) {
      const p = options.npmTarballPathMap?.[`${packageName}@${metaVersion}`] ?? options.localTarballPath
      tarBuf = await fsp.readFile(p)
    } else {
      const regUrl = `${registry.replace(/\/+$/, '')}/${encodeURIComponent(packageName).replace('%40', '@')}`
      const fetchFn = options.fetchImpl ?? globalThis.fetch
      const resp = await fetchFn(regUrl, { method: 'GET', redirect: 'error', signal: options.signal })
      if (!resp.ok) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `npm registry lookup failed with HTTP ${resp.status}`)
      }
      const doc = await resp.json()
      const chosenVersion = (metaVersion && doc.versions?.[metaVersion])
        ? metaVersion
        : doc['dist-tags']?.latest
      const verDoc = doc.versions?.[chosenVersion]
      if (!verDoc || !verDoc.dist?.tarball) {
        throw new PluginContractError('E_DEP_BUILD_FAILED', `Version ${String(chosenVersion)} not found for ${packageName}`)
      }
      metaVersion = chosenVersion
      resolvedTarballUrl = verDoc.dist.tarball
      tarBuf = await fetchTarballBounded(resolvedTarballUrl, { ...options, signal: options.signal })
    }

    if (tarBuf) {
      const inspected = inspectTarball(tarBuf, options)
      digests = inspected.digests
      packageManifest = inspected.packageManifest
      bundledDescriptorRaw = inspected.pluginDescriptorRaw
      hasBindingGyp = inspected.hasBindingGyp
    }
    if (!packageManifest) {
      throw new PluginContractError('E_BAD_MANIFEST', `npm package ${packageName} is missing package.json`)
    }
    if (inputSourceRef?.digest && digests) {
      verifyDigestMatches(inputSourceRef.digest, digests, `npm ${packageName}@${packageManifest.version}`)
    }
    resolvedSourceRef = validateSourceRef({
      kind: 'npm',
      package_name: packageName,
      registry,
      digest: inputSourceRef?.digest ?? digests.sri ?? digests.sha256,
      ...(inputSourceRef?.lock_digest ? { lock_digest: inputSourceRef.lock_digest } : {}),
    })
  } else if (sourceKind === 'remote_mcp') {
    resolvedSourceRef = validateSourceRef(inputSourceRef)
    packageManifest = {
      name: request.plugin_id ?? request.descriptor?.plugin_id ?? 'remote.mcp',
      version: request.target_version ?? request.descriptor?.version ?? '1.0.0',
    }
    digests = computeBufferDigests(Buffer.from(JSON.stringify(resolvedSourceRef), 'utf8'))
  } else {
    throw new PluginContractError('E_UNSUPPORTED', `Unsupported source_kind ${JSON.stringify(sourceKind)}`)
  }

  if (!packageManifest) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Resolved source is missing package.json')
  }

  const resolvedVersion = validateSemver(
    request.target_version ?? request.descriptor?.version ?? packageManifest.version,
    '$.target_version',
  )
  if (packageManifest.version && packageManifest.version !== resolvedVersion) {
    throw new PluginContractError(
      'E_DEP_BUILD_FAILED',
      `Package manifest version ${packageManifest.version} does not match requested target_version ${resolvedVersion}`,
    )
  }

  const lifecycle = detectLifecycleScripts(packageManifest, { hasBindingGyp })
  const manifestInfo = extractDshManifestInfo(packageManifest)

  // Build or validate canonical PluginDescriptor
  const baseDescriptorRaw = request.descriptor ?? bundledDescriptorRaw ?? {
    schema_version: CONTRACT_VERSION,
    plugin_id: request.plugin_id ?? derivePluginIdFromPackageName(packageManifest.name),
    version: resolvedVersion,
    publisher: request.publisher ?? (typeof packageManifest.author === 'string' ? packageManifest.author : 'third-party'),
    source_kind: sourceKind,
    source_ref: resolvedSourceRef,
    runtime_kind: request.runtime_kind ?? (manifestInfo.bundlePatches.length > 0 ? 'dsh-native' : 'mcp'),
    platforms: request.platforms ?? manifestInfo.bundlePlatforms ?? [host.platform],
    ...(manifestInfo.enginesDsh ? { engines_dsh: manifestInfo.enginesDsh } : {}),
    capabilities: request.capabilities ?? [
      {
        raw_name: `${(request.plugin_id ?? derivePluginIdFromPackageName(packageManifest.name))}.default`,
        kind: 'tool',
        input_schema: { type: 'object' },
      },
    ],
    required_grants: request.required_grants ?? (lifecycle.hasBuildScripts ? ['tool.invoke', 'build.script'] : ['tool.invoke']),
    credential_refs: request.credential_refs ?? [],
  }

  // Merge resolved source_ref into descriptor before validation so digest/commit are pinned
  const descriptorCandidate = {
    ...baseDescriptorRaw,
    schema_version: baseDescriptorRaw.schema_version ?? CONTRACT_VERSION,
    version: resolvedVersion,
    source_kind: sourceKind,
    source_ref: resolvedSourceRef,
    ...(manifestInfo.enginesDsh && !baseDescriptorRaw.engines_dsh ? { engines_dsh: manifestInfo.enginesDsh } : {}),
  }

  const descriptor = validatePluginDescriptor(descriptorCandidate)

  // Host compatibility check (engines.dsh, engines.node, platforms, arch)
  const compatibility = verifyStagedHostCompatibility(packageManifest, descriptor, host)

  // Required grants include `build.script` whenever lifecycle build scripts are detected
  const grantSet = new Set(request.required_grants ?? descriptor.required_grants ?? [])
  if (lifecycle.hasBuildScripts) grantSet.add('build.script')
  const requiredGrants = [...grantSet]

  return {
    descriptor,
    packageManifest,
    resolvedSourceRef,
    resolvedTarballUrl,
    resolvedVersion,
    compatibility,
    lifecycle,
    digests,
    requiredGrants,
    host,
  }
}

/**
 * Deterministic dry-run plan for installing a new plugin (`absent` -> `installed_disabled`).
 */
export async function planInstall(request, options = {}) {
  const resolved = await resolveSourceDryRun(request, options)
  const pluginId = request.plugin_id ? validatePluginId(request.plugin_id, '$.plugin_id') : resolved.descriptor.plugin_id
  if (pluginId !== resolved.descriptor.plugin_id) {
    throw new PluginContractError('E_BAD_MANIFEST', `Requested plugin_id ${pluginId} does not match descriptor plugin_id ${resolved.descriptor.plugin_id}`)
  }

  const stateRoot = options.stateRoot ?? request.stateRoot ?? null
  const existing = readCurrentPluginRecord(stateRoot, pluginId)
  const currentGeneration = existing ? existing.generation : 0
  const expectedGeneration = request.expected_generation ?? 0

  if (existing && existing.package_state !== 'absent') {
    throw new PluginContractError(
      'E_STALE_GENERATION',
      `Plugin ${pluginId} is already installed at generation ${existing.generation}; use planUpdate instead`,
      { path: '$.expected_generation' },
    )
  }
  if (expectedGeneration !== currentGeneration) {
    throw new PluginContractError(
      'E_STALE_GENERATION',
      `Expected generation ${expectedGeneration} does not match current generation ${currentGeneration}`,
      { path: '$.expected_generation' },
    )
  }

  const idempotencyKey = request.idempotency_key ?? makeDeterministicId('idem-install', [
    pluginId,
    resolved.resolvedVersion,
    resolved.resolvedSourceRef,
    expectedGeneration,
  ])
  const planId = request.plan_id ?? makeDeterministicId('plan-install', [
    pluginId,
    resolved.resolvedVersion,
    idempotencyKey,
  ])

  const requiresBuildScript = resolved.lifecycle.hasBuildScripts
  const planDigest = computePlanDigest({
    operation: 'install',
    plugin_id: pluginId,
    target_version: resolved.resolvedVersion,
    source_kind: resolved.descriptor.source_kind,
    source_ref: resolved.resolvedSourceRef,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: requiresBuildScript,
    required_grants: resolved.requiredGrants,
  })

  // Approval flags default to FALSE; install_approved, build_script_approved, grant_approved are strictly separate!
  const plan = validateInstallPlan({
    schema_version: CONTRACT_VERSION,
    plan_id: planId,
    operation: 'install',
    plugin_id: pluginId,
    target_version: resolved.resolvedVersion,
    source_kind: resolved.descriptor.source_kind,
    source_ref: resolved.resolvedSourceRef,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: requiresBuildScript,
    required_grants: resolved.requiredGrants,
    install_approved: Boolean(request.install_approved ?? false),
    build_script_approved: Boolean(request.build_script_approved ?? false),
    grant_approved: Boolean(request.grant_approved ?? false),
    plan_digest: planDigest,
  })

  return deepFreeze({
    plan,
    descriptor: resolved.descriptor,
    resolved: {
      package_name: resolved.packageManifest.name,
      version: resolved.resolvedVersion,
      tarball_url: resolved.resolvedTarballUrl,
      source_ref: resolved.resolvedSourceRef,
    },
    integrity: {
      sha256: resolved.digests?.sha256 ?? null,
      sri: resolved.digests?.sri ?? null,
    },
    compatibility: resolved.compatibility,
    lifecycle_scripts: {
      has_build_scripts: resolved.lifecycle.hasBuildScripts,
      detected_scripts: [...resolved.lifecycle.detectedScripts],
      has_native_binding: resolved.lifecycle.hasNativeBinding,
    },
  })
}

/**
 * Deterministic dry-run plan for updating an installed plugin.
 */
export async function planUpdate(request, options = {}) {
  const resolved = await resolveSourceDryRun(request, options)
  const pluginId = request.plugin_id ? validatePluginId(request.plugin_id, '$.plugin_id') : resolved.descriptor.plugin_id
  const stateRoot = options.stateRoot ?? request.stateRoot ?? null
  const existing = readCurrentPluginRecord(stateRoot, pluginId)

  if (stateRoot && !existing) {
    throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pluginId} is not installed`, { path: '$.plugin_id' })
  }
  const currentGeneration = existing ? existing.generation : (request.expected_generation ?? 0)
  const expectedGeneration = request.expected_generation ?? currentGeneration
  if (expectedGeneration < 1) {
    throw new PluginContractError('E_STALE_GENERATION', 'planUpdate requires an installed plugin with generation >= 1', {
      path: '$.expected_generation',
    })
  }
  if (existing && expectedGeneration !== existing.generation) {
    throw new PluginContractError(
      'E_STALE_GENERATION',
      `Expected generation ${expectedGeneration} does not match current generation ${existing.generation}`,
      { path: '$.expected_generation' },
    )
  }

  const idempotencyKey = request.idempotency_key ?? makeDeterministicId('idem-update', [
    pluginId,
    resolved.resolvedVersion,
    resolved.resolvedSourceRef,
    expectedGeneration,
  ])
  const planId = request.plan_id ?? makeDeterministicId('plan-update', [
    pluginId,
    resolved.resolvedVersion,
    idempotencyKey,
  ])

  const requiresBuildScript = resolved.lifecycle.hasBuildScripts
  const planDigest = computePlanDigest({
    operation: 'update',
    plugin_id: pluginId,
    target_version: resolved.resolvedVersion,
    source_kind: resolved.descriptor.source_kind,
    source_ref: resolved.resolvedSourceRef,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: requiresBuildScript,
    required_grants: resolved.requiredGrants,
  })

  const plan = validateInstallPlan({
    schema_version: CONTRACT_VERSION,
    plan_id: planId,
    operation: 'update',
    plugin_id: pluginId,
    target_version: resolved.resolvedVersion,
    source_kind: resolved.descriptor.source_kind,
    source_ref: resolved.resolvedSourceRef,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: requiresBuildScript,
    required_grants: resolved.requiredGrants,
    install_approved: Boolean(request.install_approved ?? false),
    build_script_approved: Boolean(request.build_script_approved ?? false),
    grant_approved: Boolean(request.grant_approved ?? false),
    plan_digest: planDigest,
  })

  return deepFreeze({
    plan,
    descriptor: resolved.descriptor,
    previous_version: existing?.active_version ?? null,
    resolved: {
      package_name: resolved.packageManifest.name,
      version: resolved.resolvedVersion,
      tarball_url: resolved.resolvedTarballUrl,
      source_ref: resolved.resolvedSourceRef,
    },
    integrity: {
      sha256: resolved.digests?.sha256 ?? null,
      sri: resolved.digests?.sri ?? null,
    },
    compatibility: resolved.compatibility,
    lifecycle_scripts: {
      has_build_scripts: resolved.lifecycle.hasBuildScripts,
      detected_scripts: [...resolved.lifecycle.detectedScripts],
      has_native_binding: resolved.lifecycle.hasNativeBinding,
    },
  })
}

/**
 * Deterministic dry-run plan for removing an installed plugin.
 */
export async function planRemove(request, options = {}) {
  const pluginId = validatePluginId(request.plugin_id, '$.plugin_id')
  const stateRoot = options.stateRoot ?? request.stateRoot ?? null
  const existing = readCurrentPluginRecord(stateRoot, pluginId)
  if (stateRoot && !existing) {
    throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pluginId} is not installed`, { path: '$.plugin_id' })
  }
  const currentGeneration = existing ? existing.generation : (request.expected_generation ?? 0)
  const expectedGeneration = request.expected_generation ?? currentGeneration
  if (expectedGeneration < 1) {
    throw new PluginContractError('E_STALE_GENERATION', 'planRemove requires expected_generation >= 1', {
      path: '$.expected_generation',
    })
  }
  if (existing && expectedGeneration !== existing.generation) {
    throw new PluginContractError(
      'E_STALE_GENERATION',
      `Expected generation ${expectedGeneration} does not match current generation ${existing.generation}`,
      { path: '$.expected_generation' },
    )
  }

  const idempotencyKey = request.idempotency_key ?? makeDeterministicId('idem-remove', [
    pluginId,
    expectedGeneration,
  ])
  const planId = request.plan_id ?? makeDeterministicId('plan-remove', [
    pluginId,
    idempotencyKey,
  ])

  const planDigest = computePlanDigest({
    operation: 'remove',
    plugin_id: pluginId,
    target_version: null,
    source_kind: null,
    source_ref: null,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: false,
    required_grants: [],
  })

  const plan = validateInstallPlan({
    schema_version: CONTRACT_VERSION,
    plan_id: planId,
    operation: 'remove',
    plugin_id: pluginId,
    idempotency_key: idempotencyKey,
    expected_generation: expectedGeneration,
    requires_build_script: false,
    required_grants: [],
    install_approved: Boolean(request.install_approved ?? false),
    build_script_approved: false,
    grant_approved: false,
    plan_digest: planDigest,
  })

  return deepFreeze({
    plan,
    previous_version: existing?.active_version ?? null,
    retains_domain_data: true,
  })
}
