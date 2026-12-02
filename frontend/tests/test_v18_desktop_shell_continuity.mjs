import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  tasksHTML,
  resetLaneTracking,
} from '../web/shared/workshop/tasks.js';
import {
  beam,
  resetBeamHistory,
  getActiveBeamCount,
} from '../web/shared/workshop/beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function createDesktopDomEnv({
  lang = 'zh-CN',
  innerWidth = 1440,
  innerHeight = 900,
  search = '',
  host = null,
  reducedMotion = false,
  prefersDark = false,
} = {}) {
  class FakeClassList {
    constructor(el) { this.el = el; }
    add(...cls) { cls.forEach(c => c && this.el._classSet.add(c)); }
    remove(...cls) { cls.forEach(c => this.el._classSet.delete(c)); }
    toggle(c, force) {
      if (force === undefined) {
        if (this.el._classSet.has(c)) { this.el._classSet.delete(c); return false; }
        this.el._classSet.add(c); return true;
      }
      if (force) { this.el._classSet.add(c); return true; }
      this.el._classSet.delete(c); return false;
    }
    contains(c) { return this.el._classSet.has(c); }
  }

  class FakeNode extends EventTarget {
    constructor(tagName = 'div') {
      super();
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
      this.style = {
        _props: new Map(),
        setProperty: (k, v) => this.style._props.set(k, v),
        removeProperty: k => this.style._props.delete(k),
      };
      this.dataset = new Proxy({}, {
        get: (_t, prop) => this._attrs.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_t, prop, val) => {
          this._attrs.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(val));
          return true;
        },
        deleteProperty: (_t, prop) => {
          this._attrs.delete('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()));
          return true;
        },
      });
      this._innerHTML = '';
      this._textContent = '';
      this.value = '';
      this.placeholder = '';
      this.hidden = false;
      this.open = false;
      this.checked = false;
      this.disabled = false;
      this.scrollTop = 0;
      this.scrollHeight = 800;
      this.clientHeight = 500;
      this.clientWidth = 800;
      this.offsetWidth = 220;
      this.offsetHeight = 180;
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return [...this._classSet].join(' '); }
    set className(v) {
      this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set('class', this.className);
    }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === document.body || cur === document.head || cur === document.documentElement) return true;
        cur = cur.parentElement || cur.parentNode;
      }
      return false;
    }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(v) { this._textContent = String(v ?? ''); this.children = []; }
    get firstChild() { return this.children[0] || null; }
    get firstElementChild() { return this.children[0] || null; }
    get lastChild() { return this.children[this.children.length - 1] || null; }
    get nextSibling() { return this.nextElementSibling; }
    get nextElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
    }
    get attributes() { return [...this._attrs.entries()].map(([name, value]) => ({ name, value })); }
    getAttributeNames() { return [...this._attrs.keys()]; }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      if (k === 'open') this.open = true;
      if (k === 'hidden') this.hidden = true;
      if (k === 'checked') this.checked = true;
      if (k === 'value') this.value = String(v);
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      if (k === 'open') this.open = false;
      if (k === 'hidden') this.hidden = false;
      if (k === 'checked') this.checked = false;
      this._attrs.delete(k);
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
    appendChild(n) { this.append(n); return n; }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (!n || typeof n === 'string') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        this.children.unshift(n);
      }
    }
    insertBefore(node, ref) {
      if (node.parentElement) node.remove();
      node.parentElement = this;
      node.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      return node;
    }
    replaceChild(next, old) {
      const idx = this.children.indexOf(old);
      if (idx < 0) return old;
      if (next.parentElement) next.remove();
      next.parentElement = this;
      next.parentNode = this;
      this.children.splice(idx, 1, next);
      old.parentElement = null;
      old.parentNode = null;
      return old;
    }
    replaceChildren(...nodes) {
      for (const ch of this.children) { ch.parentElement = null; ch.parentNode = null; }
      this.children = [];
      this.append(...nodes);
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
      this.parentNode = null;
    }
    replaceWith(node) {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      node.parentElement = this.parentElement;
      node.parentNode = this.parentElement;
      if (idx >= 0) this.parentElement.children.splice(idx, 1, node);
      this.parentElement = null;
      this.parentNode = null;
    }
    cloneNode(deep = false) {
      const c = new FakeNode(this.tagName);
      for (const [k, v] of this._attrs.entries()) c.setAttribute(k, v);
      c._textContent = this._textContent;
      c._innerHTML = this._innerHTML;
      c.open = this.open;
      c.hidden = this.hidden;
      c.value = this.value;
      if (deep) {
        for (const ch of this.children) c.append(ch.cloneNode(true));
      }
      return c;
    }
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this._textContent = '';
      this.children = [];
      parseChildrenInto(this, this._innerHTML);
    }
    get innerHTML() { return this._innerHTML; }
    insertAdjacentHTML(pos, html) {
      const tmp = new FakeNode('div');
      tmp.innerHTML = html;
      const list = [...tmp.children];
      if (pos === 'afterbegin') {
        for (let i = list.length - 1; i >= 0; i--) this.prepend(list[i]);
        return;
      }
      for (const ch of list) this.append(ch);
    }
    insertAdjacentElement(pos, el) {
      if (pos === 'afterend' && this.parentElement) {
        this.parentElement.insertBefore(el, this.nextElementSibling);
        return el;
      }
      this.parentElement?.append(el);
      return el;
    }
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    focus() { document.activeElement = this; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    scrollIntoView() {}
    requestSubmit() {
      const ev = new Event('submit', { bubbles: true, cancelable: true });
      this.dispatchEvent(ev);
    }
    click() {
      const ev = new Event('click', { bubbles: true });
      Object.defineProperty(ev, 'target', { value: this });
      let cur = this;
      while (cur) {
        cur.dispatchEvent(ev);
        cur = cur.parentElement;
      }
      document.dispatchEvent(ev);
    }
    getBoundingClientRect() { return { left: 20, top: 40, right: 140, bottom: 80, width: 120, height: 40 }; }
    matches(sel) {
      return sel.split(',').map(s => s.trim()).filter(Boolean).some(s => matchesSelector(this, s));
    }
    querySelectorAll(sel) {
      const selectors = sel.split(',').map(s => s.trim()).filter(Boolean);
      const out = [];
      const visit = node => {
        for (const ch of node.children) {
          if (selectors.some(s => matchesSelector(ch, s))) out.push(ch);
          visit(ch);
        }
      };
      visit(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      const selectors = sel.split(',').map(s => s.trim()).filter(Boolean);
      let cur = this;
      while (cur) {
        if (selectors.some(s => matchesSelector(cur, s))) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
  }

  function matchesSimple(el, part) {
    if (!el || el.nodeType !== 1) return false;
    let rest = part.trim();
    if (!rest) return false;
    let negations = [];
    rest = rest.replace(/:not\(([^)]+)\)/g, (_m, inner) => {
      negations.push(inner.trim());
      return '';
    });
    for (const neg of negations) {
      if (matchesSimple(el, neg)) return false;
    }
    const tagMatch = rest.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) {
      if (el.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) if (el.id !== m[1]) return false;
    rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
    for (const m of rest.matchAll(/\[([^\]^=~|*]+)(\^)?(?:="([^"]*)")?\]/g)) {
      if (m[3] !== undefined) {
        const val = el.getAttribute(m[1]);
        if (m[2] === '^') {
          if (val == null || !val.startsWith(m[3])) return false;
        } else if (val !== m[3]) return false;
      } else if (!el.hasAttribute(m[1])) return false;
    }
    rest = rest.replace(/\[[^\]]+\]/g, '');
    for (const m of rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)) if (!el._classSet.has(m[1])) return false;
    return true;
  }

  function matchesSelector(el, sel) {
    const parts = sel.trim().split(/\s+/);
    if (!matchesSimple(el, parts[parts.length - 1])) return false;
    let cur = el.parentElement;
    for (let i = parts.length - 2; i >= 0; i--) {
      if (parts[i] === '>') {
        i--;
        if (!cur || !matchesSimple(cur, parts[i])) return false;
        cur = cur.parentElement;
        continue;
      }
      if (parts[i] === ':scope') {
        continue;
      }
      while (cur && !matchesSimple(cur, parts[i])) cur = cur.parentElement;
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  }

  function parseAttrs(str, el) {
    const re = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
    let m;
    while ((m = re.exec(str))) el.setAttribute(m[1], m[2] ?? m[3] ?? '');
  }

  function parseChildrenInto(root, html) {
    const stack = [root];
    const tokenRe = /<(\/?)([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(html))) {
      const parent = stack[stack.length - 1];
      if (m[4]) { parent._textContent += m[4]; continue; }
      const closing = m[1] === '/';
      const tag = m[2].toLowerCase();
      const attrStr = m[3] || '';
      const selfClosing = attrStr.endsWith('/') || ['input', 'img', 'br', 'hr', 'meta', 'link'].includes(tag);
      if (closing) {
        for (let i = stack.length - 1; i > 0; i--) {
          if (stack[i].tagName.toLowerCase() === tag) { stack.length = i; break; }
        }
        continue;
      }
      const el = new FakeNode(tag);
      parseAttrs(attrStr.endsWith('/') ? attrStr.slice(0, -1) : attrStr, el);
      parent.append(el);
      if (!selfClosing && !['use', 'path', 'circle', 'rect'].includes(tag)) stack.push(el);
    }
  }

  const document = new EventTarget();
  const documentElement = new FakeNode('html');
  documentElement.lang = lang;
  const head = new FakeNode('head');
  const metaTheme = new FakeNode('meta');
  metaTheme.setAttribute('name', 'theme-color');
  metaTheme.setAttribute('content', '#F2F3F7');
  head.append(metaTheme);
  const body = new FakeNode('body');
  document.documentElement = documentElement;
  document.head = head;
  document.body = body;
  document.hidden = false;
  document.activeElement = null;
  document.createElement = tag => new FakeNode(tag);
  document.getElementById = id => documentElement.querySelector(`#${id}`);
  document.querySelector = s => documentElement.querySelector(s);
  document.querySelectorAll = s => documentElement.querySelectorAll(s);
  documentElement.append(head, body);

  const storageMap = new Map();
  const localStorage = {
    getItem: k => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
    removeItem: k => { storageMap.delete(k); },
    clear: () => { storageMap.clear(); },
  };

  let curWidth = innerWidth;
  let rafSeq = 1;
  const rafQueue = new Map();
  const docListeners = new Map();
  const origAdd = document.addEventListener.bind(document);
  const origRemove = document.removeEventListener.bind(document);
  document.addEventListener = (t, fn, o) => {
    if (!docListeners.has(t)) docListeners.set(t, new Set());
    docListeners.get(t).add(fn);
    origAdd(t, fn, o);
  };
  document.removeEventListener = (t, fn, o) => {
    docListeners.get(t)?.delete(fn);
    origRemove(t, fn, o);
  };

  const matchMedia = q => {
    if (q.includes('max-width:760px')) return { matches: curWidth <= 760, addEventListener() {}, removeEventListener() {} };
    if (q.includes('min-width:1181px')) return { matches: curWidth >= 1181, addEventListener() {}, removeEventListener() {} };
    if (q.includes('max-width:1180px')) return { matches: curWidth <= 1180, addEventListener() {}, removeEventListener() {} };
    if (q.includes('reduced-motion')) return { matches: reducedMotion, addEventListener() {}, removeEventListener() {} };
    if (q.includes('prefers-color-scheme: dark')) return { matches: prefersDark, addEventListener() {}, removeEventListener() {} };
    return { matches: false, addEventListener() {}, removeEventListener() {} };
  };

  const view = {
    innerWidth: curWidth,
    innerHeight,
    __mimiHost: host,
    localStorage,
    sessionStorage: localStorage,
    location: { href: `http://127.0.0.1:18260/${search}`, search },
    matchMedia,
    requestAnimationFrame: fn => { const id = rafSeq++; rafQueue.set(id, fn); return id; },
    cancelAnimationFrame: id => { rafQueue.delete(id); },
    MutationObserver: class { observe() {} disconnect() {} },
    IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    setTimeout,
    clearTimeout,
    addEventListener() {},
    removeEventListener() {},
    open() {},
    performance: { now: () => Date.now() },
  };
  document.defaultView = view;

  const flushRaf = () => {
    const fns = [...rafQueue.values()];
    rafQueue.clear();
    for (const fn of fns) fn(Date.now());
  };

  return {
    document, body, head, documentElement, localStorage, view, FakeNode, flushRaf,
    setWidth(w) { curWidth = w; view.innerWidth = w; globalThis.innerWidth = w; },
  };
}

