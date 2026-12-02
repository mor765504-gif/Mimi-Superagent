import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { fileURLToPath } from 'node:url';

import {
  HISTORY_MS,
  IDLE_MS,
  LIGHT_SURFACE_STATUS,
  REAR_PX,
  createSweep05Renderer,
  geometryFromSamples,
  renderSweep05FromSamples,
  renderSweep05ToImageData,
} from '../web/shared/optical/sweep05-v45.js';
import {
  CALIBRATION_STATUS,
  OPTICAL_MODEL,
  POINTER_AUTHORITY_CONFIG,
  WAITING_USER_CONFIRMATION,
  mountPointerOverlay,
} from '../web/shared/browser_runtime/pointer-beam.js';
import { validPointerBatch } from '../web/shared/browser_runtime/port.js';
import {
  beam,
  getActiveBeamCount,
  resetBeamHistory,
} from '../web/shared/workshop/beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');
const SWEEP05_DIR = path.join(REPO_ROOT, 'docs/design-authority/optical-motion-v4/continuous-sweep-05');

function resolvePythonBin() {
  const candidates = [
    '/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python',
    process.env.PYTHON,
    'python3',
  ].filter(Boolean);
  for (const bin of candidates) {
    try {
      execFileSync(bin, ['-c', 'import numpy, PIL'], { stdio: 'ignore' });
      return bin;
    } catch {}
  }
  return null;
}

function makeCanvasDomEnv({ dpr = 1, rect = { left: 0, top: 0, width: 620, height: 300 }, reducedMotion = false } = {}) {
  let nowMs = 1000;
  let rafSeq = 0;
  const rafQueue = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  const mediaListeners = new Set();
  const mutationObservers = [];
  let isReduced = reducedMotion;

  const canvasOps = [];

  class FakeContext2d {
    constructor(canvas) {
      this.canvas = canvas;
    }
    createImageData(w, h) {
      return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) };
    }
    putImageData(imgData, dx, dy, dirtyX, dirtyY, dirtyW, dirtyH) {
      canvasOps.push({ op: 'putImageData', dx, dy, dirtyX, dirtyY, dirtyW, dirtyH, bufW: imgData.width, bufH: imgData.height });
    }
    clearRect(x, y, w, h) {
      canvasOps.push({ op: 'clearRect', x, y, w, h });
    }
  }

  class FakeElement {
    constructor(tag, doc) {
      this.tagName = tag.toUpperCase();
      this.ownerDocument = doc;
      this.children = [];
      this.parentElement = null;
      this.attributes = new Map();
      this.style = {};
      this.dataset = {};
      this.isConnected = false;
      this.width = 0;
      this.height = 0;
      this._rect = { ...rect, right: rect.left + rect.width, bottom: rect.top + rect.height };
      this._ctx = this.tagName === 'CANVAS' ? new FakeContext2d(this) : null;
    }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    removeAttribute(k) { this.attributes.delete(k); }
    getContext(kind) { return kind === '2d' ? this._ctx : null; }
    append(...nodes) {
      for (const n of nodes) {
        n.parentElement = this;
        const mark = (x, s) => { x.isConnected = s; for (const c of x.children) mark(c, s); };
        mark(n, this.tagName === 'BODY' || this.isConnected);
        this.children.push(n);
      }
    }
    appendChild(n) { this.append(n); return n; }
    remove() {
      if (this.parentElement) {
        const idx = this.parentElement.children.indexOf(this);
        if (idx >= 0) this.parentElement.children.splice(idx, 1);
      }
      this.parentElement = null;
      this.isConnected = false;
    }
    getBoundingClientRect() { return { ...this._rect }; }
    addEventListener() {}
    removeEventListener() {}
  }

  const doc = {
    hidden: false,
    documentElement: {
      dataset: { theme: 'dark', colorTheme: 'quiet-violet' },
      clientWidth: 1280,
      clientHeight: 800,
    },
    body: null,
    defaultView: null,
    createElement: tag => new FakeElement(tag, doc),
    createElementNS: (_ns, tag) => new FakeElement(tag, doc),
    addEventListener: (t, fn) => {
      if (!docListeners.has(t)) docListeners.set(t, new Set());
      docListeners.get(t).add(fn);
    },
    removeEventListener: (t, fn) => docListeners.get(t)?.delete(fn),
    dispatchEvent: ev => { for (const fn of docListeners.get(ev.type) || []) fn(ev); },
  };
  doc.body = new FakeElement('body', doc);
  doc.body.isConnected = true;

  const media = {
    get matches() { return isReduced; },
    addEventListener: (_k, fn) => mediaListeners.add(fn),
    removeEventListener: (_k, fn) => mediaListeners.delete(fn),
  };

  class FakeMutationObserver {
    constructor(cb) { this.cb = cb; this.targets = []; mutationObservers.push(this); }
    observe(target, opts) { this.targets.push({ target, opts }); }
    disconnect() { this.targets = []; }
    trigger() { this.cb([]); }
  }

  const win = {
    innerWidth: 1280,
    innerHeight: 800,
    devicePixelRatio: dpr,
    performance: { now: () => nowMs },
    matchMedia: q => (q.includes('prefers-reduced-motion') ? media : { matches: true, addEventListener() {}, removeEventListener() {} }),
    getComputedStyle: el => ({ position: el.style?.position || 'static' }),
    MutationObserver: FakeMutationObserver,
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: fn => { const id = ++rafSeq; rafQueue.set(id, fn); return id; },
    cancelAnimationFrame: id => { rafQueue.delete(id); },
    addEventListener: (t, fn) => {
      if (!winListeners.has(t)) winListeners.set(t, new Set());
      winListeners.get(t).add(fn);
    },
    removeEventListener: (t, fn) => winListeners.get(t)?.delete(fn),
    setTimeout,
    clearTimeout,
  };
  doc.defaultView = win;

  return {
    doc,
    win,
    canvasOps,
    mutationObservers,
    now: () => nowMs,
    setNow: ms => { nowMs = ms; },
    advance: ms => { nowMs += ms; },
    pendingRafs: () => rafQueue.size,
    stepRaf: (dtMs = 16) => {
      nowMs += dtMs;
      const batch = [...rafQueue.entries()];
      rafQueue.clear();
      for (const [, fn] of batch) fn(nowMs);
    },
    setReducedMotion: v => { isReduced = Boolean(v); for (const fn of mediaListeners) fn(); },
  };
}

