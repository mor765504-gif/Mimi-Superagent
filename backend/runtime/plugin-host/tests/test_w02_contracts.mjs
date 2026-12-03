// Cross-runtime contract tests for V17P-W02 (SEAM-V17P, JS/ESM, node --test)
// Verifies full parity with Python contracts and compatibility with frontend mimi-ui-events.js.

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  ALLOWED_IPC_METHODS,
  CANONICAL_SUBDIRS,
  CAPABILITY_HOST_BINDING_FIELDS,
  CAPABILITY_STATUSES,
  CONTRACT_VERSION,
  ERROR_CODES,
  ERROR_TABLE,
  FIXTURES_PATH,
  IPC_PROTOCOL_VERSION,
  MAX_PAYLOAD_BYTES,
  MCP_APP_BRIDGE_METHODS,
  MCP_APP_PROTOCOL_VERSION,
  MIMI_UI_CONTRACT,
  PACKAGE_STATES,
  PLUGIN_HOST_BINDING_FIELDS,
  PROJECTION_FLAGS,
  PluginContractError,
  PluginStoreLayout,
  RUNTIME_STATES,
  STORE_SCHEMA_VERSION,
  assertNoModelAuthorityClaims,
  assertNoSecondSqliteDb,
  assertRuntimeStateConsistent,
  authorityKeyOf,
  authorizeInvocation,
  computeHandshakeMac,
  decodeIpcFrame,
  encodeIpcFrame,
  evaluateReadiness,
  loadFixtures,
  makeErrorEnvelope,
  sanitizeErrorMessage,
  stripPluginModelBindings,
  validateActivationApproval,
  validateApplyResult,
  validateCapabilityGrant,
  validateErrorEnvelope,
  validateInstallPlan,
  validateIpcMessage,
  validateIpcRequest,
  validateIpcResponse,
  validateMcpAppBridgeMessage,
  validatePackageTransition,
  validatePlanForApply,
  validatePluginCapabilityBinding,
  validatePluginDescriptor,
  validatePluginInvocationResult,
  validatePluginUiEvent,
  validateRuntimeTransition,
  validateStateStoreDocument,
  verifyHandshakeMac,
} from '../contracts/index.mjs';

import { translateMimiUiEvent } from '../../../frontend/web/shared/chat/mimi-ui-events.js';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const PY_FIXTURES_PATH = path.join(REPO_ROOT, 'adapters/plugin_gateway/contracts/fixtures.json');

const fixtures = loadFixtures();

function clone(obj) {
  return JSON.parse(JSON.stringify(obj));
}

function assertContractError(fn, expectedCode) {
  assert.throws(
    fn,
    (err) => err instanceof PluginContractError && err.code === expectedCode,
    `Expected PluginContractError(${expectedCode})`,
  );
}

test('frozen versions and byte-identical cross-runtime fixtures.json', () => {
  assert.equal(CONTRACT_VERSION, 'v17p-plugin-contract/1');
  assert.equal(IPC_PROTOCOL_VERSION, 'v17p-ipc/1');
  assert.equal(MCP_APP_PROTOCOL_VERSION, 'v17p-mcp-app/1');
  assert.equal(STORE_SCHEMA_VERSION, 'v17p-plugin-store/1');
  assert.equal(MIMI_UI_CONTRACT, 'mimi-ui/1');

  assert.equal(fs.lstatSync(FIXTURES_PATH).isSymbolicLink(), false);
  assert.equal(fs.lstatSync(PY_FIXTURES_PATH).isSymbolicLink(), false);
  assert.deepEqual(fs.readFileSync(FIXTURES_PATH), fs.readFileSync(PY_FIXTURES_PATH));
});

test('canonical 15-code error table and secret redaction', () => {
  const expected = new Set([
    'E_BAD_MANIFEST',
    'E_UNSUPPORTED',
    'E_NOT_INSTALLED',
    'E_STALE_GENERATION',
    'E_GRANT_DENIED',
    'E_GRANT_REVOKED',
    'E_AUTH_REQUIRED',
    'E_AUTH_EXPIRED',
    'E_DEP_BUILD_FAILED',
    'E_HEALTH_FAILED',
    'E_DEADLINE',
    'E_CANCELLED',
    'E_TRANSPORT_FAILURE',
    'E_UNKNOWN_SIDE_EFFECT',
    'E_OS_ISOLATION_UNAVAILABLE',
  ]);
  assert.equal(ERROR_CODES.length, 15);
  assert.deepEqual(new Set(ERROR_CODES), expected);
  for (const code of expected) {
    assert.ok(Object.hasOwn(ERROR_TABLE, code));
    const env = makeErrorEnvelope(code);
    assert.equal(validateErrorEnvelope(env).code, code);
  }

  const synthGhp = `ghp_${'A'.repeat(20)}`;
  const synthSk = `sk-${'fixture9876543210'}`;
  const synthPem = `${'-----BEGIN '}PRIVATE KEY-----`;
  const raw = `Auth failed Bearer super_secret_tok_999 ${synthGhp} ${synthSk} ${synthPem}`;
  const clean = sanitizeErrorMessage(raw);
  assert.equal(clean.includes('super_secret_tok_999'), false);
  assert.equal(clean.includes(synthGhp), false);
  assert.equal(clean.includes(synthSk), false);
  assert.equal(clean.includes(synthPem), false);

  const err = new PluginContractError('E_AUTH_REQUIRED', raw, {
    details: { access_token: 'leak', safe_reason: 'expired' },
  });
  assert.equal(Object.hasOwn(err.toDict().details, 'access_token'), false);
  assert.equal(err.toDict().details.safe_reason, 'expired');
});