function setupDesktopShell(env) {
  env.body.innerHTML = `
    <div class="app" id="app">
      <aside class="roster" id="roster">
        <div class="brand"><b>工坊</b><span style="display:flex;gap:2px"><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
        <div class="find" id="find"><input id="find-in"></div>
        <div class="agents" id="list"></div>
        <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button type="button" class="ghost rs-foot-gear" data-act="settings" aria-label="设置与连接"><svg class="ico"><use href="#i-gear"/></svg></button></div>
      </aside>
      <main class="sheet">
        <header class="head"><div class="ident" id="ident"></div><div class="tools"><button id="pbtn" data-act="panel"><svg><use/></svg><span>详情</span></button></div></header>
        <div class="scroll" id="scroll"><div class="thread" id="thread"></div></div>
        <form class="composer" id="composer">
          <div class="attach" id="attach"></div>
          <div id="comp" class="comp"><button class="add" type="button" data-act="mention-menu"></button><textarea id="input"></textarea><div id="wave"></div><button class="send round" type="submit"></button><button class="round stop-gen" type="button" data-act="chat:stop" hidden></button></div>
        </form>
      </main>
      <aside class="today" id="panel"><div id="p-title"></div><button id="sub-back" data-act="sub-back"></button><button id="t-close" data-act="panel-close"></button><div id="p-body"></div></aside>
    </div>
    <div id="menu" class="menu"></div>
    <input id="file-in" type="file"><input id="img-in" type="file">
  `;
}

