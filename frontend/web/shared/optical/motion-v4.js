// Unified Mimi Optical Motion V4.1 / V4.2 Rendering Core.
// Visual authority: docs/design-authority/optical-motion-v4/README.md
//   - V4.1 Dispatch Beam: mimi-beam-v4-refine.html (right-hand V4.1 model)
//   - V4.2 Computer Use Pointer: mimi-pointer-v42.html & mimi-pointer-v42-renderer.js
//
// Shared pure optical geometry, 48-shell + 2-halo + 1-caustic layer stack,
// blue/violet x dark/light palettes, and namespaced SVG construction utilities.
// Zero demo DOM dependencies.

export const SVG_NS = 'http://www.w3.org/2000/svg';

export const OPTICAL_AUTHORITY = Object.freeze({
  version: 'optical-motion-v4',
  dispatchModel: 'v4.1',
  pointerModel: 'v4.2',
  shellCount: 48,
  haloCount: 2,
  causticCount: 1,
  totalLayerCount: 51,
  arcSamples: 128,
  contourSubdivisions: 64,
  cubicSegmentCount: 128,
});

export const V4_OPTICAL_SPEC = Object.freeze({
  lengthPx: 112,
  upPeak: 3.9,
  downPeak: 7.2,
  taperSkew: 1.16,
  taperExponent: 1.06,
  asymAmplitude: 0.018,
  asymPhase: 0.4,
  shellCount: 48,
  shellRadiusDecay: 0.955,
  shellOffsetShift: -1.65,
  shellColorSplit: 0.63,
  farHalo: Object.freeze({
    radius: 1.55,
    offset: 0.7,
    blur: 3.22,
    restBlur: 2.1,
    darkOpacity: 0.23 * 0.88,
    lightOpacity: 0.15 * 0.88,
  }),
  nearHalo: Object.freeze({
    radius: 1.2,
    offset: 0.55,
    blur: 1.28,
    restBlur: 0.85,
    darkOpacity: 0.47 * 0.96,
    lightOpacity: 0.35 * 0.96,
  }),
  caustic: Object.freeze({
    radius: 0.043,
    offset: 4.03,
    blur: 0.4,
    opacity: 0.58,
  }),
  pointer: Object.freeze({
    restRadiusPx: 3.25, // nominal diameter 6.5 CSS px
    restDiameterPx: 6.5,
    peakU: Math.pow(0.5, 1 / 1.16),
    arcHeightPx: 8.8,
    arcYOffsetPx: 1.65,
    clickTightenRatio: 0.18,
    expandRefMs: 160,
    contractRefMs: 320,
    clickRefMs: 170,
  }),
});

export const OPTICAL_PALETTES = Object.freeze({
  violet: Object.freeze({
    edge: Object.freeze([114, 48, 137]),
    mid: Object.freeze([190, 126, 216]),
    hot: Object.freeze([255, 249, 255]),
    halo: Object.freeze([180, 103, 207]),
    lightEdge: Object.freeze([106, 42, 128]),
  }),
  blue: Object.freeze({
    edge: Object.freeze([53, 96, 164]),
    mid: Object.freeze([127, 174, 241]),
    hot: Object.freeze([247, 252, 255]),
    halo: Object.freeze([119, 160, 231]),
    lightEdge: Object.freeze([42, 82, 151]),
  }),
});

export const OPTICAL_STOPS = Object.freeze([0, 0.14, 0.35, 0.58, 0.8, 0.94, 1]);
export const BEAM_STOP_OPACITIES = Object.freeze([0, 0.57, 0.94, 1, 0.83, 0.40, 0]);
export const CAUSTIC_STOP_OPACITIES = Object.freeze([0, 0, 0.07, 0.72, 0.14, 0, 0]);
export const SHELL_HOT_WEIGHTS = Object.freeze([0, 0, 0.07, 0.22, 0.11, 0, 0]);
export const SHELL_REFINE_MULT = Object.freeze([0, 0.4, 0.72, 1.05, 0.74, 0.4, 0]);

