// V18 Life / Apple / Cloud GenUI Extension Blocks (Section 4 Domains).
// Zero Node built-ins; safe for browser ES modules, Node, and validate.mjs.
// Reuses markdown.js escaping/URL sanitization, plain-projector.js markup/secret redaction,
// commerce-payment.js sensitive-field guards, and map-route.js for Maps compatibility.

import { esc, safeHref, safeMediaUrl } from '../markdown.js';
import { language } from '../../i18n.js';
import { parseMarkup, redactSecrets, isSecretKey } from '../plain-projector.js';
import {
  isSensitivePaymentKey,
  containsSensitivePaymentFields,
  redactSensitivePaymentFields,
  redactSensitiveText,
} from './commerce-payment.js';
import {
  renderMapRouteBlock,
  projectMapRoutePlainText,
  sanitizeMapUrl,
} from './map-route.js';

export const LIFE_APPLE_CLOUD_EXTENSION_VERSION = 'mimi-ui-ext/v18-life-apple-cloud-1';

export { esc, esc as escapeHtml };

function freeze(o) {
  Object.values(o).forEach(v => {
    if (v && typeof v === 'object') freeze(v);
  });
  return Object.freeze(o);
}

export const LIFE_APPLE_CLOUD_DOMAINS = freeze({
  maps: ['PlacePicker'],
  weather: ['Weather', 'HourlyForecast', 'DailyForecast'],
  shopping: ['ProductCarousel', 'ProductCompare'],
  delivery: ['RestaurantCard', 'Menu', 'FoodOptions'],
  ride: ['RideOptions', 'FareCompare', 'DriverCard'],
  transaction: ['Cart', 'TransactionApproval'],
  payment: ['PaymentHandoff'],
  auth: ['AuthenticationHandoff', 'DevicePicker'],
  live_status: ['LiveActivity', 'DeliveryStatus', 'RideStatus'],
  after_sales: ['Cancellation', 'RefundStatus'],
  affiliate: ['AffiliateDisclosure'],
  cloud_pc: ['ServerCompare', 'EnvironmentSetup'],
});

export const MAP_COMPAT_TAGS = Object.freeze(['MapView', 'PlaceCard', 'RouteView']);

export const LIFE_APPLE_CLOUD_TAGS = freeze({
  // 1. Maps (missing from map-route.js)
  PlacePicker: {
    p: {
      picker_id: 's',
      title: 's',
      query: 's',
      provider: 's',
      auth_state: 's',
      status: 's',
      destination_region: 's',
      places: 's',
      selected_place_id: 's',
      map_url: 's',
      deep_link: 's',
      confirm_label: 's',
      error_code: 's',
    },
    need: ['title'],
  },

  // 2. Weather
  Weather: {
    p: {
      location: 's',
      condition: 's',
      temp_c: 'n',
      temp_f: 'n',
      feels_like_c: 'n',
      humidity_pct: 'n',
      wind_kph: 'n',
      aqi: 'n',
      unit: ['C', 'F'],
      observed_at: 's',
      source: 's',
      source_url: 's',
      auth_state: 's',
      status: 's',
      error_code: 's',
    },
    need: ['location'],
  },
  HourlyForecast: {
    p: {
      location: 's',
      timezone: 's',
      hours: 's',
      unit: ['C', 'F'],
      observed_at: 's',
      source: 's',
      source_url: 's',
      auth_state: 's',
      status: 's',
      error_code: 's',
    },
    need: ['location'],
  },
  DailyForecast: {
    p: {
      location: 's',
      days: 's',
      unit: ['C', 'F'],
      observed_at: 's',
      source: 's',
      source_url: 's',
      auth_state: 's',
      status: 's',
      error_code: 's',
    },
    need: ['location'],
  },

  // 3. Shopping (missing from commerce-payment.js)
  ProductCarousel: {
    p: {
      carousel_id: 's',
      title: 's',
      items: 's',
      currency: 's',
      source: 's',
      status: 's',
    },
    need: ['title'],
  },
  ProductCompare: {
    p: {
      compare_id: 's',
      title: 's',
      items: 's',
      attributes: 's',
      winner_product_id: 's',
      currency: 's',
      status: 's',
    },
    need: ['title'],
  },

  // 4. Delivery
  RestaurantCard: {
    p: {
      restaurant_id: 's',
      name: 's',
      cuisine: 's',
      rating: 'n',
      delivery_eta_min: 'n',
      delivery_fee: 's',
      min_order: 's',
      currency: 's',
      distance_m: 'n',
      open_now: 'b',
      image_ref: 's',
      image_url: 's',
      url: 's',
      status: 's',
    },
    need: ['name'],
  },
  Menu: {
    p: {
      menu_id: 's',
      restaurant_id: 's',
      restaurant_name: 's',
      categories: 's',
      items: 's',
      currency: 's',
      status: 's',
    },
    need: ['restaurant_name'],
  },
  FoodOptions: {
    p: {
      item_id: 's',
      item_name: 's',
      restaurant_id: 's',
      base_price: 's',
      currency: 's',
      groups: 's',
      selected_options: 's',
      quantity: 'n',
      status: 's',
    },
    need: ['item_name'],
  },

  // 5. Ride
  RideOptions: {
    p: {
      quote_id: 's',
      origin: 's',
      destination: 's',
      options: 's',
      selected_option_id: 's',
      currency: 's',
      provider: 's',
      expires_at: 's',
      status: 's',
    },
    need: ['origin', 'destination'],
  },
  FareCompare: {
    p: {
      compare_id: 's',
      origin: 's',
      destination: 's',
      quotes: 's',
      currency: 's',
      cheapest_quote_id: 's',
      fastest_quote_id: 's',
      status: 's',
    },
    need: ['origin', 'destination'],
  },
  DriverCard: {
    p: {
      trip_id: 's',
      driver_name: 's',
      rating: 'n',
      vehicle_model: 's',
      vehicle_color: 's',
      license_plate: 's',
      eta_min: 'n',
      phone_masked: 's',
      avatar_url: 's',
      image_ref: 's',
      status: 's',
    },
    need: ['trip_id', 'driver_name'],
  },

  // 6. Transaction (missing from commerce-payment.js)
  Cart: {
    p: {
      cart_id: 's',
      merchant_name: 's',
      items: 's',
      subtotal_minor: 'n',
      subtotal_display: 's',
      currency: 's',
      item_count: 'n',
      checkout_url: 's',
      status: 's',
    },
    need: ['cart_id', 'currency'],
  },
  TransactionApproval: {
    p: {
      approval_id: 's',
      order_ref: 's',
      merchant_name: 's',
      action_summary: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      risk_level: ['low', 'medium', 'high'],
      requires_user_takeover: 'b',
      expires_at: 's',
      status: 's',
    },
    need: ['approval_id', 'order_ref', 'merchant_name'],
  },

  // 7. Payment
  PaymentHandoff: {
    p: {
      handoff_id: 's',
      order_ref: 's',
      merchant_name: 's',
      merchant_id: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      paired_devices: 's',
      channel_options: 's',
      selected_channel: 's',
      qr_payload: 's',
      qr_image_url: 's',
      cashier_url: 's',
      cashier_fallback_note: 's',
      app_return_status: 's',
      return_is_not_paid_notice: 's',
      payment_state: 's',
      status: 's',
    },
    need: ['order_ref', 'merchant_name', 'currency'],
  },

  // 8. Auth
  AuthenticationHandoff: {
    p: {
      auth_id: 's',
      provider: 's',
      service_name: 's',
      auth_kind: ['oauth', 'qr', 'device_code', 'passkey', 'apple_id', 'ssh_key', 'manual'],
      auth_state: 's',
      verification_url: 's',
      user_code: 's',
      qr_image_url: 's',
      paired_device_name: 's',
      expires_at: 's',
      status: 's',
      error_code: 's',
    },
    need: ['provider', 'auth_state'],
  },
  DevicePicker: {
    p: {
      picker_id: 's',
      title: 's',
      devices: 's',
      selected_device_id: 's',
      requires_attestation: 'b',
      status: 's',
    },
    need: ['title'],
  },

  // 9. Live status
  LiveActivity: {
    p: {
      activity_id: 's',
      category: 's',
      title: 's',
      subtitle: 's',
      phase: 's',
      progress_pct: 'n',
      eta_text: 's',
      updated_at: 's',
      status: 's',
      tone: ['plain', 'ok', 'warn', 'bad', 'unknown'],
      url: 's',
    },
    need: ['activity_id', 'title', 'phase'],
  },
  DeliveryStatus: {
    p: {
      order_ref: 's',
      restaurant_name: 's',
      courier_name: 's',
      courier_phone_masked: 's',
      stage: ['placed', 'preparing', 'picked_up', 'arriving', 'delivered', 'cancelled', 'unknown'],
      eta_min: 'n',
      steps: 's',
      updated_at: 's',
      tracking_url: 's',
      status: 's',
    },
    need: ['order_ref', 'stage'],
  },
  RideStatus: {
    p: {
      trip_id: 's',
      provider: 's',
      driver_name: 's',
      vehicle_plate: 's',
      stage: ['requesting', 'driver_assigned', 'arriving', 'in_trip', 'completed', 'cancelled', 'unknown'],
      eta_min: 'n',
      pickup: 's',
      dropoff: 's',
      updated_at: 's',
      tracking_url: 's',
      status: 's',
    },
    need: ['trip_id', 'stage'],
  },

  // 10. After-sales
  Cancellation: {
    p: {
      cancellation_id: 's',
      order_ref: 's',
      item_summary: 's',
      reason: 's',
      cancellation_fee_minor: 'n',
      cancellation_fee_display: 's',
      refund_amount_minor: 'n',
      refund_amount_display: 's',
      currency: 's',
      reversible: 'b',
      requires_user_confirm: 'b',
      status: 's',
      cancelled_at: 's',
    },
    need: ['order_ref', 'status'],
  },
  RefundStatus: {
    p: {
      refund_id: 's',
      order_ref: 's',
      receipt_id: 's',
      amount_minor: 'n',
      amount_display: 's',
      currency: 's',
      stage: ['requested', 'reviewing', 'processing', 'succeeded', 'failed', 'unknown'],
      destination_masked: 's',
      estimated_arrival: 's',
      updated_at: 's',
      status: 's',
    },
    need: ['refund_id', 'order_ref', 'stage'],
  },

  // 11. Affiliate
  AffiliateDisclosure: {
    p: {
      disclosure_id: 's',
      partner_name: 's',
      disclosure_text: 's',
      commission_notice: 's',
      sponsored: 'b',
      affiliate_url: 's',
      official_url: 's',
      non_commissioned_url: 's',
      referral_status: 's',
      status: 's',
    },
    need: ['partner_name', 'official_url'],
  },

  // 12. Cloud PC
  ServerCompare: {
    p: {
      compare_id: 's',
      title: 's',
      provider: 's',
      region: 's',
      servers: 's',
      selected_plan_id: 's',
      referral_status: 's',
      non_commissioned_url: 's',
      status: 's',
    },
    need: ['title'],
  },
  EnvironmentSetup: {
    p: {
      setup_id: 's',
      target_host: 's',
      environment_type: ['mac_local', 'byo_mac', 'byo_server', 'cloud_vm'],
      security_tier: 's',
      host_key_pinned: 'b',
      steps: 's',
      progress_pct: 'n',
      status: 's',
      error_code: 's',
      pairing_url: 's',
    },
    need: ['setup_id', 'environment_type', 'status'],
  },
});

