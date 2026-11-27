import test from 'node:test';
import assert from 'node:assert/strict';

import preferencesFeature from '../../../web/features/preferences/feature.js';
import connectionsFeature, { load as loadConnections, SOURCE_ROWS } from '../../../web/features/connections/feature.js';
import memoryFeature from '../../../web/features/mimi_memory/feature.js';
import profilesFeature from '../../../web/features/mimi_profiles/feature.js';
import { installManagedProgress } from '../../../web/features/mimi_profiles/progress.js';
import { mountOverview } from '../../../web/shell/overview.js';
import { ChatSession } from '../../../web/shared/chat/session.js';

function createMiniDOM(lang = 'zh-CN') {
  class FakeElement {
    constructor(tag = 'div', ownerDoc = null) {
      this.tag = tag.toLowerCase();
      this.tagName = tag.toUpperCase();
      this.ownerDocument = ownerDoc;
      this.children = [];
      this.parentElement = null;
      this.parentNode = null;
      this.dataset = {};
      this.attributes = new Map();
      this.listeners = new Map();
      this._text = '';
      this._innerHTML = '';
      this.className = '';
      this.id = '';
      this.hidden = false;
      this.open = false;
      this.inert = false;
      this.disabled = false;
      this.classList = {
        _set: new Set(),
        add: (...cls) => cls.forEach(c => this.classList._set.add(c)),
        remove: (...cls) => cls.forEach(c => this.classList._set.delete(c)),
        contains: c => this.classList._set.has(c),
        toggle: (c, force) => {
          const on = force === undefined ? !this.classList._set.has(c) : Boolean(force);
          on ? this.classList._set.add(c) : this.classList._set.delete(c);
          return on;
        },
      };
    }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === doc.body || cur === doc.head || cur === doc.documentElement) return true;
        cur = cur.parentElement || cur.parentNode;
      }
      return false;
    }
    set textContent(v) { this._text = String(v ?? ''); this.children = []; }
    get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
    set innerHTML(html) {
      this._innerHTML = String(html);
      this._text = '';
      this.children = [];
      // Parse minimal controls used by overview.js tests.
      if (this.id === 'mimi-overview') {
        const makeBtn = id => {
          const b = new FakeElement('button', doc);
          b.id = id;
          return b;
        };
        const conn = new FakeElement('p', doc);
        conn.className = 'overview-connection';
        const details = new FakeElement('details', doc);
        details.open = /<details\s+open>/.test(this._innerHTML);
        this.append(makeBtn('overview-language'), makeBtn('overview-close'), makeBtn('overview-enter'), conn, details);
      }
    }
    get innerHTML() { return this._innerHTML; }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    addEventListener(name, fn) {
      if (!this.listeners.has(name)) this.listeners.set(name, new Set());
      this.listeners.get(name).add(fn);
    }
    removeEventListener(name, fn) { this.listeners.get(name)?.delete(fn); }
    dispatchEvent(event) {
      for (const fn of this.listeners.get(event.type) || []) fn(event);
    }
    append(...items) {
      for (const x of items) {
        if (x.parentElement) x.remove();
        x.parentElement = this;
        x.parentNode = this;
        this.children.push(x);
      }
    }
    appendChild(x) { this.append(x); return x; }
    insertBefore(x, ref) {
      if (x.parentElement) x.remove();
      x.parentElement = this;
      x.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, x);
      else this.children.push(x);
    }
    replaceChildren(...items) {
      this.replaceCount = (this.replaceCount || 0) + 1;
      for (const c of this.children) { c.parentElement = null; c.parentNode = null; }
      this.children = [];
      this._text = '';
      this.append(...items);
    }
    remove() {
      const p = this.parentElement || this.parentNode;
      if (p) p.children = p.children.filter(c => c !== this);
      this.parentElement = null;
      this.parentNode = null;
    }
    contains(x) { return x === this || this.children.some(c => c.contains(x)); }
    focus() { doc.activeElement = this; }
    showModal() {
      if (this.open) throw new Error('InvalidStateError: dialog already open');
      this.open = true;
    }
    close() { this.open = false; }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    querySelectorAll(sel) {
      const out = [];
      const matches = el => {
        if (sel === ':focus') return el === doc.activeElement;
        if (sel.startsWith('#')) return el.id === sel.slice(1);
        if (sel.startsWith('.')) return el.className.split(/\s+/).includes(sel.slice(1));
        if (sel === 'details[data-progress-key]') return el.tag === 'details' && Boolean(el.dataset.progressKey);
        if (sel === 'details') return el.tag === 'details';
        if (sel === 'small') return el.tag === 'small';
        if (sel === 'button') return el.tag === 'button';
        if (sel === 'summary') return el.tag === 'summary';
        return el.tag === sel.toLowerCase();
      };
      const walk = node => {
        for (const c of node.children) {
          if (matches(c)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
  }

  const storageMap = new Map();
  const storage = {
    getItem: k => storageMap.get(k) ?? null,
    setItem: (k, v) => storageMap.set(k, String(v)),
    removeItem: k => storageMap.delete(k),
  };
  const docListeners = new Map();
  const doc = {
    documentElement: { lang, dataset: {} },
    activeElement: null,
    defaultView: { localStorage: storage, sessionStorage: storage },
    createElement: tag => new FakeElement(tag, doc),
    addEventListener: (name, fn) => {
      if (!docListeners.has(name)) docListeners.set(name, new Set());
      docListeners.get(name).add(fn);
    },
    removeEventListener: (name, fn) => docListeners.get(name)?.delete(fn),
    dispatchEvent: event => {
      for (const fn of docListeners.get(event.type) || []) fn(event);
    },
    getElementById: id => doc.body.querySelector('#' + id),
    querySelector: sel => doc.body.querySelector(sel),
  };
  doc.head = new FakeElement('head', doc);
  doc.body = new FakeElement('body', doc);
  return { doc, storage, storageMap, FakeElement };
}

test('L7 preferences: theme toggle during active run preserves live thread DOM & emits shell:theme', async () => {
  const saved = new Map();
  const calls = [];
  const events = [];
  let toolbarStatus = 'running';
  const doc = {
    documentElement: { dataset: {} },
    defaultView: { localStorage: { getItem: k => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v) } },
    getElementById: () => null,
    querySelector: sel => {
      if (sel === '[data-chat-toolbar]') return { dataset: { status: toolbarStatus } };
      if (sel === '.gu-app') return { tagName: 'DIV' };
      return null;
    },
    createElement: () => ({}),
    head: { appendChild() {} },
  };
  const values = {
    FONT: 'sys',
    FONTS: [{ id: 'sys' }, { id: 'round' }],
    PREFS: [{ id: 'p1', on: false }, { id: 'p2', on: false }, { id: 'p3', on: false }],
    panelSub: 'workers',
  };
  const classes = new Set();
  const ctx = {
    root: {
      ownerDocument: doc,
      dataset: {},
      querySelector: () => null,
      classList: { contains: k => classes.has(k) },
    },
    genuiFlags: { incremental_rendering: false },
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: (name, key, on) => {
        calls.push(name);
        if (name === 'setLayout') on ? classes.add(key) : classes.delete(key);
      },
    },
    http: async () => ({
      version: 1,
      consumers: {},
      values: { off_peak_browsing_enabled: true, auto_collect_follow_enabled: false, proactive_suggestions_enabled: false },
    }),
    ui: { toast() {} },
    on: () => () => {},
    emit: (name, detail) => events.push([name, detail]),
  };

  const dispose = await preferencesFeature.mount(ctx);
  try {
    // Background preference load while panelSub === 'workers' must NOT clobber workers panel via renderPanel.
    assert.equal(calls.includes('renderPanel'), false);

    // Toggling theme during an active run must NOT call renderThread (preserves streaming/GenUI DOM).
    preferencesFeature.actions.theme({}, ctx);
    assert.equal(doc.documentElement.dataset.theme, 'dark');
    assert.equal(calls.includes('renderThread'), false);
    assert.deepEqual(events.find(([n]) => n === 'shell:theme'), ['shell:theme', { theme: 'dark' }]);

    // Toggling sidebar roster preserves run and emits layout event.
    preferencesFeature.actions['roster-toggle']({}, ctx);
    assert.equal(classes.has('no-roster'), true);
    assert.equal(calls.includes('renderThread'), false);
    assert.deepEqual(events.find(([n]) => n === 'workspace:layout'), ['workspace:layout', { key: 'no-roster', value: true }]);

    // Once idle and non-incremental, theme toggle with .gu-app still refreshes thread as before.
    toolbarStatus = 'completed';
    preferencesFeature.actions.theme({}, ctx);
    assert.equal(calls.includes('renderThread'), true);
  } finally {
    dispose();
  }
});

