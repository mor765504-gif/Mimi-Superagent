import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  ALLOWED_COMMERCIAL_SURFACES,
  CLOUD_REFERRAL_DISCLOSURE,
  DENIED_COMMERCIAL_SURFACES,
  OFFICIAL_T0_DISCLOSURE,
  bindCommercialActions,
  createCommercialState,
  isCommercialSurfaceAllowed,
  mountFirstRunOnboarding,
  refreshCommercialState,
  renderCommercialSettingsHTML,
  renderFirstRunServicePicker,
} from '../web/features/commercial/feature.js';
import { mountPluginAppContainer } from '../web/features/plugin_apps/app-container.js';
import {
  AUTH_STATES,
  DOMESTIC_PROVIDERS,
  INTERNATIONAL_PROVIDERS,
  bindAuthActions,
  createAuthState,
  renderAuthPanelHTML,
} from '../web/features/account_auth/feature.js';
import {
  OTA_CHANNELS,
  OTA_STATES,
  bindOtaActions,
  createOtaState,
  renderOtaPanelHTML,
} from '../web/features/ota/feature.js';
import preferencesFeature from '../web/features/preferences/feature.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function createDomEnv({ lang = 'zh-CN', platform = 'desktop', channel = 'beta', reducedMotion = false } = {}) {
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
      this.checked = false;
      this.disabled = false;
      this.open = false;
      this.inert = false;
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
    get attributes() { return [...this._attrs.entries()].map(([name, value]) => ({ name, value })); }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      if (k === 'open') this.open = true;
      if (k === 'checked') this.checked = true;
      if (k === 'disabled') this.disabled = true;
      if (k === 'value') this.value = String(v);
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      if (k === 'open') this.open = false;
      if (k === 'checked') this.checked = false;
      if (k === 'disabled') this.disabled = false;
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
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this._textContent = '';
      this.children = [];
      parseChildrenInto(this, this._innerHTML);
    }
    get innerHTML() { return this._innerHTML; }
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
      if (!selfClosing) stack.push(el);
    }
  }

  const document = new EventTarget();
  const documentElement = new FakeNode('html');
  documentElement.lang = lang;
  documentElement.dataset.platform = platform;
  documentElement.dataset.channel = channel;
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

  const storage = new Map();
  const localStorage = {
    getItem: k => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: k => storage.delete(k),
  };
  document.defaultView = {
    __mimiHost: { platform, channel },
    localStorage,
    matchMedia: q => ({
      matches: q.includes('reduced-motion') ? reducedMotion : false,
      addEventListener() {},
      removeEventListener() {},
    }),
    MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } },
    setTimeout,
    clearTimeout,
  };

  const dispatchClick = el => {
    const ev = new Event('click', { bubbles: true });
    Object.defineProperty(ev, 'target', { value: el });
    let cur = el;
    while (cur) {
      cur.dispatchEvent(ev);
      cur = cur.parentElement;
    }
    document.dispatchEvent(ev);
  };

  const dispatchChange = el => {
    const ev = new Event('change', { bubbles: true });
    Object.defineProperty(ev, 'target', { value: el });
    let cur = el;
    while (cur) {
      cur.dispatchEvent(ev);
      cur = cur.parentElement;
    }
    document.dispatchEvent(ev);
  };

  const dispatchSubmit = form => {
    const ev = new Event('submit', { bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'target', { value: form });
    let cur = form;
    while (cur) {
      cur.dispatchEvent(ev);
      cur = cur.parentElement;
    }
    document.dispatchEvent(ev);
  };

  return { document, body, documentElement, localStorage, dispatchClick, dispatchChange, dispatchSubmit };
}

