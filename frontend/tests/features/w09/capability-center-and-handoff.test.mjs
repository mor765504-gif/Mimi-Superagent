import test from 'node:test';
import assert from 'node:assert/strict';
import {
  resolveProviderAvailability,
  buildCapabilityCatalog,
  queryConnectionStatus,
} from '../../../web/shared/capabilities/catalog.js';
import { mountCapabilityCenter } from '../../../web/shell/capability-center.js';
import {
  sanitizeOrigin,
  sanitizeHandoffPayload,
  createBrowserHandoffController,
  renderHandoffCardHTML,
} from '../../../web/shared/browser_runtime/handoff.js';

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
    documentElement: { lang: 'zh-CN' },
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

test('W09 SEAM-04: CN preset prioritizes Tencent services ahead of selectable alternatives; Global preset switches cleanly', () => {
  const cn = buildCapabilityCatalog('cn');
  const cnIds = cn.map(e => e.id);
  assert.deepEqual(cnIds.slice(0, 4), ['wecom', 'tencent_docs', 'tencent_cos', 'bilibili']);
  assert.ok(cnIds.includes('feishu'), 'Feishu remains selectable as an alternative in CN preset');
  assert.ok(cnIds.indexOf('wecom') < cnIds.indexOf('feishu'));
  assert.ok(cnIds.indexOf('tencent_docs') < cnIds.indexOf('feishu'));
  assert.equal(cn.find(e => e.id === 'wecom').tencent_prioritized, true);
  assert.equal(cn.find(e => e.id === 'feishu').tencent_prioritized, false);

  const global = buildCapabilityCatalog('global');
  const globalIds = global.map(e => e.id);
  assert.deepEqual(globalIds.slice(0, 4), ['gmail', 'calendar', 'github', 'youtube']);
  assert.ok(globalIds.includes('zotero') && cnIds.includes('zotero'), 'both-preset entries appear in CN and Global');
});

test('W09 SEAM-04 Honesty Invariant: unverified or disabled providers NEVER become READY even if authorized', () => {
  assert.equal(resolveProviderAvailability({ enabled: true, official_mcp_verified: false, auth_state: 'AUTHORIZED' }), 'UNVERIFIED');
  assert.equal(resolveProviderAvailability({ enabled: false, official_mcp_verified: true, auth_state: 'AUTHORIZED' }), 'DISABLED');
  assert.equal(resolveProviderAvailability({ enabled: true, official_mcp_verified: true, auth_state: 'AUTH_REQUIRED' }), 'AUTH_REQUIRED');
  assert.equal(resolveProviderAvailability({ enabled: true, official_mcp_verified: true, auth_state: 'REVOKED' }), 'AUTH_REQUIRED');
  assert.equal(resolveProviderAvailability({ enabled: true, official_mcp_verified: true, auth_state: 'AUTHORIZED' }), 'READY');

  // Catalog level check: authorized without runtime verification stays UNVERIFIED
  const unverifiedAuthorized = buildCapabilityCatalog('cn', {
    runtimeVerifications: { wecom: false, tencent_docs: true },
    authStatuses: {
      wecom: { state: 'AUTHORIZED', receipt_ref: 'rcpt-wecom' },
      tencent_docs: { state: 'AUTHORIZED', receipt_ref: 'rcpt-docs' },
    },
  });
  assert.equal(unverifiedAuthorized.find(e => e.id === 'wecom').availability, 'UNVERIFIED');
  assert.equal(unverifiedAuthorized.find(e => e.id === 'tencent_docs').availability, 'READY');
});