export function clamp(v, lo = 0, hi = 1) {
  return Math.max(lo, Math.min(hi, v));
}

export function smooth(v) {
  const x = clamp(v, 0, 1);
  return x * x * (3 - 2 * x);
}

export function smoother(v) {
  const x = clamp(v, 0, 1);
  return x * x * x * (10 + x * (-15 + 6 * x));
}

export function mix(a, b, t) {
  return a + (b - a) * t;
}

export function mixRGB(a, b, t) {
  return [
    a[0] + (b[0] - a[0]) * t,
    a[1] + (b[1] - a[1]) * t,
    a[2] + (b[2] - a[2]) * t,
  ];
}

export function rgb(channels) {
  return `rgb(${Math.round(channels[0])},${Math.round(channels[1])},${Math.round(channels[2])})`;
}

export function normalizeOpticalTheme(theme) {
  if (theme === 'violet' || theme === 'quiet-violet') return 'violet';
  return 'blue';
}

export function resolveDocumentOpticalAppearance(doc, overrides = {}) {
  const root = doc?.documentElement;
  const dataset = root?.dataset || {};
  const theme = overrides.theme
    ? normalizeOpticalTheme(overrides.theme)
    : (dataset.colorTheme === 'quiet-violet' ? 'violet' : 'blue');

  let dark;
  if (typeof overrides.dark === 'boolean') {
    dark = overrides.dark;
  } else if (dataset.theme === 'dark') {
    dark = true;
  } else if (dataset.theme === 'light') {
    dark = false;
  } else {
    dark = Boolean(doc?.defaultView?.matchMedia?.('(prefers-color-scheme: dark)')?.matches);
  }
  return { theme, dark };
}

export function createSvgNode(doc, tag, attrs = null, parent = null) {
  const el = typeof doc.createElementNS === 'function'
    ? doc.createElementNS(SVG_NS, tag)
    : doc.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
  }
  if (parent) {
    if (typeof parent.append === 'function') parent.append(el);
    else if (typeof parent.appendChild === 'function') parent.appendChild(el);
  }
  return el;
}

// Authoritative 51-layer descriptor stack: 2 halos + 48 shells + 1 lower-edge caustic.
export function buildOpticalLayerSpecs() {
  const specs = [
    {
      index: 0,
      kind: 'far',
      name: 'far',
      radius: V4_OPTICAL_SPEC.farHalo.radius,
      offset: V4_OPTICAL_SPEC.farHalo.offset,
      alpha: V4_OPTICAL_SPEC.farHalo.darkOpacity,
      filter: 'far',
      f: 0,
    },
    {
      index: 1,
      kind: 'near',
      name: 'near',
      radius: V4_OPTICAL_SPEC.nearHalo.radius,
      offset: V4_OPTICAL_SPEC.nearHalo.offset,
      alpha: V4_OPTICAL_SPEC.nearHalo.darkOpacity,
      filter: 'near',
      f: 0,
    },
  ];
  const count = V4_OPTICAL_SPEC.shellCount;
  for (let i = 0; i < count; i++) {
    const f = i / (count - 1);
    specs.push({
      index: specs.length,
      kind: 'shell',
      name: `shell${i}`,
      radius: 1 - V4_OPTICAL_SPEC.shellRadiusDecay * f,
      offset: V4_OPTICAL_SPEC.shellOffsetShift * f,
      alpha: 1,
      filter: null,
      f,
    });
  }
  specs.push({
    index: specs.length,
    kind: 'edge',
    name: 'caustic',
    radius: V4_OPTICAL_SPEC.caustic.radius,
    offset: V4_OPTICAL_SPEC.caustic.offset,
    alpha: V4_OPTICAL_SPEC.caustic.opacity,
    filter: 'edge',
    f: 0,
  });
  return Object.freeze(specs.map(s => Object.freeze(s)));
}

