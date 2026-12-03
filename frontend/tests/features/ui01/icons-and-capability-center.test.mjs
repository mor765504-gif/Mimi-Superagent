import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  resolveIcon,
  renderIconHTML,
  createIconElement,
  sanitizeSvgMarkup,
} from '../../../web/shared/icons/resolve.js';
import {
  buildCapabilityCatalog,
  resolveProviderAvailability,
} from '../../../web/shared/capabilities/catalog.js';
import { mountCapabilityCenter } from '../../../web/shell/capability-center.js';

const REPO_ROOT = path.resolve(import.meta.dirname ?? import.meta.dir, '../../../..');
const ICONS_ROOT = path.join(REPO_ROOT, 'frontend/web/assets/icons');
const CAP_CSS_PATH = path.join(REPO_ROOT, 'frontend/web/shared/capabilities/capability-center.css');

function createMinimalModalDom() {
  const listeners = new Map();
  const makeNode = (tag = 'div') => ({
    tagName: tag.toUpperCase(),
    id: '',
    className: '',
    hidden: false,
    open: false,
    inert: false,
    textContent: '',
    innerHTML: '',
    style: {},
    dataset: {},
    attrs: new Map(),
    children: [],
    setAttribute(k, v) { this.attrs.set(k, String(v)); },
    getAttribute(k) { return this.attrs.get(k) ?? null; },
    hasAttribute(k) { return this.attrs.has(k); },
    removeAttribute(k) { this.attrs.delete(k); },
    append(...nodes) { this.children.push(...nodes); },
    prepend(...nodes) { this.children.unshift(...nodes); },
    remove() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
    addEventListener() {},
    removeEventListener() {},
    contains() { return true; },
    querySelector() { return null; },
  });

  const view = {};
  const tools = makeNode('div');
  const root = {
    inert: false,
    ownerDocument: null,
    querySelector: sel => (sel === '.head .tools' ? tools : null),
  };
  const doc = {
    documentElement: {
      lang: 'zh-CN',
      getAttribute: () => 'light',
    },
    defaultView: view,
    activeElement: null,
    body: makeNode('body'),
    createElement: tag => makeNode(tag),
    addEventListener(type, fn) { listeners.set(type, fn); },
    removeEventListener(type) { listeners.delete(type); },
  };
  root.ownerDocument = doc;
  return { doc, root, view, tools, listeners };
}

test('UI01 Static Icon Pack: manifest, NOTICE, and all sanitized SVG files exist without unsafe constructs', () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(ICONS_ROOT, 'manifest.json'), 'utf8'));
  const notice = fs.readFileSync(path.join(ICONS_ROOT, 'NOTICE.md'), 'utf8');
  assert.ok(notice.includes('05260484d9f4de68f90cc87a634ae68fa4043efd'));
  assert.ok(notice.includes('926287a24607a7e814514e2b99dc6742551a3cf1'));
  assert.ok(notice.includes('d912cb423d7822204e40ecd9f1d043c870fb8676'));

  for (const group of ['brand', 'system']) {
    for (const [id, entry] of Object.entries(manifest[group])) {
      const diskPath = path.join(REPO_ROOT, 'frontend', entry.path);
      assert.ok(fs.existsSync(diskPath), `Missing SVG file for ${group}/${id}: ${diskPath}`);
      const svg = fs.readFileSync(diskPath, 'utf8');
      assert.ok(svg.includes('<svg'), `Invalid SVG root for ${group}/${id}`);
      assert.equal(/<script|foreignObject|\son[a-z]+=|javascript:|data:text\/html/i.test(svg), false, `Unsafe construct in ${group}/${id}`);
    }
  }
});

