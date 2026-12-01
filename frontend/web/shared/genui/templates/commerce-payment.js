// PAY02 Commerce & Payment GenUI Blocks (V18 additive extension).
// Zero Node built-ins; safe for browser ES modules, Node, and validate.mjs.
// Enforces MGRS E3/G12 (no model self-approval, no forged/unsigned payment blocks)
// and strict sensitive-field redaction (PAN/CVV/PIN/secrets never in model/logs/GenUI state).

import { safeHref, safeMediaUrl } from '../markdown.js';
import { language } from '../../i18n.js';
import { parseMarkup, redactSecrets, isSecretKey } from '../plain-projector.js';

export const COMMERCE_PAYMENT_EXTENSION_VERSION = 'mimi-ui-ext/v18-commerce-1';

function freeze(o) {
  Object.values(o).forEach(v => {
    if (v && typeof v === 'object') freeze(v);
  });
  return Object.freeze(o);
}

export const COMMERCE_PAYMENT_TAGS = freeze({
  ProductCard: {
    p: {
      product_id: 's',
      title: 's',
      price: 's',
      currency: 's',
      merchant: 's',
      source: 's',
      url: 's',
      image_ref: 's',
      availability: ['in_stock', 'out_of_stock', 'limited', 'unverified'],
      ref: 's',
    },
    need: ['title', 'price', 'currency', 'merchant'],
  },
  CheckoutSummary: {
    p: {
      order_ref: 's',
      provider: 's',
      merchant_id: 's',
      merchant_name: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      quote_expires_at: 's',
      sandbox_mode: 'b',
      status: 's',
      card_brand: 's',
      payment_method_last4: 's',
      supported_brands: 's',
      host_signature: 's',
      signature_alg: 's',
      items: 's',
    },
    need: ['order_ref', 'amount_minor', 'currency', 'merchant_name', 'host_signature'],
  },
  UserTakeoverGate: {
    p: {
      order_ref: 's',
      provider: 's',
      merchant_id: 's',
      merchant_name: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      takeover_nonce: 's',
      checkout_url: 's',
      pause_observation: 'b',
      mgrs_policy: 's',
      sandbox_mode: 'b',
      card_brand: 's',
      payment_method_last4: 's',
      supported_brands: 's',
      host_signature: 's',
      signature_alg: 's',
    },
    need: ['order_ref', 'amount_minor', 'currency', 'takeover_nonce', 'host_signature'],
  },
  PaymentReceipt: {
    p: {
      receipt_id: 's',
      order_ref: 's',
      effect_id: 's',
      provider: 's',
      provider_tx_id: 's',
      merchant_id: 's',
      merchant_name: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      provider_status: ['succeeded', 'refunded', 'cancelled'],
      issued_at: 's',
      sandbox_mode: 'b',
      card_brand: 's',
      payment_method_last4: 's',
      host_signature: 's',
      signature_alg: 's',
    },
    need: ['receipt_id', 'order_ref', 'effect_id', 'provider', 'amount_minor', 'currency', 'provider_status', 'host_signature'],
  },
  PriceChangeAlert: {
    p: {
      order_ref: 's',
      provider: 's',
      merchant_name: 's',
      currency: 's',
      previous_amount_minor: 'n',
      current_amount_minor: 'n',
      previous_amount_display: 's',
      current_amount_display: 's',
      requires_reconfirmation: 'b',
      sandbox_mode: 'b',
      host_signature: 's',
      signature_alg: 's',
    },
    need: ['order_ref', 'currency', 'previous_amount_minor', 'current_amount_minor', 'host_signature'],
  },
  PaymentUnknownReconcile: {
    p: {
      order_ref: 's',
      effect_id: 's',
      idempotency_key: 's',
      provider: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      status: 's',
      reason: 's',
      reconcile_only: 'b',
      never_double_charge: 'b',
      sandbox_mode: 'b',
      host_signature: 's',
      signature_alg: 's',
    },
    need: ['order_ref', 'effect_id', 'idempotency_key', 'amount_minor', 'currency', 'host_signature'],
  },
});

const SIGNED_PAYMENT_TAGS = new Set([
  'CheckoutSummary',
  'UserTakeoverGate',
  'PaymentReceipt',
  'PriceChangeAlert',
  'PaymentUnknownReconcile',
]);

const SENSITIVE_PAYMENT_KEY_RE = /^(?:pan|card[_-]?number|cc[_-]?number|cvv2?|cvc|cid|security[_-]?code|pin|card[_-]?pin|atm[_-]?pin|pay[_-]?password|payment[_-]?password|expiry|exp[_-]?month|exp[_-]?year|track[12]|iban|routing[_-]?number|bank[_-]?account[_-]?pin)$/i;
const SAFE_REF_KEYS = new Set([
  'order_ref', 'quote_ref', 'product_ref', 'receipt_ref',
  'credential_ref', 'token_ref', 'hosted_field_session_ref',
  'payment_method_last4',
]);
const PAN_SEQ_RE = /(?<!\d)(?:\d[ -]?){13,19}(?!\d)/g;
const CVV_KV_RE = /\b(cvv2?|cvc|pin|pan|card_number|pay_password)\s*[:=]\s*['"]?([A-Za-z0-9*-]{3,24})['"]?/gi;
const PAYMENT_SECRET_RE = /\b(?:sk_(?:live|test)_[A-Za-z0-9]{12,}|whsec_[A-Za-z0-9]{12,})\b/g;

export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[c]));

