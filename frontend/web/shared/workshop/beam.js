// Workshop Dispatch Beam (Mimi Optical Motion V4.1).
// Visual authority: docs/design-authority/optical-motion-v4/README.md & mimi-beam-v4-refine.html (right-hand V4.1).
// Uses the unified optical rendering core (frontend/web/shared/optical/motion-v4.js):
//   - 48 continuous optical shells + 2 Gaussian halos (3.22 / 1.28 px) + 1 lower-edge caustic (0.4 px)
//   - 128 arc-length samples, 64 contour subdivisions per side, cubic Catmull-Rom closed contours
//   - Length 112 CSS px, upper/lower peaks 3.9 / 7.2, taper skew 1.16, blue/violet x light/dark palettes
// Engineering mechanics (Lancer v1.0.1 MIT-inspired): stable event_id / dedupeKey deduplication,
// dynamic endpoint tracking, single shared active rAF loop, batched DOM read/compute/write,
// idle rAF stop, reduced-motion / performance / visibility / AbortSignal / MutationObserver lifecycle.

import {
  OPTICAL_AUTHORITY,
  OPTICAL_LAYER_SPECS,
  V4_OPTICAL_SPEC,
  buildV41ArcTable,
  buildV41FrameSamples,
  clamp,
  createSvgNode,
  createV41BeamPacket,
  resolveDocumentOpticalAppearance,
  sampleV41ArcPoint,
  shapeV41LayerPath,
} from '../optical/motion-v4.js';

const firedKeys = new Set();
const activeFlights = new Set();

let rafId = 0;
let schedulerView = null;
let schedulerDoc = null;
let listenersAttached = false;
let endpointsDirty = true;
let instanceSeq = 0;

export { OPTICAL_AUTHORITY, V4_OPTICAL_SPEC };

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

export function buildArcLengthTable(p0, p1, p2, p3, samples = OPTICAL_AUTHORITY.arcSamples) {
  const arc = buildV41ArcTable([p0, p1, p2, p3], samples);
  return { table: arc.table, totalLength: arc.total };
}

export function sampleByArcLength(table, s) {
  if (!table.length) return { x: 0, y: 0, tx: 1, ty: 0, nx: 0, ny: 1 };
  const total = table[table.length - 1].s;
  return sampleV41ArcPoint(table, total, s);
}

export function taperProfile(u, skew = V4_OPTICAL_SPEC.taperSkew, exponent = V4_OPTICAL_SPEC.taperExponent) {
  if (u <= 0 || u >= 1) return 0;
  const skewed = Math.pow(clamp(u, 0, 1), skew);
  return Math.pow(Math.max(0, Math.sin(Math.PI * skewed)), exponent);
}

