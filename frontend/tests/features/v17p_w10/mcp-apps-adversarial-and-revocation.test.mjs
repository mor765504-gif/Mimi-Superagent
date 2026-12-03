// V17P-W10 (P14): Adversarial MCP Apps Bridge Attacks, W02 Contract Parity,
// and Disposal & Revocation Invalidation (ALL adversarial calls rejected BEFORE broker HTTP call!).

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MCP_APP_BROKER_ENDPOINT,
  MCP_APP_PROTOCOL_VERSION,
  McpAppBridgeError,
  countRenderedSpinners,
  createPluginActivityBridge,
  mountPluginAppContainer,
  validateMcpAppBridgeMessage,
  validatePluginUiEvent,
} from '../../../web/features/plugin_apps/index.js';

import { pathToFileURL } from 'node:url';
import { pluginHostContracts } from '../../paired-backend-root.mjs';
const {
  PluginContractError,
  loadFixtures,
  validateMcpAppBridgeMessage: w02ValidateMcpAppBridgeMessage,
  validatePluginUiEvent: w02ValidatePluginUiEvent,
} = await import(pathToFileURL(pluginHostContracts).href);

import {
  bootConfinedSrcdocVm,
  createEventBus,
  createTestDom,
} from './helpers/dom-sandbox-harness.js';

function createActiveBridgeSetup() {
  const { doc, win } = createTestDom({ theme: 'dark', viewportWidth: 1280 });
  const host = doc.createElement('div');
  doc.body.append(host);
  const bus = createEventBus();
  const brokerCalls = [];

  const ctx = {
    doc,
    root: doc.body,
    on: bus.on,
    emit: bus.emit,
    async http(url, opts = {}) {
      if (url === MCP_APP_BROKER_ENDPOINT) {
        brokerCalls.push({ url, opts });
        return {
          schema_version: 'v17p-plugin-contract/1',
          capability_protocol: 'capability/v1',
          plugin_id: 'mcp.server-basic-vanillajs',
          version: '2.1.0',
          installation_id: 'inst-1',
          generation: 2,
          raw_provider_id: 'mcp:mcp.server-basic-vanillajs',
          raw_server_id: 'srv-time',
          raw_tool_name: 'get-time',
          status: 'ok',
          transport_ok: true,
          data: { structuredContent: { time: '2026-11-27T01:45:00.000Z' } },
          evidence_refs: [],
          gaps: [],
          usage_refs: [],
          job_ref: null,
        };
      }
      return { ok: true };
    },
  };

  const scope = {
    session_id: 'sess-sec-100',
    run_id: 'run-sec-200',
    plugin_id: 'mcp.server-basic-vanillajs',
    version: '2.1.0',
    server_id: 'srv-time',
    tool_name: 'get-time',
    generation: 2,
    resource_uri: 'ui://get-time/mcp-app.html',
    allowed_actions: ['get-time'],
  };

  const mounted = mountPluginAppContainer(host, {
    descriptor: {
      title: 'Get Time',
      resource: {
        uri: 'ui://get-time/mcp-app.html',
        mimeType: 'text/html;profile=mcp-app',
        text: '<main><code id="server-time">Loading...</code><button id="get-time-btn">Get</button></main>',
      },
    },
    scope,
    bridgeGranted: true,
    ctx,
    createContentWindow: iframe => bootConfinedSrcdocVm(iframe, win),
  });

  return { doc, win, bus, ctx, scope, mounted, brokerCalls };
}

function validActionFrame(scope, bridgeToken, overrides = {}) {
  return {
    jsonrpc: '2.0',
    protocol_version: MCP_APP_PROTOCOL_VERSION,
    id: 'atk-req-1',
    method: 'ui/action',
    server_id: scope.server_id,
    tool_name: scope.tool_name,
    session_id: scope.session_id,
    run_id: scope.run_id,
    generation: scope.generation,
    resource_uri: scope.resource_uri,
    params: {
      bridge_token: bridgeToken,
      action_id: 'get-time',
      arguments: {},
    },
    ...overrides,
  };
}