export const OPTICAL_LAYER_SPECS = buildOpticalLayerSpecs();

export function computeLayerPalette(spec, theme, dark) {
  const p = OPTICAL_PALETTES[normalizeOpticalTheme(theme)];
  const edge = dark ? p.edge : p.lightEdge;
  const split = V4_OPTICAL_SPEC.shellColorSplit;

  let base;
  if (spec.kind === 'shell') {
    base = spec.f < split
      ? mixRGB(edge, p.mid, smooth(spec.f / split))
      : mixRGB(p.mid, p.hot, smooth((spec.f - split) / (1 - split)));
  } else if (spec.kind === 'edge') {
    base = mixRGB(p.mid, p.hot, 0.30);
  } else {
    base = mixRGB(p.halo, p.mid, spec.kind === 'near' ? 0.25 : 0);
  }

  const stopColors = OPTICAL_STOPS.map((_, j) => {
    if (spec.kind !== 'shell') return rgb(base);
    const intensity = SHELL_HOT_WEIGHTS[j] * Math.pow(spec.f, 0.6) * SHELL_REFINE_MULT[j];
    return rgb(mixRGB(base, p.hot, intensity));
  });

  const opacity = spec.kind === 'far'
    ? (dark ? V4_OPTICAL_SPEC.farHalo.darkOpacity : V4_OPTICAL_SPEC.farHalo.lightOpacity)
    : spec.kind === 'near'
      ? (dark ? V4_OPTICAL_SPEC.nearHalo.darkOpacity : V4_OPTICAL_SPEC.nearHalo.lightOpacity)
      : spec.alpha;

  return { stopColors, opacity };
}

export function applyOpticalPaletteToLayers(layers, theme, dark) {
  const resolvedTheme = normalizeOpticalTheme(theme);
  const resolvedDark = Boolean(dark);
  for (const layer of layers) {
    const { stopColors, opacity } = computeLayerPalette(layer.spec, resolvedTheme, resolvedDark);
    for (let j = 0; j < layer.stops.length; j++) {
      layer.stops[j].setAttribute('stop-color', stopColors[j]);
    }
    layer.path.setAttribute('opacity', String(opacity));
  }
}

// ---------- V4.1 Dispatch Beam Geometry ----------

export function evaluateCubicPoint(P, t) {
  const u = 1 - t;
  const u2 = u * u;
  const t2 = t * t;
  const x = u2 * u * P[0].x + 3 * u2 * t * P[1].x + 3 * u * t2 * P[2].x + t2 * t * P[3].x;
  const y = u2 * u * P[0].y + 3 * u2 * t * P[1].y + 3 * u * t2 * P[2].y + t2 * t * P[3].y;
  const vx = 3 * u2 * (P[1].x - P[0].x) + 6 * u * t * (P[2].x - P[1].x) + 3 * t2 * (P[3].x - P[2].x);
  const vy = 3 * u2 * (P[1].y - P[0].y) + 6 * u * t * (P[2].y - P[1].y) + 3 * t2 * (P[3].y - P[2].y);
  const d = Math.hypot(vx, vy) || 1;
  return { x, y, tx: vx / d, ty: vy / d, nx: -vy / d, ny: vx / d };
}

export function buildV41ArcTable(P, sampleCount = OPTICAL_AUTHORITY.arcSamples) {
  let prev = evaluateCubicPoint(P, 0);
  let total = 0;
  const table = [{ ...prev, t: 0, s: 0 }];
  for (let i = 1; i <= sampleCount; i++) {
    const t = i / sampleCount;
    const pt = evaluateCubicPoint(P, t);
    total += Math.hypot(pt.x - prev.x, pt.y - prev.y);
    table.push({ ...pt, t, s: total });
    prev = pt;
  }
  return { table, total };
}

