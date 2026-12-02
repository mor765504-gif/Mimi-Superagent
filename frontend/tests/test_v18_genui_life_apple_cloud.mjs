import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import {
  CATALOG_VERSION,
  GU_CAT,
  V17M_EXTENSION_TAGS,
  V18_COMMERCE_TAGS,
} from '../web/shared/genui/catalog.js';
import { compileBlock } from '../web/shared/genui/blocks.js';
import { signCommercePayload } from '../web/shared/genui/templates/commerce-payment.js';
import { LIFE_TOOL_TEMPLATE_ID, mapToolResultToTemplate, supportedTools } from '../web/shared/genui/templates/mappers.js';
import {
  LIFE_APPLE_CLOUD_EXTENSION_VERSION,
  LIFE_APPLE_CLOUD_TAGS,
  LIFE_APPLE_CLOUD_DOMAINS,
  MAP_COMPAT_TAGS,
  validateLifeAppleCloudBlock,
  renderLifeAppleCloudBlock,
  renderMapCompatBlock,
  buildLifeAppleCloudActionPayload,
  sanitizeLifeUrl,
  sanitizeLifeMediaUrl,
} from '../web/shared/genui/templates/life-apple-cloud.js';

const EXPECTED_TAGS = [
  'PlacePicker',
  'Weather',
  'HourlyForecast',
  'DailyForecast',
  'ProductCarousel',
  'ProductCompare',
  'RestaurantCard',
  'Menu',
  'FoodOptions',
  'RideOptions',
  'FareCompare',
  'DriverCard',
  'Cart',
  'TransactionApproval',
  'PaymentHandoff',
  'AuthenticationHandoff',
  'DevicePicker',
  'LiveActivity',
  'DeliveryStatus',
  'RideStatus',
  'Cancellation',
  'RefundStatus',
  'AffiliateDisclosure',
  'ServerCompare',
  'EnvironmentSetup',
];