function luhnOk(digits) {
  if (!/^\d{13,19}$/.test(digits)) return false;
  let sum = 0;
  let dbl = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let n = Number(digits[i]);
    if (dbl) {
      n *= 2;
      if (n > 9) n -= 9;
    }
    sum += n;
    dbl = !dbl;
  }
  return sum % 10 === 0;
}

export function redactSensitiveText(text) {
  if (text == null) return '';
  let out = redactSecrets(String(text));
  out = out.replace(PAN_SEQ_RE, raw => {
    const digits = raw.replace(/[ -]/g, '');
    return digits.length >= 13 && (luhnOk(digits) || digits.length >= 15) ? '[REDACTED_PAN]' : raw;
  });
  out = out.replace(CVV_KV_RE, (_, key) => `${key}=[REDACTED]`);
  out = out.replace(PAYMENT_SECRET_RE, '[REDACTED_SECRET]');
  return out;
}

export function isSensitivePaymentKey(key) {
  if (typeof key !== 'string' || !key) return false;
  const k = key.trim();
  if (SAFE_REF_KEYS.has(k.toLowerCase()) || k.toLowerCase().endsWith('_ref')) return false;
  return SENSITIVE_PAYMENT_KEY_RE.test(k) || isSecretKey(k);
}

export function containsSensitivePaymentFields(value, depth = 0) {
  if (depth > 8 || value == null) return false;
  if (typeof value === 'string') return redactSensitiveText(value) !== value;
  if (Array.isArray(value)) return value.some(v => containsSensitivePaymentFields(v, depth + 1));
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (isSensitivePaymentKey(k)) return true;
      if (containsSensitivePaymentFields(v, depth + 1)) return true;
    }
  }
  return false;
}

export function redactSensitivePaymentFields(value, depth = 0) {
  if (depth > 8) return '[...]';
  if (value == null || typeof value === 'boolean' || typeof value === 'number') return value;
  if (typeof value === 'string') return redactSensitiveText(value);
  if (Array.isArray(value)) return value.map(v => redactSensitivePaymentFields(v, depth + 1));
  if (typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      if (k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
      out[k] = isSensitivePaymentKey(k) ? '[REDACTED]' : redactSensitivePaymentFields(v, depth + 1);
    }
    return out;
  }
  return redactSensitiveText(String(value));
}

// Pure-JS SHA-256 + HMAC-SHA256 (zero Node built-ins; matches Python hmac.new(..., sha256)).
const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

function sha256Bytes(bytes) {
  const bitLen = bytes.length * 8;
  const withPad = new Uint8Array(((bytes.length + 9 + 63) >> 6) << 6);
  withPad.set(bytes);
  withPad[bytes.length] = 0x80;
  const view = new DataView(withPad.buffer);
  view.setUint32(withPad.length - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(withPad.length - 4, bitLen >>> 0, false);

  const H = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ]);
  const W = new Uint32Array(64);
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));

  for (let off = 0; off < withPad.length; off += 64) {
    for (let i = 0; i < 16; i++) W[i] = view.getUint32(off + i * 4, false);
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(W[i - 15], 7) ^ rotr(W[i - 15], 18) ^ (W[i - 15] >>> 3);
      const s1 = rotr(W[i - 2], 17) ^ rotr(W[i - 2], 19) ^ (W[i - 2] >>> 10);
      W[i] = (W[i - 16] + s0 + W[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + SHA256_K[i] + W[i]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g; g = f; f = e; e = (d + temp1) >>> 0;
      d = c; c = b; b = a; a = (temp1 + temp2) >>> 0;
    }
    H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0;
    H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0;
    H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0;
    H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0;
  }
  const out = new Uint8Array(32);
  const outView = new DataView(out.buffer);
  for (let i = 0; i < 8; i++) outView.setUint32(i * 4, H[i], false);
  return out;
}

export function hmacSha256Hex(secretKey, message) {
  const enc = new TextEncoder();
  let keyBytes = enc.encode(String(secretKey));
  if (keyBytes.length > 64) keyBytes = sha256Bytes(keyBytes);
  const ipad = new Uint8Array(64);
  const opad = new Uint8Array(64);
  for (let i = 0; i < 64; i++) {
    const kb = keyBytes[i] || 0;
    ipad[i] = kb ^ 0x36;
    opad[i] = kb ^ 0x5c;
  }
  const msgBytes = enc.encode(String(message));
  const innerInput = new Uint8Array(64 + msgBytes.length);
  innerInput.set(ipad);
  innerInput.set(msgBytes, 64);
  const innerHash = sha256Bytes(innerInput);
  const outerInput = new Uint8Array(64 + 32);
  outerInput.set(opad);
  outerInput.set(innerHash, 64);
  const digest = sha256Bytes(outerInput);
  return [...digest].map(b => b.toString(16).padStart(2, '0')).join('');
}

