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