const SAMPLE_BLOCKS = {
  PlacePicker: {
    type: 'PlacePicker',
    picker_id: 'pick-1',
    title: 'Select Destination',
    query: 'Coffee near Station',
    provider: 'tencent_maps',
    auth_state: 'READY',
    places: [{ id: 'p1', name: 'Station Cafe', address: 'No. 1 Rd', distance: '220 m', map_url: 'https://map.example.org/p1' }],
    selected_place_id: 'p1',
  },
  Weather: {
    type: 'Weather',
    location: 'Shanghai',
    condition: 'Partly Cloudy',
    temp_c: 22,
    humidity_pct: 58,
    wind_kph: 14,
    unit: 'C',
    observed_at: '2026-12-02T12:00:00Z',
    source: 'Official Meteo',
    source_url: 'https://weather.example.org/shanghai',
    status: 'READY',
  },
  HourlyForecast: {
    type: 'HourlyForecast',
    location: 'Shanghai',
    timezone: 'Asia/Shanghai',
    unit: 'C',
    hours: [{ time: '13:00', temp: 23, condition: 'Cloudy', precip_pct: 10 }],
    status: 'READY',
  },
  DailyForecast: {
    type: 'DailyForecast',
    location: 'Shanghai',
    unit: 'C',
    days: [{ date: '2026-12-03', low: 14, high: 21, condition: 'Clear' }],
    status: 'READY',
  },
  ProductCarousel: {
    type: 'ProductCarousel',
    title: 'Recommended Keyboards',
    currency: 'USD',
    items: [{ product_id: 'sku-1', title: 'Linear 65%', price: '99.00', merchant: 'KeyLab', url: 'https://shop.example.org/1' }],
  },
  ProductCompare: {
    type: 'ProductCompare',
    title: 'Keyboard Comparison',
    attributes: ['switches', 'battery'],
    winner_product_id: 'sku-1',
    items: [
      { product_id: 'sku-1', title: 'Model A', price: '99.00', currency: 'USD', specs: { switches: 'Hot-swap', battery: '4000mAh' } },
      { product_id: 'sku-2', title: 'Model B', price: '129.00', currency: 'USD', specs: { switches: 'Soldered', battery: '3000mAh' } },
    ],
  },
  RestaurantCard: {
    type: 'RestaurantCard',
    restaurant_id: 'rest-1',
    name: 'Noodle House',
    cuisine: 'Ramen',
    rating: 4.8,
    delivery_eta_min: 25,
    delivery_fee: '3.00',
    min_order: '20.00',
    currency: 'CNY',
    open_now: true,
    url: 'https://delivery.example.org/rest-1',
  },
  Menu: {
    type: 'Menu',
    restaurant_id: 'rest-1',
    restaurant_name: 'Noodle House',
    currency: 'CNY',
    items: [{ item_id: 'dish-1', name: 'Tonkotsu Ramen', category: 'Mains', price: '38.00' }],
  },
  FoodOptions: {
    type: 'FoodOptions',
    item_id: 'dish-1',
    item_name: 'Tonkotsu Ramen',
    base_price: '38.00',
    currency: 'CNY',
    quantity: 1,
    groups: [{ name: 'Noodle Firmness', required: true, choices: ['Soft', 'Medium', 'Firm'] }],
  },
  RideOptions: {
    type: 'RideOptions',
    origin: 'Home',
    destination: 'Airport T2',
    provider: 'RidePartner',
    currency: 'CNY',
    selected_option_id: 'eco',
    options: [{ option_id: 'eco', label: 'Economy', eta_min: 4, seats: 4, fare: '68.00' }],
  },
  FareCompare: {
    type: 'FareCompare',
    origin: 'Home',
    destination: 'Airport T2',
    currency: 'CNY',
    cheapest_quote_id: 'q1',
    fastest_quote_id: 'q2',
    quotes: [
      { quote_id: 'q1', provider: 'Provider A', tier: 'Economy', eta_min: 5, fare: '65.00' },
      { quote_id: 'q2', provider: 'Provider B', tier: 'Express', eta_min: 2, fare: '74.00' },
    ],
  },
  DriverCard: {
    type: 'DriverCard',
    trip_id: 'trip-900',
    driver_name: 'Zhang Wei',
    rating: 4.95,
    vehicle_color: 'Silver',
    vehicle_model: 'Sedan',
    license_plate: '沪A·12345',
    eta_min: 3,
    phone_masked: '138****8899',
  },
  Cart: {
    type: 'Cart',
    cart_id: 'cart-42',
    merchant_name: 'FreshMart',
    currency: 'CNY',
    subtotal_minor: 5600,
    item_count: 2,
    checkout_url: 'https://shop.example.org/cart/42',
    items: [{ title: 'Sparkling Water', quantity: 2, line_total_display: '56.00 CNY' }],
  },
  TransactionApproval: {
    type: 'TransactionApproval',
    approval_id: 'appr-1',
    order_ref: 'ord-777',
    merchant_name: 'FreshMart',
    action_summary: 'Approve order checkout',
    amount_minor: 5600,
    currency: 'CNY',
    risk_level: 'low',
    requires_user_takeover: true,
  },
  PaymentHandoff: {
    type: 'PaymentHandoff',
    handoff_id: 'pay-1',
    order_ref: 'ord-777',
    merchant_name: 'FreshMart',
    merchant_id: 'm-fresh',
    amount_minor: 5600,
    currency: 'CNY',
    paired_devices: [{ device_id: 'iphone-1', name: 'iPhone 16 Pro', platform: 'iOS' }],
    channel_options: [{ id: 'alipay', label: 'Alipay' }, { id: 'unionpay', label: 'UnionPay' }],
    selected_channel: 'alipay',
    qr_payload: 'https://cashier.example.org/qr/ord-777',
    cashier_url: 'https://cashier.example.org/pay/ord-777',
    app_return_status: 'RETURNED_UNVERIFIED',
    payment_state: 'PENDING_RECONCILE',
  },
  AuthenticationHandoff: {
    type: 'AuthenticationHandoff',
    auth_id: 'auth-1',
    provider: 'github',
    service_name: 'GitHub OAuth',
    auth_kind: 'device_code',
    auth_state: 'WAIT_OAUTH_CONFIG',
    user_code: 'ABCD-1234',
    verification_url: 'https://github.com/login/device',
  },
  DevicePicker: {
    type: 'DevicePicker',
    picker_id: 'dp-1',
    title: 'Choose Paired Device',
    requires_attestation: true,
    selected_device_id: 'mac-1',
    devices: [{ device_id: 'mac-1', name: 'Studio Mac', platform: 'macOS', trust_state: 'attested', online: true }],
  },
  LiveActivity: {
    type: 'LiveActivity',
    activity_id: 'act-1',
    category: 'delivery',
    title: 'Order On The Way',
    subtitle: '2 stops away',
    phase: 'arriving',
    progress_pct: 80,
    eta_text: '6 min',
    status: 'ACTIVE',
  },
  DeliveryStatus: {
    type: 'DeliveryStatus',
    order_ref: 'ord-deliv-1',
    restaurant_name: 'Noodle House',
    courier_name: 'Li Ming',
    courier_phone_masked: '139****0011',
    stage: 'arriving',
    eta_min: 5,
    steps: [{ label: 'Placed', done: true }, { label: 'Arriving', done: false }],
  },
  RideStatus: {
    type: 'RideStatus',
    trip_id: 'trip-900',
    provider: 'RidePartner',
    driver_name: 'Zhang Wei',
    vehicle_plate: '沪A·12345',
    stage: 'arriving',
    eta_min: 3,
    pickup: 'Home',
    dropoff: 'Airport T2',
  },
  Cancellation: {
    type: 'Cancellation',
    cancellation_id: 'can-1',
    order_ref: 'ord-777',
    item_summary: 'Noodle House Order',
    cancellation_fee_minor: 0,
    refund_amount_minor: 5600,
    currency: 'CNY',
    reversible: false,
    requires_user_confirm: true,
    status: 'PENDING_CONFIRM',
  },
  RefundStatus: {
    type: 'RefundStatus',
    refund_id: 'ref-101',
    order_ref: 'ord-777',
    receipt_id: 'rcpt-777',
    amount_minor: 5600,
    currency: 'CNY',
    stage: 'processing',
    destination_masked: 'Visa •••• 4242',
    estimated_arrival: '1-3 business days',
  },
  AffiliateDisclosure: {
    type: 'AffiliateDisclosure',
    disclosure_id: 'aff-1',
    partner_name: 'Cloud Provider Official',
    sponsored: true,
    referral_status: 'WAIT_COMMERCIAL_AUTH',
    official_url: 'https://cloud.example.org/servers',
    non_commissioned_url: 'https://cloud.example.org/servers?ref=none',
    affiliate_url: 'https://cloud.example.org/servers?aff=partner',
  },
  ServerCompare: {
    type: 'ServerCompare',
    compare_id: 'srv-cmp-1',
    title: 'BYO Always-On Cloud Node Options',
    provider: 'Cloud Provider Official',
    region: 'ap-shanghai',
    selected_plan_id: 'cvm-2c4g',
    non_commissioned_url: 'https://cloud.example.org/cvm',
    servers: [{ plan_id: 'cvm-2c4g', name: '2C4G Starter', vcpu: 2, ram_gb: 4, disk_gb: 50, monthly_price: '45', currency: 'CNY', billing_cycle: 'mo', security_tier: 'TIER_GENERIC_VPS', official_url: 'https://cloud.example.org/cvm/2c4g' }],
  },
  EnvironmentSetup: {
    type: 'EnvironmentSetup',
    setup_id: 'env-1',
    target_host: 'my-node.example.org',
    environment_type: 'byo_server',
    security_tier: 'TIER_HARDWARE_CVM',
    host_key_pinned: true,
    progress_pct: 60,
    steps: [{ name: 'Verify SSH host key', status: 'done' }, { name: 'Pair device attestation', status: 'pending' }],
    status: 'IN_PROGRESS',
  },
};

