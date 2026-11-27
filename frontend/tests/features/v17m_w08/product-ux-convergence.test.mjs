import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { mountOverview, shellText, isMigrationHintDismissed } from '../../../web/shell/overview.js';
import { mountCapabilityCenter } from '../../../web/shell/capability-center.js';
import { mountPrototype } from '../../../web/shell/prototype.js';
import { mountPluginManagementView } from '../../../web/features/plugins/index.js';
import { createStatefulPluginBackend } from '../v17p_w09/harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../../../..');
const FRONTEND_DIR = path.join(REPO_ROOT, 'frontend');
const REBUILD_CSS_PATH = path.join(FRONTEND_DIR, 'web/styles/mimi-rebuild.css');
const MIGRATION_CSS_PATH = path.join(FRONTEND_DIR, 'web/features/personal_migration/migration.css');
const ICONS_MANIFEST_PATH = path.join(FRONTEND_DIR, 'web/assets/icons/manifest.json');
const MIMI_ASSETS_DIR = path.join(FRONTEND_DIR, 'web/assets/mimi');

const flush = async (ticks = 8) => {
  for (let i = 0; i < ticks; i += 1) {
    await new Promise(resolve => setImmediate(resolve));
  }
};

const waitFor = async (predicate, timeoutMs = 1000) => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  return Boolean(predicate());
};

