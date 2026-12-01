import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');

function readRepo(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
}

function createR2DomEnv({ lang = 'zh-CN', innerWidth = 1440, innerHeight = 900 } = {}) {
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
      this.scrollTop = 0;
      this.scrollHeight = 120;
      this.clientHeight = 500;
      this.clientWidth = 918;
      this.offsetWidth = 244;
      this.offsetHeight = 200;
      this._rect = { left: 400, top: 820, right: 430, bottom: 850, width: 30, height: 30 };
    }
    get id() { return this._attrs.get('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return [...this._classSet].join(' '); }
    set className(v) {
      this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set('class', this.className);
    }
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
    const negations = [];
    rest = rest.replace(/:not\(([^)]+)\)/g, (_m, inner) => { negations.push(inner.trim()); return ''; });
    for (const neg of negations) if (matchesSimple(el, neg)) return false;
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
      if (parts[i] === '>') {
        i--;
        if (!cur || !matchesSimple(cur, parts[i])) return false;
        cur = cur.parentElement;
        continue;
      }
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

  return {
    document, body, head, documentElement, localStorage, view,
    setWidth(w) { curWidth = w; view.innerWidth = w; globalThis.innerWidth = w; },
  };
}

async function withShellEnv({ innerWidth = 1440, lang = 'zh-CN' } = {}, fn) {
  const keys = ['window', 'document', 'localStorage', 'sessionStorage', 'location', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia', 'MutationObserver', 'IntersectionObserver', 'ResizeObserver', 'innerWidth', 'innerHeight', 'addEventListener', 'removeEventListener', 'CSS'];
  const saved = new Map(keys.map(k => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const env = createR2DomEnv({ innerWidth, lang });
  try {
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
    });
    env.body.innerHTML = `
      <div class="app" id="app">
        <aside class="roster" id="roster">
          <div class="brand"><b>工坊</b><span style="display:flex;gap:2px"><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
          <div class="find" id="find"><input id="find-in"></div>
          <div class="agents" id="list"></div>
          <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button type="button" class="ghost rs-foot-gear" data-act="settings"><svg class="ico"><use href="#i-gear"/></svg></button></div>
        </aside>
        <main class="sheet">
          <header class="head"><div class="ident" id="ident"></div><div class="tools"><button id="pbtn" data-act="panel"><svg><use/></svg><span>详情</span></button></div></header>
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
    `;
    await fn(env);
  } finally {
    for (const [k, d] of saved) d ? Object.defineProperty(globalThis, k, d) : delete globalThis[k];
  }
}

test('1. TARGET.json preview_source_values_css_px exact CSS alignment, 0px reading/composer edge parity & preserved baselines', () => {
  const target = JSON.parse(readRepo('design-system/desktop/review-r2/TARGET.json'));
  const psv = target.visual.preview_source_values_css_px;
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');
  const mobileBaseline = readRepo('design-system/components/USER_CONFIRMED_20261130.json');

  assert.equal(target.revision, 'R2-20261130');
  assert.equal(JSON.parse(mobileBaseline).components.length, 12);

  // Exact preview_source_values_css_px metrics in CSS
  assert.match(css, /:root\[data-mimi-platform="macos-desktop"\][\s\S]*?--desktop-reading-inset:\s*24px;/);
  assert.match(css, /--roster:\s*clamp\(180px,\s*16\.111111vw,\s*310px\);/);
  assert.match(css, /--today:\s*clamp\(220px,\s*20\.138889vw,\s*376px\);/);
  assert.match(css, /--gap:\s*14px;/);
  assert.equal(psv.sheet_block_margin, 14);
  assert.match(css, /\.app\s*>\s*\.sheet\s*\{[^}]*border-radius:\s*32px;/);
  assert.match(css, /\.app\s*>\s*\.sheet\s*>\s*\.head\s*\{[^}]*min-height:\s*60px;\s*height:\s*60px;/);
  assert.match(css, /\.scroll\s*>\s*\.thread,\s*\.composer\s*\{\s*width:\s*min\(700px,\s*calc\(100%\s*-\s*48px\)\);\s*max-width:\s*700px;\s*margin-inline:\s*auto;\s*padding-inline:\s*0;/);
  assert.match(css, /:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.scroll\s*>\s*\.thread,\s*:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.composer\s*\{\s*width:\s*min\(700px,\s*calc\(100%\s*-\s*48px\)\);\s*max-width:\s*700px;\s*margin-inline:\s*auto;\s*padding-inline:\s*0;/);
  assert.match(css, /\.comp\s*\{[^}]*min-height:\s*48px;\s*padding:\s*5px 7px 5px 12px;\s*gap:\s*9px;/);
  assert.match(css, /\.comp\s+\.add,\s*\.comp\s+\.round,\s*\.comp\s+\.round\.send,\s*\.comp\s+\.round\.stop-gen\s*\{[^}]*width:\s*30px;\s*height:\s*30px;/);
  assert.match(css, /\.menu\s*\{[^}]*width:\s*244px;[^}]*padding:\s*7px;\s*border-radius:\s*20px;/);
  assert.match(css, /\.menu button:not\(\.menu-mode-pill\),\s*\.menu \[role="menuitem"\]:not\(\.menu-mode-pill\)\s*\{[^}]*min-height:\s*36px;\s*height:\s*36px;/);
  assert.match(css, /font-size:\s*14px;\s*line-height:\s*21px;/);
  assert.match(css, /\.app\s*>\s*\.roster\s+\.rs-layer-primary\s+:is\(\.rs-tile,\s*\.rs-nav\)\s*\{[^}]*min-height:\s*34px;\s*height:\s*34px;/);
  assert.match(css, /\.app\s*>\s*\.today\s+\.lane\s*\{[^}]*min-height:\s*65px;\s*grid-template-columns:\s*20px 1fr;\s*grid-template-rows:\s*auto auto 17px;/);
  assert.match(css, /\.app\s*>\s*\.today\s+\.lane\s+\.fork\s*\{\s*width:\s*20px;\s*height:\s*17px;/);
  assert.match(css, /\.app\s*>\s*\.today\s+\.lane\s+\.trk\s*\{\s*height:\s*17px;/);
  assert.match(css, /\.app\s*>\s*\.today\s+\.lane\s+\.nd\s*\{\s*width:\s*6px;\s*height:\s*6px;/);

  // Send vs Stop mutual exclusion + ASR deferral CSS guards
  assert.match(css, /\.comp\[data-run-phase="running"\]\s+\.round\.send,\s*\.comp\[data-run-phase="stopping"\]\s+\.round\.send,\s*\.comp:has\(\.round\.stop-gen:not\(\[hidden\]\)\)\s+\.round\.send\s*\{\s*display:\s*none;/);
  assert.match(css, /\.comp-tools,\s*\.comp\s+\.comp-tool,\s*\.comp\s+\[data-act="mic"\],\s*\.comp\s+\.round\.recb,\s*\.comp\s+\.rec\s*\{\s*display:\s*none\s*!important;/);

  // Preserved selector & no extra @media (max-width: 1024px) after line 4238
  assert.ok(css.includes('.bub:not(.gu-bub):not(.approval-card):not(.guard):not(.working) {\n    background: transparent;\n    border: 0;\n    box-shadow: none;'));
  const lines = css.split('\n');
  const max1024Lines = lines
    .map((line, i) => ({ line, num: i + 1 }))
    .filter(x => x.line.includes('@media (max-width: 1024px)'));
  assert.equal(max1024Lines.length, 1);
  assert.ok(max1024Lines[0].num > 4238);
});

test('2. R2 2-button composer (desktop & mobile), + popover groups at 10px offset, work mode & contextual entries', async () => {
  for (const width of [1440, 390]) {
    await withShellEnv({ innerWidth: width }, async env => {
      const { mountPrototype } = await import('../web/shell/prototype.js');
      const dispatched = [];
      const api = mountPrototype({
        fixture: true,
        auth: { authenticated: true, principal: 'u1', profile: { display_name: 'Run' } },
        ui: { toast: () => {} },
        route: async () => false,
        routeSync: () => false,
        dispatch: async (a, p) => { dispatched.push({ a, p }); return null; },
        emit: () => {},
        on: () => () => {},
      });
      try {
        const composer = env.document.getElementById('composer');
        const comp = env.document.getElementById('comp');
        const attach = env.document.getElementById('attach');
        const menu = env.document.getElementById('menu');

        // Attachments stay ABOVE #comp inside #composer
        assert.ok(composer.children.indexOf(attach) < composer.children.indexOf(comp));

        // ONLY 2 direct visible buttons: + add & send (stop-gen hidden while idle; recb hidden)
        assert.equal(comp.querySelectorAll('.comp-tool').length, 0);
        assert.equal(comp.querySelector('[data-act="mic"]'), null);
        assert.equal(comp.querySelector('[data-act="pick-file"]'), null);
        assert.equal(comp.querySelector('[data-act="pick-img"]'), null);
        assert.equal(comp.querySelector('[data-act="desktop-helper-mode"]'), null);
        assert.ok(comp.querySelector('[data-act="mention-menu"]'));
        assert.ok(comp.querySelector('.round.send'));
        assert.equal(comp.querySelector('.round.stop-gen').hidden, true);
        assert.equal(comp.querySelector('[data-act="stop-rec"]').hidden, true);

        // Open + popover in Mimi view -> 10px offset & exact R2 groups + contextual quote
        const addBtn = comp.querySelector('[data-act="mention-menu"]');
        addBtn.click();
        await new Promise(r => setTimeout(r, 0));
        assert.equal(menu.classList.contains('open'), true);
        assert.equal(menu.style.top, `${820 - 200 - 10}px`);

        const headings = menu.querySelectorAll('h6').map(h => h.textContent);
        assert.deepEqual(headings, ['添加内容', '工具与能力']);
        assert.deepEqual(
          menu.querySelectorAll('[data-menu-group="content"] button').map(b => b.dataset.act),
          ['pick-file', 'pick-img'],
        );
        const toolsBtns = menu.querySelectorAll('[data-menu-group="tools"] button');
        assert.equal(toolsBtns.length, 2);
        assert.equal(toolsBtns[0].hasAttribute('data-open-capabilities'), true);
        assert.equal(toolsBtns[1].dataset.act, 'desktop-helper-mode');
        assert.ok(menu.querySelector('[data-act="quote"]'), 'Contextual quote entry reachable inside + popover');
        assert.equal(menu.querySelector('[data-act="mic"]'), null, 'Zero mic entry in + popover');

        // Clicking 工作模式 inside + popover opens 常规/发散/学习 pills at 10px offset
        toolsBtns[1].click();
        await new Promise(r => setTimeout(r, 0));
        assert.equal(menu.classList.contains('open'), true);
        assert.deepEqual(
          menu.querySelectorAll('[data-helper-mode-pick]').map(b => b.dataset.helperModePick),
          ['normal', 'brainstorm', 'study'],
        );
        menu.querySelector('[data-helper-mode-pick="brainstorm"]').click();
        await new Promise(r => setTimeout(r, 0));
        assert.equal(api.get('helperMode'), 'brainstorm');
        assert.equal(dispatched.some(x => x.a === 'chat:set-mode' && x.p.mode === 'brainstorm'), true);

        // Switching to group view exposes @ 谁 inside + popover
        api.call('go', 'g1');
        addBtn.click();
        await new Promise(r => setTimeout(r, 0));
        assert.ok(menu.querySelector('[data-menu-group="mention"] [data-act="mention"]'));
        assert.equal(menu.querySelector('[data-act="mic"]'), null);

        // External target_role mention-menu HTML with mic is normalized & mic stripped
        api.call('openMenu', addBtn, '<h6>@ 谁</h6><button role="menuitem" data-act="mention" data-id="c0">总控</button><button role="menuitem" data-act="chat:clear-target">由秘秘回复</button><button role="menuitem" data-act="mic">语音输入</button><button role="menuitem" data-act="pick-img">发图片</button><button role="menuitem" data-act="pick-file">上传文件</button><button role="menuitem" data-act="quote">引用</button>');
        assert.equal(menu.querySelector('[data-act="mic"]'), null);
        assert.ok(menu.querySelector('[data-menu-group="content"] [data-act="pick-file"]'));
        assert.ok(menu.querySelector('[data-menu-group="tools"] [data-open-capabilities]'));
        assert.ok(menu.querySelector('[data-act="mention"][data-id="c0"]'));
        assert.ok(menu.querySelector('[data-act="chat:clear-target"]'));
        assert.ok(menu.querySelector('[data-act="quote"]'));
      } finally {
        api.dispose();
      }
    });
  }
});

test('3. First-release ASR deferral: DEFERRED_BY_USER, asr_calls=0, zero fake transcript, audio/* upload path intact', async () => {
  const { default: asrFeature, createASRController, FIRST_RELEASE_ASR_DEFERRED } = await import('../web/features/asr/feature.js');
  assert.equal(FIRST_RELEASE_ASR_DEFERRED, true);

  let httpCalls = 0;
  const fakeCtx = {
    auth: { authenticated: true, principal: 'u1', allowed_sessions: ['s1'] },
    root: { querySelector: () => null, addEventListener() {}, removeEventListener() {}, ownerDocument: null },
    http: async () => { httpCalls++; return {}; },
    on: () => () => {},
    emit: () => {},
    ui: { toast: () => {} },
    prototype: { call() {} },
    dispatch: async () => ({ session_id: 's1', draft_id: 'd1', revision: 0 }),
  };

  const unmount = await asrFeature.mount(fakeCtx);
  assert.equal(typeof unmount, 'function');
  assert.deepEqual(await asrFeature.actions.mic({}, fakeCtx), { ok: false, status: 'DEFERRED_BY_USER' });
  assert.deepEqual(await asrFeature.actions['stop-rec']({}, fakeCtx), { ok: false, status: 'DEFERRED_BY_USER' });
  assert.equal(httpCalls, 0);

  const ctl = createASRController(fakeCtx);
  assert.deepEqual(await ctl.start(), { ok: false, status: 'DEFERRED_BY_USER' });
  assert.deepEqual(await ctl.stop(), { ok: false, status: 'DEFERRED_BY_USER' });
  assert.deepEqual(ctl.jobs(), []);
  assert.equal(httpCalls, 0);
  unmount();

  // Prototype startRec / stopRec / mic action never start capture or write fake transcript
  await withShellEnv({ innerWidth: 1440 }, async env => {
    const { mountPrototype, FIRST_RELEASE_ASR_DEFERRED: protoFlag } = await import('../web/shell/prototype.js');
    assert.equal(protoFlag, true);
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
      const comp = env.document.getElementById('comp');
      const input = env.document.getElementById('input');
      input.value = '';
      assert.deepEqual(api.call('startRec'), { ok: false, status: 'DEFERRED_BY_USER' });
      assert.equal(comp.classList.contains('recording'), false);
      assert.deepEqual(api.call('stopRec'), { ok: false, status: 'DEFERRED_BY_USER' });
      assert.equal(input.value, '');
      assert.deepEqual(await api.action('mic', {}), { ok: false, status: 'DEFERRED_BY_USER' });
      assert.equal(comp.classList.contains('recording'), false);
      assert.equal(input.value, '');

      // Audio file upload via #file-in / attachments feature remains preserved
      const attachSrc = readRepo('frontend/web/features/attachments/feature.js');
      assert.match(attachSrc, /audio\/wav/);
      assert.match(attachSrc, /audio\/mpeg/);
      assert.equal(env.document.getElementById('file-in').hasAttribute('accept'), false, 'General file picker accepts audio/* files');
    } finally {
      api.dispose();
    }
  });
});

test('4. Top-flow sidebars, independent left/right collapse & R2 semantic task chain', async () => {
  const target = JSON.parse(readRepo('design-system/desktop/review-r2/TARGET.json'));
  assert.deepEqual(target.visual.sidebar_order, ['秘秘', '工坊', '资料库', '能力']);
  assert.equal(target.visual.tasks_start_at_top, true);

  await withShellEnv({ innerWidth: 1440 }, async env => {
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
      const app = env.document.getElementById('app');
      const list = env.document.getElementById('list');
      const pBody = env.document.getElementById('p-body');

      // Left sidebar top-down order: new-chat -> primary (秘秘/工坊/资料库/能力) -> pinned/recent; account at bottom
      const sectionKeys = list.children.map(ch => ch.dataset?.listKey).filter(Boolean);
      assert.equal(sectionKeys[0], 'new-chat');
      assert.equal(sectionKeys[1], 'primary');
      assert.deepEqual(
        list.querySelectorAll('.rs-layer-primary [data-desktop-nav]').map(n => n.dataset.desktopNav),
        ['mimi', 'workshop', 'library', 'capabilities'],
      );
      assert.ok(list.querySelector('[data-list-key="agents"] .rs-agent-row .wanzi-avatar'));
      assert.equal(list.querySelector('.rs-today-btn'), null);
      assert.ok(env.document.querySelector('.roster > .roster-foot .mebtn[data-act="settings"]'));
      assert.ok(env.document.querySelector('.roster > .roster-foot .rs-foot-gear[data-act="settings"]'));
      assert.equal(env.document.querySelector('.roster > .roster-foot .rs-controls-capsule'), null);

      // Independent left/right collapse: collapsing left never collapses right, and vice versa
      assert.equal(app.classList.contains('no-roster'), false);
      assert.equal(app.classList.contains('no-panel'), false);

      await api.action('roster-toggle', {});
      assert.equal(app.classList.contains('no-roster'), true);
      assert.equal(app.classList.contains('no-panel'), false);

      await api.action('panel', {});
      assert.equal(app.classList.contains('no-roster'), true);
      assert.equal(app.classList.contains('no-panel'), true);

      await api.action('roster-toggle', {});
      assert.equal(app.classList.contains('no-roster'), false);
      assert.equal(app.classList.contains('no-panel'), true);

      await api.action('panel', {});
      assert.equal(app.classList.contains('no-roster'), false);
      assert.equal(app.classList.contains('no-panel'), false);

      // Right backstage flows top-down with coordinator trunk & 6-stage task rows
      assert.ok(pBody.querySelector('.lanes .lhead'));
      assert.ok(pBody.querySelector('.lanes .lane'));
      assert.equal(pBody.querySelectorAll('.lanes .lane')[0].querySelectorAll('.nd').length, 6);
    } finally {
      api.dispose();
    }
  });
});
