import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  sanitizeSvgMarkup,
  validateMcpIconEntry,
  validateCachedFavicon,
} from '../web/shared/icons/sanitize.js';
import {
  resolveIcon,
  renderIconHTML,
  getIconResolutionStats,
  resetIconResolutionStats,
  BRAND_REGISTRY,
} from '../web/shared/icons/resolve.js';
import { guHTML } from '../web/shared/genui/renderer.js';
import {
  mountOpeningSplash,
  MimiMotion,
} from '../web/shared/motion/opening-splash.js';
import {
  laneOf,
  laneKeyOf,
  resetLaneTracking,
  tasksHTML,
} from '../web/shared/workshop/tasks.js';
import { beam, resetBeamHistory } from '../web/shared/workshop/beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');

function readRepo(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
}

function createFakeDomEnvironment() {
  const attrsToClassSet = (el, val) => {
    el._classSet = new Set(String(val || '').split(/\s+/).filter(Boolean));
  };

  class FakeClassList {
    constructor(el) { this.el = el; }
    add(...cls) { cls.forEach((c) => c && this.el._classSet.add(c)); }
    remove(...cls) { cls.forEach((c) => this.el._classSet.delete(c)); }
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
        removeProperty: (k) => this.style._props.delete(k),
      };
      this.dataset = new Proxy({}, {
        get: (_t, prop) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
          return this._attrs.get(k);
        },
        set: (_t, prop, val) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
          this._attrs.set(k, String(val));
          return true;
        },
        deleteProperty: (_t, prop) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
          this._attrs.delete(k);
          return true;
        },
      });
      this._innerHTML = '';
      this.textContent = '';
      this.value = '';
      this.hidden = false;
      this.open = false;
      this.scrollTop = 0;
      this.scrollHeight = 100;
      this.clientHeight = 100;
      this.clientWidth = 360;
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return [...this._classSet].join(' '); }
    set className(v) {
      attrsToClassSet(this, v);
      this._attrs.set('class', this.className);
    }
    get firstElementChild() { return this.children[0] || null; }
    get nextElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
    }
    get attributes() {
      return [...this._attrs.entries()].map(([name, value]) => ({ name, value }));
    }
    getAttributeNames() { return [...this._attrs.keys()]; }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') attrsToClassSet(this, v);
      if (k === 'open') this.open = true;
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      if (k === 'open') this.open = false;
      this._attrs.delete(k);
    }
    append(...nodes) {
      for (const n of nodes) {
        if (typeof n === 'string') continue;
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    appendChild(n) { this.append(n); return n; }
    prepend(n) {
      n.parentElement = this;
      n.parentNode = this;
      this.children.unshift(n);
    }
    insertBefore(node, ref) {
      if (node.parentElement) node.remove();
      node.parentElement = this;
      node.parentNode = this;
      if (!ref) {
        this.children.push(node);
        return node;
      }
      const idx = this.children.indexOf(ref);
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      return node;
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
      c._innerHTML = this._innerHTML;
      c.textContent = this.textContent;
      c.open = this.open;
      if (deep) {
        for (const ch of this.children) c.append(ch.cloneNode(true));
      }
      return c;
    }
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this.children.length = 0;
      parseChildrenInto(this, this._innerHTML);
    }
    get innerHTML() { return this._innerHTML; }
    insertAdjacentHTML(_pos, html) {
      const tmp = new FakeNode('div');
      tmp.innerHTML = html;
      for (const ch of [...tmp.children]) this.append(ch);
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
    click() {
      const ev = new Event('click', { bubbles: true });
      Object.defineProperty(ev, 'target', { value: this });
      this.dispatchEvent(ev);
      document.dispatchEvent(ev);
    }
    getBoundingClientRect() { return { left: 0, top: 0, right: 100, bottom: 32, width: 100, height: 32 }; }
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
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      const selectors = sel.split(',').map((s) => s.trim()).filter(Boolean);
      let cur = this;
      while (cur) {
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
    const idMatches = [...rest.matchAll(/#([a-zA-Z0-9_-]+)/g)];
    for (const m of idMatches) if (el.id !== m[1]) return false;
    rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
    const attrMatches = [...rest.matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)];
    for (const m of attrMatches) {
      if (m[2] !== undefined) {
        if (el.getAttribute(m[1]) !== m[2]) return false;
      } else if (!el.hasAttribute(m[1])) return false;
    }
    rest = rest.replace(/\[[^\]]+\]/g, '');
    const clsMatches = [...rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)];
    for (const m of clsMatches) if (!el._classSet.has(m[1])) return false;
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
        parent.textContent += m[4];
        continue;
      }
      const closing = m[1] === '/';
      const tag = m[2].toLowerCase();
      const attrStr = m[3] || '';
      const selfClosing = attrStr.endsWith('/') || ['input', 'img', 'br', 'hr', 'meta', 'link'].includes(tag);
      if (closing) {
        for (let i = stack.length - 1; i > 0; i--) {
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
      if (!selfClosing && !['svg', 'use', 'path', 'circle', 'rect'].includes(tag)) {
        // Keep full child tree for containers and interactive elements
        stack.push(el);
      } else if (!selfClosing && tag === 'svg') {
        stack.push(el);
      }
    }
  }

  const document = new EventTarget();
  const documentElement = new FakeNode('html');
  documentElement.lang = 'zh-CN';
  const head = new FakeNode('head');
  const body = new FakeNode('body');
  document.documentElement = documentElement;
  document.head = head;
  document.body = body;
  document.hidden = false;
  document.activeElement = null;
  document.createElement = (tag) => new FakeNode(tag);
  document.getElementById = (id) => documentElement.querySelector(`#${id}`);
  document.querySelector = (s) => documentElement.querySelector(s);
  document.querySelectorAll = (s) => documentElement.querySelectorAll(s);
  documentElement.append(head, body);

  const storageMap = new Map();
  const localStorage = {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
    removeItem: (k) => { storageMap.delete(k); },
    clear: () => { storageMap.clear(); },
  };
  document.defaultView = {
    localStorage,
    sessionStorage: localStorage,
    matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    MutationObserver: class { observe() {} disconnect() {} },
    IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    setTimeout,
    clearTimeout,
  };

  return { document, body, head, documentElement, localStorage, FakeNode };
}

