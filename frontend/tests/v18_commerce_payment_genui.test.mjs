import test from 'node:test';
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import {
  CHANNEL_ONLY_IDS,
  EXCLUDED_PRIVATE_SOCIAL_IDS,
  EXCLUDED_FINANCIAL_TRADING_IDS,
  isChannelOnlyService,
  isExcludedService,
  resolveOrthogonalServiceReadiness,
  validateNativeServiceRecord,
} from '../web/shared/capabilities/catalog.js';
import {
  CATALOG_VERSION,
  V18_COMMERCE_EXTENSION_VERSION,
  V18_COMMERCE_TAGS,
  GU_EXTENDED_CAT,
} from '../web/shared/genui/catalog.js';
import { compileBlock } from '../web/shared/genui/blocks.js';
import {
  COMMERCE_PAYMENT_TAGS,
  canonicalCommercePayload,
  signCommercePayload,
  validateCommercePaymentBlock,
  renderCommercePaymentBlock,
  renderCardBrandBadgeHTML,
  redactSensitivePaymentFields,
} from '../web/shared/genui/templates/commerce-payment.js';
import { createBlockStore } from '../web/shared/genui-state.js';
import {
  SANDBOX_CARD_BRANDS,
  mountPaymentSandbox,
  validateSandboxCardInput,
} from '../web/features/payment_sandbox/feature.js';

const SECRET_KEY = 'node-test-host-hmac-secret';

function runValidator(payload) {
  const script = resolve(new URL('../web/shared/genui/validate.mjs', import.meta.url).pathname);
  return spawnSync(process.execPath, [script], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
  });
}

test('NS01 frontend catalog enforces channel_only separation, hard exclusions, and orthogonal readiness', () => {
  assert.deepEqual([...CHANNEL_ONLY_IDS], ['wechat', 'qq', 'telegram', 'whatsapp', 'line', 'discord']);
  for (const cid of CHANNEL_ONLY_IDS) {
    assert.equal(isChannelOnlyService(cid), true);
    assert.equal(isExcludedService(cid), true);
  }
  for (const ex of [...EXCLUDED_PRIVATE_SOCIAL_IDS, ...EXCLUDED_FINANCIAL_TRADING_IDS]) {
    assert.equal(isExcludedService(ex), true);
  }

  // Unverified provider NEVER reports READY even when authorized
  assert.equal(
    resolveOrthogonalServiceReadiness({
      enabled: true,
      excluded: false,
      channel_only: false,
      provenance: 'official_mcp',
      official_mcp_verified: false,
      auth_state: 'AUTHORIZED',
      probe_state: 'PROBED_OK',
      readback_state: 'READBACK_OK',
    }),
    'UNVERIFIED',
  );
  assert.equal(
    resolveOrthogonalServiceReadiness({
      enabled: true,
      excluded: false,
      channel_only: false,
      provenance: 'official_mcp',
      official_mcp_verified: true,
      auth_state: 'AUTHORIZED',
      probe_state: 'NOT_PROBED',
      readback_state: 'READBACK_OK',
    }),
    'UNVERIFIED',
  );
  assert.equal(
    resolveOrthogonalServiceReadiness({
      enabled: true,
      excluded: false,
      channel_only: false,
      provenance: 'official_mcp',
      official_mcp_verified: true,
      auth_state: 'AUTHORIZED',
      probe_state: 'PROBED_OK',
      readback_state: 'READBACK_OK',
    }),
    'READY',
  );

  const normalizedWechat = validateNativeServiceRecord({
    service_id: 'wechat',
    tier: 'EXCLUDED',
    provenance: 'excluded',
  });
  assert.equal(normalizedWechat.availability, 'EXCLUDED');
  assert.equal(normalizedWechat.channel_only, true);
});

test('PAY02 exports all 6 commerce/payment tags cleanly in catalog.js and validate.mjs', () => {
  assert.equal(V18_COMMERCE_EXTENSION_VERSION, 'mimi-ui-ext/v18-commerce-1');
  for (const tag of [
    'ProductCard',
    'CheckoutSummary',
    'UserTakeoverGate',
    'PaymentReceipt',
    'PriceChangeAlert',
    'PaymentUnknownReconcile',
  ]) {
    assert.ok(COMMERCE_PAYMENT_TAGS[tag], `missing ${tag}`);
    assert.ok(V18_COMMERCE_TAGS[tag], `missing V18_COMMERCE_TAGS.${tag}`);
    assert.ok(GU_EXTENDED_CAT[tag], `missing GU_EXTENDED_CAT.${tag}`);
  }

  const catRes = runValidator({ operation: 'catalog' });
  assert.equal(catRes.status, 0, catRes.stderr);
  const parsed = JSON.parse(catRes.stdout);
  assert.equal(parsed.capabilities.commercePayment, true);
  assert.equal(parsed.commerce_extension_version, V18_COMMERCE_EXTENSION_VERSION);
  assert.ok(parsed.commerce_tags.UserTakeoverGate);
});

