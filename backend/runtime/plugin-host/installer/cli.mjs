#!/usr/bin/env node
/**
 * Headless JSON CLI entrypoint for V17P-W03 Plugin Package Installer.
 * Designed for subprocess invocation (`stdin=DEVNULL` / `stdin: 'ignore'`) from
 * Python W06 Plugin Gateway and CLI operators.
 */

import { readFileSync } from 'node:fs'
import process from 'node:process'
import { fileURLToPath } from 'node:url'

import { PluginContractError, makeErrorEnvelope } from '../contracts/index.mjs'
import {
  applyInstall,
  applyPlan,
  applyRemove,
  applyUpdate,
  getDefaultHostConfig,
  getPluginStatus,
  planInstall,
  planRemove,
  planUpdate,
  readInventory,
  reconcileColdRestart,
  rollbackPlugin,
} from './index.mjs'

function parseArgv(argv) {
  let action = null
  const flags = {}
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (!arg.startsWith('--')) {
      if (action === null) action = arg
      continue
    }
    const eqIdx = arg.indexOf('=')
    if (eqIdx !== -1) {
      flags[arg.slice(2, eqIdx)] = arg.slice(eqIdx + 1)
    } else {
      const key = arg.slice(2)
      const next = argv[i + 1]
      if (next !== undefined && !next.startsWith('--')) {
        flags[key] = next
        i += 1
      } else {
        flags[key] = 'true'
      }
    }
  }
  return { action, flags }
}

function loadRequest(argv) {
  const { action: positionalAction, flags } = parseArgv(argv)
  if (flags['request-file'] !== undefined) {
    return JSON.parse(readFileSync(flags['request-file'], 'utf8'))
  }
  if (flags['request-json'] !== undefined) {
    return JSON.parse(flags['request-json'])
  }

  const action = flags.action ?? positionalAction
  const options = flags['options-json'] ? JSON.parse(flags['options-json']) : {}
  if (flags['state-root']) options.stateRoot = flags['state-root']
  if (flags['host-json']) options.host = JSON.parse(flags['host-json'])
  if (flags['git-overrides-json']) options.gitRepoOverrides = JSON.parse(flags['git-overrides-json'])
  if (flags['tarball-overrides-json']) options.tarballOverrides = JSON.parse(flags['tarball-overrides-json'])

  return {
    action,
    stateRoot: flags['state-root'] ?? options.stateRoot,
    plugin_id: flags['plugin-id'],
    spec: flags.spec,
    request: flags['plan-request-json'] ? JSON.parse(flags['plan-request-json']) : undefined,
    plan: flags['plan-json'] ? JSON.parse(flags['plan-json']) : undefined,
    expected_generation: flags['expected-generation'] !== undefined ? Number(flags['expected-generation']) : undefined,
    target_version: flags['target-version'],
    idempotency_key: flags['idempotency-key'],
    options,
  }
}