function compositeOverDarkBg(roi, image, width, height, bg = [25, 23, 30]) {
  const out = new Uint8Array(width * height * 3);
  for (let i = 0; i < width * height; i++) {
    out[i * 3] = bg[0];
    out[i * 3 + 1] = bg[1];
    out[i * 3 + 2] = bg[2];
  }
  const src = image.data;
  const stride = image.width * 4;
  for (let row = 0; row < roi.height; row++) {
    const y = roi.y + row;
    const roff = row * stride;
    for (let col = 0; col < roi.width; col++) {
      const x = roi.x + col;
      const soff = roff + col * 4;
      const a = src[soff + 3];
      if (a > 0) {
        const doff = (y * width + x) * 3;
        out[doff] = ((a * src[soff] + (255 - a) * bg[0] + 127) / 255) | 0;
        out[doff + 1] = ((a * src[soff + 1] + (255 - a) * bg[1] + 127) / 255) | 0;
        out[doff + 2] = ((a * src[soff + 2] + (255 - a) * bg[2] + 127) / 255) | 0;
      }
    }
  }
  return out;
}

test('1. Frozen Continuous Sweep 05 reference files match authority Git blobs', () => {
  const expectedBlobs = {
    'reference.py': 'ac1bb69c07dc4fec5dfa7218bfbf10c533b18cc1',
    'parameters.json': '9bcd9e77829edffe0d808d95e6469cef837c1106',
  };
  for (const [name, expected] of Object.entries(expectedBlobs)) {
    const abs = path.join(SWEEP05_DIR, name);
    assert.ok(fs.existsSync(abs), `missing ${name}`);
    const actual = execFileSync('git', ['-C', REPO_ROOT, 'hash-object', abs], { encoding: 'utf8' }).trim();
    assert.equal(actual, expected, `${name} blob mismatch`);
  }
});

