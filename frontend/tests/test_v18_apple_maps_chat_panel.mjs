import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  APPLE_MAPS_PROVIDER,
  classifyRegionFromText,
  extractAppleMapPlaceQuery,
  buildAppleMapCardData,
  renderAppleMapRightPanelHTML,
} from '../web/shared/genui/templates/apple-maps-client.js';
import {
  MAP_ROUTE_TEMPLATE_ID,
  renderMapRouteBlock,
} from '../web/shared/genui/templates/map-route.js';
import {
  mapToolResultToTemplate,
  renderToolTemplate,
  toPlainText,
} from '../web/shared/genui/templates/index.js';
import guRendererFeature from '../web/features/gu_renderer/feature.js';
import { chatToolTemplates } from '../web/features/target_role/feature.js';
import { CATALOG_VERSION } from '../web/shared/genui/catalog.js';
import { compileBlock } from '../web/shared/genui/blocks.js';
import { signCommercePayload } from '../web/shared/genui/templates/commerce-payment.js';

function createMockDom({ winExtras = {} } = {}) {
  function matchesSelector(el, selector) {
    if (!el || el.nodeType !== 1) return false;
    const parts = selector.split(',').map(s => s.trim()).filter(Boolean);
    for (const part of parts) {
      if (singleMatch(el, part)) return true;
    }
    return false;
  }

  function singleMatch(el, sel) {
    if (sel.includes('[')) {
      const m = sel.match(/^([.*a-zA-Z0-9_-]*)\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\](?::not\(\[([a-zA-Z0-9_-]+)\]\))?$/);
      if (m) {
        const [, prefix, attr, val, notAttr] = m;
        if (prefix && prefix.startsWith('.') && !el.classList.contains(prefix.slice(1))) return false;
        if (prefix && !prefix.startsWith('.') && prefix !== '*' && el.tagName !== prefix.toUpperCase()) return false;
        const actual = el.getAttribute(attr);
        if (actual === null || actual === undefined) return false;
        if (val !== undefined && actual !== val) return false;
        if (notAttr && el.getAttribute(notAttr) !== null) return false;
        return true;
      }
    }
    if (sel.startsWith('.')) return el.classList.contains(sel.slice(1));
    return el.tagName === sel.toUpperCase();
  }

  function attrToDatasetKey(attr) {
    return attr.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
  }

  class MockElement {
    constructor(tag, attrs = {}, children = []) {
      this.nodeType = 1;
      this.tagName = tag.toUpperCase();
      this.attrs = new Map();
      this.children = [];
      this.parentNode = null;
      this.listeners = new Map();
      this.style = {};
      this.hidden = false;
      this.src = '';
      this.href = '';
      this.textContent = '';
      this.isConnected = true;
      this.ownerDocument = null;
      const self = this;
      this.dataset = new Proxy({}, {
        get(_t, prop) {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, ch => '-' + ch.toLowerCase());
          return self.attrs.has(attr) ? self.attrs.get(attr) : undefined;
        },
        set(_t, prop, value) {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, ch => '-' + ch.toLowerCase());
          self.attrs.set(attr, String(value));
          return true;
        },
        deleteProperty(_t, prop) {
          const attr = 'data-' + String(prop).replace(/[A-Z]/g, ch => '-' + ch.toLowerCase());
          self.attrs.delete(attr);
          return true;
        },
      });
      this.classList = {
        add: (...names) => {
          const cur = new Set((this.attrs.get('class') || '').split(/\s+/).filter(Boolean));
          for (const n of names) cur.add(n);
          this.attrs.set('class', [...cur].join(' '));
        },
        remove: (...names) => {
          const cur = new Set((this.attrs.get('class') || '').split(/\s+/).filter(Boolean));
          for (const n of names) cur.delete(n);
          this.attrs.set('class', [...cur].join(' '));
        },
        contains: name => (this.attrs.get('class') || '').split(/\s+/).filter(Boolean).includes(name),
      };
      for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v);
      for (const ch of children) this.append(ch);
    }

    setAttribute(k, v) {
      const str = String(v);
      this.attrs.set(k, str);
      if (k === 'hidden') this.hidden = true;
      if (k === 'src') this.src = str;
      if (k === 'href') this.href = str;
      if (k.startsWith('data-')) attrToDatasetKey(k);
    }

    getAttribute(k) {
      if (k === 'hidden') return this.hidden ? '' : null;
      if (k === 'src') return this.src || (this.attrs.has('src') ? this.attrs.get('src') : null);
      if (k === 'href') return this.href || (this.attrs.has('href') ? this.attrs.get('href') : null);
      return this.attrs.has(k) ? this.attrs.get(k) : null;
    }

    removeAttribute(k) {
      this.attrs.delete(k);
      if (k === 'hidden') this.hidden = false;
    }

    append(...nodes) {
      for (const node of nodes) {
        if (!node) continue;
        node.parentNode = this;
        node.ownerDocument = this.ownerDocument;
        this.children.push(node);
      }
    }

    remove() {
      if (this.parentNode) {
        this.parentNode.children = this.parentNode.children.filter(c => c !== this);
        this.parentNode = null;
      }
    }

    closest(selector) {
      let cur = this;
      while (cur) {
        if (matchesSelector(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }

    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }

    querySelectorAll(selector) {
      const out = [];
      const walk = node => {
        for (const ch of node.children) {
          if (matchesSelector(ch, selector)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    }

    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }

    removeEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      this.listeners.set(type, list.filter(f => f !== fn));
    }

    dispatchEvent(ev) {
      const event = {
        ...ev,
        target: ev?.target || this,
        preventDefault() {},
        stopPropagation() {},
      };
      let cur = this;
      while (cur) {
        for (const fn of cur.listeners.get(event.type) || []) {
          fn(event);
        }
        cur = event.bubbles ? cur.parentNode : null;
      }
      return true;
    }
  }

  const win = {
    requestAnimationFrame: null,
    cancelAnimationFrame: () => {},
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    ...winExtras,
  };
  const doc = {
    defaultView: win,
    documentElement: { lang: 'zh-CN', dataset: { theme: 'light' } },
    createElement: tag => {
      const el = new MockElement(tag);
      el.ownerDocument = doc;
      return el;
    },
    addEventListener() {},
    removeEventListener() {},
  };
  return { MockElement, doc, win };
}

test('extractAppleMapPlaceQuery handles CN mainland, overseas, English, and rejects non-location prompts', () => {
  assert.deepEqual(extractAppleMapPlaceQuery('北京国贸在哪里，帮我在地图上标出来'), {
    query: '北京国贸',
    regionHint: 'cn_mainland',
  });
  assert.deepEqual(extractAppleMapPlaceQuery('东京塔在哪里，帮我在地图上显示'), {
    query: '东京塔',
    regionHint: 'overseas',
  });
  assert.deepEqual(extractAppleMapPlaceQuery('查看上海陆家嘴地图'), {
    query: '上海陆家嘴',
    regionHint: 'cn_mainland',
  });
  assert.deepEqual(extractAppleMapPlaceQuery('Where is Tokyo Tower'), {
    query: 'Tokyo Tower',
    regionHint: 'overseas',
  });
  assert.deepEqual(extractAppleMapPlaceQuery('Show London Bridge on map'), {
    query: 'London Bridge',
    regionHint: 'overseas',
  });
  assert.equal(classifyRegionFromText('香港中环'), 'overseas');
  assert.equal(classifyRegionFromText('杭州西湖'), 'cn_mainland');

  // Non-location prompts must return null
  for (const neg of [
    '帮我写一个 Python 快速排序算法',
    '北京今天天气怎么样',
    '帮我买一双耐克跑鞋',
    '你好，早上好',
    'Where is the bug in main.js',
    'What is the weather in Tokyo?',
    '```js\nconsole.log("hi")\n```',
  ]) {
    assert.equal(extractAppleMapPlaceQuery(neg), null, `Expected null for: ${neg}`);
  }
});

test('renderMapRouteBlock and mappers support apple_maps native_mapkit and stay fail-closed on WAIT_AUTH', () => {
  const card = buildAppleMapCardData('北京国贸', { regionHint: 'cn_mainland', result_id: 'apple-map-gm' });
  assert.equal(card.routed_provider, APPLE_MAPS_PROVIDER);
  assert.equal(card.auth_state, 'READY_DIRECT_URL');
  assert.equal(card.render_mode, 'native_mapkit');
  assert.equal(card.destination_region, 'cn_mainland');
  assert.ok(card.map_url.startsWith('https://maps.apple.com/?q='));

  const mapped = mapToolResultToTemplate('apple_maps', card);
  assert.equal(mapped.template, MAP_ROUTE_TEMPLATE_ID);
  assert.equal(mapped.title, 'Apple 地图 · 北京国贸');
  assert.equal(mapped.data.routed_provider, 'apple_maps');
  assert.equal(mapped.data.render_mode, 'native_mapkit');

  const html = renderToolTemplate(mapped);
  assert.ok(html.includes('data-template="map_route"'));
  assert.ok(html.includes('data-map-provider="apple_maps"'));
  assert.ok(html.includes('data-map-render-mode="native_mapkit"'));
  assert.ok(html.includes('class="gu-map-preview-trigger"'));
  assert.ok(html.includes('data-map-open-panel="true"'));
  assert.ok(html.includes('data-map-panel-id="apple-map-gm"'));
  assert.ok(html.includes('data-map-query="北京国贸"'));
  assert.ok(html.includes('data-map-place-meta="true"'));
  assert.ok(html.includes('在右栏查看地图'));
  assert.ok(html.includes('data-map-deep-link="true"'));
  assert.ok(html.includes('https://maps.apple.com/?q='));
  assert.equal(html.includes('data-map-open-browser'), false);

  const plain = toPlainText(mapped);
  assert.ok(plain.includes('Apple 地图原生视图 · 中国大陆'));
  assert.ok(plain.includes('北京国贸'));
  assert.doesNotMatch(plain, /READY_DIRECT_URL|cn_mainland|apple-map-gm|routing_reason/);
  assert.doesNotMatch(html.replace(/<[^>]*>/g, ''), /READY_DIRECT_URL|cn_mainland|路由依据|apple-map-gm/);

  // Fail closed on WAIT_AUTH
  const waitHtml = renderMapRouteBlock({
    routed_provider: 'apple_maps',
    auth_state: 'WAIT_AUTH',
    status: 'WAIT_AUTH',
    destination: '<script>alert(1)</script>东京塔',
    items: [{ id: 'fake', name: 'FAKE_POI' }],
  });
  assert.ok(waitHtml.includes('data-map-auth-state="WAIT_AUTH"'));
  assert.equal(waitHtml.includes('data-map-viewport'), false);
  assert.equal(waitHtml.includes('FAKE_POI'), false);
  assert.equal(waitHtml.includes('<script>'), false);
});

test('gu_renderer hydrates Apple Maps native snapshot, updates metadata, and opens right panel without external jump', async () => {
  const snapRequests = [];
  const openPanelCalls = [];
  const { MockElement, doc, win } = createMockDom({
    winExtras: {
      __mimiHost: {
        appleMapsSnapshot: async req => {
          snapRequests.push(req);
          if (req.query === 'UNAVAILABLE_PLACE') {
            return { ok: false, error: 'geocode_failed' };
          }
          return {
            ok: true,
            image_data_url: 'data:image/png;base64,QUJDREVGRw==',
            lat: 39.9087,
            lng: 116.4585,
            name: '中国国际贸易中心',
            address: '北京市朝阳区建国门外大街1号',
            country_code: 'CN',
            region: 'cn_mainland',
            map_url: 'https://maps.apple.com/?q=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8',
          };
        },
      },
      ui26: {
        openMapPanel: payload => openPanelCalls.push(payload),
      },
    },
  });

  const buildAppleCardNode = (query, panelId) => {
    const titleEl = new MockElement('strong', { class: 'gu-tpl-title' });
    titleEl.textContent = query;
    const regionChip = new MockElement('span', { class: 'gu-tpl-pill', 'data-map-region-label': 'true' });
    regionChip.textContent = '境外';
    const img = new MockElement('img', { class: 'gu-map-preview-img', hidden: '' });
    const triggerBtn = new MockElement('button', {
      type: 'button',
      class: 'gu-map-preview-trigger',
      'data-map-open-panel': 'true',
      'data-map-panel-id': panelId,
      'data-map-query': query,
    }, [img]);
    const placeMeta = new MockElement('div', { class: 'gu-tpl-row-sub', 'data-map-place-meta': 'true', hidden: '' });
    const statusEl = new MockElement('div', { class: 'gu-map-viewport-status', 'data-map-viewport-status': 'true' });
    const openPanelBtn = new MockElement('button', {
      type: 'button',
      class: 'gu-tpl-btn',
      'data-map-open-panel': 'true',
      'data-map-panel-id': panelId,
      'data-map-query': query,
    });
    const deepLink = new MockElement('a', {
      href: 'https://maps.apple.com/?q=' + encodeURIComponent(query),
      'data-map-deep-link': 'true',
    });
    const actions = new MockElement('div', { class: 'gu-map-viewport-actions' }, [openPanelBtn, deepLink]);
    const viewport = new MockElement('div', {
      class: 'gu-map-viewport',
      'data-map-viewport': 'true',
      'data-map-preview-url': 'https://maps.apple.com/?q=' + encodeURIComponent(query),
      'data-map-provider': 'apple_maps',
      'data-map-render-mode': 'native_mapkit',
      'data-map-panel-id': panelId,
      'data-map-query': query,
      'data-map-state': 'loading',
    }, [triggerBtn, placeMeta, statusEl, actions]);
    const card = new MockElement('article', {
      class: 'gu-tool-card gu-map-card',
      'data-template': 'map_route',
      'data-map-provider': 'apple_maps',
      'data-map-render-mode': 'native_mapkit',
      'data-map-panel-id': panelId,
      'data-map-query': query,
      'data-session-id': 'sess-apple-1',
    }, [titleEl, regionChip, viewport]);
    return { card, viewport, img, statusEl, placeMeta, titleEl, regionChip, triggerBtn, openPanelBtn };
  };

  const live = buildAppleCardNode('北京国贸', 'panel-gm');
  const fail = buildAppleCardNode('UNAVAILABLE_PLACE', 'panel-fail');

  const root = new MockElement('div', {}, [live.card, fail.card]);
  root.ownerDocument = doc;
  const assignOwner = el => {
    el.ownerDocument = doc;
    for (const ch of el.children) assignOwner(ch);
  };
  assignOwner(root);

  const httpCalls = [];
  const emitted = [];
  const protoValues = { THREADS: {}, guHTML: () => '', guSrcHTML: () => '', guPlainText: () => '' };
  const ctx = {
    root,
    genuiFlags: {},
    http: async (url, options) => {
      httpCalls.push({ url, options });
      return { records: [] };
    },
    ui: { toast() {} },
    prototype: {
      get: k => protoValues[k],
      set: (k, v) => { protoValues[k] = v; },
      call: (k, ...args) => protoValues[k]?.(...args),
    },
    on: () => () => {},
    emit: (name, detail) => emitted.push({ name, detail }),
  };

  const unmount = guRendererFeature.mount(ctx);
  try {
    await new Promise(resolve => setImmediate(resolve));
    await new Promise(resolve => setImmediate(resolve));

    // Must use native appleMapsSnapshot, never browser_runtime/map-preview
    assert.equal(httpCalls.filter(c => c.url.includes('map-preview')).length, 0);
    assert.equal(snapRequests.length, 2);
    assert.equal(snapRequests[0].query, '北京国贸');
    assert.equal(snapRequests[0].spanMeters, 1400);
    assert.equal(snapRequests[0].mapType, 'standard');

    assert.equal(live.viewport.dataset.mapState, 'live');
    assert.equal(live.viewport.dataset.mapHydrated, 'true');
    assert.equal(live.img.src, 'data:image/png;base64,QUJDREVGRw==');
    assert.equal(live.img.hidden, false);
    assert.equal(live.statusEl.hidden, true);
    assert.equal(live.card.dataset.mapCountryCode, 'CN');
    assert.equal(live.card.dataset.mapRegion, 'cn_mainland');
    assert.equal(live.viewport.dataset.mapLat, '39.9087');
    assert.equal(live.viewport.dataset.mapLng, '116.4585');
    assert.equal(live.viewport.dataset.mapName, '中国国际贸易中心');
    assert.equal(live.titleEl.textContent, '中国国际贸易中心');
    assert.equal(live.regionChip.textContent, '中国大陆');
    assert.ok(live.placeMeta.textContent.includes('北京市朝阳区建国门外大街1号'));
    assert.equal(live.placeMeta.hidden, false);

    // Failed snapshot stays fail-closed (unavailable, no fake image)
    assert.equal(fail.viewport.dataset.mapState, 'unavailable');
    assert.equal(fail.viewport.dataset.mapHydrated, 'true');
    assert.equal(fail.img.hidden, true);
    assert.equal(fail.statusEl.hidden, false);

    // Clicking map image trigger OR right-panel button opens right panel and never triggers external browser receipt
    live.triggerBtn.dispatchEvent({ type: 'click', target: live.triggerBtn, bubbles: true });
    assert.equal(openPanelCalls.length, 1);
    assert.equal(openPanelCalls[0].id, 'panel-gm');
    assert.equal(openPanelCalls[0].query, '北京国贸');
    assert.equal(openPanelCalls[0].name, '中国国际贸易中心');
    assert.equal(openPanelCalls[0].lat, 39.9087);
    assert.equal(openPanelCalls[0].lng, 116.4585);
    assert.equal(openPanelCalls[0].image_data_url, 'data:image/png;base64,QUJDREVGRw==');
    assert.equal(openPanelCalls[0].session_id, 'sess-apple-1');

    const panelEvt = emitted.find(ev => ev.name === 'mimi:map-open-panel');
    assert.ok(panelEvt);
    assert.equal(emitted.some(ev => ev.name === 'browser:action-receipt'), false);

    live.openPanelBtn.dispatchEvent({ type: 'click', target: live.openPanelBtn, bubbles: true });
    assert.equal(openPanelCalls.length, 2);
  } finally {
    unmount();
  }
});

test('renderAppleMapRightPanelHTML renders interactive zoom/pan/mapType controls and safe Apple Maps link', () => {
  const htmlZh = renderAppleMapRightPanelHTML({
    id: 'panel-tokyo',
    query: '东京塔',
    name: 'Tokyo Tower',
    address: '4-2-8 Shibakoen, Minato-ku, Tokyo',
    country_code: 'JP',
    region: 'overseas',
    lat: 35.65858,
    lng: 139.74543,
    spanMeters: 1400,
    mapType: 'hybrid',
    image_data_url: 'data:image/png;base64,QUJD',
    map_url: 'https://maps.apple.com/?q=Tokyo+Tower',
    loading: false,
  }, { lang: 'zh' });

  assert.ok(htmlZh.includes('data-apple-map-panel="true"'));
  assert.match(htmlZh, /class="gu-map-panel-title">Tokyo Tower</);
  assert.ok(htmlZh.includes('Apple 地图原生视图 · 境外'));
  assert.ok(htmlZh.includes('class="gu-map-panel-stage"'));
  assert.ok(htmlZh.includes('class="gu-map-panel-img"'));
  assert.ok(htmlZh.includes('src="data:image/png;base64,QUJD"'));
  assert.ok(htmlZh.includes('class="gu-map-panel-meta"'));
  assert.ok(htmlZh.includes('35.65858, 139.74543'));
  assert.ok(htmlZh.includes('1.4 km'));
  assert.ok(htmlZh.includes('data-apple-map-zoom="in"'));
  assert.ok(htmlZh.includes('data-apple-map-zoom="out"'));
  assert.ok(htmlZh.includes('data-apple-map-pan="n"'));
  assert.ok(htmlZh.includes('data-apple-map-pan="s"'));
  assert.ok(htmlZh.includes('data-apple-map-pan="w"'));
  assert.ok(htmlZh.includes('data-apple-map-pan="e"'));
  assert.ok(htmlZh.includes('data-apple-map-pan="reset"'));
  assert.ok(htmlZh.includes('data-apple-map-type="standard" aria-pressed="false"'));
  assert.ok(htmlZh.includes('data-apple-map-type="hybrid" aria-pressed="true"'));
  assert.ok(htmlZh.includes('data-apple-map-type="satellite" aria-pressed="false"'));
  assert.ok(htmlZh.includes('href="https://maps.apple.com/?q=Tokyo+Tower"'));
  assert.ok(htmlZh.includes('在 Apple 地图中打开'));

  // XSS & unsafe external URL rejection
  const htmlHostile = renderAppleMapRightPanelHTML({
    id: 'xss',
    name: '<script>alert(1)</script>',
    map_url: 'https://evil.example.com/?q=x',
    image_data_url: 'javascript:alert(1)',
  }, { lang: 'en' });
  assert.equal(htmlHostile.includes('<script>'), false);
  assert.ok(htmlHostile.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.equal(htmlHostile.includes('evil.example.com'), false);
  assert.equal(htmlHostile.includes('javascript:'), false);
  assert.ok(htmlHostile.includes('Open in Apple Maps'));
});

test('map cards localize the provider and render only supplied transit leg details', () => {
  const mapped = mapToolResultToTemplate('amap', {
    auth_state: 'READY', origin: '西直门', destination: '东单', destination_region: 'cn_mainland',
    result_id: 'map-internal-01', routing_reason: 'cn_mainland_transit_policy',
    route: { steps: [
      { mode: 'subway', line_name: '地铁 2 号线', boarding_stop: '西直门', alighting_stop: '建国门', stop_count: 8, duration_s: 720 },
      { vehicle_type: 'subway', transit_line: '地铁 1 号线', boarding_stop: '建国门', alighting_stop: '东单', stop_count: 1, duration_s: 180 },
    ] },
  });
  const html = renderToolTemplate(mapped);
  assert.match(html, /高德地图 · 公交地铁/);
  assert.match(html, /地铁 2 号线/);
  assert.match(html, /西直门 → 建国门 · 8 站 · 12 分钟/);
  assert.match(html, /data-map-transfer="true">换乘/);
  assert.doesNotMatch(html, /map-internal-01|cn_mainland_transit_policy/);
  const english = toPlainText(mapped, { lang: 'en' });
  assert.match(english, /Amap · Public transit/);
  assert.match(english, /1 stop · 3 min · Transfer/);
  const google = renderMapRouteBlock({ provider: 'google_maps', auth_state: 'READY', destination_region: 'overseas' });
  assert.match(google.replace(/<[^>]*>/g, ''), /Google Maps境外/);
});

test('chat uses matched map tool results before structured fallback and ignores prose', () => {
  const user = { role: 'user', session_id: 's1', content: '帮我在 Apple 地图上标出北京国贸' };
  const assistant = { role: 'assistant', session_id: 's1', presentation_key: 'm1', content: 'Here is the map.' };
  assert.deepEqual(chatToolTemplates(assistant, [user, assistant]), []);
  const desk = { ...assistant, map_route: buildAppleMapCardData('北京国贸') };
  assert.equal(chatToolTemplates(desk, [user, desk])[0].data.routed_provider, 'apple_maps');
  const called = { ...desk, tool_calls: [{ id: 'r1', function: { name: 'map_route' } }] };
  const result = { role: 'tool', session_id: 's1', tool_call_id: 'r1', content: JSON.stringify({ data: {
    routed_provider: 'tencent_maps', auth_state: 'WAIT_AUTH', destination: '北京国贸',
  } }) };
  const cards = chatToolTemplates(called, [user, called, result]);
  assert.equal(cards.length, 1);
  assert.equal(cards[0].data.routed_provider, 'tencent_maps');
  assert.equal(cards[0].data.auth_state, 'WAIT_AUTH');
  assert.equal(chatToolTemplates(called, [user, called, { ...result, session_id: 'other' }])[0].data.routed_provider, 'apple_maps');
});

test('right-panel loading status overlays an existing map image', () => {
  const css = readFileSync(new URL('../web/styles/mimi-rebuild.css', import.meta.url), 'utf8');
  assert.match(css, /\.gu-map-panel-stage\s*\{[^}]*position:\s*relative/);
  assert.match(css, /\.gu-map-panel-status\s*\{[^}]*position:\s*absolute;\s*inset:\s*auto 12px 12px 12px;/);
  const html = renderAppleMapRightPanelHTML({
    name: '北京国贸', region: 'cn_mainland', loading: true, image_data_url: 'data:image/png;base64,QUJD',
  });
  assert.match(html, /<img[^>]+src="data:image\/png;base64,QUJD"><div class="gu-map-panel-status"[^>]*role="status">正在更新 Apple 地图视图\.\.\.<\/div>/);
});

test('delegates Life action intents and gates signed actions on authenticated Core readback', async () => {
  const { MockElement, doc } = createMockDom({ winExtras: {
    CustomEvent: class {
      constructor(type, options) { Object.assign(this, { type, ...options }); }
    },
  } });
  const wrap = (tag, action, extra = {}) => {
    const button = new MockElement('button', {
      'data-lac-tag': tag, 'data-lac-action': action, 'data-item-id': 'item-1',
    }, [new MockElement('span')]);
    const card = new MockElement('section', { class: 'gu-lac-card', 'data-lac-tag': tag, 'data-order-ref': 'order-1' }, [button]);
    const group = new MockElement('div', { 'data-lac-valid': 'true' }, [card]);
    const scope = new MockElement('div', { 'data-lac-actions-enabled': 'true', 'data-lac-block-id': 'ui_0', ...extra }, [group]);
    return { button, scope };
  };
  const { button: ordinary, scope: ordinaryScope } = wrap('ProductCarousel', 'select_product');
  const { button: payment, scope: paymentScope } = wrap('PaymentHandoff', 'reconcile_payment', { 'data-gu-block': 'pay' });
  const row = new MockElement('div', { 'data-session-id': 'life', 'data-message-id': 'm1' }, [ordinaryScope, paymentScope]);
  const root = new MockElement('main', {}, [row]);
  root.ownerDocument = doc;
  const payload = { type: 'PaymentHandoff', order_ref: 'order-1', merchant_name: 'Shop', currency: 'CNY' };
  const key = 'test-only-life-core-key';
  const { host_signature } = signCommercePayload(payload, key);
  const raw = `<PaymentHandoff order_ref="order-1" merchant_name="Shop" currency="CNY" host_signature="${host_signature}" />\n`;
  const message = { role: 'assistant', session_id: 'life', message_id: 'm1', run_id: 'r1', native_identity: 'verified', presentation_key: 'p1', content: '```mimi-ui\n' + raw + '```' };
  const block = compileBlock({
    raw_markup: raw, closed: true, status: 'complete', block_id: 'ui_0', state_revision: 0, catalog_version: CATALOG_VERSION,
  }, undefined, { secretKey: key });
  assert.equal(block.life_host_attested, true);
  let finishReadback;
  const response = new Promise(resolve => { finishReadback = resolve; });
  const proto = { THREADS: { life: [message] } };
  const events = [];
  const listeners = new Map();
  root.addEventListener('mimi:lac-action', event => events.push(event.detail));
  const unmount = guRendererFeature.mount({
    root, ui: { toast() {} }, http: () => response, emit() {},
    prototype: { get: key => proto[key], set: (key, value) => { proto[key] = value; }, call: (key, ...args) => proto[key]?.(...args) },
    on: (name, callback) => {
      listeners.set(name, [...(listeners.get(name) || []), callback]);
      return () => {};
    },
  });
  try {
    ordinary.children[0].dispatchEvent({ type: 'click', bubbles: true });
    payment.dispatchEvent({ type: 'click', bubbles: true });
    assert.deepEqual(events.map(detail => detail.action), ['select_product']);
    assert.equal(events[0].item_id, 'item-1');
    finishReadback({ records: [{ ...message, final_received: true, terminal: 'completed', blocks: [block] }] });
    await new Promise(resolve => setImmediate(resolve));
    assert.match(proto.guHTML(message), /data-lac-action="reconcile_payment"/);
    payment.dispatchEvent({ type: 'click', bubbles: true });
    assert.deepEqual(events.map(detail => detail.action), ['select_product', 'reconcile_payment']);
    assert.equal(events[1].requires_user_takeover, true);
    assert.equal(events[1].reconcile_only, true);
    assert.equal(events[1].order_ref, 'order-1');
    assert.equal(events[1].session_id, 'life');
    assert.equal(events[1].message_id, 'm1');
    for (const callback of listeners.get('auth:stale')) callback();
    payment.dispatchEvent({ type: 'click', bubbles: true });
    assert.equal(events.length, 2);
  } finally {
    unmount();
  }
});