async function withEnv(opts, fn) {
  const keys = ['window', 'document', 'localStorage', 'sessionStorage', 'location', 'navigator', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia', 'MutationObserver', 'IntersectionObserver', 'ResizeObserver', 'innerWidth', 'innerHeight', 'addEventListener', 'removeEventListener', 'CSS', 'CustomEvent', '__mimiHost', '__mimiNativeDispatch'];
  const saved = new Map(keys.map(k => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const env = createDesktopDomEnv(opts);
  const copiedText = [];
  try {
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard: { writeText: async txt => { copiedText.push(txt); } } },
      configurable: true,
      writable: true,
    });
    Object.assign(globalThis, {
      window: env.view,
      document: env.document,
      localStorage: env.localStorage,
      sessionStorage: env.localStorage,
      location: env.view.location,
      requestAnimationFrame: env.view.requestAnimationFrame,
      cancelAnimationFrame: env.view.cancelAnimationFrame,
      matchMedia: env.view.matchMedia,
      MutationObserver: env.view.MutationObserver,
      IntersectionObserver: env.view.IntersectionObserver,
      ResizeObserver: env.view.ResizeObserver,
      innerWidth: env.view.innerWidth,
      innerHeight: env.view.innerHeight,
      addEventListener: () => {},
      removeEventListener: () => {},
      CSS: { escape: s => s },
      CustomEvent: class extends Event { constructor(n, o = {}) { super(n, o); this.detail = o.detail; } },
      __mimiHost: opts?.host || null,
    });
    setupDesktopShell(env);
    await fn(env, copiedText);
  } finally {
    for (const [k, d] of saved) d ? Object.defineProperty(globalThis, k, d) : delete globalThis[k];
  }
}

function makeCtx({ fixture = false, onOpenServicePicker = null } = {}) {
  const listeners = new Map();
  const routed = [];
  return {
    fixture,
    auth: { authenticated: true, principal: 'u-1', profile: { display_name: 'Run' } },
    ui: {
      toast: () => {},
      openServicePicker: onOpenServicePicker || (() => {}),
    },
    route: async (a, p) => { routed.push({ a, p }); return false; },
    routeSync: () => false,
    dispatch: async () => null,
    emit: (name, detail) => {
      for (const fn of listeners.get(name) || []) fn(detail);
    },
    on: (name, fn) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    routed,
  };
}

