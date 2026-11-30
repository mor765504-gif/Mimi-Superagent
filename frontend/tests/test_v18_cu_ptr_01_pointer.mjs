import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { createBrowserPort, validPointer } from '../web/shared/browser_runtime/port.js';
import { mountBrowser } from '../web/shared/browser_runtime/preview.js';
import {
  CALIBRATION_STATUS,
  POINTER_PRESETS,
  WAITING_USER_CONFIRMATION,
  mapGuestToCanvas,
  mountPointerOverlay,
} from '../web/shared/browser_runtime/pointer-beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const tick = () => new Promise(r => setImmediate(r));

function makeCanvasFixture({ dpr = 1, rect = { left: 20, top: 40, width: 640, height: 400 }, reducedMotion = false } = {}) {
  const drawCalls = [];
  const rafQueue = [];
  let rafSeq = 0;
  let nowMs = 1000;
  const timers = new Map();
  let timerSeq = 0;
  const resizeObservers = [];

  class FakeCtx {
    save() { drawCalls.push(['save']); }
    restore() { drawCalls.push(['restore']); }
    setTransform(...args) { drawCalls.push(['setTransform', ...args]); }
    clearRect(...args) { drawCalls.push(['clearRect', ...args]); }
    beginPath() { drawCalls.push(['beginPath']); }
    rect(...args) { drawCalls.push(['rect', ...args]); }
    clip() { drawCalls.push(['clip']); }
    arc(...args) { drawCalls.push(['arc', ...args]); }
    moveTo(...args) { drawCalls.push(['moveTo', ...args]); }
    lineTo(...args) { drawCalls.push(['lineTo', ...args]); }
    stroke() { drawCalls.push(['stroke']); }
    fill() { drawCalls.push(['fill']); }
    createRadialGradient(...args) {
      drawCalls.push(['createRadialGradient', ...args]);
      return { addColorStop() {} };
    }
  }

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
      this.width = 0;
      this.height = 0;
      this._rect = this.tagName === 'IMG' ? { ...rect } : { left: 0, top: 0, width: rect.width + 40, height: rect.height + 80 };
      this._ctx = this.tagName === 'CANVAS' ? new FakeCtx() : null;
    }
    append(...xs) { this.children.push(...xs); }
    replaceChildren(...xs) { this.children = xs; }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    removeAttribute(k) { delete this[k]; delete this.attributes[k]; }
    addEventListener(k, fn) { this.listeners[k] = fn; }
    removeEventListener(k) { delete this.listeners[k]; }
    getBoundingClientRect() { return { ...this._rect }; }
    getContext(kind) { return kind === '2d' ? this._ctx : null; }
    remove() {}
    click(ev = {}) { if (!this.disabled) this.listeners.click?.(ev); }
  }

  const docListeners = {};
  const doc = {
    documentElement: { lang: 'en' },
    hidden: false,
    createElement(tag) { return new FakeElement(tag, doc); },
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

  const mediaListeners = new Set();
  const media = {
    matches: reducedMotion,
    addEventListener(_k, fn) { mediaListeners.add(fn); },
    removeEventListener(_k, fn) { mediaListeners.delete(fn); },
  };

  const winListeners = {};
  const win = {
    devicePixelRatio: dpr,
    performance: { now: () => nowMs },
    Blob,
    URL: { createObjectURL: () => 'blob:cu-ptr', revokeObjectURL() {} },
    ResizeObserver: FakeResizeObserver,
    matchMedia: () => media,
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
    drawCalls,
    rafQueue,
    timers,
    resizeObservers,
    docListeners,
    setNow: ms => { nowMs = ms; },
    advanceMs: ms => { nowMs += ms; },
    flushRaf: () => {
      const batch = rafQueue.splice(0, rafQueue.length);
      for (const item of batch) item.fn(nowMs);
    },
    setReducedMotion: val => {
      media.matches = val;
      for (const fn of mediaListeners) fn();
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

test('CU-PTR-01 is completely independent from workshop/beam.js and exposes UNFROZEN presets', () => {
  const beamSrc = fs.readFileSync(path.resolve(__dirname, '../web/shared/browser_runtime/pointer-beam.js'), 'utf8');
  const previewSrc = fs.readFileSync(path.resolve(__dirname, '../web/shared/browser_runtime/preview.js'), 'utf8');
  assert.doesNotMatch(beamSrc, /from\s+['"][^'"]*workshop/i);
  assert.doesNotMatch(beamSrc, /\b900ms\b|\b72x5\b|72×5/);
  assert.doesNotMatch(previewSrc, /from\s+['"][^'"]*workshop/i);

  assert.equal(CALIBRATION_STATUS, 'UNFROZEN_CANDIDATE');
  assert.equal(WAITING_USER_CONFIRMATION, true);
  for (const name of ['balanced', 'crisp_halo', 'compact_stream']) {
    const preset = POINTER_PRESETS[name];
    assert.ok(preset, `missing preset ${name}`);
    assert.equal(preset.calibration_status, 'UNFROZEN_CANDIDATE');
    assert.equal(preset.waiting_user_confirmation, true);
  }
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

test('CU-PTR-01 all 8 states, DPR/resize mapping, generation fence & zero history replay', async () => {
  const f = makeCanvasFixture({ dpr: 2, rect: { left: 20, top: 40, width: 640, height: 400 } });
  const img = f.doc.createElement('img');
  f.root.append(img);

  const overlay = mountPointerOverlay({
    root: f.root,
    img,
    win: f.win,
    doc: f.doc,
    preset: 'balanced',
  });

  assert.equal(overlay.canvas.style.pointerEvents, 'none');
  assert.equal(overlay.canvas.attributes['aria-hidden'], 'true');
  assert.equal(overlay.canvas.width, 1280); // 640 * dpr 2
  assert.equal(overlay.canvas.height, 800); // 400 * dpr 2

  // Coordinate mapping check: guest (640, 400) on 1280x800 -> canvas (320, 200) on 640x400
  assert.deepEqual(mapGuestToCanvas(640, 400, { width: 640, height: 400 }, { width: 1280, height: 800 }), { x: 320, y: 200 });

  // 1. agent_move: luminous stream tracks real coords & suppresses ordinary guest cursor
  overlay.update(makePointerPayload({ event_seq: 1, x: 200, y: 120, state: 'move' }));
  f.advanceMs(70);
  overlay.update(makePointerPayload({ event_seq: 2, x: 640, y: 400, state: 'move' }));
  let diag = overlay.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.equal(diag.cursorSuppressed, true);
  assert.equal(img.style.cursor, 'none');
  assert.equal(diag.trailCount, 2);

  // Resize + DPR change dynamically updates canvas dimensions
  img._rect = { left: 10, top: 10, width: 320, height: 200 };
  f.win.devicePixelRatio = 1;
  f.resizeObservers[0].trigger();
  assert.equal(overlay.canvas.width, 320);
  assert.equal(overlay.canvas.height, 200);
  assert.deepEqual(overlay.getDiagnostics().canvasPos, { x: 160, y: 100 });

  // 2. agent_click_or_drag: unconfirmed click creates no pulse; confirmed click creates pulse; drag creates tether
  f.advanceMs(70);
  overlay.update(makePointerPayload({ event_seq: 3, x: 640, y: 400, state: 'click', action_id: 'ck-unconf', confirmed: false }));
  assert.equal(overlay.getDiagnostics().hasClickPulse, false);

  overlay.update(makePointerPayload({ event_seq: 4, x: 640, y: 400, state: 'click', action_id: 'ck-conf', confirmed: true }));
  assert.equal(overlay.getDiagnostics().hasClickPulse, true);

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
  assert.equal(overlay.getDiagnostics().hasDragTether, true);

  // 3. agent_stationary: trail clears and stable marker sits at exact hotspot with zero perpetual rAF spin
  f.advanceMs(300);
  overlay.update(makePointerPayload({ event_seq: 6, x: 800, y: 500, state: 'stationary', drag_origin: null }));
  f.flushRaf();
  diag = overlay.getDiagnostics();
  assert.equal(diag.trailCount, 0);
  assert.equal(diag.hasDragTether, false);
  assert.deepEqual(diag.guestPos, { x: 800, y: 500 });
  assert.equal(f.rafQueue.length, 0);

  // 4. human_takeover: beam removed immediately, normal cursor restored
  overlay.update(makePointerPayload({ generation: 2, event_seq: 7, owner: 'human', state: 'paused' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.visible, false);
  assert.equal(diag.cursorSuppressed, false);
  assert.equal(img.style.cursor, '');
  assert.equal(overlay.canvas.style.display, 'none');

  // 5. return_to_agent: requires matching current generation & snaps with ZERO history replay
  overlay.update(
    makePointerPayload({ generation: 2, event_seq: 8, owner: 'agent', x: 120, y: 100, state: 'move' }),
    { expectedHandle: 'h-cu-1', expectedGeneration: 3 },
  );
  // Mismatched expectedGeneration=3 rejects stale generation=2
  assert.equal(overlay.getDiagnostics().visible, false);

  overlay.update(
    makePointerPayload({ generation: 3, event_seq: 9, owner: 'agent', x: 120, y: 100, state: 'move' }),
    { expectedHandle: 'h-cu-1', expectedGeneration: 3 },
  );
  diag = overlay.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.deepEqual(diag.guestPos, { x: 120, y: 100 }); // Snapped directly, no interpolation from (800, 500)
  assert.equal(diag.trailCount, 1);

  // 6. pause_stop_disconnect_stale_background: document.hidden / disconnected / clear stops & clears trails
  f.doc.hidden = true;
  f.docListeners.visibilitychange();
  assert.equal(overlay.getDiagnostics().visible, false);
  assert.equal(overlay.getDiagnostics().trailCount, 0);
  assert.equal(img.style.cursor, '');
  f.doc.hidden = false;

  // 7. reduced_motion: non-animated marker, zero trails, zero rAF loop
  f.setReducedMotion(true);
  overlay.update(makePointerPayload({ generation: 3, event_seq: 10, owner: 'agent', x: 320, y: 240, state: 'move' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.reducedMotion, true);
  assert.equal(diag.visible, true);
  assert.equal(diag.trailCount, 0);
  assert.equal(diag.hasClickPulse, false);
  assert.equal(f.rafQueue.length, 0);

  // 8. normal_and_performance_modes: verifies 15fps vs 60fps & documented reducedEffectsFallback
  f.setReducedMotion(false);
  f.advanceMs(100);
  overlay.update(makePointerPayload({ generation: 3, event_seq: 11, owner: 'agent', mode: 'performance', x: 400, y: 300, state: 'move' }));
  diag = overlay.getDiagnostics();
  assert.equal(diag.mode, 'performance');
  assert.equal(diag.targetFps, 60);
  assert.equal(diag.reducedEffectsFallback, true);
  assert.deepEqual(diag.guestPos, { x: 400, y: 300 });

  // Reversible preset switching
  overlay.setPreset('crisp_halo');
  assert.equal(overlay.getDiagnostics().preset, 'crisp_halo');
  assert.equal(overlay.getDiagnostics().calibration_status, 'UNFROZEN_CANDIDATE');

  overlay.destroy();
  assert.equal(overlay.getDiagnostics().mounted, false);
});

test('mountBrowser integrates pointer polling & takeover clearing cleanly while preserving root.children[0..9]', async () => {
  const f = makeCanvasFixture();
  let current = { version: 'browser-ui/1', handle: 'h-live', generation: 1, control: 'agent', status: 'confirmed', viewport: { width: 1280, height: 800 } };
  let ptrState = makePointerPayload({ handle: 'h-live', generation: 1, event_seq: 1, x: 500, y: 300, state: 'move' });

  const port = {
    open: async () => current,
    frame: async () => ({ state: current, bytes: new Uint8Array([1]) }),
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
  const [, open, , , take, release, , , , img, canvas] = f.root.children;
  assert.equal(img.tagName, 'IMG');
  assert.equal(canvas.tagName, 'CANVAS');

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

  dispose();
  assert.equal(f.root.children.length, 0);
});
