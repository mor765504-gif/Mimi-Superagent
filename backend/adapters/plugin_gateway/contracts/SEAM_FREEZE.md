# SEAM-V17P Contract Freeze (`v17p-plugin-contract/1`)

- **Workstream / Package**: `V17P` / `V17P-W02` (Acceptance Gate `P02`)
- **Contract Version**: `CONTRACT_VERSION = "v17p-plugin-contract/1"`
- **IPC Protocol Version**: `IPC_PROTOCOL_VERSION = "v17p-ipc/1"`
- **MCP Apps Bridge Version**: `MCP_APP_PROTOCOL_VERSION = "v17p-mcp-app/1"`
- **Store Layout Version**: `STORE_SCHEMA_VERSION = "v17p-plugin-store/1"`
- **Mimi Anchors Preserved**:
  - `core/assisthub_core/tools/authority.py` (`HostIdentity(principal, profile, account, task_scope, generation)`)
  - `core/assisthub_core/tools/registry.py` (fixed Core `NAMED_TOOLS` untouched; dynamic plugins routed through Plugin Gateway)
  - `adapters/capability_contracts/models.py` (`capability/v1`, `CapabilityResult`, `HOST_BINDING_FIELDS`, `strip_model_supplied_bindings`)
  - `frontend/web/shared/chat/mimi-ui-events.js` (`mimi-ui/1` SSE frames & secret/hidden-reasoning redaction)
  - `frontend/web/shared/genui/artifacts/mcp-apps-adapter.js` (`ui://`, `text/html;profile=mcp-app`, strict `sandbox="allow-scripts"`)
  - `deploy/mimi_cli/tests/test_public_extract.py` (Core schema v42 untouched; NO second SQLite database)