export async function executeCliRequest(req) {
  if (typeof req !== 'object' || req === null || Array.isArray(req)) {
    return {
      ok: false,
      error: makeErrorEnvelope('E_BAD_MANIFEST', 'CLI request must be a JSON object'),
    }
  }

  const action = req.action
  const options = {
    ...(typeof req.options === 'object' && req.options !== null ? req.options : {}),
    ...(req.stateRoot ? { stateRoot: req.stateRoot } : {}),
  }

  try {
    switch (action) {
      case 'host-info': {
        return { ok: true, host: getDefaultHostConfig(options.host ?? req.host ?? {}) }
      }

      case 'plan-install': {
        const planReq = req.request ?? {
          ...(req.plugin_id ? { plugin_id: req.plugin_id } : {}),
          ...(req.spec ? { spec: req.spec } : {}),
          ...(req.source_kind ? { source_kind: req.source_kind } : {}),
          ...(req.source_ref ? { source_ref: req.source_ref } : {}),
          ...(req.descriptor ? { descriptor: req.descriptor } : {}),
          ...(req.target_version ? { target_version: req.target_version } : {}),
          ...(req.expected_generation !== undefined ? { expected_generation: req.expected_generation } : {}),
          ...(req.idempotency_key ? { idempotency_key: req.idempotency_key } : {}),
          ...(req.install_approved !== undefined ? { install_approved: req.install_approved } : {}),
          ...(req.build_script_approved !== undefined ? { build_script_approved: req.build_script_approved } : {}),
          ...(req.grant_approved !== undefined ? { grant_approved: req.grant_approved } : {}),
        }
        const planned = await planInstall(planReq, options)
        return { ok: true, ...planned }
      }

      case 'plan-update': {
        const planReq = req.request ?? {
          ...(req.plugin_id ? { plugin_id: req.plugin_id } : {}),
          ...(req.spec ? { spec: req.spec } : {}),
          ...(req.source_kind ? { source_kind: req.source_kind } : {}),
          ...(req.source_ref ? { source_ref: req.source_ref } : {}),
          ...(req.descriptor ? { descriptor: req.descriptor } : {}),
          ...(req.target_version ? { target_version: req.target_version } : {}),
          ...(req.expected_generation !== undefined ? { expected_generation: req.expected_generation } : {}),
          ...(req.idempotency_key ? { idempotency_key: req.idempotency_key } : {}),
          ...(req.install_approved !== undefined ? { install_approved: req.install_approved } : {}),
          ...(req.build_script_approved !== undefined ? { build_script_approved: req.build_script_approved } : {}),
          ...(req.grant_approved !== undefined ? { grant_approved: req.grant_approved } : {}),
        }
        const planned = await planUpdate(planReq, options)
        return { ok: true, ...planned }
      }

      case 'plan-remove': {
        const planReq = req.request ?? {
          plugin_id: req.plugin_id,
          ...(req.expected_generation !== undefined ? { expected_generation: req.expected_generation } : {}),
          ...(req.idempotency_key ? { idempotency_key: req.idempotency_key } : {}),
          ...(req.install_approved !== undefined ? { install_approved: req.install_approved } : {}),
        }
        const planned = await planRemove(planReq, options)
        return { ok: true, ...planned }
      }

      case 'apply-plan': {
        const result = await applyPlan(req.plan, options)
        return { ok: result.applied, result }
      }

      case 'apply-install': {
        const result = await applyInstall(req.plan, options)
        return { ok: result.applied, result }
      }

      case 'apply-update': {
        const result = await applyUpdate(req.plan, options)
        return { ok: result.applied, result }
      }

      case 'apply-remove': {
        const result = await applyRemove(req.plan, options)
        return { ok: result.applied, result }
      }

      case 'rollback': {
        const result = await rollbackPlugin({
          stateRoot: options.stateRoot,
          pluginId: req.plugin_id,
          expectedGeneration: req.expected_generation,
          idempotencyKey: req.idempotency_key,
          targetVersion: req.target_version,
        })
        return { ok: result.applied, result }
      }

      case 'reconcile': {
        const report = await reconcileColdRestart({ stateRoot: options.stateRoot })
        return { ok: true, report }
      }

      case 'inventory': {
        const state = await readInventory(options.stateRoot)
        return { ok: true, state }
      }

      case 'status': {
        const status = await getPluginStatus(options.stateRoot, req.plugin_id)
        return { ok: true, status }
      }

      default:
        return {
          ok: false,
          error: makeErrorEnvelope('E_UNSUPPORTED', `Unsupported installer CLI action: ${JSON.stringify(action)}`),
        }
    }
  } catch (error) {
    if (error instanceof PluginContractError) {
      return { ok: false, error: error.toDict() }
    }
    return {
      ok: false,
      error: makeErrorEnvelope('E_DEP_BUILD_FAILED', error instanceof Error ? error.message : String(error)),
    }
  }
}

async function main() {
  try {
    const req = loadRequest(process.argv.slice(2))
    const response = await executeCliRequest(req)
    process.stdout.write(`${JSON.stringify(response)}\n`)
    process.exitCode = response.ok ? 0 : 1
  } catch (error) {
    const envelope = error instanceof PluginContractError
      ? error.toDict()
      : makeErrorEnvelope('E_BAD_MANIFEST', error instanceof Error ? error.message : String(error))
    process.stdout.write(`${JSON.stringify({ ok: false, error: envelope })}\n`)
    process.exitCode = 1
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  await main()
}