export function sampleV41ArcPoint(table, total, s) {
  if (!table.length) return { x: 0, y: 0, tx: 1, ty: 0, nx: 0, ny: 1 };
  const clamped = clamp(s, 0, total);
  let lo = 0;
  let hi = table.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (table[mid].s <= clamped) lo = mid;
    else hi = mid;
  }
  const a = table[lo];
  const b = table[hi];
  const f = (clamped - a.s) / (b.s - a.s || 1);
  const nx = a.nx + (b.nx - a.nx) * f;
  const ny = a.ny + (b.ny - a.ny) * f;
  const d = Math.hypot(nx, ny) || 1;
  return {
    x: a.x + (b.x - a.x) * f,
    y: a.y + (b.y - a.y) * f,
    tx: (a.tx + (b.tx - a.tx) * f),
    ty: (a.ty + (b.ty - a.ty) * f),
    nx: nx / d,
    ny: ny / d,
  };
}

function fmt2(p) {
  return `${p.x.toFixed(2)} ${p.y.toFixed(2)}`;
}

function openCatmullRomCurve(pts) {
  let d = '';
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[Math.max(0, i - 1)];
    const b = pts[i];
    const c = pts[i + 1];
    const e = pts[Math.min(pts.length - 1, i + 2)];
    d += ` C ${fmt2({ x: b.x + (c.x - a.x) / 6, y: b.y + (c.y - a.y) / 6 })} ${fmt2({ x: c.x - (e.x - b.x) / 6, y: c.y - (e.y - b.y) / 6 })} ${fmt2(c)}`;
  }
  return d;
}

export function buildV41FrameSamples(arc, t, opts = {}) {
  const progress = clamp(t, 0, 1);
  const total = arc.total;
  const beamLength = Math.min(total, Number(opts.lengthPx) || V4_OPTICAL_SPEC.lengthPx);
  const motion = smoother(clamp(progress / 0.94));
  const head = (total + beamLength) * motion;
  const tail = head - beamLength;
  const a = clamp(tail, 0, total);
  const b = clamp(head, 0, total);
  const span = b - a;
  const A = sampleV41ArcPoint(arc.table, total, a);
  const B = sampleV41ArcPoint(arc.table, total, b);
  const M = sampleV41ArcPoint(arc.table, total, (a + b) / 2);
  const subdivisions = Number(opts.subdivisions) || OPTICAL_AUTHORITY.contourSubdivisions;
  const skew = V4_OPTICAL_SPEC.taperSkew;
  const exponent = V4_OPTICAL_SPEC.taperExponent;

  const samples = [];
  if (span > 0.15) {
    for (let i = 0; i <= subdivisions; i++) {
      const s = a + (span * i) / subdivisions;
      const u = clamp((s - tail) / (beamLength || 1), 0, 1);
      const w = Math.pow(Math.max(0, Math.sin(Math.PI * Math.pow(u, skew))), exponent)
        * smooth(s / 10)
        * smooth((total - s) / 10);
      samples.push({ ...sampleV41ArcPoint(arc.table, total, s), s, u, w });
    }
  }

  const packetOpacity = Math.min(1, smooth(progress / 0.09), smooth((1 - progress) / 0.07));
  return {
    t: progress,
    motion,
    head,
    tail,
    a,
    b,
    span,
    A,
    B,
    M,
    length: beamLength,
    total,
    samples,
    packetOpacity,
  };
}

export function shapeV41LayerPath(samples, spec) {
  if (!samples || samples.length < 2) return '';
  const U = [];
  const L = [];
  const upPeak = V4_OPTICAL_SPEC.upPeak;
  const downPeak = V4_OPTICAL_SPEC.downPeak;
  const asymAmp = V4_OPTICAL_SPEC.asymAmplitude;
  const asymPhase = V4_OPTICAL_SPEC.asymPhase;
  for (let i = 0; i < samples.length; i++) {
    const k = samples[i];
    const mod = 1 + asymAmp * Math.sin(Math.PI * 2 * k.u + asymPhase) * Math.sin(Math.PI * k.u);
    const uOff = (-upPeak * spec.radius + spec.offset) * k.w;
    const lOff = (downPeak * spec.radius + spec.offset) * k.w * mod;
    U.push({ x: k.x + k.nx * uOff, y: k.y + k.ny * uOff });
    L.push({ x: k.x + k.nx * lOff, y: k.y + k.ny * lOff });
  }
  return `M ${fmt2(U[0])}${openCatmullRomCurve(U)}${openCatmullRomCurve(L.reverse())} Z`;
}