test('exports version, all 25 tags across 12 domains, and has zero collision with core/v17m/commerce/map tags', () => {
  assert.equal(LIFE_APPLE_CLOUD_EXTENSION_VERSION, 'mimi-ui-ext/v18-life-apple-cloud-1');
  assert.deepEqual(Object.keys(LIFE_APPLE_CLOUD_DOMAINS).length, 12);

  const domainTags = Object.values(LIFE_APPLE_CLOUD_DOMAINS).flat();
  assert.deepEqual(domainTags.sort(), [...EXPECTED_TAGS].sort());
  assert.deepEqual(Object.keys(LIFE_APPLE_CLOUD_TAGS).sort(), [...EXPECTED_TAGS].sort());

  const existing = new Set([
    ...Object.keys(GU_CAT),
    ...Object.keys(V17M_EXTENSION_TAGS),
    ...Object.keys(V18_COMMERCE_TAGS),
    ...MAP_COMPAT_TAGS,
  ]);
  for (const tag of Object.keys(LIFE_APPLE_CLOUD_TAGS)) {
    assert.equal(existing.has(tag), false, `unexpected tag collision for ${tag}`);
  }
});

test('validates and renders all 25 domain components with clean markup', () => {
  for (const tag of EXPECTED_TAGS) {
    const sample = SAMPLE_BLOCKS[tag];
    assert.ok(sample, `missing sample fixture for ${tag}`);
    const check = validateLifeAppleCloudBlock(sample);
    assert.equal(check.valid, true, `${tag} failed validation: ${check.diagnostics.join(', ')}`);

    const rendered = renderLifeAppleCloudBlock(sample, { lang: 'en' });
    assert.equal(rendered.valid, true, `${tag} failed render: ${rendered.diagnostics.join(', ')}`);
    assert.match(rendered.html, new RegExp(`data-lac-tag="${tag}"`));
    assert.ok(rendered.plain_text.length > 0, `empty plain_text for ${tag}`);
  }
});

