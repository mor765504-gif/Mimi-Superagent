/**
 * Atomic active pointer management, failed-transaction rollback, explicit
 * operator rollback, and cold-restart crash recovery for V17P-W03.
 *
 * Rollback invariants (per ROLLBACK.md & SEAM-V17P):
 * - Atomically restore exact prior good version & active pointer (or remove
 *   pointer for failed fresh install).
 * - Clean ONLY staging/temp/unreferenced candidate files owned by the failed attempt.
 * - NEVER touch other installed plugins or user `domain/<plugin_id>/` data.
 * - NEVER restore expired or revoked grants (`projection_flags` like `"revoked"` are preserved).
 */

import crypto from 'node:crypto'
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import path from 'node:path'

import {
  CONTRACT_VERSION,
  PluginContractError,
  PluginStoreLayout,
  STORE_SCHEMA_VERSION,
  validateApplyResult,
  validatePluginId,
  validateStateStoreDocument,
} from '../contracts/index.mjs'
import { withFileLock, writeFileAtomic } from '../vendor/dsh-installer/index.mjs'

export const TXN_SCHEMA_VERSION = 'v17p-installer-txn/1'

export function relativeActiveTarget(pluginId, version) {
  return path.posix.join('..', 'packages', pluginId, version)
}

/**
 * Atomically switch `<state_root>/plugins/active/<plugin_id>` symlink to
 * `../packages/<plugin_id>/<version>` via temp sibling + POSIX rename.
 */
export async function atomicSwitchActivePointer(layout, pluginId, version) {
  const activeLink = layout.activePointer(pluginId)
  const targetRel = relativeActiveTarget(pluginId, version)
  await fsp.mkdir(layout.activeDir, { recursive: true, mode: 0o700 })
  const tempLink = path.join(layout.activeDir, `.${pluginId}.${crypto.randomBytes(6).toString('hex')}.tmp`)
  try {
    await fsp.symlink(targetRel, tempLink)
    await fsp.rename(tempLink, activeLink)
  } catch (error) {
    await fsp.rm(tempLink, { force: true }).catch(() => {})
    throw error
  }
  return targetRel
}

/**
 * Remove `<state_root>/plugins/active/<plugin_id>` symlink if present.
 */
export async function removeActivePointer(layout, pluginId) {
  const activeLink = layout.activePointer(pluginId)
  await fsp.rm(activeLink, { force: true }).catch(() => {})
}

/**
 * Read current symlink target of `<state_root>/plugins/active/<plugin_id>`, or `null`.
 */
export async function readActivePointerTarget(layout, pluginId) {
  const activeLink = layout.activePointer(pluginId)
  try {
    const st = await fsp.lstat(activeLink)
    if (!st.isSymbolicLink()) return null
    return await fsp.readlink(activeLink)
  } catch {
    return null
  }
}

export function defaultIsPidAlive(pid) {
  if (!Number.isSafeInteger(pid) || pid <= 0 || pid > 0x7fffffff) return false
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return error?.code === 'EPERM'
  }
}

function emptyStateDoc(nowIso) {
  return {
    schema_version: STORE_SCHEMA_VERSION,
    contract_version: CONTRACT_VERSION,
    updated_at: nowIso,
    installations: {},
  }
}

export async function readValidatedStateFile(layout, nowIso = new Date().toISOString()) {
  if (!fs.existsSync(layout.stateFile)) {
    return emptyStateDoc(nowIso)
  }
  const raw = JSON.parse(await fsp.readFile(layout.stateFile, 'utf8'))
  return validateStateStoreDocument(raw)
}

export async function writeValidatedStateFile(layout, doc) {
  const validated = validateStateStoreDocument(doc)
  await writeFileAtomic(layout.stateFile, `${JSON.stringify(validated, null, 2)}\n`, {
    mode: 0o600,
    dirMode: 0o700,
  })
  return validated
}

/**
 * Roll back an in-flight failed transaction, restoring prior active pointer and
 * cleaning ONLY staging/temp/candidate files owned by this transaction.
 */
