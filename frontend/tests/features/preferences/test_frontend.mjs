import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/preferences/feature.js';

function fixture({ saved = new Map(), http } = {}) {
  const classes = new Set(), calls = [], notices = [], events = [];
  const doc = {
    documentElement: { dataset: {} },
    defaultView: { localStorage: { getItem: key => saved.get(key) ?? null,
      setItem: (key, value) => saved.set(key, value) } },
    getElementById: () => null, querySelector: () => null,
    createElement: () => ({}), head: { appendChild() {} },
  };
  const values = { FONT: 'sys', FONTS: [{ id: 'sys' }, { id: 'round' }, { id: 'kai' }],
    PREFS: [{ id: 'p1', on: true }, { id: 'p2', on: true }, { id: 'p3', on: false }] };
  const ctx = { root: { ownerDocument: doc, dataset: {}, querySelector: () => null,
    classList: { contains: k => classes.has(k) } },
    prototype: { get: key => values[key], set: (key, value) => { values[key] = value; },
      call: (name, key, on) => {
        calls.push(name);
        if (name === 'setLayout') { on ? classes.add(key) : classes.delete(key); saved.set(key, on ? '1' : ''); }
      } },
    http, ui: { toast: text => notices.push(text) },
    on: () => () => {}, emit: (...args) => events.push(args) };
  return { ctx, doc, values, saved, calls, notices, events };
}
function preferences(version = 0, patch = {}) {
  return { version, timezone: 'Asia/Shanghai', consumers: {}, values: {
    off_peak_browsing_enabled: true, auto_collect_follow_enabled: true,
    proactive_suggestions_enabled: false, ...patch } };
}

test('native display hooks restore theme/font and current shell layout keys', async () => {
  const first = fixture({ http: async () => preferences() });
  await feature.mount(first.ctx);
  feature.actions.theme({}, first.ctx);
  feature.actions.font({ id: 'round' }, first.ctx);
  feature.actions['roster-toggle']({}, first.ctx);
  // The shell can change no-panel after the last display-save.
  first.saved.set('no-panel', '1');
  const next = fixture({ saved: first.saved, http: async () => preferences(2, { proactive_suggestions_enabled: true }) });
  await feature.mount(next.ctx);
  assert.equal(next.doc.documentElement.dataset.theme, 'dark');
  assert.equal(next.values.FONT, 'round');
  assert.equal(next.ctx.root.classList.contains('no-roster'), true);
  assert.equal(next.ctx.root.classList.contains('no-panel'), true);
  assert.equal(next.values.PREFS[2].on, true);
  assert.match(next.ctx.root.dataset.preferencesStatus, /已保存 v2.*等待下次消费者读取/);
});

test('own pref action saves exact boolean/version, reuses ambiguous request, and never fakes success', async () => {
  let fail = true;
  const requests = [];
  const f = fixture({ http: async (path, options) => {
    if (!options) return preferences();
    requests.push(structuredClone(options.body));
    if (fail) throw new Error('Connection lost after possible save');
    return { saved_version: 1, preferences: preferences(1, { off_peak_browsing_enabled: false }) };
  } });
  await feature.mount(f.ctx);
  await assert.rejects(feature.actions.pref({ id: 'p1' }, f.ctx), /Connection lost/);
  assert.equal(f.values.PREFS[0].on, true);
  assert.match(f.ctx.root.dataset.preferencesStatus, /未保存/);
  fail = false;
  await feature.actions.pref({ id: 'p1' }, f.ctx);
  assert.deepEqual(requests[0], requests[1]);
  assert.equal(requests[0].expected_version, 0);
  assert.deepEqual(requests[0].changes, { off_peak_browsing_enabled: false });
  assert.equal(f.values.PREFS[0].on, false);
  assert.match(f.ctx.root.dataset.preferencesStatus, /已保存 v1/);
});

test('stale version refreshes authority, reports conflict and requires new user intent', async () => {
  let gets = 0, patches = 0;
  const f = fixture({ http: async (path, options) => {
    if (!options) return preferences(gets++ === 0 ? 0 : 5, { auto_collect_follow_enabled: false });
    patches++;
    throw Object.assign(new Error('Version conflict'), { status: 409, code: 'VERSION_CONFLICT' });
  } });
  await feature.mount(f.ctx);
  await assert.rejects(feature.actions.pref({ id: 'p3' }, f.ctx), /Version conflict/);
  assert.equal(patches, 1);
  assert.equal(f.values.PREFS[2].on, false);
  assert.equal(f.values.PREFS[1].on, false);
  assert.match(f.ctx.root.dataset.preferencesStatus, /Version conflict/);
});

test('missing backend remains unavailable and malformed readback never becomes saved', async () => {
  let gets = 0;
  const f = fixture({ http: async () => {
    gets++;
    throw new Error('Core unavailable');
  } });
  await feature.mount(f.ctx);
  assert.match(f.ctx.root.dataset.preferencesStatus, /Core unavailable/);
  await assert.rejects(feature.actions.pref({ id: 'p1' }, f.ctx), /Core unavailable/);
  assert.equal(gets, 2);
  const malformed = fixture({ http: async () => ({ version: 1, values: {} }) });
  await feature.mount(malformed.ctx);
  assert.match(malformed.ctx.root.dataset.preferencesStatus, /回读格式错误/);
});

