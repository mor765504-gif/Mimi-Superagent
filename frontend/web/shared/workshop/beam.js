// Original Mimi arc-following tapered luminous beam (code-rendered SVG polygon).
// Visual authority: Mimi original preview (both ends taper to sharp points, wider
// bright mid-section, short pure-white inner core, subtle local colored bloom).
// Engineering mechanics inspired by Lancer v1.0.1 (MIT License, raylee-ai/lancer:
// packages/light-ui/src/light-layer.ts, geometry.ts, svg.ts): stable event_id /
// dedupeKey deduplication, dynamic endpoint tracking, single active rAF loop,
// batched DOM read/write, idle frame stop, and deterministic cleanup.

const SVG_NS = 'http://www.w3.org/2000/svg';
const firedKeys = new Set();
const activeFlights = new Set();

let rafId = 0;
let schedulerView = null;
let schedulerDoc = null;
let listenersAttached = false;
let endpointsDirty = true;
let filterSeq = 0;

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function cubicEase(u) {
  // Smooth ease matching cubic-bezier(0.45, 0.05, 0.4, 1)
  const t = clamp(u, 0, 1);
  return t < 0.5
    ? 2.2 * t * t * (1 - 0.1 * t)
    : 1 - Math.pow(-2 * t + 2, 2.35) / 2;
}

export function computeBezierEndpoints(rectA, rectB) {
  const x0 = rectA.right - 12;
  const y0 = rectA.top + rectA.height / 2;
  const x1 = rectB.left + rectB.width / 2;
  const y1 = rectB.top + rectB.height / 2;
  const dx = x1 - x0;
  const lift = Math.min(120, Math.abs(dx) * 0.18);
  return {
    p0: { x: x0, y: y0 },
    p1: { x: x0 + dx * 0.4, y: Math.min(y0, y1) - lift },
    p2: { x: x1 - dx * 0.25, y: y1 - lift * 0.3 },
    p3: { x: x1, y: y1 },
  };
}

export function evaluateCubicBezier(p0, p1, p2, p3, t) {
  const mt = 1 - t;
  const mt2 = mt * mt;
  const t2 = t * t;
  const x = mt2 * mt * p0.x + 3 * mt2 * t * p1.x + 3 * mt * t2 * p2.x + t2 * t * p3.x;
  const y = mt2 * mt * p0.y + 3 * mt2 * t * p1.y + 3 * mt * t2 * p2.y + t2 * t * p3.y;
  const dx = 3 * mt2 * (p1.x - p0.x) + 6 * mt * t * (p2.x - p1.x) + 3 * t2 * (p3.x - p2.x);
  const dy = 3 * mt2 * (p1.y - p0.y) + 6 * mt * t * (p2.y - p1.y) + 3 * t2 * (p3.y - p2.y);
  const len = Math.hypot(dx, dy) || 1;
  return { x, y, tx: dx / len, ty: dy / len, nx: -dy / len, ny: dx / len };
}

export function buildArcLengthTable(p0, p1, p2, p3, samples = 48) {
  const table = [];
  let prev = evaluateCubicBezier(p0, p1, p2, p3, 0);
  let totalLength = 0;
  table.push({ t: 0, s: 0, ...prev });
  for (let i = 1; i <= samples; i++) {
    const t = i / samples;
    const pt = evaluateCubicBezier(p0, p1, p2, p3, t);
    totalLength += Math.hypot(pt.x - prev.x, pt.y - prev.y);
    table.push({ t, s: totalLength, ...pt });
    prev = pt;
  }
  return { table, totalLength };
}

export function sampleByArcLength(table, s) {
  if (!table.length) return { x: 0, y: 0, tx: 1, ty: 0, nx: 0, ny: 1 };
  const clamped = clamp(s, 0, table[table.length - 1].s);
  let lo = 0;
  let hi = table.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (table[mid].s <= clamped) lo = mid;
    else hi = mid;
  }
  const a = table[lo];
  const b = table[hi];
  const span = b.s - a.s;
  const f = span > 1e-6 ? (clamped - a.s) / span : 0;
  const nx = a.nx + (b.nx - a.nx) * f;
  const ny = a.ny + (b.ny - a.ny) * f;
  const nLen = Math.hypot(nx, ny) || 1;
  return {
    x: a.x + (b.x - a.x) * f,
    y: a.y + (b.y - a.y) * f,
    nx: nx / nLen,
    ny: ny / nLen,
  };
}

export function taperProfile(w, skew = 0.92, exponent = 1.25) {
  if (w <= 0 || w >= 1) return 0;
  const skewed = Math.pow(clamp(w, 0, 1), skew);
  return Math.pow(Math.sin(Math.PI * skewed), exponent);
}