// Creates a reusable V4.1 SVG optical packet (2 halos + 48 shells + 1 caustic = 51 paths).
// Nodes are created once and updated in-place across every frame.
export function createV41BeamPacket(doc, defs, packetParent, instancePrefix) {
  const filters = {};
  for (const [key, blur] of [
    ['far', V4_OPTICAL_SPEC.farHalo.blur],
    ['near', V4_OPTICAL_SPEC.nearHalo.blur],
    ['edge', V4_OPTICAL_SPEC.caustic.blur],
  ]) {
    const filterId = `${instancePrefix}-f-${key}`;
    const f = createSvgNode(doc, 'filter', {
      id: filterId,
      x: '-100%',
      y: '-150%',
      width: '300%',
      height: '400%',
    }, defs);
    filters[key] = createSvgNode(doc, 'feGaussianBlur', { stdDeviation: blur }, f);
  }

  const layers = OPTICAL_LAYER_SPECS.map(spec => {
    const gradId = `${instancePrefix}-g-${spec.name}`;
    const grad = createSvgNode(doc, 'linearGradient', {
      id: gradId,
      gradientUnits: 'userSpaceOnUse',
    }, defs);
    const stopOpacities = spec.kind === 'edge' ? CAUSTIC_STOP_OPACITIES : BEAM_STOP_OPACITIES;
    const stops = OPTICAL_STOPS.map((offset, j) => createSvgNode(doc, 'stop', {
      offset,
      'stop-opacity': stopOpacities[j],
    }, grad));
    const pathAttrs = {
      fill: `url(#${gradId})`,
      opacity: spec.alpha,
      'data-optical-layer': spec.kind,
    };
    if (spec.filter) {
      pathAttrs.filter = `url(#${instancePrefix}-f-${spec.filter})`;
    }
    const path = createSvgNode(doc, 'path', pathAttrs, packetParent);
    return { spec, grad, stops, path };
  });

  function setPalette(theme, dark) {
    applyOpticalPaletteToLayers(layers, theme, dark);
  }

  function updateFrame(frame) {
    const { samples, A, B, packetOpacity } = frame;
    for (let i = 0; i < layers.length; i++) {
      const layer = layers[i];
      layer.path.setAttribute('d', shapeV41LayerPath(samples, layer.spec));
      layer.grad.setAttribute('x1', String(A.x));
      layer.grad.setAttribute('y1', String(A.y));
      layer.grad.setAttribute('x2', String(B.x));
      layer.grad.setAttribute('y2', String(B.y));
    }
    packetParent.setAttribute('opacity', String(packetOpacity));
  }

  return { layers, filters, setPalette, updateFrame };
}

// ---------- V4.2 Continuous-Morph Pointer Geometry ----------

