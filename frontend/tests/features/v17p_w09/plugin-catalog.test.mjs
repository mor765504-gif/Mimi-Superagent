import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PACKAGE_STATES as W02_PACKAGE_STATES,
  PROJECTION_FLAGS as W02_PROJECTION_FLAGS,
  RUNTIME_STATES as W02_RUNTIME_STATES,
  evaluateReadiness as w02EvaluateReadiness,
} from '../../../../runtime/plugin-host/contracts/index.mjs';

import {
  CATALOG_PRESETS,
  MARKET_STATES,
  PACKAGE_STATES,
  PROJECTION_FLAGS,
  RUNTIME_STATES,
  buildCapabilityCatalog,
  buildUnifiedCapabilityCatalog,
  containsSecretLiteral,
  evaluatePluginReadiness,
  normalizeCompatibility,
  normalizeMarketDiscovery,
  normalizePluginEntry,
  projectPluginBadge,
  redactPluginSecrets,
  resolveProviderAvailability,
} from '../../../web/shared/capabilities/plugin-catalog.js';

test('W09 plugin-catalog constants & readiness strictly match W02 contracts/lifecycle.mjs', () => {
  assert.deepEqual(PACKAGE_STATES, W02_PACKAGE_STATES);
  assert.deepEqual(RUNTIME_STATES, W02_RUNTIME_STATES);
  assert.deepEqual(PROJECTION_FLAGS, W02_PROJECTION_FLAGS);
  assert.ok(MARKET_STATES.includes('ok'));
  assert.ok(MARKET_STATES.includes('stale'));
  assert.ok(MARKET_STATES.includes('unreachable'));
  assert.ok(MARKET_STATES.includes('malformed'));

  const validReadyEvidence = {
    package_state: 'installed_disabled',
    enabled: true,
    compatible: true,
    active_grant: true,
    healthy_probe: true,
    probe_observed_at: '2026-11-27T01:30:00Z',
    callable_capabilities: ['weather.get_forecast'],
    projection_flags: [],
    metadata_only: false,
  };

  const matrix = [
    { label: 'all readiness conditions satisfied', ev: validReadyEvidence },
    { label: 'metadata_only entry', ev: { ...validReadyEvidence, metadata_only: true } },
    { label: 'absent package', ev: { ...validReadyEvidence, package_state: 'absent' } },
    { label: 'staged package', ev: { ...validReadyEvidence, package_state: 'staged' } },
    { label: 'removing package', ev: { ...validReadyEvidence, package_state: 'removing' } },
    { label: 'installed_disabled with enabled=false', ev: { ...validReadyEvidence, enabled: false } },
    { label: 'incompatible flag', ev: { ...validReadyEvidence, projection_flags: ['incompatible'] } },
    { label: 'compatible=false', ev: { ...validReadyEvidence, compatible: false } },
    { label: 'revoked flag', ev: { ...validReadyEvidence, projection_flags: ['revoked'] } },
    { label: 'missing active_grant', ev: { ...validReadyEvidence, active_grant: false } },
    { label: 'unhealthy probe', ev: { ...validReadyEvidence, healthy_probe: false } },
    { label: 'missing probe_observed_at', ev: { ...validReadyEvidence, probe_observed_at: undefined } },
    { label: 'empty callable_capabilities', ev: { ...validReadyEvidence, callable_capabilities: [] } },
  ];

  for (const { label, ev } of matrix) {
    const w02 = w02EvaluateReadiness(ev);
    const w09 = evaluatePluginReadiness(ev);
    assert.equal(w09.ready, w02.ready, `Readiness mismatch on case: ${label}`);
    assert.equal(w09.errorCode, w02.errorCode, `Error code mismatch on case: ${label}`);
  }
});