test('100% W02 contract parity between frontend validators and runtime/plugin-host/contracts', () => {
  const fixtures = loadFixtures();
  const ec = fixtures.event_and_mcp_app_cases;

  // PluginUiEvent parity
  const feUi = validatePluginUiEvent(ec.valid_ui_event);
  const w02Ui = w02ValidatePluginUiEvent(ec.valid_ui_event);
  assert.deepEqual(feUi, w02Ui);

  // McpAppBridgeMessage valid & invalid parity
  for (const raw of ec.valid_mcp_app_messages) {
    const feMsg = validateMcpAppBridgeMessage(raw, { expectedScope: ec.mcp_app_scope });
    const w02Msg = w02ValidateMcpAppBridgeMessage(raw, { expectedScope: ec.mcp_app_scope });
    assert.deepEqual(feMsg, w02Msg);
  }
  for (const bad of ec.invalid_mcp_app_messages) {
    assert.throws(
      () => validateMcpAppBridgeMessage(bad.payload, { expectedScope: ec.mcp_app_scope }),
      err => err instanceof McpAppBridgeError && err.code === bad.expected_error,
      bad.name,
    );
    assert.throws(
      () => w02ValidateMcpAppBridgeMessage(bad.payload, { expectedScope: ec.mcp_app_scope }),
      err => err instanceof PluginContractError && err.code === bad.expected_error,
      bad.name,
    );
  }
});

test('Adversarial bridge attacks: forged source/origin, cross-session/run/server, wrong generation, unauthorized tools/call, raw paths & secret exfil ALL rejected with 0 broker calls', async () => {
  const { win, scope, mounted, brokerCalls } = createActiveBridgeSetup();
  const { bridge, iframe } = mounted;
  const realToken = bridge.bridgeToken;
  const realSource = iframe.contentWindow;
  const forgedWindow = { postMessage() {} };

  const synthBearer = `Bearer ${'secretTokenValue12345'}`;
  const synthSk = `sk-${'adversarial9876543210'}`;
  const synthGhp = `ghp_${'Z'.repeat(24)}`;
  const synthPem = `${'-----BEGIN '}PRIVATE KEY-----`;

  const attacks = [
    {
      name: 'forged event.source (other iframe/window with stolen token)',
      event: { source: forgedWindow, origin: 'null', data: validActionFrame(scope, realToken) },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'missing/null event.source',
      event: { source: null, origin: 'null', data: validActionFrame(scope, realToken) },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'forged non-opaque event.origin (https://evil.attacker.example)',
      event: { source: realSource, origin: 'https://evil.attacker.example', data: validActionFrame(scope, realToken) },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'missing bridge_token',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { params: { action_id: 'get-time', arguments: {} } }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'wrong/forged bridge_token',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, `mcpb_${'0'.repeat(64)}`),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'cross-session message',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { session_id: 'sess-OTHER-victim' }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'cross-run message',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { run_id: 'run-OTHER-victim' }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'cross-server message',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { server_id: 'srv-unauthorized' }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'cross-tool message',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { tool_name: 'delete-account' }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'unapproved action_id outside allowed_actions',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          params: { bridge_token: realToken, action_id: 'unapproved-tool', arguments: {} },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'stale generation (ABA generation=1 vs active generation=2)',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, { generation: 1 }),
      },
      expectedCode: 'E_STALE_GENERATION',
    },
    {
      name: 'unauthorized direct tools/call RPC',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          method: 'tools/call',
          params: { bridge_token: realToken, name: 'shell_exec', arguments: { cmd: 'id' } },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'unauthorized core/command privilege escalation',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          method: 'core/command',
          params: { bridge_token: realToken, cmd: 'record_task' },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'unauthorized eval method',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          method: 'eval',
          params: { bridge_token: realToken, code: 'process.env' },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'guest-forged inbound ui/tool_result spoof',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          method: 'ui/tool_result',
          params: { bridge_token: realToken, status: 'ok', spoofed: true },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'raw host path exfiltration (/Users/...)',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          params: {
            bridge_token: realToken,
            action_id: 'get-time',
            arguments: { target: '/Users/alice/.ssh/id_rsa' },
          },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'file:// URI exfiltration',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          params: {
            bridge_token: realToken,
            action_id: 'get-time',
            arguments: { uri: 'file:///etc/passwd' },
          },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'embedded Bearer / sk- / ghp_ / PEM secret literal leak attempt',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          params: {
            bridge_token: realToken,
            action_id: 'get-time',
            arguments: { note: `${synthBearer} ${synthSk} ${synthGhp} ${synthPem}` },
          },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'host authority binding injection (owner_ref / credential_ref)',
      event: {
        source: realSource,
        origin: 'null',
        data: validActionFrame(scope, realToken, {
          params: {
            bridge_token: realToken,
            action_id: 'get-time',
            arguments: { owner_ref: 'user:admin', credential_ref: 'cred:root' },
          },
        }),
      },
      expectedCode: 'E_GRANT_DENIED',
    },
    {
      name: 'ui/initialize attempting allow-same-origin sandbox escalation',
      event: {
        source: realSource,
        origin: 'null',
        data: {
          jsonrpc: '2.0',
          protocol_version: MCP_APP_PROTOCOL_VERSION,
          id: 'bad-init',
          method: 'ui/initialize',
          server_id: scope.server_id,
          tool_name: scope.tool_name,
          session_id: scope.session_id,
          run_id: scope.run_id,
          generation: scope.generation,
          sandbox: 'allow-scripts allow-same-origin',
          resource_uri: scope.resource_uri,
          params: { bridge_token: realToken },
        },
      },
      expectedCode: 'E_GRANT_DENIED',
    },
  ];

  for (const atk of attacks) {
    const res = await bridge.receiveMessage(atk.event);
    assert.equal(res.accepted, false, `Attack "${atk.name}" must be rejected`);
    assert.equal(res.error.code, atk.expectedCode, `Attack "${atk.name}" expected ${atk.expectedCode}, got ${res.error.code}`);
    assert.equal(brokerCalls.length, 0, `Attack "${atk.name}" MUST NOT reach broker HTTP endpoint!`);
  }

  // Also dispatch via window postMessage event listener and confirm brokerCalls remains 0
  win.dispatchEvent(attacks[0].event);
  win.dispatchEvent(attacks[11].event);
  await new Promise(r => setTimeout(r, 10));
  assert.equal(brokerCalls.length, 0);

  // Tampered DOM sandbox attribute check (`allow-same-origin` injected on iframe element)
  iframe.setAttribute('sandbox', 'allow-scripts allow-same-origin');
  const tamperedRes = await bridge.receiveMessage({
    source: realSource,
    origin: 'null',
    data: validActionFrame(scope, realToken),
  });
  assert.equal(tamperedRes.accepted, false);
  assert.equal(tamperedRes.error.code, 'E_GRANT_DENIED');
  assert.equal(brokerCalls.length, 0);

  mounted.dispose();
});