test('1. Desktop Sidebar 4-Nav (S03/S07/S10), Zero Feature Loss, Pinned/Recent S08 non-duplication & F09 inline composer tools', async () => {
  await withEnv({ innerWidth: 1440 }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const openedUrls = [];
    env.view.open = url => openedUrls.push(url);

    const ctx = makeCtx({ fixture: false });
    const api = mountPrototype(ctx);
    try {
      api.get('SIDES').push(
        { id: 's1', name: 'Topic One', act: 'Draft ready', t: '09:10', unread: true },
        { id: 's2', name: 'Topic Two', act: 'Reviewed', t: '08:40' },
        { id: 's1', name: 'Topic One Duplicate', act: 'Dup', t: '09:11' },
      );
      await api.action('pin-toggle', { id: 's1' });
      api.call('renderList');

      // Top + 新建对话 and borderless bottom account + gear button (no theme moon, no capsule)
      const newChatBtn = env.document.querySelector('#list [data-desktop-new-chat]');
      assert.ok(newChatBtn, 'Top + 新建对话 button rendered');
      const acctBtn = env.document.querySelector('.roster-foot .mebtn[data-act="settings"]');
      assert.ok(acctBtn, 'Bottom account button preserved');
      assert.ok(env.document.querySelector('.roster-foot .rs-foot-gear[data-act="settings"]'), 'Borderless gear settings button rendered');
      assert.equal(env.document.querySelector('.roster-foot [data-act="theme"]'), null, 'Bottom theme moon button removed');
      assert.equal(env.document.querySelector('.roster-foot .rs-controls-capsule'), null, 'Legacy rs-controls-capsule removed');

      // Exact 4 primary entries in .rs-layer-primary order: 秘秘 / 工坊 / 资料库 / 能力 (without .rs-today-btn sun icon)
      const primaryNavs = [...env.document.querySelectorAll('#list .rs-layer-primary [data-desktop-nav]')];
      assert.deepEqual(
        primaryNavs.map(n => n.dataset.desktopNav),
        ['mimi', 'workshop', 'library', 'capabilities'],
      );
      assert.equal(env.document.querySelector('#list .rs-layer-primary .rs-today-btn'), null, 'Sun icon button removed from Mimi row');
      assert.ok(env.document.querySelector('#list [data-open-capabilities]'), 'Capability Center trigger preserved');
      assert.ok(env.document.querySelector('#list [data-list-key="agents"] [data-act="open-agent-creator"]'), 'Agents section + creator trigger rendered below More');
      assert.ok(env.document.querySelector('#list [data-list-key="agents"] .rs-agent-row .wanzi-avatar'), 'Sidebar agent rows render Wanzi avatars');

      // Routing checks for 秘秘, 工坊, 资料库 (both 工坊 and 秘秘 converge on c0 / unified console)
      const flush = () => new Promise(r => setTimeout(r, 0));
      primaryNavs[1].click(); // 工坊
      await flush();
      assert.equal(api.get('view'), 'c0');
      primaryNavs[2].click(); // 资料库
      await flush();
      assert.equal(api.get('view'), 'a2');
      primaryNavs[0].click(); // 秘秘
      await flush();
      assert.equal(api.get('view'), 'mimi');
      assert.equal(env.document.getElementById('p-title')?.textContent, '任务', 'mimi view renders unified 任务 console instead of brief when !mimiOpen');
      assert.equal(Boolean(env.document.querySelector('#p-body [data-runtime-log-fold]')), true, 'mimi view renders unified workshop runtime log fold when !mimiOpen');

      // More menu (S10) opens popover with all 9 routes
      const moreBtn = env.document.querySelector('#list [data-act="desktop-more"]');
      assert.ok(moreBtn);
      moreBtn.click();
      const menu = env.document.getElementById('menu');
      assert.equal(menu.classList.contains('open'), true);
      for (const sel of [
        '[data-act="nav-today"]',
        '[data-act="desktop-tracking"]',
        '[data-act="view"][data-id="a1"]',
        '[data-act="view"][data-id="org"]',
        '[data-act="memory"]',
        '[data-act="settings"]',
        '[data-act="attachment-link"]',
        '[data-act="open-independent-workshop"]',
      ]) {
        assert.ok(menu.querySelector(sel), `More menu includes ${sel}`);
      }
      assert.equal(menu.querySelector('[data-open-capabilities][data-cap-section="migration"]'), null, 'Capability Center migration shortcut removed per canonical placement');

      // Independent workshop opens ?workspace=workshop window
      menu.querySelector('[data-act="open-independent-workshop"]').click();
      assert.equal(openedUrls.some(u => String(u).includes('workspace=workshop')), true);

      // Strict Pinned vs Recent separation & zero duplicate conversation IDs (S08)
      const pinItems = env.document.querySelectorAll('#list [data-list-key="pinned"] [data-list-key^="pin:"]');
      const recentItems = env.document.querySelectorAll('#list [data-list-key="recent"] [data-list-key^="recent:"]');
      const pinIds = pinItems.map(el => el.dataset.listKey.slice(4));
      const recentIds = recentItems.map(el => el.dataset.listKey.slice(7));
      assert.deepEqual(pinIds, ['s1']);
      assert.equal(new Set(recentIds).size, recentIds.length, 'No duplicate IDs in recent list');
      assert.equal(recentIds.includes('s1'), false, 'Pinned item must not duplicate in recent');
      assert.equal(recentIds.includes('s2'), true, 'Unpinned item stays in recent');
      const s2Btn = env.document.querySelector('#list [data-list-key="recent:s2"] .rs-chat');
      assert.ok(s2Btn.getAttribute('aria-label').includes('Topic Two'));
      assert.ok(s2Btn.getAttribute('aria-label').includes('Reviewed'));
      assert.ok(s2Btn.getAttribute('aria-label').includes('08:40'));
      assert.ok(s2Btn.querySelector('.rs-secondary')?.textContent, 'Secondary info exposed for hover & focus');
      assert.ok(s2Btn.querySelector('.rs-time')?.textContent, 'Time exposed for hover & focus');

      // R2 2-Button Composer (no permanent .comp-tool buttons, no mic; entries moved into + popover)
      const comp = env.document.getElementById('comp');
      assert.ok(comp.querySelector('[data-act="mention-menu"]'), 'Composer includes + add button');
      assert.ok(comp.querySelector('.round.send'), 'Composer includes send button');
      assert.ok(comp.querySelector('.round.stop-gen'), 'Composer includes stop-gen button');
      assert.equal(comp.querySelectorAll('.comp-tool').length, 0, 'Composer must not render permanent .comp-tool buttons');
      assert.equal(comp.querySelector('[data-act="mic"]'), null, 'Composer must not render mic button');

      // Clicking + button opens R2 2-group popover without mic entry
      const addBtn = comp.querySelector('[data-act="mention-menu"]');
      addBtn.click();
      await flush();
      assert.equal(menu.classList.contains('open'), true);
      assert.ok(menu.querySelector('[data-menu-group="content"] [data-act="pick-file"]'));
      assert.ok(menu.querySelector('[data-menu-group="content"] [data-act="pick-img"]'));
      assert.ok(menu.querySelector('[data-menu-group="tools"] [data-open-capabilities]'));
      assert.ok(menu.querySelector('[data-menu-group="tools"] [data-act="desktop-helper-mode"]'));
      assert.equal(menu.querySelector('[data-act="mic"]'), null, '+ popover must not include mic entry');

      // First-release ASR deferral guard
      assert.equal(api.get('FIRST_RELEASE_ASR_DEFERRED'), true);
      const recRes = await api.action('mic', {});
      assert.deepEqual(recRes, { ok: false, status: 'DEFERRED_BY_USER' });
      assert.equal(comp.classList.contains('recording'), false);
    } finally {
      api.dispose();
    }
  });
});