function stableSortValue(value) {
  if (Array.isArray(value)) return value.map(stableSortValue);
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.keys(value).sort().map(k => [k, stableSortValue(value[k])]),
    );
  }
  return value;
}

export function canonicalCommercePayload(payload) {
  const clean = {};
  for (const [k, v] of Object.entries(payload || {})) {
    if (k === 'host_signature' || k === 'signature_alg') continue;
    clean[k] = v;
  }
  return JSON.stringify(stableSortValue(clean));
}

export function signCommercePayload(payload, secretKey) {
  if (!secretKey) throw new Error('signing_key_required');
  if (containsSensitivePaymentFields(payload)) {
    throw new Error('sensitive_payment_field_forbidden');
  }
  const sig = hmacSha256Hex(secretKey, canonicalCommercePayload(payload));
  return { ...payload, signature_alg: 'hmac-sha256', host_signature: sig };
}

function constantTimeHexEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export function hasCommercePaymentTags(rawMarkup) {
  if (typeof rawMarkup !== 'string' || !rawMarkup) return false;
  for (const tag of Object.keys(COMMERCE_PAYMENT_TAGS)) {
    if (new RegExp(`<${tag}(?:[\\s/>]|$)`).test(rawMarkup)) return true;
  }
  return false;
}

function normalizeMarkupNodeToBlock(node) {
  const props = { type: node.t };
  const schema = COMMERCE_PAYMENT_TAGS[node.t]?.p || {};
  for (const [k, rawVal] of Object.entries(node.a || {})) {
    const ty = schema[k];
    if (ty === 'n' && typeof rawVal === 'string' && rawVal.trim() !== '' && Number.isFinite(Number(rawVal))) {
      props[k] = Number(rawVal);
    } else if (ty === 'b' && (rawVal === 'true' || rawVal === 'false' || typeof rawVal === 'boolean')) {
      props[k] = rawVal === true || rawVal === 'true';
    } else if (k === 'items' && typeof rawVal === 'string' && rawVal.trim().startsWith('[')) {
      try { props[k] = JSON.parse(rawVal); } catch { props[k] = rawVal; }
    } else {
      props[k] = rawVal;
    }
  }
  return props;
}

export function extractCommerceBlocksFromMarkup(rawMarkup) {
  const parsed = parseMarkup(rawMarkup);
  const blocks = [];
  const walk = node => {
    if (!node || typeof node !== 'object') return;
    if (COMMERCE_PAYMENT_TAGS[node.t]) {
      blocks.push(normalizeMarkupNodeToBlock(node));
    } else if (node.t === 'Button' && node.a?.turn && /pay|charge|confirm_payment|checkout/i.test(String(node.a.turn))) {
      blocks.push({ type: '__ForbiddenModelPayButton', raw: node.a });
    }
    for (const c of node.k || []) walk(c);
  };
  walk(parsed.root);
  return { blocks, parseErrors: parsed.D || [] };
}