- **DSH Upstream Alignment**: `deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (`package-manifest`, `plugin-market-index`, `install-spec`, `plugin-compatibility`).

---

## 1. Exported Python & JS/ESM Surface

Both runtimes implement identical fail-closed rules, constants, canonical JSON SHA-256 `plan_digest`, HMAC-SHA256 peer handshake MACs, and validate against the byte-identical shared fixture corpus (`adapters/plugin_gateway/contracts/fixtures.json` and `runtime/plugin-host/contracts/fixtures.json`).

| Domain | Python (`adapters/plugin_gateway/contracts/`) | JS/ESM (`runtime/plugin-host/contracts/`) |
|---|---|---|
| Entrypoint | `__init__.py` (`load_fixtures`, re-exports all) | `index.mjs` (`loadFixtures`, re-exports all) |
| Errors & Redaction | `errors.py`: `CONTRACT_VERSION`, `IPC_PROTOCOL_VERSION`, `MCP_APP_PROTOCOL_VERSION`, `STORE_SCHEMA_VERSION`, `ERROR_TABLE`, `ERROR_CODES`, `PluginContractError`, `make_error_envelope`, `validate_error_envelope`, `sanitize_error_message`, `redact_secrets`, `contains_secret_literal`, `contains_shell_interpolation`, `has_path_traversal` | `errors.mjs`: `CONTRACT_VERSION`, `IPC_PROTOCOL_VERSION`, `MCP_APP_PROTOCOL_VERSION`, `STORE_SCHEMA_VERSION`, `ERROR_TABLE`, `ERROR_CODES`, `PluginContractError`, `makeErrorEnvelope`, `validateErrorEnvelope`, `sanitizeErrorMessage`, `redactSecrets`, `containsSecretLiteral`, `containsShellInterpolation`, `hasPathTraversal` |
| Manifest | `manifest.py`: `SUPPORTED_SOURCE_KINDS`, `SUPPORTED_RUNTIME_KINDS`, `SUPPORTED_PLATFORMS`, `SUPPORTED_CAPABILITY_KINDS`, `SUPPORTED_GRANT_SCOPES`, `SUPPORTED_AUTH_MODES`, `SUPPORTED_HOST_FEATURES`, `COMPATIBILITY_CLASSES`, `SourceRef`, `CapabilityDeclaration`, `CredentialRef`, `UiEntry`, `PluginDescriptor`, `validate_plugin_descriptor`, `validate_plugin_id`, `validate_semver`, `validate_semver_range` | `manifest.mjs`: identical constants + `validateSourceRef`, `validateCapabilityDeclaration`, `validateCredentialRef`, `validateUiEntry`, `validatePluginDescriptor`, `validatePluginId`, `validateSemver`, `validateSemverRange` |
| Lifecycle | `lifecycle.py`: `PACKAGE_STATES`, `RUNTIME_STATES`, `PROJECTION_FLAGS`, `OPERATION_KINDS`, `PACKAGE_TRANSITIONS`, `RUNTIME_TRANSITIONS`, `ReadinessEvidence`, `InstallPlan`, `ApplyResult`, `validate_package_transition`, `validate_runtime_transition`, `evaluate_readiness`, `assert_runtime_state_consistent`, `compute_plan_digest`, `validate_plan_for_apply`, `validate_activation_approval` | `lifecycle.mjs`: identical constants + `validatePackageTransition`, `validateRuntimeTransition`, `validateReadinessEvidence`, `evaluateReadiness`, `assertRuntimeStateConsistent`, `computePlanDigest`, `validateInstallPlan`, `validatePlanForApply`, `validateActivationApproval`, `validateApplyResult` |
| Authority | `authority.py`: `PLUGIN_HOST_BINDING_FIELDS`, `HostIdentityRef`, `PluginCapabilityBinding`, `CapabilityGrant`, `strip_plugin_model_bindings`, `assert_no_model_authority_claims`, `authorize_invocation` | `authority.mjs`: `CAPABILITY_HOST_BINDING_FIELDS`, `PLUGIN_HOST_BINDING_FIELDS`, `stripPluginModelBindings`, `assertNoModelAuthorityClaims`, `validateHostIdentity`, `authorityKeyOf`, `validatePluginCapabilityBinding`, `validateCapabilityGrant`, `authorizeInvocation` |
| Local IPC | `ipc.py`: `MAX_PAYLOAD_BYTES` (1 MiB), `MIN_DEADLINE_MS`, `MAX_DEADLINE_MS`, `ALLOWED_IPC_METHODS`, `FORBIDDEN_PRIVILEGED_PREFIXES`, `IpcRequest`, `IpcResponse`, `validate_ipc_method`, `compute_handshake_mac`, `verify_handshake_mac`, `encode_ipc_frame`, `decode_ipc_frame`, `validate_ipc_message` | `ipc.mjs`: identical constants + `validateIpcMethod`, `computeHandshakeMac`, `verifyHandshakeMac`, `validateIpcRequest`, `validateIpcResponse`, `validateIpcMessage`, `encodeIpcFrame`, `decodeIpcFrame` |
| Events & MCP Apps | `events.py`: `MIMI_UI_CONTRACT`, `PLUGIN_UI_EVENT_TYPES`, `PLUGIN_ACTIVITY_STATUSES`, `HIDDEN_REASONING_KEYS`, `MCP_APP_BRIDGE_METHODS`, `ALLOWED_MCP_APP_SANDBOX_TOKENS`, `FORBIDDEN_MCP_APP_SANDBOX_TOKENS`, `PluginInvocationResult` (`.to_capability_result()`), `PluginUiEvent` (`.to_mimi_ui_frame()`), `McpAppScope`, `McpAppBridgeMessage`, `validate_mcp_app_bridge_message` | `events.mjs`: identical constants + `CAPABILITY_PROTOCOL_VERSION`, `CAPABILITY_STATUSES`, `validatePluginInvocationResult`, `validatePluginUiEvent`, `validateMcpAppBridgeMessage` |
| Store Layout | `store_layout.py`: `PLUGINS_ROOT_DIRNAME`, `STATE_FILENAME`, `CANONICAL_SUBDIRS`, `FORBIDDEN_DB_EXTENSIONS`, `PluginStoreLayout`, `assert_no_second_sqlite_db`, `validate_state_store_document` | `store_layout.mjs`: identical constants + `PluginStoreLayout`, `assertNoSecondSqliteDb`, `validateStateStoreDocument` |

---

## 2. Canonical Error Table (`ERROR_TABLE`)

All error envelopes sanitize secret literals (Bearer tokens, `sk-*`, `ghp_*`, private keys, JWTs, embedded URL credentials) and map deterministically onto JSON-RPC server error codes:

| Code | RPC Code | Retryable | Category |
|---|---:|---|---|
| `E_BAD_MANIFEST` | `-32001` | `false` | `validation` |
| `E_UNSUPPORTED` | `-32002` | `false` | `compatibility` |
| `E_NOT_INSTALLED` | `-32003` | `false` | `lifecycle` |
| `E_STALE_GENERATION` | `-32004` | `false` | `concurrency` |
| `E_GRANT_DENIED` | `-32005` | `false` | `authority` |
| `E_GRANT_REVOKED` | `-32006` | `false` | `authority` |
| `E_AUTH_REQUIRED` | `-32007` | `false` | `auth` |
| `E_AUTH_EXPIRED` | `-32008` | `false` | `auth` |
| `E_DEP_BUILD_FAILED` | `-32009` | `false` | `installer` |
| `E_HEALTH_FAILED` | `-32010` | `true` | `runtime` |
| `E_DEADLINE` | `-32011` | `true` | `timeout` |
| `E_CANCELLED` | `-32012` | `false` | `cancellation` |
| `E_TRANSPORT_FAILURE` | `-32013` | `true` | `transport` |
| `E_UNKNOWN_SIDE_EFFECT` | `-32014` | `false` | `reconciliation` |
| `E_OS_ISOLATION_UNAVAILABLE` | `-32015` | `false` | `isolation` |

---

## 3. Canonical Store Layout

No second SQLite database and no Core schema v42 modification:

```text
<state_root>/plugins/
  state.json              # Authoritative additive JSON store (desired/package state ONLY; never persists runtime READY or secrets)
  packages/<plugin_id>/<version>/
  staging/<stage_id>/
  active/<plugin_id>
  cache/<name>
  domain/<plugin_id>/
