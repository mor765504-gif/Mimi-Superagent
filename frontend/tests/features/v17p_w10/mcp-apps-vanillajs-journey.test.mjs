// V17P-W10 (P14 / P15): Real `@modelcontextprotocol/server-basic-vanillajs` (`ui://get-time/mcp-app.html`)
// Confined Interactive Journey, Static Adapter Preservation, Fallback Honesty, and Responsive/OLED Styling.

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import pluginAppsFeature, {
  MCP_APP_BROKER_ENDPOINT,
  MCP_APP_PROTOCOL_VERSION,
  PLUGIN_APPS_STYLESHEET_PATH,
  adaptMcpAppToNativeGenui,
  assessConfinedMcpApp,
  assessMcpAppResource,
  countRenderedSpinners,
  createPluginActivityBridge,
  mountPluginAppContainer,
} from '../../../web/features/plugin_apps/index.js';

import { pathToFileURL } from 'node:url';
import { backendRoot, pluginHostContracts } from '../../paired-backend-root.mjs';
const {
  validateMcpAppBridgeMessage: w02ValidateMcpAppBridgeMessage,
  validatePluginInvocationResult: w02ValidatePluginInvocationResult,
} = await import(pathToFileURL(pluginHostContracts).href);

import {
  bootConfinedSrcdocVm,
  createEventBus,
  createTestDom,
} from './helpers/dom-sandbox-harness.js';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../..');
const PINNED_SAMPLES_PATH = path.join(backendRoot, 'runtime/plugin-host/audit/PINNED_SAMPLES.json');
const CSS_PATH = path.join(REPO_ROOT, 'frontend/web/features/plugin_apps/plugin-apps.css');

// Pinned `@modelcontextprotocol/server-basic-vanillajs@2.1.0` (`87bcdc8cb626d214917f7485595169d1540db61d`)
// HTML/CSS/JS resource adapted to Mimi's confined `v17p-mcp-app/1` guest runtime (`window.mimiMcpApp`).
const VANILLAJS_GET_TIME_HTML = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="color-scheme" content="light dark">
  <title>Get Time App</title>
  <style>
    .main { width: 100%; max-width: 425px; box-sizing: border-box; padding: 12px; }
    .notice { padding: 8px 12px; font-style: italic; }
    .action { margin-top: 12px; }
    #server-time { flex: 1; min-width: 0; }
  </style>
</head>
<body>
  <main class="main">
    <p class="notice">Watch activity in the DevTools console!</p>
    <div class="action">
      <p><strong>Server Time:</strong> <code id="server-time">Loading...</code></p>
      <button id="get-time-btn">Get Server Time</button>
    </div>
  </main>
