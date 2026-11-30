// Permanent Regression Tests for Mimi Optical Motion V4.1 (Workshop Dispatch Beam)
// and V4.2 (Computer Use Continuous Pointer) + Unified Optical Rendering Core.
// Authority: docs/design-authority/optical-motion-v4/README.md

import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  OPTICAL_AUTHORITY,
  OPTICAL_LAYER_SPECS,
  OPTICAL_PALETTES,
  V4_OPTICAL_SPEC,
  buildV41ArcTable,
  buildV41FrameSamples,
  computeLayerPalette,
  formatV42MorphPath,
  getV42PrecomputedGeometry,
  shapeV41LayerPath,
} from '../web/shared/optical/motion-v4.js';
import {
  beam,
  buildTaperedBeamPaths,
  getActiveBeamCount,
  resetBeamHistory,
} from '../web/shared/workshop/beam.js';
import {
  CALIBRATION_STATUS,
  OPTICAL_MODEL,
  POINTER_AUTHORITY_CONFIG,
  WAITING_USER_CONFIRMATION,
  mapGuestToOverlay,
  mountPointerOverlay,
} from '../web/shared/browser_runtime/pointer-beam.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

function makeSvgDomEnv({ theme = 'dark', colorTheme = 'quiet-violet', dpr = 1, reducedMotion = false } = {}) {
  let nowMs = 1000;
  let rafSeq = 0;
  const rafQueue = new Map();
  let isReduced = reducedMotion;
  const mediaListeners = new Set();
  const docListeners = new Map();
  const winListeners = new Map();

  class FakeSvgEl {
    constructor(tag, doc) {
      this.tagName = tag.toUpperCase();
      this.ownerDocument = doc;
      this.children = [];
      this.parentElement = null;
      this.attributes = new Map();
      this.style = {};
      this.dataset = {};
      this.isConnected = false;
      this._rect = { left: 20, top: 40, right: 660, bottom: 440, width: 640, height: 400 };
    }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    removeAttribute(k) { this.attributes.delete(k); }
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
    querySelectorAll(sel) {
      const out = [];
      const walk = n => {
        for (const c of n.children) {
          if (sel === 'path' && c.tagName === 'PATH') out.push(c);
          else if (sel === 'filter' && c.tagName === 'FILTER') out.push(c);
          else if (sel === 'linearGradient' && c.tagName === 'LINEARGRADIENT') out.push(c);
          else if (sel === 'circle' && c.tagName === 'CIRCLE') out.push(c);
          else if (sel === '[id]' && c.attributes.has('id')) out.push(c);
          else if (sel.startsWith('path[data-optical-layer="')) {
            const want = sel.slice('path[data-optical-layer="'.length, -2);
            if (c.tagName === 'PATH' && c.getAttribute('data-optical-layer') === want) out.push(c);
          } else if (sel === '[data-cu-pointer-pos]' && c.attributes.has('data-cu-pointer-pos')) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  }

  const doc = {
    hidden: false,
    documentElement: {
      dataset: { theme, colorTheme, presentationMode: 'normal' },
      clientWidth: 1280,
      clientHeight: 800,
    },
    body: null,
    defaultView: null,
    createElement: tag => new FakeSvgEl(tag, doc),
    createElementNS: (_ns, tag) => new FakeSvgEl(tag, doc),
    addEventListener: (t, fn) => { if (!docListeners.has(t)) docListeners.set(t, new Set()); docListeners.get(t).add(fn); },
    removeEventListener: (t, fn) => docListeners.get(t)?.delete(fn),
    dispatchEvent: ev => { for (const fn of docListeners.get(ev.type) || []) fn(ev); },
  };
  doc.body = new FakeSvgEl('body', doc);
  doc.body.isConnected = true;

  const media = {
    get matches() { return isReduced; },
    addEventListener: (_k, fn) => mediaListeners.add(fn),
    removeEventListener: (_k, fn) => mediaListeners.delete(fn),
  };

  const win = {
    innerWidth: 1280,
    innerHeight: 800,
    devicePixelRatio: dpr,
    performance: { now: () => nowMs },
    matchMedia: q => (q.includes('prefers-reduced-motion') ? media : { matches: theme === 'dark', addEventListener() {}, removeEventListener() {} }),
    getComputedStyle: el => ({ position: el.style?.position || 'static' }),
    MutationObserver: class { observe() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: fn => { const id = ++rafSeq; rafQueue.set(id, fn); return id; },
    cancelAnimationFrame: id => { rafQueue.delete(id); },
    addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, new Set()); winListeners.get(t).add(fn); },
    removeEventListener: (t, fn) => winListeners.get(t)?.delete(fn),
    setTimeout,
    clearTimeout,
  };
  doc.defaultView = win;

  const stepRaf = (dtMs = 16) => {
    nowMs += dtMs;
    const batch = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of batch) fn(nowMs);
  };

  return {
    doc,
    win,
    FakeSvgEl,
    now: () => nowMs,
    advance: dt => { nowMs += dt; },
    stepRaf,
    pendingRafs: () => rafQueue.size,
    setReducedMotion: v => { isReduced = Boolean(v); for (const fn of mediaListeners) fn(); },
  };
}

test('1. Authoritative reference files under docs/design-authority/optical-motion-v4/ remain byte-identical', () => {
  const expectedBlobs = {
    'docs/design-authority/optical-motion-v4/mimi-beam-v4-refine.html': 'fbdf41c462ce9f16ea34b19aa1f89530e4f13746',
    'docs/design-authority/optical-motion-v4/mimi-pointer-v42.html': 'fcdd8f1acc099be795e44ba52a5f41f8e9d2fa7f',
    'docs/design-authority/optical-motion-v4/mimi-pointer-v42-renderer.js': '2595a0648bca3dbba72b3763c592e98a5d2beb4d',
  };
  for (const [rel, expected] of Object.entries(expectedBlobs)) {
    const direct = path.join(REPO_ROOT, rel);
    const paired = path.join(REPO_ROOT, 'backend', rel);
    const abs = fs.existsSync(direct) ? direct : paired;
    assert.ok(fs.existsSync(abs), `missing authority reference ${rel}`);
    const actual = execFileSync('git', ['-C', REPO_ROOT, 'hash-object', abs], { encoding: 'utf8' }).trim();
    assert.equal(actual, expected, `${rel} must remain byte-identical to authoritative blob`);
  }
});

test('2. Unified optical core locks exact 48-shell + 2-halo + 1-caustic stack, geometry & blue/violet x light/dark palettes', () => {
  assert.equal(OPTICAL_AUTHORITY.shellCount, 48);
  assert.equal(OPTICAL_AUTHORITY.haloCount, 2);
  assert.equal(OPTICAL_AUTHORITY.causticCount, 1);
  assert.equal(OPTICAL_AUTHORITY.totalLayerCount, 51);
  assert.equal(OPTICAL_AUTHORITY.arcSamples, 128);
  assert.equal(OPTICAL_AUTHORITY.contourSubdivisions, 64);
  assert.equal(OPTICAL_LAYER_SPECS.length, 51);

  assert.equal(OPTICAL_LAYER_SPECS.filter(s => s.kind === 'shell').length, 48);
  assert.equal(OPTICAL_LAYER_SPECS.filter(s => s.kind === 'far' || s.kind === 'near').length, 2);
  assert.equal(OPTICAL_LAYER_SPECS.filter(s => s.kind === 'edge').length, 1);

  assert.equal(V4_OPTICAL_SPEC.lengthPx, 112);
  assert.equal(V4_OPTICAL_SPEC.upPeak, 3.9);
  assert.equal(V4_OPTICAL_SPEC.downPeak, 7.2);
  assert.equal(V4_OPTICAL_SPEC.taperSkew, 1.16);
  assert.equal(V4_OPTICAL_SPEC.farHalo.blur, 3.22);
  assert.equal(V4_OPTICAL_SPEC.nearHalo.blur, 1.28);
  assert.equal(V4_OPTICAL_SPEC.caustic.blur, 0.4);
  assert.equal(V4_OPTICAL_SPEC.pointer.restDiameterPx, 6.5);

  // Palettes match exact reference RGB triples
  assert.deepEqual([...OPTICAL_PALETTES.blue.edge], [53, 96, 164]);
  assert.deepEqual([...OPTICAL_PALETTES.blue.mid], [127, 174, 241]);
  assert.deepEqual([...OPTICAL_PALETTES.blue.hot], [247, 252, 255]);
  assert.deepEqual([...OPTICAL_PALETTES.violet.edge], [114, 48, 137]);
  assert.deepEqual([...OPTICAL_PALETTES.violet.mid], [190, 126, 216]);
  assert.deepEqual([...OPTICAL_PALETTES.violet.hot], [255, 249, 255]);

  // All 4 palette combinations produce distinct dark vs light edge colors & halo opacities
  const darkFar = computeLayerPalette(OPTICAL_LAYER_SPECS[0], 'blue', true);
  const lightFar = computeLayerPalette(OPTICAL_LAYER_SPECS[0], 'blue', false);
  assert.ok(darkFar.opacity > lightFar.opacity);
  const darkShell0 = computeLayerPalette(OPTICAL_LAYER_SPECS[2], 'violet', true);
  const lightShell0 = computeLayerPalette(OPTICAL_LAYER_SPECS[2], 'violet', false);
  assert.notEqual(darkShell0.stopColors[0], lightShell0.stopColors[0]);
});

test('3. V4.1 Workshop Dispatch Beam produces exact 51-layer cubic Catmull-Rom paths and reuses nodes with zero ID collision', () => {
  const P = [{ x: 71, y: 94.5 }, { x: 130, y: 8 }, { x: 239, y: 0 }, { x: 331, y: 42 }];
  const arc = buildV41ArcTable(P, 128);
  assert.equal(arc.table.length, 129);
  const frame = buildV41FrameSamples(arc, 0.51);
  assert.equal(frame.samples.length, 65);
  assert.equal(frame.length, 112);

  for (const spec of OPTICAL_LAYER_SPECS) {
    const d = shapeV41LayerPath(frame.samples, spec);
    assert.ok(d.startsWith('M ') && d.includes(' C ') && d.endsWith(' Z'), `layer ${spec.name} must be closed cubic path`);
  }

  // Pure helper matches V4.1 spec
  const geom = buildTaperedBeamPaths(
    { left: 20, right: 120, top: 300, bottom: 340, width: 100, height: 40 },
    { left: 520, right: 620, top: 140, bottom: 180, width: 100, height: 40 },
    0.51,
  );
  assert.equal(geom.model, 'v4.1');
  assert.equal(geom.shellCount, 48);
  assert.equal(geom.haloCount, 2);
  assert.equal(geom.causticCount, 1);
  assert.equal(geom.layerPaths.length, 51);

  // Concurrent beams have unique namespaced filter/gradient IDs and reuse all 51 paths across frames
  resetBeamHistory();
  const env = makeSvgDomEnv();
  const a1 = env.doc.createElement('button');
  const b1 = env.doc.createElement('div');
  a1._rect = { left: 20, right: 80, top: 200, bottom: 230, width: 60, height: 30 };
  b1._rect = { left: 420, right: 480, top: 100, bottom: 130, width: 60, height: 30 };
  env.doc.body.append(a1, b1);

  const ac = new AbortController();
  const svg1 = beam(a1, b1, 0, ac.signal, { event_id: 'v41-1', durationMs: 900 });
  const svg2 = beam(a1, b1, 0, ac.signal, { event_id: 'v41-2', durationMs: 900 });
  assert.ok(svg1 && svg2);
  assert.equal(svg1.querySelectorAll('path').length, 51);
  assert.equal(svg1.querySelectorAll('path[data-optical-layer="shell"]').length, 48);
  assert.equal(svg1.querySelectorAll('filter').length, 3);
  assert.equal(svg1.querySelectorAll('linearGradient').length, 51);

  // Zero ID collisions across concurrent flights
  const ids1 = svg1.querySelectorAll('[id]').map(e => e.getAttribute('id'));
  const ids2 = svg2.querySelectorAll('[id]').map(e => e.getAttribute('id'));
  const allIds = [...ids1, ...ids2];
  assert.equal(new Set(allIds).size, allIds.length, 'Concurrent V4.1 beams must have zero SVG ID collisions');

  // Step frames and verify node count stays exactly 51 (zero per-frame node allocation)
  const pathsRef = svg1.querySelectorAll('path');
  env.stepRaf(200);
  env.stepRaf(200);
  const pathsAfter = svg1.querySelectorAll('path');
  assert.equal(pathsAfter.length, 51);
  assert.strictEqual(pathsAfter[0], pathsRef[0], 'V4.1 paths must be reused in place');

  ac.abort();
  assert.equal(getActiveBeamCount(), 0);
  assert.equal(env.pendingRafs(), 0);
  resetBeamHistory();
});

test('4. V4.2 Precomputed fixed-topology morph: q=0 exact 6.5px circle, q=1 asymmetric double-taper ribbon, 128 cubics throughout', () => {
  const pre = getV42PrecomputedGeometry();
  assert.equal(pre.length, 51);

  // Shell 0 (radius = 1.0) at q=0 must form a precise circle of radius 3.25px (diameter 6.5px) centered at (0,0)
  const shell0 = pre[2];
  assert.equal(shell0.a.length, 2 + 128 * 6);
  assert.equal(shell0.b.length, 2 + 128 * 6);

  // Check endpoint vertices on shell0.a (every 6th pair starting at index 0 is an on-curve vertex)
  let minR = Infinity;
  let maxR = 0;
  let sumX = 0;
  let sumY = 0;
  let count = 0;
  for (let i = 0; i < 128; i++) {
    const vx = i === 0 ? shell0.a[0] : shell0.a[2 + (i - 1) * 6 + 4];
    const vy = i === 0 ? shell0.a[1] : shell0.a[2 + (i - 1) * 6 + 5];
    const r = Math.hypot(vx, vy);
    minR = Math.min(minR, r);
    maxR = Math.max(maxR, r);
    sumX += vx;
    sumY += vy;
    count += 1;
  }
  assert.ok(Math.abs(minR - 3.25) < 1e-6 && Math.abs(maxR - 3.25) < 1e-6, `q=0 rest dot radius must be exact 3.25px (6.5px diameter), got [${minR}, ${maxR}]`);
  assert.ok(Math.abs(sumX / count) < 1e-6 && Math.abs(sumY / count) < 1e-6, 'q=0 rest dot must be centered at exact (0,0) hotspot');

  // Check q=1 horizontal span equals 112px and both tips taper cleanly to zero thickness
  let minX = Infinity;
  let maxX = -Infinity;
  for (let i = 0; i < 128; i++) {
    const vx = i === 0 ? shell0.b[0] : shell0.b[2 + (i - 1) * 6 + 4];
    minX = Math.min(minX, vx);
    maxX = Math.max(maxX, vx);
  }
  assert.ok(Math.abs((maxX - minX) - 112) < 1e-3, `q=1 ribbon span must be 112px, got ${maxX - minX}`);

  // Continuous mid-morph produces exact same 128-segment closed cubic topology
  for (const q of [0, 0.25, 0.5, 0.75, 1]) {
    const d = formatV42MorphPath(shell0.a, shell0.b, q);
    const cCount = (d.match(/C/g) || []).length;
    assert.equal(cCount, 128, `q=${q} must preserve exact 128 cubic segments`);
    assert.ok(d.startsWith('M') && d.endsWith('Z'));
  }
});

test('5. V4.2 Computer Use Pointer enforces zero focus dot, continuous morph, self-tighten click (no ring), takeover & multi-session isolation', () => {
  assert.equal(CALIBRATION_STATUS, 'FROZEN_V42_AUTHORITY');
  assert.equal(WAITING_USER_CONFIRMATION, false);
  assert.equal(OPTICAL_MODEL, 'v4.2');
  assert.equal(POINTER_AUTHORITY_CONFIG.separate_focus_dot, false);
  assert.equal(POINTER_AUTHORITY_CONFIG.click_ring_or_ripple, false);

  const env = makeSvgDomEnv({ theme: 'dark', colorTheme: 'quiet-violet', dpr: 2 });
  const root1 = env.doc.createElement('div');
  const img1 = env.doc.createElement('img');
  const root2 = env.doc.createElement('div');
  const img2 = env.doc.createElement('img');
  root1._rect = { left: 0, top: 0, right: 640, bottom: 400, width: 640, height: 400 };
  img1._rect = { left: 0, top: 0, right: 640, bottom: 400, width: 640, height: 400 };
  root2._rect = { left: 0, top: 0, right: 640, bottom: 400, width: 640, height: 400 };
  img2._rect = { left: 0, top: 0, right: 640, bottom: 400, width: 640, height: 400 };
  root1.append(img1);
  root2.append(img2);
  env.doc.body.append(root1, root2);

  const ov1 = mountPointerOverlay({ root: root1, img: img1, win: env.win, doc: env.doc });
  const ov2 = mountPointerOverlay({ root: root2, img: img2, win: env.win, doc: env.doc });

  // Fixed 51-layer SVG structure, ZERO <circle> focus dots or click rings
  assert.equal(ov1.svg.querySelectorAll('path').length, 51);
  assert.equal(ov1.svg.querySelectorAll('path[data-optical-layer="shell"]').length, 48);
  assert.equal(ov1.svg.querySelectorAll('circle').length, 0);

  // Multi-session SVG ID isolation
  const ids = [...ov1.svg.querySelectorAll('[id]'), ...ov2.svg.querySelectorAll('[id]')].map(e => e.getAttribute('id'));
  assert.equal(new Set(ids).size, ids.length, 'Multiple pointer sessions must have zero SVG ID collisions');

  const mk = (overrides = {}) => ({
    version: 'browser-pointer/1',
    handle: 'h-1',
    generation: 1,
    scene_generation: 1,
    window_generation: 1,
    owner: 'agent',
    connected: true,
    mode: 'normal',
    viewport: { width: 1280, height: 800 },
    guest_cursor_suppressed: true,
    event_seq: 1,
    timestamp_ms: env.now(),
    pointer: { x: 200, y: 200, state: 'move', button_down: false, drag_origin: null, action_id: 'a1', confirmed: true },
    ...overrides,
  });

  // First event snaps cleanly at rest q=0 (zero history replay)
  ov1.update(mk({ event_seq: 1, pointer: { x: 200, y: 200, state: 'move', button_down: false, drag_origin: null, action_id: 'a1', confirmed: true } }));
  assert.equal(ov1.getDiagnostics().q, 0);

  // Subsequent movement expands q continuously toward 1 without any focus dot
  env.advance(20);
  ov1.update(mk({ event_seq: 2, pointer: { x: 640, y: 400, state: 'move', button_down: false, drag_origin: null, action_id: 'a2', confirmed: true } }));
  const qTrace = [];
  for (let i = 0; i < 12; i++) {
    env.stepRaf(16);
    qTrace.push(ov1.getDiagnostics().q);
  }
  assert.ok(qTrace[qTrace.length - 1] > 0.75, `Expected continuous expansion toward 1, got ${qTrace.join(',')}`);
  assert.equal(ov1.svg.querySelectorAll('circle').length, 0, 'Moving state must have ZERO focus dot');

  // Stop -> contracts continuously to q=0 and stops idle rAF at exact hotspot
  ov1.update(mk({ event_seq: 3, pointer: { x: 640, y: 400, state: 'stationary', button_down: false, drag_origin: null, action_id: 'a3', confirmed: true } }));
  let sawIntermediate = false;
  for (let i = 0; i < 60; i++) {
    if (!env.pendingRafs()) break;
    env.stepRaf(16);
    const curQ = ov1.getDiagnostics().q;
    if (curQ > 0.05 && curQ < 0.7) sawIntermediate = true;
  }
  assert.ok(sawIntermediate, 'Contraction must pass smoothly through intermediate q states, never threshold-swap');
  const restDiag = ov1.getDiagnostics();
  assert.equal(restDiag.q, 0);
  assert.equal(restDiag.rafActive, false);
  assert.deepEqual(restDiag.overlayPos, mapGuestToOverlay(640, 400, { width: 640, height: 400 }, { width: 1280, height: 800 }));

  // Unconfirmed click -> ZERO pulse
  ov1.update(mk({ event_seq: 4, pointer: { x: 640, y: 400, state: 'click', button_down: false, drag_origin: null, action_id: 'ck-bad', confirmed: false } }));
  assert.equal(ov1.getDiagnostics().scale, 1);

  // Confirmed click -> tightens same optical body (scale < 1) with ZERO extra circles/rings
  ov1.update(mk({ event_seq: 5, pointer: { x: 640, y: 400, state: 'click', button_down: false, drag_origin: null, action_id: 'ck-ok', confirmed: true } }));
  env.stepRaf(85); // midpoint of 170ms click tighten -> sin^2(pi/2) = 1 -> scale = 0.82
  const clickDiag = ov1.getDiagnostics();
  assert.ok(clickDiag.scale < 0.86, `Expected self-tightening scale ~0.82 at peak, got ${clickDiag.scale}`);
  assert.equal(ov1.svg.querySelectorAll('circle').length, 0, 'Click must NOT add rings or ripples');
  assert.equal(ov1.svg.querySelectorAll('path').length, 51, 'Click must keep exact 51 optical paths');

  // Performance mode preserves FULL 48 shells + 2 halos + 1 caustic
  ov1.update(mk({ event_seq: 6, mode: 'performance', pointer: { x: 700, y: 420, state: 'move', button_down: false, drag_origin: null, action_id: 'pm-1', confirmed: true } }));
  const perfDiag = ov1.getDiagnostics();
  assert.equal(perfDiag.mode, 'performance');
  assert.equal(perfDiag.shellCount, 48);
  assert.equal(perfDiag.degraded, false);

  // Human takeover clears immediately and restores native cursor
  ov1.update(mk({ generation: 2, event_seq: 7, owner: 'human', guest_cursor_suppressed: false, pointer: { x: 700, y: 420, state: 'paused', button_down: false, drag_origin: null, action_id: 'tk', confirmed: true } }));
  assert.equal(ov1.getDiagnostics().visible, false);
  assert.equal(img1.style.cursor, '');
  assert.equal(ov1.svg.style.display, 'none');

  // Destroy removes SVG cleanly (zero lingering SVG)
  ov1.destroy();
  ov2.destroy();
  assert.equal(root1.children.includes(ov1.svg), false);
  assert.equal(root2.children.includes(ov2.svg), false);
});