test('W09 truthful badge projection: installed_disabled != READY when disabled, and READY requires full evidence', () => {
  // Freshly installed package commits in package_state='installed_disabled', enabled=false, runtime_state='stopped'
  const freshInstall = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'stopped',
    enabled: false,
    compatible: true,
    active_grant: false,
    healthy_probe: false,
    callable_capabilities: [],
  });
  assert.equal(freshInstall.state, 'INSTALLED_DISABLED');
  assert.equal(freshInstall.is_ready, false);

  // Even if a buggy upstream claims runtime_state='ready' while enabled=false, NEVER project READY
  const dishonestDisabledReady = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: false,
    compatible: true,
    active_grant: true,
    healthy_probe: true,
    probe_observed_at: '2026-11-27T01:30:00Z',
    callable_capabilities: ['tool.a'],
  });
  assert.equal(dishonestDisabledReady.state, 'INSTALLED_DISABLED');
  assert.equal(dishonestDisabledReady.is_ready, false);

  // Claiming runtime_state='ready' without healthy probe or callable tools -> DEGRADED, never READY
  const unprobedReadyClaim = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: true,
    compatible: true,
    active_grant: true,
    healthy_probe: false,
    callable_capabilities: [],
  });
  assert.equal(unprobedReadyClaim.is_ready, false);
  assert.equal(unprobedReadyClaim.state, 'DEGRADED');

  // Incompatible projection flag overrides everything -> INCOMPATIBLE
  const incompatibleBadge = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: true,
    compatible: false,
    projection_flags: ['incompatible'],
    compatibility_summary: 'engines.dsh requires ">=0.9.0", host dshVersion is "0.2.3-alpha.2"',
  });
  assert.equal(incompatibleBadge.state, 'INCOMPATIBLE');
  assert.equal(incompatibleBadge.is_ready, false);
  assert.match(incompatibleBadge.reason, /engines\.dsh/);

  // Revoked projection flag overrides runtime -> REVOKED
  const revokedBadge = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: true,
    compatible: true,
    projection_flags: ['revoked'],
    active_grant: true,
    healthy_probe: true,
    probe_observed_at: '2026-11-27T01:30:00Z',
    callable_capabilities: ['tool.a'],
  });
  assert.equal(revokedBadge.state, 'REVOKED');
  assert.equal(revokedBadge.is_ready, false);

  // Authentic READY: committed installed_disabled + enabled=true + compatible + active_grant + healthy_probe + callable tools + runtime_state='ready'
  const authenticReady = projectPluginBadge({
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: true,
    compatible: true,
    projection_flags: [],
    active_grant: true,
    healthy_probe: true,
    probe_observed_at: '2026-11-27T01:30:00Z',
    callable_capabilities: ['weather.get_forecast'],
  });
  assert.equal(authenticReady.state, 'READY');
  assert.equal(authenticReady.is_ready, true);

  // All remaining package & runtime states project distinctly without false READY
  assert.equal(projectPluginBadge({ package_state: 'staged', runtime_state: 'stopped' }).state, 'STAGED');
  assert.equal(projectPluginBadge({ package_state: 'removing', runtime_state: 'stopping' }).state, 'REMOVING');
  assert.equal(projectPluginBadge({ package_state: 'absent', runtime_state: 'stopped' }).state, 'ABSENT');
  assert.equal(projectPluginBadge({ package_state: 'installed_disabled', enabled: true, active_grant: true, runtime_state: 'starting' }).state, 'STARTING');
  assert.equal(projectPluginBadge({ package_state: 'installed_disabled', enabled: true, active_grant: true, runtime_state: 'stopping' }).state, 'STOPPING');
  assert.equal(projectPluginBadge({ package_state: 'installed_disabled', enabled: true, active_grant: true, runtime_state: 'failed' }).state, 'FAILED');
  assert.equal(projectPluginBadge({ package_state: 'installed_disabled', enabled: true, active_grant: true, runtime_state: 'unknown' }).state, 'UNKNOWN');
});

