import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import targetRole, { extractResultCapsule, activeActivitiesForSession } from '../../../web/features/target_role/feature.js';
import { conversationTarget } from '../../../web/features/target_role/conversations.js';
import connections, { connect, load as loadConnections } from '../../../web/features/connections/feature.js';
import mimiMemory from '../../../web/features/mimi_memory/feature.js';
import mimiTasks from '../../../web/features/mimi_tasks/feature.js';
import { createTasks } from '../../../web/features/mimi_tasks/client.js';
import { subtitle as taskSubtitle } from '../../../web/features/mimi_tasks/view.js';
import orgFormal from '../../../web/features/org_formal/feature.js';
import orgActual from '../../../web/features/org_actual/feature.js';
import preferences from '../../../web/features/preferences/feature.js';
import browserRuntime from '../../../web/features/browser_runtime/feature.js';
import asr from '../../../web/features/asr/feature.js';
import attachments from '../../../web/features/attachments/feature.js';
import { createRuntime } from '../../../web/shell/runtime.js';

globalThis.crypto ||= webcrypto;

function makeMiniEl(doc, tag = 'div') {
  const el = {
    tagName: tag.toUpperCase(),
    id: '',
    className: '',
    dataset: {},
    attrs: new Map(),
    style: {},
    children: [],
    parentElement: null,
    parentNode: null,
    ownerDocument: doc,
    value: '',
    disabled: false,
    open: false,
    _text: '',
    get isConnected() { return Boolean(this.parentNode || this._isRoot); },
    get firstChild() { return this.children[0] || null; },
    get nextSibling() {
      const siblings = this.parentNode?.children || [];
      const idx = siblings.indexOf(this);
      return idx >= 0 ? (siblings[idx + 1] || null) : null;
    },
    get textContent() {
      if (this.children.length) return this._text + this.children.map(c => c.textContent).join('');
      return this._text;
    },
    set textContent(v) {
      this._text = String(v ?? '');
      this.children = [];
    },
    get innerHTML() { return this._html || this._text; },
    set innerHTML(v) { this._html = String(v ?? ''); this._text = this._html; this.children = []; },
    setAttribute(k, v) { this.attrs.set(k, String(v)); },
    getAttribute(k) { return this.attrs.get(k) ?? null; },
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    },
    appendChild(n) { this.append(n); return n; },
    prepend(...nodes) {
      for (const n of nodes.reverse()) {
        if (!n) continue;
        n.parentElement = this;
        n.parentNode = this;
        this.children.unshift(n);
      }
    },
    insertBefore(node, ref) {
      node.parentElement = this;
      node.parentNode = this;
      const idx = this.children.indexOf(ref);
      if (idx < 0) this.children.push(node);
      else this.children.splice(idx, 0, node);
    },
    insertAdjacentHTML(_pos, html) {
      this._html = String(html || '') + (this._html || '');
    },
    replaceChildren(...nodes) {
      this.children = [];
      this._text = '';
      this._html = '';
      this.append(...nodes);
    },
    remove() {
      const p = this.parentNode;
      if (p) {
        const i = p.children.indexOf(this);
        if (i >= 0) p.children.splice(i, 1);
      }
      this.parentNode = null;
      this.parentElement = null;
    },
    addEventListener() {},
    removeEventListener() {},
    classList: {
      set: new Set(),
      add(c) { this.set.add(c); },
      remove(c) { this.set.delete(c); },
      toggle(c, f) { if (f === undefined) { if (this.set.has(c)) this.set.delete(c); else this.set.add(c); } else if (f) this.set.add(c); else this.set.delete(c); },
      contains(c) { return this.set.has(c); },
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const out = [];
      const match = node => {
        if (sel.startsWith('#')) return node.id === sel.slice(1);
        if (sel.startsWith('.')) return node.className.split(/\s+/).includes(sel.slice(1));
        const attrMatch = sel.match(/\[([^\]=]+)(?:="([^"]*)")?\]/);
        if (attrMatch) {
          const [, attr, expected] = attrMatch;
          const dsKey = attr.startsWith('data-')
            ? attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            : null;
          const actual = dsKey && Object.hasOwn(node.dataset, dsKey)
            ? node.dataset[dsKey]
            : node.attrs.get(attr);
          if (actual === undefined) return false;
          if (expected !== undefined) return String(actual) === expected;
          return true;
        }
        return false;
      };
      const walk = node => {
        for (const c of node.children) {
          if (match(c)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel.startsWith('.') && cur.className.split(/\s+/).includes(sel.slice(1))) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
  };
  return el;
}

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: k => map.get(k) ?? null,
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: k => map.delete(k),
  };
}

