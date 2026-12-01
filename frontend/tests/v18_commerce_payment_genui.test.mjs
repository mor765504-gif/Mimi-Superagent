import test from 'node:test';
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { spawnSync } from 'node:child_process';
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
  redactSensitivePaymentFields,
} from '../web/shared/genui/templates/commerce-payment.js';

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

test('PAY02 renders signed commerce & payment blocks cleanly with UserTakeoverGate pause-observation attributes', () => {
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
  assert.match(rendered.html, /data-host-takeover="true"/);
  assert.match(rendered.html, /data-pause-agent-observation="true"/);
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
