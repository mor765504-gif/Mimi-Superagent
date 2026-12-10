// MO05 Opening Motion & Reduced-Motion Frosted Loader
// Preserves byte-exact MimiMotion physics, SVG paths, viewBoxes, and brand colors
// from design-system/fixtures/splash/* while enforcing production startup rules:
// - Parallel non-blocking cold-start overlay (never delays readiness/TTFB/first token)
// - Stops all rAF loops and removes DOM cleanly on ready or T.end
// - Never replays on resize, background resume, or route/window change
// - No debug query parameters (?t=, ?slow=, ?bench) or click/keyboard replay
// - Dynamic prefers-reduced-motion: static frosted glass surface (zero rAF)
// - Dynamic prefers-reduced-transparency / performance mode: opaque matte solid

const clamp01 = x => (x < 0 ? 0 : x > 1 ? 1 : x);

function cubicBezier(p1x, p1y, p2x, p2y) {
  const cx = 3 * p1x, bx = 3 * (p2x - p1x) - cx, ax = 1 - cx - bx;
  const cy = 3 * p1y, by = 3 * (p2y - p1y) - cy, ay = 1 - cy - by;
  const sx = t => ((ax * t + bx) * t + cx) * t;
  const sy = t => ((ay * t + by) * t + cy) * t;
  const dsx = t => (3 * ax * t + 2 * bx) * t + cx;
  return x => {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let t = x;
    for (let i = 0; i < 8; i++) {
      const e = sx(t) - x, d = dsx(t);
      if (Math.abs(e) < 1e-7) return sy(t);
      if (Math.abs(d) < 1e-6) break;
      t -= e / d;
    }
    let lo = 0, hi = 1;
    t = x;
    for (let i = 0; i < 40; i++) {
      const v = sx(t);
      if (Math.abs(v - x) < 1e-7) break;
      if (v < x) lo = t; else hi = t;
      t = (lo + hi) / 2;
    }
    return sy(t);
  };
}

const sabs = (v, eps) => Math.sqrt(v * v + eps * eps) - eps;
const bump = u => (u <= 0 ? 0 : u * u * Math.exp(2 * (1 - u)));

function spring(x0, v0, zeta, omega, t) {
  if (t <= 0) return x0;
  const wd = omega * Math.sqrt(1 - zeta * zeta);
  const e = Math.exp(-zeta * omega * t);
  return e * (x0 * Math.cos(wd * t) + ((v0 + zeta * omega * x0) / wd) * Math.sin(wd * t));
}

const LOGO = {
  pivot: [356, 583],
  dotC: [800, 305],
};

const WORD = {
  base: 61,
  letters: [
    { cx: 26, top: 4, dx: -13 },
    { cx: 67, top: 23, dx: -4 },
    { cx: 110, top: 19.5, dx: 4 },
    { cx: 153, top: 23, dx: 13 },
  ],
  idots: [{ cx: 67, cy: 11, letter: 1 }, { cx: 153, cy: 11, letter: 3 }],
};

const T = {
  draw: [0, 0.54],
  glide: 0.75,
  launch: 0.40,
  letters: [0.64, 0.68, 0.72, 0.76],
  hoverStart: 1.5,
  end: 2.0,
};

const easeDraw = cubicBezier(0.5, 0, 0.15, 1);

const JUMP = { y0: 64, apex: -36, g: 6500, k: 0.00035, eps: 120, zeta: 0.44, omega: (2 * Math.PI) / 0.34 };
JUMP.tRise = Math.sqrt((2 * (JUMP.y0 - JUMP.apex)) / JUMP.g);
JUMP.tFall = Math.sqrt((2 * -JUMP.apex) / JUMP.g);
JUMP.tImpact = JUMP.tRise + JUMP.tFall;
JUMP.v0 = -JUMP.g * JUMP.tRise;
JUMP.vi = JUMP.g * JUMP.tFall;

const DOT = {
  d0: [34, 300],
  throwK: 3.2,
  zeta: 0.82,
  omega: (2 * Math.PI) / 0.52,
  scaleZeta: 0.72,
  scaleOmega: (2 * Math.PI) / 0.36,
  stretchK: 0.0011,
  stretchMax: 0.55,
  hoverY: -58,
  liftA: 26,
  liftT: 0.15,
  dropG: 7200,
  settleZeta: 0.5,
  settleOmega: (2 * Math.PI) / 0.2,
  squashK: 0.013,
  bottom: 406,
};