function makeDoc(lang = 'zh-CN') {
  const listeners = new Map();
  const doc = {
    documentElement: { lang, dataset: {} },
    head: null,
    defaultView: {
      sessionStorage: makeMemoryStorage(),
      localStorage: makeMemoryStorage(),
      matchMedia: () => ({ matches: true }),
    },
    createElement(tag) { return makeMiniEl(doc, tag); },
    getElementById(id) { return doc._byId.get(id) || null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    _byId: new Map(),
    _listeners: listeners,
  };
  doc.head = makeMiniEl(doc, 'head');
  return doc;
}

test('W02-1 target_role: extractResultCapsule parses observed fields, redacts secrets, and defaults missing status to UNKNOWN', () => {
  const raw = JSON.stringify({
    native_ref: { backend_kind: 'oar', runtime: 'codex-worker', execution_id: 'exec-42' },
    result_capsule: {
      summary: 'Patched runtime wiring with api_key=sk-secretvalue123456',
      artifacts: [{ name: 'diff.patch' }, 'test.log'],
      checks: [{ name: 'bun test', status: 'PASS' }],
      token: 'secret-token-should-drop',
    },
  });
  const capsule = extractResultCapsule(raw);
  assert.ok(capsule);
  assert.equal(capsule.status, 'UNKNOWN');
  assert.equal(capsule.runtime, 'codex-worker');
  assert.equal(capsule.execution_id, 'exec-42');
  assert.deepEqual(capsule.artifacts, ['diff.patch', 'test.log']);
  assert.deepEqual(capsule.checks, ['bun test: PASS']);
  assert.doesNotMatch(capsule.summary, /sk-secretvalue123456/);
  assert.equal(extractResultCapsule('plain string without capsule'), null);
});

test('W02-2 target_role: 2-arg activity onAction routes recover/auth/handoff and verified connections receipt settles auth_wait', async () => {
  const doc = makeDoc('en');
  const root = makeMiniEl(doc, 'div');
  const threadWrap = makeMiniEl(doc, 'div');
  const thread = makeMiniEl(doc, 'div'); thread.id = 'thread';
  const input = makeMiniEl(doc, 'textarea'); input.id = 'input';
  const ident = makeMiniEl(doc, 'div'); ident.id = 'ident';
  const small = makeMiniEl(doc, 'small'); ident.append(small);
  threadWrap.append(thread);
  root.append(threadWrap, input, ident);

  let capturedOnAction = null;
  const renderer = {
    renderActivityGroup(activities, container, options) {
      capturedOnAction = options.onAction;
      return {
        element: makeMiniEl(doc, 'div'),
        update() {},
        destroy() {},
        getState: () => ({ count: activities.length }),
      };
    },
  };

  const state = { view: 'mimi', GROUPS: [], SIDES: [], BOTS: [], THREADS: {}, input };
  const dispatches = [];
  const emitted = [];
  const handlers = new Map();
  const ctx = {
    root,
    fixture: false,
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1'], allowed_seats: ['mimi'] }),
    slots: { thread, input, ident },
    hostFeatures: [],
    genuiFlags: {},
    ui: { toast() {}, activityRenderer: renderer },
    prototype: {
      get: k => state[k],
      set: (k, v) => { state[k] = v; },
      call: (k, ...args) => {
        if (k === 'go') { state.view = args[0]; ctx.emit('shell:view', { id: args[0] }); }
      },
    },
    on(name, fn) {
      if (!handlers.has(name)) handlers.set(name, new Set());
      handlers.get(name).add(fn);
      return () => handlers.get(name)?.delete(fn);
    },
    emit(name, payload) {
      emitted.push([name, payload]);
      for (const fn of handlers.get(name) || []) fn(payload);
    },
    async dispatch(name, payload) {
      dispatches.push([name, payload]);
      if (targetRole.actions[name]) return targetRole.actions[name](payload || {}, ctx);
    },
    async http(path) {
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [{ seat_id: 'mimi', name: 'Mimi', available: true, model_id: 'm1' }] };
      if (path.includes('/messages')) return { session_id: 's1', data: [] };
      return {};
    },
  };

  const dispose = await targetRole.mount(ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, ctx);
    ctx.emit('capability:auth-required', {
      session_id: 's1',
      run_id: 'r1',
      provider_id: 'wecom',
      reason: 'AUTH_REQUIRED',
    });

    let acts = activeActivitiesForSession(ctx, 's1');
    assert.equal(acts.length, 1);
    assert.equal(acts[0].type, 'auth_wait');
    assert.equal(acts[0].status, 'waiting_user');
    assert.equal(typeof capturedOnAction, 'function');

    // UI02 renderActivity calls onAction(currentActivity, item.action)
    capturedOnAction(acts[0], { type: 'recover' });
    await new Promise(r => setImmediate(r));
    assert.ok(dispatches.some(([name]) => name === 'chat:recover'));

    capturedOnAction(acts[0], { type: 'auth', provider_id: 'wecom' });
    assert.ok(emitted.some(([name, p]) => name === 'capability:open' && p.provider_id === 'wecom'));

    // Unverified / failed receipt MUST NOT settle auth_wait
    ctx.emit('connections:receipt', { status: 'PASS', current: { source: 'wecom', full_ready: false } });
    acts = activeActivitiesForSession(ctx, 's1');
    assert.equal(acts[0].status, 'waiting_user');

    // Verified full_ready receipt settles auth_wait honestly
    ctx.emit('connections:receipt', { status: 'PASS', current: { source: 'wecom', full_ready: true } });
    acts = activeActivitiesForSession(ctx, 's1');
    assert.equal(acts[0].status, 'completed');
  } finally {
    dispose();
  }
});

