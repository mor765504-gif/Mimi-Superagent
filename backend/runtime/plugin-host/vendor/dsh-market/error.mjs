/**
 * Typed `plugin_market` tool and remote failures, standalone without @deepseek-ai/dsh-typert-server.
 * Adapted from @deepseek-ai/dsh-plugin-market/error (packages/boot/plugin-market/src/error.ts)
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 */

export class HarnessError extends Error {
  constructor(message, code, options) {
    super(message, options)
    this.name = 'HarnessError'
    this.code = code
  }
}

export class RemoteError extends HarnessError {
  constructor(code, message, details = {}, options) {
    super(message, code, options)
    this.name = 'RemoteError'
    this.code = code
    this.details = details
  }
}

export const PLUGIN_MARKET_ERROR_CODES = Object.freeze([
  'PLUGIN_MARKET_INDEX_NOT_FOUND',
  'PLUGIN_MARKET_INVALID_INDEX_URL',
  'PLUGIN_MARKET_FETCH_FAILED',
  'PLUGIN_MARKET_INVALID_INDEX',
  'PLUGIN_MARKET_PLUGIN_NOT_FOUND',
  'PLUGIN_MARKET_FAILED',
])

export class PluginMarketError extends HarnessError {
  constructor(message, code, options) {
    super(message, code, options)
    this.name = 'PluginMarketError'
    this.code = code
  }
}

const REMOTE_CODES = Object.freeze({
  'plugin-market/unknown-index': 'PLUGIN_MARKET_INDEX_NOT_FOUND',
  'plugin-market/invalid-index-url': 'PLUGIN_MARKET_INVALID_INDEX_URL',
  'plugin-market/fetch-failed': 'PLUGIN_MARKET_FETCH_FAILED',
  'plugin-market/invalid-index': 'PLUGIN_MARKET_INVALID_INDEX',
})

export function pluginMarketToolError(error) {
  if (error instanceof HarnessError) {
    if (!Object.hasOwn(REMOTE_CODES, error.code)) return error
    return new PluginMarketError(error.message, REMOTE_CODES[error.code], { cause: error })
  }
  const message = error instanceof Error ? error.message : String(error)
  return new PluginMarketError(message, 'PLUGIN_MARKET_FAILED', { cause: error })
}