export function validateCommercePaymentBlock(block, deps = {}) {
  const diagnostics = [];
  if (!block || typeof block !== 'object') {
    return { valid: false, diagnostics: ['commerce_block_must_be_object'], redacted: null };
  }

  // Handle markup wrapper
  if (typeof block.raw_markup === 'string' && !block.type && !block.blocks) {
    const { blocks, parseErrors } = extractCommerceBlocksFromMarkup(block.raw_markup);
    if (parseErrors.length) diagnostics.push(...parseErrors);
    if (!blocks.length) diagnostics.push('no_commerce_payment_blocks_found');
    if (containsSensitivePaymentFields(block.raw_markup)) {
      diagnostics.push('sensitive_payment_field_forbidden');
    }
    const results = blocks.map(b => validateCommercePaymentBlock(b, deps));
    for (const r of results) diagnostics.push(...r.diagnostics);
    const dedup = [...new Set(diagnostics)];
    return {
      valid: dedup.length === 0,
      diagnostics: dedup,
      blocks: results.map(r => r.redacted),
      redacted: results.map(r => r.redacted),
    };
  }

  // Handle array wrapper
  if (Array.isArray(block.blocks)) {
    const results = block.blocks.map(b => validateCommercePaymentBlock(b, deps));
    for (const r of results) diagnostics.push(...r.diagnostics);
    const dedup = [...new Set(diagnostics)];
    return {
      valid: dedup.length === 0,
      diagnostics: dedup,
      blocks: results.map(r => r.redacted),
      redacted: results.map(r => r.redacted),
    };
  }

  const tag = block.type || block.tag;
  if (tag === '__ForbiddenModelPayButton') {
    return {
      valid: false,
      diagnostics: ['mgrs_e3_g12_self_approval_forbidden'],
      redacted: redactSensitivePaymentFields(block),
    };
  }
  const spec = COMMERCE_PAYMENT_TAGS[tag];
  if (!spec) {
    return {
      valid: false,
      diagnostics: [`unknown_commerce_payment_tag:${String(tag || '')}`],
      redacted: redactSensitivePaymentFields(block),
    };
  }

  let signatureVerified = false;

  // 2. MGRS E3/G12 self-approval rejection
  if (
    block.model_approved === true ||
    block.auto_approve === true ||
    block.skip_user_takeover === true ||
    block.actor === 'model' ||
    block.actor === 'genui' ||
    block.actor === 'assistant'
  ) {
    diagnostics.push('mgrs_e3_g12_self_approval_forbidden');
  }

  // 3. Required fields check
  for (const reqField of spec.need || []) {
    if (block[reqField] === undefined || block[reqField] === null || block[reqField] === '') {
      diagnostics.push(`missing_required_field:${tag}.${reqField}`);
    }
  }

  // 4. Enum / numeric checks
  for (const [k, ty] of Object.entries(spec.p)) {
    const val = block[k];
    if (val === undefined || val === null) continue;
    if (Array.isArray(ty) && !ty.includes(val)) {
      diagnostics.push(`invalid_enum_field:${tag}.${k}`);
    } else if (ty === 'n' && (typeof val !== 'number' || !Number.isFinite(val) || val < 0)) {
      diagnostics.push(`invalid_numeric_field:${tag}.${k}`);
    }
  }

  // 5. Host signature & server-authoritative readback check for all payment-critical blocks
  if (SIGNED_PAYMENT_TAGS.has(tag)) {
    const sig = block.host_signature;
    const alg = block.signature_alg;
    const hasVerifier =
      typeof deps.verifySignature === 'function' ||
      (typeof deps.secretKey === 'string' && deps.secretKey.length > 0);
    if (!hasVerifier && deps.allowStaticSchemaOnly !== true) {
      diagnostics.push('payment_signature_verifier_missing_fail_closed');
    }
    if (typeof sig !== 'string' || !sig.trim() || (alg && alg !== 'hmac-sha256')) {
      diagnostics.push('payment_block_unsigned_or_forged');
    } else if (typeof deps.verifySignature === 'function') {
      signatureVerified = deps.verifySignature(block) === true;
      if (!signatureVerified) {
        diagnostics.push('payment_block_signature_invalid');
      }
    } else if (typeof deps.secretKey === 'string' && deps.secretKey) {
      const expected = hmacSha256Hex(deps.secretKey, canonicalCommercePayload(block));
      signatureVerified = constantTimeHexEqual(sig, expected);
      if (!signatureVerified) {
        diagnostics.push('payment_block_signature_invalid');
      }
    } else if (deps.allowStaticSchemaOnly === true) {
      if (!/^[0-9a-f]{64}$/i.test(sig)) {
        diagnostics.push('payment_block_signature_invalid');
      }
    }

    // Check server-authoritative order amount/currency readback when hostOrders/resolveRef is supplied
    const orderRef = block.order_ref;
    const hostOrder =
      (deps.hostOrders && typeof deps.hostOrders === 'object' ? deps.hostOrders[orderRef] : null) ||
      (typeof deps.resolveRef === 'function' ? deps.resolveRef(orderRef) : null);
    if (hostOrder && typeof hostOrder === 'object') {
      if (
        tag !== 'PriceChangeAlert' &&
        hostOrder.amount_minor != null &&
        Number(block.amount_minor) !== Number(hostOrder.amount_minor)
      ) {
        diagnostics.push('server_amount_mismatch');
      }
      if (hostOrder.currency && block.currency && String(block.currency) !== String(hostOrder.currency)) {
        diagnostics.push('server_currency_mismatch');
      }
    }
  }

  // Exempt only independently authenticated, fixed-format host metadata;
  // static validation and raw/unsigned inputs keep the normal redaction policy.
  const scan = { ...block };
  if (signatureVerified && block.signature_alg === 'hmac-sha256') {
    if (typeof block.host_signature === 'string' && /^[0-9a-f]{64}$/.test(block.host_signature)) delete scan.host_signature;
    if (typeof block.effect_id === 'string' && /^[0-9a-f]{24}$/.test(block.effect_id)) delete scan.effect_id;
  }
  if (containsSensitivePaymentFields(scan)) diagnostics.push('sensitive_payment_field_forbidden');

  const dedup = [...new Set(diagnostics)];
  return {
    valid: dedup.length === 0,
    diagnostics: dedup,
    redacted: redactSensitivePaymentFields(block),
  };
}

