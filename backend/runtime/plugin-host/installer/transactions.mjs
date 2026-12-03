/**
 * Serialized per-plugin transactions, idempotency deduplication, state store
 * commits, and inventory readback for V17P-W03.
 *
 * Enforces SEAM-V17P contracts:
 * - Writes ONLY under `<state_root>/plugins/{state.json,packages,staging,active,cache}/`.
 * - ZERO second SQLite DBs.
 * - `validateInstallPlan`, `validatePlanForApply`, `validatePackageTransition`,
 *   `validateStateStoreDocument`, `validateApplyResult`.
 * - Fresh installs ALWAYS commit `package_state = "installed_disabled"`,
 *   `enabled = false`, `runtime_state = "stopped"`; NEVER auto-enable or auto-grant.
 */

import crypto from 'node:crypto'
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import path from 'node:path'

import {
  CONTRACT_VERSION,
  PluginContractError,
  PluginStoreLayout,
  validateApplyResult,
  validateInstallPlan,
  validatePackageTransition,
  validatePlanForApply,
  validatePluginId,
} from '../contracts/index.mjs'
import { withFileLock, writeFileAtomic } from '../vendor/dsh-installer/index.mjs'
import {
  TXN_SCHEMA_VERSION,
  atomicSwitchActivePointer,
  readActivePointerTarget,
  readValidatedStateFile,
  removeActivePointer,
  rollbackTransaction,
  writeValidatedStateFile,
} from './rollback.mjs'
import { materializeAndVerifyStage } from './staging.mjs'

/**
 * Ensure all canonical `<state_root>/plugins/*` directories exist with mode `0o700`.
 */
export async function ensureStoreLayout(stateRoot) {
  const layout = new PluginStoreLayout(stateRoot)
  for (const dir of layout.canonicalDirectories()) {
    await fsp.mkdir(dir, { recursive: true, mode: 0o700 })
  }
  return layout
}

function pluginLockAnchor(layout, pluginId) {
  const hash = crypto.createHash('sha256').update(pluginId).digest('hex').slice(0, 24)
  return layout.stagingEntry(`lock-${hash}`)
}

function idempotencyRecordPath(layout, pluginId, idempotencyKey) {
  const hash = crypto.createHash('sha256').update(`${pluginId}\0${idempotencyKey}`).digest('hex').slice(0, 32)
  return layout.cacheEntry(`idem-${hash}.json`)
}

async function readIdempotencyRecord(layout, pluginId, idempotencyKey) {
  const filePath = idempotencyRecordPath(layout, pluginId, idempotencyKey)
  if (!fs.existsSync(filePath)) return null
  try {
    return JSON.parse(await fsp.readFile(filePath, 'utf8'))
  } catch {
    return null
  }
}

async function writeIdempotencyRecord(layout, pluginId, idempotencyKey, planDigest, applyResult) {
  const filePath = idempotencyRecordPath(layout, pluginId, idempotencyKey)
  await writeFileAtomic(
    filePath,
    `${JSON.stringify({
      schema_version: 'v17p-idempotency-record/1',
      plugin_id: pluginId,
      idempotency_key: idempotencyKey,
      plan_digest: planDigest,
      result: applyResult,
    }, null, 2)}\n`,
    { mode: 0o600, dirMode: 0o700 },
  )
}

async function writeTxnMarker(markerPath, txn) {
  await writeFileAtomic(markerPath, `${JSON.stringify(txn, null, 2)}\n`, { mode: 0o600, dirMode: 0o700 })
}

/**
 * Move staged payload into `<state_root>/plugins/packages/<plugin_id>/<version>`
 * without clobbering any other plugin or version.
 */
async function commitStagedPayloadToPackages(layout, pluginId, version, payloadDir) {
  const targetDir = layout.packageDir(pluginId, version)
  await fsp.mkdir(path.dirname(targetDir), { recursive: true, mode: 0o700 })
  if (fs.existsSync(targetDir)) {
    const backupDir = `${targetDir}.old-${crypto.randomBytes(4).toString('hex')}`
    await fsp.rename(targetDir, backupDir)
    try {
      await fsp.rename(payloadDir, targetDir)
    } catch (error) {
      await fsp.rename(backupDir, targetDir).catch(() => {})
      throw error
    }
    await fsp.rm(backupDir, { recursive: true, force: true }).catch(() => {})
  } else {
    await fsp.rename(payloadDir, targetDir)
  }
  return targetDir
}