test('2. F10 Minimal Empty Home & B03 Backstage Auto-Visibility (Empty vs Active Tasks + Approval Non-Obscuring)', async () => {
  await withEnv({ innerWidth: 1440 }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: false });
    const api = mountPrototype(ctx);
    try {
      const app = env.document.getElementById('app');
      const thread = env.document.getElementById('thread');

      // F10: empty mimi home has minimal hero, zero dummy cards, no "会话尚未连接", and B03 auto-collapses backstage
      assert.equal(app.dataset.desktopBackstageAutoHidden, 'true');
      assert.equal(app.dataset.desktopEmptyHome, 'true');
      assert.equal(app.classList.contains('no-panel'), true);
      assert.ok(thread.querySelector('.hero[data-desktop-minimal-hero="true"]'));
      assert.equal(thread.innerHTML.includes('会话尚未连接'), false);

      // B03: real active tasks -> right backstage shows automatically
      api.set('TASKS', [{ id: 'T1', name: 'fix/gateway', owner: 'Sol', state: 'RUNNING', attempt: { state: 'RUNNING' }, events: [{ occurred_at: 1732944000 }] }]);
      api.call('renderPanel');
      assert.equal(app.dataset.desktopBackstageAutoHidden, 'false');
      assert.equal(app.classList.contains('no-panel'), false);
      assert.equal(app.classList.contains('calm'), false);

      // User manually collapses backstage on this view -> stays collapsed
      await api.action('panel', {});
      assert.equal(app.classList.contains('no-panel'), true);

      // Returning tasks to empty -> auto-hidden again
      api.set('TASKS', []);
      api.call('renderPanel');
      assert.equal(app.dataset.desktopBackstageAutoHidden, 'true');

      // Non-obscuring guard on narrower desktop (<= 1180px) when inline approval is open
      env.setWidth(960);
      app.classList.add('today-open');
      thread.innerHTML = '<div class="decide"><button class="yes">Approve</button></div>';
      api.call('applyCalm');
      assert.equal(app.classList.contains('today-open'), false, 'Backstage overlay must not obscure open inline approval');
    } finally {
      api.dispose();
    }
  });
});

test('3. F12 Stateful GenUI Expand & Collapse preserves live DOM node, sliders, choices & checkboxes', async () => {
  await withEnv({ innerWidth: 1440 }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: true });
    const api = mountPrototype(ctx);
    try {
      const m = api.call('push', 'mimi', {
        who: 'mimi',
        text: 'Plan ready',
        ui: api.call('guNew', '<Card title="Budget"><Slider name="h" label="Hours" min="1" max="8" step="1" value="2"/><Table cols="A|B"><Tr>1|2</Tr></Table><Checklist name="todo"><Item>Step 1</Item></Checklist></Card>', true),
      });
      const thread = env.document.getElementById('thread');
      const expandBtn = thread.querySelector(`button[data-act="genui-expand"]`);
      assert.ok(expandBtn, 'Complex GenUI card renders expand toggle');

      const liveGuNode = thread.querySelector(`[data-gu="${m.id}"]`);
      const slider = liveGuNode.querySelector('[data-gu-slider]');
      slider.value = '6';
      const sliderInputEv = new Event('input', { bubbles: true });
      Object.defineProperty(sliderInputEv, 'target', { value: slider });
      env.document.dispatchEvent(sliderInputEv);
      const tickBtn = liveGuNode.querySelector('[data-act="gu-tick"]');
      tickBtn.click();
      await new Promise(r => setTimeout(r, 0));
      assert.equal(m.ui.S.__cl.todo[0], true);
      assert.equal(m.ui.S.h, 6);

      // Expand -> moves exact live DOM node into #desktop-genui-modal
      expandBtn.click();
      const modal = env.document.getElementById('desktop-genui-modal');
      assert.ok(modal && modal.open);
      assert.ok(thread.querySelector('[data-genui-placeholder="true"]'));
      assert.equal(modal.querySelector(`[data-gu="${m.id}"]`), liveGuNode, 'Live GenUI DOM node moved without cloning');
      assert.equal(liveGuNode.querySelector('[data-gu-slider]').value, '6');

      // Mutate slider while expanded
      const expandedSlider = liveGuNode.querySelector('[data-gu-slider]');
      expandedSlider.value = '7';
      const expandedInputEv = new Event('input', { bubbles: true });
      Object.defineProperty(expandedInputEv, 'target', { value: expandedSlider });
      env.document.dispatchEvent(expandedInputEv);
      assert.equal(m.ui.S.h, 7);

      // Collapse via button -> returns exact live DOM node and restores focus
      modal.querySelector('[data-act="genui-collapse"]').click();
      assert.equal(modal.open, false);
      assert.equal(thread.querySelector('[data-genui-placeholder="true"]'), null);
      assert.equal(thread.querySelector(`[data-gu="${m.id}"]`), liveGuNode);
      assert.equal(liveGuNode.querySelector('[data-gu-slider]').value, '7');
      assert.equal(env.document.activeElement, expandBtn, 'Focus returns to expand toggle on collapse');
    } finally {
      api.dispose();
    }
  });
});

