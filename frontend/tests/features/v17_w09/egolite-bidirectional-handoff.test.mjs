import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL_HANDOFF_REASONS,
  sanitizeOrigin,
  sanitizeHandoffPayload,
  renderHandoffCardHTML,
  createBrowserHandoffController,
} from '../../../web/shared/browser_runtime/handoff.js';
import { createBrowserPort } from '../../../web/shared/browser_runtime/port.js';
import { mountBrowser } from '../../../web/shared/browser_runtime/preview.js';
import { startBrowserProducer } from '../../../web/shared/browser_runtime/producer.js';
import browserRuntimeFeature from '../../../web/features/browser_runtime/feature.js';

const tick = () => new Promise(r => setImmediate(r));

test('V17-W09: manual user takeover reason, environment_id metadata preservation, and zero-input handoff cards', () => {
  assert.ok(ALL_HANDOFF_REASONS.includes('manual'));
  assert.equal(sanitizeOrigin('about:blank'), 'about:blank');
  assert.equal(sanitizeOrigin('file:///Users/secret/test.html'), 'file://local');

  const cleaned = sanitizeHandoffPayload({
    handoff_id: 'ho-manual-1',
    browser_app: 'mimi_browser',
    session_id: 'sess-a',
    reason: 'manual',
    target_url_origin: 'https://user:pw@portal.example/path?otp=123456',
    status: 'waiting_user',
    environment_id: 'env:vm:lima-1',
    initiated_by: 'user',
    control_owner: 'human',
    password: 'must-be-stripped',
    cookie: 'sid=must-be-stripped',
  });
  assert.equal(cleaned.reason, 'manual');
  assert.equal(cleaned.environment_id, 'env:vm:lima-1');
  assert.equal(cleaned.initiated_by, 'user');
  assert.equal(cleaned.control_owner, 'human');
  assert.equal(cleaned.target_url_origin, 'https://portal.example');
  assert.equal('password' in cleaned, false);
  assert.equal('cookie' in cleaned, false);

  const htmlZh = renderHandoffCardHTML(cleaned, { lang: 'zh-CN' });
  const htmlEn = renderHandoffCardHTML(cleaned, { lang: 'en-US' });
  assert.ok(htmlZh.includes('data-handoff-reason="manual"'));
  assert.ok(htmlZh.includes('data-control-owner="human"'));
  assert.ok(htmlZh.includes('env:vm:lima-1'));
  assert.ok(htmlZh.includes('归还控制权'));
  assert.ok(htmlEn.includes('Return control'));
  assert.equal(htmlZh.includes('<input'), false);
  assert.equal(htmlEn.includes('<input'), false);
});