test('enforces PaymentHandoff requirements and App return != paid notice', () => {
  const rendered = renderLifeAppleCloudBlock(SAMPLE_BLOCKS.PaymentHandoff, { lang: 'en' });
  assert.equal(rendered.valid, true);
  assert.match(rendered.html, /FreshMart/);
  assert.match(rendered.html, /56\.00 CNY/);
  assert.match(rendered.html, /ord-777/);
  assert.match(rendered.html, /iPhone 16 Pro/);
  assert.match(rendered.html, /Alipay/);
  assert.match(rendered.html, /data-cashier-fallback="true"/);
  assert.match(rendered.html, /data-cashier-url="true"/);
  assert.match(rendered.html, /App return != paid/);

  const reconcileAction = buildLifeAppleCloudActionPayload('reconcile_payment', SAMPLE_BLOCKS.PaymentHandoff, {
    session_id: 's1',
    message_id: 'm1',
    block_id: 'b1',
  });
  assert.equal(reconcileAction.valid, true);
  assert.equal(reconcileAction.payload.reconcile_only, true);
  assert.equal(reconcileAction.payload.requires_user_takeover, true);
  assert.equal(reconcileAction.payload.model_approved, false);
});

test('requires host attestation on all four transactional cards in the compiler and validator', () => {
  const key = 'test-only-life-signing-key';
  const validatorPath = fileURLToPath(new URL('../web/shared/genui/validate.mjs', import.meta.url));
  const validate = request => {
    const run = spawnSync(process.execPath, [validatorPath], {
      input: JSON.stringify({ operation: 'validate', ...request }),
      encoding: 'utf8',
    });
    assert.equal(run.status, 0, run.stderr);
    return JSON.parse(run.stdout);
  };
  for (const type of ['TransactionApproval', 'PaymentHandoff', 'Cancellation', 'RefundStatus']) {
    const sample = SAMPLE_BLOCKS[type];
    const signed = signCommercePayload(sample, key);
    const options = { secretKey: key };
    const failures = [
      compileBlock(sample, undefined, options),
      compileBlock(signed),
      compileBlock({ ...signed, order_ref: 'tampered' }, undefined, options),
      compileBlock({ ...signed, signature_alg: 'sha256' }, undefined, options),
      validate({ block: { ...signed, secret_key: key } }).block,
      validate({ block: { blocks: [sample] }, secret_key: key }).block,
    ];
    for (const rejected of failures) {
      assert.equal(rejected.valid, false, type);
      assert.equal(rejected.actions_enabled, false, type);
      assert.doesNotMatch(rejected.html, /data-lac-action|gu-lac-card/);
    }
    const compiled = compileBlock({ blocks: [signed] }, undefined, options);
    assert.equal(compiled.valid, true, compiled.diagnostics.join(', '));
    assert.equal(compiled.life_host_attested, true);
    assert.match(compiled.html, new RegExp(`data-lac-tag="${type}"`));
    assert.equal(validate({ life_apple_cloud_block: signed, secret_key: key }).valid, true, type);
  }
  const refund = SAMPLE_BLOCKS.RefundStatus;
  const attrs = Object.entries(refund).filter(([key]) => key !== 'type').map(([key, value]) => `${key}="${value}"`).join(' ');
  const raw = { raw_markup: `<RefundStatus ${attrs} />`, closed: true, status: 'complete', catalog_version: CATALOG_VERSION };
  const unsigned = compileBlock(raw, undefined, { secretKey: key });
  assert.equal(unsigned.valid, false);
  const { host_signature } = signCommercePayload(refund, key);
  const signed = { ...raw, raw_markup: `<RefundStatus ${attrs} host_signature="${host_signature}" />` };
  assert.equal(validate({ block: signed, secret_key: key }).valid, true);
  const wrapped = { ...raw, raw_markup: `<ToolCard title="Refund" template="RefundStatus" data='${JSON.stringify(refund)}' />` };
  const rejected = validate({ block: wrapped });
  assert.equal(rejected.valid, false);
  assert.doesNotMatch(rejected.block.html, /rcpt-777/);
});