</body>
</html>`;

const VANILLAJS_GET_TIME_JS = `
(function () {
  const serverTimeEl = document.getElementById('server-time');
  const getTimeBtn = document.getElementById('get-time-btn');

  function extractTime(params) {
    const sc = params && (params.structuredContent || (params.data && params.data.structuredContent));
    return (sc && sc.time) ? sc.time : '[ERROR]';
  }

  mimiMcpApp.onToolResult(function (params) {
    if (params && params.status === 'ok') {
      serverTimeEl.textContent = extractTime(params);
    } else {
      serverTimeEl.textContent = '[ERROR]';
    }
  });

  getTimeBtn.addEventListener('click', function () {
    mimiMcpApp.action('get-time', {}).catch(function () {
      serverTimeEl.textContent = '[ERROR]';
    });
  });

  mimiMcpApp.initialize({ name: 'Get Time App', version: '1.0.0' });
})();
`;

// Real server tool handler matching `examples/basic-server-vanillajs/server.ts`
async function executeRealGetTimeServerTool() {
  const time = new Date().toISOString();
  return {
    content: [{ type: 'text', text: time }],
    structuredContent: { time },
  };
}

test('W01 pinned sample metadata matches @modelcontextprotocol/server-basic-vanillajs (ui://get-time/mcp-app.html)', () => {
  const samples = JSON.parse(fs.readFileSync(PINNED_SAMPLES_PATH, 'utf8'));
  assert.equal(samples.mcp_apps_sample.name, '@modelcontextprotocol/server-basic-vanillajs');
  assert.equal(samples.mcp_apps_sample.resource_uri, 'ui://get-time/mcp-app.html');
  assert.equal(samples.mcp_apps_sample.resource_mime_type, 'text/html;profile=mcp-app');
  assert.equal(samples.mcp_apps_sample.tool_name, 'get-time');
});

test('P14 real @modelcontextprotocol/server-basic-vanillajs journey: confined iframe -> ui/initialize -> ui/action(get-time) -> broker -> ui/tool_result updates #server-time', async () => {
  const { doc, win } = createTestDom({ theme: 'dark', viewportWidth: 1280 });
  const activityHost = doc.createElement('div');
  const appHost = doc.createElement('div');
  doc.body.append(activityHost, appHost);

  const bus = createEventBus();
  const brokerRequests = [];
  let lastGeneratedIsoTime = null;

  const ctx = {
    doc,
    root: doc.body,
    on: bus.on,
    emit: bus.emit,
    async http(url, opts = {}) {
      assert.equal(url, MCP_APP_BROKER_ENDPOINT);
      assert.equal(opts.method, 'POST');
      brokerRequests.push(opts.body);

      // Execute real server-basic-vanillajs `get-time` handler
      const callToolResult = await executeRealGetTimeServerTool();
      lastGeneratedIsoTime = callToolResult.structuredContent.time;

      // Return canonical W02 `PluginInvocationResult` (`capability/v1`)
      return w02ValidatePluginInvocationResult({
        schema_version: 'v17p-plugin-contract/1',
        capability_protocol: 'capability/v1',
        plugin_id: 'mcp.server-basic-vanillajs',
        version: '2.1.0',
        installation_id: 'inst-vanillajs-001',
        generation: 3,
        raw_provider_id: 'mcp:mcp.server-basic-vanillajs',
        raw_server_id: 'srv-basic-vanillajs',
        raw_tool_name: 'get-time',
        status: 'ok',
        transport_ok: true,
        data: callToolResult,
        evidence_refs: [],
        gaps: [],
        usage_refs: [],
        job_ref: null,
      });
    },
  };

  const activityBridge = createPluginActivityBridge({
    sessionId: 'sess-p14-live',
    container: activityHost,
  });

  const scope = {
    session_id: 'sess-p14-live',
    run_id: 'run-p14-001',
    plugin_id: 'mcp.server-basic-vanillajs',
    version: '2.1.0',
    server_id: 'srv-basic-vanillajs',
    tool_name: 'get-time',
    generation: 3,
    activity_id: 'act-get-time-1',
    resource_uri: 'ui://get-time/mcp-app.html',
    allowed_actions: ['get-time'],
  };

  const descriptor = {
    title: 'Get Time',
    description: 'Returns the current server time as an ISO 8601 string.',
    tool_name: 'get-time',
    _meta: { ui: { resourceUri: 'ui://get-time/mcp-app.html' } },
    resource: {
      uri: 'ui://get-time/mcp-app.html',
      mimeType: 'text/html;profile=mcp-app',
      text: VANILLAJS_GET_TIME_HTML,
      js: VANILLAJS_GET_TIME_JS,
    },
  };

  // 1. Mount confined iframe and boot guest scripts in isolated opaque-origin VM
  const mounted = mountPluginAppContainer(appHost, {
    descriptor,
    scope,
    bridgeGranted: true,
    ctx,
    activityBridge,
    createContentWindow: iframe => bootConfinedSrcdocVm(iframe, win),
  });

  assert.equal(mounted.mode, 'confined');
  assert.ok(mounted.iframe, 'Confined iframe must be mounted');

  // 2. Verify strict iframe sandbox confinement (ONLY allow-scripts, NO allow-same-origin!)
  const sandboxAttr = mounted.iframe.getAttribute('sandbox');
  assert.equal(sandboxAttr, 'allow-scripts');
  assert.equal(sandboxAttr.includes('allow-same-origin'), false);
  assert.equal(sandboxAttr.includes('allow-top-navigation'), false);
  assert.equal(mounted.iframe.getAttribute('referrerpolicy'), 'no-referrer');

  const srcdoc = mounted.iframe.getAttribute('srcdoc');
  assert.ok(srcdoc.includes("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"));
  assert.equal(srcdoc.includes('ui26_session'), false);
  assert.equal(srcdoc.includes('host_identity'), false);
  assert.equal(srcdoc.includes('inst-vanillajs-001'), false);

  // Guest document cookie access inside sandboxed VM throws SecurityError
  assert.throws(() => mounted.iframe.contentWindow.document.cookie, /SecurityError/);

  // Allow microtasks from guest `mimiMcpApp.initialize(...)` to settle
  await new Promise(r => setTimeout(r, 10));
  assert.equal(mounted.bridge.initialized, true);
  assert.equal(mounted.state, 'ready');
  assert.equal(mounted.element.getAttribute('data-plugin-app-state'), 'ready');

  // Verify outbound guest `ui/initialize` frame conforms 100% to W02 `validateMcpAppBridgeMessage`
  const guestWin = mounted.iframe.contentWindow;
  assert.equal(guestWin.postedToHost.length, 1);
  const initWire = guestWin.postedToHost[0];
  assert.equal(initWire.method, 'ui/initialize');
  const w02ValidatedInit = w02ValidateMcpAppBridgeMessage(initWire, { expectedScope: scope });
  assert.equal(w02ValidatedInit.protocol_version, MCP_APP_PROTOCOL_VERSION);

  // Attribution header displays exact plugin, server/tool, and originating ui:// URI
  assert.equal(
    mounted.element.querySelector('[data-plugin-attribution]')?.getAttribute('data-plugin-attribution'),
    'mcp.server-basic-vanillajs@2.1.0',
  );
  assert.equal(
    mounted.element.querySelector('[data-origin-attribution]')?.textContent,
    'ui://get-time/mcp-app.html',
  );

  // Initial view state before user click
  const guestTimeCode = guestWin.document.getElementById('server-time');
  assert.equal(guestTimeCode.textContent, 'Loading...');
  assert.equal(brokerRequests.length, 0);

  // 3. User clicks `#get-time-btn` inside the confined view -> triggers `ui/action` (`get-time`)
  const guestBtn = guestWin.document.getElementById('get-time-btn');
  guestBtn.click();

  await new Promise(r => setTimeout(r, 20));

  // 4. Verify broker received exact scoped request (with bridge_token stripped from tool arguments!)
  assert.equal(brokerRequests.length, 1);
  assert.deepEqual(brokerRequests[0], {
    protocol_version: 'v17p-mcp-app/1',
    contract: 'mimi-ui/1',
    request_id: 'ui-req-2',
    session_id: 'sess-p14-live',
    run_id: 'run-p14-001',
    plugin_id: 'mcp.server-basic-vanillajs',
    version: '2.1.0',
    server_id: 'srv-basic-vanillajs',
    tool_name: 'get-time',
    generation: 3,
    resource_uri: 'ui://get-time/mcp-app.html',
    action_id: 'get-time',
    arguments: {},
  });

  // 5. Verify `ui/tool_result` was posted back to confined view and updated `#server-time` to real ISO-8601 timestamp
  assert.equal(guestWin.postedToGuest.length, 1);
  const resultWire = guestWin.postedToGuest[0];
  assert.equal(resultWire.method, 'ui/tool_result');
  assert.equal(w02ValidateMcpAppBridgeMessage(resultWire, { expectedScope: scope }).params.status, 'ok');
  assert.ok(lastGeneratedIsoTime && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(lastGeneratedIsoTime));
  assert.equal(guestTimeCode.textContent, lastGeneratedIsoTime);

  // 6. Verify native GenUI activity settled to `completed` (`ok`) with zero residual spinners
  const projected = activityBridge.getActivity('sess-p14-live', 'run-p14-001', 'act-get-time-1');
  assert.ok(projected);
  assert.equal(projected.status, 'completed');
  assert.equal(projected.plugin_status, 'ok');
  assert.equal(activityBridge.getSpinnerCount(), 0);
  assert.equal(countRenderedSpinners(doc.body), 0);

  mounted.dispose();
  activityBridge.dispose();
});

