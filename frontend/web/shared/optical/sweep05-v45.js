// Numerical authority: docs/design-authority/optical-motion-v4/continuous-sweep-05/reference.py.
// Geometry and input are in CSS px and ms. Raster coordinates are in device pixels.
export const HISTORY_MS = 220;
export const REAR_PX = 330;
export const IDLE_MS = 25;
export const LIGHT_SURFACE_STATUS = 'WAIT_USER_VISUAL_CONFIRM';

const N = 8192;
const XMIN = -368;
const XMAX = 68;
const STEP = 0.125;
const NX = (XMAX - XMIN) / STEP + 1;
const CACHE_SIZE = 96;
const LINE_SIZE = 32 + REAR_PX / 2 + 1;
const PEAK = 0.5 ** (1 / 1.16);
const UPPER = 3.9 / 3.25;
const LOWER = 7.2 / 3.25;
const clamp01 = x => Math.min(1, Math.max(0, x));
const smooth = x => {
  x = clamp01(x);
  return x * x * (3 - 2 * x);
};
const quintic = x => x * x * x * (10 + x * (-15 + 6 * x));
const lerp = (a, b, u) => a + (b - a) * u;

function radianceLut(palette) {
  const linear = palette.map(rgb => rgb.map(value => (value / 255) ** 2.2));
  const lut = new Float64Array((N + 1) * 4);
  for (let i = 0; i <= N; i++) {
    const r = i * 11 / N;
    const a = 0.99 * Math.exp(-0.5 * (r / 1.16) ** 2);
    const b = 0.87 * Math.exp(-0.5 * (r / 1.96) ** 2);
    const c = 0.19 * Math.exp(-0.5 * (r / 3.65) ** 2);
    const wb = b * (1 - a);
    const wc = c * (1 - a) * (1 - b);
    const total = a + wb + wc;
    for (let ch = 0; ch < 3; ch++) {
      lut[i * 4 + ch] = 255 * ((a * linear[0][ch] + wb * linear[1][ch] + wc * linear[2][ch]) / total) ** (1 / 2.2);
    }
    lut[i * 4 + 3] = total * clamp01((11 - r) / 2.5);
  }
  return lut;
}

export const RADIANCE = Object.freeze({
  violet: radianceLut([[255, 249, 255], [190, 126, 216], [180, 103, 207]]),
  blue: radianceLut([[247, 252, 255], [127, 174, 241], [119, 160, 231]]),
});

function lookup(r, lut, out) {
  if (r >= 11) {
    out[3] = 0;
    return out;
  }
  const f = Math.max(0, r) * (N / 11);
  const i = f | 0;
  const u = f - i;
  const j = i * 4;
  out[0] = lerp(lut[j], lut[j + 4], u);
  out[1] = lerp(lut[j + 1], lut[j + 5], u);
  out[2] = lerp(lut[j + 2], lut[j + 6], u);
  out[3] = lerp(lut[j + 3], lut[j + 7], u);
  return out;
}

// RGB is straight in byte units, alpha in [0,1]. Mix by alpha contribution.
function blend(a, b, w) {
  if (w <= 0) return a;
  const aa = a[3] * (1 - w);
  const bb = b[3] * w;
  const total = aa + bb;
  a[3] = total;
  if (total > 1e-30) {
    a[0] = (a[0] * aa + b[0] * bb) / total;
    a[1] = (a[1] * aa + b[1] * bb) / total;
    a[2] = (a[2] * aa + b[2] * bb) / total;
  }
  return a;
}