// Pure V4.1 geometry builder (128 arc samples, 64 subdivisions/side, 48 shells + 2 halos + 1 caustic).
export function buildTaperedBeamPaths(rectA, rectB, progress, opts = {}) {
  const { p0, p1, p2, p3 } = opts.points
    ? { p0: opts.points[0], p1: opts.points[1], p2: opts.points[2], p3: opts.points[3] }
    : computeBezierEndpoints(rectA, rectB);
  const arc = buildV41ArcTable([p0, p1, p2, p3], opts.arcSamples ?? OPTICAL_AUTHORITY.arcSamples);
  if (arc.total < 2) {
    return {
      model: 'v4.1',
      shellCount: OPTICAL_AUTHORITY.shellCount,
      haloCount: OPTICAL_AUTHORITY.haloCount,
      causticCount: OPTICAL_AUTHORITY.causticCount,
      layerPaths: [],
      bodyPath: '',
      corePath: '',
      bloomPath: '',
      causticPath: '',
      bodySamples: [],
      coreSamples: [],
      opacity: 0,
      packetOpacity: 0,
      totalLength: arc.total,
      bodyPeakWidth: 0,
      corePeakWidth: 0,
      sStart: 0,
      sEnd: 0,
    };
  }
  const frame = buildV41FrameSamples(arc, progress, {
    lengthPx: opts.lengthPx ?? opts.bodyLength ?? V4_OPTICAL_SPEC.lengthPx,
    subdivisions: opts.subdivisions ?? OPTICAL_AUTHORITY.contourSubdivisions,
  });
  const layerPaths = OPTICAL_LAYER_SPECS.map(spec => ({
    kind: spec.kind,
    name: spec.name,
    d: shapeV41LayerPath(frame.samples, spec),
  }));
  const farHaloPath = layerPaths[0]?.d || '';
  const outerShellPath = layerPaths[2]?.d || '';
  const innerCorePath = layerPaths[layerPaths.length - 2]?.d || '';
  const causticPath = layerPaths[layerPaths.length - 1]?.d || '';

  const outerHalfPeak = (V4_OPTICAL_SPEC.upPeak + V4_OPTICAL_SPEC.downPeak) / 2;
  const innerSpec = OPTICAL_LAYER_SPECS[OPTICAL_LAYER_SPECS.length - 2];
  const innerHalfPeak = ((V4_OPTICAL_SPEC.upPeak + V4_OPTICAL_SPEC.downPeak) * innerSpec.radius) / 2;
  const bodySamples = frame.samples.map(s => ({
    ...s,
    halfWidth: outerHalfPeak * s.w,
  }));
  const coreSamples = frame.samples.map(s => ({
    ...s,
    halfWidth: innerHalfPeak * s.w,
  }));

  return {
    model: 'v4.1',
    shellCount: OPTICAL_AUTHORITY.shellCount,
    haloCount: OPTICAL_AUTHORITY.haloCount,
    causticCount: OPTICAL_AUTHORITY.causticCount,
    layerPaths,
    bodyPath: outerShellPath,
    corePath: innerCorePath,
    bloomPath: farHaloPath,
    causticPath,
    bodySamples,
    coreSamples,
    samples: frame.samples,
    A: frame.A,
    B: frame.B,
    M: frame.M,
    opacity: +clamp(frame.packetOpacity, 0, 1).toFixed(4),
    packetOpacity: frame.packetOpacity,
    totalLength: arc.total,
    beamLength: frame.length,
    bodyPeakWidth: +(V4_OPTICAL_SPEC.upPeak + V4_OPTICAL_SPEC.downPeak).toFixed(2),
    corePeakWidth: +((V4_OPTICAL_SPEC.upPeak + V4_OPTICAL_SPEC.downPeak) * innerSpec.radius).toFixed(3),
    sStart: frame.a,
    sEnd: frame.b,
  };
}

// Mounts a deterministic production V4.1 SVG beam packet into a target <svg> for exact verification.
export function createDeterministicV41BeamRenderer(svg, { points, theme = 'blue', dark = true, lengthPx = V4_OPTICAL_SPEC.lengthPx } = {}) {
  const doc = svg.ownerDocument;
  const prefix = `mimi-v41-det-${++instanceSeq}`;
  const defs = createSvgNode(doc, 'defs', {}, svg);
  const packetGroup = createSvgNode(doc, 'g', { 'data-beam-packet': 'v4.1' }, svg);
  const packet = createV41BeamPacket(doc, defs, packetGroup, prefix);
  let arc = buildV41ArcTable(points, OPTICAL_AUTHORITY.arcSamples);
  let curTheme = theme;
  let curDark = dark;
  packet.setPalette(curTheme, curDark);

  function setPoints(nextPoints) {
    arc = buildV41ArcTable(nextPoints, OPTICAL_AUTHORITY.arcSamples);
  }

  function render(t, nextTheme = curTheme, nextDark = curDark) {
    if (nextTheme !== curTheme || nextDark !== curDark) {
      curTheme = nextTheme;
      curDark = nextDark;
      packet.setPalette(curTheme, curDark);
    }
    const frame = buildV41FrameSamples(arc, t, { lengthPx });
    packet.updateFrame(frame);
    return frame;
  }

  return {
    defs,
    packetGroup,
    layers: packet.layers,
    filters: packet.filters,
    setPoints,
    render,
  };
}

function markEndpointsDirty() {
  endpointsDirty = true;
}