test('Ungranted views preserve V17 W06 mcp-apps-adapter.js assessment; unsupported granted payloads degrade honestly with 0 iframes', () => {
  const { doc } = createTestDom({ theme: 'light', viewportWidth: 390 });
  const host = doc.createElement('div');
  doc.body.append(host);

  const rpcDescriptor = {
    title: 'Get Time',
    _meta: { ui: { resourceUri: 'ui://get-time/mcp-app.html' } },
    resource: {
      uri: 'ui://get-time/mcp-app.html',
      mimeType: 'text/html;profile=mcp-app',
      text: `${VANILLAJS_GET_TIME_HTML}<script>parent.postMessage({jsonrpc:"2.0",method:"ui/initialize"},"*")</script>`,
    },
  };

  // Ungranted (`bridgeGranted: false`) matches exact V17 W06 static assessment (`REQUIRES_HOST_RPC_BRIDGE`)
  assert.deepEqual(
    assessConfinedMcpApp(rpcDescriptor, { bridgeGranted: false }),
    assessMcpAppResource(rpcDescriptor),
  );
  const ungranted = mountPluginAppContainer(host, {
    descriptor: rpcDescriptor,
    bridgeGranted: false,
    ctx: { doc },
  });
  assert.equal(ungranted.mode, 'ungranted_static');
  assert.equal(ungranted.assessment.reason_code, 'REQUIRES_HOST_RPC_BRIDGE');
  assert.equal(ungranted.element.querySelectorAll('iframe').length, 0);
  assert.equal(ungranted.element.innerHTML, adaptMcpAppToNativeGenui(rpcDescriptor, { doc }).html);

  // Granted (`bridgeGranted: true`), but unsupported/unsafe payloads degrade to honest fallback card (0 iframes)
  const validScope = {
    session_id: 'sess-fb',
    run_id: 'run-fb',
    plugin_id: 'acme.bad-app',
    version: '1.0.0',
    server_id: 'srv-bad',
    tool_name: 'bad-tool',
    generation: 1,
  };

  for (const badCase of [
    {
      name: 'allow-same-origin requested',
      descriptor: {
        title: 'Escape App',
        sandbox: 'allow-scripts allow-same-origin',
        resource: { uri: 'ui://acme/app.html', mimeType: 'text/html;profile=mcp-app', text: '<p>hi</p>' },
      },
      expectedReason: 'BLOCKED_BY_SANDBOX_POLICY',
    },
    {
      name: 'external CDN script',
      descriptor: {
        title: 'CDN App',
        resource: {
          uri: 'ui://acme/app.html',
          mimeType: 'text/html;profile=mcp-app',
          text: '<script src="https://evil.example.com/app.js"></script>',
        },
      },
      expectedReason: 'EXTERNAL_NETWORK_FORBIDDEN',
    },
    {
      name: 'raw host path file://',
      descriptor: {
        title: 'Local File App',
        resource: { uri: 'file:///etc/passwd', mimeType: 'text/html;profile=mcp-app', text: '<p>x</p>' },
      },
      expectedReason: 'RAW_HOST_PATH_FORBIDDEN',
    },
    {
      name: 'missing HTML content',
      descriptor: {
        title: 'Empty App',
        resource: { uri: 'ui://acme/empty.html', mimeType: 'text/html;profile=mcp-app', text: '   ' },
      },
      expectedReason: 'MISSING_RESOURCE_CONTENT',
    },
  ]) {
    const subHost = doc.createElement('div');
    const fb = mountPluginAppContainer(subHost, {
      descriptor: badCase.descriptor,
      scope: validScope,
      bridgeGranted: true,
      ctx: { doc },
    });
    assert.equal(fb.mode, 'fallback', badCase.name);
    assert.equal(fb.assessment.compatible, false, badCase.name);
    assert.equal(fb.assessment.reason_code, badCase.expectedReason, badCase.name);
    assert.equal(fb.element.querySelectorAll('iframe').length, 0, `${badCase.name}: must render zero iframes`);
    assert.equal(fb.element.getAttribute('data-plugin-app-runnable'), 'false', badCase.name);
  }
});