export function buildTaperedRibbonPath(table, sStart, sEnd, peakHalfWidth, steps = 20, skew = 0.92, exponent = 1.25) {
  const span = sEnd - sStart;
  if (span <= 0.5 || peakHalfWidth <= 0) return { d: '', samples: [] };
  const upper = [];
  const lower = [];
  const samples = [];
  for (let i = 0; i <= steps; i++) {
    const w = i / steps;
    const s = sStart + span * w;
    const pt = sampleByArcLength(table, s);
    const hw = peakHalfWidth * taperProfile(w, skew, exponent);
    const ux = +(pt.x + pt.nx * hw).toFixed(2);
    const uy = +(pt.y + pt.ny * hw).toFixed(2);
    const lx = +(pt.x - pt.nx * hw).toFixed(2);
    const ly = +(pt.y - pt.ny * hw).toFixed(2);
    upper.push(`${i === 0 ? 'M' : 'L'} ${ux} ${uy}`);
    lower.push(`L ${lx} ${ly}`);
    samples.push({ w, s, x: pt.x, y: pt.y, nx: pt.nx, ny: pt.ny, halfWidth: hw });
  }
  lower.reverse();
  return { d: `${upper.join(' ')} ${lower.join(' ')} Z`, samples };
}

export function buildTaperedBeamPaths(rectA, rectB, progress, opts = {}) {
  const { p0, p1, p2, p3 } = computeBezierEndpoints(rectA, rectB);
  const { table, totalLength } = buildArcLengthTable(p0, p1, p2, p3, 48);
  if (totalLength < 2) {
    return { bodyPath: '', corePath: '', bloomPath: '', opacity: 0, totalLength, bodyPeakWidth: 0, corePeakWidth: 0 };
  }
  const t = clamp(progress, 0, 1);
  const eased = cubicEase(t);
  const bodyLength = Math.min(totalLength, opts.bodyLength ?? clamp(totalLength * 0.34, 78, 112));
  const bodyPeakHalf = (opts.bodyPeakWidth ?? 4.2) / 2;
  const corePeakHalf = (opts.corePeakWidth ?? 1.85) / 2;
  const bloomPeakHalf = bodyPeakHalf + (opts.bloomPad ?? 1.25);

  const headPos = eased * (totalLength + bodyLength * 0.35);
  const sEnd = clamp(headPos, 0, totalLength);
  const sStart = clamp(headPos - bodyLength, 0, totalLength);
  const activeSpan = sEnd - sStart;

  const coreStart = sStart + activeSpan * 0.34;
  const coreEnd = sStart + activeSpan * 0.68;

  const body = buildTaperedRibbonPath(table, sStart, sEnd, bodyPeakHalf, 22, 0.92, 1.22);
  const core = buildTaperedRibbonPath(table, coreStart, coreEnd, corePeakHalf, 14, 0.95, 1.18);
  const bloom = buildTaperedRibbonPath(table, sStart, sEnd, bloomPeakHalf, 18, 0.92, 1.3);

  let opacity = 1;
  if (t < 0.12) opacity = t / 0.12;
  else if (t > 0.85) opacity = Math.max(0, (1 - t) / 0.15);

  return {
    bodyPath: body.d,
    corePath: core.d,
    bloomPath: bloom.d,
    bodySamples: body.samples,
    coreSamples: core.samples,
    opacity: +clamp(opacity, 0, 1).toFixed(3),
    totalLength,
    bodyPeakWidth: bodyPeakHalf * 2,
    corePeakWidth: corePeakHalf * 2,
    sStart,
    sEnd,
    coreStart,
    coreEnd,
  };
}

function createSvgElement(doc, tag) {
  if (typeof doc.createElementNS === 'function') {
    return doc.createElementNS(SVG_NS, tag);
  }
  return doc.createElement(tag);
}

function markEndpointsDirty() {
  endpointsDirty = true;
}

function attachGlobalListeners(view, doc) {
  if (listenersAttached) return;
  schedulerView = view;
  schedulerDoc = doc;
  view.addEventListener?.('scroll', markEndpointsDirty, { passive: true, capture: true });
  view.addEventListener?.('resize', markEndpointsDirty, { passive: true });
  doc.addEventListener?.('scroll', markEndpointsDirty, { passive: true, capture: true });
  listenersAttached = true;
}

function detachGlobalListenersIfIdle() {
  if (activeFlights.size > 0) return;
  if (rafId && schedulerView?.cancelAnimationFrame) {
    schedulerView.cancelAnimationFrame(rafId);
  }
  rafId = 0;
  if (listenersAttached) {
    schedulerView?.removeEventListener?.('scroll', markEndpointsDirty, { capture: true });
    schedulerView?.removeEventListener?.('resize', markEndpointsDirty);
    schedulerDoc?.removeEventListener?.('scroll', markEndpointsDirty, { capture: true });
    listenersAttached = false;
  }
  schedulerView = null;
  schedulerDoc = null;
}

