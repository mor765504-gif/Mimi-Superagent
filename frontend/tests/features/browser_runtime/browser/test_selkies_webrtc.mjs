import test from 'node:test';
import assert from 'node:assert/strict';
import { mountBrowser } from '../../../../web/shared/browser_runtime/preview.js';
import { createEnterpriseSurface } from '../../../../web/shell/enterprise-surface.js';
import { createSettingsCenterState, renderSettingsCenterHTML } from '../../../../web/features/settings_center/index.js';

const tick = () => new Promise(r => setImmediate(r));
const mkState = (generation = 1, control = 'agent', status = 'confirmed') => ({
  version: 'browser-ui/1',
  handle: '0123456789abcdef0123456789abcdef',
  generation,
  control,
  status,
  viewport: { width: 1366, height: 900 },
});

function createWebRTCFixture({ offerSucceeds = true } = {}) {
  const calls = [];
  const dcSent = [];
  const timeouts = new Map();
  let nextT = 0;
  let lastPc = null;

  class RichEl {
    constructor(tag, doc) {
      this.tagName = tag.toUpperCase();
      this.ownerDocument = doc;
      this.children = [];
      this.listeners = {};
      this.style = {};
      this.disabled = false;
      this.hidden = false;
      this.value = '';
      this.dataset = {};
      this.attributes = {};
      this.videoWidth = 0;
      this.videoHeight = 0;
      this.paused = true;
      this._srcObject = null;
      this._classes = new Set();
      this.classList = {
        add: (...xs) => xs.forEach(x => this._classes.add(x)),
        contains: x => this._classes.has(x),
      };
    }
    set srcObject(v) {
      this._srcObject = v;
      if (v) {
        this.videoWidth = 1366;
        this.videoHeight = 900;
        this.paused = false;
        queueMicrotask(() => this.listeners.loadeddata?.());
      } else {
        this.videoWidth = 0;
        this.videoHeight = 0;
        this.paused = true;
      }
    }
    get srcObject() { return this._srcObject; }
    play() { this.paused = false; return Promise.resolve(); }
    pause() { this.paused = true; }
    focus() { this.focused = true; }
    set className(v) { this._classes = new Set(String(v).split(/\s+/).filter(Boolean)); }
    get className() { return [...this._classes].join(' '); }
    append(...xs) { this.children.push(...xs); }
    replaceChildren(...xs) { this.children = xs; }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    getAttribute(k) { return this.attributes[k] ?? null; }
    removeAttribute(k) { delete this[k]; delete this.attributes[k]; }
    addEventListener(k, f) { this.listeners[k] = f; }
    removeEventListener(k) { delete this.listeners[k]; }
    getBoundingClientRect() { return { left: 0, top: 0, width: 683, height: 450 }; }
    click(e = {}) { if (!this.disabled) this.listeners.click?.(e); }
    emit(k, e = {}) { this.listeners[k]?.(e); }
    getVideoPlaybackQuality() { return { totalVideoFrames: this.videoWidth ? 42 : 0, droppedVideoFrames: 0 }; }
  }

  class FakeRTCPeerConnection {
    constructor() {
      this.iceGatheringState = 'complete';
      this.iceConnectionState = 'new';
      this.connectionState = 'new';
      this.localDescription = null;
      this.remoteDescription = null;
      this.closed = false;
      this._dc = null;
      lastPc = this;
    }
    addTransceiver() {}
    createDataChannel(label) {
      this._dc = {
        label,
        readyState: 'open',
        send: msg => dcSent.push(JSON.parse(msg)),
        close() { this.readyState = 'closed'; },
      };
      return this._dc;
    }
    async createOffer() { return { type: 'offer', sdp: 'v=0\r\nm=video 9 RTP/SAVPF 96\r\n' }; }
    async setLocalDescription(d) { this.localDescription = d; }
    async setRemoteDescription(d) {
      this.remoteDescription = d;
      this.iceConnectionState = 'connected';
      this.connectionState = 'connected';
      this.ontrack?.({ streams: [{ id: 'fake-webrtc-stream' }], track: { kind: 'video' } });
    }
    async getStats() {
      return new Map([['v1', { type: 'inbound-rtp', kind: 'video', framesDecoded: 42, framesReceived: 42, bytesReceived: 98765, framesPerSecond: 15 }]]);
    }
    close() { this.closed = true; this.connectionState = 'closed'; this.iceConnectionState = 'closed'; }
  }

  const doc = {
    documentElement: { lang: 'zh', dataset: {} },
    events: {},
    addEventListener(k, f) { this.events[k] = f; },
    removeEventListener(k) { delete this.events[k]; },
  };
  doc.createElement = tag => new RichEl(tag, doc);
  doc.defaultView = {
    Blob,
    URL: { createObjectURL: () => 'blob:png', revokeObjectURL() {} },
    RTCPeerConnection: FakeRTCPeerConnection,
    MediaStream: class { constructor(tracks) { this.tracks = tracks; } },
    setInterval: () => 1,
    clearInterval() {},
    setTimeout: (fn, ms) => { const id = ++nextT; timeouts.set(id, { fn, ms }); return id; },
    clearTimeout: id => timeouts.delete(id),
  };

  let cur = mkState(1, 'agent');
  const root = new RichEl('div', doc);
  const port = {
    open: async () => { calls.push(['open']); return cur; },
    frame: async (h, g) => { calls.push(['frame', h, g]); return { state: cur, bytes: new Uint8Array([1]) }; },
    takeover: async () => { calls.push(['takeover']); return cur = mkState(2, 'self'); },
    release: async () => { calls.push(['release']); return cur = mkState(3, 'agent'); },
    status: async () => cur,
    renew: async () => cur,
    input: async (h, g, ev) => { calls.push(['http-input', h, g, ev]); return cur; },
    disconnect: async (h, g) => { calls.push(['disconnect', h, g]); return { released: true }; },
    streamOffer: async (h, g, body) => {
      calls.push(['streamOffer', h, g, body.mode]);
      if (!offerSucceeds) throw Error('webrtc_unavailable');
      return {
        version: 'selkies-webrtc/1',
        peer_id: 'peer_test1234',
        stream_id: 'str_test1234',
        handle: h,
        generation: g,
        type: 'answer',
        sdp: 'v=0\r\nm=video 9 RTP/SAVPF 96\r\na=rtpmap:96 VP8/90000\r\n',
        transport: 'selkies-webrtc',
        codec: 'VP8',
        mode: body.mode || 'normal',
        target_fps: body.mode === 'performance' ? 60 : 15,
        viewport_kind: 'wpe_browser_viewport',
      };
    },
    streamMode: async (h, g, mode) => {
      calls.push(['streamMode', h, g, mode]);
      return { mode, target_fps: mode === 'performance' ? 60 : 15, keyframe_seq: 2, codec: 'VP8', session_preserved: true };
    },
    streamClose: async (h, pid) => { calls.push(['streamClose', h, pid]); return { closed: true }; },
  };
  const dispose = mountBrowser(root, { port });
  return { root, calls, dcSent, timeouts, port, dispose, getPc: () => lastPc };
}