test('W09 SEAM-04 Shared Auth Coordination: official Google shared auth merges with distinct consumer receipts; non-official never merges', () => {
  const authStatuses = {
    google: { state: 'AUTHORIZED', official_shared_auth: true, receipt_ref: 'goog-oauth-99' },
    fake_shared: { state: 'AUTHORIZED', official_shared_auth: true, receipt_ref: 'fake-1' },
  };
  const gmail = queryConnectionStatus('gmail', { authStatuses, sharedAuthProvider: 'google' });
  const calendar = queryConnectionStatus('calendar', { authStatuses, sharedAuthProvider: 'google' });
  assert.equal(gmail.state, 'AUTHORIZED');
  assert.equal(calendar.state, 'AUTHORIZED');
  assert.equal(gmail.receipt_ref, 'gmail:goog-oauth-99');
  assert.equal(calendar.receipt_ref, 'calendar:goog-oauth-99');
  assert.notEqual(gmail.receipt_ref, calendar.receipt_ref);
  assert.equal(calendar.manual_fallback_url, 'mimi://settings/connections/google');

  // Non-official shared_auth_provider is never merged
  const github = queryConnectionStatus('github', { authStatuses, sharedAuthProvider: 'fake_shared' });
  assert.equal(github.state, 'UNCONFIGURED');
});

test('W09 SEAM-04 Capability Center lifecycle: zero startup fetches, on-demand open, auth queue, revoke & disable', async () => {
  const { root, view } = createMinimalModalDom();
  const httpCalls = [];
  const bus = new Map();
  const ctx = {
    root,
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['s1'] },
    ui: { toast() {} },
    on(name, fn) { bus.set(name, fn); return () => bus.delete(name); },
    emit(name, payload) { bus.get(name)?.(payload); },
    dispatch: async () => ({}),
    http: async (path, opts) => {
      httpCalls.push({ path, opts });
      if (path.startsWith('/api/features/capabilities/catalog')) {
        return {
          disabled_provider_ids: [],
          entries: buildCapabilityCatalog(path.includes('preset=global') ? 'global' : 'cn', {
            runtimeVerifications: { wecom: true, tencent_docs: false },
            authStatuses: { wecom: { state: 'AUTHORIZED', receipt_ref: 'wecom-1' } },
          }),
        };
      }
      if (path === '/api/features/capabilities/auth/resume') {
        return { official_mcp_verified: true, connection: { state: 'AUTHORIZED', receipt_ref: 'docs-rcpt-2' } };
      }
      if (path === '/api/features/capabilities/auth/revoke') {
        return { connection: { state: 'REVOKED', receipt_ref: 'wecom-1' } };
      }
      if (path.endsWith('/toggle')) return opts.body;
      return {};
    },
  };

  const center = mountCapabilityCenter(ctx);
  try {
    // Zero network requests before user opens Capability Center!
    assert.equal(httpCalls.length, 0);
    assert.equal(view.ui26CapabilityCenter, center);

    // SSE auth.required queues provider without eager HTTP calls
    bus.get('capability:auth-required')({ provider_id: 'tencent_docs', auth_mode: 'oauth', reason: 'AUTH_REQUIRED' });
    assert.equal(httpCalls.length, 0);
    assert.equal(center.snapshot().queue.some(q => q.id === 'tencent_docs'), true);

    // Opening triggers lazy on-demand catalog fetch (plus embedded plugins/ext-apps panel reads)
    center.open('cn');
    await new Promise(r => setImmediate(r));
    const requests = httpCalls.map(call => call.path);
    const catalogPath = '/api/features/capabilities/catalog?preset=cn&region=CN&q=&include_unavailable=0';
    assert.deepEqual(requests.filter(path => path.startsWith('/api/features/capabilities/')), [catalogPath]);
    assert.equal(requests.every(path => path === catalogPath || path.startsWith('/api/features/plugins/')), true);
    assert.equal(center.snapshot().entries.find(e => e.id === 'wecom').availability, 'READY');
    assert.equal(center.snapshot().entries.find(e => e.id === 'tencent_docs').availability, 'UNVERIFIED');

    // Resume verifies & authorizes tencent_docs -> READY
    await center.resumeProvider('tencent_docs');
    assert.equal(center.snapshot().entries.find(e => e.id === 'tencent_docs').availability, 'READY');

    // Revoke transitions wecom out of READY while preserving receipt_ref
    await center.revokeProvider('wecom');
    const wecomAfterRevoke = center.snapshot().entries.find(e => e.id === 'wecom');
    assert.equal(wecomAfterRevoke.availability, 'AUTH_REQUIRED');
    assert.equal(wecomAfterRevoke.connection.receipt_ref, 'wecom-1');

    // The acknowledged preference does not claim to disable runtime access.
    await center.toggleProviderEnabled('tencent_docs');
    assert.deepEqual(center.snapshot().disabled, ['tencent_docs']);
    assert.equal(center.snapshot().entries.find(e => e.id === 'tencent_docs').availability, 'READY');
  } finally {
    center.dispose();
  }
});