export function fieldPar(q, k, v, p = new Float64Array(10)) {
  const m = smooth((q - 0.12) / 0.88);
  const length = 6.5 + 105.5 * q;
  const micro = 11 * (1 + 2 * q);
  const left = (1 - m) * micro + m * length * PEAK;
  const right = (1 - m) * micro + m * length * (1 - PEAK);
  const velocityMix = smooth((v - 0.85) / 0.825);
  const e = 1.8 * smooth((q - 0.45) / 0.55) * velocityMix;
  const s = velocityMix * smooth((q - 0.35) / 0.57);
  const old = left * (1 + e);
  const target = Math.min(REAR_PX, v * 165) / Math.sqrt(1 + (125 * k) ** 2);
  p[0] = m;
  p[1] = PEAK;
  p[2] = left;
  p[3] = right;
  p[4] = e;
  p[5] = s;
  p[6] = old + (Math.max(old, target) - old) * s;
  p[7] = 9 * q;
  p[8] = 9 * q * (1 + s);
  p[9] = k;
  return p;
}

function axialT(x, p) {
  const left = p[2];
  if (p[4] > 0 && x < -left * 0.22) {
    const z = -x / left - 0.22;
    x = -left * (0.22 + 2 * z / (1 + Math.sqrt(1 + 4 * (p[4] / 0.78 ** 2) * z)));
  }
  return x / (x < 0 ? left : p[3]);
}

function axial(t, m) {
  return (1 - m) * 11 * Math.abs(t) + m * 11 * t * t;
}

function bend(k, x, b) {
  return b * Math.tanh(0.5 * k * x * x / Math.max(b, 1e-9));
}

export function optical(x, y, p, lut, out = new Float64Array(4)) {
  const m = p[0];
  const t = axialT(x, p);
  const ax = axial(t, m);
  out[3] = 0;
  if (ax >= 11) return out;
  const yy = y - (p[7] > 0 ? p[7] * Math.tanh(0.5 * p[9] * x * x / p[7]) : 0);
  let cross = 1;
  if (m > 0) {
    const u = clamp01(PEAK + t * (t < 0 ? PEAK : 1 - PEAK));
    const taper = Math.max(0, Math.sin(Math.PI * u ** 1.16)) ** 1.06;
    const asym = yy < 0 ? 1 : 1 + 0.018 * Math.sin(2 * Math.PI * u + 0.4) * Math.sin(Math.PI * u);
    cross = (1 - m) + m * (yy < 0 ? UPPER : LOWER * asym) * taper;
  }
  const sy = yy / Math.max(cross, 1e-8);
  return lookup(Math.sqrt(ax * ax + sy * sy), lut, out);
}

export function rgba(x, y, p, lut, out = new Float64Array(4), tail = new Float64Array(4)) {
  optical(x, y, p, lut, out);
  if (p[5] === 0 || x >= -7) return out;
  const u = -x / p[6];
  const w = p[5] * smooth((-x - 7) / 19);
  tail[3] = 0;
  if (u < 1) {
    const ax = 11 * u ** 2.35;
    const yy = y - bend(p[9], x, p[8]);
    const cross = (yy < 0 ? UPPER : LOWER) * (1 - u) ** 0.92;
    const sy = yy / Math.max(1e-9, cross);
    lookup(Math.sqrt(ax * ax + sy * sy), lut, tail);
  }
  return blend(out, tail, w);
}

export function coeff(p, curved, table = new Float64Array(NX * 9)) {
  const m = p[0];
  const k = p[9];
  for (let i = 0, row = 0; i < NX; i++, row += 9) {
    const x = XMIN + i * STEP;
    const t = axialT(x, p);
    const u = clamp01(PEAK + t * (t < 0 ? PEAK : 1 - PEAK));
    const taper = m && u > 0 && u < 1 ? m * Math.sin(Math.PI * u ** 1.16) ** 1.06 : 0;
    const asym = taper ? 1 + 0.018 * Math.sin(2 * Math.PI * u + 0.4) * Math.sin(Math.PI * u) : 1;
    const b1 = k && p[7] > 0 ? p[7] * Math.tanh(0.5 * k * x * x / p[7]) : 0;
    const b2 = k ? bend(k, x, p[8]) : 0;
    const z = Math.max(0, -x / p[6]);
    const cross = Math.max(0, 1 - z) ** 0.92;
    table[row] = axial(t, m);
    table[row + 1] = 1 - m + UPPER * taper;
    table[row + 2] = 1 - m + LOWER * asym * taper;
    table[row + 3] = b1 - (curved ? b2 : 0);
    table[row + 4] = 11 * z ** 2.35;
    table[row + 5] = UPPER * cross;
    table[row + 6] = LOWER * cross;
    table[row + 7] = curved ? 0 : b2;
    table[row + 8] = p[5] * smooth((-x - 7) / 19);
  }
  return table;
}