test('L7 connections: background refresh never clobbers non-settings panels (workers/memory/goals)', async () => {
  const panelCalls = [];
  let panelSub = 'workers';
  const rows = Object.keys(SOURCE_ROWS).map(id => ({ id, on: false }));
  let settingsRenderer = () => {};
  const ctx = {
    auth: Object.freeze({ authenticated: true, principal: 'owner', profile: 'default' }),
    root: { querySelector: () => null },
    prototype: {
      get: k => (k === 'CONNECT' ? rows : k === 'panelSub' ? panelSub : settingsRenderer),
      set: (_k, v) => { settingsRenderer = v; },
      call: name => { if (name === 'renderPanel') panelCalls.push(panelSub); },
    },
    emit() {},
    on: () => () => {},
    ui: { toast() {} },
    http: async () => ({
      sources: Object.values(SOURCE_ROWS).map(source => ({
        source, configured: true, healthy: true, enabled: true, full_ready: true, version: 1, actions: ['connect', 'disconnect'],
      })),
    }),
  };

  const dispose = await connectionsFeature.mount(ctx);
  try {
    assert.deepEqual(panelCalls, []);
    panelSub = 'memory';
    await loadConnections(ctx);
    assert.deepEqual(panelCalls, []);
    panelSub = 'settings';
    await loadConnections(ctx);
    assert.deepEqual(panelCalls, ['settings']);
  } finally {
    dispose();
  }
});