test('1. Dango removal (DESIGN_REFERENCE §4): zero mascot faces/assets while keeping Mimi emblem, Persona & youSvg', () => {
  const protoSrc = readRepo('frontend/web/shell/prototype.js');
  const overviewSrc = readRepo('frontend/web/shell/overview.js');
  const mascotSrc = readRepo('frontend/web/shell/mascot-motion.js');
  const rebuildCss = readRepo('frontend/web/styles/mimi-rebuild.css');

  for (const [label, src] of [
    ['prototype.js', protoSrc],
    ['overview.js', overviewSrc],
    ['mascot-motion.js', mascotSrc],
  ]) {
    assert.equal(src.includes('/web/assets/mimi/'), false, `${label} must not reference /web/assets/mimi/ images`);
    assert.equal(src.includes('丸子面板'), false, `${label} must not render '丸子面板' copy`);
    assert.equal(src.includes('MIMI_FACE'), false, `${label} must remove dango facial SVG`);
    assert.equal(src.includes('mimi-blush'), false, `${label} must remove dango blush gradient`);
  }
  assert.equal(mascotSrc.includes('--lx'), false, 'mascot-motion.js must remove pointer eye tracking');
  assert.equal(mascotSrc.includes('.m-hop'), false, 'mascot-motion.js must remove jump loops');
  assert.equal(rebuildCss.includes('--cuhk-purple'), false, 'mimi-rebuild.css must not use purple override tokens');
  assert.ok(protoSrc.includes('youSvg('), 'user silhouette avatar youSvg preserved');
});