test('V17-W09: bidirectional initiateUserTakeover, syncStatus reconnect reconciliation, and handback', async () => {
  const calls = [];
  const emitted = [];
  let serverStatus = {
    session_id: 'sess-1',
    paused: false,
    status: 'idle',
    control_owner: 'agent',
    human_takeover_active: false,
    environment_id: 'env:host:a',
    active_handoff: null,
  };

  const threadEl = {
    ownerDocument: {
      createElement: () => ({ className: '', dataset: {}, innerHTML: '', remove() {} }),
    },
    querySelector: () => null,
    append() {},
  };

  const ctx = {
    auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['sess-1'] },
    slots: { thread: threadEl },
    root: { ownerDocument: { documentElement: { lang: 'en-US' }, defaultView: {} } },
    ui: { toast() {} },
    emit: (name, detail) => emitted.push({ name, detail }),
    http: async (path, opts) => {
      calls.push({ path, body: structuredClone(opts.body) });
      if (path.endsWith('/handoff/request')) {
        const rec = {
          handoff_id: 'hoff-user-1',
          browser_app: 'mimi_browser',
          session_id: opts.body.session_id,
          reason: opts.body.reason,
          target_url_origin: opts.body.target_url,
          status: 'waiting_user',
          initiated_by: 'user',
          control_owner: 'human',
          environment_id: opts.body.environment_id || 'env:host:a',
        };
        serverStatus = {
          session_id: rec.session_id,
          paused: true,
          status: 'waiting_user',
          control_owner: 'human',
          human_takeover_active: true,
          environment_id: rec.environment_id,
          active_handoff: rec,
        };
        return rec;
      }
      if (path.endsWith('/handoff/status')) {
        return structuredClone(serverStatus);
      }
      if (path.endsWith('/handoff/resume')) {
        serverStatus = {
          ...serverStatus,
          paused: false,
          status: 'resumed',
          control_owner: 'agent',
          human_takeover_active: false,
          active_handoff: null,
        };
        return { status: 'resumed', ready: true, handoff_id: opts.body.handoff_id };
      }
      throw new Error(`Unexpected path: ${path}`);
    },
  };

  const ctrl = createBrowserHandoffController(ctx, { requestKey: () => 'rk-fixed' });
  const started = await ctrl.initiateUserTakeover({
    session_id: 'sess-1',
    target_url_origin: 'https://app.example/dashboard?secret=1',
    environment_id: 'env:host:a',
  });
  assert.equal(started.handoff_id, 'hoff-user-1');
  assert.equal(started.status, 'waiting_user');
  assert.equal(started.control_owner, 'human');
  assert.equal(started.environment_id, 'env:host:a');
  assert.equal(
    emitted.some(e => e.name === 'browser:control-state' && e.detail.human_takeover_active === true),
    true,
  );

  // Simulate another client/side resuming the session on the backend, then syncStatus reconciles UI.
  serverStatus = {
    session_id: 'sess-1',
    paused: false,
    status: 'resumed',
    control_owner: 'agent',
    human_takeover_active: false,
    environment_id: 'env:host:a',
    active_handoff: null,
  };
  await ctrl.syncStatus('sess-1');
  assert.equal(ctrl.snapshot('hoff-user-1').status, 'resumed');
  assert.equal(ctrl.snapshot('hoff-user-1').control_owner, 'agent');
  assert.equal(
    emitted.at(-1).name === 'browser:control-state' && emitted.at(-1).detail.control_owner === 'agent',
    true,
  );
});