function coeffCache() {
  // Exact numeric keys. Allocate slots only during warmup, then reuse them in LRU order.
  const keys = new Float64Array(CACHE_SIZE * 11);
  const age = new Float64Array(CACHE_SIZE);
  const tables = new Array(CACHE_SIZE);
  let clock = 0;
  return {
    hits: 0,
    misses: 0,
    get(p, curved) {
      let oldest = 0;
      const variant = Number(curved);
      for (let i = 0; i < CACHE_SIZE; i++) {
        if (age[i] < age[oldest]) oldest = i;
        const off = i * 11;
        if (!age[i] || keys[off + 10] !== variant) continue;
        let j = 0;
        while (j < 10 && keys[off + j] === p[j]) j++;
        if (j === 10) {
          this.hits++;
          age[i] = ++clock;
          return tables[i];
        }
      }
      this.misses++;
      age[oldest] = ++clock;
      keys.set(p, oldest * 11);
      keys[oldest * 11 + 10] = variant;
      tables[oldest] = coeff(p, curved, tables[oldest]);
      return tables[oldest];
    },
  };
}

export function cached(x, y, table, lut, out = new Float64Array(4), tail = new Float64Array(4)) {
  out[3] = 0;
  if (x < XMIN || x >= XMAX) return out;
  const z = (x - XMIN) / STEP;
  const i = z | 0;
  const u = z - i;
  const j = i * 9;
  const w = lerp(table[j + 8], table[j + 17], u);
  if (w < 1) {
    const ax = lerp(table[j], table[j + 9], u);
    if (ax < 11) {
      const yy = y - lerp(table[j + 3], table[j + 12], u);
      const k = j + (yy < 0 ? 1 : 2);
      const sy = yy / Math.max(1e-8, lerp(table[k], table[k + 9], u));
      lookup(Math.sqrt(ax * ax + sy * sy), lut, out);
    }
  }
  if (w <= 0) return out;
  tail[3] = 0;
  const ax = lerp(table[j + 4], table[j + 13], u);
  if (ax < 11) {
    const yy = y - lerp(table[j + 7], table[j + 16], u);
    const k = j + (yy < 0 ? 5 : 6);
    const sy = yy / Math.max(1e-9, lerp(table[k], table[k + 9], u));
    lookup(Math.sqrt(ax * ax + sy * sy), lut, tail);
  }
  return blend(out, tail, w);
}

function makeGeometry() {
  return {
    x: 0, y: 0, speed: 0, k: 0, q: 0, angle: 0, c: 1, s: 0,
    n: 0, mix: 0, target: 0, cap: 0, available: 0,
    line: new Float64Array(LINE_SIZE * 2),
    coord: new Float64Array(LINE_SIZE),
    oldField: new Float64Array(10),
    newField: new Float64Array(10),
  };
}