test('L7 mimi_memory: switching sidebar view resets unfinished add-mem composing state cleanly', async () => {
  const listeners = new Map();
  const bus = new Map();
  const input = { value: '', focus() {}, setSelectionRange() {} };
  const el = { innerHTML: '', insertAdjacentHTML(_, html) { this.innerHTML = html + this.innerHTML; } };
  const values = {
    MEMORY: [],
    panelSub: 'memory',
    input,
    renderPanel() {},
    settingsPanel(target) { target.innerHTML = ''; },
    grow() {},
    closePanel() {},
  };
  let rememberCalls = 0;
  const ctx = {
    root: {
      querySelector: () => el,
      addEventListener: (n, fn) => listeners.set(n, fn),
      removeEventListener: n => listeners.delete(n),
    },
    slots: { 'p-body': el },
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: (n, ...a) => values[n](...a) },
    http: async path => {
      if (path.endsWith('/scopes')) return { scopes: [{ scope: 'shared:preferences', read: true, write: true }] };
      if (path.includes('/snapshot')) return { owner_ref: 'owner', scope: 'shared:preferences', facts: [], tombstones: [], scope_revision: '1' };
      rememberCalls++;
      return { receipt: { applied: true }, snapshot: { owner_ref: 'owner', scope: 'shared:preferences', facts: [], tombstones: [], scope_revision: '2' }, readback: 'current' };
    },
    ui: { toast() {} },
    emit() {},
    on: (name, fn) => { bus.set(name, fn); return () => bus.delete(name); },
    auth: { authenticated: true, principal: 'owner', profile: 'default' },
  };

  const dispose = memoryFeature.mount(ctx);
  try {
    await memoryFeature.actions.memory({}, ctx);
    await memoryFeature.actions['add-mem']({}, ctx);
    assert.equal(input.value, '记住：');

    // User switches sidebar view without submitting memory.
    bus.get('shell:view')({ id: 'a3' });
    input.value = '记住：normal chat message in another session';
    let prevented = false;
    listeners.get('submit')({ target: { id: 'composer' }, preventDefault() { prevented = true; }, stopImmediatePropagation() {} });
    assert.equal(prevented, false);
    assert.equal(rememberCalls, 0);
  } finally {
    dispose();
  }
});