test('V17-W09: browser port handoff/downloads RPCs, preview control hook, producer handoff refresh, and feature panel status', async () => {
  const httpCalls = [];
  const port = createBrowserPort(async (path, opts) => {
    httpCalls.push({ path, body: opts.body });
    if (path.endsWith('/handoff/request')) return { handoff_id: 'h1', status: 'waiting_user' };
    if (path.endsWith('/handoff/status')) return { session_id: 's1', paused: false, control_owner: 'agent' };
    if (path.endsWith('/downloads')) return { session_id: 's1', environment_id: 'env:host:a', downloads: [{ filename: 'a.csv' }] };
    return {};
  }, 's1');

  const req = await port.handoffRequest({ reason: 'manual', environment_id: 'env:host:a' });
  assert.equal(req.handoff_id, 'h1');
  const st = await port.handoffStatus();
  assert.equal(st.control_owner, 'agent');
  const dl = await port.downloads('env:host:a');
  assert.equal(dl.downloads[0].filename, 'a.csv');
  assert.deepEqual(httpCalls.map(c => c.path), [
    '/api/features/browser_runtime/handoff/request',
    '/api/features/browser_runtime/handoff/status',
    '/api/features/browser_runtime/downloads',
  ]);

  // Preview onControlChange fires on open -> takeover -> release
  const controlEvents = [];
  class El {
    constructor(doc) {
      this.ownerDocument = doc; this.children = []; this.listeners = {}; this.style = {}; this.disabled = false; this.value = ''; this.dataset = {}; this.attrs = new Map();
    }
    append(...x) { this.children.push(...x); }
    prepend(...x) { this.children.unshift(...x); }
    replaceChildren(...x) { this.children = x; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    removeAttribute(k) { delete this[k]; }
    addEventListener(k, fn) { this.listeners[k] = fn; }
    removeEventListener(k) { delete this.listeners[k]; }
    querySelector(sel) {
      if (sel === '[data-enterprise-feature="browser_runtime"]') return this;
      if (sel === '[data-browser-handoff-status]') return this.children.find(c => 'browserHandoffStatus' in c.dataset) || null;
      return null;
    }
    remove() {}
    click(e = {}) { if (!this.disabled) this.listeners.click?.(e); }
  }
  const doc = {
    documentElement: { lang: 'en' },
    defaultView: {
      Blob,
      URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} },
      setInterval: () => 1,
      clearInterval() {},
    },
    addEventListener() {},
    removeEventListener() {},
  };
  doc.createElement = () => new El(doc);

  let cur = { version: 'browser-ui/1', handle: 'h'.repeat(32), generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 100, height: 100 } };
  const previewPort = {
    open: async () => cur,
    frame: async () => ({ state: cur, bytes: new Uint8Array([1]) }),
    takeover: async () => (cur = { ...cur, generation: 2, control: 'self' }),
    release: async () => (cur = { ...cur, generation: 3, control: 'agent' }),
    status: async () => cur,
    renew: async () => cur,
    input: async () => cur,
    disconnect: async () => ({ released: true }),
  };
  const root = new El(doc);
  const disposePreview = mountBrowser(root, { port: previewPort, onControlChange: c => controlEvents.push(c) });
  root.children[1].click(); await tick();
  root.children[4].click(); await tick();
  root.children[5].click(); await tick();
  disposePreview();
  assert.equal(controlEvents.some(e => e.human_takeover_active === true && e.generation === 2), true);
  assert.equal(controlEvents.some(e => e.human_takeover_active === false && e.generation === 3), true);

  // Feature panel displays bidirectional control badge & environment_id on browser:control-state
  const bus = new Map();
  const hostEl = new El(doc);
  const featureCtx = {
    root: hostEl,
    slots: { enterprise: hostEl },
    on(k, fn) { const s = bus.get(k) || new Set(); s.add(fn); bus.set(k, s); return () => s.delete(fn); },
    emit(k, v) { for (const fn of bus.get(k) || []) fn(v); },
  };
  const cleanupFeature = browserRuntimeFeature.mount(featureCtx);
  featureCtx.emit('browser:control-state', {
    session_id: 's1',
    control_owner: 'human',
    human_takeover_active: true,
    environment_id: 'env:vm:lima-1',
  });
  const statusBox = hostEl.querySelector('[data-browser-handoff-status]');
  assert.ok(statusBox);
  assert.equal(statusBox.children[0].dataset.browserControlOwner, 'human');
  assert.equal(statusBox.children[0].dataset.environmentId, 'env:vm:lima-1');
  assert.match(statusBox.children[0].textContent, /Human takeover active/);
  assert.match(statusBox.children[0].textContent, /env:vm:lima-1/);
  featureCtx.emit('auth:stale', {});
  cleanupFeature();

  // Producer refreshes context automatically after browser:handoff-resumed
  let contextCalls = 0;
  let availability = 'paused';
  const prodEvents = new Map();
  const prodEmitted = [];
  const prodCtx = {
    root: { ownerDocument: doc, append() {} },
    slots: { enterprise: { append() {} } },
    prototype: { get: () => 'mimi' },
    auth: { authenticated: true, principal: 'p', profile: 'q', allowed_sessions: ['s1'] },
    on(k, fn) { const s = prodEvents.get(k) || new Set(); s.add(fn); prodEvents.set(k, s); return () => s.delete(fn); },
    emit(k, v) { if (k === 'enterprise:configure') prodEmitted.push(v.config); for (const fn of prodEvents.get(k) || []) fn(v); },
    dispatch: async () => ({ session_id: 's1' }),
    http: async path => {
      if (path.endsWith('/context')) {
        contextCalls += 1;
        return { version: 'browser-ui/1', session_id: 's1', availability };
      }
      throw new Error(path);
    },
  };
  const stopProducer = startBrowserProducer(prodCtx);
  await tick(); await tick();
  assert.equal(contextCalls, 1);
  assert.equal(prodEmitted.some(c => c.browser), false);
  availability = 'available';
  prodCtx.emit('browser:handoff-resumed', { session_id: 's1' });
  await tick(); await tick();
  assert.equal(contextCalls, 2);
  assert.equal(prodEmitted.some(c => c.browser), true);
  stopProducer();
});
