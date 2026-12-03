import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { encodeMerchantQR, mountPaymentHandoff } from '../web/features/payment_handoff/feature.js';

const API = '/api/features/payment_handoff';
const PENDING = 'RETURNED_PENDING_MERCHANT_READBACK';
const session = {
  handoff_id: 'hoff_a', handoff_kind: 'payment', order_id: 'order-a',
  merchant_name: 'Merchant A', merchant_origin: 'https://merchant.example',
  amount_minor: 1400, currency: 'CNY', paired_device_id: 'device-a',
  auth_context_hash: 'server-context', nonce: 'server-nonce',
  status: 'AWAITING_USER_APPROVAL', channel: 'raw_merchant_qr',
  raw_merchant_qr_payload: 'https://merchant.example/cashier?id=A-21',
};
const flush = () => new Promise(resolve => setImmediate(resolve));

class Element extends EventTarget {
  constructor(doc, tag) {
    super();
    this.ownerDocument = doc;
    this.tag = tag;
    this.dataset = {};
    this.children = [];
    this.attributes = {};
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...children) {
    for (const child of children) {
      child.parent = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
  }
  remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
  contains(el) { return this === el || this.children.some(child => child.contains(el)); }
  focus() { this.ownerDocument.activeElement = this; }
  matches(selector) {
    if (selector === '#thread') return this.id === 'thread';
    const [, tag, attribute, value] = selector.match(/^([a-z]*)(?:\[data-([a-z-]+)(?:="([^"]+)")?\])?$/);
    const key = attribute?.replace(/-([a-z])/g, (_, char) => char.toUpperCase());
    return (!tag || this.tag === tag) && (!key || (key in this.dataset && (!value || this.dataset[key] === value)));
  }
  closest(selector) { return this.matches(selector) ? this : this.parent?.closest(selector); }
  querySelector(selector) {
    for (const child of this.children) {
      const match = child.matches(selector) ? child : child.querySelector(selector);
      if (match) return match;
    }
  }
  get content() { return [this.textContent, ...this.children.map(child => child.content)].join(' '); }
}

function setup(handler, nativeHost) {
  const win = new EventTarget();
  win.__mimiHost = nativeHost;
  win.__mimiNativeDispatch = kind => `original:${kind}`;
  const doc = {
    defaultView: win, documentElement: { lang: 'en' },
    createElement: tag => new Element(doc, tag),
    createElementNS: (_, tag) => new Element(doc, tag),
  };
  const root = doc.createElement('div');
  const calls = [];
  const feature = mountPaymentHandoff({
    root, doc,
    http: async (url, options) => {
      calls.push({ url, options });
      return handler(url, options?.body);
    },
  });
  function click(el, isTrusted = true) {
    assert.ok(el);
    const event = new Event('click', { cancelable: true });
    Object.defineProperties(event, { target: { value: el }, isTrusted: { value: isTrusted } });
    root.dispatchEvent(event);
  }
  return { feature, root, win, click, calls };
}

test('cold boot and reconnect restore active handoffs and draw a local inline merchant QR', async () => {
  let rows = [{ ...session, status: 'LOCAL_CASHIER_OR_QR', user_approved_at: 'today' },
    { ...session, handoff_id: 'closed', status: 'CANCELLED' }];
  const { feature, root, win, calls } = setup(url => {
    assert.equal(url, `${API}/sessions`);
    return { sessions: rows };
  });
  await flush();
  assert.equal(calls.length, 1);
  const card = root.querySelector('[data-payment-handoff-id="hoff_a"]');
  assert.equal(root.querySelector('[data-payment-handoff-id="closed"]'), undefined);
  const svg = card.querySelector('svg');
  assert.equal(svg.attributes.role, 'img');
  assert.match(svg.children[1].attributes.d, /^M4 4h1v1h-1z/);
  assert.equal(svg.querySelector('image'), undefined);
  rows = [{ ...session, status: PENDING, paid: true, requires_merchant_readback: true }];
  win.dispatchEvent(new Event('online'));
  await flush();
  assert.equal(calls.length, 2);
  assert.match(card.content, /awaiting merchant verification/);
  assert.doesNotMatch(card.content, /confirmed payment/);
  assert.equal(win.__mimiNativeDispatch('other_action'), 'original:other_action');
  feature.dispose();
  win.dispatchEvent(new Event('online'));
  assert.equal(calls.length, 2);
  assert.equal(root.querySelector('[data-payment-handoff-id]'), undefined);
  assert.equal(win.__mimiNativeDispatch('other_action'), 'original:other_action');
});

test('untrusted card content only opens host review; explicit approval and device dispatch reach the API', async () => {
  let row = { ...session, channel: 'wechat_pay' };
  const launches = [];
  const { feature, root, click, calls } = setup((url, body) => {
    if (url.endsWith('/sessions')) return { sessions: [row] };
    if (url.endsWith('/approve')) {
      assert.deepEqual(body, { actor: 'user', handoff_id: row.handoff_id });
      row = { ...row, user_approved_at: 'today' };
    } else {
      assert.equal(url, `${API}/dispatch`);
      assert.deepEqual(body, { paired_device_id: 'device-a', prefer_local_cashier_or_qr: false, handoff_id: row.handoff_id });
      row = { ...row, status: 'DISPATCHED_TO_DEVICE' };
    }
    return row;
  }, { paymentHandoff: input => launches.push(input) });
  await flush();
  const generated = root.ownerDocument.createElement('section');
  generated.dataset.lacTag = 'TransactionApproval';
  generated.dataset.orderRef = row.order_id;
  const review = root.ownerDocument.createElement('button');
  review.dataset.lacAction = 'request_transaction_approval';
  generated.append(review);
  root.append(generated);
  click(review);
  await flush();
  assert.equal(root.ownerDocument.activeElement.dataset.paymentHandoffId, row.handoff_id);
  assert.ok(calls.every(call => call.url.endsWith('/sessions')));
  const approve = root.querySelector('button[data-handoff-action="approve"]');
  click(approve, false);
  assert.ok(calls.every(call => call.url.endsWith('/sessions')));
  click(approve);
  await flush();
  click(root.querySelector('button[data-handoff-action="dispatch"]'));
  await flush();
  assert.equal(launches.length, 1);
  assert.equal(launches[0].nonce, session.nonce);
  assert.equal(launches[0].user_approved, true);
  feature.dispose();
});

test('app return requires callback binding and separate merchant readback; 428 stays pending', async () => {
  let confirmed = false;
  let row = { ...session, status: 'DISPATCHED_TO_DEVICE', user_approved_at: 'today' };
  const { feature, root, win, click, calls } = setup((url, body) => {
    if (url.endsWith('/sessions')) return { sessions: [row] };
    if (url.endsWith('/callback')) {
      assert.deepEqual(body, {
        handoff_id: row.handoff_id, order_id: row.order_id, nonce: row.nonce,
        auth_context_hash: row.auth_context_hash, paired_device_id: row.paired_device_id,
      });
      row = { ...row, status: PENDING, paid: true, nonce_spent: true, requires_merchant_readback: true };
      return row;
    }
    assert.equal(url, `${API}/readback`);
    if (!confirmed) throw Object.assign(new Error('unverified'), { status: 428 });
    return { ...row, status: 'CONFIRMED_PAID', paid: true, requires_merchant_readback: false };
  });
  await flush();
  win.__mimiNativeDispatch('payment_handoff_return', { handoff_id: row.handoff_id, paid: true });
  await flush();
  assert.ok(calls.every(call => call.url.endsWith('/sessions')));
  assert.match(root.content, /awaiting merchant verification/);
  win.dispatchEvent(new CustomEvent('mimi:payment-handoff-return', { detail: { ...row, paid: true } }));
  await flush();
  assert.deepEqual(calls.filter(call => call.options).map(call => call.url), [`${API}/callback`, `${API}/readback`]);
  assert.match(root.content, /unverified/);
  assert.doesNotMatch(root.content, /confirmed payment/);
  confirmed = true;
  click(root.querySelector('button[data-handoff-action="readback"]'));
  await flush();
  assert.match(root.content, /Merchant confirmed payment/);
  feature.dispose();
});

test('DevicePicker resolves the bound auth session, then auth fallback, reconnect and cancel use auth routes', async () => {
  let row = { ...session, handoff_kind: 'auth', status: 'DISPATCHED_TO_DEVICE', user_approved_at: 'today',
    target_url: 'https://merchant.example/authenticate' };
  const { feature, root, click, calls } = setup((url, body) => {
    if (url.endsWith('/sessions')) return { sessions: [row] };
    const op = url.split('/').at(-1);
    assert.equal(url, `/api/features/auth_handoff/${op}`);
    assert.equal(body.handoff_id, row.handoff_id);
    if (op === 'reconnect') assert.equal(body.paired_device_id, 'device-a');
    const status = { fallback: 'FALLBACK_MANUAL_TAKEOVER', reconnect: PENDING, readback: PENDING, cancel: 'CANCELLED' }[op];
    assert.ok(status);
    row = { ...row, status };
    return row;
  });
  await flush();
  const auth = root.ownerDocument.createElement('section');
  auth.dataset.lacTag = 'AuthenticationHandoff';
  const link = root.ownerDocument.createElement('a');
  link.href = row.target_url;
  auth.append(link);
  root.append(auth);
  click(link);
  assert.equal(root.ownerDocument.activeElement.dataset.paymentHandoffId, row.handoff_id);
  const picker = root.ownerDocument.createElement('button');
  picker.dataset.lacAction = 'select_device';
  picker.dataset.lacTag = 'DevicePicker';
  picker.dataset.itemId = 'device-a';
  root.append(picker);
  click(picker);
  await flush();
  assert.equal(root.ownerDocument.activeElement.dataset.paymentHandoffId, row.handoff_id);
  for (const action of ['fallback', 'reconnect', 'cancel']) {
    click(root.querySelector(`button[data-handoff-action="${action}"]`));
    await flush();
  }
  assert.deepEqual(calls.filter(call => call.options).map(call => call.url.split('/').at(-1)), ['fallback', 'reconnect', 'readback', 'cancel']);
  assert.match(root.content, /Handoff cancelled/);
  feature.dispose();
});

test('byte-mode QR matches the Model 2 level-L mask-zero symbol', () => {
  const matrix = encodeMerchantQR('HELLO');
  const stream = matrix.map(row => row.map(Number).join('')).join('');
  assert.equal(matrix.length, 21);
  assert.equal(createHash('sha256').update(stream).digest('hex'), 'e349ee3a1b2fc2632d4defa04a0168eadfa858328b58859f79b8c7f503b82c8e');
  assert.equal(encodeMerchantQR('x'.repeat(2954)), null);
  assert.equal(encodeMerchantQR('x'.repeat(2953)).length, 177);
});