function tickFrame(nowTs) {
  rafId = 0;
  if (!activeFlights.size) {
    detachGlobalListenersIfIdle();
    return;
  }

  const now = typeof nowTs === 'number' && Number.isFinite(nowTs) ? nowTs : Date.now();
  const flights = [...activeFlights];

  // Phase 1: Batched DOM READ (endpoints + viewport dimensions)
  const reads = [];
  for (const flight of flights) {
    if (!flight.from.isConnected || !flight.to.isConnected || !flight.el.isConnected || flight.doc.hidden) {
      reads.push({ flight, invalid: true });
      continue;
    }
    const elapsed = now - flight.startTs;
    if (elapsed >= flight.durationMs) {
      reads.push({ flight, done: true });
      continue;
    }
    if (elapsed < 0) {
      reads.push({ flight, waiting: true });
      continue;
    }
    if (endpointsDirty || !flight.rectA || !flight.rectB) {
      flight.rectA = flight.from.getBoundingClientRect();
      flight.rectB = flight.to.getBoundingClientRect();
    }
    const vw = flight.view.innerWidth || flight.doc.documentElement?.clientWidth || 1280;
    const vh = flight.view.innerHeight || flight.doc.documentElement?.clientHeight || 800;
    reads.push({ flight, elapsed, vw, vh });
  }
  endpointsDirty = false;

  // Phase 2: Pure geometry COMPUTE
  const writes = [];
  const toCleanup = [];
  for (const r of reads) {
    if (r.invalid || r.done) {
      toCleanup.push(r.flight);
      continue;
    }
    if (r.waiting) continue;
    const { flight, elapsed, vw, vh } = r;
    if (!flight.rectA?.width || !flight.rectB?.width) {
      toCleanup.push(flight);
      continue;
    }
    const progress = clamp(elapsed / flight.durationMs, 0, 1);
    const geom = buildTaperedBeamPaths(flight.rectA, flight.rectB, progress, flight.geomOpts);
    writes.push({ flight, geom, vw, vh });
  }

  // Phase 3: Batched DOM WRITE
  for (const w of writes) {
    const { flight, geom, vw, vh } = w;
    flight.el.setAttribute('viewBox', `0 0 ${vw} ${vh}`);
    flight.el.style.opacity = String(geom.opacity);
    flight.bloomEl.setAttribute('d', geom.bloomPath || 'M 0 0');
    flight.bodyEl.setAttribute('d', geom.bodyPath || 'M 0 0');
    flight.coreEl.setAttribute('d', geom.corePath || 'M 0 0');
  }

  for (const flight of toCleanup) {
    flight.cleanup();
  }

  if (activeFlights.size > 0 && schedulerView?.requestAnimationFrame) {
    rafId = schedulerView.requestAnimationFrame(tickFrame);
  } else {
    detachGlobalListenersIfIdle();
  }
}

function scheduleLoop(view, doc) {
  attachGlobalListeners(view, doc);
  if (!rafId && view.requestAnimationFrame) {
    rafId = view.requestAnimationFrame(tickFrame);
  }
}

export function resetBeamHistory() {
  firedKeys.clear();
  for (const flight of [...activeFlights]) {
    flight.cleanup();
  }
}

export function getActiveBeamCount() {
  return activeFlights.size;
}