test('4. B04/B06/B10 Honest missing field —, B05 Floating Task Detail focus return & native bridge, B07 Notifications, B01/B09', async () => {
  // B04/B06/B10: tasks.js honest missing fields '—' & secondary actions
  resetLaneTracking();
  const missingHtml = tasksHTML([
    { id: 't-honest', name: 'Verify receipts', state: 'RUNNING', owner: '', attempt_id: 'a1', attempt: { state: 'RUNNING' }, events: [], attempts: [], links: [] },
  ], { scope: 's1', groupId: 'c0', sessionId: 'sess1', coldLoad: true });
  assert.match(missingHtml, /data-task-owner>—</);
  assert.match(missingHtml, /data-task-time>—</);
  assert.match(missingHtml, /data-act="tdetail"/);
  assert.match(missingHtml, /data-act="task"[^>]*data-v="redo"/);
  assert.match(missingHtml, /data-act="hold"/);
  assert.match(missingHtml, /data-act="wstop"/);

  // B09: beam.js native bridge when nativeDesktopShell is true vs web mode
  resetBeamHistory();
  const beamsPosted = [];
  await withEnv({
    innerWidth: 1440,
    host: {
      nativeDesktopShell: true,
      emitBeam: payload => beamsPosted.push(payload),
    },
  }, async env => {
    const src = env.document.createElement('button');
    const dst = env.document.createElement('div');
    dst.dataset.taskId = 't-beam-1';
    dst.dataset.stageAt = '2';
    dst.dataset.stageKind = 'wait';
    env.body.append(src, dst);

    const ac = new AbortController();
    const svg = beam(src, dst, 0, ac.signal, { event_id: 'ev-beam-1' });
    assert.ok(svg);
    assert.equal(beamsPosted.length, 1);
    assert.equal(beamsPosted[0].op, 'emit_beam');
    assert.equal(beamsPosted[0].task_id, 't-beam-1');
    assert.equal(beamsPosted[0].stage, 2);
    assert.equal(beamsPosted[0].kind, 'wait');
    assert.equal(typeof beamsPosted[0].source_rect.width, 'number');
    assert.equal(typeof beamsPosted[0].target_rect.width, 'number');
    ac.abort();
    assert.equal(getActiveBeamCount(), 0);
    resetBeamHistory();
  });

  // B05 Web Floating Task Detail + Focus Return & B07 Notifications
  const notifs = [];
  await withEnv({
    innerWidth: 1440,
    host: {
      emitBackstageNotification: n => notifs.push(n),
    },
  }, async (env, copiedText) => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: false });
    const api = mountPrototype(ctx);
    try {
      // Transition: running -> done, -> stuck, -> delivered
      api.set('TASKS', [
        { id: 'T-RUN', name: 'Run Build', owner: 'Sol', state: 'RUNNING', attempt_id: 'a1', attempt: { state: 'RUNNING' }, events: [{ occurred_at: 1732944000 }], attempts: [], links: [] },
      ]);
      api.call('renderPanel');
      assert.equal(notifs.length, 0, 'Initial running task does not spam done/stuck notifications');

      api.set('TASKS', [
        {
          id: 'T-RUN', name: 'Run Build', owner: 'Sol', state: 'ACCEPTED', attempt_id: 'a1',
          acceptance: { accepted: true, state: 'ACCEPTED' },
          delivery: { state: 'SUCCEEDED', desired_version: 'v1', observed_version: 'v1', result_refs: ['out.zip'] },
          events: [{ occurred_at: 1732944100 }], attempts: [], links: [],
        },
        {
          id: 'T-BLK', name: 'Auth Check', owner: '', state: 'BLOCKED', attempt_id: 'a2',
          attempt: { state: 'FAILED' }, events: [], attempts: [], links: [],
        },
      ]);
      api.call('renderPanel');
      assert.equal(notifs.some(n => n.task_id === 'T-RUN' && (n.kind === 'done' || n.kind === 'delivered')), true);
      assert.equal(notifs.some(n => n.task_id === 'T-BLK' && n.kind === 'stuck'), true);
      assert.ok(env.document.querySelector('.backstage-float-toast'), 'Web floating notification rendered');
      assert.ok(env.document.querySelector('#p-body [data-backstage-unread]'), 'Persistent unread entry kept in panel');

      // B05 Web modal open, Copy, and Escape restores focus
      const trigger = env.document.querySelector('#p-body .lane[data-task-id="T-RUN"]');
      assert.ok(trigger);
      trigger.focus();
      trigger.click();
      await new Promise(r => setTimeout(r, 0));
      const modal = env.document.getElementById('desktop-task-detail-modal');
      assert.ok(modal && modal.open);
      modal.querySelector('[data-act="task-detail-copy"]').click();
      await new Promise(r => setTimeout(r, 0));
      assert.equal(copiedText.length, 1);
      assert.match(copiedText[0], /Run Build/);

      const escEv = new Event('keydown', { bubbles: true });
      escEv.key = 'Escape';
      env.document.dispatchEvent(escEv);
      assert.equal(modal.open, false);
      assert.equal(env.document.activeElement, trigger, 'Focus returns to originating trigger on Escape');
    } finally {
      api.dispose();
    }
  });

  // B05 Native macOS host openTaskDetail bridge + B01 ?workspace=workshop boot
  const nativeOpened = [];
  await withEnv({
    innerWidth: 1440,
    search: '?workspace=workshop',
    host: {
      nativeDesktopShell: true,
      openTaskDetail: payload => nativeOpened.push(payload),
    },
  }, async env => {
    env.documentElement.dataset.mimiDesktopNative = 'macos';
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: true });
    const api = mountPrototype(ctx);
    try {
      assert.equal(env.documentElement.dataset.mimiWorkspace, 'workshop');
      assert.equal(env.documentElement.dataset.mimiDesktopNative, undefined, 'Independent workshop must not set mimiDesktopNative=macos');
      assert.equal(api.get('view'), 'c0', 'Independent workshop defaults to c0');
      const trigger = env.document.querySelector('#p-body .lane[data-task-id="R6"]');
      assert.ok(trigger);
      trigger.click();
      await new Promise(r => setTimeout(r, 0));
      assert.equal(nativeOpened.length, 1);
      assert.equal(nativeOpened[0].task_id, 'R6');
      assert.equal(env.document.getElementById('desktop-task-detail-modal'), null, 'Web modal does not double-open when native openTaskDetail handles it');
    } finally {
      api.dispose();
    }
  });
});