function create(cfg) {
  const lu = cfg.logoUnitsPerPx, wu = cfg.wordUnitsPerPx;
  const impacts = T.letters.map(t => t + JUMP.tImpact);
  const thudAmp = [0.9, 0.75, 0.65, 0.55];
  const shockAt = t => {
    let s = 0;
    for (let j = 0; j < impacts.length; j++) s += thudAmp[j] * bump((t - impacts[j]) / 0.08);
    return s;
  };

  const H = DOT.hoverY;
  const v0 = [-DOT.d0[0] * DOT.throwK, -(DOT.d0[1] - H) * DOT.throwK];
  const rise = tau => [
    spring(DOT.d0[0], v0[0], DOT.zeta, DOT.omega, tau),
    H + spring(DOT.d0[1] - H, v0[1], DOT.zeta, DOT.omega, tau),
  ];
  const riseV = tau => {
    const e = 1e-5, a = rise(tau + e), b = rise(tau - e);
    return [(a[0] - b[0]) / (2 * e), (a[1] - b[1]) / (2 * e)];
  };
  const landAt = impacts[impacts.length - 1];
  const lift = (t, td) => {
    const u = clamp01((t - (td - DOT.liftT)) / DOT.liftT);
    const sn = Math.sin((Math.PI / 2) * u);
    return -DOT.liftA * sn * sn;
  };
  const fallTime = td => {
    const y = rise(td - T.launch)[1] + lift(td, td);
    const v = riseV(td - T.launch)[1];
    const g = DOT.dropG;
    return (-v + Math.sqrt(v * v - 2 * g * y)) / g;
  };
  let lo = T.launch + 0.3, hi = landAt - 0.02;
  for (let i = 0; i < 60; i++) {
    const mid = (lo + hi) / 2;
    if (mid + fallTime(mid) > landAt) hi = mid; else lo = mid;
  }
  const tDrop = (lo + hi) / 2;
  const yD = rise(tDrop - T.launch)[1] + lift(tDrop, tDrop);
  const vD = riseV(tDrop - T.launch)[1];
  const vLand = vD + DOT.dropG * (landAt - tDrop);

  function dotPos(tau) {
    const t = tau + T.launch;
    const x = rise(tau)[0];
    let y;
    if (t < tDrop) {
      y = rise(tau)[1] + lift(t, tDrop);
    } else if (t < landAt) {
      const u = t - tDrop;
      y = yD + vD * u + 0.5 * DOT.dropG * u * u;
    } else {
      y = spring(0, vLand, DOT.settleZeta, DOT.settleOmega, t - landAt);
    }
    return [x, y];
  }

  function letterState(i, t) {
    const L = WORD.letters[i];
    const letterH = WORD.base - L.top;
    const tau = t - T.letters[i];
    let y, sy, dx;
    if (tau <= 0) {
      return { visible: false, dx: L.dx, y: JUMP.y0, sx: 1, sy: 1, H: letterH, cx: L.cx };
    }
    const u = clamp01(tau / JUMP.tImpact);
    dx = L.dx * Math.pow(1 - u, 3);
    if (tau < JUMP.tImpact) {
      const v = JUMP.v0 + JUMP.g * tau;
      y = JUMP.y0 + JUMP.v0 * tau + 0.5 * JUMP.g * tau * tau;
      sy = 1 + JUMP.k * sabs(v, JUMP.eps);
    } else {
      const vi = JUMP.vi, e = JUMP.eps;
      const s0 = JUMP.k * sabs(vi, e);
      const sv0 = -vi / letterH + (JUMP.k * JUMP.g * vi) / Math.sqrt(vi * vi + e * e);
      y = 0;
      sy = 1 + spring(s0, sv0, JUMP.zeta, JUMP.omega, tau - JUMP.tImpact);
    }
    const sx = 1 / Math.sqrt(sy);
    return { visible: true, dx, y, sx, sy, H: letterH, cx: L.cx };
  }

  function sample(t) {
    const o = {};
    const dp = clamp01((t - T.draw[0]) / (T.draw[1] - T.draw[0]));
    o.drawP = easeDraw(dp);
    o.inkOpacity = (() => {
      const u = clamp01(t / 0.06);
      return u * u * (3 - 2 * u);
    })();
    o.drawDone = t >= T.draw[1];

    const ug = clamp01(t / T.glide);
    o.rootTx = -38 * Math.pow(1 - ug, 4);
    o.rootTy = 0;
    o.inkAngle = 0;
    o.inkTy = 0;

    const tau = t - T.launch;
    if (tau <= 0) {
      o.dot = { visible: false };
    } else {
      const p = dotPos(tau);
      const h = 1e-4, p2 = dotPos(tau + h), p1 = dotPos(Math.max(0, tau - h));
      const vx = (p2[0] - p1[0]) / (2 * h), vy = (p2[1] - p1[1]) / (2 * h);
      const w = 0.024;
      const boxV = u => {
        const a1 = dotPos(u + w), b1 = dotPos(Math.max(1e-6, u - w));
        const dw = u + w - Math.max(1e-6, u - w);
        return [(a1[0] - b1[0]) / dw, (a1[1] - b1[1]) / dw];
      };
      let sx_ = 0, sy_ = 0, ws = 0;
      for (let k = -4; k <= 4; k++) {
        const wk = 5 - Math.abs(k), v = boxV(tau + k * 0.006);
        sx_ += wk * v[0];
        sy_ += wk * v[1];
        ws += wk;
      }
      sx_ /= ws;
      sy_ /= ws;
      const speed = Math.sqrt(sx_ * sx_ + sy_ * sy_ + 260 * 260) - 260;
      const st = 1 + DOT.stretchMax * Math.tanh((DOT.stretchK * speed) / DOT.stretchMax);
      const sc = 1 - spring(1, 0, DOT.scaleZeta, DOT.scaleOmega, tau);
      let hover = 0;
      if (t > T.hoverStart) hover = (-1.6 * lu * (1 - Math.cos((2 * Math.PI * (t - T.hoverStart)) / 4.0))) / 2;
      let ux = 0, uy = 1;
      const vm = Math.hypot(vx, vy);
      if (vm > 1e-6) {
        ux = vx / vm;
        uy = vy / vm;
      }
      const a = sc * (1 / Math.sqrt(st)), b = sc * st;
      const m11 = a + (b - a) * ux * ux, m12 = (b - a) * ux * uy, m21 = m12, m22 = a + (b - a) * uy * uy;
      const q = t > landAt ? DOT.squashK * Math.max(0, p[1]) : 0;
      const qx = 1 + q * 0.6, qy = 1 - q;
      const [cx, cy] = LOGO.dotC, by = DOT.bottom;
      const A11 = qx * m11, A12 = qx * m12, A21 = qy * m21, A22 = qy * m22;
      const ex = cx - (m11 * cx + m12 * cy), ey = cy - (m21 * cx + m22 * cy);
      const tx = p[0], ty = p[1] + hover;
      o.dot = {
        visible: true,
        x: tx,
        y: ty,
        sc,
        st,
        speed,
        q,
        m: [A11, A21, A12, A22, qx * ex + (1 - qx) * cx + tx, qy * ey + (1 - qy) * by + ty],
      };
    }

    o.letters = WORD.letters.map((_, i) => {
      const s = letterState(i, t);
      const B = WORD.base;
      s.m = [s.sx, 0, 0, s.sy, s.dx + s.cx - s.sx * s.cx, s.y + B - s.sy * B];
      s.topY = s.y + B - s.sy * s.H;
      return s;
    });

    o.idots = WORD.idots.map(d => {
      const t0 = impacts[d.letter] + 0.03;
      const tt = t - t0;
      if (tt <= 0) return { visible: false };
      const k = 1 - spring(1, 0, 0.42, (2 * Math.PI) / 0.3, tt);
      const sc = Math.max(0, k);
      const dy = 9 * (1 - k);
      return { visible: true, sc, dy, m: [sc, 0, 0, sc, d.cx - sc * d.cx, d.cy + dy - sc * d.cy] };
    });

    o.wordTy = shockAt(t) * wu;
    o.settled = t >= T.end;
    return o;
  }

  return { sample, T, JUMP, impacts, tDrop, landAt, vLand };
}