test('BZ02 First-run natural service picker: Official T0 / BYOK / Self-hosted, host env, skippable steps, zero invite code, zero eager traffic', async () => {
  const env = createDomEnv();
  const httpCalls = [];
  const emitted = [];
  const ctx = {
    root: env.body,
    http: async (url, opts) => {
      httpCalls.push({ url, opts });
      return {
        active_route: opts?.body,
      };
    },
    emit: (name, detail) => emitted.push({ name, detail }),
  };

  const app = env.document.createElement('div');
  app.id = 'app';
  env.body.append(app);
  ctx.root = app;

  const pickerHandle = mountFirstRunOnboarding(ctx, { root: app });
  assert.equal(httpCalls.length, 0, 'mountFirstRunOnboarding must make zero eager network requests');

  pickerHandle.open();
  const dialog = env.document.getElementById('mimi-first-run-picker');
  assert.ok(dialog && dialog.open);
  assert.equal(app.inert, true);

  const html = dialog.querySelector('[data-first-run-body]').innerHTML;
  assert.match(html, /使用秘秘官方服务/);
  assert.match(html, /使用自己的模型/);
  assert.match(html, /连接自部署秘秘/);
  assert.match(html, /本机/);
  assert.match(html, /远程/);
  assert.match(html, /跳过导入已有配置/);
  assert.match(html, /跳过 MCP 工具配置/);
  assert.match(html, /跳过记忆初始化/);
  assert.equal(html.includes('邀请码') && !html.includes('无需邀请码') && !html.includes('免邀请码'), false);
  assert.equal(/AssistHub Core|EgoLite|UnifiedPluginGateway/i.test(html), false);

  // Skip optional steps and select local BYOK without invite code
  env.dispatchClick(dialog.querySelector('[data-picker-act="skip-all"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(httpCalls.length, 1);
  assert.equal(httpCalls[0].url, '/api/features/commercial/onboarding');
  assert.equal(httpCalls[0].opts.body.service_mode, 'byok');
  assert.equal(httpCalls[0].opts.body.skip_optional_imports, true);
  assert.equal(httpCalls[0].opts.body.skip_mcp, true);
  assert.equal(httpCalls[0].opts.body.skip_memory, true);
  assert.equal(emitted.some(e => e.name === 'commercial:onboarding-selected'), true);

  // Official T0 requires explicit user confirmation gate
  env.dispatchClick(dialog.querySelector('[data-picker-act="mode"][data-value="official_t0"]'));
  env.dispatchClick(dialog.querySelector('[data-picker-act="submit"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(dialog.querySelector('[data-picker-error]'), 'Official T0 without checkbox confirmation is rejected');
  assert.equal(httpCalls.length, 1);

  const confirmBox = dialog.querySelector('[data-picker-input="official-confirm"]');
  confirmBox.checked = true;
  env.dispatchChange(confirmBox);
  env.dispatchClick(dialog.querySelector('[data-picker-act="submit"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(httpCalls.length, 2);
  assert.equal(httpCalls[1].opts.body.service_mode, 'official_t0');
  assert.equal(httpCalls[1].opts.body.explicit_user_confirmation, true);

  // Pure mode suppresses Official T0 promo in picker while preserving BYOK & self-hosted and existing T0 route
  const pureState = createCommercialState({
    purePlugin: { installed: true, enabled: true },
    activeRoute: { service_mode: 'official_t0', host_mode: 'local' },
  });
  const purePickerHtml = renderFirstRunServicePicker(pureState, { doc: env.document });
  assert.match(purePickerHtml, /data-picker-promo-suppressed="true"/);
  assert.match(purePickerHtml, /使用自己的模型/);
  assert.match(purePickerHtml, /连接自部署秘秘/);
  assert.match(purePickerHtml, /已充值余额保持不变/);

  pickerHandle.close();
  assert.equal(app.inert, false);
  pickerHandle.dispose();
});

test('BZ03/BZ04/BZ06/BZ13 Commercial settings: surface enforcement, CNY tariff/buckets/separation, Pure mode preservation, Tencent WAIT_REFERRAL & neutral alternatives', async () => {
  const env = createDomEnv();
  const container = env.document.createElement('div');
  env.body.append(container);

  // Strict surface enforcement: never render commercial promos on chat / research / genui / task_result
  for (const denied of DENIED_COMMERCIAL_SURFACES) {
    assert.equal(isCommercialSurfaceAllowed(denied), false);
    assert.equal(renderCommercialSettingsHTML(createCommercialState(), { doc: env.document, surface: denied }), '');
    assert.equal(renderFirstRunServicePicker(createCommercialState(), { doc: env.document, surface: denied }), '');
  }
  for (const allowed of ALLOWED_COMMERCIAL_SURFACES) {
    assert.equal(isCommercialSurfaceAllowed(allowed), true);
  }

  const state = createCommercialState({
    activeRoute: { service_mode: 'official_t0', host_mode: 'local' },
    usage: {
      currency: 'CNY',
      tariff: { version: 'v1', model: 'deepseek-flash', use_official_cny_defaults: true },
      hosted_balance: { billing_mode: 'hosted', status: 'available', currency: 'CNY', paid_balance_fen: 1000, promo_balance_fen: 500 },
      pending_settlement: { currency: 'CNY', pending_settlement_fen: 35, count: 1 },
      items: [
        { provider: 'deepseek', billing_mode: 'official_t0', currency: 'CNY', cost_fen: 15, cost_status: 'confirmed' },
        { provider: 'openai', billing_mode: 'byok', currency: 'CNY', cost_fen: 42, cost_status: 'confirmed' },
      ],
    },
    invoices: [{ invoice_id: 'inv-001', status: 'issued', amount_fen: 1000, currency: 'CNY' }],
    referral: { status: 'WAIT_REFERRAL', cps_active: false, referral_url: null, disclosure: CLOUD_REFERRAL_DISCLOSURE },
  });

  const render = () => {
    container.innerHTML = renderCommercialSettingsHTML(state, { doc: env.document, surface: 'model_settings_balance' });
  };
  render();

  const html = container.innerHTML;
  assert.ok(html.includes(OFFICIAL_T0_DISCLOSURE));
  assert.ok(html.includes(CLOUD_REFERRAL_DISCLOSURE));
  assert.match(html, /¥0\.05.*¥2\.50.*¥10\.00/);
  assert.match(html, /首充.*¥10/);
  assert.equal(container.querySelector('[data-comm-paid]').textContent, '¥10.00');
  assert.equal(container.querySelector('[data-comm-promo]').textContent, '¥5.00');
  assert.equal(container.querySelector('[data-comm-pending]').textContent, '¥0.35 (1)');
  assert.equal(container.querySelector('[data-comm-t0-spend]').textContent, '¥0.15');
  assert.equal(container.querySelector('[data-comm-byok-spend]').textContent, '¥0.42');
  assert.ok(html.includes('inv-001'));
  assert.ok(container.querySelector('[data-cloud-referral-wait="WAIT_REFERRAL"]'));
  assert.ok(container.querySelector('[data-neutral-cloud-alternatives]'));
  assert.match(html, /腾讯云官方选购入口（无返佣直连）/);
  assert.match(html, /BYO Mac/);
  assert.match(html, /BYO Server/);

  const calls = [];
  const ctx = {
    root: env.body,
    http: async (url, opts) => {
      calls.push({ url, opts });
      if (url === '/api/features/commercial/redeem') {
        return {
          usage: {
            ...state.usage,
            hosted_balance: { billing_mode: 'hosted', status: 'available', currency: 'CNY', paid_balance_fen: 1000, promo_balance_fen: 1500 },
          },
        };
      }
      if (url === '/api/features/commercial/orders') {
        return { status: 'WAIT_COMMERCIAL' };
      }
      if (url === '/api/features/commercial/pure' && opts?.body?.action === 'enable') {
        return {
          pure: { enabled: true, installed: true },
          preserved: { balance: { currency: 'CNY', paid_balance_micro: 10_000_000, promo_credit_micro: 15_000_000 }, active_route: { service_mode: 'official_t0', host_mode: 'local' } },
        };
      }
      if (url === '/api/features/commercial/pure' && opts?.body?.action === 'set_commercial_recommendations') {
        return {
          pure: { enabled: false, installed: true },
          effective_flags: { official_t0: true, cloud_referral: true, commercial_recommendations: opts.body.enabled },
        };
      }
      return {};
    },
    emit() {},
  };

  const binding = bindCommercialActions(container, ctx, state, render);

  // Redeem code
  const redeemInput = container.querySelector('[data-comm-input="redeem-code"]');
  redeemInput.value = 'MIMI-GIFT-10';
  env.dispatchSubmit(container.querySelector('[data-comm-form="redeem"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(container.querySelector('[data-comm-promo]').textContent, '¥15.00');

  // Top-up WAIT_COMMERCIAL honest state
  env.dispatchClick(container.querySelector('[data-comm-act="topup"][data-amount-fen="1000"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.match(container.querySelector('[data-comm-topup-status]').textContent, /WAIT_COMMERCIAL/);

  // Enable Mimi Pure: hides promos, preserves balance, invoices, and active Official T0 route
  env.dispatchClick(container.querySelector('[data-comm-act="pure-enable"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-commercial-promo-suppressed="true"]'));
  assert.ok(container.querySelector('[data-cloud-referral-suppressed="true"]'));
  assert.equal(container.querySelector('[data-comm-paid]').textContent, '¥10.00');
  assert.equal(state.activeRoute.service_mode, 'official_t0');
  assert.ok(container.querySelector('[data-neutral-cloud-alternatives]'));

  // Direct core toggle restores commercial recommendations without removing balances
  env.dispatchClick(container.querySelector('[data-comm-act="toggle-commercial"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-commercial-promo-banner]'));
  binding.dispose();
});

test('A05 Account & Auth UI: domestic/international switcher, Apple, WeChat capability labels, all states, unlink, device revoke, logout & deletion disclosure', async () => {
  const env = createDomEnv();
  const container = env.document.createElement('div');
  env.body.append(container);

  assert.deepEqual(DOMESTIC_PROVIDERS.map(p => p.id), ['qq', 'wechat_web_qr', 'wechat_in_app', 'wechat_mobile_sdk']);
  assert.deepEqual(INTERNATIONAL_PROVIDERS.map(p => p.id), ['google', 'apple']);
  for (const st of ['idle', 'loading', 'qr', 'redirect', 'callback_success', 'denied', 'retry', 'cancel', 'offline', 'session_expired']) {
    assert.ok(AUTH_STATES.includes(st));
  }

  const state = createAuthState();
  const render = () => {
    container.innerHTML = renderAuthPanelHTML(state, { doc: env.document });
  };
  render();

  // Domestic providers visible by default
  assert.ok(container.querySelector('[data-provider="qq"]'));
  assert.ok(container.querySelector('[data-provider="wechat_web_qr"]'));
  assert.ok(container.querySelector('[data-provider="wechat_in_app"]'));
  assert.ok(container.querySelector('[data-provider="wechat_mobile_sdk"]'));
  assert.ok(container.querySelector('[data-auth-passkey-box]'));
  assert.match(container.innerHTML, /min-height:44px/);

  let mode = 'qr';
  const ctx = {
    root: env.body,
    http: async (url, opts) => {
      if (url === '/api/features/auth/start') {
        if (mode === 'denied') throw Object.assign(new Error('denied'), { code: 'ACCESS_DENIED' });
        if (mode === 'offline') throw Object.assign(new Error('net'), { code: 'NETWORK_ERROR' });
        return { flow: 'qr', state: 'st-1', qr_url: 'https://login.example/qr/tx-1' };
      }
      if (url === '/api/features/auth/callback') {
        return {
          authenticated: true,
          account: { account_id: 'acct-99', display_name: 'Alice' },
          linked_identities: [
            { identity_id: 'id-1', provider_id: 'wechat_web_qr', display_label: 'WeChat' },
            { identity_id: 'id-2', provider_id: 'google', display_label: 'alice@example.com' },
          ],
          devices: [
            { device_id: 'dev-1', device_name: 'MacBook Pro', platform: 'macos', current: true },
            { device_id: 'dev-2', device_name: 'iPhone', platform: 'ios', current: false },
          ],
        };
      }
      if (url === '/api/features/auth/unlink') {
        return { identities: [{ identity_id: 'id-1', provider_id: 'wechat_web_qr', display_label: 'WeChat' }] };
      }
      if (url === '/api/features/auth/devices/revoke') {
        return { devices: [{ device_id: 'dev-1', device_name: 'MacBook Pro', platform: 'macos', current: true }] };
      }
      if (url === '/api/features/auth/delete') {
        throw Object.assign(new Error('Pending settlement'), {
          code: 'ACCOUNT_DELETION_BLOCKED',
          details: { pending_obligations: ['pending_billing_settlement'] },
        });
      }
      if (url === '/api/features/auth/logout') {
        return { ok: true };
      }
      return {};
    },
    emit() {},
  };

  const binding = bindAuthActions(container, ctx, state, render);

  // Switch to international region -> shows Google & Sign in with Apple
  env.dispatchClick(container.querySelector('[data-auth-act="region"][data-value="international"]'));
  assert.ok(container.querySelector('[data-provider="google"]'));
  assert.ok(container.querySelector('[data-provider="apple"]'));

  // Switch back to domestic -> WeChat QR flow -> callback success
  env.dispatchClick(container.querySelector('[data-auth-act="region"][data-value="domestic"]'));
  env.dispatchClick(container.querySelector('[data-provider="wechat_web_qr"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-auth-state="qr"]'));

  env.dispatchClick(container.querySelector('[data-auth-act="check-callback"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-auth-state="callback_success"]'));
  assert.ok(container.querySelector('[data-auth-linked-identities]'));
  assert.ok(container.querySelector('[data-auth-devices]'));

  // Unlink identity & revoke device
  env.dispatchClick(container.querySelector('[data-auth-act="unlink-identity"][data-identity-id="id-2"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(state.linkedIdentities.length, 1);

  env.dispatchClick(container.querySelector('[data-auth-act="revoke-device"][data-device-id="dev-2"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(state.devices.length, 1);

  // Account deletion shows pending-obligation disclosure and handles blocked obligations
  env.dispatchClick(container.querySelector('[data-auth-act="delete-account-prompt"]'));
  assert.ok(container.querySelector('[data-auth-delete-dialog]'));
  const delCheck = container.querySelector('[data-auth-input="delete-confirm"]');
  delCheck.checked = true;
  env.dispatchChange(delCheck);
  env.dispatchClick(container.querySelector('[data-auth-act="delete-account-confirm"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-auth-pending-obligations]'));

  // Logout & test denied / cancel / offline / session_expired rendering
  env.dispatchClick(container.querySelector('[data-auth-act="logout"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(state.authenticated, false);

  mode = 'denied';
  env.dispatchClick(container.querySelector('[data-provider="qq"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-auth-state="denied"]'));

  mode = 'offline';
  env.dispatchClick(container.querySelector('[data-provider="qq"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-auth-state="offline"]'));

  for (const st of ['loading', 'redirect', 'retry', 'cancel', 'session_expired']) {
    const stHtml = renderAuthPanelHTML(createAuthState({ status: st }), { doc: env.document });
    assert.ok(stHtml.includes(`data-auth-state="${st}"`), `Renders ${st} state`);
  }
  binding.dispose();
});

test('U05 OTA UI: channels, auto_update, real download progress, rollback, offline, Reduce Motion & iOS APP_STORE_TESTFLIGHT_MANAGED', async () => {
  const env = createDomEnv({ reducedMotion: true });
  const container = env.document.createElement('div');
  env.body.append(container);

  assert.deepEqual(OTA_CHANNELS, ['internal', 'alpha', 'stable']);
  for (const st of ['up_to_date', 'checking', 'available', 'downloading', 'staged', 'verifying', 'restarting', 'rollback', 'failed', 'offline', 'APP_STORE_TESTFLIGHT_MANAGED']) {
    assert.ok(OTA_STATES.includes(st));
  }

  const state = createOtaState({ current_version: '1.8.0', rollback_version: '1.7.9' });
  const render = () => {
    container.innerHTML = renderOtaPanelHTML(state, { doc: env.document });
  };
  render();

  assert.equal(container.querySelector('[data-ota-panel]').getAttribute('data-reduced-motion'), 'true');
  assert.equal(container.querySelector('[data-ota-current-version]').textContent, '1.8.0');

  // Downloading with real byte progress vs unknown byte total
  const dlReal = renderOtaPanelHTML(createOtaState({ status: 'downloading', bytes_downloaded: 500, total_bytes: 1000 }), { doc: env.document });
  assert.match(dlReal, /50% \(500 \/ 1000 B\)/);
  assert.match(dlReal, /transition:none/);

  const dlUnknown = renderOtaPanelHTML(createOtaState({ status: 'downloading', bytes_downloaded: null, total_bytes: null }), { doc: env.document });
  assert.equal(/%/.test(dlUnknown), false, 'Never synthesizes fake progress percentage');

  // Interactive check -> available -> download -> staged -> rollback
  const ctx = {
    root: env.body,
    http: async (url, opts) => {
      if (url === '/api/features/ota/config') return opts.body;
      if (url === '/api/features/ota/check') return { update_available: true, candidate: { version: '1.8.1' }, release_notes: 'Security & stability fixes' };
      if (url === '/api/features/ota/install') return { status: 'staged', available_version: '1.8.1', bytes_downloaded: 2048, total_bytes: 2048 };
      if (url === '/api/features/ota/rollback') return { status: 'rolled_back', active_version: '1.7.9' };
      return {};
    },
  };
  const binding = bindOtaActions(container, ctx, state, render);

  env.dispatchClick(container.querySelector('[data-ota-act="set-channel"][data-value="alpha"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(state.channel, 'alpha');

  env.dispatchClick(container.querySelector('[data-ota-act="toggle-auto-update"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(state.auto_update, false);

  env.dispatchClick(container.querySelector('[data-ota-act="check"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-ota-status="available"]'));

  env.dispatchClick(container.querySelector('[data-ota-act="download"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-ota-status="staged"]'));

  env.dispatchClick(container.querySelector('[data-ota-act="rollback"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.ok(container.querySelector('[data-ota-status="rollback"]'));
  binding.dispose();

  // iOS App Store / TestFlight guard disables self-OTA controls
  const iosEnv = createDomEnv({ platform: 'ios', channel: 'appstore' });
  const iosHtml = renderOtaPanelHTML(createOtaState({ platform: 'ios' }), { doc: iosEnv.document });
  assert.match(iosHtml, /APP_STORE_TESTFLIGHT_MANAGED/);
  assert.equal(iosHtml.includes('data-ota-act="download"'), false);
  assert.equal(iosHtml.includes('data-ota-act="install"'), false);
});

test('Preferences & Shell wiring: zero eager startup requests for auth/commercial/ota, lazy load when hostFeatures enabled, and safe 404 fallback', async () => {
  const env = createDomEnv();
  const app = env.document.createElement('div');
  app.id = 'app';
  const pBody = env.document.createElement('div');
  pBody.id = 'p-body';
  const prefBtn = env.document.createElement('button');
  prefBtn.setAttribute('data-act', 'pref');
  pBody.append(prefBtn);
  app.append(pBody);
  env.body.append(app);

  const listeners = new Map();
  const requestedUrls = [];
  const values = {
    FONT: 'sys',
    FONTS: [{ id: 'sys' }],
    PREFS: [{ id: 'p1', on: false }, { id: 'p2', on: false }, { id: 'p3', on: false }],
    panelSub: 'settings',
  };

  const ctx = {
    root: app,
    auth: { authenticated: true, principal: 'u-1', profile: { display_name: 'Tester' } },
    hostFeatures: ['commercial', 'account_auth', 'ota'],
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: () => {},
    },
    http: async url => {
      requestedUrls.push(url);
      if (url === '/api/features/preferences') {
        return { version: 1, consumers: {}, values: { off_peak_browsing_enabled: true, auto_collect_follow_enabled: false, proactive_suggestions_enabled: false } };
      }
      if (url.startsWith('/api/features/commercial/overview')) {
        return { balance: { currency: 'CNY', paid_balance_micro: 20_000_000, promo_credit_micro: 0 } };
      }
      if (url.startsWith('/api/features/auth/providers')) {
        return { region: 'domestic', providers: [], readiness: {} };
      }
      if (url === '/api/features/auth/session') {
        return { authenticated: true, account: { account_id: 'acct-1', display_name: 'Tester' } };
      }
      if (url === '/api/features/ota/status') {
        return { current_version: '1.8.0', channel: 'alpha', status: 'up_to_date' };
      }
      throw Object.assign(new Error('Not found'), { status: 404 });
    },
    ui: { toast() {} },
    on: (name, fn) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit: (name, detail) => {
      for (const fn of listeners.get(name) || []) fn(detail);
    },
  };

  const stop = await preferencesFeature.mount(ctx);
  try {
    // Zero eager auth/commercial/ota fetches during mount()
    assert.deepEqual(requestedUrls, ['/api/features/preferences']);
    assert.ok(pBody.querySelector('[data-v18-auth-section]'));
    assert.ok(pBody.querySelector('[data-v18-commercial-section]'));
    assert.ok(pBody.querySelector('[data-v18-ota-section]'));

    // Opening settings panel triggers on-demand loads when hostFeatures mounts them
    ctx.emit('shell:render-panel', { panelSub: 'settings' });
    await new Promise(r => setTimeout(r, 10));
    assert.ok(requestedUrls.some(u => u.startsWith('/api/features/auth/providers')));
    assert.ok(requestedUrls.includes('/api/features/auth/session'));
    assert.ok(requestedUrls.some(u => u.startsWith('/api/features/commercial/overview')));
    assert.ok(requestedUrls.includes('/api/features/ota/status'));
    assert.equal(pBody.querySelector('[data-comm-paid]')?.textContent, '¥20.00');
  } finally {
    stop();
  }

  // Verify shell/main.js wires service picker cleanly without banned strings or eager fetches
  const mainSrc = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/main.js'), 'utf8');
  assert.ok(mainSrc.includes('mountFirstRunOnboarding'));
  assert.ok(mainSrc.includes('data-open-service-picker') || mainSrc.includes('openServicePicker'));
  assert.ok(mainSrc.includes("onboarding:open"));
  assert.equal(/\/api\/features\/(commercial|ota|auth)/.test(mainSrc), false, 'main.js must not eagerly fetch commercial/ota/auth at startup');
});

test('F2 Honesty Regression: commercial onboarding API failure NEVER writes configured:true or status:ready', async () => {
  const failureCases = [
    { label: '503 unavailable (byok)', mode: 'byok', http: async () => { throw Object.assign(new Error('Service Unavailable'), { status: 503 }); } },
    { label: '404 missing route (byok)', mode: 'byok', http: async () => { throw Object.assign(new Error('Not Found'), { status: 404 }); } },
    { label: '501 unimplemented (self_hosted)', mode: 'self_hosted', remote: 'https://mimi.example.com', http: async () => { throw Object.assign(new Error('Not Implemented'), { status: 501 }); } },
    { label: 'NETWORK_ERROR (byok)', mode: 'byok', http: async () => { throw Object.assign(new Error('Offline'), { code: 'NETWORK_ERROR' }); } },
    { label: '500 server error (byok)', mode: 'byok', http: async () => { throw Object.assign(new Error('Internal Error'), { status: 500 }); } },
    { label: 'ok:false payload (byok)', mode: 'byok', http: async () => ({ ok: false, error: { code: 'PERSIST_FAILED', message: 'disk full' } }) },
    { label: 'missing ctx.http (byok)', mode: 'byok', http: undefined },
  ];

  for (const tc of failureCases) {
    const env = createDomEnv();
    const container = env.document.createElement('div');
    env.body.append(container);
    const emitted = [];
    const state = createCommercialState();
    assert.equal(state.activeRoute.configured, false);

    const handle = mountFirstRunOnboarding(
      { root: env.body, http: tc.http, emit: (name, detail) => emitted.push({ name, detail }) },
      container,
    );
    const liveState = handle.getState();
    liveState.picker.service_mode = tc.mode;
    if (tc.remote) liveState.picker.remote_endpoint = tc.remote;
    handle.render();

    env.dispatchClick(container.querySelector('[data-picker-act="submit"]'));
    await new Promise(r => setTimeout(r, 0));

    assert.equal(liveState.activeRoute.configured, false, `${tc.label}: configured must remain false`);
    assert.equal(liveState.picker.status, 'error', `${tc.label}: picker status must be error, not ready`);
    assert.equal(liveState.picker.result, null, `${tc.label}: picker result must stay null`);
    assert.ok(liveState.picker.error, `${tc.label}: picker error must be populated`);
    assert.ok(container.querySelector('[data-picker-error]'), `${tc.label}: error banner must render`);
    assert.equal(container.querySelector('[data-picker-ready]'), null, `${tc.label}: ready banner must NOT render`);
    assert.equal(emitted.some(e => e.name === 'commercial:onboarding-selected'), false, `${tc.label}: must not emit onboarding-selected`);
    handle.dispose();
  }

  // Also ensure explicit configured:false from backend is respected (never coerced to true)
  const env = createDomEnv();
  const container = env.document.createElement('div');
  env.body.append(container);
  const emitted = [];
  const handle = mountFirstRunOnboarding(
    {
      root: env.body,
      http: async () => ({ ok: true, state: { active_route: { service_mode: 'byok', configured: false } } }),
      emit: (name, detail) => emitted.push({ name, detail }),
    },
    container,
  );
  env.dispatchClick(container.querySelector('[data-picker-act="submit"]'));
  await new Promise(r => setTimeout(r, 0));
  assert.equal(handle.getState().activeRoute.configured, false);
  assert.notEqual(handle.getState().picker.status, 'ready');
  assert.equal(emitted.some(e => e.name === 'commercial:onboarding-selected'), false);
  handle.dispose();
});

test('WP-TOGGLE-HYGIENE: reload normalization with pure_enabled schema, fail-closed rollback on 503/network/missing http, and app-container revoke warning', async () => {
  // 1. Reload normalization reads real backend { pure: { pure_enabled, installed, effective_flags } } schema
  const env1 = createDomEnv();
  const c1 = env1.document.createElement('div');
  env1.body.append(c1);
  const commState = createCommercialState();
  await refreshCommercialState(
    {
      root: env1.body,
      http: async () => ({
        pure: {
          plugin_id: 'mimi-pure',
          pure_enabled: true,
          installed: true,
          effective_flags: { official_t0: true, cloud_referral: false, commercial_recommendations: false },
        },
        presentation: {
          allowed: true,
          effective_flags: { official_t0: true, cloud_referral: false, commercial_recommendations: false },
        },
      }),
    },
    commState,
  );
  assert.equal(commState.purePlugin.enabled, true);
  assert.equal(commState.purePlugin.installed, true);
  assert.equal(commState.flags.commercial_recommendations, false);
  assert.equal(commState.flags.cloud_referral, false);

  await refreshCommercialState(
    {
      root: env1.body,
      http: async () => ({
        pure: {
          plugin_id: 'mimi-pure',
          pure_enabled: false,
          installed: true,
          effective_flags: { official_t0: true, cloud_referral: true, commercial_recommendations: true },
        },
      }),
    },
    commState,
  );
  assert.equal(commState.purePlugin.enabled, false);
  assert.equal(commState.purePlugin.installed, true);
  assert.equal(commState.flags.commercial_recommendations, true);

  // 2. 503 / network error / missing ctx.http rollback on toggle-commercial & pure-*
  for (const errCase of [
    { label: '503', http: async () => { throw Object.assign(new Error('Unavailable'), { status: 503 }); } },
    { label: 'NETWORK_ERROR', http: async () => { throw Object.assign(new Error('Offline'), { code: 'NETWORK_ERROR' }); } },
    { label: 'missing ctx.http', http: undefined },
  ]) {
    const env = createDomEnv();
    const container = env.document.createElement('div');
    env.body.append(container);
    const st = createCommercialState({
      flags: { official_t0: true, cloud_referral: true, commercial_recommendations: true },
      purePlugin: { installed: false, enabled: false, version: '1.0.0', license: 'MIT' },
    });
    const render = () => {
      container.innerHTML = renderCommercialSettingsHTML(st, { doc: env.document, surface: 'model_settings_balance' });
    };
    render();
    const binding = bindCommercialActions(container, { root: env.body, http: errCase.http }, st, render);

    env.dispatchClick(container.querySelector('[data-comm-act="toggle-commercial"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(st.flags.commercial_recommendations, true, `${errCase.label}: toggle-commercial must preserve true`);
    assert.ok(st.actionError, `${errCase.label}: toggle-commercial must set actionError`);

    env.dispatchClick(container.querySelector('[data-comm-act="pure-install"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(st.purePlugin.installed, false, `${errCase.label}: pure-install must preserve installed=false`);
    assert.ok(st.actionError);

    env.dispatchClick(container.querySelector('[data-comm-act="pure-enable"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(st.purePlugin.enabled, false, `${errCase.label}: pure-enable must preserve enabled=false`);
    assert.equal(st.purePlugin.installed, false, `${errCase.label}: pure-enable must preserve installed=false`);
    assert.equal(st.flags.commercial_recommendations, true);
    assert.ok(st.actionError);

    // Also test pure-disable & pure-uninstall when installed=true, enabled=true
    st.purePlugin.installed = true;
    st.purePlugin.enabled = true;
    render();

    env.dispatchClick(container.querySelector('[data-comm-act="pure-disable"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(st.purePlugin.enabled, true, `${errCase.label}: pure-disable must preserve enabled=true`);
    assert.ok(st.actionError);

    env.dispatchClick(container.querySelector('[data-comm-act="pure-uninstall"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(st.purePlugin.installed, true, `${errCase.label}: pure-uninstall must preserve installed=true`);
    assert.equal(st.purePlugin.enabled, true, `${errCase.label}: pure-uninstall must preserve enabled=true`);
    assert.ok(st.actionError);

    binding.dispose();
  }

  // 3. 503 / network error / missing ctx.http rollback on OTA set-channel & toggle-auto-update
  for (const errCase of [
    { label: '503', http: async () => { throw Object.assign(new Error('Unavailable'), { status: 503 }); } },
    { label: 'NETWORK_ERROR', http: async () => { throw Object.assign(new Error('Offline'), { code: 'NETWORK_ERROR' }); } },
    { label: 'missing ctx.http', http: undefined },
  ]) {
    const env = createDomEnv();
    const container = env.document.createElement('div');
    env.body.append(container);
    const otaState = createOtaState({ channel: 'stable', auto_update: true });
    const render = () => {
      container.innerHTML = renderOtaPanelHTML(otaState, { doc: env.document });
    };
    render();
    const binding = bindOtaActions(container, { root: env.body, http: errCase.http }, otaState, render);

    env.dispatchClick(container.querySelector('[data-ota-act="set-channel"][data-value="alpha"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(otaState.channel, 'stable', `${errCase.label}: set-channel must preserve stable`);
    assert.ok(otaState.error, `${errCase.label}: set-channel must set error`);

    env.dispatchClick(container.querySelector('[data-ota-act="toggle-auto-update"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(otaState.auto_update, true, `${errCase.label}: toggle-auto-update must preserve true`);
    assert.ok(otaState.error, `${errCase.label}: toggle-auto-update must set error`);

    binding.dispose();
  }

  // 4. 503 / 404 / network error / missing ctx.http fail-closed on passkey-login (never sets enrolled=true)
  for (const errCase of [
    { label: '404 unmounted', http: async () => { throw Object.assign(new Error('Not Found'), { status: 404 }); } },
    { label: '503 unavailable', http: async () => { throw Object.assign(new Error('Unavailable'), { status: 503 }); } },
    { label: 'missing ctx.http', http: undefined },
  ]) {
    const env = createDomEnv();
    const container = env.document.createElement('div');
    env.body.append(container);
    const authState = createAuthState();
    const render = () => {
      container.innerHTML = renderAuthPanelHTML(authState, { doc: env.document });
    };
    render();
    const binding = bindAuthActions(container, { root: env.body, http: errCase.http }, authState, render);

    env.dispatchClick(container.querySelector('[data-auth-act="passkey-login"]'));
    await new Promise(r => setTimeout(r, 0));
    assert.equal(authState.passkey.enrolled, false, `${errCase.label}: passkey.enrolled must remain false`);
    assert.notEqual(authState.status, 'callback_success');
    assert.ok(authState.error, `${errCase.label}: passkey-login must set error`);
    assert.ok(container.querySelector('[data-auth-error]'), `${errCase.label}: error banner must render`);

    binding.dispose();
  }

  // 5. app-container.js keeps local iframe closed fail-closed AND surfaces visible warning + toast when /apps/revoke fails
  const appEnv = createDomEnv();
  const appHost = appEnv.document.createElement('div');
  appEnv.body.append(appHost);
  const toasts = [];
  let revokeShouldFail = true;
  let revokeCalls = 0;
  const mounted = mountPluginAppContainer(appHost, {
    bridgeGranted: true,
    descriptor: {
      type: 'mcp_app',
      title: 'Budget Tool',
      resource: { uri: 'ui://budget/app.html', mimeType: 'text/html;profile=mcp-app', text: '<div>App</div>' },
    },
    scope: {
      session_id: 'sess-1',
      run_id: 'run-1',
      plugin_id: 'plugin.budget',
      server_id: 'srv-1',
      tool_name: 'budget_view',
      generation: 1,
    },
    ctx: {
      doc: appEnv.document,
      ui: { toast: msg => toasts.push(msg) },
      http: async url => {
        if (url === '/api/features/plugins/apps/revoke') {
          revokeCalls += 1;
          if (revokeShouldFail) {
            throw Object.assign(new Error('Revoke unavailable'), { status: 503 });
          }
          return { ok: true };
        }
        return {};
      },
    },
    createContentWindow: () => ({ postMessage() {} }),
  });

  await mounted.revoke('user_revoked');
  assert.equal(revokeCalls, 1);
  assert.equal(mounted.bridge.revoked, true);
  assert.equal(mounted.element.getAttribute('data-plugin-app-state'), 'revoked');
  assert.equal(mounted.element.getAttribute('data-plugin-app-runnable'), 'false');
  assert.equal(mounted.iframe.parentElement, null, 'iframe must remain detached fail-closed');
  const notice = mounted.element.querySelector('[data-plugin-app-notice]');
  assert.ok(notice);
  assert.equal(notice.hidden, false);
  assert.equal(notice.getAttribute('role'), 'alert');
  assert.equal(notice.getAttribute('data-revoke-failed'), 'true');
  assert.match(notice.textContent, /服务端授权撤销失败|server-side grant revocation failed/i);
  assert.equal(toasts.length, 1);
  const revokeBtn = mounted.element.querySelector('[data-plugin-app-act="revoke"]');
  assert.equal(revokeBtn.disabled, false, 'Retry Revoke button must remain clickable after failure');

  // Retry succeeds and clears data-revoke-failed
  revokeShouldFail = false;
  await mounted.revoke('user_revoked');
  assert.equal(revokeCalls, 2);
  assert.equal(notice.getAttribute('data-revoke-failed'), null);
  assert.equal(revokeBtn.disabled, true);
});

test('WP-1B: commercial toggle-commercial switch prevents vertical char-by-char wrap', () => {
  const html = renderCommercialSettingsHTML(createCommercialState(), {
    lang: 'zh',
    surface: 'model_settings_balance',
  });
  assert.match(
    html,
    /<div style="flex:1 1 auto;min-width:0">\s*<b>商业推荐与推广展示<\/b>/,
    'commercial toggle label container must shrink with flex:1 1 auto;min-width:0',
  );
  assert.match(
    html,
    /<button[^>]*role="switch"[^>]*style="[^"]*flex:0 0 auto;white-space:nowrap;word-break:keep-all[^"]*"[^>]*data-comm-act="toggle-commercial"/,
    'toggle-commercial switch must keep nowrap and keep-all',
  );
});
