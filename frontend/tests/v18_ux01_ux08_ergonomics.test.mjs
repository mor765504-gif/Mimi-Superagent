import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import { mountOverview } from '../web/shell/overview.js';
import {
  signCommercePayload,
  validateCommercePaymentBlock,
  renderCommercePaymentBlock,
} from '../web/shared/genui/templates/commerce-payment.js';
import { compileBlock } from '../web/shared/genui/blocks.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function createDomEnvironment(lang = 'zh-CN') {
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
        get: (_t, prop) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
          return this._attrs.get(k);
        },
        set: (_t, prop, val) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
          this._attrs.set(k, String(val));
          return true;
        },
        deleteProperty: (_t, prop) => {
          const k = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
          this._attrs.delete(k);
          return true;
        },
      });
      this._innerHTML = '';
      this._textContent = '';
      this.value = '';
      this.placeholder = '';
      this.hidden = false;
      this.open = false;
      this.inert = false;
      this.scrollTop = 0;
      this.scrollHeight = 480;
      this.clientHeight = 300;
      this.clientWidth = 390;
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
    get firstElementChild() { return this.children[0] || null; }
    get nextElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
    }
    get attributes() { return [...this._attrs.entries()].map(([name, value]) => ({ name, value })); }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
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
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        this.children.push(n);
      }
    }
    appendChild(n) { this.append(n); return n; }
    prepend(n) {
      if (n.parentElement) n.remove();
      n.parentElement = this;
      n.parentNode = this;
      this.children.unshift(n);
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
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this._textContent = '';
      this.children = [];
      parseChildrenInto(this, this._innerHTML);
    }
    get innerHTML() { return this._innerHTML; }
    insertAdjacentHTML(_pos, html) {
      const tmp = new FakeNode('div');
      tmp.innerHTML = html;
      for (const ch of [...tmp.children]) this.append(ch);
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
    requestSubmit() {
      const ev = new Event('submit', { bubbles: true, cancelable: true });
      this.dispatchEvent(ev);
    }
    click() {
      const ev = new Event('click', { bubbles: true });
      Object.defineProperty(ev, 'target', { value: this });
      this.dispatchEvent(ev);
      document.dispatchEvent(ev);
    }
    getBoundingClientRect() { return { left: 0, top: 0, right: 100, bottom: 44, width: 100, height: 44 }; }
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
    const tagMatch = rest.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) {
      if (el.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) if (el.id !== m[1]) return false;
    rest = rest.replace(/#[a-zA-Z0-9_-]+/g, '');
    for (const m of rest.matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)) {
      if (m[2] !== undefined) {
        if (el.getAttribute(m[1]) !== m[2]) return false;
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

  return { document, body, documentElement, localStorage, FakeNode };
}

function setupShell(env) {
  env.body.innerHTML = `
    <div class="app" id="app">
      <aside class="roster" id="roster">
        <div class="brand"><b>工坊</b><span style="display:flex;gap:2px"><button class="ghost" data-act="roster-toggle"></button><button class="ghost" data-act="find"></button><button class="ghost" data-act="view" data-id="org"></button><button class="ghost" data-act="new-group"></button></span></div>
        <div class="find" id="find"><input id="find-in"></div>
        <div class="agents" id="list"></div>
        <div class="roster-foot"><button class="mebtn" data-act="settings"><span class="who"><b>你</b></span></button><button type="button" class="ghost rs-foot-gear" data-act="settings"><svg class="ico"><use href="#i-gear"/></svg></button></div>
      </aside>
      <main class="sheet">
        <header class="head"><div class="ident" id="ident"></div><div class="tools"><button id="pbtn"><svg><use/></svg></button></div></header>
        <div class="scroll" id="scroll"><div class="thread" id="thread"></div></div>
        <form class="composer" id="composer"><div id="comp" class="comp"><button class="add" type="button"></button><textarea id="input"></textarea><div id="wave"></div><button class="send round" type="submit"></button></div></form>
      </main>
      <aside class="today" id="panel"><div id="p-title"></div><button id="sub-back"></button><div id="p-body"></div></aside>
    </div>
    <div id="menu" class="menu"></div>
    <input id="file-in" type="file"><input id="img-in" type="file">
  `;
}

async function withPrototypeEnv(fn) {
  const keys = ['window', 'document', 'localStorage', 'sessionStorage', 'requestAnimationFrame', 'cancelAnimationFrame', 'matchMedia', 'MutationObserver', 'IntersectionObserver', 'ResizeObserver', 'innerWidth', 'innerHeight', 'addEventListener', 'removeEventListener', 'CSS'];
  const saved = new Map(keys.map(k => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
  const env = createDomEnvironment('zh-CN');
  const winStub = {
    innerWidth: 1280,
    innerHeight: 800,
    localStorage: env.localStorage,
    sessionStorage: env.localStorage,
    addEventListener: () => {},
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
      CSS: { escape: s => s },
    });
    setupShell(env);
    await fn(env);
  } finally {
    for (const [k, d] of saved) d ? Object.defineProperty(globalThis, k, d) : delete globalThis[k];
  }
}

test('UX02 Calm Interaction: toast deduplicates identical messages within 2500ms cooldown, preserves role=status & aria-live=polite, and never steals focus', async () => {
  const { mountPrototype } = await import('../web/shell/prototype.js');
  const mainSrc = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/main.js'), 'utf8');
  assert.match(mainSrc, /TOAST_COOLDOWN_MS\s*=\s*2500/);
  assert.match(mainSrc, /setAttribute\('aria-live',\s*'polite'\)/);

  const realNow = Date.now;
  let clock = 10_000;
  Date.now = () => clock;
  try {
    await withPrototypeEnv(async env => {
      const api = mountPrototype({
        fixture: false,
        auth: { principal: 'user-1', profile: 'default' },
        ui: { toast: () => {} },
        route: async () => false,
        routeSync: () => false,
        emit: () => {},
        on: () => () => {},
      });
      try {
        const input = env.document.getElementById('input');
        input.focus();
        assert.equal(env.document.activeElement, input);

        // First toast displays and sets calm live-region attributes without stealing focus
        api.call('toast', '同步失败，请稍后重试');
        const toastEl = env.document.getElementById('toast');
        assert.ok(toastEl);
        assert.equal(toastEl.getAttribute('role'), 'status');
        assert.equal(toastEl.getAttribute('aria-live'), 'polite');
        assert.equal(toastEl.textContent, '同步失败，请稍后重试');
        assert.equal(env.document.activeElement, input, 'toast must never steal focus');

        let textMutations = 0;
        const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(toastEl), 'textContent');
        Object.defineProperty(toastEl, 'textContent', {
          get() { return desc.get.call(this); },
          set(v) { textMutations++; desc.set.call(this, v); },
        });

        // Duplicate while visible (< 1600ms) is suppressed
        clock += 1200;
        api.call('toast', '同步失败，请稍后重试');
        assert.equal(textMutations, 0, 'Duplicate toast while visible must not re-announce');

        // Different message bypasses cooldown immediately
        api.call('toast', '新的提示消息');
        assert.equal(textMutations, 1);
        assert.equal(toastEl.textContent, '新的提示消息');

        // Same message after 1600ms hide window is allowed again
        clock += 1700;
        api.call('toast', '新的提示消息');
        assert.equal(textMutations, 2);
        assert.equal(env.document.activeElement, input);
      } finally {
        api.dispose();
      }
    });
  } finally {
    Date.now = realNow;
  }
});

test('UX03 Continuity: go() preserves per-view draft & scrollTop across cross-window/tab switches and clears on submit', async () => {
  const { mountPrototype } = await import('../web/shell/prototype.js');

  for (const fixture of [false, true]) {
    await withPrototypeEnv(async env => {
      const api = mountPrototype({
        fixture,
        auth: { principal: 'user-1', profile: 'default' },
        ui: { toast: () => {} },
        dispatch: async () => null,
        route: async () => false,
        routeSync: action => {
          if (fixture && action === 'chat:send') {
            env.document.getElementById('input').value = '';
            return true;
          }
          return false;
        },
        emit: () => {},
        on: () => () => {},
      });
      try {
        const input = env.document.getElementById('input');
        const scroller = env.document.getElementById('scroll');
        const comp = env.document.getElementById('comp');

        // Start in 'mimi': write unfinished draft and scroll
        input.value = '未完成的秘秘草稿';
        scroller.scrollTop = 240;

        // Switch to 'c0': draft clears cleanly for the new view
        api.call('go', 'c0');
        assert.equal(api.get('view'), 'c0');
        assert.equal(input.value, '');
        assert.equal(comp.classList.contains('has-text'), false);

        // Write a different draft and scroll in 'c0'
        input.value = '总控任务说明草稿';
        scroller.scrollTop = 135;

        // Switch back to 'mimi': draft + scroll anchor restore seamlessly
        api.call('go', 'mimi');
        assert.equal(api.get('view'), 'mimi');
        assert.equal(input.value, '未完成的秘秘草稿');
        assert.equal(scroller.scrollTop, 240);
        assert.equal(comp.classList.contains('has-text'), true);

        // Switch back to 'c0': c0 draft + scroll anchor also intact
        api.call('go', 'c0');
        assert.equal(input.value, '总控任务说明草稿');
        assert.equal(scroller.scrollTop, 135);

        // Submit clears draft so returning to 'c0' later does not resurrect sent text
        env.document.getElementById('composer').requestSubmit();
        api.call('go', 'mimi');
        api.call('go', 'c0');
        assert.equal(input.value, '');
      } finally {
        api.dispose();
      }
    });
  }
});

test('UX02/UX03/L7 Overview progressive disclosure <details> persists open state across language toggle without engineering jargon', () => {
  const env = createDomEnvironment('zh-CN');
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = env.document;
  globalThis.localStorage = env.localStorage;

  try {
    env.localStorage.setItem('mimi.overview.dismissed', '1');
    const root = env.document.createElement('div');
    root.id = 'app';
    env.body.append(root);

    const overview = mountOverview(root);
    try {
      const dialog = env.document.getElementById('mimi-overview');
      const details = dialog.querySelector('details');
      assert.ok(details, 'Overview includes progressive disclosure <details>');
      assert.equal(details.open, false, 'Details start collapsed by default');
      assert.equal(dialog.innerHTML.includes('技术视图'), false);
      assert.equal(dialog.innerHTML.includes('AssistHub Core'), false);

      details.open = true;
      dialog.querySelector('#overview-language').onclick();
      assert.equal(env.documentElement.lang, 'en');
      assert.equal(dialog.querySelector('details')?.open, true, '<details> open state survives language toggle');

      dialog.querySelector('#overview-language').onclick();
      assert.equal(env.documentElement.lang, 'zh-CN');
      assert.equal(dialog.querySelector('details')?.open, true, '<details> open state survives toggle back to zh');
    } finally {
      overview.dispose();
    }
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});

test('UX04 Ergonomics & Accessibility CSS enforces 44px touch targets, 28px desktop icon targets, focus-visible rings, safe-area inset, capsule containment & Dynamic Type', () => {
  const css = fs.readFileSync(path.join(FRONTEND_DIR, 'web/styles/mimi-rebuild.css'), 'utf8');

  const mobile1024Block = css.slice(css.lastIndexOf('@media (max-width: 1024px)'));
  assert.match(mobile1024Block, /min-width:\s*44px/);
  assert.match(mobile1024Block, /min-height:\s*44px/);
  for (const sel of ['.ic', '.bar button', '.send', '.roster-foot .rs-foot-gear', '.rs-agents-add']) {
    assert.ok(mobile1024Block.includes(sel), `Mobile <=1024px touch target covers ${sel}`);
  }
  assert.match(mobile1024Block, /\.composer[\s\S]*env\(safe-area-inset-bottom/);

  assert.match(css, /@media\s*\(min-width:\s*1025px\)[\s\S]*?min-width:\s*28px;[\s\S]*?min-height:\s*28px;/);
  assert.match(css, /:focus-visible[\s\S]*?outline:\s*2px solid var\(--focus-ring\);[\s\S]*?outline-offset:\s*2px;/);
  assert.match(css, /\.roster-foot,\s*\.roster-foot \.mebtn,\s*\.roster-foot \.rs-foot-gear,\s*\.rs-layer-agents[\s\S]*?max-width:\s*100%/);
  assert.match(css, /\.roster-foot\s*\{[\s\S]*?border:\s*none/);
  assert.match(css, /line-height:\s*1\.35/);
});

test('RC06/UX05 GenUI payment validation fails closed without verifySignature or secretKey while allowing static schema lint only with explicit flag', () => {
  const secretKey = 'test-hmac-secret-key';
  const signedBlocks = [
    signCommercePayload({
      type: 'CheckoutSummary',
      order_ref: 'ord-1',
      merchant_name: 'KeyShop',
      amount_minor: 1200,
      currency: 'USD',
    }, secretKey),
    signCommercePayload({
      type: 'UserTakeoverGate',
      order_ref: 'ord-1',
      merchant_name: 'KeyShop',
      amount_minor: 1200,
      currency: 'USD',
      takeover_nonce: 'nonce-1',
    }, secretKey),
    signCommercePayload({
      type: 'PaymentReceipt',
      receipt_id: 'rcpt-1',
      order_ref: 'ord-1',
      effect_id: 'eff-1',
      provider: 'stripe',
      amount_minor: 1200,
      currency: 'USD',
      provider_status: 'succeeded',
    }, secretKey),
    signCommercePayload({
      type: 'PriceChangeAlert',
      order_ref: 'ord-1',
      currency: 'USD',
      previous_amount_minor: 1200,
      current_amount_minor: 1500,
    }, secretKey),
    signCommercePayload({
      type: 'PaymentUnknownReconcile',
      order_ref: 'ord-1',
      effect_id: 'eff-1',
      idempotency_key: 'idem-1',
      amount_minor: 1200,
      currency: 'USD',
    }, secretKey),
  ];

  for (const block of signedBlocks) {
    // 1. validateCommercePaymentBlock without verifier/secretKey MUST fail closed
    const missingVerifier = validateCommercePaymentBlock(block);
    assert.equal(missingVerifier.valid, false, `${block.type} must fail closed without verifier`);
    assert.ok(missingVerifier.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));

    // 2. renderCommercePaymentBlock MUST fail closed even if caller passes allowStaticSchemaOnly: true
    const renderedNoVerifier = renderCommercePaymentBlock(block, { allowStaticSchemaOnly: true });
    assert.equal(renderedNoVerifier.valid, false, `${block.type} render must never bypass signature verification`);
    assert.equal(renderedNoVerifier.actions_enabled, false);
    assert.deepEqual(renderedNoVerifier.blocks, []);
    assert.ok(renderedNoVerifier.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));

    // 3. compileBlock without verifier MUST also fail closed
    const compiledNoVerifier = compileBlock({
      kind: 'commerce_payment',
      commerce_block: block,
      status: 'complete',
      native_identity: 'verified',
      message_id: 'm1',
    });
    assert.equal(compiledNoVerifier.valid, false);
    assert.equal(compiledNoVerifier.actions_enabled, false);
    assert.ok(compiledNoVerifier.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));

    // 4b. Security regression (Opus 5.5 P0-1): block carrying its own untrusted secret_key/secretKey MUST fail closed!
    const selfSignedGate = signCommercePayload({
      type: 'UserTakeoverGate',
      order_ref: 'ord-smuggled-1',
      amount_minor: 9900,
      currency: 'CNY',
      takeover_nonce: 'nonce-evil',
      host_signature: 'placeholder',
    }, 'attacker-key');
    const compiledSmuggled = compileBlock({
      kind: 'commerce_payment',
      commerce_block: { ...selfSignedGate, secret_key: 'attacker-key', secretKey: 'attacker-key' },
      secret_key: 'attacker-key',
      secretKey: 'attacker-key',
      status: 'complete',
      native_identity: 'verified',
      message_id: 'm-evil',
    });
    assert.equal(compiledSmuggled.valid, false, 'Smuggled secret_key inside block must fail closed');
    assert.equal(compiledSmuggled.actions_enabled, false);
    assert.ok(compiledSmuggled.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));

    // 4. Static schema lint only passes when explicitly requested on validateCommercePaymentBlock
    const staticLint = validateCommercePaymentBlock(block, { allowStaticSchemaOnly: true });
    assert.equal(staticLint.valid, true, staticLint.diagnostics.join('; '));

    // 5. Real verifier succeeds, but a valid takeover block is not a mounted handoff.
    const realPass = renderCommercePaymentBlock(block, { secretKey });
    assert.equal(realPass.valid, true, realPass.diagnostics.join('; '));
    assert.equal(realPass.actions_enabled, block.type !== 'UserTakeoverGate');
  }

  // validate.mjs CLI fails closed without secret_key unless allow_static_schema_only: true
  const script = path.join(FRONTEND_DIR, 'web/shared/genui/validate.mjs');
  const cliFailClosed = spawnSync(process.execPath, [script], {
    input: JSON.stringify({ operation: 'validate_commerce', commerce_block: signedBlocks[2] }),
    encoding: 'utf8',
  });
  assert.equal(cliFailClosed.status, 0);
  const parsedFail = JSON.parse(cliFailClosed.stdout);
  assert.equal(parsedFail.valid, false);
  assert.ok(parsedFail.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));

  const cliStatic = spawnSync(process.execPath, [script], {
    input: JSON.stringify({ operation: 'validate_commerce', commerce_block: signedBlocks[2], allow_static_schema_only: true }),
    encoding: 'utf8',
  });
  assert.equal(cliStatic.status, 0);
  assert.equal(JSON.parse(cliStatic.stdout).valid, true);
});
