import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MAP_ROUTE_TEMPLATE_ID,
  renderMapRouteBlock,
  projectMapRoutePlainText,
  sanitizeMapUrl,
} from '../web/shared/genui/templates/map-route.js';
import {
  mapToolResultToTemplate,
  renderToolTemplate,
  toPlainText,
} from '../web/shared/genui/templates/index.js';
import guRendererFeature from '../web/features/gu_renderer/feature.js';

function createMockDom() {
  const attrsToDatasetKey = attr =>
    attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  const datasetKeyToAttr = key =>
    'data-' + String(key).replace(/[A-Z]/g, c => `-${c.toLowerCase()}`);

  class MockElement {
    constructor(tagName, attrs = {}, children = []) {
      this.tagName = String(tagName).toUpperCase();
      this.nodeType = 1;
      this.attrs = new Map(Object.entries(attrs).map(([k, v]) => [k, String(v)]));
      this.children = [];
      this.parentNode = null;
      this.ownerDocument = doc;
      this.listeners = new Map();
      this.style = { cssText: '' };
      this._textContent = '';
      this.dataset = new Proxy(
        {},
        {
          get: (_, prop) => {
            if (typeof prop !== 'string') return undefined;
            return this.attrs.get(datasetKeyToAttr(prop));
          },
          set: (_, prop, value) => {
            if (typeof prop !== 'string') return false;
            this.attrs.set(datasetKeyToAttr(prop), String(value));
            return true;
          },
          deleteProperty: (_, prop) => {
            if (typeof prop !== 'string') return false;
            this.attrs.delete(datasetKeyToAttr(prop));
            return true;
          },
          has: (_, prop) =>
            typeof prop === 'string' && this.attrs.has(datasetKeyToAttr(prop)),
          ownKeys: () =>
            [...this.attrs.keys()]
              .filter(k => k.startsWith('data-'))
              .map(attrsToDatasetKey),
          getOwnPropertyDescriptor: (_, prop) => {
            if (typeof prop !== 'string') return undefined;
            const attr = datasetKeyToAttr(prop);
            if (!this.attrs.has(attr)) return undefined;
            return {
              enumerable: true,
              configurable: true,
              value: this.attrs.get(attr),
            };
          },
        },
      );
      for (const ch of children) this.append(ch);
    }

    get hidden() {
      return this.attrs.has('hidden');
    }
    set hidden(val) {
      if (val) this.attrs.set('hidden', '');
      else this.attrs.delete('hidden');
    }

    get className() {
      return this.attrs.get('class') || '';
    }
    set className(val) {
      this.attrs.set('class', String(val));
    }

    get src() {
      return this.attrs.get('src') || '';
    }
    set src(val) {
      this.attrs.set('src', String(val));
    }

    get textContent() {
      return this._textContent;
    }
    set textContent(val) {
      this._textContent = String(val ?? '');
    }

    get isConnected() {
      return true;
    }

    getAttribute(name) {
      return this.attrs.get(name) ?? null;
    }
    hasAttribute(name) {
      return this.attrs.has(name);
    }
    setAttribute(name, value) {
      this.attrs.set(name, String(value));
    }
    removeAttribute(name) {
      this.attrs.delete(name);
    }
    append(...nodes) {
      for (const n of nodes) {
        n.parentNode = this;
        this.children.push(n);
      }
    }
    insertBefore(newNode, refNode) {
      newNode.parentNode = this;
      const idx = this.children.indexOf(refNode);
      if (idx >= 0) this.children.splice(idx, 0, newNode);
      else this.children.push(newNode);
      return newNode;
    }
    remove() {
      if (!this.parentNode) return;
      const idx = this.parentNode.children.indexOf(this);
      if (idx >= 0) this.parentNode.children.splice(idx, 1);
      this.parentNode = null;
    }
    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }
    removeEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      this.listeners.set(
        type,
        list.filter(item => item !== fn),
      );
    }
    dispatchEvent(evt) {
      let cur = this;
      while (cur) {
        const list = cur.listeners.get(evt.type) || [];
        for (const fn of list) fn(evt);
        if (!evt.bubbles) break;
        cur = cur.parentNode;
      }
      return true;
    }

    matches(selector) {
      const parts = selector.split(/(?=[.#\[])/).filter(Boolean);
      for (const part of parts) {
        if (part.startsWith('.')) {
          const cls = part.slice(1);
          const classes = (this.attrs.get('class') || '').split(/\s+/).filter(Boolean);
          if (!classes.includes(cls)) return false;
        } else if (part.startsWith('[')) {
          const inner = part.slice(1, -1);
          const eq = inner.indexOf('=');
          if (eq >= 0) {
            const k = inner.slice(0, eq);
            const v = inner.slice(eq + 1).replace(/^["']|["']$/g, '');
            if (this.attrs.get(k) !== v) return false;
          } else if (!this.attrs.has(inner)) {
            return false;
          }
        } else if (this.tagName !== part.toUpperCase()) {
          return false;
        }
      }
      return true;
    }

    _matchesAny(selector) {
      const selectors = selector.split(',').map(s => s.trim()).filter(Boolean);
      return selectors.some(sel => {
        if (sel.includes(':not(')) {
          const m = sel.match(/^(.*):not\(\[([^\]]+)\]\)$/);
          if (m) {
            return this.matches(m[1]) && !this.attrs.has(m[2]);
          }
        }
        return this.matches(sel);
      });
    }

    closest(selector) {
      let cur = this;
      while (cur) {
        if (cur._matchesAny(selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }

    querySelectorAll(selector) {
      const out = [];
      const walk = node => {
        for (const ch of node.children) {
          if (ch._matchesAny(selector)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    }

    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }
  }

  const win = {
    requestAnimationFrame: null,
    cancelAnimationFrame: () => {},
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
  };
  const doc = {
    defaultView: win,
    documentElement: { lang: 'zh-CN' },
    createElement: tag => new MockElement(tag),
    addEventListener() {},
    removeEventListener() {},
  };
  return { MockElement, doc, win };
}

test('WP-1F Map GenUI: READY_DIRECT_URL renders .gu-map-card & .gu-map-viewport for Tencent & Google Maps', () => {
  const cnDirect = {
    result_id: 'map-cn-direct-1',
    routed_provider: 'tencent_maps',
    routing_reason: 'cn_mainland_destination_match',
    destination_region: 'cn_mainland',
    auth_state: 'READY_DIRECT_URL',
    status: 'READY',
    render_mode: 'direct_url',
    origin: '北京西站',
    destination: '北京国贸',
    map_url: 'https://map.qq.com/?type=route&from=%E5%8C%97%E4%BA%AC%E8%A5%BF%E7%AB%99&to=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8&key=STRIP_TC_KEY',
    embed_url: 'https://map.qq.com/?type=route&from=%E5%8C%97%E4%BA%AC%E8%A5%BF%E7%AB%99&to=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8',
    deep_link: 'https://map.qq.com/?type=route&from=%E5%8C%97%E4%BA%AC%E8%A5%BF%E7%AB%99&to=%E5%8C%97%E4%BA%AC%E5%9B%BD%E8%B4%B8',
    items: [],
    route: null,
    error_code: '',
  };

  const mappedCn = mapToolResultToTemplate('tencent_maps', cnDirect);
  assert.equal(mappedCn.template, MAP_ROUTE_TEMPLATE_ID);
  assert.equal(mappedCn.status, 'ready');
  assert.equal(mappedCn.data.auth_state, 'READY_DIRECT_URL');
  assert.equal(mappedCn.data.render_mode, 'direct_url');
  assert.ok(mappedCn.data.map_url.startsWith('https://map.qq.com/'));

  const htmlCn = renderToolTemplate(mappedCn);
  assert.ok(htmlCn.includes('class="gu-tool-card gu-map-card"'));
  assert.ok(htmlCn.includes('data-map-auth-state="READY_DIRECT_URL"'));
  assert.ok(htmlCn.includes('data-map-render-mode="direct_url"'));
  assert.ok(htmlCn.includes('class="gu-map-viewport"'));
  assert.ok(htmlCn.includes('data-map-viewport="true"'));
  assert.ok(htmlCn.includes('data-map-preview-url="https://map.qq.com/'));
  assert.ok(htmlCn.includes('class="gu-map-preview-img"'));
  assert.ok(htmlCn.includes('正在通过内置浏览器加载实时地图...'));
  assert.ok(htmlCn.includes('data-map-refresh="true"'));
  assert.ok(htmlCn.includes('data-map-open-browser="https://map.qq.com/'));
  assert.ok(htmlCn.includes('在腾讯地图中打开'));
  assert.equal(htmlCn.includes('STRIP_TC_KEY'), false);
  assert.equal(htmlCn.includes('未授权'), false);
  assert.equal(htmlCn.includes('<script'), false);

  const plainCn = toPlainText(mappedCn);
  assert.ok(plainCn.includes('[腾讯地图] READY_DIRECT_URL (cn_mainland)'));
  assert.ok(plainCn.includes('北京西站 -> 北京国贸'));

  const ggDirect = {
    result_id: 'map-gl-direct-2',
    routed_provider: 'google_maps',
    routing_reason: 'hk_mo_tw_destination',
    destination_region: 'overseas',
    auth_state: 'READY_DIRECT_URL',
    status: 'READY',
    render_mode: 'direct_url',
    destination: '香港中环',
    map_url: 'https://www.google.com/maps/search/?api=1&query=Central+Hong+Kong&api_key=STRIP_GG_KEY',
    embed_url: 'https://maps.google.com/maps?q=Central+Hong+Kong&output=embed&token=STRIP_TK',
    deep_link: 'https://www.google.com/maps/search/?api=1&query=Central+Hong+Kong',
    preview_frame_data_url: 'data:image/png;base64,iVBORw0KGgo=',
    items: [],
    route: null,
  };

  const mappedGg = mapToolResultToTemplate('google_maps', ggDirect);
  assert.equal(mappedGg.data.routed_provider, 'google_maps');
  assert.equal(mappedGg.data.auth_state, 'READY_DIRECT_URL');
  const htmlGg = renderToolTemplate(mappedGg, { lang: 'en' });
  assert.ok(htmlGg.includes('data-map-provider="google_maps"'));
  assert.ok(htmlGg.includes('data-map-state="live"'));
  assert.ok(htmlGg.includes('src="data:image/png;base64,iVBORw0KGgo="'));
  assert.ok(htmlGg.includes('data-map-embed-url="https://maps.google.com/maps?q=Central+Hong+Kong&amp;output=embed"'));
  assert.ok(htmlGg.includes('Open in Google Maps'));
  assert.equal(htmlGg.includes('STRIP_GG_KEY'), false);
  assert.equal(htmlGg.includes('STRIP_TK'), false);
});

test('WP-1F Map GenUI: strips secrets/unsafe preview URLs and stays fail-closed on WAIT_AUTH', () => {
  assert.equal(
    sanitizeMapUrl('https://www.google.com/maps/search/?api=1&query=Tokyo&key=S1&token=S2&sig=S3'),
    'https://www.google.com/maps/search/?api=1&query=Tokyo',
  );
  assert.equal(sanitizeMapUrl('javascript:alert(1)'), '');

  const hostileWait = {
    routed_provider: 'tencent_maps',
    auth_state: 'WAIT_AUTH',
    status: 'WAIT_AUTH',
    render_mode: 'direct_url',
    destination: '<script>alert(1)</script>北京国贸',
    error_code: 'MAP_API_KEY_MISSING',
    map_url: 'https://map.qq.com/?type=search&word=Beijing&secret=LEAK',
    preview_frame_data_url: 'data:image/svg+xml;base64,PHN2Zz4=',
    items: [{ id: 'fake', name: 'FAKE_POI' }],
    route: { steps: [{ instruction: 'FAKE_ROUTE' }] },
  };
  const htmlWait = renderMapRouteBlock(hostileWait);
  assert.ok(htmlWait.includes('data-map-auth-state="WAIT_AUTH"'));
  assert.ok(htmlWait.includes('未授权 / 待配置地图 API Key'));
  assert.equal(htmlWait.includes('data-map-viewport'), false);
  assert.equal(htmlWait.includes('FAKE_POI'), false);
  assert.equal(htmlWait.includes('FAKE_ROUTE'), false);
  assert.equal(htmlWait.includes('LEAK'), false);
  assert.equal(htmlWait.includes('PHN2Zz4='), false);
  assert.equal(htmlWait.includes('<script>'), false);
});

test('WP-1F gu_renderer: auto-hydrates live PNG frame, handles refresh/open-browser, and falls back safely', async () => {
  const { MockElement, doc, win } = createMockDom();

  const viewportCn = new MockElement('div', {
    class: 'gu-map-viewport',
    'data-map-viewport': 'true',
    'data-map-preview-url': 'https://map.qq.com/?type=search&word=Beijing',
    'data-map-embed-url': 'https://map.qq.com/?type=search&word=Beijing',
    'data-map-provider': 'tencent_maps',
    'data-map-state': 'loading',
  });
  const imgCn = new MockElement('img', { class: 'gu-map-preview-img', hidden: '' });
  const statusCn = new MockElement('div', {
    class: 'gu-map-viewport-status',
    'data-map-viewport-status': 'true',
  });
  const refreshBtn = new MockElement('button', { type: 'button', 'data-map-refresh': 'true' });
  const openBtn = new MockElement('button', {
    type: 'button',
    'data-map-open-browser': 'https://map.qq.com/?type=search&word=Beijing',
  });
  const actionsCn = new MockElement('div', { class: 'gu-map-viewport-actions' }, [refreshBtn, openBtn]);
  viewportCn.append(imgCn, statusCn, actionsCn);

  const cardCn = new MockElement('article', {
    class: 'gu-tool-card gu-map-card',
    'data-template': 'map_route',
    'data-session-id': 'sess-1',
  }, [viewportCn]);

  const viewportGg = new MockElement('div', {
    class: 'gu-map-viewport',
    'data-map-viewport': 'true',
    'data-map-preview-url': 'https://www.google.com/maps/search/?api=1&query=Tokyo',
    'data-map-embed-url': 'https://maps.google.com/maps?q=Tokyo&output=embed',
    'data-map-provider': 'google_maps',
    'data-map-state': 'loading',
  });
  const imgGg = new MockElement('img', { class: 'gu-map-preview-img', hidden: '' });
  const statusGg = new MockElement('div', {
    class: 'gu-map-viewport-status',
    'data-map-viewport-status': 'true',
  });
  const actionsGg = new MockElement('div', { class: 'gu-map-viewport-actions' });
  viewportGg.append(imgGg, statusGg, actionsGg);

  const root = new MockElement('div', {}, [cardCn, viewportGg]);
  root.ownerDocument = doc;

  const httpCalls = [];
  const emitted = [];
  const protoValues = { THREADS: {}, guHTML: () => '', guSrcHTML: () => '', guPlainText: () => '' };
  let frameSeq = 0;

  const ctx = {
    root,
    genuiFlags: {},
    http: async (url, options) => {
      httpCalls.push({ url, options });
      if (url === '/api/features/browser_runtime/map-preview') {
        if (options.body.url.startsWith('https://map.qq.com/')) {
          frameSeq += 1;
          const b64 = frameSeq === 1 ? 'QUJD' : 'WFla';
          return {
            ok: true,
            provider: 'tencent_maps',
            frame: { mime: 'image/png', data_base64: b64, width: 1, height: 1 },
          };
        }
        return {
          ok: false,
          error: 'browser_preview_unavailable',
          map_url: options.body.url,
          provider: 'google_maps',
        };
      }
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

    assert.equal(httpCalls.length, 2);
    assert.equal(viewportCn.dataset.mapState, 'live');
    assert.equal(viewportCn.dataset.mapHydrated, 'true');
    assert.equal(imgCn.src, 'data:image/png;base64,QUJD');
    assert.equal(imgCn.hidden, false);
    assert.equal(statusCn.hidden, true);

    // Google Maps unavailable preview falls back cleanly to sandboxed public embed iframe
    assert.equal(viewportGg.dataset.mapState, 'embed');
    assert.equal(viewportGg.dataset.mapHydrated, 'true');
    const iframe = viewportGg.querySelector('.gu-map-embed-frame');
    assert.ok(iframe);
    assert.equal(iframe.getAttribute('sandbox'), 'allow-scripts allow-same-origin');
    assert.equal(iframe.getAttribute('referrerpolicy'), 'no-referrer');
    assert.equal(iframe.src, 'https://maps.google.com/maps?q=Tokyo&output=embed');

    // Click [data-map-refresh] re-hydrates image
    refreshBtn.dispatchEvent({ type: 'click', target: refreshBtn, bubbles: true });
    await new Promise(resolve => setImmediate(resolve));
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(httpCalls.length, 3);
    assert.equal(imgCn.src, 'data:image/png;base64,WFla');

    // Click [data-map-open-browser] emits browser:action-receipt
    openBtn.dispatchEvent({ type: 'click', target: openBtn, bubbles: true });
    const receiptEvt = emitted.find(ev => ev.name === 'browser:action-receipt');
    assert.ok(receiptEvt);
    assert.equal(receiptEvt.detail.action, 'map_open_browser');
    assert.equal(receiptEvt.detail.url, 'https://map.qq.com/?type=search&word=Beijing');
    assert.equal(receiptEvt.detail.provider, 'tencent_maps');
    assert.equal(receiptEvt.detail.session_id, 'sess-1');
  } finally {
    unmount();
  }
});