// Lightweight interactive DOM harness supporting querySelector/All, closest, innerHTML parsing,
// dialog open/close, focus tracking, scrollTop, localStorage/sessionStorage, and event dispatch
// identically across Bun and Node's native test runner.
function createInteractiveDom({ lang = 'zh-CN', theme = 'light', viewportWidth = 1280 } = {}) {
  const storageMap = new Map();
  const sessionStorageMap = new Map();
  const makeStorage = map => ({
    getItem: k => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(String(k), String(v)); },
    removeItem: k => { map.delete(String(k)); },
    clear: () => map.clear(),
  });
  const localStorage = makeStorage(storageMap);
  const sessionStorage = makeStorage(sessionStorageMap);

  const toCamel = attr => attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  const toKebab = key => `data-${key.replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`;

  const decodeEntities = s => String(s)
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');

  class FakeEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
      this.bubbles = init.bubbles !== false;
      this.cancelable = init.cancelable !== false;
      this.defaultPrevented = false;
      this.key = init.key || '';
      this.target = null;
      this.currentTarget = null;
      this._stopped = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this._stopped = true; }
    composedPath() {
      const pathNodes = [];
      let cur = this.target;
      while (cur) {
        pathNodes.push(cur);
        cur = cur.parentNode;
      }
      pathNodes.push(doc);
      return pathNodes;
    }
  }

  class FakeElement {
    constructor(tag, ownerDoc) {
      this.nodeType = 1;
      this.tagName = String(tag).toUpperCase();
      this.ownerDocument = ownerDoc;
      this.parentNode = null;
      this.children = [];
      this.childNodes = this.children;
      this._attrs = new Map();
      this._listeners = new Map();
      this._text = '';
      this._innerHTML = '';
      this.style = { setProperty() {}, removeProperty() {} };
      this.hidden = false;
      this.disabled = false;
      this.checked = false;
      this.open = false;
      this.inert = false;
      this.value = '';
      this.tabIndex = 0;
      this.scrollTop = 0;
      this.scrollHeight = 40;
      this.clientHeight = 600;
      this.clientWidth = viewportWidth;
      this.offsetWidth = 120;
      this.offsetHeight = 36;
      this.onclick = null;
      this.dataset = new Proxy({}, {
        get: (_, prop) => this._attrs.get(toKebab(String(prop))),
        set: (_, prop, val) => {
          this._attrs.set(toKebab(String(prop)), String(val));
          return true;
        },
        deleteProperty: (_, prop) => {
          this._attrs.delete(toKebab(String(prop)));
          return true;
        },
        has: (_, prop) => this._attrs.has(toKebab(String(prop))),
        ownKeys: () => [...this._attrs.keys()].filter(k => k.startsWith('data-')).map(toCamel),
        getOwnPropertyDescriptor: (_, prop) => {
          const k = toKebab(String(prop));
          if (!this._attrs.has(k)) return undefined;
          return { enumerable: true, configurable: true, value: this._attrs.get(k) };
        },
      });
      this.classList = {
        add: (...cls) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          cls.forEach(c => set.add(c));
          this.className = [...set].join(' ');
        },
        remove: (...cls) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          cls.forEach(c => set.delete(c));
          this.className = [...set].join(' ');
        },
        contains: c => this.className.split(/\s+/).filter(Boolean).includes(c),
        toggle: (c, force) => {
          const has = this.className.split(/\s+/).filter(Boolean).includes(c);
          const next = force === undefined ? !has : Boolean(force);
          if (next) this.classList.add(c);
          else this.classList.remove(c);
          return next;
        },
      };
    }

    get parentElement() { return this.parentNode; }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this._attrs.set('id', String(v)); }
    get className() { return this._attrs.get('class') || ''; }
    set className(v) { this._attrs.set('class', String(v)); }
    get type() { return this._attrs.get('type') || ''; }
    set type(v) { this._attrs.set('type', String(v)); }
    get title() { return this._attrs.get('title') || ''; }
    set title(v) { this._attrs.set('title', String(v)); }
    get placeholder() { return this._attrs.get('placeholder') || ''; }
    set placeholder(v) { this._attrs.set('placeholder', String(v)); }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === doc.body || cur === doc.head || cur === doc.documentElement) return true;
        cur = cur.parentNode;
      }
      return false;
    }

    setAttribute(k, v) {
      const key = String(k);
      const val = String(v);
      this._attrs.set(key, val);
      if (key === 'hidden') this.hidden = true;
      if (key === 'disabled') this.disabled = true;
      if (key === 'checked') this.checked = true;
      if (key === 'open') this.open = true;
      if (key === 'value') this.value = val;
      if (key === 'tabindex') this.tabIndex = Number(val);
    }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    hasAttribute(k) {
      if (k === 'hidden') return this.hidden || this._attrs.has('hidden');
      if (k === 'disabled') return this.disabled || this._attrs.has('disabled');
      if (k === 'open') return this.open || this._attrs.has('open');
      return this._attrs.has(k);
    }
    removeAttribute(k) {
      this._attrs.delete(k);
      if (k === 'hidden') this.hidden = false;
      if (k === 'disabled') this.disabled = false;
      if (k === 'open') this.open = false;
    }

    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map(c => c.textContent).join('');
    }
    set textContent(v) {
      this.children = [];
      this.childNodes = this.children;
      this._text = String(v ?? '');
      this._innerHTML = this._text;
    }

    get innerHTML() {
      if (this.children.length === 0) return this._innerHTML || this._text;
      return this._innerHTML || this.children.map(c => c.outerHTML).join('');
    }
    set innerHTML(html) {
      this._innerHTML = String(html ?? '');
      this._text = '';
      this.children = [];
      this.childNodes = this.children;
      parseHtmlInto(this._innerHTML, this, this.ownerDocument);
    }

    get outerHTML() {
      const tag = this.tagName.toLowerCase();
      const attrs = [...this._attrs.entries()].map(([k, v]) => ` ${k}="${v}"`).join('');
      return `<${tag}${attrs}>${this.innerHTML}</${tag}>`;
    }

    append(...nodes) {
      for (const node of nodes) {
        if (node == null) continue;
        if (typeof node === 'string') {
          this._text += node;
          continue;
        }
        if (node.parentNode) node.remove();
        node.parentNode = this;
        this.children.push(node);
      }
      this._innerHTML = '';
    }
    appendChild(node) { this.append(node); return node; }
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i -= 1) {
        const node = nodes[i];
        if (!node || typeof node === 'string') continue;
        if (node.parentNode) node.remove();
        node.parentNode = this;
        this.children.unshift(node);
      }
      this._innerHTML = '';
    }
    insertBefore(node, ref) {
      if (node.parentNode) node.remove();
      node.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      this._innerHTML = '';
      return node;
    }
    insertAdjacentElement(position, el) {
      if (position === 'afterend' && this.parentNode) {
        const idx = this.parentNode.children.indexOf(this);
        if (el.parentNode) el.remove();
        el.parentNode = this.parentNode;
        this.parentNode.children.splice(idx + 1, 0, el);
        this.parentNode._innerHTML = '';
        return el;
      }
      this.append(el);
      return el;
    }
    insertAdjacentHTML(position, html) {
      const tmp = new FakeElement('div', this.ownerDocument);
      tmp.innerHTML = html;
      const kids = [...tmp.children];
      if (position === 'afterbegin') this.prepend(...kids);
      else this.append(...kids);
    }
    replaceWith(el) {
      if (!this.parentNode) return;
      const parent = this.parentNode;
      const idx = parent.children.indexOf(this);
      if (el.parentNode) el.remove();
      el.parentNode = parent;
      parent.children.splice(idx, 1, el);
      this.parentNode = null;
      parent._innerHTML = '';
    }
    replaceChildren(...nodes) {
      for (const c of this.children) c.parentNode = null;
      this.children = [];
      this.childNodes = this.children;
      this._text = '';
      this.append(...nodes);
    }
    remove() {
      if (!this.parentNode) return;
      const idx = this.parentNode.children.indexOf(this);
      if (idx >= 0) this.parentNode.children.splice(idx, 1);
      this.parentNode._innerHTML = '';
      this.parentNode = null;
    }
    contains(other) {
      if (!other) return false;
      if (other === this) return true;
      return this.children.some(c => c.contains(other));
    }
    focus() { doc.activeElement = this; }
    showModal() {
      if (this.open) throw new Error('InvalidStateError: dialog already open');
      this.open = true;
      this._attrs.set('open', '');
    }
    close() {
      this.open = false;
      this._attrs.delete('open');
    }
    getBoundingClientRect() {
      return { left: 10, top: 10, right: 130, bottom: 46, width: 120, height: 36 };
    }
    requestSubmit() {
      this.dispatchEvent(new FakeEvent('submit', { bubbles: true, cancelable: true }));
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) { this._listeners.get(type)?.delete(fn); }
    dispatchEvent(event) {
      if (!event.target) event.target = this;
      let cur = this;
      while (cur) {
        event.currentTarget = cur;
        if (event.type === 'click' && typeof cur.onclick === 'function' && cur === this) {
          cur.onclick(event);
        }
        for (const fn of [...(cur._listeners.get(event.type) || [])]) {
          fn(event);
        }
        if (event._stopped || !event.bubbles) break;
        cur = cur.parentNode;
      }
      if (!event._stopped && event.bubbles) {
        doc.dispatchEvent(event);
      }
      return !event.defaultPrevented;
    }
    click() {
      if (this.disabled) return;
      if (this.tagName === 'INPUT' && this.type === 'checkbox') {
        this.checked = !this.checked;
        this.dispatchEvent(new FakeEvent('change', { bubbles: true }));
      }
      this.dispatchEvent(new FakeEvent('click', { bubbles: true }));
    }
    matches(selector) {
      return selector.split(',').some(part => matchComplexSelector(this, part.trim()));
    }
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (cur.matches(selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    querySelectorAll(selector) {
      const out = [];
      const walk = node => {
        for (const child of node.children) {
          if (child.matches(selector)) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }
  }

  function matchSimpleSelector(el, simple) {
    if (!simple || simple === '*') return true;
    if (simple === ':focus') return el === doc.activeElement;
    if (simple.startsWith(':scope')) return true;
    let rest = simple;
    const tagMatch = rest.match(/^[a-zA-Z][a-zA-Z0-9-]*/);
    if (tagMatch) {
      if (el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    while (rest.length > 0) {
      if (rest.startsWith('#')) {
        const m = rest.match(/^#([a-zA-Z0-9_-]+)/);
        if (!m || el.id !== m[1]) return false;
        rest = rest.slice(m[0].length);
      } else if (rest.startsWith('.')) {
        const m = rest.match(/^\.([a-zA-Z0-9_-]+)/);
        if (!m || !el.classList.contains(m[1])) return false;
        rest = rest.slice(m[0].length);
      } else if (rest.startsWith('[')) {
        const close = rest.indexOf(']');
        if (close < 0) return false;
        const inner = rest.slice(1, close);
        const eq = inner.indexOf('=');
        if (eq < 0) {
          if (!el.hasAttribute(inner.trim())) return false;
        } else {
          const attrName = inner.slice(0, eq).trim();
          const expected = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
          if (el.getAttribute(attrName) !== expected) return false;
        }
        rest = rest.slice(close + 1);
      } else if (rest.startsWith(':not(')) {
        const close = rest.indexOf(')');
        if (close < 0) return false;
        const inner = rest.slice(5, close);
        if (matchSimpleSelector(el, inner)) return false;
        rest = rest.slice(close + 1);
      } else if (rest.startsWith(':last-child')) {
        const siblings = el.parentNode?.children || [];
        if (siblings[siblings.length - 1] !== el) return false;
        rest = rest.slice(':last-child'.length);
      } else {
        return false;
      }
    }
    return true;
  }

  function matchComplexSelector(el, selector) {
    const cleaned = selector.replace(/^:scope\s*>\s*/, '').replace(/\s*>\s*/g, ' > ');
    const tokens = cleaned.split(/\s+/).filter(Boolean);
    if (!tokens.length) return false;
    let idx = tokens.length - 1;
    if (!matchSimpleSelector(el, tokens[idx])) return false;
    idx -= 1;
    let cur = el.parentNode;
    while (idx >= 0) {
      if (tokens[idx] === '>') {
        idx -= 1;
        if (!cur || !matchSimpleSelector(cur, tokens[idx])) return false;
        cur = cur.parentNode;
        idx -= 1;
      } else {
        while (cur && !matchSimpleSelector(cur, tokens[idx])) cur = cur.parentNode;
        if (!cur) return false;
        cur = cur.parentNode;
        idx -= 1;
      }
    }
    return true;
  }

  const VOID_TAGS = new Set(['img', 'input', 'br', 'hr', 'meta', 'link', 'use', 'circle', 'path', 'ellipse', 'rect', 'stop', 'image']);
  function parseHtmlInto(html, parent, ownerDoc) {
    const stack = [parent];
    const tokenRe = /<(\/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*?)(\/?)>|([^<]+)/g;
    let match;
    while ((match = tokenRe.exec(html)) !== null) {
      const top = stack[stack.length - 1];
      if (match[5] !== undefined) {
        const text = decodeEntities(match[5]);
        if (text) top._text += text;
        continue;
      }
      const isClose = match[1] === '/';
      const tag = match[2].toLowerCase();
      const rawAttrs = match[3] || '';
      const selfClose = match[4] === '/' || VOID_TAGS.has(tag);
      if (isClose) {
        for (let i = stack.length - 1; i > 0; i -= 1) {
          if (stack[i].tagName.toLowerCase() === tag) {
            stack.length = i;
            break;
          }
        }
        continue;
      }
      const el = new FakeElement(tag, ownerDoc);
      const attrRe = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
      let am;
      while ((am = attrRe.exec(rawAttrs)) !== null) {
        const name = am[1];
        const val = am[2] ?? am[3] ?? am[4] ?? '';
        el.setAttribute(name, decodeEntities(val));
      }
      el.parentNode = top;
      top.children.push(el);
      if (!selfClose) stack.push(el);
    }
  }

  const docListeners = new Map();
  const winListeners = new Map();
  const docEl = {
    lang,
    dataset: { theme },
    getAttribute(k) {
      if (k === 'data-theme') return this.dataset.theme || '';
      if (k === 'lang') return this.lang;
      return null;
    },
    setAttribute(k, v) {
      if (k === 'data-theme') this.dataset.theme = String(v);
      if (k === 'lang') this.lang = String(v);
    },
  };

  const view = {
    innerWidth: viewportWidth,
    localStorage,
    sessionStorage,
    matchMedia: query => {
      const maxM = String(query).match(/max-width:\s*(\d+)px/);
      const minM = String(query).match(/min-width:\s*(\d+)px/);
      const reduced = /prefers-reduced-motion:\s*reduce/.test(String(query));
      if (reduced) return { matches: false, addEventListener() {}, removeEventListener() {} };
      if (maxM) return { matches: viewportWidth <= Number(maxM[1]), addEventListener() {}, removeEventListener() {} };
      if (minM) return { matches: viewportWidth >= Number(minM[1]), addEventListener() {}, removeEventListener() {} };
      return { matches: false, addEventListener() {}, removeEventListener() {} };
    },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { winListeners.get(type)?.delete(fn); },
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    ResizeObserver: class { observe() {} disconnect() {} },
    MutationObserver: class { observe() {} disconnect() {} },
    IntersectionObserver: class { observe() {} disconnect() {} },
    getComputedStyle: () => ({ animationPlayState: 'running' }),
  };

  const doc = {
    documentElement: docEl,
    defaultView: view,
    activeElement: null,
    hidden: false,
    head: null,
    body: null,
    createElement: tag => new FakeElement(tag, doc),
    getElementById: id => doc.body.querySelector(`#${id}`) || doc.head.querySelector(`#${id}`),
    querySelector: sel => doc.body.querySelector(sel) || doc.head.querySelector(sel),
    querySelectorAll: sel => [...doc.head.querySelectorAll(sel), ...doc.body.querySelectorAll(sel)],
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { docListeners.get(type)?.delete(fn); },
    dispatchEvent(event) {
      for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
      return !event.defaultPrevented;
    },
  };
  doc.head = new FakeElement('head', doc);
  doc.body = new FakeElement('body', doc);

  // Build authentic shell DOM skeleton matching frontend/index.html
  doc.body.innerHTML = `<div class="app" id="app">
    <aside class="roster" id="roster">
      <div class="brand"><b>工坊</b><span><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
      <label class="find" id="find"><span class="sr">搜索</span><input id="find-in"></label>
      <div class="agents" id="list"></div>
      <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button class="iconbtn" data-act="theme"><svg class="ico"><use id="theme-ico" href="#i-moon"></use></svg></button></div>
    </aside>
    <main class="sheet">
      <div class="head">
        <button class="ghost show-roster" data-act="roster-toggle"></button>
        <button class="ghost solo l" data-act="drawer"></button>
        <button class="ghost solo r" data-act="panel"></button>
        <div class="ident" id="ident"></div>
        <div class="tools"><button class="ghost pbtn" id="pbtn" data-act="panel" aria-pressed="false"><span>详情</span></button></div>
      </div>
      <div class="scroll" id="scroll"><div class="thread" id="thread"></div></div>
      <form class="composer" id="composer">
        <div class="attach" id="attach"></div>
        <div class="comp" id="comp">
          <button class="ghost add" type="button" data-act="mention-menu"></button>
          <textarea id="input" rows="1"></textarea>
          <div class="rec"><div class="wave" id="wave"></div><span id="rec-time">0:00</span></div>
          <button class="round send" type="submit"></button>
          <button class="round stop-gen" type="button" data-act="chat:stop" hidden></button>
          <button class="round recb" type="button" data-act="stop-rec"></button>
        </div>
        <input type="file" id="file-in" hidden><input type="file" id="img-in" hidden>
      </form>
    </main>
    <aside class="today" id="panel">
      <div class="today-in">
        <div class="t-head"><button class="ghost back" data-act="panel-close"></button><button class="ghost" data-act="sub-back" id="sub-back" hidden></button><b id="p-title">运行</b><button class="ghost" data-act="panel-close" id="t-close"></button></div>
        <div class="t-body" id="p-body"></div>
      </div>
    </aside>
    <div class="scrim" id="scrim" data-act="scrim"></div>
  </div>
  <div class="menu" id="menu" role="menu"></div>`;

  const root = doc.getElementById('app');

  return { doc, view, root, localStorage, sessionStorage, FakeEvent };
}

function withGlobals(dom, fn) {
  const keys = [
    'document', 'window', 'localStorage', 'sessionStorage', 'matchMedia',
    'addEventListener', 'removeEventListener', 'requestAnimationFrame',
    'cancelAnimationFrame', 'ResizeObserver', 'MutationObserver',
    'IntersectionObserver', 'Event', 'CustomEvent', 'innerWidth', 'getComputedStyle',
  ];
  const saved = new Map();
  for (const k of keys) {
    saved.set(k, Object.getOwnPropertyDescriptor(globalThis, k));
  }
  globalThis.document = dom.doc;
  globalThis.window = dom.view;
  globalThis.localStorage = dom.localStorage;
  globalThis.sessionStorage = dom.sessionStorage;
  globalThis.matchMedia = dom.view.matchMedia;
  globalThis.addEventListener = dom.view.addEventListener;
  globalThis.removeEventListener = dom.view.removeEventListener;
  globalThis.requestAnimationFrame = dom.view.requestAnimationFrame;
  globalThis.cancelAnimationFrame = dom.view.cancelAnimationFrame;
  globalThis.ResizeObserver = dom.view.ResizeObserver;
  globalThis.MutationObserver = dom.view.MutationObserver;
  globalThis.IntersectionObserver = dom.view.IntersectionObserver;
  globalThis.Event = dom.FakeEvent;
  globalThis.CustomEvent = dom.FakeEvent;
  globalThis.innerWidth = dom.view.innerWidth;
  globalThis.getComputedStyle = dom.view.getComputedStyle;

  const restore = () => {
    for (const [k, desc] of saved.entries()) {
      if (desc) Object.defineProperty(globalThis, k, desc);
      else delete globalThis[k];
    }
  };

  try {
    const out = fn();
    if (out && typeof out.then === 'function') {
      return out.finally(restore);
    }
    restore();
    return out;
  } catch (err) {
    restore();
    throw err;
  }
}

function createBus() {
  const map = new Map();
  return {
    on(name, fn) {
      if (!map.has(name)) map.set(name, new Set());
      map.get(name).add(fn);
      return () => map.get(name)?.delete(fn);
    },
    emit(name, payload) {
      for (const fn of [...(map.get(name) || [])]) fn(payload);
    },
  };
}

test('W08 Capability Center embeds W02 personal migration leaf with zero eager startup HTTP calls and seamless return to active chat', async () => {
  const dom = createInteractiveDom({ lang: 'zh-CN', theme: 'light', viewportWidth: 1280 });
  const originalFetch = globalThis.fetch;
  let fetchCount = 0;
  globalThis.fetch = async () => {
    fetchCount += 1;
    throw new Error('Unexpected eager fetch');
  };

  try {
    await withGlobals(dom, async () => {
      const bus = createBus();
      const httpCalls = [];
      const emitted = [];
      const toasts = [];
      const ctx = {
        root: dom.root,
        auth: { authenticated: true, principal: 'owner', profile: 'default', allowed_sessions: ['sess-1'] },
        ui: { toast(msg) { toasts.push(msg); } },
        on: bus.on,
        emit(name, payload) {
          emitted.push({ name, payload });
          bus.emit(name, payload);
        },
        http: async path => {
          httpCalls.push(path);
          return { entries: [] };
        },
      };

      const center = mountCapabilityCenter(ctx);
      try {
        // 1. Zero eager startup network calls on shell boot
        assert.equal(httpCalls.length, 0, 'mountCapabilityCenter must make 0 HTTP calls on boot');
        assert.equal(fetchCount, 0, 'mountCapabilityCenter must make 0 global fetch calls on boot');
        assert.equal(dom.doc.body.querySelectorAll('dialog').length, 1, 'Only one #mimi-capability-center dialog exists');

        // Put an active draft & scroll position in the main chat workspace before opening migration
        const input = dom.doc.getElementById('input');
        const scroller = dom.doc.getElementById('scroll');
        input.value = '继续写我的方法论大纲';
        scroller.scrollTop = 275;
        input.focus();

        // 2. Open directly to Migration section -> embeds W02 mountPersonalMigrationView with ZERO eager HTTP calls!
        center.open({ section: 'migration' });
        await waitFor(() => center.snapshot().migrationMounted);

        assert.equal(httpCalls.length, 0, 'Opening migration tab makes 0 eager HTTP calls before user clicks Scan');
        assert.equal(fetchCount, 0);
        assert.equal(dom.doc.body.querySelectorAll('dialog').length, 1, 'W02 migration leaf creates zero standalone dialogs');

        const dialog = dom.doc.getElementById('mimi-capability-center');
        assert.equal(dialog.open, true);
        assert.equal(dom.root.inert, true);
        assert.equal(center.snapshot().section, 'migration');
        assert.equal(center.snapshot().migrationMounted, true);

        const migRoot = dialog.querySelector('[data-personal-migration]');
        assert.ok(migRoot, 'W02 Personal Migration leaf mounted inside #mimi-capability-center');
        assert.ok(dom.doc.head.querySelector('link[data-pmig-stylesheet]'), 'Migration stylesheet lazily attached on demand');

        // 3. After migration applies, calm return-to-task banner appears and returns focus seamlessly to active chat
        ctx.emit('migration:applied', {
          migration_id: 'mig-001',
          created_plugin_ids: ['mcp.github'],
          reauth_groups: [],
        });

        const returnBanner = dialog.querySelector('[data-cap-return-banner]');
        assert.ok(returnBanner, 'Return-to-task banner rendered after migration apply');
        const returnBtn = returnBanner.querySelector('[data-cap-return-task]');
        assert.ok(returnBtn);
        returnBtn.click();

        assert.equal(dialog.open, false, 'Dialog closed on Return to active chat');
        assert.equal(dom.root.inert, false, 'Workspace inert released');
        assert.equal(dom.doc.activeElement, input, 'Focus seamlessly returned to chat composer input');
        assert.equal(input.value, '继续写我的方法论大纲', 'Active chat draft preserved verbatim');
        assert.equal(scroller.scrollTop, 275, 'Active chat scroll position preserved verbatim');
        assert.ok(emitted.some(e => e.name === 'capability:returned-to-task'));

        // 4. Re-opening default capabilities section mounts plugins leaf (without duplicate connector grid)
        center.open('cn');
        await waitFor(() => Boolean(dialog.querySelector('[data-cap-plugins-host] [data-plugin-mgmt]')));
        assert.equal(center.snapshot().section, 'capabilities');
        assert.ok(httpCalls.some(p => p.startsWith('/api/features/capabilities/catalog')));
        const pluginHost = dialog.querySelector('[data-cap-plugins-host]');
        assert.ok(pluginHost.querySelector('[data-plugin-mgmt]'), 'Plugins management leaf mounted inside Capability Center');
        assert.equal(pluginHost.querySelector('[data-plugin-connectors-section]'), null, 'Embedded plugins view avoids duplicating Capability Center connector cards');

        // Auth resolution also surfaces return-to-task banner cleanly
        ctx.emit('capability:auth-resolved', { provider_id: 'wecom', state: 'AUTHORIZED', official_mcp_verified: true });
        assert.ok(dialog.querySelector('[data-cap-return-banner]'));
        center.returnToTask();
        assert.equal(dialog.open, false);
        assert.equal(input.value, '继续写我的方法论大纲');
      } finally {
        center.dispose();
      }
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('W08 Unobtrusive Onboarding: overview optional migration entry opens Capability Center migration without blocking chat or forcing upfront pickers', async () => {
  const dom = createInteractiveDom({ lang: 'zh-CN', theme: 'light', viewportWidth: 1280 });
  await withGlobals(dom, async () => {
    const bus = createBus();
    const httpCalls = [];
    const ctx = {
      root: dom.root,
      auth: { authenticated: true, principal: 'owner', profile: 'default' },
      ui: { toast() {} },
      on: bus.on,
      emit: bus.emit,
      http: async p => { httpCalls.push(p); return { entries: [] }; },
    };

    // Returning user with dismissed overview lands straight in chat with zero blockers
    dom.localStorage.setItem('mimi.overview.dismissed', '1');
    const overview = mountOverview(dom.root);
    const center = mountCapabilityCenter(ctx);
    try {
      const ovDialog = dom.doc.getElementById('mimi-overview');
      assert.equal(ovDialog.open, false, 'Dismissed overview never blocks chat');
      assert.equal(dom.root.inert, false, 'Workspace immediately interactive for chatting');
      assert.equal(httpCalls.length, 0, 'Zero eager HTTP calls from overview + capability center');
      assert.ok(shellText('migrate').includes('导入'));

      // User opens overview voluntarily and clicks optional "Import existing AI setup"
      dom.doc.getElementById('overview-entry').click();
      assert.equal(ovDialog.open, true);
      const migBtn = ovDialog.querySelector('#overview-migrate');
      assert.ok(migBtn, 'Optional migration CTA rendered in overview');

      migBtn.click();
      await waitFor(() => center.snapshot().migrationMounted);

      assert.equal(ovDialog.open, false, 'Overview closes when entering migration');
      assert.equal(dom.doc.getElementById('mimi-capability-center').open, true, 'Capability Center opens directly');
      assert.equal(center.snapshot().section, 'migration', 'Capability Center opens directly on Migration tab');
      assert.equal(httpCalls.length, 0, 'Opening migration via overview still triggers 0 eager HTTP calls');
    } finally {
      center.dispose();
      overview.dispose();
    }
  });
});

test('W08 Helper Mode Control (normal | brainstorm | study) preserves active session, draft, scrollTop, live thread DOM, and wires chat:set-mode + keyboard navigation', async () => {
  const dom = createInteractiveDom({ lang: 'zh-CN', theme: 'dark', viewportWidth: 1280 });
  await withGlobals(dom, async () => {
    const bus = createBus();
    const dispatches = [];
    const emitted = [];
    const ctx = {
      root: dom.root,
      fixture: false,
      auth: { authenticated: true, principal: 'owner', profile: 'default' },
      genuiFlags: { incremental_rendering: true, motion: true },
      ui: { toast() {} },
      on: bus.on,
      emit(name, payload) {
        emitted.push({ name, payload });
        bus.emit(name, payload);
      },
      async dispatch(action, payload) {
        dispatches.push({ action, payload });
        if (action === 'chat:set-mode') {
          bus.emit('chat:mode-changed', { session_id: payload.session_id || 'sess-active-1', mode: payload.mode });
          return { session_id: payload.session_id || 'sess-active-1', mode: payload.mode };
        }
        return null;
      },
      async route() { return false; },
      routeSync() { return false; },
    };

    const proto = mountPrototype(ctx);
    try {
      // Sidebar optional dismissible migration entry exists and can be dismissed cleanly
      const onboardHint = dom.doc.querySelector('[data-onboarding-migration]');
      assert.ok(onboardHint, 'Lightweight optional migration entry shown in sidebar');
      assert.equal(isMigrationHintDismissed(), false);
      onboardHint.querySelector('[data-dismiss-migration-hint]').click();
      assert.equal(isMigrationHintDismissed(), true);
      assert.equal(dom.doc.querySelector('[data-onboarding-migration]'), null);

      // Verify helper mode bar mounted inside #composer with accessible radiogroup semantics
      const bar = dom.doc.querySelector('[data-helper-mode-bar]');
      assert.ok(bar, 'Helper mode bar mounted in composer');
      assert.equal(bar.getAttribute('role'), 'radiogroup');
      assert.equal(bar.dataset.helperMode, 'normal');

      const normalBtn = bar.querySelector('[data-helper-mode="normal"]');
      const brainstormBtn = bar.querySelector('[data-helper-mode="brainstorm"]');
      const studyBtn = bar.querySelector('[data-helper-mode="study"]');
      assert.equal(normalBtn.getAttribute('aria-checked'), 'true');
      assert.equal(normalBtn.tabIndex, 0);
      assert.equal(brainstormBtn.getAttribute('aria-checked'), 'false');
      assert.equal(brainstormBtn.tabIndex, -1);
      assert.equal(studyBtn.getAttribute('aria-checked'), 'false');

      // Bind an active session, populate draft, scroll position, and live streaming DOM node
      bus.emit('chat:session', { view: 'mimi', session_id: 'sess-active-1' });
      const input = dom.doc.getElementById('input');
      const scroller = dom.doc.getElementById('scroll');
      const thread = dom.doc.getElementById('thread');
      input.value = '正在写一半的草稿：比较三个研究方案';
      scroller.scrollTop = 342;
      const liveBubble = dom.doc.createElement('div');
      liveBubble.id = 'live-stream-bubble';
      liveBubble.textContent = 'Streaming partial reply...';
      thread.append(liveBubble);

      // Toggle to brainstorm via click
      brainstormBtn.click();
      await flush(2);

      assert.equal(proto.get('helperMode'), 'brainstorm');
      assert.equal(brainstormBtn.getAttribute('aria-checked'), 'true');
      assert.equal(brainstormBtn.tabIndex, 0);
      assert.equal(normalBtn.getAttribute('aria-checked'), 'false');
      assert.equal(dom.doc.body.querySelectorAll('dialog').length, 0, 'Toggling mode spawns zero dialogs/windows');
      assert.equal(proto.get('view'), 'mimi', 'Active view/session untouched');
      assert.equal(input.value, '正在写一半的草稿：比较三个研究方案', 'Active draft preserved verbatim');
      assert.equal(scroller.scrollTop, 342, 'Scroll position preserved verbatim');
      assert.equal(thread.querySelector('#live-stream-bubble'), liveBubble, 'Live thread DOM node preserved without re-render');
      assert.ok(
        dispatches.some(d => d.action === 'chat:set-mode' && d.payload.mode === 'brainstorm' && d.payload.session_id === 'sess-active-1'),
        'Dispatched canonical W05 chat:set-mode action',
      );

      // Toggle to study via keyboard ArrowRight (roving tabindex + focus transfer)
      brainstormBtn.dispatchEvent(new dom.FakeEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      await flush(2);

      assert.equal(proto.get('helperMode'), 'study');
      assert.equal(studyBtn.getAttribute('aria-checked'), 'true');
      assert.equal(dom.doc.activeElement, studyBtn, 'Keyboard navigation moves focus to Study radio button');
      assert.equal(input.value, '正在写一半的草稿：比较三个研究方案');
      assert.equal(scroller.scrollTop, 342);
      assert.equal(thread.querySelector('#live-stream-bubble'), liveBubble);

      // Switch to a second session and back -> per-session mode restores without losing draft/scroll
      bus.emit('chat:session', { view: 'mimi', session_id: 'sess-other-2' });
      assert.equal(proto.get('helperMode'), 'normal', 'New session defaults to normal mode');
      bus.emit('chat:session', { view: 'mimi', session_id: 'sess-active-1' });
      assert.equal(proto.get('helperMode'), 'study', 'Returning to session restores its saved mode');

      // Language switch updates labels in place without resetting draft or scroll
      dom.doc.documentElement.lang = 'en';
      dom.doc.dispatchEvent(new dom.FakeEvent('mimi:language'));
      assert.equal(normalBtn.textContent, 'Normal');
      assert.equal(brainstormBtn.textContent, 'Brainstorm');
      assert.equal(studyBtn.textContent, 'Study');
      assert.equal(input.value, '正在写一半的草稿：比较三个研究方案');
      assert.equal(scroller.scrollTop, 342);
    } finally {
      proto.dispose();
    }
  });
});

test('W08 Calm Task-First UX: verbose runtime logs folded by default while required user approvals remain prominent', async () => {
  const dom = createInteractiveDom({ lang: 'zh-CN', theme: 'light', viewportWidth: 1280 });
  await withGlobals(dom, async () => {
    const bus = createBus();
    const ctx = {
      root: dom.root,
      fixture: true,
      auth: { authenticated: true, principal: 'owner', profile: 'default' },
      genuiFlags: {},
      ui: { toast() {} },
      on: bus.on,
      emit: bus.emit,
      async route() { return false; },
      routeSync() { return false; },
    };

    const proto = mountPrototype(ctx);
    try {
      // Navigate to conductor view (`c0`) -> runtime logs folded in <details data-runtime-log-fold>, tasks visible
      proto.call('go', 'c0');
      const panelBody = dom.doc.getElementById('p-body');
      const logFold = panelBody.querySelector('details[data-runtime-log-fold]');
      assert.ok(logFold, 'Conductor runtime logs wrapped in calm disclosure fold');
      assert.equal(logFold.open, false, 'Runtime logs are folded closed by default');
      assert.ok(panelBody.querySelector('[data-act="tdetail"]'), 'Active & stuck task actions remain visible outside fold');

      // Navigate to worker panel -> approval flags (`督工的疑点`) stay unfolded and immediately actionable
      proto.set('panelSub', 'workers');
      proto.call('renderPanel');
      const flagApproveBtn = panelBody.querySelector('[data-act="flag"][data-v="redo"]');
      assert.ok(flagApproveBtn, 'Required user decision/approval actions stay prominently unfolded');

      // Navigate to individual bot (`w1`) -> run history & activity log folded by default
      proto.call('go', 'w1');
      const botFolds = panelBody.querySelectorAll('details[data-runtime-log-fold]');
      assert.ok(botFolds.length >= 1, 'Bot run history & activity logs folded by default');
      for (const fold of botFolds) {
        assert.equal(fold.open, false, 'Every runtime log fold starts collapsed');
      }
    } finally {
      proto.dispose();
    }
  });
});

test('W08 Plugins leaf emits capability:tool-ready on grant/enable/probe for seamless return-to-task handoff', async () => {
  const dom = createInteractiveDom({ lang: 'en', theme: 'dark', viewportWidth: 390 });
  const backend = createStatefulPluginBackend();
  const events = [];
  const slot = dom.doc.createElement('div');
  dom.doc.body.append(slot);

  const ctx = {
    root: dom.root,
    http: backend.http,
    on: () => () => {},
    emit(name, payload) { events.push({ name, payload }); },
    ui: { toast() {} },
  };

  const view = mountPluginManagementView(ctx, slot, { embedded: true, preset: 'cn' });
  await flush();
  try {
    assert.equal(slot.querySelector('[data-plugin-connectors-section]'), null, 'Embedded mode omits duplicate connectors section by default');
    await view.discover();
    await view.planOperation({ operation: 'install', pluginId: 'dsh.community-sample' });
    await view.applyCurrentPlan({ install_approved: true, build_script_approved: true, grant_approved: false });
    await view.grantPlugin('dsh.community-sample', { scopes: ['tool.invoke', 'ui.render'] });
    assert.ok(events.some(e => e.name === 'capability:tool-ready' && e.payload.action === 'grant'));

    await view.enablePlugin('dsh.community-sample');
    assert.ok(events.some(e => e.name === 'capability:tool-ready' && e.payload.action === 'enable'));

    await view.probePlugin('dsh.community-sample');
    assert.ok(events.some(e => e.name === 'capability:tool-ready' && e.payload.action === 'probe' && e.payload.ready === true));
  } finally {
    view.dispose();
  }
});

test('W08 Visual & Responsive Contract: 1280px desktop + 390px narrow mobile zero-overflow, OLED #000000 dark & light themes, zero purple baseline, reduced-motion, mascot & icon manifest intact', () => {
  const css = fs.readFileSync(REBUILD_CSS_PATH, 'utf8');
  const migCss = fs.readFileSync(MIGRATION_CSS_PATH, 'utf8');

  // 1. OLED #000000 Dark theme + Light theme preserved, NEVER a purple theme baseline
  assert.match(css, /:root\s*\{[\s\S]*?--page:\s*#F2F3F7/);
  assert.match(css, /:root\[data-theme="dark"\]\s*\{[\s\S]*?--page:\s*#000000/);
  assert.match(css, /:root\[data-theme="dark"\]\s+body\s*\{[\s\S]*?background:\s*#000000/);
  assert.equal(css.includes('--cuhk-purple'), false, 'mimi-rebuild.css must NEVER apply a purple theme baseline');
  assert.equal(/#6A1B9A|#B388FF/i.test(css), false, 'mimi-rebuild.css must not hardcode purple theme colors');

  // 2. Desktop (1280px via min-width: 1181px) & Narrow Mobile (390px via max-width: 760px / 640px / 420px) zero-overflow rules
  assert.match(css, /@media\s*\(min-width:\s*1181px\)/);
  assert.match(css, /@media\s*\(max-width:\s*760px\)/);
  assert.match(css, /@media\s*\(max-width:\s*640px\)/);
  assert.match(css, /@media\s*\(max-width:\s*420px\)/);
  assert.match(css, /overflow-x:\s*hidden/);
  assert.match(css, /\.helper-mode-bar\s*\{[\s\S]*?max-width:\s*760px[\s\S]*?min-width:\s*0/);
  assert.match(css, /\.pmig-root,[\s\S]*?max-width:\s*100%[\s\S]*?min-width:\s*0/);
  assert.match(migCss, /@media\s*\(max-width:\s*480px\)/);

  // 3. Keyboard focus navigation (:focus-visible) & prefers-reduced-motion coverage
  assert.match(css, /\.helper-mode-btn:focus-visible/);
  assert.match(css, /\.cap-section-tab:focus-visible/);
  assert.match(css, /\.overview-migrate:focus-visible/);
  assert.match(css, /\.calm-fold\s*>\s*summary:focus-visible/);
  assert.match(
    css,
    /@media\s*\(prefers-reduced-motion:\s*reduce\)[\s\S]*?\.helper-mode-btn[\s\S]*?\.cap-section-tab[\s\S]*?animation:\s*none;\s*transition:\s*none;/,
  );

  // 4. Existing Mimi mascot assets & icon manifest preserved intact
  for (const mascotFile of ['body.png', 'default.png', 'search.png', 'lit.png', 'workshop.png', 'finance.png', 'fix.png']) {
    assert.ok(fs.existsSync(path.join(MIMI_ASSETS_DIR, mascotFile)), `Missing Mimi mascot asset: ${mascotFile}`);
  }
  const manifest = JSON.parse(fs.readFileSync(ICONS_MANIFEST_PATH, 'utf8'));
  assert.ok(Object.keys(manifest.brand || {}).length >= 10, 'Brand icon manifest preserved');
  assert.ok(Object.keys(manifest.system || {}).length >= 8, 'System icon manifest preserved');

  // 5. Browser module hygiene: zero node:* imports in any modified browser JS file
  for (const rel of [
    'web/shell/overview.js',
    'web/shell/prototype.js',
    'web/shell/capability-center.js',
    'web/features/plugins/feature.js',
  ]) {
    const src = fs.readFileSync(path.join(FRONTEND_DIR, rel), 'utf8');
    assert.equal(/\bfrom\s+['"]node:/.test(src), false, `Forbidden node:* import in ${rel}`);
  }
});