export const MimiMotion = Object.freeze({ create, cubicBezier, spring, bump, T, JUMP, DOT, WORD, LOGO });

// Byte-exact SVG paths from design-system/fixtures/splash/splash-light.html & splash-dark.html
const STROKE_PATH = 'M222 402 C212 470 200 530 204 600 C210 700 250 762 305 762 C372 762 430 660 490 660 C550 660 582 734 636 734 C692 734 735 682 786 664';
const INK_PATH = 'M287.10 836.94C273.41 835.17 259.78 831.07 246.98 825.14C234.19 819.21 222.26 811.47 211.64 802.38C201.02 793.30 191.72 782.88 183.71 771.58C175.71 760.28 168.99 748.12 163.30 735.45C157.60 722.78 152.91 709.62 149.01 696.17C145.11 682.72 142.00 668.97 139.60 655.04C137.20 641.11 135.54 626.99 134.58 612.87C133.63 598.74 133.39 584.63 133.65 570.70C133.92 556.78 134.67 543.05 135.52 529.45C136.37 515.86 137.28 502.38 138.14 488.69C139.00 475.00 139.79 461.06 141.15 446.80C142.52 432.55 144.51 417.95 148.28 403.79C152.06 389.63 157.72 375.94 165.82 364.32C173.93 352.71 184.50 343.24 196.54 337.52C208.59 331.79 222.01 329.86 234.59 332.20C247.18 334.54 258.81 341.14 267.69 350.91C276.56 360.68 282.65 373.54 285.84 387.52C289.03 401.51 289.41 416.52 288.26 431.05C287.12 445.59 284.54 459.61 281.89 473.02C279.25 486.42 276.54 499.28 274.44 512.48C272.33 525.68 270.79 539.33 270.12 553.91C269.45 568.49 269.65 584.02 271.21 599.43C272.78 614.85 275.75 630.06 280.56 642.82C285.36 655.58 292.03 665.78 300.35 671.68C308.66 677.59 318.59 679.15 329.34 676.58C340.10 674.00 351.63 667.35 363.33 658.61C375.03 649.87 386.90 639.15 398.90 628.94C410.90 618.74 423.07 609.11 435.54 601.89C448.01 594.66 460.81 589.85 473.75 588.21C486.69 586.57 499.74 588.11 512.53 592.51C525.33 596.91 537.84 604.18 549.96 612.87C562.08 621.56 573.83 631.61 585.37 640.68C596.91 649.74 608.28 657.71 619.63 662.40C630.98 667.09 642.31 668.41 653.74 665.92C665.16 663.43 676.67 657.13 688.57 648.91C700.46 640.70 712.79 630.71 725.85 622.08C738.90 613.45 752.74 606.32 766.80 603.03C780.87 599.73 795.15 600.31 807.86 604.88C820.57 609.44 831.61 617.92 838.94 628.49C846.27 639.06 849.80 651.60 848.91 663.93C848.02 676.26 842.73 688.31 834.38 698.94C826.03 709.57 814.74 718.81 802.55 726.92C790.36 735.03 777.36 742.10 764.70 748.94C752.03 755.79 739.66 762.48 727.45 769.24C715.24 775.99 703.12 782.80 690.60 788.75C678.08 794.69 665.14 799.70 651.85 802.35C638.55 805.00 624.93 805.21 611.47 802.44C598.00 799.67 584.72 793.90 571.88 786.36C559.05 778.83 546.65 769.62 534.58 761.28C522.51 752.95 510.75 745.63 499.16 741.56C487.56 737.50 476.14 736.77 464.91 739.80C453.67 742.83 442.66 749.57 431.78 758.46C420.90 767.35 410.17 778.28 399.21 788.88C388.25 799.48 377.03 809.67 365.17 817.72C353.31 825.77 340.79 831.68 327.65 834.90C314.52 838.13 300.80 838.71 287.10 836.94Z';
const DOT_PATH = 'M796.13 406.41C787.86 405.59 779.69 403.40 772.16 399.97C764.64 396.54 757.78 391.87 751.92 386.24C746.05 380.62 741.20 374.06 737.23 366.95C733.26 359.85 730.15 352.23 727.51 344.41C724.87 336.59 722.66 328.58 720.73 320.52C718.79 312.46 717.14 304.33 716.08 296.17C715.03 288.01 714.62 279.81 715.34 271.73C716.06 263.65 717.94 255.68 721.14 248.18C724.34 240.69 728.86 233.67 734.45 227.54C740.04 221.41 746.68 216.18 753.94 212.15C761.21 208.12 769.09 205.30 777.15 203.82C785.22 202.35 793.48 202.22 801.55 203.39C809.61 204.55 817.49 207.01 824.88 210.55C832.27 214.09 839.17 218.70 845.42 224.08C851.67 229.45 857.28 235.60 862.16 242.24C867.05 248.88 871.22 256.03 874.63 263.50C878.04 270.97 880.69 278.77 882.51 286.76C884.34 294.75 885.34 302.93 885.46 311.14C885.59 319.35 884.84 327.60 883.16 335.67C881.49 343.74 878.88 351.63 875.34 359.07C871.79 366.51 867.29 373.49 861.92 379.69C856.54 385.88 850.29 391.27 843.35 395.55C836.41 399.83 828.78 403.00 820.78 404.85C812.78 406.70 804.41 407.24 796.13 406.41Z';

