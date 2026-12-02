import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import pluginsFeature, {
  mountPluginManagementView,
} from '../../../web/features/plugins/index.js';
import {
  createStatefulPluginBackend,
  createTestDom,
} from './harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const PLUGINS_CSS_PATH = path.join(FRONTEND_DIR, 'web/features/plugins/plugins.css');
const PLUGINS_DIR = path.join(FRONTEND_DIR, 'web/features/plugins');
const PLUGIN_CATALOG_PATH = path.join(FRONTEND_DIR, 'web/shared/capabilities/plugin-catalog.js');

const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await new Promise(resolve => setImmediate(resolve));
  }
};

test('W09 feature.mount performs zero eager network calls and creates zero standalone plugin store dialogs', () => {
  const { doc, root } = createTestDom();
  let calls = 0;
  const dispose = pluginsFeature.mount({
    root,
    on: () => () => {},
    emit: () => {},
    ui: { toast() {} },
    http: async () => {
      calls += 1;
      throw new Error('Unexpected eager HTTP request');
    },
  });
  assert.equal(calls, 0);
  // Only the single existing #mimi-capability-center dialog exists on document.body
  const dialogs = doc.body.querySelectorAll('dialog');
  assert.equal(dialogs.length, 1);
  assert.equal(dialogs[0].id, 'mimi-capability-center');
  dispose();
});