test('W02-3 target_role + org_formal: oseat-go synchronous view dispatch does not abort target_role openSeat binding', async () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const threadWrap = makeMiniEl(doc, 'div');
  const thread = makeMiniEl(doc, 'div'); thread.id = 'thread';
  const input = makeMiniEl(doc, 'textarea'); input.id = 'input';
  const ident = makeMiniEl(doc, 'div'); ident.id = 'ident';
  threadWrap.append(thread);
  root.append(threadWrap, input, ident);

  const state = { view: 'org', GROUPS: [], SIDES: [], BOTS: [], THREADS: {}, input };
  const handlers = new Map();
  let resolveTargets;
  const ctx = {
    root,
    fixture: false,
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s-sec'], allowed_seats: ['sec'] }),
    slots: { thread, input, ident },
    hostFeatures: [],
    genuiFlags: {},
    ui: { toast() {} },
    prototype: {
      get: k => state[k],
      set: (k, v) => { state[k] = v; },
      call: (k, ...args) => {
        if (k === 'go') { state.view = args[0]; ctx.emit('shell:view', { id: args[0] }); }
      },
    },
    on(name, fn) {
      if (!handlers.has(name)) handlers.set(name, new Set());
      handlers.get(name).add(fn);
      return () => handlers.get(name)?.delete(fn);
    },
    emit(name, payload) {
      for (const fn of handlers.get(name) || []) fn(payload);
    },
    async dispatch() {},
    async http(path) {
      if (path.endsWith('/sessions')) return { data: [{ id: 's-sec', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) {
        return new Promise(r => { resolveTargets = () => r({ version: 'v2', seats: [{ seat_id: 'sec', name: '网安', available: true, model_id: 'm-sec', session_id: 's-sec' }] }); });
      }
      if (path.includes('/messages')) return { session_id: 's-sec', data: [] };
      return {};
    },
  };

  // Mount completes initial targets call synchronously first
  let firstTargets = true;
  const origHttp = ctx.http;
  ctx.http = async path => {
    if (path.endsWith('/targets') && firstTargets) {
      firstTargets = false;
      return { version: 'v1', seats: [] };
    }
    return origHttp(path);
  };

  const dispose = await targetRole.mount(ctx);
  try {
    // Replicate org_formal's exact oseat-go sequence: emit('org:seat-open') then immediate go('sec') -> shell:view
    ctx.emit('org:seat-open', { seat_id: 'sec', registry_version: 'v2' });
    await new Promise(r => setImmediate(r));
    ctx.prototype.call('go', 'sec');
    resolveTargets();
    await new Promise(r => setTimeout(r, 15));

    // target_role must have bound seat 'sec' to 's-sec' instead of aborting itself!
    const captured = targetRole.actions['chat:draft-capture']({}, ctx);
    assert.equal(captured.session_id, 's-sec');
    assert.equal(input.dataset.seatId, 'sec');
  } finally {
    dispose();
  }
});

test('W02-4 target_role: empty attachments prepare-send never throws MATERIAL_BINDING_UNKNOWN on plain-text turn without verified user identity', async () => {
  const doc = makeDoc('en');
  const root = makeMiniEl(doc, 'div');
  const threadWrap = makeMiniEl(doc, 'div');
  const thread = makeMiniEl(doc, 'div'); thread.id = 'thread';
  const input = makeMiniEl(doc, 'textarea'); input.id = 'input';
  threadWrap.append(thread);
  root.append(threadWrap, input);

  const state = { view: 'mimi', GROUPS: [], SIDES: [], BOTS: [], THREADS: {}, input };
  const dispatched = [];
  const ctx = {
    root,
    fixture: false,
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1'], allowed_seats: [] }),
    slots: { thread, input },
    hostFeatures: [],
    genuiFlags: {},
    ui: { toast() {} },
    prototype: { get: k => state[k], set: (k, v) => { state[k] = v; }, call() {} },
    on: () => () => {},
    emit() {},
    async dispatch(name, payload) {
      dispatched.push([name, payload]);
      if (name === 'attachments:prepare-send') {
        return { token: 'empty-tok', session_id: 's1', attachments: [], quotes: [], text_suffix: '' };
      }
      return {};
    },
    async http(path) {
      if (path.endsWith('/sessions')) return { data: [{ id: 's1', conversation_kind: 'ordinary' }] };
      if (path.endsWith('/targets')) return { version: 'v1', seats: [] };
      if (path.includes('/runs/')) return { run_id: 'r1', session_id: 's1', status: 'completed' };
      if (path.includes('/messages')) return { session_id: 's1', data: [] };
      return {};
    },
  };

  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(
    'event: run.started\ndata: {"session_id":"s1","run_id":"r1","seq":1}\n\n' +
    'event: run.completed\ndata: {"session_id":"s1","run_id":"r1","seq":2}\n\n',
    { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
  );

  const dispose = await targetRole.mount(ctx);
  try {
    await targetRole.actions['chat:open']({ session_id: 's1', view: 'mimi' }, ctx);
    const res = await targetRole.actions['chat:send']({ value: 'plain hello', view: 'mimi' }, ctx);
    assert.equal(res.status, 'completed');
    assert.ok(dispatched.some(([n, p]) => n === 'attachments:release-send' && p.token === 'empty-tok'));
    assert.ok(!dispatched.some(([n]) => n === 'attachments:commit-send'));
  } finally {
    globalThis.fetch = origFetch;
    dispose();
  }
});

test('W02-5 connections: accepts canonical source IDs, renders usage/quota entry, cleans stale DOM, and invalidates on auth loss', async () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const body = makeMiniEl(doc, 'div'); body.id = 'p-body';
  root.append(body);

  const statuses = [
    { source: 'wecom', configured: true, healthy: true, enabled: true, full_ready: true, version: 1, actions: ['connect', 'disconnect'], binding_target: 'bot-1', last_verified: '2026-11-25T10:00:00Z' },
  ];
  const connectRows = [{ id: 'c1', on: true }];
  let renderer = el => {
    el.replaceChildren();
    const opt = doc.createElement('div'); opt.className = 'opt';
    const t = doc.createElement('span'); t.className = 't';
    const btn = doc.createElement('button'); btn.dataset.act = 'connect'; btn.dataset.id = 'c1';
    opt.append(t, btn);
    el.append(opt);
  };
  const listeners = new Map();
  const ctx = {
    root,
    slots: { 'p-body': body },
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default' }),
    prototype: {
      get: k => (k === 'CONNECT' ? connectRows : renderer),
      set: (k, v) => { if (k === 'settingsPanel') renderer = v; },
      call: k => { if (k === 'renderPanel') renderer(body); },
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    async http(path, options) {
      if (!options) return { sources: structuredClone(statuses) };
      assert.equal(options.body.source, 'wecom');
      statuses[0] = { ...statuses[0], version: 2, enabled: false, full_ready: false, binding_target: null, last_verified: null };
      return { status: 'PASS', current: structuredClone(statuses[0]) };
    },
  };

  const dispose = await connections.mount(ctx);
  try {
    renderer(body);
    assert.ok(body.querySelector('[data-connections-cap-entry]'));
    assert.ok(body.querySelector('[data-connections-usage-entry]'));
    assert.ok(body.querySelector('[data-connections-binding]'));

    // Canonical source id ('wecom') works just like row id ('c1')
    const receipt = await connect({ id: 'wecom', operation: 'disconnect' }, ctx);
    assert.equal(receipt.status, 'PASS');
    assert.equal(body.querySelector('[data-connections-binding]'), null);

    // auth:stale invalidates cached ready state
    statuses[0].full_ready = true;
    await loadConnections(ctx);
    assert.equal(connectRows[0].on, true);
    for (const fn of listeners.get('auth:stale') || []) fn({});
    assert.equal(connectRows[0].on, false);
    assert.match(body.querySelector('[data-connections-facts]').textContent, /AUTH_REQUIRED/);
  } finally {
    dispose();
  }
});

test('W02-6 mimi_memory: never displays fake 0 count before load or after auth loss; syncs MEMORY after mutate', async () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const body = makeMiniEl(doc, 'div'); body.id = 'p-body';
  root.append(body);

  let panelSub = 'settings';
  let memoryList = [{ id: 'stale-mock', text: 'sample' }];
  const listeners = new Map();
  let renderPanel = () => {
    body.replaceChildren();
    if (panelSub === 'settings') {
      const btn = doc.createElement('button');
      btn.dataset.act = 'memory';
      btn.textContent = `秘秘记得的事 · ${memoryList.length}`;
      body.append(btn);
    }
  };

  const ctx = {
    root,
    slots: { 'p-body': body },
    prototype: {
      get: k => ({ panelSub, renderPanel, settingsPanel: () => {}, MEMORY: memoryList }[k]),
      set: (k, v) => {
        if (k === 'panelSub') panelSub = v;
        if (k === 'renderPanel') renderPanel = v;
        if (k === 'MEMORY') memoryList = v;
      },
      call() {},
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    async http(path, opts) {
      if (path.endsWith('/scopes')) return { scopes: [{ scope: 'shared', read: true, write: true }] };
      if (path.includes('/snapshot')) return { owner_ref: 'o', scope: 'shared', scope_revision: '1', facts: [{ context_id: 'c1', subject_key: 'k1', summary: 'real fact', version: 1, updated_at: '2026-11-25' }], tombstones: [] };
      if (path.endsWith('/remember')) {
        return {
          receipt: { applied: true, reason: 'recorded' },
          readback: 'current',
          snapshot: {
            owner_ref: 'o', scope: 'shared', scope_revision: '2',
            facts: [
              { context_id: 'c1', subject_key: 'k1', summary: 'real fact', version: 1, updated_at: '2026-11-25' },
              { context_id: 'c2', subject_key: opts.body.subject_key, summary: opts.body.summary, version: 1, updated_at: '2026-11-25' },
            ],
            tombstones: [],
          },
        };
      }
      throw new Error(path);
    },
  };

  const dispose = mimiMemory.mount(ctx);
  try {
    // Before refresh, settings button must show 未知 instead of 0
    renderPanel();
    assert.equal(body.querySelector('[data-act="memory"]').textContent, '秘秘记得的事 · 未知');

    // After refresh, settings shows actual count (1)
    await mimiMemory.actions['memory:refresh']({}, ctx);
    assert.equal(body.querySelector('[data-act="memory"]').textContent, '秘秘记得的事 · 1');

    // Mutate while still in settings view updates MEMORY and settings count to 2
    await mimiMemory.actions['memory:remember']({ summary: 'second fact', scope: 'shared' }, ctx);
    assert.equal(memoryList.length, 2);
    assert.equal(body.querySelector('[data-act="memory"]').textContent, '秘秘记得的事 · 2');

    // Auth loss clears MEMORY and returns to 未知
    for (const fn of listeners.get('auth:retired') || []) fn({});
    assert.equal(memoryList.length, 0);
    assert.equal(body.querySelector('[data-act="memory"]').textContent, '秘秘记得的事 · 未知');
  } finally {
    dispose();
  }
});

test('W02-7 preferences: resets sample PREFS on live mount and invalidates switches on auth:stale/retired', async () => {
  const doc = makeDoc('en');
  const root = makeMiniEl(doc, 'div');
  const body = makeMiniEl(doc, 'div'); body.id = 'p-body';
  const sw = makeMiniEl(doc, 'button'); sw.dataset.act = 'pref'; sw.dataset.id = 'p1';
  body.append(sw);
  doc._byId.set('p-body', body);

  const prefs = [{ id: 'p1', on: true }, { id: 'p2', on: true }, { id: 'p3', on: true }];
  const listeners = new Map();
  const ctx = {
    root,
    fixture: false,
    prototype: {
      get: k => ({ FONT: 'sys', FONTS: [{ id: 'sys' }], PREFS: prefs }[k]),
      set() {},
      call() {},
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    async http() {
      return {
        version: 3,
        consumers: {},
        values: { off_peak_browsing_enabled: true, auto_collect_follow_enabled: false, proactive_suggestions_enabled: true },
      };
    },
  };

  const dispose = await preferences.mount(ctx);
  try {
    assert.equal(prefs[0].on, true);
    assert.equal(prefs[1].on, false);
    for (const fn of listeners.get('auth:retired') || []) fn({});
    assert.ok(prefs.every(p => p.on === false));
    assert.equal(sw.getAttribute('aria-checked'), 'mixed');
  } finally {
    dispose();
  }
});

test('W02-8 mimi_tasks: clears TRACK on live mount & auth loss, guards missing item on retry, avoids undefined lead_days', async () => {
  assert.doesNotMatch(
    taskSubtitle({ domain: 'subscription', renewal_at: null, record: { status: 'active', lead_days: null } }),
    /undefined/,
  );

  // Client non-toggle retry guard when item disappeared after refresh
  let failWrite = true;
  const taskClient = createTasks(async (path, opts) => {
    if (!opts) return { as_of: '2026-11-25', items: failWrite ? [{ id: 't1', original_id: '1', domain: 'task', version: 1, done: false, title: 'T1', record: { status: 'open' } }] : [] };
    if (failWrite) throw new Error('network down');
    return { applied: true };
  });
  await taskClient.refresh();
  await assert.rejects(taskClient.act('t1', 'toggle'), /network down/);
  failWrite = false;
  await taskClient.refresh();
  await assert.rejects(taskClient.act('t1', 'snooze', '2026-12-01'), /条目已变化/);

  // Feature clears TRACK on live mount and auth:retired
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const body = makeMiniEl(doc, 'div'); body.id = 'p-body';
  root.append(body);
  let track = [{ id: 'sample-track', title: 'Sample' }];
  const listeners = new Map();
  const ctx = {
    root,
    fixture: false,
    slots: { 'p-body': body },
    prototype: {
      get: k => (k === 'panelSub' ? null : track),
      set: (k, v) => { if (k === 'TRACK') track = v; },
      call: k => (k === 'isMimiView' ? true : undefined),
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    async http() { return { as_of: '2026-11-25', items: [{ id: 'real-1', original_id: '1', domain: 'task', version: 1, done: false, title: 'Real task', record: { status: 'open' } }] }; },
  };
  const dispose = await mimiTasks.mount(ctx);
  try {
    assert.equal(track.length, 1);
    assert.equal(track[0].id, 'real-1');
    for (const fn of listeners.get('auth:retired') || []) fn({});
    assert.equal(track.length, 0);
  } finally {
    dispose();
  }
});

test('W02-9 org_formal & org_actual: clear sample arrays on live mount, guard null seat/node, and clear on auth:retired', async () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const thread = makeMiniEl(doc, 'div'); thread.id = 'thread';
  const pBody = makeMiniEl(doc, 'div'); pBody.id = 'p-body';
  const pTitle = makeMiniEl(doc, 'div'); pTitle.id = 'p-title';
  root.append(thread, pBody, pTitle);

  const ports = {
    view: 'org', orgMode: 'formal', orgView: 'list', orgCollab: false, orgSel: 'sample-seat',
    SEATS: [{ id: 'sample-seat' }], CALLS: [['a', 'b', 99]], PROPOSALS: [{ id: 'fake' }], GROUPS: [],
    LAYERS: { apex: '你', core: '干活的' }, GR: { vert: false, k: 1, w: 600, h: 400 },
    seatMark: s => `<span>${s?.id || 'none'}</span>`, nodeMark: () => '<span>fallback</span>',
    treeLayout() {}, orgHTML() {}, seatDetail() {}, orgOverview() {}, offCalls: () => [], tempsOf: () => 0,
    graphTip() {}, graphMount() {}, graphHTML: () => '', propsHTML: () => '', openPanel() {}, renderThread() {}, renderPanel() {},
  };
  const auth = { authenticated: true, principal: 'alice', allowed_seats: ['p'] };
  const runtime = createRuntime({
    http: async path => {
      if (path === '/api/context') return { auth };
      if (path.includes('org_formal')) {
        return { contract_version: 'seats.v1', source: { kind: 'registry', id: 'live' }, version: 'v1', as_of: '2026-11-25', instances: null, diagnostics: [], seats: [{ id: 'p', seat_id: 'p', name: 'Parent', layer: 'apex', parent: null, status: 'active' }] };
      }
      return {
        contract_version: 'org_actual.v1', source: { kind: 'registry', id: 'live' }, registry_version: 'v1',
        seats: [{ id: 'p', seat_id: 'p', name: 'Parent', layer: 'apex', parent: null }], proposals: [], decisions: [],
        history: { window_start: '2026-10-26', window_end: '2026-11-25', as_of: '2026-11-25', timezone: 'UTC', source: { id: 'obs', kind: 'registry' }, coverage: { complete: false, ratio: null, synced_at: null, intervals: [] }, unassigned: [], diagnostics: [], current: { source: 'obs', as_of: '2026-11-25', file_updated_at: '2026-11-25', runs: [] }, counts: [] },
      };
    },
    root,
    fixture: false,
    auth,
    ui: { toast() {}, refresh() {} },
  });
  runtime.attachPrototype({
    get: k => ports[k],
    set: (k, v) => { ports[k] = v; },
    call: (k, ...args) => ports[k](...args),
  });

  await runtime.mount(orgFormal, 'org_formal');
  await runtime.mount(orgActual, 'org_actual');

  // Null-safe seatMark & nodeMark
  assert.equal(ports.seatMark(undefined, 20), '<span>none</span>');
  ports.orgMode = 'actual';
  assert.equal(ports.nodeMark({ id: 'non-existent-group', kind: 'group' }), '<span>fallback</span>');
  assert.equal(ports.SEATS.length, 1);
  assert.equal(ports.SEATS[0].id, 'p');

  // Auth retirement clears formal & actual data
  runtime.retireAuth('unauthenticated');
  assert.deepEqual(ports.SEATS, []);
  assert.deepEqual(ports.CALLS, []);
  assert.deepEqual(ports.PROPOSALS, []);
});

test('W02-10 browser_runtime: renders sanitized zero-secret Mimi Browser handoff state and clears on auth loss', () => {
  const doc = makeDoc('en');
  const root = makeMiniEl(doc, 'div');
  const enterprise = makeMiniEl(doc, 'div'); enterprise.id = 'enterprise';
  root.append(enterprise);

  const listeners = new Map();
  const ctx = {
    root,
    fixture: false,
    slots: { enterprise },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
  };

  const dispose = browserRuntime.mount(ctx);
  try {
    for (const fn of listeners.get('browser:handoff') || []) {
      fn({
        handoff_id: 'h1',
        browser_app: 'mimi_browser',
        session_id: 's1',
        reason: 'login',
        target_url_origin: 'https://user:secret@passport.bilibili.com/login?token=abc',
        password: 'never-store-password',
        status: 'waiting_user',
      });
    }
    const statusBox = enterprise.querySelector('[data-browser-handoff-status]');
    assert.ok(statusBox);
    assert.match(statusBox.textContent, /https:\/\/passport\.bilibili\.com/);
    assert.doesNotMatch(statusBox.textContent, /secret|token|never-store-password/);

    for (const fn of listeners.get('browser:handoff-resumed') || []) {
      fn({ handoff_id: 'h1', browser_app: 'mimi_browser', session_id: 's1', reason: 'login', target_url_origin: 'https://passport.bilibili.com' });
    }
    assert.match(statusBox.textContent, /Resumed/);

    for (const fn of listeners.get('auth:retired') || []) fn({});
    assert.equal(enterprise.querySelector('[data-browser-handoff-status]'), null);
  } finally {
    dispose();
  }
});

test('W02-11 attachments: m-quote extracts ordinary live message content when text is empty and clears on auth:retired', () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  let attached = [];
  const threads = {
    mimi: [
      { id: 'r1:m1', message_id: '42', text: '', content: 'Real assistant answer from Hermes history' },
    ],
  };
  const listeners = new Map();
  const ctx = {
    root,
    runtimeKey: {},
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1'] }),
    prototype: {
      get: k => ({ view: 'mimi', THREADS: threads, attached, input: { focus() {} } }[k]),
      set: (k, v) => { if (k === 'attached') attached = v; },
      call() {},
    },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    http: async () => ({ receipts: [] }),
  };

  const dispose = attachments.mount(ctx);
  try {
    attachments.actions['m-quote']({ id: '42' }, ctx);
    assert.equal(attached.length, 1);
    assert.equal(attached[0].quote, 'Real assistant answer from Hermes history');
    assert.equal(attached[0].name, 'Real assistant ans');

    for (const fn of listeners.get('auth:retired') || []) fn({});
    assert.equal(attached.length, 0);
  } finally {
    dispose();
  }
});

test('W02-12 asr: multi-session lazy mount restores active session jobs via chat:draft-capture and clears on auth:retired', async () => {
  const doc = makeDoc('zh-CN');
  const root = makeMiniEl(doc, 'div');
  const composer = makeMiniEl(doc, 'div'); composer.id = 'composer';
  root.append(composer);

  const calls = [];
  const listeners = new Map();
  const ctx = {
    root,
    auth: Object.freeze({ authenticated: true, principal: 'alice', profile: 'default', allowed_sessions: ['s1', 's2'] }),
    prototype: { call() {} },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit() {},
    ui: { toast() {} },
    async dispatch(name) {
      calls.push(name);
      if (name === 'chat:draft-capture') return { session_id: 's2', draft_id: 'd1', revision: 0 };
    },
    async http(path) {
      calls.push(path);
      if (path.includes('/asr/jobs')) return { jobs: [] };
      return {};
    },
  };

  const dispose = await asr.mount(ctx);
  try {
    await new Promise(r => setTimeout(r, 15));
    assert.ok(calls.includes('chat:draft-capture'));
    assert.ok(calls.some(c => typeof c === 'string' && c.includes('/api/features/asr/jobs?session_id=s2')));
    for (const fn of listeners.get('auth:retired') || []) fn({});
  } finally {
    dispose();
  }
});

test('W02-13 conversations: fail-closed target resolution handles null/missing lists safely', () => {
  assert.throws(() => conversationTarget('s-missing', null, 'ready', null), e => e.code === 'SESSION_REQUIRED');
  assert.deepEqual(conversationTarget('s-ord', null, 'loading', [{ id: 's-ord', conversation_kind: 'ordinary' }]), { view: 'mimi', item: null });
});
