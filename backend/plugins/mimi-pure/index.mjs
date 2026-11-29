import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
export const MANIFEST_PATH = join(__dirname, "manifest.json");
export const REQUIRED_PERMISSION = "settings:commercial_recommendations:write";

/**
 * Load and validate the minimal-permission Mimi Pure manifest.
 * Guarantees zero network access, telemetry, content access, or secret access.
 */
export function loadManifest(manifestPath = MANIFEST_PATH) {
  const raw = readFileSync(manifestPath, "utf8");
  const manifest = JSON.parse(raw);
  if (!manifest || typeof manifest !== "object") {
    throw new Error("manifest must be a JSON object");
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
    if (typeof this.api.setPureMode === "function") {
      const state = this.api.setPureMode(false, {
        pluginId: this.pluginId,
        source: `plugin:${this.pluginId}`,
        restoreRecommendations: Boolean(restoreRecommendations),
      });
      return {
        pluginId: this.pluginId,
        pureEnabled: false,
        restoreRecommendations: Boolean(restoreRecommendations),
        state,
      };
    }
    if (typeof this.api.setCommercialRecommendations === "function") {
      const state = this.api.setCommercialRecommendations(Boolean(restoreRecommendations), {
        source: `plugin:${this.pluginId}`,
      });
      return {
        pluginId: this.pluginId,
        pureEnabled: false,
        restoreRecommendations: Boolean(restoreRecommendations),
        state,
      };
    }
    throw new TypeError("extensionApi must provide setPureMode or setCommercialRecommendations");
  }

  uninstall({ restoreRecommendations = false } = {}) {
    const result = this.disable({ restoreRecommendations });
    return { ...result, uninstalled: true };
  }

  status() {
    const state = typeof this.api.getStateSnapshot === "function" ? this.api.getStateSnapshot() : {};
    return {
      pluginId: this.pluginId,
      manifestVersion: this.manifest.version,
      permissions: [...this.manifest.permissions],
      pureEnabled: Boolean(state?.pure_mode?.enabled),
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
