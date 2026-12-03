import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { createBrowserPort, validPointer } from '../web/shared/browser_runtime/port.js';
import { mountBrowser } from '../web/shared/browser_runtime/preview.js';
import { startBrowserProducer } from '../web/shared/browser_runtime/producer.js';
import {
  CALIBRATION_STATUS,
  OPTICAL_MODEL,
  POINTER_AUTHORITY_CONFIG,
  POINTER_PRESETS,
  WAITING_USER_CONFIRMATION,
  mapGuestToCanvas,
  mountPointerOverlay,
} from '../web/shared/browser_runtime/pointer-beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const tick = () => new Promise(r => setImmediate(r));

function makeOverlayFixture({ dpr = 1, rect = { left: 20, top: 40, width: 640, height: 400 }, reducedMotion = false } = {}) {
  const rafQueue = [];
  let rafSeq = 0;
  let nowMs = 1000;
  const timers = new Map();
  let timerSeq = 0;
  const resizeObservers = [];

  class FakeElement {
    constructor(tag, doc) {
      this.tagName = tag.toUpperCase();
      this.ownerDocument = doc;
      this.children = [];
      this.listeners = {};
      this.style = {};
      this.attributes = {};
      this.disabled = false;
      this.value = '';
      this._rect = this.tagName === 'IMG' ? { ...rect } : { left: 0, top: 0, width: rect.width + 40, height: rect.height + 80 };
    }
    append(...xs) { this.children.push(...xs); }
    appendChild(x) { this.children.push(x); return x; }
    replaceChildren(...xs) { this.children = xs; }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    getAttribute(k) { return this.attributes[k] ?? null; }
    removeAttribute(k) { delete this[k]; delete this.attributes[k]; }
    addEventListener(k, fn) { this.listeners[k] = fn; }
    removeEventListener(k) { delete this.listeners[k]; }
    getBoundingClientRect() { return { ...this._rect }; }
    remove() {}
    click(ev = {}) { if (!this.disabled) this.listeners.click?.(ev); }
    querySelectorAll(sel) {
      const out = [];
      const walk = n => {
        for (const c of n.children) {
          if (sel === 'path' && c.tagName === 'PATH') out.push(c);
          else if (sel === 'circle' && c.tagName === 'CIRCLE') out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
  }

  const docListeners = {};
  const doc = {
    documentElement: { lang: 'en', dataset: { theme: 'dark', colorTheme: 'quiet-violet' } },
    hidden: false,
    createElement(tag) { return new FakeElement(tag, doc); },
    createElementNS(_ns, tag) { return new FakeElement(tag, doc); },
    addEventListener(k, fn) { docListeners[k] = fn; },
    removeEventListener(k) { delete docListeners[k]; },
  };

  class FakeResizeObserver {
    constructor(cb) {
      this.cb = cb;
      this.observed = [];
      resizeObservers.push(this);
    }
    observe(el) { this.observed.push(el); }
    disconnect() { this.observed = []; }
    trigger() { this.cb(); }
  }

  const reducedMotionQuery = '(prefers-reduced-motion: reduce)';
  const mediaQueries = new Map();
  const resolutionQuery = ratio => `(resolution: ${ratio}dppx)`;

  function matchMedia(query) {
    if (!mediaQueries.has(query)) {
      const listeners = new Set();
      mediaQueries.set(query, {
        get matches() {
          return query === reducedMotionQuery ? reducedMotion : query === resolutionQuery(win.devicePixelRatio);
        },
        get listenerCount() { return listeners.size; },
        addEventListener(_type, fn) { listeners.add(fn); },
        removeEventListener(_type, fn) { listeners.delete(fn); },
        dispatchChange() {
          // A DPR listener can re-register during dispatch. A live Set iterator
          // would revisit the re-added listener in the same event.
          for (const fn of [...listeners]) {
            if (listeners.has(fn)) fn();
          }
        },
      });
    }
    return mediaQueries.get(query);
  }

  const winListeners = {};
  const win = {
    devicePixelRatio: dpr,
    performance: { now: () => nowMs },
    Blob,
    URL: { createObjectURL: () => 'blob:cu-ptr', revokeObjectURL() {} },
    ResizeObserver: FakeResizeObserver,
    MutationObserver: class { observe() {} disconnect() {} },
    matchMedia,
    getComputedStyle: el => ({ position: el.style?.position || 'static' }),
    addEventListener(k, fn) { winListeners[k] = fn; },
    removeEventListener(k) { delete winListeners[k]; },
    setInterval(fn) { const id = ++timerSeq; timers.set(id, fn); return id; },
    clearInterval(id) { timers.delete(id); },
    requestAnimationFrame(fn) { const id = ++rafSeq; rafQueue.push({ id, fn }); return id; },
    cancelAnimationFrame(id) {
      const idx = rafQueue.findIndex(x => x.id === id);
      if (idx >= 0) rafQueue.splice(idx, 1);
    },
  };
  doc.defaultView = win;

  const root = new FakeElement('div', doc);
  return {
    root,
    doc,
    win,
    rafQueue,
    timers,
    resizeObservers,
    docListeners,
    setNow: ms => { nowMs = ms; },
    advanceMs: ms => { nowMs += ms; },
    flushRaf: (dt = 16) => {
      nowMs += dt;
      const batch = rafQueue.splice(0, rafQueue.length);
      for (const item of batch) item.fn(nowMs);
    },
    setDpr: value => {
      if (value === win.devicePixelRatio) return;
      const previous = mediaQueries.get(resolutionQuery(win.devicePixelRatio));
      const next = mediaQueries.get(resolutionQuery(value));
      win.devicePixelRatio = value;
      previous?.dispatchChange();
      next?.dispatchChange();
    },
    setReducedMotion: value => {
      if (value === reducedMotion) return;
      reducedMotion = value;
      mediaQueries.get(reducedMotionQuery)?.dispatchChange();
    },
    assertQuiescent: () => {
      assert.equal(rafQueue.length, 0, 'animation frames left after teardown');
      assert.equal(timers.size, 0, 'intervals left after teardown');
      for (const [query, media] of mediaQueries) {
        assert.equal(media.listenerCount, 0, `media listeners left for ${query}`);
      }
      for (const observer of resizeObservers) {
        assert.equal(observer.observed.length, 0, 'resize targets left after teardown');
      }
    },
  };
}

function makePointerPayload({
  handle = 'h-cu-1',
  generation = 1,
  scene_generation = 1,
  window_generation = 1,
  owner = 'agent',
  connected = true,
  mode = 'normal',
  viewport = { width: 1280, height: 800 },
  event_seq = 1,
  timestamp_ms = 1000,
  x = 320,
  y = 200,
  state = 'move',
  button_down = false,
  drag_origin = null,
  action_id = 'act-1',
  confirmed = true,
} = {}) {
  return {
    version: 'browser-pointer/1',
    handle,
    generation,
    scene_generation,
    window_generation,
    owner,
    connected,
    mode,
    viewport,
    guest_cursor_suppressed: Boolean(connected && owner === 'agent'),
    event_seq,
    timestamp_ms,
    pointer: { x, y, state, button_down, drag_origin, action_id, confirmed },
  };
}

test('CU-PTR-01 V4.5 Sweep 05 shares optical conventions without importing workshop/* and locks FROZEN_SWEEP05_AUTHORITY', () => {
  const beamSrc = fs.readFileSync(path.resolve(__dirname, '../web/shared/browser_runtime/pointer-beam.js'), 'utf8');
  const previewSrc = fs.readFileSync(path.resolve(__dirname, '../web/shared/browser_runtime/preview.js'), 'utf8');
  assert.doesNotMatch(beamSrc, /from\s+['"][^'"]*workshop/i);
  assert.doesNotMatch(beamSrc, /\b900ms\b|\b72x5\b|72×5/);
  assert.doesNotMatch(previewSrc, /from\s+['"][^'"]*workshop/i);

  assert.equal(CALIBRATION_STATUS, 'FROZEN_SWEEP05_AUTHORITY');
  assert.equal(WAITING_USER_CONFIRMATION, true);
  assert.equal(OPTICAL_MODEL, 'v4.5-continuous-sweep-05');
  assert.equal(POINTER_AUTHORITY_CONFIG.light_surface_status, 'WAIT_USER_VISUAL_CONFIRM');
  assert.equal(POINTER_AUTHORITY_CONFIG.position_lag_ms, 0);
  assert.equal(POINTER_AUTHORITY_CONFIG.orientation_lag_ms, 0);
  assert.equal(POINTER_AUTHORITY_CONFIG.idle_timeout_ms, 25);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_ref_ms, 170);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_tighten_ratio, 0.18);
  assert.equal(POINTER_AUTHORITY_CONFIG.rest_diameter_px, 6.5);
  assert.equal(POINTER_AUTHORITY_CONFIG.separate_focus_dot, false);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_ring_or_ripple, false);
  assert.equal(POINTER_PRESETS['v4.5-continuous-sweep-05'].calibration_status, 'FROZEN_SWEEP05_AUTHORITY');
});

test('port.pointer strictly validates browser-pointer/1 schema and cursor suppression invariants', async () => {
  const validEnv = makePointerPayload();
  assert.equal(validPointer(validEnv), true);

  const invalidSuppressed = { ...validEnv, owner: 'human', guest_cursor_suppressed: true };
  assert.equal(validPointer(invalidSuppressed), false);

  const invalidDisconnected = { ...validEnv, connected: false, guest_cursor_suppressed: true };
  assert.equal(validPointer(invalidDisconnected), false);

  let nextRes = validEnv;
  const port = createBrowserPort(async () => nextRes, 'sess-1');
  const ok = await port.pointer('h-cu-1', 1);
  assert.equal(ok.version, 'browser-pointer/1');

  nextRes = invalidSuppressed;
  await assert.rejects(() => port.pointer('h-cu-1', 1), /无效/);
});

test('CU-PTR-01 V4.5 Sweep 05 all 8 states, Canvas overlay, DPR/resize mapping, generation fence & zero history replay', t => {
  const f = makeOverlayFixture({ dpr: 2, rect: { left: 20, top: 40, width: 640, height: 400 } });
  const img = f.doc.createElement('img');
  f.root.append(img);

  const overlay = mountPointerOverlay({
    root: f.root,
    img,
    win: f.win,
    doc: f.doc,
  });
  t.after(() => {
    overlay.destroy();
    f.assertQuiescent();
  });

  assert.equal(overlay.canvas.tagName, 'CANVAS');
  assert.equal(overlay.svg, overlay.canvas);
  assert.equal(overlay.canvas.style.pointerEvents, 'none');
  assert.equal(overlay.canvas.attributes['aria-hidden'], 'true');
  assert.equal(overlay.canvas.attributes['data-optical-model'], 'v4.5-continuous-sweep-05');
  assert.equal(overlay.canvas.querySelectorAll('path').length, 0);
  assert.equal(overlay.canvas.querySelectorAll('circle').length, 0);

  // Coordinate mapping check: guest (640, 400) on 1280x800 -> overlay (320, 200) on 640x400
  assert.deepEqual(mapGuestToCanvas(640, 400, { width: 640, height: 400 }, { width: 1280, height: 800 }), { x: 320, y: 200 });

  // 1. agent_move: V4.5 sweep field tracks real coords with zero lag & suppresses ordinary guest cursor (NO focus dot)
  overlay.update(makePointerPayload({ event_seq: 1, x: 200, y: 120, state: 'move' }));
  f.advanceMs(30);
  overlay.update(makePointerPayload({ event_seq: 2, x: 640, y: 400, state: 'move' }));
  let diag = overlay.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.equal(diag.cursorSuppressed, true);
  assert.equal(img.style.cursor, 'none');
  assert.equal(diag.positionLagMs, 0);
  assert.equal(diag.orientationLagMs, 0);
  assert.ok(diag.q > 0.3, `Expected V4.5 Sweep 05 expansion during move, got q=${diag.q}`);
  assert.equal(diag.hasFocusDot, false);
  for (let i = 0; i < 6; i++) f.flushRaf(16);
  diag = overlay.getDiagnostics();
  assert.equal(diag.idleContinuousCallbacks, 0);

  // Resize + DPR change dynamically updates canvas backing store & CSS dimensions and keeps hotspot locked
  const previousDpr = f.win.matchMedia('(resolution: 2dppx)');
  const nextDpr = f.win.matchMedia('(resolution: 1dppx)');
  assert.equal(previousDpr.listenerCount, 1);
  img._rect = { left: 10, top: 10, width: 320, height: 200 };
  f.resizeObservers[0].trigger();
  assert.equal(overlay.canvas.width, 640);
  f.setDpr(1);
  assert.equal(previousDpr.listenerCount, 0);
  assert.equal(nextDpr.listenerCount, 1);
  assert.equal(overlay.canvas.width, 320);
  assert.equal(overlay.canvas.height, 200);
  assert.equal(overlay.canvas.style.width, '320px');
  assert.equal(overlay.canvas.style.height, '200px');
  assert.equal(overlay.getDiagnostics().dpr, 1);

  // 2. agent_click_or_drag: unconfirmed click creates no tighten; confirmed click tightens same body (NO ring/ripple)
  f.advanceMs(70);
  overlay.update(makePointerPayload({ event_seq: 3, x: 640, y: 400, state: 'click', action_id: 'ck-unconf', confirmed: false }));
  assert.equal(overlay.getDiagnostics().hasClickPulse, false);

  overlay.update(makePointerPayload({ event_seq: 4, x: 640, y: 400, state: 'click', action_id: 'ck-conf', confirmed: true }));
  assert.equal(overlay.getDiagnostics().hasClickPulse, true);
  f.flushRaf(80);
  assert.ok(overlay.getDiagnostics().scale < 0.9, 'Confirmed click tightens the optical body itself');
  assert.equal(overlay.svg.querySelectorAll('circle').length, 0);

  f.advanceMs(350);
  overlay.update(makePointerPayload({
    event_seq: 5,
    x: 800,
    y: 500,
    state: 'drag_move',
    button_down: true,
    drag_origin: { x: 640, y: 400 },
    action_id: 'dg-1',
  }));
  assert.equal(overlay.getDiagnostics().dragging, true);

  // 3. agent_stationary: continuously contracts to q=0 circular rest dot at exact hotspot with zero perpetual rAF spin
  overlay.update(makePointerPayload({ event_seq: 6, x: 800, y: 500, state: 'stationary', drag_origin: null }));
  for (let i = 0; i < 60 && f.rafQueue.length > 0; i++) f.flushRaf(16);
  diag = overlay.getDiagnostics();
  assert.equal(diag.q, 0);
  assert.equal(diag.dragging, false);
  assert.deepEqual(diag.guestPos, { x: 800, y: 500 });
  assert.equal(f.rafQueue.length, 0);

  // 4. human_takeover: beam removed immediately, normal cursor restored
  overlay.update(makePointerPayload({ generation: 2, event_seq: 7, owner: 'human', state: 'paused' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.visible, false);
  assert.equal(diag.cursorSuppressed, false);
  assert.equal(img.style.cursor, '');
  assert.equal(overlay.svg.style.display, 'none');

  // 5. return_to_agent: requires matching current generation & snaps with ZERO history replay
  overlay.update(
    makePointerPayload({ generation: 2, event_seq: 8, owner: 'agent', x: 120, y: 100, state: 'move' }),
    { expectedHandle: 'h-cu-1', expectedGeneration: 3 },
  );
  assert.equal(overlay.getDiagnostics().visible, false);

  overlay.update(
    makePointerPayload({ generation: 3, event_seq: 9, owner: 'agent', x: 120, y: 100, state: 'move' }),
    { expectedHandle: 'h-cu-1', expectedGeneration: 3 },
  );
  diag = overlay.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.deepEqual(diag.guestPos, { x: 120, y: 100 });
  assert.equal(diag.q, 0);

  // 6. pause_stop_disconnect_stale_background: document.hidden clears overlay & restores cursor
  f.doc.hidden = true;
  f.docListeners.visibilitychange();
  assert.equal(overlay.getDiagnostics().visible, false);
  assert.equal(img.style.cursor, '');
  f.doc.hidden = false;

  // 7. reduced_motion: static q=0 circular rest dot, zero rAF loop
  f.setReducedMotion(true);
  overlay.update(makePointerPayload({ generation: 3, event_seq: 10, owner: 'agent', x: 320, y: 240, state: 'move' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.reducedMotion, true);
  assert.equal(diag.visible, true);
  assert.equal(diag.q, 0);
  assert.equal(diag.hasClickPulse, false);
  assert.equal(f.rafQueue.length, 0);

  // 8. normal_and_performance_modes: preserves FULL Sweep 05 fidelity without degradation
  f.setReducedMotion(false);
  f.advanceMs(100);
  overlay.update(makePointerPayload({ generation: 3, event_seq: 11, owner: 'agent', mode: 'performance', x: 400, y: 300, state: 'move' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.mode, 'performance');
  assert.equal(diag.targetFps, null);
  assert.equal(diag.opticalModel, 'v4.5-continuous-sweep-05');
  assert.equal(diag.degraded, false);
  assert.deepEqual(diag.guestPos, { x: 400, y: 300 });

  overlay.destroy();
  assert.equal(overlay.getDiagnostics().mounted, false);
});

test('mountBrowser integrates V4.5 Canvas pointer polling & takeover clearing cleanly while preserving root.children[0..9]', async t => {
  const f = makeOverlayFixture();
  let current = { version: 'browser-ui/1', handle: 'h-live', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  let ptrState = makePointerPayload({ handle: 'h-live', generation: 1, event_seq: 1, x: 500, y: 300, state: 'move' });

  const frameGenerations = [];
  const port = {
    open: async () => current,
    frame: async (handle, generation) => {
      assert.equal(handle, current.handle);
      frameGenerations.push(generation);
      return { state: current, bytes: new Uint8Array([1]) };
    },
    takeover: async () => {
      current = { ...current, generation: 2, control: 'self' };
      ptrState = makePointerPayload({ handle: 'h-live', generation: 2, event_seq: 2, owner: 'human', state: 'paused' });
      return current;
    },
    release: async () => {
      current = { ...current, generation: 3, control: 'agent' };
      ptrState = makePointerPayload({ handle: 'h-live', generation: 3, event_seq: 3, owner: 'agent', x: 640, y: 400, state: 'stationary' });
      return current;
    },
    status: async () => current,
    renew: async () => current,
    input: async () => current,
    pointer: async () => ptrState,
    disconnect: async () => ({ released: true }),
  };

  const dispose = mountBrowser(f.root, { port });
  t.after(() => {
    dispose();
    f.assertQuiescent();
  });
  const [heading, open, , , take, release, , , , img, overlayCanvas, more] = f.root.children;
  assert.equal(heading.className, 'brw-heading');
  assert.equal(img.tagName, 'IMG');
  assert.equal(img.className, 'brw-canvas');
  assert.equal(overlayCanvas.tagName, 'CANVAS');
  assert.equal(more.className, 'brw-btn-more');
  assert.equal(more.textContent, '···');
  assert.equal(f.root.attributes['data-brw-state'], 'closed');
  assert.equal(f.root.attributes['data-brw-more'], 'false');

  open.click();
  await tick();
  await tick();
  assert.equal(f.root.__mimiPointerOverlay.getDiagnostics().visible, true);
  assert.equal(img.style.cursor, 'none');

  take.click();
  await tick();
  await tick();
  assert.equal(f.root.__mimiPointerOverlay.getDiagnostics().visible, false);
  assert.equal(img.style.cursor, '');

  release.click();
  await tick();
  await tick();
  assert.equal(f.root.__mimiPointerOverlay.getDiagnostics().visible, true);
  assert.equal(f.root.__mimiPointerOverlay.getDiagnostics().generation, 3);
  assert.equal(img.style.cursor, 'none');

  assert.deepEqual(frameGenerations, [1, 2, 3], 'take and release must confirm the new generation with a frame');
  dispose();
  assert.equal(f.root.children.length, 0);
});

test('startBrowserProducer forwards SSE and pointer/events fallback through mountBrowser to the V4.5 overlay', async t => {
  const f = makeOverlayFixture();
  const statusEl = { setAttribute() {}, remove() {}, textContent: '' };
  const enterpriseSlot = { append() {} };
  const events = new Map();
  let configured = null;
  let pointerCalls = 0;
  const rawPng = btoa(String.fromCharCode(137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 5, 0, 0, 0, 3, 32));
  const current = { version: 'browser-ui/1', handle: 'h-prod-1', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  const batch = (event_seq, x, y) => {
    const pointer = makePointerPayload({ handle: current.handle, generation: 1, event_seq, x, y, state: 'move' });
    return { ...pointer, version: 'browser-pointer-batch/1', monotonic_ms: event_seq, dropped_move_count: 0,
      events: [{ ...pointer.pointer, seq: event_seq, monotonic_ms: event_seq, timestamp_ms: pointer.timestamp_ms,
        scene_generation: pointer.scene_generation, window_generation: pointer.window_generation, source_kind: 'observed_execution' }] };
  };
  let streamSignal;
  let pollSignal;
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/features/browser_runtime/pointer/stream?handle=h-prod-1&generation=1&since_seq=0');
    assert.equal(options.headers.Accept, 'text/event-stream');
    streamSignal = options.signal;
    return new Response('event: pointer\ndata: ' + JSON.stringify(batch(1, 160, 100)) + '\n\n',
      { headers: { 'content-type': 'text/event-stream' } });
  });

  const prodCtx = {
    root: {
      ownerDocument: {
        ...f.doc,
        createElement(tag) {
          return tag === 'p' ? statusEl : f.doc.createElement(tag);
        },
      },
      append() {},
    },
    slots: { enterprise: enterpriseSlot },
    prototype: { get: () => 'mimi' },
    auth: { authenticated: true, principal: 'u1', profile: 'p1', allowed_sessions: ['sess-1'] },
    on(k, fn) { const set = events.get(k) || new Set(); set.add(fn); events.set(k, set); return () => set.delete(fn); },
    emit(k, v) { if (k === 'enterprise:configure') configured = v.config; for (const fn of events.get(k) || []) fn(v); },
    dispatch: async () => ({ session_id: 'sess-1' }),
    http: async (urlPath, opts) => {
      if (urlPath.endsWith('/context')) return { version: 'browser-ui/1', session_id: 'sess-1', availability: 'available' };
      if (urlPath.endsWith('/open')) return current;
      if (urlPath.endsWith('/frame')) return { state: current, frame: { mime: 'image/png', data_base64: rawPng, width: 1280, height: 800 } };
      if (urlPath === '/api/features/browser_runtime/pointer/events') {
        pointerCalls += 1;
        assert.equal(opts.method, 'POST');
        assert.deepEqual(opts.body, { handle: current.handle, generation: 1, since_seq: 1 });
        pollSignal = opts.signal;
        return batch(2, 320, 200);
      }
      if (urlPath.endsWith('/disconnect')) return { released: true };
      throw new Error(`unexpected ${urlPath}`);
    },
  };

  const stopProducer = startBrowserProducer(prodCtx);
  let dispose;
  t.after(() => {
    dispose?.();
    stopProducer();
    assert.equal(streamSignal?.aborted, true);
    assert.equal(pollSignal?.aborted, true);
    f.assertQuiescent();
  });
  for (let i = 0; i < 10 && !configured?.browser; i++) await tick();
  assert.equal(typeof configured?.browser?.subscribePointer, 'function');

  // Restore f.doc.createElement for mountBrowser DOM elements
  prodCtx.root.ownerDocument.createElement = tag => f.doc.createElement(tag);
  dispose = configured.mountBrowser(f.root, { port: configured.browser });
  const [, open, , , , , , , , img] = f.root.children;
  open.click();
  await tick();
  await tick();
  await tick();

  assert.equal(pointerCalls, 1);
  const diag = f.root.__mimiPointerOverlay.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.equal(diag.opticalModel, 'v4.5-continuous-sweep-05');
  assert.equal(diag.positionLagMs, 0);
  assert.equal(diag.orientationLagMs, 0);
  assert.equal(diag.hasFocusDot, false);
  assert.equal(diag.hasClickRing, false);
  assert.deepEqual(diag.guestPos, { x: 320, y: 200 });
  assert.equal(img.style.cursor, 'none');
});

test('agent click fetches one new preview frame without polling screenshots or calling input', async () => {
  const f = makeOverlayFixture();
  let state = { version: 'browser-ui/1', handle: 'h-auto', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  let pointer = makePointerPayload({ handle: state.handle, generation: 1, event_seq: 1, state: 'move', x: 100, y: 100 });
  let frames = 0;
  let captures = 0;
  let holdFrame = false;
  let completeFrame;
  f.win.URL.createObjectURL = () => 'blob:frame-' + (++captures);
  const dispose = mountBrowser(f.root, { port: {
    open: async () => state,
    pointer: async () => pointer,
    frame: async () => {
      const result = { state, bytes: new Uint8Array([++frames]) };
      if (holdFrame && state.control === 'agent') await new Promise(resolve => { completeFrame = resolve; });
      return result;
    },
    takeover: async () => (state = { ...state, generation: 2, control: 'self' }),
    disconnect: async () => ({}),
    input: async () => assert.fail('preview must never replay input'),
  }});
  const poll = async () => { [...f.timers.values()].at(-1)(); await tick(); await tick(); };
  try {
    f.root.children[1].click(); await tick(); await tick();
    assert.equal(f.root.children[9].src, 'blob:frame-1');
    pointer = makePointerPayload({ handle: state.handle, generation: 1, event_seq: 2, state: 'click', action_id: 'a', confirmed: false, x: 100, y: 100 });
    await poll();
    assert.equal(frames, 1);
    pointer = makePointerPayload({ handle: state.handle, generation: 1, event_seq: 3, state: 'click', action_id: 'a', confirmed: true, x: 100, y: 100 });
    await poll();
    assert.equal(f.root.children[9].src, 'blob:frame-2');
    await poll();
    assert.equal(frames, 2);
    holdFrame = true;
    pointer = makePointerPayload({ handle: state.handle, generation: 1, event_seq: 4, state: 'click', action_id: 'b', confirmed: true, x: 100, y: 100 });
    await poll();
    assert.equal(frames, 3);
    const stalePoll = [...f.timers.values()].at(-1);
    f.root.children[4].click(); await tick();
    assert.equal(f.root.children[9].src, 'blob:frame-3', 'takeover presents its own confirmed frame');
    completeFrame(); await tick(); await tick();
    assert.equal(captures, 3, 'late agent frame must not be shown after human takeover');
    assert.equal(f.root.children[9].src, 'blob:frame-3');
    await stalePoll();
    assert.equal(frames, 4, 'no agent captures during human takeover');
  } finally {
    dispose();
    f.assertQuiescent();
  }
});

test('busy-collision with 10.5s renew defers refresh without dropping confirmed click or scene advance', async () => {
  const f = makeOverlayFixture();
  let state = { version: 'browser-ui/1', handle: 'h-busy', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  let pointer = makePointerPayload({ handle: state.handle, generation: 1, scene_generation: 1, event_seq: 1, state: 'idle', confirmed: false, x: 100, y: 100 });
  let frames = 0;
  let captures = 0;
  let finishRenew;
  let finishPointer;
  let holdPointer = false;
  f.win.URL.createObjectURL = () => 'blob:busy-frame-' + (++captures);
  const dispose = mountBrowser(f.root, { port: {
    open: async () => state,
    pointer: async () => {
      if (holdPointer) {
        await new Promise(resolve => { finishPointer = resolve; });
      }
      return pointer;
    },
    frame: async () => ({ state, bytes: new Uint8Array([++frames]) }),
    renew: () => new Promise(resolve => { finishRenew = () => resolve(state); }),
    takeover: async () => (state = { ...state, generation: 2, control: 'self' }),
    disconnect: async () => ({}),
  }});
  const runRenewTimer = () => [...f.timers.values()][0]();
  const poll = async () => { [...f.timers.values()].at(-1)(); await tick(); await tick(); };
  try {
    f.root.children[1].click(); await tick(); await tick();
    assert.equal(f.root.children[9].src, 'blob:busy-frame-1');
    assert.equal(frames, 1);

    // Start a pointer poll, then have the 10.5s renew timer set busy=true before pointer resolves.
    holdPointer = true;
    const pointerPollPromise = poll();
    await tick();
    runRenewTimer();
    await tick();

    pointer = makePointerPayload({ handle: state.handle, generation: 1, scene_generation: 2, event_seq: 2, state: 'click', action_id: 'ck-during-renew', confirmed: true, x: 240, y: 180 });
    holdPointer = false;
    finishPointer();
    await pointerPollPromise;
    assert.equal(frames, 1, 'must defer frame refresh while busy=true during renew');

    // Once renew finishes and clears busy, the deferred refresh must fire without losing the click.
    finishRenew();
    await tick();
    await tick();
    await tick();
    assert.equal(frames, 2, 'deferred frame refresh must execute after renew clears busy');
    assert.equal(f.root.children[9].src, 'blob:busy-frame-2');
  } finally {
    dispose();
    f.assertQuiescent();
  }
});

test('scene_generation advance triggers single frame refresh for navigate/key while skipping initial mount history and human takeover', async () => {
  const f = makeOverlayFixture();
  let state = { version: 'browser-ui/1', handle: 'h-scene', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  // Initial mount snapshot already has historical scene_generation=5 and click state: must NOT replay.
  let pointer = makePointerPayload({ handle: state.handle, generation: 1, scene_generation: 5, event_seq: 9, state: 'click', action_id: 'hist-1', confirmed: true, x: 300, y: 220 });
  let frames = 0;
  let captures = 0;
  f.win.URL.createObjectURL = () => 'blob:scene-frame-' + (++captures);
  const dispose = mountBrowser(f.root, { port: {
    open: async () => state,
    pointer: async () => pointer,
    frame: async () => ({ state, bytes: new Uint8Array([++frames]) }),
    takeover: async () => (state = { ...state, generation: 2, control: 'self' }),
    disconnect: async () => ({}),
  }});
  const poll = async () => { [...f.timers.values()].at(-1)(); await tick(); await tick(); };
  try {
    f.root.children[1].click(); await tick(); await tick();
    assert.equal(frames, 1, 'initial mount snapshot must not trigger duplicate replay frame');
    assert.equal(f.root.children[9].src, 'blob:scene-frame-1');

    // Navigate/key advances scene_generation without click state -> triggers exactly one frame refresh.
    pointer = makePointerPayload({ handle: state.handle, generation: 1, scene_generation: 6, event_seq: 10, state: 'stationary', action_id: 'nav-1', confirmed: true, x: 300, y: 220 });
    await poll();
    assert.equal(frames, 2, 'scene_generation advance must fetch new frame');
    assert.equal(f.root.children[9].src, 'blob:scene-frame-2');

    await poll();
    assert.equal(frames, 2, 'steady poll must not refetch frame');

    // Another scene_generation advance (e.g., key) triggers one more refresh.
    pointer = makePointerPayload({ handle: state.handle, generation: 1, scene_generation: 7, event_seq: 11, state: 'stationary', action_id: 'key-1', confirmed: true, x: 300, y: 220 });
    await poll();
    assert.equal(frames, 3);
    assert.equal(f.root.children[9].src, 'blob:scene-frame-3');

    // Human takeover presents one confirming frame and suppresses the retired feed.
    const stalePoll = [...f.timers.values()].at(-1);
    f.root.children[4].click(); await tick(); await tick();
    assert.equal(frames, 4);
    assert.equal(f.root.children[9].src, 'blob:scene-frame-4');
    pointer = makePointerPayload({ handle: state.handle, generation: 2, scene_generation: 8, event_seq: 12, owner: 'human', state: 'paused', confirmed: false, x: 300, y: 220 });
    await stalePoll();
    assert.equal(frames, 4, 'human takeover must suppress scene-driven agent frame refresh');
  } finally {
    dispose();
    f.assertQuiescent();
  }
});