test('Selkies WebRTC stops 2000ms PNG polling, preserves peer on takeover/release, routes direct input over DataChannel, and hot-switches mode', async () => {
  const f = createWebRTCFixture({ offerSucceeds: true });
  const [, open, close, , take, release, , , , img, , , video, badge, modeBtn] = f.root.children;
  assert.equal(video.className, 'brw-video');
  assert.equal(badge.className, 'brw-transport-badge');
  assert.equal(modeBtn.className, 'brw-btn-mode');

  open.click();
  await tick(); await tick(); await tick();

  // Strictly continuous WebRTC, ZERO PNG frame calls, ZERO 2000ms timers!
  assert.equal(f.root.dataset.brwTransport, 'selkies-webrtc');
  assert.equal(video.hidden, false);
  assert.equal(img.hidden, true);
  assert.equal(f.calls.filter(c => c[0] === 'frame').length, 0);
  assert.equal([...f.timeouts.values()].filter(t => t.ms === 2000).length, 0);
  const diag1 = f.root.__mimiSelkiesDiagnostics();
  assert.equal(diag1.transport, 'selkies-webrtc');
  assert.equal(diag1.pngPollActive, false);
  assert.equal(diag1.pngFrameFetchCount, 0);
  assert.equal(diag1.videoWidth, 1366);
  const stats = await f.root.__mimiSelkiesStats();
  assert.equal(stats.videoInbound[0].framesDecoded, 42);

  // Hot-switch Normal -> Performance without closing RTCPeerConnection
  const pc = f.getPc();
  modeBtn.click();
  await tick(); await tick();
  assert.equal(pc.closed, false);
  assert.deepEqual(f.calls.find(c => c[0] === 'streamMode'), ['streamMode', '0123456789abcdef0123456789abcdef', 1, 'performance']);
  assert.match(badge.textContent, /60fps/);

  // Human takeover (gen 1 -> 2) keeps RTCPeerConnection alive & focuses <video>
  take.click();
  await tick(); await tick();
  assert.equal(pc.closed, false);
  assert.equal(f.root.dataset.brwState, 'self');
  assert.equal(f.calls.filter(c => c[0] === 'frame').length, 0);
  assert.equal(video.focused, true);

  // Direct click, drag, wheel, and keydown on <video> go over RTCDataChannel with generation=2
  video.emit('pointerdown', { clientX: 100, clientY: 50, button: 0, pointerId: 1 });
  video.emit('pointerup', { clientX: 100, clientY: 50, button: 0, pointerId: 1 });
  video.emit('pointerdown', { clientX: 50, clientY: 50, button: 0, pointerId: 2 });
  video.emit('pointermove', { clientX: 150, clientY: 100, pointerId: 2 });
  video.emit('pointerup', { clientX: 150, clientY: 100, button: 0, pointerId: 2 });
  video.emit('wheel', { deltaX: 0, deltaY: 180, preventDefault() {} });
  video.emit('keydown', { key: 'A', preventDefault() {}, stopPropagation() {} });
  video.emit('keydown', { key: 'Enter', preventDefault() {}, stopPropagation() {} });

  assert.equal(f.dcSent.some(m => m.kind === 'click' && m.generation === 2 && m.x === 200 && m.y === 100), true);
  assert.equal(f.dcSent.some(m => m.kind === 'mouse_down' && m.generation === 2), true);
  assert.equal(f.dcSent.some(m => m.kind === 'mouse_up' && m.generation === 2), true);
  assert.equal(f.dcSent.some(m => m.kind === 'scroll' && m.dy === 180 && m.generation === 2), true);
  assert.equal(f.dcSent.some(m => m.kind === 'type_text' && m.text === 'A' && m.generation === 2), true);
  assert.equal(f.dcSent.some(m => m.kind === 'key' && m.key === 'Enter' && m.generation === 2), true);
  assert.equal(f.calls.filter(c => c[0] === 'http-input').length, 0);

  // Release (gen 2 -> 3) keeps peer alive and ignores subsequent human video clicks
  const beforeReleaseInputs = f.dcSent.length;
  release.click();
  await tick(); await tick();
  assert.equal(pc.closed, false);
  assert.equal(f.root.dataset.brwState, 'agent');
  video.emit('pointerdown', { clientX: 100, clientY: 50, button: 0, pointerId: 3 });
  video.emit('pointerup', { clientX: 100, clientY: 50, button: 0, pointerId: 3 });
  assert.equal(f.dcSent.length, beforeReleaseInputs);

  // Close cleans up WebRTC peer + notifies server
  close.click();
  await tick();
  assert.equal(pc.closed, true);
  assert.ok(f.calls.some(c => c[0] === 'streamClose' && c[2] === 'peer_test1234'));
  f.dispose();
});