test('PAY02 renders signed commerce & payment blocks with an honest read-only takeover status', () => {
  const product = {
    type: 'ProductCard',
    product_id: 'sku-99',
    title: 'Split Mechanical Keyboard',
    price: '129.00',
    currency: 'USD',
    merchant: 'KeyShop',
    source: 'Shopify Shop',
    url: 'https://shop.example.com/keyboards/99',
    availability: 'in_stock',
  };
  const checkout = signCommercePayload({
    type: 'CheckoutSummary',
    order_ref: 'ord-500',
    provider: 'stripe',
    merchant_id: 'm-key',
    merchant_name: 'KeyShop',
    amount_minor: 12900,
    amount_display: '129.00 USD',
    currency: 'USD',
    quote_expires_at: '2026-11-28T16:00:00Z',
    sandbox_mode: true,
    status: 'QUOTED',
  }, SECRET_KEY);
  const takeover = signCommercePayload({
    type: 'UserTakeoverGate',
    order_ref: 'ord-500',
    provider: 'stripe',
    merchant_name: 'KeyShop',
    amount_minor: 12900,
    currency: 'USD',
    takeover_nonce: 'nonce-abc-123',
    checkout_url: 'https://sandbox.mimi.local/checkout/stripe/ord-500',
    pause_observation: true,
    mgrs_policy: 'E3_G12_USER_FINAL_TAKEOVER',
    sandbox_mode: true,
  }, SECRET_KEY);
  const receipt = signCommercePayload({
    type: 'PaymentReceipt',
    receipt_id: 'rcpt-500',
    order_ref: 'ord-500',
    effect_id: 'eff-500',
    provider: 'stripe',
    merchant_name: 'KeyShop',
    amount_minor: 12900,
    currency: 'USD',
    provider_status: 'succeeded',
    sandbox_mode: true,
  }, SECRET_KEY);
  const priceAlert = signCommercePayload({
    type: 'PriceChangeAlert',
    order_ref: 'ord-500',
    merchant_name: 'KeyShop',
    currency: 'USD',
    previous_amount_minor: 12900,
    current_amount_minor: 13500,
    requires_reconfirmation: true,
  }, SECRET_KEY);
  const unknownReconcile = signCommercePayload({
    type: 'PaymentUnknownReconcile',
    order_ref: 'ord-500',
    effect_id: 'eff-500',
    idempotency_key: 'idem-500',
    provider: 'stripe',
    amount_minor: 12900,
    currency: 'USD',
    status: 'UNKNOWN',
    reconcile_only: true,
    never_double_charge: true,
  }, SECRET_KEY);

  const rendered = renderCommercePaymentBlock(
    { blocks: [product, checkout, takeover, receipt, priceAlert, unknownReconcile] },
    { secretKey: SECRET_KEY, hostOrders: { 'ord-500': { amount_minor: 12900, currency: 'USD' } } },
  );
  assert.equal(rendered.valid, true, rendered.diagnostics.join('; '));
  assert.match(rendered.html, /data-commerce-tag="ProductCard"/);
  assert.match(rendered.html, /data-commerce-tag="CheckoutSummary"/);
  assert.match(rendered.html, /data-commerce-tag="UserTakeoverGate"/);
  assert.match(rendered.html, /data-takeover-state="unavailable"/);
  assert.doesNotMatch(rendered.html, /sandbox\.mimi\.local|data-pause-agent-observation="true"/);
  assert.equal(rendered.actions_enabled, false);
  assert.match(rendered.html, /data-commerce-tag="PaymentReceipt"/);
  assert.match(rendered.html, /data-commerce-tag="PriceChangeAlert"/);
  assert.match(rendered.html, /data-commerce-tag="PaymentUnknownReconcile"/);
  assert.match(rendered.html, /data-never-double-charge="true"/);

  // Also works through compileBlock in blocks.js
  const compiled = compileBlock({
    kind: 'commerce_payment',
    commerce_block: receipt,
    status: 'complete',
    native_identity: 'verified',
    session_id: 's1',
    message_id: 'm1',
    block_id: 'ui_0',
    catalog_version: CATALOG_VERSION,
  }, undefined, { secretKey: SECRET_KEY });
  assert.equal(compiled.valid, true, compiled.diagnostics.join('; '));
  assert.equal(compiled.actions_enabled, true);
  assert.match(compiled.plain_text, /rcpt-500/);
});

test('PAY02 signed takeover remains read-only when no trusted host handoff is installed', () => {
  const payload = signCommercePayload({
    type: 'UserTakeoverGate', order_ref: 'ord-unavailable', merchant_name: 'KeyShop',
    provider: 'stripe', currency: 'USD', amount_minor: 5000, sandbox_mode: true,
    takeover_nonce: 'nonce-not-for-the-dom', pause_observation: true,
    checkout_url: 'https://not-a-trusted-payment-host.example/ignored',
  }, SECRET_KEY);
  const envelope = {
    kind: 'commerce_payment', commerce_block: payload, status: 'complete',
    native_identity: 'verified', session_id: 's1', message_id: 'm1', block_id: 'ui_0',
  };
  const rendered = renderCommercePaymentBlock(payload, { secretKey: SECRET_KEY });
  const compiled = compileBlock(envelope, undefined, { secretKey: SECRET_KEY });
  for (const result of [rendered, compiled]) {
    assert.equal(result.valid, true, result.diagnostics.join('; '));
    assert.match(result.html, /role="status".*支付接管暂不可用/);
    assert.match(result.html, /此卡片未发起付款/);
    assert.match(result.plain_text, /支付接管暂不可用/);
    assert.match(result.html, /50.00 USD/);
    assert.doesNotMatch(result.html, /<button|href=|data-checkout-url|takeover-nonce|not-a-trusted-payment-host|nonce-not-for-the-dom|data-pause-agent-observation|data-sensitive-input-isolated/);
    assert.equal(result.actions_enabled, false);
  }
  assert.equal(compiled.action_ready, false);

  const withoutVerifier = compileBlock(envelope);
  assert.equal(withoutVerifier.valid, false);
  assert.equal(withoutVerifier.actions_enabled, false);
  assert.ok(withoutVerifier.diagnostics.includes('payment_signature_verifier_missing_fail_closed'));
  assert.doesNotMatch(withoutVerifier.html, /<button|href=|not-a-trusted-payment-host/);
});