test('Capability Center searches one regional catalog and opens a write-only credential form', async () => {
  const { root, doc, listeners } = createMinimalModalDom();
  doc.documentElement.lang = 'en';
  const requests = [];
  const connected = {
    id: 'example-keyed', name: 'Keyed service', auth_mode: 'api_key', state: 'WAIT_AUTH',
    mcp: { connectable: true, bound: false, state: 'WAIT_AUTH' },
  };
  const center = mountCapabilityCenter({
    root,
    http: async path => {
      if (!path.startsWith('/api/features/capabilities/catalog')) return { plugins: [] };
      const params = new URL(path, 'http://localhost').searchParams;
      requests.push(Object.fromEntries(params));
      return {
        region: params.get('region'), custom_mcp_available: true,
        entries: [
          connected,
          ...(params.get('include_unavailable') === '1' ? [
            { id: 'elsewhere', name: 'Elsewhere', region_available: false, state: 'UNAVAILABLE' },
          ] : []),
        ],
      };
    },
  });
  const tick = () => new Promise(resolve => setImmediate(resolve));
  try {
    center.open();
    await tick();
    const dialog = doc.body.children[0];
    assert.match(dialog.innerHTML, /Show unavailable in my region/);
    for (const region of ['CN', 'HK', 'US', 'KR', 'SG', 'GLOBAL']) {
      assert.match(dialog.innerHTML, new RegExp(`value="${region}"`));
    }
    assert.doesNotMatch(dialog.innerHTML, /data-cap-preset/);
    assert.deepEqual(center.snapshot().entries.map(entry => entry.id), ['example-keyed']);

    listeners.get('change')({ target: {
      value: 'HK', matches: selector => selector === '[data-capability-region]',
    } });
    await tick();
    assert.equal(requests.at(-1).region, 'HK');
    listeners.get('change')({ target: {
      checked: true, matches: selector => selector === '[data-capability-show-unavailable]',
    } });
    await tick();
    assert.equal(requests.at(-1).include_unavailable, '1');
    assert.match(dialog.innerHTML, /Unavailable in this region/);

    listeners.get('submit')({ preventDefault() {}, target: {
      elements: { q: { value: 'Keyed service' } },
      matches: selector => selector === '[data-cap-search-form]',
    } });
    await tick();
    assert.equal(requests.at(-1).q, 'Keyed service');

    listeners.get('click')({ target: {
      closest: selector => selector === '[data-cap-mcp-open]' ? { dataset: { capMcpOpen: connected.id } } : null,
    } });
    assert.match(dialog.innerHTML, /name="api_key" type="password" autocomplete="off"/);
    assert.doesNotMatch(dialog.innerHTML, /name="api_key"[^>]*value=/);
    assert.match(dialog.innerHTML, /data-cap-mcp-oauth disabled hidden/);
  } finally {
    center.dispose();
  }
});