test('2. Apple 26/27 Optics + Dark OLED Tokens + Platform-Split Layout (OPTICS.md, APPEARANCE.md, LAYOUT.md)', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');

  // Protected baseline canvas tokens
  assert.match(css, /:root\s*\{[^}]*--page:\s*#F2F3F7;/);
  assert.match(css, /:root\[data-theme="dark"\]\s*\{[^}]*--page:\s*#000000;/);

  // M1/M2 Matte tokens + Dark OLED tokens + independent --lane-wait amber
  assert.ok(css.includes('rgba(252, 253, 254, 0.94)') && css.includes('#F0F3F5'), 'Light #FCFDFE M1 & #F0F3F5 M2 surfaces');
  assert.ok(css.includes('rgba(13, 16, 22, 0.96)') && css.includes('#171A21') && css.includes('#22272F'), 'Dark OLED #0D1016 / #171A21 / #22272F');
  assert.ok(css.includes('--lane-wait: #D97706;') && css.includes('--lane-wait: #F59E0B;'), 'Independent amber --lane-wait tokens');

  // M2 content layer must have ZERO backdrop-filter blur on bubbles and content cards
  for (const selector of ['.bub', '.mine', '.approval-card', '.gu-card', '.act-card', '.browser-handoff-card']) {
    const escSel = selector.replace('.', '\\.');
    const match = css.match(new RegExp(`(?:^|\\n)${escSel}(?:,[\\s\\S]*?)?\\s*\\{([^}]+)\\}`));
    assert.ok(match, `Rule for ${selector} exists`);
    assert.equal(/backdrop-filter\s*:/i.test(match[1]), false, `M2 content selector ${selector} must not use backdrop-filter`);
  }

  // Platform-split proportions (~16% / 64% / 20% wide desktop, 36px floating sheet, centered thread, compact composer)
  assert.match(css, /@media\s*\(min-width:\s*1024px\)\s*and\s*\(pointer:\s*fine\)/);
  assert.ok(css.includes('clamp(204px, 16vw, 240px)') && css.includes('clamp(268px, 20vw, 316px)'));
  assert.ok(css.includes('border-radius: 36px;') && css.includes('max-width: min(62%, 580px);'));

  // Tablet / Duo fold-hinge safety + inactive window + increase contrast + reduce transparency
  assert.ok(css.includes('--fold-reserved-left: env(fold-left, 0px);'));
  assert.ok(css.includes(':root[data-window-active="false"]'));
  assert.ok(css.includes(':root[data-reduce-transparency="true"]'));
  assert.ok(css.includes('@media (prefers-contrast: more)') && css.includes(':root[data-increase-contrast="true"]'));
});

test('3. 4-Layer Sidebar Hierarchy & Keyed Incremental renderList (NAVIGATION.md UFG-15-18)', async () => {
  const { mountPrototype } = await import('../web/shell/prototype.js');
  const keys = ['window', 'document', 'localStorage', 'sessionStorage', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia', 'MutationObserver', 'IntersectionObserver', 'ResizeObserver', 'innerWidth', 'innerHeight', 'addEventListener', 'removeEventListener', 'CSS'];
  const saved = new Map(keys.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));

  const env = createFakeDomEnvironment();
  const setupShell = () => {
    env.body.innerHTML = `
      <div class="app" id="app">
        <aside class="roster" id="roster">
          <div class="brand"><b>工坊</b><span style="display:flex;gap:2px"><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
          <div class="find" id="find"><input id="find-in"></div>
          <div class="agents" id="list"></div>
          <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button type="button" class="ghost rs-foot-gear" data-act="settings"><svg class="ico"><use href="#i-gear"/></svg></button></div>
        </aside>
        <main class="sheet"><header class="head"><div class="ident" id="ident"></div><div class="tools"><button id="pbtn"><svg><use/></svg></button></div></header><div class="scroll" id="scroll"><div class="thread" id="thread"></div></div><form class="composer" id="composer"><div id="comp" class="comp"><button class="add" type="button"></button><textarea id="input"></textarea><div id="wave"></div><button class="send round" type="submit"></button></div></form></main>
        <aside class="today" id="panel"><div id="p-title"></div><button id="sub-back"></button><div id="p-body"></div></aside>
      </div>
      <div id="menu" class="menu"></div>
      <input id="file-in" type="file"><input id="img-in" type="file">
    `;
  };

  const events = new Map();
  const winStub = {
    innerWidth: 1280,
    innerHeight: 800,
    localStorage: env.localStorage,
    sessionStorage: env.localStorage,
    addEventListener: (t, fn) => { events.set(t, fn); },
    removeEventListener: () => {},
  };

  try {
    Object.assign(globalThis, {
      window: winStub,
      document: env.document,
      localStorage: env.localStorage,
      sessionStorage: env.localStorage,
      requestAnimationFrame: () => 1,
      cancelAnimationFrame: () => {},
      matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
      MutationObserver: class { observe() {} disconnect() {} },
      IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
      ResizeObserver: class { observe() {} disconnect() {} },
      innerWidth: 1280,
      innerHeight: 800,
      addEventListener: () => {},
      removeEventListener: () => {},
      CSS: { escape: (s) => s },
    });

    setupShell();
    const ctx = {
      fixture: false,
      auth: { principal: 'user-1', profile: 'default' },
      ui: { toast: () => {} },
      route: async () => false,
      routeSync: () => false,
      emit: () => {},
      on: () => () => {},
    };
    const api = mountPrototype(ctx);
    api.get('SIDES').push(
      { id: 's1', name: 'Topic 1', act: 'ok', t: '9:00', unread: true },
      { id: 's2', name: 'Topic 2', act: 'ok', t: '9:05' },
      { id: 's3', name: 'Topic 3', act: 'ok', t: '9:10' },
    );
    api.call('renderList');

    // Layer check: Primary, Agents (Wanzi), Recent (no Pinned yet), and Borderless Footer
    const listEl = env.document.getElementById('list');
    assert.ok(listEl.querySelector('[data-list-key="primary"]'), 'Layer 1 Primary rendered');
    assert.equal(listEl.querySelector('.rs-today-btn'), null, 'Sidebar sun icon removed from Mimi row');
    assert.ok(listEl.querySelector('[data-list-key="agents"] .rs-agent-row .wanzi-avatar'), 'Agents layer renders Wanzi rows');
    assert.equal(listEl.querySelector('[data-list-key="pinned"]'), null, 'Layer 2 Pinned omitted when empty');
    assert.ok(listEl.querySelector('[data-list-key="recent"]'), 'Layer 3 Recent rendered');
    assert.equal(env.document.querySelector('.roster-foot .rs-controls-capsule'), null, 'Legacy rs-controls-capsule removed');
    assert.ok(env.document.querySelector('.roster-foot .mebtn[data-act="settings"]'), 'Borderless account trigger preserved');
    assert.ok(env.document.querySelector('.roster-foot .rs-foot-gear[data-act="settings"]'), 'Borderless gear settings button preserved');

    // Keep reference to an unpinned recent node and scrollTop to prove keyed incremental patching
    listEl.scrollTop = 42;
    const primaryNodeBefore = listEl.querySelector('[data-list-key="primary"]');
    const recentRowS2Before = listEl.querySelector('[data-list-key="recent:s2"]');
    assert.ok(recentRowS2Before);

    // Pin 's1' -> moves into Pinned and is deduplicated out of Recent
    await api.action('pin-toggle', { id: 's1' });
    assert.equal(listEl.scrollTop, 42, 'scrollTop preserved across keyed incremental renderList');
    assert.equal(listEl.querySelector('[data-list-key="primary"]'), primaryNodeBefore, 'Primary node reused in-place');
    assert.equal(listEl.querySelector('[data-list-key="recent:s2"]'), recentRowS2Before, 'Unchanged recent node reused in-place');
    assert.ok(listEl.querySelector('[data-list-key="pinned"] [data-list-key="pin:s1"]'), 's1 moved to Pinned');
    assert.equal(listEl.querySelector('[data-list-key="recent"] [data-list-key="recent:s1"]'), null, 's1 deduplicated from Recent');

    // Pin 's3' -> 's3' becomes first pinned; move 's3' down -> 's1' becomes first
    await api.action('pin-toggle', { id: 's3' });
    await api.action('pin-down', { id: 's3' });
    const pinnedOrder = [...listEl.querySelectorAll('.rs-pin-list > [data-list-key]')].map((el) => el.dataset.listKey);
    assert.deepEqual(pinnedOrder, ['pin:s1', 'pin:s3']);

    // Brand unified as "秘秘" (zh default) / "Mimi" (en) with click-to-scroll-top interaction (brand-top)
    const brandBtn = env.document.querySelector('.brand .me-brand');
    assert.ok(brandBtn, 'Brand button rendered');
    assert.equal(brandBtn.querySelector('b')?.textContent?.trim(), '秘秘', 'Sidebar top-left unified as localized brand 秘秘');
    assert.equal(brandBtn.querySelector('.mimi-emblem'), null, 'Top-left brand omits miniature duplicate emblem');
    assert.equal(brandBtn.dataset.act, 'brand-top', 'Brand click triggers brand-top scroll-to-top');
    const scrollEl = env.document.getElementById('scroll');
    scrollEl.scrollTop = 420;
    listEl.scrollTop = 180;
    await api.action('brand-top', {});
    assert.equal(scrollEl.scrollTop, 0, 'brand-top scrolls #scroll cleanly to top');
    assert.equal(listEl.scrollTop, 0, 'brand-top scrolls #list cleanly to top');

    // Check exported dango returns neutral geometric emblem without dango face
    const emblemSvg = api.call('dango', 'idle', 48, 44);
    assert.ok(emblemSvg.includes('mimi-emblem') && !emblemSvg.includes('m-hop') && !emblemSvg.includes('data-mood'));

    // Flush scheduled microtask before unmount, then verify persistence across fresh mount
    await Promise.resolve();
    api.dispose();
    setupShell();
    const api2 = mountPrototype(ctx);
    api2.get('SIDES').push(
      { id: 's1', name: 'Topic 1', act: 'ok', t: '9:00', unread: true },
      { id: 's2', name: 'Topic 2', act: 'ok', t: '9:05' },
      { id: 's3', name: 'Topic 3', act: 'ok', t: '9:10' },
    );
    api2.call('renderList');
    const listEl2 = env.document.getElementById('list');
    const persistedOrder = [...listEl2.querySelectorAll('.rs-pin-list > [data-list-key]')].map((el) => el.dataset.listKey);
    assert.deepEqual(persistedOrder, ['pin:s1', 'pin:s3'], 'Pinned order persists per profile');
    await Promise.resolve();
    api2.dispose();
  } finally {
    for (const [k, d] of saved) d ? Object.defineProperty(globalThis, k, d) : delete globalThis[k];
  }
});

test('4. Original 6-Stage Thin-Line Dispatch Animations & Honest Receipt Semantics (UI_FIDELITY.md, MOTION_REFERENCE.md)', () => {
  const lanesCss = readRepo('frontend/web/shared/workshop/lanes.css');
  for (const token of ['1.5px', '20px', 'lborn .5s', 'ldraw .45s', 'lgrow .6s', 'lpop .55s', 'lflow 1.7s', 'lpulse 1.8s', 'beam .9s', 'var(--lane-wait', '.nd.ok.accepted', '.lane .nd.ok{']) {
    assert.ok(lanesCss.includes(token), `lanes.css preserves ${token}`);
  }

  resetLaneTracking();
  const baseCtx = { scope: 's-1', groupId: 'g-1', sessionId: 'sess-1' };
  const mkTask = (overrides = {}) => ({
    id: overrides.id || 't1',
    name: overrides.name || 'Task',
    state: overrides.state || 'NATIVE_OPEN',
    owner: overrides.owner || 'Sol',
    attempt_id: overrides.attempt_id || 'a1',
    attempt: overrides.attempt || { state: 'RUNNING' },
    events: overrides.events || [{ event_type: 'task.created', occurred_at: Date.now() }],
    attempts: overrides.attempts || [],
    links: overrides.links || [],
    stop_requested: overrides.stop_requested || false,
    ...overrides,
  });

  // Cold-load hydration never replays birth animations
  const coldHtml = tasksHTML([mkTask({ id: 't1', attempt_id: 'a1' })], { ...baseCtx, coldLoad: true });
  assert.equal(coldHtml.includes('data-born="1"'), false, 'coldLoad suppresses lborn');

  // NATIVE_SATISFIED stays at node 2 (waiting amber, NEVER green delivered)
  const satisfied = laneOf(mkTask({
    id: 't-sat',
    state: 'NATIVE_SATISFIED',
  }));
  assert.equal(satisfied.at, 2);
  assert.equal(satisfied.kind, 'wait');

  // ACCEPTED stays at node 4 (accepted green) and NEVER fakes node 5 delivered without verifiedDelivery
  const accTask = mkTask({ id: 't-acc', state: 'ACCEPTED' });
  const accepted = laneOf(accTask, { acceptance: { state: 'ACCEPTED' } });
  assert.equal(accepted.at, 4);
  assert.equal(accepted.kind, 'done');

  // Real NativeDelivery receipt unlocks node 5 delivered
  const delivered = laneOf(mkTask({ id: 't-del', state: 'ACCEPTED' }), {
    acceptance: { accepted: true, state: 'ACCEPTED' },
    delivery: { state: 'SUCCEEDED', desired_version: 'v1', observed_version: 'v1', result_refs: ['out-1'] },
  });
  assert.equal(delivered.at, 5);
  assert.equal(delivered.kind, 'done');

  // Composite key isolates same task_id under different attempt_id / session_id
  assert.notEqual(
    laneKeyOf({ id: 't1', attempt_id: 'a1' }, baseCtx),
    laneKeyOf({ id: 't1', attempt_id: 'a2' }, baseCtx),
  );

  // Stable ordering: tasksHTML renders in exact input trunk order without status-driven row jumps
  const html = tasksHTML([
    mkTask({ id: 't-done', state: 'ACCEPTED', owner: 'Sol', name: 'done task' }),
    mkTask({ id: 't-bad', state: 'BLOCKED', owner: 'Vera', name: 'bad task' }),
    mkTask({ id: 't-run', state: 'NATIVE_OPEN', attempt: { state: 'RUNNING' }, owner: 'Luna', name: 'run task' }),
    mkTask({ id: 't-wait', state: 'NATIVE_SATISFIED', owner: 'Milo', name: 'wait task' }),
  ], {
    ...baseCtx,
    acceptanceByTask: { 't-done': { accepted: true, state: 'ACCEPTED' } },
    deliveryByTask: { 't-done': { state: 'SUCCEEDED', desired_version: 'v1', observed_version: 'v1', result_refs: ['out-1'] } },
  });
  const idxs = ['data-task-id="t-done"', 'data-task-id="t-bad"', 'data-task-id="t-run"', 'data-task-id="t-wait"'].map((k) => html.indexOf(k));
  assert.ok(idxs.every((x) => x > 0) && idxs[0] < idxs[1] && idxs[1] < idxs[2] && idxs[2] < idxs[3], 'Stable trunk order preserved without jumps');

  // Beam deduplication preserves clean single flight per dedupeKey
  resetBeamHistory();
  const envBeam = createFakeDomEnvironment();
  const srcBtn = new envBeam.FakeNode('button');
  srcBtn.getBoundingClientRect = () => ({ left: 10, right: 30, top: 20, bottom: 40, width: 20, height: 20 });
  srcBtn.isConnected = true;
  const host = new envBeam.FakeNode('div');
  host.getBoundingClientRect = () => ({ left: 100, right: 140, top: 200, bottom: 220, width: 40, height: 20 });
  host.isConnected = true;
  envBeam.body.append(srcBtn, host);
  const ac = new AbortController();
  const b1 = beam(srcBtn, host, 0, ac.signal, { dedupeKey: 'msg-1:Sol', scopeOk: true });
  assert.ok(b1);
  assert.equal(envBeam.body.querySelectorAll('.beam').length, 1);
  beam(srcBtn, host, 0, ac.signal, { dedupeKey: 'msg-1:Sol', scopeOk: true });
  assert.equal(envBeam.body.querySelectorAll('.beam').length, 1, 'Duplicate beam suppressed');
  beam(srcBtn, host, 0, ac.signal, { dedupeKey: 'msg-2:Sol', scopeOk: false });
  assert.equal(envBeam.body.querySelectorAll('.beam').length, 1, 'Cross-scope beam blocked');
  ac.abort();
  resetBeamHistory();
});

test('5. Original MO05 Splash Physics, Reduced-Motion Frosted Loader, Performance Matte & Non-Replay (OPENING.md)', () => {
  const refMotion = readRepo('design-system/fixtures/splash/motion.js');
  const refLight = readRepo('design-system/fixtures/splash/splash-light.html');
  const splashSrc = readRepo('frontend/web/shared/motion/opening-splash.js');
  const mainSrc = readRepo('frontend/web/shell/main.js');

  assert.equal(MimiMotion.JUMP.g, 6500);
  assert.equal(MimiMotion.DOT.dropG, 7200);
  assert.equal(MimiMotion.DOT.scaleZeta, 0.72);
  assert.equal(MimiMotion.T.end, 2.0);
  assert.ok(splashSrc.includes('#3757FF') && splashSrc.includes('#4A68FF'), 'Exact light/dark dot colors preserved');
  assert.ok(refMotion.includes('6500') && refLight.includes('M222 402 C212 470'));
  assert.ok(!/\.mimi-splash--frosted\s+\.mimi-splash-stage\s*\{[^}]*box-shadow:\s*0\s+12px/i.test(splashSrc), 'Frosted splash stage is frameless (no bordered/shadowed inner card box)');
  const splashCode = splashSrc.replace(/\/\/.*$/gm, '');
  assert.equal(/[?&](t|slow|bench)=/.test(splashCode), false, 'No test-harness query params in production splash');
  assert.ok(mainSrc.includes('mountOpeningSplash'), 'main.js mounts opening splash');

  const keys = ['matchMedia', 'requestAnimationFrame', 'cancelAnimationFrame', 'window'];
  const saved = new Map(keys.map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const env = createFakeDomEnvironment();
  let rafCount = 0;
  let cancelCount = 0;
  let reducedMotion = true;
  let reducedTransparency = false;

  try {
    globalThis.requestAnimationFrame = () => ++rafCount;
    globalThis.cancelAnimationFrame = () => { cancelCount++; };
    globalThis.matchMedia = (q) => ({
      matches: q.includes('reduced-motion') ? reducedMotion : q.includes('reduced-transparency') ? reducedTransparency : false,
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    const winObj = {
      requestAnimationFrame: globalThis.requestAnimationFrame,
      cancelAnimationFrame: globalThis.cancelAnimationFrame,
      matchMedia: globalThis.matchMedia,
      setTimeout,
      clearTimeout,
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    globalThis.window = winObj;
    env.document.defaultView = winObj;

    // Reduced-motion cold load: static frosted glass loader, 0 rAF frames
    const ctl1 = mountOpeningSplash({ doc: env.document, force: true });
    assert.equal(rafCount, 0, 'prefers-reduced-motion runs 0 animation frames');
    const el1 = env.document.getElementById('mimi-opening-splash');
    assert.equal(el1.dataset.splashMode, 'frosted');
    ctl1.markReady();
    assert.equal(env.document.getElementById('mimi-opening-splash'), null, 'Removed cleanly on ready');

    // Cold-load-only: second mount without force must NOT replay
    const ctlReplay = mountOpeningSplash({ doc: env.document });
    assert.equal(ctlReplay.state().active, false);
    assert.equal(env.document.getElementById('mimi-opening-splash'), null);

    // Performance / reduced-transparency mode: opaque matte solid loader
    reducedMotion = false;
    reducedTransparency = true;
    const ctl2 = mountOpeningSplash({ doc: env.document, force: true });
    const el2 = env.document.getElementById('mimi-opening-splash');
    assert.equal(el2.dataset.splashMode, 'matte');
    ctl2.dispose();

    // Normal physics cold load: starts rAF, stops rAF on ready
    reducedTransparency = false;
    const ctl3 = mountOpeningSplash({ doc: env.document, force: true });
    assert.ok(rafCount > 0, 'Full splash starts animation frame');
    ctl3.markReady();
    assert.ok(cancelCount > 0, 'Cancels animation frame cleanly on ready');
    ctl3.dispose();
  } finally {
    for (const [k, d] of saved) d ? Object.defineProperty(globalThis, k, d) : delete globalThis[k];
  }
});

test('6. Unified Icon Registry, Strict SVG/URL Sanitization & Honest Telemetry (IC01-IC03) + iOS Host Traits', () => {
  // Sanitizer rejects dangerous tags, event handlers, javascript:, external URLs, oversized payloads
  const dirty = `<svg viewBox="0 0 24 24" onload="alert(1)"><script>evil()</script><foreignObject><div>bad</div></foreignObject><path d="M0 0h10" onclick="xss()" href="https://evil.example/leak.png" fill="url(http://evil.example/x)"/></svg>`;
  const clean = sanitizeSvgMarkup(dirty);
  assert.ok(clean && !clean.includes('<script') && !clean.includes('foreignObject') && !clean.includes('onload') && !clean.includes('onclick') && !clean.includes('evil.example'));
  assert.equal(sanitizeSvgMarkup('<svg>' + 'a'.repeat(70000) + '</svg>'), '', 'Rejects oversized SVG > 64KB');

  // SSRF / protocol checks for MCP icons & favicons
  assert.equal(validateMcpIconEntry({ src: 'http://127.0.0.1:8080/icon.png' }), null);
  assert.equal(validateCachedFavicon('javascript:alert(1)'), null);
  assert.ok(validateMcpIconEntry({ svg: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/></svg>' })?.inlineSvg);

  // Resolution & honest brandHit telemetry
  resetIconResolutionStats();
  const gh = resolveIcon({ id: 'github' });
  assert.equal(gh.brandHit, true);
  assert.equal(gh.genericFallback, false);

  const missing = resolveIcon({ id: 'totally-unregistered-brand-xyz-999' });
  assert.equal(missing.brandHit, false, 'Unmapped icon must NOT inflate brandHit');
  assert.equal(missing.genericFallback, true);

  const stats = getIconResolutionStats();
  assert.equal(stats.brandHits, 1);
  assert.equal(stats.genericFallbacks, 1);
  assert.ok(Object.keys(BRAND_REGISTRY).length >= 20);

  // GenUI renderer emits clean sanitized icons on Sources, Artifact, GithubCard, ToolCard
  const ghHtml = guHTML({
    id: 'm1',
    session_id: 's1',
    ui: {
      src: '<GithubCard title="PR #12" repo="mimi/app" url="https://github.com/mimi/app/pull/12" /><ToolCard template="stripe" title="Stripe Payout" status="ok" />',
      S: { __cl: {} },
      done: true,
    },
  });
  assert.ok(ghHtml.includes('gu-gh-ic'), 'GithubCard includes resolved IC icon');
  assert.ok(ghHtml.includes('gu-tool-ic'), 'ToolCard includes resolved IC icon');

  // iOS Swift bridge traits
  const swiftSrc = readRepo('ios/Mimi/MimiWebView.swift');
  for (const sym of ['horizontalSizeClass', 'verticalSizeClass', 'isReduceMotionEnabled', 'isReduceTransparencyEnabled', 'isDarkerSystemColorsEnabled', '__mimiHostTraits', '__mimiUpdateHostTraits', 'mimi:host-traits']) {
    assert.ok(swiftSrc.includes(sym), `MimiWebView.swift includes ${sym}`);
  }
});