function createPrivacyDomFixture(http) {
  class Node extends EventTarget {
    constructor(tag = 'div') {
      super();
      this.tagName = tag.toUpperCase();
      this.nodeType = 1;
      this.children = [];
      this.parentElement = null;
      this._attrs = new Map();
      this._text = '';
      this._html = '';
      this.disabled = false;
      this.dataset = new Proxy({}, {
        get: (_t, p) => this._attrs.get('data-' + String(p).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_t, p, v) => { this._attrs.set('data-' + String(p).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(v)); return true; },
      });
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    setAttribute(k, v) { if (k === 'disabled') this.disabled = true; this._attrs.set(k, String(v)); }
    removeAttribute(k) { if (k === 'disabled') this.disabled = false; this._attrs.delete(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    hasAttribute(k) { return this._attrs.has(k); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n === 'string') continue;
        n.parentElement = this;
        this.children.push(n);
      }
    }
    appendChild(n) { this.append(n); return n; }
    insertBefore(n, ref) {
      n.parentElement = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, n); else this.children.push(n);
      return n;
    }
    contains(other) {
      let c = other;
      while (c) { if (c === this) return true; c = c.parentElement; }
      return false;
    }
    get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
    set textContent(v) { this._text = String(v ?? ''); this.children = []; }
    get innerHTML() { return this._html; }
    set innerHTML(html) {
      this._html = String(html || '');
      this._text = '';
      this.children = [];
      const stack = [this];
      const re = /<(\/?)([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g;
      let m;
      while ((m = re.exec(this._html))) {
        const parent = stack[stack.length - 1];
        if (m[4]) { parent._text += m[4]; continue; }
        const tag = m[2].toLowerCase();
        if (m[1] === '/') {
          for (let i = stack.length - 1; i > 0; i--) {
            if (stack[i].tagName.toLowerCase() === tag) { stack.length = i; break; }
          }
          continue;
        }
        const attrStr = m[3] || '';
        const selfClosing = attrStr.endsWith('/') || ['input', 'img', 'br', 'hr', 'meta', 'link'].includes(tag);
        const el = new Node(tag);
        el.ownerDocument = doc;
        const are = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
        let am;
        while ((am = are.exec(attrStr.endsWith('/') ? attrStr.slice(0, -1) : attrStr))) {
          el.setAttribute(am[1], am[2] ?? am[3] ?? '');
        }
        parent.append(el);
        if (!selfClosing) stack.push(el);
      }
    }
    querySelectorAll(sel) {
      const sels = sel.split(',').map(s => s.trim()).filter(Boolean);
      const matchSimple = (el, part) => {
        let rest = part;
        const tm = rest.match(/^[a-zA-Z0-9_-]+/);
        if (tm) { if (el.tagName !== tm[0].toUpperCase()) return false; rest = rest.slice(tm[0].length); }
        for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) if (el.id !== m[1]) return false;
        rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
        for (const m of rest.matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)) {
          if (m[2] !== undefined) { if (el.getAttribute(m[1]) !== m[2]) return false; }
          else if (!el.hasAttribute(m[1])) return false;
        }
        return true;
      };
      const out = [];
      const visit = node => {
        for (const ch of node.children) {
          if (sels.some(s => matchSimple(ch, s))) out.push(ch);
          visit(ch);
        }
      };
      visit(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel.split(',').some(s => {
          const t = s.trim();
          const m = t.match(/^\[([^\]=]+)(?:="([^"]*)")?\]$/);
          if (m) return m[2] !== undefined ? cur.getAttribute(m[1]) === m[2] : cur.hasAttribute(m[1]);
          return false;
        })) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
  }
  const saved = new Map();
  const doc = new EventTarget();
  const htmlEl = new Node('html');
  htmlEl.lang = 'zh-CN';
  htmlEl.ownerDocument = doc;
  const head = new Node('head'); head.ownerDocument = doc;
  const body = new Node('body'); body.ownerDocument = doc;
  const app = new Node('div'); app.id = 'app'; app.ownerDocument = doc;
  const pBody = new Node('div'); pBody.id = 'p-body'; pBody.ownerDocument = doc;
  const prefBtn = new Node('button'); prefBtn.setAttribute('data-act', 'pref'); prefBtn.ownerDocument = doc;
  pBody.append(prefBtn);
  app.append(pBody);
  body.append(app);
  htmlEl.append(head, body);
  doc.documentElement = htmlEl;
  doc.head = head;
  doc.body = body;
  doc.createElement = tag => { const n = new Node(tag); n.ownerDocument = doc; return n; };
  doc.getElementById = id => htmlEl.querySelector(`#${id}`);
  doc.querySelector = s => htmlEl.querySelector(s);
  doc.defaultView = {
    localStorage: { getItem: k => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, String(v)) },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  };

  const values = {
    FONT: 'sys',
    FONTS: [{ id: 'sys' }],
    PREFS: [{ id: 'p1', on: true }, { id: 'p2', on: true }, { id: 'p3', on: false }],
    panelSub: 'settings',
  };
  const notices = [];
  const listeners = new Map();
  const ctx = {
    root: app,
    prototype: { get: k => values[k], set: (k, v) => { values[k] = v; }, call: () => {} },
    http,
    ui: { toast: text => notices.push(text) },
    on: (name, fn) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit: (name, detail) => {
      for (const fn of listeners.get(name) || []) fn(detail);
    },
  };
  const click = el => {
    const ev = new Event('click', { bubbles: true });
    Object.defineProperty(ev, 'target', { value: el });
    doc.dispatchEvent(ev);
  };
  return { ctx, doc, pBody, notices, click };
}