test('Capability Center clears stale disabledIds when later catalog refresh fails and keeps Core disconnect honest as DISABLED', async () => {
  const { root, doc } = createMinimalModalDom();
  const toasts = [];
  let catalogFails = false;
  let revokeMode = 'core_endpoint';
  const center = mountCapabilityCenter({
    root,
    ui: { toast: message => toasts.push(message) },
    dispatch: async (_action, payload) => {
      if (payload?.operation === 'disconnect') {
        return {
          status: 'PASS',
          operation: 'disconnect',
          third_party_authorization_revoked: false,
          current: {
            enabled: false,
            configured: true,
            authorized: true,
            full_ready: false,
            reason: 'binding_disabled',
            binding_target: 'library:1',
          },
        };
      }
      return {};
    },
    http: async (path, opts) => {
      if (path.startsWith('/api/features/capabilities/catalog')) {
        if (catalogFails) {
          const err = new Error('catalog unavailable');
          err.status = 500;
          throw err;
        }
        return {
          disabled_provider_ids: ['wecom'],
          entries: buildCapabilityCatalog(path.includes('preset=global') ? 'global' : 'cn', {
            runtimeVerifications: { wecom: true, zotero: true },
            authStatuses: {
              wecom: { state: 'AUTHORIZED', receipt_ref: 'wecom-1' },
              zotero: { state: 'AUTHORIZED', receipt_ref: 'library:1' },
            },
          }),
        };
      }
      if (path === '/api/features/capabilities/auth/revoke') {
        if (revokeMode === 'core_endpoint') {
          return {
            status: 'PASS',
            operation: 'disconnect',
            third_party_authorization_revoked: false,
            connection: {
              provider_id: opts.body.provider_id,
              state: 'DISABLED',
              receipt_ref: 'library:1',
              reason: 'binding_disabled',
            },
          };
        }
        const err = new Error('not implemented');
        err.status = 501;
        throw err;
      }
      return {};
    },
  });
  try {
    center.open('cn');
    await new Promise(r => setImmediate(r));
    assert.deepEqual(center.snapshot().disabled, ['wecom']);

    // Queue pause must not flip data-connection-state to DISABLED on auth queue rows.
    center.enqueueAuthRequired({ provider_id: 'wecom', reason: 'AUTH_REQUIRED' });
    const dialog = doc.body.children.find(n => n.id === 'mimi-capability-center');
    assert.match(dialog.innerHTML, /data-cap-card="wecom"[^>]*data-connection-state="AUTH_REQUIRED"/);
    assert.match(dialog.innerHTML, /data-cap-queue-row="wecom"[^>]*data-connection-state="AUTH_REQUIRED"[^>]*data-queue-paused="true"/);

    // Core disconnect via auth/revoke endpoint projects DISABLED (never REVOKED) when third_party_authorization_revoked === false
    center.selectProvider('zotero');
    await center.revokeProvider('zotero');
    assert.equal(center.snapshot().entries.find(e => e.id === 'zotero').connection.state, 'DISABLED');
    assert.equal(toasts.some(t => /Authorization revoked|已标记撤权/.test(t)), false);
    assert.equal(toasts.some(t => /Binding disabled|已停用此绑定/.test(t)), true);

    // Core disconnect fallback (501 -> dispatch disconnect) also projects DISABLED (never REVOKED)
    toasts.length = 0;
    revokeMode = 'fallback_501';
    center.setHostState({ statuses: { zotero: { state: 'AUTHORIZED', receipt_ref: 'library:1' } } });
    await center.revokeProvider('zotero');
    assert.equal(center.snapshot().entries.find(e => e.id === 'zotero').connection.state, 'DISABLED');
    assert.equal(center.snapshot().entries.find(e => e.id === 'zotero').connection.receipt_ref, 'library:1');
    assert.equal(toasts.some(t => /Authorization revoked|已标记撤权/.test(t)), false);
    assert.equal(toasts.some(t => /Binding disabled|已停用此绑定/.test(t)), true);

    // Failed later catalog refresh (!queuePrefsAvailable) clears stale disabledIds
    catalogFails = true;
    center.close();
    center.open('global');
    await new Promise(r => setImmediate(r));
    assert.deepEqual(center.snapshot().disabled, []);
  } finally {
    center.dispose();
  }
});