test('UI01 Icon Resolution 4-Tier Priority & XSS Rejection', () => {
  // Tier 1: Trusted MCP inline SVG metadata
  const mcpSafe = resolveIcon({
    id: 'wecom',
    name: 'WeCom MCP',
    mcp_icons: [{ svg: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="#6A1B9A"/></svg>' }],
  });
  assert.equal(mcpSafe.source, 'mcp_metadata');
  assert.ok(mcpSafe.inlineSvg.includes('<circle'));
  assert.equal(mcpSafe.brandColorPreserved, true);

  // Tier 1 XSS rejection -> falls back to Tier 2 local brand SVG
  const mcpUnsafe = resolveIcon({
    id: 'wecom',
    name: 'WeCom Evil',
    mcp_icons: [
      { svg: '<svg onload="alert(1)"><script>alert(1)</script></svg>' },
      { svg: '<svg><foreignObject><div>xss</div></foreignObject></svg>' },
      { src: 'javascript:alert(1)' },
      { src: 'data:text/html,<script>alert(1)</script>' },
      { svg: '<svg><use href="https://evil.example/a.svg#x"/></svg>' },
    ],
  });
  assert.equal(mcpUnsafe.source, 'brand_local');
  assert.equal(mcpUnsafe.src, '/web/assets/icons/brand/wecom.svg');
  assert.equal(mcpUnsafe.brandColorPreserved, true);

  // sanitizeSvgMarkup strips dangerous payloads directly
  const cleaned = sanitizeSvgMarkup('<svg onload="x()"><script>bad()</script><rect width="10" height="10"/></svg>');
  assert.equal(cleaned, '<svg><rect width="10" height="10"/></svg>');

  // Tier 2: Providers & External Agents from actual catalogs
  assert.equal(resolveIcon('deepseek').src, '/web/assets/icons/brand/deepseek.svg');
  assert.equal(resolveIcon('claude-code').src, '/web/assets/icons/brand/claudecode.svg');
  assert.equal(resolveIcon('codex').src, '/web/assets/icons/brand/openai.svg');
  assert.equal(resolveIcon('tencent_docs').src, '/web/assets/icons/brand/tencent_docs.svg');

  // Tier 3: Trusted cached favicon (rejects credentials & javascript:)
  const cachedOk = resolveIcon({
    id: 'custom_notion',
    name: 'Custom Site',
    cached_favicon_url: 'https://example.com/favicon.ico',
  });
  assert.equal(cachedOk.source, 'cached_favicon');
  assert.equal(cachedOk.src, 'https://example.com/favicon.ico');

  const cachedCredsRejected = resolveIcon({
    id: 'custom_site',
    name: 'Cred Site',
    category: 'docs',
    cached_favicon_url: 'https://user:secret@example.com/favicon.ico',
  });
  assert.equal(cachedCredsRejected.source, 'system_fallback');
  assert.equal(cachedCredsRejected.src, '/web/assets/icons/system/docs.svg');
  assert.equal(cachedCredsRejected.brandColorPreserved, false);

  // Tier 4: Offline Lucide system fallback
  const sysFallback = resolveIcon({ id: 'unknown_tool', category: 'search' });
  assert.equal(sysFallback.source, 'system_fallback');
  assert.equal(sysFallback.src, '/web/assets/icons/system/search.svg');
  assert.equal(sysFallback.brandColorPreserved, false);

  // HTML & DOM rendering helpers
  const html = renderIconHTML('bilibili', { size: 22 });
  assert.ok(html.includes('/web/assets/icons/brand/bilibili.svg'));
  assert.ok(html.includes('data-brand-color="true"'));
  const { doc } = createMinimalModalDom();
  const el = createIconElement(doc, {
    id: 'wecom',
    name: 'WeCom MCP',
    mcp_icons: [{ svg: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="#6A1B9A"/></svg>' }],
  }, { size: 20 });
  assert.equal(el.getAttribute('data-icon-source'), 'mcp_metadata');
});

test('UI01 Zero Eager Network Requests on mountCapabilityCenter and resolveIcon', () => {
  const originalFetch = globalThis.fetch;
  let fetchCount = 0;
  globalThis.fetch = async () => {
    fetchCount += 1;
    throw new Error('Unexpected eager fetch');
  };

  try {
    resolveIcon('wecom');
    resolveIcon('deepseek');
    resolveIcon({ id: 'unknown', category: 'tool' });
    buildCapabilityCatalog('cn');
    buildCapabilityCatalog('global');

    const { root } = createMinimalModalDom();
    const httpCalls = [];
    const center = mountCapabilityCenter({
      root,
      ui: { toast() {} },
      on: () => () => {},
      emit: () => {},
      http: async path => {
        httpCalls.push(path);
        return {};
      },
    });
    assert.equal(httpCalls.length, 0);
    assert.equal(fetchCount, 0);
    center.dispose();
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('UI01 Capability Center CSS: CUHK purple, 5-column grid & narrow breakpoints', () => {
  const css = fs.readFileSync(CAP_CSS_PATH, 'utf8');
  assert.ok(css.includes('--cuhk-purple: #6A1B9A'));
  assert.ok(css.includes('--cuhk-purple: #B388FF'));
  assert.ok(css.includes('grid-template-columns: repeat(5, minmax(0, 1fr))'));
  assert.ok(css.includes('@media (max-width: 980px)'));
  assert.ok(css.includes('@media (max-width: 620px)'));
  assert.ok(css.includes('@media (max-width: 420px)'));
  assert.ok(css.includes('[data-connection-state="EXPIRED"]'));
  assert.ok(css.includes('[data-connection-state="REVOKED"]'));
});

test('UI01 Capability Center: brand icons, batch select, and all availability/connection visual states', async () => {
  const { doc, root } = createMinimalModalDom();
  const center = mountCapabilityCenter({
    root,
    ui: { toast() {} },
    on: () => () => {},
    emit: () => {},
    http: async path => {
      if (path.startsWith('/api/features/capabilities/catalog')) {
        return {
          entries: buildCapabilityCatalog(path.includes('preset=global') ? 'global' : 'cn', {
            runtimeVerifications: {
              wecom: true,
              tencent_docs: true,
              tencent_cos: true,
              bilibili: false,
              feishu: true,
            },
            authStatuses: {
              wecom: { state: 'AUTHORIZED', receipt_ref: 'rcpt-wecom' },
              tencent_docs: { state: 'EXPIRED', receipt_ref: 'rcpt-docs' },
              tencent_cos: { state: 'REVOKED', receipt_ref: 'rcpt-cos' },
              feishu: { state: 'AUTH_REQUIRED' },
            },
            disabledIds: new Set(['zotero']),
          }),
        };
      }
      return {};
    },
  });

  try {
    center.open('cn');
    await new Promise(r => setImmediate(r));

    const dialog = doc.body.children.find(n => n.id === 'mimi-capability-center');
    assert.ok(dialog, 'Capability Center dialog mounted');

    // Brand icons rendered in cards
    assert.ok(dialog.innerHTML.includes('/web/assets/icons/brand/wecom.svg'));
    assert.ok(dialog.innerHTML.includes('/web/assets/icons/brand/tencent_docs.svg'));
    assert.ok(dialog.innerHTML.includes('/web/assets/icons/brand/tencent_cos.svg'));
    assert.ok(dialog.innerHTML.includes('/web/assets/icons/brand/bilibili.svg'));

    // Visual states: READY, EXPIRED, REVOKED, AUTH_REQUIRED, UNVERIFIED, DISABLED
    assert.ok(dialog.innerHTML.includes('data-availability="READY"'));
    assert.ok(dialog.innerHTML.includes('data-connection-state="EXPIRED"'));
    assert.ok(dialog.innerHTML.includes('data-connection-state="REVOKED"'));
    assert.ok(dialog.innerHTML.includes('data-availability="AUTH_REQUIRED"'));
    assert.ok(dialog.innerHTML.includes('data-availability="UNVERIFIED"'));
    assert.ok(dialog.innerHTML.includes('data-availability="DISABLED"'));

    // Honesty invariant: unverified bilibili is NEVER READY
    assert.equal(
      resolveProviderAvailability({ enabled: true, official_mcp_verified: false, auth_state: 'AUTHORIZED' }),
      'UNVERIFIED',
    );

    // Batch select & clear selection
    center.selectAllEnabled();
    const snapAll = center.snapshot();
    assert.ok(snapAll.selected.includes('wecom'));
    assert.equal(snapAll.selected.includes('zotero'), false, 'Disabled item excluded from batch select');
    assert.ok(dialog.innerHTML.includes('data-cap-queue-row="wecom"'));
    assert.ok(dialog.innerHTML.includes('/web/assets/icons/brand/wecom.svg'));

    center.clearSelection();
    assert.deepEqual(center.snapshot().selected, []);
  } finally {
    center.dispose();
  }
});

test('UI01 Revoke Honesty & Cached Favicon Fallback: failed host revoke never marks REVOKED', async () => {
  const { doc, root } = createMinimalModalDom();
  const toasts = [];
  const center = mountCapabilityCenter({
    root,
    ui: { toast(msg) { toasts.push(msg); } },
    on: () => () => {},
    emit: () => {},
    dispatch: async () => { throw new Error('disconnect failed'); },
    http: async path => {
      if (path.startsWith('/api/features/capabilities/auth/revoke')) {
        const err = new Error('server error');
        err.status = 500;
        throw err;
      }
      return {
        entries: buildCapabilityCatalog('cn', {
          runtimeVerifications: { tencent_docs: true },
          authStatuses: { tencent_docs: { state: 'AUTHORIZED', receipt_ref: 'rcpt-docs' } },
        }),
      };
    },
  });

  try {
    center.open('cn');
    await new Promise(r => setImmediate(r));
    center.selectProvider('tencent_docs');
    await center.revokeProvider('tencent_docs');
    const docsItem = center.snapshot().entries.find(e => e.id === 'tencent_docs');
    assert.equal(docsItem.connection.state, 'AUTHORIZED', 'Failed revoke must preserve prior AUTHORIZED state');
    assert.equal(docsItem.availability, 'READY');
    assert.ok(toasts.some(t => /server error|失败|failed/i.test(t)));

    // Cached favicon provides fallbackSrc
    const icon = resolveIcon({ id: 'unknown-site', category: 'search', cached_favicon_url: 'https://example.com/favicon.ico' });
    assert.equal(icon.source, 'cached_favicon');
    assert.equal(icon.fallbackSrc, '/web/assets/icons/system/search.svg');
    assert.equal(icon.monochrome, false);

    // Dark-mode monochrome icon tagging
    assert.equal(resolveIcon('github').monochrome, true);
    assert.equal(resolveIcon('claude').monochrome, false);
    assert.equal(resolveIcon('reasoning').monochrome, true);
    const ghHtml = renderIconHTML('github');
    const claudeHtml = renderIconHTML('claude');
    assert.ok(ghHtml.includes('data-icon-monochrome="true"'));
    assert.ok(!claudeHtml.includes('data-icon-monochrome="true"'));
  } finally {
    center.dispose();
  }
});
