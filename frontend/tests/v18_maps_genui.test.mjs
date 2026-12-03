import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MAP_ROUTE_TEMPLATE_ID,
  renderMapRouteBlock,
  projectMapRoutePlainText,
} from '../web/shared/genui/templates/map-route.js';
import {
  mapToolResultToTemplate,
  renderToolTemplate,
  toPlainText,
} from '../web/shared/genui/templates/index.js';

test('V18 Map GenUI: tencent_maps READY renders badge, routing_reason, POI selection & safe map.qq.com link', () => {
  const payload = {
    result_id: 'map-cn-101',
    routed_provider: 'tencent_maps',
    routing_reason: 'cn_mainland_destination_match',
    destination_region: 'cn_mainland',
    auth_state: 'READY',
    status: 'READY',
    origin: '北京西站',
    destination: '北京国贸',
    deep_link: 'https://map.qq.com/?type=search&word=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8',
    items: [
      {
        id: 'poi-1',
        name: '中国国际贸易中心',
        address: '北京市朝阳区建国门外大街1号',
        category: '商务楼宇',
        lat: 39.9087,
        lng: 116.4585,
        distance_m: 120,
        map_url: 'https://map.qq.com/?type=marker&coord=39.9087,116.4585',
      },
    ],
    route: {
      origin: '北京西站',
      destination: '北京国贸',
      distance_m: 12300,
      duration_s: 1500,
      summary: 'DRIVING',
      steps: [
        { instruction: '沿莲花池东路向东行驶', distance_m: 2500, duration_s: 300 },
      ],
    },
  };

  const html = renderMapRouteBlock(payload, { selectedId: 'poi-1' });
  assert.equal(MAP_ROUTE_TEMPLATE_ID, 'map_route');
  assert.ok(html.includes('data-template="map_route"'));
  assert.ok(html.includes('data-map-provider="tencent_maps"'));
  assert.ok(html.includes('腾讯地图'));
  assert.ok(html.includes('cn_mainland_destination_match'));
  assert.ok(html.includes('北京西站'));
  assert.ok(html.includes('北京国贸'));
  assert.ok(html.includes('data-map-select="poi-1"'));
  assert.ok(html.includes('aria-pressed="true"'));
  assert.ok(html.includes('data-map-select="route-step-1"'));
  assert.ok(html.includes('https://map.qq.com/?type=search'));
  assert.equal(html.includes('<script'), false);

  const plain = projectMapRoutePlainText(payload);
  assert.ok(plain.includes('[腾讯地图] READY (cn_mainland)'));
  assert.ok(plain.includes('北京西站 -> 北京国贸'));
  assert.ok(plain.includes('中国国际贸易中心'));
  assert.ok(plain.includes('12.3 km'));
  assert.ok(plain.includes('https://map.qq.com/?type=search'));
});

test('V18 Map GenUI: google_maps READY renders badge, route steps & safe google.com/maps link', () => {
  const payload = {
    result_id: 'map-gl-202',
    routed_provider: 'google_maps',
    routing_reason: 'overseas_destination_match',
    destination_region: 'overseas',
    auth_state: 'READY',
    status: 'READY',
    origin: 'Paddington Station',
    destination: 'London Heathrow',
    deep_link: 'https://www.google.com/maps/dir/?api=1&origin=Paddington&destination=London+Heathrow',
    items: [],
    route: {
      origin: 'Paddington Station',
      destination: 'London Heathrow',
      distance_m: 24500,
      duration_s: 1800,
      summary: 'M4',
      steps: [
        { instruction: 'Head west on A40', distance_m: 1200, duration_s: 90 },
      ],
    },
  };

  const html = renderMapRouteBlock(payload, { lang: 'en' });
  assert.ok(html.includes('data-map-provider="google_maps"'));
  assert.ok(html.includes('Google Maps'));
  assert.ok(html.includes('overseas_destination_match'));
  assert.ok(html.includes('Paddington Station'));
  assert.ok(html.includes('London Heathrow'));
  assert.ok(html.includes('Head west on A40'));
  assert.ok(html.includes('https://www.google.com/maps/dir/'));
  assert.equal(html.includes('<script'), false);

  const plain = projectMapRoutePlainText(payload, { lang: 'en' });
  assert.ok(plain.includes('[Google Maps] READY (overseas)'));
  assert.ok(plain.includes('Head west on A40'));
  assert.ok(plain.includes('24.5 km'));
});