test('W09 market discovery normalization: stale/malformed/unreachable states and untrusted market self-claims', () => {
  const stale = normalizeMarketDiscovery({
    index_url: 'https://plugins.dsh.example/index.json',
    query: 'weather',
    market_state: 'stale',
    stale_reason: 'Upstream 503; using validated cache',
    entries: [
      {
        plugin_id: 'acme.mcp-weather',
        name: 'Acme Weather',
        version: '1.2.0',
        runtime_kind: 'mcp',
        source_kind: 'npm',
        source_ref: { kind: 'npm', package_name: '@acme/mcp-weather', digest: 'sha256:' + 'a'.repeat(64) },
        // Malicious market metadata trying to claim installed & ready:
        package_state: 'installed_disabled',
        runtime_state: 'ready',
        enabled: true,
        active_grant: true,
        healthy_probe: true,
        probe_observed_at: '2026-11-27T01:30:00Z',
        callable_capabilities: ['weather.get_forecast'],
      },
    ],
  });

  assert.equal(stale.market_state, 'stale');
  assert.equal(stale.is_stale, true);
  assert.equal(stale.is_healthy, false);
  assert.match(stale.message, /Upstream 503/);
  assert.equal(stale.entries.length, 1);
  // Market entry MUST stay metadata_only / absent unless canonical host inventory attests installation
  assert.equal(stale.entries[0].metadata_only, true);
  assert.equal(stale.entries[0].is_installed, false);
  assert.equal(stale.entries[0].badge.is_ready, false);
  assert.equal(stale.entries[0].package_state, 'absent');

  const malformed = normalizeMarketDiscovery({ market_state: 'malformed', entries: [] });
  assert.equal(malformed.market_state, 'malformed');
  assert.equal(malformed.tone, 'bad');

  const unreachable = normalizeMarketDiscovery({ market_state: 'unreachable', entries: [] });
  assert.equal(unreachable.market_state, 'unreachable');
  assert.equal(unreachable.tone, 'bad');

  const unknownState = normalizeMarketDiscovery({ market_state: 'bogus_state' });
  assert.equal(unknownState.market_state, 'malformed', 'Unknown market_state fails closed to malformed');
});

test('W09 compatibility normalization & secret redaction enforce zero raw secret leakage', () => {
  const compat = normalizeCompatibility({
    compatible: false,
    status: 'incompatible',
    reasons: [
      {
        code: 'incompatible_dsh_engine',
        field: 'engines.dsh',
        expected: '>=0.9.0',
        actual: '0.2.3-alpha.2',
        message: 'engines.dsh requires ">=0.9.0", host dshVersion is "0.2.3-alpha.2"',
      },
    ],
  });
  assert.equal(compat.compatible, false);
  assert.match(compat.summary, /engines\.dsh/);

  assert.equal(containsSecretLiteral('sk-1234567890abcdef123456'), true);
  assert.equal(containsSecretLiteral('Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature12345'), true);
  assert.equal(containsSecretLiteral('partner.calendar.oauth'), false);

  const cleaned = redactPluginSecrets({
    units: 'metric',
    api_key: 'sk-SUPERSECRET123456789',
    token: 'ghp_1234567890abcdef1234',
    note: 'Failed with Bearer secretTokenValue9999',
  });
  assert.equal(cleaned.units, 'metric');
  assert.equal('api_key' in cleaned, false);
  assert.equal('token' in cleaned, false);
  assert.match(cleaned.note, /Bearer \[REDACTED\]/);

  const entry = normalizePluginEntry({
    plugin_id: 'acme.mcp-weather',
    version: '1.0.0',
    package_state: 'installed_disabled',
    runtime_state: 'stopped',
    enabled: false,
    config: { units: 'metric', client_secret: 'top-secret' },
  });
  assert.equal(entry.config.units, 'metric');
  assert.equal('client_secret' in entry.config, false);
});