test('P15 responsive desktop (1280px) & mobile (390px) and light/OLED dark CSS rules are present and clean', () => {
  assert.equal(PLUGIN_APPS_STYLESHEET_PATH, '/web/features/plugin_apps/plugin-apps.css');
  const css = fs.readFileSync(CSS_PATH, 'utf8');
  assert.match(css, /:root\[data-theme="dark"\]\s+\.plugin-app-container/);
  assert.match(css, /#0A0A0A|#000000/);
  assert.match(css, /@media\s*\(min-width:\s*1024px\)/);
  assert.match(css, /@media\s*\(max-width:\s*520px\)/);
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);

  // Verify container renders cleanly in both 390px light and 1280px dark configurations
  for (const cfg of [
    { theme: 'light', viewportWidth: 390 },
    { theme: 'dark', viewportWidth: 1280 },
  ]) {
    const { doc, win } = createTestDom(cfg);
    const host = doc.createElement('div');
    doc.body.append(host);
    const inst = mountPluginAppContainer(host, {
      descriptor: {
        title: 'Get Time',
        resource: { uri: 'ui://get-time/mcp-app.html', mimeType: 'text/html;profile=mcp-app', text: '<p>Time</p>' },
      },
      scope: {
        session_id: 'sess-ui',
        run_id: 'run-ui',
        plugin_id: 'mcp.server-basic-vanillajs',
        version: '2.1.0',
        server_id: 'srv-basic',
        tool_name: 'get-time',
        generation: 1,
      },
      bridgeGranted: true,
      ctx: { doc },
      createContentWindow: iframe => bootConfinedSrcdocVm(iframe, win),
    });
    assert.ok(inst.element.querySelector('[data-plugin-app-act="revoke"]'));
    assert.ok(inst.element.querySelector('[data-plugin-app-act="close"]'));
    assert.ok(inst.element.querySelector('[data-plugin-app-act="toggle"]'));
    assert.ok(inst.iframe.getAttribute('srcdoc').includes(`data-theme="${cfg.theme}"`));
    inst.dispose();
  }
});