const CARD_BRAND_SVGS = Object.freeze({
  visa:
    '<svg class="gu-card-brand-svg" viewBox="0 0 38 24" width="34" height="22" aria-hidden="true" focusable="false">' +
    '<rect x="0.5" y="0.5" width="37" height="23" rx="4" fill="#1A1F71" stroke="rgba(255,255,255,0.22)"/>' +
    '<path d="M6.5 7.2L8.7 15.5H10.5L12.7 7.2H10.8L9.6 12.7L8.4 7.2H6.5Z" fill="#FFFFFF"/>' +
    '<path d="M13.9 7.2H15.8V15.5H13.9V7.2Z" fill="#FFFFFF"/>' +
    '<path d="M22.1 8.8C21.5 8.5 20.9 8.3 20.2 8.3C19.5 8.3 19.1 8.6 19.1 9.0C19.1 9.5 19.7 9.7 20.6 10.1C21.9 10.6 22.7 11.3 22.7 12.6C22.7 14.4 21.3 15.6 19.2 15.6C18.2 15.6 17.4 15.4 16.8 15.0L17.3 13.5C17.9 13.8 18.6 14.1 19.3 14.1C20.1 14.1 20.7 13.7 20.7 13.0C20.7 12.4 20.2 12.1 19.1 11.7C17.8 11.2 17.1 10.5 17.1 9.3C17.1 7.8 18.4 6.9 20.3 6.9C21.2 6.9 22.0 7.1 22.5 7.4L22.1 8.8Z" fill="#FFFFFF"/>' +
    '<path d="M26.7 7.2L23.4 15.5H25.3L25.9 13.9H28.8L29.3 15.5H31.2L28.5 7.2H26.7ZM26.5 12.4L27.4 9.5L28.3 12.4H26.5Z" fill="#FFFFFF"/>' +
    '<rect x="4" y="18.2" width="30" height="2" rx="1" fill="#F7B600"/>' +
    '</svg>',
  mastercard:
    '<svg class="gu-card-brand-svg" viewBox="0 0 38 24" width="34" height="22" aria-hidden="true" focusable="false">' +
    '<rect x="0.5" y="0.5" width="37" height="23" rx="4" fill="#1B1F28" stroke="rgba(255,255,255,0.18)"/>' +
    '<circle cx="14.2" cy="12" r="6.8" fill="#EB001B"/>' +
    '<circle cx="23.8" cy="12" r="6.8" fill="#F79E1B"/>' +
    '<path d="M19 7.18A6.8 6.8 0 0 1 19 16.82A6.8 6.8 0 0 1 19 7.18Z" fill="#FF5F00"/>' +
    '</svg>',
  unionpay:
    '<svg class="gu-card-brand-svg" viewBox="0 0 38 24" width="34" height="22" aria-hidden="true" focusable="false">' +
    '<rect x="0.5" y="0.5" width="37" height="23" rx="4" fill="#F8FAFC" stroke="rgba(24,28,38,0.16)"/>' +
    '<path d="M6.5 4.2H16.0L13.0 19.8H3.5Z" fill="#E21836"/>' +
    '<path d="M15.6 4.2H25.1L22.1 19.8H12.6Z" fill="#00447C"/>' +
    '<path d="M24.7 4.2H34.5L31.5 19.8H21.7Z" fill="#007B84"/>' +
    '</svg>',
});

function formatCardBrandLabel(brand, en = language() === 'en') {
  const b = String(brand || '').trim().toLowerCase();
  if (b === 'visa') return 'Visa';
  if (b === 'mastercard') return 'Mastercard';
  if (b === 'unionpay') return en ? 'UnionPay' : '银联 UnionPay';
  return String(brand || '').trim();
}

/**
 * Render a non-interactive card network SVG badge (`<span><svg>...</svg></span>`)
 * for Visa, Mastercard, or UnionPay without external URLs.
 */
export function renderCardBrandBadgeHTML(brand, opts = {}) {
  const b = String(brand || '').trim().toLowerCase();
  const svg = CARD_BRAND_SVGS[b];
  if (!svg) return '';
  const en = typeof opts.en === 'boolean' ? opts.en : language() === 'en';
  const label = opts.label || formatCardBrandLabel(b, en);
  const showLabel = opts.showLabel === true;
  const compact = opts.compact === true;
  const cls = [
    'gu-card-brand-badge',
    `gu-card-brand-${b}`,
    compact ? 'is-compact' : '',
  ].filter(Boolean).join(' ');
  return `<span class="${cls}" data-card-brand-badge="${esc(b)}">${svg}${showLabel ? `<span class="gu-card-brand-label">${esc(label)}</span>` : ''}</span>`;
}

function formatPaymentMethodDisplay(brand, last4) {
  const label = formatCardBrandLabel(brand);
  const digits = String(last4 || '').trim();
  if (label && digits) return `${label} •••• ${digits}`;
  if (digits) return `•••• ${digits}`;
  return label;
}

function resolveHostOrderForBlock(orderRef, deps) {
  if (!orderRef || !deps || typeof deps !== 'object') return null;
  if (deps.hostOrders && typeof deps.hostOrders === 'object' && Object.prototype.hasOwnProperty.call(deps.hostOrders, orderRef)) {
    return deps.hostOrders[orderRef];
  }
  if (typeof deps.resolveRef === 'function') {
    return deps.resolveRef(orderRef);
  }
  return null;
}