function buildV42ContourPoints(spec, q) {
  const N = OPTICAL_AUTHORITY.contourSubdivisions;
  const peak = V4_OPTICAL_SPEC.pointer.peakU;
  const L = V4_OPTICAL_SPEC.lengthPx;
  const skew = V4_OPTICAL_SPEC.taperSkew;
  const exp = V4_OPTICAL_SPEC.taperExponent;
  const upPeak = V4_OPTICAL_SPEC.upPeak;
  const downPeak = V4_OPTICAL_SPEC.downPeak;
  const asymAmp = V4_OPTICAL_SPEC.asymAmplitude;
  const asymPhase = V4_OPTICAL_SPEC.asymPhase;
  const arcH = V4_OPTICAL_SPEC.pointer.arcHeightPx;
  const arcY = V4_OPTICAL_SPEC.pointer.arcYOffsetPx;
  const restR = V4_OPTICAL_SPEC.pointer.restRadiusPx;
  const peakNormSq = (2 * peak - 1) ** 2;

  const up = [];
  const down = [];
  for (let i = 0; i <= N; i++) {
    const theta = (Math.PI * i) / N;
    const u = (1 - Math.cos(theta)) / 2;
    const w = Math.pow(Math.max(0, Math.sin(Math.PI * Math.pow(u, skew))), exp);
    const X = L * (u - peak);
    const Y = arcH * ((2 * u - 1) ** 2 - peakNormSq) + arcY;
    const asym = 1 + asymAmp * Math.sin(2 * Math.PI * u + asymPhase) * Math.sin(Math.PI * u);
    const radiusDot = restR * spec.radius;
    const xc = -radiusDot * Math.cos(theta);
    const yc = radiusDot * Math.sin(theta);
    up.push([
      mix(xc, X, q),
      mix(-yc, Y + (-upPeak * spec.radius + spec.offset) * w, q),
    ]);
    down.push([
      mix(xc, X, q),
      mix(yc, Y + (downPeak * spec.radius + spec.offset) * w * asym, q),
    ]);
  }
  return up.concat(down.reverse().slice(1, -1));
}

function buildClosedCubicControlArray(points) {
  const n = points.length;
  const out = new Float64Array(2 + n * 6);
  out[0] = points[0][0];
  out[1] = points[0][1];
  let idx = 2;
  for (let i = 0; i < n; i++) {
    const a = points[(i + n - 1) % n];
    const b = points[i];
    const c = points[(i + 1) % n];
    const d = points[(i + 2) % n];
    out[idx++] = b[0] + (c[0] - a[0]) / 6;
    out[idx++] = b[1] + (c[1] - a[1]) / 6;
    out[idx++] = c[0] - (d[0] - b[0]) / 6;
    out[idx++] = c[1] - (d[1] - b[1]) / 6;
    out[idx++] = c[0];
    out[idx++] = c[1];
  }
  return out;
}

// Precomputed ONCE across the entire application lifetime (immutable endpoint arrays for all 51 layers).
const V42_PRECOMPUTED_GEOMETRY = Object.freeze(
  OPTICAL_LAYER_SPECS.map(spec => Object.freeze({
    a: buildClosedCubicControlArray(buildV42ContourPoints(spec, 0)),
    b: buildClosedCubicControlArray(buildV42ContourPoints(spec, 1)),
  })),
);

export function getV42PrecomputedGeometry() {
  return V42_PRECOMPUTED_GEOMETRY;
}

export function formatV42MorphPath(a, b, q) {
  const t = clamp(q, 0, 1);
  let d = `M${(a[0] + (b[0] - a[0]) * t).toFixed(3)} ${(a[1] + (b[1] - a[1]) * t).toFixed(3)}`;
  for (let i = 2; i < a.length; i += 6) {
    d += `C${(a[i] + (b[i] - a[i]) * t).toFixed(3)} ${(a[i + 1] + (b[i + 1] - a[i + 1]) * t).toFixed(3)} ${(a[i + 2] + (b[i + 2] - a[i + 2]) * t).toFixed(3)} ${(a[i + 3] + (b[i + 3] - a[i + 3]) * t).toFixed(3)} ${(a[i + 4] + (b[i + 4] - a[i + 4]) * t).toFixed(3)} ${(a[i + 5] + (b[i + 5] - a[i + 5]) * t).toFixed(3)}`;
  }
  return `${d}Z`;
}