test('5. MACD09 Continuity across __mimiNativeDispatch (navigate, appearance, backstage, search, service_picker) & debounced syncShellState', async () => {
  const syncedStates = [];
  let pickerOpened = 0;
  await withEnv({
    innerWidth: 1440,
    host: {
      nativeDesktopShell: true,
      syncShellState: state => syncedStates.push(state),
    },
  }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: true, onOpenServicePicker: () => { pickerOpened++; } });
    const api = mountPrototype(ctx);
    try {
      assert.equal(typeof env.view.__mimiNativeDispatch, 'function');

      const input = env.document.getElementById('input');
      const scroller = env.document.getElementById('scroll');
      const thread = env.document.getElementById('thread');

      // Add live GenUI block + active approval in mimi view
      const guMsg = api.call('push', 'mimi', {
        who: 'mimi',
        text: 'Check status',
        ask: { title: 'Confirm send', no: 'Hold', yes: 'Send', doneYes: 'Sent', doneNo: 'Held' },
        ui: api.call('guNew', '<Card title="Settings"><Slider name="s" label="Speed" min="1" max="10" step="1" value="3"/></Card>', true),
      });
      guMsg.ui.S.s = 8;
      api.call('renderThread');
      env.flushRaf();

      // Write draft and set scrollTop in mimi
      input.value = 'Unsent desktop draft';
      scroller.scrollTop = 320;
      const tasksBefore = api.get('TASKS').length;
      assert.ok(tasksBefore > 0);

      // Navigate to workshop -> write different draft -> change appearance -> toggle backstage -> search -> back to mimi
      assert.equal(env.view.__mimiNativeDispatch('navigate', { view: 'workshop' }), true);
      assert.equal(api.get('view'), 'c0');
      assert.equal(input.value, '');
      input.value = 'Workshop draft';
      scroller.scrollTop = 95;

      assert.equal(env.view.__mimiNativeDispatch('set_appearance', {
        themeMode: 'dark',
        colorTheme: 'quiet-violet',
        presentationMode: 'performance',
      }), true);
      assert.equal(env.documentElement.dataset.theme, 'dark');
      assert.equal(env.documentElement.dataset.colorTheme, 'quiet-violet');
      assert.equal(env.documentElement.dataset.presentationMode, 'performance');
      assert.equal(input.value, 'Workshop draft', 'Appearance change must not clear active draft');

      assert.equal(env.view.__mimiNativeDispatch('toggle_backstage', { open: false }), true);
      assert.equal(env.document.getElementById('app').classList.contains('no-panel'), true);
      assert.equal(env.view.__mimiNativeDispatch('toggle_backstage', { open: true }), true);
      assert.equal(env.document.getElementById('app').classList.contains('no-panel'), false);

      assert.equal(env.view.__mimiNativeDispatch('search', { query: '首尔' }), true);
      assert.equal(env.document.getElementById('find').classList.contains('on'), true);
      assert.equal(api.get('q'), '首尔');

      assert.equal(env.view.__mimiNativeDispatch('service_picker'), true);
      assert.equal(pickerOpened, 1);

      // Navigate back to mimi and flush rAF -> scrollTop, draft, GenUI state, active approval, and tasks MUST survive!
      assert.equal(env.view.__mimiNativeDispatch('navigate', { view: 'mimi' }), true);
      env.flushRaf();
      assert.equal(api.get('view'), 'mimi');
      assert.equal(input.value, 'Unsent desktop draft');
      assert.equal(scroller.scrollTop, 320);
      assert.equal(thread.querySelector(`[data-gu="${guMsg.id}"] [data-gu-slider]`).value, '8');
      assert.ok(thread.querySelector('.decide'), 'Active approval survives view & theme switches');
      assert.equal(api.get('TASKS').length, tasksBefore, 'Running tasks survive');

      // Wait for debounced syncShellState
      await new Promise(r => setTimeout(r, 80));
      assert.ok(syncedStates.length >= 1, 'Debounced syncShellState pushed live state');
      const latest = syncedStates[syncedStates.length - 1];
      assert.equal(latest.active_view, 'mimi');
      assert.equal(latest.appearance.color_theme, 'quiet-violet');
      assert.equal(latest.appearance.theme, 'dark');
      assert.ok('mimi' in latest.nav_counts && 'workshop' in latest.nav_counts && 'library' in latest.nav_counts && 'capabilities' in latest.nav_counts);
      assert.ok(Array.isArray(latest.tasks) && latest.tasks.length === tasksBefore);
    } finally {
      api.dispose();
    }
  });
});