const URL_HREF_KEYS = new Set([
  'url',
  'map_url',
  'deep_link',
  'source_url',
  'checkout_url',
  'cashier_url',
  'verification_url',
  'tracking_url',
  'affiliate_url',
  'official_url',
  'non_commissioned_url',
  'pairing_url',
]);

const URL_MEDIA_KEYS = new Set(['image_url', 'avatar_url', 'qr_image_url']);

const SENSITIVE_EXTRA_KEY_RE = /^(?:ssh[_-]?private[_-]?key|private[_-]?key|passphrase|secret[_-]?token|oauth[_-]?secret|client[_-]?secret|apple[_-]?private[_-]?key|p8[_-]?key)$/i;

const SELF_APPROVAL_BLOCK_TAGS = new Set(['TransactionApproval', 'PaymentHandoff', 'Cancellation']);

const JSON_ARRAY_KEYS = new Set([
  'places', 'hours', 'days', 'items', 'attributes', 'categories',
  'groups', 'selected_options', 'options', 'quotes', 'paired_devices',
  'channel_options', 'devices', 'steps', 'servers',
]);

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function isEn(opts) {
  const raw = opts?.lang || opts?.locale;
  if (typeof raw === 'string' && raw.trim()) return raw.trim().toLowerCase().startsWith('en');
  return language() === 'en';
}

function tr(opts, zh, en) {
  return isEn(opts) ? en : zh;
}

function isSensitiveLifeKey(key) {
  if (typeof key !== 'string' || !key) return false;
  return isSensitivePaymentKey(key) || isSecretKey(key) || SENSITIVE_EXTRA_KEY_RE.test(key.trim());
}

function containsUnsafeField(value, depth = 0) {
  if (depth > 8 || value == null) return false;
  if (typeof value === 'string') {
    return redactSecrets(value) !== value || containsSensitivePaymentFields(value);
  }
  if (Array.isArray(value)) return value.some(v => containsUnsafeField(v, depth + 1));
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (isSensitiveLifeKey(k)) return true;
      if (containsUnsafeField(v, depth + 1)) return true;
    }
  }
  return false;
}

export function redactSensitiveLifeFields(value, depth = 0) {
  if (depth > 8) return '[...]';
  if (value == null || typeof value === 'boolean' || typeof value === 'number') return value;
  if (typeof value === 'string') return redactSensitiveText(redactSecrets(value));
  if (Array.isArray(value)) return value.map(v => redactSensitiveLifeFields(v, depth + 1));
  if (typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      if (k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
      out[k] = isSensitiveLifeKey(k) ? '[REDACTED]' : redactSensitiveLifeFields(v, depth + 1);
    }
    return out;
  }
  return redactSensitiveText(redactSecrets(String(value)));
}

export function sanitizeLifeUrl(rawUrl) {
  const safe = safeHref(rawUrl);
  if (!safe) return '';
  try {
    const parsed = new URL(safe);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return '';
    parsed.username = '';
    parsed.password = '';
    return parsed.toString();
  } catch {
    return '';
  }
}

export function sanitizeLifeMediaUrl(rawUrl) {
  const safe = safeMediaUrl(rawUrl);
  if (!safe) return '';
  if (safe.startsWith('/api/')) return safe;
  return sanitizeLifeUrl(safe);
}

function isDangerousUriString(raw) {
  if (typeof raw !== 'string') return false;
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed) return false;
  return /^(?:javascript|data|vbscript|file):/i.test(trimmed);
}

function scanUnsafeUrls(value, pathPrefix = '', out = [], depth = 0) {
  if (depth > 6 || value == null) return out;
  if (Array.isArray(value)) {
    value.forEach((item, idx) => scanUnsafeUrls(item, `${pathPrefix}[${idx}]`, out, depth + 1));
    return out;
  }
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
      const nextPath = pathPrefix ? `${pathPrefix}.${k}` : k;
      if (URL_HREF_KEYS.has(k) && typeof v === 'string' && v.trim() && !sanitizeLifeUrl(v)) {
        out.push(nextPath);
      } else if (URL_MEDIA_KEYS.has(k) && typeof v === 'string' && v.trim() && !sanitizeLifeMediaUrl(v)) {
        out.push(nextPath);
      } else if (k === 'qr_payload' && typeof v === 'string' && isDangerousUriString(v)) {
        out.push(nextPath);
      } else if (v && typeof v === 'object') {
        scanUnsafeUrls(v, nextPath, out, depth + 1);
      }
    }
  }
  return out;
}

function parseListProp(val) {
  if (Array.isArray(val)) return val;
  if (typeof val === 'string') {
    const t = val.trim();
    if (!t) return [];
    if (t.startsWith('[')) {
      try {
        const parsed = JSON.parse(t);
        if (Array.isArray(parsed)) return parsed;
      } catch {
        // Fallback to pipe-separated strings.
      }
    }
    if (t.includes('|')) {
      return t.split('|').map(s => s.trim()).filter(Boolean);
    }
  }
  return [];
}

function formatMinorAmount(minor, currency, display) {
  if (typeof display === 'string' && display.trim()) return display.trim();
  const code = typeof currency === 'string' ? currency.trim().toUpperCase() : '';
  if (typeof minor !== 'number' || !Number.isSafeInteger(minor) || minor < 0 || !/^[A-Z]{3}$/.test(code)) {
    return code ? `— ${code}` : '—';
  }
  if (code === 'KRW' || code === 'JPY') return `${minor} ${code}`;
  return `${Math.floor(minor / 100)}.${String(minor % 100).padStart(2, '0')} ${code}`;
}

function isWaitStatus(status) {
  const s = String(status || '').trim().toUpperCase();
  return s.startsWith('WAIT_') || s === 'UNVERIFIED' || s === 'UNAVAILABLE';
}

function isErrorStatus(status) {
  const s = String(status || '').trim().toUpperCase();
  return s === 'ERROR' || s === 'FAILED' || s === 'REJECTED';
}

function resolveStatusTone(status, explicitTone) {
  if (explicitTone && ['plain', 'ok', 'warn', 'bad', 'unknown'].includes(explicitTone)) {
    return explicitTone;
  }
  const s = String(status || '').trim().toUpperCase();
  if (!s || s === 'UNKNOWN') return 'unknown';
  if (isWaitStatus(s)) return 'warn';
  if (isErrorStatus(s) || s === 'CANCELLED') return 'bad';
  if (['READY', 'OK', 'SUCCEEDED', 'DELIVERED', 'COMPLETED', 'ACTIVE', 'CONFIRMED', 'PINNED'].includes(s)) return 'ok';
  return 'plain';
}

export function hasLifeAppleCloudTags(rawMarkup) {
  if (typeof rawMarkup !== 'string' || !rawMarkup) return false;
  for (const tag of Object.keys(LIFE_APPLE_CLOUD_TAGS)) {
    if (new RegExp(`<${tag}(?:[\\s/>]|$)`).test(rawMarkup)) return true;
  }
  return false;
}

function normalizeMarkupNode(node) {
  const props = { type: node.t };
  const schema = LIFE_APPLE_CLOUD_TAGS[node.t]?.p || {};
  for (const [k, rawVal] of Object.entries(node.a || {})) {
    const ty = schema[k];
    if (ty === 'n' && typeof rawVal === 'string' && rawVal.trim() !== '' && Number.isFinite(Number(rawVal))) {
      props[k] = Number(rawVal);
    } else if (ty === 'b' && (rawVal === 'true' || rawVal === 'false' || typeof rawVal === 'boolean')) {
      props[k] = rawVal === true || rawVal === 'true';
    } else if (JSON_ARRAY_KEYS.has(k) && typeof rawVal === 'string' && rawVal.trim().startsWith('[')) {
      try { props[k] = JSON.parse(rawVal); } catch { props[k] = rawVal; }
    } else {
      props[k] = rawVal;
    }
  }
  return props;
}

export function extractLifeAppleCloudBlocksFromMarkup(rawMarkup) {
  const parsed = parseMarkup(rawMarkup);
  const blocks = [];
  const walk = node => {
    if (!node || typeof node !== 'object') return;
    if (LIFE_APPLE_CLOUD_TAGS[node.t]) {
      blocks.push(normalizeMarkupNode(node));
    } else if (node.t === 'Button' && node.a?.turn && /pay|charge|confirm_payment|auto_approve/i.test(String(node.a.turn))) {
      blocks.push({ type: '__ForbiddenModelActionButton', raw: node.a });
    }
    for (const c of node.k || []) walk(c);
  };
  walk(parsed.root);
  return { blocks, parseErrors: parsed.D || [] };
}