test('PluginDescriptor valid fixtures pass and invalid fixtures fail closed', () => {
  for (const item of fixtures.valid_descriptors) {
    const validated = validatePluginDescriptor(item.payload);
    assert.equal(validated.schema_version, CONTRACT_VERSION, item.name);
    const reparsed = validatePluginDescriptor(validated);
    assert.deepEqual(reparsed, validated, item.name);
  }

  for (const item of fixtures.invalid_descriptors) {
    assertContractError(() => validatePluginDescriptor(item.payload), item.expected_error);
  }

  // Dynamic secret literals & __proto__ rejection
  const base = clone(fixtures.valid_descriptors[0].payload);
  for (const badVal of [
    `ghp_${'z'.repeat(24)}`,
    `sk-${'synthetic0123456789'}`,
    `${'-----BEGIN '}PRIVATE KEY-----`,
    'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk1234567890',
  ]) {
    const p = clone(base);
    p.declarative_config.note = badVal;
    assertContractError(() => validatePluginDescriptor(p), 'E_BAD_MANIFEST');
  }

  const protoPayload = JSON.parse(
    JSON.stringify(base).replace('"args":', '"__proto__":{"polluted":true},"args":'),
  );
  assertContractError(() => validatePluginDescriptor(protoPayload), 'E_BAD_MANIFEST');
});

test('lifecycle state machines, InstallPlan approvals, ApplyResult, and Readiness', () => {
  const lc = fixtures.lifecycle_cases;
  assert.deepEqual([...PACKAGE_STATES], ['absent', 'staged', 'installed_disabled', 'removing']);
  assert.deepEqual([...RUNTIME_STATES], ['stopped', 'starting', 'auth_required', 'ready', 'degraded', 'stopping', 'failed', 'unknown']);
  assert.deepEqual([...PROJECTION_FLAGS], ['incompatible', 'revoked']);

  for (const [cur, nxt] of lc.valid_package_transitions) {
    assert.equal(validatePackageTransition(cur, nxt), true);
  }
  for (const [cur, nxt] of lc.invalid_package_transitions) {
    assertContractError(() => validatePackageTransition(cur, nxt), 'E_BAD_MANIFEST');
  }

  for (const [cur, nxt] of lc.valid_runtime_transitions) {
    assert.equal(validateRuntimeTransition(cur, nxt), true);
  }
  for (const [cur, nxt] of lc.invalid_runtime_transitions) {
    assertContractError(() => validateRuntimeTransition(cur, nxt), 'E_BAD_MANIFEST');
  }

  const planOk = validateInstallPlan(lc.install_plans.valid_no_build);
  validatePlanForApply(planOk, { currentGeneration: 0 });
  assertContractError(() => validatePlanForApply(planOk, { currentGeneration: 1 }), 'E_STALE_GENERATION');
  assertContractError(() => validateActivationApproval(planOk), 'E_GRANT_DENIED');

  const planBuild = validateInstallPlan(lc.install_plans.build_script_unapproved);
  assertContractError(() => validatePlanForApply(planBuild, { currentGeneration: 0 }), 'E_GRANT_DENIED');

  const tampered = clone(lc.install_plans.valid_no_build);
  tampered.plan_digest = `sha256:${'0'.repeat(64)}`;
  assertContractError(() => validateInstallPlan(tampered), 'E_BAD_MANIFEST');

  const applyRes = validateApplyResult(lc.valid_apply_install_result);
  assert.equal(applyRes.package_state, 'installed_disabled');
  assert.equal(applyRes.runtime_state, 'stopped');

  const badApply = clone(lc.valid_apply_install_result);
  badApply.runtime_state = 'ready';
  assertContractError(() => validateApplyResult(badApply), 'E_BAD_MANIFEST');

  // Readiness
  assert.deepEqual(evaluateReadiness(lc.readiness.valid_ready), { ready: true, errorCode: null });
  assertRuntimeStateConsistent('ready', lc.readiness.valid_ready);

  for (const item of lc.readiness.invalid_ready_cases) {
    const res = evaluateReadiness(item.evidence);
    assert.equal(res.ready, false, item.name);
    assert.equal(res.errorCode, item.expected_error, item.name);
    assertContractError(() => assertRuntimeStateConsistent('ready', item.evidence), item.expected_error);
  }
});

