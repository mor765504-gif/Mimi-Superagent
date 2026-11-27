#!/usr/bin/env node
/**
 * Deterministic JSON CLI entry point for AssistHub Plugin Host Market Discovery (V17P-W08).
 * Designed for headless subprocess execution (`stdin=DEVNULL`) from Python Gateway / Capability Center.
 */

import { readFileSync } from 'node:fs'
import process from 'node:process'
import { fileURLToPath } from 'node:url'

import {
  MarketDiscoveryService,
  MarketSourceUrlError,
  UnpinnedInstallTargetError,
  evaluateHostCompatibility,
  getDefaultHostCompatibilityConfig,
  resolveInstallTarget,
  validateAndNormalizeIndexUrl,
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
    const raw = readFileSync(flags['request-file'], 'utf8')
    return JSON.parse(raw)
  }
  if (flags['request-json'] !== undefined) {
    return JSON.parse(flags['request-json'])
  }

  const action = flags.action ?? positionalAction ?? 'discover'
  const options = flags['options-json'] ? JSON.parse(flags['options-json']) : {}
  if (flags['allow-fixture'] === 'true') options.allowFixtureFile = true
  if (flags.refresh === 'true') options.refresh = true
  if (flags['allow-stale'] === 'false') options.allowStale = false
  if (flags['cache-dir']) options.cacheDir = flags['cache-dir']
  if (flags['max-bytes']) options.maxBytes = Number(flags['max-bytes'])
  if (flags['timeout-ms']) options.timeoutMs = Number(flags['timeout-ms'])
  if (flags['host-json']) options.hostConfig = JSON.parse(flags['host-json'])
  if (flags['installed-json']) options.installedState = JSON.parse(flags['installed-json'])

  const query = flags['query-json'] ? JSON.parse(flags['query-json']) : {}
  if (flags.text !== undefined) query.text = flags.text
  if (flags.category !== undefined) query.category = flags.category
  if (flags.offset !== undefined) query.offset = Number(flags.offset)
  if (flags.limit !== undefined) query.limit = Number(flags.limit)

  return {
    action,
    url: flags.url,
    packageName: flags.package ?? flags.name,
    version: flags.version,
    query,
    options,
    manifest: flags['manifest-json'] ? JSON.parse(flags['manifest-json']) : undefined,
    descriptor: flags['descriptor-json'] ? JSON.parse(flags['descriptor-json']) : undefined,
  }
}

export async function executeCliRequest(req) {
  if (typeof req !== 'object' || req === null || Array.isArray(req)) {
    return { ok: false, state: 'malformed', code: 'INVALID_CLI_REQUEST', message: 'CLI request must be a JSON object' }
  }

  const action = req.action
  const options = typeof req.options === 'object' && req.options !== null ? req.options : {}

  switch (action) {
    case 'host-info': {
      const host = getDefaultHostCompatibilityConfig(options.hostConfig ?? req.hostConfig ?? {})
      return { ok: true, state: 'ok', host }
    }

    case 'normalize-url': {
      try {
        const normalized = validateAndNormalizeIndexUrl(req.url, options)
        return { ok: true, state: 'ok', ...normalized }
      } catch (error) {
        if (error instanceof MarketSourceUrlError) {
          return {
            ok: false,
            state: error.state,
            code: error.code,
            reason: error.reason,
            url: error.url,
            message: error.message,
          }
        }
        throw error
      }
    }

    case 'discover': {
      const service = new MarketDiscoveryService(options)
      return await service.discover(req.url, options)
    }

    case 'search': {
      const service = new MarketDiscoveryService(options)
      return await service.search(req.url, req.query ?? {}, options)
    }

    case 'inspect': {
      const service = new MarketDiscoveryService(options)
      return await service.inspectPlugin(req.url, req.packageName, {
        ...options,
        ...(req.version === undefined ? {} : { version: req.version }),
      })
    }

    case 'plan-target': {
      const service = new MarketDiscoveryService(options)
      return await service.planInstallTarget(req.url, req.packageName, {
        ...options,
        ...(req.version === undefined ? {} : { version: req.version }),
      })
    }

    case 'compatibility': {
      const compatibility = evaluateHostCompatibility(
        req.manifest,
        options.hostConfig ?? req.hostConfig ?? {},
        options,
      )
      return {
        ok: true,
        state: compatibility.status === 'compatible' ? 'ok' : compatibility.status,
        compatibility,
      }
    }

    case 'resolve-target': {
      try {
        const target = resolveInstallTarget(req.descriptor)
        return { ok: true, state: 'ok', target }
      } catch (error) {
        if (error instanceof UnpinnedInstallTargetError) {
          return {
            ok: false,
            state: 'malformed',
            code: error.code,
            field: error.field,
            message: error.message,
          }
        }
        throw error
      }
    }

    default:
      return {
        ok: false,
        state: 'unsupported',
        code: 'UNKNOWN_CLI_ACTION',
        message: `Unsupported market CLI action: ${JSON.stringify(action)}`,
      }
  }
}

async function main() {
  try {
    const req = loadRequest(process.argv.slice(2))
    const response = await executeCliRequest(req)
    process.stdout.write(`${JSON.stringify(response)}\n`)
    process.exitCode = 0
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    process.stdout.write(`${JSON.stringify({
      ok: false,
      state: 'malformed',
      code: 'CLI_EXECUTION_ERROR',
      message,
    })}\n`)
    process.exitCode = 1
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  await main()
}