export function validateLifeAppleCloudBlock(block, deps = {}) {
  const diagnostics = [];
  if (!block || typeof block !== 'object') {
    return { valid: false, diagnostics: ['life_apple_cloud_block_must_be_object'], redacted: null, blocks: [] };
  }

  if (typeof block.raw_markup === 'string' && !block.type && !block.tag && !Array.isArray(block.blocks)) {
    const { blocks, parseErrors } = extractLifeAppleCloudBlocksFromMarkup(block.raw_markup);
    if (parseErrors.length) diagnostics.push(...parseErrors);
    if (!blocks.length) diagnostics.push('no_life_apple_cloud_blocks_found');
    if (containsUnsafeField(block.raw_markup)) diagnostics.push('sensitive_field_forbidden');
    const results = blocks.map(b => validateLifeAppleCloudBlock(b, deps));
    for (const r of results) diagnostics.push(...r.diagnostics);
    const dedup = [...new Set(diagnostics)];
    return {
      valid: dedup.length === 0,
      diagnostics: dedup,
      blocks: results.map(r => r.redacted),
      redacted: results.map(r => r.redacted),
    };
  }

  if (Array.isArray(block.blocks)) {
    const results = block.blocks.map(b => validateLifeAppleCloudBlock(b, deps));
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
  if (tag === '__ForbiddenModelActionButton') {
    return {
      valid: false,
      diagnostics: ['mgrs_e3_g12_self_approval_forbidden'],
      redacted: redactSensitiveLifeFields(block),
      blocks: [],
    };
  }

  const spec = LIFE_APPLE_CLOUD_TAGS[tag];
  if (!spec) {
    return {
      valid: false,
      diagnostics: [`unknown_life_apple_cloud_tag:${String(tag || '')}`],
      redacted: redactSensitiveLifeFields(block),
      blocks: [],
    };
  }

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

  for (const reqField of spec.need || []) {
    const val = block[reqField];
    if (val === undefined || val === null || val === '') {
      diagnostics.push(`missing_required_field:${tag}.${reqField}`);
    }
  }

  for (const [k, ty] of Object.entries(spec.p)) {
    const val = block[k];
    if (val === undefined || val === null || val === '') continue;
    if (Array.isArray(ty) && !ty.includes(val)) {
      diagnostics.push(`invalid_enum_field:${tag}.${k}`);
    } else if (ty === 'n') {
      if (typeof val !== 'number' || !Number.isFinite(val)) {
        diagnostics.push(`invalid_numeric_field:${tag}.${k}`);
      } else if ((k === 'progress_pct' || k === 'humidity_pct') && (val < 0 || val > 100)) {
        diagnostics.push(`invalid_numeric_field:${tag}.${k}`);
      } else if (k !== 'temp_c' && k !== 'temp_f' && k !== 'feels_like_c' && val < 0) {
        diagnostics.push(`invalid_numeric_field:${tag}.${k}`);
      }
    }
  }

  if (containsUnsafeField(block)) {
    diagnostics.push('sensitive_field_forbidden');
  }

  for (const badUrlField of scanUnsafeUrls(block)) {
    diagnostics.push(`unsafe_url_forbidden:${badUrlField}`);
  }

  const dedup = [...new Set(diagnostics)];
  return {
    valid: dedup.length === 0,
    diagnostics: dedup,
    redacted: redactSensitiveLifeFields(block),
    blocks: [],
  };
}

function renderWaitOrErrorBanner(statusVal, errorCode, opts) {
  const s = String(statusVal || '').trim().toUpperCase();
  if (!s) return '';
  if (isWaitStatus(s)) {
    const labelMap = {
      WAIT_APPLE_DEVELOPER_PROGRAM: tr(opts, '等待 Apple Developer Program 授权与签名配置', 'Waiting for Apple Developer Program enrollment & signing'),
      WAIT_COMMERCIAL_AUTH: tr(opts, '等待商业合作 / 返佣授权（未启用推广参数）', 'Waiting for commercial / affiliate authorization'),
      WAIT_OAUTH_CONFIG: tr(opts, '等待 OAuth 客户端配置', 'Waiting for OAuth client configuration'),
      WAIT_REFERRAL: tr(opts, '未配置官方返佣链接，仅提供纯直达官网链接', 'Referral unverified; using pure non-commissioned official link'),
      WAIT_AUTH: tr(opts, '待完成账号或接口授权', 'Waiting for authentication / API authorization'),
      WAIT_PROVIDER: tr(opts, '服务提供方尚未就绪或未审核通过', 'Waiting for provider readiness / approval'),
    };
    const msg = labelMap[s] || tr(opts, '等待前置授权或外部确认', 'Waiting for authorization or external confirmation');
    return `<div class="gu-lac-alert" data-tone="warn" data-wait-state="${esc(s)}" role="status">` +
      `<strong>${esc(s)}</strong><span>${esc(msg)}${errorCode ? ` · ${esc(errorCode)}` : ''}</span></div>`;
  }
  if (isErrorStatus(s)) {
    return `<div class="gu-lac-alert" data-tone="bad" data-error-state="${esc(s)}" role="status">` +
      `<strong>${esc(s)}</strong><span>${esc(errorCode || tr(opts, '当前服务暂不可用，请稍后重试', 'Service temporarily unavailable'))}</span></div>`;
  }
  return '';
}

function renderHeader(tag, domain, title, badges = []) {
  const pillsHtml = badges
    .filter(Boolean)
    .map(b => `<span class="gu-lac-pill" data-tone="${esc(b.tone || 'plain')}"${b.attr ? ` ${b.attr}` : ''}>${esc(b.text)}</span>`)
    .join('');
  return `<header class="gu-lac-head" data-lac-domain="${esc(domain)}">` +
    `<div class="gu-lac-title-wrap"><span class="gu-lac-tag-chip">${esc(tag)}</span><strong class="gu-lac-title">${esc(title)}</strong></div>` +
    (pillsHtml ? `<div class="gu-lac-badges">${pillsHtml}</div>` : '') +
    `</header>`;
}

function renderImgEl(safe, deps, cls, altText) {
  const refUrl = safe.image_ref && typeof deps?.resolveRef === 'function'
    ? sanitizeLifeMediaUrl(deps.resolveRef(safe.image_ref)?.image_url || '')
    : '';
  const directUrl = sanitizeLifeMediaUrl(safe.image_url || safe.avatar_url || safe.qr_image_url || '');
  const src = directUrl || refUrl;
  if (!src) return '';
  return `<img class="${esc(cls)}" src="${esc(src)}" alt="${esc(altText || '')}" loading="lazy" decoding="async" referrerpolicy="no-referrer">`;
}

function renderSingleLifeAppleCloudNode(block, deps = {}) {
  const tag = block.type || block.tag;
  const safe = redactSensitiveLifeFields(block);
  const en = isEn(deps);
  const statusUpper = String(safe.auth_state || safe.status || '').trim().toUpperCase();
  const isBlockedWait = isWaitStatus(statusUpper) || isErrorStatus(statusUpper);

  if (tag === 'PlacePicker') {
    const places = isBlockedWait ? [] : parseListProp(safe.places).filter(isPlainObject);
    const mapUrl = sanitizeMapUrl(safe.map_url || safe.deep_link || '');
    const provider = safe.provider || '';
    const waitBanner = renderWaitOrErrorBanner(safe.auth_state || safe.status, safe.error_code, deps);
    const rows = places.map((p, idx) => {
      const pid = String(p.id || p.place_id || `place-${idx + 1}`);
      const selected = safe.selected_place_id === pid;
      const pUrl = sanitizeMapUrl(p.map_url || p.url || '');
      return `<li class="gu-lac-row" data-place-id="${esc(pid)}" data-selected="${selected ? 'true' : 'false'}">` +
        `<div class="gu-lac-row-main"><strong>${esc(p.name || pid)}</strong>` +
        `${p.address ? `<span class="gu-lac-sub">${esc(p.address)}</span>` : ''}</div>` +
        `<div class="gu-lac-row-meta">${p.distance ? `<span class="gu-lac-mono">${esc(p.distance)}</span>` : ''}` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_place" data-lac-tag="PlacePicker" data-item-id="${esc(pid)}" aria-pressed="${selected ? 'true' : 'false'}">${selected ? tr(deps, '已选择', 'Selected') : tr(deps, '选择地点', 'Select')}</button>` +
        `${pUrl ? `<a class="gu-lac-link" href="${esc(pUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '地图', 'Map')}</a>` : ''}` +
        `</div></li>`;
    }).join('');

    return `<section class="gu-lac-card" data-lac-tag="PlacePicker" data-lac-domain="maps"${provider ? ` data-provider="${esc(provider)}"` : ''}>` +
      renderHeader('PlacePicker', 'maps', safe.title, [
        provider ? { text: provider, tone: 'accent' } : null,
        statusUpper ? { text: statusUpper, tone: resolveStatusTone(statusUpper) } : null,
      ]) +
      (safe.query ? `<div class="gu-lac-sub">${tr(deps, '检索关键词', 'Query')}: <code>${esc(safe.query)}</code>${safe.destination_region ? ` · ${esc(safe.destination_region)}` : ''}</div>` : '') +
      waitBanner +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : (!waitBanner ? `<div class="gu-lac-empty">${tr(deps, '暂无候选地点', 'No candidate places')}</div>` : '')) +
      (mapUrl ? `<footer class="gu-lac-foot"><a class="gu-lac-link" href="${esc(mapUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '在地图中查看', 'Open in Map')}</a></footer>` : '') +
      `</section>`;
  }

  if (tag === 'Weather') {
    const unit = safe.unit === 'F' ? '°F' : '°C';
    const temp = safe.unit === 'F' ? safe.temp_f : (safe.temp_c ?? safe.temp_f);
    const srcUrl = sanitizeLifeUrl(safe.source_url || '');
    const waitBanner = renderWaitOrErrorBanner(safe.auth_state || safe.status, safe.error_code, deps);
    const statsHtml = isBlockedWait ? '' : `<div class="gu-lac-stats">` +
      `<div class="gu-lac-stat"><span>${tr(deps, '当前温度', 'Temp')}</span><strong>${temp != null ? esc(`${temp}${unit}`) : '—'}</strong></div>` +
      `<div class="gu-lac-stat"><span>${tr(deps, '天气状况', 'Condition')}</span><strong>${esc(safe.condition || '—')}</strong></div>` +
      `<div class="gu-lac-stat"><span>${tr(deps, '湿度', 'Humidity')}</span><strong>${safe.humidity_pct != null ? esc(`${safe.humidity_pct}%`) : '—'}</strong></div>` +
      `<div class="gu-lac-stat"><span>${tr(deps, '风速', 'Wind')}</span><strong>${safe.wind_kph != null ? esc(`${safe.wind_kph} km/h`) : '—'}</strong></div>` +
      (safe.aqi != null ? `<div class="gu-lac-stat"><span>AQI</span><strong>${esc(safe.aqi)}</strong></div>` : '') +
      `</div>`;
    return `<section class="gu-lac-card" data-lac-tag="Weather" data-lac-domain="weather">` +
      renderHeader('Weather', 'weather', safe.location, [
        safe.observed_at ? { text: safe.observed_at, tone: 'plain' } : null,
        statusUpper ? { text: statusUpper, tone: resolveStatusTone(statusUpper) } : null,
      ]) +
      waitBanner +
      statsHtml +
      `<footer class="gu-lac-foot">${safe.source ? `<span>${esc(safe.source)}</span>` : ''}${srcUrl ? `<a class="gu-lac-link" href="${esc(srcUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '官方气象源', 'Official Source')}</a>` : ''}</footer>` +
      `</section>`;
  }

  if (tag === 'HourlyForecast') {
    const unit = safe.unit === 'F' ? '°F' : '°C';
    const hours = isBlockedWait ? [] : parseListProp(safe.hours).filter(isPlainObject);
    const waitBanner = renderWaitOrErrorBanner(safe.auth_state || safe.status, safe.error_code, deps);
    const strip = hours.map(h =>
      `<div class="gu-lac-hour-cell"><span class="gu-lac-mono">${esc(h.time || h.hour || '—')}</span>` +
      `<strong>${h.temp != null ? esc(`${h.temp}${unit}`) : '—'}</strong>` +
      `<span class="gu-lac-sub">${esc(h.condition || '')}</span>` +
      `${h.precip_pct != null ? `<span class="gu-lac-sub">${esc(h.precip_pct)}%</span>` : ''}</div>`
    ).join('');
    return `<section class="gu-lac-card" data-lac-tag="HourlyForecast" data-lac-domain="weather">` +
      renderHeader('HourlyForecast', 'weather', `${safe.location} · ${tr(deps, '逐小时预报', 'Hourly')}`, [
        safe.timezone ? { text: safe.timezone, tone: 'plain' } : null,
        statusUpper ? { text: statusUpper, tone: resolveStatusTone(statusUpper) } : null,
      ]) +
      waitBanner +
      (strip ? `<div class="gu-lac-scroll-row">${strip}</div>` : (!waitBanner ? `<div class="gu-lac-empty">${tr(deps, '暂无逐小时预报数据', 'No hourly forecast data')}</div>` : '')) +
      `</section>`;
  }

  if (tag === 'DailyForecast') {
    const unit = safe.unit === 'F' ? '°F' : '°C';
    const days = isBlockedWait ? [] : parseListProp(safe.days).filter(isPlainObject);
    const waitBanner = renderWaitOrErrorBanner(safe.auth_state || safe.status, safe.error_code, deps);
    const rows = days.map(d =>
      `<li class="gu-lac-row"><div class="gu-lac-row-main"><strong>${esc(d.date || d.day || '—')}</strong>` +
      `${d.condition ? `<span class="gu-lac-sub">${esc(d.condition)}</span>` : ''}</div>` +
      `<div class="gu-lac-row-meta"><span class="gu-lac-mono">${esc(d.low != null ? `${d.low}${unit}` : '—')} ~ ${esc(d.high != null ? `${d.high}${unit}` : '—')}</span></div></li>`
    ).join('');
    return `<section class="gu-lac-card" data-lac-tag="DailyForecast" data-lac-domain="weather">` +
      renderHeader('DailyForecast', 'weather', `${safe.location} · ${tr(deps, '多日预报', 'Daily')}`, [
        statusUpper ? { text: statusUpper, tone: resolveStatusTone(statusUpper) } : null,
      ]) +
      waitBanner +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : (!waitBanner ? `<div class="gu-lac-empty">${tr(deps, '暂无多日预报数据', 'No daily forecast data')}</div>` : '')) +
      `</section>`;
  }

  if (tag === 'ProductCarousel') {
    const items = parseListProp(safe.items).filter(isPlainObject);
    const cards = items.map((it, idx) => {
      const pid = String(it.product_id || it.id || `prod-${idx + 1}`);
      const url = sanitizeLifeUrl(it.url || '');
      const img = renderImgEl(it, deps, 'gu-lac-thumb', it.title);
      const priceStr = it.price != null ? `${it.price} ${it.currency || safe.currency || ''}`.trim() : '—';
      return `<article class="gu-lac-mini-card" data-product-id="${esc(pid)}">${img}` +
        `<strong>${url ? `<a class="gu-lac-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(it.title || pid)}</a>` : esc(it.title || pid)}</strong>` +
        `<span class="gu-lac-price">${esc(priceStr)}</span>` +
        `${it.merchant ? `<span class="gu-lac-sub">${esc(it.merchant)}</span>` : ''}` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_product" data-lac-tag="ProductCarousel" data-item-id="${esc(pid)}">${tr(deps, '查看详情', 'Inspect')}</button>` +
        `</article>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="ProductCarousel" data-lac-domain="shopping">` +
      renderHeader('ProductCarousel', 'shopping', safe.title, [
        safe.source ? { text: safe.source, tone: 'plain' } : null,
        { text: `${items.length} ${tr(deps, '件商品', 'items')}`, tone: 'accent' },
      ]) +
      (cards ? `<div class="gu-lac-scroll-row">${cards}</div>` : `<div class="gu-lac-empty">${tr(deps, '暂无商品条目', 'No products')}</div>`) +
      `</section>`;
  }

  if (tag === 'ProductCompare') {
    const items = parseListProp(safe.items).filter(isPlainObject);
    const attrs = parseListProp(safe.attributes);
    const headCols = items.map(it => {
      const pid = String(it.product_id || it.id || '');
      const isWinner = safe.winner_product_id && safe.winner_product_id === pid;
      return `<th>${esc(it.title || pid)}${isWinner ? ` <span class="gu-lac-pill" data-tone="ok">${tr(deps, '优选', 'Best')}</span>` : ''}</th>`;
    }).join('');
    const priceRow = `<tr><th>${tr(deps, '价格', 'Price')}</th>${items.map(it => `<td class="gu-lac-mono">${esc(it.price != null ? `${it.price} ${it.currency || safe.currency || ''}`.trim() : '—')}</td>`).join('')}</tr>`;
    const attrRows = attrs.map(attr => {
      const key = typeof attr === 'string' ? attr : String(attr?.key || attr?.label || '');
      const label = typeof attr === 'string' ? attr : String(attr?.label || key);
      return `<tr><th>${esc(label)}</th>${items.map(it => `<td>${esc(it.specs?.[key] ?? it[key] ?? '—')}</td>`).join('')}</tr>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="ProductCompare" data-lac-domain="shopping">` +
      renderHeader('ProductCompare', 'shopping', safe.title, [
        { text: `${items.length} ${tr(deps, '项对比', 'compared')}`, tone: 'accent' },
      ]) +
      (items.length
        ? `<div class="gu-lac-table-wrap"><table class="gu-lac-table"><thead><tr><th>${tr(deps, '维度', 'Spec')}</th>${headCols}</tr></thead><tbody>${priceRow}${attrRows}</tbody></table></div>`
        : `<div class="gu-lac-empty">${tr(deps, '暂无可对比商品', 'No items to compare')}</div>`) +
      `</section>`;
  }

  if (tag === 'RestaurantCard') {
    const url = sanitizeLifeUrl(safe.url || '');
    const img = renderImgEl(safe, deps, 'gu-lac-thumb', safe.name);
    return `<article class="gu-lac-card" data-lac-tag="RestaurantCard" data-lac-domain="delivery">` +
      renderHeader('RestaurantCard', 'delivery', safe.name, [
        safe.open_now === true ? { text: tr(deps, '营业中', 'Open'), tone: 'ok' } : (safe.open_now === false ? { text: tr(deps, '已打烊', 'Closed'), tone: 'bad' } : null),
        safe.rating != null ? { text: `★ ${safe.rating}`, tone: 'accent' } : null,
      ]) +
      `<div class="gu-lac-media-row">${img}<div class="gu-lac-stats">` +
      `${safe.cuisine ? `<div class="gu-lac-stat"><span>${tr(deps, '菜系', 'Cuisine')}</span><strong>${esc(safe.cuisine)}</strong></div>` : ''}` +
      `${safe.delivery_eta_min != null ? `<div class="gu-lac-stat"><span>${tr(deps, '预计送达', 'ETA')}</span><strong>${esc(`${safe.delivery_eta_min} min`)}</strong></div>` : ''}` +
      `${safe.delivery_fee ? `<div class="gu-lac-stat"><span>${tr(deps, '配送费', 'Fee')}</span><strong>${esc(`${safe.delivery_fee} ${safe.currency || ''}`.trim())}</strong></div>` : ''}` +
      `${safe.min_order ? `<div class="gu-lac-stat"><span>${tr(deps, '起送', 'Min')}</span><strong>${esc(`${safe.min_order} ${safe.currency || ''}`.trim())}</strong></div>` : ''}` +
      `</div></div>` +
      (url ? `<footer class="gu-lac-foot"><a class="gu-lac-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${tr(deps, '店铺主页', 'Open Store')}</a></footer>` : '') +
      `</article>`;
  }

  if (tag === 'Menu') {
    const items = parseListProp(safe.items).filter(isPlainObject);
    const rows = items.map((it, idx) => {
      const iid = String(it.item_id || it.id || `dish-${idx + 1}`);
      return `<li class="gu-lac-row"><div class="gu-lac-row-main"><strong>${esc(it.name || iid)}</strong>` +
        `${it.category ? `<span class="gu-lac-sub">${esc(it.category)}</span>` : ''}` +
        `${it.description ? `<span class="gu-lac-sub">${esc(it.description)}</span>` : ''}</div>` +
        `<div class="gu-lac-row-meta"><span class="gu-lac-price">${esc(it.price != null ? `${it.price} ${it.currency || safe.currency || ''}`.trim() : '—')}</span>` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_menu_item" data-lac-tag="Menu" data-item-id="${esc(iid)}">${tr(deps, '选规格', 'Options')}</button></div></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="Menu" data-lac-domain="delivery">` +
      renderHeader('Menu', 'delivery', `${safe.restaurant_name} · ${tr(deps, '菜单', 'Menu')}`, [
        { text: `${items.length} ${tr(deps, '道菜品', 'dishes')}`, tone: 'accent' },
      ]) +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '暂无菜单项', 'No menu items')}</div>`) +
      `</section>`;
  }

  if (tag === 'FoodOptions') {
    const groups = parseListProp(safe.groups).filter(isPlainObject);
    const groupsHtml = groups.map((g, gIdx) => {
      const choices = parseListProp(g.choices || g.options);
      const chips = choices.map(ch => {
        const label = isPlainObject(ch) ? (ch.label || ch.name || ch.id) : String(ch);
        const delta = isPlainObject(ch) && ch.price_delta ? ` (+${ch.price_delta})` : '';
        return `<span class="gu-lac-chip">${esc(label + delta)}</span>`;
      }).join('');
      return `<div class="gu-lac-group"><strong>${esc(g.name || g.title || `${tr(deps, '规格组', 'Group')} ${gIdx + 1}`)}</strong>` +
        `${g.required ? `<span class="gu-lac-pill" data-tone="warn">${tr(deps, '必选', 'Required')}</span>` : ''}` +
        `<div class="gu-lac-chips">${chips || '<span class="gu-lac-sub">—</span>'}</div></div>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="FoodOptions" data-lac-domain="delivery">` +
      renderHeader('FoodOptions', 'delivery', safe.item_name, [
        safe.base_price != null ? { text: `${safe.base_price} ${safe.currency || ''}`.trim(), tone: 'accent' } : null,
        safe.quantity != null ? { text: `×${safe.quantity}`, tone: 'plain' } : null,
      ]) +
      (groupsHtml || `<div class="gu-lac-empty">${tr(deps, '无额外规格选项', 'No customization groups')}</div>`) +
      `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn gu-lac-btn-primary" data-lac-action="confirm_food_options" data-lac-tag="FoodOptions" data-item-id="${esc(safe.item_id || safe.item_name)}">${tr(deps, '加入购物车', 'Add to Cart')}</button></footer>` +
      `</section>`;
  }

  if (tag === 'RideOptions') {
    const options = parseListProp(safe.options).filter(isPlainObject);
    const rows = options.map((opt, idx) => {
      const oid = String(opt.option_id || opt.id || `ride-${idx + 1}`);
      const selected = safe.selected_option_id === oid;
      return `<li class="gu-lac-row" data-selected="${selected ? 'true' : 'false'}"><div class="gu-lac-row-main"><strong>${esc(opt.label || opt.tier || oid)}</strong>` +
        `<span class="gu-lac-sub">${opt.eta_min != null ? esc(`${opt.eta_min} ${tr(deps, '分钟接驾', 'min pickup')}`) : ''}${opt.seats != null ? esc(` · ${opt.seats} ${tr(deps, '座', 'seats')}`) : ''}</span></div>` +
        `<div class="gu-lac-row-meta"><span class="gu-lac-price">${esc(opt.fare_display || (opt.fare != null ? `${opt.fare} ${opt.currency || safe.currency || ''}`.trim() : '—'))}</span>` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_ride_option" data-lac-tag="RideOptions" data-item-id="${esc(oid)}" aria-pressed="${selected ? 'true' : 'false'}">${selected ? tr(deps, '已选', 'Selected') : tr(deps, '选择车型', 'Choose')}</button></div></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="RideOptions" data-lac-domain="ride">` +
      renderHeader('RideOptions', 'ride', `${safe.origin} → ${safe.destination}`, [
        safe.provider ? { text: safe.provider, tone: 'accent' } : null,
        safe.expires_at ? { text: `${tr(deps, '报价有效至', 'Valid until')} ${safe.expires_at}`, tone: 'plain' } : null,
      ]) +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '暂无可用车型报价', 'No ride quotes')}</div>`) +
      `</section>`;
  }

  if (tag === 'FareCompare') {
    const quotes = parseListProp(safe.quotes).filter(isPlainObject);
    const rows = quotes.map((q, idx) => {
      const qid = String(q.quote_id || q.id || `quote-${idx + 1}`);
      const badges = [];
      if (safe.cheapest_quote_id && safe.cheapest_quote_id === qid) badges.push(`<span class="gu-lac-pill" data-tone="ok">${tr(deps, '最低价', 'Cheapest')}</span>`);
      if (safe.fastest_quote_id && safe.fastest_quote_id === qid) badges.push(`<span class="gu-lac-pill" data-tone="accent">${tr(deps, '最快', 'Fastest')}</span>`);
      return `<li class="gu-lac-row"><div class="gu-lac-row-main"><strong>${esc(q.provider || q.service || qid)} · ${esc(q.tier || '')}</strong>` +
        `${q.eta_min != null ? `<span class="gu-lac-sub">${esc(`${q.eta_min} min`)}</span>` : ''}</div>` +
        `<div class="gu-lac-row-meta">${badges.join('')}<span class="gu-lac-price">${esc(q.fare_display || (q.fare != null ? `${q.fare} ${q.currency || safe.currency || ''}`.trim() : '—'))}</span></div></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="FareCompare" data-lac-domain="ride">` +
      renderHeader('FareCompare', 'ride', `${safe.origin} → ${safe.destination}`, [
        { text: `${quotes.length} ${tr(deps, '个平台报价', 'quotes')}`, tone: 'accent' },
      ]) +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '暂无比价数据', 'No fare quotes')}</div>`) +
      `</section>`;
  }

  if (tag === 'DriverCard') {
    const img = renderImgEl(safe, deps, 'gu-lac-avatar', safe.driver_name);
    return `<section class="gu-lac-card" data-lac-tag="DriverCard" data-lac-domain="ride">` +
      renderHeader('DriverCard', 'ride', safe.driver_name, [
        safe.rating != null ? { text: `★ ${safe.rating}`, tone: 'ok' } : null,
        safe.eta_min != null ? { text: `${safe.eta_min} min`, tone: 'accent' } : null,
      ]) +
      `<div class="gu-lac-media-row">${img}<dl class="gu-lac-kv">` +
      `<dt>${tr(deps, '车牌号', 'Plate')}</dt><dd class="gu-lac-mono">${esc(safe.license_plate || '—')}</dd>` +
      `<dt>${tr(deps, '车型', 'Vehicle')}</dt><dd>${esc([safe.vehicle_color, safe.vehicle_model].filter(Boolean).join(' · ') || '—')}</dd>` +
      `<dt>${tr(deps, '虚拟号', 'Masked Phone')}</dt><dd class="gu-lac-mono">${esc(safe.phone_masked || '—')}</dd>` +
      `</dl></div>` +
      `</section>`;
  }

  if (tag === 'Cart') {
    const items = parseListProp(safe.items).filter(isPlainObject);
    const total = formatMinorAmount(safe.subtotal_minor, safe.currency, safe.subtotal_display);
    const checkoutUrl = sanitizeLifeUrl(safe.checkout_url || '');
    const rows = items.map((it, idx) =>
      `<li class="gu-lac-row"><div class="gu-lac-row-main"><strong>${esc(it.title || it.name || `Item ${idx + 1}`)}</strong>` +
      `<span class="gu-lac-sub">× ${esc(it.quantity ?? 1)}</span></div>` +
      `<div class="gu-lac-row-meta"><span class="gu-lac-mono">${esc(it.line_total_display || it.price_display || it.price || '—')}</span></div></li>`
    ).join('');
    return `<section class="gu-lac-card" data-lac-tag="Cart" data-lac-domain="transaction" data-cart-id="${esc(safe.cart_id)}">` +
      renderHeader('Cart', 'transaction', safe.merchant_name || tr(deps, '购物车', 'Cart'), [
        { text: total, tone: 'accent' },
        safe.item_count != null ? { text: `${safe.item_count} ${tr(deps, '件', 'items')}`, tone: 'plain' } : null,
      ]) +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '购物车为空', 'Cart is empty')}</div>`) +
      `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn gu-lac-btn-primary" data-lac-action="submit_cart_review" data-lac-tag="Cart" data-item-id="${esc(safe.cart_id)}">${tr(deps, '核对并进入结算', 'Review Checkout')}</button>` +
      `${checkoutUrl ? `<a class="gu-lac-link" href="${esc(checkoutUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '原商户购物车', 'Merchant Cart')}</a>` : ''}</footer>` +
      `</section>`;
  }

  if (tag === 'TransactionApproval') {
    const amt = formatMinorAmount(safe.amount_minor, safe.currency, safe.amount_display);
    const riskTone = safe.risk_level === 'high' ? 'bad' : (safe.risk_level === 'medium' ? 'warn' : 'ok');
    return `<section class="gu-lac-card gu-lac-takeover" data-lac-tag="TransactionApproval" data-lac-domain="transaction" data-order-ref="${esc(safe.order_ref)}" data-requires-user-takeover="true">` +
      renderHeader('TransactionApproval', 'transaction', safe.merchant_name, [
        { text: amt, tone: 'accent' },
        safe.risk_level ? { text: `risk:${safe.risk_level}`, tone: riskTone } : null,
      ]) +
      `<p class="gu-lac-text">${esc(safe.action_summary || tr(deps, '需由本人核验交易详情后确认授权', 'User approval required before executing transaction'))}</p>` +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '审批单号', 'Approval ID')}</dt><dd class="gu-lac-mono">${esc(safe.approval_id)}</dd>` +
      `<dt>${tr(deps, '订单号', 'Order')}</dt><dd class="gu-lac-mono">${esc(safe.order_ref)}</dd>` +
      `${safe.expires_at ? `<dt>${tr(deps, '有效期', 'Expires')}</dt><dd class="gu-lac-mono">${esc(safe.expires_at)}</dd>` : ''}</dl>` +
      `<div class="gu-lac-alert" data-tone="warn" role="status"><strong>${tr(deps, '禁止模型代签', 'No model auto-approval')}</strong><span>${tr(deps, '必须由用户本人确认接管。', 'Requires explicit user takeover confirmation.')}</span></div>` +
      `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn gu-lac-btn-primary" data-lac-action="request_transaction_approval" data-lac-tag="TransactionApproval" data-item-id="${esc(safe.approval_id)}" data-order-ref="${esc(safe.order_ref)}">${tr(deps, '本人确认交易详情', 'Review & Confirm')}</button></footer>` +
      `</section>`;
  }

  if (tag === 'PaymentHandoff') {
    const amt = formatMinorAmount(safe.amount_minor, safe.currency, safe.amount_display);
    const devices = parseListProp(safe.paired_devices);
    const channels = parseListProp(safe.channel_options);
    const cashierUrl = sanitizeLifeUrl(safe.cashier_url || '');
    const qrImg = renderImgEl({ qr_image_url: safe.qr_image_url }, deps, 'gu-lac-qr-img', tr(deps, '收银台支付二维码', 'Cashier QR code'));
    const returnNotice = safe.return_is_not_paid_notice || tr(
      deps,
      'App return != paid（从支付 App 返回不代表付款成功，必须以服务端/渠道真实对账状态为准）',
      'App return != paid (Returning from the payment app does not confirm payment; host reconciliation is required)',
    );
    const deviceChips = devices.map(d => {
      const label = isPlainObject(d) ? `${d.name || d.device_id}${d.platform ? ` (${d.platform})` : ''}` : String(d);
      return `<span class="gu-lac-chip">${esc(label)}</span>`;
    }).join('');
    const channelChips = channels.map(ch => {
      const id = isPlainObject(ch) ? (ch.id || ch.channel || ch.label) : String(ch);
      const label = isPlainObject(ch) ? (ch.label || ch.channel || id) : String(ch);
      const selected = safe.selected_channel && safe.selected_channel === id;
      return `<button type="button" class="gu-lac-btn" data-lac-action="select_payment_channel" data-lac-tag="PaymentHandoff" data-item-id="${esc(id)}" aria-pressed="${selected ? 'true' : 'false'}">${esc(label)}</button>`;
    }).join('');

    return `<section class="gu-lac-card gu-lac-takeover" data-lac-tag="PaymentHandoff" data-lac-domain="payment" data-order-ref="${esc(safe.order_ref)}" data-app-return-not-paid="true">` +
      renderHeader('PaymentHandoff', 'payment', safe.merchant_name, [
        { text: amt, tone: 'accent' },
        { text: safe.app_return_status || 'WAIT_RECONCILE', tone: 'warn', attr: 'data-app-return-status="true"' },
      ]) +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '商户', 'Merchant')}</dt><dd>${esc(safe.merchant_name)}${safe.merchant_id ? ` (${esc(safe.merchant_id)})` : ''}</dd>` +
      `<dt>${tr(deps, '订单号', 'Order')}</dt><dd class="gu-lac-mono">${esc(safe.order_ref)}</dd>` +
      `<dt>${tr(deps, '应付金额', 'Amount')}</dt><dd class="gu-lac-mono">${esc(amt)}</dd>` +
      `<dt>${tr(deps, '支付状态', 'State')}</dt><dd data-payment-state="true">${esc(safe.payment_state || safe.status || 'PENDING_HANDOFF')}</dd></dl>` +
      (deviceChips ? `<div class="gu-lac-group"><strong>${tr(deps, '已配对设备', 'Paired Devices')}</strong><div class="gu-lac-chips">${deviceChips}</div></div>` : '') +
      (channelChips ? `<div class="gu-lac-group"><strong>${tr(deps, '可选支付渠道', 'Channel Options')}</strong><div class="gu-lac-chips">${channelChips}</div></div>` : '') +
      `<div class="gu-lac-fallback-box" data-cashier-fallback="true">` +
      `<strong>${tr(deps, '原始收银台 / 扫码兜底', 'Raw QR / Original Cashier Fallback')}</strong>` +
      `${qrImg}` +
      `${safe.qr_payload ? `<code class="gu-lac-mono-block" data-raw-qr="true">${esc(safe.qr_payload)}</code>` : ''}` +
      `<p class="gu-lac-sub">${esc(safe.cashier_fallback_note || tr(deps, '若本机无法拉起 App，请使用已配对设备扫描原始收银台二维码或直接前往官方收银台完成付款。', 'If handoff cannot launch locally, scan the raw QR code on a paired device or open the original merchant cashier.'))}</p>` +
      `${cashierUrl ? `<a class="gu-lac-link" href="${esc(cashierUrl)}" target="_blank" rel="noopener noreferrer" data-cashier-url="true">${tr(deps, '打开官方原始收银台', 'Open Original Cashier')}</a>` : ''}` +
      `</div>` +
      `<div class="gu-lac-alert" data-tone="warn" role="status" data-return-not-paid-notice="true"><strong>App return != paid</strong><span>${esc(returnNotice)}</span></div>` +
      `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn" data-lac-action="reconcile_payment" data-lac-tag="PaymentHandoff" data-order-ref="${esc(safe.order_ref)}">${tr(deps, '查询真实支付结果', 'Reconcile Payment Status')}</button></footer>` +
      `</section>`;
  }

  if (tag === 'AuthenticationHandoff') {
    const verifyUrl = sanitizeLifeUrl(safe.verification_url || '');
    const qrImg = renderImgEl({ qr_image_url: safe.qr_image_url }, deps, 'gu-lac-qr-img', tr(deps, '登录认证二维码', 'Authentication QR'));
    const waitBanner = renderWaitOrErrorBanner(safe.auth_state || safe.status, safe.error_code, deps);
    return `<section class="gu-lac-card" data-lac-tag="AuthenticationHandoff" data-lac-domain="auth" data-auth-state="${esc(safe.auth_state)}">` +
      renderHeader('AuthenticationHandoff', 'auth', safe.service_name || safe.provider, [
        safe.auth_kind ? { text: safe.auth_kind, tone: 'plain' } : null,
        { text: safe.auth_state, tone: resolveStatusTone(safe.auth_state) },
      ]) +
      waitBanner +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '提供方', 'Provider')}</dt><dd>${esc(safe.provider)}</dd>` +
      `${safe.user_code ? `<dt>${tr(deps, '设备验证码', 'User Code')}</dt><dd class="gu-lac-mono">${esc(safe.user_code)}</dd>` : ''}` +
      `${safe.paired_device_name ? `<dt>${tr(deps, '接管设备', 'Paired Device')}</dt><dd>${esc(safe.paired_device_name)}</dd>` : ''}` +
      `${safe.expires_at ? `<dt>${tr(deps, '有效期', 'Expires')}</dt><dd class="gu-lac-mono">${esc(safe.expires_at)}</dd>` : ''}</dl>` +
      qrImg +
      (verifyUrl ? `<footer class="gu-lac-foot"><a class="gu-lac-btn gu-lac-btn-primary" href="${esc(verifyUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '前往官方授权页', 'Open Official Auth Page')}</a></footer>` : '') +
      `</section>`;
  }

  if (tag === 'DevicePicker') {
    const devices = parseListProp(safe.devices).filter(isPlainObject);
    const rows = devices.map((d, idx) => {
      const did = String(d.device_id || d.id || `dev-${idx + 1}`);
      const selected = safe.selected_device_id === did;
      const attested = d.trust_state === 'attested' || d.attested === true;
      return `<li class="gu-lac-row" data-device-id="${esc(did)}" data-selected="${selected ? 'true' : 'false'}"><div class="gu-lac-row-main"><strong>${esc(d.name || did)}</strong>` +
        `<span class="gu-lac-sub">${esc([d.platform, d.trust_state || (attested ? 'attested' : 'unverified')].filter(Boolean).join(' · '))}</span></div>` +
        `<div class="gu-lac-row-meta"><span class="gu-lac-pill" data-tone="${d.online ? 'ok' : 'unknown'}">${d.online ? tr(deps, '在线', 'Online') : tr(deps, '离线', 'Offline')}</span>` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_device" data-lac-tag="DevicePicker" data-item-id="${esc(did)}" aria-pressed="${selected ? 'true' : 'false'}">${selected ? tr(deps, '当前设备', 'Selected') : tr(deps, '选择设备', 'Select')}</button></div></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="DevicePicker" data-lac-domain="auth">` +
      renderHeader('DevicePicker', 'auth', safe.title, [
        safe.requires_attestation ? { text: tr(deps, '需设备证明', 'Attestation Required'), tone: 'warn' } : null,
      ]) +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '暂无已配对设备', 'No paired devices')}</div>`) +
      `</section>`;
  }

  if (tag === 'LiveActivity') {
    const pct = typeof safe.progress_pct === 'number' ? Math.max(0, Math.min(100, safe.progress_pct)) : null;
    const link = sanitizeLifeUrl(safe.url || '');
    const tone = resolveStatusTone(safe.status || safe.phase, safe.tone);
    const waitBanner = renderWaitOrErrorBanner(safe.status, '', deps);
    return `<section class="gu-lac-card" data-lac-tag="LiveActivity" data-lac-domain="live_status" data-tone="${esc(tone)}">` +
      renderHeader('LiveActivity', 'live_status', safe.title, [
        safe.category ? { text: safe.category, tone: 'plain' } : null,
        { text: safe.phase, tone },
      ]) +
      (safe.subtitle ? `<p class="gu-lac-text">${esc(safe.subtitle)}</p>` : '') +
      waitBanner +
      (pct != null ? `<div class="gu-lac-progress" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><div class="gu-lac-progress-bar" style="width:${pct}%"></div></div>` : '') +
      `<footer class="gu-lac-foot">${safe.eta_text ? `<span class="gu-lac-mono">ETA ${esc(safe.eta_text)}</span>` : ''}${safe.updated_at ? `<span class="gu-lac-sub">${esc(safe.updated_at)}</span>` : ''}${link ? `<a class="gu-lac-link" href="${esc(link)}" target="_blank" rel="noopener noreferrer">${tr(deps, '实时追踪', 'Track')}</a>` : ''}</footer>` +
      `</section>`;
  }

  if (tag === 'DeliveryStatus') {
    const steps = parseListProp(safe.steps);
    const trackUrl = sanitizeLifeUrl(safe.tracking_url || '');
    const stepItems = steps.map(st => {
      const label = isPlainObject(st) ? (st.label || st.stage || '') : String(st);
      const done = isPlainObject(st) && st.done === true;
      return `<li class="gu-lac-step" data-done="${done ? 'true' : 'false'}">${esc(label)}</li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="DeliveryStatus" data-lac-domain="live_status" data-order-ref="${esc(safe.order_ref)}">` +
      renderHeader('DeliveryStatus', 'live_status', safe.restaurant_name || `${tr(deps, '配送订单', 'Delivery')} ${safe.order_ref}`, [
        { text: safe.stage, tone: resolveStatusTone(safe.stage) },
        safe.eta_min != null ? { text: `ETA ${safe.eta_min} min`, tone: 'accent' } : null,
      ]) +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '订单号', 'Order')}</dt><dd class="gu-lac-mono">${esc(safe.order_ref)}</dd>` +
      `${safe.courier_name ? `<dt>${tr(deps, '骑手', 'Courier')}</dt><dd>${esc(safe.courier_name)}${safe.courier_phone_masked ? ` · ${esc(safe.courier_phone_masked)}` : ''}</dd>` : ''}` +
      `${safe.updated_at ? `<dt>${tr(deps, '更新时间', 'Updated')}</dt><dd class="gu-lac-mono">${esc(safe.updated_at)}</dd>` : ''}</dl>` +
      (stepItems ? `<ol class="gu-lac-steps">${stepItems}</ol>` : '') +
      (trackUrl ? `<footer class="gu-lac-foot"><a class="gu-lac-link" href="${esc(trackUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '查看配送轨迹', 'Live Tracking')}</a></footer>` : '') +
      `</section>`;
  }

  if (tag === 'RideStatus') {
    const trackUrl = sanitizeLifeUrl(safe.tracking_url || '');
    return `<section class="gu-lac-card" data-lac-tag="RideStatus" data-lac-domain="live_status" data-trip-id="${esc(safe.trip_id)}">` +
      renderHeader('RideStatus', 'live_status', safe.pickup && safe.dropoff ? `${safe.pickup} → ${safe.dropoff}` : `${tr(deps, '行程', 'Trip')} ${safe.trip_id}`, [
        safe.provider ? { text: safe.provider, tone: 'plain' } : null,
        { text: safe.stage, tone: resolveStatusTone(safe.stage) },
        safe.eta_min != null ? { text: `ETA ${safe.eta_min} min`, tone: 'accent' } : null,
      ]) +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '行程号', 'Trip ID')}</dt><dd class="gu-lac-mono">${esc(safe.trip_id)}</dd>` +
      `${safe.driver_name ? `<dt>${tr(deps, '司机', 'Driver')}</dt><dd>${esc(safe.driver_name)}${safe.vehicle_plate ? ` · ${esc(safe.vehicle_plate)}` : ''}</dd>` : ''}` +
      `${safe.updated_at ? `<dt>${tr(deps, '更新时间', 'Updated')}</dt><dd class="gu-lac-mono">${esc(safe.updated_at)}</dd>` : ''}</dl>` +
      (trackUrl ? `<footer class="gu-lac-foot"><a class="gu-lac-link" href="${esc(trackUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '查看实时行程', 'Track Ride')}</a></footer>` : '') +
      `</section>`;
  }

  if (tag === 'Cancellation') {
    const fee = safe.cancellation_fee_minor != null || safe.cancellation_fee_display
      ? formatMinorAmount(safe.cancellation_fee_minor, safe.currency, safe.cancellation_fee_display)
      : '—';
    const refund = safe.refund_amount_minor != null || safe.refund_amount_display
      ? formatMinorAmount(safe.refund_amount_minor, safe.currency, safe.refund_amount_display)
      : '—';
    return `<section class="gu-lac-card" data-lac-tag="Cancellation" data-lac-domain="after_sales" data-order-ref="${esc(safe.order_ref)}">` +
      renderHeader('Cancellation', 'after_sales', safe.item_summary || `${tr(deps, '取消订单', 'Cancel Order')} ${safe.order_ref}`, [
        { text: safe.status, tone: resolveStatusTone(safe.status) },
        safe.reversible === false ? { text: tr(deps, '不可撤销', 'Irreversible'), tone: 'bad' } : null,
      ]) +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '订单号', 'Order')}</dt><dd class="gu-lac-mono">${esc(safe.order_ref)}</dd>` +
      `<dt>${tr(deps, '取消费', 'Fee')}</dt><dd class="gu-lac-mono">${esc(fee)}</dd>` +
      `<dt>${tr(deps, '预计退回', 'Refund')}</dt><dd class="gu-lac-mono">${esc(refund)}</dd>` +
      `${safe.reason ? `<dt>${tr(deps, '原因', 'Reason')}</dt><dd>${esc(safe.reason)}</dd>` : ''}</dl>` +
      (safe.requires_user_confirm !== false && String(safe.status).toUpperCase() !== 'CANCELLED'
        ? `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn gu-lac-btn-danger" data-lac-action="confirm_cancellation" data-lac-tag="Cancellation" data-order-ref="${esc(safe.order_ref)}">${tr(deps, '本人确认取消', 'Confirm Cancellation')}</button></footer>`
        : '') +
      `</section>`;
  }

  if (tag === 'RefundStatus') {
    const amt = formatMinorAmount(safe.amount_minor, safe.currency, safe.amount_display);
    return `<section class="gu-lac-card" data-lac-tag="RefundStatus" data-lac-domain="after_sales" data-refund-id="${esc(safe.refund_id)}">` +
      renderHeader('RefundStatus', 'after_sales', `${tr(deps, '退款进度', 'Refund')} · ${safe.order_ref}`, [
        { text: amt, tone: 'accent' },
        { text: safe.stage, tone: resolveStatusTone(safe.stage) },
      ]) +
      `<dl class="gu-lac-kv"><dt>${tr(deps, '退款单号', 'Refund ID')}</dt><dd class="gu-lac-mono">${esc(safe.refund_id)}</dd>` +
      `${safe.receipt_id ? `<dt>${tr(deps, '关联回执', 'Receipt')}</dt><dd class="gu-lac-mono">${esc(safe.receipt_id)}</dd>` : ''}` +
      `${safe.destination_masked ? `<dt>${tr(deps, '退回账户', 'Destination')}</dt><dd class="gu-lac-mono">${esc(safe.destination_masked)}</dd>` : ''}` +
      `${safe.estimated_arrival ? `<dt>${tr(deps, '预计到账', 'ETA')}</dt><dd>${esc(safe.estimated_arrival)}</dd>` : ''}</dl>` +
      `</section>`;
  }

  if (tag === 'AffiliateDisclosure') {
    const officialUrl = sanitizeLifeUrl(safe.official_url || '');
    const affiliateUrl = sanitizeLifeUrl(safe.affiliate_url || '');
    const pureUrl = sanitizeLifeUrl(safe.non_commissioned_url || '') || officialUrl;
    const waitBanner = renderWaitOrErrorBanner(safe.referral_status || safe.status, '', deps);
    const sponsored = safe.sponsored !== false;
    const disclosureText = safe.disclosure_text || tr(
      deps,
      '包含商业推广 / 返佣披露：若通过合作链接下单，平台可能获得佣金；您可随时选择下方的纯直达无返佣官网链接。',
      'Sponsored / commission disclosure: purchases via the partner link may earn a commission. A pure non-commissioned official link is always provided below.',
    );

    return `<section class="gu-lac-card" data-lac-tag="AffiliateDisclosure" data-lac-domain="affiliate" data-sponsored="${sponsored ? 'true' : 'false'}">` +
      renderHeader('AffiliateDisclosure', 'affiliate', safe.partner_name, [
        { text: sponsored ? tr(deps, '含推广/佣金披露', 'Sponsored / Commission') : tr(deps, '无佣金声明', 'Non-commissioned'), tone: sponsored ? 'warn' : 'ok' },
        safe.referral_status ? { text: safe.referral_status, tone: resolveStatusTone(safe.referral_status) } : null,
      ]) +
      waitBanner +
      `<p class="gu-lac-text" data-disclosure-text="true">${esc(disclosureText)}</p>` +
      `${safe.commission_notice ? `<p class="gu-lac-sub">${esc(safe.commission_notice)}</p>` : ''}` +
      `<dl class="gu-lac-kv">` +
      `<dt>${tr(deps, '官方目标地址', 'Official Destination')}</dt><dd>${officialUrl ? `<a class="gu-lac-link" href="${esc(officialUrl)}" target="_blank" rel="noopener noreferrer" data-official-url="true">${esc(officialUrl)}</a>` : '—'}</dd>` +
      `<dt>${tr(deps, '纯无返佣替代链接', 'Pure Non-Commissioned Link')}</dt><dd>${pureUrl ? `<a class="gu-lac-link" href="${esc(pureUrl)}" target="_blank" rel="noopener noreferrer" data-non-commissioned-url="true">${esc(pureUrl)}</a>` : '—'}</dd>` +
      `${affiliateUrl && !isWaitStatus(safe.referral_status) ? `<dt>${tr(deps, '合作推广链接', 'Affiliate Link')}</dt><dd><a class="gu-lac-link" href="${esc(affiliateUrl)}" target="_blank" rel="noopener noreferrer" data-affiliate-url="true">${esc(affiliateUrl)}</a></dd>` : ''}` +
      `</dl></section>`;
  }

  if (tag === 'ServerCompare') {
    const servers = parseListProp(safe.servers).filter(isPlainObject);
    const pureUrl = sanitizeLifeUrl(safe.non_commissioned_url || '');
    const waitBanner = renderWaitOrErrorBanner(safe.referral_status || safe.status, '', deps);
    const rows = servers.map((srv, idx) => {
      const sid = String(srv.plan_id || srv.id || `srv-${idx + 1}`);
      const selected = safe.selected_plan_id === sid;
      const sUrl = sanitizeLifeUrl(srv.official_url || srv.url || '');
      return `<li class="gu-lac-row" data-plan-id="${esc(sid)}" data-selected="${selected ? 'true' : 'false'}"><div class="gu-lac-row-main"><strong>${esc(srv.name || sid)}</strong>` +
        `<span class="gu-lac-sub">${esc([srv.vcpu != null ? `${srv.vcpu} vCPU` : '', srv.ram_gb != null ? `${srv.ram_gb} GB RAM` : '', srv.disk_gb != null ? `${srv.disk_gb} GB` : '', srv.security_tier].filter(Boolean).join(' · '))}</span></div>` +
        `<div class="gu-lac-row-meta"><span class="gu-lac-price">${esc(srv.monthly_price != null ? `${srv.monthly_price} ${srv.currency || ''}/${srv.billing_cycle || 'mo'}`.trim() : '—')}</span>` +
        `<button type="button" class="gu-lac-btn" data-lac-action="select_server_plan" data-lac-tag="ServerCompare" data-item-id="${esc(sid)}" aria-pressed="${selected ? 'true' : 'false'}">${selected ? tr(deps, '已选择', 'Selected') : tr(deps, '对比/选用', 'Select')}</button>` +
        `${sUrl ? `<a class="gu-lac-link" href="${esc(sUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '官网', 'Official')}</a>` : ''}</div></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="ServerCompare" data-lac-domain="cloud_pc">` +
      renderHeader('ServerCompare', 'cloud_pc', safe.title, [
        safe.provider ? { text: safe.provider, tone: 'accent' } : null,
        safe.region ? { text: safe.region, tone: 'plain' } : null,
      ]) +
      waitBanner +
      (rows ? `<ul class="gu-lac-list">${rows}</ul>` : `<div class="gu-lac-empty">${tr(deps, '暂无云主机方案', 'No server plans')}</div>`) +
      (pureUrl ? `<footer class="gu-lac-foot"><a class="gu-lac-link" href="${esc(pureUrl)}" target="_blank" rel="noopener noreferrer" data-non-commissioned-url="true">${tr(deps, '纯无返佣官网直达', 'Pure Non-Commissioned Official Link')}</a></footer>` : '') +
      `</section>`;
  }

  if (tag === 'EnvironmentSetup') {
    const steps = parseListProp(safe.steps);
    const pct = typeof safe.progress_pct === 'number' ? Math.max(0, Math.min(100, safe.progress_pct)) : null;
    const pairingUrl = sanitizeLifeUrl(safe.pairing_url || '');
    const waitBanner = renderWaitOrErrorBanner(safe.status, safe.error_code, deps);
    const stepList = steps.map((st, idx) => {
      const label = isPlainObject(st) ? (st.name || st.label || `Step ${idx + 1}`) : String(st);
      const stState = isPlainObject(st) ? String(st.status || (st.done ? 'done' : 'pending')) : 'pending';
      return `<li class="gu-lac-step" data-done="${stState === 'done' ? 'true' : 'false'}"><span>${esc(label)}</span><code class="gu-lac-mono">${esc(stState)}</code></li>`;
    }).join('');
    return `<section class="gu-lac-card" data-lac-tag="EnvironmentSetup" data-lac-domain="cloud_pc" data-setup-id="${esc(safe.setup_id)}">` +
      renderHeader('EnvironmentSetup', 'cloud_pc', `${safe.environment_type}${safe.target_host ? ` · ${safe.target_host}` : ''}`, [
        safe.security_tier ? { text: safe.security_tier, tone: 'accent' } : null,
        safe.host_key_pinned === true
          ? { text: tr(deps, 'HostKey 已固定', 'Host Key Pinned'), tone: 'ok' }
          : (safe.host_key_pinned === false ? { text: tr(deps, 'HostKey 未固定', 'Host Key Unpinned'), tone: 'bad' } : null),
        { text: safe.status, tone: resolveStatusTone(safe.status) },
      ]) +
      waitBanner +
      (pct != null ? `<div class="gu-lac-progress" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><div class="gu-lac-progress-bar" style="width:${pct}%"></div></div>` : '') +
      (stepList ? `<ol class="gu-lac-steps">${stepList}</ol>` : '') +
      `<footer class="gu-lac-foot"><button type="button" class="gu-lac-btn" data-lac-action="retry_environment_setup" data-lac-tag="EnvironmentSetup" data-item-id="${esc(safe.setup_id)}">${tr(deps, '检查环境状态', 'Verify Setup')}</button>` +
      `${pairingUrl ? `<a class="gu-lac-link" href="${esc(pairingUrl)}" target="_blank" rel="noopener noreferrer">${tr(deps, '配对指南', 'Pairing Guide')}</a>` : ''}</footer>` +
      `</section>`;
  }

  return '';
}

function projectPlainText(blocks, opts = {}) {
  return blocks.map(b => {
    const tag = b.type || b.tag;
    const status = b.auth_state || b.status || '';
    if (tag === 'PlacePicker') return `[PlacePicker] ${b.title}${status ? ` (${status})` : ''}`;
    if (tag === 'Weather') return `[Weather] ${b.location} ${b.condition || ''} ${status}`.trim();
    if (tag === 'HourlyForecast') return `[HourlyForecast] ${b.location} ${status}`.trim();
    if (tag === 'DailyForecast') return `[DailyForecast] ${b.location} ${status}`.trim();
    if (tag === 'ProductCarousel') return `[ProductCarousel] ${b.title}`;
    if (tag === 'ProductCompare') return `[ProductCompare] ${b.title}`;
    if (tag === 'RestaurantCard') return `[RestaurantCard] ${b.name}`;
    if (tag === 'Menu') return `[Menu] ${b.restaurant_name}`;
    if (tag === 'FoodOptions') return `[FoodOptions] ${b.item_name}`;
    if (tag === 'RideOptions') return `[RideOptions] ${b.origin} -> ${b.destination}`;
    if (tag === 'FareCompare') return `[FareCompare] ${b.origin} -> ${b.destination}`;
    if (tag === 'DriverCard') return `[DriverCard] ${b.driver_name} (${b.license_plate || b.trip_id})`;
    if (tag === 'Cart') return `[Cart] ${b.cart_id} · ${formatMinorAmount(b.subtotal_minor, b.currency, b.subtotal_display)}`;
    if (tag === 'TransactionApproval') return `[TransactionApproval] ${b.order_ref} · ${b.merchant_name} (No model auto-approval)`;
    if (tag === 'PaymentHandoff') return `[PaymentHandoff] ${b.merchant_name} · ${b.order_ref} · ${formatMinorAmount(b.amount_minor, b.currency, b.amount_display)} · App return != paid`;
    if (tag === 'AuthenticationHandoff') return `[AuthenticationHandoff] ${b.provider} · ${b.auth_state}`;
    if (tag === 'DevicePicker') return `[DevicePicker] ${b.title}`;
    if (tag === 'LiveActivity') return `[LiveActivity] ${b.title} · ${b.phase}`;
    if (tag === 'DeliveryStatus') return `[DeliveryStatus] ${b.order_ref} · ${b.stage}`;
    if (tag === 'RideStatus') return `[RideStatus] ${b.trip_id} · ${b.stage}`;
    if (tag === 'Cancellation') return `[Cancellation] ${b.order_ref} · ${b.status}`;
    if (tag === 'RefundStatus') return `[RefundStatus] ${b.refund_id} · ${b.stage}`;
    if (tag === 'AffiliateDisclosure') return `[AffiliateDisclosure] ${b.partner_name} · official=${sanitizeLifeUrl(b.official_url || '')} · pure=${sanitizeLifeUrl(b.non_commissioned_url || b.official_url || '')}`;
    if (tag === 'ServerCompare') return `[ServerCompare] ${b.title}`;
    if (tag === 'EnvironmentSetup') return `[EnvironmentSetup] ${b.setup_id} · ${b.environment_type} · ${b.status}`;
    return tr(opts, `[${tag}]`, `[${tag}]`);
  }).filter(Boolean).join('\n');
}

export function renderLifeAppleCloudBlock(block, deps = {}) {
  const safeDeps = deps && typeof deps === 'object' ? deps : {};
  const validation = validateLifeAppleCloudBlock(block, safeDeps);
  if (!validation.valid) {
    const diagText = validation.diagnostics.join('；');
    return {
      valid: false,
      actions_enabled: false,
      diagnostics: validation.diagnostics,
      html: `<div class="gu-err gu-lac-rejected" role="alert" data-lac-valid="false">${tr(safeDeps, '组件未通过安全核验', 'Block failed security validation')}：${esc(redactSensitiveText(redactSecrets(diagText)))}</div>`,
      plain_text: redactSensitiveText(redactSecrets(`Block rejected: ${diagText}`)),
      blocks: [],
    };
  }

  const nodes = Array.isArray(validation.blocks) && validation.blocks.length
    ? validation.blocks
    : [validation.redacted];
  const html = `<div class="gu-lac-wrap" data-lac-valid="true" data-lac-version="${esc(LIFE_APPLE_CLOUD_EXTENSION_VERSION)}">${nodes.map(n => renderSingleLifeAppleCloudNode(n, safeDeps)).join('')}</div>`;

  const hasBlockingWait = nodes.every(n => {
    const st = String(n.auth_state || n.status || '').trim().toUpperCase();
    return isWaitStatus(st) || isErrorStatus(st);
  });

  return {
    valid: true,
    actions_enabled: !hasBlockingWait && (block?.status === undefined || block.status === 'complete' || !isErrorStatus(block.status)),
    diagnostics: [],
    html,
    plain_text: redactSensitiveText(redactSecrets(projectPlainText(nodes, safeDeps))),
    blocks: nodes,
  };
}

/**
 * Compatibility composer delegating MapView / PlaceCard / RouteView style payloads
 * to the canonical `map-route.js` renderer without duplicating map tag specs.
 */
export function renderMapCompatBlock(data, deps = {}) {
  const safe = redactSensitiveLifeFields(isPlainObject(data) ? data : {});
  const tag = safe.type || safe.tag;
  const normalized = { ...safe };
  if (tag === 'PlaceCard' && !Array.isArray(normalized.items)) {
    normalized.items = [{
      id: safe.place_id || safe.id || 'place-1',
      name: safe.name || safe.title || 'POI',
      address: safe.address,
      category: safe.category,
      lat: safe.lat,
      lng: safe.lng,
      distance_m: safe.distance_m,
      rating: safe.rating,
      map_url: safe.map_url || safe.url,
    }];
  } else if (tag === 'RouteView' && !normalized.route) {
    normalized.route = {
      origin: safe.origin,
      destination: safe.destination,
      distance_m: safe.distance_m,
      duration_s: safe.duration_s,
      summary: safe.summary,
      steps: Array.isArray(safe.steps) ? safe.steps : [],
    };
  }
  return {
    compat_tag: MAP_COMPAT_TAGS.includes(tag) ? tag : 'MapView',
    html: renderMapRouteBlock(normalized, deps),
    plain_text: projectMapRoutePlainText(normalized, deps),
  };
}

const TAKEOVER_REQUIRED_ACTIONS = new Set([
  'request_transaction_approval',
  'confirm_cancellation',
  'open_payment_handoff',
]);

export function buildLifeAppleCloudActionPayload(action, block = {}, extra = {}) {
  const safeBlock = redactSensitiveLifeFields(isPlainObject(block) ? block : {});
  const safeExtra = redactSensitiveLifeFields(isPlainObject(extra) ? extra : {});
  const tag = String(safeBlock.type || safeBlock.tag || safeExtra.tag || '').trim();
  const act = String(action || '').trim();

  if (!act || !tag || !LIFE_APPLE_CLOUD_TAGS[tag]) {
    return {
      valid: false,
      error: 'invalid_life_apple_cloud_action',
      payload: null,
    };
  }

  if (
    safeExtra.model_approved === true ||
    safeExtra.auto_approve === true ||
    safeExtra.skip_user_takeover === true ||
    safeBlock.model_approved === true ||
    safeBlock.auto_approve === true ||
    safeBlock.skip_user_takeover === true
  ) {
    return {
      valid: false,
      error: 'mgrs_e3_g12_self_approval_forbidden',
      payload: null,
    };
  }

  if (containsUnsafeField(block) || containsUnsafeField(extra)) {
    return {
      valid: false,
      error: 'sensitive_field_forbidden',
      payload: null,
    };
  }

  const rawUrl = safeExtra.url || safeBlock.official_url || safeBlock.non_commissioned_url || safeBlock.cashier_url || safeBlock.verification_url || safeBlock.map_url || '';
  const sanitizedUrl = rawUrl ? sanitizeLifeUrl(rawUrl) : '';
  if (rawUrl && !sanitizedUrl) {
    return {
      valid: false,
      error: 'unsafe_url_forbidden',
      payload: null,
    };
  }

  const isReconcile = act === 'reconcile_payment';
  const requiresTakeover = TAKEOVER_REQUIRED_ACTIONS.has(act) || SELF_APPROVAL_BLOCK_TAGS.has(tag);

  const payload = {
    extension_version: LIFE_APPLE_CLOUD_EXTENSION_VERSION,
    tag,
    action: act,
    session_id: String(safeExtra.session_id || safeBlock.session_id || ''),
    message_id: String(safeExtra.message_id || safeBlock.message_id || ''),
    block_id: String(safeExtra.block_id || safeBlock.block_id || ''),
    item_id: String(safeExtra.item_id || safeBlock.order_ref || safeBlock.cart_id || safeBlock.setup_id || ''),
    order_ref: String(safeExtra.order_ref || safeBlock.order_ref || ''),
    requires_user_takeover: requiresTakeover,
    model_approved: false,
    auto_approve: false,
    reconcile_only: isReconcile,
    non_commissioned: act === 'open_non_commissioned_link',
    ...(sanitizedUrl ? { url: sanitizedUrl } : {}),
    request_key: JSON.stringify([
      String(safeExtra.session_id || safeBlock.session_id || ''),
      String(safeExtra.message_id || safeBlock.message_id || ''),
      String(safeExtra.block_id || safeBlock.block_id || ''),
      tag,
      act,
      String(safeExtra.item_id || safeBlock.order_ref || ''),
    ]),
  };

  return {
    valid: true,
    error: null,
    payload,
  };
}