test('2. Pixel accuracy vs reference.py (MAE <= 0.15/255, max_fraction_pixels_gt4 <= 0.0005) & warm P95 <= 2.0ms', () => {
  const pythonBin = resolvePythonBin();
  assert.ok(pythonBin, 'Python with numpy + PIL is required to verify reference.py parity');

  const times = [0, 200, 600, 800, 1200, 1600, 2100];
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'sweep05-ref-'));
  try {
    const pyScript = `
import sys, types, math, json
from pathlib import Path
numba_mod = types.ModuleType("numba")
def njit(*args, **kwargs):
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]
    return lambda fn: fn
numba_mod.njit = njit
numba_mod.prange = range
numba_mod.set_num_threads = lambda n: None
numba_mod.config = types.SimpleNamespace(NUMBA_NUM_THREADS=4)
sys.modules["numba"] = numba_mod
sys.path.insert(0, ${JSON.stringify(SWEEP05_DIR)})
import reference as ref
import numpy as np

out = []
for t in ${JSON.stringify(times)}:
    p = ref.pos(t, ref.ARC, ref.PATH)
    p1 = ref.pos(t - 0.5, ref.ARC, ref.PATH)
    p2 = ref.pos(t - 1.0, ref.ARC, ref.PATH)
    v = (p - p1) / 0.5
    a = (p - 2 * p1 + p2) / 0.25
    pts = [p.tolist()]
    tt = math.floor(t - 1e-6)
    while tt > t - 220.001:
        pts.append(ref.pos(tt, ref.ARC, ref.PATH).tolist())
        tt -= 1
    out.append({
        "t": t,
        "p": p.tolist(),
        "v": v.tolist(),
        "a": a.tolist(),
        "pts": [c for pt in pts for c in pt],
        "violet": np.array(ref.render(t, "violet"), dtype=np.uint8).tobytes().hex(),
        "blue": np.array(ref.render(t, "blue"), dtype=np.uint8).tobytes().hex(),
    })
Path(${JSON.stringify(path.join(tmpDir, 'ref.json'))}).write_text(json.dumps(out))
`;
    execFileSync(pythonBin, ['-B', '-c', pyScript], { env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } });
    const samples = JSON.parse(fs.readFileSync(path.join(tmpDir, 'ref.json'), 'utf8'));

    const W = 620, H = 300;
    for (const theme of ['violet', 'blue']) {
      let maxMae = 0;
      let maxGt4 = 0;
      for (const s of samples) {
        const refBuf = Buffer.from(s[theme], 'hex');
        const pts = Float64Array.from(s.pts);
        const { image, roi } = renderSweep05FromSamples(s.p, s.v, s.a, pts, { width: W, height: H, dpr: 1, theme });
        const outRgb = compositeOverDarkBg(roi, image, W, H);
        let sumAbs = 0;
        let gt4 = 0;
        for (let k = 0; k < W * H * 3; k++) sumAbs += Math.abs(outRgb[k] - refBuf[k]);
        for (let px = 0; px < W * H; px++) {
          const k = px * 3;
          const d = Math.max(
            Math.abs(outRgb[k] - refBuf[k]),
            Math.abs(outRgb[k + 1] - refBuf[k + 1]),
            Math.abs(outRgb[k + 2] - refBuf[k + 2]),
          );
          if (d > 4) gt4++;
        }
        const mae = sumAbs / (W * H * 3);
        const fracGt4 = gt4 / (W * H);
        maxMae = Math.max(maxMae, mae);
        maxGt4 = Math.max(maxGt4, fracGt4);
      }
      assert.ok(maxMae <= 0.15, `${theme} MAE ${maxMae} exceeded 0.15/255`);
      assert.ok(maxGt4 <= 0.0005, `${theme} fraction >4 delta ${maxGt4} exceeded 0.0005`);
    }

    // Warm internal compute benchmark (geometryFromSamples + renderSweep05ToImageData)
    const state = createSweep05Renderer(222);
    const image = { width: W, height: H, data: new Uint8ClampedArray(W * H * 4) };
    const ptsList = samples.map(s => Float64Array.from(s.pts));
    for (let w = 0; w < 5; w++) {
      for (let i = 0; i < samples.length; i++) {
        geometryFromSamples(samples[i].p, samples[i].v, samples[i].a, ptsList[i], ptsList[i].length / 2, state.geometry, state.arc);
        renderSweep05ToImageData(state, image, W, H, 1, 'violet', 1);
      }
    }
    const durations = [];
    for (let r = 0; r < 20; r++) {
      for (let i = 0; i < samples.length; i++) {
        const t0 = performance.now();
        geometryFromSamples(samples[i].p, samples[i].v, samples[i].a, ptsList[i], ptsList[i].length / 2, state.geometry, state.arc);
        renderSweep05ToImageData(state, image, W, H, 1, 'violet', 1);
        durations.push(performance.now() - t0);
      }
    }
    durations.sort((a, b) => a - b);
    const p95 = durations[Math.ceil(durations.length * 0.95) - 1];
    assert.ok(p95 <= 2.0, `Warm internal compute P95 ${p95.toFixed(3)}ms exceeded 2.0ms`);
    assert.ok(state.coeffCacheHits > 0, 'Expected coefficient cache hits during warm loop');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('3. pointer-beam.js supports browser-pointer-batch/1 & browser-pointer/1, zero lag, click 0.18/170ms, light WAIT status, zero idle rAF', () => {
  assert.equal(OPTICAL_MODEL, 'v4.5-continuous-sweep-05');
  assert.equal(CALIBRATION_STATUS, 'FROZEN_SWEEP05_AUTHORITY');
  assert.equal(WAITING_USER_CONFIRMATION, true);
  assert.equal(LIGHT_SURFACE_STATUS, 'WAIT_USER_VISUAL_CONFIRM');
  assert.equal(HISTORY_MS, 220);
  assert.equal(REAR_PX, 330);
  assert.equal(IDLE_MS, 25);
  assert.equal(POINTER_AUTHORITY_CONFIG.position_lag_ms, 0);
  assert.equal(POINTER_AUTHORITY_CONFIG.orientation_lag_ms, 0);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_tighten_ratio, 0.18);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_ref_ms, 170);

  const env = makeCanvasDomEnv({ dpr: 1, rect: { left: 0, top: 0, width: 620, height: 300 } });
  const root = env.doc.createElement('div');
  const img = env.doc.createElement('img');
  root.append(img);
  env.doc.body.append(root);
  env.doc.documentElement.dataset.displayNominalRefreshHz = '120';

  const ov = mountPointerOverlay({ root, img, win: env.win, doc: env.doc });

  // Batch ingestion with observed_execution + presentation_interpolated filtering
  ov.ingestEvents({
    version: 'browser-pointer-batch/1',
    handle: 'h-b1',
    generation: 1,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: true,
    mode: 'normal',
    viewport: { width: 620, height: 300 },
    guest_cursor_suppressed: true,
    events: [
      { seq: 1, monotonic_ms: 1000, timestamp_ms: 1700000001000, source_kind: 'observed_execution', owner: 'agent', connected: true, scene_generation: 1, window_generation: 1, x: 100, y: 150, state: 'move', confirmed: true },
      { seq: 2, monotonic_ms: 1008, timestamp_ms: 1700000001008, source_kind: 'observed_execution', owner: 'agent', connected: true, scene_generation: 1, window_generation: 1, x: 120, y: 150, state: 'move', confirmed: true },
      { seq: 3, monotonic_ms: 1016, timestamp_ms: 1700000001016, source_kind: 'observed_execution', owner: 'agent', connected: true, scene_generation: 1, window_generation: 1, x: 140, y: 150, state: 'move', confirmed: true },
      { seq: 4, monotonic_ms: 1020, timestamp_ms: 1700000001020, source_kind: 'presentation_interpolated', owner: 'agent', connected: true, scene_generation: 1, window_generation: 1, x: 500, y: 250, state: 'move', confirmed: false },
    ],
  });

  let diag = ov.getDiagnostics();
  assert.equal(diag.visible, true);
  assert.equal(diag.positionLagMs, 0);
  assert.equal(diag.orientationLagMs, 0);
  assert.equal(diag.lightSurfaceStatus, 'WAIT_USER_VISUAL_CONFIRM');
  assert.equal(diag.displayNominalRefreshHz, 120);
  assert.equal(diag.ignoredInterpolation, 1);
  assert.deepEqual(diag.guestPos, { x: 140, y: 150 });
  assert.ok(diag.q > 0.5, `Expected moving expansion on batch, got q=${diag.q}`);
  assert.ok(env.canvasOps.some(op => op.op === 'putImageData'), 'Expected putImageData call');

  // After > 25ms idle timeout, rAF settles to rest q=0 and stops completely (0 idle callbacks)
  env.stepRaf(16);
  env.stepRaf(16);
  diag = ov.getDiagnostics();
  assert.equal(diag.q, 0);
  assert.equal(diag.rafActive, false);
  assert.equal(diag.idleContinuousCallbacks, 0);
  assert.equal(env.pendingRafs(), 0);

  // Confirmed click tightens by 0.18 over 170ms (scale=0.82 at 85ms, 1.0 at 170ms) with 0 extra rings
  // Even if first rAF vsync timestamp trails performance.now() by a few ms, click pulse must NOT cancel.
  ov.ingestEvents({
    version: 'browser-pointer-batch/1',
    handle: 'h-b1',
    generation: 1,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: true,
    viewport: { width: 620, height: 300 },
    guest_cursor_suppressed: true,
    events: [
      { seq: 5, monotonic_ms: 1060, source_kind: 'observed_execution', owner: 'agent', connected: true, scene_generation: 1, window_generation: 1, x: 140, y: 150, state: 'click', action_id: 'clk-1', confirmed: true },
    ],
  });
  env.stepRaf(-4);
  assert.equal(env.pendingRafs(), 1, 'rAF must stay scheduled when first vsync ts precedes performance.now()');
  env.stepRaf(89);
  diag = ov.getDiagnostics();
  assert.ok(Math.abs(diag.scale - 0.82) < 1e-6, `Expected 0.82 scale at 85ms peak, got ${diag.scale}`);
  assert.equal(diag.hasClickRing, false);
  assert.equal(diag.hasFocusDot, false);
  env.stepRaf(85);
  assert.equal(ov.getDiagnostics().scale, 1);
  assert.equal(ov.getDiagnostics().rafActive, false);
  assert.equal(ov.getDiagnostics().idleContinuousCallbacks, 0);

  // Legacy browser-pointer/1 compatibility on same session
  env.advance(50);
  ov.update({
    version: 'browser-pointer/1',
    handle: 'h-b1',
    generation: 1,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: true,
    viewport: { width: 620, height: 300 },
    guest_cursor_suppressed: true,
    event_seq: 6,
    timestamp_ms: env.now(),
    pointer: { x: 300, y: 180, state: 'move', button_down: false, drag_origin: null, action_id: 'leg-1', confirmed: true },
  });
  assert.deepEqual(ov.getDiagnostics().guestPos, { x: 300, y: 180 });

  // Light surface marks WAIT_USER_VISUAL_CONFIRM and keeps shared palette/geometry
  ov.setTheme('blue', false);
  diag = ov.getDiagnostics();
  assert.equal(diag.theme, 'blue');
  assert.equal(diag.dark, false);
  assert.equal(diag.lightSurfaceStatus, 'WAIT_USER_VISUAL_CONFIRM');

  // Disconnect clears immediately with no stale replay
  ov.update({
    version: 'browser-pointer/1',
    handle: 'h-b1',
    generation: 1,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: false,
    viewport: { width: 620, height: 300 },
    guest_cursor_suppressed: false,
    event_seq: 7,
    timestamp_ms: env.now(),
    pointer: { x: 300, y: 180, state: 'disconnected', button_down: false, drag_origin: null, action_id: 'disc-1', confirmed: true },
  });
  assert.equal(ov.getDiagnostics().visible, false);
  assert.equal(env.pendingRafs(), 0);

  // Strict production wire schema: validPointerBatch events inherit owner/connected from batch envelope
  const wireBatch = {
    version: 'browser-pointer-batch/1',
    handle: 'h-wire-1',
    generation: 2,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: true,
    mode: 'normal',
    viewport: { width: 620, height: 300 },
    guest_cursor_suppressed: true,
    event_seq: 2,
    timestamp_ms: 1700000002010,
    monotonic_ms: 2010,
    dropped_move_count: 0,
    pointer: { x: 240, y: 160, state: 'move', button_down: false, drag_origin: null, action_id: 'w-2', confirmed: true },
    events: [
      { seq: 1, monotonic_ms: 2000, timestamp_ms: 1700000002000, scene_generation: 1, window_generation: 1, source_kind: 'observed_execution', x: 180, y: 160, state: 'move', button_down: false, drag_origin: null, action_id: 'w-1', confirmed: true },
      { seq: 2, monotonic_ms: 2010, timestamp_ms: 1700000002010, scene_generation: 1, window_generation: 1, source_kind: 'observed_execution', x: 240, y: 160, state: 'move', button_down: false, drag_origin: null, action_id: 'w-2', confirmed: true },
    ],
  };
  assert.equal(validPointerBatch(wireBatch), true, 'Expected strict production batch to satisfy validPointerBatch');
  ov.ingestEvents(wireBatch);
  const wireDiag = ov.getDiagnostics();
  assert.equal(wireDiag.visible, true, 'Expected overlay visible for strict wire browser-pointer-batch/1');
  assert.deepEqual(wireDiag.guestPos, { x: 240, y: 160 });
  assert.ok(wireDiag.q > 0.2, `Expected motion expansion for strict wire batch, got q=${wireDiag.q}`);

  // Monotonic scene_generation advance on same window preserves motion velocity & click pulse
  const nextSceneMove = {
    ...wireBatch,
    scene_generation: 3,
    event_seq: 3,
    timestamp_ms: 1700000002020,
    monotonic_ms: 2020,
    pointer: { x: 320, y: 160, state: 'move', button_down: false, drag_origin: null, action_id: 'w-3', confirmed: true },
    events: [
      { seq: 3, monotonic_ms: 2020, timestamp_ms: 1700000002020, scene_generation: 3, window_generation: 1, source_kind: 'observed_execution', x: 320, y: 160, state: 'move', button_down: false, drag_origin: null, action_id: 'w-3', confirmed: true },
    ],
  };
  ov.ingestEvents(nextSceneMove);
  assert.ok(ov.getDiagnostics().q > 0.3, 'Monotonic scene_generation advance on same window must preserve sweep velocity');
  const clickWithObserveBump = {
    ...wireBatch,
    scene_generation: 5,
    event_seq: 4,
    timestamp_ms: 1700000002030,
    monotonic_ms: 2030,
    pointer: { x: 320, y: 160, state: 'click', button_down: false, drag_origin: null, action_id: 'w-ck', confirmed: true },
    events: [
      { seq: 4, monotonic_ms: 2030, timestamp_ms: 1700000002030, scene_generation: 4, window_generation: 1, source_kind: 'observed_execution', x: 320, y: 160, state: 'click', button_down: false, drag_origin: null, action_id: 'w-ck', confirmed: true },
    ],
  };
  ov.ingestEvents(clickWithObserveBump);
  assert.equal(ov.getDiagnostics().hasClickPulse, true, 'Confirmed click must not be dropped when observe advances scene_generation');
  // Window navigation clears history immediately so zero stale trail crosses pages
  ov.ingestEvents({
    ...wireBatch,
    scene_generation: 6,
    window_generation: 2,
    event_seq: 5,
    timestamp_ms: 1700000002040,
    monotonic_ms: 2040,
    pointer: { x: 100, y: 100, state: 'move', button_down: false, drag_origin: null, action_id: 'w-nav', confirmed: true },
    events: [
      { seq: 5, monotonic_ms: 2040, timestamp_ms: 1700000002040, scene_generation: 6, window_generation: 2, source_kind: 'observed_execution', x: 100, y: 100, state: 'move', button_down: false, drag_origin: null, action_id: 'w-nav', confirmed: true },
    ],
  });
  assert.equal(ov.getDiagnostics().observedHistorySamples, 1, 'window_generation advance must reset prior page trail');
  ov.destroy();
});

