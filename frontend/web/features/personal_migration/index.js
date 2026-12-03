// V17M-W02: Personal AI Workspace Migration Embeddable UI Leaf Entrypoint.
// Ready for W08 Capability Center / onboarding mount (`mountPersonalMigrationView(ctx, container)`).

export {
  default,
  MIGRATION_CONTRACT_VERSION,
  MIGRATION_SOURCE_TYPES,
  MIGRATION_STATUSES,
  MIGRATION_SCOPES,
  AUTH_REQUIREMENTS,
  containsMigrationSecret,
  validateSafeCredentialRef,
  renderPersonalMigrationHTML,
  mountPersonalMigrationView,
} from './feature.js';