export async function rollbackTransaction({
  layout,
  txn,
  previousRecord = null,
  cleanupCandidatePackage = false,
}) {
  const pluginId = txn.plugin_id

  // 1. Restore active pointer to prior good version (or remove for failed fresh install)
  if (previousRecord && previousRecord.active_version) {
    await atomicSwitchActivePointer(layout, pluginId, previousRecord.active_version)
  } else if (txn.previous_version) {
    await atomicSwitchActivePointer(layout, pluginId, txn.previous_version)
  } else {
    await removeActivePointer(layout, pluginId)
  }

  // 2. Clean candidate package version directory ONLY if newly created by this failed attempt
  //    and distinct from prior good active/rollback versions
  if (
    cleanupCandidatePackage
    && txn.target_version
    && txn.target_version !== previousRecord?.active_version
    && txn.target_version !== previousRecord?.rollback_version
    && txn.target_version !== txn.previous_version
  ) {
    const candidatePkgDir = layout.packageDir(pluginId, txn.target_version)
    await fsp.rm(candidatePkgDir, { recursive: true, force: true }).catch(() => {})
  }

  // 3. Clean ONLY owned staging directory and transaction marker
  if (txn.stage_dir && path.resolve(txn.stage_dir).startsWith(path.resolve(layout.stagingDir) + path.sep)) {
    await fsp.rm(txn.stage_dir, { recursive: true, force: true }).catch(() => {})
  }
  if (txn.marker_path && path.resolve(txn.marker_path).startsWith(path.resolve(layout.stagingDir) + path.sep)) {
    await fsp.rm(txn.marker_path, { force: true }).catch(() => {})
  }
}

/**
 * Explicit operator rollback of an installed plugin to its recorded `rollback_version`
 * (or explicit `targetVersion` already verified on disk).
 * Never restores expired/revoked grants (`projection_flags` such as `"revoked"` are preserved).
 */
export async function rollbackPlugin({
  stateRoot,
  pluginId,
  expectedGeneration,
  idempotencyKey = null,
  targetVersion = null,
  now = null,
}) {
  const pid = validatePluginId(pluginId, '$.plugin_id')
  const layout = new PluginStoreLayout(stateRoot)
  await fsp.mkdir(layout.stagingDir, { recursive: true, mode: 0o700 })
  const lockHash = crypto.createHash('sha256').update(pid).digest('hex').slice(0, 24)
  const pluginLockAnchor = layout.stagingEntry(`lock-${lockHash}`)

  return withFileLock(pluginLockAnchor, async () => {
    return withFileLock(layout.stateFile, async () => {
      const nowIso = now ?? new Date().toISOString()
      const stateDoc = await readValidatedStateFile(layout, nowIso)
      const record = stateDoc.installations[pid]
      if (!record) {
        throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pid} is not installed`)
      }
      if (expectedGeneration !== undefined && expectedGeneration !== null && record.generation !== expectedGeneration) {
        throw new PluginContractError(
          'E_STALE_GENERATION',
          `Expected generation ${expectedGeneration} does not match current generation ${record.generation}`,
        )
      }
      const restoreVersion = targetVersion ?? record.rollback_version
      if (!restoreVersion) {
        throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${pid} has no prior rollback_version to restore`)
      }
      const restoreDir = layout.packageDir(pid, restoreVersion)
      if (!fs.existsSync(path.join(restoreDir, 'package.json'))) {
        throw new PluginContractError('E_NOT_INSTALLED', `Rollback target ${pid}@${restoreVersion} is missing on disk`)
      }

      const prevGen = record.generation
      const prevActive = record.active_version
      const newGen = prevGen + 1

      await atomicSwitchActivePointer(layout, pid, restoreVersion)

      // Preserve existing projection_flags (e.g. 'revoked', 'incompatible'); never restore revoked grants!
      const preservedFlags = [...(record.projection_flags ?? [])]
      const updatedRecord = {
        ...record,
        generation: newGen,
        package_state: 'installed_disabled',
        desired_version: restoreVersion,
        active_version: restoreVersion,
        rollback_version: prevActive ?? null,
        enabled: false,
        projection_flags: preservedFlags,
      }
      const nextDoc = {
        ...stateDoc,
        updated_at: nowIso,
        installations: {
          ...stateDoc.installations,
          [pid]: updatedRecord,
        },
      }
      await writeValidatedStateFile(layout, nextDoc)

      const idem = idempotencyKey ?? `idem-rollback-${crypto.createHash('sha256').update(`${pid}:${prevGen}:${restoreVersion}`).digest('hex').slice(0, 16)}`
      return validateApplyResult({
        schema_version: CONTRACT_VERSION,
        plan_id: `plan-rollback-${pid}-${newGen}`,
        operation: 'update',
        plugin_id: pid,
        idempotency_key: idem,
        applied: true,
        previous_generation: prevGen,
        new_generation: newGen,
        package_state: 'installed_disabled',
        runtime_state: 'stopped',
        projection_flags: preservedFlags,
        active_version: restoreVersion,
        ...(prevActive ? { rollback_version: prevActive } : {}),
        reconciled_at: nowIso,
      })
    })
  })
}