// pts is a flat newest-first [x, y, ...] array beginning at p. Distances up
// to the turn cutoff cap the tail, then the revised join uses the original arc.
export function geometryFromSamples(p, v, a, pts, count = pts.length / 2, g = makeGeometry(),
                                    arc = new Float64Array(count)) {
  const vx = v[0], vy = v[1];
  const speed = Math.sqrt(vx * vx + vy * vy);
  const k = speed < 0.06 ? 0 : Math.max(-0.045, Math.min(0.045, (vx * a[1] - vy * a[0]) / speed ** 3));
  const q0 = smooth((speed - 0.025) / 1.65);
  const q = q0 / Math.sqrt(1 + (k * (18 + 38 * q0)) ** 2);
  const mix = smooth((speed - 0.85) / 0.825);
  const angle = speed > 0.015 ? Math.atan2(vy, vx) : 0;
  const c = Math.cos(angle), s = Math.sin(angle);
  const px = p[0], py = p[1];
  g.x = px;
  g.y = py;
  g.c = c;
  g.s = s;
  g.speed = speed;
  g.k = k;
  g.q = q;
  g.angle = angle;
  g.n = 0;
  g.mix = mix;
  g.cap = g.available = g.target = 0;
  fieldPar(q, k, speed, g.oldField);
  if (mix <= 0 || count < 2) return g;

  const nq = q + (q0 - q) * mix;
  const ke = k * (1 - mix);
  const par = fieldPar(nq, ke, speed, g.newField);
  const target = par[6];
  let turn = 0;
  let prev = angle + Math.PI;
  let available = 0;
  let capped = false;
  let kept = 1;
  arc[0] = 0;
  for (let i = 1; i < count; i++) {
    const dx = pts[i * 2] - pts[i * 2 - 2];
    const dy = pts[i * 2 + 1] - pts[i * 2 - 1];
    const distance = Math.sqrt(dx * dx + dy * dy);
    arc[i] = arc[i - 1] + distance;
    kept = i + 1;
    if (!capped) {
      const direction = Math.atan2(dy, dx);
      const delta = Math.abs(Math.atan2(Math.sin(direction - prev), Math.cos(direction - prev)));
      prev = direction;
      if (distance < 1e-7) capped = true;
      else if (turn + delta >= 2.35) {
        available += distance * clamp01((2.35 - turn) / Math.max(delta, 1e-12));
        capped = true;
      } else {
        available += distance;
        turn += delta;
      }
    }
    if (arc[i] >= (capped ? Math.min(target, available, REAR_PX) : REAR_PX)) break;
  }
  g.target = target;
  g.available = Math.min(available, REAR_PX);
  if (available < 2) return g;

  const cap = Math.min(target, available, REAR_PX);
  const rearCount = Math.ceil(cap / 2) + 1;
  const { line, coord } = g;
  const bmax = Math.max(1e-9, par[8]);
  const w = quintic(mix);
  for (let i = 0; i < 32; i++) {
    const d = 64 - 2 * i;
    const b = bend(ke, d, bmax) + bend(k, d, 6) * Math.exp(-((d / 32) ** 2)) * w;
    line[i * 2] = px + c * d - s * b;
    line[i * 2 + 1] = py + s * d + c * b;
    coord[i] = d;
  }
  let idx = 0;
  for (let i = 0; i < rearCount; i++) {
    const d = Math.min(cap, 2 * i);
    while (idx < kept - 2 && arc[idx + 1] < d) idx++;
    const f = (d - arc[idx]) / Math.max(arc[idx + 1] - arc[idx], 1e-20);
    const hx = lerp(pts[idx * 2], pts[idx * 2 + 2], f);
    const hy = lerp(pts[idx * 2 + 1], pts[idx * 2 + 3], f);
    const b = bend(ke, d, bmax);
    const j = i + 32;
    line[j * 2] = (px - c * d - s * b) * (1 - w) + hx * w;
    line[j * 2 + 1] = (py - s * d + c * b) * (1 - w) + hy * w;
    coord[j] = -(cap > 7 ? d + (target - cap) * smooth((d - 7) / Math.max(cap - 7, 1e-9)) : d * target / cap);
  }
  line[64] = px;
  line[65] = py;
  g.n = 32 + rearCount;
  g.cap = cap;
  return g;
}