test('Selkies WebRTC failure honestly falls back to labeled png-polling (2000ms)', async () => {
  const f = createWebRTCFixture({ offerSucceeds: false });
  const [, open, , , , , , , , img, , , video, badge] = f.root.children;
  open.click();
  await tick(); await tick(); await tick();
  assert.equal(f.root.dataset.brwTransport, 'png-polling');
  assert.equal(video.hidden, true);
  assert.equal(img.hidden, false);
  assert.equal(f.calls.filter(c => c[0] === 'frame').length, 1);
  assert.equal([...f.timeouts.values()].filter(t => t.ms === 2000).length, 1);
  assert.match(badge.textContent, /PNG/);
  f.dispose();
});

test('T18 enterprise-surface hides on mimi:resource-opened and exposes direct browser shortcut', async () => {
  class El {
    constructor(doc) { this.ownerDocument = doc; this.children = []; this.dataset = {}; this.attributes = {}; this.hidden = false; this.listeners = {}; }
    append(...ns) { for (const n of ns) { n.parentElement = this; this.children.push(n); } }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    getAttribute(k) { return this.attributes[k] ?? null; }
    addEventListener(k, f) { this.listeners[k] = f; }
    removeEventListener(k) { delete this.listeners[k]; }
    querySelector(s) { return s === '.t-head' ? this.header : null; }
    remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(n => n !== this); }
  }
  const doc = { documentElement: { lang: 'zh' }, createElement: () => new El(doc) };
  const root = new El(doc), panel = new El(doc), header = new El(doc), parent = new El(doc), body = new El(doc);
  panel.header = header; parent.append(body);
  const events = new Map(), opened = [], closed = [];
  const ctx = {
    root, slots: { panel, 'p-body': body },
    prototype: { get: () => () => {}, call() {} },
    on(k, fn) { const s = events.get(k) || new Set(); s.add(fn); events.set(k, s); return () => s.delete(fn); },
    emit(k, v) { for (const fn of events.get(k) || []) fn(v); },
  };
  const stop = createEnterpriseSurface(ctx, { open: id => opened.push(id), close: id => closed.push(id) });
  // header.children[0] remains .enterprise-nav; header.children[1] is direct .browser-nav
  assert.equal(header.children[0].className, 'ghost enterprise-nav');
  assert.equal(header.children[1].className, 'ghost browser-nav');
  header.children[1].listeners.click();
  assert.deepEqual(opened, ['browser_runtime']);
  assert.equal(body.hidden, true);
  // Opening a DSH resource cleanly reveals #p-body!
  ctx.emit('mimi:resource-opened', { uri: 'mimi-resource://file/test.pdf' });
  assert.equal(body.hidden, false);
  assert.deepEqual(closed, ['browser_runtime']);
  stop();
});