/**
 * Apply an approved InstallPlan (`install`, `update`, or `remove`) with:
 * - per-plugin file lock serialization
 * - idempotency deduplication
 * - generation fencing & approval enforcement (`validatePlanForApply`)
 * - crash-recovery transaction journal
 * - atomic active pointer switch & state.json commit
 * - automatic rollback & staging cleanup on any error
 */
export async function applyPlan(rawPlan, options = {}) {
  const stateRoot = options.stateRoot
  if (!stateRoot) {
    throw new PluginContractError('E_BAD_MANIFEST', 'stateRoot is required to apply an InstallPlan', { path: '$.stateRoot' })
  }
  const layout = await ensureStoreLayout(stateRoot)
  const preValidated = validateInstallPlan(rawPlan)
  const pluginId = preValidated.plugin_id

  return withFileLock(
    pluginLockAnchor(layout, pluginId),
    async () => {
      // 1. Check idempotency cache first
      const cachedIdem = await readIdempotencyRecord(layout, pluginId, preValidated.idempotency_key)
      if (cachedIdem) {
        if (cachedIdem.plan_digest !== preValidated.plan_digest) {
          throw new PluginContractError(
            'E_BAD_MANIFEST',
            'Idempotency key was already committed for a different plan_digest',
            { path: '$.idempotency_key' },
          )
        }
        return validateApplyResult(cachedIdem.result)
      }

      // 2. Read authoritative state under lock to check current generation & state
      const nowIso = options.now ?? new Date().toISOString()
      const stateBefore = await withFileLock(layout.stateFile, () => readValidatedStateFile(layout, nowIso))
      const existingRecord = Object.hasOwn(stateBefore.installations, pluginId)
        ? stateBefore.installations[pluginId]
        : null
      const currentGeneration = existingRecord ? existingRecord.generation : 0
      const currentPackageState = existingRecord ? existingRecord.package_state : 'absent'

      // Enforce expected_generation, install_approved, and build_script_approved
      const plan = validatePlanForApply(preValidated, { currentGeneration })

      if (plan.operation === 'install') {
        if (existingRecord && existingRecord.package_state !== 'absent') {
          throw new PluginContractError(
            'E_STALE_GENERATION',
            `Plugin ${pluginId} is already installed at generation ${existingRecord.generation}`,
          )
        }
        validatePackageTransition('absent', 'staged')
      } else if (plan.operation === 'update') {
        if (!existingRecord) {
          throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pluginId} is not installed`)
        }
        validatePackageTransition(currentPackageState, 'staged')
      } else if (plan.operation === 'remove') {
        if (!existingRecord) {
          throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pluginId} is not installed`)
        }
        validatePackageTransition(currentPackageState, 'removing')
      }

      const stageNonce = crypto.randomBytes(8).toString('hex')
      const stageId = `stage-${stageNonce}`
      const stageDir = layout.stagingEntry(stageId)
      const markerPath = layout.stagingEntry(`txn-${stageId}.json`)

      const txn = {
        schema_version: TXN_SCHEMA_VERSION,
        stage_id: stageId,
        plugin_id: pluginId,
        operation: plan.operation,
        plan_id: plan.plan_id,
        plan_digest: plan.plan_digest,
        idempotency_key: plan.idempotency_key,
        expected_generation: currentGeneration,
        target_version: plan.target_version ?? null,
        previous_version: existingRecord?.active_version ?? null,
        previous_package_state: currentPackageState,
        previous_active_target: await readActivePointerTarget(layout, pluginId),
        stage_dir: stageDir,
        marker_path: markerPath,
        phase: 'staging',
        owner_pid: process.pid,
        started_at: nowIso,
      }

      await fsp.mkdir(stageDir, { recursive: true, mode: 0o700 })
      await writeTxnMarker(markerPath, txn)

      let candidateCommittedToPackages = false

      try {
        if (plan.operation === 'remove') {
          if (typeof options.onStagePhase === 'function') {
            await options.onStagePhase('removing', { plan, txn })
          }
          if (options.signal?.aborted) {
            throw new PluginContractError('E_CANCELLED', 'Remove operation cancelled')
          }

          validatePackageTransition('removing', 'absent')
          txn.phase = 'committing'
          await writeTxnMarker(markerPath, txn)

          await removeActivePointer(layout, pluginId)
          const pkgRoot = path.join(layout.packagesDir, pluginId)
          await fsp.rm(pkgRoot, { recursive: true, force: true })

          const newGen = currentGeneration + 1
          await withFileLock(layout.stateFile, async () => {
            const fresh = await readValidatedStateFile(layout, nowIso)
            const nextInstallations = { ...fresh.installations }
            delete nextInstallations[pluginId]
            await writeValidatedStateFile(layout, {
              ...fresh,
              updated_at: nowIso,
              installations: nextInstallations,
            })
          })

          txn.phase = 'committed'
          await writeTxnMarker(markerPath, txn)

          const result = validateApplyResult({
            schema_version: CONTRACT_VERSION,
            plan_id: plan.plan_id,
            operation: 'remove',
            plugin_id: pluginId,
            idempotency_key: plan.idempotency_key,
            applied: true,
            previous_generation: currentGeneration,
            new_generation: newGen,
            package_state: 'absent',
            runtime_state: 'stopped',
            projection_flags: [],
            reconciled_at: nowIso,
          })

          await writeIdempotencyRecord(layout, pluginId, plan.idempotency_key, plan.plan_digest, result)
          await fsp.rm(stageDir, { recursive: true, force: true }).catch(() => {})
          await fsp.rm(markerPath, { force: true }).catch(() => {})
          return result
        }

        // install or update
        const staged = await materializeAndVerifyStage({
          plan,
          descriptor: options.descriptor ?? null,
          stageDir,
          host: options.host ?? null,
          options,
          signal: options.signal,
        })

        txn.phase = 'verifying'
        await writeTxnMarker(markerPath, txn)
        if (options.signal?.aborted) {
          throw new PluginContractError('E_CANCELLED', 'Operation cancelled prior to commit')
        }

        validatePackageTransition('staged', 'installed_disabled')

        txn.phase = 'committing'
        await writeTxnMarker(markerPath, txn)

        if (typeof options.onStagePhase === 'function') {
          await options.onStagePhase('committing', { plan, txn, staged })
        }

        // Move staged payload into canonical packages/<plugin_id>/<version>
        await commitStagedPayloadToPackages(layout, pluginId, plan.target_version, staged.payloadDir)
        candidateCommittedToPackages = true

        if (typeof options.onStagePhase === 'function') {
          await options.onStagePhase('after_package_move', { plan, txn })
        }

        // Atomically switch active/<plugin_id> pointer
        await atomicSwitchActivePointer(layout, pluginId, plan.target_version)

        if (typeof options.onStagePhase === 'function') {
          await options.onStagePhase('after_pointer_switch', { plan, txn })
        }

        // Commit state.json atomically under state file lock
        const newGen = currentGeneration + 1
        // Preserve any existing projection flags (e.g. 'revoked'); NEVER clear revoked flags!
        const preservedFlags = [...(existingRecord?.projection_flags ?? [])]
        const installationId = existingRecord?.installation_id
          ?? `inst-${crypto.createHash('sha256').update(`${pluginId}:${nowIso}`).digest('hex').slice(0, 16)}`
        const rollbackVersion = plan.operation === 'update' ? (existingRecord?.active_version ?? null) : null

        await withFileLock(layout.stateFile, async () => {
          const fresh = await readValidatedStateFile(layout, nowIso)
          const freshGen = fresh.installations[pluginId]?.generation ?? 0
          if (freshGen !== currentGeneration) {
            throw new PluginContractError(
              'E_STALE_GENERATION',
              `Concurrent modification changed generation from ${currentGeneration} to ${freshGen}`,
            )
          }
          const nextRecord = {
            installation_id: installationId,
            plugin_id: pluginId,
            generation: newGen,
            package_state: 'installed_disabled',
            desired_version: plan.target_version,
            active_version: plan.target_version,
            rollback_version: rollbackVersion,
            // Never auto-enable or auto-grant!
            enabled: false,
            source_kind: plan.source_kind,
            source_ref: plan.source_ref,
            projection_flags: preservedFlags,
            installed_at: existingRecord?.installed_at ?? nowIso,
          }
          await writeValidatedStateFile(layout, {
            ...fresh,
            updated_at: nowIso,
            installations: {
              ...fresh.installations,
              [pluginId]: nextRecord,
            },
          })
        })

        txn.phase = 'committed'
        await writeTxnMarker(markerPath, txn)

        const result = validateApplyResult({
          schema_version: CONTRACT_VERSION,
          plan_id: plan.plan_id,
          operation: plan.operation,
          plugin_id: pluginId,
          idempotency_key: plan.idempotency_key,
          applied: true,
          previous_generation: currentGeneration,
          new_generation: newGen,
          package_state: 'installed_disabled',
          runtime_state: 'stopped',
          projection_flags: preservedFlags,
          active_version: plan.target_version,
          ...(rollbackVersion ? { rollback_version: rollbackVersion } : {}),
          reconciled_at: nowIso,
        })

        await writeIdempotencyRecord(layout, pluginId, plan.idempotency_key, plan.plan_digest, result)
        await fsp.rm(stageDir, { recursive: true, force: true }).catch(() => {})
        await fsp.rm(markerPath, { force: true }).catch(() => {})
        return result
      } catch (error) {
        // Automatic rollback of failed attempt; preserve prior good version & pointer
        txn.phase = 'rolling_back'
        await writeTxnMarker(markerPath, txn).catch(() => {})
        await rollbackTransaction({
          layout,
          txn,
          previousRecord: existingRecord,
          cleanupCandidatePackage: candidateCommittedToPackages,
        })

        const contractErr = error instanceof PluginContractError
          ? error
          : new PluginContractError('E_DEP_BUILD_FAILED', error?.message ?? String(error))

        if (options.returnUnappliedResult) {
          return validateApplyResult({
            schema_version: CONTRACT_VERSION,
            plan_id: plan.plan_id,
            operation: plan.operation,
            plugin_id: pluginId,
            idempotency_key: plan.idempotency_key,
            applied: false,
            previous_generation: currentGeneration,
            new_generation: currentGeneration,
            package_state: existingRecord ? existingRecord.package_state : 'absent',
            runtime_state: 'stopped',
            projection_flags: [...(existingRecord?.projection_flags ?? [])],
            ...(existingRecord?.active_version ? { active_version: existingRecord.active_version } : {}),
            ...(existingRecord?.rollback_version ? { rollback_version: existingRecord.rollback_version } : {}),
            error: contractErr.toDict(),
            reconciled_at: new Date().toISOString(),
          })
        }
        throw contractErr
      }
    },
    { signal: options.signal, waitMs: options.lockWaitMs ?? 5_000 },
  )
}

