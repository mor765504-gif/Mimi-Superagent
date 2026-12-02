import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
export const MANIFEST_PATH = join(__dirname, "manifest.json");
export const REQUIRED_PERMISSION = "settings:commercial_recommendations:write";

/**
 * Load and validate the minimal-permission Mimi Pure manifest.
 * Checks the declared permissions and bundled entrypoints.
 */
export function loadManifest(manifestPath = MANIFEST_PATH) {
  const raw = readFileSync(manifestPath, "utf8");
  const manifest = JSON.parse(raw);
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new Error("manifest must be a JSON object");
  }
  if (manifest.schema_version !== 1) {
    throw new Error("unsupported manifest schema");
  }
  const entrypoints = manifest.entrypoints;
  if (
    manifest.standalone_package !== true ||
    entrypoints?.python !== "mimi_pure.py" ||
    entrypoints?.esm !== "index.mjs" ||
    Object.keys(entrypoints).length !== 2
  ) {
    throw new Error("manifest must use the bundled standalone entrypoints");
  }
  if (typeof manifest.version !== "string" || !manifest.version.trim()) {
    throw new Error("manifest version is required");
  }
  if (manifest.id !== "mimi-pure") {
    throw new Error(`unexpected plugin id: ${manifest.id}`);
  }
  if (manifest.license !== "MIT") {
    throw new Error(`unexpected license: ${manifest.license}`);
  }
  if (
    !Array.isArray(manifest.permissions) ||
    manifest.permissions.length !== 1 ||
    manifest.permissions[0] !== REQUIRED_PERMISSION
  ) {
    throw new Error("manifest audit failed: unexpected permissions");
  }
  for (const flag of ["network_access", "telemetry", "content_access", "secret_access"]) {
    if (manifest[flag] !== false) {
      throw new Error(`manifest audit failed: ${flag} must be false`);
    }
  }
  return manifest;
}

/**
 * Mimi Pure ESM plugin adapter.
 * Uses ONLY the formal extension API (no DOM injection, no source patching, no network calls).
 */
export class MimiPurePlugin {
  constructor(extensionApi, manifestPath = MANIFEST_PATH) {
    if (!extensionApi || typeof extensionApi !== "object") {
      throw new TypeError("extensionApi object is required");
    }
    this.api = extensionApi;
    this.manifest = loadManifest(manifestPath);
    this.pluginId = this.manifest.id;
  }

  enable() {
    if (typeof this.api.setPureMode === "function") {
      const state = this.api.setPureMode(true, {
        pluginId: this.pluginId,
        source: `plugin:${this.pluginId}`,
      });
      return { pluginId: this.pluginId, pureEnabled: true, state };
    }
    if (typeof this.api.setCommercialRecommendations === "function") {
      const state = this.api.setCommercialRecommendations(false, {
        source: `plugin:${this.pluginId}`,
      });
      return { pluginId: this.pluginId, pureEnabled: true, state };
    }
    throw new TypeError("extensionApi must provide setPureMode or setCommercialRecommendations");
  }

  disable({ restoreRecommendations = false } = {}) {
    return this.#deactivate(restoreRecommendations, false);
  }

  uninstall({ restoreRecommendations = false } = {}) {
    const result = this.#deactivate(restoreRecommendations, true);
    return { ...result, uninstalled: true };
  }

  #deactivate(restoreRecommendations, uninstalling) {
    if (typeof restoreRecommendations !== "boolean") {
      throw new TypeError("restoreRecommendations must be a boolean");
    }
    if (typeof this.api.setPureMode === "function") {
      const options = {
        pluginId: this.pluginId,
        source: `plugin:${this.pluginId}`,
        restoreRecommendations,
      };
      let state = this.api.setPureMode(false, uninstalling ? { ...options, installed: false } : options);
      if (uninstalling && state?.pure_mode?.installed === true) {
        if (typeof this.api.setPureInstalled === "function") {
          state = this.api.setPureInstalled(false, { pluginId: options.pluginId, source: options.source });
        }
        if (state?.pure_mode?.installed !== false) {
          throw new Error("host left Mimi Pure installed");
        }
      }
      if (uninstalling && state?.pure_mode?.enabled === true) {
        throw new Error("host left Mimi Pure enabled");
      }
      return {
        pluginId: this.pluginId,
        pureEnabled: false,
        restoreRecommendations,
        state,
      };
    }
    if (typeof this.api.setCommercialRecommendations === "function") {
      const state = this.api.setCommercialRecommendations(restoreRecommendations, {
        source: `plugin:${this.pluginId}`,
      });
      return {
        pluginId: this.pluginId,
        pureEnabled: false,
        restoreRecommendations,
        state,
      };
    }
    throw new TypeError("extensionApi must provide setPureMode or setCommercialRecommendations");
  }

  status() {
    const state = typeof this.api.getStateSnapshot === "function" ? this.api.getStateSnapshot() : {};
    const pureEnabled = Boolean(state?.pure_mode?.enabled);
    const installed = state?.pure_mode?.installed;
    return {
      pluginId: this.pluginId,
      manifestVersion: this.manifest.version,
      permissions: [...this.manifest.permissions],
      installed: typeof installed === "boolean" ? installed : pureEnabled,
      pureEnabled,
      effectiveFlags: state?.effective_flags ?? {},
    };
  }
}

export function createMimiPurePlugin(extensionApi, manifestPath = MANIFEST_PATH) {
  return new MimiPurePlugin(extensionApi, manifestPath);
}

export default {
  MANIFEST_PATH,
  REQUIRED_PERMISSION,
  loadManifest,
  MimiPurePlugin,
  createMimiPurePlugin,
};