test('4. V4.1 Workshop beam.js stops hidden-Web CPU when nativeBeamActive=true or document.hidden without changing V4.1 geometry', () => {
  resetBeamHistory();
  const env = makeCanvasDomEnv();
  const a = env.doc.createElement('button');
  const b = env.doc.createElement('div');
  a._rect = { left: 20, top: 200, right: 80, bottom: 230, width: 60, height: 30 };
  b._rect = { left: 420, top: 100, right: 480, bottom: 130, width: 60, height: 30 };
  env.doc.body.append(a, b);

  // When nativeBeamActive is already true, beam() does not allocate SVG or start rAF
  env.doc.documentElement.dataset.nativeBeamActive = 'true';
  assert.equal(beam(a, b, 0, undefined, { event_id: 'nb-1' }), null);
  assert.equal(getActiveBeamCount(), 0);
  assert.equal(env.pendingRafs(), 0);

  // When nativeBeamActive becomes true mid-flight, active V4.1 beam cleans up and stops rAF
  env.doc.documentElement.dataset.nativeBeamActive = 'false';
  const svg = beam(a, b, 0, undefined, { event_id: 'nb-2' });
  assert.ok(svg);
  assert.equal(getActiveBeamCount(), 1);
  assert.ok(env.pendingRafs() > 0);

  env.doc.documentElement.dataset.nativeBeamActive = 'true';
  for (const obs of env.mutationObservers) obs.trigger();
  assert.equal(getActiveBeamCount(), 0);
  assert.equal(env.pendingRafs(), 0);

  // When document.hidden is true on tick, active flight cleans up cleanly
  env.doc.documentElement.dataset.nativeBeamActive = 'false';
  const svg2 = beam(a, b, 0, undefined, { event_id: 'nb-3' });
  assert.ok(svg2);
  env.doc.hidden = true;
  env.stepRaf(16);
  assert.equal(getActiveBeamCount(), 0);
  assert.equal(env.pendingRafs(), 0);
  resetBeamHistory();
});

test('5. mac/Mimi.swift uses unified single-WKWebView B-shell and permanently excludes legacy A-shell classes', () => {
  const swiftSrc = fs.readFileSync(path.join(REPO_ROOT, 'mac/Mimi.swift'), 'utf8');
  assert.match(swiftSrc, /func\s+buildUnifiedDesktopWindow\s*\(/);
  assert.match(swiftSrc, /class\s+MimiWorkshopWindowController\s*:/);
  assert.equal(swiftSrc.includes('MimiNativeBeamOverlayView'), false);
  assert.equal(swiftSrc.includes('MimiSidebarViewController'), false);
  assert.equal(swiftSrc.includes('backstageConsoleWeb'), false);
});