test('authority binding stripping, display alias non-authority, and grant fencing', () => {
  const ac = fixtures.authority_cases;
  for (const field of CAPABILITY_HOST_BINDING_FIELDS) {
    assert.ok(PLUGIN_HOST_BINDING_FIELDS.has(field));
  }
  const cleaned = stripPluginModelBindings(ac.model_supplied_dirty_args);
  assert.deepEqual(cleaned, ac.model_supplied_clean_expected);
  assertContractError(() => assertNoModelAuthorityClaims(ac.model_supplied_dirty_args), 'E_GRANT_DENIED');
  assertNoModelAuthorityClaims(cleaned);

  const binding = validatePluginCapabilityBinding(ac.valid_binding);
  const colliding = validatePluginCapabilityBinding(ac.colliding_alias_binding);
  const grant = validateCapabilityGrant(ac.valid_grant);

  const authKey = authorizeInvocation(binding, grant, {
    currentHostIdentity: ac.current_host_identity,
    currentInstallationGeneration: 2,
    now: '2026-11-27T01:00:00Z',
  });
  assert.equal(authKey, authorityKeyOf(binding));

  // Identical display_alias never grants authority
  assert.equal(binding.display_alias, colliding.display_alias);
  assert.notEqual(authorityKeyOf(binding), authorityKeyOf(colliding));
  assertContractError(
    () => authorizeInvocation(colliding, grant, {
      currentHostIdentity: ac.current_host_identity,
      currentInstallationGeneration: 2,
      now: '2026-11-27T01:00:00Z',
    }),
    'E_GRANT_DENIED',
  );

  // ABA host generation
  assertContractError(
    () => authorizeInvocation(binding, grant, {
      currentHostIdentity: { ...ac.current_host_identity, generation: 4 },
      currentInstallationGeneration: 2,
      now: '2026-11-27T01:00:00Z',
    }),
    'E_STALE_GENERATION',
  );

  // Stale installation generation
  assertContractError(
    () => authorizeInvocation(binding, grant, {
      currentHostIdentity: ac.current_host_identity,
      currentInstallationGeneration: 3,
      now: '2026-11-27T01:00:00Z',
    }),
    'E_STALE_GENERATION',
  );

  // Revoked grant
  assertContractError(
    () => authorizeInvocation(binding, { ...ac.valid_grant, revoked: true }, {
      currentHostIdentity: ac.current_host_identity,
      currentInstallationGeneration: 2,
      now: '2026-11-27T01:00:00Z',
    }),
    'E_GRANT_REVOKED',
  );

  // Expired grant
  assertContractError(
    () => authorizeInvocation(binding, grant, {
      currentHostIdentity: ac.current_host_identity,
      currentInstallationGeneration: 2,
      now: '2026-11-27T03:00:00Z',
    }),
    'E_AUTH_EXPIRED',
  );
});

test('authenticated local IPC handshake, allowlist, framing, and 1 MiB bound', () => {
  const ic = fixtures.ipc_cases;
  const hs = validateIpcRequest(ic.valid_handshake);
  const mac = computeHandshakeMac(ic.session_token, {
    protocolVersion: hs.protocol_version,
    peerId: hs.params.peer_id,
    nonce: hs.params.nonce,
    timestampMs: hs.params.timestamp_ms,
  });
  assert.equal(mac, hs.params.mac);
  assert.equal(
    verifyHandshakeMac(ic.session_token, hs.params.mac, {
      protocolVersion: hs.protocol_version,
      peerId: hs.params.peer_id,
      nonce: hs.params.nonce,
      timestampMs: hs.params.timestamp_ms,
    }),
    true,
  );

  assertContractError(
    () => verifyHandshakeMac(ic.session_token, '0'.repeat(64), {
      protocolVersion: hs.protocol_version,
      peerId: hs.params.peer_id,
      nonce: hs.params.nonce,
      timestampMs: hs.params.timestamp_ms,
    }),
    'E_AUTH_REQUIRED',
  );

  for (const raw of ic.valid_requests) {
    const req = validateIpcRequest(raw);
    assert.ok(ALLOWED_IPC_METHODS.includes(req.method));
    const frame = encodeIpcFrame(req);
    assert.deepEqual(decodeIpcFrame(frame), req);
  }

  for (const item of ic.invalid_requests) {
    assertContractError(() => validateIpcMessage(item.payload), item.expected_error);
  }

  const oversized = Buffer.from(`{"jsonrpc":"2.0","pad":"${'x'.repeat(MAX_PAYLOAD_BYTES + 16)}"}`);
  assertContractError(() => decodeIpcFrame(oversized), 'E_TRANSPORT_FAILURE');

  const errResp = validateIpcResponse({
    jsonrpc: '2.0',
    protocol_version: IPC_PROTOCOL_VERSION,
    id: 'req-err-1',
    error: new PluginContractError('E_OS_ISOLATION_UNAVAILABLE').toRpcError(),
  });
  assert.deepEqual(decodeIpcFrame(encodeIpcFrame(errResp)), errResp);
});