test('PAY02 validate.mjs and renderCommercePaymentBlock REJECT forged, unsigned, self-approved, mismatched, and PAN/CVV blocks', () => {
  // 1. Unsigned PaymentReceipt
  const unsignedReceipt = {
    type: 'PaymentReceipt',
    receipt_id: 'rcpt-fake',
    order_ref: 'ord-fake',
    effect_id: 'eff-fake',
    provider: 'stripe',
    amount_minor: 1,
    currency: 'USD',
    provider_status: 'succeeded',
  };
  const v1 = runValidator({ operation: 'validate_commerce', commerce_block: unsignedReceipt, secret_key: SECRET_KEY });
  assert.equal(v1.status, 0);
  const p1 = JSON.parse(v1.stdout);
  assert.equal(p1.valid, false);
  assert.ok(p1.diagnostics.includes('payment_block_unsigned_or_forged'));

  // 2. Forged signature via mimi-ui markup in validate.mjs
  const forgedMarkupRes = runValidator({
    operation: 'validate',
    secret_key: SECRET_KEY,
    block: {
      raw_markup: '<UserTakeoverGate order_ref="ord-1" amount_minor="100" currency="USD" takeover_nonce="n1" host_signature="deadbeef" />',
      closed: true,
      catalog_version: CATALOG_VERSION,
      status: 'complete',
      native_identity: 'verified',
      message_id: 'm1',
    },
  });
  assert.equal(forgedMarkupRes.status, 0);
  const p2 = JSON.parse(forgedMarkupRes.stdout);
  assert.equal(p2.valid, false);
  assert.ok(p2.diagnostics.includes('payment_block_signature_invalid'));

  // 3. Model self-approval forbidden (MGRS E3/G12)
  const selfApproved = signCommercePayload({
    type: 'UserTakeoverGate',
    order_ref: 'ord-2',
    amount_minor: 5000,
    currency: 'USD',
    takeover_nonce: 'n2',
    model_approved: true,
  }, SECRET_KEY);
  const resSelf = validateCommercePaymentBlock(selfApproved, { secretKey: SECRET_KEY });
  assert.equal(resSelf.valid, false);
  assert.ok(resSelf.diagnostics.includes('mgrs_e3_g12_self_approval_forbidden'));

  // 4. Server amount mismatch rejected
  const validSignedCheckout = signCommercePayload({
    type: 'CheckoutSummary',
    order_ref: 'ord-3',
    merchant_name: 'Shop',
    amount_minor: 100,
    currency: 'USD',
  }, SECRET_KEY);
  const mismatch = validateCommercePaymentBlock(validSignedCheckout, {
    secretKey: SECRET_KEY,
    hostOrders: { 'ord-3': { amount_minor: 9900, currency: 'USD' } },
  });
  assert.equal(mismatch.valid, false);
  assert.ok(mismatch.diagnostics.includes('server_amount_mismatch'));

  // 5. Sensitive PAN / CVV / PIN rejected & redacted
  const withPan = {
    type: 'ProductCard',
    title: 'Test card=4111-1111-1111-1111',
    price: '10.00',
    currency: 'USD',
    merchant: 'Shop',
    cvv: '999',
  };
  const panCheck = renderCommercePaymentBlock(withPan);
  assert.equal(panCheck.valid, false);
  assert.ok(panCheck.diagnostics.includes('sensitive_payment_field_forbidden'));
  assert.doesNotMatch(panCheck.html, /4111/);
  assert.doesNotMatch(panCheck.html, /999/);

  const redacted = redactSensitivePaymentFields(withPan);
  assert.equal(redacted.cvv, '[REDACTED]');
  assert.doesNotMatch(redacted.title, /4111/);
});

test('checkout displays the authoritative amount in the correct currency units', () => {
  for (const [currency, amount, expected] of [['KRW', 2610000, '2610000 KRW'], ['JPY', 500, '500 JPY'], ['USD', 500, '5.00 USD'], ['CNY', 500, '5.00 CNY']]) {
    for (const includeDisplay of [true, false]) {
      const payload = signCommercePayload({
        type: 'CheckoutSummary', order_ref: 'ord-currency', merchant_name: 'Fixture',
        currency, amount_minor: amount,
        ...(includeDisplay ? { amount_display: `${(amount / 100).toFixed(2)} ${currency}` } : {}),
      }, SECRET_KEY);
      const result = renderCommercePaymentBlock(payload, { secretKey: SECRET_KEY });
      assert.equal(result.valid, true, JSON.stringify(result.diagnostics));
      assert.ok(result.html.includes(expected), result.html);
      assert.ok(result.plain_text.includes(expected), result.plain_text);
    }
  }
});