test('6. WP-1A Header cleanup, Mobile 390x844 ··· menu, Wanzi sidebar agents, mimi:agent-created, theme safety & showPanelWide()', async () => {
  await withEnv({ innerWidth: 390, innerHeight: 844 }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const { mountCapabilityCenter } = await import('../web/shell/capability-center.js');
    const ctx = makeCtx({ fixture: false });
    const root = env.document.getElementById('app');
    ctx.root = root;
    ctx.http = async () => ({ entries: [] });

    const cap = mountCapabilityCenter(ctx);
    const api = mountPrototype(ctx);
    try {
      // 1. No 服务 / 能力 pills inside .head .tools
      const headTools = env.document.querySelector('.head .tools');
      assert.equal(headTools.querySelector('[data-open-capabilities]'), null, 'No capability pill in .head .tools');
      assert.equal(headTools.querySelector('[data-open-service-picker]'), null, 'No service picker pill in .head .tools');

      // 2. Mobile #pbtn renders #i-dots and opens mobile ··· menu
      const pbtn = env.document.getElementById('pbtn');
      const useEl = pbtn.querySelector('svg use');
      assert.equal(useEl.getAttribute('href'), '#i-dots', 'Mobile #pbtn renders horizontal three-dots icon');
      pbtn.click();
      await new Promise(r => setTimeout(r, 0));
      const menu = env.document.getElementById('menu');
      assert.equal(menu.classList.contains('open'), true, 'Mobile ··· menu opens');
      for (const sel of [
        '[data-open-service-picker]',
        '[data-open-capabilities]',
        '[data-act="mobile-panel"]',
        '[data-act="nav-today"]',
        '[data-act="open-agent-creator"]',
      ]) {
        assert.ok(menu.querySelector(sel), `Mobile ··· menu includes ${sel}`);
      }
      menu.querySelector('[data-act="mobile-panel"]').click();
      await new Promise(r => setTimeout(r, 0));
      assert.equal(root.classList.contains('today-open'), true, 'mobile-panel opens right panel');

      // 3. Theme action without #theme-ico never throws
      await api.action('theme', {});
      assert.equal(env.documentElement.dataset.theme, 'dark');
    } finally {
      api.dispose();
      cap.dispose();
    }
  });

  await withEnv({ innerWidth: 1440, innerHeight: 900 }, async env => {
    const { mountPrototype } = await import('../web/shell/prototype.js');
    const ctx = makeCtx({ fixture: false });
    const api = mountPrototype(ctx);
    try {
      const app = env.document.getElementById('app');
      assert.equal(app.classList.contains('no-panel'), true);
      api.call('showPanelWide');
      assert.equal(app.classList.contains('calm'), false, 'showPanelWide removes .calm');
      assert.equal(app.classList.contains('no-panel'), false, 'showPanelWide removes .no-panel');

      // Custom Wanzi agent creation via localStorage + mimi:agent-created updates sidebar immediately
      env.localStorage.setItem('mimi.custom_agents.v1', JSON.stringify([
        { id: 'custom-tutor', name: '法学助教', model: 'deepseek-r1', act: '整理案例摘要', wanzi: { palette: 'lavender', eyes: 'round' } },
      ]));
      ctx.emit('mimi:agent-created', { id: 'custom-tutor' });
      const customRow = env.document.querySelector('#list [data-list-key="agents"] .rs-agent-row[data-id="custom-tutor"]');
      assert.ok(customRow, 'Custom agent rendered in sidebar agent list');
      assert.ok(customRow.querySelector('.wanzi-avatar[data-wanzi-palette="lavender"]'), 'Custom agent renders Wanzi avatar');
      assert.equal(customRow.querySelector('.rs-agent-name')?.textContent, '法学助教');

      // Clicking custom agent selects it in header
      customRow.click();
      await new Promise(r => setTimeout(r, 0));
      assert.equal(api.get('view'), 'custom-tutor');
      assert.ok(env.document.getElementById('ident').textContent.includes('法学助教'));

      // groups/feature.js hides .ro ("暂无群聊或侧聊") when agents/workers are rendered in #list
      const { default: groupsFeature } = await import('../web/features/groups/feature.js');
      const groupsCtx = {
        ...ctx,
        ui: { ...ctx.ui, refresh() {} },
        root: env.document.getElementById('app'),
        slots: { list: env.document.getElementById('list') },
        prototype: api,
        http: async path => {
          if (path === '/api/features/org_formal/registry') return { contract_version: 'seats.v1', seats: [] };
          if (path === '/api/features/groups/items') return { items: [] };
          return {};
        },
      };
      const stopGroups = await groupsFeature.mount(groupsCtx);
      try {
        const roNodes = [...env.document.querySelectorAll('#roster > .ro')];
        assert.ok(roNodes.length > 0);
        assert.equal(roNodes.every(n => n.hidden === true), true, 'Dead 暂无群聊或侧聊 footer stays hidden when agents render');
      } finally {
        stopGroups();
      }
    } finally {
      api.dispose();
    }
  });
});