function segments(line, coord, n, table) {
  for (let i = 0, j = 0; i < n - 1; i++, j += 6) {
    const dx = line[i * 2 + 2] - line[i * 2];
    const dy = line[i * 2 + 3] - line[i * 2 + 1];
    const d2 = dx * dx + dy * dy;
    table[j] = dx;
    table[j + 1] = dy;
    table[j + 2] = 1 / Math.max(d2, 1e-16);
    table[j + 3] = 1 / Math.max(Math.sqrt(d2), 1e-12);
    table[j + 4] = coord[i + 1] - coord[i];
    table[j + 5] = coord[i];
  }
}

function projectInto(x, y, line, n, idx, seg, out) {
  let i = Math.max(0, idx - 1);
  let j = i * 6;
  let dx = seg[j], dy = seg[j + 1];
  let xx = x - line[i * 2], yy = y - line[i * 2 + 1];
  let f = clamp01((xx * dx + yy * dy) * seg[j + 2]);
  let rx = xx - f * dx, ry = yy - f * dy;
  if (idx > 0 && idx < n - 1) {
    const k = j + 6;
    const dx2 = seg[k], dy2 = seg[k + 1];
    xx = x - line[idx * 2];
    yy = y - line[idx * 2 + 1];
    const f2 = clamp01((xx * dx2 + yy * dy2) * seg[k + 2]);
    const rx2 = xx - f2 * dx2, ry2 = yy - f2 * dy2;
    if (rx2 * rx2 + ry2 * ry2 < rx * rx + ry * ry) {
      i = idx;
      j = k;
      dx = dx2;
      dy = dy2;
      f = f2;
      rx = rx2;
      ry = ry2;
    }
  }
  const inv = seg[j + 3];
  let u = seg[j + 5] + f * seg[j + 4];
  if (i === 0 && f < 1e-8) u += Math.max(0, -(rx * dx + ry * dy) * inv);
  else if (i === n - 2 && f > 1 - 1e-8) u += Math.min(0, -(rx * dx + ry * dy) * inv);
  out[0] = u;
  out[1] = (dy * rx - dx * ry) * inv;
  return out;
}

export function project(x, y, line, coord, idx) {
  const table = new Float64Array(6 * (coord.length - 1));
  segments(line, coord, coord.length, table);
  return projectInto(x, y, line, coord.length, idx, table, new Float64Array(2));
}

function sortByX(line, n, order) {
  for (let i = 0; i < n; i++) {
    let j = i;
    while (j > 0 && line[order[j - 1] * 2] > line[i * 2]) {
      order[j] = order[j - 1];
      j--;
    }
    order[j] = i;
  }
}

// The parabola envelope gives the nearest sampled vertex in one pass per row.
function envelopeRow(line, n, y, radius, order, hull, cross, costs) {
  let count = 0;
  for (let oi = 0; oi < n; oi++) {
    const i = order[oi];
    const px = line[i * 2];
    const dy = y - line[i * 2 + 1];
    if (Math.abs(dy) >= radius) continue;
    const value = px * px + dy * dy;
    let cut = -Infinity;
    while (count > 0) {
      const j = hull[count - 1];
      const zx = line[j * 2];
      const previous = costs[count - 1];
      if (px === zx) {
        if (value > previous || (value === previous && i > j)) {
          cut = Infinity;
          break;
        }
      } else {
        cut = (value - previous) / (2 * (px - zx));
        if (cut > cross[count - 1]) break;
      }
      count--;
    }
    if (cut === Infinity) continue;
    hull[count] = i;
    cross[count] = count === 0 ? -Infinity : cut;
    costs[count++] = value;
  }
  return count;
}

function distanceSquared(line, i, x, y) {
  const dx = x - line[i * 2], dy = y - line[i * 2 + 1];
  return dx * dx + dy * dy;
}

