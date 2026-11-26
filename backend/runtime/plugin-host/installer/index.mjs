/**
 * Unified V17P-W03 Plugin Package Installer entrypoint.
 *
 * Exports deterministic planning, hardened staging, serialized per-plugin
 * transactions, rollback, cold-restart recovery, and a stateful `PluginInstaller`
 * convenience class.
 */

export {
  getDefaultHostConfig,
  parseAndValidateSourceSpec,
  planInstall,
  planUpdate,
  planRemove,
} from './planner.mjs'

export {
  DEFAULT_COMMAND_TIMEOUT_MS,
  DEFAULT_MAX_ARCHIVE_BYTES,
  DEFAULT_MAX_ENTRY_BYTES,
  DEFAULT_MAX_EXTRACTED_BYTES,
  DEFAULT_MAX_FILES,
  archivePinnedGitCommit,
  computeBufferDigests,
  computeDirectoryDigest,
  copyLocalDirectorySafely,
  extractTarballSafely,
  fetchTarballBounded,
  inspectTarball,
  materializeAndVerifyStage,
  parseTarArchive,
  runExecFileIsolated,
  verifyDigestMatches,
  verifyStagedHostCompatibility,
} from './staging.mjs'

export {
  applyInstall,
  applyPlan,
  applyRemove,
  applyUpdate,
  ensureStoreLayout,
  getPluginStatus,
  readInventory,
} from './transactions.mjs'

export {
  TXN_SCHEMA_VERSION,
  atomicSwitchActivePointer,
  defaultIsPidAlive,
  readActivePointerTarget,
  reconcileColdRestart,
  relativeActiveTarget,
  removeActivePointer,
  rollbackPlugin,
  rollbackTransaction,
} from './rollback.mjs'

export {
  DSH_UPSTREAM_RUNTIME_VERSION,
  FileLockError,
  HarnessError,
  InvalidInstallSpecError,
  LIFECYCLE_SCRIPT_KEYS,
  detectLifecycleScripts,
  parseInstallSpec,
  pinnedGitOrigin,
  scrubbedInstallEnv,
  withFileLock,
  writeFileAtomic,
} from '../vendor/dsh-installer/index.mjs'

import { planInstall, planRemove, planUpdate } from './planner.mjs'
import { reconcileColdRestart, rollbackPlugin } from './rollback.mjs'
import { applyInstall, applyPlan, applyRemove, applyUpdate, getPluginStatus, readInventory } from './transactions.mjs'

/**
 * Convenience class binding a `stateRoot` and host/isolation options across
 * plan/apply/rollback/reconcile calls.
 */
export class PluginInstaller {
  constructor(config = {}) {
    if (!config.stateRoot) {
      throw new Error('PluginInstaller requires stateRoot')
    }
    this.stateRoot = config.stateRoot
    this.host = config.host ?? null
    this.sandboxWrapper = config.sandboxWrapper ?? null
    this.requireSandboxForBuildScripts = Boolean(config.requireSandboxForBuildScripts ?? false)
    this.healthProbe = config.healthProbe ?? null
    this.gitRepoOverrides = config.gitRepoOverrides ?? null
    this.tarballOverrides = config.tarballOverrides ?? null
    this.npmTarballPathMap = config.npmTarballPathMap ?? null
    this.registryFetcher = config.registryFetcher ?? null
    this.dependencyResolver = config.dependencyResolver ?? null
    this.fetchImpl = config.fetchImpl ?? null
    this.lockWaitMs = config.lockWaitMs ?? 5_000
  }

  _opts(overrides = {}) {
    return {
      stateRoot: this.stateRoot,
      ...(this.host ? { host: this.host } : {}),
      ...(this.sandboxWrapper ? { sandboxWrapper: this.sandboxWrapper } : {}),
      requireSandboxForBuildScripts: this.requireSandboxForBuildScripts,
      ...(this.healthProbe ? { healthProbe: this.healthProbe } : {}),
      ...(this.gitRepoOverrides ? { gitRepoOverrides: this.gitRepoOverrides } : {}),
      ...(this.tarballOverrides ? { tarballOverrides: this.tarballOverrides } : {}),
      ...(this.npmTarballPathMap ? { npmTarballPathMap: this.npmTarballPathMap } : {}),
      ...(this.registryFetcher ? { registryFetcher: this.registryFetcher } : {}),
      ...(this.dependencyResolver ? { dependencyResolver: this.dependencyResolver } : {}),
      ...(this.fetchImpl ? { fetchImpl: this.fetchImpl } : {}),
      lockWaitMs: this.lockWaitMs,
      ...overrides,
    }
  }

  planInstall(request, overrides = {}) {
    return planInstall(request, this._opts(overrides))
  }

  planUpdate(request, overrides = {}) {
    return planUpdate(request, this._opts(overrides))
  }

  planRemove(request, overrides = {}) {
    return planRemove(request, this._opts(overrides))
  }

  applyPlan(plan, overrides = {}) {
    return applyPlan(plan, this._opts(overrides))
  }

  applyInstall(plan, overrides = {}) {
    return applyInstall(plan, this._opts(overrides))
  }

  applyUpdate(plan, overrides = {}) {
    return applyUpdate(plan, this._opts(overrides))
  }

  applyRemove(plan, overrides = {}) {
    return applyRemove(plan, this._opts(overrides))
  }

  rollback(request) {
    return rollbackPlugin({ stateRoot: this.stateRoot, ...request })
  }

  reconcile(overrides = {}) {
    return reconcileColdRestart({ stateRoot: this.stateRoot, ...overrides })
  }

  inventory() {
    return readInventory(this.stateRoot)
  }

  status(pluginId) {
    return getPluginStatus(this.stateRoot, pluginId)
  }
}