test('L7 mimi_profiles: preserves live running session on refresh and avoids DOM churn during streaming deltas', async () => {
  const { doc } = createMiniDOM('en');
  const prevDoc = globalThis.document;
  globalThis.document = doc;

  try {
    const appEl = doc.createElement('div');
    const thread = doc.createElement('div');
    const ident = doc.createElement('div');
    const small = doc.createElement('small');
    ident.append(small);
    appEl.append(ident, thread);
    doc.body.append(appEl);

    let currentView = 'mimi';
    const bus = new Map();
    const dispatches = [];
    const ctx = {
      root: appEl,
      auth: { authenticated: true, principal: 'owner', profile: 'default' },
      slots: { ident, thread },
      prototype: { get: k => (k === 'view' ? currentView : null) },
      on: (name, fn) => {
        if (!bus.has(name)) bus.set(name, new Set());
        bus.get(name).add(fn);
        return () => bus.get(name)?.delete(fn);
      },
      dispatch: async (action, payload) => {
        dispatches.push([action, payload]);
        return { session_id: payload.session_id };
      },
      http: async path => {
        if (path.endsWith('/bootstrap')) return { ok: true };
        if (path.endsWith('/bindings')) {
          return {
            routes: [
              { bot_id: 'mimi', native_sid: 'sid-mimi-1', state: 'active', available: true },
              { bot_id: 'a3', native_sid: 'sid-a3-1', state: 'active', available: true },
            ],
            bindings: { mimi: 'default', a3: 'maint' },
            chat_entry: { configured: true },
          };
        }
        return { tasks: [] };
      },
      ui: { toast() {} },
    };

    const dispose = await profilesFeature.mount(ctx);
    try {
      // Initial mount opens both seats once.
      assert.equal(dispatches.filter(([a]) => a === 'chat:open').length, 2);
      const panelNode = small.children[0];
      assert.ok(panelNode);
      const initialReplaces = panelNode.replaceCount || 0;

      // Simulate active streaming run on mimi with multiple token deltas.
      for (let i = 0; i < 5; i++) {
        for (const fn of bus.get('chat:projection') || []) {
          fn({ view: 'mimi', session_id: 'sid-mimi-1', status: 'running', messages: [] });
        }
        await Promise.resolve();
      }
      // Streaming deltas with unchanged profile status must NOT rebuild profile status DOM.
      assert.equal(panelNode.replaceCount || 0, initialReplaces);

      // Refreshing profiles while mimi is running must NOT re-dispatch chat:open for mimi!
      dispatches.length = 0;
      await profilesFeature.actions['profiles:refresh']({}, ctx);
      const reopenedViews = dispatches.filter(([a]) => a === 'chat:open').map(([, p]) => p.view);
      assert.equal(reopenedViews.includes('mimi'), false);
      assert.equal(reopenedViews.includes('a3'), true);
    } finally {
      dispose();
    }
  } finally {
    globalThis.document = prevDoc;
  }
});

test('L7 managed progress: sidebar view switch caches and restores tasks & expanded disclosure state', async () => {
  const { doc } = createMiniDOM('en');
  const parent = doc.createElement('div');
  const thread = doc.createElement('div');
  parent.append(thread);
  doc.body.append(parent);

  let view = 'mimi';
  const listeners = new Map();
  const requests = [];
  const ctx = {
    root: { ownerDocument: doc },
    slots: { thread },
    prototype: { get: () => view },
    on: (name, fn) => { listeners.set(name, fn); return () => listeners.delete(name); },
    http: url => new Promise((resolve, reject) => requests.push({ url, resolve, reject })),
  };

  const dispose = installManagedProgress(ctx);
  try {
    listeners.get('chat:session')({ view: 'mimi', session_id: 'sid-1' });
    requests[0].resolve({
      tasks: [{
        task_id: 'task-bg-1',
        goal: 'Keep running across views',
        state: 'OPEN',
        phase: 'RUNNING',
        waiting_reason: null,
        results: [{ result_id: 'res-1', current: true, verification: 'unverified', receipt_state: 'available', summaries: ['step 1 done'] }],
      }],
    });
    await new Promise(r => setImmediate(r));

    const panel = parent.children.find(x => x.className === 'mimi-progress');
    assert.equal(panel.hidden, false);
    const details = panel.querySelectorAll('details[data-progress-key]')[0];
    details.open = false;
    details.ontoggle();

    // Switch sidebar to org view -> panel hides cleanly.
    view = 'org';
    listeners.get('shell:view')({ id: 'org' });
    assert.equal(panel.hidden, true);

    // Switch back to mimi -> cached progress & collapsed <details> state restore IMMEDIATELY before HTTP completes.
    view = 'mimi';
    listeners.get('shell:view')({ id: 'mimi' });
    listeners.get('chat:session')({ view: 'mimi', session_id: 'sid-1' });
    assert.equal(panel.hidden, false);
    assert.match(panel.textContent, /Keep running across views/);
    const restoredDetails = panel.querySelectorAll('details[data-progress-key]')[0];
    assert.equal(restoredDetails.open, false);
  } finally {
    dispose();
  }
});

