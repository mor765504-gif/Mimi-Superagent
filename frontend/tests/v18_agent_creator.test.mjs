import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  WANZI_PALETTES,
  WANZI_PARTS,
  WANZI_PRESETS,
  AGENT_STATE_EXPRESSIONS,
} from '../web/shared/avatar/wanzi.js';
import {
  STORAGE_KEY,
  PREVIEW_STATES,
  loadCustomAgents,
  saveCustomAgent,
  mountAgentCreator,
  openAgentCreator,
} from '../web/features/agent_creator/feature.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const FEATURE_JS_PATH = resolve(__dirname, '../web/features/agent_creator/feature.js');
const CREATOR_CSS_PATH = resolve(__dirname, '../web/features/agent_creator/creator.css');

function createDomEnv({ lang = 'zh-CN' } = {}) {
  class FakeClassList {
    constructor(el) {
      this.el = el;
    }
    add(...cls) {
      for (const c of cls) if (c) this.el._classSet.add(c);
    }
    remove(...cls) {
      for (const c of cls) this.el._classSet.delete(c);
    }
    toggle(c, force) {
      if (force === undefined) {
        if (this.el._classSet.has(c)) {
          this.el._classSet.delete(c);
          return false;
        }
        this.el._classSet.add(c);
        return true;
      }
      if (force) {
        this.el._classSet.add(c);
        return true;
      }
      this.el._classSet.delete(c);
      return false;
    }
    contains(c) {
      return this.el._classSet.has(c);
    }
  }

  function createEvent(type, init = {}) {
    const ev = {
      type,
      bubbles: Boolean(init.bubbles),
      cancelable: Boolean(init.cancelable),
      detail: init.detail,
      key: init.key || '',
      defaultPrevented: false,
      target: null,
      currentTarget: null,
      _stopped: false,
      preventDefault() {
        this.defaultPrevented = true;
      },
      stopPropagation() {
        this._stopped = true;
      },
    };
    return ev;
  }

  class FakeNode {
    constructor(tagName = 'div') {
      this.tagName = tagName.toUpperCase();
      this.nodeType = 1;
      this.ownerDocument = document;
      this.children = [];
      this.childNodes = this.children;
      this.parentElement = null;
      this.parentNode = null;
      this._attrs = new Map();
      this._classSet = new Set();
      this.classList = new FakeClassList(this);
      this._listeners = new Map();
      this._innerHTML = '';
      this._textContent = '';
      this.value = '';
      this.type = '';
      this.style = {};
      this.dataset = new Proxy(
        {},
        {
          get: (_t, prop) => this._attrs.get(`data-${String(prop).replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`),
          set: (_t, prop, val) => {
            this._attrs.set(`data-${String(prop).replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`, String(val));
            return true;
          },
        },
      );
    }
    get id() {
      return this._attrs.get('id') || '';
    }
    set id(v) {
      this.setAttribute('id', v);
    }
    get className() {
      return [...this._classSet].join(' ');
    }
    set className(v) {
      this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set('class', this.className);
    }
    get hidden() {
      return this._attrs.has('hidden');
    }
    set hidden(v) {
      if (v) this._attrs.set('hidden', '');
      else this._attrs.delete('hidden');
    }
    get textContent() {
      return this._textContent + this.children.map((c) => c.textContent).join('');
    }
    set textContent(v) {
      this._textContent = String(v ?? '');
      this.children = [];
    }
    hasAttribute(k) {
      return this._attrs.has(k);
    }
    getAttribute(k) {
      return this._attrs.has(k) ? this._attrs.get(k) : null;
    }
    setAttribute(k, v) {
      if (k === 'class') {
        this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      }
      if (k === 'value') {
        this.value = String(v);
      }
      if (k === 'type') {
        this.type = String(v);
      }
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      this._attrs.delete(k);
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    dispatchEvent(event) {
      if (!event.target) event.target = this;
      let cur = this;
      while (cur) {
        event.currentTarget = cur;
        const handlers = cur._listeners?.get(event.type);
        if (handlers) {
          for (const fn of [...handlers]) fn(event);
        }
        if (event._stopped || !event.bubbles) break;
        cur = cur.parentElement || (cur === documentElement ? document : null);
      }
      return !event.defaultPrevented;
    }
    click() {
      const ev = createEvent('click', { bubbles: true, cancelable: true });
      this.dispatchEvent(ev);
      if (!ev.defaultPrevented && this.tagName === 'BUTTON' && (this.type === 'submit' || !this.type)) {
        const form = this.closest('form');
        if (form) {
          form.dispatchEvent(createEvent('submit', { bubbles: true, cancelable: true }));
        }
      }
    }
    focus() {
      document.activeElement = this;
    }
    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n === 'string') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
      this.parentNode = null;
    }
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this._textContent = '';
      this.children = [];
      parseChildrenInto(this, this._innerHTML);
    }
    get innerHTML() {
      return this._innerHTML;
    }
    querySelectorAll(sel) {
      const selectors = sel.split(',').map((s) => s.trim()).filter(Boolean);
      const out = [];
      const visit = (node) => {
        for (const ch of node.children) {
          if (selectors.some((s) => matchesSelector(ch, s))) out.push(ch);
          visit(ch);
        }
      };
      visit(this);
      return out;
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
    closest(sel) {
      const selectors = sel.split(',').map((s) => s.trim()).filter(Boolean);
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (selectors.some((s) => matchesSelector(cur, s))) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
  }

  function matchesSimple(el, part) {
    if (!el || el.nodeType !== 1) return false;
    let rest = part.trim();
    const tagMatch = rest.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) {
      if (el.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) {
      if (el.id !== m[1]) return false;
    }
    rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
    for (const m of rest.matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)) {
      if (m[2] !== undefined) {
        if (el.getAttribute(m[1]) !== m[2]) return false;
      } else if (!el.hasAttribute(m[1])) {
        return false;
      }
    }
    rest = rest.replace(/\[[^\]]+\]/g, '');
    for (const m of rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
      if (!el._classSet.has(m[1])) return false;
    }
    return true;
  }

  function matchesSelector(el, sel) {
    const parts = sel.trim().split(/\s+/);
    if (!matchesSimple(el, parts[parts.length - 1])) return false;
    let cur = el.parentElement;
    for (let i = parts.length - 2; i >= 0; i -= 1) {
      while (cur && !matchesSimple(cur, parts[i])) cur = cur.parentElement;
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  }

  function parseAttrs(str, el) {
    const re = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
    let m;
    while ((m = re.exec(str))) {
      el.setAttribute(m[1], m[2] ?? m[3] ?? '');
    }
  }

  function parseChildrenInto(root, html) {
    const stack = [root];
    const tokenRe = /<(\/?)([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(html))) {
      const parent = stack[stack.length - 1];
      if (m[4]) {
        parent._textContent += m[4];
        continue;
      }
      const closing = m[1] === '/';
      const tag = m[2].toLowerCase();
      const attrStr = m[3] || '';
      const selfClosing = attrStr.endsWith('/') || ['input', 'img', 'br', 'hr', 'meta', 'link'].includes(tag);
      if (closing) {
        for (let i = stack.length - 1; i > 0; i -= 1) {
          if (stack[i].tagName.toLowerCase() === tag) {
            stack.length = i;
            break;
          }
        }
        continue;
      }
      const el = new FakeNode(tag);
      parseAttrs(attrStr.endsWith('/') ? attrStr.slice(0, -1) : attrStr, el);
      parent.append(el);
      if (!selfClosing) stack.push(el);
    }
  }

  const docListeners = new Map();
  const winListeners = new Map();
  const store = new Map();
  const localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => {
      store.set(k, String(v));
    },
    removeItem: (k) => {
      store.delete(k);
    },
  };

  class MockCustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
      this.bubbles = Boolean(init.bubbles);
    }
  }

  const win = {
    localStorage,
    CustomEvent: MockCustomEvent,
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      winListeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      for (const fn of [...(winListeners.get(event.type) || [])]) fn(event);
      return true;
    },
  };

  const document = {
    nodeType: 9,
    activeElement: null,
    defaultView: win,
    createElement: (tag) => new FakeNode(tag),
    querySelector: (sel) => documentElement.querySelector(sel),
    querySelectorAll: (sel) => documentElement.querySelectorAll(sel),
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      docListeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
      return !event.defaultPrevented;
    },
  };

  const documentElement = new FakeNode('html');
  documentElement.lang = lang;
  const body = new FakeNode('body');
  document.documentElement = documentElement;
  document.body = body;
  documentElement.append(body);

  // Allow document-level delegation from FakeNode bubbling.
  document._listeners = docListeners;

  const ctxBus = new Map();
  const ctx = {
    doc: document,
    win,
    storage: localStorage,
    root: body,
    on(name, fn) {
      if (!ctxBus.has(name)) ctxBus.set(name, new Set());
      ctxBus.get(name).add(fn);
      return () => ctxBus.get(name)?.delete(fn);
    },
    emit(name, detail) {
      for (const fn of [...(ctxBus.get(name) || [])]) fn(detail);
    },
  };

  return { document, body, win, localStorage, ctx, CustomEvent: MockCustomEvent, createEvent };
}