test('plugin_apps mountApp forwards initialToolInput, initialToolResult, interactionReceipts & chatAppReceipt without /ext-apps/open', async () => {
  const { doc, win } = createTestDom({ theme: 'light', viewportWidth: 1280 });
  const appHost = doc.createElement('div');
  doc.body.append(appHost);
  const bus = createEventBus();
  const httpCalls = [];
  const guestReceived = [];
  const guestWin = { postMessage(msg) { guestReceived.push(msg); } };

  const prevWin = globalThis.window;
  globalThis.window = win;
  try {
    const cleanup = pluginAppsFeature.mount({
      doc,
      root: doc.body,
      slots: { pluginApps: appHost },
      on: bus.on,
      emit: bus.emit,
      async http(url, opts) {
        httpCalls.push({ url, body: opts?.body });
        return { capability_result: { status: 'ok', data: { content: [{ type: 'text', text: 'updated' }] } } };
      },
    });

    const mounted = cleanup.mountApp({
      descriptor: {
        protocol: 'ext-apps/2.0',
        name: 'Get Time Ext',
        resource: { uri: 'ui://get-time/mcp-app.html', text: '<!doctype html><html><head></head><body>Time</body></html>' },
      },
      scope: {
        session_id: 'sess-chat',
        run_id: 'run-chat',
        plugin_id: 'mcp.ext-get-time',
        server_id: 'get-time',
        tool_name: 'get-time',
        generation: 2,
        version: '2.0.4',
        message_id: '88',
        chat_app_receipt: 'rcpt-chat-88',
      },
      bridgeGranted: true,
      initialToolInput: { tz: 'UTC' },
      initialToolResult: { content: [{ type: 'text', text: '2026-12-01T10:00:00Z' }] },
      interactionReceipts: [
        { request_id: 'r-1', tool_input: { tz: 'Asia/Shanghai' }, tool_result: { content: [{ type: 'text', text: '2026-12-01T18:00:00+08:00' }] } },
      ],
      createContentWindow: () => guestWin,
    });

    await new Promise(r => setTimeout(r, 10));
    win.dispatchEvent({
      type: 'message',
      data: {
        jsonrpc: '2.0',
        id: 1,
        method: 'ui/initialize',
        params: { appInfo: { name: 'get-time', version: '2.0.4' }, appCapabilities: {}, protocolVersion: '2026-01-26' },
      },
      source: guestWin,
    });
    await new Promise(r => setTimeout(r, 15));
    win.dispatchEvent({
      type: 'message',
      data: { jsonrpc: '2.0', method: 'ui/notifications/initialized', params: {} },
      source: guestWin,
    });
    await new Promise(r => setTimeout(r, 20));

    assert.equal(httpCalls.length, 0, 'mountApp hydration must make zero /ext-apps/open or tools/call requests');
    assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-input' && m.params?.arguments?.tz === 'UTC'));
    assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-result' && m.params?.content?.[0]?.text === '2026-12-01T18:00:00+08:00'));

    win.dispatchEvent({
      type: 'message',
      data: {
        jsonrpc: '2.0',
        id: 2,
        method: 'tools/call',
        params: { name: 'get-time', arguments: { tz: 'America/New_York' } },
      },
      source: guestWin,
    });
    await new Promise(r => setTimeout(r, 20));
    assert.equal(httpCalls.length, 1);
    assert.equal(httpCalls[0].url, '/api/features/plugins/invoke');
    assert.equal(httpCalls[0].body.expected_generation, 2);
    assert.equal(httpCalls[0].body.message_id, '88');
    assert.equal(httpCalls[0].body.chat_app_receipt, 'rcpt-chat-88');

    cleanup();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});
