import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(__dirname, '..', '..');

function createDomEnv({ lang = 'zh-CN', innerWidth = 1440, innerHeight = 900 } = {}) {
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
      this.style = { _props: new Map(), setProperty: (k, v) => this.style._props.set(k, v), removeProperty: k => this.style._props.delete(k) };
      this.dataset = new Proxy({}, {
        get: (_t, prop) => this._attrs.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_t, prop, val) => { this._attrs.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(val)); return true; },
        deleteProperty: (_t, prop) => { this._attrs.delete('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())); return true; },
      });
      this._innerHTML = '';
      this._textContent = '';
      this.value = '';
      this.placeholder = '';
      this.hidden = false;
      this.open = false;
      this.scrollTop = 0;
      this.scrollHeight = 120;
      this.clientHeight = 500;
      this.clientWidth = 200;
      this.offsetWidth = 0;
      this.offsetHeight = 32;
      this._rect = { left: 0, top: 0, right: 28, bottom: 28, width: 28, height: 28 };
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return [...this._classSet].join(' '); }
    set className(v) { this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean)); this._attrs.set('class', this.className); }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(v) { this._textContent = String(v ?? ''); this.children = []; }
    get firstChild() { return this.children[0] || null; }
    get firstElementChild() { return this.children[0] || null; }
    get nextElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
    }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      if (k === 'open') this.open = true;
      if (k === 'hidden') this.hidden = true;
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      if (k === 'open') this.open = false;
      if (k === 'hidden') this.hidden = false;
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
    replaceChildren(...nodes) {
      for (const ch of this.children) { ch.parentElement = null; ch.parentNode = null; }
      this.children = [];
      this.append(...nodes);
    }
    set innerHTML(html) { this._innerHTML = String(html || ''); this._textContent = ''; this.children = []; parseChildrenInto(this, this._innerHTML); }
    get innerHTML() { return this._innerHTML; }
    insertAdjacentHTML(pos, html) {
      const tmp = new FakeNode('div'); tmp.innerHTML = html;
      const list = [...tmp.children];
      if (pos === 'afterbegin') { for (let i = list.length - 1; i >= 0; i--) this.prepend(list[i]); return; }
      for (const ch of list) this.append(ch);
    }
    insertAdjacentElement(pos, el) {
      if (pos === 'afterend' && this.parentElement) { this.parentElement.insertBefore(el, this.nextElementSibling); return el; }
      this.parentElement?.append(el); return el;
    }
    contains(other) { let cur = other; while (cur) { if (cur === this) return true; cur = cur.parentElement; } return false; }
    focus() { document.activeElement = this; }
    click() {
      const ev = new Event('click', { bubbles: true });
      Object.defineProperty(ev, 'target', { value: this });
      let cur = this;
      while (cur) { cur.dispatchEvent(ev); cur = cur.parentElement; }
      document.dispatchEvent(ev);
    }
    getBoundingClientRect() { return this._rect; }
    querySelectorAll(sel) {
      const selectors = sel.split(',').map(s => s.trim()).filter(Boolean);
      const out = [];
      const visit = node => { for (const ch of node.children) { if (selectors.some(s => matchesSelector(ch, s))) out.push(ch); visit(ch); } };
      visit(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      const selectors = sel.split(',').map(s => s.trim()).filter(Boolean);
      let cur = this;
      while (cur) { if (selectors.some(s => matchesSelector(cur, s))) return cur; cur = cur.parentElement; }
      return null;
    }
  }

  function matchesSimple(el, part) {
    if (!el || el.nodeType !== 1) return false;
    let rest = part.trim();
    if (!rest) return false;
    const negations = [];
    rest = rest.replace(/:not\(([^)]+)\)/g, (_m, inner) => { negations.push(inner.trim()); return ''; });
    for (const neg of negations) if (matchesSimple(el, neg)) return false;
    const tagMatch = rest.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) { if (el.tagName !== tagMatch[0].toUpperCase()) return false; rest = rest.slice(tagMatch[0].length); }
    for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) if (el.id !== m[1]) return false;
    rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
    for (const m of rest.matchAll(/\[([^\]^=~|*]+)(\^)?(?:="([^"]*)")?\]/g)) {
      if (m[3] !== undefined) {
        const val = el.getAttribute(m[1]);
        if (m[2] === '^') { if (val == null || !val.startsWith(m[3])) return false; }
        else if (val !== m[3]) return false;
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
      if (parts[i] === '>') { i--; if (!cur || !matchesSimple(cur, parts[i])) return false; cur = cur.parentElement; continue; }
      if (parts[i] === ':scope') continue;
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
        for (let i = stack.length - 1; i > 0; i--) { if (stack[i].tagName.toLowerCase() === tag) { stack.length = i; break; } }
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
  const body = new FakeNode('body');
  document.documentElement = documentElement;
  document.head = head;
  document.body = body;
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
  const view = {
    innerWidth: curWidth,
    innerHeight,
    localStorage,
    sessionStorage: localStorage,
    location: { href: 'http://127.0.0.1:18260/', search: '' },
    matchMedia: q => {
      if (q.includes('max-width:760px')) return { matches: curWidth <= 760, addEventListener() {}, removeEventListener() {} };
      if (q.includes('min-width:1181px')) return { matches: curWidth >= 1181, addEventListener() {}, removeEventListener() {} };
      if (q.includes('max-width:1180px')) return { matches: curWidth <= 1180, addEventListener() {}, removeEventListener() {} };
      return { matches: false, addEventListener() {}, removeEventListener() {} };
    },
    getComputedStyle: () => ({ paddingLeft: '0px', paddingRight: '0px' }),
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    MutationObserver: class { observe() {} disconnect() {} },
    IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    setTimeout,
    clearTimeout,
    addEventListener() {},
    removeEventListener() {},
    performance: { now: () => Date.now() },
  };
  document.defaultView = view;
  return { document, body, head, documentElement, localStorage, view };
}

async function withShellEnv({ innerWidth = 1440, lang = 'zh-CN' } = {}, fn) {
  const keys = ['window', 'document', 'localStorage', 'sessionStorage', 'location', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia', 'MutationObserver', 'IntersectionObserver', 'ResizeObserver', 'innerWidth', 'innerHeight', 'addEventListener', 'removeEventListener', 'CSS'];
  const saved = new Map(keys.map(k => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const env = createDomEnv({ innerWidth, lang });
  try {
    Object.assign(globalThis, {
      window: env.view, document: env.document, localStorage: env.localStorage, sessionStorage: env.localStorage,
      location: env.view.location, requestAnimationFrame: env.view.requestAnimationFrame, cancelAnimationFrame: env.view.cancelAnimationFrame,
      matchMedia: env.view.matchMedia, MutationObserver: env.view.MutationObserver, IntersectionObserver: env.view.IntersectionObserver,
      ResizeObserver: env.view.ResizeObserver, innerWidth: env.view.innerWidth, innerHeight: env.view.innerHeight,
      addEventListener: () => {}, removeEventListener: () => {}, CSS: { escape: s => s },
    });
    env.body.innerHTML = `
      <div class="app" id="app">
        <aside class="roster" id="roster">
          <div class="brand"><b>工坊</b><span class="brand-actions"><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
          <div class="find" id="find"><input id="find-in"></div>
          <div class="agents" id="list"></div>
          <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button type="button" class="ghost rs-foot-gear" data-act="settings"></button></div>
        </aside>
        <main class="sheet">
          <header class="head"><button class="ghost show-roster" data-act="roster-toggle"></button><div class="ident" id="ident"></div><div class="tools"><button id="pbtn" data-act="panel"><svg><use/></svg><span>详情</span></button></div></header>
          <div class="scroll" id="scroll"><div class="thread" id="thread"></div></div>
          <form class="composer" id="composer">
            <div class="attach" id="attach"></div>
            <div id="comp" class="comp"><button class="ghost add" type="button" data-act="mention-menu"></button><textarea id="input"></textarea><div class="rec"><div id="wave"></div><span id="rec-time">0:00</span></div><button class="round send" type="submit"></button><button class="round stop-gen" type="button" data-act="chat:stop" hidden></button><button class="round recb" type="button" data-act="stop-rec"></button></div>
            <input type="file" id="file-in" hidden><input type="file" id="img-in" accept="image/*" hidden>
          </form>
        </main>
        <aside class="today" id="panel"><div class="today-in"><div class="t-head"><b id="p-title"></b><button id="sub-back" data-act="sub-back"></button><button id="t-close" data-act="panel-close"></button></div><div class="t-body" id="p-body"></div></div></aside>
      </div>
      <div id="menu" class="menu"></div>
      <div id="toast" class="toast"></div>`;
    return await fn(env);
  } finally {
    for (const [k, d] of saved.entries()) {
      if (d) Object.defineProperty(globalThis, k, d);
      else delete globalThis[k];
    }
  }
}

describe('Sidebar .brand Header Layout & Overflow Guard', () => {
  test('index.html & mimi-rebuild.css keep single flex row, order, 28px targets, and single max-width:1024px', () => {
    const html = fs.readFileSync(path.join(REPO, 'frontend/index.html'), 'utf8');
    const css = fs.readFileSync(path.join(REPO, 'frontend/web/styles/mimi-rebuild.css'), 'utf8');

    const brandLineMatch = html.match(/<div class="brand">[\s\S]*?<\/div>/);
    assert.ok(brandLineMatch, 'Expected .brand header in index.html');
    const brandBlock = brandLineMatch[0];
    assert.equal(brandBlock.includes('style="display:flex'), false, 'Inline span flex style must be replaced by class');
    assert.ok(brandBlock.includes('class="brand-actions"'));

    const acts = [...brandBlock.matchAll(/data-act="([^"]+)"(?:\s+data-id="([^"]+)")?/g)].map((m) =>
      m[2] ? `${m[1]}:${m[2]}` : m[1]
    );
    assert.deepEqual(acts, ['roster-toggle', 'find', 'view:org', 'new-group']);

    const max1024Lines = css
      .split('\n')
      .map((line, i) => ({ line, num: i + 1 }))
      .filter((x) => x.line.includes('@media (max-width: 1024px)'));
    assert.equal(max1024Lines.length, 1);
    assert.ok(max1024Lines[0].num > 4238);

    assert.match(css, /:root\[data-mimi-workspace="unified"\]\s+\.app\s*>\s*\.roster\s+\.brand\s*\{[^}]*display:\s*flex;[^}]*flex-wrap:\s*nowrap;/);
    assert.match(css, /:root\[data-mimi-workspace="unified"\]\s+\.app\s*>\s*\.roster\s+\.brand\s+\.me-brand\s*\{[^}]*min-width:\s*max-content;[^}]*white-space:\s*nowrap;/);
    assert.match(css, /:root\[data-mimi-workspace="unified"\]\s+\.app\s*>\s*\.roster\s+\.brand\s+\.ghost\s*\{[^}]*width:\s*28px;[^}]*min-width:\s*28px;[^}]*height:\s*28px;[^}]*min-height:\s*28px;/);
    assert.match(css, /:root\[data-mimi-workspace="unified"\]\s+\.app\.no-roster\s*>\s*\.roster\s*\{[^}]*padding:\s*0;[^}]*width:\s*0;/);
  });

  test('syncBrandHeaderOverflow keeps all 4 actions at 200px and folds org->find->new-group when narrower without hiding wordmark or roster-toggle', async () => {
    await withShellEnv({ innerWidth: 1024 }, async (env) => {
      const { mountPrototype } = await import('../web/shell/prototype.js');
      const api = mountPrototype({
        fixture: true,
        auth: { authenticated: true, principal: 'u1', profile: { display_name: 'Run' } },
        ui: { toast: () => {} },
        route: async () => false,
        routeSync: () => false,
        dispatch: async () => null,
        emit: () => {},
        on: () => () => {},
      });
      try {
        const doc = env.document;
        const brand = doc.querySelector('.brand');
        const meBrand = brand.querySelector('.me-brand');
        const toggleBtn = brand.querySelector('[data-act="roster-toggle"]');
        const findBtn = brand.querySelector('[data-act="find"]');
        const orgBtn = brand.querySelector('[data-act="view"][data-id="org"]');
        const newGroupBtn = brand.querySelector('[data-act="new-group"]');
        const moreBtn = brand.querySelector('.brand-more-btn');
        assert.ok(meBrand && toggleBtn && findBtn && orgBtn && newGroupBtn && moreBtn);

        let mockBrandW = 200;
        Object.defineProperty(brand, 'clientWidth', { configurable: true, get: () => mockBrandW });
        meBrand.getBoundingClientRect = () => ({ width: 42, height: 32, left: 0, right: 42 });
        brand.querySelector('.brand-left').getBoundingClientRect = () => ({ width: 42, height: 32, left: 0, right: 42 });
        for (const btn of [toggleBtn, findBtn, orgBtn, newGroupBtn, moreBtn]) {
          btn.getBoundingClientRect = () => ({ width: 28, height: 28 });
        }

        const folded200 = api.call('syncBrandHeaderOverflow');
        assert.deepEqual(folded200, []);
        assert.equal(moreBtn.hidden, true);
        assert.equal(orgBtn.getAttribute('data-brand-overflow'), null);
        assert.equal(findBtn.getAttribute('data-brand-overflow'), null);
        assert.equal(newGroupBtn.getAttribute('data-brand-overflow'), null);

        mockBrandW = 156;
        const folded156 = api.call('syncBrandHeaderOverflow');
        assert.deepEqual(folded156, ['org', 'find']);
        assert.equal(moreBtn.hidden, false);
        assert.equal(orgBtn.getAttribute('data-brand-overflow'), 'true');
        assert.equal(findBtn.getAttribute('data-brand-overflow'), 'true');
        assert.equal(newGroupBtn.getAttribute('data-brand-overflow'), null);
        assert.equal(toggleBtn.getAttribute('data-brand-overflow'), null);

        moreBtn.click();
        await new Promise((r) => setTimeout(r, 0));
        const menu = doc.getElementById('menu');
        assert.ok(menu.classList.contains('open'));
        const items = [...menu.querySelectorAll('[data-act="brand-more-item"]')].map((el) => el.dataset.brandAct);
        assert.deepEqual(items, ['view', 'find']);
        menu.querySelector('[data-brand-act="view"]').click();
        await new Promise((r) => setTimeout(r, 0));
        assert.equal(api.get('view'), 'org');

        mockBrandW = 115;
        const folded115 = api.call('syncBrandHeaderOverflow');
        assert.deepEqual(folded115, ['org', 'find', 'new-group']);
        assert.equal(moreBtn.hidden, false);
        assert.equal(toggleBtn.getAttribute('data-brand-overflow'), null);
        assert.equal(meBrand.hidden, false);
      } finally {
        api.dispose();
      }
    });
  });

  test('roster-toggle in both mimi and c0 toggles ONLY .no-roster and leaves .no-panel / #pbtn untouched', async () => {
    await withShellEnv({ innerWidth: 1440 }, async (env) => {
      const { mountPrototype } = await import('../web/shell/prototype.js');
      const api = mountPrototype({
        fixture: true,
        auth: { authenticated: true, principal: 'u1', profile: { display_name: 'Run' } },
        ui: { toast: () => {} },
        route: async () => false,
        routeSync: () => false,
        dispatch: async () => null,
        emit: () => {},
        on: () => () => {},
      });
      try {
        const doc = env.document;
        const app = doc.getElementById('app');
        const toggleBtn = doc.querySelector('.brand [data-act="roster-toggle"]');
        const pbtn = doc.getElementById('pbtn');
        assert.notEqual(toggleBtn, pbtn);

        for (const targetView of ['mimi', 'c0']) {
          api.call('go', targetView);
          app.classList.remove('no-roster', 'no-panel');
          toggleBtn.click();
          await new Promise((r) => setTimeout(r, 0));
          assert.equal(app.classList.contains('no-roster'), true, `${targetView} must collapse left sidebar`);
          assert.equal(app.classList.contains('no-panel'), false, `${targetView} must NOT collapse right panel`);
          doc.querySelector('.head .show-roster').click();
          await new Promise((r) => setTimeout(r, 0));
          assert.equal(app.classList.contains('no-roster'), false, `${targetView} must restore left sidebar`);
          assert.equal(app.classList.contains('no-panel'), false, `${targetView} right panel remains open`);
        }
      } finally {
        api.dispose();
      }
    });
  });
});