test('W09 full lifecycle DOM readback: discover -> inspect -> plan -> separate approvals -> install_disabled -> grant -> enable/probe READY -> run tool & cancel -> configure (zero raw secrets) -> revoke -> update/rollback -> uninstall', async () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  const backend = createStatefulPluginBackend();
  const events = [];
  const toasts = [];

  const ctx = {
    root: dom.root,
    http: backend.http,
    on: () => () => {},
    emit(name, payload) { events.push({ name, payload }); },
    ui: { toast(msg) { toasts.push(msg); } },
  };

  const view = mountPluginManagementView(ctx, dom.pluginSlot, { preset: 'cn' });
  await flush();

  try {
    // 0. Existing Capability Center CN & Global connectors preserved cleanly inside #mimi-capability-center
    assert.equal(dom.doc.body.querySelectorAll('dialog').length, 1, 'Never opens a second standalone plugin dialog');
    const cnCards = dom.pluginSlot.querySelectorAll('[data-connector-card]');
    assert.ok(cnCards.length >= 5);
    assert.equal(cnCards[0].getAttribute('data-connector-card'), 'wecom');
    assert.equal(cnCards[1].getAttribute('data-connector-card'), 'tencent_docs');
    assert.equal(cnCards[2].getAttribute('data-connector-card'), 'tencent_cos');

    const chooseRegion = region => {
      const picker = dom.pluginSlot.querySelector('[data-capability-region]');
      picker.value = region;
      picker.dispatchEvent({ type: 'change', bubbles: true });
    };
    chooseRegion('GLOBAL');
    const globalIds = dom.pluginSlot.querySelectorAll('[data-connector-card]').map(el => el.getAttribute('data-connector-card'));
    assert.ok(globalIds.includes('gmail'));
    assert.ok(globalIds.includes('github'));
    chooseRegion('CN');
    assert.equal(dom.pluginSlot.querySelectorAll('[data-connector-card]')[0].getAttribute('data-connector-card'), 'wecom');

    // 1. Switch to Discover tab and verify market health banners (malformed, unreachable, stale, ok)
    dom.pluginSlot.querySelector('[data-plugin-tab="discover"]').click();

    backend.setMarketMode('malformed');
    dom.pluginSlot.querySelector('[data-plugin-act="discover-submit"]').click();
    await flush();
    assert.equal(dom.pluginSlot.querySelector('[data-market-state]').getAttribute('data-market-state'), 'malformed');
    assert.match(dom.pluginSlot.textContent, /Invalid format-1 JSON header/);

    backend.setMarketMode('unreachable');
    dom.pluginSlot.querySelector('[data-plugin-act="discover-submit"]').click();
    await flush();
    assert.equal(dom.pluginSlot.querySelector('[data-market-state]').getAttribute('data-market-state'), 'unreachable');

    backend.setMarketMode('stale');
    dom.pluginSlot.querySelector('[data-plugin-act="discover-submit"]').click();
    await flush();
    assert.equal(dom.pluginSlot.querySelector('[data-market-state]').getAttribute('data-market-state'), 'stale');
    assert.match(dom.pluginSlot.textContent, /Upstream 503/);

    backend.setMarketMode('ok');
    dom.pluginSlot.querySelector('[data-plugin-act="discover-refresh"]').click();
    await flush();
    assert.equal(dom.pluginSlot.querySelector('[data-market-state]').getAttribute('data-market-state'), 'ok');

    // Check compatible vs incompatible market badges & exact incompatibility reasons
    const compatCard = dom.pluginSlot.querySelector('[data-market-card="dsh.community-sample"]');
    assert.ok(compatCard);
    assert.equal(compatCard.getAttribute('data-compat-badge'), 'compatible');
    assert.equal(compatCard.getAttribute('data-runtime-kind'), 'dsh-native');

    const incompatCard = dom.pluginSlot.querySelector('[data-market-card="dsh.future-linux-only"]');
    assert.ok(incompatCard);
    assert.equal(incompatCard.getAttribute('data-compat-badge'), 'incompatible');
    assert.match(incompatCard.querySelector('[data-compat-reason]').textContent, /engines\.dsh requires ">=0\.9\.0"/);
    assert.match(incompatCard.querySelector('[data-compat-reason]').textContent, /platform mismatch: requires linux-x64/);
    const disabledInstallBtn = incompatCard.querySelector('[data-plugin-act="plan-install"]');
    assert.equal(disabledInstallBtn.disabled, true, 'Incompatible plugin cannot be planned/installed from card');

    // 2. Inspect plugin via `/inspect`
    compatCard.querySelector('[data-plugin-act="inspect-market"]').click();
    await flush();
    const inspectModal = dom.pluginSlot.querySelector('[data-plugin-modal="inspect"]');
    assert.ok(inspectModal, 'Inspect modal opened');
    assert.match(inspectModal.textContent, /4b399c39a6d1479cd84ca591b4d7c88e24d38a96/);
    assert.match(inspectModal.textContent, /cordis\.inspect_graph/);
    assert.match(inspectModal.textContent, /partner\.calendar\.oauth/);

    // 3. Plan & Install from Inspect modal -> Explicit Approval Modal with 3 separate checkboxes UNCHECKED by default!
    inspectModal.querySelector('[data-plugin-act="plan-from-inspect"]').click();
    await flush();
    const approvalModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.ok(approvalModal, 'Explicit Approval Modal opened');

    const checkInstall = approvalModal.querySelector('[data-approval-check="install"]');
    const checkBuild = approvalModal.querySelector('[data-approval-check="build_script"]');
    const checkGrant = approvalModal.querySelector('[data-approval-check="grant"]');
    const confirmApplyBtn = approvalModal.querySelector('[data-plugin-act="confirm-apply"]');

    assert.equal(checkInstall.checked, false, '(a) Install consent unchecked by default');
    assert.equal(checkBuild.checked, false, '(b) Build-script OS-sandbox consent MUST be unchecked by default');
    assert.equal(checkGrant.checked, false, '(c) Scoped grant consent MUST be unchecked by default');
    assert.equal(confirmApplyBtn.disabled, true, 'Confirm Apply disabled before required approvals');

    // Checking only (a) install leaves Apply disabled because dsh.community-sample requires build script!
    checkInstall.click();
    let updatedModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.equal(updatedModal.querySelector('[data-plugin-act="confirm-apply"]').disabled, true);
    assert.match(updatedModal.querySelector('[data-approval-blocker]').textContent, /build script/i);

    // Programmatically verify applyCurrentPlan also rejects missing build_script_approved
    await assert.rejects(() => view.applyCurrentPlan(), /build_script_approved/i);

    // Now check (b) OS-sandbox build script consent while leaving (c) grant UNCHECKED
    updatedModal.querySelector('[data-approval-check="build_script"]').click();
    updatedModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.equal(updatedModal.querySelector('[data-approval-check="grant"]').checked, false, 'Grant remains unchecked');
    const readyApplyBtn = updatedModal.querySelector('[data-plugin-act="confirm-apply"]');
    assert.equal(readyApplyBtn.disabled, false);

    // 4. Apply install -> commits as `installed_disabled` (`stopped`), NEVER `READY`, NEVER auto-granted!
    readyApplyBtn.click();
    await flush();

    const applyReq = backend.requestsLog.find(r => r.path === '/api/features/plugins/apply');
    assert.ok(applyReq);
    assert.equal(applyReq.body.install_approved, true);
    assert.equal(applyReq.body.build_script_approved, true);
    assert.equal(applyReq.body.grant_approved, false);

    let pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.ok(pluginCard, 'Installed plugin card rendered in Installed & Connectors view');
    assert.equal(pluginCard.getAttribute('data-package-state'), 'installed_disabled');
    assert.equal(pluginCard.getAttribute('data-runtime-state'), 'stopped');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'INSTALLED_DISABLED');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');
    assert.match(pluginCard.textContent, /No active grant/);
    assert.match(pluginCard.textContent, /cordis\.inspect_graph/);

    // 5. Enabling before Grant fails closed (`E_GRANT_DENIED`) -> displays error bar -> test Clear Error
    pluginCard.querySelector('[data-plugin-act="enable"]').click();
    await flush();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');
    const errBar = pluginCard.querySelector('[data-plugin-error="dsh.community-sample"]');
    assert.ok(errBar, 'Denied enable displays real host error banner');
    assert.match(errBar.textContent, /Scoped capability grant is required/);
    errBar.querySelector('[data-plugin-act="clear-error"]').click();
    assert.equal(dom.pluginSlot.querySelector('[data-plugin-error="dsh.community-sample"]'), null);

    // 6. Grant scoped capabilities (`tool.invoke`, `ui.render`) via Grant modal
    dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"] [data-plugin-act="grant"]').click();
    const grantModal = dom.pluginSlot.querySelector('[data-plugin-modal="grant"]');
    assert.ok(grantModal);
    grantModal.querySelector('[data-plugin-act="confirm-grant"]').click();
    await flush();

    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.match(pluginCard.textContent, /Granted: tool\.invoke,ui\.render/);
    // Still disabled (`installed_disabled`, `enabled=false`) -> NOT READY yet!
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'INSTALLED_DISABLED');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');

    // 7. Test failed probe / Retry recovery before reaching READY
    backend.setProbeFail(true);
    pluginCard.querySelector('[data-plugin-act="enable"]').click();
    await flush();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'DEGRADED');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');

    backend.setProbeFail(false);
    pluginCard.querySelector('[data-plugin-act="retry"]').click();
    await flush();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    // Now package_state === 'installed_disabled' AND enabled === true AND active_grant === true AND healthy_probe === true AND runtime_state === 'ready' -> READY!
    assert.equal(pluginCard.getAttribute('data-package-state'), 'installed_disabled');
    assert.equal(pluginCard.getAttribute('data-runtime-state'), 'ready');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'READY');
    assert.equal(pluginCard.getAttribute('data-ready'), 'true');
    assert.equal(
      pluginCard.querySelector('[data-tool-callable="true"] code').textContent,
      'cordis.inspect_graph',
    );

    // 8. Run Tool Test: reject authority/secret injection, run real tool readback, and cancel in-flight call
    pluginCard.querySelector('[data-plugin-act="run-tool"]').click();
    let runModal = dom.pluginSlot.querySelector('[data-plugin-modal="run-tool"]');
    assert.ok(runModal);

    // Forged host_identity field in arguments must be rejected client-side before invoke
    runModal.querySelector('[data-invoke-args]').value = JSON.stringify({ target: 'core', host_identity: { principal: 'admin' } });
    runModal.querySelector('[data-plugin-act="confirm-invoke"]').click();
    await flush();
    runModal = dom.pluginSlot.querySelector('[data-plugin-modal="run-tool"]');
    assert.match(runModal.querySelector('[data-modal-error]').textContent, /Host authority field "host_identity" is forbidden/);

    // Valid tool invocation -> observed result readback
    runModal.querySelector('[data-invoke-args]').value = JSON.stringify({ target: 'plugin-gateway' });
    runModal.querySelector('[data-plugin-act="confirm-invoke"]').click();
    await flush();
    runModal = dom.pluginSlot.querySelector('[data-plugin-modal="run-tool"]');
    assert.match(runModal.querySelector('[data-invoke-result]').textContent, /Observed 4 graph nodes for plugin-gateway/);

    // Test in-flight invocation cancellation (`/cancel`)
    runModal.querySelector('[data-invoke-args]').value = JSON.stringify({ target: 'slow-op', slow: true });
    runModal.querySelector('[data-plugin-act="confirm-invoke"]').click();
    await flush();
    runModal = dom.pluginSlot.querySelector('[data-plugin-modal="run-tool"]');
    const cancelBtn = runModal.querySelector('[data-plugin-act="cancel-invoke"]');
    assert.ok(cancelBtn, 'Cancel button rendered while invocation is in flight');
    cancelBtn.click();
    await flush();
    assert.ok(backend.requestsLog.some(r => r.path === '/api/features/plugins/cancel'));
    dom.pluginSlot.querySelector('[data-plugin-act="close-modal"]').click();

    // 9. Configure Modal: zero raw secret display, reject raw secret input, bind `credential_ref` + non-secret config
    assert.equal(
      dom.pluginSlot.innerHTML.includes('sk-SECRET_SHOULD_NEVER_RENDER_1234567890'),
      false,
      'Injected raw secret in backend state must NEVER appear anywhere in DOM',
    );
    dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"] [data-plugin-act="configure"]').click();
    let cfgModal = dom.pluginSlot.querySelector('[data-plugin-modal="configure"]');
    assert.ok(cfgModal);
    assert.equal(cfgModal.innerHTML.includes('sk-SECRET_SHOULD_NEVER_RENDER_1234567890'), false);

    // Attempt entering a raw secret in JSON -> blocked before network!
    const cfgCallsBefore = backend.requestsLog.filter(r => r.path === '/api/features/plugins/configure').length;
    await assert.rejects(
      () => view.configurePlugin('dsh.community-sample', { config: { api_key: 'sk-1234567890abcdef' } }),
      /Secret field "api_key" is forbidden/,
    );
    assert.equal(backend.requestsLog.filter(r => r.path === '/api/features/plugins/configure').length, cfgCallsBefore);

    // Valid non-secret configuration + credential_ref handle selection
    const depthInput = cfgModal.querySelector('[data-config-field="max_depth"]');
    depthInput.value = '6';
    const credSelect = cfgModal.querySelector('[data-config-credential-ref]');
    credSelect.value = 'partner.calendar.oauth';
    cfgModal.querySelector('[data-config-json]').value = JSON.stringify({ region: 'hk' });
    cfgModal.querySelector('[data-plugin-act="confirm-configure"]').click();
    await flush();

    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.match(pluginCard.textContent, /ref: partner\.calendar\.oauth/);

    // 10. Revoke -> immediately drops from READY to REVOKED with `data-projection-flag="revoked"`
    pluginCard.querySelector('[data-plugin-act="revoke"]').click();
    await flush();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'REVOKED');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');
    assert.ok(pluginCard.querySelector('[data-projection-flag="revoked"]'));

    // Re-grant and probe back to READY
    await view.grantPlugin('dsh.community-sample', { scopes: ['tool.invoke', 'ui.render'], credentialRef: 'partner.calendar.oauth' });
    await view.probePlugin('dsh.community-sample');
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'READY');

    // 11. Update (`v0.2.3-alpha.2` -> `v0.2.4`) and Rollback (`v0.2.4` -> `v0.2.3-alpha.2`)
    backend.setUpdatesAvailable(true);
    await view.refresh();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    const updateBtn = pluginCard.querySelector('[data-plugin-act="update"]');
    assert.ok(updateBtn, 'Update button shown when newer version available');
    updateBtn.click();
    await flush();

    let updModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.equal(updModal.getAttribute('data-operation'), 'update');
    updModal.querySelector('[data-approval-check="install"]').click();
    dom.pluginSlot.querySelector('[data-approval-check="build_script"]').click();
    dom.pluginSlot.querySelector('[data-plugin-act="confirm-apply"]').click();
    await flush();

    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.match(pluginCard.textContent, /v0\.2\.4/);
    assert.match(pluginCard.textContent, /Rollback: v0\.2\.3-alpha\.2/);

    // Rollback to prior version
    pluginCard.querySelector('[data-plugin-act="rollback"]').click();
    await flush();
    updModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.match(updModal.textContent, /Rollback/);
    updModal.querySelector('[data-approval-check="install"]').click();
    dom.pluginSlot.querySelector('[data-approval-check="build_script"]').click();
    dom.pluginSlot.querySelector('[data-plugin-act="confirm-apply"]').click();
    await flush();

    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.match(pluginCard.textContent, /v0\.2\.3-alpha\.2/);

    // 12. Disable -> Stopped (`INSTALLED_DISABLED`), then Uninstall -> removed from Installed list
    pluginCard.querySelector('[data-plugin-act="disable"]').click();
    await flush();
    pluginCard = dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]');
    assert.equal(pluginCard.getAttribute('data-runtime-state'), 'stopped');
    assert.equal(pluginCard.getAttribute('data-plugin-badge'), 'INSTALLED_DISABLED');
    assert.equal(pluginCard.getAttribute('data-ready'), 'false');

    pluginCard.querySelector('[data-plugin-act="uninstall"]').click();
    await flush();
    const removeModal = dom.pluginSlot.querySelector('[data-plugin-modal="approval"]');
    assert.equal(removeModal.getAttribute('data-operation'), 'remove');
    assert.match(removeModal.textContent, /preserving user-created domain data/i);
    removeModal.querySelector('[data-approval-check="install"]').click();
    dom.pluginSlot.querySelector('[data-plugin-act="confirm-apply"]').click();
    await flush();

    assert.equal(dom.pluginSlot.querySelector('[data-plugin-card="dsh.community-sample"]'), null);
    assert.ok(dom.pluginSlot.querySelector('[data-plugin-installed-empty]'));
    assert.ok(events.some(e => e.name === 'plugins:changed' && e.payload.operation === 'remove'));
  } finally {
    view.dispose();
  }
});