test('maps Mimi Life and WeatherKit tool outputs to the seven chat cards', () => {
  for (const tool of ['weather', 'get_weather', 'forecast_weather', 'amap', 'apple_maps']) {
    assert.ok(supportedTools().includes(tool));
  }
  const blocks = (tool, data) => {
    const mapped = mapToolResultToTemplate(tool, JSON.stringify({ status: 'ok', data }));
    assert.equal(mapped.template, LIFE_TOOL_TEMPLATE_ID);
    const compiled = compileBlock(mapped.data);
    assert.equal(compiled.valid, true, compiled.diagnostics.join(', '));
    return mapped.data.blocks;
  };
  const offer = { offer_id: 'offer-42', title: 'Headphones', merchant_name: 'Shop', vertical: 'shopping', final_price_minor: 2599, currency: 'CNY' };
  const [product] = blocks('mimi_life_search', { offers: [offer] });
  assert.equal(product.type, 'ProductCarousel');
  assert.equal(product.items[0].product_id, 'offer-42');
  assert.equal(product.items[0].price, '25.99');
  const [compare] = blocks('mimi_life_compare', { comparisons: [offer], best_net_price_offer_id: 'offer-42' });
  assert.equal(compare.type, 'ProductCompare');
  assert.equal(compare.winner_product_id, 'offer-42');
  const [ride] = blocks('ride_options', { origin: 'Home', destination: 'Station', options: [{ option_id: 'ride-1', fare: 0, eta_min: 3 }] });
  assert.deepEqual([ride.type, ride.options[0].id, ride.options[0].fare], ['RideOptions', 'ride-1', 0]);
  const [fare] = blocks('fare_compare', { origin: 'Home', destination: 'Station', quotes: [{ quote_id: 'quote-1', fare: 6 }] });
  assert.equal(fare.type, 'FareCompare');
  assert.equal(fare.quotes[0].id, 'quote-1');
  const weather = blocks('get_weather', {
    provider: 'weatherkit', lat: 31.2, lng: 121.5,
    current: { temperature_c: -1, condition_code: 'Cloudy', humidity: 0.55 },
    hourly: [{ forecast_start: '2026-12-03T15:00:00Z', temperature_c: 0, precipitation_chance: 0.25 }],
    daily: [{ forecast_start: '2026-12-03', temperature_min_c: -2, temperature_max_c: 6 }],
  });
  assert.deepEqual(weather.map(b => b.type), ['Weather', 'HourlyForecast', 'DailyForecast']);
  assert.equal(weather[0].temp_c, -1);
  assert.equal(weather[1].hours[0].temp, 0);
  assert.equal(weather[1].hours[0].precip_pct, 25);
  assert.equal(weather[2].days[0].low, -2);
  const [waiting] = blocks('weather', { status: 'WAIT_AUTH', location: 'Shanghai', temp_c: 42 });
  assert.equal(waiting.status, 'WAIT_AUTH');
  assert.equal(waiting.temp_c, undefined);
  assert.equal(mapToolResultToTemplate('weather', 'The weather is nice.'), null);
  assert.equal(mapToolResultToTemplate('mimi_life', SAMPLE_BLOCKS.PaymentHandoff), null);
});