function renderSingleCommerceNode(block, deps = {}) {
  const tag = block.type || block.tag;
  const safe = redactSensitivePaymentFields(block);

  if (tag === 'ProductCard') {
    const url = safeHref(safe.url || '');
    const imgUrl = deps.resolveRef && safe.image_ref ? safeMediaUrl(deps.resolveRef(safe.image_ref)?.image_url || '') : '';
    const avail = safe.availability || (safe.ref ? 'in_stock' : 'unverified');
    return `<article class="gu-commerce-card gu-product-card" data-commerce-tag="ProductCard" data-product-id="${esc(safe.product_id || '')}" data-availability="${esc(avail)}">` +
      `${imgUrl ? `<img class="gu-product-img" src="${esc(imgUrl)}" alt="${esc(safe.title)}" loading="lazy">` : ''}` +
      `<header><b>${url ? `<a class="md-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(safe.title)}</a>` : esc(safe.title)}</b>` +
      `<span class="gu-product-price">${esc(safe.price)} ${esc(safe.currency)}</span></header>` +
      `<div class="gu-product-meta"><span>${esc(safe.merchant)}</span>${safe.source ? `<small>${esc(safe.source)}</small>` : ''}</div></article>`;
  }

  if (tag === 'CheckoutSummary') {
    const amt = formatSandboxAmount(safe.amount_minor, safe.currency);
    const items = Array.isArray(safe.items) ? safe.items : [];
    const itemsHtml = items.length
      ? `<ul class="gu-checkout-items">${items.map(it => `<li><span>${esc(it.title || it.sku)}</span> × ${esc(it.quantity)}</li>`).join('')}</ul>`
      : '';
    const brandsAttr = Array.isArray(safe.supported_brands) && safe.supported_brands.length
      ? ` data-supported-brands="${esc(safe.supported_brands.join(','))}"`
      : '';
    const methodText = formatPaymentMethodDisplay(safe.card_brand, safe.payment_method_last4);
    return `<section class="gu-commerce-card gu-checkout-summary" data-commerce-tag="CheckoutSummary" data-order-ref="${esc(safe.order_ref)}" data-provider="${esc(safe.provider || '')}" data-sandbox="${safe.sandbox_mode !== false ? 'true' : 'false'}"${brandsAttr}${safe.card_brand ? ` data-card-brand="${esc(safe.card_brand)}"` : ''}${safe.payment_method_last4 ? ` data-last4="${esc(safe.payment_method_last4)}"` : ''}>` +
      `<header><b>${esc(safe.merchant_name)}</b><span class="gu-checkout-total">${esc(amt)}</span></header>` +
      `${itemsHtml}<footer class="gu-checkout-meta"><span>订单 ${esc(safe.order_ref)}</span>${methodText ? `<small>${esc(methodText)}</small>` : ''}${safe.quote_expires_at ? `<small>报价有效期 ${esc(safe.quote_expires_at)}</small>` : ''}</footer></section>`;
  }

  if (tag === 'UserTakeoverGate') {
    const amt = formatSandboxAmount(safe.amount_minor, safe.currency);
    const en = language() === 'en';
    const merchant = safe.merchant_name || safe.merchant_id || '';
    if (!deps?.trustedHandoff) {
      // No authenticated payment handoff is mounted. Quote identity is not checkout authority.
      return `<section class="gu-commerce-card gu-takeover-gate" role="status" data-commerce-tag="UserTakeoverGate" data-takeover-state="unavailable">` +
        `<header><b>${en ? 'Payment handoff unavailable' : '支付接管暂不可用'}</b><span>${esc(amt)}</span></header>` +
        `<p class="gu-text">${esc([merchant, safe.provider].filter(Boolean).join(' · '))}</p>` +
        `<p class="gu-text">${en ? 'This card did not initiate a payment. Do not enter payment information here.' : '此卡片未发起付款，请勿在这里输入支付信息。'}</p></section>`;
    }

    const rawBrands = Array.isArray(safe.supported_brands)
      ? safe.supported_brands
      : (typeof safe.supported_brands === 'string' && safe.supported_brands.trim()
          ? safe.supported_brands.split(',').map(s => s.trim().toLowerCase()).filter(Boolean)
          : []);
    const brands = rawBrands.length ? rawBrands : ['visa', 'mastercard', 'unionpay'];
    const methodText = formatPaymentMethodDisplay(safe.card_brand, safe.payment_method_last4) ||
      brands.map(b => formatCardBrandLabel(b, en)).join(' / ');
    const badgesHtml = brands.map(b => renderCardBrandBadgeHTML(b, { compact: true, en })).join('');
    return `<section class="gu-commerce-card gu-takeover-gate" data-commerce-tag="UserTakeoverGate" data-takeover-state="pending" data-order-ref="${esc(safe.order_ref)}" data-takeover-nonce="${esc(safe.takeover_nonce)}" data-pause-agent-observation="true" data-supported-brands="${esc(brands.join(','))}"${safe.card_brand ? ` data-card-brand="${esc(safe.card_brand)}"` : ''}>` +
      `<header><b>${en ? 'Sandbox Payment · User Takeover' : '沙盒支付 · 本人接管'}</b><span>${esc(amt)}</span></header>` +
      `<p class="gu-text">${esc([merchant, safe.provider].filter(Boolean).join(' · '))}</p>` +
      `<div class="gu-ps-card-brands" data-supported-brand-badges="true">${badgesHtml ? `<span class="gu-ps-brand-icons">${badgesHtml}</span>` : ''}<span class="gu-text">${esc(methodText)}</span></div>` +
      `<div class="gu-acts"><button type="button" class="gu-btn gu-btn-primary" data-host-takeover-confirm="true" data-order-ref="${esc(safe.order_ref)}" data-takeover-nonce="${esc(safe.takeover_nonce)}" data-pause-agent-observation="true" data-merchant-name="${esc(merchant)}" data-amount-display="${esc(amt)}" data-supported-brands="${esc(brands.join(','))}"${safe.card_brand ? ` data-card-brand="${esc(safe.card_brand)}"` : ''}>${en ? 'Enter Sandbox Card & Pay' : '本人接管并填写沙盒卡支付'}</button></div></section>`;
  }

  if (tag === 'PaymentReceipt') {
    const amt = formatSandboxAmount(safe.amount_minor, safe.currency);
    const methodDisplay = formatPaymentMethodDisplay(safe.card_brand, safe.payment_method_last4);
    const methodBadge = safe.card_brand ? renderCardBrandBadgeHTML(safe.card_brand, { compact: true }) : '';
    const brandAttr = safe.card_brand ? ` data-card-brand="${esc(safe.card_brand)}"` : '';
    const last4Attr = safe.payment_method_last4 ? ` data-last4="${esc(safe.payment_method_last4)}"` : '';
    return `<section class="gu-commerce-card gu-payment-receipt" data-commerce-tag="PaymentReceipt" data-receipt-id="${esc(safe.receipt_id)}" data-order-ref="${esc(safe.order_ref)}" data-effect-id="${esc(safe.effect_id)}" data-provider-status="${esc(safe.provider_status)}"${brandAttr}${last4Attr}>` +
      `<header><b>支付回执 · ${esc(safe.provider_status)}</b><span>${esc(amt)}</span></header>` +
      `<dl class="gu-tool-kv"><dt>回执号</dt><dd>${esc(safe.receipt_id)}</dd><dt>订单号</dt><dd>${esc(safe.order_ref)}</dd><dt>幂等凭证</dt><dd>${esc(safe.effect_id)}</dd>${methodDisplay ? `<dt>支付方式</dt><dd class="gu-pay-method">${methodBadge}<span>${esc(methodDisplay)}</span></dd>` : ''}</dl></section>`;
  }

  if (tag === 'PriceChangeAlert') {
    const prev = formatSandboxAmount(safe.previous_amount_minor, safe.currency);
    const curr = formatSandboxAmount(safe.current_amount_minor, safe.currency);
    return `<section class="gu-commerce-card gu-price-change-alert" role="alert" data-commerce-tag="PriceChangeAlert" data-order-ref="${esc(safe.order_ref)}" data-reconfirm-required="true">` +
      `<header><b>价格发生变动，需重新确认</b></header>` +
      `<p class="gu-text">原报价 ${esc(prev)} → 最新报价 ${esc(curr)}（原确认已失效，请本人重新接管确认）</p></section>`;
  }

  if (tag === 'PaymentUnknownReconcile') {
    return `<section class="gu-commerce-card gu-payment-unknown" role="status" data-commerce-tag="PaymentUnknownReconcile" data-order-ref="${esc(safe.order_ref)}" data-effect-id="${esc(safe.effect_id)}" data-never-double-charge="true">` +
      `<header><b>支付状态未确认（UNKNOWN）</b></header>` +
      `<p class="gu-text">已锁定同一幂等凭证 ${esc(safe.effect_id)}，禁止重复扣款；请先向支付渠道对账。</p>` +
      `<div class="gu-acts"><button type="button" class="gu-btn" data-host-reconcile="true" data-order-ref="${esc(safe.order_ref)}" data-effect-id="${esc(safe.effect_id)}">查询真实支付结果</button></div></section>`;
  }

  return '';
}