export function beam(from, to, delay = 0, signal, options = {}) {
  const doc = from?.ownerDocument;
  if (!from?.isConnected || !to?.isConnected || signal?.aborted || !doc?.defaultView?.matchMedia || doc.hidden) return null;
  if (doc.documentElement?.dataset?.presentationMode === 'performance') return null;
  if (options.scopeOk === false || options.coldLoad === true) return null;

  const view = doc.defaultView;
  const media = view.matchMedia('(prefers-reduced-motion:reduce)');
  if (media.matches) return null;

  const rawKey = options.dedupeKey ?? options.event_id ?? '';
  const dedupeKey = rawKey ? String(rawKey) : '';
  if (dedupeKey) {
    if (firedKeys.has(dedupeKey)) return null;
    firedKeys.add(dedupeKey);
    if (firedKeys.size > 512) {
      const oldest = firedKeys.values().next().value;
      firedKeys.delete(oldest);
    }
  }

  delay = Math.min(2000, Math.max(0, Number(delay) || 0));
  const durationMs = Math.min(4000, Math.max(240, Number(options.durationMs) || 900));
  const rectA = from.getBoundingClientRect();
  const rectB = to.getBoundingClientRect();
  if (!rectA.width || !rectB.width) return null;

  const toPlainRect = r => ({
    left: Number(r.left) || 0,
    top: Number(r.top) || 0,
    right: Number(r.right) || 0,
    bottom: Number(r.bottom) || 0,
    width: Number(r.width) || 0,
    height: Number(r.height) || 0,
  });

  // B09 Native macOS Beam Bridge: post real WorkshopStore beam geometry when native desktop shell is active.
  const host = view.__mimiHost || globalThis.__mimiHost;
  if (host?.nativeDesktopShell && typeof host.emitBeam === 'function') {
    const taskId = options.task_id ?? to?.dataset?.taskId ?? to?.closest?.('[data-task-id]')?.dataset?.taskId ?? from?.dataset?.taskId ?? '';
    const rawStage = options.stage ?? to?.dataset?.stageAt ?? to?.closest?.('[data-stage-at]')?.dataset?.stageAt ?? '';
    const stage = rawStage === '' ? '' : (Number.isFinite(Number(rawStage)) ? Number(rawStage) : String(rawStage));
    const kind = options.kind ?? to?.dataset?.stageKind ?? to?.closest?.('[data-stage-kind]')?.dataset?.stageKind ?? 'run';
    try {
      host.emitBeam({
        op: 'emit_beam',
        task_id: String(taskId),
        stage,
        kind: String(kind),
        source_rect: toPlainRect(rectA),
        target_rect: toPlainRect(rectB),
      });
    } catch {}
  }

  const vw = view.innerWidth || doc.documentElement?.clientWidth || 1280;
  const vh = view.innerHeight || doc.documentElement?.clientHeight || 800;

  const svg = createSvgElement(doc, 'svg');
  svg.setAttribute('class', 'beam beam-svg');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('viewBox', `0 0 ${vw} ${vh}`);
  if (dedupeKey) svg.dataset.beamKey = dedupeKey;

  const filterId = `mimi-beam-bloom-${++filterSeq}`;
  const defs = createSvgElement(doc, 'defs');
  const filter = createSvgElement(doc, 'filter');
  filter.setAttribute('id', filterId);
  filter.setAttribute('x', '-40%');
  filter.setAttribute('y', '-40%');
  filter.setAttribute('width', '180%');
  filter.setAttribute('height', '180%');
  const blur = createSvgElement(doc, 'feGaussianBlur');
  blur.setAttribute('stdDeviation', String(options.bloomBlur ?? 2.2));
  filter.append(blur);
  defs.append(filter);

  const bloomEl = createSvgElement(doc, 'path');
  bloomEl.setAttribute('class', 'beam-bloom');
  bloomEl.setAttribute('filter', `url(#${filterId})`);

  const bodyEl = createSvgElement(doc, 'path');
  bodyEl.setAttribute('class', 'beam-body');

  const coreEl = createSvgElement(doc, 'path');
  coreEl.setAttribute('class', 'beam-core');

  const initialProgress = typeof options.initialProgress === 'number' ? options.initialProgress : 0.16;
  const initialGeom = buildTaperedBeamPaths(rectA, rectB, initialProgress, options);
  bloomEl.setAttribute('d', initialGeom.bloomPath || 'M 0 0');
  bodyEl.setAttribute('d', initialGeom.bodyPath || 'M 0 0');
  coreEl.setAttribute('d', initialGeom.corePath || 'M 0 0');
  svg.style.opacity = delay > 0 ? '0' : String(initialGeom.opacity);

  svg.append(defs, bloomEl, bodyEl, coreEl);

  let timer = 0;
  let cleaned = false;

  const flight = {
    from,
    to,
    doc,
    view,
    el: svg,
    bloomEl,
    bodyEl,
    coreEl,
    rectA,
    rectB,
    geomOpts: options,
    startTs: (view.performance?.now?.() ?? Date.now()) + delay,
    durationMs,
    cleanup: null,
  };

  const preference = () => { if (media.matches) cleanup(); };
  const visibility = () => { if (doc.hidden) cleanup(); };
  const observer = new view.MutationObserver(() => {
    if (!from.isConnected || !to.isConnected || !svg.isConnected) cleanup();
  });

  const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    activeFlights.delete(flight);
    view.clearTimeout(timer);
    observer.disconnect();
    media.removeEventListener('change', preference);
    doc.removeEventListener('visibilitychange', visibility);
    signal?.removeEventListener('abort', cleanup);
    svg.remove();
    detachGlobalListenersIfIdle();
  };

  flight.cleanup = cleanup;
  activeFlights.add(flight);

  media.addEventListener('change', preference);
  doc.addEventListener('visibilitychange', visibility);
  signal?.addEventListener('abort', cleanup, { once: true });
  doc.body.append(svg);
  observer.observe(doc.body, { childList: true, subtree: true });

  timer = view.setTimeout(cleanup, delay + durationMs + 350);
  endpointsDirty = true;
  scheduleLoop(view, doc);

  return svg;
}
