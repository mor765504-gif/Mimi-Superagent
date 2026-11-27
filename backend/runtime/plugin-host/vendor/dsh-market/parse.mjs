/**
 * Decoding, JSON parsing, and format validation of a fetched index body.
 * Adapted from @deepseek-ai/dsh-plugin-market (packages/boot/plugin-market/src/parse.ts)
 * at commit 4b399c39a6d1479cd84ca591b4d7c88e24d38a96 (MIT License).
 */

import { MarketIndexError, parseMarketIndex } from './plugin-market-index.mjs'

/**
 * Decode a body as strict UTF-8, parse it as JSON, and validate it as format 1.
 * @param {Uint8Array} body - the complete response body.
 * @param {string} url - the index URL relative icon references resolve against.
 */
export function parseIndexBody(body, url) {
  let text
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(body)
  } catch {
    return { ok: false, path: '$', reason: 'must be UTF-8', message: 'must be UTF-8' }
  }
  let value
  try {
    value = JSON.parse(text)
  } catch (error) {
    const reason = `must be JSON: ${error.message}`
    return { ok: false, path: '$', reason, message: reason }
  }
  try {
    return { ok: true, index: parseMarketIndex(value, url) }
  } catch (error) {
    if (!(error instanceof MarketIndexError)) throw error
    return { ok: false, path: error.path, reason: error.reason, message: error.message }
  }
}