function formatSandboxAmount(minor, currency) {
  const code = typeof currency === 'string' ? currency.toUpperCase() : '';
  if (!Number.isSafeInteger(minor) || minor < 0 || !/^[A-Z]{3}$/.test(code)) return '—';
  if (code === 'KRW' || code === 'JPY') return `${minor} ${code}`;
  // Match the sandbox's two-decimal default without floating-point rounding.
  return `${Math.floor(minor / 100)}.${String(minor % 100).padStart(2, '0')} ${code}`;
}

function projectCommercePlainText(blocks, deps = {}) {
  return blocks.map(b => {
    const tag = b.type || b.tag;
    if (tag === 'ProductCard') return `[商品] ${b.title} · ${b.price} ${b.currency} (${b.merchant})`;
    if (tag === 'CheckoutSummary') return `[结算单] ${b.merchant_name} · ${formatSandboxAmount(b.amount_minor, b.currency)} (order: ${b.order_ref})`;
    if (tag === 'UserTakeoverGate') {
      const state = deps?.trustedHandoff
        ? (language() === 'en' ? 'User payment takeover required' : '沙盒支付 · 等待本人接管')
        : (language() === 'en' ? 'Payment handoff unavailable' : '支付接管暂不可用');
      return `[${state}] ${b.order_ref} · ${formatSandboxAmount(b.amount_minor, b.currency)}`;
    }
    if (tag === 'PaymentReceipt') {
      const method = formatPaymentMethodDisplay(b.card_brand, b.payment_method_last4);
      return `[支付回执] ${b.receipt_id} · ${b.provider_status} · ${formatSandboxAmount(b.amount_minor, b.currency)}${method ? ` · ${method}` : ''}`;
    }
    if (tag === 'PriceChangeAlert') return `[价格变动提醒] ${b.order_ref}：${formatSandboxAmount(b.previous_amount_minor, b.currency)} -> ${formatSandboxAmount(b.current_amount_minor, b.currency)}`;
    if (tag === 'PaymentUnknownReconcile') return `[支付待对账] ${b.order_ref} · effect=${b.effect_id} (禁止重复扣款)`;
    return '';
  }).filter(Boolean).join('\n');
}