test('enforces AffiliateDisclosure official URL, pure non-commissioned link, and WAIT_COMMERCIAL_AUTH honesty', () => {
  const rendered = renderLifeAppleCloudBlock(SAMPLE_BLOCKS.AffiliateDisclosure, { lang: 'en' });
  assert.equal(rendered.valid, true);
  assert.match(rendered.html, /data-sponsored="true"/);
  assert.match(rendered.html, /data-official-url="true"/);
  assert.match(rendered.html, /data-non-commissioned-url="true"/);
  assert.match(rendered.html, /WAIT_COMMERCIAL_AUTH/);
  // When referral_status is WAIT_COMMERCIAL_AUTH, affiliate tracking link is withheld.
  assert.doesNotMatch(rendered.html, /data-affiliate-url="true"/);
});

test('rejects XSS, unsafe javascript:/data: URLs, raw PAN/CVV/SSH secrets, and MGRS self-approval', () => {
  const xssBlock = {
    type: 'Weather',
    location: '<script>alert(1)</script>',
    condition: '<img src=x onerror=alert(2)>',
    source_url: 'https://weather.example.org/ok',
    status: 'READY',
  };
  const xssRes = renderLifeAppleCloudBlock(xssBlock);
  assert.equal(xssRes.valid, true);
  assert.doesNotMatch(xssRes.html, /<script>|<img src=x onerror=/);
  assert.match(xssRes.html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);

  assert.equal(sanitizeLifeUrl('javascript:alert(1)'), '');
  assert.equal(sanitizeLifeUrl('data:text/html,<script>alert(1)</script>'), '');
  assert.equal(sanitizeLifeMediaUrl('data:image/png;base64,AAAA'), '');
  assert.equal(sanitizeLifeMediaUrl('/api/media/qr-1'), '/api/media/qr-1');

  const badUrlRes = renderLifeAppleCloudBlock({
    type: 'AffiliateDisclosure',
    partner_name: 'Test',
    official_url: 'javascript:alert(1)',
    non_commissioned_url: 'data:text/html,evil',
  });
  assert.equal(badUrlRes.valid, false);
  assert.ok(badUrlRes.diagnostics.some(d => d.startsWith('unsafe_url_forbidden:')));
  assert.doesNotMatch(badUrlRes.html, /javascript:|data:text\/html/);

  const secretRes = validateLifeAppleCloudBlock({
    type: 'EnvironmentSetup',
    setup_id: 'env-bad',
    environment_type: 'byo_server',
    status: 'WAIT_AUTH',
    ssh_private_key: '-----BEGIN OPENSSH PRIVATE KEY-----\nSECRET\n-----END OPENSSH PRIVATE KEY-----',
  });
  assert.equal(secretRes.valid, false);
  assert.ok(secretRes.diagnostics.includes('sensitive_field_forbidden'));

  const panRes = validateLifeAppleCloudBlock({
    type: 'PaymentHandoff',
    order_ref: 'ord-leak',
    merchant_name: 'Shop',
    currency: 'USD',
    cvv: '999',
  });
  assert.equal(panRes.valid, false);
  assert.ok(panRes.diagnostics.includes('sensitive_field_forbidden'));

  const selfApproveRes = validateLifeAppleCloudBlock({
    type: 'TransactionApproval',
    approval_id: 'a1',
    order_ref: 'ord-1',
    merchant_name: 'Shop',
    model_approved: true,
  });
  assert.equal(selfApproveRes.valid, false);
  assert.ok(selfApproveRes.diagnostics.includes('mgrs_e3_g12_self_approval_forbidden'));

  const badAction = buildLifeAppleCloudActionPayload('request_transaction_approval', SAMPLE_BLOCKS.TransactionApproval, {
    auto_approve: true,
  });
  assert.equal(badAction.valid, false);
  assert.equal(badAction.error, 'mgrs_e3_g12_self_approval_forbidden');
});