const playedDocs = new WeakSet();

const SPLASH_CSS = `
.mimi-splash {
  --ms-bg: #FFFFFF;
  --ms-ink: #121213;
  --ms-dot: #3757FF;
  --ms-word: #121213;
  position: fixed;
  inset: 0;
  z-index: 9999;
  display: grid;
  place-items: center;
  background: var(--ms-bg);
  opacity: 1;
  transition: opacity 160ms cubic-bezier(0.22, 1, 0.36, 1);
  pointer-events: auto;
}
.mimi-splash[data-splash-theme="dark"] {
  --ms-bg: #000000;
  --ms-ink: #F5F5F7;
  --ms-dot: #4A68FF;
  --ms-word: #F5F5F7;
}
.mimi-splash.mimi-splash--frosted {
  background: rgba(252, 253, 254, 0.78);
  backdrop-filter: blur(22px) saturate(160%);
  -webkit-backdrop-filter: blur(22px) saturate(160%);
}
.mimi-splash[data-splash-theme="dark"].mimi-splash--frosted {
  background: rgba(13, 16, 22, 0.80);
}
.mimi-splash.mimi-splash--matte {
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
  background: var(--ms-bg);
  transition: none;
}
.mimi-splash.is-leaving {
  opacity: 0;
  pointer-events: none;
}
.mimi-splash-stage {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: min(2.8vw, 1.5vh);
  margin-bottom: 4vh;
  padding: 0;
  border-radius: 0;
  background: transparent;
  border: none;
  box-shadow: none;
}
.mimi-splash--frosted .mimi-splash-stage,
.mimi-splash[data-splash-theme="dark"].mimi-splash--frosted .mimi-splash-stage {
  background: transparent;
  border: none;
  box-shadow: none;
}
.mimi-splash svg { display: block; width: 100%; height: auto; overflow: visible; shape-rendering: geometricPrecision; }
.mimi-splash-mark { width: min(16vw, 8.9vh, 112px); min-width: 64px; }
.mimi-splash-word { width: min(13.5vw, 7.4vh, 96px); min-width: 54px; }
.mimi-splash .ms-stroke { fill: none; stroke: #fff; stroke-width: 190; stroke-linecap: round; stroke-linejoin: round; }
.mimi-splash .ms-ink { fill: var(--ms-ink); }
.mimi-splash .ms-dot { fill: var(--ms-dot); }
.mimi-splash .ms-letters { fill: none; stroke: var(--ms-word); stroke-width: 10; stroke-linecap: round; stroke-linejoin: round; }
.mimi-splash-status {
  margin-top: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ms-ink);
  opacity: 0.72;
}
`;

