/**
 * Harness error base with a stable machine-routable code and chained cause.
 * Adapted from deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96
 * packages/util/error/src/index.ts (MIT License).
 * @module @deepseek-ai/dsh-error
 */

/**
 * Base class for all harness errors. Carries a `code` (stable, programmatic)
 * distinct from the human-readable `message`, and supports `cause` chaining
 * via standard `ErrorOptions`. `name` defaults to the subclass constructor name.
 */
export class HarnessError extends Error {
  /**
   * @param {string} message
   * @param {string} code
   * @param {ErrorOptions} [options]
   */
  constructor(message, code, options) {
    super(message, options)
    this.code = code
    this.name = new.target.name
  }
}