```

Any attempt to resolve paths containing `..`, absolute escapes, or `.sqlite`/`.sqlite3`/`.db` extensions fails closed with `E_BAD_MANIFEST`.

---

## 4. Consumer Guarantees for W03–W11

- **W03 (Package Operations)**:
  - Must validate all manifests with `validatePluginDescriptor` / `validate_plugin_descriptor` prior to staging.
  - Must enforce `validatePlanForApply` (`expected_generation` fencing, `install_approved` separate from `build_script_approved`, and `grant_approved` never implied by install).
  - Must commit fresh installs in `package_state="installed_disabled"` and `runtime_state="stopped"`, writing only under `PluginStoreLayout` (`state.json` + `packages/staging/active/cache`).
- **W04 (DSH Cordis Compatibility Host)**:
  - Must authenticate local IPC using `ipc/handshake` HMAC-SHA256 (`computeHandshakeMac` / `verifyHandshakeMac`) over `v17p-ipc/1`, enforce `MAX_PAYLOAD_BYTES` (1 MiB) via `decodeIpcFrame` / `encodeIpcFrame`, honor `deadline_ms` and `ipc/cancel`, and reject non-allowlisted or Core-escalation methods.
  - Must return `E_OS_ISOLATION_UNAVAILABLE` if OS isolation is unavailable rather than running untrusted native code in-process.
- **W05 (MCP Manager)**:
  - Must preserve raw `(raw_provider_id, raw_server_id, raw_tool_name)` separate from `display_alias`; one runtime owner per connection key; no widening of Core `NAMED_TOOLS`.
  - Must never project `runtime_state="ready"` unless `evaluate_readiness` passes with a real health probe and non-empty discovered callable capabilities.
- **W06 (Unified Plugin Gateway)**:
  - Must strip model arguments via `strip_plugin_model_bindings` and assert `assert_no_model_authority_claims` before transport.
  - Must verify every invocation via `authorize_invocation` and translate outputs through `PluginInvocationResult.to_capability_result()` (`capability/v1`) and `PluginUiEvent.to_mimi_ui_frame()` (`mimi-ui/1`).
- **W07 (Authority, Credential Broker & Isolation)**:
  - Maps `HostIdentityRef` directly onto Mimi Core `HostIdentity` (`to_core_host_identity` / `from_core_host_identity`).
  - Revocation sets `grant.revoked=True` and projection flag `"revoked"`, rejecting new calls before transport with `E_GRANT_REVOKED`, and fencing ABA/stale generations with `E_STALE_GENERATION`.
- **W08 (Discovery & Market Index)**:
  - Translates DSH format-1 market entries into `PluginDescriptor` / `InstallPlan` without importing or executing plugin code; rejects floating Git heads, `workspace:` ranges, credentialed URLs, and unknown required runtimes/capabilities (`E_UNSUPPORTED`).
- **W09 (Native Management UI)**:
  - Renders Package State, Observed Runtime State, and Projection Flags (`incompatible`, `revoked`) separately from canonical readback; never renders `READY` from market or `state.json` metadata alone.
- **W10 (Events & MCP Apps Bridge)**:
  - Consumes `PluginUiEvent` frames under `mimi-ui/1` and enforces `validateMcpAppBridgeMessage` / `validate_mcp_app_bridge_message` for `ui/initialize`, `ui/action`, `ui/tool_result`, and `ui/dispose`, scoped strictly to `(server_id, tool_name, session_id, run_id, generation)`, forbidding `allow-same-origin`, direct `tools/call`, host secrets, and post-disposal messages.
- **W11 (Cross-Plugin Verticals: Blueprint & Learning)**:
  - Registers as first-party `mcp` plugins under `PluginDescriptor` (`source_kind="first_party"`), storing domain artifacts strictly under `PluginStoreLayout.domain_dir_for(plugin_id)` with zero shadow scheduler/DB.