test('Capability Center only updates the setup-queue preference on committed host readback', async () => {
  const { root, doc } = createMinimalModalDom();
  const toasts = [];
  let disabled = ['zotero'];
  let save = 'malformed';
  const center = mountCapabilityCenter({
    root,
    ui: { toast: message => toasts.push(message) },
    http: async (path, opts) => {
      if (path.includes('/catalog?')) return {
        entries: buildCapabilityCatalog(path.includes('global') ? 'global' : 'cn'),
        disabled_provider_ids: [...disabled],
      };
      if (path.endsWith('/toggle')) {
        if (save === 'malformed') return { enabled: true };
        if (save === 'denied') throw new Error('denied');
        const { provider_id, enabled } = opts.body;
        disabled = enabled ? [] : [provider_id];
        return { provider_id, enabled };
      }
      return {};
    },
  });
  try {
    center.open('cn');
    await new Promise(r => setImmediate(r));
    assert.deepEqual(center.snapshot().disabled, ['zotero']);
    assert.equal(center.snapshot().entries.find(x => x.id === 'zotero').availability, 'UNVERIFIED');
    assert.equal(center.selectProvider('zotero'), false);
    assert.match(doc.body.children.find(x => x.tagName === 'DIALOG').innerHTML, /不会撤销授权/);
    await center.toggleProviderEnabled('zotero');
    assert.deepEqual(center.snapshot().disabled, ['zotero']);
    assert.ok(toasts.length > 0);
    save = 'committed';
    await center.toggleProviderEnabled('zotero');
    assert.deepEqual(center.snapshot().disabled, []);
    assert.equal(center.selectProvider('zotero'), true);
    save = 'denied';
    await center.toggleProviderEnabled('zotero');
    assert.deepEqual(center.snapshot().disabled, []);
    assert.equal(center.snapshot().selected.includes('zotero'), true);
    disabled = ['zotero'];
    center.close();
    center.open('global');
    await new Promise(r => setImmediate(r));
    assert.deepEqual(center.snapshot().disabled, ['zotero']);
    assert.equal(center.snapshot().selected.includes('zotero'), false);
    // Another window restores the default; explicit host readback clears stale state.
    disabled = [];
    center.close();
    center.open('cn');
    await new Promise(r => setImmediate(r));
    assert.deepEqual(center.snapshot().disabled, []);
    assert.equal(center.selectProvider('zotero'), true);
  } finally {
    center.dispose();
  }
});