export async function applyInstall(plan, options = {}) {
  const valid = validateInstallPlan(plan)
  if (valid.operation !== 'install') {
    throw new PluginContractError('E_BAD_MANIFEST', `applyInstall requires operation="install", got ${valid.operation}`)
  }
  return applyPlan(valid, options)
}

export async function applyUpdate(plan, options = {}) {
  const valid = validateInstallPlan(plan)
  if (valid.operation !== 'update') {
    throw new PluginContractError('E_BAD_MANIFEST', `applyUpdate requires operation="update", got ${valid.operation}`)
  }
  return applyPlan(valid, options)
}

export async function applyRemove(plan, options = {}) {
  const valid = validateInstallPlan(plan)
  if (valid.operation !== 'remove') {
    throw new PluginContractError('E_BAD_MANIFEST', `applyRemove requires operation="remove", got ${valid.operation}`)
  }
  return applyPlan(valid, options)
}

/**
 * Read canonical package inventory from `<state_root>/plugins/state.json`.
 */
export async function readInventory(stateRoot) {
  const layout = new PluginStoreLayout(stateRoot)
  const doc = await readValidatedStateFile(layout)
  return doc
}

/**
 * Read truthful single-plugin installation status including active pointer and lockfile.
 * Never fabricates `runtime_state = "ready"` from package state.
 */
export async function getPluginStatus(stateRoot, pluginId) {
  const pid = validatePluginId(pluginId, '$.plugin_id')
  const layout = new PluginStoreLayout(stateRoot)
  const doc = await readValidatedStateFile(layout)
  const record = Object.hasOwn(doc.installations, pid) ? doc.installations[pid] : null
  const activeTarget = await readActivePointerTarget(layout, pid)
  let lock = null
  if (record?.active_version) {
    const lockPath = path.join(layout.packageDir(pid, record.active_version), 'install-lock.json')
    if (fs.existsSync(lockPath)) {
      try {
        lock = JSON.parse(await fsp.readFile(lockPath, 'utf8'))
      } catch {
        lock = null
      }
    }
  }
  return {
    plugin_id: pid,
    installed: Boolean(record),
    package_state: record ? record.package_state : 'absent',
    runtime_state: 'stopped',
    record,
    active_pointer_target: activeTarget,
    lock,
  }
}