/**
 * Cold-restart crash recovery: scan `<state_root>/plugins/staging/` for incomplete
 * transaction markers (`txn-*.json`) left by dead processes, reconcile `active/<plugin_id>`
 * pointers against authoritative `state.json`, and remove orphaned staging artifacts
 * without disturbing live operations, other plugins, or `domain/<plugin_id>/`.
 */
export async function reconcileColdRestart({
  stateRoot,
  isPidAlive = defaultIsPidAlive,
  now = null,
}) {
  const layout = new PluginStoreLayout(stateRoot)
  for (const dir of layout.canonicalDirectories()) {
    await fsp.mkdir(dir, { recursive: true, mode: 0o700 })
  }

  return withFileLock(layout.stateFile, async () => {
    const nowIso = now ?? new Date().toISOString()
    const stateDoc = await readValidatedStateFile(layout, nowIso)
    const recoveredTransactions = []
    const cleanedStagingDirs = []
    const pointerRepairs = []
    const activeInProgress = []
    const liveStageIds = new Set()

    const stagingEntries = await fsp.readdir(layout.stagingDir, { withFileTypes: true }).catch(() => [])

    // 1. Inspect every txn-*.json marker
    for (const entry of stagingEntries) {
      if (!entry.isFile() || !entry.name.startsWith('txn-') || !entry.name.endsWith('.json')) continue
      const markerPath = path.join(layout.stagingDir, entry.name)
      let txn
      try {
        txn = JSON.parse(await fsp.readFile(markerPath, 'utf8'))
      } catch {
        await fsp.rm(markerPath, { force: true }).catch(() => {})
        recoveredTransactions.push({ marker: entry.name, action: 'removed_corrupt_marker' })
        continue
      }

      if (txn?.owner_pid && isPidAlive(txn.owner_pid)) {
        if (txn.stage_id) liveStageIds.add(txn.stage_id)
        activeInProgress.push({
          stage_id: txn.stage_id,
          plugin_id: txn.plugin_id,
          owner_pid: txn.owner_pid,
          phase: txn.phase,
        })
        continue
      }

      const pluginId = txn?.plugin_id
      const record = pluginId && Object.hasOwn(stateDoc.installations, pluginId)
        ? stateDoc.installations[pluginId]
        : null

      const committedInState = Boolean(
        record
        && txn.operation !== 'remove'
        && record.generation === (txn.expected_generation ?? 0) + 1
        && record.active_version === txn.target_version,
      )
      const removedInState = Boolean(!record && txn.operation === 'remove')

      if (committedInState) {
        // State commit succeeded before crash; ensure active pointer matches and remove leftover staging
        await atomicSwitchActivePointer(layout, pluginId, record.active_version)
        if (txn.stage_dir && path.resolve(txn.stage_dir).startsWith(path.resolve(layout.stagingDir) + path.sep)) {
          await fsp.rm(txn.stage_dir, { recursive: true, force: true }).catch(() => {})
          cleanedStagingDirs.push(path.basename(txn.stage_dir))
        }
        await fsp.rm(markerPath, { force: true }).catch(() => {})
        recoveredTransactions.push({
          stage_id: txn.stage_id,
          plugin_id: pluginId,
          operation: txn.operation,
          action: 'finalized_committed_pointer',
          active_version: record.active_version,
        })
      } else if (removedInState) {
        await removeActivePointer(layout, pluginId)
        if (txn.stage_dir && path.resolve(txn.stage_dir).startsWith(path.resolve(layout.stagingDir) + path.sep)) {
          await fsp.rm(txn.stage_dir, { recursive: true, force: true }).catch(() => {})
          cleanedStagingDirs.push(path.basename(txn.stage_dir))
        }
        await fsp.rm(markerPath, { force: true }).catch(() => {})
        recoveredTransactions.push({
          stage_id: txn.stage_id,
          plugin_id: pluginId,
          operation: txn.operation,
          action: 'finalized_removal',
        })
      } else {
        // Crashed before state commit: roll back pointer & clean owned staging + partial candidate pkg
        await rollbackTransaction({
          layout,
          txn: { ...txn, marker_path: markerPath },
          previousRecord: record,
          cleanupCandidatePackage: true,
        })
        if (txn.stage_dir) cleanedStagingDirs.push(path.basename(txn.stage_dir))
        recoveredTransactions.push({
          stage_id: txn.stage_id,
          plugin_id: pluginId,
          operation: txn.operation,
          action: 'rolled_back_incomplete_transaction',
          restored_version: record?.active_version ?? null,
        })
      }
    }

    // 2. Clean orphaned `stage-*` directories not belonging to any live transaction
    const remainingEntries = await fsp.readdir(layout.stagingDir, { withFileTypes: true }).catch(() => [])
    for (const entry of remainingEntries) {
      if (!entry.isDirectory() || !entry.name.startsWith('stage-')) continue
      if (liveStageIds.has(entry.name)) continue
      const fullPath = path.join(layout.stagingDir, entry.name)
      await fsp.rm(fullPath, { recursive: true, force: true }).catch(() => {})
      cleanedStagingDirs.push(entry.name)
    }

    // 3. Reconcile active/<plugin_id> symlinks against authoritative state.json
    for (const [pluginId, record] of Object.entries(stateDoc.installations)) {
      if (record.active_version) {
        const expectedTarget = relativeActiveTarget(pluginId, record.active_version)
        const actualTarget = await readActivePointerTarget(layout, pluginId)
        if (actualTarget !== expectedTarget) {
          await atomicSwitchActivePointer(layout, pluginId, record.active_version)
          pointerRepairs.push({
            plugin_id: pluginId,
            previous_target: actualTarget,
            repaired_target: expectedTarget,
          })
        }
      }
    }

    // Remove stray active pointers for plugins not present in state.json
    const activeEntries = await fsp.readdir(layout.activeDir, { withFileTypes: true }).catch(() => [])
    for (const entry of activeEntries) {
      if (entry.name.startsWith('.')) continue
      if (!Object.hasOwn(stateDoc.installations, entry.name)) {
        await fsp.rm(path.join(layout.activeDir, entry.name), { force: true }).catch(() => {})
        pointerRepairs.push({
          plugin_id: entry.name,
          previous_target: 'orphan',
          repaired_target: null,
        })
      }
    }

    return {
      reconciled_at: nowIso,
      recovered_transactions: recoveredTransactions,
      cleaned_staging_dirs: [...new Set(cleanedStagingDirs)],
      pointer_repairs: pointerRepairs,
      active_in_progress: activeInProgress,
      inventory: stateDoc.installations,
    }
  })
}