test('W09 responsive layout (1280px desktop & 390px narrow mobile), OLED dark theme, and browser import hygiene', async () => {
  const css = fs.readFileSync(PLUGINS_CSS_PATH, 'utf8');

  // Desktop 2-col grid + Tablet 860px + Mobile Narrow 480px (covers 390px) single-column zero-overflow rules
  assert.match(css, /\.plg-grid\s*\{[\s\S]*?grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /@media\s*\(max-width:\s*860px\)/);
  assert.match(css, /@media\s*\(max-width:\s*480px\)[\s\S]*?minmax\(0,\s*1fr\)/);
  assert.match(css, /overflow-wrap:\s*anywhere/);
  assert.match(css, /min-width:\s*0/);
  assert.match(css, /:root\[data-theme="dark"\]/);
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.equal(css.includes('!important'), false, 'No brute-force !important in plugins.css');

  // Render in Narrow Mobile (390px) + OLED Dark Theme (`[data-theme="dark"]`) + Chinese locale
  const dom = createTestDom({ lang: 'zh-CN', theme: 'dark', viewportWidth: 390 });
  const backend = createStatefulPluginBackend();
  const view = mountPluginManagementView(
    { root: dom.root, http: backend.http, on: () => () => {}, emit: () => {}, ui: { toast() {} } },
    dom.pluginSlot,
    { preset: 'cn', initialTab: 'discover' },
  );
  await view.discover();
  assert.ok(dom.pluginSlot.querySelector('[data-plugin-mgmt]'));
  assert.match(dom.pluginSlot.textContent, /发现市场/);
  assert.match(dom.pluginSlot.innerHTML, /data-icon-monochrome=/);
  view.dispose();

  // Browser module import hygiene: zero `node:` built-ins or out-of-web imports in browser JS files
  const browserFiles = [
    PLUGIN_CATALOG_PATH,
    ...fs.readdirSync(PLUGINS_DIR).filter(f => f.endsWith('.js')).map(f => path.join(PLUGINS_DIR, f)),
  ];
  for (const filePath of browserFiles) {
    const src = fs.readFileSync(filePath, 'utf8');
    assert.equal(/\bfrom\s+['"]node:/.test(src), false, `Forbidden node:* import in browser module: ${filePath}`);
    assert.equal(/\bfrom\s+['"][^'"]*runtime\/plugin-host/.test(src), false, `Out-of-web-root import in browser module: ${filePath}`);
  }
});

test('C05 regression: Capability Center DOM renders READY badge and Run Tool invocation entry for real Python PluginGateway wire shape', async () => {
  const dom = createTestDom({ lang: 'en', theme: 'light', viewportWidth: 1280 });
  const invoked = [];
  // Exact JSON payload emitted by Python `adapters/plugin_gateway/gateway.py` (`/catalog` & `/status`)
  const pythonGatewayEntry = {
    plugin_id: 'mcp.app-notes',
    installation_id: 'inst-py-1',
    version: '1.0.0',
    active_version: '1.0.0',
    rollback_version: null,
    generation: 2,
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
    callable_capabilities: ['echo'],
    resource_count: 0,
    probe_observed_at: '2026-12-01T12:00:00Z',
    installed: true,
    capabilities: [
      {
        plugin_id: 'mcp.app-notes',
        installation_id: 'inst-py-1',
        version: '1.0.0',
        generation: 2,
        runtime_kind: 'mcp',
        raw_provider_id: 'mcp',
        raw_server_id: 'mcp.app-notes',
        raw_tool_name: 'echo',
        kind: 'tool',
        input_schema: { type: 'object' },
        description: 'Echo text',
        mutating: false,
      },
    ],
  };

  const http = async (url, opts = {}) => {
    if (url === '/api/features/plugins/catalog') return { contract_version: 'v17p-plugin-contract/1', plugins: [pythonGatewayEntry], capabilities: pythonGatewayEntry.capabilities };
    if (url === '/api/features/plugins/status') return { contract_version: 'v17p-plugin-contract/1', plugins: [pythonGatewayEntry] };
    if (url === '/api/features/plugins/ext-apps/catalog') return { items: [], categories: [] };
    if (url === '/api/features/plugins/invoke') {
      invoked.push(opts.body);
      return { ok: true, result: { echoed: opts.body.arguments?.text || 'ok' } };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const view = mountPluginManagementView(
    { root: dom.root, http, on: () => () => {}, emit: () => {}, ui: { toast() {} } },
    dom.pluginSlot,
    { preset: 'cn' },
  );
  await flush();
  try {
    const card = dom.pluginSlot.querySelector('[data-plugin-card="mcp.app-notes"]');
    assert.ok(card, 'Installed MCP plugin card must render');
    assert.equal(card.getAttribute('data-ready'), 'true', 'Backend-ready MCP plugin must render data-ready=true');
    assert.equal(card.getAttribute('data-plugin-badge'), 'READY');
    const toolPill = card.querySelector('[data-tool-callable="true"]');
    assert.ok(toolPill, 'Callable tool pill must render for raw_tool_name');
    const runToolBtn = card.querySelector('[data-plugin-act="run-tool"]');
    assert.ok(runToolBtn, 'Run Tool Test button must be visible when backend MCP plugin is ready');

    // Open Run Tool modal and confirm invocation dispatches tool_name='echo'
    runToolBtn.click();
    await flush();
    const confirmBtn = dom.pluginSlot.querySelector('[data-plugin-act="confirm-invoke"]');
    assert.ok(confirmBtn && !confirmBtn.disabled, 'Confirm invoke button must be enabled for ready tool');
    confirmBtn.click();
    await flush();
    assert.equal(invoked.length, 1);
    assert.equal(invoked[0].plugin_id, 'mcp.app-notes');
    assert.equal(invoked[0].tool_name, 'echo');
  } finally {
    view.dispose();
  }
});