test('L7 overview: idempotent open/close, in-place status update, and active run DOM preserved', () => {
  const { doc } = createMiniDOM('zh-CN');
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  const prevEvent = globalThis.Event;
  globalThis.document = doc;
  globalThis.localStorage = doc.defaultView.localStorage;
  globalThis.Event = class Event { constructor(type) { this.type = type; } };

  try {
    doc.defaultView.localStorage.setItem('mimi.overview.dismissed', '1');
    const root = doc.createElement('div');
    root.id = 'app';
    const liveRunNode = doc.createElement('div');
    liveRunNode.id = 'active-stream-node';
    liveRunNode.textContent = 'streaming chunk...';
    root.append(liveRunNode);
    doc.body.append(root);

    const api = mountOverview(root);
    const entry = doc.getElementById('overview-entry');
    const dialog = doc.getElementById('mimi-overview');
    assert.equal(entry.type, 'button');
    assert.equal(dialog.open, false);

    // Open twice is safe (no InvalidStateError).
    entry.onclick();
    entry.onclick();
    assert.equal(dialog.open, true);
    assert.equal(root.inert, true);

    // Expand technical details, toggle language, and update status in-place.
    const details = dialog.querySelector('details');
    details.open = true;
    const statusElBefore = dialog.querySelector('.overview-connection');
    api.status('candidate');
    assert.equal(dialog.querySelector('.overview-connection'), statusElBefore);
    assert.match(statusElBefore.textContent, /工作区已连接/);

    dialog.querySelector('#overview-language').onclick();
    assert.equal(doc.documentElement.lang, 'en');
    assert.equal(dialog.querySelector('details').open, true);

    // Close overview -> active run DOM inside #app is completely untouched!
    dialog.querySelector('#overview-close').onclick();
    assert.equal(dialog.open, false);
    assert.equal(root.inert, false);
    assert.equal(root.querySelector('#active-stream-node'), liveRunNode);
    assert.equal(liveRunNode.textContent, 'streaming chunk...');

    api.dispose();
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
    globalThis.Event = prevEvent;
  }
});

test('Cross-client ChatSession parity: monotonic seq dedup and terminal fencing match CLI HostSessionClient', () => {
  const session = new ChatSession('sess-shared-1');
  assert.equal(session.apply({ name: 'run.started', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 1 } }), true);
  assert.equal(session.apply({ name: 'assistant.delta', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 2, message_id: 'm1', delta: 'Hello ' } }), true);
  // Duplicate seq=2 rejected identically to CLI HostSessionClient.
  assert.equal(session.apply({ name: 'assistant.delta', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 2, message_id: 'm1', delta: 'DUP ' } }), false);
  assert.equal(session.apply({ name: 'assistant.delta', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 3, message_id: 'm1', delta: 'world!' } }), true);
  assert.equal(session.apply({ name: 'run.completed', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 4, message_id: 'm1' } }), true);
  // Late post-terminal delta rejected identically to CLI HostSessionClient.
  assert.equal(session.apply({ name: 'assistant.delta', payload: { session_id: 'sess-shared-1', run_id: 'run-42', seq: 5, message_id: 'm1', delta: ' LATE' } }), false);

  const assistant = session.messages.find(m => m.role === 'assistant');
  assert.equal(assistant.content, 'Hello world!');
  assert.equal(session.status, 'completed');
});