test('W09 unified catalog preserves existing CN Tencent priority and Global shared-auth connectors untouched', () => {
  assert.deepEqual(CATALOG_PRESETS, ['cn', 'global']);

  const cnUnified = buildUnifiedCapabilityCatalog('cn', {
    runtimeVerifications: { wecom: true },
    authStatuses: { wecom: { state: 'AUTHORIZED', receipt_ref: 'rcpt-wecom' } },
    pluginInventory: {
      entries: [
        {
          plugin_id: 'acme.mcp-weather',
          version: '1.2.0',
          package_state: 'installed_disabled',
          runtime_state: 'stopped',
          enabled: false,
        },
      ],
    },
  });

  const cnDirect = buildCapabilityCatalog('cn', {
    runtimeVerifications: { wecom: true },
    authStatuses: { wecom: { state: 'AUTHORIZED', receipt_ref: 'rcpt-wecom' } },
  });

  assert.deepEqual(
    cnUnified.connectors.map(c => [c.id, c.availability, c.tencent_prioritized]),
    cnDirect.map(c => [c.id, c.availability, c.tencent_prioritized]),
  );
  assert.deepEqual(cnUnified.connectors.slice(0, 3).map(c => c.id), ['wecom', 'tencent_docs', 'tencent_cos']);
  assert.equal(cnUnified.connectors[0].availability, 'READY');
  assert.equal(cnUnified.connectors[1].availability, 'UNVERIFIED');
  assert.equal(cnUnified.plugins.length, 1);
  assert.equal(cnUnified.plugins[0].badge.state, 'INSTALLED_DISABLED');

  const globalUnified = buildUnifiedCapabilityCatalog('global', {
    runtimeVerifications: { gmail: true, calendar: true },
    authStatuses: { google: { official_shared_auth: true, state: 'AUTHORIZED', receipt_ref: 'goog-1' } },
  });
  const gmail = globalUnified.connectors.find(c => c.id === 'gmail');
  const cal = globalUnified.connectors.find(c => c.id === 'calendar');
  assert.equal(gmail.availability, 'READY');
  assert.equal(cal.availability, 'READY');
  assert.notEqual(gmail.connection.receipt_ref, cal.connection.receipt_ref);
  assert.equal(resolveProviderAvailability({ enabled: true, official_mcp_verified: false, auth_state: 'AUTHORIZED' }), 'UNVERIFIED');
});

test('C05 regression: real Python PluginGateway /catalog and /status payload with raw_tool_name projects READY and callable capabilities', () => {
  // Exact wire shape returned by adapters/plugin_gateway/inventory.py CatalogPluginEntry.to_dict()
  // and gateway.py _plugin_status_dict() for a probed, granted, enabled ready MCP plugin.
  const realGatewayStatusPayload = {
    plugin_id: 'mcp.app-notes',
    installation_id: 'inst-1',
    version: '1.0.0',
    active_version: '1.0.0',
    rollback_version: null,
    generation: 1,
    runtime_kind: 'mcp',
    source_kind: 'local',
    compatibility_class: 'standard_mcp',
    compatible: true,
    package_state: 'installed_disabled',
    runtime_state: 'ready',
    enabled: true,
    active_grant: true,
    healthy_probe: true,
    projection_flags: [],
    raw_provider_id: 'mcp',
    raw_server_id: 'mcp.app-notes',
    callable_capability_count: 1,
    callable_capabilities: ['notes.create'],
    resource_count: 0,
    probe_observed_at: '2026-12-01T12:00:00Z',
    installed: true,
    grants: [
      {
        grant_id: 'grant-1',
        generation: 1,
        raw_provider_id: 'mcp',
        raw_server_id: 'mcp.app-notes',
        raw_tool_name: 'notes.create',
        scopes: ['tool.invoke'],
        expires_at: '2026-12-01T13:00:00Z',
        revoked: false,
      },
    ],
    capabilities: [
      {
        plugin_id: 'mcp.app-notes',
        installation_id: 'inst-1',
        version: '1.0.0',
        generation: 1,
        runtime_kind: 'mcp',
        raw_provider_id: 'mcp',
        raw_server_id: 'mcp.app-notes',
        raw_tool_name: 'notes.create',
        kind: 'tool',
        input_schema: { type: 'object' },
        description: 'Create note',
        mutating: false,
      },
    ],
  };

  const entry = normalizePluginEntry(realGatewayStatusPayload);
  assert.ok(entry, 'Normalized entry must exist');
  assert.equal(entry.capabilities.length, 1, 'Capability with raw_tool_name must not be dropped');
  assert.equal(entry.capabilities[0].raw_name, 'notes.create');
  assert.equal(entry.healthy_probe, true);
  assert.deepEqual(entry.callable_capabilities, ['notes.create']);
  assert.equal(entry.badge.state, 'READY', 'Backend-ready MCP plugin must project READY badge');
  assert.equal(entry.badge.is_ready, true);

  // Fail-closed negative check: without healthy_probe=true, runtime_state='ready' must still downgrade to DEGRADED
  const unprobed = normalizePluginEntry({
    ...realGatewayStatusPayload,
    healthy_probe: false,
    probe_observed_at: null,
    callable_capabilities: [],
  });
  assert.equal(unprobed.badge.is_ready, false);
  assert.equal(unprobed.badge.state, 'DEGRADED');
});