test('agent_creator/feature.js is clean-room with zero Node built-ins', () => {
  const src = readFileSync(FEATURE_JS_PATH, 'utf8');
  assert.doesNotMatch(src, /from\s+['"]node:/);
  assert.doesNotMatch(src, /require\s*\(\s*['"](fs|path|crypto|os|child_process)/);
  assert.doesNotMatch(src, /open-grokbot/i);
});

test('loadCustomAgents and saveCustomAgent validate, persist, and dispatch events', () => {
  const env = createDomEnv();
  assert.equal(STORAGE_KEY, 'mimi.custom_agents.v1');
  assert.deepEqual(loadCustomAgents(env.localStorage), []);

  env.localStorage.setItem(STORAGE_KEY, '{not-valid-json');
  assert.deepEqual(loadCustomAgents(env.localStorage), []);

  env.localStorage.setItem(STORAGE_KEY, JSON.stringify({ not: 'an-array' }));
  assert.deepEqual(loadCustomAgents(env.localStorage), []);

  env.localStorage.removeItem(STORAGE_KEY);
  assert.throws(() => saveCustomAgent({ name: '   ' }, { storage: env.localStorage, win: env.win }), /required/i);

  const winEvents = [];
  const ctxEvents = [];
  env.win.addEventListener('mimi:agent-created', (ev) => winEvents.push(ev.detail));

  const saved1 = saveCustomAgent(
    {
      name: '韩国市场研究',
      role: '竞品追踪',
      model: 'gpt-6.1',
      wanziSpec: { palette: 'lavender', eyes: 'wink', mouth: 'smile', blush: 'slash', accessory: 'sparkle' },
    },
    { storage: env.localStorage, win: env.win, emit: (n, d) => ctxEvents.push({ n, d }) },
  );

  assert.ok(saved1.id);
  assert.equal(saved1.name, '韩国市场研究');
  assert.equal(saved1.role, '竞品追踪');
  assert.equal(saved1.model, 'gpt-6.1');
  assert.equal(saved1.status, 'idle');
  assert.ok(saved1.createdAt);
  assert.equal(saved1.wanziSpec.palette, 'lavender');
  assert.equal(saved1.wanziSpec.eyes, 'wink');
  assert.equal(saved1.wanzi.palette, 'lavender');

  assert.equal(winEvents.length, 1);
  assert.equal(winEvents[0].id, saved1.id);
  assert.equal(ctxEvents.length, 1);
  assert.equal(ctxEvents[0].n, 'mimi:agent-created');
  assert.equal(ctxEvents[0].d.id, saved1.id);

  const saved2 = saveCustomAgent(
    { name: '论文助手', wanziSpec: { palette: 'mint' } },
    { storage: env.localStorage, win: env.win },
  );

  const loaded = loadCustomAgents(env.localStorage);
  assert.equal(loaded.length, 2);
  assert.equal(loaded[0].id, saved1.id);
  assert.equal(loaded[1].id, saved2.id);
});

test('opens via delegated click, mimi:open-agent-creator, ctx.on, and openAgentCreator', () => {
  const env = createDomEnv();
  const trigger = env.document.createElement('button');
  trigger.setAttribute('data-act', 'open-agent-creator');
  env.body.append(trigger);

  const ctrl = mountAgentCreator(env.ctx);
  assert.equal(ctrl.isOpen(), false);

  // 1. Delegated click trigger
  trigger.click();
  assert.equal(ctrl.isOpen(), true);
  const modal = env.document.querySelector('[data-agent-creator-modal="true"]');
  assert.ok(modal);
  assert.equal(modal.getAttribute('role'), 'dialog');
  assert.equal(modal.getAttribute('aria-modal'), 'true');
  assert.match(modal.querySelector('#wanzi-creator-title')?.textContent || '', /创建丸子 Agent/);

  // Idempotent when already open: keep user input intact
  const nameInput = modal.querySelector('[data-creator-field="name"]');
  nameInput.value = '保留草稿';
  env.document.dispatchEvent(new env.CustomEvent('mimi:open-agent-creator'));
  assert.equal(env.document.querySelectorAll('[data-agent-creator-modal="true"]').length, 1);
  assert.equal(modal.querySelector('[data-creator-field="name"]').value, '保留草稿');

  // Close via Escape
  env.document.dispatchEvent(env.createEvent('keydown', { key: 'Escape' }));
  assert.equal(ctrl.isOpen(), false);
  assert.equal(env.document.querySelector('[data-agent-creator-modal="true"]'), null);

  // 2. Open via document CustomEvent
  env.document.dispatchEvent(new env.CustomEvent('mimi:open-agent-creator'));
  assert.equal(ctrl.isOpen(), true);
  ctrl.close();

  // 3. Open via ctx.emit('mimi:open-agent-creator')
  env.ctx.emit('mimi:open-agent-creator', {});
  assert.equal(ctrl.isOpen(), true);
  ctrl.close();
  ctrl.dispose();

  // 4. openAgentCreator mounts on demand and opens
  const onDemandCtrl = openAgentCreator(env.ctx);
  assert.equal(onDemandCtrl.isOpen(), true);
  assert.ok(env.document.querySelector('[data-agent-creator-modal="true"]'));
  onDemandCtrl.dispose();
});

test('renders 96x96 preview, 6 state chips, presets, 8 palettes, part fine-tuners, and randomize', () => {
  const env = createDomEnv();
  const ctrl = openAgentCreator(env.ctx);
  const modal = ctrl.getElement();

  // Live 96x96 preview stage
  const previewStage = modal.querySelector('[data-preview-stage="true"]');
  const previewAvatar = previewStage.querySelector('.wanzi-avatar');
  assert.ok(previewAvatar);
  assert.match(previewAvatar.getAttribute('style') || '', /width:\s*96px;\s*height:\s*96px;/);

  // All 6 state-preview chips
  assert.deepEqual(
    PREVIEW_STATES.map((s) => s.id),
    ['idle', 'thinking', 'running', 'done', 'blocked', 'sleeping'],
  );
  const stateChips = modal.querySelectorAll('[data-preview-state]');
  assert.equal(stateChips.length, 6);

  // All 8 palette swatches
  const swatches = modal.querySelectorAll('[data-palette-id]');
  assert.equal(swatches.length, WANZI_PALETTES.length);
  assert.deepEqual(
    swatches.map((s) => s.getAttribute('data-palette-id')),
    ['cream', 'lavender', 'sky', 'mint', 'blush', 'butter', 'coral', 'slate'],
  );

  // Select 'mint' palette and verify selected ring + preview update
  const mintSwatch = modal.querySelector('[data-palette-id="mint"]');
  mintSwatch.click();
  assert.equal(mintSwatch.getAttribute('aria-pressed'), 'true');
  assert.equal(mintSwatch.classList.contains('is-selected'), true);
  assert.equal(previewStage.querySelector('.wanzi-avatar').getAttribute('data-wanzi-palette'), 'mint');

  // Test state-preview chips overlay AGENT_STATE_EXPRESSIONS while preserving chosen palette
  for (const st of PREVIEW_STATES) {
    const chip = modal.querySelector(`[data-preview-state="${st.id}"]`);
    chip.click();
    assert.equal(chip.getAttribute('aria-pressed'), 'true');
    const av = previewStage.querySelector('.wanzi-avatar');
    assert.equal(av.getAttribute('data-wanzi-state'), st.id);
    assert.equal(av.getAttribute('data-wanzi-palette'), 'mint');
    if (st.id !== 'idle') {
      assert.equal(av.getAttribute('data-wanzi-eyes'), AGENT_STATE_EXPRESSIONS[st.id].eyes);
      assert.equal(av.getAttribute('data-wanzi-mouth'), AGENT_STATE_EXPRESSIONS[st.id].mouth);
      assert.equal(av.getAttribute('data-wanzi-accessory'), AGENT_STATE_EXPRESSIONS[st.id].accessory);
    }
  }

  // Test expression presets
  const presets = modal.querySelectorAll('[data-preset-id]');
  assert.equal(presets.length, WANZI_PRESETS.length);
  modal.querySelector('[data-preset-id="cookie"]').click();
  assert.equal(ctrl.getSpec().palette, 'butter');
  assert.equal(ctrl.getSpec().accessory, 'cookie');
  assert.equal(previewStage.querySelector('.wanzi-avatar').getAttribute('data-wanzi-palette'), 'butter');
  assert.equal(previewStage.querySelector('.wanzi-avatar').getAttribute('data-wanzi-state'), 'idle');

  // Test all part fine-tuners
  assert.equal(modal.querySelectorAll('[data-part="eyes"]').length, WANZI_PARTS.eyes.length);
  assert.equal(modal.querySelectorAll('[data-part="mouth"]').length, WANZI_PARTS.mouths.length);
  assert.equal(modal.querySelectorAll('[data-part="blush"]').length, WANZI_PARTS.blush.length);
  assert.equal(modal.querySelectorAll('[data-part="accessory"]').length, WANZI_PARTS.accessories.length);

  modal.querySelector('[data-part="eyes"][data-value="wink"]').click();
  modal.querySelector('[data-part="mouth"][data-value="open"]').click();
  modal.querySelector('[data-part="blush"][data-value="slash"]').click();
  modal.querySelector('[data-part="accessory"][data-value="sparkle"]').click();

  const avAfterParts = previewStage.querySelector('.wanzi-avatar');
  assert.equal(avAfterParts.getAttribute('data-wanzi-eyes'), 'wink');
  assert.equal(avAfterParts.getAttribute('data-wanzi-mouth'), 'open');
  assert.equal(avAfterParts.getAttribute('data-wanzi-blush'), 'slash');
  assert.equal(avAfterParts.getAttribute('data-wanzi-accessory'), 'sparkle');

  // Test Randomize button
  modal.querySelector('[data-creator-act="randomize"]').click();
  const randSpec = ctrl.getSpec();
  assert.ok(WANZI_PALETTES.some((p) => p.id === randSpec.palette));
  assert.ok(WANZI_PARTS.eyes.includes(randSpec.eyes));
  assert.ok(WANZI_PARTS.mouths.includes(randSpec.mouth));
  assert.ok(WANZI_PARTS.blush.includes(randSpec.blush));
  assert.ok(WANZI_PARTS.accessories.includes(randSpec.accessory));

  ctrl.dispose();
});

test('validates required name, saves agent on submit, and supports cancel/backdrop close', () => {
  const env = createDomEnv();
  const winCreated = [];
  const ctxCreated = [];
  env.win.addEventListener('mimi:agent-created', (ev) => winCreated.push(ev.detail));
  env.ctx.on('mimi:agent-created', (detail) => ctxCreated.push(detail));

  const ctrl = openAgentCreator(env.ctx);
  const modal = ctrl.getElement();

  // Attempt save without name -> blocked with inline error
  modal.querySelector('[data-creator-act="save"]').click();
  assert.equal(ctrl.isOpen(), true);
  assert.equal(modal.querySelector('[data-creator-field="name"]').getAttribute('aria-invalid'), 'true');
  assert.equal(modal.querySelector('[data-creator-error]').hidden, false);
  assert.equal(loadCustomAgents(env.localStorage).length, 0);
  assert.equal(winCreated.length, 0);

  // Fill valid name, role, model & customize palette/eyes
  const nameInput = modal.querySelector('[data-creator-field="name"]');
  nameInput.value = '韩国市场研究';
  nameInput.dispatchEvent(env.createEvent('input', { bubbles: true }));
  assert.equal(modal.querySelector('[data-creator-error]').hidden, true);

  modal.querySelector('[data-creator-field="role"]').value = '韩区渠道与竞品分析';
  modal.querySelector('[data-creator-field="model"]').value = 'gpt-6.1';
  modal.querySelector('[data-palette-id="sky"]').click();
  modal.querySelector('[data-part="eyes"][data-value="half"]').click();

  modal.querySelector('[data-creator-act="save"]').click();

  assert.equal(ctrl.isOpen(), false);
  assert.equal(env.document.querySelector('[data-agent-creator-modal="true"]'), null);

  const stored = loadCustomAgents(env.localStorage);
  assert.equal(stored.length, 1);
  assert.equal(stored[0].name, '韩国市场研究');
  assert.equal(stored[0].role, '韩区渠道与竞品分析');
  assert.equal(stored[0].model, 'gpt-6.1');
  assert.equal(stored[0].status, 'idle');
  assert.equal(stored[0].wanziSpec.palette, 'sky');
  assert.equal(stored[0].wanziSpec.eyes, 'half');

  assert.equal(winCreated.length, 1);
  assert.equal(winCreated[0].name, '韩国市场研究');
  assert.equal(ctxCreated.length, 1);
  assert.equal(ctxCreated[0].id, stored[0].id);

  // Cancel button closes without saving
  ctrl.open();
  ctrl.getElement().querySelector('[data-creator-field="name"]').value = '未保存草稿';
  ctrl.getElement().querySelector('[data-creator-act="cancel"]').click();
  assert.equal(ctrl.isOpen(), false);
  assert.equal(loadCustomAgents(env.localStorage).length, 1);

  // Backdrop click closes without saving
  ctrl.open();
  const backdrop = env.document.querySelector('[data-agent-creator-backdrop="true"]');
  backdrop.dispatchEvent(env.createEvent('click', { bubbles: true }));
  assert.equal(ctrl.isOpen(), false);

  ctrl.dispose();
});

test('creator.css supports dark OLED, light glass, pixelated preview, reduced motion, and 390px mobile', () => {
  const css = readFileSync(CREATOR_CSS_PATH, 'utf8');
  assert.match(css, /:root\[data-theme="dark"\]/);
  assert.match(css, /:root:not\(\[data-theme="dark"\]\)/);
  assert.match(css, /backdrop-filter:\s*blur\(/);
  assert.match(css, /\.wanzi-creator-modal/);
  assert.match(css, /\.wanzi-creator-preview\s+\.wanzi-avatar[\s\S]*width:\s*96px;\s*height:\s*96px;/);
  assert.match(css, /image-rendering:\s*pixelated;/);
  assert.match(css, /@media\s*\(max-width:\s*520px\)/);
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
});