function detectSurfaceMode(doc, win) {
  const host = win?.__mimiHost || globalThis.__mimiHost || {};
  const mqMotion = win?.matchMedia?.('(prefers-reduced-motion: reduce)');
  const mqTrans = win?.matchMedia?.('(prefers-reduced-transparency: reduce)');
  const perf = doc?.documentElement?.dataset?.presentationMode === 'performance';
  const reduceMotion = Boolean(host.reduceMotion || mqMotion?.matches);
  const reduceTransparency = Boolean(host.reduceTransparency || mqTrans?.matches || perf);

  if (reduceTransparency) return { mode: 'matte', reduceMotion, reduceTransparency };
  if (reduceMotion) return { mode: 'frosted', reduceMotion, reduceTransparency };
  return { mode: 'motion', reduceMotion, reduceTransparency };
}

function isDarkAppearance(doc, win) {
  const t = doc?.documentElement?.dataset?.theme;
  if (t === 'dark') return true;
  if (t === '' && doc?.documentElement?.dataset?.themeMode === 'light') return false;
  return Boolean(win?.matchMedia?.('(prefers-color-scheme: dark)')?.matches);
}

/**
 * Mount the non-blocking MO05 cold-start splash.
 * Runs in parallel with app boot, stops all rAF on T.end or markReady(),
 * and never replays on resize or background resume.
 */