export function nearestEnvelope(line, x0, y0, w, h, radius = 24) {
  const n = line.length / 2;
  const order = new Int32Array(n);
  const hull = new Int32Array(n);
  const cross = new Float64Array(n);
  const costs = new Float64Array(n);
  const out = new Int32Array(w * h).fill(-1);
  sortByX(line, n, order);
  for (let row = 0; row < h; row++) {
    const y = y0 + row + 0.5;
    const count = envelopeRow(line, n, y, radius, order, hull, cross, costs);
    if (!count) continue;
    let k = 0;
    for (let col = 0; col < w; col++) {
      const x = x0 + col + 0.5;
      while (k + 1 < count && cross[k + 1] < x) k++;
      let i = hull[k];
      let d2 = distanceSquared(line, i, x, y);
      if (k + 1 < count && cross[k + 1] === x) {
        const alt = hull[k + 1];
        const altD2 = distanceSquared(line, alt, x, y);
        if (altD2 < d2 || (altD2 === d2 && alt < i)) {
          i = alt;
          d2 = altD2;
        }
      }
      if (d2 < radius * radius) out[row * w + col] = i;
    }
  }
  return out;
}

let sharedCache;

export function createSweep05Renderer(maxSamples = 222) {
  sharedCache ??= coeffCache();
  return {
    geometry: makeGeometry(),
    arc: new Float64Array(maxSamples),
    cache: sharedCache,
    coeffCacheHits: 0,
    coeffCacheMisses: 0,
    hull: new Int32Array(LINE_SIZE),
    order: new Int32Array(LINE_SIZE),
    cross: new Float64Array(LINE_SIZE),
    costs: new Float64Array(LINE_SIZE),
    seg: new Float64Array(LINE_SIZE * 6),
    uv: new Float64Array(2),
    old: new Float64Array(4),
    sweep: new Float64Array(4),
    tail: new Float64Array(4),
    roi: { x: 0, y: 0, width: 0, height: 0 },
  };
}

function rasterBounds(g, width, height, unit, scale, w, roi) {
  const { x, y, c, s, line, n, oldField: p } = g;
  let minX = Infinity, minY = Infinity;
  let maxX = -Infinity, maxY = -Infinity;
  if (w < 1) {
    // Tighten the reference's local rectangle with the analytic support.
    const rear = p[6] + (n ? STEP : 0);
    const fore = p[3] + (n ? STEP : 0);
    const yMax = Math.min(35, 11 * Math.max(1 - p[0] + p[0] * LOWER * 1.018, p[5] ? LOWER : 1) + p[8]);
    minX = x + scale * (Math.min(-rear * c, fore * c) - Math.abs(s) * yMax);
    maxX = x + scale * (Math.max(-rear * c, fore * c) + Math.abs(s) * yMax);
    minY = y + scale * (Math.min(-rear * s, fore * s) - Math.abs(c) * yMax);
    maxY = y + scale * (Math.max(-rear * s, fore * s) + Math.abs(c) * yMax);
  }
  for (let i = 0; i < n * 2; i += 2) {
    const lx = x + (line[i] - x) * scale, ly = y + (line[i + 1] - y) * scale;
    minX = Math.min(minX, lx - 24 * scale);
    maxX = Math.max(maxX, lx + 24 * scale);
    minY = Math.min(minY, ly - 24 * scale);
    maxY = Math.max(maxY, ly + 24 * scale);
  }
  roi.x = Math.max(0, Math.floor(minX / unit));
  roi.y = Math.max(0, Math.floor(minY / unit));
  roi.width = Math.max(0, Math.min(width, Math.ceil(maxX / unit)) - roi.x);
  roi.height = Math.max(0, Math.min(height, Math.ceil(maxY / unit)) - roi.y);
}

function writePixel(out, i, z) {
  out[i] = z[0];
  out[i + 1] = z[1];
  out[i + 2] = z[2];
  out[i + 3] = z[3] * 255;
}

function getCoefficients(state, field, curved) {
  const hits = state.cache.hits;
  const table = state.cache.get(field, curved);
  if (state.cache.hits > hits) state.coeffCacheHits++;
  else state.coeffCacheMisses++;
  return table;
}