test('verified sandbox receipt digest is not mistaken for card data', () => {
  const base = {
    type: 'PaymentReceipt', order_ref: 'ord-digest-fixture', receipt_id: 'receipt-fixture',
    effect_id: 'abcdef123456789012345abc', provider: 'stripe', currency: 'USD',
    amount_minor: 1200, provider_status: 'succeeded', signature_alg: 'hmac-sha256',
  };
  function signed(fields) {
    return { ...fields, host_signature: createHmac('sha256', SECRET_KEY)
      .update(canonicalCommercePayload(fields)).digest('hex') };
  }
  const deps = { secretKey: SECRET_KEY };
  const receipt = signed(base);
  assert.equal(validateCommercePaymentBlock(receipt, deps).valid, true);
  assert.equal(validateCommercePaymentBlock({ ...receipt, amount_minor: 99 }, deps).valid, false);
  assert.equal(validateCommercePaymentBlock(receipt).valid, false);
  assert.equal(validateCommercePaymentBlock(signed({ ...base, card_number: '4111111111111111' }), deps).valid, false);
  assert.equal(validateCommercePaymentBlock(signed({ ...base, effect_id: '4111111111111111' }), deps).valid, false);
});

function createPaymentTestDom(lang = 'zh-CN') {
  function matchesSimple(el, part) {
    if (!el || el.nodeType !== 1) return false;
    let rest = part.trim();
    const tagMatch = rest.match(/^[a-zA-Z0-9_-]+/);
    if (tagMatch) {
      if (el.tagName !== tagMatch[0].toUpperCase()) return false;
      rest = rest.slice(tagMatch[0].length);
    }
    for (const m of rest.matchAll(/\[([^\]=]+)(?:="([^"]*)")?\]/g)) {
      if (m[2] !== undefined) {
        if (el.getAttribute(m[1]) !== m[2]) return false;
      } else if (!el.hasAttribute(m[1])) return false;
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
    for (let i = parts.length - 2; i >= 0; i--) {
      while (cur && !matchesSimple(cur, parts[i])) cur = cur.parentElement;
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  }

  class MiniClassList {
    constructor(el) { this.el = el; }
    add(...cls) { cls.forEach(c => c && this.el._classSet.add(c)); }
    remove(...cls) { cls.forEach(c => this.el._classSet.delete(c)); }
    contains(c) { return this.el._classSet.has(c); }
  }

  class MiniNode extends EventTarget {
    constructor(tagName = 'div') {
      super();
      this.tagName = tagName.toUpperCase();
      this.nodeType = 1;
      this.ownerDocument = doc;
      this.children = [];
      this.parentElement = null;
      this._attrs = new Map();
      this._classSet = new Set();
      this.classList = new MiniClassList(this);
      this._textContent = '';
      this._innerHTML = '';
      this.value = '';
      this.hidden = false;
    }
    get className() { return [...this._classSet].join(' '); }
    set className(v) {
      this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set('class', this.className);
    }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(v) { this._textContent = String(v ?? ''); this.children = []; }
    get firstElementChild() { return this.children[0] || null; }
    hasAttribute(k) { return this._attrs.has(k); }
    getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
    setAttribute(k, v) {
      if (k === 'class') this._classSet = new Set(String(v || '').split(/\s+/).filter(Boolean));
      this._attrs.set(k, String(v));
    }
    removeAttribute(k) {
      if (k === 'class') this._classSet.clear();
      this._attrs.delete(k);
    }
    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n === 'string') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        this.children.push(n);
      }
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
    }
    replaceWith(node) {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      node.parentElement = this.parentElement;
      if (idx >= 0) this.parentElement.children.splice(idx, 1, node);
      this.parentElement = null;
    }
    set innerHTML(html) {
      this._innerHTML = String(html || '');
      this._textContent = '';
      this.children = [];
      const stack = [this];
      const tokenRe = /<(\/?)([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g;
      let m;
      while ((m = tokenRe.exec(this._innerHTML))) {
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
        const el = new MiniNode(tag);
        const attrRe = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
        let am;
        while ((am = attrRe.exec(attrStr.endsWith('/') ? attrStr.slice(0, -1) : attrStr))) {
          el.setAttribute(am[1], am[2] ?? am[3] ?? '');
        }
        parent.append(el);
        if (!selfClosing) stack.push(el);
      }
    }
    get innerHTML() {
      const ser = n => {
        const attrs = [...n._attrs.entries()].map(([k, v]) => ` ${k}="${v}"`).join('');
        const inner = n._textContent + n.children.map(ser).join('');
        return `<${n.tagName.toLowerCase()}${attrs}>${inner}</${n.tagName.toLowerCase()}>`;
      };
      return this.children.map(ser).join('') + this._textContent;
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
    click() {
      const ev = new Event('click');
      Object.defineProperty(ev, 'target', { value: this });
      let cur = this;
      while (cur) {
        cur.dispatchEvent(ev);
        cur = cur.parentElement;
      }
    }
    submit() {
      const ev = new Event('submit', { cancelable: true });
      Object.defineProperty(ev, 'target', { value: this });
      this.dispatchEvent(ev);
    }
  }

  const doc = new EventTarget();
  doc.documentElement = new MiniNode('html');
  doc.documentElement.lang = lang;
  doc.body = new MiniNode('body');
  doc.createElement = tag => new MiniNode(tag);
  return doc;
}

test('PAY02 trustedHandoff renders Visa/Mastercard/UnionPay takeover trigger, isolates sensitive inputs, submits -> PaymentReceipt, and hydrates F5 reload without duplicate POST', async () => {
  assert.deepEqual([...SANDBOX_CARD_BRANDS], ['visa', 'mastercard', 'unionpay']);

  const cards = [
    ['visa', '4111111111110006', '11/29', '739', '0006', 'Visa'],
    ['mastercard', '5500000000000004', '08/30', '842', '0004', 'Mastercard'],
    ['unionpay', '6221260000000000001', '05/31', '9472', '0001', '银联 UnionPay'],
  ];

  for (const [brand, pan, expiry, cvv, last4, brandLabel] of cards) {
    assert.equal(validateSandboxCardInput({
      card_brand: brand, card_number: pan, expiry, cvv, cardholder: 'Test User',
    }).valid, true);

    const doc = createPaymentTestDom('zh-CN');
    const root = doc.createElement('div');
    doc.body.append(root);

    const orderId = `ord-${brand}-1`;
    const nonce = `nonce-${brand}-abcdef0123456789`;
    const gate = signCommercePayload({
      type: 'UserTakeoverGate',
      order_ref: orderId,
      provider: 'stripe',
      merchant_id: 'm-1',
      merchant_name: 'KeyShop',
      amount_minor: 9900,
      currency: 'CNY',
      takeover_nonce: nonce,
      supported_brands: ['visa', 'mastercard', 'unionpay'],
      pause_observation: true,
      mgrs_policy: 'E3_G12_USER_FINAL_TAKEOVER',
      sandbox_mode: true,
    }, SECRET_KEY);

    // 1. With trustedHandoff: true -> renders interactive takeover trigger
    const initial = renderCommercePaymentBlock(gate, { secretKey: SECRET_KEY, trustedHandoff: true });
    assert.equal(initial.valid, true);
    assert.equal(initial.actions_enabled, true);
    assert.match(initial.html, /data-host-takeover-confirm="true"/);
    assert.match(initial.html, /data-pause-agent-observation="true"/);
    assert.match(initial.html, new RegExp(`data-order-ref="${orderId}"`));
    assert.match(initial.html, new RegExp(`data-takeover-nonce="${nonce}"`));

    root.innerHTML = initial.html;

    const calls = [];
    const emitted = [];
    let currentReadback = {
      order_id: orderId,
      order_ref: orderId,
      status: 'TAKEOVER_PENDING',
      card_brand: null,
      payment_method_last4: null,
      charge_count: 0,
      genui_block: gate,
    };

    const http = async (url, opts = {}) => {
      calls.push({ url, method: opts.method || 'GET', body: opts.body });
      if (url.endsWith('/select-method')) {
        currentReadback = { ...currentReadback, card_brand: opts.body.card_brand };
        return currentReadback;
      }
      if (url.endsWith('/submit')) {
        assert.ok(opts.body.idempotency_key.includes(orderId));
        assert.equal(opts.body.card_brand, brand);
        const receipt = signCommercePayload({
          type: 'PaymentReceipt',
          receipt_id: `rcpt-${brand}-1`,
          order_ref: orderId,
          effect_id: 'ab12cd34ef56ab12cd34ef56',
          provider: 'stripe',
          merchant_name: 'KeyShop',
          amount_minor: 9900,
          currency: 'CNY',
          provider_status: 'succeeded',
          card_brand: brand,
          payment_method_last4: last4,
          sandbox_mode: true,
        }, SECRET_KEY);
        currentReadback = {
          order_id: orderId,
          order_ref: orderId,
          status: 'SUCCEEDED',
          card_brand: brand,
          payment_method_last4: last4,
          charge_count: 1,
          receipt_id: receipt.receipt_id,
          effect_id: receipt.effect_id,
          genui_block: receipt,
          payment_receipt: receipt,
        };
        return currentReadback;
      }
      if (url.endsWith(`/orders/${orderId}`) && (!opts.method || opts.method === 'GET')) {
        return currentReadback;
      }
      throw new Error(`Unexpected HTTP call: ${url}`);
    };

    const controller = mountPaymentSandbox({
      root,
      doc,
      http,
      emit: (name, detail) => emitted.push({ name, detail }),
      secretKey: SECRET_KEY,
    });

    try {
      const triggerBtn = root.querySelector('[data-host-takeover-confirm="true"]');
      assert.ok(triggerBtn, 'Expected takeover trigger button');
      triggerBtn.click();

      const modal = doc.body.querySelector('[data-payment-sandbox-modal="true"]');
      assert.ok(modal, 'Expected isolated payment sandbox modal');
      assert.equal(modal.getAttribute('data-sensitive-input-isolated'), 'true');
      assert.equal(modal.getAttribute('data-pause-agent-observation'), 'true');

      // Select brand (Visa / Mastercard / 银联 UnionPay)
      const brandBtn = modal.querySelector(`[data-brand-option="${brand}"]`);
      assert.ok(brandBtn, `Missing brand option ${brand}`);
      brandBtn.click();
      await new Promise(r => setTimeout(r, 0));

      const panInput = modal.querySelector('input[name="card_number"]');
      const expInput = modal.querySelector('input[name="expiry"]');
      const cvvInput = modal.querySelector('input[name="cvv"]');
      const holderInput = modal.querySelector('input[name="cardholder"]');
      panInput.value = pan;
      expInput.value = expiry;
      cvvInput.value = cvv;
      holderInput.value = 'Test User';

      modal.querySelector('[data-payment-sandbox-form="true"]').submit();
      await new Promise(r => setTimeout(r, 0));

      // Inputs immediately cleared in DOM
      assert.equal(panInput.value, '');
      assert.equal(expInput.value, '');
      assert.equal(cvvInput.value, '');
      assert.equal(holderInput.value, '');

      // Modal closed & card updated in-place to signed PaymentReceipt with ZERO submit button
      assert.equal(doc.body.querySelector('[data-payment-sandbox-modal="true"]'), null);
      const receiptEl = root.querySelector('[data-commerce-tag="PaymentReceipt"]');
      assert.ok(receiptEl, 'Expected in-place PaymentReceipt');
      assert.equal(receiptEl.getAttribute('data-card-brand'), brand);
      assert.equal(receiptEl.getAttribute('data-last4'), last4);
      assert.ok(root.innerHTML.includes(`${brandLabel} •••• ${last4}`), root.innerHTML);
      assert.doesNotMatch(root.innerHTML, /<button|<input|data-host-takeover-confirm/);
      assert.doesNotMatch(root.innerHTML, new RegExp(pan.slice(0, 8)));

      // Emitted event contains zero PAN/CVV/expiry
      assert.equal(emitted.length, 1);
      assert.equal(emitted[0].name, 'payment_sandbox:succeeded');
      const emittedJson = JSON.stringify(emitted[0].detail);
      assert.ok(!emittedJson.includes(pan.slice(0, 8)));
      assert.ok(!emittedJson.includes(cvv));
      assert.ok(!emittedJson.includes(expiry));

      // 2. Simulate F5 reload: renderCommercePaymentBlock with SUCCEEDED readback OR hydrateAll()
      const reloadRender = renderCommercePaymentBlock(gate, {
        secretKey: SECRET_KEY,
        trustedHandoff: true,
        hostOrders: { [orderId]: currentReadback },
      });
      assert.equal(reloadRender.valid, true);
      assert.match(reloadRender.html, /data-commerce-tag="PaymentReceipt"/);
      assert.ok(reloadRender.html.includes(`•••• ${last4}`));
      assert.doesNotMatch(reloadRender.html, /<button|<input|data-host-takeover-confirm/);

      // Also verify mountPaymentSandbox.hydrateAll() fetches GET readback and hydrates to PaymentReceipt with zero POST
      const postCallsBeforeReload = calls.filter(c => c.method === 'POST').length;
      root.innerHTML = initial.html; // simulate stale takeover markup before hydration
      await controller.hydrateAll();
      const postCallsAfterReload = calls.filter(c => c.method === 'POST').length;
      assert.equal(postCallsAfterReload, postCallsBeforeReload, 'F5 reload hydration must not send duplicate POST');
      assert.ok(root.querySelector('[data-commerce-tag="PaymentReceipt"]'));
      assert.doesNotMatch(root.innerHTML, /<button|<input|data-host-takeover-confirm/);
    } finally {
      controller.dispose();
    }
  }
});

test('browser genui-state preserves Core-verified commerce HTML only for provenance=core and fails closed otherwise', () => {
  const gate = signCommercePayload({
    type: 'UserTakeoverGate',
    order_ref: 'ord-core-preserve-1',
    provider: 'stripe',
    merchant_id: 'm-1',
    merchant_name: 'Core Shop',
    amount_minor: 1500,
    amount_display: '$15.00 USD',
    currency: 'USD',
    takeover_nonce: 'nonce-core-1',
    supported_brands: 'visa,mastercard,unionpay',
    pause_observation: true,
    mgrs_policy: 'E3_G12_USER_FINAL_TAKEOVER',
    sandbox_mode: true,
  }, SECRET_KEY);
  const rendered = renderCommercePaymentBlock(gate, { secretKey: SECRET_KEY, trustedHandoff: true });
  assert.equal(rendered.valid, true);
  assert.match(rendered.html, /data-host-takeover-confirm="true"/);

  const rawMarkup =
    `<UserTakeoverGate order_ref="ord-core-preserve-1" provider="stripe" merchant_id="m-1" ` +
    `merchant_name="Core Shop" amount_minor="1500" amount_display="$15.00 USD" currency="USD" ` +
    `takeover_nonce="nonce-core-1" supported_brands="visa,mastercard,unionpay" ` +
    `pause_observation="true" mgrs_policy="E3_G12_USER_FINAL_TAKEOVER" sandbox_mode="true" ` +
    `host_signature="${gate.host_signature}" signature_alg="hmac-sha256" />\n`;
  const coreRecord = {
    session_id: 's-pay',
    origin_session_id: 's-pay',
    run_id: 'run-pay-1',
    message_id: 'msg-pay-1',
    stream_message_id: 'msg-pay-1',
    native_identity: 'verified',
    terminal: 'completed',
    final_received: true,
    failure: null,
    content: 'Checkout:\n```mimi-ui\n' + rawMarkup + '```',
    blocks: [
      {
        block_id: 'ui_0',
        raw_markup: rawMarkup,
        valid: true,
        actions_enabled: true,
        html: rendered.html,
        plain_text: rendered.plain_text,
        commerce_blocks: rendered.blocks,
      },
    ],
  };

  // (a) Default store (trustCoreCommerceHtml: false) MUST still fail closed without secretKey
  const defaultStore = createBlockStore({ authoritative: false });
  const defaultSnap = defaultStore.restore(coreRecord, { provenance: 'core' });
  assert.equal(defaultSnap.blocks[0].valid, false);
  assert.match(defaultSnap.blocks[0].html, /payment_signature_verifier_missing_fail_closed/);

  // (b) Browser store with trustCoreCommerceHtml: true preserves Core-verified HTML for provenance='core'
  const browserStore = createBlockStore({ authoritative: false, trustCoreCommerceHtml: true });
  const coreSnap = browserStore.restore(coreRecord, { provenance: 'core' });
  assert.equal(coreSnap.blocks[0].valid, true);
  assert.equal(coreSnap.blocks[0].actions_enabled, true);
  assert.match(coreSnap.blocks[0].html, /data-host-takeover-confirm="true"/);

  // Subsequent same-content native-history refresh keeps Core-verified HTML
  const histAfterCore = browserStore.restore({ ...coreRecord, blocks: [] }, { provenance: 'native-history' });
  assert.equal(histAfterCore.blocks[0].valid, true);
  assert.match(histAfterCore.blocks[0].html, /data-host-takeover-confirm="true"/);

  // (c) Non-core native-history (without prior Core verification) MUST fail closed
  const untrustedStore = createBlockStore({ authoritative: false, trustCoreCommerceHtml: true });
  const spoofSnap = untrustedStore.restore(coreRecord, { provenance: 'native-history' });
  assert.equal(spoofSnap.blocks[0].valid, false);
  assert.match(spoofSnap.blocks[0].html, /payment_signature_verifier_missing_fail_closed/);

  // (d) Tampered raw_markup even inside a Core record MUST fail closed
  const tamperedStore = createBlockStore({ authoritative: false, trustCoreCommerceHtml: true });
  const tamperedSnap = tamperedStore.restore({
    ...coreRecord,
    content: coreRecord.content.replace('amount_minor="1500"', 'amount_minor="1"'),
  }, { provenance: 'core' });
  assert.equal(tamperedSnap.blocks[0].valid, false);
  assert.match(tamperedSnap.blocks[0].html, /payment_signature_verifier_missing_fail_closed/);
});

test('WP-1C payment-sandbox.css defines modal scrim, dialog, brand grid, form inputs, primary button, and mobile layout', () => {
  const cssPath = resolve(new URL('../web/styles/payment-sandbox.css', import.meta.url).pathname);
  const css = readFileSync(cssPath, 'utf8');
  for (const requiredSelector of [
    '.gu-payment-sandbox-modal',
    'position: fixed',
    'z-index: 1200',
    '.gu-ps-dialog',
    ':root:not([data-theme="dark"]) .gu-ps-dialog',
    '.gu-ps-head',
    '.gu-ps-brands',
    'grid-template-columns: repeat(3, minmax(0, 1fr))',
    '.gu-ps-brands .gu-btn.is-selected',
    '.gu-ps-form',
    '.gu-ps-row',
    '.gu-ps-form input',
    '.gu-btn.gu-btn-primary',
    '.gu-card-brand-badge',
    '@media (max-width: 600px)',
  ]) {
    assert.ok(css.includes(requiredSelector), `Missing CSS rule/token: ${requiredSelector}`);
  }
});

test('WP-1C renders same-origin card network PNG logos across UserTakeoverGate, PaymentSandbox modal, and PaymentReceipt without external URLs', () => {
  // 1. renderCardBrandBadgeHTML emits same-origin <img> PNG inside non-interactive <span> (served under /web/assets/)
  for (const [brand, fileName] of [
    ['visa', 'creditcard_visa.png'],
    ['mastercard', 'creditcard_mastercard.png'],
    ['unionpay', 'unionpay.png'],
  ]) {
    const assetPath = resolve(new URL(`../web/assets/icons/payment/${fileName}`, import.meta.url).pathname);
    const pngBytes = readFileSync(assetPath);
    assert.ok(pngBytes.length > 0 && pngBytes[0] === 0x89 && pngBytes[1] === 0x50, `Expected valid PNG file at ${assetPath}`);
    const badge = renderCardBrandBadgeHTML(brand, { compact: true });
    assert.match(badge, new RegExp(`^<span[^>]+data-card-brand-badge="${brand}"`));
    assert.match(badge, new RegExp(`<img[^>]+class="gu-card-brand-img"[^>]+src="/web/assets/icons/payment/${fileName}"`));
    assert.doesNotMatch(badge, /https?:\/\/|<svg|<button|<input/i);
  }
  assert.equal(renderCardBrandBadgeHTML('unknown-network'), '');

  // 2. UserTakeoverGate renders all 3 card network PNG logos alongside Visa / Mastercard / 银联 UnionPay
  const gate = signCommercePayload({
    type: 'UserTakeoverGate',
    order_ref: 'ord-logos-1',
    provider: 'stripe',
    merchant_id: 'm-logo',
    merchant_name: 'LogoShop',
    amount_minor: 4200,
    currency: 'USD',
    takeover_nonce: 'nonce-logos-1',
    supported_brands: 'visa,mastercard,unionpay',
    pause_observation: true,
    mgrs_policy: 'E3_G12_USER_FINAL_TAKEOVER',
    sandbox_mode: true,
  }, SECRET_KEY);
  const renderedGate = renderCommercePaymentBlock(gate, { secretKey: SECRET_KEY, trustedHandoff: true });
  assert.equal(renderedGate.valid, true);
  assert.match(renderedGate.html, /data-supported-brand-badges="true"/);
  assert.match(renderedGate.html, /data-card-brand-badge="visa"/);
  assert.match(renderedGate.html, /data-card-brand-badge="mastercard"/);
  assert.match(renderedGate.html, /data-card-brand-badge="unionpay"/);
  assert.match(renderedGate.html, /class="gu-btn gu-btn-primary"/);
  assert.ok(renderedGate.html.includes('Visa / Mastercard / 银联 UnionPay'));

  // 3. PaymentSandbox modal wraps dialog in .gu-ps-dialog, shows PNG logos in .gu-ps-brands, and closes cleanly on scrim click
  const doc = createPaymentTestDom('zh-CN');
  const root = doc.createElement('div');
  doc.body.append(root);
  root.innerHTML = renderedGate.html;

  const controller = mountPaymentSandbox({ root, doc, secretKey: SECRET_KEY });
  try {
    root.querySelector('[data-host-takeover-confirm="true"]').click();
    const modal = doc.body.querySelector('[data-payment-sandbox-modal="true"]');
    assert.ok(modal, 'Expected modal');
    const dialog = modal.querySelector('.gu-ps-dialog');
    assert.ok(dialog, 'Expected .gu-ps-dialog wrapper');
    assert.ok(dialog.querySelector('.gu-ps-head [data-payment-sandbox-close="true"]'), 'Expected header close button');
    assert.ok(dialog.querySelector('.gu-ps-row input[name="expiry"]'), 'Expected expiry inside .gu-ps-row');
    assert.ok(dialog.querySelector('.gu-ps-row input[name="cvv"]'), 'Expected cvv inside .gu-ps-row');
    for (const b of ['visa', 'mastercard', 'unionpay']) {
      const btn = dialog.querySelector(`.gu-ps-brands [data-brand-option="${b}"]`);
      assert.ok(btn, `Expected brand button ${b}`);
      assert.ok(btn.querySelector(`[data-card-brand-badge="${b}"] img.gu-card-brand-img`), `Expected PNG img logo inside ${b} button`);
    }
    const panInput = dialog.querySelector('input[name="card_number"]');
    panInput.value = '4111111111110006';
    // Clicking inside dialog does NOT close modal
    dialog.click();
    assert.ok(doc.body.querySelector('[data-payment-sandbox-modal="true"]'), 'Clicking dialog must keep modal open');
    // Clicking backdrop scrim closes modal and clears sensitive inputs
    modal.click();
    assert.equal(doc.body.querySelector('[data-payment-sandbox-modal="true"]'), null);
    assert.equal(panInput.value, '');
  } finally {
    controller.dispose();
  }

  // 4. PaymentReceipt renders matched brand PNG logo alongside brand label + last4 with zero interactive controls
  const receipt = signCommercePayload({
    type: 'PaymentReceipt',
    receipt_id: 'rcpt-logo-1',
    order_ref: 'ord-logos-1',
    effect_id: 'ab12cd34ef56ab12cd34ef56',
    provider: 'stripe',
    merchant_name: 'LogoShop',
    amount_minor: 4200,
    currency: 'USD',
    provider_status: 'succeeded',
    card_brand: 'unionpay',
    payment_method_last4: '0001',
    sandbox_mode: true,
  }, SECRET_KEY);
  const renderedReceipt = renderCommercePaymentBlock(receipt, { secretKey: SECRET_KEY });
  assert.equal(renderedReceipt.valid, true);
  assert.match(renderedReceipt.html, /class="gu-pay-method"/);
  assert.match(renderedReceipt.html, /data-card-brand-badge="unionpay"/);
  assert.ok(renderedReceipt.html.includes('银联 UnionPay •••• 0001'));
  assert.doesNotMatch(renderedReceipt.html, /<button|<input|data-host-takeover-confirm/);
});