test('W09 SEAM-05 Browser Handoff UI: login/mfa/payment/captcha prompts, origin sanitization, zero password storage, Resume & Cancel', async () => {
  // 1. Origin sanitizer strips credentials, path, query, and hash
  assert.equal(
    sanitizeOrigin('https://alice:supersecret@passport.bilibili.com:8443/login?otp=123456#token=xyz'),
    'https://passport.bilibili.com:8443',
  );
  assert.equal(sanitizeOrigin('javascript:alert(1)'), 'unknown-origin');

  // 2. Payload sanitizer strips all secret-bearing keys
  const cleaned = sanitizeHandoffPayload({
    handoff_id: 'ho-sec-1',
    browser_app: 'mimi_browser',
    session_id: 's1',
    reason: 'payment',
    target_url_origin: 'https://pay.weixin.qq.com/checkout?card=4111',
    status: 'waiting_user',
    password: 'p1',
    otp: '999999',
    cookie: 'SESSDATA=secret',
    authorization: 'Bearer secret',
    cvv: '123',
  });
  assert.deepEqual(Object.keys(cleaned).sort(), [
    'browser_app', 'handoff_id', 'reason', 'session_id', 'status', 'target_url_origin',
  ]);
  assert.equal(cleaned.target_url_origin, 'https://pay.weixin.qq.com');
  assert.equal(JSON.stringify(cleaned).includes('secret'), false);

  // 3. All 4 handoff reasons render explicit prompts and ZERO <input> fields
  for (const reason of ['login', 'mfa', 'payment', 'captcha']) {
    const html = renderHandoffCardHTML({ ...cleaned, reason }, { lang: 'zh-CN' });
    assert.ok(html.includes(`data-handoff-reason="${reason}"`));
    assert.ok(html.includes('Mimi'));
    assert.equal(html.includes('<input'), false, 'Handoff card must never render credential input fields');
  }

  // 4. Pause / Resume / Cancel state machine & idempotent request_key
  const calls = [];
  const emitted = [];
  let readyOnServer = false;
  let activatedApp = null;
  let keyCounter = 0;

  const threadContainer = {
    ownerDocument: {
      createElement: () => ({ className: '', dataset: {}, innerHTML: '', remove() {} }),
    },
    querySelector: () => null,
    append() {},
  };

  const ctx = {
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['s1'] },
    slots: { thread: threadContainer },
    root: {
      ownerDocument: {
        documentElement: { lang: 'zh-CN' },
        defaultView: {
          __mimiHost: { activateBrowserApp: app => { activatedApp = app; } },
        },
      },
    },
    ui: { toast() {} },
    emit: (name, detail) => emitted.push({ name, detail }),
    http: async (path, opts) => {
      calls.push({ path, body: structuredClone(opts.body) });
      if (path.endsWith('/handoff/resume')) {
        return readyOnServer
          ? { status: 'resumed', ready: true, handoff_id: opts.body.handoff_id }
          : { status: 'waiting_user', ready: false, handoff_id: opts.body.handoff_id };
      }
      if (path.endsWith('/handoff/cancel')) {
        return { status: 'cancelled', handoff_id: opts.body.handoff_id };
      }
      throw new Error('Unexpected path: ' + path);
    },
  };

  const controller = createBrowserHandoffController(ctx, { requestKey: () => `rk-${++keyCounter}` });
  controller.requestHandoff({
    handoff_id: 'ho-login-1',
    browser_app: 'mimi_browser',
    session_id: 's1',
    reason: 'login',
    target_url_origin: 'https://passport.bilibili.com/login',
    status: 'waiting_user',
  });

  assert.equal(controller.activateBrowserApp('ho-login-1'), true);
  assert.equal(activatedApp, 'mimi_browser');

  // Clicking Resume before user finishes login in Mimi Browser stays in waiting_user
  const stillWaiting = await controller.resumeAfterUserAuth('ho-login-1');
  assert.equal(stillWaiting.status, 'waiting_user');
  assert.ok(stillWaiting.notice.includes('Mimi'));

  // Clicking Resume after user finishes login transitions to resumed and triggers chat:refresh
  readyOnServer = true;
  const resumed = await controller.resumeAfterUserAuth('ho-login-1');
  assert.equal(resumed.status, 'resumed');
  assert.equal(emitted.some(e => e.name === 'browser:handoff-resumed'), true);
  assert.equal(emitted.some(e => e.name === 'chat:refresh' && e.detail.session_id === 's1'), true);

  // Cancel handoff transitions cleanly to cancelled without retrying/submitting
  controller.requestHandoff({
    handoff_id: 'ho-pay-2',
    browser_app: 'mimi_browser',
    session_id: 's1',
    reason: 'payment',
    target_url_origin: 'https://checkout.stripe.com/pay/cs_test',
    status: 'waiting_user',
  });
  const cancelled = await controller.cancelHandoff('ho-pay-2');
  assert.equal(cancelled.status, 'cancelled');
  assert.equal(calls.at(-1).path, '/api/features/browser_runtime/handoff/cancel');
});