function nativeBeamActive(doc) {
  return doc.documentElement?.dataset?.nativeBeamActive === 'true';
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

  // Phase 1: Batched DOM READ (endpoints + viewport + theme)
  const reads = [];
  for (const flight of flights) {
    if (!flight.from.isConnected || !flight.to.isConnected || !flight.el.isConnected ||
        flight.doc.hidden || nativeBeamActive(flight.doc)) {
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
    let recomputeArc = false;
    if (endpointsDirty || !flight.rectA || !flight.rectB || !flight.arc) {
      flight.rectA = flight.from.getBoundingClientRect();
      flight.rectB = flight.to.getBoundingClientRect();
      recomputeArc = true;
    }
    const vw = flight.view.innerWidth || flight.doc.documentElement?.clientWidth || 1280;
    const vh = flight.view.innerHeight || flight.doc.documentElement?.clientHeight || 800;
    const appearance = resolveDocumentOpticalAppearance(flight.doc, flight.appearanceOverrides);
    reads.push({ flight, elapsed, vw, vh, recomputeArc, appearance });
  }
  endpointsDirty = false;

  // Phase 2: Pure V4.1 optical geometry COMPUTE
  const writes = [];
  const toCleanup = [];
  for (const r of reads) {
    if (r.invalid || r.done) {
      toCleanup.push(r.flight);
      continue;
    }
    if (r.waiting) continue;
    const { flight, elapsed, vw, vh, recomputeArc, appearance } = r;
    if (!flight.rectA?.width || !flight.rectB?.width) {
      toCleanup.push(flight);
      continue;
    }
    if (recomputeArc) {
      const { p0, p1, p2, p3 } = computeBezierEndpoints(flight.rectA, flight.rectB);
      flight.arc = buildV41ArcTable([p0, p1, p2, p3], OPTICAL_AUTHORITY.arcSamples);
    }
    if (flight.arc.total < 2) {
      toCleanup.push(flight);
      continue;
    }
    const progress = clamp(elapsed / flight.durationMs, 0, 1);
    const frame = buildV41FrameSamples(flight.arc, progress, flight.frameOpts);
    writes.push({ flight, frame, vw, vh, appearance });
  }

  // Phase 3: Batched DOM WRITE (reused 51-path packet, zero node allocation)
  for (const w of writes) {
    const { flight, frame, vw, vh, appearance } = w;
    if (flight.lastVw !== vw || flight.lastVh !== vh) {
      flight.el.setAttribute('viewBox', `0 0 ${vw} ${vh}`);
      flight.lastVw = vw;
      flight.lastVh = vh;
    }
    if (flight.lastTheme !== appearance.theme || flight.lastDark !== appearance.dark) {
      flight.packet.setPalette(appearance.theme, appearance.dark);
      flight.lastTheme = appearance.theme;
      flight.lastDark = appearance.dark;
    }
    flight.el.style.opacity = '1';
    flight.packet.updateFrame(frame);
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

  const vw = view.innerWidth || doc.documentElement?.clientWidth || 1280;
  const vh = view.innerHeight || doc.documentElement?.clientHeight || 800;
  const appearanceOverrides = {
    theme: options.theme,
    dark: typeof options.dark === 'boolean' ? options.dark : undefined,
  };
  const appearance = resolveDocumentOpticalAppearance(doc, appearanceOverrides);

  const toPlainRect = r => ({
    left: Number(r.left) || 0,
    top: Number(r.top) || 0,
    right: Number(r.right) || 0,
    bottom: Number(r.bottom) || 0,
    width: Number(r.width) || 0,
    height: Number(r.height) || 0,
  });

  // Native macOS Beam Bridge: post real WorkshopStore V4.1 beam geometry when native desktop shell is active.
  const host = view.__mimiHost || globalThis.__mimiHost;
  const nativeShellOwnsOverlay = Boolean(
    host?.nativeDesktopShell &&
    typeof host.emitBeam === 'function' &&
    doc.documentElement?.dataset?.mimiDesktopNative === 'macos',
  );
  if (host?.nativeDesktopShell && typeof host.emitBeam === 'function') {
    const taskId = options.task_id ?? to?.dataset?.taskId ?? to?.closest?.('[data-task-id]')?.dataset?.taskId ?? from?.dataset?.taskId ?? '';
    const rawStage = options.stage ?? to?.dataset?.stageAt ?? to?.closest?.('[data-stage-at]')?.dataset?.stageAt ?? '';
    const stage = rawStage === '' ? '' : (Number.isFinite(Number(rawStage)) ? Number(rawStage) : String(rawStage));
    const kind = options.kind ?? to?.dataset?.stageKind ?? to?.closest?.('[data-stage-kind]')?.dataset?.stageKind ?? 'run';
    const plainA = toPlainRect(rectA);
    const plainB = toPlainRect(rectB);
    const srcRelX = vw > 0 ? clamp((plainA.right - 12) / vw, 0.05, 0.95) : 0.72;
    const srcRelY = vh > 0 ? clamp(1 - (plainA.top + plainA.height / 2) / vh, 0.05, 0.95) : 0.24;
    try {
      host.emitBeam({
        op: 'emit_beam',
        optical_model: 'v4.1',
        task_id: String(taskId),
        taskId: String(taskId),
        stage,
        kind: String(kind),
        theme: appearance.theme,
        dark: appearance.dark,
        sourceRelX: srcRelX,
        sourceRelY: srcRelY,
        viewport_width: vw,
        viewport_height: vh,
        source_rect: plainA,
        target_rect: plainB,
      });
    } catch {}
  }
  if (nativeShellOwnsOverlay || nativeBeamActive(doc)) return null;

  const instancePrefix = `mimi-v41-beam-${++instanceSeq}`;
  const svg = createSvgNode(doc, 'svg', {
    class: 'beam beam-svg',
    'aria-hidden': 'true',
    'data-optical-model': 'v4.1',
    'data-shell-count': String(OPTICAL_AUTHORITY.shellCount),
    'data-halo-count': String(OPTICAL_AUTHORITY.haloCount),
    'data-caustic-count': String(OPTICAL_AUTHORITY.causticCount),
    viewBox: `0 0 ${vw} ${vh}`,
  });
  if (dedupeKey) svg.dataset.beamKey = dedupeKey;

  const defs = createSvgNode(doc, 'defs', {}, svg);
  const packetGroup = createSvgNode(doc, 'g', { 'data-beam-packet': 'v4.1' }, svg);
  const packet = createV41BeamPacket(doc, defs, packetGroup, instancePrefix);
  packet.setPalette(appearance.theme, appearance.dark);

  const { p0, p1, p2, p3 } = computeBezierEndpoints(rectA, rectB);
  const arc = buildV41ArcTable([p0, p1, p2, p3], OPTICAL_AUTHORITY.arcSamples);
  const frameOpts = {
    lengthPx: options.lengthPx ?? options.bodyLength ?? V4_OPTICAL_SPEC.lengthPx,
    subdivisions: OPTICAL_AUTHORITY.contourSubdivisions,
  };
  const initialProgress = typeof options.initialProgress === 'number' ? options.initialProgress : 0.08;
  const initialFrame = buildV41FrameSamples(arc, initialProgress, frameOpts);
  packet.updateFrame(initialFrame);
  svg.style.opacity = delay > 0 ? '0' : '1';

  let timer = 0;
  let cleaned = false;

  const flight = {
    from,
    to,
    doc,
    view,
    el: svg,
    packet,
    arc,
    rectA,
    rectB,
    frameOpts,
    appearanceOverrides,
    lastTheme: appearance.theme,
    lastDark: appearance.dark,
    lastVw: vw,
    lastVh: vh,
    startTs: (view.performance?.now?.() ?? Date.now()) + delay,
    durationMs,
    cleanup: null,
  };

  const preference = () => { if (media.matches) cleanup(); };
  const visibility = () => { if (doc.hidden) cleanup(); };
  const observer = new view.MutationObserver(() => {
    if (!from.isConnected || !to.isConnected || !svg.isConnected || nativeBeamActive(doc)) cleanup();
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
  if (doc.documentElement) {
    observer.observe(doc.documentElement, { attributes: true, attributeFilter: ['data-native-beam-active'] });
  }

  timer = view.setTimeout(cleanup, delay + durationMs + 350);
  endpointsDirty = true;
  scheduleLoop(view, doc);

  return svg;
}

const collabFiredKeys = new Set();

export function resetCollabBeamHistory() {
  collabFiredKeys.clear();
}

/**
 * Opt-in collaboration transition trigger for `collab.task.updated` / `collab.worker.status`.
 * Fires dispatch (coordinator -> task) on transition to `running` and recycle (task -> coordinator)
 * on transition to `done`, delegating rendering/lifecycle to `beam(...)`.
 */
export function triggerCollabBeamTransition(eventOrTransition, opts = {}) {
  if (!eventOrTransition || typeof eventOrTransition !== 'object') {
    return { triggered: false, reason: 'invalid_input' };
  }
  if (opts.coldLoad === true || opts.scopeOk === false) {
    return { triggered: false, reason: opts.coldLoad === true ? 'cold_load' : 'scope_blocked' };
  }

  const raw = eventOrTransition.payload && typeof eventOrTransition.payload === 'object'
    ? eventOrTransition.payload
    : eventOrTransition;
  const nextStatus = String(opts.nextStatus ?? raw.status ?? eventOrTransition.status ?? '').trim().toLowerCase();
  const prevStatus = String(opts.prevStatus ?? raw.prev_status ?? eventOrTransition.prevStatus ?? '').trim().toLowerCase();

  let direction = opts.direction || null;
  if (!direction) {
    if (nextStatus === 'running' && prevStatus !== 'running') {
      direction = 'dispatch';
    } else if ((nextStatus === 'done' || nextStatus === 'completed') && prevStatus !== 'done' && prevStatus !== 'completed') {
      direction = 'recycle';
    }
  }
  if (!direction) {
    return { triggered: false, reason: 'no_transition' };
  }

  const taskId = String(opts.task_id ?? raw.task_id ?? eventOrTransition.task_id ?? '').trim();
  const attemptId = String(opts.attempt_id ?? raw.attempt_id ?? eventOrTransition.attempt_id ?? '').trim();
  const runId = String(opts.run_id ?? raw.run_id ?? eventOrTransition.run_id ?? '').trim();
  const dedupeKey = opts.dedupeKey
    ? String(opts.dedupeKey)
    : `collab-beam:${runId || 'run'}:${taskId || 'task'}:${attemptId || 'pending'}:${direction}`;

  if (collabFiredKeys.has(dedupeKey)) {
    return { triggered: false, reason: 'deduped', direction, dedupeKey };
  }
  collabFiredKeys.add(dedupeKey);
  if (collabFiredKeys.size > 512) {
    const oldest = collabFiredKeys.values().next().value;
    collabFiredKeys.delete(oldest);
  }

  const telemetry = {
    optical_model: 'v4.1',
    direction,
    task_id: taskId || null,
    attempt_id: attemptId || null,
    run_id: runId || null,
    status: nextStatus,
    dedupeKey,
  };

  let from = opts.fromEl || null;
  let to = opts.toEl || null;
  if ((!from || !to) && opts.container && typeof opts.container.querySelector === 'function') {
    const coordEl = opts.coordinatorEl || opts.container.querySelector('[data-mac-coordinator], .mac-header');
    let rowEl = opts.taskEl || null;
    if (!rowEl && taskId && typeof opts.container.querySelectorAll === 'function') {
      const candidates = opts.container.querySelectorAll('[data-mac-task-id]');
      for (const el of candidates) {
        if (el?.getAttribute?.('data-mac-task-id') === taskId || el?.dataset?.macTaskId === taskId) {
          rowEl = el;
          break;
        }
      }
    }
    if (direction === 'dispatch') {
      from = from || coordEl;
      to = to || rowEl;
    } else {
      from = from || rowEl;
      to = to || coordEl;
    }
  }

  if (typeof opts.onEmit === 'function') {
    try {
      opts.onEmit(telemetry);
    } catch {}
  }

  const svg = from && to
    ? beam(from, to, opts.delay ?? 0, opts.signal, {
        dedupeKey,
        task_id: taskId,
        stage: direction === 'dispatch' ? 1 : 2,
        kind: direction === 'dispatch' ? 'run' : 'done',
        scopeOk: opts.scopeOk !== false,
        coldLoad: false,
        theme: opts.theme,
        dark: opts.dark,
        durationMs: opts.durationMs,
      })
    : null;

  return { triggered: true, direction, telemetry, svg };
}