export function mountOpeningSplash({ doc = globalThis.document, force = false } = {}) {
  const noop = {
    markReady() {},
    fail() {},
    dispose() {},
    state: () => ({ mode: 'skipped', active: false, rafId: 0, settled: true }),
  };
  if (!doc?.body || !doc?.createElement) return noop;
  const win = doc.defaultView || globalThis;
  // macOS native shell renders its own MO05 cold-start splash; avoid a duplicate web splash.
  if (!force && win?.__mimiHost?.nativeSplash === true) return noop;
  if (!force && playedDocs.has(doc)) return noop;
  playedDocs.add(doc);

  const dark = isDarkAppearance(doc, win);
  const langEn = String(doc.documentElement?.lang || '').toLowerCase().startsWith('en');

  let styleEl = doc.getElementById?.('mimi-opening-splash-css');
  if (!styleEl && doc.head) {
    styleEl = doc.createElement('style');
    styleEl.id = 'mimi-opening-splash-css';
    styleEl.textContent = SPLASH_CSS;
    doc.head.append(styleEl);
  }

  const overlay = doc.createElement('div');
  overlay.id = 'mimi-opening-splash';
  overlay.className = 'mimi-splash';
  overlay.dataset.splashTheme = dark ? 'dark' : 'light';
  overlay.setAttribute('role', 'status');
  overlay.setAttribute('aria-live', 'polite');
  overlay.setAttribute('aria-label', langEn ? 'Starting Mimi' : '正在启动秘秘');

  overlay.innerHTML = `
    <div class="mimi-splash-stage">
      <div class="mimi-splash-mark">
        <svg data-ms-logo viewBox="125 198 770 642" aria-hidden="true">
          <defs>
            <mask id="ms-reveal" maskUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024">
              <path data-ms-stroke class="ms-stroke" d="${STROKE_PATH}" />
            </mask>
          </defs>
          <g data-ms-root>
            <g data-ms-inkg>
              <path data-ms-ink class="ms-ink" mask="url(#ms-reveal)" opacity="0" d="${INK_PATH}" />
            </g>
            <g data-ms-dot visibility="hidden"><path class="ms-dot" d="${DOT_PATH}" /></g>
          </g>
        </svg>
      </div>
      <div class="mimi-splash-word" aria-label="Mimi">
        <svg data-ms-wordsvg viewBox="-1 4 160 58" aria-hidden="true">
          <defs>
            <clipPath id="ms-baseline"><rect x="-20" y="-20" width="200" height="81.5" /></clipPath>
          </defs>
          <g data-ms-wordg>
            <g data-ms-letters class="ms-letters" clip-path="url(#ms-baseline)">
              <path data-ms-l="0" transform="translate(0 64)" d="M5 56 V9 L26 40 L47 9 V56" />
              <path data-ms-l="1" transform="translate(0 64)" d="M67 28 V56" />
              <path data-ms-l="2" transform="translate(0 64)" d="M87 56 V36 C87 29 92 24.5 98.5 24.5 C105 24.5 110 29 110 36 V56 M110 36 C110 29 115 24.5 121.5 24.5 C128 24.5 133 29 133 36 V56" />
              <path data-ms-l="3" transform="translate(0 64)" d="M153 28 V56" />
            </g>
            <g data-ms-i="0" visibility="hidden"><circle class="ms-dot" cx="67" cy="11" r="5.8" /></g>
            <g data-ms-i="1" visibility="hidden"><circle class="ms-dot" cx="153" cy="11" r="5.8" /></g>
          </g>
        </svg>
      </div>
      <div class="mimi-splash-status" data-ms-status hidden>${langEn ? 'Preparing workspace…' : '正在准备空间…'}</div>
    </div>
  `;

  doc.body.append(overlay);

  const q = s => overlay.querySelector(s);
  const el = {
    logo: q('[data-ms-logo]'),
    wordSvg: q('[data-ms-wordsvg]'),
    stroke: q('[data-ms-stroke]'),
    root: q('[data-ms-root]'),
    inkG: q('[data-ms-inkg]'),
    ink: q('[data-ms-ink]'),
    dot: q('[data-ms-dot]'),
    wordG: q('[data-ms-wordg]'),
    letters: q('[data-ms-letters]'),
    l: [0, 1, 2, 3].map(i => q(`[data-ms-l="${i}"]`)),
    i: [q('[data-ms-i="0"]'), q('[data-ms-i="1"]')],
    status: q('[data-ms-status]'),
  };

  const setAttr = (node, attr, val) => {
    if (!node) return;
    if (val === null) node.removeAttribute(attr);
    else node.setAttribute(attr, val);
  };
  const f = n => (Math.abs(n) < 1e-5 ? 0 : +n.toFixed(4));
  const mat = m => `matrix(${m.map(f).join(' ')})`;

  const logoRect = el.logo?.getBoundingClientRect?.() || { width: 96 };
  const wordRect = el.wordSvg?.getBoundingClientRect?.() || { width: 82 };
  const lu = 770 / Math.max(1, logoRect.width || 96);
  const wu = 160 / Math.max(1, wordRect.width || 82);
  const motion = MimiMotion.create({ logoUnitsPerPx: lu, wordUnitsPerPx: wu });
  const strokeLen = Math.ceil(el.stroke?.getTotalLength?.() || 960) + 1;
  if (el.stroke?.style) el.stroke.style.strokeDasharray = `${strokeLen} ${strokeLen + 400}`;

  let rafId = 0;
  let leaveTimer = 0;
  let t0 = null;
  let disposed = false;
  let ready = false;
  let currentSurface = detectSurfaceMode(doc, win);

  function renderFrame(t) {
    const o = motion.sample(t);
    if (!o.drawDone) {
      setAttr(el.ink, 'mask', 'url(#ms-reveal)');
      if (el.stroke?.style) el.stroke.style.strokeDashoffset = (strokeLen * (1 - o.drawP)).toFixed(2);
    } else {
      setAttr(el.ink, 'mask', null);
    }
    setAttr(el.ink, 'opacity', o.inkOpacity >= 1 ? null : String(f(o.inkOpacity)));

    const settled = o.settled;
    setAttr(el.root, 'transform', settled ? null : `translate(${f(o.rootTx)} ${f(o.rootTy)})`);
    setAttr(el.inkG, 'transform', settled ? null : `rotate(${f(o.inkAngle)} 356 583) translate(0 ${f(o.inkTy)})`);

    if (o.dot.visible) {
      setAttr(el.dot, 'visibility', null);
      setAttr(el.dot, 'transform', settled ? null : mat(o.dot.m));
    } else {
      setAttr(el.dot, 'visibility', 'hidden');
    }

    o.letters.forEach((s, idx) => setAttr(el.l[idx], 'transform', settled ? null : mat(s.m)));
    setAttr(el.letters, 'clip-path', settled ? null : 'url(#ms-baseline)');

    o.idots.forEach((d, idx) => {
      if (!d.visible) {
        setAttr(el.i[idx], 'visibility', 'hidden');
        return;
      }
      setAttr(el.i[idx], 'visibility', null);
      setAttr(el.i[idx], 'transform', settled ? null : mat(d.m));
    });
    setAttr(el.wordG, 'transform', settled ? null : `translate(0 ${f(o.wordTy)})`);
    return o;
  }

  function stopRaf() {
    if (rafId && typeof win.cancelAnimationFrame === 'function') {
      win.cancelAnimationFrame(rafId);
    }
    rafId = 0;
  }

  function applySurfaceMode(surface) {
    currentSurface = surface;
    overlay.dataset.splashMode = surface.mode;
    overlay.classList.toggle('mimi-splash--frosted', surface.mode === 'frosted');
    overlay.classList.toggle('mimi-splash--matte', surface.mode === 'matte');
    if (el.status) el.status.hidden = surface.mode === 'motion';

    if (surface.reduceMotion || surface.mode !== 'motion') {
      stopRaf();
      // Static settled brand mark + wordmark without any bounce/draw rAF loop
      renderFrame(T.end + 1);
      return false;
    }
    return true;
  }

  function finishAndTeardown({ immediate = false } = {}) {
    if (disposed) return;
    stopRaf();
    if (immediate || currentSurface.reduceMotion || currentSurface.mode === 'matte') {
      dispose();
      return;
    }
    overlay.classList.add('is-leaving');
    leaveTimer = win.setTimeout?.(() => dispose(), 170) || 0;
  }

  function tick(now) {
    if (disposed) return;
    if (currentSurface.reduceMotion || currentSurface.mode !== 'motion') {
      stopRaf();
      return;
    }
    if (t0 === null) t0 = now;
    const t = Math.max(0, (now - t0) / 1000);
    const frame = renderFrame(t);
    if (frame.settled || t >= T.end) {
      stopRaf();
      if (ready) finishAndTeardown();
      return;
    }
    rafId = win.requestAnimationFrame?.(tick) || 0;
  }

  const mqMotion = win?.matchMedia?.('(prefers-reduced-motion: reduce)');
  const mqTrans = win?.matchMedia?.('(prefers-reduced-transparency: reduce)');
  const onPrefChange = () => {
    if (disposed) return;
    const next = detectSurfaceMode(doc, win);
    applySurfaceMode(next);
    if (ready) finishAndTeardown({ immediate: next.reduceMotion || next.mode === 'matte' });
  };
  mqMotion?.addEventListener?.('change', onPrefChange);
  mqTrans?.addEventListener?.('change', onPrefChange);
  win?.addEventListener?.('mimi:host-traits', onPrefChange);

  const shouldAnimate = applySurfaceMode(currentSurface);
  if (shouldAnimate && typeof win.requestAnimationFrame === 'function') {
    renderFrame(0);
    rafId = win.requestAnimationFrame(tick);
  } else {
    renderFrame(T.end + 1);
  }
  const watchdog = win?.setTimeout?.(() => finishAndTeardown(), 6000) || 0;

  function dispose() {
    if (disposed) return;
    disposed = true;
    stopRaf();
    if (watchdog) win.clearTimeout?.(watchdog);
    if (leaveTimer) win.clearTimeout?.(leaveTimer);
    leaveTimer = 0;
    mqMotion?.removeEventListener?.('change', onPrefChange);
    mqTrans?.removeEventListener?.('change', onPrefChange);
    win?.removeEventListener?.('mimi:host-traits', onPrefChange);
    overlay.remove();
  }

  return {
    markReady() {
      ready = true;
      if (disposed) return;
      if (currentSurface.reduceMotion || currentSurface.mode !== 'motion' || !rafId) {
        finishAndTeardown({ immediate: currentSurface.reduceMotion || currentSurface.mode === 'matte' });
        return;
      }
      // Do not artificially block UI readiness; finish swiftly once app is interactive.
      finishAndTeardown();
    },
    fail() {
      finishAndTeardown({ immediate: true });
    },
    dispose,
    state: () => ({
      mode: currentSurface.mode,
      active: !disposed,
      rafId,
      settled: !rafId,
      ready,
      theme: overlay.dataset.splashTheme,
    }),
  };
}