// Writes a packed dirty ROI at the origin of caller-owned ImageData. Its
// stride can be larger than the ROI so the same buffer serves every frame.
export function renderSweep05ToImageData(state, image, width, height, dpr = 1, theme = 'violet', scale = 1) {
  const { geometry: g, hull, order, cross, costs, seg, uv, old, sweep, tail, roi } = state;
  const { line, n, coord, c, s, oldField } = g;
  const weight = n ? smooth(g.mix / 0.12) : 0;
  const unit = 1 / dpr;
  rasterBounds(g, width, height, unit, scale, weight, roi);
  if (!roi.width || !roi.height || !image) return roi;
  const lut = RADIANCE[theme] ?? RADIANCE.violet;
  const out = image.data;
  const stride = image.width * 4;
  const step = unit / scale;
  const firstX = g.x + ((roi.x + 0.5) * unit - g.x) / scale;
  const firstY = g.y + ((roi.y + 0.5) * unit - g.y) / scale;
  const oldTable = n && weight < 1 ? getCoefficients(state, oldField, false) : null;
  const newTable = n ? getCoefficients(state, g.newField, true) : null;
  if (n) {
    sortByX(line, n, order);
    segments(line, coord, n, seg);
  }

  for (let row = 0; row < roi.height; row++) {
    const y = firstY + row * step;
    const Y = y - g.y;
    const offset = row * stride;
    out.fill(0, offset, offset + roi.width * 4);
    if (weight < 1) {
      for (let col = 0; col < roi.width; col++) {
        const X = firstX + col * step - g.x;
        const u = c * X + s * Y, v = -s * X + c * Y;
        if (oldTable) {
          cached(u, v, oldTable, lut, old, tail);
          old[3] *= 1 - weight;
        } else {
          rgba(u, v, oldField, lut, old, tail);
        }
        if (old[3] > 0) writePixel(out, offset + col * 4, old);
      }
    }
    if (!n) continue;

    const count = envelopeRow(line, n, y, 24, order, hull, cross, costs);
    let start = 0;
    for (let site = 0; site < count; site++) {
      const i = hull[site];
      const end = site + 1 === count ? roi.width
        : Math.min(roi.width, Math.max(start, Math.floor((cross[site + 1] - firstX) / step) + 1));
      const py = y - line[i * 2 + 1];
      const radiusX = Math.sqrt(576 - py * py);
      const px = line[i * 2];
      const left = Math.max(start, Math.floor((px - radiusX - firstX) / step));
      const right = Math.min(end, Math.ceil((px + radiusX - firstX) / step) + 1);
      for (let col = left; col < right; col++) {
        const x = firstX + col * step;
        let vertex = i;
        let d2 = distanceSquared(line, i, x, y);
        if (site + 1 < count && x === cross[site + 1]) {
          const alt = hull[site + 1];
          const altD2 = distanceSquared(line, alt, x, y);
          if (altD2 < d2 || (altD2 === d2 && alt < i)) {
            vertex = alt;
            d2 = altD2;
          }
        }
        if (d2 >= 576) continue;
        projectInto(x, y, line, n, vertex, seg, uv);
        cached(uv[0], uv[1], newTable, lut, sweep, tail);
        if (sweep[3] <= 0) continue;
        if (weight < 1) {
          const X = x - g.x;
          cached(c * X + s * Y, -s * X + c * Y, oldTable, lut, old, tail);
          blend(sweep, old, 1 - weight);
        }
        writePixel(out, offset + col * 4, sweep);
      }
      start = end;
    }
  }
  return roi;
}

export function renderSweep05FromSamples(p, v, a, points, {
  width = 620, height = 300, dpr = 1, theme = 'violet',
} = {}) {
  const state = createSweep05Renderer(points.length / 2);
  const image = { width, height, data: new Uint8ClampedArray(width * height * 4) };
  geometryFromSamples(p, v, a, points, points.length / 2, state.geometry, state.arc);
  const roi = renderSweep05ToImageData(state, image, width, height, dpr, theme);
  return { image, roi, geometry: state.geometry };
}