test('403 PRIVACY_MODE_REQUIRED and 409 VERSION_CONFLICT keep privacyState.enabled === true via err.details or re-fetch', async () => {
  // Case 1: 403 PRIVACY_MODE_REQUIRED with err.details snapshot
  let patchCount = 0;
  const f1 = createPrivacyDomFixture(async (url, opts) => {
    if (url === '/api/features/preferences') return preferences();
    if (url === '/api/features/preferences/privacy' && !opts) {
      return { enabled: true, status: 'active', engine_ready: true, generation: 2, version: 3, revoked: false, last_failure: null };
    }
    if (url === '/api/features/preferences/privacy' && opts?.method === 'PATCH') {
      patchCount += 1;
      throw Object.assign(new Error('Privacy protection cannot be disabled in required mode'), {
        status: 403,
        code: 'PRIVACY_MODE_REQUIRED',
        details: { enabled: true, status: 'active', engine_ready: true, generation: 2, version: 3, revoked: false, last_failure: null },
      });
    }
    return {};
  });
  const stop1 = await feature.mount(f1.ctx);
  try {
    f1.ctx.emit('shell:render-panel', { panelSub: 'settings' });
    await new Promise(r => setTimeout(r, 10));
    assert.equal(f1.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="on"]').getAttribute('aria-pressed'), 'true');
    assert.equal(f1.pBody.querySelector('[data-v18-privacy-status]').getAttribute('data-v18-privacy-status'), 'active');

    f1.click(f1.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="off"]'));
    await new Promise(r => setTimeout(r, 10));
    assert.equal(patchCount, 1);
    assert.equal(f1.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="on"]').getAttribute('aria-pressed'), 'true');
    assert.equal(f1.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="off"]').getAttribute('aria-pressed'), 'false');
    assert.equal(f1.pBody.querySelector('[data-v18-privacy-status]').getAttribute('data-v18-privacy-status'), 'active');
    assert.equal(f1.notices.length, 1);
  } finally {
    stop1();
  }

  // Case 2: 403 PRIVACY_MODE_REQUIRED without err.details re-fetches GET /privacy and keeps enabled=true;
  // 409 VERSION_CONFLICT updates version from err.details while keeping enabled=true
  let privacyGets = 0;
  const patchVersions = [];
  const f2 = createPrivacyDomFixture(async (url, opts) => {
    if (url === '/api/features/preferences') return preferences();
    if (url === '/api/features/preferences/privacy' && !opts) {
      privacyGets += 1;
      return { enabled: true, status: 'active', engine_ready: true, generation: 1, version: 4, revoked: false, last_failure: null };
    }
    if (url === '/api/features/preferences/privacy' && opts?.method === 'PATCH') {
      patchVersions.push(opts.body.expected_version);
      if (patchVersions.length === 1) {
        throw Object.assign(new Error('Required'), { status: 403, code: 'PRIVACY_MODE_REQUIRED' });
      }
      throw Object.assign(new Error('Conflict'), {
        status: 409,
        code: 'VERSION_CONFLICT',
        details: { enabled: true, status: 'active', engine_ready: true, generation: 1, version: 7, revoked: false, last_failure: null },
      });
    }
    return {};
  });
  const stop2 = await feature.mount(f2.ctx);
  try {
    f2.ctx.emit('shell:render-panel', { panelSub: 'settings' });
    await new Promise(r => setTimeout(r, 10));
    f2.click(f2.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="off"]'));
    await new Promise(r => setTimeout(r, 10));
    assert.equal(privacyGets, 2, 'Should re-fetch privacy state when err.details is absent');
    assert.equal(f2.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="on"]').getAttribute('aria-pressed'), 'true');

    f2.click(f2.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="off"]'));
    await new Promise(r => setTimeout(r, 10));
    assert.equal(f2.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="on"]').getAttribute('aria-pressed'), 'true');
    assert.equal(f2.pBody.querySelector('[data-v18-privacy-status]').getAttribute('data-v18-privacy-status'), 'active');

    f2.click(f2.pBody.querySelector('[data-v18-act="privacy-toggle"][data-value="on"]'));
    await new Promise(r => setTimeout(r, 10));
    assert.equal(patchVersions[2], 7, '409 VERSION_CONFLICT details must update local version');
  } finally {
    stop2();
  }
});
