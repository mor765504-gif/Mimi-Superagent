import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { backendRoot, pairedLayout } from './paired-backend-root.mjs';

import {
  AppBridge,
  PostMessageTransport,
  createMimiHostStyles,
  mountStandardMcpAppBridge,
  prepareStandardMcpAppHtml,
  buildStandardAppRequestId,
  EXT_APPS_SDK_VERSION,
} from '../web/shared/genui/artifacts/standard-app-bridge.js';
import { McpUiHostContextSchema } from '../web/vendor/ext-apps/app-with-deps.mjs';
import { mountPluginAppContainer } from '../web/features/plugin_apps/app-container.js';
import { GU_CAT } from '../web/shared/genui/catalog.js';

function makeMiniDOM() {
  const winListeners = new Map();
  const makeEl = tag => {
    const attrs = new Map();
    const classes = new Set();
    const children = [];
    const elListeners = new Map();
    const el = {
      tagName: tag.toUpperCase(),
      style: {},
      dataset: {},
      children,
      hidden: false,
      disabled: false,
      ownerDocument: null,
      _text: '',
      setAttribute(k, v) {
        attrs.set(k, String(v));
        if (k === 'class') String(v).split(/\s+/).filter(Boolean).forEach(c => classes.add(c));
      },
      getAttribute(k) { return attrs.get(k) ?? null; },
      removeAttribute(k) { attrs.delete(k); },
      classList: {
        add(...c) { c.forEach(x => classes.add(x)); },
        remove(...c) { c.forEach(x => classes.delete(x)); },
        contains(c) { return classes.has(c); },
        toggle(c, force) {
          const on = force === undefined ? !classes.has(c) : Boolean(force);
          if (on) classes.add(c); else classes.delete(c);
          return on;
        },
      },
      set className(v) {
        classes.clear();
        String(v || '').split(/\s+/).filter(Boolean).forEach(c => classes.add(c));
      },
      get className() { return [...classes].join(' '); },
      set textContent(v) { el._text = String(v ?? ''); },
      get textContent() { return el._text + children.map(c => c.textContent).join(''); },
      append(...nodes) { children.push(...nodes.filter(Boolean)); },
      replaceChildren(...nodes) { children.length = 0; children.push(...nodes.filter(Boolean)); },
      remove() {},
      addEventListener(t, fn) {
        if (!elListeners.has(t)) elListeners.set(t, new Set());
        elListeners.get(t).add(fn);
      },
      removeEventListener(t, fn) { elListeners.get(t)?.delete(fn); },
      dispatchEvent(ev) {
        for (const fn of (elListeners.get(ev.type) || [])) fn(ev);
      },
      querySelector(sel) {
        const match = node => {
          if (sel.startsWith('[') && sel.endsWith(']')) {
            const inner = sel.slice(1, -1);
            const eq = inner.indexOf('=');
            if (eq === -1) return node.getAttribute?.(inner) !== null;
            const k = inner.slice(0, eq);
            const v = inner.slice(eq + 1).replace(/^["']|["']$/g, '');
            return node.getAttribute?.(k) === v;
          }
          if (sel.startsWith('.')) return node.classList?.contains?.(sel.slice(1));
          return node.tagName === sel.toUpperCase();
        };
        for (const child of children) {
          if (typeof child === 'object') {
            if (match(child)) return child;
            const sub = child.querySelector?.(sel);
            if (sub) return sub;
          }
        }
        return null;
      },
    };
    return el;
  };
  const doc = {
    documentElement: {
      getAttribute(k) { return k === 'data-theme' ? 'light' : null; },
    },
    defaultView: null,
    createElement(tag) {
      const node = makeEl(tag);
      node.ownerDocument = doc;
      return node;
    },
  };
  const win = {
    document: doc,
    location: { origin: 'http://127.0.0.1:18261' },
    addEventListener(t, fn) {
      if (!winListeners.has(t)) winListeners.set(t, new Set());
      winListeners.get(t).add(fn);
    },
    removeEventListener(t, fn) { winListeners.get(t)?.delete(fn); },
    dispatchMessage(data, source) {
      for (const fn of (winListeners.get('message') || [])) {
        fn({ data, source });
      }
    },
  };
  doc.defaultView = win;
  const prevWin = globalThis.window;
  globalThis.window = win;
  return {
    doc,
    win,
    root: makeEl('div'),
    restore() {
      if (prevWin === undefined) delete globalThis.window;
      else globalThis.window = prevWin;
    },
  };
}

test('Vendor @modelcontextprotocol/ext-apps@2.0.4/app-bridge ESM, 25 base GenUI tags, & 4 Skills intact', () => {
  assert.equal(typeof AppBridge, 'function');
  assert.equal(typeof PostMessageTransport, 'function');
  assert.equal(EXT_APPS_SDK_VERSION, '2.0.4');
  assert.equal(Object.keys(GU_CAT).length, 25, '25 base GenUI tags preserved');

  for (const skill of ['add-app-to-server', 'convert-web-app', 'create-mcp-app', 'migrate-oai-app']) {
    if (!pairedLayout) assert.ok(fs.existsSync(path.join(backendRoot, `.claude/skills/${skill}/SKILL.md`)));
    assert.ok(fs.existsSync(path.join(backendRoot, `plugins/mcp-apps-official/skills/${skill}/SKILL.md`)));
  }

  const localized = prepareStandardMcpAppHtml({
    html: '<html><head></head><body><script type="module">import { App } from "https://unpkg.com/@modelcontextprotocol/ext-apps@0.4.0/app-with-deps";</script></body></html>',
    doc: { defaultView: { location: { origin: 'http://127.0.0.1:18261' } } },
  });
  assert.ok(localized.includes('http://127.0.0.1:18261/web/vendor/ext-apps/app-with-deps.mjs'));

  const hostStyles = createMimiHostStyles();
  const parsedCtx = McpUiHostContextSchema.parse(hostStyles);
  assert.equal(parsedCtx.theme, 'light');
  assert.equal('--color-accent' in (parsedCtx.styles?.variables || {}), false);
});

test('Standard AppBridge inside GenUI mountPluginAppContainer handles handshake, MGRS tool/resource calls, displayMode & revoke', async () => {
  const { doc, win, root, restore } = makeMiniDOM();
  try {
  const httpCalls = [];
  const guestReceived = [];
  let guestWin = null;
  guestWin = {
    postMessage(msg) {
      guestReceived.push(msg);
    },
  };

  const ctx = {
    doc,
    async http(url, opts) {
      httpCalls.push({ url, body: opts?.body });
      if (url === '/api/features/plugins/invoke') {
        return {
          capability_result: {
            status: 'ok',
            data: { content: [{ type: 'text', text: 'CPU 12%' }], structuredContent: { cpu: 12 } },
          },
        };
      }
      if (url === '/api/features/plugins/apps/resource') {
        return { contents: [{ uri: 'videos://bunny-1mb', mimeType: 'video/mp4', blob: 'AQID' }] };
      }
      return { ok: true };
    },
  };

  const inst = mountPluginAppContainer(root, {
    descriptor: {
      protocol: 'ext-apps/2.0',
      name: '预算分配看板',
      resource: { uri: 'ui://budget-allocator/mcp-app.html', text: '<!doctype html><html><head></head><body>OK</body></html>' },
    },
    scope: {
      plugin_id: 'mcp.ext-budget-allocator',
      server_id: 'budget-allocator',
      tool_name: 'get-budget-data',
      session_id: 's1',
      run_id: 'r1',
      generation: 1,
      version: '2.0.4',
    },
    bridgeGranted: true,
    ctx,
    toolInput: { stage: 'growth' },
    toolResult: { content: [{ type: 'text', text: '{"ok":true}' }] },
    extAppMeta: {
      is_demo_dataset: true,
      data_nature: 'demo_dataset',
      data_disclaimer_zh: '官方演示数据集（Demo Data）',
    },
    createContentWindow: () => guestWin,
  });

  assert.equal(inst.mode, 'ext_app_bridge');
  assert.ok(inst.element.querySelector('[data-demo-dataset-disclosure="true"]'), 'Demo data badge displayed');
  const details = inst.element.querySelector('[data-plugin-technical-details]');
  assert.ok(details, 'Technical disclosure exists');
  assert.equal(details.getAttribute('open'), null, 'Technical details start collapsed');
  assert.ok(details.querySelector('[data-plugin-attribution]'));
  assert.ok(details.querySelector('[data-origin-attribution]'));
  assert.equal(details.querySelector('[data-demo-dataset-disclosure="true"]'), null);
  assert.ok(inst.element.querySelector('[data-plugin-app-act="revoke"]'));


  // Flush connect promise
  await new Promise(r => setTimeout(r, 10));

  // 1. Simulate official guest sending `ui/initialize`
  win.dispatchMessage({
    jsonrpc: '2.0',
    id: 1,
    method: 'ui/initialize',
    params: {
      appInfo: { name: 'budget-allocator', version: '2.0.4' },
      appCapabilities: {},
      protocolVersion: '2026-01-26',
    },
  }, guestWin);
  await new Promise(r => setTimeout(r, 15));
  const initReply = guestReceived.find(m => m.id === 1);
  assert.ok(initReply?.result?.hostContext?.theme === 'light');

  // 2. Simulate guest `ui/notifications/initialized` -> host pushes toolInput & toolResult
  win.dispatchMessage({ jsonrpc: '2.0', method: 'ui/notifications/initialized', params: {} }, guestWin);
  await new Promise(r => setTimeout(r, 20));
  assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-input'));
  assert.ok(guestReceived.some(m => m.method === 'ui/notifications/tool-result'));
  assert.equal(inst.element.querySelector('[data-plugin-app-badge]').textContent, '已就绪');

  // 3. Simulate guest `tools/call` -> MGRS `/api/features/plugins/invoke`
  win.dispatchMessage({
    jsonrpc: '2.0',
    id: 2,
    method: 'tools/call',
    params: { name: 'get-budget-data', arguments: { stage: 'seed' } },
  }, guestWin);
  await new Promise(r => setTimeout(r, 20));
  assert.ok(httpCalls.some(c => c.url === '/api/features/plugins/invoke' && c.body.raw_tool_name === 'get-budget-data'));

  // 4. Simulate guest `resources/read` -> MGRS `/api/features/plugins/apps/resource`
  win.dispatchMessage({
    jsonrpc: '2.0',
    id: 3,
    method: 'resources/read',
    params: { uri: 'videos://bunny-1mb' },
  }, guestWin);
  await new Promise(r => setTimeout(r, 20));
  assert.ok(httpCalls.some(c => c.url === '/api/features/plugins/apps/resource' && c.body.uri === 'videos://bunny-1mb'));

  // 5. Simulate fullscreen request
  win.dispatchMessage({
    jsonrpc: '2.0',
    id: 4,
    method: 'ui/request-display-mode',
    params: { mode: 'fullscreen' },
  }, guestWin);
  await new Promise(r => setTimeout(r, 15));
  assert.ok(inst.element.classList.contains('is-fullscreen'));

  // 6. Revoke stops bridge & calls backend revoke
  await inst.revoke('test_revoke');
  assert.ok(httpCalls.some(c => c.url === '/api/features/plugins/apps/revoke'));
  } finally {
    restore();
  }
});

test('Standard MCP App nested frames are blocked unless the declared origin is host-approved', () => {
  const html = '<html><head></head><body>Demo</body></html>';
  assert.match(prepareStandardMcpAppHtml({ html }), /frame-src 'none';/);
  const csp = { frameDomains: ['https://maps.example', 'https://other.example'] };
  assert.match(prepareStandardMcpAppHtml({ html, csp }), /frame-src 'none';/);
  const approved = prepareStandardMcpAppHtml({
    html, csp, approvedFrameOrigins: ['https://maps.example', 'https://unused.example'],
  });
  assert.match(approved, /frame-src https:\/\/maps\.example;/);
  assert.doesNotMatch(approved, /other\.example|unused\.example/);
});

test('Standard AppBridge oncalltool sends deterministic request_id, expected_generation & chat_app_receipt; double-clicks deduplicate with side-effect count == 1', async () => {
  const { doc, win, restore } = makeMiniDOM();
  try {
    const iframe = doc.createElement('iframe');
    const guestReceived = [];
    const guestWin = { postMessage(msg) { guestReceived.push(msg); } };
    iframe.contentWindow = guestWin;

    const seenRequests = new Map();
    let sideEffectCount = 0;
    const invokeCalls = [];

    const ctx = {
      doc,
      async http(url, opts) {
        assert.equal(url, '/api/features/plugins/invoke');
        invokeCalls.push(opts.body);
        const rid = opts.body.request_id;
        assert.ok(typeof rid === 'string' && rid.startsWith('mcp-req-'));
        assert.equal(opts.body.expected_generation, 7);
        assert.equal(opts.body.message_id, '42');
        assert.equal(opts.body.chat_app_receipt, 'rcpt-xyz');
        if (seenRequests.has(rid)) {
          return { deduplicated: true, capability_result: { status: 'ok', data: seenRequests.get(rid) } };
        }
        sideEffectCount += 1;
        const resultData = { content: [{ type: 'text', text: `applied:${opts.body.arguments.amount}` }], structuredContent: { count: sideEffectCount } };
        seenRequests.set(rid, resultData);
        return { deduplicated: false, capability_result: { status: 'ok', data: resultData } };
      },
    };

    const mounted = mountStandardMcpAppBridge({
      iframe,
      win,
      doc,
      ctx,
      scope: {
        plugin_id: 'mcp.ext-budget',
        server_id: 'ext-budget',
        tool_name: 'apply_budget',
        session_id: 's-chat',
        run_id: 'r-chat',
        generation: 7,
        message_id: '42',
        chat_app_receipt: 'rcpt-xyz',
      },
      initialToolInput: { amount: 100 },
      initialToolResult: { content: [{ type: 'text', text: 'initial:100' }] },
      interactionReceipts: [
        { request_id: 'req-prev', tool_input: { amount: 150 }, tool_result: { content: [{ type: 'text', text: 'replayed:150' }] } },
      ],
      resource: { text: '<!doctype html><html><head></head><body>OK</body></html>' },
    });

    await new Promise(r => setTimeout(r, 10));
    win.dispatchMessage({
      jsonrpc: '2.0',
      id: 1,
      method: 'ui/initialize',
      params: { appInfo: { name: 'ext-budget', version: '2.0.4' }, appCapabilities: {}, protocolVersion: '2026-01-26' },
    }, guestWin);
    await new Promise(r => setTimeout(r, 15));
    win.dispatchMessage({ jsonrpc: '2.0', method: 'ui/notifications/initialized', params: {} }, guestWin);
    await new Promise(r => setTimeout(r, 20));

    // Hydration sends initialToolInput, initialToolResult, and interactionReceipts with 0 tools/call
    assert.equal(invokeCalls.length, 0);
    const toolInputs = guestReceived.filter(m => m.method === 'ui/notifications/tool-input');
    const toolResults = guestReceived.filter(m => m.method === 'ui/notifications/tool-result');
    assert.equal(toolInputs.length, 1);
    assert.deepEqual(toolInputs[0].params.arguments, { amount: 100 });
    assert.equal(toolResults.length, 2);
    assert.equal(toolResults[0].params.content[0].text, 'initial:100');
    assert.equal(toolResults[1].params.content[0].text, 'replayed:150');

    // Double-click / retry with identical args emits identical deterministic request_id
    win.dispatchMessage({
      jsonrpc: '2.0',
      id: 2,
      method: 'tools/call',
      params: { name: 'apply_budget', arguments: { amount: 250 } },
    }, guestWin);
    win.dispatchMessage({
      jsonrpc: '2.0',
      id: 3,
      method: 'tools/call',
      params: { name: 'apply_budget', arguments: { amount: 250 } },
    }, guestWin);
    await new Promise(r => setTimeout(r, 25));

    assert.equal(invokeCalls.length, 2);
    assert.equal(invokeCalls[0].request_id, invokeCalls[1].request_id);
    assert.equal(sideEffectCount, 1, 'double-click deduplicates to side-effect count == 1');

    // Distinct args produce a distinct deterministic request_id
    win.dispatchMessage({
      jsonrpc: '2.0',
      id: 4,
      method: 'tools/call',
      params: { name: 'apply_budget', arguments: { amount: 500 } },
    }, guestWin);
    await new Promise(r => setTimeout(r, 20));
    assert.equal(invokeCalls.length, 3);
    assert.notEqual(invokeCalls[2].request_id, invokeCalls[0].request_id);
    assert.equal(sideEffectCount, 2);

    const directReqId = buildStandardAppRequestId({
      pluginId: 'mcp.ext-budget',
      toolName: 'apply_budget',
      sessionId: 's-chat',
      runId: 'r-chat',
      generation: 7,
      seq: 1,
      args: { amount: 250 },
    });
    assert.equal(invokeCalls[0].request_id, directReqId);

    mounted.dispose();
  } finally {
    restore();
  }
});

test('createMimiHostStyles reads --page/--sheet CSS vars, guards optional DOM properties, and passes McpUiHostContextSchema', () => {
  const darkVars = {
    '--page': '#000000',
    '--sheet': 'rgba(13, 16, 22, 0.96)',
    '--mist': '#1C1C1C',
    '--mist-2': '#22272F',
    '--ink': '#FFFFFF',
    '--ink-2': '#B0B5BD',
    '--ink-3': '#8E95A0',
    '--line': 'rgba(255, 255, 255, 0.10)',
    '--accent': '#72246C',
  };
  const darkDoc = {
    documentElement: { getAttribute: k => (k === 'data-theme' ? 'dark' : null) },
    defaultView: {
      getComputedStyle: () => ({ getPropertyValue: name => darkVars[name] || '' }),
    },
  };
  const darkHost = createMimiHostStyles(darkDoc);
  const parsedDark = McpUiHostContextSchema.parse(darkHost);
  assert.equal(parsedDark.theme, 'dark');
  assert.equal(parsedDark.styles?.variables?.['--color-background-primary'], '#000000');
  assert.equal(parsedDark.styles?.variables?.['--color-background-secondary'], '#1C1C1C');
  assert.equal(parsedDark.styles?.variables?.['--color-ring-primary'], '#72246C');
  assert.equal('--color-accent' in (parsedDark.styles?.variables || {}), false);

  const sheetFallbackDoc = {
    documentElement: { getAttribute: k => (k === 'data-theme' ? 'dark' : null) },
    defaultView: {
      getComputedStyle: () => ({ getPropertyValue: name => (name === '--sheet' ? '#0D1016' : '') }),
    },
  };
  const sheetHost = createMimiHostStyles(sheetFallbackDoc);
  assert.equal(sheetHost.styles.variables['--color-background-primary'], '#0D1016');

  const partialDoc = { documentElement: { getAttribute: () => 'dark' } };
  const fallbackHost = createMimiHostStyles(partialDoc);
  const parsedFallback = McpUiHostContextSchema.parse(fallbackHost);
  assert.equal(parsedFallback.theme, 'dark');
  assert.equal(parsedFallback.styles?.variables?.['--color-background-primary'], '#0D1016');
  assert.equal(parsedFallback.styles?.variables?.['--color-background-secondary'], '#14171F');
  assert.equal('--color-accent' in (parsedFallback.styles?.variables || {}), false);
});

test('prepareStandardMcpAppHtml injects dark/light data-theme, color-scheme, and :root host variables while keeping CSP intact', () => {
  const darkVars = {
    '--page': '#000000',
    '--mist': '#171A21',
    '--ink': '#F5F5F5',
    '--line': 'rgba(255, 255, 255, 0.10)',
    '--accent': '#8FA6FF',
  };
  const darkDoc = {
    documentElement: { getAttribute: k => (k === 'data-theme' ? 'dark' : null) },
    defaultView: {
      location: { origin: 'http://127.0.0.1:18261' },
      getComputedStyle: () => ({ getPropertyValue: name => darkVars[name] || '' }),
    },
  };
  const hostStyles = createMimiHostStyles(darkDoc);
  const prepared = prepareStandardMcpAppHtml({
    html: '<!doctype html><html lang="en" data-theme="light"><head><title>App</title></head><body><main class="card">Hi</main></body></html>',
    doc: darkDoc,
    hostStyles,
  });
  assert.match(prepared, /<html lang="en" data-theme="dark">/);
  assert.match(prepared, /<meta http-equiv="Content-Security-Policy"/);
  assert.match(prepared, /<meta name="color-scheme" content="dark">/);
  assert.match(prepared, /<style data-mimi-host-theme="true">/);
  assert.match(prepared, /--mimi-theme:\s*dark;/);
  assert.match(prepared, /--color-background-primary:\s*#000000;/);
  assert.match(prepared, /html,\s*body\s*\{\s*color-scheme:\s*dark;\s*background:\s*var\(--color-background-primary\);\s*color:\s*var\(--color-text-primary\);/);
  assert.match(prepared, /@media all\s*\{[\s\S]*html\[data-theme="dark"\]/);

  const fragment = prepareStandardMcpAppHtml({
    html: '<div>Fragment</div>',
    hostStyles: { theme: 'light', styles: { variables: { '--color-background-primary': '#F2F3F7' } } },
  });
  assert.match(fragment, /<html data-theme="light">/);
  assert.match(fragment, /<meta name="color-scheme" content="light">/);
  assert.match(fragment, /--color-background-primary:\s*#F2F3F7;/);
});

test('mountStandardMcpAppBridge injects initial dark theme into srcdoc and observes data-theme, data-brand, data-color-theme', async () => {
  const { doc, win, restore } = makeMiniDOM();
  try {
    let currentTheme = 'dark';
    let currentAccent = '#8FA6FF';
    let currentPage = '#000000';
    doc.documentElement = {
      getAttribute(k) {
        if (k === 'data-theme') return currentTheme;
        if (k === 'data-color-theme') return currentAccent === '#72246C' ? 'quiet-violet' : 'mist-blue';
        return null;
      },
    };
    win.getComputedStyle = () => ({
      getPropertyValue(name) {
        if (name === '--page') return currentPage;
        if (name === '--accent') return currentAccent;
        if (name === '--mist') return '#171A21';
        if (name === '--ink') return '#F5F5F5';
        return '';
      },
    });

    const observedTargets = [];
    let observerCallback = null;
    win.MutationObserver = class {
      constructor(cb) { observerCallback = cb; }
      observe(target, opts) { observedTargets.push({ target, opts }); }
      disconnect() {}
    };

    const iframe = doc.createElement('iframe');
    const guestReceived = [];
    const guestWin = { postMessage(msg) { guestReceived.push(msg); } };
    iframe.contentWindow = guestWin;

    const mounted = mountStandardMcpAppBridge({
      iframe,
      win,
      doc,
      scope: { plugin_id: 'mcp.say-server', server_id: 'say-server', tool_name: 'say' },
      resource: { text: '<!doctype html><html><head></head><body>OK</body></html>' },
    });

    await new Promise(r => setTimeout(r, 15));
    const srcdoc = iframe.getAttribute('srcdoc');
    assert.match(srcdoc, /<html\s+data-theme="dark">/);
    assert.match(srcdoc, /--color-background-primary:\s*#000000;/);
    assert.equal(observedTargets.length, 1);
    assert.deepEqual(observedTargets[0].opts.attributeFilter, ['data-theme', 'data-brand', 'data-color-theme']);

    win.dispatchMessage({
      jsonrpc: '2.0',
      id: 1,
      method: 'ui/initialize',
      params: { appInfo: { name: 'say-server', version: '2.0.4' }, appCapabilities: {}, protocolVersion: '2026-01-26' },
    }, guestWin);
    await new Promise(r => setTimeout(r, 15));
    win.dispatchMessage({ jsonrpc: '2.0', method: 'ui/notifications/initialized', params: {} }, guestWin);
    await new Promise(r => setTimeout(r, 15));

    currentTheme = 'light';
    currentPage = '#F2F3F7';
    currentAccent = '#72246C';
    observerCallback([{ attributeName: 'data-color-theme' }]);
    await new Promise(r => setTimeout(r, 15));

    const ctxChange = guestReceived.find(m => m.method === 'ui/notifications/host-context-changed');
    assert.ok(ctxChange, 'Expected host-context-changed notification on data-color-theme/data-theme mutation');
    assert.equal(ctxChange.params.theme, 'light');
    assert.equal(ctxChange.params.styles.variables['--color-background-primary'], '#F2F3F7');
    assert.equal(ctxChange.params.styles.variables['--color-ring-primary'], '#72246C');
    McpUiHostContextSchema.parse(ctxChange.params);

    mounted.dispose();
  } finally {
    restore();
  }
});