test('capability/v1 results, mimi-ui/1 event translation, and Confined MCP Apps bridge', () => {
  const ec = fixtures.event_and_mcp_app_cases;

  for (const raw of ec.valid_invocation_results) {
    const res = validatePluginInvocationResult(raw);
    assert.ok(CAPABILITY_STATUSES.includes(res.status));
  }
  for (const item of ec.invalid_invocation_results) {
    assertContractError(() => validatePluginInvocationResult(item.payload), item.expected_error);
  }

  // Verify mimi-ui/1 plugin event validates AND translates cleanly through Mimi's actual mimi-ui-events.js
  const uiEvent = validatePluginUiEvent(ec.valid_ui_event);
  assert.equal(Object.hasOwn(uiEvent.payload, 'access_token'), false);
  assert.equal(Object.hasOwn(uiEvent.payload, 'raw_reasoning'), false);
  const translated = translateMimiUiEvent({ name: uiEvent.type, payload: uiEvent });
  assert.equal(translated.recognized, true);
  assert.equal(translated.sessionEvents.length, 1);
  assert.equal(translated.sessionEvents[0].name, 'tool.status');
  assert.equal(translated.sessionEvents[0].payload.tool, 'weather.get_forecast');
  assert.equal(translated.sessionEvents[0].payload.activity_id, 'act-300');

  // Confined MCP Apps bridge
  const scope = ec.mcp_app_scope;
  for (const raw of ec.valid_mcp_app_messages) {
    const msg = validateMcpAppBridgeMessage(raw, { expectedScope: scope });
    assert.ok(MCP_APP_BRIDGE_METHODS.includes(msg.method));
  }
  for (const item of ec.invalid_mcp_app_messages) {
    assertContractError(
      () => validateMcpAppBridgeMessage(item.payload, { expectedScope: scope }),
      item.expected_error,
    );
  }
  assertContractError(
    () => validateMcpAppBridgeMessage(ec.valid_mcp_app_messages[1], { expectedScope: scope, disposed: true }),
    'E_GRANT_REVOKED',
  );
});

test('canonical store layout containment and zero second SQLite DB', () => {
  const sc = fixtures.store_layout_cases;
  const layout = new PluginStoreLayout('/var/lib/mimi-state');
  assert.equal(layout.stateFile, '/var/lib/mimi-state/plugins/state.json');
  assert.deepEqual(
    layout.canonicalDirectories().map((d) => path.basename(d)),
    [...CANONICAL_SUBDIRS],
  );
  assert.equal(
    layout.packageDir('acme.mcp-weather', '1.2.3'),
    '/var/lib/mimi-state/plugins/packages/acme.mcp-weather/1.2.3',
  );
  assert.equal(
    layout.domainDirFor('mimi.blueprint'),
    '/var/lib/mimi-state/plugins/domain/mimi.blueprint',
  );

  assertContractError(() => layout.packageDir('../evil', '1.0.0'), 'E_BAD_MANIFEST');
  assertContractError(() => layout.resolveContainedPath('cache', '..', 'secret'), 'E_BAD_MANIFEST');

  for (const dbName of ['plugins.sqlite3', 'state.sqlite', 'cache.db']) {
    assertContractError(() => assertNoSecondSqliteDb(dbName), 'E_BAD_MANIFEST');
    assertContractError(() => layout.resolveContainedPath('domain', dbName), 'E_BAD_MANIFEST');
  }

  const validDoc = validateStateStoreDocument(sc.valid_state_document);
  assert.equal(validDoc.schema_version, STORE_SCHEMA_VERSION);
  assertContractError(
    () => validateStateStoreDocument(sc.invalid_state_with_runtime_ready),
    'E_BAD_MANIFEST',
  );
});