test('AUD295-016 settings_center honestly distinguishes WPE browser viewport from full Linux desktop', () => {
  const state = createSettingsCenterState();
  state.environments.environments = [
    { env_id: 'cloud-1', kind: 'cloud_pc', label: 'Cloud WPE', status: 'running', os_name: 'linux', arch: 'arm64', capabilities: { shell: true, files: true, browser: true, gui: true } },
  ];
  state.environments.activeDesktop = {
    env_id: 'cloud-1',
    supported: true,
    transport: 'wpe-viewport',
    viewport_kind: 'wpe_browser_viewport',
    full_desktop_available: false,
  };
  const zhHtml = renderSettingsCenterHTML(state, { en: false });
  assert.match(zhHtml, /data-sc-act="open-desktop"[^>]*>浏览器视口</);
  assert.match(zhHtml, /data-sc-remote-desktop="cloud-1"/);
  assert.match(zhHtml, /data-sc-viewport-kind="wpe_browser_viewport"/);
  assert.match(zhHtml, /WPE 浏览器视口（非完整 Linux 桌面）/);

  const enHtml = renderSettingsCenterHTML(state, { en: true });
  assert.match(enHtml, /data-sc-act="open-desktop"[^>]*>Browser Viewport</);
  assert.match(enHtml, /WPE Browser Viewport \(Not Full Linux Desktop\)/);

  state.environments.activeDesktop = {
    env_id: 'cloud-1',
    supported: true,
    viewport_kind: 'linux_desktop',
    full_desktop_available: true,
  };
  const fullHtml = renderSettingsCenterHTML(state, { en: true });
  assert.match(fullHtml, /Full Linux Desktop/);
});
