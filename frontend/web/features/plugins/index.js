// V17P-W09: Native Plugin Management Leaf Entrypoint for Existing Capability Center.

export {
  default,
  mountPluginManagementView,
} from './feature.js';

export { renderPluginManagementHTML } from './panel.js';
export { renderPluginModalHTML } from './modals.js';

export {
  CONTRACT_VERSION,
  PACKAGE_STATES,
  RUNTIME_STATES,
  PROJECTION_FLAGS,
  MARKET_STATES,
  SUPPORTED_RUNTIME_KINDS,
  SUPPORTED_SOURCE_KINDS,
  SUPPORTED_GRANT_SCOPES,
  PLUGIN_BADGE_STATES,
  evaluatePluginReadiness,
  projectPluginBadge,
  normalizeCompatibility,
  normalizePluginEntry,
  normalizePluginInventory,
  normalizeMarketDiscovery,
  buildUnifiedCapabilityCatalog,
  redactPluginSecrets,
  containsSecretLiteral,
} from '../../shared/capabilities/plugin-catalog.js';