// Creates a reusable V4.2 SVG optical pointer packet with fixed topology (51 paths, 128 cubic segments each).
export function createV42PointerPacket(doc, defs, packetParent, instancePrefix) {
  const filters = {};
  for (const [key, blur] of [
    ['far', V4_OPTICAL_SPEC.farHalo.blur],
    ['near', V4_OPTICAL_SPEC.nearHalo.blur],
    ['edge', V4_OPTICAL_SPEC.caustic.blur],
  ]) {
    const filterId = `${instancePrefix}-ptr-${key}`;
    const f = createSvgNode(doc, 'filter', {
      id: filterId,
      filterUnits: 'userSpaceOnUse',
      x: -84,
      y: -32,
      width: 168,
      height: 64,
      'color-interpolation-filters': 'sRGB',
    }, defs);
    filters[key] = createSvgNode(doc, 'feGaussianBlur', { stdDeviation: blur }, f);
  }

  const restR = V4_OPTICAL_SPEC.pointer.restRadiusPx;
  const peak = V4_OPTICAL_SPEC.pointer.peakU;
  const L = V4_OPTICAL_SPEC.lengthPx;

  const layers = OPTICAL_LAYER_SPECS.map((spec, idx) => {
    const gradId = `${instancePrefix}-ptr-grad-${idx}`;
    const grad = createSvgNode(doc, 'linearGradient', {
      id: gradId,
      gradientUnits: 'userSpaceOnUse',
      x1: -restR,
      y1: 0,
      x2: restR,
      y2: 0,
    }, defs);
    const stops = OPTICAL_STOPS.map(offset => createSvgNode(doc, 'stop', { offset }, grad));
    const pathAttrs = {
      fill: `url(#${gradId})`,
      opacity: spec.alpha,
      'data-optical-layer': spec.kind,
    };
    if (spec.filter) {
      pathAttrs.filter = `url(#${instancePrefix}-ptr-${spec.filter})`;
    }
    const path = createSvgNode(doc, 'path', pathAttrs, packetParent);
    const geom = V42_PRECOMPUTED_GEOMETRY[idx];
    return { spec, grad, stops, path, a: geom.a, b: geom.b };
  });

  let qLast = -1;
  let lastTheme = null;
  let lastDark = null;

  function setPalette(theme, dark) {
    const resolvedTheme = normalizeOpticalTheme(theme);
    const resolvedDark = Boolean(dark);
    if (resolvedTheme === lastTheme && resolvedDark === lastDark) return;
    lastTheme = resolvedTheme;
    lastDark = resolvedDark;
    applyOpticalPaletteToLayers(layers, resolvedTheme, resolvedDark);
    qLast = -1;
  }

  function applyShape(q, force = false) {
    const clampedQ = clamp(q, 0, 1);
    if (!force && Math.abs(clampedQ - qLast) < 0.0005) return false;
    qLast = clampedQ;
    const x1 = mix(-restR, -L * peak, clampedQ);
    const x2 = mix(restR, L * (1 - peak), clampedQ);
    for (let i = 0; i < layers.length; i++) {
      const layer = layers[i];
      layer.path.setAttribute('d', formatV42MorphPath(layer.a, layer.b, clampedQ));
      layer.grad.setAttribute('x1', String(x1));
      layer.grad.setAttribute('x2', String(x2));
      const isEdge = layer.spec.kind === 'edge';
      for (let j = 0; j < layer.stops.length; j++) {
        const op = isEdge
          ? mix(0, CAUSTIC_STOP_OPACITIES[j], clampedQ)
          : mix(1, BEAM_STOP_OPACITIES[j], clampedQ);
        layer.stops[j].setAttribute('stop-opacity', String(op));
      }
    }
    filters.far.setAttribute('stdDeviation', String(mix(V4_OPTICAL_SPEC.farHalo.restBlur, V4_OPTICAL_SPEC.farHalo.blur, clampedQ)));
    filters.near.setAttribute('stdDeviation', String(mix(V4_OPTICAL_SPEC.nearHalo.restBlur, V4_OPTICAL_SPEC.nearHalo.blur, clampedQ)));
    return true;
  }

  return {
    layers,
    filters,
    setPalette,
    applyShape,
    getLastQ: () => qLast,
  };
}