test('fails closed on WAIT_* states without fabricating data and supports markup extraction + map compat', () => {
  const waitWeather = renderLifeAppleCloudBlock({
    type: 'Weather',
    location: 'Tokyo',
    temp_c: 25,
    auth_state: 'WAIT_AUTH',
  }, { lang: 'en' });
  assert.equal(waitWeather.valid, true);
  assert.equal(waitWeather.actions_enabled, false);
  assert.match(waitWeather.html, /data-wait-state="WAIT_AUTH"/);
  assert.doesNotMatch(waitWeather.html, /25°C/);

  const waitApple = renderLifeAppleCloudBlock({
    type: 'AuthenticationHandoff',
    provider: 'apple',
    auth_kind: 'apple_id',
    auth_state: 'WAIT_APPLE_DEVELOPER_PROGRAM',
  }, { lang: 'en' });
  assert.equal(waitApple.valid, true);
  assert.equal(waitApple.actions_enabled, false);
  assert.match(waitApple.html, /WAIT_APPLE_DEVELOPER_PROGRAM/);

  const markupRendered = renderLifeAppleCloudBlock({
    raw_markup: '<PlacePicker title="Pick Stop" query="Train Station" auth_state="WAIT_AUTH" />',
  });
  assert.equal(markupRendered.valid, true);
  assert.match(markupRendered.html, /data-lac-tag="PlacePicker"/);
  assert.match(markupRendered.html, /WAIT_AUTH/);

  const compat = renderMapCompatBlock({
    type: 'PlaceCard',
    routed_provider: 'tencent_maps',
    auth_state: 'READY',
    destination: 'West Lake',
    name: 'West Lake Scenic Area',
    address: 'Hangzhou',
  });
  assert.equal(compat.compat_tag, 'PlaceCard');
  assert.match(compat.html, /data-template="map_route"/);
  assert.match(compat.html, /West Lake Scenic Area/);
});

test('life-apple-cloud.css supports light, dark, oled themes and mobile breakpoint', () => {
  const cssPath = resolve(new URL('../web/shared/genui/templates/life-apple-cloud.css', import.meta.url).pathname);
  const css = readFileSync(cssPath, 'utf8');
  assert.match(css, /\.gu-lac-card/);
  assert.match(css, /\[data-theme="dark"\]/);
  assert.match(css, /\[data-theme="oled"\]/);
  assert.match(css, /@media\s*\(max-width:\s*520px\)/);
  assert.doesNotMatch(css, /yongen\.com|jeon\.com/);
});