test('V18 Map GenUI: WAIT_AUTH is fail-closed (never shows fake POIs) and XSS/secrets are escaped', () => {
  const payload = {
    result_id: 'map-wait-303',
    routed_provider: 'tencent_maps',
    routing_reason: 'cn_mainland_destination_match',
    destination_region: 'cn_mainland',
    auth_state: 'WAIT_AUTH',
    status: 'WAIT_AUTH',
    destination: '<script>alert(1)</script>上海陆家嘴',
    origin: '<img src=x onerror=alert(1)>',
    error_code: 'MAP_API_KEY_MISSING',
    deep_link: 'javascript:alert(1)',
    // Even if hostile caller supplies items/route under WAIT_AUTH, renderer must suppress them!
    items: [{ id: 'fake-1', name: 'FABRICATED_POI', address: 'FAKE_ADDR' }],
    route: { distance_m: 999, duration_s: 60, steps: [{ instruction: 'FAKE_STEP' }] },
  };

  const html = renderMapRouteBlock(payload);
  assert.ok(html.includes('data-map-auth-state="WAIT_AUTH"'));
  assert.ok(html.includes('未授权 / 待配置地图 API Key'));
  assert.equal(html.includes('FABRICATED_POI'), false);
  assert.equal(html.includes('FAKE_STEP'), false);
  assert.equal(html.includes('<script>'), false);
  assert.ok(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.equal(html.includes('<img '), false);
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.equal(html.includes('javascript:'), false);

  // Secret query parameter stripping in deep_link
  const withSecretUrl = renderMapRouteBlock({
    routed_provider: 'google_maps',
    auth_state: 'WAIT_AUTH',
    destination: 'New York',
    deep_link: 'https://www.google.com/maps/search/?api=1&query=New+York&key=SECRET_SHOULD_STRIP',
  });
  assert.equal(withSecretUrl.includes('SECRET_SHOULD_STRIP'), false);
  assert.ok(withSecretUrl.includes('https://www.google.com/maps/search/?api=1&amp;query=New+York'));

  const plain = projectMapRoutePlainText(payload);
  assert.ok(plain.includes('未授权 / 待配置地图 API Key'));
  assert.equal(plain.includes('FABRICATED_POI'), false);
  assert.equal(plain.includes('FAKE_STEP'), false);
  assert.equal(plain.includes('javascript:'), false);
});

test('V18 Map GenUI pipeline: mapToolResultToTemplate -> renderToolTemplate -> toPlainText preserves READY & WAIT_AUTH', () => {
  const readyCnPayload = {
    result_id: 'map-cn-pipe-1',
    routed_provider: 'tencent_maps',
    routing_reason: 'cn_mainland_destination_match',
    destination_region: 'cn_mainland',
    auth_state: 'READY',
    status: 'READY',
    origin: '北京南站',
    destination: '北京国贸',
    deep_link: 'https://map.qq.com/?type=search&word=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8',
    items: [
      {
        id: 'poi-cn-1',
        name: '国贸大厦',
        address: '北京市朝阳区建国门外大街1号',
        category: '写字楼',
        lat: 39.9087,
        lng: 116.4585,
        distance_m: 180,
      },
    ],
  };

  const mappedCn = mapToolResultToTemplate('tencent_maps', readyCnPayload);
  assert.equal(mappedCn.template, 'map_route');
  assert.equal(mappedCn.data.routed_provider, 'tencent_maps');
  assert.equal(mappedCn.data.auth_state, 'READY');
  assert.equal(mappedCn.data.destination, '北京国贸');
  assert.equal(mappedCn.data.items.length, 1);
  assert.equal(mappedCn.data.items[0].name, '国贸大厦');

  const htmlCn = renderToolTemplate(mappedCn);
  assert.ok(htmlCn.includes('data-template="map_route"'));
  assert.ok(htmlCn.includes('data-map-provider="tencent_maps"'));
  assert.ok(htmlCn.includes('腾讯地图'));
  assert.ok(htmlCn.includes('国贸大厦'));
  assert.ok(htmlCn.includes('北京国贸'));

  const plainCn = toPlainText(mappedCn);
  assert.ok(plainCn.includes('北京国贸'));
  assert.ok(plainCn.includes('国贸大厦'));

  const readyGooglePayload = {
    result_id: 'map-gl-pipe-2',
    routed_provider: 'google_maps',
    routing_reason: 'overseas_destination_match',
    destination_region: 'overseas',
    auth_state: 'READY',
    status: 'READY',
    origin: 'Kings Cross',
    destination: 'Heathrow Terminal 5',
    deep_link: 'https://www.google.com/maps/dir/?api=1&origin=Kings+Cross&destination=Heathrow',
    items: [],
    route: {
      origin: 'Kings Cross',
      destination: 'Heathrow Terminal 5',
      distance_m: 31200,
      duration_s: 2400,
      summary: 'M4',
      steps: [
        { instruction: 'Merge onto A40 Westway', distance_m: 4500, duration_s: 360 },
      ],
    },
  };

  const mappedGoogle = mapToolResultToTemplate('map_route', {
    tool: 'google_maps',
    status: 'ok',
    data: readyGooglePayload,
  });
  assert.equal(mappedGoogle.data.routed_provider, 'google_maps');
  assert.equal(mappedGoogle.data.auth_state, 'READY');
  assert.equal(mappedGoogle.data.route.steps.length, 1);

  const htmlFromSerializedProps = renderToolTemplate(
    { template: 'map_route', data: JSON.stringify(readyGooglePayload) },
    { lang: 'en' },
  );
  assert.ok(htmlFromSerializedProps.includes('data-map-provider="google_maps"'));
  assert.ok(htmlFromSerializedProps.includes('Google Maps'));
  assert.ok(htmlFromSerializedProps.includes('Merge onto A40 Westway'));

  const waitAuthPayload = {
    result_id: 'map-wait-pipe-3',
    routed_provider: 'google_maps',
    routing_reason: 'overseas_destination_match',
    destination_region: 'overseas',
    auth_state: 'WAIT_AUTH',
    status: 'WAIT_AUTH',
    destination: 'Paris CDG',
    error_code: 'MAP_API_KEY_MISSING',
    items: [{ id: 'fake-poi', name: 'SHOULD_NOT_APPEAR' }],
    route: { steps: [{ instruction: 'SHOULD_NOT_APPEAR_STEP' }] },
  };
  const mappedWait = mapToolResultToTemplate('google_maps', waitAuthPayload);
  assert.equal(mappedWait.data.auth_state, 'WAIT_AUTH');
  const htmlWait = renderToolTemplate(mappedWait);
  assert.ok(htmlWait.includes('data-map-auth-state="WAIT_AUTH"'));
  assert.equal(htmlWait.includes('SHOULD_NOT_APPEAR'), false);
  assert.equal(htmlWait.includes('SHOULD_NOT_APPEAR_STEP'), false);
});