export function renderCommercePaymentBlock(block, deps = {}) {
  const safeDeps = deps && typeof deps === 'object' ? { ...deps, allowStaticSchemaOnly: false } : { allowStaticSchemaOnly: false };
  const validation = validateCommercePaymentBlock(block, safeDeps);
  if (!validation.valid) {
    const diagText = validation.diagnostics.join('；');
    return {
      valid: false,
      actions_enabled: false,
      diagnostics: validation.diagnostics,
      html: `<div class="gu-err gu-pay-rejected" role="alert" data-commerce-valid="false">支付/商品卡片未通过安全核验：${esc(redactSensitiveText(diagText))}</div>`,
      plain_text: `支付/商品卡片已拦截：${redactSensitiveText(diagText)}`,
      blocks: [],
    };
  }
  const rawNodes = Array.isArray(validation.blocks) ? validation.blocks : [validation.redacted];
  const nodes = [];
  for (const node of rawNodes) {
    const tag = node.type || node.tag;
    if (safeDeps.trustedHandoff && tag === 'UserTakeoverGate') {
      const hostOrder = resolveHostOrderForBlock(node.order_ref, safeDeps);
      if (hostOrder && String(hostOrder.status || '').toUpperCase() === 'SUCCEEDED') {
        const receiptCandidate = hostOrder.payment_receipt ||
          (hostOrder.genui_block && (hostOrder.genui_block.type === 'PaymentReceipt' || hostOrder.genui_block.tag === 'PaymentReceipt')
            ? hostOrder.genui_block
            : null);
        if (!receiptCandidate) {
          return {
            valid: false,
            actions_enabled: false,
            diagnostics: ['payment_receipt_missing_or_unverified'],
            html: `<div class="gu-err gu-pay-rejected" role="alert" data-commerce-valid="false">支付/商品卡片未通过安全核验：payment_receipt_missing_or_unverified</div>`,
            plain_text: '支付/商品卡片已拦截：payment_receipt_missing_or_unverified',
            blocks: [],
          };
        }
        const receiptCheck = validateCommercePaymentBlock(receiptCandidate, safeDeps);
        if (!receiptCheck.valid) {
          const diagText = receiptCheck.diagnostics.join('；');
          return {
            valid: false,
            actions_enabled: false,
            diagnostics: receiptCheck.diagnostics,
            html: `<div class="gu-err gu-pay-rejected" role="alert" data-commerce-valid="false">支付/商品卡片未通过安全核验：${esc(redactSensitiveText(diagText))}</div>`,
            plain_text: `支付/商品卡片已拦截：${redactSensitiveText(diagText)}`,
            blocks: [],
          };
        }
        nodes.push(receiptCheck.redacted);
        continue;
      }
    }
    nodes.push(node);
  }
  const html = `<div class="gu-commerce-wrap" data-commerce-valid="true">${nodes.map(n => renderSingleCommerceNode(n, safeDeps)).join('')}</div>`;
  const hasUnavailableTakeover = !safeDeps.trustedHandoff && nodes.some(n => (n.type || n.tag) === 'UserTakeoverGate');
  return {
    valid: true,
    actions_enabled: !hasUnavailableTakeover &&
      (block?.status === undefined || block.status === 'complete'),
    diagnostics: [],
    html,
    plain_text: redactSensitiveText(projectCommercePlainText(nodes, safeDeps)),
    blocks: nodes,
  };
}