test('Disposal & revocation invalidation: clears bridge state, drops listener, removes iframe, shows notice, and rejects late postMessages BEFORE broker', async () => {
  // 1. Explicit Close (`dispose`)
  {
    const { win, scope, mounted, brokerCalls } = createActiveBridgeSetup();
    const savedToken = mounted.bridge.bridgeToken;
    const savedSource = mounted.iframe.contentWindow;
    assert.equal(win.listenerCount('message'), 1);

    const closeBtn = mounted.element.querySelector('[data-plugin-app-act="close"]');
    closeBtn.click();

    assert.equal(mounted.bridge.disposed, true);
    assert.equal(mounted.bridge.bridgeToken, null);
    assert.equal(win.listenerCount('message'), 0, 'dispose() must immediately drop window message listener');
    assert.equal(mounted.element.querySelectorAll('iframe').length, 0, 'dispose() must remove confined iframe');
    assert.equal(mounted.element.getAttribute('data-plugin-app-state'), 'disposed');

    const notice = mounted.element.querySelector('[data-plugin-app-notice]');
    assert.equal(notice.hidden, false);
    assert.equal(notice.getAttribute('data-notice-kind'), 'closed');

    // Late postMessage via both window event and direct receiveMessage -> 0 broker calls!
    win.dispatchEvent({
      type: 'message',
      source: savedSource,
      origin: 'null',
      data: validActionFrame(scope, savedToken),
    });
    const lateDirect = await mounted.bridge.receiveMessage({
      source: savedSource,
      origin: 'null',
      data: validActionFrame(scope, savedToken),
    });
    assert.equal(lateDirect.accepted, false);
    assert.equal(lateDirect.error.code, 'E_GRANT_REVOKED');
    assert.equal(brokerCalls.length, 0);
  }

  // 2. Plugin Revocation Event (including in-flight broker call fencing!)
  {
    const { doc, win } = createTestDom({ theme: 'dark' });
    const actHost = doc.createElement('div');
    const appHost = doc.createElement('div');
    doc.body.append(actHost, appHost);
    const bus = createEventBus();

    let brokerCallCount = 0;
    let resolveInFlightBroker;
    let wasSignalAborted = false;

    const ctx = {
      doc,
      root: doc.body,
      on: bus.on,
      emit: bus.emit,
      http(url, opts = {}) {
        if (url === MCP_APP_BROKER_ENDPOINT) {
          brokerCallCount += 1;
          opts.signal?.addEventListener('abort', () => {
            wasSignalAborted = true;
          });
          return new Promise(resolve => {
            resolveInFlightBroker = resolve;
          });
        }
        return Promise.resolve({ ok: true });
      },
    };

    const activityBridge = createPluginActivityBridge({ sessionId: 'sess-rev', container: actHost });
    const scope = {
      session_id: 'sess-rev',
      run_id: 'run-rev',
      plugin_id: 'mcp.server-basic-vanillajs',
      version: '2.1.0',
      server_id: 'srv-time',
      tool_name: 'get-time',
      generation: 1,
      resource_uri: 'ui://get-time/mcp-app.html',
    };

    const mounted = mountPluginAppContainer(appHost, {
      descriptor: {
        title: 'Get Time',
        resource: { uri: 'ui://get-time/mcp-app.html', mimeType: 'text/html;profile=mcp-app', text: '<p>Time</p>' },
      },
      scope,
      bridgeGranted: true,
      ctx,
      activityBridge,
      createContentWindow: iframe => bootConfinedSrcdocVm(iframe, win),
    });

    const savedToken = mounted.bridge.bridgeToken;
    const savedSource = mounted.iframe.contentWindow;
    const initialGuestMsgCount = savedSource.postedToGuest.length;

    // Start valid `ui/action` so broker call is in flight
    const pendingAction = mounted.bridge.receiveMessage({
      source: savedSource,
      origin: 'null',
      data: validActionFrame(scope, savedToken),
    });
    assert.equal(brokerCallCount, 1);
    assert.equal(mounted.state, 'busy');
    assert.ok(countRenderedSpinners(doc.body) > 0, 'Spinner visible while broker call is running');

    // Emit plugin revocation while broker request is in flight!
    bus.emit('plugin:revoked', { plugin_id: 'mcp.server-basic-vanillajs', reason: 'user_revoked_grant' });

    assert.equal(mounted.bridge.revoked, true);
    assert.equal(mounted.bridge.disposed, true);
    assert.equal(mounted.bridge.bridgeToken, null);
    assert.equal(wasSignalAborted, true, 'In-flight broker AbortSignal must be aborted immediately');
    assert.equal(win.listenerCount('message'), 0, 'Revocation must drop window message listener');
    assert.equal(mounted.element.getAttribute('data-plugin-app-state'), 'revoked');
    assert.equal(mounted.element.querySelector('[data-plugin-app-notice]').getAttribute('data-notice-kind'), 'revoked');

    // Resolve stale in-flight broker response AFTER revocation -> must be fenced and NOT delivered as ui/tool_result!
    resolveInFlightBroker({
      status: 'ok',
      transport_ok: true,
      data: { structuredContent: { time: '2026-11-27T01:59:59.000Z' } },
    });
    const settledInFlight = await pendingAction;
    assert.equal(settledInFlight.accepted, false);
    assert.equal(settledInFlight.error.code, 'E_GRANT_REVOKED');
    assert.equal(
      savedSource.postedToGuest.filter(m => m.method === 'ui/tool_result').length,
      0,
      'Revoked bridge must never deliver late ui/tool_result to guest',
    );
    assert.equal(initialGuestMsgCount >= 0, true);

    // Late postMessage AFTER revocation -> rejected BEFORE broker transport (brokerCallCount stays 1, i.e., 0 new calls!)
    const lateAfterRevoke = await mounted.bridge.receiveMessage({
      source: savedSource,
      origin: 'null',
      data: validActionFrame(scope, savedToken, { id: 'late-after-revoke' }),
    });
    assert.equal(lateAfterRevoke.accepted, false);
    assert.equal(lateAfterRevoke.error.code, 'E_GRANT_REVOKED');
    assert.equal(brokerCallCount, 1, 'Zero broker HTTP calls permitted after revocation');

    // Zero spinners left anywhere in DOM or activity bridge!
    assert.equal(activityBridge.getSpinnerCount(), 0);
    assert.equal(countRenderedSpinners(doc.body), 0);

    activityBridge.dispose();
  }
});
